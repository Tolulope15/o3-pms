"""What a tenant may see. Every query here starts from the signed-in tenant and nothing else."""

from dataclasses import dataclass
from decimal import Decimal

from django.db.models import Prefetch, Sum
from django.db.models.functions import Coalesce
from django.utils import timezone

from apps.billing.models import Invoice, Payment, PaymentMethod
from apps.letters.models import IncreaseNotice, NoticeStatus
from apps.maintenance.models import MaintenanceRequest
from apps.tenants.models import Lease, LeaseStatus, RentSchedule

ROWS_SHOWN = 60
DAILY_FAULT_LIMIT = 5


@dataclass
class Summary:
    overdue: Decimal
    overdue_count: int
    next_row: RentSchedule | None
    outstanding: Decimal


def leases(tenant):
    return Lease.objects.filter(tenant=tenant).select_related("unit__property")


def current_lease(tenant) -> Lease | None:
    return leases(tenant).filter(status=LeaseStatus.ACTIVE).first()


def rent_rows(tenant):
    live = Prefetch("invoices", queryset=Invoice.objects.live(), to_attr="live_invoices")
    return (
        RentSchedule.objects.filter(lease__tenant=tenant)
        .select_related("lease__unit__property")
        .prefetch_related(live)
        .order_by("-due_date", "-id")
    )


def summary(tenant, today=None) -> Summary:
    today = today or timezone.localdate()
    owing = RentSchedule.objects.filter(lease__tenant=tenant).outstanding()
    overdue_rows = list(owing.filter(due_date__lt=today))
    next_row = owing.filter(due_date__gte=today).order_by("due_date").first()
    return Summary(
        overdue=sum((r.balance for r in overdue_rows), Decimal("0")),
        overdue_count=len(overdue_rows),
        next_row=next_row,
        outstanding=sum((r.balance for r in owing), Decimal("0")),
    )


def payments(tenant):
    return (
        Payment.objects.filter(schedule__lease__tenant=tenant)
        .select_related("schedule__lease__unit__property")
        .order_by("-paid_on", "-id")
    )


def total_paid(tenant) -> Decimal:
    return payments(tenant).aggregate(t=Coalesce(Sum("amount"), Decimal("0")))["t"]


def receipt_payments(tenant):
    """Only real receipts: opening-balance entries never had one."""
    return payments(tenant).exclude(method=PaymentMethod.OPENING).exclude(receipt_number=None)


def notices(tenant):
    """Letters the tenant has actually been given. Drafts and withdrawn letters stay private."""
    return IncreaseNotice.objects.filter(
        lease__tenant=tenant, status__in=[NoticeStatus.ISSUED, NoticeStatus.ACKNOWLEDGED]
    ).select_related("lease__unit__property")


def faults(tenant):
    return MaintenanceRequest.objects.filter(reported_by_tenant=tenant).select_related(
        "property", "unit"
    )


def faults_reported_today(tenant) -> int:
    return faults(tenant).filter(created_at__date=timezone.localdate()).count()
