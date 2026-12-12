"""The golden harness, I/O part (ROADMAP M3-12; design §7.7.5, §14.1; plan docs/design/m3a-4-plan.md
§4, §5). The pure part is `collectoo_worker.engine.harness`.

* `run`: every case under `worker/tests/golden/<claim_type>/*.yaml` (claim-type directories only;
  the `commission/` and `pain001/` golden sets have their own runners) is read — the packs' YAML
  scan refuses a float anywhere —, replayed on its pack (a test fixture while no pack ships, a test
  variant of a committed pack, or the pack under `worker/rule_packs/`) and the rate tables (or its
  synthetic rates), and compared to the cent. A new case is a new file: no code.
* `SIGNOFF.yaml` (schema `golden-signoff/1`), one per claim type, lists what the founder validated:
  a pack version, its case files and their sha256, the golden-set hash, the founder's name and date.
  It is signed by the founder only, never by Claude, and ships unsigned (`signoffs: []`).
* `check` (CI): every SIGNOFF is well formed and consistent; a VALIDATED case is in an entry its
  validator signed, with its current bytes (so its expected values cannot change unless it is set
  back to TO_VALIDATE); a signed entry names a committed pack version and its cases are VALIDATED by
  the signer; and every migration whose text writes `public.rule_pack_validation` is exactly the
  rendering of a signed entry (`validation_not_signed` otherwise; like `version_not_generated`, a
  text scan: a reminder against a mistake, not a guard against a deliberate author — code review
  is).

CLI: `python -m collectoo_worker.golden run [--root DIR] | check | draft <claim_type> <pack> <date>
<rev> | validation-sql <claim_type> <index>`."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from functools import cache
from pathlib import Path
from typing import Any

import yaml

from collectoo_worker import rate_tables, rule_packs
from collectoo_worker.engine import harness, packs, value_dates
from collectoo_worker.engine.facts import Facts
from collectoo_worker.engine.packs import Pack
from collectoo_worker.engine.rates import RateBook
from collectoo_worker.engine.replay import NoticesRead, Replay, replay

REPO = Path(__file__).resolve().parents[3]
GOLDEN = REPO / "worker" / "tests" / "golden"
FIXTURE_PACKS = REPO / "worker" / "tests" / "fixtures" / "rule_packs" / "valid"
#: Test variants of a committed pack (M3b-2 review round 5): read by the cases whose `pack.from` is
#: `variant`, never by `rule_packs`, a migration or the fixtures' tests.
VARIANT_PACKS = REPO / "worker" / "tests" / "fixtures" / "rule_packs" / "variants"
RULE_PACKS = rule_packs.RULE_PACKS
MIGRATIONS = REPO / "supabase" / "migrations"
SIGNOFF = "SIGNOFF.yaml"
SIGNOFF_SCHEMA = "golden-signoff/1"
KEY_LINE = "-- make golden-signoff:"
_WRITES = re.compile(
    r"\b(?:insert\s+into|copy|merge\s+into)\s+(?:only\s+)?(?:\"?public\"?\s*\.\s*)?\"?rule_pack_validation\"?(?![a-z0-9_$])",
    re.I,
)
_SQL_COMMENT = re.compile(r"--[^\n]*|/\*.*?\*/", re.S)
_SHA = re.compile(r"^[0-9a-f]{64}$")
#: public.rule_pack_validation.validated_by's check (migration 20261206090000), in Python.
_NAME = re.compile("^[A-Za-zÀ-ÖØ-öø-ž]+([ .'\u2019-]+[A-Za-zÀ-ÖØ-öø-ž]+)*\\.?$")
_NOT_A_PERSON = re.compile(
    r"(claude|anthropic|opus|sonnet|haiku)|\b(assistant|ai|ia|llm|gpt|bot)\b", re.I
)
ERRORS = {
    "signoff_schema": "a SIGNOFF.yaml that is not golden-signoff/1 of its directory's claim type",
    "golden_set_hash": "a golden_set_sha256 that is not the hash of the entry's case list",
    "signer_name": (
        "a signer that is not a person's name (never Claude, Anthropic, a model or an assistant)"
    ),
    "signature_incomplete": "a signature without its name or its date",
    "signed_pack_unknown": "a signed pack version that is not committed under worker/rule_packs/",
    "signed_case_not_validated": "a signed case that its signer did not set VALIDATED",
    "signed_case_pack": "a signed case that does not run on the signed pack version itself",
    "validated_case_unsigned": (
        "a VALIDATED case in no entry its validator signed, with its current bytes"
    ),
    "validation_not_signed": (
        "a migration writing rule_pack_validation that is not a signed entry's rendering"
    ),
    "signed_cases_incomplete": (
        "a validation migration new against the base whose signed entry lacks a listed case, or"
        " lists"
        " one changed since or not VALIDATED by its signer"
    ),
    "base_unreadable": "the base the migrations are compared with cannot be read (git)",
}


# -- reading and running cases ---------------------------------------------------------------------


def claim_type_dirs(root: Path = GOLDEN) -> list[Path]:
    return sorted(p for p in root.iterdir() if p.is_dir() and p.name in packs.CLAIM_TYPES)


def case_paths(root: Path = GOLDEN) -> list[Path]:
    return [p for d in claim_type_dirs(root) for p in sorted(d.glob("*.yaml")) if p.name != SIGNOFF]


def _load(path: Path) -> Any:
    text = path.read_text(encoding="utf-8")
    errors = packs.yaml_scan(text, path.name)
    if errors:
        raise harness.CaseInvalid([str(e) for e in errors])
    return yaml.safe_load(text)


def read_case(path: Path) -> harness.Case:
    return harness.parse_case(_load(path), name=path.stem, claim_type=path.parent.name)


def pack_for(
    case: harness.Case,
    *,
    rule_packs_root: Path = RULE_PACKS,
    fixtures: Path = FIXTURE_PACKS,
    variants: Path = VARIANT_PACKS,
) -> Pack:
    ref = case.pack
    root = {"fixture": fixtures, "variant": variants}.get(ref.source, rule_packs_root)
    path = root / ref.code / f"{ref.effective_from.isoformat()}.r{ref.revision}.yaml"
    return rule_packs.load_file(path, root=root)


@cache
def _tables() -> RateBook:
    return rate_tables.book()


def book_for(case: harness.Case) -> RateBook:
    return harness.override_book(case.rates) if case.rates is not None else _tables()


@dataclass(frozen=True)
class Outcome:
    path: Path
    case: harness.Case
    result: Replay
    diffs: list[str]


def replay_case(case: harness.Case) -> value_dates.Chosen:
    """The case replayed through its `as_of`: at its booking dates, or each bank payment at the
    earlier of its booking and value dates when that reading claims no more on the calculation date,
    the case's `as_of` (M3b-1 follow-up review rounds 5 and 6, `value_dates.choose`), with the
    value-date notes; its notices read once, as the job does (`NoticesRead`)."""
    packs, book, notices = [pack_for(case)], book_for(case), NoticesRead()

    def run(facts: Facts) -> Replay:
        return replay(
            facts,
            packs,
            book,
            through=case.as_of,
            conventions=case.conventions,
            notices=notices,
        )

    return value_dates.choose(case.facts, case.earlier, case.moved, run)


def run_case(path: Path) -> Outcome:
    case = read_case(path)
    try:
        result = replay_case(case).result
    except ValueError as exc:  # inputs the engine refuses (a day count its pack refuses …)
        raise harness.CaseInvalid([f"{path.name}: {exc}"]) from exc
    return Outcome(path, case, result, harness.compare(case, result))


@dataclass(frozen=True)
class Report:
    outcomes: list[Outcome]
    to_validate: int


def run(root: Path = GOLDEN) -> Report:
    outcomes = [run_case(p) for p in case_paths(root)]
    return Report(outcomes, sum(1 for o in outcomes if o.case.status == "TO_VALIDATE"))


# -- SIGNOFF ---------------------------------------------------------------------------------------


@dataclass(frozen=True)
class SignoffError:
    code: str
    file: str
    reason: str

    def __str__(self) -> str:
        return f"{self.file}: [{self.code}] {self.reason}"


@dataclass(frozen=True)
class Entry:
    claim_type: str
    index: int
    pack: str
    effective_from: date
    revision: int
    cases: tuple[tuple[str, str], ...]
    golden_set_sha256: str
    signed_by: str | None
    signed_on: date | None
    note: str | None

    @property
    def signed(self) -> bool:
        return self.signed_by is not None and self.signed_on is not None


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def golden_set_sha256(cases: Sequence[tuple[str, str]]) -> str:
    text = json.dumps(sorted([list(c) for c in cases]), separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


_ENTRY_KEYS = {
    "pack",
    "effective_from",
    "revision",
    "cases",
    "golden_set_sha256",
    "signed_by",
    "signed_on",
    "note",
}


def _entries(path: Path, errors: list[SignoffError]) -> list[Entry]:
    rel = f"{path.parent.name}/{path.name}"

    def bad(why: str) -> list[Entry]:
        errors.append(SignoffError("signoff_schema", rel, why))
        return []

    try:
        doc = _load(path)
    except harness.CaseInvalid as exc:
        return bad(str(exc))
    if not isinstance(doc, dict) or set(doc) != {"schema", "claim_type", "signoffs"}:
        return bad("keys schema, claim_type, signoffs")
    if doc["schema"] != SIGNOFF_SCHEMA or doc["claim_type"] != path.parent.name:
        return bad(f"schema {SIGNOFF_SCHEMA} and claim_type {path.parent.name}")
    if not isinstance(doc["signoffs"], list):
        return bad("signoffs: a list")
    out = []
    for i, e in enumerate(doc["signoffs"]):
        if (
            not isinstance(e, dict)
            or not set(e) <= _ENTRY_KEYS
            or not {"pack", "effective_from", "revision", "cases", "golden_set_sha256"} <= set(e)
        ):
            bad(f"signoffs[{i}]: keys {sorted(_ENTRY_KEYS)}")
            continue
        if (
            not isinstance(e["effective_from"], date)
            or not isinstance(e["revision"], int)
            or isinstance(e["revision"], bool)
            or not isinstance(e.get("signed_on"), date | None)
        ):
            bad(f"signoffs[{i}]: effective_from and signed_on dates, revision an integer")
            continue
        cases = tuple(
            (str(c.get("file")), str(c.get("sha256")))
            for c in e["cases"] or ()
            if isinstance(c, dict)
        )
        if (
            not cases
            or not all(_SHA.match(s) for _f, s in cases)
            or not _SHA.match(str(e["golden_set_sha256"]))
        ):
            bad(f"signoffs[{i}]: cases [{{file, sha256}}] and golden_set_sha256, lower-case hex")
            continue
        out.append(
            Entry(
                path.parent.name,
                i,
                str(e["pack"]),
                e["effective_from"],
                int(e["revision"]),
                cases,
                str(e["golden_set_sha256"]),
                e.get("signed_by"),
                e.get("signed_on"),
                e.get("note"),
            )
        )
    return out


def _check_entry(
    entry: Entry, directory: Path, rule_packs_root: Path, errors: list[SignoffError]
) -> None:
    rel = f"{entry.claim_type}/{SIGNOFF}[{entry.index}]"
    if golden_set_sha256(entry.cases) != entry.golden_set_sha256:
        errors.append(
            SignoffError(
                "golden_set_hash", rel, "golden_set_sha256 is not the hash of the case list"
            )
        )
    if (entry.signed_by is None) != (entry.signed_on is None):
        errors.append(
            SignoffError("signature_incomplete", rel, "signed_by and signed_on go together")
        )
    if entry.signed_by is not None and (
        not _NAME.match(str(entry.signed_by)) or _NOT_A_PERSON.search(str(entry.signed_by))
    ):
        errors.append(
            SignoffError("signer_name", rel, f"{entry.signed_by!r} is not the founder's name")
        )
    if not entry.signed:
        return
    claim_type = entry.pack.partition(".")[0]
    version = (
        rule_packs_root / entry.pack / f"{entry.effective_from.isoformat()}.r{entry.revision}.yaml"
    )
    label = f"{entry.pack} {entry.effective_from} r{entry.revision}"
    if claim_type != entry.claim_type or not version.is_file():
        errors.append(
            SignoffError("signed_pack_unknown", rel, f"{label} is not under worker/rule_packs/")
        )
    for name, sha in entry.cases:
        path = directory / name
        if not path.is_file() or sha256_file(path) != sha:
            continue  # the case changed since: the entry is history
        case = read_case(path)
        if case.status != "VALIDATED" or case.validated_by != entry.signed_by:
            errors.append(
                SignoffError(
                    "signed_case_not_validated",
                    rel,
                    f"{name} is not VALIDATED by {entry.signed_by}",
                )
            )
        ref = case.pack
        if (ref.code, ref.effective_from, ref.revision, ref.source) != (
            entry.pack,
            entry.effective_from,
            entry.revision,
            "rule_packs",
        ):
            runs_on = f"{ref.code} {ref.effective_from} r{ref.revision} ({ref.source})"
            errors.append(SignoffError("signed_case_pack", rel, f"{name} runs on {runs_on}"))


def render_validation(entry: Entry) -> str:
    """The migration that records the founder's validation of a signed entry (design §7.7.5)."""
    if not entry.signed:
        raise ValueError("only a signed entry is rendered")

    def lit(v: object) -> str:
        return "null" if v is None else "'" + str(v).replace("'", "''") + "'"

    version = packs.version_id(entry.pack, entry.effective_from, entry.revision)
    label = f"{entry.pack} {entry.effective_from.isoformat()} r{entry.revision}"
    source = f"worker/tests/golden/{entry.claim_type}/{SIGNOFF}, entry {entry.index}"
    signed_on = entry.signed_on.isoformat() if entry.signed_on else None
    values = [
        lit(version),
        lit(entry.golden_set_sha256),
        str(len(entry.cases)),
        lit(entry.signed_by),
        lit(signed_on),
        lit(entry.note),
    ]
    return (
        f"{KEY_LINE} {label} {entry.golden_set_sha256}\n"
        f"-- The founder's validation of {label}: {source}, {len(entry.cases)} cases.\n"
        "insert into public.rule_pack_validation\n"
        "  (version_id, golden_set_sha256, cases, validated_by, validated_on, note)\n"
        f"values ({', '.join(values)});\n"
    )


