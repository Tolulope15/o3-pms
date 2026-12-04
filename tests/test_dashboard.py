from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.urls import reverse

from apps.accounts.models import Role
from apps.billing.dashboard import build_dashboard
from apps.billing.models import Payment, PaymentMethod

pytestmark = pytest.mark.django_db

TODAY = date(2026, 6, 15)


@pytest.fixture
def lease(lekki_unit, make_lease):
    lease = make_lease(lekki_unit)
    lease.schedule.all().delete()  # tests below create exactly the entries they need
    return lease


@pytest.fixture
def rows(lease, make_row):
    """One entry on each side of every boundary, with a distinct amount so a mistake shows up."""
    spec = {
        "overdue_10": (date(2026, 6, 5), "100"),
        "overdue_30": (date(2026, 5, 16), "200"),  # exactly 30 days late
        "overdue_31": (date(2026, 5, 15), "300"),
        "overdue_61": (date(2026, 4, 15), "400"),
        "overdue_91": (date(2026, 3, 16), "500"),
        "due_today": (date(2026, 6, 15), "10"),
        "due_in_7": (date(2026, 6, 22), "20"),
        "due_in_8": (date(2026, 6, 23), "30"),
        "due_in_30": (date(2026, 7, 15), "40"),
        "due_in_31": (date(2026, 7, 16), "50"),  # outside every bucket
    }
    return {name: make_row(lease, due, amount) for name, (due, amount) in spec.items()}


def bucket(data, key):
    return data["buckets"][key]["total"], data["buckets"][key]["count"]


class TestBuckets:
    def test_overdue_total_and_ageing(self, admin_user, rows):
        data = build_dashboard(admin_user, today=TODAY)
        assert bucket(data, "overdue") == (Decimal("1500"), 5)
        assert [(a["label"], a["total"], a["count"]) for a in data["ageing"]] == [
            ("1–30 days", Decimal("300"), 2),
            ("31–60 days", Decimal("300"), 1),
            ("61–90 days", Decimal("400"), 1),
            ("Over 90 days", Decimal("500"), 1),
        ]

    def test_ageing_buckets_add_up_to_the_overdue_total(self, admin_user, rows):
        data = build_dashboard(admin_user, today=TODAY)
        assert sum(a["total"] for a in data["ageing"]) == data["buckets"]["overdue"]["total"]

    def test_due_soon_buckets_do_not_overlap(self, admin_user, rows):
        data = build_dashboard(admin_user, today=TODAY)
        assert bucket(data, "due_7") == (Decimal("30"), 2)  # today and day 7
        assert bucket(data, "due_30") == (Decimal("70"), 2)  # day 8 and day 30

    def test_part_paid_rent_counts_only_what_is_still_owing(self, admin_user, lease, make_row):
        make_row(lease, date(2026, 6, 1), "1000", paid="400")
        assert bucket(build_dashboard(admin_user, today=TODAY), "overdue") == (Decimal("600"), 1)

    def test_paid_and_waived_rent_is_not_owing(self, admin_user, lease, make_row):
        make_row(lease, date(2026, 6, 1), "1000", paid="1000")
        waived = make_row(lease, date(2026, 6, 2), "1000")
        waived.waived = True
        waived.save()
        assert bucket(build_dashboard(admin_user, today=TODAY), "overdue") == (Decimal("0"), 0)

    def test_arrears_of_an_ended_lease_still_show(self, admin_user, lease, make_row):
        make_row(lease, date(2026, 3, 1), "700")
        type(lease).objects.filter(pk=lease.pk).update(status="terminated")
        assert bucket(build_dashboard(admin_user, today=TODAY), "overdue") == (Decimal("700"), 1)

    def test_empty_dashboard_has_zero_totals(self, admin_user):
        data = build_dashboard(admin_user, today=TODAY)
        assert bucket(data, "overdue") == (Decimal("0"), 0)
        assert data["collected_month"] == data["collected_year"] == Decimal("0")

    def test_rows_listed_are_overdue_or_due_within_30_days_in_date_order(self, admin_user, rows):
        data = build_dashboard(admin_user, today=TODAY)
        due_dates = [r.due_date for r in data["rows"]]
        assert due_dates == sorted(due_dates)
        assert date(2026, 7, 16) not in due_dates and len(due_dates) == 9
        by_date = {r.due_date: r for r in data["rows"]}
        assert by_date[date(2026, 5, 16)].days_overdue == 30
        assert by_date[date(2026, 6, 22)].days_until_due == 7


