"""All SQL for the ``workdays`` table lives here."""

import datetime as dt
from uuid import UUID

from database import connect

from .schemas import WorkDay, WorkDayFilter

COLUMNS = ("id", "date", "start_time", "end_time", "break_hours", "work_hours", "driver_name", "notes")


def list_workdays(filters: WorkDayFilter) -> list[WorkDay]:
    # Dates are stored as ISO strings ("2025-03-18T00:00:00+00:00"), so plain
    # string comparison against "YYYY-MM-DD" bounds gives correct day ranges.
    clauses = ["date >= ?"]
    params: list[str] = [filters.effective_start_date.isoformat()]
    if filters.end_date:
        clauses.append("date < ?")
        params.append((filters.end_date + dt.timedelta(days=1)).isoformat())
    if filters.driver_name:
        clauses.append("driver_name LIKE ?")
        params.append(f"%{filters.driver_name}%")

    query = f"SELECT * FROM workdays WHERE {' AND '.join(clauses)} ORDER BY date, start_time"
    with connect() as connection:
        return [WorkDay.from_row(row) for row in connection.execute(query, params)]


def list_driver_names() -> list[str]:
    with connect() as connection:
        rows = connection.execute(
            "SELECT DISTINCT driver_name FROM workdays WHERE driver_name <> '' ORDER BY driver_name"
        )
        return [row["driver_name"] for row in rows]


def insert(workday: WorkDay) -> None:
    placeholders = ", ".join(f":{c}" for c in COLUMNS)
    with connect() as connection:
        connection.execute(f"INSERT INTO workdays ({', '.join(COLUMNS)}) VALUES ({placeholders})", workday.to_row())


def update(workday: WorkDay) -> bool:
    assignments = ", ".join(f"{c} = :{c}" for c in COLUMNS if c != "id")
    with connect() as connection:
        cursor = connection.execute(f"UPDATE workdays SET {assignments} WHERE id = :id", workday.to_row())
        return cursor.rowcount > 0


def delete(id: UUID) -> None:
    with connect() as connection:
        connection.execute("DELETE FROM workdays WHERE id = ?", (str(id),))
