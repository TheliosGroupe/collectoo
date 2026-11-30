"""M3b-1 (plan docs/design/m3b-1-plan.md §3; ADR-0015 « Left open », MATH-LAW-2): the engine reads a
pack's `inputs:` block — a `required` input missing (or required by `required_if` and missing)
blocks the file, a value outside `values` blocks it too, a value outside `allowed` makes it hors
calcul — and the creditor terms' clause « multiple du taux légal » (`times_term`), on the committed
b2b_invoice pack. Amounts as segments (base, rate, days, basis), as test_engine_rules.py."""

from __future__ import annotations

from datetime import date
from functools import cache

from engine_helpers import B2B, PRO, b2b, edited_pack, pro, run, with_

from collectoo_worker import rule_packs
from collectoo_worker.engine import facts as f
from collectoo_worker.engine.packs import Pack
from collectoo_worker.engine.replay import Replay

REAL_B2B = rule_packs.RULE_PACKS / "b2b_invoice.commercial_b2b" / "2019-04-26.r1.yaml"


@cache
def real_b2b() -> Pack:
    return rule_packs.load_file(REAL_B2B)


def statuses(r: Replay) -> set[tuple[str, str, str | None, str | None, str]]:
    return {(s.state, s.reason, s.item_id, s.component, s.detail) for s in r.statuses}


def rates(r: Replay) -> list[tuple[date, date, int]]:
    return [(x.start, x.end, x.rate_micro) for x in r.lines if x.component == "late_penalty"]


# -- required, required_if, values ---------------------------------------------------------------


def test_a_missing_required_input_blocks_the_file() -> None:
    r = run(b2b(clause=None), B2B, date(2026, 9, 30))
    assert not r.computable
    assert r.lines == () and r.charges == () and r.cash == ()
    assert statuses(r) == {
        ("blocked", "input_missing", None, None, "creditor_terms.penalty_clause")
    }


def test_an_item_input_is_required_of_the_items_the_rules_name() -> None:
    """item.due_date is required of every invoice (the kind the pack's rules name): one invoice
    without it blocks the file; a credit note without one does not."""
    two = (
        f.Item("F-1", "invoice", due_date=date(2026, 4, 1), issue_date=date(2026, 3, 2)),
        f.Item("F-2", "invoice", due_date=None, issue_date=date(2026, 3, 2)),
    )
    r = run(b2b(items=two), B2B, date(2026, 9, 30))
    assert not r.computable
    assert statuses(r) == {("blocked", "input_missing", "F-2", None, "item.due_date")}
    with_note = (
        f.Item("F-1", "invoice", due_date=date(2026, 4, 1), issue_date=date(2026, 3, 2)),
        f.Item("AV-1", "credit_note", due_date=None, issue_date=date(2026, 3, 20)),
    )
    openings = (
        f.Delta("F-1", "principal", date(2026, 3, 2), 1_200_000),
        f.Delta("AV-1", "principal", date(2026, 3, 2), -10_000),
    )
    ok = run(b2b(items=with_note, openings=openings), B2B, date(2026, 9, 30))
    assert ok.computable and ok.lines


def test_required_if_its_condition_holds() -> None:
    """creditor_terms.cgv_rate_percent is required when the clause is a CGV rate."""
    r = run(b2b(clause="cgv_rate", cgv=None), B2B, date(2026, 9, 30))
    assert not r.computable
    assert statuses(r) == {
        ("blocked", "input_missing", None, None, "creditor_terms.cgv_rate_percent")
    }
    fine = run(b2b(clause="cgv_rate", cgv="10"), B2B, date(2026, 9, 30))
    assert fine.computable


def test_a_value_outside_values_blocks_the_file() -> None:
    r = run(b2b(clause="bogus"), B2B, date(2026, 9, 30))
    assert not r.computable
    assert statuses(r) == {
        ("blocked", "input_invalid", None, None, "creditor_terms.penalty_clause")
    }


def test_a_value_outside_allowed_is_hors_calcul_from_the_servicing_start() -> None:
    """The professional-loan fixture allows `rate_type: [fixed]`; a stepped rate is none of the
    universal causes (variable, actuarial), so only the inputs block makes it hors calcul."""
    facts = pro(terms={"rate_type": "stepped"})
    r = run(facts, PRO, date(2026, 11, 1))
    assert r.frozen_from == facts.servicing_start
    assert (
        "hors_calcul",
        "input_not_allowed",
        None,
        None,
        "contract_terms.rate_type",
    ) in statuses(r)
    assert r.lines == () and r.schedule_interest == ()


