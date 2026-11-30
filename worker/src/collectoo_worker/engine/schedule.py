"""The amortisation schedule (design §8.3 « Schedule interest »; ROADMAP M3-07 rebuild, here as a
pure function; the import and the instalment items come with M3b-3).

French constant instalments: the periodic rate is the annual rate / 12, the instalment `P x r / (1 -
(1 + r)⁻ⁿ)` computed exactly and rounded half-up to the cent, each period's interest `CRD x r`
rounded half-up, the capital the rest, the last instalment adjusted so that the capital adds up to
the principal (property 19). A rate of zero gives P / n. Exact rationals throughout."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from fractions import Fraction

from collectoo_worker.engine.daycount import add_months
from collectoo_worker.engine.facts import ScheduleLine
from collectoo_worker.engine.numbers import MICRO, round_half_up

__all__ = ["ScheduleLine", "capital_after_last_due", "instalment", "rebuild"]


def _half_up(x: Fraction) -> int:
    return round_half_up(x.numerator, x.denominator)


def _monthly(rate_micro: int) -> Fraction:
    return Fraction(rate_micro, 100 * MICRO * 12)


def instalment(principal_minor: int, rate_micro: int, months: int) -> int:
    """The constant monthly instalment, half-up to the cent."""
    if principal_minor < 0 or rate_micro < 0 or months < 1:
        raise ValueError("instalment: principal ≥ 0, rate ≥ 0, months ≥ 1")
    r = _monthly(rate_micro)
    if r == 0:
        return _half_up(Fraction(principal_minor, months))
    growth = (1 + r) ** months  # P·r / (1 - (1 + r)^-n) = P·r·(1 + r)^n / ((1 + r)^n - 1)
    return _half_up(Fraction(principal_minor * r * growth, growth - 1))


def rebuild(
    item_id: str, *, principal_minor: int, rate_micro: int, months: int, first_due: date
) -> list[ScheduleLine]:
    r = _monthly(rate_micro)
    inst = instalment(principal_minor, rate_micro, months)
    crd = principal_minor
    out = []
    for seq in range(1, months + 1):
        interest = _half_up(crd * r)
        capital = crd if seq == months else min(max(inst - interest, 0), crd)
        crd -= capital
        out.append(
            ScheduleLine(
                item_id=item_id,
                seq=seq,
                due_date=add_months(first_due, seq - 1),
                capital_minor=capital,
                interest_minor=interest,
                crd_after_minor=crd,
            )
        )
    return out


def capital_after_last_due(lines: Sequence[ScheduleLine], day: date) -> int:
    """The capital remaining after the last instalment due on or before `day` (the whole principal
    when none is due yet): D312-16's base at the acceleration (design §7.5, OQ-61 default)."""
    due = [x for x in lines if x.due_date <= day]
    if due:
        return max(due, key=lambda x: x.seq).crd_after_minor
    if not lines:
        raise ValueError("capital_after_last_due: no schedule")
    first = min(lines, key=lambda x: x.seq)
    return first.crd_after_minor + first.capital_minor
