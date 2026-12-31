"""The posting's properties (plan docs/design/m3c-1-plan.md §7): generated files of the four claim
types live several nights — payments by the bank or to the client, taken back or not, set off,
gestures of ops, events recorded late and voided, disputes placed and lifted, closes, nights
without a calculation — on a test-only ledger that is a plain list (`posting_world`), its payments
allocated by the ledger's own waterfall, never by the calculation.

Each property has its own oracle, written here from the ledger's rows and the calculation's
economic lines (a base, a rate, two days), never with a function of `engine.posting` or
`engine.plan`: interest is summed day by day in exact fractions and rounded once, balances date by
date over the whole list. Lists and counts, never sets, so a duplicate shows."""

from __future__ import annotations

import os
from collections import Counter
from collections.abc import Callable, Iterable
from copy import deepcopy
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from fractions import Fraction
from typing import Any

from engine_helpers import (
    B2B,
    B2C,
    CONSUMER,
    PRO,
    b2b,
    fixture_pack,
    loan_events,
    pro,
    tables,
    with_,
)
from engine_strategies import days
from hypothesis import HealthCheck, given, seed, settings
from hypothesis import strategies as st
from posting_world import ENGINE_KINDS, MONEY_KINDS, Row, World
from test_engine_properties import b2b_files, b2c_files, consumer_files, pro_files

from collectoo_worker.engine import facts as f
from collectoo_worker.engine import posting as po
from collectoo_worker.engine import schedule as sc
from collectoo_worker.engine.packs import COMPONENTS
from collectoo_worker.engine.plan import Part
from collectoo_worker.engine.replay import NoticesRead, Replay, replay

EXAMPLES = int(os.environ.get("POSTING_EXAMPLES", "60"))
PROPS = settings(max_examples=EXAMPLES, deadline=None, suppress_health_check=list(HealthCheck))
ONE = timedelta(days=1)
LAST = date(2027, 6, 30)
CAP, SELLER = "capitalised_interest", "accrued_interest"
Key = tuple[str, str]
FILES = {B2B: b2b_files, B2C: b2c_files, CONSUMER: consumer_files, PRO: pro_files}
FLOORS = {po.ALREADY_PAID, po.PAYMENT_RETURNED, po.INTEREST_FORFEITED, po.SCHEDULE_REPLACED}


# -- the story of a file ---------------------------------------------------------------------------


@dataclass
class Story:
    """A file and what happens to it, one night after the other. `known`: the events recorded by
    now; `closes`: the months closed by now."""

    code: str
    world: World
    nights: tuple[date, ...]
    events: tuple[f.Event, ...]
    known: list[f.Event] = field(default_factory=list)
    closes: list[date] = field(default_factory=list)


