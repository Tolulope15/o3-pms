from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse

from apps.accounts.models import Role
from apps.billing.models import Payment, PaymentMethod
from apps.billing.pdf import ensure_receipt_pdf, logo_uri, receipt_html
from apps.company.models import Company

pytestmark = pytest.mark.django_db


@pytest.fixture
def row(lekki_unit, make_lease):
    """A single ₦2,500,000 annual rent period."""
    return make_lease(lekki_unit).schedule.get()


def pay(row, amount, paid_on=date(2026, 2, 1), **kwargs):
    return Payment.objects.create(schedule=row, amount=Decimal(amount), paid_on=paid_on, **kwargs)


class TestPartPayments:
    def test_part_then_full_payment(self, row):
        pay(row, "1000000")
        row.refresh_from_db()
        assert (row.status, row.amount_paid, row.balance) == (
            "part_paid",
            Decimal("1000000.00"),
            Decimal("1500000.00"),
        )
        pay(row, "1500000")
        row.refresh_from_db()
        assert row.status == "paid" and row.balance == 0

    def test_overpaying_is_rejected_by_validation(self, row):
        pay(row, "2000000")
        with pytest.raises(ValidationError, match="more than the ₦500,000.00 still owing"):
            Payment(schedule=row, amount=Decimal("600000"), paid_on=date(2026, 2, 2)).full_clean()

    def test_overpaying_is_rejected_even_without_validation(self, row):
        with pytest.raises(ValidationError, match="more than"):
            pay(row, "2500000.01")
        assert not Payment.objects.exists()

    def test_exact_balance_is_accepted(self, row):
        pay(row, "2500000")
        row.refresh_from_db()
        assert row.status == "paid"

    def test_editing_a_payment_upwards_cannot_overpay(self, row):
        first = pay(row, "2000000")
        pay(row, "400000")
        first.amount = Decimal("2200000")
        with pytest.raises(ValidationError):
            first.save()

    def test_editing_a_payment_recalculates(self, row):
        payment = pay(row, "1000000")
        payment.amount = Decimal("1200000")
        payment.save()
        row.refresh_from_db()
        assert row.amount_paid == Decimal("1200000.00")

    def test_deleting_a_payment_reopens_the_rent(self, row):
        payment = pay(row, "2500000")
        payment.delete()
        row.refresh_from_db()
        assert row.status == "unpaid" and row.amount_paid == 0

    def test_moving_a_payment_updates_both_rent_periods(self, lekki_unit, make_lease):
        lease = make_lease(lekki_unit, frequency="monthly", rent_amount=Decimal("100000"))
        january, february = list(lease.schedule.order_by("period_start"))[:2]
        payment = pay(january, "100000")
        payment.schedule = february
        payment.save()
        january.refresh_from_db()
        february.refresh_from_db()
        assert (january.status, february.status) == ("unpaid", "paid")

    def test_payments_cannot_be_recorded_on_a_waived_period(self, row):
        row.waived = True
        row.save()
        with pytest.raises(ValidationError, match="waived"):
            pay(row, "1000")

    def test_amounts_are_exact(self, row):
        payment = pay(row, "1234567.89")
        payment.refresh_from_db()
        assert payment.amount == Decimal("1234567.89")

    @pytest.mark.parametrize("amount", ["0", "-5"])
    def test_zero_and_negative_amounts_are_rejected(self, row, amount):
        with pytest.raises(ValidationError) as exc:
            Payment(schedule=row, amount=Decimal(amount), paid_on=date(2026, 2, 1)).full_clean()
        assert "amount" in exc.value.message_dict

    def test_a_paid_in_full_lease_with_payments_cannot_lose_its_history(self, row):
        from django.db.models import ProtectedError

        pay(row, "1000")
        with pytest.raises(ProtectedError):
            row.delete()


