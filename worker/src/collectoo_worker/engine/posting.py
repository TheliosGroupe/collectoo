"""What the engine posts to the ledger, and what it corrects (plan docs/design/m3c-1-plan.md §2,
§5.1). Pure: one file's calculation, what its ledger holds and its facts give the entries to reverse
and to post, or none. Allocations and returns are never touched (M3c-2).

`decide` compares the whole file each time, at every posting date (`dates`), in three steps:

1. *The figure to book*, per receivable — an (item, component) — and date, cumulated: `T(p)`. The
   engine's own (`plan.engine_entries`), but for the states of the file where it is lower: a point
   blocked (`_only_down`), no calculation at all (`_outside`), a forfeiture of the interest
   (`_floored`), a table replaced (`_replaced`).
2. *The floor*: a correction never goes below what payments took. Where the figure to book covers
   it every day, that figure is booked. Else, for each day it does not, H being what payments held
   then and M what is missing (`held`): `booked(p) = max(T(p), min(L(p), H, T(p) + M))`, L being
   what is booked today (`floor`). So nothing more is kept than it must: at no date more above T
   than payments took too much, and `booked - T` at the last date is the amount that waits, said as
   a reason. A charge and a capitalisation are single entries: kept whole when their correction
   would take a receivable below zero from its first credit on, else reversed; a capitalisation the
   ledger cannot hold as wanted still gives back the interest no longer due (`_lowest`). Where the
   books are kept from the figure to book, that figure is given apart (`Target`): what is booked no
   longer says it, and a later night may have no calculation. What waits for a legal date alone is
   not given: it is read again from the books and the stops.
3. *The comparison*: a live entry whose lines and parts are the wanted ones stays; any other is
   reversed at its own date and the wanted one posted at its date (design §9.3).

A file whose split of a payment, or whose money left, is not the calculation's waits for M3c-2: it
is said (`split_differs`, `money_left`), its interest is booked all the same (plan §2.3)."""

from __future__ import annotations

import hashlib
import itertools
from bisect import bisect_right
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, timedelta

from collectoo_worker.engine import rules
from collectoo_worker.engine.daycount import day_count
from collectoo_worker.engine.facts import Day, Event, live_events
from collectoo_worker.engine.numbers import segment_amount
from collectoo_worker.engine.packs import COMPONENTS
from collectoo_worker.engine.plan import (
    SCHEDULE,
    Entry,
    EntryLine,
    Part,
    accrual,
    capitalisation,
    engine_entries,
    entry_order,
    part_order,
)
from collectoo_worker.engine.replay import Replay

Key = tuple[str, str]  # a receivable: (item, component)
CAPITALISED = "capitalised_interest"
INTEREST_COMPONENTS = tuple(c for c, family in COMPONENTS.items() if family == "interest")
SCHEDULE_INTEREST = "contractual_interest"
OPENING = "collective_proceeding_opened"
#: The openings in which a long loan keeps its contract interest (C. com. L622-28), on a
#: professional credit only: the exception of the ledger's guard on the parts (plan §4.3).
KEPT_OPENINGS = ("sauvegarde", "redressement")
#: Legal interest at the base rate runs during a judge's delay (C. civ. 1343-5 al. 4, OQ-59).
RUNS_IN_A_DELAY = ("legal_interest",)
ONE_DAY = timedelta(days=1)

#: A file's one status, the first that applies (plan §4.2); « ok » when none does.
BLOCKED, HORS_CALCUL, REVIEW, PROVISIONAL = (
    "blocked",
    "hors_calcul",
    "review_pending",
    "provisional",
)
STATUS_ORDER = (BLOCKED, HORS_CALCUL, REVIEW, PROVISIONAL)

ALREADY_PAID = "already_paid"
PAYMENT_RETURNED = "payment_returned"
INTEREST_FORFEITED = "interest_forfeited"
SCHEDULE_REPLACED = "posted_schedule_replaced"
RESTATEMENT = "allocation_restatement"
TO_REALLOCATE = "payment_to_reallocate"
CHARGE_TO_COMPLETE = "charge_to_complete"
LEDGER_DRIFT = "engine_ledger_drift"
OWNERSHIP = "ownership_boundary"
TO_ACTIVATE = "pack_version_to_activate"


# -- what the ledger holds -------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Move:
    """A line of the file's receivables that is not the engine's: an opening, a correction, or money
    (`cash_id`: the allocation, netting or direct payment it is a line of, or whose reversal it is
    a line of, `returned`), at its date in the ledger. Above zero, it raises what is owed."""

    item_id: str
    component: str
    date: date
    amount_minor: int
    cash_id: str = ""
    returned: bool = False

    @property
    def key(self) -> Key:
        return (self.item_id, self.component)


@dataclass(frozen=True, slots=True)
class Booked:
    """A live engine entry: not reversed. `entry.id` is the ledger's; its `key` says what it is, as
    `plan.engine_entries` writes it; an accrual comes with its parts."""

    entry: Entry
    idempotency_key: str


@dataclass(frozen=True, slots=True)
class Posted:
    """A file's live engine entries in three figures (`private.engine_state`, plan §4.2): how many,
    their sum on the receivables, and the sha256 of their idempotency keys, sorted, one per line
    (empty without an entry). Keys are unique and entries never change: the digest names exact
    lines at exact dates."""

    entries: int = 0
    minor: int = 0
    digest: str = ""


def posted(entries: Iterable[Booked]) -> Posted:
    live = list(entries)
    if not live:
        return Posted()
    keys = "\n".join(sorted(b.idempotency_key for b in live))
    return Posted(
        len(live),
        sum(x.amount_minor for b in live for x in b.entry.lines),
        hashlib.sha256(keys.encode("utf-8")).hexdigest(),
    )


@dataclass(frozen=True, slots=True)
class Ledger:
    """A file's ledger, read at once: its live engine entries, everything else on its receivables,
    and what is left unallocated of its payments (`overpayment`, `nothing_due`). `capitalised`: the
    first day a capitalisation, live or reversed since, took interest from a receivable — the
    ledger's I6 keeps it above zero from that day on, reversed or not."""

    entries: tuple[Booked, ...] = ()
    moves: tuple[Move, ...] = ()
    left_minor: int = 0
    capitalised: Mapping[Key, date] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Target:
    """The figure to book of a receivable whose books payments keep at something else: the entries
    wanted there, none for nothing — accruals with its own parts alone, charges, or, under
    capitalised interest, the item's capitalisations. What is booked no longer says it (which days
    were lawful), and without a calculation nothing gives it back."""

    item_id: str
    component: str
    entries: tuple[Entry, ...] = ()

    @property
    def key(self) -> Key:
        return (self.item_id, self.component)


