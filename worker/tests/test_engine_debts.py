"""M3b-3 review rounds 10 and 11 (new:third-debt-order-never-read, new:pro-rata-order-between-the-
ends-said-paid, new:returned-payment-on-another-debt-in-turn-never-read): what each payment of a
file pays of its debts when the debtor did not say (C. civ. 1342-10; `engine.debts`; OQ-21, founder
question 36).

A notice was left without effect, or not, only when every division of the payments among the debts
they may pay says the same. The engine replays those at the ends; here a model file is divided in
every way, to the cent, and a real one in ways drawn at random."""

from __future__ import annotations

import dataclasses
import itertools
import random
from collections import Counter
from collections.abc import Iterator, Mapping, Sequence
from datetime import date, timedelta
from functools import lru_cache
from types import MappingProxyType
from typing import Any, NamedTuple

import pytest
from hypothesis import assume, example, given, settings
from hypothesis import strategies as st
from loader_dates import as_loaded
from test_engine_readings import _acc, _counting, _notice

from collectoo_worker import golden
from collectoo_worker.engine import debts, readings, replay
from collectoo_worker.engine.facts import (
    CashEvent,
    Delta,
    Facts,
    Hold,
    Item,
    PendingMoney,
    ScheduleLine,
)
from collectoo_worker.engine.packs import COMPONENTS
from collectoo_worker.payments.allocation import Family, Line, Policy, Slot

CASES = golden.GOLDEN / "professional_loan"
A, B, Z = "PRO-2022-7", "PRO-2023-8", "PRO-2024-9"
START = date(2025, 8, 20)


# -- a model file ----------------------------------------------------------------------------------


class _Made(NamedTuple):
    """A payment of a model file: the debts it names; what each debt would owe at it, had no payment
    been made; the one before which the bank took it back; the debts not due yet, paid after the
    others; of what the others owe, what fell due since it, made before our start; and what each
    loan owes after it, that it may pay ahead."""

    amount: int
    named: tuple[str, ...]
    owed: Mapping[str, int]
    back: int | None = None
    later: tuple[str, ...] = ()
    newer: Mapping[str, int] = MappingProxyType({})
    ahead: Mapping[str, int] = MappingProxyType({})


class _Loan(NamedTuple):
    """L: sums older than its notice's claims, an instalment due before any payment and one due at
    payment `pivot`, both claimed; the notice received at payment `receipt`; an interest due since,
    at payment `after`; and what it owes that the pack pays last (`behind`: its late interest, when
    the notice claims interest alone)."""

    older: int
    first: int
    last: int
    pivot: int = 0
    receipt: int = 0
    interest: int = 0
    after: int = 99
    behind: int = 0

    def ranked(self, n: int) -> tuple[int, int, int, int]:
        """What it owes at payment `n`, in the pack's order; of the claims, those due by then."""
        due = self.first + (self.last if n >= self.pivot else 0)
        return self.older, self.interest if n >= self.after else 0, due, self.behind

    def owed(self, n: int) -> int:
        return sum(self.ranked(n))


class _Put(NamedTuple):
    """What a payment puts on L: on what was due then, and for what falls due after."""

    due: int
    ahead: int = 0


type _Entry = tuple[int, int, int]  # at which payment, of which, how much


def _entries(loan: _Loan, file: Sequence[_Made], puts: Sequence[_Put]) -> Iterator[_Entry]:
    """What pays L, in order: before each payment what is kept of those there, as far as L owes by
    then; then its own."""
    out: list[_Entry] = []
    kept = [x.ahead for x in puts]
    for n in range(len(puts) + 1):
        there = [m for m in range(n) if (file[m].back or 99) > n]
        for m in there:
            paid = sum(x for _at, k, x in out if k in there)
            if now := max(min(kept[m], loan.owed(n) - paid), 0):
                out.append((n, m, now))
                kept[m] -= now
        if n < len(puts):
            out.append((n, n, puts[n].due))
    yield from out


def _taken(loan: _Loan, file: Sequence[_Made], puts: Sequence[_Put]) -> list[list[int]]:
    """What each entry pays of what the loan owes, by the pack's order, beside those there then."""
    took: list[tuple[int, list[int]]] = []
    for n, m, left in _entries(loan, file, puts):
        there = [x for k, x in took if (file[k].back or 99) > n]
        paid = [sum(x) for x in zip([0] * 4, *there, strict=True)]
        pays = []
        for owes, was in zip(loan.ranked(n), paid, strict=True):
            pays.append(min(left, max(owes - was, 0)))
            left -= pays[-1]  # noqa: PLW2901 - what the next sum gets
        took.append((m, pays))
    return [x for _m, x in took]


type _Paid = list[dict[str, int]]


def _booked(  # noqa: PLR0912 - a replay, step by step
    file: Sequence[_Made],
    orders: Mapping[str, debts.Order],
    loan: _Loan | None = None,
    puts: list[_Put] | None = None,
) -> list[debts.Payment]:
    """The payments as a replay books them in `orders` (`_Run._in_order`, `_Run._spend`); `puts`:
    what each puts on L."""
    count, there = len(file), Counter[str]()
    puts = [] if puts is None else puts
    paid: list[Counter[str]] = []
    out: list[debts.Payment] = []

    def owes(n: int) -> int:
        return loan.owed(n) if loan is not None else file[min(n, count - 1)].owed.get("L", 0)

    for n, p in enumerate(file):
        for m, q in enumerate(file[:n]):
            if q.back == n:
                there.subtract(paid[m])
        # what is kept for L is spent once it owes more
        for m, q in enumerate(file[:n]):
            left = puts[m].ahead - (paid[m]["L"] - puts[m].due)
            now = max(min(left, owes(n) - there["L"]), 0) if (q.back or 99) > n else 0
            paid[m]["L"] += now
            there["L"] += now
        owed = {d: max(x - there[d], 0) for d, x in p.owed.items()}
        # what those before it paid went on the older first
        since = {d: min(x, owed[d]) for d, x in p.newer.items()}
        owed = {d: x - since.get(d, 0) for d, x in owed.items()}
        owed |= {debts.since(d): x for d, x in since.items()}
        took: Counter[str] = Counter()
        left, ahead = p.amount, 0
        for group, most in orders.get(f"P{n}", ()):
            now = left if most is None else min(left, most)
            for d in group:
                gets = min(now, owed.get(d, 0) - took[d])
                took[d] += gets
                now, left = now - gets, left - gets
            if group[-1] == debts.AHEAD:
                stays = sum(x.ahead + x.due for m, x in enumerate(puts) if file[m].back is None)
                ahead = max(min(now, owes(count) - stays - took["L"]), 0)
                left -= ahead
            elif group[-1] == debts.LOST:
                left -= now
        for d in since:
            took[d] += took.pop(debts.since(d), 0)
        puts.append(_Put(took["L"], ahead))
        paid.append(took)
        there.update(took)
        named = tuple(d for d in p.named)
        due = tuple(d for d in p.owed if d not in (*named, *p.later))
        lost = False
        if loan is not None and loan.behind:
            before = [
                x[:3]
                for (_at, m, _x), x in zip(
                    _entries(loan, file, puts), _taken(loan, file, puts), strict=True
                )
                if m < n and _at <= n and (file[m].back or 99) > n
            ]
            lost = p.amount > sum(loan.ranked(n)[:3]) - sum(map(sum, before))
        out.append(
            debts.Payment(
                f"P{n}",
                p.amount,
                START + timedelta(days=n),
                named,
                due,
                tuple(d for d in p.later if d not in named),
                claimed=loan is None or n >= loan.pivot,
                returned_on=None if p.back is None else START + timedelta(days=p.back),
                owed=p.owed,
                newer=p.newer,
                ahead=p.ahead,
                lost=lost,
            )
        )
    for m, q in enumerate(file):
        if q.back == count:
            there.subtract(paid[m])
    for m, (q, x) in enumerate(zip(file, puts, strict=True)):  # what L owes in the end
        if (q.back or 99) > count:
            now = max(min(x.ahead - (paid[m]["L"] - x.due), owes(count) - there["L"]), 0)
            paid[m]["L"] += now
            there["L"] += now
    return [dataclasses.replace(p, paid=+x) for p, x in zip(out, paid, strict=True)]


def _read(file: Sequence[_Made], loan: _Loan | None = None) -> list[_Paid] | None:
    """What each payment pays of each debt, in the first division replayed then in the others."""
    others = _divisions(file, loan).ends()
    if others is None:
        return None
    first = debts.first("L", _booked(file, {}, loan))
    return [[dict(p.paid) for p in _booked(file, o, loan)] for o in (first, *others)]


def _divisions(file: Sequence[_Made], loan: _Loan | None = None) -> debts.Debts:
    end = file[-1].owed.get("L", 0) if loan is None else loan.owed(len(file))
    first = debts.first("L", _booked(file, {}, loan))
    return debts.Debts("L", _booked(file, first, loan), end)


def test_one_payment_is_read_on_the_loan_first_then_last() -> None:
    owed = {"L": 10, "X": 5, "Y": 8}
    assert _read([_Made(10, (), owed)]) == [[{"L": 10}], [{"X": 5, "Y": 5}]]
    assert _read([_Made(14, (), owed)]) == [[{"L": 10, "X": 4}], [{"X": 5, "Y": 8, "L": 1}]]


def test_what_a_payment_leaves_of_the_debts_it_names_goes_on_the_others_due() -> None:
    owed = {"L": 10, "X": 5, "Y": 8}
    assert _read([_Made(9, ("X",), owed)]) == [[{"X": 5, "L": 4}], [{"X": 5, "Y": 4}]]
    assert _read([_Made(4, ("X",), owed)]) == [[{"X": 4}]]
    assert _read([_Made(9, ("L", "X"), owed)]) == [[{"L": 9}], [{"X": 5, "L": 4}]]
    # Y not due yet: only what the others leave
    assert _read([_Made(9, ("X",), owed, None, ("Y",))]) == [[{"X": 5, "L": 4}]]
    assert _read([_Made(17, (), owed, None, ("Y",))]) == [[{"L": 10, "X": 5, "Y": 2}]]


def test_a_payment_of_all_that_is_due_is_read_once() -> None:
    owed = {"L": 10, "X": 5}
    assert _read([_Made(15, (), owed)]) == [[{"L": 10, "X": 5}]]
    assert _read([_Made(15, (), owed), _Made(3, (), owed)]) == [[{"L": 10, "X": 5}, {}]]
    assert _read([_Made(14, (), owed)]) == [[{"L": 10, "X": 4}], [{"X": 5, "L": 9}]]
    assert _read([_Made(7, (), {"L": 10})]) == [[{"L": 7}]]


