"""Agent 工具 schema/元数据纯函数（从 agent_tools 拆出）。"""
from __future__ import annotations

from typing import Any

from app.services.agent_tool_base import ToolSpec


_READ_TOOL_NAMES = {
    "attachment_describe", "attachment_read_text", "attachment_read_table",
    "attachment_view_image", "attachment_search", "session_search", "session_get",
    "query_work_records", "query_documents", "query_regulation", "query_hazards",
    "knowledge_search", "knowledge_read", "template_get", "rule_eval", "validate_draft",
    "record_resolve", "process_path", "knowledge_query", "case_match", "text_search", "read_source",
    "table_query", "approval_get", "approval_decide", "read_spill",
    "record_type_catalog", "record_field_template",
    "ask_user", "final", "navigate",
}
_LIMIT_TOOL_NAMES = {
    "knowledge_search", "knowledge_read", "template_get", "rule_eval", "validate_draft",
    "record_resolve", "process_path", "knowledge_query", "case_match", "text_search",
    "read_source", "table_query", "approval_get", "approval_decide",
}
_TOOL_OUTPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "ok": {"type": "boolean"},
        "reply": {"type": "string"},
    },
    "required": ["ok", "reply"],
    "additionalProperties": True,
}


def catalog_for_prompt(tools) -> str:

    blocks = []
    for t in tools:
        params = "、".join(f"{k}={v}" for k, v in t.params.items()) or "（无参数）"
        block = f"- {t.name}：{t.desc}\n  参数：{params}"
        if t.examples:
            block += "\n  示例说法：" + " / ".join(t.examples)
        blocks.append(block)
    return "\n".join(blocks)


def openai_tool_schema(spec: ToolSpec) -> dict[str, Any]:
    """把 ToolSpec 转成 OpenAI 兼容 function schema；复杂工具用 input_schema。"""
    if spec.input_schema:
        params = spec.input_schema
    else:
        properties: dict[str, Any] = {}
        required: list[str] = []
        for raw_name, description in (spec.params or {}).items():
            name = str(raw_name or "").strip()
            if not name:
                continue
            if name.startswith("*"):
                name = name[1:]
                required.append(name)
            properties[name] = {"type": "string", "description": str(description or "")}
        params = {"type": "object", "properties": properties, "required": required}
    return {
        "type": "function",
        "function": {
            "name": spec.name,
            "description": spec.desc,
            "parameters": params,
        },
    }
