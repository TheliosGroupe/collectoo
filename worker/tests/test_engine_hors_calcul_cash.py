"""M3b-4 review round 10 (new:hors-calcul-day-payment-called-posterieur): what the calculation says
of the money it does not impute because the file is hors calcul, on every pack.

`allocation_outside_engine` is dated on the payment's own date — a bank payment's earlier date
(`CashEvent.days`), never the day the ledger or the replay counts it from (our servicing start for
one made before it, a return's day) — and its detail holds what the card says beside it: the day the
file is hors calcul from, the day the calculation dates it, its kind, its id."""

from __future__ import annotations

from collections import Counter
from dataclasses import replace
from datetime import date, timedelta

import pytest
from engine_helpers import B2B, b2b, consumer, run, tables
from hypothesis import given, settings
from hypothesis import strategies as st
from test_engine_forclusion import PRE

from collectoo_worker.engine import facts as f
from collectoo_worker.engine.replay import Replay, replay

START = date(2025, 8, 20)
THROUGH = date(2026, 3, 10)


def _measures(day: date) -> f.Event:
    return f.Event("MES", "surendettement_measures", day)


def _paid(day: date, booking: date, value: date | None = None) -> f.CashEvent:
    return f.CashEvent("VIR", day, 23_485, booking=booking, value=value)


def _outside(result: Replay) -> list[tuple[f.Day | None, str]]:
    return [(n.date, n.detail) for n in result.notes if n.code == "allocation_outside_engine"]


@pytest.mark.parametrize(
    ("measures", "cash", "noted"),
    [
        # the eve of the measures: imputed, nothing said
        (date(2025, 10, 20), _paid(date(2025, 10, 19), date(2025, 10, 19)), None),
        # their very day: never « postérieur »
        (
            date(2025, 10, 20),
            _paid(date(2025, 10, 20), date(2025, 10, 20)),
            (date(2025, 10, 20), "2025-10-20:2025-10-20:payment:VIR"),
        ),
        (
            date(2025, 10, 20),
            _paid(date(2025, 10, 21), date(2025, 10, 21)),
            (date(2025, 10, 21), "2025-10-20:2025-10-21:payment:VIR"),
        ),
        # before the reprise (2025-08-20) and the measures; between them: its own date, never ours
        (
            date(2025, 8, 15),
            _paid(date(2025, 8, 5), date(2025, 8, 5)),
            (date(2025, 8, 5), "2025-08-15:2025-08-20:payment:VIR"),
        ),
        (
            date(2025, 8, 1),
            _paid(date(2025, 8, 10), date(2025, 8, 10)),
            (date(2025, 8, 10), "2025-08-01:2025-08-20:payment:VIR"),
        ),
        # as the loader gives it: the ledger dates the allocation on our servicing start
        (
            date(2025, 8, 15),
            _paid(START, date(2025, 8, 5)),
            (date(2025, 8, 5), "2025-08-15:2025-08-20:payment:VIR"),
        ),
        # booked 2025-10-10, allocated again on a return's day, the file hors calcul since
        (
            date(2025, 10, 20),
            _paid(date(2025, 11, 3), date(2025, 10, 10)),
            (date(2025, 10, 10), "2025-10-20:2025-11-03:payment:VIR"),
        ),
        # valued before its booking: the earlier date, as money pending and the figures name it
        (
            date(2025, 10, 17),
            _paid(date(2025, 10, 18), date(2025, 10, 22), date(2025, 10, 18)),
            (date(2025, 10, 18), "2025-10-17:2025-10-18:payment:VIR"),
        ),
        # valued after it: the booking
        (
            date(2025, 10, 17),
            _paid(date(2025, 10, 18), date(2025, 10, 18), date(2025, 10, 22)),
            (date(2025, 10, 18), "2025-10-17:2025-10-18:payment:VIR"),
        ),
        # review round 11 (O4): valued before its booking and allocated on that booking (posted
        # again after a bank return): the earlier date still, never the ledger's
        (
            date(2025, 10, 20),
            _paid(date(2025, 10, 25), date(2025, 10, 25), date(2025, 10, 23)),
            (date(2025, 10, 23), "2025-10-20:2025-10-25:payment:VIR"),
        ),
        # review round 11 (O8): returned by the bank since, it was not imputed either: noted
        (
            date(2025, 10, 20),
            replace(_paid(date(2025, 10, 25), date(2025, 10, 25)), returned_on=date(2025, 10, 28)),
            (date(2025, 10, 25), "2025-10-20:2025-10-25:payment:VIR"),
        ),
        # a payment made to the client directly: its one date
        (
            date(2025, 10, 20),
            f.CashEvent("DIR", date(2025, 10, 25), 23_485, "direct_payment"),
            (date(2025, 10, 25), "2025-10-20:2025-10-25:direct_payment:DIR"),
        ),
    ],
)
def test_a_payment_a_file_hors_calcul_does_not_impute_is_noted_at_its_own_date(
    measures: date, cash: f.CashEvent, noted: tuple[date, str] | None
) -> None:
    result = replay(
        consumer(events=(_measures(measures),), cash=(cash,)), [PRE], tables(), through=THROUGH
    )
    assert result.frozen_from == measures
    assert _outside(result) == ([] if noted is None else [noted])
    assert [c.cash_id for c in result.cash] == ([cash.id] if noted is None else [])


