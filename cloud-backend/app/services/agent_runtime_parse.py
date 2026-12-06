"""Runtime 消息解析/轻量意图判定（从 agent_runtime_v2 拆出）。"""
from __future__ import annotations

import html
import json
import re
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.services import agent_attachment_service


_SIMPLE_CHAT_RE = re.compile(
    r"^(你好|您好|你好呀|您好呀|hi|hello|嗨|在吗|谢谢|感谢|收到|好的|好|ok|okay|嗯|再见|拜拜|辛苦了)[!！。.~～,， ]*$",
    re.IGNORECASE,
)
_SIMPLE_SYSTEM_PROMPT = "你是监理工作台助手。这是简单闲聊，直接回答，不要使用工具。"

_SIMPLE_REPLIES = {
    "你好": "你好！我是监理工作台助手，可以帮你整理记录、查资料或看现场照片。",
    "您好": "您好！我是监理工作台助手，可以帮你整理记录、查资料或看现场照片。",
    "你好呀": "你好！我是监理工作台助手，可以帮你整理记录、查资料或看现场照片。",
    "您好呀": "您好！我是监理工作台助手，可以帮你整理记录、查资料或看现场照片。",
    "hi": "你好！我是监理工作台助手，可以帮你整理记录、查资料或看现场照片。",
    "hello": "你好！我是监理工作台助手，可以帮你整理记录、查资料或看现场照片。",
    "嗨": "你好！我是监理工作台助手，可以帮你整理记录、查资料或看现场照片。",
    "在吗": "在的。需要整理记录、查资料或看现场照片，直接说。",
    "谢谢": "不客气，有需要随时说。",
    "感谢": "不客气，有需要随时说。",
    "辛苦了": "不客气，有需要随时说。",
    "收到": "收到。",
    "好的": "好的。",
    "好": "好的。",
    "ok": "好的。",
    "okay": "好的。",
    "嗯": "好的。",
    "再见": "再见，随时找我。",
    "拜拜": "再见，随时找我。",
}


def _simple_reply(message: str) -> str | None:
    text = re.sub(r"[!！。.~～,， ]+$", "", str(message or "").strip()).lower()
    return _SIMPLE_REPLIES.get(text)


def _is_simple_chat(
    message: str,
    *,
    attachment_ids: list[int],
    mentions: list[dict[str, Any]] | None,
    material: str | None,
    prefill: dict[str, Any] | None,
    form_values: dict[str, Any] | None,
    has_history: bool,
) -> bool:
    """只有明确问候/应答才走无工具快速路径；短任务不会被误判。"""
    if attachment_ids or mentions or material or prefill or form_values or has_history:
        return False
    return bool(_SIMPLE_CHAT_RE.match(str(message or "").strip()))


_QUERY_KEYWORDS = ("查", "查询", "搜索", "查找", "看一下", "列出", "有哪些", "看看", "找一下")
_WRITE_KEYWORDS = (
    "整理", "生成", "导入", "保存", "创建", "修改", "补录", "删除",
    "填写", "提交", "审批", "签证",
)


def _is_query_only(message: str) -> bool:
    """只读查询意图：不发送 proposal/写入类工具，降低真实查询 prompt。"""
    text = str(message or "").strip()
    if not text:
        return False
    if any(keyword in text for keyword in _WRITE_KEYWORDS):
        return False
    return any(keyword in text for keyword in _QUERY_KEYWORDS)


async def _attachment_block(
    db: AsyncSession, *, user_id: int, project_id: int | None,
    conversation_id: str, attachment_ids: list[int],
) -> str:
    lines = []
    for attachment_id in attachment_ids[:9]:
        row = await agent_attachment_service.get_attachment(
            db, attachment_id, user_id=user_id, project_id=project_id,
            conversation_id=conversation_id,
        )
        if row is not None:
            lines.append(agent_attachment_service.handle_text(row))
    return "\n\n".join(lines)


def _parse_args(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    try:
        parsed = json.loads(str(raw or "{}"))
        return parsed if isinstance(parsed, dict) else {}
    except (TypeError, ValueError):
        return {}


def _parse_text_tool_calls(content: str) -> tuple[list[dict[str, Any]], str]:
    """兜底解析 Anthropic XML 工具调用，仅用于供应商未返回原生 tool_calls。"""
    text = html.unescape(str(content or ""))
    # DeepSeek 本地网关会把特殊工具标记当普通文本吐出：
    #   <｜DSML｜ tool_calls> ... </tool_calls>
    # 全角竖线 U+FF5C + DSML 是模型特殊 token，不是业务文本。
    text = text.replace("\uff5c", "|")
    text = re.sub(r"<\|DSML\|\s*", "<", text)
    match = re.search(
        r"<\s*(?:antml:)?tool[_\s]?calls>(.*?)</\s*(?:antml:)?tool[_\s]?calls>", text, re.S,
    )
    if not match:
        return [], text.strip()
    calls: list[dict[str, Any]] = []
    for invoke in re.finditer(
        r'<invoke\s+name="([^"]+)"\s*>(.*?)</invoke>', match.group(1), re.S,
    ):
        name = invoke.group(1).strip()
        body = invoke.group(2)
        args: dict[str, Any] = {}
        for parameter in re.finditer(
            r'<parameter\s+name="([^"]+)"[^>]*>(.*?)</parameter>', body, re.S,
        ):
            key = parameter.group(1).strip()
            raw = html.unescape(parameter.group(2)).strip()
            try:
                args[key] = json.loads(raw)
            except (TypeError, ValueError):
                args[key] = raw
        if name:
            calls.append({
                "id": f"textcall_{len(calls)}",
                "type": "function",
                "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)},
            })
    cleaned = (text[:match.start()] + text[match.end():]).strip()
    return calls, cleaned
