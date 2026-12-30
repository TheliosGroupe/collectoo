"""M3b-3 review round 1 (QUOTE-1, UI-10): a cut in a quote is marked « […] », never « … » (brief A),
on every surface the slice writes: the card's words, the validators' messages it added, its engine
modules, its docs (the plan, its ADR-0015 blocks, its COMPLIANCE lines, PROGRESS's entry), the
professional pack and its golden comments, its invalid fixtures.

A span between guillemets holding « … » once its « […] » are taken out fails, unless it is a UI
label ending in an ellipsis (« Choisissez… », « Calcul en cours… »): no quote, a control's words.

M3b-4 review round 1 (LAW-9): every engine source too, the loader's and the job's, whatever slice
wrote them — a docstring, a comment or a validator's message (`cuts`: the ellipsis standing alone).
The card's strings have their own guard (`apps/web/src/lib/calc/card.test.ts`, UI-11); the packs'
quotes theirs (`test_*_pack.py`)."""

from __future__ import annotations

import ast
import re
from collections.abc import Iterator
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
ENGINE = REPO / "worker" / "src" / "collectoo_worker" / "engine"
#: The validators and named errors M3b-3 wrote (packs.py holds older ones, quoted before brief A).
SLICE_VALIDATORS = {
    "_opening_keep",
    "_acceleration_notice",
    "_late_fallback",
    "_professional_prescription",
    "hors_calcul",
}
SLICE_ERRORS = {
    "opening_keep_scope",
    "liquidation_hors_calcul",
    "late_fallback_condition",
    "not_yet_due_capital",
    "acceleration_notice_required",
}
_SPAN = re.compile(r"«([^«»]*)»", re.S)
_UI_LABEL = re.compile(r"^\s*[A-ZÀ-Ý][^…«»]*…\s*$")


def _bad(text: str) -> list[str]:
    out = []
    for m in _SPAN.finditer(text):
        span = m.group(1)
        if "…" in span.replace("[…]", "") and not _UI_LABEL.match(span):
            out.append(" ".join(span.split())[:120])
    return out


def _uncommented(text: str) -> str:
    """The text with each line's comment marker taken out, so a quote over several comment lines
    reads as one."""
    lines = []
    for line in text.splitlines():
        lines.append(re.sub(r"^\s*(#|//|\*|/\*\*|\*/)\s?", "", line))
    return "\n".join(lines)


def _between(text: str, start: str, end: str | None = None) -> str:
    i = text.index(start)
    j = text.index(end, i + len(start)) if end else len(text)
    return text[i:j]


def _python_strings(path: Path, names: set[str]) -> Iterator[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name in names:
            for sub in ast.walk(node):
                if isinstance(sub, ast.Constant) and isinstance(sub.value, str):
                    yield sub.value
                elif isinstance(sub, ast.JoinedStr):
                    yield "".join(
                        v.value
                        for v in sub.values
                        if isinstance(v, ast.Constant) and isinstance(v.value, str)
                    )
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "ERRORS" for t in node.targets
        ):
            assert isinstance(node.value, ast.Dict)
            for key, value in zip(node.value.keys, node.value.values, strict=True):
                if isinstance(key, ast.Constant) and key.value in names | SLICE_ERRORS:
                    for sub in ast.walk(value):
                        if isinstance(sub, ast.Constant) and isinstance(sub.value, str):
                            yield sub.value


def _surfaces() -> Iterator[tuple[str, str]]:
    def read(rel: str) -> str:
        return (REPO / rel).read_text(encoding="utf-8")

    yield "card.ts", _uncommented(read("apps/web/src/lib/calc/card.ts"))
    yield (
        "calc-cards.tsx",
        _uncommented(read("apps/web/src/app/backoffice/dossiers/[id]/calc-cards.tsx")),
    )
    yield (
        "fact-form.tsx",
        _uncommented(read("apps/web/src/app/backoffice/dossiers/[id]/fact-form.tsx")),
    )
    yield (
        "schedule-form.tsx",
        _uncommented(read("apps/web/src/app/backoffice/dossiers/[id]/schedule-form.tsx")),
    )
    yield "schedule.ts", _uncommented(read("apps/web/src/lib/calc/schedule.ts"))
    yield "card.test.ts", read("apps/web/src/lib/calc/card.test.ts")
    for name in ("readings.py", "calendar.py"):
        yield name, (ENGINE / name).read_text(encoding="utf-8")
    for text in _python_strings(ENGINE / "packs.py", SLICE_VALIDATORS):
        yield "packs.py", text
    yield "m3b-3-plan.md", read("docs/design/m3b-3-plan.md")
    adr = read("docs/adr/0015-calculation-engine-and-accrual-posting.md")
    yield (
        "ADR-0015 M3b-3",
        _between(adr, "## Decision — Schedules and professional loan (M3b-3)", "## Left open")
        + "\n".join(line for line in _between(adr, "## Left open").splitlines() if "M3b-3" in line),
    )
    compliance = read("docs/COMPLIANCE.md")
    yield (
        "COMPLIANCE M3b-3",
        "\n".join(
            line
            for line in compliance.splitlines()
            if "M3b-3" in line or re.match(r"\| OQ-1(0[6-9]|1\d) ", line)
        ),
    )
    progress = read("docs/PROGRESS.md")
    yield (
        "PROGRESS M3b-3",
        _between(progress, "**M3b-3 schedules + professional loan**", "\n- Branch"),
    )
    yield (
        "CALCULATION_RULES M3b-3",
        "\n".join(
            line for line in read("docs/CALCULATION_RULES.md").splitlines() if "M3b-3" in line
        ),
    )
    fixtures = read("worker/tests/fixtures/rule_packs/invalid_cases.yaml")
    yield "invalid_cases M3b-3", _uncommented(_between(fixtures, "# -- M3b-3"))
    for path in sorted(
        (REPO / "worker" / "rule_packs" / "professional_loan.professional_credit").glob("*.r2.yaml")
    ):
        yield path.name, _uncommented(path.read_text(encoding="utf-8"))
    for path in sorted(
        (REPO / "worker" / "tests" / "golden" / "professional_loan").glob("pack-*.yaml")
    ):
        yield path.name, _uncommented(path.read_text(encoding="utf-8"))


