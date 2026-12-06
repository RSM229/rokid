"""Runtime 收尾/会话事件 helper（从 agent_runtime_v2 拆出）。"""
from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.user import User
from app.services import agent_session_events
from app.services.knowledge_compiler.evidence import claim_gate


async def _step_end(
    db: AsyncSession, user: User, project_id: int | None, conversation_id: str,
    turn: int, step: int,
) -> None:
    await agent_session_events.append_event(
        db, user_id=int(user.id), project_id=project_id,
        conversation_id=conversation_id, type_="step/end",
        data={"turn": turn, "step": step}, turn=turn, source_kind="system",
    )


def _filter_citations(citations: list[dict[str, Any]], reply: str) -> list[dict[str, Any]]:
    """只回传正文实际提到的来源；一个都没提到时保持原列表。"""
    text = str(reply or "")
    mentioned = [
        item for item in citations
        if str(item.get("source_name") or "").strip()
        and str(item.get("source_name") or "").strip() in text
    ]
    return mentioned or citations


async def _from_tool_result(
    db: AsyncSession, *, user: User, project_id: int | None, conversation_id: str,
    turn: int, result: dict[str, Any], model: str,
) -> dict[str, Any]:
    reply = str(result.get("reply") or "")
    cards = list(result.get("cards") or [])
    actions = list(result.get("actions") or [])
    claim_status = result.get("claim_status") or {"status": "no_retrieval", "claims": [], "metrics": {}, "unsupported_critical": 0}
    gate = claim_gate(reply, claim_status)
    if gate.get("blocked"):
        reply = gate["reply"]
    payload: dict[str, Any] = {
        "kind": "action" if (result.get("review_plan") or result.get("proposal")) else "chat",
        "reply": reply, "cards": cards, "actions": actions, "model": model,
        "review_plan": result.get("review_plan"),
        "proposal": result.get("proposal"),
        "proposals": result.get("proposals") or [],
        "need_more": result.get("need_more") or [],
        "citations": _filter_citations(result.get("citations") or [], reply),
        "evidence": result.get("evidence") or [],
        "citation_status": result.get("citation_status") or {"status": "no_retrieval", "mentioned": [], "unknown": []},
        "claim_status": claim_status,
        "claim_gate": gate,
        "claims": claim_status.get("claims") or [],
        "tool": (result.get("proposal") or {}).get("kind") if result.get("proposal") else None,
    }
    await agent_session_events.append_event(
        db, user_id=int(user.id), project_id=project_id,
        conversation_id=conversation_id, type_="assistant/message",
        data={"text": reply, "tool": "", "kind": payload["kind"]},
        turn=turn, source_kind="agent", surface_op="append",
    )
    await agent_session_events.append_event(
        db, user_id=int(user.id), project_id=project_id,
        conversation_id=conversation_id, type_="turn/end",
        data={"reason": "completed"}, turn=turn, source_kind="system",
    )
    await db.commit()
    return payload


async def _finish(
    db: AsyncSession, *, user: User, project_id: int | None, conversation_id: str,
    turn: int, reply: str, cards: list, actions: list, model: str = "",
    citations: list[dict[str, Any]] | None = None,
    evidence: list[dict[str, Any]] | None = None,
    citation_status: dict[str, Any] | None = None,
    claim_status: dict[str, Any] | None = None,
) -> dict[str, Any]:
    claim_status = claim_status or {"status": "no_retrieval", "claims": [], "metrics": {}, "unsupported_critical": 0}
    gate = claim_gate(reply, claim_status)
    if gate.get("blocked"):
        reply = gate["reply"]
    await agent_session_events.append_event(
        db, user_id=int(user.id), project_id=project_id,
        conversation_id=conversation_id, type_="assistant/message",
        data={"text": reply, "tool": "", "kind": "chat"},
        turn=turn, source_kind="agent", surface_op="append",
    )
    await agent_session_events.append_event(
        db, user_id=int(user.id), project_id=project_id,
        conversation_id=conversation_id, type_="turn/end",
        data={"reason": "completed"}, turn=turn, source_kind="system",
    )
    await db.commit()
    return {
        "kind": "chat", "reply": reply, "cards": cards, "actions": actions,
        "need_more": [], "model": model, "review_plan": None, "proposal": None,
        "citations": _filter_citations(citations or [], reply),
        "evidence": evidence or [],
        "citation_status": citation_status or {"status": "no_retrieval", "mentioned": [], "unknown": []},
        "claim_status": claim_status,
        "claim_gate": gate,
        "claims": claim_status.get("claims") or [],
    }
