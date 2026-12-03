from decimal import Decimal

from django import template

register = template.Library()

# Status chips always pair colour with a label (and a dot), never colour alone.
STATUS_CLASSES = {
    "pending": "bg-amber-50 text-amber-800 ring-amber-600/20",
    "approved": "bg-emerald-50 text-emerald-800 ring-emerald-600/20",
    "rejected": "bg-red-50 text-red-800 ring-red-600/20",
    "cancelled": "bg-slate-100 text-slate-600 ring-slate-500/20",
}
STATUS_DOTS = {"pending": "bg-amber-500", "approved": "bg-emerald-500", "rejected": "bg-red-500",
               "cancelled": "bg-slate-400"}


@register.inclusion_tag("leave/_status.html")
def status_badge(leave):
    return {"label": leave.get_status_display(), "classes": STATUS_CLASSES.get(leave.status, ""),
            "dot": STATUS_DOTS.get(leave.status, "")}


@register.filter
def days(value) -> str:
    """5 -> '5 days', 1 -> '1 day', 2.5 -> '2.5 days'."""
    if value is None:
        return ""
    value = Decimal(value)
    text = f"{value.normalize():f}" if value == value.to_integral() else f"{value:f}"
    return f"{text} day{'' if value == 1 else 's'}"


@register.simple_tag
def daterange(start, end) -> str:
    """'3 Dec 2026', '3 – 5 Dec 2026', '30 Nov – 2 Dec 2026'."""
    if start == end:
        return f"{start.day} {start:%b %Y}"
    if (start.year, start.month) == (end.year, end.month):
        return f"{start.day} – {end.day} {end:%b %Y}"
    return f"{start.day} {start:%b} – {end.day} {end:%b %Y}"


@register.filter
def get_item(mapping, key):
    return mapping.get(key) if hasattr(mapping, "get") else None


@register.simple_tag
def meter_for(balance):
    from apps.leave.charts import balance_meter

    return balance_meter(balance)


@register.filter
def get_index(sequence, index):
    """Value at a position, formatted as a number of days."""
    from apps.leave.charts import fmt

    try:
        return fmt(sequence[index])
    except (IndexError, TypeError, ValueError):
        return ""
