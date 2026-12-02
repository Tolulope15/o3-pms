from django.contrib import admin
from django.urls import reverse
from django.utils.html import format_html

from apps.accounts.admin_mixins import RoleScopedMixin
from apps.common.format import naira

from .models import Payment, PaymentMethod


@admin.register(Payment)
class PaymentAdmin(RoleScopedMixin, admin.ModelAdmin):
    list_display = (
        "receipt_number",
        "tenant",
        "unit",
        "amount_display",
        "paid_on",
        "method",
        "receipt_link",
    )
    list_filter = (
        "method",
        ("paid_on", admin.DateFieldListFilter),
        ("schedule__lease__unit__property", admin.RelatedOnlyFieldListFilter),
    )
    search_fields = (
        "receipt_number",
        "reference",
        "schedule__lease__tenant__full_name",
        "schedule__lease__unit__unit_label",
    )
    autocomplete_fields = ("schedule",)
    fields = (
        "schedule",
        "amount",
        "paid_on",
        "method",
        "reference",
        "notes",
        "receipt_number",
        "recorded_by",
        "receipt_link",
    )
    readonly_fields = ("receipt_number", "recorded_by", "receipt_link")
    list_select_related = ("schedule__lease__tenant", "schedule__lease__unit__property")

    def save_model(self, request, obj, form, change):
        if not change:
            obj.recorded_by = request.user
        super().save_model(request, obj, form, change)

    @admin.display(description="Tenant", ordering="schedule__lease__tenant__full_name")
    def tenant(self, obj):
        return obj.schedule.lease.tenant

    @admin.display(description="Unit")
    def unit(self, obj):
        return obj.schedule.lease.unit

    @admin.display(description="Amount", ordering="amount")
    def amount_display(self, obj):
        return naira(obj.amount)

    @admin.display(description="Receipt")
    def receipt_link(self, obj):
        if not obj.pk or obj.method == PaymentMethod.OPENING or not obj.receipt_number:
            return "–"
        return format_html(
            '<a href="{}" target="_blank" rel="noopener">Open PDF receipt</a>',
            reverse("payment-receipt", args=[obj.pk]),
        )
