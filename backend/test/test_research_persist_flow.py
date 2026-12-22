"""提交入口 → 持久化流程测试（tasks 2.5）.

TestClient 挂真实 FastAPI app（不进 lifespan，避免启动 worker/触碰 Redis）：
  - monkeypatch agent.auth.middleware.get_session 伪造已登录；
  - monkeypatch agent.app.enqueue_task mock 入队；
  - monkeypatch agent.db.engine.get_session_factory 把持久化层的默认
    会话工厂指向内存 SQLite（persistence 函数内惰性 import，补丁生效）。

验证提交链路的会话落库与降级语义（设计 D3/D8，spec「数据库故障降级」）。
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

    # mock 任务入队（不触碰真实 Redis）
    from agent import app as app_module

    if enqueue_side_effect is not None:
        mock_enqueue = AsyncMock(side_effect=enqueue_side_effect)
    else:
        mock_enqueue = AsyncMock(return_value=FAKE_TASK_ID)
    monkeypatch.setattr(app_module, "enqueue_task", mock_enqueue)

    client = TestClient(app_module.app)
    client.cookies.set("session_id", "fake-session-id")
    return client, user_id, mock_enqueue


class TestSubmitResearchPersistence:
    """POST /api/research 的持久化行为."""

    @pytest.mark.asyncio
    async def test_submit_200_creates_running_conversation(
        self, monkeypatch, sqlite_factory
    ):
        """提交成功：200 + 响应体不变，会话 running、human 已落库（spec：首次提交创建会话）."""
        client, user_id, mock_enqueue = await _setup_client(monkeypatch, sqlite_factory)

        resp = client.post("/api/research", json=SUBMIT_BODY)

        assert resp.status_code == 200
        assert resp.json() == {
            "task_id": FAKE_TASK_ID,
            "stream_url": f"/api/research/{FAKE_TASK_ID}/stream",
        }

        # 入队参数透传（前端未回传 task_id → 空串由后端生成，此处被 mock）
        mock_enqueue.assert_awaited_once()
        assert mock_enqueue.await_args.kwargs["reasoning_model"] == "qwen-test"
        assert mock_enqueue.await_args.kwargs["task_id"] == ""

        # 会话与消息已落库
        async with sqlite_factory() as session:
            conv = (await session.execute(
                select(Conversation).where(Conversation.thread_id == FAKE_TASK_ID)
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
        """入队失败：503，且不落任何会话行（先入队、后写库）."""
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
        assert resp.json()["task_id"] == FAKE_TASK_ID
        boom.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_unauthenticated_401(self, monkeypatch, sqlite_factory):
        """未登录（无 session cookie）：401，不触达入队与写库."""
        client, _, mock_enqueue = await _setup_client(monkeypatch, sqlite_factory)
        client.cookies.clear()

        resp = client.post("/api/research", json=SUBMIT_BODY)

        assert resp.status_code == 401
        mock_enqueue.assert_not_awaited()
