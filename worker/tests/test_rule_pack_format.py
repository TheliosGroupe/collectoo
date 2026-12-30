"""The rule-pack format (M3a-2; design docs/design/m3-calculation.md §7; plan
docs/design/m3a-2-plan.md §4).

* Every rule of design §7.6 has a failing fixture (fixtures/rule_packs/invalid_cases.yaml: a valid
  fixture with one textual change) that fails with exactly its named error, at its path, with its
  reason. Every error names the file, the path and the reason, and a file's errors are reported
  together.
* The loader refuses floats and the other YAML 1.1 readings (sexagesimal numbers, `yes`/`on`, `0x`
  integers, dates that are not ISO, an unquoted rate) before reading anything else.
* The four valid fixtures (the shapes of design §7.2 to §7.5) load. Their references are quoted word
  for word from design §3.1, never from memory.
* `compute_sha256` covers what the engine computes from, never labels, references or the revision
  (design §7.7.4).
"""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path
from typing import Any

import jsonschema
import pytest
import yaml

from collectoo_worker import rule_packs
from collectoo_worker.engine import packs
from collectoo_worker.engine.packs import RulePackInvalid

FIXTURES = Path(__file__).parent / "fixtures" / "rule_packs"
VALID = FIXTURES / "valid"
BASES = {
    "b2b": "b2b_invoice.commercial_b2b/2019-04-26.r1.yaml",
    "b2c": "b2c_invoice.consumer_b2c/2016-10-01.r1.yaml",
    "pro": "professional_loan.professional_credit/2016-10-01.r1.yaml",
    "consumer": "consumer_instalment_loan.consumer_credit_pre_ccd2/2016-10-10.r1.yaml",
}
REPO = Path(__file__).resolve().parents[2]
DESIGN = REPO / "docs" / "design" / "m3-calculation.md"


def _cases() -> list[dict[str, Any]]:
    data = yaml.safe_load((FIXTURES / "invalid_cases.yaml").read_text(encoding="utf-8"))
    cases: list[dict[str, Any]] = data["cases"]
    return cases


CASES = _cases()


def _base_text(base: str) -> str:
    return (VALID / BASES[base]).read_text(encoding="utf-8")


def _materialise(case: dict[str, Any], root: Path) -> Path:
    text = _base_text(case["base"])
    for old, new in case["replace"]:
        assert text.count(old) == 1, f"{case['id']}: {old!r} must occur once in {case['base']}"
        text = text.replace(old, new)
    path: Path = root / str(case.get("file", BASES[case["base"]]))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _load(path: Path) -> packs.Pack:
    return rule_packs.load_file(path, root=path.parents[1])


def _errors(path: Path) -> list[packs.PackError]:
    with pytest.raises(RulePackInvalid) as exc:
        _load(path)
    return exc.value.errors


# -- the valid fixtures ----------------------------------------------------------------------------


@pytest.mark.parametrize("base", sorted(BASES))
def test_the_valid_fixtures_load(base: str) -> None:
    pack = _load(VALID / BASES[base])
    pack_dir, file_name = BASES[base].split("/")
    assert pack.code == pack_dir
    assert f"{pack.effective_from.isoformat()}.r{pack.revision}.yaml" == file_name
    assert re.fullmatch(r"[0-9a-f]{64}", pack.compute_sha256)
    assert re.fullmatch(r"[0-9a-f]{64}", pack.document_sha256)
    assert pack.components == tuple(sorted(pack.content["components"]))
    assert pack.source_path == f"worker/rule_packs/{BASES[base]}"


def test_the_valid_fixtures_read_their_indices() -> None:
    assert _load(VALID / BASES["b2b"]).indices == (
        "ecb_mro",
        "legal_rate_consumer_creditor",
        "legal_rate_other",
    )
    assert _load(VALID / BASES["consumer"]).indices == ()
    assert _load(VALID / BASES["b2c"]).indices == (
        "legal_rate_consumer_creditor",
        "legal_rate_other",
    )


def _design_quotes() -> tuple[set[str], set[str]]:
    """The verbatim quotes and the URLs of design §3.1 (« Texts relied on »)."""
    text = DESIGN.read_text(encoding="utf-8")
    section = text.split("### 3.1 ")[1].split("### 3.2 ")[0]
    return set(re.findall(r"« (.*?) »", section)), set(re.findall(r"\((https://[^)]+)\)", section))


@pytest.mark.parametrize("base", sorted(BASES))
def test_every_fixture_reference_is_quoted_from_design_3_1(base: str) -> None:
    """A fixture never cites a text the design has not read and quoted: each quote is one of §3.1's,
    word for word, with its URL; the read date is the day the judge re-read them."""
    quotes, urls = _design_quotes()
    refs = _load(VALID / BASES[base]).content["legal_references"]
    for key, ref in refs.items():
        assert ref["quote"] in quotes, f"{base}.{key}: quote not in design §3.1"
        assert ref["url"] in urls, f"{base}.{key}: URL not in design §3.1"
        assert ref["read_on"] == "2026-11-09", key


def test_the_fixtures_are_not_rule_packs() -> None:
    """worker/rule_packs/ holds the packs committed slice by slice (design §17): since M3b-1 the
    b2b_invoice pack, since M3b-2 the b2c_invoice pack, since M3b-3 the professional_loan pack
    (r1, and r2 from its review round 1), since M3b-4 the two consumer_instalment_loan packs, never
    a fixture (whose label says so)."""
    committed = rule_packs.load_dir(rule_packs.RULE_PACKS)
    assert [(p.code, p.revision) for p in committed] == [
        ("b2b_invoice.commercial_b2b", 1),
        ("b2c_invoice.consumer_b2c", 1),
        ("consumer_instalment_loan.consumer_credit_ccd2", 1),
        ("consumer_instalment_loan.consumer_credit_pre_ccd2", 1),
        ("professional_loan.professional_credit", 1),
        ("professional_loan.professional_credit", 2),
    ]
    assert all("fixture" not in p.label_fr for p in committed)
    assert {p.document_sha256 for p in committed}.isdisjoint(
        _load(VALID / path).document_sha256 for path in BASES.values()
    )


# -- one failing fixture per rule ------------------------------------------------------------------


@pytest.mark.parametrize("case", CASES, ids=[c["id"] for c in CASES])
def test_each_invalid_fixture_fails_with_its_named_error(
    case: dict[str, Any], tmp_path: Path
) -> None:
    path = _materialise(case, tmp_path)
    errors = _errors(path)
    want = case["expect"]
    assert [e.code for e in errors] == [want["code"]], [str(e) for e in errors]
    e = errors[0]
    assert e.file == str(path.relative_to(tmp_path))
    assert e.path == want["path"], str(e)
    assert want["reason"] in e.reason, str(e)
    assert str(e).startswith(f"{e.file}: {e.path or '(root)'}: [{e.code}] ")


