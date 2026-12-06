"""工作记录类型规范码（W8 常量收口）。

值必须与 WorkRecordType 枚举/DB 一致；展示文案不要走这里。
"""
from __future__ import annotations

from app.models.work_record import WorkRecordType

INSPECTION = WorkRecordType.INSPECTION.value
ACCEPTANCE = WorkRecordType.ACCEPTANCE.value
WITNESS = WorkRecordType.WITNESS.value
STATION = WorkRecordType.STATION.value

# 非 WorkRecordType 的 Agent 记录类型
PARALLEL_INSPECTION = "平行检验"
PENDING = "待定"

FORM_RECORD_TYPES = (INSPECTION, ACCEPTANCE, WITNESS, STATION)
