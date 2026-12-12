"""M3b-3 review round 10 (new:early-money-before-receipt-on-our-start-said-paid and new:pre-start-
payment-in-a-delay-ended-before-our-start-read-at-our-start; brief B2): the day a notice's delay
reads a bank payment at.

The ledger dates the allocation of a payment booked before our servicing start on our start
(`engine_db.allocation_day`), its own dates beside it: a notice's receipt and delay read it at its
own (`CashEvent.made_on`), never as paid on our start.

Example 2's loan (instalments of 925,35 €, #38 due 2025-08-10), our start 2025-08-20, #38's 853,90 €
of capital unpaid at it: 19 560,47 + 853,90 = 20 414,37 €; its 71,45 € of interest is not in the
opening."""

from __future__ import annotations

import dataclasses
from collections.abc import Sequence
from datetime import date, timedelta
from functools import lru_cache
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from loader_dates import as_loaded
from test_engine_readings import _acc, _notice

from collectoo_worker import golden
from collectoo_worker.engine import readings
from collectoo_worker.engine import replay as engine
from collectoo_worker.engine.facts import CashEvent, Delta, Facts, Item, PendingMoney
from collectoo_worker.engine.replay import Replay

ITEM = "PRO-2022-7"
START = date(2025, 8, 20)
C38 = 85_390
OPENING = 1_956_047 + C38
#: The finding's notice: received 2025-08-11 with 5 days, Saturday 2025-08-16, then Monday.
BEFORE = ("2025-08-11", 5)
LAST = date(2025, 8, 18)
IN_DELAY, LATE = date(2025, 8, 13), date(2025, 8, 19)
SELLER = f"before_servicing_start:{LAST},nothing_due:2025-08-11:2025-08-11:paid_or_unpaid"
PAID, NOTHING, COUNTED = "acceleration_regularised", "acceleration_nothing_due", "counted"


@lru_cache
def _base() -> tuple[Facts, Any, Any]:
    case = golden.read_case(golden.GOLDEN / "professional_loan" / "pack-example-2.d1.yaml")
    return case.facts, golden.pack_for(case), golden.book_for(case)


def _paid(  # noqa: PLR0913 - a payment's dates, its fate, its rank
    booking: date,
    amount: int = C38,
    *,
    value: date | None = None,
    returned: date | None = None,
    undone: date | None = None,
    payment: str = "P",
    rank: int = 0,
) -> CashEvent:
    """A payment as the loader gives it: dated our start when booked before it, else at the earlier
    of its two dates."""
    day = START if booking < START else min(booking, value or booking)
    return CashEvent(
        f"{payment}{rank}",
        day,
        amount,
        payment_id=payment,
        order=f"{rank:03d}",
        booking=booking,
        value=value,
        returned_on=day if undone is not None else returned,
        undone_on=undone,
    )


def _own(cash: Sequence[CashEvent]) -> tuple[CashEvent, ...]:
    """The same payments dated on their own earlier date."""
    return tuple(
        dataclasses.replace(
            c,
            date=c.days()[0],
            returned_on=c.days()[0] if c.undone_on is not None else c.returned_on,
        )
        for c in cash
    )


def _facts(
    cash: Sequence[CashEvent],
    notice: tuple[str, int] = BEFORE,
    acceleration: date = date(2025, 9, 10),
    *,
    opening: int = OPENING,
    pending: tuple[PendingMoney, ...] = (),
) -> Facts:
    facts, _p, _b = _base()
    events = (_notice("N", *notice), _acc("N", acceleration))
    return dataclasses.replace(
        facts,
        deltas=(Delta(ITEM, "principal", START, opening, "opening"),),
        events=events,
        cash=tuple(cash),
        pending=pending,
    )


def _replay(facts: Facts) -> Replay:
    _f, pack, book = _base()
    return engine.replay(facts, [pack], book, through=date(2025, 12, 31))


