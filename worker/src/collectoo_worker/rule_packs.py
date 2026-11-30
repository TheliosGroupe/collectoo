"""The rule packs' files and their generated migrations (design §7.7; plan docs/design/m3a-2-plan.md
§1; ADR-0015 « Rule packs »).

A claim-type rule pack lives in
`worker/rule_packs/<claim_type>.<legal_regime>/<effective_from>.r<revision>.yaml` (schema
`rule-pack/1`, validated by `collectoo_worker.engine.packs`). The other directories of
`worker/rule_packs/` (`vat/`, `remittance/`: the M2c packs, read by
`collectoo_worker.remittance.packs`) are not claim-type packs and are not read here.

`make rule-packs` (`python -m collectoo_worker.rule_packs write`) writes **one forward-only
migration per new version**, named
`<timestamp>_rule_pack_<claim_type>_<legal_regime>_<yyyymmdd>_r<revision>.sql`, sorting after the
latest migration. The migration inserts the pack's identity (once) and the version's row of
`private.rule_pack_version`. It lands inactive: activation is an admin's command after a completed
dry run and the founder's validation (`public.activate_rule_pack_version`). `write` never rewrites
the migration of a version that has one.

`check` (CI's py job: `python -m collectoo_worker.rule_packs check`) fails unless every version has
exactly one migration, identical to its rendering. It names each problem: a version without a
migration, a committed version changed (its YAML or its migration), a version deleted, a version in
two migrations, and a migration without the generator's key line whose text writes a pack or a
version row (`version_not_generated`: its version never passed the validators). That text scan is a
reminder against a mistake, not a guard against a deliberate author: code review and the immutable
version rows are the guard (ADR-0015 « Left open »). A committed version never
changes: a correction is a new revision, in a new migration. The db job's
`scripts/check-migration-order.sh` refuses any edit of a migration that is on main, so even an
edit of both a version's YAML and its migration never reaches production (it applies a version
once).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections.abc import Sequence
from datetime import date, datetime, timedelta
from functools import cache
from importlib import resources
from pathlib import Path
from typing import Any

import psycopg

from collectoo_worker.engine import packs
from collectoo_worker.engine.packs import Pack, PackError, RulePackInvalid

REPO = Path(__file__).resolve().parents[3]
RULE_PACKS = Path(os.environ.get("COLLECTOO_RULE_PACKS") or REPO / "worker" / "rule_packs")
MIGRATIONS = REPO / "supabase" / "migrations"
COMPLIANCE = REPO / "docs" / "COMPLIANCE.md"
KEY_LINE = re.compile(
    r"^-- make rule-packs: (?P<pack>[a-z0-9_]+\.[a-z0-9_]+) (?P<date>[0-9]{4}-[0-9]{2}-[0-9]{2})"
    r" r(?P<rev>[1-9][0-9]*) (?P<sha>[0-9a-f]{64})$",
    re.M,
)
TIMESTAMP = re.compile(r"^(?P<ts>[0-9]{14})_")
#: A statement writing a pack or a version row (`insert into`, `copy`, `merge into`; the schema, its
#: quotes and `only` optional, any case and spacing). Only a generated migration may hold one.
WRITES_A_VERSION = re.compile(
    r"\b(?:insert\s+into|copy|merge\s+into)\s+(?:only\s+)?"
    r'(?:"?private"?\s*\.\s*)?"?rule_pack(?:_version)?"?(?![a-z0-9_$])',
    re.I,
)
_SQL_COMMENT = re.compile(r"--[^\n]*|/\*.*?\*/", re.S)
#: The problems `check` names (beside the packs' own errors, collectoo_worker.engine.packs.ERRORS).
MIGRATION_ERRORS = {
    "version_without_migration": "a pack version has no migration: run make rule-packs",
    "committed_version_changed": (
        "a version's YAML or migration changed: a correction is a new revision"
    ),
    "version_deleted": "a migration holds a version no longer in worker/rule_packs/",
    "version_in_two_migrations": "a version is in two migrations",
    "version_not_generated": (
        "a migration without the generator's key line writes a pack or a version row"
    ),
}


# -- reading --------------------------------------------------------------------------------------


@cache
def schema() -> dict[str, Any]:
    text = (
        resources.files("collectoo_worker.engine")
        .joinpath("rule-pack-1.schema.json")
        .read_text("utf-8")
    )
    loaded: dict[str, Any] = json.loads(text)
    return loaded


def open_questions(compliance: Path = COMPLIANCE) -> frozenset[str]:
    """The ids of docs/COMPLIANCE.md §9 « Open questions » (design §7.6 rule 3)."""
    text = compliance.read_text(encoding="utf-8")
    section = text.split("## 9. Open questions", 1)[1]
    return frozenset(re.findall(r"^\| (OQ-[1-9][0-9]*) \|", section, re.M))


def load_file(path: Path, *, root: Path = RULE_PACKS, compliance: Path = COMPLIANCE) -> Pack:
    """One pack file, validated (its name is checked by load_dir)."""
    rel = path.relative_to(root).as_posix()
    return packs.parse_text(
        path.read_text(encoding="utf-8"),
        rel,
        schema=schema(),
        open_questions=open_questions(compliance),
        source_path=f"worker/rule_packs/{rel}",
    )


def _pack_dirs(root: Path) -> list[Path]:
    """The claim-type pack directories: named `<claim_type>.<legal_regime>`."""
    if not root.exists():
        return []
    return sorted(
        p for p in root.iterdir() if p.is_dir() and "." in p.name and not p.name.startswith(".")
    )


def _misplaced(root: Path) -> list[PackError]:
    """A version file in another directory (`b2b_invoice/`, ADR-0005's first path) would be read by
    nothing and reach no migration: refused rather than ignored."""
    if not root.exists():
        return []
    return [
        PackError(
            "file_name",
            path.relative_to(root).as_posix(),
            "",
            "a pack version lives in worker/rule_packs/<claim_type>.<legal_regime>/",
        )
        for d in sorted(root.iterdir())
        if d.is_dir() and d not in _pack_dirs(root)
        for path in sorted(d.rglob("*.yaml"))
        if packs.FILE_NAME.match(path.name)
    ]


def load_dir(root: Path = RULE_PACKS, *, compliance: Path = COMPLIANCE) -> list[Pack]:
    """Every version under `root`, in key order; refused with every error of every file (rule 13
    across files: the file names, the revision chains)."""
    errors: list[PackError] = _misplaced(root)
    loaded: list[tuple[str, Pack]] = []
    for directory in _pack_dirs(root):
        for path in sorted(directory.iterdir()):
            rel = path.relative_to(root).as_posix()
            if path.is_dir() or not packs.FILE_NAME.match(path.name):
                errors.append(
                    PackError(
                        "file_name",
                        rel,
                        "",
                        "a pack directory holds only <effective_from>.r<revision>.yaml files",
                    )
                )
                continue
            try:
                pack = load_file(path, root=root, compliance=compliance)
            except RulePackInvalid as exc:
                errors += exc.errors
                continue
            named = packs.check_name(rel, pack)
            if named is not None:
                errors.append(named)
                continue
            loaded.append((rel, pack))
    errors += packs.check_set(loaded)
    if errors:
        raise RulePackInvalid(errors)
    return [p for _rel, p in sorted(loaded, key=lambda rp: rp[1].key)]


# -- the generated migrations (make rule-packs) ----------------------------------------------------


def _lit(v: object) -> str:
    if v is None:
        return "null"
    if isinstance(v, int):
        return str(v)
    return "'" + str(v).replace("'", "''") + "'"


def _array(values: Sequence[str]) -> str:
    return "array[" + ", ".join(_lit(v) for v in values) + "]::text[]"


def migration_name(pack: Pack, timestamp: str) -> str:
    claim, regime = pack.claim_type, pack.legal_regime
    return (
        f"{timestamp}_rule_pack_{claim}_{regime}_{pack.effective_from:%Y%m%d}_r{pack.revision}.sql"
    )


def render(pack: Pack) -> str:
    """A version's migration, whole (it is generated once and never rewritten)."""
    key = f"{pack.code} {pack.effective_from.isoformat()} r{pack.revision} {pack.document_sha256}"
    identity = ", ".join(
        _lit(v) for v in (pack.code, pack.claim_type, pack.legal_regime, pack.label_fr)
    )
    version = ", ".join(
        [
            _lit(str(pack.version_id)),
            _lit(pack.code),
            _lit(pack.effective_from.isoformat()),
            str(pack.revision),
            _lit(packs.SCHEMA_VERSION),
            _lit(pack.applies_by),
        ]
    )
    hashes = ", ".join(
        _lit(v) for v in (pack.compute_sha256, pack.document_sha256, pack.source_path)
    )
    return "\n".join(
        [
            f"-- Generated by `make rule-packs` from {pack.source_path}",
            f"-- (schema {packs.SCHEMA_VERSION}; design docs/design/m3-calculation.md §7.7).",
            "-- Do not edit: a committed version never changes (CI: python -m",
            "-- collectoo_worker.rule_packs check; scripts/check-migration-order.sh). A correction",
            "-- is a new revision, in a new migration. The version lands inactive:",
            "-- public.activate_rule_pack_version (admin, aal2) needs a completed dry run and the",
            "-- founder's validation (public.rule_pack_validation).",
            f"-- make rule-packs: {key}",
            "",
            "insert into private.rule_pack (code, claim_type_code, legal_regime, label_fr)",
            f"values ({identity})",
            "on conflict (code) do nothing;",
            "",
            "insert into private.rule_pack_version (id, pack_code, effective_from, revision,",
            "  schema_version, applies_by, content, compute_sha256, document_sha256, source_path,",
            "  indices, components)",
            "values (",
            f"  {version},",
            f"  {_lit(packs.canonical_json(pack.content))}::jsonb,",
            f"  {hashes},",
            f"  {_array(pack.indices)}, {_array(pack.components)}",
            ");",
            "",
        ]
    )


def _migrations_by_key(migrations: Path) -> dict[tuple[str, date, int], list[Path]]:
    found: dict[tuple[str, date, int], list[Path]] = {}
    for path in sorted(migrations.glob("*.sql")):
        for m in KEY_LINE.finditer(path.read_text(encoding="utf-8")):
            key = (m["pack"], date.fromisoformat(m["date"]), int(m["rev"]))
            found.setdefault(key, []).append(path)
    return found


def _hand_written(migrations: Path) -> list[PackError]:
    """A migration that writes `private.rule_pack` or `private.rule_pack_version` without the
    generator's key line: its version never passed the validators (review round 2). A text scan of
    the statements, as written and with their comments removed (so `insert/**/into` and a `--`
    inside a string are both read); SQL assembled at run time from pieces (`execute 'insert into
    private.' || …`), an insert through a view or after a rename are not seen, and a comment naming
    such an insert is refused too (reword it). A reminder against a mistake, not a guard against a
    deliberate author (ADR-0015 « Left open »)."""
    out = []
    for path in sorted(migrations.glob("*.sql")):
        text = path.read_text(encoding="utf-8")
        if KEY_LINE.search(text):
            continue  # a generated migration: identical to its rendering or refused (_plan)
        if WRITES_A_VERSION.search(text) or WRITES_A_VERSION.search(_SQL_COMMENT.sub(" ", text)):
            out.append(
                PackError(
                    "version_not_generated",
                    path.name,
                    "",
                    "this migration writes private.rule_pack or private.rule_pack_version without"
                    " the generator's key line: a version is to reach the database only through"
                    " the migration make rule-packs renders from a file the validators passed",
                )
            )
    return out


def _plan(migrations: Path, root: Path, compliance: Path) -> tuple[list[Pack], list[PackError]]:
    """The versions without a migration and the problems found."""
    versions = load_dir(root, compliance=compliance)
    by_key = _migrations_by_key(migrations)
    problems: list[PackError] = _hand_written(migrations)
    new: list[Pack] = []
    for pack in versions:
        rel = pack.source_path.removeprefix("worker/rule_packs/")
        paths = by_key.get(pack.key, [])
        if not paths:
            new.append(pack)
            continue
        for extra in paths[1:]:
            problems.append(
                PackError(
                    "version_in_two_migrations",
                    extra.name,
                    "",
                    f"{pack.code} {pack.effective_from} r{pack.revision} is already in"
                    f" {paths[0].name}",
                )
            )
        if paths[0].read_text(encoding="utf-8") != render(pack):
            problems.append(
                PackError(
                    "committed_version_changed",
                    rel,
                    "",
                    f"{paths[0].name} no longer holds this file as it is: a committed version"
                    " never changes;"
                    " a correction is a new revision (a new file and a new migration)",
                )
            )
    keys = {p.key for p in versions}
    for key, paths in sorted(by_key.items()):
        if key not in keys:
            for path in paths:
                problems.append(
                    PackError(
                        "version_deleted",
                        path.name,
                        "",
                        f"{key[0]} {key[1]} r{key[2]} is no longer in worker/rule_packs/:"
                        " a version is never deleted",
                    )
                )
    return new, problems


def check(
    migrations: Path = MIGRATIONS, root: Path = RULE_PACKS, compliance: Path = COMPLIANCE
) -> list[PackError]:
    """Everything that keeps the migrations from holding exactly the pack versions (empty: in
    sync)."""
    new, problems = _plan(migrations, root, compliance)
    return problems + [
        PackError(
            "version_without_migration",
            p.source_path.removeprefix("worker/rule_packs/"),
            "",
            "no migration holds this version: run make rule-packs",
        )
        for p in new
    ]


def _next_timestamps(migrations: Path, n: int) -> list[str]:
    """n timestamps, one minute apart, after the latest migration's."""
    stamps = [m["ts"] for p in migrations.glob("*.sql") if (m := TIMESTAMP.match(p.name))]
    latest = (
        datetime.strptime(max(stamps), "%Y%m%d%H%M%S")  # noqa: DTZ007 - a file name, no zone
        if stamps
        else datetime(2000, 1, 1)  # noqa: DTZ001
    )
    return [(latest + timedelta(minutes=i + 1)).strftime("%Y%m%d%H%M%S") for i in range(n)]


def write(
    migrations: Path = MIGRATIONS, root: Path = RULE_PACKS, compliance: Path = COMPLIANCE
) -> list[Path]:
    """One new migration per version without one. Refuses, writing nothing, on any other problem."""
    new, problems = _plan(migrations, root, compliance)
    if problems:
        raise RulePackInvalid(problems)
    out = []
    for pack, ts in zip(new, _next_timestamps(migrations, len(new)), strict=True):
        path = migrations / migration_name(pack, ts)
        path.write_text(render(pack), encoding="utf-8")
        out.append(path)
    return out


# -- the database ---------------------------------------------------------------------------------


def fetch_versions(conn: psycopg.Connection[Any]) -> list[dict[str, Any]]:
    """private.rule_pack_version as stored (the worker reads it as the service role)."""
    cur = conn.execute(
        """select id, pack_code, effective_from, revision, schema_version, applies_by, content,
        compute_sha256, document_sha256, source_path, indices, components, loaded_at from
        private.rule_pack_version order by pack_code, effective_from, revision"""
    )
    names = [d.name for d in cur.description or []]
    return [dict(zip(names, row, strict=True)) for row in cur]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m collectoo_worker.rule_packs")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("write", help="write one migration per new pack version (make rule-packs)")
    sub.add_parser("check", help="fail unless every pack version has its identical migration")
    args = parser.parse_args(argv)
    try:
        if args.cmd == "write":
            for p in write():
                print(f"wrote {p}")
            return 0
        problems = check()
    except RulePackInvalid as exc:
        print(exc, file=sys.stderr)
        return 1
    for problem in problems:
        print(problem, file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
