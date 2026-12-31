"""What the engine posts (plan docs/design/m3c-1-plan.md §2, §7): one test per row of its §2.4, to
the cent, by hand. The file of most of them is golden `example-3.d1` without its payment:
12 000,00 € due on 2026-04-01, « 3 fois le taux légal » (7,86 %, then 8,25 % from 2026-07-01), our
start on 2026-04-15 with the penalties from the first late day, a close on each 1st.

By hand, cumulated from 2026-04-02 on 12 000,00 € (minor units, half-up once per rate):
  13 days  1200000 x 786/10000 x 13/365 = 3359,34… → 33,59     to 15/04
  29 days                                 7493,91… → 74,94     to 01/05
  48 days                                12403,72… → 124,04    to 20/05
  60 days                                15504,65… → 155,05    to 01/06
  69 days                                17830,35… → 178,30    to 10/06
  74 days                                19122,41… → 191,22    to 15/06
  90 days                                23256,98… → 232,57    to 01/07
  then 31 days at 8,25 %                  8408,21… → 84,08     to 01/08"""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import fields, replace
from datetime import date
from fractions import Fraction
from typing import Any

import pytest
from engine_helpers import (
    B2B,
    B2C,
    b2b,
    b2c,
    carried_to,
    edited_pack,
    fixture_pack,
    run,
    synthetic_book,
    tables,
)
from posting_world import Row, World, changes, reasons

from collectoo_worker import golden, rule_packs
from collectoo_worker.engine import facts as f
from collectoo_worker.engine import packs
from collectoo_worker.engine import plan as pl
from collectoo_worker.engine import posting as po
from collectoo_worker.engine.packs import Pack
from collectoo_worker.engine.rates import RateBook
from collectoo_worker.engine.replay import SchedulePeriod, replay
from collectoo_worker.ledger.model import (
    ACCRUED_COMPONENTS,
    CHARGED_COMPONENTS,
    SELLER_COMPONENTS,
    Book,
    Component,
    EngineGuardError,
    EntryDraft,
    EntryType,
    InvalidRequestError,
    Line,
    MirrorBrokenError,
    ScopeError,
    UnbalancedEntryError,
)

PENALTY, FLAT, PRINCIPAL = "late_penalty", "b2b_flat_indemnity", "principal"
SELLER = "accrued_interest"  # the seller's own, the opening's
CLOSES = (*(date(2026, m, 1) for m in range(5, 13)), date(2027, 1, 1), date(2027, 2, 1))
STATE: dict[str, Any] = {"closes": CLOSES}


def d(text: str) -> date:
    """« 15/06 » in 2026, « 01/02/27 »."""
    day, month, *year = text.split("/")
    return date(2000 + int(year[0]) if year else 2026, int(month), int(day))


def case(name: str) -> tuple[f.Facts, Pack, RateBook]:
    """A golden case's facts without its money, its pack and its rates."""
    [path] = [p for p in golden.case_paths() if p.stem == name]
    read = golden.read_case(path)
    return replace(read.facts, cash=()), golden.pack_for(read), golden.book_for(read)


def world(name: str = "example-3.d1", *events: f.Event, **changed: Any) -> World:
    facts, pack, book = case(name)
    facts = replace(facts, events=(*facts.events, *events), **changed)
    return World(facts, [pack], book)


def learn(w: World, *events: f.Event, **changed: Any) -> None:
    """Facts recorded since."""
    w.facts = replace(w.facts, events=(*w.facts.events, *events), **changed)


def opening(day: str, kind: str = "sauvegarde") -> f.Event:
    return f.Event(f"OPEN-{day}", "collective_proceeding_opened", d(day), details={"kind": kind})


def nights(w: World, *days: str, **state: Any) -> po.Decision:
    for day in days:
        decision = w.night(d(day), **{**STATE, **state})
    return decision


def paid_in_june() -> World:
    """Row 2: 5 000,00 € on 15/06, allocated on what is booked, then the closes to 01/08."""
    w = world()
    nights(w, "16/04", "01/05", "01/06")
    w.pay("P1", d("15/06"), 500_000)
    nights(w, "16/06", "01/07", "01/08")
    return w


# -- the engine's changes (plan §5.1) --------------------------------------------------------------