def _check_migrations(
    entries: Sequence[Entry], migrations: Path, errors: list[SignoffError]
) -> None:
    renderings = {render_validation(e) for e in entries if e.signed and not _entry_faulty(e)}
    for path in sorted(migrations.glob("*.sql")):
        text = path.read_text(encoding="utf-8")
        code = _SQL_COMMENT.sub(" ", text)
        writes = len(_WRITES.findall(code))
        if not writes:
            continue
        # a rendering counts where it is written out (its key line) and its insert is code, not a
        # comment (review round 1)
        matched = sum(
            1 for r in renderings if r in text and _SQL_COMMENT.sub(" ", r).strip() in code
        )
        if matched < writes:
            errors.append(
                SignoffError(
                    "validation_not_signed",
                    path.name,
                    "writes rule_pack_validation outside a signed SIGNOFF entry's rendering",
                )
            )


def _base_migrations(base: str, migrations: Path, repo: Path) -> set[str] | None:
    """The migration files the base holds (`git ls-tree`: no checkout, a shallow fetch suffices);
    None when the base cannot be read."""
    try:
        rel = migrations.resolve().relative_to(repo.resolve())
        out = subprocess.run(  # noqa: S603 - git on the repository, the base ref as one argument
            ["git", "ls-tree", "--name-only", base, f"{rel.as_posix()}/"],  # noqa: S607 - git on PATH
            cwd=repo,
            check=True,
            capture_output=True,
            text=True,
        ).stdout
    except (ValueError, OSError, subprocess.CalledProcessError):
        return None
    return {Path(line).name for line in out.splitlines() if line.endswith(".sql")}


