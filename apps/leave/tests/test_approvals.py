"""Section 3: manager approvals."""

from datetime import timedelta

from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.audit.models import AuditLog
from apps.leave.models import LeaveAllowance, LeaveRequest
from apps.leave.services import approve_request, reject_request

from .factories import make_org, make_request, make_user, monday_next_year

S = LeaveRequest.Status


class DecideServiceTests(TestCase):
    def setUp(self):
        self.o = make_org()
        self.e, self.m = self.o["employee"], self.o["manager"]
        self.mon = monday_next_year()
        self.req = make_request(self.e, self.o["annual"], self.mon, self.mon + timedelta(days=4))

    def test_approve_sets_decision_and_logs_once(self):
        approve_request(self.m, self.req, "  Enjoy  ")
        self.req.refresh_from_db()
        self.assertEqual((self.req.status, self.req.decided_by, self.req.decision_comment), (S.APPROVED, self.m, "Enjoy"))
        self.assertIsNotNone(self.req.decided_at)
        self.assertEqual(AuditLog.objects.filter(action="approve", actor=self.m).count(), 1)

    def test_reject_requires_comment(self):
        with self.assertRaises(ValidationError) as ctx:
            reject_request(self.m, self.req, "   ")
        self.assertEqual(ctx.exception.code, "comment_required")
        self.req.refresh_from_db()
        self.assertEqual(self.req.status, S.PENDING)
        self.assertFalse(AuditLog.objects.exists())

    def test_reject_with_comment_logs_once(self):
        reject_request(self.m, self.req, "Busy week")
        self.req.refresh_from_db()
        self.assertEqual((self.req.status, self.req.decision_comment), (S.REJECTED, "Busy week"))
        self.assertEqual(AuditLog.objects.filter(action="reject").count(), 1)

    def test_approval_rechecks_balance(self):
        LeaveAllowance.objects.create(user=self.e, leave_type=self.o["annual"], year=self.mon.year, days=3)
        with self.assertRaises(ValidationError) as ctx:
            approve_request(self.m, self.req)
        self.assertEqual(ctx.exception.code, "insufficient_balance")
        self.assertIn("employee only has 3 working days", ctx.exception.message)

    def test_approval_allowed_after_start_date_passed(self):
        today = timezone.localdate()
        start = today - timedelta(days=(today.weekday() + 7))  # last week's Monday
        if start.year != today.year:
            self.skipTest("too close to New Year")
        late = make_request(self.e, self.o["annual"], start, start)
        approve_request(self.m, late)

    def test_nobody_approves_their_own_request_admins_included(self):
        own = make_request(self.o["admin"], self.o["annual"], self.mon + timedelta(weeks=2), self.mon + timedelta(weeks=2))
        with self.assertRaises(PermissionDenied):
            approve_request(self.o["admin"], own)

    def test_manager_cannot_decide_outside_their_reports(self):
        outsider = make_user("mgr2", role="manager")
        with self.assertRaises(PermissionDenied):
            approve_request(outsider, self.req)
        with self.assertRaises(PermissionDenied):
            reject_request(outsider, self.req, "no")

    def test_admin_can_decide_anyones(self):
        approve_request(self.o["admin"], self.req)

    def test_cannot_decide_twice(self):
        approve_request(self.m, self.req)
        with self.assertRaises(PermissionDenied):
            reject_request(self.m, self.req, "changed my mind")


