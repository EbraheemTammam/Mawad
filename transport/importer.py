"""One-off import of the original قشطه workbook (sheet "الشركه") into the transport tables.

    uv run python -m transport.importer path/to/قشطه.xlsx [--dry-run]
    uv run python -m transport.importer --owners "path/to/نمر الجرارات وتكعبها.xlsx"

Trips are read row by row. Money movements were scattered free-form next to every week,
so they are mapped by hand below (MONEY), and the resulting company balance is reconciled
against the sheet's own "باقى على الشركه" figure for every week.
"""

import argparse
import datetime as dt
import re
import shutil
import sys
from collections import defaultdict

import openpyxl

import settings
from database import connect, init_db

from . import repository as repo
from .accounting import build_report, owner_deltas

SHEET = "الشركه"
COMPANY, UNIT_PRICE = "قشطه", 220
PARTNER, PARTNER_SHARE = "محمد", 50
SKIP_ROWS = {296, 318, 334}  # "0*****", "مكرر", "نقله غير مسجله"
WEEKDAYS = {
    "السبت": 5, "الاحد": 6, "الأحد": 6, "الاثنين": 0, "الإثنين": 0, "الثلاثاء": 1,
    "الاربع": 2, "الاربعاء": 2, "الأربعاء": 2, "الخميس": 3, "الجمعه": 4, "الجمعة": 4,
}
PLATE_ALIASES = {"2195/6291": "6291/2195", "7468/2735": "2735/7468", "7493": "7493/4931"}
EXCEL_EPOCH = dt.date(1899, 12, 30)

