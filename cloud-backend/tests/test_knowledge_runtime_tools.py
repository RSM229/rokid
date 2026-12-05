"""P2 知识运行时与工具测试。"""
from __future__ import annotations

import unittest
from types import SimpleNamespace

from app.services.knowledge_compiler import runtime


class FakeUser:
    id = 39

    def has_permission(self, _permission):
        return True


class RuntimeTest(unittest.TestCase):
    def test_pack_loaded(self):
        pack = runtime.load_pack()
        self.assertTrue(pack.get("hash"))
        self.assertGreaterEqual(len(pack.get("rules", [])), 30)
        self.assertGreaterEqual(len(pack.get("templates", [])), 8)

    def test_template_selection(self):
        municipal = runtime.template_get("旁站", "市政")
        building = runtime.template_get("旁站", "房建")
        self.assertTrue(municipal["ok"])
        self.assertEqual(municipal["data"]["form_no"], "市政监-9")
        self.assertTrue(municipal["data"]["required_fields"])
        self.assertGreaterEqual(len(municipal["citations"]), 2)
        self.assertEqual(building["data"]["form_no"], "GD-B-212")

    def test_rule_eval_routing(self):
        result = runtime.rule_eval({"record_type": "旁站记录", "process": "水泥搅拌桩施工"})
        routes = result["data"]["routing"]
        self.assertTrue(routes)
        self.assertEqual(routes[0]["record_type"], "旁站")
        deep = runtime.rule_eval({"record_type": "危大巡视", "process": "深基坑开挖"})
        self.assertEqual(deep["data"]["routing"][0]["form_no"], "AQSZ-J-2.5-2")

    def test_validate_draft(self):
        result = runtime.validate_draft("旁站记录", {"工程名称": "沙盛四路"}, "材料合格证号 123")
        self.assertFalse(result["ok"])
        self.assertTrue(result["data"]["missing_fields"])
        self.assertIn("forbidden_pattern", [item["type"] for item in result["data"]["content_issues"]])

    def test_record_resolve_routing(self):
        deep = runtime.record_resolve("深基坑开挖，支护已完成")
        types = [item["record_type"] for item in deep["data"]["candidates"]]
        self.assertIn("危大巡视", types)
        piling = runtime.record_resolve("水泥搅拌桩施工")
        self.assertIn("旁站", [item["record_type"] for item in piling["data"]["candidates"]])

    def test_knowledge_query(self):
        cases = runtime.knowledge_query("cases", {}, 100)
        self.assertEqual(cases["data"]["count"], 19)
        fields = runtime.knowledge_query("fields", {"record_type": "旁站记录"}, 100)
        self.assertEqual(fields["data"]["count"], 18)
        invalid = runtime.knowledge_query("unknown", {}, 10)
        self.assertFalse(invalid["ok"])
        index = runtime.knowledge_query("template_index", {}, 10)
        self.assertEqual(index["data"]["count"], 1)
        self.assertEqual(index["data"]["items"][0]["municipal_total"], 39)
        self.assertEqual(index["data"]["items"][0]["word_total"], 41)

    def test_case_match(self):
        result = runtime.case_match("混凝土施工")
        self.assertTrue(result["ok"])
        self.assertEqual(result["data"]["cases"][0]["process"], "混凝土施工")
        self.assertTrue(result["citations"])

    def test_process_path(self):
        result = runtime.process_path("工作台录入")
        self.assertTrue(result["ok"])
        self.assertTrue(result["data"]["paths"])

    def test_approval_get(self):
        chain = runtime.approval_get("signoff_chain")
        self.assertTrue(chain["ok"])
        self.assertEqual(chain["data"]["approvals"][0]["steps"], ["提交", "专监复核", "总监签认"])
        self.assertFalse(runtime.approval_get(query="不存在")["ok"])

    def test_table_query(self):
        hit = runtime.table_query("旁站", limit=3)
        self.assertTrue(hit["ok"])
        self.assertEqual(len(hit["data"]["rows"]), 3)
        sheet = runtime.table_query("", "字段清单", 2)
        self.assertTrue(sheet["ok"])
        self.assertEqual({row["sheet"] for row in sheet["data"]["rows"]}, {"字段清单"})
        self.assertFalse(runtime.table_query("不可能存在的词", limit=1)["ok"])

    def test_text_search_and_read_source(self):
        hits = runtime.text_search("旁站", 5)
        self.assertTrue(hits["ok"])
        self.assertTrue(hits["data"]["hits"])
        source = runtime.read_source("每日资料生成规则.md", 11)
        self.assertTrue(source["ok"])
        self.assertTrue(source["data"]["items"])
        missing = runtime.read_source("不存在.md", 1)
        self.assertFalse(missing["ok"])

    def test_validate_plan_gate(self):
        good = {"events": [{"id": "e1", "record_type": "旁站", "content": "施工正常"}]}
        self.assertEqual(runtime.validate_plan(good), [])
        bad = {"events": [{"id": "e1", "record_type": "旁站", "content": "材料合格证号 123"}]}
        issues = runtime.validate_plan(bad)
        self.assertIn("forbidden_pattern", [item["type"] for item in issues])
        unknown = {"events": [{"id": "e1", "record_type": "待定", "content": "x"}]}
        self.assertIn("missing_record_type", [item["type"] for item in runtime.validate_plan(unknown)])
        xunshi = {"events": [{"id": "e1", "record_type": "巡视", "content": "现场正常"}]}
        issues = runtime.validate_plan(xunshi)
        self.assertFalse([item for item in issues if item.get("severity") == "error"])
        witness = {"events": [{"id": "e1", "record_type": "见证记录", "content": "送检",
                               "fields": {"witness_record": {"acceptance_result": "待定（检测结果未出）"}}}]}
        self.assertIn("witness_conclusion_pending",
                      [item["type"] for item in runtime.validate_plan(witness)])
        required = {"events": [{"id": "e1", "record_type": "旁站记录", "content": "施工",
                                "fields": {"gd_b_212_pangzhan": {"unknown": "x"}}}]}
        issues = runtime.validate_plan(required)
        self.assertTrue(any(item["type"] == "missing_required_field" and item["severity"] == "error"
                            for item in issues))
        acceptance = {"events": [{"id": "e1", "record_type": "验收记录", "content": "验收",
                                  "fields": {"acceptance_record": {"section": "k10"}}}]}
        issues = runtime.validate_plan(acceptance)
        self.assertTrue(any(item["type"] == "missing_required_field" and item["severity"] == "error"
                            for item in issues))

    def test_validate_draft_problem_format(self):
        result = runtime.validate_draft("巡视记录", {}, "问题：积水")
        types = [item["type"] for item in result["data"]["content_issues"]]
        self.assertIn("problem_format", types)


class ToolTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        try:
            from app.services import agent_tools
        except ImportError:
            self.skipTest("sqlalchemy/agent_tools unavailable in this interpreter")
        self.agent_tools = agent_tools
        self.ctx = SimpleNamespace(user=FakeUser(), db=None, project_id=None)

    def test_registered_and_safe(self):
        for name in ("template_get", "rule_eval", "validate_draft", "record_resolve",
                     "process_path", "knowledge_query", "case_match", "text_search", "read_source",
                     "table_query", "approval_get", "approval_decide", "read_spill"):
            self.assertIn(name, self.agent_tools.TOOL_BY_NAME)
            self.assertTrue(self.agent_tools.TOOL_BY_NAME[name].concurrency_safe)

    async def test_dispatch_template(self):
        result = await self.agent_tools.dispatch(self.ctx, "template_get", {"record_type": "旁站", "project_type": "市政"})
        self.assertTrue(result["ok"])
        self.assertEqual(result["data"]["form_no"], "市政监-9")

    async def test_dispatch_output_budget(self):
        result = await self.agent_tools.dispatch(self.ctx, "knowledge_query", {"kind": "fields", "limit": 100})
        self.assertTrue(result["ok"])
        self.assertTrue(result.get("spill_id"))
        self.assertIn("truncated", result)
        self.assertLessEqual(len(__import__("json").dumps(result, ensure_ascii=False)), 8000)
        self.assertNotIn("proposal_create_work_records", self.agent_tools._LIMIT_TOOL_NAMES)
        chunk = await self.agent_tools.dispatch(self.ctx, "read_spill", {"spill_id": result["spill_id"]})
        self.assertTrue(chunk["ok"])
        self.assertGreater(len(chunk["data"]["text"]), 0)

    async def test_dispatch_validate(self):
        result = await self.agent_tools.dispatch(self.ctx, "validate_draft", {
            "record_type": "旁站记录", "fields": "{}", "text": "合格证号 123",
        })
        self.assertFalse(result["ok"])
        self.assertTrue(result["data"]["missing_fields"])


if __name__ == "__main__":
    unittest.main()
