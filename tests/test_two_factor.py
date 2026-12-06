import time

import pyotp
import pytest
from django.core.management import call_command
from django.test import Client
from django.urls import reverse

from apps.accounts import twofactor
from apps.accounts.models import Role, TwoFactor
from apps.audit.models import AuditLog

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _on(settings):
    settings.TWO_FACTOR_ENABLED = True


def now_code(device, ahead=0):
    return pyotp.TOTP(device.secret).at(time.time() + 30 * ahead)


def set_up(user, client=None):
    """Give the user a confirmed authenticator, and return (device, recovery codes)."""
    device = twofactor.start_setup(user)
    codes = twofactor.confirm_setup(device, now_code(device))
    device.refresh_from_db()
    return device, codes


class TestWhoNeedsIt:
    def test_admin_and_accountant_need_it(self, admin_user, accountant):
        assert twofactor.is_required(admin_user)
        assert twofactor.is_required(accountant)

    def test_manager_and_viewer_do_not(self, manager, viewer):
        assert not twofactor.is_required(manager)
        assert not twofactor.is_required(viewer)

    def test_can_be_switched_off(self, admin_user, settings):
        settings.TWO_FACTOR_ENABLED = False
        assert not twofactor.is_required(admin_user)


class TestGate:
    def test_password_alone_does_not_open_the_admin(self, admin_user, login):
        response = login(admin_user).get("/admin/")
        assert response.status_code == 302
        assert response.url.startswith(reverse("two-factor"))

    def test_other_pages_are_blocked_too(self, accountant, login):
        client = login(accountant)
        for url in ["/dashboard/", "/reports/", "/admin/tenants/tenant/"]:
            assert client.get(url).url.startswith(reverse("two-factor"))

    def test_post_is_blocked_too(self, admin_user, login):
        response = login(admin_user).post("/admin/tenants/tenant/add/", {})
        assert response.status_code == 302
        assert response.url == reverse("two-factor")

    def test_manager_goes_straight_in(self, manager, login):
        assert login(manager).get("/admin/").status_code == 200

    def test_logout_stays_reachable(self, admin_user, login):
        response = login(admin_user).post("/admin/logout/")
        assert response.status_code in (200, 302)
        assert (
            not response.url.startswith(reverse("two-factor"))
            if response.status_code == 302
            else True
        )

    def test_portal_is_not_affected(self, client):
        assert client.get("/portal/login/").status_code == 200


class TestFirstTimeSetup:
    def test_first_visit_goes_to_setup(self, admin_user, login):
        response = login(admin_user).get(reverse("two-factor"))
        assert response.status_code == 302
        assert response.url.startswith(reverse("two-factor-setup"))

    def test_setup_page_shows_qr_and_key(self, admin_user, login):
        response = login(admin_user).get(reverse("two-factor-setup"))
        body = response.content.decode()
        assert response.status_code == 200
        assert "<svg" in body
        device = TwoFactor.objects.get(user=admin_user)
        assert twofactor.spaced(device.secret) in body
        assert "private" in response["Cache-Control"] or "no-store" in response["Cache-Control"]

    def test_refreshing_keeps_the_same_secret(self, admin_user, login):
        client = login(admin_user)
        client.get(reverse("two-factor-setup"))
        first = TwoFactor.objects.get(user=admin_user).secret
        client.get(reverse("two-factor-setup"))
        assert TwoFactor.objects.get(user=admin_user).secret == first

    def test_wrong_code_does_not_turn_it_on(self, admin_user, login):
        client = login(admin_user)
        client.get(reverse("two-factor-setup"))
        client.post(reverse("two-factor-setup"), {"code": "000000"})
        assert not twofactor.has_confirmed_device(admin_user)
        assert client.get("/admin/").status_code == 302

    def test_right_code_turns_it_on_and_shows_recovery_codes(self, admin_user, login):
        client = login(admin_user)
        client.get(reverse("two-factor-setup"))
        device = TwoFactor.objects.get(user=admin_user)
        response = client.post(reverse("two-factor-setup"), {"code": now_code(device)})
        assert response.status_code == 200
        assert response.content.decode().count("-") >= 10  # ten codes like abcde-fghjk
        assert twofactor.has_confirmed_device(admin_user)
        assert len(TwoFactor.objects.get(user=admin_user).recovery_hashes) == 10
        assert client.get("/admin/").status_code == 200

    def test_recovery_codes_are_stored_only_as_hashes(self, admin_user):
        device, codes = set_up(admin_user)
        assert codes[0] not in str(device.recovery_hashes)

    def test_setup_cannot_replace_an_existing_device(self, admin_user, login):
        device, _ = set_up(admin_user)
        client = login(admin_user)
        response = client.get(reverse("two-factor-setup"))
        assert response.status_code == 302
        assert response.url.startswith(reverse("two-factor"))
        device.refresh_from_db()
        assert TwoFactor.objects.get(user=admin_user).secret == device.secret

    def test_manager_cannot_use_setup(self, manager, login):
        assert login(manager).get(reverse("two-factor-setup")).status_code == 404


