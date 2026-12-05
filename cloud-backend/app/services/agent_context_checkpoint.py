"""结构化会话 checkpoint：提示、校验、fallback。

设计依据：docs/监理Agent-上下文管理设计-v1.md
- 摘要必须保留目标/事实/记录/待办/证据/约束/下一步；
- 模型摘要失败/缺段时，使用确定性 fallback，并标注来源；
- 不把摘要当新事实，不编造来源。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

CHECKPOINT_SECTIONS = (
    "会话目标",
    "项目与参与方",
    "已确认事实（字段：值；来源）",
    "已生成记录/草稿/审批",
    "待补字段与未完成事项",
    "工具证据索引（seq/spill/source）",
    "用户约束与纠正",
    "下一步",
)

SYSTEM_PROMPT = """你是监理会话压缩器。把给定的会话片段压缩成可续接的 checkpoint。

只输出以下 Markdown 结构，必须保留每个标题，顺序不变；空段落写“（无）”：
## 会话目标
## 项目与参与方
## 已确认事实（字段：值；来源）
## 已生成记录/草稿/审批
## 待补字段与未完成事项
## 工具证据索引（seq/spill/source）
## 用户约束与纠正
## 下一步

规则：
- 保留精确表号、日期、时间、数量、字段名、记录 ID、审批 ID、错误串。
- 只写会话中出现过的事实；没有来源的推断不要写。
- 不写“已创建/已完成”，除非有工具回执。
- 不输出图片、不调用工具。
- 如果已有旧 checkpoint，合并仍成立的事实，丢弃过期项，不要原样复制。
"""


@dataclass
class CheckpointResult:
    text: str
    source: str  # model | fallback
    usage: dict[str, Any] | None = None
    error: str = ""


def _item_text(item: dict[str, Any]) -> str:
    return str(item.get("text") or "").strip()


def _transcript(surface: list[dict[str, Any]], *, per_item_chars: int = 1200) -> str:
    lines: list[str] = []
    for item in surface:
        text = _item_text(item)
        if not text:
            continue
        role = "用户" if item.get("role") == "user" else "助手"
        source = str(item.get("source") or "")
        seq = item.get("seq")
        lines.append(f"[{role} seq={seq} source={source}] {text[:per_item_chars]}")
    return "\n".join(lines)


def build_messages(
    surface: list[dict[str, Any]], *, prior_summary: str = "",
) -> list[dict[str, Any]]:
    parts = []
    if prior_summary.strip():
        parts.append("【已有 checkpoint（合并仍成立的事实，丢弃过期项）】\n" + prior_summary.strip())
    parts.append("【需要压缩的会话片段】\n" + _transcript(surface))
    parts.append("请输出 checkpoint。")
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": "\n\n".join(parts)},
    ]


def validate_checkpoint(text: str) -> tuple[bool, str]:
    value = str(text or "").strip()
    if not value:
        return False, "empty checkpoint"
    missing = [section for section in CHECKPOINT_SECTIONS if f"## {section}" not in value]
    if missing:
        return False, "missing sections: " + ", ".join(missing)
    if len(value) < 80:
        return False, "checkpoint too short"
    return True, ""


def _first_user(surface: list[dict[str, Any]]) -> str:
    for item in surface:
        if item.get("role") == "user" and _item_text(item):
            return _item_text(item)
    return ""


def _last_user(surface: list[dict[str, Any]]) -> str:
    for item in reversed(surface):
        if item.get("role") == "user" and _item_text(item):
            return _item_text(item)
    return ""


def _tool_evidence(surface: list[dict[str, Any]]) -> list[str]:
    lines = []
    for item in surface:
        source = str(item.get("source") or "")
        if source == "tool" or item.get("role") == "tool":
            lines.append(f"- seq={item.get('seq')} source={source} {_item_text(item)[:160]}")
    return lines


def fallback_checkpoint(surface: list[dict[str, Any]]) -> str:
    """确定性 fallback：只列会话原文，不编造；明确标为 fallback。"""
    first = _first_user(surface)
    last = _last_user(surface)
    users = [f"- {_item_text(item)[:300]}" for item in surface if item.get("role") == "user"]
    assistants = [
        f"- seq={item.get('seq')} {_item_text(item)[:300]}"
        for item in surface if item.get("role") == "assistant"
    ]
    evidence = _tool_evidence(surface)
    sections = {
        "会话目标": [f"- {first[:500]}" if first else "- （无）"],
        "项目与参与方": ["- （无结构化信息；见已确认事实）"],
        "已确认事实（字段：值；来源）": users[-8:] or ["- （无）"],
        "已生成记录/草稿/审批": assistants[-8:] or ["- （无）"],
        "待补字段与未完成事项": [f"- {last[:500]}"] if last else ["- （无）"],
        "工具证据索引（seq/spill/source）": evidence or ["- （无）"],
        "用户约束与纠正": users[-5:] or ["- （无）"],
        "下一步": [f"- {last[:500]}"] if last else ["- （无）"],
    }
    lines = ["<!-- checkpoint_source=fallback -->"]
    for section in CHECKPOINT_SECTIONS:
        lines.append(f"## {section}")
        lines.extend(sections[section])
    return "\n".join(lines)


async def summarize_checkpoint(
    surface: list[dict[str, Any]],
    *,
    provider: str | None = None,
    model: str | None = None,
    max_tokens: int = 8192,
    prior_summary: str = "",
    call: Callable[[list[dict[str, Any]], int], Awaitable[tuple[str, dict[str, Any] | None]]] | None = None,
) -> CheckpointResult:
    """模型摘要；缺段/空/异常时 fallback。call 用于测试注入。"""
    fallback = fallback_checkpoint(surface)
    try:
        if call is None:
            from app.services import model_gateway

            async def default_call(messages: list[dict[str, Any]], limit: int):
                message, _config = await model_gateway.chat_completion_message(
                    messages, temperature=0.2, provider=provider, model=model,
                    max_tokens=limit,
                )
                usage = message.pop("_usage", None) if isinstance(message, dict) else None
                return str(message.get("content") or ""), usage

            call = default_call
        text, usage = await call(build_messages(surface, prior_summary=prior_summary), max_tokens)
        ok, reason = validate_checkpoint(text)
        if not ok:
            return CheckpointResult(text=fallback, source="fallback", error=reason)
        return CheckpointResult(text=text.strip(), source="model", usage=usage)
    except Exception as exc:  # noqa: BLE001 —— 摘要失败不能破坏会话
        return CheckpointResult(text=fallback, source="fallback", error=str(exc)[:200])
