"""A bank payment in several allocations, read whole in a notice's delay (M3b-3; brief B2, B3): what
the file held of it at once is added up, what it held in turn is the same money.

The histories are written as the ledger writes them — the days of `jobs/allocation.plan_all`, of
`public.reverse_allocation` and of a bank return (`private.debit_post_rows`) — and read by the
loader itself (`engine_db._Batch._ledger`). The oracle knows nothing of the engine: it looks at the
allocations the ledger held after each entry, day by day.

The invariant: on each day a delay reads, a payment counts for no more than its amount and for no
less than its allocations live that day."""

from __future__ import annotations

import dataclasses
import itertools
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from hypothesis import assume, given, settings
from hypothesis import strategies as st
from test_engine_readings import _acc, _notice, _two
from test_notice_payment_dates import _facts, _outcome, _replay

from collectoo_worker import engine_db
from collectoo_worker.engine import debts, readings
from collectoo_worker.engine.facts import CashEvent, Delta, Facts, Item, PendingMoney
from collectoo_worker.engine.replay import Replay

ITEM = "PRO-2022-7"
START = date(2025, 8, 20)
DAY = timedelta(days=1)
FILE, OTHER = "file", "another file"


# -- a payment's history, as the ledger writes it --------------------------------------------------


@dataclass
class _Payment:
    """One payment of `amount`, booked and valued, on our file and another of the debtor's."""

    amount: int
    booking: date
    value: date | None = None
    shares: tuple[int, ...] = (1,)  # an allocation is made in parts of these weights
    name: str = "P"
    other: date = START  # the other file's servicing start
    clock: datetime = datetime(2025, 9, 1, 8, tzinfo=UTC)
    entries: list[engine_db.LedgerEntry] = field(default_factory=list)
    file: dict[str, str] = field(default_factory=dict)  # by allocation
    minor: dict[str, int] = field(default_factory=dict)  # by allocation
    back: int = 0
    gone: list[tuple[date, int]] = field(default_factory=list)  # returned or refunded, by day
    held: list[frozenset[str]] = field(default_factory=list)  # our file's, after each entry

    def _post(self, day: date, reverses: str | None = None, key: str | None = None) -> str:
        self.clock += timedelta(minutes=1)
        entry = engine_db.LedgerEntry(
            id=f"{self.name}{len(self.entries):02d}",
            type="allocation" if reverses is None else "reversal",
            day=day,
            posted_at=self.clock,
            source_type="payment",
            reverses=reverses,
            payment_id=self.name,
            key=key,
        )
        self.entries.append(entry)
        return entry.id

    def _snapshot(self) -> None:
        self.held.append(frozenset(self.live(FILE)))

    def live(self, *files: str) -> list[str]:
        gone = {e.reverses for e in self.entries}
        return [i for i, f in self.file.items() if i not in gone and f in files]

    @property
    def free(self) -> int:
        return self.amount - self.back - sum(self.minor[i] for i in self.live(FILE, OTHER))

    @property
    def not_before(self) -> date | None:
        """The last reversal dated after the entry it reverses, on any file."""
        days = {e.id: e.day for e in self.entries}
        moved = [e.day for e in self.entries if e.reverses and e.day > days[e.reverses]]
        return max(moved, default=None)

    def allocate(self, file: str = FILE, amount: int | None = None) -> None:
        """At the latest of the booking date, the file's servicing start and `not_before`."""
        rest = self.free if amount is None else min(amount, self.free)
        start = START if file == FILE else self.other
        at = max(self.booking, start, self.not_before or self.booking)
        whole, weights = rest, sum(self.shares)
        for k, share in enumerate(self.shares, 1):
            part = rest if k == len(self.shares) else whole * share // weights
            if part > 0:
                entry = self._post(at)
                self.file[entry], self.minor[entry] = file, part
                self._lines(entry, part)
                self._snapshot()
                rest -= part

    def _lines(self, entry: str, part: int) -> None:
        self.entries[-1].lines.append((ITEM, "principal", -part))
        assert self.entries[-1].id == entry

    def take_back(self, file: str = FILE) -> None:
        """« Désimputer »: every live allocation on the file, each at its own date."""
        days = {e.id: e.day for e in self.entries}
        for i in self.live(file):
            self._post(days[i], i, f"unalloc:{i}")
        self._snapshot()

    def bank_return(self, day: date, amount: int) -> None:
        """Every live allocation, on every file, at the later of the return's date and its own."""
        days = {e.id: e.day for e in self.entries}
        self._out(day, min(amount, self.amount - self.back))
        for i in self.live(FILE, OTHER):
            self._post(max(day, days[i]), i, f"return:{day}:{i}")
        self._snapshot()

    def refund(self, day: date, amount: int) -> None:
        """Paid back to the debtor, of what is allocated nowhere: no allocation is reversed."""
        self._out(day, min(amount, self.free))

    def _out(self, day: date, amount: int) -> None:
        self.back += amount
        self.gone.append((day, amount))

    def left(self, day: date) -> int:
        """What was left of the payment at the end of `day`, wherever it was."""
        return self.amount - sum(m for d, m in self.gone if d <= day)

    def then(self, days: int) -> None:
        self.clock += timedelta(days=days)

    def run(self, steps: Sequence[tuple[str, Any, int]]) -> None:
        """`_STEPS`: a statement's returns are dated in the order they are posted."""
        returned = self.booking
        for kind, where, n in steps:
            if kind == "allocate":
                self.allocate(where, None if n == 4 else self.free * n // 4)
            elif kind == "take back":
                self.take_back(where)
            elif kind == "wait":
                self.then(where)
            elif self.back < self.amount:
                returned = max(returned, self.booking + timedelta(days=where))
                if kind == "refund":
                    self.refund(returned, self.free * n // 4)
                else:
                    self.bank_return(returned, (self.amount - self.back) * n // 4)

    # -- what the loader gives

    def loaded(self) -> tuple[CashEvent, ...]:
        ours = {i for i, f in self.file.items() if f == FILE}
        es = {e.id: e for e in self.entries if {e.id, e.reverses} & ours}
        returns = [e.posted_at for e in self.entries if _returned(e)]
        rows = [(self.name, self.booking, self.value, min(returns, default=None))]
        left = [(self.name, d, self.left(d)) for d in sorted({d for d, m in self.gone if m})]
        conn = _Conn(rows, left)
        batch = engine_db._Batch(conn, [FILE], date(2030, 1, 1))  # type: ignore[arg-type]
        return tuple(batch._ledger({FILE: es}, {FILE: START})[0][FILE])

    def pending(self) -> tuple[PendingMoney, ...]:
        if self.free <= 0:
            return ()
        booked = self.booking, self.value
        return (PendingMoney(self.name, "matched", self.free, *booked, self.not_before),)

    # -- the oracle

    @property
    def first(self) -> date:
        """The day the payment was made: the earlier of its two dates."""
        return min(self.booking, self.value or self.booking)

    def _made(self, i: str) -> date:
        """The day an allocation is there from: the day the payment was made, or the day after which
        the ledger allocated it again."""
        entry = next(e for e in self.entries if e.id == i)
        again = any(_returned(e) and e.posted_at < entry.posted_at for e in self.entries)
        return self.first if entry.day == START or not again else entry.day

    def _span(self, i: str) -> tuple[date, date | None] | None:
        """The days an allocation is there; none when taken back (« désimputé »)."""
        end = next((e for e in self.entries if e.reverses == i), None)
        if end is not None and (end.key or "").startswith("unalloc:"):
            return None
        return self._made(i), None if end is None else end.day

    def there(self, day: date, since: tuple[int, date] | None = None) -> int:
        """The most the file held at once of what was there on `day`; `since`: what was posted from
        the entry of that rank on, there from that day whatever day the ledger dated it."""
        spans = {i: self._span(i) for i, f in self.file.items() if f == FILE}
        if since is not None:
            new = {e.id for e in self.entries[since[0] :]}
            spans |= {i: (since[1], None) for i in spans if i in new}
        on = {i for i, s in spans.items() if s and s[0] <= day and (s[1] is None or s[1] > day)}
        return max((sum(self.minor[i] for i in held & on) for held in self.held), default=0)


class _Conn:
    """The reads `_Batch._ledger` makes: no stored plan, the payment's dates and, of one taken back,
    what was left of it."""

    def __init__(self, rows: list[tuple[Any, ...]], left: list[tuple[Any, ...]] | None = None):
        self.rows, self.left, self.read = rows, left or [], list[str]()

    def execute(self, sql: str, _args: object) -> _Conn:
        self.read.append(sql)
        if "allocation_plan" in sql:
            return _Conn([])
        return _Conn(self.left if "cash_out" in sql else self.rows)

    def fetchall(self) -> list[tuple[Any, ...]]:
        return self.rows


def _returned(e: engine_db.LedgerEntry) -> bool:
    return (e.key or "").startswith("return:")


def _own(cash: Sequence[CashEvent]) -> list[CashEvent]:
    """The allocations on the day a delay reads them at, as `replay._Run._own_date`."""
    out = []
    for c in cash:
        day = c.made_on(START)
        out.append(
            dataclasses.replace(c, date=day, returned_on=day if c.undone_on else c.returned_on)
        )
    return out


def _money(cash: Sequence[CashEvent], day: date) -> int:
    """What a replay of `cash` holds on `day`."""
    return sum(
        c.amount_minor
        for c in cash
        if c.date <= day and (c.returned_on is None or c.returned_on > day)
    )


_STEP = st.one_of(
    st.tuples(st.just("allocate"), st.sampled_from([FILE, FILE, OTHER]), st.integers(1, 4)),
    st.tuples(st.just("take back"), st.sampled_from([FILE, FILE, OTHER]), st.just(0)),
    st.tuples(st.just("return"), st.integers(-12, 25), st.integers(1, 4)),
    st.tuples(st.just("refund"), st.integers(-12, 25), st.integers(1, 4)),
    st.tuples(st.just("wait"), st.integers(1, 3), st.just(0)),
)


@st.composite
def _known(draw: st.DrawFn) -> list[tuple[str, Any, int]]:
    """The histories a random one seldom makes: taken back here, a part of it put on the other file
    since; returned from both, allocated again on both, then taken back from the other; returned
    from the other alone."""
    part, back = st.integers(1, 4), st.tuples(st.just("return"), st.integers(-5, 25), st.just(1))
    here, there = ("allocate", FILE), ("allocate", OTHER)
    both = [(*here, draw(part)), (*there, 4)]
    known: list[tuple[str, Any, int]] = draw(
        st.sampled_from(
            [
                [(*here, 4), ("take back", FILE, 0), (*there, draw(part))],
                [*both, draw(back), *both, ("take back", OTHER, 0)],
                [(*there, 4), draw(back)],
            ]
        )
    )
    return known + draw(st.lists(_STEP, max_size=2))


_STEPS = st.one_of(st.lists(_STEP, min_size=1, max_size=9), _known())


@st.composite
def _payments(draw: st.DrawFn, amount: int = 10_000) -> _Payment:
    booking = START + timedelta(days=draw(st.integers(-15, 20)))
    value = draw(st.none() | st.integers(-6, 6).map(lambda d: booking + timedelta(days=d)))
    shares = draw(st.sampled_from([(1,), (1, 1), (3, 1), (1, 2, 1)]))
    other = START + timedelta(days=draw(st.sampled_from([0, 0, -20, 12])))
    p = _Payment(amount, booking, value, shares, other=other)
    p.run(draw(_STEPS))
    return p


_ON = st.integers(-25, 50).map(lambda k: START + timedelta(days=k))


# -- the invariant ---------------------------------------------------------------------------------


@settings(max_examples=400, deadline=None)
@given(_payments(), st.lists(_ON, min_size=1, max_size=6))
def test_a_payment_counts_for_what_the_file_held_of_it_each_day(
    p: _Payment, days: list[date]
) -> None:
    cash = _own(p.loaded())
    for day in days:
        there = readings.in_time(cash, day)
        counted = sum(c.amount_minor for c in there if c.returned_on is None)
        assert counted == p.there(day), day
        assert counted <= p.amount
        for held in p.held:
            live = [c.amount_minor for c in cash if c.id in held and _money([c], day)]
            assert counted >= sum(live), day


@settings(max_examples=400, deadline=None)
@given(_payments(), _ON, st.booleans(), st.integers(0, 20))
def test_a_payment_is_one_input_and_its_readings_what_it_may_have_paid(
    p: _Payment, last: date, shown: bool, before: int
) -> None:
    """Whatever its allocations, a payment is one input at most, and its readings hold on the last
    day: what the file held of it; what it would, were its money pending allocated today, or on the
    day it was made — never before a bank return that took it back from this file —; what it did,
    were it never taken back, as far as the bank or a refund left it by then (left out where the
    money pending is no less); nothing, when it came by one of its dates and not by the other.
    Never more than the payment, nor on the day the notice came."""
    cash = _own(p.loaded())
    receipt = last - timedelta(days=before) if last >= START else None
    pending = p.pending() if shown else ()
    found = readings.uncertain(
        cash, pending, last, several_loans=False, start=START, receipt=receipt
    )
    if isinstance(found, readings.Outcome):
        assert found.detail.startswith("payment_moves_beyond_three:")
        return
    assert len(found) <= 1
    ways = list(readings.readings(cash, found))
    for way in ways:
        there = readings.in_time(way, last)
        for day in range((last - START).days + 1):  # none before our start: the replay's first day
            assert _money(there, START + timedelta(days=day)) <= p.amount
    got = {
        sum(c.amount_minor for c in readings.in_time(way, last) if c.returned_on is None)
        for way in ways
    }
    if last >= START:  # the replay holds it so too
        assert got == {_money(way, last) for way in ways}
    held = p.there(last)
    assert (
        sum(c.amount_minor for c in readings.in_time(ways[0], last) if c.returned_on is None)
        == held
    )
    may = {held}
    low, high = p.first, max(p.booking, p.value or p.booking)
    taken = 0 if p.live(FILE) else min(_taken_back(p, last), p.left(last))
    free = p.free if shown else 0
    if pending:
        back = [e.day for e in p.entries if _returned(e) and p.file[e.reverses or ""] == FILE]
        posted = len(p.entries)
        p.allocate()
        may.add(p.there(last, (posted, max([low, *(d for d in back if d > START)]))))
        assert p.there(last) in may
    if taken > free:
        may.add(max(held, taken))
    if low <= last < high and may != {0}:
        may.add(0)
    # taken back for no more than the money pending: between two readings, read when dated apart
    assert may <= got <= may | {max(held, taken)}
    assert max(got) <= p.amount
    # what a delay names, its notice's receipt apart, changes the money there on its last day
    assert len(got) > 1 or not readings.uncertain(
        cash, pending, last, several_loans=False, start=START
    )
    # one the notice's receipt reads both ways is no more money on it than the payment
    if receipt is not None:
        for way in ways:
            there = readings.in_time([c for c in way if c.date < receipt], receipt)
            assert sum(c.amount_minor for c in there if c.returned_on is None) <= p.amount


def _taken_back(p: _Payment, last: date) -> int:
    """The most the file held at once of what was taken back since the payment's last allocation
    that was not, were it there on `last`."""
    undone = {e.reverses for e in p.entries if (e.key or "").startswith("unalloc:")}
    ours = [e for e in p.entries if p.file.get(e.id) == FILE]
    kept = max((k for k, e in enumerate(ours) if e.id not in undone), default=-1)
    since = {e.id for e in ours[kept + 1 :]}
    on = {e.id for e in ours if p._made(e.id) <= last}
    return max((sum(p.minor[i] for i in held & since & on) for held in p.held), default=0)


@settings(max_examples=300, deadline=None)
@given(_payments())
def test_a_case_written_without_the_posting_order_reads_the_same(p: _Payment) -> None:
    """`ended` left out (a golden case): the allocations that ended alike were held together — the
    same, but when the file held two in turn and the days say nothing of it (all on our start, or
    two désimputations of a day)."""
    cash = sorted(p.loaded(), key=lambda c: c.order)
    held = readings.spells(cash)
    ends = [(s[0].date, s[0].returned_on, s[0].undone_on) for s in held]
    assume(all(a != b for a, b in itertools.pairwise(ends)))
    plain = readings.spells([dataclasses.replace(c, ended="") for c in cash])
    assert [[c.id for c in s] for s in plain] == [[c.id for c in s] for s in held]


# -- the outcome -----------------------------------------------------------------------------------


@st.composite
def _whole_and_split(draw: st.DrawFn) -> tuple[_Payment, _Payment]:
    """One history of a payment, each allocation made at once and made in steps."""
    booking = START + timedelta(days=draw(st.integers(-40, 20)))
    value = draw(st.none() | st.integers(-6, 6).map(lambda d: booking + timedelta(days=d)))
    amount = draw(st.sampled_from([60_000, 85_390, 92_535, 100_000, 180_000]))
    whole = _Payment(amount, booking, value)
    split = _Payment(amount, booking, value, draw(st.sampled_from([(1, 1), (3, 1), (1, 2, 1)])))
    steps = draw(_STEPS)
    whole.run(steps)
    split.run(steps)
    return whole, split


_DELAY = st.tuples(
    st.integers(-30, 20).map(lambda k: START + timedelta(days=k)),
    st.sampled_from([5, 8, 15, 30]),
    st.integers(1, 20),
    st.sampled_from([1_956_047, 2_041_437, 2_049_437]),  # #38's 853,90 € of capital unpaid, 80,00
)


def _file(p: _Payment, delay: tuple[date, int, int, int], *, pending: bool) -> Facts:
    receipt, days, after, opening = delay
    acceleration = max(receipt + timedelta(days=days + 4), START) + timedelta(days=after)
    return _facts(
        p.loaded(),
        (receipt.isoformat(), days),
        acceleration,
        opening=opening,
        pending=p.pending() if pending else (),
    )


def _with_debts(facts: Facts, *debts: tuple[str, date, int], names: Sequence[str] = ()) -> Facts:
    """The file with other debts of the debtor, each due on its day, that its payments name."""
    return dataclasses.replace(
        facts,
        items=(*facts.items, *(Item(i, "other", due) for i, due, _minor in debts)),
        deltas=(
            *facts.deltas,
            *(Delta(i, "principal", START, minor, "opening") for i, _due, minor in debts),
        ),
        cash=tuple(dataclasses.replace(c, designation=tuple(names)) for c in facts.cash),
    )


def _view(result: Replay) -> tuple[object, ...]:
    said = sorted(map(repr, (*result.statuses, *result.notes)))
    return said, result.charges, result.lines, sorted(result.balances.items())


@settings(max_examples=250, deadline=None)
@given(_whole_and_split(), _DELAY, st.booleans())
def test_a_payment_allocated_in_steps_gives_the_file_of_one_allocated_at_once(
    payments: tuple[_Payment, _Payment], delay: tuple[date, int, int, int], pending: bool
) -> None:
    whole, split = (_view(_replay(_file(p, delay, pending=pending))) for p in payments)
    assert split == whole


# two days: on one, the pack shares a payment between the two debts, each part to the cent
_DUES = st.permutations([date(2025, 8, 1), date(2025, 8, 25), date(2025, 9, 18)])
_MINOR = st.sampled_from([20_000, 30_000, 50_000, 60_000])
_NAMES = st.sampled_from([(), ("A",), ("B",), ("A", "B"), (ITEM,)])


@settings(max_examples=250, deadline=None)
@given(
    _whole_and_split(),
    _DELAY,
    st.booleans(),
    st.tuples(_DUES, _MINOR, _MINOR, _NAMES),
    st.none() | st.tuples(st.integers(-25, 30), st.sampled_from([30_000, 60_000, 92_535]), _NAMES),
)
def test_a_payment_allocated_in_steps_beside_other_debts_too(
    payments: tuple[_Payment, _Payment],
    delay: tuple[date, int, int, int],
    pending: bool,
    others: tuple[list[date], int, int, tuple[str, ...]],
    beside: tuple[int, int, tuple[str, ...]] | None,
) -> None:
    """Two other debts of the file, the payment naming any, another payment beside it or not: the
    orders of the debts are read for the payment, whatever its allocations."""
    due, a, b, names = others
    views = []
    for p in payments:
        file = _file(p, delay, pending=pending)
        facts = _with_debts(file, ("A", due[0], a), ("B", due[1], b), names=names)
        if beside is not None:
            q = _Payment(beside[1], START + timedelta(days=beside[0]), name="Q")
            q.then(40)
            q.allocate()
            (paid,) = q.loaded()
            paid = dataclasses.replace(paid, designation=beside[2])
            facts = dataclasses.replace(facts, cash=(*facts.cash, paid))
        views.append(_view(_replay(facts)))
    assert views[0] == views[1]


@settings(max_examples=250, deadline=None)
@given(_payments(100_000), _DELAY, st.booleans())
def test_an_outcome_stated_holds_whichever_way_the_money_pending_goes(
    p: _Payment, delay: tuple[date, int, int, int], here: bool
) -> None:
    """Brief B3: every way the money pending may go was read. Allocated here, what is left of a
    payment the bank took back is dated its return's day at the earliest, on this file or another,
    never beside what stood. On the other file, or refunded, what this one held is read as before:
    never at the amount pending alone."""
    before = _outcome(_replay(_file(p, delay, pending=True)))
    p.allocate(FILE if here else OTHER)
    if ":" not in before:  # not undetermined
        assert _outcome(_replay(_file(p, delay, pending=True))) == before


@settings(max_examples=300, deadline=None)
@given(
    st.tuples(st.integers(-25, 20), st.none() | st.integers(-9, 9)),
    st.sampled_from([60_000, 100_000, 180_000, 185_390]),
    st.lists(_STEP.filter(lambda x: FILE not in x), max_size=4),
    _DELAY,
    st.none() | st.tuples(st.integers(-10, 30), st.sampled_from([30_000, 92_535, 200_000])),
)
def test_a_payment_taken_back_is_read_as_what_was_left_of_it_or_as_nothing(
    dates: tuple[int, int | None],
    amount: int,
    since: list[tuple[str, Any, int]],
    delay: tuple[date, int, int, int],
    beside: tuple[int, int] | None,
) -> None:
    """Taken back (« désimputé »), then moved to another file, refunded or returned by the bank in
    any part: the outcome is stated only when it is that of the file without the payment, and that
    of the file with what was left of it on the last day, allocated and never taken back — read at
    both its dates as any payment is. Both the same and nothing pending, it is stated, but where
    the notice found more of it than what was left."""
    receipt, days, *_rest = delay
    booking = START + timedelta(days=dates[0])
    value = None if dates[1] is None else booking + timedelta(days=dates[1])
    p = _Payment(amount, booking, value)
    p.allocate()
    p.take_back()
    p.run(since)
    last = receipt + timedelta(days=days)  # the nominal one: a closed day moves it by 4 at most
    kept = p.left(last)
    assume(kept == p.left(last + timedelta(days=4)))
    q = _Payment(beside[1], START + timedelta(days=beside[0]), name="Q") if beside else None
    if q is not None:
        q.then(40)
        q.allocate()
    stands = _Payment(max(kept, 1), booking, value)  # 0,01 € for nothing: never what decides
    stands.allocate()

    def outcome(*payments: _Payment) -> str:
        cash = [c for x in (*payments, *([q] if q else [])) for c in x.loaded()]
        file = _file(p, delay, pending=p in payments)
        return _outcome(_replay(dataclasses.replace(file, cash=tuple(cash))))

    read, both = outcome(p), {outcome(), outcome(stands)}
    if ":" not in read:
        assert both == {read}
    elif len(both) == 1 and p.free == 0 and ":" not in min(both):
        assert p.first < receipt and p.left(receipt) > kept


SELLER = "before_servicing_start:2025-07-25,nothing_due:2025-07-10:2025-07-10:paid_or_unpaid"


@pytest.mark.parametrize("parts", [(9122,), (5000, 4122), (1, 9121), (3000, 3000, 3122)])
def test_a_payment_returned_since_a_delay_ended_before_our_start_is_there_whole(
    parts: tuple[int, ...],
) -> None:
    """Notice received on 2025-07-10 with 15 days, to 2025-07-25; #37's capital unpaid at our start:
    20 495,95 - 19 560,47 - #38's 853,90 = 81,58 €. The 91,22 € of 2025-07-15, returned on
    2025-10-10, paid them, or the seller's undated payments did: undetermined, in one allocation or
    several. On a7d9588 the first of several alone was read: counted, 22 000,67 €."""
    p = _Payment(9122, date(2025, 7, 15), shares=parts)
    p.allocate()
    p.bank_return(date(2025, 10, 10), 9122)
    assert [c.amount_minor for c in p.loaded()] == list(parts)
    result = _replay(_facts(p.loaded(), ("2025-07-10", 15), date(2025, 9, 1), opening=2_049_595))
    assert _outcome(result) == SELLER
    assert result.totals()["total"] == 2_049_595


@pytest.mark.parametrize("shares", [(1,), (1, 1)])
def test_the_money_there_at_the_receipt_is_the_whole_payment(shares: tuple[int, ...]) -> None:
    """853,90 € of 2025-08-12, before our start and the notice received on 2025-08-14 with 12 days,
    returned on 2025-09-20; another 853,90 € on 2025-08-22, by the last day (2025-08-26): #38 was
    paid when the notice came, nothing was due. On a7d9588 the payment in two allocations was half
    there, and the arrears said paid in the delay."""
    p = _Payment(85_390, date(2025, 8, 12), shares=shares)
    p.allocate()
    p.bank_return(date(2025, 9, 20), 85_390)
    q = _Payment(85_390, date(2025, 8, 22), name="Q")
    q.allocate()
    facts = _facts((*p.loaded(), *q.loaded()), ("2025-08-14", 12), date(2025, 9, 1))
    assert _outcome(_replay(facts)) == "acceleration_nothing_due"


# -- one payment, one input ------------------------------------------------------------------------

LAST = date(2025, 9, 23)


def _inputs(*payments: _Payment, last: date = LAST) -> list[str] | str:
    """What a delay ending on `last` reads both ways, by token."""
    cash = _own([c for p in payments for c in p.loaded()])
    pending = [x for p in payments for x in p.pending()]
    found = readings.uncertain(cash, pending, last, several_loans=False, start=START)
    return found.detail if isinstance(found, readings.Outcome) else [u.token for u in found]


def _straddling(name: str = "P", shares: tuple[int, ...] = (1, 1)) -> _Payment:
    """960,00 € booked on 2025-09-25, valued 2025-09-22, on each side of the last day."""
    return _Payment(96_000, date(2025, 9, 25), date(2025, 9, 22), shares, name=name)


def test_a_payment_split_on_each_side_of_the_last_day_is_named_once() -> None:
    p = _straddling()
    p.allocate()
    assert _inputs(p) == ["payment_date:2025-09-25:2025-09-22"]
    # a part waits: the same payment, both at the earlier date, or both at the later
    p = _straddling()
    p.allocate(amount=50_000)
    assert _inputs(p) == ["payment_date:2025-09-25:2025-09-22"]
    cash = _own(p.loaded())
    found = readings.uncertain(cash, p.pending(), LAST, several_loans=False, start=START)
    assert isinstance(found, list)
    assert [
        sorted({(c.date.isoformat(), c.id.partition(":")[0][:7]) for c in way})
        for way in readings.readings(cash, found)
    ] == [
        [("2025-09-22", "P00"), ("2025-09-22", "P01")],
        [("2025-09-25", "P00"), ("2025-09-25", "P01")],
        [("2025-09-22", "P00"), ("2025-09-22", "P01"), ("2025-09-22", "pending")],
        [("2025-09-25", "P00"), ("2025-09-25", "P01"), ("2025-09-25", "pending")],
    ]
    # returned in part since, what is left pending: the payment as it stood
    p = _straddling()
    p.allocate()
    p.bank_return(date(2025, 10, 10), 1_000)
    assert _inputs(p) == ["payment_date:2025-09-25:2025-09-22"]
    p.allocate()
    assert _inputs(p) == ["payment_date:2025-09-25:2025-09-22"]


def test_a_payment_taken_back_in_turn_paid_the_most_it_held_at_once_or_nothing() -> None:
    """500,00 € in 300,00 and 200,00 €, taken back; 300,00 € of them allocated again, taken back
    too; nothing pending since (refunded): they paid 500,00 € or nothing, never 300,00 or 800,00."""
    p = _Payment(50_000, date(2025, 9, 20), shares=(3, 2))
    p.allocate()
    p.take_back()
    p.allocate(amount=30_000)
    p.take_back()
    cash = _own(p.loaded())
    found = readings.uncertain(cash, (), LAST, several_loans=False, start=START)
    assert isinstance(found, list)
    assert [u.token for u in found] == ["payment_taken_back:2025-09-20"]
    assert [_money(way, LAST) for way in readings.readings(cash, found)] == [0, 50_000]


def test_a_payment_not_there_on_the_last_day_at_either_date_is_not_named() -> None:
    """Booked on 2025-09-20, valued on 2025-09-26: returned whole by the last day; or, on another
    file first, 10,00 € returned the day after it, and the rest allocated here since."""
    dates = date(2025, 9, 20), date(2025, 9, 26)
    for day in (date(2025, 9, 22), LAST):
        p = _Payment(96_000, *dates, (1, 1))
        p.allocate()
        p.bank_return(day, 96_000)
        assert _inputs(p) == []
    p = _Payment(96_000, *dates)
    p.allocate(OTHER)
    p.bank_return(date(2025, 9, 24), 1_000)
    p.allocate()
    assert [c.date for c in p.loaded()] == [date(2025, 9, 24)]
    assert _inputs(p) == []


def test_a_payment_split_and_taken_back_is_named_once() -> None:
    p = _Payment(96_000, date(2025, 9, 20), shares=(1, 1))
    p.allocate()
    p.take_back()
    assert _inputs(p) == ["payment_taken_back:2025-09-20"]
    p.allocate(amount=40_000)
    p.take_back()
    assert _inputs(p) == ["payment_taken_back:2025-09-20"]
    p.allocate()
    assert _inputs(p) == []


def test_the_payments_read_are_named_in_the_order_they_came() -> None:
    """By day, then as posted, whatever their ids: what decides is said the same way every night."""
    early = _Payment(40_000, date(2025, 9, 19), name="Z")
    first = _Payment(40_000, date(2025, 9, 25), date(2025, 9, 22), name="Y")
    second = _Payment(40_000, date(2025, 9, 26), date(2025, 9, 22), name="X")
    second.then(1)
    for p in (early, first, second):
        p.allocate()
    early.take_back()
    assert _inputs(second, first, early) == [
        "payment_taken_back:2025-09-19",
        "payment_date:2025-09-25:2025-09-22",
        "payment_date:2025-09-26:2025-09-22",
    ]
    # each is read alone: the others stay as the file holds them
    cash = _own([*second.loaded(), *first.loaded(), *early.loaded()])
    found = readings.uncertain(cash, (), LAST, several_loans=False, start=START)
    assert isinstance(found, list)
    for u in found:
        others = [c for c in cash if c.payment_id != u.payment]
        for way in u.variants(cash):
            assert [c for c in way if c.payment_id != u.payment] == others


def test_the_bound_counts_payments_whatever_their_allocations() -> None:
    """Two payments with the same dates are two; three payments in two or three allocations are
    three, read; four are not: `payments_beyond_three:4`. The rest pending of each is no payment
    more."""

    def many(n: int) -> list[_Payment]:
        out = []
        for k in range(n):
            p = _straddling(f"P{k}", (1,) * (k + 1))
            p.allocate(amount=90_000)
            assert p.pending()
            out.append(p)
        return out

    assert _inputs(*many(2)) == ["payment_date:2025-09-25:2025-09-22"] * 2
    assert _inputs(*many(3)) == ["payment_date:2025-09-25:2025-09-22"] * 3
    assert _inputs(*many(4)) == "payments_beyond_three:4"


def test_what_the_bank_left_inside_the_delay_is_read_at_the_payment_s_later_date_too() -> None:
    """960,00 € booked on 2025-09-22, valued on 2025-09-24, after the last day; the bank took back
    10,00 € on 2025-09-23, the 950,00 € left allocated again that day: credited on 2025-09-24
    (OQ-62), they were not there on the last day either."""
    p = _Payment(96_000, date(2025, 9, 22), date(2025, 9, 24))
    p.allocate()
    p.bank_return(date(2025, 9, 23), 1_000)
    p.allocate()
    facts = _facts(p.loaded(), ("2025-09-15", 8), date(2025, 9, 30), opening=1_956_047)
    assert _outcome(_replay(facts)) == "payment_date:2025-09-22:2025-09-24"


def test_moves_are_counted_by_payment() -> None:
    """A payment in two allocations taken back at once was moved once — and not at all until it is
    allocated again: four allocations taken back in two moves are read."""
    p = _Payment(96_000, date(2025, 9, 20), shares=(1, 1))
    for n in range(2):
        p.allocate()
        p.take_back()
        p.then(1)
        assert len(readings.moved(readings.moves(p.loaded())["P"], date(2025, 9, 23))) == n
    facts = _facts(p.loaded(), ("2025-09-15", 8), date(2025, 9, 30), opening=1_956_047)
    notes = [n.detail for n in _replay(facts).notes if n.code == "payment_moved"]
    assert notes == ["2025-09-01"]
    p.allocate()
    facts = dataclasses.replace(facts, cash=p.loaded())
    result = _replay(facts)
    assert _outcome(result) == "acceleration_regularised"
    assert [n.detail for n in result.notes if n.code == "payment_moved"] == [
        "2025-09-01,2025-09-02"
    ]


def test_the_rest_of_a_payment_returned_after_the_delay_decides_nothing() -> None:
    """500,00 € of 2025-09-20, 10,00 € returned on 2025-10-10, 490,00 € pending: they are no note of
    the loan's undetermined acceleration (another payment decides it), and no « paiement non
    imputé » the delay waits for in a file of several loans. Returned by the last day, the rest is
    money pending, allocated on the return's day at the earliest."""

    def rest(day: date) -> _Payment:
        p = _Payment(50_000, date(2025, 9, 20))
        p.allocate()
        p.bank_return(day, 1_000)
        return p

    other = _straddling("Q", (1,))
    other.allocate()
    for day, items in ((date(2025, 10, 10), {None}), (LAST, {ITEM})):
        p = rest(day)
        cash = (*p.loaded(), *other.loaded())
        facts = _facts(cash, ("2025-09-15", 8), date(2025, 9, 30), opening=1_956_047)
        result = _replay(dataclasses.replace(facts, pending=p.pending()))
        assert "payment_date:2025-09-25:2025-09-22" in _outcome(result)
        assert {n.item_id for n in result.notes if n.code == "payment_pending"} == items
    late, soon = rest(date(2025, 10, 10)), rest(LAST)
    for p, read in ((late, []), (soon, "several_loans_pending")):
        found = readings.uncertain(
            _own(p.loaded()), p.pending(), LAST, several_loans=True, start=START
        )
        assert (found.detail if isinstance(found, readings.Outcome) else found) == read
    assert [
        on
        for p in (late, soon)
        for _p, on in readings.pending_by(_own(p.loaded()), p.pending(), date(2025, 12, 1), START)
    ] == [((date(2025, 10, 10),),), ((LAST,),)]


def test_a_rest_larger_than_what_the_file_held_is_read_both_ways() -> None:
    """1 000,00 € booked on 2025-08-01, before our start: 600,00 € on the file, 400,00 € on another
    of the debtor's; the bank took back 100,00 € before our start too, 900,00 € are pending: 600,00
    were there on 2025-08-10, or 900,00 once allocated — never 1 500,00."""
    p = _Payment(100_000, date(2025, 8, 1))
    p.allocate(amount=60_000)
    p.allocate(OTHER)
    p.bank_return(date(2025, 8, 5), 10_000)
    cash, day = _own(p.loaded()), date(2025, 8, 10)
    found = readings.uncertain(cash, p.pending(), day, several_loans=False, start=START)
    assert isinstance(found, list)
    assert [u.token for u in found] == ["payment_pending:2025-08-01:matched"]
    assert [
        sum(c.amount_minor for c in readings.in_time(way, day))
        for way in readings.readings(cash, found)
    ] == [60_000, 90_000]


@pytest.mark.parametrize(
    ("ours", "reads", "decides"),
    [(9122, SELLER, None), (5000, f"payment_pending:2025-07-15:matched,{SELLER}", ITEM)],
)
def test_a_return_dated_our_start_does_not_move_the_rest_to_it(
    ours: int, reads: str, decides: str | None
) -> None:
    """The same 81,58 €, claimed to 2025-07-25. The bank took back 10,00 € on 2025-07-20, dated our
    start by the ledger, of 91,22 € of 2025-07-15, all on the file: there whole, what is pending is
    of them. Of 200,00 €, 50,00 € only on the file: the 190,00 € pending may have paid them on
    2025-07-15, never from our start on alone."""
    p = _Payment(9122 if ours == 9122 else 20_000, date(2025, 7, 15))
    p.allocate(amount=ours)
    if p.free:
        p.allocate(OTHER)
    p.bank_return(date(2025, 7, 20), 1_000)
    assert [c.returned_on for c in p.loaded()] == [START]
    facts = _facts(p.loaded(), ("2025-07-10", 15), date(2025, 9, 1), opening=2_049_595)
    result = _replay(dataclasses.replace(facts, pending=p.pending()))
    assert _outcome(result) == reads
    assert {n.item_id for n in result.notes if n.code == "payment_pending"} == {decides}


@pytest.mark.parametrize("back", [40_000, 50_000])
def test_a_rest_no_larger_than_what_the_file_held_is_no_input(back: int) -> None:
    """The same 600,00 and 400,00 €, the bank taking back 400,00 or 500,00 €: the 600,00 or 500,00 €
    left are of the 600,00 € there on 2025-08-10, pending, or taken back (« désimputé ») once
    allocated again: nothing to read both ways, nothing to name."""
    p = _Payment(100_000, date(2025, 8, 1))
    p.allocate(amount=60_000)
    p.allocate(OTHER)
    p.bank_return(date(2025, 8, 5), back)
    day = date(2025, 8, 10)
    assert p.free == 100_000 - back
    assert _inputs(p, last=day) == []
    p.allocate()
    p.take_back()
    assert _inputs(p, last=day) == []
    cash = _own(p.loaded())
    assert readings.uncertain(cash, (), day, several_loans=False, start=START) == []


def test_what_two_bank_returns_left_is_read_from_the_last_one() -> None:
    """960,00 € of 2025-09-20, 300,00 € on the file and 660,00 € on another; the bank took back
    10,00 € on 2025-09-22, 300,00 € were allocated again, then 10,00 € on 2025-09-25, after the last
    day: the 940,00 € pending would be allocated on 2025-09-25 at the earliest, after the delay."""
    p = _Payment(96_000, date(2025, 9, 20))
    p.allocate(amount=30_000)
    p.allocate(OTHER)
    p.bank_return(date(2025, 9, 22), 1_000)
    assert _inputs(p) == ["payment_pending:2025-09-20:matched"]
    p.allocate(amount=30_000)
    p.allocate(OTHER)
    p.bank_return(date(2025, 9, 25), 1_000)
    assert p.free == 94_000
    assert _inputs(p) == []


@pytest.mark.parametrize("shares", [(1,), (1, 1)])
def test_what_was_taken_back_is_read_whatever_less_of_it_is_pending(
    shares: tuple[int, ...],
) -> None:
    """1 000,00 € of 2025-09-20 taken back (« désimputés »), 750,00 € put on another file since:
    there, they paid #39's 925,35 €; the 250,00 € pending never do. Both are read, and the outcome
    is what it is once the 250,00 € are refunded. The same where the bank returned 550,00 € since.
    All of it pending, it is read once, as money pending."""
    for step in ("put elsewhere", "returned", "none"):
        p = _Payment(100_000, date(2025, 9, 20), shares=shares)
        p.allocate()
        p.take_back()
        if step == "put elsewhere":
            p.allocate(OTHER, 75_000)
        if step == "returned":
            p.bank_return(date(2025, 10, 10), 55_000)
        free = {"put elsewhere": 25_000, "returned": 45_000, "none": 100_000}[step]
        assert p.free == free
        facts = _facts(p.loaded(), ("2025-09-15", 8), date(2025, 9, 30), opening=1_956_047)
        for pending in (p.pending(), ()):
            result = _replay(dataclasses.replace(facts, pending=pending))
            assert _outcome(result) == "payment_taken_back:2025-09-20"
            assert result.totals()["total"] == 1_962_893
        cash = _own(p.loaded())
        found = readings.uncertain(cash, p.pending(), LAST, several_loans=False, start=START)
        assert isinstance(found, list)
        read = [_money(way, LAST) for way in readings.readings(cash, found)]
        assert read == [0, *([] if free == 100_000 else [100_000]), free]


#: 1 853,90 € valued on 2025-09-08, booked on 2025-09-16; #38's 853,90 € unpaid at our start, #39's
#: 925,35 € due on 2025-09-10.
_AROUND = date(2025, 9, 16), date(2025, 9, 8)


@pytest.mark.parametrize(
    ("since", "read"),
    [
        ("pending", [0, 0]),
        ("elsewhere", []),
        ("all but 53,90 elsewhere", [5_390, 5_390]),
        ("refunded after the last day", []),
    ],
)
def test_what_was_taken_back_is_read_at_both_dates_around_the_receipt(
    since: str, read: list[int]
) -> None:
    """The notice received on 2025-09-12, between the payment's two dates, 8 days, to 2025-09-22. On
    2025-09-08 the money pays #38 alone, #39 not due yet; on 2025-09-16 it pays both. Allocated,
    it is read at both; taken back, wherever it is since, too: undetermined, 20 414,37 + 68,46 =
    20 482,83 €. On bfedb70, put on another file, wholly or for 1 800,00 €: counted, 21 873,42 €,
    1 024,14 € of indemnity claimed."""
    p = _Payment(185_390, *_AROUND)
    p.allocate()
    p.take_back()
    if since == "elsewhere":
        p.allocate(OTHER)
    elif since.startswith("all but"):
        p.allocate(OTHER, 180_000)
    elif since.startswith("refunded"):
        p.refund(date(2025, 9, 23), 185_390)
    facts = _facts(p.loaded(), ("2025-09-12", 8), date(2025, 9, 30), opening=2_041_437)
    result = _replay(dataclasses.replace(facts, pending=p.pending()))
    assert _outcome(result) == "payment_taken_back:2025-09-08"
    assert result.totals()["total"] == 2_048_283
    cash = _own(p.loaded())
    found = readings.uncertain(
        cash,
        p.pending(),
        date(2025, 9, 22),
        several_loans=False,
        start=START,
        receipt=date(2025, 9, 12),
    )
    assert isinstance(found, list)
    ways = [
        [(c.date, c.amount_minor) for c in way if c.undone_on is None]
        for way in readings.readings(cash, found)
    ]
    low, high = _AROUND[::-1]
    whole = [[(low, 185_390)], [(high, 185_390)]]
    rest = [[(d, m)] for d, m in zip((low, high), read, strict=False) if m]
    assert ways == [[], *whole, *rest]


def test_the_later_date_of_what_was_taken_back_is_read_around_the_receipt_alone() -> None:
    """The same money, on another file since. Received on 2025-09-16, the later date: read at both,
    the money of that day came with the notice, not before it. On 2025-09-17, both dates before it,
    or on 2025-09-08, neither: at the earlier alone, as a payment allocated is."""
    for received, days in ((16, [8, 16]), (17, [8]), (9, [8, 16]), (8, [8])):
        p = _Payment(185_390, *_AROUND)
        p.allocate()
        p.take_back()
        p.allocate(OTHER)
        cash, receipt = _own(p.loaded()), date(2025, 9, received)
        found = readings.uncertain(
            cash, (), date(2025, 9, 25), several_loans=False, start=START, receipt=receipt
        )
        assert isinstance(found, list)
        ways = list(readings.readings(cash, found))
        assert [c.date.day for way in ways for c in way if c.undone_on is None] == days, received
    # there on the last day itself; after it, it was never there: one reading less
    for last, ways_read in ((16, 3), (15, 2)):
        found = readings.uncertain(
            cash,
            (),
            date(2025, 9, last),
            several_loans=False,
            start=START,
            receipt=date(2025, 9, 9),
        )
        assert isinstance(found, list)
        assert len(list(readings.readings(cash, found))) == ways_read, last


def test_what_was_taken_back_is_not_there_once_the_bank_took_it_back() -> None:
    """1 000,00 € of 2025-09-16, inside a delay to 2025-09-23, taken back (« désimputés »); then the
    bank took back a part of them, or a part was refunded, allocated nowhere: on the last day, what
    was left of them paid #39's 925,35 €, or did not. 450,00 € or nothing left: counted, as once
    allocated again, 20 961,50 € — on bfedb70 the 1 000,00 € were read, 19 628,93 €."""
    taken = "payment_taken_back:2025-09-16"
    for how in ("bank_return", "refund"):
        for day, gone, says in (
            (18, 55_000, "counted"),
            (18, 100_000, "counted"),
            (23, 55_000, "counted"),
            (24, 55_000, taken),
            (18, 5_000, taken),
            (18, 7_465, taken),  # 925,35 € left
            (18, 7_466, "counted"),
        ):
            p = _Payment(100_000, date(2025, 9, 16))
            p.allocate()
            p.take_back()
            getattr(p, how)(date(2025, 9, day), gone)
            facts = _facts(p.loaded(), ("2025-09-15", 8), date(2025, 9, 30), opening=1_956_047)
            total = 2_096_150 if says == "counted" else 1_962_893
            for pending in (p.pending(), ()):  # there, or put on another file since
                result = _replay(dataclasses.replace(facts, pending=pending))
                assert (_outcome(result), result.totals()["total"]) == (says, total), (how, day)
            if day < 24:  # allocated again: what is left of it, on its own day
                p.allocate()
                said = "acceleration_regularised" if says == taken else says
                assert _outcome(_replay(dataclasses.replace(facts, cash=p.loaded()))) == said


def test_what_the_bank_left_is_read_at_the_later_date_too() -> None:
    """1 853,90 € valued on 2025-09-08 and booked on 2025-09-16, on each side of the receipt, taken
    back, 1 000,00 € of them returned by the bank on 2025-09-18: 853,90 € were left on the last day,
    2025-09-22, at either date. They pay #38 alone, never #39 too: counted, 20 482,83 + 1 024,14 +
    366,45 = 21 873,42 €. 74,65 € returned leave the 1 779,25 € of both: undetermined."""
    for gone, says, total in (
        (100_000, "counted", 2_187_342),
        (7_466, "counted", 2_187_342),
        (7_465, "payment_taken_back:2025-09-08", 2_048_283),
    ):
        p = _Payment(185_390, *_AROUND)
        p.allocate()
        p.take_back()
        p.bank_return(date(2025, 9, 18), gone)
        facts = _facts(p.loaded(), ("2025-09-12", 8), date(2025, 9, 30), opening=2_041_437)
        for pending in (p.pending(), ()):
            result = _replay(dataclasses.replace(facts, pending=pending))
            assert (_outcome(result), result.totals()["total"]) == (says, total), gone


def test_what_was_left_of_a_payment_taken_back_is_read_step_by_step() -> None:
    """1 000,00 € of 2025-09-10, 100,00 € refunded on 2025-09-12, 50,00 € returned on 2025-09-20 and
    50,00 € on 2025-09-26; two allocations, of 600,00 and 400,00 €, taken back. Each day reads what
    was left of them by then — with the notice of 2025-09-15, what it found too, until the bank took
    it back —; and a payment taken back within what is left, as its own allocations."""
    p = _Payment(100_000, date(2025, 9, 10), shares=(3, 2))
    p.allocate()
    p.take_back()
    p.refund(date(2025, 9, 12), 10_000)
    p.bank_return(date(2025, 9, 20), 5_000)
    p.bank_return(date(2025, 9, 26), 5_000)
    p.allocate(OTHER)
    cash = _own(p.loaded())
    assert [c.left for c in cash] == [
        ((date(2025, 9, 12), 90_000), (date(2025, 9, 20), 85_000), (date(2025, 9, 26), 80_000))
    ] * 2

    def ways(last: int, receipt: date | None = None) -> list[list[tuple[int, int, int]]]:
        end = date(2025, 9, last)
        found = readings.uncertain(cash, (), end, several_loans=False, start=START, receipt=receipt)
        assert isinstance(found, list)
        return [
            [
                (c.amount_minor, c.date.day, c.returned_on.day if c.returned_on else 0)
                for c in readings.in_time(way, end)
                if c.undone_on is None
            ]
            for way in readings.readings(cash, found)
        ]

    assert ways(11) == [[], [(60_000, 10, 0), (40_000, 10, 0)]]
    assert ways(12) == ways(19) == [[], [(90_000, 10, 0)]]
    assert ways(20) == ways(25) == [[], [(85_000, 10, 0)]]
    assert ways(27) == [[], [(80_000, 10, 0)]]
    came = date(2025, 9, 15)
    assert ways(19, came) == [[], [(90_000, 10, 0)]]
    assert ways(25, came) == [[], [(85_000, 10, 0), (5_000, 10, 20)]]
    assert ways(27, came) == [[], [(80_000, 10, 0), (10_000, 10, 20)]]
    assert ways(27, date(2025, 9, 20)) == [[], [(80_000, 10, 0), (5_000, 10, 26)]]
    assert ways(27, date(2025, 9, 10)) == [[], [(80_000, 10, 0)]]
    # 600,00 € of them on this file: all of it there as long as the bank left as much
    q = _Payment(100_000, date(2025, 9, 10))
    q.allocate(amount=60_000)
    q.take_back()
    q.bank_return(date(2025, 9, 20), 10_000)
    q.bank_return(date(2025, 9, 26), 45_000)
    cash = _own(q.loaded())
    assert ways(25, came) == [[], [(60_000, 10, 0)]]
    assert ways(27, came) == [[], [(45_000, 10, 0), (15_000, 10, 26)]]


def test_what_the_notice_found_of_a_payment_taken_back_gives_its_reason() -> None:
    """1 000,00 € of 2025-09-12, taken back; the bank took back 550,00 € on 2025-09-18, inside the
    delay opened on 2025-09-15; 925,35 € of 2025-09-20 pay #39. Had they stood, nothing was due when
    the notice came; without them, #39 was paid in its delay: neither is said alone. Taken back by
    the bank on 2025-09-15, the day it came, or before it: the 450,00 € left did not pay #39.
    Without the 925,35 €, the 450,00 € left on the last day never do: counted, 20 961,50 €."""
    q = _Payment(92_535, date(2025, 9, 20), name="Q")
    q.allocate()
    for day, says in (
        (18, "payment_taken_back:2025-09-12,nothing_due:2025-09-15:2025-09-15:paid"),
        (15, "acceleration_regularised"),
        (13, "acceleration_regularised"),
    ):
        p = _Payment(100_000, date(2025, 9, 12))
        p.allocate()
        p.take_back()
        p.bank_return(date(2025, 9, day), 55_000)
        cash = (*p.loaded(), *q.loaded())
        facts = _facts(cash, ("2025-09-15", 8), date(2025, 9, 30), opening=1_956_047)
        assert _outcome(_replay(dataclasses.replace(facts, pending=p.pending()))) == says
        alone = _replay(dataclasses.replace(facts, cash=p.loaded(), pending=p.pending()))
        assert (_outcome(alone), alone.totals()["total"]) == ("counted", 2_096_150), day


def test_what_the_bank_left_of_a_payment_taken_back_costs_no_reading_more() -> None:
    """1 200,00 € of 2025-09-16 taken back, 300,00 € returned by the bank on 2025-09-18, 900,00 €
    pending: one money, read once, beside 600,00 € on each side of the last day, half of them
    pending. On bfedb70 the 1 200,00 € were a third reading of it: `readings_beyond_budget:12`."""
    p = _Payment(120_000, date(2025, 9, 16))
    p.allocate()
    p.take_back()
    p.bank_return(date(2025, 9, 18), 30_000)
    q = _Payment(60_000, date(2025, 9, 25), date(2025, 9, 22), name="Q")
    q.allocate(amount=30_000)
    cash, pending = (*p.loaded(), *q.loaded()), (*p.pending(), *q.pending())
    found = readings.uncertain(_own(cash), pending, LAST, several_loans=False, start=START)
    assert isinstance(found, list)
    assert len(list(readings.readings(_own(cash), found))) == 8
    facts = _facts(cash, ("2025-09-15", 8), date(2025, 9, 30), opening=1_956_047)
    assert _outcome(_replay(dataclasses.replace(facts, pending=pending))) == (
        "payment_taken_back:2025-09-16,payment_date:2025-09-25:2025-09-22"
    )


def test_what_was_left_of_a_payment_is_read_for_one_taken_back_alone() -> None:
    """The loader's read, one more query only where the file holds a payment taken back."""

    def reads(p: _Payment) -> list[str]:
        ours = {e.id: e for e in p.entries}
        conn = _Conn([("P", p.booking, None, None)], [("P", date(2025, 9, 18), 45_000)])
        batch = engine_db._Batch(conn, [FILE], date(2030, 1, 1))  # type: ignore[arg-type]
        (cash,) = batch._ledger({FILE: ours}, {FILE: START})[0][FILE]
        assert cash.left == (((date(2025, 9, 18), 45_000),) if cash.undone_on else ())
        return [q for q in conn.read if "cash_out" in q]

    p = _Payment(100_000, date(2025, 9, 16))
    p.allocate()
    assert reads(p) == []
    p.take_back()
    assert len(reads(p)) == 1
    p.allocate()  # stands again: what was left is the taken back one's alone
    conn = _Conn([("P", p.booking, None, None)], [("P", date(2025, 9, 18), 45_000)])
    batch = engine_db._Batch(conn, [FILE], date(2030, 1, 1))  # type: ignore[arg-type]
    cash = batch._ledger({FILE: {e.id: e for e in p.entries}}, {FILE: START})[0][FILE]
    assert [(c.undone_on is not None, len(c.left)) for c in cash] == [(True, 1), (False, 0)]


def test_what_was_taken_back_is_read_at_its_own_date_too() -> None:
    """500,00 € of 2025-09-20 taken back, 990,00 € pending, allocated on 2025-09-20 or, the bank
    having returned 10,00 € on another file, on 2025-09-25: read once. Allocated a day before the
    payment's own dates (a case written by hand), they are no reading of the money pending."""
    p = PendingMoney("P", "matched", 99_000, date(2025, 9, 20), None, date(2025, 9, 25))
    one = CashEvent("a", date(2025, 9, 20), 50_000, order="1", payment_id="P")
    one = dataclasses.replace(one, undone_on=date(2025, 9, 21), returned_on=one.date)
    for day, undone in ((one.date, []), (one.date - DAY, ["a"])):
        cash = [dataclasses.replace(one, date=day, returned_on=day)]
        found = readings.uncertain(cash, [p], LAST, several_loans=False, start=START)
        assert isinstance(found, list)
        assert [([c.id for c in u.undone], u.on) for u in found] == [
            (undone, ((date(2025, 9, 20), date(2025, 9, 25)),))
        ]


def test_the_later_date_is_read_with_what_was_taken_back() -> None:
    """960,00 € booked on 2025-09-25, valued on 2025-09-22, 600,00 € of them here, taken back, all
    but 100,00 € elsewhere since: what was taken back and what is pending, each at both dates, never
    together."""
    p = _straddling(shares=(1,))
    p.allocate(amount=60_000)
    p.take_back()
    p.allocate(OTHER, 86_000)
    assert p.free == 10_000
    cash = _own(p.loaded())
    found = readings.uncertain(cash, p.pending(), LAST, several_loans=False, start=START)
    assert isinstance(found, list)
    ways = list(readings.readings(cash, found))
    for day in (LAST, date(2025, 9, 25)):
        assert {_money(way, day) for way in ways} == {0, 10_000, 60_000}


def test_the_dates_of_a_payment_the_notice_found_are_read_with_what_it_left() -> None:
    """1 000,00 € valued before the notice's receipt on 2025-09-10 and booked after it, returned
    for 100,00 € on 2025-09-20, the rest allocated again, taken back, then all but 300,00 € put
    elsewhere: the notice found 1 000,00 € or nothing, and on the last day there are nothing,
    900,00 € or the 300,00 € pending, never both. What was allocated again after the return is never
    read before it, though the payment's later date is: the payment would count twice."""
    p = _Payment(100_000, date(2025, 9, 18), date(2025, 9, 8))
    p.allocate()
    p.bank_return(date(2025, 9, 20), 10_000)
    p.allocate()
    p.take_back()
    p.allocate(OTHER, 60_000)
    cash, receipt = _own(p.loaded()), date(2025, 9, 10)
    found = readings.uncertain(
        cash, p.pending(), LAST, several_loans=False, start=START, receipt=receipt
    )
    assert isinstance(found, list)
    assert [u.token for u in found] == ["payment_date:2025-09-18:2025-09-08"]
    assert sorted(
        (_money(way, receipt), _money(way, LAST)) for way in readings.readings(cash, found)
    ) == [(early, there) for early in (0, 100_000) for there in (0, 30_000, 90_000)]
    assert {_money(way, date(2025, 9, 19)) for way in readings.readings(cash, found)} == {100_000}


def test_what_was_left_no_more_than_the_money_there_is_read_once() -> None:
    """1 000,00 € of 2025-07-31, before our start: 850,00 € allocated, 100,00 € returned on
    2025-08-05, the 900,00 € left allocated again and taken back, 100,00 € more returned on
    2025-08-08. The ledger dates the first return on our start: on 2025-08-10 the file still holds
    the 850,00 €, and the 800,00 € left are of them. On 2025-08-07, 900,00 € were left: read."""
    p = _Payment(100_000, date(2025, 7, 31))
    p.allocate(amount=85_000)
    p.bank_return(date(2025, 8, 5), 10_000)
    p.allocate()
    p.take_back()
    p.bank_return(date(2025, 8, 8), 10_000)
    cash = _own(p.loaded())
    for last, inputs in ((10, 0), (7, 1)):
        found = readings.uncertain(
            cash,
            (),
            date(2025, 8, last),
            several_loans=False,
            start=START,
            receipt=date(2025, 8, 6),
        )
        assert isinstance(found, list)
        assert len(found) == inputs, last


def test_a_rest_beside_what_was_allocated_again_is_read() -> None:
    """1 000,00 € of 2025-08-11, 600,00 € here and 400,00 € on another file; the bank took back
    10,00 € on 2025-08-14, dated our start by the ledger; 500,00 € allocated here again and 490,00 €
    there, those taken back there and pending. The delay ended before our start: this file held
    600,00 €, or 990,00 € once the rest is allocated here — never 600,00 alone because 490,00 are
    less. #38's 853,90 € unpaid at our start: undetermined, as once allocated. On 2b4e9a7: counted,
    21 418,01 €."""
    p = _Payment(100_000, date(2025, 8, 11))
    p.allocate(amount=60_000)
    p.allocate(OTHER)
    p.bank_return(date(2025, 8, 14), 1_000)
    p.allocate(amount=50_000)
    p.allocate(OTHER)
    p.take_back(OTHER)
    assert p.free == 49_000
    last = date(2025, 8, 18)  # 2025-08-15 is a public holiday, a Friday
    cash = _own(p.loaded())
    found = readings.uncertain(cash, p.pending(), last, several_loans=False, start=START)
    assert isinstance(found, list)
    assert [
        sum(c.amount_minor for c in readings.in_time(way, last))
        for way in readings.readings(cash, found)
    ] == [60_000, 99_000]
    facts = _facts(p.loaded(), ("2025-08-10", 5), date(2025, 9, 10), opening=2_041_437)
    seller = "before_servicing_start:2025-08-18,nothing_due:2025-08-10:2025-08-10:paid_or_unpaid"
    waits = _outcome(_replay(dataclasses.replace(facts, pending=p.pending())))
    assert waits == f"payment_pending:2025-08-11:matched,{seller}"
    p.allocate()
    assert _outcome(_replay(dataclasses.replace(facts, cash=p.loaded()))) == seller
    # no more than what stood there: 100,00 € again here, 490,00 pending are of the 600,00
    q = _Payment(100_000, date(2025, 8, 11))
    q.allocate(amount=60_000)
    q.allocate(OTHER)
    q.bank_return(date(2025, 8, 14), 1_000)
    q.allocate(amount=10_000)
    q.allocate(OTHER, 40_000)
    q.allocate(OTHER)
    q.take_back(OTHER)
    q.allocate(OTHER, 39_000)
    assert q.free == 50_000
    assert _inputs(q, last=last) == []


# two loans, a notice each, received on 2025-09-10 with 8 days: both delays to 2025-09-18
_BOTH = tuple(
    dataclasses.replace(e, item_id=item)
    for item, k in ((ITEM, "7"), ("PRO-2023-8", "8"))
    for e in (
        _notice(f"MED-{k}", "2025-09-10", 8),
        _acc(f"MED-{k}", date(2025, 9, 30), f"DT-{k}"),
    )
)


def test_what_was_moved_after_the_delay_is_no_move_of_it() -> None:
    """50,00 € of 2025-09-12, 10,00 € returned on 2025-10-24, the 40,00 € left allocated again that
    day, then taken back and allocated again: no money of a delay to 2025-09-18 was moved. Two
    loans: both count, as before the first move; one loan: however often, and no « paiement
    déplacé » said. On 2b4e9a7: `several_loans_taken_back`, and at the fourth move
    `payment_moves_beyond_three`, 19 588,93 €."""
    p = _Payment(5_000, date(2025, 9, 12))
    p.allocate()
    p.bank_return(date(2025, 10, 24), 1_000)
    p.allocate()
    for moves in range(5):
        counted = {ITEM: "counted", "PRO-2023-8": "counted"}
        assert _two(*p.loaded(), events=_BOTH) == counted, moves
        facts = _facts(p.loaded(), ("2025-09-10", 8), date(2025, 9, 30), opening=1_956_047)
        result = _replay(facts)
        assert (_outcome(result), result.totals()["total"]) == ("counted", 2_091_900), moves
        assert not [n for n in result.notes if n.code == "payment_moved"], moves
        assert readings.moved(readings.moves(_own(p.loaded()))["P"], date(2025, 9, 18)) == []
        p.take_back()
        if moves == 1:  # taken back and not allocated again: no payment taken back in the delay
            assert _two(*p.loaded(), events=_BOTH) == counted
        p.allocate()


def test_a_payment_made_and_taken_back_after_the_delays_decides_nothing_in_two_loans() -> None:
    """500,00 € of 2025-11-03 allocated and taken back: money neither delay waited for. Made on
    their last day, both did."""
    p = _Payment(50_000, date(2025, 11, 3))
    p.allocate()
    p.take_back()
    assert _two(*p.loaded(), events=_BOTH) == {ITEM: "counted", "PRO-2023-8": "counted"}
    p = _Payment(50_000, date(2025, 9, 18))
    p.allocate()
    p.take_back()
    taken = "several_loans_taken_back"
    assert _two(*p.loaded(), events=_BOTH) == {ITEM: taken, "PRO-2023-8": taken}
    # returned by the bank by then, it paid neither loan; but for what the notices found
    p.bank_return(date(2025, 9, 18), 50_000)
    assert _two(*p.loaded(), events=_BOTH) == {ITEM: "counted", "PRO-2023-8": "counted"}
    p = _Payment(50_000, date(2025, 9, 9))
    p.allocate()
    p.take_back()
    p.bank_return(date(2025, 9, 18), 50_000)
    assert _two(*p.loaded(), events=_BOTH) == {ITEM: taken, "PRO-2023-8": taken}


def test_a_rest_returned_from_another_file_is_read_the_day_it_would_be_allocated() -> None:
    """2 000,00 € of 2025-08-25 on another file, 150,00 € returned on 2025-09-18: 1 850,00 € pending
    here. #38's 853,90 € and #39's 925,35 € due on 2025-09-15: on 2025-08-25 the money pays #38
    alone; allocated here, the ledger dates it 2025-09-18, inside the delay, and it pays both. On
    2b4e9a7 that day was not read: counted, 21 873,42 €, then regularised."""
    p = _Payment(200_000, date(2025, 8, 25))
    p.allocate(OTHER)
    p.bank_return(date(2025, 9, 18), 15_000)
    facts = _facts((), ("2025-09-15", 8), date(2025, 9, 30), opening=2_041_437)
    result = _replay(dataclasses.replace(facts, pending=p.pending()))
    assert _outcome(result) == "payment_pending:2025-08-25:matched"
    assert result.totals()["total"] == 2_048_283
    p.allocate()
    assert [c.date for c in p.loaded()] == [date(2025, 9, 18)]
    result = _replay(dataclasses.replace(facts, cash=p.loaded()))
    assert (_outcome(result), result.totals()["total"]) == ("acceleration_regularised", 1_889_092)


def test_what_a_return_in_the_delay_left_pending_may_pay_the_arrears_in_it() -> None:
    """1 000,00 € of 2025-08-16 naming the loan, 100,00 € returned by the bank on 2025-08-29, inside
    the delay opened on 2025-08-28: the 900,00 € pending would be allocated in it, beside debts of
    200,00 € each. Never « n'a pas été réglé » alone, as on 2b4e9a7."""
    p = _Payment(100_000, date(2025, 8, 16))
    p.allocate()
    p.bank_return(date(2025, 8, 29), 10_000)
    file = _facts(p.loaded(), ("2025-08-28", 8), date(2025, 10, 3), opening=2_041_437)
    owed = ("A", date(2025, 8, 25), 20_000), ("B", date(2025, 8, 1), 20_000)
    facts = _with_debts(dataclasses.replace(file, pending=p.pending()), *owed, names=(ITEM,))
    assert _outcome(_replay(facts)) == (
        "payment_pending:2025-08-16:matched,several_debts_imputation:2025-09-05,"
        "nothing_due:2025-08-28:2025-08-28:paid_or_unpaid"
    )


def test_the_days_money_pending_is_read_on() -> None:
    """Its own dates (brief B3), never before its last return from this file; and the day of its
    last return from any, as the ledger dates it: with the earlier date, and with the later. A
    return by our start says nothing, a désimputation neither."""

    def days(p: _Payment) -> tuple[tuple[int, ...], ...]:
        cash = _own(p.loaded())
        ((_p, on),) = readings.pending_by(cash, p.pending(), date(2025, 12, 1), START)
        return tuple(tuple((d - date(2025, 8, 31)).days for d in x) for x in on)

    def paid(value: date | None = None, *back: tuple[str, int]) -> _Payment:
        p = _Payment(100_000, date(2025, 9, 10), value)
        for file, day in back:
            p.allocate(file)
            p.bank_return(date(2025, 9, day), 1_000)
        return p

    late = date(2025, 9, 20)
    assert days(paid()) == ((10,),)
    assert days(paid(late)) == ((10,), (20,))
    assert days(paid(None, (OTHER, 15))) == ((10, 15),)
    p = paid(None, (OTHER, 15))
    p.allocate()
    p.take_back()  # dated 2025-09-15 as its allocation, no return: as if never on this file
    assert [c.returned_on for c in p.loaded()] == [date(2025, 9, 15)]
    assert days(p) == ((10, 15),)
    assert days(paid(None, (FILE, 15))) == ((15,),)
    assert days(paid(None, (FILE, 15), (OTHER, 18))) == ((15, 18),)
    assert days(paid(None, (OTHER, 15), (FILE, 18))) == ((18,),)
    assert days(paid(late, (OTHER, 15))) == ((10, 15), (20,))
    assert days(paid(late, (OTHER, 25))) == ((10, 25), (20, 25))
    # each of them once
    p = paid(late, (OTHER, 25))
    found = readings.uncertain(_own(p.loaded()), p.pending(), late, several_loans=False)
    assert isinstance(found, list)
    ways = readings.readings([], found)
    assert [[c.date.day for c in way] for way in ways] == [[], [10], [20], [25]]
    # by our start, on another file of the debtor's serviced from before
    p = _Payment(100_000, date(2025, 8, 1), other=date(2025, 7, 1))
    p.allocate(OTHER)
    p.bank_return(date(2025, 8, 5), 1_000)
    assert p.not_before == date(2025, 8, 5)
    assert days(p) == ((-30,),)


def test_the_loader_gives_the_day_the_ledger_would_date_money_pending() -> None:
    """The read's columns, in their order (`engine_db._Batch._pending`; its rows are read by
    test_professional_loan_integration.py)."""
    row = (FILE, "P", "matched", 5_000, date(2025, 9, 1), date(2025, 9, 3), date(2025, 9, 10))
    batch = engine_db._Batch.__new__(engine_db._Batch)
    batch.conn = _Conn([row])  # type: ignore[assignment]
    assert batch._pending([FILE]) == {FILE: [PendingMoney(*row[1:])]}
    assert PendingMoney(*row[1:]).not_before == date(2025, 9, 10)


# -- the facts that tell the two apart -------------------------------------------------------------


def test_the_order_of_the_entries_tells_money_allocated_again_from_money_beside() -> None:
    """1 000,00 € booked on 2025-08-01, before our start. Allocated in 600,00 and 400,00 €, all
    taken back by the bank that week: 1 000,00 € were there. Allocated whole, 400,00 € taken back,
    the 600,00 € left allocated again and taken back too: 1 000,00 € again, never 1 600,00. The days
    are the same in both, all our start: only the posting order of the returns tells (`ended`)."""
    beside = _Payment(100_000, date(2025, 8, 1), shares=(3, 2))
    beside.allocate()
    beside.bank_return(date(2025, 8, 6), 100_000)
    again = _Payment(100_000, date(2025, 8, 1))
    again.allocate()
    again.bank_return(date(2025, 8, 5), 40_000)
    again.allocate()
    again.bank_return(date(2025, 8, 6), 60_000)
    for p, amounts in ((beside, [60_000, 40_000]), (again, [100_000, 60_000])):
        assert {(c.date, c.returned_on) for c in p.loaded()} == {(START, START)}
        assert [c.amount_minor for c in p.loaded()] == amounts
        there = readings.in_time(_own(p.loaded()), date(2025, 8, 10))
        assert sum(c.amount_minor for c in there) == 100_000
    spells = [readings.spells(p.loaded()) for p in (beside, again)]
    assert [[len(s) for s in x] for x in spells] == [[2], [1, 1]]


def test_the_money_there_is_what_was_made_by_then() -> None:
    """An allocation made after the day is no money there, however large: 600,00 € there on
    2025-09-23, returned on 2025-10-10, the 900,00 € left of the payment (400,00 € were on another
    file) allocated that day."""
    p = _Payment(100_000, date(2025, 9, 20))
    p.allocate(amount=60_000)
    p.allocate(OTHER)
    p.bank_return(date(2025, 10, 10), 10_000)
    p.allocate()
    first, again = p.loaded()
    assert (first.amount_minor, again.amount_minor, again.date) == (
        60_000,
        90_000,
        date(2025, 10, 10),
    )
    assert readings.in_time([first, again], LAST) == [dataclasses.replace(first, returned_on=None)]
    assert readings.in_time([first, again], date(2025, 10, 10)) == [first, again]


def test_allocations_not_taken_back_are_beside_each_other_whatever_their_days() -> None:
    """A case written by hand may date a payment's parts on two days: both stand, both count."""
    first = CashEvent("a", date(2025, 9, 20), 40_000, order="1", payment_id="P")
    second = dataclasses.replace(first, id="b", date=date(2025, 9, 22), order="2")
    assert readings.spells([first, second]) == [[first, second]]
    assert readings.in_time([first, second], LAST) == [first, second]


def test_the_money_made_on_the_last_day_is_moved_in_the_delay() -> None:
    """500,00 € of 2025-09-23, the last day, taken back and allocated again since: the delay read
    the move, the card says it."""
    for day, notes in ((LAST, ["2025-09-01"]), (LAST + DAY, [])):
        p = _Payment(50_000, day)
        p.allocate()
        p.take_back()
        p.allocate()
        facts = _facts(p.loaded(), ("2025-09-15", 8), date(2025, 9, 30), opening=1_956_047)
        found = [n.detail for n in _replay(facts).notes if n.code == "payment_moved"]
        assert found == notes
    moved = _Payment(50_000, LAST)
    for _ in range(4):
        moved.allocate()
        moved.take_back()
    moved.allocate()
    assert _inputs(moved) == "payment_moves_beyond_three:2025-09-23"
    assert _inputs(moved, last=LAST - DAY) == []


def test_two_payments_of_one_day_are_booked_as_posted() -> None:
    """50,00 then 60,00 € on 2025-09-20, whatever their ids: the first posted pays #39's 68,46 € of
    interest first."""
    for names in ("AB", "BA"):
        cash: list[CashEvent] = []
        for k, (name, amount) in enumerate(zip(names, (5_000, 6_000), strict=True)):
            p = _Payment(amount, date(2025, 9, 20), name=name)
            p.then(k)
            p.allocate()
            cash += p.loaded()
        result = _replay(
            _facts(cash[::-1], ("2025-09-15", 8), date(2025, 9, 30), opening=1_956_047)
        )
        assert [
            (c.cash_id, [(x.component, x.amount_minor) for x in c.lines]) for c in result.cash
        ] == [
            (f"{names[0]}00", [("contractual_interest", 5_000)]),
            (f"{names[1]}00", [("contractual_interest", 1_846), ("principal", 4_154)]),
        ]


# -- several debts ---------------------------------------------------------------------------------


def test_a_payment_the_bank_took_back_has_one_order_whatever_its_allocations() -> None:
    """The allocations of one payment returned at once went to one debt or to the other: two ways of
    the payment, as in one allocation, never two each — nor, in four, four payments, beyond the
    three read."""
    q = debts.Payment("Q", (), ("L", "X"))

    def orders(*parts: debts.Payment) -> set[tuple[debts.Order, ...]]:
        read = debts.Debts("L", (*parts, q))
        others = read.others(parts[0].id)
        assert others is not None
        assert all(o[p.id] == o["P1"] for o in others for p in parts)
        return {(o["P1"], o["Q"]) for o in others}

    one = debts.Payment("P1", (), ("L", "X"), returned=True)
    for n in (2, 4):
        parts = [dataclasses.replace(one, id=f"P{k + 1}", whole="P1") for k in range(n)]
        assert orders(*parts) == orders(one)
    assert len(orders(one)) == 3  # the loan first, then last, for each; one of the four is read


def _and_a_fee(facts: Facts) -> Facts:
    """500,00 € of another debt, due at our start."""
    return _with_debts(facts, ("FEE", date(2025, 8, 1), 50_000))


def test_a_payment_s_own_other_allocations_name_no_debt_after_it() -> None:
    """P in two allocations naming X, Q naming Y after it: the debts named later are Y alone, for
    both, as in one allocation; for Q, none. What P brings, asked at each: both, then the second."""

    def orders(*parts: debts.Payment) -> tuple[list[debts.Order], list[debts.Order]]:
        q = debts.Payment("Q", ("Y",), ("L", "X"), amount_minor=7)
        read = debts.Debts("L", (*parts, q))
        found = [read.first(), *(read.others(parts[0].id) or [])]
        assert all(o[p.id] == o["P1"] for o in found for p in parts)
        assert [read.brings()[p.id] for p in (*parts, q)] == [
            *(sum(p.amount_minor for p in parts[k:]) for k in range(len(parts))),
            7,
        ]
        return [o["P1"] for o in found], [o["Q"] for o in found]

    one = debts.Payment("P1", ("X",), ("L", "Y"), amount_minor=30)
    parts = [
        dataclasses.replace(one, id=f"P{k}", whole="P1", amount_minor=m)
        for k, m in ((1, 10), (2, 20))
    ]
    assert orders(*parts) == orders(one)
    assert orders(one)[0] == [
        ((("X",),), (("L",), ("Y",))),
        ((("X",),), (("Y",), ("L",))),
    ]
    # Q between the two (posted that day): P's second allocation comes after it, and names X
    read = debts.Debts("L", (parts[0], debts.Payment("Q", (), ("L", "X", "Y")), parts[1]))
    assert (read._named(0, loan=False), read._named(1, loan=False)) == ((), ("X",))


@pytest.mark.parametrize("shares", [(1,), (1, 1), (1, 1, 1)])
def test_a_payment_taken_back_in_the_delay_is_read_within_the_budget(
    shares: tuple[int, ...],
) -> None:
    """Beside a fee of 500,00 € due: 600,00 € of 2025-09-16, returned on 2025-09-20, and 300,00 € of
    2025-09-18 pay #39 (925,35 €) in no order: counted, in one allocation or in several. On a7d9588
    each allocation returned had its own orders: in three, 16 readings, beyond the nine."""
    p = _Payment(60_000, date(2025, 9, 16), shares=shares)
    p.allocate()
    p.bank_return(date(2025, 9, 20), 60_000)
    q = _Payment(30_000, date(2025, 9, 18), name="Q")
    q.allocate()
    facts = _facts(
        (*p.loaded(), *q.loaded()), ("2025-09-15", 8), date(2025, 9, 30), opening=1_956_047
    )
    assert _outcome(_replay(_and_a_fee(facts))) == "counted"


@pytest.mark.parametrize("shares", [(1,), (1, 1), (3, 1)])
def test_a_payment_short_of_the_debts_it_may_pay_is_asked_whole(shares: tuple[int, ...]) -> None:
    """1 000,00 € of 2025-07-30, before our start, naming A (500,00 €, due 2025-08-01) and B (300,00
    €, due 2025-08-25), half returned on 2025-08-11: the first of its two allocations is short of
    both debts, the payment is not. In two, the second named A and B « after » the first, too:
    `readings_beyond_budget:10` on 2b4e9a7, counted in one."""
    p = _Payment(100_000, date(2025, 7, 30), shares=shares)
    p.allocate()
    p.bank_return(date(2025, 8, 11), 50_000)
    owed = ("A", date(2025, 8, 1), 50_000), ("B", date(2025, 8, 25), 30_000)
    file = _facts(p.loaded(), ("2025-09-13", 5), date(2025, 10, 9), opening=1_956_047)
    result = _replay(_with_debts(dataclasses.replace(file, pending=p.pending()), *owed, names="AB"))
    assert (_outcome(result), result.totals()["total"]) == ("counted", 2_172_678)


@pytest.mark.parametrize("shares", [(1,), (1, 1), (3, 1)])
def test_a_payment_returned_the_day_it_was_booked_on_is_booked_whole(
    shares: tuple[int, ...],
) -> None:
    """600,00 € of 2025-07-11 naming A and B (200,00 € each), 450,00 € of them here; the bank took
    back 150,00 € at once, dated our start as they were; 337,50 € allocated here again. What was
    returned had paid A and B: its second allocation is booked beside the first, never on the debts
    the first left once returned. The notice received on our start found nothing due. In two
    allocations, on 2b4e9a7, each was short of A and B: `readings_beyond_budget:12`, 19 622,97 €. By
    hand: 19 560,47 + 68,46 + 187,34 € of interest échu since + 62,50 € left of A and B."""
    p = _Payment(60_000, date(2025, 7, 11), shares=shares)
    p.allocate(amount=45_000)
    p.allocate(OTHER)
    p.bank_return(date(2025, 7, 11), 15_000)
    p.allocate(amount=33_750)
    p.allocate(OTHER)
    p.take_back(OTHER)
    owed = ("A", date(2025, 8, 1), 20_000), ("B", date(2025, 8, 25), 20_000)
    file = _facts(p.loaded(), ("2025-08-20", 5), date(2025, 8, 30), opening=1_956_047)
    result = _replay(_with_debts(dataclasses.replace(file, pending=p.pending()), *owed, names="AB"))
    assert _outcome(result) == "acceleration_nothing_due"
    assert result.totals()["total"] == 1_987_877
    paid: dict[str, int] = {}
    for c in result.cash:
        if c.returned_on is not None:
            for x in c.lines:
                paid[x.item_id] = paid.get(x.item_id, 0) + x.amount_minor
    assert paid == {"A": 20_000, "B": 20_000}


@pytest.mark.parametrize("opening", [1_956_047, 2_041_437])
def test_allocations_returned_that_day_are_booked_together_whatever_is_between(
    opening: int,
) -> None:
    """1 800,00 € of 2025-08-14 in two allocations, 300,00 € of that day naming A allocated between
    them, 450,00 € returned by our start: booked side by side where the last one was posted, as the
    payment allocated whole after the 300,00 €. A and B 800,00 € each, notice received on 2025-09-17
    with 15 days: counted, 22 242,21 € with nothing of the loan unpaid at our start. On bfedb70,
    interleaved: `readings_beyond_budget:12`, 20 928,93 €."""
    views = []
    for shares, wait in (((1,), 1), ((1, 1), 1), ((1, 1), 0)):
        q = _Payment(30_000, date(2025, 8, 14), name="Q")
        p = _Payment(180_000, date(2025, 8, 14), shares=shares)
        q.clock += timedelta(seconds=30)
        p.then(wait)
        q.allocate()
        p.allocate()
        order = sorted((c.order, c.id) for x in (p, q) for c in x.loaded())
        assert [i for _o, i in order] == (
            ["P00", "Q00", "P01"] if not wait else ["Q00", *(f"P0{k}" for k in range(len(shares)))]
        )
        p.bank_return(date(2025, 8, 18), 45_000)
        paid = (dataclasses.replace(c, designation=("A",)) for c in q.loaded())
        file = _facts((), ("2025-09-17", 15), date(2025, 10, 5), opening=opening)
        owed = ("A", date(2025, 8, 1), 80_000), ("B", date(2025, 8, 1), 80_000)
        facts = dataclasses.replace(
            _with_debts(file, *owed), cash=(*p.loaded()[::-1], *paid), pending=p.pending()
        )
        result = _replay(facts)
        assert _outcome(result) == "counted"
        views.append((result.charges, result.lines, result.balances, result.totals()))
        assert [c.cash_id for c in result.cash] == ["Q00", *(f"P0{k}" for k in range(len(shares)))]
    assert views[0] == views[1] == views[2]
    if opening == 1_956_047:
        assert views[0][-1]["total"] == 2_224_221


def test_allocations_returned_later_are_booked_as_posted() -> None:
    """The same, returned the day after our start: what the 300,00 € found then stands."""
    q = _Payment(30_000, date(2025, 8, 14), name="Q")
    p = _Payment(180_000, date(2025, 8, 14), shares=(1, 1))
    q.clock += timedelta(seconds=30)
    q.allocate()
    p.allocate()
    p.bank_return(START + DAY, 45_000)
    facts = _facts((*p.loaded(), *q.loaded()), ("2025-09-17", 15), date(2025, 10, 3))
    assert [c.cash_id for c in _replay(facts).cash] == ["P00", "Q00", "P01"]
    # held in turn, both returned by our start: the same money, each where it was posted
    p = _Payment(180_000, date(2025, 8, 14))
    p.allocate()
    p.bank_return(date(2025, 8, 18), 45_000)
    q = _Payment(30_000, date(2025, 8, 14), name="Q")
    q.clock = p.clock + timedelta(seconds=30)
    q.allocate()
    p.then(1)
    p.allocate()
    p.bank_return(date(2025, 8, 19), 45_000)
    cash = sorted((*p.loaded(), *q.loaded()), key=lambda c: c.order)
    assert [(c.id[0], c.returned_on) for c in cash] == [("P", START), ("Q", None), ("P", START)]
    facts = _facts(tuple(cash), ("2025-09-17", 15), date(2025, 10, 3))
    assert [c.cash_id for c in _replay(facts).cash] == [c.id for c in cash]


@pytest.mark.parametrize("shares", [(1,), (1, 1), (1, 1, 1, 1)])
def test_a_later_payment_the_bank_took_back_is_turned_once(shares: tuple[int, ...]) -> None:
    """600,00 € of 2025-09-16, then 400,00 € of 2025-09-17 returned for 50,00 € on 2025-09-19,
    beside a debt of 500,00 €. The 400,00 € went one way or the other, in one allocation or in four:
    one payment to turn, never four, beyond what is read (`readings_beyond_budget:10`)."""
    p = _Payment(60_000, date(2025, 9, 16))
    p.allocate()
    q = _Payment(40_000, date(2025, 9, 17), name="Q", shares=shares)
    q.then(1)
    q.allocate()
    q.bank_return(date(2025, 9, 19), 5_000)
    cash = (*p.loaded(), *q.loaded())
    facts = _facts(cash, ("2025-09-15", 8), date(2025, 9, 30), opening=1_956_047)
    result = _replay(_and_a_fee(dataclasses.replace(facts, pending=q.pending())))
    assert _outcome(result) == (
        "payment_pending:2025-09-17:matched,several_debts_imputation:2025-09-23"
    )
    assert result.totals()["total"] == 1_952_893


def test_two_payments_returned_the_day_they_were_booked_on_pay_the_same_debts() -> None:
    """Each payment's allocations alone are returned together: 200,00 € naming A and B, returned at
    once and dated our start, leave A (200,00 €) to 200,00 € posted beside them, returned too."""
    cash: list[CashEvent] = []
    for name in "PQ":
        p = _Payment(20_000, date(2025, 7, 11), name=name)
        p.allocate()
        p.bank_return(date(2025, 7, 11), 20_000)
        cash += p.loaded()
    owed = ("A", date(2025, 8, 1), 20_000), ("B", date(2025, 8, 25), 20_000)
    file = _facts(tuple(cash), ("2025-08-20", 5), date(2025, 8, 30), opening=1_956_047)
    result = _replay(_with_debts(file, *owed, names="AB"))
    assert [(c.cash_id, x.item_id, x.amount_minor) for c in result.cash for x in c.lines] == [
        ("P00", "A", 20_000),
        ("Q00", "A", 20_000),
    ]


def test_what_a_return_left_has_its_own_order() -> None:
    """One order for what the file held at once; what the bank left of it, allocated again since,
    goes on the debts due then, in an order of its own. Beside 300,00 € due: 500,00 € of 2025-09-16,
    100,00 € returned the next day, 400,00 € allocated again; 600,00 € of 2025-09-16. The
    500,00 € on the 300,00 first, the 600,00 € went on the loan, the 400,00 € on the loan then:
    #39's 925,35 € paid. In one order for both, 700,00 € on the loan, or 825,35 €: never."""
    p = _Payment(50_000, date(2025, 9, 16))
    p.allocate()
    p.bank_return(date(2025, 9, 17), 10_000)
    p.allocate()
    q = _Payment(60_000, date(2025, 9, 16), name="Q")
    q.then(3)
    q.allocate()
    cash = (*p.loaded(), *q.loaded())
    facts = _facts(cash, ("2025-09-15", 8), date(2025, 9, 30), opening=1_956_047)
    result = _replay(_with_debts(facts, ("FEE", date(2025, 8, 1), 30_000)))
    assert _outcome(result) == "several_debts_imputation:2025-09-23"
    assert result.totals()["total"] == 1_892_893


def test_a_payment_moved_within_the_file_has_no_order_more() -> None:
    """Beside the same fee: 600,00 € booked on 2025-09-25, valued on 2025-09-22, on each side of the
    receipt (2025-09-23), taken back and allocated again twice. Read at its later date, what was
    taken back paid nothing: never one more payment to order."""
    p = _Payment(60_000, date(2025, 9, 25), date(2025, 9, 22))
    for _ in range(2):
        p.allocate()
        p.take_back()
    p.allocate()
    facts = _facts(p.loaded(), ("2025-09-23", 8), date(2025, 10, 10), opening=1_956_047)
    assert _outcome(_replay(_and_a_fee(facts))) == "counted"


def test_another_loan_s_acceleration_that_does_not_count_changes_no_reading() -> None:
    """Two loans, each accelerated on its own notice (`item`). PRO-2023-8's, on 2025-09-24, does not
    count: its #1 (505,00 €) was paid on 2025-09-20, inside its delay. So the 925,35 € of
    2025-09-26, naming no loan, met one debt, PRO-2022-7's #39, inside its notice's delay:
    regularised. Counted, the 500,00 € left of PRO-2023-8's capital would have been due that day
    too, and the payment read on either loan (`several_debts_imputation`)."""
    other = "PRO-2023-8"
    delays = {
        "PRO-2022-7": (_notice("MED-7", "2025-09-19", 8), _acc("MED-7", date(2025, 9, 30), "DT-7")),
        other: (_notice("MED-8", "2025-09-15", 8), _acc("MED-8", date(2025, 9, 24), "DT-8")),
    }
    cash = (
        CashEvent("V1", date(2025, 9, 20), 50_500, designation=(other,), order="1"),
        CashEvent("V2", date(2025, 9, 26), 92_535, order="2"),
    )
    events = tuple(dataclasses.replace(e, item_id=i) for i, x in delays.items() for e in x)
    regularised = "acceleration_regularised"
    assert _two(*cash, events=events) == {ITEM: regularised, other: regularised}
