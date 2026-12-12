"""M3b-3, fix round 2 on the stack: a professional loan whose table a recorded rescheduling
replaced (`engine.replay._replaced`, M3b-4's reviewed rule, brought here with the import of such a
table), and what is read of the days before a table was put in place: nothing (`_before_table`).

Example 2's loan: 50 000,00 € at 4,2 % over 60 months from 2022-07-10, 19 560,47 € owed at our start
(2025-08-20), so #39 due on 2025-09-10: 68,46 € of interest, 856,89 € of capital."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from typing import cast

import pytest
from engine_helpers import loan_events, notice, pro, tables

from collectoo_worker import engine_db, rule_packs
from collectoo_worker.engine import facts as f
from collectoo_worker.engine import schedule as sc
from collectoo_worker.engine.replay import Replay, replay

PACK = rule_packs.load_file(
    rule_packs.RULE_PACKS / "professional_loan.professional_credit" / "2016-10-01.r2.yaml"
)
THROUGH = date(2026, 3, 31)
#: The contract's terms a table is rebuilt from.
TERMS = {
    "principal_minor": 5_000_000,
    "contract_rate_percent": "4.2",
    "term_months": 60,
    "first_due_date": "2022-07-10",
}


def _run(facts: f.Facts, through: date = THROUGH) -> Replay:
    return replay(facts, [PACK], tables(), through=through)


def _resched(day: date, *, source: str = "ops", item: str | None = None) -> f.Event:
    return f.Event("RES", "rescheduling", day, item, source=source)


def _table(*lines: tuple[date, int, int], item: str = "P-1") -> tuple[f.ScheduleLine, ...]:
    left, out = sum(capital for _day, capital, _interest in lines), []
    for seq, (day, capital, interest) in enumerate(lines, 1):
        left -= capital
        out.append(f.ScheduleLine(item, seq, day, capital, interest, left))
    return tuple(out)


#: The table a rescheduling of 2025-10-20 put in place: 9 068,46 € due on 2025-11-20.
NEW = _table((date(2025, 11, 20), 900_000, 6_846), (date(2026, 6, 20), 1_056_047, 10_000))


def _statuses(r: Replay) -> list[tuple[str, date | None, str]]:
    seen = dict.fromkeys((s.reason, s.since, s.detail) for s in r.statuses)
    return list(seen)


def _held(r: Replay) -> list[tuple[date | None, str]]:
    return [(n.date, n.detail) for n in r.notes if n.code == "not_yet_due_capital"]


def _starts(r: Replay) -> list[date]:
    return [x.start for x in r.limitation]


# -- the figures stop at a rescheduling whose table is not recorded --------------------------------


def test_the_figures_stop_at_a_rescheduling_whose_table_is_not_recorded() -> None:
    """new:professional-file-rescheduled-without-its-table-claimed-on-the-contract-s. On f0e8b38 the
    contract's table was read on: 19 976,34 €, 415,87 € of its interest through March, « à jour ».
    #39 and #40 (68,46 + 65,46 €), nothing from the rescheduling's day, the file provisional."""
    facts = pro(events=(_resched(date(2025, 10, 20)),))
    result = _run(facts)
    assert [s.state for s in result.statuses] == ["provisional"]
    assert _statuses(result) == [("schedule_replaced", date(2025, 10, 20), "rescheduling")]
    assert [p.date for p in result.schedule_interest] == [date(2025, 9, 10), date(2025, 10, 10)]
    assert result.totals()["total"] == 1_956_047 + 6_846 + 6_546
    assert _held(result) == [(date(2025, 10, 20), "1784369:rescheduling")]
    # the day itself: an instalment due on it is the replaced table's, the next day's too
    for day, dues in ((date(2025, 10, 10), 1), (date(2025, 10, 11), 2)):
        r = _run(pro(events=(_resched(day),)))
        assert len(r.schedule_interest) == dues, day
        assert _held(_run(pro(events=(_resched(day),)), day)) == [
            (day, "1870358:rescheduling" if dues == 1 else "1784369:rescheduling")
        ]
    # no rescheduling, or one the seller's file alone reports: the contract's table throughout
    for events in ((), (_resched(date(2025, 10, 20), source="tape"),)):
        r = _run(pro(events=events))
        assert (_statuses(r), r.totals()["total"]) == ([], 1_997_634), events
    # once its table is imported, the figures follow it
    r = _run(replace(facts, schedule=NEW))
    assert (_statuses(r), r.totals()["total"]) == ([], 1_956_047 + 6_846)
    # one of another loan replaces nothing here
    other = f.Item("P-2", "loan_principal", issue_date=date(2022, 6, 1))
    two = replace(
        facts,
        items=(*facts.items, other),
        schedule=(*facts.schedule, *(replace(x, item_id="P-2") for x in NEW)),
        events=(_resched(date(2025, 10, 20), item="P-2"),),
    )
    r = _run(two)
    assert _statuses(r) == []
    assert r.totals()["total"] == 1_997_634 + 6_846
    # nor does this one's stop the other's figures: 68,46 € of 2025-11-20 beside #39 and #40
    # (new:mutant-survivor-until-per-loan), nor holds its capital: 9 068,46 € pay that instalment
    stopped = replace(two, events=(_resched(date(2025, 10, 20), item="P-1"),))
    r = _run(stopped)
    assert [(s.item_id, s.reason) for s in r.statuses] == [("P-1", "schedule_replaced")]
    assert r.totals()["total"] == 1_956_047 + 6_846 + 6_546 + 6_846
    opened = (*facts.deltas, f.Delta("P-2", "principal", date(2025, 8, 20), 1_956_047))
    paid = f.CashEvent("VIR", date(2025, 11, 21), 906_846, designation=("P-2",))
    r = _run(replace(stopped, deltas=opened, cash=(paid,)))
    assert [(x.item_id, x.component, x.amount_minor) for x in r.cash[0].lines] == [
        ("P-2", "contractual_interest", 6_846),
        ("P-2", "principal", 900_000),
    ]
    # nor hides its own acceleration, of 2025-12-15 on that instalment: 5 % of 19 628,93 €
    later = loan_events(date(2025, 11, 25), date(2025, 12, 15), days=8)
    theirs = tuple(replace(e, item_id="P-2") for e in later)
    r = _run(replace(stopped, deltas=opened, events=(*stopped.events, *theirs)))
    assert [(c.item_id, c.amount_minor) for c in r.charges] == [("P-2", 98_145)]


def test_nothing_after_the_rescheduling_is_judged_on_the_table_it_replaced() -> None:
    """An acceleration on or after it, its notice after it or before: no late interest, no
    indemnity, no status of its own; one before it counts, its figures up to it. On f0e8b38 the
    acceleration of 2026-01-05 was counted on the replaced instalments: 21 131,19 €."""
    later = loan_events(date(2025, 12, 15), date(2026, 1, 5), days=8)
    result = _run(pro(events=(*later, _resched(date(2025, 10, 20)))))
    assert _statuses(result) == [("schedule_replaced", date(2025, 10, 20), "rescheduling")]
    assert (result.lines, result.charges) == ((), ())
    assert result.totals()["total"] == 1_969_439
    same_day = loan_events(date(2025, 9, 15), date(2025, 10, 20), days=8)
    result = _run(pro(events=(*same_day, _resched(date(2025, 10, 20)))))
    assert _statuses(result) == [("schedule_replaced", date(2025, 10, 20), "rescheduling")]
    assert result.charges == ()
    assert _held(result) == [(date(2025, 10, 20), "1784369:rescheduling")]  # none of it made due
    # counted on 2025-09-30: 5 % of 19 628,93 €; 19 560,47 € at 7,2 % from 2025-10-01 to the 20th,
    # 19 days of 365: 73,31 €
    result = _run(pro(events=(*pro().events, _resched(date(2025, 10, 20)))))
    assert _statuses(result) == [("schedule_replaced", date(2025, 10, 20), "rescheduling")]
    assert [(x.start, x.end, x.amount_minor) for x in result.lines] == [
        (date(2025, 10, 1), date(2025, 10, 20), 7_331)
    ]
    assert [c.amount_minor for c in result.charges] == [98_145]
    assert result.totals()["total"] == 1_956_047 + 6_846 + 7_331 + 98_145
    assert _held(result) == []  # all of it due since the acceleration


def test_a_payment_after_the_rescheduling_takes_what_was_due_on_its_eve() -> None:
    """3 000,00 € on 2025-12-01, after the rescheduling of 2025-10-20: #39 and #40, 133,92 € of
    interest and 1 716,78 € of capital, never the capital of #41 (due on 2025-11-10 on the replaced
    table); 1 149,30 € is held. On f0e8b38 #41 was paid too."""
    paid = f.CashEvent("VIR", date(2025, 12, 1), 300_000)
    result = _run(pro(events=(_resched(date(2025, 10, 20)),), cash=(paid,)))
    [cash] = result.cash
    assert {x.component: x.amount_minor for x in cash.lines} == {
        "contractual_interest": 13_392,
        "principal": 171_678,
    }
    assert cash.remainder_minor == 114_930
    assert result.totals()["total"] == 1_784_369


