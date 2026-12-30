"""Notice readings (M3b-3, brief B2 and B3; plan docs/design/m3b-3-plan.md §5.2): whether a loan's
acceleration counts, when its pack's acceleration reads a notice. Pure: no I/O, no clock, no float.

« […] si le contrat de prêt d'une somme d'argent peut prévoir que la défaillance de l'emprunteur
non commerçant entraînera la déchéance du terme, celle-ci ne peut, sauf disposition expresse et non
équivoque, être déclarée acquise au créancier sans la délivrance d'une mise en demeure restée sans
effet, précisant le délai dont dispose le débiteur pour y faire obstacle […] » (Cass. 1re civ. 3
juin 2015, 14-15.655; OQ-101). The notice itself is checked by `rules.acceleration_cause`; this
module asks whether it was left without effect: whether the arrears due at its receipt `r` were
still unpaid at the end of its delay's last day `L` (OQ-108's default: a partial payment does not
regularise; the instalments falling due inside the delay are not the notice's). A notice received
when no instalment was unpaid claimed nothing left unpaid (`NOTHING_DUE`; founder question 34).

« […] le virement ne vaut paiement que lorsqu'il a été effectivement réalisé par l'inscription de
son montant au compte du bénéficiaire […] » (Cass. 1re civ. 23 juin 1993, 91-14.472: a transfer
ordered within the delay, credited after it, « le paiement était tardif »). Which of the bank's two
dates is that crediting no text read says (OQ-62); nor how much of a payment was on this file on a
day it was allocated in steps, taken back (« désimputé »), returned in part or not yet allocated.

So one payment is one input, whatever its allocations, known on each day read between two ends
(`_Money`): at the least, what the file held of it that day, on the later of its dates; at the
most, what it may have held — never more than the bank had left — from the first, for any debt
where the file does not say which (`ANY`). The loan is read twice, every payment at its most, then
at its least (`at_ends`): an outcome is stated only when both give it, in every division among the
file's debts (`engine.debts`), imputation (`replay._Arrears`) and bank date of a payment something
falls between the two of (`replay._Run._apart`); else undetermined, naming each payment whose ends
differ.

Two readings are enough: more money there, or the same earlier, never leaves more of the notice's
instalments unpaid at its receipt nor at the delay's end: it pays what is due, and leaves the rest
to the others. Two rules break that, and widen an end, whatever the history:
* money made before a claimed instalment fell due pays nothing of it, the pack leaves it
  unallocated: each end is read at the payment's other day too (`turned`);
* money the bank took back by `L` had the place of what came while it was there (`_Money.crossed`):
  either end may also be unpaid or, among several debts, paid, or not due at `r` (`Uncertain.may`).
  A refund the debtor's bank sent back unpaid is such money until it came back, away from our
  account; and it never left, the debtor never credited (the same decision): both are read.

Undetermined too: several loans, when money pending or taken back may have been there (which it paid
is never guessed: founder questions 14, 24); past `PROBE_BUDGET` readings (question 29). A payment
never on the file, none of which waits any more, is rejected (brief B3)."""

from __future__ import annotations

from collections.abc import Collection, Iterable, Iterator, Sequence
from dataclasses import dataclass, replace
from datetime import date, timedelta
from itertools import groupby, product
from typing import NamedTuple

from collectoo_worker.engine.facts import CashEvent, Day, PendingMoney

