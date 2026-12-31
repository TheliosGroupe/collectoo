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
from collections import Counter
from collections.abc import Sequence
from datetime import date, timedelta
from typing import Any

import pytest
import yaml
from hypothesis import given, settings
from hypothesis import strategies as st
from loader_dates import as_loaded
from test_engine_value_date import B2B as VALUE_DATE
from test_engine_value_date import RETURNED, _literal, _run_doc

from collectoo_worker import engine_db, golden
from collectoo_worker.engine import calendar, debts, readings, rules, schedule
from collectoo_worker.engine import replay as replay_module
from collectoo_worker.engine.facts import (
    CashEvent,
    Delta,
    Event,
    Facts,
    Item,
    PendingMoney,
    ScheduleLine,
)
from collectoo_worker.engine.replay import Replay
from collectoo_worker.jobs import engine as engine_job

CASES = golden.GOLDEN / "professional_loan"
ITEM = "PRO-2022-7"


def replay(facts: Facts, *args: Any, **kwargs: Any) -> Replay:
    """The engine's replay, a payment made before our start dated as the loader dates it (review
    round 10, new:early-money-before-receipt-on-our-start-said-paid: on 216aa1f thirteen of these
    tests failed read so)."""
    return replay_module.replay(as_loaded(facts), *args, **kwargs)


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
    none pays the arrears by the last day, « regularised » when all do. Lists keep duplicates.
    Whatever their number (review round 12: read at two ends)."""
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


def test_no_number_of_payments_nor_of_moves_is_beyond_a_delay() -> None:
    """Review round 12: the loan is read twice whatever the payments and their moves. On b753c14,
    `payment_moves_beyond_three` and `payments_beyond_three:4`."""
    assert readings.uncertain(_moved(5), (), L) == []
    days = [date(2025, 9, 21) + timedelta(days=k) for k in range(5)]
    assert readings.moved(_moved(5), L) == days
    four = [PendingMoney(f"P{k}", "matched", 1, date(2025, 9, 20)) for k in range(4)]
    found = readings.uncertain((), four, L, several_loans=True)
    assert [u.payment for u in found] == ["P0", "P1", "P2", "P3"]
    assert [sum(c.amount_minor for c in end) for end in readings.at_ends((), found)] == [4, 0]
    # money dated after the last day is no reading
    after = [PendingMoney(f"P{k}", "matched", 1, date(2025, 9, 24)) for k in range(5)]
    assert readings.uncertain((), after, L, several_loans=True) == []


def test_a_payment_taken_back_and_pending_is_one_input() -> None:
    """Review round 1 (ENG-4): a payment désimputé is again money pending on the file (matched,
    `allocation_reversed`): one money, read once — there, or not — with one token."""
    taken = CashEvent(
        "AL",
        date(2025, 9, 20),
        50000,
        payment_id="PAY",
        undone_on=date(2025, 9, 28),
        returned_on=date(2025, 9, 20),
    )
    pending = PendingMoney("PAY", "matched", 50000, date(2025, 9, 20))
    found = readings.uncertain([taken], [pending], L)
    assert [(u.token, u.taken) for u in found] == [("payment_taken_back:2025-09-20", True)]
    ends = [
        [(c.date, c.amount_minor) for c in end if c.returned_on is None]
        for end in readings.at_ends([taken], found)
    ]
    assert ends == [[(date(2025, 9, 20), 50000)], []]


def _counting(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """The probe replays made, counted."""
    calls: list[int] = []
    real = replay_module._Run._probe

    def counting(self: Any, *args: Any, **kwargs: Any) -> Any:
        calls.append(1)
        return real(self, *args, **kwargs)

    monkeypatch.setattr(replay_module._Run, "_probe", counting)
    return calls


def _around(day: date, count: int, amount: int = 1000) -> tuple[CashEvent, ...]:
    """Payments valued the day before `day`, booked on it."""
    return tuple(
        CashEvent(
            f"T{k}",
            day - timedelta(days=1),
            amount,
            booking=day,
            value=day - timedelta(days=1),
            payment_id=f"T{k}",
        )
        for k in range(count)
    )


def _credit(day: date) -> Delta:
    """One cent credited to the loan: each payment of `_around(day, …)` is then read at both its
    dates on its own, two readings each, whatever the others (`replay._Run._apart`)."""
    return Delta(ITEM, "principal", day, -1, "correction")


def test_each_acceleration_s_probe_replays_are_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    """Review round 1 (PERF-1), round 2: an acceleration is read through at most `PROBE_BUDGET`
    probe replays a night; one whose readings would exceed it is not counted (claims less). Any
    number of payments pending, at both their dates: two (round 12; on b753c14, three asked for
    twenty-seven, none made). Payments with a credit between their two dates, each read at both on
    its own: three ask for eight; four, beside one payment pending, for thirty-two, none made after
    the two ends."""
    facts, _p, _b = _base()
    calls = _counting(monkeypatch)
    money = [
        PendingMoney(f"P{k}", "matched", 10000, date(2025, 9, 20 + k), date(2025, 9, 17 + k))
        for k in range(3)
    ]
    pending = _run(dataclasses.replace(facts, pending=tuple(money)))
    assert len(calls) == 2
    assert not _statuses(pending, "acceleration_undetermined") and pending.charges
    day = date(2025, 9, 20)
    credited = dataclasses.replace(facts, deltas=(*facts.deltas, _credit(day)))
    one = PendingMoney("P0", "matched", 10000, date(2025, 9, 22))
    calls.clear()
    three = _run(dataclasses.replace(credited, cash=_around(day, 3)))
    assert len(calls) == 8 < readings.PROBE_BUDGET == 9
    assert not _statuses(three, "acceleration_undetermined") and three.charges
    calls.clear()
    four = _run(dataclasses.replace(credited, cash=_around(day, 4), pending=(one,)))
    assert len(calls) == 2  # the two ends
    assert _statuses(four, "acceleration_undetermined") == [
        (ITEM, "contractual_indemnity", "readings_beyond_budget:32"),
        (ITEM, "late_interest", "readings_beyond_budget:32"),
    ]
    assert not four.charges
    # the money pending by the delay may change it: its note names the loan (UI-7; review round 4,
    # mutant R4-M16: the delay's last day returned with the bound's outcome)
    assert [(n.item_id, n.detail) for n in four.notes if n.code == "payment_pending"] == [
        (ITEM, "matched:P0")
    ]


def test_the_file_is_read_once_for_the_readings_of_a_delay(monkeypatch: pytest.MonkeyPatch) -> None:
    """What no payment changes — the version, the coverage, the schedules, the accelerations — is
    read once for the file and once for a delay's readings, and a schedule's sums once a day: nine
    readings of the scale world's file (`LOAN_PENDING=3`), whose nightly holds its 300 s so."""
    facts, _p, _b = _base()
    booked = date(2025, 9, 8)
    money = [
        PendingMoney(f"P{k}", "matched", 10000, booked, booked + timedelta(days=k))
        for k in (-1, 3, 4)
    ]
    calls = _counting(monkeypatch)
    coverage, coverages = replay_module._Run._coverage, list[date]()
    after, sums = schedule.capital_after_last_due, list[date]()

    def read(self: Any) -> Any:
        coverages.append(self.through)
        return coverage(self)

    def summed(lines: Sequence[ScheduleLine], day: date) -> int:
        sums.append(day)
        return after(lines, day)

    monkeypatch.setattr(replay_module._Run, "_coverage", read)
    monkeypatch.setattr(schedule, "capital_after_last_due", summed)
    got = _run(dataclasses.replace(facts, pending=tuple(money)))
    assert not _statuses(got, "acceleration_undetermined") and got.charges
    assert len(calls) == readings.PROBE_BUDGET
    assert coverages == [got.through, date(2025, 9, 23)]
    # once a day read, for the file and for the readings
    assert max(Counter(sums).values()) <= 2


@pytest.mark.parametrize(
    ("owed", "top", "least"), [(0, 0, 0), (5, 0, 0), (0, 3, 0), (1, 1, 1), (2, 3, 2), (5, 3, 3)]
)
def test_the_least_share_that_leaves_nothing(owed: int, top: int, least: int) -> None:
    """Of `top` cents of interest at most, the least that leaves nothing of `owed`; else `top`."""
    assert replay_module._first_clear(lambda x: owed - x, top) == least


def test_a_reading_is_made_anew_for_other_days_and_other_accelerations() -> None:
    """What a delay's readings share is that delay's: its receipt, its last day, the loan and the
    accelerations of the others counted so far each change what a reading of the same money says."""
    case = golden.read_case(CASES / "pack-two-loans-indemnity.yaml")
    pack, book = golden.pack_for(case), golden.book_for(case)
    one, other = (next(i for i in case.facts.items if i.id == x) for x in (ITEM, TWO))
    counted = readings.Outcome(readings.COUNTED, date(2025, 9, 12))
    ours = readings.Outcome(readings.READING)

    def read(
        run: Any, item: Item, days: tuple[int, int], theirs: readings.Outcome, amount: int
    ) -> Any:
        cash = [CashEvent("V", date(2025, 9, 20), amount)]
        decided = {i.id: ours if i is item else theirs for i in (one, other)}
        receipt, last = (date(2025, 9, d) for d in days)
        orders = debts.first(item.id, run._payments(cash, item, receipt, last))
        return run._probe(cash, item, receipt, last, decided, orders)

    def run() -> Any:
        return replay_module._Run(case.facts, [pack], book, case.as_of, None, None, None)

    asked = [
        (one, (15, 23), ours, 92_535),
        (one, (15, 23), counted, 92_535),
        (one, (15, 19), ours, 143_035),
        (one, (5, 23), ours, 92_535),
        (other, (15, 23), ours, 92_535),
        (one, (15, 23), ours, 92_535),
    ]
    shared = run()
    said = [read(shared, *x)._replace(arrears=()) for x in asked]
    assert said == [read(run(), *x)._replace(arrears=()) for x in asked]
    assert said[0] == said[-1]
    assert all(said[0] != x for x in said[1:-1])


