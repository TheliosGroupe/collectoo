"""One unit test per rule of the engine (design §8.2, §8.5, §8.6; ROADMAP M3-04, M3-06; plan
docs/design/m3a-4-plan.md §2), on the M3a-2 fixture packs (design §7.2-§7.5 shapes) and the real
rate tables. Amounts are written as their segment (base, rate, days, basis): which days, base and
rate a rule gives is what is tested here; the arithmetic is tested in test_engine_numbers.py and the
worked examples in the golden cases."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from datetime import date, timedelta

import pytest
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
    run,
    synthetic_book,
    tables,
    with_,
)

from collectoo_worker import rule_packs
from collectoo_worker.engine import facts as f
from collectoo_worker.engine import l313_3, limitation, packs, rules
from collectoo_worker.engine.daycount import Conventions
from collectoo_worker.engine.numbers import segment_amount as seg
from collectoo_worker.engine.packs import Pack, RulePackInvalid
from collectoo_worker.engine.replay import Replay, replay
from collectoo_worker.engine.schedule import rebuild


def real_b2b() -> Pack:
    """The committed b2b_invoice pack (M3b-1)."""
    return rule_packs.load_file(
        rule_packs.RULE_PACKS / "b2b_invoice.commercial_b2b" / "2019-04-26.r1.yaml"
    )


AS_WRITTEN = Conventions(first_day_offset=0, year="ACT/365F", rounding="half_up_per_line")


def spans(
    r: Replay, component: str, item: str | None = None
) -> list[tuple[date, date, int, int, int]]:
    """(from, to, base, rate, amount) of a component's segment lines."""
    return [
        (x.start, x.end, x.base_minor, x.rate_micro, x.amount_minor)
        for x in r.lines
        if x.component == component and (item is None or x.item_id == item)
    ]


def charges(r: Replay, component: str) -> list[tuple[str, date, int, bool]]:
    return [
        (c.item_id, c.date, c.amount_minor, c.held) for c in r.charges if c.component == component
    ]


def statuses(r: Replay) -> set[tuple[str, str, str | None, str | None]]:
    return {(s.state, s.reason, s.item_id, s.component) for s in r.statuses}


def notes(r: Replay) -> set[str]:
    return {x.code for x in r.notes}


# -- starts (design §8.5; D1) ---------------------------------------------------------------------


def test_b2b_penalties_start_the_day_after_the_due_date_d1() -> None:
    r = run(b2b(), B2B, date(2026, 5, 1))
    assert spans(r, "late_penalty") == [
        (
            date(2026, 4, 2),
            date(2026, 5, 1),
            1_200_000,
            7_860_000,
            seg(1_200_000, 7_860_000, 29, 365),
        )
    ]


def test_the_as_written_convention_starts_on_the_due_date() -> None:
    r = run(b2b(), B2B, date(2026, 5, 1), conventions=AS_WRITTEN)
    assert spans(r, "late_penalty") == [
        (
            date(2026, 4, 1),
            date(2026, 5, 1),
            1_200_000,
            7_860_000,
            seg(1_200_000, 7_860_000, 30, 365),
        )
    ]


def test_b2c_legal_interest_starts_the_day_after_the_notice_is_received() -> None:
    r = run(b2c(), B2C, date(2026, 6, 1))
    assert spans(r, "legal_interest") == [
        (date(2026, 3, 21), date(2026, 6, 1), 48_000, 2_620_000, seg(48_000, 2_620_000, 72, 365))
    ]
    assert r.statuses == ()


@pytest.mark.parametrize(
    ("events", "reason"),
    [
        ((), "notice_missing"),
        ((notice(None, sent=date(2026, 3, 17)),), "notice_without_receipt"),
        ((notice(date(2026, 3, 20), source="tape"),), "notice_missing"),
        ((notice(date(2026, 3, 20), item="OTHER"),), "notice_missing"),
        (
            (
                notice(date(2026, 3, 20)),
                f.Event("V", "formal_notice", date(2026, 3, 20), voids="MED"),
            ),
            "notice_missing",
        ),
    ],
    ids=["none", "no-receipt", "tape-only", "other-item", "voided"],
)
def test_b2c_without_a_usable_notice_computes_nothing_and_says_why(
    events: tuple[f.Event, ...], reason: str
) -> None:
    r = run(b2c(events=events), B2C, date(2026, 9, 30))
    assert r.lines == ()
    assert statuses(r) == {("blocked", reason, "FAC-1", "legal_interest")}
    assert r.totals()["total"] == 48_000


def test_a_tape_event_is_noted() -> None:
    r = run(b2c(events=(notice(date(2026, 3, 20), source="tape"),)), B2C, date(2026, 9, 30))
    assert "tape_event_ignored" in notes(r)


def test_a_missing_due_date_blocks_the_file() -> None:
    """The pack's `inputs:` require item.due_date (M3b-1, MATH-LAW-2; L441-10 I's default runs from
    a receipt we do not know): the file is blocked, per item, nothing computed."""
    r = run(b2b(due=None), B2B, date(2026, 9, 30))
    assert r.lines == () and r.charges == () and not r.computable
    assert statuses(r) == {("blocked", "input_missing", "F-1", None)}


def test_a_due_date_missing_where_no_input_requires_it_blocks_the_rules_that_read_it() -> None:
    """Without the pack's `inputs:` entry, the M3a-4 behaviour: each rule anchored on the due date
    is blocked for that item."""
    pack = edited_pack(B2B, ("  item.due_date: {type: date, required: true}", ""))
    r = run(b2b(due=None), B2B, date(2026, 9, 30), pack=pack)
    assert r.lines == () and r.charges == ()
    assert statuses(r) == {
        ("blocked", "due_date_missing", "F-1", "late_penalty"),
        ("blocked", "due_date_missing", "F-1", "b2b_flat_indemnity"),
    }


# -- rates (§2.2 #5; §6.5) ------------------------------------------------------------------------


def test_b2b_rate_cases() -> None:
    through = date(2026, 5, 1)
    below = run(b2b(clause="cgv_rate", cgv="5"), B2B, through)
    assert [x[3] for x in spans(below, "late_penalty")] == [5_000_000]
    assert "below_floor" in notes(below)
    above = run(b2b(clause="cgv_rate", cgv="10"), B2B, through)
    assert [x[3] for x in spans(above, "late_penalty")] == [10_000_000]
    assert "below_floor" not in notes(above)
    no_clause = run(b2b(clause="no_clause"), B2B, through)
    assert [x[3] for x in spans(no_clause, "late_penalty")] == [12_150_000]  # ECB 2,15 % + 10
    missing = run(b2b(clause=None), B2B, through)
    assert spans(missing, "late_penalty") == []
    assert ("blocked", "input_missing", None, None) in statuses(missing)  # the file (M3b-1)


def test_the_legal_rate_follows_the_owner_category() -> None:
    r = run(b2c(owner="consumer_creditor"), B2C, date(2026, 6, 1))
    assert [x[3] for x in spans(r, "legal_interest")] == [6_670_000]


def test_a_missing_rate_makes_the_stream_provisional_from_its_semester() -> None:
    book = synthetic_book({("legal_rate_other", date(2026, 1, 1)): "2.62"})
    r = run(b2c(), B2C, date(2026, 9, 30), book=book)
    assert spans(r, "legal_interest") == [
        (date(2026, 3, 21), date(2026, 7, 1), 48_000, 2_620_000, seg(48_000, 2_620_000, 102, 365))
    ]
    assert statuses(r) == {("provisional", "rate_missing", "FAC-1", "legal_interest")}
    assert next(s.since for s in r.statuses) == date(2026, 7, 1)


@pytest.mark.parametrize(
    ("facts", "code", "index", "component", "rate", "due"),
    [
        # 1 200 000 * 1215/10 000 * 90/365 = 13 122 000/365 = 35 950,68… (ECB 2,15 % + 10)
        (b2b(clause="no_clause"), B2B, "ecb_mro", "late_penalty", 12_150_000, 35_951),
        # 48 000 * 215/10 000 * 102/365 = 105 264/365 = 288,39…
        (b2c(), B2C, "legal_rate_other", "legal_interest", 2_150_000, 288),
    ],
)
def test_a_stream_ends_at_its_first_missing_semester_whatever_is_loaded_after(  # noqa: PLR0913, PLR0917 - a stream
    facts: f.Facts, code: str, index: str, component: str, rate: int, due: int
) -> None:
    """Design §6.5 (brief B1): the second semester of 2026 is not loaded, the first of 2027 is.
    Nothing accrues from 2026-07-01, 2027 included: the stream never resumes after the gap, and one
    status names the missing semester and its first day."""
    book = synthetic_book({(index, date(y, 1, 1)): "2.15" for y in (2026, 2027)})
    r = run(facts, code, date(2027, 3, 1), book=book)
    assert [(x[1], x[3], x[4]) for x in spans(r, component)] == [(date(2026, 7, 1), rate, due)]
    assert [(s.state, s.reason, s.component, s.since, s.detail) for s in r.statuses] == [
        ("provisional", "rate_missing", component, date(2026, 7, 1), f"{index} 2026-H2")
    ]


def test_a_blocked_stream_ends_there_whatever_is_known_after() -> None:
    """The same for a rate no input gives (design §3.3 #8): the claim's owner, so the category of
    the legal rate, is known from 2026-06-01 only; the notice is of 2026-03-20. The stream is
    blocked from its first day and never starts on 06-01."""
    owned = with_(b2c(), owners=(f.OwnerPeriod(date(2026, 6, 1), "other"),))
    r = run(owned, B2C, date(2026, 9, 30))
    assert r.lines == ()
    assert [(s.state, s.reason, s.component, s.since) for s in r.statuses] == [
        ("blocked", "owner_category_missing", "legal_interest", date(2026, 3, 21))
    ]


def test_a_semester_change_splits_and_an_equal_rate_merges() -> None:
    r = run(b2c(), B2C, date(2026, 9, 30))
    assert [(x[0], x[1], x[3]) for x in spans(r, "legal_interest")] == [
        (date(2026, 3, 21), date(2026, 7, 1), 2_620_000),
        (date(2026, 7, 1), date(2026, 9, 30), 2_750_000),
    ]
    flat = synthetic_book(
        {
            ("legal_rate_other", date(2026, 1, 1)): "2.62",
            ("legal_rate_other", date(2026, 7, 1)): "2.62",
        }
    )
    merged = run(b2c(), B2C, date(2026, 9, 30), book=flat)
    assert [(x[0], x[1]) for x in spans(merged, "legal_interest")] == [
        (date(2026, 3, 21), date(2026, 9, 30))
    ]


# -- stops, suspensions, hors calcul (§3.3 #6, §8.5) ----------------------------------------------


def _opening(day: date, kind: str = "sauvegarde") -> f.Event:
    return f.Event("OPEN", "collective_proceeding_opened", day, details={"kind": kind})


def test_l722_14_stops_legal_interest_at_the_admissibility() -> None:
    adm = f.Event("ADM", "surendettement_admissible", date(2026, 5, 15))
    r = run(b2c(events=(notice(date(2026, 3, 20)), adm)), B2C, date(2026, 9, 30))
    assert spans(r, "legal_interest") == [
        (date(2026, 3, 21), date(2026, 5, 15), 48_000, 2_620_000, seg(48_000, 2_620_000, 55, 365))
    ]


def test_a_voided_stop_does_not_stop() -> None:
    adm = f.Event("ADM", "surendettement_admissible", date(2026, 5, 15))
    void = f.Event("V", "surendettement_admissible", date(2026, 5, 15), voids="ADM")
    r = run(b2c(events=(notice(date(2026, 3, 20)), adm, void)), B2C, date(2026, 6, 1))
    assert [x[1] for x in spans(r, "legal_interest")] == [date(2026, 6, 1)]


def test_an_opening_on_the_due_date_bars_the_flat_indemnity_and_every_penalty() -> None:
    r = run(b2b(events=(_opening(date(2026, 4, 1)),)), B2B, date(2026, 9, 30))
    assert r.lines == () and charges(r, "b2b_flat_indemnity") == []


def test_an_opening_after_the_due_date_stops_penalties_and_keeps_the_flat_indemnity() -> None:
    r = run(b2b(events=(_opening(date(2026, 5, 1)),)), B2B, date(2026, 9, 30))
    assert [(x[0], x[1]) for x in spans(r, "late_penalty")] == [
        (date(2026, 4, 2), date(2026, 5, 1))
    ]
    assert charges(r, "b2b_flat_indemnity") == [("F-1", date(2026, 4, 2), 4_000, False)]


def _delay(start: date, end: date, **flags: bool) -> f.Event:
    details = {"from": start.isoformat(), "to": end.isoformat(), "reduced_rate": False}
    details["capital_first"] = False
    details.update({k: v for k, v in flags.items()})
    return f.Event("DELAY", "judicial_delay", start, details=details)


def test_a_judges_delay_suspends_penalties_for_its_days_inclusive() -> None:
    r = run(b2b(events=(_delay(date(2026, 5, 1), date(2026, 5, 31)),)), B2B, date(2026, 7, 1))
    assert [(x[0], x[1]) for x in spans(r, "late_penalty")] == [
        (date(2026, 4, 2), date(2026, 5, 1)),
        (date(2026, 6, 1), date(2026, 7, 1)),
    ]


def test_a_charge_falling_in_a_judges_delay_is_dropped() -> None:
    facts = b2b(due=date(2026, 5, 10), events=(_delay(date(2026, 5, 1), date(2026, 5, 31)),))
    r = run(facts, B2B, date(2026, 7, 1))
    assert charges(r, "b2b_flat_indemnity") == []
    assert "charge_in_stop" in notes(r)