ONE_DAY = timedelta(days=1)
#: A payment, two dates it may have, the earlier first; a delay's last day, the receipt if read.
type Dates = tuple[str, date, date]
type _On = tuple[date, date | None]
#: At most this many probe replays for one acceleration a night, never spent by another's readings
#: (founder question 29): the nightly's 300 s at 50,000 files holds only so (docs/benchmarks/
#: engine.md); one whose readings would exceed it is not counted (`readings_beyond_budget:<n>`).
PROBE_BUDGET = 9
#: What a payment names when the file does not say: its allocations name different debts, or some of
#: it waits. It may pay any debt, due or not (`replay._Run._payments`).
ANY = "?"
#: Outcomes of one acceleration, as the replay records them.
COUNTED, REGULARISED, UNDETERMINED = "counted", "regularised", "undetermined"
NOT_JUSTIFIED, MISSING, NOT_STARTED = "not_justified", "missing", "not_started"
#: In a reading's own replay, the acceleration being decided: never counted there, and it ends
#: nothing of the loan's schedule (review round 1, ENG-1, ENG-2).
READING = "reading"
#: What a reading finds at the end of the delay: the arrears due at the receipt paid, unpaid, none
#: due at the receipt (review round 6), or the seller's payments before our start deciding.
PAID, UNPAID, UNKNOWN = "paid", "unpaid", "unknown"
NOTHING_DUE = "nothing_due"


@dataclass(frozen=True, slots=True)
class Outcome:
    """`counted` (from `date`, the acceleration's), `regularised` (`date`: the delay's last day),
    `undetermined` (`detail`: the tokens of what decides), `not_justified` (`detail`: the cause),
    `missing` (known from the tape only), `not_started` (none recorded)."""

    state: str
    date: Day | None = None
    detail: str = ""
    notes: tuple[tuple[str, Day | None, str], ...] = ()  # (code, date, detail) of the loan
    #: the loan's accelerations (their ids) found regularised, and those a later one decided on its
    #: own notice supersedes, the tape's included: they end nothing of its schedule
    regularised: tuple[str, ...] = ()
    superseded: tuple[str, ...] = ()
    #: the loan's other accelerations, each a status of its own (state, date, detail): neither
    #: decided nor superseded, after this one, or undetermined the same day with another detail
    also: tuple[tuple[str, Day | None, str], ...] = ()
    #: `regularised` by another notice of the loan complied with, the acceleration's own left
    #: without effect: `date` its last day, `detail` « <its receipt>:<that of the acceleration's> »
    other: bool = False
    #: `regularised` because no instalment was unpaid at the notice's receipt: never « paid »;
    #: `detail` ends with the day the arrears were read (its receipt, or our start)
    nothing_due: bool = False


@dataclass(frozen=True, slots=True)
class Uncertain:
    """A payment whose two ends differ: its token, its money at the most, at the least, and what the
    file held last of it by the last day from its first day on (`early`); the days it may be dated;
    whether the ends are two dates of the same money (`dated`); whether it was taken back from the
    file by the last day; the outcomes what left it by then may give too (`_Money.crossed`)."""

    token: str
    payment: str  # `key`
    most: tuple[CashEvent, ...]
    least: tuple[CashEvent, ...]
    days: tuple[date, ...]
    early: tuple[CashEvent, ...] = ()
    dated: bool = False
    taken: bool = False
    may: frozenset[str] = frozenset()


def key(c: CashEvent) -> str:
    """The payment of an allocation; any other money, itself."""
    return c.payment_id or c.id


def by_payment(cash: Iterable[CashEvent]) -> dict[str, list[CashEvent]]:
    """The money by payment, each one's allocations in the order they were posted."""
    out: dict[str, list[CashEvent]] = {}
    for c in sorted(cash, key=lambda c: (c.order, c.id)):
        out.setdefault(key(c), []).append(c)
    return out


def held_together(before: CashEvent, c: CashEvent) -> bool:
    """Whether the file held at once two allocations of one payment, `c` posted after `before`: a
    désimputation and a bank return each take back all the payment has on the file, so not when
    `before` was over (`CashEvent.ended`; the ledger's days do not say it). Where that is not given
    (a case written by hand), those that ended alike were."""
    if key(before) != key(c) or before.ended:
        return key(before) == key(c) and c.order < before.ended
    ends = (before.date, before.returned_on, before.undone_on)
    return before.returned_on is None or ends == (c.date, c.returned_on, c.undone_on)