@dataclass(frozen=True, slots=True)
class State:
    """What else decides a file's posting. `posted` is what the last posting wrote, `posted_through`
    and `targets` what the last decision gave, posted or with nothing to post
    (`private.engine_state`). `gap`: the first day a version not active would govern (plan §3), our
    start when the file's own date falls in one. `mandate_end`: the end of the client's mandate.
    `tables`: for each loan whose amortisation table was replaced since our start, the interest of
    each instalment of the table read today, by due date."""

    start: date
    through: date  # the calculation date
    legal_regime: str
    closed: bool = False
    active: bool = True  # the servicer has an active version of the file's pack
    posted: Posted = field(default_factory=Posted)
    posted_through: date | None = None
    targets: tuple[Target, ...] = ()
    closes: tuple[date, ...] = ()
    mandate_end: date | None = None
    gap: date | None = None
    ownership_boundary: bool = False  # several ownership periods, or an ended one
    legal_date_missing: bool = False  # a hold without its legal date: no new entry (LG010)
    tables: Mapping[str, Mapping[date, int]] = field(default_factory=dict)


# -- the decision ----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Reason:
    """Why a file is not simply up to date: a status, a code, the amount that waits (0 when none is
    named), the receivable, the day it starts, and the payments concerned."""

    state: str
    code: str
    amount_minor: int = 0
    item_id: str | None = None
    component: str | None = None
    since: Day | None = None
    cash_ids: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Posting:
    """An entry to post; `replaces`: the live entry reversed at the same date for the same thing.
    Without a calculation, when none is: of the ones reversed for the same thing, else of its kind,
    the last one before it, or the first one after."""

    entry: Entry
    replaces: str = ""


@dataclass(frozen=True, slots=True)
class Plan:
    """`calculated`: the entries carry the calculation's version, pack and inputs hash. Without a
    calculation (plan §2.4 row 8) each keeps those of the entry it `replaces`: there is always
    one."""

    reversals: tuple[Booked, ...]
    postings: tuple[Posting, ...]
    calculated: bool = True


@dataclass(frozen=True, slots=True)
class Decision:
    """`plan`: None when there is nothing to change. `posted_through`: the last posting date the
    entries are brought to once it is posted; `targets`: the figure to book of each receivable whose
    books are kept from it then. What waits for a legal date alone is not there: it is read again
    from the books and the stops, as they are then. The next decision reads both, whether there was
    a plan or not."""

    plan: Plan | None
    reasons: tuple[Reason, ...] = ()
    posted_through: date | None = None
    targets: tuple[Target, ...] = ()


def status(states: Iterable[str]) -> str:
    """The one status of a file whose reasons have these states."""
    given = set(states)
    return next((s for s in STATUS_ORDER if s in given), "ok")


# -- posting dates (plan §2.1) ---------------------------------------------------------------------


def _limit(state: State) -> date | None:
    """The day from which nothing runs on the books: the end of the client's mandate, or the first
    day a version not active would govern."""
    return min((d for d in (state.mandate_end, state.gap) if d is not None), default=None)


def dates(r: Replay, moves: Iterable[Move], state: State) -> tuple[date, ...]:
    """The file's posting dates, from our start to the calculation date: the ledger's date of every
    allocation, netting and direct payment and of its reversal, each capitalisation, each close, our
    start, the day the file is hors calcul from — but a forfeiture's, where nothing is posted — and
    the limit (`_limit`), the last one; none when it is on or before our start."""
    limit = _limit(state)
    if limit is not None and limit <= state.start:
        return ()
    days = {state.start, *state.closes}
    days.update(m.date for m in moves if m.cash_id)
    days.update(c.date for c in r.capitalisations)
    if r.frozen_from is not None and not _forfeited_from(r):
        days.add(r.frozen_from)
    if limit is not None:
        days.add(limit)
    last = r.through if limit is None else min(limit, r.through)
    return tuple(sorted(d for d in days if state.start <= d <= last))


def _forfeited_from(r: Replay) -> bool:
    """Whether the file is hors calcul from a forfeiture of the interest: of its causes, the first
    one alone is said (`Replay.frozen_from`)."""
    return any(s.reason == "interest_forfeiture" for s in r.statuses)


# -- the days inside a legal stop (plan §2.4 row 8, §4.3) ------------------------------------------


def outside_stops(parts: Iterable[Part], events: Iterable[Event], regime: str) -> tuple[Part, ...]:
    """`parts` without their days inside a legal stop, no replay needed: from an admissibility (C.
    conso L722-14) and from an opening (C. com. L622-28) on, instalments due then included; during
    a judge's delay (C. civ. 1343-5 al. 4), its last day included. Two exceptions, as the ledger's
    guard: a line the engine kept on a professional credit, after the opening of a sauvegarde or a
    redressement; and in a delay, legal interest and the schedule's. A part cut keeps the days
    outside, its amount from its own base and rate on the cumulative of its segment."""
    live = live_events(events)
    out: list[Part] = []
    for x in parts:
        stops = [
            e.date
            for kind in rules.UNIVERSAL_STOPS
            for e in rules.of_kind(live, kind, x.item_id)
            if not _keeps(x, e, regime)
        ]
        stop = min(stops, default=date.max)
        if x.kind == SCHEDULE:
            if x.due_on is not None and x.due_on < stop:
                out.append(x)
            continue
        assert x.posted_from is not None and x.posted_to is not None  # noqa: S101 - `Part`
        spans = [(x.posted_from, min(x.posted_to, stop))]
        if x.component not in RUNS_IN_A_DELAY:
            for a, b in map(rules.delay_interval, rules.of_kind(live, "judicial_delay", x.item_id)):
                spans = [s for c, d in spans for s in ((c, min(d, a)), (max(c, b + ONE_DAY), d))]
        spans = [(c, d) for c, d in spans if c < d]
        if spans == [(x.posted_from, x.posted_to)]:
            out.append(x)
        else:
            out.extend(y for c, d in spans if (y := _between(x, c, d)) is not None)
    return tuple(out)


def _keeps(x: Part, opening: Event, regime: str) -> bool:
    return (
        x.kept
        and regime == "professional_credit"
        and opening.kind == OPENING
        and opening.details.get("kind") in KEPT_OPENINGS
    )


def _between(x: Part, a: date, b: date) -> Part | None:
    """The part `x` for its days [a, b) alone; None when they round to nothing."""
    assert x.posted_to is not None and x.day_count is not None  # noqa: S101 - `Part`
    low, high = _held_on(x, a), _held_on(x, b)
    if high <= low:
        return None
    return replace(
        x,
        posted_from=a,
        posted_to=b,
        seg_to=b if b < x.posted_to else x.seg_to,
        days=day_count(a, b, x.day_count),
        amount_minor=high - low,
        cum_minor=high,
        carried_from="",
    )