def test_l622_28_keeps_a_long_loans_contract_rate_on_its_capital_only() -> None:
    events = (
        *loan_events(date(2025, 9, 15), date(2025, 9, 30), days=8),
        _opening(date(2026, 3, 1)),
    )
    r = run(pro(events=events), PRO, date(2026, 11, 1))
    assert spans(r, "late_interest") == [
        (
            date(2025, 10, 1),
            date(2026, 3, 1),
            1_956_047,
            7_200_000,
            seg(1_956_047, 7_200_000, 151, 365),
        ),
        (
            date(2026, 3, 1),
            date(2026, 11, 1),
            1_956_047,
            4_200_000,
            seg(1_956_047, 4_200_000, 245, 365),
        ),
    ]
    assert r.capitalisations == ()  # never after an opening (L622-28)


def test_l622_28_stops_a_short_loan() -> None:
    events = (
        *loan_events(date(2025, 9, 15), date(2025, 9, 30), days=8),
        _opening(date(2026, 3, 1)),
    )
    r = run(pro(events=events, terms={"term_months": 6}), PRO, date(2026, 6, 1))
    assert [x[1] for x in spans(r, "late_interest")] == [date(2026, 3, 1)]


def test_a_liquidation_makes_a_professional_loan_hors_calcul() -> None:
    events = (
        *loan_events(date(2025, 9, 15), date(2025, 9, 30), days=8),
        _opening(date(2026, 3, 1), "liquidation"),
    )
    r = run(pro(events=events), PRO, date(2026, 6, 1))
    assert [x[1] for x in spans(r, "late_interest")] == [date(2026, 3, 1)]
    assert ("hors_calcul", "collective_proceeding_opened", None, None) in statuses(r)


def test_a_judgment_makes_the_file_hors_calcul_from_its_date() -> None:
    judgment = f.Event("J", "judgment", date(2026, 6, 1), details={"court": "TJ", "case_ref": "1"})
    r = run(b2b(events=(judgment,)), B2B, date(2026, 9, 30))
    assert [x[1] for x in spans(r, "late_penalty")] == [date(2026, 6, 1)]
    assert {s.since for s in r.statuses if s.state == "hors_calcul"} == {date(2026, 6, 1)}


def test_a_public_body_is_hors_calcul_from_the_servicing_start() -> None:
    """On the committed pack (its `hors_calcul_if` cites C. commande publique R2192-31; the M3a-2
    fixture no longer carries the cause, whose text design §3.1 does not quote)."""
    r = run(b2b(public_body=True), B2B, date(2026, 9, 30), pack=real_b2b())
    assert r.lines == () and r.charges == ()
    assert ("hors_calcul", "public_body", None, None) in statuses(r)


def test_a_variable_rate_consumer_loan_is_hors_calcul() -> None:
    r = run(consumer(terms={"rate_type": "variable"}), CONSUMER, date(2026, 3, 10))
    assert r.lines == () and r.charges == () and r.schedule_interest == ()
    assert ("hors_calcul", "rate_type", None, None) in statuses(r)


def test_a_loan_signed_before_its_packs_coverage_is_hors_calcul() -> None:
    """applies_by contract_date (ord. 2016-131 art. 9): the professional pack says a 2015 contract
    is outside its coverage (`coverage.contract_date_from`, M3b-3), hors calcul; so does the
    consumer fixture since M3b-4 (from 2016-10-10); a consumer pack that does not declare where its
    coverage starts is refused by the validator (`ccd2_cut_off`, ord. 2016-131 art. 9; M3b-4
    review round 1, LAW-7: it would compute an older contract with the reformed civil code)."""
    r = run(pro(contract_date=date(2015, 6, 1)), PRO, date(2026, 3, 10))
    assert r.lines == () and r.charges == ()
    assert ("hors_calcul", "outside_coverage", None, None) in statuses(r)
    old = with_(consumer(), contract_date=date(2015, 6, 1))
    r = run(old, CONSUMER, date(2026, 3, 10))
    assert r.lines == () and r.charges == ()
    assert ("hors_calcul", "outside_coverage", None, None) in statuses(r)
    with pytest.raises(RulePackInvalid, match="ccd2_cut_off"):
        edited_pack(CONSUMER, ("contract_date_from: 2016-10-10, ", ""))


def test_an_invoice_late_before_the_pack_coverage_is_hors_calcul() -> None:
    """coverage.first_late_day_from (design §7.2: the L441-6 2019-02/04 version was not read)."""
    r = run(b2b(due=date(2019, 4, 1), start=date(2019, 3, 1)), B2B, date(2019, 9, 30))
    assert r.lines == () and r.charges == ()
    assert ("hors_calcul", "outside_coverage", "F-1", None) in statuses(r)


# -- charges (§3.3 #5, §8.5) ----------------------------------------------------------------------


def test_the_flat_indemnity_once_per_late_invoice_the_day_after_its_due_date() -> None:
    items = (
        f.Item("F-1", "invoice", due_date=date(2026, 4, 1)),
        f.Item("F-2", "invoice", due_date=date(2026, 5, 1)),
    )
    r = run(b2b(items=items), B2B, date(2026, 9, 30))
    assert charges(r, "b2b_flat_indemnity") == [
        ("F-1", date(2026, 4, 2), 4_000, False),
        ("F-2", date(2026, 5, 2), 4_000, False),
    ]


def test_no_flat_indemnity_for_an_invoice_paid_by_its_due_date() -> None:
    paid = f.CashEvent("P", date(2026, 4, 1), 1_200_000)
    r = run(b2b(cash=(paid,)), B2B, date(2026, 9, 30))
    assert r.charges == () and r.lines == ()


def test_the_flat_indemnity_is_held_while_a_dispute_hold_is_active_then_posts_at_its_date() -> None:
    active = f.Hold("H", "dispute", date(2026, 3, 15), None)
    r = run(b2b(holds=(active,)), B2B, date(2026, 9, 30))
    assert charges(r, "b2b_flat_indemnity") == [("F-1", date(2026, 4, 2), 4_000, True)]
    assert r.totals()["indemnity"] == 0
    lifted = f.Hold("H", "dispute", date(2026, 3, 15), date(2026, 6, 1))
    r = run(b2b(holds=(lifted,)), B2B, date(2026, 9, 30))
    assert charges(r, "b2b_flat_indemnity") == [("F-1", date(2026, 4, 2), 4_000, False)]


def test_no_flat_indemnity_when_the_seller_included_it() -> None:
    r = run(b2b(terms={"seller_included": ["b2b_flat_indemnity"]}), B2B, date(2026, 9, 30))
    assert charges(r, "b2b_flat_indemnity") == []
    assert "seller_included" in notes(r)


def test_before_the_cut_off_only_by_the_policy() -> None:
    start = date(2026, 4, 15)
    legal = run(b2b(start=start, pre_cutoff="from_legal_start"), B2B, date(2026, 5, 1))
    assert [(x[0], x[1], x[2]) for x in spans(legal, "late_penalty")] == [
        (date(2026, 4, 2), date(2026, 5, 1), 1_200_000)
    ]
    assert charges(legal, "b2b_flat_indemnity") == [("F-1", start, 4_000, False)]
    ours = run(b2b(start=start), B2B, date(2026, 5, 1))
    assert [(x[0], x[1]) for x in spans(ours, "late_penalty")] == [(start, date(2026, 5, 1))]
    assert charges(ours, "b2b_flat_indemnity") == []
    assert "before_cutoff" in notes(ours)


def test_d312_16_eight_percent_of_the_capital_after_the_last_due_instalment() -> None:
    r = run(consumer(), CONSUMER, date(2026, 3, 10))
    assert charges(r, "statutory_indemnity") == [("L-1", date(2025, 12, 10), 27_086, False)]
    (c,) = r.charges
    assert (c.base_minor, c.percent_micro) == (338_576, 8_000_000)


@pytest.mark.parametrize(
    ("facts", "reason"),
    [
        (
            consumer(events=(f.Event("DT", "acceleration", date(2025, 12, 10)),)),
            "acceleration_not_justified",
        ),
        (
            consumer(events=loan_events(date(2025, 12, 1), date(2025, 12, 10))),
            "acceleration_not_justified",
        ),
        (
            consumer(events=loan_events(date(2025, 11, 20), date(2025, 12, 10), days=None)),
            "acceleration_not_justified",
        ),
        (
            consumer(events=loan_events(date(2025, 11, 20), date(2025, 12, 10), source="tape")),
            "acceleration_missing",
        ),
    ],
    ids=["no-notice", "delay-not-expired", "no-delay", "tape"],
)
def test_a_consumer_acceleration_without_its_expired_notice_adds_nothing(
    facts: f.Facts, reason: str
) -> None:
    r = run(facts, CONSUMER, date(2026, 3, 10))
    assert spans(r, "late_interest") == [] and r.charges == ()
    assert ("blocked", reason, "L-1", "late_interest") in statuses(r)
    assert ("blocked", reason, "L-1", "statutory_indemnity") in statuses(r)
    # the recorded acceleration still ends the schedule interest (claiming less): #30 … #33
    assert [x.seq for x in r.schedule_interest] == [30, 31, 32, 33]


def test_d312_16_not_charged_when_accelerated_before_our_cut_off() -> None:
    r = run(consumer(start=date(2025, 12, 15)), CONSUMER, date(2026, 3, 10))
    assert r.charges == ()
    assert spans(r, "late_interest")[0][0] == date(2025, 12, 15)
    assert "acceleration_before_servicing_start" in notes(r)


def test_d312_16_not_charged_after_an_admissibility() -> None:
    adm = f.Event("ADM", "surendettement_admissible", date(2025, 12, 1))
    r = run(
        consumer(events=(*loan_events(date(2025, 11, 20), date(2025, 12, 10)), adm)),
        CONSUMER,
        date(2026, 3, 10),
    )
    assert r.charges == () and spans(r, "late_interest") == []
    assert [x.seq for x in r.schedule_interest] == [30, 31, 32]  # until the admissibility (L722-14)


def test_d312_16_not_charged_when_seller_included() -> None:
    r = run(
        consumer(terms={"seller_included": ["statutory_indemnity"]}), CONSUMER, date(2026, 3, 10)
    )
    assert r.charges == ()


def test_the_contractual_indemnity_needs_its_clause_and_a_notice() -> None:
    r = run(pro(), PRO, date(2025, 10, 31))
    assert charges(r, "contractual_indemnity") == [("P-1", date(2025, 9, 30), 98_145, False)]
    no_clause = pro(terms={"contractual_indemnity": None})
    assert run(no_clause, PRO, date(2025, 10, 31)).charges == ()
    no_notice = pro(events=(f.Event("DT", "acceleration", date(2025, 9, 30)),))
    assert run(no_notice, PRO, date(2025, 10, 31)).charges == ()


# -- capitalisation (§8.5; M3-06) -----------------------------------------------------------------


def test_capitalisation_at_the_anniversary_of_the_stream_moves_unpaid_interest_due_a_year() -> None:
    r = run(pro(), PRO, date(2026, 10, 31))
    (cap,) = r.capitalisations
    assert cap.date == date(2026, 10, 1)
    assert dict(cap.moves) == {"late_interest": 140_835, "contractual_interest": 6_846}
    assert cap.amount_minor == 147_681
    assert spans(r, "late_interest")[-1] == (
        date(2026, 10, 1),
        date(2026, 10, 31),
        1_956_047 + 147_681,
        7_200_000,
        seg(2_103_728, 7_200_000, 30, 365),
    )


def test_no_capitalisation_without_the_clause_or_when_not_claimed() -> None:
    assert (
        run(pro(terms={"capitalisation_clause": False}), PRO, date(2026, 10, 31)).capitalisations
        == ()
    )
    claimed = ("contractual_interest", "late_interest", "contractual_indemnity")
    r = run(pro(claimed=claimed), PRO, date(2026, 10, 31))
    assert r.capitalisations == ()
    assert "not_claimed" in notes(r)


def test_payments_take_the_oldest_interest_first_so_capitalisation_moves_what_is_left() -> None:
    pay = f.CashEvent("P", date(2026, 3, 1), 10_000)
    r = run(pro(cash=(pay,)), PRO, date(2026, 10, 31))
    (cap,) = r.capitalisations
    # 100,00 € paid the interest due first: #39's 68,46 € and 31,54 € of late interest
    assert dict(cap.moves) == {"late_interest": 140_835 - 3_154}


# -- claimed components (R124-3 1°, D3) -----------------------------------------------------------


def test_nothing_is_computed_without_a_claim() -> None:
    r = run(b2b(claimed=()), B2B, date(2026, 9, 30))
    assert r.lines == () and r.charges == ()
    assert {(x.code, x.component) for x in r.notes if x.code == "not_claimed"} == {
        ("not_claimed", "late_penalty"),
        ("not_claimed", "b2b_flat_indemnity"),
    }


def test_a_policy_version_is_prospective() -> None:
    later = f.ClaimPolicy(date(2026, 6, 1), frozenset({"late_penalty"}), version=2)
    facts = with_(
        b2b(claimed=()), claim_policies=(f.ClaimPolicy(date(2026, 3, 2), frozenset()), later)
    )
    r = run(facts, B2B, date(2026, 7, 1))
    assert [(x[0], x[1]) for x in spans(r, "late_penalty")] == [
        (date(2026, 6, 1), date(2026, 7, 1))
    ]