def test_every_named_error_has_its_failing_fixture() -> None:
    """Each validator's error code is exercised by a fixture (the directory rules by the tests
    below), and every §7.6 rule has at least one."""
    elsewhere = {
        "file_name",
        "revision_order",
        "yaml_syntax",
    }  # directories; a file that is not YAML
    covered = {c["expect"]["code"] for c in CASES} | elsewhere
    assert covered == set(packs.ERRORS), set(packs.ERRORS) ^ covered
    assert {c["rule"] for c in CASES} | {13} >= set(range(1, 16))
    for code, (rule, _what) in packs.ERRORS.items():
        assert rule in range(16), code


def test_a_file_s_errors_are_reported_together(tmp_path: Path) -> None:
    case = {
        "base": "b2b",
        "replace": [
            [
                "{event: surendettement_admissible, ref: l722_14}",
                "{event: surendettement_admissible, ref: x_y}",
            ],
            ["    base: [principal]\n", "    base: [principal, late_penalty]\n"],
            ["currency: EUR}", "currency: USD}"],
        ],
    }
    errors = _errors(_materialise(case, tmp_path))
    assert sorted(e.code for e in errors) == [
        "flat_indemnity_currency",
        "interest_on_interest",
        "reference_unresolved",
    ]
    with pytest.raises(RulePackInvalid) as exc:
        _load(tmp_path / BASES["b2b"])
    message = str(exc.value)
    assert message.count(BASES["b2b"]) == 3 and "streams[0].stop[1].ref" in message


# -- rule 2: the YAML scan -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "code"),
    [
        ("0.5", "float_scalar"),
        (".5", "float_scalar"),
        ("1.0e+3", "float_scalar"),
        ("-.inf", "float_scalar"),
        (".nan", "float_scalar"),
        ("1_000.5", "float_scalar"),
        ("190:20:30.15", "float_scalar"),
        ("1:30", "sexagesimal_scalar"),
        ("017", "integer_format"),
        ("0b101", "integer_format"),
        ("+12", "integer_format"),
        ("1_000", "integer_format"),
        ("yes", "boolean_word"),
        ("On", "boolean_word"),
        ("NO", "boolean_word"),
        ("2019-04-26 10:00:00", "non_iso_date"),
        ("26/04/2019", "non_iso_date"),
        ("2019-4-26", "non_iso_date"),
    ],
)
def test_the_scan_refuses_yaml_1_1_readings(value: str, code: str, tmp_path: Path) -> None:
    case = {
        "base": "b2b",
        "replace": [["capitalisation: false\n", f"capitalisation: false\nextra: {value}\n"]],
    }
    errors = _errors(_materialise(case, tmp_path))
    assert [(e.code, e.path) for e in errors] == [(code, "extra")]


def test_a_float_is_refused_anywhere_and_every_one_is_named(tmp_path: Path) -> None:
    case = {
        "base": "pro",
        "replace": [
            ["{type: integer, required: true}", "{type: integer, required: true, max: 1.5}"],
            ["loan_term_ge: P1Y}", "loan_term_ge: P1Y, extra: [0.25]}"],
        ],
    }
    errors = _errors(_materialise(case, tmp_path))
    assert [(e.code, e.path) for e in errors] == [
        ("float_scalar", "inputs.contract_terms.term_months.max"),
        ("float_scalar", "streams[1].stop[0].keep_if.extra[0]"),
    ]


@pytest.mark.parametrize("key", ["times", "plus_pp", "percent"])
def test_a_rate_key_must_be_a_quoted_string(key: str, tmp_path: Path) -> None:
    case = {
        "base": "b2b",
        "replace": [["capitalisation: false\n", f"capitalisation: false\nx: {{{key}: 10}}\n"]],
    }
    assert [(e.code, e.path) for e in _errors(_materialise(case, tmp_path))] == [
        ("unquoted_percent", f"x.{key}")
    ]


def test_not_yaml_and_empty_files(tmp_path: Path) -> None:
    path = tmp_path / BASES["b2b"]
    path.parent.mkdir(parents=True)
    path.write_text("schema: [unclosed\n", encoding="utf-8")
    assert [e.code for e in _errors(path)] == ["yaml_syntax"]
    path.write_text("", encoding="utf-8")
    assert [e.code for e in _errors(path)] == ["yaml_syntax"]
    path.write_text("- a list\n", encoding="utf-8")
    assert [e.code for e in _errors(path)] == ["schema"]


_CAP = "capitalisation: false\n"


