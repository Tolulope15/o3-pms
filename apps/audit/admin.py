import json

from django.contrib import admin
from django.utils.html import format_html

from apps.accounts.admin_mixins import RoleScopedMixin

from .models import AuditLog


@admin.register(AuditLog)
class AuditLogAdmin(RoleScopedMixin, admin.ModelAdmin):
    """Read-only. Only Admins can open it, and nobody can edit or delete entries."""

    list_display = ("timestamp", "user_repr", "action", "model", "object_repr")
    list_filter = ("action", "model", "user")
    search_fields = ("user_repr", "object_repr", "object_id", "model")
    date_hierarchy = "timestamp"
    fields = ("timestamp", "user_repr", "action", "model", "object_id", "object_repr", "details")
    readonly_fields = fields

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    @admin.display(description="Changes (old → new)")
    def details(self, obj):
        return format_html(
            "<pre>{}</pre>", json.dumps(obj.changes, indent=2, ensure_ascii=False, sort_keys=True)
        )
