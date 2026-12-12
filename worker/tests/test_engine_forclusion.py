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

from engine_helpers import consumer, loan_events, notice, pro, tables
from hypothesis import example, given, settings
from hypothesis import strategies as st

from collectoo_worker import rule_packs
from collectoo_worker.engine import facts as f
from collectoo_worker.engine import packs
from collectoo_worker.engine import plan as pl
from collectoo_worker.engine import schedule as sc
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


def test_a_replacement_on_a_table_s_first_due_date_replaces_it() -> None:
    """UI-13 (E11): a rescheduling dated on the recorded table's first due date is read as that
    table's replacement (in force from its first day), never as the one that put it in place: the
    table is never read past it."""
    facts = replace(
        consumer(events=(_resched(date(2025, 10, 20)),)),
        schedule=_restart_table(date(2025, 10, 20)),
        contract_date=date(2023, 9, 20),
    )
    result = _run(facts, date(2026, 6, 30))
    assert _detail(result, "forclusion_restart_unread") == [
        (date(2025, 10, 20), "rescheduling:not_recorded:none")
    ]
    assert _forclusion(result) is None


def test_the_base_incident_is_read_the_day_before_the_acceleration() -> None:
    """UI-13 (E15): example 1, the arrears #30-#33 paid on 2025-12-20, after the acceleration of
    2025-12-10: the incident is read on 2025-12-09 (#30), never at through (#35, 2026-02-05)."""
    facts = consumer(cash=[_pay(1, date(2025, 12, 20), 93_940)])
    assert _forclusion(_run(facts, date(2026, 3, 10))) == (date(2025, 9, 5), date(2027, 9, 5))


def test_the_seller_s_declared_interest_counts_in_the_arrears() -> None:
    """UI-13 (E16): the opening's declared interest unpaid (234,85 €) is an instalment's sum
    unpaid: on 2025-09-10 the arrears (#30 and it) reach #29 (2025-08-05), never #30 alone."""
    base = consumer(events=QUIET)
    facts = replace(
        base,
        deltas=(*base.deltas, f.Delta("L-1", "accrued_interest", date(2025, 8, 20), 23_485)),
    )
    assert _forclusion(_run(facts, date(2025, 9, 10))) == (date(2025, 8, 5), date(2027, 8, 5))
    assert _forclusion(_run(base, date(2025, 9, 10))) == (date(2025, 9, 5), date(2027, 9, 5))


def test_the_counted_acceleration_s_own_notice_is_noted() -> None:
    """UI-1: a tape acceleration on the counted acceleration's day, resting on a 60-day notice, is
    never the one the note reads: the counted one rests on 15 days."""
    long = notice(date(2025, 11, 1), sent=date(2025, 11, 1), days=60, id="MED-0")
    tape = f.Event(
        "DT-0",
        "acceleration",
        date(2025, 12, 10),
        details={"notice_event_id": "MED-0"},
        source="tape",
    )
    facts = consumer(events=(long, tape, *loan_events(date(2025, 11, 20), date(2025, 12, 10))))
    assert _detail(_run(facts, date(2026, 3, 10)), "notice_delay_not_assessed") == [
        (date(2025, 12, 10), "15")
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
    939,40 € back to the capital owed: read that day, #30 (2025-09-05) has run its two years, so the
    rescheduling of 2027-10-03 comes after the forclusion is acquired."""
    base = consumer(events=(_resched(date(2027, 10, 3)),), cash=[_pay(1, date(2026, 1, 1), 93_940)])
    facts = replace(
        base, deltas=(*base.deltas, f.Delta("L-1", "principal", date(2027, 10, 1), 93_940))
    )
    result = _run(facts, date(2027, 12, 31))
    assert _detail(result, "forclusion_restart_after_acquired") == [
        (date(2027, 10, 3), "rescheduling:2027-09-05")
    ]
    assert _forclusion(result) == (date(2025, 9, 5), date(2027, 9, 5))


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
    more: no date, the note naming the contract's date. The contract at most two years old at it
    (2023-09-01): it cannot have been, and the date read before it is kept (claims less)."""
    acc = loan_events(date(2025, 11, 20), date(2025, 12, 10))
    facts = consumer(principal=470_000, events=(*acc, _resched(date(2025, 6, 20))))
    result = _run(facts, date(2026, 3, 10))
    assert _forclusion(result) is None
    assert _detail(result, "forclusion_start_unread") == [
        (date(2025, 6, 20), "rescheduling:before_start:2023-03-01")
    ]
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
    € (arrears from #9, 2023-12-05: 9 000,00 - 4 246,66 = 4 753,34 €, twenty-one instalments of
    234,85 € back from #29). No day of ours precedes it: whether the forclusion ran out before it is
    not read, the contract being more than two years old — no date. The day after our start, our
    start is read (the opening estimate, no restart before it: 2023-12-05 → 2025-12-05, not run out
    by 2025-08-20) and kept."""
    claimed = ("contractual_interest",)
    on_start = _run(
        consumer(principal=900_000, events=(_resched(date(2025, 8, 20)),), claimed=claimed),
        date(2026, 3, 10),
    )
    assert _forclusion(on_start) is None
    assert _detail(on_start, "forclusion_start_unread") == [
        (date(2025, 8, 20), "rescheduling:before_start:2023-03-01")
    ]
    after = _run(
        consumer(principal=900_000, events=(_resched(date(2025, 8, 21)),), claimed=claimed),
        date(2026, 3, 10),
    )
    assert _forclusion(after) == (date(2023, 12, 5), date(2025, 12, 5))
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
