"""M3b-4 review round 5 (new:figures-read-a-replaced-table): a loan's recorded schedule, replaced by
a recorded rescheduling whose own table is not recorded, is never read past its replacement for
the figures either (it already was not for the forclusion: plan docs/design/m3b-4-plan.md §5.1).
From the replacement's day nothing more is computed of that loan — its schedule's interest, its
late interest, its charges, its acceleration's readings, the capital not yet due held — and the
file is provisional with the reason `schedule_replaced` (claims less), on every loan pack (a
rescheduling is a generic fact kind: the professional loan too). Measures make the file hors
calcul from their date anyway: no status then. The table imported, the figures follow it."""

from __future__ import annotations

from dataclasses import replace
from datetime import date

import pytest
from engine_helpers import consumer, loan_events, pro, tables

from collectoo_worker import rule_packs
from collectoo_worker.engine import facts as f
from collectoo_worker.engine import limitation, packs
from collectoo_worker.engine import schedule as sc
from collectoo_worker.engine.replay import Replay, replay

PRE = rule_packs.load_file(
    rule_packs.RULE_PACKS
    / "consumer_instalment_loan.consumer_credit_pre_ccd2"
    / "2016-10-01.r1.yaml"
)
PRO = rule_packs.load_file(
    rule_packs.RULE_PACKS / "professional_loan.professional_credit" / "2016-10-01.r1.yaml"
)
ACC = loan_events(date(2025, 11, 20), date(2025, 12, 10))
THROUGH = date(2026, 3, 10)


def _run(facts: f.Facts, through: date = THROUGH, pack: packs.Pack = PRE) -> Replay:
    return replay(facts, [pack], tables(), through=through)


def _resched(day: date) -> f.Event:
    return f.Event("RES", "rescheduling", day)


def _statuses(result: Replay) -> list[tuple[str, str, str | None, date | None, str]]:
    return [(s.state, s.reason, s.item_id, s.since, s.detail) for s in result.statuses]


def _paid_30() -> list[f.CashEvent]:
    return [f.CashEvent("VIR-1", date(2025, 9, 5), 23_485, booking=date(2025, 9, 5))]


def test_the_figures_stop_at_a_replacement_whose_table_is_not_recorded() -> None:
    """Example 1's table (rebuilt from the contract) recorded, #30 paid on its day (234,85 € on
    2025-09-05), a rescheduling of 2025-09-20 whose table is not recorded, the acceleration of
    2025-12-10. Before: #31-#33's interest from the replaced table (20,17 + 19,09 + 18,01 = 57,27 €)
    and nothing said. Now: #30's 21,23 € only (paid), nothing from 2025-09-20, the file provisional
    (`schedule_replaced`, since the rescheduling). Principal 4 246,66 - 213,62 = 4 033,04 €."""
    facts = consumer(
        events=(*ACC, _resched(date(2025, 9, 20))),
        cash=_paid_30(),
        claimed=("contractual_interest",),
    )
    result = _run(facts)
    assert _statuses(result) == [
        ("provisional", "schedule_replaced", "L-1", date(2025, 9, 20), "rescheduling")
    ]
    assert [(p.date, p.amount_minor) for p in result.schedule_interest] == [
        (date(2025, 9, 5), 2_123)
    ]
    assert result.balances == {("L-1", "principal"): 403_304}
    # the rescheduling's table imported (4 033,04 € over 24 months from 2025-10-20): its own
    # instalments until the acceleration (20,17 + 19,37 = 39,54 €), nothing provisional
    table = tuple(
        sc.rebuild(
            "L-1",
            principal_minor=403_304,
            rate_micro=6_000_000,
            months=24,
            first_due=date(2025, 10, 20),
        )
    )
    imported = _run(replace(facts, schedule=table))
    assert _statuses(imported) == []
    assert [(p.date, p.amount_minor) for p in imported.schedule_interest] == [
        (date(2025, 10, 20), 2_017),
        (date(2025, 11, 20), 1_937),
    ]
    # no rescheduling: the contract's table throughout (#31-#33 unpaid: 57,27 €), as before
    kept = _run(consumer(events=ACC, cash=_paid_30(), claimed=("contractual_interest",)))
    assert _statuses(kept) == []
    assert kept.balances == {("L-1", "principal"): 403_304, ("L-1", "contractual_interest"): 5_727}


