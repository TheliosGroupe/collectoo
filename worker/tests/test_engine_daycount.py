"""Day counts and conventions (design §8.3, D1, D2; plan docs/design/m3a-4-plan.md §1).

Properties (design §14.2):
* 23 — CPC 641 month arithmetic agrees with a reference (month ends, 29 February);
* 24 — the date generators cover 29 February, semester edges, month-end clamping, and an event and a
  payment on the same day (the last in test_engine_properties.py, on the file generator)."""

from __future__ import annotations

import calendar
from datetime import date, timedelta

import pytest
from engine_strategies import days
from hypothesis import find, given, settings
from hypothesis import strategies as st

from collectoo_worker.engine import daycount as dc


def _reference_add_months(day: date, months: int) -> date:
    """CPC 641 al. 2, as quoted in design §3.1: « … ce délai expire le jour du dernier mois … qui
    porte le même quantième … A défaut d'un quantième identique, le délai expire le dernier jour du
    mois. » Written differently from the engine: by the calendar module's month length."""
    index = day.year * 12 + (day.month - 1) + months
    year, month = divmod(index, 12)
    last = calendar.monthrange(year, month + 1)[1]
    return date(year, month + 1, min(day.day, last))


@settings(max_examples=1000, deadline=None)
@given(day=days(), months=st.integers(-36, 120))
def test_property_23_cpc_641_months_agree_with_the_reference(day: date, months: int) -> None:
    assert dc.add_months(day, months) == _reference_add_months(day, months)


def test_property_23_month_ends_and_29_february() -> None:
    assert dc.add_months(date(2026, 1, 31), 1) == date(2026, 2, 28)
    assert dc.add_months(date(2028, 1, 31), 1) == date(2028, 2, 29)
    assert dc.add_months(date(2026, 8, 31), 2) == date(2026, 10, 31)
    assert dc.add_months(date(2026, 8, 31), 1) == date(2026, 9, 30)
    assert dc.add_months(date(2024, 2, 29), 12) == date(2025, 2, 28)
    assert dc.add_years(date(2024, 2, 29), 4) == date(2028, 2, 29)
    assert dc.add_years(date(2024, 2, 29), 1) == date(2025, 2, 28)
    assert dc.add_years(date(2026, 2, 10), 2) == date(2028, 2, 10)


def _reference_a_year_after(day: date) -> date:
    """C. civ. 1343-2 « … pour une année entière … »: the same day and month a year later; from a
    29 February, in a year without one, 1 March (the later reading: founder question, verifier
    lows). Written differently from the engine: by trying the date."""
    try:
        return day.replace(year=day.year + 1)
    except ValueError:
        return date(day.year + 1, 3, 1)


@settings(max_examples=1000, deadline=None)
@given(day=days())
def test_property_23_a_whole_year_from_any_day(day: date) -> None:
    after = dc.a_year_after(day)
    assert after == _reference_a_year_after(day)
    assert (after - day).days in (365, 366)
    # never before the end of the year counted from the trigger (CPC 641), under either offset:
    # the trigger is the first day (offset 0) or the day before (offset 1)
    assert after >= dc.add_years(day, 1)
    assert after >= dc.add_years(day - timedelta(days=1), 1) + timedelta(days=1)


#: From a 29 February first day: 1 March each year, 2028's included (each year counts from the
#: previous capitalisation).
_FOUR_FIRSTS_OF_MARCH = [date(2025, 3, 1), date(2026, 3, 1), date(2027, 3, 1), date(2028, 3, 1)]


@pytest.mark.parametrize(
    ("trigger", "offset", "expected"),
    [
        (date(2023, 2, 28), 1, [date(2024, 3, 1), date(2025, 3, 1)]),
        (date(2023, 3, 1), 0, [date(2024, 3, 1), date(2025, 3, 1)]),
        (date(2024, 2, 28), 1, _FOUR_FIRSTS_OF_MARCH),
        (date(2024, 2, 29), 0, _FOUR_FIRSTS_OF_MARCH),
        (date(2024, 2, 29), 1, [date(2025, 3, 1), date(2026, 3, 1)]),
        (date(2024, 3, 1), 0, [date(2025, 3, 1), date(2026, 3, 1)]),
        (date(2027, 2, 28), 1, [date(2028, 3, 1), date(2029, 3, 1)]),
        (date(2027, 3, 1), 0, [date(2028, 3, 1), date(2029, 3, 1)]),
        (date(2028, 2, 27), 1, [date(2029, 2, 28), date(2030, 2, 28)]),
        (date(2028, 2, 28), 0, [date(2029, 2, 28), date(2030, 2, 28)]),
    ],
)
def test_property_23_1_march_and_29_february_first_days_under_both_offsets(
    trigger: date, offset: int, expected: list[date]
) -> None:
    """Each capitalisation a whole year after the first day (the trigger plus the offset), then
    after the previous one."""
    out: list[date] = []
    day = trigger + timedelta(days=offset)
    for _ in expected:
        day = dc.a_year_after(day)
        out.append(day)
    assert out == expected