def _check_new_validations(  # noqa: PLR0913, PLR0917 - the trees, the base and where to report
    entries: Sequence[Entry],
    root: Path,
    migrations: Path,
    base: str,
    repo: Path,
    errors: list[SignoffError],
) -> None:
    """M3b-1 (ADR-0015 « Left open », ENG-7 part 1): a migration this branch adds (not on the base)
    that writes rule_pack_validation renders a signed entry whose every listed case is present, with
    its listed bytes, VALIDATED by the signer. Older migrations' entries are history: their cases
    may have moved on since."""
    old = _base_migrations(base, migrations, repo)
    if old is None:
        errors.append(SignoffError("base_unreadable", base, "git cannot list its migrations"))
        return
    for path in sorted(migrations.glob("*.sql")):
        if path.name in old:
            continue
        text = path.read_text(encoding="utf-8")
        if not _WRITES.search(_SQL_COMMENT.sub(" ", text)):
            continue
        for e in entries:
            if not e.signed or _entry_faulty(e) or render_validation(e) not in text:
                continue
            for name, sha in e.cases:
                case_path = root / e.claim_type / name
                ok = case_path.is_file() and sha256_file(case_path) == sha
                if ok:
                    case = read_case(case_path)
                    ok = case.status == "VALIDATED" and case.validated_by == e.signed_by
                if not ok:
                    errors.append(
                        SignoffError(
                            "signed_cases_incomplete",
                            path.name,
                            f"{e.claim_type}/{name} is missing, changed since the signature or not"
                            f" VALIDATED by {e.signed_by}: a new validation row rests on every"
                            " listed case",
                        )
                    )