def test_a_rescheduling_before_our_start_stops_the_loan_from_it() -> None:
    """The opening alone, on the seller's figures: no instalment of the replaced table is read, the
    acceleration before our start neither."""
    accelerated = loan_events(date(2025, 7, 1), date(2025, 7, 20), days=8)
    result = _run(pro(events=(*accelerated, _resched(date(2025, 8, 1)))))
    assert _statuses(result) == [("schedule_replaced", date(2025, 8, 1), "rescheduling")]
    assert (result.schedule_interest, result.lines, result.charges) == ((), (), ())
    assert result.totals()["total"] == 1_956_047


def test_nothing_is_said_of_a_table_no_figure_reads_from_that_day() -> None:
    """The file hors calcul, or our servicing ended, by the rescheduling: nothing is computed from
    then whatever the table. A day later, the table is said replaced."""
    on = date(2025, 10, 20)
    judged = f.Event("J", "judgment", on)
    for day, said in ((on, False), (date(2025, 10, 19), True)):
        result = _run(pro(events=(judged, _resched(day))))
        assert ("schedule_replaced" in [s.reason for s in result.statuses]) is said
        ended = _run(replace(pro(events=(_resched(day),)), servicing_end=on))
        assert ("schedule_replaced" in [s.reason for s in ended.statuses]) is said
    # stopped since: the table is said replaced, nothing held any more
    stopped = replace(pro(events=(_resched(on),)), servicing_end=date(2025, 12, 1))
    for through, held in ((date(2025, 11, 30), 1), (date(2025, 12, 1), 0), (THROUGH, 0)):
        r = _run(stopped, through)
        assert (len(_statuses(r)), len(_held(r))) == (1, held), through
    before = _run(
        replace(pro(events=(_resched(date(2025, 8, 1)),)), servicing_end=date(2025, 8, 20))
    )
    assert _statuses(before) == []


def test_a_file_stopped_between_two_reschedulings_needs_the_first_one_s_table() -> None:
    """Fix round 7, new:last-table-asked-for-on-a-file-stopped-before-the-last-rescheduling: judged
    on 2025-11-15, between them. The first one's table gives the instalment due on 2025-11-05:
    19 560,47 € x 6 % / 12 = 97,80 € of interest; the second one's, due first after the judgment,
    replaces it and gives nothing, the judgment the only reason left. The card asks for the last
    one's dated before the judgment (calc-cards-schedule.test.ts)."""
    judged = f.Event("J", "judgment", date(2025, 11, 15))
    two = (_resched(date(2025, 10, 20)), judged, replace(_resched(date(2025, 12, 5)), id="R2"))
    first = _table((date(2025, 11, 5), 50_000, 9_780), (date(2025, 12, 5), 1_906_047, 9_530))
    last = _table((date(2026, 1, 5), 50_000, 4_890), (date(2026, 2, 5), 1_906_047, 4_765))
    for table, total in ((first, 1_965_827), (last, 1_956_047)):
        result = _run(replace(pro(events=two), schedule=table))
        assert result.totals()["total"] == total
        assert _statuses(result) == [("judgment", date(2025, 11, 15), "")]
    # neither imported: the first one's day is where the contract's table stops
    result = _run(pro(events=two))
    assert ("schedule_replaced", date(2025, 10, 20), "rescheduling") in _statuses(result)


def test_a_file_judged_by_the_rescheduling_s_day_keeps_the_table_it_replaced() -> None:
    """Fix round 8, new:forms-ask-for-the-table-of-a-rescheduling-dated-the-day-the-file-stops:
    rescheduled on 2025-10-20 and judged the day before or that very day, the contract's table gives
    #39's and #40's interest, 19 560,47 € x 4,2 % / 12 = 68,46 € and 18 703,58 € x 4,2 % / 12 =
    65,46 €, the judgment the only reason. The rescheduling's own, imported, takes both, with no
    reason to say so: the two forms say not to import it (card.test.ts,
    calc-cards-schedule.test.ts). Judged the day after, the reason asks for it."""
    own = _table((date(2025, 11, 5), 50_000, 9_780), (date(2025, 12, 5), 1_906_047, 9_530))
    asked = ("schedule_replaced", date(2025, 10, 20), "rescheduling")
    for judged, asks in ((19, False), (20, False), (21, True)):
        said = ("judgment", date(2025, 10, judged), "")
        judgment = f.Event("J", "judgment", date(2025, 10, judged))
        facts = pro(events=(_resched(date(2025, 10, 20)), judgment))
        for table, total, reasons in (
            (facts.schedule, 1_956_047 + 6_846 + 6_546, {said, asked} if asks else {said}),
            (own, 1_956_047, {said}),
        ):
            result = _run(replace(facts, schedule=table))
            assert result.totals()["total"] == total, judged
            assert set(_statuses(result)) == reasons, judged


def test_the_earlier_of_two_stops_and_each_loan_say_whose_table_is_missing() -> None:
    """new:mutant-survivors-of-the-day-the-figures-stop. Judged on one day, our servicing ended on
    another, rescheduled between them: the earlier stops the figures, nothing is said of a table,
    #39's 68,46 € alone counted. Two loans judged on 2025-11-15, one rescheduled that very day or
    never: it hides nothing of the other's, of 2025-10-20, whose table stops there (68,46 + 65,46 €
    each, and 62,45 € for the first alone, #41's)."""
    between = _resched(date(2025, 10, 20))
    for judged, ended in (
        (date(2025, 10, 1), date(2025, 12, 1)),
        (date(2025, 12, 1), date(2025, 10, 1)),
    ):
        facts = pro(events=(between, f.Event("J", "judgment", judged)))
        result = _run(replace(facts, servicing_end=ended))
        assert _statuses(result) == [("judgment", judged, "")]
        assert result.totals()["total"] == 1_956_047 + 6_846
    one = pro()
    stop = date(2025, 11, 15)
    two = replace(
        one,
        items=(*one.items, f.Item("P-2", "loan_principal", issue_date=date(2022, 6, 1))),
        schedule=(*one.schedule, *(replace(x, item_id="P-2") for x in one.schedule)),
        deltas=(*one.deltas, f.Delta("P-2", "principal", date(2025, 8, 20), 1_956_047)),
    )
    for late, early in (("P-1", "P-2"), ("P-2", "P-1")):
        events = (
            _resched(stop, item=late),
            replace(_resched(date(2025, 10, 20), item=early), id="R2"),
            f.Event("J", "judgment", stop),
        )
        result = _run(replace(two, events=events))
        said = {(s.reason, s.item_id, s.since) for s in result.statuses}
        assert said == {
            ("judgment", None, stop),
            ("schedule_replaced", early, date(2025, 10, 20)),
        }
        assert result.totals()["total"] == 2 * (1_956_047 + 6_846 + 6_546) + 6_245
        # the other never rescheduled: the same reason, the same figures
        result = _run(replace(two, events=events[1:]))
        assert {(s.reason, s.item_id, s.since) for s in result.statuses} == said
        assert result.totals()["total"] == 2 * (1_956_047 + 6_846 + 6_546) + 6_245


def test_nothing_is_computed_nor_held_from_the_day_the_figures_stop() -> None:
    """The same finding. Our servicing ended on an instalment's day: that one is not read, the one
    before it is. The end is a posting date (design §9.1). Judged: no capital « non échu » is said
    held any more."""
    for ended, interest in ((10, 6_846), (11, 6_846 + 6_546), (20, 6_846 + 6_546)):
        result = _run(replace(pro(events=()), servicing_end=date(2025, 10, ended)))
        assert (result.totals()["total"], _statuses(result)) == (1_956_047 + interest, []), ended
        assert date(2025, 10, ended) in result.posting_dates  # design §9.1
    judged = pro(events=(f.Event("J", "judgment", date(2025, 11, 15)),))
    assert len(_held(_run(judged, date(2025, 11, 14)))) == 1
    assert (_held(_run(judged, date(2025, 11, 15))), _held(_run(judged))) == ([], [])


