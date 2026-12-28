"""Notice readings (M3b-3, brief B2 and B3; plan docs/design/m3b-3-plan.md §5.2): whether a loan's
acceleration counts, when its pack's acceleration reads a notice. Pure: no I/O, no clock, no float.

« […] si le contrat de prêt d'une somme d'argent peut prévoir que la défaillance de l'emprunteur
non commerçant entraînera la déchéance du terme, celle-ci ne peut, sauf disposition expresse et non
équivoque, être déclarée acquise au créancier sans la délivrance d'une mise en demeure restée sans
effet, précisant le délai dont dispose le débiteur pour y faire obstacle […] » (Cass. 1re civ. 3
juin 2015, 14-15.655; OQ-101). The notice itself is checked by `rules.acceleration_cause`; this
module asks whether it was left without effect: whether the arrears due at its receipt `r` were
still unpaid at the end of its delay's last day `L` (OQ-108's default: a partial payment does not
regularise; the instalments falling due inside the delay are not the notice's).

« […] le virement ne vaut paiement que lorsqu'il a été effectivement réalisé par l'inscription de
son montant au compte du bénéficiaire […] » (Cass. 1re civ. 23 juin 1993, 91-14.472: a transfer
ordered within the delay, credited after it, « le paiement était tardif »). Which of the bank's two
dates is that crediting no text read says (OQ-62), so an input the file does not date is read both
ways, and an outcome is stated only when every reading gives it:

* a bank payment whose booking and value dates straddle `L`, or `r` (review round 10): at each —
  its own dates, whatever day the ledger dates its allocation on (`CashEvent.made_on`);
* money pending (`facts.PendingMoney`): rejected, or allocated at each of its dates, and on the day
  the ledger would date it (`pending_by`);
* a payment taken back (« désimputé ») by `L`: never allocated, or allocated at its day — beside
  what of it is pending, when that is less;
* a payment in several allocations is one input, read whole (`spells`): what the file held of it at
  once is added up, what it held in turn — taken back, or returned by the bank in part, then
  allocated again — is the same money. On each day read it counts for no more than its amount and
  for no less than its allocations live that day;
* the imputation of the file's payments and credits on the loan (review round 8): as the pack books
  them — the interest of every instalment due first, the legal or late interest and the charges in
  their rank, then the capital — or the notice's instalments first, the oldest, whatever the pack
  books the money on (review round 9; `replay._Arrears`, no more replay);
* the debt a payment pays when the debtor named none, or what it leaves of the one he named, and
  the file holds several (review round 9, new:several-loans-imputation-read-one-way; C. civ.
  1342-10): the notice's loan first, or the others due first, in whatever order (round 10,
  `engine.debts`);
* the interest échu the seller declares in our opening (EU 3.10; review round 9): an instalment's
  the notice claims, or none's (no more replay);
* the seller's payments before our servicing start when the delay ends before it (the replay's
  caller, `replay._Run`, reads the opening).

Review round 5 (new:other-notice-delay-default-claims-more): an acceleration whose notice was left
without effect counts only when every other notice of the loan whose delay ran past that notice's
and ended before the acceleration (`rules.expired_notices`) was left without effect too, each read
the same way: one complied with in every reading makes it not counted (`Outcome.other`: the loan
runs on its schedule), one whose readings differ makes it undetermined, its tokens followed by
`other_notice:<received>:<last day>` — no text read decides (OQ-106's conservative default, founder
question 32). Their readings are the acceleration's, within its `PROBE_BUDGET`.

Review round 6 (new:nothing-due-notice-said-paid): a notice received when no instalment was unpaid
— by the schedule and the file's payments, at its receipt (or, received before our servicing
start, at our start) — claimed no arrears left unpaid: a reading says so (`NOTHING_DUE`), never
that they were « paid ». Every reading saying so, the acceleration is not counted (the loan on its
schedule, `Outcome.nothing_due`: OQ-106's conservative default, founder question 34; CA Douai 19
déc. 2024, 22/03297, held for a consumer credit with no payment incident at the lender's date the
acceleration not valid); readings giving different reasons are undetermined (brief B2). Another
notice of the loan whose receipt is not recorded is read both ways too: the acceleration is
undetermined (`replay._Run._readings`, `rules.unreceived_notice`; founder question 33).

Bounds, each claiming less: more than `BOUND` uncertain payments within one delay, or a payment
moved between loans more than `BOUND` times, leave the acceleration undetermined; in a file of
several loans, money pending or a payment taken back by `L` too (founder questions 14, 24, 26):
which loan it would have paid is never guessed."""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, replace
from datetime import date
from itertools import product, takewhile

