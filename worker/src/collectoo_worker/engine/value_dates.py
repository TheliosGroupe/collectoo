"""A bank payment's date, by construction (M3b-1 follow-up review rounds 5 and 6; brief B4; founder
question 25, default corrected 2026-12-04; OQ-62 open for counsel). Pure: no I/O, no clock, no
float.

Founder question 25 counts a bank payment from the EARLIER of its booking and value dates
(`facts.payment_day`), on the premise that the earlier date « claims less ». Reading a payment
earlier changes which lines it takes and which ones later cash takes, so it can claim more (review
rounds 1 to 4 found five shapes: a netting, another payment or a direct payment taken back between
the two dates, a correction after the payment, a return reordering the lines; ADR-0015). So the
premise is checked, not assumed: a file with a payment the earlier date would count before its
booking date (never before our servicing start) is replayed twice — every such payment at its
earlier date (the earlier-date reading), and every payment at its booking date (the booking-date
reading) — and the reading that claims less on the calculation date (`through`, the day the
figures are given for) is used, the earlier-date reading on a tie (exact, to the cent, no
allowance). The figure given is so never more than either reading's that day. Read at the booking
dates, the file carries one note with that day and both claims (`payment_booking_date`, detail
« count:earlier:booked:currency:starts »). A file with no such payment is replayed once.

Review round 6 (new:booking-fallback-claims-more-today-than-the-earlier-date): round 5 compared the
claims of EVERY day from our servicing start and kept the booking dates if the earlier dates claimed
more on any one, even by a cent months before; the file could then show, on the calculation date, a
claim well above the earlier dates' (435,15 € against 398,99 €, golden
`earlier-dates-claim-more-before-the-calculation-date`). Each day's figures come from a replay
through that day, so comparing on the calculation date gives on every day the lower of the two
readings' claims; the reading used can change from one calculation date to the next.

A note says a payment « retenu » or « compté » only when the reading used imputes it: from the day
a file is hors calcul the replay imputes none and says so of each (`allocation_outside_engine`).

The claim compared is the file's total claim (`Replay.totals()["total"]`) alone: money a reading
leaves unallocated (an overpayment, to refund) is not set against it (founder question 27, default:
the claim alone, so the figure given is never more than the booking dates' claim on its calculation
date; ADR-0015 « M3b-1 follow-up review round 5 »)."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import date

from collectoo_worker.engine.facts import Facts
from collectoo_worker.engine.replay import Note, Replay

#: The card's notes (apps/web/src/lib/calc/card.ts): one per payment counted from its earlier date
#: when that reading is used; one for the file when it is read at its booking dates instead.
EARLIER_NOTE = "payment_value_date"
BOOKED_NOTE = "payment_booking_date"


@dataclass(frozen=True, order=True, slots=True)
class Earlier:
    """A payment the earlier date would count before its booking date (our servicing start
    included): the day the replay counts it from in the earlier-date reading, its booking and value
    dates, and why that day — `value`: its value date; `start`: our servicing start, later (the
    replay counts no cash before it)."""

    day: date
    booking: date
    value: date
    cause: str

    @property
    def detail(self) -> str:
        """The note's detail, « booking:value:cause » (apps/web/src/lib/calc/card.ts)."""
        return f"{self.booking.isoformat()}:{self.value.isoformat()}:{self.cause}"


def earlier(booking: date, value: date | None, start: date | None = None) -> Earlier | None:
    """The payment's `Earlier`, or None when the earlier date counts it no earlier than its booking
    date (no value date, a value date on or after the booking date, or both on or before our
    servicing start `start`: the replay counts no cash before it)."""
    floor = date.min if start is None else start
    if value is None or max(value, floor) >= max(booking, floor):
        return None
    day = max(value, floor)
    return Earlier(day, booking, value, "start" if day > value else "value")


@dataclass(frozen=True, slots=True)
class Over:
    """The calculation date on which the earlier-date reading claims more than the booking-date
    reading, and both claims that day (minor units)."""

    day: date
    earlier_minor: int
    booked_minor: int

    @property
    def detail(self) -> str:
        return f"{self.earlier_minor}:{self.booked_minor}"


@dataclass(frozen=True)
class Chosen:
    """The reading used: its replay, with the value-date notes after the replay's own; whether it
    is the earlier-date reading; and, when the earlier-date reading was refused, why (`over`)."""

    result: Replay
    earlier: bool
    over: Over | None = None


def compare(earlier_run: Replay, booked_run: Replay) -> Over | None:
    """None when the earlier-date reading claims no more than the booking-date reading on their
    calculation date (`through`), else that date and both claims. Two readings of one file differ
    only in its payments' days: two of other calculation dates, or one computable and one not, are
    refused."""
    if earlier_run.through != booked_run.through:
        raise ValueError("two readings of one calculation date only")
    if earlier_run.computable != booked_run.computable:
        raise ValueError("two readings of one file, both computable or neither")
    e, b = earlier_run.totals()["total"], booked_run.totals()["total"]
    return Over(booked_run.through, e, b) if e > b else None


def choose(
    booked: Facts,
    earlier_facts: Facts | None,
    moved: Sequence[Earlier],
    run: Callable[[Facts], Replay],
) -> Chosen:
    """The reading of one file: `booked` (every payment at its booking date) and, when some payment
    the earlier date counts before its booking date (`moved`, one per payment), `earlier_facts`
    (each of them at its earlier date). `run(facts)` replays the facts through the calculation
    date. The earlier-date reading is used if it claims no more than the booking-date reading that
    day; a file blocked as a whole has no figure either way and is read at its booking dates,
    without a note. The notes are of the payments the reading used imputes (`_imputed`)."""
    if earlier_facts is None:
        return Chosen(run(booked), earlier=False)
    if not moved:
        raise ValueError("an earlier-date reading without a payment it counts earlier")
    booked_run = run(booked)
    if not booked_run.computable:
        return Chosen(booked_run, earlier=False)
    earlier_run = run(earlier_facts)
    over = compare(earlier_run, booked_run)
    if over is None:
        counted = sorted(x for x in moved if _imputed(earlier_run, x.day))
        notes = tuple(Note(EARLIER_NOTE, None, None, x.day, x.detail) for x in counted)
        return Chosen(_noted(earlier_run, notes), earlier=True)
    # each is booked after our servicing start (`earlier`): the booking-date reading's day
    counted = [x for x in moved if _imputed(booked_run, x.booking)]
    if not counted:
        return Chosen(booked_run, earlier=False, over=over)
    starts = sum(1 for x in counted if x.cause == "start")
    detail = f"{len(counted)}:{over.detail}:{booked.currency}:{starts}"
    note = Note(BOOKED_NOTE, None, None, over.day, detail)
    return Chosen(_noted(booked_run, (note,)), earlier=False, over=over)


def _imputed(result: Replay, day: date) -> bool:
    """Whether the reading imputes a payment it dates on `day`: before the day the file is hors
    calcul from (from it on, the replay's own note names the payment, « non imputé »)."""
    return result.frozen_from is None or day < result.frozen_from


def _noted(result: Replay, notes: tuple[Note, ...]) -> Replay:
    return replace(result, notes=(*result.notes, *notes))


__all__ = [
    "BOOKED_NOTE",
    "EARLIER_NOTE",
    "Chosen",
    "Earlier",
    "Over",
    "choose",
    "compare",
    "earlier",
]
