"""PDF statements for reviewing the numbers with the company's accountant and the truck owners.

* Company statement - only company prices and the money exchanged with the company.
* Trucks statement  - a summary of every owner, then one page per owner (truck prices,
  advances and payments), so each page can be handed to its owner.
* Owner statement   - one owner's page.

None of them shows our margin, expenses or partner shares. Each covers one period or a range
of consecutive periods: the opening balance is the one before the first period, the closing
balance the one after the last, and every movement in between is listed.
"""

import datetime as dt
from collections import defaultdict
from dataclasses import dataclass, field
from io import BytesIO

import arabic_reshaper
from bidi import get_display
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

import settings
from templating import num

from .accounting import PeriodReport
from .models import Company, Owner, Period, Transaction, Trip, Truck, TxnKind as K

FONT, BOLD = "Amiri", "Amiri-Bold"
pdfmetrics.registerFont(TTFont(FONT, settings.FONT_PATH))
pdfmetrics.registerFont(TTFont(BOLD, settings.FONT_PATH.with_name("Amiri-Bold.ttf")))

INK = colors.HexColor("#111827")
MUTED = colors.HexColor("#6B7280")
GRID = colors.HexColor("#9CA3AF")
HEAD = colors.HexColor("#E5E7EB")
TOTAL = colors.HexColor("#DBEAFE")
STRIPE = colors.HexColor("#F9FAFB")

OWNER_KINDS = (K.OWN_ADVANCE, K.TRUCK_PAYMENT, K.COMPANY_ADVANCE)
COMPANY_KINDS = (K.COMPANY_PAYMENT, K.COMPANY_ADVANCE, K.COMPANY_DEDUCTION)


# --------------------------------------------------------------------------- data


@dataclass
class Scope:
    """Everything needed for statements over consecutive periods of one company."""

    company: Company
    reports: list[PeriodReport]  # oldest first
    trips: list[Trip]
    txns: list[Transaction]
    trucks: dict[int, Truck]
    owners: dict[int, Owner]

    @property
    def periods(self) -> list[Period]:
        return [r.period for r in self.reports]

    @property
    def range_name(self) -> str:
        first, last = self.periods[0], self.periods[-1]
        return first.name if first.id == last.id else f"{first.name} — {last.name}"

    @property
    def range_dates(self) -> str:
        return f"من {self.periods[0].start_date:%d/%m/%Y} إلى {self.periods[-1].end_date:%d/%m/%Y}"

    def trip_owner(self, trip: Trip) -> int | None:
        return trip.owner_id or self.trucks[trip.truck_id].owner_id


@dataclass
class Account:
    """A balance over the scope: opening + movements = closing (opening derived so it always adds up)."""

    closing: float
    movements: list[tuple[str, float]]

    @property
    def opening(self) -> float:
        return self.closing - sum(v for _, v in self.movements)


@dataclass
class OwnerAccount:
    owner: Owner | None
    account: Account
    trips: list[Trip] = field(default_factory=list)
    txns: list[Transaction] = field(default_factory=list)
    trip_count: int = 0
    quantity: float = 0
    amount: float = 0
    advances: float = 0
    payments: float = 0

    @property
    def name(self) -> str:
        return self.owner.name if self.owner else "غير موزع"

    def plates(self, scope: Scope) -> list[str]:
        seen = dict.fromkeys(scope.trucks[t.truck_id].full_plate for t in self.trips)
        return list(seen)

    def plate_columns(self, scope: Scope) -> tuple[list[str], list[str]]:
        """Letters and numbers of each truck, as two parallel lists (one line per truck)."""
        trucks = [scope.trucks[tid] for tid in dict.fromkeys(t.truck_id for t in self.trips)]
        return [t.plate_letters or "—" for t in trucks], [t.plate for t in trucks]


def company_account(scope: Scope) -> Account:
    t = [r.totals for r in scope.reports]
    return Account(scope.reports[-1].company.closing, [
        ("حساب النقل", sum(x.company_amount for x in t)),
        ("عهدة من الشركة", -sum(x.company_advances for x in t)),
        ("خصومات الشركة", -sum(x.company_deductions for x in t)),
        ("واصل من الشركة", -sum(x.company_payments for x in t)),
    ])


