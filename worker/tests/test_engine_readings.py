"""M3b-3 (plan docs/design/m3b-3-plan.md §5.2; brief B2, B3): whether a loan's acceleration counts.

* The notice (`rules.acceleration_cause`): every cause, in the order ops read them, the later notice
  whose delay had not expired (CA Angers 16 juin 2026; OQ-106).
* The readings (`engine.readings`): an outcome only when every reading gives it — checked against a
  brute-force oracle over every subset and date of the uncertain payments (lists, duplicates kept).
* EDC-2: an outside-coverage loan's acceleration never blocks the file.
* The probe replays: a pending payment rejected or allocated after the delay never changes the
  outcome,
  and the outcome does not depend on the order of the inputs.
"""

from __future__ import annotations

import dataclasses
import itertools
from collections.abc import Sequence
from datetime import date, timedelta
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from collectoo_worker import golden
from collectoo_worker.engine import readings, rules
from collectoo_worker.engine.facts import CashEvent, Event, Facts, PendingMoney
from collectoo_worker.engine.replay import Replay, replay

CASES = golden.GOLDEN / "professional_loan"
ITEM = "PRO-2022-7"


def _base() -> tuple[Facts, Any, Any]:
    case = golden.read_case(CASES / "pack-example-2.d1.yaml")
    return case.facts, golden.pack_for(case), golden.book_for(case)


def _run(facts: Facts, through: date = date(2025, 12, 31)) -> Replay:
    _f, pack, book = _base()
    return replay(facts, [pack], book, through=through)


def _statuses(result: Replay, reason: str) -> list[tuple[str | None, str | None, str]]:
    return sorted((s.item_id, s.component, s.detail) for s in result.statuses if s.reason == reason)


def _notice(nid: str, received: str | None, days: int | None, **extra: Any) -> Event:
    details: dict[str, Any] = {"method": "lrar"}
    if received is not None:
        details["received_on"] = received
    else:
        details["sent_on"] = "2025-09-12"
    if days is not None:
        details["regularisation_days"] = days
    on = date.fromisoformat(received) if received else date(2025, 9, 12)
    return Event(nid, "formal_notice", on, extra.pop("item", None), details, **extra)


def _acc(notice: str | None, on: date = date(2025, 9, 30), aid: str = "DT-2") -> Event:
    return Event(aid, "acceleration", on, None, {"notice_event_id": notice} if notice else {})


# -- the notice ----------------------------------------------------------------------------------


REQUIRES = {
    "notice_event": "formal_notice",
    "with": "regularisation_days",
    "expired_before": "acceleration",
}


@pytest.mark.parametrize(
    ("events", "cause"),
    [
        ([_notice("N", "2025-09-15", 8)], "no_notice"),
        ([], "notice_not_found"),
        ([_notice("N", "2025-09-15", 8, source="tape")], "notice_from_tape"),
        ([_notice("N", "2025-09-15", 8, item="OTHER")], "other_loan"),
        ([_notice("N", None, 8)], "no_receipt"),
        ([_notice("N", "2025-09-15", None)], "notice_without_delay"),
        ([_notice("N", "2025-09-15", 0)], "notice_delay_zero"),
        ([_notice("N", "2025-09-22", 8)], "delay_not_expired:2025-09-22:2025-09-30"),
        ([_notice("N", "2025-09-15", 8)], None),
        # a later notice whose delay had not expired on the acceleration's date: received before it…
        (
            [_notice("N", "2025-09-15", 8), _notice("N2", "2025-09-25", 10)],
            "delay_not_expired:2025-09-25:2025-10-05",
        ),
        # … or after it (CA Angers 16 juin 2026)
        (
            [_notice("N", "2025-09-15", 8), _notice("N2", "2025-10-10", 15)],
            "delay_not_expired:2025-10-10:2025-10-25",
        ),
        # a later notice whose delay expired before the acceleration, or without a delay or receipt
        ([_notice("N", "2025-09-15", 8), _notice("N2", "2025-09-18", 5)], None),
        ([_notice("N", "2025-09-15", 8), _notice("N2", "2025-10-10", None)], None),
        ([_notice("N", "2025-09-15", 8), _notice("N2", None, 15)], None),
        # a tape notice is no later notice
        ([_notice("N", "2025-09-15", 8), _notice("N2", "2025-10-10", 15, source="tape")], None),
    ],
)
def test_the_notice_s_cause(events: list[Event], cause: str | None) -> None:
    named = None if cause == "no_notice" else "N"
    acc = _acc(named)
    assert rules.acceleration_cause(acc, [*events, acc], REQUIRES, ITEM) == cause


