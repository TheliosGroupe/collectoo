"""The four findings M3b-4's last review left open on ada067f, on the consumer pack (they lived in
the notice's readings M3b-3 shares, rewritten at its review round 12: a payment is one input
whatever its allocations, read at the most and at the least the file held of it; tested there on
the professional loan, `test_payment_allocations`). Here D312-16's indemnity is what an acceleration
counted wrongly claimed.

The consumer loan (10 000,00 €, 6 %, 48 months of 234,85 € from 2023-04-05), our start 2025-08-20
with 4 300,00 €: 53,34 € due (less 4 246,66 €, the capital not yet due). The notice received
2025-09-10 (15 days, last day 2025-09-25) claims them and #30: 288,19 €; accelerated 2025-10-03."""

from __future__ import annotations

from dataclasses import replace
from datetime import date

import pytest
from engine_helpers import consumer, notice, tables
from hypothesis import given, settings
from hypothesis import strategies as st
from test_engine_forclusion import PRE
from test_engine_rules import _two_loans

from collectoo_worker.engine import facts as f
from collectoo_worker.engine.replay import Replay, replay

RECEIVED, LAST, ACCELERATED = date(2025, 9, 10), date(2025, 9, 25), date(2025, 10, 3)
RETURNED, THROUGH = date(2025, 10, 10), date(2026, 3, 10)
CLAIMED = 28_819


def _allocated(  # noqa: PLR0913 - an allocation as the loader gives it
    payment: str,
    rank: int,
    amount: int,
    booking: date,
    *,
    value: date | None = None,
    day: date | None = None,
    returned: date | None = None,
    undone: date | None = None,
    ended: int | None = None,
) -> f.CashEvent:
    on = day or booking
    return f.CashEvent(
        f"{payment}-{rank}",
        on,
        amount,
        order=f"{rank:03d}",
        payment_id=payment,
        booking=booking,
        value=value,
        returned_on=on if undone else returned,
        undone_on=undone,
        again=day is not None,
        ended="" if ended is None else f"{ended:03d}",
    )


def _run(*cash: f.CashEvent, principal: int = 430_000) -> Replay:
    events = (
        notice(RECEIVED, sent=RECEIVED, days=15, id="M"),
        f.Event("A", "acceleration", ACCELERATED, details={"notice_event_id": "M"}),
    )
    facts = consumer(principal=principal, events=events, cash=cash)
    return replay(facts, [PRE], tables(), through=THROUGH)


def _read(result: Replay) -> str:
    """`counted`, `regularised`, or what leaves the acceleration undetermined."""
    details = {s.detail for s in result.statuses if s.reason == "acceleration_undetermined"}
    if details:
        (detail,) = details
        return detail
    said = [n.code for n in result.notes if n.code == "acceleration_regularised"]
    return "regularised" if said else "counted"


@given(cut=st.integers(1, CLAIMED - 1), day=st.sampled_from([RECEIVED, date(2025, 9, 20), LAST]))
@settings(max_examples=60, deadline=None)
def test_a_payment_in_two_allocations_returned_after_the_delay_is_read_whole(
    cut: int, day: date
) -> None:
    """new:payment-in-two-live-allocations-returned-after-the-delay-is-read-in-part: 288,19 € made
    in the delay, allocated in two steps and returned on 2025-10-10, were there on its last day:
    regularised, 4 426,01 €, as in one allocation; ada067f read the first step alone and claimed
    4 754,58 €, 322,64 € of D312-16 in it. A cent less leaves the notice without effect."""
    whole = _run(_allocated("P", 1, CLAIMED, day, returned=RETURNED, ended=9))
    steps = _run(
        _allocated("P", 1, cut, day, returned=RETURNED, ended=8),
        _allocated("P", 2, CLAIMED - cut, day, returned=RETURNED, ended=9),
    )
    for result in (whole, steps):
        assert _read(result) == "regularised"
        assert result.totals()["total"] == 442_601
        assert result.charges == ()
    short = _run(
        _allocated("P", 1, cut, day, returned=RETURNED, ended=8),
        _allocated("P", 2, CLAIMED - cut - 1, day, returned=RETURNED, ended=9),
    )
    if cut < CLAIMED - 1:
        assert _read(short) == "counted"
        assert [c.amount_minor for c in short.charges] == [32_264]


