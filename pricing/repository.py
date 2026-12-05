"""All SQL for past jobs."""

from database import connect

from .models import Job, JobForm

COLUMNS = ("kind", "title", "start_date", "end_date", "distance_km", "diesel_price", "pressure", "price", "fit",
           "quantity_m3", "notes")


def jobs() -> list[Job]:
    with connect() as conn:
        return [Job.from_row(r) for r in conn.execute("SELECT * FROM jobs ORDER BY start_date DESC, id DESC")]


def get_job(id: int) -> Job | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM jobs WHERE id = ?", (id,)).fetchone()
        return Job.from_row(row) if row else None


def save_job(form: JobForm, id: int | None = None) -> int:
    data = form.model_dump(mode="json")
    values = tuple(data[c] for c in COLUMNS)
    with connect() as conn:
        if id is None:
            return conn.execute(
                f"INSERT INTO jobs ({', '.join(COLUMNS)}) VALUES ({', '.join('?' * len(COLUMNS))})", values
            ).lastrowid
        conn.execute(f"UPDATE jobs SET {', '.join(f'{c} = ?' for c in COLUMNS)} WHERE id = ?", (*values, id))
        return id


def delete_job(id: int) -> None:
    with connect() as conn:
        conn.execute("DELETE FROM jobs WHERE id = ?", (id,))


def latest_diesel() -> float | None:
    with connect() as conn:
        row = conn.execute("SELECT diesel_price FROM jobs ORDER BY start_date DESC, id DESC LIMIT 1").fetchone()
        return row["diesel_price"] if row else None