def test_a_same_day_netting_is_reserved_from_the_payment() -> None:
    """Row 13. A payment of 5 000,00 € counted on 05/06, a netting of 7 231,22 € the same day,
    applied after it: 64 days of penalties, 165,38, the 40,00, then of the principal only the
    4 768,78 the netting leaves; 25,84 is left. Applied before it: the same. A netting taken back on
    its own day takes nothing; one taken back later gives its principal back, no more."""
    facts, pack, book = case("example-3.d1")
    credit = f.Item("AV-1", "credit_note")
    lines = (("F-2026-118", PRINCIPAL, 723_122), ("AV-1", PRINCIPAL, -723_122))
    paid = f.CashEvent("P1", d("05/06"), 500_000, order="1")
    off = f.CashEvent("N1", d("05/06"), 0, kind="netting", order="2", lines=lines)
    facts = replace(
        facts,
        items=(*facts.items, credit),
        deltas=(*facts.deltas, f.Delta("AV-1", PRINCIPAL, facts.servicing_start, -723_122)),
    )

    def given(*cash: f.CashEvent) -> tuple[dict[str, int], int, int]:
        r = run(replace(facts, cash=cash), B2B, d("31/07"), pack=pack, book=book)
        [p] = [x for x in r.cash if x.cash_id == "P1"]
        taken = {x.component: x.amount_minor for x in p.lines}
        return taken, p.remainder_minor, r.balances.get(("F-2026-118", PRINCIPAL), 0)

    reserved = ({PENALTY: 16_538, FLAT: 4_000, PRINCIPAL: 476_878}, 2_584, 0)
    assert given(paid, off) == reserved
    assert given(paid, replace(off, order="0")) == reserved
    free = {PENALTY: 16_538, FLAT: 4_000, PRINCIPAL: 479_462}
    assert given(paid, replace(off, returned_on=d("05/06"))) == (free, 0, 1_200_000 - 479_462)
    assert given(paid, replace(off, returned_on=d("20/06"))) == (
        reserved[0],
        2_584,
        723_122,
    )
    # the item as a whole is reserved too: a credit of another kind on it counts once
    credited = replace(
        facts,
        deltas=(
            *facts.deltas,
            f.Delta("F-2026-118", "other_balances", facts.servicing_start, -100_000),
        ),
    )
    taken = []
    for day in ("05/06", "06/06"):
        cash = (paid, replace(off, date=d(day)))
        r = run(replace(credited, cash=cash), B2B, d("31/07"), pack=pack, book=book)
        [p] = [x for x in r.cash if x.cash_id == "P1"]
        taken.append({x.component: x.amount_minor for x in p.lines})
    assert taken == [{PENALTY: 16_538, FLAT: 4_000, PRINCIPAL: 376_878}] * 2
    # two nettings of the day, both still to come
    half = tuple((i, c, a // 2) for i, c, a in lines)
    two = [replace(off, id=f"N{n}", order=str(n), lines=half) for n in (2, 3)]
    assert given(paid, *two) == reserved
    # a netting of another debt leaves this one alone
    other = replace(facts, items=(*facts.items, f.Item("F-2", "invoice", due_date=d("01/12"))))
    other = replace(
        other, deltas=(*other.deltas, f.Delta("F-2", PRINCIPAL, facts.servicing_start, 800_000))
    )
    moved = tuple(("F-2" if a > 0 else i, c, a) for i, c, a in lines)
    r = run(replace(other, cash=(paid, replace(off, lines=moved))), B2B, d("31/07"), pack=pack)
    [p] = [x for x in r.cash if x.cash_id == "P1"]
    assert {(x.item_id, x.component): x.amount_minor for x in p.lines} == {
        ("F-2026-118", c): a for c, a in free.items()
    }


def test_a_same_day_netting_reserves_every_component_it_takes() -> None:
    """The invoice with 500,00 of interest due at our start and a credit of 1 000,00 on it,
    11 500,00. A netting of the day takes 7 231,22 of principal and 200,00 of that interest:
    4 068,78 are left for a payment of 5 000,00 €, with the engine's 165,38 and 40,00."""
    facts, pack, book = case("example-3.d1")
    item, start = "F-2026-118", facts.servicing_start
    lines = (
        (item, PRINCIPAL, 723_122),
        (item, SELLER, 20_000),
        ("AV-1", PRINCIPAL, -743_122),
    )
    facts = replace(
        facts,
        items=(*facts.items, f.Item("AV-1", "credit_note")),
        deltas=(
            *facts.deltas,
            f.Delta("AV-1", PRINCIPAL, start, -743_122),
            f.Delta(item, SELLER, start, 50_000),
            f.Delta(item, "other_balances", start, -100_000),
        ),
        cash=(
            f.CashEvent("P1", d("05/06"), 500_000, order="1"),
            f.CashEvent("N1", d("05/06"), 0, kind="netting", order="2", lines=lines),
        ),
    )
    r = run(facts, B2B, d("05/06"), pack=pack, book=book)
    [paid] = [x for x in r.cash if x.cash_id == "P1"]
    assert sum(x.amount_minor for x in paid.lines) == 406_878 + 16_538 + 4_000
    assert sum(v for (i, _c), v in r.balances.items() if i == item) == 0


def test_the_replay_says_the_version_it_used() -> None:
    """Every engine entry names one pack version: the one that governs the file, not every version
    given; none for a file blocked as a whole."""
    facts, pack, book = case("example-3.d1")
    first = edited_pack(B2B)
    later = edited_pack(B2B, revision=2)
    r = run(b2b(), B2B, d("30/09"), pack=first)
    assert r.pack_version_id == str(first.version_id)
    both = replay(b2b(), [first, later], tables(), through=d("30/09"))
    assert both.pack_version_id == str(later.version_id)
    assert both.pack_version_ids == tuple(sorted([str(first.version_id), str(later.version_id)]))
    for n in range(2, 8):  # whatever the order of the two ids
        later = edited_pack(B2B, revision=n)
        both = replay(b2b(), [first, later], tables(), through=d("30/09"))
        assert both.pack_version_id == str(later.version_id), n
    assert replay(facts, [], book, through=d("30/09")).pack_version_id is None
    unknown = replace(facts, creditor_terms=None)
    blocked = run(unknown, B2B, d("30/09"), pack=pack, book=book)
    assert not blocked.computable and blocked.pack_version_id is None


def test_the_replay_says_on_which_days_an_instalment_is_counted() -> None:
    """Whatever the table: from our start, 20/08/2025, to the calculation's day; to an acceleration,
    its very day included; to the day before a judgment, an admissibility, a liquidation, the end of
    our servicing or a rescheduling whose table is not recorded; through a sauvegarde, as kept from
    its day; not while a waiver runs. Nothing on an invoice, nor on a file blocked as a whole."""
    start, through = date(2025, 8, 20), d("01/02")

    def periods(*events: f.Event, **changed: Any) -> list[tuple[date, date, bool]]:
        w = world(SCHEDULED, *events, **changed)
        r = w.replayed(through)
        assert {(x.item_id, x.component) for x in r.schedule_periods} <= {
            (i.id, CONTRACT) for i in w.facts.items
        }
        return [(x.start, x.end, x.kept) for x in r.schedule_periods]

    assert periods() == [(start, through, False)]
    [first] = world(SCHEDULED).facts.claim_policies
    older = replace(first, effective_from=date(2025, 1, 1))
    assert periods(claim_policies=(older,)) == [(start, through, False)]
    assert periods(*ACCELERATED) == [(start, date(2025, 10, 15), False)]
    day, before = date(2025, 11, 20), date(2025, 11, 19)
    for kind in ("judgment", "surendettement_admissible", "rescheduling"):
        assert periods(f.Event("E", kind, day)) == [(start, before, False)], kind
    assert periods(opening("20/11/25", "liquidation")) == [(start, before, False)]
    assert periods(servicing_end=day) == [(start, before, False)]
    kept = [(start, before, False), (day, through, True)]
    assert periods(opening("20/11/25")) == kept
    waiver = replace(
        first,
        claimed=first.claimed - {CONTRACT},
        waiver_scope="from_date",
        effective_from=day,
        version=2,
    )
    again = replace(first, effective_from=d("05/01"), version=3)
    since = [(start, before, False), (d("05/01"), through, False)]
    assert periods(claim_policies=(first, waiver, again)) == since
    # an acceleration of our start's day, and one before it
    for day, left in ((start, [(start, start, False)]), (date(2025, 8, 19), [])):
        assert periods(f.Event("DT", "acceleration", day, details={})) == left
    assert world().replayed(through).schedule_periods == ()
    assert world(SCHEDULED, contract_terms={}).replayed(through).schedule_periods == ()


# -- plan §2.4, row by row -------------------------------------------------------------------------


def test_row_1_no_payment_one_accrual_per_date_and_the_flat_indemnity_at_its_date() -> None:
    w = world()
    decision = nights(w, "15/04", "01/05", "15/08")
    assert w.series(PENALTY) == {
        "2026-04-15": 3_359,
        "2026-05-01": 4_135,
        "2026-06-01": 8_011,
        "2026-07-01": 7_752,
        "2026-08-01": 8_408,
    }
    assert w.series(FLAT) == {"2026-04-15": 4_000}
    # an accrual dated p holds the days before p; the charge added no accrual of its own
    assert [x[:2] for x in w.booked()] == [
        ("2026-04-15", "accrual"),
        ("2026-04-15", "charge"),
        *((f"2026-0{m}-01", "accrual") for m in (5, 6, 7, 8)),
    ]
    assert decision.posted_through == d("01/08")
    assert decision.reasons == ()


def test_row_2_a_payment_between_two_closes() -> None:
    """The accrual at the payment's date; its allocation stays as the ledger has it, « imputation à
    recalculer »."""
    w = paid_in_june()
    after = {k: a for k, a in w.series(PENALTY).items() if k >= "2026-06-15"}
    assert after == {"2026-06-15": 3_617, "2026-07-01": 2_492, "2026-08-01": 5_067}
    [ledger] = [r for r in w.rows if r.id == "P1"]
    assert {c: -a for _i, c, a in ledger.lines} == {
        PENALTY: 15_505,
        FLAT: 4_000,
        PRINCIPAL: 480_495,
    }
    [engine] = w.replayed(d("01/08")).cash
    assert {x.component: x.amount_minor for x in engine.lines} == {
        PENALTY: 19_122,
        FLAT: 4_000,
        PRINCIPAL: 476_878,
    }
    # both leave 7 231,22 on the day of the payment
    assert sum(w.balance(c, d("15/06")) for c in (PRINCIPAL, PENALTY, FLAT)) == 723_122
    decision = w.decide(d("01/08"), **STATE)
    assert decision.plan is None
    assert decision.reasons == (po.Reason(po.REVIEW, po.RESTATEMENT, cash_ids=("P1",)),)


def test_a_split_is_compared_per_receivable() -> None:
    """However many lines give a receivable its amount, in the ledger or in the calculation."""
    r = paid_in_june().replayed(d("01/08"))
    [cash] = r.cash
    same = [
        po.Move(x.item_id, x.component, d("15/06"), -part, "P1")
        for x in cash.lines
        for part in (x.amount_minor - 1, 1)
    ]
    assert po.split_differs(r, same) == ()
    assert po.split_differs(r, same[1:]) == ("P1",)
    halves = [replace(x, amount_minor=y) for x in cash.lines for y in (x.amount_minor - 1, 1)]
    assert po.split_differs(replace(r, cash=(replace(cash, lines=tuple(halves)),)), same) == ()


def test_row_3_a_payment_above_what_the_ledger_holds() -> None:
    """The live figure of 15/06, 12 231,22, paid in full: the ledger held 36,17 less. The debtor who
    paid everything still owes them, and 37,79 on 31/12 (0,12 to 01/07, then 1,50): the money left
    is said, never refunded as an overpayment."""
    w = world()
    nights(w, "16/04", "01/05", "01/06")
    assert w.replayed(d("15/06")).totals()["total"] == 1_223_122
    assert w.pay("P1", d("15/06"), 1_223_122) == 3_617
    decision = nights(w, "16/06")
    assert w.series(PENALTY)["2026-06-15"] == 3_617
    assert reasons(decision) == {po.RESTATEMENT: 0, po.TO_REALLOCATE: 3_617}
    r = w.replayed(d("31/12"))
    assert r.totals()["total"] == 3_779
    assert po.money_left(r, w.left) == 3_617
    # nothing is owed any more, or nothing is left: nothing to say
    nothing = run(b2b(principal=1), B2B, d("01/04"))
    assert po.money_left(nothing, 3_617) == 3_617
    assert po.money_left(replace(nothing, balances={}), 3_617) == 0
    assert po.money_left(r, 0) == 0


def test_row_4_a_late_payment_in_a_closed_month() -> None:
    """5 000,00 € of 20/06 come in on 08/07: 79 days, 204,14, less the 155,05 booked: 49,09 at its
    date; the close of 01/07 reversed at its date, 17,16 instead (11 days on 7 244,14)."""
    w = world()
    nights(w, "16/04", "01/05", "01/06", "01/07")
    assert w.balance(PENALTY, d("01/07")) == 23_257
    w.pay("P1", d("20/06"), 500_000)
    decision = nights(w, "08/07")
    assert changes(decision) == (
        {"2026-07-01 accrual": 7_752},
        {"2026-06-20 accrual": 4_909, "2026-07-01 accrual": 1_716},
    )
    assert sum(w.series(PENALTY).values()) == 22_130


def test_row_5_a_stop_learnt_late() -> None:
    """An opening of 10/06 recorded on 15/08: 9 days stay of June, 178,30 - 155,05."""
    w = world()
    nights(w, "16/04", "01/05", "01/06", "01/07", "01/08")
    learn(w, opening("10/06"))
    decision = nights(w, "15/08")
    assert changes(decision) == (
        {"2026-07-01 accrual": 7_752, "2026-08-01 accrual": 8_408},
        {"2026-07-01 accrual": 2_325},
    )
    assert sum(w.series(PENALTY).values()) == 17_830
    assert decision.reasons == ()
    # the reversals the latest first, then the entries in date order
    assert decision.plan is not None
    assert [b.entry.date for b in decision.plan.reversals] == [d("01/08"), d("01/07")]


def test_row_6_hors_calcul_interest_up_to_its_day_posted_that_day() -> None:
    """A judgment of 10/07, 9 days at 8,25 % on 7 231,22: 14,71, that day; a payment on 20/07 finds
    it; nothing later."""
    w = world()
    nights(w, "16/04", "01/05", "01/06")
    w.pay("P1", d("15/06"), 500_000)
    nights(w, "16/06", "01/07")
    learn(w, f.Event("J", "judgment", d("10/07")))
    decision = nights(w, "12/07")
    assert changes(decision) == ({}, {"2026-07-10 accrual": 1_471})
    owed = w.balance(PENALTY)
    assert w.pay("P2", d("20/07"), 100_000) == 0
    [second] = [r for r in w.rows if r.id == "P2"]
    assert (owed, dict((c, -a) for _i, c, a in second.lines)[PENALTY]) == (7_580, 7_580)
    decision = nights(w, "01/08", "01/09")
    assert decision.plan is None and decision.posted_through == d("01/09")
    assert max(w.series(PENALTY)) == "2026-07-10"
    # its split is the ledger's own: the calculation imputes nothing from the judgment on
    assert decision.reasons == (po.Reason(po.REVIEW, po.RESTATEMENT, cash_ids=("P1",)),)


LOAN = "example-1.d1"
CONTRACT, LATE, INDEMNITY = "contractual_interest", "late_interest", "statutory_indemnity"
LOAN_CLOSES = tuple(date(2025, m, 1) for m in range(9, 13)) + tuple(
    date(2026, m, 1) for m in range(1, 6)
)


def _loan(paid: int = 0) -> World:
    w = world(LOAN)
    w.night(d("01/03"), closes=LOAN_CLOSES)
    if paid:
        w.pay("P1", d("01/03"), paid)
    return w


def test_row_6_an_interest_forfeiture_takes_everything_back() -> None:
    """Golden example-1.d1 closed to 01/03/2026: 78,50 of the schedule's interest, 55,85 late (80
    days of 4 246,66 at 6 %), the indemnity of 270,86: 405,21, all reversed. No posting date on the
    day of the forfeiture, nothing new. Paid 50,00 on the interest: 355,21 reversed, 50,00 wait."""
    by_hand = Fraction(424_666 * 6 * 80, 100 * 365)
    assert round(by_hand) == 5_585
    forfeited = f.Event("F", "interest_forfeiture", d("05/03"))
    w = _loan()
    assert {c: w.balance(c) for c in (CONTRACT, LATE, INDEMNITY)} == {
        CONTRACT: 7_850,
        LATE: 5_585,
        INDEMNITY: 27_086,
    }
    learn(w, forfeited)
    assert w.night(d("04/03"), closes=LOAN_CLOSES).plan is None  # not before its day
    decision = w.night(d("10/03"), closes=LOAN_CLOSES)
    assert (sum(changes(decision)[0].values()), changes(decision)[1]) == (40_521, {})
    assert w.booked() == [] and decision.reasons == ()
    paid = _loan(5_000)
    learn(paid, forfeited)
    decision = paid.night(d("10/03"), closes=LOAN_CLOSES)
    gone, back = changes(decision)
    assert sum(gone.values()) - sum(back.values()) == 35_521
    assert reasons(decision) == {po.INTEREST_FORFEITED: 5_000}
    assert sum(paid.series(CONTRACT).values()) == 5_000
    assert paid.series(LATE) == paid.series(INDEMNITY) == {}
    # the same each night: what was paid waits, nothing else comes back
    decision = paid.night(d("02/04"), closes=LOAN_CLOSES)
    assert decision.plan is None and reasons(decision) == {po.INTEREST_FORFEITED: 5_000}
    # recorded by mistake, voided: the 405,21 at their own dates again
    learn(w, f.Event("V", "interest_forfeiture", d("05/03"), voids="F"))
    w.night(d("10/03"), closes=LOAN_CLOSES)
    assert sum(w.balance(c) for c in (CONTRACT, LATE, INDEMNITY)) == 40_521


def test_a_forfeiture_of_one_loan_is_said_of_what_was_paid_on_it() -> None:
    """The first loan's 68,46 of contract interest and 100,00 of its indemnity paid, then its
    interest forfeited, that loan alone: both wait for that reason, never as « already paid »."""
    w = _two_loans()
    first, _second = (i.id for i in w.facts.items)
    w.night(date(2025, 12, 1), **LOANS_CLOSES)
    paid = ((first, CONTRACT, -6_846), (first, CLAUSE, -10_000))
    w._add(Row("P1", "payment", date(2025, 12, 1), paid))
    learn(w, f.Event("F", "interest_forfeiture", date(2025, 12, 5), item_id=first))
    decision = w.night(date(2025, 12, 10), **LOANS_CLOSES)
    assert [x for x in decision.reasons if x.component] == [
        po.Reason(po.REVIEW, po.INTEREST_FORFEITED, 6_846, first, CONTRACT),
        po.Reason(po.REVIEW, po.INTEREST_FORFEITED, 98_145, first, CLAUSE),
    ]


def test_a_fact_dated_on_the_calculation_s_day_counts_that_day() -> None:
    w = _loan()
    learn(w, f.Event("F", "interest_forfeiture", d("02/03")))
    w.night(d("02/03"), closes=LOAN_CLOSES)
    assert w.booked() == []


def test_a_forfeiture_of_one_loan_leaves_the_other() -> None:
    """Its interest of the days since the last close waits for the next posting date: the day of the
    forfeiture is none, though the calculation has something else to say (a third loan, older than
    the pack)."""
    facts, _pack, _book = case("pack-two-loans-indemnity")
    w = world("pack-two-loans-indemnity")
    old = f.Item("OLD", "loan_principal", issue_date=date(2015, 1, 1))
    owed = f.Delta("OLD", PRINCIPAL, facts.servicing_start, 100_000)
    learn(w, items=(*facts.items, old), deltas=(*facts.deltas, owed))
    closes = tuple(date(2025, m, 1) for m in (9, 10, 11, 12))
    w.night(date(2025, 12, 1), closes=closes)
    first, second = (i.id for i in facts.items)

    def on(item: str) -> int:
        return sum(a for r in w.rows if r.kind != "opening" for i, _c, a in r.lines if i == item)

    kept = on(second)
    assert on(first) > 0 and kept > 0
    learn(w, f.Event("F", "interest_forfeiture", date(2025, 12, 5), item_id=first))
    w.night(date(2025, 12, 10), closes=closes)
    assert (on(first), on(second)) == (0, kept)
    said = {(s.state, s.reason) for s in w.replayed(date(2025, 12, 10)).statuses}
    assert said == {("hors_calcul", "interest_forfeiture"), ("hors_calcul", "outside_coverage")}


@pytest.mark.parametrize("kind", ["payment", "direct_payment"])
def test_row_7_a_correction_never_goes_below_what_a_payment_took(kind: str) -> None:
    """Row 2, its payment by the bank or made to the client, then an opening of 20/05 learnt on
    15/08: 266,81 booked, 124,04 lawful, 155,05 taken. 111,76 reversed, 31,01 wait; the entry of
    01/06 stays whole, the line the payment took."""
    w = world()
    nights(w, "16/04", "01/05", "01/06")
    w.pay("P1", d("15/06"), 500_000, kind=kind)
    nights(w, "16/06", "01/07", "01/08")
    assert sum(w.series(PENALTY).values()) == 26_681
    learn(w, opening("20/05"))
    decision = nights(w, "15/08")
    assert changes(decision) == (
        {"2026-06-15 accrual": 3_617, "2026-07-01 accrual": 2_492, "2026-08-01 accrual": 5_067},
        {},
    )
    waits = po.Reason(po.REVIEW, po.ALREADY_PAID, 3_101, "F-2026-118", PENALTY)
    assert waits in decision.reasons
    assert w.balance(PENALTY) == 0
    # the bank takes the payment back: the same amount is owed again, no correction will end it
    w.back("P1", d("20/08"))
    decision = nights(w, "21/08")
    assert decision.plan is None
    assert reasons(decision) == {po.PAYMENT_RETURNED: 3_101}


def test_row_7_a_waiver_from_origin_keeps_what_was_paid() -> None:
    w = paid_in_june()
    waiver = f.ClaimPolicy(
        d("15/04"),
        frozenset({FLAT}),
        pre_cutoff="from_legal_start",
        waiver_scope="from_origin",
        version=2,
    )
    learn(w, claim_policies=(*w.facts.claim_policies, waiver))
    decision = nights(w, "15/08")
    gone, back = changes(decision)
    assert (sum(gone.values()), back) == (11_176, {})
    assert reasons(decision)[po.ALREADY_PAID] == 15_505


def test_row_7_what_waits_is_set_off_as_interest_runs() -> None:
    """Row 2, then 500,00 € on 05/08, which take the 111,76 left booked: the payments hold the whole
    266,81. Then a late payment of 3 000,00 € dated 20/06. The calculation: 191,22, 7,79 to 20/06,
    10,04 and 33,53 on 4 239,01 to 05/08, 242,58; 24,23 wait. 27 days on 3 782,58: 265,66 on 01/09,
    1,15 wait. 291,31 on 01/10: nothing waits, and only what is above 266,81 is booked."""
    w = paid_in_june()
    w.pay("P2", d("05/08"), 50_000)
    [second] = [r for r in w.rows if r.id == "P2"]
    assert dict((c, -a) for _i, c, a in second.lines)[PENALTY] == 11_176
    w.pay("P3", d("20/06"), 300_000)
    decision = nights(w, "15/08")
    assert reasons(decision)[po.ALREADY_PAID] == 2_423
    assert sum(w.series(PENALTY).values()) == 26_681
    decision = nights(w, "01/09")
    assert decision.plan is None and reasons(decision)[po.ALREADY_PAID] == 115
    decision = nights(w, "01/10")
    assert po.ALREADY_PAID not in reasons(decision)
    assert changes(decision) == ({}, {"2026-10-01 accrual": 29_131 - 26_681})


def test_a_correction_below_what_was_paid_is_seen_though_another_figure_rises_more() -> None:
    """Of another invoice: the penalties of the second, 3,75 for 29 days of 600,00 €, paid on 01/07,
    a judge's delay learnt over all of them but the first, 0,13, and 10 000,00 € more owed on the
    first invoice. Of the same loan: its contract interest, 78,50, paid on 01/03, then waived from
    origin, and 10 000,00 € more of late capital. What was paid stays, and waits."""
    w = _two_invoices()
    nights(w, "16/04", "01/06", "01/07")
    paid = [a for r in w.rows if r.kind == "accrual" for i, _c, a in r.lines if i == "F-2"]
    assert paid == [375]
    w._add(Row("P", "payment", d("01/07"), (("F-2", PENALTY, -375),)))
    learn(w, _delay("03/06", "31/07", "F-2"))  # after its €40, which stay
    w.correct(d("15/04"), ("F-2026-118", PRINCIPAL, 1_000_000))
    decision = nights(w, "02/07")
    assert po.Reason(po.REVIEW, po.ALREADY_PAID, 375 - 13, "F-2", PENALTY) in decision.reasons
    w = world(LOAN)
    item, [first] = w.facts.items[0].id, w.facts.claim_policies
    first = replace(first, claimed=first.claimed - {INDEMNITY})
    learn(w, claim_policies=(first,))
    w.night(d("01/03"), closes=(d("01/03"),))
    assert [(day, x[CONTRACT]) for day, _kind, x in w.booked()] == [("2026-03-01", 7_850)]
    w._add(Row("P", "payment", d("01/03"), ((item, CONTRACT, -7_850),)))
    less = first.claimed - {CONTRACT}
    waiver = replace(first, claimed=less, waiver_scope="from_origin", version=2)
    learn(w, claim_policies=(first, waiver))
    late = w.balance(LATE)
    w.correct(d("10/12/25"), (item, PRINCIPAL, 1_000_000))
    decision = w.night(d("02/03"), closes=(d("01/03"),))
    assert w.balance(LATE) > late + 7_850 and w.balance(CONTRACT) == 0
    assert po.Reason(po.REVIEW, po.ALREADY_PAID, 7_850, item, CONTRACT) in decision.reasons


def _paid_in_august(paid: int = 20_000) -> World:
    """Row 1 booked to 05/08, 327,50, when a payment took 200,00 of it."""
    w = world()
    nights(w, "16/04", "01/05", "01/06", "01/07", "01/08")
    w._add(Row("P1", "payment", d("05/08"), (("F-2026-118", PENALTY, -paid),)))
    nights(w, "06/08")
    return w


def test_a_judgment_recorded_then_voided_gives_the_first_books_back() -> None:
    """A judgment of 20/06, recorded by mistake, moves June's interest to its own day; voided, the
    interest is at the closes again: it covers the 200,00 every day from 05/08 on."""
    w = _paid_in_august()
    first = w.series(PENALTY)
    learn(w, f.Event("J", "judgment", d("20/06")))
    nights(w, "15/08")
    assert w.series(PENALTY)["2026-06-20"] == 20_414 - 15_505
    learn(w, f.Event("VJ", "judgment", d("20/06"), voids="J"))
    assert nights(w, "16/08").reasons == ()
    assert w.series(PENALTY) == first


def test_the_days_of_a_stop_that_no_payment_needs_go() -> None:
    """A judge's delay from 20/05 to 31/05 is learnt on 15/08. The lawful interest of 05/08, 124,04
    to 19/05, June's 77,52, 84,08 and 10,85, 296,49, covers the 200,00 paid that day, and would
    cover 296,49: the twelve days go from the entry of 01/06, where they were booked, and June stays
    whole. One cent more, and the payment took a cent more than was lawful: that cent stays, on the
    oldest entry that holds more than is lawful, and waits; the rest of the twelve days goes."""
    for paid in (20_000, 29_649):
        w = _paid_in_august(paid)
        before = w.series(PENALTY)
        learn(w, _delay("20/05", "31/05"))
        decision = nights(w, "15/08")
        assert w.series(PENALTY) == {**before, "2026-06-01": 12_404 - 7_494}
        assert sum(before.values()) - sum(w.series(PENALTY).values()) == 3_101
        assert po.ALREADY_PAID not in reasons(decision)
        assert nights(w, "16/08").plan is None
    w = _paid_in_august(29_650)
    learn(w, _delay("20/05", "31/05"))
    decision = nights(w, "15/08")
    assert w.series(PENALTY) == {**before, "2026-06-01": 12_404 - 7_494 + 1}
    assert reasons(decision)[po.ALREADY_PAID] == 1
    assert nights(w, "16/08").plan is None


def test_only_the_payment_that_took_too_much_keeps_what_it_took() -> None:
    """50,00 paid on 05/05 and 150,00 on 05/08; two delays learnt since, from 21/04 to 10/05 and
    from 20/05 to 31/05. The 19 days to 20/04 are worth 49,10, 0,90 less than was paid on 05/05: the
    50,00 stay, from the entries they were booked in. The 9 days from 11/05 (23,26), June, July and
    August make 244,81 on 05/08, more than the 200,00 paid by then: that payment keeps no day of
    the second delay. Nothing waits."""
    per_day = Fraction(1_200_000 * 786, 10_000 * 365)
    assert (round(per_day * 19), round(per_day * 9)) == (4_910, 2_326)
    w = world()
    nights(w, "16/04", "01/05")
    w._add(Row("P0", "payment", d("05/05"), (("F-2026-118", PENALTY, -5_000),)))
    nights(w, "06/05", "01/06", "01/07", "01/08")
    w._add(Row("P1", "payment", d("05/08"), (("F-2026-118", PENALTY, -15_000),)))
    nights(w, "06/08")
    learn(w, _delay("21/04", "10/05"), _delay("20/05", "31/05"))
    decision = nights(w, "15/08")
    assert w.series(PENALTY) == {
        "2026-04-15": 3_359,
        "2026-05-01": 5_000 - 3_359,
        "2026-06-01": 4_910 + 2_326 - 5_000,
        "2026-07-01": 7_752,
        "2026-08-01": 8_408,
        "2026-08-05": 1_085,
    }
    assert po.ALREADY_PAID not in reasons(decision)
    assert nights(w, "16/08").plan is None


def test_a_payment_is_said_returned_only_when_one_was() -> None:
    """Row 2, ops take 50,00 € off the penalties on 20/06, then undo it on 25/06, and an opening of
    20/05: the payment and the gesture held 205,05 of them together, 124,04 are lawful, 81,01 wait.
    No payment came back: nothing says so. It then comes back: what the gesture alone held, nothing
    above 124,04, is no part of what waits; all of it was the payment's."""
    w = world()
    nights(w, "16/04", "01/05", "01/06")
    w.pay("P1", d("15/06"), 500_000)
    nights(w, "16/06", "01/07", "01/08")
    w.correct(d("20/06"), ("F-2026-118", PENALTY, -5_000))
    w.correct(d("25/06"), ("F-2026-118", PENALTY, 5_000))
    learn(w, opening("20/05"))
    decision = nights(w, "15/08")
    assert sum(w.series(PENALTY).values()) == 15_505 + 5_000
    assert reasons(decision) == {po.ALREADY_PAID: 20_505 - 12_404, po.RESTATEMENT: 0}
    w.back("P1", d("20/08"))
    assert reasons(nights(w, "21/08")) == {po.PAYMENT_RETURNED: 20_505 - 12_404}


def test_what_ops_took_off_is_not_said_returned() -> None:
    """Row 2 with a gesture of 50,00 € of ops on 20/06, the payment taken back by the bank, the
    penalties waived from the origin: 205,05 are kept. The 155,05 are owed again, as the payment
    was returned; the 50,00 are not, they stay taken off."""
    w = paid_in_june()
    w.correct(d("20/06"), ("F-2026-118", PENALTY, -5_000))
    w.back("P1", d("05/08"))
    first = w.facts.claim_policies[0]
    waiver = replace(first, claimed=frozenset({FLAT}), waiver_scope="from_origin", version=2)
    learn(w, claim_policies=(first, waiver))
    decision = nights(w, "15/08")
    assert sum(w.series(PENALTY).values()) == 20_505
    assert reasons(decision) == {po.ALREADY_PAID: 5_000, po.PAYMENT_RETURNED: 15_505}
    # 10,00 of the €40 taken off before any payment, the rest paid on 01/06 and returned, the claim
    # disputed since: without that payment, the 10,00 would keep the charge whole from 01/06 on
    w = world()
    nights(w, "16/04", "01/05")
    w.correct(d("20/04"), ("F-2026-118", FLAT, -1_000))
    w.pay("P1", d("01/06"), 7_494 + 3_000)
    w.back("P1", d("10/06"))
    learn(w, holds=(f.Hold("H", "dispute", d("11/06")),))
    decision = nights(w, "12/06")
    assert w.series(FLAT) == {"2026-04-15": 4_000}
    assert po.Reason(po.REVIEW, po.ALREADY_PAID, 4_000, "F-2026-118", FLAT) in decision.reasons


def test_a_payment_of_one_cent_returned_since_still_opens_the_period() -> None:
    """0,01 paid on 01/06 and returned on 05/06, then 50,00 of the penalties taken off by ops on
    20/06. An opening of 01/04 is learnt: nothing is due, and the 50,00 ops took off stay booked:
    « already paid », since no returned payment explains them."""
    w = world()
    item = w.facts.items[0].id
    nights(w, "16/04", "01/05", "01/06")
    w._add(Row("P", "payment", d("01/06"), ((item, PENALTY, -1),)))
    w.back("P", d("05/06"))
    w.correct(d("20/06"), (item, PENALTY, -5_000))
    learn(w, opening("01/04"))
    decision = nights(w, "02/07")
    assert sum(w.series(PENALTY).values()) == 5_000
    assert reasons(decision) == {po.ALREADY_PAID: 5_000}
    # the gesture undone on 22/06, a cent paid on 25/06: the 50,00 were off in between, whichever of
    # the two payments is read first
    w = world()
    nights(w, "16/04", "01/05", "01/06")
    w._add(Row("P", "payment", d("01/06"), ((item, PENALTY, -1),)))
    w.back("P", d("05/06"))
    w.correct(d("20/06"), (item, PENALTY, -5_000))
    w.correct(d("22/06"), (item, PENALTY, 5_000))
    w._add(Row("Q", "payment", d("25/06"), ((item, PENALTY, -1),)))
    learn(w, opening("01/04"))
    for ledger in (w.ledger(), _the_other_way_round(w)):
        said = reasons(w.decide(d("02/07"), **STATE, ledger=ledger))
        assert said == {po.ALREADY_PAID: 5_000, po.RESTATEMENT: 0}


@pytest.mark.parametrize("kind", ["", "direct_payment"])
def test_row_8_no_calculation_at_all(kind: str) -> None:
    """Row 1 booked to 01/08, 316,65, then the file blocked as a whole, then an opening of 10/06:
    138,35 reversed, 178,30 stay. The €40 of before the opening stays. A direct payment of 01/08
    that took 250,00 of them: only 66,65 can go, 71,70 wait."""
    w = world()
    nights(w, "16/04", "01/05", "01/06", "01/07", "01/08")
    assert sum(w.series(PENALTY).values()) == 31_665
    if kind:
        w.pay("DP", d("01/08"), 25_000, kind=kind)
    assert nights(w, "02/08", blocked=True).plan is None
    learn(w, opening("10/06"))
    decision = nights(w, "15/08", blocked=True)
    gone, back = changes(decision)
    if kind:
        # what was paid: 232,57 to 01/07, then 17,43 of the 84,08 of 01/08
        assert (gone, back) == ({"2026-08-01 accrual": 8_408}, {"2026-08-01 accrual": 1_743})
        assert reasons(decision) == {po.ALREADY_PAID: 25_000 - 17_830}
    else:
        assert gone == {"2026-07-01 accrual": 7_752, "2026-08-01 accrual": 8_408}
        assert back == {"2026-07-01 accrual": 2_325}
        assert sum(w.series(PENALTY).values()) == 17_830
        assert decision.reasons == ()
    assert w.series(FLAT) == {"2026-04-15": 4_000}
    assert decision.plan is not None and not decision.plan.calculated
    assert all(x.replaces for x in decision.plan.postings)
    assert decision.posted_through == d("01/08")  # no calculation brings the books any further
    assert nights(w, "16/08", blocked=True).plan is None


def _paid_then_delayed(kind: str = "direct_payment") -> World:
    """Row 1 booked to 01/08, a payment of 01/06 having taken the 155,05 booked that day; then a
    judge's delay from 20/04 to 10/06 is learnt."""
    w = world()
    nights(w, "16/04", "01/05", "01/06")
    w.pay("P1", d("01/06"), 15_505, kind=kind)
    nights(w, "01/07", "01/08")
    learn(w, _delay("20/04", "10/06"))
    return w


@pytest.mark.parametrize("kind", ["payment", "direct_payment"])
def test_row_8_the_figure_to_book_is_not_read_from_what_payments_kept(kind: str) -> None:
    """No calculation. 18 days to 19/04 are 46,51, the 20 from 11/06 to 30/06 are 232,57 - 180,89 =
    51,68, July 84,08: 182,27 are lawful, above the 155,05 paid; nothing waits, and nothing moves
    the next nights: the payment keeps days of the delay booked, in the place of June's. A second
    delay, from 15/06 to 20/06, takes 206,73 - 191,22 = 15,51 more, of days that no entry holds any
    longer. An opening of 20/04 then leaves 46,51: 108,54 wait."""
    w = _paid_then_delayed(kind)
    for day in ("15/08", "16/08", "17/08"):
        decision = nights(w, day, blocked=True)
        assert (decision.plan is None) == (day != "15/08"), day
        assert sum(w.series(PENALTY).values()) == 4_651 + 5_168 + 8_408 == 18_227
        assert decision.reasons == ()
    learn(w, _delay("15/06", "20/06"))
    for day in ("18/08", "19/08"):
        assert nights(w, day, blocked=True).reasons == ()
        assert sum(w.series(PENALTY).values()) == 18_227 - 1_551
    learn(w, opening("20/04"))
    for day in ("20/08", "21/08"):
        assert reasons(nights(w, day, blocked=True)) == {po.ALREADY_PAID: 15_505 - 4_651}
        assert sum(w.series(PENALTY).values()) == 15_505
    # an opening voided gives nothing back without a calculation
    learn(w, f.Event("V", "collective_proceeding_opened", d("20/04"), voids="OPEN-20/04"))
    decision = nights(w, "22/08", blocked=True)
    assert decision.plan is None and reasons(decision) == {po.ALREADY_PAID: 15_505 - 4_651}


def test_row_8_a_file_computed_then_blocked_keeps_its_books_and_its_reasons() -> None:
    """The same delay learnt while the file is computed: the payment takes 46,51 of interest, the
    40,00 and 68,54 of principal; 20 days of June and July on 11 931,46 make 51,39 and 83,60: 181,50
    are booked. Blocked as a whole since: the same books, night after night. Computed again: the
    same."""
    w = _paid_then_delayed("payment")
    decision = nights(w, "15/08")
    assert sum(w.series(PENALTY).values()) == 4_651 + 5_139 + 8_360 == 18_150
    assert reasons(decision) == {po.RESTATEMENT: 0}
    for day in ("16/08", "17/08"):
        assert nights(w, day, blocked=True) == po.Decision(None, (), d("01/08"), w.targets)
    assert [t.key for t in w.targets] == [("F-2026-118", PENALTY)]
    assert nights(w, "18/08").plan is None
    # what waits is said as long as it waits: a claim waived from the origin
    w = paid_in_june()
    first = w.facts.claim_policies[0]
    learn(w, claim_policies=(first, replace(first, claimed=frozenset({FLAT}), version=2)))
    waiver = replace(w.facts.claim_policies[1], waiver_scope="from_origin")
    w.facts = replace(w.facts, claim_policies=(first, waiver))
    assert reasons(nights(w, "15/08"))[po.ALREADY_PAID] == 15_505
    assert w.targets == (po.Target("F-2026-118", PENALTY, ()),)
    for day in ("16/08", "17/08"):
        decision = nights(w, day, blocked=True)
        assert decision.plan is None and reasons(decision) == {po.ALREADY_PAID: 15_505}


def test_a_point_blocked_between_does_not_lose_what_was_to_book() -> None:
    """Golden `pack-two-loans-indemnity`, the second loan on its schedule: a direct payment took the
    119,61 of October on the first loan; a judge's delay from 10/10 to 10/11/2025 is learnt after
    December: 9 days are 34,73, 51 from 11/11 to 31/12 196,78, 231,51 in all, as booked. Then the
    second loan's acceleration cannot be read: a point blocked, nothing lower on the first loan. Its
    lawful days stay known: blocked as a whole, the file does not lose them a second time."""
    per_day = Fraction(1_956_047 * 72, 1000 * 365)
    assert (round(per_day * 9), round(per_day * 51)) == (3_473, 19_678)
    w = _two_loans()
    w.night(date(2025, 11, 1), **LOANS_CLOSES)
    w.pay("P1", date(2025, 11, 1), 6_846 + 11_961, kind="direct_payment")
    w.night(d("01/01"), **LOANS_CLOSES)
    learn(w, _delay("10/10/25", "10/11/25"))
    w.night(d("02/01"), **LOANS_CLOSES)
    booked, [target] = w.series(LATE), w.targets
    assert booked == {"2025-11-01": 11_961, "2026-01-01": 23_151 - 11_961}
    learn(w, UNREADABLE)
    for day, blocked in (("03/01", False), ("04/01", False), ("05/01", True), ("06/01", True)):
        decision = w.night(d(day), **LOANS_CLOSES, blocked=blocked)
        assert (decision.plan is None) == (day != "03/01")  # the second loan's 2,50 go, once
        assert w.series(LATE) == booked
        assert (w.targets, decision.reasons) == ((target,), ())
    # nor for a file set aside meanwhile
    aside: list[dict[str, Any]] = [{"active": False}, {"closed": True}]
    for state in aside:
        assert w.decide(d("07/01"), **state).targets == (target,)


def test_a_point_blocked_that_lowers_the_figure_forgets_the_old_one() -> None:
    """50,00 of October's 119,61 paid, the same delay learnt after December: 34,73 to 01/11, less
    than was paid, are to book. The delay is then found to run from 02/11 to 31/12: 32 days, 123,47,
    lower than the 231,51 booked, and above the 50,00 at every date: that is what is booked."""
    w = _two_loans()
    w.night(date(2025, 11, 1), **LOANS_CLOSES)
    w.pay("P1", date(2025, 11, 1), 6_846 + 5_000, kind="direct_payment")
    w.night(d("01/01"), **LOANS_CLOSES)
    wrong = _delay("10/10/25", "10/11/25")
    learn(w, wrong)
    w.night(d("02/01"), **LOANS_CLOSES)
    assert [t.key[1] for t in w.targets] == [LATE]
    void = f.Event("V", wrong.kind, wrong.date, voids=wrong.id)
    learn(w, void, _delay("02/11/25", "31/12/25"), UNREADABLE)
    w.night(d("03/01"), **LOANS_CLOSES)
    assert sum(w.series(LATE).values()) == 12_347 and w.targets == ()


def test_row_8_books_nothing_that_was_not() -> None:
    """What the last calculation would have booked and the ledger could not hold: without a
    calculation it is still said, never booked, though the ledger could hold it now."""
    w = _capitalised("01/08", "31/10")
    item = w.facts.items[0].id
    [cap] = [b.entry for b in w.live() if b.entry.kind == "capitalisation"]
    learn(w, _delay("01/09", "30/09"))
    w.night(d("05/11"), **CAP_CLOSES, blocked=True)
    assert w.balance(CAP) == 0
    lines = (pl.EntryLine(item, CAP, 100_000), pl.EntryLine(item, LATE, -100_000))
    w.targets = (*w.targets, po.Target(item, CAP, (replace(cap, lines=lines),)))
    [indemnity] = [b.entry for b in w.live() if b.entry.kind == "charge"]
    higher = replace(indemnity, lines=(replace(indemnity.lines[0], amount_minor=157_555),))
    w.targets = (*w.targets, po.Target(item, CLAUSE, (higher,)))
    for day in ("06/11", "07/11"):
        decision = w.night(d(day), **CAP_CLOSES, blocked=True)
        assert decision.plan is None
        assert decision.reasons == (
            po.Reason(po.REVIEW, po.CHARGE_TO_COMPLETE, 157_555 - 98_145, item, CLAUSE),
            po.Reason(po.REVIEW, po.ALREADY_PAID, 0, item, CAP),
        )


def test_row_8_a_charge_goes_to_the_date_it_was_to_book_at() -> None:
    """The last calculation dated the €40 of 20/04, a payment kept them on 15/04; nothing holds them
    there any more. Without a calculation they move: the same amount, nothing new."""
    w = world()
    nights(w, "16/04", "01/05")
    [flat] = [b.entry for b in w.live() if b.entry.kind == "charge"]
    w.targets = (po.Target("F-2026-118", FLAT, (replace(flat, date=d("20/04")),)),)
    decision = nights(w, "02/05", blocked=True)
    assert changes(decision) == ({"2026-04-15 charge": 4_000}, {"2026-04-20 charge": 4_000})
    assert decision.targets == () and nights(w, "03/05", blocked=True).plan is None


def test_row_8_every_entry_names_the_one_it_replaces() -> None:
    """Without a calculation an entry takes the version and the hash of the one it replaces: here
    July's, which nothing dated 01/08 came from, those of the entry of 01/06 it takes days of."""
    w = _paid_then_delayed()
    nights(w, "15/08", blocked=True)
    [june] = [b.entry for b in w.live() if b.entry.date == d("01/06")]
    # the payment never came: nothing holds the days of the delay any more
    w.rows = [r for r in w.rows if r.id != "P1"]
    decision = nights(w, "16/08", blocked=True)
    assert decision.plan is not None
    assert w.series(PENALTY) == {
        "2026-04-15": 3_359,
        "2026-05-01": 4_651 - 3_359,
        "2026-07-01": 5_168,
        "2026-08-01": 8_408,
    }
    names = {x.entry.date: x.replaces for x in decision.plan.postings}
    assert names[d("01/07")] == june.id and all(names.values())
    # of the same kind: not a charge reversed in between
    [flat] = [b for b in w.live() if b.entry.kind == "charge"]
    between = replace(flat, entry=replace(flat.entry, id="C", date=d("15/06")))
    accruals = [b for b in w.live() if b.entry.kind == "accrual"]
    earlier = [b for b in accruals if b.entry.date in (d("15/04"), d("01/05"))]
    [july] = [b.entry for b in w.live() if b.entry.date == d("01/07")]
    plan = po.compare([july], [*earlier, between], calculated=False)
    assert plan is not None and len(plan.reversals) == 3
    [last] = [b.entry.id for b in earlier if b.entry.date == d("01/05")]
    assert [x.replaces for x in plan.postings] == [last]
    # with a calculation, an entry has its own
    plan = po.compare([july], [*earlier, between], calculated=True)
    assert plan is not None and [x.replaces for x in plan.postings] == [""]


def test_row_8_a_hold_without_its_legal_date_takes_no_new_entry() -> None:
    """The ledger refuses any new entry (LG010): the entry of 01/08, wholly inside the stop, goes;
    that of 01/07, which would be booked again for its first 9 days, waits for the date."""
    w = world()
    nights(w, "16/04", "01/05", "01/06", "01/07", "01/08")
    learn(w, opening("10/06"))
    decision = nights(w, "15/08", blocked=True, legal_date_missing=True)
    assert changes(decision) == ({"2026-08-01 accrual": 8_408}, {})
    assert nights(w, "16/08", blocked=True, legal_date_missing=True).plan is None
    decision = nights(w, "17/08", blocked=True)
    assert changes(decision) == ({"2026-07-01 accrual": 7_752}, {"2026-07-01 accrual": 2_325})


def test_row_8_what_a_hold_without_its_legal_date_makes_wait_is_not_lost() -> None:
    """A payment took 155,05 and a delay is learnt, 182,27 lawful, while a hold has no legal date:
    June's entry goes, July's 84,08 wait to be booked again for 27,22, and so they are. The payment
    is then found taken back on its own day, and holds nothing: the lawful days that wait once more
    for the date are booked when it is known. An opening of 10/06 of a file nobody paid, voided
    before the date is known: June's entry, that waited, has no day to lose any more."""
    w = _paid_then_delayed()
    nights(w, "15/08", blocked=True, legal_date_missing=True)
    assert w.series(PENALTY)["2026-08-01"] == 8_408 and "2026-07-01" not in w.series(PENALTY)
    nights(w, "16/08", blocked=True)
    assert sum(w.series(PENALTY).values()) == 18_227
    w.back("P1", d("01/06"))
    assert nights(w, "17/08", blocked=True, legal_date_missing=True).plan is None
    nights(w, "18/08", blocked=True)
    assert w.series(PENALTY) == {
        "2026-04-15": 3_359,
        "2026-05-01": 4_651 - 3_359,
        "2026-07-01": 5_168,
        "2026-08-01": 8_408,
    }
    assert w.targets == ()
    w = world()
    nights(w, "16/04", "01/05", "01/06", "01/07", "01/08")
    learn(w, opening("10/06"))
    nights(w, "15/08", blocked=True, legal_date_missing=True)
    learn(w, f.Event("V", "collective_proceeding_opened", d("10/06"), voids="OPEN-10/06"))
    assert nights(w, "16/08", blocked=True).plan is None
    assert w.series(PENALTY)["2026-07-01"] == 7_752


def test_a_hold_without_its_legal_date_brings_the_books_no_further() -> None:
    """The same with a calculation given: nothing is booked, so no later date is reached."""
    w = world()
    decision = nights(w, "02/08", legal_date_missing=True)
    assert decision == po.Decision(None)
    nights(w, "01/05")
    decision = nights(w, "02/08", legal_date_missing=True)
    assert decision == po.Decision(None, posted_through=d("01/05"))
    learn(w, opening("20/04"))
    decision = nights(w, "03/08", legal_date_missing=True)
    assert decision.plan is None  # the entry of 01/05 waits for the date: 5 days of it are lawful
    assert w.series(PENALTY) == {"2026-04-15": 3_359, "2026-05-01": 4_135}


def _delay_paid_on(w: World) -> str:
    """155,05 of 01/06 paid on 01/06, a delay to 31/05 learnt: on 01/08 the books hold the 155,05,
    and 4,47 more."""
    item = w.facts.items[0].id
    nights(w, "16/04", "01/05", "01/06")
    w._add(Row("P", "payment", d("01/06"), ((item, PENALTY, -15_505),)))
    learn(w, _delay("02/04", "31/05"))
    nights(w, "02/06", "01/07", "01/08")
    assert sum(w.series(PENALTY).values()) == 15_952
    return item


def test_a_hold_without_its_legal_date_leaves_no_receivable_below_what_is_to_book() -> None:
    """The payment of 155,05 is then désimputé, 150,00 are paid on 01/08, and a hold without its
    legal date is recorded. The entries of 15/04 and 01/05, 33,59 and 41,35, are wholly inside the
    delay, and what is to book in their place on 01/07 and 01/08 waits for the date: without them
    84,58 would be left for the 150,00 paid. They wait too. The date known: 77,52 and 84,08."""
    w = world()
    item = _delay_paid_on(w)
    w.back("P", d("01/06"))
    w._add(Row("Q", "payment", d("01/08"), ((item, PENALTY, -15_000),)))
    for day in ("02/08", "03/08"):
        assert nights(w, day, legal_date_missing=True).plan is None
    assert w.balance(PENALTY) == 952
    nights(w, "04/08")
    assert w.series(PENALTY) == {"2026-07-01": 7_752, "2026-08-01": 8_408}


def test_a_hold_without_its_legal_date_the_entries_that_can_go_go_the_latest_first() -> None:
    """Nobody paid anything: a delay of July alone, learnt with the hold. The entry of 01/08 goes;
    the others hold what is to book. With the delay from 20/04 to 31/07: 01/05 has five lawful days,
    so it waits; 01/06, 01/07 and 01/08 go, in that order from the last."""
    for days_, gone in (
        (("01/07", "31/07"), ["2026-08-01"]),
        (("20/04", "31/07"), ["2026-08-01", "2026-07-01", "2026-06-01"]),
    ):
        w = world()
        nights(w, "16/04", "01/05", "01/06", "01/07", "01/08")
        learn(w, _delay(*days_))
        decision = nights(w, "02/08", legal_date_missing=True)
        assert decision.plan is not None and decision.plan.postings == ()
        assert [b.entry.date.isoformat() for b in decision.plan.reversals] == gone
        assert nights(w, "03/08", legal_date_missing=True).plan is None


def test_a_hold_without_its_legal_date_one_that_goes_lets_another_go() -> None:
    """The first year capitalised on 01/10/2026, the books brought to 01/11, then an opening of
    15/10/2025 learnt with the hold. October 2026's interest, wholly inside it, cannot go while the
    capitalisation holds the lawful days of October 2025; the capitalisation goes, and it follows.
    The entry of 01/11/2025 has 14 lawful days and waits; the 68,46 of contract interest, due before
    the opening, stay."""
    w = world("example-2.d1")
    closes = {"closes": (d("01/10/25"), *CAP_CLOSES["closes"])}
    for day in ("02/11/25", "01/08", "02/11"):
        w.night(d(day), **closes)
    october = w.series(LATE)["2025-11-01"]
    assert list(w.series(CAP)) == ["2026-10-01"] and "2026-11-01" in w.series(LATE)
    learn(w, opening("15/10/25", "liquidation"))
    decision = w.night(d("05/11"), **closes, legal_date_missing=True)
    assert decision.plan is not None and decision.plan.postings == ()
    gone = [(b.entry.date, b.entry.kind) for b in decision.plan.reversals]
    assert gone[:2] == [(d("01/11"), "accrual"), (d("01/10"), "capitalisation")]
    assert gone == sorted(gone, reverse=True)
    assert w.series(CAP) == {} and w.series(CONTRACT) == {"2025-10-01": 6_846}
    assert w.series(LATE) == {"2025-11-01": october}
    assert w.night(d("06/11"), **closes, legal_date_missing=True).plan is None


def test_a_hold_without_its_legal_date_what_went_is_taken_off_once() -> None:
    """Two loans, the first one's year capitalised on 01/10/2026 and its interest suspended by a
    judge from 10/10: the entry of 10/10 holds nine days of both, 37,35 and 1,78, that of 31/10
    twenty-one days of the second alone, 4,14. An opening of 15/11/2025 is learnt with the hold.
    That of 31/10 goes at once, that of 10/10 only after the capitalisation: the 4,14 already gone
    are not looked at again, or they would seem to leave too little of the second loan's for it."""
    w = world("pack-two-loans-indemnity")
    first, second = [i.id for i in w.facts.items]
    learn(w, _delay("10/10", "31/12", first))
    for n, day in enumerate(("10/10", "31/10")):  # to the client, on the principal: posting dates
        w._add(Row(f"P{n}", "direct_payment", d(day), ((second, PRINCIPAL, -100),)))
    w.night(d("31/10"), **LONG_CLOSES)
    last = {b.entry.date: b.entry.lines for b in w.live() if b.entry.date > d("01/10")}
    assert last == {
        d("10/10"): (pl.EntryLine(first, LATE, 3_735), pl.EntryLine(second, LATE, 178)),
        d("31/10"): (pl.EntryLine(second, LATE, 414),),
    }
    learn(w, opening("15/11/25", "liquidation"))
    decision = w.night(d("02/11"), **LONG_CLOSES, legal_date_missing=True)
    assert decision.plan is not None and decision.plan.postings == ()
    gone = [(b.entry.date, b.entry.kind) for b in decision.plan.reversals]
    assert gone[:3] == [
        (d("31/10"), "accrual"),
        (d("10/10"), "accrual"),
        (d("01/10"), "capitalisation"),
    ]
    # the entry of 01/12/2025 has fourteen lawful days: it waits
    assert max(b.entry.date for b in w.live()) == d("01/12/25")


def test_an_entry_goes_only_if_the_others_hold_what_is_to_book_every_day() -> None:
    """50 of 01/11, beside 100 of 01/10. What is to book is looked at on its own days and on those
    the books change: not on 01/10 alone when a capitalisation of 15/10 moved 60, nor on 01/11 when
    120 are to book from 01/12."""
    key = ("L", LATE)
    lines = (pl.EntryLine(*key, 50),)
    e = pl.Entry("accrual", d("01/11"), "accrual", lines)
    booked = [(d("01/10"), 100), (d("01/11"), 50)]

    def goes(there: list[tuple[date, int]], *due: tuple[date, int]) -> bool:
        return po._spared(e, {key: there}, {key: due} if due else {})

    assert goes(booked)
    assert goes(booked, (d("01/10"), 100))
    assert not goes(booked, (d("01/10"), 100), (d("01/11"), 1))
    assert not goes(booked, (d("01/10"), 100), (d("01/12"), 20))
    assert not goes([*booked, (d("15/10"), -60)], (d("01/10"), 100))
    assert goes([*booked, (d("15/10"), -60)], (d("01/10"), 100), (d("15/10"), -60))


def _moved_earlier() -> tuple[World, str]:
    """Golden example-2.d1, its acceleration first recorded on 25/10/2025: an indemnity of 984,72
    that day, paid on 05/11. It is then recorded again on 30/09, and the clause corrected to 4 %,
    785,16: the 984,72 stay for the payment, until it is désimputé."""
    w = world("example-2.d1")
    item = w.facts.items[0].id
    [due] = [e for e in w.facts.events if e.kind == "acceleration"]
    late = replace(due, id="LATE", date=d("25/10/25"))
    learn(w, f.Event("V1", due.kind, due.date, voids=due.id), late)
    w.night(d("01/11/25"), **CAP_CLOSES)
    assert w.series(CLAUSE) == {"2025-10-25": 98_472}
    w._add(Row("P", "payment", d("05/11/25"), ((item, CLAUSE, -98_472),)))
    four = {"percent": "4", "base": ["principal", "contractual_interest"]}
    terms = {**w.facts.contract_terms, "contractual_indemnity": four}
    void = f.Event("V2", due.kind, late.date, voids="LATE")
    learn(w, void, replace(due, id="AGAIN"), contract_terms=terms)
    w.night(d("06/11/25"), **CAP_CLOSES)
    w.back("P", d("05/11/25"))
    return w, item


def test_row_8_a_charge_that_moves_to_an_earlier_date_names_the_one_it_replaces() -> None:
    """The file is then blocked as a whole: the 785,16 of 30/09 take the place of the 984,72, dated
    later, and need its version and its hash."""
    w, _item = _moved_earlier()
    decision = w.night(d("07/11/25"), **CAP_CLOSES, blocked=True)
    assert w.series(CLAUSE) == {"2025-09-30": 78_516}
    assert decision.plan is not None
    [gone] = [b.entry.id for b in decision.plan.reversals if b.entry.kind == "charge"]
    assert [x.replaces for x in decision.plan.postings if x.entry.kind == "charge"] == [gone]


def test_row_8_a_charge_that_moves_waits_for_a_legal_date_with_the_one_it_replaces() -> None:
    """The same night with a hold without its legal date: the 785,16 cannot be booked, so the 984,72
    do not go, and nothing is short of the calculation's."""
    w, _item = _moved_earlier()
    for day in ("07/11/25", "08/11/25"):
        decision = w.night(d(day), **CAP_CLOSES, legal_date_missing=True)
        assert w.series(CLAUSE) == {"2025-10-25": 98_472}
        assert decision.reasons == ()
    w.night(d("09/11/25"), **CAP_CLOSES)
    assert w.series(CLAUSE) == {"2025-09-30": 78_516}


def test_an_entry_replaces_the_nearest_of_its_own() -> None:
    """Without a calculation: the one reversed at its date; else, of the same rule and item before
    any other of its kind, the last one before it, or the first one after."""

    def charge(name: str, day: str, rule: str = "clause") -> pl.Entry:
        lines = (pl.EntryLine("L", CLAUSE, 100),)
        return pl.Entry("charge", d(day), f"charge:{rule}:L", lines, id=name)

    def replaced(day: str, *live: pl.Entry) -> str:
        other = pl.accrual(d("10/05"), [_part()])
        gone = [po.Booked(x, x.id) for x in (*live, replace(other, id="ACC"))]
        plan = po.compare([charge("", day)], gone, calculated=False)
        assert plan is not None
        [x] = plan.postings
        return x.replaces

    a, b, c = charge("A", "01/03"), charge("B", "01/04"), charge("C", "01/06")
    e = charge("E", "01/07")
    assert replaced("01/05", a, b, c, e) == "B"
    assert replaced("01/02", c, e) == "C"
    assert replaced("01/04", a, replace(b, lines=(pl.EntryLine("L", CLAUSE, 90),)), c) == "B"
    legal = charge("X", "20/04", "legal")
    assert replaced("01/05", a, legal, e) == "A"
    assert replaced("01/05", legal, e) == "E"
    assert replaced("01/05", legal) == "X"
    assert replaced("01/05") == ""


def test_the_figures_to_book_are_kept_once_each_while_the_legal_date_is_missing() -> None:
    w = paid_in_june()
    learn(w, opening("20/05"))
    for day in ("15/08", "16/08", "17/08"):
        nights(w, day, legal_date_missing=True)
        assert [t.component for t in w.targets] == [PENALTY], day


def test_row_9_one_reading_per_run() -> None:
    """Golden `earlier-dates-claim-more-before-the-calculation-date`: read at its earlier dates on
    01/07, at its booking dates on 01/08. The dates are the ledger's either way."""
    [path] = [p for p in golden.case_paths() if p.stem.startswith("earlier-dates-claim-more-b")]
    read = golden.read_case(path)
    w = World(replace(read.facts, cash=()), [golden.pack_for(read)], golden.book_for(read))
    [q, p] = read.facts.cash
    nights(w, "01/05", "02/05")
    w.pay("Q", q.date, q.amount_minor)
    w.back("Q", d("10/06"))
    w.pay("P", p.date, p.amount_minor)

    def night(day: str) -> po.Decision:
        chosen = golden.replay_case(replace(read, as_of=d(day)))
        assert chosen.earlier == (day == "01/07")
        return nights(w, day, r=chosen.result)

    decision = night("01/07")
    assert list(w.series(PENALTY).items()) == [
        ("2026-05-20", 388),
        ("2026-06-01", 192),
        ("2026-06-10", 64),
        ("2026-06-15", 28),
        ("2026-07-01", 88),
    ]
    decision = night("01/08")
    assert changes(decision) == (
        {"2026-06-10 accrual": 64, "2026-06-15 accrual": 28, "2026-07-01 accrual": 88},
        {"2026-06-10 accrual": 144, "2026-06-15 accrual": 108},
    )
    assert sum(w.series(PENALTY).values()) == 832


def test_row_10_the_end_of_the_mandate_is_the_last_date() -> None:
    w = world()
    nights(w, "16/04", "01/05", "01/06")
    w.pay("P1", d("15/06"), 500_000)
    nights(w, "16/06", "01/07")
    decision = nights(w, "15/08", mandate_end=d("10/07"))
    assert changes(decision) == ({}, {"2026-07-10 accrual": 1_471})
    assert decision.posted_through == d("10/07")
    # learnt after a close: what was booked after it goes; a payment after it is no posting date
    late = paid_in_june()
    late.pay("P2", d("20/07"), 1_000)
    decision = nights(late, "15/08", mandate_end=d("10/07"))
    assert changes(decision) == ({"2026-08-01 accrual": 5_067}, {"2026-07-10 accrual": 1_471})
    # ended by our start: nothing at all, the days before it included
    assert world().decide(d("15/08"), **STATE, mandate_end=d("15/04")).plan is None


def test_row_10_an_end_of_mandate_to_come_is_no_posting_date_yet() -> None:
    """Known on 02/07 that the mandate ends on 31/12: nothing is dated after the day it is."""
    w = world()
    nights(w, "02/07", mandate_end=d("31/12"))
    assert list(w.series(PENALTY)) == ["2026-04-15", "2026-05-01", "2026-06-01", "2026-07-01"]
    assert w.posted_through == d("01/07")


def test_row_10_a_mandate_that_ended_by_our_start_takes_everything_back() -> None:
    """Learnt once something is booked: no day is a posting date any more, and it all goes."""
    w = world()
    nights(w, "16/04", "01/05")
    decision = nights(w, "02/05", mandate_end=d("15/04"))
    assert w.booked() == [] and decision.posted_through == d("01/05")


def test_from_the_end_of_the_mandate_no_charge_either() -> None:
    """The €40 of an invoice first late on the last day is not booked: no interest nor charge runs
    from that day; the day before, it is."""
    facts = b2b(due=d("09/07"), start=d("15/04"))
    pack = [edited_pack(B2B)]
    for end, booked in (("10/07", {}), ("11/07", {"2026-07-10": 4_000})):
        w = World(facts, pack, tables())
        nights(w, "15/08", mandate_end=d(end))
        assert w.series(FLAT) == booked, end


def test_row_11_an_ownership_boundary_books_nothing_new() -> None:
    w = world()
    nights(w, "16/04", "01/05", "01/06")
    decision = nights(w, "15/08", ownership_boundary=True)
    assert decision.plan is None
    assert decision.reasons == (po.Reason(po.BLOCKED, po.OWNERSHIP),)
    learn(w, opening("20/05"))
    decision = nights(w, "15/08", ownership_boundary=True)
    # 74,94 at 01/05, 124,04 at the opening
    assert changes(decision) == ({"2026-06-01 accrual": 8_011}, {"2026-06-01 accrual": 4_910})


def test_row_12_several_loans_one_accrual_per_date_charges_apart() -> None:
    """Golden `pack-two-loans-indemnity`: 115,76 of late interest on the first loan in November,
    5,92 on the second. Its acceleration voided: the entry goes whole and comes back with the first
    loan alone, its indemnity of 50,38 goes, the first one's 981,45 stays."""
    w = world("pack-two-loans-indemnity")
    closes = tuple(date(2025, m, 1) for m in (9, 10, 11, 12))
    first, second = (i.id for i in w.facts.items)
    w.night(date(2025, 12, 1), closes=closes)
    [december] = [b.entry for b in w.live() if b.entry.date == date(2025, 12, 1)]
    assert {(x.item_id): x.amount_minor for x in december.lines} == {first: 11_576, second: 592}
    before = {b.entry.ident for b in w.live()}
    learn(w, f.Event("V", "acceleration", date(2025, 10, 31), second, voids="DT-B"))
    decision = w.night(date(2025, 12, 5), closes=closes)
    assert changes(decision) == (
        {"2025-12-01 accrual": 12_168, "2025-10-31 charge": 5_038},
        {"2025-12-01 accrual": 11_576},
    )
    assert {b.entry.ident for b in w.live()} == before - {
        ("charge", date(2025, 10, 31), f"charge:indemnity:{second}")
    }
    assert w.series("contractual_indemnity") == {"2025-09-30": 98_145}


def test_row_13_a_payment_counted_the_day_of_a_netting_is_posted_at_the_ledger_s_dates() -> None:
    """Golden `netting-on-the-value-date`: the interest stops on 05/06, the day the payment is
    counted from and the netting dated; the ledger holds it at its own dates."""
    [path] = [p for p in golden.case_paths() if p.stem == "netting-on-the-value-date"]
    read = golden.read_case(path)
    w = World(replace(read.facts, cash=()), [golden.pack_for(read)], golden.book_for(read))
    nights(w, "16/04", "01/05", "01/06")
    w.pay("P1", d("15/06"), 500_000)
    w.set_off("N1", d("05/06"), read.facts.cash[1].lines)
    result = golden.replay_case(read).result
    nights(w, "31/07", r=result)
    assert w.series(PENALTY) == {
        "2026-04-15": 3_359,
        "2026-05-01": 4_135,
        "2026-06-01": 8_011,
        "2026-06-05": 16_538 - 15_505,
    }


def test_row_14_an_input_missing_after_the_posting() -> None:
    """The owner is no longer known as a professional: its legal rate is not known, the engine gives
    0 for the penalties, which are reversed; the €40 stays. Back again, they are booked at their old
    dates, under new keys."""
    w = world()
    nights(w, "16/04", "01/05", "01/06", "01/07")
    known = w.series(PENALTY)
    owners = w.facts.owners
    learn(w, owners=())
    decision = nights(w, "02/07")
    assert sum(changes(decision)[0].values()) == 23_257 and changes(decision)[1] == {}
    assert w.series(PENALTY) == {} and w.series(FLAT) == {"2026-04-15": 4_000}
    assert nights(w, "15/07").plan is None
    learn(w, owners=owners)
    nights(w, "16/07")
    assert w.series(PENALTY) == known
    assert len(set(w.keys)) == len(w.keys)


def _two_invoices() -> World:
    """12 000,00 € due on 01/04 and 600,00 € due on 01/06, « 3 fois le taux légal »."""
    facts, pack, book = case("example-3.d1")
    second = f.Item("F-2", "invoice", due_date=d("01/06"))
    return World(
        replace(
            facts,
            items=(*facts.items, second),
            deltas=(*facts.deltas, f.Delta("F-2", PRINCIPAL, facts.servicing_start, 60_000)),
        ),
        [pack],
        book,
    )


def _two_loans(margin: str = "3", *events: f.Event) -> World:
    """Golden `pack-two-loans-indemnity`, its second loan running on its schedule: 5,00 due on
    05/09, 2,50 on 05/10; the first accelerated on 30/09, 7,20 % on 19 560,47 from 01/10."""
    w = world("pack-two-loans-indemnity")
    keep = tuple(e for e in w.facts.events if e.id not in ("MED-B", "DT-B"))
    learn(w, contract_terms={**w.facts.contract_terms, "late_margin_pp": margin})
    w.facts = replace(w.facts, events=(*keep, *events))
    return w


LOANS_CLOSES: dict[str, Any] = {
    "closes": (*(date(2025, m, 1) for m in (9, 10, 11, 12)), d("01/01"))
}
UNREADABLE = f.Event("DT-B", "acceleration", date(2025, 9, 20), "PRO-2023-8", details={})


def test_row_15_a_point_blocked_the_books_only_go_down() -> None:
    """The second loan's acceleration of 20/09, recorded since without its notice, cannot be told:
    the card says « Bloqué ». What it takes back goes, the 2,50 due on 05/10; nothing new is booked,
    not even the first loan's December."""
    w = _two_loans()
    w.night(date(2025, 12, 1), **LOANS_CLOSES)
    assert w.series(CONTRACT) == {"2025-10-01": 6_846 + 500, "2025-11-01": 250}
    assert w.series(LATE) == {"2025-11-01": 11_961, "2025-12-01": 11_576}
    learn(w, UNREADABLE)
    r = w.replayed(d("05/01"))
    assert {s.item_id for s in r.statuses if s.blocks} == {"PRO-2023-8"}
    decision = w.night(d("05/01"), **LOANS_CLOSES)
    assert changes(decision) == ({"2025-11-01 accrual": 12_211}, {"2025-11-01 accrual": 11_961})
    assert decision.posted_through == date(2025, 12, 1) and decision.reasons == ()
    # a payment on it says nothing of its split: the calculation shows no figure
    w.left = 100
    w.pay("P1", d("06/01"), 100_000)
    assert w.night(d("07/01"), **LOANS_CLOSES) == po.Decision(None, (), date(2025, 12, 1))


def test_row_15_a_figure_higher_than_the_books_books_nothing() -> None:
    """Compared on the last booked date, receivable by receivable: a margin raised since waits, one
    lowered does not: 61 days at 6,20 % are 202,68, not 235,37, and no day after them."""
    for margin, booked in (("4", 23_537), ("2", 20_268)):
        w = _two_loans()
        w.night(date(2025, 12, 1), **LOANS_CLOSES)
        w.facts = _two_loans(margin, UNREADABLE).facts
        w.night(d("05/01"), **LOANS_CLOSES)
        assert sum(w.series(LATE).values()) == booked, margin
        assert w.night(d("06/01"), **LOANS_CLOSES).plan is None
    # its indemnity: none on the terms recorded since, or more than what is booked
    for percent, booked in (("4", 78_516), ("6", 98_145)):
        w = _two_loans()
        w.night(date(2025, 12, 1), **LOANS_CLOSES)
        learn(w, UNREADABLE)
        indemnity = {"percent": percent, "base": ["principal", "contractual_interest"]}
        learn(w, contract_terms={**w.facts.contract_terms, "contractual_indemnity": indemnity})
        w.night(d("05/01"), **LOANS_CLOSES)
        assert sum(w.series("contractual_indemnity").values()) == booked, percent


def test_row_15_compared_on_the_day_the_books_were_brought_to() -> None:
    """A judgment of 20/10 booked that day: 19 days at 7,20 % on 19 560,47, 73,31. Voided since, it
    is no posting date any more, and the second loan is blocked: its 2,50 go, the 73,31 stay, for
    the first loan still owes them that day. The same once the end of the mandate moves from 20/10
    to 30/11."""
    assert round(Fraction(1_956_047 * 72 * 19, 1000 * 365)) == 7_331
    closes = {"closes": (date(2025, 9, 1), date(2025, 10, 1))}
    judged = _two_loans()
    learn(judged, f.Event("J", "judgment", date(2025, 10, 20)))
    judged.night(date(2025, 10, 21), **closes)
    learn(judged, f.Event("VJ", "judgment", date(2025, 10, 20), voids="J"), UNREADABLE)
    ended = _two_loans()
    ended.night(date(2025, 10, 21), **closes, mandate_end=date(2025, 10, 20))
    learn(ended, UNREADABLE)
    for w, state in ((judged, {}), (ended, {"mandate_end": date(2025, 11, 30)})):
        assert w.series(LATE) == {"2025-10-20": 7_331}
        decision = w.night(date(2025, 10, 22), **closes, **state)
        assert changes(decision) == (
            {"2025-10-20 accrual": 7_331 + 250},
            {"2025-10-20 accrual": 7_331},
        )
        assert decision.posted_through == date(2025, 10, 20)
        for day in (23, 24):
            assert w.night(date(2025, 10, day), **closes, **state).plan is None
    # the end of the mandate comes first, and an entry after it goes
    late = _two_loans()
    late.night(date(2025, 11, 5), **LOANS_CLOSES)
    learn(late, UNREADABLE)
    late.night(date(2025, 11, 6), **LOANS_CLOSES, mandate_end=date(2025, 10, 20))
    assert late.series(LATE) == {"2025-10-20": 7_331}


def test_row_15_what_was_booked_on_the_calculation_s_day_is_compared_on_it() -> None:
    """The judgment of 20/10 booked on 20/10 itself, voided the same day: its 73,31 stay."""
    closes = {"closes": (date(2025, 9, 1), date(2025, 10, 1))}
    w = _two_loans()
    learn(w, f.Event("J", "judgment", date(2025, 10, 20)))
    w.night(date(2025, 10, 20), **closes)
    learn(w, f.Event("VJ", "judgment", date(2025, 10, 20), voids="J"), UNREADABLE)
    w.night(date(2025, 10, 20), **closes)
    assert w.series(LATE) == {"2025-10-20": 7_331}


def test_row_15_the_comparison_s_day_does_not_move() -> None:
    """The books brought to 01/11/2025 by a judgment, voided since, and the second loan blocked. The
    first one's instalment booked on 15/09 is found due on 25/09 only: nothing was due when its
    notice was received, so no acceleration, and the entry of 01/11 goes whole. The instalment was
    still due on 01/11: it stays, every night, though the last entry left is of 15/09, when it was
    not."""
    closes = {"closes": (date(2025, 9, 15),)}
    w = _two_loans()
    learn(w, f.Event("J", "judgment", date(2025, 11, 1)))
    assert w.night(date(2025, 11, 2), **closes).posted_through == date(2025, 11, 1)
    late = [
        replace(x, due_date=date(2025, 9, 25)) if x.due_date == date(2025, 9, 10) else x
        for x in w.facts.schedule
    ]
    void = f.Event("VJ", "judgment", date(2025, 11, 1), voids="J")
    learn(w, void, UNREADABLE, schedule=tuple(late))
    assert {s.item_id for s in w.replayed(date(2025, 11, 3)).statuses if s.blocks} == {"PRO-2023-8"}
    for day in (3, 4, 5):
        decision = w.night(date(2025, 11, day), **closes)
        assert (decision.plan is None) == (day != 3)
        assert w.booked() == [("2025-09-15", "accrual", {CONTRACT: 6_846 + 500})]


def test_row_15_what_is_booked_is_compared_where_it_stands() -> None:
    """The first loan's year capitalised on 01/10/2026, a posting date for that alone: no close was
    made that day. The clause is then found missing, the margin lower, and the second loan blocked:
    the year's interest is corrected on 01/10, where it is booked, not carried to the next close. A
    mandate that ended on our start leaves nothing."""
    months = tuple(date(2025, m, 1) for m in range(9, 13)) + CAP_CLOSES["closes"]
    closes = {"closes": tuple(x for x in months if x != d("01/10"))}
    w = _two_loans()
    lines = [
        replace(x, due_date=w.facts.servicing_start) if x.due_date == date(2025, 9, 5) else x
        for x in w.facts.schedule
    ]
    learn(w, schedule=tuple(lines))
    w.night(d("02/11"), **closes)
    before = {b.entry.date for b in w.live() if b.entry.kind == "accrual"}
    assert d("01/10") in before and w.facts.servicing_start in before
    changed = {"late_margin_pp": "2", "capitalisation_clause": False}
    learn(w, UNREADABLE, contract_terms={**w.facts.contract_terms, **changed})
    w.night(d("03/11"), **closes)
    assert {b.entry.date for b in w.live() if b.entry.kind == "accrual"} == before
    w.night(d("04/11"), **closes, mandate_end=w.facts.servicing_start)
    assert w.booked() == []


def test_row_15_a_charge_is_compared_on_its_own_day() -> None:
    """A charge adds no posting date: the €40 of 02/06 is booked while the books are brought to
    01/06. A point blocked since leaves it; moved to a later day, it is not due on that one."""
    w = _two_invoices()
    assert nights(w, "15/06").posted_through == d("01/06")
    learn(w, owners=())
    assert any(s.blocks for s in w.replayed(d("16/06")).statuses)
    nights(w, "16/06")
    assert w.series(PENALTY) == {}
    assert w.series(FLAT) == {"2026-04-15": 4_000, "2026-06-02": 4_000}
    first, second = w.facts.items
    learn(w, items=(first, replace(second, due_date=d("20/06"))))
    nights(w, "01/07")
    assert w.series(FLAT) == {"2026-04-15": 4_000}


@pytest.mark.parametrize(
    ("percent", "booked"), [("5", {"2025-09-30": 97_802}), ("3", {"2025-10-10": 58_681})]
)
def test_row_15_an_indemnity_due_later_is_corrected_when_it_is_lower(
    percent: str, booked: dict[str, int]
) -> None:
    """The first loan's indemnity, 5 % of 19 560,47, booked on 30/09. The acceleration is recorded
    again at 10/10 and the second loan is blocked: the same 978,02 ten days later is nothing lower,
    the entry stays; at 3 %, the 586,81 of 10/10 take its place."""
    terms = _two_loans().facts.contract_terms

    def clause(percent: str) -> dict[str, Any]:
        return {**terms, "contractual_indemnity": {"percent": percent, "base": ["principal"]}}

    w = _two_loans()
    learn(w, contract_terms=clause("5"))
    w.night(d("02/11/25"), **LOANS_CLOSES)
    assert w.series(CLAUSE) == {"2025-09-30": 97_802}
    [due] = [e for e in w.facts.events if e.kind == "acceleration"]
    void = f.Event("V", due.kind, due.date, due.item_id, voids=due.id)
    moved = replace(due, id="DT-9", date=date(2025, 10, 10))
    learn(w, void, moved, UNREADABLE, contract_terms=clause(percent))
    [wanted] = [c for c in w.replayed(d("03/11/25")).charges if c.item_id == due.item_id]
    assert wanted.date == date(2025, 10, 10) and wanted.amount_minor <= 97_802
    w.night(d("03/11/25"), **LOANS_CLOSES)
    assert w.series(CLAUSE) == booked


def test_row_15_what_a_payment_keeps_of_a_blocked_point_is_still_to_book_as_it_was() -> None:
    """The second loan's 7,50 paid on 01/12/2025; its acceleration cannot be told any more: the 2,50
    of 05/10 are not to book, the payment keeps them, and they wait. The night after, without a
    calculation, what was to book is still 5,00."""
    w = _two_loans()
    second = w.facts.items[1].id
    w.night(date(2025, 12, 1), **LOANS_CLOSES)
    w._add(Row("P1", "payment", date(2025, 12, 1), ((second, CONTRACT, -750),)))
    learn(w, UNREADABLE)
    waits = po.Reason(po.REVIEW, po.ALREADY_PAID, 250, second, CONTRACT)
    assert w.night(d("05/01"), **LOANS_CLOSES).reasons == (waits,)
    assert w.night(d("06/01"), **LOANS_CLOSES, blocked=True).reasons == (waits,)


def test_row_15_a_line_equal_to_the_calculation_s_stays() -> None:
    """235,37 booked in one entry on 01/12; the closes learnt since would cut them in two. Nothing
    is lower: nothing moves."""
    w = _two_loans()
    w.night(date(2025, 12, 1), closes=(date(2025, 10, 1), date(2025, 12, 1)))
    learn(w, UNREADABLE)
    w.night(d("05/01"), **LOANS_CLOSES)
    assert w.series(LATE) == {"2025-12-01": 23_537}


@pytest.mark.parametrize("margin", ["2", "4"])
def test_row_15_the_lower_capitalisation(margin: str) -> None:
    """The first loan's year capitalised on 01/10/2026 at 3 points above the contract's rate, the
    second loan blocked since: at 2 points the capitalisation is corrected, at 4 it stays."""
    w = _two_loans()
    closes = {"closes": tuple(date(2025, m, 1) for m in range(9, 13)) + CAP_CLOSES["closes"]}
    w.night(d("02/11"), **closes)
    booked = w.balance(CAP)
    terms = {**w.facts.contract_terms, "late_margin_pp": margin}
    learn(w, UNREADABLE, contract_terms=terms)
    [wanted] = [c for c in w.replayed(d("03/11")).capitalisations if c.item_id == "PRO-2022-7"]
    assert (wanted.amount_minor < booked) == (margin == "2") and wanted.amount_minor != booked
    decision = w.night(d("03/11"), **closes)
    assert w.balance(CAP) == min(booked, wanted.amount_minor)
    assert decision.reasons == ()


YEAR_CLOSES = {
    "closes": tuple(date(2025, m, 1) for m in range(9, 13))
    + tuple(date(2026, m, 1) for m in range(1, 13))
}


def _waived_and_blocked(w: World, margin: str) -> None:
    """The contractual interest waived from origin, the late margin raised, the second loan's
    acceleration unreadable."""
    first = w.facts.claim_policies[0]
    waiver = replace(
        first, claimed=first.claimed - {CONTRACT}, waiver_scope="from_origin", version=2
    )
    terms = {**w.facts.contract_terms, "late_margin_pp": margin}
    learn(w, UNREADABLE, contract_terms=terms, claim_policies=(first, waiver))


@pytest.mark.parametrize("margin", ["3.01", "4"])
def test_row_15_a_capitalisation_is_lowered_interest_by_interest(margin: str) -> None:
    """1 408,35 of late interest and 68,46 of contractual interest capitalised, no payment on the
    file. The 68,46 are no longer due; the late interest to capitalise is higher, 1 410,31 at 3,01
    points, below the 1 476,81 in all, 1 603,96 at 4, above. The 68,46 go either way, nothing is
    raised, nothing waits."""
    w = _two_loans()
    w.night(d("02/11"), **YEAR_CLOSES)
    loan = "PRO-2022-7"

    def on_it() -> dict[str, int]:
        own = [(c, a) for r in w.rows for i, c, a in r.lines if i == loan]
        return {k: sum(a for c, a in own if c == k) for k in (CONTRACT, LATE, CAP)}

    assert on_it() == {CONTRACT: 0, LATE: 12_864, CAP: 140_835 + 6_846}
    _waived_and_blocked(w, margin)
    [wanted] = [c for c in w.replayed(d("03/11")).capitalisations if c.item_id == loan]
    assert wanted.moves == ((LATE, {"3.01": 141_031, "4": 160_396}[margin]),)
    for day in ("03/11", "04/11"):
        decision = w.night(d(day), **YEAR_CLOSES)
        assert (decision.plan is None) == (day == "04/11")
        assert on_it() == {CONTRACT: 0, LATE: 12_864, CAP: 140_835}
        assert decision.reasons == ()


def test_row_15_a_capitalisation_of_nothing_due_any_more_goes() -> None:
    """The same, had only the 68,46 been capitalised: the calculation capitalises late interest,
    which was not. Nothing is left of the entry."""
    w = _two_loans()
    w.night(d("02/11"), **YEAR_CLOSES)
    [cap] = [r for r in w.rows if r.kind == "capitalisation"]
    item = cap.lines[0][0]
    lines = ((item, CAP, 6_846), (item, CONTRACT, -6_846))
    w.rows[w.rows.index(cap)] = replace(cap, lines=lines)
    w.posted = po.posted(w.live())
    _waived_and_blocked(w, "4")
    for day in ("03/11", "04/11"):
        assert w.night(d(day), **YEAR_CLOSES).reasons == ()
        assert w.series(CAP) == {}
        own = [a for r in w.rows for i, c, a in r.lines if (i, c) == (item, CONTRACT)]
        assert sum(own) == 0


def test_a_point_blocked_before_anything_was_booked_books_nothing() -> None:
    w = _two_loans("3", UNREADABLE)
    decision = w.night(d("05/01"), **LOANS_CLOSES)
    assert decision == po.Decision(None)


SCHEDULED = "payment-before-acceleration"


def _replaced(times: int, first: int) -> tuple[f.ScheduleLine, ...]:
    """The table that replaces it: its lines from the `first`-th on, their interest multiplied."""
    facts, _pack, _book = case(SCHEDULED)
    lines = [x for x in facts.schedule if x.seq >= first]
    return tuple(replace(x, interest_minor=x.interest_minor * times) for x in lines)


def _table(lines: Sequence[f.ScheduleLine], item: str) -> Mapping[str, Mapping[date, int]]:
    return {item: {x.due_date: x.interest_minor for x in lines}}


def test_an_invoice_without_its_notice_blocks_nothing() -> None:
    """A consumer's two invoices, the notice received before the second was due: that one bears no
    interest yet, the first one's is booked."""
    facts = b2c()
    second = f.Item("FAC-2", "invoice", due_date=d("30/04"))
    owed = f.Delta("FAC-2", PRINCIPAL, facts.servicing_start, 30_000)
    facts = replace(facts, items=(*facts.items, second), deltas=(*facts.deltas, owed))
    w = World(facts, [fixture_pack(B2C)], tables())
    nights(w, "02/07")
    [status] = w.replayed(d("02/07")).statuses
    assert (status.reason, status.item_id) == ("notice_before_due_date", "FAC-2")
    assert status.bears_nothing and not status.blocks
    # a charge that waits for a notice is no 0 of the calculation: a point blocked
    charge = replace(status, component="statutory_indemnity")
    assert charge.blocks and not charge.bears_nothing
    assert {i for r in w.rows if r.kind == "accrual" for i, _c, _a in r.lines} == {"FAC-1"}


def test_row_16_a_table_replaced_after_its_interest_was_booked() -> None:
    """Golden `payment-before-acceleration` without its payment: 68,46 + 65,46 + 62,45 + 59,43 =
    255,80 booked on 01/01/2026. A new table from 10/12/2025, its interest three times the old one:
    178,29 on 01/01, 347,49 on 01/02, above 255,80; yet 196,37 due before the change is gone. Each
    instalment is compared, never the total: the loan's contract interest stays as booked."""
    w = world(SCHEDULED)
    item = w.facts.items[0].id
    closes = (*(date(2025, m, 1) for m in range(9, 13)), d("01/01"), d("01/02"), d("01/03"))
    w.night(d("01/01"), closes=closes)
    assert w.series(CONTRACT) == {
        "2025-10-01": 6_846,
        "2025-11-01": 6_546,
        "2025-12-01": 6_245,
        "2026-01-01": 5_943,
    }
    new = _replaced(3, 42)
    learn(w, schedule=new)
    r = w.replayed(d("01/02"))
    assert sum(x.amount_minor for x in r.schedule_interest) == 34_749
    decision = w.night(d("01/02"), closes=closes, tables=_table(new, item))
    assert decision.plan is None
    waits = po.Reason(po.REVIEW, po.SCHEDULE_REPLACED, 19_637, item, CONTRACT)
    assert decision.reasons == (waits,)
    # an opening of 20/11 learnt then: the instalment of 10/12 goes all the same, that of 10/11 is
    # booked on the day the file is hors calcul from, as with the old table
    learn(w, opening("20/11/25", "liquidation"))
    decision = w.night(d("01/03"), closes=closes, tables=_table(new, item))
    assert changes(decision) == (
        {"2025-12-01 accrual": 6_245, "2026-01-01 accrual": 5_943},
        {"2025-11-20 accrual": 6_245},
    )
    # a forfeiture of the interest: nothing of it is due, whatever the table
    learn(w, f.Event("F", "interest_forfeiture", d("02/03")))
    decision = w.night(d("03/03"), closes=closes, tables=_table(new, item))
    assert w.booked() == [] and decision.reasons == ()


def test_row_16_an_instalment_a_stop_took_is_not_booked_back_from_what_was_paid() -> None:
    """The 255,80 paid on 01/01/2026, the table replaced, an opening of 20/11 learnt: the 59,43 due
    on 10/12 are no longer to book, the payment keeps them, and they wait. The opening voided, what
    was to book is still what it was: the books alone would say the 59,43 are due."""
    w = world(SCHEDULED)
    item = w.facts.items[0].id
    closes = (*(date(2025, m, 1) for m in range(9, 13)), d("01/01"), d("01/02"))
    w.night(d("01/01"), closes=closes)
    w._add(Row("P1", "payment", d("01/01"), ((item, CONTRACT, -25_580),)))
    new = _replaced(3, 42)
    learn(w, opening("20/11/25", "liquidation"), schedule=new)
    waits = po.Reason(po.REVIEW, po.ALREADY_PAID, 5_943, item, CONTRACT)
    decision = w.night(d("02/02"), closes=closes, tables=_table(new, item))
    assert waits in decision.reasons
    void = f.Event("V", "collective_proceeding_opened", d("20/11/25"), voids="OPEN-20/11/25")
    learn(w, void)
    decision = w.night(d("03/02"), closes=closes, tables=_table(new, item))
    assert waits in decision.reasons
    assert sum(w.series(CONTRACT).values()) == 25_580


def _one_cent_less(w: World, due: date) -> tuple[f.ScheduleLine, ...]:
    """The table, its instalment of that day a cent lower."""
    return tuple(
        replace(x, interest_minor=x.interest_minor - 1) if x.due_date == due else x
        for x in w.facts.schedule
    )


ACCELERATED = (
    f.Event(
        "MED",
        "formal_notice",
        date(2025, 10, 1),
        details={
            "sent_on": "2025-10-01",
            "received_on": "2025-10-01",
            "method": "lrar",
            "regularisation_days": 8,
        },
    ),
    f.Event("DT", "acceleration", date(2025, 10, 15), details={"notice_event_id": "MED"}),
)
YEAR_END: dict[str, Any] = {
    "closes": (*(date(2025, m, 1) for m in range(9, 13)), d("01/01"), d("01/02"))
}


def _scheduled() -> tuple[World, str]:
    """The 255,80 of golden `payment-before-acceleration` booked on 01/01/2026: 68,46 due on
    10/09/2025, 65,46 on 10/10, 62,45 on 10/11, 59,43 on 10/12, each at the close after it."""
    w = world(SCHEDULED)
    w.night(d("01/01"), **YEAR_END)
    assert w.series(CONTRACT) == {
        "2025-10-01": 6_846,
        "2025-11-01": 6_546,
        "2025-12-01": 6_245,
        "2026-01-01": 5_943,
    }
    return w, w.facts.items[0].id


@pytest.mark.parametrize("why", ["acceleration", "judgment", "waiver", "opening", "mandate", "gap"])
def test_row_16_what_the_calculation_ended_is_not_kept_with_the_table(why: str) -> None:
    """The table is replaced, one booked instalment a cent lower, and an acceleration, a judgment or
    an opening of 15/10/2025 is learnt, or the client waives the contract interest from origin, or
    its mandate or the pack's version ended on 15/10. The 62,45 and 59,43 due since are not due,
    whatever the table: the loan's contract interest is booked as with the old one, 68,46 and 65,46
    at the dates it gives, and the cent is said."""
    day, books = date(2025, 10, 15), []
    for replaced in (False, True):
        w, item = _scheduled()
        state: dict[str, Any] = dict(YEAR_END)
        if why == "acceleration":
            learn(w, *ACCELERATED)
        elif why == "judgment":
            learn(w, f.Event("J", "judgment", day))
        elif why == "opening":
            learn(w, opening("15/10/25", "liquidation"))
        elif why == "waiver":
            [p] = w.facts.claim_policies
            less = p.claimed - {CONTRACT}
            waiver = replace(p, claimed=less, waiver_scope="from_origin", version=2)
            learn(w, claim_policies=(p, waiver))
        else:
            state["mandate_end" if why == "mandate" else "gap"] = day
        if replaced:
            new = _one_cent_less(w, date(2025, 9, 10))
            learn(w, schedule=new)
            state["tables"] = _table(new, item)
        decision = w.night(d("02/01"), **state)
        books.append(w.series(CONTRACT))
        said = [x for x in decision.reasons if x.component == CONTRACT]
        cent = po.Reason(po.REVIEW, po.SCHEDULE_REPLACED, 1, item, CONTRACT)
        assert said == ([cent] if replaced and why != "waiver" else [])
    assert books[0] == books[1]
    assert sum(books[0].values()) == (0 if why == "waiver" else 6_846 + 6_546)


def test_row_16_an_instalment_due_on_our_start_s_day() -> None:
    """The first instalment falls due on our start's very day: it stays with the others when the
    table is replaced. The mandate ended that day, no day is a posting date any more, and nothing
    stays."""
    w = world(SCHEDULED)
    start, item = w.facts.servicing_start, w.facts.items[0].id
    september = date(2025, 9, 10)
    old = [replace(x, due_date=start) if x.due_date == september else x for x in w.facts.schedule]
    learn(w, schedule=tuple(old))
    w.night(d("01/01"), **YEAR_END)
    assert w.series(CONTRACT)[start.isoformat()] == 6_846
    new = _one_cent_less(w, start)
    learn(w, schedule=new)
    assert w.night(d("02/01"), **YEAR_END, tables=_table(new, item)).plan is None
    assert w.balance(CONTRACT) == 25_580
    w.night(d("03/01"), **YEAR_END, tables=_table(new, item), mandate_end=start)
    assert w.booked() == []


def test_row_16_instalments_booked_in_one_entry_stay_in_it() -> None:
    w = world(SCHEDULED)
    closes: dict[str, Any] = {"closes": (d("01/01"),)}
    w.night(d("01/01"), **closes)
    assert w.series(CONTRACT) == {"2026-01-01": 25_580}
    new = _one_cent_less(w, date(2025, 11, 10))
    learn(w, schedule=new)
    decision = w.night(d("02/01"), **closes, tables=_table(new, w.facts.items[0].id))
    assert decision.plan is None and reasons(decision) == {po.SCHEDULE_REPLACED: 1}


def test_row_16_an_instalment_in_two_parts_is_compared_as_one() -> None:
    """60,00 and 8,46 of the same one, 68,45 in the new table: one cent is gone, not nothing."""
    day = date(2025, 9, 10)
    part = pl.Part("L", CONTRACT, pl.SCHEDULE, "s", 6_000, False, (), due_on=day, seq=39)
    booked = {d("01/10/25"): (part,), d("01/11/25"): (replace(part, amount_minor=846),)}
    assert po._gone(booked, {day: 6_845}) == 1
    assert po._gone(booked, {day: 6_846}) == 0
    assert po._gone(booked, {}) == 6_846


def test_row_16_the_new_table_need_not_say_what_ended() -> None:
    """The acceleration of 15/10/2025 again. The new table stops there, as a lender's that knows of
    it, its first instalment a cent lower; or its instalments fall six days later, the old one of
    20/10 before the new one of 26/10, both after the acceleration. What ended the schedule is read
    from the calculation: nothing due after 15/10 stays."""
    w, item = _scheduled()
    new = tuple(x for x in _one_cent_less(w, date(2025, 9, 10)) if x.due_date <= date(2025, 10, 15))
    learn(w, *ACCELERATED, schedule=new)
    w.night(d("02/01"), **YEAR_END, tables=_table(new, item))
    assert w.series(CONTRACT) == {"2025-10-01": 6_846, "2025-11-01": 6_546}
    # every instalment ten days later from the start: 20/09, 20/10…
    w = world(SCHEDULED)
    late = tuple(replace(x, due_date=x.due_date.replace(day=20)) for x in w.facts.schedule)
    learn(w, schedule=late)
    w.night(d("01/01"), **YEAR_END)
    new = tuple(replace(x, due_date=x.due_date.replace(day=26)) for x in w.facts.schedule)
    learn(w, *ACCELERATED, schedule=new)
    decision = w.night(d("02/01"), **YEAR_END, tables=_table(new, item))
    [first] = [x.interest_minor for x in late if x.due_date == date(2025, 9, 20)]
    before = [x.interest_minor for x in late if x.due_date == date(2025, 8, 20)]
    assert sum(w.series(CONTRACT).values()) == first + sum(before)
    assert reasons(decision)[po.SCHEDULE_REPLACED] == first + sum(before)


def test_row_16_what_is_kept_is_booked_at_the_dates_the_calculation_gives() -> None:
    """A payment to the client of 20/10/2025 is learnt with the new table: that day is a posting
    date, and the 65,46 due on 10/10 go from 01/11 to it, as with the old table; so the
    capitalisation of a year finds what was due on its day."""
    w, item = _scheduled()
    new = _one_cent_less(w, date(2025, 9, 10))
    learn(w, schedule=new)
    w._add(Row("P", "direct_payment", date(2025, 10, 20), ((item, PRINCIPAL, -100),)))
    w.night(d("02/01"), **YEAR_END, tables=_table(new, item))
    assert w.series(CONTRACT) == {
        "2025-10-01": 6_846,
        "2025-10-20": 6_546,
        "2025-12-01": 6_245,
        "2026-01-01": 5_943,
    }


def test_row_16_an_instalment_stays_where_it_was_booked_until_a_posting_date_comes() -> None:
    """A judgment of 15/10/2025 booked the instalment of 10/10, 65,46, on its own day. It is voided
    and the table replaced, one cent less on 10/09: on 20/10 no posting date has come since the
    10/10, and the 65,46, still due, stay at 15/10, where the table unchanged would let them go
    until 01/11; the close of 01/11 then holds them, with one table or the other."""
    closes, books = (date(2025, 9, 1), date(2025, 10, 1)), []
    for replaced in (False, True):
        w = world(SCHEDULED)
        learn(w, f.Event("J", "judgment", date(2025, 10, 15)))
        w.night(date(2025, 10, 16), closes=closes)
        assert w.series(CONTRACT) == {"2025-10-01": 6_846, "2025-10-15": 6_546}
        learn(w, f.Event("V", "judgment", date(2025, 10, 15), voids="J"))
        state: dict[str, Any] = {}
        if replaced:
            new = _one_cent_less(w, date(2025, 9, 10))
            learn(w, schedule=new)
            state["tables"] = _table(new, w.facts.items[0].id)
        first = w.night(date(2025, 10, 20), closes=closes, **state)
        books.append(w.series(CONTRACT))
        w.night(date(2025, 11, 2), closes=(*closes, date(2025, 11, 1)), **state)
        assert w.series(CONTRACT) == {"2025-10-01": 6_846, "2025-11-01": 6_546}
        assert reasons(first) == ({po.SCHEDULE_REPLACED: 1} if replaced else {})
    assert books == [{"2025-10-01": 6_846}, {"2025-10-01": 6_846, "2025-10-15": 6_546}]


def test_row_16_the_last_day_counts() -> None:
    """The mandate ends on 10/10/2025, or an acceleration is dated that day: the 65,46 due on it are
    booked that day by the mandate's end, on 01/11 after the acceleration; with the old table or the
    new one."""
    day, books = date(2025, 10, 10), []
    for replaced in (False, True):
        for ended in (False, True):
            w, item = _scheduled()
            state: dict[str, Any] = {**YEAR_END, **({"mandate_end": day} if ended else {})}
            if not ended:
                notice, due = ACCELERATED
                learn(w, notice, replace(due, date=day))
            if replaced:
                new = _one_cent_less(w, date(2025, 9, 10))
                learn(w, schedule=new)
                state["tables"] = _table(new, item)
            w.night(d("02/01"), **state)
            books.append(w.series(CONTRACT))
    assert books[:2] == books[2:]
    assert books[0] == {"2025-10-01": 6_846, "2025-11-01": 6_546}
    assert books[1] == {"2025-10-01": 6_846, "2025-10-10": 6_546}


def test_row_16_an_instalment_kept_names_the_entry_it_was_booked_by() -> None:
    """One booked on another day is the part it was, and names the entry reversed; one an opening
    keeps, booked before that was known, is the calculation's: it names none, whatever it was
    carried from."""
    w, item = _scheduled()
    [november] = [b.entry for b in w.live() if b.entry.date == date(2025, 11, 1)]
    new = _one_cent_less(w, date(2025, 9, 10))
    learn(w, schedule=new)
    w._add(Row("P", "direct_payment", date(2025, 10, 20), ((item, PRINCIPAL, -100),)))
    w.night(d("02/01"), **YEAR_END, tables=_table(new, item))
    [moved] = [b.entry for b in w.live() if b.entry.date == date(2025, 10, 20)]
    [part] = [x for x in moved.parts if x.component == CONTRACT]
    assert part == replace(november.parts[0], carried_from=november.id)
    carried = replace(part, carried_from="E0")
    r = replace(w.replayed(d("02/01")), schedule_periods=())
    day = date(2025, 10, 20)
    for kept, wanted in ((False, carried), (True, replace(part, kept=True, carried_from=""))):
        period = SchedulePeriod(item, CONTRACT, date(2025, 10, 1), day, kept)
        given = replace(r, schedule_periods=(period,))
        found = po._instalments(given, [day], {day: (carried,)}, (item, CONTRACT), None)
        assert found == {day: (wanted,)}


def test_row_16_the_interest_an_opening_keeps_stays_as_kept() -> None:
    """A sauvegarde of 20/11/2025 learnt with the new table: on a loan of five years to a
    professional the contract interest goes on (C. com. L622-28). The 59,43 due on 10/12 were booked
    before the opening was known: they stay, booked again as interest kept in it, the only kind the
    ledger takes in an opening. After a liquidation they go."""
    for kind, left in (("sauvegarde", 25_580), ("liquidation", 25_580 - 5_943)):
        w, item = _scheduled()
        new = _one_cent_less(w, date(2025, 9, 10))
        learn(w, opening("20/11/25", kind), schedule=new)
        for day in ("02/01", "03/01"):
            decision = w.night(d(day), **YEAR_END, tables=_table(new, item))
            assert reasons(decision) == {po.SCHEDULE_REPLACED: 1}, (kind, day)
            parts = [x for b in w.live() for x in b.entry.parts if x.component == CONTRACT]
            assert sum(x.amount_minor for x in parts) == left
            assert [x.due_on for x in parts if x.kept] == (
                [date(2025, 12, 10)] if kind == "sauvegarde" else []
            )
        assert decision.plan is None


def test_row_16_a_point_blocked_beside_a_table_replaced() -> None:
    """The first loan's acceleration of 30/09/2025 is recorded again on 05/09, without its notice,
    and its table replaced, the instalment booked a cent lower: a point is blocked, the books only
    go down. An acceleration ends the schedule even while it cannot be told: the 68,46 due on 10/09
    go, whatever the table. The second loan's 7,50 stay."""
    for replaced in (False, True):
        w = _two_loans()
        first, _second = (i.id for i in w.facts.items)
        w.night(date(2025, 12, 1), **LOANS_CLOSES)
        assert w.series(CONTRACT) == {"2025-10-01": 6_846 + 500, "2025-11-01": 250}
        [due] = [e for e in w.facts.events if e.kind == "acceleration"]
        early = replace(due, id="DT-A2", item_id=first, date=date(2025, 9, 5), details={})
        learn(w, f.Event("VA", due.kind, due.date, due.item_id, voids=due.id), early)
        state: dict[str, Any] = dict(LOANS_CLOSES)
        if replaced:
            new = tuple(
                replace(x, interest_minor=x.interest_minor - 1)
                if (x.item_id, x.due_date) == (first, date(2025, 9, 10))
                else x
                for x in w.facts.schedule
            )
            learn(w, schedule=new)
            state["tables"] = _table([x for x in new if x.item_id == first], first)
        assert any(s.blocks for s in w.replayed(d("05/01")).statuses)
        w.night(d("05/01"), **state)
        assert sum(w.series(CONTRACT).values()) == 750


def test_row_16_two_tables_replaced_are_said_loan_by_loan() -> None:
    """A cent less on an instalment booked of each of the two loans: each says its own, in the order
    of the loans, whichever way the loader gives the two tables."""
    w = _two_loans()
    first, second = (i.id for i in w.facts.items)
    w.night(date(2025, 12, 1), **LOANS_CLOSES)
    september = (date(2025, 9, 5), date(2025, 9, 10))
    new = tuple(
        replace(x, interest_minor=x.interest_minor - 1) if x.due_date in september else x
        for x in w.facts.schedule
    )
    learn(w, schedule=new)
    given = [(i, _table([x for x in new if x.item_id == i], i)[i]) for i in (first, second)]
    for tables_ in (dict(given), dict(reversed(given))):
        decision = w.decide(date(2025, 12, 2), **LOANS_CLOSES, tables=tables_)
        assert decision.plan is None
        assert decision.reasons == tuple(
            po.Reason(po.REVIEW, po.SCHEDULE_REPLACED, 1, i, CONTRACT)
            for i in sorted((first, second))
        )


def test_row_16_a_table_that_keeps_every_booked_instalment_is_the_engine_s() -> None:
    """The new table keeps the instalments booked and raises them: the engine's figure is booked;
    one that lowers a single one, though its total is higher, is not. Nothing booked yet, there is
    nothing to keep."""
    closes = (*(date(2025, m, 1) for m in range(9, 13)), d("01/01"))
    higher = _replaced(3, 38)
    lower = tuple(
        replace(x, interest_minor=1) if x.due_date == date(2025, 11, 10) else x for x in higher
    )
    for lines, total, waits in ((higher, 3 * 25_580, {}), (lower, 25_580, {"": 6_244})):
        w = world(SCHEDULED)
        w.night(d("01/01"), closes=closes)
        learn(w, schedule=lines)
        tables = _table(lines, w.facts.items[0].id)
        decision = w.night(d("02/01"), closes=closes, tables=tables)
        assert sum(w.series(CONTRACT).values()) == total
        assert list(reasons(decision).values()) == list(waits.values())
        w = world(SCHEDULED, schedule=lines)
        assert w.night(d("02/01"), closes=closes, tables=tables).reasons == ()
        due = {x.due_date: x.interest_minor for x in lines}
        assert sum(w.series(CONTRACT).values()) == sum(
            a for day, a in due.items() if w.facts.servicing_start <= day <= d("01/01")
        )


@pytest.mark.parametrize(("margin", "late"), [("3", 140_835), ("4", 160_396)])
def test_row_16_a_capitalisation_moves_the_contract_interest_that_is_booked(
    margin: str, late: int
) -> None:
    """The first year capitalised on 01/10/2026, 68,46 of contract interest among it; the table is
    then replaced, that instalment due on 14/09/2025 for three times as much. The 68,46 stay booked,
    and are what is capitalised, not the 205,38 of the new table, which the books do not hold; the
    late interest is the calculation's, 1 408,35, or 1 603,96 at 4 points. Nobody paid: nothing is
    said to be, with a calculation or without."""
    w = _capitalised("01/08", "01/11")
    item = w.facts.items[0].id
    new = tuple(
        replace(x, due_date=date(2025, 9, 14), interest_minor=3 * 6_846)
        if x.due_date == date(2025, 9, 10)
        else x
        for x in w.facts.schedule
    )
    learn(w, schedule=new, contract_terms={**w.facts.contract_terms, "late_margin_pp": margin})
    [wanted] = w.replayed(d("05/11")).capitalisations
    assert wanted.moves == ((CONTRACT, 20_538), (LATE, late))
    replaced = po.Reason(po.REVIEW, po.SCHEDULE_REPLACED, 6_846, item, CONTRACT)
    for day, blocked in (("05/11", False), ("06/11", False), ("07/11", True)):
        state = {} if blocked else {"tables": _table(new, item)}
        decision = w.night(d(day), **CAP_CLOSES, **state, blocked=blocked)
        [cap] = [b.entry for b in w.live() if b.entry.kind == "capitalisation"]
        assert {x.component: x.amount_minor for x in cap.lines} == {
            CONTRACT: -6_846,
            LATE: -late,
            CAP: 6_846 + late,
        }
        assert decision.reasons == (() if blocked else (replaced,)), day


def test_row_16_what_was_paid_or_taken_off_is_not_capitalised_either() -> None:
    """The same, 10,00 of the 68,46 taken off by ops on 02/08/2026 and 20,00 paid on 05/08: 38,46
    are left to capitalise, and are; the new table would give 175,38. The capitalisation stays, and
    the file says nothing of it."""
    w = _capitalised("01/08")
    item = w.facts.items[0].id
    w.correct(d("02/08"), (item, CONTRACT, -1_000))
    assert w.pay("P1", d("05/08"), 2_000) == 0
    [paid] = [r for r in w.rows if r.id == "P1"]
    assert paid.lines == ((item, CONTRACT, -2_000),)
    w.night(d("01/11"), **CAP_CLOSES)
    before = w.series(CAP)
    assert before == {"2026-10-01": 140_835 + 3_846}
    new = tuple(
        replace(x, due_date=date(2025, 9, 14), interest_minor=3 * 6_846)
        if x.due_date == date(2025, 9, 10)
        else x
        for x in w.facts.schedule
    )
    learn(w, schedule=new)
    [wanted] = w.replayed(d("05/11")).capitalisations
    assert wanted.moves == ((CONTRACT, 3 * 6_846 - 3_000), (LATE, 140_835))
    replaced = po.Reason(po.REVIEW, po.SCHEDULE_REPLACED, 6_846, item, CONTRACT)
    for day in ("05/11", "06/11"):
        decision = w.night(d(day), **CAP_CLOSES, tables=_table(new, item))
        assert w.series(CAP) == before
        assert [x for x in decision.reasons if x.component] == [replaced]


def test_row_16_what_is_there_to_capitalise_of_the_contract_interest() -> None:
    """68,46 due on 10/09/2025, 10,00 taken off since and 4,00 on the very day of the first
    capitalisation: 54,46 on 01/10/2026, though the new table would give more. 30,00 due since, less
    20,00 paid the day before the second one: 10,00 on 01/10/2027. Nothing of what comes later is
    there before, and an entry with no interest left is none."""

    def due(day: str, amount: int) -> tuple[pl.Part, ...]:
        return (pl.Part("L", CONTRACT, pl.SCHEDULE, "s", amount, False, (), due_on=d(day), seq=1),)

    def wrote(day: str, amount: int, cash: str = "") -> po.Move:
        return po.Move("L", CONTRACT, d(day), amount, cash)

    booked: po.Curve = {d("01/10/25"): due("10/09/25", 6_846), d("01/11"): due("20/10", 3_000)}
    others = [wrote("05/02", -1_000), wrote("01/10", -400), wrote("30/09/27", -2_000, "P")]
    first = pl.capitalisation("L", d("01/10"), [(CONTRACT, 9_000), (LATE, 50_000)])
    second = pl.capitalisation("L", d("01/10/27"), [(CONTRACT, 9_000)])
    assert po._within([second, first], booked, others) == (
        pl.capitalisation("L", d("01/10"), [(CONTRACT, 5_446), (LATE, 50_000)]),
        pl.capitalisation("L", d("01/10/27"), [(CONTRACT, 1_000)]),
    )
    # the calculation's when it is lower; no entry when nothing is there, nor below nothing
    lower = pl.capitalisation("L", d("01/10"), [(CONTRACT, 100), (LATE, 50_000)])
    assert po._within([lower], booked, others) == (lower,)
    more = [*others, wrote("02/02", -9_000)]
    assert po._within([first, second], booked, more) == (
        pl.capitalisation("L", d("01/10"), [(LATE, 50_000)]),
    )


def test_row_16_a_capitalisation_of_no_contract_interest_gets_none_from_the_table() -> None:
    due = pl.Part("L", CONTRACT, pl.SCHEDULE, "s", 6_846, False, (), due_on=d("10/09/25"), seq=1)
    late = pl.capitalisation("L", d("01/10/27"), [(LATE, 84_980)])
    assert po._within([late], {d("01/10/25"): (due,)}, []) == (late,)


def test_row_16_a_forfeiture_of_one_loan_leaves_what_the_other_s_table_says() -> None:
    """The first loan's interest forfeited, the second's table replaced, its 5,00 of 05/09 a cent
    lower: the cent the new table takes back is still said."""
    w = _two_loans()
    first, second = (i.id for i in w.facts.items)
    w.night(date(2025, 12, 1), **LOANS_CLOSES)
    new = tuple(
        replace(x, interest_minor=x.interest_minor - 1)
        if (x.item_id, x.due_date) == (second, date(2025, 9, 5))
        else x
        for x in w.facts.schedule
    )
    learn(w, f.Event("F", "interest_forfeiture", date(2025, 12, 5), item_id=first), schedule=new)
    tables_ = _table([x for x in new if x.item_id == second], second)
    decision = w.night(date(2025, 12, 10), **LOANS_CLOSES, tables=tables_)
    assert decision.reasons == (po.Reason(po.REVIEW, po.SCHEDULE_REPLACED, 1, second, CONTRACT),)


def test_row_17_a_rate_missing_then_loaded() -> None:
    """No rate for 2027: 31 days of December, 50,67, on 01/01; nothing on 01/02. The rate loaded, a
    test one of 2,75 %: 50,67 more on 01/02, nothing reversed."""
    w = paid_in_june()
    legal = "legal_rate_other"
    rates = {(legal, d("01/01")): "2.62", (legal, d("01/07")): "2.75"}
    mro = {("ecb_mro", d("01/01")): "2.15", ("ecb_mro", d("01/07")): "2.4"}
    w.book = synthetic_book({**rates, **mro})
    decision = nights(w, "15/02/27")
    assert [s.state for s in w.replayed(d("15/02/27")).statuses] == [po.PROVISIONAL]
    assert (w.series(PENALTY)["2027-01-01"], max(w.series(PENALTY))) == (5_067, "2027-01-01")
    loaded = {(legal, d("01/01/27")): "2.75", ("ecb_mro", d("01/01/27")): "2.4"}
    w.book = synthetic_book({**rates, **mro, **loaded})
    decision = nights(w, "16/02/27")
    assert changes(decision) == ({}, {"2027-02-01 accrual": 5_067})


def test_row_18_a_dispute_after_the_flat_indemnity_was_posted() -> None:
    """Placed on 10/05, lifted on 20/06: 40,00 reversed, then posted again at its own date, under a
    new key; already paid, it is kept whole and waits."""
    w = world()
    nights(w, "16/04", "01/05")
    learn(w, holds=(f.Hold("H", "dispute", d("10/05")),))
    decision = nights(w, "10/05")
    assert changes(decision) == ({"2026-04-15 charge": 4_000}, {})
    learn(w, holds=(f.Hold("H", "dispute", d("10/05"), d("20/06")),))
    decision = nights(w, "20/06")
    assert changes(decision)[1]["2026-04-15 charge"] == 4_000
    assert len(set(w.keys)) == len(w.keys)
    paid = paid_in_june()
    learn(paid, holds=(f.Hold("H", "dispute", d("02/08")),))
    for day, blocked in (("03/08", False), ("04/08", True)):  # without a calculation, the same
        decision = nights(paid, day, blocked=blocked)
        assert paid.series(FLAT) == {"2026-04-15": 4_000}
        assert po.Reason(po.REVIEW, po.ALREADY_PAID, 4_000, "F-2026-118", FLAT) in decision.reasons
    paid.back("P1", d("05/08"))
    decision = nights(paid, "06/08")
    assert paid.series(FLAT) == {"2026-04-15": 4_000}
    returned = po.Reason(po.REVIEW, po.PAYMENT_RETURNED, 4_000, "F-2026-118", FLAT)
    assert returned in decision.reasons


def test_of_two_charges_payments_keep_no_more_than_they_took() -> None:
    """Two charges on one receivable, which no pack gives today: 100,00 no longer due and 40,00 due,
    a payment of 80,00. The 40,00 alone cannot hold it: the 100,00 stays, the 40,00 goes."""
    w = world()
    nights(w, "16/04")
    [flat] = [r for r in w.rows if r.kind == "charge"]
    other = replace(
        flat, id="eng:r1:A:9", what="charge:other:F", lines=((*flat.lines[0][:2], 10_000),)
    )
    w.rows.insert(w.rows.index(flat), other)
    w.posted = po.posted(w.live())
    nights(w, "16/04", blocked=True)
    # the penalties first (33,59), then the charges
    w.pay("P1", d("20/04"), 3_359 + 8_000)
    nights(w, "21/04")
    assert [
        r.what for r in w.rows if r.id in {b.entry.id for b in w.live()} if r.kind == "charge"
    ] == ["charge:other:F"]
    # neither is due and either would do: the older one stays
    w = world()
    nights(w, "16/04")
    [flat] = [r for r in w.rows if r.kind == "charge"]
    later = replace(flat, id="eng:r1:A:9", what="charge:other:F", day=d("16/04"))
    w.rows.insert(w.rows.index(flat), later)
    w.posted = po.posted(w.live())
    w.pay("P1", d("20/04"), 3_359 + 2_000)
    learn(w, holds=(f.Hold("H", "dispute", d("21/04")),))
    nights(w, "22/04")
    assert w.series(FLAT) == {"2026-04-15": 4_000}


@pytest.mark.parametrize("returned", [True, False])
def test_a_charge_kept_below_the_calculation_s_is_said(returned: bool) -> None:
    """Golden example-2.d1: the indemnity of 981,45 of 30/09/2025 is paid on 05/10, the payment
    returned on 12/10 or not. The acceleration is recorded again at 25/10, the clause corrected to
    8 %: on 19 560,47 and the 133,92 of two instalments, 1 575,55 that day; when the payment stands,
    it has paid the instalment of 10/09, 856,89 and 68,46: 8 % of 18 769,04, 1 501,52. The ledger
    keeps the 981,45 the payment took on 05/10: 594,10 or 520,07 are not booked, and the file says
    so, with a calculation or without. At 4 %, 787,78 or 750,76: what is above waits."""
    figures = {True: (157_555, 78_778), False: (150_152, 75_076)}[returned]
    for percent, booked in zip(("8", "4"), figures, strict=True):
        w = _capitalised("01/12/25")
        w.pay("P1", d("05/10/25"), 98_145)
        if returned:
            w.back("P1", d("12/10/25"))
        [due] = [e for e in w.facts.events if e.kind == "acceleration"]
        moved = replace(due, id="DT-9", date=d("25/10/25"))
        indemnity = {"percent": percent, "base": ["principal", "contractual_interest"]}
        terms = {**w.facts.contract_terms, "contractual_indemnity": indemnity}
        learn(w, f.Event("V", due.kind, due.date, voids=due.id), moved, contract_terms=terms)
        [wanted] = w.replayed(d("05/12/25")).charges
        assert (wanted.date, wanted.amount_minor) == (d("25/10/25"), booked)
        item = w.facts.items[0].id
        above = po.PAYMENT_RETURNED if returned else po.ALREADY_PAID
        code = po.CHARGE_TO_COMPLETE if booked > 98_145 else above
        says = po.Reason(po.REVIEW, code, abs(booked - 98_145), item, CLAUSE)
        for day, state in (("05/12/25", {}), ("02/01/26", {}), ("03/01/26", {"blocked": True})):
            decision = w.night(d(day), **CAP_CLOSES, **state)
            assert w.series(CLAUSE) == {"2025-09-30": 98_145}
            assert [x for x in decision.reasons if x.component] == [says], (percent, day)
            assert po.status(x.state for x in decision.reasons) == po.REVIEW


def test_of_two_charges_alike_the_first_stays() -> None:
    """Whatever the order they are read in. One cent short of the calculation's, it is said."""
    key = ("L", CLAUSE)

    def charge(day: str, amount: int) -> pl.Entry:
        return pl.Entry("charge", d(day), "charge:clause:L", (pl.EntryLine(*key, amount),))

    march, april = charge("01/03", 99), charge("01/04", 99)
    paid = [po.Move(*key, d("01/05"), -50, "P")]
    since = {key: d("01/05")}
    for charges in ((march, april), (april, march)):
        live = po._Books(charges={key: charges})
        assert po._Floor(po._Books(), live, paid, since, po._no_one, new=True).out.charges == {
            key: (march,)
        }
    # the calculation's 1,00 comes after the payment: the 0,99 stay
    wanted, live = (po._Books(charges={key: (x,)}) for x in (charge("01/06", 100), march))
    floor = po._Floor(wanted, live, paid, since, po._no_one, new=True)
    assert floor.waiting([key], lambda _item: False) == [
        po.Reason(po.REVIEW, po.CHARGE_TO_COMPLETE, 1, *key)
    ]


def test_a_charge_lowered_at_its_own_date_is_kept_by_what_was_paid_on_it() -> None:
    """981,45 of indemnity paid on 04/11/2025, the clause then corrected to 4 %, 785,16 that same
    30/09, and nothing else lower: the 981,45 stay, 196,29 of them wait."""
    w = _capitalised()
    item = w.facts.items[0].id
    w._add(Row("P1", "payment", d("04/11/25"), ((item, CLAUSE, -98_145),)))
    four = {"percent": "4", "base": ["principal", "contractual_interest"]}
    learn(w, contract_terms={**w.facts.contract_terms, "contractual_indemnity": four})
    r = w.replayed(d("05/11/25"))
    assert [(c.date, c.amount_minor) for c in r.charges] == [(d("30/09/25"), 78_516)]
    decision = w.night(d("05/11/25"), **CAP_CLOSES)
    assert w.series(CLAUSE) == {"2025-09-30": 98_145}
    assert po.Reason(po.REVIEW, po.ALREADY_PAID, 19_629, item, CLAUSE) in decision.reasons


def test_row_19_a_closed_file_gets_no_entry() -> None:
    w = world()
    assert w.decide(d("15/08"), **STATE, closed=True) == po.Decision(None)
    nights(w, "16/04", "01/05")
    learn(w, opening("20/04"))
    decision = w.decide(d("15/08"), **STATE, closed=True)
    assert decision == po.Decision(None, posted_through=d("01/05"))


def test_what_waits_is_said_in_the_order_of_the_items() -> None:
    """Ten invoices, their penalties and their €40 paid on 01/07, then found not due at all."""
    facts, pack, book = case("example-3.d1")
    ids = [f"F-{n}" for n in range(10)]
    items = tuple(f.Item(i, "invoice", due_date=d("01/04")) for i in reversed(ids))
    owed = tuple(f.Delta(i, PRINCIPAL, facts.servicing_start, 1_000_000) for i in ids)
    w = World(replace(facts, items=items, deltas=owed), [pack], book)
    nights(w, "02/07")
    w.pay("P1", d("01/07"), sum(w.series(PENALTY).values()) + 10 * 4_000)
    [p] = facts.claim_policies
    waiver = replace(p, claimed=frozenset(), waiver_scope="from_origin", version=2)
    learn(w, claim_policies=(p, waiver))
    said = [(x.component, x.item_id) for x in nights(w, "03/07").reasons if x.component]
    assert said == [*((PENALTY, i) for i in ids), *((FLAT, i) for i in ids)]


def test_the_capitalisations_that_wait_are_named_loan_by_loan() -> None:
    """Eight loans whose capitalisation is not the wanted one: in the order of their ids, the same
    every night (the reasons and the figures stored follow it), after the interest and the
    charges."""
    loans = [f"L{n}" for n in range(8)]
    caps: dict[str, tuple[pl.Entry, ...]] = {
        i: (pl.capitalisation(i, d("01/10"), [(LATE, 100)]),) for i in reversed(loans)
    }
    charge = pl.Entry("charge", d("01/06"), "charge:r:L1", (pl.EntryLine("L1", CLAUSE, 1),))
    late = pl.Part("L2", LATE, pl.SCHEDULE, "s", 1, False, (), due_on=d("01/05"), seq=1)
    booked = po._Books({("L2", LATE): {d("01/06"): (late,)}}, {("L1", CLAUSE): (charge,)}, caps)
    named = [("L2", LATE), ("L1", CLAUSE), *((i, CAP) for i in loans)]
    assert po._differ(booked, po._Books()) == po._differ(po._Books(), booked) == named


def test_a_cent_left_of_a_payment_is_said() -> None:
    r = world().replayed(d("01/05"))
    assert (po.money_left(r, 1), po.money_left(r, 0)) == (1, 0)


# -- the gate and the drift (plan §3, §4.5) --------------------------------------------------------


def test_the_calculation_is_the_day_s() -> None:
    w = world()
    with pytest.raises(ValueError, match="not of the day"):
        w.decide(d("15/08"), r=w.replayed(d("14/08")), **STATE)


def test_a_calculation_that_gives_no_figure_is_no_zero() -> None:
    """The seller's terms are not known any more: the replay is blocked as a whole. It counts as no
    calculation: what is booked stays."""
    w = world()
    nights(w, "16/04", "01/05", "01/06")
    learn(w, creditor_terms=None)
    r = w.replayed(d("01/07"))
    assert not r.computable
    assert w.decide(d("01/07"), r=r, **STATE) == po.Decision(None, posted_through=d("01/06"))


def test_books_emptied_since_are_still_brought_forward() -> None:
    """0,07 € of July reversed by an opening of 10/04: no entry left, and the file is still said up
    to date to its last posting date."""
    w = _small()
    nights(w, "01/08")
    learn(w, opening("10/04"))
    nights(w, "15/08")
    assert w.booked() == []
    assert nights(w, "02/09") == po.Decision(None, posted_through=d("01/09"))


def test_no_active_version_posts_nothing() -> None:
    w = world()
    assert w.decide(d("15/08"), **STATE, active=False) == po.Decision(None)


def test_a_version_not_active_stops_the_posting_from_its_first_day() -> None:
    """Everything before that day is booked and corrected; that day is the last date, and no charge
    of that day or later is booked."""
    w = world()
    decision = nights(w, "15/08", gap=d("10/07"))
    # 9 days at 8,25 % on 12 000,00: 244,10… → 24,41
    assert w.series(PENALTY)["2026-07-10"] == 2_441
    assert max(w.series(PENALTY)) == "2026-07-10" == decision.posted_through.isoformat()  # type: ignore[union-attr]
    assert decision.reasons == (po.Reason(po.PROVISIONAL, po.TO_ACTIVATE, since=d("10/07")),)
    # the file's own date falls in it: nothing, the days before our start included
    decision = world().decide(d("15/08"), **STATE, gap=d("15/04"))
    assert decision.plan is None and decision.posted_through is None
    earlier = world().decide(d("15/08"), **STATE, gap=d("01/04"))
    assert earlier.reasons == (po.Reason(po.PROVISIONAL, po.TO_ACTIVATE, since=d("15/04")),)
    # from today, and to come: no reason yet
    assert world().decide(d("15/08"), **STATE, gap=d("15/08")).reasons != ()
    assert world().decide(d("15/08"), **STATE, gap=d("16/08")).reasons == ()
    # the end of the mandate comes first
    w = world()
    nights(w, "15/08", gap=d("10/07"), mandate_end=d("01/07"))
    assert max(w.series(PENALTY)) == "2026-07-01"


def test_a_ledger_that_is_not_what_was_posted_gets_nothing() -> None:
    """A line added, an entry moved to another date with the same total, an entry on a file that
    never had one: nothing is repaired in silence."""
    w = world()
    nights(w, "16/04", "01/05")
    learn(w, opening("20/04"))
    assert w.decide(d("15/08"), **STATE).plan is not None
    moved = list(w.rows)
    [n] = [i for i, r in enumerate(moved) if r.kind == "accrual" and r.day == d("01/05")]
    w.rows = [*moved[:n], replace(moved[n], id="eng:r9:A:1"), *moved[n + 1 :]]
    decision = w.decide(d("15/08"), **STATE)
    assert decision.plan is None and set(reasons(decision)) == {po.LEDGER_DRIFT}
    w.rows = moved[:n] + moved[n + 1 :]
    assert w.decide(d("15/08"), **STATE).plan is None
    fresh = world()
    fresh.rows.append(moved[n])
    assert set(reasons(fresh.decide(d("15/08"), **STATE))) == {po.LEDGER_DRIFT}


def test_what_a_posting_leaves_is_named_by_its_keys() -> None:
    """How many entries, their sum on the receivables, the sha256 of their keys, sorted: worked out
    here with the standard library, for the database's own check to agree with."""
    assert po.posted(()) == po.Posted(0, 0, "")
    w = world()
    nights(w, "01/05")
    keys = sorted(b.idempotency_key for b in w.live())
    assert keys == ["eng:r1:A:1", "eng:r1:A:2", "eng:r1:A:3"]
    digest = hashlib.sha256(b"eng:r1:A:1\neng:r1:A:2\neng:r1:A:3").hexdigest()
    assert po.posted(reversed(w.live())) == po.Posted(3, 7_494 + 4_000, digest) == w.posted
    # until the ledger gives its own, an entry goes by its key: a later plan names it so
    plan = w.decide(d("01/06"), **STATE).plan
    assert plan is not None
    after = po.apply(w.live(), plan, run_id="r2", account_id="A")
    assert (
        [b.entry.id for b in after] == [*keys, "eng:r2:A:1"] == [b.idempotency_key for b in after]
    )


# -- the comparison, the parts (plan §2.2, §4.2) ---------------------------------------------------


def _small(principal: int = 1_000) -> World:
    """10,00 € late since 02/06, from our start on 15/04."""
    facts, pack, book = case("example-3.d1")
    item = replace(facts.items[0], due_date=d("30/06"))
    delta = f.Delta(item.id, PRINCIPAL, facts.servicing_start, principal)
    return World(replace(facts, items=(item,), deltas=(delta,)), [pack], book)


def test_an_ordinary_plan_carries_the_calculation_s_own_version() -> None:
    w = world()
    for day in ("16/04", "01/05"):
        decision = nights(w, day)
        assert decision.plan is not None and decision.plan.calculated


def test_a_plan_is_posted_in_date_order() -> None:
    """An invoice late in June, read before one late in April: the keys are numbered by date; two
    charges of one day by what they are."""
    facts, pack, book = case("example-3.d1")
    start = facts.servicing_start
    facts = replace(
        facts,
        items=(f.Item("F-1", "invoice", due_date=d("01/06")), *facts.items),
        deltas=(f.Delta("F-1", PRINCIPAL, start, 60_000), *facts.deltas),
    )
    w = World(facts, [pack], book)
    nights(w, "16/04")
    learn(w, holds=(f.Hold("H", "dispute", d("20/04")),))  # the €40 goes: the floor is looked at
    decision = nights(w, "02/07")
    assert decision.plan is not None
    dates_ = [x.entry.date for x in decision.plan.postings]
    assert dates_ == [d("01/05"), d("01/06"), d("01/07")]
    flat = [
        pl.Entry("charge", d("02/06"), f"charge:flat:{i}", (pl.EntryLine(i, FLAT, 4_000),))
        for i in ("F-1", "F-2")
    ]
    for wanted in (flat, flat[::-1]):
        plan = po.compare(wanted, (), calculated=True)
        assert plan is not None and [x.entry for x in plan.postings] == flat


def test_what_goes_is_reversed_the_latest_first_whatever_night_booked_it() -> None:
    """Row 1's file, then a judge's delay of 05/05 to 10/05 learnt on 02/08: the entry of 01/06 is
    booked again that night, under a later key than those of 01/07 and 01/08. An opening of 20/04
    takes the four of them back, the latest first."""
    w = world()
    nights(w, "16/04", "01/05", "01/06", "01/07", "01/08")
    learn(w, _delay("05/05", "10/05"))
    nights(w, "02/08")
    keys = {b.entry.date: b.idempotency_key for b in w.live() if b.entry.kind == "accrual"}
    assert keys[d("01/06")] > keys[d("01/08")] > keys[d("01/07")]
    learn(w, opening("20/04"))
    decision = nights(w, "03/08")
    assert decision.plan is not None
    gone = [b.entry.date for b in decision.plan.reversals]
    assert gone == [d(x) for x in ("01/08", "01/07", "01/06", "01/05")]


def _the_other_way_round(w: World) -> po.Ledger:
    """The ledger with its entries, the parts of each, and what others wrote, in the other order."""
    given = w.ledger()
    entries = tuple(
        po.Booked(replace(b.entry, parts=tuple(reversed(b.entry.parts))), b.idempotency_key)
        for b in reversed(given.entries)
    )
    return replace(given, entries=entries, moves=tuple(reversed(given.moves)))


def _two_years() -> World:
    """Golden example-2.d1 to November 2027, 10 000,00 € paid on 03/11/2026: two years capitalised,
    1 476,81, and 796,08 for the 332 days since the payment."""
    w = world("example-2.d1")
    w = World(w.facts, w.packs, carried_to(w.book.rows, d("31/01/28")))
    w.night(d("02/11"), **LONG_CLOSES)
    w._add(Row("P0", "payment", d("03/11"), ((w.facts.items[0].id, PRINCIPAL, -1_000_000),)))
    w.night(d("02/11/27"), **LONG_CLOSES)
    assert w.series(CAP) == {"2026-10-01": 147_681, "2027-10-01": 79_608}
    return w


def test_the_order_the_loader_gives_the_entries_in_changes_nothing() -> None:
    """Without a calculation, a delay of three months in the second year: the second capitalisation
    goes, short of what the first left it. With one, both moved to 16/10 at 2 points: each takes the
    place of its own. Two payments split otherwise are named in one order."""
    short = _two_years()
    learn(short, _delay("01/03/27", "31/05/27"))
    moved = _two_years()
    item = moved.facts.items[0].id
    moved._add(Row("P1", "payment", d("02/11/27"), ((item, LATE, -moved.balance(LATE)),)))
    _moved_to_16_october(moved)
    paid = _paid_then_delayed()
    paid._add(Row("P2", "payment", d("01/08"), (("F-2026-118", PRINCIPAL, -1_000),)))
    files: tuple[tuple[World, str, dict[str, Any]], ...] = (
        (short, "05/11/27", {"blocked": True, **LONG_CLOSES}),
        (moved, "05/11/27", LONG_CLOSES),
        (paid, "15/08", STATE),
        (paid, "15/08", {"blocked": True, **STATE}),
    )
    for w, day, state in files:
        given = w.decide(d(day), **state)
        turned = w.decide(d(day), **state, ledger=_the_other_way_round(w))
        assert repr(turned.reasons) == repr(given.reasons) and turned.targets == given.targets
        assert given.plan is not None and turned.plan is not None
        gone, back = ([b.entry.id for b in x.reversals] for x in (given.plan, turned.plan))
        assert gone == back
        new, again = ([x.entry for x in y.postings] for y in (given.plan, turned.plan))
        assert new == again
    plan = short.decide(d("05/11/27"), blocked=True, **LONG_CLOSES).plan
    assert plan is not None
    caps = [b.entry.date for b in plan.reversals if b.entry.kind == "capitalisation"]
    assert caps == [d("01/10/27")]
    said = paid.decide(d("15/08"), **STATE).reasons
    assert [x.cash_ids for x in said if x.cash_ids] == [("P1", "P2")]


def test_of_two_live_entries_alike_one_alone_answers_the_wanted_one() -> None:
    """The same interest booked twice: one goes, the one of the later key, in whatever order they
    are read."""
    entry = pl.accrual(d("01/07"), [_part()])
    twice = [po.Booked(replace(entry, id=key), key) for key in ("K1", "K2")]
    for live in (twice, twice[::-1]):
        plan = po.compare([entry], live, calculated=True)
        assert plan == po.Plan((twice[1],), ())


def test_the_entries_of_one_day_are_ordered_by_what_they_are() -> None:
    """The interest, the charges, the capitalisation that moves the interest; the payments after
    every entry of the engine's, whatever the day."""
    day, line = d("01/10"), (pl.EntryLine("L", CLAUSE, 1),)
    entries = [
        pl.accrual(day, [_part()]),
        pl.Entry("charge", day, "charge:clause:L", line),
        pl.capitalisation("L", day, [(LATE, 1)]),
        pl.Entry("accrual", d("02/10"), "accrual", line),
        pl.Entry("return", d("01/08"), "return:O", line),
        pl.Entry("allocation", d("01/09"), "allocation:P", line),
    ]
    assert sorted(entries[::-1], key=pl.entry_order) == entries


def test_the_parts_of_an_entry_are_ordered_by_receivable_then_day() -> None:
    """Whatever the order they come in: the loan, the component, the first day booked, then the
    kind, the instalment and the rule."""

    def due(item: str, component: str, day: str, seq: int, rule: str = "r") -> pl.Part:
        return pl.Part(item, component, pl.SCHEDULE, rule, 1, False, (), due_on=d(day), seq=seq)

    run_ = replace(due("L1", LATE, "01/03", 1), kind=pl.INTEREST, due_on=None, seq=None)
    parts = (
        due("L1", CONTRACT, "01/09", 1),
        due("L1", LATE, "01/02", 9),
        replace(run_, posted_from=d("01/03")),
        due("L1", LATE, "01/03", 1),
        due("L1", LATE, "01/03", 2, "a"),
        due("L1", LATE, "01/03", 2, "b"),
        due("L2", CONTRACT, "01/01", 1),
    )
    assert pl.accrual(d("01/10"), parts[::-1]).parts == parts


def test_an_entry_is_the_same_whatever_the_order_of_its_parts() -> None:
    """Read back in any order; each part with its own receivable, each entry at its own date."""
    w = world("pack-two-loans-indemnity")
    first, second = (i.id for i in w.facts.items)
    w.night(date(2025, 12, 1), closes=LOANS_CLOSES["closes"])
    live = next(b for b in w.live() if len({x.item_id for x in b.entry.parts}) == 2)
    parts = live.entry.parts
    turned = replace(live, entry=replace(live.entry, parts=parts[::-1]))
    assert po.compare([live.entry], [turned], calculated=True) is None
    # two parts of one amount, the base of each given to the other's loan
    [one, two] = [next(x for x in parts if x.item_id == i) for i in (first, second)]
    even = [replace(one, amount_minor=100), replace(two, amount_minor=100)]
    swapped = [replace(even[0], item_id=second), replace(even[1], item_id=first)]
    entry, other = pl.accrual(live.entry.date, even), pl.accrual(live.entry.date, swapped)
    assert entry.lines == other.lines
    assert po.compare([other], [replace(live, entry=entry)], calculated=True) is not None
    # a part twice is not that part and another
    twice, once = [one, one], [one, replace(one, rule_id="another")]
    entry, other = pl.accrual(live.entry.date, twice), pl.accrual(live.entry.date, once)
    assert po.compare([entry], [replace(live, entry=other)], calculated=True) is not None
    # one capitalisation's lines, a year apart
    [cap] = [
        b.entry for b in _capitalised("01/08", "01/11").live() if b.entry.kind == "capitalisation"
    ]
    assert not po._same(cap, replace(cap, date=d("01/10/27")))


def test_equal_cents_with_other_days_are_posted_again() -> None:
    """10,00 € at 8,25 % hold 0,07 on 01/08 for 31 days (7,006…), and still 0,07 for the 30 days
    before an opening of 31/07 (6,78…): the line is the same, its days are not, and the part would
    keep a day of the stop."""
    w = _small()
    nights(w, "01/08")
    [before] = [b.entry for b in w.live() if b.entry.kind == "accrual"]
    learn(w, opening("31/07"))
    decision = nights(w, "15/08")
    assert changes(decision) == ({"2026-08-01 accrual": 7}, {"2026-08-01 accrual": 7})
    [after] = [b.entry for b in w.live() if b.entry.kind == "accrual"]
    assert before.lines == after.lines
    assert [(p.posted_from, p.posted_to, p.days) for p in (*before.parts, *after.parts)] == [
        (d("01/07"), d("01/08"), 31),
        (d("01/07"), d("31/07"), 30),
    ]
    # as many days, but not the same: due a day later, the opening voided
    void = f.Event("V", "collective_proceeding_opened", d("31/07"), voids="OPEN-31/07")
    learn(w, void, items=(replace(w.facts.items[0], due_date=d("01/07")),))
    decision = nights(w, "16/08")
    assert changes(decision)[1]["2026-08-01 accrual"] == 7
    [last] = [b.entry for b in w.live() if b.entry.kind == "accrual"]
    assert [(p.posted_from, p.posted_to, p.days) for p in last.parts] == [
        (d("02/07"), d("01/08"), 30)
    ]


def test_the_same_line_with_another_explanation_is_posted_again() -> None:
    """The amounts do not move, what explains them does: the base (10,01 € for 10,00), the rule's
    name, an instalment's date, the way the days are counted, and `kept`, which the ledger's guard
    on the stops reads."""

    def again(w: World, day: str, component: str, **state: Any) -> tuple[list[pl.Part], int]:
        before = w.series(component)
        decision = w.night(d(day), **state)
        gone, back = changes(decision)
        assert gone == back and gone and w.series(component) == before
        assert w.night(d(day), **state).plan is None
        parts = [p for b in w.live() for p in b.entry.parts if p.component == component]
        return parts, len(gone)

    w = _small()
    nights(w, "01/08")
    w.correct(d("15/04"), ("F-2026-118", PRINCIPAL, 1))
    assert [p.base_minor for p in again(w, "01/08", PENALTY, **STATE)[0]] == [1_001]
    name = f"{B2B}/2019-04-26.r1.yaml"
    text = (rule_packs.RULE_PACKS / name).read_text(encoding="utf-8")
    renamed = packs.parse_text(
        text.replace("- id: penalties\n", "- id: late_fees\n"),
        name,
        schema=rule_packs.schema(),
        open_questions=rule_packs.open_questions(),
    )
    w.packs = [renamed]
    assert [p.rule_id for p in again(w, "01/08", PENALTY, **STATE)[0]] == ["late_fees"]
    # a loan on its schedule: an instalment due a day later, then a sauvegarde that keeps it due
    w = world(SCHEDULED)
    closes = {"closes": (date(2025, 10, 1), date(2025, 11, 1), date(2025, 12, 1), d("01/01"))}
    w.night(d("01/01"), **closes)
    later = [
        replace(x, due_date=date(2025, 12, 11)) if x.due_date == date(2025, 12, 10) else x
        for x in w.facts.schedule
    ]
    learn(w, schedule=tuple(later))
    parts, entries = again(w, "02/01", CONTRACT, **closes)
    assert entries == 1 and [p.due_on for p in parts][-1] == date(2025, 12, 11)
    learn(w, opening("20/11/25"))
    parts, entries = again(w, "03/01", CONTRACT, **closes)
    assert entries == 1 and [p.kept for p in parts] == [False, False, False, True]
    # its late interest counted over 365 days by the contract, as the calendar year of 2026 is
    w = _capitalised("02/08")
    learn(w, contract_terms={**w.facts.contract_terms, "day_count": "ACT/365F"})
    parts, _entries = again(w, "03/08", LATE, **CAP_CLOSES)
    assert {p.day_count for p in parts} == {"ACT/365F"}


def test_another_rate_or_another_instalment_number_is_posted_again() -> None:
    """10,00 € for 31 days: 7,006 cents at 8,25 %, 6,98 at 8,22 %, the same 0,07 at another rate. An
    instalment renumbered."""
    w = _small()
    nights(w, "01/08")
    before = w.series(PENALTY)
    legal = "legal_rate_other"
    w.book = RateBook(
        [
            replace(x, micro=2_740_000) if x.index == legal and x.valid_from == d("01/07") else x
            for x in w.book.rows
        ]
    )
    nights(w, "01/08")
    assert w.series(PENALTY) == before
    assert [p.rate_micro for b in w.live() for p in b.entry.parts] == [8_220_000]
    w = world(SCHEDULED)
    closes = {"closes": (date(2025, 10, 1), date(2025, 11, 1), d("01/01"))}
    w.night(d("01/01"), **closes)
    before = w.series(CONTRACT)
    learn(w, schedule=tuple(replace(x, seq=x.seq + 100) for x in w.facts.schedule))
    w.night(d("02/01"), **closes)
    assert w.series(CONTRACT) == before
    assert min(p.seq or 0 for b in w.live() for p in b.entry.parts) == 139


def test_each_field_a_part_is_compared_on_counts_alone() -> None:
    """One line, 77,52 of June in one entry: the same part with one field changed is another one,
    whichever of these it is; two parts for the line are not one. What says where the part stands
    in its segment, or where its rate comes from, changes nothing."""
    part = _part()
    entry = pl.accrual(d("01/07"), [part])

    def same(*parts: pl.Part, day: str = "01/07") -> bool:
        booked = pl.accrual(d(day), parts)
        return po.compare([entry], [po.Booked(booked, "K")], calculated=True) is None

    assert same(part)
    counted: dict[str, Any] = {
        "kind": pl.SCHEDULE,
        "rule_id": "another",
        "kept": True,
        "posted_from": d("02/06"),
        "posted_to": d("30/06"),
        "days": 29,
        "day_count": "ACT/360",
        "basis": 360,
        "base_minor": 1_200_001,
        "rate_micro": 7_860_001,
        "due_on": d("01/07"),
        "seq": 1,
    }
    for name, value in counted.items():
        assert not same(replace(part, **{name: value})), name
    apart: dict[str, Any] = {
        "seg_from": d("03/04"),
        "seg_to": d("01/07"),
        "cum_minor": 23_258,
        "rate_rows": ("R",),
        "refs": ("r",),
        "carried_from": "E",
    }
    for name, value in apart.items():
        assert same(replace(part, **{name: value})), name
    compared = {"item_id", "component", "amount_minor"}  # with the line, or on two parts below
    assert {*counted, *apart, *compared} == {x.name for x in fields(pl.Part)}
    halves = [replace(part, amount_minor=x, seq=n) for n, x in enumerate((3_876, 3_876))]
    assert not same(*halves)
    other = [
        replace(x, amount_minor=x.amount_minor + n) for n, x in zip((1, -1), halves, strict=True)
    ]
    entry = pl.accrual(d("01/07"), halves)
    assert same(*halves) and not same(*other)
    two = [part, replace(part, component=LATE)]
    entry = pl.accrual(d("01/07"), [replace(two[0], seq=1), replace(two[1], seq=2)])
    assert not same(replace(two[0], seq=2), replace(two[1], seq=1))


def test_a_cent_counts() -> None:
    """Of a charge, or of the interest a capitalisation moves."""
    cent = pl.Entry("charge", d("01/06"), "charge:r:I", (pl.EntryLine("I", FLAT, 1),))
    moved = pl.capitalisation("I", d("01/06"), [(LATE, 1), (CONTRACT, 2)])
    assert po._total([cent, moved]) == 1 + 3
    assert po._takes(moved) == {LATE: 1, CONTRACT: 2}


def test_a_part_worth_zero_waits_for_the_next() -> None:
    """1,00 € at 8,25 %: 0,70 cent in July, 1,40 to 01/09, 2,08 to 01/10. The first cent is rounded
    up on 01/08; nothing on 01/09; the part of 01/10 goes back to 01/08."""
    w = _small(100)
    nights(w, "01/08", "01/09", "01/10")
    parts = [(b.entry.date, p) for b in w.live() for p in b.entry.parts]
    assert [
        (day, p.posted_from, p.posted_to, p.days, p.amount_minor, p.cum_minor) for day, p in parts
    ] == [
        (d("01/08"), d("01/07"), d("01/08"), 31, 1, 1),
        (d("01/10"), d("01/08"), d("01/10"), 61, 1, 2),
    ]


def test_a_part_says_what_it_books() -> None:
    w = paid_in_june()
    [july] = [b.entry for b in w.live() if b.entry.date == d("01/07")]
    [part] = july.parts
    rate = part.rate_rows
    assert part == pl.Part(
        item_id="F-2026-118",
        component=PENALTY,
        kind=pl.INTEREST,
        rule_id="penalties",
        amount_minor=2_492,
        kept=False,
        refs=part.refs,
        seg_from=d("15/06"),
        seg_to=None,  # it ends on the calculation date: the engine cuts it there every day
        posted_from=d("15/06"),
        posted_to=d("01/07"),
        base_minor=723_122,
        rate_micro=7_860_000,
        rate_rows=rate,
        day_count="calendar",
        basis=365,
        days=16,
        cum_minor=2_492,
    )
    assert part.refs and len(rate) == 1
    # the segment of the days before the payment: running on 01/06, ended when 15/06 was booked
    ends = {b.entry.date: p.seg_to for b in w.live() for p in b.entry.parts}
    assert (ends[d("01/06")], ends[d("15/06")]) == (None, d("15/06"))
    # booked in one night, its end known all along: it still ran on 01/06
    w = world()
    w.pay("P1", d("15/06"), 500_000)
    nights(w, "01/08")
    ends = {b.entry.date: p.seg_to for b in w.live() for p in b.entry.parts}
    assert (ends[d("01/06")], ends[d("15/06")]) == (None, d("15/06"))
    # ended between two entries, by the rate of 01/07: the next one says its day, not its own
    w = world()
    w.night(d("16/07"), closes=(d("15/06"), d("15/07")))
    [last] = [b.entry for b in w.live() if b.entry.date == d("15/07")]
    assert [(p.posted_from, p.posted_to, p.seg_to) for p in last.parts] == [
        (d("15/06"), d("01/07"), d("01/07")),
        (d("01/07"), d("15/07"), None),
    ]


def test_schedule_interest_due_on_the_close_is_in_it() -> None:
    """« au JJ/MM » as the card's: the instalment due on the 1st is in the close of the 1st, with no
    day nor rate; the day before, it is not."""
    facts, pack, book = case(SCHEDULED)
    lines = tuple(
        replace(x, due_date=x.due_date.replace(day=1)) for x in facts.schedule if x.seq >= 39
    )
    for close, booked in ((date(2025, 10, 1), 13_392), (date(2025, 9, 30), 6_846)):
        w = World(replace(facts, schedule=lines), [pack], book)
        w.night(date(2025, 10, 2), closes=(close,))
        assert sum(w.series(CONTRACT).values()) == booked
        parts = [p for b in w.live() for p in b.entry.parts]
        assert {p.kind for p in parts} == {pl.SCHEDULE}
        assert parts[0] == pl.Part(
            item_id=facts.items[0].id,
            component=CONTRACT,
            kind=pl.SCHEDULE,
            rule_id="schedule_interest",
            amount_minor=6_846,
            kept=False,
            refs=parts[0].refs,
            due_on=date(2025, 9, 1),
            seq=39,
        )


def test_an_instalment_without_interest_books_nothing() -> None:
    facts, pack, book = case(SCHEDULED)
    lines = tuple(replace(x, interest_minor=0) for x in facts.schedule)
    w = World(replace(facts, schedule=lines), [pack], book)
    closes = (date(2025, 12, 1), d("01/01"))
    assert w.night(d("01/01"), closes=closes) == po.Decision(None)
    # one of a cent books it
    learn(
        w,
        schedule=tuple(
            replace(x, interest_minor=int(x.due_date == date(2025, 9, 10))) for x in lines
        ),
    )
    w.night(d("01/01"), closes=closes)
    assert w.series(CONTRACT) == {"2025-12-01": 1}


def test_a_correction_s_date_adds_no_accrual() -> None:
    """A credit note is no payment: the interest of the days before it waits for the next date."""
    w = world()
    nights(w, "16/04", "01/05")
    w.correct(d("10/05"), ("F-2026-118", PRINCIPAL, -100_000))
    nights(w, "20/05")
    assert list(w.series(PENALTY)) == ["2026-04-15", "2026-05-01"]


def test_a_charge_date_adds_no_accrual() -> None:
    """Row 1's file with an invoice late on 02/06: its €40 that day, no accrual."""
    w = _two_invoices()
    nights(w, "15/06")
    assert [x[:2] for x in w.booked()] == [
        ("2026-04-15", "accrual"),
        ("2026-04-15", "charge"),
        ("2026-05-01", "accrual"),
        ("2026-06-01", "accrual"),
        ("2026-06-02", "charge"),
    ]


def test_a_superseded_rate_row_with_the_same_value_plans_nothing() -> None:
    w = paid_in_june()
    rows = [
        replace(r, id=f"{r.id}-r2", revision=r.revision + 1, supersedes_id=r.id)  # type: ignore[arg-type]
        for r in w.book.rows
        if r.revision == 1
    ]
    before = w.replayed(d("01/08"))
    w.book = RateBook([*w.book.rows, *rows])
    after = w.replayed(d("01/08"))
    assert before.inputs_hash != after.inputs_hash
    assert {x.rate_rows for x in before.lines} != {x.rate_rows for x in after.lines}
    assert w.decide(d("01/08"), **STATE).plan is None


def test_a_line_reversed_for_one_item_carries_the_other() -> None:
    """Two invoices, a payment of 260,00 € on 01/07 that took of the interest booked, then an
    opening of 20/05: the entries hold both invoices. Those of the first are kept to what the
    payment took; the part carried on keeps its days, and names the entry it comes from."""
    w = _two_invoices()
    nights(w, "16/04", "01/05", "01/06", "01/07")
    w.pay("P1", d("01/07"), 26_000)  # 232,57 of penalties on the first, then 27,43 of its €40
    learn(w, opening("20/05"))
    old = {b.entry.date: b.entry for b in w.live() if b.entry.kind == "accrual"}
    decision = nights(w, "02/07")
    gone, back = changes(decision)
    # the second invoice's 3,75 goes with its days; the first's 77,52 is carried on whole
    assert gone["2026-07-01 accrual"] == 7_752 + 375 and back["2026-07-01 accrual"] == 7_752
    [july] = [b.entry for b in w.live() if b.entry.date == d("01/07") and b.entry.parts]
    [mine] = july.parts
    [source] = [p for p in old[d("01/07")].parts if p.item_id == mine.item_id]
    assert mine == replace(source, carried_from=old[d("01/07")].id)
    # June's entry holds the first alone: untouched, its part carried from nowhere
    [june] = [b.entry for b in w.live() if b.entry.date == d("01/06") and b.entry.parts]
    assert june == old[d("01/06")]
    waits = {(x.item_id, x.component): x.amount_minor for x in decision.reasons if x.amount_minor}
    # 232,57 - 124,04; the €40 of the second, never due: 02/06 is after the opening, and not paid
    assert waits == {("F-2026-118", PENALTY): 23_257 - 12_404}


def test_a_carried_part_cut_keeps_its_days() -> None:
    """Row 8's direct payment: 17,43 of the 84,08 of July stay, its latest days first given back:
    the amount is cut, the days are not, and the segment holds what is booked."""
    w = world()
    nights(w, "16/04", "01/05", "01/06", "01/07", "01/08")
    w.pay("DP", d("01/08"), 25_000, kind="direct_payment")
    [old] = [b.entry for b in w.live() if b.entry.date == d("01/08")]
    learn(w, opening("10/06"))
    nights(w, "15/08")
    [new] = [b.entry for b in w.live() if b.entry.date == d("01/08")]
    [part] = new.parts
    assert part == replace(old.parts[0], amount_minor=1_743, cum_minor=1_743, carried_from=old.id)


def test_a_carried_part_cut_by_a_stop_carries_nothing_any_more() -> None:
    """No calculation: a delay on the second invoice posts June's entry again, the first one's part
    carried on as it was. An opening of 20/06 then cuts that part: what is left has other days, and
    names no entry (the ledger's guard compares the days)."""
    w = _two_invoices()
    nights(w, "16/04", "01/05", "01/06", "01/07")
    first, second = (i.id for i in w.facts.items)

    def june() -> pl.Part:
        [entry] = [b.entry for b in w.live() if b.entry.date == d("01/07") and b.entry.parts]
        [part] = [p for p in entry.parts if p.item_id == first]
        return part

    learn(w, _delay("05/06", "10/06", second))
    nights(w, "02/07", blocked=True)
    assert june().carried_from != ""
    learn(w, opening("20/06"))
    nights(w, "03/07", blocked=True)
    part = june()
    assert (part.posted_from, part.posted_to, part.carried_from) == (d("01/06"), d("20/06"), "")


def test_where_payments_hold_as_much_as_is_lawful_the_lawful_days_are_booked() -> None:
    """Two invoices, 0,07 € of July on the first, paid; an opening of 31/07: 30 days are worth the
    same 0,07. The part is the calculation's, without the day of the stop, not the one carried."""
    w = _small()
    second = f.Item("F-2", "invoice", due_date=d("30/06"))
    owed = f.Delta("F-2", PRINCIPAL, w.facts.servicing_start, 1_200_000)
    w = World(
        replace(w.facts, items=(*w.facts.items, second), deltas=(*w.facts.deltas, owed)),
        w.packs,
        w.book,
    )
    nights(w, "01/08")
    w._add(Row("P1", "payment", d("01/08"), (("F-2026-118", PENALTY, -7),)))
    learn(w, opening("31/07"))
    nights(w, "15/08")
    [part] = [p for b in w.live() for p in b.entry.parts if p.item_id == "F-2026-118"]
    assert (part.posted_to, part.amount_minor, part.carried_from) == (d("31/07"), 7, "")


def test_a_payment_holds_a_charge_from_its_own_day_only() -> None:
    """Ops take 10,00 € off the €40 on 20/04, before any payment; one of 500,00 € on 01/06 takes the
    rest. The invoice is found due on 09/05 only: the €40 moves to 10/05, though ops had credited
    it before that day: the ledger looks from the first payment on."""
    w = world()
    nights(w, "16/04", "01/05")
    w.correct(d("20/04"), ("F-2026-118", FLAT, -1_000))
    w.pay("P1", d("01/06"), 50_000)
    learn(w, items=(replace(w.facts.items[0], due_date=d("09/05")),))
    nights(w, "02/06")
    assert w.series(FLAT) == {"2026-05-10": 4_000}


def test_a_floored_file_plans_nothing_twice() -> None:
    w = paid_in_june()
    learn(w, opening("20/05"))
    assert nights(w, "15/08").plan is not None
    for day in ("15/08", "16/08", "01/09", "02/10"):
        decision = nights(w, day)
        assert decision.plan is None, day
        assert reasons(decision)[po.ALREADY_PAID] == 3_101


def test_the_floor_takes_the_oldest_days_first() -> None:
    """Payments hold 130 where 60 are to book: the 100 booked on 01/02, whose 30 are lawful, stay,
    then the 30 of the next date. The figure to book goes past them on 01/04: only what is above is
    booked, off the oldest days of that date."""

    def part(day: str, to: str, amount: int, cum: int) -> pl.Part:
        return pl.Part(
            "I",
            PENALTY,
            pl.INTEREST,
            "r",
            amount,
            False,
            (),
            seg_from=d("01/01"),
            posted_from=d(day),
            posted_to=d(to),
            base_minor=1,
            rate_micro=1,
            day_count="calendar",
            basis=365,
            days=1,
            cum_minor=cum,
        )

    live: po.Curve = {
        d("01/02"): (part("01/01", "01/02", 100, 100),),
        d("01/03"): (part("01/02", "01/03", 60, 160), part("15/02", "01/03", 40, 200)),
    }
    target = {
        d("01/02"): (part("01/01", "01/02", 30, 30),),
        d("01/03"): (part("01/02", "01/03", 30, 60),),
        d("01/04"): (part("01/03", "01/04", 90, 150), part("10/03", "01/04", 50, 200)),
    }
    kept = po.floor(target, live, [(130, 70)])
    amounts = {
        p.isoformat(): [(x.posted_from, x.amount_minor, x.cum_minor) for x in v]
        for p, v in kept.items()
    }
    assert amounts == {
        "2026-02-01": [(d("01/01"), 100, 100)],
        "2026-03-01": [(d("01/02"), 30, 60)],  # the target's: no more is held above it than before
        "2026-04-01": [(d("01/03"), 20, 150), (d("10/03"), 50, 200)],  # 90 less the 70 held above
    }
    assert {x.carried_from for x in kept[d("01/04")]} == {""}  # the calculation's, cut or not
    assert po.floor(target, live, ()) == target
    # what the target already holds is taken off the oldest days of the live part
    ahead = po.floor({d("01/02"): (part("01/01", "01/02", 120, 120),)}, live, [(180, 60)])
    assert [(x.posted_from, x.amount_minor, x.cum_minor) for x in ahead[d("01/03")]] == [
        (d("01/02"), 40, 160),
        (d("15/02"), 20, 180),
    ]

    def said(kept: po.Curve) -> dict[str, list[tuple[date | None, int]]]:
        return {
            p.isoformat(): [(x.posted_from, x.amount_minor) for x in v] for p, v in kept.items()
        }

    # a cent of the next date is a cent; without it, that date holds nothing
    assert said(po.floor({}, live, [(101, 101)])) == {
        "2026-02-01": [(d("01/01"), 100)],
        "2026-03-01": [(d("01/02"), 1)],
    }
    assert list(po.floor({}, live, [(100, 100)])) == [d("01/02")]
    # held for 5 more than was lawful: at no date do the books hold more than 5 above the target.
    # They are on the oldest entry, the target's own days after it, less them once it has caught up
    assert said(po.floor(target, live, [(65, 5)])) == {
        "2026-02-01": [(d("01/01"), 35)],
        "2026-03-01": [(d("01/02"), 30)],
        "2026-04-01": [(d("01/03"), 85), (d("10/03"), 50)],
    }
    # two payments: each keeps what it lacks, and no more than it took
    assert said(po.floor(target, live, [(65, 5), (50, 20)])) == {
        "2026-02-01": [(d("01/01"), 50)],
        "2026-03-01": [(d("01/02"), 15)],
        "2026-04-01": [(d("01/03"), 85), (d("10/03"), 50)],
    }


def test_the_floor_reads_the_parts_of_an_entry_oldest_first_whatever_their_order() -> None:
    def part(day: str, seq: int) -> pl.Part:
        return pl.Part("I", CONTRACT, pl.SCHEDULE, "s", 50, False, (), due_on=d(day), seq=seq)

    old, late, day = part("10/01", 1), part("10/02", 2), d("01/03")
    kept = po.floor({}, {day: (late, old)}, [(60, 60)], lambda _x: "E")
    assert kept == {day: (old, replace(late, amount_minor=10, carried_from="E"))}
    first = replace(old, kind=pl.INTEREST, due_on=None, seq=None, posted_from=d("01/01"))
    after = replace(first, posted_from=d("01/02"))
    kept = po.floor({}, {day: (after, first)}, [(60, 60)])
    assert [(x.posted_from, x.amount_minor) for x in kept[day]] == [
        (d("01/01"), 50),
        (d("01/02"), 10),
    ]
    # a part taken whole is the one that was given, with the entry it names
    named = replace(old, carried_from="B")
    [same] = po.floor({day: (named,)}, {}, [(60, 10)])[day]
    assert same is named


def test_what_payments_ever_held() -> None:
    """From the first credit by a payment, whatever its kind and its fate."""

    def move(day: str, amount: int, cash: str = "", *, back: bool = False) -> po.Move:
        return po.Move("I", PENALTY, d(day), amount, cash, back)

    def held(
        moves: Sequence[po.Move],
        capitalised: Sequence[tuple[date, int]] = (),
        since: date | None = None,
    ) -> int:
        """H where nothing is to book: what is held is what is missing, one figure."""
        pairs = po.held(moves, capitalised, since)
        assert all(took == short for took, short in pairs) and len(pairs) <= 1
        return pairs[0][0] if pairs else 0

    taken = move("10/05", -100)  # by ops
    assert held(()) == 0
    # a correction alone is no payment
    assert held([move("01/05", -500)]) == 0
    assert held([move("01/05", -500, "P")]) == 500
    # returned since: it counts between its date and its return, not at all on one day
    assert held([move("01/05", -500, "P"), move("10/05", 500, "P", back=True)]) == 500
    assert held([move("01/05", -500, "P"), move("01/05", 500, "P", back=True)]) == 0
    # the highest, not the sum: the first was returned before the second came
    both = [move("01/05", -500, "P"), move("10/05", 500, "P", back=True), move("11/05", -300, "Q")]
    assert held(both) == 500
    # a gesture of ops counts with the payments: the receivable must hold both
    assert held([move("01/05", -500, "P"), move("02/05", -100)]) == 600
    assert held([move("01/04", 200), move("01/05", -500, "P")]) == 300
    # a capitalisation kept is a credit too; one reversed since opens the period, and takes nothing
    assert held([move("01/06", -100, "P")], [(d("01/05"), 400)]) == 500
    assert held([], since=d("01/05")) == 0
    assert held([move("01/06", -100)], since=d("01/05")) == 100
    assert held([move("01/04", -100), move("02/04", 60)], since=d("01/05")) == 40
    # against a figure to book: only the days it does not cover count, each with what is missing
    due = pl.Part("I", PENALTY, pl.SCHEDULE, "s", 400, False, (), due_on=d("01/05"), seq=1)
    target: po.Curve = {d("01/05"): (due,), d("01/06"): (replace(due, amount_minor=200),)}
    paid = [move("01/05", -400, "P")]
    assert po.held(paid, target=target) == ()  # to the cent
    paid = [move("01/05", -390, "P"), move("10/05", -40, "Q"), move("01/06", -100, "R")]
    assert po.held(paid, target=target) == ((430, 30),)  # 530 on 01/06 are covered
    # one that took more, and lacks less, does not replace one that took less and lacks more
    paid = [move("01/05", -450, "P"), move("01/06", -160, "Q")]
    assert po.held(paid, target=target) == ((610, 10), (450, 50))
    paid = [move("01/05", -410, "P"), move("01/06", -300, "Q")]
    assert po.held(paid, target=target) == ((710, 110),)
    paid = [move("01/05", -450, "P"), move("01/06", -200, "Q")]
    assert po.held(paid, target=target) == ((650, 50),)  # what lacks as much and took less neither
    paid = [move("01/05", -430, "P"), move("10/05", -20, "Q"), move("01/06", -160, "R")]
    assert po.held(paid, target=target) == ((610, 10), (450, 50))  # nor the 430, lacking 30
    # one cent opens the period; what a payment or its return adds does not
    assert held([move("01/05", -1, "P"), move("02/05", 1, "P", back=True), taken]) == 100
    assert held([move("01/05", 50, "N"), taken]) == 0
    assert held([move("01/05", 50, "N"), move("02/05", -50, "N", back=True), taken]) == 0


# -- the stops without a calculation (plan §2.4 row 8, §4.3) ---------------------------------------


def _part(**changed: Any) -> pl.Part:
    """77,52 of June: 12 000,00 € at 7,86 %, a segment from 02/04 that holds 232,57 on 01/07."""
    w = world()
    nights(w, "01/06", "01/07")
    [july] = [b.entry for b in w.live() if b.entry.date == d("01/07")]
    [part] = july.parts
    assert (part.amount_minor, part.cum_minor) == (7_752, 23_257)
    return replace(part, **changed)


def _cut(part: pl.Part, *events: f.Event, regime: str = "commercial_b2b") -> list[tuple[Any, ...]]:
    return [
        (p.posted_from, p.posted_to, p.days, p.amount_minor, p.cum_minor)
        for p in po.outside_stops([part], events, regime)
    ]


def _delay(a: str, b: str, item: str | None = None) -> f.Event:
    details = {"from": d(a).isoformat(), "to": d(b).isoformat()}
    return f.Event(f"DELAY-{a}", "judicial_delay", d(a), item, details=details)


def test_the_days_inside_a_stop() -> None:
    whole = [(d("01/06"), d("01/07"), 30, 7_752, 23_257)]
    part = _part()
    admissible = f.Event("ADM", "surendettement_admissible", d("10/06"))
    nine = [(d("01/06"), d("10/06"), 9, 2_325, 17_830)]
    assert _cut(part) == whole
    assert _cut(part, opening("10/06")) == _cut(part, admissible) == nine
    assert _cut(part, opening("01/07")) == whole
    # 89 days: 22998,57… → 229,99
    assert _cut(part, opening("30/06")) == [(d("01/06"), d("30/06"), 29, 7_494, 22_999)]
    assert _cut(part, opening("01/06")) == _cut(part, opening("20/05")) == []
    # voided, or of another debt
    void = f.Event("V", "collective_proceeding_opened", d("10/06"), voids="OPEN-10/06")
    assert _cut(part, opening("10/06"), void) == whole
    assert _cut(part, _delay("10/06", "19/06", "F-9")) == whole
    # a delay from 10/06 to 19/06, both included: the days before and after; 79 days, 204,14
    assert _cut(part, _delay("10/06", "19/06")) == [
        (d("01/06"), d("10/06"), 9, 2_325, 17_830),
        (d("20/06"), d("01/07"), 11, 23_257 - 20_414, 23_257),
    ]
    halves = po.outside_stops([part], [_delay("10/06", "19/06")], "commercial_b2b")
    assert [x.seg_to for x in halves] == [d("10/06"), part.seg_to] and part.seg_to is None
    assert _cut(part, _delay("20/05", "29/06")) == [(d("30/06"), d("01/07"), 1, 258, 23_257)]
    assert _cut(part, _delay("20/05", "30/06")) == []
    assert _cut(part, _delay("10/06", "19/06"), opening("15/06")) == nine
    # legal interest runs during a delay, never after an opening
    legal = replace(part, component="legal_interest")
    assert _cut(legal, _delay("10/06", "19/06")) == whole
    assert _cut(legal, opening("10/06")) == nine
    # two delays
    assert [x[:2] for x in _cut(part, _delay("05/06", "06/06"), _delay("10/06", "19/06"))] == [
        (d("01/06"), d("05/06")),
        (d("07/06"), d("10/06")),
        (d("20/06"), d("01/07")),
    ]


def test_of_two_stops_the_first_one_cuts() -> None:
    """An admissibility of 10/06, then an opening of 20/06: 23,25 of June's 77,52 are left, the days
    before the first."""
    both = (f.Event("ADM", "surendettement_admissible", d("10/06")), opening("20/06"))
    for events in (both, tuple(reversed(both))):
        assert _cut(_part(), *events) == [(d("01/06"), d("10/06"), 9, 2_325, 17_830)]


def test_what_the_engine_kept_after_an_opening() -> None:
    """A long professional loan in sauvegarde or redressement (C. com. L622-28), nowhere else."""
    kept = _part(kept=True, component="late_interest")
    for kind, regime, stays in (
        ("sauvegarde", "professional_credit", True),
        ("redressement", "professional_credit", True),
        ("liquidation", "professional_credit", False),
        ("sauvegarde", "consumer_credit_pre_ccd2", False),
    ):
        whole = _cut(kept, opening("10/06", kind), regime=regime) == _cut(kept)
        assert whole == stays, (kind, regime)
    plain = replace(kept, kept=False)
    assert _cut(plain, opening("10/06"), regime="professional_credit") != _cut(plain)
    for details in ({}, {"kind": "sauvegarde"}):  # an admissibility keeps none, whatever it says
        admissible = f.Event("ADM", "surendettement_admissible", d("10/06"), details=details)
        assert _cut(kept, admissible, regime="professional_credit") != _cut(kept)


def test_an_instalment_due_in_a_stop() -> None:
    part = pl.Part("L", CONTRACT, pl.SCHEDULE, "s", 100, False, (), due_on=d("10/06"), seq=4)
    assert po.outside_stops([part], [opening("11/06")], "professional_credit") == (part,)
    assert po.outside_stops([part], [opening("10/06")], "professional_credit") == ()
    # it is no « majoration » nor « pénalité »
    assert po.outside_stops([part], [_delay("01/06", "30/06")], "professional_credit") == (part,)
    kept = replace(part, kept=True)
    assert po.outside_stops([kept], [opening("10/06")], "professional_credit") == (kept,)


def test_a_part_cut_already_is_cut_within_what_it_holds() -> None:
    """A part whose amount was cut to what payments took covers only a slice of its segment."""
    top = _part(amount_minor=2_000)  # from 212,57 to 232,57
    assert _cut(top, opening("10/06")) == []  # the segment held 178,30 that day
    # 84 days: 21706,58… → 217,07
    assert _cut(top, opening("25/06")) == [(d("01/06"), d("25/06"), 24, 450, 21_707)]
    # after a delay to 09/06: the segment held 178,30 that day, below what the part starts from
    assert _cut(top, _delay("01/06", "09/06")) == [(d("10/06"), d("01/07"), 21, 2_000, 23_257)]
    low = _part(amount_minor=2_000, cum_minor=17_505)  # from 155,05 to 175,05
    assert _cut(low, opening("25/06")) == [(d("01/06"), d("25/06"), 24, 2_000, 17_505)]


def test_a_part_cut_counts_its_days_as_the_contract_does() -> None:
    """Months of 30 days, a year of 360: 60 days from 01/07 to 01/09, 59 to 31/08."""
    part = _part(
        day_count="30E/360",
        basis=360,
        seg_from=d("01/07"),
        posted_from=d("01/07"),
        posted_to=d("01/09"),
        days=60,
        amount_minor=15_720,
        cum_minor=15_720,
    )
    assert _cut(part, opening("31/08")) == [(d("01/07"), d("31/08"), 59, 15_458, 15_458)]


def test_a_blocked_file_loses_a_charge_dated_in_a_stop() -> None:
    """The €40 of an invoice first late after an opening learnt since: the ledger's guard would
    refuse it (LG010)."""
    w = _two_invoices()
    nights(w, "16/04", "01/05", "01/06", "15/06")
    assert w.series(FLAT) == {"2026-04-15": 4_000, "2026-06-02": 4_000}
    learn(w, _delay("02/06", "10/06"))
    decision = nights(w, "16/06", blocked=True)
    assert changes(decision)[0]["2026-06-02 charge"] == 4_000
    assert w.series(FLAT) == {"2026-04-15": 4_000}
    # a delay over one invoice alone takes the charge of that one
    for item, left in (("F-2026-118", ["F-2"]), ("F-2", ["F-2026-118"])):
        w = _two_invoices()
        nights(w, "16/04", "01/05", "01/06", "15/06")
        learn(w, _delay("10/04", "10/06", item))
        nights(w, "16/06", blocked=True)
        live = [b.entry for b in w.live() if b.entry.kind == "charge"]
        assert [x.item_id for e in live for x in e.lines] == left


# -- capitalisations (plan §2.2 step 2) ------------------------------------------------------------


CAP, CLAUSE = "capitalised_interest", "contractual_indemnity"
CAP_CLOSES = {
    "closes": tuple(date(2025, m, 1) for m in (11, 12))
    + tuple(date(2026, m, 1) for m in range(1, 13))
}


LONG_CLOSES: dict[str, Any] = {
    "closes": tuple(date(y, m, 1) for y in (2025, 2026, 2027) for m in range(1, 13))
}


def _capitalised(*days: str) -> World:
    """Golden example-2.d1: 7,20 % on 19 560,47 from 01/10/2025; on 01/10/2026 the year's 1 408,35
    and the 68,46 of 10/09/2025 are capitalised, 1 476,81."""
    w = world("example-2.d1")
    for day in ("02/11/25", *days):
        w.night(d(day), **CAP_CLOSES)
    return w


def test_a_capitalisation_is_posted_at_its_date() -> None:
    w = _capitalised("01/08", "31/10")
    [cap] = [b.entry for b in w.live() if b.entry.kind == "capitalisation"]
    assert cap.date == d("01/10")
    assert {x.component: x.amount_minor for x in cap.lines} == {
        LATE: -140_835,
        CONTRACT: -6_846,
        CAP: 147_681,
    }
    # its own date is a posting date: the year's interest is there to be moved
    assert sum(a for day, a in w.series(LATE).items() if day <= "2026-10-01") == 0
    assert w.night(d("31/10"), **CAP_CLOSES).plan is None


def test_a_capitalisation_no_payment_took_is_reversed() -> None:
    """A liquidation of 01/09/2026 learnt on 05/11: 335 days stay, 1 292,60, and nothing is
    capitalised after it."""
    w = _capitalised("01/08", "01/11")
    learn(w, opening("01/09", "liquidation"))
    decision = w.night(d("05/11"), **CAP_CLOSES)
    assert (w.balance(LATE), w.balance(CONTRACT), w.balance(CAP)) == (129_260, 6_846, 0)
    assert decision.reasons == ()


def test_a_capitalisation_payments_took_is_kept_whole() -> None:
    """The same, a payment of 3 000,00 € on 02/11 having taken the 128,64 of October and the
    1 476,81. The interest it moved stays too: 1 536,99 booked, 1 292,60 lawful, 244,39 wait. The
    payment returned: nothing holds them any more, still nothing can go."""
    w = _capitalised("01/08", "01/11")
    w.pay("P1", d("02/11"), 300_000)
    [paid] = [r for r in w.rows if r.id == "P1"]
    assert dict((c, -a) for _i, c, a in paid.lines) == {
        LATE: 12_864,
        CAP: 147_681,
        CLAUSE: 98_145,
        PRINCIPAL: 41_310,
    }
    learn(w, opening("01/09", "liquidation"))
    decision = w.night(d("05/11"), **CAP_CLOSES)
    assert decision.plan is None
    item = w.facts.items[0].id
    assert decision.reasons == (
        po.Reason(po.REVIEW, po.ALREADY_PAID, 24_439, item, LATE),
        po.Reason(po.REVIEW, po.ALREADY_PAID, 0, item, CAP),
    )
    w.back("P1", d("10/11"))
    decision = w.night(d("11/11"), **CAP_CLOSES)
    assert decision.plan is None and reasons(decision) == {po.PAYMENT_RETURNED: 24_439}


@pytest.mark.parametrize(
    ("credit", "late", "waits"),
    [("100000", 12_864, 1_535), ("12864", 12_864, 1_535), ("10000", 11_329, 0), ("ops", 0, 1_889)],
)
def test_a_capitalisation_corrected_keeps_no_more_than_payments_took(
    credit: str, late: int, waits: int
) -> None:
    """The late margin corrected from 3 to 2 points once October's interest, 128,64, was taken.
    By hand: 19 560,47 x 6,20 % = 1 212,75 for the year, and the 68,46: 1 281,21 to capitalise; then
    20 841,68 x 6,20 % x 31/365 = 109,75, and 113,29 on 02/11. A payment of 1 000,00 € took 128,64
    of late interest and 871,36 of the 1 476,81 capitalised: 1 281,21 can be capitalised instead,
    15,35 were paid above the 113,29. One of 128,64 the same; one of 100,00 holds nothing; a gesture
    of ops of 128,64, no payment ever, 18,89 above the 109,75 booked to 01/11."""
    assert round(Fraction(1_956_047 * 62, 1000)) == 121_275
    assert round(Fraction(2_084_168 * 62 * 31, 1000 * 365)) == 10_975
    assert round(Fraction(2_084_168 * 62 * 32, 1000 * 365)) == 11_329
    w = _capitalised("01/08", "01/11")
    item = w.facts.items[0].id
    if credit == "ops":
        w.correct(d("02/11"), (item, LATE, -12_864))
        late = 12_864
    else:
        assert w.pay("P1", d("02/11"), int(credit)) == 0
    learn(w, contract_terms={**w.facts.contract_terms, "late_margin_pp": "2"})
    for day in ("05/11", "06/11"):
        decision = w.night(d(day), **CAP_CLOSES)
        assert (decision.plan is None) == (day == "06/11")
        [cap] = [b.entry for b in w.live() if b.entry.kind == "capitalisation"]
        assert {x.component: x.amount_minor for x in cap.lines} == {
            LATE: -121_275,
            CONTRACT: -6_846,
            CAP: 128_121,
        }
        assert sum(w.series(LATE).values()) == late
        said = [(x.code, x.component, x.amount_minor) for x in decision.reasons if x.component]
        assert said == ([(po.ALREADY_PAID, LATE, waits)] if waits else [])


@pytest.mark.parametrize("paid", [12_864, 100_000])
def test_a_capitalisation_moved_with_its_date_is_a_correction_too(paid: int) -> None:
    """The same margin, and the acceleration recorded again at 15/10/2025: the year ends on
    16/10/2026. 1 212,75 and the two instalments due over a year ago, 68,46 and 65,46: 1 346,67 on
    16/10, in the place of the 1 476,81 of 01/10; then 17 days of 20 907,14, 60,37, of which the
    payment took 128,64: 68,27 wait."""
    assert round(Fraction(2_090_714 * 62 * 17, 1000 * 365)) == 6_037
    w = _capitalised("01/08", "01/11")
    w.pay("P1", d("02/11"), paid)
    [due] = [e for e in w.facts.events if e.kind == "acceleration"]
    void = f.Event("V", due.kind, due.date, voids=due.id)
    learn(w, void, replace(due, id="DT-9", date=d("15/10/25")))
    learn(w, contract_terms={**w.facts.contract_terms, "late_margin_pp": "2"})
    item = w.facts.items[0].id
    for day in ("05/11", "06/11"):
        decision = w.night(d(day), **CAP_CLOSES)
        assert (decision.plan is None) == (day == "06/11")
        [cap] = [b.entry for b in w.live() if b.entry.kind == "capitalisation"]
        assert (cap.date, cap.lines[0].amount_minor) == (d("16/10"), 134_667)
        assert decision.reasons[0] == po.Reason(po.REVIEW, po.ALREADY_PAID, 6_827, item, LATE)
        assert not [x for x in decision.reasons if x.component == CAP]


def _moved_to_16_october(w: World) -> None:
    [due] = [e for e in w.facts.events if e.kind == "acceleration"]
    void = f.Event("V", due.kind, due.date, voids=due.id)
    terms = {**w.facts.contract_terms, "late_margin_pp": "2"}
    learn(w, void, replace(due, id="DT-9", date=d("15/10/25")), contract_terms=terms)


def test_a_capitalisation_moved_holds_interest_from_its_new_day_only() -> None:
    """5,00 of late interest paid on 03/10/2026 and taken back on 05/10, the capitalisation then
    moved to 16/10: what it moves is not added to the 5,00 of before."""
    w = _capitalised("01/08", "02/10")
    item = w.facts.items[0].id
    w._add(Row("P1", "payment", d("03/10"), ((item, PRINCIPAL, -1),)))  # a posting date
    w.night(d("04/10"), **CAP_CLOSES)
    w._add(Row("P2", "payment", d("03/10"), ((item, LATE, -500),)))
    w.back("P2", d("05/10"))
    w.night(d("06/10"), **CAP_CLOSES)
    w.night(d("01/11"), **CAP_CLOSES)
    _moved_to_16_october(w)
    w.night(d("05/11"), **CAP_CLOSES)
    [cap] = [b.entry for b in w.live() if b.entry.kind == "capitalisation"]
    moved = -sum(x.amount_minor for x in cap.lines if x.component == LATE)
    parts = [x for b in w.live() if b.entry.date <= d("16/10") for x in b.entry.parts]
    to_it = sum(x.amount_minor for x in parts if x.component == LATE)
    assert (cap.date, to_it) == (d("16/10"), moved)


def test_two_capitalisations_moved_each_take_the_place_of_their_own() -> None:
    """Two years capitalised, the second on little interest (10 000,00 € of principal were paid on
    03/11/2026), and what is left paid on 02/11/2027. Both move to 16/10, at 2 points: each counts
    up to what the one it replaces moved, and both are booked."""
    w = world("example-2.d1")
    w = World(w.facts, w.packs, carried_to(w.book.rows, d("31/01/28")))
    item = w.facts.items[0].id
    w.night(d("02/11"), **LONG_CLOSES)
    w._add(Row("P0", "payment", d("03/11"), ((item, PRINCIPAL, -1_000_000),)))
    w.night(d("02/11/27"), **LONG_CLOSES)
    w._add(Row("P1", "payment", d("02/11/27"), ((item, LATE, -w.balance(LATE)),)))
    _moved_to_16_october(w)
    decision = w.night(d("05/11/27"), **LONG_CLOSES)
    wanted = w.replayed(d("05/11/27")).capitalisations
    assert [c.date for c in wanted] == [d("16/10"), d("16/10/27")]
    assert w.series(CAP) == {c.date.isoformat(): c.amount_minor for c in wanted}
    assert not [x for x in decision.reasons if x.component == CAP]


def test_a_capitalisation_moves_though_the_next_one_cannot_be_booked() -> None:
    """At 3 points: 1 000,00 € on 02/11/2026 as above, 128,64 of them on late interest, 1 000,00 €
    more on 05/08/2027, late interest alone; the acceleration then recorded again at 15/10/2025. The
    calculation gives late interest 70,77 of the first payment, and capitalises 384,84 on
    16/10/2027: 57,87 more than the ledger holds then. That one is not booked. The first one moves
    to 16/10/2026 all the same, 1 408,35 and the two instalments, 133,92, though the payment keeps
    the old one from going alone."""
    closes = {"closes": CAP_CLOSES["closes"] + tuple(date(2027, m, 1) for m in range(1, 12))}
    w = _capitalised("01/08", "01/11")
    w.pay("P1", d("02/11"), 100_000)
    w.night(d("01/08/27"), **closes)
    w.pay("P2", d("05/08/27"), 100_000)
    [second] = [r for r in w.rows if r.id == "P2"]
    item = w.facts.items[0].id
    assert second.lines == ((item, LATE, -100_000),)
    [due] = [e for e in w.facts.events if e.kind == "acceleration"]
    void = f.Event("V", due.kind, due.date, voids=due.id)
    learn(w, void, replace(due, id="DT-9", date=d("15/10/25")))
    r = w.replayed(d("02/11/27"))
    [first] = [x for x in r.cash if x.cash_id == "P1"]
    assert dict((x.component, x.amount_minor) for x in first.lines)[LATE] == 7_077 == 12_864 - 5_787
    wanted = {c.date: c.amount_minor for c in r.capitalisations}
    assert wanted == {d("16/10"): 154_227, d("16/10/27"): 38_484}
    for day in ("02/11/27", "03/11/27"):
        decision = w.night(d(day), **closes)
        assert (decision.plan is None) == (day == "03/11/27")
        assert w.series(CAP) == {"2026-10-16": 140_835 + 13_392}
        assert po.Reason(po.REVIEW, po.ALREADY_PAID, 0, item, CAP) in decision.reasons


@pytest.mark.parametrize("credit", ["payment", "ops"])
def test_a_capitalisation_raised_holds_no_more_than_the_old_one(credit: str) -> None:
    """Four months of later interest are booked; 128,64 of them are paid on 02/02/2027, or taken off
    by ops. The late margin is then raised to 4 points and a judge's delay from 01/10/2026 to
    28/02/2027 learnt: 19 560,47 x 8,20 % = 1 603,96 are lawful, all to capitalise, but the 128,64
    are held. The old 1 476,81 stay; the 1 603,96 are booked, and no more of the months the delay
    takes; the file says so. Ops undo their gesture while the file has no calculation: still nothing
    new, nor is the old one lost."""
    assert round(Fraction(1_956_047 * 82, 1000)) == 160_396
    closes = {"closes": (*CAP_CLOSES["closes"], d("01/01/27"), d("01/02/27"))}
    w = _capitalised("01/08", "01/11")
    item = w.facts.items[0].id
    w.night(d("01/02/27"), **closes)
    if credit == "ops":
        w.correct(d("02/02/27"), (item, LATE, -12_864))
    else:
        w.pay("P1", d("02/02/27"), 12_864)
    terms = {**w.facts.contract_terms, "late_margin_pp": "4"}
    learn(w, _delay("01/10", "28/02/27"), contract_terms=terms)
    [wanted] = w.replayed(d("02/02/27")).capitalisations
    refused = po.Reason(po.REVIEW, po.ALREADY_PAID, 0, item, CAP)
    for day, state in (("02/02/27", {}), ("03/02/27", {}), ("04/02/27", {"blocked": True})):
        if credit == "ops" and state:
            w.correct(d("02/02/27"), (item, LATE, 12_864))
        decision = w.night(d(day), **closes, **state)
        assert (decision.plan is None) == (day != "02/02/27"), day
        assert wanted.amount_minor > 147_681 == sum(w.series(CAP).values())
        assert sum(w.series(LATE).values()) == 160_396 - 140_835  # booked, less the old one's
        assert [x for x in decision.reasons if x.component] == [refused]


@pytest.mark.parametrize("credit", ["payment", "ops"])
def test_a_capitalisation_the_ledger_cannot_hold_is_lowered_all_the_same(credit: str) -> None:
    """The same file, its contractual interest waived from origin too: the 1 603,96 of late interest
    still cannot be capitalised, and the 68,46 the old entry moved are no longer due. Nobody paid
    them: they go, 1 408,35 stay capitalised, and nothing is said of the contractual interest, with
    a calculation or without."""
    closes = {"closes": (*CAP_CLOSES["closes"], d("01/01/27"), d("01/02/27"))}
    w = _capitalised("01/08", "01/11")
    item = w.facts.items[0].id
    w.night(d("01/02/27"), **closes)
    if credit == "ops":
        w.correct(d("02/02/27"), (item, LATE, -12_864))
    else:
        w.pay("P1", d("02/02/27"), 12_864)
    first = w.facts.claim_policies[0]
    kept = first.claimed - {CONTRACT}
    learn(
        w,
        _delay("01/10", "28/02/27"),
        contract_terms={**w.facts.contract_terms, "late_margin_pp": "4"},
        claim_policies=(
            first,
            replace(first, claimed=kept, waiver_scope="from_origin", version=2),
        ),
    )
    [wanted] = w.replayed(d("02/02/27")).capitalisations
    assert wanted.moves == ((LATE, 160_396),)
    refused = po.Reason(po.REVIEW, po.ALREADY_PAID, 0, item, CAP)
    for day, state in (("02/02/27", {}), ("03/02/27", {}), ("04/02/27", {"blocked": True})):
        decision = w.night(d(day), **closes, **state)
        assert (decision.plan is None) == (day != "02/02/27"), day
        assert (w.series(CAP), w.balance(CONTRACT)) == ({"2026-10-01": 140_835}, 0)
        assert w.series(CONTRACT) == {}
        assert sum(w.series(LATE).values()) == 160_396 - 140_835  # booked, less the capitalised
        assert [x for x in decision.reasons if x.component] == [refused]


def test_one_capitalisation_stays_as_booked_and_the_next_is_corrected() -> None:
    """Late interest alone, small figures. 110 capitalised on 01/10/2025, 10 of them of the contract
    interest, no longer due; 105 of the 110 are paid on 03/10, and 5 of the late interest since.
    What is wanted, 130 of late interest, would leave nothing for those 5; the entry lowered, 100,
    is less than the 105 paid. So it stays as it is, and the next one is corrected all the same,
    from 55 to the 40 wanted."""

    def accrued(day: str, component: str, amount: int) -> pl.Entry:
        part = pl.Part("L", component, pl.SCHEDULE, "s", amount, False, (), due_on=d(day), seq=1)
        return pl.accrual(d(day), [part])

    def capital(day: str, **moves: int) -> pl.Entry:
        return pl.capitalisation("L", d(day), moves.items())

    live = [
        accrued("01/09/25", CONTRACT, 10),
        accrued("01/10/25", LATE, 100),
        accrued("02/10/25", LATE, 5),
        accrued("01/10", LATE, 55),
        capital("01/10/25", contractual_interest=10, late_interest=100),
        capital("01/10", late_interest=55),
    ]
    wanted = [
        accrued("01/10/25", LATE, 130),
        accrued("01/10", LATE, 45),
        capital("01/10/25", late_interest=130),
        capital("01/10", late_interest=40),
    ]
    moves = [
        po.Move("L", CAP, d("03/10/25"), -105, "P"),
        po.Move("L", LATE, d("03/10/25"), -5, "P"),
    ]
    since = {("L", CAP): d("03/10/25"), ("L", LATE): d("01/10/25"), ("L", CONTRACT): d("01/10/25")}
    made = po._Floor(
        po._Books.of(wanted), po._Books.of(live), moves, since, lambda _part: "", new=True
    )
    assert made.out.caps["L"] == (live[4], wanted[3])
    assert sum(x.amount_minor for x in made.out.on(("L", CONTRACT))[0].lines) == 10


def test_without_a_calculation_a_capitalisation_is_lowered_interest_by_interest() -> None:
    """What was to be capitalised, kept from the last calculation, is higher on one interest and
    lower on the other: the lower one goes, the higher one is not booked. When the entry moved none
    of what is to be capitalised, it goes."""
    w = _capitalised("01/08", "01/11")
    item = w.facts.items[0].id
    [cap] = [b.entry for b in w.live() if b.entry.kind == "capitalisation"]
    lines = (
        pl.EntryLine(item, CAP, 160_396 + 3_000),
        pl.EntryLine(item, CONTRACT, -3_000),
        pl.EntryLine(item, LATE, -160_396),
    )
    w.targets = (po.Target(item, CAP, (replace(cap, lines=lines),)),)
    w.night(d("05/11"), **CAP_CLOSES, blocked=True)
    assert w.series(CAP) == {"2026-10-01": 140_835 + 3_000}
    assert (w.balance(CONTRACT), w.balance(LATE)) == (6_846 - 3_000, 12_864)
    late_alone = pl.capitalisation(item, cap.date, [(LATE, 160_396)])
    contract_alone = pl.capitalisation(item, cap.date, [(CONTRACT, 3_846)])
    [row] = [r for r in w.rows if r.what == cap.key and r.id in {b.entry.id for b in w.live()}]
    booked = tuple((x.item_id, x.component, x.amount_minor) for x in contract_alone.lines)
    w.rows[w.rows.index(row)] = replace(row, lines=booked)
    w.posted = po.posted(w.live())
    w.targets = (po.Target(item, CAP, (late_alone,)),)
    w.night(d("06/11"), **CAP_CLOSES, blocked=True)
    assert w.series(CAP) == {} and w.balance(CONTRACT) == 6_846


def test_of_several_capitalisations_the_one_that_keeps_the_least_stays() -> None:
    """Three years capitalised; on 02/11/2028 a payment takes October's interest and 100,00 € of the
    capitalised; then a liquidation of 01/09/2026 is learnt: none is due. Any one would hold the
    100,00: the first year's keeps 1 408,35 and October's 147,44 booked, 263,19 above the 1 292,60
    that are lawful; the third year's 1 624,86 would keep 216,51 more. With 800,00 € of the second
    year's interest paid on 05/08/2027, its capitalisation is the least, 714,68: 714,68, the 800,00
    and October's 133,01 stay, 355,09 above."""
    years = tuple(date(y, m, 1) for y in (2027, 2028) for m in range(1, 13))
    closes = {"closes": CAP_CLOSES["closes"] + years}
    w = _capitalised("01/08", "01/11")
    for day in ("01/11/27", "01/11/28"):
        w.night(d(day), **closes)
    assert w.series(CAP) == {"2026-10-01": 147_681, "2027-10-01": 151_468, "2028-10-01": 162_486}
    w.pay("P1", d("02/11/28"), 14_744 + 10_000)
    learn(w, opening("01/09", "liquidation"))
    item = w.facts.items[0].id
    for day in ("05/11/28", "06/11/28"):
        decision = w.night(d(day), **closes)
        assert w.series(CAP) == {"2026-10-01": 147_681}
        assert decision.reasons == (
            po.Reason(po.REVIEW, po.ALREADY_PAID, 140_835 + 14_744 - 129_260, item, LATE),
            po.Reason(po.REVIEW, po.ALREADY_PAID, 0, item, CAP),
        )
    w = _capitalised("01/08", "01/11")
    w.night(d("01/08/27"), **closes)
    w.pay("P0", d("05/08/27"), 80_000)
    w.night(d("01/11/27"), **closes)
    assert w.series(CAP) == {"2026-10-01": 147_681, "2027-10-01": 71_468}
    w.pay("P1", d("02/11/27"), 13_301 + 10_000)
    learn(w, opening("01/09", "liquidation"))
    decision = w.night(d("05/11/27"), **closes)
    assert w.series(CAP) == {"2027-10-01": 71_468}
    waits = 71_468 + 80_000 + 13_301 - 129_260
    assert decision.reasons[0] == po.Reason(po.REVIEW, po.ALREADY_PAID, waits, item, LATE)


def test_of_several_capitalisations_alike_the_first_stays() -> None:
    """Eight years of 1,00 capitalised, none due any more, 0,50 paid on them since: one must stay,
    whichever keeps as little. The first, the same every night."""
    days_ = [date(2019 + n, 10, 1) for n in range(8)]
    year = pl.Part("L", LATE, pl.SCHEDULE, "s", 100, False, ())
    curve: dict[date, tuple[pl.Part, ...]] = {
        day: (replace(year, due_on=day, seq=n),) for n, day in enumerate(days_)
    }
    caps = tuple(pl.capitalisation("L", day, [(LATE, 100)]) for day in days_)
    live = po._Books(accruals={("L", LATE): curve}, caps={"L": caps})
    paid = [po.Move("L", CAP, d("01/01/27"), -50, "P")]
    since = {("L", LATE): days_[0], ("L", CAP): d("01/01/27")}
    left = po._Floor(po._Books(), live, paid, since, po._no_one, new=True).out
    assert left.caps == {"L": caps[:1]}
    assert left.accruals == {("L", LATE): {days_[0]: curve[days_[0]]}}


def test_a_capitalisation_corrected_holds_nothing_of_an_interest_the_old_one_did_not_move() -> None:
    old = pl.capitalisation("L", d("01/10"), [(LATE, 80)])
    new = pl.capitalisation("L", d("01/10"), [(LATE, 100), (CONTRACT, 30)])
    floor = po._Floor(po._Books(), po._Books(caps={"L": (old,)}), (), {}, po._no_one, new=True)
    assert floor._standing("L", [new]) == {LATE: [(d("01/10"), 80)], CONTRACT: [(d("01/10"), 0)]}


def test_a_capitalisation_kept_is_still_said_without_a_calculation() -> None:
    """The contract has no capitalisation clause after all; 3 000,00 € took the 1 476,81. They wait
    the same once the file is blocked as a whole."""
    w = _capitalised("01/08", "01/11")
    w.pay("P1", d("02/11"), 300_000)
    learn(w, contract_terms={**w.facts.contract_terms, "capitalisation_clause": False})
    assert w.replayed(d("05/11")).capitalisations == ()
    item = w.facts.items[0].id
    for day, state in (("05/11", {}), ("06/11", {"blocked": True})):
        decision = w.night(d(day), **CAP_CLOSES, **state)
        assert w.series(CAP) == {"2026-10-01": 147_681}
        assert po.Reason(po.REVIEW, po.ALREADY_PAID, 0, item, CAP) in decision.reasons


def test_what_waits_is_said_the_same_the_next_night() -> None:
    """Two years capitalised, 1 476,81 and 849,80 (10 000,00 € of principal paid in between), 100,00
    paid on the first and returned, 200,00 after the second, then every interest waived from origin.
    The first year's capitalisation, with its 68,46, holds the 200,00: the payment that is still
    there, whatever the night."""
    w = world("example-2.d1")
    item = w.facts.items[0].id
    w = World(w.facts, w.packs, carried_to(w.book.rows, d("31/12/27")))
    w.night(d("02/10"), **LONG_CLOSES)
    w._add(Row("P0", "payment", d("04/10"), ((item, PRINCIPAL, -1_000_000),)))
    w._add(Row("P1", "payment", d("05/10"), ((item, CAP, -10_000),)))
    w.night(d("06/10"), **LONG_CLOSES)
    w.night(d("02/10/27"), **LONG_CLOSES)
    w._add(Row("P2", "payment", d("05/10/27"), ((item, CAP, -20_000),)))
    w.back("P1", d("06/10/27"))
    w.night(d("07/10/27"), **LONG_CLOSES)
    assert w.series(CAP) == {"2026-10-01": 147_681, "2027-10-01": 84_980}
    first = w.facts.claim_policies[0]
    waiver = replace(first, claimed=frozenset(), waiver_scope="from_origin", version=2)
    learn(w, claim_policies=(first, waiver))
    for day in ("08/10/27", "09/10/27"):
        decision = w.night(d(day), **LONG_CLOSES)
        assert (decision.plan is None) == (day == "09/10/27")
        assert w.series(CAP) == {"2026-10-01": 147_681}
        assert [(x.code, x.component, x.amount_minor) for x in decision.reasons if x.component] == [
            (po.ALREADY_PAID, CONTRACT, 6_846),
            (po.ALREADY_PAID, LATE, 140_835),
            (po.ALREADY_PAID, CAP, 0),
        ], day


def test_what_a_returned_payment_keeps_out_is_said_returned_without_a_calculation() -> None:
    """1 500,00 € of 05/08/2026 taken back on 05/10, a judge's delay learnt: the interest of the
    113,80 to capitalise was paid on its own day, by a payment that is gone. The same words once the
    file is blocked as a whole."""
    w = _capitalised("01/08")
    w.pay("P1", d("05/08"), 150_000)
    w.night(d("06/08"), **CAP_CLOSES)
    w.back("P1", d("05/10"))
    learn(w, _delay("01/11/25", "31/08"))
    for day, blocked in (("06/10", False), ("07/10", True), ("08/10", True)):
        decision = w.night(d(day), **CAP_CLOSES, blocked=blocked)
        assert [(x.code, x.component, x.amount_minor) for x in decision.reasons if x.component] == [
            (po.PAYMENT_RETURNED, LATE, 92_432),
            (po.PAYMENT_RETURNED, CAP, 0),
        ], day


def test_a_second_capitalisation_never_holds_booked_interest_back_either() -> None:
    """The first year capitalised and right. 2 000,00 € on 05/08/2027 take the second year's
    interest, booked to 01/08; a judge's delay from 02/10/2026 to 31/08/2027 is then learnt, on
    02/10/2027. What the payment took stays, and nothing of August: the second capitalisation is
    refused, not paid for with a month the delay takes."""
    closes = {"closes": CAP_CLOSES["closes"] + tuple(date(2027, m, 1) for m in range(1, 11))}
    w = _capitalised("01/08", "01/11")
    w.night(d("01/08/27"), **closes)
    w.pay("P1", d("05/08/27"), 200_000)
    [paid] = [r for r in w.rows if r.id == "P1"]
    taken = -dict((c, a) for _i, c, a in paid.lines)[LATE]
    w.night(d("02/09/27"), **closes)
    assert sum(w.series(LATE).values()) > taken  # beside the first capitalisation's
    learn(w, _delay("02/10", "31/08/27"))
    decision = w.night(d("02/10/27"), **closes)
    wanted = [c.date for c in w.replayed(d("02/10/27")).capitalisations]
    assert wanted == [d("01/10"), d("01/10/27")]
    assert w.series(CAP) == {"2026-10-01": 147_681}
    assert sum(w.series(LATE).values()) == taken
    item = w.facts.items[0].id
    assert po.Reason(po.REVIEW, po.ALREADY_PAID, 0, item, CAP) in decision.reasons


@pytest.mark.parametrize("indemnity", [True, False])
def test_what_ops_took_off_after_a_capitalisation_keeps_a_new_one_out(indemnity: bool) -> None:
    """The year's late interest taken off by ops on 15/10/2026, before the capitalisation of 01/10
    is booked, and with no payment on the file: the ledger opens the receivable's period on the
    capitalisation's own day, and would be below zero from 15/10 on. It is not posted, and said;
    with a charge on the file or none."""
    w = world("example-2.d1")
    if not indemnity:
        kept = {k: v for k, v in w.facts.contract_terms.items() if k != "contractual_indemnity"}
        learn(w, contract_terms=kept)
    for day in ("02/11/25", "01/08", "30/09"):
        w.night(d(day), **CAP_CLOSES)
    assert bool(w.series(CLAUSE)) == indemnity
    item = w.facts.items[0].id
    w.correct(d("15/10"), (item, LATE, -w.balance(LATE)))
    decision = w.night(d("16/10"), **CAP_CLOSES)
    assert w.balance(CAP) == 0 and w.balance(LATE) >= 0
    assert po.Reason(po.REVIEW, po.ALREADY_PAID, 0, item, CAP) in decision.reasons


def test_a_capitalisation_short_of_one_cent_goes() -> None:
    def curve(amount: int) -> Mapping[tuple[str, str], po.Curve]:
        part = pl.Part("L", LATE, pl.SCHEDULE, "s", amount, False, (), due_on=d("10/01"), seq=1)
        return {("L", LATE): {d("01/02"): (part,)}}

    cap = pl.capitalisation("L", d("01/03"), [(LATE, 100)])
    assert po._loses(cap, [], [], curve(100), curve(99))
    assert not po._loses(cap, [], [], curve(101), curve(100))


def test_a_capitalisation_reversed_since_still_keeps_what_ops_took_off() -> None:
    """The ledger never lets a receivable a capitalisation credited go below zero from its date on
    (I6), reversed since or not. Ops take 10,00 € off the late interest on 02/11, then its claim is
    waived from the origin: the capitalisation goes, and 10,00 € of the interest stay booked against
    the 10,00 € taken off; without them the correction would be refused whole."""
    w = _capitalised("01/08", "01/11")
    item = w.facts.items[0].id
    w.correct(d("02/11"), (item, LATE, -1_000))
    first = w.facts.claim_policies[0]
    waiver = replace(first, claimed=frozenset(), waiver_scope="from_origin", version=2)
    learn(w, claim_policies=(first, waiver))
    decision = w.night(d("05/11"), **CAP_CLOSES)
    assert (w.balance(LATE), w.balance(CONTRACT), w.balance(CAP)) == (0, 0, 0)
    assert decision.reasons == (po.Reason(po.REVIEW, po.ALREADY_PAID, 1_000, item, LATE),)
    assert w.night(d("06/11"), **CAP_CLOSES).plan is None
    # the same undone two days later, before a payment of 1,00 €: the ledger looks from 01/10 on
    w = _capitalised("01/08", "01/11")
    w.correct(d("02/11"), (item, LATE, -1_000))
    w.correct(d("04/11"), (item, LATE, 1_000))
    w.pay("P1", d("05/11"), 100)
    learn(w, claim_policies=(first, waiver))
    w.night(d("06/11"), **CAP_CLOSES)
    assert (w.series(LATE), w.balance(LATE)) == ({"2025-11-01": 1_000}, 900)


def test_a_new_capitalisation_the_ledger_cannot_hold_is_not_posted() -> None:
    """1 500,00 € on 05/08/2026 took the 68,46 and the 1 172,99 booked. Then a judge's delay from
    01/11/2025 to 31/08/2026 is recorded: 119,61 of October and 113,80 of September are lawful,
    233,41, and the calculation capitalises the 113,80 on 01/10. The payment took 939,58 more than
    is lawful: the interest to capitalise is already paid."""
    w = _capitalised("01/08")
    w.pay("P1", d("05/08"), 150_000)
    delay = {"from": "2025-11-01", "to": "2026-08-31", "reduced_rate": False}
    learn(w, f.Event("DELAY", "judicial_delay", date(2025, 11, 1), details=delay))
    w.night(d("10/08"), **CAP_CLOSES)
    [cap] = w.replayed(d("02/10")).capitalisations
    assert (cap.date, cap.amount_minor) == (d("01/10"), 11_380)
    decision = w.night(d("02/10"), **CAP_CLOSES)
    assert not [b for b in w.live() if b.entry.kind == "capitalisation"]
    assert w.balance(LATE) == 0
    item = w.facts.items[0].id
    assert decision.reasons[:2] == (
        po.Reason(po.REVIEW, po.ALREADY_PAID, 93_958, item, LATE),
        po.Reason(po.REVIEW, po.ALREADY_PAID, 0, item, CAP),
    )


def test_a_capitalisation_after_an_admissibility_or_in_a_delay_stays() -> None:
    """The ledger refuses one after an opening alone (LG010; C. com. L622-28 « … les intérêts échus
    de ces créances ne peuvent produire des intérêts. »); it claims nothing more. So a file blocked
    as a whole keeps it as the calculation does: an admissibility of 15/09/2026, 1 346,62 of
    interest to that day and the 68,46 capitalised on 01/10; a judge's delay of October."""
    w = _capitalised("01/08")
    learn(w, f.Event("ADM", "surendettement_admissible", d("15/09")))
    for day, state in (("02/10", {}), ("03/10", {"blocked": True}), ("04/10", {})):
        decision = w.night(d(day), **CAP_CLOSES, **state)
        assert (decision.plan is None) == (day != "02/10"), day
        assert (w.balance(LATE), w.balance(CAP)) == (0, 134_662 + 6_846)
    w = _capitalised("01/08", "02/10")
    learn(w, _delay("01/10", "31/10"))
    assert w.night(d("05/10"), **CAP_CLOSES, blocked=True).plan is None
    assert w.balance(CAP) == 147_681


def test_a_blocked_file_loses_a_capitalisation_dated_in_a_stop() -> None:
    """No calculation: the liquidation of 01/09 takes the days after it and the capitalisation of
    01/10; a delay learnt inside the year takes the capitalisation of the interest that goes with
    it, and only its days of the interest."""
    w = _capitalised("01/08", "01/11")
    learn(w, opening("01/09", "liquidation"))
    w.night(d("05/11"), **CAP_CLOSES, blocked=True)
    assert (w.balance(LATE), w.balance(CONTRACT), w.balance(CAP)) == (129_260, 6_846, 0)
    w = _capitalised("01/08", "01/11")
    learn(w, _delay("01/06", "30/06"))
    w.night(d("05/11"), **CAP_CLOSES, blocked=True)
    # 1 408,35 less the June days, 1 053,37 - 937,62 to 01/06; October's 128,64 as booked
    assert w.balance(CAP) == 0
    assert w.balance(LATE) == 140_835 - (105_337 - 93_762) + 12_864


@pytest.mark.parametrize("whose", ["seller", "ops"])
def test_a_blocked_file_keeps_a_capitalisation_of_interest_no_accrual_holds(whose: str) -> None:
    """500,00 of interest due at our start, or 50,00 ops added to the late interest, are capitalised
    with the year's on 01/10/2026. Blocked as a whole, with no stop: it stays, and nothing is said,
    not even when 100,00 of it is paid. A judge's delay of June learnt then takes June's 115,75, and
    with them the capitalisation: each interest is back where it came from."""
    w = world("example-2.d1")
    item = w.facts.items[0].id
    own = (SELLER, 50_000) if whose == "seller" else (LATE, 5_000)
    if whose == "seller":
        due = f.Delta(item, SELLER, w.facts.servicing_start, 50_000)
        w = World(replace(w.facts, deltas=(*w.facts.deltas, due)), w.packs, w.book)
    w.night(d("01/08"), **CAP_CLOSES)
    if whose == "ops":
        w.correct(d("02/08"), (item, LATE, 5_000))
    w.night(d("02/10"), **CAP_CLOSES)
    assert w.series(CAP) == {"2026-10-01": 147_681 + own[1]}
    for day in ("03/10", "04/10"):
        decision = w.night(d(day), **CAP_CLOSES, blocked=True)
        assert decision == po.Decision(None, posted_through=d("01/10")), day
    paid = World(**{**vars(w), "rows": list(w.rows), "keys": list(w.keys)})
    paid._add(Row("P1", "payment", d("02/10"), ((item, CAP, -10_000),)))
    assert paid.night(d("05/10"), **CAP_CLOSES, blocked=True).reasons == ()
    learn(w, _delay("01/06", "30/06"))
    assert w.night(d("05/10"), **CAP_CLOSES, blocked=True).reasons == ()
    assert w.series(CAP) == {} and w.balance(CONTRACT) == 6_846
    late = 140_835 - (105_337 - 93_762)
    assert (w.balance(LATE), w.balance(SELLER)) == (
        (late, 50_000) if whose == "seller" else (late + 5_000, 0)
    )


def test_a_stop_takes_a_capitalisation_though_a_payment_took_some_of_the_interest() -> None:
    """268,46 paid on 05/08/2026, 200,00 of them late interest: 1 208,35 are capitalised on 01/10.
    Blocked as a whole, a delay of June takes 115,75 of the year: 1 292,60 less the 200,00 paid no
    longer hold the 1 208,35. The capitalisation goes, the 115,75 with it: nothing waits. A payment
    made after the capitalisation took none of the interest it moves: a delay of October leaves the
    capitalisation, and the 128,64 paid on 02/11 wait."""
    w = _capitalised("01/08")
    w.pay("P1", d("05/08"), 6_846 + 20_000)
    w.night(d("02/10"), **CAP_CLOSES)
    assert w.series(CAP) == {"2026-10-01": 120_835}
    learn(w, _delay("01/06", "30/06"))
    for day in ("05/10", "06/10"):
        decision = w.night(d(day), **CAP_CLOSES, blocked=True)
        assert (w.series(CAP), decision.reasons) == ({}, ()), day
        assert w.balance(LATE) == 140_835 - (105_337 - 93_762) - 20_000
    w = _capitalised("01/08", "01/11")
    w.pay("P1", d("02/11"), 12_864)
    learn(w, _delay("01/10", "31/10"))
    decision = w.night(d("05/11"), **CAP_CLOSES, blocked=True)
    assert w.series(CAP) == {"2026-10-01": 147_681}
    item = w.facts.items[0].id
    assert decision.reasons == (po.Reason(po.REVIEW, po.ALREADY_PAID, 12_864, item, LATE),)


@pytest.mark.parametrize(("last", "stays"), [("10/06", True), ("11/06", False)])
def test_a_stop_takes_a_capitalisation_only_when_its_interest_is_short(
    last: str, stays: bool
) -> None:
    """1 500,00 € on 05/08/2026: the ledger gave the late interest the 1 172,99 booked to 01/08, the
    calculation its own days too; 219,93 are capitalised on 01/10. Ops took 10,00 off that very day:
    1 408,35 less both leave 225,36 for them, 5,43 to spare. A delay of one day, 3,86, leaves the
    capitalisation; one of two days, 7,72, does not, whatever is paid after its date."""
    assert round(Fraction(1_956_047 * 72 * 2, 1000 * 365)) == 772
    w = _capitalised("01/08")
    item = w.facts.items[0].id
    w.pay("P1", d("05/08"), 150_000)
    [paid] = [r for r in w.rows if r.id == "P1"]
    assert dict((c, -a) for _i, c, a in paid.lines)[LATE] == 117_299
    w.night(d("30/09"), **CAP_CLOSES)
    w.correct(d("01/10"), (item, LATE, -1_000))
    w.night(d("02/11"), **CAP_CLOSES)
    assert w.series(CAP) == {"2026-10-01": 21_993}
    assert w.balance(LATE, d("01/10")) == 543
    w._add(Row("P2", "payment", d("02/11"), ((item, LATE, -2_000),)))
    learn(w, _delay("10/06", last))
    for day in ("05/11", "06/11"):
        decision = w.night(d(day), **CAP_CLOSES, blocked=True)
        assert (list(w.series(CAP)) == ["2026-10-01"]) == stays, day
        assert decision.reasons == ()


def test_an_opening_of_another_loan_leaves_the_capitalisation() -> None:
    """No calculation: an opening recorded on the second loan alone, before the first one's year is
    capitalised, takes nothing of the first."""
    w = _two_loans()
    w.night(d("02/11"), **YEAR_CLOSES)
    before = w.series(CAP)
    assert list(before) == ["2026-10-01"]
    learn(w, replace(opening("01/09"), item_id="PRO-2023-8"))
    w.night(d("03/11"), **YEAR_CLOSES, blocked=True)
    assert w.series(CAP) == before
    learn(w, replace(opening("02/09"), item_id="PRO-2022-7"))
    w.night(d("04/11"), **YEAR_CLOSES, blocked=True)
    assert w.series(CAP) == {}


def test_capitalisations_are_funded_together() -> None:
    """Two years capitalised, two months of the second inside a delay learnt without a calculation:
    the first stays; the interest of the first year is not there twice, the second goes."""
    w = world("example-2.d1")
    w = World(w.facts, w.packs, carried_to(w.book.rows, d("31/01/28")))
    w.night(d("02/10/27"), **LONG_CLOSES)
    assert list(w.series(CAP)) == ["2026-10-01", "2027-10-01"]
    learn(w, _delay("01/01/27", "28/02/27"))
    decision = w.night(d("03/10/27"), **LONG_CLOSES, blocked=True)
    assert list(w.series(CAP)) == ["2026-10-01"] and decision.reasons == ()


def test_a_capitalisation_refused_does_not_keep_the_next_one_out() -> None:
    """The file of 1 500,00 € and the delay: nothing capitalised on 01/10/2026, the payment held the
    interest that day. The bank takes it back in January: the capitalisation of 01/10/2027 is
    posted, the first one is not, its interest being paid on its own day."""
    w = _capitalised("01/08")
    w.pay("P1", d("05/08"), 150_000)
    delay = {"from": "2025-11-01", "to": "2026-08-31", "reduced_rate": False}
    learn(w, f.Event("DELAY", "judicial_delay", date(2025, 11, 1), details=delay))
    w.night(d("02/10"), **CAP_CLOSES)
    w.back("P1", d("10/01/27"))
    wanted = [x.date for x in w.replayed(d("02/10/27")).capitalisations]
    assert wanted == [d("01/10"), d("01/10/27")]
    decision = w.night(d("02/10/27"), **CAP_CLOSES)
    assert [b.entry.date for b in w.live() if b.entry.kind == "capitalisation"] == wanted[1:]
    refused = po.Reason(po.REVIEW, po.PAYMENT_RETURNED, 0, w.facts.items[0].id, CAP)
    assert refused in decision.reasons  # only that payment, since returned, keeps it out
    assert w.night(d("03/10/27"), **CAP_CLOSES).plan is None


def test_a_capitalisation_dated_on_the_day_of_a_stop_goes_alone() -> None:
    """No calculation, a liquidation on the very day of the capitalisation: the year's interest is
    of the days before it and stays, the capitalisation goes (C. com. L622-28). The same of an
    earlier one, though it takes no interest: a judge's delay had left none since 15/08."""
    w = _capitalised("01/08", "02/10")
    learn(w, opening("01/10", "liquidation"))
    w.night(d("05/10"), **CAP_CLOSES, blocked=True)
    assert (w.balance(LATE), w.balance(CONTRACT), w.balance(CAP)) == (140_835, 6_846, 0)
    w = world("example-2.d1", _delay("15/08", "30/09"))
    w.night(d("02/10"), **CAP_CLOSES)
    # 318 days of 19 560,47 at 7,20 %, 1 227,00
    assert (w.balance(CAP), w.balance(CONTRACT), w.balance(LATE)) == (122_700 + 6_846, 0, 0)
    learn(w, opening("20/09", "liquidation"))
    w.night(d("05/10"), **CAP_CLOSES, blocked=True)
    assert (w.balance(CAP), w.balance(CONTRACT), w.balance(LATE)) == (0, 6_846, 122_700)


def test_a_forfeiture_takes_a_capitalisation_back() -> None:
    w = _capitalised("01/08", "01/11")
    learn(w, f.Event("F", "interest_forfeiture", d("02/11")))
    decision = w.night(d("05/11"), **CAP_CLOSES)
    assert w.booked() == [] and decision.reasons == ()


def test_a_forfeiture_keeps_a_capitalisation_payments_took() -> None:
    w = _capitalised("01/08", "01/11")
    w.pay("P1", d("02/11"), 300_000)
    learn(w, f.Event("F", "interest_forfeiture", d("03/11")))
    decision = w.night(d("05/11"), **CAP_CLOSES)
    # the 1 408,35 and the 68,46 it moved, October's 128,64, and the indemnity
    assert [(x.code, x.component, x.amount_minor) for x in decision.reasons] == [
        (po.INTEREST_FORFEITED, CONTRACT, 6_846),
        (po.INTEREST_FORFEITED, LATE, 140_835 + 12_864),
        (po.INTEREST_FORFEITED, CLAUSE, 98_145),
        (po.INTEREST_FORFEITED, CAP, 0),
        (po.RESTATEMENT, None, 0),
    ]


def test_a_forfeiture_of_one_loan_is_said_of_its_capitalisation() -> None:
    w = _capitalised("01/08", "01/11")
    item = w.facts.items[0].id
    w.pay("P1", d("02/11"), 300_000)
    learn(w, f.Event("F", "interest_forfeiture", d("03/11"), item_id=item))
    decision = w.night(d("05/11"), **CAP_CLOSES)
    assert po.Reason(po.REVIEW, po.INTEREST_FORFEITED, 0, item, CAP) in decision.reasons


def test_a_new_capitalisation_is_checked_when_nothing_goes_down() -> None:
    """The contract interest is claimed from the origin only since 06/08: the ledger's payment of
    500,00 € took late interest alone, the calculation's 68,46 of the instalment first. It
    capitalises 976,81 of late interest on 01/10, where the ledger holds 908,35."""
    w = world("example-2.d1")
    policy = w.facts.claim_policies[0]
    learn(w, claim_policies=(replace(policy, claimed=policy.claimed - {CONTRACT}),))
    w.night(d("02/08"), **CAP_CLOSES)
    w.pay("P1", d("05/08"), 50_000)
    learn(w, claim_policies=(policy,))
    w.night(d("06/08"), **CAP_CLOSES)
    [cap] = w.replayed(d("02/10")).capitalisations
    assert cap.moves == ((LATE, 97_681),)
    decision = w.night(d("02/10"), **CAP_CLOSES)
    assert (w.balance(LATE), w.balance(CONTRACT), w.balance(CAP)) == (90_835, 6_846, 0)
    item = w.facts.items[0].id
    assert decision.reasons[0] == po.Reason(po.REVIEW, po.ALREADY_PAID, 0, item, CAP)


def test_a_point_blocked_takes_a_capitalisation_back() -> None:
    """The acceleration recorded again without its notice, « Bloqué »: the engine gives 0 for the
    late interest and the indemnity, and capitalises nothing. All of it goes; the 68,46 due before
    the acceleration stay."""
    w = _capitalised("01/08", "01/11")
    alone = f.Event("DT-2", "acceleration", date(2025, 9, 30), details={})
    w.facts = replace(w.facts, events=(alone,))
    r = w.replayed(d("05/11"))
    assert any(s.blocks for s in r.statuses) and r.capitalisations == ()
    w.night(d("05/11"), **CAP_CLOSES)
    assert (w.balance(LATE), w.balance(CONTRACT), w.balance(CAP)) == (0, 6_846, 0)
    assert w.balance(CLAUSE) == 0


def test_a_new_capitalisation_never_holds_booked_interest_back() -> None:
    """The same payment and the same delay, learnt once 1 292,60 were booked, on 02/10: the 1 172,99
    the payment took stay, no more. The 113,80 to capitalise would need 1 286,79."""
    w = _capitalised("01/08")
    w.pay("P1", d("05/08"), 150_000)
    w.night(d("02/09"), **CAP_CLOSES)
    assert sum(w.series(LATE).values()) == 129_260
    delay = {"from": "2025-11-01", "to": "2026-08-31", "reduced_rate": False}
    learn(w, f.Event("DELAY", "judicial_delay", date(2025, 11, 1), details=delay))
    w.night(d("02/10"), **CAP_CLOSES)
    assert not [b for b in w.live() if b.entry.kind == "capitalisation"]
    assert sum(w.series(LATE).values()) == 117_299


# -- what is never in the plan, the statuses -------------------------------------------------------


def test_what_an_entry_is_has_the_name_the_loader_must_write() -> None:
    """Plan §13: the key of an entry read back from the ledger is written the same way."""
    w = _capitalised("01/08", "31/10")
    item = w.facts.items[0].id
    charge = [c.rule_id for c in w.replayed(d("31/10")).charges]
    assert {(b.entry.kind, b.entry.key) for b in w.live()} == {
        ("accrual", "accrual"),
        ("charge", f"charge:{charge[0]}:{item}"),
        ("capitalisation", f"capitalisation:{item}"),
    }


def test_engine_entries_hold_no_allocation() -> None:
    w = paid_in_june()
    r = w.replayed(d("15/08"))
    assert {e.kind for e in pl.engine_entries(r, r.posting_dates)} == {"accrual", "charge"}
    assert {e.kind for e in pl.target_entries(r)} == {"accrual", "charge", "allocation"}


def test_one_status_the_worst_first() -> None:
    """A judgment with a payment stays hors calcul; a missing rate with a payment is under review,
    « provisoire » staying among its reasons."""
    assert po.status([]) == "ok"
    order = ["provisional", "review_pending", "hors_calcul", "blocked"]
    for n, state in enumerate(order):
        assert po.status(order[: n + 1]) == state

    def of(w: World, day: str) -> tuple[str, set[str]]:
        r = w.replayed(d(day))
        states = [
            *(s.state for s in r.statuses if not s.bears_nothing),
            *(x.state for x in w.decide(d(day), **STATE).reasons),
        ]
        return po.status(states), set(states)

    judged = paid_in_june()
    learn(judged, f.Event("J", "judgment", d("10/08")))
    assert of(judged, "15/08") == (po.HORS_CALCUL, {po.HORS_CALCUL, po.REVIEW})
    late = paid_in_june()
    assert of(late, "15/02/27")[0] == po.REVIEW


# -- the ledger's own model of them (`ledger.model`) -----------------------------------------------

ENTITY = uuid.UUID("00000000-0000-0000-0000-0000000000f0")


def _draft(e: pl.Entry, key: str = "eng:r1:A:1", **changed: Any) -> EntryDraft:
    """The entry as the ledger takes it: its receivable lines, and one owner-claim line per
    component."""
    items = {x.item_id: uuid.uuid5(uuid.NAMESPACE_URL, x.item_id) for x in e.lines}
    lines = [
        Line(
            Book.DEBTOR_RECEIVABLE, x.amount_minor, "EUR", items[x.item_id], Component(x.component)
        )
        for x in e.lines
    ]
    per: dict[str, int] = {}
    for x in e.lines:
        per[x.component] = per.get(x.component, 0) + x.amount_minor
    lines += [
        Line(Book.OWNER_CLAIM, -a, "EUR", component=Component(c)) for c, a in per.items() if a
    ]
    given: dict[str, Any] = {
        "organization_id": ENTITY,
        "entry_type": EntryType(e.kind),
        "effective_date": e.date,
        "idempotency_key": key,
        "lines": tuple(lines),
        "account_id": ENTITY,
        "source_type": "engine",
        "engine_version": "engine-1",
        "rule_pack_version_id": ENTITY,
        "inputs_hash": "a" * 64,
    }
    return EntryDraft(**{**given, **changed})


def test_the_ledger_takes_every_entry_the_engine_posts() -> None:
    kinds = set()
    for w in (paid_in_june(), _loan(), _capitalised("01/08", "31/10"), _two_invoices()):
        nights(w, "31/12")
        for b in w.live():
            _draft(b.entry, b.idempotency_key).validate_set()
            kinds.add(b.entry.kind)
    assert kinds == {"accrual", "charge", "capitalisation"}


def test_the_ledger_refuses_an_engine_entry_out_of_shape() -> None:
    line = pl.EntryLine

    def entry(kind: str, *lines: tuple[str, str, int]) -> pl.Entry:
        return pl.Entry(kind, d("01/08"), kind, tuple(line(*x) for x in lines))

    good = _draft(entry("accrual", ("I", PENALTY, 100)))
    good.validate_set()
    for changed in (
        {"source_type": "bank_statement", "source_id": "S"},
        {"source_type": None},
        {"engine_version": None},
        {"rule_pack_version_id": None},
        {"inputs_hash": None},
        {"inputs_hash": "A" * 64},
        {"account_id": None},
        {"client_organization_id": ENTITY},
        {"payment_id": ENTITY},
        {"lines": good.lines[:1]},
    ):
        with pytest.raises(InvalidRequestError):
            replace(good, **changed).validate_set()
    receivable, owner = good.lines
    with pytest.raises(UnbalancedEntryError):
        replace(good, lines=(replace(receivable, amount_minor=101), owner)).validate_set()
    other = replace(owner, component=Component.LATE_INTEREST)
    with pytest.raises(MirrorBrokenError):
        replace(good, lines=(receivable, other)).validate_set()
    pool = Line(Book.UNALLOCATED_PAYMENT, -100, "EUR")
    with pytest.raises(ScopeError):
        replace(good, lines=(receivable, pool)).validate_set()
    # only an engine entry says it is the engine's
    allocation = replace(good, entry_type=EntryType.ALLOCATION, payment_id=ENTITY)
    with pytest.raises(InvalidRequestError, match="only an engine entry"):
        allocation.validate_set()
    for wrong in (
        entry("accrual", ("I", PENALTY, -100)),
        entry("accrual", ("I", PENALTY, 100), ("I", FLAT, 1)),
        entry("accrual", ("I", CAP, 100)),
        entry("accrual", ("I", PRINCIPAL, 100)),
        entry("charge", ("I", FLAT, -4_000)),
        entry("charge", ("I", PENALTY, 4_000)),
        entry("capitalisation", ("I", LATE, -100), ("J", CAP, 100)),
        entry("capitalisation", ("I", LATE, -100), ("I", CAP, 90)),
        entry("capitalisation", ("I", LATE, -9), ("I", CAP, 9), ("J", LATE, -9), ("J", CAP, 8)),
        entry("capitalisation", ("I", LATE, 100), ("I", CAP, -100)),
        entry("capitalisation", ("I", INDEMNITY, -100), ("I", CAP, 100)),
        entry("capitalisation", ("I", PRINCIPAL, -100), ("I", CAP, 100)),
    ):
        with pytest.raises(EngineGuardError):
            _draft(wrong).validate_set()
    _draft(entry("accrual", ("I", PENALTY, 1))).validate_set()
    _draft(entry("charge", ("I", "enforcement_cost", 1))).validate_set()
    _draft(entry("capitalisation", ("I", "accrued_interest", -1), ("I", CAP, 1))).validate_set()
    with pytest.raises(InvalidRequestError, match="out of range: 0"):
        _draft(entry("accrual", ("I", PENALTY, 100), ("J", PENALTY, 0))).validate_set()


def test_the_ledger_s_components_are_the_engine_s() -> None:
    assert {str(c): packs.COMPONENTS[str(c)] for c in Component} == dict(packs.COMPONENTS)
    families = {c: packs.COMPONENTS[str(c)] for c in Component if c not in SELLER_COMPONENTS}
    assert {c for c, x in families.items() if x == "interest"} == {
        *ACCRUED_COMPONENTS,
        Component.CAPITALISED_INTEREST,
    }
    assert {c for c, x in families.items() if x != "interest"} == CHARGED_COMPONENTS
