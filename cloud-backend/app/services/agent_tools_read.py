"""只读查询工具（从 agent_tools 拆出）。"""
from __future__ import annotations

from typing import Any

from sqlalchemy import select

from app.models.document import Document
from app.models.hazard import Hazard
from app.models.work_record import WorkRecord
from app.services import agent_request_plan
from app.services.agent_tool_base import ToolContext, ok as _ok

RECORD_TYPES = tuple(agent_request_plan.RECORD_TYPES) + ("待定",)


def _norm_record_type(value: Any) -> str | None:

    raw = str(value or "").strip()
    if not raw:
        return None
    canonical = agent_request_plan.canonical_record_type(raw)
    if canonical:
        return canonical
    for t in RECORD_TYPES:
        if t in raw:
            return t
    return None


async def _query_work_records(ctx: ToolContext, args: dict) -> dict:

    stmt = select(WorkRecord).where(
        WorkRecord.project_id == ctx.project_id,
        WorkRecord.creator_id == ctx.user.id,
    )
    section = str(args.get("section") or "").strip()
    if section:
        stmt = stmt.where(WorkRecord.section.like(f"%{section}%"))
    keyword = str(args.get("keyword") or "").strip()
    if keyword:
        stmt = stmt.where(WorkRecord.work_content.like(f"%{keyword}%"))
    rtype = str(args.get("record_type") or "").strip()
    if rtype:
        norm = _norm_record_type(rtype)
        if norm:
            stmt = stmt.where(WorkRecord.record_type == norm)
        elif "待定" in rtype:
            stmt = stmt.where(WorkRecord.record_type == "待定")
    total = len((await ctx.db.execute(stmt)).scalars().all())
    rows = (await ctx.db.execute(stmt.order_by(WorkRecord.id.desc()).limit(10))).scalars().all()
    if not rows:
        return _ok("当前项目没有符合条件的工作记录。可以说「记一条巡视：3号楼二层钢筋绑扎，天气晴」。")
    lines = [f"共 {total} 条工作记录，最近 {len(rows)} 条："]
    for r in rows:
        where = " ".join(x for x in (r.section, r.location) if x) or "未填写区域"
        lines.append(f"{r.id}. [{r.record_type}] {where} {r.status}｜{(r.work_content or '')[:40]}")
    return _ok("\n".join(lines), cards=[{
        "kind": "work_record", "id": r.id, "title": f"{r.record_type}记录",
        "sub": " ".join(x for x in (r.section, r.location) if x) or "未填写区域",
        "status": r.status, "time": str(r.record_date or ""),
    } for r in rows], actions=[{"type": "navigate", "label": "查看工作记录", "url": "/pages/work/index"}])


async def _query_hazards(ctx: ToolContext, args: dict) -> dict:
    stmt = select(Hazard).where(Hazard.project_id == ctx.project_id)
    status = str(args.get("status") or "").strip()
    if status:
        stmt = stmt.where(Hazard.status.like(f"%{status}%"))
    section = str(args.get("section") or "").strip()
    if section:
        stmt = stmt.where(Hazard.section.like(f"%{section}%"))
    rows = (await ctx.db.execute(stmt.order_by(Hazard.id.desc()).limit(10))).scalars().all()
    total = len((await ctx.db.execute(stmt)).scalars().all())
    if not rows:
        return _ok("当前项目没有符合条件的隐患记录。")
    lines = [f"共 {total} 条隐患，最近 {len(rows)} 条："]
    for h in rows:
        lines.append(f"{h.id}. {h.risk_status or ''}｜{(h.top1_risk or '')[:40]}｜{h.section or ''} {h.location or ''}｜{h.status}｜闭环阶段：{('已回复' if h.reply_doc_id else '已发整改通知' if (h.rectification_doc_id or h.rectify_doc_id) else '未发整改通知')}")
    return _ok("\n".join(lines), cards=[{
        "kind": "hazard", "id": h.id, "title": h.top1_risk or "隐患",
        "sub": " ".join(x for x in (h.section, h.location) if x) or "未填写位置",
        "status": h.status, "time": str(h.created_at.date() if h.created_at else ""),
    } for h in rows], actions=[{"type": "navigate", "label": "查看隐患", "url": "/pages/hazards/index"}])


async def _query_documents(ctx: ToolContext, args: dict) -> dict:
    stmt = select(Document).where(Document.project_id == ctx.project_id)
    doc_type = str(args.get("doc_type") or args.get("keyword") or "").strip()
    if doc_type:
        stmt = stmt.where(Document.doc_type.like(f"%{doc_type}%"))
    rows = (await ctx.db.execute(stmt.order_by(Document.id.desc()).limit(10))).scalars().all()
    total = len((await ctx.db.execute(stmt)).scalars().all())
    if not rows:
        return _ok("当前项目没有符合条件的文书。可以说「把最后一条记录生成监理日志」。")
    lines = [f"共 {total} 篇文书，最近 {len(rows)} 篇："]
    for d in rows:
        lines.append(f"{d.id}. {d.title}｜{d.doc_type}｜{d.status}｜{d.doc_number or '无编号'}")
    return _ok("\n".join(lines), cards=[{
        "kind": "document", "id": d.id, "title": d.title, "sub": d.doc_type,
        "status": d.status, "time": str(d.created_at.date() if d.created_at else ""),
    } for d in rows], actions=[{"type": "navigate", "label": "查看文书", "url": "/pages/documents/index"}])
