from datetime import date
from decimal import Decimal

import pytest
from django.core.management import call_command
from django.utils import timezone

from apps.audit.models import AuditLog
from apps.billing.models import Payment
from apps.tenants.models import Lease, LeaseStatus, RentSchedule
from apps.tenants.schedule import add_months, sync_schedule

pytestmark = pytest.mark.django_db


def rows(lease):
    return list(lease.schedule.order_by("period_start"))


class TestGeneration:
    @pytest.mark.parametrize(
        ("frequency", "count"), [("annual", 1), ("biannual", 2), ("quarterly", 4), ("monthly", 12)]
    )
    def test_one_year_lease_gets_the_right_number_of_periods(
        self, lekki_unit, make_lease, frequency, count
    ):
        lease = make_lease(lekki_unit, frequency=frequency)
        schedule = rows(lease)
        assert len(schedule) == count
        assert schedule[0].period_start == date(2026, 1, 1)
        assert schedule[-1].period_end == date(2026, 12, 31)

    def test_periods_follow_each_other_without_gaps_or_overlap(self, lekki_unit, make_lease):
        schedule = rows(make_lease(lekki_unit, frequency="quarterly"))
        for before, after in zip(schedule, schedule[1:], strict=False):
            assert after.period_start == date.fromordinal(before.period_end.toordinal() + 1)

    def test_multi_year_lease(self, lekki_unit, make_lease):
        lease = make_lease(lekki_unit, end_date=date(2028, 1, 1))
        assert [r.period_start for r in rows(lease)] == [date(2026, 1, 1), date(2027, 1, 1)]

    def test_amount_is_rent_plus_service_charge(self, lekki_unit, make_lease):
        lease = make_lease(
            lekki_unit, rent_amount=Decimal("2000000"), service_charge=Decimal("350000.50")
        )
        assert rows(lease)[0].amount_due == Decimal("2350000.50")

    def test_rent_is_due_on_the_first_day_of_each_period(self, lekki_unit, make_lease):
        for row in rows(make_lease(lekki_unit, frequency="quarterly")):
            assert row.due_date == row.period_start

    def test_due_date_offset_is_configurable(self, settings, lekki_unit, make_lease):
        settings.RENT_DUE_OFFSET_DAYS = 5
        row = rows(make_lease(lekki_unit))[0]
        assert row.due_date == date(2026, 1, 6)

    def test_month_end_start_does_not_drift(self, lekki_unit, make_lease):
        lease = make_lease(
            lekki_unit,
            frequency="monthly",
            start_date=date(2026, 1, 31),
            end_date=date(2026, 6, 30),
        )
        assert [r.period_start for r in rows(lease)] == [
            date(2026, 1, 31),
            date(2026, 2, 28),
            date(2026, 3, 31),
            date(2026, 4, 30),
            date(2026, 5, 31),
        ]

    def test_add_months_handles_leap_years_and_year_ends(self):
        assert add_months(date(2028, 1, 31), 1) == date(2028, 2, 29)
        assert add_months(date(2026, 11, 15), 3) == date(2027, 2, 15)
        assert add_months(date(2026, 12, 1), 12) == date(2027, 12, 1)

    def test_new_rows_start_unpaid(self, lekki_unit, make_lease):
        row = rows(make_lease(lekki_unit))[0]
        assert row.status == "unpaid" and row.amount_paid == 0 and not row.is_manual

    def test_inactive_lease_gets_no_schedule(self, lekki_unit, make_lease):
        assert not rows(make_lease(lekki_unit, status=LeaseStatus.EXPIRED))

    def test_creating_a_lease_adds_no_extra_audit_noise(self, lekki_unit, make_lease):
        lease = make_lease(lekki_unit, frequency="monthly")
        entries = AuditLog.objects.filter(model="tenants.lease", object_id=str(lease.pk))
        assert [e.action for e in entries] == ["create"]

    def test_sync_is_idempotent(self, lekki_unit, make_lease):
        lease = make_lease(lekki_unit, frequency="monthly")
        assert sync_schedule(lease) == {"created": 0, "updated": 0, "removed": 0}

    def test_management_command_rebuilds_missing_schedules(self, lekki_unit, make_lease):
        lease = make_lease(lekki_unit, frequency="quarterly")
        RentSchedule.objects.all().delete()
        call_command("generate_rent_schedules", verbosity=0)
        assert len(rows(lease)) == 4


