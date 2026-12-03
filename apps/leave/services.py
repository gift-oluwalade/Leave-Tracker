"""
Business rules for leave. Every state change goes through a function here that:
  1. checks `can()`,
  2. changes data inside `transaction.atomic()`,
  3. calls `log_action()`.
"""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Sum
from django.utils import timezone
from django.utils.formats import date_format

from apps.accounts.models import User
from apps.audit.services import log_action

from . import permissions
from .dates import count_working_days
from .models import OVERLAP_CONSTRAINT, LeaveAllowance, LeaveRequest, LeaveType

# --------------------------------------------------------------------------- balances


@dataclass(frozen=True)
class Balance:
    leave_type: LeaveType
    year: int
    allowance: Decimal | None  # None = no limit
    approved: Decimal
    pending: Decimal

    @property
    def used(self) -> Decimal:
        # Open decision: pending counts against the balance (current assumption: yes).
        return self.approved + self.pending

    @property
    def remaining(self) -> Decimal | None:
        return None if self.allowance is None else self.allowance - self.used


def get_allowance(user, leave_type: LeaveType, year: int) -> Decimal | None:
    """The user's override for that year if set, otherwise the leave type default."""
    if not leave_type.has_limit:
        return None
    row = LeaveAllowance.objects.filter(user=user, leave_type=leave_type, year=year).first()
    return row.days if row else leave_type.default_allowance


def get_balances(user, year: int, leave_types=None, exclude_request_id=None) -> list[Balance]:
    """Balance per leave type (active ones by default), using two aggregate queries in total.

    `exclude_request_id` leaves one request out of the totals, e.g. when re-validating an edit.
    """
    types = list(leave_types if leave_types is not None else LeaveType.objects.filter(is_active=True))
    overrides = dict(
        LeaveAllowance.objects.filter(user=user, year=year).values_list("leave_type_id", "days")
    )
    requests = LeaveRequest.objects.filter(
        user=user, start_date__year=year, status__in=LeaveRequest.ACTIVE_STATUSES
    )
    if exclude_request_id:
        requests = requests.exclude(pk=exclude_request_id)
    totals = {
        (row["leave_type_id"], row["status"]): row["total"]
        for row in requests.values("leave_type_id", "status").annotate(total=Sum("working_days"))
    }
    zero = Decimal(0)
    return [
        Balance(
            leave_type=lt,
            year=year,
            allowance=(overrides.get(lt.pk, lt.default_allowance) if lt.has_limit else None),
            approved=totals.get((lt.pk, LeaveRequest.Status.APPROVED), zero),
            pending=totals.get((lt.pk, LeaveRequest.Status.PENDING), zero),
        )
        for lt in types
    ]


def get_balance(user, leave_type: LeaveType, year: int, exclude_request_id=None) -> Balance:
    return get_balances(user, year, [leave_type], exclude_request_id)[0]


# ------------------------------------------------------------------------- validation


def _fmt(d: date) -> str:
    return date_format(d, "j M Y")


def format_days(n: Decimal) -> str:
    n = n.normalize() if n == n.to_integral() else n
    return f"{n:f} working day{'' if n == 1 else 's'}"


def validate_request(
    user,
    leave_type: LeaveType,
    start: date,
    end: date,
    exclude_request_id=None,
    *,
    for_approval: bool = False,
) -> Decimal:
    """Check every booking rule. Returns the working days, or raises ValidationError with a code.

    Codes: inactive_type, end_before_start, start_in_past, spans_years, no_working_days,
    overlap, insufficient_balance.

    `for_approval=True` is used when a manager approves: the request may already have started and its
    leave type may since have been switched off, so those two checks are skipped, and messages talk
    about the requester instead of "you".
    """
    their = f"{user.first_name or user.username}'s" if for_approval else "your"
    they_have = f"{user.first_name or user.username} only has" if for_approval else "you only have"

    if not leave_type.is_active and not for_approval:
        raise ValidationError(f"{leave_type.name} can no longer be booked.", code="inactive_type")
    if end < start:
        raise ValidationError("The end date can't be before the start date.", code="end_before_start")
    if start < timezone.localdate() and not for_approval:
        raise ValidationError("You can't book leave in the past. Choose a start date from today onwards.",
                              code="start_in_past")
    if start.year != end.year:
        raise ValidationError(
            f"Leave can't span two calendar years. Book up to 31 Dec {start.year} and from "
            f"1 Jan {end.year} as two separate requests.",
            code="spans_years",
        )

    working_days = count_working_days(start, end)
    if working_days == 0:
        raise ValidationError("Those dates fall on a weekend, so there are no working days to book.",
                              code="no_working_days")

    clash = (
        LeaveRequest.objects.filter(
            user=user, status__in=LeaveRequest.ACTIVE_STATUSES, start_date__lte=end, end_date__gte=start
        )
        .exclude(pk=exclude_request_id)
        .select_related("leave_type")
        .first()
    )
    if clash:
        raise ValidationError(
            f"These dates overlap {their} {clash.get_status_display().lower()} {clash.leave_type.name.lower()} "
            f"request for {_fmt(clash.start_date)} – {_fmt(clash.end_date)}.",
            code="overlap",
        )

    if leave_type.has_limit:
        balance = get_balance(user, leave_type, start.year, exclude_request_id)
        if working_days > balance.remaining:
            left = max(balance.remaining, Decimal(0))
            raise ValidationError(
                f"This request needs {format_days(working_days)}, but {they_have} {format_days(left)} of "
                f"{leave_type.name.lower()} left in {start.year}.",
                code="insufficient_balance",
            )
    return working_days


