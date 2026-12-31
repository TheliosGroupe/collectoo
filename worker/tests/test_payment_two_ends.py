"""M3b-3 review round 12: a payment, whatever became of it, is read at two ends (`engine.readings`);
what they give is what every history of the file gives.

A file of a few cents whose payments were allocated in steps, taken back, put on another file, put
back, returned by the bank in part, refunded, or still wait (`test_payment_allocations._Payment`:
the ledger's own functions, read by the engine's loader) is replayed by the engine, and by brute
force here: each payment on each of its lawful dates, at any amount the file may have held of it on
each day, falling only by what the bank took back; each divided among the debts it may pay in every
way, to the cent; the notice's instalments by the pack's order, or first. Nothing of it comes from
`engine.readings` or `engine.debts`."""

from __future__ import annotations

import dataclasses
import itertools
import math
import random
from collections import Counter
from collections.abc import Callable, Iterator, Mapping, Sequence
from datetime import date, timedelta
from typing import Any, NamedTuple

import pytest
from hypothesis import assume, example, given, settings
from hypothesis import strategies as st
from test_engine_debts import _file
from test_engine_readings import _acc, _counting, _notice
from test_payment_allocations import FILE, OTHER, _Payment

from collectoo_worker.engine import debts, readings, replay
from collectoo_worker.engine.facts import (
    CashEvent,
    Delta,
    Facts,
    Item,
    PendingMoney,
    ScheduleLine,
)

LOAN = "PRO-2022-7"
START = date(2025, 8, 20)
DAY = timedelta(days=1)
#: More divisions than this, or histories of a file, are not all tried: the file is left, or as many
#: of its histories drawn.
DIVISIONS, HISTORIES = 400_000, 400
#: The day it left, for money that stayed.
NEVER = 999


class _Due(NamedTuple):
    """An instalment: its due day, counted from our start, its capital and interest."""

    day: int
    capital: int
    interest: int = 0


class _Debt(NamedTuple):
    """Another debt of the file: what it owes at our start, the day it falls due (None: due) or the
    instalments it owes beside."""

    owed: int
    due: int | None = None
    lines: tuple[_Due, ...] | None = None


class _Older(NamedTuple):
    """What the loan owed before its instalments, in the pack's order."""

    interest: int
    late: int
    indemnity: int
    capital: int


@dataclasses.dataclass(frozen=True)
class _Known:
    """A payment as the loader reads it, the debts the debtor named, and whether what waits of it is
    matched to the file."""

    pay: _Payment
    named: tuple[str, ...]
    order: str
    shown: bool

    @property
    def waits(self) -> int:
        return max(self.pay.free, 0) if self.shown else 0

    @property
    def held(self) -> int:
        """The most the file held of it at once, but for what was taken back from it."""
        pay = self.pay
        ended = {e.reverses: e.key or "" for e in pay.entries if e.reverses}
        kept = {i for i in pay.file if not ended.get(i, "").startswith("unalloc:")}
        return max((sum(pay.minor[i] for i in s & kept) for s in pay.held), default=0)


class _Small(NamedTuple):
    older: _Older
    lines: tuple[_Due, ...]
    others: Mapping[str, _Debt]
    pays: tuple[_Known, ...]
    receipt: int
    last: int
    acceleration: int


class _Piece(NamedTuple):
    """A part of a payment in one of its histories: the day it came, the day it left, its place."""

    day: int
    left: int  # NEVER: it stayed
    amount: int
    order: str
    named: tuple[str, ...]


def _on(n: int) -> date:
    return START + timedelta(days=n)


def _since(day: date) -> int:
    return (day - START).days


# -- the file --------------------------------------------------------------------------------------

#: What happens to a payment: drawn, the days that matter, the acceleration's.
type _Lived = Callable[[random.Random, _Payment, Sequence[int], int], None]


def _drawn(
    rnd: random.Random, lived: _Lived | None = None, *, on_start: bool = False, early: bool = False
) -> _Small:
    """A loan, its notice and its acceleration, up to two other debts, one to three payments, some
    of whose histories are `lived` (`_lived` unless given); `on_start`: another loan has an
    instalment due on our start itself, its interest too, no line of its opening; `early`: the
    loan's instalments fall due from before our start on, no interest of the opening theirs."""
    first_day, own = (-6 if early else 1), early
    days = sorted(rnd.sample(range(first_day, 18), rnd.choice([1, 2, 2, 3])))
    most = rnd.choice([3, 4, 6])
    lines = tuple(_Due(d, rnd.randint(0, most), rnd.choice([0, 0, 1, 2])) for d in days)
    if own:
        lines = tuple(x._replace(interest=0) if x.day < 0 else x for x in lines)
    older = _Older(*(rnd.choice([0, 0, 1, 2]) for _ in range(4)))
    receipt = rnd.randint(max(1, days[0] - 1), 18)
    last = receipt + rnd.choice([4, 5, 7])
    early = own or on_start or rnd.random() < 0.3
    others: dict[str, _Debt] = {}
    for name in ("X", "Y")[: rnd.choice([1, 1, 2] if on_start else [0, 0, 1, 1, 2])]:
        first = on_start and not others
        if first or rnd.random() < 0.3:
            free = [d for d in range(-7 if early else 1, 26) if d]
            own = sorted(rnd.sample(free, rnd.randint(1, 2)))
            owed, due = rnd.randint(0, 3), [_Due(d, rnd.randint(1, most), 0) for d in own]
            if first:
                due = sorted([*due, _Due(0, rnd.randint(0, 3), rnd.randint(1, 3))])
            others[name] = _Debt(owed, None, tuple(due))
        else:
            others[name] = _Debt(
                rnd.randint(1, most + 1), rnd.choice([None, -3, rnd.randint(1, 28)])
            )
    marks = [*days, receipt - 1, receipt, receipt + 1, last - 1, last, last + 1]
    acceleration, whole = last + rnd.randint(1, 5), rnd.random() < 0.2
    pays = []
    for k in range(rnd.choice([1, 1, 2, 2, 3])):
        booking = rnd.choice(marks) if rnd.random() < 0.4 else rnd.randint(1, last + 1)
        if early and rnd.random() < 0.6:
            booking = -rnd.randint(1, 8)
        value = booking + rnd.choice([1, 1, 2, 3, -1, -2, 5, 8])
        if rnd.random() < 0.6 or value < (-9 if early else 1) or value == 0:
            value = booking
        paid = _Payment(rnd.randint(1, 8), _on(booking), _on(value), name=f"P{k}")
        names = [LOAN, *others]
        named: list[tuple[str, ...]] = [(), (), (rnd.choice(names),)]
        if others:
            named += [tuple(rnd.sample(names, 2)), tuple(names)]
        if whole or rnd.random() < 0.25:
            paid.allocate(FILE)
        else:
            (lived or _lived)(rnd, paid, marks, acceleration)
        order = f"{rnd.randint(0, 9)}{k} "
        pays.append(_Known(paid, rnd.choice(named), order, rnd.random() < 0.9))
    kept = tuple(p for p in pays if FILE in p.pay.file.values() or p.waits)
    return _Small(older, lines, others, kept, receipt, last, acceleration)


def _lived(rnd: random.Random, paid: _Payment, marks: Sequence[int], after: int) -> None:
    """One to six steps: allocated here or on another file, whole or in part; taken back; returned
    by the bank or refunded, in part or whole, on a day the bank gives in order."""
    returned = paid.booking
    for _ in range(rnd.randint(1, 6)):
        step = rnd.choices(["allocate", "take back", "return", "refund"], [5, 3, 2, 1])[0]
        file = rnd.choice([FILE, FILE, OTHER])
        if step == "allocate" and paid.free > 0:
            paid.allocate(file, paid.free if rnd.random() < 0.5 else rnd.randint(1, paid.free))
        elif step == "take back" and paid.live(file):
            paid.take_back(file)
        elif step in ("return", "refund") and paid.back < paid.amount:
            day = rnd.choice(marks) if rnd.random() < 0.6 else after + rnd.randint(1, 6)
            if (made := _since(paid.booking)) < 0 and rnd.random() < 0.4:
                day = rnd.randint(made, 0)
            returned, left = max(returned, _on(day)), paid.amount - paid.back
            if step == "return":
                paid.bank_return(returned, left if rnd.random() < 0.3 else rnd.randint(1, left))
            elif paid.free > 0:
                paid.refund(returned, rnd.randint(1, paid.free))


