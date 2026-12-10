"""只读查询工具（从 agent_tools 拆出）。"""
from __future__ import annotations

from app.services import rag_read_metrics
from app.services.agent_limits import (
    DEFAULT_KNOWLEDGE_READ_CHARS,
    DEFAULT_READ_CHARS,
)

import asyncio
import json
import logging
from typing import Any

from sqlalchemy import select

from app.models.document import Document
from app.models.hazard import Hazard
from app.models.work_record import WorkRecord
from app.services import agent_request_plan
from app.services.agent_tool_base import ToolContext, cite as _cite, need_more as _need_more, ok as _ok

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


async def _knowledge_search(ctx: ToolContext, args: dict) -> dict:
    from app.services import kb_search, rag_index

    query = str(args.get("query") or args.get("keyword") or "").strip()
    if not query:
        return _need_more(["检索关键词"], "想搜什么？给我关键词或一句话。")
    try:
        top_k = max(1, min(int(args.get("top_k") or 5), 10))
    except (TypeError, ValueError):
        top_k = 5
    allowed = set(await kb_search.accessible_kb_ids(ctx.db, int(ctx.user.id)))
    if not allowed:
        return _ok("你还没有可访问的资料库，先把员工总结/报表上传到资料库再搜。")
    kb_id = args.get("kb_id")
    if kb_id not in (None, ""):
        try:
            kb_id = int(kb_id)
        except (TypeError, ValueError):
            return _need_more(["资料库 id"], "资料库 id 不对，给我数字 id 或资料库名称。")
        if kb_id not in allowed:
            return _ok("这个资料库你不能访问。", ok=False)
    raw = await asyncio.to_thread(
        rag_index.search, query, top_k=top_k * 3,
        source_types=(rag_index.SOURCE_TYPE_KNOWLEDGE,),
        kb_id=kb_id if isinstance(kb_id, int) else None,
    )
    results = [item for item in raw if int(item.get("kb_id") or 0) in allowed][:top_k]
    if not results:
        return _ok(f"知识库里没有检索到「{query}」。可以换关键词、缩小资料库范围，或告诉我要找哪份材料。")
    lines = [f"知识库检索「{query}」："]
    citations = []
    for index, item in enumerate(results, 1):
        name = str(item.get("source_name") or item.get("source_id") or "")
        snippet = str(item.get("snippet") or item.get("content") or "").strip()
        lines.append(f"{index}. {name}\n   片段：{snippet[:500]}")
        citations.append({
            "kind": "knowledge",
            "kb_id": item.get("kb_id"),
            "source_name": name,
            "source_id": item.get("source_id"),
            "chunk_id": item.get("chunk_id"),
            "score": item.get("score"),
        })
    return _ok(
        "\n".join(lines),
        citations=citations,
        data={"query": query, "results": results},
    )


async def _knowledge_read(ctx: ToolContext, args: dict) -> dict:
    from app.services import kb_search, rag_index

    source_id = str(args.get("source_id") or "").strip()
    raw_entity = args.get("source_entity_id") or args.get("entity_id")
    entity_id: int | None = None
    if raw_entity not in (None, ""):
        try:
            entity_id = int(raw_entity)
        except (TypeError, ValueError):
            entity_id = None
    if not source_id and entity_id is None:
        return _need_more(
            ["source_id 或 source_entity_id"],
            "要读哪份资料？先用 knowledge_search 拿到 source_id 或 source_entity_id。",
        )
    if entity_id is None and source_id:
        entity_id = await asyncio.to_thread(rag_index.source_entity_id_for, source_id)
    try:
        max_chars = int(args.get("max_chars") or DEFAULT_KNOWLEDGE_READ_CHARS)
    except (TypeError, ValueError):
        max_chars = DEFAULT_KNOWLEDGE_READ_CHARS
    doc = None
    had_entity = entity_id is not None
    if entity_id is not None:
        doc = await asyncio.to_thread(
            rag_index.read_source_by_entity, entity_id, max_chars=max_chars,
        )
        if doc:
            rag_read_metrics.record("entity")
    if not doc and source_id:
        doc = await asyncio.to_thread(rag_index.read_source, source_id, max_chars=max_chars)
        if doc:
            rag_read_metrics.record("fallback" if had_entity else "path")
    if not doc:
        rag_read_metrics.record("missing")
        return _ok("资料库里没有这份文档，可能已删除或索引未更新；可以重新搜索一次。")
    allowed = set(await kb_search.accessible_kb_ids(ctx.db, int(ctx.user.id)))
    if int(doc.get("kb_id") or 0) not in allowed:
        return _ok("这份资料你不能访问。", ok=False)
    resolved_source_id = str(doc.get("source_id") or source_id or "")
    resolved_entity_id = doc.get("source_entity_id") or entity_id
    name = str(doc.get("source_name") or resolved_source_id)
    text = str(doc.get("text") or "")
    return _ok(
        f"《{name}》全文（{doc.get('chunks')} 段）：\n{text[:max_chars]}",
        citations=[{
            "kind": "knowledge",
            "kb_id": doc.get("kb_id"),
            "source_name": name,
            "source_id": resolved_source_id,
            "source_entity_id": resolved_entity_id,
            "chunk_id": None,
        }],
        data={
            "source_id": resolved_source_id,
            "source_entity_id": resolved_entity_id,
            "source_name": name,
            "kb_id": doc.get("kb_id"),
            "chunks": doc.get("chunks"),
        },
    )