# ---------------------------------------------------------------------------- actions


def _overlap_error() -> ValidationError:
    return ValidationError("These dates overlap another of your requests.", code="overlap")


def _is_overlap_violation(exc: IntegrityError) -> bool:
    diag = getattr(exc.__cause__, "diag", None)
    return getattr(diag, "constraint_name", None) == OVERLAP_CONSTRAINT


def _require(user, action, obj=None, message="You don't have permission to do that."):
    if not permissions.can(user, action, obj):
        raise PermissionDenied(message)


def _lock_request(request_id) -> LeaveRequest:
    """Re-read a request with a row lock, so concurrent decisions/edits see the latest status."""
    return LeaveRequest.objects.select_for_update(of=("self",)).select_related("user", "leave_type").get(
        pk=request_id
    )


def _snapshot(r: LeaveRequest) -> dict:
    return {
        "leave_type": r.leave_type.code,
        "start_date": r.start_date,
        "end_date": r.end_date,
        "working_days": r.working_days,
    }


def submit_request(user, leave_type: LeaveType, start: date, end: date, reason: str = "") -> LeaveRequest:
    """Create a pending leave request for `user`. Raises PermissionDenied or ValidationError."""
    _require(user, permissions.SUBMIT, message="You can't request leave.")

    with transaction.atomic():
        # Lock the requester so two submissions at once can't both pass the balance check.
        User.objects.select_for_update().filter(pk=user.pk).first()
        working_days = validate_request(user, leave_type, start, end)
        try:
            with transaction.atomic():
                request = LeaveRequest.objects.create(
                    user=user,
                    leave_type=leave_type,
                    start_date=start,
                    end_date=end,
                    working_days=working_days,
                    reason=reason.strip(),
                    status=LeaveRequest.Status.PENDING,
                )
        except IntegrityError as exc:
            if _is_overlap_violation(exc):
                raise _overlap_error() from exc
            raise
        log_action(user, "create", request, **_snapshot(request))
    return request


def update_request(user, request: LeaveRequest, leave_type: LeaveType, start: date, end: date,
                   reason: str = "") -> LeaveRequest:
    """Edit your own pending request. Re-runs every booking rule. Logs `update` with before/after."""
    with transaction.atomic():
        User.objects.select_for_update().filter(pk=user.pk).first()
        request = _lock_request(request.pk)
        _require(user, permissions.EDIT, request, "Only your own pending requests can be edited.")

        reason = reason.strip()
        before = _snapshot(request) | {"reason": request.reason}
        if (request.leave_type_id, request.start_date, request.end_date, request.reason) == (
            leave_type.pk, start, end, reason
        ):
            return request  # nothing changed: no write, no audit row

        working_days = validate_request(user, leave_type, start, end, exclude_request_id=request.pk)
        request.leave_type, request.start_date, request.end_date = leave_type, start, end
        request.working_days, request.reason = working_days, reason
        try:
            with transaction.atomic():
                request.save()
        except IntegrityError as exc:
            if _is_overlap_violation(exc):
                raise _overlap_error() from exc
            raise
        after = _snapshot(request) | {"reason": request.reason}
        changed = {k: {"from": before[k], "to": after[k]} for k in after if before[k] != after[k]}
        log_action(user, "update", request, changes=changed)
    return request


def cancel_request(user, request: LeaveRequest) -> LeaveRequest:
    """Cancel your own pending request, or an approved one that hasn't started. Frees the balance."""
    with transaction.atomic():
        request = _lock_request(request.pk)
        _require(
            user, permissions.CANCEL, request,
            "You can only cancel your own pending requests, or approved leave that hasn't started yet.",
        )
        previous = request.status
        request.status = LeaveRequest.Status.CANCELLED
        request.save(update_fields=["status", "updated_at"])
        log_action(user, "cancel", request, previous_status=previous, **_snapshot(request))
    return request


