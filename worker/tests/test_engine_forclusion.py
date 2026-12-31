"""M3b-4 (plan docs/design/m3b-4-plan.md §5): the consumer loan's engine rules on the committed
packs.

* R312-35's forclusion: the first unregularised incident — a schedule due date, never a cash date,
the payments imputed on the oldest instalments (a brute-force oracle, Hypothesis); a payment later
returned never paid its instalment; restarts only from facts recorded with their document (never the
tape), the first rescheduling only, before the first acceleration, never once acquired; a court
claim interrupts it, an acknowledgement never does. * `notice_delay_not_assessed` only where the run
counts the acceleration (never hors calcul, after the servicing end, outside coverage), and only for
the consumer regimes. * Capitalisation forced false and the whitelist (properties, oracle lists keep
duplicates). * D312-16's base: the lower of the schedule's capital and the principal; none on a base
of 0."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, timedelta

import pytest
from engine_helpers import consumer, loan_events, notice, pro, tables
from hypothesis import example, given, settings
from hypothesis import strategies as st
from test_engine_rules import _two_loans

from collectoo_worker import rule_packs
from collectoo_worker.engine import facts as f
from collectoo_worker.engine import packs
from collectoo_worker.engine import plan as pl
from collectoo_worker.engine import schedule as sc
from collectoo_worker.engine.daycount import add_months
from collectoo_worker.engine.replay import Replay, replay

PRE = rule_packs.load_file(
    rule_packs.RULE_PACKS
    / "consumer_instalment_loan.consumer_credit_pre_ccd2"
    / "2016-10-01.r1.yaml"
)
CCD2 = rule_packs.load_file(
    rule_packs.RULE_PACKS / "consumer_instalment_loan.consumer_credit_ccd2" / "2026-11-20.r1.yaml"
)
PRO = rule_packs.load_file(
    rule_packs.RULE_PACKS / "professional_loan.professional_credit" / "2016-10-01.r1.yaml"
)
LINES = sc.rebuild(
    "L-1", principal_minor=1_000_000, rate_micro=6_000_000, months=48, first_due=date(2023, 4, 5)
)
QUIET: tuple[f.Event, ...] = ()
#: Example 1's contract terms with the capital lent: the table the loader rebuilds from them when
#: none is imported (`schedule.from_terms`), the contract's own (review round 8).
CONTRACT_TERMS = {
    "principal_minor": 1_000_000,
    "contract_rate_percent": "6",
    "rate_type": "fixed",
    "term_months": 48,
    "first_due_date": "2023-04-05",
    "instalment_minor": 23_485,
}


def _contract_table() -> tuple[f.ScheduleLine, ...]:
    """Example 1's table rebuilt from the contract's terms (LINES' lines, the contract's own)."""
    rebuilt = sc.from_terms("L-1", CONTRACT_TERMS)
    assert isinstance(rebuilt, list)
    return tuple(rebuilt)


def _rebuilt(facts: f.Facts) -> f.Facts:
    return replace(facts, schedule=_contract_table())


def _run(facts: f.Facts, through: date, pack: packs.Pack = PRE) -> Replay:
    return replay(facts, [pack], tables(), through=through)


def _forclusion(result: Replay) -> tuple[date, date] | None:
    found = [x for x in result.limitation if x.kind == "forclusion"]
    assert len(found) <= 1
    return (found[0].start, found[0].date) if found else None


def _notes(result: Replay, code: str) -> list[f.Day | None]:
    return [n.date for n in result.notes if n.code == code]


def _pay(i: int, day: date, amount: int, returned: date | None = None) -> f.CashEvent:
    return f.CashEvent(f"VIR-{i}", day, amount, returned_on=returned, booking=day)


# -- the first unregularised incident ------------------------------------------------------------


def test_the_incident_is_a_due_date_never_a_cash_date() -> None:
    """A payment between two due dates never dates the incident: #30 unpaid, half of it paid on
    2025-09-20, the rest never: the incident stays #30's due date."""
    facts = consumer(events=QUIET, cash=[_pay(1, date(2025, 9, 20), 10_000)])
    start, _ = _forclusion(_run(facts, date(2025, 10, 1))) or (None, None)
    assert start == date(2025, 9, 5)


def test_a_payment_returned_before_the_reading_day_never_paid() -> None:
    """Returned before the day read (no acceleration: through): the arrears include it anyway."""
    paid = consumer(events=QUIET, cash=[_pay(1, date(2025, 9, 5), 23_485)])
    returned = consumer(
        events=QUIET, cash=[_pay(1, date(2025, 9, 5), 23_485, returned=date(2025, 9, 25))]
    )
    assert _forclusion(_run(paid, date(2025, 10, 1))) is None  # #30 paid, #31 not yet due
    assert _forclusion(_run(returned, date(2025, 10, 1))) == (date(2025, 9, 5), date(2027, 9, 5))


def _oracle(
    dues: list[tuple[date, int]], payments: list[tuple[date, int]], day: date
) -> date | None:
    """Brute force: each payment pays what is due by its day, no more (the waterfall holds the
    capital not yet due); the payments are imputed on the oldest instalments; the incident is the
    due date of the oldest instalment not wholly paid on `day`."""
    paid = 0
    for when, amount in sorted(payments):
        if when > day:
            continue
        due_then = sum(a for d, a in dues if d <= when)
        paid += min(amount, max(due_then - paid, 0))
    cumulative = 0
    for d, a in sorted(dues):  # a list: two instalments of one day are both counted
        if d > day:
            break
        cumulative += a
        if cumulative > paid:
            return d
    return None


@settings(max_examples=60, deadline=None)
@given(
    payments=st.lists(
        st.tuples(
            st.integers(min_value=0, max_value=300), st.integers(min_value=1, max_value=60_000)
        ),
        max_size=8,
    ),
    span=st.integers(min_value=20, max_value=330),
)
def test_the_incident_is_the_oldest_first_imputation(
    payments: list[tuple[int, int]], span: int
) -> None:
    """The walk-back equals the brute force on a loan serviced from before its first instalment of
    the period: 4 246,66 € opened on 2025-08-20 (the CRD after #29), #30 onwards due monthly."""
    start = date(2025, 8, 20)
    through = start + timedelta(days=span)
    cash = [_pay(i, start + timedelta(days=d), a) for i, (d, a) in enumerate(payments)]
    facts = consumer(events=QUIET, cash=cash, claimed=("contractual_interest",))
    got = _forclusion(_run(facts, through))
    dues = [
        (x.due_date, x.capital_minor + x.interest_minor)
        for x in LINES
        if start < x.due_date <= through
    ]
    want = _oracle(dues, [(c.date, c.amount_minor) for c in cash], through)
    assert (got[0] if got else None) == want


# -- restarts ------------------------------------------------------------------------------------


def _resched(day: date, *, source: str = "ops", id: str = "RES") -> f.Event:
    return f.Event(id, "rescheduling", day, source=source)


def test_a_rescheduling_known_from_the_tape_never_restarts() -> None:
    """Brief B8: a tape event never extends a limitation; read as recorded by ops it would leave the
    replaced table unread (no date: the note)."""
    taped = consumer(events=(_resched(date(2025, 10, 20), source="tape"),))
    result = _run(taped, date(2026, 3, 10))
    assert _forclusion(result) == (date(2025, 9, 5), date(2027, 9, 5))
    assert _notes(result, "forclusion_restart_unread") == []
    recorded = consumer(events=(_resched(date(2025, 10, 20)),))
    assert _notes(_run(recorded, date(2026, 3, 10)), "forclusion_restart_unread") == [
        date(2025, 10, 20)
    ]


def test_the_forclusion_is_acquired_at_the_end_of_its_last_day() -> None:
    """OQ-112 at the boundary (CPC 641, 642: a period in years ends on the same day of the last
    year, at its end): nothing paid from our start, the incident #30 (2025-09-05) runs to its last
    day 2027-09-05. A rescheduling on that day comes while it still runs (read: its schedule is not
    recorded, the note); one the next day comes after it is acquired and restarts nothing."""
    on_last_day = _run(consumer(events=(_resched(date(2027, 9, 5)),)), date(2027, 12, 31))
    assert _notes(on_last_day, "forclusion_restart_after_acquired") == []
    assert _notes(on_last_day, "forclusion_restart_unread") == [date(2027, 9, 5)]
    day_after = _run(consumer(events=(_resched(date(2027, 9, 6)),)), date(2027, 12, 31))
    assert [
        (n.date, n.detail) for n in day_after.notes if n.code == "forclusion_restart_after_acquired"
    ] == [(date(2027, 9, 6), "rescheduling:2027-09-05")]
    assert _notes(day_after, "forclusion_restart_unread") == []
    assert _forclusion(day_after) == (date(2025, 9, 5), date(2027, 9, 5))


def test_a_court_claim_interrupts_and_an_acknowledgement_never_does() -> None:
    claim = f.Event("CC", "court_claim_filed", date(2026, 1, 15))
    ack = f.Event("AK", "acknowledgement", date(2026, 1, 15))
    [line] = _run(consumer(events=(claim,)), date(2026, 3, 10)).limitation
    assert (line.start, line.date, line.uninterrupted) == (
        date(2025, 9, 5),
        date(2028, 1, 15),
        date(2027, 9, 5),
    )
    [line] = _run(consumer(events=(ack,)), date(2026, 3, 10)).limitation
    assert (line.date, line.uninterrupted) == (date(2027, 9, 5), date(2027, 9, 5))


def test_a_tape_acceleration_still_stops_a_restart() -> None:
    """Cass. 1re civ. 1er oct. 2014: no rescheduling once the lender relied on the acceleration; a
    seller's acceleration known from the tape makes the forclusion earlier, never later."""
    acc = f.Event("DT", "acceleration", date(2025, 10, 1), source="tape")
    result = _run(consumer(events=(acc, _resched(date(2025, 10, 20)))), date(2026, 3, 10))
    assert _notes(result, "forclusion_restart_after_acceleration") == [date(2025, 10, 20)]
    assert _forclusion(result) == (date(2025, 9, 5), date(2027, 9, 5))


# -- notice_delay_not_assessed ---------------------------------------------------------------------


def test_the_delay_note_where_the_run_counts_the_acceleration_only() -> None:
    counted = _run(consumer(), date(2026, 3, 10))
    assert [(n.date, n.detail) for n in counted.notes if n.code == "notice_delay_not_assessed"] == [
        (date(2025, 12, 10), "15")
    ]
    judged = consumer(
        events=(
            *loan_events(date(2025, 11, 20), date(2025, 12, 10)),
            f.Event("JG", "judgment", date(2025, 12, 1), details={"court": "TJ", "case_ref": "1"}),
        )
    )
    assert _notes(_run(judged, date(2026, 3, 10)), "notice_delay_not_assessed") == []
    ended = replace(consumer(), servicing_end=date(2025, 12, 1))
    assert _notes(_run(ended, date(2026, 3, 10)), "notice_delay_not_assessed") == []
    outside = replace(consumer(), contract_date=date(2026, 11, 20))
    assert _notes(_run(outside, date(2026, 3, 10)), "notice_delay_not_assessed") == []
    unjustified = consumer(events=(f.Event("DT", "acceleration", date(2025, 12, 10), details={}),))
    assert _notes(_run(unjustified, date(2026, 3, 10)), "notice_delay_not_assessed") == []


def test_a_professional_loan_s_delay_is_not_noted() -> None:
    assert _notes(_run(pro(), date(2026, 10, 31), PRO), "notice_delay_not_assessed") == []


# -- capitalisation and the whitelist
# ----------------------------------------------------------------


@settings(max_examples=40, deadline=None)
@given(
    acc_days=st.integers(min_value=40, max_value=200),
    years=st.integers(min_value=1, max_value=3),
    clause=st.sampled_from([True, False, None]),
    pack=st.sampled_from(["pre", "ccd2"]),
)
def test_no_capitalisation_and_only_the_whitelist(
    acc_days: int, years: int, clause: bool | None, pack: str
) -> None:
    """Design §14.2 #12 and #18: never capitalised for a consumer regime, whatever the clause, a
    year after the late interest's first day or more; only the regime's whitelist posts."""
    notice_on = date(2025, 8, 20) + timedelta(days=acc_days - 30)
    acc = date(2025, 8, 20) + timedelta(days=acc_days)
    terms = {} if clause is None else {"capitalisation_clause": clause}
    facts = consumer(events=loan_events(notice_on, acc), terms=terms)
    chosen = PRE
    if pack == "ccd2":
        facts = replace(
            facts, legal_regime="consumer_credit_ccd2", contract_date=date(2026, 11, 20)
        )
        chosen = CCD2
    result = _run(facts, acc + timedelta(days=366 * years), chosen)
    assert result.capitalisations == ()
    posted = [component for (_item, component) in result.balances]  # a list: duplicates kept
    allowed = packs.REGIME_WHITELIST[facts.legal_regime] | {"principal"}
    assert [c for c in posted if c not in allowed] == []


# -- D312-16's base
# ---------------------------------------------------------------------------------


def test_d312_16_bears_on_the_lower_of_the_schedule_and_the_principal() -> None:
    """A prepayment lowers the capital remaining due: 2 900,00 € opened (the schedule's CRD after
    #29 is 4 246,66 €), the unpaid contract interest of #30-#35 (111,27 €) left without effect by
    the notice received 2026-02-10 (15 days), the acceleration on 2026-03-01. The schedule's capital
    after #35 is 2 948,83 €, the loan's 2 900,00 €: 8 % of the lower, 232,00 (never 235,91)."""
    facts = consumer(principal=290_000, events=loan_events(date(2026, 2, 10), date(2026, 3, 1)))
    result = _run(facts, date(2026, 3, 10))
    [charge] = result.charges
    assert (charge.base_minor, charge.amount_minor) == (290_000, 23_200)


def test_no_d312_16_line_on_a_nil_base() -> None:
    """Accelerated after the last instalment (#48, 2027-03-05): no capital remains due after it, so
    8 % of nothing gives no line (never a line of 0,00), the note says why."""
    facts = consumer(events=loan_events(date(2027, 3, 15), date(2027, 4, 10)))
    result = _run(facts, date(2027, 5, 10))
    assert result.charges == ()
    assert _notes(result, "indemnity_base_nil") == [date(2027, 4, 10)]


# -- review round 1 ------------------------------------------------------------------------------


def _detail(result: Replay, code: str) -> list[tuple[f.Day | None, str]]:
    return [(n.date, n.detail) for n in result.notes if n.code == code]


def test_the_forclusion_is_acquired_at_the_end_of_its_last_day_on_a_weekday() -> None:
    """LAW-6: the boundary on a weekday, apart from CPC 642 al. 2 (not applied to the forclusion,
    TJ Poitiers 13 janv. 2026; the Sunday case above): #30 paid on its day, #31 (2025-10-05)
    never; its last day 2027-10-05 is a Tuesday. A rescheduling that day comes while it runs, one
    on 2027-10-06 after it is acquired."""
    assert date(2027, 10, 5).isoweekday() == 2
    paid = [_pay(1, date(2025, 9, 5), 23_485)]
    on_last = _run(consumer(events=(_resched(date(2027, 10, 5)),), cash=paid), date(2027, 12, 31))
    assert _detail(on_last, "forclusion_restart_after_acquired") == []
    day_after = _run(consumer(events=(_resched(date(2027, 10, 6)),), cash=paid), date(2027, 12, 31))
    assert _detail(day_after, "forclusion_restart_after_acquired") == [
        (date(2027, 10, 6), "rescheduling:2027-10-05")
    ]


def _restart_table(day: date) -> tuple[f.ScheduleLine, ...]:
    """The table a rescheduling on 2025-09-20 put in place: 4 246,66 € over 24 months."""
    return tuple(
        sc.rebuild("L-1", principal_minor=424_666, rate_micro=6_000_000, months=24, first_due=day)
    )


def test_the_days_before_a_restart_read_on_another_table_give_no_date() -> None:
    """LAW-3: the table recorded is the one the rescheduling of 2025-09-20 put in place; from our
    start to it the contract's table was in force, not recorded: whether the forclusion was
    acquired before it cannot be said, so no date, and the note says why — never « no incident »
    (the rescheduling would restart it) nor the acceleration in its place. Unless the contract was
    concluded less than two years before the rescheduling: no instalment fell due before the
    contract, so the forclusion cannot have run its two years by then."""
    facts = replace(
        consumer(events=(_resched(date(2025, 9, 20)),)), schedule=_restart_table(date(2025, 10, 20))
    )
    result = _run(facts, date(2026, 6, 30))
    assert _forclusion(result) is None
    assert _detail(result, "forclusion_start_unread") == [
        (date(2025, 9, 20), "rescheduling:not_recorded")
    ]
    recent = replace(facts, contract_date=date(2023, 9, 20))
    result = _run(recent, date(2026, 6, 30))
    assert _forclusion(result) == (date(2025, 10, 20), date(2027, 10, 20))
    assert _detail(result, "forclusion_start_unread") == []
    older = replace(facts, contract_date=date(2023, 9, 19))
    assert _forclusion(_run(older, date(2026, 6, 30))) is None


def test_a_tape_rescheduling_makes_a_later_recorded_one_the_second() -> None:
    """ENG-4 (R312-35 « […] après le premier aménagement ou rééchelonnement […] »; CA Paris 1er
    déc. 2022): a rescheduling known from the tape restarts nothing, but a later one ops record is
    then not the first: it restarts nothing either (claims less), the notes say so (OQ-113)."""
    tape = _resched(date(2024, 3, 1), source="tape", id="RES-0")
    recorded = _resched(date(2025, 9, 20), id="RES-1")
    facts = replace(
        consumer(events=(tape, recorded)),
        schedule=_restart_table(date(2025, 10, 20)),
        contract_date=date(2023, 9, 20),
    )
    result = _run(facts, date(2026, 6, 30))
    assert _detail(result, "forclusion_second_rescheduling") == [
        (date(2025, 9, 20), "rescheduling:tape")
    ]
    assert _detail(result, "forclusion_tape_fact") == [(date(2024, 3, 1), "rescheduling")]
    assert _detail(result, "forclusion_restart_unread") == []
    alone = replace(facts, events=(recorded,))
    assert _forclusion(_run(alone, date(2026, 6, 30))) == (date(2025, 10, 20), date(2027, 10, 20))


def test_a_tape_measures_decision_is_noted_never_read() -> None:
    """UI-6 (OQ-113): plan or measures known from the tape restart nothing; the card says so."""
    tape = f.Event("MES-0", "surendettement_measures", date(2025, 10, 1), source="tape")
    result = _run(consumer(events=(tape,)), date(2025, 12, 31))
    assert _detail(result, "forclusion_tape_fact") == [
        (date(2025, 10, 1), "surendettement_measures")
    ]


def test_a_returned_payment_s_instalment_is_noted() -> None:
    """UI-6 (OQ-118): example 1, #30 paid on its day by a payment returned on 2026-01-15, after
    the acceleration: read the day before it, the payment was still allocated; it never paid #30,
    which dates the incident (2025-09-05, not #31's 2025-10-05), and the card says so with the
    payment's and the return's dates. A payment returned before the reading day is unpaid there
    anyway (no note), a payment kept: no note."""
    late = consumer(cash=[_pay(1, date(2025, 9, 5), 23_485, returned=date(2026, 1, 15))])
    result = _run(late, date(2026, 3, 10))
    assert _forclusion(result) == (date(2025, 9, 5), date(2027, 9, 5))
    assert _detail(result, "forclusion_returned_payment") == [
        (date(2025, 9, 5), "2025-09-05:2026-01-15")
    ]
    early = consumer(cash=[_pay(1, date(2025, 9, 5), 23_485, returned=date(2025, 9, 25))])
    assert _detail(_run(early, date(2026, 3, 10)), "forclusion_returned_payment") == []
    kept = consumer(cash=[_pay(1, date(2025, 9, 5), 23_485)])
    assert _forclusion(_run(kept, date(2026, 3, 10))) == (date(2025, 10, 5), date(2027, 10, 5))
    assert _detail(_run(kept, date(2026, 3, 10)), "forclusion_returned_payment") == []


def test_a_payment_returned_after_through_paid_its_instalment_until_then() -> None:
    """UI-13 (E6): a return dated after the replay's day is not yet a return: the payment paid #30
    on 2025-10-01, so nothing is unpaid then (#31 not yet due)."""
    later = consumer(
        events=QUIET, cash=[_pay(1, date(2025, 9, 5), 23_485, returned=date(2025, 10, 15))]
    )
    assert _forclusion(_run(later, date(2025, 10, 1))) is None


def test_a_table_due_first_on_its_rescheduling_s_day_gives_no_forclusion_date() -> None:
    """Review round 7 (new:contract-table-replaced-on-its-first-due-date-read-as-put-in-place;
    reverses round 6's reading): a rescheduling dated on the recorded table's first due date
    (2025-10-20). The dates cannot tell whether that table is the one the rescheduling put in
    place or the one it replaced on its first day (a contract's table is in force from the
    contract's date, before its first instalment; `import_schedule` records no agreement): the
    two readings are made, and a forclusion date is given only when both give it. Read as replaced,
    no instalment of the table falls before its replacement, so no incident is dated after the
    rescheduling: no date, whatever the contract's age, and the note names the date conflict
    (`same_day`) — never `forclusion_restart_unread` « not recorded » nor `before_start`."""
    for contract in (date(2023, 9, 20), date(2024, 3, 1)):
        facts = replace(
            consumer(events=(_resched(date(2025, 10, 20)),)),
            schedule=_restart_table(date(2025, 10, 20)),
            contract_date=contract,
        )
        result = _run(facts, date(2026, 6, 30))
        assert _forclusion(result) is None, contract
        assert _detail(result, "forclusion_start_unread") == [
            (date(2025, 10, 20), "rescheduling:same_day")
        ], contract
        assert _detail(result, "forclusion_restart_unread") == [], contract
        assert _detail(result, "forclusion_restart_before_start") == [], contract


def test_a_returned_payment_on_a_table_due_first_on_its_rescheduling_s_day_is_not_noted() -> None:
    """Review round 7: the same table, the contract at most two years old, #1 (188,21 €) paid on
    2025-10-20 and taken back on 2026-01-15, after the acceleration of 2025-12-15. Read as put in
    place by the rescheduling, #1 would be the incident and the returned payment noted on it; read
    as replaced on its first day, nothing is dated: no date, so no note of what moved it."""
    events = (*loan_events(date(2025, 11, 25), date(2025, 12, 15)), _resched(date(2025, 10, 20)))
    facts = replace(
        consumer(events=events, cash=[_pay(1, date(2025, 10, 20), 18_821, date(2026, 1, 15))]),
        schedule=_restart_table(date(2025, 10, 20)),
        contract_date=date(2024, 3, 1),
    )
    result = _run(facts, date(2026, 6, 30))
    assert _forclusion(result) is None
    assert _detail(result, "forclusion_returned_payment") == []
    assert _detail(result, "forclusion_start_unread") == [
        (date(2025, 10, 20), "rescheduling:same_day")
    ]


def test_an_acceleration_ops_recorded_on_the_tape_s_day_is_not_the_tape_s_alone() -> None:
    """Survivor X03 (`any` for `all`): the seller's tape and ops both record the acceleration of
    2025-10-03, not counted (no notice). A rescheduling of 2025-11-03 after it: « que le calcul ne
    retient pas » (`not_counted`), never « connue du seul fichier du cédant » (`tape`), true of the
    tape's alone."""
    day = date(2025, 10, 3)
    taped = f.Event("DT-T", "acceleration", day, source="tape")
    ops = f.Event("DT", "acceleration", day)
    after = _resched(date(2025, 11, 3))
    for accelerations, state in (((taped, ops), "not_counted"), ((taped,), "tape")):
        result = _run(consumer(events=(*accelerations, after)), date(2026, 3, 10))
        assert _detail(result, "forclusion_restart_after_acceleration") == [
            (date(2025, 11, 3), f"rescheduling:2025-10-03:{state}")
        ], state


def test_the_base_incident_is_read_the_day_before_the_acceleration() -> None:
    """UI-13 (E15): example 1, the arrears #30-#33 paid on 2025-12-20, after the acceleration of
    2025-12-10: the incident is read on 2025-12-09 (#30), never at through (#35, 2026-02-05)."""
    facts = consumer(cash=[_pay(1, date(2025, 12, 20), 93_940)])
    assert _forclusion(_run(facts, date(2026, 3, 10))) == (date(2025, 9, 5), date(2027, 9, 5))


def _declared(facts: f.Facts, interest: int) -> f.Facts:
    """The seller's interest unpaid at our start, in the opening."""
    delta = f.Delta("L-1", "accrued_interest", facts.servicing_start, interest)
    return replace(facts, deltas=(*facts.deltas, delta)) if interest else facts


def test_the_seller_s_declared_interest_counts_in_the_arrears() -> None:
    """UI-13 (E16): the opening's declared interest unpaid is the instalments' own: on 2025-09-10
    the arrears (#30 and it) reach #29 (2025-08-05) with its 22,30 €, never #30 alone; and #21
    (2024-12-05) with 234,85 €, the interest of nine instalments (#22 to #29's make 207,68 €, #21's
    30,61 € more), read as one sum until M3b-3's final head: an instalment's, #29's (OQ-121)."""
    base = consumer(events=QUIET)
    for declared, first in ((0, date(2025, 9, 5)), (2_230, date(2025, 8, 5))):
        assert _forclusion(_run(_declared(base, declared), date(2025, 9, 10))) == (
            first,
            first.replace(year=2027),
        )
    for declared, first in ((20_768, date(2025, 1, 5)), (23_485, date(2024, 12, 5))):
        assert _forclusion(_run(_declared(base, declared), date(2025, 9, 10))) == (
            first,
            first.replace(year=first.year + 2),
        )


def test_the_counted_acceleration_s_own_notice_is_noted() -> None:
    """UI-1: another acceleration on the counted acceleration's day, the tape's or one of ours not
    justified, resting on a 60-day notice of the tape, is never the one the note reads: the counted
    one rests on 15 days (a 60-day notice of ours would still run on that day and defeat both:
    M3b-3 review round 5)."""
    long = replace(
        notice(date(2025, 11, 1), sent=date(2025, 11, 1), days=60, id="MED-0"), source="tape"
    )
    for source in ("tape", "ops"):
        other = f.Event(
            "DT-0",
            "acceleration",
            date(2025, 12, 10),
            details={"notice_event_id": "MED-0"},
            source=source,
        )
        ours = loan_events(date(2025, 11, 20), date(2025, 12, 10))
        result = _run(consumer(events=(long, other, *ours)), date(2026, 3, 10))
        assert _detail(result, "notice_delay_not_assessed") == [(date(2025, 12, 10), "15")]


@pytest.mark.parametrize("ids", [("DT-0", "DT-1"), ("DT-1", "DT-0")])
def test_two_accelerations_counted_the_same_day_carry_each_delay(ids: tuple[str, str]) -> None:
    """Two notices left without effect, of 30 and 15 days, an acceleration on each the same day:
    both count, and each delay is said, whatever the ids (the loader's are random)."""
    events = (
        notice(date(2025, 11, 1), sent=date(2025, 11, 1), days=30, id="MED-0"),
        notice(date(2025, 11, 10), sent=date(2025, 11, 10), days=15, id="MED-1"),
        *(
            f.Event(i, "acceleration", date(2025, 12, 10), details={"notice_event_id": n})
            for i, n in zip(ids, ("MED-0", "MED-1"), strict=True)
        ),
    )
    result = _run(consumer(events=events), date(2026, 3, 10))
    assert len(result.charges) == 1
    assert _detail(result, "notice_delay_not_assessed") == [
        (date(2025, 12, 10), "15"),
        (date(2025, 12, 10), "30"),
    ]


def test_a_restart_after_a_tape_acceleration_says_so() -> None:
    """UI-2 (c): a rescheduling after an acceleration known from the tape only restarts nothing by
    default; the note carries the acceleration's date and its source."""
    acc = f.Event("DT", "acceleration", date(2025, 10, 1), source="tape")
    result = _run(consumer(events=(acc, _resched(date(2025, 10, 20)))), date(2026, 3, 10))
    assert _detail(result, "forclusion_restart_after_acceleration") == [
        (date(2025, 10, 20), "rescheduling:2025-10-01:tape")
    ]


def test_no_d312_16_line_when_8_percent_rounds_to_nil() -> None:
    """ENG-6: a base of 5 minor units gives 0 (8 % of 0,05 € rounds to 0,00 €): no line, no posting
    entry without lines, the note says why; a base of 7 gives 0,01 €."""
    events = loan_events(date(2026, 2, 10), date(2026, 3, 1))
    nil = _run(consumer(principal=5, events=events), date(2026, 3, 10))
    assert nil.charges == ()
    assert _detail(nil, "indemnity_rounds_to_nil") == [(date(2026, 3, 1), "5")]
    assert all(e.lines for e in pl.target_entries(nil))
    cent = _run(consumer(principal=7, events=events), date(2026, 3, 10))
    assert [(c.base_minor, c.amount_minor) for c in cent.charges] == [(7, 1)]
    # the posting plan never writes an entry without lines, whatever a charge says
    zero = replace(cent, charges=tuple(replace(c, amount_minor=0) for c in cent.charges))
    assert [e.kind for e in pl.target_entries(zero) if not e.lines] == []
    assert "charge" in [e.kind for e in pl.target_entries(cent)]


# -- the payment's own date (ENG-2, ENG-3) ------------------------------------------------------


def _bank(i: int, booking: date, amount: int, value: date | None = None) -> f.CashEvent:
    """A bank payment as the loader gives it: dated at the earlier of its two dates (brief B4)."""
    return f.CashEvent(
        f"VIR-{i:03d}", f.payment_day(booking, value), amount, booking=booking, value=value
    )


def _oracle_two_dates(
    dues: list[tuple[date, int]],
    payments: list[tuple[str, date, date, int]],
    start: date,
    day: date,
) -> date | None:
    """Brute force with both bank dates: each payment is allocated in the replay's order (its
    earlier date, never before our start, then its id), paying what is due then, no more; it pays
    an instalment, for the forclusion, from the day it is credited (its booking date: Cass. 1re
    civ. 23 juin 1993); imputed on the oldest instalments."""
    allocated = 0
    credited: list[tuple[date, int]] = []
    for _id, value_day, booking, amount in sorted(
        payments, key=lambda p: (max(min(p[1], p[2]), start), p[0])
    ):
        alloc_day = max(min(value_day, booking), start)
        due_then = sum(a for d, a in dues if d <= alloc_day)
        got = min(amount, max(due_then - allocated, 0))
        allocated += got
        credited.append((booking, got))
    paid = sum(got for booking, got in credited if booking <= day)
    cumulative = 0
    for d, a in sorted(dues):  # a list: two instalments of one day are both counted
        if d > day:
            break
        cumulative += a
        if cumulative > paid:
            return d
    return None


