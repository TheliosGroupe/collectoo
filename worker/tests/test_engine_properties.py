"""The engine's properties (design §14.2 #2-#10, #12-#18, #24 for files; #1, #11, #23 and #19 are in
test_engine_numbers.py, test_engine_daycount.py and test_engine_schedule.py). Generated files over
the four M3a-2 fixture packs (design §7.2-§7.5 shapes) and the real rate tables."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import replace
from datetime import date, timedelta
from typing import Any, cast

from engine_helpers import (
    B2B,
    B2C,
    CONSUMER,
    PRO,
    b2b,
    b2c,
    consumer,
    edited_pack,
    fixture_pack,
    loan_events,
    notice,
    pro,
    tables,
    with_,
)
from engine_strategies import days
from hypothesis import HealthCheck, assume, find, given, settings
from hypothesis import strategies as st

from collectoo_worker import engine_db
from collectoo_worker.engine import facts as f
from collectoo_worker.engine import l313_3, rules
from collectoo_worker.engine import plan as pl
from collectoo_worker.engine import schedule as sched
from collectoo_worker.engine.daycount import Conventions, a_year_after
from collectoo_worker.engine.numbers import segment_amount
from collectoo_worker.engine.packs import REGIME_WHITELIST
from collectoo_worker.engine.rates import RateBook, RateRow
from collectoo_worker.engine.replay import Replay, replay

PROPS = settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.too_slow])
ONE = timedelta(days=1)
INTEREST = {
    "late_penalty",
    "legal_interest",
    "late_interest",
    "contractual_interest",
    "capitalised_interest",
}


# -- generators -----------------------------------------------------------------------------------


def _delays(draw: st.DrawFn, start: date, *, near: date | None = None) -> list[f.Event]:
    """A judge's delay (C. civ. 1343-5 al. 4), one time in two — often just after `near` (a loan's
    acceleration, where its late stream runs); never a reduced rate or capital first (those freeze
    the file, design §1)."""
    if not draw(st.booleans()):
        return []
    anywhere = days(start, date(2026, 12, 31))
    a = draw(anywhere if near is None else st.one_of(anywhere, days(near, near + timedelta(300))))
    b = a + timedelta(days=draw(st.integers(0, 60)))
    details = {"from": a.isoformat(), "to": b.isoformat(), "reduced_rate": False}
    details["capital_first"] = False
    return [f.Event("DELAY", "judicial_delay", a, details=details)]


def _cash(start: date, end: date, n: int) -> st.SearchStrategy[tuple[f.CashEvent, ...]]:
    one = st.builds(
        lambda d, a, i: f.CashEvent(f"P{i}", d, a),
        days(start, end),
        st.integers(1, 2_000_000),
        st.integers(0, 10_000),
    )
    return st.lists(one, max_size=n, unique_by=lambda c: c.id).map(tuple)


@st.composite
def b2b_files(draw: st.DrawFn, *, with_cash: bool = True) -> f.Facts:
    start = draw(days(date(2025, 1, 1), date(2026, 6, 30)))
    n = draw(st.integers(1, 3))
    items = tuple(
        f.Item(
            f"F-{k}",
            "invoice",
            due_date=draw(days(start - timedelta(days=90), start + timedelta(days=120))),
        )
        for k in range(n)
    )
    openings = tuple(
        f.Delta(i.id, "principal", start, draw(st.integers(1, 5_000_000))) for i in items
    )
    clause = draw(st.sampled_from(["unknown", "no_clause", "cgv_rate"]))
    cgv = draw(st.sampled_from(["3", "7.5", "12"])) if clause == "cgv_rate" else None
    events: list[f.Event] = []
    if draw(st.booleans()):
        kind = draw(st.sampled_from(["sauvegarde", "redressement", "liquidation"]))
        events.append(
            f.Event(
                "OPEN",
                "collective_proceeding_opened",
                draw(days(start, date(2026, 12, 31))),
                details={"kind": kind},
            )
        )
    events += _delays(draw, start)
    if draw(st.booleans()):
        events.append(
            f.Event("ADM", "surendettement_admissible", draw(days(start, date(2026, 12, 31))))
        )
    holds: tuple[f.Hold, ...] = ()
    if draw(st.booleans()):
        placed = draw(days(start - timedelta(days=60), date(2026, 12, 31)))
        lifted = draw(st.one_of(st.none(), days(placed, date(2027, 6, 30))))
        holds = (f.Hold("H", "dispute", placed, lifted),)
    cash = draw(_cash(start, date(2026, 12, 31), 3)) if with_cash else ()
    pre = draw(st.sampled_from(["from_servicing_start", "from_legal_start"]))
    return b2b(
        start=start,
        items=items,
        openings=openings,
        clause=clause,
        cgv=cgv,
        events=events,
        holds=holds,
        cash=cash,
        pre_cutoff=pre,
        claimed=draw(
            st.sampled_from(
                [("late_penalty", "b2b_flat_indemnity"), ("late_penalty",), ("b2b_flat_indemnity",)]
            )
        ),
    )


@st.composite
def b2c_files(draw: st.DrawFn, *, with_cash: bool = True) -> f.Facts:
    start = draw(days(date(2025, 1, 1), date(2026, 6, 30)))
    events: list[f.Event] = []
    due = start + timedelta(days=draw(st.integers(-60, 60)))  # due before or after our start
    if draw(st.booleans()):
        received = draw(
            st.one_of(
                days(start - timedelta(days=30), date(2026, 12, 31)),
                days(due - timedelta(days=30), due + timedelta(days=2)),  # by the due date
            )
        )
        events.append(notice(received, sent=received - timedelta(days=2)))
    if draw(st.booleans()):
        events.append(
            f.Event("ADM", "surendettement_admissible", draw(days(start, date(2026, 12, 31))))
        )
    if draw(st.booleans()):
        events.append(f.Event("ACK", "acknowledgement", draw(days(start, date(2026, 12, 31)))))
    events += _delays(draw, start)
    cash = draw(_cash(start, date(2026, 12, 31), 2)) if with_cash else ()
    return b2c(
        start=start,
        principal=draw(st.integers(1, 3_000_000)),
        due=due,
        events=tuple(events),
        cash=cash,
        owner=draw(st.sampled_from(["other", "consumer_creditor"])),
    )


@st.composite
def consumer_files(draw: st.DrawFn) -> f.Facts:
    start = draw(days(date(2024, 1, 10), date(2026, 3, 1)))
    acc = draw(days(start - timedelta(days=60), date(2026, 9, 30)))
    events: list[f.Event] = list(
        loan_events(
            acc - timedelta(days=draw(st.integers(1, 60))),
            acc,
            days=draw(st.sampled_from([None, 8, 15, 30])),
        )
    )
    if draw(st.booleans()):
        events.append(
            f.Event("ADM", "surendettement_admissible", draw(days(start, date(2026, 12, 31))))
        )
    if draw(st.booleans()):
        events.append(f.Event("ACK", "acknowledgement", draw(days(start, date(2026, 12, 31)))))
    if draw(st.booleans()):
        events.append(f.Event("R", "rescheduling", draw(days(start, date(2026, 12, 31)))))
    if draw(st.booleans()):
        kind = draw(st.sampled_from(["sauvegarde", "redressement", "liquidation"]))
        opened = draw(days(start, date(2026, 12, 31)))
        events.append(
            f.Event("OPEN", "collective_proceeding_opened", opened, details={"kind": kind})
        )
    events += _delays(draw, start, near=acc)
    return consumer(
        start=start,
        principal=draw(st.integers(1, 1_000_000)),
        events=tuple(events),
        cash=draw(_cash(start, date(2026, 12, 31), 2)),
        terms={"statutory_indemnity_clause": draw(st.booleans())},
    )


@st.composite
def pro_files(draw: st.DrawFn) -> f.Facts:
    start = draw(days(date(2024, 1, 10), date(2026, 3, 1)))
    acc = draw(days(start, date(2026, 9, 30)))
    events: list[f.Event] = list(loan_events(acc - timedelta(days=10), acc, days=8))
    if draw(st.booleans()):
        kind = draw(st.sampled_from(["sauvegarde", "redressement", "liquidation"]))
        # the late stream's anniversaries (capitalisation day) and the days before the acceleration
        # are the edges L622-28 is tested on (review round 1, ENG-5)
        first = a_year_after(acc + ONE)
        anniversaries = [first, a_year_after(first)]
        opened = draw(
            st.one_of(
                days(start, date(2027, 6, 30)),
                st.sampled_from(anniversaries),
                days(start, max(start, acc - ONE)),
            )
        )
        events.append(
            f.Event("OPEN", "collective_proceeding_opened", opened, details={"kind": kind})
        )
    if draw(st.booleans()):
        events.append(
            f.Event("ADM", "surendettement_admissible", draw(days(start, date(2027, 6, 30))))
        )
    events += _delays(draw, start, near=acc)
    return pro(
        start=start,
        principal=draw(st.integers(1, 3_000_000)),
        events=tuple(events),
        cash=draw(_cash(start, date(2027, 6, 30), 2)),
        terms={
            "capitalisation_clause": draw(st.booleans()),
            "term_months": draw(st.sampled_from([6, 60])),
        },
    )


GENERATORS: dict[str, Callable[[], st.SearchStrategy[f.Facts]]] = {
    B2B: b2b_files,
    B2C: b2c_files,
    CONSUMER: consumer_files,
    PRO: pro_files,
}


@st.composite
def any_file(draw: st.DrawFn) -> tuple[str, f.Facts, date]:
    code = draw(st.sampled_from(sorted(GENERATORS)))
    facts = draw(GENERATORS[code]())
    through = draw(days(facts.servicing_start, date(2027, 6, 30)))
    return code, facts, through


def _run(
    code: str, facts: f.Facts, through: date, *, book: RateBook | None = None, **kw: Any
) -> Replay:
    return replay(facts, [fixture_pack(code)], book or tables(), through=through, **kw)


def _interest(r: Replay) -> int:
    return sum(x.amount_minor for x in r.lines) + sum(x.amount_minor for x in r.schedule_interest)


def _ledger(entries: tuple[pl.Entry, ...]) -> dict[tuple[str, str], dict[date, int]]:
    """Per (item, component), the running balance at each date an entry moves it."""
    moves: dict[tuple[str, str], dict[date, int]] = {}
    for e in entries:
        for x in e.lines:
            per = moves.setdefault((x.item_id, x.component), {})
            per[e.date] = per.get(e.date, 0) + x.amount_minor
    out: dict[tuple[str, str], dict[date, int]] = {}
    for key, per in moves.items():
        running, path = 0, {}
        for d in sorted(per):
            running += per[d]
            path[d] = running
        out[key] = {d: v for d, v in path.items()}
    return {k: v for k, v in out.items() if any(v.values()) or v}


def _post(r: Replay, run_id: str = "r1") -> tuple[pl.Entry, ...]:
    return pl.apply((), pl.plan(r, ()), run_id=run_id)


# -- 2. monotone without payments -----------------------------------------------------------------


@PROPS
@given(st.one_of(b2b_files(with_cash=False), b2c_files(with_cash=False)), st.data())
def test_property_2_interest_is_non_decreasing_in_through_rate_and_base(
    facts: f.Facts, data: st.DataObject
) -> None:
    code = B2B if facts.legal_regime == "commercial_b2b" else B2C
    t1 = data.draw(days(facts.servicing_start, date(2027, 6, 30)))
    t2 = data.draw(days(t1, date(2027, 6, 30)))
    assert _interest(_run(code, facts, t1)) <= _interest(_run(code, facts, t2))
    bigger = replace(
        facts, deltas=tuple(replace(d, amount_minor=d.amount_minor * 2) for d in facts.deltas)
    )
    assert _interest(_run(code, facts, t2)) <= _interest(_run(code, bigger, t2))
    if code == B2B:
        low = with_(facts, creditor_terms=f.CreditorTerms("cgv_rate", "4"))
        high = with_(facts, creditor_terms=f.CreditorTerms("cgv_rate", "9.5"))
        assert _interest(_run(code, low, t2)) <= _interest(_run(code, high, t2))


# -- 3. posting dates never change the totals -----------------------------------------------------


@PROPS
@given(any_file(), st.lists(days(), max_size=8), st.lists(days(), max_size=8))
def test_property_3_any_set_of_posting_dates_gives_the_same_totals(
    case: tuple[str, f.Facts, date], closes_a: list[date], closes_b: list[date]
) -> None:
    code, facts, through = case
    ra = _run(code, with_(facts, close_dates=(*closes_a, through)), through)
    rb = _run(code, with_(facts, close_dates=(*closes_b, through)), through)
    assert ra.lines == rb.lines and ra.charges == rb.charges and ra.totals() == rb.totals()
    la, lb = _ledger(_post(ra)), _ledger(_post(rb))
    final_a = {k: v[max(v)] for k, v in la.items() if v}
    final_b = {k: v[max(v)] for k, v in lb.items() if v}
    assert final_a == final_b


# -- 4. an artificial split costs at most one minor unit per split --------------------------------


@settings(max_examples=400, deadline=None)
@given(
    base=st.integers(0, 10**11),
    rate=st.integers(0, 30_000_000),
    parts=st.lists(st.integers(1, 400), min_size=2, max_size=6),
    basis=st.sampled_from([360, 365, 366]),
)
def test_property_4_an_artificial_split_changes_the_total_by_at_most_one_per_split(
    base: int, rate: int, parts: list[int], basis: int
) -> None:
    whole = segment_amount(base, rate, sum(parts), basis)
    split = sum(segment_amount(base, rate, k, basis) for k in parts)
    assert abs(split - whole) <= len(parts) - 1


@PROPS
@given(b2c_files(with_cash=False), st.data())
def test_property_4_an_equal_rate_row_is_no_split_at_all(
    facts: f.Facts, data: st.DataObject
) -> None:
    through = data.draw(days(facts.servicing_start, date(2026, 12, 31)))
    plain = _run(B2C, facts, through)
    equal = _run(B2C, facts, through, book=_superseded_equal(tables()))

    def shape(r: Replay) -> list[tuple[date, date, int, int, int]]:
        return [(x.start, x.end, x.base_minor, x.rate_micro, x.amount_minor) for x in r.lines]

    assert shape(equal) == shape(plain)


def _superseded_equal(book: RateBook) -> RateBook:
    """Every current row superseded by a revision of the same value (an equal rate row)."""
    rows = list(book.rows)
    extra = [
        RateRow(
            id=uuid.uuid5(uuid.NAMESPACE_URL, f"equal:{r.id}"),
            index=r.index,
            valid_from=r.valid_from,
            valid_to=r.valid_to,
            revision=r.revision + 1,
            micro=r.micro,
            supersedes_id=r.id,
            recorded_at=None,
        )
        for r in rows
        if r.revision == 1
    ]
    return RateBook([*rows, *extra])


# -- 5, 6, 7. empty plans -------------------------------------------------------------------------


@PROPS
@given(any_file())
def test_property_5_a_no_op_pack_revision_or_an_equal_rate_row_gives_an_empty_plan(
    case: tuple[str, f.Facts, date],
) -> None:
    code, facts, through = case
    posted = _post(_run(code, facts, through))
    revised = replay(
        facts, [fixture_pack(code), edited_pack(code, revision=2)], tables(), through=through
    )
    assert pl.plan(revised, posted).is_empty
    assert pl.plan(_run(code, facts, through, book=_superseded_equal(tables())), posted).is_empty


@PROPS
@given(any_file())
def test_property_6_unchanged_inputs_give_an_empty_plan(case: tuple[str, f.Facts, date]) -> None:
    code, facts, through = case
    posted = _post(_run(code, facts, through))
    assert pl.plan(_run(code, facts, through), posted).is_empty


@PROPS
@given(
    any_file(),
    st.sampled_from(
        [
            "formal_notice",
            "acceleration",
            "collective_proceeding_opened",
            "surendettement_admissible",
            "judgment",
        ]
    ),
    st.data(),
)
def test_property_7_recording_then_voiding_an_event_changes_nothing(
    case: tuple[str, f.Facts, date], kind: str, data: st.DataObject
) -> None:
    code, facts, through = case
    day = data.draw(days(facts.servicing_start, through))
    details: dict[str, Any] = {}
    if kind == "formal_notice":
        details = {
            "sent_on": day.isoformat(),
            "received_on": day.isoformat(),
            "method": "lrar",
            "regularisation_days": 8,
        }
    elif kind == "collective_proceeding_opened":
        details = {"kind": "sauvegarde"}
    elif kind == "judgment":
        details = {"court": "TJ", "case_ref": "1"}
    added = with_(
        facts,
        events=(
            *facts.events,
            f.Event("NEW", kind, day, details=details),
            f.Event("VOID", kind, day, voids="NEW"),
        ),
    )
    posted = _post(_run(code, facts, through))
    voided = _run(code, added, through)
    assert pl.plan(voided, posted).is_empty
    assert voided.lines == _run(code, facts, through).lines
    assert (
        voided.inputs_hash != _run(code, facts, through).inputs_hash
    )  # voided events are in the hash


# -- 8. order of the inputs -----------------------------------------------------------------------


@PROPS
@given(any_file(), st.randoms(use_true_random=False))
def test_property_8_permuted_inputs_give_the_same_output_and_hash(
    case: tuple[str, f.Facts, date], rnd: Any
) -> None:
    code, facts, through = case

    def shuffled(xs: tuple[Any, ...]) -> tuple[Any, ...]:
        out = list(xs)
        rnd.shuffle(out)
        return tuple(out)

    (policy,) = facts.claim_policies
    later = replace(policy, effective_from=through, claimed=frozenset(), version=2)
    same_day = replace(policy, claimed=policy.claimed - {"late_penalty"}, version=3)
    owner = f.OwnerPeriod(facts.servicing_start, "consumer_creditor")
    facts = replace(
        facts,
        claim_policies=(policy, later, same_day),
        owners=(*facts.owners, owner),
        close_dates=(through, facts.servicing_start, through - ONE),
    )
    permuted = replace(
        facts,
        items=shuffled(facts.items),
        deltas=shuffled(facts.deltas),
        events=shuffled(facts.events),
        cash=shuffled(facts.cash),
        holds=shuffled(facts.holds),
        schedule=shuffled(facts.schedule),
        claim_policies=shuffled(facts.claim_policies),
        owners=shuffled(facts.owners),
        close_dates=shuffled(facts.close_dates),
    )
    a, b = _run(code, facts, through), _run(code, permuted, through)
    assert a == b
    assert a.inputs_hash == b.inputs_hash


# -- 9, 10. posting in steps; incremental equals from scratch ------------------------------------


@PROPS
@given(any_file(), st.data())
def test_property_9_posting_through_t1_then_t2_equals_posting_through_t2(
    case: tuple[str, f.Facts, date], data: st.DataObject
) -> None:
    code, facts, t2 = case
    t1 = data.draw(days(facts.servicing_start, t2))
    facts = with_(facts, close_dates=(t1, t2))
    step1 = _post(_run(code, facts, t1))
    p2 = pl.plan(_run(code, facts, t2), step1)
    assume(p2.automatic)
    both = pl.apply(step1, p2, run_id="r2")
    assert _ledger(both) == _ledger(_post(_run(code, facts, t2)))


@PROPS
@given(any_file(), st.data())
def test_property_10_incremental_equals_from_scratch(
    case: tuple[str, f.Facts, date], data: st.DataObject
) -> None:
    code, facts, through = case
    day = data.draw(days(facts.servicing_start, through))
    extra = data.draw(
        st.sampled_from(
            [
                f.Event("LATE", "surendettement_admissible", day),
                f.Event(
                    "LATE", "collective_proceeding_opened", day, details={"kind": "sauvegarde"}
                ),
                f.Event("LATE", "judgment", day, details={"court": "TJ", "case_ref": "9"}),
            ]
        )
    )
    facts = with_(facts, close_dates=(day, through))
    later = with_(facts, events=(*facts.events, extra))
    before = _post(_run(code, facts, through))
    p = pl.plan(_run(code, later, through), before)
    assume(p.automatic)
    incremental = pl.apply(before, p, run_id="r2")
    target = _run(code, later, through)
    scratch = _post(target)

    def engines(entries: tuple[pl.Entry, ...]) -> tuple[pl.Entry, ...]:
        # past a hors-calcul date, an allocation is not the engine's (it stays as posted)
        return tuple(e for e in entries if pl.in_scope(target, e))

    assert _ledger(engines(incremental)) == _ledger(engines(scratch))

    def live(entries: tuple[pl.Entry, ...]) -> list[tuple[str, date, tuple[pl.EntryLine, ...]]]:
        return sorted((e.key, e.date, e.lines) for e in engines(entries) if e.kind == "allocation")

    assert live(incremental) == live(scratch)


# -- 12-18. what the law and the design forbid ---------------------------------------------------


@PROPS
@given(any_file())
def test_property_12_bases_and_capitalisation(case: tuple[str, f.Facts, date]) -> None:
    code, facts, through = case
    r = _run(code, facts, through)
    for x in r.lines:
        assert set(x.base_components) <= {"principal", "capitalised_interest"}
    if facts.legal_regime in ("consumer_credit_pre_ccd2", "commercial_b2b", "consumer_b2c"):
        assert r.capitalisations == ()
    openings = [e.date for e in facts.events if e.kind == "collective_proceeding_opened"]
    for c in r.capitalisations:
        assert all(c.date < o for o in openings)


@PROPS
@given(st.one_of(b2b_files(), b2c_files(), consumer_files(), pro_files()), st.data())
def test_property_13_the_flat_indemnity(facts: f.Facts, data: st.DataObject) -> None:
    code = {"commercial_b2b": B2B, "consumer_b2c": B2C, "consumer_credit_pre_ccd2": CONSUMER}.get(
        facts.legal_regime, PRO
    )
    through = data.draw(days(facts.servicing_start, date(2027, 6, 30)))
    lifted = [
        h.lifted_on for h in facts.holds if h.lifted_on and h.lifted_on >= facts.servicing_start
    ]
    on_lift: bool = data.draw(st.booleans())
    if lifted and on_lift:
        through = lifted[0]  # the day a hold is lifted no longer holds (review round 1, ENG-5)
    r = _run(code, facts, through)
    flat = [c for c in r.charges if c.component == "b2b_flat_indemnity"]
    if code != B2B:
        assert flat == []
        return
    assert len({c.item_id for c in flat}) == len(flat)
    due = {i.id: i.due_date for i in facts.items}
    for c in flat:
        assert all(
            not (e.kind == "collective_proceeding_opened" and e.date <= (due[c.item_id] or e.date))
            for e in facts.events
        )
        active = any(
            h.kind == "dispute"
            and h.placed_on <= through
            and (h.lifted_on is None or h.lifted_on > through)
            for h in facts.holds
        )
        assert c.held == active
        assert c.amount_minor == 4_000


@PROPS
@given(any_file())
def test_property_14_nothing_accrues_or_charges_inside_a_stop(
    case: tuple[str, f.Facts, date],
) -> None:
    code, facts, through = case
    r = _run(code, facts, through)
    stops = [
        e.date
        for e in facts.events
        if e.kind in ("surendettement_admissible", "collective_proceeding_opened")
    ]
    delays = [
        (date.fromisoformat(e.details["from"]), date.fromisoformat(e.details["to"]))
        for e in facts.events
        if e.kind == "judicial_delay"
    ]
    for c in r.charges:
        assert all(c.date < s for s in stops)
        assert all(not a <= c.date <= b for a, b in delays)
    admissions = [e.date for e in facts.events if e.kind == "surendettement_admissible"]
    for p in r.schedule_interest:
        # §3.3 #6: a stop ends every stream (claiming less); L622-28 keeps a long loan's contract
        # interest in sauvegarde or redressement (the pack's keep_if), never past an admissibility
        assert all(p.date < s for s in (admissions if p.kept else stops))
    for x in r.lines:
        # OQ-59 default: a judge's delay suspends every stream but legal interest at the base rate
        if x.component != "legal_interest":
            assert all(x.end <= a or x.start > b for a, b in delays)
        if x.kept:
            continue  # L622-28: a long loan keeps its contract rate (§3.1)
        assert all(x.end <= s for s in stops)


def test_property_15_l313_3_only_on_legal_rate_streams() -> None:
    assert l313_3.applies_to({"index": "legal_rate", "category": "creditor", "per": "semester"})
    for spec in (
        {"index": "ecb_mro", "fixing": "semester_start", "plus_pp": "10"},
        {"index": "legal_rate", "category": "creditor", "times": "3", "per": "semester"},
        {"term": "contract_terms.contract_rate_percent"},
        {"lowest_of": [{"index": "legal_rate", "category": "creditor"}, {"index": "ecb_mro"}]},
    ):
        assert not l313_3.applies_to(spec)


@PROPS
@given(any_file())
def test_property_15_the_majoration_never_reaches_another_stream(
    case: tuple[str, f.Facts, date],
) -> None:
    code, facts, through = case
    enforceable = f.Event(
        "EX", "judgment_enforceable", facts.servicing_start, details={"basis": "x"}
    )
    with_step = with_(facts, events=(*facts.events, enforceable))
    a = _run(code, facts, through, working_day=lambda d: d.weekday() < 5)
    b = _run(code, with_step, through, working_day=lambda d: d.weekday() < 5)
    assert [x for x in a.lines if x.component != "legal_interest"] == [
        x for x in b.lines if x.component != "legal_interest"
    ]


@PROPS
@given(consumer_files(), st.data())
def test_property_16_d312_16_and_d312_17_never_add_up(facts: f.Facts, data: st.DataObject) -> None:
    through = data.draw(days(facts.servicing_start, date(2027, 6, 30)))
    r = _run(CONSUMER, facts, through)
    assert len([c for c in r.charges if c.component == "statutory_indemnity"]) <= 1


@PROPS
@given(consumer_files(), st.lists(days(), max_size=4), st.data())
def test_property_17_forclusion_ignores_acknowledgements(
    facts: f.Facts, acks: list[date], data: st.DataObject
) -> None:
    through = data.draw(days(facts.servicing_start, date(2027, 6, 30)))
    plain = [e for e in facts.events if e.kind != "acknowledgement"]
    extra = tuple(f.Event(f"ACK{i}", "acknowledgement", d) for i, d in enumerate(acks))
    a = _run(CONSUMER, with_(facts, events=tuple(plain)), through)
    b = _run(CONSUMER, with_(facts, events=(*plain, *extra)), through)
    assert [x for x in a.limitation if x.kind == "forclusion"] == [
        x for x in b.limitation if x.kind == "forclusion"
    ]


@PROPS
@given(any_file())
def test_property_18_only_whitelisted_components_are_posted(
    case: tuple[str, f.Facts, date],
) -> None:
    code, facts, through = case
    r = _run(code, facts, through)
    posted = {x.component for e in _post(r) if e.kind != "allocation" for x in e.lines}
    assert posted <= REGIME_WHITELIST[facts.legal_regime]


# -- 24. the file generator reaches an event and a payment on the same day ------------------------


def test_property_24_an_event_and_a_payment_on_the_same_day() -> None:
    found = find(b2b_files(), lambda x: any(e.date == c.date for e in x.events for c in x.cash))
    assert found.cash and found.events


# -- every engine amount is an integer and every line is consistent ------------------------------


@PROPS
@given(any_file())
def test_lines_are_their_own_arithmetic(case: tuple[str, f.Facts, date]) -> None:
    code, facts, through = case
    r = _run(code, facts, through)
    for x in r.lines:
        assert x.start < x.end <= through
        assert x.amount_minor == segment_amount(x.base_minor, x.rate_micro, x.days, x.basis)
        assert x.base_minor > 0
    for c in r.charges:
        assert c.date <= through
    assert all(type(v) is int for v in r.totals().values())
    assert {x.component for x in r.lines} <= INTEREST


# -- review round 1: what is not yet due bears and pays nothing -----------------------------------


@PROPS
@given(st.one_of(consumer_files(), pro_files()), st.data())
def test_before_an_acceleration_no_payment_prepays_capital_not_yet_due(
    facts: f.Facts, data: st.DataObject
) -> None:
    """Design §8.6 step 1, §2.2 #17, for every loan: before an effective acceleration a payment
    never takes principal beyond the capital already due (the schedule's capital after the last
    due instalment is held). Review round 6 (new:payment-after-replacement-imputes-capital-not-yet-
    due): from a recorded rescheduling or measures replacing the table (dated after its first due
    date, `_window`), whose own table is not recorded, the table is read on its eve only — the
    capital not yet due then stays held — and an acceleration on or after it is never judged, so
    it releases nothing (`_decide`)."""
    code = CONSUMER if facts.legal_regime == "consumer_credit_pre_ccd2" else PRO
    through = data.draw(days(facts.servicing_start, date(2027, 6, 30)))
    r = _run(code, facts, through)
    events = f.live_events(facts.events)
    acc = rules.acceleration(events, rules.acceleration_requires(fixture_pack(code).content))
    lines = [x for x in facts.schedule if x.item_id == facts.items[0].id]
    replaced = min(
        (
            e.date
            for e in events
            if e.kind in ("rescheduling", "surendettement_measures")
            and e.source != "tape"
            and e.date > lines[0].due_date
            and e.date <= through
        ),
        default=None,
    )
    principal = facts.deltas[0].amount_minor
    for c in r.cash:
        released = isinstance(acc, f.Event) and (
            replaced is None or max(acc.date, facts.servicing_start) < replaced
        )
        if released and isinstance(acc, f.Event) and acc.date <= c.date:
            break
        read = c.date if replaced is None or c.date < replaced else replaced - ONE
        paid = sum(x.amount_minor for x in c.lines if x.component == "principal")
        assert paid <= max(principal - sched.capital_after_last_due(lines, read), 0)
        principal -= paid


@PROPS
@given(b2c_files(), st.data())
def test_legal_interest_never_runs_on_an_invoice_before_it_is_late(
    facts: f.Facts, data: st.DataObject
) -> None:
    """C. civ. 1231-6 « … retard dans le paiement … »: a notice received by the due date starts
    nothing for that invoice (default, OQ-102)."""
    through = data.draw(days(facts.servicing_start, date(2027, 6, 30)))
    r = _run(B2C, facts, through)
    due = {i.id: i.due_date for i in facts.items}
    for x in r.lines:
        item_due = due[x.item_id]
        assert item_due is not None and x.start >= item_due + timedelta(days=2)


@PROPS
@given(pro_files(), st.data())
def test_a_notice_on_a_loan_covers_only_the_capital_due_when_it_was_received(
    facts: f.Facts, data: st.DataObject
) -> None:
    terms = {**facts.contract_terms, "late_margin_pp": None}
    received = data.draw(days(facts.servicing_start - timedelta(days=30), date(2026, 12, 31)))
    med = notice(received, days=8, id="MED-X")
    facts = with_(facts, contract_terms=terms, events=(*facts.events, med))
    through = data.draw(days(facts.servicing_start, date(2027, 6, 30)))
    r = _run(PRO, facts, through)
    events = f.live_events(facts.events)
    acc = rules.acceleration(events, None)
    accelerated = acc.date if isinstance(acc, f.Event) else None
    receipts = sorted(
        d for e in events if e.kind == "formal_notice" and (d := rules.received_on(e)) is not None
    )
    for x in (x for x in r.lines if x.component == "legal_interest"):
        last = max(d for d in receipts if d < x.start)
        held = (
            0
            if accelerated is not None and accelerated < last
            else sched.capital_after_last_due(facts.schedule, last - ONE)
        )
        assert x.base_minor <= max(facts.deltas[0].amount_minor - held, 0)


@PROPS
@given(b2b_files(with_cash=False), st.data())
def test_property_13_a_dispute_hold_lifted_on_the_day_holds_nothing(
    facts: f.Facts, data: st.DataObject
) -> None:
    """Review round 1 (ENG-5): `Hold.active_at` on the day the hold is lifted."""
    through = data.draw(days(facts.servicing_start, date(2027, 6, 30)))
    hold = f.Hold("H2", "dispute", facts.servicing_start - timedelta(days=90), through)
    r = _run(B2B, with_(facts, holds=(hold,)), through)
    assert not any(c.held for c in r.charges)


@PROPS
@given(any_file(), st.data())
def test_a_judgment_freezes_every_file_from_its_date(
    case: tuple[str, f.Facts, date], data: st.DataObject
) -> None:
    """Design §1, §2.2 #8 (D11), whatever the pack's `hors_calcul_if` lists."""
    code, facts, through = case
    day = data.draw(days(facts.servicing_start, through))
    judgment = f.Event("JUDG", "judgment", day, details={"court": "TJ", "case_ref": "1"})
    r = _run(code, with_(facts, events=(*facts.events, judgment)), through)
    if not r.computable:
        return
    assert r.frozen_from is not None and r.frozen_from <= day
    assert all(x.end <= day for x in r.lines)
    assert all(c.date < day for c in r.charges)
    assert all(p.date < day for p in r.schedule_interest)


