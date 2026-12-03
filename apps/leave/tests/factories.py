from datetime import date
from decimal import Decimal

from apps.accounts.models import Team, User
from apps.leave.dates import count_working_days
from apps.leave.models import LeaveRequest, LeaveType


def make_user(username, role=User.Role.EMPLOYEE, manager=None, team=None, **extra):
    return User.objects.create_user(
        username=username, email=f"{username}@example.com", password="x", role=role,
        manager=manager, team=team, **extra,
    )


def make_org():
    team = Team.objects.create(name="Engineering")
    admin = make_user("admin", User.Role.ADMIN)
    manager = make_user("manager", User.Role.MANAGER, team=team)
    employee = make_user("employee", manager=manager, team=team)
    other = make_user("other", manager=manager, team=team)
    annual = LeaveType.objects.create(name="Annual leave", code="annual", default_allowance=Decimal(25))
    unpaid = LeaveType.objects.create(name="Unpaid leave", code="unpaid", default_allowance=None)
    return dict(team=team, admin=admin, manager=manager, employee=employee, other=other,
                annual=annual, unpaid=unpaid)


def make_request(user, leave_type, start: date, end: date, status=LeaveRequest.Status.PENDING, **extra):
    return LeaveRequest.objects.create(
        user=user, leave_type=leave_type, start_date=start, end_date=end,
        working_days=count_working_days(start, end), status=status, **extra,
    )


def monday_next_year(week: int = 6):
    """A Monday well inside next year, so 'start in the past' and year rules never interfere."""
    from datetime import timedelta

    from django.utils import timezone

    d = date(timezone.localdate().year + 1, 1, 1) + timedelta(weeks=week)
    return d - timedelta(days=d.weekday())
