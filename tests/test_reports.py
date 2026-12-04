from datetime import date, timedelta
from decimal import Decimal
from io import BytesIO

import pytest
from django.urls import reverse
from openpyxl import load_workbook

from apps.billing.models import Payment, PaymentMethod
from apps.expenses.models import Budget, Expense, ExpenseCategory
from apps.maintenance.models import MaintenanceRequest, RequestStatus
from apps.reports import builders
from apps.reports.builders import BY_SLUG, REPORTS, default_params
from apps.reports.exports import to_pdf, to_xlsx
from apps.tenants.models import LeaseStatus

pytestmark = pytest.mark.django_db

TODAY = date(2026, 6, 15)


def params(user, **kwargs):
    p = default_params(user, TODAY)
    for key, value in kwargs.items():
        setattr(p, key, value)
    return p


@pytest.fixture
def lease(lekki_unit, make_lease, make_tenant):
    # A lease in the future, so no rent rows are made automatically and each test adds its own.
    return make_lease(
        lekki_unit,
        tenant=make_tenant("Ada Obi"),
        start_date=date(2030, 1, 1),
        end_date=date(2030, 12, 31),
        rent_amount=Decimal("1200000"),
    )


@pytest.fixture
def other_lease(ikoyi_unit, make_lease, make_tenant):
    return make_lease(
        ikoyi_unit,
        tenant=make_tenant("Ngozi Bello"),
        start_date=date(2030, 1, 1),
        end_date=date(2030, 12, 31),
        rent_amount=Decimal("4000000"),
    )


def pay(row, amount, on, method=PaymentMethod.TRANSFER):
    return Payment.objects.create(schedule=row, amount=Decimal(amount), paid_on=on, method=method)


def column(report, label):
    index = [c.label for c in report.columns].index(label)
    return [row[index] for row in report.rows]


class TestRentCollected:
    def test_payments_in_the_period_with_a_total(self, admin_user, lease, make_row):
        row = make_row(lease, date(2026, 3, 1), "1000")
        pay(row, "400", date(2026, 3, 5))
        pay(row, "600", date(2026, 4, 2))
        pay(make_row(lease, date(2025, 3, 1), "50"), "50", date(2025, 3, 2))  # before the period
        report = builders.rent_collected(params(admin_user))
        assert column(report, "Amount") == [Decimal("400"), Decimal("600")]
        assert report.totals[-1] == Decimal("1000")
        assert column(report, "Tenant") == ["Ada Obi", "Ada Obi"]

    def test_opening_balances_are_not_income(self, admin_user, lease, make_row):
        row = make_row(lease, date(2026, 3, 1), "1000")
        pay(row, "300", date(2026, 3, 5), PaymentMethod.OPENING)
        pay(row, "200", date(2026, 3, 6))
        assert builders.rent_collected(params(admin_user)).totals[-1] == Decimal("200")

    def test_the_period_includes_both_end_days(self, admin_user, lease, make_row):
        row = make_row(lease, date(2026, 3, 1), "1000")
        pay(row, "100", date(2026, 3, 1))
        pay(row, "100", date(2026, 3, 31))
        report = builders.rent_collected(
            params(admin_user, start=date(2026, 3, 1), end=date(2026, 3, 31))
        )
        assert len(report.rows) == 2

    def test_property_filter_and_scope(
        self, admin_user, manager, lease, other_lease, make_row, lekki, ikoyi
    ):
        pay(make_row(lease, date(2026, 3, 1), "10"), "10", date(2026, 3, 2))
        pay(make_row(other_lease, date(2026, 3, 1), "90"), "90", date(2026, 3, 2))
        assert builders.rent_collected(params(admin_user)).totals[-1] == Decimal("100")
        only_ikoyi = builders.rent_collected(params(admin_user, property=ikoyi))
        assert only_ikoyi.totals[-1] == Decimal("90")
        assert builders.rent_collected(params(manager)).totals[-1] == Decimal("10")


