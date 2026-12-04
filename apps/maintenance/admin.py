from django.contrib import admin, messages
from django.db.models import Case, F, IntegerField, Value, When
from django.urls import reverse
from django.utils.html import format_html

from apps.accounts.admin_mixins import RoleScopedMixin
from apps.accounts.permissions import ADD, CHANGE, has_role_perm
from apps.common.format import naira

from .models import (
    ACTIVE_STATUSES,
    MaintenancePhoto,
    MaintenanceRequest,
    Priority,
    RequestStatus,
)
from .service import CannotRecord, record_expense

PRIORITY_RANK = Case(
    When(priority=Priority.URGENT, then=Value(0)),
    When(priority=Priority.HIGH, then=Value(1)),
    When(priority=Priority.NORMAL, then=Value(2)),
    default=Value(3),
    output_field=IntegerField(),
)
STILL_OPEN = Case(
    When(status__in=list(ACTIVE_STATUSES), then=Value(0)),
    default=Value(1),
    output_field=IntegerField(),
)

PRIORITY_COLOURS = {
    Priority.URGENT: "#ba2121",
    Priority.HIGH: "#b36b00",
    Priority.NORMAL: "inherit",
    Priority.LOW: "#777",
}


class OverdueFilter(admin.SimpleListFilter):
    title = "fix-by date"
    parameter_name = "when"

    def lookups(self, request, model_admin):
        return [("overdue", "Overdue"), ("none", "No date set")]

    def queryset(self, request, queryset):
        if self.value() == "overdue":
            return queryset.overdue()
        if self.value() == "none":
            return queryset.active().filter(due_by__isnull=True)
        return queryset


class MaintenancePhotoInline(RoleScopedMixin, admin.TabularInline):
    model = MaintenancePhoto
    parent_label = "maintenance.maintenancerequest"
    extra = 0
    fields = ("image", "caption", "view")
    readonly_fields = ("view",)

    @admin.display(description="Photo")
    def view(self, obj):
        if not obj or not obj.pk:
            return "–"
        return format_html(
            '<a href="{}" target="_blank" rel="noopener">Open</a>',
            reverse("maintenance-photo", args=[obj.pk]),
        )


@admin.register(MaintenanceRequest)
class MaintenanceRequestAdmin(RoleScopedMixin, admin.ModelAdmin):
    list_display = (
        "ref",
        "title",
        "property",
        "unit",
        "priority_display",
        "status",
        "assigned_to",
        "reported_on",
        "due_display",
        "cost_display",
    )
    list_filter = (
        "status",
        "priority",
        "kind",
        ("property", admin.RelatedOnlyFieldListFilter),
        OverdueFilter,
    )
    search_fields = ("title", "description", "assigned_to", "reported_by", "unit__unit_label")
    list_select_related = ("property", "unit")
    date_hierarchy = "reported_on"
    autocomplete_fields = ("unit",)
    inlines = [MaintenancePhotoInline]
    actions = ["mark_in_progress", "mark_fixed", "record_as_expense"]
    readonly_fields = ("created_by", "expense_link", "completed_on")
    fieldsets = (
        (None, {"fields": ("property", "unit", "title", "description", "kind", "priority")}),
        (
            "Who and when",
            {
                "fields": (
                    "status",
                    "reported_on",
                    "reported_by",
                    "assigned_to",
                    "due_by",
                    "completed_on",
                )
            },
        ),
        (
            "Cost",
            {"fields": ("cost", "budget_category", "expense_link", "notes")},
        ),
    )

    def get_queryset(self, request):
        return super().get_queryset(request).annotate(_rank=PRIORITY_RANK)

    def get_ordering(self, request):
        # Jobs still being worked on first, the most urgent on top, newest report first.
        return [STILL_OPEN.asc(), PRIORITY_RANK.asc(), F("reported_on").desc(), F("id").desc()]

    def save_model(self, request, obj, form, change):
        if not change:
            obj.created_by = request.user
        super().save_model(request, obj, form, change)

    # --- columns ---
    @admin.display(description="No.", ordering="id")
    def ref(self, obj):
        return obj.reference

    @admin.display(description="Priority", ordering="_rank")
    def priority_display(self, obj):
        colour = PRIORITY_COLOURS.get(obj.priority, "inherit")
        return format_html(
            '<strong style="color:{}">{}</strong>', colour, obj.get_priority_display()
        )

    @admin.display(description="Fix by", ordering="due_by")
    def due_display(self, obj):
        if not obj.due_by:
            return "–"
        text = obj.due_by.strftime("%d %b %Y")
        if obj.is_overdue:
            return format_html('<strong style="color:#ba2121">{} (overdue)</strong>', text)
        return text

    @admin.display(description="Cost", ordering="cost")
    def cost_display(self, obj):
        return "–" if obj.cost is None else naira(obj.cost)

    @admin.display(description="Recorded as expense")
    def expense_link(self, obj):
        if not obj or not obj.expense_id:
            return "Not yet"
        return format_html(
            '<a href="{}">Expense of {}</a>',
            reverse("admin:expenses_expense_change", args=[obj.expense_id]),
            naira(obj.expense.amount),
        )

    # --- actions ---
    def _may_change(self, request) -> bool:
        if has_role_perm(request.user, CHANGE, "maintenance.maintenancerequest"):
            return True
        self.message_user(request, "You may not change maintenance requests.", messages.ERROR)
        return False

    @admin.action(description="Mark selected requests as in progress")
    def mark_in_progress(self, request, queryset):
        if not self._may_change(request):
            return
        done = 0
        for item in queryset.exclude(status__in=[RequestStatus.DONE, RequestStatus.CANCELLED]):
            item.status = RequestStatus.IN_PROGRESS
            item.save()
            done += 1
        self.message_user(request, f"{done} request(s) marked as in progress.")

    @admin.action(description="Mark selected requests as fixed")
    def mark_fixed(self, request, queryset):
        if not self._may_change(request):
            return
        done = 0
        for item in queryset.exclude(status=RequestStatus.CANCELLED):
            item.status = RequestStatus.DONE
            item.save()
            done += 1
        self.message_user(request, f"{done} request(s) marked as fixed.")

    @admin.action(description="Record the cost of selected fixed requests as an expense")
    def record_as_expense(self, request, queryset):
        # Needs the right to add expenses (Admin, Accountant, Property Manager), not to edit jobs.
        if not has_role_perm(request.user, ADD, "expenses.expense"):
            self.message_user(request, "You may not add expenses.", messages.ERROR)
            return
        made = 0
        for item in queryset.select_related("property", "unit", "budget_category"):
            try:
                record_expense(item, request.user)
                made += 1
            except CannotRecord as why:
                self.message_user(request, f"{item.reference}: {why}.", messages.WARNING)
        if made:
            self.message_user(
                request,
                f"{made} expense(s) recorded. Add the receipt on each expense.",
                messages.SUCCESS,
            )
