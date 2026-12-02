import smtplib
from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
import requests
from django.core.mail import EmailMessage
from django.core.management import call_command
from django.core.management.base import CommandError
from django.urls import reverse

from apps.billing.models import Invoice, Payment, PaymentMethod
from apps.company.models import Company
from apps.notifications import whatsapp
from apps.notifications.models import Channel, Kind, Notification, Status
from apps.notifications.service import kind_for, run_reminders, send_invoice

pytestmark = pytest.mark.django_db

TODAY = date(2026, 12, 10)


@pytest.fixture
def tenant(make_tenant):
    return make_tenant("Ada Obi", email="ada@example.com")


@pytest.fixture
def lease(lekki_unit, make_lease, tenant):
    return make_lease(lekki_unit, tenant=tenant)


@pytest.fixture
def bank(company):
    Company.objects.filter(pk=1).update(
        bank_name="GTBank", account_name="O3 Limited", account_number="0123456789"
    )


@pytest.fixture
def email_on(settings):
    settings.EMAIL_ENABLED = True
    settings.EMAIL_HOST_USER = "o3@example.com"


class FakeResponse:
    def __init__(self, status=200, body=None):
        self.status_code = status
        self._body = body if body is not None else {}
        self.text = str(self._body)

    @property
    def ok(self):
        return self.status_code < 400

    def json(self):
        return self._body


@pytest.fixture
def whatsapp_api(settings, monkeypatch):
    settings.WHATSAPP_ENABLED = True
    settings.WHATSAPP_ACCESS_TOKEN = "tok-very-secret"
    settings.WHATSAPP_PHONE_NUMBER_ID = "1234567890"
    api = SimpleNamespace(calls=[], reply=FakeResponse(200, {"messages": [{"id": "wamid.ABC"}]}))

    def fake_post(url, headers=None, json=None, timeout=None):
        api.calls.append(SimpleNamespace(url=url, headers=headers, json=json, timeout=timeout))
        if isinstance(api.reply, Exception):
            raise api.reply
        return api.reply

    monkeypatch.setattr("apps.notifications.whatsapp.requests.post", fake_post)
    return api


def rent_due_in(make_row, lease, days, amount="2500000", **kwargs):
    return make_row(lease, TODAY + timedelta(days=days), amount, **kwargs)


class TestWhichReminderApplies:
    @pytest.mark.parametrize(
        ("days", "expected"),
        [
            (45, None),
            (31, None),
            (30, Kind.BEFORE_30),
            (15, Kind.BEFORE_30),
            (14, Kind.BEFORE_14),
            (8, Kind.BEFORE_14),
            (7, Kind.BEFORE_7),
            (0, Kind.BEFORE_7),
            (-1, Kind.OVERDUE),
            (-14, Kind.OVERDUE),
            (-15, None),
            (-300, None),
        ],
    )
    def test_by_days_to_go(self, days, expected):
        schedule = SimpleNamespace(due_date=TODAY + timedelta(days=days))
        assert kind_for(schedule, TODAY) == expected

    def test_the_overdue_notice_can_be_switched_off(self, settings):
        settings.OVERDUE_NOTICE_WINDOW_DAYS = 0
        assert kind_for(SimpleNamespace(due_date=TODAY - timedelta(days=1)), TODAY) is None


