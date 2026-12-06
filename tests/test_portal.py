"""The tenant portal: a separate login that only ever shows a tenant their own records."""

import re
from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.core import mail
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Role
from apps.audit.models import AuditLog
from apps.billing.models import Invoice, Payment, PaymentMethod
from apps.letters.models import IncreaseNotice, NoticeStatus
from apps.maintenance.models import MaintenanceRequest
from apps.portal import auth
from apps.portal.models import MAX_FAILED_LOGINS, PortalAccount
from apps.portal.service import CannotInvite, invite, request_reset, switch_off
from apps.tenants.models import RentSchedule

pytestmark = pytest.mark.django_db

GOOD_PASSWORD = "Mango-River-Drum-42"


@pytest.fixture
def email_on(settings):
    settings.EMAIL_ENABLED = True
    settings.EMAIL_HOST_USER = "o3@example.com"
    settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
    settings.SITE_URL = "https://portal.o3.test"


@pytest.fixture
def ada(make_tenant):
    return make_tenant("Ada Obi", email="ada@example.com")


@pytest.fixture
def bola(make_tenant):
    return make_tenant("Bola Ade", email="bola@example.com", phone="08039999999")


@pytest.fixture
def ada_lease(lekki_unit, make_lease, ada):
    return make_lease(lekki_unit, tenant=ada)


def activate(tenant, password=GOOD_PASSWORD):
    """An account that has already chosen a password."""
    account, _link, _outcome = invite(tenant)
    account.set_password(password)
    account.clear_token()
    account.save()
    return account


def sign_in(account, password=GOOD_PASSWORD) -> Client:
    client = Client()
    response = client.post(reverse("portal:login"), {"email": account.email, "password": password})
    assert response.status_code == 302, "sign-in should have worked"
    return client


def token_from(link: str) -> str:
    return link.rstrip("/").rsplit("/", 1)[1]


@pytest.fixture
def ada_client(ada, ada_lease):
    return sign_in(activate(ada))


class TestInviting:
    def test_invite_makes_a_login_and_emails_a_link(self, ada, email_on):
        account, link, outcome = invite(ada)
        assert outcome.ok
        assert account.email == "ada@example.com" and not account.has_password
        assert account.state == "Invited"
        assert len(mail.outbox) == 1
        assert mail.outbox[0].to == ["ada@example.com"]
        assert link in mail.outbox[0].body and link.startswith(
            "https://portal.o3.test/portal/link/"
        )

    def test_without_email_set_up_staff_still_get_the_link(self, ada, settings):
        settings.EMAIL_ENABLED = False
        _account, link, outcome = invite(ada)
        assert not outcome.ok and "not set up" in outcome.detail
        assert "/portal/link/" in link

    def test_a_tenant_with_no_email_cannot_be_invited(self, make_tenant):
        with pytest.raises(CannotInvite, match="no email"):
            invite(make_tenant("No Email"))

    def test_two_tenants_cannot_share_one_login_email(self, ada, bola):
        invite(ada)
        bola.email = "ADA@example.com"
        bola.save()
        with pytest.raises(CannotInvite, match="already used"):
            invite(bola)

    def test_the_link_is_stored_only_as_a_hash(self, ada):
        account, link, _ = invite(ada)
        account.refresh_from_db()
        assert token_from(link) not in account.token_hash
        assert account.token_is_valid(token_from(link))

    def test_choosing_a_password_works_once(self, ada):
        account, link, _ = invite(ada)
        client = Client()
        page = client.get(link)
        assert page.status_code == 200 and b"Choose your password" in page.content
        response = client.post(link, {"password1": GOOD_PASSWORD, "password2": GOOD_PASSWORD})
        assert response.status_code == 302
        account.refresh_from_db()
        assert account.has_password and account.check_password(GOOD_PASSWORD)
        assert client.get(link).status_code == 410  # used up
        assert account.state == "Active"

    def test_weak_or_mismatched_passwords_are_refused(self, ada):
        account, link, _ = invite(ada)
        client = Client()
        for first, second in [
            ("short1", "short1"),
            ("ada@example.com", "ada@example.com"),
            ("12345678901234", "12345678901234"),
            (GOOD_PASSWORD, "other"),
        ]:
            response = client.post(link, {"password1": first, "password2": second})
            assert response.status_code == 200
            account.refresh_from_db()
            assert not account.has_password

    def test_an_expired_link_does_nothing(self, ada):
        account, link, _ = invite(ada)
        PortalAccount.objects.filter(pk=account.pk).update(
            token_expires=timezone.now() - timedelta(minutes=1)
        )
        assert Client().get(link).status_code == 410

    def test_a_guessed_token_does_nothing(self, ada):
        account, _link, _ = invite(ada)
        url = reverse("portal:use-link", args=[account.pk, "x" * 43])
        assert Client().get(url).status_code == 410

    def test_a_switched_off_login_cannot_use_its_link(self, ada):
        _account, link, _ = invite(ada)
        assert switch_off(ada)
        assert Client().get(link).status_code == 410


