from django.contrib import admin
from django.http import HttpResponseRedirect
from django.urls import reverse

from apps.accounts.admin_mixins import RoleScopedMixin

from .models import Company


@admin.register(Company)
class CompanyAdmin(RoleScopedMixin, admin.ModelAdmin):
    fieldsets = (
        (
            "Company (printed on letterheads)",
            {"fields": ("name", "tagline", "rc_number", "address", "phone", "email")},
        ),
        (
            "Bank details (printed on invoices)",
            {"fields": ("bank_name", "account_name", "account_number")},
        ),
        ("Numbering", {"fields": ("invoice_prefix", "receipt_prefix")}),
        (
            "Lease-expiry alerts",
            {"fields": ("expiry_alert_first_days", "expiry_alert_second_days", "alert_email")},
        ),
        (
            "Rent-increase letters",
            {
                "fields": (
                    "signatory_name",
                    "signatory_title",
                    "signature_image",
                    "increase_notice_months_recommended",
                    "increase_notice_months_minimum",
                    "increase_pay_before_days",
                    "increase_letter_title",
                    "increase_letter_body",
                )
            },
        ),
    )

    def has_add_permission(self, request, obj=None):
        return super().has_add_permission(request) and not Company.objects.exists()

    def has_delete_permission(self, request, obj=None):
        return False  # receipts and invoices depend on it

    def changelist_view(self, request, extra_context=None):
        # Single record: go straight to the form.
        company = Company.get()
        return HttpResponseRedirect(reverse("admin:company_company_change", args=[company.pk]))
