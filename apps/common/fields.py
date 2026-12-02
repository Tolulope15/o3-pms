from decimal import Decimal

from django.core.validators import MinValueValidator
from django.db import models


def money(verbose_name: str, min_value: Decimal = Decimal("0"), **kwargs) -> models.DecimalField:
    """A Naira amount. Always Decimal, never float."""
    return models.DecimalField(
        verbose_name,
        max_digits=14,
        decimal_places=2,
        validators=[MinValueValidator(min_value)],
        **kwargs,
    )