def test_an_acceleration_after_the_replacement_is_not_judged() -> None:
    """The same facts, every accessory claimed: the acceleration of 2025-12-10 comes after the table
    was replaced; its readings would read the replaced table's arrears, so nothing is computed from
    it — no late interest, no D312-16 indemnity, no note on its notice's delay, no acceleration
    status."""
    facts = consumer(events=(*ACC, _resched(date(2025, 9, 20))), cash=_paid_30())
    result = _run(facts)
    assert _statuses(result) == [
        ("provisional", "schedule_replaced", "L-1", date(2025, 9, 20), "rescheduling")
    ]
    assert result.lines == ()
    assert result.charges == ()
    assert [n for n in result.notes if n.code == "notice_delay_not_assessed"] == []
    # the acceleration before the replacement: counted, its figures until the replacement only
    later = consumer(events=(*ACC, _resched(date(2026, 1, 15))))
    counted = _run(later)
    assert _statuses(counted) == [
        ("provisional", "schedule_replaced", "L-1", date(2026, 1, 15), "rescheduling")
    ]
    [line] = counted.lines
    assert (line.component, line.start, line.end, line.base_minor) == (
        "late_interest",
        date(2025, 12, 11),
        date(2026, 1, 15),
        424_666,
    )
    # 4 246,66 € x 6 % x 35 / 365 = 24,4325… → 24,43 €
    assert line.amount_minor == 2_443
    [charge] = counted.charges
    assert (charge.date, charge.amount_minor) == (date(2025, 12, 10), 27_086)


def test_after_the_replacement_the_capital_not_yet_due_on_its_eve_stays_held() -> None:
    """Review round 6 (new:payment-after-replacement-imputes-capital-not-yet-due): a payment of
    1 000,00 € on 2025-10-10, after the rescheduling of 2025-09-20 (its table not recorded), no
    acceleration. The replaced table is read only in its window: on the replacement's eve
    (2025-09-19) the capital not yet due is the capital after #30, 4 033,04 €, and it stays held —
    the payment imputes only what was due then, #30 (21,23 € of interest, then 213,62 € of capital:
    4 246,66 - 4 033,04), and 1 000,00 - 21,23 - 213,62 = 765,15 € is held (design §8.6 step 1,
    the packs' `not_yet_due_capital: held_until_acceleration`). Never 978,77 € of capital, as when
    nothing was held (review round 5), nor 449,53 € with the replaced table read through (#31's
    234,85 € too). The card says which capital is held and since when."""
    cash = [f.CashEvent("VIR-1", date(2025, 10, 10), 100_000, booking=date(2025, 10, 10))]
    facts = consumer(
        events=(_resched(date(2025, 9, 20)),), cash=cash, claimed=("contractual_interest",)
    )
    result = _run(facts)
    [paid] = result.cash
    assert sorted((x.component, x.amount_minor) for x in paid.lines) == [
        ("contractual_interest", 2_123),
        ("principal", 21_362),
    ]
    assert paid.remainder_minor == 76_515
    assert result.balances == {("L-1", "principal"): 403_304}
    held = [(n.code, n.date, n.detail) for n in result.notes if n.code == "not_yet_due_capital"]
    assert held == [("not_yet_due_capital", date(2025, 9, 20), "403304:rescheduling")]