async def _kb_template_get(ctx: ToolContext, args: dict) -> dict:
    from app.services.knowledge_compiler import runtime

    result = runtime.template_get(
        str(args.get("record_type") or ""),
        str(args.get("project_type") or "市政"),
    )
    return _ok(result["reply"], ok=result["ok"], data=result["data"],
               citations=result.get("citations") or [])


async def _kb_rule_eval(ctx: ToolContext, args: dict) -> dict:
    from app.services.knowledge_compiler import runtime

    facts = {
        "record_type": str(args.get("record_type") or ""),
        "project_type": str(args.get("project_type") or "市政"),
        "process": str(args.get("process") or ""),
    }
    result = runtime.rule_eval(facts)
    return _ok(result["reply"], data=result["data"], citations=result.get("citations") or [])


async def _kb_validate_draft(ctx: ToolContext, args: dict) -> dict:
    from app.services.knowledge_compiler import runtime

    fields = args.get("fields") or {}
    if isinstance(fields, str):
        try:
            fields = json.loads(fields)
        except ValueError:
            return _need_more(["fields"], "fields 需要是 JSON 对象，例如 {\"工程名称\":\"沙盛四路\"}。")
    if not isinstance(fields, dict):
        return _need_more(["fields"], "fields 需要是 JSON 对象。")
    result = runtime.validate_draft(
        str(args.get("record_type") or ""),
        fields,
        str(args.get("text") or ""),
        str(args.get("project_type") or "市政"),
    )
    return _ok(result["reply"], ok=result["ok"], data=result["data"],
               citations=result.get("citations") or [])


async def _kb_record_resolve(ctx: ToolContext, args: dict) -> dict:
    from app.services.knowledge_compiler import runtime

    text = str(args.get("text") or args.get("message") or "").strip()
    if not text:
        return _need_more(["材料或工序描述"], "给我一段材料/工序，我再判断记录类型。")
    result = runtime.record_resolve(text)
    return _ok(result["reply"], ok=result["ok"], data=result["data"],
               citations=result.get("citations") or [])


async def _kb_process_path(ctx: ToolContext, args: dict) -> dict:
    from app.services.knowledge_compiler import runtime

    start = str(args.get("start") or "").strip()
    result = runtime.process_path(start)
    return _ok(result["reply"], ok=result["ok"], data=result["data"],
               citations=result.get("citations") or [])


async def _kb_knowledge_query(ctx: ToolContext, args: dict) -> dict:
    from app.services.knowledge_compiler import runtime

    kind = str(args.get("kind") or "").strip()
    filters = args.get("filters") or {}
    if isinstance(filters, str):
        try:
            filters = json.loads(filters)
        except ValueError:
            return _need_more(["filters"], "filters 需要是 JSON 对象。")
    if not isinstance(filters, dict):
        return _need_more(["filters"], "filters 需要是 JSON 对象。")
    result = runtime.knowledge_query(kind, filters, int(args.get("limit") or 20))
    return _ok(result["reply"], ok=result["ok"], data=result["data"],
               citations=result.get("citations") or [])


