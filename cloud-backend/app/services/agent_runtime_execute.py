"""Runtime 工具执行/输出校验（从 agent_runtime_v2 拆出）。"""
from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

from app.db import async_session
from app.services import agent_tools
from app.services.agent_runtime_parse import _parse_args
from app.services.agent_runtime_prompt import V2_TOOLS
from app.services.agent_runtime_proposals import (
    _proposal_hazard,
    _proposal_work_records,
    _view_image,
)
from app.services.agent_runtime_result import _error, _ok
from app.services import model_gateway

logger = logging.getLogger(__name__)


def _validate_output(schema: dict[str, Any] | None, value: Any, path: str = "$") -> str | None:
    """最小 JSON Schema 校验：object required/properties、array items、基础类型。

    只为工具输出兜底；不引入完整 jsonschema 依赖。返回错误描述，None 表示通过。
    """
    if not isinstance(schema, dict):
        return None
    expected = schema.get("type")
    if expected:
        allowed: dict[str, Any] = {
            "object": dict, "array": list, "string": str, "boolean": bool,
            "number": (int, float), "integer": int,
        }
        py_type = allowed.get(str(expected))
        if py_type is not None:
            if expected == "integer" and isinstance(value, bool):
                return f"{path} 应为 integer"
            if not isinstance(value, py_type):
                return f"{path} 应为 {expected}"
    if isinstance(value, dict):
        for key in schema.get("required") or []:
            if key not in value:
                return f"{path}.{key} 缺失"
        for key, child in (schema.get("properties") or {}).items():
            if key in value:
                problem = _validate_output(child, value[key], f"{path}.{key}")
                if problem:
                    return problem
    if isinstance(value, list) and isinstance(schema.get("items"), dict):
        for index, item in enumerate(value):
            problem = _validate_output(schema["items"], item, f"{path}[{index}]")
            if problem:
                return problem
    return None


def _is_concurrency_safe(name: str) -> bool:
    spec = agent_tools.TOOL_BY_NAME.get(name)
    return bool(spec and spec.concurrency_safe)


async def _execute_tool(ctx: agent_tools.ToolContext, name: str, args: dict[str, Any]) -> dict[str, Any]:
    if name.startswith("mcp__"):
        from app.services import agent_mcp

        return await agent_mcp.registry.call(name, args)
    if name not in V2_TOOLS:
        return _error("UNKNOWN_TOOL", f"未知工具：{name}")
    try:
        if name == "proposal_create_work_records":
            result = await _proposal_work_records(ctx, args)
        elif name == "proposal_create_hazard":
            result = await _proposal_hazard(ctx, args)
        elif name == "attachment_view_image":
            result = await _view_image(ctx, args)
        elif name == "ask_user":
            result = _ok(str(args.get("question") or "请再说得具体一点。"), ask_user=True)
        elif name == "final":
            result = _ok(str(args.get("text") or "好的。"), final=True)
        else:
            result = await agent_tools.dispatch(ctx, name, args)
            if not isinstance(result, dict):
                result = _error("TOOL_BAD_RESULT", "工具返回格式错误", fatal=True)
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # noqa: BLE001
        logger.exception("tool %s failed", name)
        return _error("TOOL_EXCEPTION", f"{type(exc).__name__}: {exc}", retryable=True)
    spec = agent_tools.TOOL_BY_NAME.get(name)
    if spec is not None and spec.output_schema:
        problem = _validate_output(spec.output_schema, result)
        if problem:
            return _error("INVALID_TOOL_OUTPUT", f"工具输出不符合约定：{problem}", fatal=True)
    return result


async def _run_read_tool(ctx: agent_tools.ToolContext, name: str, args: dict[str, Any]) -> dict[str, Any]:
    """并发读工具用独立 session，避免 AsyncSession 并发不安全。"""
    async with async_session() as tool_db:
        tool_ctx = agent_tools.ToolContext(
            db=tool_db, user=ctx.user, project_id=ctx.project_id, project=ctx.project,
            message=ctx.message, conversation_id=ctx.conversation_id,
            attachment_ids=list(ctx.attachment_ids or []),
            read_attachment_ids=set(getattr(ctx, "read_attachment_ids", set())),
        )
        return await _execute_tool(tool_ctx, name, args)


async def _execute_calls(
    ctx: agent_tools.ToolContext, calls: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """读工具并行，写工具独占，保持结果顺序。"""
    results: list[dict[str, Any] | None] = [None] * len(calls)
    read_indexes = []
    for index, call in enumerate(calls):
        name = str((call.get("function") or {}).get("name") or "")
        if not _is_concurrency_safe(name):
            continue
        read_indexes.append(index)
    if len(read_indexes) > 1:
        async def run(index: int):
            function = calls[index].get("function") or {}
            try:
                return index, await _run_read_tool(
                    ctx, str(function.get("name") or ""), _parse_args(function.get("arguments")),
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 —— 单条读工具失败不能丢其它结果
                logger.exception("parallel read tool failed")
                return index, _error("TOOL_EXCEPTION", f"{type(exc).__name__}: {exc}", retryable=True)
        for index, result in await asyncio.gather(*(run(i) for i in read_indexes)):
            results[index] = result
    for index, call in enumerate(calls):
        if results[index] is not None:
            continue
        function = call.get("function") or {}
        results[index] = await _execute_tool(
            ctx, str(function.get("name") or ""), _parse_args(function.get("arguments")),
        )
    for index in read_indexes:
        function = calls[index].get("function") or {}
        result = results[index] or {}
        if not result.get("ok"):
            continue
        try:
            attachment_id = int(_parse_args(function.get("arguments")).get("id"))
        except (TypeError, ValueError):
            continue
        ctx.read_attachment_ids.add(attachment_id)
    return [result or _error("TOOL_EMPTY", "工具没有返回结果") for result in results]


def _call_signature(function: dict[str, Any]) -> str:
    return str(function.get("name") or "") + ":" + json.dumps(
        _parse_args(function.get("arguments")), ensure_ascii=False, sort_keys=True,
    )


async def _json_fallback(messages: list[dict[str, Any]], *, provider: str | None, model: str | None) -> str:
    instruction = (
        "\n\n你现在只能用 JSON 回复，不要 markdown："
        '{"tool":"工具名","args":{...}} 或 {"final":"答复"}。'
        "工具名和参数必须来自上面给出的工具目录。"
    )
    fallback = [dict(item) for item in messages]
    fallback[0] = {**fallback[0], "content": fallback[0]["content"] + instruction}
    content, _ = await model_gateway.chat_completion(
        fallback, temperature=0.2, provider=provider, model=model,
    )
    return content