class TestReceiptNumbers:
    def test_numbers_are_sequential_within_a_year(self, row, lekki_unit, make_lease):
        first = pay(row, "100000")
        second = pay(row, "100000")
        third = pay(row, "100000")
        assert [p.receipt_number for p in (first, second, third)] == [
            "O3-RCT-2026-00001",
            "O3-RCT-2026-00002",
            "O3-RCT-2026-00003",
        ]

    def test_each_year_starts_again_at_one(self, row):
        pay(row, "100000", paid_on=date(2026, 12, 30))
        later = pay(row, "100000", paid_on=date(2027, 1, 2))
        assert later.receipt_number == "O3-RCT-2027-00001"

    def test_numbers_are_unique(self, row):
        numbers = [pay(row, "1000").receipt_number for _ in range(5)]
        assert len(set(numbers)) == 5

    def test_deleting_a_payment_never_hands_its_number_out_again(self, row):
        first = pay(row, "1000")
        first.delete()
        assert pay(row, "1000").receipt_number == "O3-RCT-2026-00002"

    def test_editing_keeps_the_receipt_number(self, row):
        payment = pay(row, "1000")
        number = payment.receipt_number
        payment.reference = "TRF-123"
        payment.save()
        payment.refresh_from_db()
        assert payment.receipt_number == number

    def test_prefix_comes_from_company_settings(self, row, company):
        company.receipt_prefix = "O3-REC"
        company.save()
        assert pay(row, "1000").receipt_number == "O3-REC-2026-00001"

    def test_opening_balances_have_no_receipt(self, row):
        payment = pay(row, "2500000", method=PaymentMethod.OPENING)
        row.refresh_from_db()
        assert payment.receipt_number is None and row.status == "paid"

    def test_opening_balances_do_not_use_up_receipt_numbers(self, row):
        pay(row, "1000", method=PaymentMethod.OPENING)
        assert pay(row, "1000").receipt_number == "O3-RCT-2026-00001"


class TestReceiptPdf:
    def test_receipt_shows_the_details_a_tenant_needs(self, row, company, admin_user):
        company.address = "12 Admiralty Way, Lekki"
        company.rc_number = "RC 1234567"
        company.save()
        payment = pay(row, "1000000", method=PaymentMethod.TRANSFER, reference="TRF-9981")
        html = receipt_html(payment)
        for expected in (
            "O3 Limited",
            "12 Admiralty Way, Lekki",
            "RC 1234567",
            payment.receipt_number,
            "Ada Obi",
            "Lekki Gardens",
            "₦1,000,000.00",
            "TRF-9981",
            "Balance outstanding: ₦1,500,000.00",
        ):
            assert expected in html

    def test_receipt_says_paid_in_full_when_cleared(self, row):
        assert "Paid in full" in receipt_html(pay(row, "2500000"))

    def test_user_supplied_text_is_escaped(self, row):
        html = receipt_html(pay(row, "1000", reference="<script>alert(1)</script>"))
        assert "<script>alert(1)</script>" not in html
        assert "&lt;script&gt;" in html

    def test_the_logo_file_is_used_as_supplied(self):
        path = Path(logo_uri().removeprefix("file://"))
        assert path.exists() and path.name == "o3-logo.png"
        assert path.stat().st_size > 10_000

    def test_a_real_pdf_is_produced_and_stored_privately(self, row):
        payment = pay(row, "1000000")
        stored = ensure_receipt_pdf(payment)
        payment.refresh_from_db()
        data = payment.receipt_file.open("rb").read()
        assert data.startswith(b"%PDF") and len(data) > 5_000
        assert stored.name.startswith("receipts/") and payment.receipt_number not in stored.name

    def test_an_existing_pdf_is_reused(self, row):
        payment = pay(row, "1000")
        first = ensure_receipt_pdf(payment).name
        payment.refresh_from_db()
        assert ensure_receipt_pdf(payment).name == first

    def test_editing_a_payment_discards_the_stale_pdf(self, row):
        payment = pay(row, "1000")
        ensure_receipt_pdf(payment)
        payment.refresh_from_db()
        old_name = payment.receipt_file.name
        payment.amount = Decimal("2000")
        payment.save()
        payment.refresh_from_db()
        assert not payment.receipt_file
        assert not payment.receipt_file.storage.exists(old_name)


