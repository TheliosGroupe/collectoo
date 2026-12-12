"""Rows read per table by the plans that ran, as the reads tests and the volume rows bound them
(M2c-7f-2, CI rounds 3 and 4 of PR #53; ADR-0014 « M2c-7f-2 — CI round 3 (PR #53) », « CI round
4 »). Counts, not times: the same whatever the cache or the runner. The rows and entries are read
from the executed plans (explain_helpers.explained), not from pg_stat_xact_*: those counters also
hold what planning reads, through the rows rolled-back tests left (M3b-1 follow-up;
explain_helpers.rows_read).

Per table: the rows its heap gave (sequential reads + index fetches), the entries its indexes
returned (index-only and bitmap scans included), its scans (sequential + index) and its heap
pages; apart, its sequential scans and their rows, and each index's own scans, entries and heap
rows. An index's scans are the fewer of two counts, each at least the probes made: its nodes'
loops, which also hold the loops whose key is null (the index is not read: 53,748 of row 5's
prepare), and pg_stat_get_xact_numscans, which also holds planning's (one or two per plan, whatever
the rows left).

- Its `work`, what a bound holds: its rows; or, for a table of at most TINY_PAGES heap pages, its
  scans. A foreign-key check (PostgreSQL's own query, by the referenced key) probes such a table's
  index, or reads its few pages whole once it is analysed, as the planner prices them: one visit
  either way, which its rows would count as the table's whole content per check (row 5: the
  11-row commission_invoice read 99,896 times, 1,098,892 rows, at no cost in time).
- Its `entries`, held at ENTRY_VERSIONS times the same bound: an index-only scan returns entries
  and fetches no row (round 2's verifier's mutant read 2,049,934 entries of one index, unseen by
  the rows); the factor was set on pg_stat_xact's counts, where an entry also led to each version
  of its row no vacuum had reclaimed yet (measured: 2.07 x the rows, a payment matched then
  allocated; a plan shows none of these versions). Not held for a tiny table (its scans are).
- (CI round 4) `whole`: a bound may let a table be read whole by at most that many sequential
  scans — the planner's choice when the job wants most of the table (row 5's prepare: every
  account of the servicer, the only servicer of the world) — their rows then counted apart: they
  grow with the stack (another servicer's accounts), the scans may not. Its rows and entries
  through its indexes stay bounded as before.
- (CI round 4) `indexes`: a bound may hold one index on its own terms (its entries at
  ENTRY_VERSIONS x its bound, its scans): the key only some path reads — row 5's advances'
  reversal probe (ledger_entry_reversed_once_uq), where the table's bound, per item, would hide a
  2 x regression of the advances' few probes.
- (row 5 tightened, M2c-7f-3, N1) `whole_keyed`: once a table allowed `whole` scans was read whole
  (at least one sequential scan), what its indexes gave beside — their rows, entries and scans —
  is held at that constant, per call: the whole read already holds every row the job wants, so a
  key probe per item beside it (row 5's prepare: public.account, public.ledger_account; about
  50,000 probes within their per-item bounds) is a regression. Not read whole (the planner
  probing the keys instead), the table's per-item bounds hold as before."""

import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from typing import Any

import psycopg
from explain_helpers import Folded, Scan, as_role, explained

# a table of at most this many heap pages: a scan reads it whole for about what an index probe
# costs (random_page_cost 4: an index page and a heap page, about 8 sequential pages)
TINY_PAGES = 8
# the index entries a row read may bring (index-only reads, bitmaps rechecked)
ENTRY_VERSIONS = 3


@dataclass(frozen=True)
class IndexReads:
    scans: int  # its scans
    entries: int  # the entries it returned
    fetched: int  # the heap rows fetched through it (a bitmap's are its heap scan's)


@dataclass(frozen=True)
class TableReads:
    rows: int  # rows its heap gave: sequential reads + index fetches
    entries: int  # sequential reads + its indexes' entries returned (index-only, bitmap included)
    scans: int  # sequential and index scans
    pages: int  # its heap pages when read
    seq_scans: int = 0  # its sequential scans
    seq_rows: int = 0  # the rows they read
    indexes: Mapping[str, IndexReads] = field(default_factory=dict)  # per index (its name)

    @property
    def read(self) -> int:
        """Its rows or its entries, the larger."""
        return max(self.rows, self.entries)

    @property
    def tiny(self) -> bool:
        return self.pages <= TINY_PAGES

    @property
    def work(self) -> int:
        """What its bound holds: its scans when the table is tiny, else its rows."""
        return self.scans if self.tiny else self.rows

    def index(self, name: str) -> IndexReads:
        return self.indexes.get(name, IndexReads(0, 0, 0))

    def over(
        self,
        bound: int,
        scans_bound: int,
        whole: int = 0,
        indexes: Mapping[str, tuple[int, int]] | None = None,
        whole_keyed: int | None = None,
    ) -> list[tuple[str, int, int]]:
        """Its counts beyond a bound (its work), ENTRY_VERSIONS x that bound (its entries, unless it
        is tiny) and a scans' bound: (what was counted, it, its bound). `whole`: at most that many
        sequential scans, their rows counted apart (not in its work, nor its entries). `indexes`:
        per index named, (its bound, its scans' bound): its entries at ENTRY_VERSIONS x the first,
        its scans at the second. `whole_keyed` (with `whole`): once it was read whole, its index
        rows, entries and scans at most that, each."""
        apart = self.seq_rows if whole else 0
        work = self.scans if self.tiny else self.rows - apart
        checks = [("scans" if self.tiny else "rows", work, bound)]
        if not self.tiny:
            checks.append(("index entries", self.entries - apart, ENTRY_VERSIONS * bound))
        checks.append(("all scans", self.scans, scans_bound))
        if whole:
            checks.append(("whole-table scans", self.seq_scans, whole))
            if whole_keyed is not None and self.seq_scans:
                checks.append(("index rows beside the whole read", self.rows - apart, whole_keyed))
                checks.append(
                    ("index entries beside the whole read", self.entries - apart, whole_keyed)
                )
                checks.append(
                    ("index scans beside the whole read", self.scans - self.seq_scans, whole_keyed)
                )
        for name, (b, sb) in (indexes or {}).items():
            ix = self.index(name)
            checks.append((f"{name} entries", ix.entries, ENTRY_VERSIONS * b))
            checks.append((f"{name} scans", ix.scans, sb))
        return [c for c in checks if c[1] > c[2]]


