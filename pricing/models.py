"""Past jobs: what a job was, what was charged per m³, and how that price turned out."""

import datetime as dt
from enum import StrEnum
from typing import Self

from pydantic import Field, model_validator

from transport.models import FormModel, Row


class Kind(StrEnum):
    ASPHALT = "asphalt"
    SINN = "sinn"
    DIRT = "dirt"

    @property
    def label(self) -> str:
        return {"asphalt": "أسفلت", "sinn": "سن", "dirt": "طريق ترابي"}[self.value]

    @property
    def slot(self) -> str:  # chart color slot, fixed per kind (color follows the entity)
        return {"asphalt": "s1", "sinn": "s2", "dirt": "s3"}[self.value]


class Pressure(StrEnum):
    """How busy the trucks were at the time; busy seasons push truck prices up."""

    LOW = "low"
    NORMAL = "normal"
    HIGH = "high"

    @property
    def label(self) -> str:
        return {"low": "منخفض", "normal": "متوسط", "high": "عالي"}[self.value]

    @property
    def level(self) -> int:
        return {"low": -1, "normal": 0, "high": 1}[self.value]


class Fit(StrEnum):
    """How the charged price turned out in hindsight."""

    LOW = "low"
    FAIR = "fair"
    HIGH = "high"

    @property
    def label(self) -> str:
        return {"low": "قليل", "fair": "مناسب", "high": "عالي"}[self.value]

    @property
    def short(self) -> str:
        return {"low": "قليل", "fair": "مناسب", "high": "عالي"}[self.value]


class Job(Row):
    id: int
    kind: Kind
    title: str = ""
    start_date: dt.date
    end_date: dt.date | None = None
    distance_km: float
    diesel_price: float
    pressure: Pressure
    price: float           # charged per m³
    fit: Fit
    quantity_m3: float | None = None
    notes: str = ""

    @property
    def name(self) -> str:
        return self.title or f"{self.kind.label} · {self.distance_km:g} كم"

    @property
    def period(self) -> str:
        start = f"{self.start_date:%d/%m/%Y}"
        return f"{start} – {self.end_date:%d/%m/%Y}" if self.end_date and self.end_date != self.start_date else start


class JobForm(FormModel):
    kind: Kind
    title: str | None = ""
    start_date: dt.date
    end_date: dt.date | None = None
    distance_km: float = Field(gt=0)
    diesel_price: float = Field(gt=0)
    pressure: Pressure = Pressure.NORMAL
    price: float = Field(gt=0)
    fit: Fit = Fit.FAIR
    quantity_m3: float | None = Field(default=None, ge=0)
    notes: str | None = ""

    @model_validator(mode="after")
    def check(self) -> Self:
        if self.end_date and self.end_date < self.start_date:
            raise ValueError("End date is before the start date.")
        self.title, self.notes = (self.title or "").strip(), self.notes or ""
        return self


class EstimateForm(FormModel):
    """A job to price: everything but the price."""

    kind: Kind
    distance_km: float = Field(gt=0)
    diesel_price: float = Field(gt=0)
    pressure: Pressure = Pressure.NORMAL
    date: dt.date | None = None