def _outcome(result: Replay) -> str:
    details = {s.detail for s in result.statuses if s.reason == "acceleration_undetermined"}
    if details:
        assert not result.charges
        (detail,) = details
        return detail
    codes = [n.code for n in result.notes if n.code.startswith("acceleration")]
    assert len(codes) + len(result.charges) == 1
    return codes[0] if codes else COUNTED


def _read(cash: Sequence[CashEvent], *args: Any, **kwargs: Any) -> str:
    """The outcome, the same for the payments dated on their own dates."""
    read = _outcome(_replay(_facts(cash, *args, **kwargs)))
    assert _outcome(_replay(_facts(_own(cash), *args, **kwargs))) == read
    return read


# -- a delay ended before our start ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("cash", "read"),
    [
        ((), COUNTED),
        # the finding: made inside the delay; on its last day; the day after it
        ((_paid(IN_DELAY),), SELLER),
        ((_paid(LAST),), SELLER),
        ((_paid(LATE),), COUNTED),
        # a cent short; the cent made on the last day, or after it
        ((_paid(IN_DELAY, C38 - 1),), COUNTED),
        ((_paid(IN_DELAY, C38 - 1), _paid(LAST, 1, payment="Q", rank=1)), SELLER),
        ((_paid(IN_DELAY, C38 - 1), _paid(LATE, 1, payment="Q", rank=1)), COUNTED),
        # its dates on either side of the last day, whichever comes first — and of our start
        (
            (_paid(date(2025, 8, 18), value=date(2025, 8, 19)),),
            f"payment_date:2025-08-18:2025-08-19,{SELLER}",
        ),
        (
            (_paid(date(2025, 8, 19), value=date(2025, 8, 18)),),
            f"payment_date:2025-08-19:2025-08-18,{SELLER}",
        ),
        (
            (_paid(date(2025, 8, 18), value=date(2025, 8, 22)),),
            f"payment_date:2025-08-18:2025-08-22,{SELLER}",
        ),
        (
            (_paid(date(2025, 8, 22), value=date(2025, 8, 18)),),
            f"payment_date:2025-08-22:2025-08-18,{SELLER}",
        ),
        # both by it, or both after it: one reading
        ((_paid(date(2025, 8, 14), value=date(2025, 8, 13)),), SELLER),
        ((_paid(date(2025, 8, 19), value=date(2025, 8, 21)),), COUNTED),
        # taken back since (« désimputé »): with and without it; made after the delay: neither
        (
            (_paid(IN_DELAY, undone=date(2025, 9, 3)),),
            f"payment_taken_back:2025-08-13,{SELLER}",
        ),
        ((_paid(LATE, undone=date(2025, 9, 3)),), COUNTED),
        # taken back and allocated again: its live allocation
        ((_paid(IN_DELAY, undone=date(2025, 9, 3)), _paid(IN_DELAY, rank=1)), SELLER),
        # returned by the bank after the last day, the ledger dating it our start at the earliest
        ((_paid(IN_DELAY, returned=START),), SELLER),
        ((_paid(IN_DELAY, returned=date(2025, 9, 1)),), SELLER),
        ((_paid(LATE, returned=START),), COUNTED),
        # returned in part, the rest allocated again on the same day: the same money, once
        ((_paid(IN_DELAY, returned=START), _paid(IN_DELAY, C38 - 1, rank=1)), SELLER),
        ((_paid(IN_DELAY, C38 - 1, returned=START), _paid(IN_DELAY, C38 - 2, rank=1)), COUNTED),
    ],
)
def test_a_delay_ended_before_our_start_reads_each_payment_at_its_own_date(
    cash: tuple[CashEvent, ...], read: str
) -> None:
    assert _read(cash) == read


