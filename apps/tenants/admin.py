from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.db.models import Prefetch
from django.urls import reverse

from apps.accounts.admin_mixins import RoleScopedMixin
from apps.accounts.models import Role
from apps.accounts.permissions import CHANGE, has_role_perm
from apps.common.format import naira
from apps.documents.admin import TenantDocumentInline

from .forms import LeaseAdminForm
from .models import (
    DepositEntry,
    Lease,
    LeaseStatus,
    MoveOut,
    MoveOutItem,
    RentSchedule,
    Tenant,
)


class LeaseInline(RoleScopedMixin, admin.TabularInline):
    model = Lease
    parent_label = "tenants.tenant"
    extra = 0
    fields = (
        "unit",
        "start_date",
        "end_date",
        "rent_amount",
        "frequency",
        "service_charge",
        "caution_deposit",
        "status",
    )
    autocomplete_fields = ("unit",)
    show_change_link = True


@admin.register(Tenant)
class TenantAdmin(RoleScopedMixin, admin.ModelAdmin):
    list_display = ("full_name", "phone", "email", "current_units", "portal_access")
    list_filter = (("leases__unit__property", admin.RelatedOnlyFieldListFilter),)
    actions = ["invite_to_portal", "switch_off_portal"]
    search_fields = (
        "full_name",
        "phone",
        "whatsapp",
        "email",
        "leases__unit__unit_label",
        "leases__unit__property__name",
    )
    inlines = [LeaseInline, TenantDocumentInline]

    def get_queryset(self, request):
        active_leases = Lease.objects.filter(status=LeaseStatus.ACTIVE).select_related(
            "unit__property"
        )
        return (
            super()
            .get_queryset(request)
            .select_related("portal_account")
            .prefetch_related(Prefetch("leases", queryset=active_leases, to_attr="active_leases"))
        )

    def get_actions(self, request):
        actions = super().get_actions(request)
        # Giving a tenant access to their money details is a change to their record.
        if not has_role_perm(request.user, CHANGE, "tenants.tenant"):
            actions.pop("invite_to_portal", None)
            actions.pop("switch_off_portal", None)
        return actions

    @admin.action(description="Invite to the tenant portal (emails them a link)")
    def invite_to_portal(self, request, queryset):
        if not has_role_perm(request.user, CHANGE, "tenants.tenant"):
            raise PermissionDenied
        from apps.portal.service import CannotInvite, invite

        for tenant in queryset:
            try:
                account, link, outcome = invite(tenant, request.user)
            except CannotInvite as exc:
                self.message_user(request, str(exc), messages.WARNING)
                continue
            if outcome.ok:
                self.message_user(
                    request, f"Invitation emailed to {account.email}.", messages.SUCCESS
                )
            else:
                # Email is not set up (or failed): staff can pass the link on themselves.
                self.message_user(
                    request,
                    f"{tenant.full_name}'s portal login is ready, but the email was not sent "
                    f"({outcome.detail}) Give them this link yourself (valid for 7 days): {link}",
                    messages.WARNING,
                )

    @admin.action(description="Switch off tenant portal access")
    def switch_off_portal(self, request, queryset):
        if not has_role_perm(request.user, CHANGE, "tenants.tenant"):
            raise PermissionDenied
        from apps.portal.service import switch_off

        done = sum(1 for tenant in queryset if switch_off(tenant))
        self.message_user(request, f"Portal access switched off for {done} tenant(s).")

    @admin.display(description="Portal")
    def portal_access(self, obj):
        account = getattr(obj, "portal_account", None)
        return account.state if account else "Not invited"

    def get_exclude(self, request, obj=None):
        # Data minimisation (Nigeria Data Protection Act 2023): Viewers never see ID numbers.
        if request.user.role == Role.VIEWER and not request.user.is_superuser:
            return ("id_type", "id_number")
        return super().get_exclude(request, obj)

    def save_model(self, request, obj, form, change):
        if not change:
            obj.created_by = request.user
        super().save_model(request, obj, form, change)

    def save_formset(self, request, form, formset, change):
        instances = formset.save(commit=False)
        for gone in formset.deleted_objects:
            gone.delete()
        for obj in instances:
            if hasattr(obj, "uploaded_by") and not obj.pk:
                obj.uploaded_by = request.user  # who added the document
            obj.save()
        formset.save_m2m()

    @admin.display(description="Current unit(s)")
    def current_units(self, obj):
        return ", ".join(str(lease.unit) for lease in obj.active_leases) or "–"


