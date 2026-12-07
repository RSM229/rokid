"""隐患写工具（从 agent_tools 拆出）。"""
from __future__ import annotations

from datetime import datetime

from app.models.document import DocStatus
from app.models.hazard import Hazard, HazardStatus
from app.services.agent_llm_json import llm_json
from app.services.agent_tool_base import ToolContext, need_more as _need_more, ok as _ok
from app.services.audit_log import audit
from app.services.unit_of_work import UnitOfWork


async def _create_hazard(ctx: ToolContext, args: dict) -> dict:
    desc = str(args.get("description") or args.get("content") or args.get("risk") or ctx.message or "").strip()
    if not desc:
        return _need_more(["隐患描述"], "请描述现场情况，例如「楼面积水还有碎石，有滑倒风险」。")

    payload = await llm_json(
        "请把下面这段监理现场描述整理成隐患识别结果 JSON，字段：\n"
        '{"has_hazard": 布尔, "risk_status": "存在隐患"或"未发现隐患", '
        '"risk_category": "类别（如临边防护/临时用电/高处作业/文明施工等，8 字内）", '
        '"top1_risk": "最主要风险（20 字内）", "evidence": ["现场证据，2~4 条"], '
        '"recheck_suggestion": ["复查建议，2~4 条"]}\n'
        "只输出 JSON。\n\n描述：" + desc,
        "你是建筑工程安全隐患识别专家。",
    ) or {}
    risk_status = str(payload.get("risk_status") or "").strip()
    has_hazard = payload.get("has_hazard")
    if has_hazard is None:
        has_hazard = risk_status != "未发现隐患"
    if not risk_status:
        risk_status = "存在隐患" if has_hazard else "未发现隐患"
    evidence = payload.get("evidence") if isinstance(payload.get("evidence"), list) else []
    recheck = payload.get("recheck_suggestion") if isinstance(payload.get("recheck_suggestion"), list) else []
    top1 = str(payload.get("top1_risk") or desc)[:200]

    if not has_hazard:
        return _ok(
            f"按描述判断未发现明显隐患：{desc[:60]}。如确有隐患，请补充区域与具体现象。",
            data={"has_hazard": False},
        )

    hazard = Hazard(
        project_id=ctx.project_id,
        reporter_id=ctx.user.id,
        status=HazardStatus.REPORTED.value,
        risk_status=risk_status,
        risk_category=str(payload.get("risk_category") or "")[:32] or None,
        top1_risk=top1,
        evidence=[str(x)[:200] for x in evidence][:6],
        recheck_suggestion=[str(x)[:200] for x in recheck][:6],
        section=str(args.get("section") or "").strip() or None,
        location=str(args.get("location") or "").strip() or None,
        image_path=str(args.get("image_path") or "").strip() or None,
        remark=f"[聊天录入] {desc[:400]}",
    )
    async with UnitOfWork(ctx.db) as uow:
        ctx.db.add(hazard)
        await uow.flush()
        await audit(ctx.db, ctx.user, "agent_write", {
            "tool": "create_hazard", "entity": "hazard", "id": hazard.id,
        })
        await uow.commit()

    lines = [f"已创建隐患记录 #{hazard.id}｜{hazard.risk_status}"]
    if hazard.risk_category:
        lines.append(f"类别：{hazard.risk_category}")
    lines.append(f"主要风险：{top1}")
    if evidence:
        lines.append("证据：" + "；".join(str(x) for x in evidence[:3]))
    if recheck:
        lines.append("复查建议：" + "；".join(str(x) for x in recheck[:3]))
    if hazard.image_path:
        lines.append("取证影像：已挂 1 张现场照片。")
    else:
        lines.append("提示：文字录入不含取证影像。要补取证照片，请到「隐患识别」页拍一张（自动识别并挂到本条）；也可稍后在隐患详情里补录。")
    return _ok(
        "\n".join(lines),
        card={
            "kind": "hazard", "id": hazard.id, "title": top1,
            "sub": f"{hazard.section or ''} {hazard.location or ''}".strip() or "未填写位置",
            "status": hazard.risk_status, "time": str(datetime.now().date()),
        },
        cards=[{
            "kind": "hazard", "id": hazard.id, "title": top1,
            "sub": (hazard.section or hazard.location or "未填写位置"),
            "status": hazard.risk_status, "time": str(datetime.now().date()),
        }],
        actions=[{"type": "navigate", "label": "查看隐患", "url": "/pages/hazards/index"}],
        undo={"tool": "create_hazard", "entity": "hazard", "id": hazard.id},
        data={"hazard_id": hazard.id},
    )


