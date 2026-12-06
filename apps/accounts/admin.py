from django.contrib import admin, messages
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from django.contrib.auth.models import Group

from apps.audit.models import AuditAction, AuditLog

from . import twofactor
from .admin_mixins import RoleScopedMixin
from .models import Role, User

# Access is decided by the role matrix, so Django's groups and per-model permissions are unused.
admin.site.unregister(Group)


@admin.register(User)
class UserAdmin(RoleScopedMixin, BaseUserAdmin):
    list_display = (
        "username",
        "full_name",
        "email",
        "role",
        "two_factor_status",
        "is_active",
        "last_login",
    )
    actions = ["reset_two_factor"]
    list_filter = ("role", "is_active")
    search_fields = ("username", "first_name", "last_name", "email")
    ordering = ("username",)
    filter_horizontal = ("assigned_properties",)

    fieldsets = (
        (None, {"fields": ("username", "password")}),
        ("Personal info", {"fields": ("first_name", "last_name", "email")}),
        ("Access", {"fields": ("role", "assigned_properties", "is_active")}),
        ("Important dates", {"fields": ("last_login", "date_joined")}),
    )
    add_fieldsets = (
        (
            None,
            {
                "classes": ("wide",),
                "fields": (
                    "username",
                    "email",
                    "first_name",
                    "last_name",
                    "role",
                    "assigned_properties",
                    "password1",
                    "password2",
                ),
            },
        ),
    )

    @admin.display(description="Name", ordering="first_name")
    def full_name(self, obj):
        return obj.get_full_name()

    @admin.display(description="Two-factor")
    def two_factor_status(self, obj):
        if not twofactor.is_required(obj):
            return "Not needed"
        return "On" if twofactor.has_confirmed_device(obj) else "Not set up yet"

    def get_queryset(self, request):
        return super().get_queryset(request).select_related("two_factor")

    def get_actions(self, request):
        actions = super().get_actions(request)
        if not (request.user.is_superuser or request.user.role == Role.ADMIN):
            actions.pop("reset_two_factor", None)
        return actions

    @admin.action(description="Reset two-factor sign-in (they set it up again at next sign-in)")
    def reset_two_factor(self, request, queryset):
        if not (request.user.is_superuser or request.user.role == Role.ADMIN):
            self.message_user(request, "Only an Admin can reset two-factor.", messages.ERROR)
            return
        done = 0
        for user in queryset:
            if twofactor.reset(user):
                done += 1
                AuditLog.objects.create(
                    user=request.user,
                    user_repr=request.user.get_username(),
                    action=AuditAction.UPDATE,
                    model="accounts.user",
                    object_id=str(user.pk),
                    object_repr=str(user),
                    changes={"two_factor": {"old": "on", "new": "reset"}},
                )
        self.message_user(request, f"Two-factor was reset for {done} user(s).", messages.SUCCESS)
