"""M3b-3 review round 10 (new:third-debt-order-never-read): the debt each payment of a file pays
when the debtor did not say (C. civ. 1342-10; `engine.debts`; OQ-21, founder question 36).

A notice was left without effect, or not, only when every order of the file's debts says the same.
The engine reads the orders at the ends; an oracle here reads every order of every payment."""

from __future__ import annotations

import dataclasses
import itertools
import random
from collections.abc import Mapping, Sequence
from datetime import date, timedelta
from functools import lru_cache
from typing import Any

import pytest
from hypothesis import assume, given, settings
from hypothesis import strategies as st
from loader_dates import as_loaded
from test_engine_readings import _acc, _counting, _notice

from collectoo_worker import golden
from collectoo_worker.engine import debts, readings, replay
from collectoo_worker.engine.facts import CashEvent, Delta, Facts, Item, PendingMoney, ScheduleLine

CASES = golden.GOLDEN / "professional_loan"
A, B, Z = "PRO-2022-7", "PRO-2023-8", "PRO-2024-9"
START = date(2025, 8, 20)


# -- the orders ------------------------------------------------------------------------------------


def _orders(
    payments: Sequence[debts.Payment], contested: str
) -> tuple[dict[str, debts.Order], list[dict[str, debts.Order]] | None]:
    file = debts.Debts("L", tuple(payments))
    return file.first(), file.others(contested)


def test_one_payment_is_read_on_the_loan_first_then_last() -> None:
    first, others = _orders([debts.Payment("P", (), ("X", "L", "Y"))], "P")
    assert first == {"P": ((("L",), ("X", "Y")),)}
    assert others == [{"P": ((("X", "Y"), ("L",)),)}]


def test_what_a_payment_leaves_of_the_debt_it_names_goes_on_the_others_due() -> None:
    first, others = _orders([debts.Payment("P", ("X",), ("L", "Y"))], "P")
    assert first == {"P": ((("X",),), (("L",), ("Y",)))}
    assert others == [{"P": ((("X",),), (("Y",), ("L",)))}]


def test_a_debt_a_later_payment_names_alone_is_paid_first_in_turn() -> None:
    """The third order of the finding: P on X, that Q names, before Y — right after the loan and
    before it when P was made before the notice's last instalment fell due."""
    q = debts.Payment("Q", ("X",), ("L", "Y"))
    for before_claim in (False, True):
        p = debts.Payment("P", (), ("L", "Y", "X"), before_claim=before_claim)
        first, others = _orders([p, q], "P")
        assert first["P"] == ((("L",), ("Y", "X")),)
        assert others is not None
        assert [o["P"] for o in others] == [
            ((("L",), ("X",), ("Y",)),),
            *([((("X",), ("L",), ("Y",)),)] if before_claim else []),
            ((("Y", "X"), ("L",)),),
        ]
        # what Q leaves of X: nothing more to name after it
        assert {o["Q"] for o in others} == {
            ((("X",),), (("L",), ("Y",))),
            ((("X",),), (("Y",), ("L",))),
        }


def test_a_payment_s_allocations_held_at_once_have_the_order_of_the_first() -> None:
    """P in two allocations, Q, which names X, booked between them: the second is read as the first,
    X in turn too, whichever is short; P whole, booked first, has the same orders. Returned, it is
    turned once."""
    q = debts.Payment("Q", ("X",), ("L", "Y"))
    for returned in (False, True):
        whole = debts.Payment("P", (), ("L", "Y", "X"), before_claim=True, returned=returned)
        p_1, p_2 = (dataclasses.replace(whole, id=x, whole="P1") for x in ("P1", "P2"))
        _first, once = _orders([whole, q], "P")
        assert once is not None
        for contested in ("P1", "P2"):
            _first, others = _orders([p_1, q, p_2], contested)
            assert others is not None
            assert [(o["P1"], o["P2"], o["Q"]) for o in others] == [
                (o["P"], o["P"], o["Q"]) for o in once
            ]


def test_a_debt_no_later_payment_names_is_one_of_the_others() -> None:
    """R comes after Q, which names X: what R leaves of X matters to no later payment, so R is read
    on the loan first and last alone, no order more."""
    p, r = (debts.Payment(x, (), ("L", "Y", "X")) for x in ("P", "R"))
    _first, others = _orders([p, debts.Payment("Q", ("X",), ("L", "Y")), r], "P")
    assert others is not None and len(others) == 2
    assert [o["R"] for o in others] == [((("L",), ("Y", "X")),), ((("Y", "X"), ("L",)),)]


