"""Section 7: permissions, audit completeness, query counts, security settings, login rate limit."""

import os
import subprocess
import sys
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.core.cache import cache
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.accounts.models import Team
from apps.audit.models import AuditLog
from apps.leave import services
from apps.leave.models import LeaveRequest

from .factories import make_org, make_request, make_user, monday_next_year


class AuditCompletenessTests(TestCase):
    """Every state-changing action writes exactly one audit row, and failed actions write none."""

    def setUp(self):
        self.o = make_org()
        self.mon = monday_next_year()

    def assertOneRow(self, action, fn):
        before = AuditLog.objects.count()
        result = fn()
        self.assertEqual(AuditLog.objects.count() - before, 1, action)
        self.assertEqual(AuditLog.objects.latest("id").action, action)
        return result

    def test_each_action_writes_exactly_one_row(self):
        e, m, a = self.o["employee"], self.o["manager"], self.o["admin"]
        req = self.assertOneRow("create", lambda: services.submit_request(e, self.o["annual"], self.mon, self.mon))
        self.assertOneRow("update", lambda: services.update_request(e, req, self.o["annual"], self.mon,
                                                                     self.mon + timedelta(days=1)))
        self.assertOneRow("approve", lambda: services.approve_request(m, req))
        self.assertOneRow("cancel", lambda: services.cancel_request(e, req))
        req2 = services.submit_request(e, self.o["annual"], self.mon + timedelta(weeks=1), self.mon + timedelta(weeks=1))
        self.assertOneRow("reject", lambda: services.reject_request(m, req2, "No"))
        self.assertOneRow("set_allowance", lambda: services.set_allowance(a, e, self.o["annual"], 2030, Decimal(20)))
        self.assertOneRow("start_year", lambda: services.start_new_year(a, 2030))

    def test_failed_actions_write_nothing(self):
        e = self.o["employee"]
        before = AuditLog.objects.count()
        for fn in (
            lambda: services.submit_request(e, self.o["annual"], self.mon, self.mon - timedelta(days=3)),
            lambda: services.submit_request(self.o["other"], self.o["annual"], self.mon, self.mon + timedelta(weeks=8)),
        ):
            with self.assertRaises(Exception):
                fn()
        self.assertEqual(AuditLog.objects.count(), before)


class PermissionMatrixTests(TestCase):
    """Who can reach which page. 403 = known page, not for you; 404 = someone else's record."""

    def setUp(self):
        self.o = make_org()
        self.req = make_request(self.o["other"], self.o["annual"], monday_next_year(), monday_next_year())

    def status(self, user, url, method="get"):
        self.client.force_login(user)
        return getattr(self.client, method)(url).status_code

    def test_matrix(self):
        detail = reverse("request_detail", args=[self.req.pk])
        cases = [
            ("employee", detail, 404), ("manager", detail, 200), ("admin", detail, 200), ("other", detail, 200),
            ("employee", reverse("approvals"), 403), ("manager", reverse("approvals"), 200),
            ("employee", reverse("reports"), 403), ("manager", reverse("reports"), 403), ("admin", reverse("reports"), 200),
            ("manager", reverse("manage"), 403), ("admin", reverse("manage"), 200),
            ("employee", "/admin/", 302), ("manager", "/admin/", 302),
        ]
        for who, url, expected in cases:
            self.assertEqual(self.status(self.o[who], url), expected, (who, url))

    def test_anonymous_redirected_to_login(self):
        for name in ("home", "my_requests", "approvals", "calendar", "reports", "manage", "audit_log"):
            r = self.client.get(reverse(name))
            self.assertEqual(r.status_code, 302, name)
            self.assertTrue(r["Location"].startswith(reverse("login")), name)


