"""穗建通推送定位码持久化（首推发放 → 更新时回传）。

平台 7 个在用接口都遵循同一规则：
- 新增推送不传 `xxxCode`，平台生成后在响应 `data.code` 返回；
- 更新推送必须把该编码放回 `xxxCode`，否则会被当成新记录或拒收。

record_id 跨 WorkRecord / ParallelInspection / Document 三张表，故用
`(sup_code, record_id)` 做联合唯一键，不绑具体外键；同一条业务记录若同时
走多个 SUP 接口，各自保存自己的定位码。
"""
from datetime import datetime

from sqlalchemy import DateTime, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class SzcjPushCode(Base):
    __tablename__ = "szcj_push_codes"
    __table_args__ = (
        UniqueConstraint("sup_code", "record_id", name="uq_szcj_push_code_sup_record"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    sup_code: Mapped[str] = mapped_column(String(4), nullable=False, comment="SUP-001/002/003/005/006/007/012")
    record_id: Mapped[int] = mapped_column(Integer, nullable=False, comment="本地记录主键（跨表，非外键）")
    code: Mapped[str] = mapped_column(String(64), nullable=False, comment="平台响应 data.code 发放的定位码")
    src_id: Mapped[str | None] = mapped_column(String(64), nullable=True, comment="平台响应 data.srcId")
    last_status: Mapped[str | None] = mapped_column(String(16), nullable=True, comment="最近一次推送状态 INSERT/UPDATE/DUPLICATE_*")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.now, onupdate=datetime.now
    )
