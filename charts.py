"""Chart geometry for the dashboards, rendered as inline SVG by templates/partials/charts.html.

Charts are drawn server-side so the app needs no chart library (it runs offline). Two forms:
category charts (one x slot per period: columns and/or lines) and scatter charts (numeric x).
Mark specs follow the data-viz guidelines: thin columns with a 4px rounded data end, 2px lines,
>= 8px markers with a surface ring, hairline grid, one y axis.
"""

import json
import math
from dataclasses import dataclass, field

from templating import num

# Chart frame (SVG user units; the SVG scales to its card).
W, H = 640, 250
PAD_L, PAD_R, PAD_T, PAD_B = 56, 18, 18, 30
PLOT_W, PLOT_H = W - PAD_L - PAD_R, H - PAD_T - PAD_B
BAR_MAX = 24  # px, mark spec: thin columns, never fill the band


# --------------------------------------------------------------------------- formatting


def compact(value: float) -> str:
    """Axis ticks: 0 / 500 / 50K / 1.2M."""
    a = abs(value)
    if a >= 1_000_000:
        text = f"{value / 1_000_000:.1f}".rstrip("0").rstrip(".") + "M"
    elif a >= 10_000:
        text = f"{value / 1_000:.0f}K"
    elif a >= 1_000:
        text = f"{value / 1_000:.1f}".rstrip("0").rstrip(".") + "K"
    else:
        text = f"{value:.0f}"
    return "0" if text in ("-0", "0K") else text


def nice_ticks(lo: float, hi: float, count: int = 4, include_zero: bool = True) -> list[float]:
    """Round tick values covering [lo, hi] (including 0 unless told otherwise)."""
    if include_zero:
        lo, hi = min(lo, 0.0), max(hi, 0.0)
    if hi == lo:
        hi = lo + 1
    raw = (hi - lo) / count
    mag = 10 ** math.floor(math.log10(raw))
    step = next(m * mag for m in (1, 2, 2.5, 5, 10) if m * mag >= raw)
    start = math.floor(lo / step) * step
    ticks, v = [], start
    while v < hi + step * 0.999:
        ticks.append(round(v, 6))
        v += step
    return ticks


# --------------------------------------------------------------------------- chart geometry


@dataclass
class Series:
    key: str          # css slot: "s1", "s2"
    name: str
    values: list[float]
    kind: str = "bar"  # bar | line


@dataclass
class Chart:
    id: str
    title: str
    subtitle: str
    series: list[Series]
    labels: list[str]          # x labels (short)
    titles: list[str]          # tooltip titles (long)
    notes: list[str] = field(default_factory=list)  # per-x tooltip note ("" for none)
    x_title: str = ""          # scatter: what the x axis measures
    table_head: list[str] = field(default_factory=list)   # table view; built from the series if empty
    table_rows: list[list[str]] = field(default_factory=list)
    ticks: list[tuple[float, str]] = field(default_factory=list)
    xticks: list[tuple[float, str]] = field(default_factory=list)
    bars: list[dict] = field(default_factory=list)
    lines: list[dict] = field(default_factory=list)
    hits: list[dict] = field(default_factory=list)
    points: list[dict] = field(default_factory=list)   # scatter markers (also the hover targets)
    trends: list[dict] = field(default_factory=list)   # scatter: fitted lines
    zero_y: float = 0
    width: int = W
    height: int = H

    @property
    def legend(self) -> bool:
        return len(self.series) > 1

    @property
    def scatter(self) -> bool:
        return bool(self.points)

    @property
    def table(self) -> tuple[list[str], list[list[str]]]:
        if self.table_head:
            return self.table_head, self.table_rows
        head = ["الفترة", *(s.name for s in self.series)]
        return head, [[title, *(num(s.values[i]) for s in self.series)] for i, title in enumerate(self.titles)]


def _scale(lo: float, hi: float):
    ticks = nice_ticks(lo, hi)
    t0, t1 = ticks[0], ticks[-1]
    return ticks, (lambda v: PAD_T + PLOT_H - (v - t0) / (t1 - t0) * PLOT_H)


def _column_path(x: float, w: float, y0: float, y1: float) -> str:
    """Column from baseline y0 to y1: 4px rounded data end, square at the baseline."""
    h = abs(y1 - y0)
    r = min(4, w / 2, h)
    if h < 0.5:
        return ""
    if y1 < y0:  # positive value, grows up
        return (f"M{x:.2f},{y0:.2f}V{y1 + r:.2f}Q{x:.2f},{y1:.2f} {x + r:.2f},{y1:.2f}"
                f"H{x + w - r:.2f}Q{x + w:.2f},{y1:.2f} {x + w:.2f},{y1 + r:.2f}V{y0:.2f}Z")
    return (f"M{x:.2f},{y0:.2f}V{y1 - r:.2f}Q{x:.2f},{y1:.2f} {x + r:.2f},{y1:.2f}"
            f"H{x + w - r:.2f}Q{x + w:.2f},{y1:.2f} {x + w:.2f},{y1 - r:.2f}V{y0:.2f}Z")


