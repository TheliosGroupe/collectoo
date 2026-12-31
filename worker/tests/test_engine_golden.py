"""The golden harness (ROADMAP M3-12; design §14.1; plan docs/design/m3a-4-plan.md §4): every case
under worker/tests/golden/<claim_type>/ passes to the cent, the diff is readable line by line, and a
new case needs no code."""

from __future__ import annotations

from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from fractions import Fraction
from functools import cache
from pathlib import Path
from typing import Any

import pytest
import yaml

from collectoo_worker import engine_db, golden
from collectoo_worker.engine import harness, posting, value_dates
from collectoo_worker.engine.daycount import day_count
from collectoo_worker.engine.facts import Facts
from collectoo_worker.engine.plan import engine_entries
from collectoo_worker.engine.replay import CashResult, Replay, replay

CASES = golden.case_paths()


def test_the_cases_are_found() -> None:
    names = {p.stem for p in CASES}
    for n in (1, 2, 3, 4):
        assert f"example-{n}.d1" in names, n
        assert f"example-{n}.as-written" in names, n
    assert {p.parent.name for p in CASES} == {
        "consumer_instalment_loan",
        "professional_loan",
        "b2b_invoice",
        "b2c_invoice",
    }
    assert not any(p.name == "SIGNOFF.yaml" for p in CASES)


@cache
def _outcome(path: Path) -> golden.Outcome:
    return golden.run_case(path)


@pytest.mark.parametrize("path", CASES, ids=[f"{p.parent.name}/{p.stem}" for p in CASES])
def test_golden_case(path: Path) -> None:
    outcome = _outcome(path)
    assert outcome.diffs == [], "\n" + "\n".join(outcome.diffs)


# -- the posting (plan docs/design/m3c-1-plan.md §7 « Golden ») ------------------------------------