def test_the_last_day_of_a_notice_s_delay() -> None:
    assert rules.delay_last_day(_notice("N", "2025-09-15", 8), REQUIRES) == date(2025, 9, 23)
    assert rules.delay_last_day(_notice("N", None, 8), REQUIRES) is None
    assert rules.delay_last_day(_notice("N", "2025-09-15", None), REQUIRES) is None


def test_every_cause_is_a_status_of_the_loan_s_rules() -> None:
    facts, _p, _b = _base()
    for events, cause in [
        ([_notice("N", "2025-09-15", 8, source="tape")], "notice_from_tape"),
        ([_notice("N", None, 8)], "no_receipt"),
        ([_notice("N", "2025-09-15", 0)], "notice_delay_zero"),
    ]:
        result = _run(dataclasses.replace(facts, events=(*events, _acc("N"))))
        assert _statuses(result, "acceleration_not_justified") == [
            (ITEM, "contractual_indemnity", cause),
            (ITEM, "late_interest", cause),
        ]


# -- the readings: an outcome only when every reading gives it ---------------------------------


L = date(2025, 9, 23)  # the delay's last day (received 2025-09-15, 8 days)
ARREARS = 92535  # #39 (68,46 + 856,89) unpaid on the last day


def _oracle(amounts: Sequence[tuple[int, Sequence[date]]]) -> str:
    """Brute force: every subset of the pending money, each at each of its dates; « counted » when
    none pays the arrears by the last day, « regularised » when all do. Lists keep duplicates."""
    found: list[bool] = []
    for choice in itertools.product(*[[None, *days] for _a, days in amounts]):
        paid = sum(a for (a, _d), day in zip(amounts, choice, strict=True) if day and day <= L)
        found.append(paid >= ARREARS)
    if not any(found):
        return readings.COUNTED
    if all(found):
        return readings.REGULARISED
    return readings.UNDETERMINED


_days = st.dates(min_value=date(2025, 9, 16), max_value=date(2025, 9, 30))


@settings(max_examples=60, deadline=None)
@given(
    st.lists(
        st.tuples(st.integers(min_value=1, max_value=120000), _days, st.one_of(st.none(), _days)),
        min_size=1,
        max_size=3,
    )
)
def test_pending_money_against_the_oracle(money: list[tuple[int, date, date | None]]) -> None:
    facts, _p, _b = _base()
    pending = tuple(
        PendingMoney(f"P{k}", "matched", amount, booking, value)
        for k, (amount, booking, value) in enumerate(money)
    )
    result = _run(dataclasses.replace(facts, pending=pending))
    want = _oracle([(p.amount_minor, p.days()) for p in pending])
    counted = not _statuses(result, "acceleration_undetermined") and any(
        x.component == "late_interest" for x in result.lines
    )
    undetermined = bool(_statuses(result, "acceleration_undetermined"))
    if want == readings.COUNTED:
        assert counted, want
    elif want == readings.UNDETERMINED:
        assert undetermined, want
    else:  # every reading pays: rejected is a reading, so pending money alone never regularises
        pytest.fail("rejected money is a reading: it never regularises on its own")


@settings(max_examples=40, deadline=None)
@given(st.permutations(range(3)), st.integers(min_value=1, max_value=120000))
def test_the_outcome_does_not_depend_on_the_order_of_the_inputs(
    order: list[int], amount: int
) -> None:
    facts, _p, _b = _base()
    money = [
        PendingMoney("P0", "matched", amount, date(2025, 9, 20)),
        PendingMoney("P1", "direct_refused", 50000, date(2025, 9, 21)),
        PendingMoney("P2", "unmatched_candidate", 30000, date(2025, 9, 22), date(2025, 9, 18)),
    ]
    a = _run(dataclasses.replace(facts, pending=tuple(money)))
    b = _run(dataclasses.replace(facts, pending=tuple(money[i] for i in order)))
    assert (a.statuses, a.notes, a.lines, a.inputs_hash) == (
        b.statuses,
        b.notes,
        b.lines,
        b.inputs_hash,
    )


