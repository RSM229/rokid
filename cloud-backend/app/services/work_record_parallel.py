"""平行检验创建用例（从 agent_tools 拆出）。

独立事务边界：字段合同校验 -> 权限 -> 写入 + 审计 -> commit。
"""
from __future__ import annotations

from datetime import date

from app.models.parallel import ParallelInspection
from app.services.agent_form_requirements import resolve_event_form
from app.services.record_types import PARALLEL_INSPECTION
from app.services.agent_reply_variants import missing_field_ask
from app.services.agent_tool_base import ToolContext, need_more as _need_more, ok as _ok
from app.services.audit_log import audit
from app.services.record_fields import project_fields
from app.services.unit_of_work import UnitOfWork


async def create_parallel_inspection(
    ctx: ToolContext,
    args: dict,
    *,
    record_date: date,
    section: str,
    location: str,
    content: str,
    draft_version: int,
) -> dict:
    fields = {key: value for key, value in args.items() if value not in (None, "")}
    resolved = resolve_event_form({"evidence": []}, {
        "record_type": PARALLEL_INSPECTION,
        "record_type_confirmed": True,
        "date": record_date.isoformat(),
        "section": section,
        "location": location,
        "content": content,
        "forms": ["gd_b_213_pingxing"],
        "entity_fields": project_fields(ctx.project),
        "fields": {"gd_b_213_pingxing": fields},
    })
    if resolved["missing_fields"] or resolved["invalid_fields"] or resolved["conflicts"]:
        conflict = next(iter(resolved["conflicts"]), None)
        if conflict:
            candidates = list(dict.fromkeys(
                str(item.get("value") or "").strip()
                for item in conflict.get("candidates", []) if str(item.get("value") or "").strip()
            ))
            return _need_more(
                [conflict["label"]],
                f"{conflict['label']}我这边读到几个不同的说法"
                f"（{'、'.join(candidates) if candidates else '以你说的为准'}），你说一下按哪个算就行。",
            )
        field = next(
            (item for item in resolved["fields"] if item.get("missing") or item.get("validation_error")),
            None,
        )
        if field:
            return _need_more(
                [field["label"]],
                field.get("validation_error")
                or missing_field_ask(str(field["label"]), draft_version),
            )
    if args.get("_require_confirmation") and not args.get("_execution_confirmed"):
        return _need_more(
            ["最终确认"],
            "平行检验字段已按当前表式合同补齐。请核对后回复“确认生成”；现在尚未写入正式记录。",
            options={"最终确认": ["确认生成", "继续修改"]},
        )
    values = resolved["values"]
    permission = "inspection"
    if not ctx.user.has_permission(permission):
        return _ok(f"当前角色无权创建{permission}类记录", ok=False)
    detail_parts = [
        str(values.get("record") or "").strip(),
        f"使用仪器设备名称及编号：{values['instrument']}" if values.get("instrument") else "",
        f"实测数据明细：{values['measure_data']}" if values.get("measure_data") else "",
    ]
    parallel = ParallelInspection(
        user_id=ctx.user.id,
        project_id=ctx.project_id,
        inspect_date=record_date.isoformat(),
        part=str(values.get("section") or section).strip(),
        item=str(values.get("acceptance_content") or "").strip(),
        method=str(values.get("method") or "").strip(),
        basis=str(values.get("basis") or "").strip(),
        result_detail="\n".join(part for part in detail_parts if part),
        conclusion=str(values.get("conclusion") or "").strip(),
        treatment=str(values.get("handling") or "").strip(),
    )
    async with UnitOfWork(ctx.db) as uow:
        ctx.db.add(parallel)
        await uow.flush()
        await audit(ctx.db, ctx.user, "agent_write", {
            "tool": "create_work_record", "entity": "parallel_inspection", "id": parallel.id,
        })
        await uow.commit()
    return _ok(
        f"已创建平行检验记录 #{parallel.id}｜{parallel.part}｜{parallel.item}",
        card={"kind": "parallel_inspection", "id": parallel.id, "title": "平行检验记录",
              "sub": parallel.part, "time": parallel.inspect_date},
        cards=[{"kind": "parallel_inspection", "id": parallel.id, "title": "平行检验记录",
                "sub": parallel.part, "time": parallel.inspect_date}],
        actions=[{"type": "navigate", "label": "查看平行检验", "url": "/pages/parallel/index"}],
        undo={"tool": "create_work_record", "entity": "parallel_inspection", "id": parallel.id},
        data={"parallel_inspection_id": parallel.id, "record_type": PARALLEL_INSPECTION},
    )