def test_another_acceleration_s_readings_never_spend_this_one_s_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Review round 2: the budget is each acceleration's, never the file's. Ten loans each read
    once: ten probe replays, every acceleration counted (on d060f11 the tenth was
    `readings_beyond_budget:1`); two loans sharing three transfers that straddle both delays' last
    day: two readings each, both counted."""
    calls = _counting(monkeypatch)
    ten = golden.run_case(CASES / "pack-ten-loans.yaml")
    assert ten.diffs == []
    assert len(calls) == 10
    assert [s for s in ten.result.statuses if s.state == "blocked"] == []
    assert len(ten.result.charges) == 10
    calls.clear()
    two = golden.run_case(CASES / "pack-two-loans-straddling-transfers.yaml")
    assert two.diffs == []
    assert len(calls) == 2 * 2
    assert [s for s in two.result.statuses if s.state == "blocked"] == []


def test_a_file_replayed_twice_reads_its_notices_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """The two loans' transfers are valued before they are booked: the file is replayed at its
    booking dates, then at its value dates (`value_dates.choose`; M3b-1 follow-up). A notice's delay
    reads both dates whichever is counted: two probe replays an acceleration in all, never two for
    each replay, and what each replay gives is what it gives alone — the days a delay read (the
    inputs hash) and the money that may change an acceleration (`payment_pending`) included."""
    case = golden.read_case(CASES / "pack-two-loans-straddling-transfers.yaml")
    assert case.earlier is not None and case.earlier.cash != case.facts.cash
    pack, book = golden.pack_for(case), golden.book_for(case)
    loaded = engine_db.Loaded(
        case.facts.account_id,
        "S",
        pack.code,
        case.facts,
        (pack,),
        (),
        earlier=case.earlier,
        moved=case.moved,
    )
    calls = _counting(monkeypatch)
    chosen = engine_job._replay(loaded, book, case.as_of)
    assert len(calls) == 2 * 2
    assert chosen.totals() == golden.replay_case(case).result.totals()

    # money waiting that decides, a delay ending on a closed day
    case = golden.read_case(CASES / "pack-notice-delay-ends-saturday-paid-monday.yaml")
    waiting = PendingMoney("M1", "matched", 92_535, date(2025, 9, 18))
    booking, value = date(2025, 11, 5), date(2025, 11, 3)
    booked, valued = (
        dataclasses.replace(
            case.facts,
            cash=(CashEvent("P1", day, 100, booking=booking, value=value),),
            pending=(waiting,),
        )
        for day in (booking, value)
    )
    pack, book = golden.pack_for(case), golden.book_for(case)
    notices = replay_module.NoticesRead()
    for facts in (booked, valued):
        alone = replay_module.replay(facts, [pack], book, through=case.as_of)
        assert any(n.code == "payment_pending" and n.item_id for n in alone.notes)
        assert any(n.code == "notice_delay_extended" for n in alone.notes)
        calls.clear()
        kept = replay_module.replay(facts, [pack], book, through=case.as_of, notices=notices)
        assert kept == alone
    assert calls == []


def test_the_other_notices_read_share_the_acceleration_s_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Review round 5 (new:other-notice-delay-default-claims-more): the readings of another notice
    whose delay ran past the acceleration's notice's (MED-3, received 2025-09-20 with 5 days: last
    day 2025-09-25, after MED-2's 2025-09-23) are the acceleration's too, within its nine probe
    replays a night (founder question 29). Three payments around a credit of 2025-09-25: one in
    MED-2's delay, where none came; eight in MED-3's: nine, every one leaving #39 unpaid — counted.
    With M1 (1 cent pending, 2025-09-22), two and sixteen: beyond the budget — not counted (claims
    less), MED-3's never replayed but at its two ends, its money naming the loan."""
    facts, _p, _b = _base()
    med3 = _notice("MED-3", "2025-09-20", 5)
    day = date(2025, 9, 25)
    file = dataclasses.replace(
        facts,
        events=(*facts.events, med3),
        deltas=(*facts.deltas, _credit(day)),
        cash=_around(day, 3),
    )
    calls = _counting(monkeypatch)
    nine = _run(file)
    assert len(calls) == readings.PROBE_BUDGET == 9
    assert not _statuses(nine, "acceleration_undetermined") and nine.charges
    calls.clear()
    pending = (PendingMoney("M1", "matched", 1, date(2025, 9, 22)),)
    beyond = _run(dataclasses.replace(file, pending=pending))
    assert len(calls) == 2 + 2
    detail = "readings_beyond_budget:18,other_notice:2025-09-20:2025-09-25"
    assert _statuses(beyond, "acceleration_undetermined") == [
        (ITEM, "contractual_indemnity", detail),
        (ITEM, "late_interest", detail),
    ]
    assert not beyond.charges
    assert [(n.item_id, n.detail) for n in beyond.notes if n.code == "payment_pending"] == [
        (ITEM, "matched:M1")
    ]
    # two other notices: the second's readings count what the first's spent (round 5 mutant R5-12)
    # — MED-2's 1, MED-3's 1, MED-4's (received 2025-09-21 with 6 days: Saturday 2025-09-27,
    # extended to Monday 2025-09-29) 8, around a credit of 2025-09-28: 10, not made past the first
    calls.clear()
    day, med4 = date(2025, 9, 28), _notice("MED-4", "2025-09-21", 6)
    file = dataclasses.replace(
        file, deltas=(*facts.deltas, _credit(day)), cash=_around(day, 3), events=facts.events
    )
    two = _run(dataclasses.replace(file, events=(*facts.events, med3, med4)))
    assert len(calls) == 1 + 1 + 1
    detail = "readings_beyond_budget:10,other_notice:2025-09-21:2025-09-29"
    assert _statuses(two, "acceleration_undetermined") == [
        (ITEM, "contractual_indemnity", detail),
        (ITEM, "late_interest", detail),
    ]
    calls.clear()
    one = _run(dataclasses.replace(file, events=(*facts.events, med4)))
    assert len(calls) == 1 + 8 and one.charges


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


def test_a_delay_is_read_at_two_ends() -> None:
    """Every payment at its most, then every one at its least (review round 12): on b753c14, every
    way of one by every way of the other, six readings."""
    p = PendingMoney("P", "matched", 10, date(2025, 9, 22), date(2025, 9, 20))
    c = CashEvent("C", date(2025, 9, 22), 5, booking=date(2025, 9, 24), value=date(2025, 9, 22))
    d = CashEvent("D", date(2025, 9, 21), 7)
    found = readings.uncertain([d, c], [p], L)
    assert [(u.token, u.days, u.dated) for u in found] == [
        ("payment_date:2025-09-24:2025-09-22", (date(2025, 9, 22), date(2025, 9, 24)), True),
        ("payment_pending:2025-09-20:matched", (date(2025, 9, 20), date(2025, 9, 22)), False),
    ]
    most, least = readings.at_ends([d, c], found)
    assert [(x.date.day, x.amount_minor) for x in most] == [(21, 7), (22, 5), (20, 10)]
    assert [(x.date.day, x.amount_minor) for x in least] == [(21, 7), (24, 5)]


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


def _outcome(result: Replay) -> str:
    """How the loan's acceleration was decided: `counted`, a regularised note's code, or what
    decides an undetermined one."""
    undetermined = {d for _i, _c, d in _statuses(result, "acceleration_undetermined")}
    if undetermined:
        assert not result.charges and _decided(result) == []
        (detail,) = undetermined
        return detail
    if not _decided(result):
        assert [c.component for c in result.charges] == ["contractual_indemnity"]
        return "counted"
    assert not result.charges
    ((code, _day, _detail),) = _decided(result)
    return code


@pytest.mark.parametrize(
    ("amount", "paid", "outcome"),
    [
        # #39 (68,46 + 856,89 = 925,35) is the notice's, #40 (65,46 + 859,89) falls due in its
        # delay. One cent less than #39's: unpaid whichever the imputation
        (92534, date(2025, 10, 14), "counted"),
        # the very sum the notice claimed: as the pack books it, on both interests (133,92) first,
        # 65,46 € of #39's capital short; on the oldest instalment first, #39 paid
        (92535, date(2025, 10, 14), "imputation:2025-10-16"),
        # the verifier's P1 (50,00 € of #39's capital short as the pack books it)
        (94081, date(2025, 10, 14), "imputation:2025-10-16"),
        (99080, date(2025, 10, 14), "imputation:2025-10-16"),
        # both interests and #39's capital (133,92 + 856,89): paid whichever the imputation
        (99081, date(2025, 10, 14), "acceleration_regularised"),
        # paid before #40 fell due: no other instalment's interest to pay
        (92535, date(2025, 10, 9), "acceleration_regularised"),
        (92534, date(2025, 10, 9), "counted"),
        # the day it fell due
        (92535, date(2025, 10, 10), "imputation:2025-10-16"),
    ],
)
def test_a_payment_after_a_later_instalment_fell_due_is_read_by_both_imputations(
    amount: int, paid: date, outcome: str
) -> None:
    """Review round 8 (new:after-instalments-interest-taken-off-beyond-interest-unpaid): money paid
    in the delay after a later instalment fell due pays that instalment's interest first as the
    pack books it (C. civ. 1343-1), or the oldest instalment first (C. civ. 1342-10) — no text read
    says which decides whether the notice was left without effect: both read, never « réglé » for
    one alone (03cf332), never counted for the other alone (it claims more; OQ-108, founder question
    35)."""
    assert _outcome(_nothing(MED_3, DT_3, cash=(CashEvent("VIR", paid, amount),))) == outcome


@pytest.mark.parametrize(
    ("early", "returned", "older", "late", "outcome"),
    [
        # #38's capital (853,90) paid whole at its own date, before #40 fell due (booked at our
        # start on #40's 65,46 first): paid whichever the imputation; one cent less, unpaid
        (85390, None, 85390, 0, "acceleration_regularised"),
        (85389, None, 85390, 0, "counted"),
        # 800,00, then 60,00 on the last day: on #38 first, paid; as the pack books them at their
        # own dates, the 60,00 pay #40's interest and #38's capital stays 53,90 € short — booked,
        # #40's interest was paid by the early money and the 60,00 paid capital
        (80000, None, 85390, 6000, "imputation:2025-10-13"),
        # … and 119,36: #40's 65,46, then the last 53,90 of #38's capital
        (80000, None, 85390, 11936, "acceleration_regularised"),
        (80000, None, 85390, 11935, "imputation:2025-10-13"),
        # early money returned before the last day never paid anything: 65,46 on the last day pay
        # #40's interest, the 50,00 € of older capital stay unpaid
        (10000, date(2025, 10, 11), 5000, 6546, "imputation:2025-10-13"),
        (10000, None, 5000, 0, "acceleration_regularised"),
        # … returned after it, it had paid by then
        (10000, date(2025, 10, 20), 5000, 0, "acceleration_regularised"),
    ],
)
def test_money_dated_before_our_start_pays_at_its_own_date(
    early: int, returned: date | None, older: int, late: int, outcome: str
) -> None:
    """Review round 8 (brief B2, founder question 16): our start 2025-10-10 is #40's due day; MED-0
    (2025-08-12, 60 days: Monday 2025-10-13) claims what is unpaid of #38's capital. Money dated
    2025-08-15 is booked at our start on #40's interest first, which had not fallen due when it was
    paid: both imputations read it at its own date."""
    facts, _p, _b = _base()
    start = date(2025, 10, 10)
    cash = [CashEvent("P0", date(2025, 8, 15), early, returned_on=returned)]
    if late:
        cash.append(CashEvent("VIR", date(2025, 10, 13), late))
    kept = [e for e in facts.events if e.kind not in ("formal_notice", "acceleration")]
    result = _run(
        dataclasses.replace(
            facts,
            servicing_start=start,
            deltas=(Delta(ITEM, "principal", start, 1870358 + 85689 + older, "opening"),),
            events=(*kept, _notice("MED-0", "2025-08-12", 60), _acc("MED-0", date(2025, 10, 20))),
            cash=tuple(cash),
        )
    )
    assert _outcome(result) == outcome


@pytest.mark.parametrize(
    ("cash", "decides"),
    [
        # 100,00 € the day before #38 fell due: whose the interest was decides, not the imputation
        (((date(2025, 8, 9), 10000),), "before_servicing_start:2025-08-20"),
        # … the day it fell due: its interest was due, the imputation decides too
        (
            ((date(2025, 8, 10), 10000),),
            "imputation:2025-08-20,before_servicing_start:2025-08-20",
        ),
        # 1,00 € before it fell due and 99,00 € after: each read at its own date (review round 9:
        # on d51f10e #38's interest was read as due after both, and the imputation went unnamed)
        (
            ((date(2025, 8, 7), 100), (date(2025, 8, 12), 9900)),
            "imputation:2025-08-20,before_servicing_start:2025-08-20",
        ),
    ],
)
def test_money_before_our_start_on_either_side_of_a_due_date_stays_undetermined(
    cash: Sequence[tuple[date, int]], decides: str
) -> None:
    """Review round 8: MED-0 received 2025-08-05, before #38 fell due (2025-08-10); our opening
    shows 100,00 € of older capital and 71,45 € of interest, #38's or older."""
    facts, _p, _b = _base()
    kept = [e for e in facts.events if e.kind not in ("formal_notice", "acceleration")]
    result = _run(
        dataclasses.replace(
            facts,
            deltas=(
                Delta(ITEM, "principal", START, 1956047 + C38 + 10000, "opening"),
                Delta(ITEM, "contractual_interest", START, I38, "opening"),
            ),
            events=(*kept, _notice("MED-0", "2025-08-05", 15), _acc("MED-0")),
            cash=tuple(CashEvent(f"P{k}", d, a) for k, (d, a) in enumerate(cash)),
        )
    )
    assert _outcome(result) == decides


def test_an_opening_credit_at_a_receipt_before_our_start_is_read_by_both_imputations() -> None:
    """Review round 8: our opening shows 20,00 € of older capital and a 30,00 € credit on the
    interest; P0 (55,46 €, 2025-08-15) is booked at our start, #40's due day (65,46), on 35,46 € of
    interest and the 20,00 €. The credit kept on the interest, the notice found the 20,00 € unpaid
    and P0 paid them; covering the oldest instalment, nothing was due."""
    facts, _p, _b = _base()
    start = date(2025, 10, 10)
    kept = [e for e in facts.events if e.kind not in ("formal_notice", "acceleration")]
    result = _run(
        dataclasses.replace(
            facts,
            servicing_start=start,
            deltas=(
                Delta(ITEM, "principal", start, 1870358 + 85689 + 2000, "opening"),
                Delta(ITEM, "contractual_interest", start, -3000, "opening"),
            ),
            events=(*kept, _notice("MED-0", "2025-08-12", 60), _acc("MED-0", date(2025, 10, 20))),
            cash=(CashEvent("P0", date(2025, 8, 15), 5546),),
        )
    )
    assert _outcome(result) == "imputation:2025-10-13,nothing_due:2025-08-12:2025-10-10:paid"


