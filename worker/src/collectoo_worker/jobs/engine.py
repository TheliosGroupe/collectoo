"""The calculation engine's jobs (design docs/design/m3-calculation.md §5.4, §7.7, §9; plans
docs/design/m3a-2-plan.md §3, docs/design/m3b-1-plan.md §5).

`engine.summary` (M3b-1, queue `engine`, message `{"type": "summary", "organization_id": …}`):
each file's live calculation in `public.account_engine_summary`, through today (Paris), never
posted. Every transaction that marks files queues one message per servicer (1 s delay), whatever
waits in the queue: a message left by another transaction may be read, with the dirty log, before
this one commits (M3b-1 review round 1, DBC-1). One run per servicer at a time (`summarize`). A run
first drops its servicer's other unread messages (committed, so their marks are in the log it
reads next: a burst is computed once), then reads up to `CHUNK` dirty files with their marks (one
keyed scan, `private.engine_summary_dirty_chunk`; plain reads: no lock), loads and replays them,
and writes every summary through `private.engine_summary_write`, which keeps a later run's summary
and deletes exactly the marks it computed from (a file marked meanwhile stays dirty and is computed
again). Marking is a log (`private.engine_summary_dirty`): no marking ever waits for another
transaction, and the job never takes the allocation lock nor a file's. Idempotent: a message
handled twice writes the same figures; a run that finds nothing dirty returns at once. More dirty
files than a chunk: it queues the next message itself.

A summary is final only for a validated version activated for the servicer and a file « ok »; a
version TO VALIDATE gives an indicative figure, never a balance owed (the page says so).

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
from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import date
from typing import Any
from uuid import UUID

import psycopg
from psycopg.types.json import Jsonb

from collectoo_worker import engine_db
from collectoo_worker.engine import value_dates
from collectoo_worker.engine.facts import Facts
from collectoo_worker.engine.packs import COMPONENTS
from collectoo_worker.engine.rates import RateBook
from collectoo_worker.engine.replay import ENGINE_VERSION, NoticesRead, Replay, Status, replay

Conn = psycopg.Connection[Any]
CHUNK = 2000
#: a file's state, the worst first (design §5.4)
STATES = ("blocked", "hors_calcul", "provisional")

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


# -- engine.summary (M3b-1) ------------------------------------------------------------------------


#: An interest stream that starts at a mise en demeure bears nothing while none is recorded with its
#: document (`notice_missing`), none recorded was received after the item was due and one recorded
#: has no receipt date (`notice_without_receipt`), or every one recorded was received on or before
#: the item's due date (`notice_before_due_date`) — rules.first_day reads every recorded notice,
#: never the tape's (M3b-2 review round 1, ENG-1; review round 2 corrected this comment); C. civ.
#: 1231-6 « […] à compter de la mise en demeure. »; OQ-102. That is the
#: computation, not a gap in it (design §17 row M3b-2 « no notice or no receipt proof → 0 with the
#: reason »): the summary writes the reason as a note of the item and component and shows the
#: figures. Every other blocked status blocks.
NOTICE_REASONS = frozenset({"notice_missing", "notice_without_receipt", "notice_before_due_date"})


def _bears_nothing(s: Status) -> bool:
    return (
        s.state == "blocked"
        and s.reason in NOTICE_REASONS
        and COMPONENTS.get(s.component or "") == "interest"
    )


def _status(loaded: engine_db.Loaded, result: Replay | None) -> tuple[str, list[dict[str, Any]]]:
    reasons: list[dict[str, Any]] = [
        {
            k: v
            for k, v in (
                ("state", "blocked"),
                ("reason", b.reason),
                ("item_id", b.item_id),
                ("detail", b.detail),
            )
            if v
        }
        for b in loaded.blocked
    ]
    if result is not None:
        if not result.computable and not any(s.state == "blocked" for s in result.statuses):
            reasons.append({"state": "blocked", "reason": "not_computable"})
        for s in result.statuses:
            if _bears_nothing(s):
                continue
            reasons.append(
                {
                    k: v
                    for k, v in (
                        ("state", s.state),
                        ("reason", s.reason),
                        ("item_id", s.item_id),
                        ("component", s.component),
                        ("since", None if s.since is None else s.since.isoformat()),
                        ("detail", s.detail),
                    )
                    if v
                }
            )
    reasons.sort(key=lambda r: STATES.index(r["state"]) if r["state"] in STATES else len(STATES))
    status = next((s for s in STATES if any(r["state"] == s for r in reasons)), "ok")
    return status, reasons


def summary_row(
    loaded: engine_db.Loaded,
    result: Replay | None,
    *,
    as_of: date,
    stamp: int,
    states: dict[str, tuple[str, date, int]],
) -> dict[str, Any]:
    """One file's row for `private.engine_summary_write` (amounts integer minor units)."""
    status, reasons = _status(loaded, result)
    used = [v for v in (result.pack_version_ids if result is not None else ()) if v in states]
    if not used:
        used = [str(p.version_id) for p in loaded.packs if str(p.version_id) in states][-1:]
    pack_state = None
    if used:
        names = [states[v][0] for v in used]
        pack_state = next(s for s in ("to_validate", "validated", "active") if s in names)
    latest = max(used, key=lambda v: (states[v][1], states[v][2])) if used else None
    ledger = dict(loaded.ledger)
    row: dict[str, Any] = {
        "account_id": loaded.account_id,
        "as_of": as_of.isoformat(),
        "status": status,
        "computable": result is not None and result.computable,
        "pack_version_id": latest,
        "pack_state": pack_state,
        "ledger_principal_minor": ledger.get("principal", 0),
        "ledger_interest_minor": ledger.get("interest", 0),
        "ledger_indemnity_minor": ledger.get("indemnity", 0),
        "ledger_other_minor": ledger.get("other", 0),
        "ledger_total_minor": ledger.get("total", 0),
        "frozen_from": None,
        "reasons": reasons,
        "notes": [],
        "inputs_hash": None,
        "engine_version": ENGINE_VERSION,
        "stamp": stamp,
    }
    if result is None:
        return row
    row["inputs_hash"] = result.inputs_hash
    row["frozen_from"] = None if result.frozen_from is None else result.frozen_from.isoformat()
    row["notes"] = [
        {
            k: v
            for k, v in (
                ("code", n.code),
                ("item_id", n.item_id),
                ("component", n.component),
                ("date", None if n.date is None else n.date.isoformat()),
                ("detail", n.detail),
            )
            if v
        }
        for n in result.notes  # the value-date notes after the replay's own (`value_dates.choose`)
    ]
    # an interest stream without its notice: 0, with the reason (NOTICE_REASONS), after the notes
    row["notes"] += [
        {
            k: v
            for k, v in (("code", s.reason), ("item_id", s.item_id), ("component", s.component))
            if v
        }
        for s in result.statuses
        if _bears_nothing(s)
    ]
    if status in ("ok", "provisional"):
        t = result.totals()
        figures = {
            "principal_minor": t["principal"],
            "interest_minor": t["interest"],
            "indemnity_minor": t["indemnity"],
            "other_minor": t["cost"] + t["unclassified"],
            "total_minor": t["total"],
        }
        row.update(figures)
        row["pending_minor"] = t["total"] - row["ledger_total_minor"]
    return row


