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

from engine_helpers import consumer, loan_events, pro, tables

from collectoo_worker import rule_packs
from collectoo_worker.engine import facts as f
from collectoo_worker.engine import packs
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


def test_after_the_replacement_nothing_is_held_from_the_replaced_table() -> None:
    """A payment of 1 000,00 € on 2025-10-10, after the rescheduling of 2025-09-20 (its table not
    recorded), no acceleration: the replaced table no longer says which capital is not yet due, so
    none is held — the payment imputes whole (#30's interest 21,23 €, then 978,77 € of capital;
    claims less), never 449,53 € with 550,47 € left over as the replaced table's 3 818,36 € held
    after #31 would."""
    cash = [f.CashEvent("VIR-1", date(2025, 10, 10), 100_000, booking=date(2025, 10, 10))]
    facts = consumer(
        events=(_resched(date(2025, 9, 20)),), cash=cash, claimed=("contractual_interest",)
    )
    result = _run(facts)
    [paid] = result.cash
    assert sorted((x.component, x.amount_minor) for x in paid.lines) == [
        ("contractual_interest", 2_123),
        ("principal", 97_877),
    ]
    assert paid.remainder_minor == 0
    assert result.balances == {("L-1", "principal"): 326_789}
    assert [n for n in result.notes if n.code == "not_yet_due_capital"] == []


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
    """A rescheduling on #31's due date (2025-10-05) replaces the table from that day (the window's
    end is exclusive: `_window`): #30's interest only, never #31's; a payment that day holds no
    capital not yet due (the replaced table's 3 818,36 € after #31 would leave 1 000,00 - 21,23 -
    428,30 = 550,47 € unallocated)."""
    cash = [f.CashEvent("VIR-1", date(2025, 10, 5), 100_000, booking=date(2025, 10, 5))]
    facts = consumer(
        events=(_resched(date(2025, 10, 5)),), cash=cash, claimed=("contractual_interest",)
    )
    result = _run(facts)
    assert [(p.date, p.amount_minor) for p in result.schedule_interest] == [
        (date(2025, 9, 5), 2_123)
    ]
    [paid] = result.cash
    assert paid.remainder_minor == 0
    assert sum(x.amount_minor for x in paid.lines) == 100_000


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
