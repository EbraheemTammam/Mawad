"""Period accounting: company, trucks, partners and cash. Pure functions, no I/O.

Rules (verified against the original Excel workbook):
- Company owes: Σ quantity × company price.  Its balance drops by payments
  received, company-funded advances and company deductions.
- Trucks are owed: Σ quantity × truck price.  Their balance drops by every
  advance an owner received (company-funded or mine) and by truck payments.
  The same balance is also kept per truck owner; whatever is not tied to an
  owner (old opening balances, unassigned payments) is shown as "unassigned".
- Margin = company amount − truck amount.  After company deductions and expenses
  it is the pool split between partners (frozen % per period); the rest is mine.
  So every partner, me included, bears expenses by their percentage.
- Balances carry forward from one period to the next, except into a period marked
  as a fresh start, which opens with its own stated balances instead.
- Money the company still owes is not profit in hand yet: every partner (me included)
  has their percentage of the company's remaining balance held back from what they can
  draw now. The hold-back is recomputed each period and never carried forward, so it
  shrinks by itself as the company pays.
"""

from collections import defaultdict
from dataclasses import dataclass, field

from .models import Owner, Partner, Period, Transaction, Trip, Truck, TxnKind as K


@dataclass
class Totals:
    """Movements inside one period."""

    trips: int = 0
    quantity: float = 0
    company_amount: float = 0
    truck_amount: float = 0
    company_payments: float = 0
    company_advances: float = 0          # all company-funded advances
    company_advances_to_trucks: float = 0
    own_advances: float = 0
    company_deductions: float = 0
    expenses: float = 0                  # paid by me for the work; shared by percentage
    truck_payments: float = 0
    partner_shares: dict[int, float] = field(default_factory=dict)
    partner_payments: dict[int, float] = field(default_factory=dict)
    partner_adjustments: dict[int, float] = field(default_factory=dict)

    @property
    def margin(self) -> float:
        return self.company_amount - self.truck_amount

    @property
    def pool(self) -> float:
        return self.margin - self.company_deductions - self.expenses

    @property
    def my_share(self) -> float:
        return self.pool - sum(self.partner_shares.values())

    # deltas carried to the next period
    @property
    def company_delta(self) -> float:
        return self.company_amount - self.company_advances - self.company_deductions - self.company_payments

    @property
    def trucks_delta(self) -> float:
        return self.truck_amount - self.company_advances_to_trucks - self.own_advances - self.truck_payments

    def partner_delta(self, pid: int) -> float:
        return (
            self.partner_shares.get(pid, 0)
            - self.partner_payments.get(pid, 0)
            + self.partner_adjustments.get(pid, 0)
        )

    @property
    def cash_in(self) -> float:
        return self.company_payments + (self.company_advances - self.company_advances_to_trucks)

    @property
    def cash_out(self) -> float:
        return self.own_advances + self.truck_payments + self.expenses + sum(self.partner_payments.values())


def period_totals(trips: list[Trip], txns: list[Transaction], shares: dict[int, float]) -> Totals:
    t = Totals()
    for trip in trips:
        t.trips += trip.trips
        t.quantity += trip.quantity
        t.company_amount += trip.company_amount
        t.truck_amount += trip.truck_amount
    for x in txns:
        match x.kind:
            case K.COMPANY_PAYMENT:
                t.company_payments += x.amount
            case K.COMPANY_ADVANCE:
                t.company_advances += x.amount
                if x.owner_id:
                    t.company_advances_to_trucks += x.amount
            case K.OWN_ADVANCE:
                t.own_advances += x.amount
            case K.COMPANY_DEDUCTION:
                t.company_deductions += x.amount
            case K.EXPENSE:
                t.expenses += x.amount
            case K.TRUCK_PAYMENT:
                t.truck_payments += x.amount
            case K.PARTNER_PAYMENT:
                t.partner_payments[x.partner_id] = t.partner_payments.get(x.partner_id, 0) + x.amount
            case K.PARTNER_ADJUSTMENT:
                t.partner_adjustments[x.partner_id] = t.partner_adjustments.get(x.partner_id, 0) + x.amount
    t.partner_shares = {pid: t.pool * pct / 100 for pid, pct in shares.items()}
    return t