# Money per sheet block (1-based, in sheet order). Entries:
#   (kind, amount, plate | None, description)
# "start"/"end" pick the period's first/last day as the date.
CA, OWN, CP, CD, TP = "company_advance", "own_advance", "company_payment", "company_deduction", "truck_payment"
MONEY: dict[int, list[tuple[str, float, str | None, str]]] = {
    1: [(OWN, 20000, "1764", "عهده كاش - اتستا صيدليه")],
    2: [
        (CA, 15000, None, "بيد عاطف/سيف الاحد"),
        (CA, 10000, None, "بيد محمد/سيف الاثنين"),
        (CP, 150000, None, "واصل شركه (الأسبوع الأول والثاني)"),
        (TP, 19140, None, "خالص - جرار"),
        (TP, 15725, None, "خالص - عاطف"),
        (TP, 32059, None, "خالص - محمد"),
    ],
    3: [
        (CA, 15000, "6291/3924", "سيف/ليد احمد تمام + سيف/ليد أيمن عربيه"),
        (CA, 15000, "6132/9251", "سيف/ليد أيمن عربيه"),
        (CA, 10000, "7493/4931", "سيف/ليد أيمن عربيه"),
        (CP, 200000, None, "واصل شركه"),
    ],
    4: [
        (CA, 25000, "6132/9251", "بيد سيف لامير"),
        (CA, 25000, "9278/1588", "بيد سيف لامير"),
        (CA, 25000, "7493/4931", "بيد سيف لامير"),
        (CA, 25000, "2692/5791", "بيد سيف لامير"),
        (CA, 20000, "6291/2195", "بيد سيف لامير"),
        (CA, 10000, "6291/3924", "بيد سيف لامير"),
        (OWN, 10000, "6291/3924", "فرق عهدة العربيات عن عهدة الشركة"),
        (CP, 450000, None, "واصل شركه"),
        (TP, 450000, None, "واصل محمد"),
    ],
    5: [
        (CA, 60000, "6291/2195", "بيد المحاسب نقدى"),
        (CA, 60000, "6291/3924", "بيد سيف لامير"),
        (OWN, 50000, "6132/9251", "انستا احمد تمام"),
        (CP, 450000, None, "واصل شركه"),
        (TP, 250000, None, "واصل للعربيات"),
    ],
    6: [
        (CA, 15000, "9278/1588", "عهده الشركه"),
        (CA, 30000, None, "عهده الشركه"),
        (CP, 200000, None, "واصل شركه"),
    ],
    7: [
        (CA, 24453, "7493/4931", "عهده"),
        (CA, 60000, "6132/9251", "عهده"),
        (CA, 15547, None, "باقي العهدة"),
        (CP, 179650, None, "واصل شركه"),
        (TP, 190000, None, "واصل محمد"),
    ],
    8: [
        (CA, 30000, "6132/9251", "عهده"),
        (CA, 50000, "7493/4931", "عهده"),
        (CA, 30000, "7125/6518", "عهده"),
        (CA, 25000, "7384/2718", "عهده"),
        (CP, 225000, None, "واصل شركه 175+50"),
        (TP, 59000, None, "واصل محمد"),
    ],
    9: [
        (CA, 60000, "7493/4931", "بيد رامى لامير"),
        (CA, 60000, "9278/1588", "بيد سيف للصعيدى"),
        (OWN, 10000, "2692/5791", "تحويل بنزيمه"),
        (CP, 550000, None, "واصل شركه"),
        (TP, 530352, None, "واصل محمد خالص"),
    ],
    10: [
        (CA, 70000, "9278/1588", "بيد إبراهيم لتمام"),
        (CA, 30000, None, "بيد إبراهيم لتمام"),
        (CA, 90000, "2692/5791", "بيد سيف لامير"),
        (CP, 500000, None, "واصل شركه"),
        (TP, 503277.5, None, "واصل عربيات (من 523277.5 منها 20000 ح محمد)"),
    ],
    11: [
        (CA, 14000, "2692/5791", "عهده"),
        (CA, 66000, None, "عهده الشركه"),
        (CP, 255000, None, "واصل شركه 80*175"),
    ],
    12: [
        (CA, 50000, "7493/4931", "عهده شركه"),
        (CA, 70000, "7384/2718", "عهده شركه"),
        (OWN, 20000, "2692/5791", "عهده تمام"),
        (OWN, 15000, "3185/9125", "عهده تمام"),
        (CP, 750000, None, "واصل شركه"),
        (TP, 688950, None, "ح عربيات محمد خالص"),
    ],
    13: [
        (CA, 70000, "6291/3924", "مع سائق لودر"),
        (CA, 110000, "6132/9251", "سيف"),
        (CP, 550000, None, "واصل شركه"),
        (TP, 550000, None, "واصل محمد"),
    ],
    14: [
        (OWN, 45000, "6132/9251", "عهده تمام"),
        (CA, 20000, "6132/9251", "سيف"),
        (CP, 230000, None, "واصل شركه"),
        (TP, 210000, None, "واصل محمد"),
    ],
    15: [
        (CA, 90000, "2195/2124", "عهده"),
        (CA, 90000, "7194/2718", "عهده"),
        (CP, 730000, None, "واصل شركه"),
        (TP, 680000, None, "واصل محمد"),
    ],
    16: [
        (CA, 40000, "2195/2124", "عهده"),
        (CP, 300000, None, "واصل شركه"),
        (TP, 300000, None, "واصل محمد"),
    ],
    17: [
        (OWN, 12600, "6291/3924", "عهده تمام"),
        (CA, 10000, "2195/2124", "عهده قشطه"),
        (OWN, 10000, "2739/1927", "عهده تمام"),
        (CA, 20000, "2739/1927", "عهده قشطه"),
        (CP, 100000, None, "واصل شركه"),
        (TP, 233500, None, "واصل محمد"),
    ],
    18: [
        (CA, 30000, "3185/9125", "عهده الشركه"),
        (OWN, 20000, "2159/4538", "عهده تمام"),
        (OWN, 9000, "2938/1998", "عهده تمام"),
        (TP, 13545, "2739/1927", "اشرف — نقلة 29/10 دُفعت ضمن واصل محمد في الأسبوع العشرون"),
        (CP, 330000, None, "واصل شركه"),
        (CP, 50000, None, "واصل شركه"),
        (CP, 14000, None, "واصل شركه"),
    ],
}

# The sheet's own "باقى على الشركه" after each block (None = not stated for that block).
SHEET_COMPANY_BALANCE = {
    1: None, 2: 25043.75, 3: -19198.5, 4: 26451.5, 5: 75867, 6: 43287, 7: 64099.5, 8: 49269.5, 9: 80599,
    10: 87951.5, 11: 53219, 12: 84229, 13: 76929, 14: 86089, 15: 35409, 16: 99879, 17: 228489, 18: 6999,
}


