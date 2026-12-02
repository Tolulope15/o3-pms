from django import template

from apps.common.format import naira as format_naira

register = template.Library()


@register.filter
def naira(value):
    try:
        return format_naira(value)
    except (ArithmeticError, TypeError, ValueError):
        return value