class TestSigningIn:
    def test_right_code_opens_the_admin(self, admin_user, login):
        device, _ = set_up(admin_user)
        client = login(admin_user)
        response = client.post(reverse("two-factor"), {"code": now_code(device, ahead=1)})
        assert response.status_code == 302
        assert client.get("/admin/").status_code == 200

    def test_goes_back_to_the_page_they_wanted(self, admin_user, login):
        device, _ = set_up(admin_user)
        client = login(admin_user)
        wanted = client.get("/reports/")
        response = client.post(wanted.url, {"code": now_code(device, ahead=1)})
        assert response.url == "/reports/"

    def test_cannot_be_sent_to_another_site(self, admin_user, login):
        device, _ = set_up(admin_user)
        client = login(admin_user)
        response = client.post(
            reverse("two-factor"),
            {"code": now_code(device, ahead=1), "next": "https://evil.example/steal"},
        )
        assert response.url == reverse("admin:index")

    def test_wrong_code_is_refused(self, admin_user, login):
        set_up(admin_user)
        client = login(admin_user)
        response = client.post(reverse("two-factor"), {"code": "123456"})
        assert response.status_code == 200
        assert "not right" in response.content.decode()
        assert client.get("/admin/").status_code == 302

    def test_a_code_works_only_once(self, admin_user, login):
        device, _ = set_up(admin_user)  # setup already used the code for this moment
        client = login(admin_user)
        client.post(reverse("two-factor"), {"code": now_code(device)})
        assert client.get("/admin/").status_code == 302
        code = now_code(device, ahead=1)
        client.post(reverse("two-factor"), {"code": code})
        assert client.get("/admin/").status_code == 200
        other = login(admin_user)  # a second sign-in tries the same, already used, code
        other.post(reverse("two-factor"), {"code": code})
        assert other.get("/admin/").status_code == 302

    def test_each_new_sign_in_asks_again(self, admin_user, login):
        device, _ = set_up(admin_user)
        client = login(admin_user)
        client.post(reverse("two-factor"), {"code": now_code(device, ahead=1)})
        assert client.get("/admin/").status_code == 200
        client.force_login(admin_user)
        assert client.get("/admin/").status_code == 302

    def test_verification_belongs_to_one_person(self, admin_user, accountant, login):
        device, _ = set_up(admin_user)
        client = login(admin_user)
        client.post(reverse("two-factor"), {"code": now_code(device, ahead=1)})
        client.force_login(accountant)  # someone else signs in on the same browser
        assert client.get("/admin/").status_code == 302

    def test_five_wrong_codes_lock_it(self, admin_user, login):
        device, _ = set_up(admin_user)
        client = login(admin_user)
        for _ in range(5):
            client.post(reverse("two-factor"), {"code": "111111"})
        response = client.post(reverse("two-factor"), {"code": now_code(device, ahead=1)})
        assert "wait ten minutes" in response.content.decode()
        assert client.get("/admin/").status_code == 302


