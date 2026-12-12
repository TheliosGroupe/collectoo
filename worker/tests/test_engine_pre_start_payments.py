"""M3b-4 review round 11 (new:pre-start-payment-in-a-delay-ended-before-our-start-read-at-our-start;
brief B2): a payment made before our servicing start, against a notice's delay that ended before it.

The ledger dates the allocation of a bank payment booked before our start on our start
(`engine_db.allocation_day` leaves it there); its own dates are `CashEvent.booking` and `value`. The
delay is read at its own (`CashEvent.made_on`): made inside the delay, it paid by its last day;
made after it, it is not there (`readings.in_time`).

The consumer loan (10 000,00 €, 6 %, 48 months of 234,85 € from 2023-04-05), our start 2025-08-20,
a notice received 2025-07-10 giving 15 days (last day 2025-07-25). At our start the capital not yet
due is 4 246,66 € (after #29, due 2025-08-05, inside the delay's reading: #29 is not the notice's).
An opening of 4 700,00 € shows 453,34 € due, 218,49 € of it older than #29 (453,34 - 234,85): the
notice's arrears, paid by then or not."""

from __future__ import annotations

import dataclasses
import itertools
from datetime import date, timedelta

import pytest
from engine_helpers import consumer, loan_events, notice, pro, tables
from hypothesis import given, settings
from hypothesis import strategies as st
from test_engine_forclusion import PRE
from test_engine_rules import _two_loans

from collectoo_worker import rule_packs
from collectoo_worker.engine import facts as f
from collectoo_worker.engine import readings
from collectoo_worker.engine.replay import Replay, replay

PRO = rule_packs.load_file(
    rule_packs.RULE_PACKS / "professional_loan.professional_credit" / "2016-10-01.r1.yaml"
)
START = date(2025, 8, 20)
RECEIVED = date(2025, 7, 10)
LAST = date(2025, 7, 25)
ACCELERATION = date(2025, 9, 1)
THROUGH = date(2026, 3, 10)
OPENING = 470_000
BEFORE_US = f"before_servicing_start:{LAST.isoformat()}"
IN_DELAY, AFTER = date(2025, 7, 15), date(2025, 8, 5)


def _paid(  # noqa: PLR0913 - a payment's dates, its fate, its rank
    booking: date,
    amount: int = 100_000,
    *,
    value: date | None = None,
    returned: date | None = None,
    undone: date | None = None,
    rank: int = 0,
    payment: str = "P",
) -> f.CashEvent:
    """As the loader gives it: dated our start, its two dates beside it."""
    return f.CashEvent(
        f"{payment}{rank}",
        START,
        amount,
        payment_id=payment,
        order=f"{rank:03d}",
        booking=booking,
        value=value,
        returned_on=START if undone is not None else returned,
        undone_on=undone,
    )


def _own(cash: tuple[f.CashEvent, ...]) -> tuple[f.CashEvent, ...]:
    """The same payments dated on their own earlier date (as the golden cases give them)."""
    return tuple(
        dataclasses.replace(
            c,
            date=c.days()[0],
            returned_on=c.days()[0] if c.undone_on is not None else c.returned_on,
        )
        for c in cash
    )


def _run(
    cash: tuple[f.CashEvent, ...],
    *,
    opening: int = OPENING,
    acceleration: date = ACCELERATION,
    extra: tuple[f.Event, ...] = (),
) -> Replay:
    facts = consumer(
        principal=opening, events=(*loan_events(RECEIVED, acceleration), *extra), cash=cash
    )
    return replay(facts, [PRE], tables(), through=THROUGH)


def _read(result: Replay) -> str:
    """`counted`, or what leaves the acceleration undetermined."""
    details = {s.detail for s in result.statuses if s.reason == "acceleration_undetermined"}
    if not details:
        return "counted"
    assert not result.lines and not result.charges  # blocked: no line, no indemnity
    (detail,) = details
    return detail