class TestArrears:
    def test_only_unpaid_due_rent_on_active_leases(self, admin_user, lease, other_lease, make_row):
        make_row(lease, date(2026, 5, 1), "1000", paid="250")  # owes 750, 45 days
        make_row(lease, date(2026, 4, 1), "500", paid="500")  # fully paid
        waived = make_row(lease, date(2026, 3, 1), "500")
        waived.waived = True
        waived.save()
        make_row(lease, date(2026, 7, 1), "999")  # not due yet
        ended = make_row(other_lease, date(2026, 2, 1), "700")
        other_lease.status = LeaseStatus.TERMINATED
        other_lease.save()
        assert ended.pk
        report = builders.arrears(params(admin_user))
        assert column(report, "Owing") == [Decimal("750")]
        assert column(report, "Days overdue") == [45]
        assert report.totals[-1] == Decimal("750")

    def test_oldest_first(self, admin_user, lease, make_row):
        make_row(lease, date(2026, 6, 1), "10")
        make_row(lease, date(2026, 1, 1), "20")
        assert column(builders.arrears(params(admin_user)), "Was due on") == [
            date(2026, 1, 1),
            date(2026, 6, 1),
        ]

    def test_a_manager_sees_only_their_properties(self, manager, lease, other_lease, make_row):
        make_row(lease, date(2026, 5, 1), "10")
        make_row(other_lease, date(2026, 5, 1), "90")
        assert builders.arrears(params(manager)).totals[-1] == Decimal("10")


class TestOccupancyAndRentRoll:
    def test_counts_per_property(self, admin_user, lekki, ikoyi, lekki_unit, ikoyi_unit):
        from apps.properties.models import Unit, UnitStatus

        lekki_unit.status = UnitStatus.OCCUPIED
        lekki_unit.save()
        Unit.objects.create(property=lekki, unit_label="A2", status=UnitStatus.VACANT)
        Unit.objects.create(property=lekki, unit_label="A3", status=UnitStatus.MAINTENANCE)
        report = builders.occupancy(params(admin_user))
        by_name = {row[0]: row for row in report.rows}
        lekki_row = by_name[lekki.name]
        assert lekki_row[1:5] == [3, 1, 1, 1]
        assert round(lekki_row[5], 1) == Decimal("33.3")
        assert report.totals[1] == 4 and report.totals[2] == 1

    def test_no_units_is_not_a_division_by_zero(self, admin_user):
        assert builders.occupancy(params(admin_user)).totals[5] == 0

    def test_rent_per_year_follows_the_payment_frequency(
        self, admin_user, lekki_unit, ikoyi_unit, make_lease
    ):
        make_lease(lekki_unit, rent_amount=Decimal("100"), frequency="monthly")
        make_lease(ikoyi_unit, rent_amount=Decimal("100"), frequency="quarterly")
        report = builders.rent_roll(params(admin_user))
        assert sorted(column(report, "Rent per year")) == [Decimal("400"), Decimal("1200")]
        assert report.totals[-1] == Decimal("1600")

    def test_ended_leases_are_left_out(self, admin_user, lekki_unit, make_lease):
        lease = make_lease(lekki_unit)
        lease.status = LeaseStatus.TERMINATED
        lease.save()
        assert builders.rent_roll(params(admin_user)).rows == []


class TestLeasesEnding:
    def test_window_and_letter_state(self, admin_user, lekki_unit, ikoyi_unit, make_lease):
        soon = make_lease(
            lekki_unit, start_date=TODAY - timedelta(days=300), end_date=TODAY + timedelta(days=45)
        )
        make_lease(
            ikoyi_unit, start_date=TODAY - timedelta(days=100), end_date=TODAY + timedelta(days=265)
        )
        report = builders.leases_ending(params(admin_user, days=90))
        assert column(report, "Tenant") == [soon.tenant.full_name]
        assert column(report, "Days left") == [45]
        assert column(report, "Rent-increase letter") == ["No increase letter yet"]
        assert len(builders.leases_ending(params(admin_user, days=300)).rows) == 2


