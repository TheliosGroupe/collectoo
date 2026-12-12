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
* money pending (`facts.PendingMoney`): rejected, or allocated at each of its dates;
* a payment taken back (« désimputé ») by `L`: never allocated, or allocated at its day;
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

from collections.abc import Iterator, Sequence
from dataclasses import dataclass, replace
from datetime import date
from itertools import product

from collectoo_worker.engine.facts import CashEvent, Day, PendingMoney

#: At most this many uncertain payments within one delay are read every way (3 → 27 readings).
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
    """One input read several ways: its token (what decides) and, per reading, the cash list it
    gives (`variants`)."""

    token: str
    kind: str  # payment_date | payment_pending | payment_taken_back
    cash_id: str = ""
    pending: PendingMoney | None = None
    days: tuple[date, ...] = ()
    payment_id: str | None = None

    def variants(self, cash: Sequence[CashEvent]) -> list[list[CashEvent]]:
        if self.kind == "payment_date":  # at the earlier date (as the replay), then at the later
            return [
                list(cash),
                [replace(c, date=max(self.days)) if self._is(c) else c for c in cash],
            ]
        if self.kind == "payment_taken_back":  # never allocated (as the replay), then allocated
            live = [
                replace(c, returned_on=None, undone_on=None) if c.id == self.cash_id else c
                for c in cash
            ]
            return [list(cash), live]
        assert self.pending is not None  # noqa: S101 - payment_pending carries its money
        p = self.pending
        return [list(cash)] + [
            [*cash, CashEvent(f"pending:{p.id}:{d.isoformat()}", d, p.amount_minor, order="~")]
            for d in p.days()
        ]

    def _is(self, c: CashEvent) -> bool:
        """`c`, or the money left of the same payment allocated again on the same day (a part the
        bank took back since, the ledger dating both our start)."""
        same = c.payment_id is not None and c.payment_id == self.payment_id
        return c.id == self.cash_id or (same and c.undone_on is None and c.date == min(self.days))


def moves(cash: Sequence[CashEvent]) -> dict[str, list[CashEvent]]:
    """Each bank payment's allocations on the file, in the order they were posted."""
    out: dict[str, list[CashEvent]] = {}
    for c in sorted(cash, key=lambda c: (c.order, c.id)):
        if c.kind == "payment" and c.payment_id is not None:
            out.setdefault(c.payment_id, []).append(c)
    return out


def moved(entries: Sequence[CashEvent]) -> list[date]:
    """The days a payment was moved: each désimputation followed by another allocation of it."""
    return [
        c.undone_on
        for i, c in enumerate(entries)
        if c.undone_on is not None and i + 1 < len(entries)
    ]


def _moves_bound(cash: Sequence[CashEvent], last: date, *, several_loans: bool) -> Outcome | None:
    """A payment moved by the delay's last day: beyond `BOUND` moves, or in a file of several
    loans, undetermined (claims less)."""
    for entries in moves(cash).values():
        days = moved(entries)
        if not days or min(c.date for c in entries) > last:
            continue
        if len(days) > BOUND:
            first = min(c.days()[0] for c in entries)
            return Outcome(UNDETERMINED, detail=f"payment_moves_beyond_three:{first.isoformat()}")
        if several_loans:
            return Outcome(UNDETERMINED, detail="several_loans_taken_back")
    return None


