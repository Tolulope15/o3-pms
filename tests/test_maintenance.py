from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone

from apps.expenses.models import Expense, ExpenseCategory
from apps.maintenance.models import (
    MaintenancePhoto,
    MaintenanceRequest,
    Priority,
    RequestStatus,
)
from apps.maintenance.service import CannotRecord, record_expense

pytestmark = pytest.mark.django_db

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 20


def job(prop, **kwargs):
    kwargs.setdefault("title", "Leaking pipe")
    request = MaintenanceRequest(property=prop, **kwargs)
    request.full_clean()
    request.save()
    return request


class TestRules:
    def test_a_new_request_starts_open_and_normal(self, lekki):
        request = job(lekki)
        assert request.status == RequestStatus.OPEN and request.priority == Priority.NORMAL
        assert request.reference == f"MR-{request.pk:05d}" and request.is_active

    def test_the_unit_must_belong_to_the_property(self, lekki, ikoyi_unit):
        with pytest.raises(ValidationError, match="does not belong"):
            job(lekki, unit=ikoyi_unit)

    def test_the_fix_by_date_cannot_be_before_it_was_reported(self, lekki):
        with pytest.raises(ValidationError, match="before the day"):
            job(lekki, reported_on=date(2026, 5, 10), due_by=date(2026, 5, 1))

    def test_marking_it_fixed_sets_the_date_and_reopening_clears_it(self, lekki):
        request = job(lekki)
        request.status = RequestStatus.DONE
        request.save()
        assert request.completed_on == timezone.localdate() and not request.is_active
        request.status = RequestStatus.IN_PROGRESS
        request.save()
        assert request.completed_on is None

    def test_a_chosen_completion_date_is_kept(self, lekki):
        request = job(lekki, status=RequestStatus.DONE, completed_on=date(2026, 3, 3))
        assert request.completed_on == date(2026, 3, 3)

    def test_overdue_only_counts_jobs_still_being_worked_on(self, lekki):
        late = timezone.localdate() - timedelta(days=3)
        overdue = job(lekki, reported_on=late - timedelta(days=5), due_by=late)
        job(lekki, reported_on=late - timedelta(days=5), due_by=late, status=RequestStatus.DONE)
        job(lekki, due_by=timezone.localdate() + timedelta(days=3))
        assert overdue.is_overdue
        assert list(MaintenanceRequest.objects.overdue()) == [overdue]

    def test_a_manager_sees_only_their_properties(self, manager, lekki, ikoyi):
        own = job(lekki)
        job(ikoyi)
        assert list(MaintenanceRequest.objects.for_user(manager)) == [own]


class TestRecordingTheCost:
    def fixed(self, prop, **kwargs):
        kwargs.setdefault("cost", Decimal("45000"))
        return job(prop, status=RequestStatus.DONE, assigned_to="Ade Plumbing", **kwargs)

    def test_the_cost_becomes_an_expense_in_repairs(self, admin_user, lekki, lekki_unit):
        request = self.fixed(lekki, unit=lekki_unit)
        expense = record_expense(request, admin_user)
        request.refresh_from_db()
        assert request.expense == expense
        assert expense.amount == Decimal("45000.00") and expense.property == lekki
        assert expense.unit == lekki_unit and expense.vendor == "Ade Plumbing"
        assert expense.category.name == "Repairs and maintenance"
        assert expense.spent_on == request.completed_on
        assert request.reference in expense.description and expense.created_by == admin_user

    def test_a_chosen_budget_category_is_used(self, admin_user, lekki):
        security = ExpenseCategory.objects.get(name="Security")
        expense = record_expense(self.fixed(lekki, budget_category=security), admin_user)
        assert expense.category == security

    @pytest.mark.parametrize(
        "kwargs, why",
        [
            ({"status": RequestStatus.OPEN}, "not marked as fixed"),
            ({"cost": None}, "no cost"),
            ({"cost": Decimal("0")}, "no cost"),
        ],
    )
    def test_it_says_why_it_cannot(self, admin_user, lekki, kwargs, why):
        base = {"status": RequestStatus.DONE, "cost": Decimal("100"), **kwargs}
        with pytest.raises(CannotRecord, match=why):
            record_expense(job(lekki, **base), admin_user)
        assert not Expense.objects.exists()

    def test_it_is_not_recorded_twice(self, admin_user, lekki):
        request = self.fixed(lekki)
        record_expense(request, admin_user)
        with pytest.raises(CannotRecord, match="already"):
            record_expense(request, admin_user)
        assert Expense.objects.count() == 1


class TestPhotos:
    def photo(self, request, name="leak.png", data=PNG):
        item = MaintenancePhoto(request=request, image=SimpleUploadedFile(name, data))
        item.full_clean()
        item.save()
        return item

    def test_only_real_pictures_are_accepted(self, lekki):
        request = job(lekki)
        with pytest.raises(ValidationError):
            self.photo(request, "x.pdf", b"%PDF")
        with pytest.raises(ValidationError, match="not a real PNG"):
            self.photo(request, "x.png", b"nope")

    def test_stored_under_a_random_name(self, lekki):
        item = self.photo(job(lekki), "kitchen leak.png")
        assert item.image.name.startswith("maintenance_photos/")
        assert "kitchen" not in item.image.name

    def test_a_manager_opens_their_own_photos_only(self, login, manager, lekki, ikoyi):
        own, other = self.photo(job(lekki)), self.photo(job(ikoyi))
        client = login(manager)
        response = client.get(reverse("maintenance-photo", args=[own.pk]))
        assert response.status_code == 200 and response["Cache-Control"] == "private, no-store"
        assert client.get(reverse("maintenance-photo", args=[other.pk])).status_code == 404

    def test_the_link_needs_a_login(self, client, lekki):
        item = self.photo(job(lekki))
        response = client.get(reverse("maintenance-photo", args=[item.pk]))
        assert response.status_code == 302 and "login" in response["Location"]