def _held_on(x: Part, day: date) -> int:
    """What the segment of `x` holds on `day`, within what `x` books of it."""
    assert x.cum_minor is not None and x.seg_from is not None  # noqa: S101 - `Part`
    assert x.base_minor is not None and x.rate_micro is not None  # noqa: S101
    assert x.day_count is not None and x.basis is not None  # noqa: S101
    if day == x.posted_from:
        return x.cum_minor - x.amount_minor
    if day == x.posted_to:
        return x.cum_minor
    days = day_count(x.seg_from, day, x.day_count)
    exact = segment_amount(x.base_minor, x.rate_micro, days, x.basis)
    return min(max(exact, x.cum_minor - x.amount_minor), x.cum_minor)


# -- one receivable over time ----------------------------------------------------------------------

#: What is booked, or to book, of a receivable on each date.
type Curve = Mapping[date, tuple[Part, ...]]
type _Curves = dict[Key, dict[date, tuple[Part, ...]]]


def _worth(parts: Iterable[Part]) -> int:
    return sum(x.amount_minor for x in parts)


class _Steps:
    """A cumulative amount: what the movements dated on or before a day add up to."""

    __slots__ = ("days", "totals")

    def __init__(self, movements: Iterable[tuple[date, int]]) -> None:
        per: dict[date, int] = {}
        for d, amount in movements:
            per[d] = per.get(d, 0) + amount
        self.days = sorted(per)
        self.totals: list[int] = []
        running = 0
        for d in self.days:
            running += per[d]
            self.totals.append(running)

    def on(self, day: date) -> int:
        n = bisect_right(self.days, day)
        return self.totals[n - 1] if n else 0


def held(
    moves: Iterable[Move],
    capitalised: Iterable[tuple[date, int]] = (),
    since: date | None = None,
    target: Curve | None = None,
) -> tuple[tuple[int, int], ...]:
    """What payments held of a receivable (`moves`: its own) beyond the figure to book, `target`
    (none given: nothing is to book): for each day it does not cover them, H, what they held, and M,
    what is missing; none when it covers them every day, and needs no other day. A day whose H and M
    are both lower than another's says nothing more: left out. From the receivable's first credit by
    a payment, whatever its kind, live or returned since, they hold what is not the engine's on it:
    its credits less its debits, a returned payment counting between its date and its return. A
    capitalisation kept is such a credit of the interest it moved, and one reversed since still
    opens the period, on the day `since` (the ledger's I6)."""
    taken, first = _taken(moves, capitalised, since)
    if first is None:
        return ()
    # what is due never decreases: between two changes of what was taken, the first day is enough
    due = _steps(target or {})
    days = {first, *(d for d in taken.days if d > first)}
    missing = {(took, took - due.on(d)) for d in days if (took := taken.on(d)) > due.on(d)}
    out: list[tuple[int, int]] = []
    for took, short in sorted(missing, reverse=True):
        if not out or short > out[-1][1]:
            out.append((took, short))
    return tuple(out)


def _taken(
    moves: Iterable[Move],
    capitalised: Iterable[tuple[date, int]] = (),
    since: date | None = None,
) -> tuple[_Steps, date | None]:
    """What is not the engine's on a receivable, credits above zero, and its first credit's day."""
    own, caps = list(moves), list(capitalised)
    credits = [m.date for m in own if m.cash_id and not m.returned and m.amount_minor < 0]
    credits += [*(d for d, _ in caps), *([] if since is None else [since])]
    first = min(credits, default=None)
    return _Steps([*((m.date, -m.amount_minor) for m in own), *caps]), first


def _covers(booked: _Steps, taken: _Steps, first: date | None) -> bool:
    """I6: from its first credit on, the receivable never goes below zero."""
    if first is None:
        return True
    days = {first, *booked.days, *taken.days}
    return all(booked.on(d) >= taken.on(d) for d in days if d >= first)


def _no_one(_part: Part) -> str:
    return ""


def floor(
    target: Curve,
    live: Curve,
    held: Sequence[tuple[int, int]],
    booked_by: Callable[[Part], str] = _no_one,
) -> dict[date, tuple[Part, ...]]:
    """`booked(p) = max(T(p), min(L(p), H, T(p) + M))` on every date of either curve, the highest
    for the (H, M) of `held`, with the parts of each step. Where the books come to hold more above
    the figure to book than before, the live parts of that date, what is held already taken off the
    oldest days, what need not be off the latest (they can supply it: the books were then no lower
    than the live ones). Elsewhere the target's parts of that date, less what an earlier date held
    above it and gives back. Amounts are cut, never days; a live part cut names the entry it comes
    from (`booked_by`)."""
    out: dict[date, tuple[Part, ...]] = {}
    t = low = before = 0
    for p in sorted({*target, *live}):
        wanted, there = target.get(p, ()), live.get(p, ())
        above, low_before = before - t, low
        t, low = t + _worth(wanted), low + _worth(there)
        now = max([t, *(min(low, took, t + short) for took, short in held)])
        if now - t > above:
            parts = _slice(there, before - low_before, now - before, booked_by)
        else:
            parts = _slice(wanted, above - (now - t), now - before, _no_one)
        if parts:
            out[p] = parts
        before = now
    return out


def _slice(
    parts: Iterable[Part], skip: int, amount: int, booked_by: Callable[[Part], str]
) -> tuple[Part, ...]:
    """`amount` of the parts, the oldest day first, after the first `skip`."""
    out = []
    for x in sorted(parts, key=part_order):
        cut = min(skip, x.amount_minor)
        take = min(x.amount_minor - cut, amount)
        skip, amount = skip - cut, amount - take
        if take == x.amount_minor:
            out.append(x)
        elif take > 0:
            over = x.amount_minor - cut - take
            cum = None if x.cum_minor is None else x.cum_minor - over
            out.append(replace(x, amount_minor=take, cum_minor=cum, carried_from=booked_by(x)))
    return tuple(out)


# -- the file's engine entries, by receivable ------------------------------------------------------


