from datetime import date
from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, transaction
from django.urls import reverse

from apps.expenses.budget import budget_summary, percent_used, state_for
from apps.expenses.models import Budget, Expense, ExpenseCategory

pytestmark = pytest.mark.django_db


@pytest.fixture
def repairs(db):
    return ExpenseCategory.objects.get(name="Repairs and maintenance")


@pytest.fixture
def security(db):
    return ExpenseCategory.objects.get(name="Security")


@pytest.fixture
def spend(db):
    def _spend(prop, category, amount, on=date(2027, 3, 5), **kwargs):
        expense = Expense(property=prop, category=category, spent_on=on, amount=amount, **kwargs)
        expense.full_clean()
        expense.save()
        return expense

    return _spend


def budget(prop, category, amount, year=2027):
    return Budget.objects.create(property=prop, category=category, year=year, amount=amount)


class TestExpense:
    def test_a_unit_must_belong_to_the_property(self, lekki, ikoyi_unit, repairs):
        expense = Expense(property=lekki, unit=ikoyi_unit, category=repairs, amount=Decimal("5000"))
        with pytest.raises(ValidationError, match="does not belong"):
            expense.full_clean()

    def test_the_amount_must_be_more_than_nothing(self, lekki, repairs):
        with pytest.raises(ValidationError):
            Expense(property=lekki, category=repairs, amount=Decimal("0")).full_clean()

    def test_only_pdf_and_images_are_accepted_as_receipts(self, lekki, repairs):
        expense = Expense(
            property=lekki,
            category=repairs,
            amount=Decimal("100"),
            receipt=SimpleUploadedFile("run.exe", b"MZ"),
        )
        with pytest.raises(ValidationError):
            expense.full_clean()

    def test_receipts_are_stored_under_a_random_name(self, lekki, repairs, spend):
        expense = spend(
            lekki, repairs, "100", receipt=SimpleUploadedFile("my receipt.pdf", b"%PDF-1")
        )
        assert expense.receipt.name.startswith("expense_receipts/")
        assert "my receipt" not in expense.receipt.name and expense.receipt.name.endswith(".pdf")


class TestBudgetRules:
    def test_one_budget_per_property_category_and_year(self, lekki, repairs):
        budget(lekki, repairs, "1000")
        with pytest.raises(IntegrityError), transaction.atomic():
            budget(lekki, repairs, "2000")
        budget(lekki, repairs, "2000", year=2028)  # another year is fine

    def test_a_silly_year_is_refused(self, lekki, repairs):
        with pytest.raises(ValidationError):
            Budget(property=lekki, category=repairs, year=27, amount=Decimal("1")).full_clean()