from collectoo_worker.engine.facts import CashEvent, Day, PendingMoney

#: At most this many uncertain payments within one delay are read every way, whatever the number of
#: their allocations (3, each at two dates or not at all → 27 readings).
BOUND = 3
#: At most this many probe replays for one acceleration a night (review round 1, PERF-1; round 2:
#: each acceleration's budget, never spent by another's readings): the nightly's 300 s at 50,000
#: files holds only so (docs/benchmarks/engine.md); an acceleration whose readings would exceed it
#: is not counted (`readings_beyond_budget:<n>`, claims less; founder question 29). Nine reads two
#: money pending at both their dates, or three dated once.
PROBE_BUDGET = 9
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
    #: the loan's accelerations found regularised (their ids): they end nothing of its schedule
    regularised: tuple[str, ...] = ()
    #: the loan's accelerations a later one decided on its own notice supersedes (their ids, the
    #: tape's included): they end nothing of its schedule either (review round 2)
    superseded: tuple[str, ...] = ()
    #: the loan's other accelerations neither decided nor superseded, after this one (review round
    #: 2), or undetermined the same day with another detail (round 4): (state, date, detail) each —
    #: each a status of its own, as this one
    also: tuple[tuple[str, Day | None, str], ...] = ()
    #: `regularised` by another notice of the loan complied with, the acceleration's own left
    #: without effect (review round 5): `date` that notice's last day, `detail` « <its receipt>:<the
    #: acceleration's notice's receipt> »
    other: bool = False
    #: `regularised` because no instalment was unpaid at the notice's receipt (review round 6):
    #: never « paid »; `detail` ends with the day the arrears were read (its receipt, or our start)
    nothing_due: bool = False


@dataclass(frozen=True, slots=True)
class Uncertain:
    """One payment read several ways: its token (what decides) and, per reading, the cash list it
    gives (`variants`): at its earlier date (as the replay) and, when `days` holds both, at the
    later one, each without then with the money not allocated to the loan today: what was taken
    back, as if it never was (`undone` at the earlier date, `undone_later` at the later: `_kept`),
    and `pending`, on each day it may be allocated (`on`: those of its earlier date, then of its
    later)."""

    token: str
    payment: str = ""  # `_key`
    days: tuple[date, ...] = ()
    pending: PendingMoney | None = None
    on: tuple[tuple[date, ...], ...] = ()
    undone: tuple[CashEvent, ...] = ()
    undone_later: tuple[CashEvent, ...] = ()

    def variants(self, cash: Sequence[CashEvent]) -> list[list[CashEvent]]:
        # what is not allocated today has the payment's dates: both at the earlier, or at the later
        low = list(cash)
        high = [self._later(c) for c in cash] if self.days else low
        ways = [low, high] if self.days else [low]
        for way, back in ((low, self.undone), (high, self.undone_later)):
            if back:
                ids = {c.id for c in back}
                ways.append([*(c for c in way if c.id not in ids), *back])
        if self.pending is None:
            return ways
        at = [(low, d) for d in sorted({d for on in self.on for d in on})]
        if self.days:
            at = [(low, d) for d in self.on[0]] + [(high, d) for d in self.on[-1]]
        return ways + [[*way, self._allocated(self.pending, d)] for way, d in at]

    def _later(self, c: CashEvent) -> CashEvent:
        """`c`, one of the payment's allocations, read at its later date: what the bank left of it,
        allocated again before it, too."""
        high = max(self.days)
        if _key(c) != self.payment or c.undone_on is not None or c.date >= high:
            return c
        return replace(c, date=high)

    @staticmethod
    def _allocated(p: PendingMoney, day: date) -> CashEvent:
        name = f"pending:{p.id}:{day.isoformat()}"
        return CashEvent(name, day, p.amount_minor, order="~", payment_id=p.id)