def test_several_debts_named_later_are_paid_first_each_in_turn() -> None:
    p = debts.Payment("P", (), ("L", "X", "Y", "Z"))
    later = [debts.Payment("Q", ("X",), ("L",)), debts.Payment("R", ("Y",), ("L",))]
    _first, others = _orders([p, *later], "P")
    assert others is not None
    assert [o["P"] for o in others] == [
        ((("L",), ("X",), ("Y",), ("Z",)),),
        ((("L",), ("Y",), ("X",), ("Z",)),),
        ((("X", "Y", "Z"), ("L",)),),
    ]


def test_a_debt_a_later_payment_names_with_the_loan_is_paid_last_in_turn() -> None:
    p = debts.Payment("P", (), ("L", "X", "Y"))
    q = debts.Payment("Q", ("L", "X"), ("Y",))
    _first, others = _orders([p, q], "P")
    assert others is not None
    assert [o["P"] for o in others] == [((("Y",), ("X",), ("L",)),)]


def test_several_debts_named_with_the_loan_are_paid_last_each_in_turn() -> None:
    p = debts.Payment("P", (), ("L", "X", "Y", "Z"))
    later = [debts.Payment("Q", ("L", "X"), ()), debts.Payment("R", ("L", "Y"), ())]
    _first, others = _orders([p, *later], "P")
    assert others is not None
    assert [o["P"] for o in others] == [
        ((("Z",), ("X",), ("Y",), ("L",)),),
        ((("Z",), ("Y",), ("X",), ("L",)),),
    ]


def test_a_debt_named_before_it_was_due_is_paid_first_of_the_others() -> None:
    """A later payment naming none finds the others the more owed: X, not due when it comes, may
    not be paid by it."""
    p = debts.Payment("P", ("Y", "X"), ("L",), ahead=("X",))
    q = debts.Payment("Q", (), ("L", "Y"))
    _first, others = _orders([p, q], "P")
    assert others == [{"P": ((("X",), ("Y",)), (("L",),)), "Q": ((("Y",), ("L",)),)}]
    # named with the loan later, it is paid last all the same
    _first, others = _orders([p, debts.Payment("Q", ("L", "X"), ("Y",))], "P")
    assert others is not None
    assert [o["P"] for o in others] == [((("Y",), ("X",)), (("L",),))]


def test_a_payment_taken_back_is_read_on_the_loan_first_and_last_whichever_way_the_others_are() -> (
    None
):
    payments = [
        debts.Payment("P", (), ("L", "X"), returned=True),
        debts.Payment("Q", (), ("L", "X")),
    ]
    first, others = _orders(payments, "P")
    on, off = ((("L",), ("X",)),), ((("X",), ("L",)),)
    assert first == {"P": on, "Q": on}
    assert others is not None
    assert sorted((o["P"], o["Q"]) for o in others) == sorted([(off, off), (off, on), (on, off)])
    # before the first payment left short, every order pays the same; one with a debt alone too
    alone = [debts.Payment("P", (), ("L",), returned=True), debts.Payment("Q", (), ("L", "X"))]
    assert _orders(payments, "Q")[1] == [{"P": off, "Q": off}]
    assert _orders(alone, "P")[1] == [{"P": ((("L",),),), "Q": off}]


@pytest.mark.parametrize("kind", ["fills", "shares", "returned"])
def test_more_orders_than_an_acceleration_reads_are_not_listed(kind: str) -> None:
    def later(n: int) -> list[debts.Payment]:
        if kind == "returned":
            return [debts.Payment(f"Q{k}", (), ("L", "X"), returned=True) for k in range(n)]
        with_loan = ("L",) if kind == "shares" else ()
        return [debts.Payment(f"Q{k}", (*with_loan, f"X{k}"), ("L",)) for k in range(n)]

    p = debts.Payment("P", (), ("L", "X", *(f"X{k}" for k in range(4))))
    assert _orders([p, *later(3)], "P")[1] is not None
    assert _orders([p, *later(4)], "P")[1] is None
    # one with a debt alone, taken back, turns nothing
    alone = [debts.Payment(f"R{k}", (), ("L",), returned=True) for k in range(4)]
    assert _orders([p, *alone], "P")[1] is not None


def test_what_fell_due_since_an_early_payment_is_a_debt_of_its_own() -> None:
    since = debts.since("X")
    assert since != "X" and debts.debt(since) == "X" == debts.debt("X")
    early = debts.Payment("P", ("X",), ("L", since))
    first, others = _orders([early], "P")
    assert first == {"P": ((("X",),), (("L",), (since,)))}
    assert others == [{"P": ((("X",),), ((since,), ("L",)))}]
    # it follows its loan where a later payment names the loan
    unnamed = debts.Payment("P", (), ("L", "Y", "X", since))
    _first, others = _orders([unnamed, debts.Payment("Q", ("X",), ("L",))], "P")
    assert others is not None
    assert others[0]["P"] == ((("L",), ("X", since), ("Y",)),)