def test_a_table_due_first_on_the_rescheduling_s_day_may_be_either() -> None:
    """The table the agreement put in place, or the one it replaced on its first day: nothing
    recorded says. The figures stop there, all the capital held, the reason naming the conflict; the
    contract's own table, rebuilt from its terms, is replaced whatever the day."""
    first = date(2022, 7, 10)
    result = _run(pro(events=(_resched(first),)))
    assert _statuses(result) == [("schedule_same_day_replacement", first, "rescheduling")]
    assert result.totals()["total"] == 1_956_047
    assert _held(result) == [(first, "1956047:rescheduling:same_day")]
    # put in place the day before: read; replaced the day after
    assert _statuses(_run(pro(events=(_resched(date(2022, 7, 9)),)))) == []
    after = _run(pro(events=(_resched(date(2022, 7, 11)),)))
    assert _statuses(after) == [("schedule_replaced", date(2022, 7, 11), "rescheduling")]
    rebuilt = sc.from_terms("P-1", TERMS)
    assert isinstance(rebuilt, list)
    assert [replace(x, rebuilt=False) for x in rebuilt] == list(pro().schedule)
    for day in (date(2022, 7, 1), first, date(2025, 10, 20)):
        r = _run(replace(pro(events=(_resched(day),)), schedule=tuple(rebuilt)))
        assert _statuses(r) == [("schedule_replaced", day, "rescheduling")]
        assert _held(r)[0][1].endswith(":rescheduling")
    # two of them: the first replaced it, rebuilt or imported
    two = (_resched(date(2025, 11, 20)), replace(_resched(date(2025, 10, 20)), id="R0"))
    for table in (tuple(rebuilt), pro().schedule):
        r = _run(replace(pro(events=two), schedule=table))
        assert _statuses(r) == [("schedule_replaced", date(2025, 10, 20), "rescheduling")]


#: A table due first on 2026-02-20, 9 000,00 € and 200,00 € of interest.
LATER = _table((date(2026, 2, 20), 900_000, 20_000), (date(2026, 8, 20), 1_056_047, 10_000))


def _again(
    *days: date, since: Sequence[int] = (), table: Sequence[f.ScheduleLine] = LATER
) -> f.Facts:
    """Rescheduled on each of `days`; those of `since`, by rank, recorded after the table was
    imported."""
    events = tuple(replace(_resched(day), id=f"R{k}") for k, day in enumerate(days))
    said = tuple(("P-1", f"R{k}") for k in since)
    return replace(pro(events=events), schedule=tuple(table), since_import=said)


@pytest.mark.parametrize("days", [(date(2025, 10, 20), date(2026, 1, 15)), (date(2026, 1, 15),)])
def test_a_rescheduling_recorded_since_the_table_never_put_it_in_place(days: tuple[date]) -> None:
    """new:loan-rescheduled-again-before-the-recorded-table-s-first-instalment-still-computed-on-it.
    Rescheduled on 2025-10-20, that agreement's table imported, then again on 2026-01-15, before its
    first instalment; or the contract's own table imported, due first on 2026-02-20, and one
    rescheduling. On 38dd832 the table was read on: 19 760,47 €, « à jour ». Nothing from the
    rescheduling's day: the capital, 19 560,47 €, held."""
    again, day = _again(*days, since=[len(days) - 1]), date(2026, 1, 15)
    result = _run(again)
    assert _statuses(result) == [("schedule_replaced", day, "rescheduling")]
    assert (result.totals()["total"], _held(result)) == (1_956_047, [(day, "1956047:rescheduling")])
    # an acceleration of 2026-03-20 on its instalment of 2026-02-20: 20 787,08 € on 38dd832
    notified = loan_events(date(2026, 3, 1), date(2026, 3, 20), days=8)
    result = _run(replace(again, events=(*again.events, *notified)))
    assert _statuses(result) == [("schedule_replaced", day, "rescheduling")]
    assert (result.charges, result.totals()["total"]) == ((), 1_956_047)
    # until a table is imported after it: the figures follow that one
    result = _run(replace(again, since_import=()))
    assert (_statuses(result), result.totals()["total"]) == ([], 1_956_047 + 20_000)


def test_which_reschedulings_recorded_since_the_table_replace_it() -> None:
    """None older than the one that put it in place; one of its day does; one of the table's first
    due date too, never said to be perhaps the one that put it in place; of one after it, nothing
    changes; a table rebuilt from the terms is replaced by each; another loan's fact is not this
    one's."""
    put, first = date(2025, 10, 20), date(2026, 2, 20)
    rows: tuple[tuple[date, bool, str | None], ...] = (
        (date(2025, 9, 1), True, None),
        (date(2025, 10, 19), True, None),
        (put, True, "schedule_replaced"),
        (date(2026, 2, 19), True, "schedule_replaced"),
        (date(2026, 2, 19), False, None),
        (first, True, "schedule_replaced"),
        (first, False, "schedule_same_day_replacement"),
        (date(2026, 2, 21), True, "schedule_replaced"),
        (date(2026, 2, 21), False, "schedule_replaced"),
    )
    for day, since, reason in rows:
        result = _run(_again(put, day, since=[1] if since else []))
        said = [(reason, day, "rescheduling")] if reason else []
        assert _statuses(result) == said, (day, since)
    # one of the first due date, which may have put it in place; another since, of a later day
    result = _run(_again(first, date(2026, 3, 1), since=[1]))
    assert _statuses(result) == [("schedule_same_day_replacement", first, "rescheduling")]
    # two of the first due date, one recorded since
    result = _run(_again(first, first, since=[1]))
    assert _statuses(result) == [("schedule_replaced", first, "rescheduling")]
    # one of the first due date, which may have put it in place, never hides one of the day before
    # recorded since: replaced on that day (claims less)
    result = _run(_again(first, date(2026, 2, 19), since=[1]))
    assert _statuses(result) == [("schedule_replaced", date(2026, 2, 19), "rescheduling")]
    # two recorded since: the first of them
    result = _run(_again(put, date(2026, 2, 1), date(2026, 1, 15), since=[1, 2]))
    assert _statuses(result) == [("schedule_replaced", date(2026, 1, 15), "rescheduling")]
    # the seller's file alone reports it, or it was voided
    facts = _again(put, date(2026, 1, 15), since=[1])
    taped = replace(facts, events=(facts.events[0], replace(facts.events[1], source="tape")))
    voided = replace(facts, events=(*facts.events, replace(facts.events[1], id="V", voids="R1")))
    other = replace(facts, since_import=(("P-2", "R1"),))
    for some in (taped, voided, other):
        assert _statuses(_run(some)) == []
    # the first due date's, recorded since the other loan's table was imported, not since this one's
    result = _run(replace(_again(first), since_import=(("P-2", "R0"),)))
    assert _statuses(result) == [("schedule_same_day_replacement", first, "rescheduling")]
    rebuilt = sc.from_terms("P-1", TERMS)
    assert isinstance(rebuilt, list)
    for ranks in ((), (0,), (0, 1)):
        result = _run(_again(put, date(2026, 1, 15), since=ranks, table=rebuilt))
        assert _statuses(result) == [("schedule_replaced", put, "rescheduling")]


def test_the_loader_says_which_reschedulings_were_recorded_since_a_table_s_import() -> None:
    """By the times the two commands were recorded, loan by loan; at the same instant, as recorded
    since (claims less)."""
    batch = engine_db._Batch(cast("engine_db.Conn", None), [], THROUGH)
    noon = datetime(2026, 1, 20, 12, tzinfo=UTC)
    batch.imported["F"] = {"P-2": noon, "P-1": noon + timedelta(hours=1)}
    events = []
    for name, hours, item, kind in (
        ("BEFORE", -1, None, "rescheduling"),
        ("AT", 0, None, "rescheduling"),
        ("BETWEEN", 0.5, None, "rescheduling"),
        ("OF-1", 2, "P-1", "rescheduling"),
        ("NOTICE", 2, None, "formal_notice"),
    ):
        batch.recorded[name] = noon + timedelta(hours=hours)
        events.append(f.Event(name, kind, date(2026, 1, 15), item))
    since = batch._since_import("F", events)
    assert since == (("P-1", "OF-1"), ("P-2", "AT"), ("P-2", "BETWEEN"))
    assert batch._since_import("ANOTHER", events) == ()