def _sent_back(rnd: random.Random, paid: _Payment, marks: Sequence[int], after: int) -> None:
    """A part of it here or on another file, or none; the rest refunded, come back unpaid a day
    after, then allocated from that day; then as `_lived`, or not."""
    if rnd.random() < 0.8 and paid.amount > 1:
        part = rnd.randint(1, paid.amount - 1)
        paid.allocate(rnd.choice([FILE, FILE, FILE, OTHER]), part)
    made = _since(paid.booking)
    days = sorted(max(made, rnd.choice([*marks, rnd.randint(0, after)])) for _ in range(2))
    paid.refund(_on(days[0]), paid.free if rnd.random() < 0.7 else rnd.randint(1, paid.free))
    if rnd.random() < 0.2:
        paid.allocate(FILE)  # what was not refunded
    paid.sent_back(_on(days[1]))
    if rnd.random() < 0.8 and paid.free > 0:
        paid.allocate(FILE, paid.free if rnd.random() < 0.7 else rnd.randint(1, paid.free))
    if rnd.random() < 0.3:
        _lived(rnd, paid, [d for d in marks if d >= days[1]] or [after], after)


def _facts(small: _Small) -> Facts:
    """The file as the loader gives it."""
    base, _p, _b = _file("pack-example-2.d1")
    (loan,), line = base.items, base.schedule[0]

    def schedule(item: str, lines: Sequence[_Due]) -> Iterator[ScheduleLine]:
        left = sum(x.capital for x in lines)
        for k, x in enumerate(lines, 1):
            left -= x.capital
            yield dataclasses.replace(
                line,
                item_id=item,
                seq=k,
                due_date=_on(x.day),
                capital_minor=x.capital,
                interest_minor=x.interest,
                crd_after_minor=left,
            )

    items, lines = [loan], [*schedule(LOAN, small.lines)]
    capital = small.older.capital + sum(x.capital for x in small.lines)
    owed = [
        (LOAN, "principal", capital),
        (LOAN, "contractual_interest", small.older.interest),
        (LOAN, "late_interest", small.older.late),
        (LOAN, "contractual_indemnity", small.older.indemnity),
    ]
    for name, debt in small.others.items():
        if debt.lines is None:
            due = None if debt.due is None else _on(debt.due)
            items.append(Item(name, "other", due))
        else:
            items.append(dataclasses.replace(loan, id=name))
            lines += schedule(name, debt.lines)
        owed.append((name, "principal", debt.owed + sum(x.capital for x in debt.lines or ())))
    cash: list[CashEvent] = []
    pending: list[PendingMoney] = []
    for p in small.pays:
        ours, waits = p.pay.facts()
        cash += [
            dataclasses.replace(
                c,
                designation=p.named,
                order=p.order + c.order,
                ended=c.ended and p.order + c.ended,
            )
            for c in ours
        ]
        pending += waits if p.shown else ()
    received = _on(small.receipt).isoformat()
    events = (
        dataclasses.replace(_notice("N", received, small.last - small.receipt), item_id=LOAN),
        dataclasses.replace(_acc("N", _on(small.acceleration)), item_id=LOAN),
    )
    return dataclasses.replace(
        base,
        items=tuple(items),
        schedule=tuple(lines),
        deltas=tuple(Delta(i, c, START, x, "opening") for i, c, x in owed if x),
        events=events,
        cash=tuple(cash),
        pending=tuple(pending),
    )


def _stated(facts: Facts, small: _Small) -> tuple[str | None, str]:
    """The outcome the engine states, or what it says decides."""
    _f, pack, book = _file("pack-example-2.d1")
    through = _on(small.acceleration + 5)
    result = replay.replay(facts, [pack], book, through=through, working_day=lambda _d: True)
    ours = [s for s in result.statuses if s.item_id == LOAN]
    details = {s.detail for s in ours if s.reason == "acceleration_undetermined"}
    if details:
        (detail,) = details
        return None, detail
    codes = {n.code for n in result.notes if n.item_id == LOAN}
    if "acceleration_regularised" in codes:
        return "paid", ""
    return ("nothing due" if "acceleration_nothing_due" in codes else "unpaid"), ""


# -- what may have been ----------------------------------------------------------------------------


def _histories(p: _Known, last: int) -> list[tuple[tuple[int, int, int], ...]]:
    """Every way the file may have held the payment by `last`: (day it came, day it left, amount).
    Its allocations as they are, on either of its dates; or, from one of its lawful dates — its own,
    those the ledger gave an allocation of it, the day what waits could be allocated —, any amount a
    day between the least and the most the file may have held, less only by what the bank took. A
    refund come back unpaid may have been away from our account until it did, or, never paid to the
    debtor, there all along: both."""
    away = [(a, b, m) for a, b, m, _posted in p.pay.bounced if b > a]
    both = [_held(p, _on(last), x) for x in ([], away)[: 1 + bool(away)]]
    return [
        tuple((_since(a), NEVER if b == date.max else _since(b), x) for a, b, x in way)
        for way in sorted(set().union(*both))
    ]


type _Way = tuple[tuple[date, date, int], ...]


def _held(p: _Known, end: date, away: Sequence[tuple[date, date, int]]) -> set[_Way]:
    """`_histories` by the day `end`, the refunds of `away` out of our account until they came
    back."""
    pay, waits = p.pay, p.waits
    ends = {e.reverses: e for e in pay.entries if e.reverses}
    made = {i: pay._made(i) for i, f in pay.file.items() if f == FILE}
    taken = {i for i in made if i in ends and (ends[i].key or "").startswith("unalloc:")}
    left = {
        i: date.fromisoformat((ends[i].key or "").split(":")[1]) if i in ends else date.max
        for i in made
        if i not in taken
    }
    own = sorted({pay.booking, pay.value or pay.booking})
    # what was taken back from it, or waits, beside the most it held at once
    free = sum(pay.minor[i] for i in taken) + waits

    def between(day: date) -> tuple[int, int]:
        there = {i for i in left if made[i] <= day < left[i]}
        some = max((sum(pay.minor[i] for i in s & there) for s in pay.held), default=0)
        gone = pay.left(day) - pay.left(date.max)  # it may have been waiting, whatever was here
        here = pay.left(day) - sum(m for a, b, m in away if a <= day < b)
        return some, max(some, min(here, p.held + free + gone) if day >= own[0] else 0)

    as_is = []
    for later in own:
        on = {i: max(made[i], later) if made[i] in own else made[i] for i in left}
        there = [(on[i], left[i], pay.minor[i]) for i in left if on[i] <= end and left[i] > on[i]]
        as_is.append(tuple(sorted(there)))
    lawful = {*own, *(made[i] for i in left)}
    if waits and pay.not_before and pay.not_before > START:
        lawful.add(pay.not_before)
    out: set[_Way] = {*as_is}
    left_on = [*pay.gone, *((a, m) for a, _b, m in away)]
    for day in sorted(lawful):
        # on a day of the ledger's alone, what came on another is as it is: before it, or on the
        # later of its own two
        before = [()] if day in own else [tuple(x for x in one if x[0] != day) for one in as_is]
        if day > end:
            out.update(before)
            continue
        moves = {d for d, m in left_on if m} | {b for _a, b, _m in away}
        cuts = sorted(d for d in moves if day < d <= end)
        bounds = []
        for since, until in itertools.pairwise((day, *cuts, end + DAY)):
            some = [between(since + k * DAY) for k in range((until - since).days)]
            bounds.append((max(low for low, _high in some), min(high for _low, high in some)))
        ways: list[tuple[int, ...]] = [(x,) for x in range(bounds[0][0], bounds[0][1] + 1)]
        for (low, high), cut in zip(bounds[1:], cuts, strict=True):
            took = sum(m for d, m in left_on if d == cut)
            back = sum(m for _a, b, m in away if b == cut)
            ways = [
                (*w, x)
                for w in ways
                for x in range(max(low, w[-1] - took), min(high, w[-1] + back) + 1)
            ]
        for was in before:
            # of what it held then, what came on another day did not on that one
            stayed = [sum(x for _a, b, x in was if b > on) for on in (day, *cuts)]
            for amounts in ways:
                way = [a - b for a, b in zip(amounts, stayed, strict=True)]
                if all(x >= 0 for x in way) and (
                    away or all(a >= b for a, b in itertools.pairwise(way))
                ):
                    for newest in (True, False)[: 1 + bool(away)]:
                        pieces = _pieces((day, *cuts), way, newest=newest)
                        out.add(tuple(sorted((*was, *pieces))))
    return out


def _pieces(
    days: Sequence[date], amounts: Sequence[int], *, newest: bool
) -> Iterator[tuple[date, date, int]]:
    """The parts of what was held from each of `days`, by the day each came and left; the newest
    leaves first, or the oldest."""
    here: list[tuple[date, int]] = []
    for day, amount in zip(days, amounts, strict=True):
        more = amount - sum(x for _d, x in here)
        if more > 0:
            here.append((day, more))
        while more < 0:
            came, x = here.pop(-1 if newest else 0)
            went = min(x, -more)
            yield came, day, went
            more += went
            if x > went:
                here.insert(len(here) if newest else 0, (came, x - went))
    yield from ((came, date.max, x) for came, x in here)


def _shared(left: int, room: Sequence[int]) -> Iterator[tuple[int, ...]]:
    if len(room) <= 1:
        yield (left,) if room else ()
        return
    for x in range(max(0, left - sum(room[1:])), min(room[0], left) + 1):
        for others in _shared(left - x, room[1:]):
            yield (x, *others)