@dataclass
class _Books:
    """Engine entries by what they are: accruals per receivable, charges per receivable,
    capitalisations per item."""

    accruals: _Curves = field(default_factory=dict)
    charges: dict[Key, tuple[Entry, ...]] = field(default_factory=dict)
    caps: dict[str, tuple[Entry, ...]] = field(default_factory=dict)

    @classmethod
    def of(cls, entries: Iterable[Entry]) -> _Books:
        out = cls()
        for e in entries:
            if e.kind == "accrual":
                for x in e.parts:
                    curve = out.accruals.setdefault((x.item_id, x.component), {})
                    curve[e.date] = (*curve.get(e.date, ()), x)
            elif e.kind == "charge":
                for line in e.lines:
                    key = (line.item_id, line.component)
                    out.charges[key] = (*out.charges.get(key, ()), e)
            else:
                item = e.lines[0].item_id
                out.caps[item] = (*out.caps.get(item, ()), e)
        return out

    def on(self, key: Key) -> tuple[Entry, ...]:
        """The entries of one receivable: accruals with its own parts alone; charges; the item's
        capitalisations, under its capitalised interest."""
        curve = sorted(self.accruals.get(key, {}).items())
        caps = self.caps.get(key[0], ()) if key[1] == CAPITALISED else ()
        accrued = (accrual(p, x) for p, x in curve if x)
        return (*accrued, *self.charges.get(key, ()), *caps)

    def but(self, targets: Iterable[Target]) -> _Books:
        """These books, each receivable of `targets` holding what is to book of it instead."""
        out = _Books(dict(self.accruals), dict(self.charges), dict(self.caps))
        for t in targets:
            out.accruals.pop(t.key, None)
            out.charges.pop(t.key, None)
            if t.component == CAPITALISED:
                out.caps.pop(t.item_id, None)
            its = _Books.of(t.entries)
            out.accruals.update(its.accruals)
            out.charges.update(its.charges)
            out.caps.update(its.caps)
        return out


def _total(entries: Iterable[Entry]) -> int:
    """What the charges of one receivable, or the capitalisations of one item, add to it."""
    return sum(x.amount_minor for e in entries for x in e.lines if x.amount_minor > 0)


def _same(a: Entry, b: Entry) -> bool:
    """The same thing at the same date, with the same lines and the same parts."""
    if a.ident != b.ident or a.lines != b.lines or len(a.parts) != len(b.parts):
        return False
    if all(_alike(x, y) for x, y in zip(a.parts, b.parts, strict=True)):
        return True
    left = list(b.parts)  # in another order
    for x in a.parts:
        same = next((n for n, y in enumerate(left) if _alike(x, y)), None)
        if same is None:
            return False
        del left[same]
    return True


def _alike(a: Part, b: Part) -> bool:
    """What two accruals' parts are compared on: the receivable, the kind, the rule, the days booked
    and how they are counted, the base, the rate, `kept` and the amount; an instalment's date and
    number. Never a rate row's id, a reference nor what the rest of its segment is (plan §2.2)."""
    return (
        a.amount_minor == b.amount_minor
        and a.item_id == b.item_id
        and a.component == b.component
        and a.posted_from == b.posted_from
        and a.posted_to == b.posted_to
        and a.base_minor == b.base_minor
        and a.rate_micro == b.rate_micro
        and a.kept == b.kept
        and a.due_on == b.due_on
        and a.seq == b.seq
        and a.kind == b.kind
        and a.rule_id == b.rule_id
        and a.days == b.days
        and a.day_count == b.day_count
        and a.basis == b.basis
    )


def _all_same(a: Sequence[Entry], b: Sequence[Entry]) -> bool:
    return len(a) == len(b) and all(any(_same(x, y) for y in b) for x in a)


# -- step 1: the figure to book --------------------------------------------------------------------


def _forfeitures(events: Sequence[Event]) -> list[Event]:
    return rules.of_kind(events, "interest_forfeiture")


def _lawful(accruals: Mapping[Key, Curve], events: Sequence[Event], regime: str) -> _Curves:
    """These accruals less their days inside a legal stop."""
    out: _Curves = {}
    for key, curve in accruals.items():
        cut = {p: outside_stops(x, events, regime) for p, x in curve.items()}
        out[key] = {p: x for p, x in cut.items() if x}
    return out


def _outside(live: _Books, moves: Sequence[Move], events: Sequence[Event], state: State) -> _Books:
    """No calculation at all (plan §2.4 row 8): what is booked — or what was to book, where
    payments kept something else (`State.targets`) — less the days inside a legal stop and the
    charges dated in one. A capitalisation goes when an opening is on or before its date, the one
    stop the ledger refuses it after (LG010; C. com. L622-28), or when the interest it moves goes
    with those days (`_loses`): it claims nothing more, and the calculation keeps it too."""
    live = live.but(state.targets)
    out = _Books(_lawful(live.accruals, events, state.legal_regime))
    for key, charges in live.charges.items():
        out.charges[key] = tuple(
            e for e in charges if not rules.charge_stopped(e.date, key[0], events)
        )
    for item, caps in live.caps.items():
        kept: list[Entry] = []
        openings = [x.date for x in rules.of_kind(events, OPENING, item)]
        for e in sorted(caps, key=lambda e: e.date):
            stopped = any(day <= e.date for day in openings)
            if not stopped and not _loses(e, kept, moves, live.accruals, out.accruals):
                kept.append(e)
        out.caps[item] = tuple(kept)
    return out


def _loses(
    e: Entry,
    kept: Sequence[Entry],
    moves: Sequence[Move],
    before: Mapping[Key, Curve],
    after: Mapping[Key, Curve],
) -> bool:
    """Whether interest the capitalisation `e` moves goes with the days of a stop: on its date, what
    is there for it — the interest to book, with what the opening gave and ops corrected, less what
    payments took by then and the earlier capitalisations moved — is short of it, by more than
    before those days went."""
    item = e.lines[0].item_id
    earlier = _moved(kept)
    for component, amount in _takes(e).items():
        key = (item, component)
        others = sum(m.amount_minor for m in moves if m.key == key and m.date <= e.date)
        needed = amount + sum(a for _day, a in earlier.get(component, ())) - others
        was, now = (_steps(x.get(key, {})).on(e.date) for x in (before, after))
        if max(0, needed - now) > max(0, needed - was):
            return True
    return False


def _steps(curve: Curve) -> _Steps:
    return _Steps((p, _worth(x)) for p, x in curve.items())


def _lines(e: Entry | None) -> tuple[EntryLine, ...]:
    return () if e is None else e.lines


def _takes(cap: Entry) -> dict[str, int]:
    """What a capitalisation takes of each interest component."""
    return {x.component: -x.amount_minor for x in cap.lines if x.amount_minor < 0}


def _moved(caps: Iterable[Entry]) -> dict[str, list[tuple[date, int]]]:
    """What capitalisations take of each interest component, each at its date."""
    out: dict[str, list[tuple[date, int]]] = {}
    for e in caps:
        for component, amount in _takes(e).items():
            out.setdefault(component, []).append((e.date, amount))
    return out


def _replaced(
    r: Replay, days: Sequence[date], books: _Books, live: _Books, state: State
) -> dict[Key, int]:
    """A table replaced after its interest was booked (plan §2.4 row 16): as soon as one instalment
    booked, that the calculation still counts, disappears or falls, the loan's contract interest is
    that of the instalments booked, whatever the new table gives (`_instalments`). What the new
    table takes back, for each of these loans."""
    out: dict[Key, int] = {}
    there = live.but(state.targets).accruals
    for item, table in sorted(state.tables.items()):
        key = (item, SCHEDULE_INTEREST)
        booked = _instalments(r, days, there.get(key, {}), key, _limit(state))
        if gone := _gone(booked, table):
            books.accruals[key], out[key] = booked, gone
    return out


