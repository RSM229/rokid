"""用户事实合并（纯函数），从 agent_context 下沉。"""
from __future__ import annotations

from typing import Any


def _text(value: Any) -> str:
    return str(value if value is not None else "").strip()


def merge_user_facts(existing: list[dict[str, Any]] | None,
                     incoming: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """Merge facts by field while preserving the previous value as history."""
    merged: dict[str, dict[str, Any]] = {}
    for item in existing or []:
        if not isinstance(item, dict) or not _text(item.get("field")):
            continue
        merged[_text(item["field"])] = dict(item)
    for item in incoming or []:
        if not isinstance(item, dict):
            continue
        field = _text(item.get("field"))
        value = item.get("value")
        if not field or not _text(value):
            continue
        previous = merged.get(field)
        current = dict(item)
        if previous and _text(previous.get("value")) == _text(value):
            sources = list(previous.get("sources") or [])
            source = {
                "source": current.get("source"),
                "source_ref": current.get("source_ref"),
                "updated_at": current.get("updated_at"),
            }
            if source not in sources:
                sources.append(source)
            current["sources"] = sources[-8:]
            if previous.get("history"):
                current["history"] = list(previous["history"])
        elif previous:
            history = list(previous.get("history") or [])
            history.append({
                "value": previous.get("value"),
                "source": previous.get("source"),
                "source_ref": previous.get("source_ref"),
                "updated_at": previous.get("updated_at"),
            })
            current["history"] = history[-8:]
            sources = list(previous.get("sources") or [])
            sources.append({
                "source": current.get("source"),
                "source_ref": current.get("source_ref"),
                "updated_at": current.get("updated_at"),
            })
            current["sources"] = sources[-8:]
        merged[field] = current
    return list(merged.values())