class TestEmailReminders:
    def test_an_invoice_is_made_and_emailed_with_the_pdf(
        self, lease, make_row, email_on, bank, mailoutbox
    ):
        row = rent_due_in(make_row, lease, 20)
        summary = run_reminders(TODAY)
        invoice = Invoice.objects.get()
        assert invoice.schedule == row and invoice.amount == Decimal("2500000.00")
        assert (summary.invoices_created, summary.sent) == (1, 1)

        (message,) = mailoutbox
        assert message.to == ["ada@example.com"]
        assert message.subject.startswith("Rent reminder")
        assert "20 days from now" in message.body and "0123456789" in message.body
        assert invoice.number in message.body
        (name, content, mimetype) = message.attachments[0]
        assert name == f"{invoice.number}.pdf" and mimetype == "application/pdf"
        assert content.startswith(b"%PDF")

        log = Notification.objects.get()
        assert (log.kind, log.channel, log.status) == (Kind.BEFORE_30, "email", Status.SENT)
        assert log.recipient == "ada@example.com" and log.sent_at and log.invoice == invoice

    def test_running_again_sends_nothing_twice(self, lease, make_row, email_on, mailoutbox):
        rent_due_in(make_row, lease, 20)
        run_reminders(TODAY)
        again = run_reminders(TODAY)
        assert len(mailoutbox) == 1 and Notification.objects.count() == 1
        assert (again.sent, again.invoices_created) == (0, 0)

    def test_the_three_reminders_go_out_as_the_date_gets_closer(
        self, lease, make_row, email_on, mailoutbox
    ):
        make_row(lease, date(2026, 12, 31), "2500000")
        for today in (date(2026, 12, 1), date(2026, 12, 17), date(2026, 12, 24)):
            run_reminders(today)
        kinds = list(Notification.objects.order_by("id").values_list("kind", flat=True))
        assert kinds == [Kind.BEFORE_30, Kind.BEFORE_14, Kind.BEFORE_7]
        assert len(mailoutbox) == 3 and Invoice.objects.count() == 1

    def test_a_late_start_sends_only_the_reminder_that_applies_now(
        self, lease, make_row, email_on, mailoutbox
    ):
        rent_due_in(make_row, lease, 5)
        run_reminders(TODAY)
        assert list(Notification.objects.values_list("kind", flat=True)) == [Kind.BEFORE_7]
        assert len(mailoutbox) == 1

    def test_rent_not_due_for_over_30_days_is_left_alone(
        self, lease, make_row, email_on, mailoutbox
    ):
        rent_due_in(make_row, lease, 45)
        assert run_reminders(TODAY).as_dict() == dict.fromkeys(
            ("invoices_created", "sent", "failed", "not_sent", "errors"), 0
        )
        assert not mailoutbox and not Invoice.objects.exists()

    def test_part_paid_rent_is_chased_for_the_balance_only(
        self, lease, make_row, email_on, mailoutbox
    ):
        rent_due_in(make_row, lease, 6, paid="1000000")
        run_reminders(TODAY)
        assert "Paid so far: ₦1,000,000.00" in mailoutbox[0].body
        assert "Balance due: ₦1,500,000.00" in mailoutbox[0].body

    def test_paid_waived_and_ended_leases_are_not_chased(
        self, lease, lekki_unit, make_lease, make_row, email_on, mailoutbox
    ):
        rent_due_in(make_row, lease, 6, paid="2500000")
        waived = rent_due_in(make_row, lease, 7)
        waived.waived = True
        waived.save()
        ended = make_lease(
            lekki_unit.property.units.create(unit_label="Z9", current_rent=Decimal("1")),
            status="terminated",
            tenant=lease.tenant,
        )
        rent_due_in(make_row, ended, 6)
        assert run_reminders(TODAY).sent == 0
        assert not mailoutbox

    def test_a_recently_overdue_rent_gets_one_notice_and_old_arrears_none(
        self, lease, make_row, email_on, mailoutbox
    ):
        make_row(lease, TODAY - timedelta(days=3), "100")
        make_row(lease, TODAY - timedelta(days=40), "100")
        run_reminders(TODAY)
        run_reminders(TODAY + timedelta(days=1))
        assert len(mailoutbox) == 1
        assert mailoutbox[0].subject.startswith("Rent overdue")
        assert "3 days overdue" in mailoutbox[0].body

    def test_email_is_not_sent_until_it_is_set_up_and_then_catches_up(
        self, lease, make_row, settings, mailoutbox
    ):
        rent_due_in(make_row, lease, 20)
        summary = run_reminders(TODAY)
        assert not mailoutbox and summary.not_sent == 1 and summary.invoices_created == 1
        waiting = Notification.objects.get()
        assert waiting.status == Status.NOT_SENT and "not set up" in waiting.detail

        settings.EMAIL_ENABLED = True
        run_reminders(TODAY)
        waiting.refresh_from_db()
        assert waiting.status == Status.SENT and waiting.attempts == 2
        assert len(mailoutbox) == 1 and Notification.objects.count() == 1

    def test_a_failed_send_is_logged_and_tried_again_next_time(
        self, lease, make_row, email_on, mailoutbox, monkeypatch
    ):
        rent_due_in(make_row, lease, 20)

        def refuse(self, fail_silently=False):
            raise smtplib.SMTPAuthenticationError(535, b"bad credentials")

        monkeypatch.setattr(EmailMessage, "send", refuse)
        summary = run_reminders(TODAY)
        failed = Notification.objects.get()
        assert summary.failed == 1 and failed.status == Status.FAILED
        assert "SMTPAuthenticationError" in failed.detail

        monkeypatch.undo()
        run_reminders(TODAY)
        failed.refresh_from_db()
        assert failed.status == Status.SENT and len(mailoutbox) == 1

    def test_a_tenant_who_switched_emails_off_is_not_emailed_or_logged(
        self, lease, make_row, email_on, mailoutbox
    ):
        lease.tenant.email_reminders = False
        lease.tenant.save()
        rent_due_in(make_row, lease, 20)
        run_reminders(TODAY)
        assert not mailoutbox and not Notification.objects.exists()
        assert Invoice.objects.count() == 1  # the invoice still exists, it just is not emailed

    def test_a_tenant_without_an_email_address_is_logged_as_not_sent(
        self, make_tenant, lekki_unit, make_lease, make_row, email_on, mailoutbox
    ):
        lease = make_lease(lekki_unit, tenant=make_tenant("No Email"))
        rent_due_in(make_row, lease, 20)
        run_reminders(TODAY)
        log = Notification.objects.get()
        assert log.status == Status.NOT_SENT and "No email address" in log.detail
        assert not mailoutbox

    def test_one_bad_record_does_not_stop_the_others(
        self,
        lease,
        lekki_unit,
        make_lease,
        make_tenant,
        make_row,
        email_on,
        mailoutbox,
        monkeypatch,
    ):
        other = make_lease(
            lekki_unit.property.units.create(unit_label="B2", current_rent=Decimal("1")),
            tenant=make_tenant("Second Tenant", email="second@example.com"),
        )
        first = rent_due_in(make_row, lease, 20)
        rent_due_in(make_row, other, 21)
        real = Invoice.objects.create

        def explode(**kwargs):
            if kwargs["schedule"].pk == first.pk:
                raise RuntimeError("boom")
            return real(**kwargs)

        monkeypatch.setattr(Invoice.objects, "create", explode, raising=False)
        summary = run_reminders(TODAY)
        assert summary.errors == 1 and summary.sent == 1
        assert [m.to for m in mailoutbox] == [["second@example.com"]]


