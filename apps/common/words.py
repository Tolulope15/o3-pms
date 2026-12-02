"""Amounts and small numbers written out in words, as they appear on letters."""

from decimal import ROUND_HALF_UP, Decimal

_UNDER_20 = (
    "Zero One Two Three Four Five Six Seven Eight Nine Ten Eleven Twelve Thirteen Fourteen "
    "Fifteen Sixteen Seventeen Eighteen Nineteen"
).split()
_TENS = "Twenty Thirty Forty Fifty Sixty Seventy Eighty Ninety".split()
_SCALES = ((10**12, "Trillion"), (10**9, "Billion"), (10**6, "Million"), (10**3, "Thousand"))


def _under_100(n: int) -> str:
    if n < 20:
        return _UNDER_20[n]
    tens, unit = divmod(n, 10)
    return _TENS[tens - 2] + (f"-{_UNDER_20[unit]}" if unit else "")


def _under_1000(n: int) -> str:
    hundreds, rest = divmod(n, 100)
    if not hundreds:
        return _under_100(rest)
    words = f"{_UNDER_20[hundreds]} Hundred"
    return f"{words} and {_under_100(rest)}" if rest else words


def number_in_words(n: int) -> str:
    """1250000 -> "One Million Two Hundred and Fifty Thousand"."""
    if n < 0:
        raise ValueError("Negative numbers are not supported.")
    if n == 0:
        return "Zero"
    parts = []
    for size, name in _SCALES:
        if n >= size:
            parts.append(f"{_under_1000(n // size)} {name}")
            n %= size
    if n:
        last = _under_1000(n)
        parts.append(f"and {last}" if parts and n < 100 else last)
    return " ".join(parts)


def naira_in_words(amount) -> str:
    """800000 -> "Eight Hundred Thousand Naira Only"; 1000000.5 -> "...Naira, Fifty Kobo Only"."""
    value = Decimal(amount).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if value < 0:
        raise ValueError("Negative amounts are not supported.")
    naira, kobo = divmod(int(value * 100), 100)
    if naira == 0 and kobo == 0:
        return "Zero Naira Only"
    parts = []
    if naira:
        parts.append(f"{number_in_words(naira)} Naira")
    if kobo:
        parts.append(f"{number_in_words(kobo)} Kobo")
    return ", ".join(parts) + " Only"
