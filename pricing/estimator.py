"""Price a new job from past ones. Pure functions, no I/O.

1. Every past price is first turned into a "fair" price using its outcome: a price that turned
   out low means the fair price was higher (+FIT_ADJUST), one that turned out high means it was
   lower (−FIT_ADJUST).
2. A small ridge regression learns how fair prices move with distance, diesel, work pressure and
   job type. It is pulled toward sensible priors (and recent jobs weigh more), so a handful of
   records still gives stable, explainable effects; more records let the data speak.
3. The recommendation is a comparables estimate: every past job's fair price is shifted by those
   effects to the new job's conditions, then averaged with weights favouring the most similar and
   most recent jobs. The range comes from how much those adjusted prices disagree.
"""

import datetime as dt
import math
from dataclasses import dataclass, field

from .models import Fit, Job, Kind, Pressure

FIT_ADJUST = 0.08          # a "low"/"high" price is taken as 8% below/above the fair one
HALF_LIFE_DAYS = 365       # a job's weight halves every year
RIDGE = 1.5                # prior strength, in pseudo-jobs
PRIOR_PER_KM = 3.5         # price per m³ per extra km before the data says otherwise (the sheet's formula)
OTHER_KIND_WEIGHT = 0.35   # a job of another type still informs, but much less

KIND_ORDER = [Kind.ASPHALT, Kind.SINN, Kind.DIRT]  # asphalt is the baseline; the others get an offset


def fair_price(job: Job) -> float:
    return job.price * {Fit.LOW: 1 + FIT_ADJUST, Fit.FAIR: 1.0, Fit.HIGH: 1 - FIT_ADJUST}[job.fit]


def recency(job_date: dt.date, today: dt.date) -> float:
    return 0.5 ** (max((today - job_date).days, 0) / HALF_LIFE_DAYS)


# --------------------------------------------------------------------------- model


@dataclass
class Effects:
    """Learned effect of each factor on the fair price per m³."""

    base: float                    # asphalt, at the average distance/diesel, normal pressure
    per_km: float
    per_diesel: float              # per 1 EGP of diesel price
    per_pressure: float            # one level (low→normal or normal→high)
    kind_offset: dict[Kind, float]
    mean_km: float
    mean_diesel: float
    n: int

    def predict(self, kind: Kind, km: float, diesel: float, pressure: Pressure) -> float:
        return (self.base + self.per_km * (km - self.mean_km) + self.per_diesel * (diesel - self.mean_diesel)
                + self.per_pressure * pressure.level + self.kind_offset.get(kind, 0.0))

    def shift(self, job: Job, kind: Kind, km: float, diesel: float, pressure: Pressure) -> list[tuple[str, float]]:
        """Adjustments that move `job` to the new conditions, as (label, amount) steps."""
        steps = []
        if km != job.distance_km:
            steps.append((f"المسافة {job.distance_km:g} ← {km:g} كم", self.per_km * (km - job.distance_km)))
        if diesel != job.diesel_price:
            steps.append((f"السولار {job.diesel_price:g} ← {diesel:g}", self.per_diesel * (diesel - job.diesel_price)))
        if pressure != job.pressure:
            steps.append((f"الضغط {job.pressure.label} ← {pressure.label}", self.per_pressure * (pressure.level - job.pressure.level)))
        if kind != job.kind:
            delta = self.kind_offset.get(kind, 0.0) - self.kind_offset.get(job.kind, 0.0)
            steps.append((f"النوع {job.kind.label} ← {kind.label}", delta))
        return [(label, amount) for label, amount in steps if abs(amount) >= 0.005]


def _solve(a: list[list[float]], b: list[float]) -> list[float]:
    """Gaussian elimination with partial pivoting (the systems here are 6×6)."""
    n = len(b)
    m = [row[:] + [b[i]] for i, row in enumerate(a)]
    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(m[r][col]))
        if abs(m[pivot][col]) < 1e-12:
            continue
        m[col], m[pivot] = m[pivot], m[col]
        for r in range(n):
            if r != col and m[r][col]:
                f = m[r][col] / m[col][col]
                m[r] = [x - f * y for x, y in zip(m[r], m[col], strict=True)]
    return [m[i][n] / m[i][i] if abs(m[i][i]) > 1e-12 else 0.0 for i in range(n)]


