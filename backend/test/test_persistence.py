"""持久化层测试（tasks 2.4）.

用 conftest 的 sqlite_factory（内存 SQLite，设计 D14）验证
persist_submit / persist_ai_message / mark_conversation_status 的
会话 upsert、human 消息幂等落库、AI 消息元数据与会话状态机
（设计 D2/D3/D4/D8，spec「会话持久化」写入路径）。
"""
from datetime import datetime

import pytest
from sqlalchemy import func, select, update

from agent.db.init_db import DEFAULT_TENANT, seed_defaults
from agent.db.models import Conversation, Message, Tenant, User
from agent.db.persistence import (
    discard_new_conversation,
    mark_conversation_status,
    persist_ai_message,
    persist_submit,
)


async def _seed_user(factory) -> tuple[int, int]:
    """跑一遍种子逻辑，返回 (tenant_id, user_id) 供用例复用."""
    await seed_defaults(factory)
    async with factory() as session:
        tenant = (await session.execute(
            select(Tenant).where(Tenant.slug == DEFAULT_TENANT["slug"])
        )).scalar_one()
        user = (await session.execute(
            select(User).where(User.username == "zhangsan")
        )).scalar_one()
        return tenant.id, user.id


async def _conversation_of(factory, thread_id: str) -> Conversation | None:
    """按 thread_id 取会话行（不存在返回 None）."""
    async with factory() as session:
        return (await session.execute(
            select(Conversation).where(Conversation.thread_id == thread_id)
        )).scalar_one_or_none()


async def _messages_of(factory, thread_id: str) -> list[Message]:
    """按 seq 升序取会话全部消息."""
    async with factory() as session:
        return list((await session.execute(
            select(Message).where(Message.conversation_id == thread_id)
            .order_by(Message.seq)
        )).scalars().all())


async def _count_all(factory, model) -> int:
    """全表行数."""
    async with factory() as session:
        return (await session.execute(
            select(func.count()).select_from(model)
        )).scalar()


# ═══════════════════════════════════════════════════════════════════
# persist_submit — 会话 upsert 与 human 消息幂等落库
# ═══════════════════════════════════════════════════════════════════

