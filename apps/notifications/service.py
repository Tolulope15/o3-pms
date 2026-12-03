"""Decides who gets which invoice or reminder, sends it, and keeps the Message log.

The daily job is `run_reminders()`. It is safe to run as often as you like: a message that was
sent is never sent again, one that failed or could not be sent is tried again next time.
"""

import logging
from dataclasses import dataclass
from datetime import timedelta

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.billing.models import Invoice
from apps.common.format import naira
from apps.tenants.models import LeaseStatus, RentSchedule

from . import email, whatsapp
from .models import Channel, Kind, Notification, Status
from .outcome import Outcome

logger = logging.getLogger(__name__)

# Smallest first: with 5 days to go the 7-day reminder applies, not the 14 or 30.
REMINDER_STEPS = ((7, Kind.BEFORE_7), (14, Kind.BEFORE_14), (30, Kind.BEFORE_30))
CHANNELS = (Channel.EMAIL, Channel.WHATSAPP)


@dataclass
class RunSummary:
    invoices_created: int = 0
    sent: int = 0
    failed: int = 0
    not_sent: int = 0
    errors: int = 0

    def as_dict(self) -> dict:
        return dict(self.__dict__)

    def as_text(self) -> str:
        return (
            f"{self.invoices_created} invoice(s) created, {self.sent} message(s) sent, "
            f"{self.failed} failed, {self.not_sent} not sent, {self.errors} error(s)."
        )


def kind_for(schedule: RentSchedule, today) -> str | None:
    """Which reminder (if any) applies to this rent period today."""
    days = (schedule.due_date - today).days
    if days < 0:
        return Kind.OVERDUE if -days <= settings.OVERDUE_NOTICE_WINDOW_DAYS else None
    for limit, kind in REMINDER_STEPS:
        if days <= limit:
            return kind
    return None


def get_or_create_invoice(schedule: RentSchedule, user=None) -> tuple[Invoice, bool]:
    """The live invoice for a rent period, made now if there is none yet."""
    existing = Invoice.objects.live().filter(schedule=schedule).first()
    if existing:
        return existing, False
    try:
        with transaction.atomic():
            invoice = Invoice.objects.create(
                schedule=schedule, amount=schedule.amount_due, created_by=user
            )
        return invoice, True
    except IntegrityError:  # someone else made it a moment ago
        return Invoice.objects.live().get(schedule=schedule), False


def _whatsapp_parameters(invoice: Invoice) -> list[str]:
    schedule = invoice.schedule
    lease = schedule.lease
    due = schedule.due_date
    return [
        lease.tenant.full_name,
        naira(schedule.balance),
        f"{lease.unit.unit_label}, {lease.unit.property.name}",
        f"{due.day} {due:%b %Y}",
        invoice.number,
    ]


def _attempt(invoice: Invoice, kind: str, channel: str, today) -> tuple[str, Outcome]:
    """Work out the recipient and try to send. Returns (recipient, outcome)."""
    tenant = invoice.schedule.lease.tenant
    if channel == Channel.EMAIL:
        if not tenant.email_reminders:
            return "", Outcome(False, "The tenant has switched emails off.")
        if not tenant.email:
            return "", Outcome(False, "No email address on the tenant's record.")
        if not email.is_configured():
            return tenant.email, Outcome(
                False, "Email is not set up yet (add the EMAIL_HOST_USER and password)."
            )
        return tenant.email, email.send_invoice_email(invoice, kind, tenant.email, today)

    if not whatsapp.is_enabled():
        return "", Outcome(False, "WhatsApp is not switched on yet.")
    if not tenant.whatsapp_reminders:
        return "", Outcome(
            False, "The tenant has not agreed to WhatsApp messages (tick it on their record)."
        )
    number = whatsapp.normalise_number(tenant.whatsapp or tenant.phone)
    if not number:
        return "", Outcome(False, "The WhatsApp number on the tenant's record is not valid.")
    template = (
        settings.WHATSAPP_TEMPLATE_OVERDUE
        if kind == Kind.OVERDUE
        else settings.WHATSAPP_TEMPLATE_REMINDER
    )
    return number, whatsapp.send_template(number, template, _whatsapp_parameters(invoice))


