# -*- coding: utf-8 -*-
"""穗建通定位码回写存储测试（独立临时 SQLite）。"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
from pathlib import Path

_WORKDIR = tempfile.mkdtemp(prefix="gdjl_szcj_code_")
os.environ["DATABASE_URL"] = "sqlite+aiosqlite:///" + str(
    Path(_WORKDIR) / "test.db"
).replace("\\", "/")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

for _name in list(sys.modules):
    if _name == "app" or _name.startswith("app."):
        del sys.modules[_name]

from sqlalchemy import func, select  # noqa: E402

from app.db import async_session, engine  # noqa: E402
from app.models.szcj_push_code import SzcjPushCode  # noqa: E402
from app.services.szcj_push_client import PushResult  # noqa: E402
from app.services.szcj_push_code_store import load_push_code, save_push_code  # noqa: E402


def _ok(code: str = "SUPSR202607000001", status: str = "INSERT") -> PushResult:
    return PushResult(
        ok=True, status=status, http_status=200, attempts=1,
        response={"code": 0, "data": {"status": status, "code": code, "srcId": "9001"}},
    )


def test_save_load_and_update():
    async def _run():
        # 只建本测试用到的表：整套 init_db 会连带 KB 播种，且其他测试模块
        # 会重载 app.*，在这里调它容易把表建到另一个 engine 上。
        async with engine.begin() as conn:
            await conn.run_sync(lambda c: SzcjPushCode.__table__.create(c, checkfirst=True))
        async with async_session() as db:
            assert await load_push_code(db, "002", 77) == ""

            failed = PushResult(ok=False, status="", error="boom",
                                response={"code": 1, "data": {"code": "SHOULD_NOT_SAVE"}})
            assert await save_push_code(db, "002", 77, failed) == ""
            assert await load_push_code(db, "002", 77) == ""

            assert await save_push_code(db, "002", 77, _ok()) == "SUPSR202607000001"
            assert await load_push_code(db, "002", 77) == "SUPSR202607000001"

            # 更新推送发放新码 / 状态变化 → 覆盖同一行，不产生重复
            await save_push_code(db, "002", 77, _ok("SUPSR202607000002", "UPDATE"))
            assert await load_push_code(db, "002", 77) == "SUPSR202607000002"
            count = (await db.execute(
                select(func.count()).select_from(SzcjPushCode)
            )).scalar_one()
            assert count == 1

            row = (await db.execute(
                select(SzcjPushCode).where(SzcjPushCode.sup_code == "002")
            )).scalar_one()
            assert row.src_id == "9001" and row.last_status == "UPDATE"

            # 同一记录不同 SUP 各自独立
            await save_push_code(db, "012", 77, _ok("SUPML202607000001"))
            assert await load_push_code(db, "012", 77) == "SUPML202607000001"
            assert await load_push_code(db, "002", 77) == "SUPSR202607000002"

    asyncio.run(_run())
