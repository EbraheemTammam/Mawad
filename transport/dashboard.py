"""Dashboard: per-period series, chart geometry (rendered as inline SVG) and rule-based suggestions.

Pure functions over the period reports the router already builds; no I/O.
Charts are drawn server-side so the app needs no chart library (it runs offline).
"""

import json
import math
from dataclasses import dataclass, field

from templating import num

from .accounting import PeriodReport
from .models import Owner, Truck

RANGES = {"4": 4, "8": 8, "12": 12, "all": 0}
RANGE_LABELS = {"4": "آخر 4 فترات", "8": "آخر 8", "12": "آخر 12", "all": "الكل"}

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


def nice_ticks(lo: float, hi: float, count: int = 4) -> list[float]:
    """Round tick values covering [lo, hi], always including 0."""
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
    ticks: list[tuple[float, str]] = field(default_factory=list)
    xticks: list[tuple[float, str]] = field(default_factory=list)
    bars: list[dict] = field(default_factory=list)
    lines: list[dict] = field(default_factory=list)
    hits: list[dict] = field(default_factory=list)
    zero_y: float = 0
    width: int = W
    height: int = H

    @property
    def legend(self) -> bool:
        return len(self.series) > 1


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


# --------------------------------------------------------------------------- data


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


@dataclass
class OwnerVolume:
    name: str
    quantity: float
    trips: int
    amount: float
    share: float = 0  # of the total quantity


@dataclass
class Dashboard:
    reports: list[PeriodReport]           # the selected range, oldest first
    latest: PeriodReport | None
    stats: dict = field(default_factory=dict)
    charts: list[Chart] = field(default_factory=list)
    owners: list[OwnerVolume] = field(default_factory=list)
    insights: list[Insight] = field(default_factory=list)


def _short(report: PeriodReport) -> str:
    d = report.period.start_date
    return f"{d.day}/{d.month}"


def _period_net_cash(r: PeriodReport) -> float:
    return r.totals.cash_in - r.totals.cash_out


def build_dashboard(all_reports: list[PeriodReport], range_key: str, trucks: list[Truck],
                    owners: list[Owner], period_url) -> Dashboard:
    """`all_reports`: every period of one company, oldest first. `period_url(id)` links a period."""
    n = RANGES.get(range_key, 0)
    reports = all_reports[-n:] if n else list(all_reports)
    dash = Dashboard(reports=reports, latest=all_reports[-1] if all_reports else None)
    if not reports:
        return dash

    labels = [_short(r) for r in reports]
    titles = [f"{r.period.name} · {r.period.start_date:%d/%m} – {r.period.end_date:%d/%m}" for r in reports]
    fresh = ["بداية جديدة: الأرصدة بدأت من جديد" if r.period.fresh_start else "" for r in reports]
    T = [r.totals for r in reports]

    # ---- stats (range totals + latest balances)
    billed = sum(t.company_amount for t in T)
    settled = sum(t.company_payments + t.company_advances + t.company_deductions for t in T)
    quantity = sum(t.quantity for t in T)
    profit = sum(t.my_share for t in T)
    margin = sum(t.margin for t in T)
    cash_in, cash_out = sum(t.cash_in for t in T), sum(t.cash_out for t in T)
    latest = dash.latest
    dash.stats = {
        "profit": profit,
        "profit_avg": profit / len(reports),
        "margin": margin,
        "margin_per_m3": margin / quantity if quantity else 0,
        "quantity": quantity,
        "trips": sum(t.trips for t in T),
        "billed": billed,
        "collection": settled / billed * 100 if billed else 0,
        "cash_in": cash_in,
        "cash_out": cash_out,
        "cash_net": cash_in - cash_out,
        "company": latest.company.closing,
        "trucks": latest.trucks.closing,
        "periods": len(reports),
    }

    # ---- charts
    running, cumulative = 0.0, []
    for r in reports:
        running += _period_net_cash(r)
        cumulative.append(running)
    dash.charts = [
        build_chart(Chart(
            "cashflow", "التدفق النقدي", "ما دخل من الشركة مقابل ما دُفع للعربيات والشركاء، لكل فترة",
            [Series("s1", "داخل", [t.cash_in for t in T]), Series("s2", "خارج", [t.cash_out for t in T])],
            labels, titles, fresh,
        )),
        build_chart(Chart(
            "net-cash", "صافي النقدية التراكمي", "مجموع (الداخل − الخارج) من بداية المدة المختارة",
            [Series("s1", "صافي تراكمي", cumulative, kind="line")], labels, titles, fresh,
        )),
        build_chart(Chart(
            "balances", "الأرصدة المفتوحة", "المتبقي على الشركة لك، والمتبقي عليك للعربيات، في نهاية كل فترة",
            [Series("s1", "باقي على الشركة", [r.company.closing for r in reports], kind="line"),
             Series("s2", "باقي للعربيات", [r.trucks.closing for r in reports], kind="line")],
            labels, titles, fresh,
        )),
        build_chart(Chart(
            "profit", "صافي ربحي لكل فترة", "سعرنا بعد الخصومات ونصيب الشركاء",
            [Series("s1", "صافي ربحي", [t.my_share for t in T])], labels, titles, fresh,
        )),
    ]

    # ---- owner volume (range)
    truck_owner = {t.id: t.owner_id for t in trucks}
    owner_names = {o.id: o.name for o in owners}
    agg: dict[str, OwnerVolume] = {}
    for r in reports:
        for line in r.owner_lines:
            if not line.owner or not line.quantity:
                continue
            ov = agg.setdefault(line.owner.name, OwnerVolume(line.owner.name, 0, 0, 0))
            ov.quantity += line.quantity
            ov.trips += line.trips
            ov.amount += line.amount
    ranked = sorted(agg.values(), key=lambda o: o.quantity, reverse=True)
    if len(ranked) > 8:
        rest = ranked[7:]
        ranked = ranked[:7] + [OwnerVolume(f"أخرى ({len(rest)})", sum(o.quantity for o in rest),
                                           sum(o.trips for o in rest), sum(o.amount for o in rest))]
    for o in ranked:
        o.share = o.quantity / quantity * 100 if quantity else 0
    dash.owners = ranked

    dash.insights = sorted(_insights(dash, all_reports, trucks, truck_owner, owner_names, period_url), key=lambda i: i.rank)
    return dash


