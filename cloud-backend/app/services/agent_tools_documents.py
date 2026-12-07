"""文书生成工具（从 agent_tools 拆出）。"""
from __future__ import annotations

import logging
from datetime import datetime

from sqlalchemy import select

from app.models.document import DocStatus
from app.models.work_record import WorkRecord
from app.services.agent_form_fields import normalize_extra_fields
from app.services.agent_tool_base import ToolContext, need_more as _need_more, ok as _ok
from app.services.agent_tools_provform import resolve_provform_form_code
from app.services.audit_log import audit

logger = logging.getLogger(__name__)


async def _generate_document(ctx: ToolContext, args: dict) -> dict:

    period = str(args.get("period") or "").strip()
    period_map = {"day": "day", "日": "day", "日志": "day", "监理日志": "day",
                  "week": "week", "周": "week", "周报": "week",
                  "month": "month", "月": "month", "月报": "month"}




    form_code = str(args.get("form_code") or "").strip() or None
    if form_code:
        form_code = resolve_provform_form_code(form_code) or form_code
    if period in period_map or form_code == "jianli_riji":
        from app.services.period_report_service import generate_aggregate_doc, now_cn



        if form_code == "jianli_riji":
            diary_date = str(args.get("date") or "").strip()
            try:
                target = (
                    datetime.strptime(diary_date, "%Y-%m-%d").date()
                    if diary_date else now_cn().date()
                )
            except ValueError:
                return _need_more(["date"], "日期格式不对，请给 YYYY-MM-DD 或直接说「生成我的监理日记」。")
            from app.services.daily_diary_service import generate_auto_diary
            try:
                result = await generate_auto_diary(
                    ctx.db, ctx.project_id, ctx.user.id, target,
                    force=False, trigger="agent",
                )
                if result.get("skipped"):
                    return _ok(
                        f"已生成你的监理日记（{target.isoformat()}）："
                        f"#{result.get('doc_id') or '见文书列表'}，此前已有同日成品，未重复建件。"
                        "夜间定时任务会自动生成刚结束自然日的日记。"
                    )
            except (ValueError, RuntimeError, OSError) as exc:
                return _ok(f"监理日记生成失败：{exc}。可到「省统表录入」核对记录后重试。")
            doc_id = result.get("doc_id")
            await audit(ctx.db, ctx.user, "agent_write", {
                "tool": "generate_document", "entity": "document", "id": doc_id,
            })
            await ctx.db.commit()
            return _ok(
                f"已生成你的「监理日记」#{doc_id}（{result.get('doc_number') or '编号待生成'}），"
                f"已归档到资料库「工作记录与表单/监理日记」，可在「文书」页导出。",
                card={"kind": "document", "id": doc_id, "title": result.get("title") or "",
                      "sub": "监理日记", "status": DocStatus.DRAFT.value, "time": str(datetime.now().date())},
                cards=[{"kind": "document", "id": doc_id, "title": result.get("title") or "",
                        "sub": "监理日记", "status": DocStatus.DRAFT.value, "time": str(datetime.now().date())}],
                actions=[{"type": "navigate", "label": "查看文书", "url": "/pages/documents/index"}],
                undo={"tool": "generate_document", "entity": "document", "id": doc_id},
                data=result,
            )


        if period == "day" and (
            not form_code or form_code in ("gd_b_220_rizhi", "监理日志")
        ):
            return _ok(
                "监理日志由系统每天凌晨自动生成：先给每位有工作记录的成员生成个人日记，"
                "再汇总成全项目一份日志，不需要手动生成。"
                "你现在可以查看「文书」里的历史日志；当天记录请继续在「工作记录」维护。"
            )

        raw_extra = args.get("extra_fields")
        extra_fields = {}
        if isinstance(raw_extra, dict):
            ef_form = form_code or "gd_b_220_rizhi"
            extra_fields = (
                normalize_extra_fields({"extra_fields": raw_extra}, ef_form).get("extra_fields") or {}
            )




        _code_for_narrative = form_code or "gd_b_220_rizhi"
        _is_rizhi = (
            "日志" in _code_for_narrative
            or "日记" in _code_for_narrative
            or _code_for_narrative in ("gd_b_220_rizhi", "anquan_jianli_rizhi")
        )
        narrative = ctx.message if (_is_rizhi and len(ctx.message or "") > 40) else None
        try:
            result = await generate_aggregate_doc(
                ctx.db, ctx.project_id, period_map[period],
                str(args.get("date") or "") or None,
                form_code=form_code or None,
                extra_fields=extra_fields or None,
                use_llm=True, supervisor=ctx.user, force=True,
                narrative=narrative,
            )
        except (ValueError, RuntimeError, OSError) as exc:


            return _ok(f"聚合生成失败：{exc}。可到「省统表录入」核对记录后重试。")
        doc_id = result.get("doc_id")
        await audit(ctx.db, ctx.user, "agent_write", {
            "tool": "generate_document", "entity": "document", "id": doc_id,
        })
        await ctx.db.commit()
        return _ok(
            f"已生成「{result.get('form_name') or '监理文书'}」#{doc_id}（{result.get('doc_number') or '编号待生成'}），可在「文书」页导出 docx。",
            card={"kind": "document", "id": doc_id, "title": result.get("title") or "",
                  "sub": result.get("form_name") or "", "status": DocStatus.DRAFT.value,
                  "time": str(datetime.now().date())},
            cards=[{"kind": "document", "id": doc_id, "title": result.get("title") or "",
                    "sub": result.get("form_name") or "", "status": DocStatus.DRAFT.value,
                    "time": str(datetime.now().date())}],
            actions=[{"type": "navigate", "label": "查看文书", "url": "/pages/documents/index"}],
            undo={"tool": "generate_document", "entity": "document", "id": doc_id},
            data=result,
        )




    record_id = args.get("record_id")
    stmt = select(WorkRecord).where(WorkRecord.project_id == ctx.project_id)
    if record_id not in (None, ""):
        try:
            stmt = stmt.where(WorkRecord.id == int(record_id))
        except (TypeError, ValueError):
            return _need_more(["记录编号"], f"没看懂记录编号「{record_id}」，请换成数字或说「生成监理日志」。")
    else:
        stmt = stmt.where(WorkRecord.creator_id == ctx.user.id).order_by(WorkRecord.id.desc())
    record = (await ctx.db.execute(stmt.limit(1))).scalar_one_or_none()
    if record is not None and record.creator_id != ctx.user.id and not ctx.user.has_permission("task_manage"):
        record = None
    if record is None:
        return _ok("你还没有工作记录，先在「工作记录 → +新建」建一条，再说「生成监理日志」。")

    from app.services.form_doc_service import generate_form_from_record
    try:
        doc, spec, content = await generate_form_from_record(
            ctx.db, ctx.user, ctx.project, record, form_code, None
        )
    except Exception as exc:
        logger.warning("聊天生成文书失败: %s", type(exc).__name__)
        return _ok(f"生成失败：{getattr(exc, 'detail', None) or exc}。可到「工作记录」页选中记录后手动生成。")
    await audit(ctx.db, ctx.user, "agent_write", {
        "tool": "generate_document", "entity": "document", "id": doc.id,
    })
    await ctx.db.commit()
    from app.services.project_archive import sync_document_to_project_archive
    await sync_document_to_project_archive(ctx.db, doc, ctx.user)
    await ctx.db.commit()

    return _ok(
        f"已基于记录 #{record.id}（{record.record_type}）生成「{spec.name}」#{doc.id}，编号 {content.get('doc_number')}。",
        card={"kind": "document", "id": doc.id, "title": doc.title,
              "sub": spec.name, "status": doc.status, "time": str(datetime.now().date())},
        cards=[{"kind": "document", "id": doc.id, "title": doc.title,
                "sub": spec.name, "status": doc.status, "time": str(datetime.now().date())}],
        actions=[{"type": "navigate", "label": "查看文书", "url": "/pages/documents/index"}],
        undo={"tool": "generate_document", "entity": "document", "id": doc.id},
        data={"doc_id": doc.id, "record_id": record.id},
    )
