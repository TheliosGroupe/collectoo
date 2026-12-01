"""M3b-1 (plan docs/design/m3b-1-plan.md §1; design §7.2, §17 row M3b-1; ROADMAP M3-08): the first
committed rule pack, `worker/rule_packs/b2b_invoice.commercial_b2b/2019-04-26.r1.yaml`.

* It loads through every validator, is the only claim-type pack committed, and has its generated
  migration (`rule_packs check`).
* Every reference names the versions read and was read on 2026-11-30 (review round 2's on
  2026-12-01); every quote is one of the plan's reading tables, word for word (the tables are the
  record of what was read).
* Its statutory figures are the texts': the day after the due date (L441-10 II « le jour suivant »),
  the €40 as 4 000 euro cents the day after (D441-5; « … réglées après cette date »), its bars, a
  five-year prescription (L110-4 I, C. civ. 2224) and — review round 2 — one year from the due
  date for the sums due for an operator's electronic communications services (C. postes et comm.
  électr. L34-2 al. 2, professional customers included: Cass. com. 4 déc. 2024, 23-18.743), the
  four rate cases.
* It is TO VALIDATE: SIGNOFF.yaml is unsigned and no migration writes `rule_pack_validation`.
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
PLAN = REPO / "docs" / "design" / "m3b-1-plan.md"
PACK = rule_packs.RULE_PACKS / "b2b_invoice.commercial_b2b" / "2019-04-26.r1.yaml"
ROUND_2_REFERENCES = {"l110_4", "cpce_l34_2", "cass_com_2024_12_04", "cass_2e_2009_05_14"}


def _pack() -> packs.Pack:
    return rule_packs.load_file(PACK)


def test_the_pack_loads_and_is_the_only_claim_type_pack() -> None:
    pack = _pack()
    assert (pack.code, pack.effective_from.isoformat(), pack.revision) == (
        "b2b_invoice.commercial_b2b",
        "2019-04-26",
        1,
    )
    assert [p.code for p in rule_packs.load_dir(rule_packs.RULE_PACKS)] == [pack.code]
    assert pack.indices == ("ecb_mro", "legal_rate_consumer_creditor", "legal_rate_other")
    assert pack.components == ("b2b_flat_indemnity", "late_penalty")


def test_its_migration_is_generated_and_unchanged() -> None:
    assert rule_packs.check() == []


def _plan_quotes() -> set[str]:
    return set(re.findall(r"« (.*?) »", PLAN.read_text(encoding="utf-8")))


def test_every_reference_was_read_in_its_versions_and_is_quoted_from_the_reading() -> None:
    quotes = _plan_quotes()
    refs = _pack().content["legal_references"]
    assert len(refs) >= 15
    for key, ref in refs.items():
        # review round 2 (C. postes et comm. électr. L34-2): L110-4 read again in full, and three
        # references, on 2026-12-01 (plan §12)
        read_on = "2026-12-01" if key in ROUND_2_REFERENCES else "2026-11-30"
        assert ref["read_on"] == read_on, key
        assert ref.get("versions_read"), key
        assert ref["url"].startswith("https://librejustice.fr/"), key
        assert ref["quote"] in quotes, f"{key}: the quote is not in the plan's reading table"


def test_the_statutory_figures() -> None:
    c = _pack().content
    assert c["coverage"] == {"first_late_day_from": "2019-04-26"}
    assert c["applies_by"] == "accrual_day"
    assert c["conventions"]["first_day_offset"] == 1
    assert c["conventions"]["year"] == "calendar"
    [stream] = c["streams"]
    assert stream["base"] == ["principal"]
    assert {s["event"] for s in stream["stop"]} == {
        "collective_proceeding_opened",
        "surendettement_admissible",
        "judicial_delay",
    }
    cases = stream["rate"]["cases"]
    assert set(cases) == {"cgv_rate", "legal_rate_multiple", "no_clause", "unknown"}
    assert cases["no_clause"] == {"index": "ecb_mro", "fixing": "semester_start", "plus_pp": "10"}
    assert cases["legal_rate_multiple"]["times_term"] == "creditor_terms.cgv_legal_multiple"
    assert cases["legal_rate_multiple"]["floor_check"]["times"] == "3"
    [charge] = c["charges"]
    assert charge["amount"] == {"fixed_minor": 4000, "currency": "EUR"}
    assert charge["at"] == {"anchor": "item.due_date", "offset_days": 1}
    assert {"seller_included": "b2b_flat_indemnity"} in charge["unless"]
    assert charge["hold_while"] == [{"hold": "dispute"}]
    assert charge["bears_interest"] is False
    assert c["capitalisation"] is False
    general, operator = c["limitation"]
    assert (general["kind"], general["period"], general["from"]) == (
        "prescription",
        "P5Y",
        "item.due_date",
    )
    assert general["interrupted_by"] == ["acknowledgement", "court_claim_filed"]
    assert general["ref"][0] == "l110_4"
    # review round 2: the sums due for an operator's electronic communications services prescribe
    # in one year from their exigibility (C. postes et comm. électr. L34-2 al. 2), for its
    # professional customers too (Cass. com. 4 déc. 2024, 23-18.743), and no letter interrupts it
    # (Cass. 2e civ. 14 mai 2009, 08-17.063); the file does not say whether its creditor is an
    # operator (OQ-105), so every invoice carries both dates, the earlier the conservative bound
    assert (operator["kind"], operator["period"], operator["from"]) == (
        "prescription",
        "P1Y",
        ["item.due_date"],
    )
    assert operator["interrupted_by"] == ["court_claim_filed"]
    assert operator["ref"] == [
        "cpce_l34_2",
        "cass_com_2024_12_04",
        "cass_2e_2009_05_14",
        "c_civ_2241",
    ]
    assert "OQ-105" in c["legal_references"]["cpce_l34_2"]["note"]
    # PR #59's verifier: « CPCE » is the Code des procédures civiles d'exécution in this
    # repository; the Code des postes et des communications électroniques is written out (the key
    # `cpce_l34_2` is an identifier and stays)
    title = c["legal_references"]["cpce_l34_2"]["title"]
    assert title == "C. postes et comm. électr. art. L34-2 al. 2"
    assert c["inputs"]["item.due_date"]["required"] is True
    assert c["inputs"]["creditor_terms.penalty_clause"]["values"] == [
        "cgv_rate",
        "legal_rate_multiple",
        "no_clause",
        "unknown",
    ]


def test_it_is_to_validate() -> None:
    signoff = yaml.safe_load(
        (golden.GOLDEN / "b2b_invoice" / golden.SIGNOFF).read_text(encoding="utf-8")
    )
    assert signoff["signoffs"] == []
    for path in golden.MIGRATIONS.glob("*.sql"):
        code = golden._SQL_COMMENT.sub(" ", path.read_text(encoding="utf-8"))
        assert not golden._WRITES.search(code), path.name
    assert golden.check() == []


def test_the_golden_cases_of_the_claim_type_run_on_the_committed_pack() -> None:
    """A signed entry can only name the committed pack's own cases: every b2b_invoice case runs on
    it, none on the M3a-2 fixture."""
    cases = golden.case_paths()
    b2b = [p for p in cases if p.parent.name == "b2b_invoice"]
    assert len(b2b) >= 11
    for path in b2b:
        ref = golden.read_case(path).pack
        assert (ref.code, ref.source) == ("b2b_invoice.commercial_b2b", "rule_packs"), path.name


def _broken(tmp_path: Path, old: str, new: str) -> list[str]:
    text = PACK.read_text(encoding="utf-8")
    assert text.count(old) == 1, old
    path = tmp_path / PACK.parent.name / PACK.name
    path.parent.mkdir(parents=True)
    path.write_text(text.replace(old, new), encoding="utf-8")
    with pytest.raises(RulePackInvalid) as exc:
        rule_packs.load_file(path, root=tmp_path)
    return [e.code for e in exc.value.errors]


_OPERATOR_REF = "ref: [cpce_l34_2, cass_com_2024_12_04, cass_2e_2009_05_14, c_civ_2241]"


@pytest.mark.parametrize(
    ("old", "new", "codes"),
    [
        # one year is C. postes et comm. électr. L34-2's: citing L110-4 instead
        (_OPERATOR_REF, "ref: [l110_4, c_civ_2241]", ["statutory_constant"]),
        # « … à compter de la date de leur exigibilité. »: never from another anchor too
        (
            "    from: [item.due_date]\n",
            "    from: [item.due_date, acceleration]\n",
            ["statutory_constant"],
        ),
        # five years is L110-4's: citing L34-2 instead
        (
            "ref: [l110_4, c_civ_2224, c_civ_2240, c_civ_2241]",
            "ref: [cpce_l34_2, c_civ_2224, c_civ_2240, c_civ_2241]",
            ["statutory_constant"],
        ),
        # two years: neither text's
        ("    period: P1Y\n", "    period: P2Y\n", ["statutory_constant"]),
    ],
    ids=["l34-2-without-its-text", "l34-2-from-another-anchor", "l110-4-without-its-text", "p2y"],
)
def test_each_prescription_broken_on_the_real_pack_is_refused(
    tmp_path: Path, old: str, new: str, codes: list[str]
) -> None:
    """M3b-1 review round 2: the B2B `statutory_constant` accepts each period only with its own
    text, and L34-2's year only from the due date."""
    assert _broken(tmp_path, old, new) == codes
