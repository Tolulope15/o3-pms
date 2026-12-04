"""A report is plain data: a title, columns, rows and optional totals.

The same Report is drawn as a web page, an Excel sheet or a PDF, so the three can never disagree.
"""

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from apps.common.format import naira

TEXT, MONEY, DATE, INT, PERCENT = "text", "money", "date", "int", "percent"


@dataclass(frozen=True)
class Column:
    label: str
    kind: str = TEXT


@dataclass
class Report:
    title: str
    columns: list[Column]
    rows: list[list] = field(default_factory=list)
    totals: list | None = None  # one value per column; None or "" leaves the cell empty
    subtitle: str = ""
    notes: list[str] = field(default_factory=list)


def show(value, kind: str) -> str:
    """A value as text for the web page and the PDF."""
    if value is None or value == "":
        return ""
    if kind == MONEY:
        return naira(value)
    if kind == DATE:
        return value.strftime("%d %b %Y") if isinstance(value, date) else str(value)
    if kind == INT:
        return f"{int(value):,}"
    if kind == PERCENT:
        return f"{Decimal(value):.1f}%"
    return str(value)


def is_number(kind: str) -> bool:
    return kind in (MONEY, INT, PERCENT)