class TestPersistSubmit:
    """提交入口的会话与消息写入（spec：会话创建与归属 / 用户消息幂等落库）."""

    @pytest.mark.asyncio
    async def test_first_submit_creates_conversation(self, sqlite_factory):
        """首次提交：建会话（running、标题=首条 human 截断、租户/用户归属），human 落库 seq=1."""
        tenant_id, user_id = await _seed_user(sqlite_factory)

        await persist_submit(
            user_id=user_id,
            thread_id="thread-first",
            messages=[{"type": "human", "content": "  分析AI芯片市场趋势  ", "id": "1"}],
            reasoning_model="qwen-test",
            session_factory=sqlite_factory,
        )

        conv = await _conversation_of(sqlite_factory, "thread-first")
        assert conv is not None
        assert conv.status == "running"
        assert conv.title == "分析AI芯片市场趋势"  # strip 后作标题
        assert conv.tenant_id == tenant_id
        assert conv.user_id == user_id
        assert conv.reasoning_model == "qwen-test"
        assert conv.created_at is not None and conv.updated_at is not None

        msgs = await _messages_of(sqlite_factory, "thread-first")
        assert len(msgs) == 1
        assert msgs[0].role == "human"
        assert msgs[0].content == "  分析AI芯片市场趋势  "  # 正文不 strip
        assert msgs[0].client_message_id == "1"
        assert msgs[0].seq == 1

    @pytest.mark.asyncio
    async def test_title_truncated_to_256(self, sqlite_factory):
        """标题取首条 human 内容截断至 256 字符（spec：会话创建与归属）."""
        _, user_id = await _seed_user(sqlite_factory)

        long_content = "问" * 300
        await persist_submit(
            user_id=user_id,
            thread_id="thread-long-title",
            messages=[{"type": "human", "content": long_content, "id": "1"}],
            reasoning_model="qwen-test",
            session_factory=sqlite_factory,
        )

        conv = await _conversation_of(sqlite_factory, "thread-long-title")
        assert conv.title == "问" * 256
        # 消息正文完整保留，不截断
        msgs = await _messages_of(sqlite_factory, "thread-long-title")
        assert msgs[0].content == long_content

    @pytest.mark.asyncio
    async def test_replay_same_request_is_idempotent(self, sqlite_factory):
        """同请求重放（重试/双击）：零新行（spec：请求重放幂等）."""
        _, user_id = await _seed_user(sqlite_factory)
        body = [
            {"type": "human", "content": "分析AI芯片市场趋势", "id": "1"},
        ]

        await persist_submit(user_id, "thread-replay", body, "qwen-test",
                             session_factory=sqlite_factory)
        await persist_submit(user_id, "thread-replay", body, "qwen-test",
                             session_factory=sqlite_factory)

        assert await _count_all(sqlite_factory, Conversation) == 1
        assert await _count_all(sqlite_factory, Message) == 1

    @pytest.mark.asyncio
    async def test_plan_confirm_resubmit(self, sqlite_factory):
        """Plan 确认二次提交：ai 不落、新 human seq+1、状态回 running、标题不变.

        时序还原真实链路：首次提交（human seq=1）→ worker 落 plan（D4）→
        mark paused → 前端全量回传 [human1, ai-plan, human2] 确认。
        """
        _, user_id = await _seed_user(sqlite_factory)
        thread = "thread-plan-confirm"
        question = {"type": "human", "content": "分析AI芯片市场趋势", "id": "1"}

        await persist_submit(user_id, thread, [question], "qwen-test",
                             session_factory=sqlite_factory)

        # worker 侧：plan 落库 + 置 paused
        plan_text = "# 研究计划\n1. 市场规模\n2. 竞争格局"
        ok = await persist_ai_message(thread, plan_text, "lc-plan-001", "plan",
                                      session_factory=sqlite_factory)
        assert ok is True
        await mark_conversation_status(thread, "paused", session_factory=sqlite_factory)

        # 前端 Plan 确认：全量回传（含 ai plan 气泡）+ 新 human
        confirm = {"type": "human", "content": "需求确认", "id": "2"}
        plan_msg = {"type": "ai", "content": plan_text, "id": "lc-plan-001"}
        await persist_submit(user_id, thread, [question, plan_msg, confirm],
                             "qwen-max", session_factory=sqlite_factory)

        msgs = await _messages_of(sqlite_factory, thread)
        # ai plan 只有 worker 落的那 1 条，提交入口不重复落 ai
        assert [m.role for m in msgs] == ["human", "ai", "human"]
        assert [m.seq for m in msgs] == [1, 2, 3]
        assert msgs[1].client_message_id == "lc-plan-001"
        assert msgs[2].content == "需求确认"

        conv = await _conversation_of(sqlite_factory, thread)
        assert conv.status == "running"          # 复用会话状态回 running
        assert conv.title == "分析AI芯片市场趋势"  # 标题不重建
        assert conv.reasoning_model == "qwen-max"  # reasoning_model 随本次提交更新
        assert await _count_all(sqlite_factory, Conversation) == 1

    @pytest.mark.asyncio
    async def test_human_without_id_persisted_and_not_deduped(self, sqlite_factory):
        """无客户端标识的 human 正常落库，且不参与判重（spec：无客户端标识的消息）."""
        _, user_id = await _seed_user(sqlite_factory)
        body = [{"type": "human", "content": "无 id 消息"}]

        await persist_submit(user_id, "thread-no-id", body, "",
                             session_factory=sqlite_factory)
        msgs = await _messages_of(sqlite_factory, "thread-no-id")
        assert len(msgs) == 1
        assert msgs[0].client_message_id is None

        # 再次提交同样内容：无 id 无法判重 → 再落一行（PG/SQLite NULL 不冲突唯一约束）
        await persist_submit(user_id, "thread-no-id", body, "",
                             session_factory=sqlite_factory)
        msgs = await _messages_of(sqlite_factory, "thread-no-id")
        assert len(msgs) == 2
        assert [m.seq for m in msgs] == [1, 2]

    @pytest.mark.asyncio
    async def test_foreign_user_cannot_write_conversation(self, sqlite_factory):
        """会话归属其他用户：不更新、不追加消息（M1：禁止跨用户写入）."""
        await _seed_user(sqlite_factory)
        async with sqlite_factory() as session:
            zhangsan = (await session.execute(
                select(User).where(User.username == "zhangsan")
            )).scalar_one()
            lisi = (await session.execute(
                select(User).where(User.username == "lisi")
            )).scalar_one()

        thread = "thread-owned-by-zhangsan"
        await persist_submit(
            user_id=zhangsan.id,
            thread_id=thread,
            messages=[{"type": "human", "content": "原问题", "id": "1"}],
            reasoning_model="qwen-test",
            session_factory=sqlite_factory,
        )

        # lisi 携带 zhangsan 的 thread_id 提交：写入应被跳过
        await persist_submit(
            user_id=lisi.id,
            thread_id=thread,
            messages=[
                {"type": "human", "content": "原问题", "id": "1"},
                {"type": "human", "content": "越权追问", "id": "2"},
            ],
            reasoning_model="qwen-hack",
            session_factory=sqlite_factory,
            allow_create=False,
        )

        conv = await _conversation_of(sqlite_factory, thread)
        assert conv.user_id == zhangsan.id
        assert conv.reasoning_model == "qwen-test"
        msgs = await _messages_of(sqlite_factory, thread)
        assert [m.content for m in msgs] == ["原问题"]

    @pytest.mark.asyncio
    async def test_allow_create_false_does_not_resurrect_deleted(self, sqlite_factory):
        """客户端回传的旧会话标识对应行已删除：不再重建（m6 删除不复活）."""
        _, user_id = await _seed_user(sqlite_factory)

        await persist_submit(
            user_id=user_id,
            thread_id="thread-deleted",
            messages=[{"type": "human", "content": "迟到追问", "id": "2"}],
            reasoning_model="qwen-test",
            session_factory=sqlite_factory,
            allow_create=False,
        )

        assert await _count_all(sqlite_factory, Conversation) == 0
        assert await _count_all(sqlite_factory, Message) == 0

    @pytest.mark.asyncio
    async def test_unknown_user_skipped_without_raise(self, sqlite_factory):
        """用户不存在：查不到 tenant_id → warning 跳过，不落任何行、不抛（设计 D8）."""
        await persist_submit(
            user_id=9999,
            thread_id="thread-ghost-user",
            messages=[{"type": "human", "content": "你好", "id": "1"}],
            reasoning_model="qwen-test",
            session_factory=sqlite_factory,
        )

        assert await _count_all(sqlite_factory, Conversation) == 0
        assert await _count_all(sqlite_factory, Message) == 0

    @pytest.mark.asyncio
    async def test_resubmit_after_failed_back_to_running(self, sqlite_factory):
        """会话 failed 后再次提交：状态回 running，新消息正常追加（spec：失败后重新提问）."""
        _, user_id = await _seed_user(sqlite_factory)
        thread = "thread-failed-retry"
        await persist_submit(user_id, thread,
                             [{"type": "human", "content": "第一次提问", "id": "1"}],
                             "qwen-test", session_factory=sqlite_factory)
        await mark_conversation_status(thread, "failed", session_factory=sqlite_factory)

        await persist_submit(user_id, thread, [
            {"type": "human", "content": "第一次提问", "id": "1"},
            {"type": "human", "content": "失败后重新提问", "id": "2"},
        ], "qwen-test", session_factory=sqlite_factory)

        conv = await _conversation_of(sqlite_factory, thread)
        assert conv.status == "running"
        msgs = await _messages_of(sqlite_factory, thread)
        # 历史 human 判重跳过，新消息 seq 接续
        assert [(m.role, m.seq) for m in msgs] == [("human", 1), ("human", 2)]
        assert msgs[1].content == "失败后重新提问"

    @pytest.mark.asyncio
    async def test_db_failure_degrades_without_raise(self):
        """DB 抛异常：三函数内部捕获记 warning 后返回，绝不上抛（设计 D8 降级）."""
        def broken_factory():
            raise RuntimeError("数据库连接失败")

        await persist_submit(1, "t-broken",
                             [{"type": "human", "content": "你好", "id": "1"}], "",
                             session_factory=broken_factory)
        assert await persist_ai_message("t-broken", "内容", "lc-x", "final",
                                        session_factory=broken_factory) is False
        assert await mark_conversation_status("t-broken", "failed",
                                              session_factory=broken_factory) is False


