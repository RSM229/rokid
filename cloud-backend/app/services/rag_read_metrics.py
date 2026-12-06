"""RAG 读取结果计数（W7 可观测性）。

进程内计数，供测试/诊断使用；不依赖 Prometheus。
"""
from __future__ import annotations

from collections import Counter

_OUTCOMES = ("entity", "fallback", "path", "missing")
_counts: Counter[str] = Counter()


def record(outcome: str) -> None:
    if outcome not in _OUTCOMES:
        outcome = "other"
    _counts[outcome] += 1


def snapshot() -> dict[str, int]:
    return {name: int(_counts.get(name, 0)) for name in (*_OUTCOMES, "other")}


def reset() -> None:
    _counts.clear()
