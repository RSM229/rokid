"""runtime 工具可见性按权限过滤。"""
import unittest

from app.services import agent_runtime_v2, agent_tools


class DeniedUser:
    def has_permission(self, _permission):
        return False


class AllowedUser:
    def has_permission(self, _permission):
        return True


class RuntimeVisibilityTest(unittest.TestCase):
    def test_denied_user_gets_only_permissionless_tools(self):
        names = {item["function"]["name"] for item in agent_runtime_v2._available_schemas(DeniedUser())}
        expected = {spec.name for spec in agent_tools.TOOLS if not spec.permission}
        self.assertTrue(names.issubset(expected))
        self.assertIn("skill_load", names)

    def test_allowed_user_gets_proposal_tools(self):
        names = {item["function"]["name"] for item in agent_runtime_v2._available_schemas(AllowedUser())}
        self.assertIn("proposal_create_work_records", names)
        self.assertIn("proposal_create_hazard", names)


if __name__ == "__main__":
    unittest.main()