class TestRecoveryCodes:
    def test_recovery_code_signs_in_once(self, admin_user, login):
        _, codes = set_up(admin_user)
        client = login(admin_user)
        client.post(reverse("two-factor"), {"code": codes[0]})
        assert client.get("/admin/").status_code == 200
        again = login(admin_user)
        again.post(reverse("two-factor"), {"code": codes[0]})
        assert again.get("/admin/").status_code == 302

    def test_spaces_and_capitals_are_forgiven(self, admin_user, login):
        _, codes = set_up(admin_user)
        client = login(admin_user)
        client.post(reverse("two-factor"), {"code": " " + codes[1].upper() + " "})
        assert client.get("/admin/").status_code == 200

    def test_empty_or_junk_is_refused(self, admin_user):
        device, _ = set_up(admin_user)
        assert not twofactor.check_code(device, "")
        assert not twofactor.check_code(device, "----")

    def test_new_codes_replace_the_old(self, admin_user, login):
        device, codes = set_up(admin_user)
        client = login(admin_user)
        client.post(reverse("two-factor"), {"code": codes[0]})
        response = client.post(reverse("two-factor-manage"), {"code": codes[1]})
        assert response.status_code == 200
        device.refresh_from_db()
        assert len(device.recovery_hashes) == 10
        assert not twofactor.check_code(device, codes[2])  # an old one no longer works

    def test_new_codes_need_a_valid_code(self, admin_user, login):
        device, codes = set_up(admin_user)
        client = login(admin_user)
        client.post(reverse("two-factor"), {"code": codes[0]})
        response = client.post(reverse("two-factor-manage"), {"code": "000000"})
        assert "not right" in response.content.decode()
        device.refresh_from_db()
        assert len(device.recovery_hashes) == 9


class TestReset:
    def _client_for(self, user, login):
        device, codes = set_up(user)
        client = login(user)
        client.post(reverse("two-factor"), {"code": codes[0]})
        return client

    def test_admin_can_reset_someone(self, admin_user, accountant, login):
        set_up(accountant)
        client = self._client_for(admin_user, login)
        response = client.post(
            "/admin/accounts/user/",
            {"action": "reset_two_factor", "_selected_action": [accountant.pk]},
            follow=True,
        )
        assert response.status_code == 200
        assert not TwoFactor.objects.filter(user=accountant).exists()
        entry = AuditLog.objects.filter(model="accounts.user", object_id=str(accountant.pk)).first()
        assert entry.changes["two_factor"]["new"] == "reset"
        assert entry.user_repr == admin_user.get_username()

    def test_accountant_cannot_reset(self, admin_user, accountant, login):
        set_up(admin_user)
        client = self._client_for(accountant, login)
        response = client.post(
            "/admin/accounts/user/",
            {"action": "reset_two_factor", "_selected_action": [admin_user.pk]},
        )
        assert response.status_code == 403  # an Accountant cannot even open the user list
        assert TwoFactor.objects.filter(user=admin_user).exists()

    def test_reset_user_must_set_up_again(self, admin_user, login):
        set_up(admin_user)
        twofactor.reset(admin_user)
        client = Client()
        client.force_login(admin_user)
        response = client.get(reverse("two-factor"))
        assert response.url.startswith(reverse("two-factor-setup"))

    def test_command_resets(self, admin_user, capsys):
        set_up(admin_user)
        call_command("reset_two_factor", admin_user.username)
        assert not TwoFactor.objects.filter(user=admin_user).exists()

    def test_command_unknown_user(self):
        from django.core.management.base import CommandError

        with pytest.raises(CommandError):
            call_command("reset_two_factor", "nobody")

    def test_user_list_shows_status(self, admin_user, accountant, manager, login):
        client = self._client_for(admin_user, login)
        body = client.get("/admin/accounts/user/").content.decode()
        assert "Not set up yet" in body  # the accountant
        assert "Not needed" in body  # the property manager


def test_roles_cover_everyone():
    assert twofactor.REQUIRED_ROLES == {Role.ADMIN, Role.ACCOUNTANT}
