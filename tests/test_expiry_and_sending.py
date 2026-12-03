from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from django.core import mail
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.urls import reverse

from apps.company.models import Company
from apps.letters.models import IncreaseNotice, NoticeStatus
from apps.notifications.alerts import run_expiry_alerts, stage_for
from apps.notifications.letters import send_notice
from apps.notifications.models import Channel, Kind, LeaseAlert, Notification, Status
from apps.tenants.expiry import expiring_leases

pytestmark = pytest.mark.django_db

TODAY = date(2026, 12, 10)


@pytest.fixture
def email_on(settings):
    settings.EMAIL_ENABLED = True
    settings.EMAIL_HOST_USER = "o3@example.com"


@pytest.fixture
def staff_email(company):
    Company.objects.filter(pk=1).update(
        alert_email="boss@example.com", expiry_alert_first_days=90, expiry_alert_second_days=60
    )


class FakeResponse:
    status_code = 200
    text = ""
    ok = True

    def json(self):
        return {"messages": [{"id": "wamid.LETTER"}]}


@pytest.fixture
def whatsapp_api(settings, monkeypatch):
    settings.WHATSAPP_ENABLED = True
    settings.WHATSAPP_ACCESS_TOKEN = "tok"
    settings.WHATSAPP_PHONE_NUMBER_ID = "123"
    api = SimpleNamespace(calls=[])

    def fake_post(url, headers=None, json=None, timeout=None):
        api.calls.append(json)
        return FakeResponse()

    monkeypatch.setattr("apps.notifications.whatsapp.requests.post", fake_post)
    return api


def lease_ending_in(make_lease, unit, days, **kwargs):
    end = TODAY + timedelta(days=days)
    return make_lease(
        unit, start_date=end - timedelta(days=364), end_date=end, rent_amount=Decimal("800000"),
        **kwargs,
    )  # fmt: skip


class TestStages:
    @pytest.mark.parametrize(
        "days, stage",
        [(120, None), (91, None), (90, 90), (75, 90), (60, 60), (10, 60), (0, 60), (-1, None)],
    )
    def test_the_closest_reached_stage_applies(self, days, stage):
        assert stage_for(days, 90, 60) == stage


class TestExpiringLeases:
    def test_only_active_leases_inside_the_window(self, lekki_unit, make_lease, admin_user):
        soon = lease_ending_in(make_lease, lekki_unit, 30)
        assert list(expiring_leases(admin_user, 90, TODAY)) == [soon]
        assert not expiring_leases(admin_user, 20, TODAY).exists()

    def test_a_manager_sees_only_their_properties(
        self, lekki_unit, ikoyi_unit, make_lease, manager
    ):
        own = lease_ending_in(make_lease, lekki_unit, 30)
        lease_ending_in(make_lease, ikoyi_unit, 30)
        assert list(expiring_leases(manager, 90, TODAY)) == [own]


