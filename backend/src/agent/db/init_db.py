"""初始化数据库：业务库建表/种子 + checkpoint 库建库建表.

用法：
    python -m agent.db.init_db           # 读取 .env 中的 DATABASE_URL 与 DATABASE_CHECK_POINT_URL
    python -m agent.db.init_db --drop    # 先删除已有表再重建（开发库原地重建，ADR-013 配套）

checkpoint 库（DATABASE_CHECK_POINT_URL，独立数据库，ADR-014）：
    幂等创建数据库（需 CREATEDB 权限；不足时报错并给出手工 createdb 命令），
    随后 AsyncPostgresSaver.setup() 幂等建表。
"""
from __future__ import annotations

import asyncio
import os
import sys

from dotenv import load_dotenv
import bcrypt as _bcrypt
from sqlalchemy import select, text

# 确保项目根目录在 sys.path 中
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
load_dotenv()

from agent.db.engine import get_engine
from agent.db.models import Base, Tenant, User


DEFAULT_TENANT = {"name": "默认租户", "slug": "default"}

INITIAL_USERS = [
    {"username": "zhangsan", "password": "zhangsan"},
    {"username": "lisi", "password": "lisi"},
]


async def _create_indexes() -> None:
    """存量库的索引兜底（新建库由 models.__table_args__ 随 create_all 建成，此处同名 IF NOT EXISTS 为空操作）。

    注意：IF NOT EXISTS 按名字短路——若将来要改某条索引定义，须换名新建，
    旧定义不会被原地更新。
    """
    engine = get_engine()
    async with engine.begin() as conn:
        await conn.execute(text(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_users_username ON users(username)"
        ))
        await conn.execute(text(
            "CREATE INDEX IF NOT EXISTS idx_conversations_user_updated "
            "ON conversations(user_id, updated_at DESC)"
        ))
        await conn.execute(text(
            "CREATE INDEX IF NOT EXISTS idx_messages_conv_seq "
            "ON messages(conversation_id, seq)"
        ))


def _hash_password(plain: str) -> str:
    """对明文密码进行 bcrypt 哈希."""
    return _bcrypt.hashpw(plain.encode("utf-8"), _bcrypt.gensalt()).decode("utf-8")


async def seed_defaults(session_factory) -> None:
    """写入默认租户与初始用户（幂等：已存在则跳过，可被测试导入复用）."""
    async with session_factory() as session:
        result = await session.execute(
            select(Tenant).where(Tenant.slug == DEFAULT_TENANT["slug"])
        )
        tenant = result.scalar_one_or_none()
        if tenant is None:
            tenant = Tenant(**DEFAULT_TENANT)
            session.add(tenant)
            await session.flush()  # 取回自增 id
            print(f"[初始化] 默认租户 {tenant.slug} 已创建")
        else:
            print(f"[初始化] 默认租户 {tenant.slug} 已存在，跳过")

        for u in INITIAL_USERS:
            result = await session.execute(
                select(User).where(User.username == u["username"])
            )
            if result.scalar_one_or_none() is None:
                session.add(User(
                    username=u["username"],
                    password=_hash_password(u["password"]),
                    tenant_id=tenant.id,
                ))
                print(f"[初始化] 用户 {u['username']} 已创建（密码为用户名，归属 {tenant.slug}）")
            else:
                print(f"[初始化] 用户 {u['username']} 已存在，跳过")

        await session.commit()


async def init_checkpoint_db() -> None:
    """幂等初始化 checkpoint 库：建库（如缺失）+ setup() 建表（design D7）.

    - 复用 checkpoint_db 的连接串归一化（兼容 +asyncpg 方言前缀）
    - 以同凭据连 postgres 管理库，查 pg_database 后 CREATE DATABASE
    - 账号无 CREATEDB 权限时报明确错误，并给出手工 createdb 命令
    """
    from psycopg import AsyncConnection, sql
    from psycopg.conninfo import conninfo_to_dict, make_conninfo

    from agent.db.checkpoint_db import get_checkpoint_url

    url = get_checkpoint_url()
    info = conninfo_to_dict(url)
    db_name = info.get("dbname") or ""
    user = info.get("user") or ""
    host = info.get("host") or "localhost"
    port = info.get("port") or "5432"

    admin_conninfo = make_conninfo(
        host=host, port=port, user=user,
        password=info.get("password"), dbname="postgres",
    )
    try:
        async with await AsyncConnection.connect(
            admin_conninfo, autocommit=True
        ) as conn:
            result = await conn.execute(
                "SELECT 1 FROM pg_database WHERE datname = %s", (db_name,)
            )
            if await result.fetchone():
                print(f"[初始化] checkpoint 库 {db_name} 已存在，跳过创建")
            else:
                try:
                    await conn.execute(
                        sql.SQL("CREATE DATABASE {} OWNER {}").format(
                            sql.Identifier(db_name), sql.Identifier(user)
                        )
                    )
                    print(f"[初始化] checkpoint 库 {db_name} 已创建（owner={user}）")
                except Exception as exc:
                    raise RuntimeError(
                        f"创建 checkpoint 库 {db_name} 失败（账号 {user} 可能无 "
                        f"CREATEDB 权限）。请管理员执行手工建库后重跑本脚本：\n"
                        f"  createdb -h {host} -p {port} -U <管理员> -O {user} {db_name}\n"
                        f"  或 SQL: CREATE DATABASE {db_name} OWNER {user};\n"
                        f"原始错误: {type(exc).__name__}: {exc}"
                    ) from exc
    except RuntimeError:
        raise
    except Exception as exc:
        raise RuntimeError(
            f"连接 PostgreSQL 管理库（{user}@{host}:{port}/postgres）失败，"
            f"无法初始化 checkpoint 库: {type(exc).__name__}: {exc}"
        ) from exc

    # 建表（幂等）：官方 setup() 创建 checkpoints/checkpoint_writes/... 四张表
    from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

    async with await AsyncConnection.connect(url, autocommit=True) as conn:
        await AsyncPostgresSaver(conn).setup()
    print(f"[初始化] checkpoint 库 {db_name} 数据表已就绪（setup 幂等）")


async def init_db(drop_first: bool = False) -> None:
    """创建所有表并写入初始数据."""
    engine = get_engine()

    if drop_first:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)
            # 模型已删除 user_threads，drop_all 清不掉存量旧表，需显式移除
            await conn.execute(text("DROP TABLE IF EXISTS user_threads CASCADE"))
            print("[初始化] 已删除已有表（含遗留 user_threads）")

    # 建表
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        print("[初始化] 表已创建")

    # 创建索引
    await _create_indexes()
    print("[初始化] 索引已创建")

    # 写入默认租户 + 初始用户
    from agent.db.engine import get_session_factory

    await seed_defaults(get_session_factory())

    # checkpoint 库（独立数据库，ADR-014）：建库 + 建表，全程幂等
    await init_checkpoint_db()

    print("[初始化] 数据库初始化完成")


async def main() -> None:
    """命令行入口."""
    drop = "--drop" in sys.argv
    await init_db(drop_first=drop)


if __name__ == "__main__":
    asyncio.run(main())
