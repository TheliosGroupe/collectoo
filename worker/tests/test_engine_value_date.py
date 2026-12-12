"""M3b-1 follow-up (plan docs/design/m3b-1-followup-plan.md §2 and §10; brief B4; founder
question 25, default corrected 2026-12-04; OQ-62): a bank payment whose value date is earlier than
its booking date counts from that earlier date — as `private.encaissement_date` dates an
encaissement (founder #2, OQ-36) — for every pack, when that reading claims no more than the booking
dates on any day.

Review round 5 (ADR-0015 « M3b-1 follow-up review round 5 »), by construction: rounds 1 to 4 bounded
the earlier date shape by shape (nettings, rises, held causes) and each verification found another
shape. Now a file with a payment the earlier date counts before its booking date is replayed twice
— those payments at their value dates (the earlier-date reading), every payment at its booking date
(the booking-date reading, the reference) — and the earlier-date reading is used only if its claim
is no more than the booking-date reading's on EVERY day from our servicing start, exactly
(`value_dates.choose`, `Replay.daily`); otherwise the whole file is read at its booking dates, with
one note. Pure: `facts.payment_day`, `value_dates`, `engine_db.cash_days` over ledger histories
simulated as the ledger writes them (`jobs/allocation.plan_all`'s dates,
`public.reverse_allocation`'s `unalloc:` reversals at the allocation's own date, a bank return's
`return:` reversals of every live allocation of the payment, on every file, at `greatest(return
date, allocation date)`), and the golden harness's replays.

Properties (the oracles keep duplicates: lists, never sets):
* the earlier-date reading counts an allocation no later than the ledger dates it and no earlier
  than the payment's value date; a désimputée allocation is never moved and is live for no day;
* from the booking date on, both readings hold the payment's allocations the ledger holds, on every
  file, and the booking-date reading is the ledger's on every day;
* on no day does the engine hold more of a payment than its amount, all files together;
* a payment valued on or after its booking date (or without a value date) gives no second reading;
* `Replay.daily` is, day by day, what a replay through that day gives;
* the reading used never claims more than the booking-date reading, on any day, to the cent, and is
  the earlier-date reading whenever that one claims no more (files with returns, nettings,
  corrections, direct payments, many cash events on few days);
* with a netting between the two dates, no item goes below zero on any day (the ledger refuses a
  history the booking dates would take below zero on any day, I6)."""

from __future__ import annotations

import copy
import os
import re
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import yaml
from hypothesis import assume, given, settings
from hypothesis import strategies as st

from collectoo_worker import engine_db, golden
from collectoo_worker.engine import harness, value_dates
from collectoo_worker.engine.facts import Facts, payment_day
from collectoo_worker.engine.replay import Note, Replay, replay
from collectoo_worker.engine.value_dates import Earlier, Over
from collectoo_worker.jobs import engine as engine_job
from collectoo_worker.remittance.deadline import encaissement_date

PROPS = settings(max_examples=300, deadline=None)
#: The replaying properties' examples: 100 by default (CI); review round 5 runs them locally at
#: 3 000 or more with random seeds (`VALUE_DATE_EXAMPLES=3000`).
REPLAYS = settings(max_examples=int(os.environ.get("VALUE_DATE_EXAMPLES", "100")), deadline=None)
BOOKED = date(2026, 6, 15)
VALUED = date(2026, 6, 5)
AMOUNT = 100_000
FILES = ("A", "X")
T0 = datetime(2026, 6, 15, 8, tzinfo=UTC)
START = date(2026, 4, 20)
THROUGH = date(2026, 12, 31)
B2B = golden.GOLDEN / "b2b_invoice"
NETTING_CASE = B2B / "netting-between-value-and-booking.yaml"
RETURNED_CASE = B2B / "payment-returned-between-value-and-booking.yaml"


# -- payment_day, value_dates.earlier --------------------------------------------------------------


@given(
    st.dates(date(2020, 1, 1), date(2030, 12, 31)),
    st.none() | st.dates(date(2020, 1, 1), date(2030, 12, 31)),
)
def test_the_payment_day_is_the_earlier_of_booking_and_value_as_the_encaissement_date(
    booking: date, value: date | None
) -> None:
    day = payment_day(booking, value)
    assert day == encaissement_date(booking, value)
    assert day == (booking if value is None else min(booking, value))


@pytest.mark.parametrize(
    ("value", "start", "want"),
    [
        (VALUED, None, Earlier(VALUED, BOOKED, VALUED, "value")),
        (VALUED, date(2026, 6, 1), Earlier(VALUED, BOOKED, VALUED, "value")),
        (VALUED, VALUED, Earlier(VALUED, BOOKED, VALUED, "value")),  # valued on our start
        (VALUED, date(2026, 6, 10), Earlier(date(2026, 6, 10), BOOKED, VALUED, "start")),
        (VALUED, BOOKED, None),  # booked on our start: counted from it either way
        (VALUED, date(2026, 6, 20), None),  # both dates before our start
        (BOOKED, None, None),  # valued on its booking day
        (date(2026, 6, 20), None, None),  # valued after its booking
        (None, None, None),  # no value date
    ],
)
def test_a_payment_is_counted_earlier_only_when_its_value_date_comes_first_from_our_start(
    value: date | None, start: date | None, want: Earlier | None
) -> None:
    """The replay counts no cash before our servicing start: a payment its value date would count
    before its booking date from our start is the earlier-date reading's, the day named (its value
    date, or our start: the card says which)."""
    assert value_dates.earlier(BOOKED, value, start) == want
    if want is not None:
        assert want.detail == f"2026-06-15:{value}:{want.cause}"


# -- a ledger history, as the ledger writes it ---------------------------------------------------