class _Put(NamedTuple):
    """What a piece puts on the loan: on what was due on its day, and for what falls due after."""

    due: int
    ahead: int


def _divided(  # noqa: PLR0912, PLR0915 - the brute force, block after block
    small: _Small, cash: Sequence[_Piece]
) -> set[tuple[_Put, ...]] | None:
    """What each piece puts on the loan, in every division: on the debts it names as far as they
    were due on its day, then on the others due — what fell due of them by our start, for a piece
    made before it, too — or beyond, on a loan it names; then on the debts due later; then, all of
    these paid, beyond on any loan. What a piece puts beyond pays the loan's next instalments, or
    none: the file does not say. None: too many."""
    names, count = [LOAN, *small.others], 0
    none = (0,) * len(names)

    def owes(name: str, day: int) -> tuple[int, int, int]:
        """What is due by `day`; of a loan, what falls due since by our start, then by the delay's
        last day."""
        lines: Sequence[_Due] = small.lines
        owed = sum(small.older)
        if name != LOAN:
            owed, lines = small.others[name].owed, small.others[name].lines or ()
        now, start, last = (
            sum(x.capital + x.interest for x in lines if x.day <= d)
            for d in (day, max(day, 0), small.last)
        )
        return owed + now, start - now, last - start

    def after_it(name: str, day: int) -> int:
        """What a loan owes after `day`, that may be paid ahead."""
        lines = small.lines if name == LOAN else small.others[name].lines or ()
        return sum(x.capital + x.interest for x in lines if x.day > day)

    def later(name: str, day: int) -> bool:
        due = None if name == LOAN else small.others[name].due
        return due is not None and due > max(day, 0)

    # what each debt was paid, then what was put on what fell due of it since, paying nothing of it
    type Held = tuple[tuple[int, tuple[int, ...]], ...]
    type Ways = dict[tuple[tuple[int, ...], Held], set[tuple[_Put, ...]]]
    ways: Ways = {((*none, *none), ()): {()}}
    for k, p in enumerate(cash):
        after: Ways = {}
        told = [owes(d, p.day) for d in names]
        more = [min(after_it(d, p.day), p.amount) for d in names]
        named = [n for n, d in enumerate(names) if d in p.named]
        waits = [n for n, d in enumerate(names) if n not in named and later(d, p.day)]
        others = [n for n in range(len(names)) if n not in (*named, *waits)]
        for (paid, held), got in ways.items():
            gone = [x for m, x in held if cash[m].left <= p.day]
            kept = tuple((m, x) for m, x in held if cash[m].left > p.day)
            now = tuple(a - sum(x[n] for x in gone) for n, a in enumerate(paid))
            stay = [now[n] - sum(x[n] for _m, x in kept) for n in range(len(names))]
            # the loan read may owe again what the bank takes back
            more[0] = min(after_it(LOAN, p.day) + now[0] - stay[0], p.amount)
            due = [max(owed - now[n], 0) for n, (owed, _s, _l) in enumerate(told)]
            since = [
                max(min(s, max(o + s - now[n], 0)) - now[len(names) + n], 0)
                for n, (o, s, _l) in enumerate(told)
            ]
            # each block: (the debt, beyond what was due or not, the most)
            blocks = [
                [(n, False, due[n]) for n in named],
                [(n, False, due[n]) for n in others]
                + [(n, True, since[n]) for n in others if since[n]]
                + [(n, True, more[n]) for n in named],
                [(n, False, due[n]) for n in waits],
                [(n, True, x) for n, x in enumerate(more)],
            ]
            parts: set[tuple[tuple[int, ...], tuple[int, ...], tuple[int, ...], int]] = {
                (none, none, none, p.amount)
            }
            for at, block in enumerate(blocks):
                some, parts = parts, set()
                room = [x for _n, _b, x in block]
                compulsory = sum(x for _n, beyond, x in block if not beyond)
                for on, off, there, left in some:
                    # what is beyond may be left out: all that is due paid, the rest goes on, all of
                    # it on a loan in the end
                    least = min(left, sum(room) if at == len(blocks) - 1 else compulsory)
                    for takes in range(least, min(left, sum(room)) + 1):
                        for share in _shared(takes, room):
                            put = [[*on], [*off], [*there]]
                            short, early = set[int](), set[int]()
                            for (n, beyond, x), v in zip(block, share, strict=True):
                                put[beyond][n] += v
                                if not beyond:
                                    short |= {n} if v < x else set()
                                elif v:
                                    early.add(n)
                                    put[2][n] += v if at == 1 and n in others else 0
                            # what a loan owes since, once what it owed that day is paid
                            if (takes < left and short) or early & short:
                                continue
                            parts.add((*(tuple(x) for x in put), left - takes))
                            count += 1
                    if count > DIVISIONS:
                        return None
            for on, off, there, _left in parts:
                # none of it lost for the loan where nothing is left of it to pay, but what no debt
                # could take
                lost = off[0] <= after_it(LOAN, p.day) or all(map(int.__ge__, on, due))
                for counts in (True, False)[: 1 + (any(off) and lost)]:
                    # no more than what the pieces that stay leave of what is due by the last day
                    ahead = tuple(
                        min(x, max(sum(told[n]) - stay[n] - on[n], 0)) if counts else 0
                        for n, x in enumerate(off)
                    )
                    put_all = (
                        *(a + b for a, b in zip(on, ahead, strict=True)),
                        *(none if counts else there),
                    )
                    here = (*kept, (k, put_all)) if p.left < NEVER else kept
                    key = (tuple(a + b for a, b in zip(now, put_all, strict=True)), here)
                    ours = _Put(on[0], ahead[0])
                    after.setdefault(key, set()).update((*g, ours) for g in got)
        ways = after
    return set().union(*ways.values())


def _paid_on(
    small: _Small, cash: Sequence[_Piece], on: Sequence[_Put]
) -> list[tuple[int, int, int]]:
    """When the pieces pay the loan: (the day, the piece, how much), in order: what each puts on
    what was due when it came, and what it keeps for later as soon as something is due — an
    instalment fallen due, or due again once the bank took back what had paid it."""
    out: list[tuple[int, int, int]] = []

    def owed(day: int) -> int:
        due = sum(small.older) + sum(x.capital + x.interest for x in small.lines if x.day <= day)
        return due - sum(x for _d, k, x in out if cash[k].left > day)

    kept = [x.ahead for x in on]
    days = {p.day for p in cash} | {p.left for p in cash} | {x.day for x in small.lines}
    for day in sorted(d for d in days if d <= small.last):
        for k, p in enumerate(cash):
            if p.day < day < p.left and (now := min(kept[k], max(owed(day), 0))):
                out.append((day, k, now))
                kept[k] -= now
        for k, p in enumerate(cash):
            if p.day == day and on[k].due:
                out.append((day, k, on[k].due))
    return out


def _decides(small: _Small, cash: Sequence[_Piece], on: Sequence[_Put]) -> set[str]:
    """What a division says of the notice, by the pack's order and by its instalments first: the
    arrears are the instalments due by its receipt."""
    paid = _paid_on(small, cash, on)

    def due(day: int) -> list[tuple[int, str, int]]:
        older = [(-NEVER, c, x) for c, x in zip("ilbc", small.older, strict=True)]
        lines = [x for x in small.lines if x.day <= day]
        return older + [
            y for x in lines for y in ((x.day, "i", x.interest), (x.day, "c", x.capital))
        ]

    def there(n: int, day: int, *, before: bool) -> bool:
        """Whether the payment `n` was there on `day`, before those that came that day or after."""
        on_day, k, _x = paid[n]
        came = cash[k].day < day if before else on_day <= day
        return came and on_day <= day and cash[k].left > day

    def pack(day: int, *, before: bool) -> int:
        took: list[Counter[str]] = []
        for on_day, _k, rest in paid:
            live: Counter[str] = Counter()
            for m, before_it in enumerate(took):
                if cash[paid[m][1]].left > on_day:
                    live.update(before_it)
            pays = Counter[str]()
            for sort in "ilbc":
                owes = sum(x for _d, o, x in due(on_day) if o == sort) - live[sort]
                pays[sort] = max(0, min(rest, owes))
                rest -= pays[sort]  # noqa: PLW2901 - what the next sort gets
            took.append(pays)
        unpaid = 0
        for c in "ic":
            pool = sum(x[c] for n, x in enumerate(took) if there(n, day, before=before))
            for since, o, x in due(day):
                if o == c:
                    unpaid += max(x - pool, 0) if since <= small.receipt else 0
                    pool = max(pool - x, 0)
        return unpaid

    def first(day: int, *, before: bool) -> int:
        def claimed(day: int) -> int:
            return sum(x for d, c, x in due(day) if c in "ic" and d <= small.receipt)

        got = 0
        for n, (on_day, _k, x) in enumerate(paid):
            if there(n, day, before=before):
                got += max(0, min(x, claimed(on_day) - got))
        return claimed(day) - got

    out = set()
    for read in (pack, first):
        if read(small.last, before=False) > 0:
            out.add("unpaid")
        else:
            out.add("paid" if read(small.receipt, before=True) > 0 else "nothing due")
    return out


