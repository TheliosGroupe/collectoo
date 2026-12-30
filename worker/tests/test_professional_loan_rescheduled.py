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
    # nor on one due first that very day, which may be the one it put in place
    that_day = _table((date(2025, 10, 20), 900_000, 6_846), (date(2026, 6, 20), 1_056_047, 10_000))
    facts = pro(events=(*accelerated, _resched(date(2025, 10, 20))))
    assert _starts(_run(replace(facts, schedule=that_day))) == []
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
    # or the very day it was: none of the new table's falls due before the acceleration
    same = (f.Event("DT", "acceleration", date(2025, 10, 20)), _resched(date(2025, 10, 20)))
    assert _starts(_run(pro(events=same, cash=ON_TIME[:2]))) == [date(2025, 10, 20)]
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
    # the same of a table due first the very day it was replaced
    due_then = _table((date(2025, 8, 10), 85_689, 7_000), (date(2025, 9, 10), 1_870_358, 6_846))
    replaced = replace(pro(events=(before, _resched(date(2025, 8, 10)))), schedule=due_then)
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
        # M3b-4, both ways: #25 to #38 short of capital, 11 687,32 €, one month's interest owed: as
        # one sum with it, 11 758,77 €, thirteen instalments of 925,35 €, #26's (2024-08-10)
        ({"principal": 3_124_779, "accrued_interest": 7_145}, date(2024, 7, 10)),
        # a late or legal interest is no instalment's own: as one sum, on the last instalments
        ({"late_interest": 1_200}, date(2025, 8, 10)),
        ({"legal_interest": 1}, date(2025, 8, 10)),
        ({"late_interest": 92_535}, date(2025, 8, 10)),
        ({"late_interest": 92_535 - 7_145, "accrued_interest": 7_146}, date(2025, 7, 10)),
        ({"late_interest": 1_200, "accrued_interest": 7_146}, date(2025, 7, 10)),
        ({"late_interest": 1_200, "principal": 3_124_779}, date(2024, 7, 10)),
        ({"late_interest": 92_535 + 1}, date(2025, 7, 10)),
        ({"late_interest": 1_200, "legal_interest": -1_200}, date(2025, 8, 10)),
    ],
)
def test_the_prescription_starts_at_the_first_instalment_our_opening_shows_unpaid(
    owed: dict[str, int], start: date
) -> None:
    """Fix round 5, new:prescription-start-ignores-interest-unpaid-at-our-opening: #38's interest
    owed and no capital due gave #39 (2025-09-10), due after our start, on 8a3d0ae. Since M3b-4 the
    earlier of the two readings of the opening: by component, and as one sum (OQ-121)."""
    assert _starts(_run(_opened(BARE, **owed))) == [start]


def test_an_instalment_paid_since_our_start_is_no_longer_the_first_unpaid() -> None:
    """What is paid since pays the oldest instalments (OQ-108; CA Paris 26 oct. 2023, 21/17617, as
    the consumers' forclusion): #38's interest owed at our opening, never caught up with, each
    instalment since paid on its day, the last one due is the one left short. M3b-3 alone kept #38
    (2025-08-10) while the loan owed anything due, a start on an instalment paid since. Paid whole,
    it is none."""
    last = date(2026, 3, 10)
    for owed in ({"accrued_interest": 7_145}, {"late_interest": 7_145}):
        facts = _opened(BARE, **owed)
        assert _starts(_run(replace(facts, cash=ON_TIME))) == [last], owed
        assert _starts(_run(replace(facts, cash=ON_TIME[:1]))) == [date(2025, 9, 10)], owed
        paid = _transfer(date(2025, 9, 1), 7_145)
        assert _starts(_run(replace(facts, cash=(paid, *ON_TIME)))) == [], owed
    # #37 and #38 owed, 1 850,70 €: one paid, then both; the third pays #39
    facts = _opened(BARE, principal=2_126_529, accrued_interest=14_588)
    days = [date(2025, 9, 1), date(2025, 9, 2), date(2025, 9, 11)]
    dues = [date(2025, 7, 10), date(2025, 8, 10), date(2025, 9, 10), date(2025, 10, 10)]
    for n, start in enumerate(dues):
        cash = tuple(_transfer(day) for day in days[:n])
        assert _starts(_run(replace(facts, cash=cash))) == [start], n


