from django.contrib.auth.models import Group, Permission

from .models import User

HR_GROUP = "HR admins"
HR_APPS = ["accounts", "leave", "audit"]


def hr_group() -> Group:
    """The group that gives HR admins Django Admin access to users, teams, leave types and allowances."""
    group, created = Group.objects.get_or_create(name=HR_GROUP)
    if created or not group.permissions.exists():
        group.permissions.set(Permission.objects.filter(content_type__app_label__in=HR_APPS))
    return group


def sync_admin_access(user: User) -> None:
    """Keep Django Admin access in step with the role: admins get it, everyone else loses it."""
    group = hr_group()
    should_have = user.role == User.Role.ADMIN and user.is_active
    if should_have:
        if not user.is_staff:
            User.objects.filter(pk=user.pk).update(is_staff=True)
            user.is_staff = True
        user.groups.add(group)
    else:
        if user.is_staff and not user.is_superuser:
            User.objects.filter(pk=user.pk).update(is_staff=False)
            user.is_staff = False
        user.groups.remove(group)
