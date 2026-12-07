"""穗建通数据采集推送入口（管理端手动推送，SUP-001/002/003/005/006/007/012/013/014）。

职责：
- 从 WorkRecord/ParallelInspection/Document/Hazard 取记录 → 组装 mapper 入参 dict →
  调 szcj_push_client 推送 → 逐条回执（ok/status/error）+ 失败清单回显。
- 凭证未配置（PushNotConfiguredError）→ 503 明确提示「找穗建通管理员要凭证」，
  不静默空跑。
- 权限：settings（总监/公司级）。推送是运营动作，落到具体项目时仍要求
  require_project_id（全部项目视角下不推，防止推错项目编码）。

数据源对照（2026-11-19 核查确认，2026-11-26 新目录对齐后补 013/014）：
    SUP-001 巡视  ← WorkRecord record_type=巡视（inspection_photos）
    SUP-002 旁站  ← WorkRecord record_type=旁站（station_* 列 + inspection_photos）
    SUP-003 平检  ← ParallelInspection（独立表，无照片列 → photoUrls 必填会拒收，
                    拿 ParallelInspection 生成的文书照片补，见 _parallel_photos）
    SUP-005 验收  ← WorkRecord record_type=验收（acceptance_* + photos）
    SUP-006 日志  ← Document doc_type=监理日志（content 键 + attached_images）
    SUP-007 月报  ← Document doc_type=监理月报（content 键 + attached_images）
    SUP-012 材料  ← WorkRecord record_type=见证（witness_* 列，进场台账口径）
    SUP-013 隐患  ← Hazard（HAZARD_RECORD，多方协同：只推本方字段）
    SUP-014 整改通知 ← Document doc_type=安全隐患整改通知单（RECTIFY_NOTICE）

    013/014 的企业编码（enterpriseCode / senderEnterpriseCode /
    reciverEnterpriseCode）都来自「项目参建信息查询」，见 szcj_enterprise.py。

    平台 2026-11-26 新目录中已无「见证取样」推送接口，SUP-021 下线：
    不再出现在可选清单里，显式请求时返回 400 说明原因，不静默丢请求。
"""
from __future__ import annotations

import json
import logging
from datetime import date, datetime
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db import get_db
from app.models.document import DocStatus, Document, DocType
from app.models.hazard import Hazard
from app.models.meeting import MeetingMinute
from app.models.parallel import ParallelInspection
from app.models.quality_hazard import QualityHazard
from app.models.user import Project, User
from app.models.work_record import WorkRecord
from app.routers.auth import get_current_user, require_project_id, can_read_project
from app.services.szcj_field_converters import (
    project_code_for,
    public_file_url,
    user_code_for,
)
from app.services.szcj_push_client import (
    PushNotConfiguredError,
    PushResult,
    push_payload,
    push_sup001,
)
from app.services.szcj_push_code_store import (
    load_external_code,
    load_push_code,
    save_external_code,
    save_platform_code,
    save_push_code,
    save_upstream_code,
)
from app.services.szcj_query_client import (
    QUERY_CODE_FIELDS,
    QUERY_ENDPOINTS,
    QUERY_LABELS,
    QUERY_SUP_CODES,
    platform_code as query_platform_code,
    query_project_detail,
    query_records,
    supervision_enterprise,
)
from app.services.szcj_batch_mappers import (
    map_sup002,
    map_sup003,
    map_sup005,
    map_sup006,
    map_sup007,
    map_sup012,
    map_sup013,
    map_sup014,
    map_sup025_quality_hazard,
    map_sup026_rectify_notice,
    map_sup027_patrol_inspection,
    map_sup028_safety_log,
    map_sup029_meeting_minutes,
    map_sup030_rectify_reply_form,
    map_sup031_hazard_reply,
    map_sup032_quality_reply,
    map_sup033_notice_reply,
    map_sup034_engineering_order_start,
    map_sup035_engineering_order_stop,
    map_sup036_contact_sheet,
    map_sup037_change_ledger,
    map_sup038_weekly_report,
    map_document_interface,
)
from app.services.szcj_enterprise import (
    CHIEF_SUPERVISOR_ROLE,
    CONTRACTOR_ROLE,
    DEPUTY_CHIEF_ROLE,
    PROFESSIONAL_SUPERVISOR_ROLE,
    enterprise_cache_scope,
    project_role_user,
    resolve_enterprises,
)
from app.services.szcj_sup001_mapper import MissingRequiredError

logger = logging.getLogger(__name__)
router = APIRouter()

# record_type → SUP 接口（一次推送会话里按类型分桶，逐桶调各自 mapper）
# 平台新目录（2026-11-26 拉取的 43 篇文档）路径，全部挂在 supervision/ 下。
# 值会拼进 {base}/tenantgz/e-api/ods/push/{endpoint}，不要带前缀斜杠或完整 URL。
SUP_ENDPOINTS = {
    "001": "supervision/supervisor_patrol",
    "002": "supervision/supervisor_station",
    "003": "supervision/supervisor_parallel_inspect",
    "005": "supervision/supervisor_acceptance",
    "006": "supervision/supervisor_daily_log",
    "007": "supervision/supervisor_monthly_report",
    "012": "supervision/supervisor_material_ledger",
    "013": "supervision/hazard_record",
    "014": "supervision/rectify_notice",
    "025": "supervision/zl_hazard_rectify",
    "026": "supervision/zl_rectify_notice",
    "027": "supervision/patrol_inspection_record",
    "028": "supervision/supervisor_safety_log",
    "029": "supervision/supervisor_meeting_minutes",
    "030": "supervision/hazard_rectify_reply_form",
    "031": "supervision/hazard_rectify_reply",
    "032": "supervision/zl_hazard_rectify_reply",
    # 注意：监理通知回复单路径不在 supervision/ 下（平台目录原文如此）
    "033": "zl_rectify_notice_reply",
    "034": "supervision/supervisor_engineering_order",
    "035": "supervision/engineering_order",
    "036": "supervision/contact_sheet",
    "037": "supervision/supervisor_change_ledger",
    "038": "supervision/supervisor_weekly_report",
    "039": "supervision/supervisor_quality_accident_report",
    "040": "supervision/supervisor_archive_handover",
    "042": "supervision/supervisor_seal_authorization",
    "043": "supervision/supervisor_supervision_plan",
    "044": "supervision/supervisor_implement_rules",
    "045": "supervision/supervisor_org_review",
}

SUP_LABELS = {
    "001": "巡视记录", "002": "旁站记录", "003": "平行检验", "005": "验收记录",
    "006": "监理日志", "007": "监理月报", "012": "材料台账",
    "013": "安全隐患记录", "014": "安全隐患整改通知", "025": "质量问题记录",
    "026": "监理通知单",
    "027": "危大工程巡视检查", "028": "安全监理日志",
    "029": "会议纪要",
    "030": "安全隐患整改通知回复", "031": "安全隐患记录整改回复",
    "032": "质量问题记录整改回复", "033": "监理通知回复单",
    "034": "工程开工令", "035": "暂停施工通知", "036": "安全监理工作联系单",
    "037": "工程变更台账", "038": "施工安全监理周报",
    "039": "质量事故报告", "040": "档案移交目录", "042": "印章授权书",
    "043": "监理规划", "044": "监理实施细则", "045": "机构审查表",
}

# 保留编码让旧请求得到明确答复，而不是 422 或静默跳过。
RETIRED_SUP_CODES = {
    "021": "平台新目录已无见证取样推送接口（SUP-021 已下线，材料台账请用 SUP-012）",
}


class PushReplyItem(BaseModel):
    sup_code: str
    sup_label: str
    record_id: int
    record_title: str = ""
    ok: bool
    status: str = ""
    error: str = ""


class PushReply(BaseModel):
    total: int
    succeeded: int
    failed: int
    not_configured: bool = False
    detail: str = ""
    items: list[PushReplyItem] = []
    # 失败清单（前端弹层回显用；成功项不进此清单）
    failures: list[PushReplyItem] = []


class PushOneRequest(BaseModel):
    """按记录推送：sup_code + 记录主键（WorkRecord/Parallel/Document/QualityHazard 的 id）。"""
    sup_code: str = Field(pattern="^(001|002|003|005|006|007|012|013|014|021|025|026|027|028|029|030|031|032|033|034|035|036|037|038|039|040|042|043|044|045)$")
    record_id: int


class PushRangeRequest(BaseModel):
    """按日期范围批量推（当前项目）。date_from/to 含端点，默认近 7 天。"""
    sup_codes: list[str] = Field(default_factory=lambda: list(SUP_ENDPOINTS))
    date_from: Optional[str] = None   # yyyy-MM-dd，缺省 = today-7
    date_to: Optional[str] = None     # yyyy-MM-dd，缺省 = today


def _workrecord_dict(r: WorkRecord) -> dict[str, Any]:
    """WorkRecord ORM → mapper 入参 dict（键名对齐列名）。"""
    return {
        "id": r.id, "status": r.status, "record_date": r.record_date,
        "section": r.section, "location": r.location, "weather": r.weather,
        "work_content": r.work_content, "problems": r.problems,
        "treatment": r.treatment, "remark": r.remark,
        "inspection_start_time": r.inspection_start_time,
        "inspection_end_time": r.inspection_end_time,
        "station_process": r.station_process, "station_location": r.station_location,
        "station_start_time": r.station_start_time, "station_end_time": r.station_end_time,
        "station_content": r.station_content,
        "station_supervision_status": r.station_supervision_status,
        "station_conclusion": r.station_conclusion,
        "construction_unit": None,  # 由调用方按 business fields 注入
        "acceptance_result": r.acceptance_result,
        "acceptance_basis": r.acceptance_basis,
        "acceptance_participants": r.acceptance_participants,
        "acceptance_guide_ref": r.acceptance_guide_ref,
        "witness_material_name": r.witness_material_name,
        "witness_material_spec": r.witness_material_spec,
        "witness_quantity": r.witness_quantity,
        "witness_unit": r.witness_unit,
        "witness_cert_no": r.witness_cert_no,
        "witness_accept_result": r.witness_accept_result,
        "doc_number": (r.generated_doc_id and f"WR-{r.id}") or None,
        "content_json": r.content_json or {},
    }


def _photo_list(value: Any) -> list[str]:
    """照片字段归一：本地可能存「逗号拼接字符串」，也可能存列表/JSON。"""
    if not value:
        return []
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return []
        if text.startswith("["):
            try:
                loaded = json.loads(text)
            except ValueError:
                loaded = None
            if isinstance(loaded, list):
                return [str(u).strip() for u in loaded if str(u or "").strip()]
        return [u.strip() for u in text.split(",") if u.strip()]
    if isinstance(value, (list, tuple)):
        return [str(u).strip() for u in value if str(u or "").strip()]
    return []