def test_our_opening_is_read_before_any_payment_of_our_start_s_own_day() -> None:
    """#37 and #38 short of their capital, #36 of 10,00 €, #38 of its interest: by component, #36
    (2025-06-10). A payment booked on our start's day pays the interest first and is none of the
    opening's, the bank taking it back that day, the next or never."""
    start = date(2025, 8, 20)
    facts = _opened(BARE, principal=2_126_529 + 1_000, accrued_interest=7_145)
    for returned in (None, start, date(2025, 8, 21)):
        paid = _transfer(start, 900 if returned is None else 5_000, returned_on=returned)
        for cash in ((), (paid,)):
            result = _run(replace(facts, cash=cash), date(2025, 9, 1))
            assert _starts(result) == [date(2025, 6, 10)], returned
    # 50,00 € kept: #36 is paid, of #37's 850,92 € 40,00 € too
    paid = _transfer(start, 5_000)
    assert _starts(_run(replace(facts, cash=(paid,)), date(2025, 9, 1))) == [date(2025, 7, 10)]
    # one that pays the file's other loan says nothing of this one
    [loan] = facts.items
    two = replace(
        facts,
        items=(loan, replace(loan, id="P-2")),
        deltas=(*facts.deltas, *(replace(d, item_id="P-2") for d in facts.deltas)),
        schedule=(*facts.schedule, *(replace(x, item_id="P-2") for x in facts.schedule)),
        cash=(replace(paid, designation=("P-2",)),),
    )
    starts = {x.item_id: x.start for x in _run(two, date(2025, 9, 1)).limitation}
    assert starts == {"P-1": date(2025, 6, 10), "P-2": date(2025, 7, 10)}


def test_a_payment_pays_the_late_interest_our_opening_owes_before_what_ran_since() -> None:
    """12,00 € of late interest owed at our opening are #38's (2025-08-10). Paid from the day the
    payment was credited, never by one the bank took back, nor once a correction wrote them off: no
    instalment is unpaid then, whatever late interest ran since on the way."""
    facts = _opened(BARE, late_interest=1_200)
    before, start = date(2025, 9, 5), [date(2025, 8, 10)]
    assert _starts(_run(facts, before)) == start
    paid = _transfer(date(2025, 9, 1), 1_200)
    assert _starts(_run(replace(facts, cash=(paid,)), before)) == []
    later = replace(paid, booking=date(2025, 9, 6))
    assert _starts(_run(replace(facts, cash=(later,)), before)) == start
    back = replace(paid, returned_on=date(2025, 9, 3))
    assert _starts(_run(replace(facts, cash=(back,)), before)) == start
    again = _transfer(date(2025, 9, 4), 1_200)
    assert _starts(_run(replace(facts, cash=(back, again)), before)) == []
    off = f.Delta("P-1", "late_interest", date(2025, 9, 3), -1_200)
    written = replace(facts, deltas=(*facts.deltas, off))
    assert _starts(_run(written, before)) == []
    assert _starts(_run(written, date(2025, 9, 2))) == start


def test_a_sum_a_correction_adds_since_our_start_is_read_as_our_opening_s() -> None:
    """The day it is booked, never of the last instalment due whatever it is worth (COMPLIANCE
    OQ-121): beside what was unpaid by then, by component, or as one sum for a late interest."""
    day, on = date(2025, 8, 25), date(2025, 9, 5)
    capital, short = {"principal": 1_956_047}, {"principal": 2_041_437}
    owed: dict[str, int]
    for owed, component, extra, start in (
        (capital, "principal", 85_390, date(2025, 8, 10)),
        (capital, "principal", 85_391, date(2025, 7, 10)),
        (capital, "principal", 200_000, date(2025, 6, 10)),
        (capital, "contractual_interest", 7_145, date(2025, 8, 10)),
        (capital, "accrued_interest", 7_146, date(2025, 7, 10)),
        (capital, "late_interest", 1_200, date(2025, 8, 10)),
        (capital, "legal_interest", 92_536, date(2025, 7, 10)),
        # beside what our opening owes: #38's capital, or part of its interest
        (short, "accrued_interest", 7_146, date(2025, 7, 10)),
        (short, "principal", 1, date(2025, 7, 10)),
        ({**capital, "accrued_interest": 7_100}, "accrued_interest", 45, date(2025, 8, 10)),
        ({**capital, "accrued_interest": 7_100}, "accrued_interest", 46, date(2025, 7, 10)),
        ({**capital, "late_interest": 92_500}, "late_interest", 35, date(2025, 8, 10)),
        ({**capital, "late_interest": 92_500}, "late_interest", 36, date(2025, 7, 10)),
        # 1,00 € of capital paid ahead, or of interest credited, first
        ({"principal": 1_955_947}, "principal", 100, None),
        ({"principal": 1_955_947}, "principal", 85_490, date(2025, 8, 10)),
        ({"principal": 1_955_947}, "principal", 85_491, date(2025, 7, 10)),
        ({"principal": 1_955_947}, "accrued_interest", 100, None),
        ({"principal": 1_955_947}, "accrued_interest", 101, date(2025, 8, 10)),
        ({"principal": 1_955_947}, "accrued_interest", 7_145, date(2025, 8, 10)),
        ({"principal": 1_955_947}, "accrued_interest", 7_146, date(2025, 7, 10)),
        ({"principal": 1_955_947}, "accrued_interest", 14_588, date(2025, 7, 10)),
        ({**capital, "accrued_interest": -100}, "accrued_interest", 100, None),
        ({**capital, "accrued_interest": -100}, "accrued_interest", 7_245, date(2025, 8, 10)),
        ({**capital, "accrued_interest": -100}, "accrued_interest", 7_246, date(2025, 7, 10)),
        # the table's first when they carry less: #1 to #38's 30 439,53 € of capital and one cent
        (capital, "principal", 3_043_954, date(2022, 7, 10)),
    ):
        facts = _opened(BARE, **owed)
        for booked in (day, on):  # the day calculated too
            fixed = f.Delta("P-1", component, booked, extra)
            result = _run(replace(facts, deltas=(*facts.deltas, fixed)), on)
            assert _starts(result) == ([start] if start else []), (owed, component, extra)
    # both booked the same day, 1,00 € of capital paid ahead: #38's capital, #38's to #36's interest
    facts = _opened(BARE, principal=1_955_947)
    sums = (("principal", 85_490), ("accrued_interest", 14_589))
    both = tuple(f.Delta("P-1", c, day, x) for c, x in sums)
    result = _run(replace(facts, deltas=(*facts.deltas, *both)), on)
    assert _starts(result) == [date(2025, 6, 10)]
    # taken off since: 0,01 € of #37's interest still unpaid
    facts = _opened(BARE, accrued_interest=7_146)
    there = f.Delta("P-1", "accrued_interest", day, 100)
    off = replace(there, date=date(2025, 8, 30), amount_minor=-100)
    assert _starts(_run(replace(facts, deltas=(*facts.deltas, there, off)), on)) == [
        date(2025, 7, 10)
    ]
    # on the file's other loan: this one's as our opening shows it
    [loan] = facts.items
    two = replace(
        facts,
        items=(loan, replace(loan, id="P-2")),
        deltas=(
            *_opened(BARE, accrued_interest=7_146, late_interest=1_200).deltas,
            f.Delta("P-2", "principal", date(2025, 8, 20), 1_956_047),
            *(f.Delta("P-2", c, day, 200_000) for c in ("principal", "late_interest")),
        ),
        schedule=(*facts.schedule, *(replace(x, item_id="P-2") for x in facts.schedule)),
    )
    starts = {x.item_id: x.start for x in _run(two, on).limitation}
    assert starts == {"P-1": date(2025, 7, 10), "P-2": date(2025, 4, 10)}


