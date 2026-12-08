"""会话事件日志：写入、派生 surface / 草稿状态、隔离上下文块。

设计参考：
- Codex rollout：turn_context / response_item / event_msg 交错，模型窗口由单一历史向量投影。
- DSH session：append-only SessionEvent[]，deriveMessages 从日志派生；surfaceOp.append/replace。

本模块只做基础设施，不判断业务意图。所有读取强制带 (user_id, project_id, conversation_id)。
"""
from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models.agent_session_event import AgentSessionEvent
from app.services import agent_seq

logger = logging.getLogger(__name__)

SURFACE_TYPES = {"user/message", "assistant/message", "tool/result"}


def _scope(stmt, *, user_id: int, project_id: int | None, conversation_id: str):
    stmt = stmt.where(
        AgentSessionEvent.user_id == int(user_id),
        AgentSessionEvent.conversation_id == conversation_id,
    )
    # project_id=None 的历史会话只允许同用户读取；一旦有项目归属必须精确匹配。
    if project_id is not None:
        stmt = stmt.where(AgentSessionEvent.project_id == int(project_id))
    else:
        stmt = stmt.where(AgentSessionEvent.project_id.is_(None))
    return stmt


async def next_seq(
    db: AsyncSession, *, user_id: int, project_id: int | None, conversation_id: str,
) -> int:
    value = await db.scalar(_scope(
        select(func.coalesce(func.max(AgentSessionEvent.seq), 0)),
        user_id=user_id, project_id=project_id, conversation_id=conversation_id,
    ))
    return int(value or 0) + 1


async def append_event(
    db: AsyncSession,
    *,
    user_id: int,
    project_id: int | None,
    conversation_id: str,
    type_: str,
    data: dict[str, Any],
    turn: int | None = None,
    step: int | None = None,
    source_kind: str = "user",
    surface_op: str | None = None,
    source_event_seqs: list[int] | None = None,
) -> AgentSessionEvent:
    row = AgentSessionEvent(
        user_id=int(user_id),
        project_id=int(project_id) if project_id is not None else None,
        conversation_id=conversation_id[:64],
        seq=0,
        type=type_,
        turn=turn,
        step=step,
        data_json=json.loads(json.dumps(data, ensure_ascii=False, default=str)),
        surface_op=surface_op if type_ in SURFACE_TYPES else None,
        source_event_seqs=source_event_seqs if type_ in SURFACE_TYPES else None,
        source_kind=source_kind,
        created_at=datetime.now(),
    )
    redis_seq = await agent_seq.allocate_seq(
        db, user_id=user_id, project_id=project_id,
        conversation_id=conversation_id,
    )
    if redis_seq is not None:
        row.seq = redis_seq
        db.add(row)
        await db.flush()
        return row
    if db.get_bind().dialect.name == "mysql":
        import hashlib

        bind = getattr(db, "bind", None) or db.get_bind()
        if not hasattr(bind, "connect"):
            raise RuntimeError("agent_session_events: no async engine bind")
        # 先结束调用方已有事务/快照，否则锁内 max(seq) 仍是旧快照。
        await db.commit()
        digest = hashlib.sha1(
            f"{int(user_id)}:{conversation_id}".encode("utf-8")
        ).hexdigest()
        lock_name = f"gdjl:seq:{digest}"
        async with bind.connect() as lock_conn:
            got = await lock_conn.scalar(
                text("SELECT GET_LOCK(:name, 5)"), {"name": lock_name},
            )
            if int(got or 0) != 1:
                raise RuntimeError("agent_session_events seq lock timeout")
            try:
                seq = await next_seq(
                    db, user_id=user_id, project_id=project_id,
                    conversation_id=conversation_id,
                )
                row.seq = seq
                db.add(row)
                await db.flush()
                await db.commit()
                return row
            finally:
                try:
                    await lock_conn.execute(
                        text("SELECT RELEASE_LOCK(:name)"), {"name": lock_name},
                    )
                except Exception:
                    logger.warning("release seq lock failed", exc_info=True)
    row.seq = await next_seq(
        db, user_id=user_id, project_id=project_id, conversation_id=conversation_id,
    )
    db.add(row)
    await db.flush()
    await db.commit()
    return row