def spells(entries: Iterable[CashEvent]) -> list[list[CashEvent]]:
    """A payment's allocations (posting order) by the time the file held them: together, different
    money — a payment allocated in steps —; in turn, the same money allocated again."""
    out: list[list[CashEvent]] = []
    for c in entries:
        if not out or not held_together(out[-1][-1], c):
            out.append([])
        out[-1].append(c)
    return out


def _total(spell: Iterable[CashEvent]) -> int:
    return sum(c.amount_minor for c in spell)


def moved(entries: Sequence[CashEvent], last: date) -> list[date]:
    """The days a payment was moved of what the file held of it by `last`: each désimputation of an
    allocation dated by then followed by another one."""
    return [s[0].undone_on for s in spells(entries)[:-1] if s[0].undone_on and s[0].date <= last]


def own_dates(cash: Sequence[CashEvent], start: date) -> list[CashEvent]:
    """`cash` as a notice's delay reads it: what the file held at once of a payment, naming the same
    debts, made the same day (`CashEvent.made_on`; a refund come back, that day), is one, where the
    first was posted: taken back since (« désimputé »), live no day; by the bank before our start,
    where the ledger dates it, until the day the bank had less left of the payment."""
    out = []
    for spell in (s for entries in by_payment(cash).values() for s in spells(entries)):
        less = min((start, *(d for d, x in spell[0].left if x < _total(spell))))
        for (made, *_same), some in groupby(
            spell, key=lambda c: (c.made_on(start), c.designation, c.policy)
        ):
            whole = [*some]
            undone, back = whole[0].undone_on is not None, whole[0].returned_on
            back = made if undone else less if back == start else back
            out.append(replace(whole[0], date=made, returned_on=back, amount_minor=_total(whole)))
    return out


def _there(entries: Iterable[CashEvent], day: date, by: date) -> list[CashEvent]:
    """What the file held at once of a payment on `day`, of what was made by `by`: the most of it,
    where the ledger dates several returns on our start."""
    live = [c for c in entries if c.date <= by and (c.returned_on or date.max) > day]
    return max(spells(live), key=_total, default=[])


def in_time(cash: Sequence[CashEvent], last: date) -> list[CashEvent]:
    """The money there on `last`: each payment made by then, whole when the bank returned it after,
    with every allocation the file held at once; what it held in turn is the same money, once."""
    whole = {c.id for x in by_payment(cash).values() for c in _there(x, last, last)}
    return [
        replace(c, returned_on=None) if c.id in whole and c.returned_on else c
        for c in cash
        if c.date <= last
        and (c.id in whole or (c.returned_on is not None and c.returned_on <= last))
    ]


