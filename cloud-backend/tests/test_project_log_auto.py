"""项目级监理日志：先个人日记、后汇总成一份；只能自动生成。"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

_WORKDIR = tempfile.mkdtemp(prefix="gdjl_project_log_")
os.environ["DATABASE_URL"] = "sqlite+aiosqlite:///" + str(
    Path(_WORKDIR) / "test.db"
).replace("\\", "/")
os.environ.setdefault("KNOWLEDGE_BASE_PATH", str(Path(_WORKDIR) / "kb"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
for _name in list(sys.modules):
    if _name == "app" or _name.startswith("app."):
        del sys.modules[_name]

from sqlalchemy import select  # noqa: E402

from app.config import settings  # noqa: E402
from app.db import async_session, init_db  # noqa: E402
from app.models.document import Document, DocType  # noqa: E402
from app.models.project_member import ProjectMember  # noqa: E402
from app.models.user import Project, User, UserRole  # noqa: E402
from app.models.work_record import WorkRecord, WorkRecordType  # noqa: E402
from app.services import daily_diary_service as dds  # noqa: E402

TARGET = date(2026, 11, 29)
OLD_EXPORT = settings.export_dir


async def _seed() -> dict:
    async with async_session() as db:
        project = Project(name="项目日志测试工程", code="PROJ-LOG")
        db.add(project)
        await db.flush()
        users = []
        for name, role in (("张工", UserRole.CHIEF_SUPERVISOR.value),
                           ("李工", UserRole.INSPECTOR.value)):
            u = User(username=name, real_name=name, role=role,
                     password_hash="x", project_id=project.id, is_active=True)
            db.add(u)
            users.append(u)
        await db.flush()
        for u, role in zip(users, (UserRole.CHIEF_SUPERVISOR.value, UserRole.INSPECTOR.value)):
            db.add(ProjectMember(project_id=project.id, user_id=u.id, role=role))
        day0 = datetime.combine(TARGET, datetime.min.time())
        for idx, u in enumerate(users):
            db.add(WorkRecord(
                record_type=WorkRecordType.INSPECTION.value, status="已提交",
                creator_id=u.id, project_id=project.id, section=f"{idx + 1}#楼",
                work_content=f"{u.real_name}巡视记录", problems="局部问题",
                treatment="已要求整改", record_date=TARGET,
                created_at=day0 + timedelta(hours=8 + idx),
            ))
        await db.commit()
        return {"project_id": project.id, "users": [u.id for u in users]}


class ProjectLogAutoTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        asyncio.run(init_db())
        cls.ids = asyncio.run(_seed())
        settings.export_dir = Path(_WORKDIR) / "exports"
        settings.export_dir.mkdir(parents=True, exist_ok=True)

    @classmethod
    def tearDownClass(cls):
        settings.export_dir = OLD_EXPORT

    async def _diaries(self, author_id: int, day: date):
        async with async_session() as db:
            return await dds.generate_auto_diary(
                db, self.ids["project_id"], author_id, day,
            )

    def test_01_project_log_assembles_personal_diaries(self):
        """先有成员日记，后有项目日志；日志只汇总日记素材。"""
        for uid in self.ids["users"]:
            res = asyncio.run(self._diaries(uid, TARGET))
            self.assertFalse(res["skipped"], res)

        async def fake_ai(*args, **kwargs):
            return ('{"construction_progress":"项目两处楼栋巡视均已完成，现场施工正常。",'
                    '"supervision_work":"两名监理人员按分工完成巡视，重点关注模板支撑与临边防护。",'
                    '"problems_treatment":"发现局部问题，已要求施工单位整改并安排复查。",'
                    '"other_matters":"无其他需说明事项。"}')

        with patch("app.services.ai_client.ai_client.chat_completion", fake_ai):
            async def run():
                async with async_session() as db:
                    return await dds.generate_auto_project_log(
                        db, self.ids["project_id"], TARGET, trigger="test",
                    )
            res = asyncio.run(run())
        self.assertFalse(res["skipped"], res)
        self.assertEqual(res["summary"]["diaries"], 2)

        async def check():
            async with async_session() as db:
                doc = await db.get(Document, res["doc_id"])
                return doc, dict(doc.content or {})
        doc, content = asyncio.run(check())
        self.assertEqual(doc.doc_type, DocType.SUPERVISION_LOG.value)
        self.assertIn("项目两处楼栋巡视均已完成", content["construction_progress"])
        self.assertIn("两名监理人员按分工完成巡视", content["supervision_section"])
        self.assertIn("已要求施工单位整改", content["problems_section"])
        self.assertNotIn("chronicle_section", content, "日志不应再拼接逐人流水")
        self.assertEqual(content["generation"]["assembled_from"], "personal_diaries")
        self.assertEqual(len(content["source_diary_ids"]), 2)
        md = (settings.export_dir / f"doc_{doc.id}_监理日志_{TARGET.isoformat()}.md").read_text(encoding="utf-8")
        self.assertIn("## 一、施工进展情况", md)
        self.assertIn("## 二、监理工作情况", md)
        self.assertNotIn("各成员监理日记流水", md)
        self.assertNotIn("### 张工", md)

    def test_02_project_log_waits_for_pending_diaries(self):
        """队列先跑个人日记，再跑项目日志；一个项目一天只有一份。"""
        day = TARGET - timedelta(days=3)

        async def seed():
            async with async_session() as db:
                db.add(WorkRecord(
                    record_type=WorkRecordType.ACCEPTANCE.value, status="已提交",
                    creator_id=self.ids["users"][0], project_id=self.ids["project_id"],
                    section="9#楼", work_content="待日记验收", record_date=day,
                    created_at=datetime.combine(day, datetime.min.time()) + timedelta(hours=10),
                ))
                await db.commit()
        asyncio.run(seed())
        asyncio.run(dds.enqueue_night_batch(day))
        first = asyncio.run(dds.process_one_task(day))
        self.assertEqual(first["scope"], dds.SCOPE_DIARY)
        second = asyncio.run(dds.process_one_task(day))
        self.assertEqual(second["scope"], dds.SCOPE_LOG)
        self.assertFalse(second.get("skipped"), second)

        async def count_logs():
            async with async_session() as db:
                return len((await db.execute(select(Document).where(
                    Document.project_id == self.ids["project_id"],
                    Document.doc_type == DocType.SUPERVISION_LOG.value,
                    Document.title == f"监理日志_{day.isoformat()}",
                ))).scalars().all())
        self.assertEqual(asyncio.run(count_logs()), 1, "一个项目一天只能有一份日志")

    def test_03_pending_diary_defers_log(self):
        """日记仍未完成时，项目日志返回 waiting_for_diaries。"""
        day = TARGET - timedelta(days=4)

        async def seed():
            async with async_session() as db:
                db.add(WorkRecord(
                    record_type=WorkRecordType.WITNESS.value, status="已提交",
                    creator_id=self.ids["users"][1], project_id=self.ids["project_id"],
                    section="8#楼", work_content="待见证", record_date=day,
                    created_at=datetime.combine(day, datetime.min.time()) + timedelta(hours=9),
                ))
                await db.commit()
        asyncio.run(seed())
        asyncio.run(dds.enqueue_diary_tasks(day))

        async def run():
            async with async_session() as db:
                return await dds.generate_auto_project_log(
                    db, self.ids["project_id"], day,
                )
        res = asyncio.run(run())
        self.assertTrue(res["skipped"])
        self.assertEqual(res["reason"], "waiting_for_diaries")

    def test_04_no_diaries_skips(self):
        """没人有工作记录时不会凭空出日志。"""
        empty_day = TARGET - timedelta(days=5)

        async def run():
            async with async_session() as db:
                return await dds.generate_auto_project_log(
                    db, self.ids["project_id"], empty_day,
                )
        res = asyncio.run(run())
        self.assertTrue(res["skipped"])
        self.assertIn(res["reason"], ("no_diaries", "no_member"))

    def test_05_manual_generation_is_rejected(self):
        """手动接口必须 403，日志只能由夜间队列自动生成。"""
        from fastapi import HTTPException
        from app.routers.document import generate_daily_log

        with self.assertRaises(HTTPException) as ctx:
            asyncio.run(generate_daily_log("2026-11-29", None, None, None))
        self.assertEqual(ctx.exception.status_code, 403)
        self.assertIn("自动", str(ctx.exception.detail))


if __name__ == "__main__":
    unittest.main(verbosity=2)