@pytest.mark.parametrize(
    ("cash", "read"),
    [
        # nothing paid since the opening: the notice's 218,49 € are unpaid whenever the seller was
        ((), "counted"),
        # made inside the delay, on its last day, the day after it
        ((_paid(IN_DELAY),), BEFORE_US),
        ((_paid(LAST),), BEFORE_US),
        ((_paid(LAST + timedelta(days=1)),), "counted"),
        ((_paid(AFTER),), "counted"),
        # 218,49 € pay the notice's arrears; a cent less does not
        ((_paid(IN_DELAY, 21_849),), BEFORE_US),
        ((_paid(IN_DELAY, 21_848),), "counted"),
        # two payments, one of them after the delay: read apart
        ((_paid(IN_DELAY, 21_848), _paid(AFTER, 1, payment="Q", rank=1)), "counted"),
        ((_paid(IN_DELAY, 21_848), _paid(LAST, 1, payment="Q", rank=1)), BEFORE_US),
        # its two dates on either side of the last day: each reading
        (
            (_paid(date(2025, 7, 24), value=date(2025, 7, 28)),),
            f"payment_date:2025-07-24:2025-07-28,{BEFORE_US}",
        ),
        (
            (_paid(date(2025, 7, 28), value=date(2025, 7, 24)),),
            f"payment_date:2025-07-28:2025-07-24,{BEFORE_US}",
        ),
        # both after it, or both inside: one reading
        ((_paid(date(2025, 7, 28), value=date(2025, 7, 29)),), "counted"),
        ((_paid(date(2025, 7, 22), value=date(2025, 7, 24)),), BEFORE_US),
        # taken back since (« désimputé »): read both ways; one made after the delay, no reading
        (
            (_paid(IN_DELAY, undone=date(2025, 9, 3)),),
            f"payment_taken_back:2025-07-15,{BEFORE_US}",
        ),
        ((_paid(AFTER, undone=date(2025, 9, 3)),), "counted"),
        # there on the last day, returned by the bank after it, whether the ledger dates the return
        # our start or later: it paid by the last day, as any payment returned later
        ((_paid(IN_DELAY, returned=START),), BEFORE_US),
        ((_paid(IN_DELAY, returned=date(2025, 9, 10)),), BEFORE_US),
        ((_paid(AFTER, returned=START),), "counted"),
    ],
)
def test_a_delay_ended_before_our_start_reads_each_payment_at_its_own_date(
    cash: tuple[f.CashEvent, ...], read: str
) -> None:
    """The finding's file (1 000,00 € booked 2025-07-15) was « counted »: late interest and the
    D312-16 indemnity claimed on a notice the file does not show left without effect."""
    assert _read(_run(cash)) == read
    assert _read(_run(_own(cash))) == read


def test_the_finding_s_figures() -> None:
    """Undetermined: the capital alone (4 700,00 - 453,34 = 4 246,66 €; 546,66 € wait: nothing else
    is due). Made after the delay, the acceleration counts: 4 246,66 x 6 % x 189/365 = 131,94 € from
    2025-09-02, 4 246,66 x 8 % = 339,73 €, 4 718,33 €."""
    blocked, counted = _run((_paid(IN_DELAY),)), _run((_paid(AFTER),))
    assert blocked.totals()["total"] == 424_666
    assert not blocked.lines and not blocked.charges
    assert [(x.component, x.start, x.days, x.amount_minor) for x in counted.lines] == [
        ("late_interest", date(2025, 9, 2), 189, 13_194)
    ]
    assert [(c.component, c.amount_minor) for c in counted.charges] == [
        ("statutory_indemnity", 33_973)
    ]
    assert counted.totals()["total"] == 471_833


