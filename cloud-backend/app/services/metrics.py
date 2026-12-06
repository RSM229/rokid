"""Prometheus 指标：HTTP、模型、DB 池、调度 leader。

不依赖外部 collector 也能用 /metrics 验证；生产由 Prometheus 抓取。
"""
from __future__ import annotations

import re
import time
from typing import Any

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram, ProcessCollector, generate_latest

METRICS_REGISTRY = CollectorRegistry()
ProcessCollector(registry=METRICS_REGISTRY)

HTTP_REQUESTS = Counter(
    "gdjl_http_requests_total", "HTTP requests", ["method", "path", "status"],
    registry=METRICS_REGISTRY,
)
HTTP_LATENCY = Histogram(
    "gdjl_http_request_duration_seconds", "HTTP latency", ["method", "path"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60),
    registry=METRICS_REGISTRY,
)
CACHE_EVENTS = Counter(
    "gdjl_cache_events_total", "Cache hit/miss/error events", ["cache", "result"],
    registry=METRICS_REGISTRY,
)
MODEL_SLOTS = Gauge(
    "gdjl_model_slots_in_use", "Model slots currently held", ["model"],
    registry=METRICS_REGISTRY,
)
MODEL_QUEUE_WAIT = Histogram(
    "gdjl_model_queue_wait_seconds", "Time waiting for a model slot", ["model"],
    buckets=(0.001, 0.005, 0.01, 0.05, 0.1, 0.5, 1, 2, 5, 10, 30),
    registry=METRICS_REGISTRY,
)
SCHEDULER_LEADER = Gauge(
    "gdjl_scheduler_leader", "1 if this instance is scheduler leader",
    registry=METRICS_REGISTRY,
)
DB_POOL_CHECKED_OUT = Gauge(
    "gdjl_db_pool_checked_out", "Checked out DB connections",
    registry=METRICS_REGISTRY,
)
REDIS_UP = Gauge(
    "gdjl_redis_up", "1 if Redis ping succeeds",
    registry=METRICS_REGISTRY,
)
REDIS_PING_SECONDS = Gauge(
    "gdjl_redis_ping_seconds", "Redis PING latency in seconds",
    registry=METRICS_REGISTRY,
)
EVENT_LOOP_LAG = Gauge(
    "gdjl_event_loop_lag_seconds", "Async event loop scheduling lag in seconds",
    registry=METRICS_REGISTRY,
)

_ID_RE = re.compile(r"/\d+(?=/|$)")
_UUID_RE = re.compile(r"/[0-9a-fA-F]{8}-[0-9a-fA-F-]{27,}(?=/|$)")


def normalize_path(path: str) -> str:
    path = _UUID_RE.sub("/{id}", path or "/")
    path = _ID_RE.sub("/{id}", path)
    return path[:160] or "/"


def observe_http(method: str, path: str, status: int, duration_s: float) -> None:
    label = normalize_path(path)
    HTTP_REQUESTS.labels(method.upper(), label, str(status)).inc()
    HTTP_LATENCY.labels(method.upper(), label).observe(max(0.0, duration_s))


def observe_model_wait(model: str, wait_s: float) -> None:
    MODEL_QUEUE_WAIT.labels(model or "default").observe(max(0.0, wait_s))


def set_model_slots(model: str, value: int) -> None:
    MODEL_SLOTS.labels(model or "default").set(value)


def set_scheduler_leader(value: bool) -> None:
    SCHEDULER_LEADER.set(1 if value else 0)


def set_db_pool_checked_out(value: int) -> None:
    DB_POOL_CHECKED_OUT.set(value)


def render() -> bytes:
    from app.db import engine

    try:
        set_db_pool_checked_out(int(engine.pool.checkedout()))
    except Exception:
        pass
    return generate_latest(METRICS_REGISTRY)


async def refresh_external_gauges() -> None:
    """把 Redis 中的全局状态同步到本进程 gauge。

    uvicorn 多 worker 下 /metrics 可能由非 leader 进程响应；per-process gauge
    会误导告警。这里以 Redis 为准覆盖 leader / model slots。
    """
    from app.config import settings

    url = str(getattr(settings, "redis_url", "") or "")
    if not url:
        REDIS_UP.set(0)
        return
    started = time.perf_counter()
    try:
        import redis.asyncio as redis_asyncio

        client = redis_asyncio.from_url(
            url, encoding="utf-8", decode_responses=True,
            socket_connect_timeout=1, socket_timeout=1,
        )
        try:
            await client.ping()
            REDIS_UP.set(1)
            REDIS_PING_SECONDS.set(time.perf_counter() - started)
            leader = await client.exists("gdjl:scheduler:leader")
            set_scheduler_leader(bool(leader))
            async for key in client.scan_iter(match="gdjl:model:slots:*", count=200):
                value = await client.get(key)
                if value is None:
                    continue
                label = key.rsplit(":", 1)[-1] or "default"
                set_model_slots(label, int(value))
        finally:
            await client.aclose()
    except Exception:
        REDIS_UP.set(0)


def timer() -> float:
    return time.perf_counter()