def _states(
    conn: Conn, organization_id: str, loaded: Sequence[engine_db.Loaded]
) -> dict[str, tuple[str, date, int]]:
    ids = sorted({str(p.version_id) for x in loaded for p in x.packs})
    return {
        str(r[0]): (str(r[1]), r[2], int(r[3]))
        for r in conn.execute(
            """select v.id, private.rule_pack_state(%s, v.id), v.effective_from, v.revision
               from private.rule_pack_version v where v.id = any(%s::uuid[])""",
            (organization_id, ids),
        ).fetchall()
    }


def _send(conn: Conn, organization_id: str, delay_s: int = 0) -> None:
    """The servicer's next `summary` message, unless one waits unread (the debounce)."""
    conn.execute(
        """select pgmq.send('engine', %s, %s)
           where not exists (select 1 from pgmq.q_engine q
                             where q.read_ct = 0 and q.message ->> 'organization_id' = %s)""",
        (Jsonb({"type": "summary", "organization_id": organization_id}), delay_s, organization_id),
    )


def dirty_chunk(conn: Conn, organization_id: str, chunk: int) -> list[tuple[str, list[int]]]:
    """Up to `chunk` of the servicer's dirty files, each with the stamps of its marks."""
    return [
        (str(r[0]), [int(m) for m in r[1]])
        for r in conn.execute(
            "select account_id, marks from private.engine_summary_dirty_chunk(%s, %s)",
            (organization_id, chunk),
        ).fetchall()
    ]


