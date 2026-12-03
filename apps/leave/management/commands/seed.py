"""
Seed realistic demo data: teams, people with a reporting line, leave types, allowances for this
year and next, leave requests in every status, and a matching audit trail.

    python manage.py seed            # refuses if demo users already exist
    python manage.py seed --reset    # wipes leave data and non-superuser users first

Dates are generated relative to today, so the data stays realistic whenever you run it.
"""

import random
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from django.contrib.auth.hashers import make_password
from django.contrib.auth.models import Group
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import Team, User
from apps.accounts.services import HR_GROUP, hr_group
from apps.audit.models import AuditLog
from apps.leave.dates import add_working_days, count_working_days
from apps.leave.models import LeaveAllowance, LeaveRequest, LeaveType

DEMO_PASSWORD = "leave-demo-2026"
EMAIL_DOMAIN = "example.com"

LEAVE_TYPES = [
    # name, code, default allowance (None = no limit), colour
    ("Annual leave", "annual", Decimal(25), "#257de0"),
    ("Sick leave", "sick", Decimal(10), "#f47230"),
    ("Compassionate leave", "compassionate", Decimal(5), "#00b894"),
    ("Unpaid leave", "unpaid", None, "#f2a600"),
]

# Team -> (manager, [employees]). Names are fictional.
ORG = {
    "Engineering": (
        "Tunde Bakare",
        ["Amara Nwosu", "Liam O'Connor", "Priya Raman", "Kwame Asante", "Sofia Marquez",
         "Chen Wei", "Hannah Becker"],
    ),
    "Sales": (
        "Rachel Adeyemi",
        ["Marcus Johnson", "Fatima Bello", "Oliver Smith", "Zainab Yusuf", "Lucas Moreau"],
    ),
    "Customer Support": (
        "Emeka Obi",
        ["Aisha Lawal", "James Carter", "Mei Tanaka", "Ifeoma Eze", "Daniel Kim", "Chloe Martin"],
    ),
    "Operations": (
        "Sarah Thompson",
        ["Bola Akinola", "Ethan Wright", "Nia Mensah", "Tomás Silva", "Grace Okoro"],
    ),
    "Finance": (
        "Michael Chukwu",
        ["Leah Goldberg", "Samuel Ojo", "Ana Petrova", "Kemi Adebayo"],
    ),
}
DIRECTOR = ("Folake Adewale", "Leadership")  # top of the tree: no manager (open decision)
HR_ADMINS = [("Grace Hughes", "People & HR"), ("Yetunde Balogun", "People & HR")]


@dataclass
class Plan:
    """Leave booked so far for one user in one year, so we never overlap or exceed a balance."""

    ranges: list[tuple[date, date]] = field(default_factory=list)
    used: dict[str, Decimal] = field(default_factory=dict)

    def overlaps(self, start: date, end: date) -> bool:
        return any(start <= e and s <= end for s, e in self.ranges)


