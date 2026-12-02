import io
import zipfile
from datetime import date
from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError
from django.db.models import ProtectedError
from django.urls import reverse
from docx import Document

from apps.common.placeholders import fill, unknown_placeholders
from apps.common.words import naira_in_words, number_in_words
from apps.company.models import Company
from apps.letters.docx_export import render_notice_docx
from apps.letters.models import IncreaseNotice, NoticeStatus, whole_months_between
from apps.letters.pdf import notice_html, render_notice_pdf
from apps.letters.text import (
    letter_date,
    long_date,
    ordinal,
    paragraphs,
    unit_description,
)

pytestmark = pytest.mark.django_db


@pytest.fixture
def lease(lekki_unit, make_lease):
    lekki_unit.bedrooms = 3
    lekki_unit.save()
    return make_lease(
        lekki_unit,
        start_date=date(2026, 8, 28),
        end_date=date(2027, 8, 27),
        rent_amount=Decimal("800000"),
    )


@pytest.fixture
def make_notice(lease):
    def _make(**kwargs):
        kwargs.setdefault("issued_on", date(2026, 9, 4))
        kwargs.setdefault("new_rent", Decimal("1000000"))
        notice = IncreaseNotice(lease=kwargs.pop("lease", lease), **kwargs)
        notice.full_clean()
        notice.save()
        return notice

    return _make


class TestWords:
    @pytest.mark.parametrize(
        ("number", "words"),
        [
            (0, "Zero"),
            (7, "Seven"),
            (13, "Thirteen"),
            (21, "Twenty-One"),
            (100, "One Hundred"),
            (101, "One Hundred and One"),
            (800_000, "Eight Hundred Thousand"),
            (1_000_000, "One Million"),
            (1_250_000, "One Million Two Hundred and Fifty Thousand"),
            (1_000_050, "One Million and Fifty"),
            (2_500_000_000, "Two Billion Five Hundred Million"),
        ],
    )
    def test_numbers(self, number, words):
        assert number_in_words(number) == words

    @pytest.mark.parametrize(
        ("amount", "words"),
        [
            (800000, "Eight Hundred Thousand Naira Only"),
            ("1000000.00", "One Million Naira Only"),
            ("2650000.50", "Two Million Six Hundred and Fifty Thousand Naira, Fifty Kobo Only"),
            ("0.50", "Fifty Kobo Only"),
            ("0.005", "One Kobo Only"),
            (0, "Zero Naira Only"),
        ],
    )
    def test_amounts(self, amount, words):
        assert naira_in_words(Decimal(str(amount))) == words

    def test_negative_amounts_are_refused(self):
        with pytest.raises(ValueError):
            naira_in_words(Decimal("-1"))


class TestPlaceholders:
    def test_known_words_are_filled_and_unknown_ones_left_alone(self):
        assert fill("Hello {name}, {other}", {"name": "Ada"}) == "Hello Ada, {other}"

    def test_nothing_else_in_the_text_is_interpreted(self):
        text = "{0} {name.__class__} {name!r} {{name}}"
        assert fill(text, {"name": "Ada"}) == "{0} {name.__class__} {name!r} {Ada}"

    def test_unknown_words_are_listed(self):
        assert unknown_placeholders("{a} {b} {a}", {"a"}) == ["b"]


class TestWording:
    @pytest.mark.parametrize(
        ("day", "text"),
        [(1, "1st"), (2, "2nd"), (3, "3rd"), (4, "4th"), (11, "11th"), (12, "12th"),
         (13, "13th"), (21, "21st"), (22, "22nd"), (23, "23rd"), (28, "28th"), (31, "31st")],
    )  # fmt: skip
    def test_ordinals(self, day, text):
        assert ordinal(day) == text

    def test_dates_read_like_the_old_letters(self):
        assert letter_date(date(2026, 9, 4)) == "4th September, 2026"
        assert long_date(date(2027, 8, 28)) == "28th day of August, 2027"

    def test_the_unit_is_described_by_bedrooms_when_known(self, lekki_unit):
        lekki_unit.bedrooms = 3
        assert unit_description(lekki_unit) == "Three (3) bedroom flat"
        lekki_unit.bedrooms = None
        assert unit_description(lekki_unit) == "flat A1"

    def test_paragraphs_split_on_blank_lines(self):
        assert paragraphs("One\nstill one\n\nTwo\r\n\r\n\nThree ") == [
            "One still one",
            "Two",
            "Three",
        ]


