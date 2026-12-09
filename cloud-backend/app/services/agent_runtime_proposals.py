"""Runtime proposal 工具实现（从 agent_runtime_v2 拆出）。"""
from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any

from sqlalchemy import select

from app.models.agent_attachment import AgentAttachment
from app.models.agent_draft import AgentReviewPlan
from app.models.agent_proposal import AgentProposal
from app.services import agent_attachment_service, agent_review_plan, agent_tools
from app.services.agent_runtime_result import _error, _ok
from app.services.record_fields import event_date_for_proposal


async def _proposal_work_records(ctx: agent_tools.ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    from app.models.agent_draft import AgentReviewPlan
    from app.services import agent_review_plan

    raw = args.get("candidates")
    if not isinstance(raw, list) or not raw:
        return _error("INVALID_ARGS", "candidates 不能为空")
    events: list[dict[str, Any]] = []
    evidence_entries: list[dict[str, Any]] = []
    for index, item in enumerate(raw[:50], 1):
        if not isinstance(item, dict):
            continue
        record_type = agent_tools._norm_record_type(str(item.get("record_type") or "待定"))
        content = str(item.get("content") or item.get("work_content") or "").strip()
        date_value, date_source = event_date_for_proposal(item, record_type or "")
        section = str(item.get("section") or "").strip()
        location = str(item.get("location") or "").strip()
        if not date_value:
            return _error(
                "MISSING_DATE",
                f"候选 {index} 没有日期。先在正文找日期；正文没有就看附件文件名/句柄"
                "（如 11月29日、20261129、11-29）；仍不确定就问用户，不能留空，也不要默认今天。",
            )
        if not (content or section or location):
            continue
        raw_fields = item.get("fields")
        fields = {
            str(key): str(value).strip()
            for key, value in (raw_fields.items() if isinstance(raw_fields, dict) else [])
            if str(value).strip()
        }
        from app.services import form_routing

        form_code = form_routing.default_record_form(record_type, ctx.project) or ""
        event_fields = {form_code: fields} if form_code and fields else {}
        for form_key, form_values in event_fields.items():
            for field_key, field_value in (form_values or {}).items():
                if "time" not in field_key and "时间" not in field_key:
                    continue
                text_value = str(field_value or "").strip()
                if not text_value:
                    continue
                if re.search(r"上午|下午|晚上|中午|凌晨", text_value) and not re.search(
                    r"\d{1,2}\s*[:：]\s*\d{2}", text_value,
                ):
                    return _error(
                        "INVALID_TIME",
                        f"字段 {field_key} 只写了「{text_value}」，需要具体到时分（如 09:00）。"
                        "请从材料找具体时间；找不到就问用户，不能把上午/下午当时间。",
                    )
        evidence_ids: list[str] = []
        if ctx.attachment_ids:
            sources = item.get("sources")
            if not isinstance(sources, list) or not sources:
                return _error("MISSING_SOURCE", "有附件时每条候选必须提供 sources（本轮读过的附件）")
            read_ids = getattr(ctx, "read_attachment_ids", set())
            for source in sources:
                if not isinstance(source, dict):
                    return _error("INVALID_SOURCE", "sources 项必须是对象")
                try:
                    source_id = int(source.get("attachment_id") or 0)
                except (TypeError, ValueError):
                    return _error("INVALID_SOURCE", "sources.attachment_id 必须是整数")
                if source_id not in read_ids:
                    return _error(
                        "INVALID_SOURCE",
                        f"附件 {source_id} 本轮未被读取；先调用 attachment_read_* / view_image 再提案",
                    )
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
            "date": date_value,
            "date_confirmed": bool(date_value),
            "date_source": date_source,
            "evidence_ids": evidence_ids,
            "forms": [],
            "record_type": record_type,
            "record_type_confirmed": record_type != "待定",
            "record_type_confidence": 0.9 if record_type != "待定" else 0.4,
            "fields": event_fields,
            "entity_fields": {
                **fields,
                "section": section,
                "location": location,
                "content": content,
                "problems": str(item.get("problems") or ""),
                "treatment": str(item.get("treatment") or ""),
            },
            "import_simple": True,
            "item_status": "ready" if record_type != "待定" else "needs_type",
            "unresolved_conflicts": [],
        })
    if not events:
        return _error("INVALID_ARGS", "候选里没有可用的工作内容")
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
        return _error("INVALID_PLAN", f"整理计划校验失败：{exc}")
    from app.services.knowledge_compiler import runtime

    draft_issues = runtime.validate_plan(plan)
    errors = [issue for issue in draft_issues if issue.get("severity") != "warning"]
    if errors:
        first = errors[0]
        return _error(
            "DRAFT_INVALID",
            f"草稿校验未通过（{first.get('type')}）：先修正内容/表式，再生成计划。"
            f"问题数 {len(errors)}。",
        )
    conversation_id = str(ctx.conversation_id or "")
    existing = (await ctx.db.execute(select(AgentReviewPlan).where(
        AgentReviewPlan.user_id == int(ctx.user.id),
        AgentReviewPlan.project_id == ctx.project_id,
        AgentReviewPlan.conversation_id == conversation_id,
    ))).scalars().first()
    if existing is not None:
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
    return _ok(f"已整理 {len(events)} 条候选，请核对后确认。", review_plan=payload)


async def _proposal_hazard(ctx: agent_tools.ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    from app.models.agent_proposal import AgentProposal

    description = str(args.get("description") or "").strip()
    if not description:
        return _error("INVALID_ARGS", "缺少隐患描述")
    attachment_ids = [
        int(value) for value in (args.get("attachment_ids") or [])
        if str(value).isdigit() and int(value) in getattr(ctx, "read_attachment_ids", set())
    ]
    if not attachment_ids:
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


async def _view_image(ctx: agent_tools.ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    try:
        attachment_id = int(args.get("id"))
    except (TypeError, ValueError):
        return _error("INVALID_ARGS", "请给出附件编号")
    row = await agent_attachment_service.get_attachment(
        ctx.db, attachment_id, user_id=int(ctx.user.id),
        project_id=ctx.project_id, conversation_id=ctx.conversation_id or "",
    )
    if row is None:
        return _error("ATTACHMENT_NOT_FOUND", "这个附件不在当前会话里")
    try:
        result = await agent_attachment_service.view_image(row)
    except ValueError as exc:
        return _error("UNSUPPORTED_ATTACHMENT", str(exc))
    return _ok(
        f"【{row.filename}｜水印】\n{json.dumps(result.get('watermark') or {}, ensure_ascii=False)[:1500]}\n"
        f"【画面观察】\n{result.get('observation') or '无'}",
        data=result,
    )
