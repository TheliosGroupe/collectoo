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

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from collectoo_worker.engine import hashing, l313_3, limitation, rules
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
    #: When asked (`replay(…, daily=True)`), the file's total claim (`totals()["total"]`) on each
    #: day from its servicing start to `through`, the first day first: what a replay through that
    #: day gives (the days before it accrued, everything dated on or before it applied; design
    #: §8.3). Empty otherwise, and for a file blocked as a whole. M3b-1 follow-up review round 5:
    #: `value_dates.choose` compares two readings of a file on every day with it.
    daily: tuple[int, ...] = ()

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
    daily: bool = False,
) -> Replay:
    run = _Run(facts, packs, book, through, known_at, conventions, working_day)
    run.claims = [] if daily else None
    return run.result()


class _Run:
    claims: list[int] | None = None  # `replay(…, daily=True)`: the claim of each day (`_claims`)

    def __init__(  # noqa: PLR0913, PLR0917 - the replay's inputs, from replay() only
        self,
        facts: Facts,
        packs: Sequence[Pack],
        book: RateBook,
        through: date,
        known_at: datetime | None,
        conventions: Conventions | None,
        working_day: Callable[[date], bool] | None,
    ) -> None:
        check_facts(facts)
        self.facts = facts
        self.packs = packs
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
        self.future: dict[Key, list[tuple[date, int]]] = {}  # non-engine deltas, nettings, by date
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
        self.schedule_of, self.accelerated = self._loans()
        self.frozen = self._hors_calcul(faults)
        seller = term(facts.contract_terms, "contract_terms.seller_included") or ()
        self.seller_included: tuple[str, ...] = tuple(seller)
        self.claimed = rules.claims(
            facts.claim_policies, self.start, self.content.get("pre_cutoff"), self.seller_included
        )
        self.item_frozen: dict[str, date] = self._coverage()
        stops = [d for d in (self.frozen, facts.servicing_end) if d is not None]
        self.stop_day: date | None = min(stops, default=None)
        self.end = min([through, *stops])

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

    def _loans(self) -> tuple[dict[str, list[ScheduleLine]], dict[str, date]]:
        """Each loan's schedule and the date of its effective acceleration (design §2.2 #17, §8.6
        step 1)."""
        schedule: dict[str, list[ScheduleLine]] = {}
        for line in self.facts.schedule:
            schedule.setdefault(line.item_id, []).append(line)
        accelerated: dict[str, date] = {}
        for i in self.items:
            acc = rules.acceleration(self.events, self.requires, i.id)
            if isinstance(acc, Event):
                accelerated[i.id] = acc.date
        return schedule, accelerated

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
        begin = rules.first_day(
            rule["start"], item, self.events, self.conventions.first_day_offset, self.requires
        )
        if isinstance(begin, rules.Blocked):
            if begin.reason != "not_started":
                self._status("blocked", begin.reason, item.id, component)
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
                    # the events of the instalment's loan and the file's (an acceleration of
                    # another loan ends nothing here)
                    limits[line.item_id] = min(
                        (
                            e.date
                            for u in rule.get("until", ())
                            for e in rules.of_kind(self.events, u["event"], line.item_id)
                        ),
                        default=None,
                    )
                limit = limits[line.item_id]
                if limit is not None and line.due_date > limit:
                    continue  # due on the day of the event: échu before it (day order, §8.2)
                out.setdefault(line.due_date, []).append((rule, line))
        return out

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
            target = self._file_item(rule)
            if target is None:
                continue
            if at["event"] == "acceleration":
                acc = rules.acceleration(self.events, self.requires, target.id)
                if isinstance(acc, rules.Blocked):
                    if acc.reason != "not_started" and self._ever_claimed(component):
                        self._status("blocked", acc.reason, target.id, component)
                    continue
                self._candidate(out, rule, target, acc.date)
            else:
                found = [
                    e
                    for e in rules.of_kind(self.events, at["event"], target.id)
                    if e.source != "tape"
                ]
                if found:
                    self._candidate(out, rule, target, found[0].date)
        return out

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
        groups: set[str],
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
        if rule.get("exclusive_group") in groups:
            return
        self._crystallise(streams, day, item.id)
        amount, base, pct = self._charge_amount(rule, item, day)
        if amount is None:
            return
        if "exclusive_group" in rule:
            groups.add(rule["exclusive_group"])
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
            self._note("term_missing", item.id, component, day, rule["requires_term"])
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
                self._status("blocked", "schedule_missing", item.id, rule["component"], day)
                return None, None, None
            base = sched.capital_after_last_due(lines, day)
        else:
            base = sum(max(self.cur.get((item.id, c), 0), 0) for c in pct_spec["base"])
        return percent_of(base, pct), base, pct

    # -- capitalisation (design §8.5, OQ-63) -------------------------------------------------------

    def _anniversaries(self, streams: Sequence[_Stream]) -> dict[date, list[_Stream]]:
        cap = self.content.get("capitalisation")
        out: dict[date, list[_Stream]] = {}
        if not isinstance(cap, dict) or self.facts.legal_regime in NO_CAPITALISATION:
            return out  # the validator already refuses it (§7.6 rule 5); never for these regimes
        if not term(
            self.facts.contract_terms,
            cap.get("requires_term", "contract_terms.capitalisation_clause"),
        ):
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
        self._reserve_nettings()
        streams = self._streams()
        points = self._schedule_points()
        charges = self._charge_candidates()
        anniversaries = self._anniversaries(streams)
        cash_by_day: dict[date, list[CashEvent]] = {}
        for c in sorted(self.facts.cash, key=lambda c: (max(c.date, self.start), c.order, c.id)):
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
        groups: set[str] = set()
        for k, day in enumerate(days):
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
                if self.frozen is not None and day >= self.frozen:
                    self._note("allocation_outside_engine", None, None, day, cash.id)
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
            if self.claims is not None:
                self._claims(streams, day, days[k + 1] if k + 1 < len(days) else self.through)
        for s in streams:
            self._close(s, self.through)
        self._stopped_notes(streams)

    def _claims(self, streams: Sequence[_Stream], day: date, until: date) -> None:
        """The claim on each day from `day` (a breakpoint, everything dated on it applied) to the
        next breakpoint `until` (excluded; `through` included when `day` is the last), from our
        start: nothing moves in between but the open segments' interest, `round(exact[a, D))` less
        what each credited already (timeline: a total never depends on when it was read)."""
        assert self.claims is not None  # noqa: S101 - asked for
        held = sum(self.cur.values())
        segments = [s.open for s in streams if s.open is not None]
        last = until - ONE_DAY if until > day else day
        d = max(day, self.start)
        while d <= last:
            self.claims.append(held + sum(o.amount_to(d) - o.credited for o in segments))
            d += ONE_DAY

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
            daily=tuple(self.claims or ()),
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
