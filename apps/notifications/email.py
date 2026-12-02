"""Invoice and reminder emails, with the invoice PDF attached."""

from django.conf import settings
from django.core.mail import EmailMessage
from django.utils import timezone

from apps.billing.pdf import render_invoice_pdf
from apps.common.format import naira
from apps.company.models import Company

from .models import Kind
from .outcome import Outcome


def is_configured() -> bool:
    return settings.EMAIL_ENABLED


def _day(value) -> str:
    return f"{value.day} {value:%B %Y}"


def when_phrase(due_date, today) -> str:
    days = (due_date - today).days
    if days > 1:
        return f"is due on {_day(due_date)} ({days} days from now)"
    if days == 1:
        return f"is due tomorrow, {_day(due_date)}"
    if days == 0:
        return f"is due today, {_day(due_date)}"
    late = -days
    return f"was due on {_day(due_date)} and is now {late} day{'s' if late != 1 else ''} overdue"


def build_message(invoice, kind: str, today=None) -> tuple[str, str]:
    """Subject and plain-text body for one invoice email."""
    today = today or timezone.localdate()
    schedule = invoice.schedule
    lease = schedule.lease
    unit = lease.unit
    company = Company.get()
    due = when_phrase(schedule.due_date, today)

    if kind == Kind.OVERDUE:
        subject = f"Rent overdue: {unit.unit_label}, {unit.property.name}"
    elif kind == Kind.INVOICE:
        subject = f"Invoice {invoice.number} from {company.name}"
    else:
        subject = f"Rent reminder: {unit.unit_label}, {unit.property.name}"

    lines = [
        f"Dear {lease.tenant.full_name},",
        "",
        f"Your rent for {unit.unit_label}, {unit.property.name} {due}. "
        "Your invoice is attached to this email.",
        "",
        f"Invoice number: {invoice.number}",
        f"Rent period: {_day(schedule.period_start)} to {_day(schedule.period_end)}",
        f"Invoice total: {naira(invoice.amount)}",
    ]
    if schedule.amount_paid > 0:
        lines.append(f"Paid so far: {naira(schedule.amount_paid)}")
    lines.append(f"Balance due: {naira(schedule.balance)}")
    lines.append("")
    if company.bank_name and company.account_number:
        lines += [
            "How to pay (bank transfer):",
            f"  Bank: {company.bank_name}",
            f"  Account name: {company.account_name or company.name}",
            f"  Account number: {company.account_number}",
            f"  Please use {invoice.number} as the payment reference.",
            "",
        ]
    lines += [
        "If you have already paid, please send us your proof of payment and ignore this reminder.",
        "",
        "Thank you,",
        company.name,
    ]
    if company.phone:
        lines.append(f"Tel: {company.phone}")
    return subject, "\n".join(lines)


def send_invoice_email(invoice, kind: str, to_address: str, today=None) -> Outcome:
    subject, body = build_message(invoice, kind, today)
    company = Company.get()
    try:
        message = EmailMessage(
            subject=subject,
            body=body,
            to=[to_address],
            reply_to=[company.email] if company.email else None,
        )
        message.attach(f"{invoice.number}.pdf", render_invoice_pdf(invoice), "application/pdf")
        message.send(fail_silently=False)
    except Exception as exc:  # noqa: BLE001 - one bad send must not stop the rest of the batch
        return Outcome(False, f"{type(exc).__name__}: {exc}"[:500])
    return Outcome(True)
