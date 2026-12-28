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
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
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
from collectoo_worker.engine.packs import COMPONENTS, NO_CAPITALISATION, REGIME_WHITELIST, Pack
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
    #: asks (« à enregistrer avec sa pièce »): never read, never said again (review round 3)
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
        return readings.Outcome(readings.NOT_STARTED, notes=notes)


def replay(  # noqa: PLR0913 - every input of a replay, all but the facts by keyword
    facts: Facts,
    packs: Sequence[Pack],
    book: RateBook,
    *,
    through: date,
    known_at: datetime | None = None,
    conventions: Conventions | None = None,
    working_day: Callable[[date], bool] | None = None,
) -> Replay:
    return _Run(facts, packs, book, through, known_at, conventions, working_day).result()


#: The arrears a notice claims are the contract's (M3b-3 plan §5.2): the capital due and the
#: schedule's interest échu, never the late interest or a charge.
ARREARS_INTEREST = ("contractual_interest",)
#: The interest échu the seller declares at our start (EU 3.10), whose instalment the file does not
#: say: an instalment's a notice claims, or none's (review round 9, `_Run._probe` reads both).
SELLER_INTEREST = "accrued_interest"


def _first_clear(owed: Callable[[int], int], top: int) -> int:
    """The least share, 0 to `top`, that leaves nothing of `owed`, which never rises with it; `top`
    when none does."""
    return min(bisect_left(range(top + 1), True, key=lambda x: owed(x) <= 0), top)


# One imputation's outcomes, each with the least share `x` of the seller's interest that gives it
# (`_Arrears`): two that differ, differ for some share — not only when one outcome is missing.
type Steps = tuple[tuple[str, int], ...]