# -- three loans -----------------------------------------------------------------------------------


@lru_cache
def _file(name: str) -> tuple[Facts, Any, Any]:
    """A golden case's facts, pack and rates."""
    case = golden.read_case(CASES / f"{name}.yaml")
    return case.facts, golden.pack_for(case), golden.book_for(case)


def _outcome(facts: Facts, item: str = A) -> str:
    """How the loan's acceleration was decided, the figures of an undetermined one checked."""
    _facts, pack, book = _file("pack-example-2.d1")
    result = replay.replay(
        as_loaded(facts),
        [pack],
        book,
        through=date(2025, 12, 31),
        working_day=lambda _d: True,
    )
    details = {
        s.detail
        for s in result.statuses
        if s.reason == "acceleration_undetermined" and s.item_id == item
    }
    if details:
        assert not [c for c in result.charges if c.item_id == item]
        (detail,) = details
        return detail
    said = ("acceleration_", "other_notice_regularised")
    codes = [n.code for n in result.notes if n.item_id == item and n.code.startswith(said)]
    return codes[0] if codes else "counted"


PAID, NOTHING, COUNTED = "acceleration_regularised", "acceleration_nothing_due", "counted"


@pytest.mark.parametrize(
    ("case", "named", "read"),
    [
        # VIR-1 before the receipt: nothing unpaid at it if it paid PRO-2023-8, that VIR-2 names
        (
            "pack-three-loans-unnamed-payment-then-named",
            {(Z, B): COUNTED, (B, A): NOTHING},
            "several_debts_imputation:2025-09-23,nothing_due:2025-09-15:2025-09-15:unpaid",
        ),
        # VIR-1 in the delay: the arrears paid but if it paid PRO-2023-8, that VIR-2 does not name
        (
            "pack-three-loans-unnamed-payment-then-named-in-delay",
            {(B, Z): COUNTED, (Z, A): PAID},
            "several_debts_imputation:2025-09-23",
        ),
    ],
)
def test_which_other_debt_was_paid_first_decides_when_a_later_payment_names_one(
    case: str, named: Mapping[tuple[str, str], str], read: str
) -> None:
    """The finding's two files, as they are and as two orders of the debts pay them (the loans the
    two payments then name): on 216aa1f the first counted and the second was said « réglé »."""
    facts, _p, _b = _file(case)
    vir_1, vir_2 = facts.cash
    assert _outcome(facts) == read
    for (first, second), outcome in named.items():
        cash = (
            dataclasses.replace(vir_1, designation=(first,)),
            dataclasses.replace(vir_2, designation=(second,)),
        )
        assert _outcome(dataclasses.replace(facts, cash=cash)) == outcome


@pytest.mark.parametrize("amount", [150_000, 92_535, 50_500])
def test_every_other_debt_is_paid_before_the_loan_never_the_first_alone(amount: int) -> None:
    """Mutant V12 of round 9's verifier: with the first of the others alone before the loan, 1
    500,00 € in the delay paid 505,00 € and #39's 925,35 €: « réglé », though 505,00 € more were due
    on the third."""
    facts, _p, _b = _file("pack-three-loans-unnamed-payment-then-named-in-delay")
    paid = CashEvent("VIR", date(2025, 9, 18), amount)
    read = _outcome(dataclasses.replace(facts, cash=(paid,)))
    assert read == (COUNTED if amount == 50_500 else "several_debts_imputation:2025-09-23")
    whole = dataclasses.replace(paid, amount_minor=92_535 + 2 * 50_500)
    assert _outcome(dataclasses.replace(facts, cash=(whole,))) == PAID


def test_between_nothing_due_and_unpaid_the_arrears_may_have_been_paid_in_the_delay() -> None:
    """Two payments of 925,35 € naming none; PRO-2023-8 and PRO-2024-9 owe 505,00 € each. On PRO-
    2022-7 first, V1 (2025-09-13) left nothing unpaid at the receipt; on it last, 1 850,70 - 1
    010,00 = 840,70 € of #39's 925,35 €: unpaid. Between the two — V1 on the others, V2 on it —
    V2 paid it inside the delay: never said « n'a pas été réglé » then; made before the receipt or
    after the last day, V2 pays nothing in the delay."""
    facts, _p, _b = _file("pack-three-loans-unnamed-payment-then-named-in-delay")
    v_1 = CashEvent("V1", date(2025, 9, 13), 92_535)
    nothing = "several_debts_imputation:2025-09-23,nothing_due:2025-09-15:2025-09-15:"
    for day, said in ((14, "unpaid"), (15, "paid_or_unpaid"), (23, "paid_or_unpaid")):
        v_2 = CashEvent("V2", date(2025, 9, day), 92_535)
        assert _outcome(dataclasses.replace(facts, cash=(v_1, v_2))) == f"{nothing}{said}", day
    v_2 = CashEvent("V2", date(2025, 9, 24), 92_535)
    assert _outcome(dataclasses.replace(facts, cash=(v_1, v_2))) == f"{nothing}unpaid"
    between = (
        dataclasses.replace(v_1, designation=(B, Z)),
        CashEvent("V2", date(2025, 9, 15), 92_535, designation=(A,)),
    )
    assert _outcome(dataclasses.replace(facts, cash=between)) == PAID


