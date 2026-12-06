"""会话消息/投影/缓存持久化（从 agent_tools 拆出）。"""
from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime
from typing import Any
from weakref import WeakValueDictionary

from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.agent_draft import (
    AgentConversationMemory,
    AgentConversationMessage,
    AgentTurnReceipt,
)
from app.services.agent_context import append_context_message

logger = logging.getLogger(__name__)
_projection_locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()


def _project_condition(model, project_id: int | None):

    if project_id is None:
        return model.project_id.is_(None)
    return model.project_id == int(project_id)


async def record_conversation_message(db: AsyncSession, user_id: Any,
                                      conversation_id: str | None,
                                      message: str,
                                      images: list[str] | None = None,
                                      *,
                                      project_id: int | None = None,
                                      ) -> list[dict[str, str]]:

    if not user_id or not conversation_id:
        return []
    display_images = [
        str(url).strip() for url in (images or [])
        if isinstance(url, str) and str(url).strip()
    ][:9]
    stmt = select(AgentConversationMemory).where(
        AgentConversationMemory.user_id == int(user_id),
        AgentConversationMemory.conversation_id == conversation_id,
        _project_condition(AgentConversationMemory, project_id),
    )
    row = (await db.execute(stmt)).scalars().first()
    if row is None and project_id is not None:


        legacy = (await db.execute(select(AgentConversationMemory).where(
            AgentConversationMemory.user_id == int(user_id),
            AgentConversationMemory.conversation_id == conversation_id,
            AgentConversationMemory.project_id.is_(None),
        ))).scalars().first()
        if legacy is not None:
            legacy.project_id = int(project_id)
            row = legacy
            await db.execute(update(AgentConversationMessage).where(
                AgentConversationMessage.user_id == int(user_id),
                AgentConversationMessage.conversation_id == conversation_id,
                AgentConversationMessage.project_id.is_(None),
            ).values(project_id=int(project_id)))
    try:
        history = json.loads(row.messages_json or "[]") if row else []
    except (TypeError, ValueError):
        history = []
    history = history if isinstance(history, list) else []
    previous = [item for item in history if isinstance(item, dict) and item.get("text")]
    history = append_context_message({"messages": previous}, message).get("messages", [])
    if row is None:
        row = AgentConversationMemory(
            user_id=int(user_id), conversation_id=conversation_id,
            project_id=int(project_id) if project_id is not None else None,
        )
        db.add(row)
    row.messages_json = json.dumps(history, ensure_ascii=False)
    row.updated_at = datetime.now()

    try:
        from app.services import agent_session_events as _session_events

        _turn = await _session_events.current_turn(
            db, user_id=int(user_id), project_id=project_id,
            conversation_id=conversation_id,
        )
        await _session_events.append_event(
            db, user_id=int(user_id), project_id=project_id,
            conversation_id=conversation_id, type_="turn/start",
            data={"turn": _turn}, turn=_turn, source_kind="system",
        )
        await _session_events.append_event(
            db, user_id=int(user_id), project_id=project_id,
            conversation_id=conversation_id, type_="user/message",
            data={"text": str(message or "").strip(), "source": "user"},
            turn=_turn, source_kind="user", surface_op="append",
        )
    except Exception:
        logger.warning("append user session event failed", exc_info=True)
    db.add(AgentConversationMessage(
        user_id=int(user_id), conversation_id=conversation_id,
        project_id=int(project_id) if project_id is not None else None,
        role="user", created_at=datetime.now(),
        content_json=json.dumps({
            "role": "user", "text": str(message or "").strip(),
            **({"images": display_images} if display_images else {}),
            "at": datetime.now().isoformat(timespec="seconds"),
        }, ensure_ascii=False),
    ))
    await db.commit()
    await _invalidate_summary_cache(user_id, project_id)
    current = str(message or "").strip()
    if current and history and history[-1].get("text") == current:
        history = history[:-1]





    try:
        display_rows = (await db.execute(select(AgentConversationMessage).where(
            AgentConversationMessage.user_id == int(user_id),
            AgentConversationMessage.conversation_id == conversation_id,
            _project_condition(AgentConversationMessage, project_id),
        ).order_by(AgentConversationMessage.id.asc()))).scalars().all()
        display = [
            {"role": row.role, "text": _conversation_content(row).get("text", "")}
            for row in display_rows
            if _conversation_content(row).get("text")
        ]
    except Exception:
        display = []
    if display:


        if display and display[-1].get("role") == "user" and display[-1].get("text") == current:
            display = display[:-1]
        return display
    return history


