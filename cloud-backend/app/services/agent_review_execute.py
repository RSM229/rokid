"""Execute a confirmed review plan as work records, without generating forms."""
from __future__ import annotations

import json
from datetime import date, datetime
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.agent_draft import AgentReviewPlan
from app.models.miniprogram import MediaRecord, MediaType
from app.models.user import Project, User
from app.models.parallel import ParallelInspection
from app.models.work_record import WorkRecord, WorkRecordStatus
from app.services import agent_form_requirements, agent_review_plan, form_registry, record_field_spec, record_fields
from app.services.time_normalization import parse_local_date, parse_local_datetime
from app.services.watermark_ocr import match_form_field

RECORD_PERMISSIONS = {
    "巡视": "inspection", "验收": "acceptance", "见证": "witness",
    "旁站": "station", "平行检验": "inspection",
    "起重机械安拆检查": "inspection",
}
WATERMARK_FIELD_ALIASES = {
    "项目": "project_name", "项目名称": "project_name", "工程名称": "project_name", "建设项目": "project_name",
    "建设单位名称": "owner_unit", "施工单位名称": "construction_unit", "监理单位名称": "supervision_unit",
    # 🔴 2026-11-04 用户明令：图片里的「单位工程」「施工区域」属于施工部位（section）
    "施工区域": "section", "区域": "section", "单位工程": "section", "施工部位": "section", "部位": "section",
    "地点": "location", "位置": "location", "地址": "location",
    "拍摄时间": "taken_at", "时间": "taken_at", "日期": "taken_at", "天气": "weather",
    "检查人员": "inspector", "拍摄人": "inspector", "记录人": "inspector", "人员": "inspector",
    "备注": "remark", "备注一": "remark", "备注二": "remark", "备注1": "remark", "备注2": "remark",
    "危大名称": "hazard_name", "危大工程名称": "hazard_name",
    "建设单位": "owner_unit", "施工单位": "construction_unit", "监理单位": "supervision_unit",
}

FIELD_ALIASES = {
    "project": "project_name",
    "contractor": "construction_unit",
    "person": "inspector",
}


def _media_ids_by_evidence(plan: dict[str, Any]) -> dict[str, int]:
    return {
        str(item["id"]): int(item["media_id"])
        for item in plan.get("evidence", [])
        if isinstance(item, dict) and item.get("media_id") is not None
    }


def _flatten_event_fields(raw: Any, form_code: str | None) -> dict[str, Any]:
    """Accept both legacy flat fields and modern form-code keyed selections."""
    if not isinstance(raw, dict):
        return {}
    selected: dict[str, Any] = {}
    if isinstance(raw.get(form_code), dict):
        selected.update(raw[form_code])
    elif all(isinstance(value, dict) for value in raw.values()):
        for value in raw.values():
            selected.update(value)
    else:
        selected.update(raw)
    out: dict[str, Any] = {}
    for key, value in selected.items():
        if isinstance(value, dict) and "value" in value:
            value = value.get("value")
        if value in (None, "") or isinstance(value, (dict, list)):
            continue
        canonical = FIELD_ALIASES.get(str(key), str(key))
        out[canonical] = value
    return out


def _selected_event_fields(event: dict[str, Any], form_code: str | None) -> dict[str, Any]:
    """Merge candidates so form-specific user decisions override entity defaults."""
    return {
        **_flatten_event_fields(event.get("entity_fields"), form_code),
        **_flatten_event_fields(event.get("fields"), form_code),
    }


def _business_problem(form_fields: dict[str, Any]) -> str:
    """Return a real inspection problem, never the user's command text."""
    for key in ("problems", "problem", "issue"):
        text = str(form_fields.get(key) or "").strip()
        if text and not record_fields.is_instruction_only(text):
            return text
    return ""


def _event_datetime(value: Any, event_date: str) -> datetime | None:
    return parse_local_datetime(value, event_date)