def test_a_payment_after_a_replacement_never_takes_the_capital_held_before_it() -> None:
    """The reviewer's file: 6 000,00 € opening on 2024-03-01 (example 1's table recorded), a
    rescheduling of 2024-06-20 whose table is not imported, 500,00 € paid on 2024-07-10, no
    acceleration. On the eve (2024-06-19) the table holds 7 128,08 € after #15, more than the
    principal: none of the 6 000,00 € was due. The payment takes #12-#15's interest (39,58 + 38,60 +
    37,62 + 36,63 = 152,43 €), never capital, and 347,57 € is held: the total stays 6 000,00 €
    (head of round 5: 347,57 € on principal, 5 652,43 €). Without the rescheduling #16's interest
    too (35,64 €: 188,07 € in all, 311,93 € held), as before."""
    cash = [f.CashEvent("P1", date(2024, 7, 10), 50_000, booking=date(2024, 7, 10))]
    facts = consumer(
        start=date(2024, 3, 1),
        principal=600_000,
        events=(_resched(date(2024, 6, 20)),),
        cash=cash,
        claimed=("contractual_interest",),
    )
    result = _run(facts, through=date(2024, 8, 1))
    [paid] = result.cash
    assert [(x.component, x.amount_minor) for x in paid.lines] == [("contractual_interest", 15_243)]
    assert paid.remainder_minor == 34_757
    assert result.totals()["total"] == 600_000
    held = [(n.date, n.detail) for n in result.notes if n.code == "not_yet_due_capital"]
    assert held == [(date(2024, 6, 20), "600000:rescheduling")]
    kept = _run(replace(facts, events=()), through=date(2024, 8, 1))
    [paid] = kept.cash
    assert [(x.component, x.amount_minor) for x in paid.lines] == [("contractual_interest", 18_807)]
    assert paid.remainder_minor == 31_193
    held = [(n.date, n.detail) for n in kept.notes if n.code == "not_yet_due_capital"]
    assert held == [(date(2024, 8, 1), "600000")]


def test_a_payment_on_the_replacement_s_day_takes_no_capital_not_yet_due_the_day_before() -> None:
    """The property's shrunk counterexample (test_engine_properties, design §8.6 step 1): a
    rescheduling, a notice received the day before and an acceleration it does not justify (no
    delay stated), all on our start, 2024-02-29; a principal of 0,01 € and 0,01 € paid that day.
    On the eve no instalment had made that cent due (the table holds far more after #10): the
    payment takes no principal and is held."""
    med = f.Event(
        "MED",
        "formal_notice",
        date(2024, 2, 28),
        details={"sent_on": "2024-02-28", "method": "lrar", "received_on": "2024-02-28"},
    )
    acc = f.Event("DT", "acceleration", date(2024, 2, 29), details={"notice_event_id": "MED"})
    facts = consumer(
        start=date(2024, 2, 29),
        principal=1,
        events=(med, acc, _resched(date(2024, 2, 29))),
        cash=[f.CashEvent("P0", date(2024, 2, 29), 1)],
        terms={"statutory_indemnity_clause": False},
    )
    result = _run(facts, through=date(2024, 2, 29))
    [paid] = result.cash
    assert paid.lines == ()
    assert paid.remainder_minor == 1
    assert _statuses(result) == [
        ("provisional", "schedule_replaced", "L-1", date(2024, 2, 29), "rescheduling")
    ]


def test_a_professional_loan_holds_the_capital_not_yet_due_after_a_replacement_too() -> None:
    """Example 2's table (50 000,00 € at 4,2 % over 60 months from 2022-07-10), the opening
    19 560,47 € (after #38), a rescheduling of 2025-09-20 whose table is not recorded, no
    acceleration, 2 000,00 € paid on 2025-10-01: on the eve the capital after #39 (2025-09-10),
    18 703,58 €, stays held — #39's 68,46 € of interest and 856,89 € of capital (19 560,47 -
    18 703,58) are taken, 2 000,00 - 925,35 = 1 074,65 € is held."""
    cash = [f.CashEvent("VIR-P", date(2025, 10, 1), 200_000, booking=date(2025, 10, 1))]
    facts = pro(events=(_resched(date(2025, 9, 20)),), cash=cash)
    result = _run(facts, pack=PRO)
    [paid] = result.cash
    assert sorted((x.component, x.amount_minor) for x in paid.lines) == [
        ("contractual_interest", 6_846),
        ("principal", 85_689),
    ]
    assert paid.remainder_minor == 107_465
    held = [(n.date, n.detail) for n in result.notes if n.code == "not_yet_due_capital"]
    assert held == [(date(2025, 9, 20), "1870358:rescheduling")]