@settings(max_examples=80, deadline=None)
@given(
    payments=st.lists(
        st.tuples(
            st.integers(min_value=0, max_value=300),
            st.integers(min_value=1, max_value=60_000),
            st.integers(min_value=0, max_value=12),
        ),
        max_size=8,
    ),
    acc_at=st.integers(min_value=20, max_value=320),
)
@example(payments=[(16, 1, 0), (16, 1, 0), (20, 23_483, 1)], acc_at=20)
def test_the_incident_reads_a_payment_from_its_booking_date(
    payments: list[tuple[int, int, int]], acc_at: int
) -> None:
    """ENG-2: as the oldest-first property, each bank payment value-dated up to twelve days before
    its booking, and the seller's acceleration (known from the tape) on a drawn day: the incident
    is read the day before it. The figures read a payment at the earlier date (brief B4), the
    forclusion pays an instalment with it only from its booking (oracle lists keep duplicates); the
    start is the earlier of the incident and the acceleration."""
    start = date(2025, 8, 20)
    acc = start + timedelta(days=acc_at)
    through = date(2026, 7, 31)
    cash = [
        _bank(i, start + timedelta(days=d), a, start + timedelta(days=d - lag))
        for i, (d, a, lag) in enumerate(payments)
    ]
    facts = consumer(
        events=(f.Event("DT", "acceleration", acc, source="tape"),),
        cash=cash,
        claimed=("contractual_interest",),
    )
    got = _forclusion(_run(facts, through))
    day = acc - timedelta(days=1)
    dues = [
        (x.due_date, x.capital_minor + x.interest_minor) for x in LINES if start < x.due_date <= day
    ]
    incident = _oracle_two_dates(
        dues,
        [(c.id, c.value or c.date, c.booking or c.date, c.amount_minor) for c in cash],
        start,
        day,
    )
    assert got is not None
    assert got[0] == min(d for d in (incident, acc) if d is not None)


class _Unpaid:
    """What each instalment leaves unpaid, by brute force, in one reading: by component (the capital
    owed on the last instalments' capital, the interest on their interest, a late or legal one on
    none) or as one sum (on the last instalments, each whole). What they do not carry is before
    them all; a payment pays the oldest first, the interest of an instalment before its capital."""

    def __init__(self, one_sum: bool) -> None:
        self.one_sum, self.before = one_sum, 0
        self.rows: list[
            tuple[date, list[int], list[int]]
        ] = []  # carried, unpaid: capital, interest

    def due(self, day: date, capital: int, interest: int, *, unpaid: bool) -> None:
        self.rows.append((day, [capital, interest], [capital, interest] if unpaid else [0, 0]))

    def add(self, capital: int, interest: int, late: int) -> None:
        pools: list[tuple[int, tuple[int, ...]]] = [(capital, (0,)), (interest, (1,))]
        if self.one_sum:
            pools = [(capital + interest + late, (0, 1))]
        for total, parts in pools:
            left = total
            for _day, most, unpaid in reversed(self.rows):
                for k in parts:
                    more = min(most[k] - unpaid[k], left)
                    unpaid[k] += more
                    left -= more
            self.before += left

    def pay(self, amount: int) -> None:
        paid = min(self.before, amount)
        self.before, amount = self.before - paid, amount - paid
        for _day, _most, unpaid in self.rows:
            for k in (1, 0):
                paid = min(unpaid[k], amount)
                unpaid[k], amount = unpaid[k] - paid, amount - paid

    def first(self) -> date | None:
        if self.before and self.rows:
            return self.rows[0][0]
        return next((day for day, _most, unpaid in self.rows if any(unpaid)), None)


def _two_readings(facts: f.Facts, result: Replay, end: date) -> date | None:
    """The first instalment unpaid at the end of `end`, by brute force: what our opening owes is
    spread twice on the instalments due by our start (`_Unpaid`), then day by day the instalment due
    is added, the sums a correction books, and each payment pays the oldest; last, the sums booked
    once nothing is read any more: the earlier of the two. The interest of an instalment due from
    our start on is unpaid only when the client claims it: the run books it, our opening never holds
    it."""
    start = facts.servicing_start
    claimed = "contractual_interest" in facts.claim_policies[0].claimed
    booked: dict[date, dict[str, int]] = {}
    for d in facts.deltas:
        if d.date <= result.through:
            of = booked.setdefault(d.date if d.date <= max(end, start) else date.max, {})
            of[d.component] = of.get(d.component, 0) + d.amount_minor
    found = []
    for one_sum in (False, True):
        unpaid, late = _Unpaid(one_sum), 0
        table = [x for x in facts.schedule if x.due_date <= end]
        for x in table:
            if x.due_date <= start:
                own = x.interest_minor if x.due_date < start or claimed else 0
                unpaid.due(x.due_date, x.capital_minor, own, unpaid=False)
                rest = x.crd_after_minor
        booked[start]["principal"] -= rest if not one_sum else 0
        for day in sorted(
            {x.due_date for x in table} | set(booked) | {r.date for r in result.cash}
        ):
            if end < day < date.max:
                continue
            for x in table:
                if x.due_date == day and day > start:
                    own = x.interest_minor if claimed else 0
                    unpaid.due(day, x.capital_minor, own, unpaid=True)
                elif x.due_date == day == start and claimed:
                    unpaid.add(0, x.interest_minor, 0)
            of = booked.get(day, {})
            interest = of.get("accrued_interest", 0) + of.get("contractual_interest", 0)
            others = of.get("late_interest", 0) + of.get("legal_interest", 0)
            unpaid.add(of.get("principal", 0), interest, others)
            late += others
            for r in result.cash:
                if r.date == day:
                    lines = {x.component: x.amount_minor for x in r.lines}
                    on_late = lines.pop("late_interest", 0) + lines.pop("legal_interest", 0)
                    # what our opening owed or a correction added first, before what ran since
                    ours = min(on_late, late) if one_sum else 0
                    late -= ours
                    unpaid.pay(sum(lines.values()) + ours)
        found.append(unpaid.first())
    return min((d for d in found if d), default=None)


@pytest.mark.parametrize("kind", ["consumer", "professional"])
@settings(max_examples=60, deadline=None)
@given(
    behind=st.integers(0, 29),
    less=st.integers(0, 30_000),
    months=st.integers(0, 6),
    more=st.integers(-1, 1),
    late=st.sampled_from([0, 0, 1, 1_200, 23_485, 92_536, 400_000]),
    payments=st.lists(st.tuples(st.integers(0, 200), st.integers(1, 200_000)), max_size=8),
    through=st.integers(1, 210),
    on_due=st.booleans(),
    claimed=st.booleans(),
    fixes=st.lists(
        st.tuples(
            st.integers(1, 210),
            st.sampled_from(["principal", "accrued_interest", "late_interest", "legal_interest"]),
            st.sampled_from([1, 1_200, 2_123, 6_847, 50_000, 200_000]),
        ),
        max_size=2,
    ),
    accelerated=st.none() | st.integers(1, 210),
)
@example(14, 0, 1, 0, 0, [], 200, False, True, [], None)
@example(0, 0, 1, 1, 0, [], 10, False, True, [], None)
@example(0, 0, 0, 0, 1_200, [(16, 23_485)], 30, False, True, [], None)
@example(1, 0, 1, 0, 0, [], 30, True, False, [], None)
@example(0, 0, 0, 0, 0, [(61, 7_000)], 70, False, True, [(61, "accrued_interest", 6_847)], None)
@example(0, 0, 0, 0, 0, [(16, 92_535)], 90, False, True, [(60, "principal", 50_000)], 41)
@example(0, 0, 0, 0, 0, [], 90, False, True, [(60, "late_interest", 1_200)], 1)
def test_the_start_is_the_earlier_of_the_two_readings_of_our_opening(  # noqa: PLR0913, PLR0917
    kind: str,
    behind: int,
    less: int,
    months: int,
    more: int,
    late: int,
    payments: list[tuple[int, int]],
    through: int,
    on_due: bool,
    claimed: bool,
    fixes: list[tuple[int, str, int]],
    accelerated: int | None,
) -> None:
    """The first unpaid instalment, written once for the consumers' forclusion and the professional
    prescription: what our opening owes, or a correction adds since, read by component and as one
    sum, what is paid since on the oldest instalments, the earlier date (it claims less: OQ-121,
    founder question 37); never later than what the opening shows by component when nothing is paid
    since. Our start on an instalment's due date too, the client claiming the contract's interest or
    not, the loan accelerated or not."""
    due_on = date(2025, 8, 5 if kind == "consumer" else 10)
    start = due_on if on_due else date(2025, 8, 20)
    made, pack = (consumer, PRE) if kind == "consumer" else (pro, PRO)
    events = []
    if accelerated is not None:
        day = start + timedelta(days=accelerated)
        events = [f.Event("DT", "acceleration", day, source="tape")]
    claims = ("contractual_interest", "late_interest", "legal_interest") if claimed else ()
    base = made(start=start, events=events, claimed=claims)
    [loan] = base.items
    due = [x for x in base.schedule if x.due_date <= start]
    short = max(sum(x.capital_minor for x in due[len(due) - behind :]) - less, 0)
    shown = [x for x in due if x.due_date < start]
    interest = max(sum(x.interest_minor for x in shown[len(shown) - months :]) + more, 0)
    owed = {
        "principal": due[-1].crd_after_minor + short,
        "accrued_interest": interest,
        "late_interest": late,
    }
    facts = replace(
        base,
        deltas=(
            *(f.Delta(loan.id, c, start, x) for c, x in owed.items() if x),
            *(f.Delta(loan.id, c, start + timedelta(days=d), x, "adjustment") for d, c, x in fixes),
        ),
        cash=tuple(_pay(i, start + timedelta(days=d), x) for i, (d, x) in enumerate(payments)),
    )
    end = start + timedelta(days=through)
    result = _run(facts, end, pack)
    before = [e.date - timedelta(days=1) for e in events if e.date <= end]
    first = _two_readings(facts, result, min([end, *before]))
    starts = [d for d in (first, *(e.date for e in events if e.date <= end)) if d]
    assert [x.start for x in result.limitation] == ([min(starts)] if starts else [])
    if not payments and short:
        shown_by = next(x.due_date for x in due if x.crd_after_minor < owed["principal"])
        assert first is not None
        assert first <= shown_by


def _booked(facts: f.Facts, day: date, **sums: int) -> f.Facts:
    """The file, a correction of that day adding these sums to the loan."""
    [loan] = facts.items
    more = tuple(f.Delta(loan.id, c, day, x, "adjustment") for c, x in sums.items())
    return replace(facts, deltas=(*facts.deltas, *more))


def _starts(result: Replay) -> list[date]:
    return [x.start for x in result.limitation]


def test_an_interest_our_opening_owes_is_never_of_an_instalment_due_that_day() -> None:
    """Our start is the day #15 falls due, 2024-06-05: the run books its interest, 36,63 €, or none
    when the client does not claim it or an admissibility came before, and our opening holds none of
    it. The 36,00 € of the seller's interest it owes are #14's (2024-05-05, 37,62 €), one cent more
    than 37,62 € #13's, whichever it is: read on #15 where the run books nothing, they gave a start
    a month too late, « ayant expiré le 05/06/2026 » said of a restart
    (new:opening-interest-read-on-an-instalment-whose-interest-is-not-booked). So has the
    professional prescription, our start on #38's day."""
    start, day = date(2024, 6, 5), date(2024, 8, 31)
    admissible = (f.Event("ADM", "surendettement_admissible", date(2024, 5, 20)),)
    whole = LINES[14].crd_after_minor + LINES[14].capital_minor
    for claimed, events in (
        (("contractual_interest",), ()),
        ((), ()),
        (("contractual_interest",), admissible),
    ):
        base = consumer(start=start, principal=whole, events=events, claimed=claimed)
        for interest, first in ((3_600, 5), (3_762, 5), (3_763, 4)):
            facts = _declared(base, interest)
            assert _forclusion(_run(facts, day)) == (date(2024, first, 5), date(2026, first, 5))
            # a correction of the next day is read as our opening's, beside #15 unpaid
            since = _booked(base, date(2024, 6, 6), accrued_interest=interest)
            assert _starts(_run(since, day)) == [date(2024, first, 5)]
        for on in (date(2026, 5, 20), date(2026, 6, 20)):
            again = replace(facts, events=(*events, _resched(on)), deltas=base.deltas)
            result = _run(_declared(again, 3_600), date(2026, 9, 30))
            assert _detail(result, "forclusion_restart_after_acquired") == [
                (on, "rescheduling:2026-05-05")
            ]
            assert _forclusion(result) == (date(2024, 5, 5), date(2026, 5, 5))
    start, day = date(2025, 8, 10), date(2025, 9, 5)
    for claims in (("contractual_interest",), ()):
        base = pro(start=start, principal=1_956_047 + 85_390, events=QUIET, claimed=claims)
        for interest, first in ((7_000, 7), (7_443, 7), (7_444, 6)):  # #37's 74,43 €
            opened = replace(
                base, deltas=(*base.deltas, f.Delta("P-1", "accrued_interest", start, interest))
            )
            assert _starts(_run(opened, day, PRO)) == [date(2025, first, 10)], claims


#: #30 to #33 (2025-09-05 to 2025-12-05), each paid whole on its day.
ON_TIME = tuple(_pay(n, LINES[n - 1].due_date, 23_485) for n in range(30, 34))


@pytest.mark.parametrize("paid", [True, False])
@pytest.mark.parametrize(
    ("sums", "first", "unpaid"),
    [
        # 500,00 € of capital: #33's 216,84 €, #32's 215,76 € and #31's; with #30 to #33 unpaid,
        # #29's 212,55 €, #28's 211,50 € and #27's
        ({"principal": 50_000}, date(2025, 10, 5), date(2025, 6, 5)),
        ({"accrued_interest": 1_801}, date(2025, 12, 5), date(2025, 8, 5)),  # #33's interest
        ({"accrued_interest": 1_802}, date(2025, 11, 5), date(2025, 8, 5)),
        # beside the 78,50 € of the contract's #30 to #33 owe unpaid: #29's 22,30 € and one cent
        ({"contractual_interest": 2_230}, date(2025, 11, 5), date(2025, 8, 5)),
        ({"contractual_interest": 2_231}, date(2025, 11, 5), date(2025, 7, 5)),
        ({"late_interest": 1_200}, date(2025, 12, 5), date(2025, 8, 5)),
        ({"legal_interest": 23_486}, date(2025, 11, 5), date(2025, 7, 5)),
        ({"procedure_cost": 5_000}, date(2025, 12, 10), date(2025, 9, 5)),
    ],
)
def test_a_sum_booked_after_the_acceleration_is_read_on_the_last_day_read(
    sums: dict[str, int], first: date, unpaid: date, paid: bool
) -> None:
    """new:a-sum-booked-after-the-acceleration-is-not-read-for-the-forclusion: accelerated on
    2025-12-10, a sum booked from that day on is read as the same sum booked the day before, never
    left out, which kept the acceleration's date, or a later instalment's; so is one booked once our
    servicing ended, the file was judged or the table replaced."""
    acceleration = f.Event("DT", "acceleration", date(2025, 12, 10), source="tape")
    cash, start = (ON_TIME, first) if paid else ((), unpaid)
    facts, through = consumer(events=(acceleration,), cash=cash), date(2026, 3, 10)
    for day in (date(2025, 12, 9), date(2025, 12, 10), date(2025, 12, 15), through):
        assert _starts(_run(_booked(facts, day, **sums), through)) == [start], day
    # not booked yet; or taken back since
    before = date(2025, 12, 10) if paid else date(2025, 9, 5)
    late = _booked(facts, date(2025, 12, 15), **sums)
    assert _starts(_run(late, date(2025, 12, 14))) == [before]
    back = {c: -x for c, x in sums.items()}
    assert _starts(_run(_booked(late, date(2025, 12, 20), **back), through)) == [before]
    if "procedure_cost" in sums:
        return
    later = f.Event("DT", "acceleration", date(2026, 1, 20), source="tape")
    for ended in (
        replace(facts, events=(later,), servicing_end=date(2025, 12, 10)),
        replace(facts, events=(later, f.Event("J", "judgment", date(2025, 12, 10)))),
        replace(facts, events=(later, _resched(date(2025, 12, 10)))),
    ):
        assert _starts(_run(_booked(ended, date(2026, 1, 25), **sums), through)) == [start]


def test_a_sum_booked_late_is_read_after_one_of_the_last_day_read() -> None:
    """10,00 € of interest booked on 2025-12-09, the last day read, are of #33's 18,01 €; 27,10 €
    booked after the acceleration, what is left of them and #32's 19,09 €, one cent more #31's."""
    acceleration = f.Event("DT", "acceleration", date(2025, 12, 10), source="tape")
    facts = consumer(events=(acceleration,), cash=ON_TIME)
    facts = _booked(facts, date(2025, 12, 9), accrued_interest=1_000)
    for late, first in ((801, 12), (802, 11), (2_710, 11), (2_711, 10)):
        given = _booked(facts, date(2025, 12, 15), accrued_interest=late)
        assert _starts(_run(given, date(2026, 3, 10))) == [date(2025, first, 5)], late
    # #30 to #33 unpaid, 10,00 € of the seller's interest credited by our opening: what is booked
    # late takes the credit first
    credited = consumer(events=(acceleration,))
    credited = _booked(credited, credited.servicing_start, accrued_interest=-1_000)
    for late, first in ((500, 9), (1_000, 9), (1_001, 8)):
        given = _booked(credited, date(2025, 12, 15), accrued_interest=late)
        assert _starts(_run(given, date(2026, 3, 10))) == [date(2025, first, 5)], late
    # 50,00 € of the contract's, taken off #30's, #31's and 8,60 € of #32's since: their place
    credited = consumer(events=(acceleration,))
    credited = _booked(credited, credited.servicing_start, contractual_interest=-5_000)
    for late, first in ((5_000, 9), (5_001, 8)):
        given = _booked(credited, date(2025, 12, 15), contractual_interest=late)
        assert _starts(_run(given, date(2026, 3, 10))) == [date(2025, first, 5)], late


def test_a_sum_booked_since_the_table_was_replaced_may_show_the_forclusion_acquired() -> None:
    """Rescheduled on 2026-03-20, its table not imported, #13 of 2024-04-05 the first unpaid: not
    acquired by then. 195,27 € of capital booked on 2026-04-01, read on 2026-03-19, are #12's, of
    2024-03-05: two years ran out before the rescheduling, which restarts nothing. Booked on
    2026-03-10 and paid that day, they were owed at the end of no day."""
    base = consumer(
        start=date(2024, 3, 20),
        principal=LINES[11].crd_after_minor,
        events=(_resched(date(2026, 3, 20)),),
    )
    base, through = _rebuilt(base), date(2026, 6, 30)
    unread = [(date(2026, 3, 20), "rescheduling:not_recorded:kept")]
    assert _detail(_run(base, through), "forclusion_restart_unread") == unread
    assert _starts(_run(base, through)) == [date(2024, 4, 5)]
    for amount, first in ((19_527, date(2024, 3, 5)), (19_528, date(2024, 2, 5))):
        result = _run(_booked(base, date(2026, 4, 1), principal=amount), through)
        assert _starts(result) == [first]
        assert _detail(result, "forclusion_restart_after_acquired") == [
            (date(2026, 3, 20), f"rescheduling:{first.replace(year=2026)}")
        ]
    paid = replace(base, cash=(_pay(1, date(2026, 3, 10), 19_527),))
    result = _run(_booked(paid, date(2026, 3, 10), principal=19_527), through)
    assert _detail(result, "forclusion_restart_unread") == unread
    assert _starts(result) == [date(2024, 4, 5)]


def test_a_forclusion_restarted_before_our_start_never_starts_before_its_table() -> None:
    """Rescheduled on 2025-07-01, that agreement's table due from 2025-07-20: whatever our opening
    owes, one cent beyond what the table carries by our start too, the first incident after the
    agreement is one of its instalments, its first at the earliest (R312-35) — where the
    professional prescription, which the agreement restarts nothing of, has no date (OQ-121)."""
    dues = (date(2025, 7, 20), date(2025, 8, 18), date(2025, 9, 18))
    left = (403_666, 382_666, 0)
    table = tuple(
        f.ScheduleLine("L-1", n + 1, day, (21_000, 21_000, 382_666)[n], 2_000, left[n])
        for n, day in enumerate(dues)
    )
    base = replace(
        consumer(events=(_resched(date(2025, 7, 1)),)),
        schedule=table,
        contract_date=date(2024, 3, 1),
    )
    day, second = date(2025, 9, 1), _pay(1, date(2025, 8, 25), 21_000)
    for owed, first, after in (
        (382_666, None, None),
        (382_667, dues[1], None),
        (403_666, dues[1], None),
        (403_667, dues[0], dues[1]),
        (424_666, dues[0], dues[1]),
        (424_667, dues[0], dues[0]),  # one cent of the table before's, or of its first
        (450_000, dues[0], dues[0]),
    ):
        facts = replace(base, deltas=(replace(base.deltas[0], amount_minor=owed),))
        assert _starts(_run(facts, day)) == ([first] if first else []), owed
        paid = _starts(_run(replace(facts, cash=(second,)), day))
        assert paid == ([after] if after else []), owed
        # booked the day after our start, as our opening's
        since = _booked(base, date(2025, 8, 21), principal=owed - 424_666)
        if owed >= 424_666:
            assert _starts(_run(since, day)) == [first], owed


@pytest.mark.parametrize("kind", ["consumer", "professional"])
def test_a_correction_and_a_payment_of_one_day_are_read_in_that_order(kind: str) -> None:
    """new:correction-and-payment-of-one-day-misread: a payment that paid a correction came after
    it. 12,00 € of late interest booked on 2025-10-20 and paid that day leave nothing unpaid, as
    paid the next day. An interest a cent above #31's (#40's) own, booked and paid that day, the
    payment taken back by the bank on 2025-10-27, is of the instalment before too, as when never
    paid."""
    table = LINES[29:31] if kind == "consumer" else pro().schedule[38:40]
    base, pack = (consumer(events=QUIET), PRE) if kind == "consumer" else (pro(events=QUIET), PRO)
    [loan] = base.items
    on_time = [_pay(x.seq, x.due_date, x.capital_minor + x.interest_minor) for x in table]
    base = replace(base, cash=tuple(on_time))
    booked, read = date(2025, 10, 20), date(2025, 11, 1)
    late = _booked(base, booked, late_interest=1_200)
    assert _starts(_run(late, read, pack)) == [table[1].due_date]
    for day in (booked, date(2025, 10, 21)):
        paid = replace(late, cash=(*late.cash, _pay(99, day, 1_200)))
        assert _starts(_run(paid, read, pack)) == [], day
    # paid in part and taken back by the bank that very day, 10,00 € of that interest credited by
    # our opening: 20,00 € of the 30,00 € booked are owed, all of the last instalment's
    credited = _booked(base, base.servicing_start, accrued_interest=-1_000)
    credited = _booked(credited, booked, accrued_interest=3_000)
    gone = _pay(99, booked, 2_000, returned=booked)
    result = _run(replace(credited, cash=(*credited.cash, gone)), read, pack)
    assert _starts(result) == [table[1].due_date]
    # taken back by a reversal the same day, whichever comes first in the file
    back = f.Delta(loan.id, "late_interest", booked, -1_200, "adjustment")
    for deltas in ((*late.deltas, back), (*base.deltas, back, *late.deltas[len(base.deltas) :])):
        assert _starts(_run(replace(late, deltas=deltas), read, pack)) == []
    interest = table[1].interest_minor + 1
    more = _booked(base, booked, accrued_interest=interest)
    assert _starts(_run(more, read, pack)) == [table[0].due_date]
    for day in (booked, date(2025, 10, 21)):
        gone = _pay(99, day, interest, returned=date(2025, 10, 27))
        assert _starts(_run(replace(more, cash=(*more.cash, gone)), read, pack)) == [
            table[0].due_date
        ], day


def _estimate(cash: list[f.CashEvent], acc: date) -> f.Facts:
    """pack-forclusion-opening-estimate's facts (#28, #29 unpaid at our start) and a tape
    acceleration before our start."""
    facts = consumer(
        principal=467_071,
        events=(f.Event("DT", "acceleration", acc, source="tape"),),
        cash=cash,
        claimed=("contractual_interest",),
    )
    return facts


@settings(max_examples=60, deadline=None)
@given(
    payments=st.lists(
        st.tuples(
            st.integers(min_value=-25, max_value=40),
            st.integers(min_value=1, max_value=60_000),
            st.booleans(),
        ),
        max_size=6,
    ),
    acc_offset=st.integers(min_value=1, max_value=15),
)
@example(payments=[(0, 46_970, True)], acc_offset=10)
@example(payments=[(-5, 46_970, False)], acc_offset=10)
def test_a_day_before_our_start_reads_the_payments_made_by_then_only(
    payments: list[tuple[int, int, bool]], acc_offset: int
) -> None:
    """ENG-3 (brief B2: a pre-start payment is read at its own date, never as paid on our start):
    the seller's acceleration before our start reads the incident on the day before it; a payment
    made after that day (on our start or before it, to us or to the client) never changes the
    start, one made by then may. The start equals the start without the later payments."""
    start = date(2025, 8, 20)
    acc = start - timedelta(days=acc_offset)
    cash = [
        (
            _bank(i, start + timedelta(days=d), a)
            if bank
            else f.CashEvent(f"DP-{i:03d}", start + timedelta(days=d), a, kind="direct_payment")
        )
        for i, (d, a, bank) in enumerate(payments)
    ]
    day = acc - timedelta(days=1)
    through = date(2025, 12, 31)
    got = _forclusion(_run(_estimate(cash, acc), through))
    kept = [c for c in cash if (c.booking or c.date) <= day]
    want = _forclusion(_run(_estimate(kept, acc), through))
    assert got == want
    assert got is not None and got[0] <= acc


def test_a_payment_made_before_the_reading_day_counts() -> None:
    """ENG-3's control: a direct payment of 469,70 € made to the client on 2025-08-05, before the
    tape acceleration of 2025-08-10, paid #28 and #29 by the reading day: nothing unpaid then, the
    start is the acceleration."""
    paid = [f.CashEvent("DP-1", date(2025, 8, 5), 46_970, kind="direct_payment")]
    assert _forclusion(_run(_estimate(paid, date(2025, 8, 10)), date(2025, 12, 31))) == (
        date(2025, 8, 10),
        date(2027, 8, 10),
    )
    later = [f.CashEvent("DP-1", date(2025, 8, 15), 46_970, kind="direct_payment")]
    assert _forclusion(_run(_estimate(later, date(2025, 8, 10)), date(2025, 12, 31))) == (
        date(2025, 7, 5),
        date(2027, 7, 5),
    )


def test_a_table_replaced_before_a_restart_cannot_say_it_was_not_acquired() -> None:
    """LAW-3 (mutant: the replaced days read as « no incident »): the first rescheduling's table
    (2025-09-20, read: the contract of 2023-09-20 is less than two years old then) is replaced by a
    second rescheduling on 2026-01-10, whose table is not recorded; measures on 2026-03-01 would
    restart the forclusion unless it was acquired before them, which the days from 2026-01-10 cannot
    say: no date, never the first rescheduling's start kept as if nothing ran."""
    events = (
        _resched(date(2025, 9, 20), id="RES-1"),
        _resched(date(2026, 1, 10), id="RES-2"),
        f.Event("MES", "surendettement_measures", date(2026, 3, 1)),
    )
    facts = replace(
        consumer(events=events),
        schedule=_restart_table(date(2025, 10, 20)),
        contract_date=date(2023, 9, 20),
    )
    result = _run(facts, date(2026, 6, 30))
    assert _forclusion(result) is None
    assert _detail(result, "forclusion_start_unread") == [
        (date(2026, 3, 1), "surendettement_measures:replaced")
    ]


def test_a_start_that_cannot_be_read_is_never_the_acceleration() -> None:
    """LAW-3 (mutant: the base start falls back to the acceleration): the table recorded is the one
    a rescheduling put in place after the acceleration (no restart); the incident before the
    acceleration is on the contract's table, not recorded: no date, never 2025-12-10 + two years."""
    facts = replace(
        consumer(
            events=(
                *loan_events(date(2025, 11, 20), date(2025, 12, 10)),
                _resched(date(2026, 1, 15)),
            )
        ),
        schedule=_restart_table(date(2026, 2, 15)),
    )
    result = _run(facts, date(2026, 6, 30))
    assert _forclusion(result) is None
    assert _detail(result, "forclusion_start_unread") == [
        (date(2026, 1, 15), "rescheduling:not_recorded")
    ]
    [(day, detail)] = _detail(result, "forclusion_restart_after_acceleration")
    assert day == date(2026, 1, 15) and detail.startswith("rescheduling:2025-12-10:")


def test_payments_before_our_start_are_allocated_in_the_order_of_their_dates() -> None:
    """ENG-3 (mutant: allocated on our start in the order of their ids): two direct payments of
    469,70 € each made to the client before our start, DP-2 on 2025-08-05 (before the tape
    acceleration of 2025-08-10), DP-1 on 2025-08-15 (after it). Only #28 and #29 (424,06 €) are due
    on our start: the earlier payment takes them, so on the reading day (2025-08-09) they were paid
    and the start is the acceleration — never #28, as if the later payment had taken them."""
    cash = [
        f.CashEvent("DP-1", date(2025, 8, 15), 46_970, kind="direct_payment"),
        f.CashEvent("DP-2", date(2025, 8, 5), 46_970, kind="direct_payment"),
    ]
    assert _forclusion(_run(_estimate(cash, date(2025, 8, 10)), date(2025, 12, 31))) == (
        date(2025, 8, 10),
        date(2027, 8, 10),
    )


def test_a_restart_s_table_replaced_before_any_incident_is_read_says_so() -> None:
    """UI-5 (mutant: a reading cut by the table's replacement read as « no incident »): the first
    rescheduling's table (2025-09-20, read: the contract of 2023-09-20) paid on each due date until
    a second rescheduling replaced it on 2026-01-10 (its table not recorded): the first
    unregularised incident after the first cannot be read past it, and the days before it are on
    the contract's table, not recorded: no date, the note says why."""
    paid = [_pay(i, date(2025, 10 + i, 20), 18_821) for i in range(3)]
    facts = replace(
        consumer(
            events=(
                _resched(date(2025, 9, 20), id="RES-1"),
                _resched(date(2026, 1, 10), id="RES-2"),
            ),
            cash=paid,
        ),
        schedule=_restart_table(date(2025, 10, 20)),
        contract_date=date(2023, 9, 20),
    )
    result = _run(facts, date(2026, 6, 30))
    assert _forclusion(result) is None
    assert _detail(result, "forclusion_restart_unread") == [
        (date(2025, 9, 20), "rescheduling:replaced:none")
    ]


