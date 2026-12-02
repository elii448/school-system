"""Integer minor-unit money handling.

Money never touches a float or a Decimal in transport: PHP 1,234.50 is the
integer 123450 plus ``currency="PHP"``. Formatting is implemented with integer
arithmetic only — no ``locale``, no Babel — so it is identical on every host.
"""

from __future__ import annotations

import re

from app.config import settings

DEFAULT_CURRENCY = "PHP"
MINOR_PER_UNIT = 100

CURRENCY_SYMBOLS: dict[str, str] = {
    "PHP": "\u20b1",
    "USD": "$",
    "EUR": "\u20ac",
    "GBP": "\u00a3",
    "JPY": "\u00a5",
}

_MINOR_RE = re.compile(r"-?\d+")


def currency_symbol(currency: str | None = None) -> str:
    """Symbol for a currency code, falling back to the code itself."""
    code = (currency or settings.currency or DEFAULT_CURRENCY).upper()
    return CURRENCY_SYMBOLS.get(code, code)


def as_minor(value: int | str) -> int:
    """Coerce a minor-unit integer, rejecting floats.

    ``123450`` -> ``123450``; ``"1,23450"`` is rejected; ``1.5`` raises
    ``TypeError`` — a float in money is a bug, not a rounding opportunity.
    """
    if isinstance(value, bool):
        raise TypeError("minor units must be an integer, got bool")
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        text = value.strip().replace("\u00a0", "").replace(" ", "")
        if not _MINOR_RE.fullmatch(text):
            raise ValueError(f"not an integer minor amount: {value!r}")
        return int(text)
    raise TypeError(f"minor units must be int or integer string, got {type(value).__name__}")


def major(minor: int) -> str:
    """Plain decimal string without a symbol or grouping: ``123450 -> "1234.50"``."""
    amount = as_minor(minor)
    sign = "-" if amount < 0 else ""
    whole, fraction = divmod(abs(amount), MINOR_PER_UNIT)
    return f"{sign}{whole}.{fraction:02d}"


def format_minor(minor: int, currency: str | None = None) -> str:
    """Display form: ``123450 -> "₱1,234.50"``."""
    amount = as_minor(minor)
    symbol = currency_symbol(currency)
    sign = "-" if amount < 0 else ""
    whole, fraction = divmod(abs(amount), MINOR_PER_UNIT)
    return f"{sign}{symbol}{whole:,}.{fraction:02d}"
