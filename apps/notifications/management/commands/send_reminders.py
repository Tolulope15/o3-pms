from datetime import date

from django.core.management.base import BaseCommand, CommandError

from apps.notifications.service import run_reminders


class Command(BaseCommand):
    help = (
        "Create invoices and send reminders now. This is what the daily job runs, so it is safe "
        "to run by hand: messages that were already sent are not sent again."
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
        self.stdout.write(run_reminders(today).as_text())