def summarize(  # noqa: PLR0913 - the job's inputs, the test hooks by keyword
    conn: Conn,
    conninfo: str,
    organization_id: str,
    *,
    mark_all: bool = False,
    after_compute: Callable[[Conn], None] | None = None,
    chunk: int = CHUNK,
    rates: RateBook | None = None,
) -> int:
    """engine.summary for one servicer: up to `chunk` dirty files computed and written (in `conn`'s
    transaction); returns the rows written.

    One run per servicer at a time: a session lock on its own autocommit connection (never in
    `conn`, never a lock a command takes), held while it reads and computes; a message finding a
    run under way queues the next one, 5 s later. That connection also takes the run's stamp, a
    value of the marks' sequence taken after the previous run's (a later run's summary is never
    overwritten by an earlier one), and marks every open file first with `mark_all` (a full
    rebuild). `conn` reads the dirty marks and the facts with plain reads and writes only the
    summaries and the marks they computed from, in its last statement."""
    key = f"engine-summary:{organization_id}"
    with psycopg.connect(conninfo, autocommit=True) as own:
        got = own.execute("select pg_try_advisory_lock(hashtext(%s))", (key,)).fetchone()
        if got is None or not got[0]:
            _send(conn, organization_id, 5)
            return 0
        if mark_all:
            own.execute(
                """insert into private.engine_summary_dirty (stamp, account_id, organization_id)
                   select nextval('private.engine_summary_stamp'), a.id, a.organization_id
                   from public.account a
                   where a.organization_id = %s and a.status <> 'staged'
                     and a.status not like 'closed%%'""",
                (organization_id,),
            )
        taken = own.execute("select nextval('private.engine_summary_stamp')").fetchone()
        assert taken is not None  # noqa: S101 - nextval returns one row
        stamp = int(taken[0])
        # the servicer's other waiting messages, on the run's own connection (the job's transaction
        # keeps no lock but its reads' and its final write's): committed, so their marks are in the
        # log read next; this message stays until the job commits (a failed run is retried)
        own.execute(
            """delete from pgmq.q_engine q
               where q.read_ct = 0 and q.message ->> 'organization_id' = %s""",
            (organization_id,),
        )
        dirty = dirty_chunk(conn, organization_id, chunk)
        if not dirty:
            return 0
        row = conn.execute("select private.paris_today()").fetchone()
        assert row is not None  # noqa: S101 - a function call returns one row
        today: date = row[0]
        loaded = engine_db.load(conn, [d[0] for d in dirty], as_of=today)
        book = rates if rates is not None else engine_db.book(conn)
        states = _states(conn, organization_id, list(loaded.values()))
        rows = []
        for account, marks in dirty:
            x = loaded.get(account)
            if x is None:
                continue  # not a file any more: its marks wait for nothing
            result = None
            if not x.blocked and x.facts is not None:
                try:
                    result = _replay(x, book, today)
                except ValueError as e:  # facts the engine refuses (facts.check): this file only
                    x = replace(x, blocked=(engine_db.Block("facts_refused", str(e)[:500]),))
            r = summary_row(x, result, as_of=today, stamp=stamp, states=states)
            r["marks"] = marks
            rows.append(r)
        if after_compute is not None:
            after_compute(conn)
        written = conn.execute("select private.engine_summary_write(%s)", (Jsonb(rows),)).fetchone()
        if len(dirty) == chunk:  # more to do: the next chunk
            _send(conn, organization_id)
    return int(written[0]) if written is not None else 0


def _replay(loaded: engine_db.Loaded, book: RateBook, today: date) -> Replay:
    """The file through today: at its booking dates, or each bank payment counted before its
    booking date at its value date when that reading claims no more today, the calculation date
    (M3b-1 follow-up review rounds 5 and 6, `value_dates.choose`: replayed twice only then, its
    notices read once)."""
    assert loaded.facts is not None  # noqa: S101 - the caller checked it
    notices = NoticesRead()

    def run(facts: Facts) -> Replay:
        return replay(facts, loaded.packs, book, through=today, notices=notices)

    return value_dates.choose(loaded.facts, loaded.earlier, loaded.moved, run).result


def make_handler(conninfo: str) -> Callable[[dict[str, Any], Conn], None]:
    def handle(payload: dict[str, Any], conn: Conn) -> None:
        if payload.get("type") != "summary":
            raise ValueError(f"unknown engine job type: {payload.get('type')!r}")
        summarize(conn, conninfo, str(payload["organization_id"]))

    return handle
