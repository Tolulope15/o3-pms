"""The Director (Admin role) must be able to add, edit and delete everything in the backend.

The first group of tests is deliberately generic: it walks every model registered in the admin, so
anything added in a later phase (expenses, budgets, invoices...) is held to the same promise
automatically.
"""

from datetime import date
from decimal import Decimal

import pytest
from django.apps import apps
from django.contrib import admin
from django.contrib.staticfiles import finders
from django.test import RequestFactory
from django.urls import reverse

from apps.accounts.models import Role
from apps.audit.models import AuditLog
from apps.billing.models import Payment
from apps.company.models import Company
from apps.expenses.models import ExpenseCategory
from apps.properties.models import Property, Unit
from apps.tenants.models import Lease, RentSchedule, Tenant
from tests.helpers import management_fields

pytestmark = pytest.mark.django_db

# Immutable by design, or protected because other records depend on them.
APPEND_ONLY = {"audit.auditlog"}
NOT_DELETABLE = {"company.company"}
# Not shown in the admin on purpose: the sequence counters, and the two-factor secrets (people
# manage those through the sign-in pages, and an Admin can only reset them from the user list).
INTERNAL_COUNTERS = {"billing.numbersequence", "accounts.twofactor"}
# Written by the system: nobody adds or edits entries, but an Admin can clear old ones out.
SYSTEM_LOG = {"notifications.notification", "notifications.leasealert"}
OUR_APPS = {
    "accounts",
    "properties",
    "tenants",
    "billing",
    "expenses",
    "company",
    "audit",
    "notifications",
    "letters",
}


def admin_request(user):
    request = RequestFactory().get("/")
    request.user = user
    return request


class TestEverythingIsControllableByAdmin:
    def test_every_business_model_is_reachable_in_the_admin(self):
        """If a model had no screen, nobody could manage it from the backend. A model counts as
        reachable if it has its own menu entry or is edited inline on its parent's page."""
        reachable = set(admin.site._registry)
        for model_admin in admin.site._registry.values():
            reachable |= {inline.model for inline in model_admin.inlines}
        ours = [m for m in apps.get_models() if m._meta.app_label in OUR_APPS]
        missing = {m._meta.label_lower for m in ours if m not in reachable}
        assert missing == INTERNAL_COUNTERS

    def test_admin_may_view_add_change_and_delete_every_registered_model(self, admin_user, company):
        request = admin_request(admin_user)
        failures = []
        for model, model_admin in admin.site._registry.items():
            label = model._meta.label_lower
            if model._meta.app_label not in OUR_APPS:
                continue  # Django's own (sessions, log entries...)
            expected = {
                "view": True,
                "add": label not in APPEND_ONLY | SYSTEM_LOG and label != "company.company",
                "change": label not in APPEND_ONLY | SYSTEM_LOG,
                "delete": label not in APPEND_ONLY | NOT_DELETABLE,
            }
            actual = {
                "view": model_admin.has_view_permission(request),
                "add": model_admin.has_add_permission(request),
                "change": model_admin.has_change_permission(request),
                "delete": model_admin.has_delete_permission(request),
            }
            if actual != expected:
                failures.append((label, actual))
        assert not failures

    def test_the_audit_log_is_the_only_thing_even_an_admin_cannot_alter(self, admin_user):
        request = admin_request(admin_user)
        model_admin = admin.site._registry[AuditLog]
        assert model_admin.has_view_permission(request)
        assert not any(
            f(request)
            for f in (
                model_admin.has_add_permission,
                model_admin.has_change_permission,
                model_admin.has_delete_permission,
            )
        )

    def test_the_admin_menu_lists_every_section(self, login, admin_user):
        body = login(admin_user).get(reverse("admin:index")).content.decode()
        for section in (
            "Properties",
            "Tenants",
            "Leases",
            "Rent schedule",
            "Payments",
            "Invoices",
            "Message log",
            "Rent-increase letters",
            "Expense categories",
            "Caution deposit ledger",
            "Move-out checklists",
            "Company details",
            "Users",
            "Audit logs",
        ):
            assert section.lower() in body.lower(), section