def test_what_our_later_money_paid_of_another_loan_takes_nothing_off() -> None:
    """Review round 8: P0 (853,90 €, 2025-08-15, naming this loan) paid #38's capital whole at its
    own date, before our start (2025-10-10); VIR (105,00 € on the last day, naming the other loan)
    pays that loan's #3: regularised — the other loan's capital is not this one's."""
    case = golden.read_case(CASES / "pack-two-loans-before-start-other-final.yaml")
    result = _run(
        dataclasses.replace(
            case.facts,
            events=(
                _notice("NA", "2025-08-12", 60, item="PRO-A"),
                Event("AA", "acceleration", date(2025, 10, 20), "PRO-A", {"notice_event_id": "NA"}),
            ),
            cash=(
                CashEvent("P0", date(2025, 8, 15), 85390, designation=("PRO-A",)),
                CashEvent("VIR", date(2025, 10, 13), 10500, designation=("PRO-B",)),
            ),
        )
    )
    paid = {r.cash_id: {(line.item_id, line.component) for line in r.lines} for r in result.cash}
    assert paid["VIR"] == {("PRO-B", "contractual_interest"), ("PRO-B", "principal")}
    assert _decided(result) == [("acceleration_regularised", date(2025, 10, 13), "2025-08-12")]


def test_the_imputation_is_named_when_one_reading_differs_by_it() -> None:
    """Review round 8: 925,35 € pending, dated after #40 fell due — rejected, #39 is unpaid by both
    imputations; allocated, by one: each input that decides is named, the imputation after it."""
    facts, _p, _b = _base()
    kept = [e for e in facts.events if e.kind not in ("formal_notice", "acceleration")]
    result = _run(
        dataclasses.replace(
            facts,
            events=(*kept, MED_3, DT_3),
            cash=(),
            pending=(PendingMoney("P", "matched", 92535, date(2025, 10, 14)),),
        )
    )
    assert _outcome(result) == "payment_pending:2025-10-14:matched,imputation:2025-10-16"


#: A correction of the contract interest booked before #39 fell due, below what was unpaid then
#: (none): a credit of 100,00 €, which #39's interest (68,46) brings to 31,54 € on 2025-09-10.
CREDIT = Delta(ITEM, "contractual_interest", date(2025, 9, 1), -10000, "adjustment")


@pytest.mark.parametrize(
    ("amount", "outcome"),
    [
        # #39's capital (856,89) less the credit (31,54) is 825,35: one cent less, unpaid both ways
        (82534, "counted"),
        (82535, "imputation:2025-09-23"),
        # the verifier's z09 (26,89 € of capital short, 31,54 € of credit; counted on 03cf332)
        (83000, "imputation:2025-09-23"),
        (85688, "imputation:2025-09-23"),
        (85689, "acceleration_regularised"),
    ],
)
def test_a_credit_on_the_contract_interest_is_read_by_both_imputations(
    amount: int, outcome: str
) -> None:
    """Review round 8 (new:surviving-mutants-r7-verifier, Z09's probe): a loan's contract interest
    below nothing — a correction, or the opening, booking less than what was paid — is a credit the
    pack keeps on the interest, where the next interest absorbs it; whether it paid the capital due
    no text read says (C. civ. 1347: compensation « s'opère, sous réserve d'être invoquée […] »):
    read both ways too (OQ-108, founder question 35)."""
    facts, _p, _b = _base()
    result = _run(
        dataclasses.replace(
            facts,
            deltas=(*facts.deltas, CREDIT),
            cash=(CashEvent("VIR", date(2025, 9, 20), amount),),
        )
    )
    assert _outcome(result) == outcome


def _simulated(credit: int, late: int, cash: Sequence[tuple[date, int]]) -> tuple[str, str]:
    """An oracle of both imputations, instalment by instalment (lists, duplicates kept): what
    MED-3's delay (2025-10-01 to 2025-10-16) finds of #39, as the pack books `credit` and `cash`,
    then on the oldest instalment first; `late`: the seller's late interest, which the pack pays
    between the instalments' interest and their capital (review round 9)."""
    due = [(date(2025, 9, 10), 6846, 85689), (date(2025, 10, 10), 6546, 85989)]
    receipt, last = date(2025, 10, 1), date(2025, 10, 16)

    def read(day: date, *, before: bool) -> tuple[bool, bool]:
        left: list[list[int]] = []  # [interest, capital] of each instalment due
        kept, booked = credit, 0  # the credit no interest absorbed yet, the money booked
        other = [late]
        steps = sorted([(d, 0, (i, c)) for d, i, c in due] + [(d, 1, (a, 0)) for d, a in cash])
        for d, kind, (a, b) in steps:
            if d > day or (before and d == day and kind == 1):
                continue
            if kind == 0:
                absorbed = min(kept, a)
                kept -= absorbed
                left.append([a - absorbed, b])
                continue
            rest = a
            # every instalment's interest, the late interest, then every instalment's capital
            for sums, part in ((left, 0), ([other], 0), (left, 1)):
                for x in sums:
                    paid = min(rest, x[part])
                    x[part] -= paid
                    rest -= paid
            booked += a - rest
        return sum(left[0]) > 0, credit + booked < due[0][1] + due[0][2]

    at_receipt, at_last = read(receipt, before=True), read(last, before=False)
    out = [
        "counted"
        if at_last[k]
        else ("acceleration_regularised" if at_receipt[k] else "acceleration_nothing_due")
        for k in (0, 1)
    ]
    return out[0], out[1]


@settings(max_examples=60, deadline=None)
@given(
    credited=st.sampled_from(
        [
            (0, 0),
            (0, 0),
            (3000, 0),
            (6846, 0),
            (10000, 0),
            (95000, 0),
            (0, 39),
            (0, 3000),
            (0, 9999),
        ]
    ),
    cash=st.lists(
        st.tuples(
            st.dates(date(2025, 9, 25), date(2025, 10, 17)),
            st.one_of(
                st.sampled_from([6546, 13392, 85689, 92535, 94081, 99081]), st.integers(1, 120000)
            ),
        ),
        max_size=3,
    ),
)
def test_an_acceleration_is_decided_only_when_both_imputations_agree(
    credited: tuple[int, int], cash: list[tuple[date, int]]
) -> None:
    """Review round 8: counted only when the notice's arrears are unpaid whichever the imputation,
    never said paid — or never due — unless both say so; else undetermined, the imputation named.
    `credited`: a credit on the contract interest, or (review round 9) the seller's late interest in
    the opening, which the pack pays before the capital."""
    credit, late = credited
    facts, _p, _b = _base()
    kept = [e for e in facts.events if e.kind not in ("formal_notice", "acceleration")]
    deltas = facts.deltas
    if credit:
        deltas += (Delta(ITEM, "contractual_interest", date(2025, 9, 1), -credit, "adjustment"),)
    if late:
        deltas += (Delta(ITEM, "late_interest", START, late, "opening"),)
    result = _run(
        dataclasses.replace(
            facts,
            deltas=deltas,
            events=(*kept, MED_3, DT_3),
            cash=tuple(CashEvent(f"P{k}", d, a) for k, (d, a) in enumerate(cash)),
        ),
        through=date(2025, 10, 20),
    )
    pack, oldest = _simulated(credit, late, cash)
    if pack == oldest:
        assert _outcome(result) == pack
    else:
        assert _outcome(result).split(",")[0] == "imputation:2025-10-16"


# -- review round 9 ------------------------------------------------------------------------------


def _loan(
    *deltas: Delta,
    events: Sequence[Event] = (MED_3, DT_3),
    cash: Sequence[CashEvent] = (),
    start: date = START,
    principal: int = 1956047,
    **changes: Any,
) -> Replay:
    """Example 2's loan from `start`, opened at `principal` and `deltas`, with only `events`."""
    facts, _p, _b = _base()
    kept = [e for e in facts.events if e.kind not in ("formal_notice", "acceleration")]
    return _run(
        dataclasses.replace(
            facts,
            servicing_start=start,
            deltas=(Delta(ITEM, "principal", start, principal, "opening"), *deltas),
            events=(*kept, *events),
            cash=tuple(cash),
            **changes,
        )
    )


@pytest.mark.parametrize(
    ("component", "amount", "outcome"),
    [
        # #39 is 925,35 €, the other sum 30,00 €: one cent less than #39, unpaid either way
        ("late_interest", 92534, "counted"),
        ("late_interest", 92535, "imputation:2025-10-16"),
        ("late_interest", 95534, "imputation:2025-10-16"),
        ("late_interest", 95535, "acceleration_regularised"),
        ("contractual_indemnity", 92534, "counted"),
        ("contractual_indemnity", 92535, "imputation:2025-10-16"),
        ("contractual_indemnity", 95535, "acceleration_regularised"),
        # a seller's unclassified sum is paid last (founder #6): the pack pays #39 first too
        ("other_balances", 92535, "acceleration_regularised"),
        # the seller's interest échu, an instalment's or none's: the notice claimed 955,35 or 925,35
        ("accrued_interest", 92534, "counted"),
        ("accrued_interest", 92535, "imputation:2025-10-16,before_servicing_start:2025-10-16"),
        ("accrued_interest", 95535, "acceleration_regularised"),
    ],
)
def test_money_the_pack_books_on_another_sum_first_is_read_by_both_imputations(
    component: str, amount: int, outcome: str
) -> None:
    """Review round 9 (new:oldest-first-reading-ignores-legal-and-other-interest-booked): what a
    payment in the delay pays, as the pack books it, of a sum the notice did not claim — the
    seller's late interest or indemnity — is short of the notice's capital; on its instalments
    first (C. civ. 1342-10) it paid them. On d51f10e the second imputation left it on that sum:
    counted from 925,35 to 955,34 €, on a payment of the very sum claimed."""
    result = _loan(
        Delta(ITEM, component, START, 3000, "opening"),
        cash=(CashEvent("VIR", date(2025, 10, 8), amount),),
    )
    assert _outcome(result) == outcome


@pytest.mark.parametrize(
    ("amount", "outcome"),
    [
        (92534, "counted"),
        (92535, "imputation:2025-10-16"),
        # 0,39 € of legal interest (856,89 x 2,76 % x 6 / 365 = 0,3888…) and #39
        (92573, "imputation:2025-10-16"),
        (92574, "acceleration_regularised"),
    ],
)
def test_the_legal_interest_since_the_receipt_is_read_by_both_imputations(
    amount: int, outcome: str
) -> None:
    """Review round 9 (the same finding): without a late clause the legal interest runs from the
    notice's receipt (C. civ. 1231-6), and the pack books a payment on it before the capital."""
    case = golden.read_case(CASES / "pack-legal-interest-paid-first-in-delay.yaml")
    cash = (CashEvent("VIR", date(2025, 10, 8), amount),)
    assert _outcome(_run(dataclasses.replace(case.facts, cash=cash))) == outcome


def test_money_that_paid_another_sum_before_the_instalment_fell_due_never_pays_it() -> None:
    """Review round 9: 30,00 € on 2025-08-25 paid the seller's late interest when no instalment was
    due (C. civ. 1342-10 « d'abord sur les dettes échues »): not #39's, due 2025-09-10. 895,35 € in
    the delay leave 30,00 € of it unpaid by both imputations. Nor when a payment had paid what was
    due of the notice's (50,00 € of older capital) before it."""
    late = Delta(ITEM, "late_interest", START, 3000, "opening")
    cash = (
        CashEvent("P1", date(2025, 8, 25), 3000),
        CashEvent("P2", date(2025, 10, 8), 92535 - 3000),
    )
    assert _outcome(_loan(late, cash=cash)) == "counted"
    older = CashEvent("P0", date(2025, 8, 24), 5000)
    assert _outcome(_loan(late, principal=1956047 + 5000, cash=(older, *cash))) == "counted"