def test_property_24_the_date_generator_reaches_every_edge() -> None:
    strategy = days()
    assert find(strategy, lambda d: (d.month, d.day) == (2, 29)) is not None
    # 1 March of a year before a leap year, and 28 February of a leap year (verifier lows)
    found = find(strategy, lambda d: (d.month, d.day) == (3, 1) and calendar.isleap(d.year + 1))
    assert found is not None
    assert find(strategy, lambda d: (d.month, d.day) == (2, 28) and calendar.isleap(d.year))
    assert find(strategy, lambda d: (d.month, d.day) in ((1, 1), (7, 1))) is not None
    assert find(strategy, lambda d: (d.month, d.day) in ((12, 31), (6, 30))) is not None
    clamped = find(strategy, lambda d: d.day == 31 and dc.add_months(d, 1).day < 31)
    assert clamped.day == 31


def test_actual_day_counts() -> None:
    a, b = date(2026, 4, 2), date(2026, 6, 15)
    for year in ("calendar", "ACT/365F", "ACT/360"):
        assert dc.day_count(a, b, year) == 74
    assert dc.day_count(a, a, "calendar") == 0


def test_30e_360_is_its_own_formula_and_additive() -> None:
    """30E/360: each date's day capped at 30; days = 360 ΔY + 30 ΔM + ΔD (design §8.3: « its own day
    formula, not end - start »)."""
    assert dc.day_count(date(2026, 1, 31), date(2026, 3, 1), "30E/360") == 31
    assert dc.day_count(date(2026, 2, 28), date(2026, 3, 31), "30E/360") == 32
    assert dc.day_count(date(2026, 1, 15), date(2027, 1, 15), "30E/360") == 360
    a, b, c = date(2026, 1, 31), date(2026, 2, 28), date(2026, 5, 31)
    assert dc.day_count(a, b, "30E/360") + dc.day_count(b, c, "30E/360") == dc.day_count(
        a, c, "30E/360"
    )


def test_30_360_bond_basis() -> None:
    """30/360 (ISDA bond basis): D1 = 31 → 30; D2 = 31 → 30 only when D1 ≥ 30."""
    assert dc.day_count(date(2026, 1, 31), date(2026, 3, 31), "30/360") == 60
    assert dc.day_count(date(2026, 1, 15), date(2026, 3, 31), "30/360") == 76
    assert dc.day_count(date(2026, 1, 30), date(2026, 3, 31), "30/360") == 60


def test_basis_per_convention() -> None:
    assert dc.basis(date(2026, 5, 1), "calendar") == 365
    assert dc.basis(date(2028, 5, 1), "calendar") == 366
    assert dc.basis(date(2024, 12, 31), "calendar") == 366
    assert dc.basis(date(2028, 5, 1), "ACT/365F") == 365
    for year in ("ACT/360", "30/360", "30E/360"):
        assert dc.basis(date(2028, 5, 1), year) == 360


def test_calendar_splits_only_where_the_year_length_changes() -> None:
    """D2: 2025 → 2026 (365 → 365) is not a split; 2027 → 2028 (365 → 366) and 2028 → 2029 are."""
    assert dc.basis_changes(date(2025, 3, 1), date(2026, 9, 1), "calendar") == []
    assert dc.basis_changes(date(2027, 3, 1), date(2029, 9, 1), "calendar") == [
        date(2028, 1, 1),
        date(2029, 1, 1),
    ]
    assert dc.basis_changes(date(2027, 3, 1), date(2029, 9, 1), "ACT/365F") == []


def test_conventions_from_a_pack_block_and_refusals() -> None:
    c = dc.Conventions.from_json(
        {
            "first_day_offset": 1,
            "period": "half_open",
            "year": "calendar",
            "rounding": "half_up_per_line",
        }
    )
    assert (c.first_day_offset, c.year, c.rounding) == (1, "calendar", "half_up_per_line")
    for bad in (
        {"first_day_offset": 2, "year": "calendar", "rounding": "half_up_per_line"},
        {"first_day_offset": 1, "year": "ACT/366", "rounding": "half_up_per_line"},
        {"first_day_offset": 1, "year": "calendar", "rounding": "banker"},
        {"first_day_offset": 1, "year": "calendar", "rounding": "half_up_per_line", "x": 1},
    ):
        with pytest.raises(ValueError):
            dc.Conventions.from_json(bad)


@settings(max_examples=300, deadline=None)
@given(a=days(), k=st.integers(0, 900), m=st.integers(0, 900))
def test_actual_days_are_additive(a: date, k: int, m: int) -> None:
    b, c = a + timedelta(days=k), a + timedelta(days=k + m)
    for year in ("calendar", "ACT/365F", "ACT/360", "30E/360"):
        assert dc.day_count(a, b, year) + dc.day_count(b, c, year) == dc.day_count(a, c, year)
