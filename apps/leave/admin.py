from django.contrib import admin, messages
from django.core.exceptions import ValidationError

from apps.accounts.admin import AuditedAdminMixin

from . import services
from .models import LeaveAllowance, LeaveRequest, LeaveType


@admin.register(LeaveType)
class LeaveTypeAdmin(AuditedAdminMixin, admin.ModelAdmin):
    audit_action = "leave_type_change"
    list_display = ["name", "code", "default_allowance", "is_active"]
    prepopulated_fields = {"code": ["name"]}

    def has_delete_permission(self, request, obj=None):
        return False  # switch off with "is active" instead; past requests still refer to it


@admin.register(LeaveAllowance)
class LeaveAllowanceAdmin(admin.ModelAdmin):
    """Set or override a user's allowance for a year. Saves go through services.set_allowance (audited)."""

    list_display = ["user", "leave_type", "year", "days"]
    list_filter = ["year", "leave_type", "user__team"]
    list_select_related = ["user", "leave_type"]
    search_fields = ["user__username", "user__first_name", "user__last_name"]
    autocomplete_fields = ["user"]
    list_editable = ["days"]

    def get_readonly_fields(self, request, obj=None):
        return ["user", "leave_type", "year"] if obj else []

    def has_delete_permission(self, request, obj=None):
        return False

    def save_model(self, request, obj, form, change):
        try:
            row = services.set_allowance(request.user, obj.user, obj.leave_type, obj.year, obj.days)
        except ValidationError as exc:
            self.message_user(request, exc.message, messages.ERROR)
            return
        obj.pk = row.pk


@admin.register(LeaveRequest)
class LeaveRequestAdmin(admin.ModelAdmin):
    """Read-only: state changes must go through apps.leave.services so they are audited."""

    list_display = ["user", "leave_type", "start_date", "end_date", "working_days", "status", "decided_by"]
    list_filter = ["status", "leave_type", "user__team"]
    list_select_related = ["user", "leave_type", "decided_by"]
    search_fields = ["user__username", "user__first_name", "user__last_name"]
    date_hierarchy = "start_date"

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