def _entry_faulty(entry: Entry) -> bool:
    return golden_set_sha256(entry.cases) != entry.golden_set_sha256


def check(
    root: Path = GOLDEN,
    *,
    migrations: Path = MIGRATIONS,
    rule_packs_root: Path = RULE_PACKS,
    base: str | None = None,
    repo: Path = REPO,
) -> list[SignoffError]:
    errors: list[SignoffError] = []
    entries: list[Entry] = []
    for directory in claim_type_dirs(root):
        path = directory / SIGNOFF
        if not path.is_file():
            errors.append(SignoffError("signoff_schema", f"{directory.name}/{SIGNOFF}", "missing"))
            continue
        mine = _entries(path, errors)
        for e in mine:
            _check_entry(e, directory, rule_packs_root, errors)
        entries += mine
        signed = {(e.signed_by, name, sha) for e in mine if e.signed for name, sha in e.cases}
        for case_path in sorted(directory.glob("*.yaml")):
            if case_path.name == SIGNOFF:
                continue
            case = read_case(case_path)
            if (
                case.status == "VALIDATED"
                and (case.validated_by, case_path.name, sha256_file(case_path)) not in signed
            ):
                errors.append(
                    SignoffError(
                        "validated_case_unsigned",
                        f"{directory.name}/{case_path.name}",
                        "VALIDATED, but in no entry its validator signed with these bytes",
                    )
                )
    _check_migrations(entries, migrations, errors)
    if base is not None:
        _check_new_validations(entries, root, migrations, base, repo, errors)
    return errors


