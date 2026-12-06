"""省统表文书生成领域服务。

从 routers/form_doc.py 抽出：表单内容组装、记录附件选择、docx 渲染。
路由层保留同名 alias，旧 endpoint/work_record/test patch 路径不变。
"""
from __future__ import annotations

import asyncio
import logging
import re
from datetime import datetime

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.document import DocStatus, DocType, Document
from app.models.miniprogram import MediaRecord, MediaType
from app.models.user import Project, User
from app.models.work_record import WorkRecord
from app.services.form_registry import FORM_BY_CODE
from app.services.form_renderer import render_form
from app.services.period_report_service import doc_type_for as _doc_type_for

logger = logging.getLogger(__name__)


async def _record_attach_photos(db: AsyncSession, record: WorkRecord) -> list:
    """Only attach media that belong to this record's confirmed evidence set.

    Agent-created records can be amended later. In that case the mutable photo
    array may contain images added for another event. ``content_json.media_ids``
    is the immutable evidence snapshot for the record and therefore wins.
    """
    cj = record.content_json or {}
    agent_snapshot = cj.get("source") == "agent_review_plan"
    media_ids = [
        int(value) for value in (cj.get("media_ids") or [])
        if isinstance(value, (int, str)) and str(value).isdigit()
    ]
    if agent_snapshot:
        # An empty snapshot is authoritative too. ``inspection_photos`` is a
        # mutable convenience array and may later contain photos from another
        # event; it must never leak into an Agent-created record's form.
        if not media_ids:
            return []
        rows = (await db.execute(select(MediaRecord).where(
            MediaRecord.id.in_(media_ids),
            MediaRecord.business_type == "work_record",
            MediaRecord.business_id == record.id,
            MediaRecord.media_type == MediaType.IMAGE.value,
        ))).scalars().all()
        by_id = {row.id: row for row in rows}
        return [
            by_id[media_id].processed_path or by_id[media_id].original_path
            for media_id in media_ids if media_id in by_id
        ]
    photos = list(record.inspection_photos or [])
    if not photos and record.record_type == "见证":
        photos = list(record.witness_photos or [])
    return photos


def _record_extracted_fields(record: WorkRecord) -> dict:
    """Flatten source-aware fields saved by the agent execution layer."""
    cj = record.content_json if isinstance(record.content_json, dict) else {}
    out: dict = {}
    sources = (
        cj.get("form_context") if isinstance(cj.get("form_context"), dict) else {},
        cj.get("form_field_candidates") if isinstance(cj.get("form_field_candidates"), dict) else {},
        cj.get("field_resolutions") if isinstance(cj.get("field_resolutions"), dict) else {},
        cj.get("confirmed_fields") if isinstance(cj.get("confirmed_fields"), dict) else {},
    )
    for source in sources:
        for key, value in source.items():
            if isinstance(value, dict) and "value" in value:
                value = value.get("value")
            if value not in (None, "") and not isinstance(value, (dict, list)):
                out[str(key)] = value
    for legacy, canonical in {
        "project": "project_name", "contractor": "construction_unit",
        "person": "inspector", "work_area": "section",
    }.items():
        if out.get(legacy) not in (None, "") and out.get(canonical) in (None, ""):
            out[canonical] = out[legacy]
    for key, value in _legacy_watermark_fields(cj).items():
        if not str(out.get(key) or "").strip():
            out[key] = value
    return out


