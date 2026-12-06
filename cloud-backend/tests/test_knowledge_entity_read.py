import unittest
from unittest.mock import AsyncMock, patch

from app.services import agent_tools_read, kb_search, rag_index
from app.services.agent_tool_base import ToolContext


class FakeUser:
    id = 7


class KnowledgeEntityReadTest(unittest.IsolatedAsyncioTestCase):
    def _ctx(self):
        return ToolContext(db=object(), user=FakeUser())

    async def test_entity_id_preferred(self):
        doc = {
            "source_id": "user_kb/12/doc.pdf", "source_entity_id": 42,
            "source_name": "doc", "kb_id": 12, "chunks": 2, "text": "正文",
        }
        with patch.object(kb_search, "accessible_kb_ids", new=AsyncMock(return_value=[12])), \
             patch.object(rag_index, "read_source_by_entity", return_value=doc) as by_entity, \
             patch.object(rag_index, "read_source", return_value=doc) as by_path:
            result = await agent_tools_read._knowledge_read(self._ctx(), {"source_entity_id": 42})
        self.assertTrue(result["ok"])
        self.assertEqual(result["data"]["source_entity_id"], 42)
        by_entity.assert_called_once()
        by_path.assert_not_called()

    async def test_source_id_resolves_entity_and_prefers_entity(self):
        doc = {
            "source_id": "user_kb/12/doc.pdf", "source_entity_id": 42,
            "source_name": "doc", "kb_id": 12, "chunks": 2, "text": "正文",
        }
        with patch.object(kb_search, "accessible_kb_ids", new=AsyncMock(return_value=[12])), \
             patch.object(rag_index, "source_entity_id_for", return_value=42) as resolver, \
             patch.object(rag_index, "read_source_by_entity", return_value=doc) as by_entity, \
             patch.object(rag_index, "read_source", return_value=doc) as by_path:
            result = await agent_tools_read._knowledge_read(
                self._ctx(), {"source_id": "user_kb/12/doc.pdf"},
            )
        self.assertTrue(result["ok"])
        resolver.assert_called_once_with("user_kb/12/doc.pdf")
        by_entity.assert_called_once()
        by_path.assert_not_called()

    async def test_fallback_to_path_when_entity_missing(self):
        doc = {
            "source_id": "user_kb/12/doc.pdf", "source_name": "doc",
            "kb_id": 12, "chunks": 2, "text": "正文",
        }
        with patch.object(kb_search, "accessible_kb_ids", new=AsyncMock(return_value=[12])), \
             patch.object(rag_index, "read_source_by_entity", return_value=None), \
             patch.object(rag_index, "read_source", return_value=doc) as by_path:
            result = await agent_tools_read._knowledge_read(
                self._ctx(), {"source_id": "user_kb/12/doc.pdf", "source_entity_id": 42},
            )
        self.assertTrue(result["ok"])
        by_path.assert_called_once()


if __name__ == "__main__":
    unittest.main()
