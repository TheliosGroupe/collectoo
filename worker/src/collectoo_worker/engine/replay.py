"""The replay (design §8; plan docs/design/m3a-4-plan.md §2): one file, from its servicing start
(earlier only for the pre-cut-off days a B2B claim policy asks for) to `through`, interleaving
accrual, charges, capitalisation and the unchanged M2b waterfall at each cash date. Pure: no I/O, no
clock, no float.

Day order on a breakpoint D (design §8.2): the days before D are accrued (open segments); schedule
interest due on D; charges falling due on D; capitalisation on D; cash events on D in M2b order
(booking date, then the order key, then the id); then each stream's value for D onward is computed
from what is owed after all of it — so the base drops on a payment's day (the payment day is not
charged on what it paid) and rises on a return's day (design §8.2, §8.3 « end = the day the base
drops »).

A décompte « au D » holds the days before D, the charges, capitalisations and cash events dated on
or before D (design §8.3)."""

from __future__ import annotations

from bisect import bisect_left
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from copy import copy
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from functools import cached_property, partial
from itertools import zip_longest
from typing import Any, NamedTuple

from collectoo_worker.engine import calendar, debts, hashing, l313_3, limitation, readings, rules
from collectoo_worker.engine import schedule as sched
from collectoo_worker.engine.daycount import (
    Conventions,
    a_year_after,
    add_years,
    basis,
    basis_changes,
    day_count,
)
from collectoo_worker.engine.facts import (
    CashEvent,
    Day,
    Delta,
    Event,
    Facts,
    Item,
    ScheduleLine,
    live_events,
    term,
)
from collectoo_worker.engine.facts import check as check_facts
from collectoo_worker.engine.numbers import micro_text, percent_micro, percent_of
from collectoo_worker.engine.packs import (
    COMPONENTS,
    DELAY_NOT_ASSESSED_REGIMES,
    NO_CAPITALISATION,
    REGIME_WHITELIST,
    Pack,
)
from collectoo_worker.engine.rates import RateBook, semester_start
from collectoo_worker.engine.rating import RateAt, RateBlock, RateGap, Rater, is_index_rate
from collectoo_worker.engine.timeline import OpenSegment, Value
from collectoo_worker.payments.allocation import (
    Allocation,
    Family,
    Line,
    Policy,
    Slot,
    allocate,
    cap_items,
)

ENGINE_VERSION = "engine-1"
ONE_DAY = timedelta(days=1)
#: public.ledger_component.sort_order (migrations 20261108170000, 20261207090000).
COMPONENT_ORDER: Mapping[str, int] = {
    "principal": 10,
    "accrued_interest": 20,
    "contractual_interest": 21,
    "late_interest": 22,
    "legal_interest": 23,
    "late_penalty": 24,
    "capitalised_interest": 25,
    "other_balances": 30,
    "statutory_indemnity": 40,
    "b2b_flat_indemnity": 41,
    "contractual_indemnity": 42,
    "procedure_cost": 60,
    "enforcement_cost": 61,
    "balancing_line": 90,
}
_CONTRACT_DAY_COUNTS = {
    "ACT/ACT_CALENDAR": "calendar",
    "ACT/365F": "ACT/365F",
    "ACT/360": "ACT/360",
    "30/360": "30/360",
    "30E/360": "30E/360",
}
Key = tuple[str, str]
_FAMILY = {c: Family(f) for c, f in COMPONENTS.items()}


# -- the result ------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SegmentLine:
    item_id: str
    component: str
    rule_id: str
    start: date
    end: date
    days: int
    basis: int
    base_minor: int
    rate_micro: int
    amount_minor: int
    base_components: tuple[str, ...]
    rate_rows: tuple[str, ...]
    refs: tuple[str, ...]
    kept: bool = False
    day_count: str = "calendar"  # the convention the days are counted by (design §8.3)


@dataclass(frozen=True, slots=True)
class PointLine:
    """Schedule interest falling due on an instalment's date (design §8.3); `kept` after an opening
    under the pack's L622-28 loan exception."""

    item_id: str
    component: str
    rule_id: str
    date: date
    seq: int
    amount_minor: int
    refs: tuple[str, ...]
    kept: bool = False


@dataclass(frozen=True, slots=True)
class ChargeLine:
    item_id: str
    component: str
    rule_id: str
    date: date
    amount_minor: int
    base_minor: int | None
    percent_micro: int | None
    held: bool
    refs: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class CapitalisationLine:
    item_id: str
    date: date
    moves: tuple[tuple[str, int], ...]
    amount_minor: int
    refs: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class CashResult:
    cash_id: str
    date: date
    kind: str
    amount_minor: int
    lines: tuple[Line, ...]
    remainder_minor: int
    policy: Mapping[str, Any]
    returned_on: Day | None
    cash_total_changed: bool


@dataclass(frozen=True, slots=True)
class Status:
    state: str  # blocked | provisional | hors_calcul
    reason: str
    item_id: str | None = None
    component: str | None = None
    since: date | None = None
    detail: str = ""


@dataclass(frozen=True, slots=True)
class Note:
    code: str
    item_id: str | None = None
    component: str | None = None
    date: date | None = None
    detail: str = ""


@dataclass(frozen=True)
class Replay:
    account_id: str
    through: date
    conventions: Conventions | None
    pack_version_ids: tuple[str, ...]
    computable: bool  # False: the file is blocked as a whole (no version, versions differ…)
    frozen_from: date | None  # hors calcul: nothing computed from this day
    lines: tuple[SegmentLine, ...]
    schedule_interest: tuple[PointLine, ...]
    charges: tuple[ChargeLine, ...]
    capitalisations: tuple[CapitalisationLine, ...]
    cash: tuple[CashResult, ...]
    statuses: tuple[Status, ...]
    notes: tuple[Note, ...]
    limitation: tuple[limitation.LimitationDate, ...]
    balances: Mapping[Key, int]
    posting_dates: tuple[date, ...]
    inputs_hash: str

    def totals(self) -> dict[str, int]:
        out = dict.fromkeys(("principal", "interest", "indemnity", "cost", "unclassified"), 0)
        for (_item, component), amount in self.balances.items():
            family = COMPONENTS[component]
            out[family] = out.get(family, 0) + amount
        out["total"] = sum(out.values())
        return out


# -- the run ---------------------------------------------------------------------------------------


@dataclass
class _Stream:
    item: Item
    rule: Mapping[str, Any]
    component: str
    base: tuple[str, ...]
    rate: Mapping[str, Any]
    year: str
    begin: date
    end: date  # exclusive: through, hors calcul, servicing end, a gap or a block
    stops: rules.Stops
    step_from: date | None = None
    step_micro: int = 0
    open: OpenSegment | None = None
    rows: tuple[str, ...] = ()
    notices: tuple[date, ...] = ()  # a notice-started stream on a loan: the receipts, in order


@dataclass
class _Loan:
    """What is decided so far of one loan's accelerations, in date order (review round 1, ENG-1,
    ENG-8; round 2: superseded ones; round 3: superseded by date only, known from the facts)."""

    recorded: list[tuple[date, str]] = field(default_factory=list)  # every one, the tape's too
    #: ours resting on a notice that justifies it (`rules.acceleration_cause` None), before the file
    #: is hors calcul: known from the facts before any reading (review round 3)
    justified: list[tuple[date, str]] = field(default_factory=list)
    #: the tape's dated the day of one of ours: that one, recorded with its document as the card
    #: asks (« à enregistrer avec sa pièce »): never read, never said again (review round 3); and
    #: any dated before a replacement put the recorded table in place, said once
    matched: tuple[str, ...] = ()
    tape: dict[str, date] = field(default_factory=dict)  # the tape's not matched: id → date
    final: readings.Outcome | None = None  # counted or undetermined: its later ones are not read
    at: date | None = None  # the date of the acceleration `final` decided
    decided: tuple[date, str] | None = None  # the latest one decided on its notice: (date, id)
    regularised: list[str] = field(default_factory=list)
    last: readings.Outcome | None = None  # the latest regularised
    #: those not decided: (date, id), and why — the tape's (`missing`), ours not justified (cause)
    open: list[tuple[tuple[date, str], str, str]] = field(default_factory=list)
    notes: tuple[tuple[str, Day | None, str], ...] = ()

    def superseded(self) -> tuple[str, ...]:
        """The accelerations dated before the latest one the file decided on its own notice
        (counted, undetermined or regularised): it supersedes them, so they end nothing — whichever
        way an undetermined one goes, as a counted one after a premature one always did (review
        round 2; golden `pack-later-notice-new-acceleration`). Review round 3: strictly before it —
        one of its own day is not superseded, whatever the ids (golden
        `pack-regularised-same-day-not-justified-first`, `-last`) — and the tape's matched by one of
        ours of its day."""
        return self.matched if self.decided is None else self._before(self.decided[0])

    def superseded_in_reading(self, day: date) -> tuple[str, ...]:
        """In a reading of another loan's acceleration dated `day` (`_Run._so_far`, this loan
        having nothing counted or undetermined that the reading counts), this loan's accelerations
        the file supersedes, within what the reading reads — known from the facts and `day`, never
        « so far » (review round 3), never past a final one (round 4): those dated before its first
        acceleration justified by its notice dated on or after `day`, else before its last one
        justified (the tape's matched by one of ours always).

        Why these are the file's: the loans' accelerations are decided in date order, so this
        loan's dated before `day` are decided; one of them counted or undetermined dated after the
        reading's end hides nothing the reading reads (all it reads is dated before it, superseded
        in both), and one dated by its end is the reading's counted one or makes it undetermined.
        Otherwise the first justified one on or after `day`, J, is decided by the file: past the
        reading's end it supersedes everything the reading reads; by its end — which then is our
        start, the delay read having ended before it and `day` — J's own delay ended before our
        start too, so J is counted or undetermined, never regularised (`_probe` reads no
        « paid » before our start): final, it ends the loan's schedule on its day in both and the
        file reads none of the loan's later ones (golden `pack-two-loans-before-start-other-final`,
        `-same-day-before-start-payment`; on 7f61f42 the last justified one superseded J). With
        none on or after `day`, every justified one was decided before it, regularised, and the
        latest supersedes (golden `pack-two-loans-other-superseded-after`, `-between`)."""
        later = [d for d, _ in self.justified if d >= day]
        anchor = min(later) if later else max((d for d, _ in self.justified), default=None)
        return self.matched if anchor is None else self._before(anchor)

    def _before(self, day: date) -> tuple[str, ...]:
        """The tape's matched and every acceleration dated strictly before `day`."""
        return (
            *self.matched,
            *(i for d, i in self.recorded if d < day and i not in self.matched),
        )

    def outcome(self) -> readings.Outcome:
        done, gone = tuple(self.regularised), self.superseded()
        # a seller's acceleration superseded is said, « à vérifier » (review round 3; OQ-106: the
        # engine judges no waiver of it; founder question 30)
        notes = self.notes
        if self.decided is not None:
            by = self.decided[0].isoformat()
            notes += tuple(
                ("tape_acceleration_superseded", self.tape[i], by) for i in gone if i in self.tape
            )
        if self.final is not None:
            # an undetermined one carries its acceleration's date (the card names it)
            day = self.final.date if self.final.state == readings.COUNTED else self.at
            return replace(self.final, date=day, notes=notes, regularised=done, superseded=gone)
        # every acceleration neither decided nor superseded ends the schedule (claims less) and
        # is said, each by its date (review round 1, ENG-8; round 2)
        left = sorted(x for x in self.open if x[0][1] not in gone)
        if left:
            (day, _id), state, detail = left[0]
            return readings.Outcome(
                state,
                day,
                detail,
                notes=notes,
                regularised=done,
                superseded=gone,
                also=tuple((s, k[0], d) for k, s, d in left[1:]),
            )
        if self.last is not None:
            return replace(self.last, notes=notes, regularised=done, superseded=gone)
        return readings.Outcome(readings.NOT_STARTED, notes=notes, superseded=gone)


@dataclass
class NoticesRead:
    """What a file's notices decide of its accelerations, kept from one of its two replays for the
    other (`value_dates.choose`, its payments counted from their booking or their value dates): a
    notice's delay reads both dates whichever is counted (`CashEvent.made_on`), so its probe replays
    are made once (`readings.PROBE_BUDGET`, an acceleration's a night)."""

    outcomes: dict[str, readings.Outcome] | None = None  # none: not read yet
    deciding: dict[str, set[str]] = field(default_factory=dict)  # `_Run.pending_deciding`
    calendar: dict[date, bool] = field(default_factory=dict)  # `_Run.calendar_read`


def replay(  # noqa: PLR0913 - every input of a replay, all but the facts by keyword
    facts: Facts,
    packs: Sequence[Pack],
    book: RateBook,
    *,
    through: date,
    known_at: datetime | None = None,
    conventions: Conventions | None = None,
    working_day: Callable[[date], bool] | None = None,
    notices: NoticesRead | None = None,
) -> Replay:
    """`notices`: the same one for the two replays of a file (`NoticesRead`)."""
    run = _Run(facts, packs, book, through, known_at, conventions, working_day, notices=notices)
    return run.result()


#: The arrears a notice claims are the contract's (M3b-3 plan §5.2): the capital due and the
#: schedule's interest échu, never the late interest or a charge.
ARREARS_INTEREST = ("contractual_interest",)
#: The interest échu the seller declares at our start (EU 3.10), whose instalment the file does not
#: say: an instalment's a notice claims, or none's (review round 9, `_Run._probe` reads both).
SELLER_INTEREST = "accrued_interest"

#: The first unregularised incident's arrears (M3b-4, plan docs/design/m3b-4-plan.md §5.1): the
#: capital due by the schedule, the schedule's interest échu and the seller's declared interest,
#: unpaid — the instalments' own sums, never the late interest or a charge.
INCIDENT_INTEREST = ("contractual_interest", "accrued_interest")
#: The interest no instalment carries of its own: owed by our opening, or booked by a correction
#: since, it is read on the last instalments (`_Run._walk`; COMPLIANCE OQ-121).
OTHER_INTEREST = tuple(
    c for c, family in COMPONENTS.items() if family == "interest" and c not in INCIDENT_INTEREST
)
#: The facts that replace a loan's schedule, recorded with their document (C. conso R312-35: a
#: rescheduling, a consumer loan's surendettement plan or measures): a table is never read past its
#: replacement, nor before the one that put it in place.
REPLACEMENTS = ("rescheduling", "surendettement_measures")
#: What cuts a reading of the first unregularised incident before through and the acceleration
#: (`_reading_ends`): the table replaced by one not recorded, the file hors calcul, our servicing
#: ended, the loan outside its pack's span — after it nothing is read, so no incident read before it
#: is no « none » (review round 8).
CUTS = ("replaced", "hors_calcul", "servicing_end", "outside_coverage")


def _first_clear(owed: Callable[[int], int], top: int) -> int:
    """The least share, 0 to `top`, that leaves nothing of `owed`, which never rises with it; `top`
    when none does."""
    if top == 0:
        return 0
    return min(bisect_left(range(top + 1), True, key=lambda x: owed(x) <= 0), top)


# One imputation's outcomes, each with the least share `x` of the seller's interest that gives it
# (`_Arrears`): two that differ, differ for some share — not only when one outcome is missing.
type Steps = tuple[tuple[str, int], ...]


class _Shares(NamedTuple):
    """What one payment of a reading found owed by each debt, what of it fell due since the payment
    had none been made (`newer`), what it paid of each, and whether it may be `lost` for the
    notice's instalments: the loan read owes other sums, late interest or charges."""

    owed: dict[str, int]
    newer: Mapping[str, int]
    paid: dict[str, int]
    lost: bool


class _Reading(NamedTuple):
    """What one probe replay gives: by each imputation of the payments and credits (`_Arrears`), its
    outcomes for each reading of the seller's declared interest, what each payment found owed and
    paid of the file's debts (`debts.Payment`, by payment), the day of the last one not wholly
    paid on the instalments, by either imputation, whether interest ran by the last day, and the
    arrears read."""

    ways: tuple[tuple[Steps, ...], tuple[Steps, ...]]
    shares: Mapping[str, _Shares]
    spare: date
    ran: bool
    arrears: tuple[_Arrears, ...] = ()


#: A delay's probe replays of the same money: those made, in the divisions of the payments among the
#: debts that may change them — the first, then these (none: more than the budget holds).
type _Made = tuple[list[_Reading], list[dict[str, debts.Order]] | None]


def _by_way(read: _Reading) -> list[frozenset[str]]:
    """The outcomes of a reading, each way it is read."""
    return [frozenset(outcome for steps in way for outcome, _x in steps) for way in read.ways]


def _outcomes(orders: Sequence[_Reading]) -> frozenset[str]:
    return frozenset().union(*(way for read in orders for way in _by_way(read)))


