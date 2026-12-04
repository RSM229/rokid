"""会话跨项目判定单测（不依赖真实 DB）。"""
import unittest

from app.services import agent_scope


class FakeUser:
    id = 39
    project_id = 15
    org_role = None

    def is_super_admin(self):
        return False


class MismatchTest(unittest.IsolatedAsyncioTestCase):
    async def test_cross_project_raises(self):
        async def fake_roles(_db, _user_id, _project_id):
            return ["inspector"]

        async def fake_bound(_db, _user_id, _conversation_id):
            return 16

        original_roles = agent_scope.member_role_codes
        original_bound = agent_scope.get_conversation_project_id
        agent_scope.member_role_codes = fake_roles
        agent_scope.get_conversation_project_id = fake_bound
        try:
            with self.assertRaises(agent_scope.ConversationProjectMismatch):
                await agent_scope.resolve_agent_scope(None, FakeUser(), "bound-other-project")
        finally:
            agent_scope.member_role_codes = original_roles
            agent_scope.get_conversation_project_id = original_bound

    async def test_unbound_conversation_allowed(self):
        async def fake_roles(_db, _user_id, _project_id):
            return ["inspector"]

        async def fake_bound(_db, _user_id, _conversation_id):
            return agent_scope.UNBOUND

        original_roles = agent_scope.member_role_codes
        original_bound = agent_scope.get_conversation_project_id
        agent_scope.member_role_codes = fake_roles
        agent_scope.get_conversation_project_id = fake_bound
        try:
            scope = await agent_scope.resolve_agent_scope(None, FakeUser(), "new-conversation")
            self.assertEqual(scope.project_id, 15)
        finally:
            agent_scope.member_role_codes = original_roles
            agent_scope.get_conversation_project_id = original_bound


if __name__ == "__main__":
    unittest.main()