# -- verifier lows of review round 1: the 1343-2 year around 29 February --------------------------

#: Triggers at the edges of the year's count: 28 February, 29 February and 1 March, before, in and
#: after a leap year.
LEAP_EDGES = (
    date(2023, 2, 28),
    date(2023, 3, 1),
    date(2024, 2, 28),
    date(2024, 2, 29),
    date(2024, 3, 1),
    date(2027, 2, 28),
    date(2027, 3, 1),
)


def _whole_years(first: date, through: date) -> list[date]:
    """Each day a whole year is over, from `first` then from each other: the same day and month,
    1 March for a 29 February in a year without one (the later reading, founder question)."""
    out: list[date] = []
    day = first
    while True:
        try:
            day = day.replace(year=day.year + 1)
        except ValueError:
            day = date(day.year + 1, 3, 1)
        if day > through:
            return out
        out.append(day)


@PROPS
@given(
    st.one_of(st.sampled_from(LEAP_EDGES), days(date(2023, 2, 1), date(2027, 3, 31))),
    st.sampled_from([0, 1]),
    st.integers(10_000, 3_000_000),
    st.data(),
)
def test_capitalisation_comes_a_whole_year_after_the_first_day_under_both_offsets(
    trigger: date, offset: int, principal: int, data: st.DataObject
) -> None:
    """C. civ. 1343-2 « … dus au moins pour une année entière … »: the late stream capitalises a
    whole year after its first day (the acceleration, plus the offset), then a whole year after
    each capitalisation — never a day early under either offset. The opening is the schedule's
    capital not yet due at our start plus `principal` of arrears, unpaid throughout, so the
    acceleration counts whatever the notice's delay reads (M3b-3 review round 1: an opening below
    the capital not yet due showed no arrears, and a delay moved over Easter to a later instalment
    read the notice regularised — a world the property does not describe)."""
    start = date(2023, 1, 15)
    lines = sched.rebuild(
        "P-1",
        principal_minor=5_000_000,
        rate_micro=4_200_000,
        months=60,
        first_due=date(2022, 7, 10),
    )
    facts = pro(
        start=start,
        principal=sched.capital_after_last_due(lines, start) + principal,
        events=loan_events(trigger - timedelta(days=18), trigger, days=8),
    )
    through = data.draw(days(trigger, date(2028, 6, 30)))
    r = _run(PRO, facts, through, conventions=Conventions(first_day_offset=offset))
    first = trigger + timedelta(days=offset)
    assert [c.date for c in r.capitalisations] == _whole_years(first, through)


