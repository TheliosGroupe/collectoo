"""M3b-4 (plan docs/design/m3b-4-plan.md; design §7.5, §17 row M3b-4; ROADMAP M3-11): the committed
consumer instalment loan packs,
`worker/rule_packs/consumer_instalment_loan.consumer_credit_pre_ccd2/2016-10-01.r1.yaml` and
`worker/rule_packs/consumer_instalment_loan.consumer_credit_ccd2/2026-11-20.r1.yaml`.

* Both load through every validator, beside the other packs, each with its generated migration.
* Every reference names the versions read and was read on LibreJustice on 2026-12-12; every quote
  is one of the plan's reading table (§1), word for word, a cut written « […] ».
* Their rules are the texts': the regime by contract date (ord. 2025-880 art. 99); L312-39's late
  interest at the loan's rate on the capital; D312-16's 8 % once at the acceleration, after a
  notice; nothing else (L312-38); no capitalisation; R312-35's forclusion, its two anchors and two
  restarts, interrupted by a court claim only.
* The CCD2 pack computes as the pre-CCD2 one (a copy, OQ-10) but for its coverage.
* They are TO VALIDATE; their golden cases (`pack-*`) run on them.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

from collectoo_worker import golden, rule_packs
from collectoo_worker.engine import packs
from collectoo_worker.engine.packs import RulePackInvalid

REPO = Path(__file__).resolve().parents[2]
PLAN = REPO / "docs" / "design" / "m3b-4-plan.md"
PRE = "consumer_instalment_loan.consumer_credit_pre_ccd2"
CCD2 = "consumer_instalment_loan.consumer_credit_ccd2"
PRE_PACK = rule_packs.RULE_PACKS / PRE / "2016-10-01.r1.yaml"
CCD2_PACK = rule_packs.RULE_PACKS / CCD2 / "2026-11-20.r1.yaml"
PACKS = {PRE: PRE_PACK, CCD2: CCD2_PACK}


def _pack(code: str) -> packs.Pack:
    return rule_packs.load_file(PACKS[code])


def test_the_packs_load_beside_the_others() -> None:
    pre, ccd2 = _pack(PRE), _pack(CCD2)
    assert (pre.code, pre.effective_from.isoformat(), pre.revision) == (PRE, "2016-10-01", 1)
    assert (ccd2.code, ccd2.effective_from.isoformat(), ccd2.revision) == (CCD2, "2026-11-20", 1)
    assert [p.code for p in rule_packs.load_dir(rule_packs.RULE_PACKS)] == [
        "b2b_invoice.commercial_b2b",
        "b2c_invoice.consumer_b2c",
        CCD2,
        PRE,
        "professional_loan.professional_credit",
        "professional_loan.professional_credit",  # r1, and r2 from M3b-3's review round 1
    ]
    for p in (pre, ccd2):
        assert p.components == (
            "contractual_interest",
            "late_interest",
            "procedure_cost",
            "statutory_indemnity",
        )
        assert p.applies_by == "contract_date"


def test_their_migrations_are_generated_and_unchanged() -> None:
    assert rule_packs.check() == []
    for name in (
        "*_rule_pack_consumer_instalment_loan_consumer_credit_pre_ccd2_20161001_r1.sql",
        "*_rule_pack_consumer_instalment_loan_consumer_credit_ccd2_20261120_r1.sql",
    ):
        [migration] = rule_packs.MIGRATIONS.glob(name)
        assert migration.name > "20261211090100", migration.name


def _plan_quotes() -> set[str]:
    return set(re.findall(r"« (.*?) »", PLAN.read_text(encoding="utf-8")))


@pytest.mark.parametrize("code", [PRE, CCD2])
def test_every_reference_was_read_on_its_day_and_is_quoted_from_the_reading(code: str) -> None:
    quotes = _plan_quotes()
    refs = _pack(code).content["legal_references"]
    assert len(refs) >= 25
    for key, ref in refs.items():
        # read for the build on 2026-12-12, for review round 1 on 2026-12-13 (LAW-5, LAW-8)
        assert ref["read_on"] in {"2026-12-12", "2026-12-13"}, key
        assert ref.get("versions_read"), key
        assert ref["url"].startswith("https://librejustice.fr/"), key
        assert ref["quote"] in quotes, f"{key}: the quote is not in the plan's reading table"
        assert "…" not in ref["quote"].replace("[…]", ""), key


def test_the_decisions_are_described_as_they_hold() -> None:
    """Each decision as it states its facts and holding (brief A): CA Paris 26 oct. 2023 held the
    action admissible (a debit later covered counts); Cass. 2e civ. 8 juin 2023 held the
    commission's recommendation no event, the judge's decision the restart; CA Paris 1er déc. 2022
    the first rescheduling only; Cass. 1re civ. 1er oct. 2014 no rescheduling once the lender relied
    on the acceleration."""
    plan = PLAN.read_text(encoding="utf-8")
    assert "declared the action admissible" in plan
    assert "the commission's recommendation is not one of the text's events" in plan
    assert "the second without effect on the forclusion" in plan
    assert "may no longer invoke a rescheduling" in plan
    refs = _pack(PRE).content["legal_references"]
    assert "s'imputent sur les échéances les plus anciennes" in refs["ca_paris_2023_10_26"]["quote"]
    assert "recommande l'adoption de mesures" in refs["cass_2e_2023_06_08"]["quote"]
    assert "seul le premier réaménagement" in refs["ca_paris_2022_12_01"]["quote"]
    assert "n'est plus fondé à invoquer un rééchelonnement" in refs["cass_1re_2014_10_01"]["quote"]
    assert "sans préavis d'une durée raisonnable" in refs["cass_1re_2024_05_29"]["quote"]


@pytest.mark.parametrize("code", [PRE, CCD2])
def test_the_packs_notes_describe_each_decision_as_it_holds(code: str) -> None:
    """Review round 1 (LAW-1, LAW-5): the packs' notes, which ship to the database, describe each
    decision's facts and holding as it states them. Cass. 1re civ. 29 mai 2024: a notice of 30
    March 2018 giving fifteen days, the acceleration on 5 June 2018 (never « fifteen days after
    a notice »). Ord. 2016-131 art. 9 keeps the old civil code: its penalty clause is old art.
    1152, art. 1154 its capitalisation. CA Rennes 26 janv. 2024 and CA Lyon 26 juin 2025 (the
    renvoi court after Cass. 2e civ. 8 juin 2023) decide OQ-112's question in its default's
    direction, cited on the forclusion."""
    content = _pack(code).content
    refs = content["legal_references"]
    notes = " ".join(str(r.get("note", "")) for r in refs.values())
    may_2024 = refs["cass_1re_2024_05_29"]["note"]
    assert "30 March 2018" in may_2024 and "5 June 2018" in may_2024
    assert "fifteen days after a notice" not in notes
    assert "accelerated fifteen days" not in notes
    assert "penalty rules, art. 1154" not in notes
    if code == PRE:
        assert "art. 1152" in refs["ord_2016_131_art_9"]["note"]
    rennes, lyon = refs["ca_rennes_2024_01_26"], refs["ca_lyon_2025_06_26"]
    assert rennes["quote"].startswith("Dans tous les cas, le réaménagement ou le rééchelonnement")
    assert "action admissible" in rennes["note"]
    assert "a entièrement couru avant que le tribunal de Nantes statue" in lyon["quote"]
    assert "declared the lender's action forclose" in lyon["note"]
    [forclusion] = content["limitation"]
    assert {"ca_rennes_2024_01_26", "ca_lyon_2025_06_26"} <= set(forclusion["ref"])


def test_l733_1_is_read_in_every_version_the_pre_ccd2_pack_covers() -> None:
    """LAW-8: measures of 2016-2017 fall under L733-1's version of 2016-07-01 → 2017-12-31, whose 2°
    reads the same; the CCD2 pack's contracts only meet the version from 2018-01-01."""
    pre = _pack(PRE).content["legal_references"]["l733_1"]["versions_read"]
    ccd2 = _pack(CCD2).content["legal_references"]["l733_1"]["versions_read"]
    assert (pre, ccd2) == (["2016-07-01/2017-12-31", "2018-01-01/"], ["2018-01-01/"])