def test_a_payment_is_shared_where_the_next_ones_then_leave_the_loan_the_less() -> None:
    """The finding's file: 505,00 € naming none, then 252,50 € naming L and X, 252,50 € naming L and
    Y, 672,85 € naming L. Shared by halves, the first leaves each of the others the room of the next
    two: L gets 672,85 €, no order of the debts gives it less than 925,35 €."""
    owed = {"L": 92_535, "X": 50_500, "Y": 50_500}
    file = [
        _Made(50_500, (), owed),
        _Made(25_250, ("L", "X"), owed),
        _Made(25_250, ("L", "Y"), owed),
        _Made(67_285, ("L",), owed),
    ]
    read = _read(file)
    assert read is not None
    assert min(sum(p.get("L", 0) for p in paid) for paid in read) == 67_285
    assert [{"X": 25_250, "Y": 25_250}, {"X": 25_250}, {"Y": 25_250}, {"L": 67_285}] in read
    for order in itertools.permutations(owed):
        one: dict[str, debts.Order] = {
            p.id: tuple(((d,), None) for d in sorted(order, key=lambda d: d not in p.named))
            for p in _booked(file, {})
        }
        assert sum(p.paid.get("L", 0) for p in _booked(file, one)) == 92_535


def test_a_payment_taken_back_is_read_on_every_other_debt_the_next_ones_name() -> None:
    """The finding's: 505,00 € naming none, taken back, then 925,35 € naming X. On X, it left all of
    the second to L; on L or on Y, 420,35 €."""
    owed = {"L": 92_535, "X": 50_500, "Y": 50_500}
    read = _read([_Made(50_500, (), owed, back=2), _Made(92_535, ("X",), owed)])
    assert read is not None
    assert [{"X": 50_500}, {"L": 92_535}] in read
    assert [{"L": 50_500}, {"X": 50_500, "L": 42_035}] in read
    assert [{"Y": 50_500}, {"X": 50_500, "Y": 42_035}] not in read  # Y paid all but by the second


def test_a_payment_taken_back_the_day_the_next_came_held_nothing_of_it() -> None:
    owed = {"L": 4, "X": 3}
    file = [_Made(2, ("L", "X"), owed, back=1), _Made(1, ("L", "X"), owed)]
    assert _read(file) == [[{"L": 2}, {"L": 1}], [{"X": 2}, {"X": 1}]]
    # there until the day after: what each paid is read whatever the other did
    read = _read([file[0]._replace(back=2), file[1]])
    assert read is not None and len(read) == 4


def test_what_fell_due_since_an_early_payment_is_a_debt_of_its_own() -> None:
    """P, 10, names X, that owed 4 on its day and 9 since; L owes 8. The 6 left of X's 4 go on L, or
    on X beyond its due: nothing says they paid what fell due of it since."""
    since = debts.since("X")
    assert since != "X" and debts.debt(since) == "X" == debts.debt("X")
    early = debts.Payment(
        "P", 10, START, ("X",), ("L",), owed={"X": 13, "L": 8}, newer={"X": 9}, ahead={"X": 9}
    )
    assert debts.first("L", [early]) == {
        "P": (
            (("X",), None),
            (("L", debts.since("L")), None),
            ((since,), None),
            ((debts.AHEAD,), None),
        )
    }
    paid = dataclasses.replace(early, paid={"X": 4, "L": 6})
    assert debts.Debts("L", [paid], 8).ends() == [
        {"P": ((("X",), None), ((debts.LOST,), 6), (("L",), None))}
    ]
    # X no loan with anything left to pay: on L alone
    assert debts.Debts("L", [dataclasses.replace(paid, ahead={})], 8).ends() == []


def test_what_a_payment_brings_beyond_what_is_due_is_kept_for_the_loan_or_lost() -> None:
    """L owes 3, then 2 more; P, 5, comes before: the 2 beyond its due are kept for it, or pay
    nothing. Naming none, P pays X's 1 first; naming X, a loan, nothing says it left it."""
    first, then = {"L": 3, "X": 1}, {"L": 5, "X": 1}
    q = _Made(1, ("X",), then)

    def read(*named: str, x: int = 0) -> list[list[int]] | None:
        file = [_Made(5, named, first, ahead={"L": 2, "X": x}), q]
        paid = _read(file)
        return None if paid is None else [[p.get("L", 0) for p in one] for one in paid]

    assert read("L") == [[5, 0], [3, 0]]
    assert read() == [[4, 1], [3, 1]]
    assert read("X") == [[4, 1], [3, 1]]
    assert read("X", x=9) == [[4, 1], [0, 1]]


def test_a_debt_with_a_part_due_since_is_no_other_s_like() -> None:
    """X owes 4, and 6 fallen due since; Y owes 5. P, 10, names none: 4 on X and the rest on what
    fell due of it since, it leaves Q, 8 for the three, X's 6 and Y's 5 to pay before the loan's 3
    — X's 6 as what is due of a debt, for a payment that names it now."""
    owed = {"L": 20, "X": 10, "Y": 5}
    p = debts.Payment("P", 10, START, (), ("L", "X", "Y"), owed=owed, paid={"L": 10})
    q = debts.Payment("Q", 8, START, ("L", "X", "Y"), (), owed=owed, paid={"L": 8})
    made = [dataclasses.replace(x, newer={"X": 6}) for x in (p, q)]
    divided = debts.Debts("L", made, 20)
    assert divided.pots == [("L",), ("X",), ("Y",)]
    assert divided.ends() == [
        {
            "P": ((("X",), None), ((debts.LOST,), 6), (("Y",), None), (("L",), None)),
            "Q": ((("Y",), None), (("L",), None)),
        }
    ]


def test_a_share_of_a_debt_pays_what_fell_due_since_after_the_rest() -> None:
    """The finding's file, 405,00 € of X's 505,00 € fallen due since the first payment: X's share,
    252,50 €, is its 100,00 € of then and 152,50 € of those."""
    owed = {"L": 92_535, "X": 50_500, "Y": 50_500}
    made = [
        debts.Payment("P", 50_500, START, (), ("L", "X", "Y"), owed=owed, paid={"L": 50_500}),
        debts.Payment("Q", 25_250, START, ("L", "X"), ("Y",), owed=owed, paid={"L": 25_250}),
        debts.Payment(
            "R", 25_250, START, ("L", "Y"), ("X",), owed=owed, paid={"L": 16_785, "Y": 8_465}
        ),
        debts.Payment(
            "S", 67_285, START, ("L",), ("X", "Y"), owed=owed, paid={"X": 50_500, "Y": 16_785}
        ),
    ]
    made[0] = dataclasses.replace(made[0], newer={"X": 40_500})
    ends = debts.Debts("L", made, 92_535).ends()
    assert ends is not None
    assert ((("X",), 10_000), ((debts.LOST,), 15_250), (("Y",), None), (("L",), None)) in [
        x["P"] for x in ends
    ]


def test_more_divisions_than_an_acceleration_reads_are_not_listed() -> None:
    owed = {"L": 40} | {f"X{k}": 10 + k for k in range(6)}
    named = [_Made(5 + k, ("L", f"X{k}"), owed) for k in range(6)]
    assert _read([_Made(31, (), owed), *named[:2]]) is not None
    assert _read([_Made(31, (), owed), *named]) is None


def test_what_is_tried_is_counted(monkeypatch: pytest.MonkeyPatch) -> None:
    """3 on L or X, each owed 3, then 2 that name X: nothing or 3 on L by nothing, 3 or all but the
    next 2 on X, six divisions, and the two sums the next make (nothing, 2). Twice, the least and
    the most on L: 16."""
    owed = {"L": 3, "X": 3}
    file = [_Made(3, (), owed), _Made(2, ("X",), owed)]
    monkeypatch.setattr(debts, "TRIED", 16)
    assert _read(file) == [[{"L": 3}, {"X": 2}], [{"X": 3}, {"L": 2}]]
    monkeypatch.setattr(debts, "TRIED", 15)
    assert _read(file) is None


@pytest.mark.parametrize(
    ("named", "reads"), [((), 2), (("X",), 2), (("L", "X"), None)], ids=["none", "one", "both"]
)
def test_a_payment_a_month_for_three_years_is_followed_or_given_up(
    named: tuple[str, ...], reads: int | None
) -> None:
    """Thirty-six payments of different amounts, each a little less than what falls due: their sums
    are more than can be tried one by one. The first names no debt; where the next name both, what
    it paid moves each of them."""
    file = [
        _Made(50 + n * 7 % 13, named if n else (), {"L": 200 + 50 * n, "X": 300 + 60 * n, "Y": 100})
        for n in range(36)
    ]
    read = _read(file)
    assert (None if read is None else len(read)) == reads


def _every(file: Sequence[_Made], end: int) -> set[tuple[_Put, ...]]:
    """What L gets of each payment in every division, to the cent: all of a payment among the debts
    it names as far as they owe — on its day, for one made before our start —, then among the
    others due, what fell due of those since too, or beyond, on a loan it names, then among those
    due later, then beyond, on any loan. What is put beyond pays what the loan owes later, no more
    than it does in the `end` — L, what is due again once the bank took back what paid it, too —, or
    nothing."""

    def shared(left: int, room: Sequence[int]) -> Iterator[tuple[int, ...]]:
        if len(room) <= 1:
            yield (left,) if room else ()
            return
        for x in range(max(0, left - sum(room[1:])), min(room[0], left) + 1):
            for others in shared(left - x, room[1:]):
                yield (x, *others)

    names = list(file[0].owed)
    one = names.index("L")
    most = [end if d == "L" else max(p.owed[d] for p in file) for d in names]
    zero = (0,) * len(names)
    # what each debt was paid, then what was put on what fell due of it since, paying nothing of it
    ways: dict[tuple[Any, ...], set[tuple[_Put, ...]]] = {((*zero, *zero), ()): {()}}
    for n, p in enumerate(file):
        after: dict[tuple[Any, ...], set[tuple[_Put, ...]]] = {}
        named = [k for k, d in enumerate(names) if d in p.named]
        waits = [k for k, d in enumerate(names) if d in p.later and k not in named]
        others = [k for k in range(len(names)) if k not in (*named, *waits)]
        for (before, held), got in ways.items():
            gone = [x for m, x in held if file[m].back == n]
            kept = tuple((m, x) for m, x in held if file[m].back != n)
            paid = [a - sum(x[k] for x in gone) for k, a in enumerate(before)]
            stay = [paid[k] - sum(x[k] for _m, x in kept) for k in range(len(names))]
            ahead = [min(p.ahead.get(d, 0), p.amount) for d in names]
            ahead[one] = min(p.ahead.get("L", 0) + paid[one] - stay[one], p.amount)
            rest = [max(p.owed[d] - paid[k], 0) for k, d in enumerate(names)]
            newer = [min(p.newer.get(d, 0), x) for d, x in zip(names, rest, strict=True)]
            owed = [a - b for a, b in zip(rest, newer, strict=True)]
            free = [max(x - paid[len(names) + k], 0) for k, x in enumerate(newer)]
            blocks = [
                [(k, 0, owed[k]) for k in named],
                [
                    *((k, 0, owed[k]) for k in others),
                    *((k, 1, free[k]) for k in others if free[k]),
                    *((k, 1, ahead[k]) for k in named if ahead[k]),
                ],
                [(k, 0, owed[k]) for k in waits],
                [(k, 1, x) for k, x in enumerate(ahead)],
            ]
            took = {(zero, zero, zero, p.amount)}
            for at, block in enumerate(blocks):
                now, took = took, set()
                room = [x for _k, _b, x in block]
                due = sum(x for _k, beyond, x in block if not beyond)
                for on, off, there, left in now:
                    least = min(left, sum(room) if at == len(blocks) - 1 else due)
                    for takes in range(least, min(left, sum(room)) + 1):
                        for share in shared(takes, room):
                            put = ([*on], [*off], [*there])
                            for (k, beyond, _x), v in zip(block, share, strict=True):
                                put[beyond][k] += v
                                put[2][k] += v if beyond and at == 1 and k in others else 0
                            cut = zip(block, share, strict=True)
                            short = {k for (k, beyond, x), v in cut if not beyond and v < x}
                            early = {k for k in short if put[1][k]}
                            if not early and not (short and takes < left):
                                took.add((*(tuple(x) for x in put), left - takes))
            for on, off, there, _left in took:
                # none of it lost for L where nothing is left of it to pay, but what none could take
                lost = off[one] <= p.ahead.get("L", 0) or all(map(int.__ge__, on, owed))
                for counts in (True, False)[: 1 + (any(off) and lost)]:
                    more = tuple(
                        min(x, max(most[k] - stay[k] - on[k], 0)) if counts else 0
                        for k, x in enumerate(off)
                    )
                    all_of = (
                        *(a + b for a, b in zip(on, more, strict=True)),
                        *(zero if counts else there),
                    )
                    key = (
                        tuple(a + b for a, b in zip(paid, all_of, strict=True)),
                        (*kept, (n, all_of)) if p.back is not None else kept,
                    )
                    ours = _Put(on[one], more[one])
                    after.setdefault(key, set()).update((*g, ours) for g in got)
        ways = after
    return set().union(*ways.values())