class _Arrears:
    """A notice's arrears in one reading's replay (`_Run._probe`): the instalments due by its
    receipt, their capital and their interest (`interest`: the components read as theirs), and what
    the day read (its receipt, or our start when received before it) and the delay's last day leave
    of them, by each imputation of the file's payments and credits (review round 8; OQ-108, founder
    question 35). No text read says which decides a notice's delay: both are read (brief B2).

    * As the pack books them: the interest of every instalment due first (C. civ. 1343-1 « Le
      paiement partiel s'impute d'abord sur les intérêts. »), the late or legal interest and the
      charges in their rank, then the capital — so a payment may pay another sum before the
      notice's capital. Money dated before our start is booked at it (founder question 10): what it
      paid of the notice's capital at its own date (brief B2) is read there, not on the interest of
      an instalment due after it (`_at_own_date`).
    * On the notice's instalments first, the oldest (C. civ. 1342-10): all the money paid on the
      loan, whatever the pack books it on — a later instalment's interest, or the legal interest run
      since the receipt, the seller's late interest or indemnity (review round 9,
      new:oldest-first-reading-ignores-legal-and-other-interest-booked: on d51f10e those stayed
      paid, and an acceleration was counted for 0,39 € of legal interest) — but never an
      instalment not yet due, nor what a payment returned since had paid.

    `x` below: the interest booked at our start may be, from none to all of it up to theirs, that of
    the instalments due after the receipt and before our start (review round 7: the seller's
    payments do not say whose it is, nor a correction): a reading gives every outcome some `x`
    gives."""

    def __init__(  # noqa: PLR0913, PLR0917 - the replay, the loan and the notice's delay
        self,
        run: _Run,
        item: Item,
        receipt: date,
        at: date,
        cash: Sequence[CashEvent],
        interest: tuple[str, ...],
    ) -> None:
        assert run.watched is not None  # noqa: S101 - the reading watched `read`
        self.run, self.item, self.receipt, self.at = run, item, receipt, at
        self.interest = interest
        self.read = max(receipt, run.start)
        self.lines = run.schedule_of[item.id]
        self.own = {c.id: c.date for c in cash}
        # the money there when the notice was received: made before it at its own date, not returned
        # by it — nor read twice when the bank took back a part of it since (`readings.in_time`)
        there = readings.in_time([c for c in cash if c.date < receipt], receipt)
        self.there = {c.id for c in there if c.returned_on is None}
        self.before = sum(x.interest_minor for x in self.lines if receipt < x.due_date < run.start)
        self.top = max(self._booked(self.read), self._booked(at))
        self.found = self._claimed(run.watched, self.read)
        self.left = self._claimed(run.arrears_balances(item.id, at), at)
        self.claims: dict[date, int] = {}

    def outcomes(self, *, known: bool) -> tuple[Steps, Steps]:
        """The outcomes as the pack books the money, then on the notice's instalments first;
        `known`: whether the delay ended on our start or after it (before it, the seller's undated
        payments decide what the opening does not show unpaid)."""
        return (
            self._outcomes(self._pack_found, self._pack_left, known=known),
            self._outcomes(self._oldest_found, self._oldest_left, known=known),
        )

    def _outcomes(
        self, found: Callable[[int], int], left: Callable[[int], int], *, known: bool
    ) -> Steps:
        out: dict[str, int] = {}
        # `found` and `left` never rise with the share: none of it, then the least that leaves
        # nothing of each, give every outcome and where it begins
        for x in sorted({0, _first_clear(left, self.top), _first_clear(found, self.top)}):
            if left(x) > 0:
                outcome = readings.UNPAID
            elif not known:
                outcome = readings.UNKNOWN
            else:
                outcome = readings.NOTHING_DUE if found(x) <= 0 else readings.PAID
            out.setdefault(outcome, x)
        return tuple(out.items())

    # -- as the pack books the money ---------------------------------------------------------------

    def _pack_found(self, x: int) -> int:
        """Unpaid at the receipt: less our money dated before it that is booked at our start, when
        the notice was received on it or before (review round 9,
        new:early-money-before-receipt-on-our-start-said-paid: on d51f10e the notice was said
        complied with, though nothing was left unpaid when it was received)."""
        capital, interest = self.found
        earlier = [r for r in self._made_before() if r.date == self.read]
        on_interest, on_capital = self._at_own_date(x, earlier)
        return capital + max(interest - x, 0) - on_interest - on_capital

    def _pack_left(self, x: int) -> int:
        """Unpaid at the delay's end: the interest below nothing when the interest of an instalment
        due after the receipt was paid, or credited: it never paid the notice's capital — but for
        our money dated before our start, booked at it on the interest of instalments due since,
        that paid that capital at its own date; less what our later money, had that interest been
        left to it, would not have paid of capital."""
        capital, interest = self.left
        rest = interest - x
        if rest > 0 or self.receipt >= self.run.start:
            return capital + max(rest, 0)
        placed = self._in_place(self.at)
        early = [r for r in placed if self.own[r.cash_id] < self.run.start]
        _on_interest, on_capital = self._at_own_date(x, early)
        booked = sum(self._on(r, ("principal",)) for r in placed)
        return capital + max(rest, min(booked - on_capital, 0))

    def _at_own_date(self, x: int, money: Sequence[CashResult]) -> tuple[int, int]:
        """What `money`, dated before our start and booked at it, pays at its own dates of the
        interest and of the capital, in the pack's order: never the interest of an instalment due
        since."""
        paid = [0, 0, 0]  # what ranks before the interest, the interest, what ranks after it
        capital = 0
        for r in sorted(money, key=lambda r: self.own[r.cash_id]):
            since = sum(
                line.interest_minor
                for line in self.lines
                if self.own[r.cash_id] < line.due_date < self.run.start
            )
            ahead, behind = self._others(Policy.from_json(r.policy))
            rest = self._on(r, tuple(COMPONENTS))
            for n, owed in enumerate((ahead, self.found[1] - min(x, since), behind)):
                now = max(min(rest, owed - paid[n]), 0)
                paid[n] += now
                rest -= now
            capital += rest
        return paid[1], capital

    def _others(self, policy: Policy) -> tuple[int, int]:
        """The loan's other sums unpaid at our start that `policy` pays before the capital: those
        before the interest, those after it."""
        assert self.run.watched is not None  # noqa: S101 - as in `__init__`
        limit = policy.family_rank(Family.PRINCIPAL)
        out = [0, 0]
        for c, amount in self.run.watched.items():
            rank = policy.family_rank(_FAMILY[c])
            if c not in self.interest and rank is not None and limit is not None and rank < limit:
                first = COMPONENT_ORDER[c] < min(COMPONENT_ORDER[i] for i in self.interest)
                out[0 if rank == 0 and first else 1] += max(amount, 0)
        return out[0], out[1]

    # -- on the notice's instalments first ---------------------------------------------------------

    def _oldest_found(self, x: int) -> int:
        return self._oldest(x, self.read, self._made_before())[0]

    def _oldest_left(self, x: int) -> int:
        return self._oldest(x, self.at, self._in_place(self.at))[0]

    def spare(self) -> date:
        """The last day a payment had more than the notice's instalments to pay; as the pack books
        it, any from the day another one fell due: its interest is paid before their capital."""
        since = min((x.due_date for x in self.lines if x.due_date > self.receipt), default=date.max)
        later = [r.date for r in self.run.cash if r.date >= since]
        return max(self._oldest(self.top, self.at, self.run.cash)[1], *later, date.min)

    def may_be_paid(
        self,
        day: date,
        most: Sequence[CashEvent],
        booked: Mapping[str, readings.Booked] | None = None,
    ) -> bool:
        """Whether the notice's instalments may have been paid on `day`: not when `most`, the most
        the file may have held of each payment, would not have paid them, all of it on them but what
        the other debts got for sure (`_elsewhere`; `booked`: `readings.booked_by`)."""
        ours, money = ("principal", *self.interest), []
        others = self._elsewhere(most, booked) if booked else 0
        for c in most:
            amount = c.amount_minor
            if c.kind == "netting":
                amount = sum(a for i, k, a in c.lines if i == self.item.id and k in ours)
            else:  # the oldest first: the later money came, the more had fallen due
                amount -= (off := min(amount, others))
                others -= off
            money.append((max(c.date, self.run.start), amount))
        return self._paid_first(self.top, day, money)[0] <= 0

    def _elsewhere(self, most: Iterable[CashEvent], booked: Mapping[str, readings.Booked]) -> int:
        """What the other debts got of `most` in every division, at least (C. civ. 1342-10: a
        payment goes first on the debts it names). Of the payments naming only some of them, all;
        or, where one is not all on those it names, what these owed when it was last booked,
        whoever paid it by then — but what those booked before it then paid, gone since."""
        others = self.run.item_by_id.keys() - {self.item.id}
        some: list[tuple[frozenset[str], int, int]] = []  # debts, what names them, what they owed
        for c in most:
            debts = frozenset(c.designation)
            if not debts or not debts <= others:
                continue
            own = booked[readings.key(c)]
            gone = sum(x.gone for x in booked.values() if x is not own and x.first < own.last)
            owed = (self._owed(self.run.item_by_id[d], own.first[0]) - gone for d in debts)
            beside = [x for x in some if x[0] & debts]
            some = [x for x in some if x not in beside]
            beside.append((debts, c.amount_minor, sum(max(x, 0) for x in owed)))
            some.append(
                (
                    debts.union(*(d for d, _amount, _owed in beside)),
                    sum(amount for _debts, amount, _owed in beside),
                    min(owed for _debts, _amount, owed in beside),
                )
            )
        return sum(min(amount, owed) for _debts, amount, owed in some)

    def _owed(self, debt: Item, made: date) -> int:
        """What another debt owed whoever paid it, at least, from the day a payment was `made` on:
        by the file's own figures (its opening and corrections, less every credit note and netting
        to come, its schedule's interest), but its capital not yet due and what fell due since, of a
        payment made before our start; never what accrues, which a payment lowers, nor what no
        payment pays (unclassified, where the policy holds it)."""
        run, day, owed, net = self.run, max(made, self.run.start), 0, 0
        for (item, component), deltas in run.future.items():
            if item != debt.id:
                continue
            some = sum(x for d, x in deltas if d <= day) + run._future_low(deltas, day)
            net += some
            if component == "principal":
                some -= run._not_yet_due(debt, made)
            elif component in ARREARS_INTEREST and made < run.start:
                lines = run.schedule_of.get(debt.id, ())
                some -= sum(x.interest_minor for x in lines if made < x.due_date < run.start)
            if _FAMILY[component] is not Family.UNCLASSIFIED:
                owed += max(some, 0)
        due = sum(p.amount_minor for p in run.points if p.item_id == debt.id and p.date <= made)
        set_off = [x for c in run.cash if c.kind == "netting" for x in c.lines]
        taken = sum(x.amount_minor for x in set_off if x.item_id == debt.id)
        return min(owed + due, net + due) - taken

    def _oldest(self, x: int, day: date, money: Sequence[CashResult]) -> tuple[int, date]:
        """What is unpaid on `day` of the notice's instalments, each payment of `money` paying what
        of them was due and unpaid when it was booked; a netting, only what it was set against.
        Then the last day one had more."""
        return self._paid_first(
            x,
            day,
            (
                (
                    r.date,
                    self._on(r, ("principal", *self.interest))
                    if r.kind == "netting"
                    else r.amount_minor
                    - sum(line.amount_minor for line in r.lines if line.item_id != self.item.id),
                )
                for r in money
            ),
        )

    def _paid_first(self, x: int, day: date, money: Iterable[tuple[date, int]]) -> tuple[int, date]:
        paid, spare = 0, date.min
        for on, amount in money:
            now = max(min(amount, self._unpaid(x, on) - paid), 0)
            paid, spare = paid + now, spare if now == amount else on
        return self._unpaid(x, day) - paid, spare

    def _unpaid(self, x: int, day: date) -> int:
        """The notice's instalments on `day` as if no payment or credit note had paid the loan."""
        if day not in self.claims:
            balances = self.run.arrears_balances(self.item.id, day)
            for r in self._in_place(day):
                for line in r.lines:
                    if line.item_id == self.item.id and line.component in balances:
                        balances[line.component] += line.amount_minor
            self.claims[day] = sum(self._claimed(balances, day))
        return self.claims[day] - min(x, self._booked(day))

    # -- both --------------------------------------------------------------------------------------

    def _made_before(self) -> list[CashResult]:
        """The money there when the notice was received, in the order it is booked."""
        return [r for r in self.run.cash if r.cash_id in self.there]

    def _in_place(self, day: date) -> list[CashResult]:
        """The money booked by `day` and not returned by it, in the order it is booked."""
        return [
            r
            for r in self.run.cash
            if r.date <= day and (r.returned_on is None or r.returned_on > day)
        ]

    def _on(self, r: CashResult, components: tuple[str, ...]) -> int:
        return sum(
            line.amount_minor
            for line in r.lines
            if line.item_id == self.item.id and line.component in components
        )

    def _booked(self, day: date) -> int:
        """The interest the non-engine entries book on the loan by `day` (the opening, a
        correction), none below nothing, that the instalments due after the receipt and before our
        start may hold: at most theirs."""
        booked = sum(
            d.amount_minor
            for d in self.run.facts.deltas
            if d.item_id == self.item.id and d.component in self.interest and d.date <= day
        )
        return min(self.before, max(booked, 0))

    def _claimed(self, balances: Mapping[str, int], day: date) -> tuple[int, int]:
        """The capital and the interest of `balances` on `day` that are the notice's: the capital
        due by the schedule (never the capital not yet due, whatever the acceleration) less that of
        the instalments due after the receipt, as far as it is unpaid (review round 7,
        new:before-start-opening-capital-paid-read-as-nothing-due), and the interest less what the
        reading posted for them; the interest of those due before our start, the seller's, is
        `x`."""
        after = self.run.capital_due(self.item.id, self.receipt, day)
        posted = sum(
            p.amount_minor
            for p in self.run.points
            if p.item_id == self.item.id
            and p.component in ARREARS_INTEREST
            and self.receipt < p.date <= day
        )
        due = max(balances["principal"] - self.run.capital_after(self.item.id, day), 0)
        return due - min(after, due), sum(balances[c] for c in self.interest) - posted


#: What is unpaid of each instalment, by its due date: its capital, its interest.
type _Unpaid = dict[date, tuple[int, int]]


@dataclass(frozen=True, slots=True)
class _Unread:
    """What the schedule recorded cannot say, and why (M3b-4 review round 1, UI-4): `not_recorded`
    (the table in force then is not the one recorded), `replaced` (the recorded table was replaced
    by one not recorded), `hors_calcul`, `servicing_end` or `outside_coverage` (`_stop`: nothing is
    computed from then);
    `before_start` and `incident_before_start` (a restart on or before our start, review rounds 5
    and 6) carry the due date of the first instalment (`_asks`) of the table in force before it, the
    earliest incident its walk can date (review round 7); `same_day` (review round 7) a replacement
    on the recorded table's first due date, recorded before its import, read both ways
    (`_Run._same_day`). Review
    round 8: `contract_before_start` (the contract's date the two years run from, the table recorded
    not known to be the contract's), `tape` (a replacement the tape alone reports, `since` its date
    and `kind` its kind, by the table's first due date: the table may be the one it put in place),
    and a reading cut before it reads an incident (`CUTS`, `since` the earliest day the first
    incident can fall on: the cut's day for a table replaced, else the next due date of the table
    still in force — never « none »)."""

    cause: str
    since: date | None = None
    kind: str | None = None


def _asks(x: ScheduleLine) -> bool:
    """Whether a line of a table is an instalment: a month it suspends, 0,00 due, is none."""
    return x.capital_minor + x.interest_minor > 0


@dataclass(frozen=True, slots=True)
class _Read:
    """A first unregularised incident read (C. conso R312-35): its due date, the day the arrears
    were read on and the window's floor (the restart it follows, or the replacement that put the
    table in place). `date.min` for a professional loan's that may be of the table before
    (`_first_incident`). `known`: `day` is read before that one, with what it knows: the
    payments taken back or allocated again since, the instalments due since (`_as_imputed`)."""

    incident: date
    day: date
    floor: date | None
    known: date | None = None


@dataclass(frozen=True, slots=True)
class _Acquired:
    """A forclusion whose two years from its incident ran out before a restart: its last day
    without interruption and, when a recorded court claim interrupted it (C. civ. 2241), that
    claim's date — then it may be acquired or not, as the instance runs, ended or is void (2242,
    2243: review round 2, LAW-2), which no event records."""

    read: _Read
    expiry: date
    claim: date | None = None