@pytest.mark.parametrize("opening", [424_665, 424_666, 430_000, 448_151])
def test_a_payment_made_after_the_delay_is_not_there_whatever_it_paid(opening: int) -> None:
    """An opening showing nothing of the notice's unpaid (up to 4 246,66 + 234,85 = 4 481,51 €) with
    the seller's acceleration of 2025-08-01: undetermined, when the seller was paid is not said. A
    payment made after the delay changes nothing to that: it paid capital the acceleration released
    (added back whole, it made 500,00 € of « arrears », and the acceleration counted)."""
    acceleration = date(2025, 8, 1)
    assert _read(_run((), opening=opening, acceleration=acceleration)) == BEFORE_US
    late = (_paid(AFTER, 50_000),)
    assert _read(_run(late, opening=opening, acceleration=acceleration)) == BEFORE_US
    assert _read(_run(_own(late), opening=opening, acceleration=acceleration)) == BEFORE_US
    if opening == 448_151:  # a cent more: #28's, unpaid whenever the seller was
        assert _read(_run(late, opening=opening + 1, acceleration=acceleration)) == "counted"


@pytest.mark.parametrize(
    ("opening", "cash", "read"),
    [
        (424_666, (), "regularised"),
        (430_000, (), "counted"),
        (430_000, (_paid(AFTER, 5_334),), "regularised"),
        (430_000, (_paid(AFTER, 5_333),), "counted"),
        (430_000, (_paid(date(2025, 8, 14), 5_334, returned=date(2025, 8, 25)),), "regularised"),
    ],
)
def test_a_delay_ending_on_our_start_is_read_whole(
    opening: int, cash: tuple[f.CashEvent, ...], read: str
) -> None:
    """A notice received on 2025-08-05 giving 15 days ends on our start, 2025-08-20: every payment
    before it, the seller's included, was made by its last day. Of an opening of 4 300,00 €, 53,34 €
    are due; nothing of one of 4 246,66 €: regularised, never « à vérifier »."""
    events = loan_events(date(2025, 8, 5), ACCELERATION)
    result = replay(
        consumer(principal=opening, events=events, cash=cash), [PRE], tables(), through=THROUGH
    )
    regularised = [(n.date, n.detail) for n in result.notes if n.code == "acceleration_regularised"]
    assert regularised == ([(START, "2025-08-05")] if read == "regularised" else [])
    assert result.statuses == ()
    assert bool(result.lines) is (read == "counted")


def test_the_professional_loan_reads_the_same() -> None:
    """50 000,00 €, 4,2 %, 60 months of 925,35 €: at our start the capital not yet due is
    19 560,47 € (after #38, due 2025-08-10); of an opening of 21 000,00 €, 1 439,53 € are due,
    514,18 € of them older than #38: paid inside the delay or not."""
    events = loan_events(RECEIVED, ACCELERATION)

    def read(cash: tuple[f.CashEvent, ...]) -> str:
        facts = pro(principal=2_100_000, events=events, cash=cash)
        return _read(replay(facts, [PRO], tables(), through=THROUGH))

    assert read((_paid(IN_DELAY, 51_418),)) == BEFORE_US
    assert read((_paid(IN_DELAY, 51_417),)) == "counted"
    assert read((_paid(AFTER, 51_418),)) == "counted"


@pytest.mark.parametrize("acceleration", [START - timedelta(1), START, START + timedelta(1)])
def test_an_acceleration_is_not_there_when_its_own_delay_is_read(acceleration: date) -> None:
    """Accelerated on our start itself, the delay read on that day: the acceleration being decided
    came after the last day, so its indemnity (339,73 €; 1 050,00 € for the professional loan) takes
    nothing of the payment made inside the delay: it did, and the acceleration let itself count."""
    events = loan_events(RECEIVED, acceleration)
    cases = ((consumer, 470_000, PRE, 21_849), (pro, 2_100_000, PRO, 51_418))
    for loan, opening, pack, arrears in cases:
        for amount, read in ((arrears, BEFORE_US), (arrears - 1, "counted")):
            facts = loan(principal=opening, events=events, cash=(_paid(IN_DELAY, amount),))
            assert _read(replay(facts, [pack], tables(), through=THROUGH)) == read