def _skip_silently(invoice: Invoice, channel: str) -> bool:
    """Automatic messages are not logged for a channel the tenant or the system has not opted in
    to: there is nothing to retry and nothing to tell anyone."""
    tenant = invoice.schedule.lease.tenant
    if channel == Channel.WHATSAPP:
        return not (whatsapp.is_enabled() and tenant.whatsapp_reminders)
    return not tenant.email_reminders


def deliver(
    invoice: Invoice, kind: str, channel: str, *, manual: bool = False, today=None
) -> tuple[Notification | None, bool]:
    """Send one message and record it. Returns (log row, whether a send was attempted)."""
    today = today or timezone.localdate()
    schedule = invoice.schedule
    tenant = schedule.lease.tenant
    if not manual and _skip_silently(invoice, channel):
        return None, False

    with transaction.atomic():
        if manual:
            row = Notification.objects.create(
                tenant=tenant, schedule=schedule, invoice=invoice, kind=kind, channel=channel,
                manual=True,
            )  # fmt: skip
        else:
            row, _ = Notification.objects.select_for_update().get_or_create(
                schedule=schedule,
                kind=kind,
                channel=channel,
                manual=False,
                defaults={"tenant": tenant, "invoice": invoice},
            )
            if row.status == Status.SENT:
                return row, False  # already done, possibly by a run that finished a moment ago
            row.invoice = invoice

        recipient, outcome = _attempt(invoice, kind, channel, today)
        row.recipient = recipient
        row.attempts += 1
        row.detail = outcome.detail
        row.provider_message_id = outcome.message_id
        if outcome.ok:
            row.status, row.sent_at = Status.SENT, timezone.now()
        elif _is_a_send_error(outcome):
            row.status = Status.FAILED
        else:
            row.status = Status.NOT_SENT
        row.save()
    return row, True


def _is_a_send_error(outcome: Outcome) -> bool:
    """A real attempt that went wrong (as opposed to a message we knew we could not send)."""
    return bool(outcome.detail) and not outcome.detail.startswith(
        (
            "The tenant",
            "No email address",
            "Email is not set up",
            "WhatsApp is not switched on",
            "The WhatsApp number",
            "The tenant has not been sent",
        )
    )


def send_invoice(invoice: Invoice, channel: str, today=None) -> Notification:
    """Send an invoice by hand (the admin button). Always logs, even when it cannot be sent."""
    row, _ = deliver(invoice, Kind.INVOICE, channel, manual=True, today=today)
    return row


def run_reminders(today=None) -> RunSummary:
    """Create due invoices and send the reminder that applies today to every unpaid rent period."""
    today = today or timezone.localdate()
    summary = RunSummary()
    window = settings.OVERDUE_NOTICE_WINDOW_DAYS
    candidates = (
        RentSchedule.objects.outstanding()
        .filter(
            waived=False,
            lease__status=LeaseStatus.ACTIVE,
            due_date__lte=today + timedelta(days=30),
            due_date__gte=today - timedelta(days=window),
        )
        .select_related("lease__tenant", "lease__unit__property")
        .order_by("due_date", "id")
    )
    for schedule in candidates:
        kind = kind_for(schedule, today)
        if kind is None or schedule.balance <= 0:
            continue
        try:
            invoice, created = get_or_create_invoice(schedule)
            summary.invoices_created += created
            for channel in CHANNELS:
                row, attempted = deliver(invoice, kind, channel, today=today)
                if not attempted:
                    continue
                if row.status == Status.SENT:
                    summary.sent += 1
                elif row.status == Status.FAILED:
                    summary.failed += 1
                else:
                    summary.not_sent += 1
        except Exception:  # noqa: BLE001 - keep going: one bad record must not stop everyone else
            logger.exception("Reminder failed for rent period %s", schedule.pk)
            summary.errors += 1
    return summary
