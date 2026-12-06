import unittest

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


if __name__ == "__main__":
    unittest.main()
