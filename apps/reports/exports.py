"""Draw a Report as an Excel file or a PDF."""

from datetime import date
from decimal import Decimal
from io import BytesIO

from django.template.loader import render_to_string
from django.utils import timezone
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from weasyprint import HTML

from apps.billing.pdf import logo_uri
from apps.company.models import Company

from .core import DATE, INT, MONEY, PERCENT, Report, is_number, show

XLSX_FORMATS = {MONEY: "#,##0.00", DATE: "dd mmm yyyy", INT: "#,##0", PERCENT: '0.0"%"'}
HEADER_FILL = PatternFill("solid", fgColor="1F2835")
TOTAL_FILL = PatternFill("solid", fgColor="E8EEF4")


def _put(cell, value, kind):
    """Write a value. Text is always stored as text, so a name like '=SUM(A1)' can never run as a
    formula when someone opens the file."""
    if value is None or value == "":
        return
    if kind in (MONEY, INT, PERCENT) and isinstance(value, (int, Decimal)):
        cell.value = float(value) if isinstance(value, Decimal) else value
        cell.number_format = XLSX_FORMATS[kind]
    elif kind == DATE and isinstance(value, date):
        cell.value = value
        cell.number_format = XLSX_FORMATS[DATE]
    else:
        cell.value = str(value)
        cell.data_type = "s"
    if is_number(kind):
        cell.alignment = Alignment(horizontal="right")


def to_xlsx(report: Report) -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = report.title[:31].replace("/", "-").replace("\\", "-").replace(":", "-")
    company = Company.get()
    sheet["A1"] = company.name
    sheet["A1"].font = Font(bold=True, size=12)
    sheet["A2"] = report.title
    sheet["A2"].font = Font(bold=True, size=14)
    sheet["A3"] = report.subtitle
    for ref in ("A1", "A2", "A3"):
        sheet[ref].data_type = "s"

    header_row = 5
    for col, column in enumerate(report.columns, start=1):
        cell = sheet.cell(row=header_row, column=col, value=column.label)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = HEADER_FILL
        cell.alignment = Alignment(
            horizontal="right" if is_number(column.kind) else "left", wrap_text=True
        )
    for r, row in enumerate(report.rows, start=header_row + 1):
        for col, (value, column) in enumerate(zip(row, report.columns, strict=True), start=1):
            _put(sheet.cell(row=r, column=col), value, column.kind)
    last = header_row + len(report.rows)
    if report.totals:
        total_row = last + 1
        for col, (value, column) in enumerate(zip(report.totals, report.columns, strict=True), 1):
            cell = sheet.cell(row=total_row, column=col)
            _put(cell, value, column.kind)
            cell.font = Font(bold=True)
            cell.fill = TOTAL_FILL
        last = total_row
    note_row = last + 2
    for note in report.notes:
        sheet.cell(row=note_row, column=1, value=note).data_type = "s"
        note_row += 1
    stamp = timezone.localtime().strftime("%d %b %Y %H:%M")
    sheet.cell(row=note_row, column=1, value=f"Produced {stamp}").data_type = "s"

    for col, column in enumerate(report.columns, start=1):
        longest = max(
            [len(column.label)]
            + [len(show(row[col - 1], column.kind)) for row in report.rows[:500]]
            + [len(show(report.totals[col - 1], column.kind)) if report.totals else 0]
        )
        sheet.column_dimensions[get_column_letter(col)].width = min(max(longest + 2, 10), 50)
    sheet.freeze_panes = sheet.cell(row=header_row + 1, column=1)
    sheet.page_setup.orientation = "landscape"
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 0
    sheet.sheet_properties.pageSetUpPr.fitToPage = True

    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def table_for_page(report: Report, limit: int | None = None) -> dict:
    """The report as text cells, ready for a template."""
    kinds = [c.kind for c in report.columns]
    rows = report.rows if limit is None else report.rows[:limit]
    return {
        "headers": [(c.label, is_number(c.kind)) for c in report.columns],
        "rows": [
            [(show(v, k), is_number(k)) for v, k in zip(row, kinds, strict=True)] for row in rows
        ],
        "totals": (
            [(show(v, k), is_number(k)) for v, k in zip(report.totals, kinds, strict=True)]
            if report.totals
            else None
        ),
        "shown": len(rows),
        "count": len(report.rows),
    }


def to_pdf(report: Report) -> bytes:
    html = render_to_string(
        "pdf/report.html",
        {
            "report": report,
            "table": table_for_page(report),
            "company": Company.get(),
            "logo_uri": logo_uri(),
            "produced": timezone.localtime(),
            "wide": len(report.columns) > 7,
        },
    )
    return HTML(string=html, base_url=str(logo_uri())).write_pdf()
