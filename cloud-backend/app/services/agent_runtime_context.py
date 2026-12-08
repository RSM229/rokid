"""Runtime 上下文压缩阶段（从 agent_runtime_v2 拆出）。"""
from __future__ import annotations

import logging
import uuid
from typing import Any

from app.config import settings
from app.services import agent_session_events

logger = logging.getLogger(__name__)
MODEL_QUEUE_TIMEOUT_S = float(settings.agent_model_queue_timeout_s)


async def maybe_compact_context(
    db: Any,
    *,
    user: Any,
    project_id: int | None,
    conversation_id: str,
    prior_events: list,
    context_budget: Any,
    projected_tokens: int,
    provider: str | None,
    model: str | None,
    limiter: Any,
    model_profile: Any,
    progress: Any,
    compacted: bool,
    compaction_count: int,
) -> tuple[list, bool, int]:
    if agent_session_events.needs_compact(prior_events) or (
        context_budget is not None
        and context_budget.threshold_tokens is not None
        and projected_tokens >= context_budget.threshold_tokens
    ):
        # 预算触发：结构化 checkpoint + 保留最新尾部；原始事件保留，摘要事务落盘。
        surface = agent_session_events.derive_surface(prior_events, limit=200)
        previous_summary = next((
            str((event.data_json or {}).get("summary") or "")
            for event in reversed(prior_events)
            if event.type == "session/compact"
        ), "")
        checkpoint_id = f"cmp_{uuid.uuid4().hex}"
        try:
            from app.services import agent_context_budget as _budget_mod
            from app.services import agent_context_checkpoint as _checkpoint_mod

            budget = _budget_mod.default_budget(provider, model)
            retained_seqs: list[int] = []
            if budget.retain_tokens is not None:
                total = 0
                for item in reversed(surface):
                    text = str(item.get("text") or "")
                    total += _budget_mod.estimate_text_tokens(text, budget.chars_per_token)
                    retained_seqs.append(int(item["seq"]))
                    if total >= budget.retain_tokens:
                        break
                retained_seqs.reverse()
            async with limiter.slot(
                provider or "", model or "", model_profile.max_concurrency,
                timeout_s=min(float(model_profile.timeout_s), MODEL_QUEUE_TIMEOUT_S),
            ):
                checkpoint = await _checkpoint_mod.summarize_checkpoint(
                    surface, provider=provider, model=model,
                    max_tokens=budget.summary_max_tokens, prior_summary=previous_summary,
                )
            token_before = sum(
                _budget_mod.estimate_text_tokens(str(item.get("text") or ""), budget.chars_per_token)
                for item in surface
            )
            token_after = (
                _budget_mod.estimate_text_tokens(checkpoint.text, budget.chars_per_token)
                + sum(
                    _budget_mod.estimate_text_tokens(str(item.get("text") or ""), budget.chars_per_token)
                    for item in surface if int(item["seq"]) in set(retained_seqs)
                )
            )
            compact_before = token_before
            compact_after = token_after
            checkpoint_role = (
                "user" if getattr(settings, "agent_user_checkpoint_enabled", False)
                else "assistant"
            )
            shadowed = await agent_session_events.compact_session(
                db, user_id=int(user.id), project_id=project_id,
                conversation_id=conversation_id, summary=checkpoint.text,
                shadow_from=1, checkpoint_id=checkpoint_id,
                summary_source=checkpoint.source, trigger="pressure",
                retained_seqs=retained_seqs, token_before=token_before,
                token_after=token_after, model=model or "",
                usage=checkpoint.usage, context_window=budget.context_window,
                checkpoint_role=checkpoint_role,
            )
            if checkpoint.source == "fallback":
                logger.warning("上下文压缩使用 fallback 摘要: %s", checkpoint.error)
        except Exception:
            logger.exception("结构化上下文压缩失败，回退确定性摘要")
            summary = agent_session_events.summarize_surface(surface)
            shadowed = await agent_session_events.compact_session(
                db, user_id=int(user.id), project_id=project_id,
                conversation_id=conversation_id, summary=summary,
                shadow_from=1, checkpoint_id=checkpoint_id,
                summary_source="fallback", trigger="pressure",
                retained_seqs=[], model=model or "",
                checkpoint_role=(
                    "user" if getattr(settings, "agent_user_checkpoint_enabled", False)
                    else "assistant"
                ),
            )
        if shadowed:
            compacted = True
            compaction_count += 1
            await progress(
                "context_compact", "completed",
                f"上下文已压缩：{compact_before}→{compact_after} tokens",
                {
                    "shadowed": shadowed,
                    "token_before": compact_before,
                    "token_after": compact_after,
                    "retained": len(retained_seqs) if 'retained_seqs' in locals() else 0,
                },
            )
            prior_events = await agent_session_events.load_events(
                db, user_id=int(user.id), project_id=project_id,
                conversation_id=conversation_id,
            )

    return prior_events, compacted, compaction_count
