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
    "professional_loan/pack-moves-beyond-three",
    "professional_loan/pack-two-loans-pending",
    "professional_loan/pack-capitalisation-clause-false",
    "professional_loan/pack-capitalisation-clause-absent",
    "professional_loan/pack-l622-28-short-loan",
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
)


def _rows() -> list[dict[str, Any]]:
    rows = [_row(GOLDEN / f"{c}.yaml") for c in CASES]
    blocked = _row(
        GOLDEN / "b2b_invoice" / "example-3.d1.yaml", engine_db.Block("legal_date_missing")
    )
    return [*rows, {**blocked, "case": "example-3.d1+legal_date_missing"}]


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
    }
    readings_src = (SRC / "engine" / "readings.py").read_text(encoding="utf-8")
    tokens = set(re.findall(r'f?"([a-z_]+):\{', readings_src)) | set(
        re.findall(r'detail=f?"([a-z_]+)', readings_src)
    )
    tokens |= set(
        re.findall(r'detail="([a-z_]+)"', (SRC / "engine" / "replay.py").read_text("utf-8"))
    )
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


def test_every_unread_start_cause_is_worded_on_the_card() -> None:
    """M3b-4 review round 6: `forclusion_start_unread`'s detail carries the replay's `_Unread`
    cause (`_acquired`, `_incident`, the stop causes) and `card.ts` words each in its `why` map
    (`schedule_missing` and `not_a_loan` have sentences of their own): a cause added to the replay
    without its words (e.g. `incident_before_start`) fails."""
    replay_src = (SRC / "engine" / "replay.py").read_text(encoding="utf-8")
    causes = set(re.findall(r'_Unread\(\s*"([a-z_]+)"', replay_src))
    causes |= {"hors_calcul", "servicing_end", "replaced"}  # `_stop_cause()`, `binding[0]`
    assert {"before_start", "incident_before_start", "not_recorded"} <= causes
    text = CARD.read_text(encoding="utf-8")
    body = text[text.index('case "forclusion_start_unread": {') :]
    body = body[: body.index('case "forclusion_restart_before_start":')]
    worded = set(re.findall(r"^\s*([a-z_]+): `", body, re.MULTILINE))
    worded |= set(re.findall(r'detail === "([a-z_]+)"', body))
    missing = sorted(causes - worded)
    assert missing == [], f"no French words in card.ts's forclusion_start_unread for {missing}"


def test_every_unread_restart_cause_is_worded_on_the_card() -> None:
    """M3b-4 review round 8: `forclusion_restart_unread`'s detail carries the cause `_incident`
    returns for a restart's own reading (`tape` added: a replacement the tape alone reports before
    the recorded table's first due date) and `card.ts` words each in its `why` map; and
    `forclusion_incident_unread` (a base reading cut before an incident) words each cut
    (`replaced`, `hors_calcul`, `servicing_end`): a cause added to the replay without its words
    fails."""
    replay_src = (SRC / "engine" / "replay.py").read_text(encoding="utf-8")
    body = replay_src[replay_src.index("    def _incident(") :]
    body = body[: body.index("\n    def ", 10)]
    causes = set(re.findall(r'_Unread\(\s*"([a-z_]+)"', body)) - {"schedule_missing"}
    causes |= {"hors_calcul", "servicing_end", "replaced"}  # `_stop_cause()`, `binding[0]`
    assert {"not_recorded", "tape"} <= causes
    text = CARD.read_text(encoding="utf-8")
    card = text[text.index('case "forclusion_restart_unread": {') :]
    card = card[: card.index('case "forclusion_start_unread":')]
    worded = set(re.findall(r"^\s*([a-z_]+): [`\"]", card, re.MULTILINE))
    assert sorted(causes - worded) == [], "no French words in forclusion_restart_unread"
    cuts = set(re.findall(r'"([a-z_]+)"', replay_src[replay_src.index("CUTS = (") :].split(")")[0]))
    assert cuts == {"replaced", "hors_calcul", "servicing_end"}
    note = text[text.index('case "forclusion_incident_unread": {') :]
    note = note[: note.index('case "forclusion_tape_fact":')]
    assert all(f'"{c}"' in note for c in cuts - {"hors_calcul"}), "a cut not worded"


def test_every_note_the_engine_writes_is_in_the_card_s_note_list() -> None:
    """M3b-4 review round 8 (mutant K9): `card.ts`'s NOTE_CODES, which the vitest « words every note
    the replay writes in French, never its code » walks, lists every note code the replay, the
    readings and the loader write: a code left out would escape that check."""
    notes = {"stopped", "payment_moved"}  # born from a variable (`_BY_HAND`)
    for path in [*(SRC / "engine").glob("*.py"), SRC / "engine_db.py", SRC / "jobs" / "engine.py"]:
        notes |= {m["d"] for m in _BORN.finditer(path.read_text(encoding="utf-8")) if m["d"]}
    assert {"forclusion_incident_unread", "forclusion_start_unread", "payment_value_date"} <= notes
    text = CARD.read_text(encoding="utf-8")
    body = text[text.index("export const NOTE_CODES") :]
    body = body[: body.index("] as const")]
    listed = set(re.findall(r'"([a-z_]+)"', body))
    assert sorted(notes - listed) == [], "a note the engine writes is missing from NOTE_CODES"
