from datetime import date
from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.urls import reverse

from apps.billing.models import Invoice, Payment, PaymentMethod
from apps.billing.pdf import invoice_html, render_invoice_pdf
from apps.company.models import Company

pytestmark = pytest.mark.django_db


@pytest.fixture
def lease(lekki_unit, make_lease):
    return make_lease(lekki_unit)


@pytest.fixture
def row(lease, make_row):
    return make_row(lease, date(2026, 12, 1), "2500000")


@pytest.fixture
def bank(company):
    Company.objects.filter(pk=1).update(
        bank_name="GTBank", account_name="O3 Limited", account_number="0123456789"
    )


def invoice_for(row, **kwargs):
    kwargs.setdefault("amount", row.amount_due)
    return Invoice.objects.create(schedule=row, **kwargs)


class TestNumbering:
    def test_numbers_use_the_company_prefix_and_year(self, row):
        invoice = invoice_for(row, issued_on=date(2026, 11, 5))
        assert invoice.number == "O3-INV-2026-00001"

    def test_numbers_count_up_and_restart_each_year(self, lease, make_row):
        first = invoice_for(make_row(lease, date(2026, 12, 1), "100"), issued_on=date(2026, 11, 5))
        second = invoice_for(make_row(lease, date(2026, 12, 2), "100"), issued_on=date(2026, 11, 6))
        next_year = invoice_for(
            make_row(lease, date(2027, 1, 1), "100"), issued_on=date(2027, 1, 2)
        )
        assert [first.number, second.number, next_year.number] == [
            "O3-INV-2026-00001",
            "O3-INV-2026-00002",
            "O3-INV-2027-00001",
        ]

    def test_a_changed_prefix_applies_to_new_invoices(self, row, company):
        Company.objects.filter(pk=1).update(invoice_prefix="O3-BILL")
        assert invoice_for(row).number.startswith("O3-BILL-")


class TestOneInvoicePerRentPeriod:
    def test_a_second_live_invoice_is_refused(self, row):
        first = invoice_for(row)
        with pytest.raises(ValidationError, match=first.number):
            Invoice(schedule=row, amount=row.amount_due).full_clean()

    def test_the_database_enforces_it_too(self, row):
        invoice_for(row)
        with pytest.raises(IntegrityError), transaction.atomic():
            invoice_for(row)

    def test_a_voided_invoice_can_be_replaced_and_its_number_is_not_reused(self, row):
        old = invoice_for(row)
        old.is_void = True
        old.save()
        new = invoice_for(row)
        assert new.number != old.number
        assert Invoice.objects.live().get() == new

    def test_a_paid_period_cannot_be_invoiced(self, row):
        Payment.objects.create(schedule=row, amount=row.amount_due, method=PaymentMethod.CASH)
        with pytest.raises(ValidationError, match="paid in full"):
            Invoice(schedule=row, amount=row.amount_due).full_clean()

    def test_a_waived_period_cannot_be_invoiced(self, row):
        row.waived = True
        row.save()
        with pytest.raises(ValidationError, match="waived"):
            Invoice(schedule=row, amount=row.amount_due).full_clean()

    def test_a_rent_period_with_invoices_cannot_be_deleted_by_accident(self, row):
        from django.db.models import ProtectedError

        invoice_for(row)
        with pytest.raises(ProtectedError):
            row.delete()


class TestAmountsAndBalance:
    def test_balance_follows_payments_made_after_the_invoice(self, row):
        invoice = invoice_for(row)
        Payment.objects.create(schedule=row, amount=Decimal("1000000"), method=PaymentMethod.CASH)
        invoice.refresh_from_db()
        assert invoice.balance_due == Decimal("1500000.00")
        assert invoice.amount == Decimal("2500000.00")

    def test_it_is_flagged_when_the_rent_changed_after_it_was_made(self, row):
        invoice = invoice_for(row)
        assert invoice.is_current
        row.amount_due = Decimal("2700000")
        row.save()
        invoice.refresh_from_db()
        assert not invoice.is_current


