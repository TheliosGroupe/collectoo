"""Rows read per table in the current transaction, as the reads tests and the volume rows bound
them (M2c-7f-2, CI round 3 of PR #53; ADR-0014 « M2c-7f-2 — CI round 3 (PR #53) »). Counters
of the transaction's own scans, not times: the same whatever the cache or the runner.

Per table: the rows its heap gave (sequential reads + index fetches, pg_stat_xact_user_tables),
the entries its indexes returned (PostgreSQL 17 has no per-index view of a transaction's
counters: each index's pg_stat_get_xact_tuples_returned, the view's idx_tup_read, summed), its
scans (sequential + index) and its heap pages.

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
  transaction). Not held for a tiny table (its scans are)."""

from dataclasses import dataclass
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
       (pg_relation_size(t.relid) / 8192)::bigint
from pg_stat_xact_user_tables t
where coalesce(t.seq_scan, 0) + coalesce(t.idx_scan, 0) > 0
"""


@dataclass(frozen=True)
class TableReads:
    rows: int  # rows its heap gave: sequential reads + index fetches
    entries: int  # sequential reads + its indexes' entries returned (index-only, bitmap included)
    scans: int  # sequential and index scans
    pages: int  # its heap pages when read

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

    def over(self, bound: int, scans_bound: int) -> list[tuple[str, int, int]]:
        """Its counts beyond a bound (its work), ENTRY_VERSIONS x that bound (its entries, unless it
        is tiny) and a scans' bound: (what was counted, it, its bound)."""
        checks = [("scans" if self.tiny else "rows", self.work, bound)]
        if not self.tiny:
            checks.append(("index entries", self.entries, ENTRY_VERSIONS * bound))
        checks.append(("all scans", self.scans, scans_bound))
        return [c for c in checks if c[1] > c[2]]


def table_reads(conn: psycopg.Connection[Any]) -> dict[str, TableReads]:
    """This transaction's reads so far, per table it scanned (its pages now)."""
    return {
        str(r[0]): TableReads(int(r[1]), int(r[2]), int(r[3]), int(r[4]))
        for r in conn.execute(_COUNTERS).fetchall()
    }


def reads_since(
    conn: psycopg.Connection[Any], before: dict[str, TableReads]
) -> dict[str, TableReads]:
    """This transaction's reads since `before` (table_reads earlier in it), per table it scanned
    since; its pages now."""
    out = {}
    for table, now in table_reads(conn).items():
        was = before.get(table, TableReads(0, 0, 0, now.pages))
        delta = TableReads(
            now.rows - was.rows, now.entries - was.entries, now.scans - was.scans, now.pages
        )
        if delta.scans:
            out[table] = delta
    return out
