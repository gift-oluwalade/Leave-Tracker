from datetime import date

from django import forms
from django.utils import timezone

from apps.leave.models import LeaveType

INPUT = "input"


def year_choices():
    this_year = timezone.localdate().year
    return [(y, y) for y in range(this_year + 1, this_year - 5, -1)]


class TeamMonthFilter(forms.Form):
    year = forms.TypedChoiceField(coerce=int, choices=year_choices, widget=forms.Select(attrs={"class": INPUT}))
    leave_type = forms.ModelChoiceField(
        queryset=LeaveType.objects.all(), required=False, empty_label="All leave types",
        widget=forms.Select(attrs={"class": INPUT}),
    )


class DateRangeForm(forms.Form):
    start = forms.DateField(widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date", "class": INPUT}))
    end = forms.DateField(widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date", "class": INPUT}))

    def clean(self):
        data = super().clean()
        start, end = data.get("start"), data.get("end")
        if start and end:
            if end < start:
                raise forms.ValidationError("The end date can't be before the start date.")
            if (end - start).days > 366 * 3:
                raise forms.ValidationError("Choose a range of three years or less.")
        return data

    @classmethod
    def default(cls):
        today = timezone.localdate()
        return cls(initial={"start": date(today.year, 1, 1), "end": date(today.year, 12, 31)})