@dataclass
class _Ledger:
    value: date | None
    entries: list[engine_db.LedgerEntry] = field(default_factory=list)
    files: dict[str, str] = field(default_factory=dict)  # entry id -> file
    amounts: dict[str, int] = field(default_factory=dict)  # allocation id -> amount
    returned_minor: int = 0
    last_return: date | None = None
    tick: int = 0

    def _post(
        self,
        file: str,
        kind: str,
        day: date,
        *,
        reverses: str | None = None,
        key: str | None = None,
    ) -> str:
        self.tick += 1
        entry = engine_db.LedgerEntry(
            id=f"e{self.tick}",
            type=kind,
            day=day,
            posted_at=T0 + timedelta(seconds=self.tick),
            source_type="payment",
            reverses=reverses,
            payment_id="P",
            key=key,
        )
        self.entries.append(entry)
        self.files[entry.id] = file
        return entry.id

    def _reversal(self, target: str) -> engine_db.LedgerEntry | None:
        return next((e for e in self.entries if e.reverses == target), None)

    def live(self, file: str | None = None) -> list[engine_db.LedgerEntry]:
        return [
            e
            for e in self.entries
            if e.type == "allocation"
            and self._reversal(e.id) is None
            and (file is None or self.files[e.id] == file)
        ]

    def allocate(self, file: str, share: int) -> None:
        """plan_all: at = max(booking, start, not_before) (start on or before the booking here);
        not_before = the latest reversal of the payment's entries dated after the entry it
        reverses."""
        free = AMOUNT - self.returned_minor - sum(self.amounts[e.id] for e in self.live())
        amount = min(free, max(1, free * share // 4))
        if amount <= 0:
            return
        by_id = {e.id: e for e in self.entries}
        later = [
            e.day for e in self.entries if e.reverses is not None and e.day > by_id[e.reverses].day
        ]
        at = max([BOOKED, *later])
        self.amounts[self._post(file, "allocation", at)] = amount

    def unallocate(self, file: str) -> None:
        """public.reverse_allocation: every live allocation of the payment on that file, at its own
        date."""
        for e in self.live(file):
            self._post(file, "reversal", e.day, reverses=e.id, key=f"unalloc:{e.id}")

    def bank_return(self, after: int, share: int) -> None:
        """debit_post_rows: every live allocation of the payment, on every file, at
        greatest(return, its date); the returned amount is no longer the payment's to allocate."""
        free = AMOUNT - self.returned_minor
        if free <= 0:
            return
        day = max(BOOKED, self.last_return or BOOKED) + timedelta(days=after)
        self.last_return = day
        self.returned_minor += free if share >= 4 else max(1, free * share // 4)
        line = f"L{self.tick}"
        for e in self.live():
            self._post(
                self.files[e.id],
                "reversal",
                max(day, e.day),
                reverses=e.id,
                key=f"return:{line}:{e.id}",
            )

    def payments(self) -> dict[str, engine_db.PaymentDates]:
        by_id = {e.id: e for e in self.entries}
        returns = [
            e.posted_at
            for e in self.entries
            if e.key is not None
            and e.key.startswith("return:")
            and by_id[e.reverses or ""].type == "allocation"
        ]
        return {"P": engine_db.PaymentDates(BOOKED, self.value, min(returns, default=None))}

    def of(self, file: str) -> dict[str, engine_db.LedgerEntry]:
        return {e.id: e for e in self.entries if self.files[e.id] == file}


@st.composite
def _ledgers(draw: st.DrawFn) -> _Ledger:
    value = draw(st.none() | st.integers(-20, 6).map(lambda d: BOOKED + timedelta(days=d)))
    ledger = _Ledger(value)
    for step in draw(
        st.lists(
            st.one_of(
                st.tuples(st.just("allocate"), st.sampled_from(FILES), st.integers(1, 4)),
                st.tuples(st.just("unallocate"), st.sampled_from(FILES), st.just(0)),
                st.tuples(st.just("return"), st.integers(0, 12), st.integers(1, 4)),
            ),
            min_size=1,
            max_size=8,
        )
    ):
        if step[0] == "allocate":
            ledger.allocate(str(step[1]), int(step[2]))
        elif step[0] == "unallocate":
            ledger.unallocate(str(step[1]))
        else:
            ledger.bank_return(int(step[1]), int(step[2]))
    return ledger


def _live(intervals: list[tuple[str, date, date | None]], day: date) -> list[str]:
    return sorted(i for i, start, end in intervals if start <= day and (end is None or end > day))


def _ledger_intervals(ledger: _Ledger, file: str) -> list[tuple[str, date, date | None]]:
    es = ledger.of(file)
    back = {e.reverses: e.day for e in es.values() if e.reverses is not None}
    return [(e.id, e.day, back.get(e.id)) for e in es.values() if e.type == "allocation"]


def _engine_intervals(
    ledger: _Ledger, file: str, *, earlier: bool = True
) -> list[tuple[str, date, date | None]]:
    """Each allocation's live interval in the earlier-date reading (or the booking-date one)."""
    es = ledger.of(file)
    got = engine_db.cash_days(es, ledger.payments())
    assert got.unread == ()
    return [
        (e.id, got.earlier.get(e.id, e.day) if earlier else e.day, got.returned.get(e.id))
        for e in es.values()
        if e.type == "allocation"
    ]


@PROPS
@given(_ledgers())
def test_an_allocation_is_counted_between_the_payment_s_value_date_and_its_ledger_date(
    ledger: _Ledger,
) -> None:
    first = payment_day(BOOKED, ledger.value)
    for file in FILES:
        got = engine_db.cash_days(ledger.of(file), ledger.payments())
        for e in ledger.of(file).values():
            if e.type != "allocation":
                assert e.id not in got.earlier
                continue
            day = got.earlier.get(e.id, e.day)
            assert first <= day <= e.day
            assert e.id not in got.earlier or (e.day == BOOKED and day == ledger.value)
            back = got.returned.get(e.id)
            assert back is None or back >= day


@PROPS
@given(_ledgers())
def test_a_desimputed_allocation_is_never_moved_and_live_for_no_day(ledger: _Ledger) -> None:
    for file in FILES:
        es = ledger.of(file)
        got = engine_db.cash_days(es, ledger.payments())
        for e in es.values():
            if e.key is not None and e.key.startswith("unalloc:"):
                assert e.reverses is not None
                assert e.reverses not in got.earlier
                assert got.returned[e.reverses] == es[e.reverses].day


@PROPS
@given(_ledgers())
def test_from_the_booking_date_both_readings_hold_what_the_ledger_holds(ledger: _Ledger) -> None:
    for file in FILES:
        books = _ledger_intervals(ledger, file)
        assert _engine_intervals(ledger, file, earlier=False) == books
        engine = _engine_intervals(ledger, file)
        for k in range(40):
            day = BOOKED + timedelta(days=k)
            assert _live(engine, day) == _live(books, day), (file, day)


@PROPS
@given(_ledgers())
def test_the_engine_never_holds_more_of_a_payment_than_its_amount(ledger: _Ledger) -> None:
    engine = [x for file in FILES for x in _engine_intervals(ledger, file)]
    for k in range(-25, 40):
        day = BOOKED + timedelta(days=k)
        assert sum(ledger.amounts[i] for i in _live(engine, day)) <= AMOUNT, day


@PROPS
@given(_ledgers())
def test_a_payment_valued_on_or_after_its_booking_gives_no_second_reading(
    ledger: _Ledger,
) -> None:
    if ledger.value is not None and ledger.value < BOOKED:
        ledger.value = BOOKED + timedelta(days=(BOOKED - ledger.value).days % 7)
    for file in FILES:
        got = engine_db.cash_days(ledger.of(file), ledger.payments())
        assert (got.earlier, got.moved) == ({}, {})


def test_the_example_counts_the_payment_ten_days_earlier_and_names_it() -> None:
    """P valued 10 days before its booking: allocated on A at its booking; partly returned on
    06-20; the rest allocated again on A from the return (not_before): the earlier-date reading
    counts the first allocation from 06-05 to 06-20, the second (dated by the return) from 06-20."""
    ledger = _Ledger(VALUED)
    ledger.allocate("A", 4)
    ledger.bank_return(5, 2)
    ledger.allocate("A", 4)
    got = engine_db.cash_days(ledger.of("A"), ledger.payments())
    first, second = (e for e in ledger.of("A").values() if e.type == "allocation")
    assert (first.day, second.day) == (BOOKED, date(2026, 6, 20))
    assert got.earlier == {first.id: VALUED}
    assert got.returned == {first.id: date(2026, 6, 20)}
    assert got.moved == {"P": Earlier(VALUED, BOOKED, VALUED, "value")}
    assert got.moved["P"].detail == "2026-06-15:2026-06-05:value"  # the card's « booking:value:… »


def test_a_same_day_return_keeps_a_new_allocation_at_the_booking_date() -> None:
    """A return dated on the booking day sets no not_before: the rest is allocated again at the
    booking date, after the return — never moved (the money returned is not read twice)."""
    ledger = _Ledger(VALUED)
    ledger.allocate("A", 4)
    ledger.bank_return(0, 2)
    ledger.allocate("A", 4)
    got = engine_db.cash_days(ledger.of("A"), ledger.payments())
    first, second = (e for e in ledger.of("A").values() if e.type == "allocation")
    assert (first.day, second.day) == (BOOKED, BOOKED)
    assert got.earlier == {first.id: VALUED}
    assert got.returned == {first.id: BOOKED}


def test_a_desimputed_payment_is_neither_moved_nor_named() -> None:
    """« Désimputer » reverses the allocation at its own date: never allocated, it takes nothing in
    either reading and gives no second one."""
    ledger = _Ledger(VALUED)
    ledger.allocate("A", 4)
    ledger.unallocate("A")
    got = engine_db.cash_days(ledger.of("A"), ledger.payments())
    (alloc,) = (e for e in ledger.of("A").values() if e.type == "allocation")
    assert (got.earlier, got.moved) == ({}, {})
    assert got.returned == {alloc.id: BOOKED}


def test_a_desimputed_payment_allocated_again_is_moved_once() -> None:
    """Désimputée, then allocated again at its booking date (before any return): only the live
    allocation is counted earlier."""
    ledger = _Ledger(VALUED)
    ledger.allocate("A", 4)
    ledger.unallocate("A")
    ledger.allocate("A", 4)
    (live,) = ledger.live("A")
    got = engine_db.cash_days(ledger.of("A"), ledger.payments())
    assert got.earlier == {live.id: VALUED}
    assert got.moved == {"P": Earlier(VALUED, BOOKED, VALUED, "value")}


@pytest.mark.parametrize("key", ["refund_bounce:x", "manual:x", None])
def test_a_reversal_of_an_allocation_under_another_key_is_reported_never_guessed(
    key: str | None,
) -> None:
    ledger = _Ledger(VALUED)
    ledger.allocate("A", 4)
    (alloc,) = ledger.live("A")
    rev = ledger._post("A", "reversal", BOOKED + timedelta(days=3), reverses=alloc.id, key=key)
    got = engine_db.cash_days(ledger.of("A"), ledger.payments())
    assert got.unread == (rev,)
    assert alloc.id not in got.returned


def test_an_allocation_dated_at_our_start_keeps_it_and_the_note_names_our_start() -> None:
    """A payment booked before our servicing start (released by ops) is allocated at the start:
    that allocation keeps its date. One booked after the start but valued before it is counted from
    our start in the earlier-date reading: the note names the start."""
    ledger = _Ledger(VALUED)
    start = BOOKED + timedelta(days=5)
    at_start = engine_db.LedgerEntry("s1", "allocation", start, T0, "payment", None, payment_id="P")
    got = engine_db.cash_days({"s1": at_start}, ledger.payments(), start)
    assert (got.earlier, got.moved) == ({}, {})
    ledger.allocate("A", 4)
    (alloc,) = ledger.live("A")
    later_start = BOOKED - timedelta(days=4)
    got = engine_db.cash_days(ledger.of("A"), ledger.payments(), later_start)
    assert got.earlier == {alloc.id: VALUED}  # the replay counts it from our start
    assert got.moved == {"P": Earlier(later_start, BOOKED, VALUED, "start")}


def test_a_payment_booked_on_our_start_gives_no_second_reading() -> None:
    """Booked on our start (06-15) and valued ten days before, the payment is counted from our
    start either way: no second reading, no note."""
    ledger = _Ledger(VALUED)
    ledger.allocate("A", 4)
    got = engine_db.cash_days(ledger.of("A"), ledger.payments(), BOOKED)
    assert (got.earlier, got.moved) == ({}, {})
    assert engine_db.cash_days(ledger.of("A"), ledger.payments(), VALUED).moved == {
        "P": Earlier(VALUED, BOOKED, VALUED, "value")
    }


def test_an_allocation_dated_after_the_booking_keeps_its_ledger_date() -> None:
    """Only an allocation the ledger dated at its payment's booking date is counted earlier. One
    dated later with no bank return of an allocation before it — the payment first forwarded to the
    client, the forward undone by a return on 06-18 (`not_before`), then allocated from 06-18 —
    keeps its date: the money was the client's until then (round 2, O14, is the same day's)."""
    ledger = _Ledger(VALUED)
    late = BOOKED + timedelta(days=3)
    entry = engine_db.LedgerEntry("a1", "allocation", late, T0, "payment", None, payment_id="P")
    got = engine_db.cash_days({"a1": entry}, ledger.payments())
    assert ledger.payments()["P"].first_return is None
    assert (got.earlier, got.moved) == ({}, {})


def test_an_allocation_without_its_payment_keeps_its_ledger_date() -> None:
    ledger = _Ledger(VALUED)
    ledger.allocate("A", 4)
    got = engine_db.cash_days(ledger.of("A"), {})
    assert (got.earlier, got.moved) == ({}, {})


def test_an_allocation_posted_after_the_payment_s_first_return_elsewhere_keeps_its_date() -> None:
    """The payment allocated on file X, taken back by the bank on its booking day (every live
    allocation reversed), then allocated again on file A at its booking date: A's allocation was
    posted after the payment's first return — the money returned is never read twice — and keeps
    its ledger date, though A has no return of its own (review round 4, V9)."""
    ledger = _Ledger(VALUED)
    ledger.allocate("X", 2)
    ledger.bank_return(0, 2)
    ledger.allocate("A", 4)
    (alloc,) = ledger.live("A")
    assert alloc.day == BOOKED and ledger.payments()["P"].first_return is not None
    got = engine_db.cash_days(ledger.of("A"), ledger.payments())
    assert (got.earlier, got.moved) == ({}, {})


def _netting_entry(day: date, at: datetime, entry: str = "n1") -> engine_db.LedgerEntry:
    return engine_db.LedgerEntry(entry, "netting", day, at, "credit_note", None)


def _direct(day: date, at: datetime, entry: str = "d1") -> engine_db.LedgerEntry:
    return engine_db.LedgerEntry(entry, "adjustment", day, at, "direct_payment", None)


def _other(entry: str, day: date, at: datetime, payment: str = "Q") -> engine_db.LedgerEntry:
    """Another payment's allocation on the file, dated `day` by the ledger, posted `at`."""
    return engine_db.LedgerEntry(entry, "allocation", day, at, "payment", None, payment_id=payment)


def test_a_reversed_netting_and_a_reversed_direct_payment_return_at_their_reversal_s_date() -> None:
    entries = {
        "n1": _netting_entry(date(2026, 6, 10), T0),
        "d1": _direct(date(2026, 6, 12), T0),
        "rn": engine_db.LedgerEntry(
            "rn", "reversal", date(2026, 7, 3), T0, "credit_note", "n1", key="rev:n1"
        ),
        "rd": engine_db.LedgerEntry(
            "rd", "reversal", date(2026, 7, 9), T0, "direct_payment", "d1", key="rev:d1"
        ),
    }
    got = engine_db.cash_days(entries, {})
    assert got.returned == {"n1": date(2026, 7, 3), "d1": date(2026, 7, 9)}
    assert got.unread == ()
    assert (got.earlier, got.moved) == ({}, {})


def test_nothing_else_of_the_file_moves_the_earlier_date() -> None:
    """Review round 5: the rules of rounds 1 to 4 that moved a payment within its two dates (a
    netting, another payment or a direct payment taken back, a correction raising an item: a
    « rise ») or held it at its booking date (a return giving back other lines) are gone. The
    earlier-date reading counts the payment at its value date whatever else the file holds; the
    comparison on every day decides whether that reading is used (`value_dates.choose`)."""
    ledger = _Ledger(VALUED)
    ledger.allocate("A", 4)
    ledger.bank_return(5, 4)  # its own return after its booking
    (alloc,) = (e for e in ledger.of("A").values() if e.type == "allocation")
    before, after = alloc.posted_at - timedelta(seconds=60), alloc.posted_at + timedelta(seconds=60)
    raised = engine_db.LedgerEntry(
        "c1", "adjustment", date(2026, 6, 10), T0, "correction", None,
        lines=[("F-A", "principal", 30_000)],
    )  # fmt: skip
    entries = {
        **ledger.of("A"),
        "n1": _netting_entry(date(2026, 6, 8), before),
        "rn1": engine_db.LedgerEntry(
            "rn1", "reversal", date(2026, 6, 12), after, "credit_note", "n1", key="t:n1"
        ),
        "q1": _other("q1", date(2026, 5, 20), before),
        "rq1": engine_db.LedgerEntry(
            "rq1", "reversal", date(2026, 6, 25), after, "payment", "q1", key="return:L:q1"
        ),
        "d1": _direct(date(2026, 6, 1), before),
        "rd1": engine_db.LedgerEntry(
            "rd1", "reversal", date(2026, 6, 11), after, "direct_payment", "d1", key="rev:d1"
        ),
        "c1": raised,
    }
    payments = {**ledger.payments(), "Q": engine_db.PaymentDates(date(2026, 5, 20), None, after)}
    got = engine_db.cash_days(entries, payments)
    assert got.earlier == {alloc.id: VALUED}
    assert got.moved == {"P": Earlier(VALUED, BOOKED, VALUED, "value")}
    assert got.returned[alloc.id] == date(2026, 6, 20)


# -- Replay.daily: the claim of every day ----------------------------------------------------------


def _parse(doc: dict[str, Any], name: str = "payment-returned-between-value-and-booking") -> Any:
    return harness.parse_case(doc, name=name, claim_type="b2b_invoice")


def _replay_facts(case: harness.Case, facts: Facts, through: date, *, daily: bool) -> Replay:
    return replay(
        facts,
        (golden.pack_for(case),),
        golden.book_for(case),
        through=through,
        conventions=case.conventions,
        daily=daily,
    )


def _event_days(doc: dict[str, Any]) -> list[date]:
    """The days the file's facts move: cash, returns, value dates, openings (and the day after)."""
    days: set[date] = set()
    for row in doc["inputs"]["cash"]:
        for key in ("date", "value_date", "returned_on"):
            if row.get(key) is not None:
                days.add(date.fromisoformat(str(row[key])))
    for row in doc["inputs"]["openings"]:
        days.add(date.fromisoformat(str(row["date"])))
    return sorted(days | {d + timedelta(days=1) for d in days})


def _daily_matches(doc: dict[str, Any], days: list[date]) -> None:
    """For both readings: `daily` has one claim per day from our start to the case's `as_of`, the
    last one the totals', and each of `days` the claim a replay through that day gives."""
    case = _parse(doc, str(doc["case"]))
    for facts in (case.facts, case.earlier or case.facts):
        full = _replay_facts(case, facts, case.as_of, daily=True)
        start = facts.servicing_start
        assert len(full.daily) == (case.as_of - start).days + 1
        assert full.daily[-1] == full.totals()["total"]
        for day in days:
            if start <= day <= case.as_of:
                cut = _replay_facts(case, facts, day, daily=False)
                assert full.daily[(day - start).days] == cut.totals()["total"], day


def test_the_daily_claims_are_the_replays_through_each_day() -> None:
    """The round-4 verifier's file (golden cash-counted-first-returned-after-booking), both
    readings: every seventh day from our start, every day the facts move and the day after, the
    first day the earlier date claims more (2026-05-21) and its eve."""
    doc = yaml.safe_load((B2B / "cash-counted-first-returned-after-booking.yaml").read_text())
    days = [START + timedelta(days=k) for k in range(0, 256, 7)]
    days += [*_event_days(doc), date(2026, 5, 20), date(2026, 5, 21), date(2026, 12, 21)]
    _daily_matches(doc, days)


def test_the_daily_claims_start_at_our_start_after_pre_cut_off_days() -> None:
    """Example 3 (golden example-3.d1): the claim policy reaches back to the legal start, so the
    replay accrues days before our servicing start (2026-04-15; the invoice due 04-01). `daily`
    starts at our start all the same, its first claim the one a replay through our start gives."""
    case = golden.read_case(B2B / "example-3.d1.yaml")
    full = _replay_facts(case, case.facts, case.as_of, daily=True)
    start = case.facts.servicing_start
    assert start == date(2026, 4, 15)
    assert len(full.daily) == (case.as_of - start).days + 1
    for day in (start, date(2026, 4, 16), date(2026, 6, 14), date(2026, 6, 15), case.as_of):
        cut = _replay_facts(case, case.facts, day, daily=False)
        assert full.daily[(day - start).days] == cut.totals()["total"], day


def test_the_daily_claims_are_asked_for_and_empty_for_a_blocked_file() -> None:
    """`daily` is filled only when asked; a file blocked as a whole has none."""
    case = _parse(yaml.safe_load(RETURNED_CASE.read_text()))
    assert _replay_facts(case, case.facts, case.as_of, daily=False).daily == ()
    blocked = replay(case.facts, (), golden.book_for(case), through=case.as_of, daily=True)
    assert not blocked.computable and blocked.daily == ()
    before = _replay_facts(case, case.facts, START - timedelta(days=1), daily=True)
    assert before.daily == ()


# -- value_dates.choose ----------------------------------------------------------------------------


def _stub(base: Replay, claims: list[int]) -> Replay:
    return replace(base, daily=tuple(claims), notes=())


@pytest.fixture(scope="module")
def base() -> Replay:
    case = _parse(yaml.safe_load(RETURNED_CASE.read_text()))
    return _replay_facts(case, case.facts, case.as_of, daily=False)


def _facts(start: date = START) -> Facts:
    return Facts("A", "commercial_b2b", "EUR", start, ())


def _runner(
    booked: list[int], earlier: list[int], base: Replay
) -> tuple[Callable[[Facts, bool], Replay], list[tuple[str, bool]]]:
    """A `run` for `choose` giving the booking-date reading `booked`'s claims and the earlier-date
    reading `earlier`'s, by the facts' account id, and recording each call."""
    calls: list[tuple[str, bool]] = []

    def run(facts: Facts, daily: bool) -> Replay:
        calls.append((facts.account_id, daily))
        return _stub(base, booked if facts.account_id == "B" else earlier)

    return run, calls


_MOVED = (Earlier(VALUED, BOOKED, VALUED, "value"),)


@pytest.mark.parametrize(
    ("booked", "earlier", "used", "over"),
    [
        ([10, 20, 30], [10, 20, 30], "earlier", None),  # equal every day: the earlier date
        ([10, 20, 30], [9, 19, 29], "earlier", None),
        ([10, 20, 30], [10, 21, 29], "booked", Over(date(2026, 4, 21), 21, 20)),  # once, not last
        ([10, 20, 30], [11, 19, 31], "booked", Over(START, 11, 10)),  # the first day named
        ([10, 20, 30], [9, 19, 31], "booked", Over(date(2026, 4, 22), 31, 30)),  # the last day only
    ],
)
def test_the_earlier_date_reading_is_used_only_if_it_claims_no_more_on_every_day(
    booked: list[int], earlier: list[int], used: str, over: Over | None, base: Replay
) -> None:
    run, calls = _runner(booked, earlier, base)
    got = value_dates.choose(replace(_facts(), account_id="B"), _facts(), _MOVED, run)
    assert calls == [("B", True), ("A", True)]
    assert got.earlier == (used == "earlier")
    assert got.over == over
    assert got.result.daily == tuple(earlier if used == "earlier" else booked)
    if over is None:
        assert got.result.notes == (
            Note("payment_value_date", None, None, VALUED, "2026-06-15:2026-06-05:value"),
        )
    else:
        detail = f"1:{over.earlier_minor}:{over.booked_minor}:EUR"
        assert got.result.notes == (Note("payment_booking_date", None, None, over.day, detail),)


def test_a_file_with_no_payment_counted_earlier_is_replayed_once(base: Replay) -> None:
    run, calls = _runner([1], [2], base)
    got = value_dates.choose(replace(_facts(), account_id="B"), None, (), run)
    assert calls == [("B", False)]
    assert (got.earlier, got.over, got.result.notes) == (False, None, ())


def test_the_value_date_notes_follow_the_replay_s_own_by_the_day_counted(base: Replay) -> None:
    """The replay's notes first; then one note per payment counted earlier, by the day counted
    (review round 3, V17), whatever order the loader gives them in."""
    own = Note("below_floor", "F-A", "late_penalty", date(2026, 1, 1), "x")
    late = Earlier(date(2026, 6, 8), date(2026, 6, 10), date(2026, 6, 8), "value")
    early = Earlier(date(2026, 6, 1), BOOKED, date(2026, 6, 1), "value")

    def run(facts: Facts, daily: bool) -> Replay:
        return replace(base, daily=(1, 1), notes=(own,))

    got = value_dates.choose(_facts(), _facts(), (late, early), run)
    assert [(n.code, n.date) for n in got.result.notes] == [
        ("below_floor", date(2026, 1, 1)),
        ("payment_value_date", date(2026, 6, 1)),
        ("payment_value_date", date(2026, 6, 8)),
    ]
    over = value_dates.choose(
        _facts(),
        replace(_facts(), account_id="E"),
        (late, early),
        lambda f, d: replace(base, daily=(1, 2 if f.account_id == "E" else 1), notes=(own,)),
    )
    assert [(n.code, n.detail) for n in over.result.notes] == [
        ("below_floor", "x"),
        ("payment_booking_date", "2:2:1:EUR"),  # two payments counted earlier, both claims that day
    ]


def test_a_payment_counted_from_our_start_is_noted_at_our_start(base: Replay) -> None:
    """Valued before our servicing start (06-10) and booked after it: the earlier-date reading
    counts it from our start, and the note is dated there, the day counted — never its value date
    (the card then says « retenu au 10/06/2026, date de reprise du dossier »)."""
    late = Earlier(date(2026, 6, 10), BOOKED, VALUED, "start")
    got = value_dates.choose(_facts(), _facts(), (late,), lambda f, d: _stub(base, [1, 1]))
    assert got.result.notes == (
        Note("payment_value_date", None, None, date(2026, 6, 10), "2026-06-15:2026-06-05:start"),
    )


def test_a_blocked_file_is_read_at_its_booking_dates_without_a_note(base: Replay) -> None:
    calls: list[bool] = []

    def run(facts: Facts, daily: bool) -> Replay:
        calls.append(daily)
        return replace(base, computable=False, daily=(), notes=())

    got = value_dates.choose(_facts(), _facts(), _MOVED, run)
    assert calls == [True]
    assert (got.earlier, got.over, got.result.notes) == (False, None, ())


def test_an_earlier_date_reading_without_a_payment_counted_earlier_is_refused(
    base: Replay,
) -> None:
    run, _calls = _runner([1], [1], base)
    with pytest.raises(ValueError, match="without a payment"):
        value_dates.choose(_facts(), _facts(), (), run)


def test_the_first_day_over_counts_from_our_start(base: Replay) -> None:
    e, b = _stub(base, [1, 1, 3]), _stub(base, [1, 1, 2])
    assert value_dates.first_over(e, b, date(2026, 5, 1)) == Over(date(2026, 5, 3), 3, 2)
    assert value_dates.first_over(b, e, date(2026, 5, 1)) is None
    with pytest.raises(ValueError):
        value_dates.first_over(_stub(base, [1]), b, START)  # two readings of one period only


def test_the_job_replays_a_file_twice_only_with_a_payment_counted_earlier() -> None:
    """engine.summary's replay of one file (`jobs.engine._replay`): the loader's earlier-date
    reading, when it has one, compared on every day; the card's notes after the replay's."""
    case = golden.read_case(B2B / "cash-counted-first-returned-after-booking.yaml")
    loaded = engine_db.Loaded(
        account_id="A",
        organization_id="O",
        pack_code=None,
        facts=case.facts,
        packs=(golden.pack_for(case),),
        blocked=(),
        earlier=case.earlier,
        moved=case.moved,
    )
    result = engine_job._replay(loaded, golden.book_for(case), case.as_of)
    assert result.totals()["total"] == 5_052_625  # the booking dates (5 052 824 at the value date)
    assert result.notes[-1] == Note(
        "payment_booking_date", None, None, date(2026, 5, 21), "1:5205660:5205659:EUR"
    )
    once = engine_job._replay(
        replace(loaded, earlier=None, moved=()), golden.book_for(case), case.as_of
    )
    assert once.daily == () and once.totals()["total"] == 5_052_625


# -- the goldens of rounds 1 to 5 through the choice -----------------------------------------------


def _readings(doc: dict[str, Any], name: str) -> tuple[Replay, Replay, value_dates.Chosen]:
    """The booking-date reading, the earlier-date reading (both with their daily claims) and the
    choice, from the case as written."""
    case = harness.parse_case(doc, name=name, claim_type="b2b_invoice")
    assert case.earlier is not None
    booked = _replay_facts(case, case.facts, case.as_of, daily=True)
    earlier = _replay_facts(case, case.earlier, case.as_of, daily=True)
    return booked, earlier, golden.replay_case(case)


@pytest.mark.parametrize(
    ("stem", "rule", "over", "booked_total", "earlier_total"),
    [
        # round 2's rise « netting_returned » (P read at the netting's return, 48,74 €)
        ("netting-returned-between-value-and-booking", "netting_returned", date(2026, 7, 24),
         4_939, 5_112),
        # round 3's rise « payment_returned » (P read at Q's return, 247,24 €)
        ("payment-returned-between-value-and-booking", "payment_returned", BOOKED, 24_832, 30_469),
        # round 4's held cause « own_return »
        ("returned-payment-read-at-booking", "own_return", date(2026, 6, 26), 104_956, 106_923),
        # round 4's held cause « overtakes_returned », after the booking and by it
        ("payment-ahead-of-cash-returned-after-booking", "overtakes_returned", date(2026, 7, 18),
         152_343, 155_703),
        ("payment-ahead-of-cash-returned-before-booking", "overtakes_returned", date(2026, 7, 5),
         135_746, 136_243),
        # the round-4 verifier's fourth shape, which no rule of round 4 held
        ("cash-counted-first-returned-after-booking", "none", date(2026, 5, 21), 5_052_625,
         5_052_824),
    ],
)  # fmt: skip
def test_the_files_a_removed_rule_covered_are_read_at_their_booking_dates(
    stem: str, rule: str, over: date, booked_total: int, earlier_total: int
) -> None:
    """Review round 5: each removed rule's golden file. Read earlier, the file claims more on some
    day (`over`, the first) than at its booking dates; the reading used is the booking-date
    reading, with its note, and claims no more on any day."""
    doc = yaml.safe_load((B2B / f"{stem}.yaml").read_text(encoding="utf-8"))
    booked, earlier, chosen = _readings(doc, stem)
    assert (booked.totals()["total"], earlier.totals()["total"]) == (booked_total, earlier_total)
    assert not chosen.earlier and chosen.over is not None and chosen.over.day == over
    assert chosen.result.daily == booked.daily
    assert value_dates.first_over(earlier, booked, START) == chosen.over
    assert chosen.result.notes[-1].code == "payment_booking_date", rule


@pytest.mark.parametrize(
    "stem", ["flat-indemnity-per-invoice", "netting-between-value-and-booking"]
)
def test_the_files_the_earlier_date_claims_no_more_on_are_read_at_it(stem: str) -> None:
    doc = yaml.safe_load((B2B / f"{stem}.yaml").read_text(encoding="utf-8"))
    booked, earlier, chosen = _readings(doc, stem)
    assert chosen.earlier and chosen.over is None
    assert chosen.result.daily == earlier.daily
    assert all(e <= b for e, b in zip(earlier.daily, booked.daily, strict=True))
    assert earlier.totals()["total"] < booked.totals()["total"]


def _payment_returned(kind: str = "payment") -> dict[str, Any]:
    doc: dict[str, Any] = yaml.safe_load(RETURNED_CASE.read_text(encoding="utf-8"))
    (q,) = [r for r in doc["inputs"]["cash"] if r["id"] == "Q"]
    q["kind"] = kind
    doc["expected"] = {}
    return doc


@pytest.mark.parametrize(
    ("change", "used"),
    [
        ({"kind": "direct_payment"}, "booked"),  # round 3's « direct_payment_returned »
        ({"date": "2026-06-08"}, "earlier"),  # Q after P's value date: P first, no rise
        ({"returned_on": "2026-06-25"}, "earlier"),  # Q taken back after P's booking: 303,86 €
        ({"returned_on": None}, "earlier"),  # Q never taken back
    ],
)
def test_another_cash_taken_back_is_weighed_by_the_comparison(
    change: dict[str, Any], used: str
) -> None:
    """Q (300,00 € on F-A from 2026-05-20) taken back on 06-10, a direct payment instead of a bank
    payment (round 3 read P at its return: the earlier date claims 304,69 € against 248,32 €),
    booked after P's value date (247,32 € against 249,37 €), taken back after P's booking (303,86 €
    both ways), or never (0 both ways): the earlier date is used exactly when it claims no more on
    any day."""
    doc = _payment_returned()
    (q,) = [r for r in doc["inputs"]["cash"] if r["id"] == "Q"]
    q.update(change)
    if q.get("returned_on", "") is None:
        del q["returned_on"]
    booked, earlier, chosen = _readings(doc, "payment-returned-between-value-and-booking")
    no_more = all(e <= b for e, b in zip(earlier.daily, booked.daily, strict=True))
    assert no_more == (used == "earlier")
    assert chosen.result.daily == (earlier if no_more else booked).daily


@pytest.mark.parametrize(
    ("openings", "used"),
    [
        ([("2026-06-10", "300.00")], "booked"),  # round 3's « raised »: F-A raised on 06-10
        ([("2026-05-20", "-300.00"), ("2026-06-10", "300.00")], "booked"),  # a credit taken back
        ([("2026-06-10", "-300.00")], "booked"),  # lowered after P's value date: an overpayment
    ],
)
def test_a_correction_raising_an_item_is_weighed_by_the_comparison(
    openings: list[tuple[str, str]], used: str
) -> None:
    """Without Q: F-A raised by 300,00 € on 06-10 (552,82 € against 550,66 €; round 3 read P at the
    raise), or a credit of 300,00 € of 05-20 taken back on 06-10 (305,50 € against 248,13 €) — read
    before the raise, P cannot pay what the booking date sees owed; or F-A lowered by 300,00 € on
    06-10: read earlier, P leaves those 300,00 € for the correction (min over t ≥ D, I6) and part of
    itself unallocated while F-A's 300,00 € bear penalties to 06-10 (0,32 € against 0,00 €, an
    overpayment: founder question 26). Each time the earlier date claims more on some day."""
    doc = _payment_returned()
    doc["inputs"]["cash"] = [r for r in doc["inputs"]["cash"] if r["id"] != "Q"]
    for day, amount in openings:
        doc["inputs"]["openings"].append(
            {"item": "F-A", "component": "principal", "date": day, "amount": amount,
             "kind": "adjustment"}
        )  # fmt: skip
    booked, earlier, chosen = _readings(doc, "payment-returned-between-value-and-booking")
    no_more = all(e <= b for e, b in zip(earlier.daily, booked.daily, strict=True))
    assert no_more == (used == "earlier")
    assert chosen.result.daily == (earlier if no_more else booked).daily


def test_an_instalment_falling_due_between_the_two_dates_is_weighed_by_the_comparison() -> None:
    """A loan's instalment falling due between a payment's two dates raises what it may take
    (`replay._not_yet_due`): read on 2025-11-05, a payment booked on 11-15 leaves 1 149,30 €
    unused while #41 (due 11-10) stays unpaid — 18 021,97 € against 17 096,62 € at its booking
    date. Round 3 refused a value date on a file with a schedule; the comparison now reads such a
    file at its booking dates."""
    path = golden.GOLDEN / "professional_loan" / "payment-before-acceleration.yaml"
    doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    doc["expected"] = {}
    doc["inputs"]["cash"][0].update(date="2025-11-15", value_date="2025-11-05")
    case = harness.parse_case(doc, name=path.stem, claim_type="professional_loan")
    assert case.earlier is not None
    chosen = golden.replay_case(case)
    booked = _replay_facts(case, case.facts, case.as_of, daily=False)
    earlier = _replay_facts(case, case.earlier, case.as_of, daily=False)
    assert (earlier.totals()["total"], booked.totals()["total"]) == (1_802_197, 1_709_662)
    assert not chosen.earlier and chosen.result.totals() == booked.totals()


# rounding alone: the cents the earlier date can add


def _rounding_doc(as_of: str, pays: list[tuple[str, str | None, str]]) -> dict[str, Any]:
    """F-A 246,58 € due 2026-05-01, 3 x the legal rate, the late penalty and the 40 € indemnity
    claimed; each payment (booking, value date or None, amount)."""
    doc: dict[str, Any] = yaml.safe_load(NETTING_CASE.read_text(encoding="utf-8"))
    doc["as_of"] = as_of
    doc["expected"] = {}
    inputs = doc["inputs"]
    inputs["items"] = [inputs["items"][0]]
    inputs["openings"] = [{**inputs["openings"][0], "amount": "246.58"}]
    inputs["cash"] = [
        {"id": f"P{k}", "date": day, "amount": amount, **({"value_date": v} if v else {})}
        for k, (day, v, amount) in enumerate(pays)
    ]
    return doc


_TWO = [("2026-05-10", None, "45.00"), ("2026-05-15", "2026-05-13", "0.28")]
_TWO += [("2026-05-26", "2026-05-25", "0.77")]
_FOUR = [*_TWO, ("2026-06-10", "2026-06-07", "1.09"), ("2026-06-17", "2026-06-15", "1.43")]


@pytest.mark.parametrize(
    ("as_of", "pays", "earlier", "booked"),
    [("2026-06-16", _TWO, 24_289, 24_287), ("2026-07-03", _FOUR, 24_126, 24_123)],
)
def test_the_cents_rounding_alone_adds_read_the_file_at_its_booking_dates(
    as_of: str, pays: list[tuple[str, str | None, str]], earlier: int, booked: int
) -> None:
    """Review round 3 (new:rounding-excess-beyond-one-cent): no rise at all, the earlier date claims
    2 cents more with two payments read earlier, 3 with four (each line rounded half-up on its own,
    D1). P0 45,00 € on 05-10 pays 0,42 € of penalty (24658 x 786/10000 x 8/365 = 9690594/228125 =
    42,479…), the 40 € and 4,58 € of principal: 242,00 € left. Read at its value date, P1 0,28 €
    closes the line 24200 x 786/10000 x 3/365 = 142659/9125 = 15,63… → 0,16 € (booked: 5 days,
    47553/1825 = 26,05… → 0,26 €), P2 0,77 € the line 24188 x 786/10000 x 12/365 =
    14258826/228125 = 62,504… → 0,63 € (booked: 24198, 11 days, 52303977/912500 = 57,31… → 0,57 €),
    and the open line to 06-16 is 24174 x 786/10000 x 22/365 = 52252101/456250 = 114,525… → 1,15 €
    (booked: 24178, 21 days, 99770517/912500 = 109,33… → 1,09 €): 241,74 + 1,15 = 242,89 € against
    241,78 + 1,09 = 242,87 €. Through 07-03 with P3 and P4: 241,26 € against 241,23 €. Review round
    5: no allowance — the file is read at its booking dates."""
    doc = _rounding_doc(as_of, pays)
    booked_run, earlier_run, chosen = _readings(doc, "netting-between-value-and-booking")
    assert (earlier_run.totals()["total"], booked_run.totals()["total"]) == (earlier, booked)
    assert not chosen.earlier and chosen.result.totals()["total"] == booked


def test_an_overpayment_is_read_at_its_booking_dates() -> None:
    """Founder question 26 (review round 4), the round-4 verifier's probe: F-1 100 000,00 € due
    2026-05-01; P, 60 000,00 € booked 07-31 and valued 07-01; F-1 lowered by 50 000,00 € on 08-05.
    The correction leaves part of P unallocated (an overpayment, CALCULATION_RULES « What is not
    allocated stays unallocated »). At the booking date P pays F-1's penalties to 07-31,
    10000000 x 786/10000 x 60/365 = 9432000/73 = 129 205,47… → 1 292,05 and 10000000 x 825/10000 x
    30/365 = 4950000/73 = 67 808,21… → 678,08, the €40 and 50 000,00 of principal (the rest held
    for the correction): 7 989,87 € unallocated; F-1 then owes 50 000,00 € five days, 5000000 x
    825/10000 x 5/365 = 412500/73 = 5 650,68… → 56,51 €. At the value date it pays 1 292,05 + 40 +
    50 000,00 and leaves 8 667,95 € unallocated, but F-1 owes 50 000,00 € 35 days, 2887500/73 =
    39 554,79… → 395,55 €: 339,04 € more claimed (50 000,00 € x 8,25 % x 30/365, the interest on the
    corrected-away principal between the two dates — no bound: it grows with the amount and the
    days) while 678,08 € more is left to refund. The first day it claims more is 07-31: 50 339,04 €
    against 50 000,00 €. Review round 5: read at its booking dates (founder question 27: the claim
    alone is compared, the money left unallocated is not set against it)."""
    doc = _payment_returned()
    doc["as_of"] = "2026-08-31"
    inputs = doc["inputs"]
    inputs["items"] = [
        {"id": "F-1", "kind": "invoice", "issue_date": "2026-04-01", "due_date": "2026-05-01"}
    ]
    inputs["openings"] = [
        {"item": "F-1", "component": "principal", "date": "2026-04-20", "amount": "100000.00"},
        {"item": "F-1", "component": "principal", "date": "2026-08-05", "amount": "-50000.00",
         "kind": "adjustment"},
    ]  # fmt: skip
    inputs["cash"] = [
        {"id": "P", "date": "2026-07-31", "value_date": "2026-07-01", "amount": "60000.00"}
    ]
    booked, earlier, chosen = _readings(doc, "payment-returned-between-value-and-booking")
    assert [(c.date, c.remainder_minor) for c in earlier.cash] == [(date(2026, 7, 1), 866_795)]
    assert [(c.date, c.remainder_minor) for c in booked.cash] == [(date(2026, 7, 31), 798_987)]
    assert (earlier.totals()["total"], booked.totals()["total"]) == (39_555, 5_651)
    assert chosen.over == Over(date(2026, 7, 31), 5_033_904, 5_000_000)
    assert chosen.result.totals()["total"] == 5_651
    assert chosen.result.cash[0].remainder_minor == 798_987


# -- properties: the reading used never claims more, on any day ------------------------------------


def _at(doc: dict[str, Any], day: date | None = None) -> dict[str, Any]:
    """The same case without its value dates, each payment that had one dated `day` (None: its
    booking date)."""
    again = copy.deepcopy(doc)
    for row in again["inputs"]["cash"]:
        if row.pop("value_date", None) is not None and day is not None:
            row["date"] = day.isoformat()
    return again


def _literal(doc: dict[str, Any]) -> dict[str, Any]:
    """The same case, each bank payment dated at the earlier of its booking and value dates (the
    oracle's earlier-date reading, written without the harness's reading)."""
    again = copy.deepcopy(doc)
    for row in again["inputs"]["cash"]:
        value = row.pop("value_date", None)
        if value is not None and str(value) < str(row["date"]):
            row["date"] = str(value)
    return again


def _run_doc(doc: dict[str, Any], name: str) -> Replay:
    case = harness.parse_case(doc, name=name, claim_type="b2b_invoice")
    return _replay_facts(case, case.facts, case.as_of, daily=True)


def _lowest(result: Replay, facts: Facts) -> dict[str, int]:
    """Each invoice's lowest principal at the end of any day through the replay's `through`: the
    openings and corrections, each piece of cash's principal lines on its day and back on its
    return (the replay's own moves; a credit note's principal is a credit, left out)."""
    credit = {i.id for i in facts.items if i.kind == "credit_note"}
    moves: dict[str, dict[date, int]] = {}

    def add(item: str, day: date, amount: int) -> None:
        if item not in credit and day <= result.through:
            per = moves.setdefault(item, {})
            per[day] = per.get(day, 0) + amount

    for d in facts.deltas:
        if d.component == "principal":
            add(d.item_id, d.date, d.amount_minor)
    for c in result.cash:
        for x in c.lines:
            if x.component == "principal":
                add(x.item_id, c.date, -x.amount_minor)
                if c.returned_on is not None:
                    add(x.item_id, max(c.returned_on, c.date), x.amount_minor)
    out = {}
    for item, per in moves.items():
        running = low = 0
        for day in sorted(per):
            running += per[day]
            low = min(low, running)
        out[item] = low
    return out


def _ledger_allows(doc: dict[str, Any], name: str) -> Replay:
    """The booking-date reading, if the ledger allows that history: no invoice's principal below
    zero at the end of ANY day (I6: the ledger refuses a netting or a correction posted after an
    allocation that takes more than it left, and allocates a payment only what the file owes) —
    review round 5 (new:netting-property-filter-misses-mid-history-overdraw: round 4 looked at
    `as_of` only)."""
    booked = _run_doc(_at(doc), name)
    case = harness.parse_case(_at(doc), name=name, claim_type="b2b_invoice")
    assume(all(low >= 0 for low in _lowest(booked, case.facts).values()))
    return booked


def _check_reading(doc: dict[str, Any], name: str) -> tuple[value_dates.Chosen, Replay, Replay]:
    """The reading used never claims more than the booking-date reading on any day, to the cent,
    and is the earlier-date reading (written as the oracle reads it, every payment at the earlier
    of its two dates) whenever that one claims no more; else the booking-date reading, with one
    note naming the first day over. A file whose value dates count no payment earlier from our
    start has one reading."""
    booked = _ledger_allows(doc, name)
    earlier = _run_doc(_literal(doc), name)
    case = harness.parse_case(doc, name=name, claim_type="b2b_invoice")
    chosen = golden.replay_case(case)
    codes = [n.code for n in chosen.result.notes if n.code.startswith("payment_")]
    if case.earlier is None:
        assert earlier.daily == booked.daily
        assert (chosen.result.daily, codes) == ((), [])
        assert chosen.result.totals() == booked.totals()
        return chosen, booked, earlier
    assert all(c <= b for c, b in zip(chosen.result.daily, booked.daily, strict=True))
    no_more = all(e <= b for e, b in zip(earlier.daily, booked.daily, strict=True))
    assert chosen.earlier == no_more
    want = earlier if no_more else booked
    assert chosen.result.daily == want.daily
    assert chosen.result.totals() == want.totals()
    assert [(c.cash_id, c.date) for c in chosen.result.cash] == [
        (c.cash_id, c.date) for c in want.cash
    ]
    if no_more:
        assert codes == ["payment_value_date"] * len(case.moved)
        assert chosen.over is None
    else:
        assert codes == ["payment_booking_date"]
        assert chosen.over == value_dates.first_over(earlier, booked, START)
    return chosen, booked, earlier


def _euros(minor: int) -> str:
    return f"{minor // 100}.{minor % 100:02d}"


@st.composite
def _netted_files(
    draw: st.DrawFn, *, after_booking: bool = False, returns: bool = False
) -> dict[str, Any]:
    """Two or three invoices, a credit note netted against one of them on N, a payment booked on
    BOOKED and valued earlier; N between the two dates (`after_booking`: after both), posted
    before or after the allocation (`order`, which changes nothing); with `returns`, N taken back
    on a drawn day (or never). The amount is one the ledger could allocate: at most the principal
    less the credit note, or the whole principal when N is taken back by the booking date (the
    ledger then saw it gone). (Unchanged from round 4, so a seed draws the same files.)"""
    back = draw(st.integers(1, 20))
    value = BOOKED - timedelta(days=back)
    netted = (
        BOOKED + timedelta(days=draw(st.integers(1, 20)))
        if after_booking
        else value + timedelta(days=draw(st.integers(1, back)))
    )
    returned = (
        draw(st.none() | st.integers(0, 40).map(lambda d: netted + timedelta(days=d)))
        if returns
        else None
    )
    start = date(2026, 4, 20)
    span = (netted - date(2026, 4, 21)).days
    count = draw(st.integers(2, 3))
    dues = [date(2026, 4, 21) + timedelta(days=draw(st.integers(0, span)))]  # the target: due by N
    dues += [
        date(2026, 4, 21) + timedelta(days=draw(st.integers(0, 160))) for _ in range(count - 1)
    ]
    principals = [draw(st.integers(1_000, 200_000)) for _ in range(count)]
    credit = draw(st.integers(1, principals[0]))
    gone = returned is not None and returned <= BOOKED
    paid = draw(st.integers(100, sum(principals) - (0 if gone else credit)))
    doc: dict[str, Any] = yaml.safe_load(NETTING_CASE.read_text(encoding="utf-8"))
    doc["as_of"] = THROUGH.isoformat()
    doc["expected"] = {}
    names = [f"F-{k}" for k in range(count)]
    inputs = doc["inputs"]
    inputs["items"] = [
        {
            "id": n,
            "kind": "invoice",
            "issue_date": (d - timedelta(days=30)).isoformat(),
            "due_date": d.isoformat(),
        }
        for n, d in zip(names, dues, strict=True)
    ]
    inputs["items"].append({"id": "AV-C", "kind": "credit_note", "issue_date": netted.isoformat()})
    opened = start.isoformat()
    inputs["openings"] = [
        {"item": n, "component": "principal", "date": opened, "amount": _euros(p)}
        for n, p in zip(names, principals, strict=True)
    ]
    inputs["openings"].append(
        {"item": "AV-C", "component": "principal", "date": opened, "amount": f"-{_euros(credit)}"}
    )
    lines = [
        {"item": names[0], "component": "principal", "amount": _euros(credit)},
        {"item": "AV-C", "component": "principal", "amount": f"-{_euros(credit)}"},
    ]
    first = draw(st.booleans())
    nrow: dict[str, Any] = {
        "id": "N",
        "kind": "netting",
        "date": netted.isoformat(),
        "order": 1 if first else 2,
        "amount": "0.00",
        "lines": lines,
    }
    if returned is not None:
        nrow["returned_on"] = returned.isoformat()
    inputs["cash"] = [
        nrow,
        {
            "id": "P",
            "date": BOOKED.isoformat(),
            "value_date": value.isoformat(),
            "order": 2 if first else 1,
            "amount": _euros(paid),
        },
    ]
    return doc


NETTING = "netting-between-value-and-booking"


@REPLAYS
@given(_netted_files(returns=True))
def test_a_payment_read_before_its_booking_claims_no_more_and_no_item_goes_below_zero(
    doc: dict[str, Any],
) -> None:
    """Rounds 1, 2 and 5: N between the two dates, posted before or after the allocation, taken
    back on any day or never, on a history the ledger allows (no invoice below zero on ANY day at
    the booking dates — round 4 looked at `as_of` only and kept a history where N, posted after the
    allocation on P's booking day, took F-0 to -36,60 € until its return:
    `test_the_ledger_refuses_a_netting_that_takes_an_item_below_zero_before_as_of`): the reading
    used claims no more than the booking date on any day, exactly, and no invoice goes below zero
    on any day in it."""
    chosen, _booked, _earlier = _check_reading(doc, NETTING)
    case = harness.parse_case(doc, name=NETTING, claim_type="b2b_invoice")
    facts = case.earlier if chosen.earlier and case.earlier is not None else case.facts
    assert all(low >= 0 for low in _lowest(chosen.result, facts).values())


@REPLAYS
@given(_netted_files(after_booking=True, returns=True))
def test_a_netting_dated_after_both_dates_keeps_its_lines(doc: dict[str, Any]) -> None:
    """N dated after both of P's dates, taken back or not: read earlier, P leaves N its lines; the
    reading used claims no more than the booking date on any day, and no invoice goes below
    zero."""
    chosen, _booked, _earlier = _check_reading(doc, NETTING)
    case = harness.parse_case(doc, name=NETTING, claim_type="b2b_invoice")
    facts = case.earlier if chosen.earlier and case.earlier is not None else case.facts
    assert all(low >= 0 for low in _lowest(chosen.result, facts).values())


def test_the_ledger_refuses_a_netting_that_takes_an_item_below_zero_before_as_of() -> None:
    """Review round 5 (new:netting-property-filter-misses-mid-history-overdraw): N (36,60 € on
    F-0, dated on P's booking day 06-15, posted after P's allocation, taken back on 07-07) and P
    (128,73 €, valued 06-14): at the booking dates P pays F-0 first and N takes it to -36,60 € from
    06-15 to 07-07 — a history the ledger refuses (I6), though every item is at or above zero on
    12-31, which is all round 4's filter read (and there the earlier date's 191,24 € against
    191,17 € failed the property)."""
    doc = yaml.safe_load(NETTING_CASE.read_text(encoding="utf-8"))
    doc["as_of"], doc["expected"] = "2026-12-31", {}
    inputs = doc["inputs"]
    inputs["items"] = [
        {"id": "F-0", "kind": "invoice", "issue_date": "2026-05-02", "due_date": "2026-06-01"},
        {"id": "F-1", "kind": "invoice", "issue_date": "2026-06-27", "due_date": "2026-07-27"},
        {"id": "F-2", "kind": "invoice", "issue_date": "2026-05-14", "due_date": "2026-06-13"},
        {"id": "AV-C", "kind": "credit_note", "issue_date": "2026-06-15"},
    ]
    inputs["openings"] = [
        {"item": i, "component": "principal", "date": "2026-04-20", "amount": a}
        for i, a in (("F-0", "40.75"), ("F-1", "169.86"), ("F-2", "19.28"), ("AV-C", "-36.60"))
    ]
    inputs["cash"] = [
        {"id": "N", "kind": "netting", "date": "2026-06-15", "order": 2, "amount": "0.00",
         "returned_on": "2026-07-07",
         "lines": [{"item": "F-0", "component": "principal", "amount": "36.60"},
                   {"item": "AV-C", "component": "principal", "amount": "-36.60"}]},
        {"id": "P", "date": "2026-06-15", "value_date": "2026-06-14", "order": 1,
         "amount": "128.73"},
    ]  # fmt: skip
    booked = _run_doc(_at(doc), NETTING)
    case = harness.parse_case(_at(doc), name=NETTING, claim_type="b2b_invoice")
    assert {k: v for k, v in booked.balances.items() if v < 0} == {("AV-C", "principal"): -3_660}
    assert _lowest(booked, case.facts) == {"F-0": -3_660, "F-1": 0, "F-2": 0}
    assert _run_doc(_literal(doc), NETTING).totals()["total"] == 19_124
    assert booked.totals()["total"] == 19_117


# several bank payments, direct payments, corrections, returns


def _cash_row(
    draw: st.DrawFn, k: int, cash: list[dict[str, Any]], days: list[date], left: int
) -> dict[str, Any]:
    """The k-th piece of cash of `_returned_files` (`days`: the tie days, or none)."""
    ties = bool(days)
    kinds = ["payment"] if k == 0 else ["payment", "payment", "payment", "direct_payment"]
    kind = draw(st.sampled_from(kinds))
    if ties:
        booked = draw(st.sampled_from(days))
    else:
        booked = START + timedelta(days=draw(st.integers(-10, 90)))
    if k == 1 and not ties and draw(st.integers(0, 3)):  # between the first one's two dates
        first = date.fromisoformat(cash[0]["value_date"])
        gap = (date.fromisoformat(cash[0]["date"]) - first).days
        booked = first + timedelta(days=draw(st.integers(0, gap)))
    row: dict[str, Any] = {
        "id": f"C{k}",
        "kind": kind,
        "date": booked.isoformat(),
        "amount": _euros(draw(st.integers(100, max(100, left // 2)))),
        "order": draw(st.integers(1, 3 if ties else 9)),
    }
    if kind == "payment" and (k == 0 or draw(st.booleans())):
        if ties:
            value = draw(st.sampled_from(days)) - timedelta(days=draw(st.integers(0, 3)))
            value = min(value, booked - timedelta(days=1))
        else:
            value = booked - timedelta(days=draw(st.integers(1, 25)))
        row["value_date"] = value.isoformat()
    back = draw(st.none() | st.integers(0, 60))
    if back is not None:
        on = draw(st.sampled_from(days)) + timedelta(days=back % 6) if ties else booked
        row["returned_on"] = max(booked, on + timedelta(days=0 if ties else back)).isoformat()
    return row


def _corrections(draw: st.DrawFn, names: list[str], principals: list[int]) -> list[dict[str, Any]]:
    """Now and then a correction raising an invoice, or a credit taken back or not."""
    deltas = []
    for _ in range(draw(st.sampled_from([0, 0, 1, 2]))):
        target = draw(st.integers(0, len(names) - 1))
        on = START + timedelta(days=draw(st.integers(1, 90)))
        size = draw(st.integers(1, principals[target] // 2 + 1))
        if draw(st.booleans()):
            deltas.append((names[target], on, size))
        else:
            deltas.append((names[target], on, -size))
            undone = draw(st.none() | st.integers(1, 40))
            if undone is not None:
                deltas.append((names[target], on + timedelta(days=undone), size))
    return [
        {
            "item": n,
            "component": "principal",
            "date": d.isoformat(),
            "amount": _euros(a) if a > 0 else f"-{_euros(-a)}",
            "kind": "adjustment",
        }
        for n, d, a in deltas
    ]


def _tie_netting(
    draw: st.DrawFn,
    inputs: dict[str, Any],
    names: list[str],
    principals: list[int],
    days: list[date],
) -> None:
    """A credit note AV-C netted against an invoice on a tie day, taken back or not."""
    target = draw(st.integers(0, len(names) - 1))
    credit = draw(st.integers(1, principals[target] // 2 + 1))
    inputs["items"].append({"id": "AV-C", "kind": "credit_note", "issue_date": "2026-04-20"})
    inputs["openings"].append(
        {"item": "AV-C", "component": "principal", "date": START.isoformat(),
         "amount": f"-{_euros(credit)}"}
    )  # fmt: skip
    netting: dict[str, Any] = {
        "id": "N",
        "kind": "netting",
        "date": draw(st.sampled_from(days)).isoformat(),
        "order": draw(st.integers(1, 3)),
        "amount": "0.00",
        "lines": [
            {"item": names[target], "component": "principal", "amount": _euros(credit)},
            {"item": "AV-C", "component": "principal", "amount": f"-{_euros(credit)}"},
        ],
    }
    if draw(st.booleans()):
        netting["returned_on"] = (draw(st.sampled_from(days)) + timedelta(days=3)).isoformat()
    inputs["cash"].append(netting)


@st.composite
def _returned_files(draw: st.DrawFn, *, ties: bool = False) -> dict[str, Any]:
    """Two to four invoices (some due before our start), two to five pieces of cash — bank
    payments booked from ten days before our start, valued up to 25 days earlier or not, and direct
    payments — each taken back on its day or up to 60 days later, or never; a correction raising an
    invoice or a credit (taken back or not) now and then; and with `ties`, every date drawn from
    three days (and up to three days before them), orders from 1 to 3, and a netting now and then
    (review round 5: the shapes a tie-heavy search found). The first is a bank payment valued
    earlier, the second (mostly) booked between its two dates."""
    count = draw(st.integers(2, 4))
    dues = [START + timedelta(days=draw(st.integers(-30, 160))) for _ in range(count)]
    principals = [draw(st.integers(1_000, 200_000)) for _ in range(count)]
    names = [f"F-{k}" for k in range(count)]
    days = [START + timedelta(days=draw(st.integers(-5, 60))) for _ in range(3)] if ties else []
    left = sum(principals)
    cash: list[dict[str, Any]] = []
    for k in range(draw(st.integers(2, 5))):
        cash.append(_cash_row(draw, k, cash, days, left))
        left -= int(cash[-1]["amount"].replace(".", ""))
    doc: dict[str, Any] = yaml.safe_load(RETURNED_CASE.read_text(encoding="utf-8"))
    doc["as_of"] = draw(st.sampled_from(["2026-07-15", "2026-09-30", "2026-12-31"]))
    doc["expected"] = {}
    inputs = doc["inputs"]
    inputs["items"] = [
        {
            "id": n,
            "kind": "invoice",
            "issue_date": (d - timedelta(days=30)).isoformat(),
            "due_date": d.isoformat(),
        }
        for n, d in zip(names, dues, strict=True)
    ]
    inputs["openings"] = [
        {"item": n, "component": "principal", "date": START.isoformat(), "amount": _euros(p)}
        for n, p in zip(names, principals, strict=True)
    ]
    inputs["openings"] += _corrections(draw, names, principals)
    inputs["cash"] = cash
    if ties and draw(st.booleans()):
        _tie_netting(draw, inputs, names, principals, days)
    return doc


RETURNED = "payment-returned-between-value-and-booking"


@REPLAYS
@given(_returned_files())
def test_the_reading_used_never_claims_more_whatever_is_taken_back(doc: dict[str, Any]) -> None:
    """Several bank payments read before their booking dates, among direct payments and
    corrections, any of them taken back on any day or never, as the ledger allows: the reading
    used claims no more than the booking dates on any day, to the cent (rounds 3 and 4 allowed a
    cent per payment read earlier, and the round-4 verifier found 1,99 € more), and is the
    earlier-date reading whenever that one claims no more."""
    _check_reading(doc, RETURNED)


@REPLAYS
@given(_returned_files(ties=True))
def test_the_reading_used_never_claims_more_on_tie_heavy_files(doc: dict[str, Any]) -> None:
    """The same, every date drawn from three days, orders from 1 to 3, a netting now and then (the
    round-4 verifier's tie-heavy search found 8 cents more under round 4's rules)."""
    _check_reading(doc, RETURNED)


@REPLAYS
@given(_returned_files(ties=True), st.data())
def test_the_daily_claims_are_the_replays_through_any_day(
    doc: dict[str, Any], data: st.DataObject
) -> None:
    """`Replay.daily` against replays through the days the facts move, the day after each, and two
    drawn days, both readings."""
    days = _event_days(doc)
    as_of = date.fromisoformat(str(doc["as_of"]))
    days += [
        START + timedelta(days=data.draw(st.integers(0, (as_of - START).days))) for _ in range(2)
    ]
    case = _parse(_at(doc))
    assume(all(v >= 0 for v in _lowest(_run_doc(_at(doc), RETURNED), case.facts).values()))
    _daily_matches(doc, days)


# -- texts -----------------------------------------------------------------------------------------

_REPO = Path(__file__).resolve().parents[2]
#: The texts that stated the earlier date's bound (review rounds 3 and 5).
_STATED = [
    "docs/CALCULATION_RULES.md",
    "docs/COMPLIANCE.md",
    "docs/PROGRESS.md",
    "docs/design/m3-calculation.md",
    "docs/design/m3b-1-followup-plan.md",
    "docs/adr/0015-calculation-engine-and-accrual-posting.md",
    "worker/src/collectoo_worker/engine/facts.py",
    "worker/src/collectoo_worker/engine/value_dates.py",
    "worker/src/collectoo_worker/engine_db.py",
]
_ONE_CENT = re.compile(r"but for (?:one|a) cent|no more than (?:that|one) cent|allow that cent")
#: Round 5: the bound is exact. A text may tell what rounds 3 and 4 said only in the past tense
#: (« said », « allowed »), never state it.
_ROUNDING = re.compile(
    r"(?<!said )(?<!allowed )(?:claims? no more than (?:at )?(?:its|the) booking date"
    r" but for (?:per-line )?rounding|can owe a few cents more)"
)


@pytest.mark.parametrize("path", _STATED)
def test_no_text_states_an_allowance_on_the_earlier_date_s_bound(path: str) -> None:
    """The earlier-date reading is used only when it claims no more on any day: no text may state a
    cent, rounding or « a few cents » as an allowance (rounds 3 and 4 did; question 26 said « a few
    cents » for a gap without bound)."""
    text = " ".join((_REPO / path).read_text(encoding="utf-8").split())
    assert _ONE_CENT.findall(text) == []
    assert _ROUNDING.findall(text) == []