# --------------------------------------------------------------------------- parsing


def plate(value) -> str:
    text = str(value).strip()
    return PLATE_ALIASES.get(text, text)


def date_candidates(value, previous: dt.date | None) -> list[dt.date]:
    """Excel stored many dates with day and month swapped and typed others with typos; return every reading."""
    if isinstance(value, dt.datetime):
        value = value.date()
    if isinstance(value, int | float):
        value = EXCEL_EPOCH + dt.timedelta(days=int(value))
    if isinstance(value, dt.date):
        out = [value]
        if value.day <= 12:
            out.append(dt.date(value.year, value.day, value.month))
        return out
    if isinstance(value, str):
        numbers = [int(n) for n in re.findall(r"\d+", value)]
        if not numbers:
            return []
        day = numbers[0]
        month = numbers[1] if len(numbers) > 1 and 1 <= numbers[1] <= 12 else (previous.month if previous else None)
        if month is None:
            return []
        try:
            return [dt.date(previous.year if previous else 2026, month, day)]
        except ValueError:
            return []
    return []


def resolve_date(a, b, previous: dt.date | None, warnings: list[str], row: int) -> dt.date | None:
    weekday = WEEKDAYS.get(b.strip()) if isinstance(b, str) else None
    candidates = date_candidates(a, previous)
    if weekday is not None:
        matching = [d for d in candidates if d.weekday() == weekday]
        if matching:
            return min(matching, key=lambda d: abs((d - previous).days) if previous else 0)
        if previous is None:
            raise ValueError(f"row {row}: cannot resolve date {a!r} {b!r}")
        guess = previous + dt.timedelta(days=(weekday - previous.weekday() - 1) % 7 + 1)
        warnings.append(f"صف {row}: التاريخ {a!r} لا يطابق {b} → اعتُبر {guess:%d/%m/%Y}")
        return guess
    if candidates:
        near = min(candidates, key=lambda d: abs((d - previous).days) if previous else 0)
        if previous and abs((near - previous).days) > 7:
            warnings.append(f"صف {row}: تاريخ غير متوقع {a!r} → تم تجاهله")
            return None
        return near
    return None


def parse(path: str):
    formulas = openpyxl.load_workbook(path)[SHEET]
    values = openpyxl.load_workbook(path, data_only=True)[SHEET]
    weeks, current, previous, warnings = [], None, None, []

    for r in range(1, formulas.max_row + 1):
        a = formulas[f"A{r}"].value
        if a == "التاريخ":
            title = next((formulas[f"{c}{r - 1}"].value for c in "ABC" if isinstance(formulas[f"{c}{r - 1}"].value, str)), "")
            current = {"title": " ".join(title.split()), "distance": formulas[f"G{r}"].value == "المسافه بالكيلو", "trips": []}
            weeks.append(current)
            continue
        if current is None:
            continue
        e = formulas[f"E{r}"].value
        if isinstance(e, str) and e.startswith("=SUM"):
            current = None
            continue

        v = lambda col: values[f"{col}{r}"].value  # noqa: E731
        b = v("B")
        if a is not None or isinstance(b, str):
            day = resolve_date(a, b, previous, warnings, r)
            if day:
                previous = day
        if v("C") is None or r in SKIP_ROWS:
            continue

        capacity, trips, quantity, g = float(v("D")), int(v("E")), float(v("F")), v("G")
        notes = []
        for name in (a, b):
            if isinstance(name, str) and name.strip() and name.strip() not in WEEKDAYS and not date_candidates(name, previous):
                notes.append(name.strip())
        distance, deduction = None, round(capacity * trips - quantity, 4)
        if current["distance"] and isinstance(g, int | float):
            distance = float(g)
        elif isinstance(g, str) and g.strip() and "خصم" not in g:
            notes.append(g.strip())
        elif isinstance(g, int | float) and g and not deduction:
            deduction = float(g)  # written in the deduction column but never subtracted in the sheet

        current["trips"].append({
            "row": r, "date": previous, "plate": plate(v("C")), "capacity": capacity, "trips": trips,
            "deduction": deduction, "unit_price": float(v("H")),
            "truck_price": float(v("L")), "distance": distance, "notes": " - ".join(notes),
            "sheet_margin": v("J"),
        })
    return weeks, warnings


