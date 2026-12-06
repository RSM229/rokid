import unittest
from datetime import date
from unittest.mock import patch

from app.services import work_record_contract
from app.services.work_record_contract import resolve_work_record_contract


class WorkRecordContractTest(unittest.TestCase):
    def test_success_returns_values_and_snapshot(self):
        resolved = {
            "missing_fields": [],
            "invalid_fields": [],
            "conflicts": [],
            "values": {"section": "三层", "empty": ""},
            "contract_version": "v1",
            "sources": {"section": "user"},
        }
        with patch.object(work_record_contract, "resolve_event_form", return_value=resolved):
            result = resolve_work_record_contract(
                {}, record_type="巡视", record_date=date(2026, 1, 2),
                section="三层", location="K10", content="钢筋",
                form="gd_b_214_xunshi", write_through=True,
                project=None, extracted={}, draft_version=0,
            )
        self.assertIsNone(result.error)
        self.assertEqual(result.values, {"section": "三层"})
        self.assertEqual(result.snapshot["form_code"], "gd_b_214_xunshi")
        self.assertEqual(result.snapshot["form_contract_version"], "v1")

    def test_conflict_returns_need_more_error(self):
        resolved = {
            "missing_fields": [],
            "invalid_fields": [],
            "conflicts": [{"label": "施工部位", "candidates": [{"value": "A"}, {"value": "B"}]}],
        }
        with patch.object(work_record_contract, "resolve_event_form", return_value=resolved):
            result = resolve_work_record_contract(
                {}, record_type="巡视", record_date=date(2026, 1, 2),
                section="三层", location="K10", content="钢筋",
                form="gd_b_214_xunshi", write_through=False,
                project=None, extracted={}, draft_version=0,
            )
        self.assertIsNotNone(result.error)
        self.assertFalse(result.error["ok"])
        self.assertEqual(result.error["need_more"], ["施工部位"])


if __name__ == "__main__":
    unittest.main()