def _key(c: CashEvent) -> str:
    """The payment of an allocation; any other money, itself."""
    return c.payment_id or c.id


def _by_payment(cash: Iterable[CashEvent]) -> dict[str, list[CashEvent]]:
    """The money by payment (`_key`), each one's allocations in the order they were posted."""
    out: dict[str, list[CashEvent]] = {}
    for c in sorted(cash, key=lambda c: (c.order, c.id)):
        out.setdefault(_key(c), []).append(c)
    return out


def moves(cash: Sequence[CashEvent]) -> dict[str, list[CashEvent]]:
    """Each bank payment's allocations on the file, in the order they were posted."""
    return _by_payment(c for c in cash if c.kind == "payment" and c.payment_id is not None)


def spells(entries: Sequence[CashEvent]) -> list[list[CashEvent]]:
    """A payment's allocations (posting order) by the time the file held them: together, different
    money — a payment allocated in steps —; in turn, the same money allocated again. A désimputation
    and a bank return each take back every allocation the payment has on the file, so an allocation
    starts a new spell when it was posted after the end of the one before it (`CashEvent.ended`).
    Never told by the days the ledger dates them: it moves an allocation and its return to our
    servicing start, and dates a désimputation on the allocation's own day. Where `ended` is not
    given (a case written by hand), allocations that ended alike were held together."""
    out: list[list[CashEvent]] = []
    for c in entries:
        if out and _held_with(out[-1][-1], c):
            out[-1].append(c)
        else:
            out.append([c])
    return out


def _held_with(before: CashEvent, c: CashEvent) -> bool:
    if before.ended:
        return c.order < before.ended
    ends = (before.date, before.returned_on, before.undone_on)
    return before.returned_on is None or ends == (c.date, c.returned_on, c.undone_on)


def held_together(before: CashEvent, c: CashEvent) -> bool:
    """Whether the file held at once two allocations of one payment, `c` posted after `before`."""
    return _key(before) == _key(c) and _held_with(before, c)


def _total(spell: Sequence[CashEvent]) -> int:
    return sum(c.amount_minor for c in spell)


def _there(entries: Sequence[CashEvent], last: date) -> list[list[CashEvent]]:
    """The spells of a payment there on `last`: allocated by then, neither taken back since nor
    returned by it. More than one only when the ledger dated their returns on our start."""
    return spells(
        [
            c
            for c in entries
            if c.date <= last
            and c.undone_on is None
            and (c.returned_on is None or c.returned_on > last)
        ]
    )


def moved(entries: Sequence[CashEvent], last: date) -> list[date]:
    """The days a payment was moved of what the file held of it by `last`: each désimputation of an
    allocation dated by then followed by another one. What the bank left of it after `last`,
    allocated again since, is no money of the delay, however often it was moved."""
    return [
        s[0].undone_on
        for s in spells(entries)[:-1]
        if s[0].undone_on is not None and s[0].date <= last
    ]


def _moves_bound(cash: Sequence[CashEvent], last: date) -> Outcome | None:
    """A payment moved more than `BOUND` times of what a delay ending on `last` reads: undetermined
    (claims less)."""
    for entries in moves(cash).values():
        if len(moved(entries, last)) > BOUND:
            first = min(c.days()[0] for c in entries)
            return Outcome(UNDETERMINED, detail=f"payment_moves_beyond_three:{first.isoformat()}")
    return None


def _same_money(entries: Sequence[CashEvent], amount: int, last: date) -> bool:
    """Whether `amount` (more than none), not allocated to the loan today, is what is left of a
    payment the bank took back after `last`: with what the file holds of it again there, no more
    than what stands whole there (`in_time`), so it changes no reading."""
    there = _there(entries, last)
    amount += sum(_total(s) for s in there if s[0].returned_on is None)
    return any(amount <= _total(s) for s in there)


