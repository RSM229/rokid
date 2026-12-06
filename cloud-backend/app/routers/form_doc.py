"""省统表文书路由。

- GET  /api/form-docs/forms           可生成的表式清单（按分类）
- GET  /api/form-docs/record/{id}/forms  某条工作记录可生成的表式
- POST /api/form-docs/generate         把一条工作记录渲染为省统表 docx 文书
- POST /api/form-docs/aggregate        按 日/周/月 汇总生成 监理日志/周报/月报
- POST /api/form-docs/{doc_id}/export  导出 docx / pdf
"""
from __future__ import annotations

import asyncio
import logging
import re
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db import get_db
from app.models.document import DocStatus, DocType, Document
from app.models.hazard import Hazard
from app.models.miniprogram import MediaRecord, MediaType
from app.models.rectification import RectificationRecord
from app.models.user import Project, User
from app.models.work_record import WorkRecord
from app.routers.auth import (
    get_current_user,
    require_permission,
    require_project_id,
    project_scope_id,
)
from app.services.form_registry import FORMS, FORM_BY_CODE, form_groups
from app.services.form_renderer import docx_to_pdf, render_form
from app.services.form_routing import (
    extra_record_forms,
    is_municipal,
    municipal_weida_code,
    record_is_weida,
)
from app.services.project_archive import sync_document_to_project_archive
from app.services.period_report_service import (
    doc_type_for as _doc_type_for,
    generate_aggregate_doc,
)

logger = logging.getLogger(__name__)

from app.services.form_doc_service import (
    _content_from_record,
    _record_attach_photos,
    _record_business_date,
    _record_doc_title,
    generate_form_from_record,
)

router = APIRouter()

# 记录类型 -> 默认表式 code
RECORD_TYPE_TO_FORM = {
    "巡视": "gd_b_214_xunshi",
    "旁站": "gd_b_212_pangzhan",
    "验收": "acceptance_record",   # 独立业务验收记录
    "见证": "witness_record",      # 见证取样记录：独立业务 schema，不借用材料台账
    "起重机械安拆检查": "gdaq_30305_qizhong",
}
# 见证类缺少独立模板 → 允许指定其他表式；默认给出可选项
RECORD_TYPE_EXTRA_FORMS = {
    "巡视": ["gd_b_214_xunshi", "gdaq_30306_weida", "gd_b_215_tongzhi"],
    "验收": ["acceptance_record"],
    "见证": ["witness_record"],
    # GDAQ30305 has a dedicated equipment-inspection contract and must not be
    # generated from a generic station WorkRecord until its business route is wired.
    "旁站": ["gd_b_212_pangzhan"],
    "起重机械安拆检查": ["gdaq_30305_qizhong"],
}


class GenerateFromRecordRequest(BaseModel):
    record_id: int
    form_code: Optional[str] = None   # 不传则按记录类型给默认
    doc_number: Optional[str] = None
    remark: Optional[str] = None


class AggregateRequest(BaseModel):
    period: Literal["day", "week", "month"]
    date: Optional[str] = None        # day: YYYY-MM-DD；week: 周内任一天；month: YYYY-MM
    form_code: Optional[str] = None   # day 可传 anquan_jianli_rizhi 生成安全监理日志
    use_llm: bool = True              # 汇总内容是否走 LLM 润色（失败自动降级为规则汇总）
    # D02：用户当场补充、系统取不到的字段（天气 / 上级质监站检查 / 其他有关事项）。
    # 键用表字段 key 或 canonical（如 7_12、supervision_check），服务端负责映射到版式槽位。
    extra_fields: Optional[dict] = None


@router.get("/forms")
async def list_forms(user: User = Depends(get_current_user)):
    """省统表清单（前端用于“记录→文书”选择）。"""
    return {
        "groups": form_groups(),
        "total": len(FORMS),
    }