# --------------------------------------------------------------------------- import


def run(path: str, dry_run: bool) -> None:
    weeks, warnings = parse(path)
    if len(weeks) != len(MONEY):
        sys.exit(f"Expected {len(MONEY)} week blocks, found {len(weeks)}; the money mapping no longer fits this file.")

    if not dry_run and settings.DB_PATH.exists():
        backup = settings.DB_PATH.with_name(f"{settings.DB_PATH.stem}.before-import-{dt.datetime.now():%Y%m%d-%H%M%S}.sqlite3")
        shutil.copy2(settings.DB_PATH, backup)
        print(f"Backup: {backup}")
    init_db()

    with connect() as conn:
        if conn.execute("SELECT COUNT(*) FROM companies WHERE name = ?", (COMPANY,)).fetchone()[0]:
            sys.exit(f"Company {COMPANY} already exists; refusing to import twice.")
        company_id = conn.execute("INSERT INTO companies (name, unit_price, active) VALUES (?, ?, 1)", (COMPANY, UNIT_PRICE)).lastrowid
        partner = conn.execute("SELECT id FROM partners WHERE name = ?", (PARTNER,)).fetchone()
        partner_id = partner["id"] if partner else conn.execute(
            "INSERT INTO partners (name, share_percent, active) VALUES (?, ?, 1)", (PARTNER, PARTNER_SHARE)).lastrowid

        latest: dict[str, dict] = {}
        for week in weeks:
            for t in week["trips"]:
                latest[t["plate"]] = t  # sheet order is chronological
        distances = {t["plate"]: t["distance"] for week in weeks for t in week["trips"] if t["distance"]}
        truck_ids, owner_ids = {}, {}
        for p, t in sorted(latest.items()):
            row = conn.execute("SELECT id, owner_id FROM trucks WHERE plate = ?", (p,)).fetchone()
            if row:
                truck_ids[p], owner_ids[p] = row["id"], row["owner_id"]
                continue
            # The sheet's owner names conflict, so each truck starts with its own owner (named after
            # the plate); rename or merge them in the settings.
            conn.execute("INSERT OR IGNORE INTO owners (name, notes) VALUES (?, ?)", (p, "مستورد من الشيت — غيّر الاسم أو ادمجه"))
            owner_ids[p] = conn.execute("SELECT id FROM owners WHERE name = ?", (p,)).fetchone()["id"]
            truck_ids[p] = conn.execute(
                "INSERT INTO trucks (plate, owner_id, capacity_m3, truck_price, distance_priced, active, notes) "
                "VALUES (?, ?, ?, ?, ?, 1, ?)",
                (p, owner_ids[p], t["capacity"], t["truck_price"], int(bool(distances.get(p))), "مستورد من الشيت"),
            ).lastrowid

        for index, week in enumerate(weeks, 1):
            dates = [t["date"] for t in week["trips"]]
            start, end = min(dates), max(dates)
            period_id = conn.execute(
                "INSERT INTO periods (company_id, name, start_date, end_date, notes) VALUES (?, ?, ?, ?, ?)",
                (company_id, week["title"], start.isoformat(), end.isoformat(), "مستورد من الشيت"),
            ).lastrowid
            conn.execute("INSERT INTO period_partners (period_id, partner_id, share_percent) VALUES (?, ?, ?)",
                         (period_id, partner_id, PARTNER_SHARE))
            conn.executemany(
                "INSERT INTO trips (period_id, date, truck_id, owner_id, capacity_m3, trips, deduction_m3, unit_price, truck_price, "
                "distance_km, notes) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                [
                    (period_id, t["date"].isoformat(), truck_ids[t["plate"]], owner_ids[t["plate"]], t["capacity"], t["trips"], t["deduction"],
                     t["unit_price"], t["truck_price"], t["distance"], t["notes"])
                    for t in week["trips"]
                ],
            )
            for kind, amount, p, description in MONEY[index]:
                day = start if kind in (CA, OWN) else end
                conn.execute(
                    "INSERT INTO transactions (period_id, date, kind, amount, owner_id, partner_id, description) VALUES (?,?,?,?,?,?,?)",
                    (period_id, day.isoformat(), kind, amount, owner_ids[p] if p else None,
                     partner_id if kind == TP and "محمد" in description else None, description),
                )
        if dry_run:
            conn.rollback()  # still report below from a throwaway copy
    if dry_run:
        print("Dry run: nothing was written.")
        return
    post_import_fixes(company_id)
    report(company_id, warnings, weeks)