def test_measures_make_the_file_hors_calcul_without_a_provisional_status() -> None:
    """Measures replace the table too, but the consumer file is hors calcul from them (L733-1): no
    `schedule_replaced` then — nothing is computed from that day whatever the table."""
    facts = consumer(events=(*ACC, f.Event("MES", "surendettement_measures", date(2025, 9, 20))))
    result = _run(facts)
    assert [s.reason for s in result.statuses] == ["surendettement_measures"]
    assert result.frozen_from == date(2025, 9, 20)


def test_a_replacement_before_our_start_stops_the_loan_from_it() -> None:
    """A rescheduling of 2025-06-20, before our start, whose table is not recorded: the contract's
    table is not the one in force during our servicing — no instalment of it is read, the file
    provisional since the rescheduling."""
    facts = consumer(
        principal=470_000,
        events=(*ACC, _resched(date(2025, 6, 20))),
        claimed=("contractual_interest",),
    )
    result = _run(facts)
    assert _statuses(result) == [
        ("provisional", "schedule_replaced", "L-1", date(2025, 6, 20), "rescheduling")
    ]
    assert result.schedule_interest == ()
    assert result.balances == {("L-1", "principal"): 470_000}


def test_a_professional_loan_s_figures_stop_at_the_replacement_too() -> None:
    """M3b-3's professional loan (example 2's table rebuilt from 50 000,00 € at 4,2 % over 60
    months from 2022-07-10): a rescheduling of 2025-09-20, before the acceleration of 2025-09-30,
    its table not recorded: #39's interest (2025-09-10) only, nothing from 2025-09-20 — no late
    interest, no indemnity —, the file provisional."""
    facts = pro(
        events=(
            *loan_events(date(2025, 9, 15), date(2025, 9, 30), days=8),
            _resched(date(2025, 9, 20)),
        )
    )
    result = _run(facts, pack=PRO)
    assert _statuses(result) == [
        ("provisional", "schedule_replaced", "P-1", date(2025, 9, 20), "rescheduling")
    ]
    assert [p.date for p in result.schedule_interest] == [date(2025, 9, 10)]
    assert result.lines == ()
    assert result.charges == ()
    without = _run(pro(), pack=PRO)
    assert _statuses(without) == []
    assert without.lines != ()


def test_an_instalment_due_on_the_replacement_s_day_is_not_read() -> None:
    """A rescheduling on #31's due date (2025-10-05) replaces the table from that day (`_window`:
    #31 is no first due date of the table): #30's interest only, never #31's. A payment that day
    takes what was due on the eve — #30, 21,23 € of interest and 213,62 € of capital — and holds
    the rest (1 000,00 - 234,85 = 765,15 €), the capital not yet due on the eve (4 033,04 €)
    staying held (review round 6); never #31's 234,85 € (the replaced table read on its
    replacement's day: 1 000,00 - 21,23 - 20,17 - 213,62 - 214,68 = 530,30 € held)."""
    cash = [f.CashEvent("VIR-1", date(2025, 10, 5), 100_000, booking=date(2025, 10, 5))]
    facts = consumer(
        events=(_resched(date(2025, 10, 5)),), cash=cash, claimed=("contractual_interest",)
    )
    result = _run(facts)
    assert [(p.date, p.amount_minor) for p in result.schedule_interest] == [
        (date(2025, 9, 5), 2_123)
    ]
    [paid] = result.cash
    assert sorted((x.component, x.amount_minor) for x in paid.lines) == [
        ("contractual_interest", 2_123),
        ("principal", 21_362),
    ]
    assert paid.remainder_minor == 76_515