@router.get("/record/{record_id}/forms")
async def list_record_forms(
    record_id: int,
    all_projects: bool = Query(False, description="公司级账号：可查看其他项目（仅读）"),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """给定工作记录可生成的表式。"""
    scope = project_scope_id(user, all_projects)
    stmt = select(WorkRecord).where(WorkRecord.id == record_id)
    if scope is not None:
        stmt = stmt.where(WorkRecord.project_id == scope)
    result = await db.execute(stmt)
    record = result.scalar_one_or_none()
    if not record:
        raise HTTPException(404, "工作记录不存在")
    project = await db.get(Project, record.project_id) if record.project_id else None
    codes = extra_record_forms(record.record_type, project, is_weida=record_is_weida(record))
    forms = []
    for c in codes:
        spec = FORM_BY_CODE.get(c)
        if spec:
            forms.append(spec)
    # 市政危大记录：按 hazard_type 额外提供 2.5-2~7 具体表（如「基坑」→ 2.5-2）
    if is_municipal(project) and record_is_weida(record):
        cj = record.content_json or {}
        hazard = str(cj.get("hazard_type") or cj.get("hazard_name") or "").strip()
        if hazard:
            code = municipal_weida_code(hazard)
            spec = FORM_BY_CODE.get(code)
            if spec and not any(f.form_code == code for f in forms):
                forms.append(spec)
    return {
        "record": {
            "id": record.id,
            "record_type": record.record_type,
            "section": record.section,
            "location": record.location,
            "status": record.status,
        },
        "forms": [
            {
                "form_code": f.form_code,
                "name": f.name,
                "form_number": f.form_number,
                "has_template": bool(f.template),
            }
            for f in forms
        ],
    }




@router.post("/generate")
async def generate_doc_from_record(
    req: GenerateFromRecordRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """把工作记录渲染成省统表文书并落库（docx 产物）。"""
    project_id = require_project_id(user)
    result = await db.execute(
        select(WorkRecord).where(
            WorkRecord.id == req.record_id,
            WorkRecord.project_id == project_id,
        )
    )
    record = result.scalar_one_or_none()
    if not record:
        raise HTTPException(404, "工作记录不存在")
    if record.creator_id != user.id and not user.has_permission("task_manage"):
        raise HTTPException(403, "无权基于该记录生成文书")

    project = await db.get(Project, project_id)
    doc, spec, content = await generate_form_from_record(
        db, user, project, record, req.form_code, req.doc_number
    )
    await db.commit()

    # Archive synchronization is post-commit so an archive outage cannot roll back
    # the generated business document. Re-generation updates the stable archive row.
    await sync_document_to_project_archive(db, doc, user)
    await db.commit()

    return {
        "doc_id": doc.id,
        "title": doc.title,
        "form_code": spec.form_code,
        "form_name": spec.name,
        "doc_number": content["doc_number"],
        "docx_url": doc.docx_path,
        "status": doc.status,
    }


# ---------------------------------------------------------------------------
# 批量生成（N5/N6：同类合并一张表，异类分表）
# ---------------------------------------------------------------------------

class GenerateBatchRequest(BaseModel):
    record_ids: list[int]
    form_code: Optional[str] = None   # 不传则逐条自动匹配


def _merge_record_fields(records: list[WorkRecord], content: dict) -> dict:
    """N5：多条同类记录合并进一张表的内容字段。

    原型口径：合并一张市政监-9，栏内分多条，时间起止齐全。做法——
    - 多值栏（部位/内容/问题/结论）用「（1）（2）…」分条拼接；
    - 时段栏取并集（最早开始、最晚结束），每条起止写进分条文本；
    - 单值栏（天气/施工区域/参建单位等）取第一条非空值。
    """
    def join_multi(key: str) -> str:
        parts = []
        for i, rec in enumerate(records, 1):
            val = str(content_of(rec).get(key) or "").strip()
            if val:
                parts.append(f"（{i}）{val}")
        return "\n".join(parts)

    def content_of(rec: WorkRecord) -> dict:
        # 单条记录 → 该表式字段（轻量重算，不走完整 _content_from_record，
        # 避免 N 次照片/权限附件查询；这里只取文本字段做合并展示）。
        cj = rec.content_json if isinstance(rec.content_json, dict) else {}
        return {
            "content": str(rec.work_content or cj.get("work_content") or cj.get("content") or "").strip(),
            "station_part": str(rec.station_location or rec.section or "").strip(),
            "station_process": str(rec.station_process or "").strip(),
            "problems": str(rec.inspection_remark or cj.get("problems") or "").strip(),
            "conclusion": str(rec.station_conclusion or cj.get("conclusion") or "").strip(),
            "start_time": (rec.inspection_start_time or rec.station_start_time or None),
            "end_time": (rec.inspection_end_time or rec.station_end_time or None),
            "worker_count": rec.worker_count,
            "section": str(rec.section or "").strip(),
        }

    contents = [content_of(r) for r in records]
    rtype = records[0].record_type if records else ""

    # 时段并集：最早开始 → 最晚结束
    starts = [c["start_time"] for c in contents if c["start_time"]]
    ends = [c["end_time"] for c in contents if c["end_time"]]
    start_str = min(starts).isoformat(sep=" ", timespec="minutes") if starts else ""
    end_str = max(ends).isoformat(sep=" ", timespec="minutes") if ends else ""

    # 分条文本：每条「部位 · 工序 · 起止时间 · 内容」
    entries = []
    for i, (rec, c) in enumerate(zip(records, contents), 1):
        seg = []
        place = c["station_part"] or c["section"]
        if place and rtype == "旁站":
            seg.append(place)
        proc = c["station_process"]
        if proc and rtype == "旁站":
            seg.append(proc)
        if c["start_time"]:
            t0 = c["start_time"].strftime("%H:%M")
            t1 = c["end_time"].strftime("%H:%M") if c["end_time"] else ""
            seg.append(f"{t0}{'-' + t1 if t1 else ''}")
        if c["content"]:
            seg.append(c["content"])
        entries.append(f"（{i}）" + "，".join(x for x in seg if x))

    return {
        "entries": entries,
        "start_time": start_str,
        "end_time": end_str,
        "worker_count": sum(c["worker_count"] or 0 for c in contents) or None,
        "problems": join_multi("problems") if len(records) > 1 else (contents[0].get("problems") or ""),
        "problems_parts": [c["problems"] for c in contents if c["problems"]],
    }


@router.post("/generate-batch")
async def generate_docs_batch(
    req: GenerateBatchRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """N5/N6：勾选多条记录 → 同表式合并一份文书，异表式分表生成。

    原型口径：
    - N5：勾 2 条同部位旁站 → 合并一张市政监-9，栏内分两条，时间起止齐全；
    - N6：勾旁站 + 危大巡视 → 分出两张表（危大表标需审批，旁站表确认归档）。

    实现分叉：
    - 单条记录或组内仅 1 条 → 走现有 ``generate_form_from_record``（保持
      照片附件、必填闸、既有覆盖语义完全不变）；
    - 组内 ≥ 2 条 → 合并渲染：多值栏分条拼接、时段取并集、单值栏取首个
      非空值，渲染为一张统表 docx。
    """
    if not req.record_ids:
        raise HTTPException(400, "请至少勾选一条记录")
    project_id = require_project_id(user)
    rows = (await db.execute(
        select(WorkRecord).where(
            WorkRecord.id.in_(req.record_ids),
            WorkRecord.project_id == project_id,
        )
    )).scalars().all()
    if not rows:
        raise HTTPException(404, "工作记录不存在")
    by_id = {r.id: r for r in rows}
    records = [by_id[i] for i in req.record_ids if i in by_id]
    # 权限：本人记录或 task_manage（与单条生成同闸）
    for r in records:
        if r.creator_id != user.id and not user.has_permission("task_manage"):
            raise HTTPException(403, "无权基于该记录生成文书")

    project = await db.get(Project, project_id)

    # 分组：form_code 相同 → 同组（N5 合并）；不同 → 分表（N6）
    groups: dict[str, list[WorkRecord]] = {}
    for rec in records:
        if req.form_code:
            code = req.form_code
        else:
            from app.services.form_routing import effective_record_form_code
            saved = (rec.content_json or {}).get("form_code") if isinstance(rec.content_json, dict) else None
            code = effective_record_form_code(saved, rec.record_type, project=project, record=rec) or ""
        groups.setdefault(code, []).append(rec)

    results = []
    errors = []
    for code, recs in groups.items():
        if not code:
            errors.append(f"{recs[0].record_type}记录无可匹配表式，请手选")
            continue
        try:
            if len(recs) == 1:
                doc, spec, content = await generate_form_from_record(
                    db, user, project, recs[0], code
                )
                await db.commit()
                await sync_document_to_project_archive(db, doc, user)
                await db.commit()
                results.append({
                    "doc_id": doc.id,
                    "title": doc.title,
                    "form_code": spec.form_code,
                    "form_name": spec.name,
                    "record_ids": [recs[0].id],
                    "record_type": recs[0].record_type,
                    "status": doc.status,
                    "merged": False,
                })
            else:
                doc_payload = await _generate_merged_doc(
                    db, user, project, code, recs
                )
                results.append(doc_payload)
                await db.commit()
        except HTTPException as exc:
            await db.rollback()
            errors.append(f"[{code}] {exc.detail}")
        except Exception as exc:  # noqa: BLE001
            await db.rollback()
            logger.exception("批量生成失败（表式 %s）", code)
            errors.append(f"[{code}] {str(exc)[:200]}")

    return {"results": results, "errors": errors}


async def _generate_merged_doc(
    db: AsyncSession, user: User, project: Project | None,
    code: str, records: list[WorkRecord],
) -> dict:
    """组内 ≥2 条：合并渲染一张统表（N5 栏内分条 + 时段并集）。"""
    spec = FORM_BY_CODE.get(code)
    if spec is None:
        raise HTTPException(400, f"未知表式 {code}")

    # 必填闸：逐条校验（合并不能掩盖缺字段）
    from app.services.agent_form_requirements import resolve_record_form
    for rec in records:
        requirements = resolve_record_form(rec, project, code)
        if requirements.get("missing_labels") or requirements.get("conflict_labels"):
            blockers = list(requirements.get("missing_labels") or []) + list(requirements.get("conflict_labels") or [])
            raise HTTPException(
                422,
                f"记录 #{rec.id} 缺少必填项：" + "、".join(dict.fromkeys(blockers)),
            )

    merged = _merge_record_fields(records, {})
    author = await db.get(User, records[0].creator_id) or user
    content = _content_from_record(records[0], author, project)
    # 合并字段覆盖
    content["doc_number"] = f"{spec.form_number}-{records[0].id:05d}"
    if merged["start_time"]:
        content["start_time"] = merged["start_time"]
        content["time"] = merged["start_time"]
    if merged["end_time"]:
        content["end_time"] = merged["end_time"]
    content["content"] = "\n".join(merged["entries"])
    if merged["worker_count"]:
        content["worker_count"] = merged["worker_count"]
    if merged["problems"]:
        content["problems"] = merged["problems"]
    # 旁站合并：部位/工序分条
    if records[0].record_type == "旁站":
        places = []
        for i, rec in enumerate(records, 1):
            p = str(rec.station_location or rec.section or "").strip()
            proc = str(rec.station_process or "").strip()
            if p:
                places.append(f"（{i}）{p}" + (f"·{proc}" if proc else ""))
        if places:
            content["station_part"] = "\n".join(places)
        procs = [str(rec.station_process or "").strip() for rec in records if str(rec.station_process or "").strip()]
        if procs:
            content["station_process"] = "；".join(procs)

    # 照片：各条记录附件并集
    photos: list[str] = []
    for rec in records:
        photos.extend(await _record_attach_photos(db, rec))
    content["attached_images"] = photos

    # 既有文书覆盖语义：组内任一条挂了 generated_doc_id 且非草稿 → 拒绝
    existing_ids = {r.generated_doc_id for r in records if r.generated_doc_id}
    for did in existing_ids:
        old = await db.get(Document, did)
        if old and old.status != DocStatus.DRAFT.value:
            raise HTTPException(409, "已提交文书不能覆盖生成，请先驳回")

    try:
        docx_file = await asyncio.to_thread(render_form, code, content)
    except FileNotFoundError as exc:
        raise HTTPException(500, f"模板文件缺失：{exc}") from exc
    except Exception as exc:
        logger.exception("合并渲染省统表失败（%s）", code)
        raise HTTPException(500, f"合并渲染失败：{exc}") from exc

    doc = Document(
        doc_type=_doc_type_for(code, records[0].record_type),
        title=f"工作记录_{_record_business_date(records[0])}（{len(records)}条合并）",
        content=content,
        form_code=code,
        section=records[0].section,
        location=records[0].location,
        project_id=project.id if project else records[0].project_id,
        creator_id=user.id,
        status=DocStatus.DRAFT.value,
        attached_images=photos,
        pdf_path=None,
        docx_path=f"/exports/{docx_file.name}",
    )
    db.add(doc)
    await db.flush()
    # 合并文书与各条记录挂钩（首条写 generated_doc_id，其余记录进 content）
    records[0].generated_doc_id = doc.id
    content["merged_record_ids"] = [r.id for r in records]
    await sync_document_to_project_archive(db, doc, user)

    return {
        "doc_id": doc.id,
        "title": doc.title,
        "form_code": spec.form_code,
        "form_name": spec.name,
        "record_ids": [r.id for r in records],
        "record_type": records[0].record_type,
        "status": doc.status,
        "merged": True,
    }


# ---------------------------------------------------------------------------
# 日/周/月聚合生成
# ---------------------------------------------------------------------------

@router.post("/aggregate")
async def aggregate_generate(
    req: AggregateRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """按日/周/月聚合工作记录、隐患与整改，AI 润色后生成监理日志/周报/月报 docx。

    实现位于 period_report_service，与「每日 08:00 自动生成」共用同一套聚合口径，
    避免两条路径各写一份而日后漂移。手动触发保持既有行为（每次新建一份）；
    系统自动生成走 force=False，同周期已有则不重复建。
    """
    project_id = require_project_id(user)
    try:
        result = await generate_aggregate_doc(
            db,
            project_id,
            req.period,
            req.date,
            form_code=req.form_code,
            use_llm=req.use_llm,
            supervisor=user,
            force=True,
            extra_fields=req.extra_fields,
        )
        await db.commit()
        if isinstance(result, dict) and result.get("doc_id"):
            doc = await db.get(Document, int(result["doc_id"]))
            if doc:
                await sync_document_to_project_archive(db, doc, user)
                await db.commit()
        return result
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(500, str(exc)) from exc


@router.get("/{doc_id}/export")
async def export_form_doc(
    doc_id: int,
    fmt: Literal["docx", "pdf"] = Query("docx"),
    all_projects: bool = Query(False, description="公司级账号：可查看其他项目（仅读）"),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """下载 docx（或转换 pdf）。"""
    scope = project_scope_id(user, all_projects)
    stmt = select(Document).where(Document.id == doc_id)
    if scope is not None:
        stmt = stmt.where(Document.project_id == scope)
    result = await db.execute(stmt)
    doc = result.scalar_one_or_none()
    if not doc:
        raise HTTPException(404, "文书不存在")
    if fmt == "pdf":
        if doc.pdf_path:
            cached_pdf = settings.export_dir / doc.pdf_path.replace("/exports/", "")
            if cached_pdf.exists():
                await sync_document_to_project_archive(db, doc, user)
                await db.commit()
                return FileResponse(
                    str(cached_pdf), media_type="application/pdf",
                    filename=f"{doc.title}.pdf",
                )
        if not doc.docx_path:
            raise HTTPException(400, "文书尚未生成 docx")
        docx_path = settings.export_dir / doc.docx_path.replace("/exports/", "")
        if not docx_path.exists():
            raise HTTPException(404, "Word 文件不存在")
        pdf = await asyncio.to_thread(docx_to_pdf, docx_path)
        if pdf is None:
            raise HTTPException(501, "服务器未安装 Word/LibreOffice，暂不支持 docx→pdf")
        doc.pdf_path = f"/exports/{pdf.name}"
        await db.commit()
        await db.refresh(doc)
        await sync_document_to_project_archive(db, doc, user)
        await db.commit()
        return FileResponse(str(pdf), media_type="application/pdf", filename=f"{doc.title}.pdf")
    if not doc.docx_path:
        raise HTTPException(400, "文书尚未生成 docx")
    path = settings.export_dir / doc.docx_path.replace("/exports/", "")
    if not path.exists():
        raise HTTPException(404, "Word 文件不存在")
    media = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    return FileResponse(str(path), media_type=media, filename=f"{doc.title}.docx")