class TestExpenseCategoriesAreEditable:
    def test_the_starting_list_includes_the_requested_categories(self):
        names = set(ExpenseCategory.objects.values_list("name", flat=True))
        assert {"LAWMA", "Diesel", "Generator servicing", "Security", "Water", "Insurance"} <= names

    def test_diesel_and_generator_are_separate_categories(self):
        assert (
            ExpenseCategory.objects.filter(name__in=["Diesel", "Generator servicing"]).count() == 2
        )

    def test_admin_adds_a_category(self, login, admin_user):
        response = login(admin_user).post(
            reverse("admin:expenses_expensecategory_add"),
            {"name": "Lift maintenance", "description": "", "is_active": "on", "sort_order": "50"},
        )
        assert response.status_code == 302
        assert ExpenseCategory.objects.filter(name="Lift maintenance").exists()

    def test_admin_renames_a_category(self, login, admin_user):
        lawma = ExpenseCategory.objects.get(name="LAWMA")
        response = login(admin_user).post(
            reverse("admin:expenses_expensecategory_change", args=[lawma.pk]),
            {"name": "LAWMA and waste", "description": "x", "is_active": "on", "sort_order": "70"},
        )
        assert response.status_code == 302
        lawma.refresh_from_db()
        assert lawma.name == "LAWMA and waste"

    def test_admin_hides_and_reorders_from_the_list_page(self, login, admin_user):
        categories = list(ExpenseCategory.objects.all())
        data = {
            "form-TOTAL_FORMS": str(len(categories)),
            "form-INITIAL_FORMS": str(len(categories)),
            "form-MIN_NUM_FORMS": "0",
            "form-MAX_NUM_FORMS": "1000",
            "_save": "Save",
        }
        for i, category in enumerate(categories):
            data[f"form-{i}-id"] = category.pk
            data[f"form-{i}-sort_order"] = "1" if category.name == "Other" else category.sort_order
            if category.name != "Insurance":  # leave Insurance unticked = hidden
                data[f"form-{i}-is_active"] = "on"
        response = login(admin_user).post(
            reverse("admin:expenses_expensecategory_changelist"), data
        )
        assert response.status_code == 302
        assert not ExpenseCategory.objects.get(name="Insurance").is_active
        assert ExpenseCategory.objects.first().name == "Other"

    def test_admin_deletes_a_category(self, login, admin_user):
        category = ExpenseCategory.objects.get(name="Other")
        login(admin_user).post(
            reverse("admin:expenses_expensecategory_delete", args=[category.pk]), {"post": "yes"}
        )
        assert not ExpenseCategory.objects.filter(pk=category.pk).exists()

    def test_names_must_be_unique(self, login, admin_user):
        response = login(admin_user).post(
            reverse("admin:expenses_expensecategory_add"),
            {"name": "LAWMA", "description": "", "is_active": "on", "sort_order": "1"},
        )
        assert (
            response.status_code == 200
            and ExpenseCategory.objects.filter(name="LAWMA").count() == 1
        )

    @pytest.mark.parametrize("role", [Role.ACCOUNTANT, Role.VIEWER])
    def test_other_roles_can_look_but_not_change(self, login, make_user, role):
        user = make_user(role)
        lawma = ExpenseCategory.objects.get(name="LAWMA")
        client = login(user)
        assert client.get(reverse("admin:expenses_expensecategory_changelist")).status_code == 200
        url = reverse("admin:expenses_expensecategory_change", args=[lawma.pk])
        assert client.post(url, {"name": "Hacked", "sort_order": "1"}).status_code == 403
        assert client.get(reverse("admin:expenses_expensecategory_add")).status_code == 403
        lawma.refresh_from_db()
        assert lawma.name == "LAWMA"

    def test_property_managers_have_no_access(self, login, manager):
        url = reverse("admin:expenses_expensecategory_changelist")
        assert login(manager).get(url).status_code == 403

    def test_category_changes_are_audited(self, login, admin_user):
        lawma = ExpenseCategory.objects.get(name="LAWMA")
        login(admin_user).post(
            reverse("admin:expenses_expensecategory_change", args=[lawma.pk]),
            {"name": "LAWMA fees", "description": "", "is_active": "on", "sort_order": "70"},
        )
        entry = AuditLog.objects.filter(model="expenses.expensecategory", action="update").latest(
            "id"
        )
        assert entry.changes["name"] == {"old": "LAWMA", "new": "LAWMA fees"}
        assert entry.user == admin_user


