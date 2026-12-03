import uuid

from django.core.exceptions import ValidationError
from django.core.validators import FileExtensionValidator, RegexValidator
from django.db import models

from apps.common.placeholders import unknown_placeholders
from apps.common.validators import validate_file_size

# What staff may write between { } in the rent-increase letter wording.
LETTER_PLACEHOLDERS = {
    "signatory": "the name printed under the signature",
    "unit_description": "e.g. Three (3) bedroom flat",
    "current_words": "present rent in words",
    "current_figures": "present rent in figures",
    "new_words": "new rent in words",
    "new_figures": "new rent in figures",
    "period": "per annum / per month / ... depending on the lease",
    "effective_date": "e.g. 28th day of August, 2027",
    "pay_by_date": "the date the new rent must be paid by",
    "tenant_name": "the tenant's name",
    "property_name": "the property's name",
    "unit_label": "e.g. Flat A1",
}

DEFAULT_INCREASE_LETTER_BODY = (
    "I {signatory} do herein write to inform you about the increase of the "
    "{unit_description} which you occupy at the above address from the present lease sum of "
    "{current_words} ({current_figures}) {period} to a new lease sum of {new_words} "
    "({new_figures}) {period}, commencing on the {effective_date}. The new sum must be paid in "
    "full before the {pay_by_date} if the lease is to be renewed.\n\n"
    "The above change is necessary consequent upon the inflation rate and the prevailing prices "
    "of similar properties in the same environment and the economic development in the nation at "
    "large. Please note that in case of any contrary opinion to this, you are advised to seek "
    "accommodation elsewhere before or on the last day of the present term granted to you and "
    "deliver up possession on the same date.\n\n"
    "Thank you in anticipation."
)


def signature_path(instance, filename: str) -> str:
    return f"signatures/{uuid.uuid4().hex}.png"


class Company(models.Model):
    """O3 Limited's own details, printed on receipts, invoices and letters. Only one row exists."""

    name = models.CharField(max_length=200, default="O3 Limited")
    address = models.TextField(blank=True, help_text="Registered address, as it should appear.")
    phone = models.CharField(max_length=50, blank=True)
    email = models.EmailField(blank=True)
    rc_number = models.CharField(
        "RC number", max_length=30, blank=True, help_text="The number only, e.g. 1234567."
    )
    bank_name = models.CharField(max_length=100, blank=True)
    account_name = models.CharField(max_length=150, blank=True)
    account_number = models.CharField(
        max_length=10,
        blank=True,
        validators=[RegexValidator(r"^\d{10}$", "A Nigerian account number has 10 digits.")],
    )
    tagline = models.CharField(
        max_length=200,
        blank=True,
        default="Investment, Property, Import, Export, Security Coaching",
        help_text="The line under the logo on letters.",
    )
    invoice_prefix = models.CharField(max_length=20, default="O3-INV")
    receipt_prefix = models.CharField(max_length=20, default="O3-RCT")

    # --- Letters -------------------------------------------------------------------------------
    signatory_name = models.CharField(
        max_length=150,
        default="Prince Omotoro",
        help_text='Printed under the signature on letters, and used as "I ..." in the wording.',
    )
    signatory_title = models.CharField(
        max_length=100, blank=True, help_text="Optional, printed under the name."
    )
    signature_image = models.ImageField(
        upload_to=signature_path,
        blank=True,
        validators=[FileExtensionValidator(["png", "jpg", "jpeg"]), validate_file_size],
        help_text="Optional. A clear PNG or JPG of the signature on a plain background.",
    )
    increase_notice_months_recommended = models.PositiveSmallIntegerField(
        "recommended notice (months)",
        default=6,
        help_text="Rent-increase letters shorter than this are flagged as short notice.",
    )
    increase_notice_months_minimum = models.PositiveSmallIntegerField(
        "minimum notice (months)",
        default=3,
        help_text="A rent-increase letter with less notice than this cannot be saved.",
    )
    increase_pay_before_days = models.PositiveSmallIntegerField(
        "pay new rent this many days before it starts",
        default=3,
        help_text="Sets the default 'must be paid before' date on rent-increase letters.",
    )
    expiry_alert_first_days = models.PositiveSmallIntegerField(
        "first lease-expiry alert (days before the lease ends)",
        default=180,
        help_text="Staff are emailed a list of leases ending within this many days.",
    )
    expiry_alert_second_days = models.PositiveSmallIntegerField(
        "second lease-expiry alert (days before the lease ends)",
        default=120,
        help_text="A second, closer warning for the same lease.",
    )
    alert_email = models.EmailField(
        "send staff alerts to",
        blank=True,
        help_text="Where lease-expiry alerts go. Leave empty to use the company email above.",
    )
    increase_letter_title = models.CharField(
        max_length=150, default="LETTER OF NOTICE OF INCREASE IN LEASE SUM"
    )
    increase_letter_body = models.TextField(
        "rent-increase letter wording",
        default=DEFAULT_INCREASE_LETTER_BODY,
        help_text="Leave a blank line between paragraphs. Words in { } are filled in for each "
        "letter: " + ", ".join("{" + name + "}" for name in LETTER_PLACEHOLDERS) + ". "
        "Changing this affects new letters only; letters already made keep their wording.",
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "company details"
        verbose_name_plural = "company details"

    def __str__(self) -> str:
        return self.name

    def save(self, *args, **kwargs):
        self.pk = 1  # there is only ever one company record
        super().save(*args, **kwargs)

    def clean(self):
        super().clean()
        if self.increase_notice_months_minimum > self.increase_notice_months_recommended:
            raise ValidationError(
                {"increase_notice_months_minimum": "The minimum cannot be above the recommended."}
            )
        if not 0 < self.expiry_alert_second_days < self.expiry_alert_first_days:
            raise ValidationError(
                {
                    "expiry_alert_second_days": "The second alert must be a smaller number of "
                    "days than the first (for example 180 and 120)."
                }
            )
        unknown = unknown_placeholders(self.increase_letter_body, LETTER_PLACEHOLDERS)
        if unknown:
            raise ValidationError(
                {
                    "increase_letter_body": "These words in { } are not recognised: "
                    + ", ".join("{" + name + "}" for name in unknown)
                    + ". Allowed: "
                    + ", ".join("{" + name + "}" for name in LETTER_PLACEHOLDERS)
                    + "."
                }
            )

    @classmethod
    def get(cls) -> "Company":
        company, _ = cls.objects.get_or_create(pk=1)
        return company