class TestSigningIn:
    def test_good_login_reaches_the_home_page(self, ada, ada_lease):
        client = sign_in(activate(ada))
        page = client.get(reverse("portal:home"))
        assert page.status_code == 200 and b"Ada Obi" in page.content

    def test_pages_need_a_login(self):
        for name in ("home", "rent", "payments", "lease", "faults", "fault-new"):
            response = Client().get(reverse(f"portal:{name}"))
            assert response.status_code == 302 and response["Location"] == reverse("portal:login")

    def test_wrong_password_and_unknown_email_look_the_same(self, ada):
        activate(ada)
        client = Client()
        wrong = client.post(
            reverse("portal:login"), {"email": "ada@example.com", "password": "nope"}
        )
        unknown = client.post(
            reverse("portal:login"), {"email": "who@example.com", "password": "nope"}
        )
        assert wrong.status_code == unknown.status_code == 200
        assert b"do not match" in wrong.content and b"do not match" in unknown.content

    def test_email_is_not_case_sensitive(self, ada):
        activate(ada)
        response = Client().post(
            reverse("portal:login"), {"email": " ADA@Example.com ", "password": GOOD_PASSWORD}
        )
        assert response.status_code == 302

    def test_repeated_wrong_passwords_lock_the_account_for_a_while(self, ada):
        account = activate(ada)
        client = Client()
        for _ in range(MAX_FAILED_LOGINS):
            client.post(reverse("portal:login"), {"email": account.email, "password": "wrong"})
        account.refresh_from_db()
        assert account.is_locked
        # Even the right password is refused while locked.
        response = client.post(
            reverse("portal:login"), {"email": account.email, "password": GOOD_PASSWORD}
        )
        assert response.status_code == 200
        PortalAccount.objects.filter(pk=account.pk).update(
            locked_until=timezone.now() - timedelta(seconds=1)
        )
        assert sign_in(account)

    def test_a_pending_invitation_cannot_sign_in(self, ada):
        account, _link, _ = invite(ada)
        response = Client().post(
            reverse("portal:login"), {"email": account.email, "password": "anything-at-all"}
        )
        assert response.status_code == 200

    def test_switching_off_ends_a_session_that_is_already_open(self, ada, ada_lease):
        account = activate(ada)
        client = sign_in(account)
        assert client.get(reverse("portal:home")).status_code == 200
        switch_off(ada)
        assert client.get(reverse("portal:home")).status_code == 302
        assert (
            Client()
            .post(reverse("portal:login"), {"email": account.email, "password": GOOD_PASSWORD})
            .status_code
            == 200
        )

    def test_idle_sessions_end(self, ada_client):
        session = ada_client.session
        session[auth.SEEN_KEY] = session[auth.SEEN_KEY] - auth.IDLE_SECONDS - 5
        session.save()
        assert ada_client.get(reverse("portal:home")).status_code == 302

    def test_sessions_do_not_last_longer_than_the_daily_limit(self, ada_client):
        session = ada_client.session
        session[auth.STARTED_KEY] = session[auth.STARTED_KEY] - auth.MAX_SECONDS - 5
        session.save()
        assert ada_client.get(reverse("portal:home")).status_code == 302

    def test_signing_out_needs_post_and_keeps_a_staff_session(self, ada_client, admin_user):
        ada_client.force_login(admin_user)  # a staff member on the same browser
        assert ada_client.get(reverse("portal:logout")).status_code == 405
        ada_client.post(reverse("portal:logout"))
        assert ada_client.get(reverse("portal:home")).status_code == 302
        assert ada_client.get("/admin/").status_code == 200  # staff still signed in

    def test_pages_are_never_cached(self, ada_client):
        response = ada_client.get(reverse("portal:home"))
        assert "no-store" in response["Cache-Control"]

    def test_a_tenant_cannot_get_into_the_admin(self, ada_client):
        response = ada_client.get("/admin/")
        assert response.status_code == 302 and "/admin/login/" in response["Location"]
        assert ada_client.get(reverse("rent-dashboard")).status_code == 302
        assert ada_client.get(reverse("reports")).status_code == 302

    def test_staff_login_is_not_a_portal_login(self, admin_user):
        client = Client()
        client.force_login(admin_user)
        assert client.get(reverse("portal:home")).status_code == 302