@settings(max_examples=40, deadline=None)
@given(st.integers(min_value=1, max_value=500000), st.integers(min_value=1, max_value=200))
def test_money_dated_after_the_delay_never_changes_the_outcome(amount: int, after: int) -> None:
    facts, _p, _b = _base()
    late = PendingMoney("P", "matched", amount, L + timedelta(days=after))
    plain = _run(facts, date(2026, 10, 31))
    pending = _run(dataclasses.replace(facts, pending=(late,)), date(2026, 10, 31))
    assert (pending.lines, pending.charges, pending.statuses) == (
        plain.lines,
        plain.charges,
        plain.statuses,
    )


def test_a_reading_never_turns_undetermined_into_counted() -> None:
    """Adding an uncertain input only adds readings: an undetermined acceleration stays so."""
    facts, _p, _b = _base()
    one = (PendingMoney("P0", "matched", ARREARS, date(2025, 9, 20)),)
    two = (*one, PendingMoney("P1", "matched", 100, date(2025, 9, 21)))
    for pending in (one, two):
        result = _run(dataclasses.replace(facts, pending=pending))
        assert _statuses(result, "acceleration_undetermined"), pending


def test_the_bounds_claim_less() -> None:
    cash = [
        CashEvent(
            f"A{k}",
            date(2025, 9, 20),
            100,
            payment_id="PAY",
            undone_on=date(2025, 9, 21 + k),
            returned_on=date(2025, 9, 20),
            order=str(k),
        )
        for k in range(4)
    ] + [CashEvent("A9", date(2025, 9, 20), 100, payment_id="PAY", order="9")]
    out = readings.uncertain(cash, (), L, several_loans=False)
    assert out == readings.Outcome(
        readings.UNDETERMINED, detail="payment_moves_beyond_three:2025-09-20"
    )
    four = [PendingMoney(f"P{k}", "matched", 1, date(2025, 9, 20)) for k in range(4)]
    assert readings.uncertain((), four, L, several_loans=False) == readings.Outcome(
        readings.UNDETERMINED, detail="payments_beyond_three:4"
    )
    assert readings.uncertain((), four[:1], L, several_loans=True) == readings.Outcome(
        readings.UNDETERMINED, detail="several_loans_pending"
    )
    # money dated after the last day is no reading (nor any bound)
    after = [PendingMoney(f"P{k}", "matched", 1, date(2025, 9, 24)) for k in range(5)]
    assert readings.uncertain((), after, L, several_loans=True) == []


def test_a_movement_s_own_dates_are_distinct_the_earlier_first() -> None:
    """M3b-4 review round 10: a bank payment's own dates, and money pending's: one when the bank
    gives one or both are the same day; a payment made to the client's its one date."""
    day, later = date(2025, 9, 20), date(2025, 9, 22)
    for value, days in ((None, (later,)), (later, (later,)), (day, (day, later))):
        paid = CashEvent("C", date(2025, 11, 3), 5, booking=later, value=value)
        assert paid.days() == days == PendingMoney("P", "matched", 5, later, value).days()
    assert CashEvent("D", day, 5, "direct_payment").days() == (day,)


def test_a_payment_moved_or_taken_back_is_named_by_its_own_date() -> None:
    """M3b-4 review round 10: a payment booked on 2025-08-05, before our servicing start
    (2025-08-20), on which the ledger dates its allocations: the note and the tokens name the
    payment by its own earlier date, as money pending, never by our start."""
    booked, start = date(2025, 8, 5), date(2025, 8, 20)

    def allocated(k: int, undone: date | None) -> CashEvent:
        return CashEvent(
            f"A{k}",
            start,
            92_535,
            payment_id="PAY",
            booking=booked,
            value=date(2025, 8, 6),
            undone_on=undone,
            returned_on=None if undone is None else start,
            order=str(k),
        )

    taken = readings.uncertain([allocated(0, date(2025, 9, 1))], (), L, several_loans=False)
    assert isinstance(taken, list)
    assert [t.token for t in taken] == ["payment_taken_back:2025-08-05"]
    moved = [allocated(k, date(2025, 9, 1 + k)) for k in range(4)] + [allocated(9, None)]
    assert readings.uncertain(moved, (), L, several_loans=False) == readings.Outcome(
        readings.UNDETERMINED, detail="payment_moves_beyond_three:2025-08-05"
    )
    facts, _pack, _book = _base()
    again = dataclasses.replace(facts, cash=(allocated(0, date(2025, 9, 1)), allocated(1, None)))
    assert [(n.date, n.detail) for n in _run(again).notes if n.code == "payment_moved"] == [
        (booked, "2025-09-01")
    ]
    # review round 11: valued before its booking and dated on it by the ledger (allocated after a
    # bank return): its earlier date still
    late = [
        dataclasses.replace(
            a,
            date=date(2025, 9, 22),
            booking=date(2025, 9, 22),
            value=date(2025, 9, 20),
            returned_on=None if a.undone_on is None else date(2025, 9, 22),
        )
        for a in (allocated(0, date(2025, 10, 2)), allocated(1, None))
    ]
    moved_late = _run(dataclasses.replace(facts, cash=tuple(late)))
    assert [(n.date, n.detail) for n in moved_late.notes if n.code == "payment_moved"] == [
        (date(2025, 9, 20), "2025-10-02")
    ]