async def _create_hazard_rectification_doc(ctx: ToolContext, args: dict) -> dict:

    try:
        hazard_id = int(args.get("hazard_id"))
    except (TypeError, ValueError):
        return _need_more(["隐患编号"], "请提供要生成整改通知的隐患编号；先查询隐患列表也可以。")
    if hazard_id <= 0:
        return _need_more(["隐患编号"], "隐患编号必须是正整数，请重新提供。")

    from app.services.hazard_rectification import create_rectification_doc

    result = await create_rectification_doc(
        ctx.db,
        hazard_id=hazard_id,
        project_id=ctx.project_id,
        user=ctx.user,
        deadline=str(args.get("deadline") or "").strip() or None,
    )
    doc_id = int(result["doc_id"])
    hazard = await ctx.db.get(Hazard, hazard_id)
    title = f"安全隐患整改通知单_{hazard.top1_risk if hazard else hazard_id}"
    return _ok(
        f"已从隐患 #{hazard_id} 生成并关联 GDAQ30308 整改通知单 #{doc_id}。文书保持草稿状态，签发/签收信息需按实际业务完成。",
        card={"kind": "document", "id": doc_id, "title": title,
              "sub": "GDAQ30308 安全隐患整改通知", "status": result.get("doc_status", DocStatus.DRAFT.value)},
        cards=[{"kind": "document", "id": doc_id, "title": title,
                "sub": "GDAQ30308 安全隐患整改通知", "status": result.get("doc_status", DocStatus.DRAFT.value)}],
        actions=[{"type": "navigate", "label": "查看整改通知", "url": "/pages/documents/index"},
                 {"type": "navigate", "label": "查看隐患闭环", "url": f"/pages/hazards/index?id={hazard_id}"}],
        data={"doc_id": doc_id, "hazard_id": hazard_id,
              "form_code": "gdaq_30308_yinhuan", "hazard_status": result.get("hazard_status")},
    )


async def _create_hazard_reply_doc(ctx: ToolContext, args: dict) -> dict:

    try:
        hazard_id = int(args.get("hazard_id"))
    except (TypeError, ValueError):
        return _need_more(["隐患编号"], "请提供要生成整改回复单的隐患编号。")
    from app.services.hazard_rectification import create_reply_doc

    result = await create_reply_doc(
        ctx.db,
        hazard_id=hazard_id,
        project_id=ctx.project_id,
        user=ctx.user,
        rectify_desc=str(args.get("rectify_desc") or "").strip() or None,
        rechecker=str(args.get("rechecker") or "").strip() or None,
    )
    return _ok(
        f"已生成并关联隐患 #{hazard_id} 的 GDAQ20309 整改回复单 #{result['doc_id']}；复查尚未发生时不会填入复查人。",
        card={"kind": "document", "id": result["doc_id"], "title": "安全隐患整改回复单", "status": result.get("doc_status", DocStatus.DRAFT.value)},
        data={"doc_id": result["doc_id"], "hazard_id": hazard_id, "form_code": "gdaq_30309_huifu", "hazard_status": result.get("hazard_status")},
    )


async def _recheck_hazard(ctx: ToolContext, args: dict) -> dict:
    try:
        hazard_id = int(args.get("hazard_id"))
    except (TypeError, ValueError):
        return _need_more(["隐患编号"], "请提供要复查的隐患编号。")
    from app.services.hazard_rectification import recheck_hazard

    result = await recheck_hazard(
        ctx.db,
        hazard_id=hazard_id,
        project_id=ctx.project_id,
        user=ctx.user,
        passed=bool(args.get("passed")),
        remark=str(args.get("remark") or "").strip() or None,
    )
    return _ok(
        f"隐患 #{hazard_id} 已完成复查：{('合格，已闭环' if result.get('passed') else '不合格，已驳回整改')}。",
        data=result,
    )
