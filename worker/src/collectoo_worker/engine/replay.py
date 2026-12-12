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

from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from typing import Any

from collectoo_worker.engine import hashing, l313_3, limitation, readings, rules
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
#: The first unregularised incident's arrears (M3b-4, plan docs/design/m3b-4-plan.md §5.1): the
#: capital due by the schedule, the schedule's interest échu and the seller's declared interest,
#: unpaid — the instalments' own sums, never the late interest or a charge.
INCIDENT_INTEREST = ("contractual_interest", "accrued_interest")
#: The facts that replace a loan's schedule (C. conso R312-35: a rescheduling, a plan or measures):
#: a schedule is never read past its replacement, nor before the one that put it in place.
REPLACEMENTS = ("rescheduling", "surendettement_measures")
#: What cuts a reading of the first unregularised incident before through and the acceleration
#: (`_reading_ends`): the table replaced by one not recorded, the file hors calcul, our servicing
#: ended — after it nothing is read, so no incident read before it is no « none » (review round 8).
CUTS = ("replaced", "hors_calcul", "servicing_end")


@dataclass(frozen=True, slots=True)
class _Unread:
    """What the schedule recorded cannot say, and why (M3b-4 review round 1, UI-4): `not_recorded`
    (the table in force then is not the one recorded), `replaced` (the recorded table was replaced
    by one not recorded), `hors_calcul` or `servicing_end` (nothing is computed from then);
    `before_start` and `incident_before_start` (a restart on or before our start, review rounds 5
    and 6) carry the first due date of the table in force before it, the earliest incident its
    walk can date (review round 7); `same_day` (review round 7) a replacement on the recorded
    table's first due date, read both ways. Review round 8: `contract_before_start` (the contract's
    date the two years run from, the table recorded not known to be the contract's), `tape` (a
    replacement the tape alone reports, `since` its date and `kind` its kind, by the table's first
    due date: the table may be the one it put in place), and a reading cut before it reads an
    incident (`replaced`, `hors_calcul`, `servicing_end`, `since` the earliest day the first
    incident can fall on: the cut's day for a table replaced, else the next due date of the table
    still in force — never « none »)."""

    cause: str
    since: date | None = None
    kind: str | None = None


