"""Runtime proposal 工具实现（从 agent_runtime_v2 拆出）。"""
from __future__ import annotations

import asyncio
import json
import re
from datetime import datetime
from typing import Any

from sqlalchemy import select

from app.models.agent_attachment import AgentAttachment
from app.models.agent_draft import AgentReviewPlan
from app.models.agent_proposal import AgentProposal
from app.services import agent_attachment_service, agent_review_plan, agent_tools, record_fields
from app.services.agent_runtime_result import _error, _ok
from app.services.record_fields import (
    coalesce_event_field, event_date_for_proposal, xunshi_system_content,
)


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
        # 模型会把提示词口径（「按系统当前时间自动记录」等）当成字段值填进
        # fields，落库后详情页就显示这句话而不是真实值；系统带出的栏位只保留
        # 用户/材料给出的真实值，说明文字丢弃，由系统填充接管。
        fields = record_fields.strip_system_placeholders(fields, record_type)
        # 「早上/下午」这类模糊时间不留成字段值（会被时间校验拦下），
        # 交给系统按上午/下午时段补 08:00-12:00 / 13:00-18:00。
        fields = record_fields.strip_vague_times(fields, record_type)
        # 用户明确说「上午/下午」时按对应时段取值（关键词见 record_field_policy.json），
        # 否则晚上补录上午的巡视会被按当前时刻算成下午。
        window = record_fields.phrase_window(record_type, ctx.message or "")
        if window and record_fields.system_fill_sources(record_type):
            window_start, window_end = window
            fields.setdefault("start_time", window_start)
            fields.setdefault("end_time", window_end)
        # 模型常把字段填在 fields（字段模板 key）里，顶层 content/section 可能为空；
        # 统一兜底，避免「说了巡视内容却带不出来」。
        content = coalesce_event_field(item, fields, "content")
        section = coalesce_event_field(item, fields, "section")
        location = coalesce_event_field(item, fields, "location")
        problems = coalesce_event_field(item, fields, "problems")
        treatment = coalesce_event_field(item, fields, "treatment")
        # 缺失栏位按系统口径补默认值（如巡视无问题时填「符合要求」），
        # 用户/材料给了值就不覆盖。
        defaults = record_fields.apply_missing_defaults(
            {"problems": problems, "treatment": treatment}, record_type,
        )
        problems, treatment = defaults["problems"], defaults["treatment"]
        for key in ("problems", "treatment"):
            if defaults.get(key) and not fields.get(key):
                fields[key] = defaults[key]
        date_value, date_source = event_date_for_proposal(item, record_type or "")
        if not date_value:
            return _error(
                "MISSING_DATE",
                f"候选 {index} 没有日期。先在正文找日期；正文没有就看附件文件名/句柄"
                "（如 11月29日、20261129、11-29）；仍不确定就问用户，不能留空，也不要默认今天。",
            )
        if not (content or section or location):
            continue
        from app.services import form_routing, pangzhan_templates

        # 模型原始填写的字段用于生成前校验；范本预填只进 entity_fields，
        # 不额外触发「必填项缺失」硬门禁（用户还没补的现场项由建档后补）。
        model_fields = dict(fields)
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
        form_code = form_routing.default_record_form(record_type, ctx.project) or ""
        # 表式/知识包声明为「系统生成」的内容栏（巡视六项）：用预印原文，不采用
        # 模型复述部位自拟的句子（如「对……进行巡视检查」）。
        fixed_content = xunshi_system_content(form_code) if record_type == "巡视" else ""
        if fixed_content:
            content = fixed_content
            item.pop("_content_from_prefill", None)
        event_fields = {form_code: model_fields} if form_code and model_fields else {}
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
            "content_from_prefill": bool(item.get("_content_from_prefill")),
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
                "problems": problems,
                "treatment": treatment,
            },
            "import_simple": True,
            "item_status": "ready" if record_type != "待定" else "needs_type",
            "unresolved_conflicts": [],
        })
    # 口径要求的追问（如巡视的问题及处理情况）：缺就写在回执里问，不自行编造。
    followups: list[str] = []
    for event in events:
        for question in record_fields.missing_field_questions(
            str(event.get("record_type") or ""), event.get("entity_fields") or {},
        ):
            if question not in followups:
                followups.append(question)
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
    return _ok(_candidate_reply(events, followups), review_plan=payload)


def _one_line(value: Any, limit: int = 80, keep_lines: bool = False) -> str:
    if isinstance(value, (list, tuple)):
        text = "、".join(str(x).strip() for x in value if str(x).strip())
    else:
        raw = str(value or "").strip()
        text = ("\n".join(line.strip() for line in raw.splitlines() if line.strip())
                if keep_lines else " ".join(raw.split()))
    return text if len(text) <= limit else text[:limit] + "…"


def _event_reply_lines(event: dict) -> list[str]:
    """按表式字段顺序列出候选里已识别的内容（标签取自 schema，不写死业务词）。"""
    form_code = next(iter((event.get("fields") or {}).keys()), "")
    values = dict(event.get("entity_fields") or {})
    try:
        from app.services.provform_schema import canonical_key, get_schema, is_system_field
        schema = get_schema(form_code) or {}
    except Exception:  # noqa: BLE001 — schema 不可用不影响回执
        schema = {}
    lines: list[str] = []
    seen: set[str] = set()
    for section in schema.get("sections") or []:
        for field in section.get("fields") or []:
            if is_system_field(form_code, field):
                continue
            canonical = canonical_key(form_code, str(field.get("key") or ""))
            if not canonical or canonical in seen:
                continue
            seen.add(canonical)
            value = values.get(canonical)
            if canonical == "section" and not value:
                value = values.get("location")
            text = _one_line(
                value,
                limit=400 if canonical == "content" else 80,
                keep_lines=(canonical == "content"),
            )
            if not text:
                continue
            label = str(field.get("label") or canonical).split("：")[0].strip() or canonical
            if "\n" in text:
                # 多条检查项：标题单独一行，条目各自换行（与表式排版一致）
                lines.append("\n".join([f"{label}：", *text.splitlines()]))
            else:
                lines.append(f"{label}：{text}")
            if len(lines) >= 6:
                return lines
    if not lines:
        fallback = event.get("content") or event.get("section") or event.get("title")
        if fallback:
            lines.append(f"内容：{_one_line(fallback)}")
    return lines


def _candidate_reply(events: list[dict], questions: list[str] | None = None) -> str:
    """回执里带出已识别的关键字段，避免用户只能看到「已整理 N 条候选」。"""
    lines = [f"已整理 {len(events)} 条候选，请核对后确认。"]
    for event in events[:3]:
        lines.append(f"【{event.get('record_type') or '待定'}】")
        for item in _event_reply_lines(event):
            parts = item.splitlines() or [""]
            lines.append(f"- {parts[0]}")
            lines.extend(f"  {part}" for part in parts[1:])
    if len(events) > 3:
        lines.append(f"……其余 {len(events) - 3} 条请在候选中查看。")
    if questions:
        lines.append("")
        lines.extend(questions)
    return "\n".join(lines)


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