def test_a_table_whose_first_due_date_is_the_replacement_s_day_is_read_both_ways() -> None:
    """Review round 7 (new:contract-table-replaced-on-its-first-due-date-read-as-put-in-place;
    round 6 read it as put in place): a rescheduling of 2025-10-20 and a table imported whose first
    instalment falls on 2025-10-20 (4 033,04 € over 24 months at 6 %). The dates cannot tell the
    table the rescheduling put in place from the one it replaced on its first day (a contract's
    table is in force before its first instalment), so the figures take the reading that claims
    less: nothing more is computed of the loan from that day — no interest, the capital not yet
    due on its eve (the whole table, 4 033,04 €) held — and the file is provisional with a reason
    naming the date conflict, never « n'est pas importé » (`schedule_replaced`). The same table
    from 2025-11-20 is the one the rescheduling put in place, read: #1-#4, 75,89 €; 3 393,93 €
    held."""
    claimed = ("contractual_interest",)
    for first, statuses, interest, notes in (
        (
            date(2025, 10, 20),
            [
                (
                    "provisional",
                    "schedule_same_day_replacement",
                    "L-1",
                    date(2025, 10, 20),
                    "rescheduling",
                )
            ],
            [],
            [
                ("forclusion_start_unread", date(2025, 10, 20), "rescheduling:same_day"),
                ("not_yet_due_capital", date(2025, 10, 20), "403304:rescheduling:same_day"),
            ],
        ),
        (
            date(2025, 11, 20),
            [],
            [2_017, 1_937, 1_858, 1_777],
            [
                ("forclusion_start_unread", date(2025, 10, 20), "rescheduling:not_recorded"),
                ("not_yet_due_capital", THROUGH, "339393"),
            ],
        ),
    ):
        table = tuple(
            sc.rebuild(
                "L-1", principal_minor=403_304, rate_micro=6_000_000, months=24, first_due=first
            )
        )
        facts = replace(
            consumer(events=(_resched(date(2025, 10, 20)),), claimed=claimed), schedule=table
        )
        result = _run(facts)
        assert _statuses(result) == statuses, first
        assert [p.amount_minor for p in result.schedule_interest] == interest, first
        assert [
            (n.code, n.date, n.detail) for n in result.notes if n.code != "not_claimed"
        ] == notes, first


def test_a_file_hors_calcul_from_our_start_says_nothing_of_a_replacement_before_it() -> None:
    """A variable rate makes the consumer file hors calcul from our start: nothing is computed from
    then whatever the table, so a rescheduling before our start adds no provisional status."""
    facts = consumer(
        events=(_resched(date(2025, 6, 20)),),
        terms={"rate_type": "variable"},
        claimed=("contractual_interest",),
    )
    result = _run(facts)
    assert [(s.state, s.reason) for s in result.statuses] == [("hors_calcul", "rate_type")]


def test_an_acceleration_before_our_start_is_not_judged_after_a_replacement_before_it() -> None:
    """An acceleration of 2025-07-10 (its notice received 2025-06-20, 15 days), then a rescheduling
    of 2025-08-01, both before our start (2025-08-20), the rescheduling's table not recorded: the
    acceleration's readings would read the opening on the replaced table, so nothing is computed
    from it — the only status is the replacement's, and no note of an acceleration before our
    start."""
    facts = consumer(
        events=(
            *loan_events(date(2025, 6, 20), date(2025, 7, 10)),
            _resched(date(2025, 8, 1)),
        )
    )
    result = _run(facts)
    assert _statuses(result) == [
        ("provisional", "schedule_replaced", "L-1", date(2025, 8, 1), "rescheduling")
    ]
    assert [n.code for n in result.notes if n.code.startswith("acceleration")] == []


# -- review round 7 --------------------------------------------------------------------------------


