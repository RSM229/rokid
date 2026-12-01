"""夜间自动生成的个人监理日记：流水 + 总结分析、幂等、空数据、跨零点、AI 降级。

跑法：cd cloud-backend && .venv/Scripts/python -m unittest tests.test_daily_diary_auto -v
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

_WORKDIR = tempfile.mkdtemp(prefix="gdjl_diary_auto_")
os.environ["DATABASE_URL"] = "sqlite+aiosqlite:///" + str(
    Path(_WORKDIR) / "test.db"
).replace("\\", "/")
os.environ.setdefault("KNOWLEDGE_BASE_PATH", str(Path(_WORKDIR) / "kb"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
for _name in list(sys.modules):
    if _name == "app" or _name.startswith("app."):
        del sys.modules[_name]

from app.config import settings  # noqa: E402
from app.db import async_session, init_db  # noqa: E402
from app.models.diary_generation import DiaryGenerationRun  # noqa: E402
from app.models.document import Document, DocType  # noqa: E402
from app.models.user import Project, User, UserRole  # noqa: E402
from app.models.work_record import WorkRecord, WorkRecordType  # noqa: E402
from app.services import daily_diary_service as dds  # noqa: E402

TARGET = date(2026, 11, 30)
OLD_EXPORT = settings.export_dir


async def _seed() -> dict:
    async with async_session() as db:
        project = Project(name="日记自动测试工程", code="AUTO-RJ")
        db.add(project)
        await db.flush()
        me = User(
            username="auto_me", real_name="自动日记本人",
            role=UserRole.SPECIAL_SUPERVISOR.value, password_hash="x",
            project_id=project.id, is_active=True,
        )
        other = User(
            username="auto_other", real_name="同事乙",
            role=UserRole.INSPECTOR.value, password_hash="x",
            project_id=project.id, is_active=True,
        )
        empty = User(
            username="auto_empty", real_name="当日无记录",
            role=UserRole.INSPECTOR.value, password_hash="x",
            project_id=project.id, is_active=True,
        )
        db.add_all([me, other, empty])
        await db.flush()

        day0 = datetime.combine(TARGET, datetime.min.time())
        # 跨零点补录：业务日期是 TARGET，但创建于次日 00:05 → 仍应进 TARGET 的日记
        r1 = WorkRecord(
            record_type=WorkRecordType.INSPECTION.value, status="已提交",
            creator_id=me.id, project_id=project.id, section="1#楼",
            work_content="三层梁板模板支撑巡视", problems="局部扫地杆缺失",
            treatment="已要求补设", record_date=TARGET,
            created_at=day0 + timedelta(days=1, minutes=5),
        )
        r2 = WorkRecord(
            record_type=WorkRecordType.STATION.value, status="已提交",
            creator_id=me.id, project_id=project.id, section="2#楼",
            station_content="混凝土浇筑旁站", station_start_time=day0 + timedelta(hours=9),
            station_end_time=day0 + timedelta(hours=11),
            record_date=TARGET, created_at=day0 + timedelta(hours=11),
        )
        r3 = WorkRecord(
            record_type=WorkRecordType.INSPECTION.value, status="已提交",
            creator_id=other.id, project_id=project.id, section="3#楼",
            work_content="同事乙的记录不应进我的日记", record_date=TARGET,
            created_at=day0 + timedelta(hours=10),
        )
        r4 = WorkRecord(
            record_type="待定", status="草稿", creator_id=me.id, project_id=project.id,
            section="4#楼", work_content="未定类型不进正式日记",
            record_date=TARGET, created_at=day0 + timedelta(hours=12),
        )
        db.add_all([r1, r2, r3, r4])
        await db.commit()
        return {
            "project_id": project.id, "me": me.id,
            "other": other.id, "empty": empty.id,
        }


async def _seed_record(author_id: int, project_id: int, day: date, text: str) -> None:
    async with async_session() as db:
        db.add(WorkRecord(
            record_type=WorkRecordType.INSPECTION.value, status="已提交",
            creator_id=author_id, project_id=project_id, section="测试部位",
            work_content=text, record_date=day,
            created_at=datetime.combine(day, datetime.min.time()) + timedelta(hours=8),
        ))
        await db.commit()


class DailyDiaryAutoTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        asyncio.run(init_db())
        cls.ids = asyncio.run(_seed())
        settings.export_dir = Path(_WORKDIR) / "exports"
        settings.export_dir.mkdir(parents=True, exist_ok=True)

    @classmethod
    def tearDownClass(cls):
        settings.export_dir = OLD_EXPORT

    def test_01_structure_and_cross_midnight(self):
        """流水按记录展开、含总结分析两段；跨零点补录的业务日期记录被纳入。"""
        async def fake_ai(*args, **kwargs):
            return (
                '{"overview":"当日巡视与旁站工作正常开展。",'
                '"work_summary":"完成模板支撑巡视与混凝土浇筑旁站。",'
                '"risk_analysis":"发现扫地杆缺失，已要求补设。",'
                '"follow_up":"继续跟踪整改闭环。"}'
            )

        with patch("app.services.ai_client.ai_client.chat_completion", fake_ai):
            async def run():
                async with async_session() as db:
                    return await dds.generate_auto_diary(
                        db, self.ids["project_id"], self.ids["me"], TARGET,
                    )
            res = asyncio.run(run())
        self.assertFalse(res["skipped"], res)
        self.__class__._doc_id = res["doc_id"]
        self.assertTrue(res["llm_analyzed"], "AI 可用时应标记已分析")

        async def check():
            async with async_session() as db:
                doc = await db.get(Document, res["doc_id"])
                return doc, dict(doc.content or {})
        doc, content = asyncio.run(check())
        self.assertEqual(doc.doc_type, DocType.SUPERVISION_DIARY.value)
        self.assertEqual(doc.form_code, "jianli_riji")
        self.assertIn("## 一、当日记录流水（按时间）", content["chronicle_section"] or "")
        self.assertIn("当日共记录", content["diary_brief_section"])
        chronicle = content["chronicle_section"]
        self.assertIn("三层梁板模板支撑巡视", chronicle)
        self.assertIn("混凝土浇筑旁站", chronicle)
        self.assertNotIn("同事乙的记录不应进我的日记", chronicle)
        self.assertNotIn("未定类型不进正式日记", chronicle)
        # 日记以流水为主体，小结只作收尾，不再展开四段分析
        self.assertNotIn("summary_analysis_section", content)
        self.assertNotIn("### 1. 工作概况", content["diary_brief_section"])
        self.assertGreater(len(content["chronicle_section"]), len(content["diary_brief_section"]))
        md = (settings.export_dir / f"doc_{doc.id}_监理日记_{TARGET.isoformat()}.md").read_text(encoding="utf-8")
        self.assertIn("## 一、当日记录流水（按时间）", md)
        self.assertIn("## 二、当日工作小结", md)
        self.assertNotIn("### 1. 工作概况", md)

    def test_02_idempotent_no_duplicate_diary(self):
        """同日重复触发只保留一份；台账可查。"""
        idem_date = TARGET - timedelta(days=3)
        asyncio.run(_seed_record(
            self.ids["me"], self.ids["project_id"], idem_date, "幂等测试巡视记录",
        ))

        async def run():
            async with async_session() as db:
                first = await dds.generate_auto_diary(
                    db, self.ids["project_id"], self.ids["me"], idem_date,
                )
                second = await dds.generate_auto_diary(
                    db, self.ids["project_id"], self.ids["me"], idem_date,
                )
                from sqlalchemy import select
                docs = (await db.execute(select(Document).where(
                    Document.project_id == self.ids["project_id"],
                    Document.creator_id == self.ids["me"],
                    Document.doc_type == DocType.SUPERVISION_DIARY.value,
                    Document.title == f"监理日记_{idem_date.isoformat()}",
                ))).scalars().all()
                runs = (await db.execute(select(DiaryGenerationRun).where(
                    DiaryGenerationRun.target_date == idem_date,
                    DiaryGenerationRun.author_id == self.ids["me"],
                ))).scalars().all()
                return first, second, docs, runs
        first, second, docs, runs = asyncio.run(run())
        self.assertFalse(first["skipped"])
        self.assertTrue(second["skipped"])
        self.assertEqual(second["reason"], "already_generated")
        self.assertEqual(len(docs), 1, "重复触发产生了第二份日记")
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0].status, "success")

    def test_03_force_reuses_document(self):
        """补跑 force=true 复用同一 Document，不新建第二份。"""
        async def run():
            async with async_session() as db:
                return await dds.generate_auto_diary(
                    db, self.ids["project_id"], self.ids["me"], TARGET, force=True,
                )
        res = asyncio.run(run())
        self.assertFalse(res["skipped"])
        self.assertEqual(res["doc_id"], getattr(self.__class__, "_doc_id"))

    def test_04_no_primary_records_skips(self):
        """无四类工作记录时不生成空日记。"""
        async def run():
            async with async_session() as db:
                return await dds.generate_auto_diary(
                    db, self.ids["project_id"], self.ids["empty"], TARGET,
                )
        res = asyncio.run(run())
        self.assertTrue(res["skipped"])
        self.assertEqual(res["reason"], "no_primary_records")

    def test_05_ai_failure_falls_back(self):
        """AI 调用失败时仍产出流水 + 规则总结，标记未分析。"""
        other_date = TARGET - timedelta(days=1)

        async def seed_one():
            async with async_session() as db:
                db.add(WorkRecord(
                    record_type=WorkRecordType.ACCEPTANCE.value, status="已提交",
                    creator_id=self.ids["me"], project_id=self.ids["project_id"],
                    section="5#楼", work_content="钢筋隐蔽验收",
                    acceptance_result="合格", record_date=other_date,
                    created_at=datetime.combine(other_date, datetime.min.time()) + timedelta(hours=10),
                ))
                await db.commit()

        asyncio.run(seed_one())

        async def boom(*args, **kwargs):
            raise RuntimeError("模型网关不可用")

        with patch("app.services.ai_client.ai_client.chat_completion", boom):
            async def run():
                async with async_session() as db:
                    return await dds.generate_auto_diary(
                        db, self.ids["project_id"], self.ids["me"], other_date,
                    )
            res = asyncio.run(run())
        self.assertFalse(res["skipped"])
        self.assertFalse(res["llm_analyzed"])

        async def check():
            async with async_session() as db:
                doc = await db.get(Document, res["doc_id"])
                return dict(doc.content or {})
        content = asyncio.run(check())
        self.assertIn("钢筋隐蔽验收", content["chronicle_section"])
        self.assertIn("当日共记录", content["diary_brief_section"])
        self.assertIn("小结由规则生成", content["diary_brief_section"])

    def test_06_batch_only_authors_with_records(self):
        """批处理只给当日有四类记录的成员生成；无记录成员跳过。"""
        batch_date = TARGET - timedelta(days=2)

        async def seed_two():
            async with async_session() as db:
                day0 = datetime.combine(batch_date, datetime.min.time())
                db.add(WorkRecord(
                    record_type=WorkRecordType.WITNESS.value, status="已提交",
                    creator_id=self.ids["me"], project_id=self.ids["project_id"],
                    section="6#楼", work_content="钢筋原材见证取样",
                    witness_material_name="HRB400E", witness_quantity="3", witness_unit="根",
                    record_date=batch_date, created_at=day0 + timedelta(hours=8),
                ))
                db.add(WorkRecord(
                    record_type=WorkRecordType.STATION.value, status="已提交",
                    creator_id=self.ids["other"], project_id=self.ids["project_id"],
                    section="7#楼", station_content="防水卷材施工旁站",
                    record_date=batch_date, created_at=day0 + timedelta(hours=9),
                ))
                await db.commit()

        asyncio.run(seed_two())
        report = asyncio.run(dds.generate_diary_batch(target_date=batch_date))
        self.assertEqual(report["authors"], 2, report)
        self.assertEqual(len(report["created"]), 2, report)
        self.assertEqual(report["errors"], [], report)
        self.assertEqual(report["date"], batch_date.isoformat())


    def test_07_enqueue_is_idempotent_per_author(self):
        """0 点入队：每位有记录的作者一项；重复入队不产生第二项。"""
        queue_date = TARGET - timedelta(days=4)
        asyncio.run(_seed_record(
            self.ids["me"], self.ids["project_id"], queue_date, "入队测试巡视记录",
        ))
        asyncio.run(_seed_record(
            self.ids["other"], self.ids["project_id"], queue_date, "入队测试旁站记录",
        ))
        first = asyncio.run(dds.enqueue_diary_tasks(queue_date))
        second = asyncio.run(dds.enqueue_diary_tasks(queue_date))
        self.assertEqual(len(first["enqueued"]), 2, first)
        # 同一人同日只保留一个队列项（唯一键 + 幂等重置）
        self.assertEqual(len(second["enqueued"]), 2, second)

        async def check():
            async with async_session() as db:
                from sqlalchemy import select
                return (await db.execute(select(DiaryGenerationRun).where(
                    DiaryGenerationRun.target_date == queue_date,
                ))).scalars().all()
        runs = asyncio.run(check())
        self.assertEqual(len(runs), 2)
        self.assertTrue(all(r.status in ("queued", "success") for r in runs))

    def test_08_single_consumer_processes_one_at_a_time(self):
        """单队列一次只取一项；状态 queued→running→success 可追溯。"""
        queue_date = TARGET - timedelta(days=5)
        asyncio.run(_seed_record(
            self.ids["me"], self.ids["project_id"], queue_date, "串行测试记录一",
        ))
        asyncio.run(_seed_record(
            self.ids["other"], self.ids["project_id"], queue_date, "串行测试记录二",
        ))
        asyncio.run(dds.enqueue_diary_tasks(queue_date))

        first = asyncio.run(dds.process_one_diary_task(queue_date))
        self.assertIsNotNone(first)
        self.assertFalse(first.get("skipped"), first)

        async def statuses():
            async with async_session() as db:
                from sqlalchemy import select
                runs = (await db.execute(select(DiaryGenerationRun).where(
                    DiaryGenerationRun.target_date == queue_date,
                ).order_by(DiaryGenerationRun.id))).scalars().all()
                return [(r.status, r.attempts, r.started_at is not None) for r in runs]
        mid = asyncio.run(statuses())
        self.assertEqual(len(mid), 2)
        self.assertEqual(sorted(s[0] for s in mid), ["queued", "success"])
        self.assertTrue(any(s[2] for s in mid), "消费者未记录 started_at")

        second = asyncio.run(dds.process_one_diary_task(queue_date))
        self.assertIsNotNone(second)
        self.assertFalse(second.get("skipped"), second)
        self.assertIsNone(asyncio.run(dds.process_one_diary_task(queue_date)))
        final = asyncio.run(statuses())
        self.assertEqual([s[0] for s in final], ["success", "success"])

    def test_09_failed_task_requeued_with_backoff(self):
        """失败项回到队列并设下次可见时间，到点后重试。"""
        queue_date = TARGET - timedelta(days=6)
        asyncio.run(_seed_record(
            self.ids["me"], self.ids["project_id"], queue_date, "失败重试测试记录",
        ))
        asyncio.run(dds.enqueue_diary_tasks(queue_date))

        original = dds.generate_auto_diary

        async def boom(*args, **kwargs):
            raise RuntimeError("临时故障")

        with patch.object(dds, "generate_auto_diary", boom):
            res = asyncio.run(dds.process_one_diary_task(queue_date))
        self.assertTrue(res.get("skipped"))
        self.assertEqual(res["reason"], "failed")

        async def check():
            async with async_session() as db:
                from sqlalchemy import select
                return (await db.execute(select(DiaryGenerationRun).where(
                    DiaryGenerationRun.target_date == queue_date,
                ))).scalar_one_or_none()
        run = asyncio.run(check())
        self.assertEqual(run.status, "failed")
        self.assertIsNotNone(run.next_attempt_at)
        # 未到重试时间不取
        self.assertIsNone(asyncio.run(dds.process_one_diary_task(queue_date)))
        # 模拟时间到点后重试成功
        async def clear_backoff():
            from sqlalchemy import select
            async with async_session() as db:
                r = (await db.execute(select(DiaryGenerationRun).where(
                    DiaryGenerationRun.target_date == queue_date,
                ))).scalar_one_or_none()
                r.next_attempt_at = datetime.now() - timedelta(seconds=1)
                await db.commit()
        asyncio.run(clear_backoff())
        retry = asyncio.run(dds.process_one_diary_task(queue_date))
        self.assertFalse(retry.get("skipped"), retry)
        self.assertEqual(retry["reason"] if retry.get("skipped") else "ok", "ok")


    def test_10_catch_up_dates(self):
        """停机补偿：目标日 + 最近 N 天，顺序为新到旧。"""
        now = datetime(2026, 12, 1, 0, 10)
        days = dds.recent_target_dates(now)
        self.assertEqual(len(days), max(1, settings.diary_doc_catch_up_days))
        self.assertEqual(days[0], date(2026, 11, 30))
        for i in range(1, len(days)):
            self.assertEqual(days[i], date(2026, 11, 30) - timedelta(days=i))


if __name__ == "__main__":
    unittest.main(verbosity=2)
