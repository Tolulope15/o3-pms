"""Lease-expiry alerts: a daily email to staff listing leases that are about to end.

Each lease is warned about at most once per stage (default 180 and 120 days before it ends), so
running this as often as you like never repeats a warning. If email is not set up, nothing is
recorded and the same leases are listed again on the next run.
"""

import logging
from dataclasses import dataclass, field

from django.core.mail import EmailMessage
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.common.format import naira
from apps.company.models import Company
from apps.tenants.expiry import letter_state
from apps.tenants.models import Lease, LeaseStatus

from . import email
from .models import LeaseAlert

logger = logging.getLogger(__name__)


@dataclass
class AlertSummary:
    leases: int = 0
    sent: bool = False
    detail: str = ""
    items: list = field(default_factory=list)

    def as_dict(self) -> dict:
        return {"leases": self.leases, "sent": self.sent, "detail": self.detail}

    def as_text(self) -> str:
        if self.sent:
            return f"Lease-expiry alert sent for {self.leases} lease(s)."
        return self.detail or "No leases need an alert today."


def stage_for(days_left: int, first: int, second: int) -> int | None:
    """Which alert applies with this many days left: the closest one that has been reached."""
    if days_left < 0:
        return None
    if days_left <= second:
        return second
    if days_left <= first:
        return first
    return None


def _pending(today, first: int, second: int) -> list[tuple[Lease, int, int]]:
    leases = (
        Lease.objects.filter(status=LeaseStatus.ACTIVE, end_date__gte=today)
        .select_related("tenant", "unit__property")
        .prefetch_related("increase_notices")
        .order_by("end_date", "id")
    )
    pending = []
    for lease in leases:
        days_left = (lease.end_date - today).days
        stage = stage_for(days_left, first, second)
        if stage is None:
            continue
        already = LeaseAlert.objects.filter(
            lease=lease, days_before=stage, lease_end=lease.end_date
        ).exists()
        if not already:
            pending.append((lease, stage, days_left))
    return pending


def build_email(pending, company: Company) -> tuple[str, str]:
    subject = f"{len(pending)} lease(s) ending soon: {company.name}"
    lines = ["These leases are coming to an end:", ""]
    for lease, _stage, days_left in pending:
        lines += [
            f"- {lease.tenant.full_name}, {lease.unit.unit_label}, {lease.unit.property.name}",
            f"  Ends {lease.end_date:%d %B %Y} ({days_left} days). Rent {naira(lease.rent_amount)}"
            f" ({lease.get_frequency_display().lower()}); {letter_state(lease)}.",
        ]
    lines += [
        "",
        "Decide on renewal or a rent increase. In the system, open Letters > Rent-increase "
        "letters to prepare the notice.",
        "",
        company.name,
    ]
    return subject, "\n".join(lines)


def run_expiry_alerts(today=None) -> AlertSummary:
    today = today or timezone.localdate()
    company = Company.get()
    pending = _pending(today, company.expiry_alert_first_days, company.expiry_alert_second_days)
    summary = AlertSummary(leases=len(pending))
    if not pending:
        return summary
    to_address = company.alert_email or company.email
    if not to_address:
        summary.detail = "No alert email address: add one in Company details."
        return summary
    if not email.is_configured():
        summary.detail = "Email is not set up yet (add the EMAIL_HOST_USER and password)."
        return summary
    subject, body = build_email(pending, company)
    try:
        EmailMessage(subject=subject, body=body, to=[to_address]).send(fail_silently=False)
    except Exception as exc:  # noqa: BLE001 - try again tomorrow
        logger.exception("Lease-expiry alert failed")
        summary.detail = f"{type(exc).__name__}: {exc}"[:500]
        return summary
    for lease, stage, _days in pending:
        try:
            with transaction.atomic():
                LeaseAlert.objects.create(lease=lease, days_before=stage, lease_end=lease.end_date)
        except IntegrityError:
            pass  # recorded a moment ago by another run
    summary.sent = True
    return summary
