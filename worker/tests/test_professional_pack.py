"""M3b-3 (plan docs/design/m3b-3-plan.md; design §7.4, §17 row M3b-3; ROADMAP M3-07, M3-10): the
committed professional-loan pack,
`worker/rule_packs/professional_loan.professional_credit/2016-10-01.r2.yaml` (r1 unchanged beside
it: review round 1 reworded two defaults and added the texts read for it, the computation is
r1's).

* It loads through every validator, beside the invoice packs, and has its generated migration.
* Every reference names the versions read and was read on LibreJustice on 2026-12-12; every quote is
  one of the plan's reading table (§1), word for word, a cut written « […] ».
* Its rules are the texts': contracts from 2016-10-01 (ord. 2016-131 art. 9); the acceleration only
  after a notice stating a delay, left without effect (Cass. 1re civ. 3 juin 2015; OQ-101); the
  capital not yet due held until it (design §2.2 #17); capitalisation only by the clause (C. civ.
  1343-2), never after an opening; L622-28's loan exception (sauvegarde, redressement, a year or
  more, the contract rate) and liquidation hors calcul (L641-3); five years (C. com. L110-4).
* It is TO VALIDATE; its golden cases (`pack-*`) run on it, the M3a-4 cases on the fixture; the
  rebuilt schedule equals example 2's extract to the cent.
"""

from __future__ import annotations

import dataclasses
import re
from datetime import date
from pathlib import Path

import pytest
import yaml

from collectoo_worker import golden, rule_packs
from collectoo_worker.engine import packs
from collectoo_worker.engine import schedule as sched
from collectoo_worker.engine.packs import RulePackInvalid
from collectoo_worker.engine.replay import replay
from collectoo_worker.engine.terms import terms_errors

REPO = Path(__file__).resolve().parents[2]
PLAN = REPO / "docs" / "design" / "m3b-3-plan.md"
PACK = rule_packs.RULE_PACKS / "professional_loan.professional_credit" / "2016-10-01.r2.yaml"
R1 = PACK.with_name("2016-10-01.r1.yaml")
CODE = "professional_loan.professional_credit"


def _pack() -> packs.Pack:
    return rule_packs.load_file(PACK)


def test_the_pack_loads_beside_the_invoice_packs() -> None:
    pack = _pack()
    assert (pack.code, pack.effective_from.isoformat(), pack.revision) == (CODE, "2016-10-01", 2)
    assert [p.code for p in rule_packs.load_dir(rule_packs.RULE_PACKS)] == [
        "b2b_invoice.commercial_b2b",
        "b2c_invoice.consumer_b2c",
        "consumer_instalment_loan.consumer_credit_ccd2",  # M3b-4
        "consumer_instalment_loan.consumer_credit_pre_ccd2",
        CODE,
        CODE,
    ]
    # review round 1 changed words and references only: the computation is r1's
    assert pack.compute_sha256 == rule_packs.load_file(R1).compute_sha256
    assert pack.components == (
        "capitalised_interest",
        "contractual_indemnity",
        "contractual_interest",
        "late_interest",
        "legal_interest",
    )


def test_its_migration_is_generated_and_unchanged() -> None:
    assert rule_packs.check() == []
    [r1] = rule_packs.MIGRATIONS.glob(
        "*_rule_pack_professional_loan_professional_credit_20161001_r1.sql"
    )
    [r2] = rule_packs.MIGRATIONS.glob(
        "*_rule_pack_professional_loan_professional_credit_20161001_r2.sql"
    )
    assert "20261211090000" < r1.name < r2.name


def _plan_quotes() -> set[str]:
    return set(re.findall(r"« (.*?) »", PLAN.read_text(encoding="utf-8")))


