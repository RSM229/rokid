import unittest
from datetime import date, datetime

from app.models.work_record import WorkRecordStatus
from app.services.work_record_builder import WorkRecordDraft, build_work_record


class WorkRecordBuilderTest(unittest.TestCase):
    def test_maps_draft_to_entity_without_db(self):
        content = {"source": "agent", "voice_text": "现场巡视"}
        draft = WorkRecordDraft(
            record_type="巡视",
            creator_id=7,
            project_id=3,
            record_date=date(2026, 1, 2),
            section="三层梁板",
            location="K10",
            work_content="钢筋绑扎",
            weather="晴",
            problems="无",
            treatment="",
            worker_count=5,
            inspection_start_time=datetime(2026, 1, 2, 9, 0),
            inspection_end_time=datetime(2026, 1, 2, 10, 0),
            station_process=None,
            station_location=None,
            station_content=None,
            station_supervision_status=None,
            station_conclusion=None,
            station_start_time=None,
            station_end_time=None,
            acceptance_result=None,
            inspection_photos=["a.jpg"],
            witness_photos=None,
            acceptance_participants=None,
            acceptance_basis="",
            witness_material_name=None,
            witness_material_spec=None,
            witness_quantity="",
            witness_unit="",
            witness_cert_no="",
            content_json=content,
        )
        record = build_work_record(draft)
        self.assertEqual(record.record_type, "巡视")
        self.assertEqual(record.status, WorkRecordStatus.DRAFT.value)
        self.assertEqual(record.creator_id, 7)
        self.assertEqual(record.project_id, 3)
        self.assertEqual(record.section, "三层梁板")
        self.assertEqual(record.worker_count, 5)
        self.assertEqual(record.inspection_photos, ["a.jpg"])
        self.assertIs(record.content_json, content)


if __name__ == "__main__":
    unittest.main()