class _Table:
    """One table's scans, added up."""

    def __init__(self) -> None:
        self.rows = self.entries = self.seq_scans = self.seq_rows = 0
        self.indexes: dict[str, IndexReads] = {}

    def add(self, scan: Scan) -> None:
        self.rows += scan.rows
        self.entries += scan.entries
        if scan.index is not None:
            was = self.indexes.get(scan.index, IndexReads(0, 0, 0))
            self.indexes[scan.index] = IndexReads(
                was.scans + scan.loops, was.entries + scan.entries, was.fetched + scan.rows
            )
        elif scan.kind == "Seq Scan":
            self.seq_scans += scan.loops
            self.seq_rows += scan.rows


class Tally:
    """The scans of executed plans, added up per table."""

    def __init__(self) -> None:
        self.tables: dict[str, _Table] = {}

    def add(self, scan: Scan) -> None:
        if scan.loops:
            self.tables.setdefault(scan.table, _Table()).add(scan)

    def per_table(
        self, conn: psycopg.Connection[Any], probes: Mapping[str, int] | None = None
    ) -> dict[str, TableReads]:
        """Per user table (« schema.table »: a plan gives no schema), its pages now; `probes`: the
        scans of the stored tables' indexes by the other count (_index_scans), the fewer kept."""
        for t in self.tables.values():
            for name in t.indexes.keys() & (probes or {}).keys():
                ix = t.indexes[name]
                t.indexes[name] = replace(ix, scans=min(ix.scans, (probes or {})[name]))
        return {
            f"{schema}.{table}": TableReads(
                (t := self.tables[str(table)]).rows, t.entries,
                t.seq_scans + sum(ix.scans for ix in t.indexes.values()), int(pages),
                t.seq_scans, t.seq_rows, t.indexes,
            )
            for schema, table, pages in conn.execute(
                """select n.nspname, c.relname, pg_relation_size(c.oid) / 8192
                   from pg_class c join pg_namespace n on n.oid = c.relnamespace
                   where c.relname = any(%s) and c.relkind in ('r', 'p', 'm')
                     and n.nspname not in ('pg_catalog', 'information_schema', 'pg_toast')
                     and (n.nspname !~ '^pg_temp_' or n.oid = pg_my_temp_schema())""",
                (list(self.tables),),
            ).fetchall()
        }  # fmt: skip


def _index_scans(conn: psycopg.Connection[Any]) -> dict[str, int]:
    """This transaction's scans so far of each index of a stored table (not a temporary one's)."""
    return {
        str(name): int(scans)
        for name, scans in conn.execute(
            """select c.relname, pg_stat_get_xact_numscans(i.indexrelid)
               from pg_index i join pg_class c on c.oid = i.indexrelid
               where c.relpersistence = 'p'"""
        ).fetchall()
    }


@contextmanager
def table_reads(
    conn: psycopg.Connection[Any], role: str | None = None
) -> Iterator[dict[str, TableReads]]:
    """What the plans executed meanwhile read, per user table they scanned (« schema.table », its
    pages at the end); filled at the end. `conn` and `role` as in explain_helpers.counted. Fails if
    no plan was logged: every bound would hold."""
    tally, reads = Tally(), dict[str, TableReads]()
    plans, before = Folded(tally.add), _index_scans(conn)
    with explained(conn, into=plans), as_role(conn, role):
        yield reads
    assert plans.logged, "auto_explain logged nothing"
    probes = {name: n - before.get(name, 0) for name, n in _index_scans(conn).items()}
    reads.update(tally.per_table(conn, probes))


def timed_then_read[T](
    conn: psycopg.Connection[Any], run: Callable[[], T], role: str | None = None
) -> tuple[T, float, dict[str, TableReads]]:
    """`run` timed (seconds) and undone, then run again, its plans' reads counted (table_reads):
    counting slows a job, so its time is the first run's; both start from the same rows. What the
    second returned is kept, and what it wrote."""
    with conn.transaction(force_rollback=True), as_role(conn, role):
        started = time.monotonic()
        run()
        elapsed = time.monotonic() - started
    with table_reads(conn, role) as reads:
        value = run()
    return value, elapsed, reads
