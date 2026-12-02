"""Numbers for the rent dashboard (spec 5.2).

Buckets (money still owing, from rent periods that are not paid or waived):
  Overdue              due before today, split by age: 1-30, 31-60, 61-90 and 90+ days
  Due in 7 days        due today up to 7 days from now
  Due in 8-30 days     due 8 to 30 days from now (kept separate so nothing is counted twice)
Plus money collected this month and this year (opening-balance entries are not new income).
"""

from datetime import timedelta
from decimal import Decimal

from django.db.models import Count, DecimalField, ExpressionWrapper, F, Q, Sum
from django.db.models.functions import Coalesce
from django.utils import timezone

from apps.properties.models import Property
from apps.tenants.models import RentSchedule

from .models import Payment, PaymentMethod

ZERO = Decimal("0")
BALANCE = ExpressionWrapper(
    F("amount_due") - F("amount_paid"), output_field=DecimalField(max_digits=14, decimal_places=2)
)


def _totals(qs) -> dict:
    return qs.aggregate(count=Count("id"), total=Coalesce(Sum(BALANCE), ZERO))


def build_dashboard(user, *, today=None, property_id=None, row_limit=300) -> dict:
    today = today or timezone.localdate()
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

    return {
        "today": today,
        "buckets": buckets,
        "ageing": [{"label": label, **_totals(overdue.filter(q))} for label, q in ageing],
        "collected_month": month_total.aggregate(t=Coalesce(Sum("amount"), ZERO))["t"],
        "collected_year": year_total.aggregate(t=Coalesce(Sum("amount"), ZERO))["t"],
        "rows": rows,
        "rows_truncated": len(rows) == row_limit,
        "properties": Property.objects.for_user(user).order_by("name"),
        "selected_property": property_id,
    }