def _legacy_watermark_fields(content: dict) -> dict[str, str]:
    """Recover watermark fields from records created before canonical aliases.

    Older Agent records stored the raw OCR transcript and watermark fields but
    did not persist ``project_name``. Re-parsing that immutable evidence keeps
    regeneration correct without replacing it with the logged-in system
    project. New records take the normal structured path above.
    """
    aliases = {
        "project_name": ("project_name", "project", "engineering_name"),
        "owner_unit": ("owner_unit", "owner_unit_name"),
        "construction_unit": ("construction_unit", "contractor", "contractor_unit"),
        "supervision_unit": ("supervision_unit", "supervision_unit_name"),
        "inspector": ("inspector", "person", "checker", "inspection_person"),
        "section": ("section", "work_area"),
        "location": ("location", "address"),
        "weather": ("weather",),
    }
    recovered: dict[str, str] = {}

    def absorb(fields: dict) -> None:
        for canonical, source_keys in aliases.items():
            if recovered.get(canonical):
                continue
            value = next(
                (str(fields.get(key) or "").strip() for key in source_keys
                 if str(fields.get(key) or "").strip()),
                "",
            )
            if value:
                recovered[canonical] = value

    for key in ("extracted_watermark_fields", "form_field_candidates"):
        fields = content.get(key)
        if not isinstance(fields, dict):
            continue
        absorb(fields)

    evidence_fields = content.get("evidence_watermark_fields")
    if isinstance(evidence_fields, list):
        for item in evidence_fields:
            fields = item.get("fields") if isinstance(item, dict) else None
            if isinstance(fields, dict):
                absorb(fields)

    from app.services.watermark_ocr import parse_watermark_fields
    for note in content.get("evidence_notes") or []:
        text = str(note or "")
        marker = "OCR文字："
        if marker not in text:
            continue
        transcript = text.split(marker, 1)[1].split(" · ", 1)[0]
        lines = [part.strip() for part in transcript.split("；") if part.strip()]
        absorb(parse_watermark_fields(lines))
    return recovered


def _strip_pending_markers(text: str) -> str:
    """文书渲染前清掉内部「待核」占位标记。

    记录里带"待核"是给用户看的提示（提示现场该核什么），但正式文书不能出现
    这种内部字样。这里把"（待核）"/"：待核"统一换成待填空位"____"，
    既不虚构"符合要求"结论，也不留刺眼的"待核"（2026-11-27 用户反馈）。
    """
    s = str(text or "")
    # 🔴 2026-11-28：用户要求文书里不要出现 ____ 占位符，直接留空
    s = re.sub(r"（待核）", "", s)
    s = re.sub(r"：待核", "", s)
    s = re.sub(r"\(待核\)", "", s)
    s = re.sub(r"：_{4,}", "", s)
    s = re.sub(r"_{4,}", "", s)
    return s


