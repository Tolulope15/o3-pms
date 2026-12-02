import os
import uuid
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import FileExtensionValidator, RegexValidator
from django.db import models
from django.db.models import F, Q, Sum
from django.db.models.functions import Coalesce
from django.utils import timezone

from apps.common.fields import money
from apps.common.scope import scope_of
from apps.common.validators import validate_file_size

phone_validator = RegexValidator(
    r"^\+?[0-9 ()\-]{7,20}$", "Enter a valid phone number, e.g. 0803 123 4567 or +234 803 123 4567."
)


class IdType(models.TextChoices):
    NIN = "nin", "National ID (NIN)"
    DRIVERS_LICENCE = "drivers_licence", "Driver's licence"
    PASSPORT = "passport", "International passport"
    VOTERS_CARD = "voters_card", "Voter's card"
    COMPANY_REG = "company_reg", "Company registration (RC)"
    OTHER = "other", "Other"


class TenantQuerySet(models.QuerySet):
    def for_user(self, user):
        scope = scope_of(user)
        if scope == "all":
            return self.all()
        if scope == "assigned":
            # Tenants with a lease in an assigned property, plus tenants the user created
            # (so a new tenant is visible before their lease is recorded).
            in_scope_leases = Lease.objects.filter(unit__property__assigned_users=user)
            return self.filter(Q(created_by=user) | Q(pk__in=in_scope_leases.values("tenant_id")))
        return self.none()