class TestReceiptDownload:
    @pytest.fixture
    def payment(self, row):
        return pay(row, "1000000")

    def test_permitted_roles_get_the_pdf(self, login, make_user, payment):
        for role in (Role.ADMIN, Role.ACCOUNTANT, Role.VIEWER):
            response = login(make_user(role)).get(reverse("payment-receipt", args=[payment.pk]))
            assert response.status_code == 200, role
            assert response["Content-Type"] == "application/pdf"
            assert b"".join(response.streaming_content).startswith(b"%PDF")

    def test_property_managers_have_no_access_to_payments(self, login, manager, payment):
        assert login(manager).get(reverse("payment-receipt", args=[payment.pk])).status_code == 403

    def test_anonymous_users_are_sent_to_login(self, client, payment):
        response = client.get(reverse("payment-receipt", args=[payment.pk]))
        assert response.status_code == 302 and "/admin/login/" in response["Location"]

    def test_opening_balances_have_no_receipt_to_download(self, login, admin_user, row):
        opening = pay(row, "1000", method=PaymentMethod.OPENING)
        assert (
            login(admin_user).get(reverse("payment-receipt", args=[opening.pk])).status_code == 404
        )

    def test_a_missing_file_is_regenerated(self, login, admin_user, payment):
        ensure_receipt_pdf(payment)
        payment.refresh_from_db()
        payment.receipt_file.storage.delete(payment.receipt_file.name)
        response = login(admin_user).get(reverse("payment-receipt", args=[payment.pk]))
        assert response.status_code == 200


class TestPaymentsInTheAdmin:
    def form(self, row, **overrides):
        data = {
            "schedule": row.pk,
            "amount": "500000",
            "paid_on": "2026-02-03",
            "method": "transfer",
            "reference": "TRF-1",
            "notes": "",
        }
        return {**data, **overrides}

    def test_accountant_records_a_payment(self, login, accountant, row):
        response = login(accountant).post(reverse("admin:billing_payment_add"), self.form(row))
        assert response.status_code == 302
        payment = Payment.objects.get()
        assert payment.recorded_by == accountant
        assert payment.receipt_number == "O3-RCT-2026-00001"

    def test_accountant_cannot_edit_or_delete_a_payment(self, login, accountant, row):
        payment = pay(row, "1000")
        client = login(accountant)
        change = reverse("admin:billing_payment_change", args=[payment.pk])
        assert client.get(change).status_code == 200  # can look
        assert client.post(change, self.form(row, amount="9")).status_code == 403
        assert (
            client.post(
                reverse("admin:billing_payment_delete", args=[payment.pk]), {"post": "yes"}
            ).status_code
            == 403
        )
        payment.refresh_from_db()
        assert payment.amount == Decimal("1000.00")

    def test_the_form_refuses_an_overpayment(self, login, accountant, row):
        response = login(accountant).post(
            reverse("admin:billing_payment_add"), self.form(row, amount="2500001")
        )
        assert response.status_code == 200
        assert b"still owing" in response.content
        assert not Payment.objects.exists()

    def test_property_managers_cannot_see_payments(self, login, manager):
        assert login(manager).get(reverse("admin:billing_payment_changelist")).status_code == 403

    def test_viewer_can_look_but_not_add(self, login, viewer, row):
        client = login(viewer)
        assert client.get(reverse("admin:billing_payment_changelist")).status_code == 200
        assert client.get(reverse("admin:billing_payment_add")).status_code == 403

    def test_accountant_can_mark_rent_as_already_paid_before_go_live(self, login, accountant, row):
        response = login(accountant).post(
            reverse("admin:tenants_rentschedule_changelist"),
            {"action": "record_as_opening_balance", "_selected_action": [row.pk]},
        )
        assert response.status_code == 302
        row.refresh_from_db()
        payment = Payment.objects.get()
        assert row.status == "paid"
        assert payment.method == PaymentMethod.OPENING and payment.receipt_number is None
        assert payment.paid_on == row.due_date

    def test_property_managers_cannot_use_the_opening_balance_action(self, login, manager, row):
        login(manager).post(
            reverse("admin:tenants_rentschedule_changelist"),
            {"action": "record_as_opening_balance", "_selected_action": [row.pk]},
        )
        assert not Payment.objects.exists()


def test_company_defaults(db):
    company = Company.get()
    assert company.name == "O3 Limited" and company.receipt_prefix == "O3-RCT"
    assert Company.get().pk == Company.get().pk == 1