def test_a_rescheduling_on_the_contract_table_s_first_due_date_stops_the_figures() -> None:
    """Review round 7 (new:contract-table-replaced-on-its-first-due-date-read-as-put-in-place): the
    reviewer's file — the contract's table recorded (its first instalment 2023-04-05), a
    rescheduling recorded on 2023-04-05, its own table not imported, through 2026-03-10. Round 6
    read the contract's table as the one the rescheduling put in place: « Calcul à jour », 126,01 €
    of interest from 2025-09-05, 4 372,67 €, 2 728,72 € held. Read as replaced on its first day
    (claims less): nothing more is computed of the loan from 2023-04-05, before our start — no
    interest, 4 246,66 €, the capital not yet due on the eve (the whole table, 10 000,00 €) bounding
    the hold to the opening —, provisional, the reason naming the date conflict."""
    result = _run(consumer(events=(_resched(date(2023, 4, 5)),)))
    assert _statuses(result) == [
        ("provisional", "schedule_same_day_replacement", "L-1", date(2023, 4, 5), "rescheduling")
    ]
    assert result.schedule_interest == ()
    assert result.totals()["interest"] == 0
    assert result.totals()["total"] == 424_666
    assert [(n.date, n.detail) for n in result.notes if n.code == "not_yet_due_capital"] == [
        (date(2023, 4, 5), "424666:rescheduling:same_day")
    ]
    day_after = _run(consumer(events=(_resched(date(2023, 4, 6)),)))
    assert _statuses(day_after) == [
        ("provisional", "schedule_replaced", "L-1", date(2023, 4, 6), "rescheduling")
    ]
    assert [(n.date, n.detail) for n in day_after.notes if n.code == "not_yet_due_capital"] == [
        (date(2023, 4, 6), "424666:rescheduling")
    ]


def test_the_capital_held_on_the_replacement_s_own_day_is_dated_on_it() -> None:
    """Review round 7 (the reviewer's V4, `through > replaced`): through on the rescheduling's day
    (2025-10-20) — the capital not yet due on its eve, after #31 (3 818,36 €), is held since the
    rescheduling, its kind named, never « retenu jusqu'à la déchéance du terme » (an acceleration
    on or after the replacement is never judged)."""
    facts = consumer(events=(_resched(date(2025, 10, 20)),), claimed=("contractual_interest",))
    result = _run(facts, date(2025, 10, 20))
    assert [(n.date, n.detail) for n in result.notes if n.code == "not_yet_due_capital"] == [
        (date(2025, 10, 20), "381836:rescheduling")
    ]


def test_an_instalment_due_on_the_replacement_s_eve_is_due_for_a_later_payment() -> None:
    """Review round 7 (the reviewer's V22, the table read two days before the replacement): a
    rescheduling of 2025-10-06, #31 due on its eve (2025-10-05), 1 000,00 € paid on 2025-10-10.
    By hand (the table above: #30 21,23 € + 213,62 €, #31 20,17 € + 214,68 €): the payment takes
    #30 and #31, 41,40 € of interest and 428,30 € of capital; the capital after #31, 3 818,36 €,
    stays held, and so do the 530,30 € left (1 000,00 - 469,70). Never #30 alone (213,62 € of
    capital, 4 033,04 € held)."""
    cash = [f.CashEvent("VIR-1", date(2025, 10, 10), 100_000, booking=date(2025, 10, 10))]
    facts = consumer(
        events=(_resched(date(2025, 10, 6)),), cash=cash, claimed=("contractual_interest",)
    )
    result = _run(facts)
    [paid] = result.cash
    assert sorted((x.component, x.amount_minor) for x in paid.lines) == [
        ("contractual_interest", 4_140),
        ("principal", 42_830),
    ]
    assert paid.remainder_minor == 53_030
    assert [(n.date, n.detail) for n in result.notes if n.code == "not_yet_due_capital"] == [
        (date(2025, 10, 6), "381836:rescheduling")
    ]
    assert result.totals()["total"] == 381_836