class _Run:
    def __init__(  # noqa: PLR0913, PLR0915, PLR0917 - the replay's inputs, from replay() only
        self,
        facts: Facts,
        packs: Sequence[Pack],
        book: RateBook,
        through: date,
        known_at: datetime | None,
        conventions: Conventions | None,
        working_day: Callable[[date], bool] | None,
        *,
        probe: bool = False,
        decided: Mapping[str, readings.Outcome] | None = None,
        watch: tuple[str, date] | None = None,
        orders: Mapping[str, debts.Order] | None = None,
        notices: NoticesRead | None = None,
    ) -> None:
        check_facts(facts)
        self.facts = facts
        self.notices = notices
        self.packs = packs
        self.book = book
        # a reading's replay (readings): its accelerations are `decided`, as the file counts them so
        # far, the one being decided never counted (review round 1, ENG-1, ENG-2)
        self.probe = probe
        self.decided: Mapping[str, readings.Outcome] = decided or {}
        # a reading's replay: a loan's balances on a day, before that day's payments (review round
        # 6: what a notice received that day claimed, `_Arrears`)
        self.watch = watch
        self.watched: dict[str, int] | None = None
        # a reading's replay: the debts each payment pays, one after the other (`debts`), and what
        # each found owed and paid of them
        self.orders: Mapping[str, debts.Order] = orders or {}
        self.shares: dict[str, _Shares] = {}
        self.ran = False  # whether interest ran
        # what the readings of one delay share, whatever the payments: the replay they are copied
        # from (`_probe`), and a schedule's sums (`capital_after`, `capital_due`)
        self.replays: dict[object, _Run] = {}
        self.capital: dict[tuple[str, date | None, date], int] = {}
        self.given_conventions = conventions
        self.through = through
        self.known_at = known_at
        self.working_day = working_day
        # a notice's delay ends on a working day (C. proc. civ. 642 by analogy; OQ-109): the
        # caller's calendar, else the engine's; the days read are in the inputs hash
        self.calendar_read: dict[date, bool] = {}
        self.pending_deciding: dict[str, set[str]] = {}
        self.items = sorted(facts.items, key=lambda i: i.id)
        self.item_by_id = {i.id: i for i in self.items}
        self.events = [e for e in live_events(facts.events) if e.date <= through]
        self.start = facts.servicing_start
        self.statuses: list[Status] = []
        self.notes: list[Note] = []
        self.lines: list[SegmentLine] = []
        self.points: list[PointLine] = []
        self.charges: list[ChargeLine] = []
        self.caps: list[CapitalisationLine] = []
        self.cash: list[CashResult] = []
        self.cur: dict[Key, int] = {}
        self.moves: dict[Key, dict[date, int]] = {}
        self.touched: set[str] = set()  # items moved on the day being processed
        self.future: dict[Key, list[tuple[date, int]]] = {}  # non-engine deltas, nettings, by date
        self.schedule_stops: dict[tuple[str, str], rules.Stops] = {}
        #: each loan whose recorded table was replaced by one not recorded, from that day (`_loans`)
        self.replaced: dict[str, date] = {}
        #: the loans whose table, due first on a replacement's day, is being read as the one
        #: that replacement put in place (review round 7, `_reading`: the forclusion is read both
        #: ways; the figures and the professional prescription, never: founder question 39)
        self.put_in_place: set[str] = set()
        self.opened: dict[str, dict[str, int]] = {}  # `_opened`
        self.interest: dict[tuple[str, date], dict[int, tuple[int, int]]] = {}  # `_interest_booked`
        #: the last day whose corrections the first unpaid instalment reads (`_as_imputed`)
        self.booked_by = date.max
        #: the debts a correction was booked on since our start: none, nothing of it is looked for
        self.corrected = {d.item_id for d in facts.deltas if d.date > facts.servicing_start}
        self.rater = Rater(
            book,
            known_at=known_at,
            contract_terms=facts.contract_terms,
            creditor_terms=facts.creditor_terms,
            owners=facts.owners,
        )
        earliest = min(
            [self.start, *(i.due_date for i in self.items if i.due_date)], default=self.start
        )
        chosen = rules.select_version(packs, facts, earliest, through)
        self.blocked = isinstance(chosen, rules.Blocked)
        self.pack = None if isinstance(chosen, rules.Blocked) else chosen
        if isinstance(chosen, rules.Blocked):
            self.statuses.append(Status("blocked", chosen.reason, since=self.start))
            self.conventions = conventions
            return
        self.content = chosen.content
        self.conventions = conventions or Conventions.from_json(self.content["conventions"])
        refused = self.content["conventions"].get("refuse_day_counts") or ()
        if self.conventions.year in refused:
            # e.g. the consumer packs (Cass. 1re civ. 19 juin 2013; design §7.5, §8.3)
            raise ValueError(f"the pack refuses the day count {self.conventions.year}")
        faults = rules.input_faults(self.content, facts, self.rater.input)
        if any(x.state == "blocked" for x in faults):
            # a required input missing or invalid blocks the file as a whole (M3b-1, MATH-LAW-2)
            for x in faults:
                if x.state == "blocked":
                    self._status("blocked", x.reason, x.item_id, None, self.start, x.path)
            self.blocked, self.pack = True, None
            return
        self.requires = rules.acceleration_requires(self.content)
        self.frozen = self._hors_calcul(faults)
        seller = term(facts.contract_terms, "contract_terms.seller_included") or ()
        self.seller_included: tuple[str, ...] = tuple(seller)
        self.claimed = rules.claims(
            facts.claim_policies, self.start, self.content.get("pre_cutoff"), self.seller_included
        )
        # coverage before the loans (EDC-2): an outside-coverage loan is never read, so its
        # acceleration, justified or not, never blocks the file
        self.item_frozen: dict[str, date] = self._coverage()
        stops = [d for d in (self.frozen, facts.servicing_end) if d is not None]
        self.stop_day: date | None = min(stops, default=None)
        self.end = min([through, *stops])
        self.schedule_of, self.accelerated, self.outcomes = self._loans()

    # -- helpers -----------------------------------------------------------------------------------

    def reading(self, cash: Sequence[CashEvent], orders: Mapping[str, debts.Order]) -> _Run:
        """This replay, not run yet, of other payments: what `__init__` read of the file is read
        once for the readings of a delay, no payment changes it."""
        run = copy(self)
        run.facts, run.orders = replace(self.facts, cash=tuple(cash)), orders
        run.statuses, run.notes = [*self.statuses], [*self.notes]
        run.lines, run.points, run.charges, run.caps, run.cash = [], [], [], [], []
        run.cur, run.moves, run.future, run.shares = {}, {}, {}, {}
        return run

    @cached_property
    def cash_by_id(self) -> dict[str, CashEvent]:
        """The file's payments, read by the limitation alone: no reading (`reading`) asks for it."""
        return {c.id: c for c in self.facts.cash}

    def _hors_calcul(self, faults: Sequence[rules.InputFault]) -> date | None:
        """The day the file is hors calcul from, if any: the pack's or the universal causes, or
        an input outside the pack's `allowed` values (M3b-1) from the servicing start; the
        earliest, the pack's causes first on a tie."""
        found = rules.hors_calcul(self.content, self.facts, self.events)
        causes = [found] if found else []
        causes += [(self.start, x.reason, x.path) for x in faults if x.state == "hors_calcul"]
        hc = min(causes, key=lambda c: c[0], default=None)
        if hc:
            self.statuses.append(Status("hors_calcul", hc[1], since=hc[0], detail=hc[2]))
        return hc[0] if hc else None

    def _delay_day(self, day: date) -> bool:
        working = (self.working_day or calendar.working_day)(day)
        self.calendar_read[day] = working
        return working

    def _loans(
        self,
    ) -> tuple[dict[str, list[ScheduleLine]], dict[str, date], dict[str, readings.Outcome]]:
        """Each loan's schedule, the date of its counted acceleration (design §2.2 #17, §8.6 step 1)
        and what was decided of its accelerations (M3b-3, brief B2): only the covered items are
        read (EDC-2); a file hors calcul from our start reads none (review round 1, ENG-5)."""
        schedule: dict[str, list[ScheduleLine]] = {}
        for line in self.facts.schedule:
            schedule.setdefault(line.item_id, []).append(line)
        for lines in schedule.values():
            lines.sort(key=lambda x: x.seq)
        self.schedule_of = schedule
        covered = [i for i in self.items if i.id not in self.item_frozen]
        self.loans = [i for i in covered if i.kind == "loan_principal" or i.id in schedule]
        self._replaced()
        computed = (
            self.frozen is None or self.frozen > self.start
        )  # hors calcul from our start: nothing missing
        if (
            computed
            and not self.probe
            and any(r.get("source") == "schedule" for r in self.content["streams"])
        ):
            why = dict(self.facts.schedule_missing)
            for i in self.loans:
                if i.id not in schedule:
                    # the capital not yet due cannot be told from the arrears: never a guess; the
                    # loader's reason says what to do (review round 1, UI-6)
                    self._status(
                        "blocked",
                        "schedule_missing",
                        i.id,
                        "contractual_interest",
                        detail=why.get(i.id, ""),
                    )
        outcomes = self._outcomes(covered, computed=computed)
        accelerated: dict[str, date] = {}
        for i in covered:
            out = outcomes[i.id]
            if out.state == readings.COUNTED and out.date is not None:
                accelerated[i.id] = out.date
            for code, day, detail in out.notes:
                self._note(code, i.id, None, day, detail)
        if self.requires is not None and not self.probe:
            self._pending_notes()
        return schedule, accelerated, outcomes

    def _outcomes(self, covered: Sequence[Item], *, computed: bool) -> dict[str, readings.Outcome]:
        if self.probe:
            return {
                i.id: self.decided.get(i.id, readings.Outcome(readings.NOT_STARTED))
                for i in covered
            }
        if not computed:
            return {i.id: readings.Outcome(readings.NOT_STARTED) for i in covered}
        if self.requires is None:
            return {i.id: self._plain(i) for i in covered}
        read = self.notices or NoticesRead()
        if read.outcomes is None:
            read.outcomes = self._decide(covered)
            read.deciding, read.calendar = self.pending_deciding, self.calendar_read
        self.pending_deciding, self.calendar_read = read.deciding, read.calendar
        return read.outcomes

    def _pending_notes(self) -> None:
        """Money pending is in no figure (brief B3): one note per money (review round 1, ENG-7),
        led by the loan whose undetermined acceleration it may change (UI-7); the card counts
        them, refused direct payments included."""
        for p in sorted(self.facts.pending, key=lambda p: (p.days(), p.id)):
            detail = f"{p.state}:{p.id}"
            items: list[str | None] = [*sorted(self.pending_deciding.get(p.id, ()))]
            for item_id in items or [None]:
                self._note("payment_pending", item_id, None, p.days()[0], detail)

    # -- a table replaced (on the stack; M3b-4 plan §5.1) ----------------------------------------

    def _replacements(self, item: Item) -> list[Event]:
        """The recorded facts that replace the loan's schedule, in date order (never the tape's:
        brief B8)."""
        return sorted(
            (
                e
                for e in self.events
                if e.kind in REPLACEMENTS and e.source != "tape" and rules.concerns(e, item.id)
            ),
            key=lambda e: (e.date, e.id),
        )

    def _window(self, item: Item) -> tuple[date | None, date | None]:
        """The days the loan's recorded table is in force: from the last replacement dated before
        its first due date (the one that put it in place), until the first dated on or after it (its
        own replacement, exclusive). One dated ON the first due date may have put the table in place
        or replaced it on its first day, and nothing recorded tells which (`import_schedule` names
        no agreement): read as replaced (claims less; `_same_day`), but in the forclusion's second
        reading (`_reading`), which reads it as put in place that day. One recorded since the table
        was imported (`Facts.since_import`) is never read as the one that put it in place, but as
        its replacement, whatever the first due date — unless older than the one that did —, until a
        table is imported after it (new:loan-rescheduled-again-before-the-recorded-table-s-first-
        instalment-still-computed-on-it). A table rebuilt from the contract's own terms
        (`ScheduleLine.rebuilt`) is the contract's: every replacement replaces it, whatever its day,
        and none put it in place."""
        lines = self.schedule_of.get(item.id, [])
        if not lines:
            return None, None
        events = self._replacements(item)
        if lines[0].rebuilt:
            return None, min((e.date for e in events), default=None)
        if item.id in self.put_in_place:
            first = lines[0].due_date
            return first, min((e.date for e in events if e.date > first), default=None)
        own = [
            e
            for e in events
            if e.date < lines[0].due_date and (item.id, e.id) not in self.facts.since_import
        ]
        put = max((e.date for e in own), default=None)
        after = (e.date for e in events if e not in own and (put is None or e.date >= put))
        return put, min(after, default=None)

    def _same_day(self, item: Item) -> bool:
        """Whether the replacement that ends the recorded table's window is dated on its first due
        date, none of that day recorded since the table was imported: the table may be the one it
        put in place, or the one it replaced on its first day."""
        lines, hi = self.schedule_of[item.id], self._window(item)[1]
        return (
            not lines[0].rebuilt
            and hi == lines[0].due_date
            and not any(
                e.date == hi and (item.id, e.id) in self.facts.since_import
                for e in self._replacements(item)
            )
        )

    def _table_since(self, item: Item) -> list[date]:
        """The days the recorded table may have been put in place by a replacement, in order: what
        was unpaid until then, no table read here says. The one that ends its window too, dated on
        or before its first due date: the table may be its own — on its first day, or imported
        before the fact was recorded."""
        lines = self.schedule_of.get(item.id)
        if not lines:
            return []
        put, hi = self._window(item)
        own = hi if hi is not None and not lines[0].rebuilt and hi <= lines[0].due_date else None
        return [d for d in (put, own) if d is not None]

    def _put_by(self, item: Item, since: date) -> str:
        """That day, and what may have put the table in place on it when it is no rescheduling: a
        consumer loan's surendettement plan or measures (of two facts of one day, the first by its
        id)."""
        by = next(e.kind for e in self._replacements(item) if e.date == since)
        return since.isoformat() + ("" if by == "rescheduling" else f":{by}")

    def _before_table(self, item: Item, receipt: date) -> str | None:
        """Why a notice received by that day is not read (new:notice-before-a-rescheduling-read-on-
        its-table-said-nothing-due): the instalments it claimed were another table's. On the day
        itself nothing recorded tells which came first."""
        since = next((d for d in self._table_since(item) if receipt <= d), None)
        if since is None:
            return None
        return f"notice_before_table:{receipt.isoformat()}:{since.isoformat()}"

    def _replaced(self) -> None:
        """A loan's recorded table replaced by a recorded rescheduling whose own table is not
        recorded is never read past it (M3b-4 review rounds 5 to 8, here on the stack,
        new:professional-file-rescheduled-without-its-table-claimed-on-the-contract-s): from that
        day nothing more is computed of the loan — its schedule's interest, its late or legal
        interest, its charges, its capitalisation, its accelerations — but the imputation of the
        payments on what was due the day before, the capital not yet due then staying held
        (`_not_yet_due`); and the file is provisional, the reason naming the rescheduling (claims
        less; the table imported, the figures follow it). Nothing is said where nothing is computed
        from that day anyway (hors calcul, our servicing ended). One of the table's first due date
        recorded before its import (`_same_day`) has a reason of its own, naming the date conflict,
        never « not imported »."""
        for i in self.loans:
            _lo, hi = self._window(i)
            if hi is None:
                continue
            if self.stop_day is not None and max(hi, self.start) >= self.stop_day:
                continue  # nothing computed from then anyway
            self.replaced[i.id] = hi
            kind = next(e.kind for e in self._replacements(i) if e.date == hi)
            if self._same_day(i):  # each reason written whole (test_card_wiring)
                self._status("provisional", "schedule_same_day_replacement", i.id, None, hi, kind)
            else:
                self._status("provisional", "schedule_replaced", i.id, None, hi, kind)

    def _delay_note(self, item: Item, acc: Event) -> tuple[tuple[str, Day | None, str], ...]:
        """M3b-4 (Cass. 1re civ. 29 mai 2024; OQ-61): an acceleration the run counts, for a consumer
        regime, carries its notice's delay — the engine never judges it reasonable. Never where
        nothing is computed from it (hors calcul or after the servicing end by then, an item outside
        coverage) nor in a reading's own replay, which decides none. The notice read is the counted
        acceleration's own, never that of another one of its day not counted (review round 1,
        UI-1)."""
        assert self.requires is not None  # noqa: S101 - only for a pack that reads a notice
        if self.facts.legal_regime not in DELAY_NOT_ASSESSED_REGIMES or self._until(
            item, max(acc.date, self.start)
        ):
            return ()
        notice = next(e for e in self.events if e.id == acc.details.get("notice_event_id"))
        days = int(notice.details[self.requires["with"]])
        return (("notice_delay_not_assessed", acc.date, str(days)),)

    # -- the acceleration (M3b-3, brief B2; plan docs/design/m3b-3-plan.md §5.2) -----------------

    def _plain(self, item: Item) -> readings.Outcome:
        """A pack whose acceleration reads no notice (the M3a-2 fixtures): the first effective
        one, as before."""
        recorded = rules.of_kind(self.events, "acceleration", item.id)
        if not recorded:
            return readings.Outcome(readings.NOT_STARTED)
        acc = rules.acceleration(self.events, None, item.id)
        if isinstance(acc, Event):
            return readings.Outcome(readings.COUNTED, acc.date)
        if acc.reason == "acceleration_missing":
            return readings.Outcome(readings.MISSING)
        return readings.Outcome(readings.NOT_JUSTIFIED)

    def _decide(self, covered: Sequence[Item]) -> dict[str, readings.Outcome]:
        """Whether each loan's recorded accelerations count: the first whose notice justifies it
        and every reading of its delay leaves the arrears unpaid. Every loan's accelerations are
        decided in date order (review round 1, ENG-1), so a reading counts another loan's
        acceleration only as the file counts it; one the file decides on its own notice supersedes
        the loan's earlier ones (review round 2; round 3: those dated strictly before it, and in a
        reading as in the file); one neither decided nor superseded — ours not justified, or known
        from the tape only — says why, by its date (ENG-8). A tape acceleration dated the day of one
        of ours is that one, recorded with its document (review round 3); one superseded is said,
        « à vérifier » (OQ-106). A loan's accelerations of one day are all read, whatever their ids,
        and decided together (review round 4, `_decide_day`)."""
        assert self.requires is not None  # noqa: S101 - only for a pack that reads a notice
        loans = {i.id: _Loan() for i in covered}
        order: list[tuple[date, str, str, Item, Event, str | None]] = []
        for i in covered:
            st = loans[i.id]
            # hors calcul by then: not read; nor when its table was replaced by one not recorded by
            # then: nothing is computed from it, its readings would read the replaced table's
            # arrears
            replaced = self.replaced.get(i.id, date.max)
            recorded = [
                e
                for e in rules.of_kind(self.events, "acceleration", i.id)
                if (self.frozen is None or e.date < self.frozen)
                and max(e.date, self.start) < replaced
            ]
            # one dated before a replacement put the recorded table in place, ours or the tape's: it
            # ended the table before, whichever way it goes, never the one agreed since (or decided:
            # a consumer loan's surendettement plan or measures, named)
            put = self._table_since(i)
            before = [(e, next((d for d in put if e.date < d), None)) for e in recorded]
            st.matched += tuple(e.id for e, since in before if since)
            st.notes += tuple(
                ("acceleration_before_table", e.date, self._put_by(i, since))
                for e, since in before
                if since
            )
            recorded = [e for e, since in before if since is None]
            st.recorded = sorted((e.date, e.id) for e in recorded)
            ours = {e.date for e in recorded if e.source != "tape"}
            for e in recorded:
                if e.source == "tape" and e.date in ours:
                    st.matched += (e.id,)  # ours of its day is it, with its document (round 3)
                elif e.source == "tape":
                    st.tape[e.id] = e.date
                    st.open.append(((e.date, e.id), readings.MISSING, ""))
                else:
                    # each cause known before any reading: supersession reads them (round 3)
                    why = rules.acceleration_cause(
                        e, self.events, self.requires, i.id, self._delay_day
                    )
                    if why is None:
                        notice = next(
                            x for x in self.events if x.id == e.details.get("notice_event_id")
                        )
                        receipt = rules.received_on(notice)
                        assert receipt is not None  # noqa: S101 - acceleration_cause
                        why = self._before_table(i, receipt)
                    if why is None:
                        st.justified.append((e.date, e.id))
                    order.append((e.date, i.id, e.id, i, e, why))
        days: dict[tuple[date, str], list[tuple[Item, Event, str | None]]] = {}
        for day, iid, _eid, item, acc, why in sorted(order, key=lambda x: x[:3]):
            days.setdefault((day, iid), []).append((item, acc, why))
        for (day, iid), group in days.items():
            st = loans[iid]
            if st.final is not None:
                continue  # decided: its later days are not read
            read: list[tuple[str, readings.Outcome, Collection[str]]] = []
            for item, acc, why in group:
                st.notes += self._extended(acc, why, iid)
                if why is not None:
                    st.open.append(((acc.date, acc.id), readings.NOT_JUSTIFIED, why))
                    continue
                out, deciding = self._readings(item, acc, loans)
                st.notes += out.notes
                st.decided = (acc.date, acc.id)
                read.append((acc.id, out, deciding))
            self._decide_day(st, day, group[0][0], read)
        return {i.id: loans[i.id].outcome() for i in covered}

    def _decide_day(
        self,
        st: _Loan,
        day: date,
        item: Item,
        read: Sequence[tuple[str, readings.Outcome, Collection[str]]],
    ) -> None:
        """One day's accelerations of a loan read on their notices — every one, whatever their ids
        (review round 4; on 7f61f42 the first final one by id stopped the others): counted when one
        counts — its readings read every other notice of the loan whose delay ran past its own
        notice's (review round 5, `rules.expired_notices`), each left without effect, so another's
        notice, whose delay ended no later, is no reason not to count it; else undetermined when
        one is, each said with what decides it, the money pending by the last day its readings read
        able to change it; else each is regularised and said (by its own notice, or by another
        complied with: round 5). One regularised beside a counted or undetermined one is not said:
        « le prêt continue selon son tableau » would be false."""
        counted = {i: o for i, o, _w in read if o.state == readings.COUNTED}
        undetermined = [(o, waits) for _i, o, waits in read if o.state == readings.UNDETERMINED]
        if counted:
            st.final, st.at = next(iter(counted.values())), day
            for acc in self.events:  # each one counted, whatever its id: its own notice's delay
                st.notes += self._delay_note(item, acc) if acc.id in counted else ()
            return
        if undetermined:
            details = sorted({o.detail for o, _w in undetermined})
            first = next(o for o, _w in undetermined if o.detail == details[0])
            also = tuple((readings.UNDETERMINED, day, d) for d in details[1:])
            st.final, st.at = replace(first, also=also), day
            for _o, waits in undetermined:
                for p in waits:  # it may change this acceleration (UI-7)
                    self.pending_deciding.setdefault(p, set()).add(item.id)
            return
        for acc_id, out, _w in read:
            st.regularised.append(acc_id)
            if out.nothing_due:  # never « réglé »: no instalment was unpaid (review round 6)
                code = "other_notice_nothing_due" if out.other else "acceleration_nothing_due"
            else:
                code = "other_notice_regularised" if out.other else "acceleration_regularised"
            st.notes += ((code, out.date, out.detail),)
            st.last = out

    def _extended(
        self, acc: Event, why: str | None, acc_item: str
    ) -> tuple[tuple[str, Day | None, str], ...]:
        """A note per notice whose delay this acceleration's cause read extended to the next
        working day (C. proc. civ. 642 by analogy; OQ-109): its own, or the other one whose delay
        defeats it (review round 5: received before it too). The other notices its readings read
        are said by `_readings`."""
        assert self.requires is not None  # noqa: S101 - only for a pack that reads a notice
        named = acc.details.get("notice_event_id")
        notices = [e for e in self.events if e.id == named and e.kind == "formal_notice"]
        if why is not None and why.split(":")[0] in {"later_notice", "earlier_notice"}:
            # the notice the cause read (rules.running_notice), never another loan's received the
            # same day (review round 2)
            other = rules.running_notice(
                acc, notices[0], self.events, self.requires, acc_item, self._delay_day
            )
            notices = [] if other is None else [other]
        elif why is not None and not why.startswith("delay_not_expired:"):
            return ()
        return tuple(x for n in notices for x in self._extension(n))

    def _extension(self, notice: Event) -> tuple[tuple[str, Day | None, str], ...]:
        """`notice_delay_extended` for a notice whose delay was read extended past a closed day."""
        assert self.requires is not None  # noqa: S101 - only for a pack that reads a notice
        moved = rules.delay_extension(notice, self.requires, self._delay_day)
        receipt = rules.received_on(notice)
        if moved is None or receipt is None:
            return ()
        return (
            ("notice_delay_extended", moved[1], f"{receipt.isoformat()}:{moved[0].isoformat()}"),
        )

    def _readings(
        self, item: Item, acc: Event, loans: Mapping[str, _Loan]
    ) -> tuple[readings.Outcome, Collection[str]]:
        """Every reading of the notice's delay, each replayed from the file's own dates, and the
        money pending it reads: it may change an undetermined outcome (UI-7) — none when no reading
        is made (no schedule, or another loan's acceleration undetermined).

        Review round 5 (new:other-notice-delay-default-claims-more): counted on its own notice, the
        acceleration still reads each other notice of the loan whose delay ran past that notice's
        and ended before it (`rules.expired_notices`, in order), within its probe budget: one
        complied with in every reading makes it not counted (the conservative default, OQ-106:
        regularised by that notice, `Outcome.other`); else one whose readings differ, or that a
        bound or the budget leaves unread, makes it undetermined (its tokens and
        `other_notice:<received>:<last day>`); else it counts. On 045af94 none was read."""
        assert self.requires is not None  # noqa: S101 - only for a pack that reads a notice
        notice = next(e for e in self.events if e.id == acc.details.get("notice_event_id"))
        receipt = rules.received_on(notice)
        last = rules.delay_last_day(notice, self.requires, self._delay_day)
        assert receipt is not None and last is not None  # noqa: S101 - acceleration_cause
        if item.id not in self.schedule_of:
            return readings.Outcome(readings.UNDETERMINED, detail="schedule_missing"), ()
        unreceived = rules.unreceived_notice(notice, self.events, self.requires, item.id)
        if unreceived is not None:
            # read both ways whatever this notice's readings give (review round 6, founder
            # question 33): undetermined until its receipt is recorded, no money pending changes it
            sent = rules.sent_on(unreceived).isoformat()
            return (
                readings.Outcome(readings.UNDETERMINED, detail=f"other_notice_no_receipt:{sent}"),
                (),
            )
        own, waits, spent = self._read_delay(item, acc.date, loans, receipt, last, 0)
        if own.state != readings.COUNTED:
            return own, waits
        notes = list(own.notes)
        first: tuple[readings.Outcome, Collection[str]] | None = None
        others = rules.expired_notices(
            acc, notice, self.events, self.requires, item.id, self._delay_day
        )
        for other in others:
            got = rules.received_on(other)
            end = rules.delay_last_day(other, self.requires, self._delay_day)
            assert got is not None and end is not None  # noqa: S101 - expired_notices
            notes += [n for n in self._extension(other) if n not in notes]
            unread = self._before_table(item, got)
            if unread is not None:
                # the instalments it claimed were another table's: whether it was complied with, our
                # records do not say (OQ-106: undetermined)
                detail = f"{unread},{readings.other_notice(got, end)}"
                first = first or (readings.Outcome(readings.UNDETERMINED, detail=detail), ())
                continue
            out, theirs, used = self._read_delay(item, acc.date, loans, got, end, spent)
            spent += used
            notes += [n for n in out.notes if n not in notes]
            if out.state == readings.REGULARISED:
                # complied with in every reading — or nothing unpaid at its receipt in every one
                # (review round 6) —: not counted, whatever the others (OQ-106)
                detail = f"{got.isoformat()}:{receipt.isoformat()}"
                if out.nothing_due:
                    detail += f":{max(got, self.start).isoformat()}"
                found = readings.Outcome(
                    readings.REGULARISED,
                    end,
                    detail,
                    notes=tuple(notes),
                    other=True,
                    nothing_due=out.nothing_due,
                )
                return found, theirs
            if out.state == readings.UNDETERMINED and first is None:
                detail = f"{out.detail},{readings.other_notice(got, end)}"
                first = (readings.Outcome(readings.UNDETERMINED, detail=detail), theirs)
        if first is not None:
            return replace(first[0], notes=tuple(notes)), first[1]
        return replace(own, notes=tuple(notes)), waits

    def _read_delay(  # noqa: PLR0913, PLR0917 - the loan, its acceleration, a notice's delay
        self,
        item: Item,
        day: date,
        loans: Mapping[str, _Loan],
        receipt: date,
        last: date,
        spent: int,
    ) -> tuple[readings.Outcome, Collection[str], int]:
        """The readings of one notice's delay (received `receipt`, last day `last`) for the
        acceleration of `day`, and the probe replays it planned: counted (unpaid in every
        reading), regularised (paid in every one), else undetermined with what decides — a bound
        or, past the acceleration's budget with the `spent` replays of its other readings, no
        reading at all (claims less)."""
        at = max(last, self.start)
        decided = self._so_far(loans, item, day, at)
        if decided is None:
            return (
                readings.Outcome(readings.UNDETERMINED, detail="several_loans_undetermined"),
                (),
                0,
            )
        # each payment at its own date, never as paid on our start (review round 10)
        cash = readings.own_dates(self.facts.cash, self.start)
        notes: list[tuple[str, date | None, str]] = []
        for entries in readings.by_payment(cash).values():
            days = readings.moved(entries, last)
            if days:
                shown = ",".join(d.isoformat() for d in days)
                notes.append(("payment_moved", min(c.days()[0] for c in entries), shown))
        found = readings.uncertain(
            cash,
            self.facts.pending,
            last,
            several_loans=len(self.loans) > 1,
            several_debts=len(self.items) > 1,
            start=self.start,
            receipt=receipt if last >= self.start else None,
        )
        waits = {p.id for p in self.facts.pending} & {u.payment for u in found}
        if len(self.loans) > 1 and (waits or any(u.taken for u in found)):
            # which loan it paid is never guessed (founder questions 14, 24)
            taken = any(u.taken for u in found)
            why = "several_loans_taken_back" if taken else "several_loans_pending"
            return (
                readings.Outcome(readings.UNDETERMINED, detail=why, notes=tuple(notes)),
                waits,
                0,
            )
        out, made = self._at_ends(cash, found, item, day, receipt, last, decided, spent)
        return replace(out, notes=tuple(notes)), waits, made

    def _at_ends(  # noqa: PLR0913, PLR0917 - as `_read_delay`, its money and what is uncertain
        self,
        cash: Sequence[CashEvent],
        found: Sequence[readings.Uncertain],
        item: Item,
        day: date,
        receipt: date,
        last: date,
        decided: Mapping[str, readings.Outcome],
        spent: int,
    ) -> tuple[readings.Outcome, int]:
        """The outcome the two ends give (`readings.at_ends`), the payments with two dates by the
        delay's last day read at the other too where `_apart` says, and the probe replays made."""
        plan, dated = readings.at_ends(cash, found), {u.payment for u in found if u.dated}
        done: dict[object, _Made] = {}
        results, asked = self._probes(plan, item, receipt, last, decided, spent, done)
        out = None
        ways: Sequence[tuple[list[frozenset[readings.Dates]], frozenset[str]]] = ()
        both = readings.twice_dated(plan[0], found, last)
        combined = partial(
            self._combined,
            may=frozenset[str]().union(*(u.may for u in found)),
            # between two ends not all is read: other amounts, some payments at their later date
            together=any(not u.dated or u.may for u in found),
            early=any(
                low < x.due_date <= high
                for _payment, low, high in both
                for x in self.schedule_of[item.id]
            ),
            cash=cash,
            day=day,
            receipt=receipt,
            last=last,
        )
        tokens = [u.token for u in found]
        if results is not None:
            out = combined(results, tokens)
            ways = self._apart(plan, both, found, results, item, receipt, last, out)
        for groups, states in ways:
            out = None
            if not groups and results is not None:  # the two ends say it, not all that is between
                grouped = bool(both) and (len(found) > 1 or not dated)
                out = combined(results, tokens, grouped=grouped)
                break
            if 2 ** len(groups) > readings.PROBE_BUDGET:
                asked = max(asked, 2 ** len(groups) * len(plan))
                continue
            turns = [
                [x for g, group in enumerate(groups) if t >> g & 1 for x in group]
                for t in range(2 ** len(groups))
            ]
            paid = readings.turned(plan, found, turns)
            again, n = self._probes(paid, item, receipt, last, decided, spent, done)
            asked = max(asked, n)
            if again is None:
                continue
            k = len(plan)
            gives = [[_outcomes(r) for r in again[t : t + k]] for t in range(0, len(again), k)]
            deciding = {
                x
                for t, one in enumerate(gives)
                for g, group in enumerate(groups)
                for x in group
                if one != gives[t & ~(1 << g)]
            }
            names = [
                f"payment_date:{c.booking}:{c.value}"
                for x, (c, *_) in both.items()
                if x in deciding and x[0] not in {u.payment for u in found}
            ]
            grouped = {x for g in groups if len(g) == 1 for x in g} != both.keys()
            read = combined(again, [*tokens, *names], grouped=grouped)
            if read.state in states:
                out = read
                break
        if out is None:
            # beyond this acceleration's probe budget (review round 1, PERF-1; round 2: each
            # acceleration's, never spent by another's readings; round 5: its other notices'
            # readings included): not counted, claims less
            out = readings.Outcome(
                readings.UNDETERMINED, detail=f"readings_beyond_budget:{spent + asked}"
            )
        return out, sum(len(reads) for reads, _orders in done.values())

    def _combined(  # noqa: PLR0913 - the readings, their inputs and the days they name
        self,
        results: Sequence[Sequence[_Reading]],
        named: Sequence[str],
        *,
        may: frozenset[str],
        cash: Sequence[CashEvent],
        day: date,
        receipt: date,
        last: date,
        together: bool,
        early: bool,
        grouped: bool = False,
    ) -> readings.Outcome:
        """The outcome every reading gives (`readings.combine`); `together`: payments were read at
        their two ends together only; `grouped`: not each one dated twice was on its own; `early`:
        the notice's instalment that one of these may have paid by its later date was not due at the
        other."""
        # the day a reading finding nothing due read the arrears: its receipt, or our start when
        # received before it — a delay ended before our start leaves the receipt (review round 7)
        seen = max(receipt, self.start) if last >= self.start else receipt
        several = any(r.ways != orders[0].ways for orders in results for r in orders)
        # only ends of the divisions, or of the payments, are read
        divided = any(len(orders) > 1 for orders in results)
        came = {
            d
            for days in (
                *((c.date, *c.days()) for c in cash),
                *((p.not_before or p.booking, *p.days()) for p in self.facts.pending),
                # a refund come back unpaid is there from that day (`readings._Money.came`)
                *([back for _out, back, _x in c.away] for c in cash),
                *([back for _out, back, _x in p.away] for p in self.facts.pending),
            )
            for d in days
            if d <= last
        }
        # money that left again may have been there or not while others came, whatever these paid
        left = any(c.returned_on and c.date < c.returned_on <= last for c in cash)
        between = {readings.UNPAID} if grouped or (together and left) else set[str]()
        if (divided or together or grouped) and any(d >= receipt for d in came):
            between.add(readings.PAID)
        if grouped and early:
            between.add(readings.NOTHING_DUE)
        found = [way for orders in results for read in orders for way in _by_way(read)]
        # « nothing due »: said only where a reading may be right to find it
        owed = readings.NOTHING_DUE in {*may, *between}.union(*found) and not self._none_due(
            results[0][0].arrears, cash, receipt, last, seen
        )
        may = may - {readings.NOTHING_DUE} if owed else may
        out = readings.combine(
            found,
            named,
            day,
            last,
            receipt,
            seen,
            may=may,
            imputation=any(r.ways[0] != r.ways[1] for orders in results for r in orders),
            several_debts=several,
            between=between,
            owed=owed,
        )
        if out.state == readings.REGULARISED:
            # nothing due: the day the arrears were read too, its receipt or our start (round 6)
            shown = f":{max(receipt, self.start).isoformat()}" if out.nothing_due else ""
            out = replace(out, detail=receipt.isoformat() + shown)
        return out

    def _none_due(
        self,
        arrears: Sequence[_Arrears],
        cash: Sequence[CashEvent],
        receipt: date,
        last: date,
        seen: date,
    ) -> bool:
        """Whether the notice may have found nothing due, its instalments paid when it was received
        and still on the delay's last day (else they were unpaid): the most money there on each day,
        each payment of one date for both. A reading may put the whole of a payment on a day only
        part of it came. A delay ended before our start is left to its receipt: the seller's undated
        payments decide its last day (`readings.UNKNOWN`)."""
        ends = ((receipt, receipt - ONE_DAY, seen), (last, last, last))
        return any(
            all(
                any(
                    x.may_be_paid(
                        read,
                        readings.most_there(paid, waits, on, by),
                        readings.booked_by(paid, waits, on, by),
                    )
                    for x in arrears
                )
                for on, by, read in ends
            )
            for paid, waits in readings.on_one_day(cash, self.facts.pending, receipt)
        )

    def _apart(  # noqa: PLR0913, PLR0917 - as `_combined`, the loan and the outcome so far
        self,
        plan: Sequence[Sequence[CashEvent]],
        both: Mapping[readings.Dates, Sequence[CashEvent]],
        inputs: Sequence[readings.Uncertain],
        results: Sequence[Sequence[_Reading]],
        item: Item,
        receipt: date,
        last: date,
        out: readings.Outcome,
    ) -> list[tuple[list[frozenset[readings.Dates]], frozenset[str]]]:
        """Of the bank payments with two dates by the delay's last day (`both`), those that may pay
        the notice's instalments more or less with the one read (review round 11,
        new:bank-dates-around-an-instalment-due-day-read-at-the-earlier-once-allocated), as groups
        read at the other date together, and what reading them says: something falls between the two
        — an instalment, another debt's day, money that may pay other debts or that the bank took
        back, a credit —, each on its own; or a day of the interest that runs, those together (the
        later they came, the less they paid). Where the budget does not hold that, for a file of one
        debt, two groups: those that pay it the more the later they came — an instalment fell due
        since, or money the bank took back left its place — and those that pay it the less. All else
        is between, but for a day of the interest that runs: then only what is unpaid is said.
        Payments whose ends are their two dates are read at both already: apart, only where
        something else falls between, or to say what decides when nothing else is uncertain. Two
        ends that differ say so themselves: no group."""
        claims = [x.due_date for x in self.schedule_of[item.id] if x.due_date <= receipt]
        others = [
            x.due_date for x in self.facts.schedule if x.item_id != item.id or x.due_date > receipt
        ]
        cash = {c.id: c for end in plan for c in end if c.returned_on != c.date}.values()
        returns = [c.returned_on for c in cash if c.returned_on is not None]
        entries = [
            *(i.due_date for i in self.items if i.due_date is not None),
            *(d.date for d in self.facts.deltas if d.date > self.start),
            *(e.date for e in self.events if e.kind == "acceleration"),
        ]
        several = len(self.items) > 1

        def pays(c: CashEvent) -> frozenset[str] | None:
            """The debts it names, or that no other money pays as it does."""
            if c.returned_on is not None or c.kind == "netting":
                return None
            return frozenset(c.designation if several else ())

        read = {u.payment: u.days for u in inputs if u.days}
        money = [(c.id, read.get(readings.key(c), c.days()), pays(c)) for c in cash]
        spare = max(r.spare for orders in results for r in orders)
        ran = any(r.ran for orders in results for r in orders)

        def due(payment: readings.Dates, days: Iterable[date]) -> bool:
            """One of `days` falls between its two dates, by the delay's last day."""
            _name, low, high = payment
            return any(low < d <= min(high, last) for d in days)

        def beside(payment: readings.Dates) -> bool:
            """Money that does not pay as it does came between them."""
            _name, low, high = payment
            ids, named = {c.id for c in both[payment]}, {pays(c) for c in both[payment]}
            return any(
                low <= d <= min(high, last)
                for other, days, theirs in money
                if other not in ids and (None in named or {theirs} != named)
                for d in days
            )

        def moves(payment: readings.Dates) -> bool:
            return due(payment, (*others, *returns, *entries)) or beside(payment)

        dated = {u.payment for u in inputs if u.dated}
        # one payment dated later may leave its place to the money that found none, or take that of
        # the payments after it: from then on, each may find nothing to pay at its earlier date
        own = [x for x in both if x[0] not in dated]
        freed = any(moves(x) or (due(x, claims) and x[1] <= spare) for x in own)
        alone = [x for x in own if moves(x) or (freed and due(x, claims))]
        rest = frozenset(x for x in own if x not in alone)
        # an instalment due between the dates around the receipt: more for the delay, less for what
        # the notice found
        alone += [x for x in both if x[0] in dated and (moves(x) or due(x, claims))]
        paid = out.state == readings.REGULARISED
        each = [frozenset({x}) for x in alone]
        if rest and ran and paid:
            each.append(rest)
        said = frozenset({readings.COUNTED, readings.UNDETERMINED})
        ways = [(each, said | {readings.REGULARISED})] if each else []
        if each and not several:
            nettings = [c.days()[0] for c in cash if c.kind == "netting"]
            plain = [
                x
                for x in alone
                if x[0] not in dated
                and sum(y[0] == x[0] for y in alone) == 1  # each of three dates is read
                and all(c.returned_on is None for c in both[x])
                and not due(x, entries)
                and not any(x[1] <= d <= x[2] for d in nettings)
            ]
            more = frozenset(x for x in plain if not beside(x))
            less = frozenset(x for x in plain if not due(x, (*claims, *others, *returns)))
            groups = [frozenset({x}) for x in alone if x not in more and x not in less]
            groups += [g for g in (more, less if paid else frozenset()) if g]
            ways.append((groups, said if ran else said | {readings.REGULARISED}))
        if inputs and out.state == readings.UNDETERMINED:
            if len(dated) == len(inputs) > 1:
                singles = [frozenset({x}) for x in both if x[0] in dated and x not in alone]
                ways.insert(0, ([*each, *singles], said))
            if not each:
                ways.append(([], said))
        return ways

    def _so_far(
        self, loans: Mapping[str, _Loan], item: Item, day: date, at: date
    ) -> dict[str, readings.Outcome] | None:
        """The accelerations a reading of `item`'s delay counts (review round 1, ENG-1): another
        loan's counted one dated before `day` and by the reading's end `at`, as the file counts it;
        never `item`'s own; None when another loan's acceleration in that window is undetermined
        (which way it goes would decide this one: claims less). Another loan's regularised ones and
        those the file supersedes end nothing — the superseded known from the facts and `day`,
        whatever the order in which the readings decide (review round 3), never past a final one
        (round 4: `_Loan.superseded_in_reading`); its others end its schedule, as in the file."""
        out: dict[str, readings.Outcome] = {item.id: readings.Outcome(readings.READING)}
        for other, st in loans.items():
            if other == item.id:
                continue
            if st.final is not None and st.at is not None and st.at < day and st.at <= at:
                if st.final.state == readings.UNDETERMINED:
                    return None
                out[other] = st.final
                continue
            out[other] = readings.Outcome(
                readings.NOT_JUSTIFIED,
                regularised=tuple(st.regularised),
                superseded=st.superseded_in_reading(day),
            )
        return out

    def _probes(  # noqa: PLR0913, PLR0917 - as `_read_delay`, its readings' cash
        self,
        plan: Sequence[Sequence[CashEvent]],
        item: Item,
        receipt: date,
        last: date,
        decided: Mapping[str, readings.Outcome],
        spent: int,
        done: dict[object, _Made],
    ) -> tuple[list[list[_Reading]] | None, int]:
        """Each reading of `plan` replayed in every division of its payments among the debts that
        may change it (`debts`), within the acceleration's budget — else None —, and the replays
        the delay takes with it (at least): one of the same money as a reading `done` is that one,
        whatever the order it is listed in (`_booked_order`).
        Every planned reading is read, so the card names each outcome and what decides it (review
        round 7), an `unknown` one before them or not (round 9: an imputation only another reading
        gives). Another division is read only where the first leaves a payment short of the debts it
        could pay: elsewhere every one pays the same."""
        budget = readings.PROBE_BUDGET - spent
        # an id and its date say the rest: what is read at the most has an id of its own
        names = [frozenset((c.id, c.date) for c in cash if c.date <= last) for cash in plan]
        reads = dict(zip(names, plan, strict=True))
        new = [x for x in reads if x not in done]
        n = sum(len(made) for made, _orders in done.values()) + len(new)
        if n > budget:
            return None, n
        for x in new:
            file = self._payments(reads[x], item, receipt, last)
            r = self._probe(reads[x], item, receipt, last, decided, debts.first(item.id, file))
            # none for a payment no replay booked: nothing to share
            found = [
                replace(p, **r.shares[p.id]._asdict()) if p.id in r.shares else p for p in file
            ]
            done[x] = [r], debts.Debts(item.id, found).ends()
        for x in reads:
            made, orders = done[x]
            if orders is None:  # more than the budget, not counted
                return None, budget + 1
            n += len(orders) + 1 - len(made)
        if n > budget:
            return None, n
        for x, cash in reads.items():
            made, orders = done[x]
            made += [
                self._probe(cash, item, receipt, last, decided, order)
                for order in (orders or ())[len(made) - 1 :]
            ]
        return [done[x][0] for x in names], n

    def _booked_order(self, cash: Sequence[CashEvent], *, probe: bool = False) -> list[CashEvent]:
        """`cash` as the replay books it: by day, on our start what came before it, as posted — in a
        reading, in the order of its own dates (review round 10); under a pack whose prescription
        or forclusion reads the first unpaid instalment (`_first_incident`, `_walk`), in the file's
        own figures too, in the order of the days each was credited (its booking date): an older
        payment pays the older debt whatever was posted first. No value date orders the file's
        figures (`value_dates.choose` compares its two dates). The allocations of a payment held at
        once and returned that very day come side by side, where the last one does: they pay what
        the payment would whole, whatever was posted between them."""
        read = probe or self.probe  # a reading's cash is dated on its own dates
        credited = any(
            "first_unregularised_incident_computed" in x["from"]
            for x in self.content.get("limitation", ())
        )

        def posted(c: CashEvent) -> tuple[date, date, str, str]:
            day = max(c.date, self.start)
            own = c.date if read else (c.booking or c.date) if credited else day
            return day, own if day == self.start else day, c.order, c.id

        place = {c.id: posted(c) for c in cash}
        back = [
            c
            for c in cash
            if c.returned_on is not None and c.returned_on <= max(c.date, self.start)
        ]
        for entries in readings.by_payment(back).values():
            for held in readings.spells(entries):
                place.update(dict.fromkeys((c.id for c in held), posted(held[-1])))
        return sorted(cash, key=lambda c: (place[c.id], posted(c)))

    def _payments(
        self, cash: Sequence[CashEvent], item: Item, receipt: date, last: date
    ) -> list[debts.Payment]:
        """The payments of `cash` made by the delay's last day, as a reading books them, with the
        debts each may pay: those it names, the others due on its day (C. civ. 1342-10 « […] d'abord
        sur les dettes échues […] »), those due later; any, where the file does not say which it
        names (`readings.ANY`). None for a file of one debt; never a netting (what it was set
        against) nor a payment live no day."""
        if len(self.items) == 1:
            return []
        claimed = max(
            (x.due_date for x in self.schedule_of[item.id] if x.due_date <= receipt and _asks(x)),
            default=self.start,
        )
        if last < self.start:  # as `_probe` reads them: the money there on that day alone
            cash = readings.in_time(cash, last)
        by_day = sorted(self.items, key=lambda i: (i.due_date or date.min, i.id))
        out = []
        for c in self._booked_order(cash, probe=True):
            if (
                c.kind == "netting"
                or c.date > last
                or (c.returned_on is not None and c.returned_on <= c.date)
            ):
                continue
            day = max(c.date, self.start)
            named = tuple(i.id for i in by_day if i.id in c.designation)
            due = tuple(
                i.id
                for i in by_day
                if i.id not in named
                and (
                    i.id in self.schedule_of
                    or i.due_date is None
                    or i.due_date <= day
                    or readings.ANY in c.designation
                )
            )
            out.append(
                debts.Payment(
                    c.id,
                    c.amount_minor,
                    day,
                    named,
                    due,
                    tuple(i.id for i in by_day if i.id not in (*named, *due)),
                    claimed=day >= claimed,
                    returned_on=c.returned_on
                    if c.returned_on is not None and c.returned_on <= last
                    else None,
                )
            )
        return out

    def _probe(  # noqa: PLR0913, PLR0917 - the reading: its cash, notice and orders
        self,
        cash: Sequence[CashEvent],
        item: Item,
        receipt: date,
        last: date,
        decided: Mapping[str, readings.Outcome],
        orders: Mapping[str, debts.Order],
    ) -> _Reading:
        """One reading: the file replayed through the delay's last day (or our start, when the
        delay ends before it) with `cash`, the acceleration being decided never counted, each
        payment on the file's debts as `orders` says; the outcomes it may give, by each imputation
        of the payments and credits (`_Arrears`), the seller's declared interest read as no
        instalment's then as one's — `unpaid`, `paid` when the arrears due at the receipt were paid
        by then, `nothing_due` —, `unknown` when the seller's undated payments before our start
        decide. A payment of ours after the delay's last day was not in time: a delay that ended
        before our start is read with the money there on that day alone (review round 1, ENG-2;
        `readings.in_time`, round 10).

        Review round 6 (new:nothing-due-notice-said-paid): `nothing_due` when no instalment was
        unpaid at the receipt (the arrears then, before that day's payments; received before our
        start, at our start) — the notice claimed nothing left unpaid, never « paid »; received
        before our start, `paid` only when the opening shows some of its arrears unpaid then.

        Review round 9: the seller's declared interest (EU 3.10, `SELLER_INTEREST`) is read both
        ways too, an instalment's or none's: a real file's opening holds no other interest, and a
        notice that claimed it did not find nothing due."""
        at = max(last, self.start)
        if last < self.start:
            cash = readings.in_time(cash, last)
        watch = (item.id, max(receipt, self.start))
        key = (at, watch, *decided.items())
        if key not in self.replays:
            self.replays[key] = _Run(
                replace(self.facts, cash=(), pending=()),
                self.packs,
                self.book,
                at,
                self.known_at,
                self.given_conventions,
                self.working_day,
                probe=True,
                decided=decided,
                watch=watch,
            )
        run = self.replays[key].reading(cash, orders)
        if run.blocked:
            blocked = (((readings.UNKNOWN, 0),),)
            return _Reading((blocked, blocked), {}, date.min, ran=False)
        run.run()
        declared = any(
            d.item_id == item.id and d.component == SELLER_INTEREST for d in self.facts.deltas
        )
        kinds = [ARREARS_INTEREST, (*ARREARS_INTEREST, SELLER_INTEREST)][: 1 + declared]
        arrears = [_Arrears(run, item, receipt, at, cash, kind) for kind in kinds]
        packs, oldest = zip(*(x.outcomes(known=last >= self.start) for x in arrears), strict=True)
        instalments = ("principal", *kinds[-1])
        spare = max(
            *(x.spare() for x in arrears),
            *(
                r.date
                for r in run.cash
                if any(x.item_id != item.id or x.component not in instalments for x in r.lines)
            ),
            date.min,
        )
        return _Reading((packs, oldest), run.shares, spare, run.ran, tuple(arrears))

    def arrears_balances(self, item_id: str, day: date) -> dict[str, int]:
        """A loan's balances at the end of `day`, by component, a notice's arrears are read from
        (`_Arrears`): below nothing for an interest a correction or the opening credits (review
        round 8)."""
        read = dict.fromkeys(("principal", *ARREARS_INTEREST, SELLER_INTEREST), 0)
        return read | {c: self.balance_at((i, c), day) for i, c in self.moves if i == item_id}

    def _note(
        self,
        code: str,
        item: str | None = None,
        component: str | None = None,
        day: date | None = None,
        detail: str = "",
    ) -> None:
        n = Note(code, item, component, day, detail)
        if n not in self.notes:
            self.notes.append(n)

    def _status(  # noqa: PLR0913, PLR0917 - a status names its item, component and date
        self,
        state: str,
        reason: str,
        item: str | None,
        component: str | None,
        since: date | None = None,
        detail: str = "",
    ) -> None:
        s = Status(state, reason, item, component, since, detail)
        if s not in self.statuses:
            self.statuses.append(s)

    def _coverage(self) -> dict[str, date]:
        """The items outside the pack's coverage, hors calcul from our start: an invoice whose
        first late day is before `first_late_day_from`; a loan whose own contract date — its issue
        date — is outside the pack's span, for a pack applied by contract date (review round
        1, LAW-5: ord. 2016-131 art. 9 « Les contrats conclus avant cette date demeurent soumis à
        la loi ancienne […] »; a file already hors calcul from our start is not split)."""
        out: dict[str, date] = {}
        coverage = self.content.get("coverage", {})
        first_late = coverage.get("first_late_day_from")
        assert self.conventions is not None  # noqa: S101
        if first_late is not None:
            limit = date.fromisoformat(str(first_late))
            for i in self.items:
                if (
                    i.due_date is not None
                    and i.due_date + timedelta(days=self.conventions.first_day_offset) < limit
                ):
                    out[i.id] = self.start
                    self._status("hors_calcul", "outside_coverage", i.id, None, self.start)
        whole = self.frozen is not None and self.frozen <= self.start
        if not whole and self.pack is not None and self.pack.applies_by == "contract_date":
            for i in self.items:
                # its span's end too (M3b-4: the pre-CCD2 consumer pack's)
                outside = rules.outside_contract_dates(self.content, i.issue_date)
                if i.kind == "loan_principal" and outside is not None:
                    out[i.id] = self.start
                    self._status("hors_calcul", "outside_coverage", i.id, None, self.start, outside)
        return out

    def _move(self, key: Key, day: date, amount: int) -> None:
        if amount == 0:
            return
        if key[0] not in self.item_by_id:
            raise ValueError(f"a movement of {key[0]}, which is not an item of the file")
        self.cur[key] = self.cur.get(key, 0) + amount
        per = self.moves.setdefault(key, {})
        per[day] = per.get(day, 0) + amount
        self.touched.add(key[0])

    def _future_low(self, deltas: Sequence[tuple[date, int]], day: date) -> int:
        """The lowest running sum (≤ 0) of the non-engine deltas and nettings dated after `day`:
        what a later credit note takes back (M2b's availability, min over t ≥ D of the running
        balance)."""
        running = low = 0
        for d, amount in deltas:
            if d > day:
                running += amount
                low = min(low, running)
        return low

    def _slots(self, day: date) -> tuple[list[Slot], dict[str, int]]:
        """The slots at `day` and each item's net availability (design §8.6; M2b's FileBalances on
        the replay's balances: every engine amount is dated on or before `day`)."""
        slots = []
        per_item: dict[str, int] = {}
        item_future: dict[str, list[tuple[date, int]]] = {}
        for key, balance in sorted(self.cur.items()):
            item = self.item_by_id[key[0]]
            future = self.future.get(key, [])
            item_future.setdefault(item.id, []).extend(future)
            per_item[item.id] = per_item.get(item.id, 0) + balance
            available = balance + self._future_low(future, day) if future else balance
            if key[1] == "principal":
                available -= self._not_yet_due(item, day)
            if available > 0:
                family, order = _FAMILY[key[1]], COMPONENT_ORDER[key[1]]
                slots.append(
                    Slot(item.id, key[1], family, order, available, item.due_date, item.issue_date)
                )
        nets = {
            i: max(total + self._future_low(sorted(item_future[i]), day), 0)
            for i, total in per_item.items()
        }
        return slots, nets

    def balance_at(self, key: Key, day: date) -> int:
        return sum(v for d, v in self.moves.get(key, {}).items() if d <= day)

    def _until(self, item: Item, day: date) -> bool:
        """Whether nothing of `item` may be computed on `day` (hors calcul, coverage, servicing
        end, its table replaced by one not recorded)."""
        if self.stop_day is not None and day >= self.stop_day:
            return True
        if day >= self.replaced.get(item.id, date.max):
            return True
        frozen = self.item_frozen.get(item.id)
        return frozen is not None and day >= frozen

    # -- streams -----------------------------------------------------------------------------------

    def _streams(self) -> list[_Stream]:
        assert self.conventions is not None  # noqa: S101
        out: list[_Stream] = []
        for rule in self.content["streams"]:
            if "source" in rule:
                continue
            component = rule["component"]
            for item in self.items:
                if "items" in rule and item.kind not in rule["items"]:
                    continue
                if item.id in self.item_frozen:
                    continue
                stream = self._stream(rule, component, item)
                if stream is not None:
                    out.append(stream)
        return out

    def _stream(self, rule: Mapping[str, Any], component: str, item: Item) -> _Stream | None:
        assert self.conventions is not None  # noqa: S101
        terms = self.facts.contract_terms
        if any(term(terms, p) is not None for p in rule.get("enabled_if_absent", ())):
            return None
        if not self._ever_claimed(component):
            self._note("not_claimed", item.id, component)
            return None
        if "requires_one_of" in rule and all(
            term(terms, p) is None for p in rule["requires_one_of"]
        ):
            needed = sorted(rule["requires_one_of"])
            if any(
                sorted(other.get("enabled_if_absent", ())) == needed
                for other in self.content["streams"]
            ):
                # the pack's own fallback takes over (review round 1, LAW-3: legal interest from a
                # received notice, C. civ. 1231-6): nothing is missing, the card says why
                self._note("late_clause_absent", item.id, component)
                return None
            self._status(
                "blocked",
                "input_missing",
                item.id,
                component,
                detail=" | ".join(rule["requires_one_of"]),
            )
            return None
        if any(
            e.source == "tape"
            for e in rules.of_kind(self.events, rule["start"].get("event", ""), item.id)
        ):
            self._note("tape_event_ignored", item.id, component)
        begin = self._begin(rule, item, component)
        if begin is None:
            return None
        year = self.conventions.year
        contract_count = term(terms, "contract_terms.day_count")
        if (
            self.facts.legal_regime == "professional_credit"
            and contract_count in _CONTRACT_DAY_COUNTS
            and not is_index_rate(rule["rate"])
        ):
            year = _CONTRACT_DAY_COUNTS[contract_count]
        if begin < self.start and not self.content.get("pre_cutoff"):
            begin = self.start
        notices: tuple[date, ...] = ()
        if rule["start"].get("event") == "formal_notice" and item.id in self.schedule_of:
            notices = tuple(rules.notice_receipts(self.events, item))
        stream = _Stream(
            item=item,
            rule=rule,
            component=component,
            base=tuple(rule["base"]),
            rate=rule["rate"],
            year=year,
            begin=begin,
            end=self.end,
            stops=rules.stream_stops(rule, item, self.events, terms),
            notices=notices,
        )
        if rule.get("steps"):
            self._step(stream)
        return stream

    def _begin(self, rule: Mapping[str, Any], item: Item, component: str) -> date | None:
        """A stream's first day, or None (and why, as a status) when it does not start."""
        assert self.conventions is not None  # noqa: S101
        if rule["start"].get("event") == "acceleration":
            # decided once per loan (M3b-3, brief B2): the readings of its notice's delay
            out = self.outcomes.get(item.id, readings.Outcome(readings.NOT_STARTED))
            if out.state != readings.COUNTED or out.date is None:
                self._acceleration_status(out, item, component)
                return None
            return out.date + timedelta(days=self.conventions.first_day_offset)
        begin = rules.first_day(
            rule["start"], item, self.events, self.conventions.first_day_offset, self.requires
        )
        if isinstance(begin, rules.Blocked):
            if begin.reason != "not_started":
                self._status("blocked", begin.reason, item.id, component)
            return None
        return begin

    def _step(self, stream: _Stream) -> None:
        if not l313_3.applies_to(stream.rate):
            raise ValueError(f"{stream.rule['id']}: the L313-3 step is for legal-rate streams only")
        enforceable = [
            e
            for e in rules.of_kind(self.events, "judgment_enforceable", stream.item.id)
            if e.source != "tape"
        ]
        if not enforceable:
            return
        if self.working_day is None:
            raise ValueError("an L313-3 step needs the working-day calendar (CPC 642)")
        stream.step_from = l313_3.step_start(enforceable[0].date, self.working_day)
        stream.step_micro = l313_3.majoration_micro(
            rules.of_kind(self.events, "jex_decision", stream.item.id)
        )

    def _value(self, s: _Stream, day: date) -> Value | None:  # noqa: PLR0911 - one exit per rule
        if day < s.begin or day >= s.end or self._until(s.item, day):
            return None
        if not self.claimed(s.component, day):
            return None
        if any(a <= day <= b for a, b in s.stops.suspends):
            return None
        kept = False
        rate_spec = s.rate
        if s.stops.stop is not None and day >= s.stops.stop:
            return None
        if s.stops.keep_from is not None and day >= s.stops.keep_from:
            kept, rate_spec = True, s.stops.keep_rate or s.rate
        components = tuple(c for c in s.base if not kept or COMPONENTS[c] != "interest")
        if day < self.start:
            base = self._cutoff(s.item)
            components = ("principal",)
        else:
            base = sum(self.cur.get((s.item.id, c), 0) for c in components)
            if s.notices and "principal" in components:
                base -= self._uncovered(s, day)
        if base <= 0:
            return None
        rate = self.rater.at(rate_spec, day)
        if isinstance(rate, RateGap):
            self._status(
                "provisional",
                "rate_missing",
                s.item.id,
                s.component,
                day,
                f"{rate.index} {rate.semester}",
            )
            s.end = day
            return None
        if isinstance(rate, RateBlock):
            self._status("blocked", rate.reason, s.item.id, s.component, day, rate.detail)
            s.end = day
            return None
        self._floor(s, day, rate)
        micro = rate.micro
        if s.step_from is not None and day >= s.step_from and not self._in_delay(s.item, day):
            micro += s.step_micro
        s.rows = rate.rows
        return Value(base, micro, basis(day, s.year), kept, components)

    def _floor(self, s: _Stream, day: date, rate: RateAt) -> None:
        spec = s.rate
        if "by_input" in spec:
            spec = spec["cases"].get(self.rater.input(spec["by_input"]), {})
        if "floor_check" not in spec:
            return
        floor = self.rater.at(spec["floor_check"], day)
        if isinstance(floor, RateAt) and rate.micro < floor.micro:
            # once per semester: applied as written, flagged (design §2.2 #5, OQ-54)
            shown = f"{micro_text(rate.micro)} % < {micro_text(floor.micro)} %"
            self._note("below_floor", s.item.id, s.component, semester_start(day), shown)

    def _in_delay(self, item: Item, day: date) -> bool:
        return any(
            a <= day <= b
            for a, b in map(
                rules.delay_interval, rules.of_kind(self.events, "judicial_delay", item.id)
            )
        )

    def _uncovered(self, s: _Stream, day: date) -> int:
        """The principal a notice-started stream on a loan does not bear on `day`: the capital not
        yet due before the latest notice in force was received (C. civ. 1231-6 « […] retard dans le
        paiement […] »; OQ-102 default: a sum due on the receipt day itself is not covered); before
        the acceleration that capital bears the schedule's interest (design §2.2 #17)."""
        assert self.conventions is not None  # noqa: S101
        offset = timedelta(days=self.conventions.first_day_offset)
        received = [d for d in s.notices if d + offset <= day]
        if not received:
            return 0
        principal = self.cur.get((s.item.id, "principal"), 0)
        return max(0, min(principal, self._not_yet_due(s.item, received[-1] - ONE_DAY)))

    def _cutoff(self, item: Item) -> int:
        """The cut-off principal (design §8.5): the principal at the servicing start, never
        higher."""
        at_start = [
            d.amount_minor
            for d in self.facts.deltas
            if d.item_id == item.id and d.component == "principal" and d.date <= self.start
        ]
        return max(sum(at_start), 0)

    def _ever_claimed(self, component: str) -> bool:
        """The claim policy changes only at its versions' dates and at the servicing start."""
        days = {
            self.start - ONE_DAY,
            self.start,
            *(p.effective_from for p in self.facts.claim_policies),
        }
        return any(self.claimed(component, d) for d in days)

    def _advance(self, s: _Stream, day: date) -> None:
        """After everything dated `day`: close the open segment if the value changes, open the
        next."""
        value = self._value(s, day)
        if s.open is not None and value == s.open.value:
            s.open.rows.update(s.rows)
            return
        self._close(s, day)
        if value is not None:
            s.open = OpenSegment(day, value, s.year, set(s.rows))

    def _close(self, s: _Stream, day: date) -> None:
        o = s.open
        if o is None:
            return
        delta = o.crystallise(day)
        self._move((s.item.id, s.component), day, delta)
        days = day_count(o.start, day, o.year)
        self.lines.append(
            SegmentLine(
                item_id=s.item.id,
                component=s.component,
                rule_id=s.rule["id"],
                start=o.start,
                end=day,
                days=days,
                basis=o.value.basis,
                base_minor=o.value.base_minor,
                rate_micro=o.value.rate_micro,
                amount_minor=o.credited,
                base_components=o.value.base_components,
                rate_rows=tuple(sorted(o.rows)),
                refs=rules.refs(s.rule.get("ref")),
                kept=o.value.kept,
                day_count=o.year,
            )
        )
        s.open = None

    def _crystallise(
        self, streams: Sequence[_Stream], day: date, item_id: str | None = None
    ) -> None:
        for s in streams:
            if (
                s.open is not None
                and (item_id is None or s.item.id == item_id)
                and s.open.start < day
            ):
                self._move((s.item.id, s.component), day, s.open.crystallise(day))

    # -- schedule interest (design §8.3) -----------------------------------------------------------

    def _schedule_points(self) -> dict[date, list[tuple[Mapping[str, Any], Any]]]:
        out: dict[date, list[tuple[Mapping[str, Any], Any]]] = {}
        for rule in self.content["streams"]:
            if rule.get("source") != "schedule":
                continue
            limits: dict[str, date | None] = {}
            for line in sorted(self.facts.schedule, key=lambda x: (x.item_id, x.seq)):
                if line.due_date < self.start or line.due_date > self.through:
                    continue
                if line.item_id not in limits:
                    limits[line.item_id] = self._until_day(rule, line.item_id)
                limit = limits[line.item_id]
                if limit is not None and line.due_date > limit:
                    continue  # due on the day of the event: échu before it (day order, §8.2)
                out.setdefault(line.due_date, []).append((rule, line))
        return out

    def _until_day(self, rule: Mapping[str, Any], item_id: str) -> date | None:
        """The day a schedule stream's `until` ends it for a loan: the events of the instalment's
        loan and the file's (an acceleration of another loan ends nothing here). Any recorded
        acceleration ends it (claiming less), except, where the pack reads a notice (M3b-3, brief
        B2), that the counted one does, one the debtor regularised within its notice's delay ends
        nothing (the loan runs on its schedule), nor does one a later acceleration decided on its
        own notice supersedes (review round 2; round 3: dated strictly before it, or the tape's of
        one of ours's day): those that end it are each said (`_Loan.outcome`). Nor one dated before
        a replacement put the recorded table in place (`_decide`)."""
        decided = self.outcomes.get(item_id)
        found: list[date] = []
        for u in rule.get("until", ()):
            events = rules.of_kind(self.events, u["event"], item_id)
            if u["event"] == "acceleration" and self.requires is not None and decided is not None:
                if decided.state == readings.COUNTED and decided.date is not None:
                    found.append(decided.date)
                    continue
                if decided.state == readings.READING:
                    continue  # a reading of its own delay: the loan runs on its schedule
                ended = {*decided.regularised, *decided.superseded}
                found.extend(e.date for e in events if e.id not in ended)
                continue
            found.extend(e.date for e in events)
        return min(found, default=None)

    def _schedule(self, day: date, todo: Sequence[tuple[Mapping[str, Any], Any]]) -> None:
        for rule, line in todo:
            item = self.item_by_id.get(line.item_id)
            component = rule["component"]
            if item is None or self._until(item, day):
                continue
            stops = self._schedule_stops(rule, item)
            if stops.stop is not None and day >= stops.stop:
                continue
            kept = stops.keep_from is not None and day >= stops.keep_from
            if not self.claimed(component, day):
                self._note("not_claimed", item.id, component)
                continue
            self._move((item.id, component), day, line.interest_minor)
            self.points.append(
                PointLine(
                    item.id,
                    component,
                    rule["id"],
                    day,
                    line.seq,
                    line.interest_minor,
                    rules.refs(rule.get("ref")),
                    kept,
                )
            )

    def _schedule_stops(self, rule: Mapping[str, Any], item: Item) -> rules.Stops:
        key = (rule["id"], item.id)
        if key not in self.schedule_stops:
            self.schedule_stops[key] = rules.schedule_stops(
                rule, self.content, item, self.events, self.facts.contract_terms
            )
        return self.schedule_stops[key]

    # -- charges (design §8.5; §3.3 #5, #6) --------------------------------------------------------

    def _charge_candidates(self) -> dict[date, list[tuple[Mapping[str, Any], Item, date]]]:
        out: dict[date, list[tuple[Mapping[str, Any], Item, date]]] = {}
        for rule in self.content["charges"]:
            component = rule["component"]
            at = rule["at"]
            if "anchor" in at:
                targets = [i for i in self.items if "items" not in rule or i.kind in rule["items"]]
                for item in targets:
                    if item.due_date is None:
                        self._status("blocked", "due_date_missing", item.id, component)
                        continue
                    self._candidate(
                        out, rule, item, item.due_date + timedelta(days=at["offset_days"])
                    )
                continue
            if at["event"] == "acceleration":
                # per loan, each at its own acceleration (M3b-3; the M3a-4 limit: the first only)
                for target in self._acceleration_items(rule):
                    decided = self.outcomes.get(target.id, readings.Outcome(readings.NOT_STARTED))
                    if decided.state == readings.COUNTED and decided.date is not None:
                        self._candidate(out, rule, target, decided.date)
                    elif self._ever_claimed(component):
                        self._acceleration_status(decided, target, component)
                continue
            first = self._file_item(rule)
            if first is None:
                continue
            found = [
                e for e in rules.of_kind(self.events, at["event"], first.id) if e.source != "tape"
            ]
            if found:
                self._candidate(out, rule, first, found[0].date)
        return out

    def _acceleration_items(self, rule: Mapping[str, Any]) -> list[Item]:
        """The items an acceleration-anchored charge is computed for: every covered loan of the
        rule's kinds (each at its own acceleration), else the rule's first item."""
        kinds = rule.get("items")
        pool = [
            i
            for i in self.items
            if (kinds is None or i.kind in kinds) and i.id not in self.item_frozen
        ]
        loans = [i for i in pool if i.kind == "loan_principal"]
        return loans or pool[:1]

    def _acceleration_status(self, out: readings.Outcome, item: Item, component: str) -> None:
        """Why an acceleration-anchored rule is not computed (each worded on the card, B6): one
        status per acceleration neither decided nor superseded (review round 2)."""
        for state, day, detail in ((out.state, out.date, out.detail), *out.also):
            reason = {
                readings.NOT_JUSTIFIED: "acceleration_not_justified",
                readings.UNDETERMINED: "acceleration_undetermined",
                readings.MISSING: "acceleration_missing",
            }.get(state)
            if reason is not None:
                # the acceleration's date (`since`) when one was read: the card names which (ENG-8)
                since = day if state != readings.MISSING else None
                self._status("blocked", reason, item.id, component, since, detail)

    def _file_item(self, rule: Mapping[str, Any]) -> Item | None:
        kinds = rule.get("items")
        pool = [i for i in self.items if kinds is None or i.kind in kinds]
        loans = [i for i in pool if i.kind == "loan_principal"]
        candidates = loans or pool
        return candidates[0] if candidates else None

    def _candidate(
        self,
        out: dict[date, list[tuple[Mapping[str, Any], Item, date]]],
        rule: Mapping[str, Any],
        item: Item,
        trigger: date,
    ) -> None:
        component = rule["component"]
        unless = rule.get("unless", ())
        if trigger < self.start:
            if "acceleration_before_servicing_start" in unless:
                self._note("acceleration_before_servicing_start", item.id, component, trigger)
                return
            if not self.claimed(component, self.start - ONE_DAY):
                self._note("before_cutoff", item.id, component, trigger)
                return
        day = max(trigger, self.start)
        if day > self.through:
            return
        out.setdefault(day, []).append((rule, item, trigger))

    def _charge(  # noqa: PLR0913, PLR0917 - a charge's rule, item, trigger and the run's groups
        self,
        streams: Sequence[_Stream],
        day: date,
        rule: Mapping[str, Any],
        item: Item,
        trigger: date,
        groups: set[tuple[str, str]],
    ) -> None:
        component = rule["component"]
        if self._until(item, day) or component not in REGIME_WHITELIST[self.facts.legal_regime]:
            return
        if not self.claimed(component, day):
            self._note("not_claimed", item.id, component, day)
            return
        if not self._charge_conditions(rule, item, trigger, day):
            return
        if rules.charge_stopped(day, item.id, self.events):
            self._note("charge_in_stop", item.id, component, day)
            return
        # one charge per exclusive group and loan (M3b-3: each loan its own acceleration and group)
        if (rule.get("exclusive_group"), item.id) in groups:
            return
        self._crystallise(streams, day, item.id)
        amount, base, pct = self._charge_amount(rule, item, day)
        if amount is None:
            return
        if "exclusive_group" in rule:
            groups.add((rule["exclusive_group"], item.id))
        held = any(
            h.kind in {w["hold"] for w in rule.get("hold_while", ())}
            and (h.item_id is None or h.item_id == item.id)
            and h.active_at(self.through)
            for h in self.facts.holds
        )
        if held:
            # the page says why the €40 is not in the balance (M3b-1 review round 1, LM-2)
            self._note("charge_held", item.id, component, day)
        else:
            self._move((item.id, component), day, amount)
        self.charges.append(
            ChargeLine(
                item.id,
                component,
                rule["id"],
                day,
                amount,
                base,
                pct,
                held,
                rules.refs(rule.get("ref")),
            )
        )

    def _charge_conditions(
        self, rule: Mapping[str, Any], item: Item, trigger: date, day: date
    ) -> bool:
        component = rule["component"]
        if rule.get("when") == "item_paid_or_open_after_due_date":
            assert item.due_date is not None  # noqa: S101
            seen = max(item.due_date, self.start)
            if self.balance_at((item.id, "principal"), seen) <= 0:
                return False
        for cond in rule.get("unless", ()):
            if isinstance(cond, str):
                continue  # acceleration_before_servicing_start: in _candidate
            if "seller_included" in cond and cond["seller_included"] in self.seller_included:
                self._note("seller_included", item.id, component, day)
                return False
            if "event" in cond:
                limit = item.due_date if cond["on_or_before"] == "item.due_date" else trigger
                if limit is not None and any(
                    e.date <= limit for e in rules.of_kind(self.events, cond["event"], item.id)
                ):
                    self._note("barred", item.id, component, day, cond["event"])
                    return False
        if "requires_term" in rule and not term(self.facts.contract_terms, rule["requires_term"]):
            # a term recorded « non » is not a term missing (brief B6)
            given = term(self.facts.contract_terms, rule["requires_term"])
            code = "term_false" if given is False else "term_missing"
            self._note(code, item.id, component, day, rule["requires_term"])
            return False
        for kind in rule.get("requires_event", ()):
            if not any(
                e.source != "tape" and e.date <= day
                for e in rules.of_kind(self.events, kind, item.id)
            ):
                self._note("notice_missing", item.id, component, day)
                return False
        return True

    def _charge_amount(  # noqa: PLR0911 - one exit per reason no amount is charged
        self, rule: Mapping[str, Any], item: Item, day: date
    ) -> tuple[int | None, int | None, int | None]:
        if "amount" in rule:
            if rule["amount"]["currency"] != self.facts.currency:
                self._status("blocked", "currency", item.id, rule["component"], day)
                return None, None, None
            return rule["amount"]["fixed_minor"], None, None
        pct_spec = rule["percent_of"]
        pct_text = pct_spec.get("percent") or term(
            self.facts.contract_terms, pct_spec.get("term", "contract_terms.none")
        )
        if pct_text is None:
            return None, None, None
        pct = percent_micro(str(pct_text))
        if pct_spec["base"] == "capital_after_last_due_instalment":
            lines = [x for x in self.facts.schedule if x.item_id == item.id]
            if not lines:
                why = dict(self.facts.schedule_missing).get(item.id, "")
                self._status("blocked", "schedule_missing", item.id, rule["component"], day, why)
                return None, None, None
            # the capital remaining due after the last instalment due (OQ-5, OQ-61): the lower of
            # the schedule's and the loan's principal then (a prepayment lowers it; M3b-4); none on
            # 0
            base = min(
                sched.capital_after_last_due(lines, day),
                max(self.cur.get((item.id, "principal"), 0), 0),
            )
            if base <= 0:
                self._note("indemnity_base_nil", item.id, rule["component"], day)
                return None, None, None
        else:
            bases = list(pct_spec["base"])
            if "term" in pct_spec:
                # the clause's own base, within the pack's (review round 1, MONEY-1: C. civ. 1231-5
                # al. 1 « […] il ne peut être alloué à l'autre partie une somme plus forte ni
                # moindre. »); one outside it is never guessed
                path = pct_spec["term"].rsplit(".", 1)[0]
                clause = term(self.facts.contract_terms, path)
                own = clause.get("base") if isinstance(clause, Mapping) else None
                if own is not None:
                    if not set(own) <= set(bases):
                        self._status(
                            "blocked",
                            "input_not_allowed",
                            item.id,
                            rule["component"],
                            day,
                            f"{path}.base",
                        )
                        return None, None, None
                    bases = [c for c in bases if c in own]
            base = sum(max(self.cur.get((item.id, c), 0), 0) for c in bases)
        amount = percent_of(base, pct)
        if amount == 0:
            # never a line of 0,00 (M3b-4 review round 1, ENG-6): the percentage of a base of a few
            # minor units (or of none) rounds to nothing
            self._note("indemnity_rounds_to_nil", item.id, rule["component"], day, str(base))
            return None, None, None
        return amount, base, pct

    # -- capitalisation (design §8.5, OQ-63) -------------------------------------------------------

    def _anniversaries(self, streams: Sequence[_Stream]) -> dict[date, list[_Stream]]:
        cap = self.content.get("capitalisation")
        out: dict[date, list[_Stream]] = {}
        if not isinstance(cap, dict) or self.facts.legal_regime in NO_CAPITALISATION:
            return out  # the validator already refuses it (§7.6 rule 5); never for these regimes
        clause = cap.get("requires_term", "contract_terms.capitalisation_clause")
        if not term(self.facts.contract_terms, clause):
            # capitalisation only with the clause (C. civ. 1343-2 « […] si le contrat l'a prévu
            # […] »): said on the card where interest would bear interest (brief B6: « non » ≠
            # absent)
            code = (
                "term_false" if term(self.facts.contract_terms, clause) is False else "term_missing"
            )
            for s in streams:
                if "capitalised_interest" in s.base and self.claimed(
                    "capitalised_interest", s.begin
                ):
                    self._note(code, s.item.id, "capitalised_interest", None, clause)
            return out
        since = self.content.get("coverage", {}).get("contract_date_from")
        if since and (
            self.facts.contract_date is None or self.facts.contract_date < date.fromisoformat(since)
        ):
            return out
        for s in streams:
            if "capitalised_interest" not in s.base:
                continue
            never = [
                e.date for k in cap["never_after"] for e in rules.of_kind(self.events, k, s.item.id)
            ]
            # a whole year (C. civ. 1343-2) from the first day, then from each capitalisation: the
            # same day and month, a 29 February's on 1 March (the later count, claiming less)
            c = a_year_after(s.begin)
            while c <= self.through:
                if any(n <= c for n in never):
                    break
                out.setdefault(c, []).append(s)
                c = a_year_after(c)
        return out

    def _capitalise(self, streams: Sequence[_Stream], day: date, anchor: _Stream) -> None:
        item = anchor.item
        if self._until(item, day) or not self.claimed("capitalised_interest", day):
            if not self.claimed("capitalised_interest", day):
                self._note("not_claimed", item.id, "capitalised_interest", day)
            return
        self._crystallise(streams, day, item.id)
        a_year_before = add_years(day, -1)
        moves: list[tuple[str, int]] = []
        for (item_id, component), balance in sorted(self.cur.items()):
            if (
                item_id != item.id
                or COMPONENTS[component] != "interest"
                or component == "capitalised_interest"
            ):
                continue
            if balance <= 0:
                continue
            if component == anchor.component:
                amount = balance  # the elapsed year's interest of the stream (design §8.5)
            else:  # interest due a year or more: payments took the oldest first
                recent = sum(
                    v
                    for d, v in self.moves[(item_id, component)].items()
                    if v > 0 and d > a_year_before
                )
                amount = max(0, balance - recent)
            if amount > 0:
                moves.append((component, amount))
        if not moves:
            return
        total = sum(a for _c, a in moves)
        for component, amount in moves:
            self._move((item.id, component), day, -amount)
        self._move((item.id, "capitalised_interest"), day, total)
        self.caps.append(
            CapitalisationLine(
                item.id,
                day,
                tuple(moves),
                total,
                rules.refs(self.content["capitalisation"].get("ref")),
            )
        )

    # -- cash (design §8.6) ------------------------------------------------------------------------

    def _policy(self, cash: CashEvent) -> Policy:
        spec = self.content.get("allocation", {})
        rank = spec.get("accessory_rank", {})
        policy = Policy(
            accessory_rank=rank.get("default", "before_principal"),
            unclassified=spec.get("unclassified", "last"),
        )
        stored = cash.policy if cash.policy is not None else self.facts.allocation_policy
        if stored is not None:
            chosen = Policy.from_json(stored)
            policy = Policy(
                accessory_rank=chosen.accessory_rank
                if rank.get("overridable")
                else policy.accessory_rank,
                unclassified=policy.unclassified,
                policy_id=chosen.policy_id,
                version=chosen.version,
            )
        return policy.for_regime(self.facts.legal_regime)

    def _not_yet_due(self, item: Item, day: date) -> int:
        """A loan's capital not yet due on `day`: the schedule's capital after the last instalment
        due on or before it, until an effective acceleration makes it all due (design §2.2 #17,
        §8.6 step 1, for every loan, whatever the pack's `not_yet_due_capital` says); 0 for an
        item without a schedule. From a replacement whose own table is not recorded (`replaced`),
        the replaced table is read on its eve only: the capital not yet due then stays held, so a
        payment takes only what was due before the replacement."""
        lines = self.schedule_of.get(item.id)
        if not lines:
            return 0
        acc = self.accelerated.get(item.id)
        if acc is not None and acc <= day:
            return 0
        eve = self.replaced.get(item.id, date.max) - ONE_DAY
        return self.capital_after(item.id, min(day, eve))

    def capital_after(self, item_id: str, day: date) -> int:
        """`schedule.capital_after_last_due` of a loan's schedule, summed once a day."""
        key = (item_id, None, day)
        if key not in self.capital:
            self.capital[key] = sched.capital_after_last_due(self.schedule_of[item_id], day)
        return self.capital[key]

    def capital_due(self, item_id: str, after: date, day: date) -> int:
        """The capital of a loan's instalments due after `after`, by `day`, summed once."""
        key = (item_id, after, day)
        if key not in self.capital:
            self.capital[key] = sum(
                x.capital_minor for x in self.schedule_of[item_id] if after < x.due_date <= day
            )
        return self.capital[key]

    def _since(
        self, slots: Sequence[Slot], policy: Policy, made: date
    ) -> tuple[list[Slot], Counter[str]]:
        """What a reading's payment made on `made`, before our start, may pay: of the file's other
        loans, what fell due since then is a debt of its own (`debts.since`). And by debt, what fell
        due since had none of our payments been made: what those before it paid went first on what
        was due then, whatever component the pack books them on, so what is left due since is as
        much of it as the debt still owes — in every division, on amounts, as `debts` counts it."""
        held = [s for s in slots if policy.family_rank(s.family) is None]
        payable = [s for s in slots if s not in held]
        owed = Counter({(s.item_id, s.component): s.available_minor for s in payable})
        older: Counter[str] = Counter()
        for (debt, _component), x in owed.items():
            older[debt] += x
        for r in self.cash:
            if r.kind != "netting" and (r.returned_on or date.max) > self.start:
                for line in r.lines:
                    owed[line.item_id, line.component] += line.amount_minor
        since = {key: min(self._due_since(*key, made), x) for key, x in owed.items()}
        newer: Counter[str] = Counter()
        for (debt, _component), x in since.items():
            newer[debt] += x
        older -= newer
        out = held
        for s in payable:
            own = max(s.available_minor - since[s.item_id, s.component], 0)
            first = min(own, older[s.item_id])
            older[s.item_id] -= first
            parts = ((s.item_id, first), (debts.since(s.item_id), s.available_minor - first))
            out += [replace(s, item_id=d, available_minor=x) for d, x in parts if x]
        return out, newer

    def _due_since(self, debt: str, component: str, made: date) -> int:
        """Of what a loan owes at our start, but the one read, its instalments due after `made`,
        what an acceleration since then made due, and our own charges: none is booked before our
        start."""
        item = self.item_by_id[debt]
        if self.watch is None or debt == self.watch[0]:
            return 0
        if component == "principal":
            return self._not_yet_due(item, made) - self._not_yet_due(item, self.start)
        if component == "contractual_interest":
            lines = self.schedule_of.get(debt, [])
            return sum(x.interest_minor for x in lines if made < x.due_date <= self.start)
        return sum(
            c.amount_minor
            for c in self.charges
            if (c.item_id, c.component) == (debt, component) and not c.held
        )

    def _allocate(self, streams: Sequence[_Stream], cash: CashEvent, day: date) -> None:
        self._crystallise(streams, day)
        policy = self._policy(cash)
        if cash.kind == "netting":
            lines = tuple(Line(i, c, a) for i, c, a in cash.lines)
            remainder = cash.amount_minor - sum(a for _i, _c, a in cash.lines)
        else:
            slots, nets = self._slots(day)
            capped = cap_items(slots, nets, policy)
            order = self.orders.get(cash.id)
            if order is None:
                result = allocate(cash.amount_minor, capped, policy, cash.designation, as_of=day)
            else:
                result = self._in_order(cash, capped, policy, day, order)
            lines, remainder = result.lines, result.remainder_minor
        for x in lines:
            self._move((x.item_id, x.component), day, -x.amount_minor)
        allocated = sum(x.amount_minor for x in lines)
        changed = cash.allocated_minor is not None and allocated != cash.allocated_minor
        self.cash.append(
            CashResult(
                cash.id,
                day,
                cash.kind,
                cash.amount_minor,
                tuple(lines),
                remainder,
                policy.as_json(),
                cash.returned_on,
                changed,
            )
        )

    def _in_order(
        self,
        cash: CashEvent,
        slots: Sequence[Slot],
        policy: Policy,
        day: date,
        order: debts.Order,
    ) -> Allocation:
        """The payment on the debts of `order`, one group after the other, then on the rest, in
        each as the pack does; what it found owed, what of it is due since (`_since`) and what it
        paid are its `shares`."""
        newer: Mapping[str, int] = {}
        if cash.date < self.start:
            slots, newer = self._since(slots, policy, cash.date)
        by_debt: dict[str, list[Slot]] = {}
        for s in slots:
            by_debt.setdefault(s.item_id, []).append(s)

        def all_of(names: Iterable[str], most: int | None = None) -> Allocation:
            owed = [s for d in names for s in by_debt.get(d, ())]
            total = sum(s.available_minor for s in owed)
            return allocate(total if most is None else most, owed, policy, as_of=day)

        lines: list[Line] = []
        left = cash.amount_minor
        read = {d for group, _most in order for d in group}
        for group, most in (*order, (tuple(sorted(by_debt.keys() - read)), None)):
            now = all_of(group, left if most is None else min(left, most))
            lines += [replace(x, item_id=debts.debt(x.item_id)) for x in now.lines]
            left -= now.allocated_minor
        paid: dict[str, int] = {}
        for x in lines:
            paid[x.item_id] = paid.get(x.item_id, 0) + x.amount_minor
        owed = {d: all_of([d]).allocated_minor for d in by_debt}
        lost = self._lost(cash.amount_minor, slots, policy, day)
        self.shares[cash.id] = _Shares(owed, newer, paid, lost)
        return Allocation(tuple(lines), left)

    def _lost(self, amount: int, slots: Sequence[Slot], policy: Policy, day: date) -> bool:
        """Whether a payment of `day` may pay, of the loan read, a sum that pays nothing of its
        notice: not what ranks before a capital claimed, due now or later — that capital waits for
        it whoever pays it —; what ranks after it, or before nothing."""
        assert self.watch is not None  # noqa: S101 - a reading's replay
        item, read = self.watch
        first = [s for s in slots if s.item_id == item and s.component in ARREARS_INTEREST]
        others = [s for s in slots if s.item_id == item and s not in first]
        if any(s.component == "principal" for s in others) or any(
            x.capital_minor and day < x.due_date <= read for x in self.schedule_of[item]
        ):
            limit = policy.family_rank(Family.PRINCIPAL) or 0
            first += [s for s in others if (policy.family_rank(s.family) or 0) <= limit]
        paid = {policy.family_rank(s.family) for s in others if s not in first} - {None}
        return bool(paid) and amount > sum(s.available_minor for s in first)

    def _return(self, result: CashResult, day: date) -> None:
        for x in result.lines:
            self._move((x.item_id, x.component), day, x.amount_minor)

    # -- the loop ----------------------------------------------------------------------------------

    def _breakpoints(self, streams: Sequence[_Stream], extra: Sequence[date]) -> list[date]:
        assert self.conventions is not None  # noqa: S101
        days: set[date] = {self.start, self.through, *extra}
        first = min([self.start, *(s.begin for s in streams), *(d.date for d in self.facts.deltas)])
        for s in streams:
            days.add(s.begin)
            days.update(self._notice_days(s))
            for d in (s.stops.stop, s.stops.keep_from, s.step_from):
                if d is not None:
                    days.add(d)
            for a, b in s.stops.suspends:
                days.update((a, b + ONE_DAY))
            if s.step_from is not None:
                for a, b in map(
                    rules.delay_interval, rules.of_kind(self.events, "judicial_delay", s.item.id)
                ):
                    days.update((a, b + ONE_DAY))
            days.update(basis_changes(first, self.through, s.year))
        days.update(self.rater.boundaries(first, self.through))
        days.update(p.effective_from for p in self.facts.claim_policies)
        days.update(d.date for d in self.facts.deltas)
        days.update(self.item_frozen.values())
        days.update(self.replaced.values())
        for c in self.facts.cash:
            days.add(max(c.date, self.start))
            if c.returned_on:
                days.add(c.returned_on)
        days.add(self.end)
        return sorted(d for d in days if first <= d <= self.through)

    def _reserve_nettings(self) -> None:
        """A netting's lines are facts (OQ-68), applied on its day whatever a payment took before
        it: a payment dated earlier may take only what they leave (M3b-1 follow-up review round 1,
        F1), as the ledger's availability does (min over t ≥ D of the running balance, every posted
        entry, I6) — e.g. a payment booked before a netting's date but allocated after ops applied
        it, or one read at its value date before a netting the ledger applied first (review round
        2: this alone keeps it, whatever was posted first). So each netting's lines go to `future`
        like a non-engine delta, at its date (one before our servicing start is never after a
        payment's day, which the replay clamps to it), its return giving them back; one taken back
        on its own day changes nothing. A netting dated on a payment's own day and applied after it
        on that day is not reserved from it (`_future_low` counts later dates only): unreachable
        while the ledger's allocations take principal only, a precondition of M3c-1 (review round
        4's « not a finding »; docs/PROGRESS.md « M3c-1 »)."""
        for c in self.facts.cash:
            if c.kind != "netting" or (c.returned_on is not None and c.returned_on <= c.date):
                continue
            for item_id, component, amount in c.lines:
                per = self.future.setdefault((item_id, component), [])
                per.append((c.date, -amount))
                if c.returned_on is not None:
                    per.append((c.returned_on, amount))
        for per in self.future.values():
            per.sort()  # by date, then amount: the deltas' own order

    def run(self) -> None:  # noqa: PLR0912 - the day order of design §8.2, step by step
        for d in sorted(self.facts.deltas, key=lambda d: (d.date, d.amount_minor)):
            self.future.setdefault((d.item_id, d.component), []).append((d.date, d.amount_minor))
        if not self.probe:
            # a reading asks what the money may have paid at its own date, the netting then set
            # against what was left (brief B2): reserved, a payment made before a netting would be
            # lost for the notice's instalments, and the acceleration said to count (M3b-3, stacked)
            self._reserve_nettings()
        streams = self._streams()
        self.ran = bool(streams)
        points = self._schedule_points()
        charges = self._charge_candidates()
        anniversaries = self._anniversaries(streams)
        cash_by_day: dict[date, list[CashEvent]] = {}
        for c in self._booked_order(self.facts.cash):
            cash_by_day.setdefault(max(c.date, self.start), []).append(c)
        deltas_by_day: dict[date, list[Delta]] = {}
        for d in sorted(
            self.facts.deltas, key=lambda d: (d.date, d.item_id, d.component, d.amount_minor)
        ):
            deltas_by_day.setdefault(d.date, []).append(d)
        days = self._breakpoints(streams, [*points, *charges, *anniversaries, *cash_by_day])
        everyone = self._global_days(streams)
        own = {id(s): self._own_days(s) for s in streams}
        returns: dict[date, list[CashResult]] = {}
        groups: set[tuple[str, str]] = set()
        for day in days:
            self.touched = set()
            for d in deltas_by_day.get(day, ()):
                self._move((d.item_id, d.component), day, d.amount_minor)
            for r in returns.pop(day, ()):
                self._return(r, day)
            self._schedule(day, points.get(day, ()))
            for rule, item, trigger in charges.get(day, ()):
                self._charge(streams, day, rule, item, trigger, groups)
            for anchor in anniversaries.get(day, ()):
                self._capitalise(streams, day, anchor)
            if self.watch is not None and day == self.watch[1]:
                self.watched = self.arrears_balances(self.watch[0], day)
            today = cash_by_day.get(day, [])
            back: list[CashResult] = []  # booked and returned that day
            for cash, after in zip_longest(today, today[1:]):
                if self.frozen is not None and day >= self.frozen:
                    # its own date, never the day it is counted from (M3b-4 review round 10)
                    detail = f"{self.frozen.isoformat()}:{day.isoformat()}:{cash.kind}:{cash.id}"
                    self._note("allocation_outside_engine", None, None, cash.days()[0], detail)
                    continue
                self._allocate(streams, cash, day)
                if cash.returned_on is not None and cash.returned_on <= self.through:
                    if cash.returned_on <= day:
                        back.append(self.cash[-1])
                    else:
                        returns.setdefault(cash.returned_on, []).append(self.cash[-1])
                lasts = after is None or (after.returned_on or date.max) > day
                if lasts or not readings.held_together(cash, after):
                    # a payment's allocations held at once are returned at once, never each before
                    # the next is booked: they pay what the payment would whole; one that outlives
                    # them finds them gone
                    for r in back:
                        self._return(r, day)
                    back = []
            for s in streams:
                if day in everyone or s.item.id in self.touched or day in own[id(s)]:
                    self._advance(s, day)
        if self.watch is not None and self.watched is None:
            # no breakpoint on the watched day: nothing moved on it, its end is its start
            self.watched = self.arrears_balances(*self.watch)
        for s in streams:
            self._close(s, self.through)
        self._stopped_notes(streams)
        if not self.probe:
            self._held_notes()

    def _held_notes(self) -> None:
        """A loan's capital not yet due at `through`, held out of the waterfall until an effective
        acceleration (design §2.2 #17; the pack's `not_yet_due_capital`): the card says so. After
        a replacement whose own table is not recorded, what was not due on its eve stays held: the
        note is dated on the replacement and names its kind (`<amount>:<kind>`), the card saying it
        is held until that table is imported; `<amount>:<kind>:same_day` on one of the table's
        first due date."""
        if self.stop_day is not None and self.through >= self.stop_day:
            return
        for i in self.loans:
            replaced = self.replaced.get(i.id, date.max)
            held = min(self.cur.get((i.id, "principal"), 0), self._not_yet_due(i, self.through))
            if held <= 0:
                continue
            if self.through >= replaced:
                kind = next(e.kind for e in self._replacements(i) if e.date == replaced)
                detail = f"{held}:{kind}" + (":same_day" if self._same_day(i) else "")
                self._note("not_yet_due_capital", i.id, "principal", replaced, detail)
            else:
                self._note("not_yet_due_capital", i.id, "principal", self.through, str(held))

    def _global_days(self, streams: Sequence[_Stream]) -> set[date]:
        """Days a value may change for every stream: a semester or an owner (rates), a year
        length (D2), a claim-policy version, the servicing start (pre-cut-off base), hors calcul,
        through."""
        first = min([self.start, *(s.begin for s in streams)])
        days = {self.start, self.through, self.end, *self.item_frozen.values()}
        days.update(self.replaced.values())
        days.update(self.rater.boundaries(first, self.through))
        days.update(p.effective_from for p in self.facts.claim_policies)
        for s in streams:
            days.update(basis_changes(first, self.through, s.year))
        return days

    def _own_days(self, s: _Stream) -> set[date]:
        """Days a value may change for one stream: its start, stop, keep, suspensions and step."""
        days = {s.begin, s.end, *self._notice_days(s)}
        days.update(d for d in (s.stops.stop, s.stops.keep_from, s.step_from) if d is not None)
        for a, b in s.stops.suspends:
            days.update((a, b + ONE_DAY))
        if s.step_from is not None:
            for a, b in map(
                rules.delay_interval, rules.of_kind(self.events, "judicial_delay", s.item.id)
            ):
                days.update((a, b + ONE_DAY))
        return days

    def _notice_days(self, s: _Stream) -> set[date]:
        """Days a later notice extends what a notice-started stream on a loan bears."""
        assert self.conventions is not None  # noqa: S101
        return {d + timedelta(days=self.conventions.first_day_offset) for d in s.notices}

    def _stopped_notes(self, streams: Sequence[_Stream]) -> None:
        for s in streams:
            if s.stops.stop is not None and s.stops.stop < self.end:
                self._note(
                    "stopped", s.item.id, s.component, s.stops.stop, ",".join(s.stops.reasons)
                )
            if (
                s.stops.keep_from is not None
                and s.stops.keep_rate != s.rate
                and any(
                    x.kept and (x.item_id, x.component) == (s.item.id, s.component)
                    for x in self.lines
                )
            ):
                # L622-28's loan exception kept the contract rate only: the late margin is not
                # computed after the opening — the conservative default, « à vérifier » (review
                # round 1, LAW-2; Cass. com. 16 juin 2021, 20-13.989; OQ-58)
                self._note("margin_not_counted", s.item.id, s.component, s.stops.keep_from)

    # -- limitation (M3-06; M3b-4: R312-35) -------------------------------------------------------

    def _limitation(self) -> list[limitation.LimitationDate]:
        def anchor(name: str, item: Item, after: date | None) -> date | limitation.Unknown | None:
            if name == "item.due_date":
                return item.due_date
            if name == "item.issue_date":
                return item.issue_date
            if name in ("acceleration", "non_payment_after_termination"):
                return self._termination(item, after)
            if name == "first_unregularised_incident_computed":
                return self._first_incident(item, after)
            return None  # pragma: no cover - the schema closes the vocabulary

        return limitation.dates(
            self.content.get("limitation", ()),
            self.items,
            self.events,
            anchor,
            rules.refs,
            forclusion=self._forclusion_of,
        )

    def _first_incident(self, item: Item, after: date | None) -> date | limitation.Unknown | None:
        """The professional loan's prescription anchor (OQ-107): the first unregularised incident
        read on the loan's table, as the consumers' forclusion reads it (`_incident`).
        `limitation.Unknown` where one may have come unread: on any day without a table, on one put
        in place while we serviced the loan (the instalments of the one before it are not recorded),
        or where our opening owes more than the instalments of a table put in place carry; from the
        reading's `since`, before the acceleration, when it was cut before it read one (the table
        replaced by one not recorded — a table due first on a replacement's day is read as replaced,
        founder question 39 —, the file hors calcul, our servicing ended). One that starts again
        after an event reads what falls due from that day on."""
        if max(self.start, after or date.min) < max(self._table_since(item), default=date.min):
            return limitation.Unknown(date.min)
        read = self._incident(item, after, strict=False)
        if isinstance(read, _Unread):
            return limitation.Unknown(read.since or date.min)
        if read is not None and read.incident == date.min:
            return limitation.Unknown(date.min)
        return read.incident if read is not None else None

    def _termination(self, item: Item, after: date | None) -> date | None:
        """The loan's own acceleration, or the file's, any source (it makes a limitation earlier,
        never later): never another loan's."""
        return min(
            (
                e.date
                for e in rules.of_kind(self.events, "acceleration", item.id)
                if after is None or e.date > after
            ),
            default=None,
        )

    def _tape_replacements(self, item: Item) -> list[Event]:
        """The replacements the seller's tape alone reports, in date order (noted, never read: brief
        B8): one on the day of a recorded replacement of its kind is that agreement, recorded with
        its document (review round 9)."""
        recorded = {(e.kind, e.date) for e in self._replacements(item)}
        return sorted(
            (
                e
                for e in self.events
                if e.source == "tape"
                and e.kind in REPLACEMENTS
                and limitation.concerns(e, item)
                and (e.kind, e.date) not in recorded
            ),
            key=lambda e: (e.date, e.id),
        )

    def _tape_floor(self, item: Item) -> Event | None:
        """Review round 8 (new:first-instalment-bound-trusts-a-table-after-a-tape-rescheduling): the
        latest replacement the seller's tape alone reports (never read: brief B8) dated on or before
        the recorded table's first due date. The table recorded may then be the one it put in place
        (or, rebuilt from the contract, the one it replaced before its first instalment), so the
        days before it are on a table our data do not read: under OQ-120's default (the tape
        restarts nothing) an incident there may have started the forclusion — its start, or whether
        it ran out, is not read. Asked only on the table in force from the restart read (`lo ==
        after`): a rescheduling of the tape before it makes it the second, measures of the tape by
        its day make the file hors calcul, so no floor is needed (review round 9)."""
        lines = self.schedule_of.get(item.id, [])
        if not lines:
            return None
        found = [e for e in self._tape_replacements(item) if e.date <= lines[0].due_date]
        return found[-1] if found else None

    @contextmanager
    def _reading(self, item: Item, *, put: bool) -> Iterator[None]:
        """Read the loan's table as put in place by the replacement of its first due date (`put`),
        or as replaced by it on its first day (review round 7)."""
        if put:
            self.put_in_place.add(item.id)
        try:
            yield
        finally:
            self.put_in_place.discard(item.id)

    def _stop(self, item: Item) -> tuple[date, str] | None:
        """The day nothing of the loan is computed from, and why: the file hors calcul, our
        servicing ended, or, from our start, the loan's own contract outside the pack's span
        (`_coverage`; found on M3b-3's final head, whose loans have each their own: read past our
        start, where its interest is not posted, its first incident came out later)."""
        stops = (
            (self.frozen, "hors_calcul"),
            (self.facts.servicing_end, "servicing_end"),
            (self.item_frozen.get(item.id), "outside_coverage"),
        )
        return min(((d, why) for d, why in stops if d), key=lambda x: x[0], default=None)

    def _reading_ends(self, item: Item) -> dict[str, date]:
        """Each bound of the day the incident is read on: through, the day before the loan's first
        acceleration, before its schedule's replacement, before nothing of it is computed
        (`_stop`)."""
        ends = {"through": self.through}
        first_acc = self._termination(item, None)
        _lo, hi = self._window(item)
        if first_acc is not None:
            ends["acceleration"] = first_acc - ONE_DAY
        if hi is not None:
            ends["replaced"] = hi - ONE_DAY
        stop = self._stop(item)
        if stop is not None:
            ends[stop[1]] = stop[0] - ONE_DAY
        return ends

    def _reading_end(self, item: Item) -> date:
        return min(self._reading_ends(item).values())

    def _paid_on(self, r: CashResult) -> date:
        """The day a cash event pays an instalment, for the forclusion (M3b-4 review round 1, ENG-2,
        ENG-3): a bank payment's booking date, the day it is credited on our account (Cass. 1re
        civ. 23 juin 1993: « […] le virement ne vaut paiement que lorsqu'il a été effectivement
        réalisé par l'inscription de son montant au compte du bénéficiaire […] »; the figures read
        the earlier of its two dates, brief B4), any other's own date — never our start for one
        made before it (brief B2)."""
        event = self.cash_by_id.get(r.cash_id)
        if event is None:
            return r.date  # pragma: no cover - every result is of a cash event of the facts
        return self._credited_on(event)

    @staticmethod
    def _credited_on(c: CashEvent) -> date:
        """A bank payment's booking date, else the event's (`_paid_on`)."""
        return c.booking if c.kind == "payment" and c.booking is not None else c.date

    def _never_paid(self, r: CashResult) -> bool:
        """A payment returned by `through` never paid its instalment (OQ-118; CA Paris 26 oct. 2023:
        a debit not backed by funds does not « repousser artificiellement le point de départ du
        délai de forclusion »), but for what the bank left of it (`_incident_arrears`); one returned
        after it is not returned yet."""
        return r.returned_on is not None and r.returned_on <= self.through

    def _opened(self, item: Item) -> dict[str, int]:
        """The loan's balances our opening shows, by component: on our start, an instalment due that
        day included, before any payment."""
        if item.id not in self.opened:
            read = {c: self.balance_at((i, c), self.start) for i, c in self.moves if i == item.id}
            for r in self.cash:
                if r.date <= self.start < (r.returned_on or date.max):
                    for x in r.lines:
                        if x.item_id == item.id:
                            read[x.component] += x.amount_minor
            self.opened[item.id] = read
        return self.opened[item.id]

    def _interest_booked(self, item: Item) -> dict[int, tuple[int, int]]:
        """The contract's interest the run booked, by instalment, and what a credit of that interest
        leaves of it: our opening's, then what a correction takes off it beyond what was owed, or
        gives back, from that day on, off the credit still left."""
        if (item.id, self.booked_by) in self.interest:
            return self.interest[item.id, self.booked_by]
        [c] = ARREARS_INTEREST
        credits = [(self.start, max(-self._opened(item).get(c, 0), 0))]
        for on, added in self._corrections(item, self.through) if item.id in self.corrected else ():
            after = self._before_payments(item, c, on)
            credits.append((on, max(-after, 0) - max(added.get(c, 0) - after, 0)))
        booked, left = {}, 0  # the credit left
        for p in self.points:  # in the order they fell due
            if p.item_id == item.id:
                while credits and credits[0][0] < p.date:
                    left += credits.pop(0)[1]
                covered = min(left, p.amount_minor)
                left -= covered
                booked[p.seq] = (p.amount_minor, p.amount_minor - covered)
        self.interest[item.id, self.booked_by] = booked
        return booked

    @contextmanager
    def _as_imputed(self, item: Item, read: _Read, paid: date) -> Iterator[_Read]:
        """The reading of what a payment made by `paid` was imputed on (`_returned_notes`): on the
        eve of the first correction booked after it, which it paid nothing of, with what the reading
        day knows (`known`), as if none was booked since."""
        since = [on for on, _added in self._corrections(item, read.day) if on > paid]
        self.booked_by = paid
        try:
            yield replace(read, day=since[0] - ONE_DAY, known=read.day) if since else read
        finally:
            self.booked_by = date.max

    def _corrections(self, item: Item, day: date) -> list[tuple[date, dict[str, int]]]:
        """What the corrections booked on the loan since our start sum to, by day until `day`, by
        component (`booked_by`: `_as_imputed`)."""
        by_day: dict[date, dict[str, int]] = {}
        for d in self.facts.deltas:
            if d.item_id == item.id and self.start < d.date <= min(day, self.booked_by):
                of = by_day.setdefault(d.date, {})
                of[d.component] = of.get(d.component, 0) + d.amount_minor
        return sorted(by_day.items(), key=lambda x: x[0])

    def _before_payments(self, item: Item, component: str, on: date) -> int:
        """What the loan owes of a component on `on`, its corrections booked, before that day's
        payments: one that paid a correction came after it."""
        return self.balance_at((item.id, component), on) + sum(
            x.amount_minor
            for r in self.cash
            if r.date == on and r.returned_on != on
            for x in r.lines
            if (x.item_id, x.component) == (item.id, component)
        )

    def _due(self, item: Item, floor: date | None, day: date) -> list[ScheduleLine]:
        """The loan's instalments due by `day`, from `floor` on when there is one, each with the
        interest it may have unpaid: due from our start on, what the run booked of it
        (`_interest_booked`: none of an interest the client does not claim, or that an admissibility
        stopped), whatever our opening owes, which holds none of it; due before, its own. A month
        the table suspends, 0,00 due, is no instalment: nothing of it can be unpaid."""
        booked = self._interest_booked(item)
        return [
            x if x.due_date < self.start or x.seq in booked else replace(x, interest_minor=0)
            for x in self.schedule_of[item.id]
            if x.due_date <= day and (floor is None or x.due_date >= floor) and _asks(x)
        ]

    def _asked_since(self, item: Item, due: Sequence[ScheduleLine], day: date) -> int:
        """What the instalments of `due` fallen due after `day` ask for, each whole."""
        booked = self._interest_booked(item)
        return sum(x.capital_minor + booked.get(x.seq, (0, 0))[1] for x in due if x.due_date > day)

    def _booked_late(self, item: Item, day: date) -> dict[str, int]:
        """What corrections add to the loan, by component, once nothing of it is read any more: from
        the acceleration on, or once the file is hors calcul, our servicing ended or the table
        replaced. Read on the last day read, after its payments (M3b-3's fix round 6 on the stack:
        left unread, the acceleration started the period, maybe later than the instalment the sum is
        of), less what was taken back since; none on another `day`."""
        if self.booked_by < date.max or day != self._reading_end(item):
            return {}
        late: dict[str, int] = {}
        for d in self.facts.deltas:
            if d.item_id == item.id and max(day, self.start) < d.date <= self.through:
                late[d.component] = late.get(d.component, 0) + d.amount_minor
        return {c: x for c, x in late.items() if x > 0}

    def _incident_arrears(  # noqa: PLR0913 - the loan, its table, the day and what is read unpaid
        self,
        item: Item,
        lines: Sequence[ScheduleLine],
        day: date,
        *,
        back: Collection[str] | None = None,
        unpaid: Collection[str] = (),
        late: bool = False,
        read: date | None = None,
        before: bool = False,
        beside: int = 0,
        ahead: bool = False,
    ) -> int:
        """The instalments' sums unpaid at the end of `day`: the loan's balances (the opening
        standing in for a day before our start, the estimate), less every payment allocated by
        then that had not paid on `day` (made after it: ENG-2, ENG-3), that was returned (it never
        paid its instalment: OQ-118; all those returned, or those `back` names) or that `unpaid`
        names (which instalments a payment was imputed on, review round 2); `late`, with the late or
        legal interest our opening owes and what corrections added to it or took off it since, less
        what the payments paid of such an interest from then on, before what ran since. On the last
        day read, with what corrections add once nothing is read any more (`_booked_late`). Of a
        payment the bank took back in part, the ledger returns every allocation, then allocates
        again what is left: credited on the payment's day and never gone since, what the loan has of
        it by `through` paid from that day, in the order the payment did (`_imputed`), up to what
        the loan had of it on `day` (new:forclusion-reads-a-partly-returned-payment-as-never-paid);
        only the rest never paid.
        Allocated again once the file is hors calcul, it is in no entry of the run: the file's only
        debt has it; of several, which one is not read (none of it: claims less). A day before the
        one the reading ends on, `read`, is read with what that one knows: a payment returned by
        then never paid, and what is allocated by then, a step of a payment or what the bank left of
        one, pays from the day it was credited, what was unpaid then `beside` what a correction of
        `day` adds. `before`: what was unpaid before the payments of `day` itself, and what is
        booked late. What a payment brought beyond what was due the day it was credited pays none
        of the instalments fallen due since (OQ-108: the earlier start, claims less; `_paid_ahead`);
        `ahead`: it does, what the run imputes on nothing included."""
        corrected, paid_by = item.id in self.corrected, day - ONE_DAY if before else day
        last = max(read or day, day, self.start)
        sums = partial(self._sums_unpaid, item, lines, last=last, back=back, unpaid=unpaid)
        more = self._booked_late(item, day) if corrected and not before else {}
        owed, since, *_early = sums(day, paid_by=paid_by, more=more, late=late)
        left = owed - min(since, max(owed - beside, 0))
        if ahead:
            return left - sum(r.remainder_minor for r in self._beyond_due(day))
        return max(left, owed - since + self._paid_ahead(item, paid_by, sums, late=late))

    def _beyond_due(self, day: date) -> list[CashResult]:
        """The payments credited by `day` that the run imputes on nothing, whole or in part, but
        those the bank took back."""
        return [
            r
            for r in self.cash
            if r.kind != "netting" and r.remainder_minor > 0 and r.date <= max(day, self.start)
            if self._paid_on(r) <= day and not self._never_paid(r)
        ]

    def _paid_ahead(
        self, item: Item, day: date, sums: Callable[..., tuple[int, int, int, int]], *, late: bool
    ) -> int:
        """What the payments credited by `day` paid beyond what was due the day they were, on any of
        these days at the most: the ledger allocates on our start what was credited before it, and
        on a later day a step of a payment or what the bank left of one, on what is due by then.
        Before our start, an interest our opening owes may be of the instalments fallen due since,
        and a late one have run since."""
        most, opened = 0, self._opened(item)
        credited = {self._paid_on(r) for r in self.cash}
        if all(self._paid_on(r) == r.date for r in self.cash):
            return 0
        for on in sorted(d for d in credited if d <= day):
            known = on >= self.start
            owed, since, early, others = sums(on, paid_by=on, more={}, late=late and known)
            if not known:
                own = {x.due_date: x.interest_minor for x in self._due(item, on, self.start)}
                own.pop(on, None)
                booked = own.pop(self.start, 0)
                owed -= booked + min(
                    sum(own.values()), sum(max(opened.get(c, 0), 0) for c in INCIDENT_INTEREST)
                )
                owed -= others if late else 0
            most = max(most, min(since - owed, early + (others if late else 0)))
        return most

    def _sums_unpaid(  # noqa: PLR0913 - the loan, its table, the days and what is read unpaid
        self,
        item: Item,
        lines: Sequence[ScheduleLine],
        day: date,
        *,
        last: date,
        paid_by: date,
        back: Collection[str] | None,
        unpaid: Collection[str],
        more: Mapping[str, int],
        late: bool,
    ) -> tuple[int, int, int, int]:
        """`_incident_arrears`' sums: what the loan owes at the end of `day` less what the payments
        allocated by then paid of it; what those allocated since, by `last`, paid of the
        instalments; and what the ones allocated after `day` itself — on our start, for a day before
        it — paid of the instalments, then of a late or legal interest."""
        at = max(day, self.start)
        balances = {
            c: self.balance_at((item.id, c), at) + more.get(c, 0)
            for c in ("principal", *INCIDENT_INTEREST)
        }
        owed = balances["principal"] - sched.capital_after_last_due(lines, day)
        owed += sum(max(balances[c], 0) for c in INCIDENT_INTEREST)
        others = [  # by day: what a correction adds, what it or a payment takes off, booked late
            (d.date, 0 if d.amount_minor > 0 else 1, d.component, d.amount_minor)
            for d in (self.facts.deltas if late else ())
            if d.item_id == item.id and d.component in OTHER_INTEREST and self.start < d.date <= at
        ]
        others += [(at, 2, c, more[c]) for c in OTHER_INTEREST if c in more]
        since = early = on_others = 0
        imputed = self._imputed(item, at, last, paid_by=paid_by, back=back, unpaid=unpaid)
        for on, c, amount, paid in imputed:
            if c in OTHER_INTEREST:
                others.append((on, 1, c, -paid))
                on_others += paid if on > day else 0
                continue
            early += paid if on > day else 0
            if on > at:  # allocated since, by the day the reading ends on
                since += paid
            else:
                owed += amount - paid
        if late:
            left = {c: max(self._opened(item).get(c, 0), 0) for c in OTHER_INTEREST}
            for _day, _order, c, amount in sorted(others):  # each apart
                left[c] = max(left[c] + amount, 0)
            owed += sum(left.values())
        return owed, since, early, on_others

    def _imputed(  # noqa: PLR0913 - the loan, the days, and what is read unpaid
        self,
        item: Item,
        at: date,
        last: date,
        *,
        paid_by: date,
        back: Collection[str] | None,
        unpaid: Collection[str],
    ) -> Iterator[tuple[date, str, int, int]]:
        """The instalments' sums and the other interest that the payments allocated by `last` were
        imputed on, but one whose return by `at` is in the balances too: the day, the component, the
        amount, and what of it was paid by `paid_by` (`_incident_arrears`). What the bank left of a
        payment paid them in the order the payment did, the costs and indemnities in their place.
        One taken back by `last` paid nothing: what the bank left then, allocated again, did."""
        left: dict[str, int] = {}
        for r in self.cash:
            gone = self._never_paid(r)
            returned = max(r.returned_on or r.date, r.date) if gone else date.max
            if returned <= at or r.date > last:
                continue
            pays = returned > last and self._paid_on(r) <= paid_by and r.cash_id not in unpaid
            payment = None
            if pays and gone and (back is None or r.cash_id in back):
                payment = readings.key(self.cash_by_id[r.cash_id])
                if payment not in left:
                    left[payment] = self._left(item, payment)
            for x in r.lines:
                if x.item_id != item.id:
                    continue
                paid = x.amount_minor if pays else 0
                if payment is not None:
                    paid = min(left[payment], paid)
                    left[payment] -= paid
                if x.component in ("principal", *INCIDENT_INTEREST, *OTHER_INTEREST):
                    yield r.date, x.component, x.amount_minor, paid

    def _left(self, item: Item, payment: str) -> int:
        """What the loan has on `through` of a payment the bank took back, allocated again since,
        whichever sum it pays then; out of the run, when it is the file's only debt."""
        left = sum(
            x.amount_minor
            for r in self.cash
            if not self._never_paid(r) and readings.key(self.cash_by_id[r.cash_id]) == payment
            for x in r.lines
            if x.item_id == item.id
        )
        return left + (self._outside(payment) if len(self.items) == 1 else 0)

    def _outside(self, payment: str) -> int:
        """What the file has of a payment on `through` that the run does not impute: allocated from
        the day the file is hors calcul on (`allocation_outside_engine`)."""
        if self.frozen is None:
            return 0
        return sum(
            c.amount_minor
            for c in self.facts.cash
            if readings.key(c) == payment
            and self.frozen <= c.date <= self.through
            and (c.returned_on is None or c.returned_on > self.through)
        )

    def _unpaid_at_most(
        self,
        item: Item,
        lines: Sequence[ScheduleLine],
        due: Sequence[ScheduleLine],
        day: date,
        arrears: Callable[..., int],
    ) -> list[tuple[date, int]]:
        """What each instalment of `due` (`_due`) may have unpaid at most, the last due
        first, those with nothing left out: by component, the sums our opening shows unpaid
        (`_spread`); each instalment due since, whole; and a sum a correction adds since, read the
        day it is booked — or the last day read (`_booked_late`) — as our opening would show it,
        beside what was unpaid by then (`arrears`, the oldest paid first, with what the day the
        reading ends on knows), before that day's payments."""
        by_then, opened = min(self.start, day), self._opened(item)
        capital = opened.get("principal", 0) - sched.capital_after_last_due(lines, by_then)
        interest = sum(max(opened.get(c, 0), 0) for c in INCIDENT_INTEREST)
        unpaid: _Unpaid = {}
        self._spread(unpaid, capital, interest, [x for x in due if x.due_date <= by_then])
        booked = self._interest_booked(item)
        since = {
            x.due_date: (x.capital_minor, booked.get(x.seq, (0, 0))[1])
            for x in due
            if x.due_date > by_then
        }
        corrected = self._added(item, day) if item.id in self.corrected else ()
        for on, before, more_capital, more_interest in corrected:
            unpaid = {d: x for d, x in since.items() if d <= on} | unpaid
            more = more_capital + more_interest
            left = arrears(on, before=before, beside=more) - more
            ahead = max(-left, 0)  # by then, a capital paid ahead of the table
            for d in sorted(unpaid, reverse=True):
                kept = min(max(left, 0), sum(unpaid[d]))
                left -= kept
                of_capital = min(unpaid[d][0], kept)  # the interest is paid first
                unpaid[d] = (of_capital, kept - of_capital)
            by_day = [x for x in due if x.due_date <= on]
            self._spread(unpaid, more_capital - ahead, more_interest, by_day)
        unpaid = since | unpaid
        return [(d, sum(unpaid[d])) for d in sorted(unpaid, reverse=True) if any(unpaid[d])]

    @staticmethod
    def _spread(unpaid: _Unpaid, capital: int, interest: int, due: Sequence[ScheduleLine]) -> None:
        """Adds to `unpaid` (by due date: capital, interest) sums that no record gives an
        instalment, as the payments made pay the oldest first: the capital is of the last
        instalments' capital, the interest of the last ones' own — the contract's or the seller's
        declared one, read as instalments' —, as far as neither is unpaid yet. A capital below
        nothing is paid ahead of the table: it covers what is owed of the last ones first."""
        ahead, capital = max(-capital, 0), max(capital, 0)
        for x in reversed(due):
            if not capital and not interest:
                return
            c, i = unpaid.get(x.due_date, (0, 0))
            of_capital = min(x.capital_minor - c, capital)
            of_interest = min(max(x.interest_minor - i, 0), interest)
            capital, interest = capital - of_capital, interest - of_interest
            covered = min(ahead, of_interest)
            ahead -= covered
            unpaid[x.due_date] = (c + of_capital, i + of_interest - covered)

    def _added(self, item: Item, day: date) -> list[tuple[date, bool, int, int]]:
        """What the corrections booked since our start add to the loan's instalments' sums, by day
        until `day`, before that day's payments; then what those booked late do, after them
        (`_booked_late`): of its capital, of its interest (beyond a credit of the same interest)."""
        out = []
        for on, added in self._corrections(item, day):
            interest = 0
            for c in INCIDENT_INTEREST:
                after = self._before_payments(item, c, on)
                interest += max(after, 0) - max(after - added.get(c, 0), 0)
            out.append((on, True, max(added.get("principal", 0), 0), max(interest, 0)))
        if late := self._booked_late(item, day):
            at, interest = max(day, self.start), 0
            for c in late.keys() & {*INCIDENT_INTEREST}:
                owed = self.balance_at((item.id, c), at)
                interest += max(owed + late[c], 0) - max(owed, 0)
            out.append((day, False, late.get("principal", 0), interest))
        return out

    @staticmethod
    def _oldest_unpaid(owed: int, most: Iterable[tuple[date, int]]) -> date | None:
        """The oldest of the instalments `most` (the last due first, with what each may have unpaid)
        that `owed` still covers in part, the payments having paid the oldest first; `date.min` when
        it is more than they carry; None when nothing is owed."""
        if owed <= 0:
            return None
        for due_date, unpaid in most:
            owed -= unpaid
            if owed <= 0:
                return due_date
        return date.min

    def _walk(  # noqa: PLR0913 - the loan, its table, the floor, the day and what is read unpaid
        self,
        item: Item,
        lines: Sequence[ScheduleLine],
        floor: date | None,
        day: date,
        *,
        back: Collection[str] | None = None,
        unpaid: Collection[str] = (),
        beyond: date | None = None,
        known: date | None = None,
        ahead: bool = False,
    ) -> date | None:
        """The first instalment unpaid at the end of `day`, the consumers' forclusion's first
        unregularised incident (C. conso R312-35) and the professional prescription's (OQ-107)
        alike (ADR-0015 « on M3b-3's final head »): always a due date of the schedule, on or
        after `floor` (the restart that put the table in place: every instalment of that table comes
        after the agreement, its first too when it falls on the agreement's day — review round 6,
        the earlier start, claims less, OQ-113; since review round 7 only in the reading that the
        replacement of the table's first due date put it in place, `_reading`), never a cash date.

        The payments received since our start are imputed on the oldest instalments (CA Paris 26
        oct. 2023 « […] les règlements qui sont effectués s'imputent sur les échéances les plus
        anciennes […] »), each from the day it was credited, never when the bank took it back
        (`_incident_arrears`): the oldest instalment the sums unpaid still cover, walking back from
        the last due. What our opening owes is read both ways, the earlier date kept (it claims
        less; OQ-121): by component (`_unpaid_at_most`: a capital short on eight instalments and one
        month's interest start on the eighth); and as one sum, its late or legal interest included,
        unpaid on the last instalments, each whole — with no such interest, never the earlier of the
        two, so not walked. A sum a correction adds since is read as our opening's, the day it is
        booked, or the last day read when nothing is read any more by then (`_booked_late`). When
        the sums unpaid are more than the instalments carry: `beyond`, or the window's first
        instalment (none due: `beyond`, or None). `known`: `_Read`'s, `day` by default."""
        due = self._due(item, floor, known or day)
        arrears = partial(
            self._incident_arrears,
            item,
            lines,
            back=back,
            unpaid=unpaid,
            read=known or day,
            ahead=ahead,
        )
        since = self._asked_since(item, due, day) if known else 0
        owed = partial(arrears, day, beside=-since)
        most = self._unpaid_at_most(item, lines, due, day, arrears)
        first = self._oldest_unpaid(owed() + since, most)
        if any(d.item_id == item.id and d.component in OTHER_INTEREST for d in self.facts.deltas):
            booked, by_part = self._interest_booked(item), dict(most)
            whole = [  # what a correction adds takes the place of a credit of its interest too
                (
                    x.due_date,
                    max(
                        x.capital_minor + booked.get(x.seq, (0, x.interest_minor))[1],
                        by_part.get(x.due_date, 0),
                    ),
                )
                for x in reversed(due)
            ]
            as_one = self._oldest_unpaid(owed(late=True) + since, whole)
            first = min(as_one, first or as_one) if as_one is not None else first
        if first is None or first > date.min:
            return first
        return beyond or (due[0].due_date if due else None)

    def _incident(  # noqa: PLR0911 - one exit per outcome
        self, item: Item, after: date | None, *, strict: bool = True
    ) -> _Read | _Unread | None:
        """The first unregularised incident after `after` (a restart; None: the contract's), read
        on its last day (through, or before the acceleration, the schedule's replacement, hors
        calcul). `strict` (a forclusion): the schedule recorded must be the one in force after
        `after`; and a reading after a restart that ends before through and the acceleration (the
        file hors calcul or the table replaced) without an incident cannot say there was none; and
        without a schedule nothing is read (review round 3: `schedule_missing`, never « no
        incident »). Review round 8: a reading cut before through without an incident (the table
        replaced, the file hors calcul, our servicing ended) says so in every reading — the base
        reading, the professional prescription's (new:professional-prescription-start-from-a-cut-
        reading) —, with the earliest day its incident can fall on (`since`: the cut's day for a
        table replaced, else the table's next due date), the acceleration after it possibly later;
        none when no instalment falls due after the cut or the acceleration comes on or before that
        day; and a forclusion's table after a replacement the tape alone reports is not read
        (`_tape_floor`)."""
        lines = self.schedule_of.get(item.id, [])
        if not lines:
            return _Unread("schedule_missing")
        lo, hi = self._window(item)
        stop = self._stop(item)
        if strict and after is not None and stop is not None and stop[0] <= after:
            return _Unread(stop[1])
        if strict and lo != after:
            return _Unread("not_recorded")
        tape = self._tape_floor(item) if strict else None
        if tape is not None:
            return _Unread("tape", tape.date, tape.kind)
        ends = self._reading_ends(item)
        end = min(ends.values())
        floor = max((d for d in (lo, after) if d is not None), default=None)
        # the professional prescription's: of a table a replacement put in place, what our opening
        # owes beyond its instalments may be the one before's (OQ-121: no date); a forclusion that a
        # restart starts again (R312-35) never starts before that table's first
        beyond = date.min if not strict and after is None and self._table_since(item) else None
        found = self._walk(item, lines, floor, end, beyond=beyond)
        if found is not None:
            return _Read(found, end, floor)
        binding = [k for k, d in ends.items() if d == end]
        if hi is not None and hi in self._table_since(item):
            # fix round 3 on the stack: the table may be its replacement's own, imported before that
            # fact was recorded or due first on its day — the days before it on a table not
            # recorded: never « none », which would let the acceleration before it start the
            # forclusion, maybe later (a prescription's start: `_first_incident`)
            return _Unread(next((k for k in binding if k in CUTS), "replaced"), hi)
        if "through" in binding:
            return None
        # review round 8: cut before through — the first incident, if any, falls on or after
        # `since`: the cut's day for a table replaced (the new table's first instalment may fall
        # on it), else the next due date of the table still in force; none when no instalment
        # falls due after the cut, or when the acceleration comes on or before `since` (it then
        # starts the period whatever follows: a reading cut by the acceleration itself too)
        cause = binding[0]
        since = self._next_due(item, lines, end, floor)
        first_acc = self._termination(item, None)
        if since is None or (first_acc is not None and first_acc <= since):
            return None
        return _Unread(cause, since)

    def _next_due(
        self, item: Item, lines: Sequence[ScheduleLine], end: date, floor: date | None
    ) -> date | None:
        """The earliest day an incident on or after `floor` can be dated after `end` on the table in
        force: its next instalment's due date (`_asks`), never past its replacement (the new
        table's may fall on that day)."""
        _lo, hi = self._window(item)
        since = max(end + ONE_DAY, floor or date.min)
        later = [x.due_date for x in lines if x.due_date >= since and _asks(x)]
        return min([*later, *([hi] if hi is not None else [])], default=None)

    def _acquired(  # noqa: PLR0911, PLR0912 - one exit per outcome
        self, rule: Mapping[str, Any], item: Item, after: date | None, before: date
    ) -> _Acquired | _Unread | None:
        """The forclusion running before `before` (a restart), if its two years ran out by then, on
        the days our records cover (the incident read at each day a payment, a return, an opening or
        a due date may move it): a restart never revives it (OQ-112, conservative). When a recorded
        court claim interrupted it (C. civ. 2241), whether it was acquired depends on the instance's
        end and outcome (2242, 2243), which no event records: the claim is returned with it, never
        « acquired » (review round 2, LAW-2). Never acquired before two years from the contract's
        date (no instalment falls due before it). What the schedule recorded cannot say is said
        (review round 1, LAW-3; review round 2: a restart before our start whose own table is the
        one recorded too; review round 5: any restart on or before our start, no day of ours
        preceding it), never read as « no incident ». Review round 7
        (new:pre-start-bound-counts-from-the-restart-not-its-first-instalment): before our start,
        the two years run from the first
        instalment of the table in force after `after` (`lo == after`: every line of it on or
        after `after`), the earliest incident `_walk` can date — never from `after` itself. Review
        round 8 (new:first-instalment-bound-trusts-a-table-after-a-tape-rescheduling): from the
        first instalment only when the table is known to be the one in force from `after` — a
        restart's, read on its own table, or, before any restart, the contract's own, rebuilt from
        its terms —, and never after a replacement the tape alone reports by its first due date
        (`tape`); an imported table names no agreement (founder question 19): before any restart,
        from the contract's date (`contract_before_start`)."""
        period = rule["period"]
        contract = self.facts.contract_date
        if contract is not None and before <= limitation.add_period(contract, period):
            return None
        lines = self.schedule_of[item.id]  # `_forclusion_start` reads none without a schedule
        lo, hi = self._window(item)
        if lo != after:
            return _Unread("not_recorded")
        tape = self._tape_floor(item)
        if tape is not None:
            return _Unread("tape", tape.date, tape.kind)
        if before <= self.start:
            # review round 5 (new:pre-start-restart-keeps-opening-estimate): no day of ours precedes
            # the restart — the opening (after it) read on the table before it is no reading of
            # those days (brief C: the opening estimate only when no restart precedes our start),
            # and the contract more than two years old at it, the forclusion may have run out.
            # Review round 6 (new:second-pre-start-restart-reason-wrong): after a restart read on
            # its own table, the forclusion cannot have run out within two years, only the first
            # incident after that restart is unread. Review round 7: the two years run from the
            # first instalment of the table in force (the contract's, or that restart's), the
            # earliest incident the walk dates, never from the restart's own day; within them, a
            # first restart is read as one of a contract at most two years old (the top bound).
            # Review round 8: the contract's table only when rebuilt from its terms — an imported
            # one may be another agreement's: the two years run from the contract's date, more
            # than two years before `before` here (the top bound), or unknown when not recorded
            if after is None and not lines[0].rebuilt:
                return _Unread("contract_before_start", contract)
            earliest = next((x.due_date for x in lines if _asks(x)), lines[0].due_date)
            if before <= limitation.add_period(earliest, period):
                return None if after is None else _Unread("incident_before_start", earliest)
            return _Unread("before_start", earliest)
        first = max(self.start, after + ONE_DAY) if after is not None else self.start
        if first >= before:
            return None  # nothing between two restarts
        days = {first}
        days.update(x.due_date for x in lines if first <= x.due_date < before)
        for r in self.cash:
            days.update(
                d
                for d in (r.date, self._paid_on(r), r.returned_on)
                if d is not None and first <= d < before
            )
        days.update(d.date for d in self.facts.deltas if first <= d.date < before)
        end = self._reading_end(item)
        if first <= end < before and self._booked_late(item, end):
            days.add(end)
        stop, why = self._stop(item) or (date.max, "")
        days.update(d for d in (hi, stop) if d is not None and first <= d < before)
        ordered = sorted(days)
        interrupts = rule.get("interrupted_by", ())
        for k, day in enumerate(ordered):
            if hi is not None and day >= hi:
                return _Unread("replaced")
            if day >= stop:
                return _Unread(why)
            following = ordered[k + 1] if k + 1 < len(ordered) else before
            found = self._walk(item, lines, after, day)
            if found is None:
                continue
            expiry = limitation.add_period(found, period)
            # running at the end of its last day (CPC 641, 642 al. 1): acquired from the next,
            # unless a recorded court claim interrupted it (2241-2243: then our records cannot say)
            if following - ONE_DAY >= expiry:
                claims = limitation.interruptions(found, period, self.events, interrupts, item)
                return _Acquired(_Read(found, day, after), expiry, claims[0] if claims else None)
        return None

    def _acceleration_state(self, item: Item, day: date) -> str:
        """Whether the loan's first acceleration (dated `day`) is the one the run counts, one known
        from the tape only, or one it does not count (review round 1, UI-2)."""
        out = self.outcomes.get(item.id)
        if out is not None and out.state == readings.COUNTED and out.date == day:
            return "counted"
        on_day = [e for e in rules.of_kind(self.events, "acceleration", item.id) if e.date == day]
        return "tape" if all(e.source == "tape" for e in on_day) else "not_counted"

    def _restarts(self, rule: Mapping[str, Any], item: Item) -> list[Event]:
        """R312-35's restarts of the loan, each noted when it has none: the first rescheduling
        only (CA Paris 1er déc. 2022: never one after another, the seller's included — ENG-4) and
        each plan or measures decision, recorded with their document, before the first
        acceleration (Cass. 1re civ. 1er oct. 2014). The tape's are noted, never read (brief B8,
        OQ-113)."""
        named = set(rule.get("restart_after", ()))
        first_acc = self._termination(item, None)
        taped = [e for e in self._tape_replacements(item) if e.kind in named]
        for e in taped:
            self._note("forclusion_tape_fact", item.id, None, e.date, e.kind)
        tape_rescheduling = next((e.date for e in taped if e.kind == "rescheduling"), None)
        restarts: list[Event] = []
        rescheduled = False
        for e in self._replacements(item):
            if e.kind not in named:
                continue
            if e.kind == "rescheduling":
                if rescheduled:
                    self._note("forclusion_second_rescheduling", item.id, None, e.date, e.kind)
                    continue
                rescheduled = True
                if tape_rescheduling is not None and tape_rescheduling < e.date:
                    detail = f"{e.kind}:tape"
                    self._note("forclusion_second_rescheduling", item.id, None, e.date, detail)
                    continue
            if first_acc is not None and e.date >= first_acc:
                state = self._acceleration_state(item, first_acc)
                detail = f"{e.kind}:{first_acc.isoformat()}:{state}"
                self._note("forclusion_restart_after_acceleration", item.id, None, e.date, detail)
                continue
            restarts.append(e)
        return restarts

    def _forclusion_start(self, rule: Mapping[str, Any], item: Item) -> date | None:
        """A forclusion's start with R312-35's restarts (M3b-4, plan docs/design/m3b-4-plan.md
        §5.1, §11): the earlier of the first unregularised incident and the acceleration; then, in
        date order, the first rescheduling and each plan or measures decision (« […] le premier
        incident non régularisé intervenu après le premier aménagement ou rééchelonnement conclu
        entre les intéressés ou après adoption du plan conventionnel de redressement […] »),
        recorded with their document, only before the loan's first acceleration (Cass. 1re civ.
        1er oct. 2014), until the forclusion is acquired (OQ-112) or may be (a court claim's
        instance: review round 2, founder question 17): each moves the start to the first incident
        after it, read on the schedule it put in place — when that is not the schedule recorded,
        the earlier start stays only when it is an incident read before the restart (the first
        after it is later: claims less, founder question 12 a), and the card says so; else (no
        incident read before it, the acceleration after it: claims more) no date (review round 4);
        when the start itself cannot be read, no date is given (founder question 13), never a later
        one — without a schedule too (review round 3), whatever the restarts. Review round 7
        (new:contract-table-replaced-on-its-first-due-date-read-as-put-in-place): a replacement
        dated on the recorded table's first due date, recorded before its import, may have put it in
        place or replaced it on its first day (`_same_day`): the start is read both ways, and a date
        given only when both readings give it — never as they stand (read as replaced, no instalment
        of the table precedes its replacement, so no incident after it is dated; read as put in
        place, the days before it are on a table not recorded) —, else none, the note naming the
        date conflict (`same_day`)."""
        restarts = self._restarts(rule, item)
        if item.id not in self.schedule_of or not self._same_day(item):
            return self._start_read(rule, item, restarts)
        readings_: list[tuple[date | None, list[Note]]] = []
        for put in (False, True):
            kept, self.notes = self.notes, []
            try:
                with self._reading(item, put=put):
                    start = self._start_read(rule, item, restarts)
            finally:
                written, self.notes = self.notes, kept
            readings_.append((start, written))
        (start, written), (other, also) = readings_
        if start is not None and start == other:
            self.notes.extend(n for n in written if n in also)
            return start
        _lo, day = self._window(item)
        kind = next(e.kind for e in self._replacements(item) if e.date == day)
        detail = self._unread_detail(kind, _Unread("same_day"), None)
        self._note("forclusion_start_unread", item.id, None, day, detail)
        return None

    def _start_read(
        self, rule: Mapping[str, Any], item: Item, restarts: Sequence[Event]
    ) -> date | None:
        """`_forclusion_start` on the window of the reading being made (`_window`)."""
        first_acc = self._termination(item, None)
        base = self._incident(item, None)
        if isinstance(base, _Unread) and base.cause == "schedule_missing":
            # review round 3 (new:before-start-note-without-schedule): no table, no incident read
            # before or after any restart — no date, never the acceleration's, nor a restart's note
            # saying its table was read (founder question 13 a); review round 4: `_restarts` above
            # still notes what reads no table (the tape's, a second rescheduling, one after the
            # acceleration), each true without a schedule too
            self._note("forclusion_start_unread", item.id, None, None, base.cause)
            return None
        unread = base if isinstance(base, _Unread) else None
        read = base if isinstance(base, _Read) else None
        start = (
            None
            if unread
            else min(
                (d for d in (read.incident if read else None, first_acc) if d is not None),
                default=None,
            )
        )
        after: date | None = None
        prev: Event | None = None
        for e in restarts:
            acquired = self._acquired(rule, item, after, e.date)
            if isinstance(acquired, _Unread):
                detail = self._unread_detail(e.kind, acquired, prev)
                self._note("forclusion_start_unread", item.id, None, e.date, detail)
                return None
            if acquired is not None:
                detail = f"{e.kind}:{acquired.expiry.isoformat()}"
                if acquired.claim is None:
                    self._note("forclusion_restart_after_acquired", item.id, None, e.date, detail)
                else:
                    # review round 2 (LAW-2; founder question 17 a): maybe acquired, maybe not
                    detail += f":{acquired.claim.isoformat()}"
                    self._note("forclusion_restart_during_instance", item.id, None, e.date, detail)
                # the forclusion acquired, or maybe acquired, runs from its own incident: the
                # earlier start, never a later one (claims less)
                read, start, unread = acquired.read, acquired.read.incident, None
                break
            found = self._incident(item, e.date)
            if isinstance(found, _Unread):
                # review round 4 (new:kept-start-is-a-later-acceleration): R312-35 al. 2 starts
                # it at the first incident after the restart, unread; an incident read before the
                # restart is earlier (kept: claims less), the acceleration after it may be later
                # (claims more), a start not read is none: no date then, the note says so
                kept = read is not None
                detail = f"{e.kind}:{found.cause}:{'kept' if kept else 'none'}"
                if found.cause == "tape" and found.since is not None:
                    # review round 8: which fact of the tape, after the restart, may have put the
                    # table recorded in place
                    detail += f":{found.since.isoformat()}:{found.kind}"
                self._note("forclusion_restart_unread", item.id, None, e.date, detail)
                if not kept:
                    return None
                break
            if e.date < self.start:
                # review round 2: only a contract at most two years old at the restart gets here
                # (`_acquired`), so the forclusion cannot have been acquired before it; review round
                # 3: and only with the restart's own table read (`found`: a schedule, `lo` the
                # restart)
                contract = self.facts.contract_date
                detail = f"{e.kind}:{contract.isoformat() if contract else ''}"
                self._note("forclusion_restart_before_start", item.id, None, e.date, detail)
            read = found if isinstance(found, _Read) else None
            unread = None
            start = min(
                (
                    d
                    for d in (read.incident if read else None, self._termination(item, e.date))
                    if d is not None
                ),
                default=None,
            )
            after, prev = e.date, e
        if unread is not None:
            self._base_unread_note(item, unread)
            return None
        if read is not None and start == read.incident:
            self._returned_notes(item, read)
            self._ahead_note(item, read)
        return start

    def _base_unread_note(self, item: Item, unread: _Unread) -> None:
        """The note of a start before any restart that cannot be read: the table recorded put in
        place by a recorded replacement (`not_recorded`, dated on it) or maybe by one the tape alone
        reports (`tape`, review round 8, dated on it); or the reading cut before it read an incident
        (review round 8, new:professional-prescription-start-from-a-cut-reading: the table replaced
        by one not imported, the file hors calcul, our servicing ended —
        `forclusion_incident_unread` dated on the cut, never the acceleration after it, which may
        come later than that incident)."""
        if unread.cause == "tape":
            detail = self._unread_detail(str(unread.kind), unread, None)
            self._note("forclusion_start_unread", item.id, None, unread.since, detail)
            return
        if unread.cause in CUTS:
            _lo, hi = self._window(item)
            day = hi if unread.cause == "replaced" else (self._stop(item) or (None,))[0]
            detail = unread.cause
            if unread.cause == "replaced":
                cut = next(e for e in self._replacements(item) if e.date == hi)
                detail += f":{cut.kind}"
            self._note("forclusion_incident_unread", item.id, None, day, detail)
            return
        lo, _hi = self._window(item)
        put = next((e for e in self._replacements(item) if e.date == lo), None)
        kind = put.kind if put is not None else "rescheduling"
        self._note("forclusion_start_unread", item.id, None, lo, f"{kind}:{unread.cause}")

    def _unread_detail(self, kind: str, unread: _Unread, prev: Event | None) -> str:
        """`forclusion_start_unread`'s detail for a restart: its kind and the cause; a restart on or
        before our start (`before_start`, review round 5; `incident_before_start`, review round 6)
        adds the date the two years run from — the first instalment of the table in force before it
        (review round 7, never the earlier restart's own day), on the contract's own table or a
        restart's — and, after an earlier restart read on its own table, that restart's date and
        kind. Review round 8: `contract_before_start` (an imported table, before any restart) adds
        the contract's date (none when not recorded); `tape` the tape's replacement's date and
        kind."""
        detail = f"{kind}:{unread.cause}"
        if unread.cause == "tape":
            return f"{detail}:{unread.since.isoformat() if unread.since else ''}:{unread.kind}"
        if unread.since is not None:
            detail += f":{unread.since.isoformat()}"
            if prev is not None:
                detail += f":{prev.date.isoformat()}:{prev.kind}"
        return detail

    def _forclusion_of(self, rule: Mapping[str, Any], item: Item) -> date | None:
        """The forclusion's start of a loan (`_forclusion_start`); review round 5
        (new:forclusion-note-on-non-loan-items): R312-35's first unregularised incident is read on a
        loan's table, so a line the replay does not read as a loan (`_loans`: neither a loan
        principal nor a line with a table of its own — a judgment head, an instalment line) gets no
        date, and its note says so — never « le tableau d'amortissement du prêt manque », whose
        import (loan principals only) it cannot take."""
        if item.kind != "loan_principal" and item.id not in self.schedule_of:
            self._note("forclusion_start_unread", item.id, None, None, "not_a_loan")
            return None
        return self._forclusion_start(rule, item)

    def _returned_notes(self, item: Item, read: _Read) -> None:
        """OQ-118 on the card (review round 1, UI-6), when the returns move the date: each payment
        returned after the reading day, noted on the instalments it was imputed on (review round 2)
        — from the oldest unpaid when it paid, the payments counted by the reading day taken in
        the order of the days they paid (CA Paris 26 oct. 2023 « […] les règlements qui sont
        effectués s'imputent sur les échéances les plus anciennes […] »): its first instalment is
        the note's date, its last one (when another) comes third in the detail. A payment allocated
        in steps is one, where the first is (M3b-3 review round 12). Of one the bank took back in
        part, the instalments what the loan no longer has was imputed on: the last it paid. A
        correction booked after it was none of what it paid (`_as_imputed`)."""
        lines = self.schedule_of[item.id]
        if self._walk(item, lines, read.floor, read.day, back=()) == read.incident:
            return
        at = max(read.day, self.start)
        gone = {  # taken back by the reading day
            r.cash_id
            for r in self.cash
            if self._never_paid(r) and max(r.returned_on or r.date, r.date) <= at
        }
        # what had paid by the reading day, a later return not read yet (the world it was read in)
        paid = sorted(
            (
                (self._paid_on(r), k, r)
                for k, r in enumerate(self.cash)
                if r.date <= at
                and r.cash_id not in gone
                and self._paid_on(r) <= read.day
                and any(x.item_id == item.id for x in r.lines)
            ),
            key=lambda t: (t[0], t[1]),
        )
        whole: dict[str, list[tuple[date, CashResult]]] = {}
        for paid_on, _k, r in paid:
            whole.setdefault(readings.key(self.cash_by_id[r.cash_id]), []).append((paid_on, r))
        payments = list(whole.values())
        for n, entries in enumerate(payments):
            paid_on, r = entries[0]
            if r.returned_on is None or not self._never_paid(r):
                continue
            ours = {q.cash_id for _d, q in entries}
            later = {q.cash_id for x in payments[n + 1 :] for _d, q in x}
            arrears = partial(self._incident_arrears, item, lines, read.day)
            if arrears(back=ours) == arrears(back=()):
                continue  # it paid no instalment, or the loan has again all it had of it
            by = max(d for on, q in entries for d in (on, q.date))
            for last_booked in (by, read.day):  # with the corrections since if it paid but them
                with self._as_imputed(item, read, last_booked) as a:
                    first = self._walk(
                        item, lines, a.floor, a.day, back=ours, unpaid=later, known=a.known
                    )
                    if first is not None:
                        last = self._last_reached(item, lines, a, (ours, later), first)
                        break
            else:
                continue  # it paid nothing due by the reading day
            on, how = self._taken_back(r, r.returned_on)
            detail = f"{paid_on.isoformat()}:{on.isoformat()}"
            if last != first or how:
                detail += f":{last.isoformat() if last != first else ''}"
            self._note(
                "forclusion_returned_payment", item.id, None, first, detail + (how and f":{how}")
            )

    def _ahead_note(self, item: Item, read: _Read) -> None:
        """OQ-108 on the card: what the payments brought beyond what was due the day each was
        credited pays no instalment fallen due since, here (`_paid_ahead`) nor in the figures; said
        when it moves the start: on the instalment read as unpaid, the payments' own days."""
        lines = self.schedule_of[item.id]
        if self._walk(item, lines, read.floor, read.day, ahead=True) == read.incident:
            return
        early = [r for r in self.cash if self._paid_on(r) < r.date and self._paid_on(r) <= read.day]
        made = {self.cash_by_id[r.cash_id].days()[0] for r in (*early, *self._beyond_due(read.day))}
        days = ":".join(d.isoformat() for d in sorted(made))
        self._note("forclusion_paid_ahead", item.id, None, read.incident, days)

    def _taken_back(self, r: CashResult, back: date) -> tuple[date, str]:
        """How the payment of `r`, returned on `back`, left our account by `through`, for the card:
        whole that day (no word); in part, some of it left (`part`; `unread` when the run does not
        say which of the file's debts has it, `_outside`); or in several times (`steps`), from the
        first day."""
        payment = readings.key(self.cash_by_id[r.cash_id])
        entries = [c for c in self.facts.cash if readings.key(c) == payment]
        waits = next((p for p in self.facts.pending if p.id == payment), None)
        left = [x for x in readings.left(entries, waits) if x[0] <= self.through]
        if left[-1][1] > 0:
            return back, "unread" if len(self.items) > 1 and self._outside(payment) else "part"
        return (left[1][0], "steps") if len(left) > 2 else (back, "")

    def _last_reached(
        self,
        item: Item,
        lines: Sequence[ScheduleLine],
        read: _Read,
        paid: tuple[set[str], set[str]],
        first: date,
    ) -> date:
        """The last instalment due by the reading day a payment was imputed on, its first being
        `first` (the oldest unpaid before it) and `paid` its allocations and those of the payments
        after it: the oldest unpaid after it if it paid part of that one, else the instalment
        before, of those unpaid before it; the last of these if nothing stayed unpaid."""
        ours, later = paid
        day, known = read.day, read.known or read.day
        after = self._walk(item, lines, read.floor, day, back=(), unpaid=later, known=known)
        if after == first:
            return first
        due = self._due(item, read.floor, known)
        arrears = partial(self._incident_arrears, item, lines, back=(), read=known)
        most = self._unpaid_at_most(item, lines, due, day, partial(arrears, unpaid=ours | later))
        if after is not None:
            since = self._asked_since(item, due, day)
            left = sum(unpaid for d, unpaid in most if d >= after)
            if arrears(day, unpaid=later, beside=-since) + since < left:
                return after  # it paid part of it
        return max((d for d, _unpaid in most if after is None or d < after), default=first)

    # -- the result --------------------------------------------------------------------------------

    def result(self) -> Replay:
        if not self.blocked:
            self.run()
        # the limitation's own notes (M3b-4) before the notes are taken
        dated = tuple(self._limitation()) if not self.blocked else ()
        posting = self._posting_dates()
        balances = {k: v for k, v in sorted(self.cur.items()) if v != 0}
        if self.blocked:
            for d in sorted(self.facts.deltas, key=lambda d: (d.date, d.item_id, d.component)):
                if d.date <= self.through:
                    balances[(d.item_id, d.component)] = (
                        balances.get((d.item_id, d.component), 0) + d.amount_minor
                    )
        version_ids = tuple(sorted(str(p.version_id) for p in self.packs))
        return Replay(
            account_id=self.facts.account_id,
            through=self.through,
            conventions=self.conventions,
            pack_version_ids=version_ids,
            computable=not self.blocked,
            frozen_from=None if self.blocked else self.frozen,
            lines=tuple(sorted(self.lines, key=lambda x: (x.item_id, x.component, x.start))),
            schedule_interest=tuple(sorted(self.points, key=lambda x: (x.item_id, x.date, x.seq))),
            charges=tuple(sorted(self.charges, key=lambda x: (x.date, x.item_id, x.component))),
            capitalisations=tuple(sorted(self.caps, key=lambda x: (x.date, x.item_id))),
            cash=tuple(self.cash),
            statuses=tuple(
                sorted(
                    self.statuses,
                    key=lambda s: (s.state, s.reason, s.item_id or "", s.component or ""),
                )
            ),
            notes=tuple(
                sorted(
                    self.notes,
                    key=lambda n: (
                        n.code,
                        n.item_id or "",
                        n.component or "",
                        n.date or date.min,
                        n.detail,
                    ),
                )
            ),
            limitation=dated,
            balances=balances,
            posting_dates=posting,
            inputs_hash=hashing.inputs_hash(
                facts=self.facts,
                packs=self.packs,
                rows=self.rater.rows_read,
                conventions=self.conventions,
                through=self.through,
                known_at=self.known_at,
                engine=ENGINE_VERSION,
                calendar=self.calendar_read,
            ),
        )

    def _posting_dates(self) -> tuple[date, ...]:
        """Design §9.1: a function of recorded facts only; never after `through` nor before the
        start."""
        days: set[date] = {self.start}
        days.update(c.date for c in self.cash)
        days.update(d for c in self.cash if (d := c.returned_on) is not None)
        days.update(c.date for c in self.charges if not c.held)
        days.update(c.date for c in self.caps)
        days.update(self.facts.close_dates)
        days.update(o.start for o in self.facts.owners)
        if self.facts.servicing_end is not None:
            days.add(self.facts.servicing_end)
        return tuple(sorted(d for d in days if self.start <= d <= self.through))


__all__ = [
    "ENGINE_VERSION",
    "CapitalisationLine",
    "CashResult",
    "ChargeLine",
    "Note",
    "PointLine",
    "Replay",
    "SegmentLine",
    "Status",
    "replay",
]