class TestAdminEditsRentAndRecords:
    """Properties, tenants, rent fees: all editable by the Admin through the real forms."""

    def lease_form(self, client, lease, **overrides):
        url = reverse("admin:tenants_lease_change", args=[lease.pk])
        data = management_fields(client.get(url).content.decode())
        data.update(
            {
                "tenant": lease.tenant_id,
                "unit": lease.unit_id,
                "start_date": "2026-01-01",
                "end_date": "2027-01-01",
                "rent_amount": str(lease.rent_amount),
                "frequency": lease.frequency,
                "service_charge": "0",
                "caution_deposit": "0",
                "status": lease.status,
                **overrides,
            }
        )
        return client.post(url, data)

    def test_admin_changes_the_rent_fee_and_future_dues_follow(
        self, login, admin_user, lekki_unit, make_lease
    ):
        lease = make_lease(lekki_unit, frequency="quarterly")
        response = self.lease_form(login(admin_user), lease, rent_amount="3000000")
        assert response.status_code == 302
        assert {r.amount_due for r in lease.schedule.all()} == {Decimal("3000000.00")}

    def test_admin_edits_one_rent_entry_and_it_sticks(
        self, login, admin_user, lekki_unit, make_lease
    ):
        lease = make_lease(lekki_unit, frequency="quarterly")
        target = lease.schedule.order_by("period_start")[1]
        client = login(admin_user)
        response = client.post(
            reverse("admin:tenants_rentschedule_change", args=[target.pk]),
            {
                "period_start": target.period_start.isoformat(),
                "period_end": target.period_end.isoformat(),
                "due_date": "2026-04-20",
                "amount_due": "1111111",
                "notes": "Agreed discount",
            },
        )
        assert response.status_code == 302
        target.refresh_from_db()
        assert (target.amount_due, target.due_date, target.is_manual) == (
            Decimal("1111111.00"),
            date(2026, 4, 20),
            True,
        )
        # a later change to the lease rent must not overwrite the hand-made entry
        self.lease_form(client, lease, rent_amount="5000000")
        target.refresh_from_db()
        assert target.amount_due == Decimal("1111111.00")

    def test_admin_waives_a_rent_entry(self, login, admin_user, lekki_unit, make_lease):
        lease = make_lease(lekki_unit)
        row = lease.schedule.get()
        response = login(admin_user).post(
            reverse("admin:tenants_rentschedule_change", args=[row.pk]),
            {
                "period_start": row.period_start.isoformat(),
                "period_end": row.period_end.isoformat(),
                "due_date": row.due_date.isoformat(),
                "amount_due": str(row.amount_due),
                "waived": "on",
                "notes": "Goodwill",
            },
        )
        assert response.status_code == 302
        row.refresh_from_db()
        assert row.status == "waived"

    def test_admin_adds_a_one_off_charge_to_a_lease(
        self, login, admin_user, lekki_unit, make_lease
    ):
        lease = make_lease(lekki_unit)
        response = login(admin_user).post(
            reverse("admin:tenants_rentschedule_add"),
            {
                "lease": lease.pk,
                "period_start": "2026-03-01",
                "period_end": "2026-03-31",
                "due_date": "2026-03-01",
                "amount_due": "75000",
                "notes": "Re-painting charge",
            },
        )
        assert response.status_code == 302
        extra = RentSchedule.objects.get(notes="Re-painting charge")
        assert extra.is_manual and lease.schedule.count() == 2

    def test_admin_corrects_and_deletes_a_payment(self, login, admin_user, lekki_unit, make_lease):
        row = make_lease(lekki_unit).schedule.get()
        payment = Payment.objects.create(
            schedule=row, amount=Decimal("100000"), paid_on=date(2026, 2, 1)
        )
        client = login(admin_user)
        change = reverse("admin:billing_payment_change", args=[payment.pk])
        response = client.post(
            change,
            {
                "schedule": row.pk,
                "amount": "150000",
                "paid_on": "2026-02-01",
                "method": "cash",
                "reference": "",
                "notes": "typo fixed",
            },
        )
        assert response.status_code == 302
        row.refresh_from_db()
        assert row.amount_paid == Decimal("150000.00")
        client.post(reverse("admin:billing_payment_delete", args=[payment.pk]), {"post": "yes"})
        row.refresh_from_db()
        assert row.amount_paid == 0 and row.status == "unpaid"

    def test_admin_edits_a_property_unit_and_tenant(
        self, login, admin_user, ikoyi, lekki, lekki_unit, make_tenant
    ):
        client = login(admin_user)
        tenant = make_tenant()
        assert (
            client.post(
                reverse("admin:properties_property_change", args=[ikoyi.pk]),
                {
                    "name": "Ikoyi Court II",
                    "address": "New address",
                    "area": "Ikoyi",
                    "type": "residential",
                    "status": "active",
                    "owner_notes": "",
                    **management_fields(
                        client.get(
                            reverse("admin:properties_property_change", args=[ikoyi.pk])
                        ).content.decode()
                    ),
                },
            ).status_code
            == 302
        )
        assert Property.objects.get(pk=ikoyi.pk).name == "Ikoyi Court II"
        assert (
            client.post(
                reverse("admin:properties_unit_change", args=[lekki_unit.pk]),
                {
                    "property": lekki.pk,
                    "unit_label": "A1",
                    "type": "flat",
                    "bedrooms": "3",
                    "status": "vacant",
                    "current_rent": "3200000",
                },
            ).status_code
            == 302
        )
        assert Unit.objects.get(pk=lekki_unit.pk).current_rent == Decimal("3200000.00")
        url = reverse("admin:tenants_tenant_change", args=[tenant.pk])
        data = management_fields(client.get(url).content.decode())
        data.update({"full_name": "Ada Obi-Nwosu", "phone": "08031234567"})
        assert client.post(url, data).status_code == 302
        assert Tenant.objects.get(pk=tenant.pk).full_name == "Ada Obi-Nwosu"

    def test_admin_still_cannot_break_the_integrity_rules(
        self, login, admin_user, lekki_unit, make_lease, make_tenant
    ):
        """Total control, but the books must stay consistent: no double lease, no overpayment."""
        make_lease(lekki_unit)
        client = login(admin_user)
        second = client.post(
            reverse("admin:tenants_lease_add"),
            {
                "tenant": make_tenant("Other").pk,
                "unit": lekki_unit.pk,
                "start_date": "2026-01-01",
                "end_date": "2027-01-01",
                "rent_amount": "1",
                "frequency": "annual",
                "service_charge": "0",
                "caution_deposit": "0",
                "status": "active",
            },
        )
        assert second.status_code == 200 and b"already has an active lease" in second.content
        row = Lease.objects.get().schedule.get()
        over = client.post(
            reverse("admin:billing_payment_add"),
            {"schedule": row.pk, "amount": "99999999", "paid_on": "2026-02-01", "method": "cash"},
        )
        assert over.status_code == 200 and b"still owing" in over.content


