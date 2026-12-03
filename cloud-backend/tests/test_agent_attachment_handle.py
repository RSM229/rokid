"""附件句柄文本的回归测试。

背景：生产探针里模型调用了 attachment_describe，但不知道附件 id，反问用户
「请给出附件编号」。handle_text 必须显式给出 id，并明确要求不要追问。
"""
import unittest
from types import SimpleNamespace

from app.services.agent_attachment_service import handle_text


def _row(attachment_id: int = 7) -> SimpleNamespace:
    return SimpleNamespace(
        id=attachment_id,
        filename="现场记录.txt",
        size=128,
        sha256="a" * 64,
        storage_path="/tmp/attachments/7.txt",
        meta_json={"ext": ".txt"},
    )


class AttachmentHandleTextTest(unittest.TestCase):
    def test_handle_text_exposes_id_and_forbids_asking_user(self):
        text = handle_text(_row(7))
        self.assertIn("id=7", text)
        self.assertIn("不要向用户追问编号", text)
        self.assertIn("attachment_*", text)

    def test_handle_text_uses_row_id_not_hardcoded(self):
        self.assertIn("id=42", handle_text(_row(42)))