def test_money_that_paid_the_notice_stays_on_it_after_a_correction() -> None:
    """Review round 9: P1 paid #39 (925,35 €), 10,00 € of its interest being credited the next day
    and booked again on 2025-10-07. The pack left 10,00 € of P1 on nothing, unpaid since, unless
    kept; on the notice's instalments first they stay paid, whatever P2, one cent in between, was
    booked on."""
    corrected = [
        Delta(ITEM, "contractual_interest", date(2025, 10, d), a, "adjustment")
        for d, a in ((3, -1000), (7, 1000))
    ]
    cash = (CashEvent("P1", date(2025, 10, 2), 92535), CashEvent("P2", date(2025, 10, 5), 1))
    assert _outcome(_loan(*corrected, cash=cash)) == "imputation:2025-10-16"


@pytest.mark.parametrize(
    ("lines", "outcome"),
    [
        # 30,00 € of it set against the seller's late interest: #39 is 30,00 € short either way
        (
            (("late_interest", 3000), ("contractual_interest", 6846), ("principal", 82689)),
            "counted",
        ),
        ((("contractual_interest", 6846), ("principal", 85689)), "acceleration_regularised"),
    ],
)
def test_a_netting_pays_what_it_was_set_against_by_both_imputations(
    lines: tuple[tuple[str, int], ...], outcome: str
) -> None:
    """Review round 9: a netting of 925,35 € in the delay keeps its lines (OQ-68): what it pays is
    never read another way."""
    late = Delta(ITEM, "late_interest", START, 3000, "opening")
    net = CashEvent(
        "N1", date(2025, 10, 8), 92535, "netting", lines=tuple((ITEM, c, a) for c, a in lines)
    )
    assert _outcome(_loan(late, cash=(net,))) == outcome


@pytest.mark.parametrize(
    ("returned", "outcome"),
    [
        # P1 taken back by the last day never paid #39; P2, booked on nothing (P1 had paid #39),
        # paid it once it was due again, or on the notice's instalments first
        (date(2025, 10, 9), "payment_ahead:2025-10-06,imputation:2025-10-16"),
        # #40, due on 2025-10-10, had it by then: on the notice's instalments first alone
        (date(2025, 10, 16), "imputation:2025-10-16"),
        # taken back after it, P1 had paid it by then
        (date(2025, 10, 17), "acceleration_regularised"),
        # taken back before the receipt: P2, 2025-09-29, had paid it before the notice
        (
            None,
            "payment_ahead:2025-09-29,imputation:2025-10-16,"
            "nothing_due:2025-10-01:2025-10-01:unpaid",
        ),
    ],
)
def test_a_payment_returned_leaves_the_money_after_it_to_the_notice(
    returned: date | None, outcome: str
) -> None:
    """Review round 9 (the same reading, of a returned payment): on the notice's instalments first,
    each payment pays what the payments not returned by the day left unpaid."""
    first = date(2025, 10, 3) if returned else date(2025, 9, 26)
    cash = (
        CashEvent("P1", first, 92535, returned_on=returned or date(2025, 9, 30)),
        CashEvent("P2", first + timedelta(days=3), 92535),
    )
    assert _outcome(_loan(cash=cash)) == outcome


def test_one_payment_returned_on_the_last_day_never_paid() -> None:
    """Review round 9 (new:surviving-mutants-r8-verifier, Q04): returned on the delay's last day,
    unpaid by both imputations; the day after, it had paid."""
    for returned, outcome in (
        (date(2025, 10, 16), "counted"),
        (date(2025, 10, 17), "acceleration_regularised"),
    ):
        cash = (CashEvent("P1", date(2025, 10, 3), 92535, returned_on=returned),)
        assert _outcome(_loan(cash=cash)) == outcome


def test_early_money_returned_on_the_last_day_never_paid() -> None:
    """Review round 9 (Q04, money dated before our start): MED-0 received 2025-08-16, 20 days (last
    day Friday 2025-09-05), claims #38's 853,90 + 71,45; P1, dated 2025-08-02, was returned on
    that last day, P2, dated 2025-08-15, one cent short of the rest. P1 stayed, both came before the
    receipt: nothing was due where P1, made before #38 fell due on 2025-08-10, paid it then."""
    cash = (
        CashEvent("P1", date(2025, 8, 2), 2535, returned_on=date(2025, 9, 5)),
        CashEvent("P2", date(2025, 8, 15), 90000),
    )
    events = (_notice("MED-0", "2025-08-16", 20), _acc("MED-0", date(2025, 9, 8)))
    interest = Delta(ITEM, "contractual_interest", START, I38, "opening")
    result = _loan(interest, principal=1956047 + C38, events=events, cash=cash)
    assert _outcome(result) == "counted"
    kept = (dataclasses.replace(cash[0], returned_on=date(2025, 9, 6)), cash[1])
    result = _loan(interest, principal=1956047 + C38, events=events, cash=kept)
    assert _outcome(result) == ("payment_ahead:2025-08-02,nothing_due:2025-08-16:2025-08-20:unpaid")


@pytest.mark.parametrize(
    ("received", "paid", "amount", "late", "outcome"),
    [
        # received on our start, 2025-09-15; #39 (925,35 €) unpaid in the opening: V0, dated before,
        # had paid it — nothing was unpaid at the receipt
        ("2025-09-15", date(2025, 9, 14), 92535, 0, "acceleration_nothing_due"),
        ("2025-09-15", date(2025, 9, 14), 92534, 0, "counted"),
        # dated the day of the receipt, it paid what the notice claimed
        ("2025-09-15", date(2025, 9, 15), 92535, 0, "acceleration_regularised"),
        # received before our start: the same
        ("2025-09-12", date(2025, 9, 11), 92535, 0, "acceleration_nothing_due"),
        ("2025-09-12", date(2025, 9, 12), 92535, 0, "acceleration_regularised"),
        # 30,00 € of the seller's late interest, paid first as the pack books it: 30,00 € of #39
        # unpaid at the receipt and since; on the notice's instalments first, nothing
        (
            "2025-09-15",
            date(2025, 9, 14),
            92535,
            3000,
            "imputation:2025-09-30,nothing_due:2025-09-15:2025-09-15:unpaid",
        ),
    ],
)
def test_money_dated_before_the_receipt_and_booked_at_our_start_had_paid_before_it(
    received: str, paid: date, amount: int, late: int, outcome: str
) -> None:
    """Review round 9 (new:early-money-before-receipt-on-our-start-said-paid): the notice received
    on our start, or before it, reads the money dated before its receipt as paid before it — on
    d51f10e it was read as paid within the delay, « réglé » though nothing was left to pay when the
    notice was received (OQ-106, founder question 34)."""
    start = date(2025, 9, 15)
    deltas = [Delta(ITEM, "contractual_interest", start, 6846, "opening")]
    if late:
        deltas.append(Delta(ITEM, "late_interest", start, late, "opening"))
    result = _loan(
        *deltas,
        start=start,
        events=(_notice("MED-3", received, 15), DT_3),
        cash=(CashEvent("V0", paid, amount),),
    )
    assert _outcome(result) == outcome


def test_early_money_pays_the_seller_s_late_interest_at_its_own_date() -> None:
    """Review round 9: test_money_dated_before_our_start_pays_at_its_own_date's file with 30,00 €
    of the seller's late interest. P0 (50,00 €, 2025-08-15) is booked at our start on #40's
    interest, not yet due at its date: as the pack books money, it then paid the 30,00 €, and 20,00
    of the 50,00 € of older capital the notice claims. On d51f10e it was read as paying the capital
    whole, « réglé »."""
    start = date(2025, 10, 10)
    late = Delta(ITEM, "late_interest", start, 3000, "opening")
    for amounts, outcome in (
        ((4999,), "counted"),
        ((5000,), "imputation:2025-10-13"),
        ((7999,), "imputation:2025-10-13"),
        ((8000,), "acceleration_regularised"),
        # two payments: the second finds the 30,00 € paid
        ((3000, 4999), "imputation:2025-10-13"),
        ((3000, 5000), "acceleration_regularised"),
    ):
        result = _loan(
            late,
            # a credit on another sum pays none of it
            Delta(ITEM, "contractual_indemnity", start, -3000, "opening"),
            start=start,
            principal=1870358 + 85689 + 5000,
            events=(_notice("MED-0", "2025-08-12", 60), _acc("MED-0", date(2025, 10, 20))),
            cash=[CashEvent(f"P{k}", date(2025, 8, 15 + k), a) for k, a in enumerate(amounts)],
        )
        assert _outcome(result) == outcome


def test_early_money_pays_the_declared_interest_before_the_schedule_s() -> None:
    """Review round 9: MED-0, received 2025-08-15, claims #38's 71,45 € of interest, the opening
    holding 30,00 € of declared interest beside it. P0 (71,45 €, 2025-08-12), as the pack books
    money, paid the 30,00 € first: 30,00 € of #38's stayed unpaid at the receipt, which P1 paid in
    the delay. On the notice's instalments first, none's, nothing was due: undetermined."""
    result = _loan(
        Delta(ITEM, "contractual_interest", START, I38, "opening"),
        Delta(ITEM, "accrued_interest", START, 3000, "opening"),
        events=(_notice("MED-0", "2025-08-15", 20), _acc("MED-0")),
        cash=[CashEvent("P0", date(2025, 8, 12), I38), CashEvent("P1", date(2025, 8, 28), 3000)],
    )
    assert _outcome(result) == (
        "imputation:2025-09-04,before_servicing_start:2025-09-04,"
        "nothing_due:2025-08-15:2025-08-20:paid"
    )


def test_early_money_pays_in_the_order_of_its_own_dates() -> None:
    """Review round 9: P1 (50,00 €, 2025-08-06) came before P0 (30,00 €, 2025-08-12), whatever the
    order both are booked in at our start: P1 paid the 30,00 € of older interest and 20,00 of the
    50,00 € of older capital MED-0 claims, P0 #38's interest, due since 2025-08-10. As the pack
    books them, 30,00 € of the notice's stay unpaid."""
    result = _loan(
        Delta(ITEM, "contractual_interest", START, I38 + 3000, "opening"),
        principal=1956047 + C38 + 5000,
        events=(_notice("MED-0", "2025-07-20", 40), _acc("MED-0")),
        cash=[CashEvent("P0", date(2025, 8, 12), 3000), CashEvent("P1", date(2025, 8, 6), 5000)],
    )
    assert _outcome(result) == ("imputation:2025-08-29,before_servicing_start:2025-08-29")


def test_early_money_pays_no_more_than_the_loan_s_share_of_it() -> None:
    """Review round 9: P0 (50,00 €, 2025-08-06) names PRO-2023-8, whose 20,00 € due it pays first:
    30,00 € of it went to PRO-2022-7, not the 50,00 € of older capital its notice claims, or stayed
    on PRO-2023-8. P1 (20,00 €, in the delay) paid the rest on the notice's instalments first; as
    the pack books it, #38's interest, due before it."""
    case = golden.read_case(CASES / "pack-two-loans-indemnity.yaml")
    events = (_notice("MED-0", "2025-08-07", 20), _acc("MED-0"))
    facts = dataclasses.replace(
        case.facts,
        deltas=(
            Delta(ITEM, "principal", START, 1956047 + C38 + 5000, "opening"),
            Delta(ITEM, "contractual_interest", START, I38, "opening"),
            Delta("PRO-2023-8", "principal", START, 100000 + 2000, "opening"),
        ),
        events=tuple(dataclasses.replace(e, item_id=ITEM) for e in events),
        cash=(
            CashEvent("P0", date(2025, 8, 6), 5000, designation=("PRO-2023-8",)),
            CashEvent("P1", date(2025, 8, 25), 2000, designation=(ITEM,)),
        ),
    )
    result = _run(facts)
    assert [(x.item_id, x.amount_minor) for x in result.cash[0].lines] == [
        ("PRO-2023-8", 2000),
        (ITEM, 3000),
    ]
    assert _outcome(result) == (
        "payment_ahead:2025-08-06,several_debts_imputation:2025-08-27,imputation:2025-08-27,"
        "before_servicing_start:2025-08-27"
    )


