from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.utils import timezone

from apps.common.fields import money
from apps.common.format import naira
from apps.common.scope import scope_of
from apps.company.models import Company
from apps.tenants.models import Lease, LeaseStatus
from apps.tenants.schedule import add_months


class NoticeStatus(models.TextChoices):
    DRAFT = "draft", "Draft"
    ISSUED = "issued", "Issued to tenant"
    ACKNOWLEDGED = "acknowledged", "Acknowledged by tenant"
    WITHDRAWN = "withdrawn", "Withdrawn"


class NoticeQuerySet(models.QuerySet):
    def for_user(self, user):
        scope = scope_of(user)
        if scope == "all":
            return self.all()
        if scope == "assigned":
            return self.filter(lease__unit__property__assigned_users=user)
        return self.none()


MAX_SENSIBLE_PERCENT = 1000


def percent_increase(current: Decimal, new: Decimal) -> Decimal:
    return ((new - current) / current * 100).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def apply_percent(current: Decimal, percent: Decimal) -> Decimal:
    return (current * (100 + percent) / 100).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def whole_months_between(start, end) -> int:
    """How many whole months fit between two dates (6 Jan to 6 Jul is 6; to 5 Jul is 5)."""
    months = (end.year - start.year) * 12 + end.month - start.month
    while months > 0 and add_months(start, months) > end:
        months -= 1
    return max(months, 0)


class IncreaseNotice(models.Model):
    """A letter telling a tenant their rent goes up when the present term ends.

    Staff pick the lease and either the new rent or a percentage. The wording comes from Company
    details, is stored on the letter, and is frozen once the letter is issued.
    """

    lease = models.ForeignKey(Lease, on_delete=models.PROTECT, related_name="increase_notices")
    issued_on = models.DateField(
        "letter date", default=timezone.localdate, help_text="The date printed on the letter."
    )
    current_rent = money("present rent (₦)", editable=False, blank=True)
    new_rent = money("new rent (₦)", min_value=Decimal("0.01"))
    increase_percent = models.DecimalField(
        "increase (%)", max_digits=7, decimal_places=2, editable=False, default=Decimal("0")
    )
    effective_date = models.DateField(
        blank=True,
        help_text="The day the new rent starts. Leave empty to use the day after the lease ends.",
    )
    pay_by_date = models.DateField(
        blank=True,
        help_text="The new rent must be paid before this date for the lease to be renewed.",
    )
    body = models.TextField(
        "wording",
        blank=True,
        help_text="Filled in from the standard wording. Edit it to change this letter only, or "
        "empty it and save to fill it in again.",
    )
    body_is_custom = models.BooleanField(default=False, editable=False)
    status = models.CharField(
        max_length=20, choices=NoticeStatus.choices, default=NoticeStatus.DRAFT
    )
    delivered_on = models.DateField(
        null=True, blank=True, help_text="When the tenant actually received it."
    )
    notes = models.CharField(max_length=255, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        editable=False,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = NoticeQuerySet.as_manager()

    class Meta:
        ordering = ["-issued_on", "-id"]
        verbose_name = "rent-increase letter"
        indexes = [models.Index(fields=["status", "effective_date"])]

    def __str__(self) -> str:
        return f"Rent increase for {self.lease.tenant}, from {self.effective_date:%d %b %Y}"

    def save(self, *args, **kwargs):
        from .text import render_body

        with transaction.atomic():
            self.fill_defaults()
            # Wording follows the details until someone edits it by hand, and is frozen once the
            # letter has gone out.
            if not self.body or (self.status == NoticeStatus.DRAFT and not self.body_is_custom):
                self.body = render_body(self)
                self.body_is_custom = False
            super().save(*args, **kwargs)

    # --- Defaults and wording -----------------------------------------------------------------

    def fill_defaults(self) -> None:
        """Everything that can be worked out from the lease and the company settings."""
        company = Company.get()
        if self.current_rent is None:
            self.current_rent = self.lease.rent_amount
        if self.effective_date is None:
            self.effective_date = self.lease.end_date + timedelta(days=1)
        if self.pay_by_date is None:
            self.pay_by_date = self.effective_date - timedelta(
                days=company.increase_pay_before_days
            )
        if self.new_rent is not None and self.current_rent:
            self.increase_percent = percent_increase(self.current_rent, self.new_rent)

    # --- Notice rules -------------------------------------------------------------------------

    @property
    def notice_months(self) -> int:
        return whole_months_between(self.issued_on, self.effective_date)

    @property
    def notice_state(self) -> str:
        """'ok', 'short' (below recommended) or 'too_short' (below the minimum)."""
        company = Company.get()
        months = self.notice_months
        if months < company.increase_notice_months_minimum:
            return "too_short"
        if months < company.increase_notice_months_recommended:
            return "short"
        return "ok"

    def _dates_changed(self) -> bool:
        if self._state.adding:
            return True
        before = (
            type(self).objects.filter(pk=self.pk).values_list("issued_on", "effective_date").first()
        )
        return before != (self.issued_on, self.effective_date)

    def clean(self):
        super().clean()
        if not self.lease_id:
            return
        self.fill_defaults()
        if self.new_rent is not None and self.new_rent <= self.current_rent:
            raise ValidationError(
                {
                    "new_rent": f"The new rent must be higher than the present rent "
                    f"({naira(self.current_rent)})."
                }
            )
        if self.new_rent is not None and self.increase_percent > MAX_SENSIBLE_PERCENT:
            raise ValidationError(
                {
                    "new_rent": f"That is an increase of more than {MAX_SENSIBLE_PERCENT}% on the "
                    f"present rent of {naira(self.current_rent)}. Please check the amounts (and "
                    "the rent on the lease)."
                }
            )
        if self._state.adding and self.lease.status != LeaseStatus.ACTIVE:
            raise ValidationError("Only an active lease can be sent a rent-increase letter.")
        if self.effective_date <= self.issued_on:
            raise ValidationError(
                {"effective_date": "The new rent must start after the letter date."}
            )
        if self.pay_by_date > self.effective_date:
            raise ValidationError(
                {"pay_by_date": "The pay-by date cannot be after the date the new rent starts."}
            )
        company = Company.get()
        if self._dates_changed() and self.notice_months < company.increase_notice_months_minimum:
            raise ValidationError(
                {
                    "effective_date": f"That gives only {self.notice_months} month(s) of notice. "
                    f"O3's minimum is {company.increase_notice_months_minimum} months. Choose a "
                    "later start date, or change the minimum in Company details if the policy "
                    "has changed."
                }
            )