# -- the claim policy: a waiver from origin only lowers (M3b-2 review round 8) ---------------------

CLAIM_COMPONENTS = ("legal_interest", "late_penalty")
PRE_CUTOFFS = ("from_servicing_start", "from_legal_start")
POLICY_DAY0 = date(2026, 1, 1)


#: A draw: a composite strategy's `draw` or `st.data().draw`.
Draw = Callable[[st.SearchStrategy[Any]], Any]


def _components(draw: Draw, among: frozenset[str] | tuple[str, ...]) -> frozenset[str]:
    """A subset of `among`: all of it in about half the draws (else a scope's versions rarely share
    a component, and a waiver, which claims a subset of each, claims nothing)."""
    if not among:
        return frozenset()
    if draw(st.booleans()):
        return frozenset(among)
    return frozenset(draw(st.sets(st.sampled_from(sorted(among)))))


def _as_the_command_stores_a_waiver(
    draw: Draw, rows: list[f.ClaimPolicy], scope: str
) -> f.ClaimPolicy:
    """public.set_claim_policy's waiver from origin: the scope's next number, dated from the scope's
    first version, claiming a subset of every earlier version of its scope (waivers included); any
    `pre_cutoff` (the command does not check it)."""
    mine = [p for p in rows if p.scope == scope]
    return f.ClaimPolicy(
        min(p.effective_from for p in mine),
        _components(draw, frozenset.intersection(*(p.claimed for p in mine))),
        draw(st.sampled_from(PRE_CUTOFFS)),
        "from_origin",
        max(p.version for p in mine) + 1,
        scope,
    )