def test_nothing_is_read_on_a_table_that_may_be_a_later_fact_s_own() -> None:
    """The table of 2026-01-15's agreement imported before that fact was recorded, #39 unpaid on
    2025-09-15: no table read here says what was. An acceleration before the fact is not read, the
    note naming the first rescheduling after it, never « aucune échéance n'était impayée »."""
    first, second = date(2025, 10, 20), date(2026, 1, 15)
    facts = _again(first, second, since=[1])
    for received, on, since in (
        (date(2025, 9, 15), date(2025, 9, 30), "2025-10-20"),
        (date(2025, 9, 15), first, "2026-01-15"),
        (date(2025, 11, 25), date(2026, 1, 14), "2026-01-15"),
    ):
        result = _run(replace(facts, events=(*facts.events, *loan_events(received, on, days=8))))
        assert _notes(result) == [("acceleration_before_table", on, since)]
        assert _statuses(result) == [("schedule_replaced", second, "rescheduling")]
        assert result.totals()["total"] == 1_956_047
    # the contract's own table, rebuilt from its terms, is no fact's: read until it was replaced
    rebuilt = sc.from_terms("P-1", {**TERMS, "first_due_date": "2026-02-20"})
    assert isinstance(rebuilt, list)
    own = replace(facts, schedule=tuple(rebuilt), events=(facts.events[1],), since_import=())
    notified = loan_events(date(2025, 11, 25), date(2026, 1, 14), days=8)
    opened = (f.Delta("P-1", "principal", date(2025, 8, 20), 5_000_000),)
    result = _run(replace(own, events=(*own.events, *notified), deltas=opened))
    assert [code for code, _day, _detail in _notes(result)] == ["acceleration_nothing_due"]
    assert _statuses(result) == [("schedule_replaced", second, "rescheduling")]
    # none recorded since: the second put the table in place
    facts = _again(first, second)
    result = _run(replace(facts, events=(*facts.events, *pro().events)))
    assert _notes(result) == [("acceleration_before_table", date(2025, 9, 30), "2026-01-15")]
    # our servicing ended by the second, nothing is said of it; a notice received before both is
    # said before the first of them, one received since the first before the second
    facts = replace(_again(first, second, since=[1]), servicing_end=second)
    for received, since in (
        (date(2025, 9, 15), "2025-10-20"),
        (first, "2025-10-20"),
        (date(2025, 11, 25), "2026-01-15"),
    ):
        notified = loan_events(received, date(2026, 1, 20), days=8)
        result = _run(replace(facts, events=(*facts.events, *notified)))
        why = f"notice_before_table:{received.isoformat()}:{since}"
        assert _statuses(result) == [("acceleration_not_justified", date(2026, 1, 20), why)]


def test_only_the_contract_s_terms_mark_a_table_rebuilt() -> None:
    """Every line of it; the French rebuild alone gives the lines an import records. A table is one
    or the other, whole."""
    rebuilt = sc.from_terms("P-1", TERMS)
    assert isinstance(rebuilt, list)
    assert {x.rebuilt for x in rebuilt} == {True}
    assert {x.rebuilt for x in pro().schedule} == {False}
    with pytest.raises(ValueError, match="both rebuilt and imported: P-1"):
        _run(replace(pro(), schedule=(rebuilt[0], *pro().schedule[1:])))


# -- a notice received before the table was put in place ------------------------------------------


def _imported(events: Sequence[f.Event]) -> f.Facts:
    return replace(pro(events=(*events, _resched(date(2025, 10, 20)))), schedule=NEW)


def _notes(r: Replay) -> list[tuple[str, date | None, str]]:
    return [(n.code, n.date, n.detail) for n in r.notes if n.code.startswith("acceleration")]


def test_an_acceleration_dated_before_the_table_is_not_read_on_it() -> None:
    """new:notice-before-a-rescheduling-read-on-its-table-said-nothing-due. #39 was unpaid on
    2025-09-15; read on the table of 2025-10-20, « aucune échéance n'était impayée » was said. The
    acceleration is not counted, a note naming the rescheduling: neither « rien n'était dû » nor
    « réglé ». It ended the table before, not this one: 68,46 € due on 2025-11-20."""
    result = _run(_imported(pro().events), date(2025, 12, 31))
    said = ("acceleration_before_table", date(2025, 9, 30), "2025-10-20")
    assert (_statuses(result), _notes(result)) == ([], [said])
    assert result.totals()["total"] == 1_956_047 + 6_846
    # the seller's own, or one resting on no notice, too
    for acceleration in (
        f.Event("T", "acceleration", date(2025, 7, 1), source="tape"),
        f.Event("DT", "acceleration", date(2025, 10, 19)),
    ):
        result = _run(_imported((acceleration,)))
        assert _notes(result) == [("acceleration_before_table", acceleration.date, "2025-10-20")]
        assert (_statuses(result), result.totals()["total"]) == ([], 1_956_047 + 6_846)
    # rescheduled twice, the table is the last one's
    earlier = replace(_resched(date(2025, 9, 1)), id="R0")
    assert _notes(_run(_imported((*pro().events, earlier)), date(2025, 12, 31))) == [said]


@pytest.mark.parametrize(("on", "interest"), [(date(2025, 10, 20), 0), (date(2025, 11, 25), 1)])
def test_a_notice_received_before_the_table_is_not_read_on_it(on: date, interest: int) -> None:
    """The acceleration that rests on it, dated since, is not counted, the cause naming the
    rescheduling; it ends the schedule's interest, as every one not justified does (claims less)."""
    result = _run(_imported(loan_events(date(2025, 9, 15), on, days=8)))
    why = "notice_before_table:2025-09-15:2025-10-20"
    assert _statuses(result) == [("acceleration_not_justified", on, why)]
    assert (_notes(result), len(result.schedule_interest)) == ([], interest)


def test_the_first_of_the_notices_not_read_is_named() -> None:
    """An acceleration of 2026-01-05 on a notice received since, left without effect; two others,
    received before the table, whose delays ran past its own: the one whose delay ended first."""
    notice, acceleration = loan_events(date(2025, 12, 8), date(2026, 1, 5), days=8)
    others = (
        replace(loan_events(date(2025, 10, day), date(2026, 1, 5), days=days)[0], id=f"MED-{day}")
        for day, days in ((6, 75), (7, 77))
    )
    result = _run(_imported((*others, notice, acceleration)), date(2026, 1, 31))
    assert _statuses(result) == [
        (
            "acceleration_undetermined",
            date(2026, 1, 5),
            "notice_before_table:2025-10-06:2025-10-20,other_notice:2025-10-06:2025-12-22",
        )
    ]


def test_a_notice_complied_with_is_read_after_one_not_read() -> None:
    """Beside the notice of 2026-01-10, one received before the table, its delay to 2026-02-01, then
    one of 2025-12-01, to 2026-02-10: 9 068,46 € of 2026-02-05 complied with that one, whatever
    became of the first. The acceleration of 2026-03-01 is not counted."""
    accelerated, paid = date(2026, 3, 1), f.CashEvent("VIR", date(2026, 2, 5), 906_846)
    others = (
        replace(loan_events(day, accelerated, days=days)[0], id=name)
        for name, day, days in (
            ("MED-1", date(2025, 10, 6), 118),
            ("MED-2", date(2025, 12, 1), 71),
        )
    )
    own = loan_events(date(2026, 1, 10), accelerated, days=8)
    result = _run(replace(_imported((*others, *own)), cash=(paid,)))
    assert _statuses(result) == []
    assert ("other_notice_regularised", date(2026, 2, 10), "2025-12-01:2026-01-10") in {
        (n.code, n.date, n.detail) for n in result.notes
    }
    assert result.charges == ()


@pytest.mark.parametrize(("received", "read"), [(19, False), (20, False), (21, True)])
def test_a_notice_of_the_rescheduling_s_own_day_is_not_read(received: int, *, read: bool) -> None:
    """Which came first that day nothing recorded says; received the day after, it is the table's,
    of which nothing was due yet."""
    notice = date(2025, 10, received)
    result = _run(_imported(loan_events(notice, date(2025, 11, 10), days=8)))
    codes = {s.reason for s in result.statuses} | {n.code for n in result.notes}
    assert ("acceleration_nothing_due" in codes) is read
    assert ("acceleration_not_justified" in codes) is not read


def test_a_later_acceleration_on_the_table_s_own_notice_counts() -> None:
    """One notified on the new table, 9 068,46 € due on 2025-11-20 unpaid: it counts, beside the one
    before the rescheduling, said; 5 % of 19 628,93 €, and 19 560,47 € at 7,2 % for the 30 days from
    2026-01-06: 115,7551 €."""
    notice, acceleration = loan_events(date(2025, 12, 8), date(2026, 1, 5), days=8)
    again = (
        replace(notice, id="MED-2"),
        replace(acceleration, id="DT-2", details={"notice_event_id": "MED-2"}),
    )
    result = _run(_imported((*pro().events, *again)), date(2026, 2, 5))
    assert _statuses(result) == []
    assert [c.amount_minor for c in result.charges] == [98_145]
    assert [x.amount_minor for x in result.lines] == [11_576]
    assert _notes(result) == [("acceleration_before_table", date(2025, 9, 30), "2025-10-20")]
    # the seller's own is not said superseded by it as well
    taped = f.Event("T", "acceleration", date(2025, 7, 1), source="tape")
    result = _run(_imported((taped, *again)), date(2026, 2, 5))
    assert [(n.code, n.date) for n in result.notes if "acceleration" in n.code] == [
        ("acceleration_before_table", date(2025, 7, 1))
    ]


