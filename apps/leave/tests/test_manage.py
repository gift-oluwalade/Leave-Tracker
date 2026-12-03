"""Section 6: admin management."""

from decimal import Decimal

from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Team, User
from apps.accounts.services import HR_GROUP
from apps.audit.models import AuditLog
from apps.leave.models import LeaveAllowance, LeaveType
from apps.leave.services import plan_new_year, set_allowance, start_new_year

from .factories import make_org, make_user


class AllowanceServiceTests(TestCase):
    def setUp(self):
        self.o = make_org()

    def test_set_then_override_logs_each_change(self):
        set_allowance(self.o["admin"], self.o["employee"], self.o["annual"], 2027, Decimal(28))
        set_allowance(self.o["admin"], self.o["employee"], self.o["annual"], 2027, Decimal(30))
        set_allowance(self.o["admin"], self.o["employee"], self.o["annual"], 2027, Decimal(30))  # no-op
        self.assertEqual(LeaveAllowance.objects.get().days, 30)
        rows = AuditLog.objects.filter(action="set_allowance").order_by("id")
        self.assertEqual([r.details["previous"] for r in rows], [None, "28.0"])

    def test_admin_only_and_not_negative(self):
        with self.assertRaises(PermissionDenied):
            set_allowance(self.o["manager"], self.o["employee"], self.o["annual"], 2027, Decimal(1))
        with self.assertRaises(ValidationError):
            set_allowance(self.o["admin"], self.o["employee"], self.o["annual"], 2027, Decimal(-1))


class StartNewYearTests(TestCase):
    def setUp(self):
        self.o = make_org()
        self.gone = make_user("gone", is_active=False)
        LeaveAllowance.objects.create(user=self.o["employee"], leave_type=self.o["annual"], year=2027, days=15)

    def test_creates_rows_copying_last_year_and_logs_once(self):
        self.assertEqual(plan_new_year(2028).to_create, 4)  # 4 active users x 1 limited type
        created = start_new_year(self.o["admin"], 2028)
        self.assertEqual(created, 4)
        days = dict(LeaveAllowance.objects.filter(year=2028).values_list("user__username", "days"))
        self.assertEqual(days["employee"], Decimal(15))  # carried from 2027
        self.assertEqual(days["other"], Decimal(25))     # default
        self.assertNotIn("gone", days)
        self.assertEqual(AuditLog.objects.filter(action="start_year").count(), 1)

    def test_running_twice_is_safe(self):
        start_new_year(self.o["admin"], 2028)
        self.assertEqual(start_new_year(self.o["admin"], 2028), 0)
        self.assertEqual(LeaveAllowance.objects.filter(year=2028).count(), 4)

    def test_admin_only(self):
        with self.assertRaises(PermissionDenied):
            start_new_year(self.o["manager"], 2028)


class ManageViewTests(TestCase):
    def setUp(self):
        self.o = make_org()
        self.client.force_login(self.o["admin"])

    def test_manage_pages_are_admin_only(self):
        self.client.force_login(self.o["manager"])
        for name in ("manage", "manage_new_year", "audit_log"):
            self.assertEqual(self.client.get(reverse(name)).status_code, 403, name)

    def test_new_year_preview_and_run(self):
        year = timezone.localdate().year + 1
        r = self.client.get(reverse("manage_new_year"))
        self.assertEqual(r.context["plan"].year, year)
        r = self.client.post(reverse("manage_new_year"), {"year": year}, follow=True)
        self.assertContains(r, f"Created 4 allowance rows for {year}")

    def test_new_year_rejects_far_years(self):
        r = self.client.post(reverse("manage_new_year"), {"year": 1990})
        self.assertEqual(r.status_code, 200)
        self.assertFalse(LeaveAllowance.objects.exists())

    def test_audit_log_filters(self):
        set_allowance(self.o["admin"], self.o["employee"], self.o["annual"], 2027, Decimal(20))
        start_new_year(self.o["admin"], 2027)
        r = self.client.get(reverse("audit_log"), {"action": "start_year"})
        self.assertEqual([e.action for e in r.context["page"].object_list], ["start_year"])
        r = self.client.get(reverse("audit_log"), {"actor": self.o["employee"].pk})
        self.assertEqual(r.context["page"].paginator.count, 0)
        r = self.client.get(reverse("audit_log"), {"action": "set_allowance"}, HTTP_HX_REQUEST="true")
        self.assertNotContains(r, "<html")


class DjangoAdminAuditTests(TestCase):
    def setUp(self):
        self.o = make_org()
        self.root = User.objects.create_superuser("root", "root@example.com", "x")
        self.client.force_login(self.root)

    def test_user_change_logs_once_and_syncs_admin_access(self):
        e = self.o["employee"]
        url = reverse("admin:accounts_user_change", args=[e.pk])
        data = {"username": e.username, "first_name": "Em", "last_name": "", "email": e.email,
                "role": "admin", "team": self.o["team"].pk, "manager": self.o["manager"].pk,
                "is_active": "on", "date_joined_0": "2025-01-01", "date_joined_1": "09:00:00"}
        r = self.client.post(url, data)
        self.assertEqual(r.status_code, 302, getattr(r, "context", None) and r.context["adminform"].form.errors)
        e.refresh_from_db()
        self.assertTrue(e.is_staff)
        self.assertTrue(e.groups.filter(name=HR_GROUP).exists())
        rows = AuditLog.objects.filter(action="user_change", entity_id=str(e.pk))
        self.assertEqual(rows.count(), 1)
        self.assertIn("role", rows[0].details["fields"])

    def test_users_cannot_be_deleted_but_can_be_deactivated(self):
        e = self.o["employee"]
        self.assertEqual(self.client.get(reverse("admin:accounts_user_delete", args=[e.pk])).status_code, 403)
        self.client.post(reverse("admin:accounts_user_changelist"),
                         {"action": "deactivate_users", "_selected_action": [e.pk]})
        e.refresh_from_db()
        self.assertFalse(e.is_active)
        self.assertEqual(AuditLog.objects.filter(action="user_change", details__change="deactivated").count(), 1)

    def test_team_and_leave_type_changes_logged(self):
        self.client.post(reverse("admin:accounts_team_add"), {"name": "Legal"})
        self.assertTrue(Team.objects.filter(name="Legal").exists())
        lt = self.o["annual"]
        self.client.post(reverse("admin:leave_leavetype_change", args=[lt.pk]), {
            "name": lt.name, "code": lt.code, "default_allowance": "27", "color": lt.color, "is_active": "on"})
        self.assertEqual(LeaveType.objects.get(pk=lt.pk).default_allowance, 27)
        self.assertEqual(AuditLog.objects.filter(action="team_change").count(), 1)
        self.assertEqual(AuditLog.objects.filter(action="leave_type_change").count(), 1)

    def test_allowance_saved_in_admin_goes_through_service(self):
        self.client.post(reverse("admin:leave_leaveallowance_add"), {
            "user": self.o["employee"].pk, "leave_type": self.o["annual"].pk, "year": 2027, "days": "22"})
        self.assertEqual(LeaveAllowance.objects.get().days, 22)
        self.assertEqual(AuditLog.objects.filter(action="set_allowance").count(), 1)

    def test_leave_requests_read_only_in_admin(self):
        self.assertEqual(self.client.get(reverse("admin:leave_leaverequest_add")).status_code, 403)
