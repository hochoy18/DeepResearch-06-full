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

# postgresql+asyncpg:// / postgresql+psycopg:// 等 SQLAlchemy 方言前缀
_DIALECT_PREFIX_RE = re.compile(r"^postgresql\+\w+://")

CHECKPOINT_URL_ENV = "DATABASE_CHECK_POINT_URL"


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
