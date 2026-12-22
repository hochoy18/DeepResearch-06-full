"""提交入口 → 持久化流程测试（tasks 2.5 + 集成 review 修复）.

TestClient 挂真实 FastAPI app（不进 lifespan，避免启动 worker/触碰 Redis）：
  - monkeypatch agent.auth.middleware.get_session 伪造已登录；
  - monkeypatch agent.app.enqueue_task mock 入队；
  - monkeypatch agent.db.engine.get_session_factory 把持久化层的默认
    会话工厂指向内存 SQLite（persistence 函数内惰性 import，补丁生效）。

验证提交链路的会话落库、归属校验、先落库后入队与降级语义
（设计 D3/D8，spec「数据库故障降级」/ 归属语义）。
"""
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from agent.db.init_db import seed_defaults
from agent.db.models import Conversation, Message, User

SUBMIT_BODY = {
    "messages": [{"type": "human", "content": "分析AI芯片市场趋势", "id": "1"}],
    "initial_search_query_count": 2,
    "max_research_loops": 2,
    "reasoning_model": "qwen-test",
}
FAKE_TASK_ID = "thread-flow-001"


async def _setup_client(monkeypatch, sqlite_factory, enqueue_side_effect=None):
    """种子用户 + 伪造登录 + mock 入队 + 工厂指向 SQLite，返回 (client, user_id, enqueue mock)."""
    await seed_defaults(sqlite_factory)
    async with sqlite_factory() as session:
        user = (await session.execute(
            select(User).where(User.username == "zhangsan")
        )).scalar_one()
        user_id = user.id

    # 认证中间件经 get_session 读 Redis 会话 → 伪造已登录
    async def _fake_get_session(session_id):
        return {"user_id": str(user_id), "username": "zhangsan"}

    monkeypatch.setattr("agent.auth.middleware.get_session", _fake_get_session)

    # 持久化层默认工厂指向内存 SQLite（不触碰真实 PG）
    monkeypatch.setattr(
        "agent.db.engine.get_session_factory", lambda: sqlite_factory
    )

    # mock 任务入队（不触碰真实 Redis）：默认回显传入 task_id
    from agent import app as app_module

    if enqueue_side_effect is not None:
        mock_enqueue = AsyncMock(side_effect=enqueue_side_effect)
    else:
        async def _echo_enqueue(**kwargs):
            return kwargs.get("task_id") or FAKE_TASK_ID

        mock_enqueue = AsyncMock(side_effect=_echo_enqueue)
    monkeypatch.setattr(app_module, "enqueue_task", mock_enqueue)

    client = TestClient(app_module.app)
    client.cookies.set("session_id", "fake-session-id")
    return client, user_id, mock_enqueue


async def _add_conversation(sqlite_factory, *, thread_id: str, user_id: int,
                            tenant_id: int, status: str = "completed") -> None:
    async with sqlite_factory() as session:
        session.add(Conversation(
            thread_id=thread_id,
            tenant_id=tenant_id,
            user_id=user_id,
            title="已有会话",
            status=status,
            reasoning_model="qwen-test",
        ))
        await session.commit()


