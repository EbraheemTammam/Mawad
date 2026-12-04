"""All SQL for the transport section."""

import datetime as dt
import sqlite3

from database import connect

from .models import (
    Company,
    CompanyForm,
    Owner,
    OwnerForm,
    Partner,
    PartnerForm,
    Period,
    PeriodForm,
    Transaction,
    TransactionForm,
    Trip,
    TripForm,
    Truck,
    TruckForm,
)

ORDINALS = (
    "الأول", "الثاني", "الثالث", "الرابع", "الخامس", "السادس", "السابع", "الثامن", "التاسع", "العاشر",
    "الحادي عشر", "الثاني عشر", "الثالث عشر", "الرابع عشر", "الخامس عشر", "السادس عشر", "السابع عشر",
    "الثامن عشر", "التاسع عشر", "العشرون",
)

DEFAULT_SETTINGS = {
    "period_start_weekday": "5",  # Saturday
    "period_length_days": "7",
    "update_repo": "EbraheemTammam/Mawad",
    "update_branch": "master",
}
SETTING_LABELS = {
    "period_start_weekday": "بداية الأسبوع",
    "period_length_days": "مدة الفترة (أيام)",
    "update_repo": "مستودع التحديثات",
    "update_branch": "فرع التحديثات",
}


# --------------------------------------------------------------------------- config log


def _log(conn: sqlite3.Connection, entity: str, label: str, changes: dict[str, tuple[object, object]]) -> None:
    now = dt.datetime.now().isoformat(timespec="seconds")
    conn.executemany(
        "INSERT INTO config_log (changed_at, entity, entity_label, field, old_value, new_value) VALUES (?,?,?,?,?,?)",
        [
            (now, entity, label, name, None if old is None else str(old), None if new is None else str(new))
            for name, (old, new) in changes.items()
        ],
    )


def _diff(old: dict, new: dict) -> dict[str, tuple[object, object]]:
    return {k: (old.get(k), v) for k, v in new.items() if old.get(k) != v}


def config_log(limit: int = 200) -> list[sqlite3.Row]:
    with connect() as conn:
        return conn.execute("SELECT * FROM config_log ORDER BY id DESC LIMIT ?", (limit,)).fetchall()


# --------------------------------------------------------------------------- settings