def test_the_progress_describes_cass_2e_8_juin_2023_as_it_holds() -> None:
    """LAW-1 (3): the start moves to the first unregularised incident after the judge's decision
    giving the measures executory force; the decision says nothing of their « adoption »."""
    progress = (REPO / "docs" / "PROGRESS.md").read_text(encoding="utf-8")
    assert "measures bind from their adoption" not in progress
    assert "the judge's decision giving the measures executory force" in progress


def test_the_statutory_figures() -> None:
    c = _pack(PRE).content
    assert (c["applies_by"], c["transitional_ref"]) == ("contract_date", "ord_2025_880_art_99")
    assert c["coverage"] == {
        "contract_date_from": "2016-10-01",
        "contract_date_before": "2026-11-20",
    }
    assert _pack(CCD2).content["coverage"] == {"contract_date_from": "2026-11-20"}
    assert c["conventions"] == {
        "first_day_offset": 1,
        "period": "half_open",
        "year": "calendar",
        "rounding": "half_up_per_line",
        "refuse_day_counts": ["ACT/360", "30/360", "30E/360"],
    }
    assert c["whitelist"] == [
        "principal",
        "contractual_interest",
        "late_interest",
        "statutory_indemnity",
        "procedure_cost",
    ]
    assert c["inputs"]["contract_terms.rate_type"]["allowed"] == ["fixed"]
    schedule, late = c["streams"]
    assert [u["event"] for u in schedule["until"]] == ["acceleration", "surendettement_admissible"]
    assert late["base"] == ["principal"]
    assert late["rate"] == {"term": "contract_terms.contract_rate_percent"}
    assert late["start"]["requires"] == packs.ACCELERATION_REQUIRES
    assert "cass_1re_2024_05_29" in late["start"]["ref"]
    assert [s["event"] for s in late["stop"]] == [
        "surendettement_admissible",
        "collective_proceeding_opened",
    ]
    [d312_16] = c["charges"]
    assert d312_16["percent_of"] == {
        "percent": "8",
        "base": "capital_after_last_due_instalment",
        "at_date": "acceleration",
    }
    assert d312_16["requires_event"] == ["formal_notice"]
    assert d312_16["requires_term"] == "contract_terms.statutory_indemnity_clause"
    assert "acceleration_before_servicing_start" in d312_16["unless"]
    assert {"seller_included": "statutory_indemnity"} in d312_16["unless"]
    assert c["capitalisation"] is False
    assert c["allocation"]["not_yet_due_capital"] == "held_until_acceleration"
    [forclusion] = c["limitation"]
    assert forclusion["kind"] == "forclusion"
    assert forclusion["period"] == "P2Y"
    assert forclusion["from"] == [
        "first_unregularised_incident_computed",
        "non_payment_after_termination",
    ]
    assert forclusion["restart_after"] == ["rescheduling", "surendettement_measures"]
    assert forclusion["interrupted_by"] == ["court_claim_filed"]
    assert forclusion["basis"] == ["r312_35"]
    assert packs.states_period("P2Y", c["legal_references"]["r312_35"]["quote"])
    for decision in (
        "ca_paris_2022_12_01",
        "cass_1re_2014_10_01",
        "ca_paris_2023_10_26",
        "cass_2e_2023_06_08",
    ):
        assert decision in forclusion["ref"], decision
    assert [h["event"] for h in c["hors_calcul_if"] if "event" in h] == [
        "surendettement_measures",
        "interest_forfeiture",
        "judgment",
        "judicial_delay",
    ]
    assert c["hors_calcul_if"][1]["ref"] == "l341_8"
    assert _pack(CCD2).content["hors_calcul_if"][1]["ref"] == "l341_4"


