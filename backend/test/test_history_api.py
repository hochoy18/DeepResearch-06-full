"""会话历史查询 API 测试（tasks 3.3）.

测试内自行组装 FastAPI + AuthMiddleware + history.router（不改 app.py，
3.2 的路由挂载留给集成阶段）：
- 认证：monkeypatch ``agent.auth.middleware.get_session`` 绕过 Redis，
  返回结构对齐 ``agent.auth.session.get_session``（user_id 为字符串）；
- DB：monkeypatch ``agent.history.routes.get_session_factory`` 指向
  conftest 的 sqlite_factory（设计 D14，单事件循环内直连内存库）。

注意：SQLite 把 server_default=func.now() 渲染成秒级 CURRENT_TIMESTAMP，
排序用例一律显式写入固定 created_at/updated_at，不依赖种子默认值
（地基 code-review 已知边界，防偶发 flake）。
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from agent.db.models import Conversation, Message, Tenant, User

API = "/api/conversations"

# 列表条目的字段契约（与前端并行终端共用，不得偏移）
LIST_ITEM_KEYS = {
    "thread_id", "title", "status", "reasoning_model",
    "message_count", "created_at", "updated_at",
}


# ═══════════════════════════════════════════════════════════════════════
# 种子辅助
# ═══════════════════════════════════════════════════════════════════════

async def _seed_users(factory) -> tuple[int, int, int]:
    """默认租户 + zhangsan/lisi 两用户，返回 (tenant_id, zhangsan_id, lisi_id)."""
    async with factory() as session:
        tenant = Tenant(name="默认", slug="default")
        session.add(tenant)
        await session.flush()
        zhangsan = User(tenant_id=tenant.id, username="zhangsan", password="x")
        lisi = User(tenant_id=tenant.id, username="lisi", password="x")
        session.add_all([zhangsan, lisi])
        await session.commit()
        return tenant.id, zhangsan.id, lisi.id


def _dt(day: int, hour: int = 12) -> datetime:
    """2025 年 1 月的显式时间戳（规避 SQLite 秒级 server_default 并列）."""
    return datetime(2025, 1, day, hour, 0, 0, tzinfo=UTC)


async def _add_conversation(factory, *, thread_id: str, user_id: int, tenant_id: int,
                            title: str = "测试会话", status: str = "completed",
                            reasoning_model: str = "qwen-test",
                            created: datetime | None = None,
                            updated: datetime | None = None) -> None:
    """插入一条会话；created/updated 显式赋值保证排序确定性."""
    async with factory() as session:
        conv = Conversation(thread_id=thread_id, tenant_id=tenant_id, user_id=user_id,
                            title=title, status=status, reasoning_model=reasoning_model)
        if created is not None:
            conv.created_at = created
        if updated is not None:
            conv.updated_at = updated
        session.add(conv)
        await session.commit()


async def _add_message(factory, conversation_id: str, *, role: str = "human",
                       content: str = "你好", client_message_id: str | None = None,
                       seq: int = 1, meta: dict | None = None) -> str:
    """插入一条消息，返回其服务端 id."""
    msg_id = str(uuid.uuid4())
    async with factory() as session:
        session.add(Message(id=msg_id, conversation_id=conversation_id, role=role,
                            content=content, client_message_id=client_message_id,
                            seq=seq, meta=meta))
        await session.commit()
    return msg_id


# ═══════════════════════════════════════════════════════════════════════
# fixtures
# ═══════════════════════════════════════════════════════════════════════

@pytest.fixture
def auth_holder():
    """伪造登录态的指向；测试内改 user_id 即切换身份（None = 会话无效）."""
    return {"user_id": None, "username": None}


def _login(auth_holder, user_id: int, username: str = "zhangsan") -> None:
    auth_holder["user_id"] = user_id
    auth_holder["username"] = username


@pytest.fixture
def app(auth_holder, monkeypatch, sqlite_factory):
    """组装测试应用：AuthMiddleware + history.router（不触碰 app.py）."""
    from fastapi import FastAPI

    from agent.auth.middleware import AuthMiddleware
    from agent.history import router as history_router
    from agent.history import routes as history_routes

    # DB：history 路由的会话工厂指向内存 SQLite
    monkeypatch.setattr(history_routes, "get_session_factory", lambda: sqlite_factory)

    # 认证：绕过 Redis，返回结构参照 agent.auth.session.get_session
    async def _fake_get_session(session_id):
        if auth_holder["user_id"] is None:
            return None
        return {
            "user_id": str(auth_holder["user_id"]),
            "username": auth_holder["username"],
        }

    monkeypatch.setattr("agent.auth.middleware.get_session", _fake_get_session)

    app = FastAPI()
    app.add_middleware(AuthMiddleware)
    app.include_router(history_router)
    return app


@pytest_asyncio.fixture
async def client(app):
    """携带 session_id Cookie 的异步客户端（身份由 auth_holder 控制）."""
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test",
                           cookies={"session_id": "test-session"}) as c:
        yield c


@pytest_asyncio.fixture
async def anon_client(app):
    """无 Cookie 的匿名客户端（未登录 401 用例）."""
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


# ═══════════════════════════════════════════════════════════════════════
# GET /api/conversations — 列表
# ═══════════════════════════════════════════════════════════════════════

class TestListConversations:
    """列表仅本人、updated_at DESC、limit/offset 与 total（spec: 会话列表查询）."""

    @pytest.mark.asyncio
    async def test_list_only_own_ordered_desc(self, sqlite_factory, client, auth_holder):
        """仅返回本人会话，按 updated_at 倒序，附 total 与 message_count."""
        tenant_id, uid_z, uid_l = await _seed_users(sqlite_factory)
        _login(auth_holder, uid_z)
        await _add_conversation(sqlite_factory, thread_id="t-old", user_id=uid_z,
                                tenant_id=tenant_id, title="最旧",
                                created=_dt(1), updated=_dt(1))
        await _add_conversation(sqlite_factory, thread_id="t-new", user_id=uid_z,
                                tenant_id=tenant_id, title="最新",
                                created=_dt(1), updated=_dt(3))
        await _add_conversation(sqlite_factory, thread_id="t-mid", user_id=uid_z,
                                tenant_id=tenant_id, title="中间",
                                created=_dt(1), updated=_dt(2))
        # 他人会话时间最新，也不得出现在本人列表
        await _add_conversation(sqlite_factory, thread_id="t-other", user_id=uid_l,
                                tenant_id=tenant_id, title="别人的",
                                created=_dt(9), updated=_dt(9))
        await _add_message(sqlite_factory, "t-new", seq=1, client_message_id="1")
        await _add_message(sqlite_factory, "t-new", role="ai", content="答",
                           seq=2, client_message_id="lc-1")

        resp = await client.get(API)
        assert resp.status_code == 200
        data = resp.json()
        assert data["total"] == 3
        assert [i["thread_id"] for i in data["items"]] == ["t-new", "t-mid", "t-old"]

        first = data["items"][0]
        assert set(first) == LIST_ITEM_KEYS
        assert first["title"] == "最新"
        assert first["status"] == "completed"
        assert first["reasoning_model"] == "qwen-test"
        assert first["message_count"] == 2
        assert first["created_at"].startswith("2025-01-01")
        assert first["updated_at"].startswith("2025-01-03")
        # 无消息的会话 message_count=0（相关子查询而非缺省 None）
        assert data["items"][1]["message_count"] == 0

    @pytest.mark.asyncio
    async def test_tie_break_by_thread_id(self, sqlite_factory, client, auth_holder):
        """updated_at 并列时按 thread_id 升序（ORDER BY updated_at DESC, thread_id）."""
        tenant_id, uid_z, _ = await _seed_users(sqlite_factory)
        _login(auth_holder, uid_z)
        same = _dt(5)
        await _add_conversation(sqlite_factory, thread_id="t-b", user_id=uid_z,
                                tenant_id=tenant_id, created=same, updated=same)
        await _add_conversation(sqlite_factory, thread_id="t-a", user_id=uid_z,
                                tenant_id=tenant_id, created=same, updated=same)

        resp = await client.get(API)
        assert [i["thread_id"] for i in resp.json()["items"]] == ["t-a", "t-b"]

    @pytest.mark.asyncio
    async def test_limit_offset_pagination(self, sqlite_factory, client, auth_holder):
        """limit/offset 分页正确，total 恒为本人全量数."""
        tenant_id, uid_z, _ = await _seed_users(sqlite_factory)
        _login(auth_holder, uid_z)
        for day, tid in [(1, "t-1"), (2, "t-2"), (3, "t-3")]:
            await _add_conversation(sqlite_factory, thread_id=tid, user_id=uid_z,
                                    tenant_id=tenant_id, created=_dt(day), updated=_dt(day))

        page1 = (await client.get(API, params={"limit": 2, "offset": 0})).json()
        assert page1["total"] == 3
        assert [i["thread_id"] for i in page1["items"]] == ["t-3", "t-2"]

        page2 = (await client.get(API, params={"limit": 2, "offset": 2})).json()
        assert page2["total"] == 3
        assert [i["thread_id"] for i in page2["items"]] == ["t-1"]

        beyond = (await client.get(API, params={"limit": 2, "offset": 10})).json()
        assert beyond["total"] == 3 and beyond["items"] == []

    @pytest.mark.asyncio
    async def test_limit_default_50_clamped_to_100(self, sqlite_factory, client,
                                                   auth_holder):
        """分页 limit 默认 50；超出上限钳到 100 而非报错."""
        tenant_id, uid_z, _ = await _seed_users(sqlite_factory)
        _login(auth_holder, uid_z)
        async with sqlite_factory() as session:
            for n in range(101):
                session.add(Conversation(
                    thread_id=f"t-{n:03d}", tenant_id=tenant_id, user_id=uid_z,
                    title=f"会话{n}", status="completed",
                    created_at=_dt(1, n % 24), updated_at=_dt(1, n % 24),
                ))
            await session.commit()

        default_page = (await client.get(API)).json()
        assert default_page["total"] == 101
        assert len(default_page["items"]) == 50

        clamped = (await client.get(API, params={"limit": 500})).json()
        assert clamped["total"] == 101
        assert len(clamped["items"]) == 100


# ═══════════════════════════════════════════════════════════════════════
# GET /api/conversations/{thread_id}/messages — 历史消息
# ═══════════════════════════════════════════════════════════════════════

MESSAGE_KEYS = {"id", "client_id", "type", "content", "seq", "created_at", "metadata"}
CONVERSATION_KEYS = {"title", "status", "reasoning_model", "created_at", "updated_at"}


class TestConversationMessages:
    """会话摘要 + seq 升序消息（spec: 历史消息查询 / 统一 404）."""

    @pytest.mark.asyncio
    async def test_detail_structure_and_seq_order(self, sqlite_factory, client,
                                                  auth_holder):
        """结构逐项对齐契约：type=role 直出、client_id、metadata 原样透出、seq 升序."""
        tenant_id, uid_z, _ = await _seed_users(sqlite_factory)
        _login(auth_holder, uid_z)
        await _add_conversation(sqlite_factory, thread_id="t-1", user_id=uid_z,
                                tenant_id=tenant_id, title="研究AI芯片市场",
                                status="paused", reasoning_model="qwen-plus",
                                created=_dt(1), updated=_dt(2))
        sources = [{"url": "https://a.com", "title": "来源A"}]
        # 故意乱序插入（seq=3 → 1 → 2），断言响应按 seq 升序
        final_id = await _add_message(sqlite_factory, "t-1", role="ai", content="# 报告",
                                      client_message_id="lc-3", seq=3,
                                      meta={"kind": "final", "sources": sources,
                                            "model": "qwen-plus", "elapsed_ms": 1234})
        human_id = await _add_message(sqlite_factory, "t-1", role="human",
                                      content="研究AI芯片市场", client_message_id="1",
                                      seq=1)
        await _add_message(sqlite_factory, "t-1", role="ai", content="# 计划",
                           client_message_id="lc-2", seq=2, meta={"kind": "plan"})

        resp = await client.get(f"{API}/t-1/messages")
        assert resp.status_code == 200
        data = resp.json()
        assert data["thread_id"] == "t-1"

        assert set(data["conversation"]) == CONVERSATION_KEYS
        assert data["conversation"]["title"] == "研究AI芯片市场"
        assert data["conversation"]["status"] == "paused"
        assert data["conversation"]["reasoning_model"] == "qwen-plus"
        assert data["conversation"]["created_at"].startswith("2025-01-01")
        assert data["conversation"]["updated_at"].startswith("2025-01-02")

        messages = data["messages"]
        assert [m["seq"] for m in messages] == [1, 2, 3]
        for m in messages:
            assert set(m) == MESSAGE_KEYS

        m1, m2, m3 = messages
        assert m1["type"] == "human" and m1["client_id"] == "1"
        assert m1["id"] == human_id and m1["content"] == "研究AI芯片市场"
        assert m1["metadata"] is None
        assert m1["created_at"] is not None
        assert m2["type"] == "ai" and m2["metadata"] == {"kind": "plan"}
        assert m3["type"] == "ai" and m3["id"] == final_id
        # metadata.sources 原样透出（JSONB/JSON 列内容不加工）
        assert m3["metadata"]["sources"] == sources
        assert m3["metadata"]["kind"] == "final"
        assert m3["metadata"]["elapsed_ms"] == 1234

    @pytest.mark.asyncio
    async def test_foreign_and_missing_404_indistinguishable(self, sqlite_factory,
                                                             client, auth_holder):
        """他人会话与不存在会话统一 404，响应体完全一致（防枚举）."""
        tenant_id, uid_z, uid_l = await _seed_users(sqlite_factory)
        _login(auth_holder, uid_z)
        await _add_conversation(sqlite_factory, thread_id="t-other", user_id=uid_l,
                                tenant_id=tenant_id, created=_dt(1), updated=_dt(1))

        r_foreign = await client.get(f"{API}/t-other/messages")
        r_missing = await client.get(f"{API}/no-such-thread/messages")
        assert r_foreign.status_code == 404
        assert r_missing.status_code == 404
        assert r_foreign.json() == {"error": "会话不存在"}
        assert r_foreign.json() == r_missing.json()


# ═══════════════════════════════════════════════════════════════════════
# DELETE /api/conversations/{thread_id} — 删除
# ═══════════════════════════════════════════════════════════════════════

class TestDeleteConversation:
    """删除本人会话级联清消息；他人/不存在统一 404（spec: 会话删除）."""

    @pytest.mark.asyncio
    async def test_delete_own_cascades_messages(self, sqlite_factory, client,
                                                auth_holder):
        """本人删除成功，消息靠 FK ON DELETE CASCADE 清空，列表不再出现."""
        from sqlalchemy import func, select

        tenant_id, uid_z, _ = await _seed_users(sqlite_factory)
        _login(auth_holder, uid_z)
        await _add_conversation(sqlite_factory, thread_id="t-1", user_id=uid_z,
                                tenant_id=tenant_id, created=_dt(1), updated=_dt(1))
        await _add_message(sqlite_factory, "t-1", seq=1, client_message_id="1")
        await _add_message(sqlite_factory, "t-1", role="ai", content="答",
                           seq=2, client_message_id="lc-1")

        resp = await client.delete(f"{API}/t-1")
        assert resp.status_code == 200
        assert resp.json() == {"deleted": True, "thread_id": "t-1"}

        # DB 层验证：会话行删除、消息级联清空（sqlite_factory 已开 PRAGMA foreign_keys）
        async with sqlite_factory() as session:
            conv_count = (await session.execute(
                select(func.count()).select_from(Conversation))).scalar()
            msg_count = (await session.execute(
                select(func.count()).select_from(Message))).scalar()
        assert conv_count == 0 and msg_count == 0

        # 删除后列表与详情均不再可见
        assert (await client.get(API)).json()["total"] == 0
        assert (await client.get(f"{API}/t-1/messages")).status_code == 404

    @pytest.mark.asyncio
    async def test_delete_running_conversation_allowed(self, sqlite_factory, client,
                                                       auth_holder):
        """进行中的会话同样允许删除，立即生效（spec: 删除进行中的会话）."""
        tenant_id, uid_z, _ = await _seed_users(sqlite_factory)
        _login(auth_holder, uid_z)
        await _add_conversation(sqlite_factory, thread_id="t-run", user_id=uid_z,
                                tenant_id=tenant_id, status="running",
                                created=_dt(1), updated=_dt(1))
        await _add_message(sqlite_factory, "t-run", seq=1, client_message_id="1")

        resp = await client.delete(f"{API}/t-run")
        assert resp.status_code == 200
        assert resp.json() == {"deleted": True, "thread_id": "t-run"}
        assert (await client.get(API)).json()["total"] == 0

    @pytest.mark.asyncio
    async def test_delete_foreign_or_missing_404(self, sqlite_factory, client,
                                                 auth_holder):
        """他人会话与不存在会话统一 404，且他人数据分毫未动."""
        from sqlalchemy import func, select

        tenant_id, uid_z, uid_l = await _seed_users(sqlite_factory)
        _login(auth_holder, uid_z)
        await _add_conversation(sqlite_factory, thread_id="t-other", user_id=uid_l,
                                tenant_id=tenant_id, created=_dt(1), updated=_dt(1))
        await _add_message(sqlite_factory, "t-other", seq=1, client_message_id="1")

        r_foreign = await client.delete(f"{API}/t-other")
        r_missing = await client.delete(f"{API}/no-such-thread")
        assert r_foreign.status_code == 404
        assert r_missing.status_code == 404
        assert r_foreign.json() == {"error": "会话不存在"}
        assert r_foreign.json() == r_missing.json()

        # 他人会话与消息未被误删
        async with sqlite_factory() as session:
            conv_count = (await session.execute(
                select(func.count()).select_from(Conversation))).scalar()
            msg_count = (await session.execute(
                select(func.count()).select_from(Message))).scalar()
        assert conv_count == 1 and msg_count == 1


# ═══════════════════════════════════════════════════════════════════════
# 认证（spec: 未登录访问 → 401 由中间件拦截）
# ═══════════════════════════════════════════════════════════════════════

class TestAuthRequired:
    """三个端点均不在白名单，未登录统一被 AuthMiddleware 拦截为 401."""

    @pytest.mark.asyncio
    async def test_unauthenticated_401(self, anon_client):
        """未携带登录会话访问三个端点均 401."""
        assert (await anon_client.get(API)).status_code == 401
        assert (await anon_client.get(f"{API}/t-1/messages")).status_code == 401
        assert (await anon_client.delete(f"{API}/t-1")).status_code == 401