class _Money:
    """One payment, whatever its allocations (`entries`, as posted), and what of it waits; read on
    the last day of `on` and, when it gives the receipt, by the day before."""

    def __init__(self, entries: Sequence[CashEvent], waits: PendingMoney | None, on: _On) -> None:
        self.entries, self.two, (last, receipt) = entries, _both_dates(entries, *on), on
        self.days = entries[0].days() if entries else waits.days() if waits else ()
        #: its refunds come back unpaid: the day each left our account, the day it came back to it
        self.away = next((x.away for x in entries if x.away), waits.away if waits else ())
        #: its lawful dates: its own, those the ledger gives what the file holds of it, and the days
        #: a refund came back
        self.came = {*self.days, *(c.date for c in entries if not c.undone_on)}
        self.came |= {back for _out, back, _x in self.away}
        self.made = self.days[0]
        self.waiting = waits.amount_minor if waits else 0
        #: what was taken back from the file or waits; the most the file held of it at once
        self.open = _total(c for c in entries if c.undone_on) + self.waiting
        self.held = max((_total(s) for s in spells(entries) if not s[0].undone_on), default=0)
        #: what the bank had left of it from each day on; where not given (a case written by hand),
        #: no less than is shown
        self.left = next((x.left for x in entries if x.left), waits.left if waits else ())
        if not self.left:
            rest = [c for c in entries if c.undone_on or not c.returned_on]
            here = _total(c for c in rest if not c.undone_on)
            now = max(here + self.waiting, 0, *map(_total, spells(rest)))
            gone = {c.returned_on for c in entries if c.returned_on and not c.undone_on}
            self.left = ((self.made, max(now, self.held)), *((day, now) for day in sorted(gone)))
        #: the days money left our account, or came back to it: what was there before is then that
        #: day's, as the ledger dates it
        moved = (day for out, back, _x in self.away for day in (out, back))
        self.steps = {*(day for day, _x in self.left[1:]), *moved}
        reads = [(last, last), *([(receipt, receipt - ONE_DAY)] if receipt else ())]
        self.read = [self.ends(*x) for x in reads]
        # or dated by the ledger on a bank return it was allocated again after: there before too
        again = any(c.date > self.made for x in reads for c in _there(entries, *x))
        self.differ = again or any(least != most for least, most in self.read)

    def _left(self, day: date) -> int:
        return next((x for since, x in reversed(self.left) if since <= day), self.left[0][1])

    def ends(self, day: date, by: date) -> tuple[int, int]:
        """What the file held of it on `day`, made by `by`, and the most it may have: held at once,
        taken back, waiting or gone since (it may have waited), up to what the bank had left."""
        least = _total(_there(self.entries, day, by))
        if self.made > by:
            return least, least
        since = self._left(day) - self._left(date.max)
        return least, max(least, min(self._left(day), self.held + self.open + since))

    def crossed(self, others: Sequence[_Money], last: date) -> list[date]:
        """The days `others` came while the file may have held some of this money that was gone by
        the last day — or gone a while, a refund come back since — and is read at neither end: there
        they found less to pay. Read whole, it may still have paid other sums between the two ends
        of money made before it."""
        gone = max((day for day in self.steps if day <= last), default=self.made)
        # what it held for sure, gone since, is read at the least, as it was
        ends = (self.ends(d, d) for d in {self.made, *self.steps} if d < gone)
        held = any(most > least for least, most in ends)
        # or dated by the ledger on a bank return it was allocated again after: there before too
        held = held or any(c.date > self.made for c in self.entries if not c.undone_on)
        moves = {x for x in others if x.differ and x.made <= self.days[-1]}
        came = [d for x in others if held or moves - {x} for d in x.came if self.made <= d]
        # or some of itself, here on the last day: dated since a bank return, or a refund come back,
        # beside what waited
        here = (c for c in self.entries if (c.returned_on or date.max) > last)
        came += [c.date for c in here if c.date > self.made]
        return [d for d in came if d < gone]


def left(entries: Sequence[CashEvent], waits: PendingMoney | None) -> tuple[tuple[date, int], ...]:
    """What the bank had left of a payment from each day on, the first the day it was made: as the
    loader gives it, else as its allocations and what of it waits show."""
    return _Money(entries, waits, (date.max, None)).left


