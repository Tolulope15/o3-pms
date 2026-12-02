from django.contrib import admin

from apps.accounts.admin_mixins import RoleScopedMixin

from .models import Notification


@admin.register(Notification)
class NotificationAdmin(RoleScopedMixin, admin.ModelAdmin):
    """The record of every invoice and reminder. Written by the system, so it is read-only."""

    list_display = ("created_at", "tenant", "kind", "channel", "recipient", "status", "detail")
    list_filter = (
        "status",
        "channel",
        "kind",
        ("created_at", admin.DateFieldListFilter),
        ("schedule__lease__unit__property", admin.RelatedOnlyFieldListFilter),
    )
    search_fields = ("tenant__full_name", "recipient", "invoice__number")
    list_select_related = ("tenant", "invoice")
    date_hierarchy = "created_at"

    def get_readonly_fields(self, request, obj=None):
        return [f.name for f in self.model._meta.fields]

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False
