"""四张基础业务表的数据模型测试（tasks 1.4）.

用 conftest 的 sqlite_factory（内存 SQLite）验证表结构、约束与级联行为，
与本地 PostgreSQL 解耦（设计 D14）。
"""
import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from agent.db.init_db import DEFAULT_TENANT, INITIAL_USERS, seed_defaults
from agent.db.models import Conversation, Message, Tenant, User


async def _seeded_ids(factory) -> tuple[int, int]:
    """跑一遍种子逻辑，返回 (tenant_id, user_id) 供用例复用."""
    await seed_defaults(factory)
    async with factory() as session:
        tenant = (await session.execute(
            select(Tenant).where(Tenant.slug == DEFAULT_TENANT["slug"])
        )).scalar_one()
        user = (await session.execute(
            select(User).where(User.username == INITIAL_USERS[0]["username"])
        )).scalar_one()
        return tenant.id, user.id


def _new_conversation(session: AsyncSession, thread_id: str = "thread-001",
                     tenant_id: int = None, user_id: int = None) -> Conversation:
    conv = Conversation(thread_id=thread_id, tenant_id=tenant_id, user_id=user_id,
                        title="测试会话")
    session.add(conv)
    return conv


def _new_message(session: AsyncSession, conversation_id: str, *,
                 role="human", content="你好", client_message_id=None,
                 seq=1, meta=None, msg_id=None) -> Message:
    import uuid
    msg = Message(id=msg_id or str(uuid.uuid4()), conversation_id=conversation_id,
                  role=role, content=content, client_message_id=client_message_id,
                  seq=seq, meta=meta)
    session.add(msg)
    return msg


class TestSchema:
    """表结构定义."""

    @pytest.mark.asyncio
    async def test_four_tables_created(self, sqlite_factory):
        """四张业务表建成，且旧 user_threads 不在模型中."""
        from agent.db.models import Base
        assert sorted(Base.metadata.tables) == [
            "conversations", "messages", "tenants", "users",
        ]
        async with sqlite_factory() as session:
            result = await session.execute(text(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name IN ('tenants','users','conversations','messages','user_threads')"
            ))
            assert sorted(row[0] for row in result) == [
                "conversations", "messages", "tenants", "users",
            ]

    @pytest.mark.asyncio
    async def test_conversation_defaults_running(self, sqlite_factory):
        """会话创建默认 status=running."""
        tenant_id, user_id = await _seeded_ids(sqlite_factory)
        async with sqlite_factory() as session:
            _new_conversation(session, tenant_id=tenant_id, user_id=user_id)
            await session.commit()
            conv = (await session.execute(
                select(Conversation).where(Conversation.thread_id == "thread-001")
            )).scalar_one()
            assert conv.status == "running"
            assert conv.created_at is not None and conv.updated_at is not None


class TestSeedDefaults:
    """默认租户与种子用户."""

    @pytest.mark.asyncio
    async def test_seed_creates_tenant_and_users(self, sqlite_factory):
        """seed_defaults 产出默认租户，种子用户归属它."""
        tenant_id, user_id = await _seeded_ids(sqlite_factory)
        assert tenant_id >= 1 and user_id >= 1
        async with sqlite_factory() as session:
            users = (await session.execute(select(User))).scalars().all()
            assert {u.username for u in users} == {"zhangsan", "lisi"}
            assert all(u.tenant_id == tenant_id for u in users)
            # 密码为 bcrypt 哈希而非明文
            zhangsan = next(u for u in users if u.username == "zhangsan")
            assert zhangsan.password != "zhangsan"
            assert zhangsan.password.startswith("$2")

    @pytest.mark.asyncio
    async def test_seed_idempotent(self, sqlite_factory):
        """重复执行 seed_defaults 不产生新行."""
        await seed_defaults(sqlite_factory)
        await seed_defaults(sqlite_factory)
        async with sqlite_factory() as session:
            assert (await session.execute(select(func.count()).select_from(Tenant))).scalar() == 1
            assert (await session.execute(select(func.count()).select_from(User))).scalar() == 2

    @pytest.mark.asyncio
    async def test_duplicate_username_rejected(self, sqlite_factory):
        """username 唯一约束生效."""
        tenant_id, _ = await _seeded_ids(sqlite_factory)
        async with sqlite_factory() as session:
            session.add(User(username="zhangsan", password="x", tenant_id=tenant_id))
            with pytest.raises(IntegrityError):
                await session.commit()