def _count(small: _Small) -> int:
    return math.prod(len(_histories(p, small.last)) for p in small.pays)


def _every(small: _Small, rnd: random.Random, stated: str | None) -> set[str]:
    """What the histories of the file say of the notice; up to the first that says another thing
    than `stated`."""
    ways = [_histories(p, small.last) for p in small.pays]
    files = (
        itertools.product(*ways)
        if math.prod(map(len, ways)) <= HISTORIES
        else (tuple(rnd.choice(some) for some in ways) for _ in range(HISTORIES))
    )
    out: set[str] = set()
    for file in files:
        cash = []
        for p, way in zip(small.pays, file, strict=True):
            # what the file held was posted in its order, what waits would come after the others
            posted_on = Counter[int]()
            whole = Counter[tuple[int, int]]()  # one payment, whatever its allocations
            for a, b, x in sorted(way, key=lambda x: (-x[1], x[0])):
                whole[a, b] += x
            for k, ((a, b), x) in enumerate(whole.items()):
                posted = min(x, p.held - posted_on[a]) if p.waits else x
                posted_on[a] += posted
                cash += [
                    _Piece(a, b, part, f"{order}{k}", p.named)
                    for part, order in ((posted, p.order), (x - posted, "~" + p.order))
                    if part and b > 0  # what each debt owed is read at our start: gone by it
                ]
        cash.sort(key=lambda x: (x.day, x.order))
        for on in _divided(small, cash) or ():
            out |= _decides(small, cash, on)
        if len(out) == 3 or (stated and out - {stated}):
            break
    return out


def _check(
    seed: int, lived: _Lived | None = None, *, on_start: bool = False, early: bool = False
) -> str:
    """How the file of the `seed` was read (`_read_as_every`)."""
    rnd = random.Random(seed)
    small = _drawn(rnd, lived, on_start=on_start, early=early)
    return _read_as_every(small, rnd, seed, words=lived is None)


def _read_as_every(small: _Small, rnd: random.Random, seed: int, *, words: bool = False) -> str:
    """What the engine states, every history says; what it leaves undetermined, it says it may be
    all they say — and that nothing was due, in a file of one debt, only where one of them says so
    (`words`; its words « réglé ou non » may be wider; in one of several debts, nearly so:
    `test_nothing_due_is_not_said_where_the_money_there_was_not_enough`). How the file was read."""
    stated, detail = _stated(_facts(small), small)
    every = _every(small, rnd, stated)
    if not every:
        return "too many divisions"
    if stated is not None:
        assert every == {stated}, (seed, small)
        return stated
    if "readings_beyond_budget" in detail or "several_loans" in detail:
        return "not read, though all agree" if len(every) == 1 else "not read"
    if len(every) == 1:
        return "undetermined, though all agree"
    said = {"paid", "unpaid"}
    if "nothing_due:" in detail:
        *_, last = detail.partition("nothing_due:")[2].split(",")[0].split(":")
        said = {"nothing due", *last.split("_or_")}
    assert every <= said, (seed, detail, small)
    if not small.others and words and _count(small) <= HISTORIES:
        assert "nothing due" not in said - every, (seed, detail, small)
    return "undetermined"


@settings(max_examples=400, deadline=None)
@given(seed=st.integers(0, 2**32 - 1))
# money that waits may name the loan or not, and what comes later is the more for it
@example(seed=3756280071)
# two payments kept, the first alone spent: the other pays where the first is lost
@example(seed=3862279307)
def test_what_is_stated_is_what_every_history_of_the_payments_says(seed: int) -> None:
    assume(_check(seed) != "too many divisions")


@settings(max_examples=300, deadline=None)
@given(seed=st.integers(0, 2**32 - 1))
def test_a_refund_come_back_is_read_on_the_day_it_came_back_too(seed: int) -> None:
    """The money of a refund the debtor's bank sent back unpaid is allocated from that day, beside
    what the file held of the payment from its first (M3b-3, stacked: it was read as there from the
    first day too)."""
    assume(_check(seed, _sent_back) != "too many divisions")


@settings(max_examples=300, deadline=None)
@given(seed=st.integers(0, 2**32 - 1))
def test_an_instalment_due_on_our_start_is_no_debt_of_the_day_before(seed: int) -> None:
    """Another loan's, its interest in no opening: a payment made before our start that named that
    loan never owed it, and may have paid the notice's instalments."""
    assume(_check(seed, on_start=True) != "too many divisions")


def _whole(_rnd: random.Random, paid: _Payment, _marks: Sequence[int], _after: int) -> None:
    paid.allocate(FILE)


@settings(max_examples=300, deadline=None)
@given(
    seed=st.integers(0, 2**32 - 1),
    lived=st.sampled_from([None, _whole, _sent_back]),
    on_start=st.booleans(),
)
# the later payments leave another loan's instalment that was not due on their day
@example(seed=886891769, lived=_whole, on_start=True)
# one that fills the loan leaves the next nothing to pay but what it loses
@example(seed=387552568, lived=None, on_start=False)
def test_money_paid_ahead_is_read_on_what_falls_due_next_and_on_nothing(
    seed: int, lived: _Lived | None, on_start: bool
) -> None:
    """The loan's own instalments fall due from six days before our start on, whole, so that
    payments come before them: what one brings beyond what was due on its day pays them as they
    fall due or none of them, the bank having taken another back or not (fix round 11,
    new:instalment-paid-before-its-due-day-counted-unpaid)."""
    assume(_check(seed, lived, on_start=on_start, early=True) != "too many divisions")


@settings(max_examples=300, deadline=None)
@given(
    seed=st.integers(0, 2**32 - 1), lived=st.sampled_from([None, _sent_back]), early=st.booleans()
)
# kept for an instalment the notice does not claim, then freed for it by a bank return
@example(seed=1703421976, lived=None, early=False)
# what left had paid the loan's other sums, and came back
@example(seed=2625793520, lived=_sent_back, early=True)
@example(seed=3279268827, lived=_sent_back, early=True)
# the last payment has more than was due only where the one before is lost
@example(seed=1298824658, lived=_sent_back, early=True)
def test_the_payments_of_a_file_of_one_debt_are_kept_or_lost_one_by_one(
    seed: int, lived: _Lived | None, early: bool
) -> None:
    rnd = random.Random(seed)
    while (small := _drawn(rnd, lived, early=early)).others or len(small.pays) < 2:
        pass
    assume(_read_as_every(small, rnd, seed) != "too many divisions")


def test_a_payment_the_bank_took_back_kept_the_place_of_the_next() -> None:
    """An instalment of 1, due two days before our start. 5 four days before it, that the bank took
    back on day 17; 1 on its due day, naming the loan. Kept, the 5 paid the instalment: the 1 found
    nothing due, and pays it on day 17, or nothing — unpaid; lost, they left it to the 1: nothing
    was due when the notice came. All kept and all lost both said the last."""
    small = _by_hand(
        _Older(0, 0, 0, 0),
        [(-2, 1)],
        (18, 25, 26),
        (5, (-4, -4), (5, (17, 5))),
        (1, (-2, -2), (1,)),
    )
    assert _read_as_every(small, random.Random(0), 0) == "undetermined"
    state, detail = _stated(_facts(small), small)
    assert (state, detail.partition(",")[0]) == (None, "payment_ahead:2025-08-16")


def _before_our_start(rnd: random.Random) -> _Small:
    """A file of several loans, two or three payments, three in four of them made before our start,
    naming none, one or several of its debts."""
    while True:
        small = _drawn(rnd, _whole, on_start=True)
        if small.others:
            break
    names = (LOAN, *small.others)
    pays = []
    for k in range(rnd.choice([2, 2, 3])):
        day = -rnd.randint(1, 8) if rnd.random() < 0.75 else rnd.randint(1, small.last)
        paid = _Payment(rnd.randint(1, 8), _on(day), _on(day), name=f"P{k}")
        paid.allocate(FILE)
        named = rnd.choice([(), (names[1],), names[:2], names, (LOAN,)])
        pays.append(_Known(paid, named, f"{k} ", shown=True))
    return small._replace(pays=tuple(pays))


@settings(max_examples=400, deadline=None)
@given(seed=st.integers(0, 2**32 - 1))
@example(seed=2210485253)
@example(seed=336939916)
def test_what_payments_made_before_our_start_bring_beyond_is_read_both_ways(seed: int) -> None:
    """new:money-beyond-what-was-due-read-on-the-oldest-instalment-only: what an earlier payment put
    on another loan beyond what was due on its day was read on that loan's oldest instalment."""
    rnd = random.Random(seed)
    assume(_read_as_every(_before_our_start(rnd), rnd, seed) != "too many divisions")


