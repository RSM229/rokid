import unittest

from app.services import agent_runtime_v2


class _FakeUser:
    def has_permission(self, permission):
        return True


class RuntimeSchemaTrimTests(unittest.TestCase):
    def test_attachment_tools_are_hidden_without_attachments(self):
        schemas = agent_runtime_v2._available_schemas(
            _FakeUser(), step=0, has_attachments=False,
        )
        names = {item["function"]["name"] for item in schemas}
        for name in agent_runtime_v2._ATTACHMENT_TOOL_NAMES:
            self.assertNotIn(name, names)
        self.assertIn("proposal_create_work_records", names)
        self.assertIn("knowledge_query", names)

    def test_attachment_tools_are_present_with_attachments(self):
        schemas = agent_runtime_v2._available_schemas(
            _FakeUser(), step=0, has_attachments=True,
        )
        names = {item["function"]["name"] for item in schemas}
        self.assertTrue(agent_runtime_v2._ATTACHMENT_TOOL_NAMES.issubset(names))

    def test_simple_replies_are_deterministic(self):
        self.assertIn("监理工作台", agent_runtime_v2._simple_reply("你好") or "")
        self.assertIn("不客气", agent_runtime_v2._simple_reply("谢谢") or "")
        self.assertIn("好的", agent_runtime_v2._simple_reply("ok") or "")
        self.assertIsNone(agent_runtime_v2._simple_reply("帮我查一下"))

    def test_query_only_intent(self):
        self.assertTrue(agent_runtime_v2._is_query_only("帮我查一下"))
        self.assertTrue(agent_runtime_v2._is_query_only("查工作记录"))
        self.assertFalse(agent_runtime_v2._is_query_only("整理验收记录"))
        self.assertFalse(agent_runtime_v2._is_query_only("帮我查一下并整理"))

    def test_query_only_schema_omits_proposal_tools(self):
        allowed = set(agent_runtime_v2.READ_CONCURRENCY) | {
            "ask_user", "final", "skill_load", "skill_read", "navigate",
        }
        schemas = agent_runtime_v2._available_schemas(
            _FakeUser(), step=0, has_attachments=False, allowed_names=allowed,
        )
        names = {item["function"]["name"] for item in schemas}
        self.assertNotIn("proposal_create_work_records", names)
        self.assertNotIn("proposal_create_hazard", names)
        self.assertIn("query_work_records", names)

    def test_simple_greeting_uses_lightweight_path(self):
        self.assertTrue(agent_runtime_v2._is_simple_chat(
            "你好", attachment_ids=[], mentions=None, material=None,
            prefill=None, form_values=None, has_history=False,
        ))
        self.assertTrue(agent_runtime_v2._is_simple_chat(
            "谢谢！", attachment_ids=[], mentions=None, material=None,
            prefill=None, form_values=None, has_history=False,
        ))
        self.assertFalse(agent_runtime_v2._is_simple_chat(
            "只回复OK", attachment_ids=[], mentions=None, material=None,
            prefill=None, form_values=None, has_history=False,
        ))

    def test_action_keyword_or_context_disables_lightweight_path(self):
        self.assertFalse(agent_runtime_v2._is_simple_chat(
            "帮我查一下", attachment_ids=[], mentions=None, material=None,
            prefill=None, form_values=None, has_history=False,
        ))
        self.assertFalse(agent_runtime_v2._is_simple_chat(
            "整理验收记录", attachment_ids=[], mentions=None, material=None,
            prefill=None, form_values=None, has_history=False,
        ))
        self.assertFalse(agent_runtime_v2._is_simple_chat(
            "你好", attachment_ids=[], mentions=None, material=None,
            prefill=None, form_values=None, has_history=True,
        ))
        self.assertFalse(agent_runtime_v2._is_simple_chat(
            "你好", attachment_ids=[1], mentions=None, material=None,
            prefill=None, form_values=None, has_history=False,
        ))


if __name__ == "__main__":
    unittest.main()