# -- review round 2 --------------------------------------------------------------------------------


def test_a_restart_while_a_court_claim_s_instance_may_run_keeps_the_earlier_start() -> None:
    """LAW-2 (C. civ. 2242 « L'interruption résultant de la demande en justice produit ses effets
    jusqu'à l'extinction de l'instance. », 2243 « L'interruption est non avenue si le demandeur se
    désiste de sa demande ou laisse périmer l'instance, ou si sa demande est définitivement
    rejetée. »): nothing paid from our start, the incident #30 (2025-09-05), its uninterrupted last
    day 2027-09-05; a court claim recorded on 2026-01-15, its instance's end not recorded. A
    rescheduling after that last day — on 2027-09-06, on 2028-01-15 (the claim's two years) or on
    2028-01-16 — comes when our records cannot say whether the forclusion was acquired (the instance
    may run, or have ended, or the interruption be void): never « acquired », the earlier start kept
    (founder question 17 a), the note names the claim. One on the last day itself comes while it
    runs, claim or not (the rescheduling's table not recorded: kept, its own note)."""
    claim = f.Event("CC", "court_claim_filed", date(2026, 1, 15))
    for day in (date(2027, 9, 6), date(2028, 1, 15), date(2028, 1, 16)):
        result = _run(consumer(events=(claim, _resched(day))), date(2028, 3, 1))
        assert _detail(result, "forclusion_restart_after_acquired") == []
        assert _detail(result, "forclusion_restart_unread") == []
        assert _detail(result, "forclusion_restart_during_instance") == [
            (day, "rescheduling:2027-09-05:2026-01-15")
        ]
        [line] = result.limitation
        assert (line.start, line.date, line.uninterrupted) == (
            date(2025, 9, 5),
            date(2028, 1, 15),
            date(2027, 9, 5),
        )
    on_last = _run(consumer(events=(claim, _resched(date(2027, 9, 5)))), date(2028, 3, 1))
    assert _detail(on_last, "forclusion_restart_during_instance") == []
    assert _detail(on_last, "forclusion_restart_unread") == [
        (date(2027, 9, 5), "rescheduling:not_recorded:kept")
    ]


def test_a_court_claim_on_the_incident_s_day_interrupts_and_a_tape_one_never_does() -> None:
    """LAW-2 with the reviewer's survivors V7 (a claim on the start day ignored) and V8 (a tape
    claim counted): a claim filed on #30's own due date interrupts the forclusion running from it
    (C. civ. 2241); one the seller's tape reports proves nothing (brief B8): the forclusion was
    acquired on 2027-09-05, before the rescheduling of the next day."""
    restart = _resched(date(2027, 9, 6))
    on_start = f.Event("CC", "court_claim_filed", date(2025, 9, 5))
    result = _run(consumer(events=(on_start, restart)), date(2028, 3, 1))
    assert _detail(result, "forclusion_restart_during_instance") == [
        (date(2027, 9, 6), "rescheduling:2027-09-05:2025-09-05")
    ]
    taped = f.Event("CC", "court_claim_filed", date(2026, 1, 15), source="tape")
    result = _run(consumer(events=(taped, restart)), date(2028, 3, 1))
    assert _detail(result, "forclusion_restart_during_instance") == []
    assert _detail(result, "forclusion_restart_after_acquired") == [
        (date(2027, 9, 6), "rescheduling:2027-09-05")
    ]
    [line] = result.limitation
    assert (line.date, line.uninterrupted) == (date(2027, 9, 5), date(2027, 9, 5))


def test_a_claim_after_the_last_day_interrupts_nothing() -> None:
    """A court claim filed after the forclusion's last day finds nothing to interrupt (C. civ. 2241
    interrupts a running delay): acquired on 2027-09-05, the rescheduling of 2027-10-05 restarts
    nothing."""
    late = f.Event("CC", "court_claim_filed", date(2027, 10, 1))
    result = _run(consumer(events=(late, _resched(date(2027, 10, 5)))), date(2028, 3, 1))
    assert _detail(result, "forclusion_restart_after_acquired") == [
        (date(2027, 10, 5), "rescheduling:2027-09-05")
    ]
    assert _detail(result, "forclusion_restart_during_instance") == []


def test_each_returned_payment_is_noted_on_the_instalment_it_paid() -> None:
    """new:returned-payment-note-misattributed: example 1, VIR-1 (2025-09-05) and VIR-2
    (2025-10-05), 234,85 € each, both returned in January 2026, after the acceleration. Imputed on
    the oldest instalments, VIR-1 paid #30 (2025-09-05) and VIR-2 #31 (2025-10-05): each note is
    dated at its own instalment, never both at the incident."""
    cash = [
        _pay(1, date(2025, 9, 5), 23_485, returned=date(2026, 1, 15)),
        _pay(2, date(2025, 10, 5), 23_485, returned=date(2026, 1, 16)),
    ]
    result = _run(consumer(cash=cash), date(2026, 3, 10))
    assert _forclusion(result) == (date(2025, 9, 5), date(2027, 9, 5))
    assert _detail(result, "forclusion_returned_payment") == [
        (date(2025, 9, 5), "2025-09-05:2026-01-15"),
        (date(2025, 10, 5), "2025-10-05:2026-01-16"),
    ]
    kept_first = [_pay(1, date(2025, 9, 5), 23_485), cash[1]]
    result = _run(consumer(cash=kept_first), date(2026, 3, 10))
    assert _forclusion(result) == (date(2025, 10, 5), date(2027, 10, 5))
    assert _detail(result, "forclusion_returned_payment") == [
        (date(2025, 10, 5), "2025-10-05:2026-01-16")
    ]


def test_a_returned_payment_that_paid_two_instalments_names_both() -> None:
    """A payment of 469,70 € on 2025-10-05 paid #30 and #31 (oldest first), returned on
    2026-01-15: the note names the first and the last instalment it was imputed on."""
    cash = [_pay(1, date(2025, 10, 5), 46_970, returned=date(2026, 1, 15))]
    result = _run(consumer(cash=cash), date(2026, 3, 10))
    assert _forclusion(result) == (date(2025, 9, 5), date(2027, 9, 5))
    assert _detail(result, "forclusion_returned_payment") == [
        (date(2025, 9, 5), "2025-10-05:2026-01-15:2025-10-05")
    ]


def test_an_interest_corrected_and_paid_the_same_day_credits_no_instalment_since() -> None:
    """300,00 € of the contract's interest booked on 2025-09-20 and paid that day, or booked and
    taken back that day: nothing of it is a credit given back, which made #31 owe 300,00 € more, and
    the first unpaid of #30 and #31, 469,70 €."""
    base, booked = consumer(events=QUIET), date(2025, 9, 20)
    more = _booked(base, booked, contractual_interest=30_000)
    for facts in (
        replace(more, cash=(_pay(1, booked, 30_000),)),
        _booked(more, booked, contractual_interest=-30_000),
    ):
        result = _run(facts, date(2025, 10, 15))
        assert result.totals()["total"] == 424_666 + 2_123 + 2_017
        assert _starts(result) == [date(2025, 9, 5)]
    # 50,00 € of that interest credited, a payment of 200,00 € that day on #30's capital: the credit
    # takes off #31's 20,17 € still, 214,68 € of it unpaid and 13,62 € of #30's
    facts = _booked(base, booked, contractual_interest=-5_000)
    paid = replace(facts, cash=(_pay(1, booked, 20_000),))
    assert _starts(_run(paid, date(2025, 10, 15))) == [date(2025, 9, 5)]


def test_what_is_allocated_again_since_a_correction_pays_from_the_day_it_was_credited() -> None:
    """A payment credited on 2025-09-01, when nothing was due, or a correction's eve, part of it
    taken back by the bank on 2025-10-20 and what it left allocated then. 200,00 € of it paid #30
    by the 21,24 € of interest a correction adds on 2025-09-20: #30's 21,23 € and one cent of #29's.
    #30 and #31 paid on their day, 40,00 € of it paid nothing before 60,00 € were added on
    2025-10-10, #31's 20,17 €, #30's 21,23 € and 18,60 € of #29's: then the oldest of them, all but
    20,00 € of #31's; 39,83 €, the oldest of them, all but #31's, to the cent."""
    on_time = [_pay(n, LINES[n - 1].due_date, 23_485) for n in (30, 31)]
    for left, booked, interest, others, first, credited in (
        (20_000, date(2025, 9, 20), 2_124, [], date(2025, 8, 5), date(2025, 9, 1)),
        (20_000, date(2025, 9, 20), 2_124, [], date(2025, 8, 5), date(2025, 9, 19)),
        (4_000, date(2025, 10, 10), 6_000, on_time, date(2025, 10, 5), date(2025, 9, 1)),
        (4_000, date(2025, 10, 10), 6_000, on_time, date(2025, 10, 5), date(2025, 10, 9)),
        (3_983, date(2025, 10, 10), 6_000, on_time, date(2025, 10, 5), date(2025, 9, 1)),
    ):
        paid = _pay(1, credited, 30_000, returned=date(2025, 10, 20))
        paid = replace(paid, payment_id="P-1")
        again = replace(paid, id="VIR-2", date=date(2025, 10, 20), amount_minor=left, again=True)
        again = replace(again, returned_on=None)
        facts = _booked(consumer(events=QUIET), booked, accrued_interest=interest)
        facts = replace(facts, cash=(paid, again, *others))
        for through in (date(2025, 10, 20), date(2025, 10, 25)):  # that very day too
            result = _run(facts, through)
            [ours] = [r for r in result.cash if r.cash_id == "VIR-2"]
            assert sum(x.amount_minor for x in ours.lines) == left
            assert _starts(result) == [first], (left, through)
    # one credited after the correction pays #29's 21,24 € first, then all of #30 but as much
    facts = _booked(consumer(events=QUIET), date(2025, 9, 20), accrued_interest=2_124)
    facts = replace(facts, cash=(_pay(1, date(2025, 10, 10), 23_485),))
    assert _starts(_run(facts, date(2025, 10, 9))) == [date(2025, 8, 5)]
    assert _starts(_run(facts, date(2025, 10, 25))) == [date(2025, 9, 5)]


def test_a_correction_takes_the_place_a_credit_of_the_interest_left() -> None:
    """10,00 € of the contract's interest credited by our opening are taken off #30's 21,23 €, and
    1,00 € of the seller's interest booked since is of #30 too, as one sum with the 12,00 € of late
    interest our opening owed, paid since, as by component."""
    base = consumer(events=QUIET, cash=[_pay(1, date(2025, 9, 1), 1_200)])
    base = _booked(base, base.servicing_start, contractual_interest=-1_000, late_interest=1_200)
    assert _starts(_run(base, date(2025, 9, 25))) == [date(2025, 9, 5)]
    for interest, first in ((100, date(2025, 9, 5)), (1_000, date(2025, 9, 5))):
        facts = _booked(base, date(2025, 9, 20), accrued_interest=interest)
        assert _starts(_run(facts, date(2025, 9, 25))) == [first]
    more = _booked(base, date(2025, 9, 20), accrued_interest=1_001)
    assert _starts(_run(more, date(2025, 9, 25))) == [date(2025, 8, 5)]


def test_a_correction_after_a_capital_paid_ahead_is_of_the_last_instalments() -> None:
    """1 000,00 € of capital less than the table in our opening: #30 (2025-09-05) owes its interest
    alone, 21,23 €, paid that day, and 786,38 € are still ahead after it. A correction of
    2025-09-20 adds what is beyond them: 800,00 € leave 13,62 € of #30's 213,62 € unpaid, 1 000,00 €
    the whole, one cent more is #29's (never the contract's first instalment, 2023-04-05)."""
    base = consumer(events=QUIET, cash=[_pay(1, date(2025, 9, 5), 23_485)])
    base = _booked(base, base.servicing_start, principal=-100_000)
    for added, first in (
        (78_638, []),
        (80_000, [date(2025, 9, 5)]),
        (100_000, [date(2025, 9, 5)]),
        (100_001, [date(2025, 8, 5)]),
    ):
        facts = _booked(base, date(2025, 9, 20), principal=added)
        assert _starts(_run(facts, date(2025, 9, 25))) == first, added


def test_a_returned_payment_names_the_instalments_it_paid_beside_a_correction() -> None:
    """#30 and #31, 234,85 € each, paid on 2025-10-20 by a payment the bank took back on 2025-11-02,
    after the acceleration of 2025-10-28. One cent of capital booked on 2025-10-20 or before is
    #29's (OQ-121), which it paid first; booked after it, or once nothing is read any more, it was
    none of what it paid: the start moves, not the instalments the note names."""
    acceleration = f.Event("DT", "acceleration", date(2025, 10, 28), source="tape")
    base, day = consumer(events=(acceleration,)), date(2025, 11, 4)
    third, fourth = date(2025, 9, 5), date(2025, 10, 5)
    for amount, last, moved in (
        (46_970, fourth, fourth),
        (33_485, fourth, fourth),
        (23_485, None, third),
    ):
        paid = _pay(1, date(2025, 10, 20), amount, returned=date(2025, 11, 2))
        # valued before a correction, credited after it: it paid from the day it was credited
        valued = replace(paid, date=date(2025, 10, 15), value=date(2025, 10, 15))
        for cash, booked in (*((paid, x) for x in (None, 17, 20, 21, 25, 29)), (valued, 17)):
            facts = replace(base, cash=(cash,))
            corrected = _booked(facts, date(2025, 10, booked), principal=1) if booked else facts
            by_then = booked in (17, 20)
            first, to = (date(2025, 8, 5), moved) if by_then else (third, last)
            result = _run(corrected, day)
            assert _starts(result) == [date(2025, 8, 5) if booked else third]
            assert _detail(result, "forclusion_returned_payment") == [
                (first, f"2025-10-20:2025-11-02{f':{to}' if to else ''}")
            ], (amount, booked)
    # after another that stays, 100,00 € of #30's: the rest of it and 165,15 € of #31's
    other = _pay(2, date(2025, 9, 6), 10_000)
    paid = _pay(1, date(2025, 10, 20), 30_000, returned=date(2025, 11, 2))
    result = _run(replace(base, cash=(other, paid)), day)
    assert _detail(result, "forclusion_returned_payment") == [
        (third, f"2025-10-20:2025-11-02:{fourth}")
    ]


def test_a_partly_returned_payment_s_note_reads_no_correction_booked_after_it() -> None:
    """#30 and #31, paid on 2025-10-20 by one payment of 469,70 €; the bank took back all of it but
    100,00 € after the acceleration: 134,85 € of #30's and all of #31's. 100,00 € of capital booked
    on 2025-10-25, after it was credited and before the rest was allocated again, are none of what
    the payment paid: 78,77 € are what is left of #30's capital, 21,23 € of #29's, the start."""
    acceleration = f.Event("DT", "acceleration", date(2025, 10, 28), source="tape")
    paid = _pay(1, date(2025, 10, 20), 46_970, returned=date(2025, 11, 2))
    paid = replace(paid, payment_id="P-1")
    left = replace(paid, id="VIR-2", date=date(2025, 11, 2), amount_minor=10_000, again=True)
    left = replace(left, returned_on=None)
    facts = consumer(events=(acceleration,), cash=(paid, left))
    for day, added, first in ((17, 1, 9), (25, 1, 9), (25, 10_000, 8)):
        result = _run(_booked(facts, date(2025, 10, day), principal=added), date(2025, 11, 4))
        assert _starts(result) == [date(2025, first, 5)]
        assert _detail(result, "forclusion_returned_payment") == [
            (date(2025, 9, 5), "2025-10-20:2025-11-02:2025-10-05:part")
        ]


def test_a_returned_payment_s_note_reads_the_others_as_the_start_does() -> None:
    """100,00 € credited on 2025-10-20, taken back by the bank after the acceleration of 2025-10-28;
    21,24 € of interest a correction adds on 2025-09-20, #29's beside #30 unpaid: the 100,00 € paid
    them and 78,76 € of #30. Another payment paid #30 on 2025-09-10: taken back whole by the bank
    before the acceleration, it had not on the correction's day. Credited on 2025-09-06, before it
    and before the correction, the 100,00 € paid #30 alone, whatever the bank left of the other."""
    acceleration = f.Event("DT", "acceleration", date(2025, 10, 28), source="tape")
    base = consumer(events=(acceleration,))
    facts = _booked(base, date(2025, 9, 20), accrued_interest=2_124)
    other = replace(
        _pay(2, date(2025, 9, 10), 23_485, returned=date(2025, 10, 10)), payment_id="P-2"
    )
    left = replace(other, id="VIR-3", date=date(2025, 10, 10), amount_minor=20_000, again=True)
    left = replace(left, returned_on=None)
    for paid_on, others, first, last in (
        (date(2025, 10, 20), (other,), date(2025, 8, 5), ":2025-09-05"),
        (date(2025, 9, 6), (other, left), date(2025, 9, 5), ""),
    ):
        gone = _pay(1, paid_on, 10_000, returned=date(2025, 11, 2))
        result = _run(replace(facts, cash=(gone, *others)), date(2025, 11, 4))
        assert _starts(result) == [date(2025, 8, 5)]
        assert _detail(result, "forclusion_returned_payment") == [
            (first, f"{paid_on}:2025-11-02{last}")
        ]
    # 5,00 € of the 21,24 €: whether they were paid moves no date, so nothing is said
    small = _pay(1, date(2025, 10, 20), 500, returned=date(2025, 11, 2))
    result = _run(replace(facts, cash=(small, other)), date(2025, 11, 4))
    assert _starts(result) == [date(2025, 8, 5)]
    assert _detail(result, "forclusion_returned_payment") == []


def test_a_returned_payment_s_note_knows_what_is_left_of_the_others() -> None:
    """new:returned-payment-note-counts-what-is-left-of-a-later-payment. A payment credited on
    2025-09-10, taken back by the bank after the acceleration of 2025-10-28; another, of 300,00 €,
    taken back in part on 2025-10-20. The note says the same whatever is corrected after the
    payment, be it before #31 falls due or before what is left of the other is allocated again.
    Credited on 2025-10-06, 200,00 € left of it paid #31 after the 234,85 € that paid #30 alone.
    Credited on 2025-08-25, nothing due by then, what is left is #30's first: 200,00 €, then the
    last 34,85 € of #30 and 200,00 € of #31; 100,00 €, then 134,85 € of #30 and 65,15 € of #31;
    #30's 234,85 €, then #31 alone, whether 50,00 € more left of the other paid a late interest our
    opening owes or not."""
    acceleration = f.Event("DT", "acceleration", date(2025, 10, 28), source="tape")
    before, after = date(2025, 8, 25), date(2025, 10, 6)
    corrected_on = (date(2025, 9, 20), date(2025, 10, 15), date(2025, 10, 21))
    for amount, credited, kept, late, first, last in (
        (23_485, after, 20_000, 0, 9, 9),
        (23_485, before, 20_000, 0, 9, 10),
        (20_000, before, 10_000, 0, 9, 10),
        (23_485, before, 23_485, 0, 10, 10),
        (23_485, before, 28_485, 5_000, 10, 10),
    ):
        paid = _pay(1, date(2025, 9, 10), amount, returned=date(2025, 11, 2))
        other = _pay(2, credited, 30_000, returned=date(2025, 10, 20))
        other = replace(other, payment_id="P-2")
        left = replace(other, id="VIR-3", date=date(2025, 10, 20), amount_minor=kept, again=True)
        left = replace(left, returned_on=None)
        base = consumer(events=(acceleration,), cash=(paid, other, left))
        base = _booked(base, base.servicing_start, late_interest=late)
        to = f":{date(2025, last, 5)}" if last != first else ""
        both = _booked(_booked(base, corrected_on[0], principal=1), corrected_on[1], principal=2)
        for facts in (base, both, *(_booked(base, day, principal=1) for day in corrected_on)):
            result = _run(facts, date(2025, 11, 4))
            assert _detail(result, "forclusion_returned_payment") == [
                (date(2025, first, 5), f"2025-09-10:2025-11-02{to}")
            ], (credited, kept)


def test_a_returned_payment_s_note_asks_for_the_instalments_due_since_a_correction() -> None:
    """A payment of 2025-09-10, taken back after the acceleration, 1,00 € of cost booked on
    2025-09-20: #31, and #32 where the loan is accelerated after it, fell due since. 50,00 € of late
    interest owed by our opening are read on #29 as one sum: the 234,85 € paid them, then #30.
    50,00 € of the contract's interest credited by our opening, or that interest not claimed, leave
    #30 its capital, 213,62 €: the payment paid it. Of another payment, credited on 2025-08-25 and
    taken back in part on 2025-11-06, 501,00 € are left, the cost beside #30's, #31's and 30,30 € of
    #32's: 204,55 € paid the rest of #32."""
    claims = ("contractual_interest", "late_interest")
    for month, amount, kept, opened, claimed, first, last in (
        (10, 23_485, 0, {"late_interest": 5_000}, claims, 8, 9),
        (10, 21_362, 0, {"contractual_interest": -5_000}, claims, 9, 9),
        (10, 21_362, 0, {}, claims[1:], 9, 9),
        (11, 20_455, 50_100, {}, claims, 11, 11),
    ):
        policies = consumer(claimed=claimed).claim_policies
        base = replace(_left_beside(month, amount, kept), claim_policies=policies)
        base = _booked(base, base.servicing_start, **opened)
        to = f":{date(2025, last, 5)}" if last != first else ""
        booked = (
            _booked(base, day, procedure_cost=100) for day in (date(2025, 9, 20), date(2025, 10, 5))
        )
        for facts in (base, *booked):
            result = _run(facts, date(2025, 12, 4))
            noted = _detail(result, "forclusion_returned_payment")
            assert noted == [(date(2025, first, 5), f"2025-09-10:2025-12-02{to}")], (amount, opened)


def _left_beside(month: int, amount: int, kept: int) -> f.Facts:
    """A payment of 2025-09-10 taken back on 2025-12-02, after an acceleration of the 28th of that
    month; another, credited on 2025-08-25, of which `kept` is left on 2025-11-06."""
    acceleration = f.Event("DT", "acceleration", date(2025, month, 28), source="tape")
    paid = _pay(1, date(2025, 9, 10), amount, returned=date(2025, 12, 2))
    other = _pay(2, date(2025, 8, 25), 60_000, returned=date(2025, 11, 6))
    other = replace(other, payment_id="P-2")
    left = replace(other, id="VIR-3", date=date(2025, 11, 6), amount_minor=kept, again=True)
    cash = (paid, other, replace(left, returned_on=None)) if kept else (paid,)
    return consumer(events=(acceleration,), cash=cash)


def test_a_returned_payment_s_note_reads_no_credit_booked_since() -> None:
    """236,85 € left of another payment are #30's and 2,00 € of #31's; the 213,62 € the loan had of
    the one of 2025-09-10 paid #31 in part, 234,85 € asked for when it was made. 50,00 € of the
    contract's interest taken off on 2025-10-03 leave #31 its capital, 214,68 €, wholly paid then
    with 0,94 € of #32: none of what the payment was imputed on."""
    facts = _booked(
        _left_beside(11, 21_400, 23_685), date(2025, 10, 3), contractual_interest=-5_000
    )
    result = _run(facts, date(2025, 12, 4))
    assert _starts(result) == [date(2025, 10, 5)]
    assert _detail(result, "forclusion_returned_payment") == [
        (date(2025, 10, 5), "2025-09-10:2025-12-02")
    ]


def test_a_note_before_a_correction_reads_no_payment_taken_back_since() -> None:
    """#30's payment of 2025-09-06, taken back on 2025-10-25, after a correction and before the
    acceleration: the one of 2025-10-06 paid #30, never #31, with the correction or without."""
    acceleration = f.Event("DT", "acceleration", date(2025, 10, 28), source="tape")
    other = _pay(2, date(2025, 9, 6), 23_485, returned=date(2025, 10, 25))
    paid = _pay(1, date(2025, 10, 6), 23_485, returned=date(2025, 11, 2))
    base = consumer(events=(acceleration,), cash=(other, paid))
    for sums in ({}, {"procedure_cost": 100}, {"principal": -1}):
        facts = _booked(base, date(2025, 10, 20), **sums)
        assert _detail(_run(facts, date(2025, 11, 4)), "forclusion_returned_payment") == [
            (date(2025, 9, 5), "2025-10-06:2025-11-02")
        ]


def test_a_note_before_a_correction_reads_a_payment_taken_back_on_the_last_day_read() -> None:
    """The row above, #30's payment taken back on 2025-10-27, the last day read, the eve of the
    acceleration; allocated whole on its day, or 100,00 € of it on 2025-10-22, after the
    correction."""
    acceleration = f.Event("DT", "acceleration", date(2025, 10, 28), source="tape")
    other = _pay(2, date(2025, 9, 6), 23_485, returned=date(2025, 10, 27))
    first = replace(other, payment_id="P-2", amount_minor=13_485)
    rest = replace(first, id="VIR-2b", date=date(2025, 10, 22), amount_minor=10_000)
    paid = _pay(1, date(2025, 10, 6), 23_485, returned=date(2025, 11, 2))
    for cash in ((other, paid), (first, paid, rest)):
        base = consumer(events=(acceleration,), cash=cash)
        for sums in ({}, {"principal": -1}):
            facts = _booked(base, date(2025, 10, 20), **sums)
            assert _detail(_run(facts, date(2025, 11, 4)), "forclusion_returned_payment") == [
                (date(2025, 9, 5), "2025-10-06:2025-11-02")
            ], (len(cash), sums)


def test_a_returned_payment_s_note_knows_the_other_s_later_steps() -> None:
    """new:returned-payment-note-misses-a-step-allocated-after-a-correction. 234,85 € credited on
    2025-09-06, 134,85 € of them allocated that day, 100,00 € on 2025-10-20, are #30's; the
    234,85 € of 2025-10-06 paid #31 alone. Both are taken back after the acceleration: the note
    says so whatever is corrected between the two steps, the second one on the last day read, the
    eve of the acceleration, too."""
    for step in (20, 27):
        one, rest, paid, acceleration = _in_steps(step)
        base = consumer(events=(acceleration,), cash=(one, paid, rest))
        for sums in ({}, {"principal": 1}):
            facts = _booked(base, date(2025, 10, 15), **sums)
            noted = _detail(_run(facts, date(2025, 11, 4)), "forclusion_returned_payment")
            assert noted[-1] == (date(2025, 10, 5), "2025-10-06:2025-11-02"), (step, sums)


def test_a_payment_in_steps_is_noted_beside_what_a_later_one_paid() -> None:
    """The first of the two alone taken back; one cent of capital booked on 2025-10-15, before its
    second step, is #29's: it paid that cent and 234,84 € of #30, whatever the payment of
    2025-10-06 paid by then."""
    one, rest, paid, acceleration = _in_steps()
    cash = (one, replace(paid, returned_on=None), rest)
    facts = _booked(consumer(events=(acceleration,), cash=cash), date(2025, 10, 15), principal=1)
    assert _detail(_run(facts, date(2025, 11, 4)), "forclusion_returned_payment") == [
        (date(2025, 8, 5), "2025-09-06:2025-11-02:2025-09-05")
    ]


def test_what_the_bank_left_of_a_payment_paid_in_its_own_order() -> None:
    """#30's 234,85 € and 100,00 € of costs paid together on 2025-09-10; the bank takes 100,00 €
    back after the acceleration: what it left paid the interest, the costs and 113,62 € of #30's
    capital, as 234,85 € paid alone that day do. #30 is unpaid of 100,00 €."""
    acceleration = f.Event("DT", "acceleration", date(2025, 10, 4), source="tape")
    paid = replace(_pay(1, date(2025, 9, 10), 33_485), payment_id="P-1")
    back = date(2025, 10, 20)
    part = replace(paid, id="VIR-1b", date=back, amount_minor=23_485, again=True)
    alone = replace(paid, amount_minor=23_485)
    for cash, noted in (
        ((alone,), []),
        ((replace(paid, returned_on=back), part), [(date(2025, 9, 5), f"2025-09-10:{back}::part")]),
    ):
        facts = consumer(events=(acceleration,), cash=cash)
        result = _run(_booked(facts, date(2025, 9, 1), procedure_cost=10_000), date(2025, 11, 1))
        assert _starts(result) == [date(2025, 9, 5)]
        assert _detail(result, "forclusion_returned_payment") == noted


def test_what_the_bank_left_of_a_payment_paid_the_late_interest_it_had_paid() -> None:
    """100,00 € of late interest owed by our opening; 234,85 € of 2025-09-10 paid #30's interest,
    them and 113,62 € of its capital. The bank leaves 100,00 €: 21,23 € of that interest, 78,77 € of
    the late one. As one sum, #30's 213,62 € of capital and 21,23 € of late interest are all #30
    carries; a cent less left, and it is #29's."""
    acceleration = f.Event("DT", "acceleration", date(2025, 10, 4), source="tape")
    back = date(2025, 10, 20)
    paid = replace(_pay(1, date(2025, 9, 10), 23_485), payment_id="P-1")
    for left, first in ((10_000, 9), (9_999, 8)):
        alone = replace(paid, amount_minor=left)
        part = replace(alone, id="VIR-1b", date=back, again=True)
        for cash in ((alone,), (replace(paid, returned_on=back), part)):
            facts = consumer(events=(acceleration,), cash=cash)
            facts = _booked(facts, facts.servicing_start, late_interest=10_000)
            assert _starts(_run(facts, date(2025, 11, 1))) == [date(2025, first, 5)], left


def test_what_the_bank_left_of_a_payment_allocated_after_a_correction_paid_from_its_day() -> None:
    """100,00 € of #29's capital owed, #30 due; 234,85 € credited on 2025-09-10, 30,00 € of them
    taken back after the acceleration: 130,00 € of #30's capital are unpaid. 22,30 € of interest
    booked on 2025-09-15 are #30's 21,23 €, paid, and 1,07 € of #29's, whether the payment was
    allocated before that day or after it."""
    acceleration = f.Event("DT", "acceleration", date(2025, 10, 4), source="tape")
    back = date(2025, 10, 20)
    for step in (10, 20):
        paid = _pay(1, date(2025, 9, 10), 23_485, returned=back)
        paid = replace(paid, payment_id="P-1", date=date(2025, 9, step))
        part = replace(paid, id="VIR-1b", date=back, amount_minor=20_485, again=True)
        cash = (paid, replace(part, returned_on=None))
        facts = consumer(principal=434_666, events=(acceleration,), cash=cash)
        booked = _booked(facts, date(2025, 9, 15), contractual_interest=2_230)
        result = _run(booked, date(2025, 11, 1))
        assert _starts(result) == [date(2025, 8, 5)], step
        assert _detail(result, "forclusion_returned_payment") == [], step