def post_import_fixes(company_id: int) -> None:
    """Each step is idempotent, so this also runs on an already imported database (--settle-only)."""
    settle_overdue_trucks(company_id)
    apply_fresh_starts(company_id)
    distribute_truck_payments(company_id)
    mark_distance_trucks()


DISTRIBUTED_NOTE = " — موزّعة على الملاك"


def distribute_truck_payments(company_id: int) -> None:
    """The sheet paid trucks in lump sums ("واصل محمد"). Now that money is kept per truck owner, split every
    payment that has no owner across the owners still owed money at that point, in proportion to what each
    is owed (the current period's trips included). Anything beyond what is owed stays unassigned."""
    trucks = {t.id: t for t in repo.trucks()}
    balance: dict[int, float] = defaultdict(float)
    moved = 0
    for period in repo.periods(company_id):
        if period.fresh_start:
            balance = defaultdict(float)
        trips, txns = repo.trips(period.id), repo.transactions(period.id)
        lump = [x for x in txns if x.kind == TP and not x.owner_id]
        for oid, delta in owner_deltas(trips, [x for x in txns if x not in lump], trucks).items():
            if oid is not None:
                balance[oid] += delta
        for x in lump:
            owed = {oid: v for oid, v in balance.items() if v > 0.005}
            total = sum(owed.values())
            if total <= 0:
                continue
            paid = min(x.amount, total)
            shares, left = {}, round(paid, 2)
            for i, (oid, value) in enumerate(sorted(owed.items())):
                share = left if i == len(owed) - 1 else round(paid * value / total, 2)
                shares[oid], left = share, round(left - share, 2)
            with connect() as conn:
                conn.execute("DELETE FROM transactions WHERE id = ?", (x.id,))
                rows = [(oid, amount) for oid, amount in shares.items() if amount] + (
                    [(None, round(x.amount - paid, 2))] if x.amount - paid > 0.005 else [])
                conn.executemany(
                    "INSERT INTO transactions (period_id, date, kind, amount, owner_id, partner_id, description) VALUES (?,?,?,?,?,?,?)",
                    [(x.period_id, x.date.isoformat(), TP, amount, oid, x.partner_id,
                      x.description + (DISTRIBUTED_NOTE if oid else "")) for oid, amount in rows],
                )
            for oid, amount in shares.items():
                balance[oid] -= amount
            moved += 1
    if moved:
        print(f"  Split {moved} lump truck payments across owners.")


def mark_distance_trucks() -> None:
    """Trucks whose trips were priced by distance in the sheet are distance-priced trucks."""
    with connect() as conn:
        conn.execute("UPDATE trucks SET distance_priced = 1 WHERE id IN (SELECT truck_id FROM trips WHERE distance_km > 0)")


# Blocks the sheet restarts from scratch: only the balances it lists explicitly as "ح قديم" carry over.
FRESH_STARTS = {18: {"company": 228489, "trucks": 0, PARTNER: 39557.5}}


def apply_fresh_starts(company_id: int) -> None:
    periods = repo.periods(company_id)
    partners = {p.name: p.id for p in repo.partners()}
    with connect() as conn:
        for index, openings in FRESH_STARTS.items():
            period = periods[index - 1]
            conn.execute("UPDATE periods SET fresh_start = 1, opening_company = ?, opening_trucks = ? WHERE id = ?",
                         (openings["company"], openings["trucks"], period.id))
            for name, amount in openings.items():
                if name in partners:
                    conn.execute(
                        "INSERT INTO period_partners (period_id, partner_id, share_percent, opening) VALUES (?, ?, 0, ?) "
                        "ON CONFLICT(period_id, partner_id) DO UPDATE SET opening = excluded.opening",
                        (period.id, partners[name], amount),
                    )


