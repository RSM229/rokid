"""Agent run claim/state helpers (I1).

Only claim is implemented here: a short conversation-scoped lock, idempotent
request_id lookup, running conflict, and stale cleanup. It deliberately does
not execute or cancel a run; I2 wires it into the runtime.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Awaitable, Callable

from sqlalchemy import select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models.agent_draft import AgentRequestTrace
from app.services import agent_runtime, agent_session_events

logger = logging.getLogger(__name__)

LOCK_TTL_MS = 8000
_REDIS_RELEASE = (
    "if redis.call('get', KEYS[1]) == ARGV[1] "
    "then return redis.call('del', KEYS[1]) else return 0 end"
)
_local_locks: dict[str, asyncio.Lock] = {}
_redis_client = None
_redis_failed = False


class RunCancelled(RuntimeError):
    """Explicit user cancellation observed at a step boundary."""


class RunLockError(RuntimeError):
    """The conversation-scoped claim lock could not be acquired."""


@dataclass(frozen=True)
class ClaimOutcome:
    """claimed: new trace; replay: terminal trace; conflict: another run."""

    kind: str
    trace: AgentRequestTrace | None = None
    reason: str = ""


def _project_scope(project_id: int | None) -> int:
    return int(project_id) if project_id is not None else 0


def _lock_key(user_id: int, project_id: int | None, conversation_id: str) -> str:
    return f"gdjl:runlock:{int(user_id)}:{_project_scope(project_id)}:{conversation_id}"


def _is_stale(trace: AgentRequestTrace, seconds: int | None = None,
              now: datetime | None = None) -> bool:
    if str(trace.status or "") != "running":
        return False
    value = int(seconds if seconds is not None else settings.agent_run_stale_seconds)
    if value <= 0:
        return False
    updated = trace.updated_at or trace.started_at
    if updated is None:
        return False
    return updated <= (now or datetime.now()) - timedelta(seconds=value)


async def _redis():
    global _redis_client, _redis_failed
    if _redis_failed:
        return None
    url = str(getattr(settings, "redis_url", "") or "")
    if not url:
        return None
    if _redis_client is None:
        try:
            import redis.asyncio as redis_asyncio

            _redis_client = redis_asyncio.from_url(
                url, encoding="utf-8", decode_responses=True,
                socket_connect_timeout=2, socket_timeout=2,
            )
        except Exception:
            _redis_failed = True
            logger.warning("agent run redis lock unavailable", exc_info=True)
            return None
    return _redis_client


async def _acquire_lock(db: AsyncSession, key: str) -> Callable[[], Awaitable[None]]:
    """Return a release callable; fail closed if no lock backend is available."""
    dialect = db.get_bind().dialect.name
    token = uuid.uuid4().hex
    timeout = float(settings.agent_run_lock_timeout_s or 3)

    if dialect != "sqlite":
        client = await _redis()
        if client is not None:
            try:
                acquired = bool(await client.set(key, token, nx=True, px=LOCK_TTL_MS))
            except Exception:
                logger.warning("agent run redis lock failed; falling back", exc_info=True)
            else:
                if not acquired:
                    raise RunLockError("run lock busy")
                async def release_redis() -> None:
                    try:
                        await client.eval(_REDIS_RELEASE, 1, key, token)
                    except Exception:
                        logger.warning("agent run redis unlock failed", exc_info=True)
                return release_redis

        if dialect == "mysql":
            bind = db.get_bind()
            conn = await bind.connect()
            lock_name = "gdjl:run:" + hashlib.sha1(key.encode("utf-8")).hexdigest()
            try:
                got = await conn.scalar(
                    text("SELECT GET_LOCK(:name, :timeout)"),
                    {"name": lock_name, "timeout": max(1, int(timeout))},
                )
                if int(got or 0) != 1:
                    raise RunLockError("run lock timeout")
            except Exception:
                await conn.close()
                raise
            async def release_db() -> None:
                try:
                    await conn.execute(text("SELECT RELEASE_LOCK(:name)"), {"name": lock_name})
                except Exception:
                    logger.warning("agent run mysql unlock failed", exc_info=True)
                finally:
                    await conn.close()
            return release_db

    local_key = f"{id(asyncio.get_running_loop())}:{key}"
    lock = _local_locks.setdefault(local_key, asyncio.Lock())
    try:
        await asyncio.wait_for(lock.acquire(), timeout=max(0.1, timeout))
    except asyncio.TimeoutError as exc:
        raise RunLockError("run lock timeout") from exc
    async def release_local() -> None:
        lock.release()
    return release_local


def _conversation_condition(user_id: int, project_id: int | None, conversation_id: str):
    conditions = [
        AgentRequestTrace.user_id == int(user_id),
        AgentRequestTrace.conversation_id == conversation_id,
    ]
    if project_id is None:
        conditions.append(AgentRequestTrace.project_id.is_(None))
    else:
        conditions.append(AgentRequestTrace.project_id == int(project_id))
    return conditions


async def mark_stale(db: AsyncSession, trace: AgentRequestTrace, *, reason: str) -> None:
    now = datetime.now()
    trace.status = "failed"
    trace.error_stage = "stale"
    trace.error_message = reason[:4000]
    trace.updated_at = now
    trace.finished_at = now
    trace.duration_ms = max(0, int((now - trace.started_at).total_seconds() * 1000))
    try:
        await agent_session_events.append_event(
            db,
            user_id=int(trace.user_id),
            project_id=trace.project_id,
            conversation_id=str(trace.conversation_id or ""),
            type_="run/stale",
            data={"request_id": trace.request_id, "reason": reason},
            turn=0,
            source_kind="system",
        )
    except Exception:
        logger.warning("append run/stale event failed", exc_info=True)
    await db.commit()


async def claim_run(
    db: AsyncSession,
    *,
    user_id: int,
    project_id: int | None,
    conversation_id: str,
    request_id: str,
    endpoint: str = "/api/agent/runtime/chat",
    stale_seconds: int | None = None,
) -> ClaimOutcome:
    """Claim one conversation run; never executes the run."""
    uid = int(user_id)
    cid = str(conversation_id or "").strip()[:64]
    rid = agent_runtime.normalize_request_id(request_id)
    if not cid or not rid:
        raise ValueError("conversation_id and request_id are required")

    release = await _acquire_lock(db, _lock_key(uid, project_id, cid))
    try:
        existing = (await db.execute(select(AgentRequestTrace).where(
            AgentRequestTrace.request_id == rid,
            AgentRequestTrace.user_id == uid,
        ))).scalars().first()
        if existing is not None:
            if existing.project_id != project_id:
                return ClaimOutcome("conflict", existing, "scope")
            status = str(existing.status or "")
            if status == "running":
                if _is_stale(existing, stale_seconds):
                    # 同一 request_id 的旧运行已过期（进程重启/请求中断）：
                    # 接管复用该行重跑。不能返回 409，否则前端「点击重发」
                    # 会一直失败，直到换一个新的 request_id。
                    # 接管必须是条件更新：三副本下两个重发可能同时读到 stale 行，
                    # 只有真正把该行从 stale 改成 running 的那个请求算接管成功。
                    now = datetime.now()
                    stale_value = int(stale_seconds if stale_seconds is not None
                                      else settings.agent_run_stale_seconds)
                    taken = await db.execute(
                        update(AgentRequestTrace)
                        .where(
                            AgentRequestTrace.id == existing.id,
                            AgentRequestTrace.status == "running",
                            AgentRequestTrace.updated_at <= now - timedelta(seconds=stale_value),
                        )
                        .values(
                            current_stage="claim",
                            started_at=now,
                            updated_at=now,
                            finished_at=None,
                            duration_ms=None,
                            error_stage="",
                            error_message="",
                            result_json="{}",
                            stages_json="[]",
                            cancel_requested=False,
                        )
                    )
                    await db.commit()
                    await db.refresh(existing)
                    if (taken.rowcount or 0) != 1:
                        # 另一个请求已抢先接管（或旧运行刚好完成），按现有状态处理。
                        status = str(existing.status or "")
                        if status == "running":
                            return ClaimOutcome("conflict", existing, "running")
                        if status in {"completed", "waiting"}:
                            return ClaimOutcome("replay", existing, status)
                        return ClaimOutcome("conflict", existing, status or "failed")
                    return ClaimOutcome("claimed", existing, "stale-takeover")
                return ClaimOutcome("conflict", existing, "running")
            if status in {"completed", "waiting"}:
                return ClaimOutcome("replay", existing, status)
            return ClaimOutcome("conflict", existing, status or "failed")

        active = (await db.execute(select(AgentRequestTrace).where(
            *_conversation_condition(uid, project_id, cid),
            AgentRequestTrace.status == "running",
            AgentRequestTrace.endpoint == endpoint[:80],
        ).order_by(AgentRequestTrace.id.desc()))).scalars().first()
        if active is not None:
            if _is_stale(active, stale_seconds):
                await mark_stale(db, active, reason="claim replaced stale active run")
            else:
                return ClaimOutcome("conflict", active, "running")

        row = AgentRequestTrace(
            request_id=rid,
            user_id=uid,
            project_id=project_id,
            conversation_id=cid,
            endpoint=endpoint[:80],
            status="running",
            current_stage="claim",
            started_at=datetime.now(),
            updated_at=datetime.now(),
        )
        db.add(row)
        try:
            await db.commit()
        except IntegrityError:
            # 🔴 2026-12-10：progress 并发先插了同一 request_id 的 trace 行
            # （三副本下 chat 与 progress/batch 分到不同副本，Redis 锁也挡不住
            # 跨副本 INSERT-SELECT 竞态）。撞唯一索引 1062 ≠ 业务冲突——
            # 回滚后重查，按已存在行处理，绝不 500。
            await db.rollback()
            existing = (await db.execute(select(AgentRequestTrace).where(
                AgentRequestTrace.request_id == rid,
                AgentRequestTrace.user_id == uid,
            ))).scalars().first()
            if existing is None:
                raise
            if existing.project_id != project_id:
                return ClaimOutcome("conflict", existing, "scope")
            status = str(existing.status or "")
            if status == "running":
                return ClaimOutcome("conflict", existing, "running")
            if status in {"completed", "waiting"}:
                return ClaimOutcome("replay", existing, status)
            return ClaimOutcome("conflict", existing, status or "failed")
        await db.refresh(row)
        return ClaimOutcome("claimed", row, "claimed")
    finally:
        await release()

async def active_run(
    db: AsyncSession,
    *,
    user_id: int,
    project_id: int | None,
    conversation_id: str,
    endpoint: str = "/api/agent/runtime/chat",
    stale_seconds: int | None = None,
) -> AgentRequestTrace | None:
    """Return the current running trace, marking a stale one failed."""
    rows = (await db.execute(select(AgentRequestTrace).where(
        *_conversation_condition(int(user_id), project_id, str(conversation_id)[:64]),
        AgentRequestTrace.status == "running",
        AgentRequestTrace.endpoint == endpoint[:80],
    ).order_by(AgentRequestTrace.id.desc()))).scalars().all()
    for row in rows:
        if _is_stale(row, stale_seconds):
            await mark_stale(db, row, reason="active-run query found stale trace")
            continue
        return row
    return None


async def request_cancel(
    db: AsyncSession,
    *,
    user_id: int,
    project_id: int | None,
    request_id: str,
) -> AgentRequestTrace | None:
    """Set cancel_requested for one owned trace; terminal traces are unchanged."""
    rid = agent_runtime.normalize_request_id(request_id)
    row = (await db.execute(select(AgentRequestTrace).where(
        AgentRequestTrace.request_id == rid,
        AgentRequestTrace.user_id == int(user_id),
    ))).scalars().first()
    if row is None or row.project_id != project_id:
        return None
    if str(row.status or "") not in {"completed", "failed", "cancelled", "waiting"}:
        row.cancel_requested = True
        row.updated_at = datetime.now()
        await db.commit()
    return row


async def is_cancel_requested(
    db: AsyncSession, *, user_id: int, request_id: str,
) -> bool:
    rid = agent_runtime.normalize_request_id(request_id)
    value = await db.scalar(select(AgentRequestTrace.cancel_requested).where(
        AgentRequestTrace.request_id == rid,
        AgentRequestTrace.user_id == int(user_id),
    ))
    return bool(value)
