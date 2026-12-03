"""Section 2: dashboard, my requests, edit and cancel."""

from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.audit.models import AuditLog
from apps.leave.models import LeaveAllowance, LeaveRequest
from apps.leave.services import cancel_request, get_balance, update_request

from .factories import make_org, make_request, monday_next_year

S = LeaveRequest.Status


def audit_rows(req, action=None):
    qs = AuditLog.objects.filter(entity_type="leave.leaverequest", entity_id=str(req.pk))
    return qs.filter(action=action) if action else qs


class UpdateRequestTests(TestCase):
    def setUp(self):
        self.o = make_org()
        self.e = self.o["employee"]
        self.mon = monday_next_year()
        self.req = make_request(self.e, self.o["annual"], self.mon, self.mon + timedelta(days=1))

    def test_updates_dates_and_logs_one_update_with_changes(self):
        update_request(self.e, self.req, self.o["annual"], self.mon, self.mon + timedelta(days=4), "Longer trip")
        self.req.refresh_from_db()
        self.assertEqual((self.req.working_days, self.req.reason, self.req.status), (Decimal(5), "Longer trip", S.PENDING))
        rows = audit_rows(self.req, "update")
        self.assertEqual(rows.count(), 1)
        self.assertEqual(set(rows[0].details["changes"]), {"end_date", "working_days", "reason"})

    def test_no_change_writes_nothing(self):
        update_request(self.e, self.req, self.o["annual"], self.req.start_date, self.req.end_date, "")
        self.assertFalse(audit_rows(self.req).exists())

    def test_reruns_validation_excluding_itself(self):
        # Moving within its own dates is not an overlap with itself...
        update_request(self.e, self.req, self.o["annual"], self.mon + timedelta(days=1), self.mon + timedelta(days=1))
        # ...but the balance rule still applies.
        LeaveAllowance.objects.create(user=self.e, leave_type=self.o["annual"], year=self.mon.year, days=3)
        with self.assertRaises(ValidationError) as ctx:
            update_request(self.e, self.req, self.o["annual"], self.mon, self.mon + timedelta(days=4))
        self.assertEqual(ctx.exception.code, "insufficient_balance")

    def test_overlap_with_another_request_is_rejected(self):
        make_request(self.e, self.o["annual"], self.mon + timedelta(weeks=1), self.mon + timedelta(weeks=1), S.APPROVED)
        with self.assertRaises(ValidationError) as ctx:
            update_request(self.e, self.req, self.o["annual"], self.mon, self.mon + timedelta(weeks=1))
        self.assertEqual(ctx.exception.code, "overlap")

    def test_only_owner_and_only_pending(self):
        with self.assertRaises(PermissionDenied):
            update_request(self.o["manager"], self.req, self.o["annual"], self.mon, self.mon)
        self.req.status = S.APPROVED
        self.req.save()
        with self.assertRaises(PermissionDenied):
            update_request(self.e, self.req, self.o["annual"], self.mon, self.mon)


class CancelRequestTests(TestCase):
    def setUp(self):
        self.o = make_org()
        self.e = self.o["employee"]
        self.mon = monday_next_year()

    def test_cancel_pending_restores_balance_and_logs_once(self):
        req = make_request(self.e, self.o["annual"], self.mon, self.mon + timedelta(days=4))
        self.assertEqual(get_balance(self.e, self.o["annual"], self.mon.year).remaining, Decimal(20))
        cancel_request(self.e, req)
        req.refresh_from_db()
        self.assertEqual(req.status, S.CANCELLED)
        self.assertEqual(get_balance(self.e, self.o["annual"], self.mon.year).remaining, Decimal(25))
        rows = audit_rows(req, "cancel")
        self.assertEqual(rows.count(), 1)
        self.assertEqual(rows[0].details["previous_status"], "pending")

    def test_cancel_approved_future_leave(self):
        req = make_request(self.e, self.o["annual"], self.mon, self.mon, S.APPROVED, decided_by=self.o["manager"])
        cancel_request(self.e, req)
        req.refresh_from_db()
        self.assertEqual(req.status, S.CANCELLED)

    def test_cannot_cancel_approved_leave_that_started(self):
        today = timezone.localdate()
        start = today - timedelta(days=today.weekday())  # this week's Monday (today or earlier)
        req = make_request(self.e, self.o["annual"], start, start + timedelta(days=4), S.APPROVED)
        with self.assertRaises(PermissionDenied):
            cancel_request(self.e, req)

    def test_cannot_cancel_someone_elses_or_rejected(self):
        req = make_request(self.e, self.o["annual"], self.mon, self.mon)
        with self.assertRaises(PermissionDenied):
            cancel_request(self.o["manager"], req)
        rejected = make_request(self.e, self.o["annual"], self.mon + timedelta(days=7), self.mon + timedelta(days=7), S.REJECTED)
        with self.assertRaises(PermissionDenied):
            cancel_request(self.e, rejected)