def test_what_another_loan_keeps_of_a_payment_leaves_the_next_to_the_loan() -> None:
    """By hand, days counted from our start: the loan owes 1, the notice received on day 11; X 6 due
    on day -6, 5 more on day 0. 5 come on day -7, naming X; 4 on day -5, naming both. Kept for X's
    6, the 5 leave it 1 of the 4, and the loan its 1: nothing was due. Kept for its later capital,
    they leave it the 4: the loan's 1 stays unpaid. On bbadaec, « nothing due » was stated."""
    rnd = random.Random(87433897)
    small = _before_our_start(rnd)
    assert (small.older, small.receipt) == (_Older(0, 0, 0, 1), 11)
    assert small.others["X"].lines == (_Due(-6, 6), _Due(0, 2, 3))
    assert _stated(_facts(small), small) == (
        None,
        "payment_ahead:2025-08-13,payment_ahead:2025-08-15,several_debts_imputation:2025-09-05,"
        "nothing_due:2025-08-31:2025-08-31:unpaid",
    )
    assert _every(small, rnd, None) == {"nothing due", "unpaid"}


@pytest.mark.parametrize("seed", [899, 1629, 2187, 2562, 2731, 3916])
def test_nothing_due_is_said_where_a_payment_named_what_fell_due_since(seed: int) -> None:
    """new:nothing-due-left-out-when-another-loan-s-instalment-falls-due-on-our-start: on 38dd832
    « nothing due » was left out of what these files say possible, though a history gives it."""
    assert _check(seed, on_start=True) == "undetermined"


@pytest.mark.parametrize(
    ("seed", "stated"),
    [
        (
            73971,
            "several_debts_imputation:2025-09-06,nothing_due:2025-09-01:2025-09-01:paid_or_unpaid",
        ),
        (
            109769,
            "several_debts_imputation:2025-09-07,imputation:2025-09-07,"
            "nothing_due:2025-09-02:2025-09-02:unpaid",
        ),
    ],
)
def test_what_a_debt_owes_since_is_counted_in_each_division(seed: int, stated: str) -> None:
    """new:nothing-due-stated-where-one-division-says-paid, by hand (days counted from our start).

    73971: the loan owes 2, the notice received on day 12; X 1, 1 more on day -3, 6 on day 0. 4 come
    on day -5, 5 on day -1, 6 on day 12, none naming a debt. The 4 on the loan first, X owes 6 when
    the 5 come: all on it, the loan owes nothing on day 12. The 4 on X, it owes 4: 4 of the 5 are
    its own, 1 the loan's, a cent of which is unpaid on day 12, then paid. On 3ef4f12 these 5 were
    read as 3 on X — what the pack, the 4 on the loan, had left of its day 0 — and 2 on the loan.
    Or the 5 stay beyond X's due, and of the 6 none is left for the loan (fix round 11).

    109769: the loan owes 5, 6 more on day 6; X 6 on day -1, 3 of interest on day 0. 5 come on day
    -5, 6 naming X on day -1, 8 naming X on day 9. The 5 on the loan: 6 on X, then its 3, and 5 on
    the loan, the notice's 6 unpaid. The 5 on X, it owes 4, 1 at least of them due on day -1: the 6
    pay the 4 and 2 on the loan, and the 8 the notice's 6, by its instalments first."""
    small = _drawn(random.Random(seed), on_start=True)
    assert _stated(_facts(small), small) == (None, stated)
    _check(seed, on_start=True)


def test_what_never_left_did_not_come_back_with_a_refund() -> None:
    """7 booked the day before our start and valued on day 4, the receipt's; 4 of them refunded on
    day 2, back on day 3; the notice claims 7, due by then. On day 3 the 4 alone came, the 3 on one
    of their two dates: the notice may have been paid since, never found nothing due (the brute
    force read all 7 on day 3). Beyond the nine readings."""
    small = _drawn(random.Random(1651934424), _sent_back, on_start=True)
    ways = _histories(small.pays[0], small.last)
    assert ((3, NEVER, 4), (4, NEVER, 3)) in ways
    assert ((3, NEVER, 7),) not in ways
    assert _check(1651934424, _sent_back, on_start=True) == "not read"


@settings(max_examples=300, deadline=None)
@given(
    seed=st.integers(0, 2**32 - 1),
    lived=st.sampled_from([_whole, _lived, _sent_back]),
    early=st.booleans(),
)
@example(seed=1510188562, lived=_whole, early=False)  # what fell due since, counted by component
@example(seed=2528916312, lived=_whole, early=False)  # or as the first replay left it
@example(seed=753510491, lived=_sent_back, early=False)  # one that outlives another held with it
def test_each_division_is_replayed_as_it_was_followed(
    seed: int, lived: _Lived, early: bool
) -> None:
    """The divisions are followed on amounts, what each debt owes counted from the first replay
    (`debts.Debts`): each payment of those then replayed pays the loan what was read there, but one
    gone by our start, that pays nothing in the end."""
    ends, read, probe = debts.Debts._ends, debts.Debts.ends, replay._Run._probe
    ways: list[Any] = []
    followed: list[tuple[Any, dict[str, int]]] = []

    def last(self: debts.Debts, some: Any, n: int | None, side: tuple[int, int]) -> Any:
        out = ends(self, some, n, side)
        ways.extend(out if n is None else ())
        return out

    def divided(self: debts.Debts) -> Any:
        ways.clear()
        orders = read(self)
        stay = [(p.returned_on or date.max) > START for p in self.payments]
        for order in orders or ():
            way = next((w for w in ways if w.orders == tuple(order.values())), None)
            if way is not None:
                paid = zip(order, way.on_loan, stay, strict=True)
                followed.append((order, {p: x for p, x, stays in paid if stays}))
        return orders

    def replayed(self: replay._Run, *args: Any) -> replay._Reading:
        out = probe(self, *args)
        for order, on_loan in followed:
            if order is args[-1]:
                assert {p: out.shares[p].paid.get(LOAN, 0) for p in on_loan} == on_loan
        return out

    small = _drawn(random.Random(seed), lived, on_start=True, early=early)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(debts.Debts, "_ends", last)
        patch.setattr(debts.Debts, "ends", divided)
        patch.setattr(replay._Run, "_probe", replayed)
        _stated(_facts(small), small)


@settings(max_examples=300, deadline=None)
@given(seed=st.integers(0, 2**32 - 1))
def test_the_date_the_payments_are_counted_from_changes_no_outcome(seed: int) -> None:
    """The calculation counts a file's payments from their booking dates or, when that claims no
    more, from their value dates that come first (`value_dates.choose`). The delay reads both dates
    whichever is kept: the same acceleration, and the same words of what decides it."""
    rnd = random.Random(seed)
    for _ in range(200):  # about one file in twelve has such a payment
        small = _drawn(rnd)
        facts = _facts(small)
        valued = {i: day for p in small.pays for i, day in p.pay.valued().items()}
        cash = tuple(dataclasses.replace(c, date=valued.get(c.id, c.date)) for c in facts.cash)
        if cash != facts.cash:
            break
    assert cash != facts.cash
    assert _stated(dataclasses.replace(facts, cash=cash), small) == _stated(facts, small)


