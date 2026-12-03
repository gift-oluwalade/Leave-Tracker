from django.conf import settings
from django.contrib.postgres.constraints import ExclusionConstraint
from django.contrib.postgres.fields import DateRangeField, RangeOperators
from django.db import models
from django.db.models import F, Func, Q, Value


class DateRange(Func):
    """SQL daterange(start, end, '[]'): an inclusive date range, for overlap checks."""

    function = "DATERANGE"
    output_field = DateRangeField()


# Validated categorical palette (colour-blind safe in this order). Leave types take slots in order.
PALETTE = [
    ("#257de0", "Blue"),
    ("#f47230", "Orange"),
    ("#00b894", "Aqua"),
    ("#f2a600", "Yellow"),
    ("#ee7fac", "Magenta"),
    ("#008a17", "Green"),
    ("#6a4ce2", "Violet"),
    ("#ec4647", "Red"),
]


class LeaveType(models.Model):
    """E.g. Annual, Sick. `default_allowance=None` means unlimited (no balance check)."""

    name = models.CharField(max_length=50, unique=True)
    code = models.SlugField(max_length=20, unique=True)
    default_allowance = models.DecimalField(
        max_digits=4,
        decimal_places=1,
        null=True,
        blank=True,
        help_text="Days per year. Leave empty for leave types with no limit.",
    )
    color = models.CharField(
        max_length=7, choices=PALETTE, default=PALETTE[0][0],
        help_text="Chart and calendar colour. Give each leave type its own; the order is colour-blind safe.",
    )
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]

    def __str__(self) -> str:
        return self.name

    @property
    def has_limit(self) -> bool:
        return self.default_allowance is not None


class LeaveAllowance(models.Model):
    """A user's entitlement for one leave type in one calendar year (overrides the default)."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="allowances")
    leave_type = models.ForeignKey(LeaveType, on_delete=models.PROTECT, related_name="allowances")
    year = models.PositiveSmallIntegerField()
    days = models.DecimalField(max_digits=4, decimal_places=1)

    class Meta:
        ordering = ["year", "leave_type__name"]
        constraints = [
            models.UniqueConstraint(fields=["user", "leave_type", "year"], name="unique_allowance_per_year"),
            models.CheckConstraint(condition=Q(days__gte=0), name="allowance_days_non_negative"),
        ]

    def __str__(self) -> str:
        return f"{self.user} · {self.leave_type} {self.year}: {self.days}"


OVERLAP_CONSTRAINT = "leave_no_overlapping_active_requests"


class LeaveRequest(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"
        CANCELLED = "cancelled", "Cancelled"

    # Statuses that use up balance and block overlapping requests.
    ACTIVE_STATUSES = (Status.PENDING, Status.APPROVED)

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="leave_requests")
    leave_type = models.ForeignKey(LeaveType, on_delete=models.PROTECT, related_name="requests")
    start_date = models.DateField()
    end_date = models.DateField()
    working_days = models.DecimalField(
        max_digits=4, decimal_places=1, help_text="Weekdays in the range, calculated on save by the service."
    )
    reason = models.TextField(blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)

    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="decided_requests",
    )
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_comment = models.TextField(blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-start_date"]
        indexes = [
            models.Index(fields=["user", "status"], name="leave_req_user_status_idx"),
            models.Index(fields=["start_date", "end_date"], name="leave_req_dates_idx"),
        ]
        constraints = [
            models.CheckConstraint(condition=Q(end_date__gte=F("start_date")), name="leave_end_after_start"),
            models.CheckConstraint(condition=Q(working_days__gt=0), name="leave_working_days_positive"),
            models.CheckConstraint(
                condition=Q(start_date__year=F("end_date__year")), name="leave_within_one_year"
            ),
            models.CheckConstraint(
                condition=~Q(decided_by=F("user")), name="leave_not_self_decided"
            ),
            # Backstop for the service-layer overlap check (catches concurrent submissions).
            ExclusionConstraint(
                name=OVERLAP_CONSTRAINT,
                expressions=[
                    (DateRange("start_date", "end_date", Value("[]")), RangeOperators.OVERLAPS),
                    ("user", RangeOperators.EQUAL),
                ],
                condition=Q(status__in=["pending", "approved"]),
            ),
        ]

    def __str__(self) -> str:
        return f"{self.user} · {self.leave_type} {self.start_date}–{self.end_date} ({self.status})"

    @property
    def year(self) -> int:
        return self.start_date.year