def test_a_professional_loan_s_table_due_first_on_its_rescheduling_s_day() -> None:
    """Review round 7, every loan pack: the professional loan's table (its first instalment
    2022-07-10) and a rescheduling recorded that day. The figures stop at it, the file
    provisional with the date conflict named (claims less). Its prescription (OQ-107: the earlier
    of the first unpaid instalment and the acceleration) reads both ways: read as put in place by
    the rescheduling, the table's own incident (2025-09-10, as without the rescheduling); read as
    replaced on its first day, the reading stops on the eve of 2022-07-10 without an incident —
    the first, on a table not imported, falls on or after that day, maybe before 2025-09-10. Round
    7 took 2025-09-10 (« none » for the replaced reading); review round 8
    (new:professional-prescription-start-from-a-cut-reading): no date (OQ-121). Nothing paid at
    all (50 000,00 € of capital and 10 000,00 € of the seller's interest at our start: 31 296,42 €
    of capital due by 2025-09-29 and the interest exceed #1-#39's 36 088,65 €, by hand), the oldest
    instalment is the table's first, due on the rescheduling's day: 2022-07-10 — on or before every
    incident the replaced reading could date, so the start is known: 2022-07-10 → 2027-07-10 (never
    #2's 2022-08-10)."""
    plain = _run(pro(), pack=PRO)
    assert [(x.kind, x.start) for x in plain.limitation] == [("prescription", date(2025, 9, 10))]
    events = (*pro().events, _resched(date(2022, 7, 10)))
    result = _run(pro(events=events), pack=PRO)
    assert _statuses(result) == [
        ("provisional", "schedule_same_day_replacement", "P-1", date(2022, 7, 10), "rescheduling")
    ]
    assert result.limitation == ()
    for extra in ((), (_resched(date(2022, 7, 10)),)):
        base = pro(principal=5_000_000)
        unpaid = replace(
            base,
            events=(*base.events, *extra),
            deltas=(*base.deltas, f.Delta("P-1", "accrued_interest", date(2025, 8, 20), 1_000_000)),
        )
        found = _run(unpaid, pack=PRO)
        assert [(x.kind, x.start, x.date) for x in found.limitation] == [
            ("prescription", date(2022, 7, 10), date(2027, 7, 10))
        ], extra


# -- review round 8 --------------------------------------------------------------------------------


def test_a_rebuilt_contract_table_replaced_on_its_first_due_date_stops_as_replaced() -> None:
    """new:rebuilt-contract-table-read-both-ways-card-says-data-cannot-tell: the contract's table
    rebuilt from its terms (`schedule.from_terms`, the loader's rebuild when no table is imported)
    is the contract's own: a rescheduling on its first due date (2023-04-05) replaced it — never
    `schedule_same_day_replacement` (« nos données ne disent pas si ce tableau est celui qu'il met
    en place ou celui qu'il remplace »), but `schedule_replaced` (« le tableau d'amortissement qu'il
    met en place n'est pas importé »). The figures as round 7's (4 246,66 €, no interest), the
    capital not yet due on the eve held, its note without `same_day`."""
    terms = {
        "principal_minor": 1_000_000,
        "contract_rate_percent": "6",
        "term_months": 48,
        "first_due_date": "2023-04-05",
        "instalment_minor": 23_485,
    }
    rebuilt = sc.from_terms("L-1", terms)
    assert isinstance(rebuilt, list)
    assert [x.due_date for x in rebuilt] == [x.due_date for x in consumer().schedule]
    facts = replace(consumer(events=(_resched(date(2023, 4, 5)),)), schedule=tuple(rebuilt))
    result = _run(facts)
    assert _statuses(result) == [
        ("provisional", "schedule_replaced", "L-1", date(2023, 4, 5), "rescheduling")
    ]
    assert result.totals()["total"] == 424_666
    assert result.totals()["interest"] == 0
    assert [(n.date, n.detail) for n in result.notes if n.code == "not_yet_due_capital"] == [
        (date(2023, 4, 5), "424666:rescheduling")
    ]
    # before its first due date too: a rebuilt table is never one a replacement put in place
    early = _run(replace(facts, events=(_resched(date(2023, 3, 20)),)))
    assert _statuses(early) == [
        ("provisional", "schedule_replaced", "L-1", date(2023, 3, 20), "rescheduling")
    ]
    assert early.schedule_interest == ()
    imported = _run(consumer(events=(_resched(date(2023, 3, 20)),)))
    assert _statuses(imported) == []
    assert imported.totals() == _run(consumer(events=())).totals()


