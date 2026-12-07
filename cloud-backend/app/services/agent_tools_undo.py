"""撤销工具（从 agent_tools 拆出）。"""
from __future__ import annotations

import json
from datetime import datetime, timedelta

from sqlalchemy import select, text as sql_text

from app.models.document import Document, DocStatus
from app.models.hazard import Hazard
from app.models.parallel import ParallelInspection
from app.models.security_audit import SecurityAudit
from app.models.work_record import WorkRecord
from app.services.agent_tool_base import ToolContext, ok as _ok
from app.services.audit_log import audit


async def _prepare_business_object_delete(
    db, object_type: str, object_id: int, actor_id: int
) -> None:

    from app.services.collaboration import cancel_action_items

    await cancel_action_items(
        db,
        object_type=object_type,
        object_id=object_id,
        actor_id=actor_id,
        detail="业务对象已由智能体撤销",
    )
    if object_type == "document":
        from app.services.project_archive import detach_project_archive_copy

        await detach_project_archive_copy(db, object_id)


async def undo_entity(ctx: ToolContext, entity: str, obj_id: int) -> dict:

    entity = (entity or "").strip()
    label = {"work_record": "工作记录", "parallel_inspection": "平行检验记录", "hazard": "隐患记录", "document": "文书"}.get(entity, entity)

    if entity == "work_record":
        obj = await ctx.db.get(WorkRecord, obj_id)
        if obj is None or obj.creator_id != ctx.user.id:
            return _ok("这条记录已不存在或不属于你，无需撤销。")
        if obj.created_at and datetime.now() - obj.created_at > timedelta(hours=24):
            return _ok("这条记录创建已超过 24 小时，为安全起见不再自动撤销，请到页面手动处理。")
        await ctx.db.execute(sql_text(
            "UPDATE task_assignments SET work_record_id = NULL WHERE work_record_id = :rid"
        ), {"rid": obj_id})
        await _prepare_business_object_delete(
            ctx.db, "work_record", obj_id, ctx.user.id
        )
        await ctx.db.delete(obj)
        await audit(ctx.db, ctx.user, "agent_undo", {"tool": "undo_entity", "entity": entity, "id": obj_id})
        await ctx.db.commit()
        return _ok(f"已撤销刚才创建的{label}（#{obj_id}）。", data={"entity": entity, "id": obj_id})
    elif entity == "parallel_inspection":
        obj = await ctx.db.get(ParallelInspection, obj_id)
        if obj is None or obj.user_id != ctx.user.id:
            return _ok("这条平行检验记录已不存在或不属于你，无需撤销。")
        if obj.created_at and datetime.now() - obj.created_at > timedelta(hours=24):
            return _ok("这条记录创建已超过 24 小时，为安全起见不再自动撤销，请到页面手动处理。")
        if obj.generated_doc_id:
            doc = await ctx.db.get(Document, obj.generated_doc_id)
            if doc and doc.status != DocStatus.DRAFT.value:
                return _ok("这条记录已进入文书流程，不能撤销。")
            if doc:
                obj.generated_doc_id = None
                await ctx.db.flush()
                await _prepare_business_object_delete(
                    ctx.db, "document", doc.id, ctx.user.id
                )
                await ctx.db.delete(doc)
        await ctx.db.delete(obj)
        await audit(ctx.db, ctx.user, "agent_undo", {"tool": "undo_entity", "entity": entity, "id": obj_id})
        await ctx.db.commit()
        return _ok(f"已撤销刚才创建的{label}（#{obj_id}）。", data={"entity": entity, "id": obj_id})
    if entity == "hazard":
        obj = await ctx.db.get(Hazard, obj_id)
        if obj is None or obj.reporter_id != ctx.user.id:
            return _ok("这条隐患已不存在或不属于你，无需撤销。")
        if obj.created_at and datetime.now() - obj.created_at > timedelta(hours=24):
            return _ok("这条隐患创建已超过 24 小时，为安全起见不再自动撤销，请到页面手动处理。")
        await ctx.db.execute(sql_text(
            "UPDATE image_records SET hazard_id = NULL WHERE hazard_id = :hid"
        ), {"hid": obj_id})
        await ctx.db.execute(sql_text(
            "UPDATE rectifications SET hazard_id = NULL WHERE hazard_id = :hid"
        ), {"hid": obj_id})
        await ctx.db.delete(obj)
        await audit(ctx.db, ctx.user, "agent_undo", {"tool": "undo_entity", "entity": entity, "id": obj_id})
        await ctx.db.commit()
        return _ok(f"已撤销刚才创建的{label}（#{obj_id}）。", data={"entity": entity, "id": obj_id})
    if entity == "document":
        obj = await ctx.db.get(Document, obj_id)
        if obj is None or obj.creator_id != ctx.user.id:
            return _ok("这份文书已不存在或不属于你，无需撤销。")
        if obj.status != DocStatus.DRAFT.value:
            return _ok(f"这份文书当前状态为「{obj.status}」，已进入流程不能撤销。")
        await ctx.db.execute(sql_text(
            "UPDATE work_records SET generated_doc_id = NULL WHERE generated_doc_id = :did"
        ), {"did": obj_id})
        await _prepare_business_object_delete(
            ctx.db, "document", obj_id, ctx.user.id
        )
        await ctx.db.delete(obj)
        await audit(ctx.db, ctx.user, "agent_undo", {"tool": "undo_entity", "entity": entity, "id": obj_id})
        await ctx.db.commit()
        return _ok(f"已撤销刚才创建的{label}（#{obj_id}）。", data={"entity": entity, "id": obj_id})
    return _ok(f"「{label}」类型暂不支持撤销。")