class TestMonths:
    @pytest.mark.parametrize(
        ("start", "end", "months"),
        [
            (date(2026, 1, 6), date(2026, 7, 6), 6),
            (date(2026, 1, 6), date(2026, 7, 5), 5),
            (date(2026, 1, 31), date(2026, 2, 28), 1),
            (date(2026, 9, 4), date(2027, 8, 28), 11),
            (date(2026, 9, 4), date(2026, 9, 4), 0),
            (date(2026, 9, 4), date(2026, 9, 1), 0),
        ],
    )
    def test_whole_months(self, start, end, months):
        assert whole_months_between(start, end) == months


class TestNotice:
    def test_everything_is_worked_out_from_the_lease(self, make_notice, lease):
        notice = make_notice()
        assert notice.current_rent == Decimal("800000.00")
        assert notice.increase_percent == Decimal("25.00")
        assert notice.effective_date == date(2027, 8, 28)  # the day after the lease ends
        assert notice.pay_by_date == date(2027, 8, 25)  # 3 days before, from Company details
        assert notice.status == NoticeStatus.DRAFT

    def test_an_absurd_increase_gets_a_message_not_a_crash(self, make_notice):
        with pytest.raises(ValidationError, match="check the amounts"):
            make_notice(new_rent=Decimal("90000000"))

    def test_the_wording_is_filled_in(self, make_notice):
        body = make_notice().body
        for expected in (
            "I Prince Omotoro do herein write",
            "Three (3) bedroom flat",
            "Eight Hundred Thousand Naira Only (₦800,000.00) per annum",
            "One Million Naira Only (₦1,000,000.00) per annum",
            "28th day of August, 2027",
            "before the 25th day of August, 2027",
        ):
            assert expected in body, expected
        assert "{" not in body

    def test_monthly_leases_say_per_month(self, lekki_unit, make_lease, make_notice):
        other_unit = lekki_unit.property.units.create(unit_label="M1", current_rent=Decimal("1"))
        lease = make_lease(
            other_unit,
            frequency="monthly",
            start_date=date(2026, 8, 28),
            end_date=date(2027, 8, 27),
        )
        assert "per month" in make_notice(lease=lease, new_rent=Decimal("3000000")).body

    def test_the_new_rent_must_be_higher(self, lease):
        for amount in ("800000", "700000"):
            with pytest.raises(ValidationError) as exc:
                IncreaseNotice(
                    lease=lease, issued_on=date(2026, 9, 4), new_rent=Decimal(amount)
                ).full_clean()
            assert "new_rent" in exc.value.message_dict

    def test_only_active_leases_get_letters(self, lease):
        lease.status = "terminated"
        lease.save()
        with pytest.raises(ValidationError, match="active lease"):
            IncreaseNotice(
                lease=lease, issued_on=date(2026, 9, 4), new_rent=Decimal("900000")
            ).full_clean()

    def test_dates_must_make_sense(self, lease):
        base = {"lease": lease, "issued_on": date(2026, 9, 4), "new_rent": Decimal("900000")}
        with pytest.raises(ValidationError) as early:
            IncreaseNotice(**base, effective_date=date(2026, 9, 1)).full_clean()
        assert "effective_date" in early.value.message_dict
        with pytest.raises(ValidationError) as late:
            IncreaseNotice(
                **base, effective_date=date(2027, 8, 28), pay_by_date=date(2027, 9, 1)
            ).full_clean()
        assert "pay_by_date" in late.value.message_dict

    def test_a_lease_with_letters_cannot_be_deleted_by_accident(self, make_notice, lease):
        make_notice()
        with pytest.raises(ProtectedError):
            lease.delete()