class QueryCountTests(TestCase):
    """Page query counts must not grow with the amount of data (no N+1)."""

    def setUp(self):
        self.o = make_org()
        self.team2 = Team.objects.create(name="Sales")
        self.mon = monday_next_year()
        self._add_data(0)

    def _add_data(self, batch):
        for i in range(3):
            u = make_user(f"u{batch}_{i}", manager=self.o["manager"], team=self.o["team"] if i % 2 else self.team2)
            for w in range(3):
                start = self.mon + timedelta(weeks=w + batch * 4)
                make_request(u, self.o["annual"], start, start + timedelta(days=1),
                             "approved" if w % 2 else "pending")
            make_request(self.o["employee"], self.o["unpaid"], self.mon + timedelta(weeks=20 + batch * 3 + i),
                         self.mon + timedelta(weeks=20 + batch * 3 + i), ["approved", "rejected", "cancelled"][i])

    def count(self, user, url):
        self.client.force_login(user)
        with CaptureQueriesContext(connection) as ctx:
            self.assertEqual(self.client.get(url).status_code, 200, url)
        return len(ctx)

    def test_query_counts_stay_flat(self):
        month = f"{self.mon:%Y-%m}"
        pages = [
            (self.o["employee"], reverse("home")),
            (self.o["employee"], reverse("my_requests")),
            (self.o["manager"], reverse("approvals")),
            (self.o["manager"], reverse("calendar") + f"?month={month}"),
            (self.o["admin"], reverse("calendar") + f"?month={month}&team={self.team2.pk}"),
            (self.o["admin"], reverse("reports") + f"?year={self.mon.year}"),
            (self.o["admin"], reverse("reports_requests_csv") + f"?start={self.mon.year}-01-01&end={self.mon.year}-12-31"),
            (self.o["admin"], reverse("audit_log")),
        ]
        before = [self.count(u, url) for u, url in pages]
        self._add_data(1)
        self._add_data(2)
        after = [self.count(u, url) for u, url in pages]
        self.assertEqual(before, after, list(zip([p[1] for p in pages], before, after)))
        self.assertLessEqual(max(after), 12)


class LoginRateLimitTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = make_user("ann")
        self.user.set_password("right-password")
        self.user.save()
        self.url = reverse("login")

    def attempt(self, password, username="ann"):
        return self.client.post(self.url, {"username": username, "password": password})

    def test_locks_after_max_failures_even_with_right_password(self):
        for _ in range(settings.LOGIN_MAX_ATTEMPTS):
            self.assertEqual(self.attempt("wrong").status_code, 200)
        r = self.attempt("right-password")
        self.assertEqual(r.status_code, 429)
        self.assertContains(r, "Too many failed attempts", status_code=429)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_success_resets_counter(self):
        for _ in range(settings.LOGIN_MAX_ATTEMPTS - 1):
            self.attempt("wrong")
        self.assertEqual(self.attempt("right-password").status_code, 302)
        self.client.logout()
        for _ in range(settings.LOGIN_MAX_ATTEMPTS - 1):
            self.assertEqual(self.attempt("wrong").status_code, 200)
        self.assertEqual(self.attempt("right-password").status_code, 302)

    def test_spraying_many_usernames_from_one_ip_is_limited(self):
        for i in range(settings.LOGIN_MAX_ATTEMPTS * 4):
            self.attempt("wrong", username=f"nobody{i}")
        self.assertEqual(self.attempt("right-password").status_code, 429)


class SecuritySettingsTests(TestCase):
    def test_response_headers(self):
        r = self.client.get(reverse("login"))
        self.assertEqual(r["X-Frame-Options"], "DENY")
        self.assertEqual(r["X-Content-Type-Options"], "nosniff")
        self.assertEqual(r["Referrer-Policy"], "same-origin")

    def test_deploy_check_passes_with_production_settings(self):
        env = {**os.environ, "DJANGO_DEBUG": "false", "DJANGO_SECRET_KEY": "x" * 60 + "prod-like-secret-key-0123456789",
               "DJANGO_ALLOWED_HOSTS": "leave.example.com", "DJANGO_HSTS_PRELOAD": "true"}
        result = subprocess.run(
            [sys.executable, "manage.py", "check", "--deploy", "--fail-level", "WARNING"],
            cwd=settings.BASE_DIR, env=env, capture_output=True, text=True,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_refuses_to_start_with_placeholder_or_weak_secret_in_production(self):
        example_key = next(line.split("=", 1)[1] for line in (settings.BASE_DIR / ".env.example").read_text().splitlines()
                           if line.startswith("DJANGO_SECRET_KEY="))
        for key in ("dev-insecure-change-me", example_key, "", "short-but-random-Q7x"):
            with self.subTest(key=key):
                env = {**os.environ, "DJANGO_DEBUG": "false", "DJANGO_SECRET_KEY": key}
                result = subprocess.run([sys.executable, "manage.py", "check"], cwd=settings.BASE_DIR, env=env,
                                        capture_output=True, text=True)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("DJANGO_SECRET_KEY", result.stderr)

    def test_generated_secret_key_is_accepted(self):
        from django.core.management.utils import get_random_secret_key

        from config.settings import weak_secret_key
        self.assertFalse(weak_secret_key(get_random_secret_key()))