def test_a_table_put_in_place_before_our_start_is_read_from_then() -> None:
    """A rescheduling of 2022-07-01, the table recorded first due on 2022-07-10: a notice received
    since is read on it."""
    result = _run(pro(events=(*pro().events, _resched(date(2022, 7, 1)))))
    assert _statuses(result) == []
    assert [c.amount_minor for c in result.charges] == [98_145]
    assert _starts(result) == [date(2025, 9, 10)]


# -- the prescription's start (OQ-121) -------------------------------------------------------------


def test_the_prescription_is_not_dated_from_a_table_not_in_force() -> None:
    """The first unpaid instalment is #39, 2025-09-10; the acceleration, 2025-09-30, never stands in
    its place. Replaced on or before #39, or put in place since our start: no date; replaced after
    #39, it was read."""
    accelerated = pro().events
    for day, starts in ((1, []), (9, []), (10, []), (11, [date(2025, 9, 10)])):
        result = _run(pro(events=(*accelerated, _resched(date(2025, 9, day)))))
        assert _starts(result) == starts, day
    assert _starts(_run(_imported(accelerated))) == []
    # nor from the instalments of the new one alone: those before it are not recorded
    assert _starts(_run(_imported(()))) == []
    # put in place by our start, the new table is read: its first instalment, unpaid
    for on, starts in ((20, [date(2025, 11, 20)]), (21, [])):
        facts = replace(pro(events=(_resched(date(2025, 8, on)),)), schedule=NEW)
        assert _starts(_run(facts)) == starts, on
    # accelerated before the table was replaced, #39 paid: the acceleration starts it
    paid = f.CashEvent("VIR", date(2025, 9, 10), 92_535)
    result = _run(pro(events=(*accelerated, _resched(date(2025, 10, 20))), cash=(paid,)))
    assert _starts(result) == [date(2025, 9, 30)]
    # after it: an instalment of the new table may have fallen unpaid in between
    result = _run(pro(events=(*accelerated, _resched(date(2025, 9, 20))), cash=(paid,)))
    assert _starts(result) == []
    # replaced before any was unpaid, no acceleration: none is dated
    result = _run(pro(events=(_resched(date(2025, 10, 20)),), cash=(paid,)), date(2025, 10, 5))
    assert _starts(result) == []
    # #38, due on 2025-08-10, unpaid by our opening, 20 414,37 €: read on the table until it was
    # replaced, imported or rebuilt; from then on, whatever our opening shows, no date
    rebuilt = sc.from_terms("P-1", TERMS)
    assert isinstance(rebuilt, list)
    owing = replace(pro(), deltas=(f.Delta("P-1", "principal", date(2025, 8, 20), 2_041_437),))
    assert _starts(_run(owing)) == [date(2025, 8, 10)]
    for table in (pro().schedule, tuple(rebuilt)):
        for day, starts in ((1, []), (10, []), (11, [date(2025, 8, 10)])):
            facts = replace(owing, schedule=table)
            replaced = replace(facts, events=(*accelerated, _resched(date(2025, 8, day))))
            assert _starts(_run(replaced)) == starts, day
    # one dated before it was replaced starts it: nothing was unpaid earlier
    before = f.Event("DT", "acceleration", date(2025, 8, 5))
    replaced = replace(owing, events=(before, _resched(date(2025, 8, 10))))
    assert _starts(_run(replaced)) == [date(2025, 8, 5)]
    # put in place before our start, or since by a rescheduling recorded after its import
    twice = replace(_again(date(2025, 8, 1), date(2025, 10, 20), table=NEW), since_import=())
    for since, starts in (((), []), ((("P-1", "R1"),), [])):
        facts = replace(twice, events=(*twice.events, *accelerated), since_import=since)
        assert _starts(_run(facts)) == starts


#: The loan without an acceleration.
BARE = pro(events=())


def _opened(facts: f.Facts, **owed: int) -> f.Facts:
    """The file, our opening owing these sums; 19 560,47 € of capital unless
    given, all that #38 of 2025-08-10, the last due by our start, leaves."""
    sums = {"principal": 1_956_047, **owed}
    deltas = tuple(f.Delta("P-1", c, date(2025, 8, 20), x) for c, x in sums.items() if x)
    return replace(facts, deltas=deltas)


def _transfer(day: date, amount: int = 92_535, **over: object) -> f.CashEvent:
    """A bank payment credited that day: an instalment of 925,35 € unless given."""
    paid = f.CashEvent(f"VIR-{day}", day, amount, booking=day)
    return replace(paid, **over)  # type: ignore[arg-type]


#: #39 to #45, each paid whole on its day.
ON_TIME = tuple(
    _transfer(x.due_date, x.capital_minor + x.interest_minor) for x in pro().schedule[38:45]
)


@pytest.mark.parametrize(
    ("owed", "start"),
    [
        ({"accrued_interest": 7_145}, date(2025, 8, 10)),  # #38's interest, the seller's figure
        ({"contractual_interest": 7_145}, date(2025, 8, 10)),
        ({"contractual_interest": 7_100, "accrued_interest": 46}, date(2025, 7, 10)),
        ({"accrued_interest": 7_146}, date(2025, 7, 10)),  # one cent more is of #37's 74,43 €
        ({"accrued_interest": 7_145 + 7_443 + 1}, date(2025, 6, 10)),
        # a credit on one interest pays none of the other
        ({"contractual_interest": -100, "accrued_interest": 7_146}, date(2025, 7, 10)),
        # #38 short of capital, by one cent; #37 too: whichever of the two is first
        ({"principal": 1_956_048}, date(2025, 8, 10)),
        ({"principal": 1_956_048, "accrued_interest": 14_588}, date(2025, 7, 10)),
        ({"principal": 2_041_438, "accrued_interest": 1}, date(2025, 7, 10)),
    ],
)
def test_the_prescription_starts_at_the_first_instalment_our_opening_shows_unpaid(
    owed: dict[str, int], start: date
) -> None:
    """Fix round 5, new:prescription-start-ignores-interest-unpaid-at-our-opening: #38's interest
    owed and no capital due gave #39 (2025-09-10), due after our start, on 8a3d0ae."""
    assert _starts(_run(_opened(BARE, **owed))) == [start]


def test_the_first_unpaid_instalment_stays_so_while_the_loan_owes_anything_due() -> None:
    """The earlier start (claims less): #38's interest never caught up with, whatever is paid since
    on its day. Read on the oldest instalment left unpaid, the payments paying the oldest first
    (Cass. 1re civ. 17 mars 1993, OQ-108; M3b-4's reading), it would be the last one due. Paid
    whole, it is none."""
    facts = _opened(BARE, accrued_interest=7_145)
    assert _starts(_run(replace(facts, cash=ON_TIME))) == [date(2025, 8, 10)]
    paid = _transfer(date(2025, 9, 1), 7_145)
    assert _starts(_run(replace(facts, cash=(paid, *ON_TIME)))) == []


def test_a_table_ended_before_our_start_is_read_to_its_last_instalments() -> None:
    """The capital repaid, interest owed: our start gave the prescription on 8a3d0ae (2025-08-20 to
    2030-08-20). 68,46 € are the last instalment's, one cent more the one before's too."""
    table = _table((date(2021, 7, 20), 85_689, 7_000), (date(2021, 8, 20), 1_870_358, 6_846))
    ended = replace(pro(events=()), schedule=table)
    for interest, start, end in (
        (6_846, date(2021, 8, 20), date(2026, 8, 20)),
        (6_847, date(2021, 7, 20), date(2026, 7, 20)),
    ):
        result = _run(_opened(ended, principal=0, contractual_interest=interest))
        assert [(x.start, x.date) for x in result.limitation] == [(start, end)]


