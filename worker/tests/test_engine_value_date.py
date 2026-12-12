"""M3b-1 follow-up (plan docs/design/m3b-1-followup-plan.md §2; brief B4; founder question 25,
default corrected 2026-12-04; OQ-62): the engine's loader dates a bank payment's allocations at the
EARLIER of the payment's booking and value dates, for every pack — as `private.encaissement_date`
does (founder #2, OQ-36). Pure: `facts.payment_day` and `engine_db.cash_days` over ledger histories
simulated as the ledger writes them (`jobs/allocation.plan_all`'s dates,
`public.reverse_allocation`'s `unalloc:` reversals at the allocation's own date, a bank return's
`return:` reversals of every live allocation of the payment, on every file, at
`greatest(return date, allocation date)`).

Properties (the oracles keep duplicates: lists, never sets):
* an allocation is read no later than the ledger dates it and no earlier than the payment's day E;
* a désimputed allocation is live for no day (« never allocated »);
* from the booking date on, the engine's live allocations are the ledger's, on every file;
* on no day does the engine hold more of a payment than its amount, all files together;
* a payment valued on or after its booking date (or without a value date) changes nothing;
* a reversal of an allocation the loader cannot date (another key) is reported, never guessed."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from collectoo_worker import engine_db
from collectoo_worker.engine.facts import payment_day
from collectoo_worker.remittance.deadline import encaissement_date

PROPS = settings(max_examples=300, deadline=None)
BOOKED = date(2026, 6, 15)
AMOUNT = 100_000
FILES = ("A", "X")
T0 = datetime(2026, 6, 15, 8, tzinfo=UTC)


# -- payment_day ---------------------------------------------------------------------------------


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


def _engine_intervals(ledger: _Ledger, file: str) -> list[tuple[str, date, date | None]]:
    es = ledger.of(file)
    got = engine_db.cash_days(es, ledger.payments())
    assert got.unread == ()
    return [
        (e.id, got.days[e.id], got.returned.get(e.id))
        for e in es.values()
        if e.type == "allocation"
    ]


@PROPS
@given(_ledgers())
def test_an_allocation_is_read_between_the_payment_s_day_and_its_ledger_date(
    ledger: _Ledger,
) -> None:
    first = payment_day(BOOKED, ledger.value)
    for file in FILES:
        got = engine_db.cash_days(ledger.of(file), ledger.payments())
        for e in ledger.of(file).values():
            if e.type == "allocation":
                assert first <= got.days[e.id] <= e.day
                back = got.returned.get(e.id)
                assert back is None or back >= got.days[e.id]


@PROPS
@given(_ledgers())
def test_a_desimputed_allocation_is_live_for_no_day(ledger: _Ledger) -> None:
    for file in FILES:
        es = ledger.of(file)
        got = engine_db.cash_days(es, ledger.payments())
        for e in es.values():
            if e.key is not None and e.key.startswith("unalloc:"):
                assert e.reverses is not None
                assert got.returned[e.reverses] == got.days[e.reverses]


@PROPS
@given(_ledgers())
def test_from_the_booking_date_the_engine_holds_what_the_ledger_holds(ledger: _Ledger) -> None:
    for file in FILES:
        engine = _engine_intervals(ledger, file)
        books = _ledger_intervals(ledger, file)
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
def test_a_payment_valued_on_or_after_its_booking_changes_nothing(ledger: _Ledger) -> None:
    if ledger.value is not None and ledger.value < BOOKED:
        ledger.value = BOOKED + timedelta(days=(BOOKED - ledger.value).days % 7)
    for file in FILES:
        assert _engine_intervals(ledger, file) == _ledger_intervals(ledger, file)
        assert engine_db.cash_days(ledger.of(file), ledger.payments()).earlier == {}


def test_the_example_reads_the_payment_ten_days_earlier_and_notes_it() -> None:
    """P valued 10 days before its booking: allocated on A at its booking; partly returned on
    06-20; the rest allocated again on A from the return (not_before): the first allocation is read
    from 06-05 to 06-20, the second from 06-20."""
    ledger = _Ledger(BOOKED - timedelta(days=10))
    ledger.allocate("A", 4)
    ledger.bank_return(5, 2)
    ledger.allocate("A", 4)
    got = engine_db.cash_days(ledger.of("A"), ledger.payments())
    first, second = (e for e in ledger.of("A").values() if e.type == "allocation")
    assert (first.day, second.day) == (BOOKED, date(2026, 6, 20))
    assert got.days == {first.id: date(2026, 6, 5), second.id: date(2026, 6, 20)}
    assert got.returned == {first.id: date(2026, 6, 20)}
    assert got.earlier == {"P": (date(2026, 6, 5), BOOKED)}


def test_a_same_day_return_keeps_a_new_allocation_at_the_booking_date() -> None:
    """A return dated on the booking day sets no not_before: the rest is allocated again at the
    booking date, after the return — read at its ledger date (the money returned is not read
    twice)."""
    ledger = _Ledger(BOOKED - timedelta(days=10))
    ledger.allocate("A", 4)
    ledger.bank_return(0, 2)
    ledger.allocate("A", 4)
    got = engine_db.cash_days(ledger.of("A"), ledger.payments())
    first, second = (e for e in ledger.of("A").values() if e.type == "allocation")
    assert (first.day, second.day) == (BOOKED, BOOKED)
    assert got.days == {first.id: date(2026, 6, 5), second.id: BOOKED}
    assert got.returned == {first.id: BOOKED}


def test_a_desimputed_payment_is_not_noted() -> None:
    ledger = _Ledger(BOOKED - timedelta(days=10))
    ledger.allocate("A", 4)
    ledger.unallocate("A")
    got = engine_db.cash_days(ledger.of("A"), ledger.payments())
    assert got.earlier == {}
    (alloc,) = (e for e in ledger.of("A").values() if e.type == "allocation")
    assert got.days[alloc.id] == got.returned[alloc.id] == date(2026, 6, 5)


@pytest.mark.parametrize("key", ["refund_bounce:x", "manual:x", None])
def test_a_reversal_of_an_allocation_under_another_key_is_reported_never_guessed(
    key: str | None,
) -> None:
    ledger = _Ledger(BOOKED - timedelta(days=10))
    ledger.allocate("A", 4)
    (alloc,) = ledger.live("A")
    rev = ledger._post("A", "reversal", BOOKED + timedelta(days=3), reverses=alloc.id, key=key)
    got = engine_db.cash_days(ledger.of("A"), ledger.payments())
    assert got.unread == (rev,)


def test_an_allocation_dated_at_our_start_keeps_it_and_the_note_names_our_start() -> None:
    """A payment booked before our servicing start (released by ops) is allocated at the start: that
    allocation keeps its date. One booked after the start but valued before it is read from its
    value date, which the replay counts from our start: the note names the start."""
    ledger = _Ledger(BOOKED - timedelta(days=10))
    start = BOOKED + timedelta(days=5)
    ledger.tick += 1
    at_start = engine_db.LedgerEntry("s1", "allocation", start, T0, "payment", None, payment_id="P")
    got = engine_db.cash_days({"s1": at_start}, ledger.payments(), start)
    assert got.days == {"s1": start}
    assert got.earlier == {}
    ledger.allocate("A", 4)
    (alloc,) = ledger.live("A")
    later_start = BOOKED - timedelta(days=4)
    got = engine_db.cash_days(ledger.of("A"), ledger.payments(), later_start)
    assert got.days == {alloc.id: date(2026, 6, 5)}  # the replay counts it from our start
    assert got.earlier == {"P": (later_start, BOOKED)}


def test_an_allocation_without_its_payment_keeps_its_ledger_date() -> None:
    ledger = _Ledger(BOOKED - timedelta(days=10))
    ledger.allocate("A", 4)
    (alloc,) = ledger.live("A")
    got = engine_db.cash_days(ledger.of("A"), {})
    assert got.days == {alloc.id: BOOKED}
    assert got.earlier == {}
