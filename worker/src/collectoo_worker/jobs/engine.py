"""The calculation engine's jobs (design docs/design/m3-calculation.md §7.7, §9; plan
docs/design/m3a-2-plan.md §3).

M3a-2 ships only the stub of `engine.dry_run`: the engine itself (`collectoo_worker.engine`,
`engine-1`) comes with M3a-4, its real dry run (a replay of every file of the pack, without posting)
after it.

What the stub does, exactly: it replays nothing, computes nothing and posts nothing. It records one
dry run of the version for the servicer through `private.record_rule_pack_dry_run` (the only
writer), with outcome `no_engine` and the report below, and returns its id.
`public.activate_rule_pack_version` refuses such a dry run (« a completed dry run of this version is
required before activation; this dry run reports: no engine yet »), and the recorder refuses any
other outcome in this slice, so no pack version can be activated until the engine and its real dry
run exist.
"""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID

import psycopg

NO_ENGINE = "no engine yet"
STUB_REPORT: dict[str, Any] = {
    "outcome": "no_engine",
    "message": NO_ENGINE,
    "message_fr": "Pas encore de moteur de calcul : aucun dossier n'a été recalculé.",
    "files_replayed": 0,
}


def dry_run(
    conn: psycopg.Connection[Any], *, organization_id: UUID | str, version_id: UUID | str
) -> UUID:
    """engine.dry_run (stub): records a dry run of `version_id` for the servicer that reports « no
    engine yet »."""
    row = conn.execute(
        "select private.record_rule_pack_dry_run(%s, %s, 'no_engine', null, %s::jsonb)",
        (str(organization_id), str(version_id), json.dumps(STUB_REPORT, ensure_ascii=False)),
    ).fetchone()
    if row is None:  # a function call returns one row
        raise RuntimeError("private.record_rule_pack_dry_run returned no row")
    dry_run_id: UUID = row[0]
    return dry_run_id