class TestNoticePeriod:
    """O3's rule: 6 months recommended, 3 months minimum, both changeable in Company details."""

    def letter(self, lease, issued_on):
        return IncreaseNotice(lease=lease, issued_on=issued_on, new_rent=Decimal("900000"))

    def test_plenty_of_notice_is_fine(self, make_notice):
        notice = make_notice(issued_on=date(2027, 2, 27))
        assert (notice.notice_months, notice.notice_state) == (6, "ok")

    def test_between_the_minimum_and_recommended_is_allowed_but_flagged(self, make_notice):
        notice = make_notice(issued_on=date(2027, 4, 1))
        assert (notice.notice_months, notice.notice_state) == (4, "short")

    def test_exactly_the_minimum_is_allowed(self, make_notice):
        assert make_notice(issued_on=date(2027, 5, 28)).notice_months == 3

    def test_below_the_minimum_is_refused_and_says_where_to_change_it(self, lease):
        with pytest.raises(ValidationError, match="Company details") as exc:
            self.letter(lease, date(2027, 5, 29)).full_clean()
        assert "effective_date" in exc.value.message_dict

    def test_the_rule_can_be_changed_later(self, lease, company):
        Company.objects.filter(pk=1).update(
            increase_notice_months_minimum=1, increase_notice_months_recommended=2
        )
        notice = self.letter(lease, date(2027, 6, 29))
        notice.full_clean()
        notice.save()
        assert (notice.notice_months, notice.notice_state) == (1, "short")

    def test_a_stricter_rule_later_does_not_block_updating_an_existing_letter(
        self, make_notice, company
    ):
        notice = make_notice(issued_on=date(2027, 4, 1))  # 4 months, fine under the 3-month rule
        Company.objects.filter(pk=1).update(
            increase_notice_months_minimum=6, increase_notice_months_recommended=9
        )
        notice.status = NoticeStatus.ISSUED
        notice.full_clean()  # the dates did not change, so the new rule is not applied
        notice.save()
        assert notice.notice_state == "too_short"  # still visible in the list


class TestWordingLifecycle:
    def test_a_draft_follows_its_details(self, make_notice):
        notice = make_notice()
        notice.new_rent = Decimal("1200000")
        notice.save()
        assert "One Million Two Hundred Thousand Naira Only" in notice.body

    def test_a_hand_edited_draft_keeps_its_wording(self, make_notice):
        notice = make_notice()
        notice.body, notice.body_is_custom = "My own words.", True
        notice.new_rent = Decimal("1200000")
        notice.save()
        assert notice.body == "My own words."

    def test_emptying_the_wording_fills_it_in_again(self, make_notice):
        notice = make_notice()
        notice.body, notice.body_is_custom = "", True
        notice.save()
        assert "I Prince Omotoro" in notice.body and not notice.body_is_custom

    def test_an_issued_letter_is_frozen(self, make_notice):
        notice = make_notice()
        notice.status = NoticeStatus.ISSUED
        notice.save()
        before = notice.body
        notice.new_rent = Decimal("1500000")
        notice.save()
        assert notice.body == before

    def test_changed_company_wording_affects_new_letters_only(self, make_notice, lease, company):
        old = make_notice()
        Company.objects.filter(pk=1).update(increase_letter_body="New wording for {tenant_name}.")
        assert old.body.startswith("I Prince Omotoro")
        other = make_notice(issued_on=date(2026, 9, 5))
        assert other.body == f"New wording for {lease.tenant.full_name}."

    def test_company_wording_with_an_unknown_word_is_refused(self, company):
        company.increase_letter_body = "Dear {tenant_nmae}"
        with pytest.raises(ValidationError, match="tenant_nmae"):
            company.full_clean()

    def test_the_minimum_cannot_be_above_the_recommended(self, company):
        company.increase_notice_months_minimum = 7
        with pytest.raises(ValidationError, match="minimum"):
            company.full_clean()

    def test_the_default_wording_uses_only_known_words(self, company):
        company.full_clean()


