"""隐患整改通知单领域服务。

从 routers/hazard.py 抽出，避免 services 反向依赖 routers。
路由层只保留参数校验/依赖注入 wrapper；Agent 工具直接调用本服务。
"""
from __future__ import annotations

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
