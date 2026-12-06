"""Agent 工具共享底座：上下文、ToolSpec、结果构造。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.user import Project, User
from app.services import agent_reply_variants


@dataclass
class ToolContext:
    db: AsyncSession
    user: User
    project_id: int | None = None
    project: Project | None = None
    message: str = ""
    material: str = ""
    images: list[str] = field(default_factory=list)
    image_signals: list[dict] = field(default_factory=list)
    conversation_id: str | None = None
    attachment_ids: list[int] = field(default_factory=list)
    read_attachment_ids: set[int] = field(default_factory=set)
    turn: dict = field(default_factory=dict)


Handler = Callable[[ToolContext, dict], Awaitable[dict]]


@dataclass(frozen=True)
class ToolSpec:
    name: str
    desc: str
    params: dict[str, str]
    permission: str | None
    risk: str
    handler: Handler
    examples: tuple[str, ...] = field(default_factory=tuple)
    input_schema: dict[str, Any] | None = None
    concurrency_safe: bool = False
    output_schema: dict[str, Any] | None = None


def ok(reply: str, **kw) -> dict:
    base = {"ok": True, "reply": reply, "card": None, "cards": [], "actions": [],
            "need_more": [], "options": {}, "undo": None, "data": {}, "citations": []}
    base.update(kw)
    return base


def invalid(code: str, message: str) -> dict:
    return {"ok": False, "reply": message, "error": {"code": code, "message": message}}


def need_more(missing: list[str], reply: str = "",
              options: dict[str, list[str]] | None = None) -> dict:
    if not reply:
        labels = [str(x) for x in (missing or [])]
        if labels:
            reply = agent_reply_variants.missing_field_ask(labels[0], 0)
        else:
            reply = "请补充缺失信息。"
    return {"ok": False, "reply": reply, "card": None, "cards": [], "actions": [],
            "need_more": missing, "options": {}, "undo": None, "data": {}, "citations": []}


def cite(index: int, kind: str, title: str, *, sub: str = "", snippet: str = "",
         target: str | None = None, ref_id: Any = None) -> dict:
    return {"index": index, "kind": kind, "title": title, "sub": sub,
            "snippet": snippet, "target": target, "ref_id": ref_id}