def get_settings() -> dict[str, str]:
    with connect() as conn:
        stored = {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM app_settings")}
    return DEFAULT_SETTINGS | stored


def save_settings(values: dict[str, str], label: str = "إعدادات الفترات") -> None:
    current = get_settings()
    with connect() as conn:
        conn.executemany(
            "INSERT INTO app_settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            values.items(),
        )
        changes = {SETTING_LABELS.get(k, k): (current.get(k), v) for k, v in values.items() if current.get(k) != v}
        if changes:
            _log(conn, "settings", label, changes)


# --------------------------------------------------------------------------- master data

_TABLES = {
    "companies": (Company, "الشركة", "name"),
    "owners": (Owner, "المالك", "name"),
    "trucks": (Truck, "العربية", "plate"),
    "partners": (Partner, "الشريك", "name"),
}


def _all(table: str, active_only: bool) -> list:
    model, _, label_col = _TABLES[table]
    where = "WHERE active = 1" if active_only else ""
    with connect() as conn:
        return [model.from_row(r) for r in conn.execute(f"SELECT * FROM {table} {where} ORDER BY active DESC, {label_col}")]


def companies(active_only: bool = False) -> list[Company]:
    return _all("companies", active_only)


def get_company(id: int) -> Company | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM companies WHERE id = ?", (id,)).fetchone()
    return Company.from_row(row) if row else None


def owners(active_only: bool = False) -> list[Owner]:
    return _all("owners", active_only)


def trucks(active_only: bool = False) -> list[Truck]:
    where = "WHERE t.active = 1" if active_only else ""
    with connect() as conn:
        rows = conn.execute(
            f"SELECT t.*, COALESCE(o.name, '') AS owner_name FROM trucks t LEFT JOIN owners o ON o.id = t.owner_id "
            f"{where} ORDER BY t.active DESC, t.plate"
        )
        return [Truck.from_row(r) for r in rows]


def owner_usage() -> dict[int, dict[str, int]]:
    """Per owner: number of trucks, trips and money rows (an owner in use cannot be deleted)."""
    with connect() as conn:
        rows = conn.execute("""
            SELECT o.id,
                   (SELECT COUNT(*) FROM trucks WHERE owner_id = o.id) AS trucks,
                   (SELECT COUNT(*) FROM trips WHERE owner_id = o.id) AS trips,
                   (SELECT COUNT(*) FROM transactions WHERE owner_id = o.id) AS transactions
            FROM owners o
        """)
        return {r["id"]: {"trucks": r["trucks"], "trips": r["trips"], "transactions": r["transactions"]} for r in rows}


def delete_owner(id: int) -> bool:
    usage = owner_usage().get(id)
    if not usage or any(usage.values()):
        return False
    with connect() as conn:
        name = conn.execute("SELECT name FROM owners WHERE id = ?", (id,)).fetchone()["name"]
        conn.execute("DELETE FROM owners WHERE id = ?", (id,))
        _log(conn, "المالك", name, {"حذف": (name, None)})
    return True


def merge_owner(source_id: int, target_id: int) -> None:
    """Move every truck, trip and money row of `source` to `target`, then remove `source`."""
    if source_id == target_id:
        return
    with connect() as conn:
        names = {r["id"]: r["name"] for r in conn.execute("SELECT id, name FROM owners WHERE id IN (?, ?)", (source_id, target_id))}
        if len(names) != 2:
            raise ValueError("Unknown owner.")
        for table in ("trucks", "trips", "transactions"):
            conn.execute(f"UPDATE {table} SET owner_id = ? WHERE owner_id = ?", (target_id, source_id))
        conn.execute("DELETE FROM owners WHERE id = ?", (source_id,))
        _log(conn, "المالك", names[source_id], {"دمج في": (names[source_id], names[target_id])})


def delete_company(id: int) -> dict[str, int]:
    """Delete a company with all its periods, trips and money rows. Trucks, owners and partners are shared and stay."""
    with connect() as conn:
        company = conn.execute("SELECT name FROM companies WHERE id = ?", (id,)).fetchone()
        if not company:
            return {}
        periods_sql = "SELECT id FROM periods WHERE company_id = ?"
        counts = {
            "periods": conn.execute("SELECT COUNT(*) FROM periods WHERE company_id = ?", (id,)).fetchone()[0],
            "trips": conn.execute(f"DELETE FROM trips WHERE period_id IN ({periods_sql})", (id,)).rowcount,
            "transactions": conn.execute(f"DELETE FROM transactions WHERE period_id IN ({periods_sql})", (id,)).rowcount,
        }
        conn.execute(f"DELETE FROM period_partners WHERE period_id IN ({periods_sql})", (id,))
        conn.execute("DELETE FROM periods WHERE company_id = ?", (id,))
        conn.execute("DELETE FROM companies WHERE id = ?", (id,))
        _log(conn, "الشركة", company["name"], {
            "حذف": (f"{counts['periods']} فترة، {counts['trips']} نقلة، {counts['transactions']} حركة", None)
        })
        return counts


def company_usage() -> dict[int, dict[str, int]]:
    with connect() as conn:
        rows = conn.execute("""
            SELECT c.id,
                   (SELECT COUNT(*) FROM periods WHERE company_id = c.id) AS periods,
                   (SELECT COUNT(*) FROM trips WHERE period_id IN (SELECT id FROM periods WHERE company_id = c.id)) AS trips
            FROM companies c
        """)
        return {r["id"]: {"periods": r["periods"], "trips": r["trips"]} for r in rows}


def partners(active_only: bool = False) -> list[Partner]:
    return _all("partners", active_only)


def save_master(table: str, form: CompanyForm | OwnerForm | TruckForm | PartnerForm, id: int | None = None) -> int:
    """Insert or update a company/owner/truck/partner and record every changed field in the config log."""
    _, entity, label_col = _TABLES[table]
    data = form.model_dump(mode="json")
    data["active"] = int(data["active"])
    with connect() as conn:
        owner_names = {r["id"]: r["name"] for r in conn.execute("SELECT id, name FROM owners")}

        def readable(changes: dict) -> dict:  # log owner names, not ids
            if "owner_id" in changes:
                old, new = changes.pop("owner_id")
                changes["owner"] = (owner_names.get(old), owner_names.get(new))
            return changes

        if id is None:
            cols = ", ".join(data)
            cur = conn.execute(f"INSERT INTO {table} ({cols}) VALUES ({', '.join('?' * len(data))})", tuple(data.values()))
            _log(conn, entity, str(data[label_col]), readable({k: (None, v) for k, v in data.items()}))
            return cur.lastrowid
        old = dict(conn.execute(f"SELECT * FROM {table} WHERE id = ?", (id,)).fetchone())
        changes = _diff(old, data)
        if changes:
            conn.execute(f"UPDATE {table} SET {', '.join(f'{k} = ?' for k in data)} WHERE id = ?", (*data.values(), id))
            _log(conn, entity, str(data[label_col]), readable(changes))
        return id


# --------------------------------------------------------------------------- periods


def _with_openings(conn: sqlite3.Connection, row: sqlite3.Row) -> Period:
    period = Period.from_row(row)
    if period.fresh_start:
        period.partner_openings = {
            r["partner_id"]: r["opening"]
            for r in conn.execute("SELECT partner_id, opening FROM period_partners WHERE period_id = ?", (period.id,))
        }
    return period


def periods(company_id: int) -> list[Period]:
    with connect() as conn:
        rows = conn.execute("SELECT * FROM periods WHERE company_id = ? ORDER BY start_date, id", (company_id,)).fetchall()
        return [_with_openings(conn, r) for r in rows]


def get_period(id: int) -> Period | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM periods WHERE id = ?", (id,)).fetchone()
        return _with_openings(conn, row) if row else None


def period_shares(period_id: int) -> dict[int, float]:
    with connect() as conn:
        rows = conn.execute("SELECT partner_id, share_percent FROM period_partners WHERE period_id = ?", (period_id,))
        return {r["partner_id"]: r["share_percent"] for r in rows}


def _next_period_name(conn: sqlite3.Connection, company_id: int) -> str:
    n = conn.execute("SELECT COUNT(*) FROM periods WHERE company_id = ?", (company_id,)).fetchone()[0]
    return f"الأسبوع {ORDINALS[n]}" if n < len(ORDINALS) else f"الأسبوع {n + 1}"


def create_period(company_id: int, form: PeriodForm) -> int:
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO periods (company_id, name, start_date, end_date, notes) VALUES (?, ?, ?, ?, ?)",
            (company_id, form.name, form.start_date.isoformat(), form.end_date.isoformat(), form.notes),
        )
        # Freeze the current partner shares for this period.
        conn.execute(
            "INSERT INTO period_partners (period_id, partner_id, share_percent) "
            "SELECT ?, id, share_percent FROM partners WHERE active = 1 AND share_percent > 0",
            (cur.lastrowid,),
        )
        return cur.lastrowid