def test_an_interest_no_instalment_carries_dates_no_prescription() -> None:
    """Late interest owed at our opening, every instalment since paid on its day: 2025-09-10 on
    8a3d0ae, an instalment that was paid. The opening does not say which one it comes from, maybe
    an older one than any it shows unpaid: no date (OQ-121, founder question 37), nor the
    acceleration's, until it is paid — unless it can be no older than the contract's first."""
    beyond = sum(x.interest_minor for x in pro().schedule[:38]) + 1
    owing: dict[str, int]
    for owing in (
        {"late_interest": 1_200},
        {"legal_interest": 1},
        {"legal_interest": 1, "accrued_interest": 1},
        {"late_interest": 1_200, "accrued_interest": 7_145},
        {"late_interest": 1_200, "principal": 2_041_437},
        {"accrued_interest": beyond},
    ):
        for facts in (_opened(BARE, **owing), _opened(pro(), **owing)):
            assert _starts(_run(facts)) == [], owing
            assert _starts(_run(replace(facts, cash=ON_TIME))) == [], owing
    # paid with #39, on its day: #40 is the first unpaid
    paid = _transfer(date(2025, 9, 10), 92_535 + 1_200)
    assert _starts(_run(replace(_opened(BARE, late_interest=1_200), cash=(paid,)))) == [
        date(2025, 10, 10)
    ]
    # the contract's first instalment short of capital, or the only one due by our start
    young = _table((date(2025, 7, 20), 85_689, 7_000), (date(2025, 8, 20), 1_870_358, 6_846))
    first = replace(pro(events=()), schedule=young)
    for principal, starts in ((1_956_047, [date(2025, 7, 20)]), (1_870_358, [])):
        assert _starts(_run(_opened(first, principal=principal, late_interest=1_200))) == starts
    alone = _table((date(2025, 8, 10), 85_689, 7_000), (date(2025, 9, 10), 1_870_358, 6_846))
    only = _opened(replace(first, schedule=alone), principal=1_870_358, late_interest=1_200)
    assert _starts(_run(only)) == [date(2025, 8, 10)]
    accelerated = replace(only, events=(f.Event("DT", "acceleration", date(2025, 8, 12)),))
    assert _starts(_run(accelerated)) == [date(2025, 8, 10)]
    # a table a rescheduling put in place before our start: maybe the one before's, whichever
    put = _resched(date(2025, 7, 1))
    for facts in (only, _opened(first, late_interest=1_200)):
        assert _starts(_run(replace(facts, events=(put,)))) == []


def test_a_capital_owed_beyond_a_rescheduling_s_table_may_be_the_one_before_s() -> None:
    """Fix round 6, new:first-unpaid-instalment-still-dated-too-late-in-three-cases: 19 560,47 € is
    all the table of 2025-07-01 carries, unpaid from its first instalment. One cent more may be owed
    from the table before, whose instalments are not recorded: no date (2025-07-20 on bd60f5b). Of
    the contract's own table, nothing is older than its first."""
    young = _table((date(2025, 7, 20), 85_689, 7_000), (date(2025, 8, 20), 1_870_358, 6_846))
    contract = replace(pro(events=()), schedule=young)
    put = replace(contract, events=(_resched(date(2025, 7, 1)),))
    for beyond, starts in ((0, [date(2025, 7, 20)]), (1, []), (50_000, [])):
        owing = {"principal": 1_956_047 + beyond}
        assert _starts(_run(_opened(put, **owing))) == starts, beyond
        assert _starts(_run(_opened(contract, **owing))) == [date(2025, 7, 20)], beyond


def test_an_interest_owed_before_any_instalment_is_due_is_none_s() -> None:
    """A table due first after our start: nothing of the contract's was unpaid before its first
    instalment, so an interest the opening declares dates nothing; of a table a rescheduling put in
    place, it may be the one before's."""
    later = _table((date(2025, 9, 20), 85_689, 7_000), (date(2025, 10, 20), 1_870_358, 6_846))
    facts = _opened(replace(pro(events=()), schedule=later), accrued_interest=5_000)
    assert _starts(_run(facts)) == [date(2025, 9, 20)]
    assert _starts(_run(facts, date(2025, 9, 15))) == []
    # the first instalment paid whole on its day too: the interest is still owed
    paid = _transfer(date(2025, 9, 20), 85_689 + 7_000)
    for cash in ((), (paid,)):
        put = replace(facts, events=(_resched(date(2025, 7, 1)),), cash=cash)
        assert _starts(_run(put, date(2025, 10, 5))) == []


def test_our_opening_is_read_at_the_day_the_reading_ends_before_our_start() -> None:
    """Accelerated, or its table replaced, between #37 and #38: #38 was no instalment of it, and the
    interest owed is of those due before. A payment made since then had not paid them."""
    for end in (f.Event("DT", "acceleration", date(2025, 8, 5)), _resched(date(2025, 8, 5))):
        ended = pro(events=(end,))
        for owed, start in (
            ({"principal": 2_126_529, "accrued_interest": 7_443}, date(2025, 7, 10)),
            ({"principal": 2_126_529, "accrued_interest": 7_444}, date(2025, 6, 10)),
        ):
            assert _starts(_run(_opened(ended, **owed))) == [start], (end.kind, owed)
        since = f.CashEvent("CHQ", date(2025, 8, 6), 92_535)
        before = replace(since, date=date(2025, 8, 4))
        facts = _opened(ended, principal=2_126_529)
        assert _starts(_run(replace(facts, cash=(since,)))) == [date(2025, 7, 10)], end.kind
        paid = [date(2025, 8, 5)] if end.kind == "acceleration" else []
        assert _starts(_run(replace(facts, cash=(before,)))) == paid, end.kind
        # #37 paid, 1,00 € of capital ahead of its schedule and 1,00 € of interest behind
        even = _opened(ended, principal=2_041_437 - 100, accrued_interest=100)
        assert _starts(_run(even)) == paid, end.kind
    # accelerated the day after #38 fell due, unpaid; #37 too, the interest owed being of the two
    ended = pro(events=(f.Event("DT", "acceleration", date(2025, 8, 11)),))
    assert _starts(_run(_opened(ended, principal=2_041_437))) == [date(2025, 8, 10)]
    both = _opened(ended, principal=2_126_529, accrued_interest=7_145 + 7_443)
    assert _starts(_run(both)) == [date(2025, 7, 10)]
    # accelerated before #37, its table replaced after it: 77,41 € are #36's 77,40 € and #35's
    twice = (f.Event("DT", "acceleration", date(2025, 7, 5)), _resched(date(2025, 8, 5)))
    facts = _opened(pro(events=twice), principal=2_126_529, accrued_interest=7_741)
    assert _starts(_run(facts)) == [date(2025, 5, 10)]


def test_a_capital_paid_ahead_makes_up_for_an_interest_owed() -> None:
    """All in, the debtor owes nothing due: no instalment is unpaid, until one cent more is. A
    credit on one interest makes up for no other."""
    ahead = {"principal": 1_956_047 - 100}
    for interest, starts in ((100, []), (101, [date(2025, 8, 10)])):
        facts = _opened(BARE, **ahead, accrued_interest=interest)
        assert _starts(_run(facts, date(2025, 9, 1))) == starts
    facts = _opened(BARE, contractual_interest=-100, accrued_interest=100)
    assert _starts(_run(facts, date(2025, 9, 1))) == [date(2025, 8, 10)]


def test_an_instalment_is_paid_from_the_day_its_payment_was_credited_and_not_returned() -> None:
    """An earlier start claims less (OQ-121). A payment the bank took back never paid: #39 of
    2025-09-10, not #40 as on 8a3d0ae, nor the acceleration that came before the return; one not
    returned yet on the day calculated has. One the figures count from its value date, inside the
    delay, had not been credited by the acceleration."""
    taken = _transfer(date(2025, 9, 10), returned_on=date(2025, 11, 6))
    for facts, through, start in (
        (pro(events=()), THROUGH, date(2025, 9, 10)),
        (pro(), THROUGH, date(2025, 9, 10)),
        (pro(events=()), date(2025, 11, 6), date(2025, 9, 10)),
        (pro(events=()), date(2025, 11, 5), date(2025, 10, 10)),
        # booked on our start, #38 of 2025-08-10 owed by our opening
        (_opened(BARE, principal=2_041_437), THROUGH, date(2025, 8, 10)),
    ):
        cash = replace(taken, date=max(facts.servicing_start, date(2025, 8, 20)))
        cash = cash if facts.deltas[0].amount_minor == 2_041_437 else taken
        assert _starts(_run(replace(facts, cash=(cash,)), through)) == [start], through
    # paid again the very day the bank took it back: #39 is paid, #40 the first unpaid
    back = replace(taken, returned_on=date(2025, 9, 20))
    again = _transfer(date(2025, 9, 20))
    assert _starts(_run(pro(events=(), cash=(back, again)))) == [date(2025, 10, 10)]
    # counted on 2025-09-29, credited on 2025-09-29 or 2025-10-01; accelerated on 2025-09-30
    for booked, start in (
        (29, date(2025, 9, 30)),
        (30, date(2025, 9, 10)),
        (31, date(2025, 9, 10)),
    ):
        day = date(2025, 9, 1) + timedelta(days=booked - 1)
        valued = _transfer(date(2025, 9, 29), booking=day, value=date(2025, 9, 29))
        assert _starts(_run(pro(cash=(valued,)))) == [start], day
    # credited two days after #39 fell due: paid then, so #40 is the first unpaid
    late = _transfer(date(2025, 9, 10), booking=date(2025, 9, 12), value=date(2025, 9, 10))
    assert _starts(_run(pro(events=(), cash=(late,)))) == [date(2025, 10, 10)]
    assert _starts(_run(pro(events=(), cash=(late,)), date(2025, 9, 11))) == [date(2025, 9, 10)]
    assert _starts(_run(pro(events=(), cash=(late,)), date(2025, 9, 12))) == []


