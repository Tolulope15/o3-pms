from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import models

from apps.common.fields import money
from apps.common.scope import scope_of


class PropertyQuerySet(models.QuerySet):
    def for_user(self, user):
        scope = scope_of(user)
        if scope == "all":
            return self.all()
        if scope == "assigned":
            return self.filter(assigned_users=user)
        return self.none()


class PropertyType(models.TextChoices):
    RESIDENTIAL = "residential", "Residential"
    COMMERCIAL = "commercial", "Commercial"
    MIXED = "mixed", "Mixed use"


class PropertyStatus(models.TextChoices):
    ACTIVE = "active", "Active"
    INACTIVE = "inactive", "Inactive"


class Property(models.Model):
    name = models.CharField(max_length=200)
    address = models.TextField()
    area = models.CharField(
        max_length=100, db_index=True, help_text="For example Lekki, Ikoyi, Victoria Island."
    )
    type = models.CharField(
        max_length=20, choices=PropertyType.choices, default=PropertyType.RESIDENTIAL
    )
    owner_notes = models.TextField(blank=True)
    status = models.CharField(
        max_length=20, choices=PropertyStatus.choices, default=PropertyStatus.ACTIVE
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = PropertyQuerySet.as_manager()

    class Meta:
        ordering = ["name"]
        verbose_name_plural = "properties"

    def __str__(self) -> str:
        return self.name


class UnitType(models.TextChoices):
    FLAT = "flat", "Flat"
    SHOP = "shop", "Shop"
    OFFICE = "office", "Office"


class UnitStatus(models.TextChoices):
    OCCUPIED = "occupied", "Occupied"
    VACANT = "vacant", "Vacant"
    MAINTENANCE = "maintenance", "Under maintenance"


class UnitQuerySet(models.QuerySet):
    def for_user(self, user):
        scope = scope_of(user)
        if scope == "all":
            return self.all()
        if scope == "assigned":
            return self.filter(property__assigned_users=user)
        return self.none()


class Unit(models.Model):
    # PROTECT: financial history must never disappear because a property was deleted.
    property = models.ForeignKey(Property, on_delete=models.PROTECT, related_name="units")
    unit_label = models.CharField(max_length=50, help_text="For example Flat 3B or Shop 2.")
    type = models.CharField(max_length=20, choices=UnitType.choices, default=UnitType.FLAT)
    bedrooms = models.PositiveSmallIntegerField(null=True, blank=True)
    status = models.CharField(
        max_length=20,
        choices=UnitStatus.choices,
        default=UnitStatus.VACANT,
        help_text="Becomes Occupied or Vacant automatically when a lease starts or ends.",
    )
    current_rent = money("current rent (₦)", default=Decimal("0"))
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = UnitQuerySet.as_manager()

    class Meta:
        ordering = ["property__name", "unit_label"]
        constraints = [
            models.UniqueConstraint(
                fields=["property", "unit_label"], name="unique_unit_label_per_property"
            )
        ]

    def __str__(self) -> str:
        return f"{self.property.name} – {self.unit_label}"

    def clean(self):
        super().clean()
        from apps.tenants.models import LeaseStatus

        self.unit_label = (self.unit_label or "").strip()
        has_active_lease = (
            self.pk is not None and self.leases.filter(status=LeaseStatus.ACTIVE).exists()
        )
        if self.status == UnitStatus.OCCUPIED and not has_active_lease:
            raise ValidationError(
                "A unit becomes Occupied when it has an active lease. Create the lease instead."
            )
        if has_active_lease and self.status != UnitStatus.OCCUPIED:
            raise ValidationError("This unit has an active lease. End the lease first.")