def test_a_waiver_from_origin_removes_the_component_from_every_earlier_version() -> None:
    first = f.ClaimPolicy(date(2026, 3, 2), frozenset({"late_penalty", "b2b_flat_indemnity"}))
    waiver = f.ClaimPolicy(
        date(2026, 6, 1), frozenset({"b2b_flat_indemnity"}), waiver_scope="from_origin", version=2
    )
    r = run(with_(b2b(), claim_policies=(first, waiver)), B2B, date(2026, 7, 1))
    assert spans(r, "late_penalty") == []
    assert charges(r, "b2b_flat_indemnity") == [("F-1", date(2026, 4, 2), 4_000, False)]


def test_an_instalment_s_interest_not_claimed_is_said() -> None:
    """The contract interest waived from 01/11/2025: the instalments due since bear none, and the
    card says why; claimed on every one, it says nothing."""
    facts, interest = pro(events=()), "contractual_interest"
    [first] = facts.claim_policies

    def given(*policies: f.ClaimPolicy) -> tuple[list[date], list[tuple[str | None, str | None]]]:
        r = run(with_(facts, claim_policies=policies), PRO, date(2026, 1, 1))
        said = [(n.item_id, n.component) for n in r.notes if n.code == "not_claimed"]
        return [x.date for x in r.schedule_interest], said

    due = [date(2025, m, 10) for m in range(9, 13)]
    assert given(first) == (due, [])
    waiver = replace(
        first,
        claimed=first.claimed - {interest},
        waiver_scope="from_date",
        effective_from=date(2025, 11, 1),
        version=2,
    )
    assert given(first, waiver) == (due[:2], [("P-1", interest)])
    # a line of no loan of the file is no instalment of it
    other = tuple(replace(x, item_id="P-9") for x in facts.schedule)
    facts = with_(facts, schedule=(*facts.schedule, *other))
    assert given(first) == (due, [])


# -- cash events (§8.2, §8.6) ---------------------------------------------------------------------


def test_a_payment_pays_interest_first_and_lowers_the_base_from_its_day() -> None:
    pay = f.CashEvent("P1", date(2026, 6, 15), 500_000)
    r = run(b2b(cash=(pay,)), B2B, date(2026, 10, 31))
    (alloc,) = r.cash
    assert [(x.component, x.amount_minor) for x in alloc.lines] == [
        ("late_penalty", 19_122),
        ("b2b_flat_indemnity", 4_000),
        ("principal", 476_878),
    ]
    assert [(x[0], x[1], x[2]) for x in spans(r, "late_penalty")] == [
        (date(2026, 4, 2), date(2026, 6, 15), 1_200_000),
        (date(2026, 6, 15), date(2026, 7, 1), 723_122),
        (date(2026, 7, 1), date(2026, 10, 31), 723_122),
    ]


def test_a_payment_takes_the_last_cent_and_nothing_of_an_invoice_that_owes_nothing() -> None:
    """An invoice of 0,01 €; one of 12 000,00 € with as much credited on it under another component:
    as a whole it owes nothing."""

    def taken(facts: f.Facts) -> tuple[list[int], int]:
        [paid] = run(facts, B2B, date(2026, 10, 31)).cash
        return [x.amount_minor for x in paid.lines], paid.remainder_minor

    pay = f.CashEvent("P1", date(2026, 3, 15), 100)
    assert taken(b2b(principal=1, cash=(pay,))) == ([1], 99)
    facts = b2b(cash=(pay,))
    credit = f.Delta("F-1", "other_balances", facts.servicing_start, -1_200_000)
    assert taken(with_(facts, deltas=(*facts.deltas, credit))) == ([], 100)


def test_what_a_later_credit_takes_back_is_read_in_the_order_of_the_days() -> None:
    """1 000,00 € owed, 1,00 of the seller's interest and 1,00 of other balances; 300,00 credited on
    the last on 05/06, 300,00 of interest added on 10/06. Between the two the invoice owes 702,00 as
    a whole: a payment of 01/06 takes no more of it."""
    pay = f.CashEvent("P1", date(2026, 6, 1), 200_000)
    facts = b2b(principal=100_000, claimed=(), cash=(pay,))
    interest, other = "accrued_interest", "other_balances"
    deltas = (
        *facts.deltas,
        f.Delta("F-1", interest, facts.servicing_start, 100),
        f.Delta("F-1", other, facts.servicing_start, 100),
        f.Delta("F-1", interest, date(2026, 6, 10), 30_000, "adjustment"),
        f.Delta("F-1", other, date(2026, 6, 5), -30_000, "adjustment"),
    )
    [paid] = run(with_(facts, deltas=deltas), B2B, date(2026, 10, 31)).cash
    assert [(x.component, x.amount_minor) for x in paid.lines] == [
        (interest, 100),
        ("principal", 70_100),
    ]
    assert paid.remainder_minor == 129_800


def test_a_return_raises_the_base_from_the_return_date() -> None:
    pay = f.CashEvent("P1", date(2026, 6, 15), 500_000, returned_on=date(2026, 8, 3))
    r = run(b2b(cash=(pay,)), B2B, date(2026, 10, 31))
    assert [(x[0], x[1], x[2]) for x in spans(r, "late_penalty")][-2:] == [
        (date(2026, 7, 1), date(2026, 8, 3), 723_122),
        (date(2026, 8, 3), date(2026, 10, 31), 1_200_000),
    ]


def test_on_one_day_charges_come_before_cash() -> None:
    """§8.2 day order: the €40 falling due on 2026-04-02 is paid by a payment of that day."""
    pay = f.CashEvent("P", date(2026, 4, 2), 1_200_000)
    r = run(b2b(cash=(pay,)), B2B, date(2026, 5, 1))
    (alloc,) = r.cash
    assert [(x.component, x.amount_minor) for x in alloc.lines] == [
        ("b2b_flat_indemnity", 4_000),
        ("principal", 1_196_000),
    ]


def test_a_netting_keeps_its_given_lines() -> None:
    net = f.CashEvent(
        "N", date(2026, 5, 1), 20_000, kind="netting", lines=(("F-1", "principal", 20_000),)
    )
    r = run(b2b(cash=(net,)), B2B, date(2026, 6, 1))
    assert [(x.component, x.amount_minor) for x in r.cash[0].lines] == [("principal", 20_000)]


def test_lines_stop_at_through() -> None:
    r = run(b2b(), B2B, date(2026, 4, 10))
    assert spans(r, "late_penalty")[-1][1] == date(2026, 4, 10)


# -- pack versions (§7.1) -------------------------------------------------------------------------


def test_a_no_op_revision_computes_the_same() -> None:
    r1 = run(b2b(), B2B, date(2026, 9, 30))
    r2 = run(b2b(), B2B, date(2026, 9, 30), pack=edited_pack(B2B, revision=2))
    assert r1.lines == r2.lines and r1.charges == r2.charges


def test_two_versions_with_other_rules_over_the_period_block_the_file() -> None:
    later = edited_pack(
        B2B,
        ("effective_from: 2019-04-26", "effective_from: 2026-06-01"),
        # another rule the engine computes from (M3b-1 review round 1: L441-10 II's rates are now
        # bound to their text, so a version with another ECB margin no longer loads)
        ("    items: [invoice]\n    when:", "    items: [invoice, instalment]\n    when:"),
    )
    r = replay(b2b(), [fixture_pack(B2B), later], tables(), through=date(2026, 9, 30))
    assert r.lines == ()
    assert ("blocked", "pack_versions_differ", None, None) in statuses(r)


# -- L313-3 (design §8.5: primitive, unit-tested only) --------------------------------------------


def _weekdays(day: date) -> bool:
    return day.weekday() < 5


def test_l313_3_step_starts_the_day_after_two_months_extended_to_a_working_day() -> None:
    # 2026-03-31 + 2 months = 2026-05-31 (CPC 641: same quantième), a Sunday → Monday 1 June (CPC
    # 642); the step starts the day after the expiry
    assert l313_3.step_start(date(2026, 3, 31), _weekdays) == date(2026, 6, 2)
    assert l313_3.step_start(date(2025, 12, 31), _weekdays) == date(
        2026, 3, 3
    )  # 28 Feb is a Saturday
    assert l313_3.majoration_micro(()) == 5_000_000
    jex = f.Event("JEX", "jex_decision", date(2026, 7, 1), details={"majoration_pp": "2"})
    assert l313_3.majoration_micro((jex,)) == 2_000_000


def test_l313_3_on_a_legal_rate_stream_reduced_by_the_jex_and_suspended_in_a_delay() -> None:
    stepped = edited_pack(
        B2C,
        (
            "    rate: {index: legal_rate, category: creditor, per: semester}\n",
            "    rate: {index: legal_rate, category: creditor, per: semester}\n"
            "    steps: [{kind: l313_3, ref: l313_3}]\n",
        ),
    )
    enforceable = f.Event(
        "EX", "judgment_enforceable", date(2026, 3, 31), details={"basis": "signification"}
    )
    facts = b2c(events=(notice(date(2026, 3, 20)), enforceable))
    r = run(facts, B2C, date(2026, 9, 30), pack=stepped, working_day=_weekdays)
    assert [(x[0], x[1], x[3]) for x in spans(r, "legal_interest")] == [
        (date(2026, 3, 21), date(2026, 6, 2), 2_620_000),
        (date(2026, 6, 2), date(2026, 7, 1), 7_620_000),
        (date(2026, 7, 1), date(2026, 9, 30), 7_750_000),
    ]
    jex = f.Event("JEX", "jex_decision", date(2026, 8, 1), details={"majoration_pp": "0"})
    waived = run(
        b2c(events=(notice(date(2026, 3, 20)), enforceable, jex)),
        B2C,
        date(2026, 9, 30),
        pack=stepped,
        working_day=_weekdays,
    )
    assert {x[3] for x in spans(waived, "legal_interest")} == {2_620_000, 2_750_000}
    delay = _delay(date(2026, 6, 10), date(2026, 6, 19))
    suspended = run(
        b2c(events=(notice(date(2026, 3, 20)), enforceable, delay)),
        B2C,
        date(2026, 7, 1),
        pack=stepped,
        working_day=_weekdays,
    )
    assert [(x[0], x[1], x[3]) for x in spans(suspended, "legal_interest")] == [
        (date(2026, 3, 21), date(2026, 6, 2), 2_620_000),
        (date(2026, 6, 2), date(2026, 6, 10), 7_620_000),
        (date(2026, 6, 10), date(2026, 6, 20), 2_620_000),
        (date(2026, 6, 20), date(2026, 7, 1), 7_620_000),
    ]
    with pytest.raises(ValueError, match="working-day calendar"):
        run(facts, B2C, date(2026, 9, 30), pack=stepped)


def test_the_working_days_of_the_l313_3_step_are_in_the_inputs_hash() -> None:
    """M3c-1 (ADR-0015 « Left open »): the days the step's expiry reads change its first day, so a
    calendar that says otherwise gives another hash, as a notice's delay does; a day it never reads
    changes nothing, nor does any calendar for a pack without the step."""
    stepped = edited_pack(
        B2C,
        (
            "    rate: {index: legal_rate, category: creditor, per: semester}\n",
            "    rate: {index: legal_rate, category: creditor, per: semester}\n"
            "    steps: [{kind: l313_3, ref: l313_3}]\n",
        ),
    )
    enforceable = f.Event(
        "EX", "judgment_enforceable", date(2026, 3, 31), details={"basis": "signification"}
    )
    facts = b2c(events=(notice(date(2026, 3, 20)), enforceable))

    def hash_of(working: Callable[[date], bool], pack: Pack | None = None) -> str:
        return run(facts, B2C, date(2026, 9, 30), pack=pack, working_day=working).inputs_hash

    # the expiry, Sunday 31 May, is extended to Monday 1 June: the two days read
    weekdays = hash_of(_weekdays, stepped)
    for day, read in (
        (date(2026, 5, 31), True),
        (date(2026, 6, 1), True),
        (date(2026, 6, 2), False),
        (date(2026, 5, 30), False),
    ):
        other = hash_of(lambda d, day=day: _weekdays(d) != (d == day), stepped)  # type: ignore[misc]
        assert (other != weekdays) == read, day
    assert hash_of(_weekdays) == hash_of(lambda _d: True)


# -- limitation (M3-06; design §3.1, OQ-67) -------------------------------------------------------


def _limits(r: Replay) -> list[tuple[str, date, date, date]]:
    return [(x.kind, x.start, x.date, x.uninterrupted) for x in r.limitation]


@pytest.mark.parametrize(
    ("extra", "expected"),
    [
        ((), ("prescription", date(2026, 2, 10), date(2028, 2, 10), date(2028, 2, 10))),
        (
            (f.Event("ACK", "acknowledgement", date(2027, 1, 15)),),
            ("prescription", date(2026, 2, 10), date(2029, 1, 15), date(2028, 2, 10)),
        ),
        (
            (f.Event("ACK", "acknowledgement", date(2028, 3, 1)),),
            ("prescription", date(2026, 2, 10), date(2028, 2, 10), date(2028, 2, 10)),
        ),
        (
            (f.Event("CC", "court_claim_filed", date(2027, 6, 30)),),
            ("prescription", date(2026, 2, 10), date(2029, 6, 30), date(2028, 2, 10)),
        ),
    ],
    ids=["plain", "acknowledged", "acknowledged-too-late", "court-claim"],
)
def test_the_limitation_table_prescription(
    extra: tuple[f.Event, ...], expected: tuple[str, date, date, date]
) -> None:
    # events after the replay's date are not facts yet: read the file in mid-2028
    r = run(b2c(events=(notice(date(2026, 3, 20)), *extra)), B2C, date(2028, 6, 30))
    assert _limits(r) == [expected]


