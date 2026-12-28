"""M3b-4 review round 10 (new:hors-calcul-day-payment-called-posterieur), on every pack and here
from the M3b-1 follow-up on: what the calculation says of the money it does not impute because the
file is hors calcul.

`allocation_outside_engine` is dated on the payment's own date — a bank payment's earlier date
(`CashEvent.days`), never the day the ledger or the replay counts it from (our servicing start for
one made before it, a return's day, its booking date in the booking-date reading) — and its detail
holds what the card says beside it: the day the file is hors calcul from, the day the calculation
dates it, its kind, its id."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from dataclasses import replace
from datetime import date, timedelta

import pytest
from engine_helpers import B2B, B2C, CONSUMER, PRO, b2b, b2c, consumer, fixture_pack, pro, tables
from hypothesis import given, settings
from hypothesis import strategies as st

from collectoo_worker import golden, rule_packs
from collectoo_worker.engine import facts as f
from collectoo_worker.engine.packs import Pack
from collectoo_worker.engine.replay import Replay, replay

START = date(2026, 3, 2)
THROUGH = date(2026, 9, 30)
#: the committed b2b_invoice pack (M3b-1)
PACK = rule_packs.load_file(rule_packs.RULE_PACKS / B2B / "2019-04-26.r1.yaml")


def _judgment(day: date) -> f.Event:
    return f.Event("J", "judgment", day, details={"court": "TC Lyon", "case_ref": "2026F-1"})


def _paid(day: date, booking: date, value: date | None = None) -> f.CashEvent:
    return f.CashEvent("VIR", day, 23_485, booking=booking, value=value)


def _run(facts: f.Facts, pack: Pack = PACK) -> Replay:
    return replay(facts, [pack], tables(), through=THROUGH)


def _outside(result: Replay) -> list[tuple[f.Day | None, str]]:
    return [(n.date, n.detail) for n in result.notes if n.code == "allocation_outside_engine"]


def test_a_movement_s_own_dates_are_distinct_the_earlier_first() -> None:
    """A bank payment's own dates: one when the bank gives one or both are the same day, whatever
    day its allocation is counted from; a payment made to the client's its one date."""
    day, later = date(2026, 5, 20), date(2026, 5, 22)
    for counted in (day, later, date(2026, 6, 3)):
        assert _paid(counted, later).days() == (later,)
        assert _paid(counted, later, later).days() == (later,)
        assert _paid(counted, later, day).days() == (day, later)
        assert _paid(counted, day, later).days() == (day, later)
    assert f.CashEvent("D", day, 5, "direct_payment").days() == (day,)


@pytest.mark.parametrize(
    ("judgment", "cash", "noted"),
    [
        # the eve of the judgment: imputed, nothing said
        (date(2026, 5, 20), _paid(date(2026, 5, 19), date(2026, 5, 19)), None),
        # its very day: never « postérieur »
        (
            date(2026, 5, 20),
            _paid(date(2026, 5, 20), date(2026, 5, 20)),
            (date(2026, 5, 20), "2026-05-20:2026-05-20:payment:VIR"),
        ),
        (
            date(2026, 5, 20),
            _paid(date(2026, 5, 21), date(2026, 5, 21)),
            (date(2026, 5, 21), "2026-05-20:2026-05-21:payment:VIR"),
        ),
        # before our start (2026-03-02) and the judgment; between them: its own date, never ours
        (
            date(2026, 2, 25),
            _paid(date(2026, 2, 15), date(2026, 2, 15)),
            (date(2026, 2, 15), "2026-02-25:2026-03-02:payment:VIR"),
        ),
        (
            date(2026, 2, 10),
            _paid(date(2026, 2, 20), date(2026, 2, 20)),
            (date(2026, 2, 20), "2026-02-10:2026-03-02:payment:VIR"),
        ),
        # as the loader gives it: the ledger dates the allocation on our servicing start
        (
            date(2026, 2, 25),
            _paid(START, date(2026, 2, 15)),
            (date(2026, 2, 15), "2026-02-25:2026-03-02:payment:VIR"),
        ),
        # booked 2026-05-10, allocated again on a return's day, the file hors calcul since
        (
            date(2026, 5, 20),
            _paid(date(2026, 6, 3), date(2026, 5, 10)),
            (date(2026, 5, 10), "2026-05-20:2026-06-03:payment:VIR"),
        ),
        # valued before its booking, read at its value date (the earlier-date reading)
        (
            date(2026, 5, 17),
            _paid(date(2026, 5, 18), date(2026, 5, 22), date(2026, 5, 18)),
            (date(2026, 5, 18), "2026-05-17:2026-05-18:payment:VIR"),
        ),
        # the same read at its booking date (the booking-date reading, or allocated again on its
        # booking day): still named by its earlier date (M3b-4's survivor O4)
        (
            date(2026, 5, 17),
            _paid(date(2026, 5, 22), date(2026, 5, 22), date(2026, 5, 18)),
            (date(2026, 5, 18), "2026-05-17:2026-05-22:payment:VIR"),
        ),
        # valued after it: the booking
        (
            date(2026, 5, 17),
            _paid(date(2026, 5, 18), date(2026, 5, 18), date(2026, 5, 22)),
            (date(2026, 5, 18), "2026-05-17:2026-05-18:payment:VIR"),
        ),
        # a payment made to the client directly: its one date
        (
            date(2026, 5, 20),
            f.CashEvent("DIR", date(2026, 5, 25), 23_485, "direct_payment"),
            (date(2026, 5, 25), "2026-05-20:2026-05-25:direct_payment:DIR"),
        ),
        # returned by the bank since: it was received, and not imputed (O8)
        (
            date(2026, 5, 20),
            replace(_paid(date(2026, 5, 25), date(2026, 5, 25)), returned_on=date(2026, 5, 28)),
            (date(2026, 5, 25), "2026-05-20:2026-05-25:payment:VIR"),
        ),
    ],
)
def test_a_payment_a_file_hors_calcul_does_not_impute_is_noted_at_its_own_date(
    judgment: date, cash: f.CashEvent, noted: tuple[date, str] | None
) -> None:
    result = _run(b2b(events=(_judgment(judgment),), cash=(cash,)))
    assert result.frozen_from == judgment
    assert _outside(result) == ([] if noted is None else [noted])
    assert [c.cash_id for c in result.cash] == ([cash.id] if noted is None else [])


