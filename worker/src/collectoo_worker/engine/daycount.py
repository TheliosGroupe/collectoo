"""Day counts and conventions (design §8.3; D1, D2; plan docs/design/m3a-4-plan.md §1).

A rule pack carries its conventions (`conventions:`, schema rule-pack/1); a golden case may override
them to tell a convention from an error (design §7.1). Defaults (design §20, pending: built as the
defaults):
* D1 — the first day is the day after the triggering date (`first_day_offset: 1`); a period is
  `[first_day, end)`, so the day the base drops is not charged on what was paid;
* D2 — the calendar year (`year: calendar`: 365 days, 366 in a leap year, a line split only where
  the year length changes) and each line rounded half-up to the cent (`rounding: half_up_per_line`).

Month and year arithmetic follows CPC 641 al. 2 as quoted in design §3.1 (« […] ce délai expire le
jour du dernier mois […] qui porte le même quantième […] A défaut d'un quantième identique, le délai
expire le dernier jour du mois. »)."""

from __future__ import annotations

import calendar
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

ONE_DAY = timedelta(days=1)
YEARS = ("calendar", "ACT/365F", "ACT/360", "30/360", "30E/360")
ROUNDINGS = ("half_up_per_line",)
_KEYS = frozenset({"first_day_offset", "period", "year", "rounding", "refuse_day_counts"})


@dataclass(frozen=True, slots=True)
class Conventions:
    first_day_offset: int = 1
    year: str = "calendar"
    rounding: str = "half_up_per_line"

    def __post_init__(self) -> None:
        if self.first_day_offset not in (0, 1):
            raise ValueError(f"conventions: first_day_offset 0 or 1, not {self.first_day_offset!r}")
        if self.year not in YEARS:
            raise ValueError(f"conventions: year one of {YEARS}, not {self.year!r}")
        if self.rounding not in ROUNDINGS:
            raise ValueError(f"conventions: rounding one of {ROUNDINGS}, not {self.rounding!r}")

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> Conventions:
        extra = set(data) - _KEYS
        if extra:
            raise ValueError(f"conventions: unknown keys {sorted(extra)}")
        if data.get("period", "half_open") != "half_open":
            raise ValueError("conventions: the period is half-open [first day, end)")
        return cls(
            first_day_offset=data.get("first_day_offset", 1),
            year=data.get("year", "calendar"),
            rounding=data.get("rounding", "half_up_per_line"),
        )

    def as_json(self) -> dict[str, Any]:
        return {
            "first_day_offset": self.first_day_offset,
            "year": self.year,
            "rounding": self.rounding,
        }


def _thirty_e(d: date) -> int:
    return d.year * 360 + d.month * 30 + min(d.day, 30)


def day_count(a: date, b: date, year: str) -> int:
    """The days of [a, b) under a convention (b ≥ a)."""
    if b < a:
        raise ValueError(f"day_count: {b} before {a}")
    if year == "30E/360":
        return _thirty_e(b) - _thirty_e(a)
    if year == "30/360":  # ISDA bond basis
        d1 = min(a.day, 30)
        d2 = 30 if b.day == 31 and d1 >= 30 else b.day
        return 360 * (b.year - a.year) + 30 * (b.month - a.month) + d2 - d1
    return (b - a).days


def basis(day: date, year: str) -> int:
    """The days of the year a day is counted over."""
    if year == "calendar":
        return 366 if calendar.isleap(day.year) else 365
    return 365 if year == "ACT/365F" else 360


def basis_changes(a: date, b: date, year: str) -> list[date]:
    """1 January of each year in (a, b) where the basis differs from the day before's (D2: a line is
    split only where the year length changes)."""
    if year != "calendar":
        return []
    out = []
    for y in range(a.year + 1, b.year + 1):
        jan = date(y, 1, 1)
        if a < jan < b and calendar.isleap(y) != calendar.isleap(y - 1):
            out.append(jan)
    return out


def _month_days(year: int, month: int) -> int:
    first = date(year, month, 1)
    after = date(year + month // 12, month % 12 + 1, 1)
    return (after - first).days


def add_months(day: date, months: int) -> date:
    """CPC 641 al. 2: the same quantième, or the last day of the month when it has none."""
    index = day.year * 12 + day.month - 1 + months
    year, month0 = divmod(index, 12)
    month = month0 + 1
    return date(year, month, min(day.day, _month_days(year, month)))


def add_years(day: date, years: int) -> date:
    return add_months(day, 12 * years)


def a_year_after(day: date) -> date:
    """The day a whole year from `day` is over (C. civ. 1343-2 « […] dus au moins pour une année
    entière […] »): the same day and month a year later. From 29 February, in a year without one, 1
    March: CPC 641 ends that year on the last day of February (« […] le dernier jour du mois »), so
    28 February is still inside it. This is the later of the two counts (from the first day, or
    from the trigger the day before it): it claims less (founder question, ADR-0015 « Verifier
    lows »)."""
    after = add_years(day, 1)
    return after + ONE_DAY if after.day != day.day else after
