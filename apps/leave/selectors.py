"""
Read-only queries for pages. Each function uses a fixed number of queries however much data there
is (no N+1), and totals are calculated in the database.
"""

import calendar as pycal
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from django.db import connection
from django.db.models import Count, Q, Sum
from django.db.models.functions import ExtractYear
from django.utils import timezone

from apps.accounts.models import Team, User

from .models import LeaveAllowance, LeaveRequest, LeaveType
from .services import Balance

S = LeaveRequest.Status
ACTIVE = LeaveRequest.ACTIVE_STATUSES


# ----------------------------------------------------------------------- my leave


def status_counts(user) -> dict[str, int]:
    rows = LeaveRequest.objects.filter(user=user).values("status").annotate(n=Count("id"))
    counts = {s: 0 for s in S.values}
    counts.update({r["status"]: r["n"] for r in rows})
    counts["all"] = sum(counts.values())
    return counts


def upcoming_requests(user, limit: int = 5):
    today = timezone.localdate()
    return (
        LeaveRequest.objects.filter(user=user, status__in=ACTIVE, end_date__gte=today)
        .select_related("leave_type")
        .order_by("start_date")[:limit]
    )


# ----------------------------------------------------------------------- approvals


def pending_for_approver(user, everyone: bool = False):
    """Pending requests this user should decide: their direct reports' (or everyone's, for admins)."""
    qs = LeaveRequest.objects.filter(status=S.PENDING).exclude(user=user)
    if not (everyone and user.is_admin):
        qs = qs.filter(user__manager=user)
    return qs.select_related("user", "user__team", "leave_type").order_by("start_date", "created_at")


def pending_approval_count(user) -> int:
    return LeaveRequest.objects.filter(status=S.PENDING, user__manager=user).exclude(user=user).count()


def balances_for_requests(requests) -> dict[int, Balance]:
    """Requester's balance for each request's leave type and year, in two queries for any number of requests."""
    requests = list(requests)
    if not requests:
        return {}
    user_ids = {r.user_id for r in requests}
    years = {r.start_date.year for r in requests}
    overrides = {
        (a.user_id, a.leave_type_id, a.year): a.days
        for a in LeaveAllowance.objects.filter(user_id__in=user_ids, year__in=years)
    }
    totals = defaultdict(Decimal)
    for row in (
        LeaveRequest.objects.filter(user_id__in=user_ids, status__in=ACTIVE)
        .annotate(year=ExtractYear("start_date"))
        .filter(year__in=years)
        .values("user_id", "leave_type_id", "year", "status")
        .annotate(total=Sum("working_days"))
    ):
        totals[(row["user_id"], row["leave_type_id"], row["year"], row["status"])] = row["total"]

    result = {}
    for r in requests:
        lt, y = r.leave_type, r.start_date.year
        key = (r.user_id, lt.pk, y)
        result[r.pk] = Balance(
            leave_type=lt,
            year=y,
            allowance=overrides.get(key, lt.default_allowance) if lt.has_limit else None,
            approved=totals[key + (S.APPROVED,)],
            pending=totals[key + (S.PENDING,)],
        )
    return result


def team_clashes(requests) -> dict[int, list[LeaveRequest]]:
    """For each request, teammates' pending/approved leave on overlapping dates (one query)."""
    requests = [r for r in requests if r.user.team_id]
    if not requests:
        return {}
    others = list(
        LeaveRequest.objects.filter(
            status__in=ACTIVE,
            user__team_id__in={r.user.team_id for r in requests},
            start_date__lte=max(r.end_date for r in requests),
            end_date__gte=min(r.start_date for r in requests),
        )
        .select_related("user", "leave_type")
        .order_by("start_date")
    )
    return {
        r.pk: [
            o for o in others
            if o.user.team_id == r.user.team_id and o.user_id != r.user_id
            and o.start_date <= r.end_date and o.end_date >= r.start_date
        ]
        for r in requests
    }


# ------------------------------------------------------------------------ calendar


def visible_teams(user):
    """Teams whose calendar this user may see. Admins: all. Managers: their own and their reports' teams.
    Employees: their own team."""
    if user.is_admin:
        return Team.objects.all()
    ids = {user.team_id} if user.team_id else set()
    if user.is_manager:
        ids |= set(user.direct_reports.exclude(team=None).values_list("team_id", flat=True))
    return Team.objects.filter(pk__in=ids)


@dataclass
class CalendarRow:
    member: User
    cells: list = field(default_factory=list)  # (day, LeaveRequest or None) for each day of the month


@dataclass
class CalendarMonth:
    team: Team
    first: date
    days: list[date]
    rows: list[CalendarRow]
    by_day: list[tuple[date, list[LeaveRequest]]]  # list view for small screens

    @property
    def prev(self) -> date:
        return (self.first - timedelta(days=1)).replace(day=1)

    @property
    def next(self) -> date:
        return self.first + timedelta(days=pycal.monthrange(self.first.year, self.first.month)[1])


