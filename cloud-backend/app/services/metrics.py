"""Prometheus 指标：HTTP、模型、DB 池、调度 leader。

不依赖外部 collector 也能用 /metrics 验证；生产由 Prometheus 抓取。
"""
from __future__ import annotations

import re
import time
from typing import Any

from prometheus_client import Counter, Gauge, Histogram, generate_latest

HTTP_REQUESTS = Counter(
    "gdjl_http_requests_total", "HTTP requests", ["method", "path", "status"],
)
HTTP_LATENCY = Histogram(
    "gdjl_http_request_duration_seconds", "HTTP latency", ["method", "path"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60),
)
MODEL_SLOTS = Gauge("gdjl_model_slots_in_use", "Model slots currently held", ["model"])
MODEL_QUEUE_WAIT = Histogram(
    "gdjl_model_queue_wait_seconds", "Time waiting for a model slot", ["model"],
    buckets=(0.001, 0.005, 0.01, 0.05, 0.1, 0.5, 1, 2, 5, 10, 30),
)
SCHEDULER_LEADER = Gauge("gdjl_scheduler_leader", "1 if this instance is scheduler leader")
DB_POOL_CHECKED_OUT = Gauge("gdjl_db_pool_checked_out", "Checked out DB connections")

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
    return generate_latest()


def timer() -> float:
    return time.perf_counter()