@st.composite
def recorded_policies(draw: st.DrawFn) -> list[f.ClaimPolicy]:
    """Each scope's versions as public.set_claim_policy records them: numbered in recording order,
    each prospective when recorded (so its day is not ordered by its number), a waiver from a date
    a version like the others, a waiver from origin as the command stores it. In half the draws the
    versions' days are among four, so scopes often begin on one day."""
    far: bool = draw(st.booleans())
    offsets = st.integers(0, 200) if far else st.sampled_from((0, 60, 120, 180))
    rows: list[f.ClaimPolicy] = []
    for scope in f.CLAIM_POLICY_SCOPES:
        for number in range(1, draw(st.integers(0, 3)) + 1):
            if number > 1 and draw(st.integers(0, 2)) == 0:
                rows.append(_as_the_command_stores_a_waiver(draw, rows, scope))
                continue
            rows.append(
                f.ClaimPolicy(
                    POLICY_DAY0 + timedelta(days=draw(offsets)),
                    _components(draw, CLAIM_COMPONENTS),
                    draw(st.sampled_from(PRE_CUTOFFS)),
                    draw(st.sampled_from((None, "from_date"))),
                    number,
                    scope,
                )
            )
    return rows


class _PolicyRows:
    """The one read of `_Batch._policies` (public.claim_policy's rows of the file's mandate)."""

    def __init__(self, rows: list[f.ClaimPolicy]) -> None:
        self.found = [
            (
                "mandate",
                None if p.scope == "mandate" else "portfolio",
                "account" if p.scope == "account" else None,
                None,
                p.version,
                p.effective_from,
                sorted(p.claimed),
                p.pre_cutoff,
                p.waiver_scope,
            )
            for p in rows
        ]

    def execute(self, _sql: str, _args: object) -> _PolicyRows:
        return self

    def fetchall(self) -> list[tuple[Any, ...]]:
        return self.found


