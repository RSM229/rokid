"""文档/文本 → 多条工作记录候选：规则抽取、去重、审核计划。"""
from __future__ import annotations

import asyncio
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

_WORKDIR = tempfile.mkdtemp(prefix="gdjl_record_import_")
os.environ["DATABASE_URL"] = "sqlite+aiosqlite:///" + str(
    Path(_WORKDIR) / "test.db").replace("\\", "/")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.routers.media import _extract_xlsx_blocks  # noqa: E402
from app.services import record_import_service as svc  # noqa: E402


def _xlsx_bytes() -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "11月"
    ws.append(["日期", "部位", "记录类型", "工作内容", "发现问题", "处理意见", "记录人"])
    ws.append(["2026-11-28", "1#楼三层", "巡视", "梁板模板支撑巡检", "立杆间距偏大", "要求调整后复查", "张工"])
    ws.append(["2026-11-28", "2#楼", "旁站", "混凝土浇筑旁站", "", "", "李工"])
    ws.append(["2026-11-29", "3#楼", "验收", "钢筋隐蔽验收", "", "合格", "张工"])
    ws.append(["", "", "", "", "", "", ""])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


class RecordImportTest(unittest.TestCase):
    def test_xlsx_parse_keeps_rows_and_headers(self):
        parsed = _extract_xlsx_blocks(_xlsx_bytes())
        self.assertEqual(parsed["meta"]["sheets"], 1)
        self.assertEqual(len(parsed["blocks"]), 3)
        first = parsed["blocks"][0]
        self.assertEqual(first["sheet"], "11月")
        self.assertEqual(first["row"], 2)
        self.assertIn("日期", first["cells"])
        self.assertEqual(parsed["tables"][0]["headers"][0], "日期")

    def test_rule_extraction_produces_multi_type_candidates(self):
        parsed = _extract_xlsx_blocks(_xlsx_bytes())
        items = svc.extract_from_tables(
            parsed["blocks"], "11月监理日志.xlsx", "hash1", 2026,
        )
        self.assertEqual(len(items), 3)
        self.assertEqual([item["record_type"] for item in items], ["巡视", "旁站", "验收"])
        self.assertEqual(items[0]["date"], "2026-11-28")
        self.assertEqual(items[0]["section"], "1#楼三层")
        self.assertEqual(items[0]["source"]["row"], 2)

    def test_dedupe_same_rows(self):
        parsed = _extract_xlsx_blocks(_xlsx_bytes())
        items = svc.extract_from_tables(parsed["blocks"], "log.xlsx", "h", 2026)
        merged = svc.dedupe_candidates(items + items)
        self.assertEqual(len(merged), 3)

    def test_build_plan_one_event_per_candidate(self):
        parsed = _extract_xlsx_blocks(_xlsx_bytes())
        items = svc.extract_from_tables(parsed["blocks"], "log.xlsx", "h", 2026)
        plan = svc.build_plan(items, "log.xlsx")
        self.assertEqual(plan["schema_version"], 1)
        self.assertEqual(len(plan["events"]), 3)
        types = [event["record_type"] for event in plan["events"]]
        self.assertEqual(types, ["巡视", "旁站", "验收"])
        self.assertTrue(all(event["evidence_ids"] == [] for event in plan["events"]))
        self.assertTrue(all(event["source"]["file"] == "log.xlsx" for event in plan["events"]))
        self.assertTrue(all(event["forms"] for event in plan["events"]))

    def test_free_text_uses_llm_and_keeps_multiple_items(self):
        async def fake_ai(*_args, **_kwargs):
            return ('[{"record_type":"巡视","date":"2026-11-28","section":"1#楼",'
                    '"content":"模板支撑巡检","confidence":0.9},'
                    '{"record_type":"旁站","date":"2026-11-28","section":"2#楼",'
                    '"start_time":"09:00","content":"混凝土浇筑旁站","confidence":0.9}]')

        async def run():
            with patch("app.services.ai_client.ai_client.chat_completion", fake_ai):
                return await svc.extract_candidates(
                    filename="口述.txt", text="11月28日，1#楼模板支撑巡检；2#楼上午9点混凝土浇筑旁站。",
                    blocks=[], tables=[], file_hash="h2",
                )
        items = asyncio.run(run())
        self.assertEqual({item["record_type"] for item in items}, {"巡视", "旁站"})
        station = next(item for item in items if item["record_type"] == "旁站")
        self.assertEqual(station["start_time"], "09:00")
        self.assertEqual(items[0]["source"]["file"], "口述.txt")

    def test_import_simple_event_skips_form_required_fields(self):
        parsed = _extract_xlsx_blocks(_xlsx_bytes())
        items = svc.extract_from_tables(parsed["blocks"], "log.xlsx", "h", 2026)
        plan = svc.build_plan(items, "log.xlsx")
        from app.services import agent_review_plan

        agent_review_plan.validate_plan(plan)
        self.assertEqual(agent_review_plan.review_issues(plan), [])

    def test_create_imported_record_keeps_source_and_draft_status(self):
        from app.services.agent_review_execute import _create_imported_record

        class _Db:
            def add(self, row):
                self.row = row

        event = {
            "id": "import_1", "title": "巡视 1#楼", "record_type": "巡视",
            "date": "2026-11-28", "start_time": "09:10",
            "section": "1#楼", "location": "三层", "content": "模板支撑巡检",
            "problems": "立杆间距偏大", "treatment": "要求整改",
            "source": {"file": "log.xlsx", "row": 2, "excerpt": "模板支撑巡检"},
        }
        db = _Db()
        record = _create_imported_record(
            db, event, record_type="巡视", project_id=7, creator_id=4, media_ids=[],
        )
        self.assertEqual(record.status, "草稿")
        self.assertEqual(record.record_date.isoformat(), "2026-11-28")
        self.assertEqual(record.work_content, "模板支撑巡检")
        self.assertEqual(record.content_json["import"]["file"], "log.xlsx")
        self.assertIs(db.row, record)

    def test_imported_record_fills_system_time_and_inspector(self):
        """系统带出的栏位不能落「按系统…自动…」说明文字，要填真实时间/当前用户。"""
        from app.services.agent_review_execute import _create_imported_record

        class _Db:
            def add(self, row):
                self.row = row

        event = {
            "id": "import_2", "title": "巡视 1#楼", "record_type": "巡视",
            "date": "2026-11-28",
            "fields": {
                "section": "1#楼",
                "start_time": "按系统当前时间自动记录",
                "inspector": "按系统当前登录用户自动带出",
            },
        }
        db = _Db()
        record = _create_imported_record(
            db, event, record_type="巡视", project_id=7, creator_id=4,
            media_ids=[], inspector_name="张三",
        )
        self.assertIsNotNone(record.inspection_start_time)
        self.assertEqual(record.inspection_start_time.date().isoformat(), "2026-11-28")
        self.assertIn(record.inspection_start_time.strftime("%H:%M"), ("08:00", "13:00"))
        self.assertIsNotNone(record.inspection_end_time)
        self.assertIn(record.inspection_end_time.strftime("%H:%M"), ("12:00", "18:00"))
        self.assertEqual(record.content_json["inspector"], "张三")
        self.assertNotIn("start_time", record.content_json["fields"])
        self.assertEqual(record.problems, "符合要求")
        self.assertEqual(record.treatment, "符合要求")

    def test_text_without_llm_falls_back_to_rules(self):
        async def boom(*_args, **_kwargs):
            raise RuntimeError("模型不可用")

        async def run():
            with patch("app.services.ai_client.ai_client.chat_completion", boom):
                return await svc.extract_candidates(
                    filename="文本.txt", text="2026年11月28日 1#楼 巡视 模板支撑检查",
                    blocks=[], tables=[], file_hash="h3",
                )
        items = asyncio.run(run())
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["record_type"], "巡视")
        self.assertEqual(items[0]["date"], "2026-11-28")


if __name__ == "__main__":
    unittest.main(verbosity=2)