SETTLEMENT_NOTE = "دفعة غير مسجلة في الشيت (افتراض: لا تأخير أكثر من أسبوعين)"


def settle_overdue_trucks(company_id: int, max_delay: int = 2) -> list[tuple[str, float]]:
    """The sheet misses many payments to the trucks. Assuming nothing stayed unpaid for more than
    `max_delay` weeks, add the smallest payments that make that true (payments settle the oldest
    week first). Safe to run twice: it does nothing once settlement rows exist."""
    partner = next((p for p in repo.partners() if p.name == PARTNER), None)
    with connect() as conn:
        if conn.execute(
            "SELECT 1 FROM transactions t JOIN periods p ON p.id = t.period_id WHERE p.company_id = ? AND t.description = ?",
            (company_id, SETTLEMENT_NOTE),
        ).fetchone():
            return []
    added, open_dues = [], []  # open_dues: [week index, amount still unpaid]; negative = credit
    for index, period in enumerate(repo.periods(company_id)):
        trips, txns = repo.trips(period.id), repo.transactions(period.id)
        due = sum(t.truck_amount for t in trips) - sum(
            x.amount for x in txns if x.kind == OWN or (x.kind == CA and x.owner_id))
        paid = sum(x.amount for x in txns if x.kind == TP)
        open_dues.append([index, due - paid])
        # Net credits (overpayments) against the oldest dues.
        credit = -sum(d[1] for d in open_dues if d[1] < 0)
        open_dues = [d for d in open_dues if d[1] > 0]
        for d in open_dues:
            take = min(d[1], credit)
            d[1] -= take
            credit -= take
        open_dues = [d for d in open_dues if d[1] > 0.005] + ([[index, -credit]] if credit > 0.005 else [])
        overdue = round(sum(d[1] for d in open_dues if d[1] > 0 and d[0] <= index - max_delay), 2)
        if overdue:
            open_dues = [d for d in open_dues if not (d[1] > 0 and d[0] <= index - max_delay)]
            with connect() as conn:
                conn.execute(
                    "INSERT INTO transactions (period_id, date, kind, amount, owner_id, partner_id, description) VALUES (?,?,?,?,?,?,?)",
                    (period.id, period.end_date.isoformat(), TP, overdue, None, partner.id if partner else None, SETTLEMENT_NOTE),
                )
            added.append((period.name, overdue))
    for name, amount in added:
        print(f"  + {name}: {amount:,.2f} واصل للعربيات (غير مسجل)")
    return added


# --------------------------------------------------------------------------- owners sheet

# Sheet "الشركه", left table "نمر وتكعيب جرارات تمام": B plate letters, C plate, D capacity, E owner.
# (The right-hand table lists the company's own tractors, not ours.)
OWNERS_SHEET = "الشركه"
OWNER_ALIASES = {"الجزار": "أسامة الجزار", "أ ـشرف الطمبلاوى": "أشرف الطمبلاوى"}


def read_owner_sheet(path: str) -> list[tuple[str, str, float | None, str | None]]:
    ws = openpyxl.load_workbook(path, data_only=True)[OWNERS_SHEET]
    rows = []
    for letters, plate_value, capacity, owner in ws.iter_rows(min_row=3, min_col=2, max_col=5, values_only=True):
        if plate_value is None:
            continue
        name = " ".join(str(owner).split()) if owner and str(owner).strip() else None
        letters = re.sub(r"\s*/\s*", " / ", " ".join(str(letters or "").split()))
        rows.append((plate(plate_value), letters, float(capacity) if capacity else None, OWNER_ALIASES.get(name, name)))
    return rows


