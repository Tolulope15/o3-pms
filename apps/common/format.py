from decimal import Decimal


def naira(amount) -> str:
    """Format an amount as Naira, e.g. ₦2,500,000.00."""
    return f"₦{Decimal(amount or 0):,.2f}"