async def _kb_case_match(ctx: ToolContext, args: dict) -> dict:
    from app.services.knowledge_compiler import runtime

    result = runtime.case_match(
        str(args.get("process") or ""),
        str(args.get("record_type") or ""),
        str(args.get("text") or ""),
        int(args.get("limit") or 5),
    )
    return _ok(result["reply"], ok=result["ok"], data=result["data"],
               citations=result.get("citations") or [])


async def _kb_text_search(ctx: ToolContext, args: dict) -> dict:
    from app.services.knowledge_compiler import runtime

    result = runtime.text_search(str(args.get("query") or ""), int(args.get("limit") or 10))
    return _ok(result["reply"], ok=result["ok"], data=result["data"],
               citations=result.get("citations") or [])


async def _kb_read_source(ctx: ToolContext, args: dict) -> dict:
    from app.services.knowledge_compiler import runtime

    line = args.get("line")
    row = args.get("row")
    result = runtime.read_source(
        str(args.get("doc") or ""),
        int(line) if line is not None and str(line).isdigit() else None,
        str(args.get("sheet") or ""),
        int(row) if row is not None and str(row).isdigit() else None,
        int(args.get("limit") or 20),
    )
    return _ok(result["reply"], ok=result["ok"], data=result["data"],
               citations=result.get("citations") or [])


async def _kb_table_query(ctx: ToolContext, args: dict) -> dict:
    from app.services.knowledge_compiler import runtime

    result = runtime.table_query(
        str(args.get("query") or ""),
        str(args.get("sheet") or ""),
        int(args.get("limit") or 20),
    )
    return _ok(result["reply"], ok=result["ok"], data=result["data"],
               citations=result.get("citations") or [])


async def _kb_approval_get(ctx: ToolContext, args: dict) -> dict:
    from app.services.knowledge_compiler import runtime

    result = runtime.approval_get(
        str(args.get("kind") or ""),
        str(args.get("query") or ""),
        int(args.get("limit") or 10),
    )
    return _ok(result["reply"], ok=result["ok"], data=result["data"],
               citations=result.get("citations") or [])


async def _kb_approval_decide(ctx: ToolContext, args: dict) -> dict:
    from app.services.knowledge_compiler import runtime

    result = runtime.approval_decide(
        str(args.get("record_type") or ""),
        str(args.get("project_type") or ""),
        args.get("facts") if isinstance(args.get("facts"), dict) else {},
    )
    return _ok(result["reply"], ok=result["ok"], data=result["data"],
               citations=result.get("citations") or [])


async def _read_spill(ctx: ToolContext, args: dict) -> dict:
    from app.services import tool_output

    spill_id = str(args.get("spill_id") or "").strip()
    result = tool_output.read_spill(
        spill_id,
        int(args.get("offset") or 0),
        int(args.get("limit") or DEFAULT_READ_CHARS),
    )
    return _ok(result["reply"], ok=result["ok"], data=result)

logger = logging.getLogger(__name__)


_FORM_LIKE_HINTS = (
    "验收记录", "检查记录", "旁站记录", "记录表", "表格模板", "表式",
    "填写示例", "操作指引", "台账", "本表一式", "工程项目名称",
    "验收部位", "编号：", "填表", "监理通知单", "监理日志", "举牌验收照片",
    "整改通知", "整改回复", "回复单", "隐患整改", "整改通知单",
    "GDAQ30308", "GDAQ20309", "复工",
)


def is_form_like_doc(hit: dict) -> bool:

    blob = " ".join(str(hit.get(k) or "") for k in ("name", "filename", "snippet"))
    return any(hint in blob for hint in _FORM_LIKE_HINTS)








