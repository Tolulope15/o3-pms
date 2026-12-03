"""Sending a rent-increase letter to the tenant, by email (PDF attached) or WhatsApp."""

from django.conf import settings
from django.core.mail import EmailMessage
from django.db import transaction
from django.utils import timezone

from apps.common.format import naira
from apps.company.models import Company
from apps.letters.models import IncreaseNotice, NoticeStatus
from apps.letters.pdf import render_notice_pdf
from apps.letters.text import long_date

from . import email, whatsapp
from .models import Channel, Kind, Notification, Status
from .outcome import Outcome
from .service import _is_a_send_error


def _file_name(notice: IncreaseNotice) -> str:
    return f"Rent-increase-notice-{notice.effective_date:%Y-%m-%d}.pdf"


def build_email(notice: IncreaseNotice) -> tuple[str, str]:
    """Subject and plain-text body of the covering email."""
    lease = notice.lease
    company = Company.get()
    place = f"{lease.unit.unit_label}, {lease.unit.property.name}"
    lines = [
        f"Dear {lease.tenant.full_name},",
        "",
        f"Please find attached our letter of notice of increase in lease sum for {place}.",
        "",
        f"Present rent: {naira(notice.current_rent)}",
        f"New rent: {naira(notice.new_rent)}",
        f"Takes effect from: {long_date(notice.effective_date)}",
        "",
        "If you have any questions, please contact us.",
        "",
        "Yours faithfully,",
        company.signatory_name or company.name,
        company.name,
    ]
    if company.phone:
        lines.append(f"Tel: {company.phone}")
    return f"Notice of increase in lease sum: {place}", "\n".join(lines)


def _send_email(notice: IncreaseNotice) -> tuple[str, Outcome]:
    tenant = notice.lease.tenant
    if not tenant.email:
        return "", Outcome(False, "No email address on the tenant's record.")
    if not email.is_configured():
        return tenant.email, Outcome(
            False, "Email is not set up yet (add the EMAIL_HOST_USER and password)."
        )
    subject, body = build_email(notice)
    company = Company.get()
    try:
        message = EmailMessage(
            subject=subject,
            body=body,
            to=[tenant.email],
            reply_to=[company.email] if company.email else None,
        )
        message.attach(_file_name(notice), render_notice_pdf(notice), "application/pdf")
        message.send(fail_silently=False)
    except Exception as exc:  # noqa: BLE001 - report it in the log instead of crashing the page
        return tenant.email, Outcome(False, f"{type(exc).__name__}: {exc}"[:500])
    return tenant.email, Outcome(True)


def _send_whatsapp(notice: IncreaseNotice) -> tuple[str, Outcome]:
    tenant = notice.lease.tenant
    if not whatsapp.is_enabled():
        return "", Outcome(False, "WhatsApp is not switched on yet.")
    if not tenant.whatsapp_reminders:
        return "", Outcome(
            False, "The tenant has not agreed to WhatsApp messages (tick it on their record)."
        )
    number = whatsapp.normalise_number(tenant.whatsapp or tenant.phone)
    if not number:
        return "", Outcome(False, "The WhatsApp number on the tenant's record is not valid.")
    lease = notice.lease
    parameters = [
        tenant.full_name,
        f"{lease.unit.unit_label}, {lease.unit.property.name}",
        naira(notice.new_rent),
        long_date(notice.effective_date),
    ]
    return number, whatsapp.send_template(number, settings.WHATSAPP_TEMPLATE_INCREASE, parameters)


def send_notice(notice: IncreaseNotice, channel: str) -> Notification:
    """Send the letter once, record it in the message log, and mark it issued if it went."""
    if notice.status == NoticeStatus.WITHDRAWN:
        recipient, outcome = "", Outcome(False, "The tenant has not been sent a withdrawn letter.")
    elif channel == Channel.EMAIL:
        recipient, outcome = _send_email(notice)
    else:
        recipient, outcome = _send_whatsapp(notice)

    if outcome.ok:
        status = Status.SENT
    elif _is_a_send_error(outcome):
        status = Status.FAILED
    else:
        status = Status.NOT_SENT
    with transaction.atomic():
        row = Notification.objects.create(
            tenant=notice.lease.tenant,
            notice=notice,
            kind=Kind.INCREASE_LETTER,
            channel=channel,
            recipient=recipient,
            status=status,
            detail=outcome.detail,
            provider_message_id=outcome.message_id,
            manual=True,
            attempts=1,
            sent_at=timezone.now() if outcome.ok else None,
        )
        if outcome.ok and notice.status == NoticeStatus.DRAFT:
            notice.status = NoticeStatus.ISSUED
            notice.delivered_on = notice.delivered_on or timezone.localdate()
            notice.save()
    return row
