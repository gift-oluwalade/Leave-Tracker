from datetime import timedelta

from django.contrib.auth.models import AnonymousUser
from django.test import TestCase
from django.utils import timezone

from apps.leave import permissions as P
from apps.leave.dates import add_working_days
from apps.leave.models import LeaveRequest

from .factories import make_org, make_request, make_user

S = LeaveRequest.Status


class CanTests(TestCase):
    def setUp(self):
        self.o = make_org()
        self.future = add_working_days(timezone.localdate() + timedelta(days=30), 0)
        self.req = make_request(self.o["employee"], self.o["annual"], self.future, self.future)

    def test_anonymous_and_inactive_users_can_do_nothing(self):
        self.assertFalse(P.can(AnonymousUser(), P.SUBMIT))
        inactive = make_user("gone", is_active=False)
        self.assertFalse(P.can(inactive, P.SUBMIT))

    def test_view(self):
        self.assertTrue(P.can(self.o["employee"], P.VIEW, self.req))
        self.assertTrue(P.can(self.o["manager"], P.VIEW, self.req))
        self.assertTrue(P.can(self.o["admin"], P.VIEW, self.req))
        self.assertFalse(P.can(self.o["other"], P.VIEW, self.req))

    def test_only_owner_edits_and_only_while_pending(self):
        self.assertTrue(P.can(self.o["employee"], P.EDIT, self.req))
        self.assertFalse(P.can(self.o["manager"], P.EDIT, self.req))
        self.req.status = S.APPROVED
        self.assertFalse(P.can(self.o["employee"], P.EDIT, self.req))

    def test_cancel_approved_only_before_it_starts(self):
        self.req.status = S.APPROVED
        self.assertTrue(P.can(self.o["employee"], P.CANCEL, self.req))
        today = timezone.localdate()
        self.req.start_date = today
        self.assertFalse(P.can(self.o["employee"], P.CANCEL, self.req))

    def test_manager_decides_for_direct_reports_only(self):
        self.assertTrue(P.can(self.o["manager"], P.DECIDE, self.req))
        outsider = make_user("outsider_mgr", role="manager")
        self.assertFalse(P.can(outsider, P.DECIDE, self.req))

    def test_nobody_decides_their_own_request_admins_included(self):
        admin_req = make_request(self.o["admin"], self.o["annual"], self.future, self.future)
        self.assertFalse(P.can(self.o["admin"], P.DECIDE, admin_req))
        self.assertTrue(P.can(self.o["admin"], P.DECIDE, self.req))

    def test_cannot_decide_non_pending(self):
        self.req.status = S.REJECTED
        self.assertFalse(P.can(self.o["manager"], P.DECIDE, self.req))

    def test_reports_and_management_are_admin_only(self):
        self.assertTrue(P.can(self.o["admin"], P.VIEW_REPORTS))
        self.assertFalse(P.can(self.o["manager"], P.MANAGE))