def uncertain(  # noqa: PLR0913 - the file's money, the delay and what the notice found
    cash: Sequence[CashEvent],
    pending: Sequence[PendingMoney],
    last: date,
    *,
    several_loans: bool = False,
    several_debts: bool = False,
    start: date = date.min,
    receipt: date | None = None,
) -> list[Uncertain]:
    """The payments a delay ending on `last` reads at two ends and, with several loans, those taken
    back. `cash` on its `own_dates`; `receipt`, when what the notice found is read."""
    waiting = {p.id: p for p in sorted(pending, key=lambda p: (p.days(), p.id))}
    paid = by_payment(cash)
    order = sorted(paid, key=lambda x: min((c.date, c.order, c.id) for c in paid[x]))
    names, on = [*order, *(x for x in waiting if x not in paid)], (last, receipt)
    money = {x: _Money(paid.get(x, []), waiting.get(x), on) for x in names}
    out = list[Uncertain]()
    for payment, one in money.items():
        entries, p, two, differ = one.entries, waiting.get(payment), one.two, one.differ
        taken = any(c.undone_on and c.date <= last for c in entries) and any(map(any, one.read))
        # the arrears unpaid once it left; or, in a file of several debts, paid by the others
        crossed = one.crossed([x for x in money.values() if x is not one], last)
        may = {UNPAID, *([PAID] if several_debts else [])} if crossed else set[str]()
        # or there at the receipt, and no more on the last day; said only where it may have been
        # enough (`combine`'s `owed`)
        gone = differ and one.read[-1][1] > one.read[0][1]
        if gone or (receipt and crossed):
            may.add(NOTHING_DUE)
        if not (differ or two or may or (several_loans and taken)):
            continue
        later = [replace(c, date=max((c.date, *two))) if not c.undone_on else c for c in entries]
        most, days = entries, {*two}
        if differ:
            most = _at_most(one, payment, one.read[0][1])
            days = {*one.came, *(d for d in (p and p.not_before,) if d and d > start)}
        held = [s for s in spells(entries) if s[0].date <= last and not s[0].undone_on][-1:]
        out.append(
            Uncertain(
                _token(one, p),
                payment,
                tuple(most),
                tuple(later),
                tuple(sorted(days)),
                tuple(replace(c, date=min(days, default=c.date)) for s in held for c in s),
                dated=not differ,
                taken=taken,
                may=frozenset(may),
            )
        )
    return out


def most_there(
    cash: Sequence[CashEvent], pending: Sequence[PendingMoney], day: date, by: date
) -> list[CashEvent]:
    """The most the file may have held of each payment on `day`, made by `by`, the oldest first:
    what it held on the later of its dates, the rest on the last day it may have come (the later
    money came, the more had fallen due); each part naming the debts the payment does."""
    waiting, paid = {p.id: p for p in pending}, by_payment(cash)
    out = []
    for name in {**paid, **waiting}:
        entries, p = paid.get(name, []), waiting.get(name)
        if entries and entries[0].kind == "netting":
            out += [c for c in entries if c.date <= by and (c.returned_on or date.max) > day]
            continue
        one = _Money(entries, p, (day, None))
        days = sorted(d for d in {*one.came, *((p.not_before,) if p else ())} if d and d <= by)
        least, most = one.ends(day, by)
        for c in _there(entries, day, by):
            on = max(d for d in (c.date, *one.days) if d <= by)
            out.append(replace(c, date=on, designation=_names(one)))
        out += [replace(c, date=days[-1]) for c in _at_most(one, name, most - least)]
    return sorted(out, key=lambda c: (c.date, c.id))


def on_one_day(
    cash: Sequence[CashEvent], pending: Sequence[PendingMoney], receipt: date
) -> Iterator[tuple[list[CashEvent], list[PendingMoney]]]:
    """`cash` and `pending`, each payment whose two bank dates fall on each side of the receipt made
    on one of them, in every way: there when the notice came, it was not made in its delay. Of more
    than four, the others keep both."""
    days = {key(c): c.days() for c in cash if not c.undone_on} | {p.id: p.days() for p in pending}
    both = [(x, on) for x, on in sorted(days.items()) if on[0] < receipt <= on[-1]][:4]
    for some in product(*(on for _x, on in both)):
        made = {x: day for (x, _on), day in zip(both, some, strict=True)}
        yield (
            [
                replace(
                    c,
                    date=made[key(c)] if c.date in c.days() else c.date,
                    booking=made[key(c)],
                    value=None,
                )
                if key(c) in made
                else c
                for c in cash
            ],
            [replace(p, booking=made[p.id], value=None) if p.id in made else p for p in pending],
        )


class Booked(NamedTuple):
    """When a payment made by a day may have been booked, first and last by then: its day and its
    place among those of the same day; and, when some of it was gone by the day read, or away a
    while, or was taken back from the file, all it ever was (`gone`): what it may have paid until
    then."""

    first: tuple[date, str]
    last: tuple[date, str]
    gone: int


