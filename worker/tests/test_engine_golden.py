"""The golden harness (ROADMAP M3-12; design §14.1; plan docs/design/m3a-4-plan.md §4): every case
under worker/tests/golden/<claim_type>/ passes to the cent, the diff is readable line by line, and a
new case needs no code."""

from __future__ import annotations

from datetime import UTC, date, datetime
from pathlib import Path

import pytest
import yaml

from collectoo_worker import engine_db, golden
from collectoo_worker.engine import harness
from collectoo_worker.engine.replay import Replay, replay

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


@pytest.mark.parametrize("path", CASES, ids=[f"{p.parent.name}/{p.stem}" for p in CASES])
def test_golden_case(path: Path) -> None:
    outcome = golden.run_case(path)
    assert outcome.diffs == [], "\n" + "\n".join(outcome.diffs)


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


# -- M3b-1 follow-up (plan docs/design/m3b-1-followup-plan.md §2; brief B4; question 25; OQ-62) --


def _per_invoice() -> Path:
    (path,) = [p for p in CASES if p.stem == "flat-indemnity-per-invoice"]
    return path


def _penalties(result: Replay, item: str) -> int:
    return sum(
        ln.amount_minor
        for ln in result.lines
        if ln.item_id == item and ln.component == "late_penalty"
    )


def test_a_payment_is_read_at_the_earlier_of_its_booking_and_value_dates() -> None:
    """flat-indemnity-per-invoice's P-A, 1 000,00 € on F-A, booked 2026-06-15 and valued ten days
    earlier: the engine reads it on 2026-06-05, so F-A's penalties come to 7,90 € (9,99 € at its
    booking date)."""
    outcome = golden.run_case(_per_invoice())
    assert outcome.diffs == []
    (paid,) = [c for c in outcome.case.facts.cash if c.id == "P-A"]
    assert paid.date.isoformat() == "2026-06-05"
    assert _penalties(outcome.result, "F-A") == 790
    doc = yaml.safe_load(_per_invoice().read_text(encoding="utf-8"))
    for row in doc["inputs"]["cash"]:
        row.pop("value_date", None)
    booked = harness.parse_case(doc, name="flat-indemnity-per-invoice", claim_type="b2b_invoice")
    (late,) = [c for c in booked.facts.cash if c.id == "P-A"]
    assert late.date.isoformat() == "2026-06-15"
    again = replay(
        booked.facts,
        (golden.pack_for(booked),),
        golden.book_for(booked),
        through=booked.as_of,
        conventions=booked.conventions,
    )
    assert _penalties(again, "F-A") == 999


def test_a_value_date_later_than_the_booking_changes_nothing() -> None:
    doc = yaml.safe_load(_per_invoice().read_text(encoding="utf-8"))
    for row in doc["inputs"]["cash"]:
        if "value_date" in row:
            row["value_date"] = "2026-06-20"
    later = harness.parse_case(doc, name="flat-indemnity-per-invoice", claim_type="b2b_invoice")
    (paid,) = [c for c in later.facts.cash if c.id == "P-A"]
    assert paid.date.isoformat() == "2026-06-15"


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


@pytest.mark.parametrize(
    ("booking", "value", "returned", "day"),
    [
        # our servicing start is 2025-08-20 (M3b-3 review round 11, survivors O21 and O22)
        ("2025-08-19", None, "2025-08-19", "2025-08-20"),
        ("2025-08-12", "2025-08-22", "2025-08-14", "2025-08-20"),
        ("2025-08-12", "2025-08-10", "2025-08-25", "2025-08-20"),
        ("2025-08-20", "2025-08-18", "2025-08-21", "2025-08-18"),
        ("2025-08-22", "2025-08-19", "2025-08-22", "2025-08-19"),
        ("2025-08-22", "2025-08-24", "2025-08-26", "2025-08-22"),
    ],
)
def test_a_case_dates_a_payment_around_our_start_as_the_loader_does(
    booking: str, value: str | None, returned: str, day: str
) -> None:
    """A payment booked before our servicing start is dated on it, one booked since at the earlier
    of its two dates, be it before; its bank return on its allocation's day at the earliest."""
    (path,) = [p for p in CASES if p.stem == "pack-payment-dates-around-due-date"]
    doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    row = {"id": "P", "date": booking, "amount": "925.35", "returned_on": returned}
    doc["inputs"]["cash"] = [row if value is None else {**row, "value_date": value}]
    case = harness.parse_case(doc, name=path.stem, claim_type="professional_loan")
    (paid,) = case.facts.cash
    assert paid.date.isoformat() == day
    ledger = max(date.fromisoformat(booking), case.facts.servicing_start)
    entry = engine_db.LedgerEntry(
        "A", "payment", ledger, datetime(2025, 9, 1, tzinfo=UTC), None, None
    )
    dates = engine_db.PaymentDates(
        date.fromisoformat(booking), None if value is None else date.fromisoformat(value)
    )
    assert engine_db.allocation_day(entry, dates) == paid.date
    assert paid.returned_on == max(date.fromisoformat(returned), ledger)
