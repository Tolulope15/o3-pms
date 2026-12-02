"""Turn a lease into its rent schedule (spec 5.2: "generates its rent schedule for the whole term").

Rules
-----
- One entry per payment period, counted from the lease start date by the lease frequency
  (annual 12 months, biannual 6, quarterly 3, monthly 1). Periods are anchored to the start date,
  so a lease starting on 31 January keeps landing on month ends instead of drifting.
- Rent falls due on the first day of each period plus `settings.RENT_DUE_OFFSET_DAYS`.
- Amount per period is the lease rent plus the service charge.
- A period starts only if it begins before the lease end date. If the last period is shorter than
  a full one it still carries the full amount; an Admin can edit that entry by hand.
- Re-running is safe. Entries that have payments, were waived or were edited by hand are never
  changed or removed; everything else is brought in line with the lease.
"""

import calendar
from dataclasses import dataclass
from datetime import date, timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from .models import LeaseFrequency, LeaseStatus, RentSchedule

STEP_MONTHS = {
    LeaseFrequency.ANNUAL: 12,
    LeaseFrequency.BIANNUAL: 6,
    LeaseFrequency.QUARTERLY: 3,
    LeaseFrequency.MONTHLY: 1,
}


@dataclass(frozen=True)
class Period:
    start: date
    end: date
    due: date
    amount: object  # Decimal


def add_months(start: date, months: int) -> date:
    """`start` plus whole months, clamped to the month's last day (31 Jan + 1 month = 28/29 Feb)."""
    index = start.month - 1 + months
    year, month = start.year + index // 12, index % 12 + 1
    return date(year, month, min(start.day, calendar.monthrange(year, month)[1]))


def build_periods(lease) -> list[Period]:
    step = STEP_MONTHS[lease.frequency]
    amount = lease.rent_amount + lease.service_charge
    periods, k = [], 0
    while True:
        start = add_months(lease.start_date, k * step)
        if start >= lease.end_date:
            break
        next_start = add_months(lease.start_date, (k + 1) * step)
        end = min(next_start - timedelta(days=1), lease.end_date)
        due = start + timedelta(days=settings.RENT_DUE_OFFSET_DAYS)
        periods.append(Period(start, end, due, amount))
        k += 1
    return periods


def _untouched(row: RentSchedule) -> bool:
    return not row.is_manual and not row.waived and row.amount_paid == 0


@transaction.atomic
def sync_schedule(lease, *, today=None, log=True) -> dict:
    """Bring the lease's schedule in line with its terms. Returns counts of what changed."""
    today = today or timezone.localdate()
    existing = {row.period_start: row for row in RentSchedule.objects.filter(lease=lease)}
    to_create, to_update, to_delete = [], [], []

    if lease.status == LeaseStatus.ACTIVE:
        desired = {p.start: p for p in build_periods(lease)}
        for start, period in desired.items():
            if start not in existing:
                row = RentSchedule(
                    lease=lease,
                    period_start=period.start,
                    period_end=period.end,
                    due_date=period.due,
                    amount_due=period.amount,
                )
                row.status = row.compute_status()
                to_create.append(row)
        for start, row in existing.items():
            period = desired.get(start)
            if not _untouched(row):
                continue
            if period is None:
                to_delete.append(row.pk)
            elif (row.period_end, row.due_date, row.amount_due) != (
                period.end,
                period.due,
                period.amount,
            ):
                row.period_end, row.due_date, row.amount_due = period.end, period.due, period.amount
                row.status = row.compute_status()
                row.updated_at = timezone.now()
                to_update.append(row)
    else:
        # Ended or terminated: future rent is no longer owed. Past entries (arrears) stay.
        to_delete = [r.pk for r in existing.values() if _untouched(r) and r.due_date >= today]

    if to_create:
        RentSchedule.objects.bulk_create(to_create)
    if to_update:
        RentSchedule.objects.bulk_update(
            to_update, ["period_end", "due_date", "amount_due", "status", "updated_at"]
        )
    if to_delete:
        RentSchedule.objects.filter(pk__in=to_delete).delete()

    counts = {"created": len(to_create), "updated": len(to_update), "removed": len(to_delete)}
    if log and any(counts.values()):
        from apps.audit.models import AuditAction
        from apps.audit.signals import write_log

        total = RentSchedule.objects.filter(lease=lease).count()
        summary = ", ".join(f"{n} {word}" for word, n in counts.items() if n)
        write_log(
            lease,
            AuditAction.UPDATE,
            {"rent_schedule": {"old": None, "new": f"{summary} (now {total} entries)"}},
        )
    return counts
