"""Which debt a payment pays when the file does not say, read for one loan's notice (M3b-3 review
rounds 9 to 12; C. civ. 1342-10; OQ-21, OQ-108, founder question 36). Pure: no I/O, no rate.

A payment pays the debt the debtor names (« Le débiteur de plusieurs dettes peut indiquer, lorsqu'il
paie, celle qu'il entend acquitter. »); without his word, it goes « […] d'abord sur les dettes
échues ; parmi celles-ci, sur les dettes que le débiteur avait le plus d'intérêt d'acquitter. A
égalité d'intérêt, l'imputation se fait sur la plus ancienne ; toutes choses égales, elle se fait
proportionnellement. » The file says neither his interest nor, when he names several debts or more
than one owes, how much was for each. So a payment is read divided in every way among the debts it
names, what they leave of it in every way among the others due, then among those due later: each
order of the debts, a proportional sharing and any other division are such ways. Whether a loan's
notice was left without effect is stated only when all of them give it (brief B2).

They are not all replayed. The loan is replayed once with every payment on it first (`first`), which
says what each debt owed at each payment; from there this module follows the divisions on amounts
alone (`Debts.ends`) and keeps those at the ends, each then replayed like the first:

* the loan gets the less, the less a payment puts on it and the later it does; and the more, the
  more and the earlier — but for the money made before the notice's last instalment fell due
  (`Payment.claimed`), which that instalment gets no part of when the oldest is paid first: there
  the later is the more;
* a payment that leaves a debt some room for a later one, or fills it, moves that one: each debt is
  read left as it is, paid in full, or left what the later payments naming it take;
* a later payment naming the loan, or made while another debt is not due yet, may have to fill what
  is left of the loan: a division that had put the less on it is then level with another, and what
  each paid the other debts decides of the next: both are followed;
* a payment the bank took back paid nothing in the end, but what came while it was there paid what
  it had not: with the least and with the most of the others on the loan, it is read the least and
  the most on it too; the others are compared apart before it, while it was there and after
  (`marks`); and each debt is read left what any of the later payments take, themselves filling the
  others first;
* a payment made before our start owes another debt it names what was due on its day, and what fell
  due since as it does the others (`since`). Those before it paid the older first, whatever the pack
  books them on: what is left of the two is counted in each division (`Payment.newer`), never as the
  first replay left them, so that what a division is read as paying is what its replay pays.

The first of these holds only while no money made before the last instalment claimed fell due may be
lost for it (`Debts.hold`, review round 12): where the loan owes older sums than the notice claims —
late interest, charges, capital before an instalment of interest alone —, what an early payment puts
on them pays nothing of that instalment, in either imputation, and was another debt's to take. The
ends are not looked for further then: the notice is read with every payment on the loan as far as it
owes, and with only what the other debts could not take of it (`_plain`), and stated where both and
the first replay agree; with a payment the bank took back after another came, which those do not
bound, not at all.

Review round 11 (new:pro-rata-order-between-the-ends-said-paid,
new:returned-payment-on-another-debt-in-turn-never-read): on a7d9588 the orders read were chosen by
hand, the loan first or last and each other debt in turn, and those between were said to lie between
them: a proportional sharing, or a payment taken back that had filled another debt, did not."""

from __future__ import annotations

from collections.abc import Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from functools import reduce
from itertools import accumulate, pairwise, product
from typing import NamedTuple

#: The debts one payment pays, group after group (in a group, as the pack does), each with the most
#: it takes there (None: all it owes). What they leave of the payment goes as the pack does.
type Order = tuple[tuple[tuple[str, ...], int | None], ...]
#: Marks what a loan owes at our start that fell due since a payment made before it.
_SINCE = "\nsince"
#: More divisions than this followed side by side, or tried in all, are more than an acceleration
#: reads.
MOST, TRIED = 200, 20_000


def since(debt: str) -> str:
    """What fell due of `debt` by our start, after a payment made before it: a debt of its own."""
    return debt + _SINCE


def debt(name: str) -> str:
    return name.removesuffix(_SINCE)


@dataclass(frozen=True, slots=True)
class Payment:
    """A payment made by the delay's last day, as the first replay books it: the debts the debtor
    names, the others due on its day and those due later (as the pack pays them); whether the last
    instalment the notice claims was due then; the day the bank took it back, by the delay's last
    day. Then what that replay found (`Debts`): what each debt owed (`since` apart), what of it fell
    due since the payment had none been made (`newer`), what the payment paid of each, and whether
    it may be lost for the notice's instalments (`lost`)."""

    id: str
    amount_minor: int
    day: date
    named: tuple[str, ...]
    due: tuple[str, ...]
    later: tuple[str, ...] = ()
    claimed: bool = True
    returned_on: date | None = None
    owed: Mapping[str, int] = field(default_factory=dict)
    newer: Mapping[str, int] = field(default_factory=dict)
    paid: Mapping[str, int] = field(default_factory=dict)
    lost: bool = False


