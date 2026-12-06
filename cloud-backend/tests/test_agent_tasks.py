import unittest
from unittest.mock import AsyncMock, patch

from app.models.task_assignment import TaskAssignment
from app.models.user import User
from app.services import agent_tools_tasks
from app.services.agent_tool_base import ToolContext


class FakeDb:
    def __init__(self):
        self.rows = []
        self.commits = 0

    def add(self, row):
        self.rows.append(row)

    async def flush(self):
        pass

    async def commit(self):
        self.commits += 1

    async def rollback(self):
        pass

    async def get(self, model, ident):
        if model is User:
            return User(id=9, username="z", real_name="张三")
        if model is TaskAssignment:
            return TaskAssignment(id=ident, status="待接单")
        return None


class FakeUser:
    id = 7
    username = "boss"
    real_name = "李四"


class DispatchTaskTest(unittest.IsolatedAsyncioTestCase):
    async def test_dispatch_commits_audit(self):
        db = FakeDb()
        ctx = ToolContext(db=db, user=FakeUser(), project_id=3)
        member = (object(), User(id=9, username="z", real_name="张三"))
        with patch.object(agent_tools_tasks, "project_members_with_permission",
                          new=AsyncMock(return_value=[member])), \
             patch.object(agent_tools_tasks, "create_task",
                          new=AsyncMock(return_value={"task_id": 5})):
            result = await agent_tools_tasks._dispatch_task(
                ctx, {"title": "巡检", "assignee_name": "张三"},
            )
        self.assertTrue(result["ok"])
        self.assertEqual(result["data"]["task_id"], 5)
        self.assertEqual(db.commits, 1)
        self.assertTrue(any(type(row).__name__ == "SecurityAudit" for row in db.rows))


if __name__ == "__main__":
    unittest.main()
