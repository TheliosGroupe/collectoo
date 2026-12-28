"""Which debt a payment pays when the debtor did not say, read for one loan's notice (M3b-3 review
rounds 9 and 10; C. civ. 1342-10; OQ-21, OQ-108, founder question 36). Pure: no I/O, no rate.

A payment pays the debt the debtor names (« Le débiteur de plusieurs dettes peut indiquer, lorsqu'il
paie, celle qu'il entend acquitter. »); without his word, it goes « […] d'abord sur les dettes
échues ; parmi celles-ci, sur les dettes que le débiteur avait le plus d'intérêt d'acquitter […] »,
which the file does not say: any due debt may come first, and what a payment leaves of the debts it
names is as undecided as one naming none. Whether a loan's notice was left without effect is stated
only when every order gives it (brief B2). The orders read are those at the ends — what the loan
gets in any other lies between:

* every payment on the loan first, then on the others due; on the others first, then on the loan;
* which other debt comes first counts through a later payment naming debts alone (review round 10,
  new:third-debt-order-never-read: on 216aa1f the others were always paid together, in the pack's
  order). One naming others and not the loan leaves it the more, the more was paid of those before
  (`_Turns.fills`): each of them in turn right after the loan, and before it for a payment made
  before the notice's last instalment fell due (`Payment.before_claim`: on the loan first, it may
  pay a sum the notice did not claim). One naming the loan and others leaves it the less, the less
  was paid of those before (`_Turns.shares`): each in turn last of the others — and one naming none,
  the less was paid of those due when it came: a debt named before it was due (`Payment.ahead`)
  comes first of them;
* a payment made before our start is read with what the file owed at our start, the only day its
  opening shows: what fell due of another loan since that payment is a debt of its own (`since`),
  paid like the rest by money naming that loan or not;
* a payment the bank took back by the delay's last day (`Payment.returned`) paid nothing in the end,
  but the others went elsewhere meanwhile: on the loan first and last, whichever way they are.

What the file held of a payment at once, in one allocation or several, is read whole
(`Payment.whole`): one order, asked of all it brings (`Debts.brings`), turned by the payments that
came after it, never by its own other allocations. What the bank left of it, allocated again since,
is read on the debts due then: an order of its own."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from itertools import permutations, product

#: The debts one payment pays, group after group (in a group, as the pack does): of those the debtor
#: names, then of the others due. What they leave of it goes as the pack does.
type Order = tuple[tuple[tuple[str, ...], ...], ...]
#: Marks what a loan owes at our start that fell due since a payment made before it.
_SINCE = "\nsince"
#: More debts than this in turn, or payments taken back, are more orders than an acceleration reads.
MOST = 3


def since(debt: str) -> str:
    """What fell due of `debt` by our start, after a payment made before it: a debt of its own."""
    return debt + _SINCE


def debt(name: str) -> str:
    return name.removesuffix(_SINCE)


@dataclass(frozen=True, slots=True)
class Payment:
    """A payment made by the delay's last day: the debts the debtor names, the others due on its
    day, those named before they were due (the last due first), whether it was made before the last
    instalment the notice claims fell due, whether the bank took it back by the delay's last day,
    what names all it was held with (the first of its allocations then; "": itself), and its
    amount."""

    id: str
    named: tuple[str, ...]
    due: tuple[str, ...]
    ahead: tuple[str, ...] = ()
    before_claim: bool = False
    returned: bool = False
    whole: str = ""
    amount_minor: int = 0

    @property
    def held(self) -> str:
        return self.whole or self.id

    def order(self, lead: tuple[str, ...], trail: tuple[str, ...]) -> Order:
        """`lead` one by one, the debts of neither, then `trail` one by one."""
        blocks: list[tuple[tuple[str, ...], ...]] = []
        for debts in (self.named, self.due):
            groups = [tuple(d for d in debts if debt(d) == x) for x in lead]
            groups.append(tuple(d for d in debts if debt(d) not in (*lead, *trail)))
            groups += [tuple(d for d in debts if debt(d) == x) for x in trail]
            blocks.append(tuple(g for g in groups if g))
        return tuple(b for b in blocks if b)


@dataclass(frozen=True, slots=True)
class _Turns:
    """What the orders turn on: debts paid in turn before the other ones, or after them, and the
    payments taken back."""

    fills: tuple[str, ...]
    shares: tuple[str, ...]
    returned: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Debts:
    """The orders of a file's debts read for the notice of `loan`; `payments` as they are booked."""

    loan: str
    payments: tuple[Payment, ...]

    def first(self) -> dict[str, Order]:
        """Every payment on the loan first, then on the others as the pack does."""
        return {p.id: p.order((self.loan,), ()) for p in self.payments}

    def others(self, contested: str) -> list[dict[str, Order]] | None:
        """The other orders to read when `first` left a payment short of the debts it could pay
        (`contested`, the first of them: before it, every order pays the same); None when they turn
        on more than `MOST` debts or payments."""
        turns = self._turns(contested)
        if max(len(turns.fills), len(turns.shares), len(turns.returned)) > MOST:
            return None
        seen = [self.first()]
        for order in self._orders(turns):
            if order not in seen:
                seen.append(order)
        return seen[1:]

    def brings(self) -> dict[str, int]:
        """What each allocation's payment brings from it on: its amount, and those of the
        allocations held with it and booked after it."""
        out: dict[str, int] = {}
        left: dict[str, int] = {}
        for p in reversed(self.payments):
            out[p.id] = left[p.held] = left.get(p.held, 0) + p.amount_minor
        return out

    def _after(self, n: int) -> list[Payment]:
        """The payments booked after the `n`th's first allocation, its own others apart."""
        held = self.payments[n].held
        first = next(k for k, p in enumerate(self.payments) if p.held == held)
        return [p for p in self.payments[first + 1 :] if p.held != held]

    def _orders(self, turns: _Turns) -> Iterator[dict[str, Order]]:
        none: tuple[str, ...] = ()
        ways = [(place, f, none) for f in permutations(turns.fills) for place in ("first", "after")]
        ways += [("last", none, s) for s in permutations(turns.shares)]
        for back in product((False, True), repeat=len(turns.returned)):
            turned = {p for p, b in zip(turns.returned, back, strict=True) if b}
            for place, fills, shares in ways:
                out = {}
                for n, p in enumerate(self.payments):
                    # a debt no later payment names is one of the others
                    lead = tuple(d for d in fills if d in self._named(n, loan=False))
                    trail = tuple(d for d in shares if d in self._named(n, loan=True))
                    if (place == "last") is not (p.held in turned):
                        lead = tuple(d for d in p.ahead if d not in trail)
                        trail = (*trail, self.loan)
                    elif place == "after" and p.before_claim:
                        lead = (*lead, self.loan)
                    else:
                        lead = (self.loan, *lead)
                    out[p.id] = p.order(lead, trail)
                yield out

    def _named(self, n: int, *, loan: bool) -> tuple[str, ...]:
        """The other debts named, with the loan or without it, by the payments after the `n`th."""
        named = [
            d
            for p in self._after(n)
            if (self.loan in p.named) is loan
            for d in p.named
            if d != self.loan
        ]
        return tuple(dict.fromkeys(named))

    def _turns(self, contested: str) -> _Turns:
        n = next(k for k, p in enumerate(self.payments) if p.id == contested)
        return _Turns(
            self._named(n, loan=False),
            self._named(n, loan=True),
            tuple(
                dict.fromkeys(
                    p.held
                    for p in (self.payments[n], *self._after(n))
                    if p.returned and len(p.named) + len(p.due) > 1
                )
            ),
        )


__all__ = ["Debts", "Order", "Payment", "debt", "since"]