class TestWhatsAppReminders:
    @pytest.fixture
    def tenant(self, make_tenant):
        return make_tenant(
            "Ada Obi", email="ada@example.com", phone="08031234567", whatsapp_reminders=True
        )

    def test_it_stays_silent_while_switched_off(self, lease, make_row, email_on):
        rent_due_in(make_row, lease, 20)
        run_reminders(TODAY)
        assert not Notification.objects.filter(channel=Channel.WHATSAPP).exists()

    def test_it_sends_the_approved_template_with_the_rent_details(
        self, lease, make_row, email_on, whatsapp_api
    ):
        rent_due_in(make_row, lease, 20)
        run_reminders(TODAY)
        (call,) = whatsapp_api.calls
        invoice = Invoice.objects.get()
        assert call.url == "https://graph.facebook.com/v26.0/1234567890/messages"
        assert call.headers["Authorization"] == "Bearer tok-very-secret"
        body = call.json
        assert body["messaging_product"] == "whatsapp" and body["to"] == "2348031234567"
        assert body["type"] == "template"
        assert body["template"]["name"] == "rent_reminder"
        assert body["template"]["language"] == {"code": "en"}
        parameters = [p["text"] for p in body["template"]["components"][0]["parameters"]]
        assert parameters == [
            "Ada Obi",
            "₦2,500,000.00",
            "A1, Lekki Gardens",
            "30 Dec 2026",
            invoice.number,
        ]
        log = Notification.objects.get(channel=Channel.WHATSAPP)
        assert log.status == Status.SENT and log.provider_message_id == "wamid.ABC"
        assert log.recipient == "2348031234567"

    def test_overdue_rent_uses_the_overdue_template(self, lease, make_row, email_on, whatsapp_api):
        rent_due_in(make_row, lease, -2)
        run_reminders(TODAY)
        assert whatsapp_api.calls[0].json["template"]["name"] == "rent_overdue"

    def test_a_tenant_who_has_not_agreed_is_not_messaged(
        self, lease, make_row, email_on, whatsapp_api
    ):
        lease.tenant.whatsapp_reminders = False
        lease.tenant.save()
        rent_due_in(make_row, lease, 20)
        run_reminders(TODAY)
        assert not whatsapp_api.calls
        assert not Notification.objects.filter(channel=Channel.WHATSAPP).exists()

    def test_the_whatsapp_number_is_preferred_over_the_phone(self, lease, make_row, whatsapp_api):
        lease.tenant.whatsapp = "+234 802 000 1111"
        lease.tenant.save()
        rent_due_in(make_row, lease, 20)
        run_reminders(TODAY)
        assert whatsapp_api.calls[0].json["to"] == "2348020001111"

    def test_a_number_that_cannot_be_used_is_logged(self, lease, make_row, whatsapp_api):
        lease.tenant.phone = "1234567"
        lease.tenant.save()
        rent_due_in(make_row, lease, 20)
        run_reminders(TODAY)
        log = Notification.objects.get(channel=Channel.WHATSAPP)
        assert log.status == Status.NOT_SENT and "not valid" in log.detail
        assert not whatsapp_api.calls

    def test_a_refusal_is_logged_without_leaking_the_token_and_retried(
        self, lease, make_row, whatsapp_api
    ):
        whatsapp_api.reply = FakeResponse(
            400, {"error": {"message": "Template name does not exist in the translation"}}
        )
        rent_due_in(make_row, lease, 20)
        run_reminders(TODAY)
        log = Notification.objects.get(channel=Channel.WHATSAPP)
        assert log.status == Status.FAILED
        assert "Template name does not exist" in log.detail and "400" in log.detail
        assert "tok-very-secret" not in log.detail

        whatsapp_api.reply = FakeResponse(200, {"messages": [{"id": "wamid.2"}]})
        run_reminders(TODAY)
        log.refresh_from_db()
        assert log.status == Status.SENT and log.attempts == 2

    def test_a_network_problem_is_logged_as_failed(self, lease, make_row, whatsapp_api):
        whatsapp_api.reply = requests.ConnectTimeout("slow")
        rent_due_in(make_row, lease, 20)
        run_reminders(TODAY)
        log = Notification.objects.get(channel=Channel.WHATSAPP)
        assert log.status == Status.FAILED and "Could not reach WhatsApp" in log.detail

    def test_whatsapp_trouble_does_not_stop_the_email(
        self, lease, make_row, email_on, whatsapp_api, mailoutbox
    ):
        whatsapp_api.reply = FakeResponse(500, {})
        rent_due_in(make_row, lease, 20)
        summary = run_reminders(TODAY)
        assert len(mailoutbox) == 1 and summary.sent == 1 and summary.failed == 1