def fit_effects(jobs: list[Job], today: dt.date | None = None) -> Effects | None:
    if not jobs:
        return None
    today = today or dt.date.today()
    w = [recency(j.start_date, today) for j in jobs]
    sw = sum(w)
    y = [fair_price(j) for j in jobs]
    scale = sum(wi * yi for wi, yi in zip(w, y, strict=True)) / sw  # work in fractions of the average price
    mean_km = sum(wi * j.distance_km for wi, j in zip(w, jobs, strict=True)) / sw
    mean_diesel = sum(wi * j.diesel_price for wi, j in zip(w, jobs, strict=True)) / sw

    def spread(values: list[float], mean: float) -> float:
        var = sum(wi * (v - mean) ** 2 for wi, v in zip(w, values, strict=True)) / sw
        return math.sqrt(var) or 1.0

    sd_km = spread([j.distance_km for j in jobs], mean_km)
    sd_diesel = spread([j.diesel_price for j in jobs], mean_diesel)
    # columns: intercept, km, diesel, pressure, sinn, dirt
    rows = [[1.0, j.distance_km - mean_km, j.diesel_price - mean_diesel, float(j.pressure.level),
             float(j.kind == Kind.SINN), float(j.kind == Kind.DIRT)] for j in jobs]
    target = [yi / scale for yi in y]
    # Penalties in standardized units (so RIDGE means "pseudo-jobs" for every factor); intercept free.
    penalty = [0.0, sd_km**2, sd_diesel**2, 0.25, 0.1, 0.1]  # type / pressure effects are a few % of the price
    prior = [0.0, PRIOR_PER_KM / scale, 0.0, 0.0, 0.0, 0.0]
    k = len(penalty)
    a = [[sum(wi * r[i] * r[j] for wi, r in zip(w, rows, strict=True)) for j in range(k)] for i in range(k)]
    b = [sum(wi * r[i] * t for wi, r, t in zip(w, rows, target, strict=True)) for i in range(k)]
    for i in range(k):
        a[i][i] += RIDGE * penalty[i]
        b[i] += RIDGE * penalty[i] * prior[i]
    beta = [v * scale for v in _solve(a, b)]
    return Effects(
        base=beta[0], per_km=beta[1], per_diesel=beta[2], per_pressure=beta[3],
        kind_offset={Kind.ASPHALT: 0.0, Kind.SINN: beta[4], Kind.DIRT: beta[5]},
        mean_km=mean_km, mean_diesel=mean_diesel, n=len(jobs),
    )


# --------------------------------------------------------------------------- recommendation


@dataclass
class Comparable:
    job: Job
    fair: float
    steps: list[tuple[str, float]]
    adjusted: float
    weight: float = 0  # share of the recommendation, 0..1


@dataclass
class Recommendation:
    price: float
    low: float
    high: float
    confidence: str          # high | medium | low
    same_kind: int
    effects: Effects
    comparables: list[Comparable]
    notes: list[str] = field(default_factory=list)

    @property
    def confidence_label(self) -> str:
        return {"high": "ثقة عالية", "medium": "ثقة متوسطة", "low": "ثقة منخفضة"}[self.confidence]


def _weighted_quantile(pairs: list[tuple[float, float]], q: float) -> float:
    pairs = sorted(pairs)
    total = sum(w for _, w in pairs)
    acc = 0.0
    for value, w in pairs:
        acc += w
        if acc >= q * total:
            return value
    return pairs[-1][0]


def _round_half(value: float) -> float:
    return round(value * 2) / 2


def recommend(jobs: list[Job], kind: Kind, km: float, diesel: float, pressure: Pressure,
              when: dt.date | None = None) -> Recommendation | None:
    when = when or dt.date.today()
    effects = fit_effects(jobs, when)
    if not effects:
        return None
    comps = []
    for j in jobs:
        steps = effects.shift(j, kind, km, diesel, pressure)
        fair = fair_price(j)
        adjusted = fair + sum(amount for _, amount in steps)
        similarity = (
            recency(j.start_date, when)
            * (1.0 if j.kind == kind else OTHER_KIND_WEIGHT)
            * math.exp(-abs(km - j.distance_km) / max(10.0, 0.3 * km))
            * math.exp(-abs(diesel - j.diesel_price) / max(0.5, 0.15 * diesel))
            * (1.0, 0.7, 0.5)[abs(pressure.level - j.pressure.level)]
        )
        comps.append(Comparable(j, fair, steps, adjusted, similarity))
    total = sum(c.weight for c in comps)
    if total <= 0:
        return None
    for c in comps:
        c.weight /= total
    price = sum(c.weight * c.adjusted for c in comps)
    n_eff = 1 / sum(c.weight**2 for c in comps)
    same_kind = sum(1 for j in jobs if j.kind == kind)

    pairs = [(c.adjusted, c.weight) for c in comps]
    low, high = _weighted_quantile(pairs, 0.2), _weighted_quantile(pairs, 0.8)
    margin = {True: 0.04, False: 0.10}[n_eff >= 3]  # never claim a tighter range than the data supports
    low, high = min(low, price * (1 - margin)), max(high, price * (1 + margin))

    confidence = "high" if n_eff >= 4 and same_kind >= 3 else "medium" if n_eff >= 2 and same_kind >= 1 else "low"
    notes = []
    if not same_kind:
        notes.append(f"لا توجد أعمال {kind.label} مسجلة؛ التقدير مبني على أنواع أخرى مع فرق النوع المتعلَّم.")
    kms = [j.distance_km for j in jobs if j.kind == kind] or [j.distance_km for j in jobs]
    if km > max(kms) * 1.2 or km < min(kms) * 0.8:
        notes.append(f"المسافة {km:g} كم خارج نطاق الأعمال المسجلة ({min(kms):g}–{max(kms):g} كم)؛ التقدير امتداد للاتجاه.")
    diesels = [j.diesel_price for j in jobs]
    if diesel > max(diesels) * 1.1 or diesel < min(diesels) * 0.9:
        notes.append(f"سعر السولار {diesel:g} خارج النطاق المسجل ({min(diesels):g}–{max(diesels):g}).")

    comps.sort(key=lambda c: c.weight, reverse=True)
    return Recommendation(
        price=_round_half(price), low=_round_half(low), high=_round_half(high), confidence=confidence,
        same_kind=same_kind, effects=effects, comparables=comps, notes=notes,
    )