def _there(p: Payment, day: date) -> bool:
    return p.returned_on is None or p.returned_on > day


def first(loan: str, payments: Sequence[Payment]) -> dict[str, Order]:
    """Every payment on the loan first, then on the others as the pack does."""
    out: dict[str, Order] = {}
    for p in payments:
        order: list[tuple[tuple[str, ...], int | None]] = []
        for block in (p.named, (*p.due, *(since(d) for d in (*p.named, *p.due)))):
            order += [((d,), None) for d in block if d == loan]
            order.append((tuple(d for d in block if debt(d) != loan), None))
        out[p.id] = tuple((group, most) for group, most in order if group)
    return out


class _TooMany(Exception):  # noqa: N818 - no error: a file with more divisions than are read
    pass


class _Part(NamedTuple):
    """What a payment puts on one pot: its place in `Debts.pots`, the debts, what they owe — what of
    it fell due since, paid after the rest; or, of debts it names, what else did, paid with the
    others (`apart`) —, what they get."""

    pot: int
    debts: tuple[str, ...]
    room: int
    newer: int = 0
    apart: int = 0
    gets: int = 0


class _Way(NamedTuple):
    """The first payments divided one way: what the pots were paid, what the payments the bank takes
    back later hold of it, what each payment put on the loan, and its order."""

    paid: tuple[int, ...]
    held: tuple[tuple[int, tuple[int, ...]], ...]
    on_loan: tuple[int, ...]
    orders: tuple[Order, ...]