@pytest.mark.parametrize(
    ("build", "code"), [(b2b, B2B), (b2c, B2C), (pro, PRO), (consumer, CONSUMER)]
)
def test_every_pack_names_the_payment_by_its_own_date(
    build: Callable[..., f.Facts], code: str
) -> None:
    """The note is the replay's, not a pack's: the four claim types' fixture packs, a judgment five
    days before our start, a payment made between them and one of 1 June, valued on 28 May."""
    start = build().servicing_start
    frozen, between = start - timedelta(days=5), start - timedelta(days=2)
    cash = (
        replace(_paid(start, between), id="A"),
        replace(_paid(date(2026, 6, 1), date(2026, 6, 1), date(2026, 5, 28)), id="B"),
    )
    result = _run(build(events=(_judgment(frozen),), cash=cash), fixture_pack(code))
    assert result.frozen_from == frozen
    assert _outside(result) == [
        (between, f"{frozen}:{start}:payment:A"),
        (date(2026, 5, 28), f"{frozen}:2026-06-01:payment:B"),
    ]


def test_a_payment_after_our_servicing_ended_is_imputed_until_the_file_is_hors_calcul() -> None:
    """M3b-4's survivors O5 and O6: our servicing ended on 2026-05-15, a judgment of
    2026-05-20. The payment of 05-18 is imputed (the calculation dates it before the judgment), the
    one of 05-25 is not, and its note names the judgment's day, never the end of our servicing.

    By hand (minor units): 1 200 000 * 786/10 000 * 43/365 = 811 152/73 = 11 111,67… -> 11 112 from
    2026-04-02 to 05-15 (« clause inconnue »: 3 times 2,62 %), 4 000 of indemnity; 100 000 pays
    both, then 84 888 of principal: 1 115 112 left."""
    cash = tuple(f.CashEvent(f"P{d}", date(2026, 5, d), 100_000) for d in (18, 25))
    facts = replace(
        b2b(events=(_judgment(date(2026, 5, 20)),), cash=cash), servicing_end=date(2026, 5, 15)
    )
    result = _run(facts)
    assert result.frozen_from == date(2026, 5, 20)
    assert [(c.cash_id, [x.amount_minor for x in c.lines]) for c in result.cash] == [
        ("P18", [11_112, 4_000, 84_888])
    ]
    assert result.balances == {("F-1", "principal"): 1_115_112}
    assert _outside(result) == [(date(2026, 5, 25), "2026-05-20:2026-05-25:payment:P25")]


def test_a_golden_case_gives_each_payment_its_own_dates() -> None:
    """The golden cases' reader, as the ledger's loader (test_engine_summary_integration): both of
    a bank payment's dates in both readings, one for a payment made to the client."""
    case = golden.read_case(golden.GOLDEN / "b2b_invoice" / "payments-hors-calcul.yaml")
    assert case.earlier is not None
    for facts in (case.facts, case.earlier):
        assert {c.id: c.days() for c in facts.cash} == {
            "VIR-1": (date(2026, 4, 5),),
            "VIR-2": (date(2026, 4, 16),),
            "VIR-3": (date(2026, 4, 20),),
            "VIR-4": (date(2026, 5, 8), date(2026, 5, 12)),
            "DIR-5": (date(2026, 5, 20),),
        }


def test_a_credit_note_applied_once_hors_calcul_is_named_as_one() -> None:
    """A netting (« Appliquer l'avoir ») dated after a judgment: its kind is in the note, the card
    never calls it a payment."""
    netting = f.CashEvent(
        "AV", date(2026, 5, 11), 10_000, "netting", lines=(("F-1", "principal", 10_000),)
    )
    result = _run(b2b(events=(_judgment(date(2026, 5, 4)),), cash=(netting,)))
    assert _outside(result) == [(date(2026, 5, 11), "2026-05-04:2026-05-11:netting:AV")]


@settings(max_examples=150, deadline=None)
@given(
    judgment=st.integers(-60, 120),
    cash=st.lists(
        st.tuples(st.integers(-60, 120), st.integers(-60, 120), st.booleans()), max_size=5
    ),
)
def test_every_cash_event_is_imputed_or_noted_with_true_dates(
    judgment: int, cash: list[tuple[int, int, bool]]
) -> None:
    """Each payment read by the calculation date is imputed or noted, once (lists: duplicates kept);
    the note's date is one of the payment's own, the earlier; the day it is counted from is on or
    after the day the file is hors calcul from, which is the summary's `frozen_from`."""
    frozen = START + timedelta(days=judgment)
    events = []
    for k, (booked, valued, at_booking) in enumerate(cash):
        booking, value = START + timedelta(days=booked), START + timedelta(days=valued)
        # the loader's dates: the booking-date reading's (the ledger's: our servicing start for one
        # booked before it) or the earlier-date reading's
        day = max(booking, START) if at_booking else f.payment_day(booking, value)
        events.append(f.CashEvent(f"P{k}", day, 1_000, booking=booking, value=value, order=str(k)))
    result = _run(b2b(events=(_judgment(frozen),), cash=events))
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