@dataclass
class Balance:
    opening: float
    closing: float


@dataclass
class TruckStat:
    """One truck's work in one period; `amount` is what the truck earned, `company_amount` what it billed."""

    truck: Truck
    trips: int = 0
    quantity: float = 0
    amount: float = 0
    company_amount: float = 0
    owner: Owner | None = None
    distance_km: float = 0  # summed over trips that have one (for the average)
    distance_trips: int = 0

    @property
    def margin(self) -> float:
        return self.company_amount - self.amount

    @property
    def avg_distance(self) -> float:
        return self.distance_km / self.distance_trips if self.distance_trips else 0


@dataclass
class OwnerLine:
    """One truck owner in one period; `owner` is None for the unassigned remainder."""

    owner: Owner | None
    opening: float = 0
    trucks: list[TruckStat] = field(default_factory=list)
    trips: int = 0
    quantity: float = 0
    amount: float = 0
    advances: float = 0
    payments: float = 0

    @property
    def net(self) -> float:
        return self.amount - self.advances - self.payments

    @property
    def closing(self) -> float:
        return self.opening + self.net


def owner_deltas(trips: list[Trip], txns: list[Transaction], trucks: dict[int, Truck]) -> dict[int | None, float]:
    """Movement of each owner's balance within one period (None = not tied to an owner)."""
    out: dict[int | None, float] = defaultdict(float)
    for trip in trips:
        out[trip.owner_id or trucks[trip.truck_id].owner_id] += trip.truck_amount
    for x in txns:
        if x.kind in (K.OWN_ADVANCE, K.TRUCK_PAYMENT) or (x.kind == K.COMPANY_ADVANCE and x.owner_id):
            out[x.owner_id] -= x.amount
    return out


@dataclass
class PartnerLine:
    partner: Partner
    share_percent: float
    balance: Balance
    share: float
    payments: float
    adjustments: float
    held_back: float = 0  # share_percent of what the company still owes
    expenses: float = 0   # share_percent of the period's expenses (already taken out of `share`)

    @property
    def due_now(self) -> float:
        return self.balance.closing - self.held_back


@dataclass
class PeriodReport:
    period: Period
    totals: Totals
    company: Balance
    trucks: Balance
    partners: list[PartnerLine]
    owner_lines: list[OwnerLine]
    cumulative_my_share: float
    truck_lines: list[TruckStat] = field(default_factory=list)
    my_percent: float = 100
    my_held_back: float = 0

    @property
    def uncollected(self) -> float:
        """What the company still owes, i.e. profit not collected yet (never negative)."""
        return max(self.company.closing, 0.0)

    @property
    def my_due_now(self) -> float:
        return self.cumulative_my_share - self.my_held_back