class TestEditingALease:
    def test_changing_the_rent_updates_untouched_entries(self, lekki_unit, make_lease):
        lease = make_lease(lekki_unit, frequency="monthly")
        lease.rent_amount = Decimal("300000")
        lease.save()
        assert {r.amount_due for r in rows(lease)} == {Decimal("300000.00")}

    def test_entries_with_payments_keep_their_amount(self, lekki_unit, make_lease):
        lease = make_lease(lekki_unit, frequency="monthly", rent_amount=Decimal("100000"))
        first = rows(lease)[0]
        Payment.objects.create(schedule=first, amount=Decimal("40000"), paid_on=date(2026, 1, 3))
        lease.rent_amount = Decimal("150000")
        lease.save()
        first.refresh_from_db()
        assert first.amount_due == Decimal("100000.00")
        assert all(r.amount_due == Decimal("150000.00") for r in rows(lease)[1:])

    def test_hand_edited_entries_are_never_overwritten(self, lekki_unit, make_lease):
        lease = make_lease(lekki_unit, frequency="monthly", rent_amount=Decimal("100000"))
        special = rows(lease)[2]
        special.amount_due = Decimal("50000")
        special.is_manual = True
        special.save()
        lease.rent_amount = Decimal("120000")
        lease.save()
        special.refresh_from_db()
        assert special.amount_due == Decimal("50000.00")

    def test_waived_entries_are_left_alone(self, lekki_unit, make_lease):
        lease = make_lease(lekki_unit, frequency="monthly")
        waived = rows(lease)[0]
        waived.waived = True
        waived.save()
        lease.rent_amount = Decimal("1")
        lease.save()
        waived.refresh_from_db()
        assert waived.status == "waived" and waived.amount_due == Decimal("2500000.00")

    def test_changing_the_start_date_does_not_leave_duplicates(self, lekki_unit, make_lease):
        lease = make_lease(lekki_unit, frequency="monthly")
        lease.start_date = date(2026, 1, 15)
        lease.end_date = date(2027, 1, 15)
        lease.save()
        starts = [r.period_start for r in rows(lease)]
        assert len(starts) == len(set(starts)) == 12
        assert starts[0] == date(2026, 1, 15)

    def test_extending_the_lease_adds_periods(self, lekki_unit, make_lease):
        lease = make_lease(lekki_unit)
        lease.end_date = date(2028, 1, 1)
        lease.save()
        assert len(rows(lease)) == 2

    def test_a_schedule_change_is_audited_as_one_summary_entry(self, lekki_unit, make_lease):
        lease = make_lease(lekki_unit, frequency="monthly")
        lease.rent_amount = Decimal("300000")
        lease.save()
        summaries = [
            e
            for e in AuditLog.objects.filter(model="tenants.lease", object_id=str(lease.pk))
            if "rent_schedule" in e.changes
        ]
        assert len(summaries) == 1
        assert "12 updated" in summaries[0].changes["rent_schedule"]["new"]

    def test_unrelated_edits_do_not_touch_the_schedule(self, lekki_unit, make_lease):
        lease = make_lease(lekki_unit, frequency="monthly")
        before = [(r.pk, r.updated_at) for r in rows(lease)]
        lease.caution_deposit = Decimal("500000")
        lease.save()
        assert [(r.pk, r.updated_at) for r in rows(lease)] == before


class TestEndingALease:
    def test_future_unpaid_rent_is_removed_when_a_lease_is_terminated(self, lekki_unit, make_lease):
        lease = make_lease(lekki_unit, frequency="monthly")
        lease.status = LeaseStatus.TERMINATED
        lease.save()
        today = timezone.localdate()
        remaining = rows(lease)
        assert all(r.due_date < today for r in remaining)

    def test_past_arrears_survive_termination(self, lekki_unit, make_lease):
        lease = make_lease(lekki_unit, frequency="monthly")
        Lease.objects.filter(pk=lease.pk).update(status=LeaseStatus.TERMINATED)
        lease.refresh_from_db()
        sync_schedule(lease, today=date(2026, 6, 15))
        assert [r.due_date.month for r in rows(lease)] == [1, 2, 3, 4, 5, 6]

    def test_paid_future_rent_is_kept_on_termination(self, lekki_unit, make_lease):
        lease = make_lease(lekki_unit, frequency="monthly")
        december = rows(lease)[-1]
        Payment.objects.create(schedule=december, amount=Decimal("100"), paid_on=date(2026, 1, 2))
        Lease.objects.filter(pk=lease.pk).update(status=LeaseStatus.TERMINATED)
        lease.refresh_from_db()
        sync_schedule(lease, today=date(2026, 3, 1))
        assert december.pk in {r.pk for r in rows(lease)}

    def test_reactivating_a_lease_restores_missing_entries(self, lekki_unit, make_lease):
        lease = make_lease(lekki_unit, frequency="monthly")
        Lease.objects.filter(pk=lease.pk).update(status=LeaseStatus.TERMINATED)
        lease.refresh_from_db()
        sync_schedule(lease, today=date(2026, 1, 1))
        assert not rows(lease)
        lease.status = LeaseStatus.ACTIVE
        lease.save()
        assert len(rows(lease)) == 12

    def test_deleting_a_lease_with_no_payments_removes_its_schedule(self, lekki_unit, make_lease):
        lease = make_lease(lekki_unit, frequency="monthly")
        lease.delete()
        assert not RentSchedule.objects.exists()

    def test_a_lease_with_payments_cannot_be_deleted(self, lekki_unit, make_lease):
        from django.db.models import ProtectedError

        lease = make_lease(lekki_unit)
        Payment.objects.create(
            schedule=rows(lease)[0], amount=Decimal("1000"), paid_on=date(2026, 1, 2)
        )
        with pytest.raises(ProtectedError):
            lease.delete()
