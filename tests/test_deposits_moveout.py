from datetime import date
from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse

from apps.tenants.models import (
    DEFAULT_MOVE_OUT_ITEMS,
    DepositEntry,
    DepositKind,
    MoveOut,
    MoveOutItem,
    MoveOutStatus,
)
from tests.helpers import management_fields

pytestmark = pytest.mark.django_db


@pytest.fixture
def lease(lekki_unit, make_lease):
    return make_lease(lekki_unit, caution_deposit=Decimal("500000"))


def entry(lease, kind, amount, **kwargs):
    return DepositEntry.objects.create(lease=lease, kind=kind, amount=Decimal(amount), **kwargs)


class TestCautionDeposit:
    def test_nothing_is_held_until_it_is_received(self, lease):
        assert lease.deposit_held == 0

    def test_held_is_received_minus_deductions_and_refunds(self, lease):
        entry(lease, DepositKind.RECEIVED, "500000")
        entry(lease, DepositKind.DEDUCTION, "120000.50", reason="Repainting")
        entry(lease, DepositKind.REFUND, "300000")
        totals = lease.deposit_totals()
        assert totals["held"] == Decimal("79999.50")
        assert totals[DepositKind.RECEIVED] == Decimal("500000.00")
        assert totals[DepositKind.DEDUCTION] == Decimal("120000.50")

    def test_cannot_deduct_more_than_is_held(self, lease):
        entry(lease, DepositKind.RECEIVED, "100000")
        with pytest.raises(ValidationError, match="Only ₦100,000.00 of the deposit"):
            DepositEntry(
                lease=lease,
                kind=DepositKind.DEDUCTION,
                amount=Decimal("100000.01"),
                date=date.today(),
            ).full_clean()

    def test_cannot_refund_what_was_never_received(self, lease):
        with pytest.raises(ValidationError):
            DepositEntry(
                lease=lease, kind=DepositKind.REFUND, amount=Decimal("1"), date=date.today()
            ).full_clean()

    def test_editing_an_entry_ignores_itself_in_the_check(self, lease):
        entry(lease, DepositKind.RECEIVED, "100000")
        refund = entry(lease, DepositKind.REFUND, "100000")
        refund.full_clean()  # exactly the held amount: fine

    def test_amount_must_be_positive(self, lease):
        with pytest.raises(ValidationError) as exc:
            DepositEntry(
                lease=lease, kind=DepositKind.RECEIVED, amount=Decimal("0"), date=date.today()
            ).full_clean()
        assert "amount" in exc.value.message_dict

    def test_ledger_is_kept_when_a_lease_ends(self, lease):
        from django.db.models import ProtectedError

        entry(lease, DepositKind.RECEIVED, "500000")
        with pytest.raises(ProtectedError):
            lease.delete()

    def test_accountant_records_an_entry_in_the_admin(self, login, accountant, lease):
        response = login(accountant).post(
            reverse("admin:tenants_depositentry_add"),
            {
                "lease": lease.pk,
                "kind": "received",
                "amount": "500000",
                "date": "2026-01-02",
                "reason": "Paid with first rent",
            },
        )
        assert response.status_code == 302
        saved = DepositEntry.objects.get()
        assert saved.recorded_by == accountant and lease.deposit_held == Decimal("500000.00")

    def test_accountant_cannot_edit_an_entry_afterwards(self, login, accountant, lease):
        saved = entry(lease, DepositKind.RECEIVED, "500000")
        response = login(accountant).post(
            reverse("admin:tenants_depositentry_change", args=[saved.pk]),
            {"lease": lease.pk, "kind": "received", "amount": "1", "date": "2026-01-02"},
        )
        assert response.status_code == 403

    def test_property_managers_can_see_but_not_add(self, login, manager, lease):
        client = login(manager)
        assert client.get(reverse("admin:tenants_depositentry_changelist")).status_code == 200
        assert client.get(reverse("admin:tenants_depositentry_add")).status_code == 403

    def test_lease_page_shows_the_deposit_position(self, login, admin_user, lease):
        entry(lease, DepositKind.RECEIVED, "200000")
        body = (
            login(admin_user)
            .get(reverse("admin:tenants_lease_change", args=[lease.pk]))
            .content.decode()
        )
        assert "₦200,000.00 held (expected ₦500,000.00)" in body