async def current_turn(
    db: AsyncSession, *, user_id: int, project_id: int | None, conversation_id: str,
) -> int:
    redis_turn = await agent_seq.allocate_turn(
        db, user_id=user_id, project_id=project_id, conversation_id=conversation_id,
    )
    if redis_turn is not None:
        return redis_turn
    value = await db.scalar(_scope(
        select(func.coalesce(func.max(AgentSessionEvent.turn), 0)),
        user_id=user_id, project_id=project_id, conversation_id=conversation_id,
    ))
    return int(value or 0) + 1


async def load_events(
    db: AsyncSession, *, user_id: int, project_id: int | None, conversation_id: str,
) -> list[AgentSessionEvent]:
    rows = (await db.execute(_scope(
        select(AgentSessionEvent).order_by(AgentSessionEvent.seq.asc()),
        user_id=user_id, project_id=project_id, conversation_id=conversation_id,
    ))).scalars().all()
    return list(rows)


def derive_surface(events: list[AgentSessionEvent], limit: int = 12) -> list[dict[str, Any]]:
    """从事件日志派生当前模型可见序列；compact replace 遮蔽的旧节点不进窗口。"""
    shadowed: set[int] = set()
    by_seq: dict[int, AgentSessionEvent] = {}
    for event in events:
        by_seq[event.seq] = event
        if event.type == "session/compact":
            shadowed.update(int(item) for item in (event.data_json.get("shadowed_seqs") or []))
    surface: list[dict[str, Any]] = []
    for event in events:
        if event.seq in shadowed:
            continue
        if event.type == "session/compact":
            summary = str((event.data_json or {}).get("summary") or "").strip()
            if summary:
                surface.append({
                    "seq": event.seq, "turn": event.turn,
                    "role": str((event.data_json or {}).get("role") or "assistant"),
                    "text": summary[:12000], "source": "compact",
                    "source_event_seqs": event.source_event_seqs or [],
                })
            continue
        if event.type not in SURFACE_TYPES:
            continue
        data = event.data_json or {}
        text = str(data.get("text") or data.get("summary") or "").strip()
        if not text:
            continue
        surface.append({
            "seq": event.seq,
            "turn": event.turn,
            "role": "user" if event.type == "user/message" else "assistant",
            "text": text[:600],
            "source": event.source_kind,
            "source_event_seqs": event.source_event_seqs or [],
        })
    return surface[-limit:]


def derive_draft(events: list[AgentSessionEvent]) -> dict[str, Any] | None:
    """草稿状态由 draft/* 事件派生，不从普通历史猜。"""
    draft: dict[str, Any] | None = None
    for event in events:
        if event.type == "draft/start":
            draft = dict(event.data_json or {})
            draft["status"] = "open"
        elif event.type == "draft/update" and draft is not None:
            draft.update(event.data_json or {})
        elif event.type in ("draft/commit", "draft/discard"):
            draft = None
    return draft


def derive_injections(events: list[AgentSessionEvent], limit: int = 12) -> list[dict[str, Any]]:
    """派生注入上下文：绝不冒充用户原话，每条带来源。"""
    items: list[dict[str, Any]] = []
    for event in events:
        if event.type != "context/inject":
            continue
        data = event.data_json or {}
        text = str(data.get("text") or "").strip()
        if not text:
            continue
        items.append({
            "seq": event.seq,
            "source": str(data.get("source") or event.source_kind or "inject"),
            "text": text[:600],
        })
    return items[-limit:]


def derive_history(events: list[AgentSessionEvent], limit: int = 40) -> list[dict[str, str]]:
    """从事件派生模型历史：只保留 user/assistant surface，工具结果不进普通消息。"""
    rows: list[dict[str, str]] = []
    for item in derive_surface(events, limit=limit):
        role = "user" if item["role"] == "user" else "assistant"
        text = str(item["text"] or "").strip()
        if not text:
            continue
        rows.append({"role": role, "content": text})
    return rows


