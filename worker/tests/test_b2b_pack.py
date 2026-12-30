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
* What names its two prescriptions on the fact form (carried from M3b-2 so that its migration is
  final when PR #59 merges): the five years' texts (`basis`: C. com. L110-4 I, C. civ. 2224, each
  stating « cinq ans ») and L34-2's claims in al. 2's words (`scope_fr`).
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


def test_the_pack_loads_beside_the_b2c_pack() -> None:
    pack = _pack()
    assert (pack.code, pack.effective_from.isoformat(), pack.revision) == (
        "b2b_invoice.commercial_b2b",
        "2019-04-26",
        1,
    )
    # M3b-2: the B2C pack is committed beside it
    assert [p.code for p in rule_packs.load_dir(rule_packs.RULE_PACKS)] == [
        pack.code,
        "b2c_invoice.consumer_b2c",
        "consumer_instalment_loan.consumer_credit_ccd2",  # M3b-4
        "consumer_instalment_loan.consumer_credit_pre_ccd2",
        "professional_loan.professional_credit",
        "professional_loan.professional_credit",  # r1, and r2 from M3b-3's review round 1
    ]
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
    # carried from M3b-2 (its copy fixes, 328c838) so that this pack's migration is final when PR
    # #59 merges: the five years are named with both their texts — C. com. L110-4 I « … entre
    # commerçants ou entre commerçants et non-commerçants … », C. civ. 2224 between two
    # non-commerçants, the same period from the same date — on every invoice, each stating it
    assert general["basis"] == ["l110_4", "c_civ_2224"]
    assert "scope_fr" not in general
    refs = c["legal_references"]
    assert all(packs.states_period("P5Y", refs[key]["quote"]) for key in general["basis"])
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
    # its scope, as al. 2 words it (never « an operator's services »), a whole-word span of its
    # quote, and its one text, which states its year
    assert operator["scope_fr"] == "des prestations de communications électroniques d'un opérateur"
    assert packs.whole_word_span(operator["scope_fr"], refs["cpce_l34_2"]["quote"])
    assert "basis" not in operator
    assert packs.states_period("P1Y", refs["cpce_l34_2"]["quote"])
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
_OPERATOR_SCOPE = "scope_fr: des prestations de communications électroniques d'un opérateur"
_GENERAL_BASIS = "basis: [l110_4, c_civ_2224]"


