"""上下文预算、计量、工具结果剪枝与保留尾部选择（纯函数，无 DB 依赖）。

设计依据：docs/监理Agent-上下文管理设计-v1.md
- 阈值：min(W × threshold_ratio, W − output_reserve − headroom)
- 保留：message_budget × retain_ratio
- 先剪工具结果，再决定是否摘要
- 保留尾部时不得拆开 assistant tool_call / tool_result
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass
from typing import Any, Callable

Message = dict[str, Any]


@dataclass(frozen=True)
class ContextBudget:
    context_window: int | None
    output_reserve: int
    headroom_tokens: int
    threshold_ratio: float
    retain_ratio: float
    max_tool_result_tokens: int
    summary_max_tokens: int
    chars_per_token: float

    def validate(self) -> None:
        if self.context_window is not None and self.context_window <= 0:
            raise ValueError("context_window must be a positive integer or None")
        if self.output_reserve < 0:
            raise ValueError("output_reserve must be non-negative")
        if self.headroom_tokens < 0:
            raise ValueError("headroom_tokens must be non-negative")
        if not 0 < self.threshold_ratio < 1:
            raise ValueError("threshold_ratio must be between 0 and 1")
        if not 0 < self.retain_ratio < 1:
            raise ValueError("retain_ratio must be between 0 and 1")
        if self.max_tool_result_tokens <= 0:
            raise ValueError("max_tool_result_tokens must be positive")
        if self.summary_max_tokens <= 0:
            raise ValueError("summary_max_tokens must be positive")
        if self.chars_per_token <= 0:
            raise ValueError("chars_per_token must be positive")
        if self.context_window is None:
            return
        message_budget = self.context_window - self.output_reserve
        if message_budget <= 0:
            raise ValueError("context_window must exceed output_reserve")
        pressure_budget = message_budget - self.headroom_tokens
        if pressure_budget <= 0:
            raise ValueError(
                "context_window - output_reserve - headroom_tokens must be positive"
            )
        threshold = self.threshold_tokens
        retain = self.retain_tokens
        if threshold is None or retain is None or retain >= threshold:
            raise ValueError("retain_tokens must be less than threshold_tokens")

    @property
    def message_budget(self) -> int | None:
        if self.context_window is None:
            return None
        return self.context_window - self.output_reserve

    @property
    def threshold_tokens(self) -> int | None:
        if self.context_window is None:
            return None
        message_budget = self.context_window - self.output_reserve
        pressure_budget = message_budget - self.headroom_tokens
        return int(min(self.context_window * self.threshold_ratio, pressure_budget))

    @property
    def retain_tokens(self) -> int | None:
        message_budget = self.message_budget
        if message_budget is None:
            return None
        return int(message_budget * self.retain_ratio)


def default_budget(provider: str | None = None, model: str | None = None) -> ContextBudget:
    """从部署配置构建预算；窗口未知时为 None，不伪造百分比。

    provider/model 用于取 per-model profile；不再使用单一全局窗口。
    """
    from app.config import settings
    from app.services.model_profiles import profile_for

    profile = profile_for(provider, model)
    window = int(profile.context_window or 0)
    budget = ContextBudget(
        context_window=window if window > 0 else None,
        output_reserve=int(profile.max_output_tokens or settings.agent_runtime_max_output_tokens),
        headroom_tokens=int(getattr(settings, "agent_context_headroom_tokens", 65536)),
        threshold_ratio=float(getattr(settings, "agent_context_threshold_ratio", 0.8)),
        retain_ratio=float(getattr(settings, "agent_context_retain_ratio", 0.16)),
        max_tool_result_tokens=int(getattr(settings, "agent_context_max_tool_result_tokens", 2000)),
        summary_max_tokens=int(getattr(settings, "agent_context_summary_max_tokens", 8192)),
        chars_per_token=float(getattr(settings, "agent_context_chars_per_token", 2.0)),
    )
    budget.validate()
    return budget


def estimate_text_tokens(text: str, chars_per_token: float = 2.0) -> int:
    """保守估算：字符密度 + 4 token 结构开销。"""
    if not text:
        return 4
    return 4 + int(math.ceil(len(text) / chars_per_token))


def _content_text(content: Any) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    try:
        return json.dumps(content, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return str(content)


def _content_tokens(content: Any, chars_per_token: float) -> int:
    text = _content_text(content)
    if not text:
        return 0
    return int(math.ceil(len(text) / chars_per_token))


def estimate_message_tokens(message: Message, chars_per_token: float = 2.0) -> int:
    total = 4  # role/framing
    total += _content_tokens(message.get("content"), chars_per_token)
    tool_calls = message.get("tool_calls")
    if tool_calls:
        total += _content_tokens(tool_calls, chars_per_token)
    return total


def estimate_messages_tokens(messages: list[Message], chars_per_token: float = 2.0) -> int:
    return sum(estimate_message_tokens(message, chars_per_token) for message in messages)


@dataclass
class PruneStats:
    pruned: int = 0
    chars_before: int = 0
    chars_after: int = 0
    spill_ids: list[str] | None = None

    def __post_init__(self) -> None:
        if self.spill_ids is None:
            self.spill_ids = []


def prune_tool_results(
    messages: list[Message],
    *,
    max_tool_result_tokens: int,
    chars_per_token: float = 2.0,
    spill: Callable[[str], str] | None = None,
    force: bool = False,
) -> tuple[list[Message], PruneStats]:
    """只改写 role=tool 的超大结果，保留头尾与 spill 句柄；不删除消息、不拆配对。

    force=False 时已压缩结果不会被再次截断；压力升级时 force=True 可再压。
    """
    stats = PruneStats()
    result: list[Message] = []
    max_chars = max(1, int(max_tool_result_tokens * chars_per_token))
    for message in messages:
        if message.get("role") != "tool":
            result.append(message)
            continue
        text = _content_text(message.get("content"))
        stats.chars_before += len(text)
        if not force and "[...工具结果已压缩" in text:
            result.append(message)
            stats.chars_after += len(text)
            continue
        if estimate_text_tokens(text, chars_per_token) <= max_tool_result_tokens:
            result.append(message)
            stats.chars_after += len(text)
            continue
        head_chars = max(64, int(max_chars * 0.55))
        tail_chars = max(64, int(max_chars * 0.25))
        head = text[:head_chars]
        tail = text[-tail_chars:] if tail_chars else ""
        spill_id = ""
        if spill is not None:
            try:
                spill_id = str(spill(text) or "")
            except Exception:
                spill_id = ""
        marker = (
            f"\n\n[...工具结果已压缩：原 {len(text)} 字符"
            + (f"，spill_id={spill_id}，可用 read_spill 读取" if spill_id else "")
            + "；以下保留开头与结尾...]\n\n"
        )
        compacted = head + marker + tail
        updated = dict(message)
        updated["content"] = compacted
        result.append(updated)
        stats.pruned += 1
        stats.chars_after += len(compacted)
        if spill_id:
            stats.spill_ids.append(spill_id)
    return result, stats


def _has_tool_calls(message: Message) -> bool:
    return bool(message.get("tool_calls"))


def select_retained_start(
    messages: list[Message], *,
    retain_tokens: int,
    chars_per_token: float = 2.0,
) -> int:
    """返回保留尾部起始下标；system 头由调用方保留。

    规则：
    - 从尾部向前累计，直到 retain_tokens；
    - 起点不能是 role=tool，必须回退到对应的 assistant tool_calls；
    - 不拆分同一 assistant 的多个 tool result。
    """
    if retain_tokens <= 0 or not messages:
        return len(messages)
    total = 0
    start = len(messages)
    for index in range(len(messages) - 1, -1, -1):
        total += estimate_message_tokens(messages[index], chars_per_token)
        start = index
        if total >= retain_tokens:
            break

    while start > 0 and messages[start].get("role") == "tool":
        start -= 1
    while start > 0 and messages[start].get("role") == "tool" and _has_tool_calls(messages[start - 1]):
        start -= 1
    return start


def select_compaction_range(
    messages: list[Message], *,
    retain_tokens: int,
    chars_per_token: float = 2.0,
) -> tuple[int, int] | None:
    """返回可压缩的 [start, end) 区间；system 头保留，尾部保留。"""
    start = select_retained_start(
        messages, retain_tokens=retain_tokens, chars_per_token=chars_per_token,
    )
    if start <= 1:
        return None
    return 1, start