def pending_by(
    cash: Sequence[CashEvent],
    pending: Sequence[PendingMoney],
    last: date,
    start: date | None = None,
) -> list[tuple[PendingMoney, tuple[tuple[date, ...], ...]]]:
    """The money pending that a delay ending on `last` reads, each with the days it may be allocated
    on, by its own dates: that date (brief B3), but never before the bank return that took it back
    from this file, where it was until then; and the day the ledger would date it, that of its last
    return from any file (`PendingMoney.not_before`). A return dated our servicing start `start`, or
    before it, says nothing (`CashEvent.made_on`)."""

    def latest(*returns: Day | None) -> date:
        said = (d for d in returns if d is not None and (start is None or d > start))
        return max(said, default=date.min)

    paid = _by_payment(cash)
    out = []
    for p in sorted(pending, key=lambda p: (p.days(), p.id)):
        entries = paid.get(p.id, [])
        # never a désimputation's: it is the allocation's own day
        here = latest(*(c.returned_on for c in entries if c.undone_on is None))
        ledger = latest(here, p.not_before)
        on = tuple(tuple(sorted({max(d, here), max(d, ledger)})) for d in p.days())
        if on[0][0] <= last and not _same_money(entries, p.amount_minor, last):
            out.append((p, on))
    return out


def uncertain(  # noqa: PLR0913 - the file's money, the delay and what bounds its readings
    cash: Sequence[CashEvent],
    pending: Sequence[PendingMoney],
    last: date,
    *,
    several_loans: bool,
    start: date | None = None,
    receipt: date | None = None,
) -> list[Uncertain] | Outcome:
    """The payments a delay ending on `last` reads both ways, each once whatever its allocations, or
    the outcome a bound gives first. A bank payment's two dates are read when one is by `last` and
    the other after it, or, where what the notice found when received on `receipt` is read, one
    before it and the other not (review round 10: money that came before the notice may have left it
    nothing to claim; both dates of money pending were read already)."""
    bound = _moves_bound(cash, last)
    if bound is not None:
        return bound
    paid = _by_payment(c for c in cash if c.kind == "payment")
    if several_loans and any(
        c.undone_on is not None and c.date <= last and _kept([c], last, receipt)
        for x in paid.values()
        for c in x
    ):
        return Outcome(UNDETERMINED, detail="several_loans_taken_back")
    dated = {p.id: (p, on) for p, on in pending_by(cash, pending, last, start)}
    if dated and several_loans:
        return Outcome(UNDETERMINED, detail="several_loans_pending")
    out: list[Uncertain] = []
    for key, entries in sorted(
        paid.items(), key=lambda x: min((c.date, c.order, c.id) for c in x[1])
    ):
        days = _both_dates(entries, last, receipt)
        undone, later = _taken_back(entries, last, receipt, days)
        if not days and not undone:
            continue
        first = entries[0]
        token = f"payment_taken_back:{first.days()[0].isoformat()}"
        if days:
            assert first.booking is not None and first.value is not None  # noqa: S101 - `days`
            token = f"payment_date:{first.booking.isoformat()}:{first.value.isoformat()}"
        # a payment désimputé is pending again on the file (review round 1, ENG-4): one money, read
        # once — but what the file held, where less of it is pending, or on other days alone
        p, on = dated.pop(key, (None, ()))
        read = {d for x in on for d in x}
        undone, later = (
            () if p and _total(x) <= p.amount_minor and {c.date for c in x} <= read else x
            for x in (undone, later)
        )
        out.append(Uncertain(token, key, days, p, on, undone, later))
    for p, on in dated.values():
        token = f"payment_pending:{p.days()[0].isoformat()}:{p.state}"
        out.append(Uncertain(token, p.id, pending=p, on=on))
    if len(out) > BOUND:
        return Outcome(UNDETERMINED, detail=f"payments_beyond_three:{len(out)}")
    return out


