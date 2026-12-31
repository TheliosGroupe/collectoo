"""M3b-3 review round 10 (new:early-money-before-receipt-on-our-start-said-paid and new:pre-start-
payment-in-a-delay-ended-before-our-start-read-at-our-start; brief B2): the day a notice's delay
reads a bank payment at.

The ledger dates the allocation of a payment booked before our servicing start on our start, its own
dates beside it: a notice's receipt and delay read it at its own (`CashEvent.made_on`), never as
paid on our start — nor, once booked after it, at the one of its two dates the calculation counts it
from (`value_dates.choose`).

Example 2's loan (instalments of 925,35 €, #38 due 2025-08-10), our start 2025-08-20, #38's 853,90 €
of capital unpaid at it: 19 560,47 + 853,90 = 20 414,37 €; its 71,45 € of interest is not in the
opening."""

from __future__ import annotations

import dataclasses
import random
from collections.abc import Iterator, Sequence
from datetime import date, timedelta
from functools import lru_cache
from itertools import product
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from loader_dates import as_loaded
from test_engine_readings import _acc, _counting, _notice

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


@pytest.mark.parametrize(
    ("booking", "value", "read"),
    [
        # the finding: #39 (925,35 €) falls due on 2025-09-10; before it, it finds nothing due
        (date(2025, 9, 10), date(2025, 9, 9), "both"),
        (date(2025, 9, 9), date(2025, 9, 10), "both"),
        (date(2025, 9, 14), date(2025, 9, 1), "both"),
        (date(2025, 9, 10), date(2025, 9, 10), NOTHING),
        (date(2025, 9, 11), date(2025, 9, 10), NOTHING),
        # made before it on both, it pays #39 when it falls due, or nothing: the file does not say
        (date(2025, 9, 9), date(2025, 9, 9), "ahead"),
        (date(2025, 9, 9), date(2025, 9, 8), "ahead"),
    ],
)
def test_a_payment_s_two_dates_around_an_instalment_s_due_day_are_both_read(
    booking: date, value: date, read: str
) -> None:
    """The finding of review round 11: on a7d9588 the earlier date alone was read once the payment
    was allocated, and the acceleration counted, 981,45 € of indemnity; both were while it
    waited. And new:instalment-paid-before-its-due-day-counted-unpaid: paid whole the day before it
    fell due, #39 was read unpaid."""
    args = (("2025-09-15", 8), date(2025, 9, 30))
    ahead = f"payment_ahead:{min(booking, value)},nothing_due:2025-09-15:2025-09-15:unpaid"
    if read == "ahead":
        read = ahead
    if read == "both":
        read = f"payment_date:{booking}:{value},{ahead}"
        waiting = (PendingMoney("P", "matched", 92_535, booking, value),)
        pending = _outcome(_replay(_facts([], *args, opening=1_956_047, pending=waiting)))
        assert pending.partition(",")[2] == read.partition(",")[2]
    assert _read([_paid(booking, 92_535, value=value)], *args, opening=1_956_047) == read


def test_an_earlier_payment_dated_later_leaves_the_next_its_place() -> None:
    """P, 853,90 €, pays #38 on 2025-09-09; Q, 925,35 € the same day, before #39 is due, pays it
    when it falls due, or nothing. P booked on 2025-09-10 instead, Q pays #38, and P 853,90 of #39's
    925,35 €: the 71,45 € left are Q's, or unpaid, or paid by R's 71,45 € of 2025-09-20. The date of
    a payment decides though all of it paid an instalment."""
    p = _paid(date(2025, 9, 10), value=date(2025, 9, 9))
    q = _paid(date(2025, 9, 9), 92_535, payment="Q", rank=1)
    r = _paid(date(2025, 9, 20), 7_145, payment="R", rank=2)
    args = (("2025-09-15", 8), date(2025, 9, 30))
    ahead = "payment_ahead:2025-09-09,nothing_due:2025-09-15:2025-09-15"
    assert _read([p, q], *args) == f"{ahead}:unpaid"
    assert _read([p, q, r], *args) == f"payment_date:2025-09-10:2025-09-09,{ahead}:paid_or_unpaid"
    later = dataclasses.replace(p, booking=date(2025, 9, 10), value=None, date=date(2025, 9, 10))
    assert _read([later, q, r], *args) == f"{ahead}:paid"


def test_what_paid_no_instalment_may_pay_one_due_since() -> None:
    """50,00 € of late interest owed before #39 falls due on 2025-09-10. P, 50,00 €, pays it on
    2025-09-09, and Q's 875,35 € leave 50,00 of #39's 925,35 €; dated 2025-09-10, P pays #39 with Q
    — or the late interest still, as the pack books them."""
    p = _paid(date(2025, 9, 10), 5_000, value=date(2025, 9, 9))
    q = _paid(date(2025, 9, 12), 87_535, payment="Q", rank=1)
    facts = _facts([p, q], ("2025-09-15", 8), date(2025, 9, 30), opening=1_956_047)
    owed = Delta(ITEM, "late_interest", START, 5_000, "adjustment")
    facts = dataclasses.replace(facts, deltas=(*facts.deltas, owed))
    assert _outcome(_replay(facts)) == (
        "payment_date:2025-09-10:2025-09-09,imputation:2025-09-23,"
        "nothing_due:2025-09-15:2025-09-15:unpaid"
    )


def test_a_payment_dated_later_takes_the_place_of_the_next() -> None:
    """P, 1 779,25 €, has #38's 853,90 € alone to pay on 2025-09-01; dated 2025-09-10 it pays #39
    too. #40 falls due on 2025-09-15: Q, 925,35 €, pays #39 on 2025-09-12 or 2025-09-15, but #40
    when P took #39 and it is dated 2025-09-15 — both later dates, neither alone, leave nothing
    due, unless what each brings beyond what is due then is kept for what falls due next."""
    p = _paid(date(2025, 9, 1), C38 + 92_535, value=date(2025, 9, 10), payment="P")
    q = _paid(date(2025, 9, 12), 92_535, value=date(2025, 9, 15), payment="Q", rank=1)
    facts = _facts([p, q], ("2025-09-16", 8), date(2025, 9, 30))
    lines = [
        dataclasses.replace(x, due_date=date(2025, 9, 15)) if x.seq == 40 else x
        for x in facts.schedule
    ]
    facts = dataclasses.replace(facts, schedule=tuple(lines))
    dates = "payment_date:2025-09-01:2025-09-10,payment_date:2025-09-12:2025-09-15"
    ahead = "payment_ahead:2025-09-01,payment_ahead:2025-09-12"
    ahead += ",nothing_due:2025-09-16:2025-09-16:unpaid"
    assert _outcome(_replay(facts)) == f"{dates},{ahead}"
    for one in ([p, dataclasses.replace(q, value=None)], [dataclasses.replace(p, value=None), q]):
        alone = dataclasses.replace(facts, cash=tuple(one))
        assert _outcome(_replay(alone)) == ahead