def test_the_limitation_table_forclusion() -> None:
    base = consumer()
    assert _limits(run(base, CONSUMER, date(2026, 3, 10))) == [
        ("forclusion", date(2025, 9, 5), date(2027, 9, 5), date(2027, 9, 5))
    ]
    ack = with_(base, events=(*base.events, f.Event("ACK", "acknowledgement", date(2026, 1, 15))))
    assert _limits(run(ack, CONSUMER, date(2026, 3, 10)))[0][2] == date(2027, 9, 5)  # 2220
    claim = with_(base, events=(*base.events, f.Event("CC", "court_claim_filed", date(2026, 6, 1))))
    assert _limits(run(claim, CONSUMER, date(2026, 7, 1))) == [
        ("forclusion", date(2025, 9, 5), date(2028, 6, 1), date(2027, 9, 5))
    ]
    resched = with_(base, events=(f.Event("R", "rescheduling", date(2025, 10, 20)), *base.events))
    # M3b-4 (plan §5.1): the rescheduling put a schedule in place that is not recorded, so the
    # first unregularised incident after it cannot be read on the old one: the earlier start
    # stays (claims less) and the card says so, naming the cause (review round 1, UI-4: the
    # table it put in place not recorded, the earlier start kept; the restart read:
    # test_engine_forclusion.py)
    r = run(resched, CONSUMER, date(2026, 3, 10))
    assert _limits(r)[0][1] == date(2025, 9, 5)
    notes = {(n.code, n.detail) for n in r.notes}
    assert ("forclusion_restart_unread", "rescheduling:not_recorded:kept") in notes
    table = tuple(
        rebuild(
            "L-1",
            principal_minor=424_666,
            rate_micro=6_000_000,
            months=24,
            first_due=date(2025, 11, 20),
        )
    )
    # its own table recorded, the days before it were on the contract's, no longer read: whether the
    # forclusion was acquired by then is not known, no date (founder question 13)
    r = run(with_(resched, schedule=table), CONSUMER, date(2026, 3, 10))
    assert _limits(r) == []
    notes = {(n.code, n.detail) for n in r.notes}
    assert ("forclusion_start_unread", "rescheduling:not_recorded") in notes


def test_an_anchor_not_read_never_gives_way_to_a_later_one() -> None:
    """`limitation.Unknown` (OQ-121; found on the consumer loans, M3b-4 round 8): a rule whose
    anchor our records cannot date, but not before a day, gets a date only when another anchor
    dates its start on or before that day (the earliest is then known)."""
    item = f.Item("P-1", "loan_principal", issue_date=date(2022, 6, 1))
    rule = {"kind": "prescription", "period": "P5Y", "from": ["a", "b"], "ref": []}

    def dates(a: date | limitation.Unknown | None, b: date | None) -> list[tuple[date, date]]:
        found = {"a": a, "b": b}
        out = limitation.dates([rule], [item], [], lambda n, _i, _after: found[n], lambda _r: ())
        return [(x.start, x.date) for x in out]

    cut = limitation.Unknown(date(2025, 9, 10))
    assert dates(cut, date(2025, 9, 30)) == []
    assert dates(cut, date(2025, 9, 10)) == [(date(2025, 9, 10), date(2030, 9, 10))]
    assert dates(cut, date(2025, 9, 9)) == [(date(2025, 9, 9), date(2030, 9, 9))]
    assert dates(cut, None) == []
    assert dates(None, date(2025, 9, 30)) == [(date(2025, 9, 30), date(2030, 9, 30))]


def test_limitation_add_period_is_cpc_641() -> None:
    assert limitation.add_period(date(2024, 2, 29), "P2Y") == date(2026, 2, 28)
    assert limitation.add_period(date(2026, 2, 10), "P5Y") == date(2031, 2, 10)


def _b2b_limits(*events: f.Event, through: date) -> dict[str, tuple[date, date]]:
    """F-1's prescriptions (due 2026-04-01) under the committed B2B pack's two limitation lines,
    by their first reference: (date, uninterrupted)."""
    r = run(b2b(events=events, claimed=()), B2B, through, pack=real_b2b())
    assert all(x.start == date(2026, 4, 1) for x in r.limitation)
    return {x.refs[0]: (x.date, x.uninterrupted) for x in r.limitation}


def _ack(day: date) -> f.Event:
    return f.Event("ACK", "acknowledgement", day)


def _claim(day: date) -> f.Event:
    return f.Event("CC", "court_claim_filed", day)


L110_4_END, L34_2_END = date(2031, 4, 1), date(2027, 4, 1)


@pytest.mark.parametrize(
    ("events", "expected"),
    [
        ((), {"l110_4": L110_4_END, "cpce_l34_2": L34_2_END}),
        # on the last day of L110-4's five years: in time, a new five years from it (2231)
        ((_ack(L110_4_END),), {"l110_4": date(2036, 4, 1), "cpce_l34_2": L34_2_END}),
        ((_claim(L110_4_END),), {"l110_4": date(2036, 4, 1), "cpce_l34_2": L34_2_END}),
        # on the last day of L34-2's year: the court claim interrupts it (and the five years)
        ((_claim(L34_2_END),), {"l110_4": date(2032, 4, 1), "cpce_l34_2": date(2028, 4, 1)}),
        # a second act on the new period's last day interrupts again
        (
            (_ack(L110_4_END), _claim(date(2036, 4, 1))),
            {"l110_4": date(2041, 4, 1), "cpce_l34_2": L34_2_END},
        ),
        # the day after the last day: too late, the date stands
        ((_ack(date(2031, 4, 2)),), {"l110_4": L110_4_END, "cpce_l34_2": L34_2_END}),
        ((_claim(date(2027, 4, 2)),), {"l110_4": date(2032, 4, 2), "cpce_l34_2": L34_2_END}),
        ((_claim(date(2031, 4, 2)),), {"l110_4": L110_4_END, "cpce_l34_2": L34_2_END}),
        # on the start date (the due date): inside the period, a new period from the same day —
        # the same date, by construction; the day before the start interrupts nothing (a new
        # period from it would end a day earlier)
        (
            (_ack(date(2026, 4, 1)), _claim(date(2026, 4, 1))),
            {"l110_4": L110_4_END, "cpce_l34_2": L34_2_END},
        ),
        (
            (_ack(date(2026, 3, 31)), _claim(date(2026, 3, 31))),
            {"l110_4": L110_4_END, "cpce_l34_2": L34_2_END},
        ),
    ],
    ids=[
        "plain",
        "ack-on-the-five-years-last-day",
        "claim-on-the-five-years-last-day",
        "claim-on-the-year-s-last-day",
        "a-second-act-on-the-new-last-day",
        "ack-the-day-after",
        "claim-the-day-after-the-year",
        "claim-the-day-after-the-five-years",
        "on-the-start-date",
        "the-day-before-the-start",
    ],
)
def test_an_act_on_the_last_day_of_a_b2b_prescription_interrupts_it(
    events: tuple[f.Event, ...], expected: dict[str, date]
) -> None:
    """PR #59's verifier (a surviving mutant, `start <= e.date < end`): the boundaries of
    `limitation.dates`, on the committed B2B pack's lines. « Elle est acquise lorsque le dernier
    jour du terme est accompli. » (C. civ. 2229, in force since 2008-06-19, read on LibreJustice on
    2026-12-01): the prescription is not acquired before the end of its last day, so an
    acknowledgement (2240, L110-4's line only, OQ-105) or a court claim (2241, both lines) dated on
    that day is in time and starts a new period of the same length from its date (2231); one dated
    the day after changes nothing. The last day is the same day N years after the due date (CPC 641
    al. 2 « … expire le jour … de la dernière année qui porte le même quantième … »)."""
    latest = max((e.date for e in events), default=L110_4_END)
    found = _b2b_limits(*events, through=latest)
    assert {ref: d for ref, (d, _) in found.items()} == expected
    assert {ref: u for ref, (_, u) in found.items()} == {
        "l110_4": L110_4_END,
        "cpce_l34_2": L34_2_END,
    }


def real_b2c() -> Pack:
    """The committed b2c_invoice pack (M3b-2)."""
    return rule_packs.load_file(
        rule_packs.RULE_PACKS / "b2c_invoice.consumer_b2c" / "2016-10-01.r1.yaml"
    )


def _by_ref(r: Replay) -> dict[tuple[str | None, str], tuple[date, date, date]]:
    """(item, first reference) → (start, date, uninterrupted)."""
    return {(x.item_id, x.refs[0]): (x.start, x.date, x.uninterrupted) for x in r.limitation}


def test_the_b2c_prescriptions_run_from_the_issue_date_and_the_due_date() -> None:
    """M3b-2 (plan §2): « L'action des professionnels, pour les biens ou les services qu'ils
    fournissent aux consommateurs, se prescrit par deux ans. » (C. conso L218-2), from « […] la date
    de la connaissance des faits […] laquelle peut être caractérisée par l'achèvement des travaux ou
    l'exécution des prestations. » (Cass. 1re civ. 19 mai 2021, 20-12.520): the file holds no
    performance date, an invoice is issued once performed, so the indicative start is the earlier
    of its issue and due dates (OQ-104); C. postes et comm. électr. L34-2's year runs from « […] la
    date de leur exigibilité. », the due date (OQ-105). Example 4: 10/01/2028 and 10/02/2027."""
    r = run(b2c(), B2C, date(2026, 9, 30), pack=real_b2c())
    assert _by_ref(r) == {
        ("FAC-1", "l218_2"): (date(2026, 1, 10), date(2028, 1, 10), date(2028, 1, 10)),
        ("FAC-1", "cpce_l34_2"): (date(2026, 2, 10), date(2027, 2, 10), date(2027, 2, 10)),
    }
    # no issue date: the due date; an issue date after the due date: the due date, the earlier
    for issue in (None, date(2026, 2, 20)):
        items = (f.Item("FAC-1", "invoice", due_date=date(2026, 2, 10), issue_date=issue),)
        r = run(with_(b2c(), items=items), B2C, date(2026, 9, 30), pack=real_b2c())
        assert _by_ref(r)[("FAC-1", "l218_2")][:2] == (date(2026, 2, 10), date(2028, 2, 10))


def _tape(kind: str, day: date) -> f.Event:
    return f.Event(f"T-{kind}", kind, day, source="tape")


def test_a_tape_fact_never_interrupts_or_restarts_a_limitation() -> None:
    """Brief B8: a fact the seller's tape reports, without its document, never extends or
    interrupts a prescription or a forclusion — as it starts nothing (rules.first_day). Recorded
    by ops with its document, the same fact does (C. civ. 2240, 2241, 2231)."""
    plain = _by_ref(run(b2c(), B2C, date(2027, 12, 31), pack=real_b2c()))
    taped = (*b2c().events, _tape("acknowledgement", date(2027, 1, 15)))
    taped += (_tape("court_claim_filed", date(2027, 1, 20)),)
    r = run(with_(b2c(), events=taped), B2C, date(2027, 12, 31), pack=real_b2c())
    assert _by_ref(r) == plain
    recorded = tuple(replace(e, source="ops") for e in taped)
    r = run(with_(b2c(), events=recorded), B2C, date(2027, 12, 31), pack=real_b2c())
    assert _by_ref(r)[("FAC-1", "l218_2")][1] == date(2029, 1, 20)
    assert _by_ref(r)[("FAC-1", "cpce_l34_2")][1] == date(2028, 1, 20)
    # B2B: the same
    events = (
        _tape("acknowledgement", date(2027, 1, 15)),
        _tape("court_claim_filed", date(2027, 3, 1)),
    )
    r = run(b2b(events=events, claimed=()), B2B, date(2027, 6, 30), pack=real_b2b())
    assert {x.refs[0]: x.date for x in r.limitation} == {
        "l110_4": date(2031, 4, 1),
        "cpce_l34_2": date(2027, 4, 1),
    }
    # a forclusion's restart (R312-35: after a rescheduling) and its interruption: not from the tape
    base = consumer()
    for kind, day in (
        ("rescheduling", date(2025, 10, 20)),
        ("court_claim_filed", date(2026, 1, 5)),
    ):
        r = run(with_(base, events=(_tape(kind, day), *base.events)), CONSUMER, date(2026, 3, 10))
        assert _limits(r) == [("forclusion", date(2025, 9, 5), date(2027, 9, 5), date(2027, 9, 5))]


def test_a_tape_acceleration_starts_the_same_line_as_a_recorded_one() -> None:
    """M3b-2 review round 1 (ENG-2): only a recorded fact interrupts or restarts a line, but a
    line's start is the pack's anchor, and the replay's `acceleration` anchor reads the tape's
    acceleration too (`replay._termination`: an earlier start, or the only one, never a later one),
    which M3b-4 keeps. Nothing unpaid at our start, 2025-08-20 (4 246,66 €, the capital not yet
    due), nor by the acceleration of 2025-08-25: no incident before it, the forclusion runs from
    it, two years (C. conso R312-35), whoever reported it. Without a schedule no incident can be
    read: no date, whoever reported it (M3b-4 review round 3, founder question 13)."""
    lines: list[tuple[str, date, date, date, str]] = []
    for source in ("ops", "tape"):
        facts = consumer(
            principal=424_666,
            events=(f.Event("DT-1", "acceleration", date(2025, 8, 25), source=source),),
        )
        r = run(facts, CONSUMER, date(2026, 3, 10))
        lines += [(x.kind, x.start, x.date, x.uninterrupted, x.refs[0]) for x in r.limitation]
        assert run(with_(facts, schedule=()), CONSUMER, date(2026, 3, 10)).limitation == ()
    expected = ("forclusion", date(2025, 8, 25), date(2027, 8, 25), date(2027, 8, 25), "r312_35")
    assert lines == [expected, expected]