def test_an_instalment_paid_late_is_not_the_first_unpaid() -> None:
    """new:first-incident-regularised-unpinned, « unregularised »: #39 paid ten days late, #40 not
    paid."""
    direct = f.CashEvent("DIR", date(2025, 9, 20), 92_535, kind="direct_payment")
    for paid in (_transfer(date(2025, 9, 20)), direct):  # one to the client has no booking date
        assert _starts(_run(pro(events=(), cash=(paid,)))) == [date(2025, 10, 10)]


def _booked(facts: f.Facts, day: date, **sums: int) -> f.Facts:
    """The file, a correction of that day adding these sums to the loan."""
    more = tuple(f.Delta("P-1", c, day, x, "adjustment") for c, x in sums.items())
    return replace(facts, deltas=(*facts.deltas, *more))


@pytest.mark.parametrize(
    ("sums", "day", "paid", "unpaid"),
    [
        # #40 of 2025-10-10 carries 65,46 € of interest, #39 of 2025-09-10 68,46 €
        ({"accrued_interest": 6_546}, date(2025, 10, 20), date(2025, 10, 10), date(2025, 8, 10)),
        ({"accrued_interest": 6_547}, date(2025, 10, 20), date(2025, 9, 10), date(2025, 8, 10)),
        ({"accrued_interest": 7_145}, date(2025, 10, 20), date(2025, 9, 10), date(2025, 8, 10)),
        # 2 000,00 € of capital: 859,89 € are #40's, 856,89 € #39's, the rest #38's; unpaid too, #39
        # and #40 leave them to #38 (853,90 €), #37 (850,92 €) and #36
        ({"principal": 200_000}, date(2025, 10, 20), date(2025, 8, 10), date(2025, 6, 10)),
        ({"principal": 200_000}, date(2025, 9, 1), date(2025, 6, 10), date(2025, 6, 10)),
        ({"principal": 1}, date(2025, 10, 20), date(2025, 10, 10), date(2025, 8, 10)),
        ({"principal": -1}, date(2025, 10, 20), None, date(2025, 9, 10)),
        ({"late_interest": 1_200}, date(2025, 10, 20), None, None),
        ({"late_interest": 1_200}, date(2025, 9, 1), None, None),
        ({"legal_interest": 1, "principal": 1}, date(2025, 10, 20), None, None),
        # a credit on one interest makes up for none of the other
        ({"late_interest": 1_200, "legal_interest": -1_200}, date(2025, 10, 20), None, None),
    ],
)
def test_a_sum_booked_since_our_start_is_read_as_our_opening_would_show_it(
    sums: dict[str, int], day: date, paid: date | None, unpaid: date | None
) -> None:
    """Fix round 6, new:first-unpaid-instalment-still-dated-too-late-in-three-cases: a correction
    of the capital or of the interest owed, #39 and #40 paid on their day or unpaid by then, was
    given to the last instalment due whatever it is worth, or read of none when one was unpaid
    already (2025-10-10 and 2025-09-10 on bd60f5b)."""
    for cash, start in ((ON_TIME, paid), ((), unpaid)):
        facts = _booked(replace(BARE, cash=cash), day, **sums)
        assert _starts(_run(facts, date(2025, 11, 5))) == ([start] if start else [])
    # the day after our start, it is what our opening would have shown
    since = _booked(BARE, date(2025, 8, 21), **sums)
    opened = _opened(BARE, **{**sums, "principal": 1_956_047 + sums.get("principal", 0)})
    assert _starts(_run(since)) == _starts(_run(opened))
    # not booked yet the day before
    facts, eve = _booked(BARE, day, **sums), day - timedelta(days=1)
    assert _starts(_run(facts, eve)) == _starts(_run(BARE, eve))


def test_a_sum_booked_since_our_start_never_dates_the_first_unpaid_instalment_later() -> None:
    """What was unpaid before the correction stays so: #38's interest, whatever the payments since
    left of it; an interest our opening owes that no instalment carries, no date."""
    for owed, starts in (
        ({"accrued_interest": 7_145}, [date(2025, 8, 10)]),
        ({"legal_interest": 7_145}, []),
    ):
        facts = replace(_opened(BARE, **owed), cash=ON_TIME)
        assert _starts(_run(_booked(facts, date(2025, 10, 20), principal=1))) == starts, owed


def test_a_sum_booked_once_nothing_is_read_any_more_is_read_on_the_last_day_read() -> None:
    """A correction booked from the acceleration on, or once the file is hors calcul, our servicing
    ended or the table replaced: as our opening would show it on the day before. Left unread, the
    acceleration started the prescription, maybe later than the instalment it is of."""
    accelerated = f.Event("DT", "acceleration", date(2025, 9, 30))
    paid = pro(events=(accelerated,), cash=ON_TIME[:1])
    later = f.Event("DT", "acceleration", date(2025, 10, 5))
    judged = replace(paid, events=(later, f.Event("J", "judgment", date(2025, 9, 11))))
    ended = replace(paid, events=(later,), servicing_end=date(2025, 9, 11))
    replaced = replace(paid, events=(later, _resched(date(2025, 9, 11))))
    for facts, end, unread in (
        (paid, date(2025, 9, 30), [date(2025, 9, 30)]),
        (judged, date(2025, 9, 11), [date(2025, 10, 5)]),
        (ended, date(2025, 9, 11), [date(2025, 10, 5)]),
        (replaced, date(2025, 9, 11), []),
    ):
        assert _starts(_run(facts)) == unread
        for sums, starts in (
            # 2 000,00 € of capital: 856,89 € are #39's, 853,90 € #38's, the rest #37's
            ({"principal": 200_000}, [date(2025, 7, 10)]),
            ({"accrued_interest": 6_846}, [date(2025, 9, 10)]),
            ({"accrued_interest": 6_847}, [date(2025, 8, 10)]),
            ({"late_interest": 1_200}, []),
            ({"procedure_cost": 5_000}, unread),
        ):
            booked = _booked(facts, date(2025, 10, 1), **sums)
            assert _starts(_run(booked)) == starts, sums
            if starts is not unread or facts is paid:  # the very day it is booked
                assert _starts(_run(booked, date(2025, 10, 1))) == starts, sums
            assert _starts(_run(booked, date(2025, 9, 30))) == (
                [date(2025, 9, 30)] if facts is paid else []
            )
        # on that very day, or in two sums; booked, then taken back by a reversal
        assert _starts(_run(_booked(facts, end, principal=200_000))) == [date(2025, 7, 10)]
        half = _booked(facts, date(2025, 10, 1), principal=100_000)
        assert _starts(_run(half)) == [date(2025, 8, 10)]
        assert _starts(_run(_booked(half, date(2025, 10, 2), principal=100_000))) == [
            date(2025, 7, 10)
        ]
        assert _starts(_run(_booked(half, date(2025, 10, 2), principal=-100_000))) == unread
    # a credit booked since makes no instalment paid by then: #39, the earlier start
    owing = _booked(
        replace(paid, cash=()), date(2025, 10, 1), principal=-85_689, contractual_interest=-6_846
    )
    assert _starts(_run(owing)) == [date(2025, 9, 10)]
    # accelerated before our start, #37 paid
    before = pro(events=(f.Event("DT", "acceleration", date(2025, 8, 5)),))
    before = _opened(before, principal=2_041_437)
    assert _starts(_run(before)) == [date(2025, 8, 5)]
    for sums in ({"principal": 1}, {"accrued_interest": 7_443}, {"principal": 85_092 + 1}):
        booked = _booked(before, date(2025, 10, 20), **sums)
        opened = {**sums, "principal": 2_041_437 + sums.get("principal", 0)}
        [start] = _starts(_run(booked))
        assert start < date(2025, 8, 5)
        assert [start] == _starts(_run(_opened(before, **opened))), sums


