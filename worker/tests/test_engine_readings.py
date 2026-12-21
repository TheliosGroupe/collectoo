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
from collectoo_worker.engine import calendar, readings, rules
from collectoo_worker.engine import replay as replay_module
from collectoo_worker.engine.facts import CashEvent, Delta, Event, Facts, PendingMoney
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
            "later_notice:2025-09-25:2025-10-05",
        ),
        # … or after it (CA Angers 16 juin 2026)
        (
            [_notice("N", "2025-09-15", 8), _notice("N2", "2025-10-10", 15)],
            "later_notice:2025-10-10:2025-10-25",
        ),
        # review round 1 (UI-14, E6): a later notice whose delay ends on the acceleration's own day
        (
            [_notice("N", "2025-09-15", 8), _notice("N2", "2025-09-20", 10)],
            "later_notice:2025-09-20:2025-09-30",
        ),
        # a later notice whose delay expired before the acceleration, or without a delay or receipt
        ([_notice("N", "2025-09-15", 8), _notice("N2", "2025-09-18", 5)], None),
        ([_notice("N", "2025-09-15", 8), _notice("N2", "2025-10-10", None)], None),
        ([_notice("N", "2025-09-15", 8), _notice("N2", None, 15)], None),
        # a tape notice is no later notice
        ([_notice("N", "2025-09-15", 8), _notice("N2", "2025-10-10", 15, source="tape")], None),
        # review round 3 (new:same-day-later-notice-not-read): one received the same day as the
        # acceleration's notice is read as a later notice (no text read says it is not
        # « postérieure »: the conservative default, claims less; OQ-106, founder question 31) —
        # its delay unexpired on the acceleration's date defeats it, an expired one does not
        (
            [_notice("N", "2025-09-15", 8), _notice("N2", "2025-09-15", 30)],
            "later_notice:2025-09-15:2025-10-15",
        ),
        ([_notice("N", "2025-09-15", 8), _notice("N2", "2025-09-15", 10)], None),
        # review round 5 (new:other-notice-delay-default-claims-more; the verifier's probe q3): one
        # received before the acceleration's notice, its longer delay still running on the
        # acceleration's date, defeats it too (no text read decides: the conservative default,
        # claims less; OQ-106, founder question 32) — on 045af94 it was never read
        (
            [_notice("N", "2025-09-15", 8), _notice("N2", "2025-09-14", 30)],
            "earlier_notice:2025-09-14:2025-10-14",
        ),
        # … through the acceleration's own day; one whose delay expired before it is no cause
        (
            [_notice("N", "2025-09-15", 8), _notice("N2", "2025-09-10", 20)],
            "earlier_notice:2025-09-10:2025-09-30",
        ),
        ([_notice("N", "2025-09-15", 8), _notice("N2", "2025-09-10", 19)], None),
        # an earlier notice from the tape, or without a receipt or a delay, is no cause either
        ([_notice("N", "2025-09-15", 8), _notice("N2", "2025-09-14", 30, source="tape")], None),
        ([_notice("N", "2025-09-15", 8), _notice("N2", None, 30)], None),
        ([_notice("N", "2025-09-15", 8), _notice("N2", "2025-09-14", None)], None),
    ],
)
def test_the_notice_s_cause(events: list[Event], cause: str | None) -> None:
    named = None if cause == "no_notice" else "N"
    acc = _acc(named)
    assert rules.acceleration_cause(acc, [*events, acc], REQUIRES, ITEM) == cause


@pytest.mark.parametrize(
    ("later", "named"),
    [
        # the first received ends first: the one whose delay ends last is named (never the first
        # received: an acceleration recorded on 2025-10-21 would be defeated again by NA)
        ([_notice("NB", "2025-10-10", 10), _notice("NA", "2025-10-13", 10)], "NA"),
        # the first by id ends first: never the first by id either
        ([_notice("NA", "2025-10-10", 10), _notice("NB", "2025-10-13", 10)], "NB"),
        # the one received last ends first: never the latest received
        ([_notice("NA", "2025-10-03", 30), _notice("NB", "2025-10-13", 10)], "NA"),
    ],
)
def test_the_later_notice_named_is_the_one_whose_delay_ends_last(
    later: list[Event], named: str
) -> None:
    """Review round 3 (new:later-notice-named-ends-earliest): with several later notices whose
    delays had not expired on the acceleration's date, the cause names the one whose delay ends
    last — the card's « si une nouvelle déchéance a été notifiée après ce jour, enregistrez-la »
    then names a day after which none defeats a new acceleration."""
    notice = _notice("N", "2025-09-15", 8)
    acc = _acc("N")
    events = [notice, *later, acc]
    found = rules.running_notice(acc, notice, events, REQUIRES, ITEM)
    assert found is not None and found.id == named
    got = rules.received_on(found)
    last = rules.delay_last_day(found, REQUIRES)
    assert got is not None and last is not None
    assert rules.acceleration_cause(acc, events, REQUIRES, ITEM) == (
        f"later_notice:{got.isoformat()}:{last.isoformat()}"
    )
    # a new acceleration on the day after the named last day, on the named notice, counts
    after = _acc(found.id, last + timedelta(days=1), "DT-3")
    assert rules.acceleration_cause(after, [*events, after], REQUIRES, ITEM) is None


def test_of_two_later_notices_ending_the_same_day_the_one_needing_no_extension_is_named() -> None:
    """Review round 3: two later notices whose delays end on the same working day, one only by the
    extension past a closed day (C. proc. civ. 642 by analogy, OQ-109): the other is named, and no
    extension note is read — the outcome never depends on which id sorts first."""
    notice = _notice("N", "2025-09-15", 8)
    acc = _acc("N")
    for ids in (("NA", "NB"), ("NB", "NA")):
        saturday = _notice(ids[0], "2025-10-13", 5)  # Saturday 2025-10-18 → Monday 2025-10-20
        plain = _notice(ids[1], "2025-10-10", 10)  # Monday 2025-10-20
        events = [notice, saturday, plain, acc]
        found = rules.running_notice(acc, notice, events, REQUIRES, ITEM, _weekdays)
        assert found is not None and found.id == ids[1], ids
        assert rules.acceleration_cause(acc, events, REQUIRES, ITEM, _weekdays) == (
            "later_notice:2025-10-10:2025-10-20"
        )


@pytest.mark.parametrize(
    ("other", "running"),
    [
        # received before the acceleration's notice, its delay ending last (a later one ends first)
        (_notice("NE", "2025-09-12", 40), True),
        # received after it, its delay ending first: the earlier one is still named
        (_notice("NL", "2025-10-01", 5), False),
    ],
)
def test_the_running_notice_named_is_the_one_whose_delay_ends_last_whenever_received(
    other: Event, running: bool
) -> None:
    """Review round 5: a notice whose delay runs on the acceleration's date defeats it whether
    received before or after the acceleration's notice; of several, the one whose delay ends last
    is named — `earlier_notice` or `later_notice` by its receipt against the acceleration's
    notice's (the card words each)."""
    notice = _notice("N", "2025-09-15", 8)
    earlier = _notice("NE0", "2025-09-14", 30)  # last day 2025-10-14
    acc = _acc("N")
    events = [notice, earlier, other, acc]
    found = rules.running_notice(acc, notice, events, REQUIRES, ITEM)
    assert found is not None
    if running:
        assert found.id == "NE"
        assert rules.acceleration_cause(acc, events, REQUIRES, ITEM) == (
            "earlier_notice:2025-09-12:2025-10-22"
        )
    else:
        assert found.id == "NE0"
        assert rules.acceleration_cause(acc, events, REQUIRES, ITEM) == (
            "earlier_notice:2025-09-14:2025-10-14"
        )


@pytest.mark.parametrize(
    ("other", "read"),
    [
        # its delay ended on the acceleration's notice's own last day: never read (the debtor held
        # no delay past it)
        (_notice("N2", "2025-09-15", 8), False),
        (_notice("N2", "2025-09-13", 10), False),
        # one day later, received earlier or later: read
        (_notice("N2", "2025-09-13", 11), True),
        (_notice("N2", "2025-09-16", 8), True),
        # ended the day before the acceleration: read; on its day it runs (a cause, never read)
        (_notice("N2", "2025-09-21", 8), True),
        (_notice("N2", "2025-09-22", 8), False),
        # ended before the acceleration's notice was received: never read
        (_notice("N2", "2025-09-01", 10), False),
        # the tape's, without a receipt, without a delay, of another loan: never read
        (_notice("N2", "2025-09-16", 8, source="tape"), False),
        (_notice("N2", None, 8), False),
        (_notice("N2", "2025-09-16", None), False),
        (_notice("N2", "2025-09-16", 8, item="OTHER"), False),
    ],
)
def test_the_other_notices_read_are_those_whose_delay_ran_past_the_notice_s(
    other: Event, read: bool
) -> None:
    """Review round 5 (new:other-notice-delay-default-claims-more): an acceleration resting on a
    notice left without effect counts only when every other notice of the loan whose delay ended
    after that notice's own last day — the debtor still held it then — and before the
    acceleration's date was left without effect too (`rules.expired_notices`, read by
    `replay._Run._readings`); one whose delay ended by the notice's own last day is never read."""
    notice = _notice("N", "2025-09-15", 8)  # last day 2025-09-23
    acc = _acc("N")  # 2025-09-30
    events = [notice, other, acc]
    found = rules.expired_notices(acc, notice, events, REQUIRES, ITEM)
    assert [e.id for e in found] == (["N2"] if read else [])


def test_the_last_day_of_a_notice_s_delay() -> None:
    assert rules.delay_last_day(_notice("N", "2025-09-15", 8), REQUIRES) == date(2025, 9, 23)
    assert rules.delay_last_day(_notice("N", None, 8), REQUIRES) is None
    assert rules.delay_last_day(_notice("N", "2025-09-15", None), REQUIRES) is None


def _weekdays(day: date) -> bool:
    return day.weekday() < 5


