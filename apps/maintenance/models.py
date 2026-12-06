import builtins
import os
import uuid
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.core.validators import FileExtensionValidator
from django.db import models
from django.utils import timezone

from apps.common.fields import money
from apps.common.scope import scope_of
from apps.common.validators import validate_file_signature, validate_file_size


class Kind(models.TextChoices):
    PLUMBING = "plumbing", "Plumbing and water"
    ELECTRICAL = "electrical", "Electrical"
    POWER = "power", "Generator and power"
    SECURITY = "security", "Security and gates"
    STRUCTURAL = "structural", "Roof, walls, structure"
    FINISHING = "finishing", "Painting and finishing"
    APPLIANCES = "appliances", "Appliances and fittings"
    CLEANING = "cleaning", "Cleaning and waste"
    OTHER = "other", "Other"


class Priority(models.TextChoices):
    LOW = "low", "Low"
    NORMAL = "normal", "Normal"
    HIGH = "high", "High"
    URGENT = "urgent", "Urgent"


class RequestStatus(models.TextChoices):
    OPEN = "open", "Open"
    IN_PROGRESS = "in_progress", "In progress"
    WAITING = "waiting", "Waiting (parts or approval)"
    DONE = "done", "Fixed"
    CANCELLED = "cancelled", "Cancelled"


ACTIVE_STATUSES = (RequestStatus.OPEN, RequestStatus.IN_PROGRESS, RequestStatus.WAITING)
PRIORITY_ORDER = {Priority.URGENT: 0, Priority.HIGH: 1, Priority.NORMAL: 2, Priority.LOW: 3}


class MaintenanceQuerySet(models.QuerySet):
    def for_user(self, user):
        scope = scope_of(user)
        if scope == "all":
            return self.all()
        if scope == "assigned":
            return self.filter(property__assigned_users=user)
        return self.none()

    def active(self):
        return self.filter(status__in=ACTIVE_STATUSES)

    def overdue(self, today=None):
        today = today or timezone.localdate()
        return self.active().filter(due_by__lt=today)


class MaintenanceRequest(models.Model):
    """A fault or job at a property or in one unit, from report to fixed."""

    property = models.ForeignKey(
        "properties.Property", on_delete=models.PROTECT, related_name="maintenance_requests"
    )
    unit = models.ForeignKey(
        "properties.Unit",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="maintenance_requests",
        help_text="Leave empty for a fault in a common area (gate, compound, generator...).",
    )
    title = models.CharField(max_length=200, help_text="e.g. Leaking pipe in the kitchen.")
    description = models.TextField(blank=True)
    kind = models.CharField(max_length=20, choices=Kind.choices, default=Kind.OTHER)
    priority = models.CharField(max_length=10, choices=Priority.choices, default=Priority.NORMAL)
    status = models.CharField(
        max_length=20, choices=RequestStatus.choices, default=RequestStatus.OPEN
    )
    reported_on = models.DateField(default=timezone.localdate)
    reported_by = models.CharField(
        max_length=150, blank=True, help_text="Who told us: a tenant, the security man..."
    )
    assigned_to = models.CharField(
        "assigned to",
        max_length=150,
        blank=True,
        help_text="The contractor or staff member doing the work.",
    )
    due_by = models.DateField("fix by", null=True, blank=True)
    completed_on = models.DateField(null=True, blank=True)
    cost = money(
        "cost (₦)",
        null=True,
        blank=True,
        help_text="What the work cost, once known. It can be turned into an expense.",
    )
    budget_category = models.ForeignKey(
        "expenses.ExpenseCategory",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
        help_text="Which budget the cost counts against. Empty means Repairs and maintenance.",
    )
    expense = models.OneToOneField(
        "expenses.Expense",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        editable=False,
        related_name="maintenance_request",
    )
    notes = models.TextField(blank=True, help_text="Progress notes, quotes, what was done.")
    reported_by_tenant = models.ForeignKey(
        "tenants.Tenant",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        editable=False,
        related_name="reported_faults",
        help_text="Set when the tenant reported this through the tenant portal.",
    )
    created_by = models.ForeignKey(
        "accounts.User",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        editable=False,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = MaintenanceQuerySet.as_manager()

    class Meta:
        ordering = ["-reported_on", "-id"]
        indexes = [models.Index(fields=["status", "priority"])]

    def __str__(self) -> str:
        return f"{self.reference} {self.title}"

    def save(self, *args, **kwargs):
        if self.status == RequestStatus.DONE and not self.completed_on:
            self.completed_on = timezone.localdate()
        elif self.status != RequestStatus.DONE:
            self.completed_on = None
        super().save(*args, **kwargs)

    @builtins.property  # the plain name `property` is a field on this model
    def reference(self) -> str:
        return f"MR-{self.pk:05d}" if self.pk else "MR-new"

    @builtins.property  # the plain name `property` is a field on this model
    def is_active(self) -> bool:
        return self.status in ACTIVE_STATUSES

    @builtins.property  # the plain name `property` is a field on this model
    def is_overdue(self) -> bool:
        return bool(self.is_active and self.due_by and self.due_by < timezone.localdate())

    def clean(self):
        super().clean()
        errors = {}
        if self.unit_id and self.property_id and self.unit.property_id != self.property_id:
            errors["unit"] = "That unit does not belong to the chosen property."
        if self.due_by and self.reported_on and self.due_by < self.reported_on:
            errors["due_by"] = "The fix-by date cannot be before the day it was reported."
        if self.cost is not None and self.cost < Decimal("0"):
            errors["cost"] = "The cost cannot be negative."
        if errors:
            raise ValidationError(errors)


def photo_path(instance, filename: str) -> str:
    return f"maintenance_photos/{uuid.uuid4().hex}{os.path.splitext(filename)[1].lower()}"


class PhotoQuerySet(models.QuerySet):
    def for_user(self, user):
        return self.filter(request__in=MaintenanceRequest.objects.for_user(user))


class MaintenancePhoto(models.Model):
    request = models.ForeignKey(MaintenanceRequest, on_delete=models.CASCADE, related_name="photos")
    image = models.FileField(
        upload_to=photo_path,
        validators=[
            FileExtensionValidator(["jpg", "jpeg", "png"]),
            validate_file_size,
            validate_file_signature,
        ],
        help_text="A photo of the fault or the finished work, up to 10 MB.",
    )
    caption = models.CharField(max_length=200, blank=True)
    uploaded_at = models.DateTimeField(auto_now_add=True)

    objects = PhotoQuerySet.as_manager()

    class Meta:
        ordering = ["uploaded_at", "id"]

    def __str__(self) -> str:
        return self.caption or f"Photo for {self.request}"