def test_a_payment_taken_back_twice_is_read_as_the_file_had_it_on_the_day_read() -> None:
    """The bank takes back a part of the payment of 2025-09-10 on 2025-10-15, or on the last day
    read, 2025-10-27, and another on 2025-11-02, after the acceleration. 200,00 € of 234,85 € left
    #30 short of 34,85 € on the last day read already, before 100,00 € were: the start does not
    move, nothing is noted. 460,00 € paid #30 and 225,15 € of #31; 200,00 €, #30 in part. One cent
    of capital booked on 2025-10-10, before the first of the two, changes nothing."""
    acceleration = f.Event("DT", "acceleration", date(2025, 10, 28), source="tape")
    second = date(2025, 11, 2)
    note = (date(2025, 9, 5), f"2025-09-10:{second}:2025-10-05:part")
    for first, amount, kept, left, noted in (
        (date(2025, 10, 15), 23_485, 20_000, 10_000, []),
        (date(2025, 10, 27), 23_485, 20_000, 10_000, []),
        (date(2025, 10, 15), 46_970, 46_000, 20_000, [note]),
        (date(2025, 10, 27), 46_970, 46_000, 20_000, [note]),
    ):
        paid = replace(_pay(1, date(2025, 9, 10), amount, returned=first), payment_id="P-1")
        part = replace(paid, id="VIR-1b", date=first, amount_minor=kept, again=True)
        rest = replace(part, id="VIR-1c", date=second, amount_minor=left, returned_on=None)
        cash = (paid, replace(part, returned_on=second), rest)
        base = consumer(events=(acceleration,), cash=cash)
        for facts in (base, _booked(base, date(2025, 10, 10), principal=1)):
            result = _run(facts, date(2025, 11, 4))
            assert _starts(result) == [date(2025, 9, 5)]
            assert _detail(result, "forclusion_returned_payment") == noted


@settings(max_examples=120, deadline=None)
@given(
    behind=st.integers(0, 30_000),
    owed=st.sampled_from([{}, {"procedure_cost": 10_000}, {"late_interest": 5_000}]),
    credited=st.integers(0, 60),
    waited=st.integers(0, 25),
    amount=st.sampled_from([23_485, 33_485, 46_970]) | st.integers(3, 100_000),
    backs=st.lists(st.tuples(st.integers(1, 90), st.integers(1, 99_999)), min_size=1, max_size=2),
    fix=st.none()
    | st.tuples(
        st.integers(1, 90),
        st.sampled_from(["principal", "contractual_interest", "accrued_interest"]),
        st.integers(1, 30_000),
    ),
)
def test_what_the_bank_left_of_a_payment_is_that_money_paid_alone(  # noqa: PLR0913, PLR0917
    behind: int,
    owed: dict[str, int],
    credited: int,
    waited: int,
    amount: int,
    backs: list[tuple[int, int]],
    fix: tuple[int, str, int] | None,
) -> None:
    """A payment allocated on the day it was credited or later, taken back by the bank in part, once
    or twice, whatever a correction adds. Taken back after the last day read, the start is the one
    of what is left of it, paid alone. And the note, which stands where these returns move the start
    (or a late interest it paid does), never ends before it begins."""
    start, acceleration = date(2025, 8, 20), date(2025, 11, 20)
    base = consumer(
        principal=424_666 + behind,
        events=(f.Event("DT", "acceleration", acceleration, source="tape"),),
    )
    base = _booked(base, start, **owed)
    if fix is not None:
        base = _booked(base, start + timedelta(days=fix[0]), **{fix[1]: fix[2]})
    booked = start + timedelta(days=credited)
    paid = replace(_pay(1, booked, amount), payment_id="P-1", date=booked + timedelta(days=waited))
    cash, read = [paid], [paid]
    for k, (after, kept) in enumerate(backs):
        now = cash.pop()
        back = now.date + timedelta(days=after)
        left = min(kept, now.amount_minor - 1)
        cash.append(replace(now, returned_on=back))
        cash.append(replace(now, id=f"VIR-1{k}", date=back, amount_minor=left, again=True))
        if back < acceleration:
            read = list(cash)
    through = max(acceleration, cash[-1].date) + timedelta(days=5)
    result = _run(replace(base, cash=tuple(cash)), through)
    noted = _detail(result, "forclusion_returned_payment")
    assert all(to >= str(first) for first, to in _ends(noted))
    before = _run(replace(base, cash=tuple(read)), through)
    if "late_interest" not in owed:
        assert bool(noted) == (_starts(result) != _starts(before))
    if read == [paid]:
        alone = replace(paid, amount_minor=cash[-1].amount_minor)
        assert _starts(result) == _starts(_run(replace(base, cash=(alone,)), through))


def _ends(noted: list[tuple[f.Day | None, str]]) -> list[tuple[f.Day | None, str]]:
    """The first instalment each note names, and its last."""
    return [(first, (*detail.split(":"), "")[2] or str(first)) for first, detail in noted]


def test_a_returned_payment_s_note_knows_the_late_interest_another_s_later_step_paid() -> None:
    """230,00 € of late interest owed by our opening. Of the 234,85 € of 2025-09-06, 100,00 € are
    allocated that day, 134,85 € on 2025-10-20: 121,40 € of them are late interest. 50,00 € of
    2025-10-06 paid #31's 20,17 € and 29,83 € of late interest. As one sum, what the first left
    unpaid, 464,85 €, is #30's and #31's: the second was imputed on #30, whatever is corrected
    before that second step."""
    base = _booked(consumer(), date(2025, 8, 20), late_interest=23_000)
    one, rest, _paid, acceleration = _in_steps()
    one, rest = replace(one, amount_minor=10_000), replace(rest, amount_minor=13_485)
    second = _pay(2, date(2025, 10, 6), 5_000, returned=date(2025, 11, 2))
    base = replace(base, events=(acceleration,), cash=(one, second, rest))
    for facts in (base, _booked(base, date(2025, 10, 15), principal=1)):
        assert _detail(_run(facts, date(2025, 11, 4)), "forclusion_returned_payment")[-1] == (
            date(2025, 9, 5),
            "2025-10-06:2025-11-02",
        )


def _in_steps(step: int = 20) -> tuple[f.CashEvent, f.CashEvent, f.CashEvent, f.Event]:
    """A payment of 2025-09-06 allocated in two steps, that day and that day of October 2025, one of
    2025-10-06, both taken back on 2025-11-02, after the acceleration."""
    back = date(2025, 11, 2)
    one = replace(_pay(1, date(2025, 9, 6), 13_485, returned=back), payment_id="P-1")
    rest = replace(one, id="VIR-1b", date=date(2025, 10, step), amount_minor=10_000)
    paid = _pay(2, date(2025, 10, 6), 23_485, returned=back)
    return one, rest, paid, f.Event("DT", "acceleration", date(2025, 10, 28), source="tape")


def _paused(interest: int = 0, capital: int = 0) -> tuple[f.ScheduleLine, ...]:
    """Example 1's table, #31 of 2025-10-05 suspended (0,00 € due, or these sums), all the rest due
    with #32."""
    [thirty, paused, last] = LINES[29:32]
    left = thirty.crd_after_minor - capital
    paused = replace(paused, capital_minor=capital, interest_minor=interest, crd_after_minor=left)
    return (*LINES[:30], paused, replace(last, capital_minor=left, crd_after_minor=0))


def test_a_month_suspended_is_no_instalment() -> None:
    """new:returned-payment-note-names-an-instalment-of-nothing. Nothing of a month of 0,00 € can be
    unpaid, nor of one of interest alone that the client does not claim. #30's payment, taken back
    after the acceleration, paid #30 alone, #31 suspended being the last one due. The first month
    suspended, one cent more owed by our opening than the table carries is #2's of 2023-05-05 at the
    earliest; as much as it carries, #2's too; and, #1 alone due by our start, of none: no
    instalment is unpaid. One cent due, of capital or of interest, is an instalment."""
    acceleration = f.Event("DT", "acceleration", date(2025, 10, 28), source="tape")
    claims = ("contractual_interest", "late_interest")
    for interest, claimed, amount in ((0, claims, 23_485), (2_017, claims[1:], 21_362)):
        paid = _pay(1, date(2025, 9, 10), amount, returned=date(2025, 11, 2))
        facts = consumer(events=(acceleration,), cash=(paid,), claimed=claimed)
        result = _run(replace(facts, schedule=_paused(interest)), date(2025, 11, 4))
        assert _detail(result, "forclusion_returned_payment") == [
            (date(2025, 9, 5), "2025-09-10:2025-11-02")
        ]
    cash = (_pay(1, date(2025, 9, 5), 23_485),)
    for interest, capital, starts in ((0, 0, []), (1, 0, [10]), (0, 1, [10])):
        facts = consumer(events=QUIET, cash=cash)
        result = _run(replace(facts, schedule=_paused(interest, capital)), date(2025, 10, 25))
        assert _starts(result) == [date(2025, month, 5) for month in starts]
    first = LINES[0]
    table = (replace(first, capital_minor=0, interest_minor=0), *LINES[1:])
    second = [date(2023, 5, 5)]
    for start, through, more, dated in (
        (date(2025, 8, 20), date(2025, 9, 1), 0, second),
        (date(2025, 8, 20), date(2025, 9, 1), 1, second),
        (date(2023, 4, 20), date(2023, 5, 1), 1, []),
        (date(2023, 4, 20), date(2023, 5, 6), 1, second),
    ):
        base = consumer(start=start, principal=first.crd_after_minor + more, events=QUIET)
        assert _starts(_run(replace(base, schedule=table), through)) == dated, (start, more)


def test_a_month_suspended_is_not_the_next_instalment_due() -> None:
    """new:a-month-of-nothing-is-still-the-next-instalment-due. #30 paid, the file judged on
    2025-10-01, accelerated on 2025-10-28, #31 of 2025-10-05 suspended: no instalment falls due
    between the two, so the acceleration starts the forclusion, as without that month."""
    events = (
        f.Event("J", "judgment", date(2025, 10, 1)),
        f.Event("DT", "acceleration", date(2025, 10, 28), source="tape"),
    )
    paid = consumer(events=events, cash=(_pay(1, date(2025, 9, 5), 23_485),))
    table = _paused()
    without = tuple(x for x in table if x.seq != 31)
    from_it = [date(2025, 10, 28)]
    for lines, start in ((table, from_it), (without, from_it), (_paused(0, 1), [])):
        assert _starts(_run(replace(paid, schedule=lines), date(2025, 11, 1))) == start


def test_the_two_years_run_from_the_first_month_that_asks_for_something() -> None:
    """Rescheduled on 2022-11-20, twelve months suspended, #13 of 2023-12-05 the first instalment;
    measures of 2025-06-01, before our start: less than two years after it, so the forclusion could
    not be acquired before them."""
    first = date(2022, 12, 5)
    own = sc.rebuild(
        "L-1",
        principal_minor=1_000_000,
        rate_micro=6_000_000,
        months=48,
        first_due=date(2023, 12, 5),
    )
    paused = [
        f.ScheduleLine("L-1", k + 1, add_months(first, k), 0, 0, 1_000_000) for k in range(12)
    ]
    table = (*paused, *(replace(x, seq=x.seq + 12) for x in own))
    measures = f.Event("M", "surendettement_measures", date(2025, 6, 1), details={"kind": "plan"})
    facts = consumer(principal=1_000_000, events=(_resched(date(2022, 11, 20)), measures))
    facts = replace(facts, contract_date=date(2021, 6, 1), schedule=table)
    assert _detail(_run(facts, date(2025, 9, 1)), "forclusion_start_unread") == [
        (
            measures.date,
            "surendettement_measures:incident_before_start:2023-12-05:2022-11-20:rescheduling",
        )
    ]


def test_a_payment_that_paid_two_loans_is_noted_on_each() -> None:
    """469,70 € credited on 2025-09-10, #30 of two loans of one table, taken back after the
    acceleration: noted on each."""
    acceleration = f.Event("DT", "acceleration", date(2025, 10, 28), source="tape")
    paid = _pay(1, date(2025, 9, 10), 46_970, returned=date(2025, 11, 2))
    result = _run(_two(consumer(events=(acceleration,), cash=(paid,))), date(2025, 11, 4))
    noted = [n for n in result.notes if n.code == "forclusion_returned_payment"]
    assert sorted((n.item_id, n.date, n.detail) for n in noted) == [
        (loan, date(2025, 9, 5), "2025-09-10:2025-11-02") for loan in ("L-1", "L-2")
    ]


def test_what_the_bank_left_of_a_payment_of_two_loans_is_the_loan_s_that_has_it() -> None:
    """That payment, 234,85 € left of it and allocated again on the first loan: its #30 stays paid,
    #31 unpaid; the second loan has none of it, its #30 unpaid, noted."""
    acceleration = f.Event("DT", "acceleration", date(2025, 10, 28), source="tape")
    back = date(2025, 11, 2)
    paid = replace(_pay(1, date(2025, 9, 10), 46_970), payment_id="P-1")
    part = replace(paid, id="VIR-1b", date=back, amount_minor=23_485, again=True)
    cash = (replace(paid, returned_on=back), replace(part, designation=("L-1",)))
    result = _run(_two(consumer(events=(acceleration,), cash=cash)), date(2025, 11, 4))
    assert _starts(result) == [date(2025, 10, 5), date(2025, 9, 5)]
    noted = [n for n in result.notes if n.code == "forclusion_returned_payment"]
    assert [(n.item_id, n.date, n.detail) for n in noted] == [
        ("L-2", date(2025, 9, 5), "2025-09-10:2025-11-02::part")
    ]


def test_a_loan_s_note_leaves_the_other_loan_s_start_as_it_is_read() -> None:
    """Two loans of one table, accelerated on 2025-10-28. #30 of the first paid on 2025-09-10, taken
    back since: noted. 500,00 € of capital booked on the second on 2025-11-03 are read on the last
    day read, whatever the first one's note reads: beside #30 and #31, #29's 212,55 €, #28's
    211,50 € and 75,95 € of #27's."""
    acceleration = f.Event("DT", "acceleration", date(2025, 10, 28), source="tape")
    paid = _pay(1, date(2025, 9, 10), 23_485, returned=date(2025, 11, 2))
    two = _two(consumer(events=(acceleration,), cash=(replace(paid, designation=("L-1",)),)))
    late = f.Delta("L-2", "principal", date(2025, 11, 3), 50_000, "adjustment")
    result = _run(replace(two, deltas=(*two.deltas, late)), date(2025, 11, 4))
    noted = [n for n in result.notes if n.code == "forclusion_returned_payment"]
    assert [(n.item_id, n.date) for n in noted] == [("L-1", date(2025, 9, 5))]
    assert _starts(result) == [date(2025, 9, 5), date(2025, 6, 5)]


def _two(facts: f.Facts) -> f.Facts:
    """The file with a second loan, L-2, of the same table and the same sums."""
    [loan] = facts.items
    return replace(
        facts,
        items=(loan, replace(loan, id="L-2")),
        deltas=(*facts.deltas, *(replace(d, item_id="L-2") for d in facts.deltas)),
        schedule=(*facts.schedule, *(replace(x, item_id="L-2") for x in facts.schedule)),
    )


def test_a_payment_before_any_instalment_was_due_is_noted_as_without_a_correction() -> None:
    """Our start before the table's first due date, 10,00 € of capital owed beyond it, which is read
    on the table's first instalment (OQ-121): paid on 2023-03-15, taken back after the acceleration
    as #1's payment is, it is noted on #1 too, whatever a correction booked since."""
    acceleration = f.Event("DT", "acceleration", date(2023, 6, 1), source="tape")
    back = date(2023, 6, 10)
    cash = (_pay(1, date(2023, 3, 15), 1_000, back), _pay(2, date(2023, 4, 5), 23_485, back))
    base = consumer(start=date(2023, 3, 10), principal=1_001_000, events=(acceleration,), cash=cash)
    for sums in ({}, {"principal": -1}):
        result = _run(_booked(base, date(2023, 3, 20), **sums), date(2023, 7, 1))
        assert _starts(result) == [date(2023, 4, 5)]
        assert _detail(result, "forclusion_returned_payment") == [
            (date(2023, 4, 5), f"{day}:2023-06-10") for day in ("2023-03-15", "2023-04-05")
        ]


def test_a_payment_that_paid_what_no_instalment_carries_is_noted_on_the_first() -> None:
    """The client claims none of the loan's interest: #1, its capital paid on its day, carries none
    of the 10,00 € booked on 2023-04-12, read on the table's first instalment (OQ-121). Paid on
    2023-04-16, taken back after the acceleration: noted on #1, nothing left unpaid after it."""
    acceleration = f.Event("DT", "acceleration", date(2023, 5, 1), source="tape")
    capital = _pay(1, date(2023, 4, 5), LINES[0].capital_minor)
    paid = _pay(2, date(2023, 4, 16), 1_000, returned=date(2023, 5, 20))
    base = consumer(
        start=date(2023, 4, 1),
        principal=1_000_000,
        events=(acceleration,),
        cash=(capital, paid),
        claimed=("late_interest",),
    )
    result = _run(_booked(base, date(2023, 4, 12), contractual_interest=1_000), date(2023, 6, 1))
    assert _starts(result) == [date(2023, 4, 5)]
    assert _detail(result, "forclusion_returned_payment") == [
        (date(2023, 4, 5), "2023-04-16:2023-05-20")
    ]


def test_a_payment_that_paid_but_a_correction_booked_since_is_noted_with_it() -> None:
    """A payment of 2025-09-10, taken back after the acceleration of 2025-10-04; 234,85 € left of
    another, credited on 2025-08-25, are #30's. 234,85 € of capital booked on 2025-09-15 are #30's
    213,62 € and 21,23 € of #29's: the payment paid them, and nothing else due by the reading day;
    never 300,00 € booked after it, which start on #28. Without the correction nothing is left of
    the other on the loan: it paid #30."""
    acceleration = f.Event("DT", "acceleration", date(2025, 10, 4), source="tape")
    paid = _pay(1, date(2025, 9, 10), 23_485, returned=date(2025, 11, 2))
    other = replace(_pay(2, date(2025, 8, 25), 30_000, date(2025, 9, 20)), payment_id="P-2")
    left = replace(other, id="VIR-3", date=date(2025, 9, 20), amount_minor=23_485, again=True)
    left = replace(left, returned_on=None)
    base = consumer(events=(acceleration,), cash=(paid, other, left))
    corrected = _booked(base, date(2025, 9, 15), principal=23_485)
    late = _booked(corrected, date(2025, 10, 10), principal=30_000)
    for facts, start, month, to in (
        (base, 9, 9, ""),
        (corrected, 8, 8, ":2025-09-05"),
        (late, 7, 8, ":2025-09-05"),
    ):
        result = _run(facts, date(2025, 11, 4))
        assert _starts(result) == [date(2025, start, 5)]
        assert _detail(result, "forclusion_returned_payment") == [
            (date(2025, month, 5), f"2025-09-10:2025-11-02{to}")
        ]


def test_a_payment_whose_return_a_capital_paid_ahead_covers_is_not_noted() -> None:
    """Our opening 30,00 € of capital ahead of #31: #30's interest, 21,23 €, and #31's, 20,17 €,
    paid on their days, both taken back after the acceleration, leave 11,40 € unpaid, #31's. The
    second one's return alone leaves nothing unpaid: the first alone is noted."""
    acceleration = f.Event("DT", "acceleration", date(2025, 10, 28), source="tape")
    back = date(2025, 11, 2)
    cash = (_pay(1, date(2025, 9, 5), 2_123, back), _pay(2, date(2025, 10, 5), 2_017, back))
    ahead = LINES[30].crd_after_minor - 3_000
    result = _run(consumer(principal=ahead, events=(acceleration,), cash=cash), date(2025, 11, 4))
    assert _starts(result) == [date(2025, 10, 5)]
    assert _detail(result, "forclusion_returned_payment") == [
        (date(2025, 10, 5), "2025-09-05:2025-11-02")
    ]


def test_one_cent_of_late_interest_booked_and_paid_the_same_day() -> None:
    """#30 and #31 paid on their days. One cent of late interest booked on 2025-10-20 is #31's; paid
    that day, nothing is unpaid."""
    paid = [_pay(x.seq, x.due_date, 23_485) for x in LINES[29:31]]
    facts = _booked(consumer(events=QUIET, cash=paid), date(2025, 10, 20), late_interest=1)
    assert _starts(_run(facts, date(2025, 11, 1))) == [date(2025, 10, 5)]
    settled = replace(facts, cash=(*facts.cash, _pay(99, date(2025, 10, 20), 1)))
    assert _starts(_run(settled, date(2025, 11, 1))) == []


def test_an_interest_booked_late_takes_a_credit_first_beside_a_capital_unpaid() -> None:
    """Nothing paid, accelerated on 2025-09-20. 50,00 € of the contract's interest credited by our
    opening, 21,23 € of it on #30's: 50,00 € booked on 2025-09-25 take back the 28,77 € of credit
    left, then are #30's 21,23 €, beside its capital; one cent more, #29's. 10,00 € leave 18,77 € of
    that credit, which takes nothing off the seller's 21,23 € booked with them: #30's."""
    acceleration = f.Event("DT", "acceleration", date(2025, 9, 20), source="tape")
    base = consumer(events=(acceleration,))
    base = _booked(base, base.servicing_start, contractual_interest=-5_000)
    for late, seller, first in (
        (5_000, 0, date(2025, 9, 5)),
        (5_001, 0, date(2025, 8, 5)),
        (1_000, 2_123, date(2025, 9, 5)),
    ):
        facts = _booked(base, date(2025, 9, 25), contractual_interest=late, accrued_interest=seller)
        assert _starts(_run(facts, date(2025, 10, 1))) == [first]


def test_an_interest_taken_off_covers_no_capital_booked_the_same_day() -> None:
    """#29 and #30 unpaid, 212,55 + 22,30 € and 213,62 + 21,23 €. On 2025-09-20, one cent of capital
    is booked, more than the two of them carry, so #28's, and 10,00 € of interest are taken off."""
    base = _booked(consumer(events=QUIET), date(2025, 8, 20), principal=21_255)
    base = _booked(base, base.servicing_start, contractual_interest=2_230)
    for capital, first in ((0, date(2025, 8, 5)), (1, date(2025, 7, 5))):
        facts = _booked(base, date(2025, 9, 20), principal=capital, contractual_interest=-1_000)
        assert _starts(_run(facts, date(2025, 10, 1))) == [first]


def test_a_capital_taken_off_covers_no_interest_booked_the_same_day() -> None:
    """#30 unpaid. On 2025-09-20, 10,00 € of capital are taken off, which leaves 224,85 € of it, and
    32,31 € of interest are booked: 10,00 € of #30's, #29's 22,30 € and one cent of #28's. 5,00 €
    paid on 2025-09-25 are that cent and 4,99 € of #29's."""
    facts = consumer(events=QUIET, cash=(_pay(1, date(2025, 9, 25), 500),))
    booked = _booked(facts, date(2025, 9, 20), principal=-1_000, contractual_interest=3_231)
    assert _starts(_run(booked, date(2025, 9, 24))) == [date(2025, 7, 5)]
    assert _starts(_run(booked, date(2025, 10, 1))) == [date(2025, 8, 5)]


def test_two_corrections_booked_late_that_cancel_change_nothing() -> None:
    """50,00 € of the contract's interest credited by our opening and booked back on 2025-09-10,
    #30's 21,23 € in it. 100,00 € paid on 2025-09-15 are that interest and 78,77 € of a legal
    interest of 88,77 €: 213,62 € of capital and 10,00 € of that interest are unpaid at the
    acceleration, #30's as one sum too, 234,85 € in all. 1,00 € booked and taken off after it leaves
    the loan as it was."""
    acceleration = f.Event("DT", "acceleration", date(2025, 9, 20), source="tape")
    base = consumer(events=(acceleration,), cash=(_pay(1, date(2025, 9, 15), 10_000),))
    base = _booked(base, base.servicing_start, contractual_interest=-5_000)
    base = _booked(base, date(2025, 8, 26), legal_interest=8_877)
    base = _booked(base, date(2025, 9, 10), contractual_interest=5_000)
    late = date(2025, 9, 25)
    cancelled = _booked(_booked(base, late, late_interest=100), late, late_interest=-100)
    for facts in (base, cancelled):
        result = _run(facts, date(2025, 10, 1))
        [paid] = result.cash
        assert [(x.component, x.amount_minor) for x in paid.lines] == [
            ("contractual_interest", 2_123),
            ("legal_interest", 7_877),
        ]
        assert _starts(result) == [date(2025, 9, 5)]


def test_a_payment_taken_back_since_the_day_read_is_read_to_the_cent() -> None:
    """Accelerated on 2025-10-10. 234,84 € paid of #30, then 234,86 €, taken back whole on
    2025-10-20: one cent of #30 is unpaid, one loan in the file or two. #30's 234,85 € taken back
    on that day and allocated again whole: #31 is the first unpaid."""
    acceleration = f.Event("DT", "acceleration", date(2025, 10, 10), source="tape")
    back, through = date(2025, 10, 20), date(2025, 11, 1)
    cash = (_pay(1, date(2025, 9, 5), 23_484), _pay(2, date(2025, 10, 5), 23_486, returned=back))
    facts = consumer(events=(acceleration,), cash=cash)
    assert _starts(_run(facts, through)) == [date(2025, 9, 5)]
    two = replace(_two(facts), cash=tuple(replace(c, designation=("L-1",)) for c in cash))
    assert _starts(_run(two, through)) == [date(2025, 9, 5)] * 2
    paid = replace(_pay(1, date(2025, 9, 5), 23_485, returned=back), payment_id="P-1")
    left = replace(paid, id="VIR-3", date=back, again=True, returned_on=None)
    assert _starts(_run(replace(facts, cash=(paid, left)), through)) == [date(2025, 10, 5)]


def test_a_correction_of_the_capital_takes_nothing_off_the_next_interest() -> None:
    """#30 paid on its day, 213,63 € of capital booked on 2025-09-20: #30's 213,62 € and one cent of
    #29's, beside #31's 234,85 € due since, its interest whole."""
    paid = consumer(events=QUIET, cash=(_pay(1, date(2025, 9, 5), 23_485),))
    for booked, first in ((21_362, 9), (21_363, 8)):
        facts = _booked(paid, date(2025, 9, 20), principal=booked)
        assert _starts(_run(facts, date(2025, 10, 25))) == [date(2025, first, 5)]


def test_as_one_sum_an_instalment_carries_what_a_credit_left_of_its_interest() -> None:
    """10,00 € of the contract's interest credited by our opening, 10,00 € of late interest owed:
    #30 carries 213,62 + 21,23 - 10,00 = 224,85 €, the other 10,00 € are #29's. #31 suspended, or of
    an interest alone that the client does not claim, and #30 paid, one cent of late interest booked
    on 2025-10-20 is #30's."""
    base = consumer(events=QUIET)
    facts = _booked(base, base.servicing_start, contractual_interest=-1_000, late_interest=1_000)
    assert _starts(_run(facts, date(2025, 9, 25))) == [date(2025, 8, 5)]
    claims = ("contractual_interest", "late_interest")
    for interest, claimed, amount in ((0, claims, 23_485), (2_017, claims[1:], 21_362)):
        cash = (_pay(1, date(2025, 9, 5), amount),)
        paid = replace(
            consumer(events=QUIET, cash=cash, claimed=claimed), schedule=_paused(interest)
        )
        assert _starts(_run(paid, date(2025, 10, 25))) == []
        facts = _booked(paid, date(2025, 10, 20), late_interest=1)
        assert _starts(_run(facts, date(2025, 10, 25))) == [date(2025, 9, 5)]


def test_a_credit_taken_back_leaves_each_instalment_its_own_interest() -> None:
    """new:an-interest-credit-taken-back-gives-an-instalment-more-than-its-own. 10,00 € of capital
    more than the table, #29's, and #30 unpaid. 50,00 € of the contract's interest credited by our
    opening and booked back on 2025-08-25 leave the same 4 256,66 + 21,23 €, so the same start; so
    do 30,00 € booked back, 20,00 € of credit left."""
    base = consumer(principal=425_666, events=QUIET)
    opened = _booked(base, base.servicing_start, contractual_interest=-5_000)
    for back in (0, 5_000, 3_000):
        facts = _booked(opened, date(2025, 8, 25), contractual_interest=back) if back else base
        assert _starts(_run(facts, date(2025, 9, 10))) == [date(2025, 8, 5)], back


def test_an_opening_credit_covers_an_instalment_due_the_day_after_our_start() -> None:
    """Our start is the eve of #30: a credit of 21,23 € of the contract's interest covers
    #30's, so 10,00 € of capital more than the table are #29's, #30's capital unpaid beside them."""
    facts = consumer(start=date(2025, 9, 4), principal=425_666, events=QUIET)
    for credit in (0, 2_123):
        opened = _booked(facts, facts.servicing_start, contractual_interest=-credit)
        assert _starts(_run(opened, date(2025, 9, 20))) == [date(2025, 8, 5)], credit


def test_what_falls_on_the_restart_s_own_day_is_read_after_it() -> None:
    """Example 1's contract table, our start on 2024-03-20, nothing paid since: #13 of 2024-04-05,
    whose last day is 2026-04-05. A rescheduling of that day, when #37 falls due, comes while the
    forclusion runs: its table not recorded, the start is kept. One of 2026-03-20 too, whatever is
    paid, taken back by the bank or corrected that day."""
    loan = consumer(start=date(2024, 3, 20), principal=LINES[11].crd_after_minor, events=QUIET)
    last_day, before, through = date(2026, 4, 5), date(2026, 3, 20), date(2026, 6, 30)
    result = _run(_rebuilt(replace(loan, events=(_resched(last_day),))), through)
    assert _starts(result) == [date(2024, 4, 5)]
    assert _detail(result, "forclusion_restart_unread") == [
        (last_day, "rescheduling:not_recorded:kept")
    ]
    base = _rebuilt(replace(loan, events=(_resched(before),)))
    for facts in (
        replace(base, cash=(_pay(1, before, 1_000),)),
        replace(base, cash=(_pay(1, date(2026, 3, 1), 1_000, returned=before),)),
        _booked(base, before, principal=-1),
    ):
        assert _detail(_run(facts, through), "forclusion_restart_unread") == [
            (before, "rescheduling:not_recorded:kept")
        ]


