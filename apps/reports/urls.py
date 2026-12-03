from django.urls import path

from . import views

urlpatterns = [
    path("", views.dashboard, name="reports"),
    path("team-months.csv", views.team_month_csv, name="reports_team_month_csv"),
    path("approved-requests.csv", views.approved_requests_csv, name="reports_requests_csv"),
]