def test_every_cut_in_a_quote_is_marked_with_brackets() -> None:
    found = [(where, span) for where, text in _surfaces() for span in _bad(text)]
    assert found == []


def test_the_guard_finds_a_cut_written_with_an_ellipsis() -> None:
    assert _bad("(C. civ. 1343-2 « … si le contrat l'a prévu … »)") == [
        "… si le contrat l'a prévu …"
    ]
    assert _bad("« Choisissez… », « […] si le contrat l'a prévu […] »") == []
    assert _bad("# « … les mêmes\n# effets … »") != []


def _norm(text: str) -> str:
    return " ".join(text.split())


def _pack_quotes() -> list[tuple[str, bool, bool]]:
    """The committed pack's quotes cut at a start or an end: (the text between its cuts, cut at
    the start, cut at the end)."""
    import yaml  # noqa: PLC0415 - only this test reads the pack's YAML

    pack = REPO / "worker" / "rule_packs" / "professional_loan.professional_credit"
    out = []
    for path in sorted(pack.glob("*.r2.yaml")):
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        for ref in (doc.get("legal_references") or {}).values():
            quote = _norm(str(ref.get("quote") or ""))
            start, end = quote.startswith("[…]"), quote.endswith("[…]")
            core = quote.removeprefix("[…]").removesuffix("[…]").strip()
            if (start or end) and "[…]" not in core and len(core) > 40:
                out.append((core, start, end))
    return out


def _uncut(text: str, quotes: list[tuple[str, bool, bool]]) -> list[str]:
    """The spans quoting one of `quotes` without the cut the pack marks at its start or end."""
    out = []
    for m in _SPAN.finditer(text):
        span = _norm(m.group(1))
        for core, start, end in quotes:
            if core not in span:
                continue
            i = span.index(core)
            if (start and not span[:i].strip()) or (end and not span[i + len(core) :].strip()):
                out.append(span[:120])
    return out


def test_a_quote_of_the_pack_s_references_carries_the_pack_s_cuts() -> None:
    """Review round 2: a quote of one of the pack's references, on any surface the slice writes,
    is marked « […] » where the pack's own quote is cut (the engine's calendar quoted Cass. 3e
    civ. 8 mars 2018 without its cuts)."""
    quotes = _pack_quotes()
    assert any(core.startswith("la prorogation prévue à l'article 642") for core, _s, _e in quotes)
    found = [(where, span) for where, text in _surfaces() for span in _uncut(text, quotes)]
    assert found == []


def test_the_cut_guard_finds_a_quote_without_its_cuts() -> None:
    quotes = [("la prorogation prévue à l'article 642 du code", True, True)]
    assert _uncut("« la prorogation prévue à l'article 642 du code »", quotes) != []
    assert _uncut("« […] la prorogation prévue à l'article 642 du code »", quotes) != []
    assert _uncut("« […] la prorogation prévue à l'article 642 du code […] »", quotes) == []
    assert (
        _uncut("« Attendu que la prorogation prévue à l'article 642 du code, la cour »", quotes)
        == []
    )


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
        *sorted(ENGINE.glob("*.py")),
        ENGINE.parent / "engine_db.py",
        ENGINE.parent / "jobs" / "engine.py",
    ]
    found = {p.name: cuts(p.read_text(encoding="utf-8")) for p in files}
    assert {name: quotes for name, quotes in found.items() if quotes} == {}