def test_only_the_contract_s_terms_mark_a_table_rebuilt() -> None:
    """Review round 8: `from_terms` marks every line `rebuilt` (the contract's own table), the
    French rebuild alone none (a table recorded with those lines, as an import records one); a
    table both rebuilt and imported is refused."""
    terms = {
        "principal_minor": 1_000_000,
        "contract_rate_percent": "6",
        "term_months": 48,
        "first_due_date": "2023-04-05",
    }
    rebuilt = sc.from_terms("L-1", terms)
    assert isinstance(rebuilt, list)
    assert {x.rebuilt for x in rebuilt} == {True}
    assert {x.rebuilt for x in consumer().schedule} == {False}
    mixed = (*rebuilt[:1], *consumer().schedule[1:])
    with pytest.raises(ValueError, match="both rebuilt and imported: L-1"):
        _run(replace(consumer(), schedule=mixed))


def test_a_professional_loan_s_prescription_is_not_dated_from_a_cut_reading() -> None:
    """new:professional-prescription-start-from-a-cut-reading: the professional loan's prescription
    runs from the earlier of the first unpaid instalment and the acceleration (OQ-107). pro():
    nothing paid since our start, #39 (2025-09-10) the first unpaid, the acceleration of 2025-09-30:
    2025-09-10 → 2030-09-10 (M3b-3's base gave it with a rescheduling too, reading the replaced
    table past it). A rescheduling on 2025-09-01, 09-09 or 09-10 whose table is not imported cuts
    the reading before #39: the first incident after it, on a table not imported, may come before
    the acceleration — round 5 read « none » and gave the acceleration's date, 2025-09-30 →
    2030-09-30, a later start (claims more). No date now (OQ-121, founder question 20). From
    2025-09-11 the reading dates #39 before the cut: 2025-09-10 → 2030-09-10. Likewise our servicing
    ending, or the file hors calcul (a judgment), on 2025-09-05: no date; ending on 2025-09-11, #39
    read."""
    acc = pro().events
    for day in (date(2025, 9, 1), date(2025, 9, 9), date(2025, 9, 10)):
        result = _run(pro(events=(*acc, _resched(day))), pack=PRO)
        assert result.limitation == (), day
    for day in (date(2025, 9, 11), date(2025, 9, 29)):
        result = _run(pro(events=(*acc, _resched(day))), pack=PRO)
        assert [(x.kind, x.start, x.date) for x in result.limitation] == [
            ("prescription", date(2025, 9, 10), date(2030, 9, 10))
        ], day
    judgment = _run(pro(events=(*acc, f.Event("J", "judgment", date(2025, 9, 5)))), pack=PRO)
    assert [s.reason for s in judgment.statuses] == ["judgment"]
    assert judgment.limitation == ()
    # a rescheduling the tape alone reports before the table's first instalment: never read for
    # the prescription (brief B8; M3b-3 reads the latest table), the start unchanged
    taped = f.Event("RT", "rescheduling", date(2022, 7, 1), source="tape")
    assert [(x.start, x.date) for x in _run(pro(events=(*acc, taped)), pack=PRO).limitation] == [
        (date(2025, 9, 10), date(2030, 9, 10))
    ]
    ended = _run(replace(pro(), servicing_end=date(2025, 9, 5)), pack=PRO)
    assert ended.limitation == ()
    late = _run(replace(pro(), servicing_end=date(2025, 9, 11)), pack=PRO)
    assert [(x.start, x.date) for x in late.limitation] == [(date(2025, 9, 10), date(2030, 9, 10))]


def test_a_cut_reading_never_hides_an_earlier_known_start() -> None:
    """Review round 8, `limitation.Unknown`: a rule whose anchor our records cannot date, but not
    before a day, gets a date only when another anchor dates its start on or before that day (the
    earliest is then known); else none — never a later anchor in its place."""
    item = f.Item("P-1", "loan_principal", due_date=None, issue_date=date(2022, 6, 1))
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
