"""Section 5: admin dashboard and reports."""

import csv
import io
from datetime import date, datetime, time, timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Team
from apps.leave.models import LeaveRequest
from apps.leave.selectors import dashboard_cards, team_month_totals, third_working_day_back
from apps.leave.tests.factories import make_org, make_request, make_user
from apps.reports.csv import safe_cell


class ThirdWorkingDayBackTests(TestCase):
    def test_weekday(self):  # Thu 3 Dec -> Tue 1 Dec
        self.assertEqual(third_working_day_back(date(2026, 12, 3)), date(2026, 12, 1))

    def test_monday_skips_weekend(self):  # Mon 7 Dec -> Thu 3 Dec
        self.assertEqual(third_working_day_back(date(2026, 12, 7)), date(2026, 12, 3))

    def test_saturday(self):  # Sat 5 Dec -> Wed 2 Dec
        self.assertEqual(third_working_day_back(date(2026, 12, 5)), date(2026, 12, 2))


class DashboardCardTests(TestCase):
    def setUp(self):
        self.o = make_org()
        self.today = date(2026, 12, 3)  # Thursday

    def pending_created(self, user, created: date):
        r = make_request(user, self.o["annual"], date(2027, 3, 1), date(2027, 3, 1))
        LeaveRequest.objects.filter(pk=r.pk).update(
            created_at=timezone.make_aware(datetime.combine(created, time(12))))
        return r

    def test_cards(self):
        make_request(self.o["employee"], self.o["annual"], date(2026, 12, 1), date(2026, 12, 4), "approved")
        make_request(self.o["other"], self.o["annual"], date(2026, 12, 3), date(2026, 12, 3), "pending")  # not off: pending
        self.pending_created(self.o["manager"], date(2026, 11, 30))  # Mon: 3 working days -> stale
        self.pending_created(self.o["admin"], date(2026, 12, 1))     # Tue: 2 working days -> not stale
        cards = dashboard_cards(self.today)
        self.assertEqual([r.user.username for r in cards["off_today"]], ["employee"])
        self.assertEqual(cards["pending_total"], 3)
        self.assertEqual(cards["stale_total"], 1)


class TeamMonthTotalsTests(TestCase):
    def setUp(self):
        self.o = make_org()
        self.sales = Team.objects.create(name="Sales")
        self.seller = make_user("seller", team=self.sales)

    def test_splits_across_months_counts_weekdays_and_only_approved(self):
        # Fri 29 Jan - Tue 2 Feb 2027: 1 day in Jan, 2 in Feb.
        make_request(self.o["employee"], self.o["annual"], date(2027, 1, 29), date(2027, 2, 2), "approved")
        make_request(self.o["other"], self.o["annual"], date(2027, 1, 4), date(2027, 1, 8), "pending")
        make_request(self.seller, self.o["unpaid"], date(2027, 3, 1), date(2027, 3, 3), "approved")
        rows = {r["team"]: r for r in team_month_totals(2027)}
        self.assertEqual(rows["Engineering"]["months"][:3], [1, 2, 0])
        self.assertEqual(rows["Engineering"]["total"], 3)
        self.assertEqual(rows["Sales"]["months"][2], 3)
        only_annual = {r["team"]: r for r in team_month_totals(2027, self.o["annual"])}
        self.assertEqual(only_annual["Sales"]["total"], 0)

    def test_other_year_excluded_and_no_team_row(self):
        make_request(self.o["employee"], self.o["annual"], date(2026, 6, 1), date(2026, 6, 1), "approved")
        loner = make_user("loner")
        make_request(loner, self.o["annual"], date(2027, 6, 1), date(2027, 6, 1), "approved")
        rows = {r["team"]: r for r in team_month_totals(2027)}
        self.assertEqual(rows["Engineering"]["total"], 0)
        self.assertEqual(rows["No team"]["total"], 1)


class ReportViewTests(TestCase):
    def setUp(self):
        self.o = make_org()
        self.client.force_login(self.o["admin"])
        make_request(self.o["employee"], self.o["annual"], date(2027, 1, 4), date(2027, 1, 5), "approved",
                     decided_by=self.o["manager"], decided_at=timezone.now())
        self.o["employee"].first_name = "=HYPERLINK(\"http://evil\")"
        self.o["employee"].save()

    def test_reports_are_admin_only(self):
        for who in ("employee", "manager"):
            self.client.force_login(self.o[who])
            for name in ("reports", "reports_team_month_csv", "reports_requests_csv"):
                self.assertEqual(self.client.get(reverse(name)).status_code, 403, (who, name))

    def test_dashboard_renders_filters(self):
        r = self.client.get(reverse("reports"), {"year": 2027, "leave_type": self.o["annual"].pk})
        self.assertEqual(r.context["year"], 2027)
        self.assertEqual(r.context["grand_total"], 2)

    def test_team_month_csv(self):
        r = self.client.get(reverse("reports_team_month_csv"), {"year": 2027})
        self.assertEqual(r["Content-Type"], "text/csv; charset=utf-8")
        rows = list(csv.reader(io.StringIO(r.content.decode("utf-8-sig"))))
        self.assertEqual(rows[0][:3], ["Team", "Jan", "Feb"])
        self.assertEqual(rows[1][:2], ["Engineering", "2"])

    def test_approved_requests_csv_escapes_formulas(self):
        r = self.client.get(reverse("reports_requests_csv"), {"start": "2027-01-01", "end": "2027-01-31"})
        rows = list(csv.reader(io.StringIO(r.content.decode("utf-8-sig"))))
        self.assertEqual(len(rows), 2)
        self.assertTrue(rows[1][1].startswith("'="))
        self.assertEqual(rows[1][7], "2.0")

    def test_bad_range(self):
        r = self.client.get(reverse("reports_requests_csv"), {"start": "2027-02-01", "end": "2027-01-01"})
        self.assertEqual(r.status_code, 400)

    def test_safe_cell(self):
        self.assertEqual(safe_cell("-1+1"), "'-1+1")
        self.assertEqual(safe_cell("Ann"), "Ann")
        self.assertEqual(safe_cell(5), 5)