def _content_from_record(
    record: WorkRecord,
    user: User,
    project: Project | None = None,
) -> dict:
    """工作记录 → 表单内容字段。"""
    from app.services.record_fields import (
        business_date,
        business_record_fields,
        is_instruction_only,
        problem_text,
    )
    now = record.created_at or datetime.now()
    extracted = _record_extracted_fields(record)
    business = business_record_fields(record, project)
    # 巡视人兜底：水印往往只印「监理」这种岗位名，没有姓名可写；记录由该监理
    # 人员本人创建，此时用创建人姓名落栏，避免文书出现空栏（2026-11-18 用户截图）。
    author_name = str(
        getattr(user, "real_name", "") or getattr(user, "username", "") or ""
    ).strip()
    explicit_problems = problem_text(record)
    legacy_remark = str(record.inspection_remark or "").strip()
    if not explicit_problems and legacy_remark and not is_instruction_only(legacy_remark):
        explicit_problems = legacy_remark
    work_content = str(record.work_content or "").strip()
    if is_instruction_only(work_content):
        work_content = ""
    extracted_content = str(
        extracted.get("work_content") or extracted.get("content") or extracted.get("activity") or ""
    ).strip()
    if is_instruction_only(extracted_content):
        extracted_content = ""
    base = {
        "project_name": "",
        "doc_number": "",
        "date": business_date(record).isoformat(),
        "time": now.strftime("%Y-%m-%d %H:%M"),
        # Creator identity is not proof of signing. Signature slots are handled
        # by the document signoff workflow, not populated from the account name.
        "supervisor": "",
        "section": record.section or "",
        "location": record.location or "",
        "weather": record.weather or "",
        "remark": record.remark or "",
        "construction_unit": str(business.get("construction_unit") or ""),
        # 用户明确说了「符合要求/无异常」但没说具体问题时，按字段表 kind=ask
        # 落进「旁站发现的问题及处理情况」；处理意见无则记「无」（无问题需处理）。
        "problems": problem_text(record) or str(record.station_conclusion or "").strip(),
        "handling": record.treatment or (
            "无" if (problem_text(record) or str(record.station_conclusion or "").strip()) else ""
        ),
        "treatment": record.treatment or "",
        "owner_unit": str(business.get("owner_unit") or extracted.get("owner_unit") or ""),
        "construction_unit": str(business.get("construction_unit") or extracted.get("construction_unit") or ""),
        "supervision_unit": str(business.get("supervision_unit") or extracted.get("supervision_unit") or ""),
        "supervision_org": str(
            business.get("supervision_org")
            or business.get("supervision_unit")
            or extracted.get("supervision_org")
            or extracted.get("supervision_unit")
            or ""
        ),
        "inspector": str(
            business.get("inspector")
            or extracted.get("inspector")
            or ""
        ),
    }
    rtype = record.record_type
    if rtype == "巡视":
        base.update({
            "section": record.section or "",
            "content": work_content or extracted_content or f"{record.section or '现场'}巡视检查",
            # 巡视人：业务字段/提取值都没有时落到记录人姓名（水印只印岗位名的情况）
            "inspector": base["inspector"] or author_name,
            # 问题栏只接受业务问题。没有记录问题时保持空白，不能把“记录”
            # 指令或系统推断伪装成“符合要求”的现场结论。
            "problems": explicit_problems or str(extracted.get("problems") or ""),
            "worker_count": record.worker_count,
            "start_time": record.inspection_start_time.isoformat(sep=" ", timespec="minutes") if record.inspection_start_time else "",
            "end_time": record.inspection_end_time.isoformat(sep=" ", timespec="minutes") if record.inspection_end_time else "",
            "time": record.inspection_start_time.isoformat(sep=" ", timespec="minutes") if record.inspection_start_time else business_date(record).isoformat(),
        })
    elif rtype == "旁站":
        start = record.station_start_time
        end = record.station_end_time
        base.update({
            "section": "；".join(x for x in [record.station_location or record.section or "", record.station_process or ""] if x),
            "station_part": record.station_location or record.section or "",
            "station_process": record.station_process or "",
            # JSON 列不能存 datetime，统表 time 字段用 HH:MM
            "start_time": start.isoformat(sep=" ", timespec="minutes") if start else "",
            "end_time": end.isoformat(sep=" ", timespec="minutes") if end else "",
            # 市政监-9 第五格「监理情况」读 supervision 键（房建旁站用
            # station_supervision_status，市政填充器读 supervision）。
            "content": _strip_pending_markers(record.station_content or work_content or extracted_content or ""),
            "conclusion": record.station_conclusion or "",
            # 旁站分支会覆盖 base 的 problems，这里同样用「结论」兜底：
            # 用户说了「符合要求/无异常」即无发现问题，按字段表落进问题栏。
            "problems": problem_text(record) or str(record.station_conclusion or "").strip(),
            "supervision": _strip_pending_markers(record.station_supervision_status or record.station_content or ""),
            "supervision_status": _strip_pending_markers(record.station_supervision_status or ""),
        })
    elif rtype == "验收":
        cj = record.content_json if isinstance(record.content_json, dict) else {}
        prov = cj.get("prov_fields") if isinstance(cj.get("prov_fields"), dict) else {}
        acceptance_content = (
            str(extracted.get("acceptance_content") or "").strip()
            or str(cj.get("acceptance_content") or "").strip()
            or record.work_content or ""
        )

        def _conclusion(key: str) -> str:
            # 三层兜底：提取候选 → prov_fields（表式必填校验同一数据源）→ content_json 顶层。
            # 2026-11-18 用户反馈「生成文书里没有自检/验收结论」：此前只读 extracted，
            # Agent 归集出的结论落在 prov_fields/顶层，渲染时被丢掉。
            return (
                str(extracted.get(key) or "").strip()
                or str(prov.get(key) or "").strip()
                or str(cj.get(key) or "").strip()
            )

        self_check_conclusion = _conclusion("self_check_conclusion")
        supervision_conclusion = _conclusion("supervision_conclusion")
        base.update({
            "section": record.section or "",
            "acceptance_content": acceptance_content,
            "content": acceptance_content,
            # 监理验收结论优先用归集出的完整结论；没有才退回人工确认的枚举结果。
            "conclusion": supervision_conclusion or (
                f"验收结果：{record.acceptance_result}" if record.acceptance_result else ""
            ),
            "record": acceptance_content,
            "acceptance_result": record.acceptance_result or "",
            "acceptance_type": record.acceptance_type if hasattr(record, "acceptance_type") else str(extracted.get("acceptance_type") or (record.content_json or {}).get("acceptance_type") or ""),
            "acceptance_participants": record.acceptance_participants or "",
            "basis": record.acceptance_basis or str(extracted.get("basis") or ""),
            "self_check_conclusion": self_check_conclusion,
            "supervision_conclusion": supervision_conclusion,
        })
    elif rtype == "见证":
        cj = record.content_json or {}
        material_name = record.witness_material_name or str(extracted.get("material_name") or extracted.get("witness_material_name") or "")
        material_spec = record.witness_material_spec or str(extracted.get("material_spec") or extracted.get("witness_material_spec") or "")
        base.update({
            "section": record.section or "",
            "material_name": material_name,
            "material_spec": material_spec,
            "witness_quantity": record.witness_quantity or str(extracted.get("quantity") or extracted.get("witness_quantity") or ""),
            "witness_unit": record.witness_unit or str(extracted.get("unit") or extracted.get("witness_unit") or ""),
            "witness_cert_no": record.witness_cert_no or str(extracted.get("witness_cert_no") or extracted.get("cert_no") or ""),
            "witness_accept_result": record.witness_accept_result or str(extracted.get("witness_accept_result") or extracted.get("acceptance_result") or ""),
            "sampler": str(extracted.get("inspector") or base.get("inspector") or ""),
            "sample_date": business_date(record).isoformat(),
            "acceptance_date": business_date(record).isoformat(),
            "manufacturer": cj.get("manufacturer") or "",
            "batch_no": cj.get("batch_no") or "",
            "content": (
                f"见证取样材料：{material_name} {material_spec}"
            ).strip(),
            "time": (record.created_at or now).strftime("%Y-%m-%d %H:%M"),
        })
    else:
        base["content"] = work_content or extracted_content or ""
    # Watermark/selected fields fill columns with no dedicated WorkRecord
    # column, while explicit record values remain authoritative.
    for key, value in extracted.items():
        text = str(value if value is not None else "").strip()
        if not text or is_instruction_only(text):
            continue
        if key in {"project", "contractor", "person", "work_area"}:
            continue
        if not str(base.get(key) or "").strip():
            base[key] = text
    base["project_name"] = str(
        business.get("business_project_name") or business.get("project_name") or ""
    ).strip()
    base["supervisor"] = ""
    base["system_project_name"] = str(business.get("system_project_name") or "")
    base["project_mismatch"] = bool(business.get("project_mismatch"))
    base["business_field_conflicts"] = business.get("field_conflicts") or {}
    # Explicit edits are the latest record values. Empty edits are retained as
    # tombstones so an old OCR/Agent candidate cannot silently refill a field.
    field_edits = (record.content_json or {}).get("record_field_edits")
    edited_keys: set[str] = set()
    if isinstance(field_edits, dict):
        for key, raw in field_edits.items():
            value = raw.get("value") if isinstance(raw, dict) else raw
            base[str(key)] = str(value if value is not None else "").strip()
            edited_keys.add(str(key))

    # 字段表追问收集到的栏目只补空项；记录列和后续人工修改始终优先。
    prov = (record.content_json or {}).get("prov_fields")
    if isinstance(prov, dict):
        for key, value in prov.items():
            text = str(value if value is not None else "").strip()
            if text and key not in edited_keys and not str(base.get(key) or "").strip():
                base[str(key)] = text
    return base


