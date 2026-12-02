import uuid
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import Sum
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