def test_a_payment_dated_after_a_return_frees_the_next() -> None:
    """V, 853,90 €, pays #38 on 2025-08-25 and is returned on 2025-09-03. P, the same sum, found
    nothing due on 2025-09-01; dated 2025-09-04, it pays #38 again. Then Q, 853,90 €, has nothing to
    pay on 2025-09-05, but #39 on 2025-09-10, and 71,45 € of 2025-09-20 pay the rest: only with both
    later dates — or once P's money, or Q's, that found nothing due, pays what is due after, or on
    the notice's instalments first, P's money being there when V's went."""
    cash = [
        _paid(date(2025, 8, 25), returned=date(2025, 9, 3), payment="V"),
        _paid(date(2025, 9, 1), value=date(2025, 9, 4), payment="P", rank=1),
        _paid(date(2025, 9, 5), value=date(2025, 9, 10), payment="Q", rank=2),
        _paid(date(2025, 9, 20), 7_145, payment="R", rank=3),
    ]
    assert _read(cash, ("2025-09-15", 8), date(2025, 9, 30)) == (
        "payment_date:2025-09-01:2025-09-04,payment_date:2025-09-05:2025-09-10,"
        "payment_ahead:2025-09-01,payment_ahead:2025-09-05,imputation:2025-09-23"
    )


def test_what_falls_due_after_the_receipt_between_the_two_dates_is_read() -> None:
    """#39's 925,35 € paid on 2025-09-19 or 2025-09-23, the delay's last day, past the one on which
    #40 (859,89 + 65,46 €) falls due, or a fee of 50,00 €, or an adjustment books the fee: from that
    day, the pack pays #40's interest before #39's capital, and the fee may be what was paid."""
    paid = _paid(date(2025, 9, 23), 92_535, value=date(2025, 9, 19))
    facts = _facts([paid], ("2025-09-15", 8), date(2025, 9, 30), opening=1_956_047)
    assert _outcome(_replay(facts)) == PAID
    lines = [
        dataclasses.replace(x, due_date=date(2025, 9, 20)) if x.seq == 40 else x
        for x in facts.schedule
    ]
    instalment = dataclasses.replace(facts, schedule=tuple(lines))
    assert _outcome(_replay(instalment)) == (
        "payment_date:2025-09-23:2025-09-19,imputation:2025-09-23"
    )
    for due, booked, kind in (
        (date(2025, 9, 20), START, "opening"),
        (date(2025, 9, 1), date(2025, 9, 20), "adjustment"),
    ):
        fee = dataclasses.replace(
            facts,
            items=(*facts.items, Item("FEE", "other", due)),
            deltas=(*facts.deltas, Delta("FEE", "principal", booked, 5_000, kind)),
        )
        assert _outcome(_replay(fee)) == (
            "payment_date:2025-09-23:2025-09-19,several_debts_imputation:2025-09-23"
        )


def test_a_payment_dated_after_one_naming_other_debts_is_read_there() -> None:
    """P, 50,00 € naming the fee of 50,00 €, and Q, 925,35 € of 2025-09-17 naming the loan and the
    fee. P first, Q has #39 alone to pay; P dated 2025-09-18, Q may have paid the fee, and P the
    other debt instead of #39."""
    fees = (("FEE", 5_000), ("TAX", 50_000))

    def read(*names: str) -> str:
        cash = [
            dataclasses.replace(
                _paid(date(2025, 9, 16), 5_000, value=date(2025, 9, 18), payment="P"),
                designation=("FEE",),
            ),
            dataclasses.replace(
                _paid(date(2025, 9, 17), 92_535, payment="Q", rank=1), designation=names
            ),
        ]
        facts = _facts(cash, ("2025-09-15", 8), date(2025, 9, 30), opening=1_956_047)
        return _outcome(
            _replay(
                dataclasses.replace(
                    facts,
                    items=(*facts.items, *(Item(i, "other", date(2025, 9, 1)) for i, _m in fees)),
                    deltas=(
                        *facts.deltas,
                        *(Delta(i, "principal", START, minor, "opening") for i, minor in fees),
                    ),
                )
            )
        )

    assert read(ITEM, "FEE") == (
        "payment_date:2025-09-16:2025-09-18,several_debts_imputation:2025-09-23"
    )
    assert read(ITEM) == PAID


def _on_legal_interest(facts: Facts) -> Facts:
    """The loan without a late rate: the legal interest runs from the notice (C. civ. 1231-6)."""
    terms = {k: v for k, v in facts.contract_terms.items() if k != "late_margin_pp"}
    claimed = [
        dataclasses.replace(p, claimed=p.claimed | {"legal_interest"}) for p in facts.claim_policies
    ]
    return dataclasses.replace(facts, contract_terms=terms, claim_policies=tuple(claimed))


@pytest.mark.parametrize(
    ("amount", "read"),
    [
        (92_540, "imputation:2025-09-23"),
        (92_541, "payment_date:2025-09-17:2025-09-19,imputation:2025-09-23"),
        (92_553, "payment_date:2025-09-17:2025-09-19,imputation:2025-09-23"),
        (92_554, PAID),
    ],
)
def test_the_days_of_the_interest_that_runs_are_read(amount: int, read: str) -> None:
    """The legal interest on #39's 856,89 € of capital from 2025-09-16, at 2,76 %: one day,
    0,0648 €, when the payment is dated 2025-09-17; three, 0,1944 €, on 2025-09-19. 925,35 + 0,06 €
    pay all of it, on the former alone."""
    cash = [_paid(date(2025, 9, 17), amount, value=date(2025, 9, 19))]
    facts = _facts(cash, ("2025-09-15", 8), date(2025, 9, 30), opening=1_956_047)
    assert _outcome(_replay(_on_legal_interest(facts))) == read