def _create_imported_record(
    db: AsyncSession, event: dict[str, Any], *, record_type: str,
    project_id: int, creator_id: int, media_ids: list[int], project_name: str = "",
    inspector_name: str = "",
) -> dict[str, Any]:
    """导入候选 → 草稿工作记录（只落基础字段 + 来源，不校验省统表必填栏）。"""
    raw_date = event.get("date") or ""
    record_date = parse_local_date(raw_date) if raw_date else None
    if record_date is None:
        # 🔴 2026-12-10：缺日期不再 422 追问，按系统当前日期自动记录
        # （与 record_fields.event_date_for_proposal / agent_tools._create_work_record 同口径）
        record_date = record_fields.now_local().date()
    date_text = record_date.isoformat()
    start = parse_local_datetime(event.get("start_time"), date_text) if event.get("start_time") else None
    end = parse_local_datetime(event.get("end_time"), date_text) if event.get("end_time") else None
    raw_fields = event.get("fields")
    fields: dict[str, str] = {}
    if isinstance(raw_fields, dict):
        for key, value in raw_fields.items():
            if isinstance(value, dict):
                fields.update({
                    str(inner_key): str(inner_value).strip()
                    for inner_key, inner_value in value.items()
                    if str(inner_value).strip()
                })
            elif str(value).strip():
                fields[str(key)] = str(value).strip()
    raw_entity = event.get("entity_fields")
    if isinstance(raw_entity, dict):
        for key, value in raw_entity.items():
            if isinstance(value, dict):
                continue
            text = str(value).strip()
            if text:
                fields.setdefault(str(key), text)
    # 模型会把「按系统当前时间自动记录」这类提示词口径写进 fields；系统带出的
    # 栏位只保留真实值，说明文字丢弃后由系统填充（当前时间/当前登录用户）接管。
    fields = record_fields.strip_system_placeholders(fields, record_type)
    # 缺失栏位补口径默认值（巡视无问题时问题/处理情况填「符合要求」）。
    fields = record_fields.apply_missing_defaults(fields, record_type)
    # 系统带出的栏位：巡视时间按上午(08:00-12:00)/下午(13:00-18:00)时段补齐，
    # 巡视人按当前登录用户（时段口径见 app/data/record_field_policy.json）。
    fill_sources = record_fields.system_fill_sources(record_type)
    if "period_default" in (fill_sources.get("start_time"), fill_sources.get("end_time")):
        window = record_fields.period_window(record_type, start or end)
        if window:
            window_start, window_end = window
            if start is None:
                start = datetime.combine(
                    record_date, datetime.strptime(window_start, "%H:%M").time(),
                )
            if end is None:
                end = datetime.combine(
                    record_date, datetime.strptime(window_end, "%H:%M").time(),
                )
    if fill_sources.get("inspector") == "current_user" and inspector_name:
        fields.setdefault("inspector", inspector_name)
    # 顶层字段为空时用 fields 兜底：模型按字段模板把巡视内容/部位填在 fields 里，
    # 早期只读顶层 content/section，导致用户说了却带不出来。
    section = (
        record_fields.coalesce_event_field(event, fields, "section")
        or record_fields.coalesce_event_field(event, fields, "location")
        or None
    )
    location = record_fields.coalesce_event_field(event, fields, "location")
    content = record_fields.coalesce_event_field(event, fields, "content")
    problems = record_fields.coalesce_event_field(event, fields, "problems")
    treatment = record_fields.coalesce_event_field(event, fields, "treatment")
    source = event.get("source") if isinstance(event.get("source"), dict) else {}
    content_json = {
        **fields,
        "import": {
            **source,
            "confidence": event.get("import_confidence"),
            "missing_fields": event.get("missing_fields") or [],
            "personnel": event.get("personnel") or "",
        },
        "fields": fields,
    }
    record = WorkRecord(
        record_type=record_type, status=WorkRecordStatus.DRAFT.value,
        creator_id=creator_id, project_id=project_id,
        section=section, location=location or None,
        work_content=content or None,
        problems=problems, treatment=treatment,
        record_date=record_date,
        inspection_start_time=start, inspection_end_time=end,
        content_json=content_json,
    )
    skip_columns = {
        "id", "record_type", "status", "creator_id", "project_id", "record_date",
        "created_at", "updated_at",
    }
    field_column_aliases = {
        "supervision_conclusion": "acceptance_result",
        "material_name": "witness_material_name",
        "material_spec": "witness_material_spec",
        "quantity": "witness_quantity",
        "unit": "witness_unit",
        "supervision": "station_supervision_status",
    }
    if record_type == "旁站":
        field_column_aliases.update({
            "start_time": "station_start_time",
            "end_time": "station_end_time",
        })
    elif record_type == "巡视":
        field_column_aliases.update({
            "start_time": "inspection_start_time",
            "end_time": "inspection_end_time",
        })
    column_names = set(WorkRecord.__table__.columns.keys())
    for key, value in fields.items():
        column = field_column_aliases.get(key, key)
        if column not in column_names or column in skip_columns:
            continue
        if column in {"station_start_time", "station_end_time",
                      "inspection_start_time", "inspection_end_time"}:
            parsed = parse_local_datetime(value, date_text)
            if parsed is not None:
                setattr(record, column, parsed)
        elif column == "worker_count":
            digits = "".join(ch for ch in str(value) if ch.isdigit())
            if digits:
                setattr(record, column, int(digits))
        else:
            setattr(record, column, value)
    if record_type == "旁站":
        station_start = parse_local_datetime(fields.get("start_time"), date_text) or start
        station_end = parse_local_datetime(fields.get("end_time"), date_text) or end
        record.station_project_name = project_name or None
        record.station_location = section
        record.station_start_time = station_start
        record.station_end_time = station_end
        record.station_process = str(fields.get("station_process") or "").strip() or record.station_process
        if content and (
            not event.get("content_from_prefill")
            or not str(record.station_content or "").strip()
        ):
            record.station_content = content
        record.station_conclusion = treatment or None
        # 旧候选/其它入口可能没带范本预填：按关键工序补空项（不覆盖已口述内容）。
        if (not str(record.station_content or "").strip()
                or not str(record.station_supervision_status or "").strip()):
            from app.services import pangzhan_templates

            process = str(
                fields.get("station_process") or record.station_process or section or ""
            ).strip()
            fill = pangzhan_templates.prefill_for_fields(
                process, fields, content=content, allow_dynamic=False,
                project_id=project_id,
            )
            if not str(record.station_content or "").strip():
                record.station_content = str(fill.get("station_content") or "").strip() or None
            if not str(record.station_supervision_status or "").strip():
                record.station_supervision_status = str(
                    fill.get("station_supervision_status") or ""
                ).strip() or None
    elif record_type == "验收":
        record.acceptance_result = str(
            fields.get("acceptance_result")
            or fields.get("supervision_conclusion")
            or treatment
            or ""
        )[:32] or None
    db.add(record)
    return record


