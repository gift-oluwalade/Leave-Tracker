from django import forms
from django.utils import timezone

from .models import LeaveType

INPUT = "input"

# Which field a service ValidationError belongs on (None = top of the form).
FIELD_FOR_ERROR = {
    "inactive_type": "leave_type",
    "end_before_start": "end_date",
    "start_in_past": "start_date",
    "spans_years": "end_date",
    "no_working_days": None,
    "overlap": None,
    "insufficient_balance": None,
}


class LeaveRequestForm(forms.Form):
    leave_type = forms.ModelChoiceField(
        queryset=LeaveType.objects.filter(is_active=True),
        empty_label="Choose a leave type",
        widget=forms.Select(attrs={"class": INPUT}),
    )
    start_date = forms.DateField(widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date", "class": INPUT}))
    end_date = forms.DateField(widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date", "class": INPUT}))
    reason = forms.CharField(
        required=False,
        max_length=500,
        widget=forms.Textarea(attrs={"rows": 3, "class": INPUT, "placeholder": "e.g. Family holiday"}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        today = timezone.localdate().isoformat()
        for name in ("start_date", "end_date"):
            self.fields[name].widget.attrs["min"] = today

    def add_service_error(self, error):
        """Attach a ValidationError from the service layer to the right field."""
        self.add_error(FIELD_FOR_ERROR.get(error.code), error.message)