def test_a_correction_after_early_money_stays_the_notice_s() -> None:
    """Review round 9 (Q01): 50,00 €, dated before MED-0's receipt (2025-08-07) and #38's due date,
    are booked at our start on the opening's 71,45 € of interest; that interest being #38's, they
    paid the 50,00 € of older capital the notice claims. 20,00 € more interest booked in the delay
    are not paid by them: unpaid whoever's the interest, whichever the imputation."""
    result = _loan(
        Delta(ITEM, "contractual_interest", START, I38, "opening"),
        Delta(ITEM, "contractual_interest", date(2025, 8, 25), 2000, "adjustment"),
        principal=1956047 + C38 + 5000,
        events=(_notice("MED-0", "2025-08-07", 20), _acc("MED-0")),
        cash=(CashEvent("P0", date(2025, 8, 6), 5000),),
    )
    assert _outcome(result) == "counted"


def test_an_instalment_due_on_our_start_is_not_the_opening_s_interest() -> None:
    """Review round 9 (Q07): our start is #39's due day (2025-09-10); MED-0 received 2025-08-07
    claims 50,00 € of older capital, the opening's 71,45 € of interest being older or #38's (due
    2025-08-10). P0 (100,00 €) is dated 2025-08-12, #38's interest due: it pays the 71,45 € first,
    then 28,55 of capital — #39's 68,46 €, posted by us, are not in the opening."""
    start = date(2025, 9, 10)
    result = _loan(
        Delta(ITEM, "contractual_interest", start, I38, "opening"),
        start=start,
        principal=1956047 + C38 + 5000,
        events=(_notice("MED-0", "2025-08-07", 35), _acc("MED-0")),
        cash=(CashEvent("P0", date(2025, 8, 12), 10000),),
    )
    # as the pack books it, 21,45 € short whoever's the interest; on the notice's instalments
    # first, paid when it is #38's
    assert _outcome(result) == "imputation:2025-09-11,before_servicing_start:2025-09-11"


@pytest.mark.parametrize("paid", [date(2025, 8, 6), date(2025, 8, 7)])
def test_early_money_dated_by_the_receipt_is_read_at_its_own_date_too(paid: date) -> None:
    """Review round 9 (Q18): 50,00 € dated by the receipt (2025-08-07), before #38 fell due: the
    opening's 71,45 € of interest being #38's, they paid the 50,00 € of older capital — on both
    imputations; being older, they did not. Whose it is decides, never the imputation."""
    result = _loan(
        Delta(ITEM, "contractual_interest", START, I38, "opening"),
        principal=1956047 + C38 + 5000,
        events=(_notice("MED-0", "2025-08-07", 20), _acc("MED-0")),
        cash=(CashEvent("P0", paid, 5000),),
    )
    decides = _outcome(result).split(",")
    assert decides[0] == "before_servicing_start:2025-08-27"


def test_the_imputation_is_named_when_the_seller_s_payments_decide_too() -> None:
    """Review round 9 (Q17): MED-0, received 2025-08-05 with 9 days (last day 2025-08-14, before our
    start), claims 100,00 € of older capital; P0 (100,00 €, 2025-08-12). As the pack books it, on
    the interest first, 71,45 € of capital is short: unpaid. On the notice's instalments first, the
    interest being #38's, nothing the opening shows is left, and the seller's undated payments
    decide: both are named."""
    result = _loan(
        Delta(ITEM, "contractual_interest", START, I38, "opening"),
        principal=1956047 + C38 + 10000,
        events=(_notice("MED-0", "2025-08-05", 9), _acc("MED-0")),
        cash=(CashEvent("P0", date(2025, 8, 12), 10000),),
    )
    assert _outcome(result).split(",")[:2] == [
        "imputation:2025-08-14",
        "before_servicing_start:2025-08-14",
    ]


def test_the_imputation_is_named_when_it_decides_for_some_share_of_the_interest() -> None:
    """Review round 9 (as Q17): the opening holds 91,45 € of contract interest, up to 71,45 € of it
    #38's, due after MED-0's receipt of 2025-08-05, and 10,00 € the seller declares; P0 pays 50,00 €
    in the delay. Were 50,00 € #38's, MED-0 claimed 41,45 €: paid on its instalments first; as the
    pack books it, 10,00 € pay the declared interest and 1,45 € is short. By each imputation the
    arrears are paid for a large share and not for a small one, but not the same: it decides too."""
    result = _loan(
        Delta(ITEM, "contractual_interest", START, I38 + 2000, "opening"),
        Delta(ITEM, "accrued_interest", START, 1000, "opening"),
        principal=1956047,
        events=(_notice("MED-0", "2025-08-05", 20), _acc("MED-0")),
        cash=(CashEvent("P0", date(2025, 8, 22), 5000),),
    )
    assert _outcome(result) == "imputation:2025-08-25,before_servicing_start:2025-08-25"


def test_the_capital_the_pack_left_unpaid_is_its_reading_at_a_receipt_on_our_start() -> None:
    """Review round 9: received on our start, MED-0 claims 10,00 € of capital and the 30,00 € of
    interest the seller declares, less a 10,00 € credit on the contract interest. P0 (30,00 €,
    2025-08-12) is booked on the declared interest, which leaves the 10,00 € of capital: unpaid,
    whatever the credit; on its instalments first, nothing was due. The imputation decides, not the
    seller's interest."""
    result = _loan(
        Delta(ITEM, "contractual_interest", START, -1000, "opening"),
        Delta(ITEM, "accrued_interest", START, 3000, "opening"),
        principal=1956047 + 1000,
        events=(_notice("MED-0", "2025-08-20", 15), _acc("MED-0")),
        cash=(CashEvent("P0", date(2025, 8, 12), 3000),),
    )
    assert _outcome(result) == ("imputation:2025-09-04,nothing_due:2025-08-20:2025-08-20:unpaid")


def test_a_correction_in_the_delay_never_says_whose_interest_the_opening_held() -> None:
    """Review round 9: the opening's 71,45 € of interest, #38's (due 2025-08-10, after MED-0's
    receipt of 2025-08-07) or older, corrected to nothing in the delay: read at our start as the
    opening held it — older, the notice claimed it and nothing is left; #38's, nothing was due."""
    result = _loan(
        Delta(ITEM, "contractual_interest", START, I38, "opening"),
        Delta(ITEM, "contractual_interest", date(2025, 8, 25), -I38, "adjustment"),
        events=(_notice("MED-0", "2025-08-07", 20), _acc("MED-0")),
    )
    assert _outcome(result) == (
        "before_servicing_start:2025-08-27,nothing_due:2025-08-07:2025-08-20:paid"
    )


@pytest.mark.parametrize(
    ("accrued", "principal", "outcome"),
    [
        # nothing the schedule says unpaid at the receipt but the seller's declared interest
        (
            I38,
            1956047,
            "before_servicing_start:2025-09-09,nothing_due:2025-08-25:2025-08-25:unpaid",
        ),
        (0, 1956047, "acceleration_nothing_due"),
        # #38's capital unpaid: unpaid whoever's the interest
        (I38, 1956047 + C38, "counted"),
    ],
)
def test_the_interest_the_seller_declares_is_never_read_as_nothing_due(
    accrued: int, principal: int, outcome: str
) -> None:
    """Review round 9: a real opening holds the seller's interest échu as `accrued_interest` (EU
    3.10), the only interest it holds; on d51f10e the readings left it out, and a notice received
    with it unpaid « found no instalment unpaid »."""
    deltas = (Delta(ITEM, "accrued_interest", START, accrued, "opening"),) if accrued else ()
    events = (_notice("MED-1", "2025-08-25", 15), _acc("MED-1"))
    assert _outcome(_loan(*deltas, principal=principal, events=events)) == outcome


#: Two loans, each accelerated on its own notice of 2025-09-15 (last day 2025-09-23): PRO-2022-7's
#: #39 (925,35 €), PRO-2023-8's #1 (505,00 €).
TWO = "PRO-2023-8"
UNNAMED = "several_debts_imputation:2025-09-23"
PAID, UNPAID = "acceleration_regularised", "counted"


def _two(*cash: CashEvent, **changes: Any) -> dict[str, str]:
    """How each loan's acceleration was decided."""
    case = golden.read_case(CASES / "pack-two-loans-indemnity.yaml")
    result = _run(dataclasses.replace(case.facts, cash=cash, **changes))
    out: dict[str, str] = {}
    for item in (ITEM, TWO):
        details = {
            s.detail
            for s in result.statuses
            if s.reason == "acceleration_undetermined" and s.item_id == item
        }
        codes = {
            n.code
            for n in result.notes
            if n.item_id == item and n.code.endswith(("_regularised", "_nothing_due"))
        }
        counted = {UNPAID} if any(c.item_id == item for c in result.charges) else set()
        (out[item],) = details | codes | counted
    return out


VIR_DAY = date(2025, 9, 20)


@pytest.mark.parametrize(
    ("cash", "first", "second"),
    [
        ((), UNPAID, UNPAID),
        # one cent less than PRO-2023-8's #1: neither loan's notice complied with
        ((CashEvent("V", VIR_DAY, 50499),), UNPAID, UNPAID),
        ((CashEvent("V", VIR_DAY, 50500),), UNPAID, UNNAMED),
        ((CashEvent("V", VIR_DAY, 92535),), UNNAMED, UNNAMED),
        # both, less one cent; both
        ((CashEvent("V", VIR_DAY, 143034),), UNNAMED, UNNAMED),
        ((CashEvent("V", VIR_DAY, 143035),), PAID, PAID),
        # the debt named: read once, as named
        ((CashEvent("V", VIR_DAY, 92535, designation=(ITEM,)),), PAID, UNPAID),
        ((CashEvent("V", VIR_DAY, 50500, designation=(TWO,)),), UNPAID, PAID),
        # both loans named, in no order (C. civ. 1342-10): as if none was
        ((CashEvent("V", VIR_DAY, 92535, designation=(ITEM, TWO)),), UNNAMED, UNNAMED),
        # a direct payment to the client
        ((CashEvent("V", VIR_DAY, 50500, "direct_payment"),), UNPAID, UNNAMED),
        # made after the last day: in no reading
        ((CashEvent("V", date(2025, 9, 24), 143035),), UNPAID, UNPAID),
        # returned the day it was made, or by the last day: it paid nothing
        ((CashEvent("V", VIR_DAY, 92535, returned_on=VIR_DAY),), UNPAID, UNPAID),
        ((CashEvent("V", VIR_DAY, 92535, returned_on=date(2025, 9, 23)),), UNPAID, UNPAID),
        # one payment named, one not: 505,00 € more pay either loan's
        (
            (
                CashEvent("V", VIR_DAY, 92535, designation=(ITEM,)),
                CashEvent("W", date(2025, 9, 21), 50500),
            ),
            PAID,
            PAID,
        ),
    ],
)
def test_a_payment_naming_no_loan_is_read_on_each_loan_first(
    cash: tuple[CashEvent, ...], first: str, second: str
) -> None:
    """Review round 9 (new:several-loans-imputation-read-one-way): the due debt a payment pays when
    the debtor did not say is the one he « avait le plus d'intérêt d'acquitter » (C. civ. 1342-10),
    which the file does not say (OQ-21): decided only when every order decides the same. On d51f10e
    the pack's order alone was read, the loan issued first."""
    assert _two(*cash) == {ITEM: first, TWO: second}