def test_the_dates_that_change_nothing_are_not_read(monkeypatch: pytest.MonkeyPatch) -> None:
    """Each month's instalment paid on two dates after its due day, #38's on either side of #39's,
    which the money of 2025-09-17 pays inside the delay or leaves unpaid: one replay — and with the
    legal interest running, a day of which only leaves more unpaid; a payment naming the file's only
    debt pays as one naming none, and one made since, around #40's day, is not the delay's."""
    seven = [
        _paid(date(2025, 9, 9), C38, value=date(2025, 9, 10), payment="P"),
        _paid(date(2025, 9, 17), 90_000, value=date(2025, 9, 18), payment="Q", rank=1),
        _paid(date(2025, 9, 18), 2_535, value=date(2025, 9, 19), payment="R", rank=2),
    ]
    args = (("2025-09-15", 8), date(2025, 9, 30))
    alone = _facts(seven[1:2], *args, opening=1_956_047)
    since = _paid(date(2025, 10, 9), value=date(2025, 10, 10), payment="T", rank=4)
    named = dataclasses.replace(
        _paid(date(2025, 9, 18), 500, payment="S", rank=3), designation=(ITEM,)
    )
    for facts, read in (
        (_facts(seven, *args), PAID),
        (_facts([*seven[:2], since], *args), COUNTED),
        (_on_legal_interest(alone), COUNTED),
        (_facts([*seven[:2], named], *args), COUNTED),
    ):
        calls = _counting(monkeypatch)
        assert _outcome(_replay(facts)) == read
        monkeypatch.undo()
        assert len(calls) == 1


def test_what_many_payments_dated_twice_all_say_is_said(monkeypatch: pytest.MonkeyPatch) -> None:
    """Four payments of 200,00 € booked on #39's due day and valued the day before: sixteen ways,
    more than the budget. None of them pays its 925,35 €; with 930,00 € in the delay, each does.
    Read all at the earlier date, kept for #39 or not, then all at the later. A day of the legal
    interest may leave « réglé » short between the two: not said then."""
    cash = [
        _paid(date(2025, 9, 10), 20_000, value=date(2025, 9, 9), payment=f"P{k}", rank=k)
        for k in range(4)
    ]
    late = _paid(date(2025, 9, 17), 93_000, payment="Q", rank=4)
    args = (("2025-09-15", 8), date(2025, 9, 30))
    unpaid, paid = (_facts(c, *args, opening=1_956_047) for c in (cash, [*cash, late]))
    # P0 taken back once and allocated again: its live allocation is read as the others
    again = dataclasses.replace(cash[0], id="P0-1", returned_on=cash[0].date, undone_on=START)
    for facts in (unpaid, dataclasses.replace(unpaid, cash=(again, *cash))):
        calls = _counting(monkeypatch)
        assert _outcome(_replay(facts)) == COUNTED
        monkeypatch.undo()
        assert len(calls) == 3
    assert _outcome(_replay(paid)) == PAID
    # 300,00 € each: all at the later date, nothing was due; two or three of them there before the
    # receipt, 325,35 € in the delay pay the rest; all at the earlier date, they do not
    more = [dataclasses.replace(c, amount_minor=30_000) for c in cash]
    some = dataclasses.replace(late, amount_minor=32_535)
    named = ",".join(["payment_date:2025-09-10:2025-09-09"] * 4)
    for inside, then in (([some], "paid_or_unpaid"), ([], "unpaid")):
        read = _outcome(_replay(_facts([*more, *inside], *args, opening=1_956_047)))
        ahead = f"payment_ahead:2025-09-09,nothing_due:2025-09-15:2025-09-15:{then}"
        assert read == f"{named},{ahead}"
    assert _outcome(_replay(_on_legal_interest(unpaid))) == COUNTED
    assert _outcome(_replay(_on_legal_interest(paid))) == "readings_beyond_budget:16"


def test_money_the_bank_took_back_is_read_at_each_date_with_what_came_between() -> None:
    """P, 925,35 € booked 2025-09-16 and valued 2025-09-19, returned on 2025-09-22; Q, 925,35 € of
    2025-09-17. P first, Q found nothing due as the pack books them, and #39 was unpaid once P was
    gone, unless Q was kept for it; Q first, or the notice's instalments first, Q paid #39."""
    p = _paid(date(2025, 9, 16), 92_535, value=date(2025, 9, 19), returned=date(2025, 9, 22))
    q = _paid(date(2025, 9, 17), 92_535, payment="Q", rank=1)
    args = (("2025-09-15", 8), date(2025, 9, 30))
    assert _read([p, q], *args, opening=1_956_047) == (
        "payment_date:2025-09-16:2025-09-19,payment_ahead:2025-09-17,imputation:2025-09-23"
    )
    waiting = PendingMoney("Q", "matched", 92_535, date(2025, 9, 17))
    pending = _outcome(_replay(_facts([p], *args, opening=1_956_047, pending=(waiting,))))
    assert pending == (
        "payment_pending:2025-09-17:matched,payment_date:2025-09-16:2025-09-19,"
        "payment_ahead:2025-09-17,imputation:2025-09-23"
    )


def test_a_payment_taken_back_is_read_at_both_its_dates_when_allocated() -> None:
    """925,35 € around #39's due day, taken back since: at the earlier date it paid nothing, or #39
    when it fell due, at the later #39, before the receipt."""
    paid = _paid(
        date(2025, 9, 10), 92_535, value=date(2025, 9, 9), undone=date(2025, 10, 2), payment="P"
    )
    args = (("2025-09-15", 8), date(2025, 9, 30))
    assert _read([paid], *args, opening=1_956_047) == (
        "payment_taken_back:2025-09-09,payment_ahead:2025-09-09,"
        "nothing_due:2025-09-15:2025-09-15:unpaid"
    )