def test_a_delay_ending_on_a_closed_day_ends_on_the_next_working_day() -> None:
    """Review round 1 (LAW-4): C. proc. civ. 642 al. 2, « Le délai qui expirerait normalement un
    samedi, un dimanche ou un jour férié ou chômé est prorogé jusqu'au premier jour ouvrable
    suivant. », read by analogy for a notice's delay (the conservative default, OQ-109): received on
    Friday 2025-09-12 with 8 days, the delay ends on Monday 2025-09-22, not on Saturday
    2025-09-20."""
    friday = _notice("N", "2025-09-12", 8)
    assert rules.delay_last_day(friday, REQUIRES, _weekdays) == date(2025, 9, 22)
    assert rules.delay_last_day(friday, REQUIRES) == date(2025, 9, 20)
    assert rules.delay_extension(friday, REQUIRES, _weekdays) == (
        date(2025, 9, 20),
        date(2025, 9, 22),
    )
    assert rules.delay_extension(_notice("N", "2025-09-15", 8), REQUIRES, _weekdays) is None
    for day in (date(2025, 9, 22), date(2025, 9, 20)):
        acc = _acc("N", day)
        assert (
            rules.acceleration_cause(acc, [friday, acc], REQUIRES, ITEM, _weekdays)
            == "delay_not_expired:2025-09-12:2025-09-22"
        )
    acc = _acc("N", date(2025, 9, 23))
    assert rules.acceleration_cause(acc, [friday, acc], REQUIRES, ITEM, _weekdays) is None
    # review round 5 (mutant R5-19): another notice runs on the acceleration's date by its extended
    # last day — received Monday 2025-09-22 with 5 days: Saturday 2025-09-27, extended to Monday
    # 2025-09-29, the acceleration's own day
    monday = _acc("N", date(2025, 9, 29))
    other = _notice("N2", "2025-09-22", 5)
    assert (
        rules.acceleration_cause(monday, [friday, other, monday], REQUIRES, ITEM, _weekdays)
        == "later_notice:2025-09-22:2025-09-29"
    )
    # the engine's calendar (FR-conservative, any year): weekends and French public holidays
    assert rules.delay_last_day(_notice("N", "2025-12-17", 8), REQUIRES, calendar.working_day) == (
        date(2025, 12, 29)  # Thursday 25 December (Noël), 26 December, the weekend: Monday 29
    )
    assert calendar.working_day(date(2016, 5, 16)) is False  # Lundi de Pentecôte 2016
    assert calendar.working_day(date(2025, 9, 22)) is True


def test_the_days_a_delay_read_are_in_the_inputs_hash() -> None:
    """Review round 2 (a test for round 1's LAW-4, whose mutant survived): the working days a
    notice's delay read are inputs of the replay (`hashing.inputs_hash(calendar=…)`). Example 2's
    delay ends on Tuesday 2025-09-23: a calendar closing that day moves the last day to the 24th —
    the acceleration of 2025-09-30 still counts, the figures are the same, the hash is not; a
    calendar that differs only on a day no delay read (Christmas 2025) changes nothing."""
    facts, pack, book = _base()

    def run(working_day: Any) -> Replay:
        return replay(facts, [pack], book, through=date(2025, 12, 31), working_day=working_day)

    plain = run(calendar.working_day)
    closed = run(lambda d: d != date(2025, 9, 23) and calendar.working_day(d))
    christmas = run(lambda d: d == date(2025, 12, 25) or calendar.working_day(d))
    assert (closed.lines, closed.charges, closed.statuses) == (
        plain.lines,
        plain.charges,
        plain.statuses,
    )
    assert closed.inputs_hash != plain.inputs_hash
    assert christmas.inputs_hash == plain.inputs_hash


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
    none pays the arrears by the last day, « regularised » when all do. Lists keep duplicates. More
    readings than an acceleration's probe budget: undetermined, whatever they give (review round 1,
    PERF-1; round 2: the budget is each acceleration's)."""
    planned = 1
    for _a, days in amounts:
        if min(days) <= L:
            planned *= 1 + len(days)
    if planned > readings.PROBE_BUDGET:
        return readings.UNDETERMINED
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


def _moved(n: int) -> list[CashEvent]:
    """One payment taken back `n` times, each time allocated again."""
    return [
        CashEvent(
            f"A{k}",
            date(2025, 9, 20),
            100,
            payment_id="PAY",
            undone_on=date(2025, 9, 21) + timedelta(days=k),
            returned_on=date(2025, 9, 20),
            order=str(k),
        )
        for k in range(n)
    ] + [CashEvent("A9", date(2025, 9, 20), 100, payment_id="PAY", order="9")]


def test_three_moves_are_read_four_are_not() -> None:
    """Review round 1 (UI-14, E10): the bound is « more than three » moves (founder question 15)."""
    assert readings.moved(readings.moves(_moved(3))["PAY"]) == [
        date(2025, 9, 21),
        date(2025, 9, 22),
        date(2025, 9, 23),
    ]
    assert readings.uncertain(_moved(3), (), L, several_loans=False) == []
    assert readings.uncertain(_moved(4), (), L, several_loans=False) == readings.Outcome(
        readings.UNDETERMINED, detail="payment_moves_beyond_three:2025-09-20"
    )


def test_a_payment_taken_back_and_pending_is_one_input() -> None:
    """Review round 1 (ENG-4): a payment désimputé is again money pending on the file (matched,
    `allocation_reversed`): one money, read once — rejected, or allocated at each of its dates —
    with one token, and counted once toward the bound."""
    taken = CashEvent(
        "AL",
        date(2025, 9, 20),
        50000,
        payment_id="PAY",
        undone_on=date(2025, 9, 28),
        returned_on=date(2025, 9, 20),
    )
    pending = PendingMoney("PAY", "matched", 50000, date(2025, 9, 20))
    found = readings.uncertain([taken], [pending], L, several_loans=False)
    assert isinstance(found, list)
    assert [u.token for u in found] == ["payment_taken_back:2025-09-20"]
    ways = list(readings.readings([taken], found))
    assert [sorted(c.id for c in w if c.returned_on is None) for w in ways] == [
        [],
        ["pending:PAY:2025-09-20"],
    ]
    # counted once toward the bound: it and two more are three inputs, read; three more are four
    others = [PendingMoney(f"P{k}", "matched", 1, date(2025, 9, 21)) for k in range(3)]
    found = readings.uncertain([taken], [pending, *others[:2]], L, several_loans=False)
    assert isinstance(found, list) and len(found) == readings.BOUND
    assert readings.uncertain([taken], [pending, *others], L, several_loans=False) == (
        readings.Outcome(readings.UNDETERMINED, detail="payments_beyond_three:4")
    )


