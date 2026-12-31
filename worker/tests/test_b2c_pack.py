"""M3b-2 (plan docs/design/m3b-2-plan.md; design §7.3, §17 row M3b-2; ROADMAP M3-09): the committed
B2C pack, `worker/rule_packs/b2c_invoice.consumer_b2c/2016-10-01.r1.yaml`.

* It loads through every validator, beside the B2B pack, and has its generated migration.
* Every reference names the versions read and was read on LibreJustice on 2026-12-12; every quote
  is one of the plan's reading table (§1), word for word, a cut written « […] ».
* Its rules are the texts': legal interest « […] à compter de la mise en demeure. » (C. civ.
  1231-6) from the day after a notice's receipt, recorded with its document — never the due date
  (C. civ. 1344's contract route, OQ-3) —, at the legal rate of the creditor's category (CMF L313-2
  al. 2); stopped at a surendettement admissibility (C. conso L722-14); no €40 (C. com. L441-10 II
  binds « Tout professionnel »), no capitalisation; two indicative prescriptions: two years (C.
  conso L218-2) from the earlier of the issue and due dates (OQ-104: the law's start is « la date
  de la connaissance des faits qui permet au professionnel d'exercer son action », Cass. 1re civ.
  19 mai 2021 pt 7, which the file does not hold) and one year from the due date for the sums due
  for an operator's electronic communications services (C. postes et comm. électr. L34-2 al. 2;
  OQ-105).
* No quote of the slice is cut with a bare ellipsis: a cut is « […] » (brief A; review round 1,
  LAW-5).
* It is TO VALIDATE; its golden cases (`pack-*`) run on it, the M3a-4 cases on the fixture.
"""

from __future__ import annotations

import inspect
import re
from pathlib import Path

import pytest
import yaml

from collectoo_worker import golden, rule_packs
from collectoo_worker.engine import packs
from collectoo_worker.engine import replay as engine_replay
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
        "professional_loan.professional_credit",  # r1, and r2 from M3b-3's review round 1
    ]
    assert pack.indices == ("legal_rate_consumer_creditor", "legal_rate_other")
    assert pack.components == ("legal_interest",)


def test_its_migration_is_generated_and_unchanged() -> None:
    assert rule_packs.check() == []
    [migration] = rule_packs.MIGRATIONS.glob("*_rule_pack_b2c_invoice_consumer_b2c_20161001_r1.sql")
    assert migration.name > "20261209090200"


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
    # « […] à compter de la mise en demeure. » (C. civ. 1231-6): its receipt, proved by its document
    start = {k: v for k, v in stream["start"].items() if k != "ref"}
    assert start == {"event": "formal_notice", "date": "received_on", "requires_evidence": True}
    assert stream["start"]["ref"][:2] == ["c_civ_1231_6", "c_civ_1344"]
    assert stream["stop"] == [{"event": "surendettement_admissible", "ref": "l722_14"}]
    assert stream["rate"] == {"index": "legal_rate", "category": "creditor", "per": "semester"}
    # « Il comprend un taux applicable lorsque le créancier est une personne physique n'agissant pas
    # pour des besoins professionnels et un taux applicable dans tous les autres cas. » (CMF L313-2
    # al. 2): the rate of the creditor's category, cited (review round 1, LAW-1)
    assert "cmf_l313_2" in stream["ref"]
    assert set(stream["open_questions"]) == {"OQ-3", "OQ-102"}
    # no €40 (« Tout professionnel »), no capitalisation, no recovery fee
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
    l313_2 = refs["cmf_l313_2"]
    assert l313_2["url"] == "https://librejustice.fr/norm/fr/code-monetaire-et-financier/l313-2"
    assert l313_2["versions_read"] == ["2015-01-01/"]
    assert l313_2["quote"] == (
        "Il comprend un taux applicable lorsque le créancier est une personne physique n'agissant"
        " pas pour des besoins professionnels et un taux applicable dans tous les autres cas."
    )
    # review round 1 (LAW-2, LAW-10): Cass. 1re civ. 19 mai 2021 as it states itself — the start is
    # the knowledge of the facts, which the works' completion or the services' performance « peut »
    # characterise (pt 7), and in that very case the court kept the invoice's issue date (pt 11) —
    # and the start the line uses is « à vérifier » (OQ-104)
    for key in ("l218_2", "cass_1re_2021_05_19"):
        note = refs[key]["note"]
        assert "à vérifier" in note and "OQ-104" in note, key
        assert "not from the invoice" not in note, key
        assert "earlier known bound" not in note, key
    cass = refs["cass_1re_2021_05_19"]["note"]
    assert "la date d'établissement de la facture" in cass and "pt 11" in cass
    # Cass. 2e civ. 14 mai 2009 judged Orange's invoices to « l'usager », under art. 2244 in its
    # version then in force: it never says consumer (LAW-2)
    orange = refs["cass_2e_2009_05_14"]["note"]
    assert "consumer" not in orange and "2244" in orange and "Mme X" in orange
    assert c["hors_calcul_if"] == [{"event": "judgment", "ref": "c_civ_1231_7"}]