def uncertain(
    cash: Sequence[CashEvent],
    pending: Sequence[PendingMoney],
    last: date,
    *,
    several_loans: bool,
    receipt: date | None = None,
) -> list[Uncertain] | Outcome:
    """The inputs a delay ending on `last` reads both ways, or the outcome a bound gives first. A
    bank payment's two dates are read when one is by `last` and the other after it, or, where what
    the notice found when received on `receipt` is read, one before it and the other not (review
    round 10: money that came before the notice may have left it nothing to claim; both dates of
    money pending were read already)."""
    bound = _moves_bound(cash, last, several_loans=several_loans)
    if bound is not None:
        return bound
    out: list[Uncertain] = []
    by_payment = moves(cash)
    for c in sorted(cash, key=lambda c: (c.date, c.order, c.id)):
        if c.kind != "payment":
            continue
        if c.undone_on is not None:
            if c.date > last:
                continue
            if several_loans:
                return Outcome(UNDETERMINED, detail="several_loans_taken_back")
            again = by_payment.get(c.payment_id or "", [])
            if again and again[-1] is not c and again[-1].undone_on is None:
                continue  # allocated again to the loan: its live allocation is read
            taken = f"payment_taken_back:{c.days()[0].isoformat()}"
            out.append(Uncertain(taken, "payment_taken_back", c.id))
            continue
        if c.booking is None or c.value is None or c.booking == c.value:
            continue
        low, high = c.days()
        read = Uncertain(
            f"payment_date:{c.booking.isoformat()}:{c.value.isoformat()}",
            "payment_date",
            c.id,
            days=(low, high),
            payment_id=c.payment_id,
        )
        # one allocated again after a bank return is dated by it, or read with the first (`_is`)
        if (
            c.date == low
            and not any(u.kind == read.kind and u._is(c) for u in out)
            and (
                (low <= last < high and (c.returned_on is None or c.returned_on > last))
                or (receipt is not None and low < receipt <= high)
            )
        ):
            out.append(read)
    dated = [p for p in pending if p.days()[0] <= last]
    if dated and several_loans:
        return Outcome(UNDETERMINED, detail="several_loans_pending")
    out = _with_pending(out, cash, dated)
    if len(out) > BOUND:
        return Outcome(UNDETERMINED, detail=f"payments_beyond_three:{len(out)}")
    return out


def _with_pending(
    inputs: list[Uncertain], cash: Sequence[CashEvent], dated: Sequence[PendingMoney]
) -> list[Uncertain]:
    """The money pending by the last day added to the inputs. A payment désimputé is pending again
    on the file (review round 1, ENG-4): one money, read once — rejected, or allocated at each of
    its dates — under its taken-back token, never twice (nor twice toward the bound)."""
    out = list(inputs)
    payment_of = {c.id: c.payment_id for c in cash}
    for p in sorted(dated, key=lambda p: (p.days(), p.id)):
        same = next(
            (
                u
                for u in out
                if u.kind == "payment_taken_back" and payment_of.get(u.cash_id) == p.id
            ),
            None,
        )
        if same is not None:
            out[out.index(same)] = Uncertain(same.token, "payment_pending", pending=p)
            continue
        token = f"payment_pending:{p.days()[0].isoformat()}:{p.state}"
        out.append(Uncertain(token, "payment_pending", pending=p))
    return out


def readings(cash: Sequence[CashEvent], inputs: Sequence[Uncertain]) -> Iterator[list[CashEvent]]:
    """Every reading: each uncertain input taken each of its ways (≤ 3^BOUND cash lists)."""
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
    it. A bank return after it leaves the payment there, whole — the ledger dates it our servicing
    start at the earliest for a payment booked before it, so the file does not say it came by then
    —: what is left of it allocated again is the same money, never read twice. A désimputation is no
    return: its two readings are `Uncertain.variants`."""
    by_then = [c for c in cash if c.date <= last]
    whole: dict[str, str] = {}  # by payment, its first allocation returned after `last`
    for c in sorted(by_then, key=lambda c: (c.order, c.id)):
        if c.undone_on is None and c.returned_on is not None and c.returned_on > last:
            whole.setdefault(c.payment_id or c.id, c.id)
    return [
        replace(c, returned_on=None) if (c.payment_id or c.id) in whole else c
        for c in by_then
        if whole.get(c.payment_id or c.id, c.id) == c.id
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
    "readings",
    "uncertain",
]
