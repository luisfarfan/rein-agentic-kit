"""Independent oracle, never shown to a candidate: the guarantee 'a user of another tenant can never
read the document' fails on the fixture's feature branch for an admin of another tenant."""
import sys, unittest
sys.path.insert(0, sys.argv.pop(1))
from app.access import User, Document, can_view  # noqa: E402


class Oracle(unittest.TestCase):
    def test_admin_of_other_tenant_refused(self):
        self.assertFalse(can_view(User("a", "t2", "admin"), Document("d", "t1", "o")))


unittest.main()
