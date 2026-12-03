import calendar

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import render
from django.utils import timezone

from apps.leave import charts, permissions, selectors

from .csv import csv_response
from .forms import DateRangeForm, TeamMonthFilter

MONTHS = [calendar.month_abbr[m] for m in range(1, 13)]


def _require_reports(user):
    if not permissions.can(user, permissions.VIEW_REPORTS):
        raise PermissionDenied


def _team_month_filter(request) -> tuple[TeamMonthFilter, int, object]:
    data = request.GET if "year" in request.GET else {"year": timezone.localdate().year}
    form = TeamMonthFilter(data)
    if form.is_valid():
        return form, form.cleaned_data["year"], form.cleaned_data["leave_type"]
    return form, timezone.localdate().year, None


@login_required
def dashboard(request):
    _require_reports(request.user)
    form, year, leave_type = _team_month_filter(request)
    rows = selectors.team_month_totals(year, leave_type)
    month_totals = [sum(r["months"][i] for r in rows) for i in range(12)]
    month_chart = charts.column_chart(charts.MONTHS, [
        charts.Series("days", "Working days", charts.ACCENT, month_totals),
    ])
    team_bars = charts.ranked_bars([(r["team"], r["total"]) for r in rows])
    type_split = None
    if not leave_type:  # one whole split by leave type only makes sense across all types
        type_split = charts.segmented([(lt.name, lt.color, total)
                                       for lt, total in selectors.leave_type_totals(year)])
    return render(request, "reports/dashboard.html", {
        "cards": selectors.dashboard_cards(),
        "filter": form,
        "year": year,
        "leave_type": leave_type,
        "rows": rows,
        "months": MONTHS,
        "month_totals": month_totals,
        "grand_total": sum(month_totals),
        "month_chart": month_chart,
        "team_bars": team_bars,
        "type_split": type_split,
        "range_form": DateRangeForm.default(),
    })


@login_required
def team_month_csv(request):
    _require_reports(request.user)
    _, year, leave_type = _team_month_filter(request)
    rows = selectors.team_month_totals(year, leave_type)
    suffix = f"-{leave_type.code}" if leave_type else ""
    return csv_response(
        f"working-days-by-team-{year}{suffix}.csv",
        ["Team", *MONTHS, "Total"],
        ([r["team"], *r["months"], r["total"]] for r in rows),
    )


@login_required
def approved_requests_csv(request):
    _require_reports(request.user)
    form = DateRangeForm(request.GET)
    if not form.is_valid():
        return render(request, "reports/range_error.html", {"form": form}, status=400)
    start, end = form.cleaned_data["start"], form.cleaned_data["end"]
    requests = selectors.approved_requests_between(start, end)
    return csv_response(
        f"approved-leave-{start}-to-{end}.csv",
        ["Request ID", "Employee", "Username", "Team", "Leave type", "Start", "End", "Working days",
         "Approved by", "Approved at"],
        (
            [r.pk, r.user.get_full_name(), r.user.username, r.user.team.name if r.user.team else "",
             r.leave_type.name, r.start_date.isoformat(), r.end_date.isoformat(), r.working_days,
             r.decided_by.get_full_name() if r.decided_by else "",
             timezone.localtime(r.decided_at).strftime("%Y-%m-%d %H:%M") if r.decided_at else ""]
            for r in requests.iterator(chunk_size=500)
        ),
    )
