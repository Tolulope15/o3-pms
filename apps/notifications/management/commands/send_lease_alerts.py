from datetime import date

from django.core.management.base import BaseCommand, CommandError

from apps.notifications.alerts import run_expiry_alerts


class Command(BaseCommand):
    help = (
        "Email staff the leases that are about to end (180 and 120 days by default). This is what "
        "the daily job runs, so it is safe to run by hand: a lease is only warned about once."
    )

    def add_arguments(self, parser):
        parser.add_argument("--date", help="Pretend today is this date (YYYY-MM-DD), for checking.")

    def handle(self, *args, **options):
        today = None
        if options["date"]:
            try:
                today = date.fromisoformat(options["date"])
            except ValueError as exc:
                raise CommandError("Use the format YYYY-MM-DD, e.g. 2026-12-31.") from exc
        self.stdout.write(run_expiry_alerts(today).as_text())
