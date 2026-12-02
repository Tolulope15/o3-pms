from django.core.validators import RegexValidator
from django.db import models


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
    invoice_prefix = models.CharField(max_length=20, default="O3-INV")
    receipt_prefix = models.CharField(max_length=20, default="O3-RCT")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "company details"
        verbose_name_plural = "company details"

    def __str__(self) -> str:
        return self.name

    def save(self, *args, **kwargs):
        self.pk = 1  # there is only ever one company record
        super().save(*args, **kwargs)

    @classmethod
    def get(cls) -> "Company":
        company, _ = cls.objects.get_or_create(pk=1)
        return company