@pytest.mark.parametrize(
    ("old", "new", "codes"),
    [
        # one year is C. postes et comm. électr. L34-2's: citing L110-4 instead (its scope, al. 2's
        # words, then quotes no text of the line: a second refusal)
        (
            _OPERATOR_REF,
            "ref: [l110_4, c_civ_2241]",
            ["statutory_constant", "limitation_scope"],
        ),
        # « … à compter de la date de leur exigibilité. »: never from another anchor too
        (
            "    from: [item.due_date]\n",
            "    from: [item.due_date, acceleration]\n",
            ["statutory_constant"],
        ),
        # five years is L110-4's: citing L34-2 instead (its basis is then led by another text than
        # the first reference, and names L110-4, no longer cited)
        (
            "ref: [l110_4, c_civ_2224, c_civ_2240, c_civ_2241]",
            "ref: [cpce_l34_2, c_civ_2224, c_civ_2240, c_civ_2241]",
            ["statutory_constant", "limitation_basis", "limitation_basis"],
        ),
        # two years: neither text's
        ("    period: P1Y\n", "    period: P2Y\n", ["statutory_constant"]),
        # the five years named by 2224 first: not the line's first reference (M3b-2 on PR #59)
        (_GENERAL_BASIS, "basis: [c_civ_2224, l110_4]", ["limitation_basis"]),
        # the verifier's low (a): a basis text that states no period (C. civ. 2240, an
        # interruption), or another (C. civ. 2224's five years named beside L34-2's one)
        (_GENERAL_BASIS, "basis: [l110_4, c_civ_2240]", ["limitation_basis_period"]),
        (
            _OPERATOR_REF,
            "ref: [cpce_l34_2, c_civ_2224, cass_com_2024_12_04, cass_2e_2009_05_14, c_civ_2241]\n"
            "    basis: [cpce_l34_2, c_civ_2224]",
            ["limitation_basis_period"],
        ),
        # L34-2's scope other than al. 2's words: « an operator's services »
        (_OPERATOR_SCOPE, "scope_fr: des services d'un opérateur", ["limitation_scope"]),
        # the verifier's low (b) on L34-2's line: the period's words; a span that opens inside a
        # word; the period repeated as if it were the claims; al. 2's words with a capital; al.
        # 2's first twenty characters, then other words
        (_OPERATOR_SCOPE, "scope_fr: un an", ["limitation_scope"]),
        (
            _OPERATOR_SCOPE,
            "scope_fr: rofit de l'usager, pour les sommes dues",
            ["limitation_scope"],
        ),
        (
            _OPERATOR_SCOPE,
            "scope_fr: d'un an courant à compter de la date de leur exigibilité",
            ["limitation_scope"],
        ),
        (
            _OPERATOR_SCOPE,
            "scope_fr: Des prestations de communications électroniques d'un opérateur",
            ["limitation_scope"],
        ),
        (
            _OPERATOR_SCOPE,
            "scope_fr: des prestations de communications électroniques d'un fournisseur",
            ["limitation_scope"],
        ),
        # a scope quoted from a text the line cites but whose basis does not hold (C. civ. 2240)
        (
            _GENERAL_BASIS,
            f"{_GENERAL_BASIS}\n    scope_fr: du droit de celui contre lequel il prescrivait",
            ["limitation_scope"],
        ),
        # M3b-2 review round 1 (ENG-4): L34-2's year counts a court claim only (Cass. 2e civ. 14
        # mai 2009 « […] cette énumération est limitative […] »; OQ-105's conservative default)
        (
            "    interrupted_by: [court_claim_filed]\n",
            "    interrupted_by: [acknowledgement, court_claim_filed]\n",
            ["statutory_constant"],
        ),
        (
            "    interrupted_by: [court_claim_filed]\n",
            "    interrupted_by: [court_claim_filed]\n    restart_after: [acknowledgement]\n",
            ["statutory_constant"],
        ),
        # M3b-2 review round 1 (LAW-6): L110-4 I « […] se prescrivent par cinq ans […] » states a
        # prescription; declared a forclusion, the line would escape its period and anchors
        (
            "  - kind: prescription\n    period: P5Y\n    from: item.due_date\n"
            "    interrupted_by: [acknowledgement, court_claim_filed]\n",
            "  - kind: forclusion\n    period: P5Y\n    from: item.due_date\n"
            "    interrupted_by: [court_claim_filed]\n",
            ["statutory_constant"],
        ),
    ],
    ids=[
        "l34-2-without-its-text",
        "l34-2-from-another-anchor",
        "l110-4-without-its-text",
        "p2y",
        "five-years-named-by-2224-first",
        "five-years-named-by-2240-too",
        "l34-2-named-by-2224-too",
        "l34-2-scope-not-its-text-s",
        "l34-2-scope-the-period-s-words",
        "l34-2-scope-opens-inside-a-word",
        "l34-2-scope-repeats-the-period",
        "l34-2-scope-capitalised",
        "l34-2-scope-a-prefix-of-its-text-s",
        "five-years-scope-from-a-text-outside-its-basis",
        "one-year-interrupted-by-an-acknowledgement",
        "one-year-restarted-after-an-acknowledgement",
        "five-years-declared-a-forclusion",
    ],
)
def test_each_prescription_broken_on_the_real_pack_is_refused(
    tmp_path: Path, old: str, new: str, codes: list[str]
) -> None:
    """M3b-1 review round 2: the B2B `statutory_constant` accepts each period only with its own
    text, and L34-2's year only from the due date; what names a line (`basis`, `scope_fr`,
    carried from M3b-2) is its texts'."""
    assert _broken(tmp_path, old, new) == codes


@pytest.mark.parametrize(
    ("old", "scope", "line"),
    [
        # C. civ. 2224's words on the five years' line: a scope is checked against every text of
        # the line's basis, not its first only
        (_GENERAL_BASIS, "du jour où le titulaire d'un droit a connu", 0),
        # al. 2's words opening with each other form a complement takes: « pour », « de », « d' »
        (_OPERATOR_SCOPE, "pour les sommes dues en paiement des prestations", 1),
        (_OPERATOR_SCOPE, "de communications électroniques d'un opérateur", 1),
        (
            _OPERATOR_SCOPE,
            "d'un opérateur appartenant aux catégories visées au précédent alinéa",
            1,
        ),
    ],
    ids=["from-2224-the-second-text", "opens-with-pour", "opens-with-de", "opens-with-d-elided"],
)
def test_a_scope_of_its_texts_words_loads(tmp_path: Path, old: str, scope: str, line: int) -> None:
    """The passing cases of `limitation_scope` on the committed pack (format cases, not scopes the
    pack claims): a whole-word span of a quote of the line's basis, three words or more, opening
    with « des » (the pack's own), « du », « pour », « de » or « d' », the period not repeated."""
    text = PACK.read_text(encoding="utf-8")
    assert text.count(old) == 1
    new = f"{old}\n    scope_fr: {scope}" if old == _GENERAL_BASIS else f"scope_fr: {scope}"
    path = tmp_path / PACK.parent.name / PACK.name
    path.parent.mkdir(parents=True)
    path.write_text(text.replace(old, new), encoding="utf-8")
    loaded = rule_packs.load_file(path, root=tmp_path).content["limitation"][line]
    assert loaded["scope_fr"] == scope