async def search_acceptance_items(ctx: ToolContext, args: dict) -> dict:
    """路线A工具：检索本地验收清单候选（证据来源）。"""
    query = str(
        args.get("query") or args.get("keyword") or args.get("key_process")
        or args.get("section") or ctx.message or ""
    ).strip()
    material = str(args.get("material") or args.get("observation") or args.get("image_summary") or "").strip()
    if material:
        query = (query + " " + material).strip()
    prefer_kind = str(args.get("prefer_kind") or args.get("project_kind") or "").strip() or None
    limit = max(1, min(int(args.get("limit") or 5), 10))
    if not query:
        return _need_more(["query"], "请提供要匹配的关键工序/验收部位，例如“钢筋安装 验收要点”。")
    from app.services import agent_acceptance_scope

    result = agent_acceptance_scope.search_acceptance_items(
        query, project=ctx.project, prefer_kind=prefer_kind, limit=limit,
    )
    items = result.get("items") or []
    if not items:
        return _ok(
            f"未在本地验收清单中命中“{query}”的候选。请补充更具体的工序/部位，或使用 query_regulation 查规范依据。",
            ok=False,
            data=result,
        )
    lines = [f"已匹配到 {len(items)} 个候选工序（仅来自本地验收清单）："]
    for i, item in enumerate(items, 1):
        lines.append(f"{i}. [{item.get('kind')}] {item.get('division')} / {item.get('key_process')}")
        points = item.get("check_points") or []
        for point in points[:3]:
            lines.append(f"   - {point}")
        if len(points) > 3:
            lines.append(f"   - ...共 {len(points)} 条验收要点")
    return _ok("\n".join(lines), data=result, evidence=items)


async def resolve_acceptance_scope(ctx: ToolContext, args: dict) -> dict:
    """路线A工具：LLM基于检索候选理解关键工序与验收范围（无规则兜底猜测）。"""
    message = str(args.get("message") or args.get("query") or ctx.message or "").strip()
    material = str(args.get("material") or args.get("observation") or args.get("image_summary") or "").strip()
    prefer_kind = str(args.get("prefer_kind") or args.get("project_kind") or "").strip() or None
    if not (message or material):
        return _need_more(["message"], "请提供用户描述或现场照片观察，我才能识别关键工序。")
    from app.services import agent_acceptance_scope

    result = await agent_acceptance_scope.resolve_acceptance_scope(
        message=message, material=material, project=ctx.project, prefer_kind=prefer_kind,
    )
    status = str(result.get("status") or "")
    if status == "matched":
        selected = result.get("selected") or {}
        points = selected.get("check_points") or []
        lines = [
            "已基于本地验收清单识别关键工序（证据可追溯）：",
            f"- 工程类型：{selected.get('kind') or result.get('prefer_kind') or '未判定'}",
            f"- 关键工序/部位：{selected.get('key_process') or ''}",
            f"- 分部/分项：{selected.get('division') or ''}",
            f"- 建议验收类型：{selected.get('acceptance_type') or '待确认'}",
            f"- 置信度：{selected.get('confidence')}",
            f"- 来源：{selected.get('source_id')}",
        ]
        if points:
            lines.append("- 验收要点：")
            for point in points[:8]:
                lines.append(f"  - {point}")
            if len(points) > 8:
                lines.append(f"  - ...共 {len(points)} 条（以候选清单为准）")
        missing = result.get("missing_fields") or []
        _FIELD_LABELS = {
            "acceptance_type": "验收类型", "acceptance_target": "验收部位",
            "participants": "参与人员", "result": "验收结果",
            "evidence": "证据材料", "key_process": "关键工序",
        }
        ask_user = str(result.get("ask_user") or "").strip()
        if ask_user:
            lines.append(f"- 建议追问：{ask_user}")
        # 🔴 2026-12-09：用户看到的必须是「要点 + 验收类型候选 + 中文缺口」的完整回执。
        # 原工具 reply 只有字段清单，模型照抄最后一行「建议追问」就把要点和类型丢了。
        # 这里给出可直接复述的成文回执，让模型照抄即得正确呈现（要点来自清单真源，非编造）。
        # 字段名一律中文化，避免模型照抄时把 acceptance_type/time 念给用户。
        user_lines = ["已核出该工序的验收要点，请逐项核对："]
        for point in points[:8]:
            user_lines.append(f"  {point}")
        atype = str(selected.get("acceptance_type") or "").strip()
        # 🔴 2026-12-09：验收要点表即「隐蔽工程实施举牌验收内容」，
        # 命中即按真源带出验收类型，陈述告知而非列候选反问。
        if atype:
            user_lines.append(f"验收类型：{atype}（举牌验收）。")
        # 🔴 验收时间按系统当前时间自动记录，不写具体值、也不当缺口追问。
        user_lines.append("验收时间：按系统当前时间自动记录。")
        # 2026-12-10：参与人员项目默认已带出时陈述告知，不当缺口。
        if str(selected.get("participants") or "").strip() and "participants" not in missing:
            user_lines.append("验收单位及人员：按项目默认配置自动填入。")
        gaps = [_FIELD_LABELS.get(str(x), str(x)) for x in missing
                if str(x) not in ("acceptance_type", "time")]
        if gaps:
            user_lines.append("还需补充：" + "、".join(gaps) + "。")
        lines.append("- 面向用户的回执（照此复述，不要只列字段名）：")
        lines.extend("  " + line for line in user_lines)
        return _ok(
            "\n".join(lines), data=result, evidence=result.get("evidence") or [],
            need_more=[x for x in missing if x != "time"], options={},
        )
    if status == "ambiguous":
        return _ok(str(result.get("ask_user") or "请确认关键工序。"), ok=False, need_more=["key_process_confirmation"], data=result, evidence=[])
    return _ok(str(result.get("ask_user") or "未命中关键工序，请补充信息。"), ok=False, need_more=["key_process", "acceptance_target"], data=result, evidence=[])


