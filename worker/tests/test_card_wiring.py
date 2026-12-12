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
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from collectoo_worker import engine_db, golden, rule_packs
from collectoo_worker.engine import rules
from collectoo_worker.engine.packs import COMPONENTS
from collectoo_worker.jobs import engine as engine_job

REPO = Path(__file__).resolve().parents[2]
SRC = REPO / "worker" / "src" / "collectoo_worker"
CARD = REPO / "apps" / "web" / "src" / "lib" / "calc" / "card.ts"
FIXTURE = CARD.parent / "summary-rows.fixture.json"
GOLDEN = Path(__file__).parent / "golden"

#: How a code is written where it is born: `Blocked("x")`, `Block("x")`, `_status("state", "x"`,
#: `InputFault("state", "x"`, `_note("x"`, `Note("x"`, the summary's `"reason": "x"`.
_BORN = re.compile(
    r"""(?:\bBlock(?:ed)?\(\s*"(?P<a>[a-z_]+)"|_status\(\s*"[a-z_]+",\s*"(?P<b>[a-z_]+)"|"""
    r"""InputFault\(\s*"[a-z_]+",\s*"(?P<c>[a-z_]+)"|\b_?[Nn]ote\(\s*"(?P<d>[a-z_]+)"|"""
    r""""reason":\s*"(?P<e>[a-z_]+)")""",
)
#: Codes born from a variable or on another line than their call (each found by hand, kept here):
#: the provisional rate gap (replay `_rate`), a stream stop's note (replay `_stops`), the hors
#: calcul causes that are no event (rules.hors_calcul: `public_body`, `rate_type`; the events' are
#: read from the committed packs and UNIVERSAL_HORS_CALCUL).
_BY_HAND = {
    "rate_missing",
    "stopped",
    "public_body",
    "rate_type",
    # M3b-3: an acceleration's outcome (replay `_acceleration_status`), a move's note (readings,
    # through
    # `out.notes`), a term recorded « non » (`code = "term_false" if … else "term_missing"`)
    "acceleration_undetermined",
    "payment_moved",
    "term_false",
    # M3b-3 review round 1: the notes `_decide` gathers per loan (`st.notes += ((code, …),)`)
    "acceleration_regularised",
    "notice_delay_extended",
    # review round 3: a seller's acceleration superseded by one decided on its notice
    # (`_Loan.outcome`)
    "tape_acceleration_superseded",
    # review round 5: one regularised by another notice of the loan complied with (`_decide_day`:
    # `code = "other_notice_regularised" if … else "acceleration_regularised"`)
    "other_notice_regularised",
    # review round 6: no instalment unpaid at a notice's receipt (`_decide_day`, the same way)
    "acceleration_nothing_due",
    "other_notice_nothing_due",
}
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
    "b2c_invoice/pack-tape-notice",
    "b2c_invoice/pack-notice-before-due-date",
    "b2c_invoice/pack-l722-14",
    "b2c_invoice/judgment",
    "b2c_invoice/pack-prescriptions",
    "b2c_invoice/missing-rate",
    "b2b_invoice/no-clause-before-ecb",
    "b2b_invoice/cgv-below-floor",
    "b2b_invoice/flat-indemnity-dispute",
    # M3b-3: the professional loan's reasons and notes
    "professional_loan/pack-notice-none",
    "professional_loan/pack-notice-not-expired",
    "professional_loan/pack-later-notice",
    "professional_loan/pack-regularised",
    "professional_loan/pack-pending-matched",
    "professional_loan/pack-pending-direct-refused",
    "professional_loan/pack-taken-back-reallocated",
    "professional_loan/pack-payment-moved-four-times",
    "professional_loan/pack-two-loans-pending",
    "professional_loan/pack-capitalisation-clause-false",
    "professional_loan/pack-capitalisation-clause-absent",
    "professional_loan/pack-l622-28-short-loan",
    # M3b-3 review round 1: every reason, token and note the round added or reworded
    "professional_loan/pack-l622-28-liquidation",
    "professional_loan/pack-l622-28-redressement",
    "professional_loan/pack-no-late-clause",
    "professional_loan/pack-notice-delay-ends-saturday",
    "professional_loan/pack-two-pending-same-day",
    "professional_loan/pack-pending-after-delay",
    "professional_loan/pack-four-pending-counted",
    "professional_loan/pack-two-loans-taken-back",
    "professional_loan/pack-payment-date-straddles",
    "professional_loan/pack-notice-before-start-undetermined",
    "professional_loan/pack-regularised-later-not-justified",
    "professional_loan/pack-schedule-missing-not-monthly",
    "professional_loan/pack-indemnity-clause-base-outside",
    "professional_loan/pack-two-loans-other-regularised",
    # review round 2: superseded accelerations, the extension note of the loan's own later notice
    "professional_loan/pack-regularised-earlier-not-justified",
    "professional_loan/pack-regularised-between-not-justified",
    "professional_loan/pack-two-loans-notice-extended",
    # review round 3: a seller's acceleration superseded (said), the same day's ours and the
    # tape's, a later notice received the same day
    "professional_loan/pack-regularised-tape-earlier",
    "professional_loan/pack-regularised-same-day-tape-last",
    "professional_loan/pack-regularised-same-day-not-justified-first",
    "professional_loan/pack-regularised-same-day-not-justified-last",
    "professional_loan/pack-later-notice-same-day",
    # review round 5: another notice of the loan — running on the acceleration's date though
    # received before its notice, complied with within its delay, or read both ways
    "professional_loan/pack-earlier-notice-running",
    "professional_loan/pack-other-notice-complied",
    "professional_loan/pack-other-notice-complied-same-day",
    "professional_loan/pack-other-notice-undetermined",
    "professional_loan/pack-same-day-two-notices",
    # review round 6: no instalment unpaid at a notice's receipt (its own, another's, before our
    # start); another notice without a recorded receipt
    "professional_loan/pack-notice-nothing-due",
    "professional_loan/pack-other-notice-nothing-due",
    "professional_loan/pack-notice-before-start-nothing-due",
    "professional_loan/pack-other-notice-no-receipt",
    "professional_loan/pack-other-notice-no-receipt-complied",
    # review round 7: a notice without a recorded receipt sent after the acceleration; the readings
    # finding nothing due at the receipt beside « paid » or « unpaid » (pending money before the
    # receipt, the before-start opening read both ways, another notice's)
    "professional_loan/pack-other-notice-no-receipt-sent-after",
    "professional_loan/pack-pending-before-receipt-or-paid",
    "professional_loan/pack-pending-before-receipt-or-unpaid",
    "professional_loan/pack-pending-booked-before-receipt-valued-in-delay",
    "professional_loan/pack-before-start-interest-either-paid",
    "professional_loan/pack-before-start-interest-capital-paid",
    "professional_loan/pack-before-start-interest-partly-paid",
    "professional_loan/pack-other-notice-before-start-interest-capital-paid",
    # review round 8: the imputation of a payment made after a later instalment fell due, and of a
    # credit on the contract interest (at the receipt too), read both ways
    "professional_loan/pack-later-instalment-interest-paid",
    "professional_loan/pack-interest-credit-read-both-ways",
    "professional_loan/pack-interest-credit-at-receipt",
    # review round 9: a sum the pack pays before the capital (legal interest, the seller's late
    # interest), the seller's declared interest, a payment naming no loan, a notice received on our
    # start
    "professional_loan/pack-legal-interest-paid-first-in-delay",
    "professional_loan/pack-seller-late-interest-paid-first-in-delay",
    "professional_loan/pack-seller-accrued-interest-at-receipt",
    "professional_loan/pack-two-loans-undesignated-payment",
    "professional_loan/pack-two-loans-undesignated-payment-one-short",
    "professional_loan/pack-notice-on-start-paid-before",
    # review round 10: which other debt a payment naming none paid first, before the receipt and in
    # the delay; a payment made in a delay ended before our start; its two dates around the receipt
    "professional_loan/pack-three-loans-unnamed-payment-then-named",
    "professional_loan/pack-three-loans-unnamed-payment-then-named-in-delay",
    "professional_loan/pack-delay-before-start-paid-in-it",
    "professional_loan/pack-payment-dates-around-the-receipt",
    # review round 11: a payment naming none shared among the other debts, one the bank took back on
    # another debt; an allocated payment's two dates around an instalment's due day
    "professional_loan/pack-three-loans-unnamed-payment-shared",
    "professional_loan/pack-three-loans-unnamed-payment-returned",
    "professional_loan/pack-payment-dates-around-due-date",
    # review round 12: a payment read at two ends, whatever its allocations: taken back, the rest on
    # another file; returned in part, the rest waiting; refunded in part, nothing waiting; early
    # money that found nothing of the instalment claimed to pay; a value date after a bank return
    "professional_loan/pack-taken-back-rest-elsewhere",
    "professional_loan/pack-rest-pending-cent-returned",
    "professional_loan/pack-rest-refunded",
    "professional_loan/pack-two-loans-interest-only-claim-late-interest-older",
    "professional_loan/pack-two-loans-valued-after-the-delay-and-returned",
)