class TestExpenseReports:
    @pytest.fixture
    def spent(self, lekki, ikoyi):
        repairs = ExpenseCategory.objects.get(name="Repairs and maintenance")
        security = ExpenseCategory.objects.get(name="Security")
        make = Expense.objects.create
        make(property=lekki, category=repairs, amount=Decimal("100"), spent_on=date(2026, 2, 1))
        make(property=lekki, category=repairs, amount=Decimal("50"), spent_on=date(2026, 3, 1))
        make(property=lekki, category=security, amount=Decimal("25"), spent_on=date(2026, 3, 2))
        make(property=ikoyi, category=repairs, amount=Decimal("900"), spent_on=date(2026, 3, 3))
        make(property=lekki, category=repairs, amount=Decimal("7"), spent_on=date(2025, 12, 31))

    def test_detail(self, admin_user, spent):
        report = builders.expenses_detail(params(admin_user))
        assert report.totals[-1] == Decimal("1075")  # last year's 7 is outside the period
        assert column(report, "Receipt") == ["No"] * 4

    def test_summary_groups_by_property_and_category(self, admin_user, spent, lekki):
        report = builders.expenses_summary(params(admin_user))
        rows = {(r[0], r[1]): (r[2], r[3]) for r in report.rows}
        assert rows[(lekki.name, "Repairs and maintenance")] == (2, Decimal("150"))
        assert rows[(lekki.name, "Security")] == (1, Decimal("25"))
        assert report.totals[2] == 4 and report.totals[3] == Decimal("1075")

    def test_a_manager_sees_only_their_expenses(self, manager, spent):
        assert builders.expenses_detail(params(manager)).totals[-1] == Decimal("175")

    def test_budget_report(self, admin_user, spent, lekki):
        repairs = ExpenseCategory.objects.get(name="Repairs and maintenance")
        Budget.objects.create(property=lekki, category=repairs, year=2026, amount=Decimal("120"))
        report = builders.budget_report(params(admin_user))
        row = next(r for r in report.rows if r[1] == "Repairs and maintenance" and r[2])
        assert row[3] == Decimal("150") and row[4] == Decimal("-30")
        assert row[6] == "Over budget"
        assert "No budget set" in column(report, "Status")
        assert report.title == "Budget against spending, 2026"


class TestMaintenanceReport:
    def test_jobs_in_the_period_with_cost_total(self, admin_user, lekki):
        MaintenanceRequest.objects.create(
            property=lekki,
            title="Pipe",
            reported_on=date(2026, 3, 1),
            status=RequestStatus.DONE,
            cost=Decimal("4500"),
        )
        MaintenanceRequest.objects.create(
            property=lekki, title="Old", reported_on=date(2025, 3, 1), cost=Decimal("99")
        )
        report = builders.maintenance(params(admin_user))
        assert column(report, "Job") == ["Pipe"]
        assert column(report, "Unit") == ["Common area"]
        assert report.totals[-1] == Decimal("4500")


class TestExports:
    def test_excel_has_real_numbers_dates_and_totals(self, admin_user, lease, make_row):
        row = make_row(lease, date(2026, 3, 1), "2000")
        pay(row, "1234.50", date(2026, 3, 5))
        sheet = load_workbook(BytesIO(to_xlsx(builders.rent_collected(params(admin_user))))).active
        assert sheet["A2"].value == "Rent collected"
        headers = [c.value for c in sheet[5]]
        assert headers[0] == "Date paid" and headers[-1] == "Amount"
        assert sheet["A6"].value.date() == date(2026, 3, 5)
        assert sheet["H6"].value == 1234.5 and sheet["H6"].number_format == "#,##0.00"
        assert sheet["A7"].value == "Total" and sheet["H7"].value == 1234.5
        assert sheet.freeze_panes == "A6"

    def test_a_name_that_looks_like_a_formula_stays_text(
        self, admin_user, lekki_unit, make_lease, make_tenant, make_row
    ):
        evil = make_tenant('=HYPERLINK("http://evil.example","click")')
        lease = make_lease(
            lekki_unit, tenant=evil, start_date=date(2030, 1, 1), end_date=date(2030, 12, 31)
        )
        pay(make_row(lease, date(2026, 3, 1), "10"), "10", date(2026, 3, 2))
        sheet = load_workbook(BytesIO(to_xlsx(builders.rent_collected(params(admin_user))))).active
        cell = sheet["B6"]
        assert cell.data_type == "s" and cell.value.startswith("=HYPERLINK")

    def test_every_report_exports_to_both_formats_even_when_empty(self, admin_user):
        for spec in REPORTS:
            report = spec.build(params(admin_user))
            assert load_workbook(BytesIO(to_xlsx(report))).active.max_row >= 5, spec.slug
            assert to_pdf(report).startswith(b"%PDF"), spec.slug

    def test_the_pdf_carries_the_figures(self, admin_user, lease, make_row):
        pay(make_row(lease, date(2026, 3, 1), "1000"), "1000", date(2026, 3, 5))
        html_report = builders.rent_collected(params(admin_user))
        from apps.reports.exports import table_for_page

        table = table_for_page(html_report)
        assert table["rows"][0][-1] == ("₦1,000.00", True)
        assert table["totals"][-1] == ("₦1,000.00", True)