class TestSubmitResearchPersistence:
    """POST /api/research 的持久化行为."""

    @pytest.mark.asyncio
    async def test_submit_200_creates_running_conversation(
        self, monkeypatch, sqlite_factory
    ):
        """提交成功：200 + 会话 running、human 已落库（先落库后入队，D3）."""
        client, user_id, mock_enqueue = await _setup_client(monkeypatch, sqlite_factory)

        resp = client.post("/api/research", json=SUBMIT_BODY)

        assert resp.status_code == 200
        payload = resp.json()
        task_id = payload["task_id"]
        assert len(task_id) == 36  # 服务端生成的 UUID
        assert payload == {
            "task_id": task_id,
            "stream_url": f"/api/research/{task_id}/stream",
        }

        # 入队参数透传：入队前已生成 task_id 并落库
        mock_enqueue.assert_awaited_once()
        assert mock_enqueue.await_args.kwargs["reasoning_model"] == "qwen-test"
        assert mock_enqueue.await_args.kwargs["task_id"] == task_id

        # 会话与消息已落库
        async with sqlite_factory() as session:
            conv = (await session.execute(
                select(Conversation).where(Conversation.thread_id == task_id)
            )).scalar_one()
            assert conv.status == "running"
            assert conv.user_id == user_id
            assert conv.title == "分析AI芯片市场趋势"
            assert conv.reasoning_model == "qwen-test"

            msgs = (await session.execute(select(Message))).scalars().all()
            assert len(msgs) == 1
            assert msgs[0].role == "human"
            assert msgs[0].content == "分析AI芯片市场趋势"
            assert msgs[0].client_message_id == "1"
            assert msgs[0].seq == 1

    @pytest.mark.asyncio
    async def test_enqueue_failure_503_without_conversation(
        self, monkeypatch, sqlite_factory
    ):
        """入队失败：503，补偿清理刚落的会话行（spec：入队成功才创建会话）."""
        client, _, _ = await _setup_client(
            monkeypatch, sqlite_factory,
            enqueue_side_effect=RuntimeError("redis 不可用"),
        )

        resp = client.post("/api/research", json=SUBMIT_BODY)

        assert resp.status_code == 503
        async with sqlite_factory() as session:
            conv_count = (await session.execute(
                select(func.count()).select_from(Conversation)
            )).scalar()
            msg_count = (await session.execute(
                select(func.count()).select_from(Message)
            )).scalar()
        assert conv_count == 0
        assert msg_count == 0

    @pytest.mark.asyncio
    async def test_persist_failure_still_200(self, monkeypatch, sqlite_factory):
        """persist_submit 抛异常：仍 200（写库失败不阻断受理，设计 D8 降级）."""
        client, _, _ = await _setup_client(monkeypatch, sqlite_factory)

        boom = AsyncMock(side_effect=RuntimeError("db 不可用"))
        monkeypatch.setattr("agent.db.persistence.persist_submit", boom)

        resp = client.post("/api/research", json=SUBMIT_BODY)

        assert resp.status_code == 200
        assert resp.json()["task_id"]
        boom.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_unauthenticated_401(self, monkeypatch, sqlite_factory):
        """未登录（无 session cookie）：401，不触达入队与写库."""
        client, _, mock_enqueue = await _setup_client(monkeypatch, sqlite_factory)
        client.cookies.clear()

        resp = client.post("/api/research", json=SUBMIT_BODY)

        assert resp.status_code == 401
        mock_enqueue.assert_not_awaited()