def derive_messages(events: list[AgentSessionEvent], limit: int = 40) -> list[dict[str, str]]:
    """阶段二 step6：模型历史统一入口（DSH deriveMessages 的等价实现）。"""
    return derive_history(events, limit=limit)


COMPACT_EVENT_THRESHOLD = settings.agent_runtime_compact_events
COMPACT_CHAR_THRESHOLD = settings.agent_runtime_compact_chars
COMPACT_SUMMARY_CHARS = settings.agent_runtime_compact_summary_chars


def derive_messages_rich(
    events: list[AgentSessionEvent], limit: int | None = None,
) -> list[dict[str, Any]]:
    """Rich append-only history: user/assistant text, tool_call/tool_result, context/inject.

    Old events without tool_call_id are paired by seq order. No surface[-limit:]
    truncation is applied unless the caller explicitly passes limit.
    """
    shadowed: set[int] = set()
    for event in events:
        if event.type == "session/compact":
            shadowed.update(int(item) for item in (event.data_json.get("shadowed_seqs") or []))
    messages: list[dict[str, Any]] = []
    pending_tool_ids: list[str] = []
    for event in events:
        if event.seq in shadowed:
            continue
        data = event.data_json or {}
        if event.type == "session/compact":
            summary = str(data.get("summary") or "").strip()
            if not summary:
                continue
            role = str(data.get("role") or ("user" if data.get("checkpoint_id") else "assistant"))
            messages.append({"role": role, "content": summary[:12000]})
            continue
        if event.type == "user/message":
            text = str(data.get("text") or "").strip()
            if text:
                messages.append({"role": "user", "content": text})
            continue
        if event.type == "context/inject":
            text = str(data.get("text") or "").strip()
            if text:
                messages.append({"role": "user", "content": text})
            continue
        if event.type == "assistant/message":
            text = str(data.get("text") or data.get("summary") or "").strip()
            if text:
                messages.append({"role": "assistant", "content": text})
            continue
        if event.type == "assistant/tool_call":
            call_id = str(data.get("tool_call_id") or "").strip() or f"call-{event.seq}"
            pending_tool_ids.append(call_id)
            messages.append({
                "role": "assistant",
                "content": "",
                "tool_calls": [{
                    "id": call_id,
                    "type": "function",
                    "function": {
                        "name": str(data.get("tool") or ""),
                        "arguments": json.dumps(data.get("args") or {}, ensure_ascii=False),
                    },
                }],
            })
            continue
        if event.type == "tool/result":
            call_id = str(data.get("tool_call_id") or "").strip()
            if not call_id and pending_tool_ids:
                call_id = pending_tool_ids.pop(0)
            if not call_id:
                call_id = f"call-{event.seq}"
            result = data.get("result")
            content = result if isinstance(result, str) else json.dumps(
                result if result is not None else {}, ensure_ascii=False, default=str,
            )
            messages.append({
                "role": "tool",
                "tool_call_id": call_id,
                "content": content[:12000],
            })
    return messages[-limit:] if limit is not None else messages


def needs_compact(
    events: list[AgentSessionEvent], *,
    event_threshold: int = COMPACT_EVENT_THRESHOLD,
    char_threshold: int = COMPACT_CHAR_THRESHOLD,
) -> bool:
    """预算触发：事件条数或可见历史字符数超阈值时压缩。"""
    if len(events) >= event_threshold:
        return True
    surface = derive_surface(events, limit=200)
    return sum(len(str(item.get("text") or "")) for item in surface) >= char_threshold


def summarize_surface(surface: list[dict[str, Any]], *, max_chars: int = COMPACT_SUMMARY_CHARS) -> str:
    """确定性摘要：只拼接本会话 surface，不跨会话、不编造。"""
    parts: list[str] = []
    for item in surface:
        text = str(item.get("text") or "").strip()
        if not text:
            continue
        role = "用户" if item.get("role") == "user" else "助手"
        parts.append(f"{role}: {text[:160]}")
    summary = "【会话压缩摘要（原文事件仍保留）】" + "；".join(parts)
    return summary[:max_chars]


