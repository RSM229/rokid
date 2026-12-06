"""会话事件日志：append-only source of truth（参考 Codex rollout / DSH session）。"""
from datetime import datetime
from typing import Any

from sqlalchemy import Integer, String, JSON, DateTime, Index, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class AgentSessionEvent(Base):
    __tablename__ = "agent_session_events"
    __table_args__ = (
        UniqueConstraint(
            "user_id", "conversation_id", "seq",
            name="uq_agent_session_scope_seq",
        ),
        Index("ix_agent_session_scope_seq", "user_id", "project_id", "conversation_id", "seq"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(Integer, nullable=False)
    project_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    conversation_id: Mapped[str] = mapped_column(String(64), nullable=False)
    seq: Mapped[int] = mapped_column(Integer, nullable=False, comment="会话内单调序号")
    type: Mapped[str] = mapped_column(String(48), nullable=False)
    turn: Mapped[int | None] = mapped_column(Integer, nullable=True)
    step: Mapped[int | None] = mapped_column(Integer, nullable=True)
    data_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    surface_op: Mapped[str | None] = mapped_column(String(16), nullable=True)
    source_event_seqs: Mapped[list | None] = mapped_column(JSON, nullable=True)
    source_kind: Mapped[str] = mapped_column(String(24), default="user", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, nullable=False)