class TestExpiryAlerts:
    def test_one_email_lists_the_leases_and_is_not_repeated(
        self, lekki_unit, make_lease, email_on, staff_email
    ):
        lease = lease_ending_in(make_lease, lekki_unit, 85)
        summary = run_expiry_alerts(TODAY)
        assert summary.sent and summary.leases == 1
        (message,) = mail.outbox
        assert message.to == ["boss@example.com"]
        assert lease.tenant.full_name in message.body and "no increase letter yet" in message.body
        assert LeaseAlert.objects.get().days_before == 90
        run_expiry_alerts(TODAY)  # the same day again
        assert len(mail.outbox) == 1

    def test_the_second_warning_comes_later_for_the_same_lease(
        self, lekki_unit, make_lease, email_on, staff_email
    ):
        lease_ending_in(make_lease, lekki_unit, 85)
        run_expiry_alerts(TODAY)
        run_expiry_alerts(TODAY + timedelta(days=20))  # 65 days left: still the 90-day stage
        assert len(mail.outbox) == 1
        run_expiry_alerts(TODAY + timedelta(days=26))  # 59 days left
        assert len(mail.outbox) == 2
        assert sorted(LeaseAlert.objects.values_list("days_before", flat=True)) == [60, 90]

    def test_leases_far_away_or_ended_get_nothing(
        self, lekki_unit, ikoyi_unit, make_lease, email_on, staff_email
    ):
        lease_ending_in(make_lease, lekki_unit, 200)
        lease_ending_in(make_lease, ikoyi_unit, 80, status="terminated")
        assert run_expiry_alerts(TODAY).leases == 0 and not mail.outbox

    def test_the_letter_state_is_shown(self, lekki_unit, make_lease, email_on, staff_email):
        lease = lease_ending_in(make_lease, lekki_unit, 50)
        notice = IncreaseNotice(
            lease=lease, issued_on=TODAY - timedelta(days=120), new_rent=Decimal("900000")
        )
        notice.full_clean()
        notice.save()
        run_expiry_alerts(TODAY)
        assert "increase letter: draft" in mail.outbox[0].body

    def test_without_email_set_up_nothing_is_recorded_so_it_is_tried_again(
        self, lekki_unit, make_lease, staff_email
    ):
        lease_ending_in(make_lease, lekki_unit, 50)
        summary = run_expiry_alerts(TODAY)
        assert not summary.sent and "not set up" in summary.detail
        assert not LeaseAlert.objects.exists()

    def test_without_an_address_it_says_so(self, lekki_unit, make_lease, email_on, company):
        lease_ending_in(make_lease, lekki_unit, 50)
        assert "address" in run_expiry_alerts(TODAY).detail

    def test_company_email_is_the_fallback_address(self, lekki_unit, make_lease, email_on, company):
        Company.objects.filter(pk=1).update(email="office@o3.example")
        lease_ending_in(make_lease, lekki_unit, 50)
        run_expiry_alerts(TODAY)
        assert mail.outbox[0].to == ["office@o3.example"]

    def test_the_command_runs(self, lekki_unit, make_lease, email_on, staff_email, capsys):
        lease_ending_in(make_lease, lekki_unit, 50)
        call_command("send_lease_alerts", "--date", TODAY.isoformat())
        assert "alert sent for 1 lease" in capsys.readouterr().out

    def test_the_two_alert_days_must_make_sense(self, company):
        company.expiry_alert_second_days = company.expiry_alert_first_days
        with pytest.raises(ValidationError, match="second alert"):
            company.clean()


@pytest.fixture
def notice(lekki_unit, make_lease, make_tenant):
    tenant = make_tenant("Ada Obi", email="ada@example.com", phone="08031234567")
    lease = make_lease(
        lekki_unit,
        tenant=tenant,
        start_date=date(2026, 8, 28),
        end_date=date(2027, 8, 27),
        rent_amount=Decimal("800000"),
    )
    item = IncreaseNotice(lease=lease, issued_on=date(2026, 9, 4), new_rent=Decimal("1000000"))
    item.full_clean()
    item.save()
    return item