def test_the_finding_s_figures() -> None:
    """Undetermined: 20 414,37 - 853,90 = 19 560,47 € of capital and #39's 68,46 €. Made the day
    after the delay, the acceleration counts: 5 % x 19 628,93 = 981,45 €; 7,2 % x 111/365 on
    19 560,47 = 428,29 €."""
    blocked = _replay(_facts([_paid(IN_DELAY)]))
    assert blocked.totals()["total"] == 1_962_893
    assert not blocked.lines and not blocked.charges
    counted = _replay(_facts([_paid(LATE)]))
    assert [c.amount_minor for c in counted.charges] == [98_145]
    assert [(x.start, x.days, x.amount_minor) for x in counted.lines] == [
        (date(2025, 9, 11), 111, 42_829)
    ]
    assert counted.totals()["total"] == 1_962_893 + 98_145 + 42_829 == 2_103_867


def test_money_waiting_and_the_same_money_allocated_are_read_at_the_same_dates() -> None:
    """The finding: allocated, the payment changed days, and the acceleration counted. What is
    decided while a payment waits stays so once it is allocated, at either of its dates."""
    for booking, value in (
        (IN_DELAY, None),
        (date(2025, 8, 18), date(2025, 8, 19)),
        (date(2025, 8, 19), date(2025, 8, 18)),
        (LATE, None),
    ):
        waiting = PendingMoney("P", "matched", C38, booking, value)
        pending = _outcome(_replay(_facts([], pending=(waiting,))))
        allocated = _read([_paid(booking, value=value)])
        if booking == LATE and value is None:
            assert pending == allocated == COUNTED
        else:
            assert pending.endswith(SELLER) and allocated.endswith(SELLER)


# -- a notice received on our start or about it ---------------------------------------------------

_AGAIN = _paid(date(2025, 9, 4), payment="Q", rank=1)
#: Received on our start with 15 days: last day 2025-09-04.
ON_START = ("2025-08-20", 15)
ACC = date(2025, 9, 9)


@pytest.mark.parametrize(
    ("cash", "read"),
    [
        ((), COUNTED),
        # the finding: made before the receipt, nothing was unpaid at it; on its day: in the delay
        ((_paid(LAST),), NOTHING),
        ((_paid(LATE),), NOTHING),
        ((_paid(START),), PAID),
        # a cent short, made in the delay or never
        ((_paid(LAST, C38 - 1),), COUNTED),
        ((_paid(LAST, C38 - 1), _paid(date(2025, 9, 4), 1, payment="Q", rank=1)), PAID),
        # made before the receipt, returned by the last day: unpaid; paid again by then, nothing
        # was unpaid at the receipt — but when returned on its day (the earliest a return is dated)
        ((_paid(LAST, returned=date(2025, 8, 25)),), COUNTED),
        ((_paid(LAST, returned=date(2025, 8, 25)), _AGAIN), NOTHING),
        ((_paid(LAST, returned=START), _AGAIN), PAID),
        # returned in part, the rest allocated again on our start: a cent short at the receipt
        ((_paid(LAST, returned=START), _paid(LAST, C38 - 1, rank=1)), COUNTED),
        ((_paid(LAST, C38 + 1, returned=START), _paid(LAST, C38, rank=1)), NOTHING),
        # its two dates around the receipt: nothing unpaid at it by one, paid after it by the other
        (
            (_paid(date(2025, 8, 21), value=LATE),),
            "payment_date:2025-08-21:2025-08-19,nothing_due:2025-08-20:2025-08-20:paid",
        ),
        (
            (_paid(LATE, value=date(2025, 8, 21)),),
            "payment_date:2025-08-19:2025-08-21,nothing_due:2025-08-20:2025-08-20:paid",
        ),
        (
            (_paid(START, value=LATE),),
            "payment_date:2025-08-20:2025-08-19,nothing_due:2025-08-20:2025-08-20:paid",
        ),
        # both before it, or both after it
        ((_paid(LATE, value=LAST),), NOTHING),
        ((_paid(date(2025, 8, 22), value=START),), PAID),
        # taken back: with it, nothing was unpaid at the receipt
        (
            (_paid(LAST, undone=date(2025, 9, 3)),),
            "payment_taken_back:2025-08-18,nothing_due:2025-08-20:2025-08-20:unpaid",
        ),
    ],
)
def test_a_notice_received_on_our_start_finds_what_was_paid_before_it(
    cash: tuple[CashEvent, ...], read: str
) -> None:
    assert _read(cash, ON_START, ACC) == read


