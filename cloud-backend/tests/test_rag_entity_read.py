import unittest
from unittest.mock import patch

from app.services import rag_index
from app.services.rag_index import _relative_kb_path


class RelativeKbPathTest(unittest.TestCase):
    def test_absolute_inside_root(self):
        self.assertEqual(
            _relative_kb_path("/app/知识库/user_kb/12/doc.pdf", root="/app/知识库"),
            "user_kb/12/doc.pdf",
        )

    def test_relative_unchanged(self):
        self.assertEqual(_relative_kb_path("user_kb/12/doc.pdf"), "user_kb/12/doc.pdf")

    def test_outside_root_returns_none(self):
        self.assertIsNone(_relative_kb_path("/other/doc.pdf", root="/app/知识库"))


class SourceEntityResolverTest(unittest.TestCase):
    def test_single_entity_is_resolved(self):
        entries = [{
            "source_type": rag_index.SOURCE_TYPE_KNOWLEDGE,
            "source_id": "user_kb/12/doc.pdf",
            "source_entity_id": 42,
        }]
        with patch.object(rag_index, "_get_entries", return_value=entries):
            self.assertEqual(rag_index.source_entity_id_for("user_kb/12/doc.pdf"), 42)

    def test_ambiguous_entity_returns_none(self):
        entries = [
            {"source_type": rag_index.SOURCE_TYPE_KNOWLEDGE, "source_id": "x", "source_entity_id": 42},
            {"source_type": rag_index.SOURCE_TYPE_KNOWLEDGE, "source_id": "x", "source_entity_id": 43},
        ]
        with patch.object(rag_index, "_get_entries", return_value=entries):
            self.assertIsNone(rag_index.source_entity_id_for("x"))


if __name__ == "__main__":
    unittest.main()
