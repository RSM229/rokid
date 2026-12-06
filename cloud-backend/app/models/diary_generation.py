"""监理日记自动生成台账。

一行 = (项目, 作者, 目标自然日) 的一次生成任务。唯一键保证多 worker / 多次触发
不会为同一天生成第二份日记；守护用原子抢占代替进程内标记。

生成失败不删行：保留 attempts / last_error 供退避重试与运维排查。
"""
from datetime import date, datetime

from sqlalchemy import Date, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class DiaryGenerationRun(Base):
    __tablename__ = "diary_generation_runs"
    __table_args__ = (
        UniqueConstraint(
            "project_id", "author_id", "target_date", "scope",
            name="uq_diary_generation_project_author_date_scope",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), index=True)
    # 个人日记 = 作者本人；项目日志 = 落款创建人。两者靠 scope 区分，不共用唯一键。
    author_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    target_date: Mapped[date] = mapped_column(Date, index=True)
    scope: Mapped[str | None] = mapped_column(String(16), default="diary", nullable=True)

    # 队列状态：queued → running → success / failed / skipped
    status: Mapped[str] = mapped_column(String(16), default="queued", index=True)
    doc_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    source_count: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    enqueued_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # 失败任务的可见时间：未到点不参与队列抢占（指数退避）
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.now, onupdate=datetime.now
    )
