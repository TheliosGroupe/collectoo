"""The engine's numbers (design §8.4; plan docs/design/m3a-4-plan.md §1): exact integers, half-up
once.

Properties (design §14.2):
* 1 — a zero rate or a zero base gives zero;
* 11 — the exact rounding equals the `fractions.Fraction` reference."""

from __future__ import annotations

from fractions import Fraction

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from collectoo_worker.engine import numbers as n


def _reference(base: int, rate_micro: int, days: int, basis: int) -> int:
    """Half-up of the exact amount, written with Fraction (the reference the design asks for)."""
    exact = Fraction(base) * Fraction(rate_micro, n.MICRO) / 100 * days / basis
    floor = exact.numerator // exact.denominator
    return floor + (1 if exact - floor >= Fraction(1, 2) else 0)


@settings(max_examples=500, deadline=None)
@given(
    base=st.integers(0, 10**13),
    rate=st.integers(0, 100 * n.MICRO),
    days=st.integers(0, 4000),
    basis=st.sampled_from([360, 365, 366]),
)
def test_property_11_exact_rounding_equals_the_fraction_reference(
    base: int, rate: int, days: int, basis: int
) -> None:
    assert n.segment_amount(base, rate, days, basis) == _reference(base, rate, days, basis)


@settings(max_examples=200, deadline=None)
@given(
    base=st.integers(0, 10**13),
    rate=st.integers(0, 100 * n.MICRO),
    days=st.integers(0, 4000),
    basis=st.sampled_from([360, 365, 366]),
)
def test_property_1_zero_rate_or_zero_base_gives_zero(
    base: int, rate: int, days: int, basis: int
) -> None:
    assert n.segment_amount(0, rate, days, basis) == 0
    assert n.segment_amount(base, 0, days, basis) == 0
    assert n.segment_amount(base, rate, 0, basis) == 0


def test_half_up_at_the_half() -> None:
    assert n.round_half_up(1, 2) == 1  # 0.5 → 1
    assert n.round_half_up(3, 2) == 2  # 1.5 → 2
    assert n.round_half_up(5, 2) == 3  # 2.5 → 3 (half-up, not banker's)
    assert n.round_half_up(49, 100) == 0
    assert n.round_half_up(0, 7) == 0
    with pytest.raises(ValueError):
        n.round_half_up(-1, 2)
    with pytest.raises(ValueError):
        n.round_half_up(1, 0)


def test_the_worked_examples_lines() -> None:
    """Design §12 lines, to the cent: 12 000,00 x 7,86 % x 74/365 = 191,22; 7 231,22 x 8,25 % x
    122/365 = 199,40; 4 246,66 x 6 % x 89/365 = 62,13; 480,00 x 2,62 % x 102/365 = 3,51."""
    assert n.segment_amount(1_200_000, 7_860_000, 74, 365) == 19_122
    assert n.segment_amount(723_122, 7_860_000, 16, 365) == 2_492
    assert n.segment_amount(723_122, 8_250_000, 122, 365) == 19_940
    assert n.segment_amount(424_666, 6_000_000, 89, 365) == 6_213
    assert n.segment_amount(48_000, 2_620_000, 102, 365) == 351


def test_percent_text_to_micro_and_back() -> None:
    assert n.percent_micro("7.86") == 7_860_000
    assert n.percent_micro("2.750000") == 2_750_000
    assert n.percent_micro("10") == 10_000_000
    assert n.percent_micro("0.000001") == 1
    for bad in ("7.8600001", "-1", "1e2", "", " 7.86", "7,86", "abc", "100.5"):
        with pytest.raises(ValueError):
            n.percent_micro(bad)
    assert n.micro_text(7_860_000) == "7.86"
    assert n.micro_text(7_200_000) == "7.20"
    assert n.micro_text(2_620_001) == "2.620001"
    assert n.micro_text(0) == "0.00"


def test_euros_text_to_minor_and_back() -> None:
    assert n.euros_minor("191.22") == 19_122
    assert n.euros_minor("12000.00") == 1_200_000
    assert n.euros_minor("12000") == 1_200_000
    assert n.euros_minor("-200.00") == -20_000
    assert n.euros_minor("0.5") == 50
    for bad in ("191.225", "1e3", "", "12 000,00", "--1", "1.", ".5"):
        with pytest.raises(ValueError):
            n.euros_minor(bad)
    assert n.minor_text(19_122) == "191.22"
    assert n.minor_text(-5) == "-0.05"
    assert n.minor_fr(745_554) == "7 455,54"
    assert n.minor_fr(-2_000) == "-20,00"


def test_percent_of_rounds_half_up() -> None:
    """D312-16: 8 % x 3 385,76 € = 270,8608 → 270,86; 5 % x 19 628,93 = 981,4465 → 981,45."""
    assert n.percent_of(338_576, 8_000_000) == 27_086
    assert n.percent_of(1_962_893, 5_000_000) == 98_145
    assert n.percent_of(0, 8_000_000) == 0