def test_it_is_to_validate() -> None:
    signoff = yaml.safe_load((golden.GOLDEN / "b2c_invoice" / golden.SIGNOFF).read_text("utf-8"))
    assert signoff["signoffs"] == []
    for path in golden.MIGRATIONS.glob("*.sql"):
        code = golden._SQL_COMMENT.sub(" ", path.read_text(encoding="utf-8"))
        assert not golden._WRITES.search(code), path.name
    assert golden.check() == []


#: Review round 5 (new:engine-seller-skip-flag-mutant-survives): the cases on the test variant of
#: the committed pack (`worker/tests/fixtures/rule_packs/variants/`), never signed.
VARIANT_CASES = ("seller-included-before-start.skip-false.yaml",)


def test_the_golden_cases_of_the_claim_type() -> None:
    """The `pack-*` cases run on the committed pack (a signed entry can name only those); the M3a-4
    cases stay on the M3a-2 fixture, as they were written; review round 5: VARIANT_CASES on the test
    variant of the committed pack."""
    cases = [p for p in golden.case_paths() if p.parent.name == "b2c_invoice"]
    real = [p for p in cases if p.name.startswith("pack-")]
    assert len(real) >= 10
    assert {p.name for p in cases} >= set(VARIANT_CASES)
    for path in cases:
        ref = golden.read_case(path).pack
        source = (
            "rule_packs" if path in real else "variant" if path.name in VARIANT_CASES else "fixture"
        )
        assert (ref.code, ref.source) == (CODE, source), path.name
    for path in real:
        outcome = golden.run_case(path)
        assert outcome.diffs == [], (path.name, outcome.diffs)
    [entry] = yaml.safe_load(
        golden.draft(golden.GOLDEN, "b2c_invoice", CODE, _pack().effective_from, 1)
    )
    assert sorted(c["file"] for c in entry["cases"]) == sorted(p.name for p in real)


def _broken(tmp_path: Path, old: str | tuple[str, ...], new: str | tuple[str, ...]) -> list[str]:
    """The real pack with `old` replaced by `new` (several pairs when both are tuples), refused:
    the codes of its errors."""
    olds = old if isinstance(old, tuple) else (old,)
    news = new if isinstance(new, tuple) else (new,)
    text = PACK.read_text(encoding="utf-8")
    for a, b in zip(olds, news, strict=True):
        assert text.count(a) == 1, a
        text = text.replace(a, b)
    path = tmp_path / PACK.parent.name / PACK.name
    path.parent.mkdir(parents=True)
    path.write_text(text, encoding="utf-8")
    with pytest.raises(RulePackInvalid) as exc:
        rule_packs.load_file(path, root=tmp_path)
    return [e.code for e in exc.value.errors]


