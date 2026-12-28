"""The wiring between the committed packs and what the web app says of them (M3b-1 follow-up; found
in M3b-2's review rounds 11 and 13).

The components each committed pack computes — those its streams and charges post, and capitalised
interest when it capitalises — read from the pack's content as the replay reads it, are committed
for the client page (`apps/web/src/lib/calc/pack-components.fixture.json`; accessories.test.ts holds
« Accessoires réclamés » to it); the golden cases on each committed pack post exactly them, and
before our servicing start the engine counts, of the components claimed from their legal start,
exactly them. Regenerate with
`COLLECTOO_WRITE_CARD_FIXTURE=1 uv run pytest tests/test_card_wiring.py`.

Which of them a file's mandate claims before our start, by the loader's and the engine's own rules
(`before-start.fixture.json`, written by hand), is what the file's card says
(calc-cards-before-start.test.ts reads the same cases)."""

from __future__ import annotations

import json
import os
from collections import defaultdict
from collections.abc import Mapping
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from engine_helpers import b2b, tables

from collectoo_worker import golden, rule_packs
from collectoo_worker.engine import rules
from collectoo_worker.engine.replay import replay
from collectoo_worker.engine_db import _Batch

REPO = Path(__file__).resolve().parents[2]
PACK_COMPONENTS_FIXTURE = (
    REPO / "apps" / "web" / "src" / "lib" / "calc" / "pack-components.fixture.json"
)
BEFORE_START_FIXTURE = PACK_COMPONENTS_FIXTURE.with_name("before-start.fixture.json")
B2B_PACK = rule_packs.RULE_PACKS / "b2b_invoice.commercial_b2b" / "2019-04-26.r1.yaml"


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
    """Each committed pack's components, its latest version's (`load_dir` sorts by code, first day,
    revision)."""
    latest = {p.code: p for p in rule_packs.load_dir(rule_packs.RULE_PACKS)}
    return {code: _computed(p.content) for code, p in sorted(latest.items())}


def test_the_pack_components_fixture_is_what_each_pack_computes() -> None:
    """The client page names before our start only what a kind of invoice's pack computes."""
    components = _pack_components()
    assert components == {"b2b_invoice.commercial_b2b": ["b2b_flat_indemnity", "late_penalty"]}
    text = json.dumps(components, ensure_ascii=False, indent=1, sort_keys=True) + "\n"
    if os.environ.get("COLLECTOO_WRITE_CARD_FIXTURE") == "1":
        PACK_COMPONENTS_FIXTURE.write_text(text, encoding="utf-8")
    assert PACK_COMPONENTS_FIXTURE.read_text(encoding="utf-8") == text, (
        "a pack's components changed: regenerate the fixture (module docstring), run"
        " accessories.test.ts"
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


BEFORE_START = json.loads(BEFORE_START_FIXTURE.read_text(encoding="utf-8"))


@pytest.mark.parametrize("case", BEFORE_START, ids=[c["case"] for c in BEFORE_START])
def test_the_files_card_says_the_components_the_engine_counts_before_our_start(
    case: Mapping[str, Any],
) -> None:
    """« Avant la date de reprise (…) : » on the file's card (card.ts `beforeStartWords`), a file
    taken over on 2026-05-04: the versions as the loader chooses them (`_Batch._policies`, its one
    read replaced by the case's rows), then what `rules.claims` claims the day before our start of
    the pack's components, with the pack's own `pre_cutoff`."""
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
    batch = cast(_Batch, SimpleNamespace(conn=conn, blocks=defaultdict(list)))
    file = ("a", "o", None, "p", None, None, None, None, "m")
    policies = _Batch._policies(batch, {"a": file})["a"]
    content = rule_packs.load_file(B2B_PACK).content
    claimed = rules.claims(policies, start, content["pre_cutoff"], case["seller_included"])
    listed = _pack_components()["b2b_invoice.commercial_b2b"]
    before = [c for c in listed if claimed(c, start - timedelta(days=1))]
    assert before == sorted(case["counted"])