def test_a_payment_in_two_allocations_has_one_date() -> None:
    """925,35 € in two allocations of one bank payment: 500,00 and 425,35 €, before #39 is due or
    after it, never one of each."""
    halves = [
        _paid(date(2025, 9, 10), amount, value=date(2025, 9, 9), rank=k)
        for k, amount in enumerate((50_000, 42_535))
    ]
    args = (("2025-09-15", 8), date(2025, 9, 30))
    assert _read(halves, *args, opening=1_956_047) == (
        "payment_date:2025-09-10:2025-09-09,payment_ahead:2025-09-09,"
        "nothing_due:2025-09-15:2025-09-15:unpaid"
    )


@pytest.mark.parametrize(("day", "rank"), [(date(2025, 9, 1), 1), (date(2025, 9, 4), -1)])
def test_money_of_the_day_of_one_of_the_two_dates_is_between_them(day: date, rank: int) -> None:
    """#38 claimed on 2025-09-08: P pays it on 2025-09-01, or finds it paid on 2025-09-04 by Q, that
    is returned since — booked after P on the first day, or before it on the second —, and pays it
    once it is due again, or nothing."""
    cash = [
        _paid(date(2025, 9, 1), value=date(2025, 9, 4), payment="P"),
        dataclasses.replace(
            _paid(day, returned=date(2025, 9, 6), payment="Q"), order=f"{rank:03d}"
        ),
    ]
    assert _outcome(_replay(_facts(cash, ("2025-09-08", 8), date(2025, 9, 30)))) == (
        "payment_date:2025-09-01:2025-09-04,payment_ahead:2025-09-04,imputation:2025-09-16,"
        "nothing_due:2025-09-08:2025-09-08:unpaid"
    )


def test_a_reading_of_each_date_alone_says_what_the_others_leave() -> None:
    """#39 paid on 2025-09-09 or on its due day, 2025-09-10: it is unpaid, 1,00 € of the delay not
    paying it, or nothing was due — both read, neither « réglé ou non »: made before it, it is kept
    for it whole or not at all."""
    cash = [
        _paid(date(2025, 9, 10), 92_535, value=date(2025, 9, 9)),
        _paid(date(2025, 9, 17), 100, payment="S", rank=1),
    ]
    facts = _facts(cash, ("2025-09-15", 8), date(2025, 9, 30), opening=1_956_047)
    assert _outcome(_replay(facts)) == (
        "payment_date:2025-09-10:2025-09-09,payment_ahead:2025-09-09,"
        "nothing_due:2025-09-15:2025-09-15:unpaid"
    )


def test_only_the_payments_whose_date_changes_a_reading_are_named() -> None:
    """1,00 € around #39's due day pays none of what decides: 925,35 € on the same two dates, or
    still waiting. Of what was made before it, the one day is named."""
    one = _paid(date(2025, 9, 10), 100, value=date(2025, 9, 9), payment="Q", rank=1)
    args = (("2025-09-15", 8), date(2025, 9, 30))
    nothing = "nothing_due:2025-09-15:2025-09-15:unpaid"
    assert (
        _read(
            [_paid(date(2025, 9, 9), 92_535, value=date(2025, 9, 10)), one],
            *args,
            opening=(1_956_047),
        )
        == f"payment_date:2025-09-09:2025-09-10,payment_ahead:2025-09-09,{nothing}"
    )
    waiting = (PendingMoney("P", "matched", 92_535, date(2025, 9, 12)),)
    assert _outcome(_replay(_facts([one], *args, opening=1_956_047, pending=waiting))) == (
        f"payment_pending:2025-09-12:matched,{nothing}"
    )


def test_the_replays_of_the_later_dates_count_for_the_next_notice() -> None:
    """Three payments of 1,00 € around #39's due day, kept for it or not at the earlier date: beyond
    the budget each on its own, read together, all of it unpaid. Another notice, received the day
    after with a longer delay, would take more than is left: ten, not read."""
    cash = [
        _paid(date(2025, 9, 10), 100, value=date(2025, 9, 9), payment=f"P{k}", rank=k)
        for k in range(3)
    ]
    facts = _facts(cash, ("2025-09-15", 8), date(2025, 9, 30), opening=1_956_047)
    assert _outcome(_replay(facts)) == COUNTED
    more = dataclasses.replace(facts, events=(*facts.events, _notice("M", "2025-09-16", 10)))
    assert _outcome(_replay(more)) == (
        "readings_beyond_budget:10,other_notice:2025-09-16:2025-09-26"
    )