def test_a_credit_note_applied_once_hors_calcul_is_named_as_one() -> None:
    """A netting (« Appliquer l'avoir ») dated after a judgment: its kind is in the note, the card
    never calls it a payment."""
    judgment = f.Event("J", "judgment", date(2026, 5, 4), details={"court": "TC"})
    netting = f.CashEvent(
        "AV", date(2026, 5, 11), 10_000, "netting", lines=(("F-1", "principal", 10_000),)
    )
    result = run(b2b(events=(judgment,), cash=(netting,)), B2B, date(2026, 9, 30))
    assert _outside(result) == [(date(2026, 5, 11), "2026-05-04:2026-05-11:netting:AV")]


def test_a_file_hors_calcul_after_our_servicing_ended_is_frozen_from_its_own_day() -> None:
    """Review round 11 (O5, O6): our servicing ended on 2025-10-15, the measures are of 2025-10-20.
    A payment between the two is imputed (234,85 € on 2025-10-18: the interest of #30 and #31, 21,23
    + 20,17 €, then 193,45 € of capital: 4 053,21 € left); the one of 2025-10-25 is not, and its
    note says since when the file is hors calcul, never since when our servicing ended."""
    events = (_measures(date(2025, 10, 20)),)
    cash = (
        f.CashEvent("A", date(2025, 10, 18), 23_485, booking=date(2025, 10, 18)),
        f.CashEvent("B", date(2025, 10, 25), 23_485, booking=date(2025, 10, 25)),
    )
    facts = replace(consumer(events=events, cash=cash), servicing_end=date(2025, 10, 15))
    result = replay(facts, [PRE], tables(), through=THROUGH)
    assert _outside(result) == [(date(2025, 10, 25), "2025-10-20:2025-10-25:payment:B")]
    assert [(c.cash_id, [(x.component, x.amount_minor) for x in c.lines]) for c in result.cash] == [
        ("A", [("contractual_interest", 4_140), ("principal", 19_345)])
    ]
    assert result.balances["L-1", "principal"] == 405_321
    assert result.frozen_from == date(2025, 10, 20)


@settings(max_examples=150, deadline=None)
@given(
    measures=st.integers(-60, 120),
    cash=st.lists(
        st.tuples(st.integers(-60, 120), st.integers(-60, 120), st.booleans()), max_size=5
    ),
)
def test_every_cash_event_is_imputed_or_noted_with_true_dates(
    measures: int, cash: list[tuple[int, int, bool]]
) -> None:
    """Each payment read by the calculation date is imputed or noted, once (lists: duplicates kept);
    the note's date is one of the payment's own, the earlier; the day it is counted from is on or
    after the day the file is hors calcul from, which is the summary's `frozen_from`."""
    frozen = START + timedelta(days=measures)
    events = []
    for k, (booked, valued, by_ledger) in enumerate(cash):
        booking, value = START + timedelta(days=booked), START + timedelta(days=valued)
        day = f.payment_day(booking, value)
        if by_ledger and booking < START:
            day = START  # engine_db.allocation_day: the ledger's date, our servicing start
        events.append(f.CashEvent(f"P{k}", day, 1_000, booking=booking, value=value, order=str(k)))
    facts = consumer(events=(_measures(frozen),), cash=events)
    result = replay(facts, [PRE], tables(), through=THROUGH)
    noted: list[str] = []
    for own, detail in _outside(result):
        since, counted, kind, ident = detail.split(":")
        event = next(c for c in events if c.id == ident)
        assert event.booking is not None and event.value is not None
        assert own == min(event.booking, event.value)
        assert date.fromisoformat(since) == frozen == result.frozen_from
        assert date.fromisoformat(counted) == max(event.date, START) >= frozen
        assert kind == event.kind
        noted.append(ident)
    imputed = [c.cash_id for c in result.cash]
    assert Counter([*noted, *imputed]) == Counter(c.id for c in events)