def _decides(loan: _Loan, file: Sequence[_Made], puts: Sequence[_Put]) -> set[str]:
    """What a division says of the notice, by the pack's imputation (the older sums and the interest
    before the claims, `behind` after them) and by the notice's instalments first."""
    entries, took = [*_entries(loan, file, puts)], _taken(loan, file, puts)

    def there(at: int, m: int, until: int) -> bool:
        """Whether what `m` paid at `at` is there when the payment `until` comes."""
        return m < until and at <= until and (file[m].back or 99) > until

    def pack(until: int) -> int:
        return sum(
            x[2] for (at, m, _a), x in zip(entries, took, strict=True) if there(at, m, until)
        )

    def oldest(until: int) -> int:
        paid = 0
        for at, m, x in entries:
            if there(at, m, until):
                due = loan.first + (loan.last if at >= loan.pivot else 0)
                paid += max(min(x, due - paid), 0)
        return paid

    claims = loan.first + loan.last
    out = set()
    for paid_by in (pack, oldest):
        if paid_by(len(file)) < claims:
            out.add("unpaid")
        else:
            out.add("nothing due" if paid_by(loan.receipt) >= claims else "paid")
    return out


def _model(rnd: random.Random, behind: int = 0) -> tuple[_Loan, list[_Made]]:
    """Two to four debts, three or four payments of a few units: equal amounts are frequent, the
    debts often owe more between two payments, and the bank takes one back in ten or four in ten."""
    count = rnd.choice([3, 3, 4, 4])
    pivot = min(rnd.choice([0, 0, 1, 1, 2, 2, 3]), count - 1)
    receipt = rnd.randint(pivot, count)
    loan = _Loan(
        rnd.choice([0, 1, 2, 3]),
        rnd.choice([0, 0, 1, 2]),
        rnd.choice([1, 2, 3]),
        pivot,
        receipt,
        rnd.choice([0, 0, 1, 2]),
        rnd.randint(0, count),
        behind,
    )
    others, due = {}, {}
    for name in ("X", "Y", "Z")[: rnd.choice([1, 2, 2, 3])]:
        owes, more, at = rnd.randint(1, 4), rnd.choice([0, 0, 1, 2, 3]), rnd.randint(1, count)
        others[name] = [owes + (more if n >= at else 0) for n in range(count)]
        due[name] = rnd.choice([0, 0, 0, at])
    names, back = ["L", *others], rnd.choice([0.1, 0.4])
    file = []
    for n in range(count):
        named = rnd.choice(
            [
                (),
                ("L",),
                (rnd.choice(names[1:]),),
                ("L", rnd.choice(names[1:])),
                ("L", rnd.choice(names[1:])),
                tuple(rnd.sample(names, 2)),
                tuple(names),
            ]
        )
        owed = {"L": loan.owed(n)} | {d: x[n] for d, x in others.items()}
        gone = rnd.randint(n + 1, count) if rnd.random() < back else None
        later = tuple(d for d in sorted(due, key=lambda d: (due[d], d)) if n < due[d])
        file.append(_Made(rnd.randint(1, 5), named, owed, gone, later))
    # L, and some of the others, may be paid ahead: what falls due of them, and a capital left
    loans = {d: rnd.randint(0, 6) for d in names if d == "L" or (not due[d] and rnd.random() < 0.5)}
    ends = {"L": loan.owed(count)} | {d: x[-1] for d, x in others.items()}
    return loan, [
        p._replace(ahead={d: ends[d] - p.owed[d] + x for d, x in loans.items()}) for p in file
    ]


def _early(rnd: random.Random, loan: _Loan, file: Sequence[_Made]) -> tuple[_Loan, list[_Made]]:
    """The file with its first payments made before our start: booked there, where the debts owe the
    same for each, some of it due since."""
    early = rnd.randint(1, len(file))
    loan = loan._replace(**{x: 0 for x in ("pivot", "after") if getattr(loan, x) < early})
    more = {d: rnd.choice([0, 0, 1, 2, 4]) for d in file[0].owed if d != "L"}
    since = {d: rnd.randint(0, file[0].owed[d] + x) for d, x in more.items()}
    out = []
    for n, p in enumerate(file):
        others = {d: (p if n >= early else file[0]).owed[d] + x for d, x in more.items()}
        now = p._replace(owed={"L": loan.owed(n)} | others)
        if n < early:
            gone = p.back is not None and p.back < early  # by our start: not read
            later = {d: x + since.get(d, 0) for d, x in p.ahead.items()}
            now = now._replace(newer=since, ahead=later, later=(), back=None if gone else p.back)
            since = {d: rnd.randint(0, x) if rnd.random() < 0.6 else x for d, x in since.items()}
        out.append(now)
    return loan, out


def _check(seed: int, behind: int = 0, *, early: bool = False) -> int | None:
    """What the ends all say of the notice, every division says; and each of them is one. Read by
    the plain rule (`Debts.hold`), what is stated is what every division says. How many there
    are; None when they are not read."""
    rnd = random.Random(seed)
    loan, file = _model(rnd, behind)
    return _checked(*(_early(rnd, loan, file) if early else (loan, file)))


def _checked(loan: _Loan, file: Sequence[_Made]) -> int | None:
    divisions = _divisions(file, loan)
    others = divisions.ends()
    if others is None:
        return None
    first, said = debts.first("L", _booked(file, {}, loan)), set[str]()
    for order in (first, *others):
        said |= _decides(loan, file, _puts(loan, file, order))
    all_say = set().union(*(_decides(loan, file, x) for x in _every(file, loan.owed(len(file)))))
    if divisions.bounds:
        # said by the replay only where what is there may not pay the claims (`_Run._combined`)
        claims, count = loan.first + loan.last, len(file)
        stays = sum(p.amount for p in file if (p.back or 99) > count)
        came = sum(p.amount for p in file[: loan.receipt] if (p.back or 99) > loan.receipt)
        said |= {"paid"} if stays >= claims else set()
        said |= {"nothing due"} if min(stays, came) >= claims else set()
    assert len(said) > 1 or said == all_say, (said, all_say)
    if divisions.hold and not divisions.bounds:
        assert (len(said) == 1) == (len(all_say) == 1), (said, all_say)
    return len(others) + 1


def _puts(loan: _Loan, file: Sequence[_Made], order: Mapping[str, debts.Order]) -> list[_Put]:
    """What a replay in `order` puts on L of each payment."""
    puts: list[_Put] = []
    _booked(file, order, loan, puts)
    return puts


@settings(max_examples=400, deadline=None)
@given(seed=st.integers(0, 2**32 - 1))
def test_the_ends_say_as_every_division_to_the_cent(seed: int) -> None:
    assume(_check(seed) is not None)


@settings(max_examples=400, deadline=None)
@given(seed=st.integers(0, 2**32 - 1))
def test_the_ends_say_as_every_division_of_payments_made_before_our_start(seed: int) -> None:
    """What fell due of another debt since a payment is paid after the others due, and by no payment
    before what was older (new:nothing-due-stated-where-one-division-says-paid)."""
    assume(_check(seed, early=True) is not None)


def test_what_another_debt_owes_since_is_left_to_the_payments_that_name_it() -> None:
    """The loan owes 5, all claimed; X 7, 2 of them due since P, 3. P, Q, 6, and R, 6, name both, S,
    2, the loan alone; the bank takes P back before S, then Q. Only 1 of P on X, which leaves it the
    6 Q pays, lets R put 3 on the loan, and S its last 2: « réglé ». Between the bounds read of such
    a file."""
    owed, both = {"L": 5, "X": 7}, ("L", "X")
    p, q = _Made(3, both, owed, back=3, newer={"X": 2}), _Made(6, both, owed, back=4)
    file = [p, q, _Made(6, both, owed), _Made(2, ("L",), owed)]
    loan = _Loan(0, 0, 5, receipt=3)
    assert _decides(loan, file, [_Put(2), _Put(0), _Put(3), _Put(2)]) == {"paid"}
    assert _divisions(file, loan).bounds
    assert _checked(loan, file) == 2
    # 5 of the 7 due since P: of the 2 others it may pay 1, which leaves the next two, 4 and 2 that
    # name X, their 6
    next_two = [_Made(4, ("X",), owed), _Made(2, ("X",), owed)]
    booked = _booked([p._replace(back=None, newer={"X": 5}), *next_two], {})
    part = debts._Part(1, ("X",), 2, apart=5)
    assert debts.Debts("L", booked, 5)._levels(part, (0, 0), 0) == [0, 1, 2]


@settings(max_examples=400, deadline=None)
@given(seed=st.integers(0, 2**32 - 1), behind=st.integers(1, 3))
@example(seed=918, behind=1)  # one the bank took back before what it had left its place to
@example(seed=14, behind=1)  # one that names the loan and another debt
def test_early_money_may_be_lost_for_an_interest_only_claim(seed: int, behind: int) -> None:
    """The claims ranked before what the pack pays last: money made before the last of them fell due
    may pay that, and be lost for them (review round 12, new:early-money-on-older-late-interest-
    leaves-an-interest-only-claim-unpaid; on b753c14 the less of it on the loan was read as the
    less for the claims)."""
    assume(_check(seed, behind) is not None)


