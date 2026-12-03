from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.audit.models import AuditLog

from . import charts, permissions, selectors, services
from .dates import count_working_days
from .forms import LeaveRequestForm
from .models import LeaveRequest, LeaveType


def is_htmx(request) -> bool:
    return request.headers.get("HX-Request") == "true"


def safe_next(request, default: str) -> str:
    target = request.POST.get("next") or request.GET.get("next")
    if target and url_has_allowed_host_and_scheme(target, {request.get_host()}, request.is_secure()):
        return target
    return default


def get_visible_request(user, pk) -> LeaveRequest:
    """404 (not 403) for requests the user may not see, so their existence isn't revealed."""
    leave = get_object_or_404(
        LeaveRequest.objects.select_related("user", "user__team", "leave_type", "decided_by"), pk=pk
    )
    if not permissions.can(user, permissions.VIEW, leave):
        raise Http404
    return leave


# ------------------------------------------------------------------------ dashboard


@login_required
def home(request):
    this_year = timezone.localdate().year
    try:
        year = int(request.GET.get("year", this_year))
    except ValueError:
        year = this_year
    if year not in (this_year, this_year + 1):
        year = this_year
    balances = services.get_balances(request.user, year)
    months = selectors.user_month_days(request.user, year)
    chart = charts.column_chart(charts.MONTHS, [
        charts.Series("approved", "Approved", charts.ACCENT, months["approved"]),
        charts.Series("pending", "Pending", charts.ACCENT_LIGHT, months["pending"]),
    ])
    # The one headline number: what's left of the main (first limited) leave type.
    hero = next((b for b in balances if b.leave_type.code == "annual"), None) or next(
        (b for b in balances if b.allowance is not None), None)
    return render(request, "leave/home.html", {
        "year": year,
        "this_year": this_year,
        "balances": balances,
        "hero": hero,
        "chart": chart,
        "upcoming": selectors.upcoming_requests(request.user),
        "counts": selectors.status_counts(request.user),
    })


@login_required
def my_requests(request):
    status = request.GET.get("status", "all")
    if status not in LeaveRequest.Status.values:
        status = "all"
    qs = LeaveRequest.objects.filter(user=request.user).select_related("user", "leave_type", "decided_by")
    if status != "all":
        qs = qs.filter(status=status)
    page = Paginator(qs.order_by("-start_date", "-id"), 20).get_page(request.GET.get("page"))
    context = {
        "page": page,
        "status": status,
        "counts": selectors.status_counts(request.user),
        "today": timezone.localdate(),
        "statuses": [("all", "All")] + list(LeaveRequest.Status.choices),
    }
    template = "leave/_my_requests_list.html" if is_htmx(request) else "leave/my_requests.html"
    return render(request, template, context)


@login_required
def request_detail(request, pk):
    leave = get_visible_request(request.user, pk)
    history = (
        AuditLog.objects.filter(entity_type="leave.leaverequest", entity_id=str(leave.pk))
        .select_related("actor")
        .order_by("created_at", "id")
    )
    return render(request, "leave/request_detail.html", {
        "leave": leave,
        "history": history,
        "can_edit": permissions.can(request.user, permissions.EDIT, leave),
        "can_cancel": permissions.can(request.user, permissions.CANCEL, leave),
        "can_decide": permissions.can(request.user, permissions.DECIDE, leave),
    })


# ------------------------------------------------------------------ request / edit


@login_required
@require_http_methods(["GET", "POST"])
def request_leave(request):
    form = LeaveRequestForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            leave = services.submit_request(
                request.user, data["leave_type"], data["start_date"], data["end_date"], data["reason"]
            )
        except ValidationError as error:
            form.add_service_error(error)
        else:
            messages.success(
                request,
                f"Your {leave.leave_type.name.lower()} request for {services.format_days(leave.working_days)} "
                f"has been sent to your manager for approval.",
            )
            return redirect("home")
    return render(request, "leave/request_form.html", {
        "form": form, "preview": _preview(request.user, form.data), "editing": None,
        "balances": services.get_balances(request.user, timezone.localdate().year),
    })


@login_required
@require_http_methods(["GET", "POST"])
def edit_request(request, pk):
    leave = get_visible_request(request.user, pk)
    if not permissions.can(request.user, permissions.EDIT, leave):
        if leave.user_id != request.user.pk:
            raise Http404
        messages.error(request, "Only pending requests can be edited.")
        return redirect("request_detail", pk=leave.pk)

    if request.method == "POST":
        form = LeaveRequestForm(request.POST)
        if form.is_valid():
            data = form.cleaned_data
            try:
                services.update_request(request.user, leave, data["leave_type"], data["start_date"],
                                        data["end_date"], data["reason"])
            except ValidationError as error:
                form.add_service_error(error)
            else:
                messages.success(request, "Your request has been updated. It's still waiting for approval.")
                return redirect("request_detail", pk=leave.pk)
        data = form.data
    else:
        form = LeaveRequestForm(initial={
            "leave_type": leave.leave_type, "start_date": leave.start_date,
            "end_date": leave.end_date, "reason": leave.reason,
        })
        data = {"leave_type": leave.leave_type_id, "start_date": leave.start_date, "end_date": leave.end_date}
    return render(request, "leave/request_form.html", {
        "form": form, "preview": _preview(request.user, data, exclude=leave), "editing": leave,
        "balances": services.get_balances(request.user, leave.start_date.year, exclude_request_id=leave.pk),
    })


@login_required
@require_POST
def cancel_request(request, pk):
    leave = get_visible_request(request.user, pk)
    try:
        services.cancel_request(request.user, leave)
    except PermissionDenied as error:
        messages.error(request, str(error))
    else:
        messages.success(
            request,
            f"Your {leave.leave_type.name.lower()} for {date_format(leave.start_date, 'j M')} – "
            f"{date_format(leave.end_date, 'j M Y')} has been cancelled and the days are back in your balance.",
        )
    return redirect(safe_next(request, "my_requests"))


# ------------------------------------------------------------------------- preview


@login_required
@require_GET
def request_preview(request):
    """HTMX: live balance and validation feedback as the form changes."""
    exclude = None
    if (editing := request.GET.get("editing", "")).isdigit():
        exclude = LeaveRequest.objects.filter(pk=editing, user=request.user).first()
    return render(request, "leave/_request_preview.html",
                  {"preview": _preview(request.user, request.GET, exclude=exclude)})


def _preview(user, data, exclude: LeaveRequest | None = None) -> dict | None:
    form = LeaveRequestForm(data)
    form.is_valid()  # partial input is fine: use whatever fields parsed
    cleaned = form.cleaned_data
    leave_type: LeaveType | None = cleaned.get("leave_type")
    if not leave_type:
        return None

    exclude_id = exclude.pk if exclude else None
    start, end = cleaned.get("start_date"), cleaned.get("end_date")
    year = start.year if start else timezone.localdate().year
    balance = services.get_balance(user, leave_type, year, exclude_request_id=exclude_id)
    preview = {"balance": balance, "working_days": None, "after": None, "error": None}
    if start and end:
        preview["working_days"] = count_working_days(start, end)
        if balance.remaining is not None:
            preview["after"] = balance.remaining - preview["working_days"]
        try:
            services.validate_request(user, leave_type, start, end, exclude_request_id=exclude_id)
        except ValidationError as error:
            preview["error"] = error.message
    return preview