def test_every_reference_was_read_on_its_day_and_is_quoted_from_the_reading() -> None:
    quotes = _plan_quotes()
    refs = _pack().content["legal_references"]
    assert len(refs) >= 20
    for key, ref in refs.items():
        # the texts review round 1 read for r2, on 2026-12-13; the others on 2026-12-12
        assert ref["read_on"] == ("2026-12-13" if key in ROUND_1_TEXTS else "2026-12-12"), key
        assert ref.get("versions_read"), key
        assert ref["url"].startswith("https://librejustice.fr/"), key
        assert ref["quote"] in quotes, f"{key}: the quote is not in the plan's reading table"
        assert "…" not in ref["quote"].replace("[…]", ""), key


ROUND_1_TEXTS = {"cass_com_2026_09_09", "cass_com_2021_06_16", "cpc_642", "cass_3e_2018_03_08"}


def test_the_decisions_are_described_as_they_hold() -> None:
    """Cass. 1re civ. 23 juin 1993 held the payment LATE (credited after the delay); CA Angers
    held a waiver on its facts — the engine judges none (brief A)."""
    refs = _pack().content["legal_references"]
    assert "le paiement était tardif" in refs["cass_1re_1993_06_23"]["quote"]
    assert "held late" in refs["cass_1re_1993_06_23"]["note"]
    assert "judges no waiver" in refs["ca_angers_2026_06_16"]["note"]
    plan = PLAN.read_text(encoding="utf-8")
    assert "the Cour de cassation **upheld** it" in plan
    assert "transfer order on 5 June" in plan and "credited on 11 June" in plan


def test_the_statutory_figures() -> None:
    c = _pack().content
    assert (c["applies_by"], c["transitional_ref"]) == ("contract_date", "ord_2016_131_art_9")
    assert c["coverage"] == {"contract_date_from": "2016-10-01"}
    assert c["conventions"] == {
        "first_day_offset": 1,
        "period": "half_open",
        "year": "calendar",
        "rounding": "half_up_per_line",
    }
    assert c["inputs"]["contract_terms.rate_type"]["allowed"] == ["fixed"]
    schedule, late, fallback = c["streams"]
    assert (schedule["source"], schedule["until"][0]["event"]) == ("schedule", "acceleration")
    assert late["start"]["requires"] == {
        "notice_event": "formal_notice",
        "with": "regularisation_days",
        "expired_before": "acceleration",
    }
    assert late["start"]["ref"] == [
        "cass_1re_2015_06_03",
        "cass_1re_1993_06_23",
        "ca_angers_2026_06_16",
        "cpc_642",
        "cass_3e_2018_03_08",
    ]
    assert late["base"] == ["principal", "capitalised_interest"]
    [opening] = late["stop"]
    assert opening["keep_if"] == {"kinds": ["sauvegarde", "redressement"], "loan_term_ge": "P1Y"}
    assert opening["keep_rate"] == {"term": "contract_terms.contract_rate_percent"}
    assert set(late["open_questions"]) == {"OQ-58", "OQ-101", "OQ-106", "OQ-108", "OQ-109"}
    assert fallback["enabled_if_absent"] == [
        "contract_terms.late_rate_percent",
        "contract_terms.late_margin_pp",
    ]
    [indemnity] = c["charges"]
    assert (indemnity["at"], indemnity["requires_event"]) == (
        {"event": "acceleration"},
        ["formal_notice"],
    )
    cap = c["capitalisation"]
    assert (cap["requires_term"], cap["never_after"]) == (
        "contract_terms.capitalisation_clause",
        ["collective_proceeding_opened"],
    )
    assert c["allocation"]["not_yet_due_capital"] == "held_until_acceleration"
    [prescription] = c["limitation"]
    assert (prescription["period"], prescription["from"], prescription["basis"]) == (
        "P5Y",
        ["first_unregularised_incident_computed", "acceleration"],
        ["l110_4"],
    )
    assert packs.states_period("P5Y", c["legal_references"]["l110_4"]["quote"])
    # the line names its open questions (its start; an incident a cut reading does not date), and
    # its text's note the first, which the card reads (private.rule_pack_limitation_lines)
    assert prescription["open_questions"] == ["OQ-107", "OQ-121"]
    assert "OQ-107" in c["legal_references"]["l110_4"]["note"]
    assert c["hors_calcul_if"] == [
        {
            "event": "collective_proceeding_opened",
            "kind": "liquidation",
            "ref": ["l641_3", "cass_com_2026_09_09"],
        },
        {"event": "judgment", "ref": "c_civ_1231_7"},
    ]