def test_what_the_bank_left_of_a_payment_is_read_the_same_on_a_correction_s_day() -> None:
    """#30's 234,85 €, paid on its day, the bank taking back all but 100,00 € of it on 2025-10-10:
    of what it left, 12,00 € pay the late interest a correction added on 2025-09-20, 88,00 € the
    instalments. 146,85 € of #30 are unpaid, and #31: #30 is the first. The 12,00 € read on that day
    as of the instalments, not at the end, the sums unpaid were 12,00 € more than the instalments
    could owe, and the start the contract's first instalment, 2023-04-05."""
    paid = _pay(1, date(2025, 9, 5), 23_485, returned=date(2025, 10, 10))
    paid = replace(paid, payment_id="P-1")
    left = replace(paid, id="VIR-2", date=date(2025, 10, 10), amount_minor=10_000, again=True)
    left = replace(left, returned_on=None)
    facts = consumer(events=QUIET, cash=(paid, left))
    for late in (0, 1_200):
        given = _booked(facts, date(2025, 9, 20), late_interest=late) if late else facts
        for through in (date(2025, 10, 10), date(2025, 10, 15)):  # that very day too
            result = _run(given, through)
            assert [
                sum(x.amount_minor for x in r.lines if x.component == "late_interest")
                for r in result.cash
            ] == [0, late]
            assert _forclusion(result) == (date(2025, 9, 5), date(2027, 9, 5)), late


def test_a_returned_payment_never_names_an_instalment_that_owed_nothing() -> None:
    """Our opening owes 45,65 € of interest, #28's 23,35 € and #29's 22,30 €, the latter covered by
    as much capital paid ahead of the table: the 23,35 € paid on 2025-09-01, returned after the
    acceleration, had paid #28 (2025-07-05) alone, and #30 was the next unpaid."""
    facts = consumer(
        principal=424_666 - 2_230,
        cash=[_pay(1, date(2025, 9, 1), 2_335, returned=date(2026, 1, 15))],
    )
    result = _run(_declared(facts, 4_565), date(2026, 3, 10))
    assert _forclusion(result) == (date(2025, 7, 5), date(2027, 7, 5))
    assert _detail(result, "forclusion_returned_payment") == [
        (date(2025, 7, 5), "2025-09-01:2026-01-15")
    ]


def test_a_returned_payment_names_an_instalment_due_on_the_reading_day() -> None:
    """The same, accelerated on 2025-10-06: read the day before, the day #31 falls due."""
    cash = [_pay(1, date(2025, 10, 5), 46_970, returned=date(2026, 1, 15))]
    accelerated = (f.Event("DT", "acceleration", date(2025, 10, 6)),)
    result = _run(consumer(cash=cash, events=accelerated), date(2026, 3, 10))
    assert _detail(result, "forclusion_returned_payment") == [
        (date(2025, 9, 5), "2025-10-05:2026-01-15:2025-10-05")
    ]


def test_a_returned_payment_after_a_restart_names_the_instalments_of_its_table() -> None:
    """The contract of 2024-06-01 rescheduled on 2025-09-20: on the table due from 2025-10-20
    (188,21 € a month), two instalments paid on 2025-11-20, returned on 2026-02-15, after the
    acceleration: the note names both, the last by what fell due since the restart."""
    accelerated = f.Event("DT", "acceleration", date(2026, 1, 15))
    facts = replace(
        consumer(
            events=(_resched(date(2025, 9, 20)), accelerated),
            cash=[_pay(1, date(2025, 11, 20), 37_642, returned=date(2026, 2, 15))],
        ),
        schedule=_restart_table(date(2025, 10, 20)),
        contract_date=date(2024, 6, 1),
    )
    result = _run(facts, date(2026, 3, 10))
    assert _forclusion(result) == (date(2025, 10, 20), date(2027, 10, 20))
    assert _detail(result, "forclusion_returned_payment") == [
        (date(2025, 10, 20), "2025-11-20:2026-02-15:2025-11-20")
    ]


@pytest.mark.parametrize("cut", [1, 10_000, 23_484, 23_485, 30_000, 46_969])
def test_a_returned_payment_allocated_in_steps_is_noted_once(cut: int) -> None:
    """On M3b-3's final head: a payment is one, whatever its allocations. The same 469,70 €
    allocated in two steps, returned together: one note, #30 to #31, as whole — on ada067f one an
    allocation, « […] sur laquelle s'imputait le paiement […] » twice. A payment kept pays #32 on
    2025-11-05, whichever way the first was allocated."""

    def read(*amounts: int) -> tuple[object, object]:
        cash = [
            f.CashEvent(
                f"VIR-1-{k}",
                date(2025, 10, 5),
                amount,
                returned_on=date(2026, 1, 15),
                booking=date(2025, 10, 5),
                payment_id="VIR-1",
                order=str(k),
            )
            for k, amount in enumerate(amounts)
        ]
        kept = _pay(2, date(2025, 11, 5), 23_485)
        result = _run(consumer(cash=[*cash, kept]), date(2026, 3, 10))
        return _forclusion(result), _detail(result, "forclusion_returned_payment")

    assert read(46_970) == read(cut, 46_970 - cut)
    assert read(46_970)[1] == [(date(2025, 9, 5), "2025-10-05:2026-01-15:2025-10-05")]


def test_a_returned_payment_allocated_in_steps_paid_what_was_corrected_between_them() -> None:
    """469,70 € credited on 2025-09-10, #30's 234,85 € allocated that day and #31's on 2025-10-20,
    taken back together after the acceleration. One cent of capital booked by the last step is
    #29's, beside #30 and #31 unpaid without it: the payment paid it too. Booked after, it is none
    of what it paid."""
    acceleration = f.Event("DT", "acceleration", date(2025, 10, 28), source="tape")
    first = replace(_pay(1, date(2025, 9, 10), 23_485, date(2025, 11, 2)), payment_id="P-1")
    then = replace(first, id="VIR-1B", date=date(2025, 10, 20))
    base = consumer(events=(acceleration,), cash=(first, then))
    for day, month in ((9, 8), (15, 8), (20, 8), (21, 9)):
        result = _run(_booked(base, date(2025, 10, day), principal=1), date(2025, 11, 4))
        assert _starts(result) == [date(2025, 8, 5)]
        assert _detail(result, "forclusion_returned_payment") == [
            (date(2025, month, 5), "2025-09-10:2025-11-02:2025-10-05")
        ], day


def test_a_step_that_paid_nothing_does_not_date_what_a_payment_paid() -> None:
    """#30 paid on 2025-09-10; 10,00 € of capital booked on 2025-10-01, paid with #31 on 2025-10-06
    by another; 50,00 € more of the first payment, allocated on 2025-10-20, found nothing due. It
    paid #30 alone, none of the sum booked after it."""
    acceleration = f.Event("DT", "acceleration", date(2025, 10, 28), source="tape")
    one = _pay(1, date(2025, 9, 10), 23_485, returned=date(2025, 11, 2))
    one = replace(one, payment_id="P-1")
    rest = replace(one, id="VIR-1b", date=date(2025, 10, 20), amount_minor=5_000)
    base = consumer(events=(acceleration,), cash=(one, _pay(2, date(2025, 10, 6), 24_485), rest))
    result = _run(_booked(base, date(2025, 10, 1), principal=1_000), date(2025, 11, 4))
    assert [x.amount_minor for r in result.cash if r.cash_id == rest.id for x in r.lines] == []
    assert _detail(result, "forclusion_returned_payment") == [
        (date(2025, 9, 5), "2025-09-10:2025-11-02")
    ]


@pytest.mark.parametrize("cut", [1, 23_485, 46_969])
def test_a_later_payment_allocated_in_steps_is_one_beside_a_returned_one(cut: int) -> None:
    """The payments after a returned one are taken whole too (mutant T1: their first allocation
    alone): 469,70 € of 2025-10-05, returned, had paid #30 and #31 whatever the steps in which the
    469,70 € kept of 2025-12-05 (#32, #33) are allocated; the rest of those read as paid before it
    would name #31 as its first instalment."""
    returned = _pay(1, date(2025, 10, 5), 46_970, returned=date(2026, 1, 15))

    def read(*amounts: int) -> tuple[object, object]:
        kept = [
            replace(
                _pay(2, date(2025, 12, 5), x), id=f"VIR-2-{k}", payment_id="VIR-2", order=f"2{k}"
            )
            for k, x in enumerate(amounts)
        ]
        result = _run(consumer(cash=[returned, *kept]), date(2026, 3, 10))
        return _forclusion(result), _detail(result, "forclusion_returned_payment")

    whole = read(46_970)
    assert whole[1] == [(date(2025, 9, 5), "2025-10-05:2026-01-15:2025-10-05")]
    assert read(cut, 46_970 - cut) == whole


def _in_part(
    booked: date,
    amount: int,
    *takes: tuple[date, int],
    again: tuple[int, ...] | None = None,
    left: bool = True,
) -> list[f.CashEvent]:
    """A bank payment as the loader gives it: `amount` booked on `booked`, the bank leaving of it,
    from the day of each of `takes`, that sum — allocated again that day (`again`: other sums, the
    rest waiting or put on another file; 0: none)."""
    days = [booked, *(day for day, _left in takes)]
    amounts = [amount, *(again if again is not None else (x for _day, x in takes))]
    return [
        f.CashEvent(
            f"P-{k}",
            day,
            x,
            order=f"1{2 * k}",
            booking=booked,
            payment_id="P",
            again=k > 0,
            returned_on=back,
            ended=f"1{2 * k + 1}" if back else "",
            left=((booked, amount), *takes) if left else (),
        )
        for k, (day, x, back) in enumerate(zip(days, amounts, [*days[1:], None], strict=True))
        if x
    ]


def _part_file(cash: list[f.CashEvent], accelerated: date = date(2025, 10, 3)) -> f.Facts:
    """The notice of 2025-09-10 (15 days) claims 288,19 € of an opening of 4 300,00 €: 53,34 € of
    #29 (2025-08-05), #30's 234,85 € (2025-09-05)."""
    return consumer(principal=430_000, events=loan_events(NOTICED, accelerated), cash=cash)


NOTICED, TAKEN = date(2025, 9, 10), date(2025, 10, 10)


@pytest.mark.parametrize("left", [True, False])
@pytest.mark.parametrize(
    ("kept", "start", "noted"),
    [
        (28_818, date(2025, 9, 5), [(date(2025, 9, 5), "2025-09-20:2025-10-10::part")]),
        # what is left pays the oldest first: #29's 53,34 € whole, or a cent short
        (5_334, date(2025, 9, 5), [(date(2025, 9, 5), "2025-09-20:2025-10-10::part")]),
        (5_333, date(2025, 8, 5), [(date(2025, 8, 5), "2025-09-20:2025-10-10:2025-09-05:part")]),
        (0, date(2025, 8, 5), [(date(2025, 8, 5), "2025-09-20:2025-10-10:2025-09-05")]),
    ],
)
def test_a_payment_the_bank_took_back_in_part_paid_what_it_left(
    kept: int, start: date, noted: list[tuple[date, str]], *, left: bool
) -> None:
    """new:forclusion-reads-a-partly-returned-payment-as-never-paid: 288,19 € of 2025-09-20, the
    bank leaving `kept` of them on 2025-10-10, allocated again that day. Accelerated on 2025-10-03,
    before the return: what it left was credited on 2025-09-20 and never left our account, so it
    paid its instalments from that day; only the part taken back never did. 3486aae read none of
    it: 2025-08-05 whatever was left. The note names what that part bore on, as a part — as the
    loader gives the payment (`CashEvent.left`) or as a case written by hand shows it."""
    cash = _in_part(date(2025, 9, 20), 28_819, (TAKEN, kept), left=left)
    result = _run(_part_file(cash), date(2026, 3, 10))
    assert _forclusion(result) == (start, start.replace(year=2027))
    assert _detail(result, "forclusion_returned_payment") == noted


def test_a_part_left_that_the_loan_no_longer_has_never_paid_it() -> None:
    """The bank left 288,18 € of 288,19 €: none, then 53,33 € of it, allocated again on the loan
    (the rest waits, or pays another debt). What the loan has not is read as never paid on it (the
    earlier date, claims less) and the note still says a part — the payment itself was not
    returned —, from what the loader gives of it or from the money waiting."""
    waits = f.PendingMoney("P", "partially_allocated", 28_818, date(2025, 9, 20))

    def read(cash: list[f.CashEvent], *pending: f.PendingMoney) -> tuple[object, object]:
        facts = replace(_part_file(cash), pending=pending)
        result = _run(facts, date(2026, 3, 10))
        return _forclusion(result), _detail(result, "forclusion_returned_payment")

    def again(amount: int, *, left: bool = True) -> list[f.CashEvent]:
        return _in_part(date(2025, 9, 20), 28_819, (TAKEN, 28_818), again=(amount,), left=left)

    part = (
        (date(2025, 8, 5), date(2027, 8, 5)),
        [(date(2025, 8, 5), "2025-09-20:2025-10-10:2025-09-05:part")],
    )
    assert read(again(0)) == part
    assert read(again(5_333)) == part
    assert read(again(5_334))[0] == (date(2025, 9, 5), date(2027, 9, 5))
    assert read(again(0, left=False), waits) == part
    # returned whole, then found not to have been: all of it is left, and waits
    [first] = _in_part(date(2025, 9, 20), 28_819)
    assert read([replace(first, returned_on=TAKEN, ended="11")]) == part


def test_a_payment_allocated_again_on_another_sum_still_paid_the_instalment_of_its_day() -> None:
    """100,00 € of 2025-09-20 do not settle the notice's 288,19 €: accelerated on 2025-10-03, the
    indemnity and the late interest due since. The bank leaves 99,99 € on 2025-10-10, which pay
    those first (the waterfall of that day): on 2025-09-20 none was due, so they paid #29's
    53,34 € and part of #30, which dates the incident. A cent under #29's 53,34 €: #29."""
    for kept, start in ((9_999, date(2025, 9, 5)), (5_333, date(2025, 8, 5))):
        cash = _in_part(date(2025, 9, 20), 10_000, (TAKEN, kept))
        result = _run(_part_file(cash), date(2026, 3, 10))
        assert [c.component for c in result.charges] == ["statutory_indemnity"]
        assert {x.component for r in result.cash[1:] for x in r.lines} > {"statutory_indemnity"}
        assert _forclusion(result) == (start, start.replace(year=2027)), kept


def test_a_payment_allocated_again_counts_for_what_the_loan_had_that_day() -> None:
    """288,19 € of 2025-09-20, 50,00 € of them on the loan, the rest waiting; the bank takes a cent
    back and the 288,18 € left are all put on the loan. On the day read, 2025-10-02, the loan had
    50,00 € of them: read so (the earlier date, claims less), as money waiting is in no reading.
    It lost nothing: no note."""
    first, again = _in_part(date(2025, 9, 20), 28_819, (TAKEN, 28_818))
    cash = [replace(first, amount_minor=5_000), again]
    result = _run(_part_file(cash), date(2026, 3, 10))
    assert _forclusion(result) == (date(2025, 8, 5), date(2027, 8, 5))
    assert _detail(result, "forclusion_returned_payment") == []


@pytest.mark.parametrize("cut", [1, 5_334, 20_000, 28_818])
def test_a_payment_in_steps_taken_back_in_part_is_one(cut: int) -> None:
    """288,19 € of 2025-09-20 allocated in two steps, both returned on 2025-10-10, the bank leaving
    5 333 or 28 818 cents: what is left is the payment's, whichever step it was — the same start and
    the same note as in one."""

    def read(kept: int, *steps: int) -> tuple[object, object]:
        first, again = _in_part(date(2025, 9, 20), 28_819, (TAKEN, kept))
        both = [
            replace(first, id=f"P-0{k}", amount_minor=x, order=f"0{k}", ended=f"1{k}")
            for k, x in enumerate(steps)
        ]
        result = _run(_part_file([*both, again]), date(2026, 3, 10))
        return _forclusion(result), _detail(result, "forclusion_returned_payment")

    for kept, start in ((5_333, date(2025, 8, 5)), (28_818, date(2025, 9, 5))):
        assert read(kept, cut, 28_819 - cut) == read(kept, 28_819), kept
        assert read(kept, 28_819)[0] == (start, start.replace(year=2027))


def test_a_payment_not_yet_credited_paid_nothing_whatever_the_bank_left() -> None:
    """A transfer valued on 2025-10-01, counted from it, booked on 2025-10-04, after the day read
    (2025-10-02): it had paid nothing by then (the credit pays, not the value date), so what the
    bank left of it on 2025-10-10 did not either: #29, and no note."""
    first, again = _in_part(date(2025, 10, 4), 28_819, (TAKEN, 28_818))
    cash = [replace(first, date=date(2025, 10, 1), value=date(2025, 10, 1)), again]
    result = _run(_part_file(cash), date(2026, 3, 10))
    assert _forclusion(result) == (date(2025, 8, 5), date(2027, 8, 5))
    assert _detail(result, "forclusion_returned_payment") == []


def test_a_payment_returned_on_the_reading_day_is_not_noted_beside_another() -> None:
    """Survivor V24 (`< at`): the incident is read on 2025-10-02. 100,00 € of 2025-09-20 returned
    that very day are unpaid in the balances already: only the 288,19 € of 2025-09-22, returned on
    2025-10-10, are noted. And of one payment the bank took back in part on that day, then again,
    the return after it is named, never the one of the day."""
    cash = [
        _pay(1, date(2025, 9, 20), 10_000, returned=date(2025, 10, 2)),
        _pay(2, date(2025, 9, 22), 28_819, returned=TAKEN),
    ]
    result = _run(_part_file(cash), date(2026, 3, 10))
    assert _forclusion(result) == (date(2025, 8, 5), date(2027, 8, 5))
    assert _detail(result, "forclusion_returned_payment") == [
        (date(2025, 8, 5), "2025-09-22:2025-10-10:2025-09-05")
    ]
    twice = _in_part(date(2025, 9, 20), 28_819, (date(2025, 10, 2), 28_818), (TAKEN, 5_333))
    result = _run(_part_file(twice), date(2026, 3, 10))
    assert _detail(result, "forclusion_returned_payment") == [
        (date(2025, 8, 5), "2025-09-20:2025-10-10:2025-09-05:part")
    ]


def test_a_payment_taken_back_in_several_times_says_so() -> None:
    """288,19 € of 2025-09-20: the bank leaves 288,18 € on 2025-10-10, then nothing on 2025-10-20.
    Never « rejeté ou repris le 10/10/2025 », when a cent was: from the first of the days
    (`steps`). Accelerated between the two, the payment is read from what 2025-10-10 left. Through
    2025-10-15, the second is not known: a part."""
    cash = _in_part(date(2025, 9, 20), 28_819, (TAKEN, 28_818), (date(2025, 10, 20), 0))
    for accelerated in (date(2025, 10, 3), date(2025, 10, 16)):
        result = _run(_part_file(cash, accelerated), date(2026, 3, 10))
        assert _forclusion(result) == (date(2025, 8, 5), date(2027, 8, 5))
        assert _detail(result, "forclusion_returned_payment") == [
            (date(2025, 8, 5), "2025-09-20:2025-10-10:2025-09-05:steps")
        ], accelerated
    result = _run(_part_file(cash), date(2025, 10, 15))
    assert _forclusion(result) == (date(2025, 9, 5), date(2027, 9, 5))
    assert _detail(result, "forclusion_returned_payment") == [
        (date(2025, 9, 5), "2025-09-20:2025-10-10::part")
    ]


def test_a_payment_allocated_again_whole_on_the_loan_moves_nothing() -> None:
    """500,00 € of 2025-09-20, 288,19 € of them on the loan; the bank takes 100,00 € back, 288,19 €
    of the 400,00 € left are put on it again: the loan lost nothing, no instalment is said unpaid by
    it, though another payment returned whole moves the date (3486aae noted it)."""
    first, again = _in_part(date(2025, 9, 20), 50_000, (TAKEN, 40_000), again=(28_819,))
    first = replace(first, amount_minor=28_819)
    other = _pay(2, date(2025, 10, 5), 23_485, returned=date(2026, 1, 15))
    facts = _part_file([first, other, again], date(2025, 10, 8))
    result = _run(facts, date(2026, 3, 10))
    assert _forclusion(result) == (date(2025, 10, 5), date(2027, 10, 5))
    assert _detail(result, "forclusion_returned_payment") == [
        (date(2025, 10, 5), "2025-10-05:2026-01-15")
    ]


def _frozen(facts: f.Facts, day: date, kind: str = "surendettement_measures") -> f.Facts:
    """`facts` hors calcul from `day`."""
    return replace(facts, events=(*facts.events, f.Event("HC", kind, day)))


@pytest.mark.parametrize("kind", ["surendettement_measures", "judgment"])
@pytest.mark.parametrize("frozen", [date(2025, 10, 5), TAKEN, date(2025, 10, 11)])
def test_what_the_bank_left_is_read_on_a_file_hors_calcul_by_then(frozen: date, kind: str) -> None:
    """new:part-left-on-a-file-hors-calcul-still-read-as-never-paid: the file hors calcul from
    2025-10-05, from the return's own day or from its morrow. The calculation imputes nothing dated
    from then, so not what is allocated again of the part the bank left; but the file has it, on
    its only debt: read as on a file still computed. On 3007952, #29 and « […] qui n'est plus
    imputée sur ce prêt » of all of it, but from the morrow. What was given back since never paid;
    what is dated after the day of the calculation is not there yet."""

    def read(
        through: date,
        *takes: tuple[date, int],
        again: tuple[int, ...] | None = None,
        other: int = 0,
    ) -> object:
        cash = _in_part(date(2025, 9, 20), 28_819, *takes, again=again)
        cash += [_pay(9, date(2025, 10, 20), other)] if other else []
        result = _run(_frozen(_part_file(cash), frozen, kind), through)
        assert result.frozen_from == (frozen if frozen <= through else None)
        return _forclusion(result), _detail(result, "forclusion_returned_payment")

    def part(start: date, detail: str) -> object:
        return (start, start.replace(year=2027)), [(start, f"2025-09-20:2025-10-10:{detail}")]

    first, second, end = date(2025, 8, 5), date(2025, 9, 5), date(2026, 3, 10)
    again = date(2025, 10, 20)
    assert read(end, (TAKEN, 28_818)) == part(second, ":part")
    assert read(end, (TAKEN, 5_334)) == part(second, ":part")
    assert read(end, (TAKEN, 5_333)) == part(first, "2025-09-05:part")
    # left, but waiting: no debt of the file has it
    assert read(end, (TAKEN, 28_818), again=(0,)) == part(first, "2025-09-05:part")
    # nor does another payment, made since, stand for it
    assert read(end, (TAKEN, 28_818), again=(0,), other=28_818) == part(first, "2025-09-05:part")
    # given back since; before that day, still there; the 53,33 € left then, not there before it
    assert read(end, (TAKEN, 28_818), (again, 0)) == part(first, "2025-09-05:steps")
    assert read(date(2025, 10, 15), (TAKEN, 28_818), (again, 0)) == part(second, ":part")
    assert read(end, (TAKEN, 28_818), (again, 5_333)) == part(first, "2025-09-05:part")
    assert read(date(2025, 10, 15), (TAKEN, 5_000), (again, 400)) == part(first, "2025-09-05:part")
    # calculated on the very day it is allocated again, or given back (survivors Y03, Y04)
    assert read(TAKEN, (TAKEN, 28_818)) == part(second, ":part")
    assert read(again, (TAKEN, 28_818), (again, 0)) == part(first, "2025-09-05:steps")


@pytest.mark.parametrize("frozen", [None, date(2025, 10, 5), date(2025, 10, 15)])
def test_what_is_left_before_and_after_a_file_is_hors_calcul_is_added(frozen: date | None) -> None:
    """Survivor Y01 (the larger of the two sums alone): 288,19 € of 2025-09-20, the bank leaves
    100,00 € on 2025-10-10, 50,00 € of them allocated again that day, 50,00 € refunded and come back
    on 2025-10-25. The file hors calcul from 2025-10-15, one is imputed and not the other: together
    they pay the 53,34 € of #29, as on a file hors calcul from 2025-10-05 or still computed."""
    cash = _in_part(date(2025, 9, 20), 28_819, (TAKEN, 10_000), again=(5_000,))
    cash.append(replace(cash[-1], id="P-2", date=date(2025, 10, 25), order="15"))
    facts = _part_file(cash)
    result = _run(_frozen(facts, frozen) if frozen else facts, date(2026, 3, 10))
    assert _forclusion(result) == (date(2025, 9, 5), date(2027, 9, 5))


@pytest.mark.parametrize("name", ["FEE", "Z-FEE"])
def test_the_debt_a_part_left_pays_on_a_file_hors_calcul_is_not_read_among_several(
    name: str,
) -> None:
    """The same beside a fee of 100,00 €: the calculation imputes none of the 288,18 € allocated
    again from the day the file is hors calcul, so it does not say which debt they pay. The earlier
    date is kept (claims less) and the note says so (`unread`), never that they are no longer on the
    loan; still a part where none of it is allocated, or where the file is computed."""
    fee = f.Item(name, "other", date(2025, 9, 1))

    def read(cash: list[f.CashEvent], frozen: date) -> object:
        facts = _part_file(cash)
        facts = replace(
            facts,
            items=(*facts.items, fee),
            deltas=(*facts.deltas, f.Delta(name, "other_balances", facts.servicing_start, 10_000)),
        )
        result = _run(_frozen(facts, frozen), date(2026, 3, 10))
        start = {x.item_id: x.start for x in result.limitation}["L-1"]
        return start, _detail(result, "forclusion_returned_payment")

    def paid(*again: int) -> list[f.CashEvent]:
        cash = _in_part(date(2025, 9, 20), 28_819, (TAKEN, 28_818), again=again or None)
        return [replace(c, designation=("L-1",)) if c.id == "P-0" else c for c in cash]

    whole = date(2025, 8, 5), [(date(2025, 8, 5), "2025-09-20:2025-10-10:2025-09-05:unread")]
    part = date(2025, 8, 5), [(date(2025, 8, 5), "2025-09-20:2025-10-10:2025-09-05:part")]
    assert read(paid(), date(2025, 10, 5)) == whole
    assert read(paid(0), date(2025, 10, 5)) == part
    named = [replace(c, designation=("L-1",)) for c in paid()]
    kept = date(2025, 9, 5), [(date(2025, 9, 5), "2025-09-20:2025-10-10::part")]
    assert read(named, date(2025, 10, 11)) == kept


@pytest.mark.parametrize("frozen", [None, date(2025, 10, 5)])
def test_a_part_left_allocated_again_in_two_steps_is_one(frozen: date | None) -> None:
    """Survivor (b) (the last step alone counted): the 288,18 € left are allocated again as 280,00
    then 8,18 €: all of them paid the instalments, as in one; on a file hors calcul too."""
    first, again = _in_part(date(2025, 9, 20), 28_819, (TAKEN, 28_818))
    steps = [
        replace(again, id=f"P-1{k}", amount_minor=x, order=f"2{k}")
        for k, x in enumerate((28_000, 818))
    ]
    facts = _part_file([first, *steps])
    result = _run(_frozen(facts, frozen) if frozen else facts, date(2026, 3, 10))
    assert _forclusion(result) == (date(2025, 9, 5), date(2027, 9, 5))
    assert _detail(result, "forclusion_returned_payment") == [
        (date(2025, 9, 5), "2025-09-20:2025-10-10::part")
    ]


def test_a_returned_payment_moves_the_start_of_the_loan_it_paid_alone() -> None:
    """Survivor (a) (every line of the payment counted): 288,19 € of 2025-09-20 naming L-1, returned
    after both loans' acceleration. L-1, 53,34 € of #29 unpaid at our start, runs from #29; L-2,
    whose #30 alone is unpaid, from #30: what the payment paid on L-1 is none of its arrears."""
    paid = replace(_pay(1, date(2025, 9, 20), 28_819, returned=TAKEN), designation=("L-1",))
    facts = _two_loans(_part_file([paid]), "L-2")
    deltas = tuple(
        replace(d, amount_minor=424_666) if d.item_id == "L-2" else d for d in facts.deltas
    )
    result = _run(replace(facts, deltas=deltas), date(2026, 3, 10))
    assert {x.item_id: x.start for x in result.limitation} == {
        "L-1": date(2025, 8, 5),
        "L-2": date(2025, 9, 5),
    }
    assert [(n.item_id, n.date, n.detail) for n in result.notes if "returned" in n.code] == [
        ("L-1", date(2025, 8, 5), "2025-09-20:2025-10-10:2025-09-05")
    ]


def test_two_returned_payments_that_move_the_start_only_together_are_both_noted() -> None:
    """Survivor (c) (the first instalment with and without the payment compared, never what is
    unpaid): of the 288,19 € due, 150,00 € then 120,00 € are paid, 18,19 € of #30 are not. Either
    payment returned alone leaves #30 the first unpaid; both, #29: each is noted, on what it had
    paid — #29's 53,34 € and part of #30, then part of #30."""
    first, second = (date(2025, 9, 20), 15_000), (date(2025, 9, 22), 12_000)

    def read(*back: bool) -> object:
        cash = [
            _pay(k, day, amount, returned=TAKEN if gone else None)
            for k, ((day, amount), gone) in enumerate(zip((first, second), back, strict=True), 1)
        ]
        result = _run(_part_file(cash), date(2026, 3, 10))
        return _forclusion(result), _detail(result, "forclusion_returned_payment")

    for alone in (read(False, False), read(True, False), read(False, True)):
        assert alone == ((date(2025, 9, 5), date(2027, 9, 5)), [])
    assert read(True, True) == (
        (date(2025, 8, 5), date(2027, 8, 5)),
        [
            (date(2025, 8, 5), "2025-09-20:2025-10-10:2025-09-05"),
            (date(2025, 9, 5), "2025-09-22:2025-10-10"),
        ],
    )


def test_a_direct_payment_returned_whole_beside_another_waiting_is_no_part() -> None:
    """Survivor (d) (the file's first money waiting read as this payment's): the loader gives a
    direct payment no history. 288,19 € paid to the client on 2025-09-20 and returned whole on
    2025-10-10, a bank payment of 100,00 € waiting: never « repris en partie »."""
    paid = _pay(1, date(2025, 9, 20), 28_819, returned=TAKEN)
    paid = replace(paid, kind="direct_payment", booking=None)
    waits = f.PendingMoney("Q", "matched", 10_000, date(2025, 11, 3))
    result = _run(replace(_part_file([paid]), pending=(waits,)), date(2026, 3, 10))
    assert _forclusion(result) == (date(2025, 8, 5), date(2027, 8, 5))
    assert _detail(result, "forclusion_returned_payment") == [
        (date(2025, 8, 5), "2025-09-20:2025-10-10:2025-09-05")
    ]


