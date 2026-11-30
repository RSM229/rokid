"""穗建通更新定位码的读写（供推送 router 在 mapper 前后调用）。

平台规则：首推不传 `xxxCode`；成功后响应 `data.code` 发放编码；后续更新
必须把该编码回传。这里把编码按 `(sup_code, 本地记录 id)` 存到独立表，
不污染业务表 JSON，也不绑定具体实体表。

写入用调用方传入的 `AsyncSession` 并立即 commit —— 推送路由本身只读业务表，
提交不会夹带未预期的业务变更；独立开会话在 SQLite 下反而可能撞读锁。
"""
from __future__ import annotations

import logging
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.szcj_external_code import SzcjExternalCode
from app.models.szcj_push_code import SzcjPushCode
from app.services.szcj_push_client import PushResult

logger = logging.getLogger(__name__)


async def load_push_code(db: AsyncSession, sup_code: str, record_id: int) -> str:
    """取已发放的定位码；没有则返回空串（即按新增推送）。"""
    row = (await db.execute(
        select(SzcjPushCode.code).where(
            SzcjPushCode.sup_code == str(sup_code),
            SzcjPushCode.record_id == record_id,
        )
    )).scalar_one_or_none()
    return str(row or "").strip()


async def save_platform_code(
    db: AsyncSession, sup_code: str, record_id: int, code: str,
    *, src_id: str = "", status: str = "",
) -> str:
    """通用写入口：推送响应或查询结果的平台编码都从这里落库。"""
    code = str(code or "").strip()
    if not code:
        return ""
    row = (await db.execute(
        select(SzcjPushCode).where(
            SzcjPushCode.sup_code == str(sup_code),
            SzcjPushCode.record_id == record_id,
        )
    )).scalar_one_or_none()
    if row is None:
        row = SzcjPushCode(sup_code=str(sup_code), record_id=record_id)
        db.add(row)
    row.code = code
    row.src_id = str(src_id or "").strip() or None
    row.last_status = str(status or "").strip() or None
    await db.commit()
    logger.info("%s 记录 %s 定位码已回写：%s", sup_code, record_id, code)
    return code


async def save_push_code(
    db: AsyncSession, sup_code: str, record_id: int, result: PushResult,
) -> str:
    """成功响应后持久化定位码；失败或无 code 时什么都不做。

    DUPLICATE_* 也带 code，同样要存——否则下次更新仍按新增推，失去定位依据。
    """
    if not result.ok:
        return ""
    return await save_platform_code(
        db, sup_code, record_id, result.platform_code,
        src_id=result.platform_src_id, status=result.status,
    )


# 上游记录的平台编码以「哪个字段名」出现在下游接口里
EXTERNAL_FIELD_BY_SUP = {"013": "hazardCode", "014": "noticeCode", "025": "hazardCode"}


async def load_external_code(
    db: AsyncSession, record_id: int, field_name: str,
) -> str:
    """取某本地记录的平台编码（按字段名），没有返回空串。

    同一记录可能先后被「查询接口回填」和「本系统推送」写入同一个编码或不同编码，
    取最近写入的一条；都是空则调用方按「缺少上游编码」拒推。
    """
    row = (await db.execute(
        select(SzcjExternalCode.code)
        .where(
            SzcjExternalCode.record_id == record_id,
            SzcjExternalCode.field_name == str(field_name),
        )
        .order_by(SzcjExternalCode.id.desc())
    )).scalars().first()
    return str(row or "").strip()


async def save_external_code(
    db: AsyncSession, record_id: int, field_name: str, code: str,
    *, source: str = "PUSH",
) -> str:
    """登记上游记录的平台编码；已存在同值则不重复写。"""
    code = str(code or "").strip()
    if not code:
        return ""
    row = (await db.execute(
        select(SzcjExternalCode.id).where(
            SzcjExternalCode.record_id == record_id,
            SzcjExternalCode.field_name == str(field_name),
            SzcjExternalCode.code == code,
        )
    )).first()
    if row is None:
        db.add(SzcjExternalCode(
            record_id=record_id, field_name=str(field_name),
            code=code, source=str(source or "PUSH"),
        ))
        await db.commit()
    return code


async def save_upstream_code(
    db: AsyncSession, sup_code: str, record_id: int, result: PushResult,
) -> str:
    """上游记录（013/014/025）推送成功后，把其平台编码登记供回复类接口使用。"""
    if not result.ok or not result.platform_code:
        return ""
    field_name = EXTERNAL_FIELD_BY_SUP.get(str(sup_code))
    if not field_name:
        return ""
    return await save_external_code(
        db, record_id, field_name, result.platform_code, source="PUSH",
    )
