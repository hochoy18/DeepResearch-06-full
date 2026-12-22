"""LangGraph checkpoint 的 PostgreSQL 连接管理（独立数据库，ADR-014）。

职责：
  - 读取并归一化 ``DATABASE_CHECK_POINT_URL``（兼容 SQLAlchemy 方言前缀）
  - 构建 psycopg3 连接池与官方 AsyncPostgresSaver（模块级单例）
  - 供 app lifespan 启动期初始化 / 关闭期释放（fail fast）

业务库（DATABASE_URL, asyncpg/SQLAlchemy）与 checkpoint 库互不干扰：
两个驱动并存是官方 langgraph-checkpoint-postgres 方案的既定代价（design D1）。
"""

from __future__ import annotations

import os
import re

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from loguru import logger
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from psycopg_pool import AsyncConnectionPool

# postgresql+asyncpg:// / postgresql+psycopg:// 等 SQLAlchemy 方言前缀
_DIALECT_PREFIX_RE = re.compile(r"^postgresql\+\w+://")

CHECKPOINT_URL_ENV = "DATABASE_CHECK_POINT_URL"

# 单进程（FastAPI + 进程内 worker）下的池上限；与业务池（10+20）合计
# 连接数 ≈50，低于 PG 默认 max_connections=100（design D6，ADR-014）
_POOL_MAX_SIZE = 20

_pool: AsyncConnectionPool | None = None
_checkpointer: AsyncPostgresSaver | None = None


def normalize_pg_url(url: str) -> str:
    """剥离 SQLAlchemy 方言前缀，返回 psycopg3/libpq 可用的标准 URI。

    百分号编码（如密码中的 ``%23``）保持原样，由 libpq URI 解析自动解码。
    """
    return _DIALECT_PREFIX_RE.sub("postgresql://", url)


def get_checkpoint_url() -> str:
    """读取 ``DATABASE_CHECK_POINT_URL`` 并归一化；缺失即硬失败。

    Raises:
        RuntimeError: 环境变量未配置或为空白。错误信息包含变量名，
            便于部署期直接定位配置缺失（spec: 连接配置）。
    """
    raw = os.getenv(CHECKPOINT_URL_ENV, "").strip()
    if not raw:
        raise RuntimeError(
            f"环境变量 {CHECKPOINT_URL_ENV} 缺失：checkpoint 存储必须显式配置 "
            "PostgreSQL 连接串（如 postgresql+asyncpg://user:pwd@host:5432/"
            "deepresearch_cp_v1），服务拒绝启动。"
        )
    return normalize_pg_url(raw)


def get_checkpoint_conn_parts() -> dict:
    """解析归一化连接串为 libpq 参数字典（host/port/user/password/dbname，百分号编码已解码）。

    连接串解析知识集中在本模块，init_db 建库复用（避免解析逻辑散落两处）。
    """
    return conninfo_to_dict(get_checkpoint_url())


def make_admin_conninfo(parts: dict) -> str:
    """以同凭据构造指向 ``postgres`` 管理库的连接串（init_db 建库用）。"""
    return make_conninfo(
        host=parts.get("host") or "localhost",
        port=parts.get("port") or "5432",
        user=parts.get("user") or "",
        password=parts.get("password"),
        dbname="postgres",
    )


async def init_checkpointer() -> AsyncPostgresSaver:
    """建连接池与 AsyncPostgresSaver，幂等建表（app lifespan 启动期调用）。

    任何一步失败（变量缺失/PG 不可达/建表失败）异常向上抛出，
    由 uvicorn 中止启动——fail fast，配置错误不流入运行期（design D5）。
    """
    global _pool, _checkpointer
    if _checkpointer is not None:
        return _checkpointer

    url = get_checkpoint_url()
    pool = AsyncConnectionPool(
        conninfo=url,
        max_size=_POOL_MAX_SIZE,
        open=False,
        kwargs={"autocommit": True, "prepare_threshold": 0},
    )
    await pool.open(wait=True)  # 等待首批连接就绪，PG 不可达立即失败
    saver = AsyncPostgresSaver(pool)
    await saver.setup()  # 幂等建表（checkpoints/checkpoint_writes/...）

    _pool = pool
    _checkpointer = saver
    logger.info(f"[Checkpoint] PostgreSQL 连接池就绪 (max_size={_POOL_MAX_SIZE})")
    return saver


def get_checkpointer() -> AsyncPostgresSaver:
    """获取已初始化的 checkpointer 单例；未初始化抛明确错误。"""
    if _checkpointer is None:
        raise RuntimeError(
            "checkpoint 存储未初始化：请先调用 init_checkpointer()"
            "（正常由 app lifespan 启动阶段完成）"
        )
    return _checkpointer


async def close_checkpointer() -> None:
    """关闭连接池并重置单例（app lifespan 关闭段调用）。"""
    global _pool, _checkpointer
    if _pool is not None:
        await _pool.close()
        _pool = None
    _checkpointer = None
    logger.info("[Checkpoint] PostgreSQL 连接池已关闭")