@settings(max_examples=150, deadline=None)
@given(
    amount=st.integers(1, 28_819),
    lefts=st.lists(st.integers(0, 28_818), min_size=1, max_size=3),
    booked=st.integers(0, 25),
    before=st.integers(0, 28_818),
    wait=st.integers(1, 120),
)
def test_the_start_is_the_one_of_what_the_bank_left(
    amount: int, lefts: list[int], booked: int, before: int, wait: int
) -> None:
    """Whatever the bank took back of a payment and in how many times: the forclusion starts as if
    the debtor had paid, that day, only what is left at last — read before the returns, between
    them or after them. No sum past what the notice claims (288,19 €): a remainder allocated again
    later would pay a later instalment."""
    day = date(2025, 9, 6) + timedelta(days=booked)
    kept = [x for x in sorted({*lefts}, reverse=True) if x < amount]
    takes = [(TAKEN + timedelta(days=wait * k), x) for k, x in enumerate(kept)]
    other = [_pay(9, date(2025, 9, 5), min(before, 28_819 - amount))]

    def start(cash: list[f.CashEvent], accelerated: date) -> object:
        facts = _part_file([*(c for c in other if c.amount_minor), *cash], accelerated)
        return _forclusion(_run(facts, date(2026, 12, 1)))

    rest = kept[-1] if kept else amount
    for accelerated in (date(2025, 10, 3), date(2025, 10, 30)):
        assert start(_in_part(day, amount, *takes), accelerated) == start(
            _in_part(day, rest) if rest else [], accelerated
        )


def test_a_returned_payment_that_moves_nothing_is_not_noted() -> None:
    """Survivor V12: 100,00 € paid on 2025-09-05 and returned after the acceleration paid part of
    #30 only: #30 is the incident whether it counts or not, so the card says nothing of it."""
    cash = [_pay(1, date(2025, 9, 5), 10_000, returned=date(2026, 1, 15))]
    result = _run(consumer(cash=cash), date(2026, 3, 10))
    assert _forclusion(result) == (date(2025, 9, 5), date(2027, 9, 5))
    assert _detail(result, "forclusion_returned_payment") == []


def test_a_returned_payment_made_on_the_reading_day_is_noted() -> None:
    """Survivor V13: the incident is read on 2025-12-09, the day before the acceleration; 234,85 €
    paid that very day and returned on 2026-01-15 paid #30 then (the arrears #31-#33): read as never
    paid, #30 is the incident and the card says why."""
    cash = [_pay(1, date(2025, 12, 9), 23_485, returned=date(2026, 1, 15))]
    result = _run(consumer(cash=cash), date(2026, 3, 10))
    assert _forclusion(result) == (date(2025, 9, 5), date(2027, 9, 5))
    assert _detail(result, "forclusion_returned_payment") == [
        (date(2025, 9, 5), "2025-12-09:2026-01-15")
    ]


def test_a_payment_returned_on_the_reading_day_is_counted_once() -> None:
    """Survivor V2: 234,85 € paid on 2025-09-05 and returned on 2025-12-09, the reading day: the
    return is in that day's balances, never added back a second time (the arrears #30-#33, not one
    instalment more: #30, never #29's 2025-08-05)."""
    cash = [_pay(1, date(2025, 9, 5), 23_485, returned=date(2025, 12, 9))]
    assert _forclusion(_run(consumer(cash=cash), date(2026, 3, 10))) == (
        date(2025, 9, 5),
        date(2027, 9, 5),
    )


def test_a_restart_before_our_start_on_its_own_table_gives_no_date() -> None:
    """new:pre-start-restart-acquisition (founder question 13 a): a rescheduling on 2025-06-20,
    before our start (2025-08-20), its own table recorded (24 months from 2025-07-20); the contract
    of 2023-03-01 was more than two years old then, and the days before it were on the contract's
    table, not recorded: whether the forclusion was acquired before it cannot be read, so no date.
    The contract less than two years old (2023-09-01): it cannot have been, and the forclusion runs
    from #1 of the new table (2025-07-20), the note naming the contract's date."""
    table = tuple(
        sc.rebuild(
            "L-1",
            principal_minor=467_071,
            rate_micro=6_000_000,
            months=24,
            first_due=date(2025, 7, 20),
        )
    )
    facts = replace(
        consumer(events=(_resched(date(2025, 6, 20)),), principal=467_071),
        schedule=table,
    )
    result = _run(facts, date(2025, 12, 31))
    assert _forclusion(result) is None
    assert _detail(result, "forclusion_start_unread") == [
        (date(2025, 6, 20), "rescheduling:not_recorded")
    ]
    assert _detail(result, "forclusion_restart_before_start") == []
    recent = _run(replace(facts, contract_date=date(2023, 9, 1)), date(2025, 12, 31))
    assert _forclusion(recent) == (date(2025, 7, 20), date(2027, 7, 20))
    assert _detail(recent, "forclusion_restart_before_start") == [
        (date(2025, 6, 20), "rescheduling:2023-09-01")
    ]
    assert _detail(recent, "forclusion_start_unread") == []


def test_an_adjustment_s_day_is_read_for_the_acquisition() -> None:
    """Survivor V4: #30-#33 paid on 2026-01-01, then nothing; an adjustment of 2027-10-01 adds those
    939,40 € to the capital owed: read that day as our opening's would be, beside #34 to #48 unpaid,
    it is #30-#33's capital, 860,90 €, and 78,50 € of #29's, whose two years have run (2025-08-05):
    the rescheduling of 2027-10-03 comes after the forclusion is acquired."""
    base = consumer(events=(_resched(date(2027, 10, 3)),), cash=[_pay(1, date(2026, 1, 1), 93_940)])
    facts = replace(
        base, deltas=(*base.deltas, f.Delta("L-1", "principal", date(2027, 10, 1), 93_940))
    )
    result = _run(facts, date(2027, 12, 31))
    assert _detail(result, "forclusion_restart_after_acquired") == [
        (date(2027, 10, 3), "rescheduling:2027-08-05")
    ]
    assert _forclusion(result) == (date(2025, 8, 5), date(2027, 8, 5))


def test_a_replacement_s_day_ends_the_acquisition_reading() -> None:
    """Survivor V5: the seller's tape reports a rescheduling in 2025, so the one ops record on
    2027-04-01 is the second (no restart) but replaces the recorded table; measures on 2027-10-01
    would restart the forclusion unless acquired before them. #30's last day (2027-09-05) falls
    after the replacement: the recorded table cannot say, so no date — never « acquired »."""
    events = (
        _resched(date(2025, 1, 1), source="tape", id="RT"),
        _resched(date(2027, 4, 1)),
        f.Event("MES", "surendettement_measures", date(2027, 10, 1)),
    )
    result = _run(consumer(events=events), date(2027, 12, 31))
    assert _forclusion(result) is None
    assert _detail(result, "forclusion_start_unread") == [
        (date(2027, 10, 1), "surendettement_measures:replaced")
    ]
    assert _detail(result, "forclusion_restart_after_acquired") == []


def test_a_bank_payment_s_booking_day_is_read_for_the_acquisition() -> None:
    """Survivor V6: nothing paid from #30 until a transfer valued 2027-08-01 and booked 2027-08-20
    that pays every instalment: on its booking day, before #30's last day (2027-09-05), the
    forclusion is regularised, never acquired; the rescheduling of 2027-10-01 (its table not
    recorded) leaves no incident to keep."""
    bank = f.CashEvent(
        "VIR-B", date(2027, 8, 1), 600_000, booking=date(2027, 8, 20), value=date(2027, 8, 1)
    )
    result = _run(consumer(events=(_resched(date(2027, 10, 1)),), cash=[bank]), date(2027, 12, 31))
    assert _detail(result, "forclusion_restart_after_acquired") == []
    assert _detail(result, "forclusion_restart_unread") == [
        (date(2027, 10, 1), "rescheduling:not_recorded:none")
    ]
    assert _forclusion(result) is None


def test_an_earlier_uncounted_acceleration_is_never_said_counted() -> None:
    """Survivor V9: an acceleration of 2025-12-01 without a notice (not counted), example 1's
    counted one of 2025-12-10, a rescheduling on 2025-12-05 between them: the note reads the first
    acceleration's state, « not_counted », never the later one's."""
    events = (
        *loan_events(date(2025, 11, 20), date(2025, 12, 10)),
        f.Event("DT-0", "acceleration", date(2025, 12, 1)),
        _resched(date(2025, 12, 5)),
    )
    result = _run(consumer(events=events), date(2026, 3, 10))
    assert _detail(result, "forclusion_restart_after_acceleration") == [
        (date(2025, 12, 5), "rescheduling:2025-12-01:not_counted")
    ]


def test_a_tape_rescheduling_of_the_same_day_is_the_recorded_one() -> None:
    """Survivor V10: the seller's tape and ops report a rescheduling on the same day: one
    rescheduling, the first, never « a second »; recorded, it restarts the forclusion (its table not
    recorded: the earlier start kept, its note)."""
    events = (_resched(date(2025, 10, 20), source="tape", id="RT"), _resched(date(2025, 10, 20)))
    result = _run(consumer(events=events), date(2026, 3, 10))
    assert _detail(result, "forclusion_second_rescheduling") == []
    assert _detail(result, "forclusion_restart_unread") == [
        (date(2025, 10, 20), "rescheduling:not_recorded:kept")
    ]


def test_the_incident_is_read_the_day_before_the_servicing_ends() -> None:
    """Survivor V15: #30 paid on its day, our servicing ends on 2025-10-05 (#31's due date): the
    incident is read on 2025-10-04, when nothing was unpaid — no forclusion date, never #31."""
    facts = replace(
        consumer(events=QUIET, cash=[_pay(1, date(2025, 9, 5), 23_485)]),
        servicing_end=date(2025, 10, 5),
    )
    assert _forclusion(_run(facts, date(2026, 3, 10))) is None


def test_an_acquired_forclusion_runs_from_its_own_incident() -> None:
    """Survivor V20: nothing paid from #30 until everything is paid on 2027-10-01, after #30's last
    day (2027-09-05); a rescheduling on 2027-12-01. The base reading finds no incident (all paid
    then), but the forclusion was acquired before the rescheduling: it runs from #30, never from
    nothing."""
    cash = [_pay(1, date(2027, 10, 1), 600_000)]
    result = _run(consumer(events=(_resched(date(2027, 12, 1)),), cash=cash), date(2028, 3, 1))
    assert _detail(result, "forclusion_restart_after_acquired") == [
        (date(2027, 12, 1), "rescheduling:2027-09-05")
    ]
    assert _forclusion(result) == (date(2025, 9, 5), date(2027, 9, 5))


def test_a_reading_cut_by_the_acceleration_without_an_incident_starts_at_it() -> None:
    """Survivor V25: the first rescheduling (2025-09-20, its table recorded; the contract of
    2023-09-20 less than two years old) paid on each due date until the seller's acceleration of
    2026-01-15: read the day before it, no incident — the acceleration is the start (R312-35's
    termination anchor), never « unread »."""
    paid = [_pay(i, date(2025, 10 + i, 20), 18_821) for i in range(3)]
    acc = f.Event("DT", "acceleration", date(2026, 1, 15), source="tape")
    facts = replace(
        consumer(events=(_resched(date(2025, 9, 20)), acc), cash=paid),
        schedule=_restart_table(date(2025, 10, 20)),
        contract_date=date(2023, 9, 20),
    )
    result = _run(facts, date(2026, 6, 30))
    assert _forclusion(result) == (date(2026, 1, 15), date(2028, 1, 15))
    assert _detail(result, "forclusion_restart_unread") == []
    assert _detail(result, "forclusion_start_unread") == []


def test_a_tape_fact_of_another_loan_is_noted_on_it_only() -> None:
    """Survivor V26: two loans; the seller's tape reports a rescheduling of L-2 only: the note is
    L-2's, never L-1's."""
    base = consumer(events=(_resched(date(2025, 10, 20), source="tape", id="RT"),))
    rt = replace(base.events[0], item_id="L-2")
    second = sc.rebuild(
        "L-2",
        principal_minor=1_000_000,
        rate_micro=6_000_000,
        months=48,
        first_due=date(2023, 4, 5),
    )
    facts = replace(
        base,
        items=(
            *base.items,
            f.Item("L-2", "loan_principal", due_date=None, issue_date=date(2023, 3, 1)),
        ),
        deltas=(*base.deltas, f.Delta("L-2", "principal", base.servicing_start, 424_666)),
        schedule=(*base.schedule, *second),
        events=(rt,),
    )
    result = _run(facts, date(2026, 3, 10))
    assert [(n.item_id, n.date) for n in result.notes if n.code == "forclusion_tape_fact"] == [
        ("L-2", date(2025, 10, 20))
    ]


def test_returned_payments_are_imputed_in_the_order_of_the_days_they_paid() -> None:
    """A transfer valued 2025-09-10 but booked 2025-10-10 (the figures allocate it first, at its
    value date, on #30) and a payment of 2025-10-05 kept: for the forclusion the payment paid #30
    on 2025-10-05 and the transfer #31 on its booking day — returned on 2026-01-15, its note is
    #31's, never #30's (the order the figures allocate them in)."""
    transfer = f.CashEvent(
        "VIR-A",
        date(2025, 9, 10),
        23_485,
        booking=date(2025, 10, 10),
        value=date(2025, 9, 10),
        returned_on=date(2026, 1, 15),
    )
    cash = [transfer, _pay(2, date(2025, 10, 5), 23_485)]
    result = _run(consumer(cash=cash), date(2026, 3, 10))
    assert _forclusion(result) == (date(2025, 10, 5), date(2027, 10, 5))
    assert _detail(result, "forclusion_returned_payment") == [
        (date(2025, 10, 5), "2025-10-10:2026-01-15")
    ]


def test_a_returned_payment_that_paid_every_instalment_due_names_the_last() -> None:
    """939,40 € paid on the reading day (2025-12-09) settled #30 to #33, every instalment due,
    and came back on 2026-01-15: the note runs from #30 to #33 (2025-12-05)."""
    cash = [_pay(1, date(2025, 12, 9), 93_940, returned=date(2026, 1, 15))]
    result = _run(consumer(cash=cash), date(2026, 3, 10))
    assert _forclusion(result) == (date(2025, 9, 5), date(2027, 9, 5))
    assert _detail(result, "forclusion_returned_payment") == [
        (date(2025, 9, 5), "2025-12-09:2026-01-15:2025-12-05")
    ]


# -- review round 3 --------------------------------------------------------------------------------


def test_without_a_schedule_no_forclusion_date_and_no_table_said_read() -> None:
    """new:before-start-note-without-schedule (founder question 13 a): no schedule recorded nor
    rebuilt (the contractual interest blocked `schedule_missing`), the contract of 2023-03-01, a
    rescheduling recorded on 2025-06-20 (before our start, 2025-08-20; the contract more than two
    years old then) and the acceleration of 2025-12-10. The first unregularised incident cannot be
    read, before or after the rescheduling: no forclusion date — never the acceleration's
    2027-12-10 — and no note saying the rescheduling's table was read (none is recorded), only that
    the start cannot be dated and why. The same without the rescheduling, and with a contract at
    most two years old at it (2023-09-01): no table, no date."""
    events = (*loan_events(date(2025, 11, 20), date(2025, 12, 10)), _resched(date(2025, 6, 20)))
    for evs, contract in (
        (events, date(2023, 3, 1)),
        (events[:-1], date(2023, 3, 1)),
        (events, date(2023, 9, 1)),
    ):
        facts = replace(consumer(events=evs), schedule=(), contract_date=contract)
        result = _run(facts, date(2026, 3, 10))
        assert _forclusion(result) is None, (evs, contract)
        assert _detail(result, "forclusion_start_unread") == [(None, "schedule_missing")]
        assert _detail(result, "forclusion_restart_before_start") == []
        assert _detail(result, "forclusion_restart_unread") == []
        assert ("schedule_missing", "contractual_interest") in {
            (s.reason, s.component) for s in result.statuses
        }


def test_measures_on_their_own_table_give_no_date_whatever_the_claim() -> None:
    """new:oq115-court-claim-sentence (COMPLIANCE OQ-115): measures of 2025-09-20 with the table
    they put in place recorded (pack-forclusion-measures-table's facts) and a court claim of
    2024-01-10: the days before the measures are on the contract's table, not recorded, so no date
    (`forclusion_start_unread`) whatever the claim — never « the earlier start kept » nor the
    instance's note. With the contract's table recorded, measures after #30's uninterrupted last day
    (2027-09-05) and a claim of 2026-01-15 that interrupted it: the earlier start kept, the
    instance's note (founder question 17 a)."""
    table = _restart_table(date(2025, 10, 20))
    measures = f.Event("MES", "surendettement_measures", date(2025, 9, 20))
    claim = f.Event("CC", "court_claim_filed", date(2024, 1, 10))
    own = replace(
        consumer(events=(measures, claim), claimed=("contractual_interest",)), schedule=table
    )
    result = _run(own, date(2026, 6, 30))
    assert _forclusion(result) is None
    assert _detail(result, "forclusion_start_unread") == [
        (date(2025, 9, 20), "surendettement_measures:not_recorded")
    ]
    assert _detail(result, "forclusion_restart_during_instance") == []
    late = f.Event("MES", "surendettement_measures", date(2027, 9, 20))
    running = f.Event("CC", "court_claim_filed", date(2026, 1, 15))
    earlier = consumer(events=(late, running), claimed=("contractual_interest",))
    result = _run(earlier, date(2027, 12, 31))
    assert _detail(result, "forclusion_restart_during_instance") == [
        (date(2027, 9, 20), "surendettement_measures:2027-09-05:2026-01-15")
    ]
    assert _forclusion(result) == (date(2025, 9, 5), date(2028, 1, 15))


def test_the_instance_note_names_the_claim_that_interrupted_the_last_day() -> None:
    """Survivor E2: court claims on 2026-01-15 and 2027-12-01 (the second within the two years the
    first started) and a rescheduling on 2028-06-01, after #30's uninterrupted last day
    (2027-09-05): the note names the claim that interrupted that day, 2026-01-15 — never the later
    one, filed after the last day it would claim to have interrupted."""
    claims = (
        f.Event("CC-1", "court_claim_filed", date(2026, 1, 15)),
        f.Event("CC-2", "court_claim_filed", date(2027, 12, 1)),
    )
    result = _run(consumer(events=(*claims, _resched(date(2028, 6, 1)))), date(2028, 8, 1))
    assert _detail(result, "forclusion_restart_during_instance") == [
        (date(2028, 6, 1), "rescheduling:2027-09-05:2026-01-15")
    ]


def test_same_day_payments_are_imputed_in_the_figures_order() -> None:
    """Survivor E4: two payments of 234,85 € on 2025-10-05 (#30 and #31 both due), VIR-2 returned on
    2026-01-15: the figures allocate VIR-1 first (#30) and VIR-2 next (#31), so the note is #31's,
    never #30's (the reverse order)."""
    cash = [
        _pay(1, date(2025, 10, 5), 23_485),
        _pay(2, date(2025, 10, 5), 23_485, returned=date(2026, 1, 15)),
    ]
    result = _run(consumer(cash=cash), date(2026, 3, 10))
    assert _forclusion(result) == (date(2025, 10, 5), date(2027, 10, 5))
    assert _detail(result, "forclusion_returned_payment") == [
        (date(2025, 10, 5), "2025-10-05:2026-01-15")
    ]


def test_a_return_after_through_is_not_noted() -> None:
    """Survivor E5: VIR-1 (2025-09-05) returned on 2026-01-15, VIR-2 (2025-10-05) returned on
    2026-06-01, after the replay's day (2026-03-10): only VIR-1 is noted; VIR-2 is not returned
    yet, so it paid its instalment, never « rejeté ou repris le 01/06/2026 »."""
    cash = [
        _pay(1, date(2025, 9, 5), 23_485, returned=date(2026, 1, 15)),
        _pay(2, date(2025, 10, 5), 23_485, returned=date(2026, 6, 1)),
    ]
    result = _run(consumer(cash=cash), date(2026, 3, 10))
    assert _forclusion(result) == (date(2025, 10, 5), date(2027, 10, 5))
    assert _detail(result, "forclusion_returned_payment") == [
        (date(2025, 9, 5), "2025-09-05:2026-01-15")
    ]


def test_a_payment_booked_after_the_reading_day_is_not_noted() -> None:
    """Survivor E6: VIR-1 (2025-09-05) returned on 2026-01-15, and a transfer valued 2025-12-01 but
    booked 2025-12-15, after the reading day (2025-12-09), returned on 2026-01-20: it had paid
    nothing by the reading day (Cass. 1re civ. 23 juin 1993: the booking), so only VIR-1 is noted,
    never the transfer on #31."""
    transfer = f.CashEvent(
        "VIR-T",
        date(2025, 12, 1),
        23_485,
        booking=date(2025, 12, 15),
        value=date(2025, 12, 1),
        returned_on=date(2026, 1, 20),
    )
    cash = [_pay(1, date(2025, 9, 5), 23_485, returned=date(2026, 1, 15)), transfer]
    result = _run(consumer(cash=cash), date(2026, 3, 10))
    assert _forclusion(result) == (date(2025, 9, 5), date(2027, 9, 5))
    assert _detail(result, "forclusion_returned_payment") == [
        (date(2025, 9, 5), "2025-09-05:2026-01-15")
    ]


def test_a_returned_payment_that_paid_part_of_the_next_instalment_names_it() -> None:
    """Survivor E8: 350,00 € paid on 2025-10-05 settled #30 (234,85 €) and 115,15 € of #31, and came
    back on 2026-01-15: the note runs from #30 to #31 (2025-10-05) — the arrears read with the
    payment counted (115,15 € of #31 paid), never with it returned."""
    cash = [_pay(1, date(2025, 10, 5), 35_000, returned=date(2026, 1, 15))]
    result = _run(consumer(cash=cash), date(2026, 3, 10))
    assert _forclusion(result) == (date(2025, 9, 5), date(2027, 9, 5))
    assert _detail(result, "forclusion_returned_payment") == [
        (date(2025, 9, 5), "2025-10-05:2026-01-15:2025-10-05")
    ]


def test_a_returned_payment_that_paid_part_of_its_first_instalment_names_it_alone() -> None:
    """Survivor E17: 100,00 € paid on 2025-09-05 (part of #30), returned on 2026-01-15, and 134,85 €
    kept from 2025-09-06: read with the return, #30 is unpaid (the incident), without it #31. The
    returned payment reached #30 only: its note names #30 alone, never « 05/09/2025 au
    05/12/2025 »."""
    cash = [
        _pay(1, date(2025, 9, 5), 10_000, returned=date(2026, 1, 15)),
        _pay(2, date(2025, 9, 6), 13_485),
    ]
    result = _run(consumer(cash=cash), date(2026, 3, 10))
    assert _forclusion(result) == (date(2025, 9, 5), date(2027, 9, 5))
    assert _detail(result, "forclusion_returned_payment") == [
        (date(2025, 9, 5), "2025-09-05:2026-01-15")
    ]


# -- review round 4 --------------------------------------------------------------------------------


def test_what_our_opening_owes_beyond_a_replaced_table_dates_no_forclusion() -> None:
    """A table due first on 2025-09-20, imported before a rescheduling of 2025-09-01 was recorded:
    maybe its own, read as replaced. Our opening owes 53,34 € more than its capital, on a table not
    recorded: no incident is read, so no date, the note naming the rescheduling."""
    table = sc.rebuild(
        "L-1",
        principal_minor=424_666,
        rate_micro=6_000_000,
        months=19,
        first_due=date(2025, 9, 20),
    )
    facts = replace(
        consumer(principal=430_000, events=(_resched(date(2025, 9, 1)),)),
        schedule=tuple(table),
        since_import=(("L-1", "RES"),),
    )
    result = _run(facts, date(2026, 3, 10))
    assert _forclusion(result) is None
    assert _detail(result, "forclusion_restart_unread") == [
        (date(2025, 9, 1), "rescheduling:not_recorded:none")
    ]


def test_an_unread_restart_keeps_only_an_incident_read_before_it() -> None:
    """new:kept-start-is-a-later-acceleration (C. conso R312-35 al. 2: « […] le point de départ du
    délai de forclusion est le premier incident non régularisé intervenu après le premier
    aménagement ou rééchelonnement […] »): the contract's table recorded, #30 paid on its day
    (234,85 € on 2025-09-05), a rescheduling of 2025-09-20 whose table is not recorded (or measures
    that day, the file hors calcul from them), nothing paid after it, the acceleration of
    2025-12-10. No incident is read before the restart, and the first after it is unread: the
    start, the earlier of that incident and the acceleration (the new table's first instalment
    unpaid, say), is never later than the acceleration, whose 2027-12-10 would claim more. No date
    (`none`), never « garde le point de départ précédent ».
    With #30 unpaid, the incident read before the restart (2025-09-05) is kept: the one after it
    is later (claims less)."""
    paid = [_pay(1, date(2025, 9, 5), 23_485)]
    acc = loan_events(date(2025, 11, 20), date(2025, 12, 10))
    for restart, cause in (
        (_resched(date(2025, 9, 20)), "rescheduling:not_recorded"),
        (
            f.Event("MES", "surendettement_measures", date(2025, 9, 20)),
            "surendettement_measures:hors_calcul",
        ),
    ):
        result = _run(consumer(events=(*acc, restart), cash=paid), date(2026, 3, 10))
        assert _forclusion(result) is None, cause
        assert _detail(result, "forclusion_restart_unread") == [
            (date(2025, 9, 20), f"{cause}:none")
        ]
        unpaid = _run(consumer(events=(*acc, restart)), date(2026, 3, 10))
        assert _forclusion(unpaid) == (date(2025, 9, 5), date(2027, 9, 5)), cause
        assert _detail(unpaid, "forclusion_restart_unread") == [
            (date(2025, 9, 20), f"{cause}:kept")
        ]


def test_a_court_claim_interrupts_the_start_kept_before_unread_measures() -> None:
    """new:oq115-claim-matters-only (COMPLIANCE OQ-115, C. civ. 2241: « La demande en justice, même
    en référé, interrompt le délai de prescription ainsi que le délai de forclusion. »): the
    contract's table recorded, nothing paid from our start, measures of 2026-06-01 — before #30's
    uninterrupted last day (2027-09-05) — and a court claim of 2026-01-15. The start before the
    measures is kept (2025-09-05) and the claim interrupts it: 2028-01-15 (the claim's two years);
    without the claim, 2027-09-05. A claim never changes the start (review round 5): after that
    last day it changes only whether the forclusion is called acquired (the instance's note), and
    it interrupts the date whenever one is given."""
    measures = f.Event("MES", "surendettement_measures", date(2026, 6, 1))
    claim = f.Event("CC", "court_claim_filed", date(2026, 1, 15))
    claimed = ("contractual_interest",)
    with_claim = _run(consumer(events=(measures, claim), claimed=claimed), date(2026, 12, 31))
    [line] = with_claim.limitation
    assert (line.start, line.date, line.uninterrupted) == (
        date(2025, 9, 5),
        date(2028, 1, 15),
        date(2027, 9, 5),
    )
    assert _detail(with_claim, "forclusion_restart_unread") == [
        (date(2026, 6, 1), "surendettement_measures:hors_calcul:kept")
    ]
    assert _detail(with_claim, "forclusion_restart_during_instance") == []
    without = _run(consumer(events=(measures,), claimed=claimed), date(2026, 12, 31))
    assert _forclusion(without) == (date(2025, 9, 5), date(2027, 9, 5))


def test_without_a_schedule_the_restarts_notes_that_read_no_table_are_written() -> None:
    """new:r3-mutant-survivors O1 (the docs said « one note »): a loan without any schedule gives no
    forclusion date and `forclusion_start_unread` `schedule_missing`, and still says what reads no
    table: a rescheduling known from the tape only (`forclusion_tape_fact`, 2025-10-01), the
    recorded one after it read as the second (2025-10-20), and one after the acceleration
    (2026-01-20: `forclusion_restart_after_acceleration` when it is the first)."""
    acc = loan_events(date(2025, 11, 20), date(2025, 12, 10))
    tape = _resched(date(2025, 10, 1), source="tape", id="RT")
    facts = replace(consumer(events=(*acc, tape, _resched(date(2025, 10, 20)))), schedule=())
    result = _run(facts, date(2026, 3, 10))
    assert _forclusion(result) is None
    assert _detail(result, "forclusion_start_unread") == [(None, "schedule_missing")]
    assert _detail(result, "forclusion_tape_fact") == [(date(2025, 10, 1), "rescheduling")]
    assert _detail(result, "forclusion_second_rescheduling") == [
        (date(2025, 10, 20), "rescheduling:tape")
    ]
    after = replace(consumer(events=(*acc, _resched(date(2026, 1, 20)))), schedule=())
    result = _run(after, date(2026, 3, 10))
    assert _forclusion(result) is None
    assert _detail(result, "forclusion_start_unread") == [(None, "schedule_missing")]
    assert _detail(result, "forclusion_restart_after_acceleration") == [
        (date(2026, 1, 20), "rescheduling:2025-12-10:not_counted")
    ]


def test_a_restart_on_our_start_s_day_is_not_before_it() -> None:
    """new:r3-mutant-survivors O15: a rescheduling with its own table recorded (4 246,66 € over 24
    months from 2025-09-20, nothing paid), the contract of 2023-09-01 at most two years old then.
    On our start's day (2025-08-20) it is not « antérieur à la reprise »: no
    `forclusion_restart_before_start`; the day before, it is (its detail the contract's date). Both
    start at the first incident after it, the new table's first instalment (2025-09-20)."""
    for day, notes in (
        (date(2025, 8, 20), []),
        (date(2025, 8, 19), [(date(2025, 8, 19), "rescheduling:2023-09-01")]),
    ):
        facts = replace(
            consumer(events=(_resched(day),), claimed=("contractual_interest",)),
            schedule=_restart_table(date(2025, 9, 20)),
            contract_date=date(2023, 9, 1),
        )
        result = _run(facts, date(2026, 3, 10))
        assert _forclusion(result) == (date(2025, 9, 20), date(2027, 9, 20)), day
        assert _detail(result, "forclusion_restart_before_start") == notes, day


# -- review round 5 --------------------------------------------------------------------------------


