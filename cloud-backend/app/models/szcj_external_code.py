"""穗建通推送「上游编码」映射（本地记录 → 关联的平台编码）。

多数接口的定位码是「本记录推送成功后平台发放的编码」（见 szcj_push_code.py），
但整改回复类接口必须带上**上游记录**的平台编码才能挂到对方名下，例如：
- SUP-030 安全隐患整改通知回复：`noticeCode` = SUP-014 整改通知的平台编码；
- SUP-031 安全隐患记录整改回复：`hazardCode` = SUP-013 隐患记录的平台编码；
- SUP-032 质量问题记录整改回复：`hazardCode` = SUP-025 质量问题记录的平台编码。

这些编码可能先由**系统内查询接口回填**（NUQ-xxx 前缀，见 szcj_query_client），
也可能后来由本系统推送拿到（SUP-xxx），两种情况都要能查到，所以单独建表，
不与 szcj_push_codes 混用：同一本地记录可以同时有多个外部编码。
"""
from datetime import datetime

from sqlalchemy import DateTime, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class SzcjExternalCode(Base):
    __tablename__ = "szcj_external_codes"
    __table_args__ = (
        UniqueConstraint(
            "record_id", "field_name", "code",
            name="uq_szcj_external_code_record_field_code",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    record_id: Mapped[int] = mapped_column(
        Integer, nullable=False, index=True, comment="本地记录主键（跨表，非外键）",
    )
    field_name: Mapped[str] = mapped_column(
        String(32), nullable=False,
        comment="作为上游编码使用的字段名：noticeCode / hazardCode",
    )
    code: Mapped[str] = mapped_column(
        String(64), nullable=False, comment="平台编码（NUQ-/SUP- 回填或 SUP 推送发放）",
    )
    source: Mapped[str] = mapped_column(
        String(16), nullable=False, default="PUSH",
        comment="来源：PUSH=本系统推送发放；QUERY=查询接口回填；MANUAL=人工登记",
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
