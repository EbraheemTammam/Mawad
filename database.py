"""SQLite connection handling and schema."""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager

from settings import DB_PATH

# The table layout is intentionally unchanged so existing databases keep working.
SCHEMA = """
CREATE TABLE IF NOT EXISTS workdays (
    id TEXT PRIMARY KEY,
    date TEXT,
    start_time TEXT,
    end_time TEXT,
    break_hours REAL,
    work_hours REAL,
    driver_name TEXT,
    notes TEXT
)
"""


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    """Open a connection that commits on success, rolls back on error and always closes."""
    connection = sqlite3.connect(DB_PATH)
    connection.row_factory = sqlite3.Row
    try:
        with connection:
            yield connection
    finally:
        connection.close()


def init_db() -> None:
    with connect() as connection:
        connection.execute(SCHEMA)
