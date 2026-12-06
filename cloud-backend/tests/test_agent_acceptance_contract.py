
from __future__ import annotations

import asyncio
import unittest
from types import SimpleNamespace

from app.models.work_record import WorkRecord
from app.services import agent_tools, record_field_spec
from app.services.agent_form_requirements import resolve_event_form
from app.services.record_fields import project_fields

MESSAGE = (
    "收到，按当前草稿生成验收工作记录：污水管道基础包封验收，验收结论为合格；"
    "日期、地点和部位以已确认的水印信息为准。"
)


def _draft() -> dict:
    return {
        "record_type": "验收",
        "record_date": "2026-11-09",
        "section": "沙盛四路",
        "location": "沙盛四路等4条道路工",
        "weather": "多云",
        "work_content": "污水管道基础包封验收",
        "problems": "都符合",
        "acceptance_result": "合格",

        "_acceptance_asked": {"div": "预制管槽施工主体结构", "item": "管道基础"},
        "extra_fields": {
            "acceptance_type": "隐蔽工程",
            "acceptance_content": "【预制管槽施工主体结构 — 管道基础】验收内容（共 4 项）：1、核查…—— 符合",
            "supervision_conclusion": "验收合格，同意进入下道工序。",
            "self_check_conclusion": "都符合",
            "photo": "合格",
        },
    }


def _project():
    return SimpleNamespace(
        name="广东监理示范工程", construction_unit="总包A", owner_unit="建设单位A",
        supervision_unit="监理单位A", supervision_org="项目监理部",
    )


class FakeDb:
    def __init__(self):
        self.rows = []

    def add(self, row):
        if isinstance(row, WorkRecord):
            row.id = len(self.rows) + 1
        self.rows.append(row)

    async def flush(self):
        return None

    async def commit(self):
        return None


def _context(message: str = MESSAGE):
    return agent_tools.ToolContext(
        db=FakeDb(),
        user=SimpleNamespace(id=4, username="tester", project_id=7,
                             has_permission=lambda _p: True),
        project_id=7,
        project=_project(),
        message=message,
        material="",
    )


class AcceptanceContractTest(unittest.TestCase):
    def test_extra_fields_slots_are_valid_contract_inputs(self):
        form = record_field_spec.form_for_record_type("验收", False)
        args = _draft()
        pv = project_fields(_project())
        resolved = resolve_event_form(
            {"evidence": [], "system_project": pv},
            {
                "record_type": "验收", "record_type_confirmed": True,
                "date": "2026-11-09", "section": args["section"],
                "location": args["location"], "content": args["work_content"],
                "forms": [form], "entity_fields": pv,
                "fields": {form: args},
            },
        )
        self.assertNotIn("验收类型", resolved["missing_labels"])
        self.assertNotIn("施工单位自检结论", resolved["missing_labels"])
        self.assertNotIn("监理验收结论", resolved["missing_labels"])
        self.assertNotIn("举牌验收照片", resolved["missing_labels"])
        self.assertEqual(resolved["values"].get("acceptance_type"), "隐蔽工程")
        self.assertTrue(resolved["write_allowed"])

    def test_auto_generated_columns_do_not_block_creation(self):

        form = record_field_spec.form_for_record_type("验收", False)
        pv = project_fields(_project())
        args = _draft()
        self.assertEqual(pv.get("acceptance_participants"), "")
        resolved = resolve_event_form(
            {"evidence": [], "system_project": pv},
            {
                "record_type": "验收", "record_type_confirmed": True,
                "date": "2026-11-09", "section": args["section"],
                "location": args["location"], "content": args["work_content"],
                "forms": [form], "entity_fields": pv,
                "fields": {form: args},
            },
        )
        self.assertNotIn("验收单位及人员", resolved["missing_labels"])

    def test_draft_waits_for_confirmation_then_creates_record(self):
        args = _draft()
        args["_require_confirmation"] = True
        ctx = _context()
        preview = asyncio.run(agent_tools._create_work_record(ctx, args))
        self.assertEqual(preview["need_more"], ["最终确认"])
        self.assertFalse(ctx.db.rows)

        args["_execution_confirmed"] = True
        ctx2 = _context()
        result = asyncio.run(agent_tools._create_work_record(ctx2, args))
        self.assertTrue(result["ok"])
        self.assertEqual((result.get("card") or {}).get("kind"), "work_record")
        self.assertTrue(any(isinstance(row, WorkRecord) for row in ctx2.db.rows))


