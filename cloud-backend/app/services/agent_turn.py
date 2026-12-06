"""Turn judgement helper（从 agent_request_plan 下沉）。"""
from __future__ import annotations

from typing import Any


def _text(value: Any) -> str:
    return str(value if value is not None else "").strip()


def _truthy(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return _text(value).lower() in {"1", "true", "yes", "y", "是", "确认", "对"}


def has_turn_judgement(turn: Any) -> bool:
    if not isinstance(turn, dict):
        return False
    if _text(turn.get("kind")) or turn.get("field_answers") or turn.get("directives"):
        return True
    return any(_truthy(turn.get(key)) for key in ("confirmation", "write_now", "stop_optional"))
