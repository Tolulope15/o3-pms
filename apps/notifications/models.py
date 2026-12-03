from django.db import models
from django.db.models import Q

from apps.billing.models import Invoice
from apps.common.scope import scope_of
from apps.letters.models import IncreaseNotice
from apps.tenants.models import Lease, RentSchedule, Tenant


class Channel(models.TextChoices):
    EMAIL = "email", "Email"
    WHATSAPP = "whatsapp", "WhatsApp"


class Kind(models.TextChoices):
    BEFORE_30 = "before_30", "30-day reminder"
    BEFORE_14 = "before_14", "14-day reminder"
    BEFORE_7 = "before_7", "7-day reminder"
    OVERDUE = "overdue", "Overdue notice"
    INVOICE = "invoice", "Invoice (sent by hand)"
    INCREASE_LETTER = "increase_letter", "Rent-increase letter"


class Status(models.TextChoices):
    SENT = "sent", "Sent"
    FAILED = "failed", "Failed (will be retried)"
    NOT_SENT = "not_sent", "Not sent"


class NotificationQuerySet(models.QuerySet):
    def for_user(self, user):
        scope = scope_of(user)
        if scope == "all":
            return self.all()
        if scope == "assigned":
            return self.filter(
                Q(schedule__lease__unit__property__assigned_users=user)
                | Q(notice__lease__unit__property__assigned_users=user)
            ).distinct()
        return self.none()


class Notification(models.Model):
    """One invoice or reminder message to one tenant on one channel. Written by the system.

    Automatic messages have one row per rent period, reminder and channel. The row is updated
    when a failed or not-sent message is tried again, and a sent one is never sent twice.
    """

    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE, related_name="notifications")
    schedule = models.ForeignKey(
        RentSchedule,
        on_delete=models.CASCADE,
        related_name="notifications",
        null=True,
        blank=True,
    )
    notice = models.ForeignKey(
        IncreaseNotice,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="notifications",
    )
    invoice = models.ForeignKey(
        Invoice, on_delete=models.SET_NULL, null=True, blank=True, related_name="notifications"
    )
    kind = models.CharField(max_length=20, choices=Kind.choices)
    channel = models.CharField(max_length=20, choices=Channel.choices)
    recipient = models.CharField(max_length=254, blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.NOT_SENT)
    detail = models.CharField(
        max_length=500, blank=True, help_text="Why it was not sent, or what went wrong."
    )
    provider_message_id = models.CharField(max_length=120, blank=True)
    manual = models.BooleanField(default=False, help_text="Sent by a person clicking a button.")
    attempts = models.PositiveSmallIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    sent_at = models.DateTimeField(null=True, blank=True)

    objects = NotificationQuerySet.as_manager()

    class Meta:
        ordering = ["-created_at", "-id"]
        verbose_name = "message"
        verbose_name_plural = "message log"
        constraints = [
            models.UniqueConstraint(
                fields=["schedule", "kind", "channel"],
                condition=Q(manual=False),
                name="one_automatic_message_each",
            )
        ]
        indexes = [models.Index(fields=["status", "-created_at"])]

    def __str__(self) -> str:
        return f"{self.get_kind_display()} by {self.get_channel_display()} to {self.tenant}"


class LeaseAlert(models.Model):
    """Remembers that staff were warned about a lease ending, so the warning is sent once."""

    lease = models.ForeignKey(Lease, on_delete=models.CASCADE, related_name="expiry_alerts")
    days_before = models.PositiveSmallIntegerField(help_text="Which alert: e.g. 90 or 60.")
    lease_end = models.DateField(help_text="The end date when the alert was sent.")
    sent_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-sent_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["lease", "days_before", "lease_end"], name="one_alert_per_stage"
            )
        ]

    def __str__(self) -> str:
        return f"{self.days_before}-day alert for {self.lease}"