def booked_by(
    cash: Sequence[CashEvent], pending: Sequence[PendingMoney], day: date, by: date
) -> dict[str, Booked]:
    """Each payment as `day` finds it, of what was made by `by`, as `most_there` (`Booked`)."""
    waiting, paid = {p.id: p for p in pending}, by_payment(cash)
    out = {}
    for name in {**paid, **waiting}:
        one = _Money(paid.get(name, []), waiting.get(name), (day, None))
        left = [d for d in (*one.steps, *(c.undone_on for c in one.entries)) if d and d <= day]
        orders = [c.order for c in one.entries] or ["~"]
        since = max([one.made, *(d for d in (*one.came, *left) if d <= by)])
        gone = one.left[0][1] if left else 0
        out[name] = Booked((one.made, min(orders)), (since, max(orders)), gone)
    return out


def _token(one: _Money, waits: PendingMoney | None) -> str:
    """What names a payment: that it was taken back, or waits; else, or where the delay reads both
    (`_Money.two`), its dates, with what else its ends differ by: a part returned or refunded, or
    allocated here since only, which one date alone says; or, nothing else having left it, a refund
    that came back unpaid."""
    entries, taken = one.entries, any(c.undone_on for c in one.entries)
    if taken and not one.two:
        return f"payment_taken_back:{entries[0].days()[0]}"
    if waits and not (one.two and entries):
        return f"payment_pending:{waits.days()[0]}:{waits.state}"
    booking, value = entries[0].booking or entries[0].date, entries[0].value
    named = f"payment_date:{booking}:{value or booking}"
    back = one.away and len(one.left) == 1
    if (one.two and not one.differ) or (value in {None, booking} and not back):
        return named
    what = "taken_back" if taken else "pending" if waits else "sent_back" if back else "part"
    return f"{named}:{what}"


def _names(money: _Money) -> tuple[str, ...]:
    """The debts a payment names: those its allocations all name, else any (`ANY`)."""
    all_name = {(ANY,) if money.waiting else c.designation for c in money.entries}
    return all_name.pop() if len(all_name) == 1 else (ANY,)


def _at_most(money: _Money, name: str, amount: int) -> list[CashEvent]:
    """`amount` of the payment, there from the day it was made, posted as its first allocation."""
    names, order = _names(money), money.entries[0].order if money.entries else "~"
    whole = CashEvent(f"{name}:most", money.made, amount, "payment", names, order, payment_id=name)
    return [whole] if amount > 0 else []


def _both_dates(entries: Sequence[CashEvent], last: date, receipt: date | None) -> tuple[date, ...]:
    """A bank payment's two dates when the delay reads both: an allocation of it, dated before the
    later, is there on `last` or came before `receipt`, and the later is past it."""
    for c in (c for c in entries if c.undone_on is None):
        there, later = (c.returned_on or date.max) > last, c.days()[-1]
        if (there and c.date <= last < later) or (receipt and c.date < receipt <= later):
            return c.days()
    return ()


def at_ends(cash: Sequence[CashEvent], inputs: Sequence[Uncertain]) -> list[list[CashEvent]]:
    """The two readings: every payment of `inputs` at its most, then every one at its least."""
    sure = [c for c in cash if key(c) not in {u.payment for u in inputs}]
    ends = [[c for u in inputs for c in u.most], [c for u in inputs for c in u.least]]
    return [[*sure, *end] for end in ends] if inputs else [sure]


def twice_dated(
    cash: Sequence[CashEvent], inputs: Sequence[Uncertain], last: date
) -> dict[Dates, list[CashEvent]]:
    """The payments of `cash` (at the most) read at the earliest of several dates, with each other
    one that came by `last` too — or past it, where the ends are its two dates or the bank took it
    back by then (it never came) —: their allocations of that day (review round 11)."""
    read = {u.payment: u for u in inputs}
    out: dict[Dates, list[CashEvent]] = {}
    for c in cash:
        u = read.get(key(c))
        first, *others = (u and u.days) or c.days()
        for d in others:
            read_too = d <= last or (u and u.dated) or (c.returned_on or date.max) <= last
            if c.date == first and c.undone_on is None and read_too:
                out.setdefault((key(c), first, d), []).append(c)
    return out