def owner_accounts(scope: Scope) -> list[OwnerAccount]:
    """Every owner with work, money or a balance in the scope; the unassigned remainder last."""
    sums: dict[int | None, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    for report in scope.reports:
        for line in report.owner_lines:
            s = sums[line.owner.id if line.owner else None]
            s["trips"] += line.trips
            s["quantity"] += line.quantity
            s["amount"] += line.amount
            s["advances"] += line.advances
            s["payments"] += line.payments
    closing = {(line.owner.id if line.owner else None): line.closing for line in scope.reports[-1].owner_lines}
    out = []
    for oid in sums.keys() | closing.keys():
        s = sums[oid]
        acc = OwnerAccount(
            scope.owners.get(oid) if oid is not None else None,
            Account(closing.get(oid, 0.0), [("حساب النقل", s["amount"]), ("عهدة", -s["advances"]), ("واصل", -s["payments"])]),
            trips=[t for t in scope.trips if scope.trip_owner(t) == oid],
            txns=[x for x in scope.txns if x.kind in OWNER_KINDS and x.owner_id == oid and (x.kind != K.COMPANY_ADVANCE or oid)],
            trip_count=int(s["trips"]), quantity=s["quantity"], amount=s["amount"],
            advances=s["advances"], payments=s["payments"],
        )
        if oid is None and not (acc.trips or acc.txns or abs(acc.account.closing) > 0.005 or abs(acc.account.opening) > 0.005):
            continue
        out.append(acc)
    return sorted(out, key=lambda a: (a.owner is None, a.name))


# --------------------------------------------------------------------------- layout


def ar(value: object) -> str:
    """Shape and reorder Arabic for ReportLab (no native bidi)."""
    text = "" if value is None else str(value)
    return get_display(arabic_reshaper.reshape(text)) if text else ""


def cell(value: object) -> str:
    """A table cell; a list becomes one line per item (each shaped on its own, so lines stay in order)."""
    if isinstance(value, list | tuple):
        return "\n".join(ar(v) for v in value)
    return ar(value)


def plate_cells(truck: Truck) -> tuple[str, str]:
    return truck.plate_letters or "—", truck.plate


def money(value: float | None) -> str:
    return "" if value is None else num(value)


def qty(value: float | None) -> str:
    return "" if not value else num(value)


class Doc:
    """A small RTL document builder on top of ReportLab platypus."""

    def __init__(self, title: str, subtitle: str):
        self.buffer = BytesIO()
        self.title, self.subtitle = title, subtitle
        self.doc = SimpleDocTemplate(self.buffer, pagesize=A4, title=title, author=settings.APP_NAME,
                                     rightMargin=28, leftMargin=28, topMargin=34, bottomMargin=40)
        self.width = self.doc.width
        self.story: list = []
        self.h1 = ParagraphStyle("h1", fontName=BOLD, fontSize=17, leading=24, alignment=TA_CENTER, textColor=INK)
        self.h2 = ParagraphStyle("h2", fontName=BOLD, fontSize=13, leading=19, alignment=TA_RIGHT, textColor=INK,
                                 spaceBefore=10, spaceAfter=4)
        self.sub = ParagraphStyle("sub", fontName=FONT, fontSize=10, leading=15, alignment=TA_CENTER, textColor=MUTED)
        self.note = ParagraphStyle("note", fontName=FONT, fontSize=9, leading=13, alignment=TA_RIGHT, textColor=MUTED)

    # blocks
    def heading(self, title: str, *lines: str) -> None:
        self.story.append(Paragraph(ar(title), self.h1))
        for line in lines:
            self.story.append(Paragraph(ar(line), self.sub))
        self.story.append(Spacer(1, 10))

    def section(self, title: str) -> None:
        self.story.append(Paragraph(ar(title), self.h2))

    def text(self, value: str) -> None:
        self.story.append(Paragraph(ar(value), self.note))

    def space(self, height: float = 8) -> None:
        self.story.append(Spacer(1, height))

    def page_break(self) -> None:
        self.story.append(PageBreak())

    def table(self, headers: list[str], rows: list[list], weights: list[float], total: list | None = None,
              size: float = 9, strong_last_col: bool = False) -> None:
        """Columns are given right-to-left (as read); ReportLab draws left-to-right, so they are reversed."""
        data = [[ar(h) for h in reversed(headers)]]
        data += [[cell(v) for v in reversed(row)] for row in rows]
        if total:
            data.append([cell(v) for v in reversed(total)])
        unit = self.width / sum(weights)
        table = Table(data, colWidths=[w * unit for w in reversed(weights)], repeatRows=1)
        style = [
            ("FONT", (0, 0), (-1, -1), FONT, size),
            ("FONT", (0, 0), (-1, 0), BOLD, size),
            ("TEXTCOLOR", (0, 0), (-1, -1), INK),
            ("ALIGN", (0, 0), (-1, -1), "CENTER"),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("GRID", (0, 0), (-1, -1), 0.5, GRID),
            ("BACKGROUND", (0, 0), (-1, 0), HEAD),
            ("TOPPADDING", (0, 0), (-1, -1), 2),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ("LEFTPADDING", (0, 0), (-1, -1), 3),
            ("RIGHTPADDING", (0, 0), (-1, -1), 3),
        ]
        for i in range(2, len(rows) + 1, 2):
            style.append(("BACKGROUND", (0, i), (-1, i), STRIPE))
        if total:
            style += [("BACKGROUND", (0, -1), (-1, -1), TOTAL), ("FONT", (0, -1), (-1, -1), BOLD, size)]
        if strong_last_col:
            style.append(("FONT", (0, 1), (0, -1), BOLD, size))
        table.setStyle(TableStyle(style))
        self.story.append(table)

    def account(self, title: str, acc: Account, opening_label: str, closing_label: str) -> None:
        """Opening, each movement, closing - as a two-column statement."""
        rows = [(opening_label, acc.opening)] + [(label, v) for label, v in acc.movements if abs(v) > 0.005]
        rows.append((closing_label, acc.closing))
        # drawn left-to-right: amount | label
        data = [["", ar(title)]] + [[ar(money(value)), ar(label)] for label, value in rows]
        table = Table(data, colWidths=[self.width * 0.22, self.width * 0.30], hAlign="RIGHT")
        table.setStyle(TableStyle([
            ("FONT", (0, 0), (-1, -1), FONT, 10),
            ("FONT", (0, 0), (-1, 0), BOLD, 11),
            ("FONT", (0, -1), (-1, -1), BOLD, 11),
            ("ALIGN", (1, 0), (1, -1), "RIGHT"),
            ("ALIGN", (0, 0), (0, -1), "CENTER"),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("BACKGROUND", (0, 0), (-1, 0), HEAD),
            ("BACKGROUND", (0, -1), (-1, -1), TOTAL),
            ("BOX", (0, 0), (-1, -1), 0.5, GRID),
            ("LINEBELOW", (0, 0), (-1, -2), 0.25, GRID),
            ("TOPPADDING", (0, 0), (-1, -1), 2),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ("RIGHTPADDING", (0, 0), (-1, -1), 8),
        ]))
        self.story.append(table)

    def signatures(self, *roles: str) -> None:
        cells = [ar(f"{role}: ........................") for role in reversed(roles)]
        table = Table([cells], colWidths=[self.width / len(roles)] * len(roles))
        table.setStyle(TableStyle([("FONT", (0, 0), (-1, -1), FONT, 10), ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                                   ("TEXTCOLOR", (0, 0), (-1, -1), MUTED), ("TOPPADDING", (0, 0), (-1, -1), 28)]))
        self.story.append(KeepTogether([table]))

    # output
    def _decorate(self, canvas, doc) -> None:
        canvas.saveState()
        canvas.setFont(FONT, 8)
        canvas.setFillColor(MUTED)
        y = 22
        canvas.drawRightString(A4[0] - doc.rightMargin, y, ar(f"{self.title} · {self.subtitle}"))
        canvas.drawString(doc.leftMargin, y, ar(f"صفحة {doc.page} · {dt.date.today():%d/%m/%Y}"))
        canvas.setStrokeColor(GRID)
        canvas.setLineWidth(0.4)
        canvas.line(doc.leftMargin, y + 10, A4[0] - doc.rightMargin, y + 10)
        canvas.restoreState()

    def build(self) -> BytesIO:
        self.doc.build(self.story, onFirstPage=self._decorate, onLaterPages=self._decorate)
        self.buffer.seek(0)
        return self.buffer


def _txn_label(x: Transaction, owners: dict[int, Owner], for_owner: bool = False) -> str:
    if x.kind == K.COMPANY_ADVANCE and x.owner_id:
        return "عهدة من الشركة" if for_owner else f"عهدة لـ{owners[x.owner_id].name}" if x.owner_id in owners else "عهدة"
    if for_owner and x.kind == K.OWN_ADVANCE:
        return "عهدة"
    if for_owner and x.kind == K.TRUCK_PAYMENT:
        return "واصل"
    return x.kind.label


def _short(text: str, limit: int = 38) -> str:
    text = (text or "").strip()
    return text if len(text) <= limit else text[: limit - 1] + "…"


# --------------------------------------------------------------------------- statements


def company_pdf(scope: Scope) -> BytesIO:
    title = f"كشف حساب {scope.company.name}"
    doc = Doc(title, scope.range_name)
    doc.heading(title, scope.range_name, scope.range_dates)
    acc = company_account(scope)
    doc.account("ملخص الحساب", acc, "حساب سابق", "الباقي على الشركة")

    trips = scope.trips
    doc.section("النقلات")
    if trips:
        doc.table(
            ["التاريخ", "حروف اللوحة", "أرقام اللوحة", "التكعيب", "عدد النقل", "خصم م³", "الكمية م³", "المسافة كم", "سعر الوحدة", "الإجمالي"],
            [[f"{t.date:%d/%m/%Y}", *plate_cells(scope.trucks[t.truck_id]), qty(t.capacity_m3), t.trips, qty(t.deduction_m3),
              qty(t.quantity), qty(t.distance_km), money(t.unit_price), money(t.company_amount)] for t in trips],
            [1.2, 1.05, 1.0, 0.75, 0.75, 0.7, 0.9, 0.85, 0.9, 1.15],
            total=["الإجمالي", "", "", "", sum(t.trips for t in trips), "", qty(sum(t.quantity for t in trips)), "", "",
                   money(sum(t.company_amount for t in trips))],
            strong_last_col=True,
        )

        per_truck: dict[int, list[Trip]] = defaultdict(list)
        for t in trips:
            per_truck[t.truck_id].append(t)
        doc.section("ملخص حسب العربية")
        doc.table(
            ["حروف اللوحة", "أرقام اللوحة", "عدد النقل", "الكمية م³", "الإجمالي"],
            [[*plate_cells(scope.trucks[tid]), sum(t.trips for t in ts), qty(sum(t.quantity for t in ts)),
              money(sum(t.company_amount for t in ts))]
             for tid, ts in sorted(per_truck.items(), key=lambda kv: -sum(t.quantity for t in kv[1]))],
            [1.2, 1.2, 1, 1.2, 1.4],
            total=["الإجمالي", "", sum(t.trips for t in trips), qty(sum(t.quantity for t in trips)),
                   money(sum(t.company_amount for t in trips))],
        )
    else:
        doc.text("لا توجد نقلات في هذه المدة.")

    money_rows = [x for x in scope.txns if x.kind in COMPANY_KINDS]
    if money_rows:
        doc.section("الحركات المالية مع الشركة")
        doc.table(
            ["التاريخ", "النوع", "المبلغ", "البيان"],
            [[f"{x.date:%d/%m/%Y}", _txn_label(x, scope.owners), money(x.amount), _short(x.description, 60)] for x in money_rows],
            [1.1, 1.8, 1.2, 3.2],
        )
    doc.signatures("توقيع المحاسب", "توقيع المقاول")
    return doc.build()


def _owner_page(doc: Doc, scope: Scope, acc: OwnerAccount) -> None:
    lines = [scope.range_name, scope.range_dates]
    plates = acc.plates(scope)
    if plates:
        lines.insert(0, "العربيات: " + "، ".join(plates))
    doc.heading(f"كشف حساب {acc.name}", *lines)
    doc.account("ملخص الحساب", acc.account, "حساب سابق", "الباقي له")

    doc.section("النقلات")
    if acc.trips:
        doc.table(
            ["التاريخ", "حروف اللوحة", "أرقام اللوحة", "التكعيب", "عدد النقل", "خصم م³", "الكمية م³", "المسافة كم", "سعر العربية", "الإجمالي"],
            [[f"{t.date:%d/%m/%Y}", *plate_cells(scope.trucks[t.truck_id]), qty(t.capacity_m3), t.trips, qty(t.deduction_m3),
              qty(t.quantity), qty(t.distance_km), money(t.truck_price), money(t.truck_amount)] for t in acc.trips],
            [1.2, 1.05, 1.0, 0.75, 0.75, 0.7, 0.9, 0.85, 0.9, 1.15],
            total=["الإجمالي", "", "", "", sum(t.trips for t in acc.trips), "", qty(sum(t.quantity for t in acc.trips)), "", "",
                   money(sum(t.truck_amount for t in acc.trips))],
            strong_last_col=True,
        )
    else:
        doc.text("لا توجد نقلات في هذه المدة.")
    if acc.txns:
        doc.section("العهد والمدفوعات")
        doc.table(
            ["التاريخ", "النوع", "المبلغ", "البيان"],
            [[f"{x.date:%d/%m/%Y}", _txn_label(x, scope.owners, for_owner=True), money(x.amount), _short(x.description, 60)]
             for x in acc.txns],
            [1.1, 1.6, 1.2, 3.4],
            total=["الإجمالي (يُخصم من حسابه)", "", money(sum(x.amount for x in acc.txns)), ""],
        )
    doc.signatures("توقيع صاحب العربية", "توقيع المقاول")


def owner_pdf(scope: Scope, owner_id: int) -> BytesIO:
    acc = next((a for a in owner_accounts(scope) if a.owner and a.owner.id == owner_id), None)
    if acc is None:  # nothing in this range: still produce a statement with the balance
        owner = scope.owners[owner_id]
        acc = OwnerAccount(owner, Account(0.0, []))
    doc = Doc(f"كشف حساب {acc.name}", scope.range_name)
    _owner_page(doc, scope, acc)
    return doc.build()


def trucks_pdf(scope: Scope) -> BytesIO:
    accounts = owner_accounts(scope)
    title = "كشف حساب العربيات"
    doc = Doc(title, scope.range_name)
    doc.heading(title, scope.company.name, scope.range_name, scope.range_dates)
    doc.table(
        ["المالك", "حروف اللوحة", "أرقام اللوحة", "عدد النقل", "الكمية م³", "حساب سابق", "حساب النقل", "العهدة", "واصل", "الباقي"],
        [[a.name, *a.plate_columns(scope), a.trip_count, qty(a.quantity), money(a.account.opening),
          money(a.amount), money(a.advances), money(a.payments), money(a.account.closing)] for a in accounts],
        [1.35, 1.0, 0.95, 0.6, 0.8, 0.95, 1.0, 0.9, 0.9, 1.0],
        total=["الإجمالي", "", "", sum(a.trip_count for a in accounts), qty(sum(a.quantity for a in accounts)),
               money(sum(a.account.opening for a in accounts)), money(sum(a.amount for a in accounts)),
               money(sum(a.advances for a in accounts)), money(sum(a.payments for a in accounts)),
               money(sum(a.account.closing for a in accounts))],
        size=8.5, strong_last_col=True,
    )
    doc.space(6)
    doc.text("الصفحات التالية: كشف كل مالك على صفحة مستقلة.")
    for acc in accounts:
        if acc.owner is None:
            continue
        doc.page_break()
        _owner_page(doc, scope, acc)
    return doc.build()