def build_report(
    period: Period,
    history: list[tuple[Period, list[Trip], list[Transaction], dict[int, float]]],
    trucks: dict[int, Truck],
    partners: dict[int, Partner],
    owners: dict[int, Owner] | None = None,
) -> PeriodReport:
    """`history` holds every period of the company up to and including `period`, oldest first."""
    owners = owners or {}
    company = trucks_bal = mine = 0.0
    partner_bal: dict[int, float] = defaultdict(float)
    owner_bal: dict[int | None, float] = defaultdict(float)  # None: not tied to an owner
    for p, trips, txns, shares in history:
        if p.fresh_start:
            company, trucks_bal = p.opening_company, p.opening_trucks
            partner_bal = defaultdict(float, p.partner_openings)
            owner_bal = defaultdict(float, {None: p.opening_trucks})
        totals = period_totals(trips, txns, shares)
        if p.id == period.id:
            break
        company += totals.company_delta
        trucks_bal += totals.trucks_delta
        for oid, delta in owner_deltas(trips, txns, trucks).items():
            owner_bal[oid] += delta
        mine += totals.my_share - sum(totals.partner_adjustments.values())
        for pid in set(partner_bal) | set(shares) | set(totals.partner_payments) | set(totals.partner_adjustments):
            partner_bal[pid] += totals.partner_delta(pid)
    else:
        raise ValueError("period missing from history")

    # Owner lines: everyone with activity this period or a balance carried into it.
    lines: dict[int | None, OwnerLine] = {}

    def line_for(oid: int | None) -> OwnerLine:
        if oid not in lines:
            lines[oid] = OwnerLine(owners.get(oid) if oid is not None else None, opening=owner_bal.get(oid, 0))
        return lines[oid]

    for oid, value in owner_bal.items():
        if abs(value) > 0.005:
            line_for(oid)
    stats: dict[int, TruckStat] = {}
    for trip in trips:
        line = line_for(trip.owner_id or trucks[trip.truck_id].owner_id)
        line.trips += trip.trips
        line.quantity += trip.quantity
        line.amount += trip.truck_amount
        if trip.truck_id not in stats:
            stats[trip.truck_id] = TruckStat(trucks[trip.truck_id], owner=line.owner)
            line.trucks.append(stats[trip.truck_id])
        stat = stats[trip.truck_id]
        stat.trips += trip.trips
        stat.quantity += trip.quantity
        stat.amount += trip.truck_amount
        stat.company_amount += trip.company_amount
        if trip.distance_km:
            stat.distance_km += trip.distance_km
            stat.distance_trips += 1
    for x in txns:
        if x.kind == K.TRUCK_PAYMENT:
            line_for(x.owner_id).payments += x.amount
        elif x.kind == K.OWN_ADVANCE or (x.kind == K.COMPANY_ADVANCE and x.owner_id):
            line_for(x.owner_id).advances += x.amount
    # The unassigned bucket is whatever of the trucks' total is not explained by owners.
    if None in lines or abs(trucks_bal - sum(owner_bal.values())) > 0.005:
        line_for(None).opening = trucks_bal - sum(v for k, v in owner_bal.items() if k is not None)

    partner_ids = sorted(set(shares) | {pid for pid, v in partner_bal.items() if abs(v) > 0.005}
                         | set(totals.partner_payments) | set(totals.partner_adjustments))
    partner_lines = [
        PartnerLine(
            partner=partners[pid],
            share_percent=shares.get(pid, 0),
            balance=Balance(partner_bal[pid], partner_bal[pid] + totals.partner_delta(pid)),
            share=totals.partner_shares.get(pid, 0),
            expenses=totals.expenses * shares.get(pid, 0) / 100,
            payments=totals.partner_payments.get(pid, 0),
            adjustments=totals.partner_adjustments.get(pid, 0),
        )
        for pid in partner_ids
    ]
    company_closing = company + totals.company_delta
    uncollected = max(company_closing, 0.0)
    for line in partner_lines:
        line.held_back = uncollected * line.share_percent / 100
    my_percent = max(0.0, 100 - sum(shares.values()))
    return PeriodReport(
        period=period,
        totals=totals,
        company=Balance(company, company_closing),
        trucks=Balance(trucks_bal, trucks_bal + totals.trucks_delta),
        partners=partner_lines,
        owner_lines=sorted(lines.values(), key=lambda line: (line.owner is None, line.owner.name if line.owner else "")),
        cumulative_my_share=mine + totals.my_share - sum(totals.partner_adjustments.values()),
        truck_lines=sorted(stats.values(), key=lambda s: (-s.quantity, s.truck.plate)),
        my_percent=my_percent,
        my_held_back=uncollected * my_percent / 100,
    )