@pytest.mark.parametrize(
    ("seed", "reads"),
    [
        *[(166, 3), (453, 7), (1509, 5), (1749, 3), (2014, 3), (4177, 8), (4642, 2), (14162, 4)],
        *[(32742, 12), (93124, 3), (298539, 7), (327193, 6), (401669, 6)],
        *[(41, 2), (98, 5), (128, 4), (256, 5), (451, 6), (1721, 9), (3368, 5), (4666, 5)],
        (275, 4),  # what a debt may hold with some of the payments before, not with all
    ],
)
def test_the_ends_say_as_every_division_of_a_rare_file(seed: int, reads: int) -> None:
    """Files, of 420,000, that one change or another of what is compared gets wrong: a payment
    taken back before the next, or while they came; a later one short of what it needs; the loan
    filled, or another debt not due yet, in between. Then those it would read more, or fewer, than
    the divisions at the ends."""
    assert _check(seed) == reads


# -- three loans -----------------------------------------------------------------------------------


@lru_cache
def _file(name: str) -> tuple[Facts, Any, Any]:
    """A golden case's facts, pack and rates."""
    case = golden.read_case(CASES / f"{name}.yaml")
    return case.facts, golden.pack_for(case), golden.book_for(case)


def _outcome(facts: Facts, item: str = A, pack: Any = None) -> str:
    """How the loan's acceleration was decided, the figures of an undetermined one checked."""
    _facts, ours, book = _file("pack-example-2.d1")
    result = replay.replay(
        as_loaded(facts),
        [pack or ours],
        book,
        through=date(2025, 12, 31),
        working_day=lambda _d: True,
    )
    details = {
        s.detail
        for s in result.statuses
        if s.reason == "acceleration_undetermined" and s.item_id == item
    }
    if details:
        assert not [c for c in result.charges if c.item_id == item]
        (detail,) = details
        return detail
    said = ("acceleration_", "other_notice_regularised")
    codes = [n.code for n in result.notes if n.item_id == item and n.code.startswith(said)]
    return codes[0] if codes else "counted"


PAID, NOTHING, COUNTED = "acceleration_regularised", "acceleration_nothing_due", "counted"


@pytest.mark.parametrize(
    ("unclassified", "read"),
    [
        ("last", "several_debts_imputation:2025-09-23"),
        ("held", PAID),
    ],
)
def test_a_sum_the_pack_never_pays_loses_no_payment(unclassified: str, read: str) -> None:
    """40,00 € of the seller's other sums in place of the late interest of the golden case: an early
    payment may go to them where the pack pays them last, and be lost for the interest claimed;
    where it holds them, none does — complied with, as without them."""
    facts, pack, _book = _file("pack-two-loans-interest-only-claim-late-interest-older")
    held = {**pack.content["allocation"], "unclassified": unclassified}
    pack = dataclasses.replace(pack, content={**pack.content, "allocation": held})
    deltas = [d for d in facts.deltas if d.component != "late_interest"]
    (late,) = (d for d in facts.deltas if d.component == "late_interest")
    other = dataclasses.replace(late, component="other_balances")
    assert _outcome(dataclasses.replace(facts, deltas=(*deltas, other)), pack=pack) == read
    assert _outcome(dataclasses.replace(facts, deltas=tuple(deltas)), pack=pack) == PAID


def test_the_interest_of_another_debt_keeps_no_payment_for_the_notice() -> None:
    """The golden case with V1 of 5,00 € and V2 of 568,46 €: V1 pays the 5,00 € of interest of
    PRO-2023-8, and V2 all that is left of both; on the late interest of PRO-2022-7, it is lost for
    the interest claimed: V2 leaves 5,00 € of it unpaid, PRO-2023-8 paid first."""
    facts, _pack, _book = _file("pack-two-loans-interest-only-claim-late-interest-older")
    amounts = zip(facts.cash, (500, 56_846), strict=True)
    cash = tuple(dataclasses.replace(c, amount_minor=x) for c, x in amounts)
    assert _outcome(dataclasses.replace(facts, cash=cash)) == "several_debts_imputation:2025-09-23"


@pytest.mark.parametrize("first", [170_780, 220_780])
def test_a_payment_with_nothing_to_pay_is_read_later_whatever_one_before_it_left(
    first: int,
) -> None:
    """The golden case with 2 000,00 € of late interest and V2 the 925,35 € of #39: nothing for it
    on the notice's instalments on 2025-09-09, all of #39 on the 10th. V1, 1 707,80 €, paid the
    older ones; 500,00 € more, it was the first to have more than them to pay, V2 the last."""
    facts, _pack, _book = _file("pack-payment-dates-around-due-date-late-interest-older")
    deltas = [
        dataclasses.replace(d, amount_minor=200_000) if d.component == "late_interest" else d
        for d in facts.deltas
    ]
    amounts = zip(facts.cash, (first, 92_535), strict=True)
    cash = tuple(dataclasses.replace(c, amount_minor=x) for c, x in amounts)
    assert _outcome(dataclasses.replace(facts, deltas=tuple(deltas), cash=cash)) == (
        "payment_date:2025-09-10:2025-09-09,imputation:2025-09-23,"
        "nothing_due:2025-09-15:2025-09-15:unpaid"
    )


@pytest.mark.parametrize(
    ("case", "named", "read"),
    [
        # VIR-1 before the receipt: nothing unpaid at it if it paid PRO-2023-8, that VIR-2 names
        (
            "pack-three-loans-unnamed-payment-then-named",
            {(Z, B): COUNTED, (B, A): NOTHING},
            "payment_ahead:2025-09-12,several_debts_imputation:2025-09-23,"
            "nothing_due:2025-09-15:2025-09-15:unpaid",
        ),
        # VIR-1 in the delay: the arrears paid but if it paid PRO-2023-8, that VIR-2 does not name
        (
            "pack-three-loans-unnamed-payment-then-named-in-delay",
            {(B, Z): COUNTED, (Z, A): PAID},
            "payment_ahead:2025-09-20,several_debts_imputation:2025-09-23",
        ),
    ],
)
def test_which_other_debt_was_paid_first_decides_when_a_later_payment_names_one(
    case: str, named: Mapping[tuple[str, str], str], read: str
) -> None:
    """The finding's two files, as they are and as two orders of the debts pay them (the loans the
    two payments then name): on 216aa1f the first counted and the second was said « réglé ». VIR-2
    brings PRO-2023-8, that it names, more than was due of it: the rest may be its later
    instalments'."""
    facts, _p, _b = _file(case)
    vir_1, vir_2 = facts.cash
    assert _outcome(facts) == read
    for (first, second), outcome in named.items():
        cash = (
            dataclasses.replace(vir_1, designation=(first,)),
            dataclasses.replace(vir_2, designation=(second,)),
        )
        assert _outcome(dataclasses.replace(facts, cash=cash)) == outcome


@pytest.mark.parametrize("amount", [150_000, 92_535, 50_500])
def test_every_other_debt_is_paid_before_the_loan_never_the_first_alone(amount: int) -> None:
    """Mutant V12 of round 9's verifier: with the first of the others alone before the loan, 1
    500,00 € in the delay paid 505,00 € and #39's 925,35 €: « réglé », though 505,00 € more were due
    on the third."""
    facts, _p, _b = _file("pack-three-loans-unnamed-payment-then-named-in-delay")
    paid = CashEvent("VIR", date(2025, 9, 18), amount)
    read = _outcome(dataclasses.replace(facts, cash=(paid,)))
    assert read == (COUNTED if amount == 50_500 else "several_debts_imputation:2025-09-23")
    whole = dataclasses.replace(paid, amount_minor=92_535 + 2 * 50_500)
    assert _outcome(dataclasses.replace(facts, cash=(whole,))) == PAID


def test_between_nothing_due_and_unpaid_the_arrears_may_have_been_paid_in_the_delay() -> None:
    """Two payments of 925,35 € naming none; PRO-2023-8 and PRO-2024-9 owe 505,00 € each. On PRO-
    2022-7 first, V1 (2025-09-13) left nothing unpaid at the receipt; on it last, 1 850,70 - 1
    010,00 = 840,70 € of #39's 925,35 €: unpaid. Between the two — V1 on the others, V2 on it —
    V2 paid it inside the delay: never said « n'a pas été réglé » then; made before the receipt or
    after the last day, V2 pays nothing in the delay."""
    facts, _p, _b = _file("pack-three-loans-unnamed-payment-then-named-in-delay")
    v_1 = CashEvent("V1", date(2025, 9, 13), 92_535)
    nothing = "several_debts_imputation:2025-09-23,nothing_due:2025-09-15:2025-09-15:"
    for day, said in ((14, "unpaid"), (15, "paid_or_unpaid"), (23, "paid_or_unpaid")):
        v_2 = CashEvent("V2", date(2025, 9, day), 92_535)
        assert _outcome(dataclasses.replace(facts, cash=(v_1, v_2))) == f"{nothing}{said}", day
    v_2 = CashEvent("V2", date(2025, 9, 24), 92_535)
    assert _outcome(dataclasses.replace(facts, cash=(v_1, v_2))) == f"{nothing}unpaid"
    between = (
        dataclasses.replace(v_1, designation=(B, Z)),
        CashEvent("V2", date(2025, 9, 15), 92_535, designation=(A,)),
    )
    assert _outcome(dataclasses.replace(facts, cash=between)) == PAID


def _two_loans(*cash: CashEvent, fee: tuple[int, date] | None = None) -> Facts:
    """PRO-2022-7's #39 (925,35 €) and 505,00 € of PRO-2023-8, due when PRO-2022-7's notice is
    received on 2025-09-15 (last day 2025-09-23); PRO-2023-8 has none."""
    facts, _p, _b = _file("pack-two-loans-undesignated-payment")
    items, deltas = list(facts.items), list(facts.deltas)
    if fee is not None:
        items.append(Item("FEE", "other", fee[1]))
        deltas.append(Delta("FEE", "principal", START, fee[0], "opening"))
    events = tuple(e for e in facts.events if e.item_id == A)
    return dataclasses.replace(
        facts, items=tuple(items), deltas=tuple(deltas), events=events, cash=cash
    )


def test_a_payment_the_bank_took_back_may_have_been_elsewhere_than_the_next() -> None:
    """V1, 100,00 €, returned in the delay; V2, 925,35 €. On PRO-2022-7 first, V2 found 825,35 € of
    it, and V1's return left 100,00 € unpaid; on it last, 925,35 - 405,00 = 520,35 €; V1 on
    PRO-2023-8 and V2 on PRO-2022-7, nothing was due at the receipt or after."""
    v_1 = CashEvent("V1", date(2025, 9, 12), 10_000, returned_on=date(2025, 9, 20))
    v_2 = CashEvent("V2", date(2025, 9, 13), 92_535)
    assert _outcome(_two_loans(v_1, v_2)) == (
        "several_debts_imputation:2025-09-23,nothing_due:2025-09-15:2025-09-15:unpaid"
    )


