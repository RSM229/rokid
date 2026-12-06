"""Runtime 流式事件 helper（从 agent_runtime_v2 拆出）。"""
from __future__ import annotations

import logging
from typing import Any

from app.services import model_gateway

logger = logging.getLogger(__name__)


async def _safe_emit(emit: Any | None, event: dict[str, Any]) -> None:
    """流式回调失败不影响主循环。"""
    if emit is None:
        return
    try:
        await emit(event)
    except Exception:  # noqa: BLE001
        logger.warning("runtime stream emit failed", exc_info=True)


async def _stream_message(
    messages: list[dict[str, Any]],
    schemas: list[dict[str, Any]],
    emit: Any | None,
    provider: str | None,
    model: str | None,
    max_tokens: int,
    thinking: bool = False,
) -> dict[str, Any]:
    """用网关流式接口跑一次模型请求，累积 reasoning/content/tool_calls。

    网关负责把 tool_call 分片拼完整（step5）；这里只做累积与回调，不解析参数。
    """
    parts: list[str] = []
    reasoning_parts: list[str] = []
    tool_calls: list[dict[str, Any]] = []
    async for event in model_gateway.stream_chat_completion(
        messages, temperature=0.2, provider=provider, model=model,
        tools=schemas, tool_choice="auto", max_tokens=max_tokens,
        thinking=thinking,
    ):
        kind = event.get("type")
        if kind == "reasoning" and event.get("text"):
            reasoning_parts.append(str(event["text"]))
            await _safe_emit(emit, {"type": "reasoning", "text": event["text"]})
        elif kind == "content" and event.get("text"):
            parts.append(event["text"])
            await _safe_emit(emit, {"type": "answer", "text": event["text"]})
        elif kind == "tool_calls":
            tool_calls = list(event.get("tool_calls") or [])
    message = {"role": "assistant", "content": "".join(parts), "tool_calls": tool_calls}
    if reasoning_parts:
        message["reasoning_content"] = "".join(reasoning_parts)
    return message
