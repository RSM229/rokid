import unittest
from unittest.mock import patch

from app.services import agent_tools_hazards
from app.services.agent_tool_base import ToolContext


class FakeDb:
    def __init__(self):
        self.rows = []
        self.commits = 0
        self.rollbacks = 0

    def add(self, row):
        self.rows.append(row)

    async def flush(self):
        for row in self.rows:
            if getattr(row, "id", None) is None:
                row.id = 1

    async def commit(self):
        self.commits += 1

    async def rollback(self):
        self.rollbacks += 1


class FakeUser:
    id = 7
    username = "tester"


class CreateHazardTest(unittest.IsolatedAsyncioTestCase):
    async def test_creates_hazard_in_one_uow(self):
        db = FakeDb()
        ctx = ToolContext(db=db, user=FakeUser(), project_id=3, message="楼面积水")
        payload = {
            "has_hazard": True,
            "risk_status": "存在隐患",
            "risk_category": "文明施工",
            "top1_risk": "积水滑倒",
            "evidence": ["楼面积水"],
            "recheck_suggestion": ["排水"],
        }
        with patch.object(agent_tools_hazards, "llm_json", return_value=payload):
            result = await agent_tools_hazards._create_hazard(ctx, {"description": "楼面积水"})
        self.assertTrue(result["ok"])
        self.assertEqual(db.commits, 1)
        self.assertEqual(db.rollbacks, 0)
        self.assertTrue(any(type(row).__name__ == "Hazard" for row in db.rows))
        self.assertTrue(any(type(row).__name__ == "SecurityAudit" for row in db.rows))


if __name__ == "__main__":
    unittest.main()