def _counting(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """The probe replays made, counted."""
    calls: list[int] = []
    real = replay_module._Run._probe

    def counting(self: Any, *args: Any, **kwargs: Any) -> tuple[frozenset[str], date | None]:
        calls.append(1)
        return real(self, *args, **kwargs)

    monkeypatch.setattr(replay_module._Run, "_probe", counting)
    return calls


def test_each_acceleration_s_probe_replays_are_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    """Review round 1 (PERF-1), round 2: an acceleration is read through at most `PROBE_BUDGET`
    probe replays a night; one whose readings would exceed it is not counted (claims less), and no
    replay is made for it: two money pending at both their dates (9 readings, none paying #39)
    count, through nine replays; three (27), or one with two transfers straddling the last day
    (3 by 2 by 2 = 12), do not."""
    facts, _p, _b = _base()
    calls = _counting(monkeypatch)
    money = [
        PendingMoney(f"P{k}", "matched", 10000, date(2025, 9, 20 + k), date(2025, 9, 17 + k))
        for k in range(3)
    ]
    two = _run(dataclasses.replace(facts, pending=tuple(money[:2])))
    assert len(calls) == readings.PROBE_BUDGET == 9
    assert not _statuses(two, "acceleration_undetermined") and two.charges
    calls.clear()
    three = _run(dataclasses.replace(facts, pending=tuple(money)))
    assert calls == []
    assert _statuses(three, "acceleration_undetermined") == [
        (ITEM, "contractual_indemnity", "readings_beyond_budget:27"),
        (ITEM, "late_interest", "readings_beyond_budget:27"),
    ]
    assert not three.charges
    # each money pending by the delay may change it: its note names the loan (UI-7; review round
    # 4, mutant R4-M16: the delay's last day returned with the bound's outcome)
    assert sorted((n.item_id, n.detail) for n in three.notes if n.code == "payment_pending") == [
        (ITEM, f"matched:P{k}") for k in range(3)
    ]
    straddling = tuple(
        CashEvent(
            f"T{k}", date(2025, 9, 22), 1000, booking=date(2025, 9, 24), value=date(2025, 9, 22)
        )
        for k in range(2)
    )
    twelve = _run(dataclasses.replace(facts, cash=straddling, pending=tuple(money[:1])))
    assert calls == []
    assert _statuses(twelve, "acceleration_undetermined") == [
        (ITEM, "contractual_indemnity", "readings_beyond_budget:12"),
        (ITEM, "late_interest", "readings_beyond_budget:12"),
    ]


def test_another_acceleration_s_readings_never_spend_this_one_s_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Review round 2: the budget is each acceleration's, never the file's. Ten loans each read
    once: ten probe replays, every acceleration counted (on d060f11 the tenth was
    `readings_beyond_budget:1`); two loans sharing three transfers that straddle both delays' last
    day: eight readings each, both counted."""
    calls = _counting(monkeypatch)
    ten = golden.run_case(CASES / "pack-ten-loans.yaml")
    assert ten.diffs == []
    assert len(calls) == 10
    assert [s for s in ten.result.statuses if s.state == "blocked"] == []
    assert len(ten.result.charges) == 10
    calls.clear()
    two = golden.run_case(CASES / "pack-two-loans-straddling-transfers.yaml")
    assert two.diffs == []
    assert len(calls) == 2 * 8
    assert [s for s in two.result.statuses if s.state == "blocked"] == []


def test_the_other_notices_read_share_the_acceleration_s_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Review round 5 (new:other-notice-delay-default-claims-more): the readings of another notice
    whose delay ran past the acceleration's notice's (MED-3, received 2025-09-20 with 5 days: last
    day 2025-09-25, after MED-2's 2025-09-23) are the acceleration's too, within its nine probe
    replays a night (founder question 29). M1 (1 cent, booked 2025-09-22, valued 2025-09-21) is
    read three ways in MED-2's delay; with M2 (2025-09-24), six in MED-3's: nine, every one leaving
    #39 unpaid — counted. With M3 (2025-09-25) MED-3's would be twelve: fifteen in all, beyond the
    budget — not counted (claims less), MED-3's never replayed, its money naming the loan."""
    facts, _p, _b = _base()
    med3 = _notice("MED-3", "2025-09-20", 5)
    money = [
        PendingMoney("M1", "matched", 1, date(2025, 9, 22), date(2025, 9, 21)),
        PendingMoney("M2", "matched", 1, date(2025, 9, 24)),
        PendingMoney("M3", "matched", 1, date(2025, 9, 25)),
    ]
    calls = _counting(monkeypatch)
    nine = _run(dataclasses.replace(facts, events=(*facts.events, med3), pending=tuple(money[:2])))
    assert len(calls) == readings.PROBE_BUDGET == 9
    assert not _statuses(nine, "acceleration_undetermined") and nine.charges
    calls.clear()
    beyond = _run(dataclasses.replace(facts, events=(*facts.events, med3), pending=tuple(money)))
    assert len(calls) == 3  # MED-2's readings only
    detail = "readings_beyond_budget:15,other_notice:2025-09-20:2025-09-25"
    assert _statuses(beyond, "acceleration_undetermined") == [
        (ITEM, "contractual_indemnity", detail),
        (ITEM, "late_interest", detail),
    ]
    assert not beyond.charges
    assert sorted((n.item_id, n.detail) for n in beyond.notes if n.code == "payment_pending") == [
        (ITEM, f"matched:M{k}") for k in (1, 2, 3)
    ]
    # two other notices: the second's readings count what the first's spent (round 5 mutant R5-12)
    # — MED-2's 1, MED-3's 4 (M2, M3), MED-4's (received 2025-09-21 with 6 days: Saturday
    # 2025-09-27, extended to Monday 2025-09-29) 8 (M2, M3, M4): 13, MED-4 never replayed
    calls.clear()
    med4 = _notice("MED-4", "2025-09-21", 6)
    money = [PendingMoney(f"M{k}", "matched", 1, date(2025, 9, 22 + k)) for k in (2, 3, 4)]
    events = (*facts.events, med3, med4)
    two = _run(dataclasses.replace(facts, events=events, pending=tuple(money)))
    assert len(calls) == 1 + 4
    detail = "readings_beyond_budget:13,other_notice:2025-09-21:2025-09-29"
    assert _statuses(two, "acceleration_undetermined") == [
        (ITEM, "contractual_indemnity", detail),
        (ITEM, "late_interest", detail),
    ]


def test_of_two_other_notices_read_both_ways_the_first_is_named() -> None:
    """Review round 5 (mutant R5-20): PAY (925,35 €, pending, 2025-09-24) falls inside the delays of
    MED-3 (to 2025-09-25) and MED-4 (received 2025-09-21 with 6 days: to Monday 2025-09-29), both
    after MED-2's (to 2025-09-23): each read both ways; the acceleration is undetermined by the
    first, in the order of their last days, and PAY, dated by it, may change it."""
    facts, _p, _b = _base()
    events = (*facts.events, _notice("MED-3", "2025-09-20", 5), _notice("MED-4", "2025-09-21", 6))
    pay = PendingMoney("PAY", "matched", ARREARS, date(2025, 9, 24))
    result = _run(dataclasses.replace(facts, events=events, pending=(pay,)))
    detail = "payment_pending:2025-09-24:matched,other_notice:2025-09-20:2025-09-25"
    assert _statuses(result, "acceleration_undetermined") == [
        (ITEM, "contractual_indemnity", detail),
        (ITEM, "late_interest", detail),
    ]
    assert [(n.item_id, n.detail) for n in result.notes if n.code == "payment_pending"] == [
        (ITEM, "matched:PAY")
    ]


def test_a_move_another_notice_reads_is_said() -> None:
    """Review round 5 (mutant R5-16): a payment moved between the acceleration's notice's last day
    (2025-09-23) and that of another notice read for it (MED-3, received 2025-09-20 with 5 days:
    2025-09-25) is read by the other notice's readings — and said (`payment_moved`, UI-8), as one
    the acceleration's own notice reads; 1 cent, it leaves #39 unpaid: counted."""
    facts, _p, _b = _base()
    moved = (
        CashEvent(
            "A0",
            date(2025, 9, 24),
            1,
            payment_id="PAY",
            undone_on=date(2025, 9, 24),
            returned_on=date(2025, 9, 24),
            order="0",
        ),
        CashEvent("A9", date(2025, 9, 24), 1, payment_id="PAY", order="9"),
    )
    med3 = _notice("MED-3", "2025-09-20", 5)
    result = _run(dataclasses.replace(facts, events=(*facts.events, med3), cash=moved))
    assert result.charges and not [s for s in result.statuses if s.state == "blocked"]
    assert [(n.date, n.detail) for n in result.notes if n.code == "payment_moved"] == [
        (date(2025, 9, 24), "2025-09-24")
    ]
    # without MED-3 nothing reads the move: no note
    alone = _run(dataclasses.replace(facts, cash=moved))
    assert [n for n in alone.notes if n.code == "payment_moved"] == []


def test_an_acceleration_s_own_notice_decides_first(monkeypatch: pytest.MonkeyPatch) -> None:
    """Review round 5: another notice is read only when the acceleration's own notice was left
    without effect in every reading — regularised on it (pack-regularised: VIR-R pays #39 inside
    MED-2's delay) or undetermined, the acceleration is not counted whatever the other notice
    (MED-3, received 2025-09-22 with 5 days, its delay running past MED-2's, complied with too):
    said on its own notice, one probe replay."""
    facts, _p, _b = _regularised()
    calls = _counting(monkeypatch)
    med3 = _notice("MED-3", "2025-09-22", 5)
    result = _run(dataclasses.replace(facts, events=(*facts.events, med3)))
    assert len(calls) == 1
    assert [
        (n.code, n.date, n.detail) for n in result.notes if n.code.endswith("_regularised")
    ] == [("acceleration_regularised", date(2025, 9, 23), "2025-09-15")]
    assert [p.seq for p in result.schedule_interest] == [39, 40, 41, 42]


def test_the_extension_of_another_notice_read_is_said() -> None:
    """Review round 5: the delay of another notice an acceleration's decision read (MED-3,
    received Friday 2025-09-19 with 8 days: Saturday 2025-09-27, extended to Monday 2025-09-29 —
    C. proc. civ. 642 by analogy, OQ-109) is said extended, as the acceleration's own notice's;
    left without effect (nothing paid), it lets the acceleration of 2025-09-30 count."""
    facts, _p, _b = _base()
    med3 = _notice("MED-3", "2025-09-19", 8)
    result = _run(dataclasses.replace(facts, events=(*facts.events, med3)))
    assert result.charges and not [s for s in result.statuses if s.state == "blocked"]
    assert [(n.date, n.detail) for n in result.notes if n.code == "notice_delay_extended"] == [
        (date(2025, 9, 29), "2025-09-19:2025-09-27")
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


@settings(max_examples=30, deadline=None)
@given(st.integers(min_value=1, max_value=4_000_000))
def test_a_payment_after_a_delay_ended_before_our_start_never_decides(amount: int) -> None:
    """Review round 1 (ENG-2): the delay ended (2025-09-23) before our servicing start
    (2025-10-15) and the opening shows none of the notice's arrears: whatever we were paid after the
    delay's last day, the acceleration stays undetermined — paying more never turns it into
    counted (brief B2: a payment before our start is read at its own date)."""
    case = golden.read_case(CASES / "pack-notice-before-start-undetermined.yaml")
    pay = CashEvent("VIR-X", date(2025, 10, 1), amount)
    result = replay(
        dataclasses.replace(case.facts, cash=(pay,)),
        [golden.pack_for(case)],
        golden.book_for(case),
        through=case.as_of,
    )
    # review round 7: nothing due at the receipt is one of the readings too (the seller's payments)
    detail = "before_servicing_start:2025-09-23,nothing_due:2025-09-15:2025-09-15:paid_or_unpaid"
    assert _statuses(result, "acceleration_undetermined") == [
        (ITEM, "contractual_indemnity", detail),
        (ITEM, "late_interest", detail),
    ]
    assert not result.charges
    assert not [x for x in result.lines if x.component == "late_interest"]


# -- superseded accelerations (review round 2) ----------------------------------------------------


def _since(result: Replay, reason: str) -> list[tuple[str | None, date | None, str]]:
    return sorted(
        {(s.component, s.since, s.detail) for s in result.statuses if s.reason == reason},
        key=lambda x: (x[0] or "", x[1] or date.min, x[2]),
    )


def _regularised() -> tuple[Facts, Any, Any]:
    """pack-regularised: #39 paid on 2025-09-20 inside MED-2's delay (to 2025-09-23), DT-2 of
    2025-09-30 regularised; the loan runs on its schedule."""
    case = golden.read_case(CASES / "pack-regularised.yaml")
    return case.facts, golden.pack_for(case), golden.book_for(case)


def test_every_acceleration_neither_decided_nor_superseded_is_said_by_its_date() -> None:
    """Review round 2: with no acceleration decided on its notice, each recorded one not justified
    ends the schedule at the earliest (claims less) and each is a status of its own, named by its
    date — ops's premature one of 2025-09-19 and one resting on no notice of 2025-11-20."""
    facts, pack, book = _base()
    events = [e for e in facts.events if e.kind != "acceleration"]
    early = _acc("MED-2", date(2025, 9, 19), "DT-1")
    late = _acc(None, date(2025, 11, 20), "DT-3")
    result = replay(
        dataclasses.replace(facts, events=(*events, early, late)),
        [pack],
        book,
        through=date(2025, 12, 31),
    )
    assert _since(result, "acceleration_not_justified") == [
        ("contractual_indemnity", date(2025, 9, 19), "delay_not_expired:2025-09-15:2025-09-23"),
        ("contractual_indemnity", date(2025, 11, 20), "no_notice"),
        ("late_interest", date(2025, 9, 19), "delay_not_expired:2025-09-15:2025-09-23"),
        ("late_interest", date(2025, 11, 20), "no_notice"),
    ]
    assert [p.seq for p in result.schedule_interest] == [39]  # ends at the earliest


def test_a_tape_acceleration_is_superseded_or_said() -> None:
    """Review round 2: an acceleration known from the seller's tape only is never read; before an
    acceleration the file decided on its notice it is superseded (the loan runs on its schedule),
    after it it ends the schedule and is said (`acceleration_missing`, « à enregistrer avec sa
    pièce »). Review round 3 (new:tape-acceleration-superseded-unsaid): a superseded one is said
    too — a note naming it and the acceleration that supersedes it, « à vérifier » (OQ-106: the
    engine judges no waiver); (new:same-day-supersession-by-id) one dated the day of ours is that
    acceleration, recorded with its document as the card asks: it adds nothing, whatever the ids."""
    facts, pack, book = _regularised()

    def run(day: date, tid: str = "DT-T") -> Replay:
        tape = Event(tid, "acceleration", day, None, {}, source="tape")
        return replay(
            dataclasses.replace(facts, events=(*facts.events, tape)),
            [pack],
            book,
            through=date(2025, 12, 31),
        )

    def superseded(result: Replay) -> list[tuple[date | None, str]]:
        code = "tape_acceleration_superseded"
        return [(n.date, n.detail) for n in result.notes if n.code == code]

    before = run(date(2025, 9, 25))
    assert [s for s in before.statuses if s.state == "blocked"] == []
    assert [p.seq for p in before.schedule_interest] == [39, 40, 41, 42]
    assert superseded(before) == [(date(2025, 9, 25), "2025-09-30")]
    for tid in ("DT-1", "DT-3"):  # the tape's id sorts before DT-2's, then after it
        same = run(date(2025, 9, 30), tid)
        assert [s for s in same.statuses if s.state == "blocked"] == [], tid
        assert [p.seq for p in same.schedule_interest] == [39, 40, 41, 42], tid
        assert superseded(same) == [], tid
    after = run(date(2025, 11, 20))
    assert superseded(after) == []
    assert _since(after, "acceleration_missing") == [
        ("contractual_indemnity", None, ""),
        ("late_interest", None, ""),
    ]
    assert [p.seq for p in after.schedule_interest] == [39, 40, 41]


def test_an_acceleration_after_the_file_is_hors_calcul_is_not_read() -> None:
    """Review round 2: from the day a file is hors calcul nothing is computed, so no acceleration
    dated then — ours or the tape's — is read or said: pack-l622-28-liquidation (the liquidation of
    2026-03-01) without its acceleration of 2025-09-30, and one recorded on 2026-03-10 instead —
    the file is hors calcul, never blocked by it, and its figures are those without it."""
    case = golden.read_case(CASES / "pack-l622-28-liquidation.yaml")
    events = tuple(e for e in case.facts.events if e.kind != "acceleration")

    def run(*extra: Event) -> Replay:
        return replay(
            dataclasses.replace(case.facts, events=(*events, *extra)),
            [golden.pack_for(case)],
            golden.book_for(case),
            through=case.as_of,
        )

    plain = run()
    # review round 3 (surviving mutant X05): the liquidation's own day included
    for day in (date(2026, 3, 1), date(2026, 3, 10)):
        for source in ("ops", "tape"):
            later = Event("DT-L", "acceleration", day, None, {}, source=source)
            result = run(later)
            assert [(s.state, s.reason) for s in result.statuses] == [
                ("hors_calcul", "collective_proceeding_opened")
            ], (day, source)
            assert result.totals() == plain.totals(), (day, source)


def test_no_extension_note_for_a_notice_whose_delay_the_cause_never_read() -> None:
    """Review round 3 (surviving mutant X17): the extension note (`notice_delay_extended`, OQ-109)
    is the delay the decision read — the acceleration's own notice's when its delay had not expired,
    or the later notice that defeats it. A notice from the seller's tape is never read
    (`notice_from_tape`): its 5 days from Monday 2025-09-15 end on Saturday 2025-09-20, and no note
    says it was extended."""
    facts, _p, _b = _base()
    tape = _notice("MED-2", "2025-09-15", 5, source="tape")
    events = (*(e for e in facts.events if e.kind != "formal_notice"), tape)
    result = _run(dataclasses.replace(facts, events=events))
    assert _statuses(result, "acceleration_not_justified") == [
        (ITEM, "contractual_indemnity", "notice_from_tape"),
        (ITEM, "late_interest", "notice_from_tape"),
    ]
    assert [n for n in result.notes if n.code == "notice_delay_extended"] == []
    # the same notice recorded with its document is read, and its extension said
    ours = dataclasses.replace(tape, source="ops")
    events = (*(e for e in facts.events if e.kind != "formal_notice"), ours)
    read = _run(dataclasses.replace(facts, events=events))
    assert [(n.date, n.detail) for n in read.notes if n.code == "notice_delay_extended"] == [
        (date(2025, 9, 22), "2025-09-15:2025-09-20")
    ]


def test_another_loan_s_accelerations_superseded_in_a_reading_are_the_file_s() -> None:
    """Review round 4 (new:superseded-in-reading-past-a-final-one): in a reading of an acceleration
    dated `day`, another loan's accelerations are superseded when dated before its first one
    justified by its notice dated on or after `day` — that one the file decides, and when the
    reading reaches it, it is dated by our start, so its delay ended before it: counted or
    undetermined, final, the loan's later ones never read — else before its last justified one
    (all decided before `day`, the latest supersedes); the tape's matched by one of ours always
    (goldens `pack-two-loans-before-start-other-final`, `-same-day-before-start-payment`)."""
    d = date(2025, 9, 1)
    st = replay_module._Loan(
        recorded=[(d, "X0"), (d + timedelta(5), "J1"), (d + timedelta(9), "X1")],
        justified=[(d + timedelta(5), "J1")],
        matched=("T0",),
    )
    st.recorded += [(d + timedelta(20), "J2")]
    st.justified += [(d + timedelta(20), "J2")]
    assert st.superseded_in_reading(d) == ("T0", "X0")  # J1, the first on or after the day
    assert st.superseded_in_reading(d + timedelta(5)) == ("T0", "X0")  # J1, of the reading's day
    assert st.superseded_in_reading(d + timedelta(6)) == ("T0", "X0", "J1", "X1")  # J2
    assert st.superseded_in_reading(d + timedelta(30)) == ("T0", "X0", "J1", "X1")  # the last, J2
    assert replay_module._Loan(matched=("T0",)).superseded_in_reading(d) == ("T0",)


# -- one day's accelerations of a loan (review round 4) -------------------------------------------


def _two_on_one_day(case: str, first: str, *pending: PendingMoney) -> Replay:
    """`case`'s facts with MED-1 (received 2025-09-11, 8 days: last day 2025-09-19) beside MED-2
    (received 2025-09-15, 8 days: last day 2025-09-23) and two accelerations of 2025-09-30, one on
    each; `first` names the notice whose acceleration's id sorts first."""
    found = golden.read_case(CASES / case)
    med1 = _notice("MED-1", "2025-09-11", 8)
    ids = (
        {"MED-1": "DT-A", "MED-2": "DT-B"}
        if first == "MED-1"
        else {"MED-1": "DT-B", "MED-2": "DT-A"}
    )
    events = (
        *(e for e in found.facts.events if e.kind != "acceleration"),
        med1,
        *(_acc(n, date(2025, 9, 30), ids[n]) for n in ("MED-1", "MED-2")),
    )
    facts = dataclasses.replace(found.facts, events=events, pending=pending or found.facts.pending)
    return replay(facts, [golden.pack_for(found)], golden.book_for(found), through=found.as_of)


def _said(result: Replay) -> tuple[list[Any], list[Any], dict[str, int]]:
    """What a replay says and claims, whatever the order of its lists."""
    statuses = sorted(
        (s.state, s.reason, s.item_id or "", s.component or "", s.since or date.min, s.detail)
        for s in result.statuses
    )
    notes = sorted(
        (n.code, n.item_id or "", n.component or "", n.date or date.min, n.detail)
        for n in result.notes
    )
    return statuses, notes, result.totals()


def test_one_day_s_accelerations_of_a_loan_are_decided_whatever_their_ids() -> None:
    """Review round 4 (new:same-day-decision-order-by-id): a loan's accelerations of one day are
    each read, whatever their ids (on 7f61f42 the first final one by id stopped the others): the
    loan's acceleration that day counts when one counts (whichever way the others go, the loan is
    accelerated that day: pack-same-day-two-notices); else it is undetermined when one is, each
    said with what decides it, and the money pending by any of their delays may change it; else
    each regularised one is said. One regularised beside a counted or undetermined one is not
    said: « le prêt continue selon son tableau » would be false that day.

    Review round 5 (new:other-notice-delay-default-claims-more): MED-2's delay ran past MED-1's,
    so the acceleration on MED-1 counts only when MED-2 too was left without effect (OQ-106's
    conservative default) — deliberately changed: on 045af94 the first two pairs below counted
    (20 961,50 € and 19 974,50 €)."""
    # MED-1's delay ends before PAY-1 (2025-09-20): MED-1 unpaid in every reading, but MED-2's
    # holds PAY-1 — DT on MED-1 undetermined by MED-2's delay, DT on MED-2 by its own
    runs = [_two_on_one_day("pack-pending-matched.yaml", f) for f in ("MED-1", "MED-2")]
    assert _said(runs[0]) == _said(runs[1])
    own, by_other = (
        "payment_pending:2025-09-20:matched",
        "payment_pending:2025-09-20:matched,other_notice:2025-09-15:2025-09-23",
    )
    assert _since(runs[0], "acceleration_undetermined") == [
        ("contractual_indemnity", date(2025, 9, 30), own),
        ("contractual_indemnity", date(2025, 9, 30), by_other),
        ("late_interest", date(2025, 9, 30), own),
        ("late_interest", date(2025, 9, 30), by_other),
    ]
    assert not runs[0].charges and runs[0].totals()["total"] == 1962893
    assert [(n.item_id, n.detail) for n in runs[0].notes if n.code == "payment_pending"] == [
        (ITEM, "matched:PAY-1")
    ]
    # PAY-0 (2025-09-18) in both delays, PAY-1 (2025-09-20) in MED-2's only: both undetermined
    money = (
        PendingMoney("PAY-0", "matched", ARREARS, date(2025, 9, 18)),
        PendingMoney("PAY-1", "matched", ARREARS, date(2025, 9, 20)),
    )
    runs = [_two_on_one_day("pack-pending-matched.yaml", f, *money) for f in ("MED-1", "MED-2")]
    assert _said(runs[0]) == _said(runs[1])
    one, both = (
        "payment_pending:2025-09-18:matched",
        ("payment_pending:2025-09-18:matched,payment_pending:2025-09-20:matched"),
    )
    assert _since(runs[0], "acceleration_undetermined") == [
        ("contractual_indemnity", date(2025, 9, 30), one),
        ("contractual_indemnity", date(2025, 9, 30), both),
        ("late_interest", date(2025, 9, 30), one),
        ("late_interest", date(2025, 9, 30), both),
    ]
    # review round 5 (surviving mutant V02): in the order of their details, whatever the ids —
    # the summary stores the reasons in that order
    for run in runs:
        assert [s.detail for s in run.statuses if s.component == "late_interest"] == [one, both]
    assert sorted((n.item_id, n.detail) for n in runs[0].notes if n.code == "payment_pending") == [
        (ITEM, "matched:PAY-0"),
        (ITEM, "matched:PAY-1"),
    ]
    # VIR-R (2025-09-20) pays #39 in MED-2's delay, not in MED-1's: MED-2 complied with, neither
    # counts (the verifier's probe q1; round 5) — each said, the loan on its schedule
    runs = [_two_on_one_day("pack-regularised.yaml", f) for f in ("MED-1", "MED-2")]
    assert _said(runs[0]) == _said(runs[1])
    statuses, notes, totals = _said(runs[0])
    assert statuses == [] and not runs[0].charges and totals["total"] == 1889092
    assert [(n[0], n[3], n[4]) for n in notes if n[0].endswith("_regularised")] == [
        ("acceleration_regularised", date(2025, 9, 23), "2025-09-15"),
        ("other_notice_regularised", date(2025, 9, 23), "2025-09-15:2025-09-11"),
    ]
    assert [p.seq for p in runs[0].schedule_interest] == [39, 40, 41, 42]
    # PAY-0 (2025-09-18) pending in both delays: MED-1's (to 2025-09-19) reads #39 unpaid without
    # it, paid with it — undetermined; MED-2's (to 2025-09-23) reads it paid either way (VIR-R of
    # 2025-09-20) — regularised. The loan is undetermined, MED-2's not said (review round 4,
    # mutant R4-M21: regularised beside an undetermined one)
    pay0 = PendingMoney("PAY-0", "matched", ARREARS, date(2025, 9, 18))
    runs = [_two_on_one_day("pack-regularised.yaml", f, pay0) for f in ("MED-1", "MED-2")]
    assert _said(runs[0]) == _said(runs[1])
    assert _since(runs[0], "acceleration_undetermined") == [
        ("contractual_indemnity", date(2025, 9, 30), "payment_pending:2025-09-18:matched"),
        ("late_interest", date(2025, 9, 30), "payment_pending:2025-09-18:matched"),
    ]
    assert not runs[0].charges
    assert [n for n in runs[0].notes if n.code == "acceleration_regularised"] == []
    assert [(n.item_id, n.detail) for n in runs[0].notes if n.code == "payment_pending"] == [
        (ITEM, "matched:PAY-0")
    ]
    assert [p.seq for p in runs[0].schedule_interest] == [39]


def test_one_day_s_accelerations_all_regularised_are_each_said() -> None:
    """Review round 4: a loan's accelerations of one day, each regularised within its notice's
    delay (VIR-R of 2025-09-20 pays #39 before the delays of MED-1, received 2025-09-14, and
    MED-2 end), are each said by their notice, and the loan runs on its schedule."""
    found = golden.read_case(CASES / "pack-regularised.yaml")
    events = (
        *found.facts.events,
        _notice("MED-1", "2025-09-14", 8),
        _acc("MED-1", date(2025, 9, 30), "DT-1"),
    )
    facts = dataclasses.replace(found.facts, events=events)
    result = replay(facts, [golden.pack_for(found)], golden.book_for(found), through=found.as_of)
    assert [s for s in result.statuses if s.state == "blocked"] == []
    assert sorted(
        (n.date, n.detail) for n in result.notes if n.code == "acceleration_regularised"
    ) == [
        (date(2025, 9, 22), "2025-09-14"),
        (date(2025, 9, 23), "2025-09-15"),
    ]
    assert [p.seq for p in result.schedule_interest] == [39, 40, 41, 42]


_receipts = st.dates(min_value=date(2025, 9, 1), max_value=date(2025, 9, 25))


@settings(max_examples=40, deadline=None)
@given(
    st.lists(st.tuples(_receipts, st.integers(min_value=1, max_value=10)), min_size=2, max_size=2),
    st.lists(
        st.tuples(st.integers(min_value=1, max_value=120000), _days),
        min_size=0,
        max_size=2,
    ),
)
def test_one_day_s_accelerations_never_depend_on_their_ids(
    notices: list[tuple[date, int]], money: list[tuple[int, date]]
) -> None:
    """Review round 4: whatever the notices (their receipts and delays) and the money pending, the
    figures and every statement of two accelerations of one day are those of the ids swapped."""
    found = golden.read_case(CASES / "pack-pending-matched.yaml")
    meds = [_notice(f"MED-{k}", r.isoformat(), days) for k, (r, days) in enumerate(notices)]
    pending = tuple(PendingMoney(f"P{k}", "matched", a, d) for k, (a, d) in enumerate(money))

    def run(ids: Sequence[str]) -> Replay:
        accs = [_acc(m.id, date(2025, 9, 30), i) for m, i in zip(meds, ids, strict=True)]
        facts = dataclasses.replace(found.facts, events=(*meds, *accs), pending=pending)
        return replay(facts, [golden.pack_for(found)], golden.book_for(found), through=found.as_of)

    a, b = run(("DT-A", "DT-B")), run(("DT-B", "DT-A"))
    assert _said(a) == _said(b)
    assert (a.lines, a.charges, a.schedule_interest) == (b.lines, b.charges, b.schedule_interest)


def test_no_loan_golden_case_depends_on_its_accelerations_ids() -> None:
    """Review round 4 (new:same-day-decision-order-by-id): every professional-loan golden case
    with two accelerations or more says and claims the same with their ids renamed to sort the
    other way round — a loan's accelerations of one day are decided together, and what a reading
    reads of another loan's acceleration of its day never depends on which loan is decided first
    (`docs/design/m3b-3-plan.md` §5.2). On 7f61f42, `pack-same-day-two-notices` gave 19 628,93 €
    « bloqué » with its ids and 20 961,50 € with them swapped."""
    checked = 0
    for path in sorted(CASES.glob("*.yaml")):
        if path.name == golden.SIGNOFF:
            continue
        case = golden.read_case(path)
        ids = sorted(e.id for e in case.facts.events if e.kind == "acceleration")
        if len(ids) < 2:
            continue
        renamed = {old: f"Z{len(ids) - k:03d}" for k, old in enumerate(ids)}  # reversed order
        events = tuple(
            dataclasses.replace(e, id=renamed[e.id]) if e.id in renamed else e
            for e in case.facts.events
        )
        pack, book = [golden.pack_for(case)], golden.book_for(case)
        runs = [
            replay(facts, pack, book, through=case.as_of, conventions=case.conventions)
            for facts in (case.facts, dataclasses.replace(case.facts, events=events))
        ]
        a, b = runs
        assert _said(a) == _said(b), path.name
        assert (a.lines, a.charges, a.schedule_interest) == (
            b.lines,
            b.charges,
            b.schedule_interest,
        ), path.name
        checked += 1
    assert checked >= 30  # the loan cases with two accelerations or more (review round 4)


# -- EDC-2 ----------------------------------------------------------------------------------------


def test_an_outside_coverage_loan_never_blocks_the_file() -> None:
    """A loan the pack does not cover is never read: its acceleration, justified or not, blocks
    nothing (the replay iterates only the covered items; lens EDC-2). Review round 1 (LAW-5): on
    the committed pack, a loan's own contract date is its issue date — one of 2015 is outside the
    pack's coverage (ord. 2016-131 art. 9) even in a file dated 2022."""
    facts, pack, book = _base()
    old = "PRO-2015-1"
    facts = dataclasses.replace(
        facts,
        items=(
            *facts.items,
            dataclasses.replace(facts.items[0], id=old, issue_date=date(2015, 1, 10)),
        ),
        events=(
            *facts.events,
            Event("DT-OLD", "acceleration", date(2025, 9, 1), old, {}),
        ),
    )
    result = replay(facts, [pack], book, through=date(2026, 10, 31))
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


# -- review round 6 -------------------------------------------------------------------------------


def _sent(nid: str, sent: str, days: int | None, **extra: Any) -> Event:
    """A notice sent on `sent`, its receipt not recorded (the database dates it by its sending)."""
    details: dict[str, Any] = {"method": "lrar", "sent_on": sent}
    if days is not None:
        details["regularisation_days"] = days
    on = date.fromisoformat(sent)
    return Event(nid, "formal_notice", on, extra.pop("item", None), details, **extra)


VIR_R = CashEvent("VIR-R", date(2025, 9, 20), ARREARS)  # #39 in full


def _nothing(*events: Event, cash: tuple[CashEvent, ...] = ()) -> Replay:
    facts, _p, _b = _base()
    kept = [e for e in facts.events if e.kind not in ("formal_notice", "acceleration")]
    return _run(dataclasses.replace(facts, events=(*kept, *events), cash=cash))


MED_1 = _notice("MED-1", "2025-09-11", 8)  # last day 2025-09-19
DT_1 = _acc("MED-1", aid="DT-1")  # 2025-09-30
MED_2 = _notice("MED-2", "2025-09-15", 8)  # example 2's: to 2025-09-23
DT_2 = _acc("MED-2")


@pytest.mark.parametrize(
    ("events", "cash", "detail"),
    [
        # the verifier's p3: MED-1 left without effect; MED-X sent the day after its receipt with 30
        # days — received on any day, its delay runs past DT-1; never received, it is no notice
        ([MED_1, _sent("MED-X", "2025-09-12", 30), DT_1], (), "other_notice_no_receipt:2025-09-12"),
        # p1: 8 days and VIR-R on 2025-09-20 — complied with, nothing due, running, or no notice,
        # by its receipt
        (
            [MED_1, _sent("MED-X", "2025-09-12", 8), DT_1],
            (VIR_R,),
            "other_notice_no_receipt:2025-09-12",
        ),
        # sent after the acceleration (a recorded receipt after it with a delay defeats it: OQ-106)
        ([MED_2, _sent("MED-X", "2025-10-05", 8), DT_2], (), "other_notice_no_receipt:2025-10-05"),
        # a delay of 0 days still runs from its receipt
        ([MED_2, _sent("MED-X", "2025-10-05", 0), DT_2], (), "other_notice_no_receipt:2025-10-05"),
        # of two, the one sent first is named (ops record each receipt; the acceleration is read
        # again)
        (
            [MED_2, _sent("MED-Y", "2025-10-05", 8), _sent("MED-X", "2025-09-12", 8), DT_2],
            (),
            "other_notice_no_receipt:2025-09-12",
        ),
    ],
)
def test_another_notice_without_a_recorded_receipt_leaves_the_acceleration_undetermined(
    events: list[Event], cash: tuple[CashEvent, ...], detail: str
) -> None:
    """Review round 6 (new:other-notice-without-receipt-ignored): another notice of the loan,
    recorded with its document and stating a delay, whose receipt is not recorded is read both
    ways (brief B2): received, its delay may run on the acceleration's date (it then defeats it,
    `running_notice`) or end before it (`expired_notices` reads it); never received, it starts no
    delay. The readings differ whatever the acceleration's own notice gives, so the acceleration
    is not counted — undetermined, `other_notice_no_receipt:<sent>`, « à vérifier » (OQ-106,
    founder question 33) — until its receipt is recorded. On db8e2b7 such a notice was never read
    (counted: 20 961,50 €, 19 974,50 €)."""
    result = _nothing(*events, cash=cash)
    assert _statuses(result, "acceleration_undetermined") == [
        (ITEM, "contractual_indemnity", detail),
        (ITEM, "late_interest", detail),
    ]
    assert not result.charges
    assert [p.seq for p in result.schedule_interest] == [39]  # ends at the acceleration
    # its receipt recorded on its sending day: read as any notice of the loan (a cause, or read)
    unreceived = [e for e in events if rules.received_on(e) is None and e.kind == "formal_notice"]
    first = min(unreceived, key=lambda e: (e.date, e.id))
    received = dataclasses.replace(
        first, details={**first.details, "received_on": first.date.isoformat()}
    )
    relid = _nothing(*(received if e is first else e for e in events), cash=cash)
    assert detail not in {s.detail for s in relid.statuses}


def test_another_notice_without_a_recorded_receipt_beside_a_regularised_acceleration() -> None:
    """Review round 6: the acceleration's own notice complied with (pack-regularised: VIR-R pays #39
    inside MED-2's delay) — received late enough, the other notice's delay would run on the
    acceleration's date (not justified: the schedule ends there); never received, the loan runs on
    its schedule. The readings differ: undetermined, never « réglé » (on db8e2b7:
    `acceleration_regularised`, 18 890,92 €)."""
    facts, _p, _b = _regularised()
    other = _sent("MED-X", "2025-09-16", 10)
    result = _run(dataclasses.replace(facts, events=(*facts.events, other)))
    detail = "other_notice_no_receipt:2025-09-16"
    assert _statuses(result, "acceleration_undetermined") == [
        (ITEM, "contractual_indemnity", detail),
        (ITEM, "late_interest", detail),
    ]
    assert not [n for n in result.notes if n.code.endswith("_regularised")]
    assert [p.seq for p in result.schedule_interest] == [39]


@pytest.mark.parametrize(
    "other",
    [
        _sent("MED-X", "2025-09-12", None),  # no delay: it starts none, received or not
        _sent("MED-X", "2025-09-12", 30, source="tape"),  # the tape's starts nothing (D8)
        _sent("MED-X", "2025-09-12", 30, item="OTHER"),  # another loan's
    ],
)
def test_a_notice_without_a_recorded_receipt_that_no_reading_reads_changes_nothing(
    other: Event,
) -> None:
    facts, _p, _b = _base()
    result = _run(dataclasses.replace(facts, events=(*facts.events, other)))
    assert not [s for s in result.statuses if s.state == "blocked"]
    assert [c.amount_minor for c in result.charges] == [98145]
    # the acceleration's own notice without its receipt is the cause it always was
    own = _sent("MED-2", "2025-09-12", 8)
    events = [e for e in facts.events if e.id != "MED-2"]
    alone = _run(dataclasses.replace(facts, events=(*events, own)))
    assert {s.detail for s in alone.statuses if s.state == "blocked"} == {"no_receipt"}


def test_the_notice_without_a_recorded_receipt_named_is_the_first_sent() -> None:
    notice = _notice("N", "2025-09-15", 8)
    acc = _acc("N")
    events = [
        notice,
        _sent("NB", "2025-09-20", 8),
        _sent("NA", "2025-09-20", 8),
        _sent("NC", "2025-10-02", 8),
        _notice("NR", "2025-09-16", 3),  # received: never the unreceived one
        acc,
    ]
    found = rules.unreceived_notice(notice, events, REQUIRES, ITEM)
    assert found is not None and found.id == "NA"
    assert rules.sent_on(found) == date(2025, 9, 20)
    assert rules.unreceived_notice(notice, [notice, acc], REQUIRES, ITEM) is None


def _decided(result: Replay) -> list[tuple[str, date | None, str]]:
    return [
        (n.code, n.date, n.detail)
        for n in result.notes
        if n.code.endswith(("_regularised", "_nothing_due"))
    ]


def test_a_notice_received_when_nothing_was_due_is_never_said_paid() -> None:
    """Review round 6 (new:nothing-due-notice-said-paid): MED-0, received 2025-09-08 — before #39
    fell due (2025-09-10) — when no instalment was unpaid: its own acceleration, or another resting
    on a notice left without effect beside it, is not counted (the loan on its schedule; OQ-106's
    default, founder question 34), and the note says no instalment was unpaid at its receipt,
    never that its arrears were « réglé » — nothing was paid (on db8e2b7:
    `acceleration_regularised`, `other_notice_regularised`)."""
    med0 = _notice("MED-0", "2025-09-08", 15)  # last day 2025-09-23
    own = _nothing(med0, _acc("MED-0", aid="DT-0"))
    assert _decided(own) == [
        ("acceleration_nothing_due", date(2025, 9, 23), "2025-09-08:2025-09-08")
    ]
    assert not own.charges and not [s for s in own.statuses if s.state == "blocked"]
    med1 = _notice("MED-1", "2025-09-12", 8)  # Saturday 2025-09-20 → Monday 2025-09-22
    other = _nothing(med0, med1, _acc("MED-1", aid="DT-1"))
    assert _decided(other) == [
        ("other_notice_nothing_due", date(2025, 9, 23), "2025-09-08:2025-09-12:2025-09-08")
    ]
    assert [p.seq for p in other.schedule_interest] == [39, 40, 41, 42]


@pytest.mark.parametrize(
    ("received", "paid", "note"),
    [
        # the instalment due on the receipt day is the notice's: paid in the delay, « réglé »
        ("2025-09-10", date(2025, 9, 15), ("acceleration_regularised", "2025-09-10")),
        # a payment on the receipt day comes after it: the arrears were due at the receipt, paid
        ("2025-09-15", date(2025, 9, 15), ("acceleration_regularised", "2025-09-15")),
        # paid the day before the receipt: nothing was unpaid at it
        ("2025-09-15", date(2025, 9, 14), ("acceleration_nothing_due", "2025-09-15:2025-09-15")),
    ],
)
def test_what_was_due_at_the_receipt_is_read_before_that_day_s_payments(
    received: str, paid: date, note: tuple[str, str]
) -> None:
    """Review round 6: the arrears a notice claims are those unpaid at its receipt — the
    instalments due by that day included, that day's payments not yet read (the day order of design
    §8.2: schedule, then cash)."""
    notice = _notice("MED-2", received, 8)
    result = _nothing(notice, _acc("MED-2"), cash=(CashEvent("VIR", paid, ARREARS),))
    assert [(c, d) for c, _day, d in _decided(result)] == [note]


def test_readings_paid_in_one_and_nothing_due_in_another_are_undetermined() -> None:
    """Review round 6 (brief B2: a reason is stated only when every reading gives it): P, pending
    (925,35 €, 2025-09-12), allocated pays #39 before MED-2's receipt (2025-09-15) — nothing was
    unpaid at it; rejected, VIR-R (2025-09-20) pays #39 inside MED-2's delay — « réglé ». Not
    counted either way, but the readings give different reasons: undetermined, P named (on
    db8e2b7: `acceleration_regularised`, both readings « paid »)."""
    facts, _p, _b = _base()
    pending = (PendingMoney("P", "matched", ARREARS, date(2025, 9, 12)),)
    result = _run(dataclasses.replace(facts, cash=(VIR_R,), pending=pending))
    # review round 7: the reading finding nothing due named beside the one finding it paid
    detail = "payment_pending:2025-09-12:matched,nothing_due:2025-09-15:2025-09-15:paid"
    assert _statuses(result, "acceleration_undetermined") == [
        (ITEM, "contractual_indemnity", detail),
        (ITEM, "late_interest", detail),
    ]
    assert _decided(result) == []


def test_the_readings_name_a_reading_that_finds_nothing_due() -> None:
    """Review round 7 (new:undetermined-nothing-due-reading-worded-paid-or-not): a reading that
    finds no instalment unpaid at the receipt is named with the others' outcomes
    (`nothing_due:<receipt>:<the day read>:<paid | unpaid | paid_or_unpaid>`), so the card never
    says « réglé » for it; a reading the seller's figures leave open (its outcomes several, or
    `unknown`: the seller's payments before our start) adds `before_servicing_start`, and `unknown`
    may be any of the three. Readings that agree give their outcome, as before."""
    acc, last = date(2025, 9, 30), date(2025, 9, 23)
    got, start = date(2025, 9, 15), date(2025, 9, 1)
    paid, unpaid, none, unknown = (
        readings.PAID,
        readings.UNPAID,
        readings.NOTHING_DUE,
        readings.UNKNOWN,
    )

    def outcome(*found: set[str], read: date = got) -> readings.Outcome:
        return readings.combine([frozenset(f) for f in found], [], acc, last, got, read)

    assert outcome({paid}, {none}).detail == "nothing_due:2025-09-15:2025-09-15:paid"
    assert outcome({none}, {unpaid}).detail == "nothing_due:2025-09-15:2025-09-15:unpaid"
    assert outcome({unpaid}, {paid}, {none}).detail == (
        "nothing_due:2025-09-15:2025-09-15:paid_or_unpaid"
    )
    assert outcome({unpaid}, {paid}).detail == ""
    assert outcome({paid, none}, read=start).detail == (
        "before_servicing_start:2025-09-23,nothing_due:2025-09-15:2025-09-01:paid"
    )
    assert outcome({unpaid}, {unknown}).detail == (
        "before_servicing_start:2025-09-23,nothing_due:2025-09-15:2025-09-15:paid_or_unpaid"
    )
    assert outcome({unpaid, paid}).detail == "before_servicing_start:2025-09-23"
    assert outcome({unpaid}, {unpaid}) == readings.Outcome(readings.COUNTED, acc)
    assert outcome({paid}, {paid}) == readings.Outcome(readings.REGULARISED, last)
    assert outcome({none}, {none}) == readings.Outcome(readings.REGULARISED, last, nothing_due=True)
    assert all(
        outcome(*f).state == readings.UNDETERMINED
        for f in ([{paid}, {none}], [{unpaid, paid}], [{unknown}], [{none}, {unpaid}])
    )


START = date(2025, 8, 20)
C38, I38 = 85390, 7145  # #38 (2025-08-10): capital, contract interest


def _opened(*extra: Delta) -> tuple[Delta, ...]:
    """Example 2's opening at our start with #38's capital unpaid (the CRD after #37), and more."""
    return (Delta(ITEM, "principal", START, 1956047 + C38), *extra)


@pytest.mark.parametrize(
    ("received", "days", "interest", "detail", "note"),
    [
        # received 2025-08-14, after #38 fell due: the opening shows #38 unpaid at our start, so
        # something was due at the receipt; VIR (2025-08-22) pays it inside the delay — « réglé »
        ("2025-08-14", 15, I38, "", ("acceleration_regularised", "2025-08-14")),
        # received 2025-08-08, before #38 fell due: the only instalment unpaid at our start fell due
        # after the receipt — none due by the receipt was unpaid then (what the opening shows)
        ("2025-08-08", 15, 0, "", ("acceleration_nothing_due", "2025-08-08:2025-08-20")),
        # … but the opening's interest may be #38's or an older instalment's: the seller's payments
        # before our start decide which reason, though either is « not counted » (brief B2) —
        # review round 7: « nothing due » and « paid » named (`nothing_due:…:paid`)
        (
            "2025-08-08",
            15,
            I38,
            "before_servicing_start:2025-08-25,nothing_due:2025-08-08:2025-08-20:paid",
            None,
        ),
    ],
)
def test_a_notice_received_before_our_start_is_read_at_our_start(
    received: str, days: int, interest: int, detail: str, note: tuple[str, str] | None
) -> None:
    """Review round 6: received before our servicing start (2025-08-20), a notice's arrears are read
    in the opening — the instalments due after its receipt taken off (their capital; their interest
    both ways, the seller's or paid) —, before our payments of that day; whatever the delay's end
    finds, « réglé » is said only when some arrears due by the receipt were unpaid then."""
    facts, _p, _b = _base()
    extra = (Delta(ITEM, "contractual_interest", START, interest),) if interest else ()
    vir = CashEvent("VIR", date(2025, 8, 22), C38 + interest)
    result = replay_with(
        dataclasses.replace(facts, deltas=_opened(*extra), cash=(vir,)),
        _notice("MED-0", received, days),
        _acc("MED-0", aid="DT-0"),
    )
    if note is None:
        assert _statuses(result, "acceleration_undetermined") == [
            (ITEM, "contractual_indemnity", detail),
            (ITEM, "late_interest", detail),
        ]
        assert _decided(result) == []
    else:
        assert not [s for s in result.statuses if s.state == "blocked"]
        assert [(c, d) for c, _day, d in _decided(result)] == [note]


def test_a_correction_lowering_the_booked_interest_below_nothing_shares_none() -> None:
    """Review round 7 (this round's mutant R7-24d): the share of the contract interest booked by the
    day read that may be #38's (due after the receipt, before our start) is never below nothing — a
    correction of -20,00 € on 2025-08-21, with no interest in the opening, books none of it. MED-0
    (received 2025-08-08, before #38) found nothing unpaid at our start (#38's capital is due after
    its receipt; VIR pays it on 2025-08-22): not counted, never « unpaid » read through a share
    below nothing (undetermined)."""
    facts, _p, _b = _base()
    lowered = _opened(Delta(ITEM, "contractual_interest", date(2025, 8, 21), -2000, "adjustment"))
    result = replay_with(
        dataclasses.replace(
            facts, deltas=lowered, cash=(CashEvent("VIR", date(2025, 8, 22), C38),)
        ),
        _notice("MED-0", "2025-08-08", 15),
        _acc("MED-0", aid="DT-0"),
    )
    assert not [s for s in result.statuses if s.state == "blocked"]
    assert [(c, d) for c, _day, d in _decided(result)] == [
        ("acceleration_nothing_due", "2025-08-08:2025-08-20")
    ]


def test_a_notice_received_before_our_start_and_its_instalment_due_on_it() -> None:
    """Review round 6 (mutant R6-24): our start (2025-09-10) is #39's due day — its capital is due
    in the opening and its contract interest posted that day by the replay. MED-0, received
    2025-09-05, before #39 fell due: both are taken off what it found unpaid, so nothing was —
    never « réglé » (with #39's interest left in, the reading would say it was)."""
    facts, _p, _b = _base()
    start = date(2025, 9, 10)
    moved = dataclasses.replace(
        facts,
        servicing_start=start,
        deltas=(Delta(ITEM, "principal", start, 1956047),),
        owners=tuple(dataclasses.replace(o, start=start) for o in facts.owners),
        claim_policies=tuple(
            dataclasses.replace(c, effective_from=start) for c in facts.claim_policies
        ),
    )
    result = replay_with(moved, _notice("MED-0", "2025-09-05", 15), _acc("MED-0", aid="DT-0"))
    assert not [s for s in result.statuses if s.state == "blocked"]
    assert [(c, d) for c, _day, d in _decided(result)] == [
        ("acceleration_nothing_due", "2025-09-05:2025-09-10")
    ]


def test_another_notice_received_before_our_start_when_nothing_was_due() -> None:
    """Review round 6 (mutant R6-26): MED-0, received 2025-08-14 — before our start (2025-08-20) —
    with 40 days (to 2025-09-23), ran past MED-1's last day (2025-09-22, extended): read for DT-1.
    The opening shows no instalment due by its receipt unpaid at our start: the note says so, read
    at our start (« <its receipt>:<MED-1's receipt>:<our start> »)."""
    result = _nothing(
        _notice("MED-0", "2025-08-14", 40), _notice("MED-1", "2025-09-12", 8), _acc("MED-1")
    )
    assert _decided(result) == [
        ("other_notice_nothing_due", date(2025, 9, 23), "2025-08-14:2025-09-12:2025-08-20")
    ]


def replay_with(facts: Facts, *events: Event) -> Replay:
    kept = [e for e in facts.events if e.kind not in ("formal_notice", "acceleration")]
    return _run(dataclasses.replace(facts, events=(*kept, *events)))


def test_a_payment_returned_inside_the_delay_never_paid_the_notice_s_arrears() -> None:
    """Review round 6: VIR (2025-09-12) paid #39 before MED-2's receipt (2025-09-15) but came back
    on 2025-09-18, inside the delay: at the delay's end #39 is unpaid — the notice was left without
    effect, the acceleration counts (a payment returned never paid, as on the delay's last day)."""
    facts, _p, _b = _base()
    vir = CashEvent("VIR", date(2025, 9, 12), ARREARS, returned_on=date(2025, 9, 18))
    result = _run(dataclasses.replace(facts, cash=(vir,)))
    assert [c.amount_minor for c in result.charges] == [98145]
    assert _decided(result) == []


# -- the verifier's surviving mutants (review round 6, new:surviving-mutants-r5-verifier) ----------


def test_a_counted_acceleration_says_the_moves_its_own_delay_read() -> None:
    """W08 (`notes = []` once counted): a counted acceleration whose own delay holds a payment moved
    (1 cent, taken back and allocated again on 2025-09-20) says the move (`payment_moved`, UI-8), as
    one regularised or undetermined does."""
    facts, _p, _b = _base()
    moved = (
        CashEvent(
            "A0",
            date(2025, 9, 20),
            1,
            payment_id="PAY",
            undone_on=date(2025, 9, 20),
            returned_on=date(2025, 9, 20),
            order="0",
        ),
        CashEvent("A9", date(2025, 9, 20), 1, payment_id="PAY", order="9"),
    )
    result = _run(dataclasses.replace(facts, cash=moved))
    assert [c.amount_minor for c in result.charges] == [98145]
    assert [(n.date, n.detail) for n in result.notes if n.code == "payment_moved"] == [
        (date(2025, 9, 20), "2025-09-20")
    ]


def _w13(cash: tuple[CashEvent, ...], pending: tuple[PendingMoney, ...]) -> Replay:
    """MED-2 (the acceleration's, to 2025-09-23), MED-3 (received 2025-09-20 with 5 days: to
    2025-09-25) and MED-4 (received 2025-09-22 with 10 days: to 2025-10-02), DT of 2025-10-06."""
    facts, _p, _b = _base()
    events = (
        _notice("MED-2", "2025-09-15", 8),
        _notice("MED-3", "2025-09-20", 5),
        _notice("MED-4", "2025-09-22", 10),
        _acc("MED-2", date(2025, 10, 6)),
    )
    return _run(dataclasses.replace(facts, events=events, cash=cash, pending=pending))


def _straddling(*amounts: int) -> tuple[CashEvent, ...]:
    """Transfers booked 2025-09-26, valued 2025-09-25: MED-3's last day reads both."""
    return tuple(
        CashEvent(
            f"V{k}",
            date(2025, 9, 25),
            a,
            payment_id=f"PAY{k}",
            booking=date(2025, 9, 26),
            value=date(2025, 9, 25),
            order=str(k),
        )
        for k, a in enumerate(amounts, 1)
    )


def test_a_reading_beyond_the_budget_spends_none_of_it() -> None:
    """W13 (a notice read beyond the budget spends its readings): MED-3's twelve readings (two
    transfers at two dates, a cent pending rejected or at two dates) exceed the nine — MED-3 is not
    read; MED-4's three (the cent) fit beside MED-2's one, and every one pays #39 (930,00 € on
    2025-09-25) by its last day: complied with — not counted, the loan on its schedule (review round
    5, OQ-106), whatever MED-3."""
    pending = (PendingMoney("P", "matched", 1, date(2025, 9, 25), date(2025, 9, 24)),)
    result = _w13(_straddling(46500, 46500), pending)
    assert not [s for s in result.statuses if s.state == "blocked"]
    assert _decided(result) == [
        ("other_notice_regularised", date(2025, 10, 2), "2025-09-22:2025-09-15")
    ]


def test_another_notice_complied_with_after_one_read_both_ways_is_read() -> None:
    """W14 (the other notices' readings stop at the first undetermined one): MED-3's readings
    differ (the transfer valued on its last day, booked the day after), MED-4's do not (paid by its
    last day in both): MED-4 complied with makes the acceleration not counted, whatever MED-3."""
    result = _w13(_straddling(93000), ())
    assert not [s for s in result.statuses if s.state == "blocked"]
    assert _decided(result) == [
        ("other_notice_regularised", date(2025, 10, 2), "2025-09-22:2025-09-15")
    ]


# -- review round 8 ------------------------------------------------------------------------------

MED_3 = _notice("MED-3", "2025-10-01", 15)  # last day 2025-10-16: #40 (2025-10-10) falls due in it
DT_3 = _acc("MED-3", on=date(2025, 10, 20), aid="DT-3")


@pytest.mark.parametrize(
    ("amount", "paid", "counted"),
    [
        # the verifier's P1: 940,81 € on 2025-10-14, after #40 fell due — the pack imputes it on the
        # interest first (C. civ. 1343-1): #39's and #40's (133,92), then 806,89 € of capital, so
        # #39's capital is 50,00 € short on the last day (on 03cf332 #40's interest, paid, was
        # taken off it: « réglé »)
        (94081, date(2025, 10, 14), True),
        # P1b: 20,00 € less, 70,00 € short (counted on 03cf332 too)
        (92081, date(2025, 10, 14), True),
        # P1c: #39 in full on 2025-10-05, before #40 fell due
        (92535, date(2025, 10, 5), False),
        # after #40 fell due, both interests and #39's capital: 133,92 + 856,89
        (99081, date(2025, 10, 14), False),
    ],
)
def test_an_instalment_due_in_the_delay_is_unpaid_first_in_each_component(
    amount: int, paid: date, counted: bool
) -> None:
    """Review round 8 (new:after-instalments-interest-taken-off-beyond-interest-unpaid): the
    instalments falling due inside the delay are not the notice's (OQ-108); what the file leaves
    unpaid is theirs first in each component, as the pack's allocation books it — their capital
    as far as capital is unpaid (round 7), their contract interest as far as contract interest is
    unpaid on the day read, never more: a payment that paid their interest did not pay the
    notice's capital."""
    result = _nothing(MED_3, DT_3, cash=(CashEvent("VIR", paid, amount),))
    if counted:
        assert _decided(result) == []
        assert [c.component for c in result.charges] == ["contractual_indemnity"]
    else:
        assert _decided(result) == [("acceleration_regularised", date(2025, 10, 16), "2025-10-01")]
        assert not result.charges
    assert not [s for s in result.statuses if s.state == "blocked"]


#: A correction of the contract interest booked before #39 fell due, below what was unpaid then
#: (none): a credit of 100,00 €, which #39's interest (68,46) brings to 31,54 € on 2025-09-10.
CREDIT = Delta(ITEM, "contractual_interest", date(2025, 9, 1), -10000, "adjustment")


@pytest.mark.parametrize(
    ("amount", "outcome"),
    [
        # the verifier's z09: 830,00 € in MED-2's delay — #39's capital 26,89 € short, a 31,54 €
        # credit on the interest: kept there (the pack's allocation), unpaid; imputed on the capital
        # due as a payment would be (C. civ. 1343-1), paid — undetermined (counted on 03cf332)
        (83000, "undetermined"),
        # 700,00 €: unpaid either way (156,89 € kept, 125,35 € imputed) — counted
        (70000, "counted"),
        # 900,00 €: paid either way — not counted, « à vérifier »
        (90000, "regularised"),
    ],
)
def test_a_credit_on_the_contract_interest_is_read_both_ways(amount: int, outcome: str) -> None:
    """Review round 8 (new:surviving-mutants-r7-verifier, Z09's probe): a loan's contract interest
    below nothing — a correction, or the opening, booking less than what was paid — is a credit the
    pack's allocation keeps on the interest (where the next interest absorbs it); whether it paid
    the capital due no text read says (C. civ. 1343-1 imputes a payment; C. civ. 1347: compensation
    « s'opère, sous réserve d'être invoquée »): each reading is read both ways, and the credit
    named (`interest_credit:<the first credit booked>`) where the two differ (OQ-108, founder
    question 35)."""
    facts, _p, _b = _base()
    result = _run(
        dataclasses.replace(
            facts,
            deltas=(*facts.deltas, CREDIT),
            cash=(CashEvent("VIR", date(2025, 9, 20), amount),),
        )
    )
    states = _statuses(result, "acceleration_undetermined")
    if outcome == "undetermined":
        assert states == [
            (ITEM, "contractual_indemnity", "interest_credit:2025-09-01"),
            (ITEM, "late_interest", "interest_credit:2025-09-01"),
        ]
        assert not result.charges and _decided(result) == []
    elif outcome == "counted":
        assert states == [] and _decided(result) == []
        assert [c.component for c in result.charges] == ["contractual_indemnity"]
    else:
        assert states == [] and not result.charges
        assert _decided(result) == [("acceleration_regularised", date(2025, 9, 23), "2025-09-15")]


def test_a_credit_absorbed_by_a_later_instalment_s_interest_is_read_both_ways() -> None:
    """Review round 8: the credit of 31,54 € still stood when VIR (825,35 € on 2025-09-20, #39 less
    the credit) was paid; #40's interest (2025-10-10) absorbed it in the pack's allocation, so on
    MED-3's last day (received 2025-09-15 with 30 days: 2025-10-15) #39's capital is 31,54 € short
    — imputed on the capital as it stood, the credit and VIR paid #39 before #40 fell due. Read both
    ways: undetermined (on 03cf332 « réglé »: #40's interest was taken off #39's capital)."""
    facts, _p, _b = _base()
    kept = [e for e in facts.events if e.kind not in ("formal_notice", "acceleration")]
    result = _run(
        dataclasses.replace(
            facts,
            deltas=(*facts.deltas, CREDIT),
            events=(*kept, _notice("MED-4", "2025-09-15", 30), _acc("MED-4", date(2025, 10, 20))),
            cash=(CashEvent("VIR", date(2025, 9, 20), 82535),),
        )
    )
    assert _statuses(result, "acceleration_undetermined") == [
        (ITEM, "contractual_indemnity", "interest_credit:2025-09-01"),
        (ITEM, "late_interest", "interest_credit:2025-09-01"),
    ]


def test_a_credit_doubles_the_readings_within_the_budget(monkeypatch: pytest.MonkeyPatch) -> None:
    """Review round 8: a file holding a credit on a loan's contract interest by the delay's end
    reads each reading twice (the credit kept, the credit imputed), within the acceleration's nine
    probe replays (founder question 29): one reading, two replays; two money pending at both their
    dates (nine readings), eighteen — beyond the budget, not counted (claims less), none made."""
    facts, _p, _b = _base()
    calls = _counting(monkeypatch)
    credited = dataclasses.replace(facts, deltas=(*facts.deltas, CREDIT))
    one = _run(credited)
    assert len(calls) == 2
    assert [c.component for c in one.charges] == ["contractual_indemnity"]
    calls.clear()
    money = tuple(
        PendingMoney(f"P{k}", "matched", 10000, date(2025, 9, 20 + k), date(2025, 9, 17 + k))
        for k in range(2)
    )
    beyond = _run(dataclasses.replace(credited, pending=money))
    assert calls == []
    assert _statuses(beyond, "acceleration_undetermined") == [
        (ITEM, "contractual_indemnity", "readings_beyond_budget:18"),
        (ITEM, "late_interest", "readings_beyond_budget:18"),
    ]
    # a correction booked after the delay's end is never read by its readings: one replay
    calls.clear()
    later = Delta(ITEM, "contractual_interest", date(2025, 9, 24), -10000, "adjustment")
    _run(dataclasses.replace(facts, deltas=(*facts.deltas, later)))
    assert len(calls) == 1
