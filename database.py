"""SQLite connection handling and schema."""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager

import settings

# Loader rental (equipment hire). The table layout is intentionally unchanged
# so existing databases keep working.
LOADER_SCHEMA = """
CREATE TABLE IF NOT EXISTS workdays (
    id TEXT PRIMARY KEY,
    date TEXT,
    start_time TEXT,
    end_time TEXT,
    break_hours REAL,
    work_hours REAL,
    driver_name TEXT,
    notes TEXT
);
"""

# Transport (outsourced trucks). Prices are stored on every trip so changing a
# default price later never rewrites history.
TRANSPORT_SCHEMA = """
CREATE TABLE IF NOT EXISTS companies (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    unit_price REAL NOT NULL DEFAULT 0,      -- default company price per m³
    active INTEGER NOT NULL DEFAULT 1,
    -- 'fixed': unit_price / each truck's price.  'distance': base + (km − 1) × rate.
    km_unit_base REAL NOT NULL DEFAULT 13,
    km_unit_rate REAL NOT NULL DEFAULT 3.5,
    km_truck_base REAL NOT NULL DEFAULT 12.35,
    km_truck_rate REAL NOT NULL DEFAULT 2.95
);

CREATE TABLE IF NOT EXISTS owners (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    phone TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    active INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS trucks (
    id INTEGER PRIMARY KEY,
    plate TEXT NOT NULL UNIQUE,
    plate_letters TEXT NOT NULL DEFAULT '',  -- e.g. "م أ ص"
    owner_id INTEGER REFERENCES owners(id),
    capacity_m3 REAL NOT NULL DEFAULT 0,      -- default load volume
    truck_price REAL NOT NULL DEFAULT 0,      -- default price per m³ paid to the truck
    distance_priced INTEGER NOT NULL DEFAULT 0,  -- 1: priced by the company's distance formula
    active INTEGER NOT NULL DEFAULT 1,
    notes TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS partners (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    share_percent REAL NOT NULL DEFAULT 0,    -- share of the margin
    active INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS periods (
    id INTEGER PRIMARY KEY,
    company_id INTEGER NOT NULL REFERENCES companies(id),
    name TEXT NOT NULL,
    start_date TEXT NOT NULL,
    end_date TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT '',
    -- A fresh start ignores balances carried from earlier periods and uses these instead.
    fresh_start INTEGER NOT NULL DEFAULT 0,
    opening_company REAL NOT NULL DEFAULT 0,
    opening_trucks REAL NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_periods_company ON periods(company_id, start_date);

-- Partner shares are frozen per period so changing a percentage keeps history intact.
CREATE TABLE IF NOT EXISTS period_partners (
    period_id INTEGER NOT NULL REFERENCES periods(id) ON DELETE CASCADE,
    partner_id INTEGER NOT NULL REFERENCES partners(id),
    share_percent REAL NOT NULL,
    opening REAL NOT NULL DEFAULT 0,          -- partner's opening balance when the period is a fresh start
    PRIMARY KEY (period_id, partner_id)
);

CREATE TABLE IF NOT EXISTS trips (
    id INTEGER PRIMARY KEY,
    period_id INTEGER NOT NULL REFERENCES periods(id),
    date TEXT NOT NULL,
    truck_id INTEGER NOT NULL REFERENCES trucks(id),
    capacity_m3 REAL NOT NULL,
    trips INTEGER NOT NULL,
    deduction_m3 REAL NOT NULL DEFAULT 0,
    unit_price REAL NOT NULL,                 -- company price per m³
    truck_price REAL NOT NULL,                -- truck price per m³
    distance_km REAL,                         -- distance-priced trips only
    owner_id INTEGER REFERENCES owners(id),   -- the truck's owner when the trip was made
    notes TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS ix_trips_period ON trips(period_id, date);

CREATE TABLE IF NOT EXISTS transactions (
    id INTEGER PRIMARY KEY,
    period_id INTEGER NOT NULL REFERENCES periods(id),
    date TEXT NOT NULL,
    kind TEXT NOT NULL,
    amount REAL NOT NULL,
    owner_id INTEGER REFERENCES owners(id),   -- truck owner for advances / truck payments
    partner_id INTEGER REFERENCES partners(id),
    description TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS ix_transactions_period ON transactions(period_id, date);

CREATE TABLE IF NOT EXISTS app_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS config_log (
    id INTEGER PRIMARY KEY,
    changed_at TEXT NOT NULL,
    entity TEXT NOT NULL,
    entity_label TEXT NOT NULL,
    field TEXT NOT NULL,
    old_value TEXT,
    new_value TEXT
);
"""


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    """Open a connection that commits on success, rolls back on error and always closes."""
    connection = sqlite3.connect(settings.DB_PATH)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    try:
        with connection:
            yield connection
    finally:
        connection.close()