class TestNumbers:
    @pytest.mark.parametrize(
        ("typed", "expected"),
        [
            ("08031234567", "2348031234567"),
            ("0803 123 4567", "2348031234567"),
            ("+234 803 123 4567", "2348031234567"),
            ("2348031234567", "2348031234567"),
            ("8031234567", "2348031234567"),
            ("(0803) 123-4567", "2348031234567"),
            ("+44 7700 900123", "447700900123"),
            ("00234 803 123 4567", "2348031234567"),
            ("1234567", None),
            ("", None),
            ("+234 803 123", None),
            ("abc", None),
        ],
    )
    def test_normalise(self, typed, expected):
        assert whatsapp.normalise_number(typed) == expected


class TestSendingByHand:
    def test_each_send_is_logged_and_nothing_blocks_a_second_one(
        self, lease, make_row, email_on, mailoutbox
    ):
        invoice = Invoice.objects.create(schedule=rent_due_in(make_row, lease, 20), amount=1)
        first = send_invoice(invoice, Channel.EMAIL, today=TODAY)
        second = send_invoice(invoice, Channel.EMAIL, today=TODAY)
        assert first.status == second.status == Status.SENT and first.pk != second.pk
        assert len(mailoutbox) == 2 and mailoutbox[0].subject.startswith("Invoice O3-INV")
        assert first.manual and first.kind == Kind.INVOICE

    def test_a_refusal_is_logged_with_the_reason(self, lease, make_row, email_on):
        lease.tenant.email_reminders = False
        lease.tenant.save()
        invoice = Invoice.objects.create(schedule=rent_due_in(make_row, lease, 20), amount=1)
        row = send_invoice(invoice, Channel.EMAIL, today=TODAY)
        assert row.status == Status.NOT_SENT and "switched emails off" in row.detail

    def test_whatsapp_by_hand_explains_when_it_is_off(self, lease, make_row):
        invoice = Invoice.objects.create(schedule=rent_due_in(make_row, lease, 20), amount=1)
        row = send_invoice(invoice, Channel.WHATSAPP, today=TODAY)
        assert row.status == Status.NOT_SENT and "not switched on" in row.detail

    def test_the_admin_button_sends_and_reports(
        self, login, accountant, lease, make_row, email_on, mailoutbox
    ):
        invoice = Invoice.objects.create(schedule=rent_due_in(make_row, lease, 20), amount=1)
        response = login(accountant).post(
            reverse("admin:billing_invoice_changelist"),
            {"action": "send_by_email", "_selected_action": [invoice.pk]},
            follow=True,
        )
        assert len(mailoutbox) == 1
        assert "1 invoice(s) sent" in response.content.decode()

    def test_the_admin_button_explains_a_problem(
        self, login, accountant, lease, make_row, mailoutbox
    ):
        invoice = Invoice.objects.create(schedule=rent_due_in(make_row, lease, 20), amount=1)
        response = login(accountant).post(
            reverse("admin:billing_invoice_changelist"),
            {"action": "send_by_email", "_selected_action": [invoice.pk]},
            follow=True,
        )
        assert not mailoutbox and "Email is not set up yet" in response.content.decode()

    def test_a_viewer_cannot_send(self, login, viewer, lease, make_row, email_on, mailoutbox):
        invoice = Invoice.objects.create(schedule=rent_due_in(make_row, lease, 20), amount=1)
        login(viewer).post(
            reverse("admin:billing_invoice_changelist"),
            {"action": "send_by_email", "_selected_action": [invoice.pk]},
        )
        assert not mailoutbox and not Notification.objects.exists()