@pytest.mark.parametrize(
    ("booking", "value", "read"),
    [
        (date(2025, 9, 14), date(2025, 9, 15), "around"),
        (date(2025, 9, 15), date(2025, 9, 14), "around"),
        (date(2025, 9, 23), date(2025, 9, 14), "around"),
        (date(2025, 9, 14), date(2025, 9, 13), NOTHING),
        (date(2025, 9, 16), date(2025, 9, 15), PAID),
        # around the receipt and the last day (2025-09-23) at once
        (date(2025, 9, 24), date(2025, 9, 14), "both"),
    ],
)
def test_a_payment_s_two_dates_around_the_receipt_are_both_read(
    booking: date, value: date, read: str
) -> None:
    """Found beside the findings: #39 (925,35 €, due 2025-09-10) paid around the notice's receipt of
    2025-09-15. While the payment waited both dates were read; allocated, the earlier alone, and
    nothing unpaid at the receipt was stated of a payment booked after it."""
    after = {"both": "unpaid", "around": "paid"}
    if read in after:
        read = f"payment_date:{booking}:{value},nothing_due:2025-09-15:2025-09-15:{after[read]}"
    cash = [_paid(booking, 92_535, value=value)]
    args = (("2025-09-15", 8), date(2025, 9, 30))
    assert _read(cash, *args, opening=1_956_047) == read
    waiting = (PendingMoney("P", "matched", 92_535, booking, value),)
    pending = _outcome(_replay(_facts([], *args, opening=1_956_047, pending=waiting)))
    if value != booking and read.startswith("payment_date"):
        assert pending.startswith("payment_pending") and "nothing_due" in pending


def test_a_payment_returned_in_the_delay_is_read_at_both_dates_at_the_receipt() -> None:
    """Valued 2025-09-14, booked 2025-09-16, returned on 2025-09-18 and paid again by the last day:
    by the first date nothing was unpaid at the receipt of 2025-09-15, by the second the arrears
    were paid in the delay. Not paid again, they are unpaid at either."""
    cash = [_paid(date(2025, 9, 16), 92_535, value=date(2025, 9, 14), returned=date(2025, 9, 18))]
    args = (("2025-09-15", 8), date(2025, 9, 30))
    assert _read(cash, *args, opening=1_956_047) == COUNTED
    again = _paid(date(2025, 9, 20), 92_535, payment="Q", rank=1)
    assert _read([*cash, again], *args, opening=1_956_047) == (
        "payment_date:2025-09-16:2025-09-14,nothing_due:2025-09-15:2025-09-15:paid"
    )


def test_the_dates_around_the_receipt_decide_nothing_of_a_delay_ended_before_our_start() -> None:
    """Four payments of 10,00 € booked on 2025-08-12 and valued on 2025-08-08, around the receipt of
    2025-08-11: the file does not say what was unpaid that day anyway (the seller's payments), and
    40,00 € leave #38 unpaid on 2025-08-18 — counted, never « more than three payments » to read.
    Nor when received on our start, from the receipt's own day on: none came before the notice."""
    cash = [
        _paid(date(2025, 8, 12), 1000, value=date(2025, 8, 8), payment=f"P{k}", rank=k)
        for k in range(4)
    ]
    assert _outcome(_replay(_facts(cash))) == COUNTED
    for value, read in ((START, COUNTED), (LATE, "payments_beyond_three:4")):
        cash = [
            _paid(date(2025, 8, 22), 1000, value=value, payment=f"P{k}", rank=k) for k in range(4)
        ]
        assert _outcome(_replay(_facts(cash, (START.isoformat(), 10)))) == read