def _both_dates(entries: Sequence[CashEvent], last: date, receipt: date | None) -> tuple[date, ...]:
    """A bank payment's two dates when the delay reads both: an allocation of it, dated before the
    later, is there on `last` or came before `receipt`, and the later is past it."""
    for c in entries:
        if c.undone_on is not None or c.booking is None or len(c.days()) == 1:
            continue
        low, high = c.days()
        there = c.returned_on is None or c.returned_on > last
        if (c.date <= last < high and there) or (receipt is not None and c.date < receipt <= high):
            return low, high
    return ()


def _taken_back(
    entries: Sequence[CashEvent], last: date, receipt: date | None, days: Sequence[date]
) -> tuple[tuple[CashEvent, ...], tuple[CashEvent, ...]]:
    """What a payment taken back and not allocated again to the loan since may have paid by `last`:
    the most the file held of it at once since its last bank return, as if it never was taken back
    (`_kept`), at the day it was allocated on and, where the payment is read at both its dates
    (`days`: its other allocations' are) or would be so allocated (`_both_dates`), at the later."""
    since = list(takewhile(lambda c: c.undone_on is not None, reversed(entries)))[::-1]
    held = max(spells([c for c in since if c.date <= last]), key=_total, default=[])
    kept = _kept(held, last, receipt)
    if _same_money(entries, _total([c for c in kept if c.returned_on is None]), last):
        return (), ()
    high = max(days or _both_dates(kept, last, receipt), default=date.max)
    later = [replace(c, date=max(c.date, high)) for c in held]
    return kept, _kept([c for c in later if c.date <= last], last, receipt)


def _kept(held: Sequence[CashEvent], last: date, receipt: date | None) -> tuple[CashEvent, ...]:
    """`held`, allocations taken back (« désimputées »), as if they never were: what was left of
    them on `last`, from their day on — the bank may have returned money of the payment, or a refund
    been paid, since (`CashEvent.left`) —; and what the notice found of them besides, received after
    that day on `receipt`, until the day less was left."""
    if not held:
        return ()
    first, total = held[0], _total(held)

    def left(day: date) -> int:
        return min((total, *(minor for since, minor in first.left if since <= day)))

    stays = left(last)
    kept = [replace(c, returned_on=None, undone_on=None) for c in held if stays]
    if stays < total:
        kept = [replace(c, amount_minor=stays) for c in kept[:1]]
    if receipt is not None and first.date < receipt and left(receipt) > stays:
        gone = min(since for since, minor in first.left if minor < left(receipt))
        found = replace(first, id=f"{first.id}:returned", returned_on=gone, undone_on=None)
        kept.append(replace(found, amount_minor=left(receipt) - stays))
    return tuple(kept)


def readings(cash: Sequence[CashEvent], inputs: Sequence[Uncertain]) -> Iterator[list[CashEvent]]:
    """Every reading: each uncertain payment taken each of its ways (`Uncertain.variants`)."""
    if not inputs:
        yield list(cash)
        return
    for choice in product(*(range(len(u.variants(cash))) for u in inputs)):
        current = list(cash)
        for u, k in zip(inputs, choice, strict=True):
            current = u.variants(current)[k]
        yield current


def in_time(cash: Sequence[CashEvent], last: date) -> list[CashEvent]:
    """The money there on `last`: each payment made by then (`date`, its own), never one made after
    it. A bank return after it leaves the payment there, whole: every allocation the file held at
    once (`spells`). What it held in turn is the same money, never read twice — the ledger dates a
    return our servicing start at the earliest for a payment booked before it, so the file does not
    say it came by then —: the most it held at once counts, no more than the payment and no less
    than its allocations live that day. A désimputation is no return: its two readings are
    `Uncertain.variants`."""
    whole: set[str] = set()
    again: set[str] = set()
    for entries in _by_payment(cash).values():
        there = _there(entries, last)
        most = max(there, key=_total, default=[])
        whole.update(c.id for c in most)
        again.update(c.id for s in there if s is not most for c in s)
    return [
        replace(c, returned_on=None) if c.id in whole else c
        for c in cash
        if c.date <= last and c.id not in again
    ]