def test_an_allowed_violation_and_a_judgment_the_earliest_wins() -> None:
    """UIO-8: a judgment and an input outside `allowed`: hors calcul from the earlier of the two —
    the servicing start when the judgment is later, the judgment's day when it is earlier."""
    base = pro(terms={"rate_type": "stepped"})
    judgment = f.Event("J", "judgment", date(2025, 10, 15), details={"court": "TC"})
    later = with_(base, events=(*base.events, judgment))
    r = run(later, PRO, date(2026, 11, 1))
    assert r.frozen_from == base.servicing_start
    first = next(s for s in r.statuses if s.state == "hors_calcul")
    assert (first.reason, first.since) == ("input_not_allowed", base.servicing_start)
    earlier = with_(
        base, events=(*base.events, f.Event("J0", "judgment", date(2025, 8, 1), details={}))
    )
    r0 = run(earlier, PRO, date(2026, 11, 1))
    assert r0.frozen_from == date(2025, 8, 1)
    first0 = next(s for s in r0.statuses if s.state == "hors_calcul")
    assert (first0.reason, first0.since) == ("judgment", date(2025, 8, 1))


def test_an_absent_optional_input_blocks_nothing() -> None:
    pack = edited_pack(
        B2B,
        (
            "  item.due_date: {type: date, required: true}",
            "  item.due_date: {type: date, required: true}\n"
            "  item.issue_date: {type: date, required: false}",
        ),
    )
    items = (f.Item("F-1", "invoice", due_date=date(2026, 4, 1), issue_date=None),)
    r = run(b2b(items=items), B2B, date(2026, 9, 30), pack=pack)
    assert r.computable and r.lines


# -- the clause « multiple du taux légal » (times_term) ------------------------------------------


def test_a_legal_rate_multiple_reads_each_semester_s_legal_rate() -> None:
    """« 3 fois le taux légal »: 3 x 2,62 % = 7,86 % in 2026-H1, 3 x 2,75 % = 8,25 % in 2026-H2, the
    creditor's category (« autres cas »), per semester (OQ-54 default)."""
    facts = with_(b2b(), creditor_terms=f.CreditorTerms("legal_rate_multiple", None, "3"))
    r = run(facts, B2B, date(2026, 9, 30), pack=real_b2b())
    assert rates(r) == [
        (date(2026, 4, 2), date(2026, 7, 1), 7_860_000),
        (date(2026, 7, 1), date(2026, 9, 30), 8_250_000),
    ]
    assert "below_floor" not in {n.code for n in r.notes}


def test_a_multiple_below_three_is_applied_as_written_with_a_note() -> None:
    facts = with_(b2b(), creditor_terms=f.CreditorTerms("legal_rate_multiple", None, "2"))
    r = run(facts, B2B, date(2026, 9, 30), pack=real_b2b())
    assert rates(r) == [
        (date(2026, 4, 2), date(2026, 7, 1), 5_240_000),
        (date(2026, 7, 1), date(2026, 9, 30), 5_500_000),
    ]
    floors = {(n.date, n.detail) for n in r.notes if n.code == "below_floor"}
    assert floors == {
        (date(2026, 1, 1), "5.24 % < 7.86 %"),
        (date(2026, 7, 1), "5.50 % < 8.25 %"),
    }


def test_a_multiple_is_required_with_its_clause() -> None:
    facts = with_(b2b(), creditor_terms=f.CreditorTerms("legal_rate_multiple", None, None))
    r = run(facts, B2B, date(2026, 9, 30), pack=real_b2b())
    assert not r.computable
    assert statuses(r) == {
        ("blocked", "input_missing", None, None, "creditor_terms.cgv_legal_multiple")
    }


def test_a_multiple_beyond_six_decimals_of_a_rate_is_refused() -> None:
    """3,333333 x 2,62 % has more than six decimals: blocked (design §8.4), never rounded."""
    facts = with_(b2b(), creditor_terms=f.CreditorTerms("legal_rate_multiple", None, "3.333333"))
    r = run(facts, B2B, date(2026, 9, 30), pack=real_b2b())
    assert ("blocked", "rate_precision") in {(s.state, s.reason) for s in r.statuses}
