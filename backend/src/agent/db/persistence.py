"""会话与消息持久化层（写入路径，ADR-013 / 设计 D2-D9）.

三个写入函数覆盖会话生命周期：
  - persist_submit：提交入口 — 会话 upsert + human 消息幂等落库（D2/D3）
  - persist_ai_message：worker — AI 最终报告 / plan 消息落库（D3/D4/D5）
  - mark_conversation_status：worker — 会话状态机流转
  - discard_new_conversation：提交入口补偿 — 新会话入队失败时清理已落库行

统一约定：
  - 全部自开 session（session_factory 可注入，默认 get_session_factory()）；
  - 写库失败绝不抛出：捕获异常记 logger.warning 后返回（D8 降级语义，
    唯一约束仍建、作并发兜底）；
  - ORM update() 不触发 onupdate，所有 UPDATE 显式 updated_at=func.now()。
"""
from __future__ import annotations

import uuid

from loguru import logger
from sqlalchemy import delete, func, select, update

from agent.db.models import Conversation, Message, User


def _default_factory(session_factory):
    """惰性取全局会话工厂（函数内 import，便于测试 monkeypatch）."""
    if session_factory is not None:
        return session_factory
    from agent.db.engine import get_session_factory
    return get_session_factory()


async def persist_submit(
    user_id: int,
    thread_id: str,
    messages: list[dict],
    reasoning_model: str,
    session_factory=None,
    allow_create: bool = True,
) -> None:
    """提交研究任务时持久化：会话 upsert + human 消息幂等落库.

    - 会话不存在且 allow_create=True → INSERT（status=running、title=首条
      human 内容 strip 后截断 256 字符、冗余携带 tenant_id（D7））；
    - 会话不存在且 allow_create=False（客户端回传的旧会话标识）→ 跳过写入
      （会话已被删除时不复活，m6）；
    - 会话已存在 → 仅当归属当前用户才 UPDATE status/reasoning_model/
      updated_at，不重建、不改 title（spec：复用会话不重建 / 归属校验）；
      归属其他用户 → 跳过（M1：禁止跨用户写入）；
    - 消息判重（D2 先查后插）：先查该会话已存在的 client_message_id 集合，
      只插集合之外的 type==human 消息，seq 从 MAX(seq)+1 起递增；
      AI 消息一律不由提交入口落库（由 worker 经 persist_ai_message 落）；
      无 id 的 human 正常落库（client_message_id=NULL）、不参与判重。
    """
    try:
        factory = _default_factory(session_factory)

        # 标题素材：第一条有内容的 human 消息（仅新建会话时使用）
        title = ""
        for m in messages or []:
            if m.get("type") == "human" and (m.get("content") or "").strip():
                title = m["content"].strip()[:256]
                break

        async with factory() as session:
            # ① 查用户所属租户（D7：反范式冗余携带，不改认证会话）
            tenant_id = (await session.execute(
                select(User.tenant_id).where(User.id == user_id)
            )).scalar_one_or_none()
            if tenant_id is None:
                logger.warning(
                    f"[持久化] 用户不存在或无租户，跳过会话写入 "
                    f"user_id={user_id} thread_id={thread_id}"
                )
                return

            # ② 会话 upsert（归属校验：仅本人会话可复用/写入）
            owner_id = (await session.execute(
                select(Conversation.user_id).where(
                    Conversation.thread_id == thread_id
                )
            )).scalar_one_or_none()
            if owner_id is None:
                if not allow_create:
                    logger.warning(
                        f"[持久化] 会话不存在且不允许新建（已删除？），跳过写入 "
                        f"user_id={user_id} thread_id={thread_id}"
                    )
                    return
                session.add(Conversation(
                    thread_id=thread_id,
                    tenant_id=tenant_id,
                    user_id=user_id,
                    title=title or None,
                    status="running",
                    reasoning_model=reasoning_model or None,
                ))
            elif owner_id != user_id:
                logger.warning(
                    f"[持久化] 会话归属不匹配，跳过写入 "
                    f"user_id={user_id} owner_id={owner_id} thread_id={thread_id}"
                )
                return
            else:
                # 已存在：只更新状态/模型/时间，不重建、不改 title
                await session.execute(
                    update(Conversation)
                    .where(
                        Conversation.thread_id == thread_id,
                        Conversation.user_id == user_id,
                    )
                    .values(
                        status="running",
                        reasoning_model=reasoning_model or None,
                        updated_at=func.now(),
                    )
                )

            # ③ 先查已存在的 client_message_id 集合与 MAX(seq)，再插新 human
            existing_ids = set((await session.execute(
                select(Message.client_message_id).where(
                    Message.conversation_id == thread_id,
                    Message.client_message_id.is_not(None),
                )
            )).scalars().all())
            max_seq = (await session.execute(
                select(func.max(Message.seq)).where(
                    Message.conversation_id == thread_id
                )
            )).scalar() or 0

            seq = max_seq
            for m in messages or []:
                if m.get("type") != "human":
                    continue  # AI 消息一律不由提交入口落库
                raw_id = m.get("id")
                client_message_id = str(raw_id) if raw_id is not None else None
                if client_message_id is not None and client_message_id in existing_ids:
                    continue  # 全量回传的历史消息，已落库 → 判重跳过
                seq += 1
                session.add(Message(
                    id=str(uuid.uuid4()),
                    conversation_id=thread_id,
                    role="human",
                    content=m.get("content") or "",
                    client_message_id=client_message_id,
                    seq=seq,
                ))

            await session.commit()
    except Exception as exc:
        # D8：写库失败绝不阻断研究链路（唯一约束兜底并发，IntegrityError 同样降级）
        logger.warning(
            f"[持久化] persist_submit 失败 thread_id={thread_id} "
            f"({type(exc).__name__}): {exc}"
        )