def test_a_payment_naming_no_loan_doubles_the_readings_within_the_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Review round 9: two orders a reading, each a replay within the nine an acceleration may
    spend; a payment that names its loan, one made after the delay or taken back the day it was
    made, a netting (what it was set against), or a file of one loan, one."""
    calls = _counting(monkeypatch)
    _two(CashEvent("V", VIR_DAY, 1))
    assert len(calls) == 2 * 2
    calls.clear()
    _two(CashEvent("V", VIR_DAY, 1, designation=(ITEM,)))
    assert len(calls) == 2
    calls.clear()
    _two(CashEvent("V", date(2025, 9, 24), 1))
    assert len(calls) == 2
    calls.clear()
    _two(CashEvent("V", VIR_DAY, 1, returned_on=VIR_DAY))
    assert len(calls) == 2
    calls.clear()
    _two(CashEvent("N", VIR_DAY, 1, "netting", lines=((ITEM, "principal", 1),)))
    assert len(calls) == 2
    calls.clear()
    # three transfers whose two dates straddle the last day: two readings, two orders of the debts
    # in the one where they came in time (round 12)
    straddling = [
        CashEvent(
            f"T{k}",
            date(2025, 9, 23),
            1,
            booking=date(2025, 9, 24),
            value=date(2025, 9, 23),
            payment_id=f"T{k}",
        )
        for k in range(3)
    ]
    assert _two(*straddling) == {ITEM: UNPAID, TWO: UNPAID}
    assert len(calls) == 2 * 3
    calls.clear()
    # a credit between the two dates of three, eight readings, two orders of the debts in each:
    # sixteen. Whether an order counts is known from the first (round 10): nine a loan are made
    deltas = golden.read_case(CASES / "pack-two-loans-indemnity.yaml").facts.deltas
    beyond = "readings_beyond_budget:16"
    around = _around(VIR_DAY, 3, 1)
    assert _two(*around, deltas=(*deltas, _credit(VIR_DAY))) == {ITEM: beyond, TWO: beyond}
    assert len(calls) == 2 * 9


def test_a_debt_due_by_our_start_may_be_paid_first_by_early_money() -> None:
    """Review round 9: V (50,00 €, 2025-08-15), booked at our start, may pay the 50,00 € of older
    capital the notice claims or the fee due 2025-08-18; W pays #39 in the delay."""
    facts, _p, _b = _base()
    fee = Item("FEE", "other", date(2025, 8, 18))
    result = _run(
        dataclasses.replace(
            facts,
            items=(*facts.items, fee),
            deltas=(
                Delta(ITEM, "principal", START, 1956047 + 5000, "opening"),
                Delta("FEE", "principal", START, 5000, "opening"),
            ),
            cash=(
                CashEvent("V", date(2025, 8, 15), 5000),
                CashEvent("W", VIR_DAY, 92535, designation=(ITEM,)),
            ),
        )
    )
    # before the notice came V alone, short of #39: something was due
    assert _outcome(result) == UNNAMED


def test_what_decides_is_named_by_every_reading_of_a_delay_before_our_start() -> None:
    """Review round 9 (as Q17): MED-0's delay ended on 2025-08-12, before our start; it claims 50,00
    € of older capital, the opening holding 30,00 € of the seller's late interest too. Money of
    30,00 € came by then on its value date only: with it, 80,00 € leave nothing by both
    imputations; without it, P0's 50,00 € pay the capital on the notice's instalments first only."""
    result = _loan(
        Delta(ITEM, "late_interest", START, 3000, "opening"),
        principal=1956047 + C38 + 5000,
        events=(_notice("MED-0", "2025-08-01", 11), _acc("MED-0")),
        cash=(
            CashEvent("P0", date(2025, 8, 5), 5000),
            CashEvent(
                "P1",
                date(2025, 8, 12),
                3000,
                booking=date(2025, 8, 13),
                value=date(2025, 8, 12),
                payment_id="P1",
            ),
        ),
    )
    assert _outcome(result) == (
        "payment_date:2025-08-13:2025-08-12,imputation:2025-08-12,"
        "before_servicing_start:2025-08-12,nothing_due:2025-08-01:2025-08-01:paid_or_unpaid"
    )


def test_the_debt_paid_first_is_named_beside_the_seller_s_payments() -> None:
    """Review round 9 (as Q17): MED-0's delay ended on 2025-08-12, before our start. V (50,00 €,
    2025-08-05) named no loan: it paid the 50,00 € of older capital the notice claims on PRO-2022-7,
    or the 20,00 € due on PRO-2023-8 first."""
    case = golden.read_case(CASES / "pack-two-loans-indemnity.yaml")
    events = (_notice("MED-0", "2025-08-01", 11), _acc("MED-0"))
    result = _run(
        dataclasses.replace(
            case.facts,
            deltas=(
                Delta(ITEM, "principal", START, 1956047 + C38 + 5000, "opening"),
                Delta(TWO, "principal", START, 100000 + 2000, "opening"),
            ),
            events=tuple(dataclasses.replace(e, item_id=ITEM) for e in events),
            cash=(CashEvent("V", date(2025, 8, 5), 5000),),
        )
    )
    assert _outcome(result) == (
        "several_debts_imputation:2025-08-12,before_servicing_start:2025-08-12,"
        "nothing_due:2025-08-01:2025-08-01:paid_or_unpaid"
    )


def test_the_debt_paid_first_is_named_when_it_decides_for_some_share_of_the_interest() -> None:
    """Review round 9 (as Q17): the opening holds 91,45 € of PRO-2022-7's interest, up to 71,45 € of
    it #38's, due after MED-0's receipt. V, 60,00 € in the delay naming no loan, pays 60,00 € of it,
    or 40,00 € after the 20,00 € due on PRO-2023-8: were 40,00 € #38's, MED-0's 51,45 € are paid or
    not with the debt paid first."""
    case = golden.read_case(CASES / "pack-two-loans-indemnity.yaml")
    events = (_notice("MED-0", "2025-08-05", 20), _acc("MED-0"))
    result = _run(
        dataclasses.replace(
            case.facts,
            deltas=(
                Delta(ITEM, "principal", START, 1956047, "opening"),
                Delta(ITEM, "contractual_interest", START, I38 + 2000, "opening"),
                Delta(TWO, "principal", START, 100000 + 2000, "opening"),
            ),
            events=tuple(dataclasses.replace(e, item_id=ITEM) for e in events),
            cash=(CashEvent("V", date(2025, 8, 22), 6000),),
        )
    )
    assert _outcome(result) == (
        "several_debts_imputation:2025-08-25,before_servicing_start:2025-08-25"
    )


def test_the_debt_paid_first_is_named_when_one_reading_alone_turns_on_it() -> None:
    """Review round 9: P, 925,35 € naming PRO-2022-7, reached the account on the delay's last day by
    its value date, the day after by its booking. By the first it pays the notice's arrears, any
    debt V paid first; by the second they turn on V."""
    late = VIR_DAY + timedelta(days=3)
    p = CashEvent(
        "P",
        late,
        92535,
        booking=late + timedelta(days=1),
        value=late,
        payment_id="P",
        designation=(ITEM,),
    )
    read = _two(CashEvent("V", VIR_DAY, 92535), p)
    assert read[ITEM] == f"payment_date:2025-09-24:2025-09-23,{UNNAMED}"


def test_the_imputation_is_named_whichever_debt_was_paid_first() -> None:
    """Review round 9: 1 430,35 € pay both loans' arrears and PRO-2022-7's 30,00 € of late interest
    but 30,00 €. On PRO-2022-7 first, it is paid by both imputations; on PRO-2023-8 first, only on
    the notice's instalments first."""
    late = Delta(ITEM, "late_interest", START, 3000, "opening")
    deltas = (*golden.read_case(CASES / "pack-two-loans-indemnity.yaml").facts.deltas, late)
    read = _two(CashEvent("V", VIR_DAY, 143035), deltas=deltas)
    assert read[ITEM] == f"{UNNAMED},imputation:2025-09-23"


def test_a_debt_not_yet_due_is_never_paid_first() -> None:
    """Review round 9: the other debts a payment may pay first are the due ones (C. civ. 1342-10
    « d'abord sur les dettes échues »): a fee due after the payment leaves it to the loan; due
    before it, either may be paid first."""
    for due, outcome in (
        (date(2025, 9, 25), PAID),
        (VIR_DAY, UNNAMED),
        (None, UNNAMED),
    ):
        facts, _p, _b = _base()
        fee = Item("FEE", "other", due)
        result = _run(
            dataclasses.replace(
                facts,
                items=(*facts.items, fee),
                deltas=(*facts.deltas, Delta("FEE", "principal", START, 5000, "opening")),
                cash=(CashEvent("V", VIR_DAY, 92535),),
            )
        )
        assert _outcome(result) == outcome


@settings(max_examples=25, deadline=None)
@given(
    amounts=st.lists(
        st.one_of(st.sampled_from([50500, 92535, 143035, 42035]), st.integers(1, 150000)),
        min_size=1,
        max_size=2,
    ),
    offsets=st.lists(st.integers(-8, 4), min_size=2, max_size=2),
)
def test_an_acceleration_is_decided_only_when_every_order_of_the_debts_agrees(
    amounts: list[int], offsets: list[int]
) -> None:
    """Review round 9: decided — counted, regularised, nothing due — only when it is so whichever
    loan each payment pays first; undetermined, naming the debts, only when two orders differ, or
    leave it so themselves: what a payment brings beyond the due of the loan it names may stay on
    it."""
    cash = [
        CashEvent(f"P{k}", VIR_DAY + timedelta(days=offsets[k]), a) for k, a in enumerate(amounts)
    ]
    read = _two(*cash)
    named = [
        _two(*(dataclasses.replace(c, designation=(d,)) for c, d in zip(cash, order, strict=True)))
        for order in itertools.product((ITEM, TWO), repeat=len(cash))
    ]
    for item in (ITEM, TWO):
        seen = {n[item] for n in named}
        left = {x for x in seen if "several_debts_imputation" in x}
        if "several_debts_imputation" in read[item]:
            assert left or len(seen) > 1
        else:
            assert seen - left <= {read[item]}


# -- review round 10: the round-9 verifier's surviving mutants ----------------------------------


@pytest.mark.parametrize(("paid", "outcome"), [(I38 - 1, "counted"), (I38, PAID)])
def test_the_seller_s_share_never_exceeds_the_interest_that_may_be_a_later_one_s(
    paid: int, outcome: str
) -> None:
    """V01: MED-0, received 2025-08-15, claims #38's 71,45 € of interest; no instalment fell due
    between it and our start, so all the opening's interest is the notice's. A cent short in the
    delay leaves it unpaid."""
    result = _loan(
        Delta(ITEM, "contractual_interest", START, I38, "opening"),
        events=(_notice("MED-0", "2025-08-15", 15), _acc("MED-0")),
        cash=[CashEvent("V", date(2025, 8, 25), paid)],
    )
    assert _outcome(result) == outcome


def test_early_money_pays_the_instalments_interest_before_the_legal_interest() -> None:
    """V08: 30,00 € of legal interest in the seller's opening rank after the contract interest (the
    pack's order inside the interest): V (71,45 €, 2025-08-12) had paid #38's when MED-0 was
    received on 2025-08-15. Read before it, 30,00 € would have been unpaid at the receipt."""
    result = _loan(
        Delta(ITEM, "contractual_interest", START, I38, "opening"),
        Delta(ITEM, "legal_interest", START, 3000, "opening"),
        events=(_notice("MED-0", "2025-08-15", 15), _acc("MED-0")),
        cash=[CashEvent("V", date(2025, 8, 12), I38)],
    )
    assert _outcome(result) == "acceleration_nothing_due"


@pytest.mark.parametrize("amount", [3000, -3000])
def test_declared_interest_corrected_after_the_delay_changes_nothing_of_it(amount: int) -> None:
    """V15: the first entry on the seller's declared interest is a correction of 2025-09-26, after
    the last day (2025-09-23): the arrears are read on days that hold none."""
    correction = Delta(ITEM, "accrued_interest", date(2025, 9, 26), amount, "correction")
    events = (_notice("MED-0", "2025-09-15", 8), _acc("MED-0", date(2025, 9, 30)))
    for paid, outcome in ((92_534, "counted"), (92_535, PAID)):
        cash = [CashEvent("V", date(2025, 9, 22), paid)]
        assert _outcome(_loan(correction, events=events, cash=cash)) == outcome


def test_the_declared_interest_may_be_a_later_instalment_s_too() -> None:
    """V16: MED-0 is received on 2025-08-08, before #38 fell due; the opening declares 142,90 € of
    interest, 71,45 of which may be #38's. V (71,45 €, 2025-08-12) then paid all the notice claims,
    or half of it when none is #38's; read as no instalment's, nothing was due."""
    result = _loan(
        Delta(ITEM, "accrued_interest", START, 2 * I38, "opening"),
        events=(_notice("MED-0", "2025-08-08", 15), _acc("MED-0")),
        cash=[CashEvent("V", date(2025, 8, 12), I38)],
    )
    assert _outcome(result) == (
        "before_servicing_start:2025-08-25,nothing_due:2025-08-08:2025-08-20:paid_or_unpaid"
    )