def test_the_rebuilt_schedule_equals_example_2_s_extract() -> None:
    """ROADMAP M3-07: « Rebuilt schedule matches a reference schedule to the cent »
    (CALCULATION_RULES §6 example 2: #38 and #39), from the contract's terms (`from_terms`)."""
    terms = {
        "principal_minor": 5000000,
        "contract_rate_percent": "4.2",
        "term_months": 60,
        "first_due_date": "2022-07-10",
        "payment_frequency": "monthly",
        "instalment_minor": 92535,
    }
    lines = sched.from_terms("L", terms)
    assert isinstance(lines, list)
    rows = {
        x.seq: (x.due_date, 92535, x.interest_minor, x.capital_minor, x.crd_after_minor)
        for x in lines
    }
    assert rows[38] == (date(2025, 8, 10), 92535, 7145, 85390, 1956047)
    assert rows[39] == (date(2025, 9, 10), 92535, 6846, 85689, 1870358)
    assert sum(x.capital_minor for x in lines) == 5000000


@pytest.mark.parametrize(
    ("terms", "reason"),
    [
        (
            {"contract_rate_percent": "4.2", "term_months": 60, "first_due_date": "2022-07-10"},
            "terms_incomplete",
        ),
        (
            {
                "principal_minor": 5000000,
                "contract_rate_percent": "4.2",
                "term_months": 60,
                "first_due_date": "2022-07-10",
                "payment_frequency": "quarterly",
            },
            "not_monthly",
        ),
        (
            {
                "principal_minor": 5000000,
                "contract_rate_percent": "4.2",
                "term_months": 60,
                "first_due_date": "2022-07-10",
                "deferred_payment_months": 6,
            },
            "deferral",
        ),
        (
            {
                "principal_minor": 5000000,
                "contract_rate_percent": "4.2",
                "term_months": 60,
                "first_due_date": "2022-07-10",
                "instalment_minor": 92536,
            },
            "schedule_mismatch",
        ),
    ],
    ids=["no-principal", "quarterly", "deferred", "instalment-differs"],
)
def test_a_schedule_is_never_guessed(terms: dict[str, object], reason: str) -> None:
    """Review round 1 (UI-6): why no schedule is rebuilt, each worded on the card as what to do."""
    assert sched.from_terms("L", terms) == reason
    assert reason in (*sched.MISSING_WHY, "schedule_mismatch")


def test_the_schedule_missing_says_why() -> None:
    """Review round 1 (UI-6): the loader's reason is the status's detail (the card words it)."""
    case = golden.read_case(golden.GOLDEN / "professional_loan" / "pack-example-2.d1.yaml")
    facts = dataclasses.replace(
        case.facts, schedule=(), schedule_missing=(("PRO-2022-7", "not_monthly"),)
    )
    result = replay(facts, [golden.pack_for(case)], golden.book_for(case), through=case.as_of)
    assert {(s.reason, s.component, s.detail) for s in result.statuses if s.state == "blocked"} >= {
        ("schedule_missing", "contractual_interest", "not_monthly")
    }


def test_it_is_to_validate() -> None:
    signoff = yaml.safe_load(
        (golden.GOLDEN / "professional_loan" / golden.SIGNOFF).read_text("utf-8")
    )
    assert signoff["signoffs"] == []
    assert golden.check() == []


