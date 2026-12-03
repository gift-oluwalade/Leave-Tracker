from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST

from . import permissions, selectors, services
from .views import get_visible_request, is_htmx


def _can_approve_anyone(user) -> bool:
    return user.is_manager or user.is_admin


@login_required
def approvals(request):
    if not _can_approve_anyone(request.user):
        raise PermissionDenied
    everyone = request.user.is_admin and request.GET.get("scope") == "all"
    pending = list(selectors.pending_for_approver(request.user, everyone=everyone))
    balances = selectors.balances_for_requests(pending)
    clashes = selectors.team_clashes(pending)
    cards = [{"leave": r, "balance": balances.get(r.pk), "clashes": clashes.get(r.pk, [])} for r in pending]
    return render(request, "leave/approvals.html", {"cards": cards, "everyone": everyone})


@login_required
@require_POST
def decide(request, pk, decision):
    leave = get_visible_request(request.user, pk)
    if not permissions.can(request.user, permissions.DECIDE, leave):
        if leave.status != leave.Status.PENDING and leave.user_id != request.user.pk:
            # Someone else got there first: show the outcome instead of an error.
            if is_htmx(request):
                return render(request, "leave/_approval_decided.html", {
                    "leave": leave, "already": True,
                    "pending_approvals": selectors.pending_approval_count(request.user),
                })
            messages.info(request, f"That request was already {leave.get_status_display().lower()}.")
            return redirect("approvals")
        raise PermissionDenied("You can't decide this request.")

    comment = request.POST.get("comment", "")
    error = None
    try:
        if decision == "approve":
            leave = services.approve_request(request.user, leave, comment)
        else:
            leave = services.reject_request(request.user, leave, comment)
    except ValidationError as exc:
        error = exc.message

    if not is_htmx(request):
        if error:
            messages.error(request, error)
        else:
            messages.success(request, f"{leave.get_status_display()}: {leave.user}'s {leave.leave_type.name.lower()}.")
        return redirect("approvals")

    if error:
        # Re-render the card with the error, keeping what the manager typed.
        card = {"leave": leave,
                "balance": selectors.balances_for_requests([leave]).get(leave.pk),
                "clashes": selectors.team_clashes([leave]).get(leave.pk, [])}
        return render(request, "leave/_approval_card.html", {"card": card, "error": error, "comment": comment})
    return render(request, "leave/_approval_decided.html", {
        "leave": leave, "pending_approvals": selectors.pending_approval_count(request.user),
    })