LETTER_SETTINGS = {
    "expiry_alert_first_days": "180",
    "expiry_alert_second_days": "120",
    "signatory_name": "Prince Omotoro",
    "increase_notice_months_recommended": "6",
    "increase_notice_months_minimum": "3",
    "increase_pay_before_days": "3",
    "increase_letter_title": "LETTER OF NOTICE OF INCREASE IN LEASE SUM",
    "increase_letter_body": "Dear {tenant_name}, your rent is going up.",
}


class TestCompanyDetailsAndLogo:
    def test_admin_edits_company_details_and_they_reach_receipts(self, login, admin_user, company):
        client = login(admin_user)
        response = client.post(
            reverse("admin:company_company_change", args=[company.pk]),
            {
                "name": "O3 Limited",
                "rc_number": "1234567",
                "address": "5 Bourdillon Rd, Ikoyi",
                "phone": "+234 803 111 2222",
                "email": "accounts@o3.example",
                "bank_name": "GTBank",
                "account_name": "O3 Limited",
                "account_number": "0123456789",
                "invoice_prefix": "O3-INV",
                "receipt_prefix": "O3-RCT",
                **LETTER_SETTINGS,
            },
        )
        assert response.status_code == 302
        assert Company.get().address == "5 Bourdillon Rd, Ikoyi"

    def test_account_number_must_be_ten_digits(self, login, admin_user, company):
        response = login(admin_user).post(
            reverse("admin:company_company_change", args=[company.pk]),
            {
                "name": "O3 Limited",
                "account_number": "123",
                "invoice_prefix": "A",
                "receipt_prefix": "B",
                **LETTER_SETTINGS,
            },
        )
        assert response.status_code == 200 and b"10 digits" in response.content

    def test_there_is_only_ever_one_company_record(self, login, admin_user, company):
        client = login(admin_user)
        assert client.get(reverse("admin:company_company_add")).status_code == 403
        assert (
            client.post(
                reverse("admin:company_company_delete", args=[company.pk]), {"post": "yes"}
            ).status_code
            == 403
        )
        Company(name="Imposter").save()
        assert Company.objects.count() == 1

    def test_changelist_goes_straight_to_the_form(self, login, admin_user):
        response = login(admin_user).get(reverse("admin:company_company_changelist"))
        assert response.status_code == 302 and "/company/company/1/change/" in response["Location"]

    def test_only_admins_edit_company_details(self, login, accountant, company):
        client = login(accountant)
        url = reverse("admin:company_company_change", args=[company.pk])
        assert client.get(url).status_code == 200
        assert client.post(url, {"name": "Hacked"}).status_code == 403

    def test_logo_is_shipped_as_supplied(self):
        assert finders.find("img/o3-logo.png")
        assert finders.find("img/o3-logo-header.png")
        assert finders.find("img/favicon.png")

    def test_login_page_shows_the_logo(self, client):
        body = client.get(reverse("admin:login")).content.decode()
        assert "img/o3-logo.png" in body and "O3 Limited" in body

    def test_every_admin_page_header_carries_the_logo(self, login, admin_user):
        body = login(admin_user).get(reverse("admin:index")).content.decode()
        assert "img/o3-logo-header.png" in body and "img/favicon.png" in body