class TestBudgetSummary:
    @pytest.mark.parametrize(
        "budget_amount, spent, expected",
        [
            (None, "10", "unbudgeted"),
            ("1000", "0", "ok"),
            ("1000", "799.99", "ok"),
            ("1000", "800", "near"),
            ("1000", "1000", "near"),
            ("1000", "1000.01", "over"),
            ("0", "0", "ok"),
            ("0", "1", "over"),
        ],
    )
    def test_states(self, budget_amount, spent, expected):
        amount = None if budget_amount is None else Decimal(budget_amount)
        assert state_for(amount, Decimal(spent)) == expected

    def test_percent(self):
        assert percent_used(Decimal("3000000"), Decimal("1000000")) == Decimal("33.3")
        assert percent_used(None, Decimal("5")) is None and percent_used(Decimal("0"), 1) is None

    def test_spent_is_added_up_per_property_category_and_year(
        self, admin_user, lekki, ikoyi, repairs, security, spend
    ):
        budget(lekki, repairs, "3000000")
        budget(lekki, security, "1000000")
        spend(lekki, repairs, "1000000", on=date(2027, 1, 10))
        spend(lekki, repairs, "500000", on=date(2027, 12, 31))
        spend(lekki, repairs, "999999", on=date(2026, 12, 31))  # last year: not counted
        spend(lekki, repairs, "999999", on=date(2028, 1, 1))  # next year: not counted
        spend(ikoyi, repairs, "250000")  # no budget for Ikoyi
        report = budget_summary(admin_user, 2027)
        by_key = {(r["property"].name, r["category"].name): r for r in report["rows"]}
        row = by_key[(lekki.name, "Repairs and maintenance")]
        assert row["spent"] == Decimal("1500000") and row["remaining"] == Decimal("1500000")
        assert row["percent"] == Decimal("50.0") and row["state"] == "ok"
        assert by_key[(lekki.name, "Security")]["spent"] == 0
        unbudgeted = by_key[(ikoyi.name, "Repairs and maintenance")]
        assert unbudgeted["state"] == "unbudgeted" and unbudgeted["budget"] is None
        assert report["budget_total"] == Decimal("4000000")
        assert report["spent_total"] == Decimal("1750000")
        # Only spending that has a budget is measured against the budget total.
        assert report["remaining"] == Decimal("2500000")
        assert [r["property"] for r in report["unbudgeted"]] == [ikoyi]

    def test_over_and_near_are_listed(self, admin_user, lekki, repairs, security, spend):
        budget(lekki, repairs, "1000")
        budget(lekki, security, "1000")
        spend(lekki, repairs, "1500")
        spend(lekki, security, "900")
        report = budget_summary(admin_user, 2027)
        assert [r["category"] for r in report["over"]] == [repairs]
        assert [r["category"] for r in report["near"]] == [security]

    def test_a_manager_sees_only_their_properties(self, manager, lekki, ikoyi, repairs, spend):
        budget(lekki, repairs, "1000")
        budget(ikoyi, repairs, "9000")
        spend(ikoyi, repairs, "5000")
        report = budget_summary(manager, 2027)
        assert [r["property"] for r in report["rows"]] == [lekki]
        assert report["budget_total"] == Decimal("1000") and report["spent_total"] == 0

    def test_it_can_be_limited_to_one_property(self, admin_user, lekki, ikoyi, repairs, spend):
        budget(lekki, repairs, "1000")
        budget(ikoyi, repairs, "1000")
        report = budget_summary(admin_user, 2027, property_id=ikoyi.pk)
        assert [r["property"] for r in report["rows"]] == [ikoyi]

    def test_an_empty_year_is_fine(self, admin_user):
        report = budget_summary(admin_user, 2031)
        assert report["rows"] == [] and report["percent"] is None