class Debts:
    """The divisions of `payments`, as they are booked, read for the notice of `loan`."""

    def __init__(self, loan: str, payments: Sequence[Payment]) -> None:
        self.loan, self.payments = loan, tuple(payments)
        # debts every payment treats alike are one pot: which of them is paid changes nothing
        alike: dict[object, list[str]] = {}
        for d in dict.fromkeys(d for p in self.payments for d in (*p.named, *p.due, *p.later)):
            told = tuple((d in p.named, d in p.due) for p in self.payments)
            apart = d if d == loan or any(p.newer.get(d) for p in self.payments) else ""
            alike.setdefault((apart, told), []).append(d)
        self.pots = sorted(map(tuple, alike.values()), key=lambda pot: pot != (loan,))
        #: what each pot would owe at each payment had none of them been made, and what of it is
        #: due since
        self.gross = [[self._gross(n, pot) for pot in self.pots] for n in range(len(self.payments))]
        self.since = [
            [sum(p.newer.get(d, 0) for d in pot) for pot in self.pots] for p in self.payments
        ]
        #: the divisions, and the sums of the payments they turn on, tried so far
        self.tried = 0
        #: the first payment made once the last instalment claimed was due
        self.pivot = next((n for n, p in enumerate(self.payments) if p.claimed), len(self.payments))
        #: the payments taken back after a later one came, each with the last that came by then, and
        #: where the money on the loan is compared whole because of them
        self.holes: list[tuple[int, int]] = []
        self.marks: list[int] = []
        for n, p in enumerate(self.payments):
            back = p.returned_on
            under = [
                m
                for m, q in enumerate(self.payments)
                if m > n and back is not None and q.day < back
            ]
            if under:
                self.holes.append((n, under[-1]))
                self.marks += [n, under[-1] + 1]
        self.marks = sorted({m for m in self.marks if m})

    def _gross(self, n: int, pot: tuple[str, ...]) -> int:
        p = self.payments[n]
        there = [q for q in self.payments[:n] if _there(q, p.day)]
        return sum(
            p.owed.get(d, 0) + p.owed.get(since(d), 0) + sum(q.paid.get(d, 0) for q in there)
            for d in pot
        )

    def ends(self) -> list[dict[str, Order]] | None:
        """The divisions to replay beside the first: none when no payment is short of the debts it
        may pay; None when they are more than an acceleration reads."""
        try:
            return self._read()
        except _TooMany:
            return None

    def _read(self) -> list[dict[str, Order]]:
        read: dict[tuple[int, ...], tuple[Order, ...]] = {
            tuple(p.paid.get(self.loan, 0) for p in self.payments): ()
        }
        if not self.hold:
            return self._plain(read)
        for side in [(1, 1), (-1, -1), *([(1, -1), (-1, 1)] if self.holes else ())]:
            ways = [_Way((0,) * len(self.pots), (), (), ())]
            for n in range(len(self.payments)):
                ways = self._ends([x for way in ways for x in self._pay(way, n)], n, side)
            for way in self._ends(ways, None, side):
                read.setdefault(way.on_loan, way.orders)
        return [
            {p.id: order for p, order in zip(self.payments, orders, strict=True)}
            for orders in list(read.values())[1:]
        ]

    @property
    def hold(self) -> bool:
        """What the ends rest on (the module's docstring): no money made before the notice's last
        instalment fell due may be lost for its instalments (`Payment.lost`)."""
        return not any(p.lost and not p.claimed for p in self.payments)

    def _plain(self, read: Collection[tuple[int, ...]]) -> list[dict[str, Order]]:
        """Without it: every payment on the loan as far as it owes, whatever it names, then only
        for what the other debts could not take of it. No division puts more on the loan, nor less,
        unless a payment was taken back by the bank after another came: none is read then."""
        if self.holes:
            raise _TooMany
        out: dict[tuple[int, ...], dict[str, Order]] = {}
        for whole in (True, False):
            on: list[int] = []
            for n, p in enumerate(self.payments):
                there = sum(x for q, x in zip(self.payments, on, strict=False) if _there(q, p.day))
                least = 0 if whole or p.named == (self.loan,) else sum(self.gross[n][1:])
                on.append(max(min(p.amount_minor - least, self.gross[n][0] - there), 0))
            if tuple(on) not in read:
                out[*on,] = {
                    p.id: (((self.loan,), x),) for p, x in zip(self.payments, on, strict=True)
                }
        return list(out.values())

    def _try(self, more: int) -> None:
        self.tried += more
        if self.tried > TRIED:
            raise _TooMany

    # -- one payment -------------------------------------------------------------------------------

    def _pay(self, way: _Way, n: int) -> Iterator[_Way]:
        """`way` with the next payment divided: among the debts named, then the others due (what
        fell due since of those named, too), then those due later."""
        p = self.payments[n]
        paid, held = list(way.paid), []
        for m, hold in way.held:
            back = self.payments[m].returned_on
            if back is not None and back <= p.day:
                paid = [a - b for a, b in zip(paid, hold, strict=True)]
            else:
                held.append((m, hold))
        named: list[_Part] = []
        due: list[_Part] = []
        later: list[_Part] = []
        for k, pot in enumerate(self.pots):
            room = max(self.gross[n][k] - paid[k], 0)
            newer = min(self.since[n][k], room)
            if pot[0] in p.named:
                named.append(_Part(k, pot, room - newer, apart=newer))
                due += [_Part(k, pot, newer, newer)] if newer else []
            else:
                (due if pot[0] in p.due else later).append(_Part(k, pot, room, newer))
        ways: list[tuple[list[_Part], Order]] = [([], ())]
        for block in (named, due, later):
            ways = [
                ([*parts, *some], (*order, *_order(some)))
                for parts, order in ways
                for some in self._divisions(
                    block, p.amount_minor - sum(x.gets for x in parts), paid, n
                )
            ]
        for parts, order in ways:
            now = tuple(sum(x.gets for x in parts if x.pot == k) for k in range(len(self.pots)))
            yield _Way(
                tuple(a + b for a, b in zip(paid, now, strict=True)),
                (*held, (n, now)) if p.returned_on is not None else tuple(held),
                (*way.on_loan, now[0]),
                (*way.orders, order),
            )

    def _divisions(
        self, block: Sequence[_Part], left: int, paid: Sequence[int], n: int
    ) -> Iterator[list[_Part]]:
        """`left` divided among `block`: all of it paid, or every debt but one at one of its levels
        (`_levels`), that one taking the rest."""
        if left >= sum(x.room for x in block):
            yield [x._replace(gets=x.room) for x in block]
            return
        # one debt alone takes it all
        levels = [self._levels(x, paid, n) for x in block] if len(block) > 1 else [[]]
        self._try(reduce(lambda n, some: n * len(some), levels, 1))
        seen: set[tuple[int, ...]] = set()
        for free, x in enumerate(block):
            for others in product(*(lv for k, lv in enumerate(levels) if k != free)):
                rest = left - sum(others)
                gets = (*others[:free], rest, *others[free:])
                if 0 <= rest <= x.room and gets not in seen:
                    seen.add(gets)
                    yield [y._replace(gets=v) for y, v in zip(block, gets, strict=True)]

    def _levels(self, x: _Part, paid: Sequence[int], n: int) -> list[int]:
        """What `x` may get that changes what comes after: nothing, all it is owed, or all but what
        the later payments naming it take. Before a payment taken back since, or around it: all but
        what any of the later ones take, themselves filling any of the other debts first."""
        out = {0, x.room}
        held = any(last > n for _hole, last in self.holes)
        ahead = [
            m
            for m in range(n + 1, len(self.payments))
            if held or self.pots[x.pot][0] in self.payments[m].named
        ]
        # what those before a payment must take for it to leave `x` less than its room
        full = {
            m: {
                self.gross[m][x.pot] - self.gross[n][x.pot] + f
                for f in (self._full(x.pot, m, paid) if held else (0,))
            }
            for m in ahead
        }
        owed = x.room + x.apart
        most = owed + max((max(f) for f in full.values()), default=0)
        least, needs = most, []
        for m in reversed(ahead):
            least = min(least, *full[m])
            needs.append(least)
            least -= self.payments[m].amount_minor
        before = {0}
        for m, need in zip(ahead, reversed(needs), strict=True):
            sums = {s + self.payments[m].amount_minor for s in before}
            out.update(v for s in sums for f in full[m] if 0 <= (v := owed + f - s) <= x.room)
            before = {s for s in before | sums if need <= s <= most}
            self._try(len(before))
        return sorted(out)

    def _full(self, pot: int, m: int, paid: Sequence[int]) -> set[int]:
        """What any of the debts but `pot` still owe together at payment `m`."""
        sums = {0}
        for k, was in enumerate(paid):
            if k != pot:
                sums |= {s + max(self.gross[m][k] - was, 0) for s in sums}
        return sums

    # -- the ends ----------------------------------------------------------------------------------

    def _ends(self, ways: Sequence[_Way], n: int | None, side: tuple[int, int]) -> list[_Way]:
        """`ways` but those another goes past, after payment `n` (None: the last)."""
        out: list[_Way] = []
        for way in ways:
            if not any(self._past(x, way, n, side) for x in out):
                out = [x for x in out if not self._past(way, x, n, side)] + [way]
                if len(out) > MOST:
                    raise _TooMany
        return out

    def _past(self, a: _Way, b: _Way, n: int | None, side: tuple[int, int]) -> bool:
        """Whether the loan gets no more in `a` than in `b` — `side`: 1, or no less, -1; then the
        same of the payments taken back after another came —, whatever the payments after `n` do."""
        (sign, back), gap = side, 0
        if n is not None:
            other = [(x - y) * sign for x, y in zip(a.paid[1:], b.paid[1:], strict=True)]
            if a.held != b.held or min(other, default=0) < 0:
                return False
            if self.marks and n < self.marks[-1] and a.paid[0] != b.paid[0]:
                return False
            later = self.payments[n + 1 :]
            # one that must fill the loan may bring both level on it: the rest decides of the next
            if any(other) and any(self.loan in p.named or p.later for p in later[:-1]):
                return False
            # the room `a` leaves elsewhere may take of the loan what a later payment brings
            if sign > 0 or any(p.named and self.loan not in p.named for p in later):
                gap = sum(other)
        gone = {m for m, _last in self.holes}
        more = [
            (y - x) * (back if m in gone else sign)
            for m, (x, y) in enumerate(zip(a.on_loan, b.on_loan, strict=True))
        ]
        ends = [m for m in self.marks if m <= len(more)]
        return all(
            self._ahead(more, begin, end, gap if end == len(more) else 0, sign > 0)
            for begin, end in pairwise((0, *ends, len(more)))
        )

    def _ahead(self, more: Sequence[int], begin: int, end: int, gap: int, less: bool) -> bool:
        """Whether the payments `begin` to `end` put on the loan `more`, never less counted from the
        end that matters (the module's docstring), and `gap` in all."""
        kept = []
        for m in range(begin, end):
            if self.payments[m].returned_on is None:
                kept.append((m, more[m]))
            elif more[m] < 0:
                return False
        before = [d for m, d in kept if less or m < self.pivot]
        after = [d for m, d in kept if not less and m >= self.pivot]
        if less:
            sums = list(accumulate(before, initial=0))
            return min(sums) >= 0 and sums[-1] >= gap
        low = min(accumulate(reversed(before), initial=0))
        sums = list(accumulate(after)) or [0]
        return low + min(sums) >= 0 and low + sums[-1] >= gap


def _order(parts: Sequence[_Part]) -> Order:
    """The debts paid in full, those paid in part (the loan last), then the others; of each, what
    fell due since after the rest."""
    parts = sorted(parts, key=lambda x: (x.gets < x.room, x.gets == 0, x.pot == 0))
    some = [x for x in parts if 0 < x.gets < x.room]
    out: list[tuple[tuple[str, ...], int | None]] = []
    for x in parts:
        capped, older = x in some[:-1], x.room - x.newer
        if older:
            out.append((x.debts, min(x.gets, older) if capped else None))
        if x.newer:
            apart = tuple(since(d) for d in x.debts)
            out.append((apart, max(x.gets - older, 0) if capped else None))
    return tuple(out)


__all__ = ["Debts", "Order", "Payment", "debt", "first", "since"]