class TestCollected:
    def test_month_and_year_totals_exclude_opening_balances(self, admin_user, lease, make_row):
        row = make_row(lease, date(2026, 6, 1), "10000")
        Payment.objects.create(schedule=row, amount=Decimal("3000"), paid_on=date(2026, 6, 3))
        Payment.objects.create(schedule=row, amount=Decimal("2000"), paid_on=date(2026, 5, 30))
        Payment.objects.create(
            schedule=row,
            amount=Decimal("4000"),
            paid_on=date(2026, 6, 1),
            method=PaymentMethod.OPENING,
        )
        data = build_dashboard(admin_user, today=TODAY)
        assert data["collected_month"] == Decimal("3000.00")
        assert data["collected_year"] == Decimal("5000.00")


class TestScoping:
    @pytest.fixture
    def both(self, lease, ikoyi_unit, make_lease, make_row):
        ikoyi_lease = make_lease(ikoyi_unit)
        ikoyi_lease.schedule.all().delete()
        make_row(lease, date(2026, 6, 1), "100")
        make_row(ikoyi_lease, date(2026, 6, 1), "9000")

    def test_property_managers_only_see_their_own_property(self, manager, both):
        data = build_dashboard(manager, today=TODAY)
        assert bucket(data, "overdue") == (Decimal("100"), 1)
        assert [p.name for p in data["properties"]] == ["Lekki Gardens"]

    def test_other_roles_see_everything(self, accountant, viewer, admin_user, both):
        for user in (accountant, viewer, admin_user):
            assert bucket(build_dashboard(user, today=TODAY), "overdue") == (Decimal("9100"), 2)

    def test_filtering_by_property(self, admin_user, ikoyi, both):
        data = build_dashboard(admin_user, today=TODAY, property_id=ikoyi.pk)
        assert bucket(data, "overdue") == (Decimal("9000"), 1)

    def test_a_manager_cannot_peek_at_another_property_with_the_filter(self, manager, ikoyi, both):
        data = build_dashboard(manager, today=TODAY, property_id=ikoyi.pk)
        assert bucket(data, "overdue") == (Decimal("0"), 0)

    def test_manager_without_assignments_sees_nothing(self, make_user, both):
        nobody = make_user(Role.PROPERTY_MANAGER)
        assert bucket(build_dashboard(nobody, today=TODAY), "overdue") == (Decimal("0"), 0)


class TestDashboardPage:
    @pytest.mark.parametrize("role", list(Role))
    def test_every_role_can_open_it(self, login, make_user, manager, role):
        user = manager if role == Role.PROPERTY_MANAGER else make_user(role)
        response = login(user).get(reverse("rent-dashboard"))
        assert response.status_code == 200
        assert b"Collected this month" in response.content

    def test_anonymous_users_are_sent_to_login(self, client):
        response = client.get(reverse("rent-dashboard"))
        assert response.status_code == 302 and "/admin/login/" in response["Location"]

    def test_page_shows_naira_totals_and_tenant_names(self, login, admin_user, lease, make_row):
        make_row(lease, date(2020, 1, 1), "2500000")
        body = login(admin_user).get(reverse("rent-dashboard")).content.decode()
        assert "₦2,500,000.00" in body and "Ada Obi" in body and "overdue" in body

    def test_bad_property_filter_is_ignored(self, login, admin_user):
        assert login(admin_user).get(reverse("rent-dashboard") + "?property=abc").status_code == 200

    def test_admin_home_links_to_the_dashboard(self, login, admin_user):
        body = login(admin_user).get(reverse("admin:index")).content.decode()
        assert reverse("rent-dashboard") in body


