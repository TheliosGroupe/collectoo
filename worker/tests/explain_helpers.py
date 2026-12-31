"""What a statement did, read from its plan (ARCHITECTURE §4; ADR-0014 « M2c-6b-1 review fixes »):
auto_explain's JSON plans of every statement a call runs, nested ones included (row counts and
buffers, no timing), and what each plan node handled. Deterministic — rows and pages, whatever the
cache. Needs `make up` (the local stack's superuser: auto_explain's settings are its own)."""

import json
import re
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

import psycopg
from integration_helpers import DB
from psycopg.conninfo import make_conninfo

# The local stack's superuser (Supabase CLI default, as the CI workflow uses it).
ADMIN = make_conninfo(DB, user="supabase_admin")


@contextmanager
def explained(
    conn: psycopg.Connection[Any],
    min_duration_ms: int = 0,
    into: list[dict[str, Any]] | None = None,
) -> Iterator[list[dict[str, Any]]]:
    """Every statement `conn` runs meanwhile, nested ones included, longer than `min_duration_ms`:
    its plan under EXPLAIN ANALYZE without timing, with buffers — the list filled as each
    statement ends ({"Query Text", "Plan", "Context"}: the last says which function ran it, see
    `caller`). `conn` is a superuser's, entered and left with its
    own role (the caller may `set role postgres` meanwhile: the worker's role, owner of the
    functions and of the temporary tables they write). Off again afterwards. `into`: the list to
    fill (a new one by default)."""
    plans: list[dict[str, Any]] = [] if into is None else into

    def collect(d: psycopg.errors.Diagnostic) -> None:
        msg = d.message_primary or ""
        if "plan:" in msg:
            plans.append({**json.loads(msg.split("plan:", 1)[1]), "Context": d.context or ""})

    conn.add_notice_handler(collect)
    for setting in (
        "load 'auto_explain'",
        f"set auto_explain.log_min_duration = {int(min_duration_ms)}",
        "set auto_explain.log_analyze = on",
        "set auto_explain.log_timing = off",
        "set auto_explain.log_buffers = on",
        "set auto_explain.log_format = 'json'",
        "set auto_explain.log_nested_statements = on",
        # to this session only: in the server's log too, one reads test fills the disk (gigabytes)
        "set log_min_messages = fatal",
        "set client_min_messages = log",
    ):
        conn.execute(setting)
    try:
        yield plans
    finally:
        failed = conn.info.transaction_status == psycopg.pq.TransactionStatus.INERROR
        for setting in (
            ()
            if failed
            else (  # (a failed transaction: rolled back by the caller)
                "set client_min_messages = notice",
                "reset log_min_messages",
                "reset auto_explain.log_min_duration",
                "reset auto_explain.log_analyze",
                "reset auto_explain.log_nested_statements",
            )
        ):
            conn.execute(setting)
        conn.remove_notice_handler(collect)


def work(node: dict[str, Any]) -> int:
    """The rows a plan node and its children handled: those each node returned, and those its
    filters, join filters and rechecks threw away (a table read whole, or rows compared n²)."""
    loops = int(node.get("Actual Loops", 1))
    n = loops * (
        int(node.get("Actual Rows", 0))
        + int(node.get("Rows Removed by Filter", 0))
        + int(node.get("Rows Removed by Join Filter", 0))
        + int(node.get("Rows Removed by Index Recheck", 0))
    )
    return n + sum(work(c) for c in node.get("Plans", []))


# The nodes that read a stored table by themselves; a bitmap's reads are its index scans' (the
# entries returned), its heap scan's the rows those led to
SCANS = ("Seq Scan", "Index Scan", "Index Only Scan", "Bitmap Index Scan", "Tid Scan")
BITMAP = ("Bitmap Index Scan", "BitmapAnd", "BitmapOr")


@dataclass(frozen=True)
class Scan:
    """What one node of an executed plan read of a stored table."""

    kind: str  # its node type
    table: str  # its name, no schema (a plan gives none)
    index: str | None  # the index it went through; None: the table itself, or a bitmap's heap scan
    loops: int  # the times it ran
    entries: int  # what it returned and its filter or recheck threw away (0: a bitmap's heap scan)
    rows: int  # of them, the rows the table's heap gave
    pages: int  # the pages it hit or read, its index's included


