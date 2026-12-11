"""旁站检查项学习模板：用户确认/修改后的工序清单沉淀。

下次遇到同一工序时优先命中人工确认过的版本，而不是重新检索或生成。
按项目隔离，避免跨项目串用。
"""
from datetime import datetime

from sqlalchemy import DateTime, Integer, JSON, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class PangzhanLearnedTemplate(Base):
    __tablename__ = "pangzhan_learned_templates"
    __table_args__ = (
        UniqueConstraint("project_id", "process", name="uq_pangzhan_learned_project_process"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    project_id: Mapped[int] = mapped_column(Integer, index=True)
    process: Mapped[str] = mapped_column(String(128))
    keywords: Mapped[list | None] = mapped_column(JSON, nullable=True)
    construction: Mapped[list | None] = mapped_column(JSON, nullable=True)
    supervision: Mapped[list | None] = mapped_column(JSON, nullable=True)
    source_record_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.now, onupdate=datetime.now,
    )
