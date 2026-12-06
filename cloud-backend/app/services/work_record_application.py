"""work_record 写用例（从 agent_tools 拆出）。

构造 Draft -> WorkRecord -> add/flush/audit -> commit，唯一事务边界。
"""
from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.user import User
from app.models.work_record import WorkRecord
from app.services.audit_log import audit
from app.services.unit_of_work import UnitOfWork
from app.services.work_record_builder import WorkRecordDraft, build_work_record


async def save_work_record(
    db: AsyncSession,
    user: User,
    draft: WorkRecordDraft,
) -> WorkRecord:
    record = build_work_record(draft)
    async with UnitOfWork(db) as uow:
        db.add(record)
        await uow.flush()
        await audit(db, user, "agent_write", {
            "tool": "create_work_record", "entity": "work_record", "id": record.id,
        })
        await uow.commit()
    return record
