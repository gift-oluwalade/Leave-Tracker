from datetime import date

from django.test import TestCase

from apps.audit.models import AuditLog
from apps.audit.services import log_action
from apps.leave.tests.factories import make_org, make_request


class LogActionTests(TestCase):
    def setUp(self):
        o = make_org()
        self.user = o["employee"]
        self.req = make_request(self.user, o["annual"], date(2027, 3, 1), date(2027, 3, 2))

    def test_writes_one_row_with_serialisable_details(self):
        row = log_action(self.user, "create", self.req, start_date=self.req.start_date, days=self.req.working_days)
        row.refresh_from_db()
        self.assertEqual((row.actor, row.entity_type, row.entity_id), (self.user, "leave.leaverequest", str(self.req.pk)))
        self.assertEqual(row.details["start_date"], "2027-03-01")
        self.assertEqual(AuditLog.objects.count(), 1)

    def test_unknown_action_rejected(self):
        with self.assertRaises(ValueError):
            log_action(self.user, "explode", self.req)

    def test_rows_are_append_only(self):
        row = log_action(self.user, "create", self.req)
        row.action = "update"
        with self.assertRaises(ValueError):
            row.save()
        with self.assertRaises(ValueError):
            row.delete()
