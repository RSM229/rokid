"""自定义验收条目 —— 现场口述补充的验收工序/要点在线收录。

为什么单独建表（而不是改 acceptance_checklists.py）
---------------------------------------------------
`acceptance_checklists.py` 是 xlsx 真源的**生成物**，铁律禁手改。现场遇到
清单外工序时，用户在对话里口述要点 → 先落本表 draft 草稿 → web 后台审核
转 active → 并入检索候选池。active 条目后续导出合回
《监理通各记录关键字（草稿）(1).xlsx》/《关键工序监理验收要点表-修1.xlsx》
重新生成，保证 xlsx 仍是唯一真源，DB 只是「现场补充池」。

迁移安全
--------
新表由 ``db.init_db`` / ``ensure_agent_history_schema`` 的 ``create_all``
直接建（与 agent_drafts 同套路），不动既有表结构。

隔离口径
--------
- ``project_id`` NULL=全局；非空=仅该项目检索可见。
- draft 状态**不进检索池**（防口误/错别字污染），仅审核后台可见。
- 命中来源标记 ``source="custom"``，回执与内置条目无感知差异。
"""
from datetime import datetime

from sqlalchemy import Boolean, DateTime, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class AcceptanceCustomItem(Base):
    __tablename__ = "acceptance_custom_items"
    __table_args__ = (
        Index("ix_acc_custom_project_status", "project_id", "status"),
        Index("ix_acc_custom_status_active", "status", "active"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    project_id: Mapped[int | None] = mapped_column(
        Integer, nullable=True, index=True,
        comment="项目隔离键；NULL=全局条目，所有项目检索可见",
    )
    key_process: Mapped[str] = mapped_column(
        String(200), comment="关键工序名（现场口述原话规范化后）",
    )
    kind: Mapped[str] = mapped_column(
        String(16), default="", comment="工程类型：房建/市政；空=不限",
    )
    acceptance_type: Mapped[str] = mapped_column(
        String(64), default="", comment="验收类型（按真源推断，如 隐蔽工程）",
    )
    points_json: Mapped[str] = mapped_column(
        Text, default="[]", comment="验收要点 JSON 数组（①②③逐条）",
    )
    unit: Mapped[str] = mapped_column(String(120), default="", comment="单位工程/子单位")
    division: Mapped[str] = mapped_column(String(120), default="", comment="分部工程")
    source: Mapped[str] = mapped_column(
        String(24), default="field", comment="来源：field=现场口述 / import=批量导入",
    )
    status: Mapped[str] = mapped_column(
        String(16), default="draft", index=True,
        comment="draft=草稿不进检索池 / active=已审核进检索池 / rejected=驳回",
    )
    active: Mapped[bool] = mapped_column(
        Boolean, default=True, nullable=False, server_default="0",
        comment="软删开关；false 表示已下线",
    )
    created_by: Mapped[int | None] = mapped_column(Integer, nullable=True, comment="口述用户 id")
    reviewed_by: Mapped[int | None] = mapped_column(Integer, nullable=True, comment="审核人 id")
    origin_conversation_id: Mapped[str | None] = mapped_column(
        String(64), nullable=True, comment="来源会话留痕",
    )
    use_count: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", comment="被检索命中次数",
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.now, onupdate=datetime.now, index=True,
    )