async def record_conversation_projection(
    db: AsyncSession,
    user_id: Any,
    conversation_id: str | None,
    role: str,
    text: str,
    *,
    project_id: int | None = None,
    client_turn_id: str | None = None,
    response: dict[str, Any] | None = None,
    images: list[str] | None = None,
) -> bool:
    """写历史投影，不写 session event；同一 client_turn_id+role 幂等。"""
    if not user_id or not conversation_id:
        return False
    normalized_turn = str(client_turn_id or "").strip()[:64]
    lock = None
    if normalized_turn:
        lock = _projection_locks.get(f"{int(user_id)}:{conversation_id}:{normalized_turn}")
        if lock is None:
            lock = asyncio.Lock()
            _projection_locks[f"{int(user_id)}:{conversation_id}:{normalized_turn}"] = lock
    if lock is None:
        return await _write_projection(
            db, user_id, conversation_id, role, text,
            project_id=project_id, client_turn_id=normalized_turn or None,
            response=response, images=images,
        )
    async with lock:
        return await _write_projection(
            db, user_id, conversation_id, role, text,
            project_id=project_id, client_turn_id=normalized_turn,
            response=response, images=images,
        )


async def _write_projection(
    db: AsyncSession,
    user_id: Any,
    conversation_id: str,
    role: str,
    text: str,
    *,
    project_id: int | None,
    client_turn_id: str | None,
    response: dict[str, Any] | None,
    images: list[str] | None,
) -> bool:
    if client_turn_id:
        try:
            async with db.begin_nested():
                db.add(AgentTurnReceipt(
                    user_id=int(user_id), conversation_id=conversation_id,
                    client_turn_id=client_turn_id, role=role,
                ))
                await db.flush()
        except IntegrityError:
            return False
    now = datetime.now()
    content: dict[str, Any] = {
        "role": role,
        "text": str(text or ""),
        "at": now.isoformat(timespec="seconds"),
    }
    display_images = [str(item).strip() for item in (images or []) if str(item).strip()][:9]
    if display_images:
        content["images"] = display_images
    if response is not None:
        content["response"] = response
    if client_turn_id:
        content["client_turn_id"] = client_turn_id
    db.add(AgentConversationMessage(
        user_id=int(user_id), conversation_id=conversation_id,
        project_id=int(project_id) if project_id is not None else None,
        role=role, content_json=json.dumps(content, ensure_ascii=False),
        created_at=now,
    ))
    return True