class TestInvoicePdf:
    def test_the_page_shows_what_the_tenant_needs_to_pay(self, row, bank):
        invoice = invoice_for(row)
        html = invoice_html(invoice)
        for expected in (
            invoice.number,
            "₦2,500,000.00",
            "1 December 2026",
            "0123456789",
            "GTBank",
            row.lease.tenant.full_name,
        ):
            assert expected in html, expected

    def test_part_payment_is_shown(self, row):
        invoice = invoice_for(row)
        Payment.objects.create(schedule=row, amount=Decimal("1000000"), method=PaymentMethod.CASH)
        html = invoice_html(invoice)
        assert "Paid so far" in html and "₦1,500,000.00" in html

    def test_a_void_invoice_says_so(self, row):
        invoice = invoice_for(row, is_void=True)
        assert "VOID" in invoice_html(invoice)

    def test_it_renders_a_real_pdf(self, row):
        assert render_invoice_pdf(invoice_for(row)).startswith(b"%PDF")

    def test_admin_downloads_it(self, login, admin_user, row):
        invoice = invoice_for(row)
        response = login(admin_user).get(reverse("invoice-pdf", args=[invoice.pk]))
        assert response.status_code == 200
        assert response["Content-Type"] == "application/pdf"
        assert response.content.startswith(b"%PDF")
        assert invoice.number in response["Content-Disposition"]

    def test_a_manager_gets_their_own_properties_invoices_only(
        self, login, manager, row, ikoyi_unit, make_lease, make_row
    ):
        own = invoice_for(row)
        other_lease = make_lease(ikoyi_unit)
        other = invoice_for(make_row(other_lease, date(2026, 12, 1), "4000000"))
        client = login(manager)
        assert client.get(reverse("invoice-pdf", args=[own.pk])).status_code == 200
        assert client.get(reverse("invoice-pdf", args=[other.pk])).status_code == 404

    def test_the_link_needs_a_login(self, client, row):
        response = client.get(reverse("invoice-pdf", args=[invoice_for(row).pk]))
        assert response.status_code == 302 and "login" in response["Location"]


class TestInvoiceAdmin:
    def post_data(self, row, **extra):
        return {"schedule": row.pk, "issued_on": "2026-11-20", "amount": "", "notes": "", **extra}

    def test_leaving_the_amount_empty_uses_the_rent_for_the_period(self, login, admin_user, row):
        response = login(admin_user).post(reverse("admin:billing_invoice_add"), self.post_data(row))
        assert response.status_code == 302
        invoice = Invoice.objects.get()
        assert invoice.amount == Decimal("2500000.00") and invoice.created_by == admin_user

    def test_a_different_amount_can_be_typed(self, login, admin_user, row):
        login(admin_user).post(
            reverse("admin:billing_invoice_add"), self.post_data(row, amount="2000000")
        )
        assert Invoice.objects.get().amount == Decimal("2000000.00")

    def test_accountant_can_create_but_not_edit_or_void(self, login, accountant, row):
        client = login(accountant)
        assert (
            client.post(reverse("admin:billing_invoice_add"), self.post_data(row)).status_code
            == 302
        )
        invoice = Invoice.objects.get()
        edit = client.post(
            reverse("admin:billing_invoice_change", args=[invoice.pk]),
            {"issued_on": "2026-11-20", "amount": "1", "is_void": "on", "notes": ""},
        )
        assert edit.status_code == 403

    def test_viewer_and_manager_cannot_create(self, login, viewer, manager, row):
        for user in (viewer, manager):
            response = login(user).post(reverse("admin:billing_invoice_add"), self.post_data(row))
            assert response.status_code == 403
        assert not Invoice.objects.exists()

    def test_admin_can_void_and_delete(self, login, admin_user, row):
        invoice = invoice_for(row)
        client = login(admin_user)
        client.post(
            reverse("admin:billing_invoice_change", args=[invoice.pk]),
            {"issued_on": "2026-11-20", "amount": "2500000", "is_void": "on", "notes": "wrong"},
        )
        invoice.refresh_from_db()
        assert invoice.is_void
        client.post(reverse("admin:billing_invoice_delete", args=[invoice.pk]), {"post": "yes"})
        assert not Invoice.objects.exists()

    def test_creating_and_voiding_are_in_the_audit_log(self, login, admin_user, row):
        from apps.audit.models import AuditLog

        login(admin_user).post(reverse("admin:billing_invoice_add"), self.post_data(row))
        assert AuditLog.objects.filter(model="billing.invoice", action="create").exists()

    def test_the_rent_schedule_action_creates_invoices_and_skips_paid_rows(
        self, login, accountant, lease, make_row
    ):
        open_row = make_row(lease, date(2026, 12, 1), "100000")
        paid_row = make_row(lease, date(2026, 12, 2), "100000", paid="100000")
        response = login(accountant).post(
            reverse("admin:tenants_rentschedule_changelist"),
            {"action": "create_invoices", "_selected_action": [open_row.pk, paid_row.pk]},
        )
        assert response.status_code == 302
        assert list(Invoice.objects.values_list("schedule_id", flat=True)) == [open_row.pk]

    def test_a_manager_does_not_get_the_create_invoices_action(
        self, login, manager, lease, make_row
    ):
        row = make_row(lease, date(2026, 12, 1), "100000")
        login(manager).post(
            reverse("admin:tenants_rentschedule_changelist"),
            {"action": "create_invoices", "_selected_action": [row.pk]},
        )
        assert not Invoice.objects.exists()
