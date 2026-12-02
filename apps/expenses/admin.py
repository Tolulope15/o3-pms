from django.contrib import admin

from apps.accounts.admin_mixins import RoleScopedMixin

from .models import ExpenseCategory


@admin.register(ExpenseCategory)
class ExpenseCategoryAdmin(RoleScopedMixin, admin.ModelAdmin):
    list_display = ("name", "description", "is_active", "sort_order")
    list_editable = ("is_active", "sort_order")
    list_filter = ("is_active",)
    search_fields = ("name", "description")