class TestForgottenPassword:
    def test_known_address_gets_a_link(self, ada, email_on):
        activate(ada)
        mail.outbox.clear()
        response = Client().post(reverse("portal:forgot"), {"email": "ada@example.com"})
        assert b"we have sent it" in response.content
        assert len(mail.outbox) == 1
        link = re.search(r"https://\S+/portal/link/\S+", mail.outbox[0].body).group(0)
        assert Client().get(link).status_code == 200

    def test_unknown_address_gets_the_same_answer_and_no_email(self, email_on):
        response = Client().post(reverse("portal:forgot"), {"email": "nobody@example.com"})
        assert b"we have sent it" in response.content
        assert mail.outbox == []

    def test_links_cannot_be_requested_over_and_over(self, ada, email_on):
        activate(ada)
        mail.outbox.clear()
        for _ in range(3):
            Client().post(reverse("portal:forgot"), {"email": "ada@example.com"})
        assert len(mail.outbox) == 1

    def test_switched_off_accounts_get_nothing(self, ada, email_on):
        activate(ada)
        switch_off(ada)
        mail.outbox.clear()
        request_reset("ada@example.com")
        assert mail.outbox == []

    def test_a_reset_unlocks_the_account(self, ada, email_on):
        account = activate(ada)
        PortalAccount.objects.filter(pk=account.pk).update(
            locked_until=timezone.now() + timedelta(minutes=9)
        )
        mail.outbox.clear()
        request_reset(ada.email)
        link = re.search(r"https://\S+/portal/link/\S+", mail.outbox[0].body).group(0)
        Client().post(
            link, {"password1": "Another-Good-Pass-77", "password2": "Another-Good-Pass-77"}
        )
        account.refresh_from_db()
        assert not account.is_locked