def other_notice(received: date, last: date) -> str:
    """The token naming another notice whose readings differ (review round 5): its receipt and its
    delay's last day."""
    return f"other_notice:{received.isoformat()}:{last.isoformat()}"


#: What `unknown` may be: the seller's payments before our start decide each outcome.
_ANY = frozenset({PAID, UNPAID, NOTHING_DUE})


def combine(  # noqa: PLR0913, PLR0917 - the readings, their inputs and the days they name
    found: Sequence[frozenset[str]],
    inputs: Sequence[Uncertain],
    acceleration: date,
    last: date,
    receipt: date,
    read: date,
    *,
    imputation: bool = False,
    several_debts: bool = False,
    in_delay: bool = False,
) -> Outcome:
    """The outcome every reading gives, else undetermined with what decides — a reason too:
    readings finding the arrears paid in some and nothing due in others are undetermined (brief
    B2; review round 6). Each reading gives the outcomes it may have (`replay._Run._probe`: several
    when the seller's figures leave them open). Review round 7
    (new:undetermined-nothing-due-reading-worded-paid-or-not): when one may find no instalment
    unpaid at the receipt, `nothing_due:<receipt>:<read>:<the others>` names it with the others'
    outcomes (`paid`, `unpaid`, `paid_or_unpaid`) — `read`, the day the arrears were read (the
    receipt, or our start when it was received before it and the delay ended after it) — so the
    card never says « réglé » for a reading where nothing was owed; on 2deaa2c it said « réglé ou
    non » for every undetermined reading. Review round 8: `imputation`, whether a reading's outcomes
    differ with the imputation of the payments and credits (`replay._Arrears`: as the pack books
    them, or on the notice's instalments first), named `imputation:<last>` (OQ-108, founder question
    35). Review round 9: `several_debts`, whether they differ with the debt the payments naming none
    pay first, named `several_debts_imputation:<last>` (OQ-21, OQ-108). Review round 10: the orders
    of the debts read are those at the ends (`engine.debts`); between nothing due and unpaid, one
    may find the arrears paid when a payment came inside the delay (`in_delay`) — never said
    « n'a pas été réglé » alone then; whether the imputation would decide in such an order is not
    read, nor named."""
    seen = frozenset().union(*found) if found else frozenset()
    if seen == {UNPAID}:
        return Outcome(COUNTED, acceleration)
    if seen == {PAID}:
        return Outcome(REGULARISED, last)
    if seen == {NOTHING_DUE}:
        return Outcome(REGULARISED, last, nothing_due=True)
    tokens = [u.token for u in inputs]
    if several_debts:
        tokens.append(f"several_debts_imputation:{last.isoformat()}")
    if imputation:
        tokens.append(f"imputation:{last.isoformat()}")
    if UNKNOWN in seen or any(len(f) > 1 for f in found):
        tokens.append(f"before_servicing_start:{last.isoformat()}")
    outcomes = _ANY if UNKNOWN in seen else seen | ({PAID} if several_debts and in_delay else set())
    if NOTHING_DUE in outcomes and outcomes - {NOTHING_DUE}:
        others = "_or_".join(x for x in (PAID, UNPAID) if x in outcomes)
        tokens.append(f"nothing_due:{receipt.isoformat()}:{read.isoformat()}:{others}")
    return Outcome(UNDETERMINED, detail=",".join(tokens))


__all__ = [
    "BOUND",
    "COUNTED",
    "MISSING",
    "NOTHING_DUE",
    "NOT_JUSTIFIED",
    "NOT_STARTED",
    "PAID",
    "PROBE_BUDGET",
    "REGULARISED",
    "UNDETERMINED",
    "UNKNOWN",
    "UNPAID",
    "Outcome",
    "Uncertain",
    "combine",
    "in_time",
    "moved",
    "moves",
    "other_notice",
    "pending_by",
    "readings",
    "spells",
    "uncertain",
]