def test_what_the_bank_left_of_a_payment_is_read_at_both_its_dates_with_it() -> None:
    """900,00 € booked on 2025-08-13, in the delay, and valued after it; the bank took back 40,00 €
    on 2025-09-01, the 860,00 € left allocated again: one payment, in time or not at all."""
    cash = [
        _paid(IN_DELAY, 90_000, value=LATE, returned=date(2025, 9, 1), rank=0),
        _paid(IN_DELAY, 86_000, value=LATE, rank=1),
    ]
    assert _outcome(_replay(_facts(cash))) == f"payment_date:{IN_DELAY}:{LATE},{SELLER}"


def test_what_a_bank_return_left_allocated_again_later_stays_at_its_day() -> None:
    """500,00 € valued on 2025-08-29 and booked on 2025-09-03, around the receipt of 2025-09-01,
    returned on 2025-09-15; 450,00 € allocated again that day, after the last day (2025-09-11): the
    delay held 500,00 € at most, never 950,00."""
    first = _paid(date(2025, 9, 3), 50_000, value=date(2025, 8, 29), returned=date(2025, 9, 15))
    again = _paid(date(2025, 9, 3), 45_000, value=date(2025, 8, 29), rank=1)
    cash = [first, dataclasses.replace(again, date=date(2025, 9, 15))]
    facts = _facts(cash, ("2025-09-01", 10), date(2025, 9, 20))
    assert _outcome(_replay(facts)) == COUNTED


def test_money_taken_back_is_named_by_the_payment_s_own_date() -> None:
    """The bank took back a part of 900,00 € paid on 2025-08-29, the 860,00 € left were allocated
    again on 2025-09-03 and taken back since: the payment of 2025-08-29, as the bank statement shows
    it. So is one moved five times, dated our start by the ledger."""
    first = _paid(date(2025, 8, 29), 90_000, returned=date(2025, 9, 3))
    again = _paid(date(2025, 8, 29), 86_000, undone=date(2025, 9, 20), rank=1)
    day = date(2025, 9, 3)
    cash = [first, dataclasses.replace(again, date=day, returned_on=day)]
    facts = _facts(cash, ("2025-09-01", 10), date(2025, 9, 25))
    assert _outcome(_replay(facts)) == (
        "payment_taken_back:2025-08-29,nothing_due:2025-09-01:2025-09-01:unpaid"
    )
    moved = [_paid(IN_DELAY, 1000, undone=date(2025, 9, 1 + k), rank=k) for k in range(5)]
    found = readings.uncertain(moved, (), date(2025, 8, 25), several_loans=False)
    assert isinstance(found, readings.Outcome)
    assert found.detail == f"payment_moves_beyond_three:{IN_DELAY}"


def test_a_file_of_one_debt_never_says_the_arrears_may_have_been_paid_in_the_delay() -> None:
    """853,90 € of 2025-08-10, returned on 2025-08-21, and 853,90 € of 2025-08-18, returned after
    the last day (2025-08-25): as the pack books them nothing was due at the receipt, on the oldest
    instalment first #38 was unpaid on the last day; there is no other debt to have paid."""
    cash = [
        _paid(date(2025, 8, 10), returned=date(2025, 8, 21), payment="V1", rank=0),
        _paid(date(2025, 8, 18), returned=date(2025, 9, 12), payment="V2", rank=1),
    ]
    assert _outcome(_replay(_facts(cash, ("2025-08-11", 13)))) == (
        "imputation:2025-08-25,nothing_due:2025-08-11:2025-08-20:unpaid"
    )


def test_a_payment_moved_more_than_three_times_is_named_by_its_own_date() -> None:
    def moved(booking: date) -> list[CashEvent]:
        undone = [_paid(booking, undone=date(2025, 9, 1 + k), rank=k) for k in range(4)]
        return [*undone, _paid(booking, rank=9)]

    assert _read(moved(IN_DELAY)) == "payment_moves_beyond_three:2025-08-13"
    assert _read(moved(LATE)) == COUNTED
    result = _replay(_facts([_paid(IN_DELAY, undone=date(2025, 9, 3)), _paid(IN_DELAY, rank=1)]))
    assert [(n.date, n.detail) for n in result.notes if n.code == "payment_moved"] == [
        (IN_DELAY, "2025-09-03")
    ]