class ConfirmationUxTest(unittest.TestCase):


    @staticmethod
    def _agent_source() -> str:
        from pathlib import Path
        path = Path(__file__).resolve().parents[1] / "app" / "routers" / "agent.py"
        return path.read_text(encoding="utf-8")

    @classmethod
    def _confirm_tokens(cls) -> set[str]:
        import ast
        tree = ast.parse(cls._agent_source())
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id == "_confirm_tokens"
                for t in node.targets
            ):
                return set(ast.literal_eval(node.value))
        raise AssertionError("_confirm_tokens 未在路由层定义")

    def test_draft_generation_phrases_are_treated_as_confirmation(self):
        tokens = self._confirm_tokens()
        for phrase in ("确认生成", "按当前草稿生成", "按草稿生成", "直接生成", "生成吧"):
            self.assertIn(phrase, tokens)
        self.assertTrue(any(t in "收到，按当前草稿生成验收工作记录" for t in tokens))

    def test_generation_phrase_unlocks_record_creation(self):
        tokens = self._confirm_tokens()
        message = "按当前草稿生成"
        awaiting = True
        confirmed = awaiting and any(t in message for t in tokens)
        self.assertTrue(confirmed)

        args = _draft()
        args["_require_confirmation"] = not confirmed
        args["_execution_confirmed"] = confirmed
        ctx = _context()
        result = asyncio.run(agent_tools._create_work_record(ctx, args))
        self.assertTrue(result["ok"])
        self.assertTrue(any(isinstance(row, WorkRecord) for row in ctx.db.rows))

    def test_final_confirmation_reply_is_plain_text_no_form(self):
        src = self._agent_source()
        self.assertIn("_awaiting_final", src)
        self.assertNotIn("确认并生成记录", src)

    def test_final_confirmation_ships_confirm_generation_chip(self):

        src = self._agent_source()
        self.assertIn('result["chips"] = ["确认生成"]', src)

    def test_final_confirmation_form_card_removed(self):
        src = self._agent_source()

        self.assertNotIn("work_record_confirm", src)
        self.assertNotIn('"title": f"{record_type}记录 · 最终核对"', src)

    def test_missing_photo_status_hint_not_narrated(self):
        """当前契约：状态旁白由界面展示，模型不得在回复里追加旧状态文案。"""

        src = self._agent_source()
        self.assertIn("禁状态旁白", src)
        self.assertIn("还没写入正式记录", src)
        self.assertNotIn('result["reply"] += "\\n\\n还没写入正式记录。"', src)
        self.assertNotIn("回复补充一下，或发相应照片即可", src)

    def test_launch_creation_phrase_is_fake_success(self):

        src = self._agent_source()
        self.assertIn("直接发起这条", src)
        self.assertIn("发起创建", src)
        self.assertIn("_sounds_like_success", src)

    def test_instruction_only_message_never_refills_missing_field(self):

        args = {
            "record_type": "验收",
            "record_date": "2026-11-09",
            "section": "沙盛四路",
            "location": "沙盛四路等4条道路工",
            "work_content": "污水管道基础包封验收",
            "extra_fields": {"photo": ""},
        }
        result = agent_tools.refill_missing_from_message(args, ["举牌验收照片"], "生成记录")
        self.assertIsNone(result, "指令词不应被兜底填进缺的照片字段")
        self.assertEqual(args.get("extra_fields", {}).get("photo"), "", "photo 字段不得被指令词污染")

    def test_photo_field_never_takes_plain_text_fallback(self):

        args = {
            "record_type": "验收",
            "record_date": "2026-11-09",
            "section": "沙盛四路",
            "location": "沙盛四路等4条道路工",
            "work_content": "污水管道基础包封验收",
            "extra_fields": {"photo": ""},
        }
        result = agent_tools.refill_missing_from_message(args, ["举牌验收照片"], "现场已拍好照了")
        self.assertIsNone(result, "照片字段不能吃非图片文本")
        self.assertEqual(args.get("extra_fields", {}).get("photo"), "")