class TestSubmitOwnershipAndStream:
    """客户端回传 task_id 的归属校验 + SSE 流归属校验（M1/m6）."""

    @pytest.mark.asyncio
    async def test_foreign_task_id_returns_404_without_enqueue(
        self, monkeypatch, sqlite_factory
    ):
        """携带他人会话 task_id 提交：404，不入队、不改写他人会话."""
        client, _, mock_enqueue = await _setup_client(monkeypatch, sqlite_factory)
        async with sqlite_factory() as session:
            lisi = (await session.execute(
                select(User).where(User.username == "lisi")
            )).scalar_one()
            lisi_id, lisi_tenant = lisi.id, lisi.tenant_id
        await _add_conversation(
            sqlite_factory, thread_id="foreign-thread",
            user_id=lisi_id, tenant_id=lisi_tenant,
        )

        body = {**SUBMIT_BODY, "task_id": "foreign-thread"}
        resp = client.post("/api/research", json=body)

        assert resp.status_code == 404
        assert resp.json() == {"error": "会话不存在"}
        mock_enqueue.assert_not_awaited()
        async with sqlite_factory() as session:
            conv = (await session.execute(
                select(Conversation).where(Conversation.thread_id == "foreign-thread")
            )).scalar_one()
            assert conv.status == "completed"
            assert await _count_messages(session) == 0

    @pytest.mark.asyncio
    async def test_missing_task_id_returns_404_and_does_not_resurrect(
        self, monkeypatch, sqlite_factory
    ):
        """已删除会话的 task_id 再次提交：404，不重建会话行（m6）."""
        client, _, mock_enqueue = await _setup_client(monkeypatch, sqlite_factory)
        body = {**SUBMIT_BODY, "task_id": "deleted-thread"}

        resp = client.post("/api/research", json=body)

        assert resp.status_code == 404
        mock_enqueue.assert_not_awaited()
        async with sqlite_factory() as session:
            assert (await session.execute(
                select(func.count()).select_from(Conversation)
            )).scalar() == 0

    @pytest.mark.asyncio
    async def test_own_followup_reuses_conversation_and_appends(
        self, monkeypatch, sqlite_factory
    ):
        """回传本人会话 task_id：200，复用原会话并追加新 human 消息."""
        client, user_id, mock_enqueue = await _setup_client(monkeypatch, sqlite_factory)
        async with sqlite_factory() as session:
            tenant_id = (await session.execute(
                select(User.tenant_id).where(User.id == user_id)
            )).scalar_one()
        await _add_conversation(
            sqlite_factory, thread_id="own-thread",
            user_id=user_id, tenant_id=tenant_id, status="completed",
        )
        body = {
            **SUBMIT_BODY,
            "task_id": "own-thread",
            "messages": [
                {"type": "human", "content": "分析AI芯片市场趋势", "id": "1"},
                {"type": "human", "content": "继续追问", "id": "2"},
            ],
        }

        resp = client.post("/api/research", json=body)

        assert resp.status_code == 200
        assert resp.json()["task_id"] == "own-thread"
        mock_enqueue.assert_awaited_once()
        assert mock_enqueue.await_args.kwargs["task_id"] == "own-thread"
        async with sqlite_factory() as session:
            conv = (await session.execute(
                select(Conversation).where(Conversation.thread_id == "own-thread")
            )).scalar_one()
            assert conv.status == "running"

    @pytest.mark.asyncio
    async def test_stream_foreign_task_returns_404(
        self, monkeypatch, sqlite_factory
    ):
        """订阅他人会话事件流：404（防越权订阅）."""
        from agent import app as app_module

        client, _, _ = await _setup_client(monkeypatch, sqlite_factory)

        async def _empty_events(task_id, last_event_id="0"):
            if False:  # pragma: no cover - 空异步生成器
                yield ""

        monkeypatch.setattr(app_module, "read_task_events", _empty_events)
        async with sqlite_factory() as session:
            lisi = (await session.execute(
                select(User).where(User.username == "lisi")
            )).scalar_one()
            lisi_id, lisi_tenant = lisi.id, lisi.tenant_id
        await _add_conversation(
            sqlite_factory, thread_id="foreign-stream",
            user_id=lisi_id, tenant_id=lisi_tenant,
        )

        resp = client.get("/api/research/foreign-stream/stream")

        assert resp.status_code == 404

    @pytest.mark.asyncio
    async def test_stream_missing_conversation_allowed(
        self, monkeypatch, sqlite_factory
    ):
        """会话行缺失（进行中会话被删除）：事件流直播不受影响（spec）."""
        from agent import app as app_module

        client, _, _ = await _setup_client(monkeypatch, sqlite_factory)

        async def _empty_events(task_id, last_event_id="0"):
            if False:  # pragma: no cover - 空异步生成器
                yield ""

        monkeypatch.setattr(app_module, "read_task_events", _empty_events)

        resp = client.get("/api/research/deleted-running/stream")

        assert resp.status_code == 200


async def _count_messages(session) -> int:
    return (await session.execute(
        select(func.count()).select_from(Message)
    )).scalar()
