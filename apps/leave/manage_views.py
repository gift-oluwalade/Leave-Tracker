from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect, render
from django.utils import timezone

from . import permissions, services


def require_admin(user):
    if not permissions.can(user, permissions.MANAGE):
        raise PermissionDenied


class NewYearForm(forms.Form):
    year = forms.IntegerField(widget=forms.NumberInput(attrs={"class": "input w-32"}))

    def clean_year(self):
        year = self.cleaned_data["year"]
        this_year = timezone.localdate().year
        if not this_year - 1 <= year <= this_year + 1:
            raise forms.ValidationError(f"Choose a year between {this_year - 1} and {this_year + 1}.")
        return year


@login_required
def manage_home(request):
    require_admin(request.user)
    return render(request, "manage/home.html")


@login_required
def start_new_year(request):
    require_admin(request.user)
    default_year = timezone.localdate().year + 1
    form = NewYearForm(request.POST or None, initial={"year": default_year})
    if request.method == "POST" and form.is_valid():
        year = form.cleaned_data["year"]
        created = services.start_new_year(request.user, year)
        messages.success(request, f"Created {created} allowance row{'s' if created != 1 else ''} for {year}."
                         if created else f"Every active user already had allowances for {year}; nothing to do.")
        return redirect("manage_new_year")
    year = form.cleaned_data["year"] if form.is_bound and form.is_valid() else default_year
    return render(request, "manage/new_year.html", {"form": form, "plan": services.plan_new_year(year)})
