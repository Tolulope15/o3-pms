from django.db import models


class ExpenseCategory(models.Model):
    """A heading expenses are grouped under (diesel, security, LAWMA...). Admins can edit it."""

    name = models.CharField(max_length=100, unique=True)
    description = models.CharField(max_length=255, blank=True)
    is_active = models.BooleanField(
        default=True, help_text="Untick to stop offering it for new expenses (old ones keep it)."
    )
    sort_order = models.PositiveSmallIntegerField(
        default=100, help_text="Lower numbers come first."
    )

    class Meta:
        ordering = ["sort_order", "name"]
        verbose_name_plural = "expense categories"

    def __str__(self) -> str:
        return self.name

    def clean(self):
        super().clean()
        self.name = (self.name or "").strip()
