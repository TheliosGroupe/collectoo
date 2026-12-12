"""A pack's rate forms over the RateBook (design §7.1 « Rate sources », §2.2 #5, §6.4; plan
docs/design/m3a-4-plan.md §1).

Every rate is an integer number of micro-percent, evaluated exactly: `times` and `plus_pp` in
rationals, the result refused if it needs more than six decimals (design §8.4). A rate is read per
day; it changes only at a semester's first day (legal and ECB rates, design §6.4) or where the
owner's category changes (CMF L313-2: « […] un taux applicable lorsque le créancier est une personne
physique n'agissant pas pour des besoins professionnels et un taux applicable dans tous les autres
cas »).

Three outcomes: a `RateAt`; a `RateGap` (a published rate missing: the stream is provisional from
that day, never guessed, design §6.5); a `RateBlock` (an input missing: the stream is blocked,
design §3.3 #8)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from fractions import Fraction
from typing import Any

from collectoo_worker.engine.facts import CreditorTerms, OwnerPeriod, term
from collectoo_worker.engine.numbers import MICRO, percent_micro
from collectoo_worker.engine.rates import Missing, RateBook, semester_end, semester_start


@dataclass(frozen=True, slots=True)
class RateAt:
    micro: int
    rows: tuple[str, ...]  # rate_value ids read (empty: a contract or CGV term)


@dataclass(frozen=True, slots=True)
class RateGap:
    index: str
    semester: str


@dataclass(frozen=True, slots=True)
class RateBlock:
    reason: str  # input_missing | owner_category_missing | rate_precision
    detail: str


Rated = RateAt | RateGap | RateBlock


def _scaled(micro: int, times: str | None, plus_pp: str | None) -> int | RateBlock:
    value = Fraction(micro)
    if times is not None:
        value *= Fraction(Decimal(times))
    if plus_pp is not None:
        value += percent_micro(plus_pp)
    if value.denominator != 1:
        return RateBlock("rate_precision", "a rate beyond six decimals (design §8.4)")
    return int(value)


class Rater:
    """Rates of one file: its book, its terms, its owners."""

    def __init__(
        self,
        book: RateBook,
        *,
        known_at: datetime | None,
        contract_terms: Mapping[str, Any],
        creditor_terms: CreditorTerms | None,
        owners: Sequence[OwnerPeriod],
    ) -> None:
        self.book = book
        self.known_at = known_at
        self.contract_terms = contract_terms
        self.creditor_terms = creditor_terms
        self.owners = sorted(owners, key=lambda o: o.start)
        self.rows_read: dict[str, int] = {}
        # a rate changes only at a semester's first day or an owner's change: one evaluation each
        self._cache: dict[tuple[int, date, str | None], Rated] = {}

    # -- inputs -----------------------------------------------------------------------------------

    def input(self, path: str) -> Any:
        if path == "creditor_terms.penalty_clause":
            return self.creditor_terms.penalty_clause if self.creditor_terms else None
        if path == "creditor_terms.cgv_rate_percent":
            return self.creditor_terms.cgv_rate_percent if self.creditor_terms else None
        if path == "creditor_terms.cgv_legal_multiple":
            return self.creditor_terms.legal_multiple if self.creditor_terms else None
        return term(self.contract_terms, path)

    def category(self, day: date) -> str | None:
        current = None
        for o in self.owners:
            if o.start <= day:
                current = o.category
        return current

    # -- evaluation -------------------------------------------------------------------------------

    def at(self, spec: Mapping[str, Any], day: date) -> Rated:
        key = (id(spec), semester_start(day), self.category(day))
        if key not in self._cache:
            self._cache[key] = self._at(spec, day)
        return self._cache[key]

    def _at(self, spec: Mapping[str, Any], day: date) -> Rated:  # noqa: PLR0911 - one per form
        if "lowest_of" in spec:
            parts = [self.at(s, day) for s in spec["lowest_of"]]
            for p in parts:
                if not isinstance(p, RateAt):
                    return p
            ok = [p for p in parts if isinstance(p, RateAt)]
            low = min(p.micro for p in ok)
            return RateAt(low, tuple(sorted({r for p in ok for r in p.rows})))
        if "one_of" in spec:
            missing = []
            for s in spec["one_of"]:
                r = self.at(s, day)
                if isinstance(r, RateBlock) and r.reason == "input_missing":
                    missing.append(r.detail)
                    continue
                return r
            return RateBlock("input_missing", " | ".join(missing))
        if "by_input" in spec:
            value = self.input(spec["by_input"])
            if value is None or value not in spec["cases"]:
                return RateBlock("input_missing", spec["by_input"])
            return self.at(spec["cases"][value], day)
        if "term" in spec:
            return self._term(spec)
        return self._index(spec, day)

    def _term(self, spec: Mapping[str, Any]) -> Rated:
        text = self.input(spec["term"])
        if text is None:
            return RateBlock("input_missing", spec["term"])
        micro = percent_micro(str(text))
        if "plus_term_pp" in spec:
            pp = self.input(spec["plus_term_pp"])
            if pp is None:
                return RateBlock("input_missing", spec["plus_term_pp"])
            micro += percent_micro(str(pp))
        if "plus_pp" in spec:
            micro += percent_micro(spec["plus_pp"])
        return RateAt(micro, ())

    def _index(self, spec: Mapping[str, Any], day: date) -> Rated:
        name = spec["index"]
        if name == "legal_rate":
            category = spec.get("category", "creditor")
            if category == "creditor":
                category = self.category(day)
                if category is None:
                    return RateBlock("owner_category_missing", "owner")
            index = f"legal_rate_{category}"
        elif name == "ecb_mro":
            index = "ecb_mro"
        else:  # pragma: no cover - the loader refuses an unknown index (§7.6 rule 13)
            raise ValueError(f"unknown index {name}")
        times = spec.get("times")
        if "times_term" in spec:
            # a clause's multiple of the index (« 3 fois le taux légal », M3b-1): the clause's own
            # figure, as text
            times = self.input(spec["times_term"])
            if times is None:
                return RateBlock("input_missing", spec["times_term"])
            times = str(times)
        value = self.book.value(index, day, self.known_at)
        if isinstance(value, Missing):
            return RateGap(value.index, value.semester)
        self.rows_read[str(value.row_id)] = value.micro
        scaled = _scaled(value.micro, times, spec.get("plus_pp"))
        if isinstance(scaled, RateBlock):
            return scaled
        return RateAt(scaled, (str(value.row_id),))

    def boundaries(self, a: date, b: date) -> list[date]:
        """Days in (a, b) where a rate may change: semester starts and owner changes."""
        out = {o.start for o in self.owners if a < o.start < b}
        day = semester_end(semester_start(a))
        while day < b:
            out.add(day)
            day = semester_end(day)
        return sorted(out)


def is_index_rate(spec: Mapping[str, Any]) -> bool:
    """Whether a rate form reads an index (so it may change at a semester's start)."""
    if "index" in spec:
        return True
    nested: list[Mapping[str, Any]] = []
    for key in ("lowest_of", "one_of"):
        nested += list(spec.get(key, ()))
    nested += list(spec.get("cases", {}).values())
    return any(is_index_rate(s) for s in nested)


__all__ = ["MICRO", "RateAt", "RateBlock", "RateGap", "Rated", "Rater", "is_index_rate"]