class TestLetterFiles:
    def test_the_page_has_the_letterhead_and_the_letter(self, make_notice, lease):
        html = notice_html(make_notice())
        for expected in (
            "4th September, 2026.",
            lease.tenant.full_name.upper(),
            lease.unit.unit_label,
            "Dear Sir/Ma,",
            "LETTER OF NOTICE OF INCREASE IN LEASE SUM",
            "Investment, Property, Import, Export, Security Coaching",
            "Yours Sincerely,",
            "Prince Omotoro",
        ):
            assert expected in html, expected

    def test_the_pdf_is_one_real_page(self, make_notice):
        from weasyprint import HTML

        notice = make_notice()
        assert render_notice_pdf(notice).startswith(b"%PDF")
        assert len(HTML(string=notice_html(notice)).render().pages) == 1

    def test_the_word_file_has_the_same_words(self, make_notice, lease):
        document = Document(io.BytesIO(render_notice_docx(make_notice())))
        text = "\n".join(p.text for p in document.paragraphs)
        for expected in (
            "4th September, 2026.",
            lease.tenant.full_name.upper(),
            "LETTER OF NOTICE OF INCREASE IN LEASE SUM",
            "One Million Naira Only (₦1,000,000.00)",
            "Yours Sincerely,",
            "Prince Omotoro",
        ):
            assert expected in text, expected
        header_text = " ".join(p.text for p in document.sections[0].header.paragraphs)
        assert "Investment, Property" in header_text

    def test_the_word_file_carries_the_letterhead_artwork(self, make_notice):
        names = zipfile.ZipFile(io.BytesIO(render_notice_docx(make_notice()))).namelist()
        assert len([n for n in names if n.startswith("word/media/")]) >= 3  # logo, top, bottom

    def test_name_and_title_come_from_company_details(self, make_notice, company):
        Company.objects.filter(pk=1).update(
            signatory_name="Jane Doe", signatory_title="Managing Director"
        )
        notice = make_notice()
        html = notice_html(notice)
        assert "Jane Doe" in html and "Managing Director" in html
        assert "I Jane Doe do herein write" in notice.body

    def test_a_signature_image_is_used_when_uploaded(self, make_notice, company):
        from django.core.files.base import ContentFile
        from PIL import Image

        buffer = io.BytesIO()
        Image.new("RGB", (40, 20), "navy").save(buffer, "PNG")
        company.signature_image.save("sig.png", ContentFile(buffer.getvalue()))
        notice = make_notice()
        assert "signatures/" in notice_html(notice)
        assert render_notice_pdf(notice).startswith(b"%PDF")
        names = zipfile.ZipFile(io.BytesIO(render_notice_docx(notice))).namelist()
        assert len([n for n in names if n.startswith("word/media/")]) >= 4


def add_data(lease, **extra):
    return {
        "lease": lease.pk,
        "issued_on": "2026-09-04",
        "new_rent": "",
        "percent": "",
        "effective_date": "",
        "pay_by_date": "",
        "body": "",
        "status": "draft",
        "delivered_on": "",
        "notes": "",
        **extra,
    }


