"""会话事件 seq 的 Redis 原子分配。

MySQL GET_LOCK + commit 版本保证正确，但每事件一个事务；Redis INCR 更快。
Redis 不可用时返回 None，调用方回退 DB 锁路径。
"""
from __future__ import annotations

import logging

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.agent_session_event import AgentSessionEvent

logger = logging.getLogger(__name__)
_client = None
_failed = False


async def _redis_client(url: str):
    global _client, _failed
    if _failed or not url:
        return None
    if _client is None:
        try:
            import redis.asyncio as redis_asyncio

            _client = redis_asyncio.from_url(
                url, encoding="utf-8", decode_responses=True,
                socket_connect_timeout=2, socket_timeout=2,
            )
        except Exception:
            _failed = True
            logger.warning("Redis seq unavailable", exc_info=True)
            return None
    return _client


async def allocate_seq(
    db: AsyncSession, *, user_id: int, project_id: int | None, conversation_id: str,
) -> int | None:
    from app.config import settings

    url = str(getattr(settings, "redis_url", "") or "")
    if not url or db.get_bind().dialect.name != "mysql":
        return None
    client = await _redis_client(url)
    if client is None:
        return None
    key = f"gdjl:seq:{int(user_id)}:{conversation_id}"
    try:
        if not await client.exists(key):
            existing = await db.scalar(select(
                func.coalesce(func.max(AgentSessionEvent.seq), 0)
            ).where(
                AgentSessionEvent.user_id == int(user_id),
                AgentSessionEvent.conversation_id == conversation_id,
            ))
            await client.set(key, int(existing or 0), nx=True)
        return int(await client.incr(key))
    except Exception:
        global _failed
        _failed = True
        logger.warning("Redis seq failed; falling back to DB lock", exc_info=True)
        return None


async def allocate_turn(
    db: AsyncSession, *, user_id: int, project_id: int | None, conversation_id: str,
) -> int | None:
    """原子分配 turn，避免多副本 max(turn)+1 拿到同一个 turn。"""
    from app.config import settings

    url = str(getattr(settings, "redis_url", "") or "")
    if not url or db.get_bind().dialect.name != "mysql":
        return None
    client = await _redis_client(url)
    if client is None:
        return None
    key = f"gdjl:turn:{int(user_id)}:{conversation_id}"
    try:
        if not await client.exists(key):
            existing = await db.scalar(select(
                func.coalesce(func.max(AgentSessionEvent.turn), 0)
            ).where(
                AgentSessionEvent.user_id == int(user_id),
                AgentSessionEvent.conversation_id == conversation_id,
            ))
            await client.set(key, int(existing or 0), nx=True)
        return int(await client.incr(key))
    except Exception:
        global _failed
        _failed = True
        logger.warning("Redis turn failed; falling back to DB max+1", exc_info=True)
        return None