# -- the dates -------------------------------------------------------------------------------------


def test_the_day_a_payment_was_made_on() -> None:
    booked, valued = date(2025, 8, 12), date(2025, 8, 10)
    ours = CashEvent("C", START, 1, booking=booked, value=valued)
    assert ours.days() == (valued, booked)
    assert ours.made_on(START) == valued
    assert dataclasses.replace(ours, value=None).made_on(START) == booked
    assert dataclasses.replace(ours, booking=START).made_on(START) == valued
    # allocated again on a bank return's day after our start: read there
    later = dataclasses.replace(ours, date=date(2025, 9, 3))
    assert later.made_on(START) == date(2025, 9, 3)
    # already dated on one of its own: a reading's (`Uncertain.variants`)
    assert dataclasses.replace(ours, date=booked).made_on(START) == booked
    # no bank date (a payment made to the client): its one date
    direct = CashEvent("D", START, 1, "direct_payment")
    assert direct.made_on(START) == START and direct.days() == (START,)


def test_the_money_there_on_a_day() -> None:
    day = timedelta(days=1)
    there = CashEvent("A", LAST, 1, payment_id="A")
    late = CashEvent("B", LAST + day, 1, payment_id="B")
    gone = CashEvent("C", IN_DELAY, 1, payment_id="C", returned_on=LAST)
    whole = CashEvent("D9", IN_DELAY, 3, payment_id="D", order="0", returned_on=LAST + day)
    rest = CashEvent("D1", IN_DELAY, 2, payment_id="D", order="1", returned_on=START)
    left = CashEvent("D2", IN_DELAY, 1, payment_id="D", order="2")
    undone = CashEvent(
        "E", IN_DELAY, 1, payment_id="E", returned_on=START, undone_on=date(2025, 9, 3)
    )
    unnamed = (CashEvent("F", IN_DELAY, 1, returned_on=START), CashEvent("G", IN_DELAY, 1))
    cash = [there, late, gone, left, rest, whole, undone, *unnamed]
    assert readings.in_time(cash, LAST) == [
        there,
        gone,
        dataclasses.replace(whole, returned_on=None),
        undone,
        dataclasses.replace(unnamed[0], returned_on=None),
        unnamed[1],
    ]


def _view(result: Replay) -> tuple[object, ...]:
    """All the calculation states but the days a payment is dated and returned."""
    return (
        sorted(map(repr, result.statuses)),
        sorted(map(repr, result.notes)),
        result.lines,
        result.charges,
        result.schedule_interest,
        sorted((c.cash_id, c.lines) for c in result.cash),
        sorted(result.balances.items()),
    )


_DAY = st.integers(-40, 30).map(lambda k: START + timedelta(days=k))
_PAYMENT = st.tuples(
    _DAY,
    st.none() | _DAY,
    st.sampled_from([1, C38 - 1, C38, C38 + 1, 92_535, 200_000]),
    st.sampled_from(["kept", "kept", "returned", "taken_back"]),
    st.integers(0, 40),
)


