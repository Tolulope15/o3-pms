from decimal import Decimal

from django import forms
from django.contrib import admin
from django.db.models import DecimalField, OuterRef, Q, Subquery, Sum
from django.db.models.functions import Coalesce
from django.urls import reverse
from django.utils.html import format_html

from apps.accounts.admin_mixins import RoleScopedMixin
from apps.common.format import naira

from .budget import NEAR_LIMIT_PERCENT, percent_used, state_for
from .models import Budget, Expense, ExpenseCategory


@admin.register(ExpenseCategory)
class ExpenseCategoryAdmin(RoleScopedMixin, admin.ModelAdmin):
    list_display = ("name", "description", "is_active", "sort_order")
    list_editable = ("is_active", "sort_order")
    list_filter = ("is_active",)
    search_fields = ("name", "description")


class MissingReceiptFilter(admin.SimpleListFilter):
    title = "receipt"
    parameter_name = "receipt"

    def lookups(self, request, model_admin):
        return [("missing", "Missing"), ("attached", "Attached")]

    def queryset(self, request, queryset):
        if self.value() == "missing":
            return queryset.filter(receipt="")
        if self.value() == "attached":
            return queryset.exclude(receipt="")
        return queryset


class ExpenseForm(forms.ModelForm):
    class Meta:
        model = Expense
        fields = (
            "property",
            "unit",
            "category",
            "spent_on",
            "amount",
            "vendor",
            "description",
            "receipt",
        )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Only categories that are switched on, plus the one this expense already has.
        keep = Q(is_active=True) | Q(pk=self.instance.category_id)
        categories = ExpenseCategory.objects.filter(keep)
        self.fields["category"].queryset = categories


@admin.register(Expense)
class ExpenseAdmin(RoleScopedMixin, admin.ModelAdmin):
    form = ExpenseForm
    list_display = (
        "spent_on",
        "property",
        "unit",
        "category",
        "vendor",
        "amount_display",
        "receipt_link",
    )
    list_filter = (
        ("property", admin.RelatedOnlyFieldListFilter),
        "category",
        ("spent_on", admin.DateFieldListFilter),
        MissingReceiptFilter,
    )
    search_fields = ("vendor", "description", "property__name", "unit__unit_label")
    date_hierarchy = "spent_on"
    autocomplete_fields = ("unit",)
    list_select_related = ("property", "unit", "category")
    readonly_fields = ("created_by", "receipt_link")
    fields = (
        "property",
        "unit",
        "category",
        "spent_on",
        "amount",
        "vendor",
        "description",
        "receipt",
        "receipt_link",
        "created_by",
    )

    def save_model(self, request, obj, form, change):
        if not change:
            obj.created_by = request.user
        super().save_model(request, obj, form, change)

    @admin.display(description="Amount", ordering="amount")
    def amount_display(self, obj):
        return naira(obj.amount)

    @admin.display(description="Receipt")
    def receipt_link(self, obj):
        if not obj or not obj.pk:
            return "–"
        if not obj.receipt:
            return "Missing"
        return format_html(
            '<a href="{}" target="_blank" rel="noopener">Open</a>',
            reverse("expense-receipt", args=[obj.pk]),
        )


@admin.register(Budget)
class BudgetAdmin(RoleScopedMixin, admin.ModelAdmin):
    list_display = (
        "year",
        "property",
        "category",
        "budget_display",
        "spent_display",
        "remaining_display",
        "used_display",
    )
    list_filter = ("year", ("property", admin.RelatedOnlyFieldListFilter), "category")
    search_fields = ("property__name", "category__name", "notes")
    list_select_related = ("property", "category")

    def get_queryset(self, request):
        spent = (
            Expense.objects.filter(
                property=OuterRef("property"),
                category=OuterRef("category"),
                spent_on__year=OuterRef("year"),
            )
            .order_by()
            .values("property")
            .annotate(total=Sum("amount"))
            .values("total")
        )
        total = Coalesce(Subquery(spent), Decimal("0"), output_field=DecimalField())
        return super().get_queryset(request).annotate(spent=total)

    @admin.display(description="Budget", ordering="amount")
    def budget_display(self, obj):
        return naira(obj.amount)

    @admin.display(description="Spent so far", ordering="spent")
    def spent_display(self, obj):
        return naira(obj.spent)

    @admin.display(description="Left")
    def remaining_display(self, obj):
        return naira(obj.amount - obj.spent)

    @admin.display(description="Used")
    def used_display(self, obj):
        state = state_for(obj.amount, obj.spent)
        percent = percent_used(obj.amount, obj.spent)
        label = "no budget set" if percent is None else f"{percent}%"
        colour = {"over": "#ba2121", "near": "#b36b00"}.get(state, "inherit")
        text = {"over": " (over budget)", "near": f" (over {NEAR_LIMIT_PERCENT}%)"}.get(state, "")
        return format_html('<strong style="color:{}">{}{}</strong>', colour, label, text)