def _instalments(
    r: Replay, days: Sequence[date], booked: Curve, key: Key, limit: date | None
) -> dict[date, tuple[Part, ...]]:
    """The instalments `booked` of a loan as the calculation would book them: those it counts on
    their due date (`Replay.schedule_periods`: not after an acceleration, a judgment or a waiver,
    nor in a stop, but where an opening keeps them), due by the day from which nothing runs
    (`limit`), each on the first posting date from its due date on — its entry's while none comes:
    let go until then, as with the old table, nothing would say it any more."""
    periods = [x for x in r.schedule_periods if (x.item_id, x.component) == key]
    out: dict[date, tuple[Part, ...]] = {}
    for p, parts in booked.items() if days else ():
        for x in parts:
            assert x.due_on is not None  # noqa: S101 - contract interest is the schedule's
            due = x.due_on
            counted = next((y for y in periods if y.start <= due <= y.end), None)
            if counted is None or (limit is not None and due > limit):
                continue
            at = next((q for q in days if q >= due), p)
            same = x if x.kept == counted.kept else replace(x, kept=counted.kept, carried_from="")
            out[at] = (*out.get(at, ()), same)
    return out


def _within(caps: Iterable[Entry], booked: Curve, others: Sequence[Move]) -> tuple[Entry, ...]:
    """A loan's capitalisations when its contract interest is not the calculation's but `booked`:
    each moves no more of it than is there on its day, with what others wrote on it by then
    (`others`: payments, ops' corrections) and the earlier capitalisations."""
    there, moved, out = _steps(booked), 0, []
    for e in sorted(caps, key=lambda e: e.date):
        takes = _takes(e)
        left = there.on(e.date) + sum(m.amount_minor for m in others if m.date <= e.date) - moved
        own = min(takes.get(SCHEDULE_INTEREST, 0), max(0, left))
        moved += own
        new = capitalisation(e.lines[0].item_id, e.date, {**takes, SCHEDULE_INTEREST: own}.items())
        if new.lines:
            out.append(new)
    return tuple(out)


def _only_down(engine: _Books, live: _Books, through: date) -> _Books:
    """A point of the calculation blocked (plan §2.4 rows 14 and 15): compared on the day the books
    were brought to, the engine's figure of a receivable when it is lower than what is booked, else
    what is booked; nothing new either way. A charge adds no posting date: compared on its own day
    when it is later. A capitalisation is lowered interest by interest: compared on its total, it
    would hold one no longer due when another it moves is higher."""
    out = _Books()
    for key, curve in live.accruals.items():
        mine = {p: x for p, x in engine.accruals.get(key, {}).items() if p <= through}
        lower = sum(map(_worth, mine.values())) < sum(map(_worth, curve.values()))
        out.accruals[key] = mine if lower else curve
    for key, charges in live.charges.items():
        last = max(through, *(e.date for e in charges))
        own = tuple(e for e in engine.charges.get(key, ()) if e.date <= last)
        out.charges[key] = own if _total(own) < _total(charges) else charges
    for item, caps in live.caps.items():
        wanted = {e.date: e for e in engine.caps.get(item, ())}
        lowered = (_lowest(wanted[e.date], e) for e in caps if e.date in wanted)
        out.caps[item] = tuple(e for e in lowered if e is not None)
    return out


def _lowest(wanted: Entry, booked: Entry) -> Entry | None:
    """The capitalisation `booked`, each interest it moves lowered to what `wanted` moves of it at
    the same date: none raised, none added. None when nothing is left."""
    due = _takes(wanted)
    moves = [(c, min(amount, due[c])) for c, amount in _takes(booked).items() if c in due]
    return capitalisation(booked.lines[0].item_id, booked.date, moves) if moves else None


def _gone(booked: Curve, table: Mapping[date, int]) -> int:
    """What the table read today takes back of the instalments booked, each one apart (plan §2.4
    row 16): one that disappeared or fell, never the total."""
    due: dict[date, int] = {}
    for parts in booked.values():
        for x in parts:
            if x.due_on is not None:
                due[x.due_on] = due.get(x.due_on, 0) + x.amount_minor
    return sum(max(0, amount - table.get(day, 0)) for day, amount in due.items())


# -- step 2: the floor -----------------------------------------------------------------------------


