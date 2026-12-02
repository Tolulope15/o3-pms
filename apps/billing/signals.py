"""Keep each rent period's paid amount and status in step with its payments."""

import logging
from decimal import Decimal

from django.db import transaction
from django.db.models import Sum
from django.db.models.functions import Coalesce
from django.db.models.signals import post_delete, post_save, pre_save
from django.dispatch import receiver

from apps.tenants.models import RentSchedule

from .models import Payment, PaymentMethod

logger = logging.getLogger(__name__)


def recalculate_schedule(schedule_id) -> None:
    if schedule_id is None:
        return
    schedule = RentSchedule.objects.select_for_update().filter(pk=schedule_id).first()
    if schedule is None:
        return
    total = Payment.objects.filter(schedule_id=schedule_id).aggregate(
        total=Coalesce(Sum("amount"), Decimal("0"))
    )["total"]
    schedule.amount_paid = total
    schedule.save()  # also refreshes status


@receiver(pre_save, sender=Payment)
def remember_previous_schedule(sender, instance, raw=False, **kwargs):
    instance._previous_schedule_id = None
    if not raw and instance.pk:
        instance._previous_schedule_id = (
            Payment.objects.filter(pk=instance.pk).values_list("schedule_id", flat=True).first()
        )


@receiver(post_save, sender=Payment)
def after_payment_saved(sender, instance, created, raw=False, **kwargs):
    if raw:
        return
    with transaction.atomic():
        recalculate_schedule(instance.schedule_id)
        previous = getattr(instance, "_previous_schedule_id", None)
        if previous and previous != instance.schedule_id:
            recalculate_schedule(previous)

    if not created and instance.receipt_file:
        # The payment was edited: the stored receipt may now be wrong, so drop it. It is
        # regenerated the next time anyone opens it.
        instance.receipt_file.delete(save=False)
        Payment.objects.filter(pk=instance.pk).update(receipt_file="")
        instance.receipt_file = ""

    if instance.method != PaymentMethod.OPENING:
        transaction.on_commit(lambda: _generate_receipt(instance.pk))


@receiver(post_delete, sender=Payment)
def after_payment_deleted(sender, instance, **kwargs):
    recalculate_schedule(instance.schedule_id)


def _generate_receipt(payment_id) -> None:
    """Best effort. If PDF creation fails the payment is still saved; the receipt is
    generated on demand when someone opens it."""
    from .pdf import ensure_receipt_pdf

    try:
        payment = Payment.objects.filter(pk=payment_id).first()
        if payment is not None:
            ensure_receipt_pdf(payment)
    except Exception:
        logger.exception("Could not generate the receipt PDF for payment %s", payment_id)
