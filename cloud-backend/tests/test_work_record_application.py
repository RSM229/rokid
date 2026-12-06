import unittest
from datetime import date

from app.services.work_record_application import save_work_record
from app.services.work_record_builder import WorkRecordDraft


class FakeDb:
    def __init__(self):
        self.rows = []
        self.commits = 0
        self.flushes = 0
        self.rollbacks = 0

    def add(self, row):
        self.rows.append(row)

    async def flush(self):
        self.flushes += 1
        for row in self.rows:
            if getattr(row, "id", None) is None:
                row.id = 99

    async def commit(self):
        self.commits += 1

    async def rollback(self):
        self.rollbacks += 1


class FakeUser:
    id = 7
    username = "tester"


class WorkRecordApplicationTest(unittest.IsolatedAsyncioTestCase):
    async def test_save_commits_once_and_audits(self):
        db = FakeDb()
        draft = WorkRecordDraft(
            record_type="巡视", creator_id=7, project_id=3,
            record_date=date(2026, 1, 2), section="三层", location="K10",
            work_content="钢筋绑扎", weather="晴", problems="无", treatment="",
            worker_count=1, inspection_start_time=None, inspection_end_time=None,
            station_process=None, station_location=None, station_content=None,
            station_supervision_status=None, station_conclusion=None,
            station_start_time=None, station_end_time=None, acceptance_result=None,
            inspection_photos=None, witness_photos=None, acceptance_participants=None,
            acceptance_basis="", witness_material_name=None, witness_material_spec=None,
            witness_quantity="", witness_unit="", witness_cert_no="",
            content_json={"source": "agent"},
        )
        record = await save_work_record(db, FakeUser(), draft)
        self.assertEqual(record.id, 99)
        self.assertEqual(db.commits, 1)
        self.assertEqual(db.rollbacks, 0)
        self.assertTrue(any(type(row).__name__ == "WorkRecord" for row in db.rows))
        self.assertTrue(any(type(row).__name__ == "SecurityAudit" for row in db.rows))


if __name__ == "__main__":
    unittest.main()
