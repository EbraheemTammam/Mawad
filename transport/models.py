import datetime as dt
import sqlite3
from enum import StrEnum
from typing import Annotated, Any, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

NonEmptyStr = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
WEEKDAYS_AR = ("الإثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد")


class Row(BaseModel):
    @classmethod
    def from_row(cls, row: sqlite3.Row) -> Self:
        return cls.model_validate(dict(row))


class Company(Row):
    id: int
    name: str
    unit_price: float
    active: bool
    km_unit_base: float = 13
    km_unit_rate: float = 3.5
    km_truck_base: float = 12.35
    km_truck_rate: float = 2.95

    def distance_prices(self, km: float) -> tuple[float, float]:
        """(company price, truck price) per m³ for a trip of `km` kilometres (the original sheet's formula)."""
        return (
            round(self.km_unit_base + (km - 1) * self.km_unit_rate, 4),
            round(self.km_truck_base + (km - 1) * self.km_truck_rate, 4),
        )


class Owner(Row):
    id: int
    name: str
    phone: str
    notes: str
    active: bool


class Truck(Row):
    id: int
    plate: str
    plate_letters: str = ""
    owner_id: int | None
    owner_name: str = ""  # joined in by the repository
    capacity_m3: float
    truck_price: float
    distance_priced: bool = False  # True: priced per trip by the company's distance formula
    active: bool
    notes: str

    @property
    def full_plate(self) -> str:
        """Letters then numbers, as written on the plate."""
        return f"{self.plate_letters} {self.plate}" if self.plate_letters else self.plate

    @property
    def label(self) -> str:
        owner = self.owner_name if self.owner_name and self.owner_name != self.plate else ""
        return f"{self.full_plate} — {owner}" if owner else self.full_plate


class Partner(Row):
    id: int
    name: str
    share_percent: float
    active: bool


class Period(Row):
    id: int
    company_id: int
    name: str
    start_date: dt.date
    end_date: dt.date
    notes: str
    fresh_start: bool = False
    opening_company: float = 0
    opening_trucks: float = 0
    partner_openings: dict[int, float] = {}  # filled by the repository

    def contains(self, day: dt.date) -> bool:
        return self.start_date <= day <= self.end_date


class Trip(Row):
    id: int
    period_id: int
    date: dt.date
    truck_id: int
    capacity_m3: float
    trips: int
    deduction_m3: float
    unit_price: float
    truck_price: float
    distance_km: float | None
    owner_id: int | None = None
    notes: str

    @property
    def weekday(self) -> str:
        return WEEKDAYS_AR[self.date.weekday()]

    @property
    def quantity(self) -> float:
        return self.capacity_m3 * self.trips - self.deduction_m3

    @property
    def margin_price(self) -> float:
        return self.unit_price - self.truck_price

    @property
    def company_amount(self) -> float:
        return self.quantity * self.unit_price

    @property
    def truck_amount(self) -> float:
        return self.quantity * self.truck_price

    @property
    def margin_amount(self) -> float:
        return self.quantity * self.margin_price


class TxnKind(StrEnum):
    COMPANY_PAYMENT = "company_payment"
    COMPANY_ADVANCE = "company_advance"
    OWN_ADVANCE = "own_advance"
    COMPANY_DEDUCTION = "company_deduction"
    EXPENSE = "expense"
    TRUCK_PAYMENT = "truck_payment"
    PARTNER_PAYMENT = "partner_payment"
    PARTNER_ADJUSTMENT = "partner_adjustment"

    @property
    def label(self) -> str:
        return TXN_LABELS[self]

    @property
    def hint(self) -> str:
        return TXN_HINTS[self]


TXN_LABELS = {
    TxnKind.COMPANY_PAYMENT: "واصل من الشركة",
    TxnKind.COMPANY_ADVANCE: "عهدة من الشركة",
    TxnKind.OWN_ADVANCE: "عهدة مني لمالك",
    TxnKind.COMPANY_DEDUCTION: "خصم من الشركة",
    TxnKind.EXPENSE: "مصروفات",
    TxnKind.TRUCK_PAYMENT: "واصل للعربيات",
    TxnKind.PARTNER_PAYMENT: "واصل لشريك",
    TxnKind.PARTNER_ADJUSTMENT: "تسوية حساب شريك",
}

TXN_HINTS = {
    TxnKind.COMPANY_PAYMENT: "دفعة استلمتها من الشركة — تُخصم من حساب الشركة.",
    TxnKind.COMPANY_ADVANCE: "دفعتها الشركة مقدمًا — تُخصم من حساب الشركة، ومن حساب المالك لو استلمها مالك عربيات.",
    TxnKind.OWN_ADVANCE: "دفعتها أنا لمالك عربيات — تُخصم من حسابه فقط.",
    TxnKind.COMPANY_DEDUCTION: "خصمته الشركة (غرامة/فرق) — يُخصم من حساب الشركة ويتحمله الشركاء حسب النسب.",
    TxnKind.EXPENSE: "مصروف دفعته على الشغل (سولار، صيانة، إكراميات...) — يُخصم من الربح ويتحمله كل شريك حسب نسبته.",
    TxnKind.TRUCK_PAYMENT: "دفعة لمالك عربيات (مباشرة أو عن طريق شريك).",
    TxnKind.PARTNER_PAYMENT: "دفعة من نصيب الشريك.",
    TxnKind.PARTNER_ADJUSTMENT: "إضافة (+) أو خصم (−) على حساب الشريك.",
}


