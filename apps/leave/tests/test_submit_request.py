from datetime import date, timedelta
from decimal import Decimal

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.utils import timezone

from apps.audit.models import AuditLog
from apps.leave.dates import add_working_days
from apps.leave.models import LeaveAllowance, LeaveRequest
from apps.leave.services import submit_request

from .factories import make_org, make_request, make_user

S = LeaveRequest.Status


def monday_next_year(week: int = 6) -> date:
    """A Monday well inside next year, so 'start in the past' and year rules never interfere."""
    d = date(timezone.localdate().year + 1, 1, 1) + timedelta(weeks=week)
    return d - timedelta(days=d.weekday())


class SubmitRequestTests(TestCase):
    def setUp(self):
        self.o = make_org()
        self.e = self.o["employee"]
        self.annual = self.o["annual"]
        self.mon = monday_next_year()
        self.fri = self.mon + timedelta(days=4)

    def assertRejected(self, code, *args, **kwargs):
        with self.assertRaises(ValidationError) as ctx:
            submit_request(*args, **kwargs)
        self.assertEqual(ctx.exception.code, code, ctx.exception.message)
        self.assertEqual(LeaveRequest.objects.filter(user=self.e).count(), self.before)
        self.assertFalse(AuditLog.objects.filter(action="create", actor=self.e).count() > self.before_audit)
        return ctx.exception.message

    def _snapshot(self):
        self.before = LeaveRequest.objects.filter(user=self.e).count()
        self.before_audit = AuditLog.objects.filter(action="create", actor=self.e).count()

    # -- success ------------------------------------------------------------------

    def test_creates_pending_request_with_working_days_and_one_audit_row(self):
        r = submit_request(self.e, self.annual, self.mon, self.fri + timedelta(days=3), "  Holiday  ")
        self.assertEqual((r.status, r.working_days, r.reason), (S.PENDING, Decimal(6), "Holiday"))
        logs = AuditLog.objects.filter(entity_type="leave.leaverequest", entity_id=str(r.pk))
        self.assertEqual(logs.count(), 1)
        self.assertEqual((logs[0].action, logs[0].actor), ("create", self.e))
        self.assertEqual(logs[0].details["working_days"], "6")

    def test_today_is_allowed(self):
        today = timezone.localdate()
        if today.weekday() >= 5 or (today + timedelta(days=0)).year != today.year:
            self.skipTest("today is a weekend")
        submit_request(self.e, self.annual, today, today)

    def test_using_exactly_the_whole_balance_is_allowed(self):
        LeaveAllowance.objects.create(user=self.e, leave_type=self.annual, year=self.mon.year, days=5)
        submit_request(self.e, self.annual, self.mon, self.fri)

    def test_unlimited_leave_type_skips_balance_check(self):
        end = add_working_days(self.mon, 39)  # 40 working days
        r = submit_request(self.e, self.o["unpaid"], self.mon, end)
        self.assertEqual(r.working_days, 40)

    def test_rejected_and_cancelled_requests_do_not_block_dates(self):
        make_request(self.e, self.annual, self.mon, self.fri, S.REJECTED)
        make_request(self.e, self.annual, self.mon, self.fri, S.CANCELLED)
        submit_request(self.e, self.annual, self.mon, self.fri)

    # -- rejections ---------------------------------------------------------------

    def test_end_before_start(self):
        self._snapshot()
        self.assertRejected("end_before_start", self.e, self.annual, self.fri, self.mon)

    def test_start_in_past(self):
        self._snapshot()
        yesterday = timezone.localdate() - timedelta(days=1)
        self.assertRejected("start_in_past", self.e, self.annual, yesterday, yesterday + timedelta(days=7))

    def test_spanning_two_calendar_years(self):
        self._snapshot()
        y = self.mon.year
        msg = self.assertRejected("spans_years", self.e, self.annual, date(y, 12, 28), date(y + 1, 1, 5))
        self.assertIn(f"31 Dec {y}", msg)

    def test_weekend_only_has_no_working_days(self):
        self._snapshot()
        sat = self.mon + timedelta(days=5)
        self.assertRejected("no_working_days", self.e, self.annual, sat, sat + timedelta(days=1))

    def test_more_days_than_remaining_balance(self):
        LeaveAllowance.objects.create(user=self.e, leave_type=self.annual, year=self.mon.year, days=8)
        make_request(self.e, self.annual, self.mon, self.fri, S.APPROVED)  # 5 used, 3 left
        self._snapshot()
        nxt = self.mon + timedelta(weeks=2)
        msg = self.assertRejected("insufficient_balance", self.e, self.annual, nxt, nxt + timedelta(days=3))
        self.assertIn("needs 4 working days", msg)
        self.assertIn("only have 3 working days", msg)

    def test_pending_requests_count_against_balance(self):
        LeaveAllowance.objects.create(user=self.e, leave_type=self.annual, year=self.mon.year, days=5)
        make_request(self.e, self.annual, self.mon, self.mon + timedelta(days=2), S.PENDING)  # 3
        self._snapshot()
        nxt = self.mon + timedelta(weeks=2)
        self.assertRejected("insufficient_balance", self.e, self.annual, nxt, nxt + timedelta(days=2))

    def test_balance_is_per_year_of_the_request(self):
        # Exhausting this year doesn't block next year.
        this_year = timezone.localdate().year
        LeaveAllowance.objects.create(user=self.e, leave_type=self.annual, year=this_year, days=0)
        submit_request(self.e, self.annual, self.mon, self.fri)

    def test_overlap_with_pending_request(self):
        make_request(self.e, self.annual, self.mon, self.fri, S.PENDING)
        self._snapshot()
        msg = self.assertRejected("overlap", self.e, self.o["unpaid"], self.fri, self.fri + timedelta(days=3))
        self.assertIn("pending annual leave request", msg)

    def test_overlap_with_approved_request(self):
        make_request(self.e, self.annual, self.mon, self.fri, S.APPROVED)
        self._snapshot()
        self.assertRejected("overlap", self.e, self.annual, self.mon - timedelta(days=3), self.mon)

    def test_other_peoples_leave_does_not_block(self):
        make_request(self.o["other"], self.annual, self.mon, self.fri, S.APPROVED)
        submit_request(self.e, self.annual, self.mon, self.fri)

    def test_inactive_leave_type(self):
        self.annual.is_active = False
        self.annual.save()
        self._snapshot()
        self.assertRejected("inactive_type", self.e, self.annual, self.mon, self.fri)

    def test_inactive_user_is_refused(self):
        gone = make_user("gone", manager=self.o["manager"], is_active=False)
        with self.assertRaises(PermissionDenied):
            submit_request(gone, self.annual, self.mon, self.fri)