def _months(a: date, b: date) -> list[date]:
    out = []
    for n in range(a.year * 12 + a.month, b.year * 12 + b.month):
        out.append(date(n // 12, n % 12 + 1, 1))
    return [x for x in out if a < x <= b]


@st.composite
def stories(draw: st.DrawFn, codes: tuple[str, ...] = (B2B, B2C, CONSUMER, PRO)) -> Story:
    code = draw(st.sampled_from(codes))
    facts = _with_the_seller_s(draw, draw(FILES[code]()))
    world = World(with_(facts, cash=(), events=(), holds=()), [fixture_pack(code)], tables())
    nights = sorted(draw(st.lists(days(facts.servicing_start, LAST), min_size=3, max_size=5)))
    return Story(code, world, tuple(nights), facts.events)


def _with_the_seller_s(draw: st.DrawFn, facts: f.Facts) -> f.Facts:
    """The file, one time in three with interest the seller claimed at our start, which no accrual
    of ours holds."""
    if draw(st.integers(0, 2)):
        return facts
    owed = f.Delta(facts.items[0].id, SELLER, facts.servicing_start, draw(st.integers(1, 90_000)))
    return with_(facts, deltas=(*facts.deltas, owed))


@st.composite
def capitalising(draw: st.DrawFn) -> Story:
    """A professional loan accelerated more than a year before its last nights: its late interest is
    capitalised once, twice or three times. One time in two, a second loan whose acceleration cannot
    be read once it is recorded: a point of the file is blocked, beside the capitalisations."""
    acc = draw(days(date(2024, 2, 10), date(2026, 3, 1)))
    start = date(2024, 1, 10)
    facts = pro(
        start=start,
        principal=draw(st.integers(1_000, 3_000_000)),
        events=[
            replace(e, item_id="P-1") for e in loan_events(acc - timedelta(days=10), acc, days=8)
        ],
    )
    unreadable: tuple[f.Event, ...] = ()
    if draw(st.booleans()):
        lines = sc.rebuild(
            "P-2",
            principal_minor=1_300_000,
            rate_micro=2_900_000,
            months=60,
            first_due=date(2023, 3, 5),
        )
        facts = with_(
            facts,
            items=(*facts.items, f.Item("P-2", "loan_principal", issue_date=date(2023, 2, 1))),
            deltas=(*facts.deltas, f.Delta("P-2", "principal", start, 900_000)),
            schedule=(*facts.schedule, *lines),
        )
        when = draw(days(start, LAST))
        unreadable = (f.Event("DT-2", "acceleration", when, "P-2", details={}),)
    facts = _with_the_seller_s(draw, facts)
    world = World(with_(facts, cash=()), [fixture_pack(PRO)], tables())
    since = days(acc + timedelta(days=300), LAST)
    nights = sorted(draw(st.lists(since, min_size=3, max_size=5)))
    return Story(PRO, world, tuple(nights), unreadable, known=list(facts.events))


def lives() -> st.SearchStrategy[Story]:
    return st.one_of(stories(), stories(), capitalising())


def _happen(draw: Any, story: Story, today: date) -> None:
    """What comes in before the night of `today`."""
    w = story.world
    start = w.facts.servicing_start
    story.closes += [
        m for m in _months(start, today) if m not in story.closes and draw(st.integers(0, 3))
    ]
    for _ in range(draw(st.integers(1, 4))):
        many = [_money, _money, _late, _late, _learn, _back, _back, _void, _other]
        what = draw(st.sampled_from(many))
        what(draw, story, draw(days(start, today)))
    w.facts = with_(w.facts, events=tuple(story.known))


def _money(draw: Any, story: Story, day: date) -> None:
    amount = draw(st.one_of(st.integers(1, 20_000), st.integers(1, 2_000_000)))
    kind = draw(st.sampled_from(["payment", "payment", "direct_payment"]))
    story.world.pay(f"X{len(story.world.rows)}", day, amount, kind=kind)


def _back(draw: Any, story: Story, day: date) -> None:
    rows = story.world.rows
    gone = [r.reverses for r in rows]
    live = [r for r in rows if r.kind in MONEY_KINDS and r.id not in gone]
    if live:
        row = draw(st.sampled_from(live))
        story.world.back(row.id, draw(st.sampled_from([row.day, max(row.day, day)])))


def _learn(draw: Any, story: Story, _day: date) -> None:
    """One of the file's events."""
    left = [e for e in story.events if e not in story.known]
    if left:
        story.known.append(draw(st.sampled_from(left)))


FROZEN = ("judgment", "interest_forfeiture")
LATE = ("opening", "admissible", "delay", "opening", "delay", *FROZEN)


def _late(draw: Any, story: Story, day: date, kinds: tuple[str, ...] = LATE) -> None:
    """A stop, a judgment or a forfeiture of the interest, dated in the days already booked."""
    kind = draw(st.sampled_from(kinds))
    name = f"LATE{len(story.known)}"
    if kind == "opening":
        details = {"kind": draw(st.sampled_from(["sauvegarde", "redressement", "liquidation"]))}
        event = f.Event(name, "collective_proceeding_opened", day, details=details)
    elif kind == "admissible":
        event = f.Event(name, "surendettement_admissible", day)
    elif kind in FROZEN:
        event = f.Event(name, kind, day)
    else:
        until = day + timedelta(draw(st.integers(0, 90)))
        span = {"from": day.isoformat(), "to": until.isoformat()}
        event = f.Event(name, "judicial_delay", day, details=span)
    story.known.append(event)


def _void(draw: Any, story: Story, day: date) -> None:
    """An event recorded by mistake; an acceleration may be recorded again at another day, earlier
    or later, and with it its indemnity and its capitalisations."""
    voided = [e.voids for e in story.known]
    can = [e for e in story.known if e.voids is None and e.id not in voided]
    if can:
        e = draw(st.sampled_from(can))
        story.known.append(replace(e, id=f"V-{e.id}", voids=e.id, details={}))
        if e.kind == "acceleration" and draw(st.booleans()):
            story.known.append(replace(e, id=f"{e.id}+", date=day))


def _other(draw: Any, story: Story, day: date) -> None:
    """A dispute, a waiver from origin, another late margin, an interest ops raise, a set-off of
    principal, a gesture of ops on interest: the last two never take a receivable below zero at any
    later date, as the ledger refuses."""
    w = story.world
    kind = draw(st.sampled_from(["hold", "waiver", "margin", "raise", "off", "gesture"]))
    if kind == "margin":
        if story.code == PRO:
            margin = draw(st.sampled_from(["1", "2", "3.01", "4", "6"]))
            terms = {**w.facts.contract_terms, "late_margin_pp": margin}
            w.facts = with_(w.facts, contract_terms=terms)
        return
    if kind == "hold":
        lifted = draw(st.one_of(st.none(), days(day, LAST)))
        w.facts = with_(w.facts, holds=(f.Hold("H", "dispute", day, lifted),))
        return
    if kind == "waiver":
        first = w.facts.claim_policies[0]
        one = st.sampled_from(sorted(first.claimed))  # as often one claim alone, as any of them
        kept = draw(st.one_of(st.sets(one), one.map(lambda c: set(first.claimed) - {c})))
        waiver = replace(first, claimed=frozenset(kept), waiver_scope="from_origin", version=2)
        w.facts = with_(w.facts, claim_policies=(first, waiver))
        return
    family = "principal" if kind == "off" else "interest"
    keys = [k for k in _receivables(w.rows) if COMPONENTS[k[1]] == family]
    if not keys:
        return
    key = draw(st.sampled_from(keys))
    if kind == "raise":
        w.correct(day, (*key, draw(st.integers(1, 20_000))))
        return
    if (room := _low(_all(w.rows, key), day)) > 0:
        amount = draw(st.integers(1, room))
        if kind == "off":
            w.set_off(f"X{len(w.rows)}", day, [(*key, amount)])
        else:
            w.correct(day, (*key, -amount))


# -- oracles: the ledger's rows, read naively ------------------------------------------------------


def _receivables(rows: Iterable[Row]) -> list[Key]:
    return sorted({(i, c) for r in rows for i, c, _a in r.lines})


def _all(rows: Iterable[Row], key: Key) -> list[tuple[date, int]]:
    return [(r.day, a) for r in rows for i, c, a in r.lines if (i, c) == key]


def _low(moves: list[tuple[date, int]], since: date) -> int:
    """The lowest balance on any day from `since`, over the whole list each time."""
    stops = [since, *(d for d, _a in moves if d > since)]
    return min(sum(a for d, a in moves if d <= day) for day in stops)


def _engine_rows(rows: list[Row]) -> tuple[list[Row], list[Row]]:
    """The engine's rows with their reversals, and all the others."""
    ids = {r.id for r in rows if r.kind in ENGINE_KINDS}
    mine = [r for r in rows if r.id in ids or r.reverses in ids]
    return mine, [r for r in rows if r not in mine]


def _live(rows: list[Row]) -> list[Row]:
    gone = [r.reverses for r in rows]
    return [r for r in rows if r.kind in ENGINE_KINDS and r.id not in gone]


def _first_credit(rows: list[Row], key: Key) -> date | None:
    """The first day money, of any kind, returned since or not, or a capitalisation lowered it."""
    return min(
        (
            r.day
            for r in rows
            if r.kind in (*MONEY_KINDS, "capitalisation")
            for i, c, a in r.lines
            if (i, c) == key and a < 0
        ),
        default=None,
    )


def _in_their_place(was: list[Row], live: list[Row]) -> list[Row]:
    """Tonight's capitalisations, each for what it moves of what the one whose place it takes moved:
    the one of its item and date, else the first of those gone; none for a new one."""
    out = []
    old = [x for x in was if x.kind == "capitalisation"]
    dates = [(x.lines[0][0], x.day) for x in live if x.kind == "capitalisation"]
    gone = [x for x in sorted(old, key=lambda x: x.day) if (x.lines[0][0], x.day) not in dates]
    for x in sorted(live, key=lambda x: x.day):
        if x.kind != "capitalisation":
            continue
        item = x.lines[0][0]
        mine = [y for y in old if (y.lines[0][0], y.day) == (item, x.day)]
        if not mine and (left := [y for y in gone if y.lines[0][0] == item]):
            mine = [left[0]]
            gone.remove(left[0])
        taken = [
            (i, c, max(a, b))
            for i, c, a in x.lines
            for y in mine
            for j, k, b in y.lines
            if (i, c) == (j, k) and a < 0
        ]
        out.append(replace(x, lines=tuple(taken)))
    return out


def _held_beyond(
    rows: list[Row], key: Key, capitals: list[Row], due: Callable[[date], int], when: Iterable[date]
) -> list[tuple[int, int]]:
    """Each day from the first payment on when the figure to book, `due`, is lower than what others
    than the engine took off, less what they put on: that, and what is missing of it. The
    capitalisations that stay booked, corrected or not, count with the payments
    (`_in_their_place`), and one reversed since opens the period all the same. Looked at on the days
    `when` too, whatever moved."""
    _mine, others = _engine_rows(rows)
    others = [*others, *capitals]
    first = _first_credit(rows, key)
    if first is None:
        return []
    moves = _all(others, key)
    out = []
    for day in (first, *(d for d, _ in moves), *when):
        taken = -sum(a for d, a in moves if d <= day)
        if day >= first and taken > due(day):
            out.append((taken, taken - due(day)))
    return out


def _to_be_booked(due: int, there: int, held: list[tuple[int, int]]) -> int:
    """Plan §2.2 step 2, for one date: the figure to book, or what is booked now where payments took
    more, no more than they held, nor above the figure by more than what is missing."""
    return max([due, *(min(there, taken, due + missing) for taken, missing in held)])


# -- oracles: the calculation, day by day ----------------------------------------------------------


def _half_up(x: Fraction) -> int:
    return (2 * x.numerator + x.denominator) // (2 * x.denominator)


def _per_day(base: int | None, rate: int | None, basis: int | None) -> Fraction:
    assert base is not None and rate is not None and basis is not None
    return Fraction(base * rate, 100 * 10**6 * basis)


def _due(r: Replay, key: Key, day: date) -> int:
    """The engine's interest on a receivable for the days before `day`, each economic line summed
    day by day and rounded once, with the instalments due by that day."""
    total = 0
    for x in r.lines:
        if (x.item_id, x.component) != key:
            continue
        exact, d = Fraction(0), x.start
        while d < min(x.end, day):
            exact += _per_day(x.base_minor, x.rate_micro, x.basis)
            d += ONE
        total += _half_up(exact)
    points = [p for p in r.schedule_interest if (p.item_id, p.component) == key and p.date <= day]
    return total + sum(p.amount_minor for p in points)


def _posting_dates(w: World, r: Replay, closes: Iterable[date]) -> list[date]:
    """The plan's §2.1, from the ledger's rows."""
    start = w.facts.servicing_start
    gone = {r.reverses for r in w.rows}
    money = [x for x in w.rows if x.kind in MONEY_KINDS or (x.id in gone and x.kind in MONEY_KINDS)]
    backs = [x for x in w.rows if x.reverses in [m.id for m in money]]
    out = {start, *closes, *(x.day for x in (*money, *backs)), *(c.date for c in r.capitalisations)}
    frozen = [s for s in r.statuses if s.state == "hors_calcul" and s.since == r.frozen_from]
    if r.frozen_from is not None and [s.reason for s in frozen] != ["interest_forfeiture"]:
        out.add(r.frozen_from)
    return sorted(d for d in out if start <= d <= r.through)


def _forfeited(w: World, today: date) -> bool:
    voided = [e.voids for e in w.facts.events]
    return any(
        e.kind == "interest_forfeiture"
        and e.id not in voided
        and e.voids is None
        and e.date <= today
        for e in w.facts.events
    )


def _stops(w: World, today: date) -> tuple[list[date], list[f.Event], list[tuple[date, date]]]:
    voided = [e.voids for e in w.facts.events]
    live = [e for e in w.facts.events if e.voids is None and e.id not in voided and e.date <= today]
    return (
        [e.date for e in live if e.kind == "surendettement_admissible"],
        [e for e in live if e.kind == "collective_proceeding_opened"],
        [
            (date.fromisoformat(e.details["from"]), date.fromisoformat(e.details["to"]))
            for e in live
            if e.kind == "judicial_delay"
        ],
    )


def _stopped(w: World, x: Part, day: date, today: date) -> bool:
    """Whether the law stops `x` on `day` (plan §4.3), read again event by event."""
    admissions, openings, delays = _stops(w, today)
    if any(day >= a for a in admissions):
        return True
    for e in openings:
        keeps = (
            x.kept
            and w.facts.legal_regime == "professional_credit"
            and e.details["kind"] in ("sauvegarde", "redressement")
        )
        if day >= e.date and not keeps:
            return True
    interest = x.kind == "interest" and x.component != "legal_interest"
    return interest and any(a <= day <= b for a, b in delays)


def _its_days(x: Part) -> list[date]:
    if x.kind == "schedule":
        assert x.due_on is not None
        return [x.due_on]
    assert x.posted_from is not None and x.posted_to is not None
    return [x.posted_from + timedelta(n) for n in range((x.posted_to - x.posted_from).days)]


def _content(rows: Iterable[Row]) -> Counter[tuple[object, ...]]:
    """What live entries say, without their ids: kinds, days, lines, and what a part books."""
    return Counter(
        (
            r.kind,
            r.day,
            r.what,
            tuple(sorted(r.lines)),
            tuple(
                sorted(
                    (
                        *(x.item_id, x.component, x.kind, x.rule_id, x.kept, x.amount_minor),
                        *(str(x.posted_from), str(x.posted_to), str(x.due_on), str(x.seq)),
                        *(x.base_minor or 0, x.rate_micro or 0),
                    )
                    for x in r.parts
                )
            ),
        )
        for r in rows
    )


# -- what every night leaves true ------------------------------------------------------------------


def _no_receivable_below_zero(w: World) -> None:
    for key in _receivables(w.rows):
        first = _first_credit(w.rows, key)
        if first is not None and COMPONENTS[key[1]] != "principal":
            assert _low(_all(w.rows, key), first) >= 0, key


def _every_entry_is_explained(
    w: World, before: list[Row], floored: Iterable[Key], today: date
) -> None:
    """Each live entry's lines are the sum of its parts; one booked that night books no day inside a
    stop unless it carries it on; one booked before keeps such a day only where payments took it
    (`floored`)."""
    old = [r.id for r in before]
    ids = {r.id: r for r in w.rows}
    gone = [r.reverses for r in w.rows]
    for r in _live(w.rows):
        if r.kind != "accrual":
            assert r.parts == ()
            continue
        assert r.lines and all(a > 0 for _i, _c, a in r.lines)
        assert len({(i, c) for i, c, _a in r.lines}) == len(r.lines)
        for i, c, a in r.lines:
            assert a == sum(x.amount_minor for x in r.parts if (x.item_id, x.component) == (i, c))
        for x in r.parts:
            assert x.amount_minor > 0
            assert (x.item_id, x.component) in [(i, c) for i, c, _a in r.lines]
            assert all(day <= r.day for day in _its_days(x))
            stopped = any(_stopped(w, x, day, today) for day in _its_days(x))
            if r.id in old:
                assert not stopped or (x.item_id, x.component) in floored, x
                continue
            if not x.carried_from:
                assert not stopped, x
                continue
            # carried on from an entry reversed since, the same days, no more than it held
            source = ids[x.carried_from]
            assert x.carried_from in gone and source.day == r.day
            assert [
                y
                for y in source.parts
                if (y.item_id, y.component, y.kind, y.rule_id)
                == (x.item_id, x.component, x.kind, x.rule_id)
                and (y.posted_from, y.posted_to, y.due_on, y.seq)
                == (x.posted_from, x.posted_to, x.due_on, x.seq)
                and y.amount_minor >= x.amount_minor
            ]


def _short(decision: po.Decision) -> list[Key]:
    """The receivables whose charge is below the calculation's."""
    return [
        (x.item_id or "", x.component or "")
        for x in decision.reasons
        if x.code == po.CHARGE_TO_COMPLETE
    ]


def _booked_is_the_formula(
    w: World, before: list[Row], r: Replay, closes: list[date], decision: po.Decision
) -> list[Key]:
    """I-E1: at every date, what is booked of an interest is the figure to book, or its floor
    (`_to_be_booked`); a charge and a capitalisation are the calculation's, unless they wait.
    Returns the receivables a floor holds at some date, or that wait."""
    floored = [(x.item_id or "", x.component or "") for x in decision.reasons if x.code in FLOORS]
    today, forfeited = r.through, _forfeited(w, r.through)
    known = _posting_dates(w, r, closes)
    live, was = _live(w.rows), _live(before)
    accruals = [x for x in live if x.kind == "accrual"]
    old = [x for x in was if x.kind == "accrual"]
    stay = _in_their_place(was, live)
    streams = [(x.item_id, x.component) for x in r.lines]
    streams += [(x.item_id, x.component) for x in r.schedule_interest]
    for key in sorted({*streams, *_receivables([*accruals, *old])}):
        to_book = {d: 0 if forfeited else _due(r, key, d) for d in known}

        def due_on(day: date, to_book: dict[date, int] = to_book) -> int:
            by = [d for d in known if d <= day]
            return to_book[by[-1]] if by else 0

        held = _held_beyond(w.rows, key, stay, due_on, known)
        for p in sorted({*known, *(x.day for x in (*accruals, *old))}):
            due = due_on(p)
            booked = sum(a for d, a in _all(accruals, key) if d <= p)
            there = sum(a for d, a in _all(old, key) if d <= p)
            assert booked == _to_be_booked(due, there, held), (key, p)
            if booked > due:
                floored.append(key)
        due = to_book[known[-1]]
        final = sum(a for _d, a in _all(accruals, key))
        assert final == max([due, *(taken for taken, _missing in held if old)]), key
        if final > due:  # one cent less on the last date, and a payment took what is not there
            last = max(d for d, _a in _all(accruals, key))
            first = _first_credit(w.rows, key)
            assert first is not None
            assert _low([*_all(w.rows, key), (last, -1)], first) < 0
    charged = Counter((x.day, *x.lines[0]) for x in live if x.kind == "charge")
    assert charged == Counter(
        (c.date, c.item_id, c.component, c.amount_minor)
        for c in r.charges
        if not c.held and not forfeited
    ) or any(COMPONENTS[c] != "interest" for _i, c in [*floored, *_short(decision)])
    moved = Counter((x.day, *sorted(x.lines)) for x in live if x.kind == "capitalisation")
    assert moved == Counter(
        (
            k.date,
            *sorted([*((k.item_id, c, -a) for c, a in k.moves), (k.item_id, CAP, k.amount_minor)]),
        )
        for k in r.capitalisations
        if not forfeited
    ) or any(c == CAP for _i, c in floored)
    assert today >= max((x.day for x in live), default=today)
    return floored


def _charges_missing_are_said(w: World, r: Replay, decision: po.Decision) -> None:
    """A charge kept because a payment took it: what is missing of the calculation's is said, to the
    cent, whether it is above or below."""
    today = _forfeited(w, r.through)
    for key in {k for k in _receivables(w.rows) if COMPONENTS[k[1]] not in ("interest",)}:
        if key[1] in ("principal", "other_balances", "balancing_line"):
            continue
        due = sum(
            c.amount_minor
            for c in r.charges
            if (c.item_id, c.component) == key and not c.held and not today
        )
        booked = sum(a for _d, a in _all([x for x in _live(w.rows) if x.kind == "charge"], key))
        said = [x for x in decision.reasons if (x.item_id, x.component) == key]
        short = [x.amount_minor for x in said if x.code == po.CHARGE_TO_COMPLETE]
        above = sum(x.amount_minor for x in said if x.code != po.CHARGE_TO_COMPLETE)
        assert booked - due == above - sum(short), key


def _returned_is_said_of_a_return(w: World, decision: po.Decision) -> None:
    ids = [r.id for r in w.rows if r.kind in MONEY_KINDS]
    if not [r for r in w.rows if r.reverses in ids]:
        assert po.PAYMENT_RETURNED not in [x.code for x in decision.reasons]


# -- a night without a calculation, day by day -----------------------------------------------------


@dataclass(frozen=True)
class Day:
    """What one day of interest, or one instalment, puts on a receivable, and in which entry."""

    entry: date
    key: Key
    kind: str
    kept: bool
    day: date
    worth: int


def _lawful(w: World, r: Replay, closes: Iterable[date]) -> list[Day]:
    """The figure to book of a computed file, day by day. Where the books are that figure at every
    date, the days are read from the parts booked (one booked before may stand on an older segment,
    of the same days and the same amount: its cents then fall on other days), else from the
    calculation."""
    due = [] if _forfeited(w, r.through) else _due_days(w, r, closes)
    accruals = [x for x in _live(w.rows) if x.kind == "accrual"]
    out = []
    for key in sorted({*(x.key for x in due), *_receivables(accruals)}):
        mine = [x for x in due if x.key == key]
        rows = _all(accruals, key)
        if all(
            sum(x.worth for x in mine if x.entry <= p) == sum(a for d, a in rows if d <= p)
            for p in {*(d for d, _a in rows), *(x.entry for x in mine)}
        ):
            mine = [
                Day(row.day, key, x.kind, x.kept, day, worth)
                for row in accruals
                for x in row.parts
                if (x.item_id, x.component) == key
                for day, worth in _worth_of_each_day(x)
            ]
        out += mine
    return out


def _due_days(w: World, r: Replay, closes: Iterable[date]) -> list[Day]:
    """Each day of the calculation, worth what it adds to its line's rounded cumulative, booked at
    the first posting date after it."""
    known, out = _posting_dates(w, r, closes), []
    for x in r.lines:
        exact, day = Fraction(0), x.start
        while day < min(x.end, known[-1]):
            held = _half_up(exact)
            exact += _per_day(x.base_minor, x.rate_micro, x.basis)
            entry = min(p for p in known if p > day)
            key = (x.item_id, x.component)
            out.append(Day(entry, key, "interest", x.kept, day, _half_up(exact) - held))
            day += ONE
    for s in r.schedule_interest:
        if s.date <= known[-1]:
            entry = min(p for p in known if p >= s.date)
            key = (s.item_id, s.component)
            out.append(Day(entry, key, "schedule", s.kept, s.date, s.amount_minor))
    return out


def _stops_day(w: World, x: Day, today: date) -> bool:
    part = Part(*x.key, x.kind, "", x.worth, x.kept, (), due_on=x.day)
    return _stopped(w, part, x.day, today)


def _nothing_but_the_stops(
    w: World, before: list[Row], lawful: list[Day], decision: po.Decision
) -> None:
    """Plan §2.4 row 8: at every date, what is booked is the lawful days left, or their floor
    (`_to_be_booked`); the rest is said; no receivable is higher than it was; every entry has the
    version and the hash of one it replaces."""
    live, was = _live(w.rows), _live(before)
    accruals = [x for x in live if x.kind == "accrual"]
    old = [x for x in was if x.kind == "accrual"]
    stay = _in_their_place(was, live)
    for key in _receivables([*accruals, *old]):
        when = sorted({*(x.day for x in (*accruals, *old)), *(x.entry for x in lawful)})

        def due_on(day: date, key: Key = key) -> int:
            return sum(x.worth for x in lawful if x.key == key and x.entry <= day)

        held = _held_beyond(w.rows, key, stay, due_on, when)
        due = 0
        for p in when:
            due = due_on(p)
            there = sum(a for d, a in _all(old, key) if d <= p)
            booked = sum(a for d, a in _all(accruals, key) if d <= p)
            assert booked == _to_be_booked(due, there, held), (key, p)
        total = sum(a for _d, a in _all(accruals, key))
        assert total <= sum(a for _d, a in _all(old, key))
        waits = [x.amount_minor for x in decision.reasons if (x.item_id, x.component) == key]
        assert sum(waits) == total - due
    if decision.plan is not None:
        gone = {b.entry.id: b.entry.kind for b in decision.plan.reversals}
        assert all(gone[x.replaces] == x.entry.kind for x in decision.plan.postings)


def _capitals(w: World, r: Replay) -> list[Row]:
    """The calculation's capitalisations, as the ledger writes them."""
    if _forfeited(w, r.through):
        return []
    return [
        Row(
            f"K{n}",
            "capitalisation",
            k.date,
            (*((k.item_id, c, -a) for c, a in k.moves), (k.item_id, CAP, k.amount_minor)),
        )
        for n, k in enumerate(r.capitalisations)
    ]


def _capitals_left(
    w: World, capitals: list[Row], before: list[Day], after: list[Day], today: date
) -> list[Row]:
    """Plan §2.4 row 8: of the capitalisations to book, those with no opening on or before their
    day, and none of whose interest goes with the days of a stop: on that day, the lawful days, with
    all that others wrote and the earlier capitalisations, are short by no more than they were."""
    if _forfeited(w, today):
        return []
    openings = _stops(w, today)[1]
    _mine, others = _engine_rows(w.rows)
    stay: list[Row] = []
    for x in sorted(capitals, key=lambda x: x.day):
        if any(e.date <= x.day for e in openings):
            continue
        shorter = False
        for i, c, a in x.lines:
            if a < 0:
                key, day = (i, c), x.day
                there = sum(v for d, v in _all([*others, *stay, x], key) if d <= day)
                was, now = (
                    min(0, there + sum(y.worth for y in some if y.key == key and y.entry <= day))
                    for some in (before, after)
                )
                shorter = shorter or now < was
        if not shorter:
            stay.append(x)
    return stay


def _capitalised_is_said(w: World, wanted: list[Row], decision: po.Decision) -> None:
    """The capitalisations booked are those to book, or the file says they are not."""
    booked = [x for x in _live(w.rows) if x.kind == "capitalisation"]
    same = Counter((x.day, *sorted(x.lines)) for x in booked) == Counter(
        (x.day, *sorted(x.lines)) for x in wanted
    )
    assert same != any(x.component == CAP for x in decision.reasons)


def _segments_are_whole(w: World, r: Replay, floored: list[Key]) -> None:
    """For a receivable no floor holds: no day booked twice, each inside a line of the
    calculation, and the parts of a line follow each other from its first day."""
    parts = [x for row in _live(w.rows) for x in row.parts if x.kind == "interest"]
    keys = {(x.item_id, x.component) for x in parts} - set(floored)
    for key in sorted(keys):
        mine = [x for x in parts if (x.item_id, x.component) == key]
        booked = Counter((x.rule_id, day) for x in mine for day in _its_days(x))
        assert set(booked.values()) == {1}, key
        lines = [x for x in r.lines if (x.item_id, x.component) == key]
        left = list(booked)
        for line in lines:
            inside = sorted(
                d for rule, d in booked if rule == line.rule_id and line.start <= d < line.end
            )
            assert inside == [line.start + timedelta(n) for n in range(len(inside))]
            for d in inside:
                left.remove((line.rule_id, d))
        assert left == [], key


# -- the properties --------------------------------------------------------------------------------


@PROPS
@given(lives(), st.data())
def test_every_night_leaves_the_books_right(story: Story, data: st.DataObject) -> None:
    """I-E1, the floor and the parts after every night of a life, whatever came between; the same
    night twice plans nothing; no key is used twice."""
    w = story.world
    for today in story.nights:
        _happen(data.draw, story, today)
        before, through = list(w.rows), w.posted_through
        closes = sorted(story.closes)
        decision = w.night(today, closes=tuple(closes))
        r = w.replayed(today)
        assert r.computable
        _no_receivable_below_zero(w)
        again = w.decide(today, closes=tuple(closes))
        assert again.plan is None
        assert again.reasons == decision.reasons
        if any(s.blocks for s in r.statuses):
            _only_went_down(before, w)
            _what_nobody_paid_is_the_lower(before, w, r, through, decision)
            continue
        floored = _booked_is_the_formula(w, before, r, closes, decision)
        _every_entry_is_explained(w, before, floored, today)
        _segments_are_whole(w, r, floored)
        _charges_missing_are_said(w, r, decision)
        _returned_is_said_of_a_return(w, decision)
        if not floored and not _short(decision):
            _run_by_run_is_from_scratch(w, r, tuple(closes))
    assert max(Counter(w.keys).values(), default=1) == 1


@PROPS
@given(lives(), st.data())
def test_nights_without_a_calculation_lose_the_days_of_a_stop_and_no_other(
    story: Story, data: st.DataObject
) -> None:
    """The same lives, some nights with no calculation: a file blocked as a whole, then computed
    again, with payments and floors. The lawful days are those of the last calculation less the
    stops learnt on such nights, whatever payments kept booked; the same night twice changes neither
    the books nor what waits."""
    w = story.world
    lawful: list[Day] | None = []
    capitals: list[Row] = []
    for today in story.nights:
        _happen(data.draw, story, today)
        blocked = data.draw(st.integers(0, 4)) < 3
        before, closes = list(w.rows), tuple(sorted(story.closes))
        decision = w.night(today, closes=closes, blocked=blocked)
        again = w.decide(today, closes=closes, blocked=blocked)
        assert (again.plan, again.reasons) == (None, decision.reasons)
        assert again.posted_through == decision.posted_through
        _no_receivable_below_zero(w)
        _returned_is_said_of_a_return(w, decision)
        if not blocked:
            r = w.replayed(today)
            point = any(s.blocks for s in r.statuses)  # its own rule: what is lawful is not known
            lawful = None if point else _lawful(w, r, closes)
            capitals = _capitals(w, r)
        elif lawful is not None:
            stopped = _forfeited(w, today)
            left = [] if stopped else [x for x in lawful if not _stops_day(w, x, today)]
            capitals = _capitals_left(w, capitals, lawful, left, today)
            lawful = left
            _nothing_but_the_stops(w, before, lawful, decision)
            _capitalised_is_said(w, capitals, decision)


@PROPS
@given(lives(), st.data())
def test_a_hold_without_its_legal_date_only_reverses_and_never_too_much(
    story: Story, data: st.DataObject
) -> None:
    """The same lives, each night computed, then once more the same day with a hold whose legal date
    is missing: a stop learnt between the two, a payment found taken back on its own day and paid
    again, or both. The ledger takes no new entry: nothing is posted; every interest still holds, at
    every date, what is to book of it, as on a night without a calculation; where nobody wrote on
    the file's interest, an accrual wholly inside a stop goes. The same night twice changes nothing,
    and the books are right again on the next one computed."""
    w = story.world
    for today in story.nights:
        _happen(data.draw, story, today)
        before, closes = list(w.rows), tuple(sorted(story.closes))
        decision, r = w.night(today, closes=closes), w.replayed(today)
        point = any(s.blocks for s in r.statuses)
        if not point:
            _booked_is_the_formula(w, before, r, list(closes), decision)
        lawful = [] if point else _lawful(w, r, closes)
        if data.draw(st.integers(0, 3)):
            day = data.draw(days(w.facts.servicing_start, today))
            _late(data.draw, story, day, ("delay", "delay", "delay", "opening", "admissible"))
            w.facts = with_(w.facts, events=tuple(story.known))
        if data.draw(st.booleans()):
            _paid_again(data.draw, story, today)
        _a_night_without_its_legal_date(w, today, closes, None if point else lawful)


@PROPS
@given(stories((B2B, B2C, PRO)), st.data())
def test_a_hold_without_its_legal_date_once_a_payment_kept_the_days_of_a_delay(
    story: Story, data: st.DataObject
) -> None:
    """The one history where what goes can be needed: interest paid, a judge's delay over some of
    its days learnt since, the lawful interest run on to a later night, the payment found taken back
    on its own day and some paid again, then the hold, that very day."""
    w, first, last = story.world, story.nights[0], story.nights[-1]
    start = w.facts.servicing_start
    story.known = [*story.events]
    w.facts = with_(w.facts, events=tuple(story.known))
    for n, today in enumerate((first, last)):
        closes = tuple(_months(start, today))
        w.night(today, closes=closes)
        if n == 0 and (owed := _interest_owed(w, first)) > 0:
            w.pay("X", first, data.draw(st.integers(1, owed)))
            _late(data.draw, story, data.draw(days(start, first)), ("delay",))
            w.facts = with_(w.facts, events=tuple(story.known))
    r = w.replayed(last)
    if any(s.blocks for s in r.statuses):
        return
    lawful = _lawful(w, r, closes)
    _paid_again(data.draw, story, last)
    _a_night_without_its_legal_date(w, last, closes, lawful)


def _a_night_without_its_legal_date(
    w: World, today: date, closes: tuple[date, ...], lawful: list[Day] | None
) -> None:
    """`lawful`: the days to book known from the last calculation; none known when a point of it was
    blocked."""
    before, through = list(w.rows), w.posted_through
    state: dict[str, Any] = {"closes": closes, "legal_date_missing": True}
    decision = w.night(today, **state)
    again = w.decide(today, **state)
    assert (again.plan, again.reasons) == (None, decision.reasons)
    _no_receivable_below_zero(w)
    assert decision.plan is None or not decision.plan.postings
    assert decision.posted_through == through
    if lawful is not None:
        stopped = _forfeited(w, today)
        left = [] if stopped else [x for x in lawful if not _stops_day(w, x, today)]
        _no_lower_than_wanted(w, before, left)
        _nothing_wholly_stopped_stays(w, today)


def _paid_again(draw: Any, story: Story, today: date) -> None:
    """A payment taken back on its own day, and the interest booked paid again, whole or not."""
    w = story.world
    gone = [r.reverses for r in w.rows]
    live = [r for r in w.rows if r.kind in MONEY_KINDS and r.id not in gone]
    if live:
        row = draw(st.sampled_from(live))
        w.back(row.id, row.day)
    if (owed := _interest_owed(w, today)) > 0:
        w.pay(f"X{len(w.rows)}", today, draw(st.one_of(st.just(owed), st.integers(1, owed))))


def _interest_owed(w: World, day: date) -> int:
    """What a payment of that day can take of the interest booked."""
    keys = [k for k in _receivables(w.rows) if _is_interest(k[1])]
    return sum(max(0, _low(_all(w.rows, key), day)) for key in keys)


def _no_lower_than_wanted(w: World, before: list[Row], lawful: list[Day]) -> None:
    """At every date, an interest is what it was or less, and no lower than what is to book of it:
    the lawful days left, or their floor (`_to_be_booked`)."""
    live, was = _live(w.rows), _live(before)
    accruals, old = ([x for x in rows if x.kind == "accrual"] for rows in (live, was))
    stay = _in_their_place(was, live)
    for key in _receivables(old):
        when = sorted({*(x.day for x in old), *(x.entry for x in lawful)})

        def due_on(day: date, key: Key = key) -> int:
            return sum(x.worth for x in lawful if x.key == key and x.entry <= day)

        held = _held_beyond(w.rows, key, stay, due_on, when)
        for p in when:
            there, booked = (
                sum(a for d, a in _all(rows, key) if d <= p) for rows in (old, accruals)
            )
            assert _to_be_booked(due_on(p), there, held) <= booked <= there, (key, p)


def _nothing_wholly_stopped_stays(w: World, today: date) -> None:
    _mine, others = _engine_rows(w.rows)
    if any(a < 0 and _is_interest(c) for x in others for _i, c, a in x.lines):
        return
    for row in _live(w.rows):
        if row.kind == "accrual":
            days_ = [(x, day) for x in row.parts for day in _its_days(x)]
            assert not all(_stopped(w, x, day, today) for x, day in days_), row.day


@PROPS
@given(st.one_of(stories((CONSUMER, PRO)), capitalising()), st.data())
def test_the_days_an_instalment_is_counted_on(story: Story, data: st.DataObject) -> None:
    """`Replay.schedule_periods`, against the calculation itself: an instalment of 0,00 added to a
    loan's table on any day is counted if and only if a period holds that day, and kept by an
    opening as the period says. The days looked at: the first and the last of each period, the ones
    beside them, and a few more."""
    w = story.world
    start = w.facts.servicing_start
    for today in story.nights:
        _happen(data.draw, story, today)
        some = data.draw(st.lists(days(start, today), min_size=1, max_size=4))
        first = w.facts.claim_policies[0]
        since = data.draw(st.one_of(st.none(), days(start, today)))
        if since is not None:  # the contract interest waived from a day, claimed again later
            less = first.claimed - {"contractual_interest"}
            stops = replace(first, claimed=less, waiver_scope="from_date", effective_from=since)
            back = replace(first, effective_from=data.draw(days(since, LAST)), version=9)
            w.facts = with_(w.facts, claim_policies=(first, replace(stops, version=8), back))
        read = NoticesRead()  # what the notices decide: a table of more instalments may say another
        r = replay(w.known(), w.packs, w.book, through=today, notices=read)
        edges = [
            d for x in r.schedule_periods for d in (x.start, x.start - ONE, x.end, x.end + ONE)
        ]
        when = sorted({d for d in (*some, *edges) if start <= d <= today})
        loans = [i.id for i in w.facts.items if i.kind == "loan_principal"]
        added = [
            f.ScheduleLine(i, 9_000 + n, d, 0, 0, 0) for i in loans for n, d in enumerate(when)
        ]
        known = w.known()
        more = with_(known, schedule=(*known.schedule, *added))
        probe = replay(more, w.packs, w.book, through=today, notices=read)
        counted = Counter(
            (x.item_id, x.component, x.date, x.kept)
            for x in probe.schedule_interest
            if x.seq >= 9_000
        )
        assert counted == Counter(
            (x.item_id, x.component, d, x.kept)
            for x in r.schedule_periods
            for d in when
            if x.start <= d <= x.end
        )


@PROPS
@given(stories((CONSUMER, PRO)), st.data())
def test_a_table_replaced_leaves_what_was_booked_to_the_calculation(
    story: Story, data: st.DataObject
) -> None:
    """Plan §2.4 row 16: a cent less on one booked instalment that the calculation still counts, and
    the loan's contract interest is, entry by entry, what the old table gives of the instalments
    booked: whatever was learnt since, floors included. The oracle is the same night on the table
    unchanged; but an instalment fallen due since the last posting date, which that table leaves for
    the next one, stays where it was booked (`_stays_where_booked`): that date was one, before a
    judgment was voided."""
    w = story.world
    for today in story.nights:
        _happen(data.draw, story, today)
        closes = tuple(sorted(story.closes))
        if not data.draw(st.integers(0, 3)):
            _judged_by_mistake(data.draw, story, today, closes)
        r = w.replayed(today)
        known = _posting_dates(w, r, closes)
        kept = {t.key: t.entries for t in w.targets}
        booked = [
            (x.item_id, x.due_on, x.seq)
            for row in _live(w.rows)
            for x in row.parts
            if x.kind == "schedule" and (x.item_id, x.component) not in kept
        ]
        booked += [
            (x.item_id, x.due_on, x.seq)
            for entries in kept.values()
            for e in entries
            for x in e.parts
            if x.kind == "schedule"
        ]
        mine = [x for x in r.schedule_interest if (x.item_id, x.date, x.seq) in booked]
        still = [x for x in mine if x.amount_minor > 0 and x.date <= known[-1]]
        capitalised = r.capitalisations or any(x.kind == "capitalisation" for x in _live(w.rows))
        if still and not capitalised and not _forfeited(w, today):
            one = data.draw(st.sampled_from(still))
            tables = {
                one.item_id: {
                    x.due_date: x.interest_minor - (x.due_date == one.date)
                    for x in w.facts.schedule
                    if x.item_id == one.item_id
                }
            }
            others = [x for x in r.schedule_interest if x.item_id != one.item_id]
            theirs = [x for x in mine if x.item_id == one.item_id]
            alone = replace(r, schedule_interest=tuple([*theirs, *others]))
            wanted = w.decide(today, r=alone, closes=closes)
            decision = w.decide(today, r=r, closes=closes, tables=tables)
            said = po.Reason(po.REVIEW, po.SCHEDULE_REPLACED, 1, one.item_id, one.component)
            point = any(s.blocks for s in r.statuses)  # compared where the books are: no such date
            if not point and any(x.date > known[-1] for x in theirs):
                assert said in decision.reasons
                _stays_where_booked(w, theirs, known, decision, wanted)
            else:
                assert _as_posted(decision) == _as_posted(wanted)
                assert Counter(decision.reasons) == Counter([*wanted.reasons, said])
        w.night(today, closes=closes)


def _judged_by_mistake(draw: Any, story: Story, today: date, closes: tuple[date, ...]) -> None:
    """A judgment of the last weeks recorded, the interest booked to its day that night, and the
    judgment voided: its day is no posting date any more."""
    w = story.world
    day = draw(days(max(w.facts.servicing_start, today - timedelta(days=20)), today))
    event = f.Event(f"LATE{len(story.known)}", "judgment", day)
    story.known.append(event)
    w.facts = with_(w.facts, events=tuple(story.known))
    w.night(today, closes=closes)
    story.known.append(replace(event, id=f"V-{event.id}", voids=event.id))
    w.facts = with_(w.facts, events=tuple(story.known))


def _stays_where_booked(
    w: World, theirs: list[Any], known: list[date], decision: po.Decision, wanted: po.Decision
) -> None:
    """The loan's instalments still to book (`theirs`): at the first posting date from the due date
    on, else in the entry that holds it, or that was to hold it where payments kept something else;
    their interest is that, or its floor, at every date, and what it holds more is said; everything
    else as with the table unchanged (`wanted`)."""
    [key] = {(x.item_id, x.component) for x in theirs}
    kept = [t.entries for t in w.targets if t.key == key]
    where = [(e.date, e.parts) for entries in kept for e in entries]
    if not kept:
        where = [(row.day, row.parts) for row in _live(w.rows)]
    at = {
        (x.due_on, x.seq): day
        for day, parts in where
        for x in parts
        if (x.item_id, x.component) == key
    }
    due = [(min([p for p in known if p >= x.date], default=at[x.date, x.seq]), x) for x in theirs]

    def due_on(day: date) -> int:
        return sum(x.amount_minor for p, x in due if p <= day)

    after, unchanged = deepcopy(w), deepcopy(w)
    after.post(decision)
    unchanged.post(wanted)
    old, new = ([x for x in _live(y.rows) if x.kind == "accrual"] for y in (w, after))
    when = sorted({*known, *(x.day for x in (*old, *new)), *(p for p, _x in due)})
    held = _held_beyond(w.rows, key, [], due_on, when)
    for p in when:
        there, booked = (sum(a for d, a in _all(rows, key) if d <= p) for rows in (old, new))
        assert booked == _to_be_booked(due_on(p), there, held), p
    waits = [x.amount_minor for x in decision.reasons if (x.item_id, x.component) == key]
    assert sum(waits) == 1 + booked - due_on(when[-1])  # the cent of the table, and the floor's
    mine, theirs_ = (
        Counter(x for x in y.reasons if (x.item_id, x.component) != key) for y in (decision, wanted)
    )
    assert mine == theirs_
    others = [k for k in _receivables(unchanged.rows) if k != key]
    for k in others:
        assert _all(_live(after.rows), k) == _all(_live(unchanged.rows), k), k
    assert decision.posted_through == wanted.posted_through


def _as_posted(decision: po.Decision) -> tuple[object, ...]:
    """What a decision does, but for the entry a part says it comes from."""

    def plain(entries: Iterable[Any]) -> list[Any]:
        return [
            replace(e, parts=tuple(replace(x, carried_from="") for x in e.parts)) for e in entries
        ]

    plan = decision.plan
    gone = [] if plan is None else [b.entry.id for b in plan.reversals]
    new = [] if plan is None else plain(x.entry for x in plan.postings)
    targets = [(t.key, plain(t.entries)) for t in decision.targets]
    return gone, new, targets, decision.posted_through


def _only_went_down(before: list[Row], w: World) -> None:
    """A point blocked: no receivable of the engine's is higher than it was."""
    was, live = _live(before), _live(w.rows)
    for key in _receivables(live):
        if key[1] != CAP:
            assert sum(
                a for _d, a in _all([x for x in live if x.kind != "capitalisation"], key)
            ) <= sum(a for _d, a in _all([x for x in was if x.kind != "capitalisation"], key)), key


def _what_nobody_paid_is_the_lower(
    before: list[Row], w: World, r: Replay, through: date | None, decision: po.Decision
) -> None:
    """A point blocked: on an item whose interest nobody took anything off, each interest is the
    lower of what was booked and the calculation's on the day the books were brought to (`through`);
    each capitalisation booked is that of its day, every interest at the lower of the two; and
    nothing is said of them."""
    _mine, others = _engine_rows(w.rows)
    was, live, free = _live(before), _live(w.rows), not _forfeited(w, r.through)
    for item in sorted({i for i, _c in _receivables(was)}):
        if [a for x in others for i, c, a in x.lines if i == item and a < 0 and _is_interest(c)]:
            continue
        for key in [k for k in _receivables(was) if k[0] == item and _is_interest(k[1])]:
            if key[1] != CAP:
                then, now = (
                    sum(a for _d, a in _all([x for x in rows if x.kind == "accrual"], key))
                    for rows in (was, live)
                )
                due = _due(r, key, through) if free and through is not None else 0
                assert now == min(then, due), key
        lower: Counter[tuple[object, ...]] = Counter()
        for x in [x for x in was if x.kind == "capitalisation" and x.lines[0][0] == item]:
            for k in r.capitalisations if free else ():
                if (k.item_id, k.date) == (item, x.day):
                    had = {c: -a for _i, c, a in x.lines if a < 0}
                    both = [(c, min(a, had[c])) for c, a in k.moves if c in had]
                    if both:
                        total = (item, CAP, sum(a for _c, a in both))
                        lower[(x.day, *sorted([*((item, c, -a) for c, a in both), total]))] += 1
        assert lower == Counter(
            (x.day, *sorted(x.lines))
            for x in live
            if x.kind == "capitalisation" and x.lines[0][0] == item
        )
        said = [x.component or "" for x in decision.reasons if x.item_id == item]
        assert not [c for c in said if _is_interest(c)]


def _is_interest(component: str) -> bool:
    return COMPONENTS.get(component) == "interest"


def _run_by_run_is_from_scratch(w: World, r: Replay, closes: tuple[date, ...]) -> None:
    """No floor is left: the books are what one night alone would have made of the same facts."""
    _mine, others = _engine_rows(w.rows)
    fresh = World(w.facts, w.packs, w.book, rows=[], left=w.left)
    fresh.rows = [x for x in others]
    state: dict[str, Any] = {"start": w.facts.servicing_start, "through": r.through}
    known = po.State(**state, legal_regime=w.facts.legal_regime, closes=closes)
    alone = po.decide(r, fresh.ledger(), known, w.facts.events)
    fresh.post(alone)
    assert _content(_live(fresh.rows)) == _content(_live(w.rows))


@PROPS
@given(stories(), st.data())
def test_a_b_a_gives_the_first_books_back(story: Story, data: st.DataObject) -> None:
    """An event recorded, then voided: the books are the first ones again, entry by entry, under
    keys never used before."""
    w, today = story.world, story.nights[-1]
    for night in story.nights[:-1]:
        _happen(data.draw, story, night)
        w.night(night, closes=tuple(story.closes))
    closes = tuple(_months(w.facts.servicing_start, today))
    decision = w.night(today, closes=closes)
    first = _content(_live(w.rows))
    left = [e for e in story.events if e not in story.known]
    blocked = any(s.blocks for s in w.replayed(today).statuses)  # nothing new was booked then
    if not left or blocked or any(x.code in FLOORS for x in decision.reasons):
        return
    event = data.draw(st.sampled_from(left))
    w.facts = with_(w.facts, events=(*story.known, event))
    middle = w.night(today, closes=closes)
    void = replace(event, id="BACK", voids=event.id, details={})
    w.facts = with_(w.facts, events=(*story.known, event, void))
    w.night(today, closes=closes)
    assert _content(_live(w.rows)) == first
    if middle.plan is not None:
        assert max(Counter(w.keys).values()) == 1


@PROPS
@given(stories(), st.data())
def test_a_file_without_a_calculation_loses_exactly_the_days_inside_a_stop(
    story: Story, data: st.DataObject
) -> None:
    """Plan §2.4 row 8, no payment: each line booked is taken again day by day, each day worth what
    it adds to its segment's rounded cumulative; those the law stops go, no other."""
    w, today = story.world, story.nights[-1]
    closes = tuple(_months(w.facts.servicing_start, today))
    w.night(today, closes=closes)
    rows, before = list(w.rows), [r for r in _live(w.rows) if r.kind == "accrual"]
    capitalised = any(r.kind == "capitalisation" for r in _live(w.rows))
    w.facts = with_(w.facts, events=story.events)
    if capitalised or _forfeited(w, today):
        return
    decision = w.night(today, closes=closes, blocked=True)
    stay: Counter[tuple[object, ...]] = Counter()
    for r in before:
        for x in r.parts:
            for day, worth in _worth_of_each_day(x):
                if not _stopped(w, x, day, today) and worth:
                    stay[(r.day, x.item_id, x.component)] += worth
    after: Counter[tuple[object, ...]] = Counter()
    for r in _live(w.rows):
        if r.kind == "accrual":
            for i, c, a in r.lines:
                after[(r.day, i, c)] += a
    assert after == stay
    _every_entry_is_explained(w, rows, [], today)
    assert decision.reasons == ()
    assert w.night(today, closes=closes, blocked=True).plan is None
    charged = [r.day for r in _live(w.rows) if r.kind == "charge"]
    admissions, openings, delays = _stops(w, today)
    assert not [d for d in charged for s in (*admissions, *(e.date for e in openings)) if d >= s]
    assert not [d for d in charged for a, b in delays if a <= d <= b]


def _worth_of_each_day(x: Part) -> list[tuple[date, int]]:
    if x.kind == "schedule":
        return [(day, x.amount_minor) for day in _its_days(x)]
    assert x.seg_from is not None
    out, exact, day = [], Fraction(0), x.seg_from
    mine = _its_days(x)
    while day <= mine[-1]:
        held = _half_up(exact)
        exact += _per_day(x.base_minor, x.rate_micro, x.basis)
        if day >= mine[0]:
            out.append((day, _half_up(exact) - held))
        day += ONE
    return out


@PROPS
@given(st.data())
def test_a_same_day_netting_never_leaves_an_item_below_zero(data: st.DataObject) -> None:
    """Payments and nettings on a handful of days, in any order: whatever a payment takes before a
    netting of its own day, no principal ever goes below zero at the end of a day."""
    start = date(2026, 3, 2)
    few = data.draw(st.lists(days(start, date(2026, 9, 30)), min_size=1, max_size=4))
    names = ["F-0", "F-1"]
    owed = {n: data.draw(st.integers(1, 1_000_000)) for n in names}
    items = tuple(f.Item(n, "invoice", due_date=data.draw(days(start, LAST))) for n in names)
    cash, off = [], {n: 0 for n in names}
    for k in range(data.draw(st.integers(1, 6))):
        day, order = data.draw(st.sampled_from(few)), str(data.draw(st.integers(1, 3)))
        back = data.draw(st.one_of(st.none(), st.none(), days(day, date(2026, 12, 31))))
        if data.draw(st.booleans()):
            amount = data.draw(st.integers(1, 1_500_000))
            cash.append(f.CashEvent(f"P{k}", day, amount, order=order, returned_on=back))
            continue
        name = data.draw(st.sampled_from(names))
        if (room := owed[name] - off[name]) <= 0:
            continue
        amount = data.draw(st.integers(1, room))
        off[name] += amount
        lines = ((name, "principal", amount), ("AV", "principal", -amount))
        cash.append(
            f.CashEvent(f"N{k}", day, 0, "netting", order=order, returned_on=back, lines=lines)
        )
    openings = [f.Delta(n, "principal", start, a) for n, a in owed.items()]
    openings.append(f.Delta("AV", "principal", start, -sum(owed.values())))
    facts = b2b(items=(*items, f.Item("AV", "credit_note")), openings=openings, cash=cash)
    r = replay(facts, [fixture_pack(B2B)], tables(), through=date(2026, 12, 31))
    for name in names:
        moves = [(start, owed[name])]
        for c in r.cash:
            taken = sum(
                x.amount_minor for x in c.lines if (x.item_id, x.component) == (name, "principal")
            )
            moves.append((c.date, -taken))
            if c.returned_on is not None:
                moves.append((max(c.returned_on, c.date), taken))
        assert _low(moves, start) >= 0, name


def _capitalised_now(w: World) -> dict[tuple[str, date], tuple[tuple[str, str, int], ...]]:
    """The lines of each capitalisation booked, by item and day."""
    return {(x.lines[0][0], x.day): x.lines for x in _live(w.rows) if x.kind == "capitalisation"}


def test_the_stories_reach_what_they_must() -> None:
    """The generator meets the floor, a payment returned, a night of a blocked point, a
    capitalisation kept, a new one the ledger cannot hold, one of the seller's interest, one lowered
    of one interest alone, one that goes without a calculation, a part cut and a part carried on:
    over the files of a few fixed seeds, as many as it takes."""
    seen: Counter[str] = Counter()
    quiet = settings(
        max_examples=200,
        deadline=None,
        database=None,
        derandomize=False,
        suppress_health_check=list(HealthCheck),
    )

    def live(kind: st.SearchStrategy[Story], data: st.DataObject) -> None:
        story = data.draw(kind)
        w = story.world
        for today in story.nights:
            _happen(data.draw, story, today)
            blocked, had = data.draw(st.integers(0, 4)) == 0, _capitalised_now(w)
            r = w.replayed(today)
            decision = w.night(today, r=r, closes=tuple(story.closes), blocked=blocked)
            has = _capitalised_now(w)
            seen.update(x.code for x in decision.reasons)
            seen.update(f"cap {x.code}" for x in decision.reasons if x.component == CAP)
            seen["cap of the seller's"] += any(c == SELLER for x in has.values() for _i, c, _a in x)
            if blocked:
                seen["cap gone"] += len(has) < len(had)
                continue
            seen.update(s.state for s in r.statuses if s.blocks)
            if any(s.blocks for s in r.statuses):
                seen["cap lowered"] += any(len(has.get(d, x)) < len(x) for d, x in had.items())
        rows = {row.id: row for row in w.rows}
        for row in w.rows:
            seen[row.kind] += 1
            for x in row.parts:
                if x.carried_from:
                    seen["carried"] += 1
                    whole = [
                        y.amount_minor
                        for y in rows[x.carried_from].parts
                        if (y.item_id, y.component, y.posted_from, y.due_on)
                        == (x.item_id, x.component, x.posted_from, x.due_on)
                    ]
                    seen["cut"] += x.amount_minor not in whole

    plain = [po.ALREADY_PAID, po.PAYMENT_RETURNED, po.INTEREST_FORFEITED, po.RESTATEMENT]
    plain += ["blocked", "adjustment", "netting", "direct_payment", "carried", "cut"]
    capital = [f"cap {po.ALREADY_PAID}", "cap of the seller's", "cap lowered", "cap gone"]
    for kind, wanted in ((capitalising(), capital), (stories(), plain)):
        for n in range(40):
            if not all(seen[what] for what in wanted):
                seed(n)(quiet(given(kind=st.just(kind), data=st.data())(live)))()
        assert all(seen[what] for what in wanted), (wanted, seen)