def render_context_block(
    events: list[AgentSessionEvent], *, limit: int = 12,
) -> str:
    """生成可注入的材料块：只来自当前会话，且每条带来源。"""
    surface = derive_surface(events, limit=limit)
    injections = derive_injections(events, limit=limit)
    draft = derive_draft(events)
    if not surface and not injections and not draft:
        return ""
    lines = ["【本会话上下文（仅当前会话，不跨会话读取；历史仅用于指代消解，不等于当前任务）】"]
    for item in surface:
        source = item["source"] or "user"
        label = "用户" if item["role"] == "user" else "助手"
        lines.append(f"- [{label}|来源={source}|seq={item['seq']}] {item['text']}")
    for item in injections:
        lines.append(f"- [注入|来源={item['source']}|seq={item['seq']}] {item['text']}")
    if draft:
        lines.append("- [当前草稿状态] " + json.dumps(draft, ensure_ascii=False)[:800])
    return "\n".join(lines)


def search_events(
    events: list[AgentSessionEvent], query: str, limit: int = 8,
) -> list[dict[str, Any]]:
    """会话内检索：只读当前会话事件，返回命中片段与来源。"""
    needle = str(query or "").strip().lower()
    if not needle:
        return []
    hits: list[dict[str, Any]] = []
    for event in events:
        raw = json.dumps(event.data_json or {}, ensure_ascii=False)
        if needle not in raw.lower():
            continue
        text = str((event.data_json or {}).get("text") or raw).strip()
        hits.append({
            "seq": event.seq, "type": event.type, "turn": event.turn,
            "source": event.source_kind, "text": text[:600],
        })
        if len(hits) >= limit:
            break
    return hits


async def compact_session(
    db: AsyncSession,
    *,
    user_id: int,
    project_id: int | None,
    conversation_id: str,
    summary: str,
    shadow_from: int = 1,
    checkpoint_id: str = "",
    summary_source: str = "fallback",
    trigger: str = "pressure",
    retained_seqs: list[int] | None = None,
    token_before: int | None = None,
    token_after: int | None = None,
    model: str = "",
    usage: dict[str, Any] | None = None,
    context_window: int | None = None,
    checkpoint_role: str = "assistant",
) -> int:
    """写压缩事件：遮蔽旧 surface，保留原始日志；同一 checkpoint 幂等。"""
    summary_text = str(summary or "").strip()
    if not summary_text:
        return 0
    events = await load_events(
        db, user_id=user_id, project_id=project_id, conversation_id=conversation_id,
    )
    if checkpoint_id:
        existing = next((
            event for event in events
            if event.type == "session/compact"
            and str((event.data_json or {}).get("checkpoint_id") or "") == checkpoint_id
        ), None)
        if existing is not None:
            return 0
    retained = {int(seq) for seq in (retained_seqs or [])}
    previous_compacts = [
        event.seq for event in events
        if event.seq >= shadow_from
        and event.type == "session/compact"
        and event.seq not in retained
    ]
    shadowed = previous_compacts + [
        event.seq for event in events
        if event.seq >= shadow_from
        and event.seq not in retained
        and (
            event.type in SURFACE_TYPES
            or event.type in {"context/inject", "assistant/tool_call"}
        )
    ]
    shadowed = sorted(set(shadowed))
    if not shadowed:
        return 0
    await append_event(
        db, user_id=user_id, project_id=project_id,
        conversation_id=conversation_id, type_="session/compact",
        data={
            "summary": summary_text[:12000],
            "shadowed_seqs": shadowed,
            "retained_seqs": sorted(retained),
            "checkpoint_id": checkpoint_id,
            "summary_source": summary_source,
            "role": "user" if checkpoint_role == "user" else "assistant",
            "trigger": trigger,
            "token_before": token_before,
            "token_after": token_after,
            "context_window": context_window,
            "model": model,
            "usage": usage or {},
            "version": 1,
        },
        source_kind="system",
        source_event_seqs=shadowed,
    )
    await db.flush()
    return len(shadowed)


async def context_block(
    db: AsyncSession, *, user_id: int, project_id: int | None,
    conversation_id: str, limit: int = 12,
) -> str:
    events = await load_events(
        db, user_id=user_id, project_id=project_id, conversation_id=conversation_id,
    )
    return render_context_block(events, limit=limit)