class PhotoFromMessageTest(unittest.TestCase):


    @staticmethod
    def _ctx_with_images(images):
        return agent_tools.ToolContext(
            db=FakeDb(),
            user=SimpleNamespace(id=4, username="tester", project_id=7,
                                 has_permission=lambda _p: True),
            project_id=7,
            project=_project(),
            message="请识别这1张图片",
            material="举牌验收公示牌",
            images=list(images),
        )

    def _acceptance_draft_no_photo(self) -> dict:
        d = _draft()

        d["extra_fields"] = {k: v for k, v in d["extra_fields"].items() if k != "photo"}
        d["extra_fields"]["photo"] = ""
        return d

    def test_photo_from_message_fills_field_and_attaches(self):
        images = ["/uploads/work-record/1/a.jpg", "/uploads/work-record/1/b.jpg"]
        args = self._acceptance_draft_no_photo()
        args["_require_confirmation"] = True
        ctx = self._ctx_with_images(images)
        preview = asyncio.run(agent_tools._create_work_record(ctx, args))

        self.assertNotEqual(args.get("extra_fields", {}).get("photo"), "")
        self.assertEqual(args["extra_fields"]["photo"], images[0])


        args["_execution_confirmed"] = True
        ctx2 = self._ctx_with_images([])
        result = asyncio.run(agent_tools._create_work_record(ctx2, args))
        self.assertTrue(result["ok"])
        record = next(r for r in ctx2.db.rows if isinstance(r, WorkRecord))

        self.assertEqual(record.inspection_photos, images)

    def test_photo_field_not_overwritten_by_existing_value(self):

        images = ["/uploads/work-record/1/a.jpg"]
        args = self._acceptance_draft_no_photo()
        args["extra_fields"]["photo"] = "/uploads/work-record/1/existing.jpg"
        ctx = self._ctx_with_images(images)
        asyncio.run(agent_tools._create_work_record(ctx, args))

        self.assertEqual(args["extra_fields"]["photo"], "/uploads/work-record/1/existing.jpg")


INQUIRY_CONTENT = (
    "【预制管槽施工主体结构 — 管道基础】验收内容（共 4 项，系统按询问项逐项归集）：\n"
    "1、① 核查管道基础形式（原状土/砂石/混凝土）与设计是否一致\n"
    "2、② 检查基础标高、宽度、平整度及密实度是否合格\n"
    "3、③ 混凝土（或砂石）垫层厚度、强度是否符合设计\n"
    "4、④ 基础是否验收合格后方可下管铺设"
)


class AcceptanceInquiryGuardTest(unittest.TestCase):


    @staticmethod
    def _args():
        args = _draft()
        args["extra_fields"]["acceptance_content"] = INQUIRY_CONTENT
        args["_require_confirmation"] = False
        args["_execution_confirmed"] = True
        return args

    @staticmethod
    def _stored_content(ctx) -> str:
        row = next(r for r in ctx.db.rows if isinstance(r, WorkRecord))
        return str((row.content_json.get("prov_fields") or {}).get("acceptance_content") or "")

    def test_inquiry_text_is_detected_but_conclusions_are_not(self):
        self.assertTrue(agent_tools._is_inquiry_style_content(INQUIRY_CONTENT))
        self.assertFalse(agent_tools._is_inquiry_style_content(_draft()["extra_fields"]["acceptance_content"]))

        self.assertFalse(agent_tools._is_inquiry_style_content(
            "1、① 检查是否按方案施工 —— 符合"))
        self.assertFalse(agent_tools._is_inquiry_style_content(""))

    def test_rule_aggregate_only_for_explicit_all_pass(self):
        items = ["① A", "② B", "③ C", "④ D"]
        self.assertEqual(len(agent_tools._rule_aggregate_acceptance(items, "4 项都符合")), 4)
        self.assertIsNone(agent_tools._rule_aggregate_acceptance(items, "第 2 项不符合"))
        self.assertIsNone(agent_tools._rule_aggregate_acceptance(items, "确认生成"))
        self.assertIsNone(agent_tools._rule_aggregate_acceptance([], "都符合"))

    def test_inquiry_content_is_rebuilt_from_explicit_conclusion(self):
        ctx = _context("4 项都符合")
        result = asyncio.run(agent_tools._create_work_record(ctx, self._args()))
        self.assertTrue(result["ok"])
        stored = self._stored_content(ctx)
        self.assertIn("—— 符合", stored)
        self.assertNotIn("是否", stored)
        self.assertIn("与设计一致", stored)

    def test_inquiry_content_without_conclusion_is_rejected(self):
        ctx = _context("确认生成")
        result = asyncio.run(agent_tools._create_work_record(ctx, self._args()))
        self.assertEqual(result["need_more"], ["验收内容（验收要点）"])
        self.assertFalse(any(isinstance(r, WorkRecord) for r in ctx.db.rows))