class TestSeesOnlyOwnRecords:
    @pytest.fixture
    def setup(self, ada, bola, ada_lease, ikoyi_unit, make_lease, make_row):
        bola_lease = make_lease(ikoyi_unit, tenant=bola, rent_amount=Decimal("4000000"))
        # Leases make their own rent schedule; start from a clean slate so the numbers are exact.
        RentSchedule.objects.all().delete()
        due = date.today() - timedelta(days=10)
        ada_row = make_row(ada_lease, due, "2500000", paid="1000000")
        bola_row = make_row(bola_lease, due, "4000000")
        ada_invoice = Invoice.objects.create(schedule=ada_row, amount=Decimal("2500000"))
        bola_invoice = Invoice.objects.create(schedule=bola_row, amount=Decimal("4000000"))
        return {
            "ada_row": ada_row,
            "bola_row": bola_row,
            "ada_invoice": ada_invoice,
            "bola_invoice": bola_invoice,
            "ada_lease": ada_lease,
            "bola_lease": bola_lease,
            "ada_payment": ada_row.payments.get(),
        }

    def test_rent_page_shows_own_invoice_and_balance_only(self, setup, ada_client):
        page = ada_client.get(reverse("portal:rent")).content.decode()
        assert setup["ada_invoice"].number in page
        assert setup["bola_invoice"].number not in page
        assert "1,500,000.00" in page  # the balance after the part payment
        assert "4,000,000.00" not in page
        assert "Overdue" in page

    def test_home_summary_numbers(self, setup, ada_client):
        page = ada_client.get(reverse("portal:home")).content.decode()
        assert "₦1,500,000.00" in page  # overdue
        assert "₦4,000,000.00" not in page

    def test_invoice_pdf_own_yes_other_no(self, setup, ada_client):
        own = ada_client.get(reverse("portal:invoice-pdf", args=[setup["ada_invoice"].pk]))
        assert own.status_code == 200 and own.content.startswith(b"%PDF")
        other = ada_client.get(reverse("portal:invoice-pdf", args=[setup["bola_invoice"].pk]))
        assert other.status_code == 404

    def test_void_invoices_are_hidden(self, setup, ada_client):
        Invoice.objects.filter(pk=setup["ada_invoice"].pk).update(is_void=True)
        page = ada_client.get(reverse("portal:rent")).content.decode()
        assert setup["ada_invoice"].number not in page
        response = ada_client.get(reverse("portal:invoice-pdf", args=[setup["ada_invoice"].pk]))
        assert response.status_code == 404

    def test_receipts_own_yes_other_no(self, setup, ada_client, bola):
        bola_payment = Payment.objects.create(
            schedule=setup["bola_row"], amount=Decimal("500000"), method=PaymentMethod.CASH
        )
        own = ada_client.get(reverse("portal:receipt-pdf", args=[setup["ada_payment"].pk]))
        assert own.status_code == 200
        assert b"".join(own.streaming_content).startswith(b"%PDF")
        other = ada_client.get(reverse("portal:receipt-pdf", args=[bola_payment.pk]))
        assert other.status_code == 404

    def test_payments_page_lists_only_own_payments(self, setup, ada_client):
        Payment.objects.create(
            schedule=setup["bola_row"], amount=Decimal("123456"), method=PaymentMethod.CASH
        )
        page = ada_client.get(reverse("portal:payments")).content.decode()
        assert setup["ada_payment"].receipt_number in page
        assert "123,456.00" not in page and "1,000,000.00" in page

    def test_opening_balances_have_no_receipt(self, setup, ada_client):
        opening = Payment.objects.create(
            schedule=setup["ada_row"], amount=Decimal("100000"), method=PaymentMethod.OPENING
        )
        assert opening.receipt_number is None
        assert ada_client.get(reverse("portal:receipt-pdf", args=[opening.pk])).status_code == 404
        assert ada_client.get(reverse("portal:payments")).status_code == 200

    def test_agreement_download_own_only(self, setup, ada_client, settings):
        from django.core.files.base import ContentFile

        setup["ada_lease"].agreement_file.save("a.pdf", ContentFile(b"%PDF-1.4 ada"))
        setup["bola_lease"].agreement_file.save("b.pdf", ContentFile(b"%PDF-1.4 bola"))
        own = ada_client.get(reverse("portal:agreement", args=[setup["ada_lease"].pk]))
        assert own.status_code == 200 and b"".join(own.streaming_content) == b"%PDF-1.4 ada"
        assert (
            ada_client.get(reverse("portal:agreement", args=[setup["bola_lease"].pk])).status_code
            == 404
        )

    def test_missing_agreement_is_a_404(self, setup, ada_client):
        url = reverse("portal:agreement", args=[setup["ada_lease"].pk])
        assert ada_client.get(url).status_code == 404

    def test_lease_page_shows_own_lease(self, setup, ada_client):
        page = ada_client.get(reverse("portal:lease")).content.decode()
        assert "A1" in page and "Lekki Gardens" in page
        assert "Ikoyi Court" not in page and "B1" not in page

    def test_only_issued_letters_are_visible(self, setup, ada_client):
        def letter(lease, status):
            return IncreaseNotice.objects.create(
                lease=lease,
                issued_on=date.today(),
                new_rent=Decimal("3000000"),
                effective_date=date.today() + timedelta(days=200),
                status=status,
            )

        issued = letter(setup["ada_lease"], NoticeStatus.ISSUED)
        draft = letter(setup["ada_lease"], NoticeStatus.DRAFT)
        withdrawn = letter(setup["ada_lease"], NoticeStatus.WITHDRAWN)
        others = letter(setup["bola_lease"], NoticeStatus.ISSUED)
        assert ada_client.get(reverse("portal:notice-pdf", args=[issued.pk])).status_code == 200
        for hidden in (draft, withdrawn, others):
            assert ada_client.get(reverse("portal:notice-pdf", args=[hidden.pk])).status_code == 404
        page = ada_client.get(reverse("portal:lease")).content.decode()
        assert page.count("Open letter") == 1

    def test_waived_rent_is_not_counted_as_owing(self, setup, ada_client):
        setup["ada_row"].waived = True
        setup["ada_row"].save()
        page = ada_client.get(reverse("portal:home")).content.decode()
        assert "Nothing overdue" in page