@pytest.mark.parametrize("other", ["legal_interest", "late_interest", "contractual_indemnity"])
def test_early_money_paid_the_interest_owed_that_day_whosesoever_the_opening_s_is(
    other: str,
) -> None:
    """V21: V (71,45 €, 2025-08-05) came before MED-0 (received 2025-08-08) and #38 (2025-08-10),
    30,00 € of another sum, paid after the interest, being due too. The opening's 71,45 € of
    interest are an older instalment's, and V had paid them; or #38's, and the notice claims none:
    nothing was due either way. Always #38's for V, never for the notice, V would have paid the
    other sum first, and 30,00 € of the notice's interest been unpaid."""
    result = _loan(
        Delta(ITEM, "contractual_interest", START, I38, "opening"),
        Delta(ITEM, other, START, 3000, "opening"),
        events=(_notice("MED-0", "2025-08-08", 15), _acc("MED-0")),
        cash=[CashEvent("V", date(2025, 8, 5), I38)],
    )
    assert _outcome(result) == "acceleration_nothing_due"


@pytest.mark.parametrize(
    ("rank", "outcome"),
    [
        ("after_principal", "acceleration_nothing_due"),
        (
            "before_principal",
            "imputation:2025-09-01,nothing_due:2025-08-15:2025-08-20:unpaid",
        ),
    ],
)
def test_early_money_pays_in_the_rank_the_file_s_policy_gives(rank: str, outcome: str) -> None:
    """V22: 30,00 € of the seller's indemnity beside #38's 853,90 € of capital; V (853,90 €,
    2025-08-12) paid the capital whole before MED-0 was received on 2025-08-15 when the claim's
    policy ranks the indemnity after it; ranked before (the pack's default), 30,00 € stay unpaid as
    the pack books the money."""
    result = _loan(
        Delta(ITEM, "contractual_indemnity", START, 3000, "opening"),
        principal=1956047 + C38,
        events=(_notice("MED-0", "2025-08-15", 15), _acc("MED-0")),
        cash=[CashEvent("V", date(2025, 8, 12), C38)],
        allocation_policy={"accessory_rank": rank},
    )
    assert _outcome(result) == outcome


def test_what_may_have_paid_the_notice_s_instalments() -> None:
    """The bound on the words of an undetermined acceleration (`_Arrears.may_be_paid`): the most
    money there, all of it on the instalments the notice claims, those fallen due since it came too;
    a netting, for what it was set against of them."""
    facts, pack, book = _base()

    def arrears(received: str, days: int, *deltas: Delta) -> Any:
        opened = dataclasses.replace(facts, deltas=(*facts.deltas, *deltas), cash=())
        run = replay_module._Run(opened, [pack], book, date(2025, 12, 31), None, None, None)
        receipt = date.fromisoformat(received)
        last = receipt + timedelta(days=days)
        read = run._probe((), facts.items[0], receipt, last, {}, {})
        assert len(read.arrears) == 1
        return read.arrears[0]

    def paid(*money: tuple[int, int, int]) -> list[CashEvent]:
        return [CashEvent(f"C{k}", date(2025, m, d), x) for k, (m, d, x) in enumerate(money)]

    # #39, 925,35 € due on 2025-09-10
    one, on = arrears("2025-09-15", 8), date(2025, 9, 23)
    assert one.may_be_paid(on, paid((9, 10, 92_535)))
    assert not one.may_be_paid(on, paid((9, 10, 92_534)))
    assert one.may_be_paid(on, paid((9, 9, 92_535)))
    assert one.may_be_paid(on, paid((9, 10, 90_000), (9, 23, 2_535)))
    # #40, due after the receipt, is not claimed
    assert one.may_be_paid(date(2025, 10, 10), paid((9, 10, 92_535)))

    def netting(*lines: tuple[str, str, int]) -> list[CashEvent]:
        return [CashEvent("N", date(2025, 9, 12), 200_000, "netting", lines=lines)]

    interest, capital = (ITEM, "contractual_interest", 6_846), (ITEM, "principal", 85_689)
    assert one.may_be_paid(on, netting(interest, capital, ("FEE", "principal", 107_465)))
    assert not one.may_be_paid(on, netting(("FEE", "principal", 107_465), capital))
    assert not one.may_be_paid(on, netting(capital, (ITEM, "late_interest", 6_846)))
    assert not one.may_be_paid(on, netting(interest, ("FEE", "principal", 85_689)))
    # #38's 853,90 € of capital in the opening: our money of before our start is booked on it
    owed = arrears("2025-08-25", 8, Delta(ITEM, "principal", START, 85_390, "opening"))
    assert owed.may_be_paid(date(2025, 9, 2), paid((8, 12, 85_390)))
    assert not owed.may_be_paid(date(2025, 9, 2), paid((8, 12, 85_389)))
    # the seller's 71,45 € of interest may be #38's, due after the notice came: it claims none then
    unsaid = Delta(ITEM, "contractual_interest", START, 7_145, "opening")
    assert arrears("2025-07-15", 45, unsaid).may_be_paid(START, ())
    assert not arrears("2025-08-15", 14, unsaid).may_be_paid(START, ())


_FEE = Item("FEE", "other", None, START)


def _of(item: str, minor: int, on: date = START, component: str = "principal") -> Delta:
    return Delta(item, component, on, minor, "opening" if on == START else "adjustment")


#: Another loan of the file: instalments of 5,00, 10,00, 20,00 and 30,00 € of capital, a tenth of it
#: in interest, due the 10th of July to October; the seller's interest, of the two before our start.
_LOAN_2 = (_of("PRO-2", 6_500), _of("PRO-2", 150, component="contractual_interest"))


