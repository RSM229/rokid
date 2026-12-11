"""Agent Runtime v2：工具 schema、提案边界、review plan 结构。"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

_WORKDIR = tempfile.mkdtemp(prefix="gdjl_runtime_v2_")
os.environ["DATABASE_URL"] = "sqlite+aiosqlite:///" + str(
    Path(_WORKDIR) / "test.db").replace("\\", "/")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine  # noqa: E402

from app.db import Base  # noqa: E402
from app.models.agent_draft import AgentReviewPlan  # noqa: E402
from app.models.agent_proposal import AgentProposal  # noqa: E402
from app.models.agent_session_event import AgentSessionEvent  # noqa: E402
from app.models.agent_attachment import AgentAttachment  # noqa: E402
from app.services import agent_context_budget  # noqa: E402
from app.services import agent_review_plan, agent_runtime_v2, agent_session_events, agent_tools  # noqa: E402


class _FakeResult:
    def scalars(self):
        return self

    def first(self):
        return None


class _FakeDb:
    def __init__(self):
        self.added = []

    async def execute(self, *args, **kwargs):
        return _FakeResult()

    def add(self, row):
        self.added.append(row)

    async def flush(self):
        return None


def _proposal_ctx(read_ids):
    return SimpleNamespace(
        attachment_ids=list(read_ids), read_attachment_ids=set(read_ids),
        message="", conversation_id="c", user=SimpleNamespace(id=1),
        db=_FakeDb(), project_id=None, project=None,
    )


class RuntimeV2Test(unittest.TestCase):
    def setUp(self):
        self.engine = create_async_engine(os.environ["DATABASE_URL"])

    def tearDown(self):
        asyncio.run(self.engine.dispose())

    def _run(self, fn):
        async def main():
            async with self.engine.begin() as conn:
                await conn.run_sync(lambda sync_conn: Base.metadata.create_all(
                    sync_conn, tables=[AgentReviewPlan.__table__, AgentProposal.__table__, AgentSessionEvent.__table__, AgentAttachment.__table__]))
            async with AsyncSession(self.engine) as db:
                return await fn(db)
        return asyncio.run(main())

    def test_v2_tools_include_attachment_and_proposal_but_not_old_writes(self):
        names = set(agent_runtime_v2.V2_TOOLS)
        self.assertIn("attachment_read_table", names)
        self.assertIn("attachment_view_image", names)
        self.assertIn("proposal_create_work_records", names)
        self.assertNotIn("create_work_record", names)
        self.assertNotIn("create_hazard", names)
        for spec in agent_tools.TOOLS:
            if spec.name in names:
                schema = agent_tools.openai_tool_schema(spec)
                self.assertEqual(schema["type"], "function")
                self.assertEqual(schema["function"]["name"], spec.name)

    def test_proposal_creates_valid_review_plan_without_writing_records(self):
        async def inner(db):
            user = SimpleNamespace(id=7, has_permission=lambda permission: True)
            ctx = agent_tools.ToolContext(
                db=db, user=user, project_id=16, project=None,
                message="从施工日报整理", conversation_id="C1",
            )
            result = await agent_tools.dispatch(ctx, "proposal_create_work_records", {
                "candidates": [
                    {"record_type": "巡视", "date": "2026-12-02",
                     "section": "dxy5-6段雨水箱涵", "content": "模板、支架拆除"},
                    {"record_type": "待定", "date": "2026-12-02",
                     "section": "大兴路", "content": "雨水箱涵基础开挖"},
                ],
            })
            self.assertTrue(result.get("review_plan"))
            plan = result["review_plan"]["plan"]
            agent_review_plan.validate_plan(plan)
            self.assertEqual(len(plan["events"]), 2)
            self.assertFalse(plan["events"][0]["evidence_ids"])
            self.assertTrue(plan["events"][0]["import_simple"])
            row = await db.get(AgentReviewPlan, result["review_plan"]["id"])
            self.assertIsNotNone(row)
            self.assertEqual(row.status, "draft")
        self._run(inner)

    def test_hazard_proposal_is_not_executed_until_confirm(self):
        async def inner(db):
            user = SimpleNamespace(id=7, has_permission=lambda permission: True)
            ctx = agent_tools.ToolContext(
                db=db, user=user, project_id=16, project=None,
                message="边坡没有支护", conversation_id="C2",
            )
            result = await agent_tools.dispatch(ctx, "proposal_create_hazard", {
                "description": "沟槽边坡未支护", "section": "dxy5-6",
            })
            self.assertTrue(result.get("proposal"))
            from app.models.agent_proposal import AgentProposal
            row = await db.get(AgentProposal, result["proposal"]["id"])
            self.assertEqual(row.status, "draft")
            self.assertEqual(row.kind, "hazard")
        self._run(inner)

    def test_tool_visibility_is_permission_only(self):
        user = SimpleNamespace(id=7, has_permission=lambda permission: True)
        step0 = {item["function"]["name"] for item in agent_runtime_v2._available_schemas(
            user, step=0, has_attachments=True)}
        step1 = {item["function"]["name"] for item in agent_runtime_v2._available_schemas(
            user, step=1, has_attachments=True)}
        no_attachments = {item["function"]["name"] for item in agent_runtime_v2._available_schemas(
            user, step=0, has_attachments=False)}
        for names in (step0, step1):
            self.assertIn("attachment_read_table", names)
            # 破坏验证：旧的“step 0 不给 proposal”已被删除。
            self.assertIn("proposal_create_work_records", names)
        # 当前契约：无附件时不下发附件工具，但 proposal 仍可见。
        self.assertNotIn("attachment_read_table", no_attachments)
        self.assertIn("proposal_create_work_records", no_attachments)

    def test_proposal_requires_sources_for_attachments(self):
        ctx = SimpleNamespace(
            attachment_ids=[9], read_attachment_ids=set(),
            message="", conversation_id="c", user=SimpleNamespace(id=1),
            db=None, project_id=None, project=None,
        )
        result = asyncio.run(agent_runtime_v2._proposal_work_records(ctx, {
            "candidates": [{"record_type": "巡视", "date": "2026-12-02", "content": "现场巡视"}],
        }))
        self.assertEqual(result["error"]["code"], "MISSING_SOURCE")

    def test_proposal_uses_preprinted_content_and_keeps_section(self):
        """房建巡视内容取表式预印六项；部位仍从 fields 带出。"""
        result = asyncio.run(agent_runtime_v2._proposal_work_records(_proposal_ctx(set()), {
            "candidates": [{
                "record_type": "巡视",
                "date": "2026-12-12",
                "fields": {"section": "3号楼二层", "content": "临边洞口防护、高处作业"},
            }],
        }))
        self.assertTrue(result["ok"])
        event = result["review_plan"]["plan"]["events"][0]
        self.assertIn("施工单位是否按", event["content"])
        self.assertEqual(event["section"], "3号楼二层")

    def test_proposal_prefills_pangzhan_template_checklist(self):
        """旁站候选按关键工序带出施工情况要点 + 监理情况检查项（每项待核）。"""
        with patch("app.services.pangzhan_templates._dynamic_generate", return_value=None):
            result = asyncio.run(agent_runtime_v2._proposal_work_records(_proposal_ctx(set()), {
                "candidates": [{
                    "record_type": "旁站",
                    "date": "2026-12-12",
                    "section": "3号楼二层梁板",
                    "station_process": "混凝土浇筑",
                }],
            }))
        self.assertTrue(result["ok"])
        entity = result["review_plan"]["plan"]["events"][0]["entity_fields"]
        self.assertIn("待核", entity["station_content"])
        self.assertIn("坍落度", entity["station_supervision_status"])

    def test_pangzhan_common_fallback_loaded_from_data_file(self):
        """通用兜底检查项由 app/data/pangzhan_common_template.json 驱动。"""
        from app.services import pangzhan_templates

        construction, supervision, source = pangzhan_templates.match_template(
            "未识别工序xyz", allow_dynamic=False,
        )
        self.assertEqual("通用兜底", source)
        self.assertTrue(construction)
        self.assertTrue(supervision)

    def test_pangzhan_builtin_templates_loaded_from_data_file(self):
        """内置工序范本由 app/data/pangzhan_builtin_templates.json 驱动。"""
        from app.services import pangzhan_templates

        entries = pangzhan_templates._load_builtin_templates()
        self.assertEqual(27, len(entries))
        self.assertIn("静压桩", entries[0][0])
        self.assertTrue(entries[0][1])
        self.assertTrue(entries[0][2])

    def test_pangzhan_rag_prefill_prefers_retrieved_context(self):
        """RAG 有命中时优先于内置 JSON，并在来源里标注命中文档。"""
        from app.services import pangzhan_templates

        hits = [{
            "source_name": "旁站记录范本汇编",
            "content": "混凝土浇筑旁站应检查坍落度、配合比与振捣情况。",
            "score": 0.9,
        }]
        answers = {"construction": ["核对坍落度"], "supervision": ["是否按配合比拌制"]}
        with patch("app.services.rag_index.search", return_value=hits), \
                patch("app.services.model_gateway.chat_completion",
                      new=AsyncMock(return_value=(json.dumps(answers, ensure_ascii=False), {}))):
            construction, supervision, source = pangzhan_templates.match_template(
                "RAG测试工序-Z9", use_rag=True, allow_dynamic=False,
            )
        self.assertEqual(["核对坍落度"], construction)
        self.assertEqual(["是否按配合比拌制"], supervision)
        self.assertTrue(source.startswith("范本检索"))
        self.assertIn("旁站记录范本汇编", source)

    def test_pangzhan_rag_falls_back_when_no_hit(self):
        """RAG 无命中时回落 JSON 通用兜底。"""
        from app.services import pangzhan_templates

        with patch("app.services.rag_index.search", return_value=[]):
            construction, supervision, source = pangzhan_templates.match_template(
                "RAG测试空命中-Z9", use_rag=True, allow_dynamic=False,
            )
        self.assertEqual("通用兜底", source)
        self.assertTrue(construction)
        self.assertTrue(supervision)

    def test_pangzhan_rag_miss_uses_llm_before_builtin(self):
        """RAG 未命中时先走大模型，内置 JSON 只做最后防线。"""
        from app.services import pangzhan_templates

        pangzhan_templates._DYNAMIC_ENABLED = True
        pangzhan_templates._DYNAMIC_CACHE.clear()
        answers = {"construction": ["大模型要点A"], "supervision": ["大模型检查A"]}
        try:
            with patch("app.services.pangzhan_templates._match_user", return_value=None), \
                    patch("app.services.rag_index.search", return_value=[]), \
                    patch("app.services.model_gateway.chat_completion",
                          new=AsyncMock(return_value=(json.dumps(answers, ensure_ascii=False), {}))):
                construction, supervision, source = pangzhan_templates.match_template(
                    "混凝土浇筑", use_rag=True, allow_dynamic=True,
                )
        finally:
            pangzhan_templates._DYNAMIC_CACHE.pop("混凝土浇筑", None)
            pangzhan_templates._DYNAMIC_ENABLED = True
        self.assertEqual(["大模型要点A"], construction)
        self.assertEqual(["大模型检查A"], supervision)
        self.assertEqual("大模型生成", source)

    def test_pangzhan_learned_template_has_priority(self):
        """项目学习模板优先于 RAG / 内置 JSON。"""
        from app.services import pangzhan_templates

        rows = [(["混凝土浇筑"], ["学习要点1"], ["学习检查1"])]
        with patch("app.services.pangzhan_templates._learned_rows", return_value=rows):
            construction, supervision, source = pangzhan_templates.match_template(
                "三层梁板混凝土浇筑", use_rag=True, allow_dynamic=False, project_id=9,
            )
        self.assertEqual(["学习要点1"], construction)
        self.assertEqual(["学习检查1"], supervision)
        self.assertEqual("学习模板", source)

    def test_pangzhan_split_checklist_strips_numbering_and_values(self):
        from app.services import pangzhan_templates

        text = "1. 施工人员到岗情况（待核）\n2. 材料报验：10 吨\n- 安全防护是否到位"
        self.assertEqual(
            ["施工人员到岗情况", "材料报验", "安全防护是否到位"],
            pangzhan_templates._split_checklist(text),
        )

    def test_candidate_reply_lists_recognized_fields(self):
        """候选回执要带出已识别字段，而不只是一句「已整理 N 条候选」。"""
        from app.services.agent_runtime_proposals import _candidate_reply

        event = {
            "record_type": "巡视",
            "fields": {"gd_b_214_xunshi": {}},
            "entity_fields": {
                "section": "临边洞口防护、高处作业",
                "content": "1. 施工单位是否按图施工\n2. 使用的工程材料是否合格",
            },
        }
        reply = _candidate_reply([event])
        self.assertIn("巡视的工程部位：临边洞口防护", reply)
        self.assertIn("巡视内容：\n  1. 施工单位是否按图施工\n  2. 使用的工程材料是否合格", reply)

    def test_xunshi_content_not_required_as_ask_field(self):
        """巡视内容由系统六项带出，不作为缺失必填项追问。"""
        from app.services.knowledge_compiler import runtime as knowledge_runtime

        event = {
            "id": "e1", "record_type": "巡视",
            "fields": {"shijian_11_xunshi": {"section": "临边洞口防护"}},
        }
        issues = knowledge_runtime._required_issues(
            event, "巡视", knowledge_runtime.load_pack(),
        )
        missing = [item for issue in issues for item in (issue.get("missing") or [])]
        self.assertNotIn("巡视内容", missing)
        self.assertNotIn("巡视开始时间", missing)
        self.assertNotIn("巡视人", missing)
        # 走真正门禁：validate_plan 会先规范成「日常巡视记录」，口径必须仍命中。
        plan = {"events": [{
            "id": "e2", "record_type": "巡视",
            "fields": {"shijian_11_xunshi": {"section": "临边洞口防护"}},
        }]}
        plan_issues = knowledge_runtime.validate_plan(plan)
        plan_missing = [
            item for issue in plan_issues
            if issue.get("type") == "missing_required_field"
            for item in (issue.get("missing") or [])
        ]
        self.assertNotIn("巡视内容", plan_missing)
        self.assertNotIn("巡视开始时间", plan_missing)
        self.assertNotIn("巡视人", plan_missing)

    def test_period_window_honours_morning_afternoon_phrase(self):
        """口径按别名命中，且用户明确说上午/下午时优先于当前时刻。"""
        from app.services import record_fields

        self.assertEqual(
            {"content", "start_time", "end_time", "inspector"},
            set(record_fields.system_fill_sources("日常巡视记录")),
        )
        self.assertEqual(("08:00", "12:00"), record_fields.phrase_window("日常巡视记录", "上午去看了现场"))
        self.assertEqual(("13:00", "18:00"), record_fields.phrase_window("巡视", "下午巡视"))
        self.assertEqual({}, record_fields.strip_vague_times({"start_time": "上午"}, "巡视"))
        self.assertEqual({}, record_fields.strip_vague_times({"start_time": "下午三点"}, "巡视"))

    def test_candidate_drops_system_placeholder_values_and_fills_defaults(self):
        """模型把系统填充口径写进 fields 要丢弃；缺问题及处理按口径填「符合要求」。"""
        result = asyncio.run(agent_runtime_v2._proposal_work_records(_proposal_ctx(set()), {
            "candidates": [{
                "record_type": "巡视",
                "date": "2026-12-12",
                "fields": {
                    "section": "3号楼二层",
                    "start_time": "按系统当前时间自动记录",
                    "inspector": "按系统当前登录用户自动带出",
                },
            }],
        }))
        self.assertTrue(result["ok"])
        entity = result["review_plan"]["plan"]["events"][0]["entity_fields"]
        self.assertNotIn("start_time", entity)
        self.assertNotIn("inspector", entity)
        self.assertEqual("符合要求", entity["problems"])
        self.assertEqual("符合要求", entity["treatment"])
        self.assertNotIn("有没有发现问题", result["reply"])
        self.assertIn("符合要求", result["reply"])

    def test_auto_content_uses_preprinted_items(self):
        """房建巡视内容取表式预印六项，不用模型自拟的复述句。"""
        from app.services.record_fields import auto_content_text, xunshi_system_content

        text = auto_content_text("gd_b_214_xunshi")
        self.assertIn("施工单位是否按", text)
        self.assertIn("安全文明施工", text)
        self.assertEqual("", auto_content_text("shijian_11_xunshi"))
        # 市政表单没有 auto 标记时，回退到知识包里的系统六项
        municipal = xunshi_system_content("shijian_11_xunshi")
        self.assertIn("施工单位是否按", municipal)
        self.assertIn("安全文明施工", municipal)
        # 去掉外层括号，按序号分行
        self.assertTrue(municipal.startswith("1. 施工单位是否按"))
        self.assertIn("\n6. 其他", municipal)

    def test_proposal_rejects_unread_source(self):
        ctx = SimpleNamespace(
            attachment_ids=[9], read_attachment_ids=set(),
            message="", conversation_id="c", user=SimpleNamespace(id=1),
            db=None, project_id=None, project=None,
        )
        result = asyncio.run(agent_runtime_v2._proposal_work_records(ctx, {
            "candidates": [{
                "record_type": "巡视", "date": "2026-12-02", "content": "现场巡视",
                "sources": [{"attachment_id": 9}],
            }],
        }))
        self.assertEqual(result["error"]["code"], "INVALID_SOURCE")

    def test_old_proposal_requires_sources_for_attachments(self):
        ctx = SimpleNamespace(
            attachment_ids=[9], read_attachment_ids=set(),
            message="", conversation_id="c", user=SimpleNamespace(id=1),
            db=None, project_id=None, project=None,
        )
        result = asyncio.run(agent_tools._proposal_create_work_records(ctx, {
            "candidates": [{"record_type": "巡视", "date": "2026-12-02", "content": "现场巡视"}],
        }))
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"]["code"], "MISSING_SOURCE")

    def test_old_proposal_rejects_unread_source(self):
        ctx = SimpleNamespace(
            attachment_ids=[9], read_attachment_ids=set(),
            message="", conversation_id="c", user=SimpleNamespace(id=1),
            db=None, project_id=None, project=None,
        )
        result = asyncio.run(agent_tools._proposal_create_work_records(ctx, {
            "candidates": [{
                "record_type": "巡视", "date": "2026-12-02", "content": "现场巡视",
                "sources": [{"attachment_id": 9}],
            }],
        }))
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"]["code"], "INVALID_SOURCE")

    def test_old_proposal_accepts_read_source_and_builds_evidence(self):
        result = asyncio.run(agent_tools._proposal_create_work_records(_proposal_ctx({9}), {
            "candidates": [{
                "record_type": "巡视", "date": "2026-12-02", "content": "旧路径现场巡视",
                "sources": [{"attachment_id": 9, "locator": {"cell": "B3"}}],
            }],
        }))
        self.assertTrue(result["ok"])
        plan = result["review_plan"]["plan"]
        self.assertEqual(plan["evidence"][0]["attachment_id"], 9)
        self.assertEqual(plan["evidence"][0]["locator"], {"cell": "B3"})
        self.assertEqual(plan["events"][0]["evidence_ids"], ["ev1"])
        class FakeResult:
            def scalars(self):
                return self

            def first(self):
                return None

        class FakeDb:
            def __init__(self):
                self.added = []

            async def execute(self, *args, **kwargs):
                return FakeResult()

            def add(self, row):
                self.added.append(row)

            async def flush(self):
                return None

        ctx = SimpleNamespace(
            attachment_ids=[9], read_attachment_ids={9},
            message="", conversation_id="c", user=SimpleNamespace(id=1),
            db=FakeDb(), project_id=None, project=None,
        )
        result = asyncio.run(agent_runtime_v2._proposal_work_records(ctx, {
            "candidates": [{
                "record_type": "巡视", "date": "2026-12-02", "content": "现场巡视",
                "sources": [{"attachment_id": 9, "locator": {"page": 1}}],
            }],
        }))
        self.assertTrue(result["ok"])
        plan = result["review_plan"]["plan"]
        self.assertEqual(plan["evidence"][0]["attachment_id"], 9)
        self.assertEqual(plan["evidence"][0]["locator"], {"page": 1})
        self.assertEqual(plan["events"][0]["evidence_ids"], ["ev1"])

    def test_proposal_supports_multiple_candidates_and_sources(self):
        result = asyncio.run(agent_runtime_v2._proposal_work_records(_proposal_ctx({9, 12}), {
            "candidates": [
                {"record_type": "巡视", "date": "2026-12-02", "content": "现场巡视 A",
                 "sources": [{"attachment_id": 9, "locator": {"page": 2}}]},
                {"record_type": "旁站", "date": "2026-12-02", "content": "旁站记录 B",
                 "sources": [{"attachment_id": 12, "locator": {"row": 3}}]},
            ],
        }))
        self.assertTrue(result["ok"])
        plan = result["review_plan"]["plan"]
        self.assertEqual([item["attachment_id"] for item in plan["evidence"]], [9, 12])
        self.assertEqual(plan["events"][0]["evidence_ids"], ["ev1"])
        self.assertEqual(plan["events"][1]["evidence_ids"], ["ev2"])

    def test_proposal_allows_same_attachment_in_multiple_candidates(self):
        result = asyncio.run(agent_runtime_v2._proposal_work_records(_proposal_ctx({9}), {
            "candidates": [
                {"record_type": "巡视", "date": "2026-12-02", "content": "候选 A",
                 "sources": [{"attachment_id": 9}]},
                {"record_type": "旁站", "date": "2026-12-02", "content": "候选 B",
                 "sources": [{"attachment_id": 9}]},
            ],
        }))
        self.assertTrue(result["ok"])
        plan = result["review_plan"]["plan"]
        # 同一附件被两条候选引用时，生成独立 evidence，避免 assigned 长度校验失败。
        self.assertEqual([item["id"] for item in plan["evidence"]], ["ev1", "ev2"])
        self.assertEqual(plan["events"][0]["evidence_ids"], ["ev1"])
        self.assertEqual(plan["events"][1]["evidence_ids"], ["ev2"])

    def test_record_type_catalog_is_a_read_tool(self):
        spec = agent_tools.TOOL_BY_NAME["record_type_catalog"]
        self.assertTrue(spec.concurrency_safe)
        result = asyncio.run(agent_tools._record_type_catalog(None, {}))
        self.assertTrue(result["ok"])
        items = result["data"]["items"]
        self.assertTrue(items)
        self.assertTrue(all(item["record_type"] for item in items))

    def test_tool_metadata_has_concurrency_and_output_schema(self):
        read = agent_tools.TOOL_BY_NAME["attachment_read_table"]
        write = agent_tools.TOOL_BY_NAME["proposal_create_work_records"]
        self.assertTrue(read.concurrency_safe)
        self.assertFalse(write.concurrency_safe)
        self.assertIsNotNone(read.output_schema)
        self.assertIsNotNone(write.output_schema)
        self.assertEqual(read.output_schema["required"], ["ok", "reply"])

    def test_invalid_tool_output_is_rejected(self):
        schema = agent_tools.TOOL_BY_NAME["attachment_read_table"].output_schema
        self.assertIn("reply", agent_runtime_v2._validate_output(schema, {"ok": True}) or "")
        self.assertIsNone(agent_runtime_v2._validate_output(schema, {"ok": True, "reply": "ok"}))

    def test_tool_guidance_lives_in_schema_not_system_prompt(self):
        prompt = agent_runtime_v2._system_prompt()
        self.assertNotIn("先 attachment_describe", prompt)
        self.assertIn("不要假设", agent_tools.TOOL_BY_NAME["attachment_read_table"].desc)
        self.assertIn("只有用户明确要求", agent_tools.TOOL_BY_NAME["attachment_view_image"].desc)

    def test_final_tool_call_terminates_turn(self):
        async def inner(db):
            user = SimpleNamespace(id=7, has_permission=lambda permission: True)
            calls = {"n": 0}

            async def fake_message(messages, **kwargs):
                calls["n"] += 1
                return {
                    "role": "assistant", "content": "",
                    "tool_calls": [{
                        "id": "call_final", "type": "function",
                        "function": {"name": "final", "arguments": '{"text":"已完成"}'},
                    }],
                }, SimpleNamespace(model_id="fake")

            original = agent_runtime_v2.model_gateway.chat_completion_message
            agent_runtime_v2.model_gateway.chat_completion_message = fake_message
            try:
                result = await agent_runtime_v2.run(
                    db, user=user, project=None, project_id=16,
                    conversation_id="C6", message="收尾", attachment_ids=[],
                )
            finally:
                agent_runtime_v2.model_gateway.chat_completion_message = original
            self.assertEqual(calls["n"], 1)
            self.assertEqual(result["reply"], "已完成")
        self._run(inner)

    def test_concluded_result_ends_turn(self):
        async def inner(db):
            user = SimpleNamespace(id=7, has_permission=lambda permission: True)
            calls = {"n": 0}

            async def fake_message(messages, **kwargs):
                calls["n"] += 1
                return {
                    "role": "assistant", "content": "",
                    "tool_calls": [{
                        "id": "call_read", "type": "function",
                        "function": {"name": "attachment_read_text", "arguments": '{"id":"1"}'},
                    }],
                }, SimpleNamespace(model_id="fake")

            async def fake_dispatch(ctx, name, args):
                return {"ok": True, "reply": "材料已处理完", "concluded": True}

            original_message = agent_runtime_v2.model_gateway.chat_completion_message
            original_dispatch = agent_runtime_v2.agent_tools.dispatch
            agent_runtime_v2.model_gateway.chat_completion_message = fake_message
            agent_runtime_v2.agent_tools.dispatch = fake_dispatch
            try:
                result = await agent_runtime_v2.run(
                    db, user=user, project=None, project_id=16,
                    conversation_id="C7", message="读完就结束", attachment_ids=[1],
                )
            finally:
                agent_runtime_v2.model_gateway.chat_completion_message = original_message
                agent_runtime_v2.agent_tools.dispatch = original_dispatch
            self.assertEqual(calls["n"], 1)
            self.assertEqual(result["reply"], "材料已处理完")
        self._run(inner)

    def test_tool_contexts_enter_next_step_inbox(self):
        async def inner(db):
            user = SimpleNamespace(id=7, has_permission=lambda permission: True)
            calls = {"n": 0}
            seen_messages = []

            async def fake_message(messages, **kwargs):
                calls["n"] += 1
                seen_messages.append(list(messages))
                if calls["n"] == 1:
                    return {
                        "role": "assistant", "content": "",
                        "tool_calls": [{
                            "id": "call_ctx", "type": "function",
                            "function": {"name": "attachment_read_text", "arguments": '{"id":"1"}'},
                        }],
                    }, SimpleNamespace(model_id="fake")
                return {"role": "assistant", "content": "好的", "tool_calls": []}, SimpleNamespace(model_id="fake")

            async def fake_dispatch(ctx, name, args):
                return {"ok": True, "reply": "读取完成", "contexts": ["OCR: 3号楼二层"]}

            original_message = agent_runtime_v2.model_gateway.chat_completion_message
            original_dispatch = agent_runtime_v2.agent_tools.dispatch
            agent_runtime_v2.model_gateway.chat_completion_message = fake_message
            agent_runtime_v2.agent_tools.dispatch = fake_dispatch
            try:
                result = await agent_runtime_v2.run(
                    db, user=user, project=None, project_id=16,
                    conversation_id="C8", message="读附件", attachment_ids=[1],
                )
            finally:
                agent_runtime_v2.model_gateway.chat_completion_message = original_message
                agent_runtime_v2.agent_tools.dispatch = original_dispatch
            self.assertEqual(calls["n"], 2)
            self.assertEqual(result["reply"], "好的")
            self.assertTrue(any(
                message.get("role") == "system"
                and "OCR: 3号楼二层" in str(message.get("content") or "")
                for message in seen_messages[1]
            ))
        self._run(inner)

    def test_fatal_tool_error_terminates_turn(self):
        async def inner(db):
            user = SimpleNamespace(id=7, has_permission=lambda permission: True)
            calls = {"n": 0}

            async def fake_message(messages, **kwargs):
                calls["n"] += 1
                return {
                    "role": "assistant", "content": "",
                    "tool_calls": [{
                        "id": "call_bad", "type": "function",
                        "function": {"name": "attachment_read_text", "arguments": '{"id":"1"}'},
                    }],
                }, SimpleNamespace(model_id="fake")

            async def fake_dispatch(ctx, name, args):
                return {
                    "ok": False, "reply": "工具输出坏了",
                    "error": {"code": "INVALID_TOOL_OUTPUT", "message": "missing reply",
                              "retryable": False, "fatal": True},
                }

            original_message = agent_runtime_v2.model_gateway.chat_completion_message
            original_dispatch = agent_runtime_v2.agent_tools.dispatch
            agent_runtime_v2.model_gateway.chat_completion_message = fake_message
            agent_runtime_v2.agent_tools.dispatch = fake_dispatch
            try:
                result = await agent_runtime_v2.run(
                    db, user=user, project=None, project_id=16,
                    conversation_id="C9", message="跑坏工具", attachment_ids=[1],
                )
            finally:
                agent_runtime_v2.model_gateway.chat_completion_message = original_message
                agent_runtime_v2.agent_tools.dispatch = original_dispatch
            self.assertEqual(calls["n"], 1)
            self.assertEqual(result["reply"], "工具输出坏了")
        self._run(inner)

    def test_parallel_read_failure_is_recorded_and_turn_continues(self):
        async def inner(db):
            user = SimpleNamespace(id=7, has_permission=lambda permission: True)
            calls = {"n": 0}

            async def fake_message(messages, **kwargs):
                calls["n"] += 1
                if calls["n"] == 1:
                    return {
                        "role": "assistant", "content": "",
                        "tool_calls": [
                            {
                                "id": "call_ok", "type": "function",
                                "function": {"name": "attachment_read_text", "arguments": '{"id":"1"}'},
                            },
                            {
                                "id": "call_boom", "type": "function",
                                "function": {"name": "attachment_search", "arguments": '{"id":"1","query":"x"}'},
                            },
                        ],
                    }, SimpleNamespace(model_id="fake")
                return {"role": "assistant", "content": "好的", "tool_calls": []}, SimpleNamespace(model_id="fake")

            async def fake_read(ctx, name, args):
                if name == "attachment_search":
                    raise RuntimeError("boom")
                return {"ok": True, "reply": "读到了"}

            original_message = agent_runtime_v2.model_gateway.chat_completion_message
            original_read = agent_runtime_v2._run_read_tool
            agent_runtime_v2.model_gateway.chat_completion_message = fake_message
            agent_runtime_v2._run_read_tool = fake_read
            try:
                result = await agent_runtime_v2.run(
                    db, user=user, project=None, project_id=16,
                    conversation_id="C10", message="并行读", attachment_ids=[1],
                )
            finally:
                agent_runtime_v2.model_gateway.chat_completion_message = original_message
                agent_runtime_v2._run_read_tool = original_read
            # 失败被恢复成 tool/result，循环继续到第二轮；否则会直接 500 文本。
            self.assertEqual(calls["n"], 2)
            self.assertEqual(result["reply"], "好的")
        self._run(inner)

    def test_auto_compact_when_history_exceeds_budget(self):
        async def inner(db):
            user = SimpleNamespace(id=7, has_permission=lambda permission: True)
            conversation_id = f"C11-{uuid.uuid4().hex}"
            for index in range(90):
                await agent_session_events.append_event(
                    db, user_id=7, project_id=16, conversation_id=conversation_id,
                    type_="user/message" if index % 2 == 0 else "assistant/message",
                    data={"text": f"第{index}条会话内容" + "长" * 1000},
                    source_kind="user" if index % 2 == 0 else "agent",
                )

            async def fake_message(messages, **kwargs):
                return {"role": "assistant", "content": "压缩后继续", "tool_calls": []}, SimpleNamespace(model_id="fake")

            original = agent_runtime_v2.model_gateway.chat_completion_message
            agent_runtime_v2.model_gateway.chat_completion_message = fake_message
            try:
                result = await agent_runtime_v2.run(
                    db, user=user, project=None, project_id=16,
                    conversation_id=conversation_id, message="继续", attachment_ids=[],
                )
            finally:
                agent_runtime_v2.model_gateway.chat_completion_message = original
            self.assertEqual(result["reply"], "压缩后继续")
            events = await agent_session_events.load_events(
                db, user_id=7, project_id=16, conversation_id=conversation_id,
            )
            compacts = [event for event in events if event.type == "session/compact"]
            self.assertEqual(len(compacts), 1)
            summary = str(compacts[0].data_json.get("summary") or "")
            self.assertTrue(
                "## 会话目标" in summary or "checkpoint_source=fallback" in summary,
                summary[:200],
            )
            self.assertGreater(len(compacts[0].data_json.get("shadowed_seqs") or []), 0)
            self.assertGreater(len(compacts[0].data_json.get("retained_seqs") or []), 0)
        self._run(inner)

    def test_token_budget_triggers_compact_below_char_threshold(self):
        async def inner(db):
            user = SimpleNamespace(id=7, has_permission=lambda permission: True)
            conversation_id = f"TB-{uuid.uuid4().hex}"
            for index in range(4):
                await agent_session_events.append_event(
                    db, user_id=7, project_id=16, conversation_id=conversation_id,
                    type_="user/message", data={"text": f"{index}" + "长" * 1200},
                    source_kind="user",
                )

            budget = agent_context_budget.ContextBudget(
                context_window=4000, output_reserve=1000, headroom_tokens=1000,
                threshold_ratio=0.8, retain_ratio=0.16,
                max_tool_result_tokens=2000, summary_max_tokens=8192,
                chars_per_token=2.0,
            )
            budget.validate()
            original_budget = agent_context_budget.default_budget
            original_message = agent_runtime_v2.model_gateway.chat_completion_message

            async def fake_message(messages, **kwargs):
                return {"role": "assistant", "content": "继续", "tool_calls": []}, SimpleNamespace(model_id="fake")

            agent_context_budget.default_budget = lambda *args, **kwargs: budget
            agent_runtime_v2.model_gateway.chat_completion_message = fake_message
            runtime_meta = {}
            try:
                await agent_runtime_v2.run(
                    db, user=user, project=None, project_id=16,
                    conversation_id=conversation_id, message="继续", attachment_ids=[],
                    runtime_meta=runtime_meta,
                )
            finally:
                agent_context_budget.default_budget = original_budget
                agent_runtime_v2.model_gateway.chat_completion_message = original_message
            events = await agent_session_events.load_events(
                db, user_id=7, project_id=16, conversation_id=conversation_id,
            )
            self.assertEqual(len([event for event in events if event.type == "session/compact"]), 1)
            self.assertTrue(runtime_meta["run_meta"]["compacted"])
            self.assertEqual(runtime_meta["run_meta"]["context_window"], 4000)
            self.assertTrue(any(
                str(event.get("title") or "").startswith("上下文已压缩")
                for event in runtime_meta.get("progress_events") or []
            ))
            self.assertLess(
                sum(len(str((event.data_json or {}).get("text", ""))) for event in events
                    if event.type == "user/message"),
                12000,
            )

        self._run(inner)

    def test_context_overflow_retries_once_after_forced_prune(self):
        async def inner(db):
            user = SimpleNamespace(id=7, has_permission=lambda permission: True)
            calls = {"n": 0}

            async def fake_message(messages, **kwargs):
                calls["n"] += 1
                if calls["n"] == 1:
                    raise agent_runtime_v2.model_gateway.ModelGatewayError(
                        "文本模型上下文窗口超限（CONTEXT_WINDOW_EXCEEDED）"
                    )
                return {"role": "assistant", "content": "已恢复", "tool_calls": []}, SimpleNamespace(model_id="fake")

            original = agent_runtime_v2.model_gateway.chat_completion_message
            agent_runtime_v2.model_gateway.chat_completion_message = fake_message
            try:
                result = await agent_runtime_v2.run(
                    db, user=user, project=None, project_id=16,
                    conversation_id=f"OV1-{uuid.uuid4().hex}", message="继续", attachment_ids=[],
                )
            finally:
                agent_runtime_v2.model_gateway.chat_completion_message = original
            self.assertEqual(result["reply"], "已恢复")
            self.assertEqual(calls["n"], 2)

        self._run(inner)

    def test_pressure_replay_30_large_tool_results(self):
        async def inner(db):
            user = SimpleNamespace(id=7, has_permission=lambda permission: True)
            conversation_id = f"PR-{uuid.uuid4().hex}"
            budget = agent_context_budget.ContextBudget(
                context_window=8000, output_reserve=1000, headroom_tokens=1000,
                threshold_ratio=0.8, retain_ratio=0.16,
                max_tool_result_tokens=2000, summary_max_tokens=8192,
                chars_per_token=2.0,
            )
            budget.validate()
            original_budget = agent_context_budget.default_budget
            original_message = agent_runtime_v2.model_gateway.chat_completion_message
            original_execute = agent_runtime_v2._execute_calls
            calls = {"n": 0}

            async def fake_message(messages, **kwargs):
                calls["n"] += 1
                if calls["n"] <= 30:
                    return {
                        "role": "assistant", "content": "",
                        "tool_calls": [{
                            "id": f"c{calls['n']}",
                            "function": {"name": "record_type_catalog",
                                         "arguments": json.dumps({"i": calls["n"]})},
                        }],
                    }, SimpleNamespace(model_id="fake")
                return {"role": "assistant", "content": "压力回放完成", "tool_calls": []}, SimpleNamespace(model_id="fake")

            async def fake_execute(ctx, tool_calls):
                return [{"ok": True, "reply": "x" * 12000} for _ in tool_calls]

            agent_context_budget.default_budget = lambda *args, **kwargs: budget
            agent_runtime_v2.model_gateway.chat_completion_message = fake_message
            agent_runtime_v2._execute_calls = fake_execute
            runtime_meta = {}
            try:
                result = await agent_runtime_v2.run(
                    db, user=user, project=None, project_id=16,
                    conversation_id=conversation_id, message="压力测试", attachment_ids=[],
                    runtime_meta=runtime_meta,
                )
            finally:
                agent_context_budget.default_budget = original_budget
                agent_runtime_v2.model_gateway.chat_completion_message = original_message
                agent_runtime_v2._execute_calls = original_execute
            self.assertEqual(result["reply"], "压力回放完成")
            self.assertEqual(runtime_meta["run_meta"]["tool_calls"], 30)
            self.assertEqual(runtime_meta["run_meta"]["context_window"], 8000)

        self._run(inner)

    def test_needs_compact_respects_char_threshold(self):
        user_events = [
            SimpleNamespace(
                seq=index + 1, turn=1, type="user/message", source_kind="user",
                data_json={"text": "长" * 400}, source_event_seqs=[],
            )
            for index in range(40)
        ]
        self.assertTrue(agent_session_events.needs_compact(user_events, event_threshold=999))
        self.assertFalse(agent_session_events.needs_compact(user_events[:2], event_threshold=999))

    def test_stream_message_accumulates_and_emits(self):
        async def inner(db):
            async def fake_stream(messages, **kwargs):
                yield {"type": "config", "config": SimpleNamespace(model_id="fake")}
                yield {"type": "reasoning", "text": "想一想"}
                yield {"type": "content", "text": "答复"}
                yield {"type": "tool_calls", "tool_calls": [{
                    "id": "call_s", "type": "function",
                    "function": {"name": "final", "arguments": '{"text":"答复"}'},
                }]}

            events = []

            async def emit(event):
                events.append(event)

            original = agent_runtime_v2.model_gateway.stream_chat_completion
            agent_runtime_v2.model_gateway.stream_chat_completion = fake_stream
            try:
                message = await agent_runtime_v2._stream_message(
                    [{"role": "user", "content": "hi"}], [], emit, None, None, 1024,
                )
            finally:
                agent_runtime_v2.model_gateway.stream_chat_completion = original
            self.assertEqual(message["content"], "答复")
            self.assertEqual(message["tool_calls"][0]["function"]["name"], "final")
            self.assertEqual([event["type"] for event in events], ["reasoning", "answer"])
        self._run(inner)

    def test_runtime_loop_executes_tool_then_returns_proposal(self):
        async def inner(db):
            user = SimpleNamespace(id=7, has_permission=lambda permission: True)
            calls = {"n": 0}

            async def fake_message(messages, **kwargs):
                calls["n"] += 1
                if calls["n"] == 1:
                    return {
                        "role": "assistant", "content": "",
                        "tool_calls": [{
                            "id": "call_1", "type": "function",
                            "function": {
                                "name": "proposal_create_work_records",
                                "arguments": '{"candidates":[{"record_type":"巡视","date":"2026-12-02","section":"dxy5-6","content":"模板拆除"}]}',
                            },
                        }],
                    }, SimpleNamespace(model_id="fake")
                return {"role": "assistant", "content": "已整理 1 条，请核对。"}, SimpleNamespace(model_id="fake")

            original = agent_runtime_v2.model_gateway.chat_completion_message
            agent_runtime_v2.model_gateway.chat_completion_message = fake_message
            try:
                result = await agent_runtime_v2.run(
                    db, user=user, project=None, project_id=16,
                    conversation_id="C3", message="整理附件",
                    attachment_ids=[],
                )
            finally:
                agent_runtime_v2.model_gateway.chat_completion_message = original
            self.assertTrue(result.get("review_plan"))
            self.assertIn("施工单位是否按",
                          result["review_plan"]["plan"]["events"][0]["content"])
            events = (await db.execute(__import__("sqlalchemy").select(AgentSessionEvent))).scalars().all()
            types = [event.type for event in events]
            self.assertIn("user/message", types)
            self.assertIn("assistant/tool_call", types)
            self.assertIn("tool/result", types)
            self.assertIn("assistant/message", types)
            self.assertIn("step/start", types)
            self.assertIn("step/end", types)
            self.assertIn("request/header", types)
        self._run(inner)


    def test_runtime_reads_real_xlsx_via_tool_then_proposes(self):
        from app.config import settings
        from app.models.agent_attachment import AgentAttachment
        from app.services import agent_attachment_service

        base = Path(r"C://Users//NJHTR//Desktop//DesktopDocument//素材")
        path = base / "沙盛四路等4条道路工程施工日报11月29日.xlsx"
        if not path.exists():
            self.skipTest("真实素材不存在")
        settings.upload_dir = Path(_WORKDIR) / "uploads"

        async def inner(db):
            user = SimpleNamespace(id=7, has_permission=lambda permission: True)
            attachment = await agent_attachment_service.store_attachment(
                db, user_id=7, project_id=16, conversation_id="C4",
                filename=path.name, data=path.read_bytes(),
            )
            calls = {"n": 0}

            async def fake_message(messages, **kwargs):
                calls["n"] += 1
                if calls["n"] == 1:
                    return {
                        "role": "assistant", "content": "",
                        "tool_calls": [{
                            "id": "call_read", "type": "function",
                            "function": {
                                "name": "attachment_read_table",
                                "arguments": json.dumps({"id": attachment.id, "start_row": 1, "end_row": 25}),
                            },
                        }],
                    }, SimpleNamespace(model_id="fake")
                if calls["n"] == 2:
                    return {
                        "role": "assistant", "content": "",
                        "tool_calls": [{
                            "id": "call_prop", "type": "function",
                            "function": {
                                "name": "proposal_create_work_records",
                                "arguments": json.dumps({"candidates": [{
                                    "record_type": "巡视", "date": "2026-11-29",
                                    "section": "沙盛四路", "content": "SS-w26沉井壁墙，模板安装",
                                }]}),
                            },
                        }],
                    }, SimpleNamespace(model_id="fake")
                return {"role": "assistant", "content": "已整理 1 条。"}, SimpleNamespace(model_id="fake")

            original = agent_runtime_v2.model_gateway.chat_completion_message
            agent_runtime_v2.model_gateway.chat_completion_message = fake_message
            try:
                result = await agent_runtime_v2.run(
                    db, user=user, project=None, project_id=16,
                    conversation_id="C4", message="整理这份施工日报",
                    attachment_ids=[attachment.id],
                )
            finally:
                agent_runtime_v2.model_gateway.chat_completion_message = original
            self.assertTrue(result.get("review_plan"))
            events = (await db.execute(__import__("sqlalchemy").select(AgentSessionEvent))).scalars().all()
            tool_results = [e for e in events if e.type == "tool/result" and e.conversation_id == "C4"]
            self.assertTrue(tool_results)
            first = tool_results[0].data_json
            self.assertEqual(first["tool"], "attachment_read_table")
            self.assertIn("SS-w26", json.dumps(first, ensure_ascii=False))
        self._run(inner)


    def test_repeated_tool_call_stops_without_infinite_loop(self):
        async def inner(db):
            user = SimpleNamespace(id=7, has_permission=lambda permission: True)

            async def fake_message(messages, **kwargs):
                return {
                    "role": "assistant", "content": "",
                    "tool_calls": [{
                        "id": "call_same", "type": "function",
                        "function": {
                            "name": "attachment_describe",
                            "arguments": '{"id":"999"}',
                        },
                    }],
                }, SimpleNamespace(model_id="fake")

            original = agent_runtime_v2.model_gateway.chat_completion_message
            agent_runtime_v2.model_gateway.chat_completion_message = fake_message
            try:
                result = await agent_runtime_v2.run(
                    db, user=user, project=None, project_id=16,
                    conversation_id="C5", message="看看附件", attachment_ids=[1],
                )
            finally:
                agent_runtime_v2.model_gateway.chat_completion_message = original
            self.assertIn("重复调用", result["reply"])
        self._run(inner)



if __name__ == "__main__":
    unittest.main(verbosity=2)
