"""M3b-3 review round 12: a payment, whatever became of it, is read at two ends (`engine.readings`);
what they give is what every history of the file gives.

A file of a few cents whose payments were allocated in steps, taken back, put on another file, put
back, returned by the bank in part, refunded, or still wait (`test_payment_allocations._Payment`:
the ledger's own functions, read by the engine's loader) is replayed by the engine, and by brute
force here: each payment on each of its lawful dates, at any amount the file may have held of it on
each day, falling only by what the bank took back; each divided among the debts it may pay in every
way, to the cent; the notice's instalments by the pack's order, or first. Nothing here comes from
`engine.readings` or `engine.debts`."""

from __future__ import annotations

import dataclasses
import itertools
import random
from collections import Counter
from collections.abc import Iterator, Mapping, Sequence
from datetime import date, timedelta
from typing import NamedTuple

import pytest
from hypothesis import assume, given, settings
from hypothesis import strategies as st
from test_engine_debts import _file
from test_engine_readings import _acc, _counting, _notice
from test_payment_allocations import FILE, OTHER, _Payment

from collectoo_worker.engine import readings, replay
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


def _drawn(rnd: random.Random) -> _Small:
    """A loan, its notice and its acceleration, up to two other debts, one to three payments."""
    days, most = sorted(rnd.sample(range(1, 18), rnd.choice([1, 2, 2, 3]))), rnd.choice([3, 4, 6])
    lines = tuple(_Due(d, rnd.randint(0, most), rnd.choice([0, 0, 1, 2])) for d in days)
    older = _Older(*(rnd.choice([0, 0, 1, 2]) for _ in range(4)))
    receipt = rnd.randint(max(1, days[0] - 1), 18)
    last = receipt + rnd.choice([4, 5, 7])
    early = rnd.random() < 0.3
    others: dict[str, _Debt] = {}
    for name in ("X", "Y")[: rnd.choice([0, 0, 1, 1, 2])]:
        if rnd.random() < 0.3:
            free = [d for d in range(-7 if early else 1, 26) if d]
            own = sorted(rnd.sample(free, rnd.randint(1, 2)))
            others[name] = _Debt(
                rnd.randint(0, 3), None, tuple(_Due(d, rnd.randint(1, most), 0) for d in own)
            )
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
            _lived(rnd, paid, marks, acceleration)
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
    day between the least and the most the file may have held, less only by what the bank took."""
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
        still = waits or not some or date.max in {left[i] for i in there}
        gone = pay.left(day) - pay.left(date.max) if still else 0
        if not (waits or some or date.max in left.values()):
            gone = 0
        return some, max(some, min(pay.left(day), p.held + free + gone) if day >= own[0] else 0)

    end = _on(last)
    as_is = []
    for later in own:
        on = {i: max(made[i], later) if made[i] in own else made[i] for i in left}
        there = [(on[i], left[i], pay.minor[i]) for i in left if on[i] <= end and left[i] > on[i]]
        as_is.append(tuple(sorted(there)))
    lawful = {*own, *(made[i] for i in left)}
    if waits and pay.not_before and pay.not_before > START:
        lawful.add(pay.not_before)
    out = {*as_is}
    for day in sorted(lawful):
        # on a day of the ledger's alone, what the file held before it was as it is
        before = [()] if day in own else [tuple(x for x in one if x[0] < day) for one in as_is]
        if day > end:
            out.update(before)
            continue
        cuts = sorted({d for d, m in pay.gone if m and day < d <= end})
        taken_on = [sum(m for d, m in pay.gone if d == cut) for cut in cuts]
        bounds = []
        for since, until in itertools.pairwise((day, *cuts, end + DAY)):
            some = [between(since + k * DAY) for k in range((until - since).days)]
            bounds.append((max(low for low, _high in some), min(high for _low, high in some)))
        ways: list[tuple[int, ...]] = [(x,) for x in range(bounds[0][0], bounds[0][1] + 1)]
        for (low, high), took in zip(bounds[1:], taken_on, strict=True):
            ways = [
                (*w, x) for w in ways for x in range(max(low, w[-1] - took), min(high, w[-1]) + 1)
            ]
        for way in ways:
            pieces = [
                (day, cut, a - b) for cut, (a, b) in zip(cuts, itertools.pairwise(way), strict=True)
            ]
            pieces.append((day, date.max, way[-1]))
            for was in before:
                out.add(tuple(sorted((*was, *(x for x in pieces if x[2] > 0)))))
    return [
        tuple((_since(a), NEVER if b == date.max else _since(b), x) for a, b, x in way)
        for way in sorted(out)
    ]


def _shared(left: int, room: Sequence[int]) -> Iterator[tuple[int, ...]]:
    if len(room) <= 1:
        yield (left,) if room else ()
        return
    for x in range(max(0, left - sum(room[1:])), min(room[0], left) + 1):
        for others in _shared(left - x, room[1:]):
            yield (x, *others)


def _divided(small: _Small, cash: Sequence[_Piece]) -> set[tuple[tuple[int, int], ...]] | None:
    """What each piece puts on the loan, and what none of the debts could take of it, in every
    division: on the debts it names as far as they owed on its day, then on the others due — what
    fell due of those named since, too —, then on those due later. None: too many."""
    names, count = [LOAN, *small.others], 0
    none = (0,) * len(names)

    def owes(name: str, day: int) -> tuple[int, int]:
        """On `day`, at our start for one before it; and what of it fell due since."""
        if name == LOAN:
            return sum(small.older) + sum(
                x.capital + x.interest for x in small.lines if x.day <= day
            ), 0
        debt = small.others[name]
        due = [x for x in debt.lines or () if x.day <= max(day, 0)]
        since = sum(x.capital + x.interest for x in due if x.day > day)
        return debt.owed + sum(x.capital + x.interest for x in due), since

    def later(name: str, day: int) -> bool:
        due = None if name == LOAN else small.others[name].due
        return due is not None and due > max(day, 0)

    type Held = tuple[tuple[int, tuple[int, ...]], ...]
    ways: dict[tuple[tuple[int, ...], Held], set[tuple[tuple[int, int], ...]]] = {(none, ()): {()}}
    for k, p in enumerate(cash):
        after: dict[tuple[tuple[int, ...], Held], set[tuple[tuple[int, int], ...]]] = {}
        for (paid, held), got in ways.items():
            gone = [x for m, x in held if cash[m].left <= p.day]
            kept = tuple((m, x) for m, x in held if cash[m].left > p.day)
            now = tuple(a - sum(x[n] for x in gone) for n, a in enumerate(paid))
            room = [max(owes(d, p.day)[0] - now[n], 0) for n, d in enumerate(names)]
            newer = [min(owes(d, p.day)[1], room[n]) for n, d in enumerate(names)]
            named = [n for n, d in enumerate(names) if d in p.named]
            others = [n for n in range(len(names)) if n not in named]
            waits = [n for n in others if later(names[n], p.day)]
            blocks = [
                [(n, room[n] - newer[n]) for n in named],
                [(n, room[n]) for n in others if n not in waits]
                + [(n, newer[n]) for n in named if newer[n]],
                [(n, room[n]) for n in waits],
            ]
            parts = [(none, p.amount)]
            for block in blocks:
                some, parts = parts, []
                for put, left in some:
                    takes = min(left, sum(x for _n, x in block))
                    for share in _shared(takes, [x for _n, x in block]):
                        on = [*put]
                        for (n, _x), v in zip(block, share, strict=True):
                            on[n] += v
                        parts.append((tuple(on), left - takes))
            count += len(parts)
            if count > DIVISIONS:
                return None
            for put, left in parts:
                here = (*kept, (k, put)) if p.left < NEVER else kept
                key = (tuple(a + b for a, b in zip(now, put, strict=True)), here)
                after.setdefault(key, set()).update((*g, (put[0], left)) for g in got)
        ways = after
    return set().union(*ways.values())


def _decides(small: _Small, cash: Sequence[_Piece], on: Sequence[tuple[int, int]]) -> set[str]:
    """What a division says of the notice, by the pack's order and by its instalments first: the
    arrears are the instalments due by its receipt."""

    def due(day: int) -> list[tuple[int, str, int]]:
        older = [(-1, c, x) for c, x in zip("ilbc", small.older, strict=True)]
        lines = [x for x in small.lines if x.day <= max(day, 0)]
        return older + [
            y for x in lines for y in ((x.day, "i", x.interest), (x.day, "c", x.capital))
        ]

    def there(k: int, day: int, *, before: bool) -> bool:
        p = cash[k]
        came = p.day < day if before else p.day <= day
        return came and p.left > day

    def pack(day: int, *, before: bool) -> int:
        took: list[Counter[str]] = []
        for k, p in enumerate(cash):
            if p.day > day or (before and p.day == day):
                break
            live: Counter[str] = Counter()
            for m, before_it in enumerate(took):
                if cash[m].left > p.day:
                    live.update(before_it)
            rest, pays = on[k][0], Counter[str]()
            for sort in "ilbc":
                owes = sum(x for _d, o, x in due(p.day) if o == sort) - live[sort]
                pays[sort] = max(0, min(rest, owes))
                rest -= pays[sort]
            took.append(pays)
        unpaid = 0
        for c in "ic":
            pool = sum(x[c] for k, x in enumerate(took) if there(k, day, before=before))
            for since, o, x in due(day):
                if o == c:
                    unpaid += max(x - pool, 0) if since <= small.receipt else 0
                    pool = max(pool - x, 0)
        return unpaid

    def first(day: int, *, before: bool) -> int:
        def claimed(day: int) -> int:
            return sum(x for d, c, x in due(day) if c in "ic" and d <= small.receipt)

        paid = 0
        for k, p in enumerate(cash):
            if there(k, day, before=before):
                paid += max(0, min(sum(on[k]), claimed(p.day) - paid))
        return claimed(day) - paid

    out = set()
    for read in (pack, first):
        if read(small.last, before=False) > 0:
            out.add("unpaid")
        else:
            out.add("paid" if read(small.receipt, before=True) > 0 else "nothing due")
    return out


def _every(small: _Small, rnd: random.Random, stated: str | None) -> set[str]:
    """What the histories of the file say of the notice; up to the first that says another thing
    than `stated`."""
    ways = [_histories(p, small.last) for p in small.pays]
    count = 1
    for some in ways:
        count *= len(some)
    files = (
        itertools.product(*ways)
        if count <= HISTORIES
        else (tuple(rnd.choice(some) for some in ways) for _ in range(HISTORIES))
    )
    out: set[str] = set()
    for file in files:
        cash = []
        for p, way in zip(small.pays, file, strict=True):
            # what the file held was posted in its order, what waits would come after the others
            posted_on = Counter[int]()
            for k, (a, b, x) in enumerate(sorted(way, key=lambda x: (-x[1], x[0]))):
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


def _check(seed: int) -> str:
    """What the engine states, every history says; what it leaves undetermined, it says it may be
    all they say. How the file was read."""
    rnd = random.Random(seed)
    small = _drawn(rnd)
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
    return "undetermined"


@settings(max_examples=400, deadline=None)
@given(seed=st.integers(0, 2**32 - 1))
def test_what_is_stated_is_what_every_history_of_the_payments_says(seed: int) -> None:
    assume(_check(seed) != "too many divisions")


@pytest.mark.parametrize(
    ("seed", "stated"),
    [
        # a payment of two dates taken back and put back in part: its two ends are not its two dates
        (3954, ("unpaid", "")),
        (
            1917,
            (
                None,
                "payment_date:2025-08-30:2025-09-01,"
                "nothing_due:2025-09-01:2025-09-01:paid_or_unpaid",
            ),
        ),
        # one that stayed, but for the day it was made on, is named by its dates
        (677, (None, "payment_date:2025-08-29:2025-09-03,payment_pending:2025-08-29:matched")),
        # money allocated here after the last day is no money of the delay at its earlier date
        (
            10118,
            (
                None,
                "payment_pending:2025-08-29:matched,"
                "nothing_due:2025-08-29:2025-08-29:paid_or_unpaid",
            ),
        ),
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
        # it left before its later date, that alone would be read: another came meanwhile
        (3348691854, (None, "payment_date:2025-09-03:2025-09-11")),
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
                "payment_date:2025-08-25:2025-08-23,payment_taken_back:2025-08-29,"
                "nothing_due:2025-08-25:2025-08-25:paid_or_unpaid",
            ),
        ),
        # of one date, read as it was at the least though it left
        (1675, ("unpaid", "")),
        # in a file of one debt, it leaves nothing for another one to pay
        (1327, (None, "payment_taken_back:2025-08-28,payment_date:2025-08-30:2025-09-04")),
        # another came on the day of the receipt: the notice did not find it
        (
            2566,
            (
                None,
                "payment_date:2025-09-04:2025-09-06,several_debts_imputation:2025-09-11,"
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
                "several_debts_imputation:2025-09-08,imputation:2025-09-08,"
                "nothing_due:2025-09-01:2025-09-01:paid_or_unpaid",
            ),
        ),
        # another's due day past the last day falls between no dates of the delay
        (
            383,
            (
                None,
                "payment_pending:2025-08-27:matched,payment_date:2025-09-05:2025-09-10,"
                "nothing_due:2025-09-02:2025-09-02:paid_or_unpaid",
            ),
        ),
        # one that left between its two dates: the arrears it leaves unpaid, another may have paid
        (
            1187853560,
            (
                None,
                "payment_taken_back:2025-08-13,nothing_due:2025-09-04:2025-09-04:paid_or_unpaid",
            ),
        ),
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
        (
            23391,
            (
                None,
                "payment_date:2025-08-29:2025-08-27,nothing_due:2025-09-06:2025-09-06:paid_or_unpaid",
            ),
        ),
        # an instalment due on the day of the receipt is one the notice claims
        (1521, (None, "payment_pending:2025-08-30:matched")),
        # an allocation taken back since is none of the days the payment may have been there from
        (
            11140,
            (
                None,
                "payment_taken_back:2025-08-24,payment_pending:2025-08-29:matched,"
                "imputation:2025-08-31,nothing_due:2025-08-27:2025-08-27:paid_or_unpaid",
            ),
        ),
        # money the bank took back after another came: the plain rule reads none
        (11195, (None, "readings_beyond_budget:10")),
        # there: all the loan could take, not only what the other debts could not
        (
            6931,
            (
                None,
                "several_debts_imputation:2025-08-31,"
                "nothing_due:2025-08-26:2025-08-26:paid_or_unpaid",
            ),
        ),
        # nor less of a payment naming this loan alone
        (1242, ("nothing due", "")),
        # held from its first day at the least too: read on its other day in both ends
        (
            1774,
            (
                None,
                "payment_taken_back:2025-08-24,imputation:2025-09-09,"
                "nothing_due:2025-09-02:2025-09-02:paid_or_unpaid",
            ),
        ),
        # the same money listed in another order is one reading, not two (nine at most)
        (
            2687,
            (
                None,
                "payment_date:2025-08-27:2025-09-04,payment_date:2025-09-05:2025-09-03,"
                "several_debts_imputation:2025-09-08,"
                "nothing_due:2025-09-04:2025-09-04:paid_or_unpaid",
            ),
        ),
        # one due on the day of the receipt is claimed: money made before it may be lost for it
        (2750, (None, "readings_beyond_budget:10")),
        # the plain rule replays no division the first one is
        (49, ("unpaid", "")),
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
                "imputation:2025-09-03",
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
        (1355, ("unpaid", "")),
        # an instalment due on the first of the days it may have come is paid on each of them
        (8004, (None, "payment_pending:2025-09-05:matched")),
        # due on the later of its two dates, before the receipt, it is paid on that one alone
        (
            27039,
            (
                None,
                "payment_date:2025-09-06:2025-09-09,imputation:2025-09-08,"
                "nothing_due:2025-09-01:2025-09-01:paid_or_unpaid",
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
_NOTHING = "nothing_due:2025-08-28:2025-08-28:unpaid"


@pytest.mark.parametrize(
    ("small", "stated", "every"),
    [
        # 8 waiting since day 1: 1 of it here pays the late interest, what the bank took back since
        # the capital, and the 5 nothing; none of it, or all, leaves nothing unpaid
        (
            _by_hand(*_LATE, _NOTICE, (8, (1, 1), ()), _GONE, _STAYS),
            f"payment_date:2025-08-22:2025-08-22,payment_pending:2025-08-21:matched,{_NOTHING}",
            {"unpaid", "nothing due"},
        ),
        # waiting since a day between the two dates of the one returned
        (
            _by_hand(
                *_LATE, _NOTICE, (8, (4, 4), ()), (1, (2, 5), (1, (10, 1))), (5, (6, 6), (5,))
            ),
            f"payment_date:2025-08-22:2025-08-25,payment_pending:2025-08-24:matched,{_NOTHING}",
            {"unpaid", "nothing due"},
        ),
        # made the same day: which came first the file does not say
        (
            _by_hand(*_LATE, _NOTICE, (8, (2, 2), (8, "back")), _GONE, _STAYS),
            f"payment_taken_back:2025-08-22,payment_date:2025-08-22:2025-08-22,{_NOTHING}",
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
            "payment_date:2025-08-30:2025-09-01,payment_pending:2025-09-06:matched",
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
            f"payment_date:2025-08-13:2025-08-13,{_NOTHING}",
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
            "payment_taken_back:2025-09-02,payment_date:2025-08-25:2025-08-23,"
            "nothing_due:2025-09-03:2025-09-03:unpaid",
            {"unpaid", "nothing due"},
        ),
        # the 7 leave on the last day the older sums they paid; dated that day the last 4 pay those,
        # though the ledger dates past it what was allocated again of the payment
        (
            _by_hand(
                _Older(1, 0, 0, 2),
                [(1, 3, 1), (10, 3, 2)],
                (7, 12, 13),
                (7, (-7, -7), (7, (12, 7))),
                (4, (10, 10), (4,)),
                (6, (11, 12), (4, (15, 1), 5)),
            ),
            "payment_date:2025-08-31:2025-09-01,imputation:2025-09-01",
            {"paid", "unpaid"},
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
            "readings_beyond_budget:10",
            {"paid", "nothing due"},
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