async def _record_identity(db: AsyncSession, user_id: int | None) -> tuple[str, str]:
    """记录人姓名 + 穗建通 userCode。

    身份取记录的创建人（不是当前登录的推送操作人）；未绑定穗建通时直接拒推，
    不猜 userCode，也不把空值发到平台。
    """
    if not user_id:
        raise ValueError("记录缺少创建人，无法映射到穗建通 userCode")
    row = await db.get(User, user_id)
    if not row:
        raise ValueError(f"记录人不存在（user_id={user_id}），无法推送")
    name = str(row.real_name or "")
    code = user_code_for(row)
    if not code:
        raise ValueError(
            f"记录人「{name or row.username}」未绑定穗建通 userCode，"
            "请先完成穗建通登录关联后再推送"
        )
    return name, code


async def _parallel_photos(db: AsyncSession, p: ParallelInspection) -> list[str]:
    """平行检验无照片列：取其生成文书的 attached_images。"""
    if not p.generated_doc_id:
        return []
    doc = await db.get(Document, p.generated_doc_id)
    return list(doc.attached_images or []) if doc else []


async def _finish_push(
    db: AsyncSession, sup_code: str, record_id: int, result: PushResult,
    *, src_id: str | None = None,
) -> PushResult:
    """成功后回写平台定位码；失败原样返回，不影响逐条回执。

    013/014/025 的编码同时也是下游整改回复接口的上游 `hazardCode`/`noticeCode`，
    推送成功即登记到外部编码表，回复单不必再等查询接口回填。
    `src_id` 用于回复类接口：报文里的 `id` 不一定等于本地记录主键（整改回复要沿用
    施工方那侧的源系统主键），定位码表仍按本地记录主键登记。
    """
    await save_push_code(db, sup_code, record_id, result)
    await save_upstream_code(db, sup_code, record_id, result)
    if src_id:
        await save_external_code(db, record_id, "srcId", src_id, source="PUSH")
    return result


async def _push_workrecord(
    db: AsyncSession, r: WorkRecord, sup_code: str, project_code: str, project_name: str,
) -> PushResult:
    """WorkRecord → mapper → push（001 巡视 + 002/005/012）。"""
    user_name, user_code = await _record_identity(db, r.creator_id)
    update_code = await load_push_code(db, sup_code, r.id)
    # 施工单位/项目名走 business 口径（与文书渲染同源，勿另起炉灶）
    from app.services.record_fields import business_record_fields
    project = await db.get(Project, r.project_id) if r.project_id else None
    business = business_record_fields(r, project)
    rec = _workrecord_dict(r)
    rec["construction_unit"] = business.get("construction_unit") or None
    rec["project_name"] = project_name
    photos = list(r.inspection_photos or [])
    if not photos and r.record_type == "见证":
        photos = list(r.witness_photos or [])
    urls = [public_file_url(u) for u in photos]
    if sup_code == "001":
        result = await push_sup001(
            rec, project_code=project_code, user_name=user_name, user_code=user_code,
            update_code=update_code, photo_urls=urls,
            created_time=r.created_at, updated_time=r.updated_at,
        )
    elif sup_code == "002":
        payload = map_sup002(
            rec, project_code=project_code, user_name=user_name, user_code=user_code,
            update_code=update_code, photo_urls=urls,
            created_time=r.created_at, updated_time=r.updated_at,
        )
        result = await push_payload(SUP_ENDPOINTS["002"], payload)
    elif sup_code == "005":
        payload = map_sup005(
            rec, project_code=project_code, user_code=user_code, update_code=update_code,
            photo_urls=urls, created_time=r.created_at, updated_time=r.updated_at,
            acceptance_type=str(r.acceptance_guide_ref
                                or (r.content_json or {}).get("acceptance_type") or ""),
        )
        result = await push_payload(SUP_ENDPOINTS["005"], payload)
    elif sup_code == "012":
        # 平台 012 是行级台账：登记人取记录创建人，序号/类别从表单扩展字段取
        payload = map_sup012(
            rec, project_code=project_code, project_name=project_name,
            register_user_code=user_code, register_user_name=user_name,
            update_code=update_code,
        )
        result = await push_payload(SUP_ENDPOINTS["012"], payload)
    else:
        raise HTTPException(400, f"SUP-{sup_code} 不支持从工作记录推送")
    return await _finish_push(db, sup_code, r.id, result)


async def _push_parallel(
    db: AsyncSession, p: ParallelInspection, project_code: str,
) -> PushResult:
    user_name, user_code = await _record_identity(db, p.user_id)
    update_code = await load_push_code(db, "003", p.id)
    photos = [public_file_url(u) for u in (await _parallel_photos(db, p))]
    rec = {
        "id": p.id, "status": "已提交", "record_date": p.inspect_date,
        "section": p.part, "work_content": p.result_detail,
        "acceptance_result": p.conclusion, "acceptance_basis": p.basis,
        "doc_number": f"GD-B-213-{p.id:05d}",
        "content_json": {
            "method": p.method or "", "instrument": "", "measure_data": "",
            "acceptance_content": p.item, "conclusion": p.conclusion,
        },
    }
    payload = map_sup003(
        rec, project_code=project_code, user_name=user_name, user_code=user_code,
        update_code=update_code, photo_urls=photos,
        created_time=p.created_at, updated_time=p.updated_at,
    )
    result = await push_payload(SUP_ENDPOINTS["003"], payload)
    return await _finish_push(db, "003", p.id, result)


async def _push_quality_hazard(
    db: AsyncSession, q: QualityHazard, project_code: str, project_name: str,
) -> PushResult:
    """SUP-025 质量问题记录：企业取参建树监理节点，缺就直接拒推。

    排查人员取记录创建人的穗建通 userCode；照片走 public_file_url 钩子，
    由 mapper 按平台口径拼成逗号分隔字符串。
    """
    officer_name, officer_code = await _record_identity(db, q.creator_id)
    codes = await resolve_enterprises(project_code)
    if not codes.supervision:
        raise MissingRequiredError(["enterpriseCode（本监理单位未在参建信息入档）"], "025")
    update_code = await load_push_code(db, "025", q.id)
    photos = [public_file_url(u) for u in _photo_list(q.photo_urls)]
    payload = map_sup025_quality_hazard(
        {
            "id": q.id,
            "patrol_code": q.patrol_code,
            "officer_user_code": q.officer_user_code,
            "officer_user_name": q.officer_user_name,
            "record_party": q.record_party,
            "hazard_date": q.hazard_date,
            "hazard_no": q.hazard_no,
            "hazard_type": q.hazard_type,
            "hazard_level": q.hazard_level,
            "hazard_desc": q.hazard_desc,
            "problem_clause": q.problem_clause or [],
            "ai_recog_result": q.ai_recog_result,
            "ai_app_code": q.ai_app_code,
            "hazard_location": q.hazard_location,
            "rectify_requirements": q.rectify_requirements,
            "rectify_deadline": q.rectify_deadline,
            "responsible_unit": q.responsible_unit,
            "responsible_enterprise_code": q.responsible_enterprise_code,
            "responsible_user": q.responsible_user,
            "responsible_user_code": q.responsible_user_code,
            "rectify_status": q.rectify_status,
            "review_result": q.review_result,
            "return_reason": q.return_reason,
            "rectify_notice_self_code": q.rectify_notice_self_code,
            "created_at": q.created_at,
            "updated_at": q.updated_at,
        },
        project_code=project_code, project_name=project_name,
        enterprise_code=codes.supervision,
        officer_user_code=officer_code or q.officer_user_code or "",
        officer_user_name=officer_name or q.officer_user_name or "",
        update_code=update_code, photo_urls=photos,
        created_time=q.created_at, updated_time=q.updated_at,
    )
    result = await push_payload(SUP_ENDPOINTS["025"], payload)
    return await _finish_push(db, "025", q.id, result)


async def _hazard_dict(db: AsyncSession, h: Hazard, project_name: str) -> dict[str, Any]:
    """Hazard ORM → 013 mapper 入参（专用列 + content 中的文书口径字段）。"""
    content: dict[str, Any] = {}
    rect = await db.get(Document, h.rectify_doc_id or h.rectification_doc_id) \
        if (h.rectify_doc_id or h.rectification_doc_id) else None
    if rect is not None and isinstance(rect.content, dict):
        content = dict(rect.content)
    problem_text = "；".join(
        x for x in [h.top1_risk or "", "；".join(h.evidence or [])] if x
    )
    return {
        "id": h.id,
        "status": h.status,
        "record_date": h.created_at,
        "section": h.section,
        "location": h.location,
        "risk_category": h.risk_category,
        "top1_risk": h.top1_risk,
        "hazard_no": content.get("doc_number") or f"YH-{h.id:06d}",
        "content_json": {
            **content,
            "hazard_description": problem_text or h.top1_risk or "",
            "requirement": content.get("requirement"),
            "deadline": content.get("deadline"),
            "regulation_refs": content.get("regulation_refs") or [],
            "matched_regulations": content.get("matched_regulations") or [],
        },
        "created_at": h.created_at,
        "updated_at": h.updated_at,
    }


async def _push_hazard(
    db: AsyncSession, h: Hazard, project_code: str, project_name: str,
) -> PushResult:
    """SUP-013 安全隐患记录：企业取参建树监理节点，缺就直接拒推。"""
    officer_name, officer_code = await _record_identity(db, h.reporter_id)
    codes = await resolve_enterprises(project_code)
    if not codes.supervision:
        raise MissingRequiredError(["enterpriseCode（本监理单位未在参建信息入档）"], "013")
    update_code = await load_push_code(db, "013", h.id)
    rec = await _hazard_dict(db, h, project_name)
    photos = [public_file_url(u) for u in
              [h.image_path] + list(h.evidence or []) if isinstance(u, str) and u.strip()]
    payload = map_sup013(
        rec, project_code=project_code, project_name=project_name,
        enterprise_code=codes.supervision,
        officer_user_code=officer_code, officer_user_name=officer_name,
        update_code=update_code, photo_urls=photos,
        created_time=h.created_at, updated_time=h.updated_at,
    )
    result = await push_payload(SUP_ENDPOINTS["013"], payload)
    return await _finish_push(db, "013", h.id, result)


def _notice_content(doc: Document) -> str:
    """整改通知正文：问题描述 + 整改要求 + 时限（平台 content 为整段通知内容）。"""
    c = doc.content or {}
    parts = [
        str(c.get("problems") or c.get("problem_desc") or c.get("hazard_description") or "").strip(),
        str(c.get("requirement") or "").strip(),
    ]
    deadline = str(c.get("deadline") or "").strip()
    if deadline:
        parts.append(f"整改完成时限：{deadline}")
    return "；".join(p for p in parts if p)