class TestAdmin:
    add_url = reverse("admin:letters_increasenotice_add")

    def test_a_new_rent_can_be_typed(self, login, admin_user, lease):
        response = login(admin_user).post(self.add_url, add_data(lease, new_rent="1000000"))
        assert response.status_code == 302
        notice = IncreaseNotice.objects.get()
        assert notice.new_rent == Decimal("1000000.00") and notice.created_by == admin_user

    def test_or_a_percentage(self, login, admin_user, lease):
        login(admin_user).post(self.add_url, add_data(lease, percent="25"))
        assert IncreaseNotice.objects.get().new_rent == Decimal("1000000.00")

    def test_one_of_the_two_is_needed_but_not_both(self, login, admin_user, lease):
        client = login(admin_user)
        assert client.post(self.add_url, add_data(lease)).status_code == 200
        both = client.post(self.add_url, add_data(lease, new_rent="1000000", percent="25"))
        assert both.status_code == 200 and not IncreaseNotice.objects.exists()

    def test_too_little_notice_is_explained_on_the_form(self, login, admin_user, lease):
        response = login(admin_user).post(
            self.add_url, add_data(lease, issued_on="2027-06-01", new_rent="1000000")
        )
        assert response.status_code == 200 and "Company details" in response.content.decode()

    def test_the_lease_page_offers_to_draft_one(self, login, admin_user, lease):
        body = (
            login(admin_user)
            .get(reverse("admin:tenants_lease_change", args=[lease.pk]))
            .content.decode()
        )
        assert "Draft a rent-increase letter" in body and f"?lease={lease.pk}" in body

    def test_that_link_pre_selects_the_lease(self, login, admin_user, lease):
        body = login(admin_user).get(f"{self.add_url}?lease={lease.pk}").content.decode()
        assert f'value="{lease.pk}" selected' in body

    def test_a_property_manager_drafts_letters_for_their_own_properties(
        self, login, manager, lease
    ):
        response = login(manager).post(self.add_url, add_data(lease, new_rent="1000000"))
        assert response.status_code == 302 and IncreaseNotice.objects.count() == 1

    def test_but_not_for_another_property(self, login, manager, ikoyi_unit, make_lease):
        other = make_lease(ikoyi_unit, start_date=date(2026, 8, 28), end_date=date(2027, 8, 27))
        response = login(manager).post(self.add_url, add_data(other, new_rent="9000000"))
        assert response.status_code == 200 and not IncreaseNotice.objects.exists()

    def test_accountant_and_viewer_can_look_but_not_write(
        self, login, accountant, viewer, lease, make_notice
    ):
        notice = make_notice()
        for user in (accountant, viewer):
            client = login(user)
            assert client.get(reverse("admin:letters_increasenotice_changelist")).status_code == 200
            assert client.post(self.add_url, add_data(lease, new_rent="1000000")).status_code == 403
            change = reverse("admin:letters_increasenotice_change", args=[notice.pk])
            assert client.post(change, {"notes": "x"}).status_code == 403

    def test_the_list_shows_the_rents_and_notice_given(self, login, admin_user, make_notice):
        make_notice()
        body = (
            login(admin_user)
            .get(reverse("admin:letters_increasenotice_changelist"))
            .content.decode()
        )
        assert "₦800,000.00 → ₦1,000,000.00" in body and "25.00%" in body
        assert "11 month(s): OK" in body

    def test_marking_as_issued_freezes_the_wording(self, login, admin_user, make_notice):
        notice = make_notice()
        login(admin_user).post(
            reverse("admin:letters_increasenotice_changelist"),
            {"action": "mark_issued", "_selected_action": [notice.pk]},
        )
        notice.refresh_from_db()
        assert notice.status == NoticeStatus.ISSUED

    def test_the_audit_log_records_letters(self, login, admin_user, lease):
        from apps.audit.models import AuditLog

        login(admin_user).post(self.add_url, add_data(lease, new_rent="1000000"))
        assert AuditLog.objects.filter(model="letters.increasenotice", action="create").exists()

    def edit(self, client, notice, **changes):
        url = reverse("admin:letters_increasenotice_change", args=[notice.pk])
        data = {
            "issued_on": "2026-09-04",
            "new_rent": "1000000.00",
            "percent": "",
            "effective_date": "2027-08-28",
            "pay_by_date": "2027-08-25",
            "body": notice.body,
            "status": notice.status,
            "delivered_on": "",
            "notes": "",
            **changes,
        }
        return client.post(url, data)

    def test_a_draft_can_be_edited_and_its_wording_follows(self, login, manager, make_notice):
        notice = make_notice()
        assert self.edit(login(manager), notice, new_rent="1100000.00").status_code == 302
        notice.refresh_from_db()
        assert notice.new_rent == Decimal("1100000.00")
        assert "One Million One Hundred Thousand Naira Only" in notice.body

    def test_editing_the_wording_by_hand_is_remembered(self, login, admin_user, make_notice):
        notice = make_notice()
        self.edit(login(admin_user), notice, body="Hand written.")
        self.edit(login(admin_user), notice, body="Hand written.", new_rent="1100000.00")
        notice.refresh_from_db()
        assert notice.body == "Hand written." and notice.body_is_custom

    def test_a_manager_cannot_change_an_issued_letter_but_an_admin_can(
        self, login, manager, admin_user, make_notice
    ):
        notice = make_notice()
        notice.status = NoticeStatus.ISSUED
        notice.save()
        page = login(manager).get(reverse("admin:letters_increasenotice_change", args=[notice.pk]))
        assert page.status_code == 200
        self.edit(login(manager), notice, new_rent="5000000.00", status="acknowledged")
        notice.refresh_from_db()
        assert notice.new_rent == Decimal("1000000.00")  # the amount was ignored
        assert notice.status == "acknowledged"  # tracking the tenant's reply is still allowed

        self.edit(login(admin_user), notice, new_rent="1100000.00", status="acknowledged")
        notice.refresh_from_db()
        assert notice.new_rent == Decimal("1100000.00")


