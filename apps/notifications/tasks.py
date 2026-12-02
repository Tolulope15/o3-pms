from celery import shared_task

from .service import run_reminders


@shared_task(name="apps.notifications.tasks.send_due_reminders")
def send_due_reminders() -> dict:
    """The daily job: create invoices that are coming due and send the reminders for today."""
    return run_reminders().as_dict()