# --------------------------------------------------------------------------- suggestions


def _insights(dash: Dashboard, all_reports, trucks, truck_owner, owner_names, period_url) -> list[Insight]:
    out: list[Insight] = []
    s, reports, latest = dash.stats, dash.reports, dash.latest
    lt = latest.totals
    link = period_url(latest.period.id)

    # 1. How far behind is the company? (balance vs a typical week's billing)
    recent = [r.totals.company_amount for r in all_reports[-4:] if r.totals.company_amount]
    weekly = sum(recent) / len(recent) if recent else 0
    company = latest.company.closing
    if company > 0 and weekly:
        weeks = company / weekly
        if weeks >= 1.5:
            out.append(Insight("serious" if weeks >= 3 else "warning", "الشركة متأخرة في الدفع",
                               f"المتبقي على الشركة {num(round(company))} — يعادل حوالي {weeks:.1f} أسبوع من الشغل. "
                               "يُفضّل طلب دفعة قبل تراكم نقلات جديدة.", link))
        else:
            out.append(Insight("good", "تحصيل الشركة منتظم",
                               f"المتبقي على الشركة {num(round(company))} أقل من أسبوع ونصف من الشغل ({num(round(weekly))} في المتوسط)."))
    elif company < -1:
        out.append(Insight("info", "الشركة دفعت مقدّمًا",
                           f"دفعت الشركة {num(round(-company))} أكثر من قيمة الشغل المسجّل — تأكد من تسجيل كل النقلات.", link))

    # 2. Collection rate over the range
    if s["billed"]:
        rate = s["collection"]
        if rate < 90:
            out.append(Insight("warning", "نسبة التحصيل منخفضة",
                               f"تم تحصيل {rate:.0f}% فقط من قيمة الشغل في المدة المختارة "
                               f"({num(round(s['billed'] * (1 - rate / 100)))} لم يُحصّل بعد)."))

    # 3. Liquidity: what I owe trucks vs what the company owes me
    trucks_owed = latest.trucks.closing
    if trucks_owed > 0 and trucks_owed > max(company, 0):
        gap = trucks_owed - max(company, 0)
        out.append(Insight("serious", "المطلوب للعربيات أكبر من المستحق على الشركة",
                           f"عليك للعربيات {num(round(trucks_owed))} والمتبقي على الشركة {num(round(max(company, 0)))}؛ "
                           f"الفرق {num(round(gap))} ستدفعه من رصيدك إذا طُلب المستحق كله الآن.", link))

    # 4. Cash burn in the last periods
    tail = reports[-3:]
    tail_net = sum(_period_net_cash(r) for r in tail)
    if len(tail) == 3 and tail_net < 0:
        out.append(Insight("warning", "النقدية الخارجة أكبر من الداخلة",
                           f"في آخر 3 فترات خرج {num(round(-tail_net))} أكثر مما دخل. "
                           "راجع توقيت دفعات العربيات مقارنة بدفعات الشركة."))

    # 5. Profit trend: last 4 periods vs the 4 before
    if len(all_reports) >= 8:
        now = sum(r.totals.my_share for r in all_reports[-4:])
        before = sum(r.totals.my_share for r in all_reports[-8:-4])
        if before > 0:
            change = (now - before) / before * 100
            if change <= -20:
                out.append(Insight("warning", "الربح يتراجع",
                                   f"صافي ربحك في آخر 4 فترات {num(round(now))} مقابل {num(round(before))} في الأربع السابقة "
                                   f"({change:+.0f}%). راجع عدد النقلات والعربيات العاملة."))
            elif change >= 20:
                out.append(Insight("good", "الربح يتحسن",
                                   f"صافي ربحك في آخر 4 فترات {num(round(now))} مقابل {num(round(before))} في الأربع السابقة ({change:+.0f}%)."))

    # 6. Margin per m³ falling
    if lt.quantity and s["margin_per_m3"]:
        last_rate = lt.margin / lt.quantity
        if last_rate < s["margin_per_m3"] * 0.85:
            out.append(Insight("warning", "سعرنا للمتر أقل من المعتاد",
                               f"آخر فترة: {num(round(last_rate, 2))} للمتر مقابل متوسط {num(round(s['margin_per_m3'], 2))}. "
                               "راجع أسعار العربيات أو المسافات في نقلات الفترة.", link))

    # 7. Deductions eating the margin
    deductions = sum(r.totals.company_deductions for r in reports)
    if s["margin"] > 0 and deductions / s["margin"] > 0.1:
        out.append(Insight("warning", "خصومات الشركة عالية",
                           f"الخصومات {num(round(deductions))} = {deductions / s['margin'] * 100:.0f}% من سعرنا في المدة المختارة."))

    # 8. Owners: over-advanced, or owed money while idle
    over = [(l.owner.name, -l.closing) for l in latest.owner_lines if l.owner and l.closing < -1]
    if over:
        names = "، ".join(f"{n} ({num(round(v))})" for n, v in sorted(over, key=lambda x: -x[1])[:4])
        out.append(Insight("warning", "عُهد أكبر من الشغل",
                           f"أصحاب عربيات حصلوا على أكثر من قيمة شغلهم: {names}. اخصمها من الحساب القادم أو اطلب تسوية.", link))
    idle_owed = [(l.owner.name, l.closing) for l in latest.owner_lines if l.owner and l.closing > 1 and not l.trips]
    if idle_owed:
        names = "، ".join(f"{n} ({num(round(v))})" for n, v in sorted(idle_owed, key=lambda x: -x[1])[:4])
        out.append(Insight("info", "مستحقات لعربيات متوقفة",
                           f"لهم مستحقات ولم يعملوا في آخر فترة: {names}. يمكنك تسوية حساباتهم.", link))

    # 9. Idle trucks (active, no trips in the last 3 periods)
    window = all_reports[-3:]
    worked = {x.truck.id for r in window for line in r.owner_lines for x in line.trucks if x.trips}
    idle = [t for t in trucks if t.active and t.id not in worked]
    if idle and len(all_reports) >= 3:
        plates = "، ".join(t.full_plate for t in idle[:6]) + (f" و{len(idle) - 6} أخرى" if len(idle) > 6 else "")
        out.append(Insight("info", f"{len(idle)} عربية بدون شغل آخر 3 فترات",
                           f"{plates}. إذا لم تعد تعمل، اجعلها «موقوفة» من الإعدادات لتقصير قوائم الاختيار.",
                           "/transport/settings#trucks"))

    # 10. Dependence on one owner
    if dash.owners and dash.owners[0].share >= 40 and not dash.owners[0].name.startswith("أخرى"):
        top = dash.owners[0]
        out.append(Insight("info", "اعتماد كبير على مالك واحد",
                           f"{top.name} نقل {top.share:.0f}% من الكمية في المدة المختارة. "
                           "توقفه المفاجئ سيؤثر على الشغل — حاول توزيع العمل على عربيات أكثر."))

    # 11. Partner balance waiting to be paid
    for p in latest.partners:
        if p.due_now > 0 and s["profit_avg"] > 0 and p.due_now > 4 * s["profit_avg"]:
            out.append(Insight("info", f"رصيد {p.partner.name} متراكم",
                               f"مستحق له الآن {num(round(p.due_now))} — حوالي "
                               f"{p.due_now / s['profit_avg']:.0f} أضعاف متوسط ربح الفترة."))

    return out