def test_a_credit_note_gets_no_limitation_line() -> None:
    """A credit note is the creditor's debt, not a claim on the debtor: no prescription runs
    against the creditor for it (ADR-0015 « M3b-1 review round 2 », left to M3b-2)."""
    items = (
        f.Item("FAC-1", "invoice", due_date=date(2026, 2, 10), issue_date=date(2026, 1, 10)),
        f.Item("AV-1", "credit_note", due_date=date(2026, 2, 10), issue_date=date(2026, 1, 20)),
    )
    r = run(with_(b2c(), items=items), B2C, date(2026, 9, 30), pack=real_b2c())
    assert {x.item_id for x in r.limitation} == {"FAC-1"}
    r = run(
        with_(b2b(claimed=()), items=(*b2b().items, items[1])),
        B2B,
        date(2026, 9, 30),
        pack=real_b2b(),
    )
    assert "AV-1" not in {x.item_id for x in r.limitation}


def test_after_an_opening_the_kept_rate_runs_on_the_capital_only_not_on_capitalised_interest() -> (
    None
):
    """L622-28 « … les intérêts échus de ces créances ne peuvent produire des intérêts. »: interest
    capitalised before the opening stops bearing interest; the contract rate runs on the capital."""
    events = (
        *loan_events(date(2025, 9, 15), date(2025, 9, 30), days=8),
        _opening(date(2026, 12, 1)),
    )
    r = run(pro(events=events), PRO, date(2027, 1, 1))
    assert [c.date for c in r.capitalisations] == [date(2026, 10, 1)]
    assert spans(r, "late_interest")[-2:] == [
        (
            date(2026, 10, 1),
            date(2026, 12, 1),
            2_103_728,
            7_200_000,
            seg(2_103_728, 7_200_000, 61, 365),
        ),
        (
            date(2026, 12, 1),
            date(2027, 1, 1),
            1_956_047,
            4_200_000,
            seg(1_956_047, 4_200_000, 31, 365),
        ),
    ]
    assert all(x.kept for x in r.lines if x.start >= date(2026, 12, 1))


def test_schedule_interest_still_falls_due_in_a_judges_delay() -> None:
    """C. civ. 1343-5 al. 4 suspends « les majorations d'intérêts ou les pénalités », not the
    contract's instalment interest."""
    delay = _delay(date(2025, 10, 1), date(2025, 10, 20))
    r = run(
        consumer(events=(*loan_events(date(2025, 11, 20), date(2025, 12, 10)), delay)),
        CONSUMER,
        date(2026, 3, 10),
    )
    assert [x.seq for x in r.schedule_interest] == [30, 31, 32, 33]


def test_an_opening_stops_a_stream_whose_pack_lists_no_such_stop() -> None:
    """Design §3.3 #6: an opening judgment stops every stream (L622-28), even one whose pack names
    only the admissibility (the B2C fixture)."""
    events = (notice(date(2026, 3, 20)), _opening(date(2026, 6, 1)))
    r = run(b2c(events=events), B2C, date(2026, 9, 30))
    assert [x[1] for x in spans(r, "legal_interest")] == [date(2026, 6, 1)]


def test_a_payment_on_the_last_day_of_a_delay_does_not_end_the_suspension() -> None:
    pay = f.CashEvent("P", date(2026, 5, 31), 10_000)
    facts = b2b(events=(_delay(date(2026, 5, 1), date(2026, 5, 31)),), cash=(pay,))
    r = run(facts, B2B, date(2026, 7, 1))
    assert all(not (x[0] <= date(2026, 5, 31) < x[1]) for x in spans(r, "late_penalty"))
    assert [x[0] for x in spans(r, "late_penalty")] == [date(2026, 4, 2), date(2026, 6, 1)]


def test_an_acceleration_on_the_last_day_of_the_delay_is_not_justified() -> None:
    """The delay must have expired before the acceleration (Cass. 1re civ. 3 juin 2015): received
    2025-11-25 with 15 days, the delay runs to 2025-12-10, the day of the acceleration."""
    r = run(
        consumer(events=loan_events(date(2025, 11, 25), date(2025, 12, 10))),
        CONSUMER,
        date(2026, 3, 10),
    )
    assert ("blocked", "acceleration_not_justified", "L-1", "late_interest") in statuses(r)
    ok = run(
        consumer(events=loan_events(date(2025, 11, 24), date(2025, 12, 10))),
        CONSUMER,
        date(2026, 3, 10),
    )
    assert spans(ok, "late_interest")


def test_before_the_acceleration_capital_not_yet_due_is_held() -> None:
    """Design §2.2 #17: a payment on 2025-10-15 pays #30 and #31's interest, then their capital; the
    capital of later instalments is not passed to the waterfall (the rest stays unallocated)."""
    pay = f.CashEvent("P", date(2025, 10, 15), 100_000)
    r = run(consumer(cash=(pay,)), CONSUMER, date(2026, 3, 10))
    (alloc,) = r.cash
    assert {(x.component, x.amount_minor) for x in alloc.lines} == {
        ("contractual_interest", 2_123 + 2_017),
        ("principal", 21_362 + 21_468),
    }
    assert alloc.remainder_minor == 100_000 - 4_140 - 42_830


def test_the_opening_bar_is_named() -> None:
    r = run(b2b(events=(_opening(date(2026, 4, 1)),)), B2B, date(2026, 9, 30))
    assert "barred" in notes(r)


def test_an_exclusive_group_posts_one_charge() -> None:
    """Property 16's mechanism: D312-16 and D312-17 never add up (the validator already refuses a
    second statutory-indemnity charge; the engine keeps one per group anyway)."""
    pack = fixture_pack(CONSUMER)
    content = dict(pack.content)
    (d312_16,) = content["charges"]
    content["charges"] = [d312_16, {**d312_16, "id": "d312_17_twin"}]
    twin = replace(pack, content=content)
    r = run(consumer(), CONSUMER, date(2026, 3, 10), pack=twin)
    assert len([c for c in r.charges if c.component == "statutory_indemnity"]) == 1


# -- review round 1 (2026-11-30): rules every pack obeys, whatever it lists ----------------------


def _crd(facts: f.Facts, seq: int) -> int:
    return next(x.crd_after_minor for x in facts.schedule if x.seq == seq)


def _capital(facts: f.Facts, *seqs: int) -> int:
    return sum(x.capital_minor for x in facts.schedule if x.seq in seqs)


def test_a_judges_delay_suspends_a_professional_loans_late_rate_and_margin() -> None:
    """OQ-59 default (design §3.1 C. civ. 1343-5 al. 4, §3.3 #6): a delay suspends every stream but
    legal interest at the base rate, whatever the pack lists (the professional fixture lists
    none)."""
    events = (*loan_events(date(2025, 9, 15), date(2025, 9, 30), days=8),)
    delay = _delay(date(2026, 1, 1), date(2026, 3, 31))
    r = run(pro(events=(*events, delay)), PRO, date(2026, 6, 1))
    assert [(x[0], x[1]) for x in spans(r, "late_interest")] == [
        (date(2025, 10, 1), date(2026, 1, 1)),
        (date(2026, 4, 1), date(2026, 6, 1)),
    ]


def test_a_judges_delay_suspends_consumer_late_interest_at_the_loan_rate() -> None:
    delay = _delay(date(2026, 1, 10), date(2026, 2, 10))
    r = run(
        consumer(events=(*loan_events(date(2025, 11, 20), date(2025, 12, 10)), delay)),
        CONSUMER,
        date(2026, 3, 10),
    )
    assert [(x[0], x[1]) for x in spans(r, "late_interest")] == [
        (date(2025, 12, 11), date(2026, 1, 10)),
        (date(2026, 2, 11), date(2026, 3, 10)),
    ]


def test_a_judges_delay_leaves_legal_interest_at_the_base_rate() -> None:
    delay = _delay(date(2026, 5, 1), date(2026, 5, 31))
    plain = run(b2c(), B2C, date(2026, 9, 30))
    r = run(b2c(events=(notice(date(2026, 3, 20)), delay)), B2C, date(2026, 9, 30))
    assert spans(r, "legal_interest") == spans(plain, "legal_interest")


def test_a_judgment_makes_a_b2c_file_hors_calcul_although_its_pack_lists_none() -> None:
    """Design §1, §2.2 #8 (D11): a recorded judgment freezes every file from its date."""
    judgment = f.Event("J", "judgment", date(2026, 6, 1), details={"court": "TJ", "case_ref": "1"})
    r = run(b2c(events=(notice(date(2026, 3, 20)), judgment)), B2C, date(2026, 9, 30))
    assert [x[1] for x in spans(r, "legal_interest")] == [date(2026, 6, 1)]
    assert ("hors_calcul", "judgment", None, None) in statuses(r)


@pytest.mark.parametrize("flag", ["reduced_rate", "capital_first"])
@pytest.mark.parametrize("code", [PRO, B2B])
def test_a_reduced_rate_or_capital_first_order_is_hors_calcul_for_every_pack(
    code: str, flag: str
) -> None:
    """C. civ. 1343-5 al. 2 (design §1, §3.1, §3.3 #7): such an order overrides 1343-1."""
    delay = _delay(date(2026, 7, 1), date(2026, 8, 31), **{flag: True})
    if code == PRO:
        facts = pro(events=(*loan_events(date(2025, 9, 15), date(2025, 9, 30), days=8), delay))
    else:
        facts = b2b(events=(delay,))
    r = run(
        with_(facts, cash=(f.CashEvent("P", date(2026, 7, 15), 50_000),)), code, date(2026, 10, 31)
    )
    assert ("hors_calcul", "judicial_delay", None, None) in statuses(r)
    assert all(x.end <= date(2026, 7, 1) for x in r.lines)
    assert r.cash == ()  # past the date, the engine allocates nothing


@pytest.mark.parametrize("rate_type", ["variable", "actuarial"])
def test_a_variable_or_actuarial_professional_loan_is_hors_calcul(rate_type: str) -> None:
    r = run(pro(terms={"rate_type": rate_type}), PRO, date(2026, 10, 31))
    assert r.lines == () and r.charges == () and r.schedule_interest == ()
    assert ("hors_calcul", "rate_type", None, None) in statuses(r)


@pytest.mark.parametrize(
    ("kind", "code"),
    [("surendettement_measures", B2B), ("interest_forfeiture", PRO), ("judgment", PRO)],
)
def test_measures_forfeiture_and_judgments_are_hors_calcul_for_every_pack(
    kind: str, code: str
) -> None:
    event = f.Event("X", kind, date(2026, 6, 1))
    facts = (
        b2b(events=(event,))
        if code == B2B
        else pro(events=(*loan_events(date(2025, 9, 15), date(2025, 9, 30), days=8), event))
    )
    r = run(facts, code, date(2026, 10, 31))
    assert ("hors_calcul", kind, None, None) in statuses(r)
    assert all(x.end <= date(2026, 6, 1) for x in r.lines)


@pytest.mark.parametrize("received", [date(2026, 3, 20), date(2026, 5, 31)])
def test_a_notice_received_by_an_invoices_due_date_starts_nothing_for_it(received: date) -> None:
    """C. civ. 1231-6 « … retard dans le paiement … »: a sum not yet late cannot be put on notice
    (default, OQ-102)."""
    r = run(b2c(due=date(2026, 5, 31), events=(notice(received),)), B2C, date(2026, 9, 30))
    assert r.lines == ()
    assert ("blocked", "notice_before_due_date", "FAC-1", "legal_interest") in statuses(r)
    later = run(
        b2c(due=date(2026, 5, 31), events=(notice(received), notice(date(2026, 6, 10), id="M2"))),
        B2C,
        date(2026, 9, 30),
    )
    assert spans(later, "legal_interest")[0][0] == date(2026, 6, 11)


def _no_late_clause() -> dict[str, object]:
    return {"late_margin_pp": None, "contractual_indemnity": None, "capitalisation_clause": None}


def test_legal_interest_from_a_notice_bears_on_the_loan_capital_due_when_it_was_received() -> None:
    """A professional loan without a late clause (design §3.2, §7.4 `legal_fallback`): before the
    acceleration only the capital of instalments due before the notice's receipt is late; the rest
    bears the schedule's contract interest (§2.2 #17), so legal interest on it would count twice."""
    med = notice(date(2025, 9, 15), days=8)
    facts = pro(events=(med,), terms=_no_late_clause())
    r = run(facts, PRO, date(2026, 3, 1))
    due = facts.deltas[0].amount_minor - _crd(facts, 39)
    assert due == _capital(facts, 39)
    assert [(x[0], x[1], x[2]) for x in spans(r, "legal_interest")] == [
        (date(2025, 9, 16), date(2026, 1, 1), due),
        (date(2026, 1, 1), date(2026, 3, 1), due),
    ]
    assert [x.seq for x in r.schedule_interest] == [39, 40, 41, 42, 43, 44]
    # a later notice covers what fell due before it
    med2 = notice(date(2025, 12, 15), days=8, id="MED2")
    r2 = run(pro(events=(med, med2), terms=_no_late_clause()), PRO, date(2026, 3, 1))
    assert [(x[0], x[2]) for x in spans(r2, "legal_interest")] == [
        (date(2025, 9, 16), due),
        (date(2025, 12, 16), _capital(facts, 39, 40, 41, 42)),
        (date(2026, 1, 1), _capital(facts, 39, 40, 41, 42)),
    ]
    # an acceleration before the notice makes the whole capital due (M3b-3: the acceleration rests
    # on its own notice, whose delay expired; the later notice gives no new delay)
    acc = f.Event("DT", "acceleration", date(2025, 9, 30), details={"notice_event_id": "MED"})
    r3 = run(
        pro(events=(med, acc, notice(date(2025, 10, 15), id="MED2")), terms=_no_late_clause()),
        PRO,
        date(2026, 3, 1),
    )
    assert [(x[0], x[2]) for x in spans(r3, "legal_interest")] == [
        (date(2025, 9, 16), due),
        (date(2025, 10, 16), facts.deltas[0].amount_minor),
        (date(2026, 1, 1), facts.deltas[0].amount_minor),
    ]
    # an acceleration resting on no notice is not counted (brief B2): the later notice bears on the
    # capital due when it was received only
    bare = f.Event("DT", "acceleration", date(2025, 9, 30))
    r4 = run(
        pro(events=(bare, notice(date(2025, 10, 15), id="MED2")), terms=_no_late_clause()),
        PRO,
        date(2026, 3, 1),
    )
    assert {x[2] for x in spans(r4, "legal_interest")} == {_capital(facts, 39, 40)}