def _chain(rows: list[f.ClaimPolicy]) -> list[f.ClaimPolicy]:
    """The claim-policy versions the loader gives the engine for a file of these rows: the loader's
    own choice (engine_db `_policies`), on its one read."""
    batch = engine_db._Batch(cast(Any, _PolicyRows(rows)), ["account"], POLICY_DAY0)
    file = ("account", "org", "client", "portfolio", "commercial_b2b", "EUR", None, None, "mandate")
    chosen = batch._policies({"account": file})["account"]
    assert batch.blocks == {}
    return chosen


def _our_start(rows: list[f.ClaimPolicy], offset: int, data: st.DataObject) -> date:
    """Our servicing start: any day, or (half the draws) on or just after a version's day, where
    one takes over — a waiver's own day (its scope's first) included, which a uniform day rarely
    hits: on 4e8e780 the first property below found the verifier's minimal example with only two
    seeds in three until its start was drawn this way."""
    days = sorted({p.effective_from for p in rows})
    near: bool = len(days) > 0 and data.draw(st.booleans())
    if near:
        return data.draw(st.sampled_from(days)) + timedelta(days=data.draw(st.integers(0, 3)))
    return POLICY_DAY0 + timedelta(days=offset)


def _never_raises(
    before: list[f.ClaimPolicy], after: list[f.ClaimPolicy], start: date, data: st.DataObject
) -> None:
    pre_cutoff: dict[str, Any] = {"by_claim_policy": True}
    skip = data.draw(st.sampled_from((True, False, None)))
    if skip is not None:
        pre_cutoff["skip_if_seller_included"] = skip
    seller = data.draw(st.lists(st.sampled_from(CLAIM_COMPONENTS), max_size=2))
    without = rules.claims(before, start, pre_cutoff, seller)
    with_it = rules.claims(after, start, pre_cutoff, seller)
    raised = [
        (c, POLICY_DAY0 + timedelta(days=d))
        for d in range(-30, 260)
        for c in CLAIM_COMPONENTS
        if with_it(c, POLICY_DAY0 + timedelta(days=d))
        and not without(c, POLICY_DAY0 + timedelta(days=d))
    ]
    assert raised == [], (before, after, start)