class TestAdmin:
    def post(self, prop, **extra):
        return {
            "property": prop.pk,
            "unit": "",
            "title": "Gate motor broken",
            "description": "",
            "kind": "security",
            "priority": "high",
            "status": "open",
            "reported_on": "2026-12-01",
            "reported_by": "Security man",
            "assigned_to": "",
            "due_by": "",
            "cost": "",
            "budget_category": "",
            "notes": "",
            "photos-TOTAL_FORMS": "0",
            "photos-INITIAL_FORMS": "0",
            "photos-MIN_NUM_FORMS": "0",
            "photos-MAX_NUM_FORMS": "1000",
            **extra,
        }

    def test_a_manager_logs_a_fault_for_their_property_only(self, login, manager, lekki, ikoyi):
        client = login(manager)
        add = reverse("admin:maintenance_maintenancerequest_add")
        assert client.post(add, self.post(lekki)).status_code == 302
        assert MaintenanceRequest.objects.get().created_by == manager
        assert client.post(add, self.post(ikoyi)).status_code == 200  # not their property
        assert MaintenanceRequest.objects.count() == 1

    def test_the_viewer_can_look_but_not_add(self, login, viewer, lekki):
        job(lekki)
        client = login(viewer)
        assert (
            client.get(reverse("admin:maintenance_maintenancerequest_changelist")).status_code
            == 200
        )
        add = reverse("admin:maintenance_maintenancerequest_add")
        assert client.post(add, self.post(lekki)).status_code == 403

    def test_the_most_urgent_active_jobs_come_first(self, login, admin_user, lekki):
        job(lekki, title="LOW-JOB", priority=Priority.LOW)
        job(lekki, title="DONE-JOB", priority=Priority.URGENT, status=RequestStatus.DONE)
        job(lekki, title="URGENT-JOB", priority=Priority.URGENT)
        job(lekki, title="NORMAL-JOB")
        page = (
            login(admin_user)
            .get(reverse("admin:maintenance_maintenancerequest_changelist"))
            .content.decode()
        )
        order = [page.index(name) for name in ("URGENT-JOB", "NORMAL-JOB", "LOW-JOB", "DONE-JOB")]
        assert order == sorted(order)

    def test_the_bulk_actions_work(self, login, admin_user, lekki):
        first, second = job(lekki), job(lekki)
        client = login(admin_user)
        url = reverse("admin:maintenance_maintenancerequest_changelist")
        client.post(url, {"action": "mark_in_progress", "_selected_action": [first.pk, second.pk]})
        assert set(MaintenanceRequest.objects.values_list("status", flat=True)) == {"in_progress"}
        client.post(url, {"action": "mark_fixed", "_selected_action": [first.pk]})
        first.refresh_from_db()
        assert first.status == "done" and first.completed_on

    def test_the_record_as_expense_action(self, login, accountant, lekki):
        request = job(lekki, status=RequestStatus.DONE, cost=Decimal("9000"))
        not_ready = job(lekki)
        response = login(accountant).post(
            reverse("admin:maintenance_maintenancerequest_changelist"),
            {"action": "record_as_expense", "_selected_action": [request.pk, not_ready.pk]},
            follow=True,
        )
        assert response.status_code == 200 and Expense.objects.count() == 1
        assert b"not marked as fixed" in response.content

    def test_the_viewer_cannot_use_the_actions(self, login, viewer, lekki):
        request = job(lekki)
        login(viewer).post(
            reverse("admin:maintenance_maintenancerequest_changelist"),
            {"action": "mark_fixed", "_selected_action": [request.pk]},
        )
        request.refresh_from_db()
        assert request.status == "open"

    def test_a_manager_without_expense_rights_cannot_record_costs_for_others(
        self, login, manager, ikoyi
    ):
        other = job(ikoyi, status=RequestStatus.DONE, cost=Decimal("100"))
        login(manager).post(
            reverse("admin:maintenance_maintenancerequest_changelist"),
            {"action": "record_as_expense", "_selected_action": [other.pk]},
        )
        assert not Expense.objects.exists()

    def test_changes_are_in_the_audit_log(self, login, admin_user, lekki):
        from apps.audit.models import AuditLog

        login(admin_user).post(
            reverse("admin:maintenance_maintenancerequest_add"), self.post(lekki)
        )
        assert AuditLog.objects.filter(
            model="maintenance.maintenancerequest", action="create"
        ).exists()

    def test_the_edit_page_opens_with_the_link_to_the_expense(self, login, admin_user, lekki):
        request = job(lekki, status=RequestStatus.DONE, cost=Decimal("500"))
        record_expense(request, admin_user)
        page = login(admin_user).get(
            reverse("admin:maintenance_maintenancerequest_change", args=[request.pk])
        )
        assert page.status_code == 200 and b"Expense of" in page.content