def test_what_the_due_debts_leave_of_a_payment_goes_on_one_not_yet_due() -> None:
    """V1, 10,00 € on PRO-2022-7, returned in the delay; V2, 925,35 + 505,00 €, came when 1 420,35 €
    were due: the 10,00 € left paid the fee due in October, as the pack books them, so V1's return
    left 10,00 € of #39 unpaid — the notice's instalments first or not."""
    v_1 = CashEvent("V1", date(2025, 9, 12), 1_000, returned_on=date(2025, 9, 20), designation=(A,))
    v_2 = CashEvent("V2", date(2025, 9, 13), 92_535 + 50_500)
    assert _outcome(_two_loans(v_1, v_2, fee=(5_000, date(2025, 10, 10)))) == COUNTED


def test_what_a_return_in_the_delay_left_may_pay_the_arrears_in_it() -> None:
    """V1, 925,35 €, before the receipt; V2, 935,35 € of 2025-09-14, 10,00 € returned by the bank on
    2025-09-16, the 925,35 € left allocated again that day: money of the delay, though V2 came
    before it. Never « n'a pas été réglé » alone."""
    facts, _p, _b = _file("pack-three-loans-unnamed-payment-then-named-in-delay")
    came, back = date(2025, 9, 14), date(2025, 9, 16)
    v_1 = CashEvent("V1", date(2025, 9, 13), 92_535)
    v_2 = CashEvent("V2", came, 93_535, order="1", returned_on=back, payment_id="P", booking=came)
    again = CashEvent("V3", back, 92_535, order="2", payment_id="P", booking=came)
    assert _outcome(dataclasses.replace(facts, cash=(v_1, v_2, again))) == (
        "payment_date:2025-09-14:2025-09-14,several_debts_imputation:2025-09-23,"
        "nothing_due:2025-09-15:2025-09-15:paid_or_unpaid"
    )


def test_the_later_of_two_dates_may_find_another_loan_s_instalment_due() -> None:
    """925,35 € on 2025-09-17 pay #39, alone due; on 2025-09-19, the 505,00 € of PRO-2023-8 fallen
    due on 2025-09-18 may have been paid first (review round 11)."""
    paid = CashEvent(
        "V", date(2025, 9, 17), 92_535, booking=date(2025, 9, 17), value=date(2025, 9, 19)
    )
    for due, read in (
        (
            date(2025, 9, 18),
            "payment_date:2025-09-17:2025-09-19,several_debts_imputation:2025-09-23",
        ),
        (date(2025, 9, 20), PAID),
    ):
        facts = _two_loans(paid)
        schedule = tuple(
            dataclasses.replace(x, due_date=due) if x.item_id == B and x.seq == 1 else x
            for x in facts.schedule
        )
        assert _outcome(dataclasses.replace(facts, schedule=schedule)) == read


def test_what_paid_another_debt_may_pay_the_instalment_due_since() -> None:
    """P, 50,00 €, pays a fee of 50,00 € on 2025-09-09, all that is due; on 2025-09-10, it may pay
    #39 (925,35 €), and V, 875,35 € in the delay, the rest."""
    paid = CashEvent(
        "P", date(2025, 9, 9), 5_000, booking=date(2025, 9, 9), value=date(2025, 9, 10)
    )
    base = _two_loans(paid, CashEvent("V", date(2025, 9, 17), 87_535, designation=(A,)))
    facts = dataclasses.replace(
        base,
        items=(base.items[0], Item("FEE", "other", date(2025, 9, 1))),
        deltas=(base.deltas[0], Delta("FEE", "principal", START, 5_000, "opening")),
        schedule=tuple(x for x in base.schedule if x.item_id == A),
    )
    assert _outcome(facts) == (
        "payment_date:2025-09-09:2025-09-10,several_debts_imputation:2025-09-23"
    )


def test_an_allocation_taken_back_may_come_between_two_dates_in_the_reading_that_has_it() -> None:
    """420,35 € on the loan leave 505,00 € of #39. P, 505,00 € for one fee, pays it on 2025-09-17,
    and nothing is left; on 2025-09-19, V, 505,00 € of the day before for that fee or the other, its
    allocation taken back since, may have: P then paid #39, had V been allocated."""
    v_day = date(2025, 9, 18)
    cash = [
        CashEvent("T", date(2025, 9, 16), 42_035, designation=(A,)),
        CashEvent(
            "P",
            date(2025, 9, 17),
            50_500,
            booking=date(2025, 9, 17),
            value=date(2025, 9, 19),
            designation=("FEE",),
        ),
        CashEvent(
            "V",
            v_day,
            50_500,
            returned_on=v_day,
            undone_on=date(2025, 10, 2),
            designation=("FEE", "FEE-2"),
        ),
    ]
    base = _two_loans(*cash)
    facts = dataclasses.replace(
        base,
        items=(base.items[0], *(Item(x, "other", date(2025, 9, 1)) for x in ("FEE", "FEE-2"))),
        deltas=(
            base.deltas[0],
            *(Delta(x, "principal", START, 50_500, "opening") for x in ("FEE", "FEE-2")),
        ),
        schedule=tuple(x for x in base.schedule if x.item_id == A),
    )
    assert _outcome(facts) == (
        "payment_taken_back:2025-09-18,payment_date:2025-09-17:2025-09-19,"
        "several_debts_imputation:2025-09-23"
    )
    assert _outcome(dataclasses.replace(facts, cash=tuple(cash[:2]))) == COUNTED


def test_the_later_of_two_dates_may_find_another_loan_accelerated() -> None:
    """1 430,35 € on 2025-09-17 pay all that is due, 925,35 + 505,00 €; on 2025-09-19, the capital
    of PRO-2023-8 accelerated on 2025-09-18 may have been paid before #39 — whether interest runs on
    it or not."""
    paid = CashEvent(
        "V", date(2025, 9, 17), 143_035, booking=date(2025, 9, 17), value=date(2025, 9, 19)
    )
    facts = _two_loans(paid)
    assert _outcome(facts) == PAID
    theirs = dataclasses.replace(_acc("M", date(2025, 9, 18), "DT-B"), item_id=B)
    events = (*facts.events, _notice("M", "2025-09-06", 8, item=B), theirs)
    facts = dataclasses.replace(facts, events=events)
    terms = {k: v for k, v in facts.contract_terms.items() if k != "late_margin_pp"}
    for file in (facts, dataclasses.replace(facts, contract_terms=terms)):
        assert _outcome(file, B) == COUNTED
        assert _outcome(file) == (
            "payment_date:2025-09-17:2025-09-19,several_debts_imputation:2025-09-23"
        )


