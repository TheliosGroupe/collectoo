"""The RateBook (design §6.4; plan docs/design/m3a-1-plan.md §2.2; ADR-0015).

Every M3 index is read per semester: `value(index, day, known_at)` is the current row covering the
first day of the day's semester —
* for a legal rate (CMF L313-2: « calculé semestriellement »), the semester's row: the arrêté's
  value for the semester containing the day;
* for the ECB main refinancing operations rate, the observation of 1 January (H1) or 1 July (H2):
  « le taux applicable pendant le premier semestre […] est le taux en vigueur au 1er janvier […]
  second semestre […] au 1er juillet » (C. com. L441-10 II). The other months' observations are
  never read.

Otherwise `Missing(index, semester)`: the engine never guesses, derives nor carries a rate over.

« As known at »: a row is known from its `recorded_at` (rows built from the YAML carry none: known
from the start); the current row of a period is the latest revision known at `known_at` (none
given: the latest). A correction supersedes a row with the next revision, over the same period.

Pure: no I/O, no clock, no float. The SQL twin is private.rate_at (parity-tested on 10,000 draws).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from itertools import pairwise
from typing import Literal
from uuid import UUID

Periodicity = Literal["semester", "observation"]

#: The indices M3 reads (public.rate_index; a test checks the table equals this).
INDICES: Mapping[str, Periodicity] = {
    "ecb_mro": "observation",
    "legal_rate_consumer_creditor": "semester",
    "legal_rate_other": "semester",
}

#: A rate is an integer number of micro-percent: 6,84 % = 6_840_000.
MICRO = 1_000_000


class RateBookError(ValueError):
    """Rows that cannot form a book (overlap, broken supersede chain, wrong shape), or an
    unknown index."""


def semester_start(day: date) -> date:
    return date(day.year, 1 if day.month <= 6 else 7, 1)


def semester_end(start: date) -> date:
    """The first day after the semester starting on `start` (exclusive end)."""
    return date(start.year, 7, 1) if start.month == 1 else date(start.year + 1, 1, 1)


def next_semester_start(day: date) -> date:
    return semester_end(semester_start(day))


def semester_of(day: date) -> str:
    """« 2026-H2 »."""
    return f"{day.year}-H{1 if day.month <= 6 else 2}"


@dataclass(frozen=True)
class RateRow:
    """One row of public.rate_value (or of the YAML it is generated from)."""

    id: UUID
    index: str
    valid_from: date
    valid_to: date  # exclusive
    revision: int
    micro: int
    supersedes_id: UUID | None
    recorded_at: datetime | None  # None: known from the start (rows built from the YAML)


@dataclass(frozen=True)
class Rate:
    index: str
    semester: str
    micro: int
    row_id: UUID
    revision: int
    valid_from: date
    valid_to: date


@dataclass(frozen=True)
class Missing:
    index: str
    semester: str


@dataclass(frozen=True)
class MissingSemester:
    """A semester without a rate for an index: `p0` once the semester has begun."""

    index: str
    semester: str
    first_day: date
    p0: bool


def _shape(row: RateRow) -> None:
    periodicity = INDICES.get(row.index)
    if periodicity is None:
        raise RateBookError(f"rates: unknown index {row.index!r}")
    if periodicity == "semester":
        start = semester_start(row.valid_from)
        if (row.valid_from, row.valid_to) != (start, semester_end(start)):
            raise RateBookError(
                f"rates: a {row.index} row is a semester (1 January or 1 July, six months),"
                f" not {row.valid_from} → {row.valid_to}"
            )
    elif row.valid_to != row.valid_from + timedelta(days=1):
        raise RateBookError(
            f"rates: an {row.index} observation lasts one day,"
            f" not {row.valid_from} → {row.valid_to}"
        )
    if row.revision < 1 or (row.revision == 1) != (row.supersedes_id is None):
        raise RateBookError(
            f"rates: revision {row.revision} of {row.index} {row.valid_from}: an original row is"
            " revision 1, a correction supersedes the previous revision"
        )


def _supersede(row: RateRow, target: RateRow | None, superseded: dict[UUID, RateRow]) -> None:
    """A correction: an existing row of the same index and period, the next revision, once."""
    name = f"{row.index} {row.valid_from} r{row.revision}"
    if target is None:
        raise RateBookError(f"rates: {name} supersedes no row")
    if (target.index, target.valid_from, target.valid_to) != (
        row.index,
        row.valid_from,
        row.valid_to,
    ):
        raise RateBookError(
            f"rates: a correction is of its row's index and period: {name} supersedes"
            f" {target.index} {target.valid_from}"
        )
    if row.revision != target.revision + 1:
        raise RateBookError(f"rates: {name}: revision {row.revision} after {target.revision}")
    if target.id in superseded:
        raise RateBookError(
            f"rates: {target.index} {target.valid_from} r{target.revision} superseded twice"
        )
    superseded[target.id] = row


class RateBook:
    """The rate rows of the indices, validated; lookups by (index, day, known_at)."""

    def __init__(self, rows: Iterable[RateRow]) -> None:
        by_id: dict[UUID, RateRow] = {}
        for row in rows:
            _shape(row)
            if row.id in by_id:
                raise RateBookError(f"rates: row {row.id} appears twice")
            by_id[row.id] = row
        originals: dict[str, list[RateRow]] = {}
        superseded: dict[UUID, RateRow] = {}
        for row in by_id.values():
            if row.supersedes_id is None:
                originals.setdefault(row.index, []).append(row)
            else:
                _supersede(row, by_id.get(row.supersedes_id), superseded)
        # the originals of an index never overlap; each chain (r1 → r2 → …) covers one period
        self._chains: dict[tuple[str, date], tuple[RateRow, ...]] = {}
        for index, of_index in originals.items():
            ordered = sorted(of_index, key=lambda r: r.valid_from)
            for a, b in pairwise(ordered):
                if b.valid_from < a.valid_to:
                    raise RateBookError(
                        f"rates: {index} rows overlap ({a.valid_from} and {b.valid_from})"
                    )
            for first in ordered:
                chain = [first]
                while chain[-1].id in superseded:
                    chain.append(superseded[chain[-1].id])
                self._chains[(index, first.valid_from)] = tuple(chain)
        self.rows: tuple[RateRow, ...] = tuple(
            sorted(by_id.values(), key=lambda r: (r.index, r.valid_from, r.revision))
        )

    def value(self, index: str, day: date, known_at: datetime | None = None) -> Rate | Missing:
        if index not in INDICES:
            raise RateBookError(f"rates: unknown index {index!r}")
        start = semester_start(day)
        semester = semester_of(day)
        current: RateRow | None = None
        for row in self._chains.get((index, start), ()):
            if known_at is None or row.recorded_at is None or row.recorded_at <= known_at:
                current = row
            else:
                break
        if current is None:
            return Missing(index=index, semester=semester)
        return Rate(
            index=index,
            semester=semester,
            micro=current.micro,
            row_id=current.id,
            revision=current.revision,
            valid_from=current.valid_from,
            valid_to=current.valid_to,
        )


def missing_semesters(book: RateBook, today: date) -> list[MissingSemester]:
    """The alert `rate_next_semester_missing` (design §6.5; SQL: public.rate_semesters_missing):
    per index, today's semester when it has no rate (P0, from its first day), and — from 1 June in
    H1, from 1 December in H2 — the next semester when it has none. Sorted by semester, then
    index."""
    out: list[MissingSemester] = []
    current = semester_start(today)
    candidates = [(current, True)]
    if today.month in (6, 12):
        candidates.append((next_semester_start(today), False))
    for first_day, p0 in candidates:
        for index in sorted(INDICES):
            if isinstance(book.value(index, first_day), Missing):
                out.append(MissingSemester(index, semester_of(first_day), first_day, p0))
    return out