@given(cut=st.integers(1, 99_999))
@settings(max_examples=40, deadline=None)
def test_a_delay_ended_before_our_start_reads_a_payment_in_two_allocations_whole(cut: int) -> None:
    """The same where the delay (last day 2025-07-25) ended before our start: golden
    `pack-notice-before-start-returned-payment`'s 1 000,00 € of 2025-07-15, returned on 2025-08-08,
    in two allocations: undetermined with the same figures and dates as in one. What a first step
    alone would have left due (240,79 € of older capital, 100,00 € paid) counts the acceleration."""
    made, back, start = date(2025, 7, 15), date(2025, 8, 8), date(2025, 8, 20)

    def read(*amounts: int) -> Replay:
        events = (
            notice(date(2025, 7, 10), sent=date(2025, 7, 7), days=15, id="M"),
            f.Event("A", "acceleration", date(2025, 9, 1), details={"notice_event_id": "M"}),
        )
        cash = tuple(
            f.CashEvent(
                f"P-{i}",
                made,
                amount,
                order=f"{i:03d}",
                payment_id="P",
                booking=made,
                returned_on=back,
                ended=f"{i + 5:03d}",
            )
            for i, amount in enumerate(amounts)
        )
        facts = consumer(principal=470_000, events=events, cash=cash, start=start)
        return replay(facts, [PRE], tables(), through=THROUGH)

    whole, steps = read(100_000), read(cut, 100_000 - cut)
    for result in (whole, steps):
        assert _read(result) == (
            "before_servicing_start:2025-07-25,nothing_due:2025-07-10:2025-07-10:paid_or_unpaid"
        )
        assert result.totals()["total"] == 470_000
        assert result.charges == ()
        assert [(x.start, x.date) for x in result.limitation] == [
            (date(2025, 6, 5), date(2027, 6, 5))
        ]
    assert _read(read(10_000)) == "counted"


BOOKED, VALUED = date(2025, 9, 27), date(2025, 9, 24)
DATES = "payment_date:2025-09-27:2025-09-24"


