import unittest

from app.models.work_record import WorkRecordType
from app.services import record_types


class RecordTypesTest(unittest.TestCase):
    def test_values_match_enum(self):
        self.assertEqual(record_types.INSPECTION, WorkRecordType.INSPECTION.value)
        self.assertEqual(record_types.ACCEPTANCE, WorkRecordType.ACCEPTANCE.value)
        self.assertEqual(record_types.WITNESS, WorkRecordType.WITNESS.value)
        self.assertEqual(record_types.STATION, WorkRecordType.STATION.value)

    def test_agent_only_types(self):
        self.assertEqual(record_types.PARALLEL_INSPECTION, "平行检验")
        self.assertEqual(record_types.PENDING, "待定")


if __name__ == "__main__":
    unittest.main()