_START = "    start: {event: formal_notice, date: received_on, requires_evidence: true,"
_STOP = "    stop: [{event: surendettement_admissible, ref: l722_14}]\n"
_RATE = "    rate: {index: legal_rate, category: creditor, per: semester}\n"
_GENERAL = (
    "    period: P2Y\n    from: [item.issue_date, item.due_date]\n"
    "    interrupted_by: [acknowledgement, court_claim_filed]\n"
)
_KIND = "  - kind: prescription                                  # C. conso L218-2"
_OPERATOR = "    interrupted_by: [court_claim_filed]\n"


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
        # review round 1 (LAW-1): « l'intérêt au taux légal » (C. civ. 1231-6) is the creditor's
        # category's (CMF L313-2 al. 2): never the other category for every creditor, never ECB + 10
        (_RATE, _RATE.replace("creditor,", "consumer_creditor,"), ["statutory_constant"]),
        (
            _RATE,
            '    rate: {index: ecb_mro, fixing: semester_start, plus_pp: "10", per: semester}\n',
            ["statutory_constant"],
        ),
        # review round 1 (LAW-7): the admissibility stop cites C. conso L722-14
        (_STOP, _STOP.replace("ref: l722_14", "ref: c_civ_1231_6"), ["admissibility_stop_missing"]),
        # review round 1 (LAW-6): L218-2 « […] se prescrit par deux ans. » is a prescription: a
        # forclusion two years from an acceleration is refused as the same prescription would be
        (
            (_KIND, _GENERAL),
            (
                _KIND.replace("prescription", "forclusion  "),
                "    period: P2Y\n    from: [acceleration]\n"
                "    interrupted_by: [court_claim_filed]\n",
            ),
            ["statutory_constant"],
        ),
        # review round 1 (ENG-4): L34-2's year counts a court claim only (Cass. 2e civ. 14 mai 2009
        # « […] cette énumération est limitative […] »; OQ-105's conservative default)
        (
            _OPERATOR,
            "    interrupted_by: [acknowledgement, court_claim_filed]\n",
            ["statutory_constant"],
        ),
        (
            _OPERATOR,
            _OPERATOR + "    restart_after: [acknowledgement]\n",
            ["statutory_constant"],
        ),
        # review round 1 (UI-6): L34-2 cited at the end of its URL, not inside L34-2-1's
        ("electroniques/l34-2\n", "electroniques/l34-2-1\n", ["statutory_constant"]),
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
        "rate-of-the-consumer-creditor-category",
        "rate-ecb-plus-ten-points",
        "admissibility-stop-citing-another-text",
        "two-years-declared-a-forclusion",
        "one-year-interrupted-by-an-acknowledgement",
        "one-year-restarted-after-an-acknowledgement",
        "l34-2-cited-inside-a-url",
    ],
)
def test_each_rule_broken_on_the_real_pack_is_refused(
    tmp_path: Path, old: str, new: str, codes: list[str]
) -> None:
    assert _broken(tmp_path, old, new) == codes


def test_a_crafted_anchor_is_named_never_a_crash(tmp_path: Path) -> None:
    """Review round 1 (ENG-3): a `from` holding a mapping is refused by name (the B2C check and the
    schema), never a TypeError (the checker's promise, `_limitation_name`)."""
    codes = _broken(
        tmp_path, "    from: [item.issue_date, item.due_date]\n", "    from: [{a: 1}]\n"
    )
    assert codes == ["statutory_constant", "schema"]


_QUOTE = re.compile(r"«([^»]*)»")
#: A cut written with an ellipsis: one opening a quote, or after a space or a bracket (a UI
#: ellipsis ends a word, « Choisissez… », and is no cut; « […] » is the cut, brief A).
_CUT = re.compile(r"(?:^|[\s(])…")
#: Review round 2 (new:compliance-oq105-double-bracket): the cut is « […] » exactly; a bracket
#: doubled around it is no cut either.
_DOUBLED = re.compile(r"\[\[\u2026\]|\[\u2026\]\]")


def _cuts(text: str) -> list[str]:
    return [
        s for s in _QUOTE.findall(text) if _DOUBLED.search(s) or _CUT.search(s.replace("[…]", ""))
    ]


def _from(path: Path, start: str) -> str:
    text = path.read_text(encoding="utf-8")
    return text[text.index(start) :]


def _between(path: Path, start: str, end: str) -> str:
    text = path.read_text(encoding="utf-8")
    i = text.index(start)
    return text[i : text.index(end, i + len(start))]


#: The COMPLIANCE rows this slice changes (`git diff <its base> -- docs/COMPLIANCE.md`, the rows of
#: its `+|` lines: review round 9 added CPCE-03, which round 8 edited;
#: new:cpce03-quote-ellipsis-unguarded).
COMPLIANCE_ROWS = ("CPCE-03", "INT-01", "INT-14", "OQ-104", "OQ-105")

