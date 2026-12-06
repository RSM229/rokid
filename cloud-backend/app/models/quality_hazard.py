"""质量问题记录模型"""
from datetime import datetime
from sqlalchemy import String, Integer, DateTime, ForeignKey, Text, JSON
from sqlalchemy.orm import Mapped, mapped_column
from app.models.base import Base
import enum


class QualityHazardLevel(str, enum.Enum):
    """质量问题等级"""
    GENERAL = "一般"
    MAJOR = "较大"
    SERIOUS = "重大"


class QualityHazardStatus(str, enum.Enum):
    """质量问题整改状态"""
    PENDING_RECTIFICATION = "待整改"
    RECTIFYING = "整改中"
    RECTIFIED = "已整改"
    REJECTED = "驳回整改"


class QualityHazard(Base):
    __tablename__ = "quality_hazards"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"))
    creator_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    
    # 基础信息
    hazard_no: Mapped[str] = mapped_column(String(64), nullable=False, comment="质量问题编号")
    hazard_type: Mapped[str] = mapped_column(String(64), nullable=False, comment="质量问题类型")
    hazard_level: Mapped[str] = mapped_column(String(16), default=QualityHazardLevel.GENERAL.value, comment="质量问题等级")
    hazard_desc: Mapped[str] = mapped_column(Text, nullable=False, comment="质量问题描述")
    hazard_location: Mapped[str] = mapped_column(String(256), nullable=False, comment="质量问题位置")
    hazard_date: Mapped[datetime] = mapped_column(DateTime, nullable=False, comment="质量问题日期")
    
    # 排查人员
    officer_user_code: Mapped[str | None] = mapped_column(String(64), nullable=True, comment="排查人员用户编码")
    officer_user_name: Mapped[str | None] = mapped_column(String(64), nullable=True, comment="排查人员用户姓名")
    
    # 数据填报方（平台 recordParty）：本模型只承载监理方发现的质量问题，
    # 默认 2=监理单位；0=施工总包质量员，不要让本地数据落到施工方那一侧判重。
    record_party: Mapped[int] = mapped_column(Integer, default=2, comment="数据填报方：0-施工总包质量员；1-企业本部；2-监理单位（默认）；3-建设单位；4-政府监管部门；5-第三方机构")
    
    # 依据条款
    problem_clause: Mapped[list] = mapped_column(JSON, default=list, comment="质量问题依据条款列表")
    
    # AI识别结果
    ai_recog_result: Mapped[str | None] = mapped_column(Text, nullable=True, comment="AI识别结果")
    ai_app_code: Mapped[str | None] = mapped_column(String(64), nullable=True, comment="AI应用编码")
    
    # 整改要求
    rectify_requirements: Mapped[str] = mapped_column(Text, nullable=False, comment="整改要求")
    rectify_deadline: Mapped[datetime] = mapped_column(DateTime, nullable=False, comment="整改期限")
    
    # 责任单位
    responsible_unit: Mapped[str | None] = mapped_column(String(256), nullable=True, comment="责任单位")
    responsible_enterprise_code: Mapped[str | None] = mapped_column(String(64), nullable=True, comment="责任单位企业编码")
    responsible_user: Mapped[str | None] = mapped_column(String(64), nullable=True, comment="责任人姓名")
    responsible_user_code: Mapped[str | None] = mapped_column(String(64), nullable=True, comment="责任人用户编码")
    
    # 整改状态
    rectify_status: Mapped[str] = mapped_column(String(32), default=QualityHazardStatus.PENDING_RECTIFICATION.value, comment="整改状态：待整改/整改中/已整改")
    
    # 复查结果
    review_result: Mapped[str | None] = mapped_column(String(32), nullable=True, comment="复查结果：合格/不合格")
    
    # 退回原因
    return_reason: Mapped[str | None] = mapped_column(Text, nullable=True, comment="退回原因")
    
    # 整改通知自编码
    rectify_notice_self_code: Mapped[str | None] = mapped_column(String(64), nullable=True, comment="整改通知自编码")
    
    # 巡检编码
    patrol_code: Mapped[str | None] = mapped_column(String(64), nullable=True, comment="巡检编码")
    
    # 照片
    photo_urls: Mapped[str | None] = mapped_column(Text, nullable=True, comment="现场照片，多个用英文逗号拼接")
    
    # 关联
    related_hazards: Mapped[str | None] = mapped_column(Text, nullable=True, comment="关联隐患记录编码，多条用逗号拼接")
    
    # 时间戳
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, onupdate=datetime.now)
    
    # 平台编码
    platform_code: Mapped[str | None] = mapped_column(String(64), nullable=True, comment="平台质量问题记录编码")