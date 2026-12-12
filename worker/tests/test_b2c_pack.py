"""M3b-2 (plan docs/design/m3b-2-plan.md; design §7.3, §17 row M3b-2; ROADMAP M3-08): the committed
B2C pack, `worker/rule_packs/b2c_invoice.consumer_b2c/2016-10-01.r1.yaml`.

* It loads through every validator, beside the B2B pack, and has its generated migration.
* Every reference names the versions read and was read on LibreJustice on 2026-12-12; every quote
  is one of the plan's reading table (§1), word for word, a cut written « […] ».
* Its rules are the texts': legal interest « … à compter de la mise en demeure. » (C. civ. 1231-6)
  from the day after a notice's receipt, recorded with its document — never the due date (C. civ.
  1344's contract route, OQ-3); stopped at a surendettement admissibility (C. conso L722-14); no
  €40 (C. com. L441-10 II binds « Tout professionnel »), no capitalisation; two indicative
  prescriptions: two years (C. conso L218-2) from the earlier of the issue and due dates (Cass. 1re
  civ. 19 mai 2021; OQ-104) and one year from the due date for the sums due for an operator's
  electronic communications services (C. postes et comm. électr. L34-2 al. 2; OQ-105).
* It is TO VALIDATE; its golden cases (`pack-*`) run on it, the M3a-4 cases on the fixture.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

from collectoo_worker import golden, rule_packs
from collectoo_worker.engine import packs
from collectoo_worker.engine.packs import RulePackInvalid

REPO = Path(__file__).resolve().parents[2]
PLAN = REPO / "docs" / "design" / "m3b-2-plan.md"
PACK = rule_packs.RULE_PACKS / "b2c_invoice.consumer_b2c" / "2016-10-01.r1.yaml"
CODE = "b2c_invoice.consumer_b2c"


def _pack() -> packs.Pack:
    return rule_packs.load_file(PACK)


def test_the_pack_loads_beside_the_b2b_pack() -> None:
    pack = _pack()
    assert (pack.code, pack.effective_from.isoformat(), pack.revision) == (CODE, "2016-10-01", 1)
    assert [p.code for p in rule_packs.load_dir(rule_packs.RULE_PACKS)] == [
        "b2b_invoice.commercial_b2b",
        CODE,
        "consumer_instalment_loan.consumer_credit_ccd2",  # M3b-4
        "consumer_instalment_loan.consumer_credit_pre_ccd2",
        "professional_loan.professional_credit",
    ]
    assert pack.indices == ("legal_rate_consumer_creditor", "legal_rate_other")
    assert pack.components == ("legal_interest",)


def test_its_migration_is_generated_and_unchanged() -> None:
    assert rule_packs.check() == []
    [migration] = rule_packs.MIGRATIONS.glob("*_rule_pack_b2c_invoice_consumer_b2c_20161001_r1.sql")
    assert migration.name > "20261209090000"


def _plan_quotes() -> set[str]:
    return set(re.findall(r"« (.*?) »", PLAN.read_text(encoding="utf-8")))


def test_every_reference_was_read_on_its_day_and_is_quoted_from_the_reading() -> None:
    quotes = _plan_quotes()
    refs = _pack().content["legal_references"]
    assert len(refs) >= 15
    for key, ref in refs.items():
        assert ref["read_on"] == "2026-12-12", key
        assert ref.get("versions_read"), key
        assert ref["url"].startswith("https://librejustice.fr/"), key
        assert ref["quote"] in quotes, f"{key}: the quote is not in the plan's reading table"
        # a cut is « […] » (brief A), never an ellipsis alone
        assert "…" not in ref["quote"].replace("[…]", ""), key


def test_the_statutory_figures() -> None:
    c = _pack().content
    assert c["applies_by"] == "accrual_day"
    assert c["transitional_ref"] == "ord_2016_131_art_9"
    assert c["coverage"] == {"first_late_day_from": "2016-10-01"}
    assert c["conventions"] == {
        "first_day_offset": 1,
        "period": "half_open",
        "year": "calendar",
        "rounding": "half_up_per_line",
    }
    assert c["inputs"]["item.due_date"]["required"] is True
    [stream] = c["streams"]
    assert (stream["component"], stream["items"], stream["base"]) == (
        "legal_interest",
        ["invoice"],
        ["principal"],
    )
    # « … à compter de la mise en demeure. » (C. civ. 1231-6): its receipt, proved by its document
    start = {k: v for k, v in stream["start"].items() if k != "ref"}
    assert start == {"event": "formal_notice", "date": "received_on", "requires_evidence": True}
    assert stream["start"]["ref"][:2] == ["c_civ_1231_6", "c_civ_1344"]
    assert stream["stop"] == [{"event": "surendettement_admissible", "ref": "l722_14"}]
    assert stream["rate"] == {"index": "legal_rate", "category": "creditor", "per": "semester"}
    assert set(stream["open_questions"]) == {"OQ-3", "OQ-102"}
    # no €40 (« Tout professionnel … »), no capitalisation, no recovery fee
    assert c["charges"] == []
    assert c["capitalisation"] is False
    assert c["pre_cutoff"] == {
        "by_claim_policy": True,
        "base": "cutoff_principal",
        "skip_if_seller_included": True,
    }
    general, operator = c["limitation"]
    assert (general["kind"], general["period"], general["from"]) == (
        "prescription",
        "P2Y",
        ["item.issue_date", "item.due_date"],
    )
    assert general["interrupted_by"] == ["acknowledgement", "court_claim_filed"]
    assert general["ref"][0] == "l218_2" and general["basis"] == ["l218_2"]
    assert "cass_1re_2021_05_19" in general["ref"]
    assert "scope_fr" not in general
    refs = c["legal_references"]
    assert packs.states_period("P2Y", refs["l218_2"]["quote"])
    assert (operator["kind"], operator["period"], operator["from"]) == (
        "prescription",
        "P1Y",
        ["item.due_date"],
    )
    assert operator["interrupted_by"] == ["court_claim_filed"]
    assert operator["ref"][0] == "cpce_l34_2"
    assert operator["scope_fr"] == "des prestations de communications électroniques d'un opérateur"
    assert refs["cpce_l34_2"]["title"] == "C. postes et comm. électr. art. L34-2 al. 2"
    # the card names a line's open questions from its references' notes (plan §6)
    assert "OQ-105" in refs["cpce_l34_2"]["note"]
    assert "OQ-104" in refs["l218_2"]["note"]
    assert c["hors_calcul_if"] == [{"event": "judgment", "ref": "c_civ_1231_7"}]


def test_it_is_to_validate() -> None:
    signoff = yaml.safe_load((golden.GOLDEN / "b2c_invoice" / golden.SIGNOFF).read_text("utf-8"))
    assert signoff["signoffs"] == []
    for path in golden.MIGRATIONS.glob("*.sql"):
        code = golden._SQL_COMMENT.sub(" ", path.read_text(encoding="utf-8"))
        assert not golden._WRITES.search(code), path.name
    assert golden.check() == []


def test_the_golden_cases_of_the_claim_type() -> None:
    """The `pack-*` cases run on the committed pack (a signed entry can name only those); the M3a-4
    cases stay on the M3a-2 fixture, as they were written."""
    cases = [p for p in golden.case_paths() if p.parent.name == "b2c_invoice"]
    real = [p for p in cases if p.name.startswith("pack-")]
    assert len(real) >= 10
    for path in cases:
        ref = golden.read_case(path).pack
        source = "rule_packs" if path in real else "fixture"
        assert (ref.code, ref.source) == (CODE, source), path.name
    for path in real:
        outcome = golden.run_case(path)
        assert outcome.diffs == [], (path.name, outcome.diffs)
    [entry] = yaml.safe_load(
        golden.draft(golden.GOLDEN, "b2c_invoice", CODE, _pack().effective_from, 1)
    )
    assert sorted(c["file"] for c in entry["cases"]) == sorted(p.name for p in real)


def _broken(tmp_path: Path, old: str, new: str) -> list[str]:
    text = PACK.read_text(encoding="utf-8")
    assert text.count(old) == 1, old
    path = tmp_path / PACK.parent.name / PACK.name
    path.parent.mkdir(parents=True)
    path.write_text(text.replace(old, new), encoding="utf-8")
    with pytest.raises(RulePackInvalid) as exc:
        rule_packs.load_file(path, root=tmp_path)
    return [e.code for e in exc.value.errors]


_START = "    start: {event: formal_notice, date: received_on, requires_evidence: true,"
_STOP = "    stop: [{event: surendettement_admissible, ref: l722_14}]\n"


@pytest.mark.parametrize(
    ("old", "new", "codes"),
    [
        # the contract's exigibility as the notice (C. civ. 1344), never for a consumer (OQ-3)
        (
            _START,
            "    start: {anchor: item.due_date,",
            ["consumer_notice_start"],
        ),
        (_START, _START.replace("received_on", "sent_on"), ["consumer_notice_start"]),
        (
            _START,
            _START.replace("requires_evidence: true", "requires_evidence: false"),
            ["consumer_notice_start"],
        ),
        # L722-14
        (_STOP, "", ["admissibility_stop_missing"]),
        # the two years are L218-2's, from the issue or due date; the year is L34-2's, from the
        # due date; nothing else
        # (five years: neither text's period, and L218-2, the line's basis, does not state it)
        (
            "    period: P2Y\n",
            "    period: P5Y\n",
            ["statutory_constant", "limitation_basis_period"],
        ),
        (
            "    from: [item.issue_date, item.due_date]\n",
            "    from: [item.issue_date, acceleration]\n",
            ["statutory_constant"],
        ),
        ("    from: [item.due_date]\n", "    from: [item.issue_date]\n", ["statutory_constant"]),
        # the €40, capitalisation: refused for B2C
        (
            "  legal_interest: {family: interest, ref: c_civ_1231_6}\n",
            "  legal_interest: {family: interest, ref: c_civ_1231_6}\n"
            "  b2b_flat_indemnity: {family: indemnity, ref: c_civ_1231_6}\n",
            ["flat_indemnity_regime"],
        ),
        (
            "capitalisation: false\n",
            "capitalisation:\n  source: contract_clause\n  period: P1Y\n  anchor: stream_start\n"
            "  moves: unpaid_interest_of_elapsed_year_and_interest_due_1y\n"
            "  never_after: [collective_proceeding_opened]\n  ref: c_civ_1343_1\n",
            ["capitalisation_forbidden"],
        ),
    ],
    ids=[
        "interest-from-the-due-date",
        "interest-from-the-notice-sent",
        "notice-without-evidence",
        "no-admissibility-stop",
        "five-years",
        "two-years-from-an-acceleration",
        "one-year-from-the-issue-date",
        "flat-indemnity",
        "capitalisation",
    ],
)
def test_each_rule_broken_on_the_real_pack_is_refused(
    tmp_path: Path, old: str, new: str, codes: list[str]
) -> None:
    assert _broken(tmp_path, old, new) == codes
