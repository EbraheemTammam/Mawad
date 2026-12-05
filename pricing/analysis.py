"""Analysis of past jobs: per-type summary, charts and rule-based suggestions. Pure functions."""

import datetime as dt
from dataclasses import dataclass, field

from charts import Chart, Insight, Point, Series, build_scatter
from templating import num

from .estimator import FIT_ADJUST, Effects, fit_effects
from .models import Fit, Job, Kind, Pressure


@dataclass
class KindRow:
    kind: Kind
    n: int = 0
    avg_price: float = 0
    avg_km: float = 0
    fits: dict[Fit, int] = field(default_factory=lambda: {f: 0 for f in Fit})
    last: dt.date | None = None

    def share(self, fit: Fit) -> float:
        return self.fits[fit] / self.n * 100 if self.n else 0


@dataclass
class Analysis:
    jobs: list[Job]
    effects: Effects | None
    kinds: list[KindRow]
    stats: dict = field(default_factory=dict)
    charts: list[Chart] = field(default_factory=list)
    insights: list[Insight] = field(default_factory=list)


def _tip(job: Job) -> Point:
    return Point(
        x=job.distance_km, y=job.price, key=job.kind.slot, title=f"{job.name} · {job.period}",
        rows=[("سعر المتر", num(job.price)), ("النوع", job.kind.label), ("المسافة", f"{job.distance_km:g} كم"),
              ("السولار", num(job.diesel_price)), ("الضغط", job.pressure.label), ("السعر كان", job.fit.label)],
    )


def build_analysis(jobs: list[Job], today: dt.date | None = None) -> Analysis:
    today = today or dt.date.today()
    effects = fit_effects(jobs, today)
    rows = []
    for kind in Kind:
        mine = [j for j in jobs if j.kind == kind]
        row = KindRow(kind, len(mine))
        if mine:
            row.avg_price = sum(j.price for j in mine) / len(mine)
            row.avg_km = sum(j.distance_km for j in mine) / len(mine)
            for j in mine:
                row.fits[j.fit] += 1
            row.last = max(j.start_date for j in mine)
        rows.append(row)
    a = Analysis(jobs, effects, rows)
    if not jobs:
        return a

    fair = sum(1 for j in jobs if j.fit == Fit.FAIR)
    a.stats = {
        "n": len(jobs),
        "avg_price": sum(j.price for j in jobs) / len(jobs),
        "fair_share": fair / len(jobs) * 100,
        "diesel": max(jobs, key=lambda j: (j.start_date, j.id)).diesel_price,
        "last": max(j.start_date for j in jobs),
    }

    kinds_present = [k for k in Kind if any(j.kind == k for j in jobs)]
    series = [Series(k.slot, k.label, []) for k in kinds_present]
    head = ["العمل", "النوع", "المسافة (كم)", "السولار", "الضغط", "سعر المتر", "السعر"]
    table = [[j.name, j.kind.label, f"{j.distance_km:g}", num(j.diesel_price), j.pressure.label, num(j.price), j.fit.short]
             for j in sorted(jobs, key=lambda j: j.distance_km)]

    # 1. price vs distance, with the learned trend per type at today's diesel and normal pressure
    trends = []
    if effects:
        lo, hi = min(j.distance_km for j in jobs), max(j.distance_km for j in jobs)
        for k in kinds_present:
            line = [(km, effects.predict(k, km, a.stats["diesel"], Pressure.NORMAL)) for km in (lo, hi)]
            trends.append((k.slot, line))
    a.charts.append(build_scatter(
        Chart("price-km", "سعر المتر مقابل المسافة",
              f"كل نقطة عمل سابق · الخطوط: السعر المناسب المتوقع (سولار {num(a.stats['diesel'])}، ضغط متوسط)",
              series, [], [], x_title="المسافة (كم)", table_head=head, table_rows=table),
        [_tip(j) for j in jobs], trends,
    ))
    # 2. price vs diesel
    points = []
    for j in jobs:
        p = _tip(j)
        p.x = j.diesel_price
        points.append(p)
    a.charts.append(build_scatter(
        Chart("price-diesel", "سعر المتر مقابل سعر السولار", "هل تتبع أسعارك سعر السولار؟",
              series, [], [], x_title="سعر السولار", table_head=head, table_rows=table),
        points,
    ))

    a.insights = sorted(_insights(a, today), key=lambda i: i.rank)
    return a


