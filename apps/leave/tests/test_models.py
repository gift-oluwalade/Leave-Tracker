from datetime import date
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.test import TestCase

from apps.leave.models import LeaveAllowance, LeaveRequest

from .factories import make_org, make_request


class LeaveRequestConstraintTests(TestCase):
    def setUp(self):
        self.o = make_org()

    def assertRejectedByDb(self, **fields):
        base = dict(user=self.o["employee"], leave_type=self.o["annual"], start_date=date(2027, 3, 1),
                    end_date=date(2027, 3, 2), working_days=Decimal(2))
        with self.assertRaises(IntegrityError), transaction.atomic():
            LeaveRequest.objects.create(**(base | fields))

    def test_end_before_start(self):
        self.assertRejectedByDb(end_date=date(2027, 2, 26))

    def test_zero_working_days(self):
        self.assertRejectedByDb(working_days=Decimal(0))

    def test_spanning_two_years(self):
        self.assertRejectedByDb(start_date=date(2026, 12, 30), end_date=date(2027, 1, 4))

    def test_cannot_be_decided_by_requester(self):
        self.assertRejectedByDb(decided_by=self.o["employee"])

    def test_valid_request_saves(self):
        r = make_request(self.o["employee"], self.o["annual"], date(2027, 3, 1), date(2027, 3, 5))
        self.assertEqual(r.working_days, 5)


class AllowanceConstraintTests(TestCase):
    def test_one_allowance_per_user_type_year(self):
        o = make_org()
        LeaveAllowance.objects.create(user=o["employee"], leave_type=o["annual"], year=2027, days=25)
        with self.assertRaises(IntegrityError), transaction.atomic():
            LeaveAllowance.objects.create(user=o["employee"], leave_type=o["annual"], year=2027, days=20)


class UserConstraintTests(TestCase):
    def test_user_cannot_manage_themselves(self):
        o = make_org()
        e = o["employee"]
        e.manager = e
        with self.assertRaises(IntegrityError), transaction.atomic():
            e.save()