class _Floor:
    """Capitalisations, then charges, then accruals: what is kept counts for the next. `new`:
    whether something that was not booked may be — not without a calculation."""

    def __init__(  # noqa: PLR0913 - the figure to book, what is booked, what others booked
        self,
        target: _Books,
        live: _Books,
        moves: Sequence[Move],
        since: Mapping[Key, date],
        booked_by: Callable[[Part], str],
        *,
        new: bool,
    ) -> None:
        self.target, self.live, self.booked_by, self.new = target, live, booked_by, new
        self.all_moves, self.since = moves, since
        self.moves: dict[Key, list[Move]] = {}
        for m in moves:
            self.moves.setdefault(m.key, []).append(m)
        self.out = _Books()
        for item in sorted({*target.caps, *live.caps}):
            self.out.caps[item] = self._capitalisations(item)
        for key in sorted({*target.charges, *live.charges}):
            self.out.charges[key] = self._charges(key)
        for key in sorted({*target.accruals, *live.accruals}):
            self.out.accruals[key] = self._accrued(key, self.out.caps.get(key[0], ()))

    def _taken(
        self, key: Key, moved: Iterable[tuple[date, int]] = ()
    ) -> tuple[_Steps, date | None]:
        return _taken(self.moves.get(key, ()), moved, self.since.get(key))

    def _standing(self, item: str, caps: Iterable[Entry]) -> dict[str, list[tuple[date, int]]]:
        """What `caps` move of each interest component that keeps it booked. One booked today does,
        whole; one that takes the place of a booked one — corrected at its date, or moved with it —
        up to what that one moved; a new one never holds booked interest back."""
        wanted = {e.date: e for e in caps}
        there = {e.date: e for e in self.live.caps.get(item, ())}
        moved = iter([e for d, e in sorted(there.items()) if d not in wanted])
        out: dict[str, list[tuple[date, int]]] = {}
        for d, e in sorted(wanted.items()):
            if (old := there.get(d) or next(moved, None)) is None:
                continue
            had = _takes(old)
            for component, amount in _takes(e).items():
                out.setdefault(component, []).append((d, min(amount, had.get(component, 0))))
        return out

    def _accrued(self, key: Key, caps: Iterable[Entry]) -> dict[date, tuple[Part, ...]]:
        wanted, there = self.target.accruals.get(key, {}), self.live.accruals.get(key, {})
        moved = self._standing(key[0], caps).get(key[1], ())
        kept = held(self.moves.get(key, ()), moved, self.since.get(key), wanted) if there else ()
        return floor(wanted, there, kept, self.booked_by) if kept else dict(wanted)

    def _holds(self, item: str, caps: Sequence[Entry]) -> bool:
        """Whether the ledger can hold these capitalisations: what payments took of the capitalised
        interest, and the interest each moves, still there at its date (LG010, I6)."""
        put = _Steps((e.date, _total([e])) for e in caps)
        if not _covers(put, *self._taken((item, CAPITALISED))):
            return False
        for component, moved in _moved(caps).items():
            key = (item, component)
            booked = _steps(self._accrued(key, caps))
            if not _covers(booked, *self._taken(key, moved)):
                return False
        return True

    def _capitalisations(self, item: str) -> tuple[Entry, ...]:
        """The wanted ones when the ledger can hold them all; else as many of them as it can, the
        others left as they are booked, or lowered interest by interest to what is wanted
        (`_lowest`): of several ways, the one that keeps the least interest."""
        now = {e.date: e for e in self.live.caps.get(item, ())}
        wanted = {e.date: e for e in self.target.caps.get(item, ())}
        lowered = {d: _lowest(wanted[d], now[d]) for d in {*now} & {*wanted}}
        if not self.new:  # one lowered or gone: a new one, or one raised, needs a calculation
            wanted = {d: e for d, e in lowered.items() if e is not None}
        same = {d for d in {*now} & {*wanted} if _same(now[d], wanted[d])}
        days = sorted({*now, *wanted} - same)
        instead: dict[date, list[Entry | None]] = {d: [now.get(d)] for d in days}
        for d in {*lowered} & {*days}:
            if all(_lines(lowered[d]) != _lines(e) for e in (now[d], wanted.get(d))):
                instead[d].append(lowered[d])
        for n in range(len(days) + 1):  # n = all of them: as booked, which the ledger holds
            ways = (
                _with(wanted, dict(zip(left, chosen, strict=True)))
                for left in itertools.combinations(days, n)
                for chosen in itertools.product(*(instead[d] for d in left))
            )
            if can := [caps for caps in ways if self._holds(item, caps)]:
                return min(can, key=lambda caps: self._interest(item, caps))
        return tuple(now.values())

    def _interest(self, item: str, caps: Sequence[Entry]) -> int:
        """What stays booked of the item's interest with these capitalisations."""
        curves = (self._accrued((item, component), caps) for component in INTEREST_COMPONENTS)
        return sum(_worth(x) for curve in curves for x in curve.values())

    def _charges(self, key: Key) -> tuple[Entry, ...]:
        taken = self._taken(key)

        def holds(charges: Iterable[Entry]) -> bool:
            return _covers(_Steps((e.date, _total([e])) for e in charges), *taken)

        wanted, kept = self.target.charges.get(key, ()), list(self.live.charges.get(key, ()))
        if holds(wanted):  # one raised needs a calculation
            return wanted if self.new or _total(wanted) <= _total(kept) else tuple(kept)
        # what payments took of one keeps it whole, and no more than it takes; nothing is added
        for e in sorted(kept, key=lambda e: e.date, reverse=True):
            rest = [x for x in kept if x is not e]
            if holds(rest):
                kept = rest
        return tuple(kept)

    # -- what waits --------------------------------------------------------------------------------

    def _without_returned(self) -> _Floor:
        """The books this night leaves, corrected again had the payments returned since never come,
        each receivable still looked at from its first credit on: what they keep, the payments still
        there hold, or ops took off. A capitalisation those payments alone keep out is there."""
        gone = {m.cash_id for m in self.all_moves if m.returned}
        if not gone:
            return self
        moves = [m for m in self.all_moves if m.cash_id not in gone]
        return _Floor(self.target, self.out, moves, self.since, _no_one, new=True)

    def waiting(self, kept: Sequence[Key], forfeited: Callable[[str], bool]) -> list[Reason]:
        """What is booked and is not the figure to book, because payments took it: on `kept`, the
        receivables where the two differ."""
        there = self._without_returned().out if kept else self.out
        out: list[Reason] = []
        for key in kept:
            if key[1] == CAPITALISED:
                # it moves interest inside the item: nothing more is claimed, no amount waits
                alone = _all_same(there.on(key), self.target.on(key))
                code = PAYMENT_RETURNED if alone else ALREADY_PAID
                out.append(
                    Reason(REVIEW, INTEREST_FORFEITED if forfeited(key[0]) else code, 0, *key)
                )
                continue
            due = _total(self.target.on(key))
            over = _total(self.out.on(key)) - due
            paid = _total(there.on(key)) - due
            if over < 0:  # a charge kept below the calculation's: no other one is posted beside it
                split = [(CHARGE_TO_COMPLETE, -over)]
            elif forfeited(key[0]):
                split = [(INTEREST_FORFEITED, over)]
            else:
                split = [(ALREADY_PAID, paid), (PAYMENT_RETURNED, over - paid)]
            out += [Reason(REVIEW, code, amount, *key) for code, amount in split if amount > 0]
        return out


def _with(wanted: Mapping[date, Entry], instead: Mapping[date, Entry | None]) -> tuple[Entry, ...]:
    """The wanted entries, in date order, but on the days of `instead`: its own, or none."""
    chosen = {**wanted, **instead}
    return tuple(e for d in sorted(chosen) if (e := chosen[d]) is not None)


def _differ(a: _Books, b: _Books) -> list[Key]:
    """The receivables on which the two books have not the same entries: interest, then charges,
    then capitalised interest."""
    keys = [
        *sorted({*a.accruals, *b.accruals}),
        *sorted({*a.charges, *b.charges}),
        *((item, CAPITALISED) for item in sorted({*a.caps, *b.caps})),
    ]
    return [key for key in dict.fromkeys(keys) if not _all_same(a.on(key), b.on(key))]


# -- step 3: the comparison ------------------------------------------------------------------------


def _compose(books: _Books) -> list[Entry]:
    """The wanted entries: one accrual per date for the whole file."""
    per_day: dict[date, list[Part]] = {}
    for curve in books.accruals.values():
        for p, parts in curve.items():
            per_day.setdefault(p, []).extend(parts)
    out = [accrual(p, parts) for p, parts in per_day.items() if parts]
    out += [e for x in books.charges.values() for e in x]
    out += [e for x in books.caps.values() for e in x]
    return out


