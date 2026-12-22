"""初始化数据库：建表 + 写入默认租户与初始用户.

用法：
    python -m agent.db.init_db           # 读取 .env 中的 DATABASE_URL
    python -m agent.db.init_db --drop    # 先删除已有表再重建（开发库原地重建，ADR-013 配套）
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

    print("[初始化] 数据库初始化完成")


async def main() -> None:
    """命令行入口."""
    drop = "--drop" in sys.argv
    await init_db(drop_first=drop)


if __name__ == "__main__":
    asyncio.run(main())