def test_an_earlier_acceleration_found_not_to_count_takes_nothing_either() -> None:
    """53,34 € due at our start. Regularised on 2025-09-08 inside the delay of the notice received
    on 2025-09-03 (last day 2025-09-11), the acceleration of 2025-09-15 does not count; that payment
    returned on 2025-09-20 and made again on 2025-09-25, inside the delay of the notice received on
    2025-09-01 (last day 2025-10-01), the acceleration of 2025-11-05 does not either: in its
    reading, the first one's indemnity takes nothing."""
    events = (
        notice(date(2025, 9, 1), sent=date(2025, 9, 1), days=30, id="M2"),
        notice(date(2025, 9, 3), sent=date(2025, 9, 3), days=8, id="M1"),
        f.Event("A1", "acceleration", date(2025, 9, 15), details={"notice_event_id": "M1"}),
        f.Event("A2", "acceleration", date(2025, 11, 5), details={"notice_event_id": "M2"}),
    )
    cash = (
        f.CashEvent("P1", date(2025, 9, 8), 5_334, returned_on=date(2025, 9, 20)),
        f.CashEvent("P2", date(2025, 9, 25), 5_334),
    )
    facts = consumer(principal=430_000, events=events, cash=cash)
    result = replay(facts, [PRE], tables(), through=THROUGH)
    assert [n.date for n in result.notes if n.code == "acceleration_regularised"] == [
        date(2025, 9, 11)
    ]
    assert not result.charges and not [x for x in result.lines if x.component == "late_interest"]


def test_another_loan_s_acceleration_after_the_delay_takes_nothing() -> None:
    """Two loans, L-2 accelerated on its own notice. The delay of L-1's ended before our start:
    accelerated on our start or before it but after that day, L-2 takes nothing of the 600,00 € made
    inside it; it does not pay L-1's 218,49 € when it is made after it. A delay ending after our
    start (2025-09-25), 576,38 € paid that day pay the two loans' arrears (each 53,34 € at our start
    and 234,85 € of #30): regularised when L-2 is accelerated the day after; on that day, L-2's is
    there before the day's payment, which its indemnity takes first (unchanged by the round)."""

    def l_1(result: Replay) -> str:
        details = {
            s.detail
            for s in result.statuses
            if s.item_id == "L-1" and s.reason == "acceleration_undetermined"
        }
        if details:
            return "".join(details)
        noted = {n.item_id for n in result.notes if n.code == "acceleration_regularised"}
        return "regularised" if "L-1" in noted else "counted"

    def read(
        opening: int, ours: tuple[date, date], theirs: tuple[date, date], cash: f.CashEvent
    ) -> str:
        first, last = ours[0], ours[1]
        events = (
            notice(first, sent=first, days=15, id="M1", item="L-1"),
            notice(theirs[0], sent=theirs[0], days=8, id="M2", item="L-2"),
            f.Event("A1", "acceleration", last, "L-1", {"notice_event_id": "M1"}),
            f.Event("A2", "acceleration", theirs[1], "L-2", {"notice_event_id": "M2"}),
        )
        facts = _two_loans(consumer(principal=opening, events=events, cash=(cash,)), "L-2")
        return l_1(replay(facts, [PRE], tables(), through=THROUGH))

    for accelerated in (date(2025, 8, 1), START - timedelta(days=1), START):
        theirs = (date(2025, 7, 1), accelerated)
        made = _paid(IN_DELAY, 60_000)
        assert read(OPENING, (RECEIVED, ACCELERATION), theirs, made) == BEFORE_US
        after = _paid(AFTER, 60_000)
        assert read(OPENING, (RECEIVED, ACCELERATION), theirs, after) == "counted"
    for day, expected in ((25, "counted"), (26, "regularised")):
        theirs = (date(2025, 9, 1), date(2025, 9, day))
        cash = f.CashEvent("P", date(2025, 9, 25), 57_638)
        assert read(430_000, (date(2025, 9, 10), date(2025, 10, 3)), theirs, cash) == expected