def test_the_golden_cases_of_the_claim_type() -> None:
    cases = [p for p in golden.case_paths() if p.parent.name == "professional_loan"]
    real = [p for p in cases if p.name.startswith("pack-")]
    assert len(real) >= 30
    for path in cases:
        ref = golden.read_case(path).pack
        source = "rule_packs" if path in real else "fixture"
        assert (ref.code, ref.source) == (CODE, source), path.name
    for path in real:
        outcome = golden.run_case(path)
        assert outcome.diffs == [], (path.name, outcome.diffs)
    [entry] = yaml.safe_load(
        golden.draft(golden.GOLDEN, "professional_loan", CODE, _pack().effective_from, 2)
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


@pytest.mark.parametrize(
    ("old", "new", "codes"),
    [
        (
            "    period: P5Y\n",
            "    period: P2Y\n",
            ["statutory_constant", "limitation_basis_period"],
        ),
        (
            "    ref: [l110_4, c_civ_2224, c_civ_2231, c_civ_2240, c_civ_2241, c_civ_2242]\n"
            "    basis: [l110_4]\n",
            "    ref: [c_civ_2224, c_civ_2231, c_civ_2240, c_civ_2241, c_civ_2242]\n",
            ["statutory_constant"],
        ),
        (
            "      requires: {notice_event: formal_notice, with: regularisation_days,"
            " expired_before: acceleration}\n",
            "",
            ["acceleration_notice_required"],
        ),
        (
            "  not_yet_due_capital: held_until_acceleration            # design §2.2 #17\n",
            "",
            ["not_yet_due_capital"],
        ),
        (
            "{event: collective_proceeding_opened, kind: liquidation, ref: [l641_3,"
            " cass_com_2026_09_09]}, ",
            "",
            ["liquidation_hors_calcul"],
        ),
        (
            "    from: [first_unregularised_incident_computed, acceleration]\n",
            "    from: [acceleration]\n",
            ["statutory_constant"],
        ),
        (
            "    enabled_if_absent: [contract_terms.late_rate_percent,"
            " contract_terms.late_margin_pp]\n",
            "",
            ["late_fallback_condition"],
        ),
        (
            "kinds: [sauvegarde, redressement]",
            "kinds: [sauvegarde, redressement, liquidation]",
            ["opening_keep_scope"],
        ),
        (
            "  requires_term: contract_terms.capitalisation_clause\n",
            "",
            ["capitalisation_forbidden"],
        ),
        (
            "  contract_date_from: 2016-10-01\n",
            "  contract_date_from: 2016-09-01\n",
            ["capitalisation_forbidden"],
        ),
    ],
    ids=[
        "two-years",
        "five-years-without-l110-4",
        "acceleration-without-notice",
        "capital-not-held",
        "liquidation-computed",
        "prescription-from-the-acceleration",
        "fallback-beside-the-late-clause",
        "keep-in-liquidation",
        "capitalisation-without-clause",
        "capitalisation-before-the-reform",
    ],
)
def test_each_rule_broken_on_the_real_pack_is_refused(
    tmp_path: Path, old: str, new: str, codes: list[str]
) -> None:
    assert _broken(tmp_path, old, new) == codes


@pytest.mark.parametrize(
    ("value", "ok"),
    [(5000000, True), (1, True), (0, False), (-5, False), ("5000000", False), (True, False)],
)
def test_terms_1_carries_the_capital_lent(value: object, ok: bool) -> None:
    """terms-1 gains `principal_minor` (« capital emprunté »), the rebuild's principal (plan §4);
    the SQL twin, `private.contract_terms_ok`, is compared in test_calc_facts_integration."""
    assert (terms_errors({"principal_minor": value}) == []) is ok


_NUMBERS = {
    "twenty": 20,
    "twenty-one": 21,
    "twenty-two": 22,
    "twenty-three": 23,
    "twenty-four": 24,
    "twenty-five": 25,
    "twenty-six": 26,
}


def test_progress_counts_the_pack_s_references() -> None:
    """Review round 1 (DOC-1): docs claim only what a command proves — PROGRESS's count of the
    references read is the pack's."""
    progress = (REPO / "docs" / "PROGRESS.md").read_text(encoding="utf-8")
    entry = progress[progress.index("**M3b-3 schedules + professional loan**") :]
    entry = entry[: entry.index("\n- Branch")]
    found = re.search(r"([A-Z][a-z]+(?:-[a-z]+)?) references read on LibreJustice", entry)
    assert found is not None
    assert _NUMBERS[found.group(1).lower()] == len(_pack().content["legal_references"])