def draft(root: Path, claim_type: str, pack: str, effective_from: date, revision: int) -> str:
    """A ready-to-sign entry: the cases of the directory that run on this pack version."""
    cases = []
    for path in sorted((root / claim_type).glob("*.yaml")):
        if path.name == SIGNOFF:
            continue
        ref = read_case(path).pack
        if (ref.code, ref.effective_from, ref.revision, ref.source) == (
            pack,
            effective_from,
            revision,
            "rule_packs",
        ):
            cases.append((path.name, sha256_file(path)))
    entry = {
        "pack": pack,
        "effective_from": effective_from,
        "revision": revision,
        "cases": [{"file": n, "sha256": s} for n, s in cases],
        "golden_set_sha256": golden_set_sha256(cases),
        "signed_by": None,
        "signed_on": None,
        "note": None,
    }
    return yaml.safe_dump([entry], allow_unicode=True, sort_keys=False)


def validation_sql(signoff: Path, index: int) -> str:
    errors: list[SignoffError] = []
    entries = _entries(signoff, errors)
    if errors:
        raise ValueError("; ".join(map(str, errors)))
    return render_validation(entries[index])


# -- CLI -----------------------------------------------------------------------------------------


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m collectoo_worker.golden")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_run = sub.add_parser("run")
    p_run.add_argument("--root", type=Path, default=GOLDEN)
    p_check = sub.add_parser("check")
    p_check.add_argument(
        "--base", help="a git ref (CI: origin/main): migrations new against it are checked in full"
    )
    p_draft = sub.add_parser("draft")
    p_draft.add_argument("claim_type")
    p_draft.add_argument("pack")
    p_draft.add_argument("effective_from", type=date.fromisoformat)
    p_draft.add_argument("revision", type=int)
    p_sql = sub.add_parser("validation-sql")
    p_sql.add_argument("claim_type")
    p_sql.add_argument("index", type=int)
    args = parser.parse_args(argv)
    out = sys.stdout
    if args.cmd == "run":
        report = run(args.root)
        failed = 0
        for o in report.outcomes:
            if o.diffs:
                failed += 1
                out.write(f"{o.path.parent.name}/{o.path.name}\n")
                for d in o.diffs:
                    out.write(f"  {d}\n")
        out.write(
            f"{len(report.outcomes)} cas, {failed} en écart, {report.to_validate} cas à valider\n"
        )
        return 1 if failed else 0
    if args.cmd == "check":
        errors = check(base=args.base)
        for e in errors:
            out.write(f"{e}\n")
        return 1 if errors else 0
    if args.cmd == "draft":
        out.write(draft(GOLDEN, args.claim_type, args.pack, args.effective_from, args.revision))
        return 0
    out.write(validation_sql(GOLDEN / args.claim_type / SIGNOFF, args.index))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
