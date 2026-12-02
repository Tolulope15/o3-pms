"""The words of a rent-increase letter: dates, amounts and the wording filled in for one lease."""

from apps.common.format import naira
from apps.common.placeholders import fill
from apps.common.words import naira_in_words, number_in_words
from apps.company.models import Company
from apps.tenants.models import LeaseFrequency

PERIOD_PHRASE = {
    LeaseFrequency.ANNUAL: "per annum",
    LeaseFrequency.BIANNUAL: "per half-year",
    LeaseFrequency.QUARTERLY: "per quarter",
    LeaseFrequency.MONTHLY: "per month",
}


def ordinal(day: int) -> str:
    suffix = "th" if 10 <= day % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(day % 10, "th")
    return f"{day}{suffix}"


def letter_date(value) -> str:
    """4th September, 2026"""
    return f"{ordinal(value.day)} {value:%B}, {value.year}"


def long_date(value) -> str:
    """28th day of August, 2027"""
    return f"{ordinal(value.day)} day of {value:%B}, {value.year}"


def unit_description(unit) -> str:
    kind = unit.get_type_display().lower()
    if unit.bedrooms:
        return f"{number_in_words(unit.bedrooms)} ({unit.bedrooms}) bedroom {kind}"
    return f"{kind} {unit.unit_label}"


def values_for(notice) -> dict:
    lease = notice.lease
    unit = lease.unit
    return {
        "signatory": Company.get().signatory_name,
        "unit_description": unit_description(unit),
        "current_words": naira_in_words(notice.current_rent),
        "current_figures": naira(notice.current_rent),
        "new_words": naira_in_words(notice.new_rent),
        "new_figures": naira(notice.new_rent),
        "period": PERIOD_PHRASE.get(lease.frequency, "per annum"),
        "effective_date": long_date(notice.effective_date),
        "pay_by_date": long_date(notice.pay_by_date),
        "tenant_name": lease.tenant.full_name,
        "property_name": unit.property.name,
        "unit_label": unit.unit_label,
    }


def render_body(notice) -> str:
    """The wording from Company details with this letter's details filled in."""
    return fill(Company.get().increase_letter_body, values_for(notice))


def paragraphs(body: str) -> list[str]:
    """Split on blank lines; single line breaks inside a paragraph are kept as spaces."""
    blocks = [b.strip() for b in (body or "").replace("\r\n", "\n").split("\n\n")]
    return [" ".join(line.strip() for line in b.split("\n")) for b in blocks if b]


def addressee_lines(notice) -> list[str]:
    lease = notice.lease
    unit = lease.unit
    lines = [lease.tenant.full_name.upper()]
    address = [line.strip() for line in unit.property.address.splitlines() if line.strip()]
    if address:
        address[0] = f"{unit.unit_label}, {address[0]}"
    lines += address
    area = unit.property.area
    if area and area.lower() not in " ".join(address).lower():
        lines.append(area)
    return lines