async def append_conversation_response(db: AsyncSession, user_id: Any,
                                       conversation_id: str | None,
                                       response: dict[str, Any],
                                       *,
                                       project_id: int | None = None) -> None:

    if not user_id or not conversation_id:
        return
    now = datetime.now()
    content = {
        "role": "assistant",
        "text": str(response.get("reply") or ""),
        "response": response,
        "at": now.isoformat(timespec="seconds"),
    }
    db.add(AgentConversationMessage(
        user_id=int(user_id), conversation_id=conversation_id,
        project_id=int(project_id) if project_id is not None else None,
        role="assistant", content_json=json.dumps(content, ensure_ascii=False),
        created_at=now,
    ))
    try:
        from app.services import agent_session_events as _session_events

        _events = await _session_events.load_events(
            db, user_id=int(user_id), project_id=project_id,
            conversation_id=conversation_id,
        )
        _turn = next(
            (event.turn for event in reversed(_events)
             if event.type == "turn/start" and event.turn is not None),
            None,
        )
        await _session_events.append_event(
            db, user_id=int(user_id), project_id=project_id,
            conversation_id=conversation_id, type_="assistant/message",
            data={
                "text": str(content.get("text") or ""),
                "tool": str(response.get("tool") or ""),
                "kind": str(response.get("kind") or ""),
            },
            turn=_turn, source_kind="agent", surface_op="append",
        )
        await _session_events.append_event(
            db, user_id=int(user_id), project_id=project_id,
            conversation_id=conversation_id, type_="turn/end",
            data={"reason": "completed"}, turn=_turn, source_kind="system",
        )
    except Exception:
        logger.warning("append assistant session event failed", exc_info=True)
    await db.commit()
    await _invalidate_summary_cache(user_id, project_id)


def _conversation_content(row: AgentConversationMessage) -> dict[str, Any]:
    try:
        content = json.loads(row.content_json or "{}")
    except (TypeError, ValueError):
        content = {}
    if not isinstance(content, dict):
        content = {}
    content.setdefault("role", row.role)
    content.setdefault("text", "")
    content["at"] = row.created_at.isoformat(timespec="seconds") if row.created_at else ""
    content["id"] = int(row.id)
    return content


_SUMMARY_CACHE_CLIENT = None


async def _summary_cache_client():
    """会话列表缓存用 Redis；不可用时返回 None，功能自动回 DB。"""
    global _SUMMARY_CACHE_CLIENT
    from app.config import settings

    url = str(getattr(settings, "redis_url", "") or "")
    if not url or str(getattr(settings, "database_url", "") or "").startswith("sqlite"):
        return None
    if _SUMMARY_CACHE_CLIENT is None:
        import redis.asyncio as redis_asyncio

        _SUMMARY_CACHE_CLIENT = redis_asyncio.from_url(
            url, encoding="utf-8", decode_responses=True,
            socket_connect_timeout=1, socket_timeout=1,
        )
    return _SUMMARY_CACHE_CLIENT


def _summary_cache_scope(user_id: Any, project_id: int | None) -> str:
    return f"{int(user_id)}:{int(project_id) if project_id is not None else 0}"


async def _get_cached_summaries(user_id: Any, project_id: int | None, limit: int):
    from app.services import metrics

    client = await _summary_cache_client()
    if client is None:
        metrics.CACHE_EVENTS.labels("conversation_list", "disabled").inc()
        return None
    scope = _summary_cache_scope(user_id, project_id)
    try:
        version = await client.get(f"gdjl:conv:sumver:{scope}") or "0"
        raw = await client.get(f"gdjl:conv:sum:{scope}:{limit}:{version}")
        if raw is None:
            metrics.CACHE_EVENTS.labels("conversation_list", "miss").inc()
            return None
        data = json.loads(raw)
        if isinstance(data, list):
            metrics.CACHE_EVENTS.labels("conversation_list", "hit").inc()
            return data
        metrics.CACHE_EVENTS.labels("conversation_list", "error").inc()
        return None
    except Exception:
        metrics.CACHE_EVENTS.labels("conversation_list", "error").inc()
        return None


async def _set_cached_summaries(user_id: Any, project_id: int | None, limit: int, summaries: list[dict[str, Any]]) -> None:
    client = await _summary_cache_client()
    if client is None:
        return
    scope = _summary_cache_scope(user_id, project_id)
    try:
        version = await client.get(f"gdjl:conv:sumver:{scope}") or "0"
        await client.setex(
            f"gdjl:conv:sum:{scope}:{limit}:{version}", 5,
            json.dumps(summaries, ensure_ascii=False, default=str),
        )
    except Exception:
        pass


