"""Leases that are about to end: used by the alerts, the dashboard and the lease list."""

from datetime import timedelta

from django.utils import timezone

from apps.letters.models import NoticeStatus

from .models import Lease, LeaseStatus


def expiring_leases(user, within_days: int, today=None):
    """Active leases (the ones this user may see) that end within `within_days`, soonest first."""
    today = today or timezone.localdate()
    return (
        Lease.objects.for_user(user)
        .filter(
            status=LeaseStatus.ACTIVE,
            end_date__gte=today,
            end_date__lte=today + timedelta(days=within_days),
        )
        .select_related("tenant", "unit__property")
        .order_by("end_date", "tenant__full_name")
    )


def letter_state(lease: Lease) -> str:
    notices = [n for n in lease.increase_notices.all() if n.status != NoticeStatus.WITHDRAWN]
    if not notices:
        return "no increase letter yet"
    latest = max(notices, key=lambda n: n.pk)
    return f"increase letter: {latest.get_status_display().lower()}"