def test_more_payments_around_due_days_than_the_budget_holds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Four payments of 231,34 € around #39's due day, one debt: they are read together, #39 paid
    before the receipt when all came after it. With another debt due, none stands for another: not
    counted, none of the fifteen choices of later dates drawn up."""
    cash = [
        _paid(date(2025, 9, 10), 23_134, value=date(2025, 9, 9), payment=f"P{k}", rank=k)
        for k in range(4)
    ]
    args = (("2025-09-15", 8), date(2025, 9, 30))
    facts = _facts(cash, *args, opening=1_956_047)
    named = ",".join(["payment_date:2025-09-10:2025-09-09"] * 4)
    ahead = "payment_ahead:2025-09-09,nothing_due:2025-09-15:2025-09-15:unpaid"
    assert _outcome(_replay(facts)) == f"{named},{ahead}"
    facts = dataclasses.replace(
        facts,
        items=(*facts.items, Item("FEE", "other", date(2025, 9, 1))),
        deltas=(*facts.deltas, Delta("FEE", "principal", START, 5000, "opening")),
    )
    drawn: list[frozenset[str]] = []
    monkeypatch.setattr(readings, "turned", drawn.extend)
    assert _outcome(_replay(facts)) == "readings_beyond_budget:16"
    assert not drawn


def _netting(day: date, component: str, amount: int) -> CashEvent:
    """A netting set against that sum of the loan: it keeps its lines (OQ-68)."""
    return CashEvent("N", day, amount, "netting", lines=((ITEM, component, amount),))


def test_what_a_payment_brings_beyond_what_is_due_is_noted_while_instalments_are_to_come() -> None:
    """new:instalment-paid-before-its-due-day-counted-unpaid: what is left of a payment pays none of
    the figures (design §2.2 #17), and the card says how much, on its own day, beside the day the
    calculation counts it from. Not of one the bank took back since, nor of a netting, nor once
    nothing of the loan is to come: accelerated on 2025-09-30, it was all due."""
    early = _paid(date(2025, 8, 13), 150_000)
    cash = [
        early,
        _paid(date(2025, 9, 11), 100_000, payment="Q", rank=1),
        _paid(date(2025, 9, 12), 5_000, returned=date(2025, 12, 31), payment="R", rank=2),
        dataclasses.replace(_netting(date(2025, 9, 13), "principal", 0), amount_minor=700),
    ]
    delay = ("2025-09-15", 8), date(2025, 9, 30)

    def noted(*cash: CashEvent) -> list[tuple[str | None, date | None, str]]:
        notes = _replay(_facts(cash, *delay, opening=1_956_047)).notes
        return [(n.item_id, n.date, n.detail) for n in notes if n.code == "payment_remainder"]

    own = [
        (None, date(2025, 8, 13), "150000:2025-08-20"),
        (None, date(2025, 9, 11), "7465:2025-09-11"),
    ]
    assert noted(*cash) == own
    # taken back after the day computed: still there on it
    later = dataclasses.replace(cash[2], returned_on=date(2026, 1, 1))
    assert noted(*cash[:2], later) == [*own, (None, date(2025, 9, 12), "5000:2025-09-12")]
    paid = _paid(date(2025, 10, 15), 3_000_000)
    result = _replay(_facts([paid], *delay, opening=1_956_047))
    assert result.cash[0].remainder_minor > 0
    assert _outcome(result) == COUNTED
    assert "payment_remainder" not in {n.code for n in result.notes}


def test_a_payment_dated_after_a_netting_leaves_it_its_place() -> None:
    """853,90 € valued on 2025-09-01, booked on 2025-09-04. The first day they pay #38, and the
    netting of 2025-09-02 853,90 € of #39's capital: the 71,45 € of 2025-09-20 pay the rest. The
    second, the netting has paid #38, they find nothing to pay, and #39 is unpaid, unless they are
    kept for it: either way as the first, by one imputation or the other."""
    cash = [
        _paid(date(2025, 9, 4), value=date(2025, 9, 1)),
        _netting(date(2025, 9, 2), "principal", C38),
        _paid(date(2025, 9, 20), 7_145, payment="R", rank=1),
    ]
    assert _outcome(_replay(_facts(cash, ("2025-09-15", 8), date(2025, 9, 30)))) == (
        "payment_ahead:2025-09-04,imputation:2025-09-23"
    )


def test_payments_that_may_pay_the_more_the_later_they_came_are_not_read_with_the_others() -> None:
    """Four payments of two dates: beyond the budget, no reading of them together says what they pay
    where, later, they may pay the more.

    856,89 € around a netting set against #39's 68,46 € of interest, or a credit of it: before it,
    they pay the interest first, and leave 68,46 € of the capital unpaid; after it, all the capital.
    853,90 € returned on 2025-09-06, around a payment of #38: before it, the pack books #38 unpaid
    once they are returned; after it, they paid nothing. 925,35 € on 2025-09-09, #39 not yet due, or
    on 2025-09-12, a payment of it, returned since, between: its due day and that payment say the
    contrary of each other. 853,90 € that find #38 paid, or once that payment is returned, #38 to
    pay, 1,00 € returned since between."""
    args = (date(2025, 9, 11), date(2025, 9, 13))
    four = [
        _paid(args[0], amount, value=args[1], payment=f"P{k}", rank=k)
        for k, amount in enumerate((21_422, 21_422, 21_422, 21_423))
    ]
    of_39 = (("2025-09-15", 8), date(2025, 9, 30))
    netting = _netting(date(2025, 9, 12), "contractual_interest", 6_846)
    facts = _facts([*four, netting], *of_39, opening=1_956_047)
    assert _outcome(_replay(facts)) == "readings_beyond_budget:16"
    credit = Delta(ITEM, "contractual_interest", date(2025, 9, 12), -6_846, "credit_note")
    facts = _facts(four, *of_39, opening=1_956_047)
    facts = dataclasses.replace(facts, deltas=(*facts.deltas, credit))
    assert _outcome(_replay(facts)) == "readings_beyond_budget:16"
    returned = [
        _paid(
            date(2025, 9, 1),
            amount,
            value=date(2025, 9, 4),
            returned=date(2025, 9, 6),
            payment=f"P{k}",
            rank=k,
        )
        for k, amount in enumerate((21_347, 21_347, 21_348, 21_348))
    ]
    facts = _facts(
        [*returned, _paid(date(2025, 9, 2), payment="Q", rank=9)],
        ("2025-09-08", 8),
        date(2025, 9, 30),
    )
    assert _outcome(_replay(facts)) == "readings_beyond_budget:16"
    early = "payment_ahead:2025-09-02,imputation:2025-09-16"
    early += ",nothing_due:2025-09-08:2025-09-08:unpaid"
    for late, read in ((False, early), (True, NOTHING)):
        one_day = [
            dataclasses.replace(c, date=day, booking=day, value=day)
            for c in facts.cash
            for day in [c.days()[-1 if late else 0]]
        ]
        assert _outcome(_replay(dataclasses.replace(facts, cash=tuple(one_day)))) == read
    left = [
        _paid(date(2025, 8, 25), returned=date(2025, 9, 3), payment="Q", rank=8),
        _paid(date(2025, 9, 2), 100, returned=date(2025, 9, 6), payment="R", rank=9),
    ]
    stayed = [dataclasses.replace(c, returned_on=None) for c in returned]
    facts = _facts([*stayed, *left], ("2025-09-08", 8), date(2025, 9, 30))
    assert _outcome(_replay(facts)) == "readings_beyond_budget:16"
    around = [
        _paid(date(2025, 9, 9), amount, value=date(2025, 9, 12), payment=f"P{k}", rank=k)
        for k, amount in enumerate((23_133, 23_134, 23_134, 23_134))
    ]
    other = _paid(date(2025, 9, 11), 92_535, returned=date(2025, 9, 13), payment="Q", rank=9)
    facts = _facts([*around, other], *of_39, opening=1_956_047)
    assert _outcome(_replay(facts)) == "readings_beyond_budget:16"
    # the same around #40, claimed by no notice
    around = [
        _paid(date(2025, 10, 8), 42_695, value=date(2025, 10, 12), payment=f"P{k}", rank=k)
        for k in range(4)
    ]
    other = _paid(date(2025, 10, 11), 100, returned=date(2025, 10, 20), payment="Q", rank=9)
    facts = _facts([*around, other], ("2025-09-08", 40), date(2025, 10, 31), opening=2_041_437)
    assert _outcome(_replay(facts)) == "readings_beyond_budget:16"


def test_payments_that_pay_the_less_the_later_they_came_are_read_together(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Four payments of 10,00 € around one of #38 returned on 2025-09-06. Before it, they leave
    813,90 € of the 853,90 € claimed on 2025-09-08 to pay; after it, they found nothing to pay:
    853,90 €, unless kept for it. What came in the delay pays both, the former alone, or neither —
    then their later date, that pays the less, is not read."""
    around = [
        _paid(date(2025, 9, 1), 1_000, value=date(2025, 9, 4), payment=f"P{k}", rank=k)
        for k in range(4)
    ]
    other = _paid(date(2025, 9, 2), returned=date(2025, 9, 6), payment="Q", rank=8)
    named = ",".join(["payment_date:2025-09-01:2025-09-04"] * 4)
    for amount, read, replays in (
        (C38, PAID, 3),
        (C38 - 1, f"{named},payment_ahead:2025-09-04,imputation:2025-09-16", 3),
        (81_390, f"{named},payment_ahead:2025-09-04,imputation:2025-09-16", 3),
        (81_389, COUNTED, 1),
    ):
        cash = [*around, other, _paid(date(2025, 9, 9), amount, payment="S", rank=9)]
        calls = _counting(monkeypatch)
        assert _outcome(_replay(_facts(cash, ("2025-09-08", 8), date(2025, 9, 30)))) == read
        monkeypatch.undo()
        assert len(calls) == replays, amount


def test_money_that_came_at_its_later_date_between_the_two_is_read_there() -> None:
    """#38, 853,90 €, claimed on 2025-09-08. Q pays it on 2025-08-25 or 2025-09-02 and is returned
    on 2025-09-06; R pays 400,00 € on 2025-08-28, P 453,90 € on 2025-09-01 or 2025-09-04; 453,90 €
    come in the delay. In the pack's books, Q first leaves #38 unpaid, less 453,90 €; R and P first,
    nothing was due; R then Q then P — both at their later date —, the 453,90 € paid the rest."""
    cash = [
        _paid(
            date(2025, 8, 25),
            value=date(2025, 9, 2),
            returned=date(2025, 9, 6),
            payment="Q",
            rank=0,
        ),
        _paid(date(2025, 8, 28), 40_000, payment="R", rank=1),
        _paid(date(2025, 9, 1), 45_390, value=date(2025, 9, 4), payment="P", rank=2),
        _paid(date(2025, 9, 9), 45_390, payment="S", rank=3),
    ]
    assert _outcome(_replay(_facts(cash, ("2025-09-08", 8), date(2025, 9, 30)))) == (
        "payment_date:2025-08-25:2025-09-02,payment_date:2025-09-01:2025-09-04,"
        "payment_ahead:2025-08-28,payment_ahead:2025-09-04,imputation:2025-09-16,"
        "nothing_due:2025-09-08:2025-09-08:paid_or_unpaid"
    )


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
    40,00 € leave #38 unpaid on 2025-08-18 — counted. So when received on our start: none came
    before the notice, and there on the last day or not, they leave it unpaid (on b753c14, more than
    three payments to read: undetermined)."""
    cash = [
        _paid(date(2025, 8, 12), 1000, value=date(2025, 8, 8), payment=f"P{k}", rank=k)
        for k in range(4)
    ]
    assert _outcome(_replay(_facts(cash))) == COUNTED
    for value in (START, LATE):
        cash = [
            _paid(date(2025, 8, 22), 1000, value=value, payment=f"P{k}", rank=k) for k in range(4)
        ]
        assert _outcome(_replay(_facts(cash, (START.isoformat(), 10)))) == COUNTED


def test_what_the_bank_left_of_a_payment_is_read_at_both_its_dates_with_it() -> None:
    """900,00 € booked on 2025-08-13, in the delay, and valued after it; the bank took back 40,00 €
    on 2025-09-01, the 860,00 € left allocated again: one payment, in time or not at all."""
    cash = [
        _paid(IN_DELAY, 90_000, value=LATE, returned=date(2025, 9, 1), rank=0),
        _paid(IN_DELAY, 86_000, value=LATE, rank=1),
    ]
    assert _outcome(_replay(_facts(cash))) == f"payment_date:{IN_DELAY}:{LATE},{SELLER}"


@pytest.mark.parametrize(
    ("other", "outcome"), [(18, "payment_date:2025-09-19:2025-09-17:part"), (16, PAID)]
)
def test_what_a_bank_return_left_since_is_never_read_before_it(other: int, outcome: str) -> None:
    """1 000,00 € valued on 2025-09-17 and booked on 2025-09-19, the bank takes 74,65 € back on
    2025-09-20, and the 925,35 € left are allocated again that day: they pay #39 whatever the first
    allocation's date, not dated 2025-09-19 with it, #39 paid by it then. But 1,00 € that came
    while more was there may have found nothing to pay, and it left: undetermined, though here what
    stayed is enough (round 12: that the two ends do not see)."""
    whole = _paid(date(2025, 9, 19), 100_000, value=date(2025, 9, 17), returned=date(2025, 9, 20))
    left = dataclasses.replace(
        _paid(date(2025, 9, 19), 92_535, value=date(2025, 9, 17), rank=2), date=date(2025, 9, 20)
    )
    cash = [whole, _paid(date(2025, 9, other), 100, payment="Q", rank=1), left]
    facts = _facts(cash, ("2025-09-15", 8), date(2025, 9, 30), opening=1_956_047)
    assert _outcome(_replay(facts)) == outcome


def test_which_payments_the_delay_has_two_dates_of() -> None:
    """Dated the earlier, both by the last day; not one whose later is past it — unless the bank
    took it back by then: dated so it never came —, nor one taken back since (« désimputé »), nor
    one the ledger dates the later. A payment read at its most, on each of its days
    (`Uncertain`)."""
    last, low, high = date(2025, 9, 23), date(2025, 9, 17), date(2025, 9, 23)
    paid = _paid(low, value=high)
    taken = _paid(low, value=high, undone=date(2025, 10, 2), payment="T")
    past = _paid(low, value=date(2025, 9, 24), payment="X")
    later = dataclasses.replace(_paid(low, value=high, payment="L"), date=high)
    gone = _paid(low, value=date(2025, 9, 24), returned=date(2025, 9, 18), payment="G")
    cash = [paid, taken, past, later, gone, _paid(low, payment="ONE")]
    crossed = {("P", low, high): [paid], ("G", low, past.days()[1]): [gone]}
    assert readings.twice_dated(cash, [], last) == crossed
    assert readings.twice_dated([paid, past], [], date(2025, 9, 22)) == {}
    found = readings.uncertain(cash, (), last)
    # the bank took it back while the one that was taken back since may have been there
    assert found.pop(0).payment == "G"
    assert [(u.payment, u.token, u.days, u.dated) for u in found] == [
        ("T", "payment_taken_back:2025-09-17", (low, high), False),
        ("X", "payment_date:2025-09-17:2025-09-24", (low, date(2025, 9, 24)), True),
        ("L", "payment_date:2025-09-17:2025-09-23:part", (low, high), False),
    ]
    most, _least = readings.at_ends(cash, found)
    whole = {c.payment_id: c for c in most if c.payment_id in ("T", "L")}
    assert readings.twice_dated(most, found, last) == {
        **crossed,
        ("T", low, high): [whole["T"]],
        ("L", low, high): [whole["L"]],
        ("X", low, date(2025, 9, 24)): [past],
    }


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
    it. So is one moved five times: read twice whatever its moves."""
    first = _paid(date(2025, 8, 29), 90_000, returned=date(2025, 9, 3))
    again = _paid(date(2025, 8, 29), 86_000, undone=date(2025, 9, 20), rank=1)
    day = date(2025, 9, 3)
    cash = [first, dataclasses.replace(again, date=day, returned_on=day)]
    facts = _facts(cash, ("2025-09-01", 10), date(2025, 9, 25))
    assert _outcome(_replay(facts)) == (
        "payment_taken_back:2025-08-29,nothing_due:2025-09-01:2025-09-01:paid_or_unpaid"
    )
    moved = [_paid(IN_DELAY, 1000, undone=date(2025, 9, 1 + k), rank=k) for k in range(5)]
    found = readings.uncertain(moved, (), date(2025, 8, 25))
    assert [u.token for u in found] == [f"payment_taken_back:{IN_DELAY}"]


def test_a_file_of_one_debt_never_says_the_arrears_may_have_been_paid_in_the_delay() -> None:
    """853,90 € of 2025-08-10, returned on 2025-08-21, and 853,90 € of 2025-08-18, returned after
    the last day (2025-08-25): the second, that found nothing due, paid #38 once it was due again,
    or nothing: nothing was due at the receipt, or #38 was unpaid on the last day; there is no other
    debt to have paid."""
    cash = [
        _paid(date(2025, 8, 10), returned=date(2025, 8, 21), payment="V1", rank=0),
        _paid(date(2025, 8, 18), returned=date(2025, 9, 12), payment="V2", rank=1),
    ]
    assert _outcome(_replay(_facts(cash, ("2025-08-11", 13)))) == (
        "payment_ahead:2025-08-18,imputation:2025-08-25,nothing_due:2025-08-11:2025-08-20:unpaid"
    )


def test_a_payment_however_often_moved_is_read_as_one() -> None:
    """Moved four times and allocated here: as one never moved, each move said (on b753c14,
    `payment_moves_beyond_three:2025-08-13`)."""

    def moved(booking: date) -> list[CashEvent]:
        undone = [_paid(booking, undone=date(2025, 9, 1 + k), rank=k) for k in range(4)]
        return [*undone, _paid(booking, rank=9)]

    for booking in (IN_DELAY, LATE):
        assert _read(moved(booking)) == _read([_paid(booking)])
    result = _replay(_facts(moved(IN_DELAY)))
    assert [(n.date, n.detail) for n in result.notes if n.code == "payment_moved"] == [
        (IN_DELAY, "2025-09-01,2025-09-02,2025-09-03,2025-09-04")
    ]


def test_a_payment_moved_is_named_by_the_earlier_of_its_two_dates() -> None:
    """Booked on 2025-08-14 and valued the day before, as its taken-back token names it."""
    booking = date(2025, 8, 14)
    cash = [
        _paid(booking, value=IN_DELAY, undone=date(2025, 9, 3)),
        _paid(booking, value=IN_DELAY, rank=1),
    ]
    result = _replay(_facts(cash))
    assert [(n.date, n.detail) for n in result.notes if n.code == "payment_moved"] == [
        (IN_DELAY, "2025-09-03")
    ]


@pytest.mark.parametrize("days", [8, 9, 10])
def test_the_receipt_s_two_dates_are_read_in_a_delay_ending_around_our_start(days: int) -> None:
    """853,90 €, #38's capital, valued on 2025-08-09 and booked on 2025-08-12, around the receipt of
    2025-08-11; the delay ends the day before our start (2025-08-19), on it or the day after. On it
    as after it, the notice found #38, due 2025-08-10, paid or not at one date, and it was paid in
    the delay at the other; before it, the opening decides too whether #38 was due."""
    read = _read([_paid(date(2025, 8, 12), value=date(2025, 8, 9))], ("2025-08-11", days))
    if days == 8:
        assert read == (
            "payment_date:2025-08-12:2025-08-09,payment_ahead:2025-08-09,"
            "before_servicing_start:2025-08-19,nothing_due:2025-08-11:2025-08-11:paid_or_unpaid"
        )
    else:
        assert read == (
            "payment_date:2025-08-12:2025-08-09,payment_ahead:2025-08-09,"
            "nothing_due:2025-08-11:2025-08-20:paid_or_unpaid"
        )


@pytest.mark.parametrize("days", [6, 7])
def test_what_decides_is_named_in_the_order_of_the_dates(days: int) -> None:
    """The payment around the receipt of 2025-08-14, then the one around the last day — our start,
    2025-08-20, or the day after —, as after our start."""
    last = START + timedelta(days=days - 6)
    cash = [
        _paid(date(2025, 8, 14), value=date(2025, 8, 10), payment="P"),
        _paid(last, value=last + timedelta(days=2), payment="Q", rank=1),
    ]
    assert _read(cash, ("2025-08-14", days)) == (
        f"payment_date:2025-08-14:2025-08-10,payment_date:{last}:{last + timedelta(days=2)},"
        "nothing_due:2025-08-14:2025-08-20:paid"
    )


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
    # dated at its booking date, or at its value date: the date the calculation counts it from
    # (`value_dates.choose`), never the one the delay reads it at
    counted = dataclasses.replace(ours, booking=LATE, value=IN_DELAY)
    for start in (START, IN_DELAY - timedelta(days=1)):
        for day in (LATE, IN_DELAY):
            assert dataclasses.replace(counted, date=day).made_on(start) == IN_DELAY
    # but allocated again after a bank return of its booking day: read there, unless on our start,
    # where the ledger dates every allocation of a payment booked by then
    back = dataclasses.replace(counted, date=LATE, again=True)
    assert back.made_on(START) == LATE
    assert back.made_on(LATE) == IN_DELAY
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
        "E", IN_DELAY, 1, payment_id="E", returned_on=IN_DELAY, undone_on=date(2025, 9, 3)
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


def _two_dated(rnd: random.Random) -> Facts:
    """The loan with four small instalments, some paid on two bank dates, one maybe returned or
    taken back, one maybe pending, around a notice's receipt and its delay."""
    receipt = START + timedelta(days=rnd.randint(-15, 25))
    days = rnd.choice([5, 8, 13])
    last = receipt + timedelta(days=days)
    facts = _facts([], (receipt.isoformat(), days), max(last, START) + timedelta(days=4))
    lines = [
        dataclasses.replace(
            facts.schedule[0],
            seq=k + 1,
            due_date=START + timedelta(days=d),
            capital_minor=10 * rnd.randint(0, 4),
            interest_minor=10 * rnd.randint(0, 2),
        )
        for k, d in enumerate(sorted(rnd.sample(range(-20, 40), 4)))
    ]
    owed = sum(x.capital_minor for x in lines)
    cash, pending = [], []
    for k in range(rnd.randint(1, 5)):
        booking = START + timedelta(days=rnd.randint(-20, max((last - START).days, 0) + 2))
        value = booking + timedelta(days=rnd.choice([0, 1, 2, 3, 7, 12]) * rnd.choice([1, -1]))
        amount, back = 10 * rnd.randint(1, 6), max(START, booking) + timedelta(rnd.randint(1, 12))
        match rnd.randrange(9):
            case 0:
                pending.append(PendingMoney(f"P{k}", "matched", amount, booking, value))
            case 1:
                cash.append(_paid(booking, amount, value=value, undone=back, payment=f"P{k}-"))
            case 2 | 3:
                cash.append(
                    _paid(booking, amount, value=value, returned=back, payment=f"P{k}-", rank=k)
                )
            case _:
                cash.append(_paid(booking, amount, value=value, payment=f"P{k}-", rank=k))
    return dataclasses.replace(
        facts,
        schedule=tuple(lines),
        deltas=(Delta(ITEM, "principal", START, owed or 1, "opening"),),
        cash=tuple(cash),
        pending=tuple(pending),
    )


def _on_single_dates(facts: Facts) -> Iterator[Facts]:
    """The file with each payment's money on one of its two dates, every way."""
    ways = [sorted({c.booking or c.date, c.value or c.date}) for c in facts.cash]
    for on in product(*ways, *(p.days() for p in facts.pending)):
        cash = [
            _paid(
                day,
                c.amount_minor,
                returned=c.returned_on if c.undone_on is None else None,
                undone=c.undone_on,
                payment=c.id,
            )
            for c, day in zip(facts.cash, on, strict=False)
            # the bank took it back before that date: never there
            if c.undone_on is not None or c.returned_on is None or c.returned_on > day
        ]
        pending = tuple(
            dataclasses.replace(p, booking=day, value=None)
            for p, day in zip(facts.pending, on[len(facts.cash) :], strict=True)
        )
        yield dataclasses.replace(facts, cash=tuple(cash), pending=pending)


@settings(max_examples=150, deadline=None)
@given(seed=st.integers(0, 2**32 - 1))
def test_an_outcome_stated_is_every_date_s(seed: int) -> None:
    """Review round 11: an acceleration is decided when its payments decide it the same on each of
    their dates, and only then — within the budget; or when any part of one that waits or was taken
    back may have sent money the bank took back to other sums (round 12, `_Money.crossed`)."""
    facts = _two_dated(random.Random(seed))
    read = _outcome(_replay(facts))
    if "beyond" in read:
        return
    each = {_outcome(_replay(one)) for one in _on_single_dates(facts)}
    decided = len(each) == 1 and ":" not in next(iter(each))
    parts = facts.pending or any(c.undone_on for c in facts.cash)
    parts = parts and any(c.returned_on and not c.undone_on for c in facts.cash)
    assert ({read} == each) if decided and not (parts and ":" in read) else (":" in read), (
        read,
        each,
    )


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


@pytest.mark.parametrize(
    ("day", "stated"), [(9, "acceleration_regularised"), (10, None), (13, None), (15, None)]
)
def test_a_later_date_is_read_once_another_instalment_s_interest_is_due(
    day: int, stated: str | None
) -> None:
    """Golden `pack-payment-dates-around-interest-only-due-date` (fix round 2 on the stack): of
    853,90 € valued on 2025-09-09 and booked on 2025-09-11, 68,46 € pay the interest due on
    2025-09-10 at the later date only. 68,46 € more pay the capital they left, or, from the very day
    the next instalment falls due, 2025-10-10, its interest first. On f0e8b38 « réglé » each day."""
    case = golden.read_case(
        golden.GOLDEN
        / "professional_loan"
        / "pack-payment-dates-around-interest-only-due-date.yaml"
    )
    first, second = case.facts.cash
    cash = (first, dataclasses.replace(second, date=date(2025, 10, day), booking=None, value=None))
    facts = dataclasses.replace(case.facts, cash=cash)
    result = engine.replay(
        facts, [golden.pack_for(case)], golden.book_for(case), through=case.as_of
    )
    details = {s.detail for s in result.statuses if s.reason == "acceleration_undetermined"}
    if stated:
        assert (details, stated in {n.code for n in result.notes}) == (set(), True)
    else:
        assert details == {"payment_date:2025-09-11:2025-09-09,imputation:2025-10-15"}