# ═══════════════════════════════════════════════════════════════════
# persist_ai_message — worker 落 AI 消息
# ═══════════════════════════════════════════════════════════════════

class TestPersistAiMessage:
    """worker 侧 AI 消息落库（spec：AI 最终消息落库 / Plan 消息持久化）."""

    @pytest.mark.asyncio
    async def test_final_message_metadata_and_completed(self, sqlite_factory):
        """kind=final：meta 含 sources/model/elapsed_ms/sources_count，会话置 completed."""
        _, user_id = await _seed_user(sqlite_factory)
        thread = "thread-final"
        await persist_submit(user_id, thread,
                             [{"type": "human", "content": "提问", "id": "1"}],
                             "qwen-test", session_factory=sqlite_factory)

        sources = [
            {"short_url": "https://s.com/0", "value": "https://real.com/1", "label": "Source 1"},
            {"short_url": "https://s.com/1", "value": "https://real.com/2", "label": "Source 2"},
        ]
        ok = await persist_ai_message(
            thread_id=thread,
            content="# 最终报告\n引用 [1](https://s.com/0)",
            lc_message_id="lc-final-001",
            kind="final",
            sources=sources,
            model="qwen-test",
            elapsed_ms=4321,
            session_factory=sqlite_factory,
        )
        assert ok is True

        msgs = await _messages_of(sqlite_factory, thread)
        assert len(msgs) == 2
        ai = msgs[1]
        assert ai.role == "ai"
        assert ai.client_message_id == "lc-final-001"  # 对齐 checkpoint id（D5）
        assert ai.seq == 2                              # 接续 MAX(seq)+1
        assert ai.meta == {
            "kind": "final",
            "sources": sources,
            "model": "qwen-test",
            "elapsed_ms": 4321,
            "sources_count": 2,
        }

        conv = await _conversation_of(sqlite_factory, thread)
        assert conv.status == "completed"

    @pytest.mark.asyncio
    async def test_plan_message_metadata_kind(self, sqlite_factory):
        """kind=plan：meta 标记 {"kind": "plan"}（D4），不改会话状态."""
        _, user_id = await _seed_user(sqlite_factory)
        thread = "thread-plan"
        await persist_submit(user_id, thread,
                             [{"type": "human", "content": "提问", "id": "1"}],
                             "qwen-test", session_factory=sqlite_factory)

        ok = await persist_ai_message(thread, "# 研究计划", "lc-plan-001", "plan",
                                      session_factory=sqlite_factory)
        assert ok is True

        msgs = await _messages_of(sqlite_factory, thread)
        assert len(msgs) == 2
        assert msgs[1].role == "ai"
        assert msgs[1].meta == {"kind": "plan"}

        conv = await _conversation_of(sqlite_factory, thread)
        assert conv.status == "running"  # paused 由 worker 另行 mark，本函数不改

    @pytest.mark.asyncio
    async def test_missing_conversation_returns_false(self, sqlite_factory):
        """会话缺失（如进行中会话已被删除）：warning 返回 False，不抛、不落行（D8）."""
        ok = await persist_ai_message("thread-nonexistent", "内容", "lc-x", "final",
                                      session_factory=sqlite_factory)
        assert ok is False
        assert await _count_all(sqlite_factory, Message) == 0


