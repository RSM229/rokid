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


if __name__ == "__main__":
    unittest.main()
