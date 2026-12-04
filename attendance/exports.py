"""Excel and PDF report builders. Both share the same column layout as the UI table."""

from collections.abc import Sequence
from io import BytesIO

import arabic_reshaper
from bidi import get_display
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from settings import FONT_PATH

from .schemas import WorkDay, format_time_ar, hours

HEADERS = (
    "م",
    "التاريخ",
    "اليوم",
    "وقت البداية",
    "وقت النهاية",
    "ساعات الاستراحة",
    "ساعات العمل",
    "دقائق",
    "اسم السائق",
    "ملاحظات",
)

PDF_FONT = "AmiriRegular"
pdfmetrics.registerFont(TTFont(PDF_FONT, FONT_PATH))

XLSX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def report_rows(workdays: Sequence[WorkDay]) -> list[tuple[int | float | str, ...]]:
    return [
        (
            index,
            wd.date.strftime("%Y-%m-%d"),
            wd.weekday,
            format_time_ar(wd.start_time),
            format_time_ar(wd.end_time),
            round(hours(wd.break_hours), 2),
            round(hours(wd.work_hours), 2),
            wd.work_minutes,
            wd.driver_name,
            wd.notes,
        )
        for index, wd in enumerate(workdays, start=1)
    ]


def build_excel(workdays: Sequence[WorkDay], title: str) -> BytesIO:
    wb = Workbook()
    ws = wb.active
    ws.title = "ساعات العمل"  # Excel caps sheet names at 31 characters
    ws.sheet_view.rightToLeft = True

    thin = Side(style="thin")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    center = Alignment(horizontal="center", vertical="center", wrap_text=True)
    header_fill = PatternFill("solid", start_color="E5E7EB")
    last_col = len(HEADERS)

    # Title row
    ws.cell(row=1, column=1, value=title).font = Font(size=14, bold=True)
    ws.cell(row=1, column=1).alignment = center
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=last_col)
    ws.row_dimensions[1].height = 28
    for col in range(1, last_col + 1):
        ws.cell(row=1, column=col).border = border

    # Header + data rows
    ws.append(HEADERS)
    for row in report_rows(workdays):
        ws.append(row)

    for row in ws.iter_rows(min_row=2):
        for cell in row:
            cell.border = border
            cell.alignment = center
    for cell in ws[2]:
        cell.font = Font(bold=True)
        cell.fill = header_fill

    ws.freeze_panes = "A3"

    # Fit column widths to their content (header included), capped at 50.
    for col in range(1, last_col + 1):
        longest = max((len(str(c.value)) for c in ws[get_column_letter(col)][1:] if c.value is not None), default=0)
        ws.column_dimensions[get_column_letter(col)].width = min(longest + 4, 50)

    buffer = BytesIO()
    wb.save(buffer)
    buffer.seek(0)
    return buffer


def _rtl(text: object) -> str:
    """Shape and reorder Arabic text for ReportLab, which has no native bidi support."""
    return get_display(arabic_reshaper.reshape(str(text))) if text not in (None, "") else ""


def build_pdf(workdays: Sequence[WorkDay], title: str) -> BytesIO:
    buffer = BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4, rightMargin=30, leftMargin=30, topMargin=30, bottomMargin=30, title=title)

    title_style = ParagraphStyle("title", fontName=PDF_FONT, fontSize=16, leading=22, alignment=TA_CENTER, spaceAfter=12)

    # ReportLab lays tables out left-to-right, so reverse each row for RTL.
    data = [[_rtl(h) for h in reversed(HEADERS)]]
    data += [[_rtl(value) for value in reversed(row)] for row in report_rows(workdays)]

    table = Table(data, repeatRows=1)
    table.setStyle(
        TableStyle(
            [
                ("FONT", (0, 0), (-1, -1), PDF_FONT, 10),
                ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("GRID", (0, 0), (-1, -1), 1, colors.black),
                ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
                ("LEFTPADDING", (0, 0), (-1, -1), 10),
                ("RIGHTPADDING", (0, 0), (-1, -1), 10),
            ]
        )
    )

    doc.build([Paragraph(_rtl(title), title_style), Spacer(1, 24), table])
    buffer.seek(0)
    return buffer
