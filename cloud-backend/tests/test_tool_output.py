"""工具输出预算与 spill 测试。"""
from __future__ import annotations

import unittest

from app.services import tool_output


class ToolOutputTest(unittest.TestCase):
    def test_small_unchanged(self):
        result = {"ok": True, "reply": "ok", "data": {"rows": [1, 2]}, "citations": [{"x": 1}]}
        self.assertIs(tool_output.limit_result(result, "table_query", 8000), result)

    def test_large_trimmed_and_spilled(self):
        rows = [{"row": index, "text": "x" * 400} for index in range(100)]
        result = {"ok": True, "reply": "ok", "data": {"rows": rows},
                  "citations": [{"doc": "a.xlsx", "sheet": "s", "row": 1}]}
        limited = tool_output.limit_result(result, "table_query", 8000)
        self.assertLessEqual(len(__import__("json").dumps(limited, ensure_ascii=False)), 8000)
        self.assertTrue(limited.get("spill_id"))
        self.assertEqual(limited["citations"], result["citations"])
        self.assertEqual(limited["truncated"]["strategy"], "head_tail_priority")

        chunk = tool_output.read_spill(limited["spill_id"], 0, 4000)
        self.assertTrue(chunk["ok"])
        self.assertEqual(chunk["total_chars"], len(__import__("json").dumps(result, ensure_ascii=False)))
        self.assertGreater(len(chunk["text"]), 0)

    def test_invalid_spill_id(self):
        self.assertFalse(tool_output.read_spill("../etc/passwd")["ok"])
        self.assertFalse(tool_output.read_spill("0" * 31)["ok"])

    def test_priority_keys_kept(self):
        result = {"ok": True, "reply": "r", "data": {"required_fields": ["a"] * 200},
                  "citations": []}
        limited = tool_output.limit_result(result, "template_get", 4000)
        data = limited.get("data") or {}
        self.assertIn("required_fields", data)
        self.assertLessEqual(len(__import__("json").dumps(limited, ensure_ascii=False)), 4000)


if __name__ == "__main__":
    unittest.main()
