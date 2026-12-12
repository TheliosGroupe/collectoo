"""M3b-2 (brief B6; plan docs/design/m3b-2-plan.md §6): the wiring between `engine.summary`'s row
and the file page's card (apps/web/src/lib/calc/card.ts) — a test a mutant cannot pass on one side
alone.

* Every reason and note code the loader, the replay and the summary can write has its French case
  in `card.ts` (`reasonText` or `noteText`): a code added here without its words, or a case
  removed there, fails.
* The rows the summary writes for a set of golden cases are committed as the card's fixture
  (`apps/web/src/lib/calc/summary-rows.fixture.json`), which `card.test.ts` renders: a key renamed
  or a note dropped here changes the fixture (this test fails until it is regenerated, and then
  the vitest fails if the card does not read it); a key the card reads wrong fails the vitest.
  Regenerate with `COLLECTOO_WRITE_CARD_FIXTURE=1 uv run pytest tests/test_card_wiring.py`.
* Review round 2 (new:notice-effect-claim-policy-versions): the days on which the engine counts a
  consumer's legal interest from a notice, for a set of golden cases (claim-policy versions, a
  waiver, the servicing start, the seller's billing), are committed with the inputs the fact form
  reads (`apps/web/src/lib/calc/notice-effect.fixture.json`); `card.test.ts` requires the form's
  `claimRuns` to give the same days and words each case. Regenerated the same way.
* Review round 11 (new:before-start-line-states-components-the-pack-never-computes): the components
  each committed pack computes — those its streams and charges post, and capitalised interest when
  it capitalises — read from the pack's content as the replay reads it, are committed for the card
  (`apps/web/src/lib/calc/pack-components.fixture.json`; public.account_calc_card gives the same
  list, `pack.components`); the golden cases on each committed pack post exactly them. Regenerated
  the same way.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from collectoo_worker import engine_db, golden, rule_packs
from collectoo_worker.engine import rules
from collectoo_worker.engine.facts import term
from collectoo_worker.engine.packs import COMPONENTS
from collectoo_worker.jobs import engine as engine_job

REPO = Path(__file__).resolve().parents[2]
SRC = REPO / "worker" / "src" / "collectoo_worker"
CARD = REPO / "apps" / "web" / "src" / "lib" / "calc" / "card.ts"
FIXTURE = CARD.parent / "summary-rows.fixture.json"
NOTICE_FIXTURE = CARD.parent / "notice-effect.fixture.json"
PACK_COMPONENTS_FIXTURE = CARD.parent / "pack-components.fixture.json"
GOLDEN = Path(__file__).parent / "golden"

#: How a code is written where it is born: `Blocked("x")`, `Block("x")`, `RateBlock("x"`,
#: `_status("state", "x"`, `InputFault("state", "x"`, `_note("x"`, `Note("x"`, the summary's
#: `"reason": "x"` (review round 1, ENG-5: `RateBlock` was missed, and with it
#: `owner_category_missing` and `rate_precision`), and a note's code named by a constant,
#: `EARLIER_NOTE = "x"` (the M3b-1 follow-up's review round 5 moved the value-date notes into
#: `value_dates`, `Note(EARLIER_NOTE, …)` and `Note(BOOKED_NOTE, …)`; found on the rebase).
_BORN = re.compile(
    r"""(?:\b(?:Rate)?Block(?:ed)?\(\s*"(?P<a>[a-z_]+)"|_status\(\s*"[a-z_]+",\s*"(?P<b>[a-z_]+)"|"""
    r"""InputFault\(\s*"[a-z_]+",\s*"(?P<c>[a-z_]+)"|\b_?[Nn]ote\(\s*"(?P<d>[a-z_]+)"|"""
    r""""reason":\s*"(?P<e>[a-z_]+)"|^[A-Z][A-Z_]*_NOTE\s*(?::\s*\w+\s*)?=\s*"(?P<f>[a-z_]+)")""",
    re.MULTILINE,
)
#: Codes born from a variable or on another line than their call (each found by hand, kept here):
#: the provisional rate gap (replay `_rate`), a stream stop's note (replay `_stops`), the hors
#: calcul causes that are no event (rules.hors_calcul: `public_body`, `rate_type`; the events' are
#: read from the committed packs and UNIVERSAL_HORS_CALCUL).
_BY_HAND = {"rate_missing", "stopped", "public_body", "rate_type"}
#: Never on a row: a stream not yet started is no reason (replay `_stream` skips it).
_NOT_WRITTEN = {"not_started"}


def _hors_calcul_events() -> set[str]:
    """The events that make a file hors calcul: every committed pack's and the universal ones."""
    rules_ = [
        r
        for p in rule_packs.load_dir(rule_packs.RULE_PACKS)
        for r in p.content.get("hors_calcul_if", ())
    ]
    return {str(r["event"]) for r in (*rules_, *rules.UNIVERSAL_HORS_CALCUL) if "event" in r}


def _born() -> set[str]:
    codes: set[str] = _hors_calcul_events()
    for path in [*(SRC / "engine").glob("*.py"), SRC / "engine_db.py", SRC / "jobs" / "engine.py"]:
        for m in _BORN.finditer(path.read_text(encoding="utf-8")):
            codes.add(next(v for v in m.groupdict().values() if v))
    return (codes | _BY_HAND) - _NOT_WRITTEN


def _worded() -> set[str]:
    text = CARD.read_text(encoding="utf-8")
    body = text[text.index("export function reasonText") : text.index("// -- « Faits de calcul »")]
    return set(re.findall(r'case "([a-z_]+)":', body))


def test_the_card_knows_the_interest_components() -> None:
    """`card.ts` words a notice note on an interest component as legal interest not counted, on a
    charge as that charge not counted: its list is the engine's interest family."""
    text = CARD.read_text(encoding="utf-8")
    body = text[text.index("export const INTEREST_COMPONENTS") :]
    body = body[: body.index("] as const")]
    assert set(re.findall(r'"([a-z_]+)"', body)) == {
        c for c, family in COMPONENTS.items() if family == "interest"
    }


def test_every_code_the_summary_writes_is_worded_on_the_card() -> None:
    born = _born()
    assert {"notice_missing", "notice_without_receipt", "notice_before_due_date"} <= born
    assert {"payment_value_date", "legal_date_missing", "not_computable", "stopped"} <= born
    assert {"payment_booking_date"} <= born  # value_dates' constants (BOOKED_NOTE)
    assert {"owner_category_missing", "rate_precision", "input_missing"} <= born  # RateBlock
    missing = sorted(born - _worded())
    assert missing == [], f"no French words in card.ts for {missing}"


def _row(path: Path, *blocked: engine_db.Block) -> dict[str, Any]:
    case = golden.run_case(path)
    pack = golden.pack_for(case.case)
    loaded = engine_db.Loaded(
        account_id=case.case.facts.account_id,
        organization_id="org",
        pack_code=pack.code,
        facts=case.case.facts,
        packs=(pack,),
        blocked=blocked,
        ledger={"principal": 0, "interest": 0, "indemnity": 0, "other": 0, "total": 0},
    )
    row = engine_job.summary_row(
        loaded,
        None if blocked else case.result,
        as_of=case.case.as_of,
        stamp=1,
        states={str(pack.version_id): ("to_validate", pack.effective_from, pack.revision)},
    )
    keep = ("status", "computable", "interest_minor", "total_minor", "reasons", "notes")
    return {
        "case": path.stem,
        "items": [{"id": i.id, "ref": f"N° {i.id}"} for i in case.case.facts.items],
        **{k: row.get(k) for k in keep},
    }


#: The cases whose rows the card renders (`card.test.ts` « renders every row the summary writes »).
CASES = (
    "b2c_invoice/pack-no-notice",
    "b2c_invoice/pack-notice-without-receipt",
    "b2c_invoice/pack-notice-without-receipt-beside-an-early-one",
    "b2c_invoice/pack-tape-notice",
    "b2c_invoice/pack-notice-before-due-date",
    "b2c_invoice/pack-l722-14",
    "b2c_invoice/judgment",
    "b2c_invoice/pack-prescriptions",
    "b2c_invoice/missing-rate",
    # rebased on the M3b-1 follow-up's review round 5: a consumer's payment counted from its value
    # date (`value_dates.choose`), its note on a B2C row
    "b2c_invoice/pack-payment-value-date",
    "b2b_invoice/no-clause-before-ecb",
    "b2b_invoice/cgv-below-floor",
    "b2b_invoice/flat-indemnity-dispute",
)


def _rows() -> list[dict[str, Any]]:
    rows = [_row(GOLDEN / f"{c}.yaml") for c in CASES]
    blocked = _row(
        GOLDEN / "b2b_invoice" / "example-3.d1.yaml", engine_db.Block("legal_date_missing")
    )
    # review round 1 (UI-5): a row with two distinct reasons, so the list under the chip is rendered
    two = _row(
        GOLDEN / "b2b_invoice" / "example-3.d1.yaml",
        engine_db.Block("legal_date_missing"),
        engine_db.Block("invoice_issue_date_missing", "", "F-2026-118"),
    )
    return [
        *rows,
        {**blocked, "case": "example-3.d1+legal_date_missing"},
        {**two, "case": "example-3.d1+two_reasons"},
    ]


def test_the_card_fixture_is_the_summary_s_rows() -> None:
    text = json.dumps(_rows(), ensure_ascii=False, indent=1, sort_keys=True) + "\n"
    if os.environ.get("COLLECTOO_WRITE_CARD_FIXTURE") == "1":
        FIXTURE.write_text(text, encoding="utf-8")
    assert FIXTURE.read_text(encoding="utf-8") == text, (
        "the summary's rows changed: regenerate the card's fixture (module docstring) and run"
        " card.test.ts"
    )


def test_the_fixture_holds_each_notice_reason_as_a_note_and_a_blocked_row() -> None:
    rows = {r["case"]: r for r in _rows()}
    for case, code in (
        ("pack-no-notice", "notice_missing"),
        ("pack-notice-without-receipt", "notice_without_receipt"),
        # review round 1 (ENG-1): a notice without its receipt beside one received before the
        # due date
        ("pack-notice-without-receipt-beside-an-early-one", "notice_without_receipt"),
        ("pack-notice-before-due-date", "notice_before_due_date"),
    ):
        assert rows[case]["status"] == "ok"
        assert code in {n["code"] for n in rows[case]["notes"]}
    assert rows["pack-payment-value-date"]["status"] == "ok"
    assert [n["code"] for n in rows["pack-payment-value-date"]["notes"]] == ["payment_value_date"]
    assert rows["example-3.d1+legal_date_missing"]["status"] == "blocked"
    assert [r["reason"] for r in rows["example-3.d1+two_reasons"]["reasons"]] == [
        "legal_date_missing",
        "invoice_issue_date_missing",
    ]


#: Review round 2 (new:notice-effect-claim-policy-versions): the cases whose legal interest the fact
#: form's notice effect states — one invoice due before the receipt of one notice recorded with its
#: document, the claim policy, the servicing start and the seller's billing varying.
NOTICE_CASES = (
    "b2c_invoice/pack-example-4.d1",
    "b2c_invoice/pack-notice-before-cutoff",
    "b2c_invoice/pack-notice-before-cutoff.not-claimed",
    "b2c_invoice/pack-claim-policy-stops",
    "b2c_invoice/pack-claim-policy-starts",
    "b2c_invoice/pack-claim-policy-waiver",
    "b2c_invoice/pack-claim-policy-at-start",
    "b2c_invoice/pack-seller-included-before-start",
    # review round 3 (new:claim-runs-mutants-survive): our start no version's first day (mutant M8),
    # a version after a waiver from origin claiming again (M2), a waiver from origin read before our
    # start (M14); (new:before-start-reason-without-pack-pre-cutoff) a pack without `pre_cutoff`
    "b2c_invoice/pack-claim-policy-from-before-start",
    "b2c_invoice/pack-claim-policy-claims-again",
    "b2c_invoice/pack-claim-policy-waiver-before-start",
    "b2c_invoice/notice-before-cutoff.pack-without-pre-cutoff",
    # review round 4 (new:claim-runs-seller-and-from-date-mutants-survive): the seller billed other
    # components, not legal interest (mutant V7); a waiver from a date, prospective (mutant V12)
    "b2c_invoice/pack-seller-included-other-before-start",
    "b2c_invoice/pack-claim-policy-waiver-from-date",
    # review round 5: two versions before our start, the day's own one claiming from the legal start
    # (new:claim-runs-version-at-start-mutants-survive, mutants A6 and E5); the pack's seller skip
    # false, on the test variant of the committed pack (new:engine-seller-skip-flag-mutant-survives,
    # mutant E3)
    "b2c_invoice/pack-claim-policy-changed-before-start",
    "b2c_invoice/seller-included-before-start.skip-false",
    # review round 6: a waiver from origin at the third version lowers both earlier ones
    # (new:waiver-from-origin-every-earlier-version-mutants-survive, mutants P11 and W14)
    "b2c_invoice/pack-claim-policy-waiver-third-version",
    # review round 7: a waiver from origin dated from its scope's first version, as
    # public.set_claim_policy dates it, lowers a version dated after it
    # (new:waiver-from-origin-dated-at-first-version-misses-later-dated-versions); a waiver from
    # origin still claiming legal interest keeps it in the versions it reaches
    # (new:claim-runs-waiver-keeping-the-component-mutant-survives, mutant V3)
    "b2c_invoice/pack-claim-policy-waiver-dated-as-the-command",
    "b2c_invoice/pack-claim-policy-waiver-keeps-legal-interest",
    # review round 8: a waiver from origin's `pre_cutoff` only lowers — never raising version 1's
    # days before our start, lowering version 2's, keeping them when every one says
    # `from_legal_start` (new:waiver-from-origin-pre-cutoff-raises-days-before-start); two waivers
    # reaching one version (new:claim-policy-two-waivers-mutants-survive, mutant M2)
    "b2c_invoice/pack-claim-policy-waiver-never-raises-before-start",
    "b2c_invoice/pack-claim-policy-waiver-lowers-before-start",
    "b2c_invoice/pack-claim-policy-waiver-keeps-before-start",
    "b2c_invoice/pack-claim-policy-two-waivers",
    # review round 9: a waiver from origin saying `from_legal_start` removes its components before
    # our start too (new:prestart-waived-component-mutant-survives, mutant MP7)
    "b2c_invoice/pack-claim-policy-waiver-removes-before-start",
    # review round 10: before our start the components of the version in force at it, never a
    # later version's (new:prestart-version-at-start-not-pinned-mutant-survives, mutant E-g; its
    # form mirror O21)
    "b2c_invoice/pack-claim-policy-at-start-other-components",
)


def _notice_case(path: Path) -> dict[str, Any]:
    """The inputs the fact form reads (public.account_calc_card's claim policy in its shape and its
    order, `effective_from desc, version desc`: review round 7; the pack's `pre_cutoff`, the file's
    `seller_included`) and the days the engine counts, as half-open ranges merged across its lines
    (a semester's rate splits a line, not a range)."""
    out = golden.run_case(path)
    assert out.diffs == [], out.diffs
    facts = out.case.facts
    [notice] = [e for e in facts.events if e.kind == "formal_notice" and e.source != "tape"]
    receipt = rules.received_on(notice)
    assert receipt is not None
    assert all(i.due_date is not None and i.due_date < receipt for i in facts.items)
    pack = golden.pack_for(out.case)
    counted: list[list[str]] = []
    for line in sorted(
        (x for x in out.result.lines if x.component == "legal_interest"), key=lambda x: x.start
    ):
        if counted and counted[-1][1] == line.start.isoformat():
            counted[-1][1] = line.end.isoformat()
        else:
            counted.append([line.start.isoformat(), line.end.isoformat()])
    return {
        "case": path.stem,
        "receipt": receipt.isoformat(),
        "as_of": out.case.as_of.isoformat(),
        "pack": {
            "code": pack.code,
            "servicing_start": facts.servicing_start.isoformat(),
            "claim_policy": [
                {
                    "version": p.version,
                    "effective_from": p.effective_from.isoformat(),
                    "claimed_components": sorted(p.claimed),
                    "pre_cutoff": p.pre_cutoff,
                    "waiver_scope": p.waiver_scope,
                    "mandate_clause_ref": None,
                    "scope": "account",
                }
                for p in sorted(
                    facts.claim_policies, key=lambda p: (p.effective_from, p.version), reverse=True
                )
            ],
            "pre_cutoff": pack.content.get("pre_cutoff"),
            "seller_included": list(
                term(facts.contract_terms, "contract_terms.seller_included") or ()
            ),
        },
        "counted": counted,
    }


def _notice_cases() -> list[dict[str, Any]]:
    return [_notice_case(GOLDEN / f"{c}.yaml") for c in NOTICE_CASES]


def test_the_notice_effect_fixture_is_the_engine_s_days() -> None:
    text = json.dumps(_notice_cases(), ensure_ascii=False, indent=1, sort_keys=True) + "\n"
    if os.environ.get("COLLECTOO_WRITE_CARD_FIXTURE") == "1":
        NOTICE_FIXTURE.write_text(text, encoding="utf-8")
    assert NOTICE_FIXTURE.read_text(encoding="utf-8") == text, (
        "the engine's days changed: regenerate the notice fixture (module docstring) and run"
        " card.test.ts"
    )


def test_the_notice_cases_cover_each_claim_rule() -> None:
    """Each rule of rules.claims the form must follow has its case: a version that stops claiming,
    one that starts, a waiver from origin, the version at the start read before it (never a later
    one), the seller's billing skipped before it, and both pre-start readings; review round 3: our
    start no version's first day, a version claiming again after a waiver from origin, a waiver
    from origin before our start, a pack without `pre_cutoff`; review round 4: the seller's billing
    of other components, a waiver from a date; review round 5: the version at our start, not the
    day's own, before it; a pack whose `skip_if_seller_included` is false; review round 6: a waiver
    from origin lowering every earlier version, two of them; review round 7: a waiver dated as the
    command dates it, before a version it lowers, and one keeping the component; review round 8: a
    waiver's `pre_cutoff` never raising, lowering, keeping, and two waivers reaching one version;
    review round 9: a waiver saying `from_legal_start` removing its components before our start;
    review round 10: the components of the version at our start before it, not a later one's."""
    days = {c["case"]: c["counted"] for c in _notice_cases()}
    assert days["pack-claim-policy-stops"] == [["2026-03-21", "2026-06-01"]]
    assert days["pack-claim-policy-starts"] == [["2026-06-01", "2026-09-30"]]
    assert days["pack-claim-policy-waiver"] == []
    assert days["pack-claim-policy-at-start"] == [["2026-03-01", "2026-09-30"]]
    assert days["pack-seller-included-before-start"] == [["2026-03-01", "2026-09-30"]]
    assert days["pack-notice-before-cutoff"] == [["2026-02-21", "2026-09-30"]]
    assert days["pack-notice-before-cutoff.not-claimed"] == [["2026-03-01", "2026-09-30"]]
    assert days["pack-example-4.d1"] == [["2026-03-21", "2026-09-30"]]
    # review round 3: our start breaks the days though no version starts on it; a waiver from origin
    # lowers only the earlier versions, the days before our start included; a pack without
    # `pre_cutoff` counts nothing before our start, whatever the mandate
    assert days["pack-claim-policy-from-before-start"] == [["2026-03-01", "2026-09-30"]]
    assert days["pack-claim-policy-claims-again"] == [["2026-09-01", "2026-11-30"]]
    assert days["pack-claim-policy-waiver-before-start"] == []
    assert days["notice-before-cutoff.pack-without-pre-cutoff"] == [["2026-03-01", "2026-09-30"]]
    # review round 4: the seller's skip is per component (other components billed: the days before
    # our start still counted); only a waiver from origin reaches back, a waiver from a date is
    # prospective
    assert days["pack-seller-included-other-before-start"] == [["2026-02-21", "2026-09-30"]]
    assert days["pack-claim-policy-waiver-from-date"] == [["2026-03-21", "2026-06-01"]]
    # review round 5: before our start the version in force AT it (from our start only), never the
    # day's own (from the legal start until 2026-02-14); without the pack's skip, the seller's
    # billing does not stop the days before our start
    assert days["pack-claim-policy-changed-before-start"] == [["2026-03-01", "2026-09-30"]]
    assert days["seller-included-before-start.skip-false"] == [["2026-02-21", "2026-09-30"]]
    # review round 6: a waiver from origin lowers every earlier version, not only the one before it
    # (a waiver lowering version 2 only would leave 2026-01-21 → 2026-02-01 counted)
    assert days["pack-claim-policy-waiver-third-version"] == []
    # review round 7: a waiver dated from its scope's first version still lowers version 2, dated
    # after it (65ae754 counted 2026-02-01 → 2026-09-30); a waiver keeping legal interest keeps it
    # in every version it reaches
    assert days["pack-claim-policy-waiver-dated-as-the-command"] == []
    assert days["pack-claim-policy-waiver-keeps-legal-interest"] == [["2026-01-21", "2026-09-30"]]
    # review round 8: a waiver from origin's `pre_cutoff` never raises (4e8e780 counted
    # 2026-01-21 → 2026-09-30 in the first two) and lowers every version it reaches, the version in
    # force at our start included; it keeps the days when every one says `from_legal_start`; two
    # waivers both lower version 2 (one still claiming legal interest keeps nothing the other drops)
    assert days["pack-claim-policy-waiver-never-raises-before-start"] == [
        ["2026-03-01", "2026-09-30"]
    ]
    assert days["pack-claim-policy-waiver-lowers-before-start"] == [["2026-03-01", "2026-09-30"]]
    assert days["pack-claim-policy-waiver-keeps-before-start"] == [["2026-01-21", "2026-09-30"]]
    assert days["pack-claim-policy-two-waivers"] == []
    # review round 9: the waiver keeps version 1's days before our start but no component, so no
    # day is counted (MP7, version 1's own components before our start, counted 2026-01-21 →
    # 2026-03-01)
    assert days["pack-claim-policy-waiver-removes-before-start"] == []
    # review round 10: version 1, in force at our start, claims late-payment penalties only, so
    # legal interest is counted from version 2's first day (E-g, the latest version's components
    # before our start, counted 2026-01-21 → 2026-03-01 too)
    assert days["pack-claim-policy-at-start-other-components"] == [["2026-06-01", "2026-09-30"]]


def _computed(content: Mapping[str, Any]) -> list[str]:
    """The components a pack's version computes, as the replay reads its content: each stream's
    and each charge's `component` (`Replay._streams`, `_schedule_points`, `_charge_candidates`),
    and capitalised interest when it capitalises (`capitalisation` a mapping, never `false`)."""
    rules_ = (*content.get("streams", ()), *content.get("charges", ()))
    out = {str(r["component"]) for r in rules_}
    if isinstance(content.get("capitalisation"), dict):
        out.add("capitalised_interest")
    return sorted(out)


def _pack_components() -> dict[str, list[str]]:
    """Each committed pack's components, its latest version's (as public.account_calc_card reads
    the version in force today; `load_dir` sorts by code, first day, revision)."""
    latest = {p.code: p for p in rule_packs.load_dir(rule_packs.RULE_PACKS)}
    return {code: _computed(p.content) for code, p in sorted(latest.items())}


def test_the_pack_components_fixture_is_what_each_pack_computes() -> None:
    """Review round 11: the card names before our start only what the file's pack computes."""
    components = _pack_components()
    assert components == {
        "b2b_invoice.commercial_b2b": ["b2b_flat_indemnity", "late_penalty"],
        "b2c_invoice.consumer_b2c": ["legal_interest"],
    }
    text = json.dumps(components, ensure_ascii=False, indent=1, sort_keys=True) + "\n"
    if os.environ.get("COLLECTOO_WRITE_CARD_FIXTURE") == "1":
        PACK_COMPONENTS_FIXTURE.write_text(text, encoding="utf-8")
    assert PACK_COMPONENTS_FIXTURE.read_text(encoding="utf-8") == text, (
        "a pack's components changed: regenerate the fixture (module docstring), run card.test.ts"
    )


def test_each_pack_posts_exactly_its_listed_components_in_its_golden_cases() -> None:
    """The fixture's list is what the engine posts: on each committed pack's golden cases, the
    components of every line it writes (accruals, schedule interest, charges, capitalisations) are
    the listed ones, each posted by some case."""
    listed = _pack_components()
    posted: dict[str, set[str]] = {code: set() for code in listed}
    for path in golden.case_paths():
        case = golden.read_case(path)
        if case.pack.source != "rule_packs" or case.pack.code not in posted:
            continue
        r = golden.run_case(path).result
        posted[case.pack.code] |= {x.component for x in r.lines}
        posted[case.pack.code] |= {x.component for x in r.schedule_interest}
        posted[case.pack.code] |= {x.component for x in r.charges}
        if r.capitalisations:
            posted[case.pack.code].add("capitalised_interest")
    assert {code: sorted(c) for code, c in posted.items()} == listed