class TestDownloads:
    def test_pdf_and_word(self, login, admin_user, make_notice):
        notice = make_notice()
        client = login(admin_user)
        pdf = client.get(reverse("increase-notice-pdf", args=[notice.pk]))
        assert pdf.status_code == 200 and pdf["Content-Type"] == "application/pdf"
        assert pdf.content.startswith(b"%PDF")
        assert pdf["Content-Disposition"] == (
            'inline; filename="rent-increase-notice-ada-obi-2026-09-04.pdf"'
        )
        word = client.get(reverse("increase-notice-docx", args=[notice.pk]))
        assert word.status_code == 200
        assert word["Content-Type"].endswith("wordprocessingml.document")
        assert word["Content-Disposition"].startswith("attachment;")
        assert zipfile.is_zipfile(io.BytesIO(word.content))

    def test_a_manager_gets_only_their_own_properties_letters(
        self, login, manager, make_notice, ikoyi_unit, make_lease
    ):
        own = make_notice()
        other_lease = make_lease(
            ikoyi_unit, start_date=date(2026, 8, 28), end_date=date(2027, 8, 27)
        )
        other = make_notice(lease=other_lease, new_rent=Decimal("5000000"))
        client = login(manager)
        for name in ("increase-notice-pdf", "increase-notice-docx"):
            assert client.get(reverse(name, args=[own.pk])).status_code == 200
            assert client.get(reverse(name, args=[other.pk])).status_code == 404

    def test_a_viewer_can_download_and_a_stranger_cannot(self, login, viewer, client, make_notice):
        notice = make_notice()
        assert (
            login(viewer).get(reverse("increase-notice-pdf", args=[notice.pk])).status_code == 200
        )
        response = client.get(reverse("increase-notice-docx", args=[notice.pk]))
        assert response.status_code == 302 and "login" in response["Location"]


class TestCompanyPage:
    def test_the_letter_settings_are_on_the_company_form(self, login, admin_user):
        body = (
            login(admin_user)
            .get(reverse("admin:company_company_change", args=[Company.get().pk]))
            .content.decode()
        )
        for expected in (
            "Recommended notice (months)",
            "Minimum notice (months)",
            "Rent-increase letter wording",
            "Signatory name",
            "Prince Omotoro",
        ):
            assert expected in body, expected

    def test_defaults_match_what_o3_asked_for(self, company):
        assert (
            company.increase_notice_months_recommended,
            company.increase_notice_months_minimum,
            company.increase_pay_before_days,
            company.signatory_name,
        ) == (6, 3, 3, "Prince Omotoro")