@pytest.mark.parametrize(
    ("old", "new", "want"),
    [
        # an anchor and its alias: one value written in two places (each named)
        (
            "  late_penalty: {family: interest, ref: l441_10_ii}\n",
            "  late_penalty: {family: interest, ref: &r l441_10_ii}\n",
            [("yaml_anchor", "components.late_penalty.ref")],
        ),
        (
            "  late_penalty: {family: interest, ref: l441_10_ii}\n"
            "  b2b_flat_indemnity: {family: indemnity, ref: [l441_10_ii_indemnity, d441_5]}\n",
            "  late_penalty: {family: interest, ref: &r l441_10_ii}\n"
            "  b2b_flat_indemnity: {family: indemnity, ref: [*r, d441_5]}\n",
            [
                ("yaml_anchor", "components.late_penalty.ref"),
                ("yaml_anchor", "components.b2b_flat_indemnity.ref[0]"),
            ],
        ),
        # a cycle (`&s [*s]`) is named, never followed
        (
            "    start: {anchor: item.due_date, ref: l441_10_ii}\n",
            "    start: {anchor: item.due_date, ref: l441_10_ii}\n    x: &s [*s]\n",
            [("yaml_anchor", "streams[0].x")],
        ),
        # a key given twice, through a merge key and explicitly: refused (never the explicit one)
        (
            "  late_penalty: {family: interest, ref: l441_10_ii}\n"
            "  b2b_flat_indemnity: {family: indemnity, ref: [l441_10_ii_indemnity, d441_5]}\n",
            "  late_penalty: &lp {family: interest, ref: l441_10_ii}\n"
            "  b2b_flat_indemnity: {<<: *lp, family: indemnity,"
            " ref: [l441_10_ii_indemnity, d441_5]}\n",
            [
                ("yaml_anchor", "components.late_penalty"),
                ("yaml_anchor", "components.b2b_flat_indemnity.<<"),
            ],
        ),
        (
            'label_fr: "Facture entre professionnels (fixture de test)"',
            'label_fr: !!python/name:os.system ""',
            [("yaml_tag", "label_fr")],
        ),
        (_CAP, _CAP + "x: !!binary aGk=\n", [("yaml_tag", "x")]),
        (_CAP, _CAP + "x: !!set {a}\n", [("yaml_tag", "x")]),
        (_CAP, _CAP + "x: !!omap [a: 1]\n", [("yaml_tag", "x")]),
        (_CAP, _CAP + "1: x\n", [("mapping_key", "1")]),
        (_CAP, _CAP + "&k x: 1\n", [("mapping_key", "x")]),
        (_CAP, _CAP + "~: x\n", [("mapping_key", "~")]),
        (_CAP, _CAP + "2019-01-01: x\n", [("mapping_key", "2019-01-01")]),
        (_CAP, _CAP + "x: 0000-01-01\n", [("non_iso_date", "x")]),
    ],
)
def test_crafted_yaml_is_named_never_a_crash(
    old: str, new: str, want: list[tuple[str, str]], tmp_path: Path
) -> None:
    """Rule 2 and design §7.6: every refusal is a named error with its file, path and reason — an
    anchor, alias or merge key (a value written once where it applies), a tag outside the YAML core
    schema, a key that is not a plain string, an impossible date — never a raw exception."""
    errors = _errors(_materialise({"base": "b2b", "replace": [[old, new]]}, tmp_path))
    assert [(e.code, e.path) for e in errors] == want, [str(e) for e in errors]
    reasons = {e.path: e.reason for e in errors}
    for e in errors:
        if e.code == "mapping_key" and e.path == "x":
            assert "an anchor (&k)" in e.reason
        elif e.code == "mapping_key" and e.path:
            assert "!!int" in e.reason or "!!null" in e.reason or "!!timestamp" in e.reason
    if "components.b2b_flat_indemnity.ref[0]" in reasons:
        assert reasons["components.late_penalty.ref"].startswith("an anchor (&r)")
        assert reasons["components.b2b_flat_indemnity.ref[0]"].startswith("an alias (*r)")


