"""Agent Runtime v2：状态驱动的 ReAct 循环（Codex/DSH 对照实现）。

- turn → step → model request；step 由状态推进，不用固定步数做语义终止；
- step 0 只暴露“发现/读取”工具；读到材料后才暴露 proposal；
- 读工具可并行（独立 session），写提案独占；
- 每个 step / tool 调用 / 结果都写 agent_session_events，可回放。
"""
from __future__ import annotations

import asyncio
import hashlib
import html
import json
import logging
import re
import time
import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db import async_session
from app.models.user import Project, User
from app.services import agent_attachment_service, agent_run_state, agent_session_events, agent_tools, model_gateway, model_limiter
from app.services.agent_runtime_context import maybe_compact_context
from app.services.agent_runtime_finish import (
    _filter_citations,
    _finish,
    _from_tool_result,
    _step_end,
)
from app.services.agent_runtime_execute import (
    _call_signature,
    _execute_calls,
    _execute_tool,
    _is_concurrency_safe,
    _json_fallback,
    _run_read_tool,
    _validate_output,
)
from app.services.agent_runtime_stream import _safe_emit, _stream_message
from app.services.agent_runtime_proposals import (
    _proposal_hazard,
    _proposal_work_records,
    _view_image,
)
from app.services.agent_runtime_result import _error, _ok
from app.services.agent_runtime_parse import (
    _SIMPLE_CHAT_RE,
    _SIMPLE_REPLIES,
    _SIMPLE_SYSTEM_PROMPT,
    _attachment_block,
    _is_query_only,
    _is_simple_chat,
    _parse_args,
    _parse_text_tool_calls,
    _simple_reply,
)
from app.services.agent_runtime_prompt import (
    PROPOSAL_TOOLS,
    READ_CONCURRENCY,
    V2_TOOLS,
    _ATTACHMENT_TOOL_NAMES,
    _EXTRA_SCHEMAS,
    _SYSTEM_TEMPLATE,
    _available_schemas,
    _fallback_schema,
    _static_system_prompt,
    _system_prompt,
    _tool_schema,
    build_prompt_messages,
    prefix_hash,
    runtime_snapshot,
    stable_available_schemas,
)
from app.services.knowledge_compiler.evidence import EvidenceLedger, claim_gate, verify_citation, verify_claims

logger = logging.getLogger(__name__)

# 安全上限，不是语义终止条件；语义终止由“无 tool call / concluded / ask / proposal”决定。
MAX_TOOL_CALLS = settings.agent_runtime_max_tool_calls
MAX_WALL_SECONDS = settings.agent_runtime_max_wall_seconds
MODEL_QUEUE_TIMEOUT_S = float(settings.agent_model_queue_timeout_s)

# 只读/提案工具集合由 ToolSpec 元数据派生，避免在 runtime 里重复维护工具名清单。











































def acceptance_points_are_multiline(reply: str) -> bool:
    """回执里的①②③验收要点是否各自独占一行。

    🔴 2026-12-09：模型常把①②③用「；」串进同一段，虽含①但用户看到一整坨。
    只有至少 2 条编号各自起新行才算分行呈现；否则由服务端确定性回执接管。
    """
    text = str(reply or "")
    numbered = re.findall(r"[①②③④⑤⑥⑦⑧⑨⑩]", text)
    if not numbered:
        return False
    standalone = sum(1 for ln in text.splitlines()
                     if re.match(r"^\s*[①②③④⑤⑥⑦⑧⑨⑩]", ln))
    return standalone >= min(2, len(numbered))


