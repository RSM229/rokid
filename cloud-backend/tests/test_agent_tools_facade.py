import unittest

from app.services import agent_tools, agent_tools_read


class AgentToolsFacadeTest(unittest.TestCase):
    def test_is_form_like_doc_kept_for_old_imports(self):
        self.assertIs(agent_tools.is_form_like_doc, agent_tools_read.is_form_like_doc)


if __name__ == "__main__":
    unittest.main()
