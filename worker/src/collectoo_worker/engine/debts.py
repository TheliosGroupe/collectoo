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
  due since as it does the others (`since`): what is left of the two is counted in each division
  (`Payment.newer`), never as the first replay left them, so that what a division is read as paying
  is what its replay pays; a loan that owes less than fell due of it since may owe that, or an
  older instalment as much: both are read (`Payment.either`);
* money brought beyond what was due on its day — by a payment naming a loan, once that loan's due
  sums are paid; by any, once all of them are — is read at two ends too, for no text of the file
  says which (OQ-108, founder question 41): it pays the next instalments as they fall due (« […]
  sur les échéances à venir […] », CA Paris 20 nov. 2025, 24/16108), or none (« […] sur le capital
  restant dû. », TJ Le Havre 3 févr. 2025, 24/00730). Of the loan read, it is kept for them where
  the division puts the most on it (`AHEAD`), and lost where it puts the least. Of another loan, it
  counts for what that one owes later where the loan read gets the most, for the less a debt still
  owes the more the next payments leave; and for nothing where it gets the least.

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
#: it takes there (None: all it owes). What they leave of the payment pays nothing.
type Order = tuple[tuple[tuple[str, ...], int | None], ...]
#: Marks what a loan owes at our start that fell due since a payment made before it.
_SINCE = "\nsince"
#: In an order, money brought beyond what was due on its day: kept for what the loan read owes
#: later, or paying nothing the debts owe by the delay's last day.
AHEAD, LOST = "\nahead", "\nlost"
#: In a file of one debt, what the payment pays beside the first division: what was due on its day.
DUE: Order = ()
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
    names, the others due on its day and those due later (as the pack pays them); whether he may
    have named any (`readings.ANY`); whether the last instalment the notice claims was due then; the
    day the bank took it back, by the delay's last day. Then what that replay found (`Debts`): what
    each debt would owe at it had none of them been made, what of it fell due since the payment
    (`newer`; `either`: the loans that owe less than fell due of them since, so that what they owe
    may be older), what each loan owes after its day, that may be paid ahead (`ahead`), what the
    payment paid of each, in the end, and whether it may be lost for the notice's instalments
    (`lost`)."""

    id: str
    amount_minor: int
    day: date
    named: tuple[str, ...]
    due: tuple[str, ...]
    later: tuple[str, ...] = ()
    anything: bool = False
    claimed: bool = True
    returned_on: date | None = None
    owed: Mapping[str, int] = field(default_factory=dict)
    newer: Mapping[str, int] = field(default_factory=dict)
    either: frozenset[str] = frozenset()
    ahead: Mapping[str, int] = field(default_factory=dict)
    paid: Mapping[str, int] = field(default_factory=dict)
    lost: bool = False


def _there(p: Payment, day: date) -> bool:
    return p.returned_on is None or p.returned_on > day


def first(loan: str, payments: Sequence[Payment]) -> dict[str, Order]:
    """Every payment on the loan first, and kept for it, as far as it may; then on the others as the
    pack does."""
    out: dict[str, Order] = {}
    for p in payments:
        ours = loan in p.named or p.anything
        named, due = (tuple(d for d in block if d != loan) for block in (p.named, p.due))
        order: list[tuple[str, ...]] = [(loan,) if loan in p.named else (), named]
        order += [(loan,), (since(loan), AHEAD)] if ours else [(loan, since(loan))]
        order.append((*due, *(since(d) for d in (*named, *due))))
        order += [p.later, () if ours else (AHEAD,)]
        out[p.id] = tuple((group, None) for group in dict.fromkeys(order) if group)
    return out


class _TooMany(Exception):  # noqa: N818 - no error: a file with more divisions than are read
    pass


class _Part(NamedTuple):
    """What a payment puts on one pot: its place in `Debts.pots` (none: `NOWHERE`), the debts, the
    most it takes there — `newer`, what of that was not due on its day, paid after the rest and that
    may be left; `lost`, paying nothing then —, what else the pot owes (`apart`; below nothing: not
    owed yet), what it gets."""

    pot: int
    debts: tuple[str, ...]
    room: int
    newer: int = 0
    lost: bool = False
    apart: int = 0
    gets: int = 0

    @property
    def counts(self) -> int:
        """What it pays of the pot."""
        return min(self.gets, self.room - self.newer) if self.lost else self.gets


#: The pot of money that pays none.
NOWHERE = -1


class _Way(NamedTuple):
    """The first payments divided one way: what the pots were paid, then, as many again, what was
    put on their parts due since a payment without paying them; what the payments the bank takes
    back later hold of it; what each payment put on the loan, and of it kept for what that owes
    later; its order; the pots that what was brought beyond their due counts for, that a replay does
    not book."""

    paid: tuple[int, ...]
    held: tuple[tuple[int, tuple[int, ...]], ...]
    on_loan: tuple[int, ...]
    kept: tuple[int, ...]
    orders: tuple[Order, ...]
    beyond: frozenset[int] = frozenset()


class Debts:
    """The divisions of `payments`, as they are booked, read for the notice of `loan`; `end`: what
    it owes by the delay's last day, had none of the payments been made."""

    def __init__(self, loan: str, payments: Sequence[Payment], end: int = 0) -> None:
        self.loan, self.payments, self.end = loan, tuple(payments), end
        # debts every payment treats alike are one pot: which of them is paid changes nothing
        alike: dict[object, list[str]] = {}
        for d in dict.fromkeys(d for p in self.payments for d in (*p.named, *p.due, *p.later)):
            told = tuple((d in p.named, d in p.due) for p in self.payments)
            apart = d if d == loan or any(p.newer.get(d) for p in self.payments) else ""
            ahead = tuple(p.ahead.get(d, 0) > 0 for p in self.payments)
            alike.setdefault((apart, ahead, told), []).append(d)
        self.pots = sorted(map(tuple, alike.values()), key=lambda pot: pot != (loan,))
        #: what each pot would owe at each payment had none of them been made, what of it is due
        #: since, and the most it owes by the last one
        self.gross = [[sum(p.owed.get(d, 0) for d in pot) for pot in self.pots] for p in payments]
        self.since = [
            [sum(p.newer.get(d, 0) for d in pot) for pot in self.pots] for p in self.payments
        ]
        self.last = [max(x) for x in zip(*self.gross, strict=True)]
        #: whether what a payment brings beyond what is due may pay nothing, read at the least
        self.loses = [
            any(since) or self._ahead_of(p) > 0
            for since, p in zip(self.since, self.payments, strict=True)
        ]
        #: the divisions, and the sums of the payments they turn on, tried so far
        self.tried = 0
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
        #: the first payment made once the last instalment claimed was due
        self.pivot = next((n for n, p in enumerate(self.payments) if p.claimed), len(self.payments))
        self.gone = {n for n, _last in self.holes}
        #: only what no division goes past is read of the payments then (`_plain`)
        self.bounds = bool(self.holes) and (not self.hold or self._beyond())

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
        if not self.hold or self.bounds:
            return self._plain(read)
        for side in [(1, 1), (-1, -1), *([(1, -1), (-1, 1)] if self.holes else ())]:
            ways = [_Way((0,) * 2 * len(self.pots), (), (), (), ())]
            for n in range(len(self.payments)):
                ways = self._ends([x for way in ways for x in self._pay(way, n, side)], n, side)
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

    def _beyond(self) -> bool:
        """Whether a payment may bring more than what is due of the loans it names, or, where it
        names none, of all; or was made before some of it fell due."""
        if any(any(x) for x in self.since):
            return True
        for n, p in enumerate(self.payments):
            names = p.named if any(p.ahead.get(d) for d in p.named) else None
            due = sum(
                x - newer
                for pot, x, newer in zip(self.pots, self.gross[n], self.since[n], strict=True)
                if names is None or pot[0] in names
            )
            before = sum(q.amount_minor for q in self.payments[:n] if _there(q, p.day))
            if p.anything or p.amount_minor > due - before:
                return True
        return False

    def _plain(self, read: Collection[tuple[int, ...]]) -> list[dict[str, Order]]:
        """Where the ends are not looked for: every payment on the loan as far as it owes, but for
        what it surely pays of the one debt it names (`_sure`), and kept for it once the money there
        may have paid all that was due before (`_spare`); then only for what the other debts, or the
        capital left of another loan it names, could not take of it, and nothing of those that came
        while one the bank took back may have been on any. No division puts more on the loan, nor
        less; but of what it owes, one taken back may have paid what the notice does not claim in
        the place of the others (`bounds`)."""
        ends = [self._whole(), self._least()]
        group = {True: (self.loan, since(self.loan), AHEAD), False: (self.loan,)}
        return [
            {p.id: ((group[k == 0], x),) for p, x in zip(self.payments, on, strict=True)}
            for k, on in enumerate(ends)
            if on not in read and on not in ends[:k]
        ]

    def _there(self, on: Sequence[int], n: int) -> int:
        """What of `on`, by payment, is still there at payment `n`."""
        day = self.payments[n].day
        return sum(x for q, x in zip(self.payments, on, strict=False) if _there(q, day))

    def _sure(self, *, each: bool = False) -> list[list[int]]:
        """What the payments that name one other debt alone surely pay of it, by pot, then by
        payment: together, but for what the bank takes back since and may have been on it until
        then; or `each`, whatever any other before it paid."""
        got: list[list[int]] = [[0] * len(self.payments) for _pot in self.pots]
        for n, p in enumerate(self.payments):
            for k, pot in enumerate(self.pots):
                if k and p.named in {(d,) for d in pot}:
                    due = self.gross[n][k] - self.since[n][k] - self._there(got[k][:n], n)
                    due -= self._free(got, n, range(n) if each else self.gone)
                    got[k][n] = max(min(p.amount_minor, due), 0)
        return got

    def _free(self, got: Sequence[Sequence[int]], n: int, some: Collection[int]) -> int:
        """What `some` of the payments there at payment `n` may have put on any debt by then, but
        what they surely paid of one."""
        day = self.payments[n].day
        return sum(
            self.payments[m].amount_minor - sum(x[m] for x in got)
            for m in some
            if m < n and _there(self.payments[m], day)
        )

    def _whole(self) -> tuple[int, ...]:
        on, got = list[int](), self._sure(each=True)
        for n, p in enumerate(self.payments):
            there = self._there(on, n)
            stay = sum(x for q, x in zip(self.payments, on, strict=False) if q.returned_on is None)
            newer = 0 if self.loan in p.either else self.since[n][0]
            most = p.amount_minor - sum(x[n] for x in got)
            put = min(most, max(self.gross[n][0] - newer - there, 0))
            ahead = min(most - put, self._spare(n), self.end - stay - put)
            on.append(put + max(ahead, 0))
        return tuple(on)

    def _least(self) -> tuple[int, ...]:
        on, got = list[int](), self._sure()
        for n, p in enumerate(self.payments):
            owed = max(self.gross[n][0] - self.since[n][0] - self._there(on, n), 0)
            left = zip(self.gross[n][1:], got[1:], strict=True)
            least = sum(max(owes - self._there(x[:n], n), 0) for owes, x in left)
            if p.named == (self.loan,):
                least = 0
            elif self.loan not in p.named:
                least += self._ahead_of(p, others=True)
            gone = n in self.gone or self._free(got, n, self.gone) > 0
            on.append(0 if gone else max(min(p.amount_minor - least, owed), 0))
        return tuple(on)

    def _spare(self, n: int) -> int:
        """The most of the money there at payment `n` that may be kept for the loan: more than was
        due of the debts that payment names, or, where it does not name the loan, of all."""
        p = self.payments[n]
        there = sum(q.amount_minor for q in self.payments[: n + 1] if q is p or _there(q, p.day))
        if p.anything:
            return there
        names = p.named if self.loan in p.named else [pot[0] for pot in self.pots]
        due = zip(self.pots, self.gross[n], self.since[n], strict=True)
        return there - sum(x - newer for pot, x, newer in due if pot[0] in names)

    def _ahead_of(self, p: Payment, *, others: bool = False) -> int:
        """The most of `p` the loans it names may keep of what it brings beyond their due; of the
        `others` than the loan read alone."""
        named = p.ahead if p.anything else p.named
        most = sum(p.ahead.get(d, 0) for d in named if not (others and d == self.loan))
        return min(most, p.amount_minor)

    def _try(self, more: int) -> None:
        self.tried += more
        if self.tried > TRIED:
            raise _TooMany

    # -- one payment -------------------------------------------------------------------------------

    def _pay(self, way: _Way, n: int, side: tuple[int, int]) -> Iterator[_Way]:
        """`way` with the next payment divided: among the debts named, then the others due (what
        fell due since of those named, too), then those due later; what it brings beyond, by
        `side` (`_blocks`). One that may name any debt, naming the loan and not."""
        p = self.payments[n]
        named = self.loan in p.named
        for ours in {named: 0, named or p.anything: 0}:
            yield from self._paid(way, n, side, ours=ours)

    def _paid(self, way: _Way, n: int, side: tuple[int, int], *, ours: bool) -> Iterator[_Way]:
        p = self.payments[n]
        paid, held = list(way.paid), []
        for m, hold in way.held:
            back = self.payments[m].returned_on
            if back is not None and back <= p.day:
                paid = [a - b for a, b in zip(paid, hold, strict=True)]
            else:
                held.append((m, hold))
        ways: list[tuple[list[_Part], Order]] = [([], ())]
        for block, goes_on in self._blocks(n, paid, side, ours=ours):
            now, ways = ways, []
            for parts, order in now:
                left = p.amount_minor - sum(x.gets for x in parts)
                some = block
                if some and some[0].debts[-1] == AHEAD:
                    # what the payments that stay, and this one, leave of what the loan owes by then
                    kept = paid[0] - sum(x[0] for _m, x in held)
                    room = self.end - kept - sum(x.counts for x in parts if x.pot == 0)
                    some = [some[0]._replace(room=max(room, 0), newer=max(room, 0)), *some[1:]]
                ways += [
                    ([*parts, *more], (*order, *_order(more, left, way.beyond)))
                    for more in self._divisions(some, left, paid, n, goes_on=goes_on)
                ]
        for parts, order in ways:
            pots = range(len(self.pots))
            put = tuple(sum(x.counts for x in parts if x.pot == k) for k in pots)
            put += tuple(sum(x.gets - x.counts for x in parts if x.pot == k) for k in pots)
            beyond = {x.pot for x in parts if x.debts[-1] == LOST and x.gets > x.room + x.apart}
            yield _Way(
                tuple(a + b for a, b in zip(paid, put, strict=True)),
                (*held, (n, put)) if p.returned_on is not None else tuple(held),
                (*way.on_loan, put[0]),
                (*way.kept, sum(x.gets for x in parts if x.debts[-1] == AHEAD)),
                (*way.orders, order),
                way.beyond | beyond,
            )

    def _blocks(
        self, n: int, paid: Sequence[int], side: tuple[int, int], *, ours: bool
    ) -> list[tuple[list[_Part], bool]]:
        """What the payment `n` pays, block after block, and whether it may go on to the next one
        without what was not due. Read at the most on the loan, what it brings beyond is kept for
        it; at the least, it pays nothing. With the others at the most on the loan (`side`), what
        it brings another loan beyond counts for what that one owes later; at the least, for
        nothing. `ours`: it names the loan."""
        p, (sign, back) = self.payments[n], side
        most, counts = (back if n in self.gone else sign) < 0, sign < 0
        beyond_most = self._ahead_of(p, others=not ours)
        named, due, later = list[_Part](), list[_Part](), list[_Part]()
        beyond, any_loan = list[_Part](), list[_Part]()
        for k, pot in enumerate(self.pots):
            owed = max(self.gross[n][k] - paid[k], 0)
            older = owed - (newer := min(self.since[n][k], owed))
            names = pot[0] in p.named
            if ours if k == 0 else names:
                # beside another debt it names, what may be older is paid as if it were
                also = newer if len(p.named) > 1 and pot[0] in p.either else 0
                named.append(_Part(k, pot, older + also, also, apart=newer - also))
            elif pot[0] in p.due:
                left = max(newer - paid[len(self.pots) + k], 0)
                due.append(_Part(k, pot, older + left, left, not (counts if k else most)))
            else:
                later.append(_Part(k, pot, owed))
            if k and counts and p.ahead.get(pot[0]):
                # what it owes later, as far as a payment to come may find it paid
                more = max(self.last[k] - max(self.gross[n][k], paid[k]), 0)
                debts = (*(since(d) for d in pot), LOST)
                if names:
                    beyond.append(_Part(k, debts, newer + more, newer + more, apart=-more))
                elif p.anything:
                    beyond.append(_Part(k, debts, more, more, apart=-more))
                any_loan.append(_Part(k, debts, more, more, apart=-more))
        nowhere = [_Part(NOWHERE, (LOST,), beyond_most, beyond_most)] if beyond_most else []
        kept = _Part(0, (since(self.loan), AHEAD), 0)
        first = named, any(x.newer for x in named)
        others = [*due, *(beyond if counts else nowhere)]
        if most and ours:
            return [first, ([kept, *others], True), (later, False)]
        if most:
            return [first, (others, True), (later, False), ([kept, *any_loan], True)]
        if beyond_most == p.amount_minor:
            return [first, (nowhere, False)]  # all of it, once those it names are paid
        return [first, (others, True), (later, False), (any_loan, True)]

    def _divisions(
        self, block: Sequence[_Part], left: int, paid: Sequence[int], n: int, *, goes_on: bool
    ) -> Iterator[list[_Part]]:
        """`left` divided among `block`: all of it paid, or every debt but one at one of its levels
        (`_levels`), that one taking the rest; or, where it `goes_on`, all that is due paid and some
        of the rest."""
        if not left:
            yield [*block]
            return
        if left >= sum(x.room for x in block):
            yield [x._replace(gets=x.room) for x in block]
        else:
            yield from self._absorbed(block, left, paid, n)
        if goes_on and any(x.newer for x in block):
            levels = [
                [v for v in {x.room - x.newer, *self._levels(x, paid, n)} if v >= x.room - x.newer]
                for x in block
            ]
            self._try(reduce(lambda n, some: n * len(some), levels, 1))
            for gets in product(*levels):
                if sum(gets) < left and any(v < x.room for x, v in zip(block, gets, strict=True)):
                    yield [x._replace(gets=v) for x, v in zip(block, gets, strict=True)]

    def _absorbed(
        self, block: Sequence[_Part], left: int, paid: Sequence[int], n: int
    ) -> Iterator[list[_Part]]:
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
        out = {0, x.room, x.room - x.newer}
        if x.pot == NOWHERE:
            return sorted(out)
        held = any(last > n for _hole, last in self.holes)
        ahead = [
            m
            for m in range(n + 1, len(self.payments))
            if held or self.pots[x.pot][0] in self.payments[m].named
        ]
        # what those before a payment must take for it to leave `x` less than its room, or than what
        # of it was due on its day
        full = {
            m: {
                self.gross[m][x.pot] - self.gross[n][x.pot] + f - since
                for f in (self._full(x.pot, m, paid) if held else (0,))
                for since in {0, self.since[m][x.pot]}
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
        for k, was in enumerate(paid[: len(self.pots)]):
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
            if a.held != b.held:
                return False
            if self.marks and n < self.marks[-1] and a.paid[0] != b.paid[0]:
                return False
            # no debt with less room for the payments after `n` where `a` puts the less on the loan,
            # nor with more where it puts the more: nothing comes back to it
            if max(other, default=0) > 0:
                later = self.payments[n + 1 :]
                # one that must fill the loan may bring both level on it: the rest decides of the
                # next
                if min(other) < 0 or any(self.loan in p.named or p.later for p in later[:-1]):
                    return False
                # what fills the loan in `a` may pay nothing in `b`, that filled it
                if sign > 0 and any(self.loses[n + 1 :]):
                    return False
                # the room `a` leaves elsewhere may take of the loan what a later payment brings
                if sign > 0 or any(p.named and self.loan not in p.named for p in later):
                    gap = sum(other)
        gone = [back if m in self.gone else sign for m in range(len(a.on_loan))]
        more = [(y - x) * z for x, y, z in zip(a.on_loan, b.on_loan, gone, strict=True)]
        kept = [(y - x) * z for x, y, z in zip(a.kept, b.kept, gone, strict=True)]
        ends = [m for m in self.marks if m <= len(more)]
        return all(
            self._ahead(more, kept, (begin, end), gap if end == len(more) else 0, sign > 0)
            for begin, end in pairwise((0, *ends, len(more)))
        )

    def _ahead(
        self, more: Sequence[int], kept: Sequence[int], some: tuple[int, int], gap: int, less: bool
    ) -> bool:
        """Whether the payments `some` put on the loan `more`, never less counted from the end that
        matters (the module's docstring), and `gap` in all; what is `kept` of those made before the
        last instalment claimed fell due comes to it then, or on another sum due before."""
        stay = []
        for m in range(*some):
            if self.payments[m].returned_on is None:
                stay.append(m)
            elif more[m] < 0:
                return False
        if less:
            sums = [*accumulate((more[m] for m in stay), initial=0)]
            return min(sums) >= 0 and sums[-1] >= gap
        early = [m for m in stay if m < self.pivot]
        for then in (kept, [0] * len(kept)):
            low = min(accumulate((more[m] - then[m] for m in reversed(early)), initial=0))
            come = [sum(then[m] for m in early), *(more[m] for m in stay if m >= self.pivot)]
            sums = [*accumulate(come)]
            if low + min(sums) < 0 or low + sums[-1] < gap:
                return False
        return True


def _order(parts: Sequence[_Part], left: int, beyond: Collection[int] = ()) -> Order:
    """The debts paid in full, those paid in part (the loan last), then the others; of each, what
    fell due since after the rest. The last one paid in part takes what is `left` of the payment,
    where none of it goes on. A pot what was brought `beyond` its due counts for is paid no more
    than was followed: its replay finds more owed."""
    parts = sorted(parts, key=lambda x: (x.gets < x.room, x.gets == 0, x.pot == 0))
    goes_on = sum(x.gets for x in parts) < left
    some = [x for x in parts if x.gets < x.room and (x.gets or goes_on)]
    some = some if goes_on else some[:-1]
    out: list[tuple[tuple[str, ...], int | None]] = []
    for x in parts:
        capped, older = x in some or x.pot in beyond, x.room - x.newer
        if x.debts[-1] in {AHEAD, LOST}:
            out += [(x.debts, x.gets)] if x.gets else []
            continue
        if older:
            out.append((x.debts, min(x.gets, older) if capped else None))
        if x.newer:
            apart = (LOST,) if x.lost else tuple(since(d) for d in x.debts)
            most = max(x.gets - older, 0)
            out.append((apart, most if capped or (x.lost and x.gets == x.room) else None))
    return tuple(out)


__all__ = ["AHEAD", "DUE", "LOST", "Debts", "Order", "Payment", "debt", "first", "since"]