def _rows() -> list[dict[str, Any]]:
    rows = [_row(GOLDEN / f"{c}.yaml") for c in CASES]
    blocked = _row(
        GOLDEN / "b2b_invoice" / "example-3.d1.yaml", engine_db.Block("legal_date_missing")
    )
    mismatch = _row(
        GOLDEN / "professional_loan" / "pack-example-2.d1.yaml",
        engine_db.Block("schedule_mismatch", "", "PRO-2022-7"),
    )
    return [
        *rows,
        {**blocked, "case": "example-3.d1+legal_date_missing"},
        {**mismatch, "case": "pack-example-2.d1+schedule_mismatch"},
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
        ("pack-notice-before-due-date", "notice_before_due_date"),
    ):
        assert rows[case]["status"] == "ok"
        assert code in {n["code"] for n in rows[case]["notes"]}
    assert rows["example-3.d1+legal_date_missing"]["status"] == "blocked"


def _returns(function: str, path: Path) -> set[str]:
    """The string causes a function returns (`return "x"` or `return f"x:…"`)."""
    text = path.read_text(encoding="utf-8")
    body = text[text.index(f"def {function}(") :]
    body = body[: body.index("\ndef ", 1)]
    return set(re.findall(r'return f?"([a-z_]+)', body))


def test_every_acceleration_cause_and_reading_token_is_worded_on_the_card() -> None:
    """M3b-3 (brief B6): `acceleration_not_justified` carries the rule's named cause and
    `acceleration_undetermined` the tokens of what decides; each is worded in `card.ts`
    (`accelerationCause`, `readingToken`) and listed there (ACCELERATION_CAUSES, READING_TOKENS): a
    cause added on one side only fails."""
    causes = _returns("acceleration_cause", SRC / "engine" / "rules.py")
    assert causes == {
        "no_notice",
        "notice_not_found",
        "notice_from_tape",
        "other_loan",
        "no_receipt",
        "notice_without_delay",
        "notice_delay_zero",
        "delay_not_expired",
        "later_notice",
        "earlier_notice",  # review round 5
    }
    readings_src = (SRC / "engine" / "readings.py").read_text(encoding="utf-8")
    tokens = set(re.findall(r'f?"([a-z_]+):\{', readings_src)) | set(
        re.findall(r'detail=f?"([a-z_]+)', readings_src)
    )
    replay_src = (SRC / "engine" / "replay.py").read_text("utf-8")
    tokens |= set(re.findall(r'detail=f?"([a-z_]+)', replay_src))
    tokens |= set(re.findall(r'"(several_loans_[a-z_]+)"', replay_src))
    assert {"several_loans_undetermined", "readings_beyond_budget"} <= tokens  # review round 1
    assert {"several_loans_pending", "several_loans_taken_back"} <= tokens
    assert "other_notice" in tokens  # review round 5: readings.other_notice's f-string
    assert "other_notice_no_receipt" in tokens  # review round 6: replay `_readings`
    assert "nothing_due" in tokens  # review round 7: readings.combine's f-string
    assert "imputation" in tokens  # review round 8: readings.combine's f-string
    assert "several_debts_imputation" in tokens  # review round 9: readings.combine's f-string
    tokens |= {"before_servicing_start"}  # readings.combine's f-string
    tokens -= {"pending"}  # `pending:<id>:<date>`: a reading's own cash id, never a token
    text = CARD.read_text(encoding="utf-8")

    def listed(name: str) -> set[str]:
        body = text[text.index(f"export const {name}") :]
        return set(re.findall(r'"([a-z_]+)"', body[: body.index("] as const")]))

    def worded(function: str) -> set[str]:
        body = text[text.index(f"export function {function}") :]
        body = body[: body.index("\n}\n")]
        return set(re.findall(r'case "([a-z_]+)":', body))

    assert listed("ACCELERATION_CAUSES") == causes == worded("accelerationCause")
    assert tokens <= listed("READING_TOKENS") == worded("readingToken"), tokens - worded(
        "readingToken"
    )


def test_every_note_a_golden_case_writes_is_listed_in_the_card_s_note_codes() -> None:
    """Review round 3 (card mutant C3, a note code dropped from `NOTE_CODES`): the vitest « words
    every note the replay writes in French » reads `card.ts`'s `NOTE_CODES`, which says it lists the
    note codes the replay and the loader write. Every note a golden case expects (the engine writes
    each: `golden run`, 0 diffs) and every note of the card's fixture is listed there."""
    text = CARD.read_text(encoding="utf-8")
    body = text[text.index("export const NOTE_CODES") :]
    listed = set(re.findall(r'"([a-z_]+)"', body[: body.index("] as const")]))
    written: set[str] = set()
    for path in golden.case_paths():
        written |= {n["code"] for n in golden.read_case(path).expected.get("notes", ())}
    written |= {n["code"] for r in _rows() for n in r["notes"]}
    assert {"tape_acceleration_superseded", "acceleration_regularised", "below_floor"} <= written
    assert "other_notice_regularised" in written  # review round 5
    assert {"acceleration_nothing_due", "other_notice_nothing_due"} <= written  # review round 6
    assert written - listed == set(), sorted(written - listed)
