import os
import uuid
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.core.validators import FileExtensionValidator
from django.db import models
from django.utils import timezone

from apps.common.fields import money
from apps.common.scope import scope_of
from apps.common.validators import validate_file_size


class ExpenseCategory(models.Model):
    """A heading expenses are grouped under (diesel, security, LAWMA...). Admins can edit it."""

    name = models.CharField(max_length=100, unique=True)
    description = models.CharField(max_length=255, blank=True)
    is_active = models.BooleanField(
        default=True, help_text="Untick to stop offering it for new expenses (old ones keep it)."
    )
    sort_order = models.PositiveSmallIntegerField(
        default=100, help_text="Lower numbers come first."
    )

    class Meta:
        ordering = ["sort_order", "name"]
        verbose_name_plural = "expense categories"

    def __str__(self) -> str:
        return self.name

    def clean(self):
        super().clean()
        self.name = (self.name or "").strip()


def receipt_path(instance, filename: str) -> str:
    # Random name: never trust or expose the uploaded file name.
    return f"expense_receipts/{uuid.uuid4().hex}{os.path.splitext(filename)[1].lower()}"


class ExpenseQuerySet(models.QuerySet):
    def for_user(self, user):
        scope = scope_of(user)
        if scope == "all":
            return self.all()
        if scope == "assigned":
            return self.filter(property__assigned_users=user)
        return self.none()


class Expense(models.Model):
    """Money O3 spent on a property: a repair, security, diesel, estate dues..."""

    property = models.ForeignKey(
        "properties.Property", on_delete=models.PROTECT, related_name="expenses"
    )
    unit = models.ForeignKey(
        "properties.Unit",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="expenses",
        help_text="Only if the spending was for one flat (e.g. a repair). Leave empty for the "
        "whole property (e.g. security).",
    )
    category = models.ForeignKey(ExpenseCategory, on_delete=models.PROTECT, related_name="expenses")
    spent_on = models.DateField("date", default=timezone.localdate)
    amount = money("amount (₦)", min_value=Decimal("0.01"))
    vendor = models.CharField(
        "paid to", max_length=150, blank=True, help_text="The contractor or supplier."
    )
    description = models.CharField(max_length=300, blank=True, help_text="What it was for.")
    receipt = models.FileField(
        upload_to=receipt_path,
        blank=True,
        validators=[
            FileExtensionValidator(["pdf", "jpg", "jpeg", "png"]),
            validate_file_size,
        ],
        help_text="Photo or PDF of the receipt or invoice, up to 10 MB.",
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

    objects = ExpenseQuerySet.as_manager()

    class Meta:
        ordering = ["-spent_on", "-id"]
        indexes = [models.Index(fields=["property", "category", "spent_on"])]

    def __str__(self) -> str:
        return f"{self.category} · {self.property} · {self.amount:,.2f}"

    def clean(self):
        super().clean()
        if self.unit_id and self.property_id and self.unit.property_id != self.property_id:
            raise ValidationError({"unit": "That unit does not belong to the chosen property."})


def current_year() -> int:
    return timezone.localdate().year


class BudgetQuerySet(models.QuerySet):
    def for_user(self, user):
        scope = scope_of(user)
        if scope == "all":
            return self.all()
        if scope == "assigned":
            return self.filter(property__assigned_users=user)
        return self.none()


class Budget(models.Model):
    """What O3 plans to spend on one category at one property in one year."""

    property = models.ForeignKey(
        "properties.Property", on_delete=models.PROTECT, related_name="budgets"
    )
    category = models.ForeignKey(ExpenseCategory, on_delete=models.PROTECT, related_name="budgets")
    year = models.PositiveSmallIntegerField(default=current_year)
    amount = money("budget (₦)")
    notes = models.CharField(max_length=300, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = BudgetQuerySet.as_manager()

    class Meta:
        ordering = ["-year", "property__name", "category__sort_order"]
        constraints = [
            models.UniqueConstraint(
                fields=["property", "category", "year"],
                name="one_budget_per_property_category_year",
            )
        ]

    def __str__(self) -> str:
        return f"{self.year} {self.category} · {self.property}"

    def clean(self):
        super().clean()
        if self.year is not None and not 2000 <= self.year <= 2100:
            raise ValidationError({"year": "Enter a year such as 2027."})