@settings(max_examples=150, deadline=None)
@given(
    receipt=st.integers(-30, 20).map(lambda k: START + timedelta(days=k)),
    days=st.sampled_from([5, 8, 15, 30]),
    after=st.integers(1, 20),
    opening=st.sampled_from([1_956_047, 1_956_047 + 5_000, OPENING, OPENING + 5_000]),
    payments=st.lists(_PAYMENT, max_size=3),
)
def test_the_ledger_s_date_and_a_payment_s_own_give_the_same_file(
    receipt: date,
    days: int,
    after: int,
    opening: int,
    payments: list[tuple[date, date | None, int, str, int]],
) -> None:
    """A payment booked before our start, dated on it (the loader) or on its own earlier date: the
    same statuses, notes, lines and balances."""
    cash = [
        _paid(
            booking,
            amount,
            value=value,
            returned=max(START, booking) + timedelta(days=on) if fate == "returned" else None,
            undone=max(START, booking) + timedelta(days=on) if fate == "taken_back" else None,
            payment=f"P{k}-",
            rank=k,
        )
        for k, (booking, value, amount, fate, on) in enumerate(payments)
    ]
    acceleration = max(receipt + timedelta(days=days + 4), START) + timedelta(days=after)
    facts = _facts(cash, (receipt.isoformat(), days), acceleration, opening=opening)
    own = dataclasses.replace(facts, cash=_own(facts.cash))
    assert _view(_replay(facts)) == _view(_replay(own))
    # the shape the other pure tests are read in is the loader's (tests/loader_dates.py)
    assert as_loaded(own).cash == facts.cash


def test_the_golden_cases_date_an_early_payment_as_the_ledger_does() -> None:
    """A golden case's payment booked before our start is allocated on it, its own dates beside it,
    as `engine_db` loads it: on 216aa1f the cases dated it on its own, a shape no file has."""
    early = 0
    for path in golden.case_paths():
        facts = golden.read_case(path).facts
        for c in facts.cash:
            if c.booking is not None and c.booking < facts.servicing_start:
                early += 1
                assert c.date == facts.servicing_start, (path.name, c.id)
                assert c.returned_on is None or c.returned_on >= c.date, (path.name, c.id)
    assert early  # the cases of a payment booked before our start


def test_payments_made_before_our_start_are_read_in_the_order_they_were_made() -> None:
    """Two payments of 853,90 €, both dated our start by the ledger, the one of 2025-08-14 posted
    before that of 2025-08-12: #38's capital was paid on 2025-08-12, so a notice received on
    2025-08-14 found nothing unpaid, whichever was posted first."""
    for ranks in ((0, 1), (1, 0)):
        cash = [
            _paid(day, payment=payment, rank=rank)
            for day, payment, rank in zip(
                (date(2025, 8, 12), date(2025, 8, 14)), ("P", "Q"), ranks, strict=True
            )
        ]
        assert _outcome(_replay(_facts(cash, ("2025-08-14", 10)))) == NOTHING


def test_a_payment_taken_back_never_counts_among_those_the_other_debts_share() -> None:
    """Two payments of 10,00 and 20,00 €, paid before our start and taken back since, beside a fee
    of 50,00 € due: neither pays #38 whichever way it is read, within the nine replays — taken back,
    it was live no day, and no debt was paid by it first or last: 19 560,47 + 853,90 + 50,00 € and
    what the acceleration adds."""
    cash = [
        _paid(IN_DELAY, 1000, undone=date(2025, 9, 3), payment="P", rank=0),
        _paid(IN_DELAY, 2000, undone=date(2025, 9, 3), payment="Q", rank=1),
    ]
    facts = _facts(cash, (START.isoformat(), 10))
    facts = dataclasses.replace(
        facts,
        items=(*facts.items, Item("FEE", "other", date(2025, 8, 1))),
        deltas=(*facts.deltas, Delta("FEE", "principal", START, 5000, "opening")),
    )
    without = _replay(dataclasses.replace(facts, cash=()))
    assert _outcome(_replay(facts)) == COUNTED == _outcome(without)
    assert _replay(facts).totals() == without.totals()


@pytest.mark.parametrize("on", [START, START + timedelta(days=1)])
def test_an_acceleration_on_our_start_takes_nothing_of_a_payment_made_before_it(on: date) -> None:
    """The acceleration being decided is in no reading: on our start, its 5 % do not take the
    payment made inside the delay."""
    assert _read([_paid(IN_DELAY)], BEFORE, on) == SELLER
    assert _read([_paid(IN_DELAY, C38 - 1)], BEFORE, on) == COUNTED