def test_before_the_acceleration_a_professional_loans_capital_not_yet_due_is_held() -> None:
    """Design §8.6 step 1, §2.2 #17, for every loan (the professional fixture sets no
    `not_yet_due_capital`): a payment above the arrears does not prepay capital."""
    facts = pro(events=(), cash=(f.CashEvent("P", date(2025, 10, 20), 300_000),))
    r = run(facts, PRO, date(2026, 1, 31))
    (alloc,) = r.cash
    interest = sum(x.interest_minor for x in facts.schedule if x.seq in (39, 40))
    assert {(x.component, x.amount_minor) for x in alloc.lines} == {
        ("contractual_interest", interest),
        ("principal", _capital(facts, 39, 40)),
    }
    assert alloc.remainder_minor == 300_000 - interest - _capital(facts, 39, 40)


def test_an_instalment_due_on_the_acceleration_day_is_echu() -> None:
    """Day order (plan §2): schedule interest due on D before the events of D; D312-16 then counts
    the same instalment as due (its base is the capital after it)."""
    facts = consumer(events=loan_events(date(2025, 11, 20), date(2025, 12, 5), days=8))
    r = run(facts, CONSUMER, date(2026, 3, 10))
    assert [x.seq for x in r.schedule_interest] == [30, 31, 32, 33]
    assert charges(r, "statutory_indemnity") == [("L-1", date(2025, 12, 5), 27_086, False)]
    assert next(c.base_minor for c in r.charges) == _crd(facts, 33)


@pytest.mark.parametrize("kind", ["sauvegarde", "redressement"])
def test_l622_28_keeps_a_long_loans_schedule_interest(kind: str) -> None:
    """« … à moins qu'il ne s'agisse des intérêts résultant de contrats de prêt conclus pour une
    durée égale ou supérieure à un an … » (design §3.1, §3.3 #6, OQ-58): the pack's keep_if."""
    events = (
        _opening(date(2025, 9, 1), kind),
        *loan_events(date(2025, 12, 15), date(2025, 12, 31), days=8),
    )
    r = run(pro(events=events), PRO, date(2026, 3, 31))
    assert [(x.seq, x.kept) for x in r.schedule_interest] == [
        (39, True),
        (40, True),
        (41, True),
        (42, True),
    ]
    short = run(pro(events=events, terms={"term_months": 6}), PRO, date(2026, 3, 31))
    assert short.schedule_interest == ()


def test_an_opening_stops_a_consumer_loans_schedule_interest() -> None:
    """The consumer pack keeps nothing after an opening (no keep_if): its schedule interest stops
    there too (design §3.3 #6)."""
    events = (_opening(date(2025, 10, 20)), *loan_events(date(2025, 11, 20), date(2025, 12, 10)))
    r = run(consumer(events=events), CONSUMER, date(2026, 3, 10))
    assert [x.seq for x in r.schedule_interest] == [30, 31]


def test_an_admissibility_stops_a_professional_loans_schedule_interest() -> None:
    """L722-14 has no loan exception (an individual borrower)."""
    adm = f.Event("ADM", "surendettement_admissible", date(2025, 10, 20))
    r = run(pro(events=(adm,)), PRO, date(2026, 1, 31))
    assert [x.seq for x in r.schedule_interest] == [39, 40]


def test_no_capitalisation_on_the_opening_day_itself() -> None:
    """L622-28 « … les intérêts échus de ces créances ne peuvent produire des intérêts. »: an
    opening on the anniversary (2026-10-01) leaves nothing to capitalise."""
    events = (
        *loan_events(date(2025, 9, 15), date(2025, 9, 30), days=8),
        _opening(date(2026, 10, 1)),
    )
    r = run(pro(events=events), PRO, date(2026, 11, 1))
    assert r.capitalisations == ()


def test_a_dispute_hold_lifted_on_the_decompte_day_no_longer_holds() -> None:
    hold = f.Hold("H", "dispute", date(2026, 4, 10), date(2026, 9, 30))
    r = run(b2b(holds=(hold,)), B2B, date(2026, 9, 30))
    assert charges(r, "b2b_flat_indemnity") == [("F-1", date(2026, 4, 2), 4_000, False)]
    held = run(b2b(holds=(hold,)), B2B, date(2026, 9, 29))
    assert charges(held, "b2b_flat_indemnity") == [("F-1", date(2026, 4, 2), 4_000, True)]


def test_a_jex_decision_reduces_the_majoration_and_never_raises_it() -> None:
    def jex(pp: str) -> f.Event:
        return f.Event("JEX", "jex_decision", date(2026, 5, 1), details={"majoration_pp": pp})

    assert l313_3.majoration_micro([]) == 5_000_000
    assert l313_3.majoration_micro([jex("2")]) == 2_000_000
    assert l313_3.majoration_micro([jex("7")]) == 5_000_000


def test_the_pre_cutoff_base_ignores_a_later_principal_increase() -> None:
    """Design §8.5: the cut-off principal, never higher."""
    start = date(2026, 4, 15)
    more = f.Delta("F-1", "principal", date(2026, 5, 1), 200_000, "adjustment")
    facts = b2b(start=start, pre_cutoff="from_legal_start")
    r = run(with_(facts, deltas=(*facts.deltas, more)), B2B, date(2026, 5, 10))
    assert [(x[0], x[1], x[2]) for x in spans(r, "late_penalty")] == [
        (date(2026, 4, 2), date(2026, 5, 1), 1_200_000),
        (date(2026, 5, 1), date(2026, 5, 10), 1_400_000),
    ]


def test_interest_due_exactly_a_year_before_the_anniversary_is_capitalised() -> None:
    """OQ-63 default: interest due for a year or more moves, the boundary day included."""
    start = date(2025, 8, 20)
    events = loan_events(date(2025, 6, 10), date(2025, 6, 20), days=8)
    # the opening still shows instalment 36 unpaid, so the June acceleration, before our start,
    # counts (plan docs/design/m3b-3-plan.md §5.2 step 3)
    facts = pro(start=start, principal=_crd(pro(), 35), events=events)
    opening = f.Delta("P-1", "contractual_interest", start, 50_000)
    r = run(with_(facts, deltas=(*facts.deltas, opening)), PRO, date(2026, 9, 1))
    (cap,) = r.capitalisations
    assert cap.date == date(2026, 8, 20)
    assert dict(cap.moves)["contractual_interest"] == 50_000


def test_a_rate_beyond_six_decimals_is_blocked() -> None:
    """A pack rate whose product needs more than six decimals is blocked, never rounded (design
    §8.4). On the professional loan's legal-rate fallback: since M3b-2 review round 1 (LAW-1) the
    B2C pack's rate is the creditor's legal rate exactly, a multiplier there is refused at load."""
    pack = edited_pack(
        PRO,
        (
            "rate: {index: legal_rate, category: creditor, per: semester}",
            'rate: {index: legal_rate, category: creditor, times: "1.000001"}',
        ),
    )
    med = notice(date(2025, 9, 15), days=8)
    r = run(pro(events=(med,), terms=_no_late_clause()), PRO, date(2026, 3, 1), pack=pack)
    assert spans(r, "legal_interest") == []
    assert ("blocked", "rate_precision", "P-1", "legal_interest") in statuses(r)
    with pytest.raises(packs.RulePackInvalid, match="statutory_constant"):
        edited_pack(
            B2C,
            (
                "rate: {index: legal_rate, category: creditor, per: semester}",
                'rate: {index: legal_rate, category: creditor, times: "1.000001"}',
            ),
        )


def test_capitalisation_after_a_29_february_first_day_falls_on_1_march() -> None:
    """C. civ. 1343-2 « … dus au moins pour une année entière … »: the year counted from the
    trigger (2024-02-28, CPC 641) ends after 28 February 2025."""
    facts = pro(
        start=date(2024, 1, 15),
        principal=1_000_000,
        events=loan_events(date(2024, 2, 10), date(2024, 2, 28), days=8),
    )
    r = run(facts, PRO, date(2026, 3, 15))
    assert [c.date for c in r.capitalisations] == [date(2025, 3, 1), date(2026, 3, 1)]


def test_a_consumer_file_is_never_computed_on_a_360_day_year() -> None:
    """The consumer pack refuses 360-day bases (Cass. 1re civ. 19 juin 2013; design §7.5)."""
    for year in ("ACT/360", "30/360", "30E/360"):
        with pytest.raises(ValueError, match="refuse"):
            run(consumer(), CONSUMER, date(2026, 3, 10), conventions=Conventions(1, year))


def test_two_claim_policy_versions_of_one_day_are_ordered_by_version() -> None:
    day = date(2026, 3, 2)
    p1 = f.ClaimPolicy(day, frozenset({"late_penalty"}), version=1)
    p2 = f.ClaimPolicy(day, frozenset({"late_penalty", "b2b_flat_indemnity"}), version=2)
    a = run(with_(b2b(), claim_policies=(p1, p2)), B2B, date(2026, 10, 31))
    b = run(with_(b2b(), claim_policies=(p2, p1)), B2B, date(2026, 10, 31))
    assert a == b
    assert charges(a, "b2b_flat_indemnity") == [("F-1", date(2026, 4, 2), 4_000, False)]
    with pytest.raises(ValueError, match="claim-policy"):
        run(with_(b2b(), claim_policies=(p1, replace(p2, version=1))), B2B, date(2026, 10, 31))


def test_a_day_before_our_start_reads_the_version_in_force_at_our_start() -> None:
    """M3b-2 review round 5 (new:claim-runs-version-at-start-mutants-survive, mutant E5): design
    §8.5 — before our servicing start, the version in force AT that start decides (its
    `from_legal_start`), never the version in force on the day itself."""
    start, pre_cutoff = date(2026, 3, 1), {"by_claim_policy": True}
    legal = f.ClaimPolicy(date(2026, 1, 1), frozenset({"legal_interest"}), "from_legal_start")
    ours = f.ClaimPolicy(date(2026, 2, 15), frozenset({"legal_interest"}), version=2)
    claimed = rules.claims((legal, ours), start, pre_cutoff, ())
    assert [claimed("legal_interest", d) for d in (date(2026, 2, 2), date(2026, 2, 20), start)] == [
        False,
        False,
        True,
    ]
    # the other way round: the version at our start claims from the legal start, an earlier one not
    earlier = replace(legal, pre_cutoff="from_servicing_start")
    later = replace(ours, pre_cutoff="from_legal_start")
    claimed = rules.claims((earlier, later), start, pre_cutoff, ())
    assert [claimed("legal_interest", d) for d in (date(2026, 2, 2), date(2026, 2, 20))] == [
        True,
        True,
    ]


@pytest.mark.parametrize(
    ("skip", "claimed"),
    [(True, False), (False, True), (None, True)],
    ids=["skip", "no-skip", "skip-absent"],
)
def test_the_seller_s_billing_stops_a_day_before_our_start_only_with_the_pack_s_skip(
    skip: bool | None, claimed: bool
) -> None:
    """M3b-2 review round 5 (new:engine-seller-skip-flag-mutant-survives, mutant E3): design §8.5 —
    a component the seller already billed is skipped before our start only when the pack's
    `pre_cutoff` says `skip_if_seller_included: true`; `false` (which the schema allows) or absent,
    the seller's billing does not stop it. Only the billed component; never from our start."""
    start, day = date(2026, 3, 1), date(2026, 2, 21)
    pre_cutoff: dict[str, bool] = {"by_claim_policy": True}
    if skip is not None:
        pre_cutoff["skip_if_seller_included"] = skip
    policy = (f.ClaimPolicy(start, frozenset({"legal_interest"}), "from_legal_start"),)
    billed = rules.claims(policy, start, pre_cutoff, ["legal_interest"])
    assert billed("legal_interest", day) is claimed
    assert billed("legal_interest", start) is True
    assert rules.claims(policy, start, pre_cutoff, ["late_penalty"])("legal_interest", day) is True


def test_a_waiver_from_origin_lowers_every_earlier_version_not_only_the_one_before_it() -> None:
    """M3b-2 review round 6 (new:waiver-from-origin-every-earlier-version-mutants-survive, mutant
    P11): design §5.2 — a waiver from origin removes its unclaimed components from EVERY earlier
    version. Three versions, the waiver the third: both earlier ones lose the component, each keeps
    what the waiver still claims, and a later version is not reached."""
    start, pre_cutoff = date(2026, 1, 1), {"by_claim_policy": True}
    both = frozenset({"legal_interest", "late_penalty"})
    v1 = f.ClaimPolicy(date(2026, 1, 1), both)
    v2 = f.ClaimPolicy(date(2026, 2, 1), both, version=2)
    waiver = f.ClaimPolicy(
        date(2026, 3, 1), frozenset({"late_penalty"}), waiver_scope="from_origin", version=3
    )
    again = f.ClaimPolicy(date(2026, 4, 1), both, version=4)
    claimed = rules.claims((v1, v2, waiver, again), start, pre_cutoff, ())
    days = (date(2026, 1, 21), date(2026, 2, 15), date(2026, 3, 15), date(2026, 4, 15))
    assert [claimed("legal_interest", d) for d in days] == [False, False, False, True]
    assert [claimed("late_penalty", d) for d in days] == [True, True, True, True]


