"""Economic segments (design §8.2, §8.4; plan docs/design/m3a-4-plan.md §1).

An economic segment is a maximal `[a, b)` per (item, stream) where the base, the rate value, the
basis and the state are constant: the replay keeps one open segment per (item, stream) and extends
it while the value it computes for the next breakpoint is equal, so a posting date, an equal rate
row or a pack-version date never splits a line. A line is rounded once, half-up
(`numbers.segment_amount`).

Interest of the days before a date D inside an open segment (a payment, a charge base, a
capitalisation, a posting point) is `round(exact[a, D))`; the replay credits only what that adds to
what it credited before, and the line's own rounding when it closes, so totals never depend on when
amounts were read (design §8.4: « A posting inside a segment posts round(exact[a, p)) - (already
posted for this segment) »)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from collectoo_worker.engine.daycount import day_count
from collectoo_worker.engine.numbers import segment_amount


@dataclass(frozen=True, slots=True)
class Value:
    """What a stream accrues on a day: equal values extend a segment."""

    base_minor: int
    rate_micro: int
    basis: int
    kept: bool
    base_components: tuple[str, ...]


@dataclass(slots=True)
class OpenSegment:
    start: date
    value: Value
    year: str  # the day-count convention
    rows: set[str]
    credited: int = 0

    def amount_to(self, day: date) -> int:
        """round(exact[start, day))."""
        v = self.value
        return segment_amount(
            v.base_minor, v.rate_micro, day_count(self.start, day, self.year), v.basis
        )

    def crystallise(self, day: date) -> int:
        """What [start, day) adds to what was credited (≥ 0: the exact amount never decreases)."""
        amount = self.amount_to(day)
        delta = amount - self.credited
        self.credited = amount
        return delta