class ReadOnlyInline(RoleScopedMixin, admin.TabularInline):
    """Context on the lease page. Changes are made on each record's own screen."""

    extra = 0
    can_delete = False
    show_change_link = True

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class RentScheduleInline(ReadOnlyInline):
    model = RentSchedule
    verbose_name_plural = "rent schedule"
    fields = ("period_start", "period_end", "due_date", "amount_due", "amount_paid", "status")
    readonly_fields = fields


class DepositEntryInline(ReadOnlyInline):
    model = DepositEntry
    verbose_name_plural = "caution deposit ledger"
    fields = ("date", "kind", "amount", "reason")
    readonly_fields = fields


class EndingSoonFilter(admin.SimpleListFilter):
    title = "ending soon"
    parameter_name = "ending"

    def lookups(self, request, model_admin):
        return [("30", "Within 30 days"), ("60", "Within 60 days"), ("90", "Within 90 days")]

    def queryset(self, request, queryset):
        if self.value() in ("30", "60", "90"):
            from .expiry import expiring_leases

            ids = expiring_leases(request.user, int(self.value())).values("pk")
            return queryset.filter(pk__in=ids)
        return queryset


@admin.register(Lease)
class LeaseAdmin(RoleScopedMixin, admin.ModelAdmin):
    form = LeaseAdminForm
    list_display = (
        "tenant",
        "unit",
        "rent",
        "frequency",
        "start_date",
        "end_date",
        "status",
        "has_agreement",
    )
    list_filter = (
        "status",
        EndingSoonFilter,
        "frequency",
        ("unit__property", admin.RelatedOnlyFieldListFilter),
        ("end_date", admin.DateFieldListFilter),
    )
    search_fields = (
        "tenant__full_name",
        "tenant__phone",
        "unit__unit_label",
        "unit__property__name",
    )
    autocomplete_fields = ("tenant", "unit")
    list_select_related = ("tenant", "unit__property")
    inlines = [RentScheduleInline, DepositEntryInline]
    readonly_fields = ("deposit_position", "increase_letters")

    def get_inlines(self, request, obj):
        # The schedule and deposit ledger only make sense once the lease exists.
        return self.inlines if obj is not None else []

    @admin.display(description="Rent-increase letters")
    def increase_letters(self, obj):
        if not obj.pk:
            return "–"
        from django.utils.html import format_html

        count = obj.increase_notices.count()
        return format_html(
            '{} letter(s) so far. <a href="{}?lease={}">Draft a rent-increase letter</a>',
            count,
            reverse("admin:letters_increasenotice_add"),
            obj.pk,
        )

    @admin.display(description="Caution deposit position")
    def deposit_position(self, obj):
        if not obj.pk:
            return "–"
        return f"{naira(obj.deposit_held)} held (expected {naira(obj.caution_deposit)})"

    @admin.display(description="Rent", ordering="rent_amount")
    def rent(self, obj):
        return naira(obj.rent_amount)

    @admin.display(description="Agreement", boolean=True)
    def has_agreement(self, obj):
        return bool(obj.agreement_file)


# --- Rent schedule, deposits and move-out ------------------------------------------------------


class OverdueFilter(admin.SimpleListFilter):
    title = "overdue"
    parameter_name = "overdue"

    def lookups(self, request, model_admin):
        return [("yes", "Overdue"), ("no", "Not overdue")]

    def queryset(self, request, queryset):
        from django.utils import timezone

        today = timezone.localdate()
        owing = queryset.outstanding()
        if self.value() == "yes":
            return owing.filter(due_date__lt=today)
        if self.value() == "no":
            return queryset.exclude(pk__in=owing.filter(due_date__lt=today).values("pk"))
        return queryset


