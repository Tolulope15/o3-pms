"""Portal sign-in. Kept apart from Django's own login so a tenant can never become a staff user.

The portal remembers who is signed in with three keys in the session. The account is re-read from
the database on every request, so switching an account off takes effect straight away.
"""

import time
from functools import wraps

from django.shortcuts import redirect
from django.urls import reverse
from django.views.decorators.cache import never_cache

from .models import PortalAccount

ACCOUNT_KEY = "portal_account_id"
STARTED_KEY = "portal_started"
SEEN_KEY = "portal_seen"
IDLE_SECONDS = 30 * 60  # signed out after 30 minutes of doing nothing
MAX_SECONDS = 12 * 60 * 60  # and never signed in for more than 12 hours at a time


def sign_in(request, account: PortalAccount) -> None:
    request.session.cycle_key()  # a fresh session id, so an old one cannot be reused
    now = int(time.time())
    request.session[ACCOUNT_KEY] = account.pk
    request.session[STARTED_KEY] = now
    request.session[SEEN_KEY] = now
    account.register_success()


def sign_out(request) -> None:
    # Only the portal keys: if a staff member is signed in on the same browser, leave them be.
    for key in (ACCOUNT_KEY, STARTED_KEY, SEEN_KEY):
        request.session.pop(key, None)


def current_account(request) -> PortalAccount | None:
    account_id = request.session.get(ACCOUNT_KEY)
    if not account_id:
        return None
    now = int(time.time())
    started = request.session.get(STARTED_KEY, 0)
    seen = request.session.get(SEEN_KEY, 0)
    if now - seen > IDLE_SECONDS or now - started > MAX_SECONDS:
        sign_out(request)
        return None
    account = (
        PortalAccount.objects.select_related("tenant").filter(pk=account_id, is_active=True).first()
    )
    if account is None or not account.has_password:
        sign_out(request)
        return None
    request.session[SEEN_KEY] = now
    return account


def portal_login_required(view):
    @wraps(view)
    @never_cache  # money and personal details must never sit in a browser cache
    def wrapper(request, *args, **kwargs):
        account = current_account(request)
        if account is None:
            return redirect(reverse("portal:login"))
        request.portal_account = account
        request.portal_tenant = account.tenant
        return view(request, *args, **kwargs)

    return wrapper
