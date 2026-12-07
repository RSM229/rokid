import json
import unittest
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, patch

from app.models.document import Document, DocStatus
from app.models.hazard import Hazard
from app.models.parallel import ParallelInspection
from app.models.security_audit import SecurityAudit
from app.models.work_record import WorkRecord
from app.services import agent_tools_undo
from app.services.agent_tool_base import ToolContext


class FakeResult:
    def __init__(self, rows):
        self._rows = rows

    def scalars(self):
        return self

    def all(self):
        return self._rows


class FakeDb:
    def __init__(self, rows=None, select_rows=None):
        self.rows = rows or {}
        self.select_rows = list(select_rows or [])
        self.added = []
        self.deleted = []
        self.commits = 0
        self.flushes = 0
        self.updates = []

    async def get(self, model, ident):
        return self.rows.get((model, ident))

    async def execute(self, stmt, params=None):
        sql = str(stmt)
        if "security_audit" in sql.lower():
            rows = self.select_rows.pop(0) if self.select_rows else []
            return FakeResult(rows)
        self.updates.append((sql, params))
        return FakeResult([])

    def add(self, row):
        self.added.append(row)

    async def delete(self, row):
        self.deleted.append(row)

    async def flush(self):
        self.flushes += 1

    async def commit(self):
        self.commits += 1

    async def rollback(self):
        pass


class FakeUser:
    id = 7
    username = "tester"
    real_name = "测试"


class UndoEntityTest(unittest.IsolatedAsyncioTestCase):
    async def test_undo_work_record_clears_task_and_deletes(self):
        db = FakeDb({(WorkRecord, 1): WorkRecord(id=1, creator_id=7, created_at=datetime.now())})
        ctx = ToolContext(db=db, user=FakeUser(), project_id=3)
        with patch.object(agent_tools_undo, "_prepare_business_object_delete", new=AsyncMock()):
            result = await agent_tools_undo.undo_entity(ctx, "work_record", 1)
        self.assertTrue(result["ok"])
        self.assertEqual(db.commits, 1)
        self.assertEqual(len(db.deleted), 1)
        self.assertTrue(any("task_assignments" in sql for sql, _ in db.updates))

    async def test_undo_draft_document_detaches_and_deletes(self):
        doc = Document(id=2, creator_id=7, status=DocStatus.DRAFT.value)
        db = FakeDb({(Document, 2): doc})
        ctx = ToolContext(db=db, user=FakeUser(), project_id=3)
        with patch.object(agent_tools_undo, "_prepare_business_object_delete", new=AsyncMock()):
            result = await agent_tools_undo.undo_entity(ctx, "document", 2)
        self.assertTrue(result["ok"])
        self.assertEqual(db.commits, 1)
        self.assertEqual(db.deleted, [doc])
        self.assertTrue(any("generated_doc_id" in sql for sql, _ in db.updates))

    async def test_undo_hazard_clears_links_and_deletes(self):
        hazard = Hazard(id=3, reporter_id=7, created_at=datetime.now())
        db = FakeDb({(Hazard, 3): hazard})
        ctx = ToolContext(db=db, user=FakeUser(), project_id=3)
        result = await agent_tools_undo.undo_entity(ctx, "hazard", 3)
        self.assertTrue(result["ok"])
        self.assertEqual(db.commits, 1)
        self.assertEqual(db.deleted, [hazard])
        self.assertTrue(any("image_records" in sql for sql, _ in db.updates))
        self.assertTrue(any("rectifications" in sql for sql, _ in db.updates))

    async def test_undo_parallel_with_draft_doc_deletes_both(self):
        doc = Document(id=4, creator_id=7, status=DocStatus.DRAFT.value)
        inspection = ParallelInspection(
            id=5, user_id=7, created_at=datetime.now(), generated_doc_id=4,
        )
        db = FakeDb({(ParallelInspection, 5): inspection, (Document, 4): doc})
        ctx = ToolContext(db=db, user=FakeUser(), project_id=3)
        with patch.object(agent_tools_undo, "_prepare_business_object_delete", new=AsyncMock()):
            result = await agent_tools_undo.undo_entity(ctx, "parallel_inspection", 5)
        self.assertTrue(result["ok"])
        self.assertEqual(db.commits, 1)
        self.assertEqual(db.deleted, [doc, inspection])

    async def test_old_hazard_is_not_deleted(self):
        hazard = Hazard(
            id=6, reporter_id=7, created_at=datetime.now() - timedelta(hours=25),
        )
        db = FakeDb({(Hazard, 6): hazard})
        ctx = ToolContext(db=db, user=FakeUser(), project_id=3)
        result = await agent_tools_undo.undo_entity(ctx, "hazard", 6)
        self.assertTrue(result["ok"])
        self.assertIn("超过 24 小时", result["reply"])
        self.assertEqual(db.deleted, [])
        self.assertEqual(db.commits, 0)


class UndoLastActionTest(unittest.IsolatedAsyncioTestCase):
    async def test_picks_latest_unundone_write_and_undoes_document(self):
        audit = SecurityAudit(
            id=9, user_id=7, action="agent_write",
            detail=json.dumps({"entity": "document", "id": 2}),
            created_at=datetime.now(),
        )
        doc = Document(id=2, creator_id=7, status=DocStatus.DRAFT.value)
        db = FakeDb({(Document, 2): doc}, select_rows=[[audit], []])
        ctx = ToolContext(db=db, user=FakeUser(), project_id=3)
        with patch.object(agent_tools_undo, "_prepare_business_object_delete", new=AsyncMock()):
            result = await agent_tools_undo._undo_last_action(ctx, {})
        self.assertTrue(result["ok"])
        self.assertEqual(result["data"]["entity"], "document")
        self.assertEqual(db.commits, 1)
        self.assertEqual(db.deleted, [doc])

    async def test_no_target_returns_hint(self):
        db = FakeDb(select_rows=[[], []])
        ctx = ToolContext(db=db, user=FakeUser(), project_id=3)
        result = await agent_tools_undo._undo_last_action(ctx, {})
        self.assertTrue(result["ok"])
        self.assertIn("没有找到可撤销", result["reply"])
        self.assertEqual(db.commits, 0)


if __name__ == "__main__":
    unittest.main()
