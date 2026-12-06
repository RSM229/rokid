import unittest
from unittest.mock import AsyncMock, patch

from app.services import agent_tools_read, kb_search, rag_index, rag_read_metrics
from app.services.agent_tool_base import ToolContext

DOC = {"source_id": "user_kb/12/doc.pdf", "source_name": "doc", "kb_id": 12,
       "chunks": 2, "text": "正文"}


class FakeUser:
    id = 7


class RagReadMetricsTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        rag_read_metrics.reset()

    def _ctx(self):
        return ToolContext(db=object(), user=FakeUser())

    async def _call(self, args):
        with patch.object(kb_search, "accessible_kb_ids", new=AsyncMock(return_value=[12])):
            return await agent_tools_read._knowledge_read(self._ctx(), args)

    async def test_entity_success(self):
        with patch.object(rag_index, "read_source_by_entity", return_value={**DOC, "source_entity_id": 42}):
            result = await self._call({"source_entity_id": 42})
        self.assertTrue(result["ok"])
        self.assertEqual(rag_read_metrics.snapshot()["entity"], 1)

    async def test_entity_failure_falls_back(self):
        with patch.object(rag_index, "read_source_by_entity", return_value=None), \
             patch.object(rag_index, "read_source", return_value=DOC):
            result = await self._call({"source_entity_id": 42, "source_id": "user_kb/12/doc.pdf"})
        self.assertTrue(result["ok"])
        self.assertEqual(rag_read_metrics.snapshot()["fallback"], 1)

    async def test_source_only_path(self):
        with patch.object(rag_index, "source_entity_id_for", return_value=None), \
             patch.object(rag_index, "read_source", return_value=DOC):
            result = await self._call({"source_id": "user_kb/12/doc.pdf"})
        self.assertTrue(result["ok"])
        self.assertEqual(rag_read_metrics.snapshot()["path"], 1)

    async def test_missing(self):
        with patch.object(rag_index, "source_entity_id_for", return_value=None), \
             patch.object(rag_index, "read_source", return_value=None):
            result = await self._call({"source_id": "missing"})
        self.assertFalse(result.get("data"))
        self.assertEqual(rag_read_metrics.snapshot()["missing"], 1)


if __name__ == "__main__":
    unittest.main()