# Past jobs, for pricing new ones. `price` is what was charged per m³ and `fit` how it
# turned out in hindsight (low / fair / high).
PRICING_SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL,                       -- asphalt | sinn | dirt
    title TEXT NOT NULL DEFAULT '',
    start_date TEXT NOT NULL,
    end_date TEXT,
    distance_km REAL NOT NULL,
    diesel_price REAL NOT NULL,
    pressure TEXT NOT NULL DEFAULT 'normal',  -- work pressure on trucks: low | normal | high
    price REAL NOT NULL,
    fit TEXT NOT NULL DEFAULT 'fair',         -- low | fair | high
    quantity_m3 REAL,
    notes TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS ix_jobs_date ON jobs(start_date);
"""


# Columns added after the first release of a table: (table, column, definition).
MIGRATIONS = [
    ("companies", "km_unit_base", "REAL NOT NULL DEFAULT 13"),
    ("companies", "km_unit_rate", "REAL NOT NULL DEFAULT 3.5"),
    ("companies", "km_truck_base", "REAL NOT NULL DEFAULT 12.35"),
    ("companies", "km_truck_rate", "REAL NOT NULL DEFAULT 2.95"),
    ("trucks", "owner_id", "INTEGER REFERENCES owners(id)"),
    ("trucks", "distance_priced", "INTEGER NOT NULL DEFAULT 0"),
    ("trucks", "plate_letters", "TEXT NOT NULL DEFAULT ''"),
    ("trips", "owner_id", "INTEGER REFERENCES owners(id)"),
    ("periods", "fresh_start", "INTEGER NOT NULL DEFAULT 0"),
    ("periods", "opening_company", "REAL NOT NULL DEFAULT 0"),
    ("periods", "opening_trucks", "REAL NOT NULL DEFAULT 0"),
    ("period_partners", "opening", "REAL NOT NULL DEFAULT 0"),
]


def init_db() -> None:
    with connect() as connection:
        connection.executescript(LOADER_SCHEMA + TRANSPORT_SCHEMA + PRICING_SCHEMA)
        for table, column, definition in MIGRATIONS:
            columns = {row["name"] for row in connection.execute(f"PRAGMA table_info({table})")}
            if column not in columns:
                connection.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
        _migrate_owners(connection)
        _migrate_pricing(connection)
        connection.execute("CREATE INDEX IF NOT EXISTS ix_trips_owner ON trips(owner_id)")
        connection.execute("CREATE INDEX IF NOT EXISTS ix_transactions_owner ON transactions(owner_id)")


def _columns(connection: sqlite3.Connection, table: str) -> set[str]:
    return {row["name"] for row in connection.execute(f"PRAGMA table_info({table})")}


def _migrate_pricing(connection: sqlite3.Connection) -> None:
    """Pricing used to be a company mode plus a default distance per truck; it is now a per-truck flag."""
    if "default_distance_km" in _columns(connection, "trucks"):
        connection.execute("""
            UPDATE trucks SET distance_priced = 1
            WHERE default_distance_km > 0 OR id IN (SELECT truck_id FROM trips WHERE distance_km > 0)
        """)
        connection.execute("ALTER TABLE trucks DROP COLUMN default_distance_km")
    if "pricing" in _columns(connection, "companies"):
        connection.execute("ALTER TABLE companies DROP COLUMN pricing")


def _migrate_owners(connection: sqlite3.Connection) -> None:
    """Trucks used to carry a free-text owner and money rows a truck; both now point at an owner."""
    if "owner" in _columns(connection, "trucks"):
        for truck in connection.execute("SELECT id, plate, owner FROM trucks WHERE owner_id IS NULL").fetchall():
            name = (truck["owner"] or "").strip() or truck["plate"]
            connection.execute("INSERT OR IGNORE INTO owners (name) VALUES (?)", (name,))
            owner_id = connection.execute("SELECT id FROM owners WHERE name = ?", (name,)).fetchone()["id"]
            connection.execute("UPDATE trucks SET owner_id = ? WHERE id = ?", (owner_id, truck["id"]))
        connection.execute("ALTER TABLE trucks DROP COLUMN owner")
    connection.execute(
        "UPDATE trips SET owner_id = (SELECT owner_id FROM trucks WHERE trucks.id = trips.truck_id) WHERE owner_id IS NULL"
    )
    if "truck_id" in _columns(connection, "transactions"):
        # Rebuild without truck_id (a foreign-key column cannot simply be dropped).
        connection.executescript("""
            CREATE TABLE transactions_new (
                id INTEGER PRIMARY KEY,
                period_id INTEGER NOT NULL REFERENCES periods(id),
                date TEXT NOT NULL,
                kind TEXT NOT NULL,
                amount REAL NOT NULL,
                owner_id INTEGER REFERENCES owners(id),
                partner_id INTEGER REFERENCES partners(id),
                description TEXT NOT NULL DEFAULT ''
            );
            INSERT INTO transactions_new (id, period_id, date, kind, amount, owner_id, partner_id, description)
                SELECT t.id, t.period_id, t.date, t.kind, t.amount,
                       (SELECT owner_id FROM trucks WHERE trucks.id = t.truck_id), t.partner_id, t.description
                FROM transactions t;
            DROP TABLE transactions;
            ALTER TABLE transactions_new RENAME TO transactions;
            CREATE INDEX IF NOT EXISTS ix_transactions_period ON transactions(period_id, date);
        """)