def test_what_a_return_in_the_delay_left_may_pay_the_arrears_in_it() -> None:
    """V1 as above; V2, 935,35 € of 2025-09-14, 10,00 € returned by the bank on 2025-09-16, the
    925,35 € left allocated again that day: money of the delay, though V2 came before it. Never
    « n'a pas été réglé » alone, as on 2b4e9a7."""
    facts, _p, _b = _file("pack-three-loans-unnamed-payment-then-named-in-delay")
    came, back = date(2025, 9, 14), date(2025, 9, 16)
    v_1 = CashEvent("V1", date(2025, 9, 13), 92_535)
    v_2 = CashEvent("V2", came, 93_535, order="1", returned_on=back, payment_id="P", booking=came)
    again = CashEvent("V3", back, 92_535, order="2", payment_id="P", booking=came)
    assert _outcome(dataclasses.replace(facts, cash=(v_1, v_2, again))) == (
        "several_debts_imputation:2025-09-23,nothing_due:2025-09-15:2025-09-15:paid_or_unpaid"
    )


def _two_loans(*cash: CashEvent, fee: tuple[int, date] | None = None) -> Facts:
    """PRO-2022-7's #39 (925,35 €) and 505,00 € of PRO-2023-8, due when PRO-2022-7's notice is
    received on 2025-09-15 (last day 2025-09-23); PRO-2023-8 has none."""
    facts, _p, _b = _file("pack-two-loans-undesignated-payment")
    items, deltas = list(facts.items), list(facts.deltas)
    if fee is not None:
        items.append(Item("FEE", "other", fee[1]))
        deltas.append(Delta("FEE", "principal", START, fee[0], "opening"))
    events = tuple(e for e in facts.events if e.item_id == A)
    return dataclasses.replace(
        facts, items=tuple(items), deltas=tuple(deltas), events=events, cash=cash
    )


def test_a_payment_the_bank_took_back_may_have_been_elsewhere_than_the_next() -> None:
    """V1, 100,00 €, returned in the delay; V2, 925,35 €. On PRO-2022-7 first, V2 found 825,35 € of
    it, and V1's return left 100,00 € unpaid; on it last, 925,35 - 405,00 = 520,35 €; V1 on
    PRO-2023-8 and V2 on PRO-2022-7, nothing was due at the receipt or after."""
    v_1 = CashEvent("V1", date(2025, 9, 12), 10_000, returned_on=date(2025, 9, 20))
    v_2 = CashEvent("V2", date(2025, 9, 13), 92_535)
    assert _outcome(_two_loans(v_1, v_2)) == (
        "several_debts_imputation:2025-09-23,nothing_due:2025-09-15:2025-09-15:unpaid"
    )


def test_what_the_due_debts_leave_of_a_payment_goes_on_one_not_yet_due() -> None:
    """V1, 10,00 € on PRO-2022-7, returned in the delay; V2, 925,35 + 505,00 €, came when 1 420,35 €
    were due: the 10,00 € left paid the fee due in October, as the pack books them, so V1's return
    left 10,00 € of #39 unpaid — the notice's instalments first or not."""
    v_1 = CashEvent("V1", date(2025, 9, 12), 1_000, returned_on=date(2025, 9, 20), designation=(A,))
    v_2 = CashEvent("V2", date(2025, 9, 13), 92_535 + 50_500)
    assert _outcome(_two_loans(v_1, v_2, fee=(5_000, date(2025, 10, 10)))) == COUNTED