@settings(max_examples=300, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(recorded_policies(), st.integers(-10, 220), st.data())
def test_a_waiver_from_origin_as_the_command_stores_it_never_raises_any_day(
    rows: list[f.ClaimPolicy], start_offset: int, data: st.DataObject
) -> None:
    """M3b-2 review round 8 (new:waiver-from-origin-pre-cutoff-raises-days-before-start): design
    §5.2 — a waiver from origin « can only lower amounts ». A waiver recorded as the command
    records it, on any scope with a version, never makes the file claim a component on a day it
    did not claim without it — before our start (its `pre_cutoff`) or after — through the loader's
    chain of scopes, whatever the pack's seller skip and the seller's billing. On 4e8e780 a waiver
    saying `from_legal_start` after a version saying `from_servicing_start` raised the days before
    our start (the verifier's minimal example)."""
    scopes = sorted({p.scope for p in rows})
    assume(scopes)
    waiver = _as_the_command_stores_a_waiver(data.draw, rows, data.draw(st.sampled_from(scopes)))
    start = _our_start(rows, start_offset, data)
    _never_raises(_chain(rows), _chain([*rows, waiver]), start, data)


@settings(max_examples=300, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(recorded_policies(), st.integers(-10, 220), st.data())
def test_a_waiver_reaching_every_version_lowers_each_day_to_what_it_still_claims(
    rows: list[f.ClaimPolicy], start_offset: int, data: st.DataObject
) -> None:
    """M3b-2 review round 9 (new:prestart-waived-component-mutant-survives, mutant MP7): the two «
    never raises » properties are one-sided; this one is exact. A waiver from origin in the most
    specific scope recorded, with that scope's next number, reaches every version the file reads
    (rules.waived_by: its own scope's lower numbers, every broader scope's), so on every day the
    file claims a component with it exactly when it did without it, the waiver claims it too and,
    before our start, the waiver says `from_legal_start` — any day, components and `pre_cutoff`,
    whatever the pack's seller skip and the seller's billing. MP7 (before our start, the version's
    own components, not what the waivers leave) claimed a component the waiver removed."""
    present = [s for s in reversed(f.CLAIM_POLICY_SCOPES) if any(p.scope == s for p in rows)]
    assume(present)
    scope = present[0]
    waiver = f.ClaimPolicy(
        POLICY_DAY0 + timedelta(days=data.draw(st.integers(-20, 220))),
        _components(data.draw, CLAIM_COMPONENTS),
        data.draw(st.sampled_from(PRE_CUTOFFS)),
        "from_origin",
        max(p.version for p in rows if p.scope == scope) + 1,
        scope,
    )
    start = _our_start(rows, start_offset, data)
    pre_cutoff: dict[str, Any] = {"by_claim_policy": True}
    skip = data.draw(st.sampled_from((True, False, None)))
    if skip is not None:
        pre_cutoff["skip_if_seller_included"] = skip
    seller = data.draw(st.lists(st.sampled_from(CLAIM_COMPONENTS), max_size=2))
    without = rules.claims(_chain(rows), start, pre_cutoff, seller)
    with_it = rules.claims(_chain([*rows, waiver]), start, pre_cutoff, seller)
    wrong = [
        (c, day)
        for day in (POLICY_DAY0 + timedelta(days=d) for d in range(-30, 260))
        for c in CLAIM_COMPONENTS
        if with_it(c, day)
        != (
            without(c, day)
            and c in waiver.claimed
            and (day >= start or waiver.pre_cutoff == "from_legal_start")
        )
    ]
    assert wrong == [], (rows, waiver, start)


def _any_waiver(draw: Draw, rows: list[f.ClaimPolicy]) -> f.ClaimPolicy:
    """Any waiver from origin (a row written by hand): any scope, or (half the draws) one without a
    version, the scope's next number, any day, or (half the draws) just before a version's day,
    any components, any `pre_cutoff`."""
    empty = [s for s in f.CLAIM_POLICY_SCOPES if all(p.scope != s for p in rows)]
    alone: bool = len(empty) > 0 and draw(st.booleans())
    scope = draw(st.sampled_from(empty if alone else f.CLAIM_POLICY_SCOPES))
    days = sorted({p.effective_from for p in rows})
    near: bool = len(days) > 0 and draw(st.booleans())
    day = (
        draw(st.sampled_from(days)) - timedelta(days=draw(st.integers(0, 3)))
        if near
        else POLICY_DAY0 + timedelta(days=draw(st.integers(-20, 220)))
    )
    return f.ClaimPolicy(
        day,
        _components(draw, CLAIM_COMPONENTS),
        draw(st.sampled_from(PRE_CUTOFFS)),
        "from_origin",
        max((p.version for p in rows if p.scope == scope), default=0) + 1,
        scope,
    )


@settings(max_examples=300, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(recorded_policies(), st.integers(-10, 220), st.data())
def test_any_waiver_from_origin_never_raises_any_day(
    rows: list[f.ClaimPolicy], start_offset: int, data: st.DataObject
) -> None:
    """The same for any waiver from origin rules.claims may be given (a golden case, a row written
    by hand): any scope, the scope's next number, any day, any components, any `pre_cutoff` — a
    waiver is no version of its own, it only lowers the versions it reaches (M3b-2 review round
    8). On 4e8e780 a waiver claiming more than the version before it, or dated before every
    version, was in force from its own day."""
    waiver = _any_waiver(data.draw, rows)
    start = _our_start([*rows, waiver], start_offset, data)
    _never_raises(rows, [*rows, waiver], start, data)
    # and through the loader's chain of scopes: a waiver never sets its scope's first day, so it
    # never drops a broader version (one alone in its scope, or dated before its scope's versions,
    # did when it set that day: review round 8, the chain fixture's waiver-alone-sets-no-cutoff)
    chained = _chain([*rows, waiver])
    assert [p for p in chained if p != waiver] == _chain(rows)
    _never_raises(_chain(rows), chained, start, data)


def _claimed_as_designed(
    rows: list[f.ClaimPolicy], start: date, billed: list[str], component: str, day: date
) -> bool:
    """Design §5.2 and §8.5 read on every row recorded, with neither the loader's choice nor
    `rules`: the most specific scope with a version from that day (before our start, from our
    start) or earlier governs, by its version from the latest day (of two, the higher number); it
    claims what it lists and what every waiver from origin of a narrower scope, or of its own with
    a higher number, still lists, WHATEVER THE WAIVER'S DAY; before our start, only if all of them
    say `from_legal_start`, less `billed` (what the seller billed, when the pack skips it)."""
    on = max(day, start)
    narrower: list[str] = []
    for scope in reversed(f.CLAIM_POLICY_SCOPES):
        begun = [
            p
            for p in rows
            if p.scope == scope and p.waiver_scope != "from_origin" and p.effective_from <= on
        ]
        if begun:
            version = max(begun, key=lambda p: (p.effective_from, p.version))
            read = [version] + [
                w
                for w in rows
                if w.waiver_scope == "from_origin"
                and (w.scope in narrower or (w.scope == scope and w.version > version.version))
            ]
            if day < start and (
                component in billed or any(p.pre_cutoff != "from_legal_start" for p in read)
            ):
                return False
            return all(component in p.claimed for p in read)
        narrower.append(scope)
    return False


@settings(max_examples=300, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(recorded_policies(), st.integers(-10, 220), st.booleans(), st.data())
def test_the_policies_a_file_is_given_claim_each_day_what_the_design_says(
    rows: list[f.ClaimPolicy], start_offset: int, by_hand: bool, data: st.DataObject
) -> None:
    """M3b-1 follow-up verification, second round (new:portfolio-waiver-from-origin-dropped-when-
    the-file-has-its-own-earlier-version): exact, on any scopes, with any waivers from origin (as
    the command stores them and, in half the draws, one more by hand): the versions the loader
    chooses, read by `rules.claims`, claim each component on each day exactly when
    `_claimed_as_designed` says so on all the rows. 98b9bac dropped a portfolio's waiver from the
    file's own first day on, so the mandate's version governing the file's days before it kept
    claiming what the waiver removes."""
    if by_hand:
        rows = [*rows, _any_waiver(data.draw, rows)]
    start = _our_start(rows, start_offset, data)
    pre_cutoff: dict[str, Any] = {"by_claim_policy": True}
    skip = data.draw(st.sampled_from((True, False, None)))
    if skip is not None:
        pre_cutoff["skip_if_seller_included"] = skip
    seller = data.draw(st.lists(st.sampled_from(CLAIM_COMPONENTS), max_size=2))
    claimed = rules.claims(_chain(rows), start, pre_cutoff, seller)
    wrong = [
        (c, day)
        for day in (POLICY_DAY0 + timedelta(days=d) for d in range(-30, 260))
        for c in CLAIM_COMPONENTS
        if claimed(c, day) != _claimed_as_designed(rows, start, seller if skip else [], c, day)
    ]
    assert wrong == [], (rows, start)


def test_a_broader_scope_s_waiver_from_origin_reaches_the_file_whatever_its_first_day() -> None:
    """The same defect, written out: the mandate's version 1 claims from 2026-01-01; the portfolio's
    and the file's versions 1 both start on 2026-06-01 (the file's claims nothing), or the file's
    earlier. The portfolio waives everything from origin, dated by the command from its first
    version (2026-06-01). The mandate's version still governs the file's days before its own first
    version, so the waiver lowers it there: nothing is claimed on any day. The file's own version
    keeps what it claims (the most specific scope wins from its first day). A mandate's waiver
    written by hand with a later day (the command dates it from version 1) reaches it alike."""
    every = frozenset(CLAIM_COMPONENTS)
    mandate = f.ClaimPolicy(date(2026, 1, 1), every, scope="mandate")
    portfolio = f.ClaimPolicy(date(2026, 6, 1), every, scope="portfolio")
    waiver = replace(portfolio, claimed=frozenset(), waiver_scope="from_origin", version=2)
    for first in (date(2026, 6, 1), date(2026, 4, 1)):
        for own_claims in (frozenset[str](), every):
            own = f.ClaimPolicy(first, own_claims, scope="account")
            before = _chain([mandate, portfolio, own])
            assert before == [own, mandate]  # the portfolio's version never governs this file
            chain = _chain([mandate, portfolio, own, waiver])
            assert chain == [own, waiver, mandate]
            by_hand = _chain([mandate, portfolio, own, replace(waiver, scope="mandate")])
            assert by_hand == [own, mandate, replace(waiver, scope="mandate")]
            for day, without in (
                (date(2026, 3, 1), every),
                (first - ONE, every),
                (first, own_claims),
                (date(2026, 9, 1), own_claims),
            ):
                for chosen, claims in (
                    (before, without),
                    (chain, own_claims if day >= first else ()),
                    (by_hand, own_claims if day >= first else ()),
                ):
                    claimed = rules.claims(chosen, date(2026, 3, 1), None, ())
                    assert {c for c in CLAIM_COMPONENTS if claimed(c, day)} == set(claims), day