def update_period(id: int, form: PeriodForm, shares: dict[int, float], openings: dict[int, float] | None = None) -> None:
    openings = (openings or {}) if form.fresh_start else {}
    with connect() as conn:
        conn.execute(
            "UPDATE periods SET name = ?, start_date = ?, end_date = ?, notes = ?, "
            "fresh_start = ?, opening_company = ?, opening_trucks = ? WHERE id = ?",
            (form.name, form.start_date.isoformat(), form.end_date.isoformat(), form.notes, int(form.fresh_start),
             form.opening_company if form.fresh_start else 0, form.opening_trucks if form.fresh_start else 0, id),
        )
        conn.execute("DELETE FROM period_partners WHERE period_id = ?", (id,))
        conn.executemany(
            "INSERT INTO period_partners (period_id, partner_id, share_percent, opening) VALUES (?, ?, ?, ?)",
            [
                (id, pid, shares.get(pid, 0), openings.get(pid, 0))
                for pid in set(shares) | set(openings)
                if shares.get(pid, 0) > 0 or openings.get(pid, 0)
            ],
        )


def delete_period(id: int) -> bool:
    """Only empty periods can be deleted."""
    with connect() as conn:
        used = conn.execute(
            "SELECT (SELECT COUNT(*) FROM trips WHERE period_id = ?) + (SELECT COUNT(*) FROM transactions WHERE period_id = ?)",
            (id, id),
        ).fetchone()[0]
        if used:
            return False
        conn.execute("DELETE FROM periods WHERE id = ?", (id,))
        return True


def period_for_date(company_id: int, day: dt.date) -> int:
    """Find the period containing `day` (latest one wins on overlap) or create one from the settings."""
    with connect() as conn:
        row = conn.execute(
            "SELECT id FROM periods WHERE company_id = ? AND start_date <= ? AND end_date >= ? "
            "ORDER BY start_date DESC, id DESC LIMIT 1",
            (company_id, day.isoformat(), day.isoformat()),
        ).fetchone()
        if row:
            return row["id"]
        name = _next_period_name(conn, company_id)
    cfg = get_settings()
    start_wd, length = int(cfg["period_start_weekday"]), int(cfg["period_length_days"])
    start = day - dt.timedelta(days=(day.weekday() - start_wd) % 7) if length == 7 else day
    return create_period(company_id, PeriodForm(name=name, start_date=start, end_date=start + dt.timedelta(days=length - 1)))


# --------------------------------------------------------------------------- trips & transactions


def trips(period_id: int) -> list[Trip]:
    with connect() as conn:
        rows = conn.execute("SELECT * FROM trips WHERE period_id = ? ORDER BY date, id", (period_id,))
        return [Trip.from_row(r) for r in rows]