def scans_of(plan: dict[str, Any]) -> Iterator[Scan]:
    """The scans of stored tables in one logged plan, those that never ran included (0 loops)."""

    def blocks(node: dict[str, Any]) -> int:
        return int(node.get("Shared Hit Blocks", 0)) + int(node.get("Shared Read Blocks", 0))

    def visit(node: dict[str, Any], heap: str) -> Iterator[Scan]:
        kind, children = str(node.get("Node Type")), node.get("Plans", [])
        if kind == "Bitmap Heap Scan":
            heap = str(node.get("Relation Name"))
        if kind in SCANS or kind == "Bitmap Heap Scan":
            n = work({k: v for k, v in node.items() if k != "Plans"})
            # a node's buffers include its children's: taken off, but for the bitmap a heap scan
            # reads by; the bitmap's index scans then count none
            pages = blocks(node) - sum(
                blocks(c) for c in children if c.get("Node Type") not in BITMAP
            )
            yield Scan(
                kind=kind,
                table=heap if kind.startswith("Bitmap") else str(node.get("Relation Name", "")),
                index=node.get("Index Name"),
                loops=int(node.get("Actual Loops", 0)),
                entries=0 if kind == "Bitmap Heap Scan" else n,
                rows={
                    "Bitmap Index Scan": 0,
                    # (the heap is also visited for entries whose row the scan does not see)
                    "Index Only Scan": min(int(node.get("Heap Fetches", 0)), n),
                }.get(kind, n),
                pages=0 if kind == "Bitmap Index Scan" else max(pages, 0),
            )
        for child in children:
            yield from visit(child, heap)

    yield from visit(plan["Plan"], "")


def rows_read(plans: list[dict[str, Any]], tables: Iterable[str]) -> dict[str, int]:
    """The rows the executed plans read of each of `tables` (« schema.x », its schema dropped in
    the answer): what every scan of it returned and what the scan's filter or recheck threw away,
    times its loops (a plan gives the average per loop, rounded: a probe that seldom finds a row
    counts for none). Only what ran is counted. pg_stat_xact_*'s counters also hold what planning
    reads: to price a condition or a join at the end of a column's histogram, the planner reads the
    end of an index led by that column, through up to 100 heap pages of rows no longer visible
    (rolled-back tests'), each time a statement is planned."""
    names = {t.rsplit(".", 1)[-1] for t in tables}
    read: dict[str, int] = {}
    for plan in plans:
        for scan in scans_of(plan):
            if scan.table in names:
                read[scan.table] = read.get(scan.table, 0) + scan.entries
    return read


_CALLER = re.compile(r"PL/pgSQL function (?:private|public)\.(\w+)\(")


def caller(plan: dict[str, Any]) -> str:
    """Who ran a logged statement: the PL/pgSQL function it is written in (its name, no schema),
    « foreign key » for PostgreSQL's own check of one, or « » for a statement of the test's."""
    if str(plan.get("Query Text", "")).startswith("SELECT 1 FROM ONLY"):
        return "foreign key"
    found = _CALLER.search(str(plan.get("Context", "")))
    return found.group(1) if found else ""


class Reads(dict[str, int]):
    """What `counted` counted: the rows read of each table, and `pages`, the pages read of it and of
    its indexes (an index read whole for a row or two shows by them only)."""

    def __init__(self) -> None:
        super().__init__()
        self.pages: dict[str, int] = {}


@contextmanager
def as_role(conn: psycopg.Connection[Any], role: str | None) -> Iterator[None]:
    """The statements run as `role` meanwhile (none: as the connection's own)."""
    if role is not None:
        conn.execute(f"set role {role}")
    yield
    if role is not None:
        conn.execute("reset role")


class Folded(list[dict[str, Any]]):
    """A list for `explained` that hands each plan's scans to `scanned` as it is logged and keeps no
    plan: a job logs one per statement it runs, nested ones included (tens of thousands)."""

    def __init__(self, scanned: Callable[[Scan], None]) -> None:
        super().__init__()
        self.scanned = scanned
        self.logged = 0

    def append(self, plan: dict[str, Any]) -> None:
        self.logged += 1
        for scan in scans_of(plan):
            self.scanned(scan)


@contextmanager
def counted(
    conn: psycopg.Connection[Any], tables: Iterable[str], role: str | None = None
) -> Iterator[Reads]:
    """The rows (as rows_read) and the pages the plans executed meanwhile read of each of `tables`,
    known at the end; a table is named as given, « public. » dropped, and left out when nothing was
    read of it. `conn` as in `explained`; its statements run as `role` meanwhile, if given. Fails if
    no plan was logged: every bound would hold."""
    shown = {t.rsplit(".", 1)[-1]: t.removeprefix("public.") for t in tables}
    reads = Reads()

    def add(scan: Scan) -> None:
        name = shown.get(scan.table)
        if name is None:
            return
        if scan.entries:
            reads[name] = reads.get(name, 0) + scan.entries
        if scan.pages:
            reads.pages[name] = reads.pages.get(name, 0) + scan.pages

    plans = Folded(add)
    with explained(conn, into=plans), as_role(conn, role):
        yield reads
    assert plans.logged, "auto_explain logged nothing"


def temp_blocks(node: dict[str, Any]) -> int:
    """The temporary-file blocks a plan node and its children wrote (a sort or a hash that did not
    fit in work_mem: 392 MB for one batch line of 5,000 members, review round 2's P1)."""
    return int(node.get("Temp Written Blocks", 0)) + sum(
        temp_blocks(c) for c in node.get("Plans", [])
    )


def statement(plan: dict[str, Any]) -> str:
    """The statement's first words (its text squeezed to one line), to name it in a message."""
    return " ".join(str(plan.get("Query Text", "")).split())[:90]