async def _push_rectify_notice(
    db: AsyncSession, doc: Document, project_code: str, project_name: str,
) -> PushResult:
    """SUP-014 安全隐患整改通知：发送方=本监理单位，接收方=施工总承包。"""
    sender_name, sender_code = await _record_identity(db, doc.creator_id)
    codes = await resolve_enterprises(project_code)
    project = await db.get(Project, doc.project_id) if doc.project_id else None
    recipient_unit = str((doc.content or {}).get("to_unit")
                         or getattr(project, "construction_unit", "") or "").strip()
    missing: list[str] = []
    if not codes.supervision:
        missing.append("senderEnterpriseCode（本监理单位未在参建信息入档）")
    if not codes.contractor:
        missing.append("reciverEnterpriseCode（施工总承包未在参建信息入档）")
    if not recipient_unit:
        missing.append("recipientUnit（接收单位：通知单「致」或项目施工单位）")
    content = _notice_content(doc)
    if not content:
        missing.append("content（通知单存在问题/整改要求）")
    if missing:
        raise MissingRequiredError(missing, "014")
    update_code = await load_push_code(db, "014", doc.id)
    payload = map_sup014(
        {"id": doc.id, "record_date": doc.created_at,
         "content_json": doc.content or {}, "created_at": doc.created_at,
         "updated_at": doc.updated_at},
        project_code=project_code, project_name=project_name,
        sender_user_code=sender_code, sender_user_name=sender_name,
        sender_enterprise_code=codes.supervision,
        reciver_enterprise_code=codes.contractor,
        notice_no=str(doc.doc_number or (doc.content or {}).get("doc_number")
                      or f"GDAQ30308-{doc.id:06d}"),
        recipient_unit=recipient_unit, content=content,
        related_hazards=None,
        photo_urls=[public_file_url(u) for u in (doc.attached_images or [])],
        update_code=update_code,
        issue_date=doc.created_at,
        created_time=doc.created_at, updated_time=doc.updated_at,
    )
    result = await push_payload(SUP_ENDPOINTS["014"], payload)
    return await _finish_push(db, "014", doc.id, result)


async def _push_quality_notice(
    db: AsyncSession, doc: Document, project_code: str, project_name: str,
) -> PushResult:
    """SUP-026 监理通知单（ZL_RECTIFY_NOTICE）：签发人取文书创建人。

    平台只需 4 个必填（id/projectCode/signUserCode/signUserName），
    事由、内容、致送单位等按本地 content 有则带、无则不带。
    """
    sign_name, sign_code = await _record_identity(db, doc.creator_id)
    project = await db.get(Project, doc.project_id) if doc.project_id else None
    c = doc.content or {}
    recipient = str(
        c.get("to_unit") or getattr(project, "construction_unit", None) or ""
    ).strip()
    reason = str(
        c.get("subject") or c.get("notice_reason") or c.get("problem_desc")
        or doc.title or ""
    ).strip()
    body = _notice_content(doc) or str(c.get("content") or "").strip()
    org_name = str(
        c.get("supervision_org") or c.get("supervision_unit")
        or getattr(project, "supervision_org", None) or ""
    ).strip()
    payload = map_sup026_rectify_notice(
        {"id": doc.id, "content_json": c, "created_at": doc.created_at,
         "updated_at": doc.updated_at},
        project_code=project_code, project_name=project_name,
        sign_user_code=sign_code, sign_user_name=sign_name,
        supervision_org_name=org_name or None,
        recipient=recipient or None, notice_reason=reason or None,
        notice_content=body or None,
        update_code=await load_push_code(db, "026", doc.id),
        photo_urls=[public_file_url(u) for u in (doc.attached_images or [])],
        issue_date=doc.created_at,
    )
    result = await push_payload(SUP_ENDPOINTS["026"], payload)
    return await _finish_push(db, "026", doc.id, result)


async def _push_patrol_inspection(
    db: AsyncSession, r: WorkRecord, project_code: str, project_name: str,
) -> PushResult:
    """SUP-027 危大工程监理巡视检查：企业取参建树监理节点，检查人=记录创建人。"""
    check_name, check_code = await _record_identity(db, r.creator_id)
    codes = await resolve_enterprises(project_code)
    if not codes.supervision:
        raise MissingRequiredError(["enterpriseCode（本监理单位未在参建信息入档）"], "027")
    from app.services.record_fields import business_record_fields
    project = await db.get(Project, r.project_id) if r.project_id else None
    business = business_record_fields(r, project)
    chief = await project_role_user(
        db, r.project_id, (CHIEF_SUPERVISOR_ROLE, DEPUTY_CHIEF_ROLE),
    )
    rec = {
        "id": r.id,
        "record_date": r.record_date,
        "weather": r.weather,
        "inspection_start_time": r.inspection_start_time,
        "inspection_end_time": r.inspection_end_time,
        "problems": r.problems,
        "inspection_remark": r.inspection_remark,
        "content_json": r.content_json or {},
    }
    payload = map_sup027_patrol_inspection(
        rec, project_code=project_code, project_name=project_name,
        enterprise_code=codes.supervision,
        check_user_code=check_code, check_user_name=check_name,
        update_code=await load_push_code(db, "027", r.id),
        construction_unit=business.get("construction_unit") or None,
        supervisor_signer=business.get("supervisor") or None,
        chief_supervisor=chief.name if chief else None,
        photo_urls=[public_file_url(u) for u in (r.inspection_photos or [])],
        created_time=r.created_at,
    )
    result = await push_payload(SUP_ENDPOINTS["027"], payload)
    return await _finish_push(db, "027", r.id, result)


async def _push_safety_log(
    db: AsyncSession, doc: Document, project_code: str, project_name: str,
) -> PushResult:
    """SUP-028 安全监理日志：记录人=文书创建人，总监审签人=项目主岗总监/总监代表。"""
    log_name, log_code = await _record_identity(db, doc.creator_id)
    chief = await project_role_user(
        db, doc.project_id, (CHIEF_SUPERVISOR_ROLE, DEPUTY_CHIEF_ROLE),
    )
    if not chief:
        raise MissingRequiredError(
            ["chiefReviewUserCode/chiefReviewUserName"
             "（本项目总监/总监代表未登记或未绑定穗建通）"], "028")
    payload = map_sup028_safety_log(
        {"id": doc.id, "content_json": doc.content or {},
         "created_at": doc.created_at},
        project_code=project_code, project_name=project_name,
        log_user_code=log_code, log_user_name=log_name,
        chief_review_user_code=chief.code, chief_review_user_name=chief.name,
        update_code=await load_push_code(db, "028", doc.id),
        review_time=(doc.content or {}).get("review_date") or doc.created_at,
        photo_urls=[public_file_url(u) for u in (doc.attached_images or [])],
        created_time=doc.created_at,
    )
    result = await push_payload(SUP_ENDPOINTS["028"], payload)
    return await _finish_push(db, "028", doc.id, result)


async def _push_meeting_minutes(
    db: AsyncSession, m: MeetingMinute, project_code: str, project_name: str,
) -> PushResult:
    """SUP-029 会议纪要：平台只需 id/projectCode，其余本地有则带。"""
    project = await db.get(Project, m.project_id) if m.project_id else None
    org_name = str(getattr(project, "supervision_org", None) or "").strip()
    payload = map_sup029_meeting_minutes(
        {
            "id": m.id,
            "title": m.title,
            "meeting_date": m.meeting_date,
            "location": m.location,
            "host": m.host,
            "attendees": m.attendees,
            "topics": m.topics,
            "content": m.content,
        },
        project_code=project_code, project_name=project_name,
        issue_org_name=org_name or None,
        update_code=await load_push_code(db, "029", m.id),
    )
    result = await push_payload(SUP_ENDPOINTS["029"], payload)
    return await _finish_push(db, "029", m.id, result)


async def _reply_reviewers(
    db: AsyncSession, project_id: int | None,
) -> tuple[tuple[str, str] | None, tuple[str, str] | None]:
    """(专监, 总监) 两级复查人：按项目主岗取，缺岗位无妨，缺编码才不带。"""

    def as_pair(u):
        return (u.name, u.code) if u else None

    inspector = await project_role_user(
        db, project_id, (PROFESSIONAL_SUPERVISOR_ROLE,),
    )
    chief = await project_role_user(
        db, project_id, (CHIEF_SUPERVISOR_ROLE, DEPUTY_CHIEF_ROLE),
    )
    return as_pair(inspector), as_pair(chief)


async def _reply_src_id(db: AsyncSession, record_id: int, sup_code: str) -> str:
    """整改回复的「同一源系统主键」：必须曾在平台登记过，否则拒推。

    文档要求回复记录的 `id` 与施工方推回复时用的是同一个源系统主键，平台据此
    合并成一条记录。本系统只能沿用已登记的值（由施工方/对接方写入 `srcId`），
    拿本地 id 另起一个会平白多出一条孤立回复。
    """
    src = await load_external_code(db, record_id, "srcId")
    if not src:
        raise MissingRequiredError(
            [f"id（回复记录的源系统主键未登记，无法与施工方回复合并，"
             f"请先登记该记录的 srcId 再推 {sup_code}）"], sup_code,
        )
    return src


def _chief_pass_text(passed: bool | None) -> str | None:
    """总监审核结论只由复查结论推出：通过=闭环，驳回=退回再整改。"""
    if passed is True:
        return "复查通过，同意闭环"
    if passed is False:
        return "复查不通过，退回整改"
    return None


async def _hazard_rectification(db: AsyncSession, hazard_id: int):
    from app.models.rectification import RectificationRecord

    return (await db.execute(
        select(RectificationRecord)
        .where(RectificationRecord.hazard_id == hazard_id)
        .order_by(RectificationRecord.id.desc())
    )).scalars().first()


def _rect_photos(h: Hazard, rect) -> list[str]:
    """复查照片：整改影像优先（平台要求复查佐证），本地路径走钩子。"""
    photos = [
        u for u in (getattr(rect, "rectification_image_path", None),
                    h.rectification_image_path, h.image_path)
        if isinstance(u, str) and u.strip()
    ]
    return [public_file_url(u) for u in dict.fromkeys(photos)]


