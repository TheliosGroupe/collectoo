"""Exact numbers of the engine (design §8.4; plan docs/design/m3a-4-plan.md §1).

Money is an integer number of minor units, a rate an integer number of micro-percent (6,84 % =
6_840_000). The exact amount of a segment is `num / den` with `num = base x rate_micro x days` and
`den = 100 x 10⁶ x basis`; it is rounded half-up once, `(2·num + den) // (2·den)` (num ≥ 0: bases
are never negative). Text is parsed with `decimal.Decimal` and never printed from a float."""

from __future__ import annotations

import re
from decimal import Decimal

from collectoo_worker.engine.rates import MICRO

__all__ = [
    "MICRO",
    "euros_minor",
    "micro_text",
    "minor_fr",
    "minor_text",
    "percent_micro",
    "percent_of",
    "round_half_up",
    "segment_amount",
]

_PERCENT = re.compile(r"(0|[1-9][0-9]{0,2})(\.[0-9]{1,6})?")
_EUROS = re.compile(r"-?(0|[1-9][0-9]{0,15})(\.[0-9]{1,2})?")


def round_half_up(num: int, den: int) -> int:
    """num / den rounded half-up to an integer (num ≥ 0, den > 0)."""
    if num < 0 or den <= 0:
        raise ValueError("round_half_up: num ≥ 0 and den > 0")
    return (2 * num + den) // (2 * den)


def segment_amount(base_minor: int, rate_micro: int, days: int, basis: int) -> int:
    """A line: base x rate x days / basis, half-up once (design §8.4)."""
    return round_half_up(base_minor * rate_micro * days, 100 * MICRO * basis)


def percent_of(base_minor: int, rate_micro: int) -> int:
    """A percentage of a base (an indemnity), half-up once."""
    return round_half_up(base_minor * rate_micro, 100 * MICRO)


def percent_micro(text: str) -> int:
    """« 7.86 » → 7_860_000. A percentage as text, 0 to 100, six decimals at most (design §8.4: «
    More than 6 decimals is refused »)."""
    if not isinstance(text, str) or not _PERCENT.fullmatch(text):
        raise ValueError(f"not a percentage with at most six decimals: {text!r}")
    value = Decimal(text) * MICRO
    if value > 100 * MICRO:
        raise ValueError(f"a percentage above 100: {text!r}")
    return int(value)


def micro_text(micro: int) -> str:
    """7_860_000 → « 7.86 » (two decimals at least, six at most)."""
    whole, frac = divmod(micro, MICRO)
    digits = f"{frac:06d}".rstrip("0")
    return f"{whole}.{digits.ljust(2, '0')}"


def euros_minor(text: str) -> int:
    """« 191.22 » → 19_122. Euros as text, two decimals at most (design §14.1)."""
    if not isinstance(text, str) or not _EUROS.fullmatch(text):
        raise ValueError(f"not an amount in euros with at most two decimals: {text!r}")
    return int(Decimal(text) * 100)


def minor_text(minor: int) -> str:
    """19_122 → « 191.22 »."""
    sign = "-" if minor < 0 else ""
    whole, cents = divmod(abs(minor), 100)
    return f"{sign}{whole}.{cents:02d}"


def minor_fr(minor: int) -> str:
    """745_554 → « 7 455,54 » (the French way the diff prints)."""
    sign = "-" if minor < 0 else ""
    whole, cents = divmod(abs(minor), 100)
    return f"{sign}{whole:,}".replace(",", " ") + f",{cents:02d}"