def test_a_payment_moved_inside_the_delay_is_noted_with_its_moves() -> None:
    """Désimputé on 2025-09-03 and allocated again, both dated our start by the ledger: made inside
    the delay, its move is noted with its own date; its live allocation is read."""
    again = (_paid(IN_DELAY, undone=date(2025, 9, 3)), _paid(IN_DELAY, rank=1))
    result = _run(again)
    assert _read(result) == BEFORE_US
    assert [(n.date, n.detail) for n in result.notes if n.code == "payment_moved"] == [
        (IN_DELAY, "2025-09-03")
    ]
    late = _run((_paid(AFTER, undone=date(2025, 9, 3)), _paid(AFTER, rank=1)))
    assert [n for n in late.notes if n.code == "payment_moved"] == []


def test_a_payment_moved_beyond_three_times_is_bounded_by_its_own_date() -> None:
    def moved(booking: date) -> tuple[f.CashEvent, ...]:
        undone = [_paid(booking, undone=date(2025, 9, 1 + k), rank=k) for k in range(4)]
        return (*undone, _paid(booking, rank=9))

    assert _read(_run(moved(IN_DELAY))) == "payment_moves_beyond_three:2025-07-15"
    assert _read(_run(moved(AFTER))) == "counted"  # made after the delay: no reading


def test_the_rest_of_a_payment_returned_in_part_is_not_read_twice() -> None:
    """218,48 € made inside the delay, returned in part, 218,47 € allocated again: 218,48 € were
    there on the last day (a cent short of the notice's), never 436,95 €."""
    rest = (
        _paid(IN_DELAY, 21_848, returned=START),
        _paid(IN_DELAY, 21_847, rank=1),
    )
    assert _read(_run(rest)) == "counted"
    whole = (_paid(IN_DELAY, 21_849, returned=START), _paid(IN_DELAY, 21_848, rank=1))
    assert _read(_run(whole)) == BEFORE_US
    # the rest returned too: the same 218,48 €, whichever is given first
    twice = (rest[0], _paid(IN_DELAY, 21_847, returned=date(2025, 9, 10), rank=1))
    assert _read(_run(twice)) == _read(_run(twice[::-1])) == "counted"
    assert _read(_run((whole[0], twice[1]))) == BEFORE_US


def test_payments_before_our_start_are_allocated_in_the_order_of_their_own_dates() -> None:
    """Two payments booked 2025-07-16 and 2025-07-01, posted in that order, both dated our start:
    the older pays first (453,34 € due: 200,00 € then 253,34 € of the 300,00 €)."""
    cash = (_paid(date(2025, 7, 16), 30_000), _paid(date(2025, 7, 1), 20_000, payment="Q", rank=1))
    for given_ in (cash, _own(cash), tuple(reversed(cash))):
        result = _run(given_, acceleration=date(2025, 9, 1))
        assert [(c.cash_id, sum(x.amount_minor for x in c.lines)) for c in result.cash] == [
            ("Q1", 20_000),
            ("P0", 25_334),
        ]


@pytest.mark.parametrize("measures", [date(2025, 8, 10), START])
def test_a_file_hors_calcul_by_our_start_still_reads_the_delay_s_payments(measures: date) -> None:
    """Accelerated on 2025-08-01, hors calcul (measures) by our start: the payment made inside the
    delay is not imputed (it is noted), but the reading of the delay, which ended before the
    measures, has it: the restart after the acceleration says « que le calcul ne retient pas »."""
    extra = (f.Event("MES", "surendettement_measures", measures),)
    for cash in ((_paid(IN_DELAY),), _own((_paid(IN_DELAY),))):
        result = _run(cash, acceleration=date(2025, 8, 1), extra=extra)
        assert _read(result) == BEFORE_US
        notes = {(n.code, n.date, n.detail) for n in result.notes}
        assert notes == {
            ("allocation_outside_engine", IN_DELAY, f"{measures}:{START}:payment:P0"),
            (
                "forclusion_restart_after_acceleration",
                measures,
                "surendettement_measures:2025-08-01:not_counted",
            ),
        }
    assert _read(_run((), acceleration=date(2025, 8, 1), extra=extra)) == "counted"