async def _push_rectify_reply_form(
    db: AsyncSession, doc: Document, project_code: str, project_name: str,
) -> PushResult:
    """SUP-030 安全隐患整改通知回复（GDAQ30309）。

    `noticeCode` 取整改通知单的平台编码：优先本系统推 014 时登记的，其次查询接口
    回填的；两处都没有就拒推——平台按该编码挂到通知单下，缺它会变成孤立回复。
    """
    content = doc.content or {}
    h = await db.get(Hazard, content.get("hazard_id")) if content.get("hazard_id") else None
    if h is None:
        raise MissingRequiredError(
            ["noticeCode（回复单未关联隐患记录，无法定位整改通知单）"], "030")
    notice_doc_id = h.rectify_doc_id or h.rectification_doc_id
    notice_code = (
        (await load_push_code(db, "014", notice_doc_id) if notice_doc_id else "")
        or (await load_external_code(db, notice_doc_id, "noticeCode") if notice_doc_id else "")
        or await load_external_code(db, h.id, "noticeCode")
    )
    if not notice_code:
        raise MissingRequiredError(
            ["noticeCode（整改通知单尚未推送到平台，查不到其平台编码）"], "030")
    rect = await _hazard_rectification(db, h.id)
    inspector, chief = await _reply_reviewers(db, doc.project_id)
    passed = rect.recheck_passed if rect else None
    src = await _reply_src_id(db, doc.id, "030")
    payload = map_sup030_rectify_reply_form(
        {"id": src, "content_json": content},
        project_code=project_code, project_name=project_name,
        notice_code=notice_code,
        update_code=await load_push_code(db, "030", doc.id),
        review_result=str(
            (rect.recheck_remark if rect else "") or content.get("recheck_conclusion") or ""
        ),
        review_user=inspector,
        review_time=(rect.recheck_at if rect and rect.recheck_at else None)
        or doc.updated_at or doc.created_at,
        chief_review=_chief_pass_text(passed) if chief and passed is not None else None,
        chief_user=chief if passed is not None else None,
        chief_time=rect.recheck_at if passed is not None and rect else None,
        photo_urls=[public_file_url(u) for u in (doc.attached_images or [])],
    )
    result = await push_payload(SUP_ENDPOINTS["030"], payload)
    return await _finish_push(db, "030", doc.id, result, src_id=src)


async def _push_hazard_reply(
    db: AsyncSession, h: Hazard, project_code: str, project_name: str,
) -> PushResult:
    """SUP-031 安全隐患记录整改回复：挂在本方隐患记录的平台编码下。"""
    hazard_code = (
        await load_push_code(db, "013", h.id)
        or await load_external_code(db, h.id, "hazardCode")
    )
    if not hazard_code:
        raise MissingRequiredError(
            ["hazardCode（隐患记录尚未推送到平台，查不到其平台编码）"], "031")
    rect = await _hazard_rectification(db, h.id)
    if rect is None or rect.recheck_passed is None:
        raise MissingRequiredError(
            ["reviewStatus（该隐患尚未执行复查，没有可推送的复查结论）"], "031")
    src = await _reply_src_id(db, rect.id, "031")
    inspector, _ = await _reply_reviewers(db, h.project_id)
    payload = map_sup031_hazard_reply(
        {"id": src},
        project_code=project_code, project_name=project_name,
        hazard_code=hazard_code,
        update_code=await load_push_code(db, "031", rect.id),
        review_status=rect.recheck_passed,
        review_result=rect.recheck_remark if rect.recheck_passed is False else None,
        review_user=inspector,
        review_time=rect.recheck_at or rect.rectified_at or rect.created_at,
        photo_urls=_rect_photos(h, rect),
    )
    result = await push_payload(SUP_ENDPOINTS["031"], payload)
    return await _finish_push(db, "031", rect.id, result, src_id=src)


def _quality_recheck_passed(value: Any) -> bool | None:
    """本地复查结果 → 平台 reviewStatus；只认合格/不合格两个明确值。"""
    text = str(value or "").strip()
    if text == "合格":
        return True
    if text == "不合格":
        return False
    return None


async def _push_quality_reply(
    db: AsyncSession, q: QualityHazard, project_code: str, project_name: str,
) -> PushResult:
    """SUP-032 质量问题记录整改回复：挂在本方质量问题记录的平台编码下。"""
    hazard_code = (
        await load_push_code(db, "025", q.id)
        or await load_external_code(db, q.id, "hazardCode")
    )
    if not hazard_code:
        raise MissingRequiredError(
            ["hazardCode（质量问题记录尚未推送到平台，查不到其平台编码）"], "032")
    passed = _quality_recheck_passed(q.review_result)
    if passed is None:
        raise MissingRequiredError(
            ["reviewStatus（质量问题复查结果未登记合格/不合格，不能猜）"], "032")
    src = await _reply_src_id(db, q.id, "032")
    inspector, _ = await _reply_reviewers(db, q.project_id)
    payload = map_sup032_quality_reply(
        {"id": src},
        project_code=project_code, project_name=project_name,
        hazard_code=hazard_code,
        update_code=await load_push_code(db, "032", q.id),
        review_status=passed,
        review_result=q.return_reason if passed is False else None,
        review_user=inspector,
        review_time=q.updated_at,
        photo_urls=[public_file_url(u) for u in _photo_list(q.photo_urls)],
    )
    result = await push_payload(SUP_ENDPOINTS["032"], payload)
    return await _finish_push(db, "032", q.id, result, src_id=src)


async def _push_notice_reply(
    db: AsyncSession, doc: Document, project_code: str, project_name: str,
) -> PushResult:
    """SUP-033 监理通知回复单：只补本方「监理复查」四个字段。"""
    c = doc.content or {}
    project = await db.get(Project, doc.project_id) if doc.project_id else None
    org_name = str(
        c.get("supervision_org") or c.get("supervision_unit")
        or getattr(project, "supervision_org", None) or ""
    ).strip()
    opinion = str(c.get("supervision_opinion") or c.get("review_opinion") or "").strip()
    review_date = c.get("review_date") or c.get("recheck_date")
    if not opinion and not review_date:
        raise MissingRequiredError(
            ["reviewOpinion/reviewDate（该通知单还没填监理复查意见，没有本方要推的内容）"],
            "033",
        )
    src = await _reply_src_id(db, doc.id, "033")
    inspector, _ = await _reply_reviewers(db, doc.project_id)
    payload = map_sup033_notice_reply(
        {"id": src},
        project_code=project_code, project_name=project_name,
        review_org_name=org_name or None,
        review_user=inspector,
        review_opinion=opinion or None,
        review_date=review_date,
        update_code=await load_push_code(db, "033", doc.id),
        photo_urls=[public_file_url(u) for u in (doc.attached_images or [])],
    )
    result = await push_payload(SUP_ENDPOINTS["033"], payload)
    return await _finish_push(db, "033", doc.id, result, src_id=src)


async def _order_sign_user(
    db: AsyncSession, project_id: int | None,
) -> tuple[str, str]:
    """工程指令类签发人 = 项目主岗总监理工程师（缺失直接拒推，不拿创建人顶替）。"""
    chief = await project_role_user(
        db, project_id, (CHIEF_SUPERVISOR_ROLE, DEPUTY_CHIEF_ROLE),
    )
    if chief is None:
        raise MissingRequiredError(
            ["signUserCode/signUserName"
             "（本项目总监/总监代表未登记或未绑定穗建通，无法签发工程指令）"],
            "SIGN",
        )
    return chief.name, chief.code


def _doc_org_and_project(doc: Document) -> tuple[str, str]:
    """文书里的监理机构名称 + 工程名称（有则带）。"""
    c = doc.content or {}
    org = str(
        c.get("supervision_org") or c.get("supervisor_org")
        or c.get("issue_org_name") or ""
    ).strip()
    pname = str(c.get("project_name") or "").strip()
    return org, pname


def _is_form(doc: Document, code: str) -> bool:
    return str(doc.form_code or "") == code


async def _push_engineering_start(
    db: AsyncSession, doc: Document, project_code: str, project_name: str,
) -> PushResult:
    """SUP-034 工程开工令：instructionType 固定 START，签发人取项目总监。"""
    if not _is_form(doc, "gd_b_210_kaigong"):
        raise MissingRequiredError(["form_code（必须是工程开工令 GD-B-210）"], "034")
    sign_name, sign_code = await _order_sign_user(db, doc.project_id)
    project = await db.get(Project, doc.project_id) if doc.project_id else None
    c = doc.content or {}
    org, cname = _doc_org_and_project(doc)
    payload = map_sup034_engineering_order_start(
        {"id": doc.id, "content_json": c},
        project_code=project_code, project_name=cname or project_name,
        sign_user_code=sign_code, sign_user_name=sign_name,
        issue_org_name=org or getattr(project, "supervision_org", None),
        recipient=str(c.get("to_unit") or "").strip() or None,
        start_date=c.get("start_date"),
        issue_date=c.get("date") or doc.created_at,
        update_code=await load_push_code(db, "034", doc.id),
        photo_urls=[public_file_url(u) for u in (doc.attached_images or [])],
    )
    result = await push_payload(SUP_ENDPOINTS["034"], payload)
    return await _finish_push(db, "034", doc.id, result)


async def _push_engineering_stop(
    db: AsyncSession, doc: Document, project_code: str, project_name: str,
) -> PushResult:
    """SUP-035 暂时停止施工通知：企业取参建监理节点，签发人取项目总监。"""
    if not _is_form(doc, "gd_b_211_zanting"):
        raise MissingRequiredError(["form_code（必须是工程暂停令 GD-B-211）"], "035")
    sign_name, sign_code = await _order_sign_user(db, doc.project_id)
    codes = await resolve_enterprises(project_code)
    if not codes.supervision:
        raise MissingRequiredError(
            ["enterpriseCode（本监理单位未在参建信息入档）"], "035")
    project = await db.get(Project, doc.project_id) if doc.project_id else None
    c = doc.content or {}
    org, cname = _doc_org_and_project(doc)
    payload = map_sup035_engineering_order_stop(
        {"id": doc.id, "content_json": c},
        project_code=project_code, project_name=cname or project_name,
        enterprise_code=codes.supervision,
        sign_user_code=sign_code, sign_user_name=sign_name,
        issue_org_name=org or getattr(project, "supervision_org", None),
        recipient=str(c.get("to_unit") or "").strip() or None,
        notice_no=str(doc.doc_number or c.get("doc_number") or "").strip() or None,
        hazard_content=str(c.get("reason") or "").strip() or None,
        stop_time=c.get("suspend_start"),
        stop_part=str(c.get("part") or "").strip() or None,
        rectify_requirements=str(c.get("requirement") or "").strip() or None,
        notice_date=c.get("date") or doc.created_at,
        update_code=await load_push_code(db, "035", doc.id),
        photo_urls=[public_file_url(u) for u in (doc.attached_images or [])],
    )
    result = await push_payload(SUP_ENDPOINTS["035"], payload)
    return await _finish_push(db, "035", doc.id, result)


async def _push_contact_sheet(
    db: AsyncSession, doc: Document, project_code: str, project_name: str,
) -> PushResult:
    """SUP-036 安全监理工作联系单：subject/content 必填，签发人取项目总监。"""
    if not _is_form(doc, "gdaq_30307_lianxi"):
        raise MissingRequiredError(
            ["form_code（必须是安全监理工作联系单 GDAQ30307）"], "036")
    sign_name, sign_code = await _order_sign_user(db, doc.project_id)
    codes = await resolve_enterprises(project_code)
    if not codes.supervision:
        raise MissingRequiredError(
            ["enterpriseCode（本监理单位未在参建信息入档）"], "036")
    project = await db.get(Project, doc.project_id) if doc.project_id else None
    c = doc.content or {}
    org, cname = _doc_org_and_project(doc)
    subject = str(c.get("subject") or "").strip()
    content = "；".join(
        x for x in (str(c.get("safety_issue") or "").strip(),
                    str(c.get("requirement") or "").strip()) if x
    )
    if not content:
        content = subject  # 正文没单列时用事由兜底，避免空 content 被平台拒收
    payload = map_sup036_contact_sheet(
        {"id": doc.id, "content_json": c},
        project_code=project_code, project_name=cname or project_name,
        enterprise_code=codes.supervision,
        sign_user_code=sign_code, sign_user_name=sign_name,
        subject=subject, content=content,
        issue_org_name=org or getattr(project, "supervision_org", None),
        recipient=str(c.get("to_unit") or "").strip() or None,
        contact_date=c.get("date") or doc.created_at,
        update_code=await load_push_code(db, "036", doc.id),
        photo_urls=[public_file_url(u) for u in (doc.attached_images or [])],
    )
    result = await push_payload(SUP_ENDPOINTS["036"], payload)
    return await _finish_push(db, "036", doc.id, result)


