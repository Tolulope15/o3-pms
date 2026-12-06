from django.core.management.base import BaseCommand, CommandError

from apps.accounts import twofactor
from apps.accounts.models import User


class Command(BaseCommand):
    help = "Remove a user's two-factor set-up (for when the Admin has lost their phone and codes)."

    def add_arguments(self, parser):
        parser.add_argument("username")

    def handle(self, *args, **options):
        user = User.objects.filter(username=options["username"]).first()
        if user is None:
            raise CommandError(f"No user called {options['username']!r}.")
        if twofactor.reset(user):
            self.stdout.write(f"Two-factor reset for {user}. They set it up again at next sign-in.")
        else:
            self.stdout.write(f"{user} had no two-factor set-up.")