@admin.register(RentSchedule)
class RentScheduleAdmin(RoleScopedMixin, admin.ModelAdmin):
    """Admins can add, correct or write off any entry. Hand-edited entries are never overwritten."""

    list_display = (
        "tenant",
        "unit",
        "period_start",
        "period_end",
        "due_date",
        "amount_due_display",
        "amount_paid_display",
        "balance_display",
        "status",
    )
    list_filter = (
        "status",
        OverdueFilter,
        ("due_date", admin.DateFieldListFilter),
        ("lease__unit__property", admin.RelatedOnlyFieldListFilter),
    )
    search_fields = (
        "lease__tenant__full_name",
        "lease__tenant__phone",
        "lease__unit__unit_label",
        "lease__unit__property__name",
    )
    autocomplete_fields = ("lease",)
    list_select_related = ("lease__tenant", "lease__unit__property")
    fields = (
        "lease",
        "period_start",
        "period_end",
        "due_date",
        "amount_due",
        "waived",
        "notes",
        "amount_paid",
        "status",
        "is_manual",
    )
    readonly_fields = ("amount_paid", "status", "is_manual")
    actions = ["record_as_opening_balance", "create_invoices"]

    def get_readonly_fields(self, request, obj=None):
        fields = super().get_readonly_fields(request, obj)
        return (*fields, "lease") if obj is not None else fields

    def save_model(self, request, obj, form, change):
        if not change or {"period_start", "period_end", "due_date", "amount_due", "waived"} & set(
            form.changed_data
        ):
            obj.is_manual = True
        super().save_model(request, obj, form, change)

    def has_record_payment_permission(self, request):
        from apps.accounts.permissions import ADD, has_role_perm

        return has_role_perm(request.user, ADD, "billing.payment")

    @admin.action(
        description="Mark as already paid before this system (opening balance)",
        permissions=["record_payment"],
    )
    def record_as_opening_balance(self, request, queryset):
        """For go-live: rent that was paid before the system. Creates no receipt or new income."""
        from apps.billing.models import Payment, PaymentMethod

        done = 0
        for row in queryset.outstanding().filter(waived=False):
            Payment.objects.create(
                schedule=row,
                amount=row.balance,
                paid_on=row.due_date,
                method=PaymentMethod.OPENING,
                reference="Opening balance",
                recorded_by=request.user,
            )
            done += 1
        self.message_user(request, f"{done} rent period(s) marked as already paid.")

    def has_invoice_permission(self, request):
        from apps.accounts.permissions import ADD, has_role_perm

        return has_role_perm(request.user, ADD, "billing.invoice")

    @admin.action(
        description="Create invoices for the selected rent periods", permissions=["invoice"]
    )
    def create_invoices(self, request, queryset):
        """Invoices are also made automatically 30 days before rent falls due."""
        from apps.notifications.service import get_or_create_invoice

        made = skipped = 0
        for row in queryset.outstanding().filter(waived=False).select_related("lease__tenant"):
            _, created = get_or_create_invoice(row, user=request.user)
            made += created
            skipped += not created
        self.message_user(
            request,
            f"{made} invoice(s) created. {skipped} already had one. "
            "Paid and waived rows are skipped.",
        )

    @admin.display(description="Tenant", ordering="lease__tenant__full_name")
    def tenant(self, obj):
        return obj.lease.tenant

    @admin.display(description="Unit")
    def unit(self, obj):
        return obj.lease.unit

    @admin.display(description="Rent due", ordering="amount_due")
    def amount_due_display(self, obj):
        return naira(obj.amount_due)

    @admin.display(description="Paid", ordering="amount_paid")
    def amount_paid_display(self, obj):
        return naira(obj.amount_paid)

    @admin.display(description="Balance")
    def balance_display(self, obj):
        return naira(obj.balance)


@admin.register(DepositEntry)
class DepositEntryAdmin(RoleScopedMixin, admin.ModelAdmin):
    list_display = ("date", "lease", "kind", "amount_display", "reason")
    list_filter = ("kind", ("date", admin.DateFieldListFilter))
    search_fields = ("lease__tenant__full_name", "lease__unit__unit_label", "reason")
    autocomplete_fields = ("lease",)
    list_select_related = ("lease__tenant", "lease__unit__property")
    fields = ("lease", "kind", "amount", "date", "reason", "recorded_by")
    readonly_fields = ("recorded_by",)

    def save_model(self, request, obj, form, change):
        if not change:
            obj.recorded_by = request.user
        super().save_model(request, obj, form, change)

    @admin.display(description="Amount", ordering="amount")
    def amount_display(self, obj):
        return naira(obj.amount)


class MoveOutItemInline(RoleScopedMixin, admin.TabularInline):
    model = MoveOutItem
    parent_label = "tenants.moveout"
    extra = 1
    fields = ("label", "done", "checked_on", "notes")


@admin.register(MoveOut)
class MoveOutAdmin(RoleScopedMixin, admin.ModelAdmin):
    list_display = ("lease", "move_out_date", "status", "checklist_progress", "completed_on")
    list_filter = ("status", ("lease__unit__property", admin.RelatedOnlyFieldListFilter))
    search_fields = ("lease__tenant__full_name", "lease__unit__unit_label")
    autocomplete_fields = ("lease",)
    list_select_related = ("lease__tenant", "lease__unit__property")
    inlines = [MoveOutItemInline]
    fields = ("lease", "move_out_date", "status", "completed_on", "notes")
    readonly_fields = ("completed_on",)

    def get_queryset(self, request):
        return super().get_queryset(request).prefetch_related("items")

    @admin.display(description="Checklist")
    def checklist_progress(self, obj):
        return obj.progress