@pytest.mark.parametrize("code", [PRE, CCD2])
def test_the_forclusion_line_lists_every_question_its_default_answers(code: str) -> None:
    """Review round 9 (new:oq-121-missing-from-the-consumer-packs-open-questions): the line lists
    every open question whose default the engine builds on it — those of CALCULATION_RULES' row and
    those the card's forclusion notes name: a question recorded there only fails."""
    [forclusion] = _pack(code).content["limitation"]
    listed = forclusion["open_questions"]
    rules_ = (REPO / "docs" / "CALCULATION_RULES.md").read_text(encoding="utf-8")
    [row] = [x for x in rules_.splitlines() if x.startswith("| Forclusion (indicative) |")]
    card = (REPO / "apps" / "web" / "src" / "lib" / "calc" / "card.ts").read_text(encoding="utf-8")
    notes = card[card.index('case "forclusion_second_rescheduling":') :]
    notes = notes[: notes.index('case "indemnity_rounds_to_nil":')]
    named = set(re.findall(r"OQ-\d+", row)) | set(re.findall(r"OQ-\d+", notes))
    assert {"OQ-112", "OQ-113", "OQ-120", "OQ-121"} <= named
    assert sorted(named - set(listed)) == []
    assert listed == [f"OQ-{n}" for n in (67, 112, 113, 115, 118, 119, 120, 121)]