def test_a_correction_is_read_beside_what_was_left_unpaid_the_day_it_is_booked() -> None:
    """#39 to #45 paid on their day: 2 000,00 € of capital booked on 2025-10-20 are #40's and #39's
    and 283,22 € of #38's; the payments since pay the oldest. #39 paid 500,00 € short, its interest
    first: 356,89 € of its capital are paid, and 356,90 € more of capital are of that and #38's."""
    fixed = f.Delta("P-1", "principal", date(2025, 10, 20), 200_000)
    facts = replace(BARE, cash=ON_TIME, deltas=(*BARE.deltas, fixed))
    for through, start in (
        (date(2025, 10, 19), []),
        (date(2025, 10, 20), [date(2025, 8, 10)]),
        # #41's payment of 10 November pays #38 and 642,13 € of #39
        (date(2025, 11, 10), [date(2025, 9, 10)]),
        (date(2025, 12, 10), [date(2025, 10, 10)]),
    ):
        assert _starts(_run(facts, through)) == start, through
    part = _transfer(date(2025, 9, 10), 42_535)
    for amount, first in ((35_689, date(2025, 9, 10)), (35_690, date(2025, 8, 10))):
        more = f.Delta("P-1", "principal", date(2025, 9, 20), amount)
        facts = replace(BARE, cash=(part,), deltas=(*BARE.deltas, more))
        assert _starts(_run(facts, date(2025, 9, 30))) == [first], amount
    # 1,00 € more of #39's, paid: never of #40, not due that day and unpaid since
    more = f.Delta("P-1", "principal", date(2025, 9, 20), 100)
    facts = replace(BARE, cash=ON_TIME[:1], deltas=(*BARE.deltas, more))
    for through in (date(2025, 9, 30), date(2025, 10, 15)):
        assert _starts(_run(facts, through)) == [date(2025, 9, 10)]
    # booked the day #39 falls due: of its capital when it is paid that day, else beside it
    more = replace(more, date=date(2025, 9, 10))
    for cash, first in ((ON_TIME[:1], date(2025, 9, 10)), ((), date(2025, 8, 10))):
        facts = replace(BARE, cash=cash, deltas=(*BARE.deltas, more))
        assert _starts(_run(facts, date(2025, 9, 30))) == [first]
    # two corrections: the second beside what the first left, component by component
    both = (
        f.Delta("P-1", "accrued_interest", date(2025, 9, 12), 6_846),
        f.Delta("P-1", "principal", date(2025, 9, 13), 85_689),
    )
    facts = replace(BARE, cash=ON_TIME, deltas=(*BARE.deltas, *both))
    assert _starts(_run(facts, date(2025, 9, 30))) == [date(2025, 9, 10)]
    sums = ((12, 85_689), (13, 85_390))  # #39's capital, then #38's
    twice = tuple(f.Delta("P-1", "principal", date(2025, 9, d), x) for d, x in sums)
    facts = replace(BARE, cash=ON_TIME, deltas=(*BARE.deltas, *twice))
    assert _starts(_run(facts, date(2025, 9, 30))) == [date(2025, 8, 10)]
    assert _starts(_run(replace(facts, deltas=facts.deltas[:-1]), date(2025, 9, 30))) == [
        date(2025, 9, 10)
    ]


