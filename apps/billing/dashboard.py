"""Numbers for the rent dashboard (spec 5.2).

Buckets (money still owing, from rent periods that are not paid or waived):
  Overdue              due before today, split by age: 1-30, 31-60, 61-90 and 90+ days
  Due in 7 days        due today up to 7 days from now
  Due in 8-30 days     due 8 to 30 days from now (kept separate so nothing is counted twice)
Plus money collected this month and this year (opening-balance entries are not new income).

The page also shows (when the user may see them) money spent, a month-by-month comparison of
rent collected against money spent, leases that are about to end, and spending against budget.
"""

from datetime import date, timedelta
from decimal import Decimal

from django.db.models import Count, DecimalField, ExpressionWrapper, F, Q, Sum
from django.db.models.functions import Coalesce, ExtractMonth
from django.utils import timezone

from apps.company.models import Company
from apps.expenses.budget import budget_summary
from apps.expenses.models import Expense
from apps.maintenance.models import PRIORITY_ORDER, MaintenanceRequest
from apps.properties.models import Property
from apps.tenants.expiry import expiring_leases, letter_state
from apps.tenants.models import RentSchedule

from .models import Payment, PaymentMethod

ZERO = Decimal("0")
BALANCE = ExpressionWrapper(
    F("amount_due") - F("amount_paid"), output_field=DecimalField(max_digits=14, decimal_places=2)
)


def _totals(qs) -> dict:
    return qs.aggregate(count=Count("id"), total=Coalesce(Sum(BALANCE), ZERO))


MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def _monthly(payments, expenses, year: int) -> list[dict]:
    """Rent collected and money spent in each month of the year, with bar widths (0-100)."""
    collected = dict(
        payments.filter(paid_on__year=year)
        .annotate(m=ExtractMonth("paid_on"))
        .values_list("m")
        .annotate(t=Sum("amount"))
    )
    spent = (
        dict(
            expenses.filter(spent_on__year=year)
            .annotate(m=ExtractMonth("spent_on"))
            .values_list("m")
            .annotate(t=Sum("amount"))
        )
        if expenses is not None
        else {}
    )
    biggest = max([*collected.values(), *spent.values(), ZERO]) or Decimal("1")
    rows = []
    for number, label in enumerate(MONTHS, start=1):
        got, out = collected.get(number, ZERO), spent.get(number, ZERO)
        rows.append(
            {
                "label": label,
                "collected": got,
                "spent": out,
                "collected_width": round(got * 100 / biggest),
                "spent_width": round(out * 100 / biggest),
            }
        )
    return rows


def build_dashboard(
    user,
    *,
    today=None,
    property_id=None,
    year=None,
    row_limit=300,
    include_expenses=True,
    include_leases=True,
    include_maintenance=True,
) -> dict:
    today = today or timezone.localdate()
    year = year or today.year
    owing = RentSchedule.objects.for_user(user).outstanding()
    payments = Payment.objects.for_user(user).exclude(method=PaymentMethod.OPENING)
    if property_id:
        owing = owing.filter(lease__unit__property_id=property_id)
        payments = payments.filter(schedule__lease__unit__property_id=property_id)

    day = timedelta(days=1)
    overdue = owing.filter(due_date__lt=today)
    ageing = [
        ("1–30 days", Q(due_date__lt=today, due_date__gte=today - 30 * day)),
        ("31–60 days", Q(due_date__lt=today - 30 * day, due_date__gte=today - 60 * day)),
        ("61–90 days", Q(due_date__lt=today - 60 * day, due_date__gte=today - 90 * day)),
        ("Over 90 days", Q(due_date__lt=today - 90 * day)),
    ]
    buckets = {
        "overdue": {"label": "Overdue", **_totals(overdue)},
        "due_7": {
            "label": "Due in 7 days",
            **_totals(owing.filter(due_date__gte=today, due_date__lte=today + 7 * day)),
        },
        "due_30": {
            "label": "Due in 8–30 days",
            **_totals(owing.filter(due_date__gte=today + 8 * day, due_date__lte=today + 30 * day)),
        },
    }
    month_total = payments.filter(paid_on__year=today.year, paid_on__month=today.month)
    year_total = payments.filter(paid_on__year=today.year)

    rows = list(
        owing.filter(due_date__lte=today + 30 * day)
        .select_related("lease__tenant", "lease__unit__property")
        .order_by("due_date", "lease__tenant__full_name")[:row_limit]
    )
    for row in rows:
        row.days_overdue = (today - row.due_date).days if row.due_date < today else 0
        row.days_until_due = (row.due_date - today).days if row.due_date >= today else 0

    expense_qs = None
    spent_year = spent_month = None
    budgets = None
    if include_expenses:
        expense_qs = Expense.objects.for_user(user)
        if property_id:
            expense_qs = expense_qs.filter(property_id=property_id)
        spent_year = expense_qs.filter(spent_on__year=today.year).aggregate(
            t=Coalesce(Sum("amount"), ZERO)
        )["t"]
        spent_month = expense_qs.filter(
            spent_on__year=today.year, spent_on__month=today.month
        ).aggregate(t=Coalesce(Sum("amount"), ZERO))["t"]
        budgets = budget_summary(user, year, property_id)

    ending = []
    if include_leases:
        company = Company.get()
        ending = list(
            expiring_leases(user, company.expiry_alert_first_days, today).prefetch_related(
                "increase_notices"
            )
        )
        if property_id:
            ending = [lease for lease in ending if lease.unit.property_id == property_id]
        for lease in ending:
            lease.days_left = (lease.end_date - today).days
            lease.letter_state = letter_state(lease)
            lease.has_letter = lease.increase_notices.exists()

    maintenance = None
    if include_maintenance:
        jobs = MaintenanceRequest.objects.for_user(user).active().select_related("property", "unit")
        if property_id:
            jobs = jobs.filter(property_id=property_id)
        jobs = sorted(
            jobs,
            key=lambda j: (PRIORITY_ORDER[j.priority], j.due_by or date.max, j.reported_on),
        )
        maintenance = {
            "open": len(jobs),
            "urgent": sum(1 for j in jobs if j.priority == "urgent"),
            "overdue": sum(1 for j in jobs if j.due_by and j.due_by < today),
            "jobs": jobs[:8],
            "more": max(len(jobs) - 8, 0),
        }

    collected_year = year_total.aggregate(t=Coalesce(Sum("amount"), ZERO))["t"]
    return {
        "today": today,
        "year": year,
        "years": list(range(today.year - 3, today.year + 2)),
        "monthly": _monthly(payments, expense_qs, year),
        "spent_month": spent_month,
        "spent_year": spent_year,
        "net_year": None if spent_year is None else collected_year - spent_year,
        "budgets": budgets,
        "ending_leases": ending,
        "maintenance": maintenance,
        "buckets": buckets,
        "ageing": [{"label": label, **_totals(overdue.filter(q))} for label, q in ageing],
        "collected_month": month_total.aggregate(t=Coalesce(Sum("amount"), ZERO))["t"],
        "collected_year": collected_year,
        "rows": rows,
        "rows_truncated": len(rows) == row_limit,
        "properties": Property.objects.for_user(user).order_by("name"),
        "selected_property": property_id,
    }
