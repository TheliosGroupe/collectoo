"""Hypothesis strategies for the engine's properties (design §14.2 #24): the date generators reach
29 February and the days around it (1 March of a year before a leap year), semester edges (31
December, 1 January, 30 June, 1 July), month-end clamping (31st of a month followed by a shorter
one) and an event and a payment on the same day."""

from __future__ import annotations

from datetime import date, timedelta

from hypothesis import strategies as st

#: Days the generators favour: every edge the engine splits or clamps on.
EDGE_DAYS = (
    date(2024, 2, 29),
    date(2028, 2, 29),
    date(2023, 2, 28),
    date(2024, 2, 28),
    date(2023, 3, 1),
    date(2027, 3, 1),
    date(2024, 3, 1),
    date(2025, 12, 31),
    date(2026, 1, 1),
    date(2026, 6, 30),
    date(2026, 7, 1),
    date(2024, 12, 31),
    date(2025, 1, 1),
    date(2026, 1, 31),
    date(2026, 3, 31),
    date(2026, 8, 31),
    date(2025, 10, 31),
)


def days(lo: date = date(2019, 1, 1), hi: date = date(2030, 12, 31)) -> st.SearchStrategy[date]:
    """A day in [lo, hi], an edge day one time in three."""
    edges = [d for d in EDGE_DAYS if lo <= d <= hi]
    plain = st.dates(min_value=lo, max_value=hi)
    if not edges:
        return plain
    return st.one_of(plain, plain, st.sampled_from(edges))


def offsets(max_days: int = 400) -> st.SearchStrategy[int]:
    """A whole number of days, 0 included."""
    return st.integers(0, max_days)


def after(day: date, max_days: int = 400) -> st.SearchStrategy[date]:
    return offsets(max_days).map(lambda k: day + timedelta(days=k))