# ═══════════════════════════════════════════════════════════════════
# mark_conversation_status — 会话状态机
# ═══════════════════════════════════════════════════════════════════

class TestMarkConversationStatus:
    """会话状态流转（spec：会话状态机）."""

    @pytest.mark.asyncio
    async def test_mark_paused_and_failed_with_updated_at(self, sqlite_factory):
        """标记 paused/failed 生效，且显式前移 updated_at（ORM update 不触发 onupdate）."""
        _, user_id = await _seed_user(sqlite_factory)
        thread = "thread-mark"
        await persist_submit(user_id, thread,
                             [{"type": "human", "content": "提问", "id": "1"}],
                             "", session_factory=sqlite_factory)

        # SQLite 的 CURRENT_TIMESTAMP 只有秒级精度，先把 updated_at 显式设成远古值再断言前移
        old = datetime(2020, 1, 1)
        async with sqlite_factory() as session:
            await session.execute(
                update(Conversation).where(Conversation.thread_id == thread)
                .values(updated_at=old)
            )
            await session.commit()

        await mark_conversation_status(thread, "paused", session_factory=sqlite_factory)
        conv = await _conversation_of(sqlite_factory, thread)
        assert conv.status == "paused"
        assert conv.updated_at.replace(tzinfo=None) > old

        await mark_conversation_status(thread, "failed", session_factory=sqlite_factory)
        conv = await _conversation_of(sqlite_factory, thread)
        assert conv.status == "failed"

    @pytest.mark.asyncio
    async def test_mark_missing_conversation_no_raise(self, sqlite_factory):
        """会话不存在：不抛异常（D8 降级）."""
        await mark_conversation_status("thread-nonexistent", "failed",
                                       session_factory=sqlite_factory)
        assert await _count_all(sqlite_factory, Conversation) == 0

    @pytest.mark.asyncio
    async def test_unless_completed_does_not_overwrite_completed(self, sqlite_factory):
        """unless_completed=True：completed 不被 failed 覆盖（m5）."""
        _, user_id = await _seed_user(sqlite_factory)
        thread = "thread-completed-guard"
        await persist_submit(user_id, thread,
                             [{"type": "human", "content": "提问", "id": "1"}],
                             "", session_factory=sqlite_factory)
        await persist_ai_message(thread, "报告", "lc-x", "final",
                                 session_factory=sqlite_factory)
        assert (await _conversation_of(sqlite_factory, thread)).status == "completed"

        hit = await mark_conversation_status(
            thread, "failed", session_factory=sqlite_factory, unless_completed=True
        )
        assert hit is False
        assert (await _conversation_of(sqlite_factory, thread)).status == "completed"


