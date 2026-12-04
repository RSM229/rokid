"""Skills 加载器单测。"""
import unittest

from app.services import agent_skills


class AgentSkillsTest(unittest.TestCase):
    def test_catalog_contains_domain_skill(self):
        names = [item["name"] for item in agent_skills.list_skills()]
        self.assertIn("supervision-records", names)
        self.assertIn("supervision-records", agent_skills.catalog_for_prompt())

    def test_load_body_and_reference(self):
        skill = agent_skills.load_skill("supervision-records")
        self.assertIn("监理工作记录", skill["body"])
        ref = agent_skills.read_resource("supervision-records", "references/acceptance.md")
        self.assertIn("参验人员", ref)

    def test_traversal_rejected(self):
        with self.assertRaises(ValueError):
            agent_skills.read_resource("supervision-records", "../../../etc/passwd")

    def test_missing_reference_and_skill(self):
        with self.assertRaises(ValueError):
            agent_skills.read_resource("supervision-records", "references/missing.md")
        with self.assertRaises(ValueError):
            agent_skills.load_skill("not-a-skill")


class CapabilityPermissionTest(unittest.TestCase):
    class DeniedUser:
        def has_permission(self, _permission):
            return False

    def test_permission_filter(self):
        from app.services import agent_capabilities

        denied = agent_capabilities.list_capabilities(self.DeniedUser())
        self.assertTrue(all(not item["permissions"] for item in denied))
        self.assertTrue(any(item["kind"] == "skill" for item in denied))


if __name__ == "__main__":
    unittest.main()