def team_month(team: Team, first: date) -> CalendarMonth:
    """Pending and approved leave for a team's active members in one month (two queries)."""
    last = first.replace(day=pycal.monthrange(first.year, first.month)[1])
    days = [first + timedelta(days=i) for i in range((last - first).days + 1)]
    members = list(User.objects.filter(team=team, is_active=True).order_by("first_name", "last_name"))
    requests = list(
        LeaveRequest.objects.filter(
            user__in=members, status__in=ACTIVE, start_date__lte=last, end_date__gte=first
        ).select_related("leave_type", "user")
    )
    by_user = defaultdict(list)
    for r in requests:
        by_user[r.user_id].append(r)

    rows = []
    for m in members:
        row = CalendarRow(m)
        for d in days:
            row.cells.append((d, next((r for r in by_user[m.pk] if r.start_date <= d <= r.end_date), None)))
        rows.append(row)

    by_day = []
    for d in days:
        if d.weekday() >= 5:
            continue
        off = [r for r in requests if r.start_date <= d <= r.end_date]
        if off:
            by_day.append((d, sorted(off, key=lambda r: str(r.user))))
    return CalendarMonth(team, first, days, rows, by_day)


# ------------------------------------------------------------------------- reports


def third_working_day_back(today: date) -> date:
    """Pending requests created before this date have waited more than 2 working days."""
    d, found = today, 0
    while True:
        if d.weekday() < 5:
            found += 1
            if found == 3:
                return d
        d -= timedelta(days=1)


def dashboard_cards(today: date | None = None) -> dict:
    today = today or timezone.localdate()
    cutoff = timezone.make_aware(datetime.combine(third_working_day_back(today), time.min))
    pending = LeaveRequest.objects.filter(status=S.PENDING).aggregate(
        total=Count("id"), stale=Count("id", filter=Q(created_at__lt=cutoff))
    )
    off_today = list(
        LeaveRequest.objects.filter(status=S.APPROVED, start_date__lte=today, end_date__gte=today)
        .select_related("user", "user__team", "leave_type")
        .order_by("user__first_name")
    )
    stale = list(
        LeaveRequest.objects.filter(status=S.PENDING, created_at__lt=cutoff)
        .select_related("user", "user__manager", "leave_type")
        .order_by("created_at")[:10]
    )
    return {"off_today": off_today, "pending_total": pending["total"], "stale_total": pending["stale"],
            "stale": stale}


TEAM_MONTH_SQL = """
    SELECT u.team_id, EXTRACT(MONTH FROM d)::int AS month, COUNT(*) AS days
    FROM leave_leaverequest r
    JOIN accounts_user u ON u.id = r.user_id
    CROSS JOIN LATERAL generate_series(r.start_date, r.end_date, interval '1 day') AS d
    WHERE r.status = 'approved'
      AND r.start_date >= %(start)s AND r.start_date <= %(end)s
      AND EXTRACT(ISODOW FROM d) < 6
      {type_filter}
    GROUP BY u.team_id, month
"""


def team_month_totals(year: int, leave_type: LeaveType | None = None) -> list[dict]:
    """Approved working days per team per month. Leave that crosses a month boundary is split
    between the months by actual weekday, all in SQL."""
    params = {"start": date(year, 1, 1), "end": date(year, 12, 31)}
    type_filter = ""
    if leave_type:
        type_filter = "AND r.leave_type_id = %(leave_type)s"
        params["leave_type"] = leave_type.pk
    with connection.cursor() as cursor:
        cursor.execute(TEAM_MONTH_SQL.format(type_filter=type_filter), params)
        cells = {(team_id, month): days for team_id, month, days in cursor.fetchall()}

    teams = [(t.pk, t.name) for t in Team.objects.order_by("name")]
    if any(team_id is None for team_id, _ in cells):
        teams.append((None, "No team"))
    rows = []
    for team_id, name in teams:
        months = [cells.get((team_id, m), 0) for m in range(1, 13)]
        rows.append({"team": name, "months": months, "total": sum(months)})
    return rows


def approved_requests_between(start: date, end: date):
    """Approved requests overlapping [start, end], for the raw CSV export."""
    return (
        LeaveRequest.objects.filter(status=S.APPROVED, start_date__lte=end, end_date__gte=start)
        .select_related("user", "user__team", "leave_type", "decided_by")
        .order_by("start_date", "user__last_name")
    )


# ---------------------------------------------------------------------- chart data

USER_MONTH_SQL = """
    SELECT r.status, EXTRACT(MONTH FROM d)::int AS month, COUNT(*) AS days
    FROM leave_leaverequest r
    CROSS JOIN LATERAL generate_series(r.start_date, r.end_date, interval '1 day') AS d
    WHERE r.user_id = %(user)s
      AND r.status IN ('approved', 'pending')
      AND r.start_date >= %(start)s AND r.start_date <= %(end)s
      AND EXTRACT(ISODOW FROM d) < 6
    GROUP BY r.status, month
"""


def user_month_days(user, year: int) -> dict[str, list[int]]:
    """A person's approved and pending working days per month (12 values each), split by weekday in SQL."""
    result = {"approved": [0] * 12, "pending": [0] * 12}
    with connection.cursor() as cursor:
        cursor.execute(USER_MONTH_SQL, {"user": user.pk, "start": date(year, 1, 1), "end": date(year, 12, 31)})
        for status, month, days in cursor.fetchall():
            result[status][month - 1] = days
    return result


def leave_type_totals(year: int) -> list[tuple[LeaveType, Decimal]]:
    """Approved working days per leave type in a year (requests never cross a year, so no splitting)."""
    totals = dict(
        LeaveRequest.objects.filter(status=S.APPROVED, start_date__year=year)
        .values_list("leave_type_id")
        .annotate(total=Sum("working_days"))
    )
    return [(lt, totals.get(lt.pk, Decimal(0))) for lt in LeaveType.objects.order_by("id")]