class TestMoveOutChecklist:
    def test_a_new_checklist_starts_with_the_standard_items(self, lease):
        move_out = MoveOut.objects.create(lease=lease, move_out_date=date(2026, 12, 1))
        labels = list(move_out.items.values_list("label", flat=True))
        assert labels == DEFAULT_MOVE_OUT_ITEMS
        assert move_out.progress == f"0 of {len(DEFAULT_MOVE_OUT_ITEMS)} done"

    def test_ticking_an_item_stamps_the_date_and_updates_progress(self, lease):
        move_out = MoveOut.objects.create(lease=lease, move_out_date=date(2026, 12, 1))
        item = move_out.items.first()
        item.done = True
        item.save()
        item.refresh_from_db()
        assert item.checked_on is not None
        assert MoveOut.objects.get(pk=move_out.pk).progress.startswith("1 of")

    def test_completing_stamps_the_date_and_reopening_clears_it(self, lease):
        move_out = MoveOut.objects.create(lease=lease, move_out_date=date(2026, 12, 1))
        move_out.status = MoveOutStatus.COMPLETED
        move_out.save()
        assert move_out.completed_on is not None
        move_out.status = MoveOutStatus.IN_PROGRESS
        move_out.save()
        assert move_out.completed_on is None

    def test_one_checklist_per_lease(self, lease):
        from django.db import IntegrityError, transaction

        MoveOut.objects.create(lease=lease, move_out_date=date(2026, 12, 1))
        with pytest.raises(IntegrityError), transaction.atomic():
            MoveOut.objects.create(lease=lease, move_out_date=date(2026, 12, 2))

    def test_the_checklist_does_not_end_the_lease(self, lease):
        move_out = MoveOut.objects.create(lease=lease, move_out_date=date(2026, 12, 1))
        move_out.status = MoveOutStatus.COMPLETED
        move_out.save()
        lease.refresh_from_db()
        assert lease.status == "active"

    def post_data(self, lease):
        return {
            "lease": lease.pk,
            "move_out_date": "2026-12-01",
            "status": "planned",
            "notes": "",
            "items-TOTAL_FORMS": "0",
            "items-INITIAL_FORMS": "0",
            "items-MIN_NUM_FORMS": "0",
            "items-MAX_NUM_FORMS": "1000",
        }

    def test_property_manager_starts_a_checklist_for_their_property(self, login, manager, lease):
        response = login(manager).post(reverse("admin:tenants_moveout_add"), self.post_data(lease))
        assert response.status_code == 302
        assert MoveOut.objects.get().items.count() == len(DEFAULT_MOVE_OUT_ITEMS)

    def test_property_manager_cannot_start_one_in_another_property(
        self, login, manager, ikoyi_unit, make_lease
    ):
        other = make_lease(ikoyi_unit)
        response = login(manager).post(reverse("admin:tenants_moveout_add"), self.post_data(other))
        assert response.status_code == 200 and not MoveOut.objects.exists()

    def test_property_manager_can_tick_items_in_the_admin(
        self, login, manager, lease, ikoyi_unit, make_lease
    ):
        # An earlier checklist elsewhere pushes this one's id and its items' ids apart. (They once
        # matched by luck, which hid a bug where an inline's permission was checked against the
        # parent's id.)
        MoveOut.objects.create(lease=make_lease(ikoyi_unit), move_out_date=date(2026, 11, 1))
        move_out = MoveOut.objects.create(lease=lease, move_out_date=date(2026, 12, 1))
        assert move_out.pk != move_out.items.first().pk
        url = reverse("admin:tenants_moveout_change", args=[move_out.pk])
        client = login(manager)
        data = management_fields(client.get(url).content.decode())
        data.update(
            {"lease": lease.pk, "move_out_date": "2026-12-01", "status": "in_progress", "notes": ""}
        )
        for index, item in enumerate(move_out.items.all()):  # a browser sends every row back
            data[f"items-{index}-id"] = item.pk
            data[f"items-{index}-move_out"] = move_out.pk
            data[f"items-{index}-label"] = item.label
            if index == 0:
                data[f"items-{index}-done"] = "on"
        response = client.post(url, data)
        assert response.status_code == 302
        # 302 is also what the admin sends when it cannot find the record, so check where to
        assert response["Location"] == reverse("admin:tenants_moveout_changelist"), response[
            "Location"
        ]
        first = move_out.items.first()
        assert first.done and first.checked_on
        assert MoveOut.objects.get(pk=move_out.pk).progress.startswith("1 of")

    def test_viewer_sees_checklists_but_cannot_start_one(self, login, viewer):
        client = login(viewer)
        assert client.get(reverse("admin:tenants_moveout_changelist")).status_code == 200
        assert client.get(reverse("admin:tenants_moveout_add")).status_code == 403

    def test_default_items_are_audited_in_bulk_only_via_the_checklist(self, lease):
        # bulk_create skips signals on purpose: the checklist's own "created" entry covers it
        from apps.audit.models import AuditLog

        move_out = MoveOut.objects.create(lease=lease, move_out_date=date(2026, 12, 1))
        assert (
            AuditLog.objects.filter(model="tenants.moveout", object_id=str(move_out.pk)).count()
            == 1
        )
        assert MoveOutItem.objects.filter(move_out=move_out).count() == len(DEFAULT_MOVE_OUT_ITEMS)