def test_a_waiver_dated_from_its_scope_s_first_version_lowers_a_later_dated_earlier_one() -> None:
    """M3b-2 review round 7 (new:waiver-from-origin-dated-at-first-version-misses-later-dated-
    versions): public.set_claim_policy dates a waiver from origin from its scope's FIRST version
    (pgTAP 051), so version 2, dated after version 1, sorts after the waiver (version 3). The
    waiver still lowers it: it reaches every version recorded before it in its scope (a lower
    version number), whatever its day — and never one recorded after it (a higher number),
    whatever its day (golden b2b_invoice/waiver-from-origin-dated-as-the-command)."""
    start, pre_cutoff = date(2026, 1, 1), {"by_claim_policy": True}
    both = frozenset({"legal_interest", "late_penalty"})
    v1 = f.ClaimPolicy(date(2026, 1, 1), both)
    v2 = f.ClaimPolicy(date(2026, 5, 1), both, version=2)
    waiver = f.ClaimPolicy(
        date(2026, 1, 1), frozenset({"late_penalty"}), waiver_scope="from_origin", version=3
    )
    claimed = rules.claims((v1, v2, waiver), start, pre_cutoff, ())
    days = (date(2026, 1, 1), date(2026, 3, 1), date(2026, 5, 1), date(2026, 9, 1))
    assert [claimed("legal_interest", d) for d in days] == [False, False, False, False]
    assert [claimed("late_penalty", d) for d in days] == [True, True, True, True]
    # a version recorded after the waiver (version 4) is never reached, even dated before it: the
    # scope's first version was scheduled (2026-06-01), the waiver dated from it, then version 4
    # scheduled from 2026-05-01
    v1 = f.ClaimPolicy(date(2026, 6, 1), both)
    waiver = replace(waiver, effective_from=date(2026, 6, 1), version=2)
    later = f.ClaimPolicy(date(2026, 5, 1), both, version=4)
    claimed = rules.claims((v1, waiver, later), start, pre_cutoff, ())
    assert claimed("legal_interest", date(2026, 5, 15)) is True
    assert claimed("legal_interest", date(2026, 6, 1)) is False


def test_a_waiver_from_origin_reaches_a_broader_scope_s_versions_never_a_narrower_one_s() -> None:
    """M3b-2 review round 7: the loader gives a file its own versions from their first day and a
    broader scope's strictly before it (`engine_db._policies`); version numbers are per scope
    (claim_policy_version_uq). A file's waiver from origin lowers the mandate's version that
    governs the file's days before its own first version (« depuis l'origine », whatever that
    version's number); a portfolio's waiver never lowers the file's own versions, which win from
    their first day (the most specific scope, design §5.2), whatever their numbers."""
    start, pre_cutoff = date(2026, 1, 1), {"by_claim_policy": True}
    legal = frozenset({"legal_interest"})
    mandate = f.ClaimPolicy(date(2026, 1, 1), legal, version=5, scope="mandate")
    own = f.ClaimPolicy(date(2026, 3, 1), legal, scope="account")
    own_later = f.ClaimPolicy(date(2026, 6, 1), legal, version=2, scope="account")
    waiver = f.ClaimPolicy(
        date(2026, 3, 1), frozenset(), waiver_scope="from_origin", version=3, scope="account"
    )
    claimed = rules.claims((mandate, own, own_later, waiver), start, pre_cutoff, ())
    days = (date(2026, 2, 1), date(2026, 4, 1), date(2026, 7, 1))
    assert [claimed("legal_interest", d) for d in days] == [False, False, False]
    portfolio = f.ClaimPolicy(date(2026, 1, 1), legal, scope="portfolio")
    portfolio_waiver = f.ClaimPolicy(
        date(2026, 1, 1), frozenset(), waiver_scope="from_origin", version=2, scope="portfolio"
    )
    claimed = rules.claims((portfolio, portfolio_waiver, own, own_later), start, pre_cutoff, ())
    assert [claimed("legal_interest", d) for d in days] == [False, True, True]


def test_a_waiver_from_origin_never_raises_the_days_before_our_start() -> None:
    """M3b-2 review round 8 (new:waiver-from-origin-pre-cutoff-raises-days-before-start): design
    §5.2 — a waiver from origin « can only lower amounts », its `pre_cutoff` too. It is no version
    of its own (rules.claims): a version it reaches claims a day before our start only when it and
    every waiver reaching it say `from_legal_start`. 4e8e780 read the waiver's own
    `from_legal_start` when the waiver was the version in force at our start (raising version 1),
    and a version dated after the waiver's day kept its own (goldens
    b2b_invoice/waiver-from-origin-never-raises-before-start and -lowers-before-start give the
    figures)."""
    start, pre_cutoff = date(2026, 3, 1), {"by_claim_policy": True}
    legal = frozenset({"legal_interest"})
    day = date(2026, 1, 21)
    v1 = f.ClaimPolicy(date(2026, 1, 1), legal, "from_servicing_start")
    raising = f.ClaimPolicy(date(2026, 1, 1), legal, "from_legal_start", "from_origin", 2)
    assert rules.claims((v1,), start, pre_cutoff, ())("legal_interest", day) is False
    claimed = rules.claims((v1, raising), start, pre_cutoff, ())
    assert [claimed("legal_interest", d) for d in (day, start)] == [False, True]
    # lowering: version 2, dated after the waiver's day, is in force at our start
    v1 = f.ClaimPolicy(date(2026, 1, 1), legal, "from_legal_start")
    v2 = f.ClaimPolicy(date(2026, 2, 1), legal, "from_legal_start", version=2)
    lowering = f.ClaimPolicy(date(2026, 1, 1), legal, "from_servicing_start", "from_origin", 3)
    assert rules.claims((v1, v2), start, pre_cutoff, ())("legal_interest", day) is True
    assert rules.claims((v1, v2, lowering), start, pre_cutoff, ())("legal_interest", day) is False
    keeping = replace(lowering, pre_cutoff="from_legal_start")
    assert rules.claims((v1, v2, keeping), start, pre_cutoff, ())("legal_interest", day) is True
    # the file's waiver lowers the mandate's version in force at our start (a broader scope's)
    mandate = f.ClaimPolicy(date(2026, 1, 1), legal, "from_legal_start", version=7, scope="mandate")
    own = f.ClaimPolicy(date(2026, 4, 1), legal, "from_legal_start")
    own_waiver = f.ClaimPolicy(date(2026, 4, 1), legal, "from_servicing_start", "from_origin", 2)
    assert rules.claims((mandate, own), start, pre_cutoff, ())("legal_interest", day) is True
    claimed = rules.claims((mandate, own, own_waiver), start, pre_cutoff, ())
    assert claimed("legal_interest", day) is False
    # a portfolio's waiver never lowers the file's own version (a narrower scope's)
    portfolio = f.ClaimPolicy(date(2026, 1, 1), legal, "from_legal_start", scope="portfolio")
    portfolio_waiver = replace(lowering, version=2, scope="portfolio")
    file_own = f.ClaimPolicy(date(2026, 2, 1), legal, "from_legal_start")
    claimed = rules.claims((portfolio, portfolio_waiver, file_own), start, pre_cutoff, ())
    assert claimed("legal_interest", day) is True


def test_a_waiver_from_origin_removes_its_components_before_our_start_too() -> None:
    """M3b-2 review round 9 (new:prestart-waived-component-mutant-survives, mutant MP7): before our
    start the version in force at that start claims what it claims once the waivers from origin
    reaching it are applied, never its own components. A waiver from origin claiming nothing and
    saying `from_legal_start` (public.set_claim_policy accepts any `pre_cutoff`) keeps version 1's
    days before our start but no component: nothing is claimed on any day. MP7
    (`versions[i].claimed` for `sets[i]`) claimed legal interest on 2026-01-21; golden
    b2b_invoice/waiver-from-origin-removes-one-before-start gives the figures (10 573,92 €;
    10 613,92 € with MP7)."""
    start, pre_cutoff = date(2026, 3, 1), {"by_claim_policy": True}
    li, lp = "legal_interest", "late_penalty"
    days = (date(2026, 1, 21), date(2026, 3, 1))
    v1 = f.ClaimPolicy(date(2026, 1, 1), frozenset({li}), "from_legal_start")
    nothing = f.ClaimPolicy(date(2026, 1, 1), frozenset(), "from_legal_start", "from_origin", 2)
    assert [rules.claims((v1,), start, pre_cutoff, ())(li, d) for d in days] == [True, True]
    claimed = rules.claims((v1, nothing), start, pre_cutoff, ())
    assert [claimed(li, d) for d in days] == [False, False]
    # a component the waiver keeps stays claimed before our start, one it removes does not
    both = replace(v1, claimed=frozenset({li, lp}))
    keeps = replace(nothing, claimed=frozenset({lp}))
    claimed = rules.claims((both, keeps), start, pre_cutoff, ())
    assert [(claimed(li, d), claimed(lp, d)) for d in days] == [(False, True), (False, True)]


def test_a_waiver_from_origin_is_no_version_of_its_own() -> None:
    """M3b-2 review round 8 (new:waiver-from-origin-pre-cutoff-raises-days-before-start, at the
    root): a waiver from origin only lowers the versions it reaches (design §5.2); it is never in
    force itself, so one claiming more than they do, or dated before every one of them, or alone,
    claims nothing on its own (public.set_claim_policy refuses the first and never records the
    others; a golden case or a row written by hand could hold them). 4e8e780 put the waiver in
    force from its own day."""
    start, pre_cutoff = date(2026, 1, 1), {"by_claim_policy": True}
    legal = frozenset({"legal_interest"})
    v1 = f.ClaimPolicy(date(2026, 3, 1), frozenset())
    more = f.ClaimPolicy(date(2026, 3, 1), legal, waiver_scope="from_origin", version=2)
    claimed = rules.claims((v1, more), start, pre_cutoff, ())
    assert [claimed("legal_interest", d) for d in (date(2026, 3, 1), date(2026, 6, 1))] == [
        False,
        False,
    ]
    early = f.ClaimPolicy(date(2026, 1, 1), legal, waiver_scope="from_origin", version=2)
    claimed = rules.claims((replace(v1, claimed=legal), early), start, pre_cutoff, ())
    assert [claimed("legal_interest", d) for d in (date(2026, 1, 15), date(2026, 3, 1))] == [
        False,
        True,
    ]
    assert (
        rules.claims((early,), start, pre_cutoff, ())("legal_interest", date(2026, 2, 1)) is False
    )
    # a waiver from a date is a version like any other: prospective, in force from its day
    from_date = replace(early, effective_from=date(2026, 2, 1), waiver_scope="from_date")
    claimed = rules.claims((from_date,), start, pre_cutoff, ())
    assert [claimed("legal_interest", d) for d in (date(2026, 1, 15), date(2026, 2, 1))] == [
        False,
        True,
    ]


def test_two_waivers_from_origin_lower_one_version_together() -> None:
    """M3b-2 review round 8 (new:claim-policy-two-waivers-mutants-survive, mutant P3): every waiver
    from origin reaching a version lowers it. Within one scope the waivers are nested (each a subset
    of every earlier version, the command's rule); across
    scopes they are not: the portfolio's waiver keeps legal interest, the file's keeps late-payment
    penalties, and the mandate's version, which both reach, claims neither (P3, each waiver applied
    to the version's own components, kept the last one's: late-payment penalties on 2026-01-15)."""
    start, pre_cutoff = date(2026, 1, 1), {"by_claim_policy": True}
    li, lp = "legal_interest", "late_penalty"
    policies = (
        f.ClaimPolicy(date(2026, 1, 1), frozenset({li, lp}), scope="mandate"),
        f.ClaimPolicy(date(2026, 2, 1), frozenset({li, lp}), scope="portfolio"),
        f.ClaimPolicy(
            date(2026, 2, 1),
            frozenset({li}),
            waiver_scope="from_origin",
            version=2,
            scope="portfolio",
        ),
        f.ClaimPolicy(date(2026, 3, 1), frozenset({lp}), scope="account"),
        f.ClaimPolicy(
            date(2026, 3, 1),
            frozenset({lp}),
            waiver_scope="from_origin",
            version=2,
            scope="account",
        ),
    )
    days = (date(2026, 1, 15), date(2026, 2, 15), date(2026, 3, 15))
    for order in (policies, policies[::-1]):
        claimed = rules.claims(order, start, pre_cutoff, ())
        assert [(claimed(li, d), claimed(lp, d)) for d in days] == [
            (False, False),
            (False, False),
            (False, True),
        ]