def transactions(period_id: int) -> list[Transaction]:
    with connect() as conn:
        rows = conn.execute("SELECT * FROM transactions WHERE period_id = ? ORDER BY date, id", (period_id,))
        return [Transaction.from_row(r) for r in rows]


def reprice_distance_trips(company_id: int, since: dt.date) -> int:
    """Re-price the distance-priced trucks' trips on/after `since` using the company's current formula."""
    company = get_company(company_id)
    with connect() as conn:
        count = conn.execute(
            "UPDATE trips SET unit_price = ROUND(? + (distance_km - 1) * ?, 4), truck_price = ROUND(? + (distance_km - 1) * ?, 4) "
            "WHERE distance_km > 0 AND date >= ? AND period_id IN (SELECT id FROM periods WHERE company_id = ?) "
            "AND truck_id IN (SELECT id FROM trucks WHERE distance_priced = 1)",
            (company.km_unit_base, company.km_unit_rate, company.km_truck_base, company.km_truck_rate,
             since.isoformat(), company_id),
        ).rowcount
        if count:
            _log(conn, "الشركة", company.name, {"إعادة تسعير بالمسافة": (f"من {since:%d/%m/%Y}", f"{count} نقلة")})
    return count


class MissingDistance(ValueError):
    pass


def trip_prices(company: Company, truck: Truck, distance_km: float | None) -> tuple[float, float]:
    """Default (company price, truck price) per m³: the company's distance formula for a distance-priced
    truck, otherwise the company's fixed price and the truck's own price."""
    if truck.distance_priced:
        if not distance_km:
            raise MissingDistance("هذه العربية مسعّرة بالمسافة؛ أدخل المسافة.")
        return company.distance_prices(distance_km)
    return company.unit_price, truck.truck_price


def save_trip(company_id: int, form: TripForm, id: int | None = None) -> int:
    period_id = form.period_id or period_for_date(company_id, form.date)
    with connect() as conn:
        truck = conn.execute("SELECT * FROM trucks WHERE id = ?", (form.truck_id,)).fetchone()
        if not truck:
            raise ValueError("Unknown truck.")
        if not truck["distance_priced"]:
            form.distance_km = None  # fixed-price trucks have no distance
        if form.unit_price is None or form.truck_price is None:
            company = Company.from_row(conn.execute("SELECT * FROM companies WHERE id = ?", (company_id,)).fetchone())
            unit, truck_price = trip_prices(company, Truck.from_row(truck), form.distance_km)
            form.unit_price = unit if form.unit_price is None else form.unit_price
            form.truck_price = truck_price if form.truck_price is None else form.truck_price
        # A trip keeps the owner it had when recorded; changing the truck re-reads it.
        owner_id = truck["owner_id"]
        if id is not None:
            old = conn.execute("SELECT truck_id, owner_id FROM trips WHERE id = ?", (id,)).fetchone()
            if old and old["truck_id"] == form.truck_id and old["owner_id"]:
                owner_id = old["owner_id"]
        values = (
            period_id, form.date.isoformat(), form.truck_id, owner_id, form.capacity_m3, form.trips,
            form.deduction_m3, form.distance_km, form.unit_price, form.truck_price, form.notes,
        )
        if id is None:
            conn.execute(
                "INSERT INTO trips (period_id, date, truck_id, owner_id, capacity_m3, trips, deduction_m3, distance_km, "
                "unit_price, truck_price, notes) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                values,
            )
        else:
            conn.execute(
                "UPDATE trips SET period_id=?, date=?, truck_id=?, owner_id=?, capacity_m3=?, trips=?, deduction_m3=?, "
                "distance_km=?, unit_price=?, truck_price=?, notes=? WHERE id = ?",
                (*values, id),
            )
    return period_id


def save_transaction(company_id: int, form: TransactionForm, id: int | None = None) -> int:
    period_id = form.period_id or period_for_date(company_id, form.date)
    values = (period_id, form.date.isoformat(), form.kind.value, form.amount, form.owner_id, form.partner_id, form.description)
    with connect() as conn:
        if id is None:
            conn.execute(
                "INSERT INTO transactions (period_id, date, kind, amount, owner_id, partner_id, description) VALUES (?,?,?,?,?,?,?)",
                values,
            )
        else:
            conn.execute(
                "UPDATE transactions SET period_id=?, date=?, kind=?, amount=?, owner_id=?, partner_id=?, description=? WHERE id=?",
                (*values, id),
            )
    return period_id


def delete_row(table: str, id: int) -> None:
    assert table in ("trips", "transactions")
    with connect() as conn:
        conn.execute(f"DELETE FROM {table} WHERE id = ?", (id,))