def _insights(a: Analysis, today: dt.date) -> list[Insight]:
    out: list[Insight] = []
    e = a.effects

    # Outcome patterns per type
    for row in a.kinds:
        if row.n >= 3 and row.share(Fit.LOW) >= 50:
            out.append(Insight("warning", f"أسعار {row.kind.label} غالبًا قليلة",
                               f"{row.fits[Fit.LOW]} من {row.n} أعمال {row.kind.label} وصفتها بأن سعرها كان قليل. "
                               f"ارفع سعرك المعتاد حوالي {FIT_ADJUST * 100:.0f}% أو استخدم «اقتراح سعر» قبل الاتفاق."))
        elif row.n >= 3 and row.share(Fit.HIGH) >= 50:
            out.append(Insight("warning", f"أسعار {row.kind.label} غالبًا عالية",
                               f"{row.fits[Fit.HIGH]} من {row.n} أعمال {row.kind.label} سعرها كان عالي؛ "
                               "قد تخسر أعمالًا بسبب السعر. جرّب سعرًا أقرب للمقترح."))
        elif row.n >= 3 and row.share(Fit.FAIR) >= 70:
            out.append(Insight("good", f"تسعير {row.kind.label} مضبوط",
                               f"{row.share(Fit.FAIR):.0f}% من أعمال {row.kind.label} سعرها كان مناسب."))

    if e and a.stats["n"] >= 4:
        # Diesel sensitivity, and how much diesel moved since the last job of each type
        if e.per_diesel > 0.5:
            out.append(Insight("info", "السولار يحرّك أسعارك",
                               f"كل جنيه زيادة في سعر السولار يقابله تقريبًا {num(round(e.per_diesel, 1))} في سعر المتر "
                               "حسب أعمالك السابقة. راجع السعر كلما تغيّر السولار."))
        elif e.per_diesel < 0.2 and len({j.diesel_price for j in a.jobs}) >= 3:
            out.append(Insight("warning", "أسعارك لا تتبع السولار",
                               "تغيّر سعر السولار بين أعمالك لكن أسعارك لم تتغير معه تقريبًا؛ "
                               "قد تكون تتحمل زيادة السولار من ربحك."))
        latest = a.stats["diesel"]
        for row in a.kinds:
            if not row.n:
                continue
            last_job = max((j for j in a.jobs if j.kind == row.kind), key=lambda j: (j.start_date, j.id))
            diff = latest - last_job.diesel_price
            if abs(diff) >= 0.5 and e.per_diesel > 0:
                out.append(Insight("info", f"السولار تغيّر منذ آخر عمل {row.kind.label}",
                                   f"آخر عمل {row.kind.label} كان على سولار {num(last_job.diesel_price)} والآن {num(latest)}؛ "
                                   f"السعر المناسب تغيّر بحوالي {num(round(diff * e.per_diesel, 1))} للمتر."))
        # Work pressure
        if e.per_pressure >= 1:
            out.append(Insight("info", "ضغط الشغل يرفع السعر",
                               f"بين ضغط منخفض وعالي يختلف السعر المناسب حوالي {num(round(2 * e.per_pressure, 1))} للمتر. "
                               "في المواسم المزدحمة سعّر أعلى، وفي الهدوء يمكنك المنافسة بسعر أقل."))
        out.append(Insight("info", "تأثير المسافة",
                           f"كل كيلو إضافي ≈ {num(round(e.per_km, 2))} في سعر المتر حسب أعمالك."))

    # Data quality
    thin = [row.kind.label for row in a.kinds if 0 < row.n < 3]
    missing = [row.kind.label for row in a.kinds if row.n == 0]
    if thin or missing:
        parts = []
        if thin:
            parts.append(f"أعمال قليلة لـ{'، '.join(thin)}")
        if missing:
            parts.append(f"لا توجد أعمال لـ{'، '.join(missing)}")
        out.append(Insight("info", "التوصيات تحتاج بيانات أكثر",
                           f"{' و'.join(parts)}. كل عمل تسجله بنتيجته (قليل/مناسب/عالي) يحسّن دقة الاقتراح."))
    if (today - a.stats["last"]).days > 180:
        out.append(Insight("warning", "آخر عمل مسجل قديم",
                           f"آخر عمل مسجل بتاريخ {a.stats['last']:%d/%m/%Y}؛ الأسعار والسولار غالبًا تغيروا منذ ذلك."))
    return out