def test_the_day_a_payment_was_made_on() -> None:
    booked, valued = date(2025, 8, 12), date(2025, 8, 10)
    ours = f.CashEvent("C", START, 1, booking=booked, value=valued)
    assert ours.made_on(START) == valued
    assert dataclasses.replace(ours, value=None).made_on(START) == booked
    # booked on our start and valued before it, as booked before it
    assert dataclasses.replace(ours, booking=START).made_on(START) == valued
    # dated after our start (allocated again on a return's day), it is read there; before it, as is
    later = dataclasses.replace(ours, date=date(2025, 9, 3))
    assert later.made_on(START) == date(2025, 9, 3)
    assert dataclasses.replace(ours, date=valued).made_on(START) == valued
    # a reading at the later of its two dates (`Uncertain.variants`) keeps it
    assert dataclasses.replace(ours, date=booked).made_on(START) == booked
    # no bank date (a payment made to the client): its one date
    assert f.CashEvent("D", START, 1, "direct_payment").made_on(START) == START


def test_the_money_there_on_the_last_day() -> None:
    there = f.CashEvent("A", LAST, 1, payment_id="A")
    late = f.CashEvent("B", LAST + timedelta(days=1), 1, payment_id="B")
    gone = f.CashEvent("C", IN_DELAY, 1, payment_id="C", returned_on=LAST)
    back = f.CashEvent(
        "D9", IN_DELAY, 3, payment_id="D", order="0", returned_on=LAST + timedelta(days=1)
    )
    rest = f.CashEvent("D1", IN_DELAY, 2, payment_id="D", order="1", returned_on=START)
    left = f.CashEvent("D2", IN_DELAY, 1, payment_id="D", order="2")
    undone = f.CashEvent(
        "E", IN_DELAY, 1, payment_id="E", returned_on=START, undone_on=date(2025, 9, 3)
    )
    unnamed = (
        f.CashEvent("F", IN_DELAY, 1, returned_on=START),
        f.CashEvent("G", IN_DELAY, 1),
    )
    cash = [there, late, gone, left, rest, back, undone, *unnamed]
    assert readings.in_time(cash, LAST) == [
        there,
        gone,
        dataclasses.replace(back, returned_on=None),
        undone,
        dataclasses.replace(unnamed[0], returned_on=None),
        unnamed[1],
    ]


def _view(result: Replay, undone: set[str]) -> tuple[object, ...]:
    """All the calculation states, but the day a désimputation is dated (its allocation's)."""
    return (
        sorted(map(repr, result.statuses)),
        sorted(map(repr, result.notes)),
        result.lines,
        result.charges,
        result.schedule_interest,
        [(c.cash_id, c.lines, None if c.cash_id in undone else c.returned_on) for c in result.cash],
        result.limitation,
        sorted(result.balances.items()),
    )


_DAY = st.integers(-60, -1).map(lambda k: START + timedelta(days=k))
_PAYMENT = st.tuples(
    _DAY,
    st.none() | _DAY,
    st.sampled_from([1, 21_848, 21_849, 45_334, 100_000, 500_000]),
    st.sampled_from(["kept", "kept", "returned", "taken_back", "moved"]),
    st.integers(0, 40),
)