def test_nothing_booked_since_our_start_is_older_than_the_contract_s_first_instalment() -> None:
    """The contract's first instalment, unpaid by our opening, then paid, the second one unpaid: the
    start stays, whatever interest is booked. Of a table a rescheduling put in place, the interest
    may be the one before's: no date. The second alone unpaid, a cent of capital is of the first."""
    young = _table((date(2025, 7, 20), 85_689, 7_000), (date(2025, 8, 20), 1_870_358, 6_846))
    facts = _opened(replace(BARE, schedule=young, cash=(_transfer(date(2025, 9, 1)),)))
    facts = _booked(facts, date(2025, 10, 20), legal_interest=1)
    assert _starts(_run(facts)) == [date(2025, 7, 20)]
    assert _starts(_run(replace(facts, events=(_resched(date(2025, 7, 1)),)))) == []
    second = replace(_opened(replace(BARE, schedule=young), principal=1_870_358), cash=())
    assert _starts(_run(second)) == [date(2025, 8, 20)]
    second = _booked(second, date(2025, 10, 20), principal=1)
    assert _starts(_run(second)) == [date(2025, 7, 20)]


def test_a_legal_interest_the_file_computes_is_an_instalment_s_read_unpaid() -> None:
    """From a notice, a contract without a late rate: the legal interest runs on an instalment our
    records read unpaid, so a correction of one cent of capital is dated as without it, on the
    instalment before the unpaid ones. The same after our opening's own legal interest was paid with
    #39, ten days late, #40 being unpaid."""
    terms = {k: v for k, v in BARE.contract_terms.items() if k != "late_margin_pp"}
    noticed = [notice(x, sent=x, id=f"N-{x}") for x in (date(2025, 9, 15), date(2025, 10, 12))]
    bare = replace(BARE, contract_terms=terms, events=tuple(noticed))
    late = _transfer(date(2025, 9, 20), 92_535 + 1_200 + 32)  # five days' legal interest, 0,32 €
    for facts, start in (
        (bare, date(2025, 8, 10)),
        (replace(_opened(bare, legal_interest=1_200), cash=(late,)), date(2025, 9, 10)),
    ):
        result = _run(_booked(facts, date(2025, 10, 20), principal=1), date(2025, 10, 20))
        assert result.balances["P-1", "legal_interest"] > 0
        assert _starts(result) == [start]


def test_the_first_unpaid_instalment_is_read_each_day_a_payment_or_a_credit_moves_it() -> None:
    """Fix round 6, new:mutant-survivors-of-the-first-unpaid-instalment."""
    # #38's interest alone, paid on 2025-09-01, taken back by the bank on 2025-09-20: never paid,
    # #39 and the next ones paid on their day or not
    taken = _transfer(date(2025, 9, 1), 7_145, returned_on=date(2025, 9, 20))
    for cash in ((taken,), (taken, *ON_TIME)):
        facts = replace(_opened(BARE, accrued_interest=7_145), cash=cash)
        assert _starts(_run(facts)) == [date(2025, 8, 10)]
    # #39 paid on its day, taken back on 2025-09-20 and allocated again that day: #40 is unpaid
    back = _transfer(date(2025, 9, 10), returned_on=date(2025, 9, 20))
    again = f.CashEvent("AGAIN", date(2025, 9, 20), 92_535, booking=date(2025, 9, 10), again=True)
    assert _starts(_run(replace(BARE, cash=(back, again)))) == [date(2025, 10, 10)]
    # #39 cleared by a credit note of 2025-09-20, of its capital and of its interest: #40
    credit = _booked(BARE, date(2025, 9, 20), principal=-85_689, contractual_interest=-6_846)
    assert _starts(_run(credit)) == [date(2025, 10, 10)]
    # judged on 2025-08-05, before #38 fell due: owed by our opening, it is not read
    judged = pro(events=(f.Event("J", "judgment", date(2025, 8, 5)),))
    assert _starts(_run(_opened(judged, principal=2_041_437))) == []
    # judged before #39 fell due, our servicing ended after it: not read from the first of the two
    judged = pro(events=(f.Event("J", "judgment", date(2025, 9, 5)),))
    assert _starts(_run(replace(judged, servicing_end=date(2025, 10, 15)))) == []


def test_a_loan_s_first_unpaid_instalment_reads_its_own_payments_alone() -> None:
    """Two loans, each paid its #39 on its day, the bank taking back P-2's payment: P-2's start, not
    P-1's, whose #40 is the first unpaid. A late interest P-2 owes, at our opening or booked since,
    dates nothing of P-2, and P-1's #39, unpaid, as it is."""
    facts = pro(events=())
    [loan] = facts.items
    two = replace(
        facts,
        items=(loan, replace(loan, id="P-2")),
        deltas=(*facts.deltas, replace(facts.deltas[0], item_id="P-2")),
        schedule=(*facts.schedule, *(replace(x, item_id="P-2") for x in facts.schedule)),
        cash=(
            replace(_transfer(date(2025, 9, 10)), id="V1", designation=("P-1",)),
            _transfer(date(2025, 9, 10), designation=("P-2",), returned_on=date(2025, 9, 20)),
        ),
    )
    starts = {x.item_id: x.start for x in _run(two).limitation}
    assert starts == {"P-1": date(2025, 10, 10), "P-2": date(2025, 9, 10)}
    for day in (date(2025, 8, 20), date(2025, 10, 20)):
        late = f.Delta("P-2", "late_interest", day, 1_200)
        result = _run(replace(two, deltas=(*two.deltas, late), cash=()))
        assert {x.item_id: x.start for x in result.limitation} == {"P-1": date(2025, 9, 10)}


def test_a_rule_that_starts_again_after_an_event_reads_what_falls_due_after_it() -> None:
    """None of the committed pack's does (the consumers' forclusion will): the first instalment of
    the table in force due from the event's day on, unpaid, where that table was in force by that
    day, what our opening owes read as without the event: #38 of 2025-08-10, or #37 of 2025-07-10
    too. One due on the event's own day may have fallen unpaid after it: the start is no later, nor
    the acceleration's when it was not read, our servicing ended by then (fix round 5,
    new:first-incident-regularised-unpinned; fix round 6,
    new:first-unpaid-instalment-still-dated-too-late-in-three-cases)."""
    [line] = PACK.content["limitation"]
    again = {**PACK.content, "limitation": [{**line, "restart_after": ["acknowledgement"]}]}
    pack = replace(PACK, content=again)
    owing, both = (_opened(BARE, principal=x) for x in (2_041_437, 2_126_529))
    accelerated = f.Event("DT", "acceleration", date(2025, 9, 30))
    ended = replace(pro(events=(accelerated,)), servicing_end=date(2025, 9, 5))
    on_start = _table((date(2025, 8, 20), 85_689, 6_846), (date(2025, 9, 20), 1_870_358, 6_000))
    # a table put in place on 2025-07-01, its first instalment unpaid until 2025-09-01; an interest
    # booked since, that no instalment carries, is none before the event's
    young = _table((date(2025, 7, 20), 85_689, 7_000), (date(2025, 8, 20), 1_870_358, 6_846))
    put = pro(events=(_resched(date(2025, 7, 1)),), cash=(_transfer(date(2025, 9, 1)),))
    put = _booked(replace(put, schedule=young), date(2025, 10, 20), legal_interest=1)
    early = _opened(BARE, accrued_interest=5_000)
    later = _table((date(2025, 9, 20), 85_689, 7_000), (date(2025, 10, 20), 1_870_358, 6_846))
    for facts, on, starts in (
        (_imported(()), date(2025, 10, 19), []),
        (_imported(()), date(2025, 10, 20), [date(2025, 11, 20)]),
        (_imported(()), date(2025, 11, 20), [date(2025, 11, 20)]),
        (_imported(()), date(2025, 11, 21), []),  # the next instalment is not due yet
        (owing, date(2025, 9, 15), [date(2025, 10, 10)]),
        (both, date(2025, 7, 1), [date(2025, 7, 10)]),
        (both, date(2025, 7, 10), [date(2025, 7, 10)]),
        (both, date(2025, 7, 11), [date(2025, 8, 10)]),
        (both, date(2025, 8, 12), [date(2025, 9, 10)]),
        # our servicing ended before #39 fell due
        (replace(both, servicing_end=date(2025, 9, 5)), date(2025, 7, 1), [date(2025, 7, 10)]),
        (replace(both, servicing_end=date(2025, 9, 5)), date(2025, 8, 12), []),
        (put, date(2025, 7, 1), [date(2025, 7, 20)]),
        # an interest owed before the first instalment falls due
        (replace(early, schedule=later), date(2025, 8, 1), [date(2025, 9, 20)]),
        (owing, date(2025, 7, 1), [date(2025, 8, 10)]),
        (_opened(BARE, late_interest=1_200), date(2025, 7, 1), []),
        (ended, date(2025, 9, 10), []),
        (ended, date(2025, 9, 11), [date(2025, 9, 30)]),
        (replace(pro(events=()), schedule=on_start), date(2025, 8, 1), [date(2025, 8, 20)]),
    ):
        events = (*facts.events, f.Event("K", "acknowledgement", on))
        result = replay(replace(facts, events=events), [pack], tables(), through=THROUGH)
        assert _starts(result) == starts, on
