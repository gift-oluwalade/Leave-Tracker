from .selectors import pending_approval_count


def nav(request):
    """Pending-approval count for the nav badge (one query, managers and admins only)."""
    user = getattr(request, "user", None)
    if user and user.is_authenticated and (user.is_manager or user.is_admin):
        return {"pending_approvals": pending_approval_count(user)}
    return {}
