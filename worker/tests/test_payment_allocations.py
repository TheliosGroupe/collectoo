"""A bank payment in several allocations, read whole in a notice's delay (M3b-3; brief B2, B3): what
the file held of it at once is added up, what it held in turn is the same money.

The histories are written as the ledger writes them — the days of `jobs/allocation.plan_all`, of
`public.reverse_allocation` and of a bank return (`private.debit_post_rows`) — and read by the
loader itself (`engine_db._Batch._ledger`). The oracle knows nothing of the engine: it looks at the
allocations the ledger held after each entry, day by day.

The invariant: on each day a delay reads, a payment counts for no more than its amount and for no
less than its allocations live that day."""

from __future__ import annotations

import copy
import dataclasses
import itertools
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from hypothesis import assume, given, settings
from hypothesis import strategies as st
from test_engine_readings import _acc, _counting, _notice, _two
from test_notice_payment_dates import _facts, _outcome, _replay

from collectoo_worker import engine_db
from collectoo_worker.engine import readings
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
    paid: list[tuple[date, int]] = field(default_factory=list)  # of these, the refunds
    # the refunds come back unpaid: the day each left, the day it came back, its amount, when posted
    bounced: list[tuple[date, date, int, datetime]] = field(default_factory=list)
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
        """The last reversal dated after the entry it reverses, on any file, a refund's too."""
        days = {e.id: e.day for e in self.entries}
        moved = [e.day for e in self.entries if e.reverses and e.day > days[e.reverses]]
        came = [back for day, back, _m, _posted in self.bounced if back > day]
        return max((*moved, *came), default=None)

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
        self.paid.append((day, min(amount, self.free)))
        self._out(*self.paid[-1])

    def sent_back(self, day: date) -> None:
        """The last refund comes back unpaid on `day` (« refund_bounce »: its entry is reversed):
        what the bank had left never knew it, but the money was away from our account, and is
        allocated from that day only."""
        out, amount = paid = self.paid.pop()
        self.gone.remove(paid)
        self.back -= amount
        self.clock += timedelta(minutes=1)
        self.bounced.append((out, day, amount, self.clock))

    def _out(self, day: date, amount: int) -> None:
        self.back += amount
        self.gone.append((day, amount))

    def left(self, day: date) -> int:
        """What was left of the payment at the end of `day`, wherever it was — a refund that came
        back unpaid having never left."""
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
            elif kind == "sent back":
                if self.paid:
                    returned = max(returned, self.booking + timedelta(days=where))
                    self.sent_back(returned)
            elif self.back < self.amount:
                returned = max(returned, self.booking + timedelta(days=where))
                if kind == "refund":
                    self.refund(returned, self.free * n // 4)
                else:
                    self.bank_return(returned, (self.amount - self.back) * n // 4)

    # -- what the loader gives

    def facts(self) -> tuple[tuple[CashEvent, ...], tuple[PendingMoney, ...]]:
        """Its allocations on the file, each at its ledger date (the booking-date reading), and what
        of it waits there."""
        return self._read()[:2]

    def valued(self) -> dict[str, date]:
        """Its allocations the earlier-date reading counts at its value date (`value_dates`)."""
        return self._read()[2]

    def _read(
        self,
    ) -> tuple[tuple[CashEvent, ...], tuple[PendingMoney, ...], dict[str, date]]:
        ours = {i for i, f in self.file.items() if f == FILE}
        es = {e.id: e for e in self.entries if {e.id, e.reverses} & ours}
        returns = [e.posted_at for e in self.entries if _returned(e)]
        stood = [(d, m, None, None, None) for d, m in self.gone if m]
        came = [(d, m, back, at, f"{self.name}-back") for d, back, m, at in self.bounced if m]
        some = sorted([*stood, *came], key=lambda x: (x[0], x[2] or date.max))
        gone: Sequence[tuple[Any, ...]] = some or [(None,) * 5]
        conn = _Conn(
            [(self.name, self.booking, self.value, min(returns, default=None))],
            [(self.name, self.first, self.amount, *x) for x in gone],
        )
        batch = engine_db._Batch(conn, [FILE], date(2030, 1, 1))  # type: ignore[arg-type]
        cash = batch._ledger({FILE: es}, {FILE: START})[0]
        booked = self.booking, self.value
        waits = PendingMoney(self.name, "matched", self.free, *booked, self.not_before)
        pending = {FILE: [waits] if self.free > 0 else []}
        batch._left(cash, pending)
        return tuple(cash[FILE]), tuple(pending[FILE]), batch.dated[FILE].earlier

    def loaded(self) -> tuple[CashEvent, ...]:
        return self.facts()[0]

    def pending(self) -> tuple[PendingMoney, ...]:
        return self.facts()[1]

    # -- the oracle

    @property
    def first(self) -> date:
        """The day the payment was made: the earlier of its two dates."""
        return min(self.booking, self.value or self.booking)

    def _made(self, i: str) -> date:
        """The day an allocation is there from: the day the payment was made, or the day after which
        the ledger allocated it again, returned or come back from a refund — before our start too,
        where the ledger dates it."""
        entry = next(e for e in self.entries if e.id == i)
        again = any(_returned(e) and e.posted_at < entry.posted_at for e in self.entries)
        first = entry.day == START or (entry.day == self.booking and not again)
        came = [b for a, b, _m, at in self.bounced if b > a and at < entry.posted_at]
        return max((self.first, *came)) if first else entry.day

    def _span(self, i: str) -> tuple[date, date | None] | None:
        """The days an allocation is there; none when taken back (« désimputé »). A bank return
        before our start, which the ledger dates on it, takes it back the day less was left of the
        payment than the file held with it."""
        end = next((e for e in self.entries if e.reverses == i), None)
        if end is None:
            return self._made(i), None
        if (end.key or "").startswith("unalloc:"):
            return None
        back = end.day
        if back == START:
            held = max(sum(self.minor[k] for k in h) for h in self.held if i in h)
            back = min([START, *(d for d, _m in self.gone if self.left(d) < held)])
        return self._made(i), max(back, self._made(i))

    def _ends(self, i: str) -> date | None:
        return next((e.day for e in self.entries if e.reverses == i), None)

    def there(self, day: date, by: date | None = None) -> int:
        """The most the file held at once of what was there on `day`, made by `by`."""
        spans = {i: self._span(i) for i, f in self.file.items() if f == FILE}
        made = {i for i, s in spans.items() if s and s[0] <= (by or day)}
        on = {i for i, s in spans.items() if i in made and s and (s[1] is None or s[1] > day)}
        return max((sum(self.minor[i] for i in held & on) for held in self.held), default=0)


class _Conn:
    """The reads `_Batch` makes of a payment: no stored plan, its dates, what the bank took back of
    it — given as the read does: when it says so, or when the payment waits or was taken back."""

    def __init__(self, rows: list[tuple[Any, ...]], left: list[tuple[Any, ...]] | None = None):
        self.rows, self.left = rows, left or []

    def execute(self, sql: str, args: tuple[Any, ...] = ()) -> _Conn:
        if "allocation_plan" in sql:
            return _Conn([])
        if "cash_out" not in sql:
            return _Conn(self.rows)
        (_payments, (waits,)) = args
        return _Conn([r for r in self.left if waits or r[3] is not None])

    def fetchall(self) -> list[tuple[Any, ...]]:
        return self.rows


def _returned(e: engine_db.LedgerEntry) -> bool:
    return (e.key or "").startswith("return:")


def _own(cash: Sequence[CashEvent]) -> list[CashEvent]:
    return readings.own_dates(cash, START)


def _read(
    cash: Sequence[CashEvent],
    pending: Sequence[PendingMoney] = (),
    last: date = date(2025, 9, 23),
    receipt: date | None = None,
) -> tuple[list[str], list[CashEvent], list[CashEvent]]:
    """What a delay reads at two ends, by token; the money at the most, then at the least."""
    found = readings.uncertain(_own(cash), pending, last, start=START, receipt=receipt)
    ends = readings.at_ends(_own(cash), found)
    return [u.token for u in found], ends[0], ends[-1]


def _days(cash: Sequence[CashEvent], last: date) -> list[tuple[int, int, int]]:
    """The money made by `last` as a reading has it: amount, day, day it left (0: none)."""
    back = [(c, c.returned_on) for c in cash if c.date <= last and c.returned_on != c.date]
    return [(c.amount_minor, c.date.day, day.day if day else 0) for c, day in back]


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
    st.tuples(st.just("sent back"), st.integers(-12, 25), st.just(0)),
    st.tuples(st.just("wait"), st.integers(1, 3), st.just(0)),
)


@st.composite
def _known(draw: st.DrawFn) -> list[tuple[str, Any, int]]:
    """The histories a random one seldom makes: taken back here, a part of it put on the other file
    since; returned from both, allocated again on both, then taken back from the other; returned
    from the other alone; a part here, the rest refunded, come back, then allocated here too."""
    part, back = st.integers(1, 4), st.tuples(st.just("return"), st.integers(-5, 25), st.just(1))
    here, there = ("allocate", FILE), ("allocate", OTHER)
    both = [(*here, draw(part)), (*there, 4)]
    known: list[tuple[str, Any, int]] = draw(
        st.sampled_from(
            [
                [(*here, 4), ("take back", FILE, 0), (*there, draw(part))],
                [*both, draw(back), *both, ("take back", OTHER, 0)],
                [(*there, 4), draw(back)],
                [
                    (*here, draw(st.integers(1, 3))),
                    ("refund", draw(st.integers(-5, 12)), 4),
                    ("sent back", draw(st.integers(-5, 25)), 0),
                    (*here, draw(part)),
                ],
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
def test_a_payment_is_one_input_between_what_the_file_held_and_what_it_may_have(
    p: _Payment, last: date, shown: bool, before: int
) -> None:
    """Whatever its allocations, a payment is one input at most, read twice: at the least, what the
    file held of it on the last day, on the later of its dates; at the most, what it may have held —
    at once, taken back since and waiting, together —, never more than the bank had left of it. One
    whose ends are the same, on that day and when the notice came, is no input but for the days it
    may be dated."""
    receipt = last - timedelta(days=before) if last >= START else None
    pending = p.pending() if shown else ()
    found = readings.uncertain(_own(p.loaded()), pending, last, start=START, receipt=receipt)
    assert len(found) <= 1
    names, most, least = _read(p.loaded(), pending, last, receipt)
    ends = [
        sum(c.amount_minor for c in readings.in_time(way, last) if c.returned_on is None)
        for way in (most, least)
    ]
    held, may = p.there(last), _may_have_held(p, last, shown=shown)
    high = max(p.booking, p.value or p.booking)
    assert ends[0] == may
    assert ends[1] == (held if last >= high else 0)
    assert may <= p.left(last) or may == held
    if held < may:
        assert names
    if receipt is not None and not names:
        came = receipt - DAY
        assert p.there(receipt, by=came) == _may_have_held(p, receipt, shown=shown, by=came)
    if last >= START:  # the replay holds it so too
        assert ends == [_money(way, last) for way in (most, least)]


def _may_have_held(p: _Payment, day: date, *, shown: bool, by: date | None = None) -> int:
    """The most the file may have held of the payment on `day`, made by `by`."""
    held = p.there(day, by=by)
    if p.first > (by or day):
        return held
    undone = {e.reverses for e in p.entries if (e.key or "").startswith("unalloc:")}
    ours = {i for i, f in p.file.items() if f == FILE}
    waits = p.free if shown else 0
    if not ours and not waits:
        return 0
    taken = sum(p.minor[i] for i in ours & undone)
    at_once = max((sum(p.minor[i] for i in h - undone) for h in p.held), default=0)
    # what the bank took back or was refunded since may have been waiting then
    since = p.left(day) - (p.amount - p.back)
    return max(held, min(p.left(day), at_once + taken + waits + since))


@settings(max_examples=300, deadline=None)
@given(_payments())
def test_a_case_written_without_the_posting_order_reads_the_same(p: _Payment) -> None:
    """`ended` left out (a golden case): the allocations that ended alike were held together — the
    same, but when the file held two in turn and the days say nothing of it (all on our start, or
    two désimputations of a day), or held at once one made since (a refund come back)."""
    cash = sorted(p.loaded(), key=lambda c: c.order)
    held = readings.spells(cash)
    assume(all(len({c.date for c in s}) == 1 for s in held))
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
    the notice found more of it than what was left, or the other payment came beside more of it."""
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
        came = [] if q is None else [q.first]
        assert any(p.first <= d and p.left(d) > kept for d in (receipt - DAY, *came))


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


def _inputs(*payments: _Payment, last: date = LAST) -> list[str]:
    """What a delay ending on `last` reads at two ends, by token."""
    cash = [c for p in payments for c in p.loaded()]
    return _read(cash, [x for p in payments for x in p.pending()], last)[0]


def _straddling(name: str = "P", shares: tuple[int, ...] = (1, 1)) -> _Payment:
    """960,00 € booked on 2025-09-25, valued 2025-09-22, on each side of the last day."""
    return _Payment(96_000, date(2025, 9, 25), date(2025, 9, 22), shares, name=name)


def test_a_payment_split_on_each_side_of_the_last_day_is_named_once() -> None:
    """By its two dates, with what else is not known of it: that a part of it waits."""
    p = _straddling()
    p.allocate()
    named = "payment_date:2025-09-25:2025-09-22"
    assert _read(p.loaded())[0] == [named]
    # a part waits: the same payment, whole at the earlier date; what the file holds, at the later
    p = _straddling()
    p.allocate(amount=50_000)
    token, most, least = _read(p.loaded(), p.pending())
    assert token == [f"{named}:pending"]
    assert [(c.date.day, c.amount_minor) for c in (*most, *least)] == [(22, 96_000), (25, 50_000)]
    # taken back first, that is what is said of it, as of a payment of one date
    p = _straddling()
    p.allocate()
    p.take_back()
    p.allocate(amount=50_000)
    assert _read(p.loaded(), p.pending())[0] == [f"{named}:taken_back"]
    # returned in part since: the payment as it stood, the rest pending or allocated again
    p = _straddling()
    p.allocate()
    p.bank_return(date(2025, 10, 10), 1_000)
    assert _read(p.loaded(), p.pending())[0] == [named]  # whole here on the last day
    p.allocate()
    assert _read(p.loaded())[0] == [named]


def test_a_payment_taken_back_in_turn_is_read_at_all_the_file_may_have_held_of_it() -> None:
    """500,00 € in 300,00 and 200,00 €, taken back; 300,00 € of them allocated again, taken back
    too: 500,00 € at the most, never 800,00, or nothing."""
    p = _Payment(50_000, date(2025, 9, 20), shares=(3, 2))
    p.allocate()
    p.take_back()
    p.allocate(amount=30_000)
    p.take_back()
    named, most, least = _read(p.loaded())
    assert named == ["payment_taken_back:2025-09-20"]
    assert (_money(most, LAST), _money(least, LAST)) == (50_000, 0)


def test_what_was_taken_back_in_turn_is_added_up() -> None:
    """1 000,00 € of 2025-09-20: 600,00 € allocated here and taken back, then the 400,00 € left too,
    all of them put on another file since. The file may have held them together: 1 000,00 € at the
    most, #39's 925,35 € paid; undetermined, 19 628,93 €. On f62b6ec the largest of the two was read
    alone, 600,00 €: counted, 20 961,50 €."""
    p = _Payment(100_000, date(2025, 9, 20))
    p.allocate(amount=60_000)
    p.take_back()
    p.allocate(OTHER, 60_000)
    p.allocate()
    p.take_back()
    p.allocate(OTHER)
    assert (p.free, [c.amount_minor for c in p.loaded()]) == (0, [60_000, 40_000])
    named, most, least = _read(p.loaded())
    assert named == ["payment_taken_back:2025-09-20"]
    assert (_money(most, LAST), _money(least, LAST)) == (100_000, 0)
    facts = _facts(p.loaded(), ("2025-09-15", 8), date(2025, 9, 30), opening=1_956_047)
    result = _replay(facts)
    assert (_outcome(result), result.totals()["total"]) == (named[0], 1_962_893)


@pytest.mark.parametrize("here", [1, 25_000])
def test_what_was_taken_back_is_read_with_what_was_allocated_here_again(here: int) -> None:
    """1 000,00 € of 2025-09-20 taken back, the most of them put on another file, the rest allocated
    here again: this file may have held them whole. On f62b6ec the rest was read alone: counted,
    20 961,49 € for 0,01 €, 20 695,75 € for 250,00 €."""
    p = _Payment(100_000, date(2025, 9, 20))
    p.allocate()
    p.take_back()
    p.allocate(OTHER, 100_000 - here)
    p.allocate()
    _named, most, least = _read(p.loaded())
    assert (_money(most, LAST), _money(least, LAST)) == (100_000, here)
    facts = _facts(p.loaded(), ("2025-09-15", 8), date(2025, 9, 30), opening=1_956_047)
    result = _replay(facts)
    assert _outcome(result) == "payment_taken_back:2025-09-20"
    assert result.totals()["total"] == 1_962_893 - here


@pytest.mark.parametrize("allocated", [False, True])
def test_what_was_taken_back_is_read_with_the_rest_of_the_payment(allocated: bool) -> None:
    """The same 1 000,00 €: 600,00 € taken back here and put elsewhere, 400,00 € waiting, or
    allocated here since. On f62b6ec, never together: counted, 20 961,50 € or 20 535,55 €."""
    p = _Payment(100_000, date(2025, 9, 20))
    p.allocate(amount=60_000)
    p.take_back()
    p.allocate(OTHER, 60_000)
    if allocated:
        p.allocate()
    _named, most, least = _read(p.loaded(), p.pending())
    held = 40_000 if allocated else 0
    assert (_money(most, LAST), _money(least, LAST)) == (100_000, held)
    facts = _facts(p.loaded(), ("2025-09-15", 8), date(2025, 9, 30), opening=1_956_047)
    result = _replay(dataclasses.replace(facts, pending=p.pending()))
    assert _outcome(result) == "payment_taken_back:2025-09-20"
    assert result.totals()["total"] == 1_962_893 - held


def test_money_waiting_is_read_at_what_the_bank_had_left_of_it_that_day() -> None:
    """1 000,00 € of 2025-09-20 pending, the bank took back 100,00 € on 2025-10-10, after the last
    day: 1 000,00 € on it, allocated since or not. On f62b6ec, read at the 900,00 € left: counted,
    20 961,50 €, then, allocated, 20 001,58 €. The same for 0,01 € of 925,35."""
    for amount, back in ((100_000, 10_000), (92_535, 1)):
        p = _Payment(amount, date(2025, 9, 20))
        p.bank_return(date(2025, 10, 10), back)
        for allocated in (False, True):
            if allocated:
                p.allocate()
            named, most, _least = _read(p.loaded(), p.pending())
            assert _money(most, LAST) == amount, allocated
            facts = _facts(p.loaded(), ("2025-09-15", 8), date(2025, 9, 30), opening=1_956_047)
            result = _replay(dataclasses.replace(facts, pending=p.pending()))
            assert _outcome(result) == ",".join(named), allocated


def test_a_payment_not_there_on_the_last_day_at_either_date_is_not_named() -> None:
    """Booked on 2025-09-20, valued on 2025-09-26: returned whole by the last day."""
    for day in (date(2025, 9, 22), LAST):
        p = _Payment(96_000, date(2025, 9, 20), date(2025, 9, 26), (1, 1))
        p.allocate()
        p.bank_return(day, 96_000)
        assert _read(p.loaded())[0] == []


def test_money_allocated_here_since_a_bank_return_may_have_been_there_before_it() -> None:
    """Booked on 2025-09-20 on another file; 10,00 € returned the day after the last one, the rest
    allocated here since, dated that day by the ledger: money of 2025-09-20 all the same, as while
    it waited."""
    p = _Payment(96_000, date(2025, 9, 20), date(2025, 9, 26))
    p.allocate(OTHER)
    p.bank_return(date(2025, 9, 24), 1_000)
    for allocated in (False, True):
        if allocated:
            p.allocate()
            assert [c.date for c in p.loaded()] == [date(2025, 9, 24)]
        _named, most, least = _read(p.loaded(), p.pending())
        assert (_money(most, LAST), _money(least, LAST)) == (96_000, 0), allocated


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


def test_a_payment_taken_back_is_named_by_the_first_of_its_dates() -> None:
    """1 000,00 € of 2025-09-20 on another file, 10,00 € returned on 2025-09-21, the rest allocated
    here since, dated that day by the ledger, and taken back: the card names the payment's day."""
    p = _Payment(100_000, date(2025, 9, 20))
    p.allocate(OTHER)
    p.bank_return(date(2025, 9, 21), 1_000)
    p.allocate()
    p.take_back()
    p.allocate(OTHER)
    assert [c.date for c in p.loaded()] == [date(2025, 9, 21)]
    assert _inputs(p) == ["payment_taken_back:2025-09-20"]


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
    # read together, at the two ends: a payment that is no input stays as the file holds it
    sure = _Payment(40_000, date(2025, 9, 18), name="S")
    sure.allocate()
    cash = [c for p in (second, sure, first, early) for c in p.loaded()]
    _named, *ends = _read(cash)
    assert [sorted((c.payment_id, _days([c], LAST)) for c in way) for way in ends] == [
        [("S", [(40_000, 18, 0)])]
        + [(n, [(40_000, 22, 0)]) for n in "XY"]
        + [("Z", [(40_000, 19, 0)])],
        [("S", [(40_000, 18, 0)])] + [(n, []) for n in "XYZ"],
    ]


def test_many_uncertain_payments_are_read_twice() -> None:
    """Whatever their number, their allocations and what waits of each: two readings. On f62b6ec,
    past three payments, none (`payments_beyond_three:4`)."""
    many = []
    for k in range(6):
        p = _straddling(f"P{k}", (1,) * (k + 1))
        p.allocate(amount=90_000)
        many.append(p)
    assert _inputs(*many) == ["payment_date:2025-09-25:2025-09-22:pending"] * 6
    cash = [c for p in many for c in p.loaded()]
    pending = [w for p in many for w in p.pending()]
    _named, most, least = _read(cash, pending)
    assert (_money(most, LAST), _money(least, LAST)) == (6 * 96_000, 0)
    assert _money(least, date(2025, 9, 25)) == 6 * 90_000


def test_what_the_bank_left_inside_the_delay_is_read_at_the_payment_s_later_date_too() -> None:
    """960,00 € booked on 2025-09-22, valued on 2025-09-24, after the last day; the bank took back
    10,00 € on 2025-09-23, the 950,00 € left allocated again that day: credited on 2025-09-24
    (OQ-62), they were not there on the last day either."""
    p = _Payment(96_000, date(2025, 9, 22), date(2025, 9, 24))
    p.allocate()
    p.bank_return(date(2025, 9, 23), 1_000)
    p.allocate()
    facts = _facts(p.loaded(), ("2025-09-15", 8), date(2025, 9, 30), opening=1_956_047)
    assert _outcome(_replay(facts)) == "payment_date:2025-09-22:2025-09-24:part"


def test_a_case_that_does_not_show_what_the_bank_left_reads_what_was_there() -> None:
    """500,00 € returned by the bank on 2025-09-12, paid again, returned on 2025-09-26; the case
    written by hand gives no `left`: there whole on the last day, since either day."""
    made, first, then = date(2025, 9, 10), date(2025, 9, 12), date(2025, 9, 26)
    cash = [
        CashEvent("P1", made, 50_000, payment_id="P", booking=made, order="1", returned_on=first),
        CashEvent("P2", first, 50_000, payment_id="P", booking=made, order="2", returned_on=then),
    ]
    (u,) = readings.uncertain(_own(cash), (), LAST, start=START)
    assert (_days(u.most, LAST), _money(u.least, LAST)) == ([(50_000, 10, 0)], 50_000)


def test_moves_are_counted_by_payment() -> None:
    """A payment in two allocations taken back at once was moved once — and not at all until it is
    allocated again: four allocations taken back in two moves are read."""
    p = _Payment(96_000, date(2025, 9, 20), shares=(1, 1))
    for n in range(2):
        p.allocate()
        p.take_back()
        p.then(1)
        assert len(readings.moved(_own(p.loaded()), date(2025, 9, 23))) == n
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


def test_the_rest_of_a_payment_whole_on_the_file_in_the_delay_decides_nothing() -> None:
    """500,00 € of 2025-09-20, 10,00 € returned on 2025-10-10, 490,00 € pending: they were there
    whole on the last day — no note of the loan's undetermined acceleration (another payment decides
    it), and no « paiement non imputé » the delay waits for in a file of several loans. Returned by
    the last day, the rest is money pending: 490,00 € may have been there."""

    def rest(day: date) -> _Payment:
        p = _Payment(50_000, date(2025, 9, 20))
        p.allocate()
        p.bank_return(day, 1_000)
        return p

    other = _straddling("Q", (1,))
    other.allocate()
    for day, items, tokens, money in (
        (date(2025, 10, 10), {None}, [], (50_000, 50_000)),
        (LAST, {ITEM}, ["payment_pending:2025-09-20:matched"], (49_000, 0)),
    ):
        p = rest(day)
        cash = (*p.loaded(), *other.loaded())
        facts = _facts(cash, ("2025-09-15", 8), date(2025, 9, 30), opening=1_956_047)
        result = _replay(dataclasses.replace(facts, pending=p.pending()))
        assert "payment_date:2025-09-25:2025-09-22" in _outcome(result)
        assert {n.item_id for n in result.notes if n.code == "payment_pending"} == items
        named, most, least = _read(p.loaded(), p.pending())
        assert (named, (_money(most, LAST), _money(least, LAST))) == (tokens, money)


@pytest.mark.parametrize("back", [1, 10_000])
def test_a_rest_still_waiting_is_read_with_what_was_here_whatever_the_bank_took_since(
    back: int,
) -> None:
    """1 000,00 € of 2025-09-20, 900,00 € here and 100,00 € waiting, then 0,01 € (or 100,00 €)
    returned by the bank on 2025-10-10, all the rest waiting: on 2025-09-23 this file may have held
    the 1 000,00 €, #39's 925,35 € paid. Undetermined before the return and after it, 19 628,93 €;
    on f62b6ec, after it, counted: 20 915,03 €."""
    for returned in (False, True):
        p = _Payment(100_000, date(2025, 9, 20))
        p.allocate(amount=90_000)
        if returned:
            p.bank_return(date(2025, 10, 10), back)
        named, most, least = _read(p.loaded(), p.pending())
        assert named == ["payment_pending:2025-09-20:matched"]
        assert (_money(most, LAST), _money(least, LAST)) == (100_000, 90_000)
        facts = _facts(p.loaded(), ("2025-09-15", 8), date(2025, 9, 30), opening=1_956_047)
        result = _replay(dataclasses.replace(facts, pending=p.pending()))
        assert _outcome(result) == named[0]
        assert result.totals()["total"] == (1_962_893 if returned else 1_872_893)


def test_a_rest_larger_than_what_the_file_held_is_read_both_ways() -> None:
    """1 000,00 € booked on 2025-08-01, before our start: 600,00 € on the file, 400,00 € on another
    of the debtor's; the bank took back 100,00 € before our start too, 900,00 € are pending: 600,00
    were there on 2025-08-10, or 900,00 once allocated — never 1 500,00."""
    p = _Payment(100_000, date(2025, 8, 1))
    p.allocate(amount=60_000)
    p.allocate(OTHER)
    p.bank_return(date(2025, 8, 5), 10_000)
    named, most, least = _read(p.loaded(), p.pending(), date(2025, 8, 10))
    assert named == ["payment_pending:2025-08-01:matched"]
    assert [
        sum(c.amount_minor for c in readings.in_time(way, date(2025, 8, 10)))
        for way in (least, most)
    ] == [60_000, 90_000]


@pytest.mark.parametrize(
    ("ours", "reads", "decides"),
    [(9122, "counted", None), (5000, f"payment_pending:2025-07-15:matched,{SELLER}", ITEM)],
)
def test_a_return_dated_our_start_does_not_move_the_rest_to_it(
    ours: int, reads: str, decides: str | None
) -> None:
    """The same 81,58 €, claimed to 2025-07-25. The bank took back 10,00 € on 2025-07-20, dated our
    start by the ledger, of 91,22 € of 2025-07-15, all on the file: 81,22 € were left on the last
    day, here or pending, 0,36 € short: counted, whatever the seller received (his payments are in
    the 81,58 € still unpaid at our start). Of 200,00 €, 50,00 € only on the file: the 190,00 €
    pending may have paid them on 2025-07-15, never from our start on alone."""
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


@pytest.mark.parametrize(("back", "read"), [(40_000, []), (50_000, [50_000, 0])])
def test_a_rest_no_less_than_what_the_file_held_is_no_input(back: int, read: list[int]) -> None:
    """The same 600,00 and 400,00 €, the bank taking back 400,00 €: the 600,00 € left are the
    600,00 € there on 2025-08-10, pending, or taken back (« désimputé ») once allocated again:
    nothing to read twice, nothing to name. 500,00 € taken back: the 500,00 € left were there, or
    waited."""
    p = _Payment(100_000, date(2025, 8, 1))
    p.allocate(amount=60_000)
    p.allocate(OTHER)
    p.bank_return(date(2025, 8, 5), back)
    day = date(2025, 8, 10)
    assert p.free == 100_000 - back
    for token in ("payment_pending:2025-08-01:matched", "payment_taken_back:2025-08-01"):
        if "back" in token:
            p.allocate()
            p.take_back()
        named, *ends = _read(p.loaded(), p.pending(), day)
        assert named == ([token] if read else [])
        assert [
            sum(c.amount_minor for c in readings.in_time(way, day) if c.returned_on is None)
            for way in ends
        ] == (read or [60_000, 60_000])


def test_what_two_bank_returns_left_may_have_been_there_all_along() -> None:
    """960,00 € of 2025-09-20, 300,00 € on the file and 660,00 € on another; the bank took back
    10,00 € on 2025-09-22, 300,00 € were allocated again, then 10,00 € on 2025-09-25, after the last
    day, 940,00 € pending: this file may have held 950,00 € on it, whenever the ledger would date
    their allocation. On f62b6ec they were no input once returned twice."""
    p = _Payment(96_000, date(2025, 9, 20))
    p.allocate(amount=30_000)
    p.allocate(OTHER)
    p.bank_return(date(2025, 9, 22), 1_000)
    assert _inputs(p) == ["payment_pending:2025-09-20:matched"]
    p.allocate(amount=30_000)
    p.allocate(OTHER)
    p.bank_return(date(2025, 9, 25), 1_000)
    assert p.free == 94_000
    named, most, least = _read(p.loaded(), p.pending())
    assert named == ["payment_pending:2025-09-20:matched"]
    assert (_money(most, LAST), _money(least, LAST)) == (95_000, 30_000)


@pytest.mark.parametrize("shares", [(1,), (1, 1)])
def test_what_was_taken_back_is_read_whatever_less_of_it_is_pending(
    shares: tuple[int, ...],
) -> None:
    """1 000,00 € of 2025-09-20 taken back (« désimputés »), 750,00 € put on another file since:
    there, they paid #39's 925,35 €; the 250,00 € pending never do. Read at 1 000,00 €, and at
    nothing: the outcome is what it is once the 250,00 € are refunded. The same where the bank
    returned 550,00 € since, or none was put elsewhere."""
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
        _named, most, least = _read(p.loaded(), p.pending())
        assert (_money(most, LAST), _money(least, LAST)) == (100_000, 0)


#: 1 853,90 € valued on 2025-09-08, booked on 2025-09-16; #38's 853,90 € unpaid at our start, #39's
#: 925,35 € due on 2025-09-10.
_AROUND = date(2025, 9, 16), date(2025, 9, 8)


@pytest.mark.parametrize(
    "since", ["pending", "elsewhere", "all but 53,90 elsewhere", "refunded after the last day"]
)
def test_what_was_taken_back_is_read_at_both_dates_around_the_receipt(since: str) -> None:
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
    last, receipt = date(2025, 9, 22), date(2025, 9, 12)
    _named, most, least = _read(p.loaded(), p.pending(), last, receipt)
    assert [_days(way, last) for way in (most, least)] == [[(185_390, 8, 0)], []]
    # and the most at the later date, #39 fallen due between the two
    (u,) = readings.uncertain(_own(p.loaded()), p.pending(), last, start=START, receipt=receipt)
    assert readings.twice_dated(most, [u], last).keys() == {("P", *_AROUND[::-1])}
    turn = [("P", *_AROUND[::-1])]
    assert [_days(way, last) for way in readings.turned([most, least], [u], [turn])] == [
        [(185_390, 16, 0)],
        [],
    ]


def test_both_dates_of_what_was_taken_back_are_read_by_the_last_day() -> None:
    """The same money, on another file since: at the earlier, and at the other where it came by the
    last day; past it, the money was not there at the least already."""
    p = _Payment(185_390, *_AROUND)
    p.allocate()
    p.take_back()
    p.allocate(OTHER)
    for last, dates in ((25, [16]), (16, [16]), (15, [])):
        end = date(2025, 9, last)
        found = readings.uncertain(_own(p.loaded()), (), end, start=START, receipt=date(2025, 9, 9))
        most, least = readings.at_ends(_own(p.loaded()), found)
        assert [c.date.day for c in most] == [8]
        assert _money(least, end) == 0
        others = readings.twice_dated(most, found, end)
        assert [high.day for _p, _low, high in others] == dates, last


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
    366,45 = 21 873,42 €. 74,65 € returned leave the 1 779,25 € of both: undetermined. Never for
    want of anything due: of 2025-09-08 the 1 853,90 € pay #38 before #39 falls due (2025-09-10),
    of 2025-09-16 they come after the notice (on 92b16be the card left it possible)."""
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


def test_what_was_left_of_a_payment_taken_back_is_read_day_by_day() -> None:
    """1 000,00 € of 2025-09-10, 100,00 € refunded on 2025-09-12, 50,00 € returned on 2025-09-20 and
    50,00 € on 2025-09-26; two allocations, of 600,00 and 400,00 €, taken back. At the most, what
    was left of them on the last day; what it had less than when the notice came may have left
    nothing due then (`Uncertain.may`), and what left it since may have taken another's place."""
    p = _Payment(100_000, date(2025, 9, 10), shares=(3, 2))
    p.allocate()
    p.take_back()
    p.refund(date(2025, 9, 12), 10_000)
    p.bank_return(date(2025, 9, 20), 5_000)
    p.bank_return(date(2025, 9, 26), 5_000)
    p.allocate(OTHER)
    sept = [(10, 100_000), (12, 90_000), (20, 85_000), (26, 80_000)]
    assert [c.left for c in p.loaded()] == [tuple((date(2025, 9, d), x) for d, x in sept)] * 2

    def most(
        of: _Payment, last: int, receipt: int | None = None, *beside: CashEvent
    ) -> tuple[list[tuple[int, int, int]], frozenset[str]]:
        end = date(2025, 9, last)
        came = None if receipt is None else date(2025, 9, receipt)
        cash = _own([*of.loaded(), *beside])
        (u,) = readings.uncertain(cash, (), end, start=START, receipt=came)
        assert (_money(u.least, end), u.taken) == (0, True)
        return _days(u.most, end), u.may

    none, nothing = frozenset[str](), frozenset({readings.NOTHING_DUE})
    assert most(p, 11) == ([(100_000, 10, 0)], none)
    assert most(p, 12) == most(p, 19) == most(p, 19, 15) == ([(90_000, 10, 0)], none)
    assert most(p, 25) == ([(85_000, 10, 0)], none)
    assert most(p, 25, 15) == ([(85_000, 10, 0)], nothing)
    assert most(p, 27, 20) == ([(80_000, 10, 0)], nothing)
    assert most(p, 27, 10) == ([(80_000, 10, 0)], none)
    # another payment that came before they left found less to pay: its place, then empty
    q = CashEvent("Q", date(2025, 9, 15), 1, order="~")
    assert most(p, 25, None, q) == ([(85_000, 10, 0)], frozenset({readings.UNPAID}))
    assert most(p, 25, None, dataclasses.replace(q, date=date(2025, 9, 20)))[1] == none
    for came, last in ((10, 25), (15, 20)):  # the day it was made; gone on the last day itself
        early = dataclasses.replace(q, date=date(2025, 9, came))
        assert most(p, last, None, early) == ([(85_000, 10, 0)], frozenset({readings.UNPAID}))
    # and in a file of several debts, it may have paid another one in the meantime
    cash, several = _own([*p.loaded(), q]), date(2025, 9, 25)
    (u,) = readings.uncertain(cash, (), several, start=START, several_debts=True)
    assert u.may == {readings.UNPAID, readings.PAID}
    # 600,00 € of them on this file: what waited then, that the bank took back since, may be too
    q600 = _Payment(100_000, date(2025, 9, 10))
    q600.allocate(amount=60_000)
    q600.take_back()
    q600.bank_return(date(2025, 9, 20), 10_000)
    q600.bank_return(date(2025, 9, 26), 45_000)
    q600.allocate(OTHER)
    assert most(q600, 25, 15) == ([(90_000, 10, 0)], nothing)
    assert most(q600, 27, 15) == ([(45_000, 10, 0)], nothing)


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


def test_a_payment_of_many_amounts_costs_two_readings() -> None:
    """1 200,00 € of 2025-09-16 taken back, 300,00 € returned by the bank on 2025-09-18, 900,00 €
    pending, beside 600,00 € on each side of the last day, half of them pending: two readings, and
    what decides is named. On bfedb70, twelve: `readings_beyond_budget:12`."""
    p = _Payment(120_000, date(2025, 9, 16))
    p.allocate()
    p.take_back()
    p.bank_return(date(2025, 9, 18), 30_000)
    q = _Payment(60_000, date(2025, 9, 25), date(2025, 9, 22), name="Q")
    q.allocate(amount=30_000)
    cash, pending = (*p.loaded(), *q.loaded()), (*p.pending(), *q.pending())
    named, most, least = _read(cash, pending)
    assert (_money(most, LAST), _money(least, LAST)) == (90_000 + 60_000, 0)
    facts = _facts(cash, ("2025-09-15", 8), date(2025, 9, 30), opening=1_956_047)
    assert _outcome(_replay(dataclasses.replace(facts, pending=pending))) == ",".join(named)
    assert named == ["payment_taken_back:2025-09-16", "payment_date:2025-09-25:2025-09-22:pending"]


def test_what_was_left_of_a_payment_is_read_once_for_all() -> None:
    """The loader's read (`engine_db._Batch._left`): one query for every payment of the files,
    allocated, taken back or waiting; every one of its entries given what it says."""
    p = _Payment(100_000, date(2025, 9, 16))
    p.allocate(amount=60_000)
    whole = ((date(2025, 9, 16), 100_000),)
    assert [[x.left for x in some] for some in p.facts()] == [[whole], [whole]]
    p.take_back()
    p.bank_return(date(2025, 9, 18), 55_000)
    p.allocate(amount=10_000)
    told = (*whole, (date(2025, 9, 18), 45_000))
    assert [[x.left for x in some] for some in p.facts()] == [[told, told], [told]]


def test_the_later_date_is_read_with_what_was_taken_back() -> None:
    """960,00 € booked on 2025-09-25, valued on 2025-09-22, 600,00 € of them here, taken back, all
    but 100,00 € elsewhere since: 700,00 € at the most, on the earlier date."""
    p = _straddling(shares=(1,))
    p.allocate(amount=60_000)
    p.take_back()
    p.allocate(OTHER, 86_000)
    assert p.free == 10_000
    _named, most, least = _read(p.loaded(), p.pending())
    assert (_days(most, LAST), _money(least, date(2025, 9, 25))) == ([(70_000, 22, 0)], 0)


def test_what_was_allocated_again_is_read_from_the_first_day_once() -> None:
    """1 000,00 € valued before the notice's receipt on 2025-09-10 and booked after it, returned
    for 100,00 € on 2025-09-20, the rest allocated again that day: the ledger dates it then, the
    900,00 € were there from the first (`crossed` says what the 100,00 € may have changed); at the
    least, as the file held it, on the later date. Each at the other of the two, never beside the
    1 000,00 € it held before: never counted twice."""
    p = _Payment(100_000, date(2025, 9, 18), date(2025, 9, 8))
    p.allocate()
    p.bank_return(date(2025, 9, 20), 10_000)
    p.allocate()
    receipt = date(2025, 9, 10)
    found = readings.uncertain(_own(p.loaded()), (), LAST, start=START, receipt=receipt)
    ends = readings.at_ends(_own(p.loaded()), found)
    assert [u.token for u in found] == ["payment_date:2025-09-18:2025-09-08:part"]
    assert [_days(way, LAST) for way in ends] == [
        [(90_000, 8, 0)],
        [(100_000, 18, 20), (90_000, 20, 0)],
    ]
    turn = [("P", date(2025, 9, 8), date(2025, 9, 18))]
    assert [_days(way, LAST) for way in readings.turned(ends, found, [turn])] == [
        [(90_000, 18, 0)],
        [(90_000, 8, 0)],
    ]


def test_a_return_before_our_start_takes_back_what_the_file_held_beyond_what_is_left() -> None:
    """1 000,00 € of 2025-07-31, before our start: 850,00 € allocated, 100,00 € returned on
    2025-08-05, the 900,00 € left allocated again and taken back, 100,00 € more returned on
    2025-08-08. The ledger dates the first return on our start; the file held the 850,00 € as long
    as as much was left: until 2025-08-08, when the 800,00 € left may be here or not."""
    p = _Payment(100_000, date(2025, 7, 31))
    p.allocate(amount=85_000)
    p.bank_return(date(2025, 8, 5), 10_000)
    p.allocate()
    p.take_back()
    p.bank_return(date(2025, 8, 8), 10_000)
    for last, ends in ((3, (100_000, 85_000)), (7, (90_000, 85_000)), (10, (80_000, 0))):
        day = date(2025, 8, last)
        named, *ways = _read(p.loaded(), (), day)
        assert named == ["payment_taken_back:2025-07-31"]
        assert ends == tuple(
            sum(c.amount_minor for c in readings.in_time(way, day) if c.returned_on is None)
            for way in ways
        )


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
    _named, most, least = _read(p.loaded(), p.pending(), last)
    assert [sum(c.amount_minor for c in readings.in_time(way, last)) for way in (least, most)] == [
        60_000,
        99_000,
    ]
    facts = _facts(p.loaded(), ("2025-08-10", 5), date(2025, 9, 10), opening=2_041_437)
    seller = "before_servicing_start:2025-08-18,nothing_due:2025-08-10:2025-08-10:paid_or_unpaid"
    waits = _outcome(_replay(dataclasses.replace(facts, pending=p.pending())))
    assert waits == f"payment_pending:2025-08-11:matched,{seller}"
    p.allocate()
    assert _outcome(_replay(dataclasses.replace(facts, cash=p.loaded()))) == seller
    # 100,00 € again here, 500,00 pending: with the 600,00 the file held, all the bank left of it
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
    _named, most, least = _read(q.loaded(), q.pending(), last)
    assert [sum(c.amount_minor for c in readings.in_time(way, last)) for way in (least, most)] == [
        60_000,
        99_000,
    ]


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
        assert readings.moved(_own(p.loaded()), date(2025, 9, 18)) == []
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
    # allocated here again whole, its ends are the same: it was on neither loan in between
    again = copy.deepcopy(p)
    again.allocate()
    assert _two(*again.loaded(), events=_BOTH) == {ITEM: taken, "PRO-2023-8": taken}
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
    2b4e9a7 that day was not read: counted, 21 873,42 €, then regularised; on f62b6ec, undetermined
    while it waited, then regularised, 18 890,92 €: the outcome turned on the day ops allocated it.
    Undetermined either way: 18 890,92 - 187,34 € of #40's interest, échu since the delay. Something
    was due: when the notice came, the money, there from 2025-08-25, had not paid #39."""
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
    assert _outcome(result) == "payment_date:2025-08-25:2025-08-25"
    assert result.totals()["total"] == 1_870_358


@pytest.mark.parametrize(("value", "other"), [(18, 16), (18, 17), (19, 17)])
def test_a_payment_dated_later_finds_its_place_taken_by_money_since_returned(
    value: int, other: int
) -> None:
    """1 000,00 € booked on 2025-09-15 and valued on 2025-09-18 or 19; 1 000,00 € booked on
    2025-09-16 and valued then or the day after, 950,00 € of them returned by the bank on
    2025-09-20, the rest allocated here again. At its value date the first finds #39 (925,35 €) paid
    by the second, whose money then leaves: unpaid. « Réglé » was said, 18 890,92 €, both being read
    later together. Undetermined: that less 187,34 € of #40's interest, échu since."""
    first = _Payment(100_000, date(2025, 9, 15), date(2025, 9, value), name="A")
    second = _Payment(100_000, date(2025, 9, 16), date(2025, 9, other), name="B")
    first.allocate()
    second.allocate()
    second.bank_return(date(2025, 9, 20), 95_000)
    second.allocate()
    cash = (*first.loaded(), *second.loaded())
    facts = _facts(cash, ("2025-09-15", 8), date(2025, 9, 30), opening=1_956_047)
    result = _replay(facts)
    assert _outcome(result).startswith(f"payment_date:2025-09-16:2025-09-{other}")
    assert result.totals()["total"] == 1_870_358


@pytest.mark.parametrize("again", [True, False])
def test_money_returned_had_a_place_on_either_of_its_dates(again: bool) -> None:
    """1 000,00 € booked on 2025-09-09 and valued on 2025-09-12, 950,00 € of them returned on
    2025-09-14 and the rest allocated here again; 1 000,00 € of 2025-09-13. Booked before #39 falls
    due on 2025-09-10, the first pays nothing of it and the second does: nothing due at the receipt.
    At its value date it pays #39, the second finds nothing to pay, and the money leaves: unpaid.
    That was read of a payment returned whole only: nothing due, 18 890,92 €. Undetermined, less
    187,34 € of #40's interest, échu since the acceleration."""
    first = _Payment(100_000, date(2025, 9, 9), date(2025, 9, 12), name="A")
    second = _Payment(100_000, date(2025, 9, 13), name="B")
    first.allocate()
    second.allocate()
    first.bank_return(date(2025, 9, 14), 95_000 if again else 100_000)
    first.allocate()
    cash = (*first.loaded(), *second.loaded())
    facts = _facts(cash, ("2025-09-15", 8), date(2025, 9, 30), opening=1_956_047)
    result = _replay(facts)
    assert _outcome(result) == (
        f"payment_date:2025-09-09:2025-09-12{':part' * again},imputation:2025-09-23,"
        "nothing_due:2025-09-15:2025-09-15:unpaid"
    )
    assert result.totals()["total"] == 1_870_358


def test_a_notice_received_before_our_start_found_no_more_than_what_was_there() -> None:
    """#38's 853,90 € unpaid at our start (2025-08-20), the notice received on 2025-08-14 with 15
    days. 500,00 € of 2025-08-12, 400,00 € of them allocated, all returned by the bank on
    2025-08-22; 853,90 € of 2025-08-25, in the delay, pay #38. Whatever the notice found of the
    500,00 €, #38 was not paid: complied with, never perhaps nothing due (undetermined on
    92b16be)."""
    p = _Payment(50_000, date(2025, 8, 12))
    p.allocate(amount=40_000)
    p.bank_return(date(2025, 8, 22), 50_000)
    q = _Payment(85_390, date(2025, 8, 25), name="Q")
    q.allocate()
    cash = (*p.loaded(), *q.loaded())
    result = _replay(_facts(cash, ("2025-08-14", 15), date(2025, 9, 5)))
    assert _outcome(result) == "acceleration_regularised"


def test_the_seller_s_interest_may_be_none_of_what_the_notice_found_unpaid() -> None:
    """The same file, the seller declaring 30,00 € of interest échu (an instalment's or none's);
    853,90 € of 2025-08-12, 753,90 € of them allocated, all returned on 2025-08-22; 900,00 € in the
    delay. The first may have been there whole when the notice came, and #38 paid: nothing was due
    but the 30,00 €, if they were an instalment's. Undetermined."""
    p = _Payment(85_390, date(2025, 8, 12))
    p.allocate(amount=75_390)
    p.bank_return(date(2025, 8, 22), 85_390)
    q = _Payment(90_000, date(2025, 8, 25), name="Q")
    q.allocate()
    facts = _facts((*p.loaded(), *q.loaded()), ("2025-08-14", 15), date(2025, 9, 5))
    declared = Delta(ITEM, "accrued_interest", START, 3_000, "opening")
    result = _replay(dataclasses.replace(facts, deltas=(*facts.deltas, declared)))
    assert _outcome(result) == (
        "payment_date:2025-08-12:2025-08-12,nothing_due:2025-08-14:2025-08-20:paid_or_unpaid"
    )


def test_a_payment_allocated_again_may_have_come_beside_what_waited_of_it() -> None:
    """1 200,00 € of 2025-09-16, all allocated; the bank takes 50,00 € back on 2025-09-18, then
    150,00 € more, nothing being allocated, on 2025-09-22; the 1 000,00 € left are allocated after,
    of 2025-09-18 in the ledger. They pay the 925,35 € of #39; but the 150,00 €, here since the
    first day, may have paid 150,00 € of it, unpaid once gone, the 1 000,00 € having paid the rest.
    Undetermined, 18 890,92 - 187,34 €: « réglé » on 92b16be."""
    p = _Payment(120_000, date(2025, 9, 16))
    p.allocate()
    p.bank_return(date(2025, 9, 18), 5_000)
    p.bank_return(date(2025, 9, 22), 15_000)
    p.allocate()
    assert [(c.date.day, c.amount_minor, c.again) for c in p.loaded()] == [
        (16, 120_000, False),
        (18, 100_000, True),
    ]
    result = _replay(_facts(p.loaded(), ("2025-09-15", 8), date(2025, 9, 30), opening=1_956_047))
    assert _outcome(result) == "payment_date:2025-09-16:2025-09-16"
    assert result.totals()["total"] == 1_870_358
    # so does a refund of 1 000,00 € come back, the 200,00 € beside it refunded in the delay
    q = _Payment(120_000, date(2025, 9, 16))
    q.refund(date(2025, 9, 17), 100_000)
    q.sent_back(date(2025, 9, 19))
    q.allocate(amount=100_000)
    q.refund(date(2025, 9, 22), 20_000)
    result = _replay(_facts(q.loaded(), ("2025-09-15", 8), date(2025, 9, 30), opening=1_956_047))
    assert _outcome(result) == "payment_date:2025-09-16:2025-09-16"
    assert result.totals()["total"] == 1_870_358


def test_what_waited_between_two_bank_returns_may_have_been_there() -> None:
    """1 000,00 € of 2025-09-16, all allocated; the bank takes 300,00 € back on 2025-09-18, and the
    700,00 € left, waiting since, on 2025-09-22; 1 000,00 € of 2025-09-19. Were the 700,00 € here
    that day, the second paid 225,35 € of #39, 700,00 € of it unpaid on the last day, 2025-09-23;
    were they not, all of it. Undetermined, 18 890,92 - 187,34 €: at either end of the first nothing
    says it, nor does its first day alone."""
    p = _Payment(100_000, date(2025, 9, 16))
    p.allocate()
    p.bank_return(date(2025, 9, 18), 30_000)
    p.bank_return(date(2025, 9, 22), 70_000)
    q = _Payment(100_000, date(2025, 9, 19), name="Q")
    q.allocate()
    cash = (*p.loaded(), *q.loaded())
    result = _replay(_facts(cash, ("2025-09-15", 8), date(2025, 9, 30), opening=1_956_047))
    assert _outcome(result) == "payment_date:2025-09-16:2025-09-16"
    assert result.totals()["total"] == 1_870_358


def test_money_waiting_made_before_the_notice_may_be_paid_in_its_delay() -> None:
    """2 000,00 € of 2025-09-11, after #39 fell due and before the notice came, on another file; one
    cent returned on 2025-09-18, the rest pending here. There since 2025-09-11, nothing was due;
    dated 2025-09-18 by the ledger once allocated, it pays the arrears in the delay; or it never
    comes: the card says so, « réglé ou non »."""
    p = _Payment(200_000, date(2025, 9, 11))
    p.allocate(OTHER)
    p.bank_return(date(2025, 9, 18), 1)
    facts = _facts((), ("2025-09-15", 8), date(2025, 9, 30), opening=1_956_047)
    assert _outcome(_replay(dataclasses.replace(facts, pending=p.pending()))) == (
        "payment_pending:2025-09-11:matched,nothing_due:2025-09-15:2025-09-15:paid_or_unpaid"
    )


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
    """Its own dates (brief B3), and the day the ledger would date its allocation at the earliest:
    its last return from any file (`PendingMoney.not_before`). A return by our start says nothing
    more, a désimputation neither."""

    def days(p: _Payment) -> list[int]:
        (u,) = readings.uncertain(
            _own(p.loaded()), p.pending(), date(2025, 12, 1), start=START, receipt=None
        )
        return [(d - date(2025, 8, 31)).days for d in u.days]

    def paid(value: date | None = None, *back: tuple[str, int]) -> _Payment:
        p = _Payment(100_000, date(2025, 9, 10), value)
        for file, day in back:
            p.allocate(file)
            p.bank_return(date(2025, 9, day), 1_000)
        return p

    late = date(2025, 9, 20)
    assert days(paid()) == [10]
    assert days(paid(late)) == [10, 20]
    assert days(paid(None, (OTHER, 15))) == [10, 15]
    p = paid(None, (OTHER, 15))
    p.allocate()
    p.take_back()  # dated 2025-09-15 as its allocation, no return: as if never on this file
    assert [c.returned_on for c in p.loaded()] == [date(2025, 9, 15)]
    assert days(p) == [10, 15]
    assert days(paid(None, (FILE, 15))) == [10, 15]
    assert days(paid(None, (FILE, 15), (OTHER, 18))) == [10, 18]
    assert days(paid(None, (OTHER, 15), (FILE, 18))) == [10, 15, 18]
    assert days(paid(late, (OTHER, 25))) == [10, 20, 25]
    # by our start, on another file of the debtor's serviced from before
    p = _Payment(100_000, date(2025, 8, 1), other=date(2025, 7, 1))
    p.allocate(OTHER)
    p.bank_return(date(2025, 8, 5), 1_000)
    assert p.not_before == date(2025, 8, 5)
    assert days(p) == [-30]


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
        there = readings.in_time(_own(p.loaded()), date(2025, 8, 4))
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


@pytest.mark.parametrize("again", [False, True])
def test_a_payment_however_often_moved_is_read_twice(again: bool) -> None:
    """500,00 € taken back from the file five times, allocated again or not: 500,00 €, or nothing;
    each move is said. On f62b6ec, past three moves: `payment_moves_beyond_three`."""
    p = _Payment(50_000, date(2025, 9, 20))
    for _ in range(5):
        p.allocate()
        p.take_back()
        p.then(1)
    if again:
        p.allocate()
    _named, most, least = _read(p.loaded())
    assert (_money(most, LAST), _money(least, LAST)) == (50_000, 50_000 * again)
    facts = _facts(p.loaded(), ("2025-09-15", 8), date(2025, 9, 30), opening=1_956_047)
    result = _replay(facts)
    still = _Payment(50_000, date(2025, 9, 20))
    still.allocate()
    never = _replay(dataclasses.replace(facts, cash=still.loaded() if again else ()))
    assert _outcome(result) == _outcome(never) == "counted"
    assert result.totals() == never.totals()
    (note,) = [n.detail for n in result.notes if n.code == "payment_moved"]
    assert len(note.split(",")) == 4 + again


def test_a_move_names_the_payment_by_the_day_it_was_made() -> None:
    """500,00 € of 2025-09-18 on another file, 1,00 € returned by the bank on 2025-09-20; then here,
    where the ledger dates them that day, taken back and allocated here again: the note is of the
    payment of 2025-09-18."""
    p = _Payment(50_000, date(2025, 9, 18))
    p.allocate(OTHER)
    p.bank_return(date(2025, 9, 20), 100)
    p.allocate()
    p.take_back()
    p.allocate()
    assert {c.date for c in p.loaded()} == {date(2025, 9, 20)}
    result = _replay(_facts(p.loaded(), ("2025-09-15", 8), date(2025, 9, 30), opening=1_956_047))
    assert [n.date for n in result.notes if n.code == "payment_moved"] == [date(2025, 9, 18)]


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


# -- a refund come back unpaid: away from our account, or never paid to the debtor -----------------


def test_the_loader_says_when_a_refund_was_away() -> None:
    """100,00 € refunded on 2025-09-20, sent back on the 22nd; 50,00 € the same day, sent back on
    the 26th: what the bank had left never knew them (« never paid to the debtor »), the days each
    was away are given, one leaving the day the other comes back never set against it; and an
    allocation made since says which came back before it. One sent back the day it left was not
    away."""
    p = _Payment(50_000, date(2025, 9, 16))
    p.allocate(amount=10_000)
    p.refund(date(2025, 9, 20), 10_000)
    p.sent_back(date(2025, 9, 22))
    p.allocate(amount=5_000)
    p.refund(date(2025, 9, 22), 5_000)
    p.sent_back(date(2025, 9, 26))
    p.refund(date(2025, 9, 27), 2_000)
    p.sent_back(date(2025, 9, 27))
    p.allocate(amount=1_000)
    away = (
        (date(2025, 9, 20), date(2025, 9, 22), 10_000),
        (date(2025, 9, 22), date(2025, 9, 26), 5_000),
    )
    cash, (waits,), _valued = p._read()
    assert {(c.left, c.away) for c in cash} == {(((date(2025, 9, 16), 50_000),), away)}
    assert [c.came for c in cash] == [None, date(2025, 9, 22), date(2025, 9, 26)]
    assert (waits.left, waits.away) == (((date(2025, 9, 16), 50_000),), away)
    # gone for good the very day it was made: a step beside what it was
    q = _Payment(100_000, date(2025, 9, 16))
    q.allocate(amount=90_000)
    q.refund(date(2025, 9, 16), 10_000)
    assert q.loaded()[0].left == ((date(2025, 9, 16), 100_000), (date(2025, 9, 16), 90_000))
    # beside money gone for good, one step a day, which it never counts for
    p.bank_return(date(2025, 9, 29), 19_000)
    p.bank_return(date(2025, 9, 29), 1_000)
    (first, *_), _waits = p.facts()
    assert first.left == ((date(2025, 9, 16), 50_000), (date(2025, 9, 29), 30_000))
    assert first.away == away


@pytest.mark.parametrize("back", [26, 22, None])
def test_a_refund_away_while_another_payment_came_is_read_so(back: int | None) -> None:
    """500,00 € of 2025-09-16 waiting, 100,00 € of them refunded on 2025-09-20, sent back unpaid on
    the 26th, on the 22nd or never; 925,35 € of 2025-09-18, #39's sum. For the loan, the first left
    425,35 € for the second to pay, and 100,00 € of #39 unpaid once refunded, on 2025-09-23, the
    delay's last day; for another debt, #39 is paid. Undetermined: 18 890,92 - 187,34 € of #40's
    interest, échu since. On 92b16be only the refund never sent back was read so: « réglé »."""
    p = _Payment(50_000, date(2025, 9, 16))
    p.refund(date(2025, 9, 20), 10_000)
    if back:
        p.sent_back(date(2025, 9, back))
    q = _Payment(92_535, date(2025, 9, 18), name="Q")
    q.allocate()
    facts = _facts(q.loaded(), ("2025-09-15", 8), date(2025, 9, 30), opening=1_956_047)
    result = _replay(dataclasses.replace(facts, pending=p.pending()))
    assert _outcome(result) == "payment_pending:2025-09-16:matched"
    assert result.totals()["total"] == 1_870_358
    # nor when it left after the last day: whole on it, whoever it was for
    p = _Payment(50_000, date(2025, 9, 16))
    p.refund(date(2025, 9, 24), 10_000)
    p.sent_back(date(2025, 9, 26))
    result = _replay(dataclasses.replace(facts, pending=p.pending()))
    assert _outcome(result) == "acceleration_regularised"


def test_a_refund_come_back_may_pay_what_fell_due_while_it_was_away() -> None:
    """1 000,00 € of 2025-09-01, all refunded on 2025-09-05 and back on 2025-09-12, then on another
    file; the bank takes 100,00 € of them back on 2025-10-02, whence the ledger would date the rest.
    #39 fell due on 2025-09-10: of 2025-09-01 they leave it, unpaid by the delay (2025-09-15 to 23);
    come back on the 12th they paid it, and the notice found nothing due. Undetermined, 19 560,47 +
    68,46 €."""
    p = _Payment(100_000, date(2025, 9, 1))
    p.refund(date(2025, 9, 5), 100_000)
    p.sent_back(date(2025, 9, 12))
    p.allocate(OTHER)
    p.bank_return(date(2025, 10, 2), 10_000)
    facts = _facts((), ("2025-09-15", 8), date(2025, 9, 30), opening=1_956_047)
    result = _replay(dataclasses.replace(facts, pending=p.pending()))
    assert _outcome(result) == (
        "payment_pending:2025-09-01:matched,nothing_due:2025-09-15:2025-09-15:unpaid"
    )
    assert result.totals()["total"] == 1_962_893


def test_a_refund_come_back_in_the_delay_may_have_paid_the_arrears_then() -> None:
    """925,35 € of 2025-09-12 waiting, all of it refunded the next day and back on 2025-09-18, in
    the notice's delay (2025-09-15 to 23); 1,00 € refunded again on the 19th and back on the 25th,
    the day the ledger would date it all. There from the first day, nothing was due; from the 18th,
    it paid #39 in the delay: « réglé » is among the words, though no date of the payment is in
    it."""
    p = _Payment(92_535, date(2025, 9, 12))
    p.refund(date(2025, 9, 13), 92_535)
    p.sent_back(date(2025, 9, 18))
    p.refund(date(2025, 9, 19), 100)
    p.sent_back(date(2025, 9, 25))
    facts = _facts((), ("2025-09-15", 8), date(2025, 9, 30), opening=1_956_047)
    result = _replay(dataclasses.replace(facts, pending=p.pending()))
    assert _outcome(result) == (
        "payment_pending:2025-09-12:matched,nothing_due:2025-09-15:2025-09-15:paid_or_unpaid"
    )


def test_money_waiting_before_a_refund_came_back_is_of_that_day_since() -> None:
    """300,00 € of 2025-09-01, 100,00 € of them allocated, 200,00 € refunded on 2025-09-11, back on
    2025-09-15, the day the notice came, then allocated; 1 250,00 € of 2025-09-12. The seller's
    200,00 € of older interest and #39's 925,35 € are claimed: with the first at the most or at the
    least, the second paid the rest and nothing was due. But 100,00 € more of the first may have
    waited here from its day: with them the interest was paid, and 324,65 € of the second found
    nothing; allocated since as of 2025-09-15, they left 100,00 € unpaid when the notice came, paid
    that day. Undetermined, 19 828,93 - 1 125,35 = 18 703,58 €; on 92b16be « aucune échéance […]
    impayée », 18 890,92 €."""
    p = _Payment(30_000, date(2025, 9, 1))
    p.allocate(amount=10_000)
    p.refund(date(2025, 9, 11), 20_000)
    p.sent_back(date(2025, 9, 15))
    p.allocate()
    q = _Payment(125_000, date(2025, 9, 12), name="Q")
    q.allocate()
    facts = _facts(
        (*p.loaded(), *q.loaded()), ("2025-09-15", 8), date(2025, 9, 30), opening=1_956_047
    )
    older = Delta(ITEM, "contractual_interest", START, 20_000, "opening")
    result = _replay(dataclasses.replace(facts, deltas=(*facts.deltas, older)))
    assert _outcome(result) == (
        "payment_date:2025-09-01:2025-09-01:sent_back,"
        "nothing_due:2025-09-15:2025-09-15:paid_or_unpaid"
    )
    assert result.totals()["total"] == 1_870_358


@pytest.mark.parametrize(
    ("days", "last", "read"),
    [
        # a delay to 2025-08-26: paid in it, or nothing due when the notice came
        (15, date(2025, 9, 10), "nothing_due:2025-08-11:2025-08-20:paid_or_unpaid"),
        # one ended before our start, where the seller's undated payments may decide too
        (
            5,
            date(2025, 9, 10),
            "before_servicing_start:2025-08-18,nothing_due:2025-08-11:2025-08-11:paid_or_unpaid",
        ),
    ],
)
def test_a_refund_come_back_before_our_start_is_read_the_day_it_did(
    days: int, last: date, read: str
) -> None:
    """853,90 € of 2025-08-01, 500,00 € refunded on 2025-08-05, sent back on 2025-08-14, then
    allocated: the ledger dates it all on our start, 2025-08-20. #38's 853,90 € due since
    2025-08-10, the notice received on 2025-08-11: the 500,00 € were away. On 92b16be it was all
    read on 2025-08-01: « aucune échéance […] impayée » by the first delay."""
    p = _Payment(85_390, date(2025, 8, 1))
    p.refund(date(2025, 8, 5), 50_000)
    p.sent_back(date(2025, 8, 14))
    p.allocate()
    (c,) = p.loaded()
    assert (c.date, c.made_on(START)) == (START, date(2025, 8, 14))
    result = _replay(_facts(p.loaded(), ("2025-08-11", days), last))
    assert _outcome(result) == f"payment_date:2025-08-01:2025-08-01:sent_back,{read}"
    # allocated again since a bank return, it is of the return's day, not of the refund's
    r = _Payment(92_535, date(2025, 9, 5))
    r.refund(date(2025, 9, 8), 50_000)
    r.sent_back(date(2025, 9, 12))
    r.allocate()
    r.bank_return(date(2025, 9, 14), 1)
    r.allocate()
    assert [c.made_on(START).day for c in r.loaded()] == [12, 14]
    # allocated before it was refunded, what it holds is read from its first day
    q = _Payment(85_390, date(2025, 8, 1))
    q.allocate(amount=35_390)
    q.refund(date(2025, 8, 5), 50_000)
    q.sent_back(date(2025, 8, 14))
    q.allocate()
    assert [c.made_on(START).day for c in q.loaded()] == [1, 14]


def test_a_payment_allocated_again_since_a_bank_return_is_of_the_return_s_day() -> None:
    """925,35 € of 2025-09-05, 500,00 € of them refunded on 2025-09-08 and back on 2025-09-12, all
    allocated; 0,01 € returned on 2025-09-14, the rest allocated again; 925,35 € of 2025-09-18. The
    notice of 2025-09-15 found 0,01 € unpaid of #39, whichever day the first is read; paid since:
    « réglé », #39 alone paid: 19 560,47 + 68,46 + 65,46 + 62,45 + 59,43 - 925,35 €. Read as of the
    12th again, it was undetermined, 18 703,58 €."""
    p = _Payment(92_535, date(2025, 9, 5))
    p.refund(date(2025, 9, 8), 50_000)
    p.sent_back(date(2025, 9, 12))
    p.allocate()
    p.bank_return(date(2025, 9, 14), 1)
    p.allocate()
    q = _Payment(92_535, date(2025, 9, 18), name="Q")
    q.allocate()
    cash = (*p.loaded(), *(dataclasses.replace(c, order="~" + c.order) for c in q.loaded()))
    result = _replay(_facts(cash, ("2025-09-15", 8), date(2025, 9, 30), opening=1_956_047))
    assert _outcome(result) == "acceleration_regularised"
    assert result.totals()["total"] == 1_889_092


def test_the_most_that_was_there_on_a_day_is_dated_as_late_as_it_may_have_come() -> None:
    """What bounds the words of an undetermined acceleration (`readings.most_there`): of each
    payment made by a day, what the file held on the later of its dates, the rest on the last day it
    may have come; a netting there then; nothing else."""

    def there(
        p: _Payment | tuple[CashEvent, ...], day: int, by: int | None = None, *, waits: bool = True
    ) -> list[tuple[int, int]]:
        cash, pending = (p, ()) if isinstance(p, tuple) else (p.loaded(), p.pending())
        on = date(2025, 9, day)
        most = readings.most_there(
            _own(cash), pending if waits else (), on, date(2025, 9, by) if by else on
        )
        return [(c.date.day, c.amount_minor) for c in most]

    # 600,00 € of two dates here, 400,00 € waiting: 300,00 € left on the 20th, none stood
    p = _Payment(100_000, date(2025, 9, 16), date(2025, 9, 12))
    p.allocate(amount=60_000)
    assert there(p, 17, 11) == []
    assert there(p, 17, 15) == [(12, 60_000), (12, 40_000)]
    assert there(p, 17) == [(16, 60_000), (16, 40_000)]
    p.bank_return(date(2025, 9, 20), 30_000)
    p.allocate(amount=50_000)
    assert there(p, 19) == [(16, 60_000), (16, 40_000)]
    # 500,00 € allocated again are the ledger's of the 20th, the 200,00 € waiting would be too; put
    # elsewhere, the file held 600,00 € of it at once before
    assert there(p, 23) == [(20, 50_000), (20, 20_000)]
    assert there(p, 23, waits=False) == [(20, 50_000), (20, 10_000)]
    # one of another file since: the day the ledger would date it, when the file may have it
    q = _Payment(10_000, date(2025, 9, 16))
    q.allocate(OTHER)
    q.bank_return(date(2025, 9, 20), 1)
    assert there(q, 19) == [(16, 10_000)]
    assert there(q, 23) == [(20, 9_999)]
    # nettings, by their days
    net = CashEvent("N", date(2025, 9, 15), 500, "netting", returned_on=date(2025, 9, 20))
    assert [there((net,), day) for day in (14, 15, 19, 20)] == [[], [(15, 500)], [(15, 500)], []]
    # the oldest first, whatever came first in the ledger
    cash = tuple(CashEvent(x, date(2025, 9, d), d) for x, d in (("B", 16), ("A", 18)))
    assert there(cash, 23) == [(16, 16), (18, 18)]
    # each part names what the payment does: any debt where some of it waits, or where its
    # allocations name different ones
    r = _Payment(100_000, date(2025, 9, 16))
    r.allocate(amount=60_000)

    def names(*of: str) -> set[tuple[str, ...]]:
        cash = [
            dataclasses.replace(c, designation=(x,)) for c, x in zip(r.loaded(), of, strict=True)
        ]
        day = date(2025, 9, 23)
        return {c.designation for c in readings.most_there(cash, r.pending(), day, day)}

    assert names("FEE") == {(readings.ANY,)}
    r.allocate()
    assert (names("FEE", "FEE"), names("FEE", ITEM)) == ({("FEE",)}, {(readings.ANY,)})


def test_when_a_payment_was_booked_and_what_of_it_was_gone() -> None:
    """`readings.booked_by`: the first and the last day a payment made by a day may have been booked
    by then, each with its place that day, and all of it once some was gone by the day read."""

    def booked(p: _Payment, day: int, by: int, *, waits: bool = True) -> tuple[int, int, int]:
        cash, pending = _own(p.loaded()), p.pending() if waits else ()
        found = readings.booked_by(cash, pending, date(2025, 9, day), date(2025, 9, by))
        ((first, last, gone),) = found.values()
        orders = sorted(c.order for c in cash) or ["~"]
        assert (first[1], last[1]) == (orders[0], orders[-1])
        return first[0].day, last[0].day, gone

    p = _Payment(100_000, date(2025, 9, 16), date(2025, 9, 12))
    p.allocate(amount=60_000)
    assert booked(p, 15, 14) == (12, 12, 0)
    assert booked(p, 16, 16) == (12, 16, 0)
    p.bank_return(date(2025, 9, 20), 30_000)
    p.allocate(amount=50_000)
    assert booked(p, 19, 19) == (12, 16, 0)
    assert booked(p, 20, 19) == (12, 16, 100_000)
    assert booked(p, 20, 20) == booked(p, 23, 23) == (12, 20, 100_000)
    # taken back from the file, it may have been elsewhere since
    q = _Payment(5_000, date(2025, 9, 16))
    q.allocate()
    q.take_back()
    assert booked(q, 16, 16) == (16, 16, 5_000)
    # a refund away until it came back
    r = _Payment(5_000, date(2025, 9, 16))
    r.refund(date(2025, 9, 18), 1_000)
    r.sent_back(date(2025, 9, 21))
    assert [booked(r, day, day) for day in (17, 18, 20, 21)] == [
        (16, 16, 0),
        (16, 18, 5_000),
        (16, 18, 5_000),
        (16, 21, 5_000),
    ]


def test_a_payment_is_made_on_one_of_its_dates_for_the_receipt_and_the_delay() -> None:
    """`readings.on_one_day`, the receipt on 2025-09-15: a payment dated on each side of it, on one
    day in turn; one wholly before or since, on both; what the bank's return dates, on its day."""

    def paid(name: str, *days: int, on: int | None = None) -> CashEvent:
        booking, value = (date(2025, 9, d) for d in days)
        day = min(booking, value) if on is None else date(2025, 9, on)
        return CashEvent(name, day, 1, payment_id=name[0], order=name, booking=booking, value=value)

    cash = [paid("A", 16, 14), paid("B", 13, 15), paid("B2", 13, 15, on=17), paid("C", 11, 14)]
    cash.append(paid("D", 15, 16))
    waits = [PendingMoney("E", "matched", 1, date(2025, 9, 20), date(2025, 9, 12))]
    found = [
        [
            *("/".join(str(d.day) for d in dict.fromkeys((c.date, *c.days()))) for c in some),
            *("/".join(str(d.day) for d in p.days()) for p in pending),
        ]
        for some, pending in readings.on_one_day(cash, waits, date(2025, 9, 15))
    ]
    assert found == [
        [a, b, f"17/{b}", "11/14", "15/16", e]
        for a in ("14", "16")
        for b in ("13", "15")
        for e in ("12", "20")
    ]


def test_a_payment_whose_refund_came_back_is_named_so() -> None:
    """What names it: a refund come back when nothing left it for good, whatever its dates; what
    left it for good, or was taken back or waits, first."""
    for value, dates in ((None, "2025-09-05:2025-09-05"), (6, "2025-09-05:2025-09-06")):
        p = _Payment(200_000, date(2025, 9, 5), date(2025, 9, value) if value else None)
        p.allocate(amount=100_000)
        p.refund(date(2025, 9, 8), 100_000)
        p.sent_back(date(2025, 9, 18))
        p.allocate()
        assert _read(p.loaded())[0] == [f"payment_date:{dates}:sent_back"]
        p.bank_return(date(2025, 9, 25), 1)
        p.allocate()
        assert _read(p.loaded())[0] == [f"payment_date:{dates}" + (":part" if value else "")]
    # on each side of the last day, a part waiting; then, taken back, the ledger dates it all since
    p = _Payment(100_000, date(2025, 9, 25), date(2025, 9, 22))
    p.allocate(amount=50_000)
    p.refund(date(2025, 9, 26), 10_000)
    p.sent_back(date(2025, 9, 27))
    assert _read(p.loaded(), p.pending())[0] == ["payment_date:2025-09-25:2025-09-22:pending"]
    p.take_back()
    p.allocate(amount=50_000)
    assert _read(p.loaded(), p.pending())[0] == ["payment_taken_back:2025-09-22"]


# -- several debts ---------------------------------------------------------------------------------


@pytest.mark.parametrize("first", ["after_principal", "before_principal"])
def test_a_payment_allocated_in_steps_under_two_policies_is_read_by_each(first: str) -> None:
    """925,35 € of 2025-09-18, #39's sum, allocated in two steps, 460,00 € then 465,35 €, under two
    policies; the opening owes 100,00 € of contractual indemnity too. What is paid under
    `before_principal` pays the indemnity first: 100,00 € of #39 unpaid, but on the instalments
    first. Undetermined, 19 660,47 - 925,35 + 68,46 = 18 803,58 €; as one payment under
    `after_principal`, #39 was said paid (mutant M17 of `own_dates`)."""
    p = _Payment(92_535, date(2025, 9, 18))
    p.allocate(amount=46_000)
    p.allocate()
    second = "before_principal" if first == "after_principal" else "after_principal"
    cash = [
        dataclasses.replace(c, policy={"accessory_rank": rank, "unclassified": "last"})
        for c, rank in zip(p.loaded(), (first, second), strict=True)
    ]
    assert len(_own(cash)) == 2
    facts = _facts(cash, ("2025-09-15", 8), date(2025, 9, 30), opening=1_956_047)
    owed = Delta(ITEM, "contractual_indemnity", START, 10_000, "opening")
    result = _replay(dataclasses.replace(facts, deltas=(*facts.deltas, owed)))
    assert _outcome(result) == "imputation:2025-09-23"
    assert result.totals()["total"] == 1_880_358


def test_the_allocations_of_a_payment_held_at_once_are_one_on_the_file_s_debts() -> None:
    """One payment, one order of the debts, whatever its allocations (`own_dates`): those the file
    held at once, naming the same debts; what it held in turn, or an allocation naming others, is
    apart."""
    p = _Payment(60_000, date(2025, 9, 16), shares=(1, 1, 1))
    p.allocate()
    one = [("P00", 60_000)]
    assert [(c.id, c.amount_minor) for c in _own(p.loaded())] == one
    p.bank_return(date(2025, 9, 20), 10_000)
    p.allocate()
    assert [(c.id, c.amount_minor) for c in _own(p.loaded())] == [*one, ("P06", 50_000)]
    first, *others = p.loaded()
    named = [dataclasses.replace(first, designation=("A",)), *others]
    assert [c.amount_minor for c in _own(named)] == [20_000, 40_000, 50_000]


def _and_a_fee(facts: Facts) -> Facts:
    """500,00 € of another debt, due at our start."""
    return _with_debts(facts, ("FEE", date(2025, 8, 1), 50_000))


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


def test_a_payment_whose_allocations_name_different_debts_names_any_at_the_most() -> None:
    """1 000,00 € of 2025-09-16 allocated naming the fee, taken back, then one cent of it naming the
    loan, the rest on another file: at the most it may have paid either, #39 (925,35 €) or the
    fee."""
    p = _Payment(100_000, date(2025, 9, 16))
    p.allocate()
    p.take_back()
    p.allocate(amount=1)
    p.allocate(OTHER)
    first, again = p.loaded()
    cash = [
        dataclasses.replace(first, designation=("FEE",)),
        dataclasses.replace(again, designation=(ITEM,)),
    ]
    file = _facts((), ("2025-09-15", 8), date(2025, 9, 30), opening=1_956_047)
    facts = dataclasses.replace(_and_a_fee(file), cash=tuple(cash))
    _named, (most,), _least = _read(cash)
    assert (most.amount_minor, most.designation) == (100_000, (readings.ANY,))
    tokens = "payment_taken_back:2025-09-16,several_debts_imputation:2025-09-23"
    assert _outcome(_replay(facts)) == tokens


@pytest.mark.parametrize("here", [10_000, 60_000])
def test_money_waiting_may_pay_a_debt_not_due_yet(here: int) -> None:
    """600,00 € of 2025-09-05 naming a fee of 500,00 € due on 2025-10-15, the loan owing 600,00 € of
    late interest; 925,35 € of 2025-09-12 naming the fee too. With the whole 600,00 € allocated, the
    fee takes 500,00 € of it, the 925,35 € go to the loan and, on the notice's instalments first,
    pay #39. With 100,00 € allocated and 500,00 € waiting, these were read on the debts due only,
    the late interest: « counted », 21 032,72 €. Undetermined alike, that less 1 329,14 €."""
    first = _Payment(60_000, date(2025, 9, 5))
    first.allocate(amount=here)
    second = _Payment(92_535, date(2025, 9, 12), name="Q")
    second.allocate()
    file = _facts((), ("2025-09-15", 8), date(2025, 9, 30), opening=1_956_047)
    file = _with_debts(file, ("FEE", date(2025, 10, 15), 50_000))
    cash = (*first.loaded(), *second.loaded())
    late = Delta(ITEM, "late_interest", START, 60_000, "opening")
    facts = dataclasses.replace(
        file,
        cash=tuple(dataclasses.replace(c, designation=("FEE",)) for c in cash),
        pending=first.pending(),
        deltas=(*file.deltas, late),
    )
    tokens = "imputation:2025-09-23,nothing_due:2025-09-15:2025-09-15:unpaid"
    if first.free:
        tokens = f"payment_pending:2025-09-05:matched,several_debts_imputation:2025-09-23,{tokens}"
    result = _replay(facts)
    assert _outcome(result) == tokens
    assert result.totals()["total"] == (1_970_358 if first.free else 1_920_358)


@pytest.mark.parametrize(
    ("paid", "names", "fees", "paid_since", "said"),
    [
        # 100,00 € of it the fee's: at most 825,35 € were #39's when the notice came
        (92_535, ("FEE",), (10_000,), 70_000, "acceleration_regularised"),
        (92_535, ("FEE",), (10_000,), 69_999, "counted"),
        # to the cent; owed by two debts it names, shared or not
        (102_534, ("FEE",), (10_000,), 70_000, "acceleration_regularised"),
        (102_535, ("FEE",), (10_000,), 70_000, None),
        (102_534, ("FEE", "FEE-2"), (6_000, 4_000), 70_000, "acceleration_regularised"),
        (102_535, ("FEE", "FEE-2"), (6_000, 4_000), 70_000, None),
        # naming the loan too, or no debt, it may have paid #39 first
        (92_535, ("FEE", ITEM), (10_000,), 70_000, None),
        (92_535, (), (10_000,), 70_000, None),
    ],
)
def test_what_a_payment_owes_the_debt_it_names_never_paid_the_loan(
    paid: int, names: tuple[str, ...], fees: tuple[int, ...], paid_since: int, said: str | None
) -> None:
    """new:card-leaves-a-cause-possible-that-no-history-gives, in a file of several debts: fees due
    on 2025-09-01; a payment of 2025-09-12 naming them, 600,00 € of it taken back by the bank on
    2025-09-17, the rest allocated again; another of 2025-09-18 on the loan. Received on 2025-09-15,
    8 days, the notice found nothing due only if what the payment left the fees was #39's 925,35 €
    (C. civ. 1342-10). On f0e8b38 « aucune échéance n'était impayée » was said possible in each
    (18 703,58 €) but where it counts; paid by the delay's end in every history, it is « réglé »:
    19 816,27 - 925,35 €."""
    p, q = _Payment(paid, date(2025, 9, 12)), _Payment(paid_since, date(2025, 9, 18), name="Q")
    p.allocate()
    p.bank_return(date(2025, 9, 17), 60_000)
    p.allocate()
    q.allocate()
    facts = _with_debts(
        _facts(p.loaded(), ("2025-09-15", 8), date(2025, 9, 30), opening=1_956_047),
        *((f"FEE{'-2' * k}", date(2025, 9, 1), minor) for k, minor in enumerate(fees)),
        names=names,
    )
    more = (dataclasses.replace(c, designation=(ITEM,), order="~" + c.order) for c in q.loaded())
    result = _replay(dataclasses.replace(facts, cash=(*facts.cash, *more)))
    if said is not None:
        assert _outcome(result) == said
    else:
        assert "nothing_due:2025-09-15:2025-09-15:paid_or_unpaid" in _outcome(result)
        assert result.totals()["total"] == 1_870_358
    if said == "acceleration_regularised":
        assert result.totals()["total"] == 1_889_092


@pytest.mark.parametrize("taken", [False, True])
def test_money_gone_may_have_sent_another_payment_to_the_loan(taken: bool) -> None:
    """500,00 € of 2025-09-16, naming the fee of 500,00 €, paid it; 1 000,00 € of 2025-09-18, naming
    it too, then paid the loan and #39 (925,35 €); the bank took the first back on 2025-09-19: the
    arrears were paid. Taken back from the file since, the first may have been there or not: neither
    end has it (nothing is left of it on the last day), and without it the arrears stay unpaid
    (`Uncertain.may`): undetermined, never counted."""
    p = _Payment(50_000, date(2025, 9, 16))
    p.allocate()
    if taken:
        p.take_back()
    p.bank_return(date(2025, 9, 19), 50_000)
    q = _Payment(100_000, date(2025, 9, 18), name="Q")
    q.allocate()
    fee = ("FEE", date(2025, 8, 1), 50_000)
    outcome = "payment_taken_back:2025-09-16" if taken else "acceleration_regularised"
    for cash, stated in ((q.loaded(), "counted"), ((*p.loaded(), *q.loaded()), outcome)):
        file = _facts(cash, ("2025-09-15", 8), date(2025, 9, 30), opening=1_956_047)
        assert _outcome(_replay(_with_debts(file, fee, names=("FEE",)))) == stated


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
    them, returned by our start: booked side by side where the last one was posted, as the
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
        p.bank_return(date(2025, 8, 18), 180_000)
        paid = (dataclasses.replace(c, designation=("A",)) for c in q.loaded())
        file = _facts((), ("2025-09-17", 15), date(2025, 10, 5), opening=opening)
        owed = ("A", date(2025, 8, 1), 80_000), ("B", date(2025, 8, 1), 80_000)
        facts = dataclasses.replace(_with_debts(file, *owed), cash=(*p.loaded()[::-1], *paid))
        result = _replay(facts)
        assert _outcome(result) == "counted"
        views.append((result.charges, result.lines, result.balances, result.totals()))
        assert [c.cash_id for c in result.cash] == ["Q00", *(f"P0{k}" for k in range(len(shares)))]
    assert views[0] == views[1] == views[2]
    if opening == 1_956_047:
        assert views[0][-1]["total"] == 2_224_221


def test_allocations_naming_two_debts_gone_by_our_start_are_replayed_together(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """600,00 € of 2025-08-14 in two allocations, one naming A, returned by our start, 600,00 €
    posted between them or before: the same outcome and the same three replays."""
    calls = _counting(monkeypatch)
    seen = []
    for wait in (0, 1):
        q = _Payment(60_000, date(2025, 8, 14), name="Q")
        p = _Payment(60_000, date(2025, 8, 14), shares=(1, 1))
        q.clock += timedelta(seconds=30)
        p.then(wait)
        q.allocate()
        p.allocate()
        assert [e.id for e in sorted((*p.entries, *q.entries), key=lambda e: e.posted_at)] == (
            ["Q00", "P00", "P01"] if wait else ["P00", "Q00", "P01"]
        )
        p.bank_return(date(2025, 8, 18), 60_000)
        last = _Payment(10_000, date(2025, 9, 20), name="S")
        last.allocate()
        first, second = p.loaded()
        cash = (
            dataclasses.replace(first, designation=("A",)),
            second,
            *q.loaded(),
            *(dataclasses.replace(c, designation=(ITEM,)) for c in last.loaded()),
        )
        file = _facts((), ("2025-09-17", 15), date(2025, 10, 5), opening=1_976_047)
        owed = ("A", date(2025, 8, 1), 80_000), ("B", date(2025, 8, 1), 30_000)
        calls.clear()
        outcome = _outcome(_replay(dataclasses.replace(_with_debts(file, *owed), cash=cash)))
        seen.append((outcome, len(calls)))
    assert seen == [("counted", 3)] * 2


def test_a_return_by_our_start_gives_money_pending_no_other_day(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """1 000,00 € of 2025-08-05 on another file of the debtor's serviced from 2025-07-01, returned
    for 10,00 € on 2025-08-18, waiting: there before our start whichever day the ledger would date
    it, so two readings, not three."""
    calls = _counting(monkeypatch)
    p = _Payment(100_000, date(2025, 8, 5), other=date(2025, 7, 1))
    p.allocate(OTHER)
    p.bank_return(date(2025, 8, 18), 1_000)
    file = _facts((), ("2025-09-17", 15), date(2025, 10, 5))
    result = _replay(dataclasses.replace(file, pending=p.pending()))
    assert (_outcome(result), len(calls)) == ("counted", 2)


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


def test_what_a_return_left_is_not_what_was_there_before() -> None:
    """What the file held at once is one on its debts; what the bank left of it, allocated again
    since, another, on the debts due then. Beside 300,00 € due: 500,00 € of 2025-09-16, 100,00 €
    returned the next day, 400,00 € allocated again; 600,00 € of 2025-09-16. The 500,00 € on the
    300,00 first, the 600,00 € went on the loan, the 400,00 € on the loan then: #39's 925,35 € paid.
    As one for both, 700,00 € on the loan, or 825,35 €: never. The ways to divide the three at the
    two ends are more than an acceleration reads: undetermined all the same, 18 928,93 €."""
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
    assert _outcome(result) == "readings_beyond_budget:15"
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
