from datetime import date
from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from apps.properties.models import Unit, UnitStatus
from apps.tenants.models import Lease, LeaseStatus

pytestmark = pytest.mark.django_db


def refreshed(unit):
    return Unit.objects.get(pk=unit.pk)


class TestOneActiveLeasePerUnit:
    def test_validation_rejects_second_active_lease(self, lekki_unit, make_lease, make_tenant):
        make_lease(lekki_unit)
        second = Lease(
            tenant=make_tenant("Chidi"),
            unit=lekki_unit,
            start_date=date(2026, 2, 1),
            end_date=date(2027, 2, 1),
            rent_amount=Decimal("1"),
        )
        with pytest.raises(ValidationError, match="already has an active lease"):
            second.full_clean()

    def test_database_rejects_second_active_lease_even_without_validation(
        self, lekki_unit, make_lease, make_tenant
    ):
        make_lease(lekki_unit)
        with pytest.raises(IntegrityError), transaction.atomic():
            make_lease(lekki_unit, tenant=make_tenant("Chidi"))

    def test_new_lease_allowed_after_previous_one_ended(self, lekki_unit, make_lease, make_tenant):
        old = make_lease(lekki_unit)
        old.status = LeaseStatus.TERMINATED
        old.save()
        new = make_lease(lekki_unit, tenant=make_tenant("Chidi"))
        assert new.status == LeaseStatus.ACTIVE

    def test_many_inactive_leases_allowed_on_one_unit(self, lekki_unit, make_lease, make_tenant):
        make_lease(lekki_unit, status=LeaseStatus.EXPIRED)
        make_lease(lekki_unit, tenant=make_tenant("Chidi"), status=LeaseStatus.TERMINATED)
        assert lekki_unit.leases.count() == 2

    def test_same_tenant_can_hold_active_leases_on_different_units(
        self, lekki_unit, ikoyi_unit, make_lease, make_tenant
    ):
        tenant = make_tenant()
        make_lease(lekki_unit, tenant=tenant)
        make_lease(ikoyi_unit, tenant=tenant)
        assert tenant.leases.filter(status=LeaseStatus.ACTIVE).count() == 2

    def test_editing_the_active_lease_does_not_clash_with_itself(self, lekki_unit, make_lease):
        lease = make_lease(lekki_unit)
        lease.rent_amount = Decimal("3000000.00")
        lease.full_clean()
        lease.save()


class TestUnitStatusFollowsLease:
    def test_unit_becomes_occupied_when_lease_starts(self, lekki_unit, make_lease):
        assert lekki_unit.status == UnitStatus.VACANT
        make_lease(lekki_unit)
        assert refreshed(lekki_unit).status == UnitStatus.OCCUPIED

    @pytest.mark.parametrize("ended", [LeaseStatus.EXPIRED, LeaseStatus.TERMINATED])
    def test_unit_becomes_vacant_when_lease_ends(self, lekki_unit, make_lease, ended):
        lease = make_lease(lekki_unit)
        lease.status = ended
        lease.save()
        assert refreshed(lekki_unit).status == UnitStatus.VACANT

    def test_unit_becomes_vacant_when_lease_is_deleted(self, lekki_unit, make_lease):
        lease = make_lease(lekki_unit)
        lease.delete()
        assert refreshed(lekki_unit).status == UnitStatus.VACANT

    def test_unit_becomes_vacant_on_queryset_delete(self, lekki_unit, make_lease):
        make_lease(lekki_unit)
        Lease.objects.all().delete()
        assert refreshed(lekki_unit).status == UnitStatus.VACANT

    def test_moving_a_lease_to_another_unit_updates_both_units(
        self, lekki_unit, ikoyi_unit, make_lease
    ):
        lease = make_lease(lekki_unit)
        lease.unit = ikoyi_unit
        lease.save()
        assert refreshed(lekki_unit).status == UnitStatus.VACANT
        assert refreshed(ikoyi_unit).status == UnitStatus.OCCUPIED

    def test_expired_lease_creation_leaves_unit_vacant(self, lekki_unit, make_lease):
        make_lease(lekki_unit, status=LeaseStatus.EXPIRED)
        assert refreshed(lekki_unit).status == UnitStatus.VACANT

    def test_maintenance_unit_is_left_alone_when_an_old_lease_ends(self, lekki_unit, make_lease):
        old = make_lease(lekki_unit, status=LeaseStatus.EXPIRED)
        lekki_unit.status = UnitStatus.MAINTENANCE
        lekki_unit.save()
        old.save()
        assert refreshed(lekki_unit).status == UnitStatus.MAINTENANCE

    def test_unit_cannot_be_marked_occupied_without_an_active_lease(self, lekki_unit):
        lekki_unit.status = UnitStatus.OCCUPIED
        with pytest.raises(ValidationError, match="active lease"):
            lekki_unit.full_clean()

    def test_unit_with_active_lease_cannot_be_marked_vacant(self, lekki_unit, make_lease):
        make_lease(lekki_unit)
        unit = refreshed(lekki_unit)
        unit.status = UnitStatus.VACANT
        with pytest.raises(ValidationError, match="active lease"):
            unit.full_clean()


class TestLeaseRules:
    def test_end_date_must_be_after_start_date(self, lekki_unit, make_tenant):
        lease = Lease(
            tenant=make_tenant(),
            unit=lekki_unit,
            start_date=date(2026, 6, 1),
            end_date=date(2026, 6, 1),
            rent_amount=Decimal("1"),
        )
        with pytest.raises(ValidationError, match="end date must be after"):
            lease.full_clean()

    def test_database_enforces_end_after_start(self, lekki_unit, make_lease):
        with pytest.raises(IntegrityError), transaction.atomic():
            make_lease(lekki_unit, start_date=date(2026, 6, 1), end_date=date(2026, 5, 1))

    def test_money_is_exact_decimal(self, lekki_unit, make_lease):
        lease = make_lease(lekki_unit, rent_amount=Decimal("1234567.89"))
        lease.refresh_from_db()
        assert lease.rent_amount == Decimal("1234567.89")
        assert isinstance(lease.rent_amount, Decimal)

    def test_negative_money_rejected(self, lekki_unit, make_tenant):
        lease = Lease(
            tenant=make_tenant(),
            unit=lekki_unit,
            start_date=date(2026, 1, 1),
            end_date=date(2027, 1, 1),
            rent_amount=Decimal("-1"),
        )
        with pytest.raises(ValidationError) as exc:
            lease.full_clean()
        assert "rent_amount" in exc.value.message_dict

    def test_unit_label_unique_within_property_only(self, lekki, ikoyi, lekki_unit):
        Unit.objects.create(property=ikoyi, unit_label="A1")  # same label, other property: fine
        with pytest.raises(IntegrityError), transaction.atomic():
            Unit.objects.create(property=lekki, unit_label="A1")

    def test_leased_unit_cannot_be_deleted(self, lekki_unit, make_lease):
        from django.db.models import ProtectedError

        make_lease(lekki_unit)
        with pytest.raises(ProtectedError):
            lekki_unit.delete()
