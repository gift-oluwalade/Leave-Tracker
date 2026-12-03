from datetime import date

from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import render
from django.utils import timezone

from . import selectors
from .models import LeaveType


def _parse_month(value: str | None) -> date:
    today = timezone.localdate()
    try:
        year, month = (int(p) for p in (value or "").split("-"))
        return date(year, month, 1)
    except (ValueError, TypeError):
        return today.replace(day=1)


@login_required
def team_calendar(request):
    teams = list(selectors.visible_teams(request.user).order_by("name"))
    if not teams:
        return render(request, "leave/calendar.html", {"cal": None, "teams": []})

    team_id = request.GET.get("team")
    if team_id:
        team = next((t for t in teams if str(t.pk) == team_id), None)
        if team is None:
            raise Http404  # not a team this user may see
    else:
        team = next((t for t in teams if t.pk == request.user.team_id), teams[0])

    cal = selectors.team_month(team, _parse_month(request.GET.get("month")))
    return render(request, "leave/calendar.html", {
        "cal": cal,
        "teams": teams,
        "today": timezone.localdate(),
        # Leave types (e.g. sick) are only shown to managers and admins; colleagues just see "away".
        "show_types": request.user.is_manager or request.user.is_admin,
        "leave_types": LeaveType.objects.filter(is_active=True).order_by("id"),
    })
