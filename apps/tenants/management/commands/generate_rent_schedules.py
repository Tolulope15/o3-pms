from django.core.management.base import BaseCommand

from apps.tenants.models import Lease
from apps.tenants.schedule import sync_schedule


class Command(BaseCommand):
    help = (
        "Create or refresh the rent schedule of every lease. Safe to run repeatedly: entries with "
        "payments, waived or edited by hand are never touched. Run it once after upgrading from "
        "Phase 1, or after importing leases in bulk."
    )

    def handle(self, *args, **options):
        total = {"created": 0, "updated": 0, "removed": 0}
        leases = Lease.objects.select_related("unit__property", "tenant")
        for lease in leases.iterator():
            for key, count in sync_schedule(lease).items():
                total[key] += count
        self.stdout.write(
            self.style.SUCCESS(
                f"Checked {leases.count()} lease(s): {total['created']} entries created, "
                f"{total['updated']} updated, {total['removed']} removed."
            )
        )