class Tenant(models.Model):
    full_name = models.CharField(max_length=200)
    phone = models.CharField(max_length=30, validators=[phone_validator])
    whatsapp = models.CharField(max_length=30, blank=True, validators=[phone_validator])
    email = models.EmailField(blank=True)
    email_reminders = models.BooleanField(
        "send invoices and reminders by email",
        default=True,
        help_text="Needs an email address above. Untick if the tenant asks not to be emailed.",
    )
    whatsapp_reminders = models.BooleanField(
        "send invoices and reminders by WhatsApp",
        default=False,
        help_text="Tick only once the tenant has agreed to receive WhatsApp messages from "
        "O3 Limited (WhatsApp requires this). Uses the WhatsApp number above, or the phone.",
    )
    id_type = models.CharField(max_length=20, choices=IdType.choices, blank=True)
    id_number = models.CharField(max_length=50, blank=True)
    next_of_kin = models.CharField(max_length=200, blank=True)
    employer = models.CharField(max_length=200, blank=True)
    notes = models.TextField(blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        editable=False,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = TenantQuerySet.as_manager()

    class Meta:
        ordering = ["full_name"]
        indexes = [models.Index(fields=["phone"])]

    def __str__(self) -> str:
        return self.full_name


class LeaseFrequency(models.TextChoices):
    ANNUAL = "annual", "Annual"
    BIANNUAL = "biannual", "Biannual (every 6 months)"
    QUARTERLY = "quarterly", "Quarterly"
    MONTHLY = "monthly", "Monthly"


class LeaseStatus(models.TextChoices):
    ACTIVE = "active", "Active"
    EXPIRED = "expired", "Expired"
    TERMINATED = "terminated", "Terminated"


def lease_agreement_path(instance, filename: str) -> str:
    # Random name: never trust or expose the uploaded file name.
    ext = os.path.splitext(filename)[1].lower()
    return f"lease_agreements/{uuid.uuid4().hex}{ext}"


class LeaseQuerySet(models.QuerySet):
    def for_user(self, user):
        scope = scope_of(user)
        if scope == "all":
            return self.all()
        if scope == "assigned":
            return self.filter(unit__property__assigned_users=user)
        return self.none()


class Lease(models.Model):
    tenant = models.ForeignKey(Tenant, on_delete=models.PROTECT, related_name="leases")
    unit = models.ForeignKey("properties.Unit", on_delete=models.PROTECT, related_name="leases")
    start_date = models.DateField()
    end_date = models.DateField()
    rent_amount = money("rent amount (₦)", help_text="Rent per payment period (see frequency).")
    frequency = models.CharField(
        max_length=20, choices=LeaseFrequency.choices, default=LeaseFrequency.ANNUAL
    )
    service_charge = money("service charge (₦)", default=Decimal("0"))
    caution_deposit = money("caution deposit (₦)", default=Decimal("0"))
    status = models.CharField(
        max_length=20, choices=LeaseStatus.choices, default=LeaseStatus.ACTIVE
    )
    agreement_file = models.FileField(
        upload_to=lease_agreement_path,
        blank=True,
        validators=[
            FileExtensionValidator(["pdf", "doc", "docx", "jpg", "jpeg", "png"]),
            validate_file_size,
        ],
        help_text="PDF, Word or image, up to 10 MB.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = LeaseQuerySet.as_manager()

    class Meta:
        ordering = ["-start_date"]
        constraints = [
            # The database itself refuses a second active lease on the same unit.
            models.UniqueConstraint(
                fields=["unit"],
                condition=Q(status="active"),
                name="one_active_lease_per_unit",
            ),
            models.CheckConstraint(
                condition=Q(end_date__gt=F("start_date")), name="lease_end_after_start"
            ),
        ]
        indexes = [models.Index(fields=["status", "end_date"])]

    def __str__(self) -> str:
        return f"{self.tenant} – {self.unit}"

    def deposit_totals(self, exclude_pk=None) -> dict:
        """Caution deposit ledger: how much was received, deducted and refunded."""
        entries = DepositEntry.objects.filter(lease=self)
        if exclude_pk:
            entries = entries.exclude(pk=exclude_pk)
        totals = {kind: Decimal("0") for kind in DepositKind.values}
        for row in entries.values("kind").annotate(total=Coalesce(Sum("amount"), Decimal("0"))):
            totals[row["kind"]] = row["total"]
        totals["held"] = (
            totals[DepositKind.RECEIVED]
            - totals[DepositKind.DEDUCTION]
            - totals[DepositKind.REFUND]
        )
        return totals

    @property
    def deposit_held(self) -> Decimal:
        return self.deposit_totals()["held"]

    def clean(self):
        super().clean()
        if self.start_date and self.end_date and self.end_date <= self.start_date:
            raise ValidationError("The end date must be after the start date.")
        if self.status == LeaseStatus.ACTIVE and self.unit_id:
            clash = Lease.objects.filter(unit_id=self.unit_id, status=LeaseStatus.ACTIVE)
            if self.pk:
                clash = clash.exclude(pk=self.pk)
            if clash.exists():
                raise ValidationError(
                    "This unit already has an active lease. End or terminate it first."
                )


# --- Rent schedule -------------------------------------------------------------------------------


class ScheduleStatus(models.TextChoices):
    UNPAID = "unpaid", "Unpaid"
    PART_PAID = "part_paid", "Part paid"
    PAID = "paid", "Paid"
    WAIVED = "waived", "Waived"


class RentScheduleQuerySet(models.QuerySet):
    def for_user(self, user):
        scope = scope_of(user)
        if scope == "all":
            return self.all()
        if scope == "assigned":
            return self.filter(lease__unit__property__assigned_users=user)
        return self.none()

    def outstanding(self):
        """Rows that still have money owing (not paid, not waived)."""
        return self.exclude(status__in=[ScheduleStatus.PAID, ScheduleStatus.WAIVED])


class RentSchedule(models.Model):
    """One rent payment that falls due under a lease (spec 5.2). Created automatically."""

    lease = models.ForeignKey(Lease, on_delete=models.CASCADE, related_name="schedule")
    period_start = models.DateField()
    period_end = models.DateField()
    due_date = models.DateField(db_index=True)
    amount_due = money("amount due (₦)", help_text="Rent plus service charge for this period.")
    amount_paid = money("amount paid (₦)", default=Decimal("0"), editable=False)
    status = models.CharField(
        max_length=20, choices=ScheduleStatus.choices, default=ScheduleStatus.UNPAID, editable=False
    )
    waived = models.BooleanField(
        default=False, help_text="Tick to write this amount off. Nothing more is owed on it."
    )
    is_manual = models.BooleanField(
        default=False,
        editable=False,
        help_text="Edited by hand, so changes to the lease will not overwrite it.",
    )
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = RentScheduleQuerySet.as_manager()

    class Meta:
        ordering = ["lease_id", "due_date"]
        verbose_name = "rent schedule entry"
        verbose_name_plural = "rent schedule"
        constraints = [
            models.UniqueConstraint(fields=["lease", "period_start"], name="one_row_per_period"),
            models.CheckConstraint(
                condition=Q(period_end__gte=F("period_start")), name="schedule_end_not_before_start"
            ),
        ]
        indexes = [models.Index(fields=["status", "due_date"])]

    def __str__(self) -> str:
        return f"{self.lease} · {self.period_start:%d %b %Y} to {self.period_end:%d %b %Y}"

    def save(self, *args, **kwargs):
        self.status = self.compute_status()
        if kwargs.get("update_fields") is not None:
            kwargs["update_fields"] = {*kwargs["update_fields"], "status"}
        super().save(*args, **kwargs)

    @property
    def balance(self) -> Decimal:
        return max(self.amount_due - self.amount_paid, Decimal("0"))

    def compute_status(self) -> str:
        if self.waived:
            return ScheduleStatus.WAIVED
        if self.amount_paid >= self.amount_due:
            return ScheduleStatus.PAID
        if self.amount_paid > 0:
            return ScheduleStatus.PART_PAID
        return ScheduleStatus.UNPAID


# --- Caution deposit -----------------------------------------------------------------------------


class DepositKind(models.TextChoices):
    RECEIVED = "received", "Received from tenant"
    DEDUCTION = "deduction", "Deduction (damages, arrears)"
    REFUND = "refund", "Refunded to tenant"


class DepositEntryQuerySet(models.QuerySet):
    def for_user(self, user):
        scope = scope_of(user)
        if scope == "all":
            return self.all()
        if scope == "assigned":
            return self.filter(lease__unit__property__assigned_users=user)
        return self.none()


class DepositEntry(models.Model):
    """One line in a lease's caution deposit ledger."""

    lease = models.ForeignKey(Lease, on_delete=models.PROTECT, related_name="deposit_entries")
    kind = models.CharField(max_length=20, choices=DepositKind.choices)
    amount = money("amount (₦)", min_value=Decimal("0.01"))
    date = models.DateField(default=timezone.localdate)
    reason = models.CharField(max_length=255, blank=True, help_text="For example: repainting.")
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        editable=False,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    objects = DepositEntryQuerySet.as_manager()

    class Meta:
        ordering = ["-date", "-id"]
        verbose_name = "deposit entry"
        verbose_name_plural = "caution deposit ledger"

    def __str__(self) -> str:
        return f"{self.get_kind_display()} ₦{self.amount:,.2f} ({self.lease})"

    def clean(self):
        super().clean()
        if self.lease_id and self.amount is not None and self.kind != DepositKind.RECEIVED:
            held = self.lease.deposit_totals(exclude_pk=self.pk)["held"]
            if self.amount > held:
                raise ValidationError(
                    f"Only ₦{held:,.2f} of the deposit is currently held, "
                    f"so ₦{self.amount:,.2f} cannot be deducted or refunded."
                )


# --- Move-out ------------------------------------------------------------------------------------

DEFAULT_MOVE_OUT_ITEMS = [
    "Notice to vacate received and dated",
    "Final rent and service charge cleared",
    "Meter readings recorded (electricity, water)",
    "Property inspected with the tenant",
    "Damages and repairs assessed",
    "Keys, remotes and access cards returned",
    "Caution deposit settled (deductions and refund recorded)",
    "Tenant's forwarding address and phone recorded",
]


class MoveOutStatus(models.TextChoices):
    PLANNED = "planned", "Planned"
    IN_PROGRESS = "in_progress", "In progress"
    COMPLETED = "completed", "Completed"


class MoveOutQuerySet(models.QuerySet):
    def for_user(self, user):
        scope = scope_of(user)
        if scope == "all":
            return self.all()
        if scope == "assigned":
            return self.filter(lease__unit__property__assigned_users=user)
        return self.none()


class MoveOut(models.Model):
    """Move-out checklist for a lease. It does not end the lease: do that on the lease itself."""

    lease = models.OneToOneField(Lease, on_delete=models.PROTECT, related_name="move_out")
    move_out_date = models.DateField()
    status = models.CharField(
        max_length=20, choices=MoveOutStatus.choices, default=MoveOutStatus.PLANNED
    )
    completed_on = models.DateField(null=True, blank=True, editable=False)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = MoveOutQuerySet.as_manager()

    class Meta:
        ordering = ["-move_out_date"]
        verbose_name = "move-out checklist"
        verbose_name_plural = "move-out checklists"

    def __str__(self) -> str:
        return f"Move-out: {self.lease}"

    def save(self, *args, **kwargs):
        if self.status == MoveOutStatus.COMPLETED and self.completed_on is None:
            self.completed_on = timezone.localdate()
        elif self.status != MoveOutStatus.COMPLETED:
            self.completed_on = None
        if kwargs.get("update_fields") is not None:
            kwargs["update_fields"] = {*kwargs["update_fields"], "completed_on"}
        super().save(*args, **kwargs)

    @property
    def progress(self) -> str:
        items = self.items.all()
        done = sum(1 for item in items if item.done)
        return f"{done} of {len(items)} done"


class MoveOutItemQuerySet(models.QuerySet):
    def for_user(self, user):
        scope = scope_of(user)
        if scope == "all":
            return self.all()
        if scope == "assigned":
            return self.filter(move_out__lease__unit__property__assigned_users=user)
        return self.none()


class MoveOutItem(models.Model):
    move_out = models.ForeignKey(MoveOut, on_delete=models.CASCADE, related_name="items")
    label = models.CharField(max_length=255)
    done = models.BooleanField(default=False)
    checked_on = models.DateField(null=True, blank=True)
    notes = models.CharField(max_length=255, blank=True)

    objects = MoveOutItemQuerySet.as_manager()

    class Meta:
        ordering = ["id"]

    def __str__(self) -> str:
        return self.label

    def save(self, *args, **kwargs):
        if self.done and self.checked_on is None:
            self.checked_on = timezone.localdate()
        super().save(*args, **kwargs)