def compare(wanted: Iterable[Entry], live: Iterable[Booked], *, calculated: bool) -> Plan | None:
    """What to reverse and what to post for the ledger to hold `wanted`; None when it does. Each
    live entry answers one wanted entry at most."""
    left = {e.ident: e for e in wanted}
    reversals = []
    for b in sorted(live, key=lambda b: (entry_order(b.entry), b.idempotency_key)):
        if (e := left.get(b.entry.ident)) is not None and _same(e, b.entry):
            del left[b.entry.ident]
        else:
            reversals.append(b)
    if not reversals and not left:
        return None
    replaced = {b.entry.ident: b.entry.id for b in reversals}

    def replaces(e: Entry) -> str:
        if calculated:
            return replaced.get(e.ident, "")
        alike = [b.entry for b in reversals if b.entry.kind == e.kind]
        alike = [x for x in alike if x.key == e.key] or alike
        before = [x for x in alike if x.date <= e.date]  # the one of its own date the last
        return before[-1].id if before else alike[0].id if alike else ""

    postings = [Posting(_carried(e, reversals), replaces(e)) for e in left.values()]
    return Plan(
        tuple(reversed(reversals)),
        tuple(sorted(postings, key=lambda x: entry_order(x.entry))),
        calculated,
    )


def _carried(e: Entry, reversals: Sequence[Booked]) -> Entry:
    """The parts of `e` that an entry reversed booked as they are, naming it."""
    owner = {id(x): b.entry.id for b in reversals for x in b.entry.parts}
    if not any(id(x) in owner for x in e.parts):
        return e
    parts = (replace(x, carried_from=owner[id(x)]) if id(x) in owner else x for x in e.parts)
    return replace(e, parts=tuple(parts))


def apply(
    live: Iterable[Booked], plan: Plan, *, run_id: str, account_id: str
) -> tuple[Booked, ...]:
    """The live entries once the plan is posted, under the keys it is posted with
    (`eng:<run>:<account>:<n>`, in the order of its postings; the ledger gives the ids)."""
    gone = {b.idempotency_key for b in plan.reversals}
    kept = [b for b in live if b.idempotency_key not in gone]
    for n, x in enumerate(plan.postings, 1):
        key = f"eng:{run_id}:{account_id}:{n}"
        kept.append(Booked(replace(x.entry, id=key), key))
    return tuple(kept)


# -- payments the calculation splits otherwise (plan §2.3) -----------------------------------------


def split_differs(r: Replay, moves: Iterable[Move]) -> tuple[str, ...]:
    """The payments whose live allocation has not the lines the calculation gives it: one returned
    or taken back is never split again, one the calculation does not impute (from the day the file
    is hors calcul) is not its own."""
    given: dict[str, dict[Key, int]] = {}
    for c in r.cash:
        own = given.setdefault(c.cash_id, {})
        for x in c.lines:
            key = (x.item_id, x.component)
            own[key] = own.get(key, 0) + x.amount_minor
    returned: set[str] = set()
    booked: dict[str, dict[Key, int]] = {}
    for m in moves:
        if m.returned:
            returned.add(m.cash_id)
        elif m.cash_id:
            own = booked.setdefault(m.cash_id, {})
            own[m.key] = own.get(m.key, 0) - m.amount_minor
    return tuple(
        sorted(
            k for k, own in booked.items() if k in given and k not in returned and own != given[k]
        )
    )


def money_left(r: Replay, left_minor: int) -> int:
    """What is left of the file's payments while the calculation says something is owed: money the
    debtor already paid, never an overpayment to refund (plan §2.3)."""
    return left_minor if left_minor > 0 and r.totals()["total"] > 0 else 0


# -- the whole decision ----------------------------------------------------------------------------


def decide(r: Replay | None, ledger: Ledger, state: State, events: Iterable[Event]) -> Decision:
    """What to do with one file, in this order: a closed file gets nothing; one whose ledger is not
    what was posted gets nothing either (a drift is never repaired in silence); nor one whose pack
    has no active version. Then the three steps of the module's docstring. `r` is the reading the
    card uses (`value_dates.choose`), through `state.through`; None for a file blocked in the
    loader."""
    nothing = Decision(None, posted_through=state.posted_through, targets=state.targets)
    if state.closed:
        return nothing
    if posted(ledger.entries) != state.posted:
        return replace(nothing, reasons=(Reason(REVIEW, LEDGER_DRIFT),))
    if not state.active:
        return nothing
    if r is not None and r.through != state.through:
        raise ValueError("the calculation is not of the day the file is decided on")
    known = [e for e in live_events(events) if e.date <= state.through]
    reasons: list[Reason] = []
    if state.gap is not None and state.gap <= state.through:
        reasons.append(Reason(PROVISIONAL, TO_ACTIVATE, since=max(state.gap, state.start)))
    if state.ownership_boundary:
        reasons.append(Reason(BLOCKED, OWNERSHIP))
    if r is None or not r.computable or state.ownership_boundary or state.legal_date_missing:
        made = _uncalculated(ledger, state, known)
    else:
        made = _calculated(r, ledger, state, known)
    return replace(made, reasons=(*reasons, *made.reasons))


def _uncalculated(ledger: Ledger, state: State, events: Sequence[Event]) -> Decision:
    live = _Books.of(b.entry for b in ledger.entries)
    wanted = _outside(live, ledger.moves, events, state)
    made = _floored(wanted, live, ledger, state, events, calculated=False)
    return replace(made, posted_through=state.posted_through)


def _calculated(r: Replay, ledger: Ledger, state: State, events: Sequence[Event]) -> Decision:
    days = dates(r, ledger.moves, state)
    blocked = any(s.blocks for s in r.statuses)
    if blocked:
        days = _with_booked(days, ledger.entries, state)
    entries = engine_entries(r, days, before=_limit(state)) if days else ()
    if blocked or state.tables or _forfeitures(events) or _lowers(entries, ledger.entries):
        live = _Books.of(b.entry for b in ledger.entries)
        wanted = _Books.of(entries)
        replaced = _replaced(r, days, wanted, live, state)
        if blocked:
            wanted = _only_down(wanted, live, state.posted_through or date.min)
        for key in replaced:
            item, own = key[0], [m for m in ledger.moves if m.key == key]
            wanted.caps[item] = _within(
                wanted.caps.get(item, ()), wanted.accruals.get(key, {}), own
            )
        waits = [Reason(REVIEW, SCHEDULE_REPLACED, gone, *key) for key, gone in replaced.items()]
        made = _floored(wanted, live, ledger, state, events, waits=waits, calculated=True)
    else:  # nothing goes down: the engine's entries are what is wanted
        made = Decision(compare(entries, ledger.entries, calculated=True))
    if blocked:  # nothing new is booked, no figure is shown
        stay = (t for t in state.targets if _stays(t.key, wanted, live))
        return replace(made, posted_through=state.posted_through, targets=(*made.targets, *stay))
    ever = made.plan is not None or state.posted_through is not None
    return replace(
        made,
        reasons=(*made.reasons, *_to_restate(r, ledger)),
        posted_through=days[-1] if days and ever else state.posted_through,
    )


