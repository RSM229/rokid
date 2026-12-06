import unittest
from datetime import date
from unittest.mock import patch

from app.services import work_record_parallel
from app.services.agent_tool_base import ToolContext


class FakeDb:
    def __init__(self):
        self.rows = []
        self.commits = 0
        self.rollbacks = 0
        self.flushes = 0

    def add(self, row):
        self.rows.append(row)

    async def flush(self):
        self.flushes += 1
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

    def has_permission(self, _permission):
        return True


class ParallelInspectionTest(unittest.IsolatedAsyncioTestCase):
    async def test_creates_in_one_uow(self):
        db = FakeDb()
        ctx = ToolContext(db=db, user=FakeUser(), project_id=3, project=None)
        resolved = {
            "missing_fields": [],
            "invalid_fields": [],
            "conflicts": [],
            "values": {
                "record": "记录内容",
                "instrument": "仪器",
                "measure_data": "数据",
                "section": "三层",
                "acceptance_content": "验收项",
                "method": "方法",
                "basis": "依据",
                "conclusion": "合格",
                "handling": "无",
            },
        }
        with patch.object(work_record_parallel, "resolve_event_form", return_value=resolved):
            result = await work_record_parallel.create_parallel_inspection(
                ctx,
                {},
                record_date=date(2026, 1, 2),
                section="三层",
                location="K10",
                content="记录内容",
                draft_version=0,
            )

        self.assertTrue(result["ok"])
        self.assertEqual(result["data"]["record_type"], "平行检验")
        self.assertEqual(db.commits, 1)
        self.assertEqual(db.rollbacks, 0)
        self.assertTrue(any(type(row).__name__ == "ParallelInspection" for row in db.rows))


if __name__ == "__main__":
    unittest.main()
