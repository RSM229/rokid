"""Runtime 结果构造（从 agent_runtime_v2 拆出）。"""
from __future__ import annotations

from typing import Any


def _ok(reply: str, **kw: Any) -> dict[str, Any]:
    base = {"ok": True, "reply": reply, "card": None, "cards": [], "actions": [],
            "need_more": [], "data": {}}
    base.update(kw)
    return base


def _error(code: str, message: str, *, retryable: bool = False, fatal: bool = False) -> dict[str, Any]:
    return {
        "ok": False,
        "reply": message,
        "error": {"code": code, "message": message, "retryable": retryable, "fatal": fatal},
    }