async def _undo_last_action(ctx: ToolContext, args: dict) -> dict:

    audits = (await ctx.db.execute(
        select(SecurityAudit)
        .where(SecurityAudit.user_id == ctx.user.id, SecurityAudit.action == "agent_write")
        .order_by(SecurityAudit.id.desc())
        .limit(10)
    )).scalars().all()
    undone = {
        (json.loads(a.detail or "{}").get("entity"), json.loads(a.detail or "{}").get("id"))
        for a in (await ctx.db.execute(
            select(SecurityAudit).where(
                SecurityAudit.user_id == ctx.user.id, SecurityAudit.action == "agent_undo"
            ).order_by(SecurityAudit.id.desc()).limit(10)
        )).scalars().all()
    }
    target = None
    for a in audits:
        try:
            detail = json.loads(a.detail or "{}")
        except ValueError:
            continue
        key = (detail.get("entity"), detail.get("id"))
        if key in undone or not key[0] or key[1] is None:
            continue
        if a.created_at and datetime.now() - a.created_at > timedelta(hours=24):
            continue
        target = detail
        break
    if target is None:
        return _ok("没有找到可撤销的聊天创建记录（只支持撤销 24 小时内由聊天新建的记录/隐患/文书）。")

    entity, obj_id = target["entity"], int(target["id"])
    label = {"work_record": "工作记录", "parallel_inspection": "平行检验记录", "hazard": "隐患记录", "document": "文书"}.get(entity, entity)
    if entity == "work_record":
        obj = await ctx.db.get(WorkRecord, obj_id)
        if obj is None or obj.creator_id != ctx.user.id:
            return _ok(f"这条{label}已不存在或不属于你，无需撤销。")

        await ctx.db.execute(sql_text(
            "UPDATE task_assignments SET work_record_id = NULL WHERE work_record_id = :rid"
        ), {"rid": obj_id})
        await _prepare_business_object_delete(
            ctx.db, "work_record", obj_id, ctx.user.id
        )
        await ctx.db.delete(obj)
    elif entity == "parallel_inspection":
        obj = await ctx.db.get(ParallelInspection, obj_id)
        if obj is None or obj.user_id != ctx.user.id:
            return _ok(f"这条{label}已不存在或不属于你，无需撤销。")
        if obj.created_at and datetime.now() - obj.created_at > timedelta(hours=24):
            return _ok(f"这条{label}创建已超过 24 小时，为安全起见不再自动撤销，请到页面手动处理。")
        if obj.generated_doc_id:
            doc = await ctx.db.get(Document, obj.generated_doc_id)
            if doc and doc.status != DocStatus.DRAFT.value:
                return _ok(f"这条{label}已进入文书流程，不能撤销。")
            if doc:
                obj.generated_doc_id = None
                await ctx.db.flush()
                await _prepare_business_object_delete(
                    ctx.db, "document", doc.id, ctx.user.id
                )
                await ctx.db.delete(doc)
        await ctx.db.delete(obj)
    elif entity == "hazard":
        obj = await ctx.db.get(Hazard, obj_id)
        if obj is None or obj.reporter_id != ctx.user.id:
            return _ok(f"这条{label}已不存在或不属于你，无需撤销。")
        await ctx.db.execute(sql_text(
            "UPDATE image_records SET hazard_id = NULL WHERE hazard_id = :hid"
        ), {"hid": obj_id})
        await ctx.db.execute(sql_text(
            "UPDATE rectifications SET hazard_id = NULL WHERE hazard_id = :hid"
        ), {"hid": obj_id})
        await ctx.db.delete(obj)
    elif entity == "document":
        obj = await ctx.db.get(Document, obj_id)
        if obj is None or obj.creator_id != ctx.user.id or obj.status != DocStatus.DRAFT.value:
            return _ok(f"这份{label}已不存在、不属于你，或已进入审批流程，不能撤销。")
        await ctx.db.execute(sql_text(
            "UPDATE work_records SET generated_doc_id = NULL WHERE generated_doc_id = :did"
        ), {"did": obj_id})
        await _prepare_business_object_delete(
            ctx.db, "document", obj_id, ctx.user.id
        )
        await ctx.db.delete(obj)
    else:
        return _ok("这条记录类型暂不支持撤销。")

    await audit(ctx.db, ctx.user, "agent_undo", {"tool": "undo_last_action", "entity": entity, "id": obj_id})
    await ctx.db.commit()
    return _ok(f"已撤销刚才创建的{label}（#{obj_id}）。", data={"entity": entity, "id": obj_id})
