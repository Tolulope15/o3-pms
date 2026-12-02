from django.contrib import admin
from django.db.models import Count, Q

from apps.accounts.admin_mixins import RoleScopedMixin
from apps.common.format import naira

from .models import Property, Unit, UnitStatus


class UnitInline(RoleScopedMixin, admin.TabularInline):
    model = Unit
    parent_label = "properties.property"
    extra = 0
    fields = ("unit_label", "type", "bedrooms", "status", "current_rent")
    show_change_link = True


@admin.register(Property)
class PropertyAdmin(RoleScopedMixin, admin.ModelAdmin):
    list_display = ("name", "area", "type", "status", "unit_count", "occupied_count")
    list_filter = ("area", "type", "status")
    search_fields = ("name", "address", "area")
    inlines = [UnitInline]

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .annotate(
                _units=Count("units"),
                _occupied=Count("units", filter=Q(units__status=UnitStatus.OCCUPIED)),
            )
        )

    @admin.display(description="Units", ordering="_units")
    def unit_count(self, obj):
        return obj._units

    @admin.display(description="Occupied", ordering="_occupied")
    def occupied_count(self, obj):
        return obj._occupied


@admin.register(Unit)
class UnitAdmin(RoleScopedMixin, admin.ModelAdmin):
    list_display = ("unit_label", "property", "type", "bedrooms", "status", "rent")
    list_filter = (
        ("property", admin.RelatedOnlyFieldListFilter),
        "property__area",
        "status",
        "type",
    )
    search_fields = ("unit_label", "property__name", "property__area")
    list_select_related = ("property",)

    def get_readonly_fields(self, request, obj=None):
        from apps.tenants.models import LeaseStatus

        if obj is not None and obj.leases.filter(status=LeaseStatus.ACTIVE).exists():
            return ("status",)
        return ()

    @admin.display(description="Current rent", ordering="current_rent")
    def rent(self, obj):
        return naira(obj.current_rent)
