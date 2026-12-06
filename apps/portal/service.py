"""Inviting a tenant, and sending (or re-sending) the link that lets them choose a password."""

from datetime import timedelta

from django.conf import settings
from django.core.mail import EmailMessage
from django.urls import reverse
from django.utils import timezone

from apps.company.models import Company
from apps.notifications import email as email_setup
from apps.notifications.outcome import Outcome

from .models import INVITE_DAYS, RESET_HOURS, PortalAccount


class CannotInvite(Exception):
    """Raised with a message that is safe to show to staff."""


def link_for(account: PortalAccount, raw_token: str) -> str:
    path = reverse("portal:use-link", args=[account.pk, raw_token])
    return f"{settings.SITE_URL}{path}"


def _send(account: PortalAccount, subject: str, lines: list[str]) -> Outcome:
    if not email_setup.is_configured():
        return Outcome(False, "Email is not set up yet (add the EMAIL_HOST_USER and password).")
    company = Company.get()
    try:
        EmailMessage(
            subject=subject,
            body="\n".join(lines),
            to=[account.email],
            reply_to=[company.email] if company.email else None,
        ).send(fail_silently=False)
    except Exception as exc:  # noqa: BLE001 - tell staff what went wrong instead of crashing
        return Outcome(False, f"{type(exc).__name__}: {exc}"[:300])
    return Outcome(True)


def send_invitation(account: PortalAccount, raw_token: str) -> Outcome:
    company = Company.get()
    return _send(
        account,
        f"Your {company.name} tenant portal",
        [
            f"Dear {account.tenant.full_name},",
            "",
            f"{company.name} has set up a tenant portal for you, where you can see your rent,",
            "invoices, receipts and lease, and report any fault in your flat.",
            "",
            f"Choose your password here (the link works for {INVITE_DAYS} days):",
            link_for(account, raw_token),
            "",
            f"Then sign in with this email address: {account.email}",
            "",
            company.name,
        ],
    )


def send_reset(account: PortalAccount, raw_token: str) -> Outcome:
    company = Company.get()
    return _send(
        account,
        f"Reset your {company.name} portal password",
        [
            f"Dear {account.tenant.full_name},",
            "",
            f"Someone asked to reset the password for your {company.name} tenant portal.",
            f"If it was you, choose a new password here (the link works for {RESET_HOURS} hours):",
            link_for(account, raw_token),
            "",
            "If it was not you, ignore this email. Your password has not changed.",
        ],
    )


def invite(tenant, user=None) -> tuple[PortalAccount, str, Outcome]:
    """Create (or re-invite) the tenant's portal login and email them a link.

    Returns the account, the link, and the result of the email. If email is not set up, staff
    can still hand the link to the tenant themselves.
    """
    address = (tenant.email or "").strip().lower()
    if not address:
        raise CannotInvite(f"{tenant.full_name} has no email address. Add one first.")
    taken = PortalAccount.objects.filter(email=address).exclude(tenant=tenant).first()
    if taken:
        raise CannotInvite(
            f"The email {address} is already used for {taken.tenant.full_name}'s portal login."
        )
    account = PortalAccount.objects.filter(tenant=tenant).first()
    if account is None:
        account = PortalAccount(tenant=tenant, created_by=user)
    account.email = address
    account.is_active = True
    account.failed_logins = 0
    account.locked_until = None
    account.invited_at = timezone.now()
    account.save()
    raw = account.new_token(timedelta(days=INVITE_DAYS))
    return account, link_for(account, raw), send_invitation(account, raw)


def switch_off(tenant) -> bool:
    """Lock the tenant out and kill any link that is still out there."""
    account = PortalAccount.objects.filter(tenant=tenant).first()
    if account is None:
        return False
    account.is_active = False
    account.token_hash = ""
    account.token_expires = None
    account.save(update_fields=["is_active", "token_hash", "token_expires"])
    return True


def request_reset(email: str) -> None:
    """Send a reset link if (and only if) the address belongs to a usable portal login."""
    account = (
        PortalAccount.objects.select_related("tenant")
        .filter(email=(email or "").strip().lower(), is_active=True)
        .first()
    )
    if account is None or not account.can_ask_for_new_link:
        return  # the caller shows the same message either way
    raw = account.new_token(timedelta(hours=RESET_HOURS))
    send_reset(account, raw)