async def run(
    db: AsyncSession,
    *,
    user: User,
    project: Project | None,
    project_id: int | None,
    conversation_id: str,
    message: str,
    attachment_ids: list[int],
    mentions: list[dict[str, Any]] | None = None,
    material: str | None = None,
    prefill: dict[str, Any] | None = None,
    form_values: dict[str, Any] | None = None,
    provider: str | None = None,
    model: str | None = None,
    stream: bool = False,
    emit: Any | None = None,
    request_id: str | None = None,
    runtime_meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    message = str(message or "").strip()
    if not message:
        return {"kind": "chat", "reply": "请先说一句要做什么。", "cards": [], "actions": []}
    phase_pre_ms = 0.0
    phase_model_ms = 0.0
    phase_pre_recorded = False
    progress_sequence = 0

    async def progress(stage: str, status: str, title: str,
                       detail: dict[str, Any] | None = None) -> None:
        nonlocal progress_sequence
        if runtime_meta is not None:
            progress_sequence += 1
            event = {
                "event_id": f"runtime-{progress_sequence}",
                "sequence": progress_sequence,
                "status": status,
                "title": title[:180],
                "detail": json.loads(json.dumps(detail or {}, ensure_ascii=False, default=str)),
                "created_at": datetime.now().isoformat(timespec="seconds"),
            }
            events = runtime_meta.setdefault("progress_events", [])
            events.append(event)
            if len(events) > 40:
                del events[:-40]
        if not request_id:
            return
        try:
            from app.services import agent_runtime as progress_runtime

            await progress_runtime.append_progress_event(
                request_id=request_id, user_id=int(user.id), project_id=project_id,
                conversation_id=conversation_id, stage=stage, status=status,
                title=title, detail=detail or {},
            )
        except Exception:
            logger.warning("runtime progress 写入失败，本轮继续", exc_info=True)

    mcp_schemas: list[dict[str, Any]] = []
    try:
        from app.services import agent_mcp

        mcp_schemas = await agent_mcp.registry.list_openai_schemas()
    except Exception:
        logger.warning("MCP 工具发现失败，本轮跳过外部 MCP", exc_info=True)

    # 当前事件之前的历史：derive_messages，不再拼字符串。
    prior_events = await agent_session_events.load_events(
        db, user_id=int(user.id), project_id=project_id, conversation_id=conversation_id,
    )
    context_budget = None
    context_budget_module = None
    compacted = False
    compaction_count = 0
    compact_before = 0
    compact_after = 0
    from app.services import model_profiles

    # 请求未显式带 model 时，profile 必须按“实际默认模型”解析；
    # 否则会落到 default 131072/4，而真实模型可能是 1M 上下文的默认配置。
    profile_provider = provider
    profile_model = model
    if not profile_model:
        from app.services.model_config_service import get_runtime_model_config

        runtime_config = await get_runtime_model_config("llm")
        profile_model = runtime_config.model_id
        if not profile_provider:
            profile_provider = runtime_config.provider
    model_profile = model_profiles.profile_for(profile_provider, profile_model)
    limiter = model_limiter.get_limiter()
    try:
        from app.services import agent_context_budget as _context_budget_module

        context_budget_module = _context_budget_module
        context_budget = _context_budget_module.default_budget(profile_provider, profile_model)
    except Exception:
        logger.warning("上下文预算配置不可用，本轮跳过预算门控", exc_info=True)
    rich_history = bool(getattr(settings, "agent_rich_history_enabled", False))
    history_preview = (
        agent_session_events.derive_messages_rich(prior_events)
        if rich_history else agent_session_events.derive_messages(prior_events, limit=60)
    )
    projected_tokens = 0
    if context_budget is not None and context_budget.threshold_tokens is not None:
        projected_tokens = context_budget_module.estimate_messages_tokens(
            [{"role": "system", "content": _system_prompt()}]
            + history_preview + [{"role": "user", "content": message}],
            context_budget.chars_per_token,
        )
    prior_events, compacted, compaction_count = await maybe_compact_context(
        db, user=user, project_id=project_id, conversation_id=conversation_id,
        prior_events=prior_events, context_budget=context_budget,
        projected_tokens=projected_tokens, provider=provider, model=model,
        limiter=limiter, model_profile=model_profile, progress=progress,
        compacted=compacted, compaction_count=compaction_count,
    )
    history = (
        agent_session_events.derive_messages_rich(prior_events)
        if rich_history else agent_session_events.derive_messages(prior_events, limit=60)
    )
    turn = await agent_session_events.current_turn(
        db, user_id=int(user.id), project_id=project_id, conversation_id=conversation_id,
    )
    await agent_session_events.append_event(
        db, user_id=int(user.id), project_id=project_id,
        conversation_id=conversation_id, type_="turn/start",
        data={"turn": turn}, turn=turn, source_kind="system",
    )
    await agent_session_events.append_event(
        db, user_id=int(user.id), project_id=project_id,
        conversation_id=conversation_id, type_="user/message",
        data={"text": message, "source": "user"},
        turn=turn, source_kind="user", surface_op="append",
    )

    if not attachment_ids and conversation_id:
        from app.models.agent_attachment import AgentAttachment

        rows = (await db.execute(
            select(AgentAttachment).where(
                AgentAttachment.user_id == int(user.id),
                AgentAttachment.conversation_id == conversation_id,
                AgentAttachment.project_id == project_id,
            ).order_by(AgentAttachment.id.desc()).limit(9)
        )).scalars().all()
        attachment_ids = list(reversed([int(row.id) for row in rows]))

    attachment_block = await _attachment_block(
        db, user_id=int(user.id), project_id=project_id,
        conversation_id=conversation_id, attachment_ids=attachment_ids,
    )
    user_content = message + (("\n\n" + attachment_block) if attachment_block else "")
    ctx = agent_tools.ToolContext(
        db=db, user=user, project_id=project_id, project=project,
        message=message, conversation_id=conversation_id,
        attachment_ids=list(attachment_ids or []), read_attachment_ids=set(),
    )
    prompt_v2 = bool(getattr(settings, "agent_prompt_envelope_v2_enabled", False))
    simple_chat = _is_simple_chat(
        message,
        attachment_ids=list(attachment_ids or []),
        mentions=mentions,
        material=material,
        prefill=prefill,
        form_values=form_values,
        has_history=bool(history),
    )
    if prompt_v2:
        # 同一会话内不切换 simple/full prompt，避免前缀第一次请求后就变。
        simple_chat = False
    research_block = ""
    if mentions:
        try:
            from app.services import agent_research

            research_block = await agent_research.research(
                db, user, project_id, message, mentions=mentions,
            ) or ""
        except Exception:
            logger.warning("runtime 资料库 mentions 检索失败", exc_info=True)
    structured_lines: list[str] = []
    if material:
        structured_lines.append("【用户素材识别结果（只作事实来源，不得编造）】\n" + str(material)[:6000])
    if prefill:
        structured_lines.append("【结构化预填（用户已提供/水印识别，优先采用）】\n"
                                + json.dumps(prefill, ensure_ascii=False)[:3000])
    if form_values:
        structured_lines.append("【用户已填表单字段（按字段名对应，优先采用）】\n"
                                + json.dumps(form_values, ensure_ascii=False)[:3000])
    try:
        from app.services import agent_skills

        skill_catalog = agent_skills.catalog_for_prompt()
    except Exception:
        skill_catalog = ""
        logger.warning("skills 目录加载失败", exc_info=True)
    if prompt_v2:
        system_parts = [_static_system_prompt()]
        if skill_catalog:
            system_parts.append(skill_catalog)
        messages = build_prompt_messages(
            system_parts=system_parts, history=history, user_content=user_content,
        )
        snapshot_text = runtime_snapshot(
            research=research_block, structured_lines=structured_lines,
        )
        snapshot_hash = hashlib.sha256(snapshot_text.encode("utf-8")).hexdigest()
        previous_hash = next((
            str((event.data_json or {}).get("snapshot_hash") or "")
            for event in reversed(prior_events)
            if event.type == "context/inject"
        ), "")
        if snapshot_hash != previous_hash:
            messages.append({"role": "user", "content": snapshot_text})
            await agent_session_events.append_event(
                db, user_id=int(user.id), project_id=project_id,
                conversation_id=conversation_id, type_="context/inject",
                data={
                    "text": snapshot_text,
                    "snapshot_hash": snapshot_hash,
                    "source": "runtime",
                },
                turn=turn, source_kind="system",
            )
    else:
        system_parts = [_SIMPLE_SYSTEM_PROMPT] if simple_chat else [_system_prompt()]
        if skill_catalog:
            system_parts.append(skill_catalog)
        if research_block:
            system_parts.append(research_block)
        if structured_lines:
            system_parts.append("\n\n".join(structured_lines))
        messages = [{"role": "system", "content": "\n\n".join(system_parts)}]
        messages.extend(history)
        messages.append({"role": "user", "content": user_content})
    started = time.monotonic()
    if simple_chat:
        fast_reply = _simple_reply(message)
        if fast_reply:
            if runtime_meta is not None:
                runtime_meta["usage"] = {
                    "prompt_tokens_total": 0,
                    "completion_tokens_total": 0,
                    "total_tokens_total": 0,
                    "cached_tokens_total": 0,
                    "cache_ratio": 0.0,
                    "cache_reported": False,
                    "per_step": [],
                    "model": "",
                    "source": "fast_path",
                }
                runtime_meta["run_meta"] = {
                    "steps": 0,
                    "tool_calls": 0,
                    "elapsed_ms": 0,
                    "phase_ms": {"pre_model": 0, "model": 0, "post_model": 0},
                    "context_tokens": 0,
                    "context_window": context_budget.context_window if context_budget is not None else None,
                    "context_ratio": 0.0,
                    "compacted": False,
                    "compaction_count": 0,
                    "fast_path": "greeting",
                }
            return await _finish(
                db, user=user, project_id=project_id, conversation_id=conversation_id,
                turn=turn, reply=fast_reply, cards=[], actions=[], model="",
            )
    tool_calls_total = 0
    citations_acc: list[dict[str, Any]] = []
    ledger = EvidenceLedger()
    # 🔴 2026-12-09：验收要点确定性回执兜底。模型常只照抄工具结果最后一行
    # （字段清单），把①②③要点和验收类型候选丢了；这里由服务端记住本轮
    # 命中的要点，收尾时若用户回执未出现要点则自动前置，不依赖模型配合。
    acceptance_receipt: str = ""
    signatures: set[str] = set()
    step = 0
    aggressive_pruned = False
    overflow_retried = False
    usage_prompt_total = 0
    usage_completion_total = 0
    usage_cached_total = 0
    usage_cache_reported = False
    usage_per_step: list[dict[str, Any]] = []
    last_prompt_tokens = 0
    usage_model = model or ""

    def publish_meta() -> None:
        if runtime_meta is None:
            return
        prompt_total = usage_prompt_total
        completion_total = usage_completion_total
        usage = None
        if prompt_total or completion_total:
            usage = {
                "prompt_tokens_total": prompt_total,
                "completion_tokens_total": completion_total,
                "total_tokens_total": prompt_total + completion_total,
                "cached_tokens_total": usage_cached_total,
                "cache_ratio": (usage_cached_total / prompt_total) if prompt_total else None,
                "cache_reported": usage_cache_reported,
                "per_step": list(usage_per_step),
                "model": usage_model,
                "source": "provider",
            }
        window = context_budget.context_window if context_budget is not None else None
        ratio = (last_prompt_tokens / window) if window and last_prompt_tokens else None
        total_ms = max(0, int((time.monotonic() - started) * 1000))
        pre_ms = int(phase_pre_ms)
        model_ms = int(phase_model_ms)
        runtime_meta["usage"] = usage
        runtime_meta["run_meta"] = {
            "steps": step,
            "tool_calls": tool_calls_total,
            "elapsed_ms": total_ms,
            "phase_ms": {
                "pre_model": pre_ms,
                "model": model_ms,
                "post_model": max(0, total_ms - pre_ms - model_ms),
            },
            "context_tokens": last_prompt_tokens,
            "context_window": window,
            "context_ratio": round(ratio, 4) if ratio is not None else None,
            "compacted": compacted,
            "compaction_count": compaction_count,
        }

    # DSH next-step 收件箱：工具结果可带 contexts，下一步模型前注入。
    inbox: list[str] = []

    # 2026-12-09：验收意图的服务端确定性预取（见 step==1 处的调用）。
    # 验收工序识别原本靠模型在 37 个工具里「记得」调 resolve_acceptance_scope，
    # 实测不稳定——不调时模型只能凭字面反问「部位+工序+验收类型」，
    # 验收要点整条链路不生效（线上 2026-12-09 11:58 即此症状）。
    # 检索是服务端职责：服务端自行查一次并把证据放进 inbox，模型直接看到。

    try:
        while True:
            step += 1
            publish_meta()
            if request_id and settings.agent_run_recovery_enabled:
                try:
                    if await agent_run_state.is_cancel_requested(
                        db, user_id=int(user.id), request_id=request_id,
                    ):
                        raise agent_run_state.RunCancelled("user cancelled")
                except agent_run_state.RunCancelled:
                    raise
                except Exception:
                    logger.warning("runtime cancel check failed", exc_info=True)
            await progress(f"step_{step}", "running",
                           f"第 {step} 步：模型正在判断下一步",
                           {"tool_calls": tool_calls_total})
            elapsed = time.monotonic() - started
            if tool_calls_total >= MAX_TOOL_CALLS or elapsed > MAX_WALL_SECONDS:
                await agent_session_events.append_event(
                    db, user_id=int(user.id), project_id=project_id,
                    conversation_id=conversation_id, type_="error",
                    data={"reason": "safety_limit", "tool_calls": tool_calls_total,
                          "elapsed": round(elapsed, 1)},
                    turn=turn, source_kind="system",
                )
                return await _finish(
                    db, user=user, project_id=project_id, conversation_id=conversation_id,
                    turn=turn, reply="这次工具调用太多或耗时过长，先停在这里。可以把任务拆小一点再继续。",
                    cards=[], actions=[], model=model or "",
                )
            if inbox:
                messages.append({
                    "role": "system",
                    "content": "【上一步工具带回的上下文】\n" + "\n\n".join(inbox),
                })
                await agent_session_events.append_event(
                    db, user_id=int(user.id), project_id=project_id,
                    conversation_id=conversation_id, type_="inbox/splice",
                    data={"turn": turn, "step": step, "count": len(inbox)},
                    turn=turn, source_kind="system",
                )
                inbox.clear()
            query_only = (
                False if prompt_v2 else (
                    not simple_chat
                    and not attachment_ids
                    and _is_query_only(message)
                )
            )
            # 2026-12-09：验收意图的服务端确定性预取（第 1 步只做一次）。
            # 检索是服务端职责，不该依赖模型在 37 个工具里「记得」调
            # resolve_acceptance_scope——实测不调时模型只能凭字面反问
            # 「部位+工序+验收类型」，验收要点整条链路不生效。
            # 预取结果放进 inbox，下一步模型直接看到候选与要点原文。
            if step == 1 and not simple_chat and not query_only:
                try:
                    from app.services import agent_acceptance_prefetch

                    if agent_acceptance_prefetch.looks_like_acceptance_intent(
                        message, material=material, has_history=bool(history),
                    ):
                        _pf = await agent_acceptance_prefetch.prefetch_acceptance_evidence(
                            message=message, material=material, project=project,
                        )
                        if _pf:
                            inbox.append(_pf)
                            await agent_session_events.append_event(
                                db, user_id=int(user.id), project_id=project_id,
                                conversation_id=conversation_id, type_="context/inject",
                                data={"turn": turn, "step": step, "kind": "acceptance_prefetch"},
                                turn=turn, source_kind="system",
                            )
                except Exception:  # noqa: BLE001 预取失败绝不阻断对话
                    logger.warning("验收证据预取失败，本轮继续", exc_info=True)
            allowed_names = None
            if query_only:
                allowed_names = set(READ_CONCURRENCY) | {
                    "ask_user", "final", "skill_load", "skill_read", "navigate",
                }
            if prompt_v2:
                schemas = stable_available_schemas(user)
            else:
                schemas = [] if simple_chat else _available_schemas(
                    user, step=step, has_attachments=bool(attachment_ids),
                    allowed_names=allowed_names,
                )
            if mcp_schemas and not simple_chat and not query_only:
                existing = {item["function"]["name"] for item in schemas}
                schemas.extend(item for item in mcp_schemas if item["function"]["name"] not in existing)
            await agent_session_events.append_event(
                db, user_id=int(user.id), project_id=project_id,
                conversation_id=conversation_id, type_="request/header",
                data={"turn": turn, "step": step, "model": model or "",
                      "prefix_hash": prefix_hash(messages, schemas) if prompt_v2 else "",
                      "tools": [item["function"]["name"] for item in schemas]},
                turn=turn, source_kind="system",
            )
            await agent_session_events.append_event(
                db, user_id=int(user.id), project_id=project_id,
                conversation_id=conversation_id, type_="step/start",
                data={"turn": turn, "step": step}, turn=turn, source_kind="system",
            )
            model_block_started = time.monotonic()
            if not phase_pre_recorded:
                phase_pre_ms = (model_block_started - started) * 1000
                phase_pre_recorded = True
            try:
                async with limiter.slot(
                    provider or "", model or "", model_profile.max_concurrency,
                    timeout_s=min(float(model_profile.timeout_s), MODEL_QUEUE_TIMEOUT_S),
                ):
                    if stream and emit is not None:
                        last_message = await _stream_message(
                            messages, schemas, emit, provider, model,
                            model_profile.max_output_tokens,
                            thinking=model_profile.thinking_enabled,
                        )
                        _config = None
                    else:
                        last_message, _config = await model_gateway.chat_completion_message(
                            messages, temperature=0.2, provider=provider, model=model,
                            tools=schemas, tool_choice="auto",
                            max_tokens=model_profile.max_output_tokens,
                            thinking=model_profile.thinking_enabled,
                        )
                    phase_model_ms += (time.monotonic() - model_block_started) * 1000
            except TimeoutError:
                await _step_end(db, user, project_id, conversation_id, turn, step)
                return await _finish(
                    db, user=user, project_id=project_id, conversation_id=conversation_id,
                    turn=turn, reply="模型当前排队繁忙，请稍后重试或切换模型。",
                    cards=[], actions=[], model=model or "",
                )
            except model_gateway.ModelGatewayError as exc:
                if model_gateway.is_context_window_error(str(exc)):
                    if overflow_retried:
                        await _step_end(db, user, project_id, conversation_id, turn, step)
                        return await _finish(
                            db, user=user, project_id=project_id, conversation_id=conversation_id,
                            turn=turn, reply="上下文窗口仍然超限；已尝试压缩一次，请新开会话或缩小材料后重试。",
                            cards=[], actions=[], model=model or "",
                        )
                    overflow_retried = True
                    if context_budget is not None and context_budget_module is not None:
                        from app.services import tool_output

                        messages, retry_stats = context_budget_module.prune_tool_results(
                            messages,
                            max_tool_result_tokens=200,
                            chars_per_token=context_budget.chars_per_token,
                            spill=tool_output.spill_text,
                            force=True,
                        )
                        await progress(
                            "context_overflow", "completed",
                            "模型上下文超限，已强制压缩工具结果并重试一次",
                            {"pruned": retry_stats.pruned, "chars_after": retry_stats.chars_after},
                        )
                    await _step_end(db, user, project_id, conversation_id, turn, step)
                    continue
                raw = await _json_fallback(messages, provider=provider, model=model)
                payload = _parse_args(raw)
                if "final" in payload:
                    await _step_end(db, user, project_id, conversation_id, turn, step)
                    return await _finish(
                        db, user=user, project_id=project_id, conversation_id=conversation_id,
                        turn=turn, reply=str(payload.get("final") or ""), cards=[], actions=[],
                    )
                tool_name = str(payload.get("tool") or "")
                if not tool_name:
                    await _step_end(db, user, project_id, conversation_id, turn, step)
                    return await _finish(
                        db, user=user, project_id=project_id, conversation_id=conversation_id,
                        turn=turn, reply=raw, cards=[], actions=[],
                    )
                call = {"id": "fallback", "function": {"name": tool_name,
                        "arguments": json.dumps(payload.get("args") or {}, ensure_ascii=False)}}
                calls = [call]
                last_message = {"content": "", "tool_calls": calls}
            usage = last_message.pop("_usage", None) if isinstance(last_message, dict) else None
            if isinstance(usage, dict):
                prompt_tokens = int(usage.get("prompt_tokens") or 0)
                completion_tokens = int(usage.get("completion_tokens") or 0)
                cached_tokens = int(usage.get("cached_tokens") or 0)
                usage_prompt_total += prompt_tokens
                usage_completion_total += completion_tokens
                usage_cached_total += cached_tokens
                usage_cache_reported = usage_cache_reported or bool(usage.get("cache_reported"))
                last_prompt_tokens = prompt_tokens
                usage_per_step.append({
                    "step": step,
                    "prompt_tokens": prompt_tokens,
                    "completion_tokens": completion_tokens,
                    "cached_tokens": cached_tokens,
                })
                publish_meta()
            tool_calls = last_message.get("tool_calls") or []
            if tool_calls:
                names = [str(((call.get("function") or {}).get("name") or "")) for call in tool_calls]
                await progress(f"step_{step}", "completed",
                               f"第 {step} 步：模型选择 {len(names)} 个工具",
                               {"tools": names})
            if not tool_calls:
                parsed_calls, cleaned = _parse_text_tool_calls(
                    str(last_message.get("content") or "")
                )
                if parsed_calls:
                    tool_calls = parsed_calls
                    last_message["tool_calls"] = parsed_calls
                    last_message["content"] = cleaned
            if not tool_calls:
                reply = str(last_message.get("content") or "").strip()
                await _step_end(db, user, project_id, conversation_id, turn, step)
                return await _finish(
                    db, user=user, project_id=project_id, conversation_id=conversation_id,
                    turn=turn, reply=reply or "这次没有得出可执行的结果。",
                    cards=[], actions=[], model=model or "", citations=citations_acc,
                    evidence=ledger.items, citation_status=verify_citation(reply, ledger),
                    claim_status=verify_claims(reply, ledger, user_text=str(message or "")),
                )

            messages.append({
                "role": "assistant",
                "content": last_message.get("content") or "",
                "tool_calls": tool_calls,
                **({"reasoning_content": last_message["reasoning_content"]}
                   if last_message.get("reasoning_content") else {}),
            })
            for call in tool_calls:
                function = call.get("function") or {}
                signature = _call_signature(function)
                tool_name = str(function.get("name") or "")
                if signature in signatures and tool_name not in {
                    "record_field_template", "record_type_catalog",
                }:
                    await _step_end(db, user, project_id, conversation_id, turn, step)
                    return await _finish(
                        db, user=user, project_id=project_id, conversation_id=conversation_id,
                        turn=turn, reply=f"这一步重复调用了同一个工具（{tool_name}）和参数，我先停下来。请确认要读哪份材料、做什么。",
                        cards=[], actions=[], model=model or "",
                    )
                signatures.add(signature)
                tool_calls_total += 1
            await progress(f"tools_{step}", "running",
                           "正在执行工具：" + "、".join(
                               str(((call.get("function") or {}).get("name") or "")) for call in tool_calls),
                           {"tools": [str(((call.get("function") or {}).get("name") or "")) for call in tool_calls]})
            results = await _execute_calls(ctx, tool_calls)
            await progress(f"tools_{step}",
                           "completed" if all(isinstance(item, dict) and item.get("ok") for item in results) else "failed",
                           f"第 {step} 步：工具结果已返回",
                           {"count": len(results), "ok": sum(1 for item in results if isinstance(item, dict) and item.get("ok"))})
            publish_meta()
            terminals: list[dict[str, Any]] = []
            for call, result in zip(tool_calls, results):
                function = call.get("function") or {}
                tool_name = str(function.get("name") or "")
                tool_call_id = str(call.get("id") or "").strip()[:80]
                await agent_session_events.append_event(
                    db, user_id=int(user.id), project_id=project_id,
                    conversation_id=conversation_id, type_="assistant/tool_call",
                    data={"tool": tool_name, "tool_call_id": tool_call_id,
                          "args": _parse_args(function.get("arguments"))},
                    turn=turn, source_kind="agent",
                )
                await agent_session_events.append_event(
                    db, user_id=int(user.id), project_id=project_id,
                    conversation_id=conversation_id, type_="tool/result",
                    data={"tool": tool_name, "tool_call_id": tool_call_id, "result": result},
                    turn=turn, source_kind="tool", surface_op="append",
                )
                if result.get("review_plan") or result.get("proposal") or result.get("ask_user") \
                        or result.get("final") or result.get("concluded"):
                    terminals.append(result)
                for context in result.get("contexts") or []:
                    text = str(context or "").strip()
                    if text:
                        inbox.append(text[:4000])
                for cite in result.get("citations") or []:
                    if isinstance(cite, dict) and cite not in citations_acc:
                        citations_acc.append(cite)
                # 验收命中时记录可直接呈现的要点回执（只认工具真源，不自行编造）
                if tool_name == "resolve_acceptance_scope" and not acceptance_receipt:
                    data = result.get("data") or {}
                    sel = data.get("selected") or {}
                    pts = sel.get("check_points") or []
                    if data.get("status") == "matched" and pts:
                        lines = ["已核出该工序的验收要点，请逐项核对："]
                        lines.extend(f"  {p}" for p in pts[:8])
                        atype = str(sel.get("acceptance_type") or "").strip()
                        if atype:
                            lines.append(f"验收类型：{atype}（举牌验收）。")
                        # 🔴 验收时间按系统当前时间自动记录，不追问、不泄露具体值。
                        lines.append("验收时间：按系统当前时间自动记录。")
                        # 2026-12-10：参与人员项目默认已带出时陈述告知，不当缺口。
                        if str(sel.get("participants") or "").strip() and \
                                "participants" not in (data.get("missing_fields") or []):
                            lines.append("验收单位及人员：按项目默认配置自动填入。")
                        # 中文缺口一并拼入，确保整体接管时不丢模型的追问信息
                        # （project_scope 工程范围已从缺口词表删除：无表单字段、
                        # 与验收部位语义重叠，问了等于部位问两遍）
                        _gap_labels = {
                            "acceptance_target": "验收部位",
                            "participants": "参与人员", "result": "验收结果",
                            "evidence": "证据材料",
                        }
                        _gaps = [_gap_labels.get(str(x), str(x)) for x in
                                 (data.get("missing_fields") or []) if str(x) in _gap_labels]
                        if _gaps:
                            lines.append("还需补充：" + "、".join(_gaps) + "。")
                        acceptance_receipt = "\n".join(lines)
                ledger.add_result(tool_name, result)
                messages.append({
                    "role": "tool",
                    "tool_call_id": call.get("id") or "",
                    "content": json.dumps(result, ensure_ascii=False, default=str)[:12000],
                })
            if context_budget is not None and context_budget_module is not None:
                from app.services import tool_output

                before_tokens = context_budget_module.estimate_messages_tokens(
                    messages, context_budget.chars_per_token,
                ) if hasattr(context_budget_module, "estimate_messages_tokens") else 0
                messages, prune_stats = context_budget_module.prune_tool_results(
                    messages,
                    max_tool_result_tokens=context_budget.max_tool_result_tokens,
                    chars_per_token=context_budget.chars_per_token,
                    spill=tool_output.spill_text,
                )
                if prune_stats.pruned:
                    await progress(
                        "context_prune", "completed",
                        f"已压缩 {prune_stats.pruned} 条工具结果",
                        {
                            "pruned": prune_stats.pruned,
                            "chars_before": prune_stats.chars_before,
                            "chars_after": prune_stats.chars_after,
                            "tokens_before": before_tokens,
                            "spill_count": len(prune_stats.spill_ids or []),
                        },
                    )
                projected = context_budget_module.estimate_messages_tokens(
                    messages, context_budget.chars_per_token,
                )
                if (
                    context_budget.threshold_tokens is not None
                    and projected >= context_budget.threshold_tokens
                    and not aggressive_pruned
                ):
                    aggressive_pruned = True
                    messages, aggressive_stats = context_budget_module.prune_tool_results(
                        messages,
                        max_tool_result_tokens=max(200, context_budget.max_tool_result_tokens // 4),
                        chars_per_token=context_budget.chars_per_token,
                        spill=tool_output.spill_text,
                        force=True,
                    )
                    await progress(
                        "context_pressure", "completed",
                        "上下文压力偏高，已进一步压缩工具结果",
                        {
                            "projected_tokens": projected,
                            "threshold_tokens": context_budget.threshold_tokens,
                            "pruned": aggressive_stats.pruned,
                            "chars_after": aggressive_stats.chars_after,
                        },
                    )
            fatal_result = next(
                (result for result in results if (result.get("error") or {}).get("fatal")), None,
            )
            if fatal_result is not None:
                error = fatal_result.get("error") or {}
                await agent_session_events.append_event(
                    db, user_id=int(user.id), project_id=project_id,
                    conversation_id=conversation_id, type_="error",
                    data={"reason": "fatal_tool", "code": error.get("code")},
                    turn=turn, source_kind="system",
                )
                await _step_end(db, user, project_id, conversation_id, turn, step)
                return await _finish(
                    db, user=user, project_id=project_id, conversation_id=conversation_id,
                    turn=turn, reply=str(fatal_result.get("reply") or "工具执行失败，已停止本轮。"),
                    cards=[], actions=[], model=model or "",
                )
            await _step_end(db, user, project_id, conversation_id, turn, step)
            if terminals:
                terminal = dict(terminals[0])
                for extra in terminals[1:]:
                    for key in ("review_plan", "proposal", "ask_user", "final", "concluded"):
                        if extra.get(key) and not terminal.get(key):
                            terminal[key] = extra[key]
                    extra_proposal = extra.get("proposal")
                    if extra_proposal:
                        existing = {
                            str(item.get("id"))
                            for item in (terminal.get("proposals") or [])
                            if isinstance(item, dict)
                        }
                        if str(extra_proposal.get("id")) not in existing:
                            terminal.setdefault("proposals", []).append(extra_proposal)
                    terminal["cards"] = list(terminal.get("cards") or []) + list(extra.get("cards") or [])
                    terminal["actions"] = list(terminal.get("actions") or []) + list(extra.get("actions") or [])
                    extra_reply = str(extra.get("reply") or "").strip()
                    if extra_reply and extra_reply not in str(terminal.get("reply") or ""):
                        terminal["reply"] = f"{str(terminal.get('reply') or '').strip()}\n{extra_reply}".strip()
                # 🔴 验收要点兜底：命中验收清单后，服务端确定性呈现真源要点。
                # 2026-12-09 二次修正：原条件只查「回复里有没有①」，模型把①②③
                # 用「；」串进同一段也含①，绕过了兜底 → 用户看到一整坨不分行。
                # 现在按「①②③是否各自独占一行」判定；未分行就用服务端分行回执
                # 替换模型那段串行文本，分行了才保留模型回执。
                final_reply = str(terminal.get("reply") or "").strip()
                if acceptance_receipt and final_reply:
                    has_numbered = bool(re.search(r"[①②③④⑤⑥⑦⑧⑨⑩]", final_reply))
                    if has_numbered and not acceptance_points_are_multiline(final_reply):
                        # 模型把要点串在同一段（①②挤一行）→ 服务端分行回执整体接管
                        terminal["reply"] = acceptance_receipt
                    elif not has_numbered:
                        # 模型完全没带要点 → 前置真源要点
                        terminal["reply"] = acceptance_receipt + "\n\n" + final_reply
                if citations_acc:
                    terminal["citations"] = citations_acc
                terminal["evidence"] = ledger.items
                terminal["citation_status"] = verify_citation(terminal.get("reply") or "", ledger)
                terminal["claim_status"] = verify_claims(terminal.get("reply") or "", ledger,
                                                          user_text=str(message or ""))
                return await _from_tool_result(
                    db, user=user, project_id=project_id,
                    conversation_id=conversation_id, turn=turn,
                    result=terminal, model=model or "",
                )
            continue
    except agent_run_state.RunCancelled:
        # 用户显式取消：补 turn/end 后交给入口 finish_request(cancelled)。
        try:
            await agent_session_events.append_event(
                db, user_id=int(user.id), project_id=project_id,
                conversation_id=conversation_id, type_="turn/end",
                data={"reason": "cancelled"}, turn=turn, source_kind="system",
            )
            await db.commit()
        except Exception:  # noqa: BLE001
            logger.warning("cancel turn/end 落库失败", exc_info=True)
        raise
    except asyncio.CancelledError:
        # 取消时补一条 turn/end，保证回放能看到中断原因；已产生的 tool/result 已落库。
        try:
            await agent_session_events.append_event(
                db, user_id=int(user.id), project_id=project_id,
                conversation_id=conversation_id, type_="turn/end",
                data={"reason": "cancelled"}, turn=turn, source_kind="system",
            )
            await db.commit()
        except Exception:  # noqa: BLE001
            logger.warning("cancel turn/end 落库失败", exc_info=True)
        raise
    except Exception as exc:  # noqa: BLE001
        logger.exception("agent runtime v2 failed")
        return await _finish(
            db, user=user, project_id=project_id, conversation_id=conversation_id,
            turn=turn, reply=f"这次没处理完：{type(exc).__name__}。可以再发一次，或换个说法。",
            cards=[], actions=[], model=model or "",
        )