@pytest.mark.parametrize(
    ("seed", "stated"),
    [
        # a payment of two dates taken back and put back in part: its two ends are not its two dates
        (3954, ("unpaid", "")),
        (
            1917,
            (
                None,
                "payment_date:2025-08-30:2025-09-01:pending,"
                "nothing_due:2025-09-01:2025-09-01:paid_or_unpaid",
            ),
        ),
        # one that stayed, but for the day it was made on, is named by its dates
        (
            677,
            (
                None,
                "payment_date:2025-08-29:2025-09-03,payment_pending:2025-08-29:matched,"
                "nothing_due:2025-08-24:2025-08-24:paid_or_unpaid",
            ),
        ),
        # money allocated here after the last day is no money of the delay at its earlier date
        (10118, (None, "payment_pending:2025-08-29:matched")),
        # payments of two dates not all read apart: another way of them may leave the arrears unpaid
        (
            6,
            (
                None,
                "payment_pending:2025-08-24:matched,imputation:2025-09-09,"
                "nothing_due:2025-09-04:2025-09-04:paid_or_unpaid",
            ),
        ),
        # one payment alone, read at both its dates: nothing else is between
        (
            678,
            (None, "payment_date:2025-08-31:2025-09-01,nothing_due:2025-09-01:2025-09-01:paid"),
        ),
        # at the most it was posted as its first allocation, whatever waits of it
        (4173, (None, "payment_taken_back:2025-08-25,imputation:2025-08-29")),
        # it left before its later date, that alone would be read: another came meanwhile, and what
        # it left with may have been here before the receipt
        (
            3348691854,
            (
                None,
                "payment_date:2025-09-03:2025-09-11:part,payment_ahead:2025-08-28,"
                "payment_ahead:2025-09-05,several_debts_imputation:2025-09-08,"
                "nothing_due:2025-09-04:2025-09-04:paid_or_unpaid",
            ),
        ),
        # which debt it paid until it left may have left others to pay the loan before the receipt
        (
            4089158945,
            (
                None,
                "payment_taken_back:2025-08-21,payment_date:2025-08-21:2025-08-26,"
                "payment_date:2025-08-27:2025-09-04,"
                "nothing_due:2025-08-23:2025-08-23:paid_or_unpaid",
            ),
        ),
        # one that left, dated the earlier, beside another at its least: read by no end
        (
            1732551437,
            (
                None,
                "payment_date:2025-08-25:2025-08-23:part,payment_taken_back:2025-08-29,"
                "nothing_due:2025-08-25:2025-08-25:paid_or_unpaid",
            ),
        ),
        # of one date, read as it was at the least though it left: what was returned of it, that no
        # allocation here says, may have been here too, never enough
        (1675, ("unpaid", "")),
        # in a file of one debt, what it leaves may be paid by what another brought beyond its day
        (
            1327,
            (
                None,
                "payment_taken_back:2025-08-28,payment_date:2025-08-30:2025-09-04:part,"
                "payment_ahead:2025-08-30,nothing_due:2025-09-04:2025-09-04:paid_or_unpaid",
            ),
        ),
        # another came on the day of the receipt: the notice did not find it
        (
            2566,
            (
                None,
                "payment_date:2025-09-04:2025-09-06:part,several_debts_imputation:2025-09-11,"
                "imputation:2025-09-11",
            ),
        ),
        # it left after the last day
        (1963, (None, "payment_taken_back:2025-08-23,nothing_due:2025-08-26:2025-08-26:paid")),
        # what waits may be for any debt, one not due yet too, whatever its allocation names
        (
            3494436477,
            (
                None,
                "payment_pending:2025-08-21:matched,payment_date:2025-08-27:2025-09-01,"
                "payment_ahead:2025-08-21,several_debts_imputation:2025-09-08,"
                "imputation:2025-09-08,nothing_due:2025-09-01:2025-09-01:paid_or_unpaid",
            ),
        ),
        # another's due day past the last day falls between no dates of the delay
        (
            383,
            (
                None,
                "payment_pending:2025-08-27:matched,payment_date:2025-09-05:2025-09-10,"
                "payment_ahead:2025-08-27,several_debts_imputation:2025-09-07,"
                "nothing_due:2025-09-02:2025-09-02:paid_or_unpaid",
            ),
        ),
        # one that left between its two dates, where the notice claims nothing
        (1187853560, ("nothing due", "")),
        # one read on both its dates at its two ends is turned alone, never with the plain ones
        (1154149521, (None, "readings_beyond_budget:10")),
        # nor turned a second time on its own
        (
            1175458359,
            (
                None,
                "payment_date:2025-09-04:2025-09-02,payment_date:2025-09-02:2025-09-03,"
                "imputation:2025-09-08,nothing_due:2025-09-03:2025-09-03:paid",
            ),
        ),
        # nothing of it may have been there at the most: no payment, no other division
        (23391, ("unpaid", "")),
        # an instalment due on the day of the receipt is one the notice claims
        (
            1521,
            (
                None,
                "payment_pending:2025-08-30:matched,payment_ahead:2025-08-30,"
                "nothing_due:2025-09-01:2025-09-01:paid_or_unpaid",
            ),
        ),
        # an allocation taken back since is none of the days the payment may have been there from
        (
            11140,
            (
                None,
                "payment_taken_back:2025-08-24,payment_pending:2025-08-29:matched,"
                "payment_ahead:2025-08-25,payment_ahead:2025-08-29,"
                "several_debts_imputation:2025-08-31,imputation:2025-08-31,"
                "nothing_due:2025-08-27:2025-08-27:paid_or_unpaid",
            ),
        ),
        # money the bank took back after another came: between the bounds, it may have paid the
        # arrears in the others' place
        (
            11195,
            (
                None,
                "payment_date:2025-08-13:2025-08-13,payment_ahead:2025-08-21,"
                "several_debts_imputation:2025-09-09,"
                "nothing_due:2025-09-05:2025-09-05:paid_or_unpaid",
            ),
        ),
        # there: all the loan could take, not only what the other debts could not
        (6931, (None, "several_debts_imputation:2025-08-31")),
        # what a payment naming this loan alone had returned may have paid its late interest in the
        # place of what stayed
        (
            1242,
            (
                None,
                "payment_date:2025-09-03:2025-09-03,nothing_due:2025-09-07:2025-09-07:paid",
            ),
        ),
        # held from its first day at the least too: read on its other day in both ends
        (
            1774,
            (
                None,
                "payment_taken_back:2025-08-24,payment_ahead:2025-08-24,imputation:2025-09-09,"
                "nothing_due:2025-09-02:2025-09-02:paid_or_unpaid",
            ),
        ),
        # the same money listed in another order is one reading, not two (nine at most)
        (
            2687,
            (
                None,
                "payment_date:2025-08-27:2025-09-04,payment_date:2025-09-05:2025-09-03,"
                "payment_ahead:2025-08-27,several_debts_imputation:2025-09-08",
            ),
        ),
        # one due on the day of the receipt is claimed, paid in every reading
        (2750, ("paid", "")),
        # brought before the loan's instalment fell due: kept for it, or lost
        (
            49,
            (
                None,
                "payment_ahead:2025-08-14,payment_ahead:2025-08-21,"
                "several_debts_imputation:2025-09-14,nothing_due:2025-09-07:2025-09-07:unpaid",
            ),
        ),
        # the day the ledger would date one waiting is a day it may have come, beside another
        (4058, (None, "readings_beyond_budget:11")),
        # what came past the last day is beside neither
        (
            10853,
            (
                None,
                "payment_date:2025-08-25:2025-08-30,payment_date:2025-08-28:2025-08-31,"
                "payment_pending:2025-08-22:matched,several_debts_imputation:2025-08-29",
            ),
        ),
        # an instalment due between the two dates of one read on both at its two ends
        (
            4655,
            (
                None,
                "payment_date:2025-08-22:2025-08-27,payment_pending:2025-08-31:matched,"
                "payment_ahead:2025-08-22,several_debts_imputation:2025-09-03,"
                "imputation:2025-09-03,nothing_due:2025-08-27:2025-08-27:paid_or_unpaid",
            ),
        ),
        # one that pays no more than the interest ranking before what is claimed is not lost for it
        (
            9745,
            (
                None,
                "payment_date:2025-09-05:2025-09-05,several_debts_imputation:2025-09-12,"
                "nothing_due:2025-09-07:2025-09-07:unpaid",
            ),
        ),
        # what waits and was taken back is there with what the file held, whatever the bank returned
        (
            5932,
            (
                None,
                "payment_pending:2025-08-30:matched,payment_pending:2025-08-23:matched,"
                "imputation:2025-08-31",
            ),
        ),
        # 5 paid another debt due first, 3 of them returned since: one taken back, that names that
        # debt, may have found it paid and paid the loan
        (
            725945839,
            (
                None,
                "payment_taken_back:2025-08-15,payment_taken_back:2025-09-06,"
                "nothing_due:2025-09-05:2025-09-05:paid_or_unpaid",
            ),
        ),
        # 6, 5 of them returned and the rest off the file with them: that rest, returned on the
        # last day, may have been there when another came
        (
            1293217132,
            (
                None,
                "payment_taken_back:2025-08-13,payment_date:2025-08-14:2025-08-14,"
                "nothing_due:2025-09-01:2025-09-01:paid_or_unpaid",
            ),
        ),
        # what the bank left of 5, allocated again on the day it returned the others and returned
        # since: there from the first day, before another of that day
        (
            2122873966,
            (
                None,
                "payment_date:2025-08-25:2025-08-25,"
                "nothing_due:2025-08-30:2025-08-30:paid_or_unpaid",
            ),
        ),
        # nothing of it when it was taken back since, or never dated again
        (5988, ("unpaid", "")),
        # 1 of 7 was never allocated here, and may have paid in another's place until all of it was
        # returned
        (
            1355,
            (
                None,
                "payment_date:2025-08-19:2025-08-19,"
                "nothing_due:2025-09-07:2025-09-07:paid_or_unpaid",
            ),
        ),
        # an instalment due on the first of the days it may have come is paid on each of them
        (8004, (None, "payment_pending:2025-09-05:matched")),
        # the money waiting counts for what the notice may have found: with it, nothing was due
        (
            746,
            (
                None,
                "payment_pending:2025-09-02:matched,"
                "nothing_due:2025-09-03:2025-09-03:paid_or_unpaid",
            ),
        ),
        # allocated again after a bank return, then gone by the last day: it left nothing unpaid
        # that was not
        (12084, ("unpaid", "")),
        # between two divisions of the payments, or two dates of some, no more pays this loan than
        # at the ends: nothing due is said where one finds it, never of what lies between
        (193, (None, "several_debts_imputation:2025-09-09,imputation:2025-09-09")),
        (316, (None, "payment_date:2025-09-10:2025-09-10")),
        (
            60210,
            (
                None,
                "payment_date:2025-08-26:2025-08-24,imputation:2025-09-02",
            ),
        ),
        # due on the later of its two dates, before the receipt, it is paid on that one alone
        (27039, (None, "payment_date:2025-09-06:2025-09-09,imputation:2025-09-08")),
        # of two dates, taken back and allocated here again in part: both facts are said
        (
            3999393028,
            (
                None,
                "payment_date:2025-09-02:2025-09-07:taken_back,imputation:2025-09-08,"
                "nothing_due:2025-09-03:2025-09-03:paid",
            ),
        ),
        # returned by our start in part, one more reading than nine with what it brought beyond
        (
            8001597,
            (
                None,
                "readings_beyond_budget:10",
            ),
        ),
        # an instalment due on the day of the receipt waits for what a payment made before it puts
        # on older capital: none of it is lost for the notice
        (
            1180258226,
            (
                None,
                "payment_date:2025-08-24:2025-08-26,payment_ahead:2025-08-23,"
                "payment_ahead:2025-08-24,several_debts_imputation:2025-09-02,"
                "nothing_due:2025-08-26:2025-08-26:paid_or_unpaid",
            ),
        ),
    ],
)
def test_what_is_stated_of_a_few_of_these_files(seed: int, stated: tuple[str | None, str]) -> None:
    """Files of the property above whose words hold on one line of the reading (round 12: its
    surviving mutants, and the files that found its last defects)."""
    small = _drawn(random.Random(seed))
    assert _stated(_facts(small), small) == stated
    _check(seed)


