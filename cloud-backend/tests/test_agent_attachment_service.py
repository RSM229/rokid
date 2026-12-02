"""会话附件：原始字节存储 + 句柄 + 按需读取，不做业务解析。"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path

_WORKDIR = tempfile.mkdtemp(prefix="gdjl_attachments_")
os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///" + str(
    Path(_WORKDIR) / "test.db").replace("\\", "/"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from openpyxl import Workbook  # noqa: E402
from sqlalchemy import delete  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine  # noqa: E402

from app.config import settings  # noqa: E402
from app.db import Base  # noqa: E402
from app.models.agent_attachment import AgentAttachment  # noqa: E402
from app.services import agent_attachment_service as svc  # noqa: E402


def _xlsx_bytes() -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "11.29日"
    ws.append(["序号", "施工部位", "人员", "机械"])
    ws.append(["一、", "沙盛四路"])
    ws.append([1, "SS-w26沉井壁墙，浇筑混凝土", "管理人员4人", "2台勾机"])
    ws.append(["四", "明天计划"])
    ws.append([1, "w26号沉井，开挖下沉", "", ""])
    buf = __import__("io").BytesIO()
    wb.save(buf)
    return buf.getvalue()


class AttachmentServiceTest(unittest.TestCase):
    def setUp(self):
        settings.upload_dir = Path(_WORKDIR) / "uploads"
        settings.upload_dir.mkdir(parents=True, exist_ok=True)
        self.engine = create_async_engine(os.environ["DATABASE_URL"])

    def tearDown(self):
        asyncio.run(self.engine.dispose())

    def _run(self, fn):
        async def main():
            async with self.engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
                await conn.execute(delete(AgentAttachment))
            async with AsyncSession(self.engine) as db:
                return await fn(db)
        return asyncio.run(main())

    def test_store_handle_and_read_raw_table(self):
        data = _xlsx_bytes()

        async def inner(db):
            row = await svc.store_attachment(
                db, user_id=7, project_id=16, conversation_id="C1",
                filename="施工日报11月29日.xlsx", data=data,
            )
            self.assertEqual(row.ext, ".xlsx")
            self.assertTrue(row.sha256)
            handle = svc.handle_text(row)
            self.assertIn("施工日报11月29日.xlsx", handle)
            self.assertIn("sha256=", handle)
            self.assertNotIn("明天计划", handle)

            table = await svc.read_table(row, start_row=1, end_row=5)
            self.assertEqual(table["sheet"], "11.29日")
            texts = " ".join(
                str(cell) for item in table["rows"] for cell in item["cells"].values()
            )
            self.assertIn("SS-w26", texts)
            # 原始读取保留「明天计划」，是否入库由 agent 判断，不在读取层裁剪
            self.assertIn("明天计划", texts)
            self.assertEqual(table["rows"][0]["row"], 1)

            text = await svc.read_text(row, offset=0, limit=200)
            self.assertIn("SS-w26", text["text"])
            self.assertGreater(text["total_chars"], 0)
        self._run(inner)

    def test_attachment_is_scoped_to_conversation(self):
        data = _xlsx_bytes()

        async def inner(db):
            row = await svc.store_attachment(
                db, user_id=7, project_id=16, conversation_id="C1",
                filename="日报.xlsx", data=data,
            )
            found = await svc.get_attachment(
                db, row.id, user_id=7, project_id=16, conversation_id="C1",
            )
            other = await svc.get_attachment(
                db, row.id, user_id=7, project_id=16, conversation_id="C2",
            )
            self.assertIsNotNone(found)
            self.assertIsNone(other)
        self._run(inner)

    def test_agent_tools_registered(self):
        from app.services.agent_tools import TOOL_BY_NAME

        for name in (
            "attachment_describe", "attachment_read_text",
            "attachment_read_table", "attachment_search",
        ):
            self.assertIn(name, TOOL_BY_NAME)

    def test_reject_unsupported_and_empty(self):
        async def inner(db):
            with self.assertRaises(ValueError):
                await svc.store_attachment(
                    db, user_id=7, project_id=16, conversation_id="C1",
                    filename="恶意.exe", data=b"x",
                )
            with self.assertRaises(ValueError):
                await svc.store_attachment(
                    db, user_id=7, project_id=16, conversation_id="C1",
                    filename="空.xlsx", data=b"",
                )
        self._run(inner)


if __name__ == "__main__":
    unittest.main(verbosity=2)