class TestAdmin:
    def post_data(self, prop, category, **extra):
        return {
            "property": prop.pk,
            "unit": "",
            "category": category.pk,
            "spent_on": "2027-03-05",
            "amount": "75000",
            "vendor": "Ade Plumbing",
            "description": "Burst pipe",
            **extra,
        }

    def test_admin_adds_an_expense_with_a_receipt(self, login, admin_user, lekki, repairs):
        receipt = SimpleUploadedFile("r.pdf", b"%PDF-1.4 test")
        response = login(admin_user).post(
            reverse("admin:expenses_expense_add"),
            self.post_data(lekki, repairs, receipt=receipt),
        )
        assert response.status_code == 302
        expense = Expense.objects.get()
        assert expense.created_by == admin_user and expense.receipt

    def test_the_receipt_is_downloaded_through_a_checked_view(
        self, login, admin_user, manager, viewer, lekki, ikoyi, repairs, spend
    ):
        own = spend(lekki, repairs, "100", receipt=SimpleUploadedFile("a.pdf", b"%PDF-own"))
        other = spend(ikoyi, repairs, "100", receipt=SimpleUploadedFile("b.pdf", b"%PDF-oth"))
        no_receipt = spend(lekki, repairs, "100")
        client = login(manager)
        response = client.get(reverse("expense-receipt", args=[own.pk]))
        assert response.status_code == 200 and b"".join(response.streaming_content) == b"%PDF-own"
        assert client.get(reverse("expense-receipt", args=[other.pk])).status_code == 404
        assert client.get(reverse("expense-receipt", args=[no_receipt.pk])).status_code == 404
        assert login(viewer).get(reverse("expense-receipt", args=[own.pk])).status_code == 200

    def test_the_receipt_link_needs_a_login(self, client, lekki, repairs, spend):
        expense = spend(lekki, repairs, "100", receipt=SimpleUploadedFile("a.pdf", b"%PDF"))
        response = client.get(reverse("expense-receipt", args=[expense.pk]))
        assert response.status_code == 302 and "login" in response["Location"]

    def test_a_manager_can_add_for_their_property_but_not_another(
        self, login, manager, lekki, ikoyi, repairs
    ):
        client = login(manager)
        ok = client.post(reverse("admin:expenses_expense_add"), self.post_data(lekki, repairs))
        assert ok.status_code == 302 and Expense.objects.count() == 1
        bad = client.post(reverse("admin:expenses_expense_add"), self.post_data(ikoyi, repairs))
        assert bad.status_code == 200 and Expense.objects.count() == 1  # form error

    def test_a_manager_cannot_edit_or_delete(self, login, manager, lekki, repairs, spend):
        expense = spend(lekki, repairs, "100")
        client = login(manager)
        url = reverse("admin:expenses_expense_change", args=[expense.pk])
        assert client.post(url, self.post_data(lekki, repairs, amount="1")).status_code == 403
        delete = reverse("admin:expenses_expense_delete", args=[expense.pk])
        assert client.post(delete, {"post": "yes"}).status_code == 403
        assert Expense.objects.filter(pk=expense.pk, amount=Decimal("100")).exists()

    def test_the_accountant_edits_but_cannot_delete(self, login, accountant, lekki, repairs, spend):
        expense = spend(lekki, repairs, "100")
        client = login(accountant)
        url = reverse("admin:expenses_expense_change", args=[expense.pk])
        assert client.post(url, self.post_data(lekki, repairs, amount="250")).status_code == 302
        assert Expense.objects.get().amount == Decimal("250.00")
        delete = reverse("admin:expenses_expense_delete", args=[expense.pk])
        assert client.post(delete, {"post": "yes"}).status_code == 403

    def test_a_viewer_can_look_but_not_add(self, login, viewer, lekki, repairs):
        client = login(viewer)
        assert client.get(reverse("admin:expenses_expense_changelist")).status_code == 200
        response = client.post(
            reverse("admin:expenses_expense_add"), self.post_data(lekki, repairs)
        )
        assert response.status_code == 403

    def test_switched_off_categories_are_not_offered(self, login, admin_user, security):
        security.is_active = False
        security.save()
        page = login(admin_user).get(reverse("admin:expenses_expense_add"))
        assert b"Repairs and maintenance" in page.content
        assert b">Security<" not in page.content

    def test_missing_receipts_can_be_filtered(self, login, admin_user, lekki, repairs, spend):
        spend(lekki, repairs, "111", receipt=SimpleUploadedFile("a.pdf", b"%PDF"))
        spend(lekki, repairs, "222")
        page = login(admin_user).get(
            reverse("admin:expenses_expense_changelist") + "?receipt=missing"
        )
        assert b"222.00" in page.content and b"111.00" not in page.content

    def test_expenses_are_in_the_audit_log(self, login, admin_user, lekki, repairs):
        from apps.audit.models import AuditLog

        login(admin_user).post(
            reverse("admin:expenses_expense_add"), self.post_data(lekki, repairs)
        )
        assert AuditLog.objects.filter(model="expenses.expense", action="create").exists()

    def test_the_budget_list_shows_spent_left_and_warnings(
        self, login, admin_user, lekki, repairs, spend
    ):
        budget(lekki, repairs, "100000")
        spend(lekki, repairs, "150000")
        page = login(admin_user).get(reverse("admin:expenses_budget_changelist"))
        assert page.status_code == 200
        assert b"150,000.00" in page.content and b"over budget" in page.content

    def test_admin_sets_a_budget_and_a_duplicate_is_refused(
        self, login, admin_user, lekki, repairs
    ):
        client = login(admin_user)
        data = {"property": lekki.pk, "category": repairs.pk, "year": "2027", "amount": "3000000"}
        add = reverse("admin:expenses_budget_add")
        assert client.post(add, data).status_code == 302
        assert client.post(add, data).status_code == 200  # form error, not a crash
        assert Budget.objects.count() == 1

    def test_only_admin_sets_budgets(self, login, accountant, manager, lekki, repairs):
        data = {"property": lekki.pk, "category": repairs.pk, "year": "2027", "amount": "1"}
        for user in (accountant, manager):
            response = login(user).post(reverse("admin:expenses_budget_add"), data)
            assert response.status_code == 403
        assert not Budget.objects.exists()
