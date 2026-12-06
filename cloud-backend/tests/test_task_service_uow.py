import unittest
from unittest.mock import AsyncMock, patch

from app.models.user import User
from app.services import task_service


class FakeResult:
    def __init__(self, value):
        self.value = value

    def scalar_one_or_none(self):
        return self.value


class FakeDb:
    def __init__(self, assignee):
        self.assignee = assignee
        self.rows = []
        self.commits = 0
        self.rollbacks = 0
        self.flushes = 0

    async def execute(self, _stmt):
        return FakeResult(self.assignee)

    def add(self, row):
        self.rows.append(row)

    async def flush(self):
        self.flushes += 1
        for row in self.rows:
            if getattr(row, "id", None) is None:
                row.id = 5

    async def refresh(self, _row):
        return None

    async def commit(self):
        self.commits += 1

    async def rollback(self):
        self.rollbacks += 1


class FakeUser:
    def __init__(self, ident, name):
        self.id = ident
        self.username = f"u{ident}"
        self.real_name = name


class TaskServiceUoWTest(unittest.IsolatedAsyncioTestCase):
    async def test_audit_is_in_same_uow_as_task(self):
        assignee = FakeUser(9, "张三")
        db = FakeDb(assignee)
        with patch.object(task_service, "member_role_codes",
                          new=AsyncMock(return_value=["inspector"])), \
             patch.object(task_service, "permissions_for_roles",
                          return_value={"task_receive", "task_assign"}), \
             patch("app.services.szjt_todo_hook.notify_todo_assigned"):
            result = await task_service.create_task(
                db,
                project_id=3,
                user=FakeUser(7, "李四"),
                title="巡检",
                assignee_id=9,
                notify_glasses=False,
                audit_entity="task_assignment",
            )
        self.assertEqual(result["task_id"], 5)
        self.assertEqual(db.commits, 1)
        self.assertEqual(db.rollbacks, 0)
        names = {type(row).__name__ for row in db.rows}
        self.assertIn("TaskAssignment", names)
        self.assertIn("SecurityAudit", names)


if __name__ == "__main__":
    unittest.main()