def test_the_orders_are_read_only_where_a_payment_is_short_of_its_debts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Of 925,35 + 505,00 €, a cent less than all is read in two orders; all of it, or nothing left
    to a second debt, in one: the replays of a file of one debt."""
    for amount, replays in ((143_034, 2), (143_035, 1), (150_000, 1)):
        calls = _counting(monkeypatch)
        _outcome(_two_loans(CashEvent("V", date(2025, 9, 18), amount)))
        monkeypatch.undo()
        assert len(calls) == replays, amount


def test_what_each_payment_of_a_file_may_pay() -> None:
    """The payments whose divisions are read, a notice received on 2025-09-15 (last day 2025-09-23)
    claiming PRO-2022-7's #39, due 2025-09-10: what the debtor names, the others due that day, those
    due later (each the oldest first), whether #39 was due, the bank returns by the last day; never
    a netting, a payment made after it nor one live no day."""
    facts, pack, book = _file("pack-two-loans-undesignated-payment")
    dues = {"V": date(2025, 8, 15), "W": None, "X": date(2025, 9, 20), "Y": date(2025, 9, 25)}
    facts = dataclasses.replace(
        facts, items=(*facts.items, *(Item(name, "other", due) for name, due in dues.items()))
    )

    def paid(
        day: str,
        *named: str,
        returned: str | None = None,
        kind: str = "payment",
        booking: str | None = None,
    ) -> CashEvent:
        back = None if returned is None else date.fromisoformat(returned)
        at = date.fromisoformat(day)
        booked = None if booking is None else date.fromisoformat(booking)
        return CashEvent(
            f"{kind}:{day}", at, 1, kind, named, returned_on=back, booking=booked, value=booked
        )

    cash = [
        paid("2025-08-12"),
        paid("2025-09-09", "Y", "X"),
        paid("2025-09-10", returned="2025-09-24"),
        paid("2025-09-19", kind="netting"),
        paid("2025-09-20", A, "Y", returned="2025-09-23"),
        paid("2025-09-22", returned="2025-09-22"),
        # booked and returned on 2025-09-21, read at its value date, the day after
        paid("2025-09-23", returned="2025-09-21"),
        paid("2025-09-24"),
    ]
    run = replay._Run(facts, [pack], book, date(2025, 12, 31), None, None, None)
    item = next(i for i in facts.items if i.id == A)

    def read(
        name: str,
        day: tuple[int, int],
        named: tuple[str, ...],
        due: tuple[str, ...],
        later: tuple[str, ...] = (),
        **rest: Any,
    ) -> debts.Payment:
        return debts.Payment(name, 1, date(2025, *day), named, due, later, **rest)

    assert run._payments(cash, item, date(2025, 9, 15), date(2025, 9, 23)) == [
        # read on our start, the ledger's day
        read("payment:2025-08-12", (8, 20), (), (A, B, "W", "V"), ("X", "Y"), claimed=False),
        read("payment:2025-09-09", (9, 9), ("X", "Y"), (A, B, "W", "V"), claimed=False),
        read("payment:2025-09-10", (9, 10), (), (A, B, "W", "V"), ("X", "Y")),
        read(
            "payment:2025-09-20",
            (9, 20),
            (A, "Y"),
            (B, "W", "V", "X"),
            returned_on=date(2025, 9, 23),
        ),
    ]
    # a delay ended before our start: the money there on that day alone, none of it taken back —
    # and what is left of it, allocated again, is the same money
    early = [
        dataclasses.replace(c, payment_id="P")
        for c in (
            paid("2025-08-12", returned="2025-08-20", booking="2025-08-12"),
            paid("2025-08-13", booking="2025-08-12"),
        )
    ]
    early += [
        paid("2025-08-16", booking="2025-08-16"),
    ]
    assert run._payments(early, item, date(2025, 8, 11), date(2025, 8, 15)) == [
        read("payment:2025-08-12", (8, 20), (), (A, B, "W", "V"), ("X", "Y"))
    ]
    # nothing to share in a file of one debt
    run.items = [item]
    assert run._payments(cash, item, date(2025, 9, 15), date(2025, 9, 23)) == []


def test_money_pending_in_the_delay_may_have_paid_the_arrears_too() -> None:
    """V, 925,35 €, came before the receipt: on PRO-2022-7 first nothing was due, on a 50,00 € fee
    first 50,00 € were left. 10,00 € waiting since 2025-09-18 leave them unpaid, but an order
    between the two may have had them pay the rest: « réglé ou non »."""
    facts = _two_loans(CashEvent("V", date(2025, 9, 13), 92_535), fee=(5_000, date(2025, 9, 1)))
    one = [x for x in facts.items if x.id != B]
    facts = dataclasses.replace(
        facts,
        items=tuple(one),
        schedule=tuple(x for x in facts.schedule if x.item_id != B),
        deltas=tuple(x for x in facts.deltas if x.item_id != B),
    )
    nothing = "several_debts_imputation:2025-09-23,nothing_due:2025-09-15:2025-09-15:"
    assert _outcome(facts) == f"{nothing}unpaid"
    waiting = PendingMoney("M", "matched", 1_000, date(2025, 9, 18), date(2025, 9, 18))
    read = _outcome(dataclasses.replace(facts, pending=(waiting,)))
    assert read.endswith(f"{nothing}paid_or_unpaid")


def test_the_divisions_a_later_payment_makes_differ_are_read_at_their_ends(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """V, 100,00 €, names none, then four payments of 10,00 € one fee each: which fee V paid first
    may be any of four, twenty-four orders, all of them leaving #39 unpaid. Two replays say so; on
    a7d9588 the orders were counted, more than the nine an acceleration takes."""
    facts = _two_loans(
        CashEvent("V", date(2025, 9, 17), 10_000),
        *(
            CashEvent(f"Q{k}", date(2025, 9, 18), 1_000, designation=(f"F{k}",), order=str(k))
            for k in range(4)
        ),
    )
    fees = [f"F{k}" for k in range(4)]
    facts = dataclasses.replace(
        facts,
        items=(*facts.items, *(Item(f, "other", date(2025, 9, 1)) for f in fees)),
        deltas=(*facts.deltas, *(Delta(f, "principal", START, 5_000, "opening") for f in fees)),
    )
    calls = _counting(monkeypatch)
    assert _outcome(facts) == COUNTED
    assert len(calls) == 2


def test_the_replays_made_before_the_later_dates_count_in_the_budget() -> None:
    """P, 1,00 € naming PRO-2022-7, Q and R, 50,00 € each naming a fee of 50,00 €, on 2025-09-16 or
    2025-09-18; X, 925,35 € naming none, between. One replay on the earlier dates, seven on the
    later ones, and two more divisions of X where neither Q nor R has paid the fee before it: ten,
    one more than an acceleration reads."""
    base = _two_loans()
    cash = [
        CashEvent(
            name,
            date(2025, 9, 16),
            amount,
            booking=date(2025, 9, 16),
            value=date(2025, 9, 18),
            designation=(debt,),
        )
        for name, amount, debt in (("P", 100, A), ("Q", 5_000, "FEE"), ("R", 5_000, "FEE"))
    ]
    facts = dataclasses.replace(
        base,
        items=(base.items[0], Item("FEE", "other", date(2025, 9, 1))),
        deltas=(base.deltas[0], Delta("FEE", "principal", START, 5_000, "opening")),
        schedule=tuple(x for x in base.schedule if x.item_id == A),
        cash=(*cash, CashEvent("X", date(2025, 9, 17), 92_535)),
    )
    assert _outcome(facts) == "readings_beyond_budget:10"


def test_more_divisions_than_the_budget_are_not_counted(monkeypatch: pytest.MonkeyPatch) -> None:
    """Payments of 100,00 € the bank took back one after the other, then 925,35 €: on which debt
    each was when the next came changes what the last paid. Two are read in eight replays; three
    take more than nine, five as many more. Of 200,00 €, three may have brought the last more than
    was left due: read between bounds, whatever their number, never counted. And where there are
    more divisions than are tried, ten replays at least."""

    def back(amount: int, count: int) -> list[CashEvent]:
        return [
            CashEvent(
                f"V{k}", date(2025, 9, 14 + k), amount, returned_on=date(2025, 9, 20 + min(k, 3))
            )
            for k in range(count)
        ]

    last = CashEvent("W", date(2025, 9, 19), 92_535)
    assert _outcome(_two_loans(*back(10_000, 2), last)) == "several_debts_imputation:2025-09-23"
    assert _outcome(_two_loans(*back(10_000, 3), last)) == "readings_beyond_budget:16"
    assert _outcome(_two_loans(*back(10_000, 5), last)) == "readings_beyond_budget:64"
    for count in (2, 3, 5):
        file = _two_loans(*back(20_000, count), last)
        assert _outcome(file) == "several_debts_imputation:2025-09-23"
    monkeypatch.setattr(debts, "TRIED", 1)
    assert _outcome(_two_loans(*back(10_000, 2), last)) == "readings_beyond_budget:10"


def test_the_replays_of_a_reading_beyond_the_budget_are_spent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """MED-2 was left without effect: one replay. Another notice's delay ends on 2025-09-29, a
    credit between the two dates of three payments in it: two replays, V naming none, then at least
    seven, not made — ten with MED-2's. A third, ended on 2025-10-02, starts from the three replays
    made: twelve (founder question 29)."""
    day = date(2025, 9, 27)
    around = [
        CashEvent(
            f"T{k}",
            day - timedelta(days=1),
            100,
            booking=day,
            value=day - timedelta(days=1),
            payment_id=f"T{k}",
            designation=(A,),
        )
        for k in range(3)
    ]
    facts = _two_loans(CashEvent("V", date(2025, 9, 25), 20_000), *around)
    events = [
        dataclasses.replace(e, date=date(2025, 10, 6)) if e.kind == "acceleration" else e
        for e in facts.events
    ]
    others = [
        dataclasses.replace(_notice(name, "2025-09-15", days), item_id=A)
        for name, days in (("SECOND", 14), ("THIRD", 17))
    ]
    credit = Delta(A, "principal", day, -1, "correction")
    facts = dataclasses.replace(facts, events=(*events, *others), deltas=(*facts.deltas, credit))
    read, seen = replay._Run._read_delay, []

    def counted(self: replay._Run, *args: Any) -> Any:
        out = read(self, *args)
        seen.append((args[-2], args[-1], out[0].detail, out[-1]))
        return out

    monkeypatch.setattr(replay._Run, "_read_delay", counted)
    assert _outcome(facts) == "readings_beyond_budget:10,other_notice:2025-09-15:2025-09-29"
    assert seen == [
        (date(2025, 9, 23), 0, "", 1),
        (date(2025, 9, 29), 1, "readings_beyond_budget:10", 2),
        (date(2025, 10, 2), 3, "readings_beyond_budget:12", 2),
    ]


# -- a payment made before our start, and what the other loans owed that day ----------------------


def _early_file(  # noqa: PLR0913 - the file's variants
    amount: int,
    *,
    named: tuple[str, ...] = (B,),
    interest: int = 0,
    b_accelerated: tuple[int, date] | None = None,
    receipt: tuple[str, int] = ("2025-07-10", 15),
    made: date = date(2025, 7, 15),
) -> Facts:
    """Two loans on one schedule (#38's 853,90 + 71,45 € due 2025-08-10): 10,00 € of PRO-2022-7's
    capital and 505,00 € of PRO-2023-8's are older than #38, whose capital neither paid; PRO-2022-7
    is accelerated on 2025-09-01."""
    facts, _p, _b = _file("pack-example-2.d1")
    (loan,) = facts.items
    events = [
        dataclasses.replace(_notice("NA", *receipt), item_id=A),
        dataclasses.replace(_acc("NA", date(2025, 9, 1), "DA"), item_id=A),
    ]
    if b_accelerated is not None:
        events += [
            dataclasses.replace(_notice("NB", "2025-07-10", b_accelerated[0]), item_id=B),
            dataclasses.replace(_acc("NB", b_accelerated[1], "DB"), item_id=B),
        ]
    crd = 1_956_047 + 85_390
    deltas = [
        Delta(A, "principal", START, crd + 1_000, "opening"),
        Delta(B, "principal", START, crd + 50_500, "opening"),
    ]
    if interest:
        deltas.append(Delta(B, "contractual_interest", START, interest, "opening"))
    return dataclasses.replace(
        facts,
        items=(loan, dataclasses.replace(loan, id=B)),
        schedule=(*facts.schedule, *(dataclasses.replace(x, item_id=B) for x in facts.schedule)),
        deltas=tuple(deltas),
        events=tuple(events),
        cash=(CashEvent("V", made, amount, designation=named),),
    )


BEFORE_US = (
    "several_debts_imputation:2025-07-25,before_servicing_start:2025-07-25,"
    "nothing_due:2025-07-10:2025-07-10:paid_or_unpaid"
)
# more than PRO-2023-8 owed on V's day: the rest may be what fell due of it since
BEYOND = f"payment_ahead:2025-07-15,{BEFORE_US}"


@pytest.mark.parametrize(
    ("amount", "changes", "read"),
    [
        # what PRO-2023-8 owed on 2025-07-15, and a cent less than PRO-2022-7's 10,00 € more
        (50_500, {}, COUNTED),
        (51_499, {}, COUNTED),
        # the rest pays PRO-2022-7's 10,00 €, or PRO-2023-8's #38 before its day
        (51_500, {}, BEYOND),
        (60_000, {}, BEYOND),
        # 5,00 € of older interest too, beside #38's 71,45 €
        (51_500, {"interest": 7_145 + 500}, COUNTED),
        (52_000, {"interest": 7_145 + 500}, BEYOND),
        # accelerated since, all of it due at our start with its indemnity: not on 2025-07-15
        (51_499, {"b_accelerated": (4, START)}, COUNTED),
        (51_500, {"b_accelerated": (4, START)}, BEYOND),
        # made on our start itself: that indemnity is due
        (
            2_092_937,
            {"b_accelerated": (4, START), "made": START, "receipt": ("2025-08-01", 20)},
            COUNTED,
        ),
        # accelerated before the payment: all of PRO-2023-8 was due
        (60_000, {"b_accelerated": (3, date(2025, 7, 14))}, COUNTED),
        # its whole capital due, and no indemnity of ours: 10,00 € are left for PRO-2022-7
        (2_092_937, {"b_accelerated": (3, date(2025, 7, 15))}, BEFORE_US.partition(",")[2]),
        # made on #38's day, when it was due; its interest too
        (60_000, {"made": date(2025, 8, 10), "receipt": ("2025-08-01", 11)}, COUNTED),
        (
            143_035,
            {"made": date(2025, 8, 10), "receipt": ("2025-08-01", 11), "interest": 7_145},
            COUNTED,
        ),
    ],
)
def test_an_early_payment_pays_what_the_other_loan_owed_on_its_own_date(
    amount: int, changes: Mapping[str, Any], read: str
) -> None:
    """Found beside new:pre-start-payment-in-a-delay-ended-before-our-start-read-at-our-start: V,
    made on 2025-07-15 naming PRO-2023-8, was read as paying what PRO-2023-8 owed at our start —
    its #38 due 2025-08-10, its acceleration of our start —, and the acceleration of PRO-2022-7
    counted, though the file does not say what the rest paid."""
    assert _outcome(_early_file(amount, **changes)) == read


def test_an_indemnity_held_is_not_what_an_early_payment_finds_due_since() -> None:
    """PRO-2023-8, accelerated on our start, owed 10,00 € of indemnity before V beside its 505,00 €:
    524,99 € naming it leave a cent of PRO-2022-7's 10,00 € unpaid. Of its indemnity, only ours,
    posted at our start, fell due since V; a pack that holds one while the debt is disputed posts
    none, and the 10,00 € are still older."""
    _facts, pack, _book = _file("pack-example-2.d1")
    held = [c | {"hold_while": [{"hold": "dispute"}]} for c in pack.content["charges"]]
    facts = _early_file(52_499, b_accelerated=(4, START))
    owed = Delta(B, "contractual_indemnity", START, 1_000, "opening")
    disputed = dataclasses.replace(
        facts, deltas=(*facts.deltas, owed), holds=(Hold("H", "dispute", START, None, B),)
    )
    held_pack = dataclasses.replace(pack, content=pack.content | {"charges": held})
    assert _outcome(disputed) == _outcome(disputed, pack=held_pack) == COUNTED


type _Parts = tuple[int, int, int]


@pytest.mark.parametrize(
    ("owes", "before", "older", "since", "newer"),
    [
        # older: 15,00 € of interest and 505,00 € of capital
        ((8_645, 0, 135_890), (), (1_500, 0, 50_500), (7_145, 0, 85_390), 92_535),
        # 5,00 € of older interest; of #38's 853,90 €, the 300,00 € it still owes
        ((7_645, 0, 30_000), (), (500, 0, 0), (7_145, 0, 30_000), 37_145),
        # 71,45 € paid, booked on #38's interest: 10,00 € of late interest and 505,00 € of capital
        # were older, 443,55 € are left
        (
            (0, 1_000, 135_890),
            [("payment", (7_145, 0, 0))],
            (0, 1_000, 43_355),
            (0, 0, 92_535),
            92_535,
        ),
        # 600,00 € paid: all the older, and 95,00 € of #38's
        ((0, 0, 83_035), [("payment", (7_145, 0, 52_855))], (0, 0, 0), (0, 0, 83_035), 92_535),
        # 600,00 € set off are owed no more; returned by our start, a payment paid nothing
        (
            (7_645, 0, 75_890),
            [("netting", (0, 0, 60_000))],
            (500, 0, 0),
            (7_145, 0, 75_890),
            83_035,
        ),
        (
            (7_645, 0, 30_000),
            [("returned", (7_645, 0, 30_000))],
            (500, 0, 0),
            (7_145, 0, 30_000),
            37_145,
        ),
    ],
)
def test_what_an_early_payment_finds_due_since_is_what_those_before_it_left(
    owes: _Parts,
    before: Sequence[tuple[str, _Parts]],
    older: _Parts,
    since: _Parts,
    newer: int,
) -> None:
    """Made on 2025-07-15, before our start: of PRO-2023-8, #38's 71,45 € and 853,90 € fell due
    since. What was paid before went on the older first, whatever it was booked on; the 40,00 € no
    payment pays count for nothing. Of PRO-2022-7, the loan read, #38's 853,90 € too."""
    _facts, pack, book = _file("pack-example-2.d1")
    facts, watch = _early_file(1), (A, START)
    end = date(2025, 12, 31)
    run = replay._Run(facts, [pack], book, end, None, None, None, probe=True, watch=watch)
    parts = ("contractual_interest", "late_interest", "principal")
    for name, paid in before:
        lines = tuple(Line(B, c, x) for c, x in zip(parts, paid, strict=True))
        kind = "netting" if name == "netting" else "payment"
        back = START if name == "returned" else None
        run.cash.append(replay.CashResult(name, START, kind, sum(paid), lines, 0, {}, back, False))

    def slot(item: str, component: str, amount: int) -> Slot:
        family, order = Family(COMPONENTS[component]), replay.COMPONENT_ORDER[component]
        return Slot(item, component, family, order, amount, None)

    def slots(item: str, amounts: _Parts) -> list[Slot]:
        return [slot(item, c, x) for c, x in zip(parts, amounts, strict=True) if x]

    other, held = slot(B, "other_balances", 4_000), Policy(unclassified="held")
    owed = [other, slot(A, "principal", 86_390), *slots(B, owes)]
    found, fell, either = run._since(owed, held, date(2025, 7, 15))
    read = [other, *slots(B, older), *slots(debts.since(B), since)]
    read += [slot(A, "principal", 1_000), slot(debts.since(A), "principal", 85_390)]
    assert sorted(found, key=str) == sorted(read, key=str)
    assert fell == {A: 85_390, B: newer}
    # less capital left than #38's: of #38, or older
    left = owes[2] + sum(paid[2] for name, paid in before if name == "payment")
    assert either == ({B} if left < 85_390 else set())


def test_an_early_payment_made_the_day_before_an_instalment_does_not_owe_it() -> None:
    facts = _early_file(60_000, made=date(2025, 8, 9), receipt=("2025-08-01", 11))
    assert _outcome(facts).startswith("payment_ahead:2025-08-09,several_debts_imputation:2025-08-")


def test_what_the_other_loan_owes_since_is_read_to_our_start_and_no_more_than_it_owes() -> None:
    """V, made on 2025-07-15, names PRO-2023-8. Its #38 due on our start, 71,45 € of interest are
    posted that day, owed since V: V's 576,45 € paid PRO-2023-8's 505,00 €, and the 71,45 € left
    PRO-2022-7's 10,00 € or that interest. And 300,00 € left of PRO-2023-8's #38 when it opens, not
    due on V's day: its 400,00 € paid them and its later instalments, or PRO-2022-7's 10,00 €."""
    facts = _early_file(57_645)
    on_start = [
        dataclasses.replace(x, due_date=START) if x.item_id == B and x.due_date < START else x
        for x in facts.schedule
        if x.item_id == A or x.due_date >= date(2025, 8, 10)
    ]
    assert _outcome(dataclasses.replace(facts, schedule=tuple(on_start))) == BEYOND
    facts = _early_file(40_000)
    deltas = (facts.deltas[0], Delta(B, "principal", START, 1_956_047 + 30_000, "opening"))
    assert _outcome(dataclasses.replace(facts, deltas=deltas)) == BEYOND


def test_an_early_payment_may_pay_the_loan_s_own_instalment_due_since() -> None:
    """V, 863,90 € naming none, 2025-07-15: our start books it on what PRO-2022-7 owes there, its
    10,00 € and #38's 853,90 € claimed on 2025-08-14 (founder question 10), so nothing was due; or
    505,00 € of it on PRO-2023-8 first, and #38 stays unpaid."""
    facts = _early_file(86_390, named=(), receipt=("2025-08-14", 15))
    assert _outcome(facts) == (
        "several_debts_imputation:2025-08-29,nothing_due:2025-08-14:2025-08-20:unpaid"
    )


def _both_owe(owed: int, *cash: CashEvent) -> Facts:
    """PRO-2022-7 owes `owed` of capital, PRO-2023-8 its #37 and #38, 925,35 € due 2025-07-10 and
    925,35 € due 2025-08-10; PRO-2022-7's notice, received on 2025-08-21, gives eight days."""
    facts = _early_file(1, receipt=("2025-08-21", 8))
    days = (date(2025, 7, 10), date(2025, 8, 10))
    due = [x for x in facts.schedule if x.item_id == B and x.due_date in days]
    later = 1_956_047
    deltas = (
        Delta(A, "principal", START, later + owed, "opening"),
        Delta(B, "principal", START, later + sum(x.capital_minor for x in due), "opening"),
        Delta(B, "contractual_interest", START, sum(x.interest_minor for x in due), "opening"),
    )
    return dataclasses.replace(facts, deltas=deltas, cash=cash)


@pytest.mark.parametrize(
    ("first", "made", "ahead"),
    [
        # before #37 fell due: nothing was due of PRO-2023-8, that it names
        (50_000, date(2025, 7, 5), [5]),
        # more: the rest of #37 is less than what the second leaves of PRO-2022-7's 500,00 €
        (92_535, date(2025, 7, 5), [5, 20]),
        # on its day: 500,00 € of it paid, in every division
        (50_000, date(2025, 7, 10), [20]),
        (1, date(2025, 7, 5), [5]),
    ],
)
def test_money_paid_ahead_of_another_loan_pays_its_next_instalments_or_none(
    first: int, made: date, ahead: Sequence[int]
) -> None:
    """new:money-beyond-what-was-due-read-on-the-oldest-instalment-only: PRO-2022-7 owes 500,00 €,
    PRO-2023-8 its #37 and #38. `first`, naming PRO-2023-8, then 925,35 € on 2025-07-20 naming both.
    Kept for #37, 500,00 € of the first leave 425,35 € of it to the second, and PRO-2022-7's
    500,00 €: nothing was due. Lost, or kept for the capital PRO-2023-8 owes later, #37 takes the
    second whole: unpaid. On bbadaec it was read on #37 alone: « nothing was due », stated."""
    facts = _both_owe(
        50_000,
        CashEvent("P1", made, first, designation=(B,)),
        CashEvent("P2", date(2025, 7, 20), 92_535, designation=(A, B)),
    )
    beyond = "".join(f"payment_ahead:2025-07-{day:02}," for day in ahead)
    assert _outcome(facts) == (
        f"{beyond}several_debts_imputation:2025-08-29,nothing_due:2025-08-21:2025-08-21:unpaid"
    )


def test_what_a_loan_still_owes_may_be_older_than_what_fell_due_of_it_since() -> None:
    """A loan that owes less than #38's 853,90 € of capital owes that much of #38, or of an older
    instalment: the file does not say which was paid. PRO-2022-7's 500,00 € were due when
    925,35 € came on 2025-07-20 naming both loans, and are paid; or were not, and PRO-2023-8's #37
    takes them all. And PRO-2023-8's 300,00 € were due when 10,00 € came naming both, that take
    what PRO-2022-7's older 10,00 € needed; or were not, and nothing was due on 2025-08-21."""
    seen = "several_debts_imputation:2025-08-29,nothing_due:2025-08-21:2025-08-21:unpaid"
    both = CashEvent("P1", date(2025, 7, 20), 92_535, designation=(A, B))
    assert _outcome(_both_owe(50_000, both)) == seen
    both = dataclasses.replace(both, amount_minor=1_000)
    facts = _both_owe(86_390, both, CashEvent("P2", date(2025, 8, 12), 85_390, designation=(A,)))
    for left, read in ((30_000, seen), (85_390, NOTHING)):
        deltas = (facts.deltas[0], Delta(B, "principal", START, 1_956_047 + left, "opening"))
        assert _outcome(dataclasses.replace(facts, deltas=deltas)) == read


def test_payments_made_before_our_start_are_read_in_the_order_of_their_own_dates() -> None:
    """V2 (505,00 €, 2025-07-14) naming PRO-2023-8, posted after V1 (505,00 €, 2025-07-15), which
    names none: V2 paid PRO-2023-8's 505,00 € first, V1 found only PRO-2022-7's 10,00 € due that
    day (or PRO-2023-8's #38 before its day)."""
    facts = _early_file(50_500, named=())
    (v_1,) = facts.cash
    v_1 = dataclasses.replace(v_1, order="001")
    v_2 = CashEvent("V2", date(2025, 7, 14), 50_500, designation=(B,), order="002")
    assert _outcome(dataclasses.replace(facts, cash=(v_1, v_2))) == BEFORE_US
    # both named: PRO-2022-7's 10,00 € paid whichever way the 495,00 € left go
    named = dataclasses.replace(v_1, designation=(A,))
    assert _outcome(dataclasses.replace(facts, cash=(named, v_2))) == BEFORE_US.partition(",")[2]


# -- every date and every division, drawn at random ------------------------------------------------


def _division(payment: debts.Payment, rnd: random.Random) -> debts.Order:
    """One division of `payment`: what it names, then the others due and what it brings beyond, kept
    for the loan read or lost, in groups paid one after the other — in a group as the pack does, a
    proportional share included —, some up to a sum."""
    out: list[tuple[tuple[str, ...], int | None]] = []
    named: list[tuple[str, ...]] = [(d,) for d in payment.named]
    due: list[tuple[str, ...]] = [(d, debts.since(d)) for d in payment.due]
    due += [(debts.since(d),) for d in payment.named]
    beyond = [(x,) for x in (debts.AHEAD, debts.LOST) if rnd.random() < 0.5]
    for block in (named, due, beyond):
        if not block:
            continue
        rnd.shuffle(block)
        cuts = sorted(rnd.sample(range(1, len(block)), rnd.randint(0, len(block) - 1)))
        for begin, end in itertools.pairwise((0, *cuts, len(block))):
            group = tuple(sorted(d for debt in block[begin:end] for d in debt))
            capped = end < len(block) and rnd.random() < 0.4
            most = rnd.randint(0, payment.amount_minor) if capped else None
            if block is beyond:
                if named and rnd.random() < 0.5:  # beyond on a loan it names, before the others due
                    out.insert(len(out) - 1, (group[-1:], most))
                else:
                    out.append((group[-1:], most))
            else:
                out.append((group, most))
    return tuple(out)


class _Shared(NamedTuple):
    """What a payment found due on its day, by debt, and paid of it; and by debt, what may take of
    it before the others due: what fell due of it since by our start, what a loan it names may keep
    beyond. `later`: what the debts due later, that it does not name, owe, and got. `counted`:
    whether what another loan got beyond counts, that the replay does not book."""

    amount: int
    named: frozenset[str]
    due: Counter[str]
    paid: Counter[str]
    keeps: Counter[str]
    later: tuple[int, int]
    counted: bool

    @property
    def lawful(self) -> bool:
        """The debts it names as far as they owed, then the others due, then those due later, but
        for what `keeps`: of a debt all of whose due sums are paid."""
        first = sum(x for d, x in self.due.items() if d in self.named)
        paid = sum(x for d, x in self.paid.items() if d in self.named)
        kept = sum(x for d, x in self.keeps.items() if self.paid[d] == self.due[d])
        left, (waits, got) = max(self.amount - kept, 0), self.later
        return (
            paid >= min(self.amount, first)
            and self.paid.total() >= min(left, self.due.total())
            and self.paid.total() + got >= min(left, self.due.total() + waits)
        )


def _recorded(seen: list[_Shared]) -> Any:
    """In place of `_Run._in_order`: the same, each payment's debts noted in `seen`."""
    book = replay._Run._in_order

    def in_order(  # noqa: PLR0913, PLR0917 - `_Run._in_order`
        self: replay._Run,
        cash: CashEvent,
        slots: Sequence[Slot],
        policy: Policy,
        day: date,
        order: debts.Order,
    ) -> Any:
        parts = self._since(slots, policy, cash.date)[0] if cash.date < self.start else slots
        due, paid, keeps = Counter[str](), Counter[str](), Counter[str]()
        for x in parts:
            if policy.family_rank(x.family) is not None:
                own = debts.debt(x.item_id) == x.item_id
                (due if own else keeps)[debts.debt(x.item_id)] += x.available_minor
        result = book(self, cash, slots, policy, day, order)
        for line in result.lines:
            paid[line.item_id] += line.amount_minor
        assert self.watch is not None
        paid[self.watch[0]] -= self.after.get(cash.id, 0)  # what of it paid what fell due since
        named = frozenset(cash.designation)
        for d in named & self.schedule_of.keys():
            keeps[d] = max(keeps[d], self._owed_after(d, cash.date))
        later = {
            i.id
            for i in self.items
            if i.id not in self.schedule_of and i.due_date is not None and i.due_date > day
        }
        later -= named
        waits = tuple(sum(x[d] for d in later) for x in (due, paid))
        due = Counter({d: x for d, x in due.items() if d not in later})
        paid = Counter({d: min(x, due[d]) for d, x in paid.items()})
        counted = any(group[-1] == debts.LOST and len(group) > 1 for group, _most in order)
        seen.append(_Shared(cash.amount_minor, named, due, paid, keeps, waits, counted))
        return result

    return in_order


def _drawn(rnd: random.Random, count: int, seen: list[_Shared]) -> Any:
    """In place of `_Run._probes`: `count` divisions drawn at random, those the law allows."""

    def probes(  # noqa: PLR0913, PLR0917 - `_Run._probes`
        self: replay._Run,
        plan: Sequence[Sequence[CashEvent]],
        item: Item,
        receipt: date,
        last: date,
        decided: Mapping[str, readings.Outcome],
        _spent: int,
        _done: object,
    ) -> tuple[list[list[replay._Reading]], int]:
        out = []
        for cash in plan:
            file = self._payments(cash, item, receipt, last)
            orders = [debts.first(item.id, file)]
            orders += [{p.id: _division(p, rnd) for p in file} for _ in range(count if file else 0)]
            read = []
            for order in orders:
                seen.clear()
                read.append(self._probe(cash, item, receipt, last, decided, order))
                if not all(x.lawful for x in seen):
                    read.pop()
            out.append(read)
        return out, 1

    return probes


def _on_one_date(facts: Facts) -> Iterator[Facts]:
    """The file with each payment on one of its dates, every way."""
    for days in itertools.product(*(c.days() for c in facts.cash)):
        cash = (
            dataclasses.replace(c, date=d, booking=d, value=d)
            for c, d in zip(facts.cash, days, strict=True)
            if c.returned_on is None or c.returned_on > d
        )
        yield dataclasses.replace(facts, cash=tuple(cash))


def _random_file(rnd: random.Random) -> Facts:
    """One loan with a notice and an acceleration, one or two other debts — loans with their own
    schedule or not —, one to three payments (a few cents each) before and after our start, some on
    two dates, some taken back by the bank."""
    facts, _p, _b = _file("pack-example-2.d1")
    (loan,) = facts.items
    receipt = START + timedelta(days=rnd.randint(-25, 25))
    last = receipt + timedelta(days=rnd.choice([5, 8, 10]))

    def schedule(item: str, n: int, most: int) -> list[ScheduleLine]:
        amounts = [(rnd.randint(1, most), rnd.randint(0, 3)) for _ in range(n)]
        left = sum(c for c, _i in amounts)
        out = []
        for k, day in enumerate(sorted(rnd.sample(range(-30, 45), n))):
            capital, interest = amounts[k]
            left -= capital
            due = START + timedelta(days=day)
            line = dataclasses.replace(
                facts.schedule[0],
                item_id=item,
                seq=k + 1,
                due_date=due,
                capital_minor=capital,
                interest_minor=interest,
                crd_after_minor=left,
            )
            out.append(line)
        return out

    items, lines = [loan], schedule(A, 3, 10)
    deltas = [
        Delta(A, "principal", START, sum(x.capital_minor for x in lines) + rnd.randint(0, 6)),
        Delta(A, "late_interest", START, rnd.choice([0, 0, 3])),
    ]
    for name in ("X", "Y")[: rnd.randint(1, 2)]:
        if rnd.random() < 0.5:
            items.append(dataclasses.replace(loan, id=name))
            lines += (own := schedule(name, 2, 10))
            owed = sum(x.capital_minor for x in own) + rnd.randint(0, 4)
        else:
            due = rnd.choice([None, START + timedelta(days=rnd.randint(-5, 36))])
            items.append(Item(name, "other", due))
            owed = rnd.randint(1, 12)
        deltas.append(Delta(name, "principal", START, owed))
        deltas.append(Delta(name, "late_interest", START, rnd.choice([0, 0, 3])))
    cash = []
    names = [i.id for i in items]
    for k in range(rnd.randint(1, 3)):
        day = START + timedelta(days=rnd.randint(-28, (last - START).days + 1))
        named = rnd.choice([(), (), (rnd.choice(names),), tuple(rnd.sample(names, 2))])
        dates = (day, day + timedelta(days=rnd.choice([0, 0, 0, 1, 3, 10])))
        booking, value = rnd.sample(dates, 2)
        back = booking + timedelta(days=rnd.randint(1, 15)) if rnd.random() < 0.25 else None
        paid = CashEvent(f"P{k}", day, rnd.randint(1, 15), returned_on=back, designation=named)
        cash.append(dataclasses.replace(paid, booking=booking, value=value))
    events = (
        _notice("N", receipt.isoformat(), (last - receipt).days, item=A),
        dataclasses.replace(
            _acc("N", max(last, START) + timedelta(days=rnd.randint(1, 8))), item_id=A
        ),
    )
    return dataclasses.replace(
        facts,
        items=tuple(items),
        schedule=tuple(lines),
        deltas=tuple(d for d in deltas if d.amount_minor),
        events=events,
        cash=tuple(cash),
    )


@settings(max_examples=150, deadline=None)
@given(seed=st.integers(0, 2**32 - 1))
@example(seed=820542449)  # what fell due of another debt since, counted twice: « nothing due »
def test_what_is_decided_is_decided_on_every_date_and_in_every_division(seed: int) -> None:
    """Counted, « réglé » or nothing unpaid: the same on each of the payments' dates, each divided
    among the debts it may pay in twenty ways drawn at random. And each division the engine replays
    is one the law allows, so an undetermined one differs from another."""
    rnd = random.Random(seed)
    facts = _random_file(rnd)
    seen: list[_Shared] = []
    ruled: list[debts.Debts] = []
    plain = debts.Debts._plain

    def bounds(self: debts.Debts, *args: Any) -> list[dict[str, debts.Order]]:
        ruled.append(self)  # what no division goes past, not always one of them
        return plain(self, *args)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(replay._Run, "_in_order", _recorded(seen))
        patch.setattr(debts.Debts, "_plain", bounds)
        read = _outcome(facts)
        assert ruled or any(x.counted for x in seen) or all(x.lawful for x in seen)
        if ":" in read:
            return
        patch.setattr(replay._Run, "_probes", _drawn(rnd, 20, seen))
        for file in _on_one_date(facts):
            assert _outcome(file) == read
