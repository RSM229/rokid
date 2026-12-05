"""全局模型并发闸门：Redis Lua 计数，Redis 不可用时进程内 semaphore 降级。

模型端点实测在 4 并发达到吞吐拐点；多 worker/多副本必须共享同一个上限，
否则每个进程各自 4 并发会把模型压到排队区。
"""
from __future__ import annotations

import asyncio
import logging
import time
from contextlib import asynccontextmanager
from typing import Any

logger = logging.getLogger(__name__)

_ACQUIRE_LUA = """
local key = KEYS[1]
local limit = tonumber(ARGV[1])
local ttl = tonumber(ARGV[2])
local n = redis.call('INCR', key)
if n <= limit then
  redis.call('EXPIRE', key, ttl)
  return 1
end
redis.call('DECR', key)
return 0
"""


class ModelLimiter:
    def __init__(self, redis_url: str = ""):
        self.redis_url = redis_url
        self._client: Any = None
        self._redis_failed = False
        self._local: dict[str, asyncio.Semaphore] = {}
        self._local_locks: dict[str, asyncio.Lock] = {}

    async def _redis(self):
        if not self.redis_url or self._redis_failed:
            return None
        if self._client is None:
            try:
                import redis.asyncio as redis_asyncio

                self._client = redis_asyncio.from_url(
                    self.redis_url, encoding="utf-8", decode_responses=True,
                    socket_connect_timeout=2, socket_timeout=2,
                )
            except Exception:
                self._redis_failed = True
                logger.warning("Redis client unavailable; model limiter degraded", exc_info=True)
                return None
        return self._client

    def _local_sem(self, key: str, limit: int) -> asyncio.Semaphore:
        sem = self._local.get(key)
        if sem is None:
            sem = asyncio.Semaphore(max(1, limit))
            self._local[key] = sem
        return sem

    async def _redis_acquire(self, key: str, limit: int, timeout_s: float) -> bool:
        client = await self._redis()
        if client is None:
            return False
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            try:
                ok = await client.eval(_ACQUIRE_LUA, 1, key, int(limit), 60)
                if int(ok or 0) == 1:
                    return True
            except Exception:
                self._redis_failed = True
                logger.warning("Redis model limiter failed; degrading", exc_info=True)
                return False
            await asyncio.sleep(0.05)
        raise TimeoutError("model concurrency queue timeout")

    async def _redis_release(self, key: str) -> None:
        client = await self._redis()
        if client is None:
            return
        try:
            await client.decr(key)
        except Exception:
            self._redis_failed = True
            logger.warning("Redis model limiter release failed", exc_info=True)

    @asynccontextmanager
    async def slot(self, provider: str, model: str, limit: int, timeout_s: float = 30.0):
        from app.services import metrics

        key = f"gdjl:model:slots:{provider or 'default'}:{model or 'default'}"
        label = model or "default"
        started = time.monotonic()
        used_redis = await self._redis_acquire(key, limit, timeout_s)
        if used_redis:
            metrics.observe_model_wait(label, time.monotonic() - started)
            metrics.MODEL_SLOTS.labels(label).inc()
            try:
                yield
            finally:
                metrics.MODEL_SLOTS.labels(label).dec()
                await self._redis_release(key)
            return
        sem = self._local_sem(key, limit)
        try:
            await asyncio.wait_for(sem.acquire(), timeout=timeout_s)
        except asyncio.TimeoutError as exc:
            raise TimeoutError("model concurrency queue timeout") from exc
        metrics.observe_model_wait(label, time.monotonic() - started)
        metrics.MODEL_SLOTS.labels(label).inc()
        try:
            yield
        finally:
            metrics.MODEL_SLOTS.labels(label).dec()
            sem.release()


_limiter: ModelLimiter | None = None


def get_limiter() -> ModelLimiter:
    global _limiter
    if _limiter is None:
        from app.config import settings

        _limiter = ModelLimiter(str(getattr(settings, "redis_url", "") or ""))
    return _limiter
