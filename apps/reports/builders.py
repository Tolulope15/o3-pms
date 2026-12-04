"""The reports. Every query starts from `for_user(user)`, so people only ever see their own
properties, and every builder returns a `Report` (see core.py)."""

import builtins
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from django.db.models import Count, Sum
from django.utils import timezone

from apps.billing.models import Payment, PaymentMethod
from apps.expenses.budget import budget_summary
from apps.expenses.models import Expense
from apps.maintenance.models import MaintenanceRequest
from apps.properties.models import Property, Unit, UnitStatus
from apps.tenants.expiry import expiring_leases, letter_state
from apps.tenants.models import Lease, LeaseStatus, RentSchedule

from .core import DATE, INT, MONEY, PERCENT, TEXT, Column, Report

ZERO = Decimal("0")
PERIODS_PER_YEAR = {"annual": 1, "biannual": 2, "quarterly": 4, "monthly": 12}


@dataclass
class Params:
    """What the filters on the page asked for, already checked."""

    user: object
    today: date
    property: Property | None = None
    start: date | None = None
    end: date | None = None
    year: int | None = None
    days: int = 180

    @builtins.property  # `property` is also a field name on this class
    def property_id(self):
        return self.property.pk if self.property else None

    def describe_range(self) -> str:
        return f"{self.start:%d %b %Y} to {self.end:%d %b %Y}"

    def describe_property(self) -> str:
        return self.property.name if self.property else "All properties"


def _sum(rows, index):
    return sum((row[index] or ZERO for row in rows), ZERO)


def rent_collected(p: Params) -> Report:
    payments = (
        Payment.objects.for_user(p.user)
        .exclude(method=PaymentMethod.OPENING)
        .filter(paid_on__gte=p.start, paid_on__lte=p.end)
        .select_related("schedule__lease__tenant", "schedule__lease__unit__property")
        .order_by("paid_on", "id")
    )
    if p.property:
        payments = payments.filter(schedule__lease__unit__property=p.property)
    rows = [
        [
            x.paid_on,
            x.schedule.lease.tenant.full_name,
            x.schedule.lease.unit.property.name,
            x.schedule.lease.unit.unit_label,
            x.schedule.due_date,
            x.get_method_display(),
            x.reference,
            x.amount,
        ]
        for x in payments
    ]
    columns = [
        Column("Date paid", DATE),
        Column("Tenant"),
        Column("Property"),
        Column("Unit"),
        Column("Rent due on", DATE),
        Column("Method"),
        Column("Reference"),
        Column("Amount", MONEY),
    ]
    return Report(
        "Rent collected",
        columns,
        rows,
        totals=["Total", "", "", "", "", "", "", _sum(rows, 7)],
        subtitle=f"{p.describe_property()} · {p.describe_range()}",
        notes=["Opening balances (rent paid before this system) are not counted as collected."],
    )


def arrears(p: Params) -> Report:
    schedule = (
        RentSchedule.objects.for_user(p.user)
        .outstanding()
        .filter(waived=False, due_date__lte=p.today, lease__status=LeaseStatus.ACTIVE)
        .select_related("lease__tenant", "lease__unit__property")
        .order_by("due_date", "id")
    )
    if p.property:
        schedule = schedule.filter(lease__unit__property=p.property)
    rows = []
    for x in schedule:
        if x.balance <= 0:
            continue
        rows.append(
            [
                x.lease.tenant.full_name,
                x.lease.unit.property.name,
                x.lease.unit.unit_label,
                x.due_date,
                (p.today - x.due_date).days,
                x.amount_due,
                x.amount_paid,
                x.balance,
            ]
        )
    columns = [
        Column("Tenant"),
        Column("Property"),
        Column("Unit"),
        Column("Was due on", DATE),
        Column("Days overdue", INT),
        Column("Rent due", MONEY),
        Column("Paid", MONEY),
        Column("Owing", MONEY),
    ]
    return Report(
        "Rent owing (arrears)",
        columns,
        rows,
        totals=["Total", "", "", "", "", _sum(rows, 5), _sum(rows, 6), _sum(rows, 7)],
        subtitle=f"{p.describe_property()} · as at {p.today:%d %b %Y}",
        notes=["Active leases only. Written-off (waived) amounts are not included."],
    )


def occupancy(p: Params) -> Report:
    units = Unit.objects.for_user(p.user)
    if p.property:
        units = units.filter(property=p.property)
    counts = {}
    for row in units.values("property__name", "status").annotate(n=Count("id")):
        entry = counts.setdefault(row["property__name"], {})
        entry[row["status"]] = row["n"]
    rows = []
    for name in sorted(counts):
        by_status = counts[name]
        total = sum(by_status.values())
        occupied = by_status.get(UnitStatus.OCCUPIED, 0)
        rows.append(
            [
                name,
                total,
                occupied,
                by_status.get(UnitStatus.VACANT, 0),
                by_status.get(UnitStatus.MAINTENANCE, 0),
                Decimal(occupied) * 100 / total if total else ZERO,
            ]
        )
    total_units = sum(r[1] for r in rows)
    total_occupied = sum(r[2] for r in rows)
    columns = [
        Column("Property"),
        Column("Units", INT),
        Column("Occupied", INT),
        Column("Vacant", INT),
        Column("Under maintenance", INT),
        Column("Occupancy", PERCENT),
    ]
    return Report(
        "Occupancy",
        columns,
        rows,
        totals=[
            "Total",
            total_units,
            total_occupied,
            sum(r[3] for r in rows),
            sum(r[4] for r in rows),
            Decimal(total_occupied) * 100 / total_units if total_units else ZERO,
        ],
        subtitle=p.describe_property(),
    )


