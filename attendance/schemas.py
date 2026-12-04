import datetime as dt
import sqlite3
from typing import Annotated, Self
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

WEEKDAYS_AR = ("الإثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد")

NonEmptyStr = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


def format_time_ar(value: dt.time) -> str:
    """7:05 ص / 3:30 م"""
    return value.strftime("%I:%M %p").lstrip("0").replace("AM", "ص").replace("PM", "م")


def hours(delta: dt.timedelta) -> float:
    return delta.total_seconds() / 3600


def format_hm(total_minutes: int) -> str:
    """450 -> '7:30'"""
    h, m = divmod(total_minutes, 60)
    return f"{h}:{m:02d}"


class WorkDay(BaseModel):
    id: UUID
    date: dt.datetime
    start_time: dt.time
    end_time: dt.time
    break_hours: dt.timedelta
    work_hours: dt.timedelta
    driver_name: str
    notes: str = ""

    @property
    def weekday(self) -> str:
        return WEEKDAYS_AR[self.date.weekday()]

    @property
    def work_minutes(self) -> int:
        return round(self.work_hours.total_seconds() / 60)

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> Self:
        return cls(
            id=UUID(row["id"]),
            date=dt.datetime.fromisoformat(row["date"]),
            start_time=dt.time.fromisoformat(row["start_time"]),
            end_time=dt.time.fromisoformat(row["end_time"]),
            break_hours=dt.timedelta(hours=row["break_hours"]),
            work_hours=dt.timedelta(hours=row["work_hours"]),
            driver_name=row["driver_name"],
            notes=row["notes"] or "",
        )

    def to_row(self) -> dict[str, str | float]:
        """Serialize using the exact storage formats of the existing database."""
        return {
            "id": str(self.id),
            "date": self.date.isoformat(),
            "start_time": self.start_time.strftime("%H:%M:%S"),
            "end_time": self.end_time.strftime("%H:%M:%S"),
            "break_hours": hours(self.break_hours),
            "work_hours": hours(self.work_hours),
            "driver_name": self.driver_name,
            "notes": self.notes,
        }


class WorkDayForm(BaseModel):
    """Create/update form payload. Work hours are derived, never submitted."""

    model_config = ConfigDict(str_strip_whitespace=True)

    date: dt.date
    start_time: dt.time
    end_time: dt.time
    break_hours: float = Field(ge=0)
    driver_name: NonEmptyStr
    notes: str = ""

    @property
    def work_hours(self) -> dt.timedelta:
        start = dt.datetime.combine(self.date, self.start_time)
        end = dt.datetime.combine(self.date, self.end_time)
        if end < start:  # shift crosses midnight
            end += dt.timedelta(days=1)
        return end - start - dt.timedelta(hours=self.break_hours)

    @model_validator(mode="after")
    def check_work_hours(self) -> Self:
        if self.work_hours < dt.timedelta(0):
            raise ValueError("Work hours cannot be negative.")
        return self

    def to_workday(self, id: UUID | None = None) -> WorkDay:
        return WorkDay(
            id=id or uuid4(),
            date=dt.datetime.combine(self.date, dt.time(), tzinfo=dt.UTC),
            start_time=self.start_time,
            end_time=self.end_time,
            break_hours=dt.timedelta(hours=self.break_hours),
            work_hours=self.work_hours,
            driver_name=self.driver_name,
            notes=self.notes,
        )


class WorkDayFilter(BaseModel):
    """Shared filters for the list view and the exports."""

    model_config = ConfigDict(str_strip_whitespace=True)

    start_date: dt.date | None = None
    end_date: dt.date | None = None
    driver_name: str | None = None

    @field_validator("*", mode="before")
    @classmethod
    def blank_to_none(cls, value: object) -> object:
        return None if value == "" else value

    @property
    def effective_start_date(self) -> dt.date:
        """Default to the first day of the current month."""
        return self.start_date or dt.date.today().replace(day=1)


class ExportForm(WorkDayFilter):
    title: NonEmptyStr