async def _push_change_ledger(
    db: AsyncSession, doc: Document, project_code: str, project_name: str,
) -> PushResult:
    """SUP-037 工程变更台账：登记人取文书创建人，序号取变更编号末尾或文档 id。"""
    if str(doc.form_code or "") != "gd_b_218_biangeng":
        raise MissingRequiredError(["form_code（必须是工程变更台账 GD-B-218）"], "037")
    registrar_name, registrar_code = await _record_identity(db, doc.creator_id)
    project = await db.get(Project, doc.project_id) if doc.project_id else None
    c = doc.content or {}
    pname = str(c.get("project_name") or "").strip() or project_name
    payload = map_sup037_change_ledger(
        {"id": doc.id, "content_json": c},
        project_code=project_code, project_name=pname,
        seq_no=c.get("change_no") or doc.id,
        register_user_code=registrar_code, register_user_name=registrar_name,
        update_code=await load_push_code(db, "037", doc.id),
        received_date=c.get("date"),
        change_content=str(c.get("summary") or "").strip() or None,
        change_order_no=str(c.get("change_no") or doc.doc_number or "").strip() or None,
        change_professional=str(c.get("propose_unit") or "").strip() or None,
    )
    result = await push_payload(SUP_ENDPOINTS["037"], payload)
    return await _finish_push(db, "037", doc.id, result)


async def _push_weekly_report(
    db: AsyncSession, doc: Document, project_code: str, project_name: str,
) -> PushResult:
    """SUP-038 施工安全监理周报：编制人=创建人，总监审签=项目主岗总监。"""
    form = str(doc.form_code or "")
    if form not in ("gd_b_223_zhoubao", "aqsz_2_2_anquan_rizhi"):
        raise MissingRequiredError(["form_code（必须是监理周报 GD-B-223）"], "038")
    compile_name, compile_code = await _record_identity(db, doc.creator_id)
    chief = await project_role_user(
        db, doc.project_id, (CHIEF_SUPERVISOR_ROLE, DEPUTY_CHIEF_ROLE),
    )
    if chief is None:
        raise MissingRequiredError(
            ["chiefReviewUserCode/chiefReviewUserName"
             "（本项目总监/总监代表未登记或未绑定穗建通）"], "038")
    project = await db.get(Project, doc.project_id) if doc.project_id else None
    c = doc.content or {}
    pname = str(c.get("project_name") or "").strip() or project_name
    safety_parts = [
        str(c.get("progress") or "").strip(),
        str(c.get("supervision_work") or "").strip(),
    ]
    payload = map_sup038_weekly_report(
        {"id": doc.id, "content_json": c},
        project_code=project_code, project_name=pname,
        week_start=c.get("period_start"), week_end=c.get("period_end"),
        report_week=str(c.get("report_week") or "").strip() or None,
        compile_user_code=compile_code, compile_user_name=compile_name,
        chief_review_user_code=chief.code, chief_review_user_name=chief.name,
        safety_situation="；".join(x for x in safety_parts if x) or None,
        problems_and_handling=str(c.get("problems") or "").strip() or None,
        next_week_focus=str(c.get("next_plan") or "").strip() or None,
        update_code=await load_push_code(db, "038", doc.id),
        photo_urls=[public_file_url(u) for u in (doc.attached_images or [])],
    )
    result = await push_payload(SUP_ENDPOINTS["038"], payload)
    return await _finish_push(db, "038", doc.id, result)


# 文档型接口 → (form_code, 人员岗位取法)
_DOC_PUSH_CONFIG: dict[str, tuple[str, str]] = {
    "039": ("gd_b_222_zhiliang", "chief"),      # 质量事故报告：报告人=总监
    "040": ("gd_b_224_dangangui", "creator"),   # 档案移交：移交人=创建人
    "042": ("gd_b_4_yinzhang", "creator"),      # 印章授权：经办人=创建人
    "043": ("gd_b_28_guihua", "chief"),         # 监理规划：编制人=总监
    "044": ("gd_b_28_xize", "professional"),    # 实施细则：编制人=专监
    "045": ("gd_b_29_shencha", "chief"),        # 机构审查：审查人=总监
}


async def _doc_person(
    db: AsyncSession, doc: Document, mode: str,
) -> tuple[str, str] | None:
    """按岗位取人员 (姓名, userCode)；专监/总监取项目主岗，创建人兜底。"""
    if mode == "chief":
        u = await project_role_user(
            db, doc.project_id, (CHIEF_SUPERVISOR_ROLE, DEPUTY_CHIEF_ROLE))
        if u:
            return u.name, u.code
    elif mode == "professional":
        u = await project_role_user(
            db, doc.project_id, (PROFESSIONAL_SUPERVISOR_ROLE,))
        if u:
            return u.name, u.code
    # creator / 主岗缺失时用文书创建人
    name, code = await _record_identity(db, doc.creator_id)
    return name, code


async def _push_document_interface(
    db: AsyncSession, doc: Document, sup: str, project_code: str, project_name: str,
) -> PushResult:
    """文档型接口（039/040/042/043/044/045）统一推送入口。"""
    form_code, person_mode = _DOC_PUSH_CONFIG[sup]
    if str(doc.form_code or "") != form_code:
        raise MissingRequiredError([f"form_code（必须是 {form_code}）"], sup)
    person = await _doc_person(db, doc, person_mode)
    project = await db.get(Project, doc.project_id) if doc.project_id else None
    c = doc.content or {}
    pname = str(c.get("project_name") or "").strip() or project_name
    org = str(
        c.get("supervisor_org") or c.get("supervisor_unit")
        or getattr(project, "supervision_org", None) or ""
    ).strip()
    payload = map_document_interface(
        sup, {"id": doc.id, "content_json": c},
        project_code=project_code, project_name=pname,
        update_code=await load_push_code(db, sup, doc.id),
        org_name=org or None, person=person,
    )
    result = await push_payload(SUP_ENDPOINTS[sup], payload)
    return await _finish_push(db, sup, doc.id, result)


def _doc_record_dict(doc: Document) -> dict[str, Any]:
    """Document（日志/月报）→ mapper 入参 dict（content 键名对齐）。

    状态映射：Document 状态（草稿/待审批/已审批/已归档/已驳回）→ 穗建通
    1/2/3（用 _doc_status_map 转成 WorkRecord 风格的状态词，供 _status_of 读）。
    006 的状态枚举语义错位（1-生成中 2-预览中 3-已归档），数值上复用同一映射。
    """
    content = doc.content or {}
    status_word = {
        DocStatus.DRAFT.value: "草稿",
        DocStatus.PENDING_APPROVAL.value: "已提交",
        DocStatus.APPROVED.value: "已提交",
        DocStatus.ARCHIVED.value: "已归档",
        DocStatus.REJECTED.value: "已驳回",
    }.get(str(doc.status or ""), DocStatus.DRAFT.value)
    return {
        "id": doc.id, "status": status_word, "record_date": content.get("date"),
        "section": doc.section, "weather": doc.weather or content.get("weather_morning"),
        "work_content": content.get("construction_progress"),
        "problems": content.get("problems_section"), "treatment": None, "remark": None,
        "doc_number": doc.doc_number,
        "content_json": content,
        "created_at": doc.created_at,
    }


async def _push_document(
    db: AsyncSession, doc: Document, sup_code: str, project_code: str, project_name: str,
) -> PushResult:
    user_name, user_code = await _record_identity(db, doc.creator_id)
    update_code = await load_push_code(db, sup_code, doc.id)
    rec = _doc_record_dict(doc)
    urls = [public_file_url(u) for u in (doc.attached_images or [])]
    if sup_code == "006":
        payload = map_sup006(
            rec, project_code=project_code, project_name=project_name,
            user_name=user_name, user_code=user_code, update_code=update_code,
            created_time=doc.created_at, updated_time=doc.updated_at, photo_urls=urls,
        )
        result = await push_payload(SUP_ENDPOINTS["006"], payload)
    elif sup_code == "007":
        content = doc.content or {}
        payload = map_sup007(
            rec, project_code=project_code, project_name=project_name,
            user_name=user_name, user_code=user_code, update_code=update_code,
            report_month=str(content.get("period") or content.get("report_period") or ""),
            created_time=doc.created_at, updated_time=doc.updated_at,
            attachment_urls=urls,
        )
        result = await push_payload(SUP_ENDPOINTS["007"], payload)
    else:
        raise HTTPException(400, f"SUP-{sup_code} 不支持从文书推送")
    return await _finish_push(db, sup_code, doc.id, result)


def _wrap_push_error(exc: Exception, sup_code: str, rid: int, title: str) -> PushReplyItem:
    if isinstance(exc, MissingRequiredError):
        error = f"必填字段缺失（记录数据不齐，补齐后再推）：{exc}"
    elif isinstance(exc, PushNotConfiguredError):
        error = f"凭证未配置：{exc}"
    else:
        error = f"推送异常：{exc}"
    return PushReplyItem(sup_code=sup_code, sup_label=SUP_LABELS.get(sup_code, sup_code),
                         record_id=rid, record_title=title, ok=False, error=error)


def _ok_item(result: PushResult, sup_code: str, rid: int, title: str) -> PushReplyItem:
    return PushReplyItem(sup_code=sup_code, sup_label=SUP_LABELS.get(sup_code, sup_code),
                         record_id=rid, record_title=title, ok=True, status=result.status)