async def persist_ai_message(
    thread_id: str,
    content: str,
    lc_message_id: str,
    kind: str,
    sources: list | None = None,
    model: str = "",
    elapsed_ms: int = 0,
    session_factory=None,
) -> bool:
    """Worker 侧落库一条 AI 消息，返回是否写入成功.

    - kind="final"：meta={"kind": "final", "sources", "model",
      "elapsed_ms", "sources_count"}，并将会话置 completed（spec：完成时落库）；
    - kind="plan"：meta={"kind": "plan"}（D4：plan 必须持久化，
      刷新恢复后确认流程不断链），会话状态不动（paused 由调用方另行 mark）；
    - client_message_id=lc_message_id：与 checkpoint 内消息 id 对齐（D5），
      前端追问全量回传时 add_messages 按 id 去重；
    - 会话不存在（如进行中会话已被删除）→ warning 返回 False，不抛（D8）。
    """
    try:
        factory = _default_factory(session_factory)

        async with factory() as session:
            exists = (await session.execute(
                select(Conversation.thread_id).where(
                    Conversation.thread_id == thread_id
                )
            )).scalar_one_or_none()
            if exists is None:
                logger.warning(
                    f"[持久化] 会话不存在，跳过 AI 消息写入 "
                    f"thread_id={thread_id} kind={kind}"
                )
                return False

            if kind == "final":
                meta = {
                    "kind": "final",
                    "sources": sources or [],
                    "model": model,
                    "elapsed_ms": elapsed_ms,
                    "sources_count": len(sources or []),
                }
            else:
                meta = {"kind": "plan"}

            max_seq = (await session.execute(
                select(func.max(Message.seq)).where(
                    Message.conversation_id == thread_id
                )
            )).scalar() or 0

            session.add(Message(
                id=str(uuid.uuid4()),
                conversation_id=thread_id,
                role="ai",
                content=content,
                client_message_id=lc_message_id,
                seq=max_seq + 1,
                meta=meta,
            ))

            if kind == "final":
                # 完成时置 completed（显式 updated_at：ORM update 不触发 onupdate）
                await session.execute(
                    update(Conversation)
                    .where(Conversation.thread_id == thread_id)
                    .values(status="completed", updated_at=func.now())
                )

            await session.commit()
            return True
    except Exception as exc:
        logger.warning(
            f"[持久化] persist_ai_message 失败 thread_id={thread_id} kind={kind} "
            f"({type(exc).__name__}): {exc}"
        )
        return False


async def mark_conversation_status(
    thread_id: str,
    status: str,
    session_factory=None,
    unless_completed: bool = False,
) -> bool:
    """更新会话状态（running / paused / completed / failed），返回是否命中会话行.

    显式 updated_at=func.now()：ORM update() 不触发 onupdate。
    unless_completed=True 时不会覆盖已完成会话（防止落库完成后事件推送失败
    的错误分支把 completed 回写成 failed）。
    """
    try:
        factory = _default_factory(session_factory)

        async with factory() as session:
            stmt = (
                update(Conversation)
                .where(Conversation.thread_id == thread_id)
            )
            if unless_completed:
                stmt = stmt.where(Conversation.status != "completed")
            result = await session.execute(
                stmt.values(status=status, updated_at=func.now())
            )
            await session.commit()
            if result.rowcount == 0:
                logger.warning(
                    f"[持久化] mark_conversation_status 未命中会话 "
                    f"thread_id={thread_id} status={status}"
                )
                return False
            return True
    except Exception as exc:
        logger.warning(
            f"[持久化] mark_conversation_status 失败 thread_id={thread_id} "
            f"status={status} ({type(exc).__name__}): {exc}"
        )
        return False


async def discard_new_conversation(
    user_id: int,
    thread_id: str,
    session_factory=None,
) -> bool:
    """补偿清理：新建会话入队失败时删除刚落的会话行（消息随 FK 级联删除）.

    仅按 (thread_id, user_id) 删除本人会话；失败只记 warning（D8）。
    """
    try:
        factory = _default_factory(session_factory)

        async with factory() as session:
            result = await session.execute(
                delete(Conversation).where(
                    Conversation.thread_id == thread_id,
                    Conversation.user_id == user_id,
                )
            )
            await session.commit()
            return result.rowcount > 0
    except Exception as exc:
        logger.warning(
            f"[持久化] discard_new_conversation 失败 thread_id={thread_id} "
            f"({type(exc).__name__}): {exc}"
        )
        return False