def _stays(key: Key, wanted: _Books, live: _Books) -> bool:
    """Whether what is booked of a receivable is what is wanted: a point of the calculation blocked,
    nothing lower. What its lawful days were known to be then stays known."""
    return _all_same(wanted.on(key), live.on(key))


def _with_booked(days: tuple[date, ...], live: Iterable[Booked], state: State) -> tuple[date, ...]:
    """The posting dates, with those of the interest booked and the day the books were brought to,
    though they are none any more: a judgment voided since. What is booked is compared there."""
    if not days:
        return days
    booked = {b.entry.date for b in live if b.entry.kind == "accrual"}
    last = min(d for d in (_limit(state), state.through) if d is not None)
    return tuple(sorted({*days, *(d for d in {*booked, state.posted_through} if d and d <= last)}))


def _lowers(entries: Sequence[Entry], live: Iterable[Booked]) -> bool:
    """Whether the engine's entries take anything back of what is booked, at any date, or change a
    capitalisation. If not, no floor holds: each of them is booked as it is."""
    booked = [b.entry for b in live]
    wanted = {e.ident: e for e in entries if e.kind != "accrual"}
    single = {e.ident: e for e in booked if e.kind != "accrual"}
    if any((x := wanted.get(k)) is None or not _same(x, e) for k, e in single.items()):
        return True
    if any(e.kind == "capitalisation" and k not in single for k, e in wanted.items()):
        return True
    steps: dict[Key, dict[date, int]] = {}
    for sign, some in ((1, entries), (-1, booked)):
        for e in some:
            for line in e.lines if e.kind == "accrual" else ():
                per = steps.setdefault((line.item_id, line.component), {})
                per[e.date] = per.get(e.date, 0) + sign * line.amount_minor
    return any(min(_Steps(per.items()).totals) < 0 for per in steps.values())


def _floored(  # noqa: PLR0913 - step 1's figure and what it says waits, what is booked, the facts
    wanted: _Books,
    live: _Books,
    ledger: Ledger,
    state: State,
    events: Sequence[Event],
    *,
    waits: Sequence[Reason] = (),
    calculated: bool,
) -> Decision:
    """Steps 2 and 3: the plan, what waits, and the figure to book where the floor keeps the books
    from it. A forfeiture of the interest first (plan §2.4 row 6): nothing of the engine's is due on
    the loans it concerns."""
    found = _forfeitures(events)

    def forfeited(item: str) -> bool:
        return any(rules.concerns(e, item) for e in found)

    if found:
        wanted.accruals = {k: x for k, x in wanted.accruals.items() if not forfeited(k[0])}
        wanted.charges = {k: x for k, x in wanted.charges.items() if not forfeited(k[0])}
        wanted.caps = {i: x for i, x in wanted.caps.items() if not forfeited(i)}
        waits = [x for x in waits if x.item_id is None or not forfeited(x.item_id)]
    since = dict(ledger.capitalised)
    for m in ledger.moves:
        if m.cash_id and not m.returned and m.amount_minor < 0:
            since[m.key] = min(m.date, since.get(m.key, m.date))
    floor_ = _Floor(
        wanted, live, ledger.moves, since, lambda x: _booked_by(x, ledger), new=calculated
    )
    books = _compose(floor_.out)
    plan = compare(books, ledger.entries, calculated=calculated)
    if plan is not None and state.legal_date_missing:
        plan = _reversals_only(plan, ledger.entries, books)
    kept = _differ(wanted, floor_.out)
    waits = (*waits, *floor_.waiting(kept, forfeited))
    if state.legal_date_missing:  # what waits for the date may be what was to book again
        kept += [t.key for t in state.targets if t.key not in kept]
    return Decision(plan, waits, targets=tuple(Target(*key, wanted.on(key)) for key in kept))


def _booked_by(part: Part, ledger: Ledger) -> str:
    """The live entry `part` itself is a part of."""
    return next(b.entry.id for b in ledger.entries if any(x is part for x in b.entry.parts))


def _to_restate(r: Replay, ledger: Ledger) -> list[Reason]:
    out = []
    if differs := split_differs(r, ledger.moves):
        out.append(Reason(REVIEW, RESTATEMENT, cash_ids=differs))
    if left := money_left(r, ledger.left_minor):
        out.append(Reason(REVIEW, TO_REALLOCATE, left))
    return out


def _reversals_only(plan: Plan, live: Iterable[Booked], wanted: Iterable[Entry]) -> Plan | None:
    """The ledger takes no new entry while a hold has no legal date (LG010): what is posted waits
    for the date, and what is reversed waits with it when the entries left would hold less than
    `wanted` on any day. One that is to be posted again at its date always waits; one that goes may
    let another go (a capitalisation, the interest it moved)."""
    again = {x.entry.ident for x in plan.postings}
    due, there = _by_receivable(wanted), _by_receivable(b.entry for b in live)
    left = [b for b in plan.reversals if b.entry.ident not in again]
    gone: set[str] = set()
    while True:
        stay = []
        for b in left:
            if _spared(b.entry, there, due):
                gone.add(b.entry.id)
                for x in b.entry.lines:
                    there[x.item_id, x.component].append((b.entry.date, -x.amount_minor))
            else:
                stay.append(b)
        if len(stay) == len(left):  # nothing more goes
            break
        left = stay
    reversals = tuple(b for b in plan.reversals if b.entry.id in gone)
    return Plan(reversals, (), plan.calculated) if reversals else None


def _by_receivable(entries: Iterable[Entry]) -> dict[Key, list[tuple[date, int]]]:
    out: dict[Key, list[tuple[date, int]]] = {}
    for e in entries:
        for x in e.lines:
            out.setdefault((x.item_id, x.component), []).append((e.date, x.amount_minor))
    return out


def _spared(
    e: Entry,
    there: Mapping[Key, Sequence[tuple[date, int]]],
    due: Mapping[Key, Sequence[tuple[date, int]]],
) -> bool:
    """Whether `there` without `e` still holds `due` every day."""
    for x in e.lines:
        key = (x.item_id, x.component)
        left, wanted = _Steps([*there[key], (e.date, -x.amount_minor)]), _Steps(due.get(key, ()))
        if any(left.on(d) < wanted.on(d) for d in (*left.days, *wanted.days)):
            return False
    return True


__all__ = [
    "Booked",
    "Decision",
    "Ledger",
    "Move",
    "Plan",
    "Posted",
    "Posting",
    "Reason",
    "State",
    "apply",
    "compare",
    "dates",
    "decide",
    "floor",
    "held",
    "money_left",
    "outside_stops",
    "posted",
    "split_differs",
    "status",
]
