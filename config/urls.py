from django.conf import settings
from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.urls import include, path

from apps.accounts.views import RateLimitedLoginView
from apps.audit import views as audit_views
from apps.leave import approval_views, calendar_views, manage_views
from apps.leave import views as leave_views

urlpatterns = [
    # Employee: my leave
    path("", leave_views.home, name="home"),
    path("leave/", leave_views.my_requests, name="my_requests"),
    path("leave/request/", leave_views.request_leave, name="request_leave"),
    path("leave/request/preview/", leave_views.request_preview, name="request_preview"),
    path("leave/<int:pk>/", leave_views.request_detail, name="request_detail"),
    path("leave/<int:pk>/edit/", leave_views.edit_request, name="edit_request"),
    path("leave/<int:pk>/cancel/", leave_views.cancel_request, name="cancel_request"),
    # Manager: approvals
    path("approvals/", approval_views.approvals, name="approvals"),
    path("approvals/<int:pk>/approve/", approval_views.decide, {"decision": "approve"}, name="approve"),
    path("approvals/<int:pk>/reject/", approval_views.decide, {"decision": "reject"}, name="reject"),
    # Calendar
    path("calendar/", calendar_views.team_calendar, name="calendar"),
    # Admin
    path("reports/", include("apps.reports.urls")),
    path("manage/", manage_views.manage_home, name="manage"),
    path("manage/new-year/", manage_views.start_new_year, name="manage_new_year"),
    path("manage/audit/", audit_views.audit_log, name="audit_log"),
    path("admin/", admin.site.urls),
    # Auth
    path("login/", RateLimitedLoginView.as_view(), name="login"),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
]

if settings.DEBUG_TOOLBAR:
    urlpatterns += [path("__debug__/", include("debug_toolbar.urls"))]
