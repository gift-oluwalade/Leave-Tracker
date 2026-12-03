from django.contrib import admin, messages
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin

from apps.audit.services import log_action

from .models import Team, User
from .services import sync_admin_access

SECRET_FIELDS = {"password", "password1", "password2"}


class AuditedAdminMixin:
    """Every save/delete made in Django Admin writes one audit row."""

    audit_action: str

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        fields = sorted(set(form.changed_data) - SECRET_FIELDS)
        log_action(request.user, self.audit_action, obj, change="updated" if change else "created",
                   fields=fields, name=str(obj))

    def delete_model(self, request, obj):
        log_action(request.user, self.audit_action, obj, change="deleted", name=str(obj))
        super().delete_model(request, obj)

    def get_actions(self, request):
        actions = super().get_actions(request)
        actions.pop("delete_selected", None)  # bulk deletes would skip the audit log
        return actions


@admin.register(Team)
class TeamAdmin(AuditedAdminMixin, admin.ModelAdmin):
    audit_action = "team_change"
    list_display = ["name", "member_count", "created_at"]
    search_fields = ["name"]

    def get_queryset(self, request):
        from django.db.models import Count

        return super().get_queryset(request).annotate(_members=Count("members"))

    @admin.display(description="Members", ordering="_members")
    def member_count(self, obj):
        return obj._members


@admin.register(User)
class UserAdmin(AuditedAdminMixin, BaseUserAdmin):
    audit_action = "user_change"
    list_display = ["username", "get_full_name", "email", "role", "team", "manager", "is_active"]
    list_filter = ["role", "team", "is_active"]
    list_select_related = ["team", "manager"]
    search_fields = ["username", "first_name", "last_name", "email"]
    autocomplete_fields = ["manager", "team"]
    actions = ["deactivate_users"]
    fieldsets = (
        (None, {"fields": ("username", "password")}),
        ("Personal info", {"fields": ("first_name", "last_name", "email")}),
        ("Organisation", {"fields": ("role", "team", "manager")}),
        ("Status", {"fields": ("is_active", "last_login", "date_joined"),
                    "description": "Deactivate people who leave rather than deleting them, so their "
                                   "leave history and audit trail stay intact. Role 'Admin (HR)' "
                                   "grants access to this admin site automatically."}),
    )
    readonly_fields = ["last_login", "date_joined"]
    add_fieldsets = (
        (None, {"fields": ("username", "password1", "password2")}),
        ("Personal info", {"fields": ("first_name", "last_name", "email")}),
        ("Organisation", {"fields": ("role", "team", "manager")}),
    )

    def has_delete_permission(self, request, obj=None):
        return False

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        sync_admin_access(form.instance)  # after the form's own m2m save, so it isn't overwritten

    @admin.action(description="Deactivate selected users")
    def deactivate_users(self, request, queryset):
        count = 0
        for user in queryset.filter(is_active=True).exclude(pk=request.user.pk):
            user.is_active = False
            user.save(update_fields=["is_active"])
            sync_admin_access(user)
            log_action(request.user, "user_change", user, change="deactivated", fields=["is_active"],
                       name=str(user))
            count += 1
        self.message_user(request, f"Deactivated {count} user(s).", messages.SUCCESS)
