from django import forms
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.shortcuts import render

from apps.accounts.models import User
from apps.leave.manage_views import require_admin

from .models import AuditLog

INPUT = "input"


class AuditFilter(forms.Form):
    actor = forms.ModelChoiceField(
        queryset=User.objects.order_by("first_name", "last_name"), required=False, empty_label="Anyone",
        widget=forms.Select(attrs={"class": INPUT}), label="User",
    )
    action = forms.ChoiceField(
        choices=[("", "Any action")] + list(AuditLog.Action.choices), required=False,
        widget=forms.Select(attrs={"class": INPUT}),
    )
    date_from = forms.DateField(required=False, label="From",
                                widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date", "class": INPUT}))
    date_to = forms.DateField(required=False, label="To",
                              widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date", "class": INPUT}))


@login_required
def audit_log(request):
    require_admin(request.user)
    form = AuditFilter(request.GET or None)
    qs = AuditLog.objects.select_related("actor").order_by("-created_at", "-id")
    if form.is_valid():
        f = form.cleaned_data
        if f["actor"]:
            qs = qs.filter(actor=f["actor"])
        if f["action"]:
            qs = qs.filter(action=f["action"])
        if f["date_from"]:
            qs = qs.filter(created_at__date__gte=f["date_from"])
        if f["date_to"]:
            qs = qs.filter(created_at__date__lte=f["date_to"])
    page = Paginator(qs, 50).get_page(request.GET.get("page"))
    params = request.GET.copy()
    params.pop("page", None)
    context = {"form": form, "page": page, "query": params.urlencode()}
    template = "audit/_log_table.html" if request.headers.get("HX-Request") == "true" else "audit/log.html"
    return render(request, template, context)