class MyLeaveViewTests(TestCase):
    def setUp(self):
        self.o = make_org()
        self.e = self.o["employee"]
        self.client.force_login(self.e)
        self.mon = monday_next_year()
        self.pending = make_request(self.e, self.o["annual"], self.mon, self.mon + timedelta(days=1), reason="Trip")
        self.rejected = make_request(self.e, self.o["annual"], self.mon + timedelta(weeks=2),
                                     self.mon + timedelta(weeks=2), S.REJECTED)
        self.theirs = make_request(self.o["other"], self.o["annual"], self.mon, self.mon, reason="Private")

    def test_dashboard_shows_balances_upcoming_and_counts(self):
        r = self.client.get(reverse("home") + f"?year={self.mon.year}")
        self.assertEqual(r.context["hero"].remaining, 23)  # 25 - 2 pending
        self.assertContains(r, "Annual leave left in")
        self.assertContains(r, "Coming up")
        self.assertContains(r, reverse("request_detail", args=[self.pending.pk]))

    def test_dashboard_ignores_odd_year(self):
        self.assertEqual(self.client.get(reverse("home") + "?year=1999").context["year"], timezone.localdate().year)

    def test_my_requests_lists_only_mine_and_filters(self):
        r = self.client.get(reverse("my_requests"))
        self.assertEqual({x.pk for x in r.context["page"].object_list}, {self.pending.pk, self.rejected.pk})
        r = self.client.get(reverse("my_requests") + "?status=rejected")
        self.assertEqual([x.pk for x in r.context["page"].object_list], [self.rejected.pk])
        self.assertEqual(r.context["counts"]["all"], 2)

    def test_htmx_filter_returns_partial(self):
        r = self.client.get(reverse("my_requests") + "?status=pending", HTTP_HX_REQUEST="true")
        self.assertNotContains(r, "<html")
        self.assertContains(r, "Filter by status")

    def test_cannot_see_someone_elses_request(self):
        for name in ("request_detail", "edit_request"):
            self.assertEqual(self.client.get(reverse(name, args=[self.theirs.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse("cancel_request", args=[self.theirs.pk])).status_code, 404)
        self.theirs.refresh_from_db()
        self.assertEqual(self.theirs.status, S.PENDING)

    def test_manager_and_admin_can_view_report_request(self):
        for who in ("manager", "admin"):
            self.client.force_login(self.o[who])
            self.assertContains(self.client.get(reverse("request_detail", args=[self.pending.pk])), "Trip")

    def test_detail_shows_history(self):
        cancel_request(self.e, self.pending)
        r = self.client.get(reverse("request_detail", args=[self.pending.pk]))
        self.assertContains(r, "Cancel</span> by")

    def test_edit_view_prefills_and_saves(self):
        url = reverse("edit_request", args=[self.pending.pk])
        r = self.client.get(url)
        self.assertContains(r, f'value="{self.mon.isoformat()}"')
        self.assertContains(r, 'name="editing"')
        r = self.client.post(url, {"leave_type": self.o["annual"].pk, "start_date": self.mon.isoformat(),
                                   "end_date": (self.mon + timedelta(days=2)).isoformat(), "reason": "Trip"})
        self.assertRedirects(r, reverse("request_detail", args=[self.pending.pk]))
        self.pending.refresh_from_db()
        self.assertEqual(self.pending.working_days, 3)

    def test_edit_preview_excludes_the_request_being_edited(self):
        r = self.client.get(reverse("request_preview"), {
            "leave_type": self.o["annual"].pk, "start_date": self.mon.isoformat(),
            "end_date": self.mon.isoformat(), "editing": self.pending.pk})
        self.assertContains(r, "25 of 25 days left")
        self.assertNotContains(r, "overlap")

    def test_edit_non_pending_redirects_with_message(self):
        r = self.client.get(reverse("edit_request", args=[self.rejected.pk]), follow=True)
        self.assertContains(r, "Only pending requests can be edited.")

    def test_cancel_view(self):
        r = self.client.post(reverse("cancel_request", args=[self.pending.pk]), {"next": reverse("home")}, follow=True)
        self.assertRedirects(r, reverse("home"))
        self.assertContains(r, "has been cancelled")

    def test_cancel_view_ignores_offsite_next(self):
        r = self.client.post(reverse("cancel_request", args=[self.pending.pk]), {"next": "https://evil.example/"})
        self.assertRedirects(r, reverse("my_requests"))