@dataclass(frozen=True, slots=True)
class _Read:
    """A first unregularised incident read (C. conso R312-35): its due date, the day the arrears
    were read on and the window's floor (the restart it follows, or the replacement that put the
    table in place)."""

    incident: date
    day: date
    floor: date | None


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
    ) -> None:
        check_facts(facts)
        self.facts = facts
        self.packs = packs
        self.book = book
        self.probe = (
            probe  # a reading's replay (readings): accelerations judged by their notice only
        )
        self.given_conventions = conventions
        self.through = through
        self.known_at = known_at
        self.working_day = working_day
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
        #: each loan whose recorded table was replaced by one not recorded, from that day (`_loans`)
        self.replaced: dict[str, date] = {}
        #: the loans whose table, due first on a replacement's day, is being read as the one
        #: that replacement put in place (review round 7, `_windows`: the forclusion and the
        #: prescription's incident are read both ways; the figures, never)
        self.put_in_place: set[str] = set()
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
        self.cash_by_id: dict[str, CashEvent] = {c.id: c for c in facts.cash}

    # -- helpers -----------------------------------------------------------------------------------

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

    def _loans(
        self,
    ) -> tuple[dict[str, list[ScheduleLine]], dict[str, date], dict[str, readings.Outcome]]:
        """Each loan's schedule, the date of its counted acceleration (design §2.2 #17, §8.6 step 1)
        and what was decided of its accelerations (M3b-3, brief B2): only the covered items are
        read (EDC-2)."""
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
            for i in self.loans:
                if i.id not in schedule:
                    # the capital not yet due cannot be told from the arrears: never a guess
                    self._status("blocked", "schedule_missing", i.id, "contractual_interest")
        accelerated: dict[str, date] = {}
        outcomes: dict[str, readings.Outcome] = {}
        for i in covered:
            out = self._decide(i)
            outcomes[i.id] = out
            if out.state == readings.COUNTED and out.date is not None:
                accelerated[i.id] = out.date
            for code, day, detail in out.notes:
                self._note(code, i.id, None, day, detail)
            if out.state == readings.REGULARISED:
                self._note("acceleration_regularised", i.id, None, out.date, out.detail)
            self._delay_note(i, out)
        if self.requires is not None and not self.probe:
            for p in sorted(self.facts.pending, key=lambda p: (p.days(), p.id)):
                # in no figure (brief B3): the card counts them, refused direct payments included
                self._note("payment_pending", None, None, p.days()[0], p.state)
        return schedule, accelerated, outcomes

    def _replaced(self) -> None:
        """M3b-4 review round 5 (new:figures-read-a-replaced-table): a loan's recorded table
        replaced by a recorded rescheduling or measures whose own table is not recorded (the
        schedule's window ends: `_window`) is never read past its replacement, for the figures
        either: nothing more is computed of that loan from that day — its schedule's interest, late
        interest, charges, capitalisation, its accelerations' readings — but the imputation of
        payments on what was due the day before, the capital not yet due then staying held (review
        round 6, `_not_yet_due`) — and the file is provisional, the reason naming the replacement
        (claims less; the table imported, the figures follow it). Nothing is said where nothing is
        computed from that day anyway (hors calcul, servicing ended: measures always are,
        L733-1). Review round 7 (new:contract-table-replaced-on-its-first-due-date-read-as-put-in-
        place): a replacement dated on the recorded table's first due date may have put it in place
        or replaced it on its first day (`_windows`); the figures read it as replaced (claims less:
        nothing more computed from that day), the reason `schedule_same_day_replacement` naming the
        date conflict, never « not imported »."""
        for i in self.loans:
            _lo, hi = self._window(i)
            if hi is None:
                continue
            if self.stop_day is not None and max(hi, self.start) >= self.stop_day:
                continue  # nothing computed from then anyway
            self.replaced[i.id] = hi
            if not self.probe:
                kind = next(e.kind for e in self._replacements(i) if e.date == hi)
                if self._same_day(i) is not None:  # each reason written whole (test_card_wiring)
                    self._status(
                        "provisional", "schedule_same_day_replacement", i.id, None, hi, kind
                    )
                else:
                    self._status("provisional", "schedule_replaced", i.id, None, hi, kind)

    def _delay_note(self, item: Item, out: readings.Outcome) -> None:
        """M3b-4 (Cass. 1re civ. 29 mai 2024; OQ-61): an acceleration the run counts, for a consumer
        regime, carries its notice's delay — the engine never judges it reasonable. Never where
        nothing is computed from it (hors calcul or after the servicing end by then, an item outside
        coverage) nor in a reading's own replay. The notice read is the counted acceleration's own
        (`Outcome.event_id`), never another acceleration's of the same day (review round 1,
        UI-1)."""
        if (
            self.probe
            or self.requires is None
            or self.facts.legal_regime not in DELAY_NOT_ASSESSED_REGIMES
            or out.state != readings.COUNTED
            or out.date is None
            or self._until(item, max(out.date, self.start))
        ):
            return
        acc = next((e for e in self.events if e.id == out.event_id), None)
        if acc is None:
            return
        notice = next((e for e in self.events if e.id == acc.details.get("notice_event_id")), None)
        days = None if notice is None else notice.details.get(self.requires["with"])
        if days is not None:
            self._note("notice_delay_not_assessed", item.id, None, out.date, str(int(days)))

    # -- the acceleration (M3b-3, brief B2; plan docs/design/m3b-3-plan.md §5.2) -----------------

    def _decide(self, item: Item) -> readings.Outcome:  # noqa: PLR0911 - one per outcome
        """Whether `item`'s recorded accelerations count: the first whose notice justifies it and
        every reading of its delay leaves the arrears unpaid; a pack whose acceleration reads no
        notice (and a reading's own replay) takes the first effective one, as before."""
        recorded = rules.of_kind(self.events, "acceleration", item.id)
        if not recorded:
            return readings.Outcome(readings.NOT_STARTED)
        if self.requires is None or self.probe:
            acc = rules.acceleration(self.events, self.requires, item.id)
            if isinstance(acc, Event):
                return readings.Outcome(readings.COUNTED, acc.date, event_id=acc.id)
            if acc.reason == "acceleration_missing":
                return readings.Outcome(readings.MISSING)
            return readings.Outcome(readings.NOT_JUSTIFIED)
        ours = [e for e in recorded if e.source != "tape"]
        if not ours:
            return readings.Outcome(readings.MISSING)
        cause: str | None = None
        regularised: readings.Outcome | None = None
        replaced = self.replaced.get(item.id)
        for acc in ours:
            if self.frozen is not None and acc.date >= self.frozen:
                continue  # hors calcul by then: nothing is computed from it
            if replaced is not None and max(acc.date, self.start) >= replaced:
                # review round 5: its table replaced by one not recorded by then, nothing is
                # computed from it (its readings would read the replaced table's arrears)
                continue
            why = rules.acceleration_cause(acc, self.events, self.requires, item.id)
            if why is not None:
                cause = cause or why
                continue
            out = replace(self._readings(item, acc), event_id=acc.id)
            if out.state in (readings.COUNTED, readings.UNDETERMINED):
                return out
            regularised = regularised or out
        if regularised is not None:
            return regularised
        if cause is None:  # each after the file's hors-calcul date: nothing to compute
            return readings.Outcome(readings.NOT_STARTED)
        return readings.Outcome(readings.NOT_JUSTIFIED, detail=cause)

    def _readings(self, item: Item, acc: Event) -> readings.Outcome:
        """Every reading of the notice's delay, each replayed from the file's own dates."""
        assert self.requires is not None  # noqa: S101 - only for a pack that reads a notice
        notice = next(e for e in self.events if e.id == acc.details.get("notice_event_id"))
        receipt = rules.received_on(notice)
        last = rules.delay_last_day(notice, self.requires)
        assert receipt is not None and last is not None  # noqa: S101 - acceleration_cause
        if item.id not in self.schedule_of:
            return readings.Outcome(readings.UNDETERMINED, detail="schedule_missing")
        # each payment at its own date, never as paid on our start (M3b-4 review round 11)
        cash = [replace(c, date=c.made_on(self.start)) for c in self.facts.cash]
        notes: list[tuple[str, date | None, str]] = []
        for entries in readings.moves(cash).values():
            days = readings.moved(entries)
            if days and min(c.date for c in entries) <= last:
                shown = ",".join(d.isoformat() for d in days)
                notes.append(("payment_moved", min(c.days()[0] for c in entries), shown))
        found = readings.uncertain(
            cash, self.facts.pending, last, several_loans=len(self.loans) > 1
        )
        if isinstance(found, readings.Outcome):
            return replace(found, notes=tuple(notes))
        results = [
            self._probe(reading, item, receipt, last) for reading in readings.readings(cash, found)
        ]
        out = readings.combine(results, found, acc.date, last)
        if out.state == readings.REGULARISED:
            out = replace(out, detail=receipt.isoformat())
        return replace(out, notes=tuple(notes))

    def _probe(self, cash: Sequence[CashEvent], item: Item, receipt: date, last: date) -> str:
        """One reading: the file replayed through the delay's last day (or our start, when the
        delay ends before it) with the money of `cash`, each payment at its own date, there on
        that last day (`readings.in_time`); `paid` when the arrears due at the receipt were paid by
        then, `unknown` when the seller's undated payments before our start decide."""
        at = max(last, self.start)
        # nor is an acceleration after that day, the one being decided first: on our start, its
        # indemnity took the payments (review round 11); an earlier one of the loan did not count
        events = [
            e
            for e in self.events
            if e.kind != "acceleration" or (e.date <= last and not rules.concerns(e, item.id))
        ]
        there = tuple(readings.in_time(cash, last))
        run = _Run(
            replace(self.facts, cash=there, events=tuple(events), pending=()),
            self.packs,
            self.book,
            at,
            self.known_at,
            self.given_conventions,
            self.working_day,
            probe=True,
        )
        if run.blocked:
            return readings.UNKNOWN
        run.run()
        lines = self.schedule_of[item.id]
        due_in = sum(
            x.capital_minor + x.interest_minor for x in lines if receipt < x.due_date <= at
        )
        if run.arrears(item, at) > due_in:
            return readings.UNPAID
        # the delay ended before our start: the opening nets the seller's payments, undated
        return readings.PAID if last >= self.start else readings.UNKNOWN

    def arrears(self, item: Item, day: date) -> int:
        """The loan's arrears at the end of `day`: its capital due by the schedule (never the
        capital not yet due, whatever the acceleration) and its schedule interest échu, unpaid."""
        lines = self.schedule_of.get(item.id, [])
        principal = self.balance_at((item.id, "principal"), day)
        not_due = sched.capital_after_last_due(lines, day) if lines else 0
        due = max(principal - not_due, 0)
        return due + sum(max(self.balance_at((item.id, c), day), 0) for c in ARREARS_INTEREST)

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
        out: dict[str, date] = {}
        first_late = self.content.get("coverage", {}).get("first_late_day_from")
        if first_late is None:
            return out
        assert self.conventions is not None  # noqa: S101
        limit = date.fromisoformat(first_late)
        for i in self.items:
            if (
                i.due_date is not None
                and i.due_date + timedelta(days=self.conventions.first_day_offset) < limit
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
        end, its table replaced by one not recorded)."""
        if self.stop_day is not None and day >= self.stop_day:
            return True
        replaced = self.replaced.get(item.id)
        if replaced is not None and day >= replaced:
            return True  # review round 5: its table replaced by one not recorded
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
        B2), that the counted one does, and one the debtor regularised within its notice's delay
        ends nothing: the loan runs on its schedule."""
        decided = self.outcomes.get(item_id)
        found: list[date] = []
        for u in rule.get("until", ()):
            events = rules.of_kind(self.events, u["event"], item_id)
            if u["event"] == "acceleration" and self.requires is not None and decided is not None:
                if decided.state == readings.COUNTED and decided.date is not None:
                    found.append(decided.date)
                    continue
                if decided.state == readings.REGULARISED:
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
        """Why an acceleration-anchored rule is not computed (each worded on the card, B6)."""
        reason = {
            readings.NOT_JUSTIFIED: "acceleration_not_justified",
            readings.UNDETERMINED: "acceleration_undetermined",
            readings.MISSING: "acceleration_missing",
        }.get(out.state)
        if reason is not None:
            self._status("blocked", reason, item.id, component, detail=out.detail)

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
                self._status("blocked", "schedule_missing", item.id, rule["component"], day)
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
            base = sum(max(self.cur.get((item.id, c), 0), 0) for c in pct_spec["base"])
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
        item without a schedule. Review round 6 (new:payment-after-replacement-imputes-capital-not-
        yet-due): from a replacement whose own table is not recorded (`replaced`), the replaced
        table is read on its eve only — the capital not yet due then stays held, so a payment takes
        only what was due before the replacement and the rest is held (the packs'
        `not_yet_due_capital: held_until_acceleration`; an acceleration on or after the replacement
        is never judged, `_decide`, so it releases nothing)."""
        lines = self.schedule_of.get(item.id)
        if not lines:
            return 0
        acc = self.accelerated.get(item.id)
        if acc is not None and acc <= day:
            return 0
        replaced = self.replaced.get(item.id)
        if replaced is not None and day >= replaced:
            day = replaced - ONE_DAY
        return sched.capital_after_last_due(lines, day)

    def _allocate(self, streams: Sequence[_Stream], cash: CashEvent, day: date) -> None:
        self._crystallise(streams, day)
        policy = self._policy(cash)
        if cash.kind == "netting":
            lines = tuple(Line(i, c, a) for i, c, a in cash.lines)
            remainder = cash.amount_minor - sum(a for _i, _c, a in cash.lines)
        else:
            slots, nets = self._slots(day)
            capped = cap_items(slots, nets, policy)
            result = allocate(cash.amount_minor, capped, policy, cash.designation, as_of=day)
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

    def run(self) -> None:  # noqa: PLR0912 - the day order of design §8.2, step by step
        for d in sorted(self.facts.deltas, key=lambda d: (d.date, d.amount_minor)):
            self.future.setdefault((d.item_id, d.component), []).append((d.date, d.amount_minor))
        streams = self._streams()
        points = self._schedule_points()
        charges = self._charge_candidates()
        anniversaries = self._anniversaries(streams)
        cash_by_day: dict[date, list[CashEvent]] = {}
        # a payment before our start is allocated on it, in the order of its own date (brief B2:
        # read at its own date; M3b-4 review round 1, ENG-3; the ledger's date there is our start:
        # round 11), then the statement's order
        for c in sorted(self.facts.cash, key=lambda c: (c.made_on(self.start), c.order, c.id)):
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
            for cash in cash_by_day.get(day, ()):
                if self.frozen is not None and day >= self.frozen and not self.probe:
                    # dated on its own date, never the day it is counted from (review round 10); a
                    # notice's reading imputes it: its delay ended before that day (round 11)
                    detail = f"{self.frozen.isoformat()}:{day.isoformat()}:{cash.kind}:{cash.id}"
                    self._note("allocation_outside_engine", None, None, cash.days()[0], detail)
                    continue
                self._allocate(streams, cash, day)
                if cash.returned_on is not None and cash.returned_on <= self.through:
                    if cash.returned_on <= day:
                        self._return(self.cash[-1], day)
                    else:
                        returns.setdefault(cash.returned_on, []).append(self.cash[-1])
            for s in streams:
                if day in everyone or s.item.id in self.touched or day in own[id(s)]:
                    self._advance(s, day)
        for s in streams:
            self._close(s, self.through)
        self._stopped_notes(streams)
        if not self.probe:
            self._held_notes()

    def _held_notes(self) -> None:
        """A loan's capital not yet due at `through`, held out of the waterfall until an effective
        acceleration (design §2.2 #17; the pack's `not_yet_due_capital`): the card says so. Review
        round 6: after a replacement whose own table is not recorded, the capital not yet due on
        its eve stays held (`_not_yet_due`): the note is dated on the replacement and names its kind
        (`<amount>:<kind>`), the card saying it is held until that table is imported. Review round
        7: on a replacement dated on the table's first due date, read both ways,
        `<amount>:<kind>:same_day` (held while our data cannot say which table it is)."""
        for i in self.loans:
            lines = self.schedule_of.get(i.id)
            acc = self.accelerated.get(i.id)
            replaced = self.replaced.get(i.id)
            stopped = self.stop_day is not None and self.through >= self.stop_day
            frozen = self.item_frozen.get(i.id)
            if (
                not lines
                or (acc is not None and acc <= self.through)
                or stopped
                or (frozen is not None and self.through >= frozen)
            ):
                continue
            held = min(self.cur.get((i.id, "principal"), 0), self._not_yet_due(i, self.through))
            if held <= 0:
                continue
            if replaced is not None and self.through >= replaced:
                kind = next(e.kind for e in self._replacements(i) if e.date == replaced)
                detail = f"{held}:{kind}" + (":same_day" if self._same_day(i) is not None else "")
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
        read on the loan's table. Review round 7: a table due first on a replacement's day is read
        both ways, the earliest incident either reading dates (an earlier start claims less). Review
        round 8 (new:professional-prescription-start-from-a-cut-reading): a reading cut before it
        reads an incident (the table replaced by one not imported, the file hors calcul, our
        servicing ended) is no « none » — its first incident, if any, falls on or after the
        reading's `since` —, so the anchor is known only when an incident another reading dates
        comes on or before it; else `Unknown` (no date: never the acceleration after the cut, a
        later start; OQ-121)."""
        found: list[date] = []
        cuts: list[date] = []
        for put in (False, True)[: len(self._windows(item))]:
            with self._reading(item, put=put):
                read = self._incident(item, after, strict=False)
            if isinstance(read, _Read):
                found.append(read.incident)
            elif isinstance(read, _Unread) and read.since is not None:
                cuts.append(read.since)
        earliest = min(found, default=None)
        if cuts and (earliest is None or earliest > min(cuts)):
            return limitation.Unknown(min(cuts))
        return earliest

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

    def _replacements(self, item: Item) -> list[Event]:
        """The recorded facts that replace the loan's schedule, in date order (never the tape's:
        brief B8)."""
        return sorted(
            (
                e
                for e in self.events
                if e.kind in REPLACEMENTS and e.source != "tape" and limitation.concerns(e, item)
            ),
            key=lambda e: (e.date, e.id),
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

    def _windows(self, item: Item) -> tuple[tuple[date | None, date | None], ...]:
        """The days the loan's schedule may be in force: from the last replacement dated before its
        first due date (the one that put it in place), until the first dated after it (its own
        replacement, exclusive). Review round 7 (new:contract-table-replaced-on-its-first-due-date-
        read-as-put-in-place; review round 6 read such a replacement as the one that put the table
        in place, on the premise that a table replaced on its own first day was never in force —
        false for a contract's table, in force from the contract's date, weeks before its first
        instalment): a replacement dated ON the first due date may have put the table in place or
        replaced it on its first day, and nothing recorded tells which (`import_schedule` records
        no agreement). Both readings are given then: replaced on its first day (the first; the
        figures read it, claims less) and put in place by it (the second). Review round 8
        (new:rebuilt-contract-table-read-both-ways-card-says-data-cannot-tell): a table rebuilt from
        the contract's own terms (`ScheduleLine.rebuilt`) is the contract's, in force from the
        contract's date: every recorded replacement replaces it, whatever its day — before its first
        due date, on it or after it — and none put it in place."""
        lines = self.schedule_of.get(item.id, [])
        if not lines:
            return ((None, None),)
        first = lines[0].due_date
        days = [e.date for e in self._replacements(item)]
        if lines[0].rebuilt:
            return ((None, min(days, default=None)),)
        before = max((d for d in days if d < first), default=None)
        after = min((d for d in days if d > first), default=None)
        if first in days:
            return ((before, first), (first, after))
        return ((before, after),)

    def _window(self, item: Item) -> tuple[date | None, date | None]:
        """The loan's schedule's window in the reading being made (`_windows`): the table put in
        place by a replacement of its first due date only inside `_reading`."""
        windows = self._windows(item)
        return windows[-1] if item.id in self.put_in_place else windows[0]

    def _same_day(self, item: Item) -> Event | None:
        """The replacement dated on the recorded table's first due date (review round 7), if any:
        the table may be the one it put in place or the one it replaced on its first day."""
        windows = self._windows(item)
        if len(windows) == 1:
            return None
        day = windows[0][1]
        return next(e for e in self._replacements(item) if e.date == day)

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

    def _stop_cause(self) -> str:
        """Why nothing is computed from `stop_day`: the file hors calcul, or our servicing ended."""
        return (
            "hors_calcul"
            if self.frozen is not None and self.frozen == self.stop_day
            else ("servicing_end")
        )

    def _reading_ends(self, item: Item) -> dict[str, date]:
        """Each bound of the day the incident is read on: through, the day before the loan's first
        acceleration, before its schedule's replacement, before the file is hors calcul or our
        servicing ends."""
        ends = {"through": self.through}
        first_acc = self._termination(item, None)
        _lo, hi = self._window(item)
        if first_acc is not None:
            ends["acceleration"] = first_acc - ONE_DAY
        if hi is not None:
            ends["replaced"] = hi - ONE_DAY
        if self.stop_day is not None:
            ends[self._stop_cause()] = self.stop_day - ONE_DAY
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
        if event.kind == "payment" and event.booking is not None:
            return event.booking
        return event.date

    def _never_paid(self, r: CashResult) -> bool:
        """A payment returned by `through` never paid its instalment (OQ-118; CA Paris 26 oct. 2023:
        a debit not backed by funds does not « repousser artificiellement le point de départ du
        délai de forclusion »); one returned after it is not returned yet."""
        return r.returned_on is not None and r.returned_on <= self.through

    def _incident_arrears(
        self,
        item: Item,
        lines: Sequence[ScheduleLine],
        day: date,
        *,
        returned: bool = True,
        unpaid: Collection[str] = (),
    ) -> int:
        """The instalments' sums unpaid at the end of `day`: the loan's balances (the opening
        standing in for a day before our start, the estimate), less every payment allocated by
        then that had not paid on `day` (made after it: ENG-2, ENG-3), that was returned (it never
        paid its instalment: OQ-118) or that `unpaid` names (which instalments a payment was
        imputed on, review round 2)."""
        at = max(day, self.start)
        owed = self.balance_at((item.id, "principal"), at) - sched.capital_after_last_due(
            lines, day
        )
        owed += sum(max(self.balance_at((item.id, c), at), 0) for c in INCIDENT_INTEREST)
        for r in self.cash:
            if r.date > at:
                continue  # not allocated by then
            if self._never_paid(r) and max(r.returned_on or r.date, r.date) <= at:
                continue  # its return is in the balances too
            if not (
                (returned and self._never_paid(r)) or self._paid_on(r) > day or r.cash_id in unpaid
            ):
                continue
            owed += sum(
                x.amount_minor
                for x in r.lines
                if x.item_id == item.id and x.component in ("principal", *INCIDENT_INTEREST)
            )
        return owed

    def _walk(  # noqa: PLR0913 - the loan, its table, the floor, the day and what is read unpaid
        self,
        item: Item,
        lines: Sequence[ScheduleLine],
        floor: date | None,
        day: date,
        *,
        returned: bool = True,
        unpaid: Collection[str] = (),
    ) -> date | None:
        """The first unregularised incident read at the end of `day` (C. conso R312-35): always a
        due date of the schedule, on or after `floor` (the restart that put the table in place:
        every instalment of that table comes after the agreement, its first too when it falls on
        the agreement's day — review round 6, the earlier start, claims less, OQ-113; since review
        round 7 only in the reading that the replacement of the table's first due date put it in
        place, `_windows`), never a cash date; the arrears imputed on the oldest instalments (CA
        Paris 26 oct. 2023 « […] les règlements qui sont effectués s'imputent sur les échéances les
        plus anciennes […] »): the oldest instalment they still cover, walking back from the last
        due — before our start too (the opening estimate: the seller's payments imputed oldest
        first), never before `floor`; beyond the window's instalments, the window's first."""
        candidates = [
            x for x in lines if (floor is None or x.due_date >= floor) and x.due_date <= day
        ]
        owed = self._incident_arrears(item, lines, day, returned=returned, unpaid=unpaid)
        if owed <= 0 or not candidates:
            return None
        covered = 0
        for x in reversed(candidates):
            covered += x.capital_minor + x.interest_minor
            if covered >= owed:
                return x.due_date
        return candidates[0].due_date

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
            return _Unread("schedule_missing") if strict else None
        lo, _hi = self._window(item)
        if strict and after is not None and self.stop_day is not None and self.stop_day <= after:
            return _Unread(self._stop_cause())
        if strict and lo != after:
            return _Unread("not_recorded")
        tape = self._tape_floor(item) if strict else None
        if tape is not None:
            return _Unread("tape", tape.date, tape.kind)
        ends = self._reading_ends(item)
        end = min(ends.values())
        floor = max((d for d in (lo, after) if d is not None), default=None)
        found = self._walk(item, lines, floor, end)
        if found is not None:
            return _Read(found, end, floor)
        binding = [k for k, d in ends.items() if d == end]
        if "through" in binding:
            return None
        # review round 8: cut before through — the first incident, if any, falls on or after
        # `since`: the cut's day for a table replaced (the new table's first instalment may fall
        # on it), else the next due date of the table still in force; none when no instalment
        # falls due after the cut, or when the acceleration comes on or before `since` (it then
        # starts the period whatever follows: a reading cut by the acceleration itself too)
        cause = binding[0]
        since = end + ONE_DAY if cause == "replaced" else self._next_due(item, lines, end)
        first_acc = self._termination(item, None)
        if since is None or (first_acc is not None and first_acc <= since):
            return None
        return _Unread(cause, since)

    def _next_due(self, item: Item, lines: Sequence[ScheduleLine], end: date) -> date | None:
        """The earliest day an incident can be dated after `end` on the table in force: its next
        due date, never past its replacement (the new table's may fall on that day)."""
        _lo, hi = self._window(item)
        later = [x.due_date for x in lines if x.due_date > end and (hi is None or x.due_date < hi)]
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
            earliest = lines[0].due_date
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
        days.update(d for d in (hi, self.stop_day) if d is not None and first <= d < before)
        ordered = sorted(days)
        interrupts = rule.get("interrupted_by", ())
        for k, day in enumerate(ordered):
            if hi is not None and day >= hi:
                return _Unread("replaced")
            if self.stop_day is not None and day >= self.stop_day:
                return _Unread(self._stop_cause())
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
        dated on the recorded table's first due date may have put it in place or replaced it on its
        first day (`_windows`): the start is read both ways, and a date given only when both
        readings give it — never as they stand (read as replaced, no instalment of the table
        precedes its replacement, so no incident after it is dated; read as put in place, the days
        before it are on a table not recorded) —, else none, the note naming the date conflict
        (`same_day`)."""
        restarts = self._restarts(rule, item)
        same = self._same_day(item)
        if same is None:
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
        detail = self._unread_detail(same.kind, _Unread("same_day"), None)
        self._note("forclusion_start_unread", item.id, None, same.date, detail)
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
            day = hi if unread.cause == "replaced" else self.stop_day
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
        the note's date, its last one (when another) closes the detail."""
        lines = self.schedule_of[item.id]
        if self._walk(item, lines, read.floor, read.day, returned=False) == read.incident:
            return
        at = max(read.day, self.start)
        # what had paid by the reading day, a later return not read yet (the world it was read in)
        paid = sorted(
            (
                (self._paid_on(r), k, r)
                for k, r in enumerate(self.cash)
                if r.date <= at
                and not (self._never_paid(r) and max(r.returned_on or r.date, r.date) <= at)
                and self._paid_on(r) <= read.day
                and any(x.item_id == item.id for x in r.lines)
            ),
            key=lambda t: (t[0], t[1]),
        )
        for n, (paid_on, _k, r) in enumerate(paid):
            if r.returned_on is None or not self._never_paid(r):
                continue
            later = {q.cash_id for _d, _j, q in paid[n + 1 :]}
            first = self._walk(
                item, lines, read.floor, read.day, returned=False, unpaid={*later, r.cash_id}
            )
            if first is None:
                continue  # it paid nothing due by the reading day
            last = self._last_reached(item, lines, read, later, first)
            detail = f"{paid_on.isoformat()}:{r.returned_on.isoformat()}"
            if last != first:
                detail += f":{last.isoformat()}"
            self._note("forclusion_returned_payment", item.id, None, first, detail)

    def _last_reached(
        self,
        item: Item,
        lines: Sequence[ScheduleLine],
        read: _Read,
        later: Collection[str],
        first: date,
    ) -> date:
        """The last instalment due by the reading day a payment was imputed on, its first being
        `first` (the oldest unpaid before it) and `later` the payments after it: the oldest unpaid
        after it if it paid part of that one, else the instalment before; every one due if nothing
        stayed unpaid."""
        candidates = [
            x
            for x in lines
            if (read.floor is None or x.due_date >= read.floor) and x.due_date <= read.day
        ]
        after = self._walk(item, lines, read.floor, read.day, returned=False, unpaid=later)
        if after is None:
            return candidates[-1].due_date
        if after == first:
            return first
        owed = self._incident_arrears(item, lines, read.day, returned=False, unpaid=later)
        newer = sum(x.capital_minor + x.interest_minor for x in candidates if x.due_date > after)
        day = sum(x.capital_minor + x.interest_minor for x in candidates if x.due_date == after)
        if owed - newer < day:
            return after  # it paid part of it
        return max(x.due_date for x in candidates if x.due_date < after)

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
