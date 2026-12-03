from datetime import timedelta

from django.test import TestCase
from django.urls import reverse

from apps.audit.models import AuditLog
from apps.leave.models import LeaveAllowance, LeaveRequest

from .factories import make_org, make_request
from .test_submit_request import monday_next_year


class RequestLeaveViewTests(TestCase):
    def setUp(self):
        self.o = make_org()
        self.e = self.o["employee"]
        self.client.force_login(self.e)
        self.mon = monday_next_year()
        self.url = reverse("request_leave")

    def post(self, start, end, leave_type=None, **extra):
        return self.client.post(self.url, {
            "leave_type": (leave_type or self.o["annual"]).pk,
            "start_date": start.isoformat(), "end_date": end.isoformat(), **extra,
        }, follow=True)

    def test_login_required(self):
        self.client.logout()
        self.assertRedirects(self.client.get(self.url), f"{reverse('login')}?next={self.url}")

    def test_form_renders_with_active_types_only(self):
        self.o["unpaid"].is_active = False
        self.o["unpaid"].save()
        r = self.client.get(self.url)
        self.assertContains(r, "Annual leave")
        self.assertNotContains(r, "Unpaid leave")
        self.assertContains(r, 'hx-get="%s"' % reverse("request_preview"))

    def test_successful_submit_redirects_home_with_message(self):
        r = self.post(self.mon, self.mon + timedelta(days=4), reason="Trip")
        self.assertRedirects(r, reverse("home"))
        self.assertContains(r, "request for 5 working days has been sent to your manager")
        req = LeaveRequest.objects.get(user=self.e)
        self.assertEqual((req.status, req.reason), ("pending", "Trip"))
        self.assertEqual(AuditLog.objects.filter(action="create").count(), 1)

    def test_rule_error_is_shown_and_nothing_saved(self):
        make_request(self.e, self.o["annual"], self.mon, self.mon, "approved")
        r = self.post(self.mon, self.mon + timedelta(days=1))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "These dates overlap your approved annual leave request")
        self.assertEqual(LeaveRequest.objects.filter(user=self.e).count(), 1)

    def test_field_error_shown_next_to_field(self):
        r = self.post(self.mon + timedelta(days=2), self.mon)
        self.assertContains(r, "The end date can&#x27;t be before the start date.")

    def test_missing_fields(self):
        r = self.client.post(self.url, {})
        self.assertContains(r, "This field is required.", count=3)

    def test_cannot_submit_for_someone_else(self):
        # There is no user field: whatever is posted, the request belongs to the logged-in user.
        self.post(self.mon, self.mon, user=self.o["other"].pk)
        self.assertEqual(LeaveRequest.objects.get().user, self.e)


class RequestPreviewTests(TestCase):
    def setUp(self):
        self.o = make_org()
        self.e = self.o["employee"]
        self.client.force_login(self.e)
        self.mon = monday_next_year()
        LeaveAllowance.objects.create(user=self.e, leave_type=self.o["annual"], year=self.mon.year, days=10)
        self.url = reverse("request_preview")

    def get(self, **params):
        return self.client.get(self.url, params)

    def test_prompt_without_leave_type(self):
        self.assertContains(self.get(), "Choose a leave type and dates")

    def test_balance_and_days_after(self):
        r = self.get(leave_type=self.o["annual"].pk, start_date=self.mon.isoformat(),
                     end_date=(self.mon + timedelta(days=7)).isoformat())
        self.assertContains(r, "10 of 10 days left")
        self.assertContains(r, "6 working days")
        self.assertContains(r, "4 left afterwards")

    def test_shows_rule_warning_live(self):
        r = self.get(leave_type=self.o["annual"].pk, start_date=self.mon.isoformat(),
                     end_date=(self.mon + timedelta(weeks=3)).isoformat())
        self.assertContains(r, "only have 10 working days")

    def test_unlimited_type(self):
        r = self.get(leave_type=self.o["unpaid"].pk)
        self.assertContains(r, "No limit")