class OverlapConstraintTests(TestCase):
    """The database blocks overlaps even if the service check is bypassed (e.g. a race)."""

    def setUp(self):
        self.o = make_org()
        self.mon = monday_next_year()

    def test_db_rejects_overlapping_active_requests(self):
        make_request(self.o["employee"], self.o["annual"], self.mon, self.mon + timedelta(days=4))
        with self.assertRaises(IntegrityError), transaction.atomic():
            make_request(self.o["employee"], self.o["annual"], self.mon + timedelta(days=4),
                         self.mon + timedelta(days=7), S.APPROVED)

    def test_db_allows_overlap_with_inactive_statuses_and_other_users(self):
        make_request(self.o["employee"], self.o["annual"], self.mon, self.mon, S.REJECTED)
        make_request(self.o["employee"], self.o["annual"], self.mon, self.mon, S.CANCELLED)
        make_request(self.o["other"], self.o["annual"], self.mon, self.mon, S.APPROVED)
        make_request(self.o["employee"], self.o["annual"], self.mon, self.mon, S.PENDING)

    def test_service_turns_constraint_violation_into_overlap_error(self):
        from unittest import mock

        make_request(self.o["employee"], self.o["annual"], self.mon, self.mon)
        # Simulate a race: the service-level check sees nothing, the database still refuses.
        with mock.patch("apps.leave.services.validate_request", return_value=Decimal(1)):
            with self.assertRaises(ValidationError) as ctx:
                submit_request(self.o["employee"], self.o["annual"], self.mon, self.mon)
        self.assertEqual(ctx.exception.code, "overlap")
        self.assertEqual(AuditLog.objects.count(), 0)