class TestMessageConstraints:
    """messages 表约束与 metadata 列."""

    @pytest.mark.asyncio
    async def test_duplicate_client_message_id_rejected(self, sqlite_factory):
        """UNIQUE(conversation_id, client_message_id) 生效."""
        tenant_id, user_id = await _seeded_ids(sqlite_factory)
        async with sqlite_factory() as session:
            _new_conversation(session, tenant_id=tenant_id, user_id=user_id)
            await session.commit()
            _new_message(session, "thread-001", client_message_id="7", seq=1)
            _new_message(session, "thread-001", client_message_id="7", seq=2)
            with pytest.raises(IntegrityError):
                await session.commit()

    @pytest.mark.asyncio
    async def test_null_client_message_id_not_deduped(self, sqlite_factory):
        """client_message_id 为 NULL 的消息互不冲突（仍参与落库）."""
        tenant_id, user_id = await _seeded_ids(sqlite_factory)
        async with sqlite_factory() as session:
            _new_conversation(session, tenant_id=tenant_id, user_id=user_id)
            await session.commit()
            _new_message(session, "thread-001", client_message_id=None, seq=1)
            _new_message(session, "thread-001", client_message_id=None, seq=2)
            await session.commit()
            count = (await session.execute(
                select(func.count()).select_from(Message).where(
                    Message.conversation_id == "thread-001")
            )).scalar()
            assert count == 2

    @pytest.mark.asyncio
    async def test_duplicate_seq_rejected(self, sqlite_factory):
        """UNIQUE(conversation_id, seq) 生效."""
        tenant_id, user_id = await _seeded_ids(sqlite_factory)
        async with sqlite_factory() as session:
            _new_conversation(session, tenant_id=tenant_id, user_id=user_id)
            await session.commit()
            _new_message(session, "thread-001", client_message_id="a", seq=1)
            _new_message(session, "thread-001", client_message_id="b", seq=1)
            with pytest.raises(IntegrityError):
                await session.commit()

    @pytest.mark.asyncio
    async def test_metadata_column_json_roundtrip(self, sqlite_factory):
        """Python 属性 meta ↔ DB 列名 metadata，JSONB with_variant 序列化往返一致."""
        tenant_id, user_id = await _seeded_ids(sqlite_factory)
        payload = {
            "kind": "final",
            "sources": [{"url": "https://a.com", "title": "来源A"}],
            "model": "qwen-test",
            "elapsed_ms": 12345,
            "sources_count": 1,
        }
        async with sqlite_factory() as session:
            _new_conversation(session, tenant_id=tenant_id, user_id=user_id)
            await session.commit()
            _new_message(session, "thread-001", role="ai", content="# 报告",
                         client_message_id="lc-1", seq=1, meta=payload)
            await session.commit()

            msg = (await session.execute(
                select(Message).where(Message.client_message_id == "lc-1")
            )).scalar_one()
            assert msg.meta == payload
            # DB 层列名保持 metadata（SQLAlchemy 保留字规避，设计 D9）；
            # Table.c 按列名索引——c["metadata"] 存在、c.meta 不存在，
            # 而 ORM 属性经 msg.meta 读写（上方断言已证）。
            assert "metadata" in Message.__table__.c
            assert not hasattr(Message.__table__.c, "meta")

    @pytest.mark.asyncio
    async def test_delete_conversation_cascades_messages(self, sqlite_factory):
        """删除会话级联删除其全部消息（FK ON DELETE CASCADE + PRAGMA foreign_keys）."""
        tenant_id, user_id = await _seeded_ids(sqlite_factory)
        async with sqlite_factory() as session:
            _new_conversation(session, tenant_id=tenant_id, user_id=user_id)
            await session.commit()
            _new_message(session, "thread-001", client_message_id="1", seq=1)
            _new_message(session, "thread-001", role="ai", content="答",
                         client_message_id="lc-1", seq=2)
            await session.commit()

            conv = (await session.execute(
                select(Conversation).where(Conversation.thread_id == "thread-001")
            )).scalar_one()
            await session.delete(conv)
            await session.commit()

            count = (await session.execute(
                select(func.count()).select_from(Message)
            )).scalar()
            assert count == 0