def rent_roll(p: Params) -> Report:
    leases = (
        Lease.objects.for_user(p.user)
        .filter(status=LeaseStatus.ACTIVE)
        .select_related("tenant", "unit__property")
        .order_by("unit__property__name", "unit__unit_label")
    )
    if p.property:
        leases = leases.filter(unit__property=p.property)
    rows = []
    for lease in leases:
        per_year = PERIODS_PER_YEAR.get(lease.frequency, 1)
        rows.append(
            [
                lease.unit.property.name,
                lease.unit.unit_label,
                lease.tenant.full_name,
                lease.start_date,
                lease.end_date,
                lease.get_frequency_display(),
                lease.rent_amount,
                lease.service_charge,
                lease.rent_amount * per_year,
            ]
        )
    columns = [
        Column("Property"),
        Column("Unit"),
        Column("Tenant"),
        Column("Lease starts", DATE),
        Column("Lease ends", DATE),
        Column("Payment", TEXT),
        Column("Rent each time", MONEY),
        Column("Service charge", MONEY),
        Column("Rent per year", MONEY),
    ]
    return Report(
        "Rent roll (active leases)",
        columns,
        rows,
        totals=["Total", "", "", "", "", "", "", "", _sum(rows, 8)],
        subtitle=f"{p.describe_property()} · as at {p.today:%d %b %Y}",
        notes=[
            "Rent per year is the rent each time multiplied by how many times a year it is paid."
        ],
    )


def leases_ending(p: Params) -> Report:
    leases = expiring_leases(p.user, p.days, p.today).prefetch_related("increase_notices")
    if p.property:
        leases = leases.filter(unit__property=p.property)
    rows = [
        [
            lease.tenant.full_name,
            lease.unit.property.name,
            lease.unit.unit_label,
            lease.end_date,
            (lease.end_date - p.today).days,
            lease.rent_amount,
            letter_state(lease).capitalize(),
        ]
        for lease in leases
    ]
    columns = [
        Column("Tenant"),
        Column("Property"),
        Column("Unit"),
        Column("Lease ends", DATE),
        Column("Days left", INT),
        Column("Rent", MONEY),
        Column("Rent-increase letter"),
    ]
    return Report(
        "Leases ending soon",
        columns,
        rows,
        subtitle=f"{p.describe_property()} · ending within {p.days} days of {p.today:%d %b %Y}",
    )


def expenses_detail(p: Params) -> Report:
    expenses = (
        Expense.objects.for_user(p.user)
        .filter(spent_on__gte=p.start, spent_on__lte=p.end)
        .select_related("property", "unit", "category")
        .order_by("spent_on", "id")
    )
    if p.property:
        expenses = expenses.filter(property=p.property)
    rows = [
        [
            x.spent_on,
            x.property.name,
            x.unit.unit_label if x.unit else "",
            x.category.name,
            x.vendor,
            x.description,
            "Yes" if x.receipt else "No",
            x.amount,
        ]
        for x in expenses
    ]
    columns = [
        Column("Date", DATE),
        Column("Property"),
        Column("Unit"),
        Column("Category"),
        Column("Paid to"),
        Column("Description"),
        Column("Receipt"),
        Column("Amount", MONEY),
    ]
    return Report(
        "Expenses",
        columns,
        rows,
        totals=["Total", "", "", "", "", "", "", _sum(rows, 7)],
        subtitle=f"{p.describe_property()} · {p.describe_range()}",
    )


def expenses_summary(p: Params) -> Report:
    expenses = Expense.objects.for_user(p.user).filter(spent_on__gte=p.start, spent_on__lte=p.end)
    if p.property:
        expenses = expenses.filter(property=p.property)
    grouped = (
        expenses.values("property__name", "category__name", "category__sort_order")
        .annotate(n=Count("id"), total=Sum("amount"))
        .order_by("property__name", "category__sort_order", "category__name")
    )
    rows = [[g["property__name"], g["category__name"], g["n"], g["total"]] for g in grouped]
    columns = [
        Column("Property"),
        Column("Category"),
        Column("Number of items", INT),
        Column("Total", MONEY),
    ]
    return Report(
        "Expenses by property and category",
        columns,
        rows,
        totals=["Total", "", sum(r[2] for r in rows), _sum(rows, 3)],
        subtitle=f"{p.describe_property()} · {p.describe_range()}",
    )


