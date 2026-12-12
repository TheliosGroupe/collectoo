"""The plan (design §9.3, §9.4 (d), §10.2; plan docs/design/m3a-4-plan.md §3): compare the target
with the live entries, keep what is equal, reverse and re-post what differs, each at its own date;
restate an allocation whose lines change, automatically only when its cash total is unchanged."""

from __future__ import annotations

from datetime import date

from engine_helpers import B2B, PRO, b2b, pro, run, with_

from collectoo_worker.engine import facts as f
from collectoo_worker.engine import plan as pl


def _post_all(r: object) -> tuple[pl.Entry, ...]:
    return pl.apply((), pl.plan(r, ()), run_id="r1")  # type: ignore[arg-type]


def test_an_empty_ledger_gets_every_target_entry() -> None:
    pay = f.CashEvent("P1", date(2026, 6, 15), 500_000)
    r = run(
        with_(b2b(cash=(pay,)), close_dates=(date(2026, 7, 1), date(2026, 8, 1))),
        B2B,
        date(2026, 8, 15),
    )
    p = pl.plan(r, ())
    assert p.reversals == ()
    # §9.4 (d): engine entries in date order, then allocations in date order
    assert [(e.kind, e.date) for e in p.postings] == [
        ("charge", date(2026, 4, 2)),
        ("accrual", date(2026, 6, 15)),
        ("accrual", date(2026, 7, 1)),
        ("accrual", date(2026, 8, 1)),
        ("allocation", date(2026, 6, 15)),
    ]
    accrual_0615 = next(e for e in p.postings if (e.kind, e.date) == ("accrual", date(2026, 6, 15)))
    assert [(x.component, x.amount_minor) for x in accrual_0615.lines] == [("late_penalty", 19_122)]
    alloc = next(e for e in p.postings if e.kind == "allocation")
    assert {x.component: x.amount_minor for x in alloc.lines} == {
        "late_penalty": -19_122,
        "b2b_flat_indemnity": -4_000,
        "principal": -476_878,
    }
    assert p.review == ()


def test_unchanged_inputs_give_an_empty_plan() -> None:
    facts = with_(b2b(), close_dates=(date(2026, 5, 1), date(2026, 6, 1)))
    r = run(facts, B2B, date(2026, 6, 15))
    posted = _post_all(r)
    assert pl.plan(run(facts, B2B, date(2026, 6, 15)), posted).is_empty


def test_a_back_dated_fact_reverses_only_the_entries_that_differ_each_at_its_date() -> None:
    closes = (date(2026, 5, 1), date(2026, 6, 1), date(2026, 7, 1))
    facts = with_(b2b(), close_dates=closes)
    posted = _post_all(run(facts, B2B, date(2026, 7, 15)))
    later = with_(
        facts,
        events=(
            f.Event(
                "OPEN",
                "collective_proceeding_opened",
                date(2026, 6, 10),
                details={"kind": "sauvegarde"},
            ),
        ),
    )
    p = pl.plan(run(later, B2B, date(2026, 7, 15)), posted)
    # the entries of 1 May and 1 June are unchanged; 1 July accrued days after the opening
    assert [(e.kind, e.date) for e in p.reversals] == [("accrual", date(2026, 7, 1))]
    assert [(e.kind, e.date) for e in p.postings] == [("accrual", date(2026, 7, 1))]
    after = pl.apply(posted, p, run_id="r2")
    assert pl.plan(run(later, B2B, date(2026, 7, 15)), after).is_empty


def test_a_changed_allocation_is_restated_at_its_date_flagged_when_its_total_changes() -> None:
    pay = f.CashEvent("P1", date(2026, 6, 15), 500_000)
    facts = b2b(cash=(pay,))
    posted = _post_all(run(facts, B2B, date(2026, 7, 1)))
    cheaper = b2b(
        cash=(pay,), clause="cgv_rate", cgv="5"
    )  # less interest: more principal, same total
    p = pl.plan(run(cheaper, B2B, date(2026, 7, 1)), posted)
    restated = [e for e in p.postings if e.kind == "allocation"]
    assert [e.date for e in restated] == [date(2026, 6, 15)]
    assert [(e.kind, e.date) for e in p.reversals] == [
        ("allocation", date(2026, 6, 15)),
        ("accrual", date(2026, 6, 15)),
    ]
    assert p.review == () and p.automatic
    # a payment larger than everything owed: the excess is an overpayment, the cash total changes
    big = f.CashEvent("P1", date(2026, 6, 15), 2_000_000)
    posted_big = _post_all(run(b2b(cash=(big,)), B2B, date(2026, 7, 1)))
    shrunk = run(b2b(cash=(big,), clause="cgv_rate", cgv="5"), B2B, date(2026, 7, 1))
    flagged = pl.plan(shrunk, posted_big)
    assert flagged.review == ("P1",) and not flagged.automatic