async def _invalidate_summary_cache(user_id: Any, project_id: int | None) -> None:
    client = await _summary_cache_client()
    if client is None:
        return
    scope = _summary_cache_scope(user_id, project_id)
    try:
        await client.incr(f"gdjl:conv:sumver:{scope}")
        await client.expire(f"gdjl:conv:sumver:{scope}", 86400)
    except Exception:
        pass


async def list_conversation_summaries(db: AsyncSession, user_id: Any,
                                      limit: int = 30,
                                      *,
                                      project_id: int | None = None,
                                      ) -> list[dict[str, Any]]:

    if not user_id:
        return []
    capped_limit = max(1, min(int(limit or 30), 100))
    cached = await _get_cached_summaries(user_id, project_id, capped_limit)
    if cached is not None:
        return cached
    latest_ids = select(
        func.max(AgentConversationMessage.id).label("max_id")
    ).where(
        AgentConversationMessage.user_id == int(user_id),
        _project_condition(AgentConversationMessage, project_id),
    ).group_by(
        AgentConversationMessage.conversation_id
    ).subquery()
    latest_rows = (await db.execute(select(AgentConversationMessage).join(
        latest_ids, AgentConversationMessage.id == latest_ids.c.max_id,
    ).order_by(AgentConversationMessage.created_at.desc()).limit(capped_limit))).scalars().all()
    conversation_ids = [row.conversation_id for row in latest_rows]
    rows = []
    if conversation_ids:
        rows = (await db.execute(select(AgentConversationMessage).where(
            AgentConversationMessage.user_id == int(user_id),
            _project_condition(AgentConversationMessage, project_id),
            AgentConversationMessage.conversation_id.in_(conversation_ids),
        ).order_by(AgentConversationMessage.id.asc()))).scalars().all()
    buckets: dict[str, list[AgentConversationMessage]] = {}
    for row in rows:
        buckets.setdefault(row.conversation_id, []).append(row)
    summaries: list[dict[str, Any]] = []
    for latest in latest_rows:
        messages = buckets.get(latest.conversation_id, [])
        first_text = ""
        for item in messages:
            if item.role != "user":
                continue
            text = _conversation_content(item).get("text", "")
            if text:
                first_text = text
                break
        title = str(first_text or "新对话").strip().replace("\n", " ")[:40]
        summaries.append({
            "conversation_id": latest.conversation_id,
            "title": title,
            "message_count": len(messages),
            "updated_at": latest.created_at.isoformat(timespec="seconds"),
            "updatedAt": latest.created_at.strftime("%m/%d %H:%M"),
        })


    known_ids = {item["conversation_id"] for item in summaries}
    memory_rows = (await db.execute(select(AgentConversationMemory).where(
        AgentConversationMemory.user_id == int(user_id),
        _project_condition(AgentConversationMemory, project_id),
    ).order_by(AgentConversationMemory.updated_at.desc()).limit(capped_limit))).scalars().all()
    for memory in memory_rows:
        if memory.conversation_id in known_ids:
            continue
        try:
            legacy = json.loads(memory.messages_json or "[]")
        except (TypeError, ValueError):
            legacy = []
        legacy_messages = [
            item for item in legacy
            if isinstance(item, dict) and str(item.get("text") or "").strip()
        ]
        if not legacy_messages:
            continue
        summaries.append({
            "conversation_id": memory.conversation_id,
            "title": str(legacy_messages[0].get("text") or "新对话").replace("\n", " ")[:40],
            "message_count": len(legacy_messages),
            "updated_at": memory.updated_at.isoformat(timespec="seconds"),
            "updatedAt": memory.updated_at.strftime("%m/%d %H:%M"),
        })
    summaries.sort(key=lambda item: item["updated_at"], reverse=True)
    result = summaries[:capped_limit]
    await _set_cached_summaries(user_id, project_id, capped_limit, result)
    return result