class TestSendingLetters:
    def test_email_attaches_the_pdf_and_issues_the_letter(self, notice, email_on):
        row = send_notice(notice, Channel.EMAIL)
        assert row.status == Status.SENT and row.kind == Kind.INCREASE_LETTER
        (message,) = mail.outbox
        assert message.to == ["ada@example.com"]
        (name, content, mime) = message.attachments[0]
        assert name.endswith(".pdf") and mime == "application/pdf" and content.startswith(b"%PDF")
        assert "₦1,000,000.00" in message.body
        notice.refresh_from_db()
        assert notice.status == NoticeStatus.ISSUED and notice.delivered_on is not None

    def test_a_failed_send_leaves_the_letter_a_draft(self, notice, email_on, monkeypatch):
        def boom(self, fail_silently=False):
            raise OSError("smtp down")

        monkeypatch.setattr("django.core.mail.EmailMessage.send", boom)
        row = send_notice(notice, Channel.EMAIL)
        assert row.status == Status.FAILED and "smtp down" in row.detail
        notice.refresh_from_db()
        assert notice.status == NoticeStatus.DRAFT

    def test_no_email_address_is_logged_not_crashed(self, notice, email_on):
        notice.lease.tenant.email = ""
        notice.lease.tenant.save()
        row = send_notice(notice, Channel.EMAIL)
        assert row.status == Status.NOT_SENT and "No email address" in row.detail

    def test_email_not_set_up_is_logged(self, notice):
        row = send_notice(notice, Channel.EMAIL)
        assert row.status == Status.NOT_SENT and "not set up" in row.detail
        assert not mail.outbox

    def test_whatsapp_needs_the_tenants_consent(self, notice, whatsapp_api):
        row = send_notice(notice, Channel.WHATSAPP)
        assert row.status == Status.NOT_SENT and "not agreed" in row.detail
        assert not whatsapp_api.calls

    def test_whatsapp_sends_the_notice_template(self, notice, whatsapp_api):
        notice.lease.tenant.whatsapp_reminders = True
        notice.lease.tenant.save()
        row = send_notice(notice, Channel.WHATSAPP)
        assert row.status == Status.SENT and row.provider_message_id == "wamid.LETTER"
        (payload,) = whatsapp_api.calls
        assert payload["template"]["name"] == "rent_increase_notice"
        texts = [p["text"] for p in payload["template"]["components"][0]["parameters"]]
        assert texts[0] == "Ada Obi" and "₦1,000,000.00" in texts and len(texts) == 4
        notice.refresh_from_db()
        assert notice.status == NoticeStatus.ISSUED

    def test_a_withdrawn_letter_is_not_sent(self, notice, email_on):
        notice.status = NoticeStatus.WITHDRAWN
        notice.save()
        row = send_notice(notice, Channel.EMAIL)
        assert row.status == Status.NOT_SENT and not mail.outbox

    def test_an_issued_letter_stays_as_it_was_when_sent_again(self, notice, email_on):
        send_notice(notice, Channel.EMAIL)
        notice.refresh_from_db()
        body, delivered = notice.body, notice.delivered_on
        send_notice(notice, Channel.EMAIL)
        notice.refresh_from_db()
        assert notice.body == body and notice.delivered_on == delivered
        assert Notification.objects.filter(notice=notice).count() == 2


class TestAdmin:
    def test_the_send_action_works_for_a_manager_of_the_property(
        self, login, manager, notice, email_on
    ):
        response = login(manager).post(
            reverse("admin:letters_increasenotice_changelist"),
            {"action": "send_by_email", "_selected_action": [notice.pk]},
            follow=True,
        )
        assert response.status_code == 200 and len(mail.outbox) == 1

    def test_a_viewer_cannot_send(self, login, viewer, notice, email_on):
        login(viewer).post(
            reverse("admin:letters_increasenotice_changelist"),
            {"action": "send_by_email", "_selected_action": [notice.pk]},
        )
        assert not mail.outbox

    def test_the_letter_page_shows_what_was_sent(self, login, admin_user, notice, email_on):
        send_notice(notice, Channel.EMAIL)
        page = login(admin_user).get(
            reverse("admin:letters_increasenotice_change", args=[notice.pk])
        )
        assert page.status_code == 200 and b"ada@example.com" in page.content

    def test_the_message_log_shows_letters_to_the_right_people(
        self, login, manager, notice, email_on
    ):
        send_notice(notice, Channel.EMAIL)
        page = login(manager).get(reverse("admin:notifications_notification_changelist"))
        assert page.status_code == 200 and b"Rent-increase letter" in page.content

    def test_the_lease_list_can_show_ending_soon(
        self, login, admin_user, lekki_unit, ikoyi_unit, make_lease
    ):
        from django.utils import timezone

        today = timezone.localdate()
        end = today + timedelta(days=40)
        make_lease(lekki_unit, start_date=end - timedelta(days=364), end_date=end)
        far = today + timedelta(days=300)
        make_lease(ikoyi_unit, start_date=far - timedelta(days=364), end_date=far)
        page = login(admin_user).get(reverse("admin:tenants_lease_changelist") + "?ending=60")
        assert page.status_code == 200 and b"1 lease" in page.content


class TestDefaults:
    def test_the_alerts_start_at_six_and_four_months(self, company):
        assert (company.expiry_alert_first_days, company.expiry_alert_second_days) == (180, 120)
