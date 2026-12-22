"""会话历史纯查询服务：签名带 session、不含 HTTP 逻辑，便于单测直调.

归属语义（设计 D12）：所有查询都带 user_id 条件——「不存在」与「非本人」
在本层不可区分（返回 None / False），由 routes 统一映射为 404，防枚举探测。
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent.db.models import Conversation, Message

DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 100


def _iso(dt: datetime | None) -> str | None:
    """时间戳统一输出 ISO 8601 字符串（JSON 可序列化）."""
    return dt.isoformat() if dt is not None else None


def _summary(conv: Conversation) -> dict:
    """会话摘要（标题/状态/模型/创建与更新时间）."""
    return {
        "title": conv.title,
        "status": conv.status,
        "reasoning_model": conv.reasoning_model,
        "created_at": _iso(conv.created_at),
        "updated_at": _iso(conv.updated_at),
    }


async def list_conversations(
    session: AsyncSession,
    user_id: int,
    limit: int = DEFAULT_PAGE_SIZE,
    offset: int = 0,
) -> dict:
    """分页查询本人会话列表（spec: 会话列表查询）.

    - WHERE user_id 限定本人；ORDER BY updated_at DESC, thread_id；
    - limit 默认 50、上限钳到 100（超出不报错），offset 钳到 >= 0；
    - message_count 用相关子查询随列表一次取回（设计 D12）；
    - total 为本人会话全量数（与分页无关）。
    """
    limit = max(1, min(limit, MAX_PAGE_SIZE))
    offset = max(0, offset)

    total = (
        await session.execute(
            select(func.count())
            .select_from(Conversation)
            .where(Conversation.user_id == user_id)
        )
    ).scalar_one()

    message_count_sq = (
        select(func.count(Message.id))
        .where(Message.conversation_id == Conversation.thread_id)
        .correlate(Conversation)
        .scalar_subquery()
    )
    rows = (
        await session.execute(
            select(Conversation, message_count_sq)
            .where(Conversation.user_id == user_id)
            .order_by(Conversation.updated_at.desc(), Conversation.thread_id)
            .limit(limit)
            .offset(offset)
        )
    ).all()

    items = [
        {
            "thread_id": conv.thread_id,
            "title": conv.title,
            "status": conv.status,
            "reasoning_model": conv.reasoning_model,
            "message_count": count,
            "created_at": _iso(conv.created_at),
            "updated_at": _iso(conv.updated_at),
        }
        for conv, count in rows
    ]
    return {"total": total, "items": items}


async def get_conversation_detail(
    session: AsyncSession,
    user_id: int,
    thread_id: str,
) -> dict | None:
    """查询会话摘要与全部消息（spec: 历史消息查询）.

    - 消息按 seq 升序；type 由 role 直出（human/ai）；
    - client_id = client_message_id；metadata = meta 列内容原样透出；
    - 不存在或非本人返回 None（routes 层统一 404，两者不可区分）。
    """
    conv = (
        await session.execute(
            select(Conversation).where(
                Conversation.thread_id == thread_id,
                Conversation.user_id == user_id,
            )
        )
    ).scalar_one_or_none()
    if conv is None:
        return None

    messages = (
        await session.execute(
            select(Message)
            .where(Message.conversation_id == thread_id)
            .order_by(Message.seq.asc())
        )
    ).scalars().all()

    return {
        "conversation": _summary(conv),
        "messages": [
            {
                "id": msg.id,
                "client_id": msg.client_message_id,
                "type": msg.role,
                "content": msg.content,
                "seq": msg.seq,
                "created_at": _iso(msg.created_at),
                "metadata": msg.meta,
            }
            for msg in messages
        ],
    }


async def delete_conversation(
    session: AsyncSession,
    user_id: int,
    thread_id: str,
) -> bool:
    """删除本人会话（spec: 会话删除），成功返回 True.

    - 消息靠 FK ON DELETE CASCADE 级联删除，本层不逐条清理；
    - 不存在或非本人返回 False（routes 层统一 404，两者不可区分）；
    - 对 running 会话同样允许删除：worker 后续落库因行缺失优雅降级（设计 D8）；
    - checkpoint（PostgreSQL）不主动清理，长期保留（容量清理独立跟踪，ADR-014 / issue #3）。
    """
    conv = (
        await session.execute(
            select(Conversation).where(
                Conversation.thread_id == thread_id,
                Conversation.user_id == user_id,
            )
        )
    ).scalar_one_or_none()
    if conv is None:
        return False
    await session.delete(conv)
    await session.commit()
    return True