@pytest.mark.parametrize(
    ("lived", "seed"),
    [
        # of the files of several debts drawn above, those among the first 30,000 seeds from 100,000
        # on that said it; then of those with refunds come back
        *((_lived, x) for x in (102820, 104017, 104059, 107290, 110316, 112801, 114599)),
        *((_lived, x) for x in (116568, 117355, 120914, 126803, 129534, 337218)),
        *((_sent_back, x) for x in (200334, 200695, 203063, 204112, 205137)),
        *((_sent_back, x) for x in (207302, 207630, 207813, 210570, 210664, 213389, 213509)),
        (_sent_back, 213818),
    ],
)
def test_nothing_due_is_not_said_where_the_money_there_was_not_enough(
    lived: _Lived, seed: int
) -> None:
    """new:card-leaves-a-cause-possible-that-no-history-gives: files left undetermined on f0e8b38
    with « nothing due » among what it says possible, though no history gives it: what other debts
    got for sure, or what was gone by the last day, leave some of the arrears unpaid then or at the
    receipt (`replay._Run._none_due`). The engine is not told which debts the
    debtor named for money that waits: any may be."""
    small = _drawn(random.Random(seed), lived)
    stated, detail = _stated(_facts(small), small)
    names = (LOAN, *small.others)
    told = (dataclasses.replace(p, named=names) if p.waits else p for p in small.pays)
    assert "nothing due" not in _every(small._replace(pays=tuple(told)), random.Random(seed), None)
    assert stated != "nothing due"
    assert "nothing_due" not in detail


@pytest.mark.parametrize(
    ("seed", "replays"),
    [
        (27, 8),
        # one of them had more than the instalments to pay: it paid the late interest, as booked
        (851, 4),
        # the later date of one of them is past the delay's last day: not there, whenever it came
        (924, 2),
    ],
)
def test_a_division_read_at_two_ends_is_replayed_once(
    monkeypatch: pytest.MonkeyPatch, seed: int, replays: int
) -> None:
    """The replays made, not only those announced, stay within the nine of an acceleration: a
    division read for the two ends is not read again with the payments' other dates."""
    calls, small = _counting(monkeypatch), _drawn(random.Random(seed))
    assert _stated(_facts(small), small) == ("unpaid", "")
    assert len(calls) == replays


#: What a payment went through: allocated here (so much), taken back, put on another file (what is
#: left of it), returned by the bank (the day, how much).
type _Step = int | str | tuple[int, int]


def _by_hand(
    older: _Older,
    lines: Sequence[tuple[int, ...]],
    notice: tuple[int, int, int],
    *pays: tuple[int, tuple[int, int], tuple[_Step, ...]],
) -> _Small:
    """A loan's instalments (day, capital, interest if any), its notice (receipt, last day,
    acceleration) and its payments, in the order they were posted: amount, booking and value days,
    steps; the rest waits."""
    known = []
    for k, (amount, (booking, value), steps) in enumerate(pays):
        paid = _Payment(amount, _on(booking), _on(value), name=f"P{k}")
        for step in steps:
            if isinstance(step, int):
                paid.allocate(FILE, step)
            elif isinstance(step, tuple):
                paid.bank_return(_on(step[0]), step[1])
            elif step == "back":
                paid.take_back()
            else:
                paid.allocate(OTHER)
        known.append(_Known(paid, (), f"{k} ", True))
    return _Small(older, tuple(_Due(*x) for x in lines), {}, tuple(known), *notice)


#: 1 of late interest and 1 of capital due before our start; the notice received on day 8.
_LATE, _NOTICE = (_Older(0, 1, 0, 1), [(17, 3)]), (8, 15, 20)
#: 1 paid on day 2, returned on day 10; 5 paid.
_GONE, _STAYS = (1, (2, 2), (1, (10, 1))), (5, (3, 3), (5,))
_NOTHING = "nothing_due:2025-08-28:2025-08-28"


