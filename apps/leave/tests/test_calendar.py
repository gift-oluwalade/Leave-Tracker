"""Section 4: team calendar."""

from datetime import date, timedelta

from django.test import TestCase
from django.urls import reverse

from apps.accounts.models import Team
from apps.leave.models import LeaveType

from .factories import make_org, make_request, make_user, monday_next_year


class CalendarTests(TestCase):
    def setUp(self):
        self.o = make_org()
        self.sick = LeaveType.objects.create(name="Sick leave", code="sick", default_allowance=10, color="#dc2626")
        self.other_team = Team.objects.create(name="Sales")
        self.outsider = make_user("sales1", team=self.other_team)
        self.mon = monday_next_year()
        self.month = f"{self.mon:%Y-%m}"
        make_request(self.o["employee"], self.sick, self.mon, self.mon + timedelta(days=1), "approved")
        make_request(self.o["other"], self.o["annual"], self.mon, self.mon, "pending")
        make_request(self.outsider, self.o["annual"], self.mon, self.mon, "approved")

    def get(self, user, **params):
        self.client.force_login(user)
        return self.client.get(reverse("calendar"), {"month": self.month, **params})

    def test_employee_sees_own_team_without_leave_types(self):
        r = self.get(self.o["other"])
        self.assertEqual(r.context["cal"].team, self.o["team"])
        names = [row.member.username for row in r.context["cal"].rows]
        self.assertIn("employee", names)
        self.assertNotIn("sales1", names)
        self.assertNotContains(r, "Sick leave")  # colleagues only see "Away"
        self.assertContains(r, "Away (approved)")

    def test_employee_cannot_open_other_team(self):
        self.assertEqual(self.get(self.o["employee"], team=self.other_team.pk).status_code, 404)

    def test_manager_sees_leave_types_and_pending_faded(self):
        r = self.get(self.o["manager"])
        self.assertContains(r, "Sick leave (approved)")
        self.assertContains(r, "Annual leave (pending)")
        self.assertContains(r, "opacity-40")

    def test_admin_can_pick_any_team(self):
        r = self.get(self.o["admin"], team=self.other_team.pk)
        self.assertEqual([row.member.username for row in r.context["cal"].rows], ["sales1"])
        self.assertEqual(len(r.context["teams"]), 2)

    def test_grid_cells_and_mobile_list(self):
        cal = self.get(self.o["manager"]).context["cal"]
        row = next(r for r in cal.rows if r.member.username == "employee")
        booked = [d for d, cell in row.cells if cell]
        self.assertEqual(booked, [self.mon, self.mon + timedelta(days=1)])
        self.assertEqual(cal.by_day[0][0], self.mon)

    def test_month_navigation_and_bad_month(self):
        cal = self.get(self.o["manager"]).context["cal"]
        self.assertEqual(cal.next, (cal.first + timedelta(days=32)).replace(day=1))
        self.assertEqual(cal.prev, (cal.first - timedelta(days=1)).replace(day=1))
        r = self.get(self.o["manager"], month="garbage")
        self.assertEqual(r.status_code, 200)

    def test_december_rolls_into_january(self):
        r = self.get(self.o["manager"], month="2026-12")
        self.assertEqual(r.context["cal"].next, date(2027, 1, 1))

    def test_inactive_members_hidden(self):
        make_user("gone", team=self.o["team"], is_active=False)
        names = [row.member.username for row in self.get(self.o["manager"]).context["cal"].rows]
        self.assertNotIn("gone", names)
