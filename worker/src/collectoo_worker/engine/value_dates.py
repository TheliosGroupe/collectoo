"""A bank payment's date, by construction (M3b-1 follow-up review round 5; brief B4; founder
question 25, default corrected 2026-12-04; OQ-62 open for counsel). Pure: no I/O, no clock, no
float.

Founder question 25 counts a bank payment from the EARLIER of its booking and value dates
(`facts.payment_day`), on the premise that the earlier date « claims less ». Reading a payment
earlier changes which lines it takes and which ones later cash takes, so it can claim more on some
day (review rounds 1 to 4 found five shapes: a netting, another payment or a direct payment taken
back between the two dates, a correction after the payment, a return reordering the lines;
ADR-0015). So the premise is checked, not assumed: a file with a payment the earlier date would
count before its booking date (never before our servicing start) is replayed twice — every such
payment at its earlier date (the earlier-date reading), and every payment at its booking date (the
booking-date reading, the reference) — and the earlier-date reading is used only if, on EVERY day
from our servicing start to `through`, its total claim is no more than the booking-date reading's
(exact, to the cent, no allowance; `Replay.daily`). Otherwise the whole file is read at its booking
dates, and one note says so, with the first day the earlier date would claim more and both figures
(`payment_booking_date`, detail « count:earlier:booked:currency »). A file with no such payment is
replayed once.

The claim compared is the file's total claim (`Replay.totals()["total"]`) alone: money a reading
leaves unallocated (an overpayment, to refund) is not set against it (founder question 27, default:
the claim alone, so the reading used never claims more than the booking dates on any day; ADR-0015
« M3b-1 follow-up review round 5 »)."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import date, timedelta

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
    """The first day the earlier-date reading claims more than the booking-date reading, and both
    claims that day (minor units)."""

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


def first_over(earlier_run: Replay, booked_run: Replay, start: date) -> Over | None:
    """The first day from `start` the earlier-date reading claims more than the booking-date
    reading, or None (on every day it claims no more)."""
    pairs = zip(earlier_run.daily, booked_run.daily, strict=True)
    for k, (e, b) in enumerate(pairs):
        if e > b:
            return Over(start + timedelta(days=k), e, b)
    return None


def choose(
    booked: Facts,
    earlier_facts: Facts | None,
    moved: Sequence[Earlier],
    run: Callable[[Facts, bool], Replay],
) -> Chosen:
    """The reading of one file: `booked` (every payment at its booking date) and, when some payment
    the earlier date counts before its booking date (`moved`, one per payment), `earlier_facts`
    (each of them at its earlier date). `run(facts, daily)` replays the facts (with the claim of
    each day when `daily`). The earlier-date reading is used if, on every day from our servicing
    start, it claims no more than the booking-date reading; a file blocked as a whole has no figure
    either way and is read at its booking dates, without a note."""
    if earlier_facts is None:
        return Chosen(run(booked, False), earlier=False)
    if not moved:
        raise ValueError("an earlier-date reading without a payment it counts earlier")
    booked_run = run(booked, True)
    if not booked_run.computable:
        return Chosen(booked_run, earlier=False)
    earlier_run = run(earlier_facts, True)
    over = first_over(earlier_run, booked_run, booked.servicing_start)
    if over is None:
        notes = tuple(Note(EARLIER_NOTE, None, None, x.day, x.detail) for x in sorted(moved))
        return Chosen(_noted(earlier_run, notes), earlier=True)
    note = Note(BOOKED_NOTE, None, None, over.day, f"{len(moved)}:{over.detail}:{booked.currency}")
    return Chosen(_noted(booked_run, (note,)), earlier=False, over=over)


def _noted(result: Replay, notes: tuple[Note, ...]) -> Replay:
    return replace(result, notes=(*result.notes, *notes))


__all__ = [
    "BOOKED_NOTE",
    "EARLIER_NOTE",
    "Chosen",
    "Earlier",
    "Over",
    "choose",
    "earlier",
    "first_over",
]
