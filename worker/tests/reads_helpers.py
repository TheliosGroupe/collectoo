"""Rows read per table in the current transaction, as the reads tests and the volume rows bound
them (M2c-7f-2, CI rounds 3 and 4 of PR #53; ADR-0014 « M2c-7f-2 — CI round 3 (PR #53) », « CI
round 4 »). Counters of the transaction's own scans, not times: the same whatever the cache or
the runner — of this backend's scans only: a parallel worker's reads are not in them, so a job
whose reads are bounded runs with parallel query off (row 5: SERIAL).

Per table: the rows its heap gave (sequential reads + index fetches, pg_stat_xact_user_tables),
the entries its indexes returned (PostgreSQL 17 has no per-index view of a transaction's
counters: each index's pg_stat_get_xact_tuples_returned, the view's idx_tup_read, summed), its
scans (sequential + index) and its heap pages; apart, its sequential scans and their rows, and
each index's own scans, entries and fetches (pg_stat_get_xact_numscans and the two others, by
the index: what pg_stat_xact_user_tables sums).

- Its `work`, what a bound holds: its rows; or, for a table of at most TINY_PAGES heap pages, its
  scans. A foreign-key check (PostgreSQL's own query, by the referenced key) probes such a table's
  index, or reads its few pages whole once it is analysed, as the planner prices them: one visit
  either way, which its rows would count as the table's whole content per check (row 5: the
  11-row commission_invoice read 99,896 times, 1,098,892 rows, at no cost in time).
- Its `entries`, held at ENTRY_VERSIONS times the same bound: an index-only scan returns entries
  and fetches no row (round 2's verifier's mutant read 2,049,934 entries of one index, unseen by
  the rows); but an entry also leads to a version of its row no vacuum has reclaimed yet (an
  update that is not HOT adds an entry to every index), so the entries of the rows a job reads
  depend on when autovacuum last ran: up to one or two versions more per row (measured: 2.07 x
  the rows, a payment matched then allocated; 2 x, a run or a pending line updated in the same
  transaction). Not held for a tiny table (its scans are).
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

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

import psycopg

# a table of at most this many heap pages: a scan reads it whole for about what an index probe
# costs (random_page_cost 4: an index page and a heap page, about 8 sequential pages)
TINY_PAGES = 8
# the index entries a row read may bring: its own and two earlier versions not yet vacuumed
ENTRY_VERSIONS = 3

_COUNTERS = """
select t.schemaname || '.' || t.relname,
       coalesce(t.seq_tup_read, 0) + coalesce(t.idx_tup_fetch, 0),
       coalesce(t.seq_tup_read, 0)
       + coalesce((select sum(pg_stat_get_xact_tuples_returned(i.indexrelid)) from pg_index i
                   where i.indrelid = t.relid), 0),
       coalesce(t.seq_scan, 0) + coalesce(t.idx_scan, 0),
       (pg_relation_size(t.relid) / 8192)::bigint,
       coalesce(t.seq_scan, 0),
       coalesce(t.seq_tup_read, 0)
from pg_stat_xact_user_tables t
where coalesce(t.seq_scan, 0) + coalesce(t.idx_scan, 0) > 0
"""
_INDEX_COUNTERS = """
select t.schemaname || '.' || t.relname, c.relname, pg_stat_get_xact_numscans(i.indexrelid),
       pg_stat_get_xact_tuples_returned(i.indexrelid), pg_stat_get_xact_tuples_fetched(i.indexrelid)
from pg_stat_xact_user_tables t
join pg_index i on i.indrelid = t.relid
join pg_class c on c.oid = i.indexrelid
where coalesce(t.idx_scan, 0) > 0 and pg_stat_get_xact_numscans(i.indexrelid) > 0
"""


@dataclass(frozen=True)
class IndexReads:
    scans: int  # its scans
    entries: int  # the entries it returned
    fetched: int  # the heap rows fetched through it (simple index scans)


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


def table_reads(conn: psycopg.Connection[Any]) -> dict[str, TableReads]:
    """This transaction's reads so far, per table it scanned (its pages now)."""
    indexes: dict[str, dict[str, IndexReads]] = {}
    for r in conn.execute(_INDEX_COUNTERS).fetchall():
        indexes.setdefault(str(r[0]), {})[str(r[1])] = IndexReads(int(r[2]), int(r[3]), int(r[4]))
    return {
        str(r[0]): TableReads(
            int(r[1]), int(r[2]), int(r[3]), int(r[4]), int(r[5]), int(r[6]),
            indexes.get(str(r[0]), {}),
        )
        for r in conn.execute(_COUNTERS).fetchall()
    }  # fmt: skip


def reads_since(
    conn: psycopg.Connection[Any], before: dict[str, TableReads]
) -> dict[str, TableReads]:
    """This transaction's reads since `before` (table_reads earlier in it), per table it scanned
    since; its pages now."""
    out = {}
    for table, now in table_reads(conn).items():
        was = before.get(table, TableReads(0, 0, 0, now.pages))
        idx = {}
        for name, ix in now.indexes.items():
            w = was.index(name)
            if ix.scans - w.scans:
                idx[name] = IndexReads(
                    ix.scans - w.scans, ix.entries - w.entries, ix.fetched - w.fetched
                )
        delta = TableReads(
            now.rows - was.rows,
            now.entries - was.entries,
            now.scans - was.scans,
            now.pages,
            now.seq_scans - was.seq_scans,
            now.seq_rows - was.seq_rows,
            idx,
        )
        if delta.scans:
            out[table] = delta
    return out