class Command(BaseCommand):
    help = "Seed realistic demo data for the Team Leave Tracker."

    def add_arguments(self, parser):
        parser.add_argument("--reset", action="store_true", help="Delete existing leave data and non-superusers first.")
        parser.add_argument("--seed", type=int, default=42, help="Random seed (same seed + same day = same data).")

    def handle(self, *args, reset: bool, seed: int, **options):
        self.rng = random.Random(seed)
        self.today = timezone.localdate()
        self.now = timezone.now()

        if User.objects.filter(is_superuser=False).exists() and not reset:
            raise CommandError("Demo users already exist. Run with --reset to wipe and reseed.")

        with transaction.atomic():
            if reset:
                self._reset()
            self.types = self._create_leave_types()
            self.users = self._create_people()
            self._create_allowances()
            self._create_requests()

        self._report()

    # ------------------------------------------------------------------ setup

    def _reset(self):
        AuditLog.objects.all().delete()  # queryset delete skips the per-row append-only guard
        LeaveRequest.objects.all().delete()
        LeaveAllowance.objects.all().delete()
        User.objects.filter(is_superuser=False).delete()
        Team.objects.all().delete()
        Group.objects.filter(name=HR_GROUP).delete()
        LeaveType.objects.all().delete()

    def _create_leave_types(self) -> dict[str, LeaveType]:
        return {
            code: LeaveType.objects.create(name=name, code=code, default_allowance=allowance, color=colour)
            for name, code, allowance, colour in LEAVE_TYPES
        }

    def _create_people(self) -> list[User]:
        password = make_password(DEMO_PASSWORD)  # hash once; hashing per user is slow
        teams: dict[str, Team] = {}

        def team(name: str) -> Team:
            if name not in teams:
                teams[name] = Team.objects.create(name=name)
            return teams[name]

        def person(full_name: str, role: str, team_name: str, manager: User | None, **extra) -> User:
            first, last = full_name.split(" ", 1)
            username = f"{first}.{last}".lower().replace("'", "").replace(" ", "")
            username = username.replace("á", "a").replace("ó", "o")
            return User.objects.create(
                username=username,
                email=f"{username}@{EMAIL_DOMAIN}",
                first_name=first,
                last_name=last,
                role=role,
                team=team(team_name),
                manager=manager,
                password=password,
                date_joined=self.now - timedelta(days=self.rng.randint(200, 2500)),
                **extra,
            )

        director = person(DIRECTOR[0], User.Role.MANAGER, DIRECTOR[1], None)
        people = [director]
        group = hr_group()
        for name, team_name in HR_ADMINS:
            # is_staff + the HR group let HR use Django Admin for user/team management in v1.
            admin = person(name, User.Role.ADMIN, team_name, director, is_staff=True)
            admin.groups.add(group)
            people.append(admin)
        for team_name, (manager_name, employees) in ORG.items():
            manager = person(manager_name, User.Role.MANAGER, team_name, director)
            people.append(manager)
            for employee_name in employees:
                people.append(person(employee_name, User.Role.EMPLOYEE, team_name, manager))

        # One former employee, so "active users only" logic has something to exclude.
        sales_manager = next(p for p in people if p.username == "rachel.adeyemi")
        person("Peter Hall", User.Role.EMPLOYEE, "Sales", sales_manager, is_active=False)
        return people  # leaver deliberately excluded from leave generation

    def _create_allowances(self):
        rows = []
        for year in (self.today.year, self.today.year + 1):
            for user in self.users:
                for lt in self.types.values():
                    if not lt.has_limit:
                        continue
                    days = lt.default_allowance
                    if lt.code == "annual":
                        # Long service bonus, and a couple of part-timers on pro-rata allowance.
                        years_service = (self.now - user.date_joined).days // 365
                        if years_service >= 5:
                            days += 3
                        if user.username in {"hannah.becker", "kemi.adebayo"}:
                            days = Decimal(15)
                    rows.append(LeaveAllowance(user=user, leave_type=lt, year=year, days=days))
        LeaveAllowance.objects.bulk_create(rows)

    # --------------------------------------------------------------- requests

    def _create_requests(self):
        self.allowance = {
            (a.user_id, a.leave_type_id, a.year): a.days for a in LeaveAllowance.objects.all()
        }
        this_year, next_year = self.today.year, self.today.year + 1
        jan1 = date(this_year, 1, 1)
        dec31 = date(this_year, 12, 31)

        # A few people are off today, so dashboards and the calendar have something to show.
        off_today = {u.pk for u in self.rng.sample(self.users, 4)}

        for user in self.users:
            plan = Plan()
            if user.pk in off_today and self.today.weekday() < 5:
                start = self.today - timedelta(days=self.rng.randint(0, 2))
                end = add_working_days(self.today, self.rng.randint(0, 3))
                if start.year == end.year == this_year:
                    self._book(user, "annual", start, end, plan, status=LeaveRequest.Status.APPROVED)

            # Annual leave already taken this year: a summer block plus a few shorter breaks.
            annual_target = self.allowance[(user.pk, self.types["annual"].pk, this_year)]
            annual_target *= Decimal(self.rng.uniform(0.45, 0.8))
            self._try_book(user, "annual", date(this_year, 6, 1), date(this_year, 9, 15), (5, 10), plan)
            while plan.used.get("annual", 0) < annual_target:
                if not self._try_book(user, "annual", jan1, dec31, (1, 4), plan):
                    break

            # Sick days happen in the past only.
            for _ in range(self.rng.choice([0, 0, 1, 1, 2, 3])):
                self._try_book(user, "sick", jan1, self.today - timedelta(days=1), (1, 3), plan,
                               status=LeaveRequest.Status.APPROVED)
            if self.rng.random() < 0.12:
                self._try_book(user, "compassionate", jan1, self.today - timedelta(days=1), (2, 3), plan,
                               status=LeaveRequest.Status.APPROVED)
            if self.rng.random() < 0.06:
                self._try_book(user, "unpaid", jan1, dec31, (3, 5), plan)

            # Christmas break: most people have something booked or pending.
            if self.rng.random() < 0.7:
                xmas_start = max(self.today + timedelta(days=1), date(this_year, 12, 21))
                self._try_book(user, "annual", xmas_start, dec31, (2, 5), plan)

            # Next year: early bookings, a mix of approved and pending.
            next_plan = Plan()
            for _ in range(self.rng.choice([0, 1, 1, 2])):
                self._try_book(user, "annual", date(next_year, 1, 5), date(next_year, 5, 29), (2, 8), next_plan)

    def _try_book(self, user, code, window_start, window_end, length_range, plan: Plan, status=None) -> bool:
        """Find a free slot of random length inside the window and book it. Returns False if none fits."""
        if window_end < window_start:
            return False
        span = (window_end - window_start).days
        for _ in range(25):
            start = window_start + timedelta(days=self.rng.randint(0, span))
            if start.weekday() >= 5:
                continue
            end = add_working_days(start, self.rng.randint(*length_range) - 1)
            if end > window_end or end.year != start.year or plan.overlaps(start, end):
                continue
            if self._book(user, code, start, end, plan, status=status):
                return True
        return False

    def _book(self, user, code, start, end, plan: Plan, status: str | None = None) -> bool:
        lt = self.types[code]
        days = count_working_days(start, end)
        if days == 0 or plan.overlaps(start, end):
            return False
        status = status or self._pick_status(start, end)
        counts = status in LeaveRequest.ACTIVE_STATUSES
        limit = self.allowance.get((user.pk, lt.pk, start.year))
        if counts and limit is not None and plan.used.get(code, 0) + days > limit:
            return False

        created = self._created_at(start, status)
        decider = user.manager or User.objects.filter(role=User.Role.ADMIN).exclude(pk=user.pk).first()
        decided_at = None
        if status in (LeaveRequest.Status.APPROVED, LeaveRequest.Status.REJECTED):
            decided_at = min(created + timedelta(hours=self.rng.randint(2, 72)), self.now)
        elif status == LeaveRequest.Status.CANCELLED and self.rng.random() < 0.5:
            # Some cancelled requests had been approved first.
            decided_at = min(created + timedelta(hours=self.rng.randint(2, 48)), self.now)

        request = LeaveRequest.objects.create(
            user=user,
            leave_type=lt,
            start_date=start,
            end_date=end,
            working_days=days,
            reason=self._reason(code),
            status=status,
            decided_by=decider if decided_at else None,
            decided_at=decided_at,
            decision_comment=self._comment(status) if decided_at else "",
        )
        LeaveRequest.objects.filter(pk=request.pk).update(created_at=created, updated_at=decided_at or created)
        self._audit(request, created, decider, decided_at)

        if not (status == LeaveRequest.Status.CANCELLED or status == LeaveRequest.Status.REJECTED):
            plan.ranges.append((start, end))
            plan.used[code] = plan.used.get(code, 0) + days
        return True

    def _pick_status(self, start: date, end: date) -> str:
        S = LeaveRequest.Status
        roll = self.rng.random()
        if end < self.today:
            return S.APPROVED if roll < 0.86 else S.REJECTED if roll < 0.93 else S.CANCELLED
        if start <= self.today:
            return S.APPROVED
        return S.APPROVED if roll < 0.5 else S.PENDING if roll < 0.9 else S.REJECTED if roll < 0.95 else S.CANCELLED

    def _created_at(self, start: date, status: str) -> datetime:
        if status == LeaveRequest.Status.PENDING:
            # Recent submissions; some are older than 2 working days to exercise the "stale" card.
            days_ago = self.rng.choice([0, 0, 1, 1, 2, 3, 5, 8])
        elif start > self.today:
            days_ago = self.rng.randint(3, 40)
        else:
            days_ago = (self.today - start).days + self.rng.randint(5, 40)
        day = max(self.today - timedelta(days=max(days_ago, 0)), date(self.today.year - 1, 11, 1))
        moment = datetime.combine(day, time(self.rng.randint(8, 17), self.rng.randint(0, 59)))
        return min(timezone.make_aware(moment), self.now)

    def _audit(self, request: LeaveRequest, created, decider, decided_at):
        S = LeaveRequest.Status
        entries = [(request.user, AuditLog.Action.CREATE, created, {"status": S.PENDING})]
        if request.status in (S.APPROVED, S.REJECTED) or (request.status == S.CANCELLED and decided_at):
            action = AuditLog.Action.REJECT if request.status == S.REJECTED else AuditLog.Action.APPROVE
            entries.append((decider, action, decided_at, {"comment": request.decision_comment}))
        if request.status == S.CANCELLED:
            cancelled_at = min((decided_at or created) + timedelta(hours=self.rng.randint(1, 96)), self.now)
            entries.append((request.user, AuditLog.Action.CANCEL, cancelled_at, {}))

        for actor, action, at, details in entries:
            details |= {
                "leave_type": request.leave_type.code,
                "start_date": request.start_date,
                "end_date": request.end_date,
                "working_days": request.working_days,
            }
            row = AuditLog.objects.create(
                actor=actor, action=action, entity_type="leave.leaverequest",
                entity_id=str(request.pk), details=details,
            )
            AuditLog.objects.filter(pk=row.pk).update(created_at=at)

    def _reason(self, code: str) -> str:
        reasons = {
            "annual": ["Family holiday", "Visiting family", "Long weekend away", "Wedding", "Rest and recharge",
                       "Moving house", "Christmas with family", "Trip abroad", ""],
            "sick": ["Flu", "Migraine", "Stomach bug", "Medical appointment and recovery", "Back pain"],
            "compassionate": ["Bereavement", "Family emergency"],
            "unpaid": ["Extended travel", "Personal matters"],
        }
        return self.rng.choice(reasons[code])

    def _comment(self, status: str) -> str:
        if status == LeaveRequest.Status.REJECTED:
            return self.rng.choice([
                "Clashes with the quarter-end release; can you move it a week?",
                "Two others are already off that week. Please pick other dates.",
                "Busy period for the team. Happy to approve different dates.",
            ])
        return self.rng.choice(["", "", "Enjoy!", "Approved", "Have a good break"])

    # ----------------------------------------------------------------- report

    def _report(self):
        counts = {s: LeaveRequest.objects.filter(status=s).count() for s in LeaveRequest.Status.values}
        off_today = LeaveRequest.objects.filter(
            status=LeaveRequest.Status.APPROVED, start_date__lte=self.today, end_date__gte=self.today
        ).count()
        self.stdout.write(self.style.SUCCESS("Seeded demo data:"))
        self.stdout.write(f"  Teams:           {Team.objects.count()}")
        self.stdout.write(f"  Users:           {User.objects.filter(is_superuser=False).count()} (1 inactive)")
        self.stdout.write(f"  Leave types:     {LeaveType.objects.count()}")
        self.stdout.write(f"  Allowance rows:  {LeaveAllowance.objects.count()}")
        self.stdout.write("  Requests:        " + ", ".join(f"{v} {k}" for k, v in counts.items()))
        self.stdout.write(f"  Off today:       {off_today}")
        self.stdout.write(f"  Audit rows:      {AuditLog.objects.count()}")
        self.stdout.write("")
        self.stdout.write(f"All demo users share the password: {DEMO_PASSWORD}")
        self.stdout.write("  Admin (HR): grace.hughes   Manager: tunde.bakare   Employee: amara.nwosu")
