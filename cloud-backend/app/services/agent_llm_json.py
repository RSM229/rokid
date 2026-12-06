"""Agent LLM JSON 调用/解析（从 agent_tools 下沉）。"""
from __future__ import annotations

import json
import logging
import re
from typing import Any

from app.services import model_gateway

logger = logging.getLogger(__name__)


def parse_json_object(raw: str) -> dict | None:
    if not raw:
        return None
    txt = raw.strip()
    if txt.startswith("```"):
        txt = re.sub(r"^```[a-zA-Z]*\s*", "", txt)
        txt = re.sub(r"\s*```$", "", txt)
    try:
        data = json.loads(txt)
        return data if isinstance(data, dict) else None
    except (TypeError, ValueError):
        pass
    start, end = txt.find("{"), txt.rfind("}")
    if start >= 0 and end > start:
        try:
            data = json.loads(txt[start:end + 1])
            return data if isinstance(data, dict) else None
        except (TypeError, ValueError):
            return None
    return None


async def llm_json(prompt: str, system: str, temperature: float = 0.2) -> dict | None:
    try:
        raw, _cfg = await model_gateway.chat_completion(
            [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
            temperature=temperature,
            response_format={"type": "json_object"},
        )
    except Exception as exc:
        logger.warning("agent LLM 调用失败: %s", type(exc).__name__)
        return None
    return parse_json_object(raw)
