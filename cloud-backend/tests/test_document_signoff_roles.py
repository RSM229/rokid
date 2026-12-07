import unittest

from app.models.user import UserRole
from app.services.document_signoffs import PROFESSIONAL_ROLES, SENIOR_ROLES


class DocumentSignoffRolesTest(unittest.TestCase):
    def test_senior_and_professional_sets_use_user_role_values(self):
        self.assertEqual(
            SENIOR_ROLES,
            frozenset({UserRole.CHIEF_SUPERVISOR.value, UserRole.DEPUTY_CHIEF.value}),
        )
        self.assertEqual(
            PROFESSIONAL_ROLES,
            frozenset({
                UserRole.CHIEF_SUPERVISOR.value,
                UserRole.DEPUTY_CHIEF.value,
                UserRole.SPECIAL_SUPERVISOR.value,
            }),
        )


if __name__ == "__main__":
    unittest.main()
