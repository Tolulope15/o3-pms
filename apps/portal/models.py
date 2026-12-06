import hashlib
import secrets
from datetime import timedelta

from django.conf import settings
from django.contrib.auth.hashers import check_password, make_password
from django.db import models
from django.utils import timezone

INVITE_DAYS = 7
RESET_HOURS = 2
MAX_FAILED_LOGINS = 5
LOCK_MINUTES = 10
RESET_REQUEST_GAP_MINUTES = 5


def _hash(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


class PortalAccount(models.Model):
    """A tenant's login to the portal.

    Deliberately NOT a Django user: portal people have no role, no staff flag and no way into the
    admin, so a mistake here can never give a tenant staff access.
    """

    tenant = models.OneToOneField(
        "tenants.Tenant", on_delete=models.CASCADE, related_name="portal_account"
    )
    email = models.EmailField(unique=True, help_text="The tenant signs in with this address.")
    password = models.CharField(max_length=128, blank=True, editable=False)
    is_active = models.BooleanField(
        default=True, help_text="Untick (or use 'Switch off portal access') to lock the tenant out."
    )
    invited_at = models.DateTimeField(null=True, blank=True, editable=False)
    token_hash = models.CharField(max_length=64, blank=True, editable=False)
    token_expires = models.DateTimeField(null=True, blank=True, editable=False)
    token_issued_at = models.DateTimeField(null=True, blank=True, editable=False)
    last_login = models.DateTimeField(null=True, blank=True, editable=False)
    failed_logins = models.PositiveSmallIntegerField(default=0, editable=False)
    locked_until = models.DateTimeField(null=True, blank=True, editable=False)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        editable=False,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["tenant__full_name"]

    def __str__(self) -> str:
        return f"Portal login for {self.tenant}"

    def save(self, *args, **kwargs):
        self.email = (self.email or "").strip().lower()
        super().save(*args, **kwargs)

    # --- password -------------------------------------------------------------------------------

    @property
    def has_password(self) -> bool:
        return bool(self.password)

    def set_password(self, raw: str) -> None:
        self.password = make_password(raw)

    def check_password(self, raw: str) -> bool:
        return bool(self.password) and check_password(raw, self.password)

    # --- lock-out after repeated wrong passwords ------------------------------------------------

    @property
    def is_locked(self) -> bool:
        return bool(self.locked_until and self.locked_until > timezone.now())

    def register_failure(self) -> None:
        self.failed_logins += 1
        if self.failed_logins >= MAX_FAILED_LOGINS:
            self.locked_until = timezone.now() + timedelta(minutes=LOCK_MINUTES)
            self.failed_logins = 0
        self.save(update_fields=["failed_logins", "locked_until"])

    def register_success(self) -> None:
        self.failed_logins = 0
        self.locked_until = None
        self.last_login = timezone.now()
        self.save(update_fields=["failed_logins", "locked_until", "last_login"])

    # --- one-time links (first password, or a forgotten one) -----------------------------------

    def new_token(self, lifetime: timedelta) -> str:
        """Make a one-time link code. Only its hash is stored, so a database leak is harmless."""
        raw = secrets.token_urlsafe(32)
        now = timezone.now()
        self.token_hash = _hash(raw)
        self.token_expires = now + lifetime
        self.token_issued_at = now
        self.save(update_fields=["token_hash", "token_expires", "token_issued_at"])
        return raw

    def token_is_valid(self, raw: str) -> bool:
        return bool(
            self.token_hash
            and self.token_expires
            and self.token_expires > timezone.now()
            and secrets.compare_digest(self.token_hash, _hash(raw or ""))
        )

    def clear_token(self) -> None:
        self.token_hash = ""
        self.token_expires = None
        self.token_issued_at = None  # a used link no longer holds back the next request
        self.save(update_fields=["token_hash", "token_expires", "token_issued_at"])

    @property
    def can_ask_for_new_link(self) -> bool:
        gap = timedelta(minutes=RESET_REQUEST_GAP_MINUTES)
        return not self.token_issued_at or self.token_issued_at < timezone.now() - gap

    @property
    def state(self) -> str:
        if not self.is_active:
            return "Switched off"
        return "Active" if self.has_password else "Invited"