class ApprovalViewTests(TestCase):
    def setUp(self):
        self.o = make_org()
        self.e, self.m = self.o["employee"], self.o["manager"]
        self.mon = monday_next_year()
        self.req = make_request(self.e, self.o["annual"], self.mon, self.mon + timedelta(days=4), reason="Trip")
        self.clash = make_request(self.o["other"], self.o["annual"], self.mon + timedelta(days=2),
                                  self.mon + timedelta(days=2), S.APPROVED)
        self.client.force_login(self.m)

    def test_employee_cannot_open_approvals(self):
        self.client.force_login(self.e)
        self.assertEqual(self.client.get(reverse("approvals")).status_code, 403)

    def test_lists_reports_with_balance_and_clashes(self):
        r = self.client.get(reverse("approvals"))
        self.assertEqual([c["leave"].pk for c in r.context["cards"]], [self.req.pk])
        self.assertContains(r, "20</strong> of 25 days left")
        self.assertEqual([lr.pk for lr in r.context["cards"][0]["clashes"]], [self.clash.pk])  # teammate off on the same dates
        self.assertContains(r, str(self.o["other"]))
        self.assertContains(r, 'id="approvals-badge"')

    def test_other_managers_requests_not_listed(self):
        self.client.force_login(make_user("mgr2", role="manager"))
        self.assertEqual(self.client.get(reverse("approvals")).context["cards"], [])

    def test_admin_everyone_scope_excludes_own(self):
        own = make_request(self.o["admin"], self.o["annual"], self.mon + timedelta(weeks=3), self.mon + timedelta(weeks=3))
        self.client.force_login(self.o["admin"])
        pks = [c["leave"].pk for c in self.client.get(reverse("approvals") + "?scope=all").context["cards"]]
        self.assertIn(self.req.pk, pks)
        self.assertNotIn(own.pk, pks)

    def test_htmx_approve_returns_decided_card_and_badge_update(self):
        r = self.client.post(reverse("approve", args=[self.req.pk]), {"comment": "Fine"}, HTTP_HX_REQUEST="true")
        self.assertContains(r, f'id="req-{self.req.pk}"')
        self.assertContains(r, "Approved")
        self.assertContains(r, 'hx-swap-oob="true"')
        self.assertNotContains(r, "<html")

    def test_htmx_reject_without_comment_shows_error_in_card(self):
        r = self.client.post(reverse("reject", args=[self.req.pk]), {"comment": ""}, HTTP_HX_REQUEST="true")
        self.assertContains(r, "Add a comment explaining why")
        self.assertContains(r, "Approve")  # the form is still there

    def test_plain_post_redirects_with_message(self):
        r = self.client.post(reverse("reject", args=[self.req.pk]), {"comment": "Busy"}, follow=True)
        self.assertRedirects(r, reverse("approvals"))
        self.assertContains(r, "Rejected")

    def test_employee_sees_full_rejection_comment(self):
        comment = "Two people are already off that week, and the release is on the Wednesday. Could you move it a week later?"
        self.client.post(reverse("reject", args=[self.req.pk]), {"comment": comment})
        self.client.force_login(self.e)
        for url in (reverse("my_requests"), reverse("my_requests") + "?status=rejected",
                    reverse("request_detail", args=[self.req.pk])):
            with self.subTest(url=url):
                r = self.client.get(url)
                self.assertContains(r, comment)
                self.assertContains(r, str(self.m))  # who rejected it

    def test_outside_manager_gets_404_and_nothing_changes(self):
        self.client.force_login(make_user("mgr2", role="manager"))
        self.assertEqual(self.client.post(reverse("approve", args=[self.req.pk])).status_code, 404)
        self.req.refresh_from_db()
        self.assertEqual(self.req.status, S.PENDING)

    def test_already_decided_shows_outcome(self):
        approve_request(self.o["admin"], self.req)
        r = self.client.post(reverse("approve", args=[self.req.pk]), HTTP_HX_REQUEST="true")
        self.assertContains(r, "Already approved")

    def test_get_not_allowed(self):
        self.assertEqual(self.client.get(reverse("approve", args=[self.req.pk])).status_code, 405)

    def test_nav_badge_counts_pending_reports(self):
        r = self.client.get(reverse("home"))
        self.assertEqual(r.context["pending_approvals"], 1)
        self.client.force_login(self.e)
        self.assertNotIn("pending_approvals", self.client.get(reverse("home")).context)