async def execute_confirmed_plan(
    db: AsyncSession,
    row: AgentReviewPlan,
    user: User,
    expected_revision: int,
) -> dict[str, Any]:
    if row.status == "executed" and row.executed_revision == expected_revision:
        return json.loads(row.execution_result_json or "{}")
    if row.status != "confirmed" or row.confirmed_revision != expected_revision or row.revision != expected_revision:
        raise HTTPException(409, "整理计划尚未确认或版本已变化，请重新核对")

    plan = json.loads(row.plan_json or "{}")
    try:
        agent_review_plan.validate_plan(plan)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    issues = agent_review_plan.review_issues(plan)
    if issues:
        raise HTTPException(422, {"message": "整理计划仍有待确认项", "issues": issues})

    project_id = getattr(user, "project_id", None)
    if not project_id or row.project_id != project_id:
        raise HTTPException(403, "整理计划不属于当前项目")

    media_by_evidence = _media_ids_by_evidence(plan)
    media_ids = list(dict.fromkeys(media_by_evidence.values()))
    media_rows = []
    if media_ids:
        media_rows = (await db.execute(select(MediaRecord).where(
            MediaRecord.id.in_(media_ids),
            MediaRecord.uploader_id == user.id,
            MediaRecord.project_id == project_id,
            MediaRecord.media_type == MediaType.IMAGE.value,
        ).with_for_update())).scalars().all()
    media_by_id = {item.id: item for item in media_rows}
    if set(media_by_id) != set(media_ids):
        raise HTTPException(403, "部分图片已不存在或不属于当前用户/项目")
    for media in media_rows:
        if media.business_id is not None:
            raise HTTPException(409, f"图片 {media.id} 已关联业务记录，不能重复建档")
    from app.models.agent_attachment import AgentAttachment

    evidence_attachment_ids = [
        int(item.get("attachment_id") or 0)
        for item in plan.get("evidence", [])
        if item.get("source_type") == "attachment" and int(item.get("attachment_id") or 0)
    ]
    attachment_urls_by_id: dict[int, str] = {}
    if evidence_attachment_ids:
        attachment_rows = (await db.execute(select(AgentAttachment).where(
            AgentAttachment.id.in_(evidence_attachment_ids),
            AgentAttachment.user_id == int(user.id),
            AgentAttachment.project_id == project_id,
        ))).scalars().all()
        for attachment in attachment_rows:
            path = str(attachment.storage_path or "").replace("\\", "/")
            marker = path.find("uploads/")
            if marker >= 0:
                path = "/" + path[marker:]
            elif path and not path.startswith("/"):
                path = "/" + path
            if path:
                attachment_urls_by_id[int(attachment.id)] = path
    project = await db.get(Project, project_id)
    if not project:
        raise HTTPException(404, "当前项目不存在")

    results: list[dict[str, Any]] = []
    for event in plan["events"]:
        record_type = event.get("record_type") or "待定"
        event_media_ids = [media_by_evidence[item] for item in event["evidence_ids"] if item in media_by_evidence]
        urls = [media_by_id[mid].processed_path or media_by_id[mid].original_path for mid in event_media_ids]
        urls.extend(
            attachment_urls_by_id[attachment_id]
            for attachment_id in (
                int(evidence.get("attachment_id") or 0)
                for evidence in plan.get("evidence", [])
                if evidence.get("id") in (event.get("evidence_ids") or [])
            )
            if attachment_id in attachment_urls_by_id
        )
        urls = list(dict.fromkeys(url for url in urls if url))
        if event.get("import_simple"):
            # 文档导入的历史记录：先按草稿归档基础字段，不强制补齐省统表必填栏；
            # 用户之后可在工作记录里补全并生成正式表单。
            imported = _create_imported_record(
                db, event, record_type=record_type, project_id=project_id,
                creator_id=user.id, media_ids=event_media_ids,
                inspector_name=str(getattr(user, "real_name", "") or ""),
            )
            await db.flush()
            if urls:
                if record_type == "见证":
                    imported.witness_photos = urls
                else:
                    imported.inspection_photos = urls
            for media_id in event_media_ids:
                media = media_by_id[media_id]
                media.business_type = "work_record"
                media.business_id = imported.id
            results.append({
                "event_id": event["id"], "record_id": imported.id,
                "record_type": record_type,
                "record_date": imported.record_date.isoformat() if imported.record_date else None,
                "media_ids": event_media_ids, "business_type": "work_record",
                "import_simple": True,
            })
            continue
        form_requirements = agent_form_requirements.resolve_event_form(plan, event)
        raw_record_date = (
            form_requirements.get("values", {}).get("date")
            or form_requirements.get("values", {}).get("record_date")
            or event.get("date")
        )
        record_date = parse_local_date(raw_record_date) if raw_record_date else None
        if raw_record_date and record_date is None:
            raise HTTPException(
                422,
                f"事项“{event.get('title') or event['id']}”的业务日期无法识别，请确认日期",
            )
        if record_date is None:
            # 🔴 2026-12-10：缺日期不再留空，按系统当前日期自动记录
            # （与 _create_imported_record / event_date_for_proposal 同口径）
            record_date = record_fields.now_local().date()
        record_date_text = record_date.isoformat()
        form_code = form_requirements.get("form_code") or record_field_spec.form_for_record_type(
            record_type, project=project,
        )
        if (
            form_requirements.get("missing_fields")
            or form_requirements.get("conflict_labels")
            or form_requirements.get("invalid_fields")
        ):
            labels = "、".join(dict.fromkeys(
                list(form_requirements.get("missing_labels") or form_requirements["missing_fields"])
                + list(form_requirements.get("conflict_labels") or [])
                + [
                    f"{item.get('label') or item.get('canonical')}（{item.get('message') or '格式无效'}）"
                    for item in form_requirements.get("invalid_fields") or []
                ]
            ))
            raise HTTPException(422, f"事项“{event.get('title') or event['id']}”尚未补全：{labels}")
        selected_fields = _selected_event_fields(event, form_code)
        event_evidence = [
            item for item in plan.get("evidence", [])
            if item.get("id") in event["evidence_ids"]
        ]
        watermark_fields: dict[str, Any] = {}
        for item in event_evidence:
            for field_item in item.get("watermark_items") or []:
                if not isinstance(field_item, dict):
                    continue
                label = str(field_item.get("label") or "").strip()
                value = str(field_item.get("value") or "").strip()
                if not label:
                    continue
                watermark_fields.setdefault("labeled_items", []).append({"label": label, "value": value})
                if value:
                    # 先按当前记录类型的字段表匹配（数据驱动），旧别名仅兜底
                    canonical = match_form_field(label, form_code) or WATERMARK_FIELD_ALIASES.get(label)
                    if canonical:
                        previous = watermark_fields.get(canonical)
                        if previous in (None, ""):
                            watermark_fields[canonical] = value
                        elif canonical == "remark" and value not in str(previous).split("；"):
                            watermark_fields[canonical] = f"{previous}；{value}"
                        elif previous != value:
                            variants = watermark_fields.setdefault(f"{canonical}_variants", [])
                            for candidate in (previous, value):
                                if candidate not in variants:
                                    variants.append(candidate)
                    watermark_fields[f"label:{label}"] = value
            for key, value in (item.get("watermark_fields") or {}).items():
                if value not in (None, ""):
                    watermark_fields.setdefault(key, value)
        # This is the single authoritative snapshot used by record details and
        # every downstream form renderer. Keep raw watermark values separately
        # for audit; they must never override the user's confirmed selection.
        form_fields = {**selected_fields, **form_requirements.get("values", {})}
        # 与导入路径同口径：系统带出栏位的说明文字丢弃，缺失栏位补默认值
        # （巡视无问题时问题/处理填「符合要求」）。
        form_fields = record_fields.strip_system_placeholders(form_fields, record_type)
        form_fields = record_fields.apply_missing_defaults(form_fields, record_type)
        for legacy, canonical in FIELD_ALIASES.items():
            if form_fields.get(legacy) not in (None, "") and form_fields.get(canonical) in (None, ""):
                form_fields[canonical] = form_fields[legacy]
        field_sources = event.get("field_sources") or {}
        user_location = event.get("location") if field_sources.get("location") == "user_message" else None
        resolved_section = (
            form_fields.get("section") or form_fields.get("work_area")
            or event.get("section") or event.get("location") or None
        )
        resolved_location = user_location or form_fields.get("location") or event.get("location") or None
        resolved_content = str(
            form_fields.get("content") or form_fields.get("work_content") or ""
        ).strip()
        if record_fields.is_instruction_only(resolved_content):
            resolved_content = ""
        inspection_start = _event_datetime(
            form_fields.get("start_time") or form_fields.get("taken_at"), record_date_text,
        )
        inspection_end = _event_datetime(form_fields.get("end_time"), record_date_text)
        # 巡视时间缺省按上午/下午时段补齐（口径见 record_field_policy.json）。
        fill_sources = record_fields.system_fill_sources(record_type)
        if "period_default" in (fill_sources.get("start_time"), fill_sources.get("end_time")):
            window = record_fields.period_window(record_type, inspection_start or inspection_end)
            if window:
                window_start, window_end = window
                if inspection_start is None:
                    inspection_start = datetime.combine(
                        record_date, datetime.strptime(window_start, "%H:%M").time(),
                    )
                    form_fields["start_time"] = window_start
                if inspection_end is None:
                    inspection_end = datetime.combine(
                        record_date, datetime.strptime(window_end, "%H:%M").time(),
                    )
                    form_fields["end_time"] = window_end
        for key, parsed in (("start_time", inspection_start), ("end_time", inspection_end)):
            if form_fields.get(key) not in (None, "") and parsed is None:
                raise HTTPException(
                    422,
                    f"事项“{event.get('title') or event['id']}”的{key}无法转换成记录时间",
                )
        record_fields.validate_times(inspection_start, inspection_end)
        form_spec = form_registry.FORM_BY_CODE.get(form_code)
        if form_spec and form_spec.agent_business_route == "parallel_inspection":
            detail_parts = [
                str(form_fields.get("record") or "").strip(),
                f"使用仪器设备名称及编号：{form_fields['instrument']}" if form_fields.get("instrument") else "",
                f"实测数据明细：{form_fields['measure_data']}" if form_fields.get("measure_data") else "",
            ]
            parallel = ParallelInspection(
                user_id=user.id,
                project_id=project_id,
                inspect_date=record_date_text,
                part=str(form_fields.get("section") or form_fields.get("part") or "").strip(),
                item=str(form_fields.get("acceptance_content") or form_fields.get("item") or "").strip(),
                method=str(form_fields.get("method") or "").strip(),
                basis=str(form_fields.get("basis") or "").strip(),
                result_detail="\n".join(part for part in detail_parts if part),
                conclusion=str(form_fields.get("conclusion") or "").strip(),
                treatment=str(form_fields.get("handling") or form_fields.get("treatment") or "").strip(),
                form_code=form_code,
            )
            db.add(parallel)
            await db.flush()
            for media_id in event_media_ids:
                media = media_by_id[media_id]
                media.business_type = "parallel_inspection"
                media.business_id = parallel.id
            results.append({
                "event_id": event["id"],
                "record_id": parallel.id,
                "record_type": record_type,
                "record_date": parallel.inspect_date or None,
                "media_ids": event_media_ids,
                "business_type": "parallel_inspection",
                "form_code": form_code,
            })
            continue
        problem_text = _business_problem(form_fields)
        project_name = str(form_fields.get("project_name") or form_fields.get("project") or "").strip()
        construction_unit = str(form_fields.get("construction_unit") or "").strip()
        supervision_unit = str(form_fields.get("supervision_unit") or "").strip()
        owner_unit = str(form_fields.get("owner_unit") or "").strip()
        inspector = str(form_fields.get("inspector") or form_fields.get("person") or "").strip()
        content_json = {
            "source": "agent_review_plan",
            "review_plan_id": row.id,
            "review_plan_revision": expected_revision,
            "event_id": event["id"],
            "title": event["title"],
            "request_text": plan["request_text"],
            "event_content": event["content"],
            "media_ids": event_media_ids,
            "evidence_ids": list(event["evidence_ids"]),
            "field_sources": field_sources,
            "record_type_reason": event.get("record_type_reason") or "",
            "record_type_confidence": event.get("record_type_confidence", 0),
            "date_source": event.get("date_source") or ("event_date" if event.get("date") else "system_current"),
            "evidence_notes": [
                item.get("note", "") for item in plan.get("evidence", [])
                if item.get("id") in event["evidence_ids"] and item.get("note")
            ],
            "evidence_watermark_fields": [
                {
                    "evidence_id": item.get("id"),
                    "fields": item.get("watermark_fields") or {},
                    "observed_date": item.get("observed_date") or "",
                    "observed_date_source": item.get("observed_date_source") or "",
                }
                for item in event_evidence
            ],
            "extracted_watermark_fields": watermark_fields,
            "form_field_candidates": {
                **watermark_fields,
                **selected_fields,
            },
            "extracted_fields": selected_fields,
            "field_resolutions": form_fields,
            "confirmed_fields": form_fields,
            "confirmed_field_metadata": {
                key: {
                    "value": value,
                    "source": form_requirements.get("sources", {}).get(key, "user_confirmed"),
                    "status": "user_confirmed",
                }
                for key, value in form_fields.items()
                if value not in (None, "")
            },
            "prov_fields": form_requirements.get("values", {}),
            "form_requirements": form_requirements,
            "form_code": form_code,
            "form_contract_version": form_requirements.get("contract_version", ""),
            "form_context": {
                "project_name": project_name,
                "owner_unit": owner_unit,
                "construction_unit": construction_unit,
                "supervision_unit": supervision_unit,
                "inspector": inspector,
            },
        }
        record = WorkRecord(
            record_type=record_type,
            status=WorkRecordStatus.DRAFT.value,
            project_id=project_id,
            creator_id=user.id,
            section=resolved_section,
            location=resolved_location,
            work_content=resolved_content[:2000] or None,
            record_date=record_date,
            weather=str(form_fields.get("weather") or "")[:16] or None,
            worker_count=int(form_fields["worker_count"]) if str(form_fields.get("worker_count") or "").isdigit() else None,
            inspection_start_time=inspection_start,
            inspection_end_time=inspection_end,
            inspection_remark=problem_text[:2000] or None if record_type == "巡视" else None,
            station_project_name=project_name[:128] or None if record_type == "旁站" else None,
            station_content=resolved_content[:2000] or None if record_type == "旁站" else None,
            station_location=str(form_fields.get("section") or form_fields.get("station_part") or resolved_section or resolved_location or "")[:256] or None,
            station_process=str(form_fields.get("station_process") or "")[:256] or None,
            station_start_time=inspection_start,
            station_end_time=inspection_end,
            station_conclusion=str(
                selected_fields.get("conclusion") or selected_fields.get("problems") or ""
            )[:2000] or None,
            acceptance_result=str(form_fields.get("acceptance_result") or form_fields.get("supervision_conclusion") or form_fields.get("conclusion") or "")[:32] or None,
            acceptance_participants=str(form_fields.get("acceptance_participants") or form_fields.get("person") or "") or None,
            acceptance_basis=str(form_fields.get("basis") or ""),
            witness_material_name=str(form_fields.get("material_name") or form_fields.get("witness_material_name") or "")[:128] or None,
            witness_material_spec=str(form_fields.get("material_spec") or form_fields.get("witness_material_spec") or form_fields.get("spec") or "")[:256] or None,
            witness_quantity=str(form_fields.get("quantity") or form_fields.get("witness_quantity") or "")[:32],
            witness_unit=str(form_fields.get("unit") or form_fields.get("witness_unit") or "")[:16],
            witness_cert_no=str(form_fields.get("cert_no") or form_fields.get("witness_cert_no") or "")[:64],
            witness_accept_result=str(
                form_fields.get("acceptance_result") or form_fields.get("witness_accept_result") or form_fields.get("accept_result") or ""
            )[:16],
            problems=problem_text,
            treatment=str(form_fields.get("treatment") or form_fields.get("handling") or ""),
            remark=str(form_fields.get("remark") or "") or None,
            inspection_photos=urls if record_type != "见证" else None,
            witness_photos=urls if record_type == "见证" else None,
            content_json=content_json,
        )
        db.add(record)
        await db.flush()
        for media_id in event_media_ids:
            media = media_by_id[media_id]
            media.business_type = "work_record"
            media.business_id = record.id
        results.append({
            "event_id": event["id"],
            "record_id": record.id,
            "record_type": record.record_type,
            "record_date": record.record_date.isoformat() if record.record_date else None,
            "media_ids": event_media_ids,
        })

    result = {"plan_id": row.id, "revision": expected_revision, "created_count": len(results), "records": results}
    row.status = "executed"
    row.executed_revision = expected_revision
    row.execution_result_json = json.dumps(result, ensure_ascii=False)
    row.updated_at = datetime.now()
    # The caller owns the transaction so the formal rows, the review-plan
    # terminal state and AgentFlowInstance.COMMITTED commit as one atomic unit.
    return result