class TestOverview:
    """Spending, budgets, the monthly chart and leases that are about to end."""

    @pytest.fixture
    def repairs(self):
        from apps.expenses.models import ExpenseCategory

        return ExpenseCategory.objects.get(name="Repairs and maintenance")

    def spend(self, prop, category, amount, on):
        from apps.expenses.models import Expense

        return Expense.objects.create(property=prop, category=category, amount=amount, spent_on=on)

    def pay(self, lease, make_row, amount, on):
        row = make_row(lease, on, amount)
        Payment.objects.create(
            schedule=row, amount=Decimal(amount), method=PaymentMethod.CASH, paid_on=on
        )

    def test_spending_cards_and_net(self, admin_user, lease, make_row, lekki, repairs):
        self.pay(lease, make_row, "1000", date(2026, 6, 1))
        self.spend(lekki, repairs, "300", date(2026, 6, 3))
        self.spend(lekki, repairs, "200", date(2026, 2, 3))
        self.spend(lekki, repairs, "999", date(2025, 12, 31))  # last year
        data = build_dashboard(admin_user, today=TODAY)
        assert data["spent_month"] == Decimal("300") and data["spent_year"] == Decimal("500")
        assert data["net_year"] == Decimal("500")

    def test_the_monthly_series_covers_the_whole_year(
        self, admin_user, lease, make_row, lekki, repairs
    ):
        self.pay(lease, make_row, "1000", date(2026, 6, 1))
        self.spend(lekki, repairs, "250", date(2026, 6, 3))
        self.spend(lekki, repairs, "100", date(2026, 1, 9))
        months = build_dashboard(admin_user, today=TODAY)["monthly"]
        assert len(months) == 12 and months[0]["label"] == "Jan"
        june = months[5]
        assert june["collected"] == Decimal("1000") and june["spent"] == Decimal("250")
        assert june["collected_width"] == 100 and june["spent_width"] == 25
        assert months[0]["spent_width"] == 10 and months[1]["collected"] == 0

    def test_nothing_recorded_still_works(self, admin_user):
        data = build_dashboard(admin_user, today=TODAY)
        assert all(m["collected_width"] == 0 for m in data["monthly"])
        assert data["spent_year"] == 0 and data["budgets"]["rows"] == []

    def test_a_manager_sees_only_their_own_spending(self, manager, lekki, ikoyi, repairs):
        self.spend(lekki, repairs, "100", date(2026, 6, 3))
        self.spend(ikoyi, repairs, "5000", date(2026, 6, 3))
        assert build_dashboard(manager, today=TODAY)["spent_year"] == Decimal("100")

    def test_the_property_filter_applies_to_spending(self, admin_user, lekki, ikoyi, repairs):
        self.spend(lekki, repairs, "100", date(2026, 6, 3))
        self.spend(ikoyi, repairs, "5000", date(2026, 6, 3))
        data = build_dashboard(admin_user, today=TODAY, property_id=ikoyi.pk)
        assert data["spent_year"] == Decimal("5000")

    def test_the_parts_can_be_left_out(self, admin_user):
        data = build_dashboard(
            admin_user, today=TODAY, include_expenses=False, include_leases=False
        )
        assert data["spent_year"] is None and data["budgets"] is None
        assert data["net_year"] is None and data["ending_leases"] == []

    def test_leases_ending_soon_come_with_their_letter_state(
        self, admin_user, lekki_unit, ikoyi_unit, make_lease
    ):
        from datetime import timedelta

        soon = make_lease(
            lekki_unit,
            start_date=TODAY - timedelta(days=300),
            end_date=TODAY + timedelta(days=45),
        )
        make_lease(
            ikoyi_unit,
            start_date=TODAY - timedelta(days=100),
            end_date=TODAY + timedelta(days=265),
        )
        (item,) = build_dashboard(admin_user, today=TODAY)["ending_leases"]
        assert item == soon and item.days_left == 45
        assert item.letter_state == "no increase letter yet" and not item.has_letter

    def test_the_page_shows_everything_to_an_admin(
        self, login, admin_user, lekki, repairs, lekki_unit, make_lease
    ):
        from datetime import timedelta

        from django.utils import timezone

        from apps.expenses.models import Budget

        today = timezone.localdate()
        make_lease(
            lekki_unit,
            start_date=today - timedelta(days=300),
            end_date=today + timedelta(days=45),
        )
        Budget.objects.create(
            property=lekki, category=repairs, year=today.year, amount=Decimal("1000")
        )
        self.spend(lekki, repairs, "1500", today)
        page = login(admin_user).get(reverse("rent-dashboard"))
        assert page.status_code == 200
        for expected in (
            b"Leases ending soon",
            b"Draft one",
            b"Spent this month",
            b"Over budget",
            b"by month",
        ):
            assert expected in page.content, expected

    def test_a_year_can_be_chosen_and_nonsense_is_ignored(self, login, admin_user):
        client = login(admin_user)
        assert client.get(reverse("rent-dashboard") + "?year=2025").status_code == 200
        assert client.get(reverse("rent-dashboard") + "?year=abc").status_code == 200
        assert client.get(reverse("rent-dashboard") + "?year=99999999").status_code == 200

    def test_a_manager_does_not_see_other_properties(self, login, manager, ikoyi, repairs):
        self.spend(ikoyi, repairs, "7654321", date.today())
        page = login(manager).get(reverse("rent-dashboard"))
        assert page.status_code == 200 and b"7,654,321" not in page.content


