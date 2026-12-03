from datetime import date
from decimal import Decimal

from django.test import TestCase

from apps.leave.models import LeaveAllowance, LeaveRequest
from apps.leave.services import get_allowance, get_balance

from .factories import make_org, make_request

S = LeaveRequest.Status


class BalanceTests(TestCase):
    def setUp(self):
        self.o = make_org()
        self.e = self.o["employee"]

    def test_default_allowance_when_no_override(self):
        self.assertEqual(get_allowance(self.e, self.o["annual"], 2027), Decimal(25))

    def test_override_wins(self):
        LeaveAllowance.objects.create(user=self.e, leave_type=self.o["annual"], year=2027, days=28)
        self.assertEqual(get_balance(self.e, self.o["annual"], 2027).allowance, Decimal(28))

    def test_pending_and_approved_count_rejected_and_cancelled_do_not(self):
        a = self.o["annual"]
        make_request(self.e, a, date(2027, 3, 1), date(2027, 3, 5), S.APPROVED)   # 5
        make_request(self.e, a, date(2027, 4, 5), date(2027, 4, 6), S.PENDING)    # 2
        make_request(self.e, a, date(2027, 5, 3), date(2027, 5, 7), S.REJECTED)
        make_request(self.e, a, date(2027, 6, 7), date(2027, 6, 7), S.CANCELLED)
        make_request(self.e, a, date(2026, 6, 1), date(2026, 6, 5), S.APPROVED)   # other year
        b = get_balance(self.e, a, 2027)
        self.assertEqual((b.approved, b.pending, b.remaining), (Decimal(5), Decimal(2), Decimal(18)))

    def test_unlimited_type_has_no_remaining(self):
        make_request(self.e, self.o["unpaid"], date(2027, 3, 1), date(2027, 3, 3), S.APPROVED)
        b = get_balance(self.e, self.o["unpaid"], 2027)
        self.assertIsNone(b.remaining)
        self.assertEqual(b.used, Decimal(3))
