"""用户自助申请加入项目（2026-11-30）。

与「邀请码加入」并行的另一条准入路径：用户自己选项目 + 期望岗位提交申请，
公司级管理员（持 ``user_approve``）在 Web「用户管理 → 待审批」或小程序待办
审核；批准时才写 ``project_members``，申请本身不产生任何项目权限。

状态：pending / approved / rejected；驳回后可重新申请（不设唯一约束）。
"""
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class ProjectJoinRequest(Base):
    __tablename__ = "project_join_requests"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id"), index=True, comment="申请人"
    )
    project_id: Mapped[int] = mapped_column(
        ForeignKey("projects.id"), index=True, comment="申请加入的项目"
    )
    org_id: Mapped[int | None] = mapped_column(
        Integer, nullable=True, index=True, comment="企业隔离（提交时快照）"
    )
    role: Mapped[str] = mapped_column(
        String(32), comment="期望岗位（项目级岗位 key）"
    )
    message: Mapped[str | None] = mapped_column(
        String(256), nullable=True, comment="申请说明"
    )
    status: Mapped[str] = mapped_column(
        String(16), default="pending", index=True, comment="pending/approved/rejected"
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    decided_by: Mapped[int | None] = mapped_column(
        ForeignKey("users.id"), nullable=True, comment="审批人"
    )
    reject_reason: Mapped[str | None] = mapped_column(
        String(256), nullable=True, comment="驳回理由"
    )
