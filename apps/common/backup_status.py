"""Has the nightly backup been working? Read from the LAST_OK file the backup job writes."""

from dataclasses import dataclass
from datetime import datetime, timedelta

from django.conf import settings
from django.utils import timezone


@dataclass
class BackupStatus:
    ok: bool
    message: str


def backup_status(now=None) -> BackupStatus:
    now = now or timezone.now()
    marker = settings.BACKUP_DIR / "LAST_OK"
    try:
        text = marker.read_text().strip()
        when = datetime.fromisoformat(text)
        if timezone.is_naive(when):
            when = timezone.make_aware(when)
    except (OSError, ValueError):
        return BackupStatus(False, "No backup has been recorded yet. Check the backup service.")
    local = timezone.localtime(when)
    age = now - when
    if age > timedelta(hours=settings.BACKUP_STALE_HOURS):
        return BackupStatus(
            False,
            f"The last good backup was on {local:%d %b %Y at %H:%M}. Check the backup service.",
        )
    return BackupStatus(True, f"Last good backup: {local:%d %b %Y at %H:%M}.")