@pytest.mark.parametrize(
    ("payments", "amount", "read"),
    [
        (1, CLAIMED, DATES),
        (2, 20_000, f"{DATES},{DATES}"),  # two payments of the same two dates: two
        (2, 100, "counted"),  # 1,00 € each cannot regularise: decides nothing
        (3, 100, "counted"),
    ],
)
def test_a_payment_partly_returned_is_one_among_the_uncertain(
    payments: int, amount: int, read: str
) -> None:
    """new:partly-returned-payment-counted-twice-among-the-uncertain-payments: each booked after the
    last day and valued before it, half of it returned on 2025-10-10 and the rest allocated again
    that day with the same two dates: named once, as without the return. ada067f made an entry an
    allocation, so two payments were four, « au-delà de trois », and left it undetermined."""
    whole, partly = [], []
    for p in range(payments):
        first = _allocated(f"P{p}", 10 * p, amount, BOOKED, value=VALUED)
        whole.append(first)
        partly += [
            replace(first, returned_on=RETURNED, ended=f"{10 * p + 1:03d}"),
            _allocated(f"P{p}", 10 * p + 2, amount // 2, BOOKED, value=VALUED, day=RETURNED),
        ]
    assert _read(_run(*whole)) == _read(_run(*partly)) == read


def test_another_loan_s_acceleration_found_not_to_count_is_not_in_a_reading() -> None:
    """new:another-loan-s-acceleration-found-not-to-count-is-kept-in-a-reading: two loans of
    4 300,00 €. L-2's acceleration of 2025-09-12 is regularised: 576,38 € on 2025-09-08 pay both
    loans' arrears. L-1's notice, received 2025-10-06, is complied with on 2025-10-15: 469,70 €, #31
    of both loans; its acceleration of 2025-10-25 does not count, whether L-2's is recorded or not.
    Kept in the reading, L-2's released its capital and its indemnity took the payment (ada067f:
    7 947,84 €, 305,47 € of D312-16)."""
    cash = (
        f.CashEvent("P1", date(2025, 9, 8), 57_638, booking=date(2025, 9, 8)),
        f.CashEvent("P2", date(2025, 10, 15), 46_970, booking=date(2025, 10, 15)),
    )
    ours = (
        notice(date(2025, 10, 6), sent=date(2025, 10, 6), days=15, id="M1", item="L-1"),
        f.Event("A1", "acceleration", date(2025, 10, 25), "L-1", {"notice_event_id": "M1"}),
    )
    theirs = (
        notice(date(2025, 9, 3), sent=date(2025, 9, 3), days=8, id="M2", item="L-2"),
        f.Event("A2", "acceleration", date(2025, 9, 12), "L-2", {"notice_event_id": "M2"}),
    )

    def run(*events: f.Event) -> Replay:
        facts = _two_loans(consumer(principal=430_000, events=events, cash=cash), "L-2")
        return replay(facts, [PRE], tables(), through=THROUGH)

    alone, beside = run(*ours), run(*ours, *theirs)
    for result, regularised in ((alone, {"L-1"}), (beside, {"L-1", "L-2"})):
        assert {n.item_id for n in result.notes if n.code == "acceleration_regularised"} == (
            regularised
        )
        assert result.statuses == ()
        assert result.charges == ()
        assert result.totals() == alone.totals()


@pytest.mark.parametrize("ids", [("z", "a"), ("a", "z")])
def test_two_payments_of_one_day_are_booked_as_posted(ids: tuple[str, str]) -> None:
    """Mutant N4 (the posting order dropped from the replay's sort): of two payments of 600,00 € on
    2025-09-20, 688,19 € due that day (453,34 € at our start and #30), the first posted, returned on
    2025-10-10, had taken 600,00 €, the other the 88,19 € left, whatever their ids (the loader's are
    random): 4 737,82 €, never 4 226,01 € as if the second had paid first."""
    first, second = ids
    cash = (
        replace(_allocated(first, 1, 60_000, date(2025, 9, 20), returned=RETURNED), id=first),
        replace(_allocated(second, 2, 60_000, date(2025, 9, 20)), id=second),
    )
    facts = consumer(principal=470_000, events=(), cash=cash)
    result = replay(facts, [PRE], tables(), through=THROUGH)
    paid = {c.cash_id: sum(x.amount_minor for x in c.lines) for c in result.cash}
    assert paid == {first: 60_000, second: 8_819}
    assert result.totals()["total"] == 473_782


def test_a_payment_moved_on_the_delay_s_last_day_is_said() -> None:
    """Mutant N6 (`<= last` for `< last`): made on the last day itself, its move is noted."""
    result = _run(
        _allocated("P", 1, CLAIMED, LAST, undone=date(2025, 10, 1), ended=2),
        _allocated("P", 3, CLAIMED, LAST),
    )
    assert [(n.date, n.detail) for n in result.notes if n.code == "payment_moved"] == [
        (LAST, "2025-10-01")
    ]
    assert _read(result) == "regularised"
    after = date(2025, 9, 26)
    late = _run(
        _allocated("P", 1, CLAIMED, after, undone=date(2025, 10, 1), ended=2),
        _allocated("P", 3, CLAIMED, after),
    )
    assert [n for n in late.notes if n.code == "payment_moved"] == []


def test_what_a_payment_left_after_the_delay_is_not_what_was_there_in_it() -> None:
    """Mutant N9 (the money there looked for among every allocation, not those made by the last
    day): 1 000,00 € of 2025-09-12 returned in part on 2025-09-20, inside the delay, its rest of
    400,00 € allocated again after it, on 2025-09-29, and returned too on 2025-10-20; the 288,19 €
    of 2025-09-15 had found nothing left to pay. Whether the notice was left without effect turns
    on what the bank had left of the first: undetermined, no D312-16 — ada067f counted it
    (4 754,15 €), and read as whole on the last day it was « regularised »."""
    left = ((date(2025, 9, 12), 100_000), (date(2025, 9, 20), 40_000), (date(2025, 10, 20), 0))
    first = _allocated("P", 1, 100_000, date(2025, 9, 12), returned=date(2025, 9, 20), ended=3)
    again = _allocated(
        "P", 4, 40_000, date(2025, 9, 12), day=date(2025, 9, 29), returned=date(2025, 10, 20)
    )
    result = _run(
        replace(first, left=left),
        _allocated("Q", 2, CLAIMED, date(2025, 9, 15)),
        replace(again, left=left),
    )
    assert _read(result) not in ("counted", "regularised")
    assert result.charges == ()