@pytest.mark.parametrize(
    ("small", "stated", "every"),
    [
        # 8 waiting since day 1: 1 of it here pays the late interest, what the bank took back since
        # the capital, and the 5 nothing; none of it, or all, leaves nothing unpaid
        (
            _by_hand(*_LATE, _NOTICE, (8, (1, 1), ()), _GONE, _STAYS),
            f"payment_date:2025-08-22:2025-08-22,payment_pending:2025-08-21:matched,{_NOTHING}:paid_or_unpaid",
            {"unpaid", "nothing due"},
        ),
        # waiting since a day between the two dates of the one returned
        (
            _by_hand(
                *_LATE, _NOTICE, (8, (4, 4), ()), (1, (2, 5), (1, (10, 1))), (5, (6, 6), (5,))
            ),
            f"payment_date:2025-08-22:2025-08-25:part,payment_pending:2025-08-24:matched,{_NOTHING}:paid_or_unpaid",
            {"unpaid", "nothing due"},
        ),
        # made the same day: which came first the file does not say
        (
            _by_hand(*_LATE, _NOTICE, (8, (2, 2), (8, "back")), _GONE, _STAYS),
            f"payment_taken_back:2025-08-22,payment_date:2025-08-22:2025-08-22,{_NOTHING}:paid_or_unpaid",
            {"nothing due"},
        ),
        # made after it, sent it nowhere else; nor does what is sure to have been there
        (
            _by_hand(*_LATE, _NOTICE, (8, (3, 3), ()), _GONE, (5, (4, 4), (5,))),
            "nothing due",
            {"nothing due"},
        ),
        (
            _by_hand(*_LATE, _NOTICE, (2, (1, 1), (2,)), _GONE, _STAYS),
            "nothing due",
            {"nothing due"},
        ),
        # nor when none but it came while that was there
        (
            _by_hand(*_LATE, _NOTICE, (8, (2, 2), (8, "back")), _GONE, (5, (1, 1), (5,))),
            "nothing due",
            {"nothing due"},
        ),
        # what the bank left on day 4, dated then by the ledger, was there from day 1, and may be
        # lost for the instalment of day 4; returned since, it is paid in the delay
        (
            _by_hand(
                _Older(0, 0, 0, 0),
                [(4, 2), (17, 3)],
                (10, 15, 20),
                (6, (1, 1), (6, (4, 1), 5, (11, 5))),
                (6, (13, 13), (6,)),
            ),
            "payment_date:2025-08-21:2025-08-21,nothing_due:2025-08-30:2025-08-30:paid_or_unpaid",
            {"paid", "nothing due"},
        ),
        # its two bank dates around it, one of them the day the instalment fell due: 3 and 1 pay 4
        (
            _by_hand(
                _Older(0, 0, 0, 0),
                [(12, 4)],
                (12, 19, 21),
                (6, (10, 12), (6, (11, 3), 3)),
                (1, (17, 17), ()),
            ),
            "payment_date:2025-08-30:2025-09-01:part,payment_pending:2025-09-06:matched,"
            "payment_ahead:2025-08-30,payment_ahead:2025-08-31",
            {"paid", "unpaid"},
        ),
        # there at the receipt on one of its two dates only, and gone; another came in its place
        (
            _by_hand(
                _Older(1, 1, 1, 2),
                [(7, 5)],
                (16, 20, 22),
                (8, (3, 3), (4, (20, 2), 6)),
                (6, (13, 18), (6, (20, 6))),
                (2, (19, 19), (2,)),
            ),
            "payment_date:2025-08-23:2025-08-23,payment_date:2025-09-02:2025-09-07,"
            "payment_ahead:2025-08-23,payment_ahead:2025-09-08,"
            "imputation:2025-09-09,nothing_due:2025-09-05:2025-09-05:paid_or_unpaid",
            {"paid", "unpaid", "nothing due"},
        ),
        # 6 of them never put back here since the bank returned 1, 5 of them on day 10
        (
            _by_hand(
                _Older(0, 0, 0, 2),
                [(17, 3)],
                _NOTICE,
                (6, (-7, -7), (1, (-3, 1), (10, 5))),
                (5, (2, 2), (5,)),
            ),
            f"payment_date:2025-08-13:2025-08-13,{_NOTHING}:unpaid",
            {"unpaid", "nothing due"},
        ),
        # one of another file until day 13, here since: the ledger dates it that day, with the one
        # that was here and left
        (
            _by_hand(
                _Older(0, 0, 0, 2),
                [(17, 3)],
                (14, 18, 20),
                (4, (13, 13), (4, "back", "elsewhere", (17, 4))),
                (7, (5, 3), ("elsewhere", (13, 1), 6)),
            ),
            "payment_taken_back:2025-09-02,payment_date:2025-08-25:2025-08-23:part,"
            "nothing_due:2025-09-03:2025-09-03:unpaid",
            {"unpaid", "nothing due"},
        ),
        # the 3 leave on the last day the older sums they paid; dated that day the last 4 pay those,
        # though the ledger dates past it what was allocated again of the payment
        (
            _by_hand(
                _Older(1, 0, 0, 2),
                [(1, 3, 1), (10, 3, 2)],
                (7, 12, 13),
                (3, (-7, -7), (3, (12, 3))),
                (4, (10, 10), (4,)),
                (6, (11, 12), (4, (15, 1), 5)),
            ),
            "payment_date:2025-08-31:2025-09-01:part,imputation:2025-09-01",
            {"paid", "unpaid"},
        ),
        # 7 of them, 4 beyond what was due then: kept or lost, and the others' own, are more than
        # the budget reads
        (
            _by_hand(
                _Older(1, 0, 0, 2),
                [(1, 3, 1), (10, 3, 2)],
                (7, 12, 13),
                (7, (-7, -7), (7, (12, 7))),
                (4, (10, 10), (4,)),
                (6, (11, 12), (4, (15, 1), 5)),
            ),
            "readings_beyond_budget:10",
            {"paid", "unpaid", "nothing due"},
        ),
        # one of three dates: on the second alone, the day the instalment falls due, it pays it
        # before the receipt; each is read, whatever the order (« paid » was said, or not)
        (
            _by_hand(
                _Older(0, 0, 0, 0),
                [(3, 1), (12, 2)],
                (4, 9, 12),
                (1, (6, 6), (1,)),
                (4, (-4, 4), (4,)),
                (3, (2, 4), ("elsewhere", (3, 2), 1)),
            ),
            "readings_beyond_budget:11",
            {"paid", "nothing due"},
        ),
        # whole here on the last day, on either of its dates: the day the ledger gives what was
        # allocated again since is none it may have come on
        (
            _by_hand(
                _Older(2, 1, 1, 2),
                [(9, 3)],
                (16, 21, 25),
                (6, (9, 9), (6,)),
                (6, (13, 21), (6, (22, 3), 3)),
            ),
            "payment_date:2025-09-02:2025-09-10,nothing_due:2025-09-05:2025-09-05:paid",
            {"nothing due", "paid"},
        ),
        # a part of it returned on the last day itself left its place like one returned before it
        (
            _by_hand(_Older(0, 0, 0, 0), [(9, 1)], (16, 18, 20), (3, (12, 10), (1, 2, (18, 1), 2))),
            "payment_date:2025-09-01:2025-08-30:part,"
            "nothing_due:2025-09-05:2025-09-05:paid_or_unpaid",
            {"nothing due"},
        ),
        # there by the receipt on one of its two dates, whole then and gone by the last day, beside
        # one that may have been there: come before the instalment fell due it paid none of it, so
        # something was due (on 92b16be « nothing due » was left possible)
        (
            _by_hand(
                _Older(0, 0, 0, 0), [(5, 1)], (6, 8, 10), (3, (4, 7), (3, (8, 3))), (3, (8, 8), ())
            ),
            "payment_date:2025-08-24:2025-08-27,payment_pending:2025-08-28:matched,"
            "payment_ahead:2025-08-24,nothing_due:2025-08-26:2025-08-26:paid_or_unpaid",
            {"paid", "unpaid", "nothing due"},
        ),
        # there by the receipt on one of its two dates, gone by the last day, beside one all there:
        # both dates are read, so nothing is left possible beside what they find
        (
            _by_hand(
                _Older(0, 0, 0, 1),
                [(12, 4)],
                (11, 16, 17),
                (2, (11, 7), (2, (12, 2))),
                (4, (8, 8), (4, (19, 2))),
            ),
            "payment_date:2025-08-31:2025-08-27,payment_ahead:2025-08-28,imputation:2025-09-05,"
            "nothing_due:2025-08-31:2025-08-31:unpaid",
            {"unpaid", "nothing due"},
        ),
        # 10 due on day 5, claimed on day 8, 1 due on day 9: 3, 1 and 1 booked on day 5, valued on
        # day 3; 5 on days 9 and 6, 1 of them here. Four dated twice are past the budget one by
        # one; read together, no reading finds nothing due, though the three of day 5 and the 5 of
        # day 6 leave nothing
        (
            _by_hand(
                _Older(0, 0, 0, 0),
                [(5, 10), (9, 1)],
                (8, 15, 20),
                *((x, (5, 3), (x,)) for x in (3, 1, 1)),
                (5, (9, 6), (1,)),
            ),
            "payment_date:2025-08-29:2025-08-26:pending,"
            + "payment_date:2025-08-25:2025-08-23," * 3
            + "payment_ahead:2025-08-23,"
            + "nothing_due:2025-08-28:2025-08-28:paid_or_unpaid",
            {"paid", "unpaid", "nothing due"},
        ),
    ],
)
def test_a_payment_that_left_beside_one_not_all_there(
    small: _Small, stated: str, every: set[str]
) -> None:
    """Money the bank took back, beside a payment of which any part may have been there: stated only
    when every part says it, and every outcome left is said."""
    assert _stated(_facts(small), small) == (
        (stated, "") if len(every) == 1 and stated in every else (None, stated)
    )
    assert _every(small, random.Random(0), None) == every


@pytest.mark.parametrize(
    ("seed", "stated"),
    [
        # one taken back since is there on no later date of the least: read again on its first alone
        (
            950456352,
            (
                None,
                "payment_taken_back:2025-08-23,payment_pending:2025-08-26:matched,"
                "nothing_due:2025-09-03:2025-09-03:paid_or_unpaid",
            ),
        ),
        # 4 of 8 cents allocated on the first day, the others back on the seventh: on the seventh,
        # all of it would have paid the 7 cents the notice claims, but only 4 of them came then; and
        # those of the first day were kept for what fell due since, or not
        (
            105988,
            (
                None,
                "payment_date:2025-08-31:2025-08-31:sent_back,payment_ahead:2025-08-31,"
                "nothing_due:2025-09-07:2025-09-07:unpaid",
            ),
        ),
        # allocated once it came back, returned by the bank on the last day: nothing of it left
        (164839, ("unpaid", "")),
        # an instalment due on the receipt's day is claimed: a payment made on it has nothing to
        # spare, and its dates are read within the budget
        (
            8102491,
            (
                None,
                "payment_date:2025-09-01:2025-09-03:sent_back,payment_taken_back:2025-09-04",
            ),
        ),
        # nothing dated in the delay but a refund come back, which may have paid the arrears there
        (
            7049220,
            (
                None,
                "payment_taken_back:2025-08-22,payment_date:2025-09-03:2025-09-01:part,"
                "payment_pending:2025-09-03:matched,nothing_due:2025-09-04:2025-09-04:paid_or_unpaid",
            ),
        ),
    ],
)
def test_what_is_stated_of_a_refund_come_back(seed: int, stated: tuple[str | None, str]) -> None:
    small = _drawn(random.Random(seed), _sent_back)
    assert _stated(_facts(small), small) == stated
    _check(seed, _sent_back)


@pytest.mark.parametrize("some", [(3, 5), (5, 3)])
def test_a_payment_turned_to_two_of_its_dates_is_read_on_the_later(some: tuple[int, int]) -> None:
    """A group of payments may hold two of the dates of one of them: the outcome never turns on the
    order the group gives them in (a set's, another one in each process)."""
    paid = CashEvent("P-1", _on(1), 1_000, "payment", payment_id="P")
    turn = [("P", _on(1), _on(d)) for d in some]
    assert readings.turned([[paid]], [], [[], turn]) == [
        [paid],
        [dataclasses.replace(paid, date=_on(5))],
    ]
