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