def _computed(code: str) -> dict[str, Any]:
    view = packs.compute_view(_pack(code).content)
    for key in ("pack", "effective_from", "coverage"):
        view.pop(key)
    return view


def test_the_ccd2_pack_computes_as_the_pre_ccd2_one_but_for_its_coverage() -> None:
    """OQ-10's default (design §7.5): a copy; L312-38, L312-39, D312-16 and R312-35 read at
    2026-11-20 are unchanged (plan §2.2)."""
    assert _computed(PRE) == _computed(CCD2)


def test_they_are_to_validate() -> None:
    signoff = yaml.safe_load(
        (golden.GOLDEN / "consumer_instalment_loan" / golden.SIGNOFF).read_text("utf-8")
    )
    assert signoff["signoffs"] == []
    assert golden.check() == []
    for code in (PRE, CCD2):
        assert "valid" not in _pack(code).label_fr.lower()


def test_the_golden_cases_of_the_claim_type() -> None:
    cases = [p for p in golden.case_paths() if p.parent.name == "consumer_instalment_loan"]
    real = [p for p in cases if p.name.startswith("pack-")]
    assert len(real) >= 23
    for path in cases:
        ref = golden.read_case(path).pack
        if path in real:
            assert ref.source == "rule_packs", path.name
            assert ref.code in (PRE, CCD2), path.name
        else:
            assert (ref.code, ref.source) == (PRE, "fixture"), path.name
    for path in real:
        outcome = golden.run_case(path)
        assert outcome.diffs == [], (path.name, outcome.diffs)
    for code in (PRE, CCD2):
        mine = sorted(p.name for p in real if golden.read_case(p).pack.code == code)
        [entry] = yaml.safe_load(
            golden.draft(
                golden.GOLDEN, "consumer_instalment_loan", code, _pack(code).effective_from, 1
            )
        )
        assert sorted(c["file"] for c in entry["cases"]) == mine


def _broken(tmp_path: Path, path: Path, old: str, new: str) -> list[str]:
    text = path.read_text(encoding="utf-8")
    assert text.count(old) == 1, old
    out = tmp_path / path.parent.name / path.name
    out.parent.mkdir(parents=True)
    out.write_text(text.replace(old, new), encoding="utf-8")
    with pytest.raises(RulePackInvalid) as exc:
        rule_packs.load_file(out, root=tmp_path)
    return [e.code for e in exc.value.errors]


@pytest.mark.parametrize(
    ("old", "new", "codes"),
    [
        (
            "    restart_after: [rescheduling, surendettement_measures]\n",
            "    restart_after: [rescheduling, surendettement_measures, court_claim_filed]\n",
            ["forclusion_restart"],
        ),
        (
            "    from: [first_unregularised_incident_computed, non_payment_after_termination]\n",
            "    from: [first_unregularised_incident_computed]\n",
            ["forclusion_anchors"],
        ),
        (
            "interrupted_by: [court_claim_filed]",
            "interrupted_by: [acknowledgement, court_claim_filed]",
            ["forclusion_acknowledgement"],
        ),
        (
            "    period: P2Y\n",
            "    period: P5Y\n",
            ["statutory_constant", "limitation_basis_period"],
        ),
        ("\ncapitalisation: false", "\ncapitalisation: true", ["schema"]),
        (
            "  contract_date_before: 2026-11-20\n",
            "  contract_date_before: 2026-12-20\n",
            ["ccd2_cut_off"],
        ),
        (
            "      - {seller_included: statutory_indemnity}\n",
            "      - {seller_included: contractual_indemnity}\n",
            ["seller_skip"],
        ),
        (
            "      requires: {notice_event: formal_notice, with: regularisation_days,"
            " expired_before: acceleration}\n",
            "",
            ["acceleration_notice_required"],
        ),
    ],
    ids=[
        "court-claim-restart",
        "one-anchor",
        "acknowledgement",
        "five-years",
        "capitalisation",
        "cut-moved",
        "skip-names-another",
        "acceleration-without-notice",
    ],
)
def test_each_rule_broken_on_the_real_pack_is_refused(
    tmp_path: Path, old: str, new: str, codes: list[str]
) -> None:
    assert _broken(tmp_path, PRE_PACK, old, new) == codes


def test_the_ccd2_pack_starts_on_the_ordinance_s_day(tmp_path: Path) -> None:
    assert _broken(
        tmp_path,
        CCD2_PACK,
        "  contract_date_from: 2026-11-20\n",
        "  contract_date_from: 2026-11-19\n",
    ) == ["ccd2_cut_off"]