OWNER_KINDS = (TxnKind.COMPANY_ADVANCE, TxnKind.OWN_ADVANCE, TxnKind.TRUCK_PAYMENT)


class Transaction(Row):
    id: int
    period_id: int
    date: dt.date
    kind: TxnKind
    amount: float
    owner_id: int | None
    partner_id: int | None
    description: str


# --------------------------------------------------------------------------- forms


class FormModel(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    @field_validator("*", mode="before")
    @classmethod
    def blank_to_none(cls, value: Any) -> Any:
        return None if value == "" else value


class TripForm(FormModel):
    date: dt.date
    truck_id: int
    trips: int = Field(gt=0)
    capacity_m3: float = Field(gt=0)
    deduction_m3: float = Field(default=0, ge=0)
    distance_km: float | None = Field(default=None, ge=0)
    unit_price: float | None = Field(default=None, ge=0)  # blank: filled from the truck's pricing
    truck_price: float | None = Field(default=None, ge=0)
    period_id: int | None = None
    notes: str = ""

    @model_validator(mode="after")
    def check(self) -> Self:
        if self.deduction_m3 > self.capacity_m3 * self.trips:
            raise ValueError("Deduction is larger than the total quantity.")
        self.notes = self.notes or ""
        return self


class TransactionForm(FormModel):
    date: dt.date
    kind: TxnKind
    amount: float
    owner_id: int | None = None
    partner_id: int | None = None
    period_id: int | None = None
    description: str = ""

    @model_validator(mode="after")
    def check(self) -> Self:
        if self.kind in (TxnKind.OWN_ADVANCE, TxnKind.TRUCK_PAYMENT) and not self.owner_id:
            raise ValueError("Choose the truck owner.")
        if self.kind in (TxnKind.PARTNER_PAYMENT, TxnKind.PARTNER_ADJUSTMENT) and not self.partner_id:
            raise ValueError("Choose a partner.")
        if self.kind != TxnKind.PARTNER_ADJUSTMENT and self.amount <= 0:
            raise ValueError("Amount must be positive.")
        if self.kind not in OWNER_KINDS:
            self.owner_id = None
        if self.kind not in (TxnKind.PARTNER_PAYMENT, TxnKind.PARTNER_ADJUSTMENT, TxnKind.TRUCK_PAYMENT):
            self.partner_id = None
        self.description = self.description or ""
        return self


class PeriodForm(FormModel):
    name: NonEmptyStr
    start_date: dt.date
    end_date: dt.date
    notes: str = ""
    fresh_start: bool = False
    opening_company: float | None = None
    opening_trucks: float | None = None

    @model_validator(mode="after")
    def check(self) -> Self:
        if self.end_date < self.start_date:
            raise ValueError("End date is before start date.")
        self.notes = self.notes or ""
        self.opening_company = self.opening_company or 0
        self.opening_trucks = self.opening_trucks or 0
        return self


class CompanyForm(FormModel):
    name: NonEmptyStr
    unit_price: float | None = Field(default=None, ge=0)  # per m³, for fixed-price trucks
    active: bool = False
    km_unit_base: float = 13
    km_unit_rate: float = 3.5
    km_truck_base: float = 12.35
    km_truck_rate: float = 2.95

    @model_validator(mode="after")
    def fill(self) -> Self:
        self.unit_price = self.unit_price or 0
        return self


class OwnerForm(FormModel):
    name: NonEmptyStr
    phone: str | None = ""
    notes: str | None = ""
    active: bool = False

    @model_validator(mode="after")
    def fill(self) -> Self:
        self.phone, self.notes = self.phone or "", self.notes or ""
        return self


class TruckForm(FormModel):
    plate: NonEmptyStr
    plate_letters: str | None = ""
    owner_id: int
    capacity_m3: float = Field(ge=0)
    truck_price: float | None = Field(default=None, ge=0)  # fixed-price trucks only
    distance_priced: bool = False
    active: bool = False
    notes: str | None = ""

    @model_validator(mode="after")
    def fill(self) -> Self:
        self.notes = self.notes or ""
        self.plate_letters = " ".join((self.plate_letters or "").split())
        self.truck_price = self.truck_price or 0
        return self


class PartnerForm(FormModel):
    name: NonEmptyStr
    share_percent: float = Field(ge=0, le=100)
    active: bool = False


class PeriodSettingsForm(FormModel):
    period_start_weekday: int = Field(ge=0, le=6)
    period_length_days: int = Field(ge=1, le=31)
