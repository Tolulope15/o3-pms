from datetime import timedelta

from django import forms
from django.contrib import admin
from django.urls import reverse
from django.utils import timezone
from django.utils.html import format_html

from apps.accounts.admin_mixins import RoleScopedMixin

from .models import TenantDocument


class ExpiryFilter(admin.SimpleListFilter):
    title = "expiry"
    parameter_name = "expiry"

    def lookups(self, request, model_admin):
        return [
            ("expired", "Expired"),
            ("30", "Expires within 30 days"),
            ("90", "Expires within 90 days"),
            ("none", "No expiry date"),
        ]

    def queryset(self, request, queryset):
        today = timezone.localdate()
        value = self.value()
        if value == "expired":
            return queryset.filter(expiry_date__lt=today)
        if value in ("30", "90"):
            return queryset.filter(
                expiry_date__gte=today, expiry_date__lte=today + timedelta(days=int(value))
            )
        if value == "none":
            return queryset.filter(expiry_date__isnull=True)
        return queryset


def open_link(obj):
    if not obj or not obj.pk:
        return "–"
    return format_html(
        '<a href="{}" target="_blank" rel="noopener">Open</a>',
        reverse("tenant-document", args=[obj.pk]),
    )


class TenantDocumentForm(forms.ModelForm):
    class Meta:
        model = TenantDocument
        fields = ("tenant", "lease", "doc_type", "title", "file", "expiry_date", "notes")


@admin.register(TenantDocument)
class TenantDocumentAdmin(RoleScopedMixin, admin.ModelAdmin):
    form = TenantDocumentForm
    list_display = ("tenant", "doc_type", "title", "expiry", "uploaded_at", "open")
    list_filter = ("doc_type", ExpiryFilter)
    search_fields = ("tenant__full_name", "title", "notes")
    list_select_related = ("tenant",)
    autocomplete_fields = ("tenant",)
    readonly_fields = ("uploaded_by", "uploaded_at", "open")
    date_hierarchy = "uploaded_at"

    def get_fields(self, request, obj=None):
        fields = ["tenant", "lease", "doc_type", "title", "file", "expiry_date", "notes"]
        return fields + (["open", "uploaded_by", "uploaded_at"] if obj else [])

    def save_model(self, request, obj, form, change):
        if not change:
            obj.uploaded_by = request.user
        super().save_model(request, obj, form, change)

    @admin.display(description="Expires", ordering="expiry_date")
    def expiry(self, obj):
        if not obj.expiry_date:
            return "–"
        text = obj.expiry_date.strftime("%d %b %Y")
        if obj.is_expired:
            return format_html('<strong style="color:#ba2121">{} (expired)</strong>', text)
        return text

    @admin.display(description="File")
    def open(self, obj):
        return open_link(obj)


class TenantDocumentInline(RoleScopedMixin, admin.TabularInline):
    """Documents on the tenant's own page."""

    model = TenantDocument
    parent_label = "tenants.tenant"
    extra = 0
    fields = ("doc_type", "title", "file", "expiry_date", "open")
    readonly_fields = ("open",)
    verbose_name_plural = "documents (ID copies, agreements...)"

    @admin.display(description="File")
    def open(self, obj):
        return open_link(obj)

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        return super().formfield_for_foreignkey(db_field, request, **kwargs)
