"""工作记录类型 → 专业能力映射（建档不检查，提交/审批检查）。"""
import unittest

from app.routers.work_record import _required_record_permission


class RecordPermissionMapTest(unittest.TestCase):
    def test_known_types(self):
        self.assertEqual(_required_record_permission("验收"), "acceptance")
        self.assertEqual(_required_record_permission("旁站"), "station")
        self.assertEqual(_required_record_permission("巡视"), "inspection")
        self.assertEqual(_required_record_permission("见证"), "witness")

    def test_unknown_type_has_no_permission(self):
        self.assertIsNone(_required_record_permission("待定"))
        self.assertIsNone(_required_record_permission("不存在的类型"))
