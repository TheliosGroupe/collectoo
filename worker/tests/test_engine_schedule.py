"""The rebuilt schedule (design §8.3 « Schedule interest »: monthly rate = annual / 12, rounded per
period; the last instalment adjusts), checked against the worked examples' extracts
(CALCULATION_RULES §6) and property 19 (design §14.2: Σ capital = principal, the CRD never negative,
the last instalment adjusts)."""

from __future__ import annotations

from datetime import date
from itertools import pairwise

from hypothesis import given, settings
from hypothesis import strategies as st

from collectoo_worker.engine import schedule as sc


def _row(lines: list[sc.ScheduleLine], seq: int) -> tuple[date, int, int, int, int]:
    x = lines[seq - 1]
    return (
        x.due_date,
        x.capital_minor + x.interest_minor,
        x.interest_minor,
        x.capital_minor,
        x.crd_after_minor,
    )


def test_example_1_schedule_extract() -> None:
    """10 000,00 € at 6 % over 48 months from 2023-04-05: instalment 234,85 €; #29 … #32 as
    printed."""
    lines = sc.rebuild(
        "L", principal_minor=1_000_000, rate_micro=6_000_000, months=48, first_due=date(2023, 4, 5)
    )
    assert sc.instalment(1_000_000, 6_000_000, 48) == 23_485
    assert _row(lines, 29) == (date(2025, 8, 5), 23_485, 2_230, 21_255, 424_666)
    assert _row(lines, 30) == (date(2025, 9, 5), 23_485, 2_123, 21_362, 403_304)
    assert _row(lines, 31) == (date(2025, 10, 5), 23_485, 2_017, 21_468, 381_836)
    assert _row(lines, 32) == (date(2025, 11, 5), 23_485, 1_909, 21_576, 360_260)
    # finding F1 (plan §7): #33 falls due on 2025-12-05, before the 2025-12-10 acceleration
    assert _row(lines, 33) == (date(2025, 12, 5), 23_485, 1_801, 21_684, 338_576)


def test_example_2_schedule_extract() -> None:
    """50 000,00 € at 4,20 % over 60 months from 2022-07-10: instalment 925,35 €; #38, #39 as
    printed."""
    lines = sc.rebuild(
        "P", principal_minor=5_000_000, rate_micro=4_200_000, months=60, first_due=date(2022, 7, 10)
    )
    assert sc.instalment(5_000_000, 4_200_000, 60) == 92_535
    assert _row(lines, 38) == (date(2025, 8, 10), 92_535, 7_145, 85_390, 1_956_047)
    assert _row(lines, 39) == (date(2025, 9, 10), 92_535, 6_846, 85_689, 1_870_358)


def test_lookups() -> None:
    lines = sc.rebuild(
        "L", principal_minor=1_000_000, rate_micro=6_000_000, months=48, first_due=date(2023, 4, 5)
    )
    assert sc.capital_after_last_due(lines, date(2025, 12, 10)) == 338_576
    assert sc.capital_after_last_due(lines, date(2025, 12, 5)) == 338_576  # due that day: due
    assert sc.capital_after_last_due(lines, date(2025, 12, 4)) == 360_260
    assert sc.capital_after_last_due(lines, date(2023, 4, 4)) == 1_000_000  # nothing due yet


@settings(max_examples=300, deadline=None)
@given(
    principal=st.integers(1, 10**9),
    rate=st.integers(0, 20 * 1_000_000),
    months=st.integers(1, 360),
    first=st.dates(min_value=date(2015, 1, 1), max_value=date(2030, 12, 31)),
)
def test_property_19_capital_sums_to_principal_crd_never_negative_last_adjusts(
    principal: int, rate: int, months: int, first: date
) -> None:
    lines = sc.rebuild(
        "L", principal_minor=principal, rate_micro=rate, months=months, first_due=first
    )
    assert len(lines) == months
    assert sum(x.capital_minor for x in lines) == principal
    assert all(x.crd_after_minor >= 0 for x in lines)
    assert all(x.capital_minor >= 0 and x.interest_minor >= 0 for x in lines)
    assert lines[-1].crd_after_minor == 0
    inst = sc.instalment(principal, rate, months)
    # every instalment but the last is the constant one; the last adjusts to close the loan
    assert all(
        x.capital_minor + x.interest_minor == inst for x in lines[:-1] if x.crd_after_minor > 0
    )
    crd = principal
    for x in lines:
        assert x.crd_after_minor == crd - x.capital_minor
        crd = x.crd_after_minor
    assert [x.seq for x in lines] == list(range(1, months + 1))
    assert all(a.due_date < b.due_date for a, b in pairwise(lines))
