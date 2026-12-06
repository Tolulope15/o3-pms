import subprocess
from datetime import timedelta
from pathlib import Path
from unittest import mock

import pytest
from django.test import Client
from django.utils import timezone

from apps.common.backup_status import backup_status

pytestmark = pytest.mark.django_db
ROOT = Path(__file__).resolve().parent.parent


class TestHealthCheck:
    def test_ok_without_signing_in(self, client):
        response = client.get("/healthz")
        assert response.status_code == 200
        assert response.json() == {"status": "ok"}
        assert "no-cache" in response["Cache-Control"] or "no-store" in response["Cache-Control"]

    def test_reports_trouble_when_the_database_is_down(self, client):
        with mock.patch("apps.common.health.connection") as connection:
            connection.cursor.side_effect = RuntimeError("down")
            response = client.get("/healthz")
        assert response.status_code == 503
        assert "down" not in response.content.decode()  # nothing internal leaks out


class TestSignInLock:
    def _try(self, client, user, password):
        return client.post(
            "/admin/login/?next=/admin/",
            {"username": user.username, "password": password},
        )

    def test_ten_wrong_passwords_lock_the_name(self, settings, make_user):
        from django.contrib.auth import authenticate

        from apps.accounts.models import Role

        user = make_user(Role.VIEWER)
        user.set_password("Correct-Horse-4821")
        user.save()
        for _ in range(settings.LOGIN_MAX_FAILURES):
            assert authenticate(username=user.username, password="wrong") is None
        # Now even the right password is refused.
        assert authenticate(username=user.username, password="Correct-Horse-4821") is None

    def test_a_few_mistakes_do_not_lock(self, settings, make_user):
        from django.contrib.auth import authenticate

        from apps.accounts.models import Role

        user = make_user(Role.VIEWER)
        user.set_password("Correct-Horse-4821")
        user.save()
        for _ in range(settings.LOGIN_MAX_FAILURES - 1):
            authenticate(username=user.username, password="wrong")
        assert authenticate(username=user.username, password="Correct-Horse-4821") == user

    def test_success_clears_the_count(self, settings, make_user):
        from django.contrib.auth import authenticate

        from apps.accounts.models import Role

        user = make_user(Role.VIEWER)
        user.set_password("Correct-Horse-4821")
        user.save()
        for _ in range(settings.LOGIN_MAX_FAILURES - 1):
            authenticate(username=user.username, password="wrong")
        assert authenticate(username=user.username, password="Correct-Horse-4821")
        for _ in range(settings.LOGIN_MAX_FAILURES - 1):
            authenticate(username=user.username, password="wrong")
        assert authenticate(username=user.username, password="Correct-Horse-4821")

    def test_lock_is_per_username_and_case_insensitive(self, settings, make_user):
        from django.contrib.auth import authenticate

        from apps.accounts.models import Role

        a = make_user(Role.VIEWER)
        a.set_password("Correct-Horse-4821")
        a.save()
        for _ in range(settings.LOGIN_MAX_FAILURES):
            authenticate(username=a.username.upper(), password="wrong")
        assert authenticate(username=a.username, password="Correct-Horse-4821") is None
        assert authenticate(username="someone-else", password="x") is None

    def test_the_admin_login_page_is_covered(self, settings, make_user):
        from apps.accounts.models import Role

        user = make_user(Role.VIEWER)
        user.set_password("Correct-Horse-4821")
        user.save()
        client = Client()
        for _ in range(settings.LOGIN_MAX_FAILURES):
            self._try(client, user, "wrong")
        response = self._try(client, user, "Correct-Horse-4821")
        assert response.status_code == 200  # the form again, not a redirect into the admin


class TestBackupStatus:
    def test_no_file_is_a_warning(self, settings, tmp_path):
        settings.BACKUP_DIR = tmp_path
        status = backup_status()
        assert not status.ok

    def test_fresh_backup_is_ok(self, settings, tmp_path):
        settings.BACKUP_DIR = tmp_path
        (tmp_path / "LAST_OK").write_text(timezone.now().isoformat())
        assert backup_status().ok

    def test_old_backup_is_a_warning(self, settings, tmp_path):
        settings.BACKUP_DIR = tmp_path
        old = timezone.now() - timedelta(hours=settings.BACKUP_STALE_HOURS + 2)
        (tmp_path / "LAST_OK").write_text(old.isoformat())
        status = backup_status()
        assert not status.ok and "last good backup" in status.message.lower()

    def test_junk_file_is_a_warning(self, settings, tmp_path):
        settings.BACKUP_DIR = tmp_path
        (tmp_path / "LAST_OK").write_text("garbage")
        assert not backup_status().ok

    def test_admin_sees_the_banner(self, settings, tmp_path, admin_user, login):
        settings.BACKUP_DIR = tmp_path
        assert (
            'class="o3-backup o3-backup-bad"' in login(admin_user).get("/admin/").content.decode()
        )
        (tmp_path / "LAST_OK").write_text(timezone.now().isoformat())
        assert 'class="o3-backup o3-backup-ok"' in login(admin_user).get("/admin/").content.decode()

    def test_a_manager_does_not(self, settings, tmp_path, manager, login):
        settings.BACKUP_DIR = tmp_path
        assert 'class="o3-backup' not in login(manager).get("/admin/").content.decode()


@pytest.mark.parametrize("script", ["backup.sh", "restore.sh"])
def test_scripts_are_valid_shell(script):
    result = subprocess.run(["sh", "-n", str(ROOT / "scripts" / script)], capture_output=True)
    assert result.returncode == 0, result.stderr.decode()


def test_backup_folder_is_never_committed_or_shipped():
    assert "backups/" in (ROOT / ".gitignore").read_text()
    assert "backups/" in (ROOT / ".dockerignore").read_text()