class TestDiscardNewConversation:
    """入队失败补偿清理（spec：首次提交入队成功才创建会话）."""

    @pytest.mark.asyncio
    async def test_discard_removes_conversation_and_messages(self, sqlite_factory):
        _, user_id = await _seed_user(sqlite_factory)
        await persist_submit(user_id, "thread-discard",
                             [{"type": "human", "content": "提问", "id": "1"}],
                             "", session_factory=sqlite_factory)

        ok = await discard_new_conversation(user_id, "thread-discard",
                                            session_factory=sqlite_factory)
        assert ok is True
        assert await _count_all(sqlite_factory, Conversation) == 0
        assert await _count_all(sqlite_factory, Message) == 0

    @pytest.mark.asyncio
    async def test_discard_does_not_remove_foreign_conversation(self, sqlite_factory):
        await _seed_user(sqlite_factory)
        async with sqlite_factory() as session:
            zhangsan = (await session.execute(
                select(User).where(User.username == "zhangsan")
            )).scalar_one()
            lisi = (await session.execute(
                select(User).where(User.username == "lisi")
            )).scalar_one()
        await persist_submit(zhangsan.id, "thread-keep",
                             [{"type": "human", "content": "提问", "id": "1"}],
                             "", session_factory=sqlite_factory)

        ok = await discard_new_conversation(lisi.id, "thread-keep",
                                            session_factory=sqlite_factory)
        assert ok is False
        assert await _count_all(sqlite_factory, Conversation) == 1