def test_the_orders_are_read_only_where_a_payment_is_short_of_its_debts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Of 925,35 + 505,00 €, a cent less than all is read in two orders; all of it, or nothing left
    to a second debt, in one: the replays of a file of one debt."""
    for amount, replays in ((143_034, 2), (143_035, 1), (150_000, 1)):
        calls = _counting(monkeypatch)
        _outcome(_two_loans(CashEvent("V", date(2025, 9, 18), amount)))
        monkeypatch.undo()
        assert len(calls) == replays, amount


def test_what_each_payment_of_a_file_may_pay() -> None:
    """The payments the orders are read for, a notice received on 2025-09-15 (last day 2025-09-23)
    claiming PRO-2022-7's #39, due 2025-09-10: what the debtor names, the others due that day, those
    named before they were due (the last due first), the bank returns by the last day; never a
    netting, a payment made after it nor one live no day."""
    facts, pack, book = _file("pack-two-loans-undesignated-payment")
    dues = {"V": date(2025, 8, 15), "W": None, "X": date(2025, 9, 20), "Y": date(2025, 9, 25)}
    facts = dataclasses.replace(
        facts, items=(*facts.items, *(Item(name, "other", due) for name, due in dues.items()))
    )

    def paid(day: str, *named: str, returned: str | None = None, kind: str = "payment") -> Any:
        back = None if returned is None else date.fromisoformat(returned)
        return CashEvent(f"{kind}:{day}", date.fromisoformat(day), 1, kind, named, returned_on=back)

    cash = [
        paid("2025-08-12"),
        paid("2025-09-09", "Y", "X"),
        paid("2025-09-10", returned="2025-09-24"),
        paid("2025-09-19", kind="netting"),
        paid("2025-09-20", A, "Y", returned="2025-09-23"),
        paid("2025-09-22", returned="2025-09-22"),
        paid("2025-09-24"),
    ]
    run = replay._Run(facts, [pack], book, date(2025, 12, 31), None, None, None)
    item = next(i for i in facts.items if i.id == A)
    read = run._debts(cash, item, date(2025, 9, 15), date(2025, 9, 23))
    assert read.loan == A
    assert list(read.payments) == [
        debts.Payment(
            "payment:2025-08-12",
            (),
            (A, B, "V", "W", debts.since(B)),
            before_claim=True,
            amount_minor=1,
        ),
        debts.Payment(
            "payment:2025-09-09",
            ("X", "Y"),
            (A, B, "V", "W"),
            ("Y", "X"),
            before_claim=True,
            amount_minor=1,
        ),
        debts.Payment("payment:2025-09-10", (), (A, B, "V", "W"), amount_minor=1),
        debts.Payment(
            "payment:2025-09-20",
            (A, "Y"),
            (B, "V", "W", "X"),
            ("Y",),
            returned=True,
            amount_minor=1,
        ),
    ]


def test_money_pending_in_the_delay_may_have_paid_the_arrears_too() -> None:
    """V, 925,35 €, came before the receipt: on PRO-2022-7 first nothing was due, on a 50,00 € fee
    first 50,00 € were left. 10,00 € waiting since 2025-09-18 leave them unpaid, but an order
    between the two may have had them pay the rest: « réglé ou non »."""
    facts = _two_loans(CashEvent("V", date(2025, 9, 13), 92_535), fee=(5_000, date(2025, 9, 1)))
    one = [x for x in facts.items if x.id != B]
    facts = dataclasses.replace(
        facts,
        items=tuple(one),
        schedule=tuple(x for x in facts.schedule if x.item_id != B),
        deltas=tuple(x for x in facts.deltas if x.item_id != B),
    )
    nothing = "several_debts_imputation:2025-09-23,nothing_due:2025-09-15:2025-09-15:"
    assert _outcome(facts) == f"{nothing}unpaid"
    waiting = PendingMoney("M", "matched", 1_000, date(2025, 9, 18), date(2025, 9, 18))
    read = _outcome(dataclasses.replace(facts, pending=(waiting,)))
    assert read.endswith(f"{nothing}paid_or_unpaid")


def test_more_orders_than_the_budget_are_not_counted() -> None:
    """V names none, then four payments one fee each: which fee V paid first may be any of four,
    twenty-four orders. Never decided by the first alone."""
    facts = _two_loans(
        CashEvent("V", date(2025, 9, 17), 10_000),
        *(
            CashEvent(f"Q{k}", date(2025, 9, 18), 1_000, designation=(f"F{k}",), order=str(k))
            for k in range(4)
        ),
    )
    fees = [f"F{k}" for k in range(4)]
    facts = dataclasses.replace(
        facts,
        items=(*facts.items, *(Item(f, "other", date(2025, 9, 1)) for f in fees)),
        deltas=(*facts.deltas, *(Delta(f, "principal", START, 5_000, "opening") for f in fees)),
    )
    assert _outcome(facts) == "readings_beyond_budget:10"


def test_the_replays_of_a_reading_beyond_the_budget_are_spent() -> None:
    """MED-2 was left without effect: one replay. Another notice's delay ends on 2025-09-29, between
    the two dates of three payments: eight more, then eight for V, which names none — not made. A
    third, ended on 2025-10-02, was complied with in both of its two; but nine is all an
    acceleration may take (founder question 29): it is not read."""
    late = [
        CashEvent(
            f"T{k}",
            date(2025, 9, 29),
            31_000,
            booking=date(2025, 10, 1),
            value=date(2025, 9, 29),
            payment_id=f"T{k}",
            designation=(A,),
        )
        for k in range(3)
    ]
    facts = _two_loans(CashEvent("V", date(2025, 9, 25), 20_000), *late)
    events = [
        dataclasses.replace(e, date=date(2025, 10, 6)) if e.kind == "acceleration" else e
        for e in facts.events
    ]
    second, third = (
        dataclasses.replace(_notice(name, "2025-09-15", days), item_id=A)
        for name, days in (("SECOND", 14), ("THIRD", 17))
    )
    assert _outcome(dataclasses.replace(facts, events=tuple(events))) == COUNTED
    assert _outcome(dataclasses.replace(facts, events=(*events, third))) == (
        "other_notice_regularised"
    )
    assert _outcome(dataclasses.replace(facts, events=(*events, second, third))) == (
        "readings_beyond_budget:17,other_notice:2025-09-15:2025-09-29"
    )


# -- a payment made before our start, and what the other loans owed that day ----------------------


def _early_file(  # noqa: PLR0913 - the file's variants
    amount: int,
    *,
    named: tuple[str, ...] = (B,),
    interest: int = 0,
    b_accelerated: tuple[int, date] | None = None,
    receipt: tuple[str, int] = ("2025-07-10", 15),
    made: date = date(2025, 7, 15),
) -> Facts:
    """Two loans on one schedule (#38's 853,90 + 71,45 € due 2025-08-10): 10,00 € of PRO-2022-7's
    capital and 505,00 € of PRO-2023-8's are older than #38, whose capital neither paid; PRO-2022-7
    is accelerated on 2025-09-01."""
    facts, _p, _b = _file("pack-example-2.d1")
    (loan,) = facts.items
    events = [
        dataclasses.replace(_notice("NA", *receipt), item_id=A),
        dataclasses.replace(_acc("NA", date(2025, 9, 1), "DA"), item_id=A),
    ]
    if b_accelerated is not None:
        events += [
            dataclasses.replace(_notice("NB", "2025-07-10", b_accelerated[0]), item_id=B),
            dataclasses.replace(_acc("NB", b_accelerated[1], "DB"), item_id=B),
        ]
    crd = 1_956_047 + 85_390
    deltas = [
        Delta(A, "principal", START, crd + 1_000, "opening"),
        Delta(B, "principal", START, crd + 50_500, "opening"),
    ]
    if interest:
        deltas.append(Delta(B, "contractual_interest", START, interest, "opening"))
    return dataclasses.replace(
        facts,
        items=(loan, dataclasses.replace(loan, id=B)),
        schedule=(*facts.schedule, *(dataclasses.replace(x, item_id=B) for x in facts.schedule)),
        deltas=tuple(deltas),
        events=tuple(events),
        cash=(CashEvent("V", made, amount, designation=named),),
    )


BEFORE_US = (
    "several_debts_imputation:2025-07-25,before_servicing_start:2025-07-25,"
    "nothing_due:2025-07-10:2025-07-10:paid_or_unpaid"
)


@pytest.mark.parametrize(
    ("amount", "changes", "read"),
    [
        # what PRO-2023-8 owed on 2025-07-15, and a cent less than PRO-2022-7's 10,00 € more
        (50_500, {}, COUNTED),
        (51_499, {}, COUNTED),
        # the rest pays PRO-2022-7's 10,00 €, or PRO-2023-8's #38 before its day
        (51_500, {}, BEFORE_US),
        (60_000, {}, BEFORE_US),
        # 5,00 € of older interest too, beside #38's 71,45 €
        (51_500, {"interest": 7_145 + 500}, COUNTED),
        (52_000, {"interest": 7_145 + 500}, BEFORE_US),
        # accelerated since, all of it due at our start with its indemnity: not on 2025-07-15
        (51_499, {"b_accelerated": (4, START)}, COUNTED),
        (51_500, {"b_accelerated": (4, START)}, BEFORE_US),
        # accelerated before the payment: all of PRO-2023-8 was due
        (60_000, {"b_accelerated": (3, date(2025, 7, 14))}, COUNTED),
        # its whole capital due, and no indemnity of ours: 10,00 € are left for PRO-2022-7
        (2_092_937, {"b_accelerated": (3, date(2025, 7, 15))}, BEFORE_US.partition(",")[2]),
        # made on #38's day, when it was due; its interest too
        (60_000, {"made": date(2025, 8, 10), "receipt": ("2025-08-01", 11)}, COUNTED),
        (
            143_035,
            {"made": date(2025, 8, 10), "receipt": ("2025-08-01", 11), "interest": 7_145},
            COUNTED,
        ),
    ],
)
def test_an_early_payment_pays_what_the_other_loan_owed_on_its_own_date(
    amount: int, changes: Mapping[str, Any], read: str
) -> None:
    """Found beside new:pre-start-payment-in-a-delay-ended-before-our-start-read-at-our-start: V,
    made on 2025-07-15 naming PRO-2023-8, was read as paying what PRO-2023-8 owed at our start —
    its #38 due 2025-08-10, its acceleration of our start —, and the acceleration of PRO-2022-7
    counted, though the file does not say what the rest paid."""
    assert _outcome(_early_file(amount, **changes)) == read


def test_an_early_payment_made_the_day_before_an_instalment_does_not_owe_it() -> None:
    facts = _early_file(60_000, made=date(2025, 8, 9), receipt=("2025-08-01", 11))
    assert _outcome(facts).startswith("several_debts_imputation:2025-08-12")


def test_what_the_other_loan_owes_since_is_read_to_our_start_and_no_more_than_it_owes() -> None:
    """V, made on 2025-07-15, names PRO-2023-8. Its #38 due on our start, 71,45 € of interest are
    posted that day, owed since V: V's 576,45 € paid PRO-2023-8's 505,00 €, and the 71,45 € left
    PRO-2022-7's 10,00 € or that interest. And 300,00 € left of PRO-2023-8's #38 when it opens:
    400,00 € paid them at most, and PRO-2022-7's 10,00 € in every order."""
    facts = _early_file(57_645)
    on_start = [
        dataclasses.replace(x, due_date=START) if x.item_id == B and x.due_date < START else x
        for x in facts.schedule
        if x.item_id == A or x.due_date >= date(2025, 8, 10)
    ]
    assert _outcome(dataclasses.replace(facts, schedule=tuple(on_start))) == BEFORE_US
    facts = _early_file(40_000)
    deltas = (facts.deltas[0], Delta(B, "principal", START, 1_956_047 + 30_000, "opening"))
    assert _outcome(dataclasses.replace(facts, deltas=deltas)) == BEFORE_US.partition(",")[2]


def test_an_early_payment_may_pay_the_loan_s_own_instalment_due_since() -> None:
    """V, 863,90 € naming none, 2025-07-15: our start books it on what PRO-2022-7 owes there, its
    10,00 € and #38's 853,90 € claimed on 2025-08-14 (founder question 10), so nothing was due; or
    505,00 € of it on PRO-2023-8 first, and #38 stays unpaid."""
    facts = _early_file(86_390, named=(), receipt=("2025-08-14", 15))
    assert _outcome(facts) == (
        "several_debts_imputation:2025-08-29,nothing_due:2025-08-14:2025-08-20:unpaid"
    )


def test_payments_made_before_our_start_are_read_in_the_order_of_their_own_dates() -> None:
    """V2 (505,00 €, 2025-07-14) naming PRO-2023-8, posted after V1 (505,00 €, 2025-07-15), which
    names none: V2 paid PRO-2023-8's 505,00 € first, V1 found only PRO-2022-7's 10,00 € due that
    day (or PRO-2023-8's #38 before its day)."""
    facts = _early_file(50_500, named=())
    (v_1,) = facts.cash
    v_1 = dataclasses.replace(v_1, order="001")
    v_2 = CashEvent("V2", date(2025, 7, 14), 50_500, designation=(B,), order="002")
    assert _outcome(dataclasses.replace(facts, cash=(v_1, v_2))) == BEFORE_US
    # both named: PRO-2022-7's 10,00 € paid whichever way the 495,00 € left go
    named = dataclasses.replace(v_1, designation=(A,))
    assert _outcome(dataclasses.replace(facts, cash=(named, v_2))) == BEFORE_US.partition(",")[2]


# -- every order of every payment -----------------------------------------------------------------


def _every_order(payment: debts.Payment) -> list[debts.Order]:
    """Every permutation of the debts it names, then of the others due (of one loan, what fell due
    since an early payment never before what was due already)."""
    out: list[debts.Order] = []
    for named, due in itertools.product(
        itertools.permutations(payment.named), itertools.permutations(payment.due)
    ):
        flat = (*named, *due)
        if all(
            debts.debt(d) not in flat or flat.index(debts.debt(d)) <= flat.index(d) for d in flat
        ):
            out.append(tuple(tuple((d,) for d in block) for block in (named, due) if block))
    return out


def _oracle(  # noqa: PLR0913, PLR0917 - in place of `_Run._probes`
    self: Any,
    plan: Sequence[Sequence[CashEvent]],
    item: Item,
    receipt: date,
    last: date,
    decided: Mapping[str, readings.Outcome],
    _spent: int,
) -> tuple[list[list[Any]], int, int]:
    out = []
    for cash in plan:
        file = self._debts(cash, item, receipt, last)
        orders = itertools.product(*(_every_order(p) for p in file.payments))
        out.append(
            [
                self._probe(
                    cash,
                    item,
                    receipt,
                    last,
                    decided,
                    {p.id: o for p, o in zip(file.payments, order, strict=True)},
                )
                for order in orders
            ]
        )
    return out, 1, 1


def _random_file(rnd: random.Random) -> Facts:
    """One loan with a notice and an acceleration, one or two other debts — loans with their own
    schedule or not —, one to three payments (a few cents each) before and after our start."""
    facts, _p, _b = _file("pack-example-2.d1")
    (loan,) = facts.items
    receipt = START + timedelta(days=rnd.randint(-25, 25))
    last = receipt + timedelta(days=rnd.choice([5, 8, 10]))

    def schedule(item: str, n: int, most: int) -> list[ScheduleLine]:
        amounts = [(rnd.randint(1, most), rnd.randint(0, 3)) for _ in range(n)]
        left = sum(c for c, _i in amounts)
        out = []
        for k, day in enumerate(sorted(rnd.sample(range(-30, 45), n))):
            capital, interest = amounts[k]
            left -= capital
            due = START + timedelta(days=day)
            line = dataclasses.replace(
                facts.schedule[0],
                item_id=item,
                seq=k + 1,
                due_date=due,
                capital_minor=capital,
                interest_minor=interest,
                crd_after_minor=left,
            )
            out.append(line)
        return out

    items, lines = [loan], schedule(A, 3, 10)
    deltas = [
        Delta(A, "principal", START, sum(x.capital_minor for x in lines) + rnd.randint(0, 6)),
        Delta(A, "late_interest", START, rnd.choice([0, 0, 3])),
    ]
    for name in ("X", "Y")[: rnd.randint(1, 2)]:
        if rnd.random() < 0.5:
            items.append(dataclasses.replace(loan, id=name))
            lines += (own := schedule(name, 2, 10))
            owed = sum(x.capital_minor for x in own) + rnd.randint(0, 4)
        else:
            due = rnd.choice([None, START + timedelta(days=rnd.randint(-5, 36))])
            items.append(Item(name, "other", due))
            owed = rnd.randint(1, 12)
        deltas.append(Delta(name, "principal", START, owed))
        deltas.append(Delta(name, "late_interest", START, rnd.choice([0, 0, 3])))
    cash = []
    names = [i.id for i in items]
    for k in range(rnd.randint(1, 3)):
        day = START + timedelta(days=rnd.randint(-28, (last - START).days + 1))
        named = rnd.choice([(), (), (rnd.choice(names),), tuple(rnd.sample(names, 2))])
        back = day + timedelta(days=rnd.randint(1, 15)) if rnd.random() < 0.15 else None
        cash.append(
            CashEvent(f"P{k}", day, rnd.randint(1, 15), returned_on=back, designation=named)
        )
    events = (
        _notice("N", receipt.isoformat(), (last - receipt).days, item=A),
        dataclasses.replace(
            _acc("N", max(last, START) + timedelta(days=rnd.randint(1, 8))), item_id=A
        ),
    )
    return dataclasses.replace(
        facts,
        items=tuple(items),
        schedule=tuple(lines),
        deltas=tuple(d for d in deltas if d.amount_minor),
        events=events,
        cash=tuple(cash),
    )


def _kind(outcome: str) -> str:
    """The decision, an undetermined one by the readings it names — but whether an order between
    those at the ends turns on the imputation, or pays in the delay (`readings.combine`)."""
    if ":" not in outcome:
        return outcome
    tokens = [t for t in outcome.split(",") if not t.startswith(("imputation:", "nothing_due:"))]
    return ",".join(tokens)


@settings(max_examples=150, deadline=None)
@given(seed=st.integers(0, 2**32 - 1))
def test_the_orders_read_decide_as_every_order_of_every_payment(seed: int) -> None:
    """Decided — counted, « réglé », nothing unpaid — when every order of the file's debts, payment
    by payment, decides the same, and undetermined when two differ."""
    facts = _random_file(random.Random(seed))
    read = _outcome(facts)
    assume("beyond" not in read)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(replay._Run, "_probes", _oracle)
        every = _outcome(facts)
    assert _kind(read) == _kind(every)
    if read.endswith(":unpaid"):
        assert every.endswith(":unpaid")  # « n'a pas été réglé » in every order