async def _query_regulation(ctx: ToolContext, args: dict) -> dict:
    keyword = str(args.get("keyword") or args.get("question") or ctx.message or "").strip()
    if not keyword:
        return _need_more(["检索关键词"], "想查哪条规范？例如「模板支撑验收要求」。")

    from app.services import knowledge_service
    guide = None
    try:
        guide = knowledge_service.get_acceptance_guide(keyword)
    except Exception as exc:
        logger.warning("验收指引获取失败: %s", type(exc).__name__)

    FORM_CATEGORIES = {"省统表", "安全监理用表"}
    try:
        hits = knowledge_service.search_by_content(keyword) or []
    except Exception as exc:
        logger.warning("规范检索失败: %s", type(exc).__name__)
        hits = []
    regulation_hits = [
        h for h in hits
        if h.get("category") not in FORM_CATEGORIES and not is_form_like_doc(h)
    ]
    form_hits = [
        h for h in hits
        if h.get("category") in FORM_CATEGORIES or is_form_like_doc(h)
    ]

    topic_hit = bool(
        guide
        and guide.get("regulation_basis")
        and not str(guide["regulation_basis"][0]).startswith("请查询")
    )
    lines: list[str] = []
    citations: list[dict] = []
    if topic_hit:
        lines.append(f"「{keyword}」依据：{'；'.join(guide['regulation_basis'])}")
        if guide.get("key_points"):
            lines.append(f"验收要点：{'；'.join(guide['key_points'])}")
        if guide.get("steps"):
            lines.append("实施步骤：" + " → ".join(guide["steps"]))
        if guide.get("common_violations"):
            lines.append("常见问题：" + "、".join(guide["common_violations"]))
        for m in guide.get("matched_docs", [])[:3]:
            citations.append(_cite(
                len(citations) + 1, "regulation", m,
                sub="关联表式", target="/knowledge-base",
            ))


    if regulation_hits and not topic_hit:
        lines.append(f"与「{keyword}」相关的规范依据（{len(regulation_hits)} 条）：")
        for i, hit in enumerate(regulation_hits[:3], 1):
            name = hit.get("name") or hit.get("filename") or "规范"
            snippet = (hit.get("snippet") or "").strip().replace("\n", " ")
            lines.append(f"{i}. {name}：{snippet[:150]} [[{len(citations) + i}]]")
            citations.append(_cite(
                len(citations) + i, "regulation", str(name),
                sub="规范条文", snippet=snippet[:200], target="/knowledge-base",
                ref_id=hit.get("source_id") or hit.get("filename") or hit.get("name"),
            ))
    if not topic_hit and not regulation_hits:
        if form_hits:
            return _ok(
                f"资料库中与「{keyword}」相关的是表式/示例文件（{len(form_hits)} 份），不是规范条文。"
                "内置规范指引覆盖：模板、混凝土、钢筋、脚手架、深基坑、防水、电气、"
                "安全帽、临边洞口、临时用电；换个主题词再问，或到「资料库」查看表式。"
            )
        return _ok(
            f"没有检索到与「{keyword}」相关的规范条文。内置规范指引覆盖：模板、混凝土、"
            "钢筋、脚手架、深基坑、防水、电气、安全帽、临边洞口、临时用电；"
            "也可到「资料库」手动检索原文。"
        )
    lines.append("完整条文请到「资料库」检索原文。")
    return _ok("\n".join(lines), data={"count": len(regulation_hits)}, citations=citations)
