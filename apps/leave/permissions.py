"""Single place that answers "may this user do this?". Services call `can()` before changing data."""

from django.utils import timezone

from .models import LeaveRequest

SUBMIT = "submit"
VIEW = "view"
EDIT = "edit"
CANCEL = "cancel"
DECIDE = "decide"  # approve or reject
VIEW_REPORTS = "view_reports"
MANAGE = "manage"  # users, teams, leave types, allowances


def can(user, action: str, obj: LeaveRequest | None = None) -> bool:
    if not user or not user.is_authenticated or not user.is_active:
        return False

    if action == SUBMIT:
        return True
    if action in (VIEW_REPORTS, MANAGE):
        return user.is_admin

    if obj is None:
        raise ValueError(f"Action {action!r} needs a leave request.")

    is_owner = obj.user_id == user.pk
    is_their_manager = obj.user.manager_id == user.pk

    if action == VIEW:
        return is_owner or is_their_manager or user.is_admin
    if action == EDIT:
        return is_owner and obj.status == LeaveRequest.Status.PENDING
    if action == CANCEL:
        # Owners may cancel pending requests, or approved ones that haven't started yet.
        if not is_owner:
            return False
        if obj.status == LeaveRequest.Status.PENDING:
            return True
        return obj.status == LeaveRequest.Status.APPROVED and obj.start_date > timezone.localdate()
    if action == DECIDE:
        # Nobody approves their own leave, admins included. Admins may decide anyone else's.
        if is_owner or obj.status != LeaveRequest.Status.PENDING:
            return False
        return is_their_manager or user.is_admin

    raise ValueError(f"Unknown action: {action!r}")
