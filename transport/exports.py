"""Excel export of one period, laid out like the original workbook: trips, trucks, accounts."""

from io import BytesIO

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from .accounting import PeriodReport
from .models import Company, Owner, Partner, Transaction, Trip, Truck

XLSX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

THIN = Side(style="thin", color="9CA3AF")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
CENTER = Alignment(horizontal="center", vertical="center", wrap_text=True)
HEAD_FILL = PatternFill("solid", start_color="E5E7EB")
TOTAL_FILL = PatternFill("solid", start_color="DBEAFE")
NUMBER = "#,##0.##"


class Sheet:
    def __init__(self, ws: Worksheet):
        self.ws, self.row = ws, 1

    def title(self, text: str, width: int, size: int = 13) -> None:
        cell = self.ws.cell(self.row, 1, text)
        cell.font, cell.alignment = Font(bold=True, size=size), CENTER
        self.ws.merge_cells(start_row=self.row, start_column=1, end_row=self.row, end_column=width)
        self.row += 1

    def table(self, headers: list[str], rows: list[list], total: list | None = None) -> None:
        for col, value in enumerate(headers, 1):
            c = self.ws.cell(self.row, col, value)
            c.font, c.fill, c.border, c.alignment = Font(bold=True), HEAD_FILL, BORDER, CENTER
        self.row += 1
        for values in rows + ([total] if total else []):
            for col, value in enumerate(values, 1):
                c = self.ws.cell(self.row, col, value)
                c.border, c.alignment = BORDER, CENTER
                if isinstance(value, float | int):
                    c.number_format = NUMBER
                if values is total:
                    c.font, c.fill = Font(bold=True), TOTAL_FILL
            self.row += 1
        self.row += 1

    def pairs(self, title: str, items: list[tuple[str, float]]) -> None:
        self.table([title, "المبلغ"], [[label, round(value, 2)] for label, value in items])


def period_workbook(
    report: PeriodReport,
    company: Company,
    trips: list[Trip],
    txns: list[Transaction],
    trucks: dict[int, Truck],
    partners: dict[int, Partner],
    owners: dict[int, Owner],
) -> BytesIO:
    wb = Workbook()
    ws = wb.active
    ws.title = report.period.name[:31]
    ws.sheet_view.rightToLeft = True
    s = Sheet(ws)
    p, t = report.period, report.totals

    s.title(f"{company.name} — {p.name} ({p.start_date:%d/%m/%Y} - {p.end_date:%d/%m/%Y})", 14, 15)
    s.row += 1

    # 1. Daily trips
    s.title("اليوميات", 15)
    s.table(
        ["التاريخ", "اليوم", "رقم العربية", "التكعيب", "عدد النقل", "خصم م³", "إجمالي الكمية", "المسافة كم", "سعر الوحدة",
         "إجمالي السعر", "سعرنا", "إجمالي سعرنا", "سعر العربيات", "إجمالي العربيات", "ملاحظات"],
        [
            [x.date.strftime("%d/%m/%Y"), x.weekday, trucks[x.truck_id].full_plate, x.capacity_m3, x.trips,
             x.deduction_m3 or None, x.quantity, x.distance_km or None, x.unit_price, x.company_amount, x.margin_price,
             x.margin_amount, x.truck_price, x.truck_amount, x.notes]
            for x in trips
        ],
        ["الإجمالي", "", "", "", t.trips, "", t.quantity, "", "", t.company_amount, "", t.margin, "", t.truck_amount, ""],
    )

    # 2. Truck owners
    s.title("حساب أصحاب العربيات", 9)
    lines = report.owner_lines
    s.table(
        ["المالك", "العربيات", "عدد النقل", "إجمالي الكمية", "حساب سابق", "حساب الفترة", "العهدة", "واصل", "الباقي"],
        [
            [line.owner.name if line.owner else "غير موزع",
             "، ".join(f"{x.truck.full_plate} ({x.trips})" for x in line.trucks),
             line.trips, line.quantity, line.opening, line.amount, line.advances, line.payments, line.closing]
            for line in lines
        ],
        ["الإجمالي", "", t.trips, t.quantity, sum(x.opening for x in lines), t.truck_amount,
         sum(x.advances for x in lines), sum(x.payments for x in lines), sum(x.closing for x in lines)],
    )

    # 2b. Per truck
    s.title("حساب كل عربية", 8)
    s.table(
        ["العربية", "المالك", "التسعير", "عدد النقل", "الكمية", "حساب الشركة", "حساب العربية", "سعرنا"],
        [
            [x.truck.full_plate, x.owner.name if x.owner else "", "بالمسافة" if x.truck.distance_priced else "ثابت",
             x.trips, x.quantity, x.company_amount, x.amount, x.margin]
            for x in report.truck_lines
        ],
        ["الإجمالي", "", "", t.trips, t.quantity, t.company_amount, t.truck_amount, t.margin],
    )

    # 3. Accounts
    s.title("الحسابات", 4)
    s.pairs("حساب الشركة", [
        ("حساب سابق", report.company.opening), ("حساب الفترة", t.company_amount), ("عهدة الشركة", -t.company_advances),
        ("خصومات الشركة", -t.company_deductions), ("واصل من الشركة", -t.company_payments), ("باقي على الشركة", report.company.closing),
    ])
    s.pairs("حساب العربيات", [
        ("حساب سابق", report.trucks.opening), ("حساب الفترة", t.truck_amount),
        ("عهدة", -(t.company_advances_to_trucks + t.own_advances)), ("واصل للعربيات", -t.truck_payments),
        ("باقي للعربيات", report.trucks.closing),
    ])
    for line in report.partners:
        s.pairs(f"حساب {line.partner.name} ({line.share_percent:g}%)", [
            ("حساب سابق", line.balance.opening), ("نصيب الفترة", line.share + line.expenses),
            ("حصته من المصروفات", -line.expenses), ("واصل", -line.payments),
            ("تسويات", line.adjustments), ("الباقي", line.balance.closing),
            ("حصته من باقي الشركة", -line.held_back), ("المستحق له الآن", line.due_now),
        ])
    s.pairs("الملخص", [
        ("إجمالي سعرنا", t.margin), ("خصومات الشركة", -t.company_deductions), ("المصروفات", -t.expenses),
        ("أنصبة الشركاء", -sum(t.partner_shares.values())), ("صافي نصيبي", t.my_share),
        ("وارد نقدي", t.cash_in), ("منصرف نقدي", -t.cash_out),
        ("إجمالي نصيبي حتى الآن", report.cumulative_my_share),
        (f"حصتي من باقي الشركة ({report.my_percent:g}%)", -report.my_held_back), ("نصيبي المحصّل", report.my_due_now),
    ])

    # Money movements
    if txns:
        s.title("الحركات المالية", 6)
        s.table(
            ["التاريخ", "النوع", "المبلغ", "المالك", "الشريك", "البيان"],
            [
                [x.date.strftime("%d/%m/%Y"), x.kind.label, x.amount,
                 owners[x.owner_id].name if x.owner_id else "",
                 partners[x.partner_id].name if x.partner_id else "", x.description]
                for x in txns
            ],
        )

    for col in range(1, 16):
        ws.column_dimensions[get_column_letter(col)].width = 15
    ws.column_dimensions["A"].width = 22

    buffer = BytesIO()
    wb.save(buffer)
    buffer.seek(0)
    return buffer
