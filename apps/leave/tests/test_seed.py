from io import StringIO

from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.test import TestCase

from apps.accounts.models import User
from apps.audit.models import AuditLog
from apps.leave.models import LeaveRequest


class SeedCommandTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed", stdout=StringIO())

    def test_creates_people_and_requests_in_every_status(self):
        self.assertGreater(User.objects.count(), 30)
        statuses = set(LeaveRequest.objects.values_list("status", flat=True))
        self.assertEqual(statuses, set(LeaveRequest.Status.values))

    def test_no_overlapping_active_requests(self):
        with connection.cursor() as c:
            c.execute("""
                select count(*) from leave_leaverequest a join leave_leaverequest b
                  on a.user_id = b.user_id and a.id < b.id
                 and a.status in ('pending','approved') and b.status in ('pending','approved')
                 and daterange(a.start_date, a.end_date, '[]') && daterange(b.start_date, b.end_date, '[]')
            """)
            self.assertEqual(c.fetchone()[0], 0)

    def test_every_request_has_a_create_audit_row(self):
        ids = {str(i) for i in LeaveRequest.objects.values_list("id", flat=True)}
        logged = set(AuditLog.objects.filter(action="create").values_list("entity_id", flat=True))
        self.assertEqual(ids, logged)

    def test_refuses_to_run_twice_without_reset(self):
        with self.assertRaises(CommandError):
            call_command("seed", stdout=StringIO())