class TestMaintenanceOnTheDashboard:
    def test_counts_and_order(self, admin_user, lekki, ikoyi):
        from apps.maintenance.models import MaintenanceRequest, Priority, RequestStatus

        late = TODAY - timedelta(days=2)
        MaintenanceRequest.objects.create(
            property=lekki, title="Normal", priority=Priority.NORMAL, reported_on=TODAY
        )
        MaintenanceRequest.objects.create(
            property=lekki,
            title="Urgent late",
            priority=Priority.URGENT,
            reported_on=late - timedelta(days=3),
            due_by=late,
        )
        MaintenanceRequest.objects.create(
            property=ikoyi, title="Done", status=RequestStatus.DONE, reported_on=TODAY
        )
        data = build_dashboard(admin_user, today=TODAY)["maintenance"]
        assert (data["open"], data["urgent"], data["overdue"]) == (2, 1, 1)
        assert [j.title for j in data["jobs"]] == ["Urgent late", "Normal"]

    def test_a_manager_sees_only_their_jobs_and_the_part_can_be_left_out(
        self, manager, lekki, ikoyi
    ):
        from apps.maintenance.models import MaintenanceRequest

        MaintenanceRequest.objects.create(property=lekki, title="Mine", reported_on=TODAY)
        MaintenanceRequest.objects.create(property=ikoyi, title="Theirs", reported_on=TODAY)
        assert build_dashboard(manager, today=TODAY)["maintenance"]["open"] == 1
        assert (
            build_dashboard(manager, today=TODAY, include_maintenance=False)["maintenance"] is None
        )

    def test_the_page_shows_it(self, login, admin_user, lekki):
        from apps.maintenance.models import MaintenanceRequest

        MaintenanceRequest.objects.create(
            property=lekki, title="Gate motor broken", reported_on=date.today()
        )
        page = login(admin_user).get(reverse("rent-dashboard"))
        assert b"Gate motor broken" in page.content and b"open job" in page.content