def _ends_of_months(after: date, until: date) -> tuple[date, ...]:
    """The closes: the 1st of each month from the one after our start, and the calculation date."""
    months = range(after.year * 12 + after.month, until.year * 12 + until.month)
    return (*(d for m in months if (d := date(m // 12, m % 12 + 1, 1)) > after), until)


def _money(result: Replay) -> list[posting.Move]:
    """The payments as the calculation splits them, and their returns."""
    out = []
    for c in result.cash:
        back = None if c.returned_on is None else max(c.returned_on, c.date)
        for x in c.lines:
            out.append(posting.Move(x.item_id, x.component, c.date, -x.amount_minor, c.cash_id))
            if back is not None and back <= result.through:
                taken = posting.Move(x.item_id, x.component, back, x.amount_minor, c.cash_id, True)
                out.append(taken)
    return out


def _owed(result: Replay, moves: list[posting.Move], day: date) -> dict[tuple[str, str], int]:
    """Every balance on `day` read from the calculation's own lists: each line summed day by day in
    exact fractions and rounded once, the instalments due, the charges, the capitalisations, and
    what is not the engine's."""
    out: dict[tuple[str, str], int] = defaultdict(int)
    for x in result.lines:
        exact, d = Fraction(0), x.start
        while x.day_count == "calendar" and d < min(x.end, day):
            exact += Fraction(x.base_minor * x.rate_micro, 100 * 10**6 * x.basis)
            d += timedelta(days=1)
        if x.day_count != "calendar" and x.start < day:
            days = day_count(x.start, min(x.end, day), x.day_count)
            exact = Fraction(x.base_minor * x.rate_micro * days, 100 * 10**6 * x.basis)
        out[(x.item_id, x.component)] += (2 * exact.numerator + exact.denominator) // (
            2 * exact.denominator
        )
    for p in result.schedule_interest:
        out[(p.item_id, p.component)] += p.amount_minor if p.date <= day else 0
    for c in result.charges:
        out[(c.item_id, c.component)] += c.amount_minor if c.date <= day and not c.held else 0
    for k in result.capitalisations:
        if k.date <= day:
            out[(k.item_id, "capitalised_interest")] += k.amount_minor
            for component, amount in k.moves:
                out[(k.item_id, component)] -= amount
    for m in moves:
        out[m.key] += m.amount_minor if m.date <= day else 0
    return {key: amount for key, amount in out.items() if amount}


@pytest.mark.parametrize("path", CASES, ids=[f"{p.parent.name}/{p.stem}" for p in CASES])
def test_a_golden_case_posted_month_by_month_is_its_calculation(path: Path) -> None:
    """Every case that is computed, its months closed one after the other: what is not the engine's
    and the engine's entries give the calculation's balances on every posting date and on the
    calculation date; every accrual adds something. A file one point of which is blocked books
    nothing new (plan §2.4 row 15)."""
    outcome = _outcome(path)
    result, facts = outcome.result, outcome.case.facts
    if not result.computable:
        return
    moves = [posting.Move(x.item_id, x.component, x.date, x.amount_minor) for x in facts.deltas]
    moves += _money(result)
    state = posting.State(
        start=facts.servicing_start,
        through=result.through,
        legal_regime=facts.legal_regime,
        closes=_ends_of_months(facts.servicing_start, result.through),
    )
    days = posting.dates(result, moves, state)
    entries = engine_entries(result, days)
    assert days[-1] == result.through
    assert all(x.amount_minor > 0 for e in entries if e.kind == "accrual" for x in e.lines)
    for day in days:
        booked: dict[tuple[str, str], int] = defaultdict(int)
        for m in moves:
            booked[m.key] += m.amount_minor if m.date <= day else 0
        for e in entries:
            for x in e.lines:
                booked[(x.item_id, x.component)] += x.amount_minor if e.date <= day else 0
        assert {k: a for k, a in booked.items() if a} == _owed(result, moves, day), day
    assert _owed(result, moves, result.through) == dict(result.balances)
    decision = posting.decide(result, posting.Ledger((), tuple(moves)), state, facts.events)
    if any(s.blocks for s in result.statuses):
        assert decision.plan is None
    elif not any(e.kind == "interest_forfeiture" for e in facts.events):
        assert decision.reasons == ()
        assert [x.entry for x in (decision.plan.postings if decision.plan else ())] == list(entries)


def test_both_conventions_of_each_example_differ_as_d1_says() -> None:
    """D1: under the as-written convention the first day is the triggering date itself, so each
    example's interest is higher than under D1 (design §12)."""
    for n in (1, 2, 3, 4):
        (d1,) = [p for p in CASES if p.stem == f"example-{n}.d1"]
        (aw,) = [p for p in CASES if p.stem == f"example-{n}.as-written"]
        total_d1 = golden.run_case(d1).result.totals()["total"]
        total_aw = golden.run_case(aw).result.totals()["total"]
        assert total_d1 < total_aw, n


def _example_3() -> Path:
    (path,) = [p for p in CASES if p.stem == "example-3.d1"]
    return path


def test_the_diff_names_item_component_period_expected_and_obtained_to_the_cent() -> None:
    case = golden.read_case(_example_3())
    doc = yaml.safe_load(_example_3().read_text(encoding="utf-8"))
    doc["expected"]["lines"][1]["amount"] = "24.93"
    doc["expected"]["totals"]["total"] = "7455.55"
    wrong = harness.parse_case(doc, name=case.name, claim_type=case.claim_type)
    diffs = harness.compare(wrong, golden.run_case(_example_3()).result)
    assert "F-2026-118 late_penalty 2026-06-15→2026-07-01 : attendu 24,93, obtenu 24,92" in diffs
    assert "total : attendu 7 455,55, obtenu 7 455,54" in diffs


def test_a_missing_and_an_unexpected_line_are_named() -> None:
    doc = yaml.safe_load(_example_3().read_text(encoding="utf-8"))
    removed = doc["expected"]["lines"].pop(2)
    doc["expected"]["lines"].append({**removed, "from": "2026-07-02", "days": 121})
    case = harness.parse_case(doc, name="example-3.d1", claim_type="b2b_invoice")
    diffs = harness.compare(case, golden.run_case(_example_3()).result)
    assert any("2026-07-02→2026-10-31 : attendu" in d and "absente" in d for d in diffs), diffs
    assert any("2026-07-01→2026-10-31 : inattendue" in d for d in diffs), diffs


def test_the_b2b_prescriptions_are_told_apart_by_their_reference() -> None:
    """M3b-1 review round 2 (C. postes et comm. électr. L34-2): example 3's invoice carries two
    prescriptions, C. com. L110-4 I's five years and the one year of the sums due for an operator's
    electronic communications services (C. postes et comm. électr. L34-2 al. 2). Each expected
    line names its `ref`; one without it is refused as ambiguous, a wrong date is named with its
    reference."""
    result = golden.run_case(_example_3()).result
    assert [(x.kind, x.refs[0], x.date.isoformat()) for x in result.limitation] == [
        ("prescription", "l110_4", "2031-04-01"),
        ("prescription", "cpce_l34_2", "2027-04-01"),
    ]
    doc = yaml.safe_load(_example_3().read_text(encoding="utf-8"))
    doc["expected"]["limitation"][1]["date"] = "2031-04-01"
    wrong = harness.parse_case(doc, name="example-3.d1", claim_type="b2b_invoice")
    assert harness.compare(wrong, result) == [
        "F-2026-118 prescription cpce_l34_2 : attendue 2026-04-01 / 2031-04-01 / 2027-04-01,"
        " obtenue 2026-04-01 / 2027-04-01 / 2027-04-01"
    ]
    del doc["expected"]["limitation"][1]["ref"]
    del doc["expected"]["limitation"][0]
    vague = harness.parse_case(doc, name="example-3.d1", claim_type="b2b_invoice")
    assert harness.compare(vague, result) == [
        "F-2026-118 prescription : 2 lignes, `ref` à préciser",
        "F-2026-118 prescription l110_4 : inattendue (2031-04-01)",
        "F-2026-118 prescription cpce_l34_2 : inattendue (2027-04-01)",
    ]


def test_a_limitation_line_is_named_by_its_first_reference_only() -> None:
    """M3b-1 review round 2 (PR #59's verifier, a surviving mutant): an expected line's `ref` names
    the line whose FIRST reference it is — the text that states the period — never one that merely
    cites it further on. Example 3's five years cite C. civ. 2224 second, and both lines cite C.
    civ. 2241: neither names a line."""
    result = golden.run_case(_example_3()).result
    doc = yaml.safe_load(_example_3().read_text(encoding="utf-8"))
    del doc["expected"]["limitation"][1]
    doc["expected"]["limitation"][0]["ref"] = "c_civ_2224"
    second = harness.parse_case(doc, name="example-3.d1", claim_type="b2b_invoice")
    assert harness.compare(second, result) == [
        "F-2026-118 prescription c_civ_2224 : attendue 2031-04-01, absente",
        "F-2026-118 prescription l110_4 : inattendue (2031-04-01)",
        "F-2026-118 prescription cpce_l34_2 : inattendue (2027-04-01)",
    ]
    doc["expected"]["limitation"][0]["ref"] = "c_civ_2241"
    shared = harness.parse_case(doc, name="example-3.d1", claim_type="b2b_invoice")
    assert harness.compare(shared, result) == [
        "F-2026-118 prescription c_civ_2241 : attendue 2031-04-01, absente",
        "F-2026-118 prescription l110_4 : inattendue (2031-04-01)",
        "F-2026-118 prescription cpce_l34_2 : inattendue (2027-04-01)",
    ]


def test_a_variant_case_runs_on_the_variant_which_differs_from_its_pack_by_one_line() -> None:
    """M3b-2 review round 5 (new:engine-seller-skip-flag-mutant-survives): a case whose `pack.from`
    is `variant` runs on `worker/tests/fixtures/rule_packs/variants/`, a test copy of the committed
    pack that differs from it by its header comment and the one value it varies — so its figures
    stay those of the committed pack's rules but for that value."""
    [path] = [p for p in CASES if p.stem == "seller-included-before-start.skip-false"]
    case = golden.read_case(path)
    assert case.pack.source == "variant"
    variant = golden.pack_for(case)
    committed = golden.pack_for(case, variants=golden.RULE_PACKS)
    assert variant.content["pre_cutoff"]["skip_if_seller_included"] is False
    assert committed.content["pre_cutoff"]["skip_if_seller_included"] is True
    assert {**variant.content, "pre_cutoff": committed.content["pre_cutoff"]} == committed.content

    def body(p: Path) -> list[str]:
        lines = p.read_text(encoding="utf-8").splitlines()
        return lines[lines.index("schema: rule-pack/1") :]

    rel = Path(case.pack.code) / "2016-10-01.r1.yaml"
    changed = [
        (a, b)
        for a, b in zip(
            body(golden.RULE_PACKS / rel), body(golden.VARIANT_PACKS / rel), strict=True
        )
        if a != b
    ]
    line = (
        "pre_cutoff: {by_claim_policy: true, base: cutoff_principal, skip_if_seller_included: %s}"
    )
    assert changed == [(line % "true", line % "false")]
    assert sorted(
        p.relative_to(golden.VARIANT_PACKS) for p in golden.VARIANT_PACKS.rglob("*.yaml")
    ) == [rel]


def _tree(tmp_path: Path) -> Path:
    root = tmp_path / "golden"
    (root / "b2c_invoice").mkdir(parents=True)
    return root


def test_a_new_case_needs_no_code(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    (src,) = [p for p in CASES if p.stem == "example-4.d1"]
    text = src.read_text(encoding="utf-8").replace("case: example-4.d1", "case: dropped-in")
    (root / "b2c_invoice" / "dropped-in.yaml").write_text(text, encoding="utf-8")
    report = golden.run(root)
    assert [(o.path.name, o.diffs) for o in report.outcomes] == [("dropped-in.yaml", [])]
    assert report.to_validate == 1


def test_the_runner_prints_the_diff_and_the_count_to_validate(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _tree(tmp_path)
    (src,) = [p for p in CASES if p.stem == "example-4.d1"]
    text = src.read_text(encoding="utf-8").replace("case: example-4.d1", "case: wrong")
    text = text.replace('amount: "3.29"', 'amount: "3.30"')
    (root / "b2c_invoice" / "wrong.yaml").write_text(text, encoding="utf-8")
    assert golden.main(["run", "--root", str(root)]) == 1
    out = capsys.readouterr().out
    assert "FAC-2026-480 legal_interest 2026-07-01→2026-09-30 : attendu 3,30, obtenu 3,29" in out
    assert "1 cas à valider" in out
    assert golden.main(["run"]) == 0


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ('amount: "3.29"', "amount: 3.29", "float"),
        ('amount: "3.29"', 'amount: "3.291"', "two decimals"),
        ('rate: "2.75"', 'rate: "2.7500001"', "six decimals"),
        ("schema: golden-case/1", "schema: golden-case/9", "schema"),
        ("case: example-4.d1", "case: another-name", "file name"),
        ("as_of: 2026-09-30", "as_of: 30/09/2026", "date"),
        ("  claim_policy:", "  unknown_key: 1\n  claim_policy:", "unknown"),
        ("from: fixture}", "from: elsewhere}", "fixture, variant or rule_packs"),
    ],
)
def test_malformed_cases_are_refused_with_their_reason(
    tmp_path: Path, old: str, new: str, message: str
) -> None:
    root = _tree(tmp_path)
    (src,) = [p for p in CASES if p.stem == "example-4.d1"]
    text = src.read_text(encoding="utf-8")
    assert old in text
    path = root / "b2c_invoice" / "example-4.d1.yaml"
    path.write_text(text.replace(old, new, 1), encoding="utf-8")
    with pytest.raises(harness.CaseInvalid, match=message):
        golden.read_case(path)


def test_a_case_with_rate_overrides_is_never_validated(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    (src,) = [p for p in CASES if p.stem == "missing-rate"]
    text = src.read_text(encoding="utf-8").replace(
        "status: TO_VALIDATE", "status: {VALIDATED: {by: Jean Martin, date: 2026-12-01, source: x}}"
    )
    path = root / "b2c_invoice" / "missing-rate.yaml"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(harness.CaseInvalid, match="synthetic rates"):
        golden.read_case(path)


@pytest.mark.parametrize(
    ("section", "index", "edit", "message"),
    [
        ("lines", 0, {"rate_percent": "9.99"}, "rate_percent: unknown key"),
        ("lines", 0, {"dayz": 999}, "dayz: unknown key"),
        ("charges", 0, {"hold": True}, "hold: unknown key"),
        ("lines", 0, {"amount": None}, "amount: missing"),
        ("lines", 0, {"from": None}, "from: missing"),
        ("statuses", None, {"state": "blocked"}, "reason: missing"),
        ("totals", None, {"grand_total": "1.00"}, "grand_total: unknown key"),
    ],
)
def test_an_expected_entry_with_a_mistyped_or_missing_key_is_refused(
    section: str, index: int | None, edit: dict[str, object], message: str
) -> None:
    """Review round 1 (ENG-8): a key the runner does not compare is refused, never ignored, and a
    missing one is named instead of a KeyError."""
    doc = yaml.safe_load(_example_3().read_text(encoding="utf-8"))
    if section == "statuses":
        doc["expected"]["statuses"] = [edit]
    elif section == "totals":
        doc["expected"]["totals"].update(edit)
    else:
        entry = doc["expected"][section][index]
        for k, v in edit.items():
            if v is None:
                entry.pop(k)
            else:
                entry[k] = v
    with pytest.raises(harness.CaseInvalid, match=message):
        harness.parse_case(doc, name="example-3.d1", claim_type="b2b_invoice")


def test_a_capitalisation_diff_is_in_euros() -> None:
    (path,) = [p for p in CASES if p.stem == "example-2.d1"]
    doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    doc["expected"]["capitalisations"][0]["moves"]["late_interest"] = "1408.36"
    case = harness.parse_case(doc, name="example-2.d1", claim_type="professional_loan")
    diffs = harness.compare(case, golden.run_case(path).result)
    assert any("late_interest 1 408,36" in d and "late_interest 1 408,35" in d for d in diffs), (
        diffs
    )


def test_a_case_on_a_day_count_its_pack_refuses_is_invalid(tmp_path: Path) -> None:
    """The consumer pack refuses 360-day bases (Cass. 1re civ. 19 juin 2013; design §7.5): a case
    cannot encode such a figure as expected (review round 1, MATH-LAW-7)."""
    root = tmp_path / "golden"
    (root / "consumer_instalment_loan").mkdir(parents=True)
    (src,) = [p for p in CASES if p.stem == "example-1.d1"]
    text = src.read_text(encoding="utf-8").replace("year: calendar", "year: ACT/360")
    path = root / "consumer_instalment_loan" / "example-1.d1.yaml"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(harness.CaseInvalid, match="refuse"):
        golden.run_case(path)


# -- M3b-1: a case states the notes it expects (ADR-0015 « Left open », ENG-8) ---------------------


def _below_floor() -> Path:
    (path,) = [p for p in CASES if p.stem == "cgv-below-floor"]
    return path


def test_expected_notes_are_compared_as_a_set() -> None:
    """A case that lists `expected.notes` is compared in full: a note missing, a note not expected
    and another detail are each a French diff line."""
    doc = yaml.safe_load(_below_floor().read_text(encoding="utf-8"))
    result = golden.run_case(_below_floor()).result
    doc["expected"]["notes"][1]["detail"] = "5.00 % < 8.26 %"
    doc["expected"]["notes"].append({"code": "seller_included", "item": "F-3000"})
    del doc["expected"]["notes"][0]
    case = harness.parse_case(doc, name="cgv-below-floor", claim_type="b2b_invoice")
    diffs = harness.compare(case, result)
    assert "note attendue seller_included F-3000 : absente" in diffs, diffs
    assert any(
        d.startswith("note inattendue below_floor F-3000 late_penalty 2026-01-01") for d in diffs
    ), diffs
    assert any(d.startswith("note below_floor F-3000 late_penalty 2026-07-01") for d in diffs), (
        diffs
    )


def test_a_case_without_expected_notes_does_not_compare_them() -> None:
    doc = yaml.safe_load(_below_floor().read_text(encoding="utf-8"))
    del doc["expected"]["notes"]
    case = harness.parse_case(doc, name="cgv-below-floor", claim_type="b2b_invoice")
    assert harness.compare(case, golden.run_case(_below_floor()).result) == []


def test_an_expected_note_with_a_mistyped_key_is_refused() -> None:
    doc = yaml.safe_load(_below_floor().read_text(encoding="utf-8"))
    doc["expected"]["notes"][0]["details"] = "x"
    with pytest.raises(harness.CaseInvalid, match="details"):
        harness.parse_case(doc, name="cgv-below-floor", claim_type="b2b_invoice")


# -- M3b-1 follow-up (plan docs/design/m3b-1-followup-plan.md §2, §10; brief B4; question 25; OQ-62)
#
# The harness reads a bank payment's `date` as its booking date; with an earlier `value_date`, the
# case has a second reading (`Case.earlier`: each such payment at its value date), used when it
# claims no more than the booking dates on the calculation date, its `as_of`
# (`golden.replay_case`, `value_dates.choose`; review rounds 5 and 6). test_engine_value_date
# covers the choice; here, the harness and the replays.


def _per_invoice() -> Path:
    (path,) = [p for p in CASES if p.stem == "flat-indemnity-per-invoice"]
    return path


def _penalties(result: Replay, item: str) -> int:
    return sum(
        ln.amount_minor
        for ln in result.lines
        if ln.item_id == item and ln.component == "late_penalty"
    )


def _replay(case: harness.Case, facts: Facts) -> Replay:
    return replay(
        facts,
        (golden.pack_for(case),),
        golden.book_for(case),
        through=case.as_of,
        conventions=case.conventions,
    )


def test_a_payment_is_read_at_the_earlier_of_its_booking_and_value_dates() -> None:
    """flat-indemnity-per-invoice's P-A, 1 000,00 € on F-A, booked 2026-06-15 and valued ten days
    earlier: the booking-date reading counts it on 06-15, the earlier-date reading on 06-05; the
    second claims no more on the calculation date and is used: F-A's penalties come to 7,90 €
    (9,99 € at its booking date)."""
    outcome = golden.run_case(_per_invoice())
    assert outcome.diffs == []
    case = outcome.case
    assert case.earlier is not None
    assert {c.id: c.date.isoformat() for c in case.facts.cash}["P-A"] == "2026-06-15"
    assert {c.id: c.date.isoformat() for c in case.earlier.cash}["P-A"] == "2026-06-05"
    assert case.moved == (
        value_dates.Earlier(date(2026, 6, 5), date(2026, 6, 15), date(2026, 6, 5), "value"),
    )
    assert _penalties(outcome.result, "F-A") == 790
    assert _penalties(_replay(case, case.facts), "F-A") == 999
    assert {c.id: c.date for c in case.facts.cash}["P-C"] == {
        c.id: c.date for c in case.earlier.cash
    }["P-C"]  # valued on its booking day: one reading


def test_a_value_date_later_than_the_booking_changes_nothing() -> None:
    doc = yaml.safe_load(_per_invoice().read_text(encoding="utf-8"))
    for row in doc["inputs"]["cash"]:
        if "value_date" in row:
            row["value_date"] = "2026-06-20"
    later = harness.parse_case(doc, name="flat-indemnity-per-invoice", claim_type="b2b_invoice")
    (paid,) = [c for c in later.facts.cash if c.id == "P-A"]
    assert paid.date.isoformat() == "2026-06-15"
    assert (later.earlier, later.moved) == (None, ())


@pytest.mark.parametrize(
    ("kind", "value", "message"),
    [
        ("direct_payment", "2026-06-05", "value_date: a bank payment's"),
        ("netting", "2026-06-05", "value_date: a bank payment's"),
        ("payment", "05/06/2026", "value_date: an ISO date"),
    ],
)
def test_a_value_date_only_on_a_bank_payment(kind: str, value: str, message: str) -> None:
    doc = yaml.safe_load(_per_invoice().read_text(encoding="utf-8"))
    (row,) = [r for r in doc["inputs"]["cash"] if r["id"] == "P-A"]
    row["kind"] = kind
    row["value_date"] = value
    if kind == "netting":
        row["lines"] = [{"item": "F-A", "component": "principal", "amount": "1000.00"}]
    with pytest.raises(harness.CaseInvalid, match=message):
        harness.parse_case(doc, name="flat-indemnity-per-invoice", claim_type="b2b_invoice")


def test_the_harness_counts_a_payment_valued_before_our_start_from_it() -> None:
    """Our start 2026-04-20: P booked 06-15 and valued 04-15 is counted from our start in the
    earlier-date reading (the replay counts no cash before it): the note names our start. Booked on
    our start or before it, a payment has one reading."""
    doc = yaml.safe_load(_case("payment-returned-between-value-and-booking").read_text())
    doc["expected"] = {}
    doc["inputs"]["cash"] = [
        {"id": "P", "date": "2026-06-15", "value_date": "2026-04-15", "amount": "1300.00"},
        {"id": "S", "date": "2026-04-20", "value_date": "2026-04-10", "amount": "1.00"},
    ]
    case = harness.parse_case(
        doc, name="payment-returned-between-value-and-booking", claim_type="b2b_invoice"
    )
    assert case.earlier is not None
    assert [(c.id, c.date.isoformat()) for c in case.earlier.cash] == [
        ("P", "2026-04-15"),
        ("S", "2026-04-20"),
    ]
    assert case.moved == (
        value_dates.Earlier(date(2026, 4, 20), date(2026, 6, 15), date(2026, 4, 15), "start"),
    )


# -- review rounds 1, 2 and 5: a netting between a payment's value and booking dates --------------


def _case(stem: str) -> Path:
    (path,) = [p for p in CASES if p.stem == stem]
    return path


def _netting() -> Path:
    return _case("netting-between-value-and-booking")


def _readings(doc: dict[str, Any]) -> tuple[Replay, Replay, value_dates.Chosen]:
    """The earlier-date reading, the booking-date reading and the choice."""
    case = harness.parse_case(doc, name=str(doc["case"]), claim_type="b2b_invoice")
    assert case.earlier is not None
    return _replay(case, case.earlier), _replay(case, case.facts), golden.replay_case(case)


def _replayed(doc: dict[str, Any]) -> Replay:
    case = harness.parse_case(doc, name=str(doc["case"]), claim_type="b2b_invoice")
    return _replay(case, case.facts)


def _below_zero(result: Replay) -> dict[tuple[str, str], int]:
    """What sits below zero but the credit note's own principal (a credit until it is netted)."""
    return {k: v for k, v in result.balances.items() if v < 0 and k != ("AV-C", "principal")}


def _paid(result: Replay) -> CashResult:
    (paid,) = [c for c in result.cash if c.cash_id == "P"]
    return paid


@pytest.mark.parametrize("orders", [None, (1, 2), (2, 1)])
@pytest.mark.parametrize(
    ("as_of", "earlier", "booked"),
    [("2026-07-31", 9_080, 9_344), ("2026-12-31", 9_389, 9_664)],
)
def test_a_payment_read_before_a_netting_takes_only_what_it_leaves(
    as_of: str, earlier: int, booked: int, orders: tuple[int, int] | None
) -> None:
    """P (1 300,00 €, booked 2026-06-15, valued 2026-06-05), N (AV-C on F-A, 2026-06-10), posted in
    either order: read earlier, P takes of F-A only what N leaves (800,00 €), so no item goes below
    zero; that reading claims no more on the calculation date and is used (hand-checked in the
    case's header)."""
    outcome = golden.run_case(_netting())
    assert outcome.diffs == []
    doc = yaml.safe_load(_netting().read_text(encoding="utf-8"))
    doc["as_of"] = as_of
    if orders is not None:
        for row, order in zip(doc["inputs"]["cash"], orders, strict=True):
            row["order"] = order
    read, at_booking, chosen = _readings(doc)
    assert _paid(read).date.isoformat() == "2026-06-05"
    assert {(x.item_id, x.component): x.amount_minor for x in _paid(read).lines}[
        ("F-A", "principal")
    ] == 80_000
    assert _below_zero(read) == {}
    assert read.balances.get(("AV-C", "principal"), 0) == 0
    assert read.balances.get(("F-A", "principal"), 0) == 0
    assert _below_zero(at_booking) == {}
    assert (read.totals()["total"], at_booking.totals()["total"]) == (earlier, booked)
    assert chosen.earlier and chosen.result.totals() == read.totals()


@pytest.mark.parametrize(
    ("as_of", "earlier", "booked"),
    [("2026-07-31", 9_123, 9_388), ("2026-12-31", 9_432, 9_708)],
)
def test_a_netting_dated_after_the_booking_keeps_its_lines_from_its_date(
    as_of: str, earlier: int, booked: int
) -> None:
    """Review round 2 (new:netting-bound-overrides-value-date): N dated 2026-06-20, after P's
    booking date, applied first: read at its value date, P takes of F-A only what N leaves; F-A
    owes 200,00 € from 06-05 to 06-20: 20000 x 786/10000 x 15/365 = 4716/73 = 64,60… → 0,65 €;
    F-B as in the case's header: 91,23 €, and 94,32 € on 12-31 — the reading used."""
    doc = yaml.safe_load(_netting().read_text(encoding="utf-8"))
    doc["as_of"] = as_of
    doc["expected"] = {}
    (netting,) = [r for r in doc["inputs"]["cash"] if r["id"] == "N"]
    netting["date"] = "2026-06-20"
    doc["inputs"]["items"][2]["issue_date"] = "2026-06-20"
    for row, order in zip(doc["inputs"]["cash"], (1, 2), strict=True):
        row["order"] = order
    read, at_booking, chosen = _readings(doc)
    assert _paid(read).date.isoformat() == "2026-06-05"
    assert _below_zero(read) == {}
    assert (read.totals()["total"], at_booking.totals()["total"]) == (earlier, booked)
    assert chosen.earlier


@pytest.mark.parametrize(
    ("change", "on_fa"),
    [
        ("raised_later", 80_000),  # a later raise of F-A does not hide N's dip
        ("raised_later_after_principal", 80_000),  # nor accessories after principal
        ("returned_after_booking", 80_000),  # N taken back after P's booking: kept until then
        ("returned_then_again", 80_000),  # N taken back on 06-12, N2 on 06-20 kept
        ("returned_same_day", 100_000),  # N taken back the day it applies: nothing
    ],
)
def test_what_a_payment_read_before_a_netting_may_take_follows_the_running_balance(
    change: str, on_fa: int
) -> None:
    """Read at its value date (the earlier-date reading), P may take of F-A what remains at every
    later date (min over t ≥ D of the running balance, as the ledger's availability): N's
    200,00 € on 06-10, though F-A is raised by 50,00 € on 07-01; N taken back on 06-20, after P's
    booking (a netting taken back after its own day keeps its lines until then); N taken back on
    06-12 and 200,00 € netted again on 06-20 (N2's lines kept); N taken back on its own day,
    nothing. With accessories after principal the item cap trims the accessories, not F-A's
    principal: only the dated order of N and the raise keeps the 200,00 €."""
    doc = yaml.safe_load(_netting().read_text(encoding="utf-8"))
    doc["expected"] = {}
    cash = doc["inputs"]["cash"]
    (netting,) = [r for r in cash if r["id"] == "N"]
    if change.startswith("raised_later"):
        if change.endswith("after_principal"):
            doc["inputs"]["allocation_policy"] = {"accessory_rank": "after_principal"}
        doc["inputs"]["openings"].append(
            {
                "item": "F-A",
                "component": "principal",
                "date": "2026-07-01",
                "amount": "50.00",
                "kind": "adjustment",
            }
        )
    elif change == "returned_after_booking":
        netting["returned_on"] = "2026-06-20"
    elif change == "returned_then_again":
        netting["returned_on"] = "2026-06-12"
        again = {**netting, "id": "N2", "date": "2026-06-20"}
        again.pop("returned_on")
        cash.append(again)
    else:
        netting["returned_on"] = "2026-06-10"
    read, _at_booking, _chosen = _readings(doc)
    assert _below_zero(read) == {}
    assert _paid(read).date.isoformat() == "2026-06-05"
    assert {(x.item_id, x.component): x.amount_minor for x in _paid(read).lines}[
        ("F-A", "principal")
    ] == on_fa


def test_a_payment_booked_before_a_netting_the_ledger_applied_first_leaves_it_its_lines() -> None:
    """The same file, P booked on 2026-06-08 with no value date, allocated by the ledger after ops
    applied N (dated 2026-06-10: the credit_note_to_apply gate): the ledger's availability at 06-08
    kept N's 200,00 € of F-A (min over t ≥ D, I6), and so does the replay."""
    doc = yaml.safe_load(_netting().read_text(encoding="utf-8"))
    doc["expected"] = {}
    (row,) = [r for r in doc["inputs"]["cash"] if r["id"] == "P"]
    row["date"] = "2026-06-08"
    row.pop("value_date")
    read = _replayed(doc)
    assert _below_zero(read) == {}
    assert {(x.item_id, x.component): x.amount_minor for x in _paid(read).lines}[
        ("F-A", "principal")
    ] == 80_000


@pytest.mark.parametrize("orders", [None, (1, 2), (2, 1)])
def test_a_netting_taken_back_between_the_two_dates_reads_the_file_at_its_booking_dates(
    orders: tuple[int, int] | None,
) -> None:
    """N on F-A from 2026-06-10, taken back on 06-12; P booked 06-15, valued 06-05, whichever was
    posted first: read at its value date, P keeps 200,00 € of F-A for N, which F-A owes again from
    N's return — 51,12 € against the booking date's 49,39 € on 08-31, the calculation date (more
    from 07-24) — so the file is read at its booking dates (round 2 read P at N's return, 48,74 €;
    round 1 on N's date, 51,98 €; hand-checked in the case's header)."""
    path = _case("netting-returned-between-value-and-booking")
    assert golden.run_case(path).diffs == []
    doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    if orders is not None:
        for row, order in zip(doc["inputs"]["cash"], orders, strict=True):
            row["order"] = order
    read, at_booking, chosen = _readings(doc)
    assert _below_zero(read) == {}
    assert (read.totals()["total"], at_booking.totals()["total"]) == (5_112, 4_939)
    assert not chosen.earlier
    assert chosen.over == value_dates.Over(date(2026, 8, 31), 5_112, 4_939)


# -- review round 2 (new:harness-order-guard): a cash `order` is a whole number, compared as one --


def test_cash_orders_compare_as_numbers() -> None:
    """Two payments of one day ordered 9 and 10: the replay applies 9 first (as text, « 10 » sorted
    first)."""
    doc = yaml.safe_load(_case("flat-indemnity-per-invoice").read_text(encoding="utf-8"))
    cash = doc["inputs"]["cash"]
    (paid,) = [r for r in cash if r["id"] == "P-A"]
    paid.pop("value_date", None)
    cash.append({**paid, "id": "P-A2", "amount": "1.00"})
    paid["order"], cash[-1]["order"] = "9", "10"
    case = harness.parse_case(doc, name="flat-indemnity-per-invoice", claim_type="b2b_invoice")
    result = replay(
        case.facts,
        (golden.pack_for(case),),
        golden.book_for(case),
        through=case.as_of,
        conventions=case.conventions,
    )
    same_day = [c.cash_id for c in result.cash if c.cash_id in ("P-A", "P-A2")]
    assert same_day == ["P-A", "P-A2"]


@pytest.mark.parametrize(
    "order",
    # review round 3 (new:harness-order-non-ascii-digits): superscript two, Arabic-Indic ten and
    # fullwidth nine pass str.isdigit() and zero-pad into an order no number sorts as;
    # (new:survivor-v11-v19-harness-order, V11) ten digits is past the width the text compares at
    [
        *("x", "1.5", "-1", True, "", " 1", "1\n"),
        *("\u00b2", "\u0661\u0660", "\uff19"),
        *("1000000000", "0000000000", 1_000_000_000),
    ],
)
def test_a_cash_order_that_is_no_whole_number_is_refused(order: object) -> None:
    doc = yaml.safe_load(_netting().read_text(encoding="utf-8"))
    doc["inputs"]["cash"][0]["order"] = order
    with pytest.raises(harness.CaseInvalid, match=r"order: a whole number"):
        harness.parse_case(doc, name="netting-between-value-and-booking", claim_type="b2b_invoice")


@pytest.mark.parametrize("order", [0, "0", "000000000", 999_999_999, "999999999"])
def test_a_cash_order_of_nine_ascii_digits_is_read(order: object) -> None:
    """The widest order read: nine digits, zero-padded to nine (`harness._ORDER_WIDTH`)."""
    doc = yaml.safe_load(_netting().read_text(encoding="utf-8"))
    doc["inputs"]["cash"][0]["order"] = order
    name = "netting-between-value-and-booking"
    case = harness.parse_case(doc, name=name, claim_type="b2b_invoice")
    assert case.facts.cash[0].order == str(order).zfill(9)


def test_a_cash_row_without_order_comes_before_order_zero() -> None:
    """Review round 3 (new:survivor-v11-v19-harness-order, V19): a row without `order` sorts before
    a row of order 0 on the same day, whatever their ids (the replay sorts by (day, order, id); no
    order is the empty text, never « 000000000 », which would tie with 0 and let the ids decide)."""
    doc = yaml.safe_load(_case("flat-indemnity-per-invoice").read_text(encoding="utf-8"))
    cash = doc["inputs"]["cash"]
    (paid,) = [r for r in cash if r["id"] == "P-A"]
    paid.pop("value_date", None)
    paid.pop("order", None)
    paid["id"] = "P-B"  # no order, the later id
    cash.append({**paid, "id": "P-A", "amount": "1.00", "order": 0})
    case = harness.parse_case(doc, name="flat-indemnity-per-invoice", claim_type="b2b_invoice")
    assert {c.id: c.order for c in case.facts.cash if c.id in ("P-A", "P-B")} == {
        "P-B": "",
        "P-A": "000000000",
    }
    result = replay(
        case.facts,
        (golden.pack_for(case),),
        golden.book_for(case),
        through=case.as_of,
        conventions=case.conventions,
    )
    same_day = [c.cash_id for c in result.cash if c.cash_id in ("P-A", "P-B")]
    assert same_day == ["P-B", "P-A"]


# -- review rounds 3, 4 and 5: other cash taken back, the returns that reorder lines ---------------


def _payment_returned() -> Path:
    return _case("payment-returned-between-value-and-booking")


@pytest.mark.parametrize("kind", ["payment", "direct_payment"])
@pytest.mark.parametrize(
    ("as_of", "booked", "earlier"),
    [("2026-08-31", 24_832, 30_469), ("2026-12-31", 29_343, 31_175)],
)
def test_other_cash_taken_back_between_the_two_dates_reads_the_file_at_its_booking_dates(
    kind: str, as_of: str, booked: int, earlier: int
) -> None:
    """Q (300,00 € on F-A from 2026-05-20, a bank payment or a direct payment) taken back on 06-10;
    P booked 06-15, valued 06-05. Read at its value date, inside Q, P finds F-A owing 743,88 €,
    leaves 53,56 € unallocated and F-A owes Q's 256,12 € again from 06-10: more than the booking
    dates from 06-15, on 08-31 and on 12-31 — the file is read at them (round 3 read P at Q's
    return, 247,24 €; hand-checked in the case's header)."""
    outcome = golden.run_case(_payment_returned())
    assert outcome.diffs == []
    doc = yaml.safe_load(_payment_returned().read_text(encoding="utf-8"))
    doc["as_of"] = as_of
    doc["expected"] = {}
    (q,) = [r for r in doc["inputs"]["cash"] if r["id"] == "Q"]
    q["kind"] = kind
    read, at_booking, chosen = _readings(doc)
    assert _paid(read).date.isoformat() == "2026-06-05"
    assert _paid(read).remainder_minor == 5_356
    assert (at_booking.totals()["total"], read.totals()["total"]) == (booked, earlier)
    assert not chosen.earlier and chosen.result.totals()["total"] == booked
    assert chosen.over == value_dates.Over(date.fromisoformat(as_of), earlier, booked)


@pytest.mark.parametrize(
    ("stem", "as_of", "booked", "earlier"),
    [
        ("returned-payment-read-at-booking", "2026-09-30", 104_956, 106_923),
        ("returned-payment-read-at-booking", "2026-12-31", 111_113, 113_001),
        ("payment-ahead-of-cash-returned-after-booking", "2026-09-30", 152_343, 155_703),
        ("payment-ahead-of-cash-returned-after-booking", "2026-12-31", 159_256, 162_607),
        ("payment-ahead-of-cash-returned-before-booking", "2026-09-30", 135_746, 136_243),
        ("payment-ahead-of-cash-returned-before-booking", "2026-12-31", 142_529, 143_028),
        ("cash-counted-first-returned-after-booking", "2026-12-31", 5_052_625, 5_052_824),
    ],
)  # fmt: skip
def test_a_return_giving_back_other_lines_reads_the_file_at_its_booking_dates(
    stem: str, as_of: str, booked: int, earlier: int
) -> None:
    """Review rounds 4 and 5 (new:return-after-booking-reorders-earlier-reading): read before its
    booking date, P comes before cash the booking dates count before it, or cash read between its
    two dates, and takes other lines; a return then gives back other lines than at the booking
    dates — P's own return while Q, read after it, stays (1 069,23 € against 1 049,56 €); the return
    after P's booking date of C (1 557,03 € against 1 523,43 €); Y's return while X stays
    (1 362,43 € against 1 357,46 €); and the round-4 verifier's fourth shape, C counted before P in
    both readings and taken back after P's booking date (50 528,24 € against 50 526,25 €). Read
    earlier, each file claims more on these calculation dates and is read at its booking dates
    (hand-checked in the cases' headers)."""
    path = _case(stem)
    assert golden.run_case(path).diffs == []
    doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    doc["as_of"] = as_of
    doc["expected"] = {}
    read, at_booking, chosen = _readings(doc)
    assert (at_booking.totals()["total"], read.totals()["total"]) == (booked, earlier)
    assert not chosen.earlier and chosen.result.totals()["total"] == booked
    assert chosen.over == value_dates.Over(date.fromisoformat(as_of), earlier, booked)


@pytest.mark.parametrize(
    ("stem", "change", "earlier_used"),
    [
        ("returned-payment-read-at-booking", {"P": {"returned_on": None}}, True),
        ("payment-ahead-of-cash-returned-after-booking", {"C": {"kind": "direct_payment"}}, False),
        (
            "payment-ahead-of-cash-returned-after-booking",
            {"C": {"returned_on": "2026-05-16"}},
            True,
        ),
        ("payment-ahead-of-cash-returned-before-booking", {"X": {"date": "2026-06-08"}}, True),
        ("payment-ahead-of-cash-returned-before-booking", {"Y": {"returned_on": None}}, True),
    ],
)
def test_without_the_return_that_reorders_lines_the_earlier_date_is_used(
    stem: str, change: dict[str, dict[str, Any]], earlier_used: bool
) -> None:
    """P never taken back; C paid to the client (a direct payment, taken back alike: still more);
    C taken back before P's booking; X before Y at the booking dates; Y never taken back: the
    earlier-date reading claims no more on the calculation date, but with C a direct payment."""
    doc = yaml.safe_load(_case(stem).read_text(encoding="utf-8"))
    doc["expected"] = {}
    for row in doc["inputs"]["cash"]:
        row.update(change.get(row["id"], {}))
        if row.get("returned_on", "") is None:
            del row["returned_on"]
    read, at_booking, chosen = _readings(doc)
    assert chosen.earlier == earlier_used
    assert chosen.result.totals() == (read if earlier_used else at_booking).totals()
    if earlier_used:
        assert read.totals()["total"] <= at_booking.totals()["total"]


@pytest.mark.parametrize(
    ("booking", "value", "returned", "earlier", "made"),
    [
        # our servicing start is 2025-08-20 (M3b-3 review round 11, survivors O21 and O22)
        ("2025-08-19", None, "2025-08-19", "2025-08-20", "2025-08-19"),
        ("2025-08-12", "2025-08-22", "2025-08-14", "2025-08-20", "2025-08-12"),
        ("2025-08-12", "2025-08-10", "2025-08-25", "2025-08-20", "2025-08-10"),
        ("2025-08-20", "2025-08-18", "2025-08-21", "2025-08-20", "2025-08-18"),
        ("2025-08-22", "2025-08-19", "2025-08-22", "2025-08-19", "2025-08-19"),
        ("2025-08-22", "2025-08-24", "2025-08-26", "2025-08-22", "2025-08-22"),
    ],
)
def test_a_case_dates_a_payment_around_our_start_as_the_loader_does(
    booking: str, value: str | None, returned: str, earlier: str, made: str
) -> None:
    """A payment booked before our servicing start is dated on it, one booked since on its booking
    date, or at its value date in the earlier-date reading, be it before our start; its bank return
    on its allocation's day at the earliest. A notice's delay reads it at the earlier of its own
    dates (`made_on`), whichever the reading counts it from."""
    (path,) = [p for p in CASES if p.stem == "pack-payment-dates-around-due-date"]
    doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    row = {"id": "P", "date": booking, "amount": "925.35", "returned_on": returned}
    doc["inputs"]["cash"] = [row if value is None else {**row, "value_date": value}]
    doc["expected"] = {}
    case = harness.parse_case(doc, name=path.stem, claim_type="professional_loan")
    (paid,) = case.facts.cash
    start = case.facts.servicing_start
    ledger = max(date.fromisoformat(booking), start)
    entries = {
        "A": engine_db.LedgerEntry(
            "A", "allocation", ledger, datetime(2025, 9, 1, tzinfo=UTC), None, None, payment_id="P"
        ),
        "R": engine_db.LedgerEntry(
            "R",
            "reversal",
            max(date.fromisoformat(returned), ledger),
            datetime(2025, 9, 2, tzinfo=UTC),
            None,
            "A",
            payment_id="P",
            key="return:1",
        ),
    }
    dates = engine_db.PaymentDates(
        date.fromisoformat(booking),
        None if value is None else date.fromisoformat(value),
        datetime(2025, 9, 2, tzinfo=UTC),
    )
    dated = engine_db.cash_days(entries, {"P": dates}, start)
    (read,) = (case.earlier or case.facts).cash
    assert (paid.date, paid.returned_on) == (ledger, dated.returned["A"])
    assert read.date == dated.earlier.get("A", ledger) == date.fromisoformat(earlier)
    assert case.moved == tuple(dated.moved.values())
    assert paid.made_on(start) == read.made_on(start) == date.fromisoformat(made)


def test_a_case_keeps_the_day_of_money_not_booked_by_us() -> None:
    """A payment made to the client before our start keeps its own day, as the ledger does (the
    replay counts it from our start): it has no bank dates."""
    (path,) = [p for p in CASES if p.stem == "pack-payment-dates-around-due-date"]
    doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    paid = {"id": "D", "kind": "direct_payment", "date": "2025-08-12", "amount": "925.35"}
    doc["inputs"]["cash"] = [{**paid, "returned_on": "2025-08-14"}]
    doc["expected"] = {}
    case = harness.parse_case(doc, name=path.stem, claim_type="professional_loan")
    (cash,) = case.facts.cash
    assert (cash.date, cash.booking) == (date(2025, 8, 12), None)
    assert cash.returned_on == date(2025, 8, 14)
    assert (case.earlier, case.moved) == (None, ())


def test_a_table_rebuilt_from_the_case_s_contract_terms_is_the_contract_s() -> None:
    """M3b-4 review round 8 (new:rebuilt-contract-table-read-both-ways-card-says-data-cannot-tell):
    `schedule: {from_terms: <item>}` rebuilds the case's table from its contract terms as the
    loader does when no table is imported (`engine.schedule.from_terms`: each line `rebuilt`, the
    contract's own); `rebuild` records a table with the French rebuild's lines, as an import
    records one (none `rebuilt`); contract terms that give no table are refused."""
    (src,) = [p for p in CASES if p.stem == "pack-forclusion-restart-before-start-unread"]
    doc = yaml.safe_load(src.read_text(encoding="utf-8"))
    assert doc["inputs"]["schedule"] == {"from_terms": "L-2023-001"}
    rebuilt = harness.parse_case(doc, name=src.stem, claim_type="consumer_instalment_loan")
    assert {x.rebuilt for x in rebuilt.facts.schedule} == {True}
    (other,) = [p for p in CASES if p.stem == "pack-forclusion-restart-before-start-imported"]
    imported = golden.read_case(other).facts.schedule
    assert {x.rebuilt for x in imported} == {False}
    assert [(x.due_date, x.capital_minor, x.interest_minor) for x in imported] == [
        (x.due_date, x.capital_minor, x.interest_minor) for x in rebuilt.facts.schedule
    ]
    del doc["inputs"]["contract_terms"]["principal_minor"]
    with pytest.raises(
        harness.CaseInvalid, match=r"the contract terms give no table \(terms_incomplete\)"
    ):
        harness.parse_case(doc, name=src.stem, claim_type="consumer_instalment_loan")