#: The pages of the claim policy this slice changes (review round 9: accessories-section.tsx quoted
#: R124-3 1° with an ellipsis).
WEB_FILES = (
    "apps/web/src/lib/calc/accessories.ts",
    "apps/web/src/lib/calc/claim-policy.ts",
    "apps/web/src/lib/calc/card.ts",
    "apps/web/src/app/backoffice/clients/[id]/reversement/accessories-section.tsx",
    "apps/web/src/app/backoffice/dossiers/[id]/calc-cards.tsx",
    "apps/web/src/app/backoffice/dossiers/[id]/fact-form.tsx",
)


def test_the_cut_guard_reads_a_bare_and_a_doubled_ellipsis() -> None:
    """Review round 2: the guard's own reading — a bare ellipsis opening a quote or after a space,
    and a doubled bracket around the cut, are refused; « […] » and a UI ellipsis (« Choisissez… »)
    are not. (The refused forms are written with escapes, so this module stays clean.)"""
    assert _cuts("« \u2026 retard dans le paiement \u2026 »") != []
    assert _cuts("« [[\u2026]] la prescription […] »") != []
    assert _cuts("« […] la prescription [\u2026]] »") != []
    assert _cuts("« […] la prescription […] »") == []
    assert _cuts("« Choisissez… »") == []


def test_no_quote_of_the_slice_is_cut_with_an_ellipsis() -> None:
    """Review round 1 (LAW-5, UI-8): brief A — a cut in a quote is « […] », never an ellipsis. The
    whole pack (its comments and notes too) and its migration, the plan, CALCULATION_RULES §3.4, the
    ADR's B2C block, every COMPLIANCE row the slice changes (review round 2: INT-01, INT-14 and
    OQ-105 beside OQ-104; review round 9: CPCE-03), the slice's fixtures, its validators' messages,
    the summary's note rule, this module and (review round 9) the claim policy's pages."""
    docs = REPO / "docs"
    [migration] = rule_packs.MIGRATIONS.glob("*_rule_pack_b2c_invoice_consumer_b2c_20161001_r1.sql")
    compliance = (docs / "COMPLIANCE.md").read_text(encoding="utf-8")
    checker = packs._Checker
    scopes = {
        "pack": PACK.read_text(encoding="utf-8"),
        "migration": migration.read_text(encoding="utf-8"),
        "plan": PLAN.read_text(encoding="utf-8"),
        "CALCULATION_RULES §3.4": _between(
            docs / "CALCULATION_RULES.md", "### 3.4 B2C invoice pack", "\n#"
        ),
        "ADR-0015 B2C": _between(
            docs / "adr" / "0015-calculation-engine-and-accrual-posting.md",
            "## Decision — B2C pack (M3b-2)",
            "\n## Left open",
        ),
        # review round 2 (LAW-5, UI-8): every COMPLIANCE row the slice changes, not OQ-104's alone
        **{
            f"COMPLIANCE {row}": next(
                x for x in compliance.split("\n") if x.startswith(f"| {row} |")
            )
            for row in COMPLIANCE_ROWS
        },
        "fixtures": _from(
            REPO / "worker" / "tests" / "fixtures" / "rule_packs" / "invalid_cases.yaml",
            "# -- M3b-2 (plan",
        ),
        # review round 5: the test variant of the committed pack
        "variant": (golden.VARIANT_PACKS / CODE / "2016-10-01.r1.yaml").read_text(encoding="utf-8"),
        "validators": "\n".join(
            [
                inspect.getsource(f)
                for f in (
                    checker._admissibility_stop,
                    checker._consumer_notice_start,
                    checker._b2c_rate,
                    checker._prescription_kind,
                    checker._b2c_prescription,
                    checker._one_year_interruptions,
                )
            ]
            + [
                _between(Path(packs.__file__), "#: The B2C prescriptions", "B2C_PRESCRIPTIONS:"),
                *(
                    packs.ERRORS[c][1]
                    for c in ("admissibility_stop_missing", "consumer_notice_start")
                ),
            ]
        ),
        "summary": _between(
            Path(engine_replay.__file__), "#: An interest stream that starts", "class Status"
        ),
        "this module": Path(__file__).read_text(encoding="utf-8"),
        **{name: (REPO / name).read_text(encoding="utf-8") for name in WEB_FILES},
    }
    for name, text in scopes.items():
        assert _cuts(text) == [], name