def turned(
    plan: Sequence[Sequence[CashEvent]],
    inputs: Sequence[Uncertain],
    turns: Sequence[Collection[Dates]],
) -> list[list[CashEvent]]:
    """Each reading of `plan` in each of `turns`, those payments at the other of their two dates (of
    several, the latest); where the least already reads some on that one, it is there from the first
    (`Uncertain.early`)."""
    early = {u.payment: u.early for u in inputs}
    since = {(u.payment, c.date) for u in inputs for c in u.least if c.undone_on is None}
    out = []
    for some in turns:
        other = {(p, a): b for p, a, b in sorted(some)}
        back = {p for p, _a, b in some if (p, b) in since}
        for n, cash in enumerate(plan):
            on = {c.id: other.get((key(c), c.date)) for c in cash if c.undone_on is None}
            now = [replace(c, date=d) if (d := on.get(c.id)) else c for c in cash]
            if n:
                now = [c for c in now if key(c) not in back]
                now += [c for p in sorted(back) for c in early[p]]
            out.append(now)
    return out


def other_notice(received: date, last: date) -> str:
    """The token naming another notice whose readings differ (review round 5): its receipt and its
    delay's last day."""
    return f"other_notice:{received.isoformat()}:{last.isoformat()}"


#: What `unknown` may be: the seller's payments before our start decide each outcome.
_ANY = frozenset({PAID, UNPAID, NOTHING_DUE})


def combine(  # noqa: PLR0913, PLR0917 - the readings, their inputs and the days they name
    found: Sequence[frozenset[str]],
    named: Sequence[str],
    acceleration: date,
    last: date,
    receipt: date,
    read: date,
    *,
    may: Collection[str] = (),
    imputation: bool = False,
    several_debts: bool = False,
    between: Collection[str] = (),
    owed: bool = False,
) -> Outcome:
    """The outcome every reading gives, else undetermined with what decides (`named`). Each reading
    gives the outcomes it may have (several when the seller's figures leave them open); `may`, those
    not read (`Uncertain.may`). Then the tokens of what is not a payment: `several_debts`, the
    outcomes differ with the debts the payments pay (OQ-21); `imputation`, with the imputation on
    the loan (OQ-108, founder question 35); `before_servicing_start`, with the seller's figures.
    When one may find no instalment unpaid at the receipt, `nothing_due:<receipt>:<the day the
    arrears were read>:<the others>`, so the card never says « réglé » where nothing was owed.
    `between`: only ends were read; what one between them may find where they differ. `owed`: some
    of the instalments were unpaid at the receipt or on the last day, whatever a reading found
    (`_Arrears.may_be_paid`); never said not due then."""
    seen = frozenset().union(*found) if found else frozenset()
    if seen == {UNPAID} and PAID not in may:
        return Outcome(COUNTED, acceleration)
    seen |= frozenset(may)
    if seen in ({PAID}, {NOTHING_DUE}):
        return Outcome(REGULARISED, last, nothing_due=seen == {NOTHING_DUE})
    tokens = list(named)
    if several_debts:
        tokens.append(f"several_debts_imputation:{last.isoformat()}")
    if imputation:
        tokens.append(f"imputation:{last.isoformat()}")
    if UNKNOWN in seen or any(len(f) > 1 for f in found):
        tokens.append(f"before_servicing_start:{last.isoformat()}")
    never = {NOTHING_DUE} if owed else set[str]()
    outcomes = _ANY if UNKNOWN in seen else (seen | frozenset(between)) - never
    if NOTHING_DUE in outcomes and outcomes - {NOTHING_DUE}:
        others = "_or_".join(x for x in (PAID, UNPAID) if x in outcomes)
        tokens.append(f"nothing_due:{receipt.isoformat()}:{read.isoformat()}:{others}")
    return Outcome(UNDETERMINED, detail=",".join(tokens))