class _Reading(NamedTuple):
    """What one probe replay gives: by each imputation of the payments and credits (`_Arrears`), its
    outcomes for each reading of the seller's declared interest, and the first payment the order of
    the file's debts counts from."""

    ways: tuple[tuple[Steps, ...], tuple[Steps, ...]]
    contested: str | None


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
        # by it — whole, and never twice, when the bank took back a part of it since
        # (`readings.in_time`)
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
        return self._oldest(x, self.read, self._made_before())

    def _oldest_left(self, x: int) -> int:
        return self._oldest(x, self.at, self._in_place(self.at))

    def _oldest(self, x: int, day: date, money: Sequence[CashResult]) -> int:
        """What is unpaid on `day` of the notice's instalments, each payment of `money` paying what
        of them was due and unpaid when it was booked; a netting, only what it was set against."""
        paid = 0
        for r in money:
            amount = (
                self._on(r, ("principal", *self.interest))
                if r.kind == "netting"
                else r.amount_minor
                - sum(line.amount_minor for line in r.lines if line.item_id != self.item.id)
            )
            paid += max(min(amount, self._unpaid(x, r.date) - paid), 0)
        return self._unpaid(x, day) - paid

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
        after = sum(x.capital_minor for x in self.lines if self.receipt < x.due_date <= day)
        posted = sum(
            p.amount_minor
            for p in self.run.points
            if p.item_id == self.item.id
            and p.component in ARREARS_INTEREST
            and self.receipt < p.date <= day
        )
        due = max(balances["principal"] - sched.capital_after_last_due(self.lines, day), 0)
        return due - min(after, due), sum(balances[c] for c in self.interest) - posted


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
        brings: Mapping[str, int] | None = None,
    ) -> None:
        check_facts(facts)
        self.facts = facts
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
        # a reading's replay: the debts each payment pays, one after the other (`debts`), what it
        # brings in all, and the first payment short of what it could pay, from which their order
        # counts
        self.orders: Mapping[str, debts.Order] = orders or {}
        self.brings: Mapping[str, int] = brings or {}
        self.contested: str | None = None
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
        self.future: dict[Key, list[tuple[date, int]]] = {}  # non-engine deltas, by date
        self.schedule_stops: dict[tuple[str, str], rules.Stops] = {}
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

    def _hors_calcul(self, faults: Sequence[rules.InputFault]) -> date | None:
        """The day the file is hors calcul from, if any: the pack's or the universal causes, or
        an input outside the pack's `allowed` values (M3b-1) from the servicing start; the
        earliest, the pack's causes first on a tie."""
        found = rules.hors_calcul(self.content, self.facts, self.events)
        causes = [(found[0], found[1], "")] if found else []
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
        return self._decide(covered)

    def _pending_notes(self) -> None:
        """Money pending is in no figure (brief B3): one note per money (review round 1, ENG-7),
        led by the loan whose undetermined acceleration it may change (UI-7); the card counts
        them, refused direct payments included."""
        for p in sorted(self.facts.pending, key=lambda p: (p.days(), p.id)):
            detail = f"{p.state}:{p.id}"
            items: list[str | None] = [*sorted(self.pending_deciding.get(p.id, ()))]
            for item_id in items or [None]:
                self._note("payment_pending", item_id, None, p.days()[0], detail)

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
            recorded = [
                e
                for e in rules.of_kind(self.events, "acceleration", i.id)
                if self.frozen is None or e.date < self.frozen  # hors calcul by then: not read
            ]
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
                        st.justified.append((e.date, e.id))
                    order.append((e.date, i.id, e.id, i, e, why))
        days: dict[tuple[date, str], list[tuple[Item, Event, str | None]]] = {}
        for day, iid, _eid, item, acc, why in sorted(order, key=lambda x: x[:3]):
            days.setdefault((day, iid), []).append((item, acc, why))
        for (day, iid), group in days.items():
            st = loans[iid]
            if st.final is not None:
                continue  # decided: its later days are not read
            read: list[tuple[str, readings.Outcome, date | None]] = []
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
        read: Sequence[tuple[str, readings.Outcome, date | None]],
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
        counted = [o for _i, o, _l in read if o.state == readings.COUNTED]
        undetermined = [(o, last) for _i, o, last in read if o.state == readings.UNDETERMINED]
        if counted:
            st.final, st.at = counted[0], day
            return
        if undetermined:
            details = sorted({o.detail for o, _l in undetermined})
            first = next(o for o, _l in undetermined if o.detail == details[0])
            also = tuple((readings.UNDETERMINED, day, d) for d in details[1:])
            st.final, st.at = replace(first, also=also), day
            for _o, last in undetermined:
                if last is not None:
                    self._deciding(item, last)
            return
        for acc_id, out, _l in read:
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
    ) -> tuple[readings.Outcome, date | None]:
        """Every reading of the notice's delay, each replayed from the file's own dates, and the
        last day of the delay whose readings decide — the money pending by it may change an
        undetermined outcome (UI-7) — or None when no reading is made (no schedule, or another
        loan's acceleration undetermined: no money pending changes it).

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
            return readings.Outcome(readings.UNDETERMINED, detail="schedule_missing"), None
        unreceived = rules.unreceived_notice(notice, self.events, self.requires, item.id)
        if unreceived is not None:
            # read both ways whatever this notice's readings give (review round 6, founder
            # question 33): undetermined until its receipt is recorded, no money pending changes it
            sent = rules.sent_on(unreceived).isoformat()
            return (
                readings.Outcome(readings.UNDETERMINED, detail=f"other_notice_no_receipt:{sent}"),
                None,
            )
        own, deciding, spent = self._read_delay(item, acc.date, loans, receipt, last, 0)
        if own.state != readings.COUNTED:
            return own, deciding
        notes = list(own.notes)
        first: tuple[readings.Outcome, date | None] | None = None
        others = rules.expired_notices(
            acc, notice, self.events, self.requires, item.id, self._delay_day
        )
        for other in others:
            got = rules.received_on(other)
            end = rules.delay_last_day(other, self.requires, self._delay_day)
            assert got is not None and end is not None  # noqa: S101 - expired_notices
            notes += [n for n in self._extension(other) if n not in notes]
            out, day, used = self._read_delay(item, acc.date, loans, got, end, spent)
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
                return found, end
            if out.state == readings.UNDETERMINED and first is None:
                detail = f"{out.detail},{readings.other_notice(got, end)}"
                first = (readings.Outcome(readings.UNDETERMINED, detail=detail), day)
        if first is not None:
            return replace(first[0], notes=tuple(notes)), first[1]
        return replace(own, notes=tuple(notes)), deciding

    def _read_delay(  # noqa: PLR0913, PLR0917 - the loan, its acceleration, a notice's delay
        self,
        item: Item,
        day: date,
        loans: Mapping[str, _Loan],
        receipt: date,
        last: date,
        spent: int,
    ) -> tuple[readings.Outcome, date | None, int]:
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
                None,
                0,
            )
        # each payment at its own date, never as paid on our start (review round 10)
        cash = [self._own_date(c) for c in self.facts.cash]
        notes: list[tuple[str, date | None, str]] = []
        for entries in readings.moves(cash).values():
            days = readings.moved(entries, last)
            if days:
                shown = ",".join(d.isoformat() for d in days)
                notes.append(("payment_moved", min(c.days()[0] for c in entries), shown))
        found = readings.uncertain(
            cash,
            self.facts.pending,
            last,
            several_loans=len(self.loans) > 1,
            start=self.start,
            receipt=receipt if last >= self.start else None,
        )
        if isinstance(found, readings.Outcome):
            return replace(found, notes=tuple(notes)), last, 0
        results, n, made = self._probes(
            list(readings.readings(cash, found)), item, receipt, last, decided, spent
        )
        if results is None:
            # beyond this acceleration's probe budget (review round 1, PERF-1; round 2: each
            # acceleration's, never spent by another's readings; round 5: its other notices'
            # readings included): not counted, claims less
            out = readings.Outcome(
                readings.UNDETERMINED,
                detail=f"readings_beyond_budget:{spent + n}",
                notes=tuple(notes),
            )
            return out, last, made
        # the day a reading finding nothing due read the arrears: its receipt, or our start when
        # received before it — a delay ended before our start leaves the receipt (review round 7)
        seen = max(receipt, self.start) if last >= self.start else receipt
        out = readings.combine(
            [
                frozenset(outcome for steps in way for outcome, _share in steps)
                for orders in results
                for read in orders
                for way in read.ways
            ],
            found,
            day,
            last,
            receipt,
            seen,
            imputation=any(r.ways[0] != r.ways[1] for orders in results for r in orders),
            several_debts=any(r.ways != orders[0].ways for orders in results for r in orders),
            in_delay=any(receipt <= d <= last for c in cash for d in (c.date, *c.days()))
            or any(receipt <= d <= last for u in found for on in u.on for d in on),
        )
        if out.state == readings.REGULARISED:
            # nothing due: the day the arrears were read too, its receipt or our start (round 6)
            read = f":{max(receipt, self.start).isoformat()}" if out.nothing_due else ""
            out = replace(out, detail=receipt.isoformat() + read)
        return replace(out, notes=tuple(notes)), last, n

    def _deciding(self, item: Item, last: date) -> None:
        """The money pending by `last` may change `item`'s undetermined acceleration (UI-7)."""
        cash = [self._own_date(c) for c in self.facts.cash]
        for p, _on in readings.pending_by(cash, self.facts.pending, last, self.start):
            self.pending_deciding.setdefault(p.id, set()).add(item.id)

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

    def _own_date(self, c: CashEvent) -> CashEvent:
        """`c` on the day a notice's delay reads it at (`CashEvent.made_on`; review round 10,
        new:pre-start-payment-in-a-delay-ended-before-our-start-read-at-our-start): one taken back
        since (« désimputé ») is live no day, there either."""
        day = c.made_on(self.start)
        return replace(c, date=day, returned_on=c.returned_on if c.undone_on is None else day)

    def _probes(  # noqa: PLR0913, PLR0917 - as `_read_delay`, its readings' cash
        self,
        plan: Sequence[Sequence[CashEvent]],
        item: Item,
        receipt: date,
        last: date,
        decided: Mapping[str, readings.Outcome],
        spent: int,
    ) -> tuple[list[list[_Reading]] | None, int, int]:
        """Each reading of `plan` replayed in every order of the file's debts that may change it
        (`debts`), within the acceleration's budget — else None —, the replays they take (at least)
        and those made. Every planned reading is read, so the card names each outcome and what
        decides it (review round 7), an `unknown` one before them or not (round 9: an imputation
        only another reading gives). An order is read only where the first leaves a payment short
        of the debts it could pay: elsewhere every order pays the same."""
        n = len(plan)
        if spent + n > readings.PROBE_BUDGET:
            return None, n, 0
        orders = [self._debts(cash, item, receipt, last) for cash in plan]
        out = [
            [self._probe(cash, item, receipt, last, decided, o.first(), o.brings())]
            for cash, o in zip(plan, orders, strict=True)
        ]
        made = n
        more: list[list[dict[str, debts.Order]]] = []
        for (r,), o in zip(out, orders, strict=True):
            others = [] if r.contested is None else o.others(r.contested)
            if others is None:  # more than the budget, not counted
                return None, readings.PROBE_BUDGET - spent + 1, made
            more.append(others)
            n += len(others)
        if spent + n > readings.PROBE_BUDGET:
            return None, n, made
        for reads, cash, others in zip(out, plan, more, strict=True):
            reads += [self._probe(cash, item, receipt, last, decided, order) for order in others]
        return out, n, n

    def _booked_order(self, cash: Sequence[CashEvent], *, probe: bool = False) -> list[CashEvent]:
        """`cash` as the replay books it: by day, on our start what came before it, as posted — in a
        reading, in the order of its own dates (review round 10). The allocations of a payment held
        at once and returned that very day come side by side, where the last one does: they pay what
        the payment would whole, whatever was posted between them."""
        read = probe or self.probe

        def posted(c: CashEvent) -> tuple[date, date, str, str]:
            return max(c.date, self.start), c.date if read else self.start, c.order, c.id

        place = {c.id: posted(c) for c in cash}
        back = [
            c
            for c in cash
            if c.returned_on is not None and c.returned_on <= max(c.date, self.start)
        ]
        for entries in readings.moves(back).values():
            for held in readings.spells(entries):
                place.update(dict.fromkeys((c.id for c in held), posted(held[-1])))
        return sorted(cash, key=lambda c: (place[c.id], posted(c)))

    def _debts(
        self, cash: Sequence[CashEvent], item: Item, receipt: date, last: date
    ) -> debts.Debts:
        """The payments of `cash` made by the delay's last day, with the debts each may pay: those
        it names, the others due on its day (C. civ. 1342-10 « […] d'abord sur les dettes échues
        […] »), and what fell due by our start of the other loans since a payment made before it
        (`_since`). None for a file of one debt; never a netting (what it was set against) nor a
        payment live no day."""
        claimed = max(
            (x.due_date for x in self.schedule_of[item.id] if x.due_date <= receipt),
            default=self.start,
        )

        def early(c: CashEvent) -> bool:
            return c.date < self.start

        whole = {
            c.id: held[0].id
            for entries in readings.moves(cash).values()
            for held in readings.spells(entries)
            for c in held
        }
        payments = [
            debts.Payment(
                c.id,
                tuple(i.id for i in self.items if i.id in c.designation),
                (
                    *(
                        i.id
                        for i in self.items
                        if i.id not in c.designation
                        and (
                            i.id in self.schedule_of
                            or i.due_date is None
                            or i.due_date <= max(c.date, self.start)
                        )
                    ),
                    *(debts.since(i) for i in self.schedule_of if i != item.id and early(c)),
                ),
                ahead=tuple(
                    i.id
                    for i in sorted(self.items, key=lambda i: i.due_date or self.start)[::-1]
                    if i.id in c.designation
                    and i.id not in self.schedule_of
                    and i.due_date is not None
                    and i.due_date > max(c.date, self.start)
                ),
                before_claim=max(c.date, self.start) < claimed,
                returned=c.returned_on is not None and c.returned_on <= last,
                whole=whole.get(c.id, ""),
                amount_minor=c.amount_minor,
            )
            for c in self._booked_order(cash, probe=True)
            if len(self.items) > 1
            and c.kind != "netting"
            and c.date <= last
            and c.returned_on != c.date
        ]
        return debts.Debts(item.id, tuple(payments))

    def _probe(  # noqa: PLR0913, PLR0917 - the reading: its cash, notice and orders
        self,
        cash: Sequence[CashEvent],
        item: Item,
        receipt: date,
        last: date,
        decided: Mapping[str, readings.Outcome],
        orders: Mapping[str, debts.Order],
        brings: Mapping[str, int] | None = None,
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
        run = _Run(
            replace(self.facts, cash=tuple(cash), pending=()),
            self.packs,
            self.book,
            at,
            self.known_at,
            self.given_conventions,
            self.working_day,
            probe=True,
            decided=decided,
            watch=(item.id, max(receipt, self.start)),
            orders=orders,
            brings=brings,
        )
        if run.blocked:
            blocked = (((readings.UNKNOWN, 0),),)
            return _Reading((blocked, blocked), None)
        run.run()
        declared = any(
            d.item_id == item.id and d.component == SELLER_INTEREST for d in self.facts.deltas
        )
        kinds = [ARREARS_INTEREST, (*ARREARS_INTEREST, SELLER_INTEREST)][: 1 + declared]
        ways = [
            _Arrears(run, item, receipt, at, cash, kind).outcomes(known=last >= self.start)
            for kind in kinds
        ]
        packs, oldest = zip(*ways, strict=True)
        return _Reading((packs, oldest), run.contested)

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
        date — is before `contract_date_from`, for a pack applied by contract date (review round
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
        since = coverage.get("contract_date_from")
        whole = self.frozen is not None and self.frozen <= self.start
        if since is not None and self.pack is not None and self.pack.applies_by == "contract_date":
            limit = date.fromisoformat(str(since))
            for i in self.items:
                if (
                    not whole
                    and i.kind == "loan_principal"
                    and i.issue_date is not None
                    and i.issue_date < limit
                ):
                    out[i.id] = self.start
                    self._status("hors_calcul", "outside_coverage", i.id, None, self.start)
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
        """The lowest running sum (≤ 0) of the non-engine deltas dated after `day`: what a later
        credit note takes back (M2b's availability, min over t ≥ D of the running balance)."""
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
        end)."""
        if self.stop_day is not None and day >= self.stop_day:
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
        yet due before the latest notice in force was received (C. civ. 1231-6 « … retard dans le
        paiement … »; OQ-102 default: a sum due on the receipt day itself is not covered); before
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
        one of ours's day): those that end it are each said (`_Loan.outcome`)."""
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

    def _charge_amount(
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
            base = sched.capital_after_last_due(lines, day)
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
        return percent_of(base, pct), base, pct

    # -- capitalisation (design §8.5, OQ-63) -------------------------------------------------------

    def _anniversaries(self, streams: Sequence[_Stream]) -> dict[date, list[_Stream]]:
        cap = self.content.get("capitalisation")
        out: dict[date, list[_Stream]] = {}
        if not isinstance(cap, dict) or self.facts.legal_regime in NO_CAPITALISATION:
            return out  # the validator already refuses it (§7.6 rule 5); never for these regimes
        clause = cap.get("requires_term", "contract_terms.capitalisation_clause")
        if not term(self.facts.contract_terms, clause):
            # capitalisation only with the clause (C. civ. 1343-2 « […] si le contrat l'a prévu
            # […] »):
            # said on the card where interest would bear interest (brief B6: « non » ≠ absent)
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
        item without a schedule."""
        lines = self.schedule_of.get(item.id)
        if not lines:
            return 0
        acc = self.accelerated.get(item.id)
        if acc is not None and acc <= day:
            return 0
        return sched.capital_after_last_due(lines, day)

    def _since(self, slots: Sequence[Slot], made: date) -> list[Slot]:
        """What a reading's payment made on `made`, before our start, may pay: of the file's other
        loans, what fell due since then is a debt of its own (`debts.since`)."""
        out: list[Slot] = []
        for s in slots:
            own = self.watch is None or s.item_id == self.watch[0]
            later = 0 if own else min(self._due_since(s, made), s.available_minor)
            if s.available_minor > later:
                out.append(replace(s, available_minor=s.available_minor - later))
            if later > 0:
                out.append(replace(s, item_id=debts.since(s.item_id), available_minor=later))
        return out

    def _due_since(self, slot: Slot, made: date) -> int:
        """Of what a loan owes at our start, its instalments due after `made`, and what an
        acceleration after it made due."""
        item = self.item_by_id[slot.item_id]
        if slot.component == "principal":
            return self._not_yet_due(item, made) - self._not_yet_due(item, self.start)
        if slot.component == "contractual_interest":
            lines = self.schedule_of.get(item.id, [])
            return sum(x.interest_minor for x in lines if made < x.due_date <= self.start)
        acc = self.accelerated.get(item.id)
        return sum(
            c.amount_minor
            for c in self.charges
            if (c.item_id, c.component) == (item.id, slot.component)
            and not c.held
            and acc is not None
            and acc > made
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
                if cash.date < self.start:
                    capped = self._since(capped, cash.date)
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
        """The payment on the debts of `order`; the first one short of the debts it could pay, with
        all it brings (`debts.Debts.brings`), is `contested`."""
        result, short = self._shared(cash.amount_minor, slots, policy, day, order)
        brings = self.brings.get(cash.id, cash.amount_minor)
        if brings > cash.amount_minor:
            short = self._shared(brings, slots, policy, day, order)[1]
        if short and self.contested is None:
            self.contested = cash.id
        return result

    @staticmethod
    def _shared(
        amount: int, slots: Sequence[Slot], policy: Policy, day: date, order: debts.Order
    ) -> tuple[Allocation, bool]:
        """`amount` on the debts of `order`, one group after the other, then on the rest, in each as
        the pack does, and whether it is short of the debts it could pay."""
        lines: list[Line] = []
        left, short = amount, False
        read = {d for block in order for group in block for d in group}
        rest = tuple({s.item_id for s in slots} - read)
        for block in (*order, (rest,)):
            owed: dict[str, int] = {}
            for s in slots:
                if s.item_id in read and any(s.item_id in group for group in block):
                    owed[s.item_id] = owed.get(s.item_id, 0) + s.available_minor
            short = short or (len(owed) > 1 and 0 < left < sum(owed.values()))
            for group in block:
                now = allocate(left, [s for s in slots if s.item_id in group], policy, as_of=day)
                lines += [replace(x, item_id=debts.debt(x.item_id)) for x in now.lines]
                left = now.remainder_minor
        return Allocation(tuple(lines), left), short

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
        for c in self.facts.cash:
            days.add(max(c.date, self.start))
            if c.returned_on:
                days.add(c.returned_on)
        days.add(self.end)
        return sorted(d for d in days if first <= d <= self.through)

    def run(self) -> None:  # noqa: PLR0912 - the day order of design §8.2, step by step
        for d in sorted(self.facts.deltas, key=lambda d: (d.date, d.amount_minor)):
            self.future.setdefault((d.item_id, d.component), []).append((d.date, d.amount_minor))
        streams = self._streams()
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
                    self._note("allocation_outside_engine", None, None, day, cash.id)
                    continue
                self._allocate(streams, cash, day)
                if cash.returned_on is not None and cash.returned_on <= self.through:
                    if cash.returned_on <= day:
                        back.append(self.cash[-1])
                    else:
                        returns.setdefault(cash.returned_on, []).append(self.cash[-1])
                if after is None or not readings.held_together(cash, after):
                    # a payment's allocations held at once are returned at once, never each before
                    # the next is booked: they pay what the payment would whole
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
        acceleration (design §2.2 #17; the pack's `not_yet_due_capital`): the card says so."""
        for i in self.loans:
            lines = self.schedule_of.get(i.id)
            acc = self.accelerated.get(i.id)
            if (
                not lines
                or (acc is not None and acc <= self.through)
                or self._until(i, self.through)
            ):
                continue
            held = min(
                self.cur.get((i.id, "principal"), 0),
                sched.capital_after_last_due(lines, self.through),
            )
            if held > 0:
                self._note("not_yet_due_capital", i.id, "principal", self.through, str(held))

    def _global_days(self, streams: Sequence[_Stream]) -> set[date]:
        """Days a value may change for every stream: a semester or an owner (rates), a year
        length (D2), a claim-policy version, the servicing start (pre-cut-off base), hors calcul,
        through."""
        first = min([self.start, *(s.begin for s in streams)])
        days = {self.start, self.through, self.end, *self.item_frozen.values()}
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

    # -- limitation (M3-06) ------------------------------------------------------------------------

    def _limitation(self) -> list[limitation.LimitationDate]:
        def anchor(name: str, item: Item, after: date | None) -> date | None:
            if name == "item.due_date":
                return item.due_date
            if name == "item.issue_date":
                return item.issue_date
            if name in ("acceleration", "non_payment_after_termination"):
                # the loan's own acceleration, or the file's: never another loan's
                found = [
                    e.date
                    for e in rules.of_kind(self.events, "acceleration", item.id)
                    if after is None or e.date > after
                ]
                return min(found, default=None)
            if name == "first_unregularised_incident_computed":
                return self._first_incident(item, after)
            return None  # pragma: no cover - the schema closes the vocabulary

        return limitation.dates(
            self.content.get("limitation", ()), self.items, self.events, anchor, rules.refs
        )

    def _first_incident(self, item: Item, after: date | None) -> date | None:
        """The first unregularised payment incident (C. conso R312-35): the schedule's due dates
        where the file owes more than the schedule says, never brought back to zero since (an
        estimate from the opening when the arrears predate our servicing start)."""
        lines = sorted(
            (x for x in self.facts.schedule if x.item_id == item.id), key=lambda x: x.seq
        )
        if not lines:
            return None
        acc = [e.date for e in rules.of_kind(self.events, "acceleration", item.id)]
        stop = min([*acc, self.through + ONE_DAY])
        interest = [c for c, f in COMPONENTS.items() if f == "interest"]

        def arrears(day: date) -> int:
            owed = self.balance_at((item.id, "principal"), day) - sched.capital_after_last_due(
                lines, day
            )
            return owed + sum(max(self.balance_at((item.id, c), day), 0) for c in interest)

        incident: date | None = None
        if after is None and arrears(self.start) > 0:
            opening = self.balance_at((item.id, "principal"), self.start)
            incident = next((x.due_date for x in lines if x.crd_after_minor < opening), self.start)
        checks = sorted(
            {x.due_date for x in lines} | {c.date for c in self.facts.cash},
        )
        for day in checks:
            if day < self.start or day >= stop or (after is not None and day <= after):
                continue
            if arrears(day) > 0:
                if incident is None and day in {x.due_date for x in lines}:
                    incident = day
            else:
                incident = None
        return incident

    # -- the result --------------------------------------------------------------------------------

    def result(self) -> Replay:
        if not self.blocked:
            self.run()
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
            limitation=tuple(self._limitation()) if not self.blocked else (),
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