def test_a_restart_before_our_start_on_the_contract_s_table_gives_no_date() -> None:
    """new:pre-start-restart-keeps-opening-estimate (brief C: « the opening estimate is used only
    when no restart precedes our start »): the contract's table recorded, a rescheduling of
    2025-06-20 before our start (2025-08-20) whose table is not recorded, an opening of 4 700,00 €
    (after it), the acceleration of 2025-12-10. The days before the rescheduling are before our
    start: the « incident » read there is the opening estimate on the contract's table (4 700,00 -
    4 670,71 = 29,29 €: #27, 2025-06-05), whereas the opening comes after the rescheduling; the
    contract of 2023-03-01 was more than two years old then, so the forclusion may have been
    acquired before it (nothing paid from 2023: 2023-04-05 → 2025-04-05), and its date would claim
    more: no date, the note naming the date the two years run from — the contract's table's first
    instalment (review round 7) when the table is the contract's own, rebuilt from its terms
    (2023-04-05); the contract's date when it is imported (review round 8: an imported table may be
    another agreement's). The contract at most two years old at it (2023-09-01): it cannot have
    been, and the date read before it is kept (claims less)."""
    acc = loan_events(date(2025, 11, 20), date(2025, 12, 10))
    facts = consumer(principal=470_000, events=(*acc, _resched(date(2025, 6, 20))))
    for table, detail in (
        (_rebuilt(facts), "rescheduling:before_start:2023-04-05"),
        (facts, "rescheduling:contract_before_start:2023-03-01"),
    ):
        result = _run(table, date(2026, 3, 10))
        assert _forclusion(result) is None
        assert _detail(result, "forclusion_start_unread") == [(date(2025, 6, 20), detail)]
        assert _detail(result, "forclusion_restart_unread") == []
    recent = _run(replace(facts, contract_date=date(2023, 9, 1)), date(2026, 3, 10))
    assert _forclusion(recent) == (date(2025, 6, 5), date(2027, 6, 5))
    assert _detail(recent, "forclusion_restart_unread") == [
        (date(2025, 6, 20), "rescheduling:not_recorded:kept")
    ]
    assert _detail(recent, "forclusion_start_unread") == []


def test_a_restart_on_our_start_s_day_on_the_contract_s_table_gives_no_date() -> None:
    """Survivor V7 (`first > before`) and new:pre-start-restart-keeps-opening-estimate: a
    rescheduling on our start's day (2025-08-20) whose table is not recorded, an opening of 9 000,00
    € (short of capital from #6, 2023-09-05, which leaves 8 876,95 €, #5 9 066,47 €; as one sum,
    4 753,34 €, twenty-one instalments of 234,85 €, from #9). No day of ours precedes it: whether
    the forclusion ran out before it is not read, the contract (2023-03-01) more than two years
    before it — no date; the contract's own table rebuilt from its terms, its first instalment
    (2023-04-05) too (review round 8). The day after our start, our start is read (the opening
    estimate, no restart before it: 2023-09-05 → 2025-09-05, not run out by 2025-08-20) and kept."""
    claimed = ("contractual_interest",)
    on_start = _run(
        consumer(principal=900_000, events=(_resched(date(2025, 8, 20)),), claimed=claimed),
        date(2026, 3, 10),
    )
    assert _forclusion(on_start) is None
    assert _detail(on_start, "forclusion_start_unread") == [
        (date(2025, 8, 20), "rescheduling:contract_before_start:2023-03-01")
    ]
    rebuilt = _run(
        _rebuilt(consumer(principal=900_000, events=(_resched(date(2025, 8, 20)),))),
        date(2026, 3, 10),
    )
    assert _detail(rebuilt, "forclusion_start_unread") == [
        (date(2025, 8, 20), "rescheduling:before_start:2023-04-05")
    ]
    after = _run(
        consumer(principal=900_000, events=(_resched(date(2025, 8, 21)),), claimed=claimed),
        date(2026, 3, 10),
    )
    assert _forclusion(after) == (date(2023, 9, 5), date(2025, 9, 5))
    assert _detail(after, "forclusion_restart_unread") == [
        (date(2025, 8, 21), "rescheduling:not_recorded:kept")
    ]


def test_an_unread_restart_after_a_read_one_keeps_the_start_read_after_it() -> None:
    """Survivor V2 (`kept` only before any restart): a first rescheduling of 2025-09-20 with its own
    table recorded (4 246,66 € over 24 months from 2025-10-20, nothing paid), the contract of
    2023-10-01 (at most two years old then), then measures of 2025-11-10 (the file hors calcul from
    them). The incident read after the rescheduling (2025-10-20) is kept at the measures, unread
    after them: 2025-10-20 → 2027-10-20."""
    events = (
        *loan_events(date(2025, 11, 20), date(2025, 12, 10)),
        _resched(date(2025, 9, 20)),
        f.Event("MES", "surendettement_measures", date(2025, 11, 10)),
    )
    facts = replace(
        consumer(events=events, claimed=("contractual_interest",)),
        schedule=_restart_table(date(2025, 10, 20)),
        contract_date=date(2023, 10, 1),
    )
    result = _run(facts, date(2026, 3, 10))
    assert _forclusion(result) == (date(2025, 10, 20), date(2027, 10, 20))
    assert _detail(result, "forclusion_restart_unread") == [
        (date(2025, 11, 10), "surendettement_measures:hors_calcul:kept")
    ]


def test_a_returned_payment_is_noted_on_a_forclusion_acquired_before_a_restart() -> None:
    """Survivor V9 (the acquired branch drops the reading): #30 paid on its day (2025-09-05), the
    payment returned on 2027-11-01, a rescheduling of 2027-10-01 after #30's last day (2027-09-05):
    the forclusion acquired runs from #30, which the returned payment never paid — the card says
    so (`forclusion_returned_payment`)."""
    ret = [_pay(1, date(2025, 9, 5), 23_485, returned=date(2027, 11, 1))]
    facts = consumer(
        events=(_resched(date(2027, 10, 1)),), cash=ret, claimed=("contractual_interest",)
    )
    result = _run(facts, date(2027, 12, 31))
    assert _forclusion(result) == (date(2025, 9, 5), date(2027, 9, 5))
    assert _detail(result, "forclusion_restart_after_acquired") == [
        (date(2027, 10, 1), "rescheduling:2027-09-05")
    ]
    assert _detail(result, "forclusion_returned_payment") == [
        (date(2025, 9, 5), "2025-09-05:2027-11-01")
    ]


def test_a_payment_returned_on_the_through_day_never_paid() -> None:
    """Survivor V11 (`returned_on < through`): #30 paid on its day, the payment returned on the day
    read through (2026-03-10), the acceleration of 2025-12-10: returned by then, it never paid #30,
    so the forclusion runs from #30 (2025-09-05 → 2027-09-05), never from #31 (2025-10-05)."""
    ret = [_pay(1, date(2025, 9, 5), 23_485, returned=date(2026, 3, 10))]
    result = _run(consumer(cash=ret, claimed=("contractual_interest",)), date(2026, 3, 10))
    assert _forclusion(result) == (date(2025, 9, 5), date(2027, 9, 5))
    assert _detail(result, "forclusion_returned_payment") == [
        (date(2025, 9, 5), "2025-09-05:2026-03-10")
    ]


def test_no_forclusion_is_read_on_a_line_that_is_not_a_loan() -> None:
    """new:forclusion-note-on-non-loan-items: a consumer file with its loan's table recorded and a
    judgment head J-1 or an instalment line I-1 (no table of its own): R312-35's first
    unregularised incident is read on a loan's table only, so no date for J-1 or I-1, and their
    note says so (`not_a_loan`), never « le tableau d'amortissement du prêt manque » with a remedy
    (an import) the line cannot take. The loan's own date is unchanged."""
    base = consumer()
    for kind, line in (("judgment_head", "J-1"), ("instalment", "I-1")):
        facts = replace(
            base,
            items=(*base.items, f.Item(line, kind, due_date=date(2025, 6, 5))),
            deltas=(*base.deltas, f.Delta(line, "principal", base.servicing_start, 10_000)),
        )
        result = _run(facts, date(2026, 3, 10))
        assert [(x.item_id, x.start, x.date) for x in result.limitation] == [
            ("L-1", date(2025, 9, 5), date(2027, 9, 5))
        ], kind
        assert [
            (n.item_id, n.date, n.detail)
            for n in result.notes
            if n.code == "forclusion_start_unread"
        ] == [(line, None, "not_a_loan")], kind


def test_a_line_with_a_table_of_its_own_is_read_as_a_loan() -> None:
    """The forclusion is read on any line the replay reads as a loan (`_loans`: a loan principal, or
    a line with its own table): example 1's table recorded on a line of kind `instalment` gives
    the loan's date (#30, 2025-09-05 → 2027-09-05), never `not_a_loan`."""
    base = consumer()
    facts = replace(base, items=(f.Item("L-1", "instalment", issue_date=date(2023, 3, 1)),))
    result = _run(facts, date(2026, 3, 10))
    assert _forclusion(result) == (date(2025, 9, 5), date(2027, 9, 5))
    assert _detail(result, "forclusion_start_unread") == []


# -- review round 6 --------------------------------------------------------------------------------