@settings(max_examples=150, deadline=None)
@given(
    delay=st.tuples(_DAY, st.sampled_from([8, 15, 30]), st.integers(1, 45)),
    opening=st.sampled_from([424_666, 448_151, 470_000, 700_000]),
    payments=st.lists(_PAYMENT, max_size=3),
    measures=st.none() | st.integers(-30, 60),
)
def test_the_ledger_s_date_and_a_payment_s_own_give_the_same_file(
    delay: tuple[date, int, int],
    opening: int,
    payments: list[tuple[date, date | None, int, str, int]],
    measures: int | None,
) -> None:
    """A payment made before our start dated on it (the loader) or on its own earlier date (the
    golden cases): the same statuses, notes, lines, allocations and dates; and each payment made
    after a delay ended before our start leaves the reading of that delay as it is without it."""
    received, days, after = delay
    cash: list[f.CashEvent] = []
    for k, (booking, value, amount, fate, day) in enumerate(payments):
        on, name = START + timedelta(days=day), f"P{k}-"
        undone = on if fate in ("taken_back", "moved") else None
        returned = on if fate == "returned" else None
        cash.append(
            _paid(
                booking,
                amount,
                value=value,
                returned=returned,
                undone=undone,
                rank=2 * k,
                payment=name,
            )
        )
        if fate == "moved":
            cash.append(_paid(booking, amount, value=value, rank=2 * k + 1, payment=name))
    last = received + timedelta(days=days)
    events = [*loan_events(received, last + timedelta(days=after), days=days)]
    if measures is not None:
        events.append(f.Event("MES", "surendettement_measures", START + timedelta(days=measures)))

    def result(given_: tuple[f.CashEvent, ...]) -> Replay:
        facts = consumer(principal=opening, events=events, cash=given_)
        return replay(facts, [PRE], tables(), through=THROUGH)

    undone_ids = {c.id for c in cash if c.undone_on is not None}
    ledger = result(tuple(cash))
    assert _view(ledger, undone_ids) == _view(result(_own(tuple(cash))), undone_ids)
    if last < START:
        by_then = tuple(c for c in cash if c.days()[0] <= last)
        assert _reasons(ledger) == _reasons(result(by_then))


@settings(max_examples=150, deadline=None)
@given(
    delay=st.tuples(st.integers(16, 60), st.sampled_from([8, 15]), st.integers(1, 60)),
    margin=st.sampled_from([-5_000, 0, 1, 21_849, 100_000]),
    payments=st.lists(
        st.tuples(_DAY, st.none() | _DAY, st.sampled_from([1, 21_848, 50_000]), st.booleans()),
        max_size=3,
    ),
)
def test_a_delay_ended_before_our_start_against_the_oracle(
    delay: tuple[int, int, int],
    margin: int,
    payments: list[tuple[date, date | None, int, bool]],
) -> None:
    """Brute force: of the opening, `margin` is due beyond the capital not yet due (4 246,66 €) and
    the instalments due since the notice; counted when no way of dating the payments (each of
    their dates) has paid it by the last day, else undetermined."""
    received = START - timedelta(days=delay[0])
    last = received + timedelta(days=delay[1])
    since = [d for d in (date(2025, 7, 5), date(2025, 8, 5)) if received < d <= START]
    opening = 424_666 + 23_485 * len(since) + margin
    cash = [
        _paid(
            booking,
            amount,
            value=value,
            returned=START if returned else None,
            rank=k,
            payment=f"P{k}-",
        )
        for k, (booking, value, amount, returned) in enumerate(payments)
    ]
    ways = itertools.product(*(c.days() for c in cash))
    unpaid = [
        margin > sum(c.amount_minor for c, day in zip(cash, way, strict=True) if day <= last)
        for way in ways
    ]
    events = loan_events(received, last + timedelta(days=delay[2]), days=delay[1])
    facts = consumer(principal=opening, events=events, cash=cash)
    result = replay(facts, [PRE], tables(), through=THROUGH)
    assert (_reasons(result) == []) is all(unpaid)


def _reasons(result: Replay) -> list[str]:
    return sorted(map(repr, (s for s in result.statuses if s.reason.startswith("acceleration"))))