def test_a_reading_error_after_the_scan_is_named(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Belt and braces: should PyYAML refuse what the scan let through, the file is refused with a
    named error, never a traceback (`python -m collectoo_worker.rule_packs check` reports it)."""

    def refuse(_text: str) -> None:
        raise yaml.constructor.ConstructorError(None, None, "a constructor refused it")

    monkeypatch.setattr(yaml, "safe_load", refuse)
    errors = _errors(_materialise({"base": "b2b", "replace": []}, tmp_path))
    assert [(e.code, e.path) for e in errors] == [("yaml_syntax", "")]
    assert "a constructor refused it" in errors[0].reason


@pytest.mark.parametrize(
    ("old", "new", "want"),
    [
        # amounts are bigint minor units (the ledger); revisions integer
        # (private.rule_pack_version). Since review round 2 no pack amount but the €40 is a fixed
        # figure, so an amount above the bigint maximum is also not the €40
        (
            "fixed_minor: 4000",
            "fixed_minor: 9223372036854775808",
            [
                ("flat_indemnity_amount", "charges[0].amount.fixed_minor"),
                ("schema", "charges[0].amount.fixed_minor"),
            ],
        ),
        ("revision: 1\n", "revision: 2147483648\n", [("schema", "revision")]),
    ],
)
def test_integers_fit_the_database(
    old: str, new: str, want: list[tuple[str, str]], tmp_path: Path
) -> None:
    errors = _errors(_materialise({"base": "b2b", "replace": [[old, new]]}, tmp_path))
    assert sorted((e.code, e.path) for e in errors) == want, [str(e) for e in errors]


def test_the_schema_takes_the_largest_minor_amount(tmp_path: Path) -> None:
    """The bigint maximum passes the schema (only the €40's own figure refuses it)."""
    new = "fixed_minor: 9223372036854775807"
    errors = _errors(
        _materialise({"base": "b2b", "replace": [["fixed_minor: 4000", new]]}, tmp_path)
    )
    assert [(e.code, e.path) for e in errors] == [
        ("flat_indemnity_amount", "charges[0].amount.fixed_minor")
    ]


# -- review round 2: once as the text states it; the clause's sum; the interrupting causes -------

_B2C_LIMIT = "    interrupted_by: [acknowledgement, court_claim_filed]\n"
_FORCLUSION = "restart_after: [rescheduling, surendettement_measures]"
_FLAT_BIS = (
    "  - {id: flat_indemnity_bis, component: b2b_flat_indemnity, amount: {fixed_minor: 4000,"
    " currency: EUR}, per: claim_item, items: [invoice], when: item_paid_or_open_after_due_date,"
    " at: {anchor: item.due_date, offset_days: 1}, unless: [{event: collective_proceeding_opened,"
    " on_or_before: item.due_date, ref: l441_10_ii_bar}, {seller_included: b2b_flat_indemnity}],"
    " hold_while: [{hold: dispute}], bears_interest: false, ref: [l441_10_ii_indemnity, d441_5,"
    " cjue_c_370_21]}\n"
)
_D312_16_BIS = (
    '  - {id: d312_16_bis, component: statutory_indemnity, percent_of: {percent: "8", base:'
    " capital_after_last_due_instalment, at_date: acceleration}, at: {event: acceleration},"
    " requires_term: contract_terms.statutory_indemnity_clause, requires_claim_policy: true,"
    " requires_event: [formal_notice], unless: [acceleration_before_servicing_start],"
    " bears_interest: false, ref: d312_16}\n"
)
_PENALTIES_BIS = (
    "  - {id: penalties_bis, component: late_penalty, items: [invoice], base: [principal], start:"
    " {anchor: item.due_date, ref: l441_10_ii}, stop: [{event: collective_proceeding_opened, ref:"
    ' l622_28}], rate: {index: ecb_mro, fixing: semester_start, plus_pp: "10"}, ref: l441_10_ii}\n'
)
_PRO_PERCENT = (
    "    percent_of: {term: contract_terms.contractual_indemnity.percent,"
    " base: [principal, contractual_interest], at_date: acceleration}\n"
)
_PRO_TERM = "    requires_term: contract_terms.contractual_indemnity\n"


@pytest.mark.parametrize(
    ("base", "replace", "want"),
    [
        # (a) a second €40 for the same late invoice (€80)
        (
            "b2b",
            [
                [
                    "    open_questions: [OQ-2, OQ-6, OQ-56]\n",
                    "    open_questions: [OQ-2, OQ-6, OQ-56]\n" + _FLAT_BIS,
                ]
            ],
            ["indemnity_multiplicity"],
        ),
        # (b) a second D312-16 charge (16 %)
        (
            "consumer",
            [
                [
                    "    open_questions: [OQ-5, OQ-61]\n",
                    "    open_questions: [OQ-5, OQ-61]\n" + _D312_16_BIS,
                ]
            ],
            ["indemnity_multiplicity"],
        ),
        # (c) D312-16 on every late instalment
        (
            "consumer",
            [
                [
                    "    at: {event: acceleration}\n",
                    "    per: claim_item\n    items: [instalment]\n"
                    "    at: {anchor: item.due_date, offset_days: 1}\n",
                ]
            ],
            ["indemnity_frequency", "indemnity_frequency"],
        ),
        # (d) the capital at a rescheduling
        (
            "consumer",
            [["at_date: acceleration}", "at_date: rescheduling}"]],
            ["statutory_indemnity_amount"],
        ),
        # (e) a second penalties stream on the same base
        (
            "b2b",
            [
                [
                    "    open_questions: [OQ-54, OQ-55]\n",
                    "    open_questions: [OQ-54, OQ-55]\n" + _PENALTIES_BIS,
                ]
            ],
            ["stream_multiplicity"],
        ),
        # a pack-fixed contractual indemnity, without the clause, with it, or as a pack percentage
        (
            "pro",
            [[_PRO_PERCENT, "    amount: {fixed_minor: 50000, currency: EUR}\n"], [_PRO_TERM, ""]],
            ["contractual_indemnity_amount", "contractual_indemnity_clause"],
        ),
        (
            "pro",
            [[_PRO_PERCENT, "    amount: {fixed_minor: 50000, currency: EUR}\n"]],
            ["contractual_indemnity_amount"],
        ),
        (
            "pro",
            [["{term: contract_terms.contractual_indemnity.percent,", '{percent: "10",']],
            ["contractual_indemnity_amount"],
        ),
        # a prescription restarted after a mise en demeure, or after an opening and a judgment
        (
            "b2c",
            [[_B2C_LIMIT, _B2C_LIMIT + "    restart_after: [formal_notice]\n"]],
            ["prescription_restart"],
        ),
        (
            "b2c",
            [
                [
                    _B2C_LIMIT,
                    _B2C_LIMIT + "    restart_after: [collective_proceeding_opened, judgment]\n",
                ]
            ],
            ["prescription_restart", "prescription_restart"],
        ),
    ],
    ids=[
        "flat_indemnity_twice",
        "statutory_indemnity_twice",
        "statutory_indemnity_per_instalment",
        "statutory_indemnity_at_a_rescheduling",
        "penalties_twice",
        "contractual_indemnity_fixed_without_clause",
        "contractual_indemnity_fixed_with_clause",
        "contractual_indemnity_pack_percent",
        "prescription_after_a_notice",
        "prescription_after_an_opening_and_a_judgment",
    ],
)
def test_the_round_2_reproductions_are_refused(
    base: str, replace: list[list[str]], want: list[str], tmp_path: Path
) -> None:
    """The verifier's reproductions on 238e5f2 (all loaded then): each is now refused, with every
    reason (ADR-0015 « Review round 2 »)."""
    errors = _errors(_materialise({"base": base, "replace": replace}, tmp_path))
    assert sorted(e.code for e in errors) == want, [str(e) for e in errors]


def test_each_indemnity_once_as_its_text_states_it(tmp_path: Path) -> None:
    """What the round-2 rules still allow: the €40 on each late instalment of an invoice schedule
    too (C-370/21 pt 25 « … pour chaque tranche de paiement non réglée à l'échéance. »; OQ-56), and
    D312-16 once per account at the acceleration."""
    b2b = {
        "base": "b2b",
        "replace": [
            ["    items: [invoice]\n    when:", "    items: [invoice, instalment]\n    when:"]
        ],
    }
    pack = _load(_materialise(b2b, tmp_path / "b2b"))
    assert pack.content["charges"][0]["items"] == ["invoice", "instalment"]
    consumer = {
        "base": "consumer",
        "replace": [
            ["    at: {event: acceleration}\n", "    at: {event: acceleration}\n    per: account\n"]
        ],
    }
    pack = _load(_materialise(consumer, tmp_path / "consumer"))
    assert pack.content["charges"][0]["per"] == "account"


# -- review round 3: the contract's indemnity once, at the acceleration, on its base

_PRO_AT = "    at: {event: acceleration}\n"
_PRO_BASE = "base: [principal, contractual_interest]"
_PER_LATE_ITEM = (
    "    per: claim_item\n    when: item_paid_or_open_after_due_date\n"
    "    at: {anchor: item.due_date, offset_days: 1}\n"
)


@pytest.mark.parametrize(
    ("replace", "want"),
    [
        ([[_PRO_AT, _PER_LATE_ITEM]], ["indemnity_frequency"] * 3),
        (
            [[_PRO_AT, _PER_LATE_ITEM], [_PRO_BASE, _PRO_BASE[:-1] + ", contractual_indemnity]"]],
            ["contractual_indemnity_amount"] + ["indemnity_frequency"] * 3,
        ),
        (
            [[_PRO_BASE, "base: [principal, accrued_interest, other_balances, balancing_line]"]],
            ["contractual_indemnity_amount"] * 2,
        ),
        ([[_PRO_BASE, "base: [principal, procedure_cost]"]], ["contractual_indemnity_amount"]),
        (
            [[_PRO_BASE, "base: [principal, statutory_indemnity, b2b_flat_indemnity]"]],
            ["contractual_indemnity_amount"] * 2,
        ),
        ([["at_date: acceleration}", "at_date: judgment}"]], ["contractual_indemnity_amount"]),
        ([[_PRO_AT, "    at: {event: judgment}\n"]], ["indemnity_frequency"]),
    ],
    ids=[
        "per_late_item",
        "per_late_item_on_itself",
        "the_seller_s_openings",
        "a_cost",
        "other_regimes_indemnities",
        "the_capital_at_a_judgment",
        "at_a_judgment",
    ],
)
def test_the_round_3_reproductions_are_refused(
    replace: list[list[str]], want: list[str], tmp_path: Path
) -> None:
    """The verifier's reproductions on 40be9fc (all loaded then): each is now refused, with every
    reason (ADR-0015 « Review round 3 »)."""
    errors = _errors(_materialise({"base": "pro", "replace": replace}, tmp_path))
    assert sorted(e.code for e in errors) == want, [str(e) for e in errors]


def test_the_contractual_indemnity_s_base_is_principal_and_echu_interest(tmp_path: Path) -> None:
    """What round 3 still allows: a base of principal and any échu interest, the seller's declared
    interest (`accrued_interest`, « Intérêts échus déclarés par le cédant ») and capitalised
    interest included (design §3.3 #1), and the indemnity once per account at the acceleration."""
    case = {
        "base": "pro",
        "replace": [
            [
                _PRO_BASE,
                "base: [principal, accrued_interest, contractual_interest, late_interest,"
                " legal_interest, capitalised_interest]",
            ],
            [_PRO_AT, _PRO_AT + "    per: account\n"],
        ],
    }
    charge = _load(_materialise(case, tmp_path)).content["charges"][0]
    assert charge["percent_of"]["base"][1] == "accrued_interest"
    assert charge["per"] == "account"


def test_a_limitation_runs_anew_only_after_its_quoted_causes(tmp_path: Path) -> None:
    """A prescription after an acknowledgement (C. civ. 2240) or a court claim (2241); a forclusion
    after a rescheduling or measures (R312-35) or a court claim (2241 « … ainsi que le délai de
    forclusion. »), never after an acknowledgement (2220; r11 fixtures)."""
    b2c = {
        "base": "b2c",
        "replace": [
            [_B2C_LIMIT, _B2C_LIMIT + "    restart_after: [acknowledgement, court_claim_filed]\n"]
        ],
    }
    pack = _load(_materialise(b2c, tmp_path / "b2c"))
    assert pack.content["limitation"][0]["restart_after"] == [
        "acknowledgement",
        "court_claim_filed",
    ]
    # M3b-4 (plan docs/design/m3b-4-plan.md §3): a court claim interrupts a forclusion (C. civ.
    # 2241, `interrupted_by`), it never restarts one: R312-35's two restarts only (fixture
    # r11_consumer_forclusion_court_claim_restart); the consumer line as committed loads
    consumer = _load(VALID / BASES["consumer"])
    assert consumer.content["limitation"][0]["restart_after"] == [
        "rescheduling",
        "surendettement_measures",
    ]
    refused = {
        "base": "consumer",
        "replace": [[_FORCLUSION, _FORCLUSION.replace("]", ", court_claim_filed]")]],
    }
    assert [e.code for e in _errors(_materialise(refused, tmp_path / "consumer"))] == [
        "forclusion_restart"
    ]


# -- rule 9 and the vocabulary's allowances ------------------------------------------------------


def test_l313_3_steps_are_allowed_on_a_legal_rate_stream(tmp_path: Path) -> None:
    case = {
        "base": "b2c",
        "replace": [
            [
                "    ref: c_civ_1231_6\n    open_questions",
                "    steps: [{kind: l313_3, ref: l313_3}]\n"
                "    ref: c_civ_1231_6\n    open_questions",
            ]
        ],
    }
    pack = _load(_materialise(case, tmp_path))
    assert pack.content["streams"][0]["steps"] == [{"kind": "l313_3", "ref": "l313_3"}]


def test_a_360_day_basis_is_refused_for_consumers_only(tmp_path: Path) -> None:
    """Rule 12 binds consumer regimes (Cass. 1re civ. 19 juin 2013 « consenti à un consommateur ou
    un non-professionnel »): a professional loan may keep its contract's basis."""
    old = (
        "conventions: {first_day_offset: 1, period: half_open, year: calendar,"
        " rounding: half_up_per_line}"
    )
    case = {"base": "pro", "replace": [[old, old.replace("calendar", "ACT/360")]]}
    pack = _load(_materialise(case, tmp_path))
    assert pack.content["conventions"]["year"] == "ACT/360"


def test_capitalised_interest_may_bear_interest_and_charge_bases_may_hold_interest() -> None:
    """Rule 4's two allowances: a stream base may hold `capitalised_interest`; a charge base may
    hold échu interest (example 2's indemnity)."""
    pro = _load(VALID / BASES["pro"]).content
    assert pro["streams"][1]["base"] == ["principal", "capitalised_interest"]
    assert pro["charges"][0]["percent_of"]["base"] == ["principal", "contractual_interest"]


def test_the_regime_whitelist_is_design_5_3() -> None:
    """design §5.3: what the engine may post per regime (INT-05 for consumer credit); the cost
    components need a title; every regime but consumer credit may post an enforcement cost
    (L312-38 allows consumer credit its taxable costs only: §7.5, M3a-3 review round 1). Regimes
    whose texts M3 has not read get nothing else."""
    w = packs.REGIME_WHITELIST
    consumer = {"contractual_interest", "late_interest", "statutory_indemnity", "procedure_cost"}
    assert w["consumer_credit_pre_ccd2"] == w["consumer_credit_ccd2"] == consumer
    assert w["commercial_b2b"] == {"late_penalty", "b2b_flat_indemnity", "enforcement_cost"}
    assert w["consumer_b2c"] == {"legal_interest", "enforcement_cost"}
    assert w["professional_credit"] == {
        "contractual_interest",
        "late_interest",
        "legal_interest",
        "capitalised_interest",
        "contractual_indemnity",
        "enforcement_cost",
    }
    assert w["consumer_mortgage"] == w["civil"] == w["judgment"] == {"enforcement_cost"}
    assert set(w) == set(packs.LEGAL_REGIMES)
    assert "recovery_fee" not in packs.COMPONENTS
    assert {c for c, f in packs.COMPONENTS.items() if f == "cost"} == {
        "procedure_cost",
        "enforcement_cost",
    }


# -- the schema, the open questions ---------------------------------------------------------------


def test_the_schema_is_a_draft_2020_12_schema() -> None:
    schema = rule_packs.schema()
    jsonschema.Draft202012Validator.check_schema(schema)
    assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    assert schema["properties"]["schema"] == {"const": "rule-pack/1"}


def test_the_open_question_ids_come_from_compliance_section_9() -> None:
    ids = rule_packs.open_questions()
    # OQ-100 and OQ-101: M3a-3 review round 1
    assert {"OQ-1", "OQ-54", "OQ-63", "OQ-99", "OQ-101"} <= ids
    assert "OQ-999" not in ids
    assert all(re.fullmatch(r"OQ-[1-9][0-9]*", i) for i in ids)


# -- the hashes -----------------------------------------------------------------------------------


def _variant(tmp_path: Path, name: str, replace: list[list[str]]) -> packs.Pack:
    return _load(_materialise({"base": "b2b", "replace": replace}, tmp_path / name))


def test_compute_sha256_ignores_labels_references_and_the_revision(tmp_path: Path) -> None:
    """design §7.7.4: only a change of what the engine computes from triggers a recompute."""
    base = _load(VALID / BASES["b2b"])
    relabelled = _variant(
        tmp_path,
        "a",
        [
            [
                'label_fr: "Facture entre professionnels (fixture de test)"',
                'label_fr: "Autre libellé"',
            ],
            ["open_questions: [OQ-54, OQ-55]", "open_questions: [OQ-54]"],
            ['    title: "C. com. art. D441-5"', '    title: "Code de commerce, art. D441-5"'],
            [
                "  unclassified: last\n  ref: [c_civ_1343_1]",
                "  unclassified: last\n  ref: c_civ_1343_1",
            ],
            ["# TEST FIXTURE", "# A comment changed. TEST FIXTURE"],
        ],
    )
    assert relabelled.compute_sha256 == base.compute_sha256
    assert relabelled.document_sha256 != base.document_sha256
    revised = _load(
        _materialise(
            {
                "base": "b2b",
                "file": "b2b_invoice.commercial_b2b/2019-04-26.r2.yaml",
                "replace": [["revision: 1\n", "revision: 2\n"]],
            },
            tmp_path / "b",
        )
    )
    assert revised.compute_sha256 == base.compute_sha256


@pytest.mark.parametrize(
    "replace",
    [
        # M3b-1: the €40's day, the B2B first day, the dispute hold and L441-10 II's rates are now
        # fixed by their texts (statutory_constant, flat_indemnity_dispute_hold: their failing
        # fixtures); what the engine computes from still moves the hash: the penalties and the €40
        # on instalments too, another year, another hold
        [["    items: [invoice]\n    base:", "    items: [invoice, instalment]\n    base:"]],
        [["    items: [invoice]\n    when:", "    items: [invoice, instalment]\n    when:"]],
        [["year: calendar", "year: ACT/365F"]],
        [["applies_by: accrual_day", "applies_by: invoice_issue_date"]],
        [
            [
                "hold_while: [{hold: dispute}]",
                "hold_while: [{hold: dispute}, {hold: collective_proceeding}]",
            ]
        ],
    ],
)
def test_compute_sha256_follows_what_the_engine_computes(
    replace: list[list[str]], tmp_path: Path
) -> None:
    assert (
        _variant(tmp_path, "c", replace).compute_sha256
        != _load(VALID / BASES["b2b"]).compute_sha256
    )


def test_canonical_turns_every_date_into_its_iso_string() -> None:
    assert packs.canonical({"a": [date(2019, 4, 26), {"b": date(2027, 1, 1)}], 1: "x"}) == {
        "a": ["2019-04-26", {"b": "2027-01-01"}],
        "1": "x",
    }


def test_the_content_is_the_canonical_parse() -> None:
    pack = _load(VALID / BASES["b2b"])
    assert pack.content["effective_from"] == "2019-04-26"
    assert pack.content["legal_references"]["d441_5"]["read_on"] == "2026-11-09"
    assert pack.content["charges"][0]["amount"] == {"fixed_minor": 4000, "currency": "EUR"}
    assert pack.effective_from == date(2019, 4, 26)
    assert packs.canonical_json(pack.content) == packs.canonical_json(
        packs.canonical(yaml.safe_load(_base_text("b2b")))
    )


# -- rule 13 on directories: names and revision chains -----------------------------------------


def _write(root: Path, rel: str, base: str, replace: list[list[str]] | None = None) -> Path:
    return _materialise({"base": base, "file": rel, "replace": replace or []}, root)


def test_a_file_name_must_name_its_version(tmp_path: Path) -> None:
    _write(tmp_path, "b2b_invoice.commercial_b2b/2019-04-27.r1.yaml", "b2b")
    _write(tmp_path, "b2c_invoice.consumer_b2c/2016-10-01.yaml", "b2c")
    _write(tmp_path, "professional_loan.consumer_b2c/2016-10-01.r1.yaml", "pro")
    with pytest.raises(RulePackInvalid) as exc:
        rule_packs.load_dir(tmp_path)
    got = sorted((e.code, e.file) for e in exc.value.errors)
    assert got == [
        ("file_name", "b2b_invoice.commercial_b2b/2019-04-27.r1.yaml"),
        ("file_name", "b2c_invoice.consumer_b2c/2016-10-01.yaml"),
        ("file_name", "professional_loan.consumer_b2c/2016-10-01.r1.yaml"),
    ]


def test_a_version_outside_a_pack_directory_is_refused_not_ignored(tmp_path: Path) -> None:
    """ADR-0005's first path (`<claim_type>/`) or a missing regime: a version there would reach no
    migration, so it is refused."""
    _write(tmp_path, "b2b_invoice/2019-04-26.r1.yaml", "b2b")
    (tmp_path / "vat").mkdir()
    (tmp_path / "vat" / "fr.yaml").write_text("pack: vat/fr\n", encoding="utf-8")
    with pytest.raises(RulePackInvalid) as exc:
        rule_packs.load_dir(tmp_path)
    assert [(e.code, e.file) for e in exc.value.errors] == [
        ("file_name", "b2b_invoice/2019-04-26.r1.yaml")
    ]


def test_revisions_follow_each_other(tmp_path: Path) -> None:
    _write(tmp_path, BASES["b2b"], "b2b")
    _write(
        tmp_path,
        "b2b_invoice.commercial_b2b/2019-04-26.r3.yaml",
        "b2b",
        [["revision: 1\n", "revision: 3\n"]],
    )
    _write(
        tmp_path,
        "b2c_invoice.consumer_b2c/2016-10-01.r2.yaml",
        "b2c",
        [["revision: 1\n", "revision: 2\n"]],
    )
    with pytest.raises(RulePackInvalid) as exc:
        rule_packs.load_dir(tmp_path)
    got = sorted((e.code, e.file, e.reason) for e in exc.value.errors)
    assert [(c, f) for c, f, _ in got] == [
        ("revision_order", "b2b_invoice.commercial_b2b/2019-04-26.r3.yaml"),
        ("revision_order", "b2c_invoice.consumer_b2c/2016-10-01.r2.yaml"),
    ]
    assert "r2" in got[0][2] and "r1" in got[1][2]


def test_a_directory_loads_every_version_in_order(tmp_path: Path) -> None:
    _write(tmp_path, BASES["b2b"], "b2b")
    _write(
        tmp_path,
        "b2b_invoice.commercial_b2b/2019-04-26.r2.yaml",
        "b2b",
        [["revision: 1\n", "revision: 2\n"]],
    )
    _write(tmp_path, BASES["consumer"], "consumer")
    (tmp_path / "vat").mkdir()
    (tmp_path / "vat" / "fr.yaml").write_text(
        "pack: vat/fr\nrate: 0.2\n", encoding="utf-8"
    )  # not a claim pack
    got = [
        (p.code, p.effective_from.isoformat(), p.revision) for p in rule_packs.load_dir(tmp_path)
    ]
    assert got == [
        ("b2b_invoice.commercial_b2b", "2019-04-26", 1),
        ("b2b_invoice.commercial_b2b", "2019-04-26", 2),
        ("consumer_instalment_loan.consumer_credit_pre_ccd2", "2016-10-10", 1),
    ]


def test_the_version_id_is_the_uuid5_of_its_key() -> None:
    pack = _load(VALID / BASES["b2b"])
    assert str(pack.version_id) == str(
        packs.version_id("b2b_invoice.commercial_b2b", date(2019, 4, 26), 1)
    )
    assert packs.version_id("b2b_invoice.commercial_b2b", date(2019, 4, 26), 2) != pack.version_id


# -- M3b-1 review round 2: a B2B pack's two prescriptions, each with its text ----------------------

_L110_4 = (
    "  l110_4:\n"
    '    title: "C. com. art. L110-4 I"\n'
    "    url: https://librejustice.fr/norm/fr/code-de-commerce/l110-4\n"
    '    versions_read: ["2013-06-17/"]\n'
    "    read_on: 2026-12-01\n"
    "    quote: \"Les obligations nées à l'occasion de leur commerce entre commerçants ou"
    " entre commerçants et non-commerçants se prescrivent par cinq ans si elles ne sont pas"
    ' soumises à des prescriptions spéciales plus courtes."\n'
)
_L34_2 = (
    "  cpce_l34_2:\n"
    '    title: "C. postes et comm. électr. art. L34-2 al. 2"\n'
    "    url: https://librejustice.fr/norm/fr/"
    "code-des-postes-et-des-communications-electroniques/l34-2\n"
    '    versions_read: ["2004-07-10/"]\n'
    "    read_on: 2026-12-01\n"
    "    quote: \"La prescription est acquise, au profit de l'usager, pour les sommes dues en"
    " paiement des prestations de communications électroniques d'un opérateur appartenant aux"
    " catégories visées au précédent alinéa lorsque celui-ci ne les a pas réclamées dans un"
    " délai d'un an courant à compter de la date de leur exigibilité.\"\n"
)
_B2B_TWO_PRESCRIPTIONS = (
    "limitation:\n"
    "  - {kind: prescription, period: P5Y, from: item.due_date,"
    " interrupted_by: [acknowledgement, court_claim_filed], ref: [l110_4, c_civ_1343_1]}\n"
    "  - {kind: prescription, period: P1Y, from: [item.due_date],"
    " interrupted_by: [court_claim_filed], ref: [cpce_l34_2, c_civ_1343_1]}"
)


def test_a_b2b_pack_with_both_prescriptions_each_citing_its_text_loads(tmp_path: Path) -> None:
    """M3b-1 review round 2: C. com. L110-4 I's five years « … si elles ne sont pas soumises à
    des prescriptions spéciales plus courtes. », and C. postes et comm. électr. L34-2 al. 2's one
    year from the due date for the sums due for an operator's electronic communications services,
    its professional customers' too (Cass. com. 4 déc. 2024, 23-18.743): a B2B pack states both,
    each citing its text (the passing case of the failing fixtures `r07_b2b_one_year_is_l34_2s`,
    `r07_b2b_l34_2_from_the_due_date`, `r07_b2b_five_years_is_l110_4s`)."""
    case = {
        "base": "b2b",
        "replace": [
            ["legal_references:\n", "legal_references:\n" + _L110_4 + _L34_2],
            ["limitation: []", _B2B_TWO_PRESCRIPTIONS],
        ],
    }
    pack = _load(_materialise(case, tmp_path))
    assert [(x["period"], x["ref"][0]) for x in pack.content["limitation"]] == [
        ("P5Y", "l110_4"),
        ("P1Y", "cpce_l34_2"),
    ]


# -- M3b-1 review round 2: what names a limitation line (`basis`, `scope_fr`; carried from M3b-2) --

_CONSUMER_FORCLUSION_REF = "    ref: [r312_35, c_civ_2220, c_civ_2241]\n"
_B2C_PRESCRIPTION_REF = "    ref: [l218_2, c_civ_2240, c_civ_2241]\n"


def test_a_forclusion_line_named_by_its_text_and_scoped_by_its_words_loads(tmp_path: Path) -> None:
    """`basis` and `scope_fr` are a limitation line's, a forclusion's too (the passing case of the
    `r11_forclusion_*` and `r11_limitation_scope_*` fixtures on R312-35's line): its quote states
    the two years (« … dans les deux ans … ») and « des sommes dues à la suite de la résiliation du
    contrat » is a whole-word span of it, opening with « des »."""
    scope = "des sommes dues à la suite de la résiliation du contrat"
    named = f"{_CONSUMER_FORCLUSION_REF}    basis: [r312_35]\n    scope_fr: {scope}\n"
    case = {"base": "consumer", "replace": [[_CONSUMER_FORCLUSION_REF, named]]}
    pack = _load(_materialise(case, tmp_path))
    [line] = pack.content["limitation"]
    assert (line["kind"], line["basis"], line["scope_fr"]) == ("forclusion", ["r312_35"], scope)
    # they name the line, the engine computes nothing from them: like `ref` and the labels, they
    # never move compute_sha256 (design §7.7.4), only the document's
    base = _load(VALID / BASES["consumer"])
    assert pack.compute_sha256 == base.compute_sha256
    assert pack.document_sha256 != base.document_sha256


@pytest.mark.parametrize(
    ("named", "expected", "other"),
    [
        # the verifier's low (c): `ref: []` beside a basis raised IndexError (the checker runs
        # before the JSON Schema, which refuses an empty `ref`)
        (
            "    ref: []\n    basis: [l218_2]\n",
            [
                ("limitation_basis", "limitation[0].basis"),
                ("limitation_basis", "limitation[0].basis[0]"),
            ],
            "schema",
        ),
        (
            "    ref: []\n    basis: [l218_2]\n    scope_fr: des sommes dues en paiement\n",
            [
                ("limitation_basis", "limitation[0].basis"),
                ("limitation_basis", "limitation[0].basis[0]"),
                ("limitation_scope", "limitation[0].scope_fr"),
            ],
            "schema",
        ),
        # no `ref` at all
        (
            "    basis: [l218_2]\n",
            [
                ("limitation_basis", "limitation[0].basis"),
                ("limitation_basis", "limitation[0].basis[0]"),
            ],
            "reference_missing",
        ),
        # a basis entry that is no key (a list: never looked up as one)
        (
            "    ref: [l218_2, c_civ_2240, c_civ_2241]\n    basis: [[l218_2]]\n",
            [
                ("limitation_basis", "limitation[0].basis"),
                ("limitation_basis", "limitation[0].basis[0]"),
            ],
            "schema",
        ),
    ],
    ids=["empty-ref", "empty-ref-with-a-scope", "no-ref", "basis-entry-not-a-key"],
)
def test_a_basis_without_its_references_is_refused_by_name_never_a_crash(
    named: str, expected: list[tuple[str, str]], other: str, tmp_path: Path
) -> None:
    case = {"base": "b2c", "replace": [[_B2C_PRESCRIPTION_REF, named]]}
    errors = _errors(_materialise(case, tmp_path))
    assert [(e.code, e.path) for e in errors if e.code.startswith("limitation_")] == expected
    assert other in {e.code for e in errors}, [str(e) for e in errors]


@pytest.mark.parametrize(
    ("period", "text", "stated"),
    [
        ("P1Y", "… dans un délai d'un an courant à compter …", True),  # after an elision
        ("P1Y", "Un an après la livraison", True),
        ("P1Y", "dans le délai de 1 an", True),
        ("P1Y", "aucun an", False),  # inside a word
        ("P1Y", "un mois", False),
        ("P2Y", "… se prescrit par deux ans.", True),
        ("P2Y", "par vingt-deux ans", False),  # a compound number
        ("P5Y", "se prescrivent par cinq ans à compter", True),
        ("P5Y", "par 5 ans", True),
        ("P5Y", "par 15 ans", False),
        ("P5Y", "par trente-cinq ans", False),
        ("P5Y", "La reconnaissance … interrompt le délai de prescription.", False),
        ("P5Y", "se prescrivent par deux ans", False),
        ("P10Y", "par dix ans", True),
        ("P15Y", "par quinze ans", False),  # no words known for it: in digits only
        ("P15Y", "par 15 ans", True),
        ("5 ans", "par 5 ans", False),  # not a period of the schema
    ],
)
def test_a_text_states_a_period_in_its_words_or_its_digits(
    period: str, text: str, stated: bool
) -> None:
    """The verifier's low (a): a text of a line's basis states the line's period in its quote, at
    word boundaries (packs.states_period)."""
    assert packs.states_period(period, text) is stated


_L34_2_QUOTE = (
    "La prescription est acquise, au profit de l'usager, pour les sommes dues en paiement des"
    " prestations de communications électroniques d'un opérateur appartenant aux catégories"
    " visées au précédent alinéa lorsque celui-ci ne les a pas réclamées dans un délai d'un an"
    " courant à compter de la date de leur exigibilité."
)


@pytest.mark.parametrize(
    ("span", "whole"),
    [
        ("des prestations de communications électroniques d'un opérateur", True),
        ("un opérateur appartenant", True),  # a word starts after an elision
        ("La prescription est", True),
        ("es prestations de communications", False),  # starts inside « des »
        ("des prestations de c", False),  # ends inside « communications »
        ("de l'usager,", False),  # ends on a comma
        ("des prestations de communications électroniques d'un fournisseur", False),
        ("Des prestations de communications", False),
        ("des  prestations de communications", False),
    ],
)
def test_a_scope_is_a_whole_word_span_of_a_quote(span: str, whole: bool) -> None:
    """The verifier's low (b): a scope is the quote's words, whole (packs.whole_word_span)."""
    assert packs.whole_word_span(span, _L34_2_QUOTE) is whole
    assert packs.whole_word_span("… se prescrit par", "… se prescrit par deux ans") is False


#: « CPCE » abbreviates the Code des procédures civiles d'exécution in this repository (L111-8,
#: CPCE-09); the Code des postes et des communications électroniques is « C. postes et comm.
#: électr. » (M3b-1 review round 2, PR #59's verifier). Its articles have one or two digits before
#: the hyphen (L33-1, L34-2), the Code des procédures civiles d'exécution's three (L111-8); a line
#: break, a comment, a quote mark or punctuation between « CPCE » and the article does not hide it,
#: nor does the suffix form (the article, then the abbreviation) or a dotted article (« L. 34-2 »).
_POSTES_AS_CPCE = re.compile(
    r"CPCE[\s#>\"'*(),:]*(?:art(?:icle)?\.?\s*)?[LRD]\.?\s*\d{1,2}-"
    r"|\b[LRD]\.?\s*\d{1,2}-\d+(?:\s*al\.\s*\d+)?[\s#>\"'*(),:]*CPCE\b"
)


def test_the_code_des_postes_is_never_abbreviated_cpce() -> None:
    scanned = [
        *(REPO / "worker" / "src").rglob("*.py"),
        *(REPO / "worker" / "rule_packs").rglob("*.yaml"),
        *(REPO / "worker" / "tests").rglob("*.py"),
        *(REPO / "worker" / "tests").rglob("*.yaml"),
        *(REPO / "supabase" / "migrations").glob("*.sql"),
        *(REPO / "supabase" / "tests").glob("*.sql"),
        *(REPO / "apps" / "web" / "src").rglob("*.ts"),
        *(REPO / "apps" / "web" / "src").rglob("*.tsx"),
        *(REPO / "apps" / "web" / "e2e").rglob("*.ts"),
        *(p for p in (REPO / "docs").rglob("*.md") if p.name != "PROGRESS.md"),
    ]
    assert len(scanned) > 100
    found = [
        f"{p.relative_to(REPO)}: {m.group(0)!r}"
        for p in scanned
        for m in _POSTES_AS_CPCE.finditer(p.read_text(encoding="utf-8"))
    ]
    assert found == []


def test_a_consumer_forclusion_anchor_listed_twice_is_refused_by_both_rules(tmp_path: Path) -> None:
    """M3b-4 review round 1 (UI-14): an anchor listed twice is refused by the schema (`uniqueItems`)
    and by the forclusion's own rule (R312-35's two anchors, exactly two): the rule's count is no
    dead code a mutant could drop unseen."""
    case = {
        "base": "consumer",
        "replace": [
            [
                "from: [first_unregularised_incident_computed, non_payment_after_termination]",
                "from: [first_unregularised_incident_computed,"
                " first_unregularised_incident_computed, non_payment_after_termination]",
            ]
        ],
    }
    errors = _errors(_materialise(case, tmp_path))
    assert sorted((e.code, e.path) for e in errors) == [
        ("forclusion_anchors", "limitation[0].from"),
        ("schema", "limitation[0].from"),
    ], [str(e) for e in errors]
