"""只读工具输出预算与 spill。

只由 agent_tools.dispatch 对 _READ_TOOL_NAMES 调用；写/提案结果不裁剪。
"""
from __future__ import annotations

import json
import os
import re
import tempfile
import uuid
from pathlib import Path
from typing import Any

MAX_DEFAULT = int(os.environ.get("AGENT_TOOL_OUTPUT_MAX_CHARS", "8000"))
SPILL_DIR = Path(os.environ.get(
    "AGENT_SPILL_DIR", str(Path(tempfile.gettempdir()) / "rokid_agent_spill"),
))
_SPILL_ID = re.compile(r"^[0-9a-f]{32}$")
_PRIORITY_KEYS = {"required_fields", "required_labels", "citations", "spill_id", "truncated",
                  "missing_fields", "type_issues", "content_issues"}


def _spill(full: str) -> str:
    SPILL_DIR.mkdir(parents=True, exist_ok=True)
    spill_id = uuid.uuid4().hex
    (SPILL_DIR / f"{spill_id}.json").write_text(full, encoding="utf-8")
    return spill_id


def spill_text(full: str) -> str:
    """公开入口：上下文剪枝需要把原始大结果留到 spill。"""
    return _spill(full)


def read_spill(spill_id: str, offset: int = 0, limit: int = 4000) -> dict[str, Any]:
    if not _SPILL_ID.match(str(spill_id or "")):
        return {"ok": False, "reply": "无效的 spill_id。", "text": "", "total_chars": 0}
    path = SPILL_DIR / f"{spill_id}.json"
    if not path.exists():
        return {"ok": False, "reply": "spill 不存在或已过期。", "text": "", "total_chars": 0}
    text = path.read_text(encoding="utf-8")
    start = max(0, int(offset or 0))
    size = max(1, min(int(limit or 4000), 8000))
    chunk = text[start:start + size]
    return {"ok": True, "reply": f"spill 片段 {start}:{start + len(chunk)} / {len(text)}。",
            "text": chunk, "total_chars": len(text), "next_offset": start + len(chunk)}


def _trim(value: Any, depth: int = 0) -> Any:
    if depth > 6:
        return "…"
    if isinstance(value, str):
        return value if len(value) <= 300 else value[:300] + "…"
    if isinstance(value, list):
        if len(value) <= 10:
            return [_trim(item, depth + 1) for item in value]
        head = [_trim(item, depth + 1) for item in value[:5]]
        tail = [_trim(item, depth + 1) for item in value[-3:]]
        return head + [{"_truncated": len(value) - 8}] + tail
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            if str(key) in _PRIORITY_KEYS:
                result[key] = item
            else:
                result[key] = _trim(item, depth + 1)
        return result
    return value


def limit_result(result: dict[str, Any], tool: str = "", max_chars: int = MAX_DEFAULT) -> dict[str, Any]:
    if not isinstance(result, dict):
        return result
    full = json.dumps(result, ensure_ascii=False, default=str)
    if len(full) <= max_chars:
        return result

    spill_id = _spill(full)
    trimmed = dict(result)
    reply = str(trimmed.get("reply") or "")
    if len(reply) > 2000:
        trimmed["reply"] = reply[:2000] + "…"
    trimmed["data"] = _trim(trimmed.get("data") or {})
    citations = result.get("citations") or []
    trimmed["citations"] = citations[:20]
    trimmed["spill_id"] = spill_id
    trimmed["truncated"] = {
        "tool": tool,
        "original_chars": len(full),
        "returned_chars": len(json.dumps(trimmed, ensure_ascii=False, default=str)),
        "strategy": "head_tail_priority",
        "citations_truncated": max(0, len(citations) - 20),
    }
    if len(json.dumps(trimmed, ensure_ascii=False, default=str)) > max_chars:
        data = trimmed.get("data")
        summary = {}
        scalars = {}
        if isinstance(data, dict):
            for key, value in data.items():
                if str(key) in _PRIORITY_KEYS:
                    continue
                if isinstance(value, (list, dict)):
                    summary[str(key)] = len(value)
                else:
                    scalars[str(key)] = value
        priority = {str(key): data[key] for key in _PRIORITY_KEYS if isinstance(data, dict) and key in data}
        trimmed["data"] = {**priority, **scalars, "_summary": summary, "_spill_id": spill_id}
        trimmed["truncated"]["strategy"] = "summary_only"
        trimmed["truncated"]["returned_chars"] = len(json.dumps(trimmed, ensure_ascii=False, default=str))
    return trimmed
