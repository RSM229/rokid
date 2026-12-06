"""隐患整改通知单领域服务。

从 routers/hazard.py 抽出，避免 services 反向依赖 routers。
路由层只保留参数校验/依赖注入 wrapper；Agent 工具直接调用本服务。
"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.document import Document, DocStatus, DocType
from app.models.hazard import Hazard, HazardStatus
from app.models.rectification import RectificationRecord
from app.models.security_audit import SecurityAudit
from app.models.user import Project, User
from app.services.form_contracts import contract_for
from app.services.form_registry import FORM_BY_CODE
from app.services.form_renderer import render_form
from app.services.hazard_stages import chain_stage


async def create_rectification_doc(
    db: AsyncSession,
    *,
    hazard_id: int,
    project_id: int | None,
    user: User,
    deadline: str | None = None,
) -> dict:
    """根据隐患自动生成安全隐患整改通知单；行为与旧路由函数保持一致。"""
    if project_id is None:
        raise HTTPException(status_code=400, detail="请先选择或绑定项目")
    result = await db.execute(
        select(Hazard).where(Hazard.id == hazard_id, Hazard.project_id == project_id)
    )
    hazard = result.scalar_one_or_none()
    if not hazard:
        raise HTTPException(status_code=404, detail="隐患记录不存在")
    if hazard.rectification_doc_id:
        existing_doc = await db.get(Document, hazard.rectification_doc_id)
        if existing_doc:
            return {
                "doc_id": existing_doc.id,
                "hazard_id": hazard_id,
                "doc_status": existing_doc.status,
                "hazard_status": hazard.status,
                "idempotent_replay": True,
            }
    parsed_deadline = None
    if deadline:
        try:
            parsed_deadline = datetime.fromisoformat(deadline)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="整改期限格式无效") from exc

    regulation_refs: list[str] = []
    matched_regulations: list[dict] = []
    if hazard.matched_regulations_json:
        try:
            matched_regulations = json.loads(hazard.matched_regulations_json)
            for reg in matched_regulations:
                title = reg.get("title", "")
                snippet = reg.get("content_snippet", "")
                if title:
                    regulation_refs.append(f"{title}：{snippet}" if snippet else title)
        except (ValueError, TypeError):
            pass

    project = await db.get(Project, hazard.project_id)
    form_code = "gdaq_30308_yinhuan"
    project_name = project.name if project else ""
    construction_unit = getattr(project, "construction_unit", None) or "" if project else ""
    supervision_org = getattr(project, "supervision_org", None) or "" if project else ""
    problem_text = "；".join(x for x in [hazard.top1_risk or "", "；".join(hazard.evidence or [])] if x)
    requirement = "；".join(hazard.recheck_suggestion or []) or "请立即组织整改，并在完成后提交整改回复申请复查"
    content = {
        "project_name": project.name if project else "",
        "construction_unit": getattr(project, "construction_unit", None) or "",
        "supervision_org": getattr(project, "supervision_org", None) or "",
        "doc_number": f"GDAQ30308-{hazard_id:06d}",
        "date": datetime.now().strftime("%Y-%m-%d"),
        "hazard_id": hazard_id,
        "form_code": form_code,
        "form_contract_version": contract_for(form_code)["version"],
        "field_sources": {
            "project_name": "project", "construction_unit": "project",
            "supervision_org": "project", "date": "system_date",
            "to_unit": "project", "subject": "hazard", "part": "hazard",
            "problems": "hazard", "requirement": "hazard_recheck_suggestion",
            "deadline": "user_or_unset", "reply_requirement": "workflow_default",
            "receipt_date": "pending_actual_receipt",
        },
        "hazard_description": hazard.top1_risk or "",
        "content": hazard.top1_risk or "",
        "subject": f"安全隐患整改（{hazard.top1_risk or hazard_id}）",
        "to_unit": construction_unit,
        "cc_unit": "",
        "part": f"{hazard.section or ''} {hazard.location or ''}".strip(),
        "problems": problem_text,
        "requirement": requirement,
        "reply_requirement": "整改完成后提交整改回复，并申请监理复查",
        "penalty_basis": "",
        "receipt_date": "",
        "evidence": hazard.evidence or [],
        "recheck_suggestion": hazard.recheck_suggestion or [],
        "section": hazard.section or "",
        "location": hazard.location or "",
        "image_path": hazard.image_path or "",
        "supervisor": user.real_name,
        "supervisor_level": user.supervisor_level or "",
        "deadline": deadline or "",
        "regulation_refs": regulation_refs,
        "matched_regulations": matched_regulations,
    }

    doc = Document(
        doc_type=DocType.RECTIFICATION.value,
        title=f"安全隐患整改通知单_{hazard.top1_risk or hazard_id}",
        content=content,
        section=hazard.section,
        location=hazard.location,
        project_id=hazard.project_id,
        creator_id=user.id,
        status=DocStatus.DRAFT.value,
        attached_images=[hazard.image_path] if hazard.image_path else [],
        form_code=form_code,
    )
    db.add(doc)
    await db.flush()

    hazard.status = HazardStatus.NOTIFIED.value
    hazard.rectification_doc_id = doc.id
    hazard.rectify_doc_id = doc.id

    rect = RectificationRecord(
        hazard_id=hazard_id,
        notice_doc_id=doc.id,
        deadline=parsed_deadline,
    )
    db.add(rect)
    db.add(SecurityAudit(
        user_id=user.id,
        username=user.username,
        action="hazard_rectification_doc_create",
        detail=json.dumps({"hazard_id": hazard_id, "doc_id": doc.id, "form_code": form_code}, ensure_ascii=False),
    ))
    await db.commit()
    await db.refresh(doc)
    from app.services.project_archive import sync_document_to_project_archive

    await sync_document_to_project_archive(db, doc, user)
    await db.commit()

    return {
        "doc_id": doc.id,
        "hazard_id": hazard_id,
        "doc_status": doc.status,
        "hazard_status": hazard.status,
    }


async def recheck_hazard(
    db: AsyncSession,
    *,
    hazard_id: int,
    project_id: int | None,
    user: User,
    passed: bool,
    remark: str | None = None,
) -> dict:
    """语音复查：确认合格/驳回整改，形成闭环。"""
    if project_id is None:
        raise HTTPException(status_code=400, detail="请先选择或绑定项目")
    result = await db.execute(
        select(Hazard).where(Hazard.id == hazard_id, Hazard.project_id == project_id)
    )
    hazard = result.scalar_one_or_none()
    if not hazard:
        raise HTTPException(status_code=404, detail="隐患记录不存在")

    if (
        (passed and hazard.status == HazardStatus.CLOSED.value)
        or (not passed and hazard.status == HazardStatus.REJECTED.value)
    ):
        return {
            "hazard_id": hazard_id,
            "status": hazard.status,
            "passed": passed,
            "idempotent_replay": True,
        }
    if hazard.status != HazardStatus.RECHECK_PENDING.value:
        raise HTTPException(status_code=409, detail="仅待复查隐患可以执行复查")

    rect_result = await db.execute(
        select(RectificationRecord).where(RectificationRecord.hazard_id == hazard_id)
    )
    rect = rect_result.scalars().first()
    if not rect or not rect.rectified_at or not (rect.rectification_image_path or hazard.rectification_image_path):
        raise HTTPException(status_code=409, detail="尚未提交整改完成时间和整改影像，不能复查")

    if passed:
        hazard.status = HazardStatus.CLOSED.value
    else:
        hazard.status = HazardStatus.REJECTED.value

    rect.recheck_passed = passed
    rect.recheck_remark = remark
    rect.recheck_at = datetime.now()

    await db.commit()

    try:
        from app.services.notification import broadcast_to_project, push_realtime

        reporter_result = await db.execute(
            select(User).where(User.id == hazard.reporter_id)
        )
        reporter = reporter_result.scalar_one_or_none()
        if reporter:
            await push_realtime(
                user_id=reporter.id,
                event_type="hazard_rechecked",
                data={"hazard_id": hazard_id, "status": hazard.status, "passed": passed},
            )
        await broadcast_to_project(
            project_id=project_id,
            event_type="hazard_status_changed",
            data={"hazard_id": hazard_id, "status": hazard.status, "event": "rechecked", "passed": passed},
        )
    except Exception:
        pass

    return {"hazard_id": hazard_id, "status": hazard.status, "passed": passed}


async def create_reply_doc(
    db: AsyncSession,
    *,
    hazard_id: int,
    project_id: int | None,
    user: User,
    rectify_desc: str | None = None,
    rechecker: str | None = None,
) -> dict:
    """由隐患生成安全隐患整改通知回复 GDAQ30309（三表联动第三步）。"""
    if project_id is None:
        raise HTTPException(status_code=400, detail="请先选择或绑定项目")
    result = await db.execute(
        select(Hazard).where(Hazard.id == hazard_id, Hazard.project_id == project_id)
    )
    hazard = result.scalar_one_or_none()
    if not hazard:
        raise HTTPException(status_code=404, detail="隐患记录不存在")
    if hazard.reply_doc_id:
        existing_doc = await db.get(Document, hazard.reply_doc_id)
        if existing_doc:
            return {
                "doc_id": existing_doc.id,
                "hazard_id": hazard_id,
                "form_code": existing_doc.form_code,
                "doc_status": existing_doc.status,
                "hazard_status": hazard.status,
                "idempotent_replay": True,
            }

    if not (hazard.rectification_doc_id or hazard.rectify_doc_id):
        raise HTTPException(status_code=409, detail="请先生成安全隐患整改通知单")

    project = await db.get(Project, project_id)
    rect_result = await db.execute(
        select(RectificationRecord).where(RectificationRecord.hazard_id == hazard_id)
    )
    rect = rect_result.scalars().first()
    if not rect or not rect.rectified_at or not (rect.rectification_image_path or hazard.rectification_image_path):
        raise HTTPException(status_code=409, detail="请先提交整改完成时间和整改影像，再生成整改回复单")

    rectify_desc = rectify_desc or ""
    if not rectify_desc:
        rectify_desc = f"施工单位已于 {rect.rectified_at:%Y年%m月%d日} 完成整改并提交整改影像"
    recheck_conclusion = ""
    if rect and rect.recheck_passed is not None:
        recheck_conclusion = "合格" if rect.recheck_passed else "不合格"
    recheck_date = rect.recheck_at.strftime("%Y-%m-%d") if rect and rect.recheck_at else ""
    rechecker = (rechecker or "") if rect and rect.recheck_at else ""

    notice_doc = await db.get(Document, hazard.rectification_doc_id or hazard.rectify_doc_id)
    notice_content = notice_doc.content if notice_doc and isinstance(notice_doc.content, dict) else {}
    content_text = (
        f"隐患描述：{hazard.top1_risk or ''}\n"
        f"整改完成情况：{rectify_desc}\n"
        f"复查结论：{recheck_conclusion or '待复查'}\n"
        f"复查人：{rechecker}"
    )
    content = {
        "project_name": project.name if project else "",
        "doc_number": f"GDAQ30309-{hazard_id:05d}",
        "date": datetime.now().strftime("%Y-%m-%d"),
        "reply_date": datetime.now().strftime("%Y-%m-%d"),
        "hazard_id": hazard_id,
        "to_unit": getattr(project, "supervision_org", None) or "",
        "notice_number": notice_content.get("doc_number") or notice_content.get("document_number") or notice_content.get("notice_number") or "",
        "notice_date": notice_content.get("date") or notice_content.get("notice_date") or "",
        "part": f"{hazard.section or ''} {hazard.location or ''}".strip(),
        "hazard_desc": hazard.top1_risk or "",
        "rectify_desc": rectify_desc,
        "rectify_image": hazard.rectification_image_path or "",
        "finish_date": rect.rectified_at.strftime("%Y-%m-%d") if rect and rect.rectified_at else "",
        "construction_unit": getattr(project, "construction_unit", None) or "",
        "contractor_manager": "",
        "supervision_opinion": "",
        "supervision_org": getattr(project, "supervision_org", None) or "",
        "supervision_engineer": "",
        "review_date": "",
        "recheck_date": recheck_date,
        "recheck_conclusion": recheck_conclusion,
        "recheck_remark": rect.recheck_remark if rect else "",
        "rechecker": rechecker,
        "form_contract_version": contract_for("gdaq_30309_huifu")["version"],
        "field_sources": {
            "reply_date": "system_date", "to_unit": "project",
            "notice_number": "rectification_notice_or_unset", "notice_date": "rectification_notice_or_unset",
            "part": "hazard", "hazard_desc": "hazard",
            "rectify_desc": "rectification_record_or_user",
            "rectify_image": "rectification_record", "recheck_date": "rectification_record",
            "recheck_conclusion": "rectification_record", "recheck_remark": "rectification_record",
            "rechecker": "actual_recheck_user_or_unset",
            "contractor_manager": "user_confirmation_required",
            "supervision_opinion": "user_confirmation_required",
            "supervision_engineer": "user_confirmation_required",
            "review_date": "user_confirmation_required",
        },
        "content": content_text,
        "problems": hazard.top1_risk or "",
    }

    missing = [name for key, name in (
        ("notice_number", "整改通知编号"), ("notice_date", "整改通知日期"),
        ("construction_unit", "施工单位（项目部）"),
    ) if not content.get(key)]
    if missing:
        raise HTTPException(status_code=409, detail="生成整改回复单前还需补充：" + "、".join(missing))

    spec = FORM_BY_CODE["gdaq_30309_huifu"]
    doc = Document(
        doc_type=DocType.RECTIFY_REPLY.value,
        title=f"安全隐患整改回复单_{hazard.top1_risk or hazard_id}",
        content=content,
        form_code=spec.form_code,
        section=hazard.section,
        location=hazard.location,
        project_id=hazard.project_id,
        creator_id=user.id,
        status=DocStatus.DRAFT.value,
        attached_images=[hazard.rectification_image_path] if hazard.rectification_image_path else [],
    )
    db.add(doc)
    await db.flush()

    try:
        docx_file = await asyncio.to_thread(render_form, spec.form_code, content)
    except Exception as exc:
        await db.rollback()
        raise HTTPException(status_code=500, detail=f"整改回复单渲染失败：{exc}") from exc
    doc.docx_path = f"/exports/{docx_file.name}"
    doc.pdf_path = None

    hazard.reply_doc_id = doc.id
    await db.commit()
    await db.refresh(doc)
    from app.services.project_archive import sync_document_to_project_archive

    await sync_document_to_project_archive(db, doc, user)
    await db.commit()

    return {
        "doc_id": doc.id,
        "hazard_id": hazard_id,
        "form_code": spec.form_code,
        "doc_status": doc.status,
        "hazard_status": hazard.status,
        "chain_stage": chain_stage(hazard),
        "docx_url": doc.docx_path,
    }
