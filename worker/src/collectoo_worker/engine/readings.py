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

Undetermined too: several loans, when money pending or taken back may have been there (which it paid
is never guessed: founder questions 14, 24); past `PROBE_BUDGET` readings (question 29). A payment
never on the file, none of which waits any more, is rejected (brief B3)."""

from __future__ import annotations

from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import date, timedelta
from itertools import groupby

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
    """`cash` as a notice's delay reads it: what the file held at once of a payment (of one
    designation) is one, where the first was posted, on the day it was made (`CashEvent.made_on`):
    taken back since (« désimputé »), live no day; by the bank before our start, where the ledger
    dates it, until the day the bank had less left of the payment."""
    out = []
    for spell in (s for entries in by_payment(cash).values() for s in spells(entries)):
        made, back = spell[0].made_on(start), spell[0].returned_on
        if spell[0].undone_on is not None:
            back = made
        elif back == start:
            back = max(made, min((start, *(d for d, x in spell[0].left if x < _total(spell)))))
        for _same, some in groupby(spell, key=lambda c: (c.designation, c.policy)):
            whole = [*some]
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
        replace(c, returned_on=None) if c.id in whole else c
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
        #: its lawful dates: its own, and those the ledger gives what the file holds of it
        self.came = {*self.days, *(c.date for c in entries if not c.undone_on)}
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
        reads = [(last, last), *([(receipt, receipt - ONE_DAY)] if receipt else ())]
        self.read = [self.ends(*x) for x in reads]
        # or dated by the ledger on a bank return it was allocated again after: there before too
        again = any(c.date > self.made for x in reads for c in _there(entries, *x))
        self.differ = again or any(least != most for least, most in self.read)

    def _left(self, day: date) -> int:
        return next((x for since, x in reversed(self.left) if since <= day), self.left[0][1])

    def ends(self, day: date, by: date) -> tuple[int, int]:
        """What the file held of it on `day`, made by `by`, and the most it may have held: what it
        held at once, what was taken back and what waits (with what left it since, that may have
        been waiting), no more than the bank had left."""
        there = _there(self.entries, day, by)
        least, since = _total(there), 0
        if self.made > by:
            return least, least
        if self.waiting or not any(c.returned_on for c in there):
            since = self._left(day) - self._left(date.max)
        return least, max(least, min(self._left(day), self.held + self.open + since))

    def crossed(self, others: Sequence[_Money], last: date) -> list[date]:
        """The days `others` came while the file may have held some of this money that was gone by
        the last day and is read at neither end: there they found less to pay. Read whole, it may
        still have paid other sums between the two ends of money made before it."""
        gone = max((day for day, _x in self.left[1:] if day <= last), default=self.made)
        # the days either of its ends goes further from the other
        days = {*dict(self.left), *(c.returned_on or self.made for c in self.entries)}
        least, most = self.read[0]
        read = most if most > least else self.left[0][1]  # or the least is all it was
        # of two lawful dates, two ends read it on one only
        held = (self.differ and len(self.days) > 1) or any(
            m > min(x, read) for x, m in (self.ends(d, d) for d in days if d < gone)
        )
        # or dated by the ledger on a bank return it was allocated again after: there before too
        held = held or any(c.date > self.made for c in self.entries if not c.undone_on)
        moves = {x for x in others if x.differ and x.made <= self.days[-1]}
        return [d for x in others if held or moves - {x} for d in x.came if self.made <= d < gone]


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
    out, apart = list[Uncertain](), any(x.differ for x in money.values())
    for payment, one in money.items():
        entries, p, two, differ = one.entries, waiting.get(payment), one.two, one.differ
        taken = any(c.undone_on and c.date <= last for c in entries) and any(map(any, one.read))
        # the arrears unpaid once it left; or, in a file of several debts, paid by the others
        crossed = one.crossed([x for x in money.values() if x is not one], last)
        may = {UNPAID, *([PAID] if several_debts else [])} if crossed else set[str]()
        # or by another of them: there at the receipt, and no more on the last day
        gone = apart and (differ or two) and one.read[-1][1] > one.read[0][1]
        if gone or (several_debts and receipt and min(crossed, default=receipt) < receipt):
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
                _token(entries, p, dated=bool(two)),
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


def _token(entries: Sequence[CashEvent], waits: PendingMoney | None, *, dated: bool) -> str:
    """What names a payment whose ends differ: its two dates when they do; that it was taken back,
    or waits; else — allocated here since a bank return only, or put elsewhere then — its dates."""
    if not dated and any(c.undone_on for c in entries):
        return f"payment_taken_back:{entries[0].days()[0]}"
    if waits and not (dated and entries):
        return f"payment_pending:{waits.days()[0]}:{waits.state}"
    booking = entries[0].booking or entries[0].date
    return f"payment_date:{booking}:{entries[0].value or booking}"


def _at_most(money: _Money, name: str, amount: int) -> list[CashEvent]:
    """`amount` of the payment, there from the day it was made, posted as its first allocation:
    naming the debts its allocations all name, else any (`ANY`)."""
    all_name = {(ANY,) if money.waiting else c.designation for c in money.entries}
    names = all_name.pop() if len(all_name) == 1 else (ANY,)
    order = money.entries[0].order if money.entries else "~"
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
            at = {c.id: other.get((key(c), c.date), c.date) for c in cash if c.undone_on is None}
            now = [replace(c, date=at.get(c.id, c.date)) for c in cash]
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
) -> Outcome:
    """The outcome every reading gives, else undetermined with what decides (`named`). Each reading
    gives the outcomes it may have (several when the seller's figures leave them open); `may`, those
    not read (`Uncertain.may`). Then the tokens of what is not a payment: `several_debts`, the
    outcomes differ with the debts the payments pay (OQ-21); `imputation`, with the imputation on
    the loan (OQ-108, founder question 35); `before_servicing_start`, with the seller's figures.
    When one may find no instalment unpaid at the receipt, `nothing_due:<receipt>:<the day the
    arrears were read>:<the others>`, so the card never says « réglé » where nothing was owed.
    `between`: only ends were read; what one between them may find where they differ."""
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
    outcomes = _ANY if UNKNOWN in seen else seen | frozenset(between)
    if NOTHING_DUE in outcomes and outcomes - {NOTHING_DUE}:
        others = "_or_".join(x for x in (PAID, UNPAID) if x in outcomes)
        tokens.append(f"nothing_due:{receipt.isoformat()}:{read.isoformat()}:{others}")
    return Outcome(UNDETERMINED, detail=",".join(tokens))
