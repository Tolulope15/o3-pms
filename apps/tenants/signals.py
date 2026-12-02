"""Keep dependent records in step with leases.

1. Unit.status: an active lease makes its unit Occupied. When a unit has no active lease any more
   (lease ended, terminated, moved to another unit or deleted) an Occupied unit becomes Vacant. A
   unit marked Maintenance is never touched unless a lease starts on it.
2. Rent schedule: created when a lease is created, and re-synced when its terms change.
3. Move-out checklists start with the standard list of items.
"""

from django.db import transaction
from django.db.models.signals import post_delete, post_save, pre_save
from django.dispatch import receiver

from apps.properties.models import Unit, UnitStatus

from .models import (
    DEFAULT_MOVE_OUT_ITEMS,
    Lease,
    LeaseStatus,
    MoveOut,
    MoveOutItem,
)
from .schedule import sync_schedule

TERM_FIELDS = ("start_date", "end_date", "rent_amount", "service_charge", "frequency", "status")


def sync_unit_status(unit_id) -> None:
    if unit_id is None:
        return
    unit = Unit.objects.filter(pk=unit_id).first()
    if unit is None:
        return
    has_active = Lease.objects.filter(unit_id=unit_id, status=LeaseStatus.ACTIVE).exists()
    if has_active:
        new_status = UnitStatus.OCCUPIED
    elif unit.status == UnitStatus.OCCUPIED:
        new_status = UnitStatus.VACANT
    else:
        new_status = unit.status
    if new_status != unit.status:
        unit.status = new_status
        unit.save(update_fields=["status", "updated_at"])


@receiver(pre_save, sender=Lease)
def remember_previous_state(sender, instance, raw=False, **kwargs):
    if raw:
        return
    instance._previous_unit_id = None
    instance._previous_terms = None
    if instance.pk:
        previous = Lease.objects.filter(pk=instance.pk).values("unit_id", *TERM_FIELDS).first()
        if previous:
            instance._previous_unit_id = previous["unit_id"]
            instance._previous_terms = tuple(previous[f] for f in TERM_FIELDS)


@receiver(post_save, sender=Lease)
def sync_after_save(sender, instance, created, raw=False, **kwargs):
    if raw:
        return
    with transaction.atomic():
        sync_unit_status(instance.unit_id)
        previous = getattr(instance, "_previous_unit_id", None)
        if previous and previous != instance.unit_id:
            sync_unit_status(previous)

        current_terms = tuple(getattr(instance, f) for f in TERM_FIELDS)
        if created:
            sync_schedule(instance, log=False)  # the lease's own "created" entry covers it
        elif getattr(instance, "_previous_terms", None) != current_terms:
            sync_schedule(instance)


@receiver(post_delete, sender=Lease)
def sync_after_delete(sender, instance, **kwargs):
    sync_unit_status(instance.unit_id)


@receiver(post_save, sender=MoveOut)
def add_default_checklist(sender, instance, created, raw=False, **kwargs):
    if created and not raw:
        MoveOutItem.objects.bulk_create(
            [MoveOutItem(move_out=instance, label=label) for label in DEFAULT_MOVE_OUT_ITEMS]
        )