def test_corrections_are_read_whatever_their_number_and_their_order() -> None:
    """new:mutant-survivors-of-the-merged-function. 1,00 € of the contract's interest credited by
    our opening pays none of the 71,46 € of the seller's interest booked since, #38's and one cent
    of #37's. A credit of #39's and #40's interest, 133,92 €, is taken off each: the 1 716,78 € of
    their capital paid since, #41 is the first unpaid. Two corrections of the capital, #39's then
    #38's, in whichever order the file gives them; two of one day, one cent more than #38's."""
    credited = _opened(BARE, contractual_interest=-100)
    result = _run(_booked(credited, date(2025, 8, 25), accrued_interest=7_146), date(2025, 9, 5))
    assert _starts(result) == [date(2025, 7, 10)]
    credited = _opened(BARE, contractual_interest=-13_392)
    paid = replace(credited, cash=(_transfer(date(2025, 11, 15), 171_678),))
    assert _starts(_run(paid, date(2025, 11, 20))) == [date(2025, 11, 10)]
    sums = ((12, 85_689), (13, 85_390))
    twice = tuple(f.Delta("P-1", "principal", date(2025, 9, d), x) for d, x in sums)
    cent = tuple(f.Delta("P-1", "principal", date(2025, 8, 25), x) for x in (85_390, 1))
    for more, cash, through, start in (
        (twice, ON_TIME, date(2025, 9, 30), date(2025, 8, 10)),
        (cent, (), date(2025, 9, 5), date(2025, 7, 10)),
    ):
        for given in (more, more[::-1]):
            facts = replace(BARE, cash=cash, deltas=(*BARE.deltas, *given))
            assert _starts(_run(facts, through)) == [start]


def test_a_correction_of_the_file_s_other_loan_says_nothing_of_this_one() -> None:
    """new:mutant-survivors-of-the-corrections-reading. Two loans of one table, #39 and #40 unpaid:
    850,00 € of capital booked on P-1 on 2025-10-20 are #38's (853,90 €), and so are 200,00 € booked
    on P-2 on 2025-09-20, whatever the other's."""
    [loan] = BARE.items
    booked = (
        f.Delta("P-1", "principal", date(2025, 10, 20), 85_000, "adjustment"),
        f.Delta("P-2", "principal", date(2025, 9, 20), 20_000, "adjustment"),
    )
    two = replace(
        BARE,
        items=(loan, replace(loan, id="P-2")),
        deltas=(*BARE.deltas, *(replace(d, item_id="P-2") for d in BARE.deltas), *booked),
        schedule=(*BARE.schedule, *(replace(x, item_id="P-2") for x in BARE.schedule)),
    )
    result = _run(two, date(2025, 11, 5))
    assert {x.item_id: x.start for x in result.limitation} == {
        "P-1": date(2025, 8, 10),
        "P-2": date(2025, 8, 10),
    }


def test_what_a_correction_adds_is_read_to_the_cent_component_by_component() -> None:
    """#39 and #40 unpaid. 853,91 € of capital booked on 2025-09-05 are #38's 853,90 € and one cent
    of #37's, whatever a late interest adds since. 925,35 € of the contract's interest booked on
    2025-10-05 are that of #38 back to #29 (847,28 €) and 78,07 € of #28's 100,77 €."""
    capital = _booked(BARE, date(2025, 9, 5), principal=85_391)
    late = _booked(capital, date(2025, 10, 20), late_interest=6_846)
    interest = _booked(BARE, date(2025, 10, 5), contractual_interest=92_535)
    for facts, first in ((late, date(2025, 7, 10)), (interest, date(2024, 10, 10))):
        assert _starts(_run(facts, date(2025, 11, 5))) == [first]