class TestPages:
    def test_the_index_lists_what_a_role_may_see(self, login, admin_user, manager, accountant):
        everything = login(admin_user).get(reverse("reports")).content
        for spec in REPORTS:
            assert spec.title.encode() in everything
        manager_page = login(manager).get(reverse("reports")).content
        assert b"Rent collected" not in manager_page  # managers have no payment access
        assert b"Maintenance jobs" in manager_page
        assert b"Rent collected" in login(accountant).get(reverse("reports")).content

    def test_a_report_a_role_may_not_see_is_forbidden(self, login, manager):
        assert login(manager).get(reverse("report", args=["rent-collected"])).status_code == 403

    def test_an_unknown_report_is_a_404(self, login, admin_user):
        assert login(admin_user).get(reverse("report", args=["nope"])).status_code == 404

    def test_reports_need_a_login(self, client):
        for name, args in (("reports", []), ("report", ["arrears"])):
            response = client.get(reverse(name, args=args))
            assert response.status_code == 302 and "login" in response["Location"]

    def test_every_report_page_opens(self, login, admin_user):
        client = login(admin_user)
        for spec in REPORTS:
            assert client.get(reverse("report", args=[spec.slug])).status_code == 200, spec.slug

    def test_nonsense_filters_fall_back_and_dates_are_swapped(self, login, admin_user):
        client = login(admin_user)
        url = reverse("report", args=["rent-collected"])
        page = client.get(url + "?start=zzz&end=2026-99-99&property=abc&year=1&days=-5")
        assert page.status_code == 200
        swapped = client.get(url + "?start=2026-05-01&end=2026-01-01")
        assert b"were swapped" in swapped.content

    def test_a_property_outside_the_users_scope_is_ignored(
        self, login, manager, ikoyi, lekki_unit, make_lease, make_row
    ):
        lease = make_lease(lekki_unit, start_date=date(2030, 1, 1), end_date=date(2030, 12, 31))
        today = date.today()
        pay(make_row(lease, today, "55"), "55", today)
        page = login(manager).get(reverse("report", args=["arrears"]) + f"?property={ikoyi.pk}")
        assert page.status_code == 200 and ikoyi.name.encode() not in page.content

    def test_downloads(self, login, admin_user):
        client = login(admin_user)
        xlsx = client.get(reverse("report", args=["occupancy"]) + "?format=xlsx")
        assert xlsx.status_code == 200 and xlsx.content[:2] == b"PK"
        assert xlsx["Content-Disposition"].startswith('attachment; filename="o3-occupancy-')
        assert xlsx["Content-Disposition"].endswith('.xlsx"')
        assert xlsx["Cache-Control"] == "private, no-store"
        pdf = client.get(reverse("report", args=["occupancy"]) + "?format=pdf")
        assert pdf.content.startswith(b"%PDF") and pdf["Content-Type"] == "application/pdf"

    def test_a_forbidden_report_cannot_be_downloaded_either(self, login, manager):
        url = reverse("report", args=["rent-collected"]) + "?format=xlsx"
        assert login(manager).get(url).status_code == 403

    def test_long_reports_are_cut_on_the_page_but_not_in_the_download(
        self, login, admin_user, lekki, monkeypatch
    ):
        from apps.reports import views

        monkeypatch.setattr(views, "PAGE_ROWS", 2)
        for n in range(5):
            MaintenanceRequest.objects.create(
                property=lekki, title=f"Job {n}", reported_on=date.today()
            )
        url = reverse("report", args=["maintenance"])
        page = login(admin_user).get(url)
        assert b"Showing the first 2 of 5 rows" in page.content
        sheet = load_workbook(BytesIO(login(admin_user).get(url + "?format=xlsx").content)).active
        assert sheet.max_row >= 5 + 5

    def test_the_home_page_links_to_reports(self, login, admin_user, viewer):
        assert b"Reports (Excel and PDF)" in login(admin_user).get(reverse("admin:index")).content
        assert b"Reports (Excel and PDF)" in login(viewer).get(reverse("admin:index")).content

    def test_every_report_is_in_the_registry_once(self):
        slugs = [spec.slug for spec in REPORTS]
        assert len(slugs) == len(set(slugs)) == len(BY_SLUG)
