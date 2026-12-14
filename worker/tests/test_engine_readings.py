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
        # one received before the acceleration's notice is no later notice
        ([_notice("N", "2025-09-15", 8), _notice("N2", "2025-09-14", 30)], None),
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
    found = rules.later_notice(acc, notice, events, REQUIRES, ITEM)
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
        found = rules.later_notice(acc, notice, events, REQUIRES, ITEM, _weekdays)
        assert found is not None and found.id == ids[1], ids
        assert rules.acceleration_cause(acc, events, REQUIRES, ITEM, _weekdays) == (
            "later_notice:2025-10-10:2025-10-20"
        )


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

    def counting(self: Any, *args: Any, **kwargs: Any) -> str:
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
    assert _statuses(result, "acceleration_undetermined") == [
        (ITEM, "contractual_indemnity", "before_servicing_start:2025-09-23"),
        (ITEM, "late_interest", "before_servicing_start:2025-09-23"),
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
    said: « le prêt continue selon son tableau » would be false that day."""
    # MED-1's delay ends before PAY-1 (2025-09-20): counted; MED-2's holds it: undetermined
    runs = [_two_on_one_day("pack-pending-matched.yaml", f) for f in ("MED-1", "MED-2")]
    assert _said(runs[0]) == _said(runs[1])
    statuses, notes, totals = _said(runs[0])
    assert statuses == [] and totals["total"] == 2096150
    assert ("payment_pending", "", "", date(2025, 9, 20), "matched:PAY-1") in notes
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
    assert sorted((n.item_id, n.detail) for n in runs[0].notes if n.code == "payment_pending") == [
        (ITEM, "matched:PAY-0"),
        (ITEM, "matched:PAY-1"),
    ]
    # VIR-R (2025-09-20) pays #39 in MED-2's delay, not in MED-1's: counted, MED-2's not said
    runs = [_two_on_one_day("pack-regularised.yaml", f) for f in ("MED-1", "MED-2")]
    assert _said(runs[0]) == _said(runs[1])
    statuses, notes, totals = _said(runs[0])
    assert statuses == [] and runs[0].charges
    assert [n for n in notes if n[0] == "acceleration_regularised"] == []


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