def test_the_days_before_our_start_claim_the_components_of_the_version_at_our_start() -> None:
    """M3b-2 review round 10 (new:prestart-version-at-start-not-pinned-mutant-survives, mutant
    E-g): before our start the version in force AT that start decides the days, its components as
    well as its `from_legal_start` — never a later version's components, which the claim policy
    (prospective: public.set_claim_policy dates a version from tomorrow at the earliest) can change
    after the file was boarded. E-g (`sets[-1]` for `sets[i]`, the latest version's components)
    claimed legal interest before our start where version 1, in force at it, claims late-payment
    penalties only, and the reverse."""
    start, pre_cutoff = date(2026, 3, 1), {"by_claim_policy": True}
    li, lp = "legal_interest", "late_penalty"
    days = (date(2026, 1, 21), date(2026, 2, 28), date(2026, 3, 1), date(2026, 6, 1))
    # version 1, in force at our start, claims late-payment penalties from their legal start;
    # version 2, from 2026-06-01, legal interest too, from our start only
    v1 = f.ClaimPolicy(date(2026, 1, 1), frozenset({lp}), "from_legal_start")
    v2 = f.ClaimPolicy(date(2026, 6, 1), frozenset({li, lp}), version=2)
    for order in ((v1, v2), (v2, v1)):
        claimed = rules.claims(order, start, pre_cutoff, ())
        assert [(claimed(li, d), claimed(lp, d)) for d in days] == [
            (False, True),
            (False, True),
            (False, True),
            (True, True),
        ]
    # the reverse: version 1 claims legal interest from its legal start, version 2 nothing
    v1 = f.ClaimPolicy(date(2026, 1, 1), frozenset({li}), "from_legal_start")
    v2 = f.ClaimPolicy(date(2026, 6, 1), frozenset(), "from_legal_start", version=2)
    claimed = rules.claims((v1, v2), start, pre_cutoff, ())
    assert [claimed(li, d) for d in days] == [True, True, True, False]


def test_two_claim_policy_versions_of_one_scope_and_number_are_refused() -> None:
    """M3b-2 review round 7: a waiver from origin reaches the versions with a lower number in its
    scope, so one scope's numbers must be distinct, as claim_policy_version_uq makes them; two
    scopes may share one (it is per scope)."""
    first = f.ClaimPolicy(date(2026, 3, 2), frozenset({"late_penalty"}))
    again = f.ClaimPolicy(date(2026, 6, 1), frozenset())
    with pytest.raises(ValueError, match="claim-policy versions of one scope"):
        run(with_(b2b(), claim_policies=(first, again)), B2B, date(2026, 7, 1))
    with pytest.raises(ValueError, match="claim-policy scope"):
        run(with_(b2b(), claim_policies=(replace(first, scope="item"),)), B2B, date(2026, 7, 1))
    broader = replace(again, effective_from=date(2026, 1, 1), scope="mandate")
    run(with_(b2b(), claim_policies=(first, broader)), B2B, date(2026, 7, 1))


def test_a_waiver_from_origin_may_share_its_day_and_number_with_another_scope_s_row() -> None:
    """M3b-1 follow-up verification, second round: a waiver from origin is dated from its scope's
    first version and numbered in its scope, so the file's and the portfolio's may both be version
    2 from one day, or the portfolio's have the day and number of a version of the file's. It is
    never in force, so no order decides (98b9bac's `facts.check` refused such facts, « two
    claim-policy versions with the same effective_from and version »; its loader dropped the
    portfolio's waiver first)."""
    day = date(2026, 3, 2)
    both = frozenset({"late_penalty", "b2b_flat_indemnity"})
    mandate = f.ClaimPolicy(date(2026, 1, 1), both, scope="mandate")
    own = f.ClaimPolicy(day, both)
    second = f.ClaimPolicy(day, both, version=2)
    own_waiver = f.ClaimPolicy(
        day, frozenset({"late_penalty"}), waiver_scope="from_origin", version=2
    )
    portfolio_waiver = replace(own_waiver, claimed=frozenset(), scope="portfolio")
    for rows, forty in (
        ((mandate, own, own_waiver, portfolio_waiver), []),
        ((mandate, own, second, portfolio_waiver), [("F-1", date(2026, 4, 2), 4_000, False)]),
    ):
        a = run(with_(b2b(), claim_policies=rows), B2B, date(2026, 10, 31))
        b = run(with_(b2b(), claim_policies=rows[::-1]), B2B, date(2026, 10, 31))
        assert a == b
        assert charges(a, "b2b_flat_indemnity") == forty
        assert spans(a, "late_penalty") != []
    # two versions of two scopes still may not: both could be in force that day (the loader never
    # gives two such: a broader scope's are kept strictly before the narrower one's first day)
    for scope_of_waiver in (None, "from_date"):
        other = replace(own, claimed=frozenset(), scope="portfolio", waiver_scope=scope_of_waiver)
        with pytest.raises(ValueError, match="the same effective_from and version"):
            run(with_(b2b(), claim_policies=(own, other)), B2B, date(2026, 10, 31))
    # nor a waiver from origin the number of a version of its own scope: numbers say what it reaches
    with pytest.raises(ValueError, match="of one scope with the same version"):
        run(with_(b2b(), claim_policies=(own, replace(own_waiver, version=1))), B2B, day)


def test_two_owner_periods_from_one_day_are_refused() -> None:
    owners = (
        f.OwnerPeriod(date(2015, 1, 1), "other"),
        f.OwnerPeriod(date(2015, 1, 1), "consumer_creditor"),
    )
    with pytest.raises(ValueError, match="owner"):
        run(with_(b2c(), owners=owners), B2C, date(2026, 9, 30))


# -- verifier lows of review round 1 ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("acceleration", "conventions"),
    [(date(2023, 2, 28), Conventions()), (date(2023, 3, 1), Conventions(first_day_offset=0))],
    ids=["offset-1", "offset-0"],
)
def test_capitalisation_after_a_1_march_first_day_before_a_leap_year_falls_on_1_march(
    acceleration: date, conventions: Conventions
) -> None:
    """C. civ. 1343-2 « … dus au moins pour une année entière … »: interest running from 1 March
    2023 is a whole year's only once 29 February 2024 is over (the round-1 count from the day before
    the first day capitalised it on 29 February). Late interest at 4,20 + 3 = 7,20 %: 306 days of
    2023 over 365 and 60 days of 2024 over 366, plus #8's contract interest (due 2023-02-10)."""
    facts = pro(
        start=date(2023, 1, 15),
        principal=1_000_000,
        events=loan_events(acceleration - timedelta(days=18), acceleration, days=8),
    )
    r = run(facts, PRO, date(2026, 3, 15), conventions=conventions)
    assert [c.date for c in r.capitalisations] == [
        date(2024, 3, 1),
        date(2025, 3, 1),
        date(2026, 3, 1),
    ]
    first = r.capitalisations[0]
    late = seg(1_000_000, 7_200_000, 306, 365) + seg(1_000_000, 7_200_000, 60, 366)
    assert late == 60_362 + 11_803
    assert dict(first.moves) == {"contractual_interest": 15_642, "late_interest": late}
    assert first.amount_minor == 87_807


@pytest.mark.parametrize(
    ("acceleration", "conventions"),
    [(date(2024, 2, 28), Conventions()), (date(2024, 2, 29), Conventions(first_day_offset=0))],
    ids=["offset-1", "offset-0"],
)
def test_a_29_february_first_day_capitalises_on_1_march_every_year(
    acceleration: date, conventions: Conventions
) -> None:
    """The later reading where the texts leave a day open (founder question, verifier lows): in a
    year without 29 February, a 29 February first day's year ends on 28 February (CPC 641 « … le
    dernier jour du mois »), so it capitalises on 1 March, never on 28 February; each later year
    counts from that capitalisation, so 2028's falls on 1 March too, not on 29 February."""
    facts = pro(
        start=date(2024, 1, 15),
        principal=1_000_000,
        events=loan_events(acceleration - timedelta(days=18), acceleration, days=8),
    )
    r = run(facts, PRO, date(2028, 3, 15), conventions=conventions)
    assert [c.date for c in r.capitalisations] == [
        date(2025, 3, 1),
        date(2026, 3, 1),
        date(2027, 3, 1),
        date(2028, 3, 1),
    ]


def _two_loans(facts: f.Facts, second: str) -> f.Facts:
    """`facts` with a second loan: a copy of the first (its principal and schedule) as `second`."""
    (loan,) = facts.items
    return with_(
        facts,
        items=(*facts.items, replace(loan, id=second)),
        deltas=(*facts.deltas, *(replace(d, item_id=second) for d in facts.deltas)),
        schedule=(*facts.schedule, *(replace(x, item_id=second) for x in facts.schedule)),
    )


def _of(item: str, events: tuple[f.Event, ...]) -> tuple[f.Event, ...]:
    return tuple(replace(e, item_id=item) for e in events)


def test_an_acceleration_of_one_loan_keeps_the_other_loans_schedule_interest() -> None:
    """A pack's `until` (the acceleration that ends the schedule's interest) reads the events of the
    instalment's loan, and the file's: L-2, never accelerated, keeps #34-#36 (verifier low)."""

    def seqs(r: Replay) -> dict[str, list[int]]:
        return {i: [x.seq for x in r.schedule_interest if x.item_id == i] for i in ("L-1", "L-2")}

    events = _of("L-1", loan_events(date(2025, 11, 20), date(2025, 12, 10)))
    r = run(_two_loans(consumer(events=events), "L-2"), CONSUMER, date(2026, 3, 10))
    assert seqs(r) == {"L-1": [30, 31, 32, 33], "L-2": [30, 31, 32, 33, 34, 35, 36]}
    # a file-level acceleration (no item) still ends both
    file_level = loan_events(date(2025, 11, 20), date(2025, 12, 10))
    both = run(_two_loans(consumer(events=file_level), "L-2"), CONSUMER, date(2026, 3, 10))
    assert seqs(both) == {"L-1": [30, 31, 32, 33], "L-2": [30, 31, 32, 33]}


def test_an_opening_is_never_tagged_to_one_loan() -> None:
    """An opening stops the interest « de toutes créances » (C. com. L622-28 al. 1): an opening
    tagged to P-2 is refused (it would let P-1 capitalise after it; verifier low NEW-1), and a
    file-level opening stops both loans' capitalisation."""
    events = (
        *loan_events(date(2025, 9, 15), date(2025, 9, 30), days=8),
        replace(_opening(date(2026, 5, 1)), item_id="P-2"),
    )
    with pytest.raises(ValueError, match="debtor's event tagged to one claim: OPEN"):
        run(_two_loans(pro(events=events), "P-2"), PRO, date(2026, 10, 31))
    adm = f.Event("ADM", "surendettement_admissible", date(2026, 5, 15), item_id="L-1")
    with pytest.raises(ValueError, match="debtor's event tagged to one claim: ADM"):
        run(consumer(events=(adm,)), CONSUMER, date(2026, 9, 30))
    file_level = (
        *loan_events(date(2025, 9, 15), date(2025, 9, 30), days=8),
        _opening(date(2026, 5, 1)),
    )
    both = run(_two_loans(pro(events=file_level), "P-2"), PRO, date(2026, 10, 31))
    assert both.capitalisations == ()
    before = (*loan_events(date(2025, 9, 15), date(2025, 9, 30), days=8),)
    alone = run(_two_loans(pro(events=before), "P-2"), PRO, date(2026, 10, 31))
    assert {c.item_id for c in alone.capitalisations} == {"P-1", "P-2"}  # the opening stops both


def test_the_forclusion_of_a_loan_never_runs_from_another_loans_acceleration() -> None:
    """R312-35's « … non-paiement … après résiliation … » anchor (`non_payment_after_termination`)
    reads the loan's own acceleration, or the file's (verifier low)."""
    events = _of("L-1", loan_events(date(2025, 8, 1), date(2025, 8, 25)))
    r = run(_two_loans(consumer(events=events), "L-2"), CONSUMER, date(2026, 3, 10))
    alone = run(consumer(events=()), CONSUMER, date(2026, 3, 10))
    (unaccelerated,) = [x.start for x in alone.limitation if x.kind == "forclusion"]
    assert unaccelerated == date(2025, 9, 5)  # #30 unpaid, the first incident
    starts = {(x.item_id, x.kind): x.start for x in r.limitation}
    assert starts[("L-1", "forclusion")] == date(2025, 8, 25)
    assert starts[("L-2", "forclusion")] == unaccelerated
    # a file-level acceleration (every DB event today) anchors both loans (verifier low NEW-2)
    whole = run(
        _two_loans(consumer(events=loan_events(date(2025, 8, 1), date(2025, 8, 25))), "L-2"),
        CONSUMER,
        date(2026, 3, 10),
    )
    assert {(x.item_id, x.start) for x in whole.limitation if x.kind == "forclusion"} == {
        ("L-1", date(2025, 8, 25)),
        ("L-2", date(2025, 8, 25)),
    }


def test_a_payment_on_the_acceleration_day_pays_all_the_capital() -> None:
    """Design §8.6 step 1: the capital not yet due is held before an effective acceleration, not on
    its day — the acceleration (an event of the day) makes it all due before the day's cash."""
    pay = f.CashEvent("P", date(2025, 12, 10), 1_000_000)
    r = run(consumer(cash=(pay,)), CONSUMER, date(2026, 3, 10))
    (alloc,) = r.cash
    assert dict((x.component, x.amount_minor) for x in alloc.lines)["principal"] == 424_666


def test_a_tape_notice_before_the_ops_notice_starts_nothing() -> None:
    """A notice known only from the tape is no notice (design §5.2, D8): legal interest runs from
    the day after the recorded notice's receipt (2026-03-20), not the tape's (2026-02-20)."""
    tape = notice(date(2026, 2, 20), source="tape", id="TAPE")
    events = (tape, notice(date(2026, 3, 20), sent=date(2026, 3, 17)))
    r = run(b2c(events=events, start=date(2026, 2, 15)), B2C, date(2026, 6, 1))
    assert [x[0] for x in spans(r, "legal_interest")] == [date(2026, 3, 21)]