def _beside(*deltas: Delta, cash: Sequence[CashEvent] = (), on_start: bool = False) -> Any:
    """The arrears the notice of 2025-09-15 (8 days) claims of example 2's loan, #39, beside a fee
    and another loan, its second instalment due on our start itself or ten days before."""
    facts, pack, book = _base()
    loan = dataclasses.replace(facts.items[0], id="PRO-2")
    left, lines = 6_500, []
    for k, (month, capital) in enumerate(((7, 500), (8, 1_000), (9, 2_000), (10, 3_000)), 1):
        left -= capital
        on = START if on_start and month == START.month else date(2025, month, 10)
        lines.append(ScheduleLine("PRO-2", k, on, capital, capital // 10, left))
    opened = dataclasses.replace(
        facts,
        items=(*facts.items, _FEE, loan),
        schedule=(*facts.schedule, *lines),
        deltas=(*facts.deltas, *deltas),
        cash=(),
    )
    run = replay_module._Run(opened, [pack], book, date(2025, 12, 31), None, None, None)
    read = run._probe(cash, facts.items[0], date(2025, 9, 15), date(2025, 9, 23), {}, {})
    return read.arrears[0]


def test_what_another_debt_owed_a_payment_naming_it() -> None:
    """`_Arrears._owed`, what a payment naming another debt found it to owe at least, whoever paid
    it: by the file's own figures, less what is credited or set off against it, whatever the day."""
    loan = dataclasses.replace(_FEE, id="PRO-2")

    def owed(made: date, *deltas: Delta, cash: Sequence[CashEvent] = ()) -> int:
        return int(_beside(*deltas, cash=cash)._owed(_FEE, made))

    # a fee of 100,00 €, raised by 20,00 € on 2025-09-20, 30,00 € credited on 2025-10-01
    opening = [_of("FEE", 10_000), _of("FEE", 2_000, date(2025, 9, 20))]
    opening.append(_of("FEE", -3_000, date(2025, 10, 1)))
    assert owed(date(2025, 9, 12), *opening[:2]) == 10_000
    assert owed(date(2025, 9, 20), *opening[:2]) == 12_000
    assert owed(date(2025, 9, 12), *opening) == 9_000
    assert owed(date(2025, 9, 20), *opening) == 9_000
    # what no payment may pay is no part of it; an interest credited below nothing is off it all
    held = _of("FEE", 700, component="other_balances")
    assert owed(date(2025, 9, 12), *opening, held) == 9_000
    credit = _of("FEE", -1_500, component="late_interest")
    assert owed(date(2025, 9, 12), *opening, held, credit) == 9_000 + 700 - 1_500
    # a netting is off it, whenever it comes
    set_off = CashEvent("N", date(2025, 9, 22), 500, "netting", lines=(("FEE", "principal", 500),))
    assert owed(date(2025, 9, 12), *opening, cash=(set_off,)) == 8_500
    # each of its lines: 5,00 € of the fee and 2,00 € of its 5,00 € of late interest
    late = _of("FEE", 500, component="late_interest")
    both = (*set_off.lines, ("FEE", "late_interest", 200))
    split = dataclasses.replace(set_off, amount_minor=700, lines=both)
    assert owed(date(2025, 9, 12), _of("FEE", 10_000), late, cash=(split,)) == 9_800
    # a loan owes the capital and interest of its instalments fallen due
    for made, minor in (
        (date(2025, 8, 5), 500 + 50),
        (date(2025, 8, 10), 1_500 + 150),  # the day the second falls due
        (date(2025, 8, 15), 1_500 + 150),
        (START, 1_500 + 150),
        (date(2025, 9, 9), 1_500 + 150),
        (date(2025, 9, 10), 3_500 + 350),
    ):
        assert _beside(*_LOAN_2)._owed(loan, made) == minor, made
    # an instalment due on our start itself is in no opening: owed from that day, never before
    for made, minor in ((date(2025, 8, 5), 550), (date(2025, 8, 19), 550), (START, 1_650)):
        one = _beside(_LOAN_2[0], _of("PRO-2", 50, component="contractual_interest"), on_start=True)
        assert one._owed(loan, made) == minor, made


def test_what_the_other_debts_got_of_the_payments_naming_them() -> None:
    """`_Arrears._elsewhere`, whatever the division: of the payments naming only other debts, all,
    or what these owed when one was last booked, but what the others booked before it paid and that
    is gone since."""
    one = _beside(_of("FEE", 10_000), *_LOAN_2)

    def got(
        *paid: tuple[int, tuple[str, ...], int, int], gone: Sequence[tuple[int, str, int]] = ()
    ) -> int:
        """Payments: amount, debts named, first and last days; those `gone`: day, order, amount."""
        most, booked = [], {}
        for k, (amount, names, first, last) in enumerate(paid):
            x, on = f"P{k}", date(2025, 9, last)
            most.append(CashEvent(x, on, amount, designation=names, payment_id=x))
            booked[x] = readings.Booked((date(2025, 9, first), "5"), (on, "5"), 0)
        for k, (day, order, amount) in enumerate(gone):
            at = (date(2025, 9, day), order)
            booked[f"G{k}"] = readings.Booked(at, at, amount)
        return int(one._elsewhere(most, booked))

    fee, loan = ("FEE",), ("PRO-2",)
    assert got((4_000, fee, 12, 12)) == 4_000
    assert got((15_000, fee, 12, 12)) == 10_000
    # none of what may have gone to the loan read, or to any debt
    assert (
        got((4_000, (*fee, ITEM), 12, 12), (4_000, (), 12, 12), (1, (readings.ANY,), 12, 12)) == 0
    )
    # two of them, and one of two debts: together, no more than the debts one of them names owed
    assert got((6_000, fee, 12, 12), (7_000, fee, 13, 13)) == 10_000
    assert got((3_000, fee, 12, 12), (4_000, fee, 13, 13)) == 7_000
    assert got((12_000, (*fee, *loan), 12, 12)) == 12_000
    assert got((20_000, (*fee, *loan), 12, 12)) == 13_850
    assert got((9_000, fee, 12, 12), (9_000, loan, 12, 12)) == 9_000 + 3_850
    assert got((9_000, fee, 12, 12), (9_000, (*fee, *loan), 12, 12)) == 10_000
    # what the other loan owed the first day it may have been paid
    assert got((9_000, loan, 9, 12)) == 1_650
    # the debt paid by money booked before, gone since; never by what came after, nor by its own
    assert got((9_000, fee, 12, 12), gone=((11, "9", 3_000),)) == 7_000
    assert got((9_000, fee, 12, 12), gone=((12, "4", 3_000), (12, "6", 5_000))) == 7_000
    assert got((9_000, fee, 11, 14), gone=((13, "9", 3_000),)) == 7_000
    assert got((9_000, fee, 12, 12), gone=((13, "1", 3_000),)) == 9_000
    assert got((9_000, fee, 12, 12), (500, fee, 12, 12), gone=((11, "9", 12_000),)) == 0
    assert got((9_000, (*fee, *loan), 12, 12), gone=((11, "9", 4_000),)) == 6_000
    own = readings.Booked((date(2025, 9, 12), "5"), (date(2025, 9, 14), "5"), 20_000)
    paid = CashEvent("P", date(2025, 9, 14), 9_000, designation=fee, payment_id="P")
    assert one._elsewhere([paid], {"P": own}) == 9_000


def test_a_netting_pays_what_it_was_set_against_whatever_the_other_debts_got() -> None:
    """`_Arrears.may_be_paid`: 40,00 € set off against the loan's capital before #39 fell due,
    40,00 € naming the fee, 885,35 € on the loan: they pay the 925,35 € of #39, and a cent less in
    no division, the fee having got its 40,00 €. They are off the payments, never off the
    netting."""
    on = date(2025, 9, 12)
    set_off = CashEvent(
        "N", date(2025, 9, 8), 4_000, "netting", lines=((ITEM, "principal", 4_000),)
    )
    fee = CashEvent("P", on, 4_000, designation=("FEE",), payment_id="P", order="5")
    paid = CashEvent("Q", on, 88_535, designation=(ITEM,), payment_id="Q", order="6")
    for minor, enough in ((88_534, False), (88_535, True)):
        cash = (set_off, fee, dataclasses.replace(paid, amount_minor=minor))
        one = _beside(_of("FEE", 10_000), cash=cash)
        booked = readings.booked_by(cash, (), date(2025, 9, 15), date(2025, 9, 14))
        assert one.may_be_paid(date(2025, 9, 15), cash, booked) is enough


def test_a_payment_naming_a_loan_whose_instalment_fell_due_since_may_have_paid_this_one() -> None:
    """new:nothing-due-left-out-when-another-loan-s-instalment-falls-due-on-our-start. #38's
    853,90 € unpaid by our opening; the notice received on our start itself; the interest of another
    loan's instalment, 50,00 €, due that day; 853,90 € of 2025-08-18 naming that loan, which owed
    nothing yet: kept by that loan, or on #38, all of it: « rien n'était dû » is among what is said
    possible, left out on 38dd832. 803,90 € may not have paid it, whatever came since."""
    facts, _p, _b = _base()
    loan = dataclasses.replace(facts.items[0], id="PRO-2")
    lines = (
        ScheduleLine("PRO-2", 1, START, 0, 5_000, 6_000),
        ScheduleLine("PRO-2", 2, date(2026, 9, 20), 6_000, 60, 0),
    )
    since = CashEvent("Q", date(2025, 8, 25), 5_000, designation=(ITEM,), payment_id="Q", order="2")
    owing = dataclasses.replace(
        facts,
        items=(*facts.items, loan),
        schedule=(*facts.schedule, *lines),
        deltas=(
            Delta(ITEM, "principal", START, 1_956_047 + 85_390, "opening"),
            _of("PRO-2", 6_000),
        ),
        events=(_notice("N", START.isoformat(), 30), _acc("N", date(2025, 10, 15))),
    )
    imputed = "payment_ahead:2025-08-18,several_debts_imputation:2025-09-19"
    for minor, later, said in (
        (85_390, (), f"{imputed},nothing_due:2025-08-20:2025-08-20:unpaid"),
        (85_390, (since,), f"{imputed},nothing_due:2025-08-20:2025-08-20:paid_or_unpaid"),
        (80_390, (since,), imputed),
    ):
        paid = CashEvent(
            "P",
            START,
            minor,
            designation=("PRO-2",),
            booking=date(2025, 8, 18),
            payment_id="P",
            order="1",
        )
        result = _run(dataclasses.replace(owing, cash=(paid, *later)))
        details = {
            s.detail
            for s in result.statuses
            if s.reason == "acceleration_undetermined" and s.item_id == ITEM
        }
        assert details == {said}, (minor, later)


# -- the prescription's start: the first unpaid instalment (OQ-107, OQ-121) ------------------------


def _starts(result: Replay, item: str = ITEM) -> list[tuple[date, date]]:
    return [(x.start, x.date) for x in result.limitation if x.item_id == item]


def test_payments_before_our_start_are_booked_in_the_order_they_were_credited() -> None:
    """On the stack (the professional prescription's start read with them as posted). #38's 853,90 €
    and a fee of 100,00 € due at our start; Q, 100,00 € credited on 2025-08-18, posted
    before P, 853,90 € credited on 2025-08-12; the bank takes Q back on 2025-09-05; W, 925,35 € on
    2025-09-10, pays #39. P paid #38 and Q the fee, unpaid again: no instalment is, and the five
    years run from the acceleration. As posted, Q paid 100,00 € of #38, unpaid from 2025-09-05: the
    start was read on #39's due date, 2025-09-10, too early."""
    facts, _p, _b = _base()

    def paid(name: str, day: int, minor: int, order: str, **more: Any) -> CashEvent:
        on = date(2025, 8, day)
        return CashEvent(name, START, minor, order=order, payment_id=name, booking=on, **more)

    facts = dataclasses.replace(
        facts,
        items=(*facts.items, Item("FEE", "other", None, date(2025, 8, 1))),
        deltas=(
            Delta(ITEM, "principal", START, 1_956_047 + 85_390, "opening"),
            Delta("FEE", "principal", START, 10_000, "opening"),
        ),
        events=(_acc(None, date(2025, 9, 25)),),
        cash=(
            paid("Q", 18, 10_000, "1", returned_on=date(2025, 9, 5)),
            paid("P", 12, 85_390, "2"),
            CashEvent("W", date(2025, 9, 10), 92_535, designation=(ITEM,)),
        ),
    )
    result = _run(facts, date(2025, 9, 30))
    assert [
        (c.cash_id, x.item_id, x.component, x.amount_minor) for c in result.cash for x in c.lines
    ] == [
        ("P", ITEM, "principal", 85_390),
        ("Q", "FEE", "principal", 10_000),
        ("W", ITEM, "contractual_interest", 6_846),
        ("W", ITEM, "principal", 85_689),
    ]
    assert result.balances == {(ITEM, "principal"): 1_870_358, ("FEE", "principal"): 10_000}
    assert _starts(result) == [(date(2025, 9, 25), date(2030, 9, 25))]
    # the booking date, never the value date: the calculation's two readings compare on one order
    valued = tuple(
        dataclasses.replace(c, booking=START, value=c.booking) if c.booking else c
        for c in facts.cash
    )
    booked = _run(dataclasses.replace(facts, cash=valued), date(2025, 9, 30))
    assert [c.cash_id for c in booked.cash] == ["Q", "P", "W"]
    # from our start, as posted: one allocated again after a bank return is of the return's day
    day = date(2025, 9, 12)
    again = [
        CashEvent("R", day, 100, order="1", payment_id="R", booking=day),
        CashEvent("S", day, 100, order="2", payment_id="S", booking=date(2025, 9, 1), again=True),
    ]
    since = _run(dataclasses.replace(facts, cash=tuple(again)), date(2025, 9, 30))
    assert [c.cash_id for c in since.cash] == ["R", "S"]
    # read at the value dates that come first, two valued before our start and booked after it are
    # booked on it by the days they were credited too, whichever was posted first
    late = [
        CashEvent(
            x, date(2025, 8, 18), 100, order=x, booking=date(2025, 8, d), value=date(2025, 8, 18)
        )
        for x, d in (("T", 25), ("U", 22))
    ]
    credited = _run(dataclasses.replace(facts, cash=tuple(late)), date(2025, 9, 30)).cash
    assert [(c.cash_id, c.date) for c in credited] == [("U", START), ("T", START)]


def test_an_invoice_file_books_the_payments_before_our_start_as_posted() -> None:
    """Its pack reads no unpaid instalment: the ledger's order, so that a payment booked on our
    start and valued before it has one reading (M3b-1 follow-up): 365,11 € valued on 2026-04-15,
    posted after 2,00 € booked before our start."""
    doc = yaml.safe_load((VALUE_DATE / f"{RETURNED}.yaml").read_text(encoding="utf-8"))
    names = {
        "F-0": ("2026-06-05", "171.65"),
        "F-1": ("2026-07-31", "161.14"),
        "F-2": ("2026-07-06", "480.31"),
    }
    doc["as_of"], doc["expected"] = "2026-07-13", {}
    doc["inputs"]["items"] = [
        {"id": n, "kind": "invoice", "issue_date": "2026-05-06", "due_date": due}
        for n, (due, _amount) in names.items()
    ]
    doc["inputs"]["openings"] = [
        {"item": n, "component": "principal", "date": "2026-04-20", "amount": amount}
        for n, (_due, amount) in names.items()
    ]
    paid = {"kind": "payment", "date": "2026-04-20"}
    doc["inputs"]["cash"] = [
        {"id": "C0", **paid, "amount": "365.11", "order": 9, "value_date": "2026-04-15"},
        {"id": "C1", **paid, "amount": "3.30", "order": 7, "returned_on": "2026-05-23"},
        {"id": "C2", **paid, "date": "2026-04-18", "amount": "2.00", "order": 8},
    ]
    booked, earlier = (_run_doc(x, RETURNED) for x in (doc, _literal(doc)))
    assert [c.cash_id for c in booked.cash] == ["C1", "C2", "C0"]
    assert [c.cash_id for c in earlier.cash] == ["C1", "C2", "C0"]
    assert booked.totals() == earlier.totals()


def test_a_reading_cut_before_an_unpaid_instalment_dates_no_prescription() -> None:
    """Found on the consumer loans (M3b-4 review round 8; OQ-121). Nothing paid since our start: #39
    (2025-09-10) is the first unpaid, the acceleration of 2025-09-30 comes after it. Once the file
    is hors calcul or our servicing ended before #39, whether it was paid is not read: no date,
    never the acceleration's in its place, a later one; from #39 on, it is read."""
    facts, _p, _b = _base()
    base = dataclasses.replace(facts, events=(_acc(None, date(2025, 9, 30)),))
    read = [(date(2025, 9, 10), date(2030, 9, 10))]
    assert _starts(_run(base)) == read
    for day, starts in ((5, []), (10, []), (11, read)):
        on = date(2025, 9, day)
        judged = (*base.events, Event("J", "judgment", on))
        assert _starts(_run(dataclasses.replace(base, events=judged))) == starts, day
        assert _starts(_run(dataclasses.replace(base, servicing_end=on))) == starts, day
    # without a table (none imported, none rebuilt) no instalment is read
    assert _starts(_run(dataclasses.replace(base, schedule=()))) == []
    # a loan outside the pack's span is computed from no day of ours
    old = dataclasses.replace(facts.items[0], issue_date=date(2015, 6, 1))
    other = dataclasses.replace(old, id="PRO-2", issue_date=date(2022, 6, 1))
    assert _starts(_run(dataclasses.replace(base, items=(old, other)))) == []
    # the acceleration came first: it starts the period, whatever fell due since
    first = dataclasses.replace(
        base, events=(_acc(None, date(2025, 9, 8)), Event("J", "judgment", date(2025, 9, 5)))
    )
    assert _starts(_run(first)) == [(date(2025, 9, 8), date(2030, 9, 8))]
    # unpaid by our opening, the start is known whatever the cut
    owing = dataclasses.replace(
        base,
        deltas=(Delta(ITEM, "principal", START, 1_956_047 + 85_390, "opening"),),
        servicing_end=date(2025, 9, 5),
    )
    assert _starts(_run(owing)) == [(date(2025, 8, 10), date(2030, 8, 10))]
    # a rule that starts again after an event (the consumers' forclusion) reads what is due after;
    # one of another anchor gets no date after the first instalment not read, #39 before #40 — but
    # one of the acceleration's day is no longer due then
    _f, pack, book = _base()
    [line] = pack.content["limitation"]
    due = dataclasses.replace(facts.items[0], due_date=date(2025, 9, 20))
    anchors = {"from": ["first_unregularised_incident_computed", "item.due_date"]}
    again = {"restart_after": ["acknowledgement"]}
    for changed, accelerated, first_day in (
        (again, date(2025, 9, 30), date(2025, 9, 30)),
        (anchors, date(2025, 10, 30), None),
        (anchors, date(2025, 9, 10), date(2025, 9, 20)),
    ):
        ended = dataclasses.replace(
            base,
            items=(due,),
            events=(_acc(None, accelerated), Event("K", "acknowledgement", date(2025, 9, 15))),
            servicing_end=date(2025, 9, 5),
        )
        content = {**pack.content, "limitation": [{**line, **changed}]}
        packs = [dataclasses.replace(pack, content=content)]
        got = _starts(replay(ended, packs, book, through=date(2025, 12, 31)))
        assert [x for x, _end in got] == ([first_day] if first_day else []), accelerated
