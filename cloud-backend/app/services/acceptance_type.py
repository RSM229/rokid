"""验收类型推断（纯函数）。

从 agent_tools.py 下沉，避免 agent_form_requirements 反向依赖 agent_tools。
"""
from __future__ import annotations

# 2026-12-08：规则表外置到 app/data/agent_match_config.json（经 match_config 加载），
# 有序语义不变——按顺序首个命中即返回，调顺序会影响结果。
from app.services.match_config import ACCEPTANCE_TYPE_RULES as _ACCEPTANCE_INFER


def infer_acceptance_type(text: str) -> str:
    t = str(text or "")
    if not t:
        return ""
    for kw, kind in _ACCEPTANCE_INFER:
        if kw in t:
            return kind
    return ""