def test_readings_enumerate_every_way() -> None:
    p = PendingMoney("P", "matched", 10, date(2025, 9, 22), date(2025, 9, 20))
    c = CashEvent("C", date(2025, 9, 22), 5, booking=date(2025, 9, 24), value=date(2025, 9, 22))
    found = readings.uncertain([c], [p], L, several_loans=False)
    assert isinstance(found, list) and [u.token for u in found] == [
        "payment_date:2025-09-24:2025-09-22",
        "payment_pending:2025-09-20:matched",
    ]
    ways = list(readings.readings([c], found))
    assert len(ways) == 2 * 3  # the payment at two dates, times the money rejected or at two dates
    assert sorted((tuple((x.id, x.date) for x in w)) for w in ways) == sorted(
        tuple([("C", d)] + ([(f"pending:P:{q.isoformat()}", q)] if q else []))
        for d in (date(2025, 9, 22), date(2025, 9, 24))
        for q in (None, date(2025, 9, 20), date(2025, 9, 22))
    )


# -- EDC-2 ----------------------------------------------------------------------------------------


def test_an_outside_coverage_loan_never_blocks_the_file() -> None:
    """A loan the pack does not cover is never read: its acceleration, justified or not, blocks
    nothing (the replay iterates only the covered items; lens EDC-2)."""
    facts, pack, book = _base()
    content = {
        **pack.content,
        "coverage": {**pack.content["coverage"], "first_late_day_from": "2016-10-01"},
    }
    covering = dataclasses.replace(pack, content=content)
    old = "PRO-2015-1"
    facts = dataclasses.replace(
        facts,
        items=(
            *facts.items,
            dataclasses.replace(facts.items[0], id=old, due_date=date(2015, 1, 10)),
        ),
        events=(
            *facts.events,
            Event("DT-OLD", "acceleration", date(2025, 9, 1), old, {}),
        ),
    )
    result = replay(facts, [covering], book, through=date(2026, 10, 31))
    assert [s for s in result.statuses if s.state == "blocked"] == []
    assert [(s.state, s.reason, s.item_id) for s in result.statuses] == [
        ("hors_calcul", "outside_coverage", old)
    ]
    assert result.totals()["total"] == 2214322 + 0  # example 2's loan computed as alone


@pytest.mark.parametrize(("given", "code"), [(False, "term_false"), (None, "term_missing")])
def test_a_term_recorded_no_is_not_a_term_missing(given: bool | None, code: str) -> None:
    """Brief B6: a charge's term recorded « non » (`term_false`) is told from one not recorded
    (`term_missing`) —
    D312-16's clause on the consumer fixture (example 1)."""
    case = golden.read_case(golden.GOLDEN / "consumer_instalment_loan" / "example-1.d1.yaml")
    terms = {
        k: v for k, v in case.facts.contract_terms.items() if k != "statutory_indemnity_clause"
    }
    if given is not None:
        terms["statutory_indemnity_clause"] = given
    facts = dataclasses.replace(case.facts, contract_terms=terms)
    result = replay(
        facts,
        [golden.pack_for(case)],
        golden.book_for(case),
        through=case.as_of,
        conventions=case.conventions,
    )
    notes = {
        (n.code, n.component, n.detail)
        for n in result.notes
        if n.component == "statutory_indemnity"
    }
    assert notes == {(code, "statutory_indemnity", "contract_terms.statutory_indemnity_clause")}