def _pre_start(contract: date, rescheduled: date, measures: date) -> f.Facts:
    """A first rescheduling before our start (2025-08-20) with its own table recorded (8 000,00 €
    over 36 months from the month after it, nothing paid since: the opening), then measures, before
    our start too (the file hors calcul from them)."""
    first = date(rescheduled.year + rescheduled.month // 12, rescheduled.month % 12 + 1, 1)
    table = tuple(
        sc.rebuild("L-1", principal_minor=800_000, rate_micro=6_000_000, months=36, first_due=first)
    )
    events = (_resched(rescheduled), f.Event("MES", "surendettement_measures", measures))
    return replace(
        consumer(events=events, principal=800_000), schedule=table, contract_date=contract
    )


def test_measures_within_two_years_of_a_read_rescheduling_before_our_start_say_why() -> None:
    """Review round 6 (new:second-pre-start-restart-reason-wrong; the reviewer's O4): the contract
    of 2023-03-01, a first rescheduling of 2024-06-01 read on its own table (the contract at most
    two years old then: note `forclusion_restart_before_start`), then measures of 2025-06-01, both
    before our start. No date (no day of ours precedes the measures, nothing is read after them:
    hors calcul), and the reason is the rescheduling's, never the contract's age: it restarted the
    period less than two years before the measures, so the forclusion cannot have been acquired
    before them — the first incident after it is what our data cannot date
    (`incident_before_start`, its date and kind). Never 2025-01-01 → 2027-01-01, the opening read
    across the measures on the rescheduling's table (O4)."""
    result = _run(_pre_start(date(2023, 3, 1), date(2024, 6, 1), date(2025, 6, 1)), THROUGH_R6)
    assert _forclusion(result) is None
    assert _detail(result, "forclusion_restart_before_start") == [
        (date(2024, 6, 1), "rescheduling:2023-03-01")
    ]
    assert _detail(result, "forclusion_start_unread") == [
        (
            date(2025, 6, 1),
            "surendettement_measures:incident_before_start:2024-07-01:2024-06-01:rescheduling",
        )
    ]
    assert _detail(result, "forclusion_restart_unread") == []


def test_measures_more_than_two_years_after_a_read_table_s_first_instalment_say_why() -> None:
    """Review round 7 (new:pre-start-bound-counts-from-the-restart-not-its-first-instalment): the
    walk dates an incident only on a due date of the table the rescheduling of 2023-06-01 put in
    place, its first on 2023-07-01, so the forclusion could not run out before 2023-07-01 + two
    years = 2025-07-01 (its last day, at its end): measures from 2025-06-02 to 2025-07-01 cannot
    follow an acquired forclusion — `incident_before_start`, never « nos données ne disent pas si
    la forclusion était acquise » (round 6 counted from the rescheduling: `before_start` from
    2025-06-02). From 2025-07-02 it may have been: `before_start`. The detail names that first
    instalment, then the rescheduling (its date and kind)."""
    for measures, cause in (
        (date(2025, 6, 1), "incident_before_start"),
        (date(2025, 6, 2), "incident_before_start"),
        (date(2025, 7, 1), "incident_before_start"),
        (date(2025, 7, 2), "before_start"),
    ):
        result = _run(_pre_start(date(2022, 1, 1), date(2023, 6, 1), measures), THROUGH_R6)
        assert _detail(result, "forclusion_start_unread") == [
            (measures, f"surendettement_measures:{cause}:2023-07-01:2023-06-01:rescheduling")
        ], measures
        assert _forclusion(result) is None, measures


THROUGH_R6 = date(2025, 12, 31)


# -- review round 7 --------------------------------------------------------------------------------


def test_a_rescheduling_on_the_contract_table_s_first_due_date_gives_no_forclusion_date() -> None:
    """Review round 7 (new:contract-table-replaced-on-its-first-due-date-read-as-put-in-place): the
    reviewer's file — the contract's own table recorded (10 000,00 € over 48 months, its first
    instalment on 2023-04-05), a rescheduling recorded on 2023-04-05 whose table is not imported.
    Round 6 read the rescheduling as the agreement that put the recorded table in place and gave
    2025-09-05 → 2027-09-05 with `forclusion_restart_before_start` (« lu sur le tableau
    d'amortissement qu'il met en place », the contract's table read). The contract's table is in
    force from the contract's date, five weeks before its first instalment, so the dates cannot
    tell the two readings apart: read as replaced on its first day, no incident is dated after the
    rescheduling (its own table not imported) — the readings differ, no date, the note naming the
    date conflict."""
    result = _run(consumer(events=(_resched(date(2023, 4, 5)),)), date(2026, 3, 10))
    assert _forclusion(result) is None
    assert _detail(result, "forclusion_start_unread") == [
        (date(2023, 4, 5), "rescheduling:same_day")
    ]
    assert _detail(result, "forclusion_restart_before_start") == []
    assert _detail(result, "forclusion_restart_unread") == []


def test_a_rescheduling_the_day_before_or_after_the_first_due_date_is_read_one_way() -> None:
    """Review round 7 (and the reviewer's V26: the same-day test widened to the next day): only a
    replacement dated on the table's first due date is read both ways. The day before (2023-04-04)
    it put the table in place — the contract at most two years old then, the table read from it:
    #30 (2025-09-05) unpaid since our start, 2025-09-05 → 2027-09-05, noted as before our start.
    The day after (2023-04-06) it replaced the table from that day, its own table not imported: no
    incident is dated after it (`forclusion_restart_unread` « not recorded », no date)."""
    before = _run(consumer(events=(_resched(date(2023, 4, 4)),)), date(2026, 3, 10))
    assert _forclusion(before) == (date(2025, 9, 5), date(2027, 9, 5))
    assert _detail(before, "forclusion_restart_before_start") == [
        (date(2023, 4, 4), "rescheduling:2023-03-01")
    ]
    assert _detail(before, "forclusion_start_unread") == []
    after = _run(consumer(events=(_resched(date(2023, 4, 6)),)), date(2026, 3, 10))
    assert _forclusion(after) is None
    assert _detail(after, "forclusion_restart_unread") == [
        (date(2023, 4, 6), "rescheduling:not_recorded:none")
    ]
    assert _detail(after, "forclusion_start_unread") == []


def test_a_pre_start_restart_within_two_years_of_the_contract_table_s_first_instalment() -> None:
    """Review round 7 (new:pre-start-bound-counts-from-the-restart-not-its-first-instalment, round
    5's contract branch): the contract of 2023-03-01 is more than two years old on 2025-03-02, but
    the walk dates an incident only on a due date of its table, the first on 2023-04-05: the
    forclusion could not run out before 2025-04-05 (its last day, at its end). A rescheduling
    before our start from 2025-03-02 to 2025-04-05 is read as one of a contract at most two years
    old (round 5: the incident read before it kept, none here — the opening, 4 246,66 €, the
    capital after #29, leaves nothing due on its eve —, so no date, `not_recorded:none`), never
    `before_start` (« nos données ne disent pas si la forclusion était acquise »). From 2025-04-06
    it may have been: `before_start`, its detail the table's first instalment. Review round 8
    (new:first-instalment-bound-trusts-a-table-after-a-tape-rescheduling): only on the contract's
    own table, rebuilt from its terms; imported, the table may be another agreement's — the two
    years run from the contract's date, `contract_before_start` from 2025-03-02."""
    for day in (date(2025, 3, 2), date(2025, 4, 5)):
        result = _run(_rebuilt(consumer(events=(_resched(day),))), date(2026, 3, 10))
        assert _detail(result, "forclusion_start_unread") == [], day
        assert _detail(result, "forclusion_restart_unread") == [
            (day, "rescheduling:not_recorded:none")
        ], day
        assert _forclusion(result) is None, day
    later = _run(_rebuilt(consumer(events=(_resched(date(2025, 4, 6)),))), date(2026, 3, 10))
    assert _detail(later, "forclusion_start_unread") == [
        (date(2025, 4, 6), "rescheduling:before_start:2023-04-05")
    ]
    assert _forclusion(later) is None
    for day in (date(2025, 3, 2), date(2025, 4, 5), date(2025, 4, 6)):
        imported = _run(consumer(events=(_resched(day),)), date(2026, 3, 10))
        assert _detail(imported, "forclusion_start_unread") == [
            (day, "rescheduling:contract_before_start:2023-03-01")
        ], day
        assert _detail(imported, "forclusion_restart_unread") == [], day


def test_a_pre_start_restart_within_two_years_of_the_first_instalment_keeps_the_start() -> None:
    """Review round 7: as with a contract at most two years old (round 5), the incident read before
    the rescheduling of 2025-04-05 is kept. The opening of 9 000,00 € on 2025-08-20, read on the
    eve (2025-04-04), less the capital after #24 (2025-03-05), 5 298,91 €: 3 701,09 € of capital
    due, #7 to #24's (3 578,04 €) and part of #6's: #6, 2023-09-05 → 2025-09-05 (exact by hand: the
    table's capital remaining after #24 is 10 000,00 € less #1-#24's capital). Read as one sum of
    whole instalments, 234,85 €, sixteen: #9, 2023-12-05, a later start. Review round 8: on the
    contract's own table, rebuilt from its terms; imported, no date (the contract of 2023-03-01 more
    than two years old)."""
    facts = consumer(principal=900_000, events=(_resched(date(2025, 4, 5)),))
    result = _run(_rebuilt(facts), date(2026, 3, 10))
    assert _forclusion(result) == (date(2023, 9, 5), date(2025, 9, 5))
    assert _detail(result, "forclusion_restart_unread") == [
        (date(2025, 4, 5), "rescheduling:not_recorded:kept")
    ]
    assert _detail(result, "forclusion_start_unread") == []
    imported = _run(facts, date(2026, 3, 10))
    assert _forclusion(imported) is None
    assert _detail(imported, "forclusion_start_unread") == [
        (date(2025, 4, 5), "rescheduling:contract_before_start:2023-03-01")
    ]


def test_a_date_only_one_reading_gives_is_never_given() -> None:
    """Review round 7: an acceleration (2025-10-10, not counted: the arrears regularised) before a
    rescheduling of 2025-10-20 dated on the recorded table's first due date. Read as replaced on
    its first day, no instalment fell due before the acceleration: the start would be the
    acceleration, 2025-10-10. Read as put in place by the rescheduling (after the acceleration, so
    no restart), the days before it are on a table not recorded: no start. A date only when both
    readings give it: none, the note naming the date conflict — the rescheduling after the
    acceleration still noted as without effect."""
    events = (*loan_events(date(2025, 9, 20), date(2025, 10, 10)), _resched(date(2025, 10, 20)))
    facts = replace(
        consumer(events=events),
        schedule=_restart_table(date(2025, 10, 20)),
        contract_date=date(2023, 9, 20),
    )
    result = _run(facts, date(2026, 6, 30))
    assert _forclusion(result) is None
    assert _detail(result, "forclusion_start_unread") == [
        (date(2025, 10, 20), "rescheduling:same_day")
    ]
    assert _detail(result, "forclusion_restart_after_acceleration") == [
        (date(2025, 10, 20), "rescheduling:2025-10-10:not_counted")
    ]


# -- review round 8 --------------------------------------------------------------------------------


def test_a_rebuilt_contract_table_replaced_on_its_first_due_date_is_read_as_replaced() -> None:
    """new:rebuilt-contract-table-read-both-ways-card-says-data-cannot-tell: the contract's own
    table, rebuilt from its terms (the loader's rebuild when no table is imported), and a
    rescheduling recorded on its first due date (2023-04-05), its own table not imported. Round 7
    read it both ways (`same_day`: « nos données ne disent pas si ce tableau est celui qu'il met en
    place ou celui qu'il remplace »), though a table rebuilt from the contract's terms can only be
    the contract's: the rescheduling replaced it, none of its instalments fell due before, and the
    first incident after it is on a table not imported — no date, `not_recorded:none`. The same
    lines imported are still read both ways (round 7)."""
    events = (_resched(date(2023, 4, 5)),)
    result = _run(_rebuilt(consumer(events=events)), date(2026, 3, 10))
    assert _forclusion(result) is None
    assert _detail(result, "forclusion_restart_unread") == [
        (date(2023, 4, 5), "rescheduling:not_recorded:none")
    ]
    assert _detail(result, "forclusion_start_unread") == []
    imported = _run(consumer(events=events), date(2026, 3, 10))
    assert _detail(imported, "forclusion_start_unread") == [
        (date(2023, 4, 5), "rescheduling:same_day")
    ]


def test_a_rebuilt_contract_table_is_replaced_by_a_rescheduling_before_its_first_due_date() -> None:
    """Review round 8: a rescheduling of 2023-03-20, after the contract (2023-03-01), before the
    table's first instalment. An imported table is read as the one it put in place (the window's
    floor: #30 unpaid, 2025-09-05 → 2027-09-05, `forclusion_restart_before_start`); the contract's
    own table, rebuilt from its terms, was replaced by it — never read as its table: no date."""
    events = (*loan_events(date(2025, 11, 20), date(2025, 12, 10)), _resched(date(2023, 3, 20)))
    rebuilt = _run(_rebuilt(consumer(events=events)), date(2026, 3, 10))
    assert _forclusion(rebuilt) is None
    assert _detail(rebuilt, "forclusion_restart_unread") == [
        (date(2023, 3, 20), "rescheduling:not_recorded:none")
    ]
    assert _detail(rebuilt, "forclusion_restart_before_start") == []
    imported = _run(consumer(events=events), date(2026, 3, 10))
    assert _forclusion(imported) == (date(2025, 9, 5), date(2027, 9, 5))
    assert _detail(imported, "forclusion_restart_before_start") == [
        (date(2023, 3, 20), "rescheduling:2023-03-01")
    ]


def _taped(first: date, *events: f.Event, opening: int = 424_666) -> f.Facts:
    """The reviewer's file (round 8): a contract of 2020-01-01, a table imported (8 000,00 € over 36
    months at 6 % from `first`: 243,38 € a month), our start 2025-08-20, nothing paid since."""
    table = tuple(
        sc.rebuild("L-1", principal_minor=800_000, rate_micro=6_000_000, months=36, first_due=first)
    )
    return replace(
        consumer(events=events, principal=opening),
        schedule=table,
        contract_date=date(2020, 1, 1),
    )


def test_a_table_after_a_rescheduling_the_tape_alone_reports_gives_no_forclusion_date() -> None:
    """new:first-instalment-bound-trusts-a-table-after-a-tape-rescheduling: a rescheduling the
    seller's tape reports on 2023-06-01 (never read, brief B8; it restarts nothing, OQ-120) and a
    table imported whose first instalment is 2023-07-05. The table may be the one that rescheduling
    put in place: the one in force before it, from the 2020 contract, is not recorded, and an
    incident there may have made the forclusion acquired long before. Round 7 read the recorded
    table as the contract's: measures before our start within two years of its first instalment
    (2025-05-01, 2025-07-05) kept the opening estimate — 4 246,66 €: 2025-01-05 → 2027-01-05; 8
    000,00 €: 2023-09-05 → 2025-09-05 —, possibly later than R312-35's. Now no date, with the
    measures or without, the note naming the tape's fact (`tape:<its date>:<its kind>`)."""
    tape = _resched(date(2023, 6, 1), source="tape", id="T")
    for opening in (424_666, 800_000):
        for measures in (date(2025, 5, 1), date(2025, 7, 5)):
            mes = f.Event("MES", "surendettement_measures", measures)
            result = _run(_taped(date(2023, 7, 5), tape, mes, opening=opening), THROUGH_R6)
            assert _forclusion(result) is None, (opening, measures)
            assert _detail(result, "forclusion_start_unread") == [
                (measures, "surendettement_measures:tape:2023-06-01:rescheduling")
            ], (opening, measures)
            assert _detail(result, "forclusion_restart_unread") == [], (opening, measures)
        plain = _run(_taped(date(2023, 7, 5), tape, opening=opening), date(2026, 3, 10))
        assert _forclusion(plain) is None, opening
        assert _detail(plain, "forclusion_start_unread") == [
            (date(2023, 6, 1), "rescheduling:tape:2023-06-01:rescheduling")
        ], opening


def test_a_tape_replacement_on_or_after_the_table_s_first_due_date() -> None:
    """Review round 8, the boundaries: a rescheduling the tape alone reports on the recorded
    table's first due date (2023-07-05) may have put it in place — no date; the day after, it
    follows the table's first instalment: the table is read as recorded (brief B8), the opening of
    4 246,66 € short of capital from #18, 2024-12-05, which leaves 4 179,32 € (#17 left 4 400,70 €),
    nothing paid since → 2026-12-05. As one sum on 2026-03-10, 3 582,33 €, fifteen instalments of
    243,38 €, it was #19's, 2025-01-05."""
    on_first = _run(
        _taped(date(2023, 7, 5), _resched(date(2023, 7, 5), source="tape", id="T")),
        date(2026, 3, 10),
    )
    assert _forclusion(on_first) is None
    assert _detail(on_first, "forclusion_start_unread") == [
        (date(2023, 7, 5), "rescheduling:tape:2023-07-05:rescheduling")
    ]
    after = _run(
        _taped(date(2023, 7, 5), _resched(date(2023, 7, 6), source="tape", id="T")),
        date(2026, 3, 10),
    )
    assert _forclusion(after) == (date(2024, 12, 5), date(2026, 12, 5))
    assert _detail(after, "forclusion_start_unread") == []
    assert _detail(after, "forclusion_tape_fact") == [(date(2023, 7, 6), "rescheduling")]


def test_a_recorded_restart_s_table_after_a_tape_replacement_is_not_read() -> None:
    """Review round 8: a first rescheduling recorded on 2023-06-01 (the contract of 2022-01-01 at
    most two years old then), a table imported from 2023-07-01, measures on 2025-06-01, before our
    start. A rescheduling the tape alone reports on 2023-06-15, between them, may have put the
    table in place, the recorded one's own table not recorded: the first incident after it is not
    dated — no date, the note naming the tape's fact; round 7 read the table as the recorded
    rescheduling's (`forclusion_restart_before_start`, then `incident_before_start` at the
    measures). The tape's fact on the recorded one's own day is the same agreement: read so."""
    base = _pre_start(date(2022, 1, 1), date(2023, 6, 1), date(2025, 6, 1))
    later = replace(base, events=(*base.events, _resched(date(2023, 6, 15), source="tape", id="T")))
    result = _run(later, THROUGH_R6)
    assert _forclusion(result) is None
    assert _detail(result, "forclusion_restart_unread") == [
        (date(2023, 6, 1), "rescheduling:tape:none:2023-06-15:rescheduling")
    ]
    assert _detail(result, "forclusion_restart_before_start") == []
    assert _detail(result, "forclusion_start_unread") == []
    same = replace(base, events=(*base.events, _resched(date(2023, 6, 1), source="tape", id="T")))
    result = _run(same, THROUGH_R6)
    assert _detail(result, "forclusion_restart_unread") == []
    assert _detail(result, "forclusion_start_unread") == [
        (
            date(2025, 6, 1),
            "surendettement_measures:incident_before_start:2023-07-01:2023-06-01:rescheduling",
        )
    ]


def test_a_base_reading_cut_before_an_incident_gives_no_forclusion_date() -> None:
    """new:professional-prescription-start-from-a-cut-reading, the forclusion's base reading too:
    #30 paid on its day (2025-09-05), the acceleration of 2025-12-10, and the reading of the first
    incident cut on 2025-09-20 with nothing unpaid by its eve — our servicing ends, the file hors
    calcul (an interest forfeiture), or the table replaced by a rescheduling that restarts nothing
    (made the second by one the tape reports, OQ-120), its own table not imported. #31 (2025-10-05)
    may have fallen unpaid after the cut, before the acceleration: round 7 read « no incident » and
    gave the acceleration's date (2025-12-10 → 2027-12-10), possibly later than R312-35's. No date,
    the note naming the cut (`forclusion_incident_unread`)."""
    paid = [_pay(1, date(2025, 9, 5), 23_485)]
    acc = loan_events(date(2025, 11, 20), date(2025, 12, 10))
    forfeiture = f.Event("F", "interest_forfeiture", date(2025, 9, 20))
    second = (_resched(date(2024, 1, 1), source="tape", id="RT"), _resched(date(2025, 9, 20)))
    for facts, detail in (
        (
            replace(consumer(events=acc, cash=paid), servicing_end=date(2025, 9, 20)),
            "servicing_end",
        ),
        (consumer(events=(*acc, forfeiture), cash=paid), "hors_calcul"),
        (consumer(events=(*acc, *second), cash=paid), "replaced:rescheduling"),
    ):
        result = _run(facts, date(2026, 3, 10))
        assert _forclusion(result) is None, detail
        assert _detail(result, "forclusion_incident_unread") == [(date(2025, 9, 20), detail)]


def test_a_cut_after_an_incident_or_with_no_instalment_before_the_acceleration_keeps_it() -> None:
    """Review round 8, the cut's bounds: our servicing ending on 2025-10-06, the reading dates #31
    (due 2025-10-05, unpaid): 2025-10-05 → 2027-10-05. #30-#33 paid on their days (234,85 € each):
    ending on 2025-12-06, no instalment falls due between the cut and the acceleration of 2025-12-10
    (#34 on 2026-01-05), so it starts the period whatever follows — 2025-12-10 → 2027-12-10 —;
    ending on 2025-12-05, #33 falls due on the cut's day, unread: no date. An acceleration on
    #34's own due date (2026-01-05) after a cut on 2025-12-20 starts it too: #34 unpaid would give
    the same day."""
    one = [_pay(1, date(2025, 9, 5), 23_485)]
    early = replace(consumer(cash=one), servicing_end=date(2025, 10, 6))
    assert _forclusion(_run(early, date(2026, 3, 10))) == (date(2025, 10, 5), date(2027, 10, 5))
    paid = [_pay(m, date(2025, m, 5), 23_485) for m in (9, 10, 11, 12)]
    late = _run(replace(consumer(cash=paid), servicing_end=date(2025, 12, 6)), date(2026, 3, 10))
    assert _forclusion(late) == (date(2025, 12, 10), date(2027, 12, 10))
    assert _detail(late, "forclusion_incident_unread") == []
    on_due = _run(replace(consumer(cash=paid), servicing_end=date(2025, 12, 5)), date(2026, 3, 10))
    assert _forclusion(on_due) is None
    assert _detail(on_due, "forclusion_incident_unread") == [(date(2025, 12, 5), "servicing_end")]
    acc = loan_events(date(2025, 12, 15), date(2026, 1, 5))
    same = replace(consumer(events=acc, cash=paid), servicing_end=date(2025, 12, 20))
    assert _forclusion(_run(same, date(2026, 3, 10))) == (date(2026, 1, 5), date(2028, 1, 5))


def _w_files() -> tuple[f.Facts, f.Facts]:
    """The round 7 reviewer's W2/W10 file (a first rescheduling of 2025-09-01, a table recorded from
    2025-10-20, a second rescheduling on 2025-10-20) and W14 file (two reschedulings before the
    table, 2025-09-01 and 2025-10-01); the contract of 2024-03-01."""
    acc = loan_events(date(2025, 11, 20), date(2025, 12, 10))
    first = _resched(date(2025, 9, 1), id="R1")

    def build(second: date) -> f.Facts:
        events = (*acc, first, _resched(second, id="R2"))
        return replace(
            consumer(events=events),
            schedule=_restart_table(date(2025, 10, 20)),
            contract_date=date(2024, 3, 1),
        )

    return build(date(2025, 10, 20)), build(date(2025, 10, 1))


def test_a_replacement_before_the_first_due_date_and_one_on_it() -> None:
    """Review round 8 (new:r7-own-mutant-survivors, W2 and W10): a first rescheduling (2025-09-01)
    before the recorded table's first due date and a second on it (2025-10-20). The table may be
    the one the second put in place or the first's, replaced by the second on its first day: read
    both ways — never as the first's alone (W2: 4 741,55 € with 181,94 € of interest and
    2025-10-20 → 2027-10-20). The figures stop on 2025-10-20 (4 246,66 €, no interest), the date
    conflict named on the second's day (never the first's: W10), no forclusion date."""
    on_first, _ = _w_files()
    result = _run(on_first, date(2026, 6, 30))
    assert [(s.reason, s.since) for s in result.statuses] == [
        ("schedule_same_day_replacement", date(2025, 10, 20))
    ]
    assert result.totals()["total"] == 424_666
    assert result.totals()["interest"] == 0
    assert _forclusion(result) is None
    assert _detail(result, "forclusion_start_unread") == [
        (date(2025, 10, 20), "rescheduling:same_day")
    ]
    assert _detail(result, "forclusion_second_rescheduling") == [
        (date(2025, 10, 20), "rescheduling")
    ]
    assert _detail(result, "not_yet_due_capital") == [
        (date(2025, 10, 20), "424666:rescheduling:same_day")
    ]


def test_of_two_replacements_before_the_first_due_date_the_later_put_the_table_in_place() -> None:
    """Review round 8 (W14): two reschedulings before the recorded table's first due date
    (2025-09-01, 2025-10-01, the table from 2025-10-20): the later put it in place (the window's
    floor), so the first's own table is not recorded: no date (`not_recorded:none`), never the
    table read as the first's (W14: 2025-10-20 → 2027-10-20)."""
    _, two = _w_files()
    result = _run(two, date(2026, 6, 30))
    assert _forclusion(result) is None
    assert _detail(result, "forclusion_restart_unread") == [
        (date(2025, 9, 1), "rescheduling:not_recorded:none")
    ]
    assert _detail(result, "forclusion_second_rescheduling") == [
        (date(2025, 10, 1), "rescheduling")
    ]


def test_the_first_replacement_of_a_rebuilt_table_replaces_it() -> None:
    """Review round 8: the contract's own table, rebuilt from its terms, is replaced by the first
    recorded replacement (a rescheduling of 2025-09-20), never a later one (2026-01-10): the
    figures stop on 2025-09-20, the capital not yet due on its eve held: the capital after #30
    (2025-09-05), 4 246,66 - 213,62 = 4 033,04 €."""
    events = (_resched(date(2025, 9, 20)), _resched(date(2026, 1, 10), id="RES-2"))
    result = _run(_rebuilt(consumer(events=events)), date(2026, 3, 10))
    assert [(s.reason, s.since) for s in result.statuses] == [
        ("schedule_replaced", date(2025, 9, 20))
    ]
    assert _detail(result, "not_yet_due_capital") == [(date(2025, 9, 20), "403304:rescheduling")]


def test_a_cut_s_bound_never_passes_a_later_replacement() -> None:
    """Review round 8: our servicing ends on 2025-09-20 (#30 paid on its day), a rescheduling
    recorded on 2025-09-25 restarts nothing (one the tape reports on 2024-01-01 made it the
    second), the acceleration of 2025-09-30. The table recorded falls due next on 2025-10-05, after
    the acceleration, but the rescheduling's own table, from 2025-09-25, may fall due before it:
    no date, never the acceleration's (2025-09-30 → 2027-09-30)."""
    events = (
        *loan_events(date(2025, 9, 10), date(2025, 9, 30)),
        _resched(date(2024, 1, 1), source="tape", id="RT"),
        _resched(date(2025, 9, 25)),
    )
    paid = [_pay(1, date(2025, 9, 5), 23_485)]
    facts = replace(consumer(events=events, cash=paid), servicing_end=date(2025, 9, 20))
    result = _run(facts, date(2026, 3, 10))
    assert _forclusion(result) is None
    assert _detail(result, "forclusion_incident_unread") == [(date(2025, 9, 20), "servicing_end")]


def test_only_the_tape_s_facts_are_read_as_the_tape_s() -> None:
    """Review round 8: the contract's own table (rebuilt from its terms, first due 2023-04-05), a
    rescheduling the tape reports on 2023-03-10 and one recorded on 2023-03-20, the second (OQ-120)
    — it replaced the contract's table, as a recorded fact (`schedule_replaced`). The start is not
    read because of the tape's fact, named with its own date (`tape:2023-03-10`), never the
    recorded rescheduling said « connu du seul fichier du cédant »."""
    events = (_resched(date(2023, 3, 10), source="tape", id="RT"), _resched(date(2023, 3, 20)))
    result = _run(_rebuilt(consumer(events=events)), date(2026, 3, 10))
    assert _forclusion(result) is None
    assert _detail(result, "forclusion_start_unread") == [
        (date(2023, 3, 10), "rescheduling:tape:2023-03-10:rescheduling")
    ]
    assert [(s.reason, s.since) for s in result.statuses] == [
        ("schedule_replaced", date(2023, 3, 20))
    ]


# -- review round 9 --------------------------------------------------------------------------------


def test_of_two_tape_replacements_before_the_first_due_date_the_latest_is_named() -> None:
    """Review round 9 (new:r8-own-mutant-survivors, O2): two reschedulings the seller's tape alone
    reports (2023-05-01, 2023-06-01) before the recorded table's first due date (2023-07-05): the
    latest, the one that may have put the table in place, dates the note, never the earliest. Each
    is noted as the tape's."""
    result = _run(
        _taped(
            date(2023, 7, 5),
            _resched(date(2023, 5, 1), source="tape", id="T1"),
            _resched(date(2023, 6, 1), source="tape", id="T2"),
        ),
        date(2026, 3, 10),
    )
    assert _forclusion(result) is None
    assert _detail(result, "forclusion_start_unread") == [
        (date(2023, 6, 1), "rescheduling:tape:2023-06-01:rescheduling")
    ]
    assert _detail(result, "forclusion_tape_fact") == [
        (date(2023, 5, 1), "rescheduling"),
        (date(2023, 6, 1), "rescheduling"),
    ]


def test_only_a_tape_replacement_of_the_loan_leaves_its_start_unread() -> None:
    """Review round 9 (O3, O4): a fact of the tape that replaces no table (an acknowledgement, a
    court claim, a notice of 2023-06-01), or a rescheduling of another loan, says nothing of the
    recorded table: the start is read on it (the opening of 4 246,66 €, #18: 2024-12-05 →
    2026-12-05, computed by hand in `test_a_tape_replacement_on_or_after_the_table_s_first_due_
    date`). This loan's own rescheduling leaves it unread."""
    day = date(2023, 6, 1)
    kept = [
        f.Event("T", kind, day, source="tape")
        for kind in ("acknowledgement", "court_claim_filed", "formal_notice")
    ]
    kept.append(replace(_resched(day, source="tape", id="T"), item_id="L-2"))
    for event in kept:
        result = _run(_taped(date(2023, 7, 5), event), date(2026, 3, 10))
        assert _forclusion(result) == (date(2024, 12, 5), date(2026, 12, 5)), event
        assert _detail(result, "forclusion_start_unread") == [], event
    own = replace(_resched(day, source="tape", id="T"), item_id="L-1")
    result = _run(_taped(date(2023, 7, 5), own), date(2026, 3, 10))
    assert _forclusion(result) is None
    assert _detail(result, "forclusion_start_unread") == [
        (day, "rescheduling:tape:2023-06-01:rescheduling")
    ]


def test_the_tape_s_measures_are_named_as_measures() -> None:
    """Review round 9 (O27): measures the tape alone reports on 2023-06-01, before the recorded
    table's first due date, no restart recorded: the note names measures, never a rescheduling."""
    taped = f.Event("T", "surendettement_measures", date(2023, 6, 1), source="tape")
    result = _run(_taped(date(2023, 7, 5), taped), date(2026, 3, 10))
    assert _forclusion(result) is None
    assert _detail(result, "forclusion_start_unread") == [
        (date(2023, 6, 1), "surendettement_measures:tape:2023-06-01:surendettement_measures")
    ]


def test_a_reading_that_ends_on_through_is_not_cut() -> None:
    """Review round 9 (O5): #30 paid on its day, no acceleration, our servicing ending on
    2025-09-20. Computed through 2025-09-19, its eve, every day is read: no incident, no note.
    Through 2025-09-20, the reading stops the day before: an instalment may fall unpaid after it."""
    paid = [_pay(1, date(2025, 9, 5), 23_485)]
    facts = replace(consumer(events=QUIET, cash=paid), servicing_end=date(2025, 9, 20))
    for through, notes in (
        (date(2025, 9, 19), []),
        (date(2025, 9, 20), [(date(2025, 9, 20), "servicing_end")]),
    ):
        result = _run(facts, through)
        assert _forclusion(result) is None, through
        assert _detail(result, "forclusion_incident_unread") == notes, through
        assert _detail(result, "forclusion_start_unread") == [], through


def test_a_restart_after_our_start_on_a_table_after_a_tape_replacement() -> None:
    """Review round 9 (O12): the tape's rescheduling of 2023-06-01 before the recorded table's
    first due date, and measures recorded on 2025-10-01, after our start: whether the forclusion
    ran out before them is read on a table that may not be the one in force from the contract, as
    before our start — no date, never « expirait le 05/09/2025 » (the opening of 8 000,00 € read
    from 2023-09-05 on the recorded table)."""
    tape = _resched(date(2023, 6, 1), source="tape", id="T")
    measures = f.Event("MES", "surendettement_measures", date(2025, 10, 1))
    for opening in (424_666, 800_000):
        result = _run(_taped(date(2023, 7, 5), tape, measures, opening=opening), date(2026, 3, 10))
        assert _forclusion(result) is None, opening
        assert _detail(result, "forclusion_restart_after_acquired") == [], opening
        assert _detail(result, "forclusion_start_unread") == [
            (date(2025, 10, 1), "surendettement_measures:tape:2023-06-01:rescheduling")
        ], opening


def test_a_restart_once_our_servicing_ended_or_hors_calcul_is_said_unread_by_that() -> None:
    """Review round 9: a rescheduling recorded on 2025-10-01 on a contract of 2023-12-01 (at most
    two years old then), our servicing ended — or the file hors calcul, an interest forfeiture —
    before it (2025-09-20) or on its day: the first incident after it is not read. The card says
    « la gestion du dossier a pris fin » or « le dossier est hors calcul », never « depuis »: it may
    be before the restart. The start read before it, #30 (2025-09-05), is kept."""
    for stop in (date(2025, 9, 20), date(2025, 10, 1)):
        base = replace(
            consumer(events=(_resched(date(2025, 10, 1)),)), contract_date=date(2023, 12, 1)
        )
        forfeited = (*base.events, f.Event("F", "interest_forfeiture", stop))
        for facts, cause in (
            (replace(base, servicing_end=stop), "servicing_end"),
            (replace(base, events=forfeited), "hors_calcul"),
        ):
            result = _run(facts, date(2026, 3, 10))
            assert _forclusion(result) == (date(2025, 9, 5), date(2027, 9, 5)), (stop, cause)
            assert _detail(result, "forclusion_restart_unread") == [
                (date(2025, 10, 1), f"rescheduling:{cause}:kept")
            ], (stop, cause)


def test_a_tape_fact_ops_recorded_on_its_day_is_not_the_tape_s_alone() -> None:
    """Review round 9: a rescheduling the seller's tape reports on the day of the one ops recorded
    with its agreement is that agreement (review round 8): never noted « connu du seul fichier du
    cédant […] tant qu'il n'est pas enregistré avec l'avenant signé ». The day before, it is the
    tape's alone (noted, and it makes the recorded one the second), as measures of that day are."""
    recorded = _resched(date(2025, 9, 20))
    for taped, notes, second in (
        (_resched(date(2025, 9, 20), source="tape", id="T"), [], []),
        (
            _resched(date(2025, 9, 19), source="tape", id="T"),
            [(date(2025, 9, 19), "rescheduling")],
            [(date(2025, 9, 20), "rescheduling:tape")],
        ),
        (
            f.Event("T", "surendettement_measures", date(2025, 9, 20), source="tape"),
            [(date(2025, 9, 20), "surendettement_measures")],
            [],
        ),
    ):
        result = _run(consumer(events=(recorded, taped)), date(2026, 3, 10))
        assert _detail(result, "forclusion_tape_fact") == notes, taped
        assert _detail(result, "forclusion_second_rescheduling") == second, taped
    # the contract's own table, rebuilt from its terms, replaced that day: a recorded fact, never
    # « connu du seul fichier du cédant » (one the tape alone reports before it is)
    day = date(2023, 3, 20)
    pair = (_resched(day), _resched(day, source="tape", id="T"))
    early = _resched(date(2023, 3, 10), source="tape", id="T0")
    result = _run(_rebuilt(consumer(events=(*pair, early))), date(2026, 3, 10))
    assert _forclusion(result) is None
    assert _detail(result, "forclusion_start_unread") == [
        (date(2023, 3, 10), "rescheduling:tape:2023-03-10:rescheduling")
    ]


# -- review round 10 -------------------------------------------------------------------------------


def test_a_tape_fact_another_loan_s_recorded_one_does_not_cover_is_noted() -> None:
    """Review round 10 (new:r9-own-mutant-survivors, A1): two loans; the tape reports a rescheduling
    of L-1 on 2025-09-20, ops recorded L-2's of that day: L-1's is still the tape's alone (noted on
    L-1), L-2's is recorded (read, never noted as the tape's)."""
    day = date(2025, 9, 20)
    base = consumer(events=QUIET)
    second = sc.rebuild(
        "L-2",
        principal_minor=1_000_000,
        rate_micro=6_000_000,
        months=48,
        first_due=date(2023, 4, 5),
    )
    facts = replace(
        base,
        items=(
            *base.items,
            f.Item("L-2", "loan_principal", due_date=None, issue_date=date(2023, 3, 1)),
        ),
        deltas=(*base.deltas, f.Delta("L-2", "principal", base.servicing_start, 424_666)),
        schedule=(*base.schedule, *second),
        events=(
            replace(_resched(day, source="tape", id="T"), item_id="L-1"),
            replace(_resched(day), item_id="L-2"),
        ),
    )
    result = _run(facts, date(2026, 3, 10))
    assert [
        (n.item_id, n.date, n.detail) for n in result.notes if n.code == "forclusion_tape_fact"
    ] == [("L-1", day, "rescheduling")]


def test_a_tape_fact_on_a_later_recorded_one_s_day_is_that_one() -> None:
    """Review round 10 (A2): a rescheduling recorded on 2025-09-20, then measures on 2025-10-20 the
    tape reports too: recorded with their document, they are never noted « connus du seul fichier du
    cédant », whatever their rank among the recorded facts."""
    measures = f.Event("MES", "surendettement_measures", date(2025, 10, 20))
    events = (_resched(date(2025, 9, 20)), measures)
    taped = replace(measures, id="T", source="tape")
    result = _run(consumer(events=(*events, taped)), date(2026, 3, 10))
    assert _detail(result, "forclusion_tape_fact") == []
    alone = _run(consumer(events=(events[0], taped)), date(2026, 3, 10))
    assert _detail(alone, "forclusion_tape_fact") == [
        (date(2025, 10, 20), "surendettement_measures")
    ]


def test_the_earliest_rescheduling_of_the_tape_makes_a_recorded_one_the_second() -> None:
    """Review round 10 (A5; OQ-120): the tape's reschedulings of 2025-09-10 and 2025-10-10 around
    the one ops recorded on 2025-09-20: the tape's first precedes it, so it is the second — read
    against the tape's last alone, it would be the first and restart the forclusion."""
    recorded = _resched(date(2025, 9, 20))
    before = _resched(date(2025, 9, 10), source="tape", id="T1")
    after = _resched(date(2025, 10, 10), source="tape", id="T2")
    result = _run(consumer(events=(before, recorded, after)), date(2026, 3, 10))
    assert _detail(result, "forclusion_second_rescheduling") == [
        (date(2025, 9, 20), "rescheduling:tape")
    ]
    assert _detail(result, "forclusion_restart_unread") == []
    later_only = _run(consumer(events=(recorded, after)), date(2026, 3, 10))
    assert _detail(later_only, "forclusion_second_rescheduling") == []
    assert _detail(later_only, "forclusion_restart_unread") == [
        (date(2025, 9, 20), "rescheduling:not_recorded:kept")
    ]


def test_the_tape_s_measures_never_make_a_recorded_rescheduling_the_second() -> None:
    """Review round 10 (A6): « […] le premier aménagement ou rééchelonnement […] » counts
    reschedulings only: measures the tape reports on 2025-09-10 leave the rescheduling recorded on
    2025-09-20 the first. It restarts the forclusion; its table is not recorded and no incident was
    read before it (#30 paid on its day): no date, never #31's — nor #30's."""
    paid = [_pay(1, date(2025, 9, 5), 23_485)]
    taped = f.Event("T", "surendettement_measures", date(2025, 9, 10), source="tape")
    events = (taped, _resched(date(2025, 9, 20)))
    result = _run(consumer(events=events, cash=paid), date(2026, 3, 10))
    assert _forclusion(result) is None
    assert _detail(result, "forclusion_second_rescheduling") == []
    assert _detail(result, "forclusion_tape_fact") == [
        (date(2025, 9, 10), "surendettement_measures")
    ]


def test_the_latest_tape_replacement_is_the_latest_by_date_whatever_its_id() -> None:
    """Review round 10 (A13): the files' ids are uuids, never in the order of their dates: of the
    tape's reschedulings of 2023-05-01 (id T9) and 2023-06-01 (T1) before the recorded table's first
    due date (2023-07-05), the note names the latest by date, and both are noted in date order."""
    result = _run(
        _taped(
            date(2023, 7, 5),
            _resched(date(2023, 5, 1), source="tape", id="T9"),
            _resched(date(2023, 6, 1), source="tape", id="T1"),
        ),
        date(2026, 3, 10),
    )
    assert _detail(result, "forclusion_start_unread") == [
        (date(2023, 6, 1), "rescheduling:tape:2023-06-01:rescheduling")
    ]
    assert _detail(result, "forclusion_tape_fact") == [
        (date(2023, 5, 1), "rescheduling"),
        (date(2023, 6, 1), "rescheduling"),
    ]


# -- on M3b-3's final head: a loan whose own contract is outside its pack's span ------------------


def _second_loan(issued: date, principal: int = 430_000) -> f.Facts:
    """The pre-CCD2 file with a second loan like the first, L-2, its contract (its issue date) of
    `issued`; the accelerations and notice are the file's."""
    facts = _two_loans(consumer(principal=principal), "L-2")
    items = [replace(i, issue_date=issued) if i.id == "L-2" else i for i in facts.items]
    return replace(facts, items=tuple(items))


def test_a_loan_concluded_from_the_day_the_pack_ends_is_hors_calcul() -> None:
    """Each loan's contract date is its own (M3b-3 review round 1, LAW-5): in a file of the pre-CCD2
    pack a loan concluded on 2026-11-20 is outside its span (ord. 2025-880 art. 99), hors calcul
    from our start, its dates named; one of the day before is computed as the first."""
    r = _run(_second_loan(date(2026, 11, 20)), date(2026, 3, 10))
    assert [(x.state, x.reason, x.item_id, x.since, x.detail) for x in r.statuses] == [
        (
            "hors_calcul",
            "outside_coverage",
            "L-2",
            date(2025, 8, 20),
            "contract_date_before:2026-11-20:2026-11-20",
        )
    ]
    computed = [x.item_id for x in r.lines] + [x.item_id for x in r.charges]
    assert {*computed, *(x.item_id for x in r.schedule_interest)} == {"L-1"}
    before = _run(_second_loan(date(2026, 11, 19)), date(2026, 3, 10))
    assert before.statuses == ()
    assert {x.item_id for x in before.charges} == {"L-1", "L-2"}


def test_only_a_loan_has_a_contract_date_of_its_own() -> None:
    """A judgment's head dated after the pack's span ends is no contract: never hors calcul."""
    facts = consumer(events=QUIET)
    head = f.Item("J-1", "judgment_head", due_date=None, issue_date=date(2026, 11, 20))
    delta = f.Delta("J-1", "principal", facts.servicing_start, 10_000)
    facts = replace(facts, items=(*facts.items, head), deltas=(*facts.deltas, delta))
    assert _run(facts, date(2026, 3, 10)).statuses == ()


@pytest.mark.parametrize("ended", [date(2025, 9, 1), date(2025, 9, 3)])
def test_an_unread_incident_names_the_first_day_nothing_is_computed_from(ended: date) -> None:
    """Our servicing ended on one day and the file hors calcul on another (an interest forfeiture),
    before #30 (2025-09-05): nothing is computed from the first of the two, which the note names."""
    forfeited = date(2025, 9, 2)
    facts = consumer(events=(f.Event("F", "interest_forfeiture", forfeited),))
    result = _run(replace(facts, servicing_end=ended), date(2026, 3, 10))
    assert _forclusion(result) is None
    assert _detail(result, "forclusion_incident_unread") == [
        (ended, "servicing_end") if ended < forfeited else (forfeited, "hors_calcul")
    ]


@pytest.mark.parametrize("cause", ["servicing_end", "hors_calcul"])
def test_a_forclusion_never_runs_out_on_days_not_computed(cause: str) -> None:
    """A loan of twelve instalments, the last due on 2024-09-05, the first short of capital on
    2024-04-05 (4 246,66 € at our start, #7 leaves 4 239,54 €), so a forclusion on 2026-04-05; our
    servicing ended, or the file hors
    calcul, on 2026-03-01: what was paid since is not ours to read, and a rescheduling recorded on
    2026-06-01 is never said « postérieur à la forclusion »: no date, the note says why."""
    stop = date(2026, 3, 1)
    table = sc.rebuild(
        "L-1",
        principal_minor=1_000_000,
        rate_micro=6_000_000,
        months=12,
        first_due=date(2023, 10, 5),
    )
    facts = replace(consumer(events=QUIET), schedule=tuple(table), contract_date=date(2023, 9, 1))
    assert _forclusion(_run(facts, stop)) == (date(2024, 4, 5), date(2026, 4, 5))
    events = [_resched(date(2026, 6, 1))]
    if cause == "hors_calcul":
        events.append(f.Event("F", "interest_forfeiture", stop))
    else:
        facts = replace(facts, servicing_end=stop)
    result = _run(replace(facts, events=tuple(events)), date(2026, 7, 1))
    assert _forclusion(result) is None
    assert _detail(result, "forclusion_restart_after_acquired") == []
    assert _detail(result, "forclusion_start_unread") == [
        (date(2026, 6, 1), f"rescheduling:{cause}")
    ]


def test_a_loan_outside_the_span_is_read_to_our_start_only() -> None:
    """Nothing is posted of it from our start, so its first incident is read the day before: of
    4 300,00 € of capital at our start 53,34 € are due, #29's (2025-08-05), as the same loan in the
    span; read past our start without its interest, #30's came out, a month later (claims more).
    Nothing due at our start, no incident is read and one may follow: no date, never the
    acceleration's, and the note says why."""
    for issued in (date(2023, 3, 1), date(2026, 11, 20)):
        r = _run(_second_loan(issued), date(2026, 3, 10))
        assert {(x.item_id, x.start) for x in r.limitation} == {
            ("L-1", date(2025, 8, 5)),
            ("L-2", date(2025, 8, 5)),
        }
    r = _run(_second_loan(date(2026, 11, 20), principal=424_666), date(2026, 3, 10))
    assert [(x.item_id, x.start) for x in r.limitation] == [("L-1", date(2025, 9, 5))]
    assert [
        (n.item_id, n.date, n.detail) for n in r.notes if n.code == "forclusion_incident_unread"
    ] == [("L-2", date(2025, 8, 20), "outside_coverage")]


@pytest.mark.parametrize(
    ("day", "code", "detail"),
    [
        # before our start or after it, a restart of a loan outside the span reads nothing after it
        (date(2025, 8, 10), "forclusion_start_unread", "rescheduling:before_start:2023-04-05"),
        (date(2025, 9, 20), "forclusion_start_unread", "rescheduling:outside_coverage"),
    ],
)
def test_a_restart_of_a_loan_outside_the_span(day: date, code: str, detail: str) -> None:
    facts = _second_loan(date(2026, 11, 20), principal=424_666)
    contract = tuple(replace(x, item_id="L-2") for x in _contract_table())
    facts = replace(
        facts,
        schedule=(*(x for x in facts.schedule if x.item_id == "L-1"), *contract),
        events=(f.Event("RES", "rescheduling", day, "L-2"),),
    )
    r = _run(facts, date(2026, 3, 10))
    assert [(n.date, n.detail) for n in r.notes if n.code == code] == [(day, detail)]
    assert {x.item_id for x in r.limitation} == {"L-1"}


def test_a_late_interest_booked_before_the_step_that_paid_it_is_paid() -> None:
    """0,01 € of #29's capital owed, #30 due. 100,00 € credited on 2025-09-10 are allocated on
    2025-09-20: #30's 21,23 € of interest, the 50,00 € of late interest a correction booked on
    2025-09-15, 28,77 € of capital. 184,86 € stay unpaid, #30's."""
    acceleration = f.Event("DT", "acceleration", date(2025, 10, 4), source="tape")
    paid = replace(_pay(1, date(2025, 9, 10), 10_000), date=date(2025, 9, 20))
    facts = consumer(principal=424_667, events=(acceleration,), cash=(paid,))
    result = _run(_booked(facts, date(2025, 9, 15), late_interest=5_000), date(2025, 11, 1))
    assert _starts(result) == [date(2025, 9, 5)]


def test_what_the_bank_left_of_a_payment_leaves_the_capital_last() -> None:
    """50,00 € of #29's capital and 100,00 € of costs owed, #30 due: 384,85 € of 2025-09-10 paid
    all, allocated at once or in two steps. The bank leaves 100,00 €: #30's 21,23 € of interest,
    then 78,77 € of the costs, nothing of the capital. 263,62 € are unpaid, 28,77 € of them #29's,
    as when 100,00 € are paid alone."""
    acceleration = f.Event("DT", "acceleration", date(2025, 10, 4), source="tape")
    back = date(2025, 10, 20)
    paid = replace(_pay(1, date(2025, 9, 10), 38_485), payment_id="P-1")
    alone = replace(paid, amount_minor=10_000)
    part = replace(alone, id="VIR-1b", date=back, again=True)
    one = replace(paid, amount_minor=12_123, returned_on=back)
    two = replace(one, id="VIR-2", date=date(2025, 9, 20), amount_minor=26_362)
    for cash in ((alone,), (replace(paid, returned_on=back), part), (one, two, part)):
        facts = consumer(principal=429_666, events=(acceleration,), cash=cash)
        result = _run(_booked(facts, date(2025, 9, 1), procedure_cost=10_000), date(2025, 11, 1))
        assert _starts(result) == [date(2025, 8, 5)]


def test_what_the_bank_left_of_a_payment_pays_the_contract_s_interest_before_the_late_one() -> None:
    """#29's capital and 10,00 € of #28's owed with 100,00 € of late interest, #30 due: a payment of
    2025-09-10 paid all. The 100,00 € the bank leaves pay #30's 21,23 € of interest first: more than
    #28's 10,00 €, so #29 is the first unpaid."""
    acceleration = f.Event("DT", "acceleration", date(2025, 10, 4), source="tape")
    back, behind = date(2025, 10, 20), LINES[28].capital_minor + 1_000
    paid = replace(_pay(1, date(2025, 9, 10), behind + 33_485), payment_id="P-1")
    alone = replace(paid, amount_minor=10_000)
    part = replace(alone, id="VIR-1b", date=back, again=True)
    for cash in ((alone,), (replace(paid, returned_on=back), part)):
        facts = consumer(principal=424_666 + behind, events=(acceleration,), cash=cash)
        facts = _booked(facts, facts.servicing_start, late_interest=10_000)
        assert _starts(_run(facts, date(2025, 11, 1))) == [date(2025, 8, 5)]


def test_a_late_interest_taken_back_alone_moves_the_start_without_a_note() -> None:
    """COMPLIANCE OQ-118's exception, as the card has it: 100,00 € of late interest owed at our
    opening, #30 unpaid. 100,00 € of 2025-08-25 pay that interest, and no instalment; the bank takes
    them back after the acceleration: read as never made, they leave 334,85 € unpaid, of #29 too."""
    acceleration = f.Event("DT", "acceleration", date(2025, 10, 4), source="tape")
    for back, start in ((None, date(2025, 9, 5)), (date(2025, 10, 20), date(2025, 8, 5))):
        cash = (_pay(1, date(2025, 8, 25), 10_000, back),)
        facts = consumer(events=(acceleration,), cash=cash)
        facts = _booked(facts, facts.servicing_start, late_interest=10_000)
        result = _run(facts, date(2025, 11, 1))
        assert [x.component for x in result.cash[0].lines] == ["late_interest"]
        assert _starts(result) == [start]
        assert _detail(result, "forclusion_returned_payment") == []