async def get_conversation_detail(db: AsyncSession, user_id: Any,
                                  conversation_id: str,
                                  *,
                                  project_id: int | None = None,
                                  limit: int | None = None,
                                  before_id: int | None = None,
                                  ) -> dict[str, Any] | None:

    if not user_id or not conversation_id:
        return None
    conditions = (
        AgentConversationMessage.user_id == int(user_id),
        _project_condition(AgentConversationMessage, project_id),
        AgentConversationMessage.conversation_id == conversation_id,
    )
    page_size = max(1, min(int(limit), 100)) if limit else 0
    if page_size:
        query = select(AgentConversationMessage).where(*conditions).order_by(
            AgentConversationMessage.id.desc(),
        ).limit(page_size)
        if before_id is not None:
            query = query.where(AgentConversationMessage.id < int(before_id))
        page = list((await db.execute(query)).scalars().all())
        page.reverse()
        total = int(await db.scalar(
            select(func.count()).select_from(AgentConversationMessage).where(*conditions)
        ) or 0)
        rows = page
    else:
        rows = list((await db.execute(select(AgentConversationMessage).where(
            *conditions,
        ).order_by(AgentConversationMessage.id.asc()))).scalars().all())
        total = len(rows)

    messages = [_conversation_content(row) for row in rows]
    if not messages:
        # 分页空页不是“没有消息表”，不能回退到 legacy memory：
        # before_id 翻过头时 total 仍 >0，应直接返回 None。
        if page_size and total > 0:
            return None

        memory = (await db.execute(select(AgentConversationMemory).where(
            AgentConversationMemory.user_id == int(user_id),
            _project_condition(AgentConversationMemory, project_id),
            AgentConversationMemory.conversation_id == conversation_id,
        ))).scalars().first()
        if memory:
            try:
                legacy = json.loads(memory.messages_json or "[]")
            except (TypeError, ValueError):
                legacy = []
            messages = [
                {"role": "user", "text": str(item.get("text") or ""), "at": str(item.get("at") or "")}
                for item in legacy if isinstance(item, dict) and item.get("text")
            ]
        total = len(messages)
    if not messages:
        return None
    first_user_row = (await db.execute(
        select(AgentConversationMessage).where(
            *conditions, AgentConversationMessage.role == "user",
        ).order_by(AgentConversationMessage.id.asc()).limit(1)
    )).scalars().first()
    first_user = _conversation_content(first_user_row) if first_user_row else {}
    last = messages[-1]
    updated_at = str(last.get("at") or "")
    oldest_id = int(rows[0].id) if rows else None
    has_more = False
    if page_size and oldest_id is not None:
        if before_id is None:
            has_more = total > len(page)
        elif len(page) < page_size:
            has_more = False
        else:
            has_more = bool(await db.scalar(
                select(func.count()).select_from(AgentConversationMessage).where(
                    *conditions, AgentConversationMessage.id < oldest_id,
                )
            ))
    return {
        "conversation_id": conversation_id,
        "title": str(first_user.get("text") or "新对话").replace("\n", " ")[:40],
        "message_count": total,
        "updated_at": updated_at,
        "messages": messages,
        "has_more": has_more,
        "oldest_message_id": oldest_id,
    }


async def delete_conversation(db: AsyncSession, user_id: Any,
                              conversation_id: str,
                              *,
                              project_id: int | None = None) -> bool:

    if not user_id or not conversation_id:
        return False
    result = await db.execute(delete(AgentConversationMessage).where(
        AgentConversationMessage.user_id == int(user_id),
        _project_condition(AgentConversationMessage, project_id),
        AgentConversationMessage.conversation_id == conversation_id,
    ))
    await db.execute(delete(AgentConversationMemory).where(
        AgentConversationMemory.user_id == int(user_id),
        _project_condition(AgentConversationMemory, project_id),
        AgentConversationMemory.conversation_id == conversation_id,
    ))
    await db.commit()
    await _invalidate_summary_cache(user_id, project_id)
    return bool(result.rowcount)