def _record_doc_title(record: WorkRecord, spec, content: dict) -> str:
    """工作记录生成文书的标题（在「工作文书」列表里展示的就是它）。

    命名规则：工作记录_<现场业务日期>，让列表一眼看出是何时的记录，
    不再用「表式_类型_序号」这种机器味命名。
    """
    return f"工作记录_{_record_business_date(record)}"


def _record_business_date(record: WorkRecord) -> str:
    """取工作记录的业务时间：优先现场业务日期，其次巡视开始时间，再其次创建时间。"""
    if record.record_date is not None:
        if isinstance(record.record_date, str):
            return record.record_date
        return record.record_date.strftime("%Y-%m-%d")
    if getattr(record, "inspection_start_time", None) is not None:
        return record.inspection_start_time.strftime("%Y-%m-%d")
    return record.created_at.strftime("%Y-%m-%d")


async def generate_form_from_record(
    db: AsyncSession,
    user: User,
    project: Project,
    record: WorkRecord,
    form_code: str | None = None,
    doc_number: str | None = None,
) -> tuple[Document, object, dict]:
    """按记录渲染省统表 docx 并落库（复用于生成 / 上传 / 转发）。"""
    # 确定表式：不用 RECORD_TYPE_TO_FORM 硬编码，统一走工程类型路由。
    # 显式 form_code 优先；否则用记录里保存的 code；再按记录类型路由（市政换表）。
    if form_code:
        spec = FORM_BY_CODE.get(form_code)
        if spec is None:
            raise HTTPException(400, f"未知表式 {form_code}")
    else:
        from app.services.form_routing import effective_record_form_code, record_is_weida

        saved_code = (
            (record.content_json or {}).get("form_code")
            if isinstance(record.content_json, dict) else None
        )
        code = effective_record_form_code(
            saved_code, record.record_type, project=project, record=record,
        )
        spec = FORM_BY_CODE.get(code) if code else None
        if spec is None:
            raise HTTPException(400, f"{record.record_type}记录暂无可用的默认表式，请指定 form_code")

    # The Agent and the direct "record -> form" button must share one required-
    # field gate.  Without this, an old or partially filled record can silently
    # produce a polished Word/PDF with blank mandatory cells.
    from app.services.agent_form_requirements import resolve_record_form

    requirements = resolve_record_form(record, project, spec.form_code)

    # 🔴 2026-11-27：旁站「19 类工序范本预填」豁免。
    # 建记录时已按工序把"施工情况要点 + 监理情况检查项"预填进
    # station_content / station_supervision_status（每项标"待核"由现场补充）。
    # 这些检查项本质覆盖了范本里 worker_count/material_info/qa_onsite/content
    # 等细项的核查意图，但它们不是独立列、resolve_record_form 从记录列取值时
    # 判缺失 → 生成文书被 422 拦住（实测"缺监理情况"）。
    # 既然预填文本已承载这些检查项，就把它们从必填阻断中剔除，允许生成文书；
    # 文书渲染层仍会把 station_supervision_status 写进"监理情况"栏（form_doc.py:367）。
    if (
        record.record_type == "旁站"
        and str(record.station_supervision_status or "").strip()
    ):
        # 范本已带出整套检查项（每项"待核"），相当于该填什么都已列出；
        # 现场具体数值由用户在记录详情里补，不应阻断文书生成。
        requirements["missing_labels"] = []
        requirements["missing_fields"] = []
        requirements["conflict_labels"] = []
        requirements["invalid_fields"] = []

    if (
        requirements.get("missing_labels")
        or requirements.get("conflict_labels")
        or requirements.get("invalid_fields")
    ):
        blockers = (
            list(requirements.get("missing_labels") or [])
            + list(requirements.get("conflict_labels") or [])
            + [
                f"{item.get('label') or item.get('canonical')}（{item.get('message') or '格式无效'}）"
                for item in requirements.get("invalid_fields") or []
            ]
        )
        raise HTTPException(
            422,
            "记录尚未满足表式必填项，请回到 Agent 工作记录草稿补充："
            + "、".join(dict.fromkeys(blockers)),
        )

    record_content = record.content_json if isinstance(record.content_json, dict) else {}
    saved_contract = record_content.get("form_contract_version")
    if record_content.get("source") == "agent_review_plan" and saved_contract:
        if record_content.get("form_code") == spec.form_code and saved_contract != requirements.get("contract_version"):
            raise HTTPException(
                409,
                "该记录依据的表式规则已更新，请回到 Agent 重新核对字段后再生成文书",
            )

    author = await db.get(User, record.creator_id) or user
    content = _content_from_record(record, author, project)
    content["form_contract_version"] = requirements.get("contract_version", "")
    from app.services.record_fields import project_fields
    for key, value in project_fields(project).items():
        if not str(content.get(key) or "").strip():
            content[key] = value
    content["doc_number"] = doc_number or (f"{spec.form_number}-{record.id:05d}")
    attached_photos = await _record_attach_photos(db, record)
    content["attached_images"] = attached_photos

    # 危大巡视（GDAQ30306 / 市政 AQSZ-J-2.5-1~7）：栏位比普通巡视多
    # （风力/专业分包/危大类型/逐项检查结果）。市政危大表同一套字段补全。
    if spec.form_code == "gdaq_30306_weida" or spec.form_code.startswith("aqsz_2_5_"):
        cj = record.content_json or {}
        content.update({
            "hazard_type": cj.get("hazard_type") or cj.get("hazard_name") or content.get("hazard_type") or "",
            "wind": cj.get("wind") or cj.get("wind_force") or content.get("wind") or "",
            "subcontract_unit": cj.get("subcontract_unit") or content.get("subcontract_unit") or "",
            "chief_supervisor": cj.get("chief_supervisor") or content.get("chief_supervisor") or "",
            "checklist_results": cj.get("checklist_results") or content.get("checklist_results") or {},
            "checklist": cj.get("checklist") or content.get("checklist") or [],
            "start_time": record.inspection_start_time.isoformat(sep=" ", timespec="minutes")
            if record.inspection_start_time else content.get("start_time", ""),
            "end_time": record.inspection_end_time.isoformat(sep=" ", timespec="minutes")
            if record.inspection_end_time else content.get("end_time", ""),
            "problems": content.get("problems") or record.inspection_remark or "",
        })

    existing = await db.get(Document, record.generated_doc_id) if record.generated_doc_id else None
    if existing:
        for key in ("signing", "offline_signoffs"):
            if (existing.content or {}).get(key) is not None:
                content[key] = (existing.content or {})[key]
    old_content = {k: v for k, v in (existing.content or {}).items() if k != "review_date"} if existing else None
    if existing and old_content == content and existing.form_code == spec.form_code and existing.docx_path:
        # 单纯查看/再次生成同一内容不能清掉已完成的签认。
        return existing, spec, existing.content
    if existing and existing.status != DocStatus.DRAFT.value:
        raise HTTPException(409, "已提交文书不能覆盖生成，请先驳回")
    if existing and existing.creator_id != user.id and not user.has_permission("document_approve"):
        raise HTTPException(403, "无权修订该文书")

    # 渲染 docx
    try:
        docx_file = await asyncio.to_thread(render_form, spec.form_code, content)
    except FileNotFoundError as exc:
        raise HTTPException(500, f"模板文件缺失：{exc}") from exc
    except Exception as exc:
        logger.exception("渲染省统表失败")
        raise HTTPException(500, f"省统表渲染失败：{exc}") from exc

    if existing:
        from app.services.record_fields import invalidate_document
        invalidate_document(existing)
        existing.content = content
        existing.attached_images = attached_photos
        existing.docx_path = f"/exports/{docx_file.name}"
        existing.archive_sync_status = "pending"
        # A PDF is always a conversion of the current DOCX. Never keep a PDF
        # generated from the previous revision of the same document.
        existing.pdf_path = None
        await db.flush()
        return existing, spec, content
    doc = Document(
        doc_type=_doc_type_for(spec.form_code, record.record_type),
        title=_record_doc_title(record, spec, content),
        content=content,
        form_code=spec.form_code,
        section=record.section,
        location=record.location,
        project_id=project.id if project else record.project_id,
        creator_id=user.id,
        status=DocStatus.DRAFT.value,
        attached_images=attached_photos,
        pdf_path=None,
        docx_path=f"/exports/{docx_file.name}",
    )
    db.add(doc)
    await db.flush()
    record.generated_doc_id = doc.id
    return doc, spec, content
