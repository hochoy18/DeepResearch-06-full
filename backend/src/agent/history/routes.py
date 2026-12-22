"""会话历史查询路由（只读路径，tasks 3.1）.

- 鉴权完全复用 AuthMiddleware：/api/conversations* 不在白名单，自动要求登录；
  request.state.user_id 由中间件注入，本模块不写任何鉴权代码；
- 会话不存在与非本人统一 404 {"error": "会话不存在"}（设计 D12，防枚举）；
- 会话工厂走模块级 get_session_factory 调用点，测试可 monkeypatch 指向 SQLite。
"""
from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from agent.db.engine import get_session_factory
from agent.history import service
from agent.history.service import DEFAULT_PAGE_SIZE

router = APIRouter()

_NOT_FOUND_BODY = {"error": "会话不存在"}


@router.get("/api/conversations")
async def list_conversations(request: Request, limit: int = DEFAULT_PAGE_SIZE,
                             offset: int = 0):
    """本人会话分页列表：updated_at 倒序，limit 默认 50、上限 100."""
    user_id = request.state.user_id
    async with get_session_factory()() as session:
        data = await service.list_conversations(session, user_id,
                                                limit=limit, offset=offset)
    return JSONResponse(content=data)


@router.get("/api/conversations/{thread_id}/messages")
async def get_conversation_messages(request: Request, thread_id: str):
    """会话摘要 + 全部消息（seq 升序）；不存在或非本人统一 404."""
    user_id = request.state.user_id
    async with get_session_factory()() as session:
        detail = await service.get_conversation_detail(session, user_id, thread_id)
    if detail is None:
        return JSONResponse(content=_NOT_FOUND_BODY, status_code=404)
    return JSONResponse(content={"thread_id": thread_id, **detail})


@router.delete("/api/conversations/{thread_id}")
async def delete_conversation(request: Request, thread_id: str):
    """删除本人会话（消息 FK 级联）；不清理 checkpoint（PostgreSQL 长期保留，ADR-014）."""
    user_id = request.state.user_id
    async with get_session_factory()() as session:
        deleted = await service.delete_conversation(session, user_id, thread_id)
    if not deleted:
        return JSONResponse(content=_NOT_FOUND_BODY, status_code=404)
    return JSONResponse(content={"deleted": True, "thread_id": thread_id})