class TestReportingProblems:
    def test_a_tenant_can_report_a_fault(self, ada_client, ada, ada_lease, lekki):
        page = ada_client.get(reverse("portal:fault-new"))
        assert page.status_code == 200
        response = ada_client.post(
            reverse("portal:fault-new"),
            {
                "lease": ada_lease.pk,
                "kind": "plumbing",
                "title": "Tap leaking",
                "description": "Kitchen",
            },
        )
        assert response.status_code == 302
        fault = MaintenanceRequest.objects.get()
        assert fault.property == lekki and fault.unit == ada_lease.unit
        assert fault.reported_by_tenant == ada and "tenant portal" in fault.reported_by
        assert fault.status == "open" and fault.priority == "normal" and fault.cost is None
        assert b"Tap leaking" in ada_client.get(reverse("portal:faults")).content

    def test_cannot_report_against_someone_elses_flat(
        self, ada_client, bola, ikoyi_unit, make_lease
    ):
        other = make_lease(ikoyi_unit, tenant=bola)
        response = ada_client.post(
            reverse("portal:fault-new"), {"lease": other.pk, "kind": "other", "title": "Hack"}
        )
        assert response.status_code == 200 and not MaintenanceRequest.objects.exists()

    def test_tenants_only_see_their_own_reports(
        self, ada_client, bola, ikoyi_unit, ikoyi, make_lease
    ):
        make_lease(ikoyi_unit, tenant=bola)
        MaintenanceRequest.objects.create(
            property=ikoyi, unit=ikoyi_unit, title="Bola's gate", reported_by_tenant=bola
        )
        MaintenanceRequest.objects.create(property=ikoyi, title="Staff-found fault")
        page = ada_client.get(reverse("portal:faults")).content.decode()
        assert "Bola's gate" not in page and "Staff-found fault" not in page

    def test_daily_limit(self, ada_client, ada_lease):
        url = reverse("portal:fault-new")
        for n in range(5):
            data = {"lease": ada_lease.pk, "kind": "other", "title": f"Problem {n}"}
            assert ada_client.post(url, data).status_code == 302
        response = ada_client.post(
            url, {"lease": ada_lease.pk, "kind": "other", "title": "One more"}
        )
        assert response.status_code == 200
        assert MaintenanceRequest.objects.count() == 5

    def test_input_is_escaped_in_the_staff_view(self, ada_client, ada_lease):
        ada_client.post(
            reverse("portal:fault-new"),
            {"lease": ada_lease.pk, "kind": "other", "title": "<script>alert(1)</script>"},
        )
        assert b"<script>alert(1)" not in ada_client.get(reverse("portal:faults")).content

    def test_no_active_lease_means_no_reporting(self, ada, ada_lease):
        ada_lease.status = "terminated"
        ada_lease.save()
        client = sign_in(activate(ada))
        page = client.get(reverse("portal:fault-new"))
        assert page.status_code == 200 and b"active lease" in page.content


class TestStaffSide:
    def action(self, client, tenant, name="invite_to_portal"):
        return client.post(
            reverse("admin:tenants_tenant_changelist"),
            {"action": name, "_selected_action": [tenant.pk]},
            follow=True,
        )

    def test_admin_can_invite_and_the_log_records_it(self, admin_user, login, ada, email_on):
        response = self.action(login(admin_user), ada)
        assert "Invitation emailed" in response.content.decode()
        assert PortalAccount.objects.get().created_by == admin_user
        assert len(mail.outbox) == 1
        entry = AuditLog.objects.get(model="portal.portalaccount", action="create")
        assert entry.user == admin_user

    def test_without_email_set_up_the_admin_is_shown_the_link(
        self, admin_user, login, ada, settings
    ):
        settings.EMAIL_ENABLED = False
        text = self.action(login(admin_user), ada).content.decode()
        assert "Give them this link yourself" in text and "/portal/link/" in text

    def test_audit_log_never_holds_passwords_or_tokens(self, admin_user, ada):
        account = activate(ada)
        dump = str(list(AuditLog.objects.filter(model="portal.portalaccount").values("changes")))
        assert GOOD_PASSWORD not in dump and account.password not in dump
        assert "token" not in dump

    def test_property_manager_can_only_invite_their_own_tenants(
        self, manager, login, ada, ada_lease, bola, ikoyi_unit, make_lease, email_on
    ):
        make_lease(ikoyi_unit, tenant=bola)
        client = login(manager)
        self.action(client, bola)  # not theirs: the action never sees this tenant
        assert not PortalAccount.objects.filter(tenant=bola).exists()
        self.action(client, ada)
        assert PortalAccount.objects.filter(tenant=ada).exists()

    def test_accountant_and_viewer_cannot_invite(self, accountant, viewer, login, ada):
        for user in (accountant, viewer):
            self.action(login(user), ada)
        assert not PortalAccount.objects.exists()

    def test_switch_off_from_the_admin(self, admin_user, login, ada, ada_lease):
        account = activate(ada)
        client = sign_in(account)
        self.action(login(admin_user), ada, "switch_off_portal")
        account.refresh_from_db()
        assert not account.is_active
        assert client.get(reverse("portal:home")).status_code == 302

    def test_tenant_list_shows_portal_state(self, admin_user, login, ada, bola):
        activate(ada)
        page = login(admin_user).get(reverse("admin:tenants_tenant_changelist")).content.decode()
        assert "Active" in page and "Not invited" in page

    def test_property_manager_role_is_not_given_to_tenants(self, ada):
        """Portal accounts are not users, so no role can ever apply to them."""
        account = activate(ada)
        assert not hasattr(account, "role") and not hasattr(account, "is_staff")
        assert Role.VIEWER  # roles exist only for staff