@router.post("/one", response_model=PushReply)
async def push_one(
    req: PushOneRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """按记录推送（管理端「推送到穗建通」按钮）。

    权限口径：settings（总监/公司级）。推送要落到具体项目的编码映射上，
    公司级「全部项目」视角下先拒绝——先切到具体项目再推。
    """
    if not user.has_permission("settings"):
        raise HTTPException(403, "推送穗建通需要系统设置权限（总监/管理员）")
    project_id = require_project_id(user)
    code = project_code_for(project_id)
    if not code:
        raise HTTPException(400, "本项目未配置穗建通项目编码（SZCJ_PROJECT_CODES）")
    project = await db.get(Project, project_id)
    project_name = project.name if project else ""

    sup, rid = req.sup_code, req.record_id
    if sup in RETIRED_SUP_CODES:
        raise HTTPException(400, RETIRED_SUP_CODES[sup])
    title = f"{SUP_LABELS.get(sup)}#{rid}"
    try:
        if sup in ("001", "002", "005", "012"):
            r = await db.get(WorkRecord, rid)
            if not r or not can_read_project(r.project_id, user):
                raise HTTPException(404, "工作记录不存在")
            result = await _push_workrecord(db, r, sup, code, project_name)
        elif sup == "003":
            p = await db.get(ParallelInspection, rid)
            if not p or not can_read_project(p.project_id, user):
                raise HTTPException(404, "平行检验记录不存在")
            result = await _push_parallel(db, p, code)
        elif sup in ("006", "007"):
            doc = await db.get(Document, rid)
            if not doc or not can_read_project(doc.project_id, user):
                raise HTTPException(404, "文书不存在")
            result = await _push_document(db, doc, sup, code, project_name)
        elif sup == "013":
            h = await db.get(Hazard, rid)
            if not h or not can_read_project(h.project_id, user):
                raise HTTPException(404, "隐患记录不存在")
            result = await _push_hazard(db, h, code, project_name)
        elif sup == "014":
            doc = await db.get(Document, rid)
            if not doc or not can_read_project(doc.project_id, user):
                raise HTTPException(404, "文书不存在")
            if doc.doc_type != DocType.RECTIFICATION.value:
                raise HTTPException(
                    400, f"SUP-014 只推安全隐患整改通知单（当前文书类型：{doc.doc_type}）")
            result = await _push_rectify_notice(db, doc, code, project_name)
        elif sup == "025":
            q = await db.get(QualityHazard, rid)
            if not q or not can_read_project(q.project_id, user):
                raise HTTPException(404, "质量问题记录不存在")
            result = await _push_quality_hazard(db, q, code, project_name)
        elif sup == "026":
            doc = await db.get(Document, rid)
            if not doc or not can_read_project(doc.project_id, user):
                raise HTTPException(404, "文书不存在")
            if doc.doc_type != DocType.NOTICE_QUALITY.value:
                raise HTTPException(
                    400, f"SUP-026 只推监理通知单（当前文书类型：{doc.doc_type}）")
            result = await _push_quality_notice(db, doc, code, project_name)
        elif sup == "027":
            r = await db.get(WorkRecord, rid)
            if not r or not can_read_project(r.project_id, user):
                raise HTTPException(404, "工作记录不存在")
            from app.services.form_routing import record_is_weida
            if not record_is_weida(r):
                raise HTTPException(
                    400, f"SUP-027 只推危大工程巡视（当前记录类型：{r.record_type}）")
            result = await _push_patrol_inspection(db, r, code, project_name)
        elif sup == "028":
            doc = await db.get(Document, rid)
            if not doc or not can_read_project(doc.project_id, user):
                raise HTTPException(404, "文书不存在")
            if doc.doc_type != DocType.SUPERVISION_LOG.value:
                raise HTTPException(
                    400, f"SUP-028 只推安全监理日志（当前文书类型：{doc.doc_type}）")
            result = await _push_safety_log(db, doc, code, project_name)
        elif sup == "030":
            doc = await db.get(Document, rid)
            if not doc or not can_read_project(doc.project_id, user):
                raise HTTPException(404, "文书不存在")
            if doc.doc_type != DocType.RECTIFY_REPLY.value:
                raise HTTPException(
                    400, f"SUP-030 只推安全隐患整改回复单（当前文书类型：{doc.doc_type}）")
            result = await _push_rectify_reply_form(db, doc, code, project_name)
        elif sup == "031":
            h = await db.get(Hazard, rid)
            if not h or not can_read_project(h.project_id, user):
                raise HTTPException(404, "隐患记录不存在")
            result = await _push_hazard_reply(db, h, code, project_name)
        elif sup == "032":
            q = await db.get(QualityHazard, rid)
            if not q or not can_read_project(q.project_id, user):
                raise HTTPException(404, "质量问题记录不存在")
            result = await _push_quality_reply(db, q, code, project_name)
        elif sup == "033":
            doc = await db.get(Document, rid)
            if not doc or not can_read_project(doc.project_id, user):
                raise HTTPException(404, "文书不存在")
            if doc.doc_type != DocType.NOTICE_QUALITY.value:
                raise HTTPException(
                    400, f"SUP-033 只推监理通知单的回复（当前文书类型：{doc.doc_type}）")
            result = await _push_notice_reply(db, doc, code, project_name)
        elif sup in ("034", "035", "036"):
            doc = await db.get(Document, rid)
            if not doc or not can_read_project(doc.project_id, user):
                raise HTTPException(404, "文书不存在")
            handler = {
                "034": _push_engineering_start,
                "035": _push_engineering_stop,
                "036": _push_contact_sheet,
            }[sup]
            result = await handler(db, doc, code, project_name)
        elif sup in ("037", "038"):
            doc = await db.get(Document, rid)
            if not doc or not can_read_project(doc.project_id, user):
                raise HTTPException(404, "文书不存在")
            handler = {
                "037": _push_change_ledger,
                "038": _push_weekly_report,
            }[sup]
            result = await handler(db, doc, code, project_name)
        elif sup in ("039", "040", "042", "043", "044", "045"):
            doc = await db.get(Document, rid)
            if not doc or not can_read_project(doc.project_id, user):
                raise HTTPException(404, "文书不存在")
            result = await _push_document_interface(db, doc, sup, code, project_name)
        elif sup == "029":
            m = await db.get(MeetingMinute, rid)
            if not m or not can_read_project(m.project_id, user):
                raise HTTPException(404, "会议纪要不存在")
            result = await _push_meeting_minutes(db, m, code, project_name)
        else:
            raise HTTPException(400, f"未知 SUP 接口：{sup}")
    except HTTPException:
        raise
    except MissingRequiredError as exc:
        return PushReply(total=1, succeeded=0, failed=1, detail=str(exc),
                         items=[_wrap_push_error(exc, sup, rid, title)],
                         failures=[_wrap_push_error(exc, sup, rid, title)])
    except PushNotConfiguredError as exc:
        return PushReply(total=1, succeeded=0, failed=1, not_configured=True, detail=str(exc),
                         items=[_wrap_push_error(exc, sup, rid, title)],
                         failures=[_wrap_push_error(exc, sup, rid, title)])
    except Exception as exc:  # noqa: BLE001 - 单条失败不影响整批回执
        logger.exception("SUP-%s 推送记录 %s 失败", sup, rid)
        return PushReply(total=1, succeeded=0, failed=1, detail=str(exc),
                         items=[_wrap_push_error(exc, sup, rid, title)],
                         failures=[_wrap_push_error(exc, sup, rid, title)])
    item = _ok_item(result, sup, rid, title)
    return PushReply(total=1, succeeded=1, failed=0, items=[item])


@router.post("/range", response_model=PushReply)
async def push_range(
    req: PushRangeRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """按日期范围批量推当前项目（近 7 天缺省）；同批共用一次参建信息查询。"""
    with enterprise_cache_scope():
        return await _push_range_impl(req, user, db)


async def _push_range_impl(
    req: PushRangeRequest, user: User, db: AsyncSession,
) -> PushReply:
    """按日期范围批量推当前项目（近 7 天缺省）。

    分桶取数：巡视/旁站/验收/见证走 WorkRecord，平行检验走 ParallelInspection，
    日志/月报走 Document。逐条推送逐条回执，单条失败不断整批。
    """
    if not user.has_permission("settings"):
        raise HTTPException(403, "推送穗建通需要系统设置权限（总监/管理员）")
    project_id = require_project_id(user)
    code = project_code_for(project_id)
    if not code:
        raise HTTPException(400, "本项目未配置穗建通项目编码（SZCJ_PROJECT_CODES）")
    project = await db.get(Project, project_id)
    project_name = project.name if project else ""

    today = date.today()
    try:
        d_from = date.fromisoformat(req.date_from) if req.date_from else today.fromordinal(today.toordinal() - 6)
        d_to = date.fromisoformat(req.date_to) if req.date_to else today
    except ValueError as exc:
        raise HTTPException(400, f"日期格式错误（需 yyyy-MM-dd）：{exc}") from exc
    if d_from > d_to:
        raise HTTPException(400, "date_from 晚于 date_to")

    retired = [s for s in req.sup_codes if s in RETIRED_SUP_CODES]
    if retired:
        raise HTTPException(400, "；".join(RETIRED_SUP_CODES[s] for s in dict.fromkeys(retired)))
    sups = [s for s in req.sup_codes if s in SUP_ENDPOINTS]
    if not sups:
        raise HTTPException(400, "sup_codes 为空或全非法")

    not_configured = False
    items: list[PushReplyItem] = []
    failures: list[PushReplyItem] = []

    def emit(result: PushResult | None, sup: str, rid: int, title: str, exc: Exception | None = None):
        nonlocal not_configured
        if exc is not None:
            if isinstance(exc, PushNotConfiguredError):
                not_configured = True
            failures.append(_wrap_push_error(exc, sup, rid, title))
            items.append(failures[-1])
            return
        ok = _ok_item(result, sup, rid, title)
        items.append(ok)

    # ---- WorkRecord 桶（001/002/005/012）----
    # 001 与 027 共用 WorkRecord：必须互斥，危大巡视只走 027，普通巡视只走 001，
    # 否则同一批会把危大巡视同时当普通巡视推一遍。
    from app.services.form_routing import record_is_weida

    wr_types = {"001": "巡视", "002": "旁站", "005": "验收", "012": "见证"}
    wanted_types = {t for s, t in wr_types.items() if s in sups}
    if "027" in sups:
        wanted_types |= {"巡视", "危大工程巡视"}
    if wanted_types:
        rows = (await db.execute(
            select(WorkRecord).where(
                WorkRecord.project_id == project_id,
                WorkRecord.record_type.in_(wanted_types),
                WorkRecord.created_at >= datetime.combine(d_from, datetime.min.time()),
                WorkRecord.created_at <= datetime.combine(d_to, datetime.max.time()),
            ).order_by(WorkRecord.id)
        )).scalars().all()
        sups_for_type = {}
        for s, t in wr_types.items():
            if s in sups:
                sups_for_type.setdefault(t, []).append(s)
        for r in rows:
            is_weida = record_is_weida(r)
            for sup in sups_for_type.get(r.record_type, []):
                if sup == "001" and is_weida:
                    continue          # 危大巡视归 027，不重复推普通巡视
                title = f"{SUP_LABELS[sup]}#{r.id}"
                try:
                    result = await _push_workrecord(db, r, sup, code, project_name)
                    emit(result, sup, r.id, title)
                except PushNotConfiguredError as exc:
                    emit(None, sup, r.id, title, exc)
                except MissingRequiredError as exc:
                    emit(None, sup, r.id, title, exc)
                except Exception as exc:  # noqa: BLE001
                    logger.exception("SUP-%s 批量推送记录 %s 失败", sup, r.id)
                    emit(None, sup, r.id, title, exc)
            if "027" in sups and is_weida:
                title = f"{SUP_LABELS['027']}#{r.id}"
                try:
                    result = await _push_patrol_inspection(db, r, code, project_name)
                    emit(result, "027", r.id, title)
                except PushNotConfiguredError as exc:
                    emit(None, "027", r.id, title, exc)
                except MissingRequiredError as exc:
                    emit(None, "027", r.id, title, exc)
                except Exception as exc:  # noqa: BLE001
                    logger.exception("SUP-027 批量推送危大巡视 %s 失败", r.id)
                    emit(None, "027", r.id, title, exc)

    # ---- ParallelInspection 桶（003）----
    if "003" in sups:
        rows = (await db.execute(
            select(ParallelInspection).where(
                ParallelInspection.project_id == project_id,
                ParallelInspection.created_at >= datetime.combine(d_from, datetime.min.time()),
                ParallelInspection.created_at <= datetime.combine(d_to, datetime.max.time()),
            ).order_by(ParallelInspection.id)
        )).scalars().all()
        for p in rows:
            title = f"平行检验#{p.id}"
            try:
                result = await _push_parallel(db, p, code)
                emit(result, "003", p.id, title)
            except PushNotConfiguredError as exc:
                emit(None, "003", p.id, title, exc)
            except MissingRequiredError as exc:
                emit(None, "003", p.id, title, exc)
            except Exception as exc:  # noqa: BLE001
                logger.exception("SUP-003 批量推送 %s 失败", p.id)
                emit(None, "003", p.id, title, exc)

    # ---- Document 桶（006/007/028）----
    # 006 与 028 共用 DocType.SUPERVISION_LOG，只能靠 form_code 区分；
    # 安全监理日志归 028，其余监理日志归 006，避免同一文书被推成两个接口。
    from app.services.form_routing import safety_log_form_code
    project_obj = await db.get(Project, project_id) if project_id else None
    safety_codes = {
        safety_log_form_code(project_obj), "anquan_jianli_rizhi",
        "aqsz_2_2_anquan_rizhi",
    }
    doc_types = {"006": DocType.SUPERVISION_LOG.value, "007": DocType.MONTHLY.value}
    if "028" in sups:
        doc_types["028"] = DocType.SUPERVISION_LOG.value
    wanted_docs = {s: t for s, t in doc_types.items() if s in sups}
    if wanted_docs:
        rows = (await db.execute(
            select(Document).where(
                Document.project_id == project_id,
                Document.doc_type.in_(set(wanted_docs.values())),
                Document.created_at >= datetime.combine(d_from, datetime.min.time()),
                Document.created_at <= datetime.combine(d_to, datetime.max.time()),
            ).order_by(Document.id)
        )).scalars().all()
        for doc in rows:
            is_safety_log = doc.doc_type == DocType.SUPERVISION_LOG.value \
                and str(doc.form_code or "") in safety_codes
            if is_safety_log:
                targets = ["028"] if "028" in wanted_docs else []
            elif doc.doc_type == DocType.SUPERVISION_LOG.value:
                targets = ["006"] if "006" in wanted_docs else []
            else:
                targets = ["007"] if "007" in wanted_docs else []
            for sup in targets:
                title = f"{doc.title}"
                try:
                    if sup == "028":
                        result = await _push_safety_log(db, doc, code, project_name)
                    else:
                        result = await _push_document(db, doc, sup, code, project_name)
                    emit(result, sup, doc.id, title)
                except PushNotConfiguredError as exc:
                    emit(None, sup, doc.id, title, exc)
                except MissingRequiredError as exc:
                    emit(None, sup, doc.id, title, exc)
                except Exception as exc:  # noqa: BLE001
                    logger.exception("SUP-%s 批量推送文书 %s 失败", sup, doc.id)
                    emit(None, sup, doc.id, title, exc)

    # ---- Hazard 桶（013）----
    if "013" in sups:
        rows = (await db.execute(
            select(Hazard).where(
                Hazard.project_id == project_id,
                Hazard.created_at >= datetime.combine(d_from, datetime.min.time()),
                Hazard.created_at <= datetime.combine(d_to, datetime.max.time()),
            ).order_by(Hazard.id)
        )).scalars().all()
        for h in rows:
            title = f"安全隐患记录#{h.id}"
            try:
                result = await _push_hazard(db, h, code, project_name)
                emit(result, "013", h.id, title)
            except PushNotConfiguredError as exc:
                emit(None, "013", h.id, title, exc)
            except MissingRequiredError as exc:
                emit(None, "013", h.id, title, exc)
            except Exception as exc:  # noqa: BLE001
                logger.exception("SUP-013 批量推送隐患 %s 失败", h.id)
                emit(None, "013", h.id, title, exc)

    # ---- 整改通知文书桶（014）----
    if "014" in sups:
        rows = (await db.execute(
            select(Document).where(
                Document.project_id == project_id,
                Document.doc_type == DocType.RECTIFICATION.value,
                Document.created_at >= datetime.combine(d_from, datetime.min.time()),
                Document.created_at <= datetime.combine(d_to, datetime.max.time()),
            ).order_by(Document.id)
        )).scalars().all()
        for doc in rows:
            title = f"{doc.title}"
            try:
                result = await _push_rectify_notice(db, doc, code, project_name)
                emit(result, "014", doc.id, title)
            except PushNotConfiguredError as exc:
                emit(None, "014", doc.id, title, exc)
            except MissingRequiredError as exc:
                emit(None, "014", doc.id, title, exc)
            except Exception as exc:  # noqa: BLE001
                logger.exception("SUP-014 批量推送整改通知 %s 失败", doc.id)
                emit(None, "014", doc.id, title, exc)

    # ---- 监理通知单文书桶（026）----
    if "026" in sups:
        rows = (await db.execute(
            select(Document).where(
                Document.project_id == project_id,
                Document.doc_type == DocType.NOTICE_QUALITY.value,
                Document.created_at >= datetime.combine(d_from, datetime.min.time()),
                Document.created_at <= datetime.combine(d_to, datetime.max.time()),
            ).order_by(Document.id)
        )).scalars().all()
        for doc in rows:
            title = f"{doc.title}"
            try:
                result = await _push_quality_notice(db, doc, code, project_name)
                emit(result, "026", doc.id, title)
            except PushNotConfiguredError as exc:
                emit(None, "026", doc.id, title, exc)
            except MissingRequiredError as exc:
                emit(None, "026", doc.id, title, exc)
            except Exception as exc:  # noqa: BLE001
                logger.exception("SUP-026 批量推送监理通知单 %s 失败", doc.id)
                emit(None, "026", doc.id, title, exc)

    # ---- 质量问题记录桶（025）----
    if "025" in sups:
        rows = (await db.execute(
            select(QualityHazard).where(
                QualityHazard.project_id == project_id,
                QualityHazard.created_at >= datetime.combine(d_from, datetime.min.time()),
                QualityHazard.created_at <= datetime.combine(d_to, datetime.max.time()),
            ).order_by(QualityHazard.id)
        )).scalars().all()
        for q in rows:
            title = f"质量问题记录#{q.id}"
            try:
                result = await _push_quality_hazard(db, q, code, project_name)
                emit(result, "025", q.id, title)
            except PushNotConfiguredError as exc:
                emit(None, "025", q.id, title, exc)
            except MissingRequiredError as exc:
                emit(None, "025", q.id, title, exc)
            except Exception as exc:  # noqa: BLE001
                logger.exception("SUP-025 批量推送质量问题记录 %s 失败", q.id)
                emit(None, "025", q.id, title, exc)

    # ---- 会议纪要桶（029）----
    if "029" in sups:
        rows = (await db.execute(
            select(MeetingMinute).where(
                MeetingMinute.project_id == project_id,
                MeetingMinute.created_at >= datetime.combine(d_from, datetime.min.time()),
                MeetingMinute.created_at <= datetime.combine(d_to, datetime.max.time()),
            ).order_by(MeetingMinute.id)
        )).scalars().all()
        for m in rows:
            title = f"会议纪要#{m.id} {m.title}"
            try:
                result = await _push_meeting_minutes(db, m, code, project_name)
                emit(result, "029", m.id, title)
            except PushNotConfiguredError as exc:
                emit(None, "029", m.id, title, exc)
            except MissingRequiredError as exc:
                emit(None, "029", m.id, title, exc)
            except Exception as exc:  # noqa: BLE001
                logger.exception("SUP-029 批量推送会议纪要 %s 失败", m.id)
                emit(None, "029", m.id, title, exc)

    # ---- 整改回复桶（030/031/032/033）----
    # 这些接口只推本方「复查/审核」这一侧，且要求上游编码与源 id 都已登记；
    # 按 date_from..date_to 取候选，逐条推送时再由各推函数做完整性校验。
    def _in_window(dt) -> bool:
        return bool(dt) and d_from <= dt.date() <= d_to

    if "030" in sups:
        rows = (await db.execute(
            select(Document).where(
                Document.project_id == project_id,
                Document.doc_type == DocType.RECTIFY_REPLY.value,
            ).order_by(Document.id)
        )).scalars().all()
        for doc in rows:
            if not _in_window(doc.updated_at or doc.created_at):
                continue
            title = f"{doc.title}"
            try:
                emit(await _push_rectify_reply_form(db, doc, code, project_name),
                     "030", doc.id, title)
            except (PushNotConfiguredError, MissingRequiredError) as exc:
                emit(None, "030", doc.id, title, exc)
            except Exception as exc:  # noqa: BLE001
                logger.exception("SUP-030 批量推送整改回复 %s 失败", doc.id)
                emit(None, "030", doc.id, title, exc)

    if "031" in sups:
        rows = (await db.execute(
            select(Hazard).where(Hazard.project_id == project_id).order_by(Hazard.id)
        )).scalars().all()
        for h in rows:
            if not _in_window(h.updated_at):
                continue
            title = f"安全隐患记录#{h.id} 整改回复"
            try:
                emit(await _push_hazard_reply(db, h, code, project_name),
                     "031", h.id, title)
            except (PushNotConfiguredError, MissingRequiredError) as exc:
                emit(None, "031", h.id, title, exc)
            except Exception as exc:  # noqa: BLE001
                logger.exception("SUP-031 批量推送隐患整改回复 %s 失败", h.id)
                emit(None, "031", h.id, title, exc)

    if "032" in sups:
        rows = (await db.execute(
            select(QualityHazard).where(
                QualityHazard.project_id == project_id,
            ).order_by(QualityHazard.id)
        )).scalars().all()
        for q in rows:
            if not _in_window(q.updated_at):
                continue
            title = f"质量问题记录#{q.id} 整改回复"
            try:
                emit(await _push_quality_reply(db, q, code, project_name),
                     "032", q.id, title)
            except (PushNotConfiguredError, MissingRequiredError) as exc:
                emit(None, "032", q.id, title, exc)
            except Exception as exc:  # noqa: BLE001
                logger.exception("SUP-032 批量推送质量问题整改回复 %s 失败", q.id)
                emit(None, "032", q.id, title, exc)

    if "033" in sups:
        rows = (await db.execute(
            select(Document).where(
                Document.project_id == project_id,
                Document.doc_type == DocType.NOTICE_QUALITY.value,
            ).order_by(Document.id)
        )).scalars().all()
        for doc in rows:
            if not _in_window(doc.updated_at or doc.created_at):
                continue
            title = f"{doc.title} 复查"
            try:
                emit(await _push_notice_reply(db, doc, code, project_name),
                     "033", doc.id, title)
            except (PushNotConfiguredError, MissingRequiredError) as exc:
                emit(None, "033", doc.id, title, exc)
            except Exception as exc:  # noqa: BLE001
                logger.exception("SUP-033 批量推送监理复查 %s 失败", doc.id)
                emit(None, "033", doc.id, title, exc)

    # ---- 工程指令/联系单文书桶（034/035/036）----
    # 这些文书 doc_type 都落到「巡视记录」，必须按 form_code 精确筛选，
    # 否则会把普通巡视文书也一锅端推到工程指令接口。
    form_map = {
        "034": "gd_b_210_kaigong",
        "035": "gd_b_211_zanting",
        "036": "gdaq_30307_lianxi",
        "037": "gd_b_218_biangeng",
        "038": "gd_b_223_zhoubao",
        "039": "gd_b_222_zhiliang",
        "040": "gd_b_224_dangangui",
        "042": "gd_b_4_yinzhang",
        "043": "gd_b_28_guihua",
        "044": "gd_b_28_xize",
        "045": "gd_b_29_shencha",
    }
    wanted_forms = {s: f for s, f in form_map.items() if s in sups}
    if wanted_forms:
        rows = (await db.execute(
            select(Document).where(
                Document.project_id == project_id,
                Document.form_code.in_(set(wanted_forms.values())),
                Document.created_at >= datetime.combine(d_from, datetime.min.time()),
                Document.created_at <= datetime.combine(d_to, datetime.max.time()),
            ).order_by(Document.id)
        )).scalars().all()
        handler_map = {
            "034": _push_engineering_start,
            "035": _push_engineering_stop,
            "036": _push_contact_sheet,
            "037": _push_change_ledger,
            "038": _push_weekly_report,
            "039": _push_document_interface,
            "040": _push_document_interface,
            "042": _push_document_interface,
            "043": _push_document_interface,
            "044": _push_document_interface,
            "045": _push_document_interface,
        }
        for doc in rows:
            sup = next(s for s, f in wanted_forms.items() if f == doc.form_code)
            title = f"{doc.title}"
            try:
                if handler_map[sup] is _push_document_interface:
                    result = await _push_document_interface(db, doc, sup, code, project_name)
                else:
                    result = await handler_map[sup](db, doc, code, project_name)
                emit(result, sup, doc.id, title)
            except (PushNotConfiguredError, MissingRequiredError) as exc:
                emit(None, sup, doc.id, title, exc)
            except Exception as exc:  # noqa: BLE001
                logger.exception("SUP-%s 批量推送文书 %s 失败", sup, doc.id)
                emit(None, sup, doc.id, title, exc)

    succeeded = sum(1 for i in items if i.ok)
    return PushReply(
        total=len(items), succeeded=succeeded, failed=len(items) - succeeded,
        not_configured=not_configured,
        detail=(f"已推送 {succeeded}/{len(items)} 条到穗建通（{d_from} ~ {d_to}）"
                if items else f"该日期范围没有可推送的记录（{d_from} ~ {d_to}）"),
        items=items, failures=failures,
    )


@router.get("/status")
async def push_status(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """推送就绪状态（前端按钮门控）：凭证是否配齐 + 当前项目编码映射。"""
    configured = bool(
        settings.szcj_push_base_url and settings.szcj_app_code
        and (settings.szcj_client_id and settings.szcj_client_secret
             or settings.szcj_bearer_token)
    )
    project_id = getattr(user, "project_id", None)
    return {
        "configured": configured,
        "sup_codes": [
            {"code": c, "label": SUP_LABELS[c], "endpoint": SUP_ENDPOINTS[c]}
            for c in SUP_ENDPOINTS
        ],
        "retired_sup_codes": [
            {"code": c, "reason": reason} for c, reason in RETIRED_SUP_CODES.items()
        ],
        "project_code": project_code_for(project_id) if project_id else "",
        "hint": "" if configured else
        "凭证未配置：联系穗建通运营下发 client_id/client_secret（OAuth2 取 token）与 appCode/地址后填 env",
    }


# ---------------------------------------------------------------------------
# 查询：核对平台已推送记录 + 把平台编码回写到本地定位码表
# ---------------------------------------------------------------------------

class QueryReplyItem(BaseModel):
    platform_code: str            # 平台编码（字段名随实体不同，见 code_field）
    code_field: str
    src_id: str = ""
    data: dict[str, Any] = {}


class QueryReply(BaseModel):
    kind: str
    label: str
    total: int = 0
    page_num: int = 1
    page_size: int = 20
    items: list[QueryReplyItem] = []
    error: str = ""


class QuerySyncRequest(BaseModel):
    record_id: int                # 本地记录主键
    src_id: str | None = None     # 推送时的 id；缺省取本地记录 id


class QuerySyncReply(BaseModel):
    kind: str
    record_id: int
    platform_code: str = ""
    code_field: str = ""
    error: str = ""


class ProjectDetailReply(BaseModel):
    project_code: str
    project_info: dict[str, Any] = {}
    enterprises: list[dict[str, Any]] = []
    supervision_enterprise_code: str = ""
    supervision_enterprise_name: str = ""
    error: str = ""


def _query_project_code(user: User) -> str:
    """查询与推送同权限口径：settings + 明确项目（公司级「全部项目」不查）。"""
    if not user.has_permission("settings"):
        raise HTTPException(403, "查询穗建通需要系统设置权限（总监/管理员）")
    project_id = require_project_id(user)
    code = project_code_for(project_id)
    if not code:
        raise HTTPException(400, "本项目未配置穗建通项目编码（SZCJ_PROJECT_CODES）")
    return code


@router.get("/query/project_detail", response_model=ProjectDetailReply)
async def query_project_info(
    user: User = Depends(get_current_user),
):
    """项目参建信息：返回参建企业与「本监理单位」企业编码。

    隐患/质量问题/整改通知/通知单推送都要求 `enterpriseCode` 或
    `senderEnterpriseCode`，本地没有这一列，统一从这里取，不猜不硬编码。
    """
    project_code = _query_project_code(user)
    try:
        result = await query_project_detail(project_code)
    except PushNotConfiguredError as exc:
        raise HTTPException(503, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    if not result.ok:
        return ProjectDetailReply(project_code=project_code, error=result.error)
    data = result.response.get("data") or {}
    own = supervision_enterprise(data)
    info = data.get("projectInfo") if isinstance(data.get("projectInfo"), dict) else {}
    return ProjectDetailReply(
        project_code=project_code,
        project_info=info,
        enterprises=[
            {
                "enterpriseCode": str(n.get("enterpriseCode") or ""),
                "enterpriseName": str(n.get("enterpriseName") or ""),
                "enterpriseType": str(n.get("enterpriseType") or ""),
                "enterpriseTypeName": str(n.get("enterpriseTypeName") or ""),
            }
            for n in result.items
        ],
        supervision_enterprise_code=own["code"],
        supervision_enterprise_name=own["name"],
        error="" if own["code"] else "平台参建信息中本监理单位未入档（enterpriseCode 为空），无法推送需要企业编码的接口",
    )


@router.get("/query/{kind}", response_model=QueryReply)
async def query_platform_records(
    request: Request,
    kind: str,
    src_id: Optional[str] = None,
    code: Optional[str] = None,
    page_num: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
    order_by: Optional[str] = None,
    order: Optional[str] = None,
    user: User = Depends(get_current_user),
):
    """分页查询平台已推送记录；返回时统一补出 `platform_code` 便于核对。"""
    if kind not in QUERY_ENDPOINTS:
        raise HTTPException(400, f"未知查询接口：{kind}（可选 {', '.join(QUERY_ENDPOINTS)}）")
    project_code = _query_project_code(user)
    # 平台允许「任意推送字段作等值筛选」（文档 cURL 示例用 hazardCode 而非 code），
    # 这里把未显式声明的查询参数原样透传，客户端会过滤保留参数、驼峰字段名不改写。
    reserved = {"src_id", "code", "page_num", "page_size", "order_by", "order"}
    filters = {k: v for k, v in request.query_params.items() if k not in reserved}
    try:
        result = await query_records(
            kind, project_code=project_code, src_id=src_id, code=code,
            page_num=page_num, page_size=page_size, order_by=order_by, order=order,
            filters=filters,
        )
    except PushNotConfiguredError as exc:
        raise HTTPException(503, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return QueryReply(
        kind=kind, label=QUERY_LABELS[kind], total=result.total,
        page_num=result.page_num, page_size=result.page_size,
        items=[
            QueryReplyItem(
                platform_code=query_platform_code(kind, row),
                code_field=QUERY_CODE_FIELDS[kind],
                src_id=str(row.get("srcId") or ""),
                data=row,
            )
            for row in result.items
        ],
        error=result.error,
    )


@router.post("/query/{kind}/sync", response_model=QuerySyncReply)
async def sync_query_code(
    kind: str,
    req: QuerySyncRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """按 srcId 查平台编码并写回 `szcj_push_codes`（后续更新可直接复用）。"""
    if kind not in QUERY_ENDPOINTS:
        raise HTTPException(400, f"未知查询接口：{kind}（可选 {', '.join(QUERY_ENDPOINTS)}）")
    project_code = _query_project_code(user)
    src = (req.src_id or "").strip() or str(req.record_id)
    try:
        result = await query_records(
            kind, project_code=project_code, src_id=src, page_num=1, page_size=1,
        )
    except PushNotConfiguredError as exc:
        raise HTTPException(503, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    if not result.ok:
        return QuerySyncReply(kind=kind, record_id=req.record_id, error=result.error)
    if not result.items:
        return QuerySyncReply(kind=kind, record_id=req.record_id,
                              error=f"平台未查到 srcId={src} 的记录")
    code = query_platform_code(kind, result.items[0])
    if not code:
        return QuerySyncReply(kind=kind, record_id=req.record_id,
                              error=f"平台记录缺少 {QUERY_CODE_FIELDS[kind]}")
    await save_platform_code(db, QUERY_SUP_CODES[kind], req.record_id, code, status="QUERY")
    return QuerySyncReply(
        kind=kind, record_id=req.record_id, platform_code=code,
        code_field=QUERY_CODE_FIELDS[kind],
    )
