"""
Turn numbers into chart shapes the templates draw with plain HTML/CSS (no chart library).

Specs follow the data-viz method: bars <= 24px thick with a 4px rounded data end, a 2px surface gap
between stacked segments, clean axis ticks, one legend for 2+ series, selective direct labels, and
every chart paired with a table view. Colours come from the validated palette.
"""

import math
from dataclasses import dataclass, field
from decimal import Decimal

MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

ACCENT = "#257de0"        # categorical slot 1 / sequential 450
ACCENT_LIGHT = "#9dc8f7"  # same hue, step 200: "not confirmed yet"
TRACK = "#cce3fd"         # meter track: lighter step of the fill's ramp
WARNING = "#fbb315"
CRITICAL = "#dc3c3d"


def nice_step(max_value: float, target_ticks: int = 4) -> float:
    """A 1/2/5 x 10^n step so the axis has about `target_ticks` clean ticks."""
    if max_value <= 0:
        return 1
    raw = max_value / target_ticks
    magnitude = 10 ** math.floor(math.log10(raw))
    for m in (1, 2, 5, 10):
        if raw <= m * magnitude:
            return max(m * magnitude, 1)
    return 10 * magnitude


def fmt(value) -> str:
    value = float(value)
    return f"{value:,.0f}" if value == int(value) else f"{value:,.1f}"


# ------------------------------------------------------------------------ columns


@dataclass
class Series:
    key: str
    name: str
    color: str
    values: list


@dataclass
class Column:
    label: str
    total: float
    segments: list  # dicts: name, color, value, pct (of axis height), text
    show_label: bool = False

    @property
    def text(self) -> str:
        return fmt(self.total)

    @property
    def pct(self) -> float:
        return sum(seg["pct"] for seg in self.segments)


@dataclass
class ColumnChart:
    series: list
    columns: list
    ticks: list  # dicts: value, pct
    axis_max: float

    @property
    def has_data(self) -> bool:
        return any(c.total for c in self.columns)

    @property
    def table_rows(self):
        return [(c.label, [fmt(s.values[i]) for s in self.series], fmt(c.total)) for i, c in enumerate(self.columns)]


def column_chart(labels: list[str], series: list[Series]) -> ColumnChart:
    totals = [sum(float(s.values[i]) for s in series) for i in range(len(labels))]
    step = nice_step(max(totals, default=0))
    axis_max = step * max(1, math.ceil(max(totals, default=0) / step))
    peak = max(totals, default=0)
    columns = []
    for i, label in enumerate(labels):
        segments = [
            {"name": s.name, "color": s.color, "value": float(s.values[i]),
             "pct": float(s.values[i]) / axis_max * 100, "text": fmt(s.values[i])}
            for s in series if float(s.values[i]) > 0
        ]
        # Label selectively: only the peak column carries its value on the cap.
        columns.append(Column(label, totals[i], segments, show_label=peak > 0 and totals[i] == peak))
    ticks = [{"value": fmt(v), "pct": v / axis_max * 100}
             for v in (step * k for k in range(int(axis_max / step) + 1))]
    return ColumnChart(series, columns, ticks, axis_max)


# --------------------------------------------------------------------- ranked bars


def ranked_bars(items: list[tuple[str, float]]) -> list[dict]:
    """Horizontal bars, largest first, one hue. Each bar's value sits at its tip."""
    items = sorted(items, key=lambda x: (-float(x[1]), x[0]))
    peak = max((float(v) for _, v in items), default=0) or 1
    return [{"label": label, "value": float(v), "text": fmt(v), "pct": float(v) / peak * 100} for label, v in items]


# ------------------------------------------------------------------ segmented bar


def segmented(parts: list[tuple[str, str, float]]) -> dict:
    """One whole split into <= 6 parts: tall segmented bar. A part too narrow for its label prints none."""
    total = sum(float(v) for _, _, v in parts)
    blocks = []
    for name, color, value in parts:
        value = float(value)
        if value <= 0:
            continue
        share = value / total * 100 if total else 0
        dark_text = color in ("#f2a600",)  # yellow takes near-black text
        blocks.append({"name": name, "color": color, "value": fmt(value), "share": f"{share:.0f}%",
                       "pct": share, "show_label": share >= 9, "dark_text": dark_text})
    return {"total": fmt(total), "blocks": blocks, "legend": [(n, c, fmt(v)) for n, c, v in parts]}


# ------------------------------------------------------------------------- meters


@dataclass
class Meter:
    used_pct: float
    pending_pct: float
    fill: str
    state: str  # "ok" | "low" | "none"


def balance_meter(balance) -> Meter | None:
    """Used share of an allowance. The fill carries severity; the track is a lighter step of the same ramp."""
    if balance.allowance is None or balance.allowance <= 0:
        return None
    allowance = float(balance.allowance)
    approved_pct = min(float(balance.approved) / allowance * 100, 100)
    pending_pct = min(float(balance.pending) / allowance * 100, 100 - approved_pct)
    remaining = float(balance.remaining)
    if remaining <= 0:
        state, fill = "none", CRITICAL
    elif remaining / allowance <= 0.2:
        state, fill = "low", WARNING
    else:
        state, fill = "ok", ACCENT
    return Meter(approved_pct, pending_pct, fill, state)
