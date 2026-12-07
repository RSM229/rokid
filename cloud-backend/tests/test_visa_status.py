import unittest

from app.models.visa import VisaStatus
from app.routers import visa


class VisaStatusTest(unittest.TestCase):
    def test_router_status_sets_match_enum(self):
        values = (
            VisaStatus.DRAFT.value, VisaStatus.PENDING.value,
            VisaStatus.APPROVED.value, VisaStatus.REJECTED.value,
        )
        self.assertEqual(visa.VISA_STATUS, values)
        self.assertEqual(
            visa.EDITABLE_STATUS,
            (VisaStatus.DRAFT.value, VisaStatus.REJECTED.value),
        )


if __name__ == "__main__":
    unittest.main()
