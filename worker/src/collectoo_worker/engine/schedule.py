"""The amortisation schedule (design §8.3 « Schedule interest »; ROADMAP M3-07 rebuild, here as a
pure function; the import and the instalment items come with M3b-3).

French constant instalments: the periodic rate is the annual rate / 12, the instalment `P x r / (1 -
(1 + r)⁻ⁿ)` computed exactly and rounded half-up to the cent, each period's interest `CRD x r`
rounded half-up, the capital the rest, the last instalment adjusted so that the capital adds up to
the principal (property 19). A rate of zero gives P / n. Exact rationals throughout."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import date
from fractions import Fraction
from typing import Any

from collectoo_worker.engine.daycount import add_months
from collectoo_worker.engine.facts import ScheduleLine
from collectoo_worker.engine.numbers import MICRO, percent_micro, round_half_up

__all__ = ["ScheduleLine", "capital_after_last_due", "from_terms", "instalment", "rebuild"]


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
    last = max(((x.seq, x.crd_after_minor) for x in lines if x.due_date <= day), default=None)
    if last is not None:
        return last[1]
    if not lines:
        raise ValueError("capital_after_last_due: no schedule")
    first = min(lines, key=lambda x: x.seq)
    return first.crd_after_minor + first.capital_minor


#: Why no schedule is rebuilt (review round 1, UI-6: the card says what to do for each): the terms
#: lack the capital lent, the rate, the term or the first due date; the instalments are not monthly;
#: a deferral; several loans share the file's terms (the loader's).
MISSING_WHY = ("terms_incomplete", "not_monthly", "deferral", "several_loans")


def from_terms(item_id: str, terms: Mapping[str, Any]) -> list[ScheduleLine] | str:
    """A loan's schedule rebuilt from its contract terms (M3b-3, plan docs/design/m3b-3-plan.md §4;
    ROADMAP M3-07), or why it cannot be: the terms must give the capital lent (`principal_minor`),
    the rate, the term and the first due date (`terms_incomplete`), monthly (`not_monthly`),
    without a deferral (`deferral`); a recorded instalment the rebuild does not give blocks it
    (`schedule_mismatch`): never a guess. Each line is marked `rebuilt`: the contract's own table,
    never one a replacement (`replay.REPLACEMENTS`) put in place."""
    principal = terms.get("principal_minor")
    rate = terms.get("contract_rate_percent")
    months = terms.get("term_months")
    first = terms.get("first_due_date")
    if not (isinstance(principal, int) and isinstance(months, int) and rate and first):
        return "terms_incomplete"
    if terms.get("payment_frequency", "monthly") != "monthly":
        return "not_monthly"
    if terms.get("deferred_payment_months"):
        return "deferral"
    rate_micro = percent_micro(str(rate))
    lines = rebuild(
        item_id,
        principal_minor=principal,
        rate_micro=rate_micro,
        months=months,
        first_due=first if isinstance(first, date) else date.fromisoformat(str(first)),
    )
    recorded = terms.get("instalment_minor")
    if recorded is not None and recorded != instalment(principal, rate_micro, months):
        return "schedule_mismatch"
    return [replace(x, rebuilt=True) for x in lines]