def apply_owner_sheet(path: str) -> None:
    """Name owners and fill plate letters/capacities from the sheet, merging trucks that share an owner,
    and add trucks we don't have yet.

    A truck's placeholder owner (named after its plate) is renamed to the real owner, or merged into
    that owner if they already exist, so its trips and money rows move along. Re-running is harmless.
    """
    from .models import OwnerForm, TruckForm

    for plate_no, letters, capacity, name in read_owner_sheet(path):
        owners = {o.name: o for o in repo.owners()}
        truck = next((t for t in repo.trucks() if t.plate == plate_no), None)
        if truck is None:
            owner = owners.get(name or plate_no)
            owner_id = owner.id if owner else repo.save_master("owners", OwnerForm(name=name or plate_no, active=True))
            repo.save_master("trucks", TruckForm(plate=plate_no, plate_letters=letters, owner_id=owner_id, capacity_m3=capacity or 0,
                                                 truck_price=0, active=True, notes="من شيت أصحاب العربيات"))
            print(f"  + {plate_no}: new truck ({name or 'no owner'})")
            continue
        changes = {}
        if capacity and truck.capacity_m3 != capacity:
            changes["capacity_m3"] = capacity
        if letters and truck.plate_letters != letters:
            changes["plate_letters"] = letters
        if changes:
            form = TruckForm(**{**truck.model_dump(include=set(TruckForm.model_fields)), **changes})
            repo.save_master("trucks", form, truck.id)
            print(f"  ~ {plate_no}: {changes}")
        if not name or truck.owner_name == name:
            continue
        current = next(o for o in owners.values() if o.id == truck.owner_id)
        if name in owners:
            repo.merge_owner(current.id, owners[name].id)
            print(f"  = {plate_no}: {current.name} merged into {name}")
        else:
            repo.save_master("owners", OwnerForm(name=name, phone=current.phone, active=current.active), current.id)
            print(f"  ~ {plate_no}: owner {current.name} renamed to {name}")


def report(company_id: int, warnings: list[str], weeks: list[dict]) -> None:
    trucks = {t.id: t for t in repo.trucks()}
    partners = {p.id: p for p in repo.partners()}
    history = []
    print(f"\n{'week':<28}{'trips':>6}{'company (app)':>16}{'sheet':>14}{'diff':>12}")
    for index, period in enumerate(repo.periods(company_id), 1):
        history.append((period, repo.trips(period.id), repo.transactions(period.id), repo.period_shares(period.id)))
        r = build_report(period, history, trucks, partners)
        sheet = SHEET_COMPANY_BALANCE.get(index)
        diff = "" if sheet is None else f"{r.company.closing - sheet:,.2f}"
        print(f"{period.name:<28}{r.totals.trips:>6}{r.company.closing:>16,.2f}{'' if sheet is None else f'{sheet:,.2f}':>14}{diff:>12}")
    print(f"\nTrucks balance: {r.trucks.closing:,.2f}")
    for line in r.partners:
        print(f"{line.partner.name}: {line.balance.closing:,.2f}")
    print(f"My cumulative share: {r.cumulative_my_share:,.2f}")
    print(f"\nTrips imported: {sum(len(w['trips']) for w in weeks)}")
    for w in warnings:
        print("  !", w)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("xlsx", nargs="?")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--settle-only", action="store_true",
                        help="only apply the post-import fixes (missing truck payments, fresh starts, per-owner split) "
                             "to an already imported database")
    parser.add_argument("--owners", metavar="XLSX", help="apply truck owners/capacities from the owners workbook")
    args = parser.parse_args()
    if args.owners:
        backup = settings.DB_PATH.with_name(f"{settings.DB_PATH.stem}.before-owners-{dt.datetime.now():%Y%m%d-%H%M%S}.sqlite3")
        shutil.copy2(settings.DB_PATH, backup)
        print(f"Backup: {backup}")
        init_db()
        apply_owner_sheet(args.owners)
        return
    if args.settle_only:
        company = next((c for c in repo.companies() if c.name == COMPANY), None)
        if not company:
            sys.exit(f"Company {COMPANY} not found.")
        backup = settings.DB_PATH.with_name(f"{settings.DB_PATH.stem}.before-settle-{dt.datetime.now():%Y%m%d-%H%M%S}.sqlite3")
        shutil.copy2(settings.DB_PATH, backup)
        print(f"Backup: {backup}")
        init_db()  # adds new columns to an older database
        post_import_fixes(company.id)
        return
    if not args.xlsx:
        parser.error("the xlsx path is required")
    run(args.xlsx, args.dry_run)


if __name__ == "__main__":
    main()