class AcceptanceTypeFromWatermarkTest(unittest.TestCase):


    @staticmethod
    def _event(evidence: list[dict], content: str = "") -> dict:
        return {
            "id": "ev_1", "title": "验收记录", "record_type": "验收",
            "evidence_ids": [e["id"] for e in evidence],
            "content": content, "forms": ["YS"],
        }

    @staticmethod
    def _plan(evidence: list[dict]) -> dict:
        return {"request_text": "记一条验收", "evidence": evidence}

    def test_watermark_ocr_line_fills_acceptance_type(self):
        evidence = [{
            "id": "ev1",
            "watermark_items": [
                {"label": "识别文字", "value": "检验批质量验收记录"},
                {"label": "识别文字", "value": "模板安装"},
            ],
            "watermark_fields": {"taken_at": "2026-11-23 10:00"},
            "observation": "现场模板安装完成",
        }]
        resolved = resolve_event_form(self._plan(evidence), self._event(evidence))
        self.assertEqual(resolved["values"].get("acceptance_type"), "检验批")
        self.assertNotIn("acceptance_type", resolved["missing_fields"])
        self.assertNotIn("验收类型", resolved["missing_labels"])
        self.assertEqual(
            (resolved["sources"] or {}).get("acceptance_type"), "watermark"
        )

    def test_concealed_works_keyword_also_inferred(self):
        evidence = [{
            "id": "ev1",
            "watermark_items": [{"label": "识别文字", "value": "隐蔽工程验收记录 钢筋绑扎"}],
            "watermark_fields": {},
            "observation": "",
        }]
        resolved = resolve_event_form(self._plan(evidence), self._event(evidence))
        self.assertEqual(resolved["values"].get("acceptance_type"), "隐蔽工程")

    def test_no_type_word_keeps_field_asking(self):
        evidence = [{
            "id": "ev1",
            "watermark_items": [{"label": "识别文字", "value": "现场施工照片"}],
            "watermark_fields": {},
            "observation": "工人在作业",
        }]
        resolved = resolve_event_form(self._plan(evidence), self._event(evidence))
        self.assertIsNone(resolved["values"].get("acceptance_type"))
        self.assertIn("acceptance_type", resolved["missing_fields"])

    def test_explicit_user_choice_not_overridden_by_watermark(self):

        evidence = [{
            "id": "ev1",
            "watermark_items": [{"label": "识别文字", "value": "检验批质量验收记录"}],
            "watermark_fields": {},
            "observation": "",
        }]
        event = self._event(evidence, content="做竣工验收")
        event["fields"] = {"YS": {"acceptance_type": "竣工验收"}}
        resolved = resolve_event_form(self._plan(evidence), event)

        self.assertEqual(resolved["values"].get("acceptance_type"), "竣工验收")

    def test_null_plan_has_no_evidence_pool(self):


        evidence = [{
            "id": "ev1",
            "watermark_items": [{"label": "识别文字", "value": "检验批质量验收"}],
            "watermark_fields": {},
            "observation": "",
        }]
        event = self._event(evidence, content="")
        resolved = resolve_event_form(None, event)
        self.assertIsNone(resolved["values"].get("acceptance_type"))
        self.assertIn("acceptance_type", resolved["missing_fields"])

        event2 = self._event(evidence, content="检验批质量验收 模板安装")
        resolved2 = resolve_event_form(None, event2)
        self.assertEqual(resolved2["values"].get("acceptance_type"), "检验批")


if __name__ == "__main__":
    unittest.main(verbosity=2)