def build_chart(chart: Chart) -> Chart:
    n = len(chart.labels)
    values = [v for s in chart.series for v in s.values]
    ticks, y = _scale(min(values, default=0), max(values, default=0))
    chart.ticks = [(y(t), compact(t)) for t in ticks]
    chart.zero_y = y(0)
    band = PLOT_W / max(n, 1)
    cx = lambda i: PAD_L + band * (i + 0.5)  # noqa: E731

    every = max(1, math.ceil(n / 8))
    chart.xticks = [(cx(i), chart.labels[i]) for i in range(n) if i % every == 0 or i == n - 1]
    if len(chart.xticks) > 1 and chart.xticks[-1][0] - chart.xticks[-2][0] < band * every * 0.6:
        chart.xticks.pop(-2)  # keep the latest label, drop its crowded neighbour

    bar_series = [s for s in chart.series if s.kind == "bar"]
    if bar_series:
        k = len(bar_series)
        gap = 2  # surface gap between touching bars
        w = min(BAR_MAX, (band * 0.72 - gap * (k - 1)) / k)
        group = w * k + gap * (k - 1)
        for j, s in enumerate(bar_series):
            for i, v in enumerate(s.values):
                x = cx(i) - group / 2 + j * (w + gap)
                d = _column_path(x, w, chart.zero_y, y(v))
                if d:
                    chart.bars.append({"d": d, "key": s.key})

    for s in (s for s in chart.series if s.kind == "line"):
        pts = [(cx(i), y(v)) for i, v in enumerate(s.values)]
        if not pts:
            continue
        d = "M" + "L".join(f"{px:.2f},{py:.2f}" for px, py in pts)
        ex, ey = pts[-1]
        chart.lines.append({"d": d, "key": s.key, "end": (ex, ey), "label": num(round(s.values[-1]))})

    for i in range(n):
        rows = [{"name": s.name, "value": num(round(s.values[i], 2)), "key": s.key, "kind": s.kind,
                 **({"y": round(y(s.values[i]), 2)} if s.kind == "line" else {})} for s in chart.series]
        tip = {"title": chart.titles[i], "rows": rows}
        if chart.notes and chart.notes[i]:
            tip["note"] = chart.notes[i]
        chart.hits.append({"x": PAD_L + band * i, "w": band, "cx": cx(i), "tip": json.dumps(tip, ensure_ascii=False)})
    return chart



@dataclass
class Point:
    x: float
    y: float
    key: str            # series slot, e.g. "s1"
    title: str          # tooltip title
    rows: list[tuple[str, str]]  # tooltip (label, value) lines
    note: str = ""


def build_scatter(chart: Chart, points: list[Point], trends: list[tuple[str, list[tuple[float, float]]]] = ()) -> Chart:
    """Numeric x and y. `chart.series` names the slots (legend); `trends` are (key, [(x, y), ...]) lines."""
    if not points:
        return chart
    xs = [p.x for p in points]
    ys = [p.y for p in points] + [y for _, line in trends for _, y in line]
    xt = nice_ticks(min(xs), max(xs), 5, include_zero=False)
    yt = nice_ticks(min(ys), max(ys), 4, include_zero=False)
    if len(xt) < 2:
        xt = [xt[0] - 1, xt[0] + 1]
    if len(yt) < 2:
        yt = [yt[0] - 1, yt[0] + 1]
    x = lambda v: PAD_L + (v - xt[0]) / (xt[-1] - xt[0]) * PLOT_W  # noqa: E731
    y = lambda v: PAD_T + PLOT_H - (v - yt[0]) / (yt[-1] - yt[0]) * PLOT_H  # noqa: E731
    chart.ticks = [(y(t), compact(t)) for t in yt]
    chart.xticks = [(x(t), compact(t)) for t in xt]
    chart.zero_y = y(yt[0])
    for key, line in trends:
        inside = [(a, b) for a, b in line if xt[0] <= a <= xt[-1] and yt[0] <= b <= yt[-1]]
        if len(inside) >= 2:
            chart.trends.append({"key": key, "d": "M" + "L".join(f"{x(a):.2f},{y(b):.2f}" for a, b in inside)})
    for p in sorted(points, key=lambda p: p.x):
        rows = [{"name": label, "value": value, "key": p.key if i == 0 else "", "kind": "dot"} for i, (label, value) in enumerate(p.rows)]
        tip = {"title": p.title, "rows": rows}
        if p.note:
            tip["note"] = p.note
        chart.points.append({"cx": round(x(p.x), 2), "cy": round(y(p.y), 2), "key": p.key,
                             "tip": json.dumps(tip, ensure_ascii=False)})
    return chart


@dataclass
class Insight:
    level: str   # critical | serious | warning | good | info
    title: str
    detail: str
    href: str = ""

    @property
    def rank(self) -> int:
        return ["critical", "serious", "warning", "info", "good"].index(self.level)

    @property
    def icon(self) -> str:
        return {"critical": "i-alert", "serious": "i-alert", "warning": "i-alert", "good": "i-check", "info": "i-info"}[self.level]

    @property
    def label(self) -> str:
        return {"critical": "عاجل", "serious": "مهم", "warning": "انتبه", "good": "جيد", "info": "معلومة"}[self.level]