STATE_TEXT = {"ok": "Within budget", "near": "Near the limit", "over": "Over budget"}


def budget_report(p: Params) -> Report:
    summary = budget_summary(p.user, p.year, p.property_id)
    rows = [
        [
            r["property"].name,
            r["category"].name,
            r["budget"],
            r["spent"],
            r["remaining"],
            r["percent"],
            STATE_TEXT.get(r["state"], "No budget set"),
        ]
        for r in summary["rows"]
    ]
    columns = [
        Column("Property"),
        Column("Category"),
        Column("Budget", MONEY),
        Column("Spent", MONEY),
        Column("Left", MONEY),
        Column("Used", PERCENT),
        Column("Status"),
    ]
    return Report(
        f"Budget against spending, {p.year}",
        columns,
        rows,
        totals=[
            "Total",
            "",
            summary["budget_total"],
            summary["spent_total"],
            summary["remaining"],
            summary["percent"],
            "",
        ],
        subtitle=f"{p.describe_property()} · calendar year {p.year}",
        notes=[
            "The total left is measured only against categories that have a budget; spending "
            "with no budget is listed separately as 'No budget set'."
        ],
    )


def maintenance(p: Params) -> Report:
    jobs = (
        MaintenanceRequest.objects.for_user(p.user)
        .filter(reported_on__gte=p.start, reported_on__lte=p.end)
        .select_related("property", "unit")
        .order_by("reported_on", "id")
    )
    if p.property:
        jobs = jobs.filter(property=p.property)
    rows = [
        [
            j.reference,
            j.reported_on,
            j.property.name,
            j.unit.unit_label if j.unit else "Common area",
            j.title,
            j.get_kind_display(),
            j.get_priority_display(),
            j.get_status_display(),
            j.assigned_to,
            j.completed_on,
            j.cost,
        ]
        for j in jobs
    ]
    columns = [
        Column("No."),
        Column("Reported", DATE),
        Column("Property"),
        Column("Unit"),
        Column("Job"),
        Column("Kind"),
        Column("Priority"),
        Column("Status"),
        Column("Assigned to"),
        Column("Fixed on", DATE),
        Column("Cost", MONEY),
    ]
    return Report(
        "Maintenance jobs",
        columns,
        rows,
        totals=["Total", "", "", "", "", "", "", "", "", "", _sum(rows, 10)],
        subtitle=f"{p.describe_property()} · reported {p.describe_range()}",
    )


@dataclass(frozen=True)
class Spec:
    slug: str
    title: str
    description: str
    build: callable
    needs: frozenset  # which filters the page shows: "range", "year", "days", "asof"
    permissions: tuple  # the user needs VIEW on every one of these


REPORTS = [
    Spec(
        "rent-collected",
        "Rent collected",
        "Every payment received in a period, with a total.",
        rent_collected,
        frozenset({"range"}),
        ("billing.payment",),
    ),
    Spec(
        "arrears",
        "Rent owing (arrears)",
        "Unpaid rent that has fallen due, oldest first.",
        arrears,
        frozenset(),
        ("tenants.rentschedule",),
    ),
    Spec(
        "occupancy",
        "Occupancy",
        "Occupied, vacant and under-maintenance units per property.",
        occupancy,
        frozenset(),
        ("properties.unit",),
    ),
    Spec(
        "rent-roll",
        "Rent roll",
        "Every active lease with its rent and the rent per year.",
        rent_roll,
        frozenset(),
        ("tenants.lease",),
    ),
    Spec(
        "leases-ending",
        "Leases ending soon",
        "Active leases ending within the chosen number of days, and their letter status.",
        leases_ending,
        frozenset({"days"}),
        ("tenants.lease",),
    ),
    Spec(
        "expenses",
        "Expenses",
        "Every expense in a period, with receipt status and a total.",
        expenses_detail,
        frozenset({"range"}),
        ("expenses.expense",),
    ),
    Spec(
        "expenses-summary",
        "Expenses by category",
        "Money spent per property and category in a period.",
        expenses_summary,
        frozenset({"range"}),
        ("expenses.expense",),
    ),
    Spec(
        "budget",
        "Budget against spending",
        "For a year: budget, spent, what is left and a warning when over.",
        budget_report,
        frozenset({"year"}),
        ("expenses.budget", "expenses.expense"),
    ),
    Spec(
        "maintenance",
        "Maintenance jobs",
        "Jobs reported in a period, their status and cost.",
        maintenance,
        frozenset({"range"}),
        ("maintenance.maintenancerequest",),
    ),
]
BY_SLUG = {spec.slug: spec for spec in REPORTS}


def default_params(user, today=None) -> Params:
    today = today or timezone.localdate()
    return Params(
        user=user,
        today=today,
        start=date(today.year, 1, 1),
        end=today,
        year=today.year,
    )


__all__ = ["BY_SLUG", "REPORTS", "Params", "Spec", "default_params"]
