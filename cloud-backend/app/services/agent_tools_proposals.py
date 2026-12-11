"""提案类工具（从 agent_tools 拆出）。"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime
from typing import Any

from sqlalchemy import select

from app.services.agent_tool_base import ToolContext, invalid as _invalid, ok as _ok
from app.services.agent_tools_read import _norm_record_type
from app.services.record_fields import coalesce_event_field, event_date_for_proposal


async def _proposal_create_hazard(ctx: ToolContext, args: dict) -> dict:
    from app.models.agent_proposal import AgentProposal

    description = str(args.get("description") or "").strip()
    if not description:
        return _ok("缺少隐患描述。")
    attachment_ids = [
        int(value) for value in (args.get("attachment_ids") or [])
        if str(value).isdigit() and int(value) in getattr(ctx, "read_attachment_ids", set())
    ]
    if not attachment_ids:
        # 模型漏填/本轮没重读时，用会话附件里的图片兜底，保证隐患有取证影像。
        from sqlalchemy import select

        from app.models.agent_attachment import AgentAttachment

        candidates = set(getattr(ctx, "attachment_ids", []) or [])
        if candidates:
            rows = (await ctx.db.execute(
                select(AgentAttachment).where(AgentAttachment.id.in_(candidates))
            )).scalars().all()
            attachment_ids = [
                int(row.id) for row in rows
                if str(getattr(row, "filename", "")).lower().endswith(
                    (".jpg", ".jpeg", ".png", ".webp", ".heic")
                )
            ][:3]
    row = AgentProposal(
        user_id=int(ctx.user.id), project_id=ctx.project_id,
        conversation_id=str(ctx.conversation_id or ""), request_id="",
        kind="hazard", status="draft",
        payload_json={
            "description": description,
            "section": str(args.get("section") or ""),
            "location": str(args.get("location") or ""),
            "attachment_ids": attachment_ids,
        },
    )
    ctx.db.add(row)
    await ctx.db.flush()
    return _ok(
        f"发现隐患候选：{description}。确认后才会创建隐患记录。",
        proposal={"id": row.id, "kind": "hazard", "payload": row.payload_json},
    )


async def _proposal_create_work_records(ctx: ToolContext, args: dict) -> dict:
    """把模型读出来的多条候选落成待确认整理计划；不直接写工作记录。"""
    from app.models.agent_draft import AgentReviewPlan
    from app.services import agent_review_plan

    raw = args.get("candidates")
    if not isinstance(raw, list) or not raw:
        return _ok("没有可整理的候选记录。")
    events: list[dict[str, Any]] = []
    evidence_entries: list[dict[str, Any]] = []
    for index, item in enumerate(raw[:50], 1):
        if not isinstance(item, dict):
            continue
        record_type = _norm_record_type(str(item.get("record_type") or "待定"))
        raw_fields = item.get("fields")
        fields: dict[str, str] = {}
        if isinstance(raw_fields, dict):
            for key, value in raw_fields.items():
                if isinstance(value, dict):
                    for inner_key, inner_value in value.items():
                        text = str(inner_value).strip()
                        if text:
                            fields[str(inner_key)] = text
                    continue
                text = str(value).strip()
                if text:
                    fields[str(key)] = text
        # 模型常把字段填在 fields（字段模板 key）里，顶层 content/section 可能为空；
        # 统一兜底，避免「说了巡视内容却带不出来」。
        content = coalesce_event_field(item, fields, "content")
        section = coalesce_event_field(item, fields, "section")
        location = coalesce_event_field(item, fields, "location")
        problems = coalesce_event_field(item, fields, "problems")
        treatment = coalesce_event_field(item, fields, "treatment")
        date_value, date_source = event_date_for_proposal(item, record_type or "")
        if not (content or section or location):
            continue
        from app.services import pangzhan_templates

        if record_type == "旁站":
            # 与直接建档口径一致：按关键工序范本补「施工情况要点 + 监理情况检查项」，
            # 用户已口述的 content/station_content/supervision 优先，不被覆盖。
            process = str(fields.get("station_process") or item.get("station_process") or section).strip()
            hint = " ".join(str(x or "").strip() for x in (section, location, content) if str(x or "").strip())[:200]
            fields = await asyncio.to_thread(
                pangzhan_templates.prefill_for_fields, process, fields,
                content=content, allow_dynamic=True, use_rag=True,
                hint=hint, project_id=ctx.project_id,
            )
            if not content:
                # 施工情况用范本要点兜底，候选正文不再为空（必填校验也依赖它）。
                content = str(fields.get("station_content") or "").strip()
                if content:
                    # 知识包硬门禁禁止「待核」等资料缺口词进入候选正文；
                    # 记录字段 station_content 仍保留待核标记（与直接建档一致）。
                    item["_content_from_prefill"] = True
                    content = pangzhan_templates.strip_pending_marks(content)
        evidence_ids: list[str] = []
        if ctx.attachment_ids:
            sources = item.get("sources")
            if not isinstance(sources, list) or not sources:
                return _invalid("MISSING_SOURCE", "有附件时每条候选必须提供 sources（本轮读过的附件）")
            read_ids = getattr(ctx, "read_attachment_ids", set())
            for source in sources:
                if not isinstance(source, dict):
                    return _invalid("INVALID_SOURCE", "sources 项必须是对象")
                try:
                    source_id = int(source.get("attachment_id") or 0)
                except (TypeError, ValueError):
                    return _invalid("INVALID_SOURCE", "sources.attachment_id 必须是整数")
                if source_id not in read_ids:
                    return _invalid("INVALID_SOURCE", f"附件 {source_id} 本轮未被读取；先读取再提案")
                entry = {
                    "id": f"ev{len(evidence_entries) + 1}",
                    "attachment_id": source_id,
                    "source_type": "attachment",
                }
                locator = source.get("locator")
                if isinstance(locator, dict) and locator:
                    entry["locator"] = locator
                evidence_entries.append(entry)
                evidence_ids.append(entry["id"])
        events.append({
            "id": f"e{index}",
            "title": (content or section or record_type)[:80],
            "location": location,
            "section": section,
            "content": content,
            "content_from_prefill": bool(item.get("_content_from_prefill")),
            "date": date_value,
            "date_confirmed": bool(date_value),
            "date_source": date_source,
            "evidence_ids": evidence_ids,
            "forms": [],
            "record_type": record_type,
            "record_type_confirmed": record_type != "待定",
            "record_type_confidence": 0.9 if record_type != "待定" else 0.4,
            "fields": {},
            "entity_fields": {
                **fields,
                "section": section,
                "location": location,
                "content": content,
                "problems": problems,
                "treatment": treatment,
            },
            "import_simple": True,
            "item_status": "ready" if record_type != "待定" else "needs_type",
            "unresolved_conflicts": [],
        })
    if not events:
        return _ok("候选里没有可用的工作内容。")
    plan = {
        "schema_version": 1,
        "request_text": str(ctx.message or "从附件整理工作记录"),
        "evidence": evidence_entries,
        "events": events,
        "unassigned_ids": [],
        "form_contracts": {},
    }
    try:
        agent_review_plan.validate_plan(plan)
    except ValueError as exc:
        return _ok(f"整理计划校验失败：{exc}")
    conversation_id = str(ctx.conversation_id or "")
    existing = (await ctx.db.execute(select(AgentReviewPlan).where(
        AgentReviewPlan.user_id == int(ctx.user.id),
        AgentReviewPlan.project_id == ctx.project_id,
        AgentReviewPlan.conversation_id == conversation_id,
    ))).scalars().first()
    if existing and existing.status != "executed":
        existing.revision += 1
        existing.status = "draft"
        existing.plan_json = json.dumps(plan, ensure_ascii=False)
        existing.confirmed_revision = None
        existing.executed_revision = None
        existing.execution_result_json = None
        existing.updated_at = datetime.now()
        row = existing
    elif existing:
        existing.revision += 1
        existing.status = "draft"
        existing.plan_json = json.dumps(plan, ensure_ascii=False)
        existing.confirmed_revision = None
        existing.executed_revision = None
        existing.execution_result_json = None
        existing.updated_at = datetime.now()
        row = existing
    else:
        row = AgentReviewPlan(
            user_id=int(ctx.user.id), project_id=ctx.project_id,
            conversation_id=conversation_id, revision=1, status="draft",
            plan_json=json.dumps(plan, ensure_ascii=False),
        )
        ctx.db.add(row)
    await ctx.db.flush()
    payload = {
        "id": row.id, "conversation_id": conversation_id, "revision": row.revision,
        "status": row.status, "confirmed_revision": None, "executed_revision": None,
        "execution_result": None, "plan": plan,
        "issues": agent_review_plan.review_issues(plan),
    }
    summary = f"已整理 {len(events)} 条候选，请核对后确认。"
    for event in events[:3]:
        detail = str(
            event.get("content") or event.get("section") or event.get("title") or ""
        ).strip()
        if detail:
            summary += f"\n- {event.get('record_type') or '待定'}：{detail[:80]}"
    return _ok(summary, review_plan=payload)
