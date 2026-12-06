"""隐患三表联动阶段（纯函数）。"""
from __future__ import annotations

from app.models.hazard import Hazard, HazardStatus


def chain_stage(hazard: Hazard) -> str:
    """三表联动阶段：未发单 → 已发通知单 → 已发整改通知 → 已回复 → 已闭合。"""
    if hazard.status == HazardStatus.CLOSED.value:
        return "已闭合"
    if hazard.reply_doc_id:
        return "已回复"
    if hazard.rectify_doc_id or hazard.rectification_doc_id:
        return "已发整改通知"
    if hazard.notify_doc_id:
        return "已发通知单"
    return "未发单"
