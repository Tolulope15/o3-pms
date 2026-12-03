from django import forms
from django.contrib import admin, messages
from django.urls import reverse
from django.utils import timezone
from django.utils.html import format_html, format_html_join
from django.utils.safestring import mark_safe

from apps.accounts.admin_mixins import RoleScopedMixin
from apps.accounts.permissions import ADD, has_role_perm
from apps.common.format import naira

from .models import Invoice, Payment, PaymentMethod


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


class InvoiceAdminForm(forms.ModelForm):
    """Lets the amount be left empty: it then defaults to the rent for the period."""

    amount = forms.DecimalField(
        label="Invoice total (₦)",
        max_digits=14,
        decimal_places=2,
        min_value=0,
        required=False,
        help_text="Leave empty to use the rent amount for the period.",
    )

    class Meta:
        model = Invoice
        fields = ("schedule", "issued_on", "amount", "is_void", "notes")

    def clean(self):
        cleaned = super().clean()
        schedule = cleaned.get("schedule") or getattr(self.instance, "schedule", None)
        if cleaned.get("amount") in (None, "") and schedule is not None:
            cleaned["amount"] = schedule.amount_due
            self.instance.amount = schedule.amount_due
        return cleaned


@admin.register(Invoice)
class InvoiceAdmin(RoleScopedMixin, admin.ModelAdmin):
    form = InvoiceAdminForm
    list_display = (
        "number",
        "tenant",
        "unit",
        "amount_display",
        "due_date",
        "balance_display",
        "state",
        "pdf_link",
    )
    list_filter = (
        "is_void",
        ("issued_on", admin.DateFieldListFilter),
        ("schedule__lease__unit__property", admin.RelatedOnlyFieldListFilter),
    )
    search_fields = (
        "number",
        "schedule__lease__tenant__full_name",
        "schedule__lease__unit__unit_label",
    )
    autocomplete_fields = ("schedule",)
    list_select_related = ("schedule__lease__tenant", "schedule__lease__unit__property")
    fields = (
        "schedule",
        "number",
        "issued_on",
        "amount",
        "is_void",
        "notes",
        "created_by",
        "pdf_link",
        "sent_history",
    )
    readonly_fields = ("number", "created_by", "pdf_link", "sent_history")
    actions = ["send_by_email", "send_by_whatsapp"]

    def get_readonly_fields(self, request, obj=None):
        fields = super().get_readonly_fields(request, obj)
        return (*fields, "schedule") if obj is not None else fields

    def save_model(self, request, obj, form, change):
        if not change:
            obj.created_by = request.user
        super().save_model(request, obj, form, change)

    def has_send_permission(self, request):
        return has_role_perm(request.user, ADD, "billing.invoice")

    def _send(self, request, queryset, channel):
        from apps.notifications.models import Status
        from apps.notifications.service import send_invoice

        sent = problems = 0
        for invoice in queryset.live().select_related("schedule__lease__tenant"):
            row = send_invoice(invoice, channel)
            if row.status == Status.SENT:
                sent += 1
            else:
                problems += 1
                self.message_user(
                    request,
                    f"{invoice.number} ({invoice.tenant}): {row.detail or 'not sent'}",
                    messages.WARNING,
                )
        if sent:
            self.message_user(request, f"{sent} invoice(s) sent.", messages.SUCCESS)
        if not sent and not problems:
            self.message_user(request, "Void invoices are not sent.", messages.WARNING)

    @admin.action(description="Send selected invoices by email", permissions=["send"])
    def send_by_email(self, request, queryset):
        from apps.notifications.models import Channel

        self._send(request, queryset, Channel.EMAIL)

    @admin.action(description="Send selected invoices by WhatsApp", permissions=["send"])
    def send_by_whatsapp(self, request, queryset):
        from apps.notifications.models import Channel

        self._send(request, queryset, Channel.WHATSAPP)

    @admin.display(description="Tenant", ordering="schedule__lease__tenant__full_name")
    def tenant(self, obj):
        return obj.schedule.lease.tenant

    @admin.display(description="Unit")
    def unit(self, obj):
        return obj.schedule.lease.unit

    @admin.display(description="Total", ordering="amount")
    def amount_display(self, obj):
        return naira(obj.amount)

    @admin.display(description="Due", ordering="schedule__due_date")
    def due_date(self, obj):
        return obj.schedule.due_date

    @admin.display(description="Still owing")
    def balance_display(self, obj):
        return naira(obj.balance_due)

    @admin.display(description="State")
    def state(self, obj):
        if obj.is_void:
            return "Void"
        if not obj.is_current:
            return "Rent changed since: consider voiding"
        return "Paid" if obj.balance_due <= 0 else "Open"

    @admin.display(description="PDF")
    def pdf_link(self, obj):
        if not obj.pk:
            return "–"
        return format_html(
            '<a href="{}" target="_blank" rel="noopener">Open PDF invoice</a>',
            reverse("invoice-pdf", args=[obj.pk]),
        )

    @admin.display(description="Sent so far")
    def sent_history(self, obj):
        if not obj.pk:
            return "–"
        rows = obj.notifications.all()[:10]
        if not rows:
            return "Not sent yet."
        return format_html_join(
            mark_safe("<br>"),
            "{} · {} to {} · {}",
            (
                (
                    timezone.localtime(r.created_at).strftime("%d %b %Y %H:%M"),
                    r.get_channel_display(),
                    r.recipient or "no address",
                    r.get_status_display(),
                )
                for r in rows
            ),
        )
