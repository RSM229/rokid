"""Anthropic XML 工具调用兜底解析测试（仅最后防线）。"""
import json
import unittest

from app.services.agent_runtime_v2 import _parse_text_tool_calls

SAMPLE = (
    "已读材料。\n\n<\uff5cDSML\uff5c tool_calls>\n"
    '<invoke name="proposal_create_work_records">\n'
    '<parameter name="candidates" string="true">'
    '[{"record_type":"巡视","content":"SS-w26沉井准备施工"}]'
    "</parameter>\n</invoke>\n</tool_calls>"
)


class TextToolCallTest(unittest.TestCase):
    def test_parses_anthropic_invoke(self):
        calls, cleaned = _parse_text_tool_calls(SAMPLE)
        self.assertEqual(len(calls), 1)
        function = calls[0]["function"]
        self.assertEqual(function["name"], "proposal_create_work_records")
        args = json.loads(function["arguments"])
        self.assertEqual(args["candidates"][0]["record_type"], "巡视")
        self.assertNotIn("<｜DSML｜ calls>", cleaned)

    def test_plain_text_unchanged(self):
        calls, cleaned = _parse_text_tool_calls("你好")
        self.assertEqual(calls, [])
        self.assertEqual(cleaned, "你好")


if __name__ == "__main__":
    unittest.main()
