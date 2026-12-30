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
  list, `pack.components`) and the client page (accessories.test.ts); the golden cases on each
  committed pack post exactly them, and before our servicing start the engine counts, of the
  components claimed from their legal start, exactly them. Regenerated the same way.
* Which of them a file's mandate claims before our start, by the loader's and the engine's own rules
  (`before-start.fixture.json`, written by hand), is what the file's card says
  (calc-cards-before-start.test.ts reads the same cases; M3b-1 follow-up).
* The day a rescheduling (or, M3b-4, a consumer loan's surendettement measures) replaced a loan's
  imported table, and which fact did, by the loader's and the engine's own rules
  (`table-replaced.fixture.json`, written by hand), are those from which « Conditions » announces no
  instalment (card.ts `tableReplacedOn`; M3b-3, fix round 5 on the stack).
"""

from __future__ import annotations

import json
import os
import re
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from engine_helpers import b2b, b2c, consumer, notice, tables

from collectoo_worker import engine_db, golden, rule_packs
from collectoo_worker.engine import rules
from collectoo_worker.engine.facts import ClaimPolicy, Event, term
from collectoo_worker.engine.packs import COMPONENTS
from collectoo_worker.engine.replay import _Run, replay
from collectoo_worker.jobs import engine as engine_job

REPO = Path(__file__).resolve().parents[2]
SRC = REPO / "worker" / "src" / "collectoo_worker"
CARD = REPO / "apps" / "web" / "src" / "lib" / "calc" / "card.ts"
FIXTURE = CARD.parent / "summary-rows.fixture.json"
NOTICE_FIXTURE = CARD.parent / "notice-effect.fixture.json"
PACK_COMPONENTS_FIXTURE = CARD.parent / "pack-components.fixture.json"
BEFORE_START_FIXTURE = CARD.parent / "before-start.fixture.json"
TABLE_FIXTURE = CARD.parent / "table-replaced.fixture.json"
B2B_PACK = rule_packs.RULE_PACKS / "b2b_invoice.commercial_b2b" / "2019-04-26.r1.yaml"
CONSUMER = "b2c_invoice.consumer_b2c"
B2C_PACK = rule_packs.RULE_PACKS / CONSUMER / "2016-10-01.r1.yaml"
LOAN = "professional_loan.professional_credit"
LOAN_PACK = rule_packs.RULE_PACKS / LOAN / "2016-10-01.r2.yaml"
PRE_CCD2 = "consumer_instalment_loan.consumer_credit_pre_ccd2"
CCD2 = "consumer_instalment_loan.consumer_credit_ccd2"
PACKS = {
    CONSUMER: B2C_PACK,
    LOAN: LOAN_PACK,
    PRE_CCD2: rule_packs.RULE_PACKS / PRE_CCD2 / "2016-10-01.r1.yaml",
    CCD2: rule_packs.RULE_PACKS / CCD2 / "2026-11-20.r1.yaml",
}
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
    # on the stack: one dated before a rescheduling put the recorded table in place (`_decide`)
    "acceleration_before_table",
    # M3b-4: a counted acceleration's notice's delay, never judged (`_decide_day`, `_delay_note`)
    "notice_delay_not_assessed",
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
    "professional_loan/pack-rest-refunded-two-dates",
    "professional_loan/pack-two-loans-interest-only-claim-late-interest-older",
    "professional_loan/pack-two-loans-valued-after-the-delay-and-returned",
    # on the stack: a refund come back unpaid, away from our account until it did — in the delay,
    # after it, on its last day, before our start
    "professional_loan/pack-refund-come-back-in-the-delay",
    "professional_loan/pack-refund-come-back-after-the-delay",
    "professional_loan/pack-refund-away-on-the-last-day",
    "professional_loan/pack-refund-come-back-before-our-start",
    # on the stack: a rescheduling whose table is not imported, or whose day is the table's first
    # due date; a notice, the acceleration's or another, received before the table was put in place
    "professional_loan/pack-schedule-replaced",
    "professional_loan/pack-schedule-same-day-replacement",
    "professional_loan/pack-notice-before-rescheduling-table",
    "professional_loan/pack-acceleration-after-rescheduling-old-notice",
    "professional_loan/pack-other-notice-before-rescheduling-table",
    # M3b-4: the consumer instalment loan's reasons and notes
    "consumer_instalment_loan/pack-example-1.d1",
    "consumer_instalment_loan/pack-no-acceleration-notice",
    "consumer_instalment_loan/pack-before-cutoff",
    "consumer_instalment_loan/pack-seller-included",
    "consumer_instalment_loan/pack-clause-false",
    "consumer_instalment_loan/pack-clause-absent",
    "consumer_instalment_loan/pack-d312-16-base-nil",
    "consumer_instalment_loan/pack-forclusion-second-rescheduling",
    "consumer_instalment_loan/pack-forclusion-plan-after-acceleration",
    "consumer_instalment_loan/pack-forclusion-acquired",
    "consumer_instalment_loan/pack-forclusion-replaced-schedule",
    "consumer_instalment_loan/pack-forclusion-restart-before-start",
    # M3b-4 review round 1: what each forclusion note and the consumer's chips say (LAW-3, LAW-4,
    # UI-2, UI-4 to UI-8)
    "consumer_instalment_loan/pack-forclusion-same-day-rescheduling",
    "consumer_instalment_loan/pack-forclusion-restart-after-uncounted-acceleration",
    "consumer_instalment_loan/pack-forclusion-start-unread",
    "consumer_instalment_loan/pack-forclusion-measures",
    "consumer_instalment_loan/pack-forclusion-returned-payment",
    "consumer_instalment_loan/pack-rate-missing",
    "consumer_instalment_loan/pack-cutoff-ccd2-before",
    "consumer_instalment_loan/pack-cutoff-pre-on-ccd2-date",
    # M3b-4 review round 2: a restart while a court claim's instance may run (LAW-2), each returned
    # payment on the instalment it paid, a restart before our start with a recent contract
    "consumer_instalment_loan/pack-forclusion-claim-then-rescheduling",
    "consumer_instalment_loan/pack-forclusion-two-returned-payments",
    "consumer_instalment_loan/pack-forclusion-restart-before-start-recent",
    # M3b-4 review round 3: no schedule, no forclusion date (new:before-start-note-without-schedule)
    "consumer_instalment_loan/pack-forclusion-schedule-missing",
    # M3b-4 review round 4: an unread restart with no incident read before it gives no date
    # (new:kept-start-is-a-later-acceleration)
    "consumer_instalment_loan/pack-forclusion-restart-unread-no-incident",
    # M3b-4 review round 5: the figures stop at a replacement whose table is not recorded
    # (new:figures-read-a-replaced-table), a restart before our start on the contract's table
    # (new:pre-start-restart-keeps-opening-estimate)
    "consumer_instalment_loan/pack-schedule-replaced",
    "consumer_instalment_loan/pack-forclusion-restart-before-start-unread",
    # M3b-4 review round 6: the capital held after a replacement, said since when
    # (new:payment-after-replacement-imputes-capital-not-yet-due); a table whose first due date is
    # its rescheduling's day, read as the one it put in place (new:same-day-imported-table-read-as-
    # replaced)
    "consumer_instalment_loan/pack-schedule-replaced-payment",
    "consumer_instalment_loan/pack-forclusion-same-day-table",
    # M3b-4 review round 7: the contract's table replaced on its first due date, read both ways
    # (new:contract-table-replaced-on-its-first-due-date-read-as-put-in-place); review round 8: the
    # table rebuilt from the contract's terms, read as replaced only
    # (new:rebuilt-contract-table-read-both-ways-card-says-data-cannot-tell)
    "consumer_instalment_loan/pack-schedule-same-day-contract-table",
    # M3b-4 review round 8: an imported table's pre-start bound is the contract's date
    # (new:first-instalment-bound-trusts-a-table-after-a-tape-rescheduling), a reading cut before
    # it reads an incident (new:professional-prescription-start-from-a-cut-reading), a table after a
    # replacement the tape alone reports
    "consumer_instalment_loan/pack-forclusion-restart-before-start-imported",
    "consumer_instalment_loan/pack-forclusion-incident-unread",
    "consumer_instalment_loan/pack-forclusion-tape-before-table",
    # M3b-4 review round 10 (new:hors-calcul-day-payment-called-posterieur): the payments a file
    # hors calcul does not impute, each at its own date
    "consumer_instalment_loan/pack-payments-hors-calcul",
    # M3b-4 on M3b-3's verified head: a payment of two bank dates whose refunded part decides, one
    # whose part come back unpaid does, on the consumer's card
    "consumer_instalment_loan/pack-payment-part-refunded-two-dates",
    "consumer_instalment_loan/pack-payment-refund-back-in-the-delay",
    # on the stack: the note of a payment the bank took back in part
    "consumer_instalment_loan/pack-forclusion-payment-returned-in-part",
    # an acceleration dated before the measures that put the recorded table in place; what the bank
    # left of a payment allocated again once the file is hors calcul
    "consumer_instalment_loan/pack-notice-before-measures-table",
    "consumer_instalment_loan/pack-forclusion-part-left-hors-calcul",
)


def _rows() -> list[dict[str, Any]]:
    rows = [_row(GOLDEN / f"{c}.yaml") for c in CASES]
    names = [r["case"] for r in rows]
    for n, c in enumerate(CASES):  # a name an earlier case has, in another pack's directory
        if names[n] in names[:n]:
            rows[n]["case"] = c
    blocked = _row(
        GOLDEN / "b2b_invoice" / "example-3.d1.yaml", engine_db.Block("legal_date_missing")
    )
    # review round 1 (UI-5): a row with two distinct reasons, so the list under the chip is rendered
    two = _row(
        GOLDEN / "b2b_invoice" / "example-3.d1.yaml",
        engine_db.Block("legal_date_missing"),
        engine_db.Block("invoice_issue_date_missing", "", "F-2026-118"),
    )
    mismatch = _row(
        GOLDEN / "professional_loan" / "pack-example-2.d1.yaml",
        engine_db.Block("schedule_mismatch", "", "PRO-2022-7"),
    )
    return [
        *rows,
        {**blocked, "case": "example-3.d1+legal_date_missing"},
        {**two, "case": "example-3.d1+two_reasons"},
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
    """Review rounds 11 and 13: the card names before our start only what the file's pack computes,
    the client page only what a kind of invoice's pack computes."""
    components = _pack_components()
    assert components == {
        "b2b_invoice.commercial_b2b": ["b2b_flat_indemnity", "late_penalty"],
        "b2c_invoice.consumer_b2c": ["legal_interest"],
        "consumer_instalment_loan.consumer_credit_ccd2": [
            "contractual_interest",
            "late_interest",
            "statutory_indemnity",
        ],
        "consumer_instalment_loan.consumer_credit_pre_ccd2": [
            "contractual_interest",
            "late_interest",
            "statutory_indemnity",
        ],
        "professional_loan.professional_credit": [
            "capitalised_interest",
            "contractual_indemnity",
            "contractual_interest",
            "late_interest",
            "legal_interest",
        ],
    }
    text = json.dumps(components, ensure_ascii=False, indent=1, sort_keys=True) + "\n"
    if os.environ.get("COLLECTOO_WRITE_CARD_FIXTURE") == "1":
        PACK_COMPONENTS_FIXTURE.write_text(text, encoding="utf-8")
    assert PACK_COMPONENTS_FIXTURE.read_text(encoding="utf-8") == text, (
        "a pack's components changed: regenerate the fixture (module docstring), run card.test.ts"
        " and accessories.test.ts"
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


@pytest.mark.parametrize(
    "claimed",
    [
        ("late_penalty",),
        ("b2b_flat_indemnity",),
        ("legal_interest", "procedure_cost"),
        ("late_penalty", "b2b_flat_indemnity", "legal_interest", "procedure_cost"),
    ],
)
def test_before_our_start_the_engine_counts_the_claimed_components_the_pack_computes(
    claimed: tuple[str, ...],
) -> None:
    """What the client page says for business invoices (`beforeStartByKind`), an invoice of 480,00 €
    due on 2026-04-01 taken over on 2026-05-04: the pack's own components, claimed from their legal
    start, are counted (« depuis leur point de départ légal »), the late penalties from 2026-04-02
    on the principal at our start (« sur le principal à la date de reprise »), the €40 of
    2026-04-02 once, on our start's day; no other claimed one is; claimed from our start, or
    already billed by the seller, none of those days or sums."""
    start = date(2026, 5, 4)
    listed = _pack_components()["b2b_invoice.commercial_b2b"]
    pack = rule_packs.load_file(B2B_PACK)

    def before(pre_cutoff: str, seller_included: tuple[str, ...] = ()) -> dict[str, Any]:
        facts = b2b(
            principal=48_000,
            start=start,
            claimed=claimed,
            pre_cutoff=pre_cutoff,
            terms={"seller_included": list(seller_included)},
        )
        r = replay(facts, [pack], tables(), through=date(2026, 7, 31))
        assert r.computable
        lines = {x.component: (x.start, x.base_minor) for x in r.lines if x.start < start}
        return lines | {x.component: (x.date, x.amount_minor) for x in r.charges}

    counted = {"late_penalty": (date(2026, 4, 2), 48_000), "b2b_flat_indemnity": (start, 4_000)}
    assert sorted(counted) == listed
    assert before("from_legal_start") == {c: v for c, v in counted.items() if c in claimed}
    assert before("from_servicing_start") == {}
    assert before("from_legal_start", tuple(listed)) == {}


@pytest.mark.parametrize("claimed", [("legal_interest",), ("late_penalty", "b2b_flat_indemnity")])
def test_before_our_start_a_consumer_s_claimed_legal_interest_runs_from_a_proven_notice(
    claimed: tuple[str, ...],
) -> None:
    """M3b-2: what the client page says for consumers' invoices (`beforeStartByKind`), an invoice of
    480,00 € due on 2026-04-01 taken over on 2026-05-04: the pack's one component, claimed from its
    legal start, is counted from the day after a notice's receipt (« seulement depuis une mise en
    demeure prouvée »: 2026-04-11), on the principal at our start; the business invoices' ones never
    are; without a notice, with one the seller's tape states, claimed from our start, or already
    billed by the seller, none of those days."""
    start = date(2026, 5, 4)
    listed = _pack_components()["b2c_invoice.consumer_b2c"]
    pack = rule_packs.load_file(B2C_PACK)
    proven = (notice(date(2026, 4, 10)),)

    def before(
        events: Sequence[Event],
        pre_cutoff: str = "from_legal_start",
        seller_included: tuple[str, ...] = (),
    ) -> dict[str, Any]:
        facts = b2c(
            due=date(2026, 4, 1),
            start=start,
            events=events,
            claimed=claimed,
            pre_cutoff=pre_cutoff,
            terms={"seller_included": list(seller_included)},
        )
        r = replay(facts, [pack], tables(), through=date(2026, 7, 31))
        lines = {x.component: (x.start, x.base_minor) for x in r.lines if x.start < start}
        return lines | {x.component: (x.date, x.amount_minor) for x in r.charges}

    counted = {"legal_interest": (date(2026, 4, 11), 48_000)}
    assert sorted(counted) == listed
    assert before(proven) == {c: v for c, v in counted.items() if c in claimed}
    assert before(()) == {}
    assert before((notice(date(2026, 4, 10), source="tape"),)) == {}
    assert before(proven, "from_servicing_start") == {}
    assert before(proven, seller_included=tuple(listed)) == {}


@pytest.mark.parametrize(
    ("code", "path"),
    [
        (LOAN, "professional_loan/pack-notice-before-start.yaml"),
        (PRE_CCD2, "consumer_instalment_loan/pack-before-cutoff.yaml"),
        (CCD2, "consumer_instalment_loan/pack-before-cutoff.yaml"),
    ],
)
def test_before_our_start_a_loan_counts_nothing_whatever_is_claimed(code: str, path: str) -> None:
    """M3b-3, M3b-4: what the client page says of loans (`beforeStartByKind`: « pour toute autre
    créance, dont les prêts, seuls les montants déclarés par le cédant ») and the file's card (« ce
    barème ne compte aucun accessoire avant elle »): of the committed packs only the invoices'
    declare a `pre_cutoff`, and a loan accelerated before our start (golden
    `pack-notice-before-start`; a consumer's, `pack-before-cutoff`, never with D312-16's indemnity),
    every component of its pack claimed from its legal start, gives the lines of one claimed from
    our start: none before it."""
    packs = rule_packs.load_dir(rule_packs.RULE_PACKS)
    counting = {p.code for p in packs if p.content.get("pre_cutoff") is not None}
    assert counting == {"b2b_invoice.commercial_b2b", CONSUMER}
    listed = _pack_components()[code]
    case = golden.read_case(GOLDEN / path)
    pack = rule_packs.load_file(PACKS[code])
    start = case.facts.servicing_start
    regime = str(pack.legal_regime)
    dated = date(2026, 11, 20) if code == CCD2 else case.facts.contract_date  # the pack's own

    def lines(pre_cutoff: str) -> list[tuple[str, date, date | None, int]]:
        claims = ClaimPolicy(date(2025, 1, 1), frozenset(listed), pre_cutoff)
        facts = replace(
            case.facts,
            claim_policies=(claims,),
            legal_regime=regime,
            contract_date=dated,
            items=tuple(replace(i, issue_date=dated) for i in case.facts.items),
        )
        r = replay(facts, [pack], tables(), through=case.as_of, conventions=case.conventions)
        assert r.computable
        return [
            *((x.component, x.start, x.end, x.amount_minor) for x in r.lines),
            *((x.component, x.date, None, x.amount_minor) for x in r.schedule_interest),
            *((x.component, x.date, None, x.amount_minor) for x in r.charges),
            *(("capitalised_interest", x.date, None, x.amount_minor) for x in r.capitalisations),
        ]

    [accelerated] = [e.date for e in case.facts.events if e.kind == "acceleration"]
    assert accelerated < start
    counted = lines("from_legal_start")
    assert counted == lines("from_servicing_start")
    assert ("late_interest", start) in [x[:2] for x in counted]  # the acceleration counts
    assert min(x[1] for x in counted) == start


BEFORE_START = json.loads(BEFORE_START_FIXTURE.read_text(encoding="utf-8"))


@pytest.mark.parametrize("case", BEFORE_START, ids=[c["case"] for c in BEFORE_START])
def test_the_files_card_says_the_components_the_engine_counts_before_our_start(
    case: Mapping[str, Any],
) -> None:
    """« Avant la date de reprise (…) : » on the file's card (card.ts `beforeStartWords`), a file
    taken over on 2026-05-04: the versions as the loader chooses them (`_Batch._policies`, its one
    read replaced by the case's rows), then what `rules.claims` claims the day before our start of
    the pack's components, with the pack's own `pre_cutoff`; the B2B pack, or the case's `pack`."""
    start = date(2026, 5, 4)
    rows = [
        (
            "m",
            "p" if r["scope"] == "portfolio" else None,
            "a" if r["scope"] == "account" else None,
            None,
            r["version"],
            date.fromisoformat(r["effective_from"]),
            r["claimed_components"],
            r["pre_cutoff"],
            r["waiver_scope"],
        )
        for r in case["rows"]
    ]
    conn = SimpleNamespace(execute=lambda *_: SimpleNamespace(fetchall=lambda: rows))
    batch = cast(engine_db._Batch, SimpleNamespace(conn=conn, blocks=defaultdict(list)))
    file = ("a", "o", None, "p", None, None, None, None, "m")
    policies = engine_db._Batch._policies(batch, {"a": file})["a"]
    pack = rule_packs.load_file(PACKS.get(case.get("pack", ""), B2B_PACK))
    # none on a loan pack (M3b-3, M3b-4): it counts nothing before our start
    claimed = rules.claims(policies, start, pack.content.get("pre_cutoff"), case["seller_included"])
    listed = _pack_components()[pack.code]
    before = [c for c in listed if claimed(c, start - timedelta(days=1))]
    assert before == sorted(case["counted"])


TABLE = json.loads(TABLE_FIXTURE.read_text(encoding="utf-8"))
#: either kind of fact replaces a table alike: each case is read with the two exchanged too
OTHER = {"rescheduling": "surendettement_measures", "surendettement_measures": "rescheduling"}


@pytest.mark.parametrize("other", [{}, OTHER], ids=["as written", "kinds exchanged"])
@pytest.mark.parametrize("case", TABLE["rows"], ids=[r["case"] for r in TABLE["rows"]])
def test_conditions_reads_a_table_replaced_from_the_day_the_engine_does(
    case: Mapping[str, Any], other: Mapping[str, str]
) -> None:
    """A table due first on 2026-02-20, imported on 2026-03-05, and the file's facts, each with the
    time it was recorded: what the loader makes of these times (`_Batch._since_import`), then the
    day the engine reads the table until, and what replaced it that day. One due first on a fact's
    day is read both ways: replaced when put in place that day too."""
    first = date.fromisoformat(TABLE["first_due_date"])
    lines = [replace(x, due_date=first) if x.seq == 1 else x for x in consumer().schedule]
    batch = engine_db._Batch(cast("engine_db.Conn", None), [], date(2026, 3, 31))
    batch.imported["F"] = {"L-1": datetime.fromisoformat(TABLE["imported_at"])}
    events: list[Event] = []
    for n, fact in enumerate(case["facts"]):
        day = date.fromisoformat(fact["event_date"])
        kind = other.get(fact["kind"], fact["kind"])
        events.append(Event(f"E{n}", kind, day, source=fact["source"]))
        batch.recorded[f"E{n}"] = datetime.fromisoformat(fact["recorded_at"])
        if fact["voided"]:
            events.append(Event(f"V{n}", kind, day, voids=f"E{n}"))
            batch.recorded[f"V{n}"] = batch.recorded[f"E{n}"]
    facts = replace(
        consumer(events=events),
        schedule=tuple(lines[:1]),
        since_import=batch._since_import("F", events),
    )
    pack = rule_packs.load_file(PACKS[PRE_CCD2])
    run = _Run(facts, [pack], tables(), date(2026, 3, 31), None, None, None)
    [loan] = run.items
    with run._reading(loan, put=run._same_day(loan)):
        until = run._window(loan)[1]
    kinds = {other.get(e.kind, e.kind) for e in run._replacements(loan) if e.date == until}
    assert (until and until.isoformat()) == (case["replaced"] and case["replaced"][1])
    assert not case["replaced"] or case["replaced"][0] in kinds


def _returns(function: str, path: Path) -> set[str]:
    """The string causes a function or a method returns (`return "x"` or `return f"x:…"`)."""
    text = path.read_text(encoding="utf-8")
    body = text[text.index(f"def {function}(") :]
    body = re.split(r"\n *def ", body)[0]
    return set(re.findall(r'return f?"([a-z_]+)', body))


def test_every_acceleration_cause_and_reading_token_is_worded_on_the_card() -> None:
    """M3b-3 (brief B6): `acceleration_not_justified` carries the rule's named cause and
    `acceleration_undetermined` the tokens of what decides; each is worded in `card.ts`
    (`accelerationCause`, `readingToken`) and listed there (ACCELERATION_CAUSES, READING_TOKENS): a
    cause added on one side only fails."""
    causes = _returns("acceleration_cause", SRC / "engine" / "rules.py")
    unread = _returns("_before_table", SRC / "engine" / "replay.py")
    assert unread == {"notice_before_table"}  # on the stack: the acceleration's, or another's
    causes |= unread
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
        "notice_before_table",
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
    tokens |= {"before_servicing_start", *unread}  # readings.combine's f-string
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


def test_every_unread_start_cause_is_worded_on_the_card() -> None:
    """M3b-4 review round 6: `forclusion_start_unread`'s detail carries the replay's `_Unread`
    cause (`_acquired`, `_incident`, the stop causes) and `card.ts` words each in its `why` map
    (`schedule_missing` and `not_a_loan` have sentences of their own): a cause added to the replay
    without its words (e.g. `incident_before_start`) fails."""
    replay_src = (SRC / "engine" / "replay.py").read_text(encoding="utf-8")
    causes = set(re.findall(r'_Unread\(\s*"([a-z_]+)"', replay_src))
    causes |= {"hors_calcul", "servicing_end", "outside_coverage", "replaced"}  # `_stop`, `binding`
    assert {"before_start", "incident_before_start", "not_recorded"} <= causes
    text = CARD.read_text(encoding="utf-8")
    body = text[text.index('case "forclusion_start_unread": {') :]
    body = body[: body.index('case "forclusion_restart_before_start":')]
    worded = set(re.findall(r"^\s*([a-z_]+): [`\"]", body, re.MULTILINE))
    worded |= set(re.findall(r'detail === "([a-z_]+)"', body))
    missing = sorted(causes - worded)
    assert missing == [], f"no French words in card.ts's forclusion_start_unread for {missing}"


def test_every_unread_restart_cause_is_worded_on_the_card() -> None:
    """M3b-4 review round 8: `forclusion_restart_unread`'s detail carries the cause `_incident`
    returns for a restart's own reading (`tape` added: a replacement the tape alone reports before
    the recorded table's first due date) and `card.ts` words each in its `why` map; and
    `forclusion_incident_unread` (a base reading cut before an incident) words each cut
    (`replaced`, `hors_calcul`, `servicing_end`, `outside_coverage`): a cause added to the replay
    without its words fails."""
    replay_src = (SRC / "engine" / "replay.py").read_text(encoding="utf-8")
    body = replay_src[replay_src.index("    def _incident(") :]
    body = body[: body.index("\n    def ", 10)]
    causes = set(re.findall(r'_Unread\(\s*"([a-z_]+)"', body)) - {"schedule_missing"}
    causes |= {"hors_calcul", "servicing_end", "outside_coverage", "replaced"}  # `_stop`, `binding`
    assert {"not_recorded", "tape"} <= causes
    text = CARD.read_text(encoding="utf-8")
    card = text[text.index('case "forclusion_restart_unread": {') :]
    card = card[: card.index('case "forclusion_start_unread":')]
    worded = set(re.findall(r"^\s*([a-z_]+): [`\"]", card, re.MULTILINE))
    assert sorted(causes - worded) == [], "no French words in forclusion_restart_unread"
    cuts = set(re.findall(r'"([a-z_]+)"', replay_src[replay_src.index("CUTS = (") :].split(")")[0]))
    assert cuts == {"replaced", "hors_calcul", "servicing_end", "outside_coverage"}
    note = text[text.index('case "forclusion_incident_unread": {') :]
    note = note[: note.index('case "forclusion_tape_fact":')]
    assert all(f'"{c}"' in note for c in cuts - {"hors_calcul"}), "a cut not worded"


def test_every_note_the_engine_writes_is_in_the_card_s_note_list() -> None:
    """M3b-4 review round 8 (mutant K9): `card.ts`'s NOTE_CODES, which the vitest « words every note
    the replay writes in French, never its code » walks, lists every note code the replay, the
    readings and the loader write: a code left out would escape that check."""
    # born from a variable or gathered per loan (`_BY_HAND`, its reasons apart)
    notes = _BY_HAND - {"rate_missing", "public_body", "rate_type", "acceleration_undetermined"}
    for path in [*(SRC / "engine").glob("*.py"), SRC / "engine_db.py", SRC / "jobs" / "engine.py"]:
        for m in _BORN.finditer(path.read_text(encoding="utf-8")):
            notes |= {m[g] for g in ("d", "f") if m[g]}
    assert {"forclusion_incident_unread", "forclusion_start_unread", "payment_value_date"} <= notes
    text = CARD.read_text(encoding="utf-8")
    body = text[text.index("export const NOTE_CODES") :]
    body = body[: body.index("] as const")]
    listed = set(re.findall(r'"([a-z_]+)"', body))
    assert sorted(notes - listed) == [], "a note the engine writes is missing from NOTE_CODES"
