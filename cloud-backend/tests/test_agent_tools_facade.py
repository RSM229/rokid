import unittest

from app.services import agent_tools, agent_tools_read, agent_tools_undo


class AgentToolsFacadeTest(unittest.TestCase):
    def test_is_form_like_doc_kept_for_old_imports(self):
        self.assertIs(agent_tools.is_form_like_doc, agent_tools_read.is_form_like_doc)

    def test_undo_aliases_kept_for_old_imports(self):
        self.assertIs(agent_tools.undo_entity, agent_tools_undo.undo_entity)
        self.assertIs(agent_tools._undo_last_action, agent_tools_undo._undo_last_action)


if __name__ == "__main__":
    unittest.main()
