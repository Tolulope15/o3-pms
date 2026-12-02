import uuid
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import Q, Sum
from django.db.models.functions import Coalesce
from django.utils import timezone

from apps.common.fields import money
from apps.common.format import naira
from apps.common.scope import scope_of
from apps.tenants.models import RentSchedule


class NumberSequence(models.Model):
    """Gap-free-as-possible counters for receipt (and later invoice) numbers, one per year."""

    key = models.CharField(max_length=30)
    year = models.PositiveSmallIntegerField()
    last_number = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["key", "year"], name="one_sequence_per_year")
        ]

    def __str__(self) -> str:
        return f"{self.key} {self.year}: {self.last_number}"


def next_number(key: str, year: int) -> int:
    """Hand out the next number for `key` in `year`. Safe when several people save at once."""
    with transaction.atomic():
        sequence, _ = NumberSequence.objects.select_for_update().get_or_create(key=key, year=year)
        sequence.last_number += 1
        sequence.save(update_fields=["last_number"])
        return sequence.last_number


def issue_receipt_number(paid_on) -> str:
    from apps.company.models import Company

    year = paid_on.year
    return f"{Company.get().receipt_prefix}-{year}-{next_number('receipt', year):05d}"


def issue_invoice_number(issued_on) -> str:
    from apps.company.models import Company

    year = issued_on.year
    return f"{Company.get().invoice_prefix}-{year}-{next_number('invoice', year):05d}"


class PaymentMethod(models.TextChoices):
    TRANSFER = "transfer", "Bank transfer"
    CASH = "cash", "Cash"
    POS = "pos", "POS"
    CHEQUE = "cheque", "Cheque"
    OPENING = "opening", "Opening balance (paid before this system)"


def receipt_path(instance, filename: str) -> str:
    return f"receipts/{uuid.uuid4().hex}.pdf"


class PaymentQuerySet(models.QuerySet):
    def for_user(self, user):
        scope = scope_of(user)
        if scope == "all":
            return self.all()
        if scope == "assigned":
            return self.filter(schedule__lease__unit__property__assigned_users=user)
        return self.none()


class Payment(models.Model):
    """Money received against one rent period. Part-payments are normal: record each one."""

    schedule = models.ForeignKey(RentSchedule, on_delete=models.PROTECT, related_name="payments")
    amount = money("amount (₦)", min_value=Decimal("0.01"))
    paid_on = models.DateField(default=timezone.localdate)
    method = models.CharField(
        max_length=20, choices=PaymentMethod.choices, default=PaymentMethod.TRANSFER
    )
    reference = models.CharField(
        max_length=100, blank=True, help_text="Transfer reference, cheque number or POS slip."
    )
    notes = models.CharField(max_length=255, blank=True)
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        editable=False,
        related_name="+",
    )
    # Unique but empty for opening-balance entries, hence null rather than "".
    receipt_number = models.CharField(  # noqa: DJ001
        max_length=40, unique=True, null=True, blank=True, editable=False
    )
    receipt_file = models.FileField(upload_to=receipt_path, blank=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)

    objects = PaymentQuerySet.as_manager()

    class Meta:
        ordering = ["-paid_on", "-id"]
        indexes = [models.Index(fields=["paid_on"])]

    def __str__(self) -> str:
        return f"{self.receipt_number or 'Opening balance'} · {naira(self.amount)}"

    def save(self, *args, **kwargs):
        with transaction.atomic():
            # Lock the rent period so two people paying at once cannot overpay it.
            schedule = RentSchedule.objects.select_for_update().get(pk=self.schedule_id)
            self._check_amount(schedule)
            if not self.receipt_number and self.method != PaymentMethod.OPENING:
                self.receipt_number = issue_receipt_number(self.paid_on)
            super().save(*args, **kwargs)

    def _room_left(self, schedule: RentSchedule) -> Decimal:
        others = (
            Payment.objects.filter(schedule=schedule)
            .exclude(pk=self.pk)
            .aggregate(total=Coalesce(Sum("amount"), Decimal("0")))["total"]
        )
        return schedule.amount_due - others

    def _check_amount(self, schedule: RentSchedule) -> None:
        if schedule.waived:
            raise ValidationError(
                "This rent period was waived, so no payment can be recorded on it."
            )
        room = self._room_left(schedule)
        if self.amount > room:
            raise ValidationError(
                f"{naira(self.amount)} is more than the {naira(max(room, 0))} still owing "
                "on this rent period."
            )

    def clean(self):
        super().clean()
        if self.schedule_id and self.amount is not None:
            self._check_amount(self.schedule)


class InvoiceQuerySet(models.QuerySet):
    def for_user(self, user):
        scope = scope_of(user)
        if scope == "all":
            return self.all()
        if scope == "assigned":
            return self.filter(schedule__lease__unit__property__assigned_users=user)
        return self.none()

    def live(self):
        return self.filter(is_void=False)


class Invoice(models.Model):
    """A request for rent sent to a tenant. One live invoice per rent period.

    Made automatically 30 days before rent is due, or by hand from the Rent schedule. If it was
    wrong, void it and issue a new one: the number is never reused.
    """

    schedule = models.ForeignKey(RentSchedule, on_delete=models.PROTECT, related_name="invoices")
    number = models.CharField(max_length=40, unique=True, blank=True, editable=False)
    issued_on = models.DateField(default=timezone.localdate)
    amount = money(
        "invoice total (₦)",
        min_value=Decimal("0.01"),
        help_text="Leave empty to use the rent amount for the period.",
    )
    is_void = models.BooleanField(
        "void", default=False, help_text="Cancelled. It is kept for the record but no longer sent."
    )
    notes = models.CharField(max_length=255, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        editable=False,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    objects = InvoiceQuerySet.as_manager()

    class Meta:
        ordering = ["-issued_on", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["schedule"],
                condition=Q(is_void=False),
                name="one_live_invoice_per_schedule",
            )
        ]

    def __str__(self) -> str:
        return f"{self.number} · {naira(self.amount)}"

    def save(self, *args, **kwargs):
        with transaction.atomic():
            if not self.number:
                self.number = issue_invoice_number(self.issued_on)
            super().save(*args, **kwargs)

    def clean(self):
        super().clean()
        if not self.schedule_id:
            return
        if self._state.adding:
            # Read the rent period afresh: a copy held in memory may not know about a payment
            # that was just recorded.
            schedule = RentSchedule.objects.get(pk=self.schedule_id)
            if schedule.waived:
                raise ValidationError("This rent period was waived, so it cannot be invoiced.")
            if schedule.balance <= 0:
                raise ValidationError("This rent period is already paid in full.")
        if not self.is_void:
            clash = (
                Invoice.objects.live().filter(schedule=self.schedule_id).exclude(pk=self.pk).first()
            )
            if clash:
                raise ValidationError(
                    f"This rent period already has invoice {clash.number}. "
                    "Void that one first if a new invoice is needed."
                )

    @property
    def tenant(self):
        return self.schedule.lease.tenant

    @property
    def due_date(self):
        return self.schedule.due_date

    @property
    def balance_due(self) -> Decimal:
        """What is still owed on the period now, which may be less than the invoice total."""
        return self.schedule.balance

    @property
    def is_current(self) -> bool:
        """False if the rent for the period was changed after this invoice was made."""
        return self.amount == self.schedule.amount_due