def test_an_interest_not_booked_since_our_start_is_no_part_of_an_instalment_unpaid() -> None:
    """The contract's interest the client does not claim is in no balance of the loan: an instalment
    due since our start leaves its capital unpaid alone. Three of 10,00 € of capital and 100,00 € of
    interest, none paid: the first, 2025-09-20; each taken whole, 30,00 € were the last one's."""
    dues = [date(2025, 9, 20), date(2025, 10, 20), date(2025, 11, 20), date(2026, 5, 20)]
    lines = _table(*((day, 1_000, 10_000) for day in dues[:3]), (dues[3], 1_953_047, 10_000))
    policies = tuple(replace(x, claimed=frozenset()) for x in BARE.claim_policies)
    for claims, owed in ((BARE.claim_policies, 33_000), (policies, 3_000)):
        facts = replace(BARE, schedule=lines, claim_policies=claims)
        result = _run(facts, date(2025, 12, 31))
        assert result.totals()["total"] - 1_953_047 == owed
        assert _starts(result) == [dues[0]]
        paid = replace(facts, cash=(_transfer(date(2025, 12, 1), owed // 3),))
        assert _starts(_run(paid, date(2025, 12, 31))) == [dues[1]]
    # nor in the reading as one sum: 12,00 € of late interest beside their 30,00 € are of the one
    # due before our start, or the 10,00 € of its day and 2,00 € of the one before
    for by_start, first in ((date(2025, 8, 10), 10), (date(2025, 8, 20), 9)):
        older = _table(
            (date(2025, 8, first), 1_000, 10_000),
            *([(by_start, 1_000, 10_000)] if by_start.day != first else []),
            *((x.due_date, x.capital_minor, x.interest_minor) for x in lines),
        )
        owing = {"principal": 1_956_047, "late_interest": 1_200}
        facts = _opened(replace(BARE, schedule=older, claim_policies=policies), **owing)
        assert _starts(_run(facts, date(2025, 12, 31))) == [date(2025, 8, first)]
    # an interest our opening credits, 10,00 € beyond that of the instalment due on our start's day,
    # is taken off the next one's: the 0,50 € of interest the seller declares are still owed
    dues = [date(2025, 7, 20), date(2025, 8, 20), date(2025, 9, 20)]
    table = _table((dues[0], 1_000, 10_000), (dues[1], 1_000, 10_000), (dues[2], 1_954_047, 10_000))
    credits = {"principal": 1_954_047, "contractual_interest": -11_000, "accrued_interest": 50}
    facts = _opened(replace(BARE, schedule=table), **credits)
    assert _starts(_run(facts, date(2025, 9, 25))) == [dues[1]]
    # one a correction takes off beyond what was owed, of the interest booked from then on: #37's
    # 0,01 € still owed; taken off #39's, 50,00 € pay it and part of #38's, and what is beyond,
    # 31,54 €, is of #40's
    facts, credited = (
        _opened(BARE, contractual_interest=-x, accrued_interest=7_146) for x in (0, 100)
    )
    for file, booked, amount, through, start in (
        (facts, date(2025, 9, 1), -5_000, date(2025, 9, 15), date(2025, 7, 10)),
        (credited, date(2025, 9, 1), -100, date(2025, 9, 15), date(2025, 7, 10)),
        (facts, date(2025, 9, 20), -5_000, date(2025, 9, 30), date(2025, 8, 10)),
        (facts, date(2025, 9, 20), -10_000, date(2025, 10, 15), date(2025, 8, 10)),
        # nothing owed by our opening: #39's capital paid but one cent, then whole
        (
            replace(BARE, cash=(_transfer(date(2025, 10, 14), 85_688),)),
            *(date(2025, 9, 20), -10_000, date(2025, 10, 15), date(2025, 9, 10)),
        ),
        (
            replace(BARE, cash=(_transfer(date(2025, 10, 14), 85_689),)),
            *(date(2025, 9, 20), -10_000, date(2025, 10, 15), date(2025, 10, 10)),
        ),
    ):
        less = f.Delta("P-1", "contractual_interest", booked, amount)
        result = _run(replace(file, deltas=(*file.deltas, less)), through)
        assert _starts(result) == [start], (booked, amount)
    # given back since: #38's interest is owed, and #39 whole
    even = _opened(BARE, contractual_interest=-100, accrued_interest=7_145)
    for amount, start in ((100, date(2025, 8, 10)), (101, date(2025, 7, 10))):
        more = f.Delta("P-1", "contractual_interest", date(2025, 9, 1), amount)
        result = _run(replace(even, deltas=(*even.deltas, more)), date(2025, 9, 15))
        assert _starts(result) == [start], amount
    # one of its capital pays #37's 0,01 €, and credits no interest
    less = f.Delta("P-1", "principal", date(2025, 9, 1), -1)
    result = _run(replace(credited, deltas=(*credited.deltas, less)), date(2025, 9, 15))
    assert _starts(result) == [date(2025, 8, 10)]
    # each loan's own interest: the file's other loan bears a hundred times P-1's
    dues = [x.due_date for x in lines]
    cheap = _table(*((day, 1_000, 1_000) for day in dues[:3]), (dues[3], 1_953_047, 1_000))
    [loan] = BARE.items
    two = replace(
        BARE,
        items=(loan, replace(loan, id="P-2")),
        deltas=(*BARE.deltas, *(replace(d, item_id="P-2") for d in BARE.deltas)),
        schedule=(*cheap, *(replace(x, item_id="P-2", interest_minor=100_000) for x in lines)),
    )
    assert _starts(_run(two, date(2025, 12, 31))) == [dues[0], dues[0]]


def test_a_month_suspended_is_not_the_prescription_s_next_instalment() -> None:
    """The consumers' row (test_engine_forclusion.py) on the prescription. #39 paid, the file judged
    on 2025-10-01, accelerated on 2025-10-20: #40, due on 2025-10-10, may have fallen unpaid unread;
    suspended, 0,00 € due, it is no instalment, and the acceleration starts the prescription."""
    judged = f.Event("J", "judgment", date(2025, 10, 1))
    events = (judged, f.Event("DT", "acceleration", date(2025, 10, 20)))
    facts = pro(events=events, cash=ON_TIME[:1])
    before, forty, after = facts.schedule[38:41]
    left = before.crd_after_minor
    suspended = replace(forty, capital_minor=0, interest_minor=0, crd_after_minor=left)
    owed = replace(after, capital_minor=left - after.crd_after_minor)
    table = (*facts.schedule[:39], suspended, owed, *facts.schedule[41:])
    assert _starts(_run(facts)) == []
    assert _starts(_run(replace(facts, schedule=table))) == [date(2025, 10, 20)]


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
    # nothing left to fall due unread once our servicing ended: the acceleration after it starts it
    accelerated = replace(
        _opened(ended, principal=0, late_interest=0),
        events=(f.Event("DT", "acceleration", date(2025, 9, 30)),),
        servicing_end=date(2025, 9, 5),
    )
    assert _starts(_run(accelerated)) == [date(2025, 9, 30)]


def test_an_interest_no_instalment_carries_is_the_contract_s_first_s_or_dates_nothing() -> None:
    """More interest owed at our opening than the instalments due by our start carry: on the
    contract's own table, none is older than its first (OQ-121, founder question 37); on one a
    rescheduling put in place before our start, it may be the table before's: no date, nor the
    acceleration's, until what the instalments do not carry is paid. A late interest, on either:
    of the last instalments, as one sum (M3b-3 alone gave no date)."""
    beyond = sum(x.interest_minor for x in pro().schedule[:38]) + 1
    first, last = pro().schedule[0].due_date, pro().schedule[37].due_date
    for facts in (BARE, pro()):
        assert _starts(_run(_opened(facts, accrued_interest=beyond))) == [first]
        assert _starts(_run(_opened(facts, late_interest=1_200))) == [last]
    # paid with #39, on its day: #40 is the first unpaid
    paid = _transfer(date(2025, 9, 10), 92_535 + 1_200)
    facts = replace(_opened(BARE, late_interest=1_200), cash=(paid,))
    assert _starts(_run(facts)) == [date(2025, 10, 10)]
    young = _table((date(2025, 7, 20), 85_689, 7_000), (date(2025, 8, 20), 1_870_358, 6_846))
    owing = replace(BARE, schedule=young)
    whole = 1_956_047 + 7_000  # #2, due on our start's own day, has its 68,46 € booked by the run
    late: dict[str, int]
    for late, own, put in (
        ({"principal": 1_956_047}, date(2025, 7, 20), date(2025, 7, 20)),
        ({"principal": 1_870_358}, date(2025, 8, 20), date(2025, 8, 20)),
        ({"principal": 0, "accrued_interest": 7_000}, date(2025, 7, 20), date(2025, 7, 20)),
        ({"principal": 0, "accrued_interest": 7_001}, date(2025, 7, 20), None),
        ({"principal": 0, "late_interest": whole}, date(2025, 7, 20), date(2025, 7, 20)),
        ({"principal": 0, "late_interest": whole + 1}, date(2025, 7, 20), None),
        ({"principal": 1_956_048}, date(2025, 7, 20), None),
    ):
        facts = _opened(owing, **late)
        assert _starts(_run(facts, date(2025, 8, 25))) == [own], late
        accelerated = f.Event("DT", "acceleration", date(2025, 8, 25))
        since = replace(facts, events=(_resched(date(2025, 7, 1)), accelerated))
        assert _starts(_run(since, date(2025, 8, 30))) == ([put] if put else []), late
    # what they do not carry paid since: of the table's own instalments from then on
    facts = replace(_opened(owing, principal=1_956_048), events=(_resched(date(2025, 7, 1)),))
    for amount, day in ((1, 7), (85_689, 7), (85_690, 8)):
        cash = (_transfer(date(2025, 8, 22), amount),)
        read = _starts(_run(replace(facts, cash=cash), date(2025, 8, 25)))
        assert read == [date(2025, day, 20)], amount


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
    # the first instalment's 926,89 € paid on its day pay that interest first, the older: 50,00 € of
    # the instalment are left (M3b-3 alone, which kept the interest owed, gave no date)
    paid = _transfer(date(2025, 9, 20), 85_689 + 7_000)
    for cash, starts in (((), []), ((paid,), [date(2025, 9, 20)])):
        put = replace(facts, events=(_resched(date(2025, 7, 1)),), cash=cash)
        assert _starts(_run(put, date(2025, 10, 5))) == starts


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
    # judged that day, #38 not due: what falls due from then on is not read
    judged = _opened(pro(events=(f.Event("J", "judgment", date(2025, 8, 5)),)), principal=2_041_437)
    assert _starts(_run(judged)) == []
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
    """All in, the debtor owes nothing due: no instalment is unpaid, until one cent more is; the
    interest owed is then its instalments' own (71,45 € of #38, 74,43 € of #37), whatever of it the
    capital ahead covers. A credit on one interest makes up for no other."""
    ahead = {"principal": 1_956_047 - 100}
    rows = ((100, 8, 0), (101, 8, 1), (7_145, 8, 1), (7_146, 7, 1), (14_588, 7, 1), (14_589, 6, 1))
    for interest, month, unpaid in rows:
        starts = [date(2025, month, 10)] * unpaid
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
    # an interest our opening owes, paid then taken back
    facts = _opened(BARE, accrued_interest=7_145)
    for returned, start in ((None, date(2025, 9, 10)), (date(2025, 9, 20), date(2025, 8, 10))):
        interest = _transfer(date(2025, 9, 1), 7_145, returned_on=returned)
        assert _starts(_run(replace(facts, cash=(interest,)))) == [start]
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
        # and #40 leave them to #38 (853,90 €), #37 (850,92 €) and #36. Booked on 2025-09-01, what
        # is paid since pays the oldest: of 2 000,00 €, 149,30 € are left of #38
        ({"principal": 200_000}, date(2025, 10, 20), date(2025, 8, 10), date(2025, 6, 10)),
        ({"principal": 200_000}, date(2025, 9, 1), date(2025, 8, 10), date(2025, 6, 10)),
        ({"principal": 1}, date(2025, 10, 20), date(2025, 10, 10), date(2025, 8, 10)),
        ({"principal": -1}, date(2025, 10, 20), None, date(2025, 9, 10)),
        # a late or legal interest is of the last instalments, as one sum
        ({"late_interest": 1_200}, date(2025, 10, 20), date(2025, 10, 10), date(2025, 8, 10)),
        ({"late_interest": 1_200}, date(2025, 9, 1), date(2025, 10, 10), date(2025, 8, 10)),
        (
            {"legal_interest": 1, "principal": 1},
            *(date(2025, 10, 20), date(2025, 10, 10), date(2025, 8, 10)),
        ),
        # a credit on one interest makes up for none of the other
        (
            {"late_interest": 1_200, "legal_interest": -1_200},
            *(date(2025, 10, 20), date(2025, 10, 10), date(2025, 8, 10)),
        ),
    ],
)
def test_a_sum_booked_since_our_start_is_read_as_our_opening_would_show_it(
    sums: dict[str, int], day: date, paid: date | None, unpaid: date | None
) -> None:
    """Fix round 6, new:first-unpaid-instalment-still-dated-too-late-in-three-cases: a correction
    of the capital or of the interest owed, #39 and #40 paid on their day or unpaid by then, was
    given to the last instalment due whatever it is worth, or read of none when one was unpaid
    already (2025-10-10 and 2025-09-10 on bd60f5b). M3b-3 alone gave no date for a late or legal
    interest, and kept an instalment paid since (OQ-121)."""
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
    """What was unpaid before the correction stays so: #38's interest, or a legal interest, owed by
    our opening. Paid nothing, #38 is the first unpaid; each instalment since paid on its day, the
    last one due is short of it (what is paid since pays the oldest: M3b-3 alone kept #38), and a
    correction reaches those before from the 65,46 € of interest #40 carries."""
    on, last = date(2025, 10, 20), date(2026, 3, 10)
    for owed in ({"accrued_interest": 7_145}, {"legal_interest": 7_145}):
        facts = _opened(BARE, **owed)
        assert _starts(_run(_booked(facts, on, principal=1))) == [date(2025, 8, 10)], owed
        facts = replace(facts, cash=ON_TIME)
        for sums, then in (
            ({}, date(2025, 10, 10)),
            ({"principal": 1}, date(2025, 10, 10)),
            ({"accrued_interest": 6_547}, date(2025, 9, 10)),
        ):
            assert _starts(_run(_booked(facts, on, **sums), on)) == [then], (owed, sums)
        assert _starts(_run(_booked(facts, on, principal=1))) == [last], owed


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
            ({"late_interest": 1_200}, [date(2025, 9, 10)]),  # as one sum, of #39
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
    second (M3b-3 alone kept the first), whatever interest it carries is booked; one cent more goes
    back to the first, or, of a table a rescheduling put in place, may be the one before's: no date.
    The second alone unpaid, a cent of capital is of the first."""
    young = _table((date(2025, 7, 20), 85_689, 7_000), (date(2025, 8, 20), 1_870_358, 6_846))
    both = _opened(replace(BARE, schedule=young, cash=(_transfer(date(2025, 9, 1)),)))
    resched = _resched(date(2025, 7, 1))
    # 18 703,58 € left of #2, its interest paid: 68,46 € of legal interest, or #1's 926,89 € too
    for legal, starts, put in (
        (1, [date(2025, 8, 20)], [date(2025, 8, 20)]),
        (6_846, [date(2025, 8, 20)], [date(2025, 8, 20)]),
        (6_847, [date(2025, 7, 20)], [date(2025, 7, 20)]),
        (6_846 + 92_689, [date(2025, 7, 20)], [date(2025, 7, 20)]),
        (6_846 + 92_689 + 1, [date(2025, 7, 20)], []),
    ):
        facts = _booked(both, date(2025, 10, 20), legal_interest=legal)
        assert _starts(_run(facts)) == starts, legal
        assert _starts(_run(replace(facts, events=(resched,)))) == put, legal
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
    # #38's interest alone, paid on 2025-09-01, taken back by the bank on 2025-09-20: never paid;
    # #39 and the next ones paid on their day, the last one due is short of it (what is paid since
    # pays the oldest)
    taken = _transfer(date(2025, 9, 1), 7_145, returned_on=date(2025, 9, 20))
    for cash, through, start in (
        ((taken,), THROUGH, [date(2025, 8, 10)]),
        ((taken, *ON_TIME), date(2025, 9, 19), []),  # not returned yet
        ((taken, *ON_TIME), date(2025, 9, 20), [date(2025, 9, 10)]),
        ((taken, *ON_TIME), THROUGH, [date(2026, 3, 10)]),
    ):
        facts = replace(_opened(BARE, accrued_interest=7_145), cash=cash)
        assert _starts(_run(facts, through)) == start, through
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
    is of its #38, #39 and the next unpaid; P-1's #39, unpaid, as it is."""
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
        starts = {x.item_id: x.start for x in result.limitation}
        assert starts == {"P-1": date(2025, 9, 10), "P-2": date(2025, 8, 10)}, day
    # accelerated, a sum booked on P-2 since, or one on each: 0,01 € of P-1's #38, 853,91 € of P-2's
    # #38 and #37
    accelerated = (f.Event("DT", "acceleration", date(2025, 9, 30)),)
    for sums, p1, p2 in (((0, 1), 9, 8), ((1, 85_391), 8, 7)):
        since = tuple(
            f.Delta(loan.id, "principal", date(2025, 10, 20), x)
            for loan, x in zip(two.items, sums, strict=True)
            if x
        )
        result = _run(replace(two, events=accelerated, deltas=(*two.deltas, *since), cash=()))
        starts = {x.item_id: x.start for x in result.limitation}
        assert starts == {"P-1": date(2025, p1, 10), "P-2": date(2025, p2, 10)}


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
    # a table put in place on 2025-07-01, its first instalment paid on 2025-09-01, the second not;
    # an interest booked since that no instalment carries is none before the event's
    young = _table((date(2025, 7, 20), 85_689, 7_000), (date(2025, 8, 20), 1_870_358, 6_846))
    put = pro(events=(_resched(date(2025, 7, 1)),), cash=(_transfer(date(2025, 9, 1)),))
    put = _booked(replace(put, schedule=young), date(2025, 10, 20), legal_interest=1)
    early = _opened(BARE, accrued_interest=5_000)
    later = _table((date(2025, 9, 20), 85_689, 7_000), (date(2025, 10, 20), 1_870_358, 6_846))
    young_first = date(2025, 7, 20)
    # our opening owing one cent more than the table put in place carries
    beyond = _opened(replace(put, cash=(), schedule=young), principal=1_956_048)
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
        (put, date(2025, 7, 1), [date(2025, 8, 20)]),
        (_booked(put, date(2025, 10, 21), legal_interest=99_535), date(2025, 7, 1), [young_first]),
        (beyond, date(2025, 7, 10), [date(2025, 7, 20)]),
        # an interest owed before the first instalment falls due
        (replace(early, schedule=later), date(2025, 8, 1), [date(2025, 9, 20)]),
        (owing, date(2025, 7, 1), [date(2025, 8, 10)]),
        (_opened(BARE, late_interest=1_200), date(2025, 7, 1), [date(2025, 8, 10)]),
        (ended, date(2025, 9, 10), []),
        (ended, date(2025, 9, 11), [date(2025, 9, 30)]),
        (replace(pro(events=()), schedule=on_start), date(2025, 8, 1), [date(2025, 8, 20)]),
    ):
        events = (*facts.events, f.Event("K", "acknowledgement", on))
        result = replay(replace(facts, events=events), [pack], tables(), through=THROUGH)
        assert _starts(result) == starts, on