class TestMessageLog:
    @pytest.fixture
    def logged(self, lease, make_row, email_on):
        rent_due_in(make_row, lease, 20)
        run_reminders(TODAY)
        return Notification.objects.get()

    def test_admin_and_accountant_can_read_it(self, login, admin_user, accountant, logged):
        for user in (admin_user, accountant):
            response = login(user).get(reverse("admin:notifications_notification_changelist"))
            assert response.status_code == 200 and "ada@example.com" in response.content.decode()

    def test_nobody_can_add_or_edit_entries_by_hand(self, login, admin_user, logged):
        client = login(admin_user)
        assert client.get(reverse("admin:notifications_notification_add")).status_code == 403
        url = reverse("admin:notifications_notification_change", args=[logged.pk])
        assert client.get(url).status_code == 200  # read-only view
        assert client.post(url, {"status": "failed"}).status_code == 403
        logged.refresh_from_db()
        assert logged.status == Status.SENT

    def test_a_manager_sees_only_their_own_properties(
        self, login, manager, logged, ikoyi_unit, make_lease, make_tenant, make_row, email_on
    ):
        other_lease = make_lease(ikoyi_unit, tenant=make_tenant("Other Person", email="o@x.com"))
        rent_due_in(make_row, other_lease, 20)
        run_reminders(TODAY)
        body = (
            login(manager)
            .get(reverse("admin:notifications_notification_changelist"))
            .content.decode()
        )
        assert "ada@example.com" in body and "o@x.com" not in body

    def test_a_lease_whose_rent_was_invoiced_cannot_be_deleted_by_accident(self, logged):
        from django.db.models import ProtectedError

        with pytest.raises(ProtectedError):
            logged.schedule.lease.delete()


class TestSchedulingAndSetup:
    def test_the_command_runs_the_reminders(self, lease, make_row, email_on, mailoutbox, capsys):
        rent_due_in(make_row, lease, 20)
        call_command("send_reminders", "--date", TODAY.isoformat())
        assert "1 message(s) sent" in capsys.readouterr().out and len(mailoutbox) == 1

    def test_the_command_rejects_a_bad_date(self):
        with pytest.raises(CommandError, match="YYYY-MM-DD"):
            call_command("send_reminders", "--date", "10/12/2026")

    def test_the_daily_job_is_registered_and_scheduled(self, settings):
        from apps.notifications.tasks import send_due_reminders
        from config.celery import app

        assert send_due_reminders.name in app.tasks
        scheduled = settings.CELERY_BEAT_SCHEDULE["send-rent-reminders"]
        assert scheduled["task"] == send_due_reminders.name
        assert send_due_reminders.run() == {
            "invoices_created": 0,
            "sent": 0,
            "failed": 0,
            "not_sent": 0,
            "errors": 0,
        }

    def test_the_tenant_form_has_the_consent_boxes(self, login, admin_user):
        body = login(admin_user).get(reverse("admin:tenants_tenant_add")).content.decode().lower()
        assert "send invoices and reminders by email" in body
        assert "send invoices and reminders by whatsapp" in body

    def test_whatsapp_is_off_by_default_for_a_new_tenant_and_email_on(self, make_tenant):
        tenant = make_tenant()
        assert tenant.email_reminders is True and tenant.whatsapp_reminders is False

    def test_payments_do_not_need_an_invoice(self, lease, make_row):
        row = rent_due_in(make_row, lease, 20)
        Payment.objects.create(schedule=row, amount=Decimal("100"), method=PaymentMethod.CASH)
        assert not Invoice.objects.exists()
