"""Brief A (M3b-4 review round 1, LAW-9): a cut in a quote is written « […] », never « … » — in
the engine's sources, where a docstring, a comment or a validator's message quotes a text. A UI
ellipsis (« Choisissez… ») is no cut: it follows a word. The card's strings have their own guard
(`apps/web/src/lib/calc/card.test.ts`, UI-11); the packs' quotes theirs (`test_*_pack.py`)."""

from __future__ import annotations

import re
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src" / "collectoo_worker"
#: A quote: from « to », across lines.
SPAN = re.compile(r"«[^»]*»", re.S)
#: A cut: an ellipsis standing alone (after a space, a line break or the opening guillemet).
CUT = re.compile(r"(?:(?<=\s)|(?<=«))…(?=\s|»|$)")


def cuts(text: str) -> list[str]:
    """The quotes of `text` that cut with « … »."""
    return [m.group(0) for m in SPAN.finditer(text) if CUT.search(m.group(0))]


def test_the_guard_tells_a_cut_from_a_ui_ellipsis() -> None:
    assert cuts("C. civ. 1343-2 « … si le contrat l'a prévu … »") != []
    assert cuts("« La reconnaissance par le débiteur …\n interrompt »") != []
    assert cuts("C. civ. 1343-2 « […] si le contrat l'a prévu […] »") == []
    assert cuts("the select starts again from « Choisissez… »") == []


def test_the_engine_s_quotes_cut_with_brackets() -> None:
    files = [
        *sorted((SRC / "engine").glob("*.py")),
        SRC / "engine_db.py",
        SRC / "jobs" / "engine.py",
    ]
    found = {p.name: cuts(p.read_text(encoding="utf-8")) for p in files}
    assert {name: quotes for name, quotes in found.items() if quotes} == {}
