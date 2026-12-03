from celery import shared_task

from .alerts import run_expiry_alerts
from .service import run_reminders


@shared_task(name="apps.notifications.tasks.send_due_reminders")
def send_due_reminders() -> dict:
    """The daily job: create invoices that are coming due and send the reminders for today."""
    return run_reminders().as_dict()


@shared_task(name="apps.notifications.tasks.send_lease_expiry_alerts")
def send_lease_expiry_alerts() -> dict:
    """The daily job: email staff the leases that are about to end."""
    return run_expiry_alerts().as_dict()