def test_reversals_come_first_allocations_latest_first() -> None:
    pays = (
        f.CashEvent("P1", date(2026, 5, 15), 100_000),
        f.CashEvent("P2", date(2026, 6, 15), 100_000),
    )
    posted = _post_all(run(b2b(cash=pays), B2B, date(2026, 7, 1)))
    p = pl.plan(run(b2b(cash=pays, clause="cgv_rate", cgv="5"), B2B, date(2026, 7, 1)), posted)
    allocs = [e for e in p.reversals if e.kind == "allocation"]
    assert [e.date for e in allocs] == sorted((e.date for e in allocs), reverse=True)
    first_engine = next(i for i, e in enumerate(p.reversals) if e.kind != "allocation")
    assert all(e.kind == "allocation" for e in p.reversals[:first_engine])


def test_apply_numbers_reversals_and_postings_with_the_run_id() -> None:
    r = run(b2b(), B2B, date(2026, 5, 1))
    posted = _post_all(r)
    assert all(e.id.startswith("r1:") for e in posted)
    assert len({e.id for e in posted}) == len(posted)


def test_a_restatement_that_empties_an_allocation_is_not_automatic() -> None:
    """Design §10.2: automatic only when every payment keeps its cash total. A back-dated credit
    note that leaves nothing to pay turns the whole payment into a remainder: its live allocation
    is reversed and nothing is posted in its place, a cash-total change all the same."""
    pay = f.CashEvent("P1", date(2026, 6, 15), 500_000)
    posted = _post_all(run(b2b(cash=(pay,)), B2B, date(2026, 10, 31)))
    note = f.Delta("F-1", "principal", date(2026, 3, 10), -1_200_000, "credit_note")
    facts = b2b(cash=(f.CashEvent("P1", date(2026, 6, 15), 500_000, allocated_minor=500_000),))
    r = run(with_(facts, deltas=(*facts.deltas, note)), B2B, date(2026, 10, 31))
    (cash,) = r.cash
    assert cash.lines == () and cash.remainder_minor == 500_000 and cash.cash_total_changed
    p = pl.plan(r, posted)
    assert ("allocation", date(2026, 6, 15)) in [(e.kind, e.date) for e in p.reversals]
    assert not [e for e in p.postings if e.kind == "allocation"]
    assert p.review == ("P1",) and not p.automatic


def test_the_posting_dates_are_the_recorded_facts_from_our_start_to_the_day_computed() -> None:
    """Design §9.1 (new:mutant-survivors-of-the-day-the-figures-stop): our start, the payments and
    their returns, the charges not held, the closes, an owner's start, our servicing's end, the
    capitalisations; none before our start nor after the day computed, a fact of either day read."""
    start, through = date(2026, 3, 2), date(2026, 8, 15)
    facts = with_(
        b2b(
            items=(
                f.Item("F-1", "invoice", due_date=date(2026, 4, 1), issue_date=start),
                f.Item("F-2", "invoice", due_date=date(2026, 5, 1), issue_date=start),
            ),
            holds=(f.Hold("H", "dispute", date(2026, 3, 10), None, "F-1"),),
            cash=(
                f.CashEvent("P1", date(2026, 6, 15), 500_000, returned_on=date(2026, 6, 20)),
                f.CashEvent("P2", date(2026, 7, 20), 1_000, returned_on=date(2026, 8, 20)),
            ),
        ),
        close_dates=(date(2026, 2, 1), date(2026, 7, 1), through, date(2026, 9, 1)),
        owners=(
            f.OwnerPeriod(date(2015, 1, 1), "other"),
            f.OwnerPeriod(date(2026, 7, 10), "other"),
        ),
        servicing_end=date(2026, 8, 10),
    )
    r = run(facts, B2B, through)
    assert [(c.date, c.held) for c in r.charges] == [
        (date(2026, 4, 2), True),
        (date(2026, 5, 2), False),
    ]
    assert r.posting_dates == (
        start,
        date(2026, 5, 2),  # F-2's €40; F-1's, held, posts nothing
        date(2026, 6, 15),
        date(2026, 6, 20),
        date(2026, 7, 1),
        date(2026, 7, 10),
        date(2026, 7, 20),
        date(2026, 8, 10),
        through,
    )
    # the indemnity at the acceleration, the interest capitalised a year after its first day
    assert run(pro(), PRO, date(2026, 10, 31)).posting_dates == (
        date(2025, 8, 20),
        date(2025, 9, 30),
        date(2026, 10, 1),
    )