def approve_request(approver, request: LeaveRequest, comment: str = "") -> LeaveRequest:
    """Approve a pending request. Balance and overlap are checked again, as things may have changed."""
    with transaction.atomic():
        request = _lock_request(request.pk)
        _require(approver, permissions.DECIDE, request,
                 "You can only decide pending requests from your own team, and never your own.")
        User.objects.select_for_update().filter(pk=request.user_id).first()
        validate_request(request.user, request.leave_type, request.start_date, request.end_date,
                         exclude_request_id=request.pk, for_approval=True)
        _decide(request, approver, LeaveRequest.Status.APPROVED, comment)
        log_action(approver, "approve", request, comment=request.decision_comment, **_snapshot(request))
    return request


def reject_request(approver, request: LeaveRequest, comment: str) -> LeaveRequest:
    """Reject a pending request. A comment is required so the requester knows why."""
    comment = (comment or "").strip()
    with transaction.atomic():
        request = _lock_request(request.pk)
        _require(approver, permissions.DECIDE, request,
                 "You can only decide pending requests from your own team, and never your own.")
        if not comment:
            raise ValidationError("Add a comment explaining why you're rejecting this request.",
                                  code="comment_required")
        _decide(request, approver, LeaveRequest.Status.REJECTED, comment)
        log_action(approver, "reject", request, comment=comment, **_snapshot(request))
    return request


def _decide(request: LeaveRequest, approver, status: str, comment: str):
    request.status = status
    request.decided_by = approver
    request.decided_at = timezone.now()
    request.decision_comment = (comment or "").strip()
    request.save(update_fields=["status", "decided_by", "decided_at", "decision_comment", "updated_at"])


# ------------------------------------------------------------------------- allowances


def set_allowance(actor, user, leave_type: LeaveType, year: int, days: Decimal) -> LeaveAllowance:
    """Set or override one user's allowance for a year (admin only). Logs `set_allowance`."""
    _require(actor, permissions.MANAGE, message="Only admins can change allowances.")
    if days < 0:
        raise ValidationError("An allowance can't be negative.", code="negative_allowance")
    with transaction.atomic():
        row = LeaveAllowance.objects.select_for_update().filter(user=user, leave_type=leave_type, year=year).first()
        previous = row.days if row else None
        if row is None:
            row = LeaveAllowance.objects.create(user=user, leave_type=leave_type, year=year, days=days)
        elif row.days != days:
            row.days = days
            row.save(update_fields=["days"])
        else:
            return row
        log_action(actor, "set_allowance", row, user=user.username, leave_type=leave_type.code, year=year,
                   previous=previous, days=days)
    return row


@dataclass(frozen=True)
class NewYearPlan:
    year: int
    users: int
    leave_types: int
    to_create: int
    already_exist: int


def plan_new_year(year: int) -> NewYearPlan:
    users = User.objects.filter(is_active=True)
    types = LeaveType.objects.filter(is_active=True, default_allowance__isnull=False)
    existing = LeaveAllowance.objects.filter(year=year, user__in=users, leave_type__in=types).count()
    total = users.count() * types.count()
    return NewYearPlan(year, users.count(), types.count(), total - existing, existing)


def start_new_year(actor, year: int) -> int:
    """Create allowance rows for `year` for every active user and limited leave type that lacks one.

    Each new row copies the user's allowance from the year before (so part-time or long-service
    entitlements carry forward); without one it uses the leave type default. Unused days are NOT
    carried over (open decision). Existing rows are left alone, so running it twice is safe.
    Logs one `start_year` row.
    """
    _require(actor, permissions.MANAGE, message="Only admins can start a new leave year.")
    with transaction.atomic():
        users = list(User.objects.filter(is_active=True).values_list("pk", flat=True))
        types = list(LeaveType.objects.filter(is_active=True, default_allowance__isnull=False))
        previous = {
            (u, t): d
            for u, t, d in LeaveAllowance.objects.filter(year=year - 1).values_list("user_id", "leave_type_id", "days")
        }
        existing = set(LeaveAllowance.objects.filter(year=year).values_list("user_id", "leave_type_id"))
        rows = [
            LeaveAllowance(user_id=u, leave_type=t, year=year, days=previous.get((u, t.pk), t.default_allowance))
            for u in users
            for t in types
            if (u, t.pk) not in existing
        ]
        LeaveAllowance.objects.bulk_create(rows, ignore_conflicts=True)
        log_action(actor, "start_year", _YearEntity(year), created=len(rows), users=len(users),
                   leave_types=[t.code for t in types])
    return len(rows)


class _YearEntity:
    """Lets log_action record a year-level action (no single model row is the target)."""

    class _meta:
        label_lower = "leave.year"

    def __init__(self, year: int):
        self.pk = year
