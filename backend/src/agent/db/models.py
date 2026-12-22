"""数据库表模型（纯 SQL 表定义，不含 ORM 关系）.

四张基础业务表：tenants / users / conversations / messages。
- conversations 以 thread_id（= task_id = LangGraph thread_id）为主键（ADR-013）；
- messages 仅存 human / ai 对话消息，过程性内容不落库；
- metadata 是 Declarative 保留属性，Python 属性名为 meta、列名保持 metadata（设计 D9）。
"""
from __future__ import annotations

from sqlalchemy import (
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
    desc,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    pass


class Tenant(Base):
    """租户表（MVP：仅建模与数据携带，不参与查询隔离）."""
    __tablename__ = "tenants"

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(128), nullable=False)
    slug = Column(String(64), nullable=False, unique=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class User(Base):
    """用户表：登录主体，归属唯一租户."""
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, autoincrement=True)
    tenant_id = Column(Integer, ForeignKey("tenants.id"), nullable=False, index=True)
    username = Column(String(64), nullable=False, unique=True, index=True)
    password = Column(String(256), nullable=False)  # bcrypt 哈希
    email = Column(String(255), nullable=True, unique=True)
    display_name = Column(String(128), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class Conversation(Base):
    """会话表：thread_id 直接作主键（task_id = LangGraph thread_id，1:1 寻址）."""
    __tablename__ = "conversations"

    thread_id = Column(String(36), primary_key=True)
    tenant_id = Column(Integer, ForeignKey("tenants.id"), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    title = Column(Text, nullable=True)  # 首条 human 消息截断 256 字符
    status = Column(String(16), nullable=False, default="running", server_default="running")
    # running / paused / completed / failed
    reasoning_model = Column(String(128), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        Index("idx_conversations_user_updated", "user_id", desc("updated_at")),
    )


class Message(Base):
    """消息表：human / ai 对话消息，FK 级联删除；seq 为会话内序号（从 1 递增）."""
    __tablename__ = "messages"

    id = Column(String(36), primary_key=True)  # 应用层 uuid4
    # 不建单列索引：下方两条唯一约束与 idx_messages_conv_seq 均以
    # conversation_id 打头，左前缀已覆盖单列查询，重复索引只会放大写入成本
    conversation_id = Column(
        String(36),
        ForeignKey("conversations.thread_id", ondelete="CASCADE"),
        nullable=False,
    )
    role = Column(String(8), nullable=False)  # human / ai（与前端 type 一致）
    content = Column(Text, nullable=False)
    # human=前端计数器 id；ai=checkpoint 消息 id（ADR-013 对齐）
    client_message_id = Column(String(64), nullable=True)
    seq = Column(Integer, nullable=False)
    meta = Column("metadata", JSONB().with_variant(JSON(), "sqlite"), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        # PG 中 NULL 不参与唯一冲突，client_message_id 为 NULL 的消息不受判重影响
        UniqueConstraint("conversation_id", "client_message_id", name="uq_messages_conv_client_id"),
        UniqueConstraint("conversation_id", "seq", name="uq_messages_conv_seq"),
        Index("idx_messages_conv_seq", "conversation_id", "seq"),
    )
