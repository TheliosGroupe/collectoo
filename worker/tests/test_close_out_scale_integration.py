"""M2c-7f-2 — the 50k close-out volume run (needs `make up`; plan docs/design/m2c-7-plan.md §8.3,
docs/design/m2c-7f-plan.md §3 V1-V3). Each row of §8.3 is asserted with its bound, then measured
in docs/benchmarks/remittances.md. Its own CI job (`scale-closeout`, founder Q2 (a)): on pushes
to main and on dispatch, never on pull requests.

The world. One servicer, one client, 50,000 files boarded from the synthetic EU loan tape (as the
M2-08 and M2c-4 scale files), its mandate with a netting clause and a claw-back clause. The
statistics are the state CI meets: a reset, then the imports; before the measured steps of rows 1,
2, 4 and 5 (the claw-back run's prepare and approval, its booking) the statistics of the tables 7a's
reads use (FROZEN) are forgotten and kept so (autovacuum off on them meanwhile), as the 6a/6b files
do. (Review round 1, VC-4) Rows 6 and 7 and V3 run on the statistics the history left (analysed by
autovacuum as it goes), and row 8 on scale-payouts' own plant (its five tables forgotten, not
ledger_account): their reads under stale statistics are the db job's reads tests'
(test_client_payment_reads_integration, test_close_out_fixes_reads_integration: the pooled lookup
under three planted states). The cancellation-after-download switch stays off: nothing here writes
it.

- History: RUNS (10) collections of every file (a statement paying each file by its RF, imported,
  matched and allocated through the payments queue), each remitted in a 50k-line run requested,
  prepared and approved through the jobs, its payout filed, downloaded, debited on a statement and
  booked by the debit job (`book_payout`, the real path). Debited on the collections' last day:
  each run is booked days before today.
- The day (rows 1, 2, 4): a statement of DAY (1,000, 2 %) full returns of payments of the first
  booked run, imported; the debit job's first message (the M2b pass) reverses each allocation and
  covers each reversal (an advance of the servicer, `cover_remitted_reversals`). Row 4 compares
  the night with 1 and with RUNS booked runs: the same day measured twice, each time in one
  transaction rolled back (the import, the debit chunk, the nightly's passes), after the first run
  and after the last — so both nights read the same 1,000 reversals and 1,000 covers, and differ
  only by the booked runs. The window of the delta pass (`run_advance_checks`: the reversals,
  bookings and covers since the servicer's last completed check run, less one day of overlap)
  needs that run a day after the history; the measuring transaction plants it (a completed
  payment_check_run starting one day after its own start, less a millisecond: payment_check_run has
  no guard; the plant goes with the rollback), so the history lies before the window as days-old
  history would (asserted: the delta pass reads no booked run's lines). Then the day is
  imported again and debited for real (the queue's jobs).
- Row 6: one `record_client_payment` per cover of the day (1,000), each naming its advance with
  its proof and designation, timed one by one.
- Row 5: OPEN_ADVANCES (1,000) open advances under the claw-back clause — the covers of 800 more
  returns of the second run's payments (debited for real), and 200 `payout_overrun` advances on
  the history's 50k-line runs' payouts, posted as the funds pass posts one (its entry by
  `ledger_post_set`, then its row, as test_remitted_reversal_integration's plant: no product path
  makes 200 overruns on 50k-line runs) and dated at those runs' debits (the oldest); then a new
  collection of every file and the client's run (the claw-back takes the 1,000 advances back,
  oldest first, on the mandate's money): its prepare and approval jobs timed, « Avances » timed
  before its approval; its settlement at its debit (the funds pass's post_run_settlements) timed.
  (CI rounds 2-4 of PR #53) Each job run with parallel query off (SERIAL: its counters then hold
  every row it reads) and its reads within their bounds, on every table (APPROVAL_READS,
  PREPARE_READS: per item, per advance taken back, per call; reads_helpers: index-only scans
  counted, a tiny table by its scans, a whole-table read by its scans, the advances' own keys on
  their own terms; M2c-7f-3, row 5 tightened: a table read whole, its index reads per call;
  ledger_entry's primary key per item and per advance; commission_invoice by the rows the
  approval writes naming an invoice; round 2: a table read for the run by one or two scans, its
  scans per call; commission_invoice_charge by the run's reversed files and earlier charges;
  ledger_entry's other keys per call, the approval's primary key by the rows it writes naming an
  entry: ROW_5_COUNTS), whatever the runner: the deterministic guard, the fine
  one. Its times, the coarse one: at most the plan's figures x CEILING_FACTOR (2, fixed), and at
  most RELATIVE (1.75) x the median, per item, of the last PLAIN_RUNS history runs' own jobs, at
  its items.
- Row 3: before that run's payout is debited, RETURNS_IN_FLIGHT (1,000) of its own lines'
  payments returned (reversed while the run is in flight: nothing to cover yet); at its booking
  the funds pass covers them (`cover_booked_run_reversals`), timed — in the same funds pass.
- Row 7: SERVICERS (100) other servicers, each owing its dedicated account (a bank charge posted
  as the funds pass posts one), the hourly `top_ups` job over them, one message (one
  transaction) each; then again with one servicer's remit lock held by another session.
- Row 8: the 5,000-payout funds pass of `scale-payouts` (test_debit_bookings_scale_integration's
  fixture and batch pass, reused): its time with the at-booking cover and the per-row run check.
- V3: the payout blockers' nested calls (5,000 calls for a client with a death recorded), and
  `ledger_post_set`'s own time in row 8.

Function times come from `pg_stat_xact_user_functions` (track_functions, the superuser's session
running the job as the worker's role); rows read from the executed plans (reads_helpers; row 5's
with the indexes' entries and the scans): deterministic, whatever the cache. A job both timed and
counted is timed first, undone, then run again under auto_explain. CLOSEOUT_* change the sizes (for
a quick local run; the bounds are the plan's at full size)."""

from __future__ import annotations

import json
import logging
import math
import os
import re
import statistics
import threading
import time
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import psycopg
import pytest
from debit_helpers import return_entry
from explain_helpers import ADMIN, as_role, explained, scans_of
from integration_helpers import DB, as_user, one, storage
from psycopg.types.json import Jsonb
from reads_helpers import TableReads, Tally, timed_then_read
from reconciliation_helpers import pay
from remittance_helpers import (
    add_admin,
    book_payout,
    confirm_payout,
    own_account,
    paris_today,
    recent_business_day,
    revalidate_after_date_change,
    run_row,
    staff,
)
from statement_helpers import bank_tenant
from statement_helpers import drain as drain_payments
from stats_helpers import forget_statistics, frozen_statistics
from test_allocation_scale_integration import _files
from test_debit_bookings_scale_integration import _batch_pass, _file_payouts, _statement
from test_matching_scale_integration import _board

from collectoo_worker.jobs.debits import run_process_debits
from collectoo_worker.jobs.payments import import_statement
from collectoo_worker.jobs.payments import make_handler as payments_handler
from collectoo_worker.jobs.payments import record_dead_job as payments_dead
from collectoo_worker.jobs.remittances import make_handler as remittances_handler
from collectoo_worker.jobs.remittances import record_dead_job as remittances_dead
from collectoo_worker.runtime.queue import QueueConsumer
from collectoo_worker.synth.camt053 import make_doc, render_camt053
from collectoo_worker.synth.reconciliation import Credit

pytestmark = pytest.mark.integration
log = logging.getLogger(__name__)

FILES = int(os.environ.get("CLOSEOUT_FILES", "50000"))
RUNS = int(os.environ.get("CLOSEOUT_RUNS", "10"))  # booked 50k-line runs (the history)
DAY = int(os.environ.get("CLOSEOUT_DAY", "1000"))  # the day's returns (2 %), their covers
OPEN_ADVANCES = int(os.environ.get("CLOSEOUT_OPEN_ADVANCES", "1000"))  # row 5's
OVERRUNS = int(os.environ.get("CLOSEOUT_OVERRUNS", "200"))  # of them payout_overrun
RETURNS_IN_FLIGHT = int(os.environ.get("CLOSEOUT_IN_FLIGHT", "1000"))  # row 3's
SERVICERS = int(os.environ.get("CLOSEOUT_SERVICERS", "100"))  # row 7's
PAYOUTS = int(os.environ.get("CLOSEOUT_PAYOUTS", "5000"))  # row 8's (scale-payouts' fixture)
BLOCKER_CALLS = int(os.environ.get("CLOSEOUT_BLOCKER_CALLS", "5000"))  # V3

CLAWBACK_TERMS = {
    "schema": "remittance-1",
    "frequency": "twice_monthly",
    "netting": {"clause_ref": "art. 7.2"},
    "clawback": {"clause_ref": "art. 7.4"},
    "invoice_payment_days": 30,
}
# a collection pays a sixteenth of each file's opening balance (eleven of them: the history's, the
# claw-back run's)
SHARE = 16
# the tables whose statistics each measured step forgets and keeps forgotten: 7a's reads (the
# entries, the runs, their lines, the covers, the bookings, the settlements, the attributions)
FROZEN = (
    "public.ledger_entry",
    "public.remittance_line",
    "public.remittance_run",
    "public.client_advance",
    "public.bank_line_booking",
    "public.bank_transfer",
    "public.commission_settlement",
    "private.unplanned_paid_item",
)

# §8.3 bounds (each the plan's; `x 1.1` where the plan says so)
CHUNK_S = 60.0  # row 1: one debit-job chunk
COVER_S = 2.0  # row 1: the cover statement (cover_remitted_reversals), 1,000 reversals
COVER_READS_PER_REVERSAL = 20  # row 1: rows read per table, per reversal
LG009_S = 0.5  # row 2: the deferred LG009 checks of the 1,000 reversals
BOOKED_COVER_S = 3.0  # row 3: cover_booked_run_reversals at the booking
DELTA_S = 0.5  # row 4: run_advance_checks' delta pass
DELTA_READS_SPREAD = 0.10  # row 4: its reads with 1 and with RUNS booked runs, within 10 %
FULL_S = 8.0  # row 4: the p_full pass
NIGHTLY_INCREASE_S = 2.0  # row 4: the whole nightly, before and after 7a's checks
# row 5: M2c-4's measures of a plain 50k run (the plan's figures; this VM's, then)
M2C4_PREPARE_S = 10.6
M2C4_APPROVAL_S = 6.1
# (CI rounds 3 and 4 of PR #53; ADR-0014 « M2c-7f-2 — CI round 4 (PR #53) », founder question 1)
# row 5's ceilings: the plan's figures times CEILING_FACTOR, fixed: no factor a run computes. A
# coarse guard: every table's reads are the fine one (APPROVAL_READS, PREPARE_READS), so the
# ceilings only need to stay above what CI's runners take for the same reads — CI's one claw-back
# approval took 8.65 s (before round 2's fix), this VM up to 8.26 s for the same reads, and ci.yml
# records 25-50 % between runs of the same tree: 8.65 x 1.4 = 12.1 s. The plan's « x 1.1 » is
# within one VM's noise (round 3: x 1.5, 9.15 s, left CI's 8.65 s at 0.95 of it).
CEILING_FACTOR = 2.0
PREPARE_S = M2C4_PREPARE_S * CEILING_FACTOR  # 21.2 s
APPROVAL_S = M2C4_APPROVAL_S * CEILING_FACTOR  # 12.2 s
# and against the same job's plain runs: at most RELATIVE x the median, per item, of the last
# PLAIN_RUNS history runs' own jobs (the same world, the same runner), at the claw-back run's
# items. RELATIVE a sixth above the noise of one job with the same reads (± 20 %: up to 1.2 / 0.8
# = 1.5 between two runs; the claw-back approval over the plain median per item, measured: at most
# 1.23 on one world; CI run 46201274278's, estimated: 1.48): it only tightens the ceiling (on a
# runner faster than this VM), never loosens it
PLAIN_RUNS = 3
RELATIVE = 1.75
SETTLEMENT_S = 2.0  # row 5: the settlement at the debit (1,000 settlement rows)
ADVANCES_PAGE_S = 0.3  # row 5: « Avances »
CLIENT_PAYMENT_S = 0.2  # row 6: each record_client_payment
TOP_UPS_S = 2.0  # row 7: the job over 100 servicers
FUNDS_PASS_S = 24.0 * 1.1  # row 8
BLOCKERS_S = 8.0  # V3: 5,000 calls, a death recorded
# a few rows a call reads besides its own (the servicer's reference rows, a check run's)
PER_CALL = 100
# (row 5 tightened, M2c-7f-3, N1; ADR-0014 « M2c-7f-3 — row 5 tightened (N1-N3) ») a table row 5's
# prepare reads whole (`whole`): once it was, what its indexes may give beside it, per call — rows,
# entries and scans each (measured: public.ledger_account 2 entries in 2 probes, the planner's own
# look at its key's two ends while it plans the commission basis; public.account none), so a key
# probe per item beside the whole read (about 50,000) trips
WHOLE_KEYED = 20
# (row 5 tightened, round 2; ADR-0014 « M2c-7f-3 — row 5 tightened, round 2 ») a table a job reads
# for the whole run by one or two index scans, its rows per item (the run's pending rows by their
# run, its draft lines, its keys' states): its scans at most this, per call (measured: 1 or 2 in
# every statistics state), so one more probe per item beside the bulk read (53,748, finding
# nothing) trips, where the scans' bound at the rows' per-item rate (59,223 to 123,721) hid it
BULK_SCANS = 10
# (round 2) a table bounded index by index (ledger_entry): what the indexes its bound does not name
# give, their scans and their entries, at most this each, per call (measured:
# ledger_entry_idempotency_uq, 4 scans and 2-4 entries in the approval; none in the prepare), so a
# probe per advance through another key (1,000 to 4,000) trips
OTHER_KEYS = 20
# (round 2) a key probed with an array of the run's files (= any(...)): PostgreSQL 17 counts each
# descent of the index as a scan, so its scans follow how the files lie in the index, not their
# number — at most this per item (measured on five worlds: commission_invoice_charge_pkey 140-338
# in the prepare's totals, account_tenant_key 27-300 under generic plans; 0.0063 per item at most),
# so a probe per item, or per advance, beside the array's trips
ARRAY_SCANS = 0.01


@dataclass(frozen=True)
class Reads:
    """(CI round 3 of PR #53) a table's bounds in one of row 5's jobs: per item of the claw-back
    run, per advance it takes back, plus per call. Held by reads_helpers.TableReads.over: its
    `work` (its rows; a tiny table's scans) at `bound`, its index entries at ENTRY_VERSIONS x
    that, and its `scans` (each probe, a row found or not) at `scans_bound`, whose rates are the
    work's unless given."""

    per_item: float = 0.0
    per_advance: float = 0.0
    scans_per_item: float | None = None
    scans_per_advance: float | None = None
    per_call: int = PER_CALL
    # (CI round 4 of PR #53) at most this many sequential scans reading the table whole, their rows
    # apart (reads_helpers: they grow with the stack, the scans may not)
    whole: int = 0
    # (row 5 tightened, N1) once read whole, its index rows, entries and scans at most this each
    whole_keyed: int = WHOLE_KEYED
    # (CI round 4 of PR #53) an index on its own terms (its entries at ENTRY_VERSIONS x its bound,
    # its scans at its scans' bound): a key only the advances' paths read; (row 5 tightened, N2) or
    # one the items and the advances share, each at its own rate
    indexes: Mapping[str, Reads] = field(default_factory=dict)
    # (row 5 tightened, N3) a tiny table the job's own writes visit, besides its bounds above: its
    # work at most `per_ref` per row the job writes naming it (`refs`: PostgreSQL's foreign-key
    # check, one visit each, counted from the run's draft) plus `ref_per_advance` per advance and
    # per call — its per-item rate held exactly by what makes it
    per_ref: float | None = None
    ref_per_advance: float = 0.0
    # (row 5 tightened, round 2) rates per a count the claw-back fixture reads from the run
    # (`counts`, ROW_5_COUNTS: the files it reverses a line of, the earlier charges of its files,
    # the rows its approval writes naming a ledger entry), added to the work's bound and, unless
    # `scans_per_count` is given, to the scans'
    per_count: Mapping[str, float] = field(default_factory=dict)
    scans_per_count: Mapping[str, float] | None = None
    # (round 2) the scans' constant, if not per_call (BULK_SCANS: a table read for the run by one
    # or two index scans)
    scans_per_call: int | None = None
    # (round 2) with `indexes`: the scans and the entries through the indexes they do not name,
    # all together, at most this each (OTHER_KEYS)
    other_indexes: int | None = None

    @staticmethod
    def _counted(rates: Mapping[str, float], counts: Mapping[str, int] | None) -> float:
        assert counts is not None or not rates, rates
        return sum(rate * (counts or {})[name] for name, rate in rates.items())

    def bound(self, items: int, advances: int, counts: Mapping[str, int] | None = None) -> int:
        return (
            math.ceil(
                self.per_item * items
                + self.per_advance * advances
                + self._counted(self.per_count, counts)
            )
            + self.per_call
        )

    def scans_bound(
        self, items: int, advances: int, counts: Mapping[str, int] | None = None
    ) -> int:
        per_item = self.per_item if self.scans_per_item is None else self.scans_per_item
        per_advance = self.per_advance if self.scans_per_advance is None else self.scans_per_advance
        per_count = self.per_count if self.scans_per_count is None else self.scans_per_count
        per_call = self.per_call if self.scans_per_call is None else self.scans_per_call
        return (
            math.ceil(per_item * items + per_advance * advances + self._counted(per_count, counts))
            + per_call
        )

    def refs_bound(self, refs: int, advances: int) -> int:
        assert self.per_ref is not None
        return math.ceil(self.per_ref * refs + self.ref_per_advance * advances) + self.per_call

    def over(
        self, reads: TableReads, items: int, advances: int, counts: Mapping[str, int] | None = None
    ) -> list[tuple[str, int, int]]:
        """What `reads` counted beyond these bounds (reads_helpers.TableReads.over; `counts`: the
        run's counts, for `per_count`, and its `invoice_refs`, the rows the job writes naming the
        table, for `per_ref`)."""
        found = reads.over(
            self.bound(items, advances, counts),
            self.scans_bound(items, advances, counts),
            self.whole,
            {
                name: (ix.bound(items, advances, counts), ix.scans_bound(items, advances, counts))
                for name, ix in self.indexes.items()
            },
            self.whole_keyed if self.whole else None,
        )
        if self.per_ref is not None:
            assert counts is not None and "invoice_refs" in counts, counts
            if reads.work > (b := self.refs_bound(counts["invoice_refs"], advances)):
                found.append(("visits beyond its references", reads.work, b))
        if self.other_indexes is not None:
            others = [ix for name, ix in reads.indexes.items() if name not in self.indexes]
            for what, n in (
                ("scans through the indexes not named", sum(ix.scans for ix in others)),
                ("entries through the indexes not named", sum(ix.entries for ix in others)),
            ):
                if n > self.other_indexes:
                    found.append((what, n, self.other_indexes))
        return found


# (CI round 3 of PR #53; ADR-0014 « M2c-7f-2 — CI round 3 (PR #53) ») row 5's reads, table by table
# (reads_helpers: a table's rows, or a tiny table's scans; its index entries at ENTRY_VERSIONS x
# that; its scans): each rate above what the job reads on the claw-back world (53,748 items, 1,000
# advances; the same counts in twenty-two repeats and in every statistics state the file can leave:
# as autovacuum left them, all analysed, forgotten, generic plans), by 10-25 % — the run's
# composition varies a little from one world to another (2,270 or 2,275 credit allocations) — and
# below twice it where the advances alone read the table: a per-advance regression of 2 x trips
# it. A table neither names: PER_CALL. Every bound below the one allowance each table had until
# this round (approval 5 per item + 15 per advance + PER_CALL = 283,840; prepare 4 per item + 15
# per advance + PER_CALL, the earlier charges RUNS + 1 per item; rows only). (CI round 4 of PR
# #53; ADR-0014 « M2c-7f-2 — CI round 4 (PR #53) ») every table bounded, the jobs serial (SERIAL):
# the prepare's ledger_posting and ledger_account too; a whole-table read by its scans (`whole`);
# the advances' reversal key on its own terms (`indexes`); the approval's credit allocations at
# 1.2 x their count. The counts identical in twelve repeats of each job on one world.
APPROVAL_READS: dict[str, Reads] = {
    # per item: its entry's postings (the line guard: four; one probe each entry), their accounts
    # (one row each of four probes), its file's account and its foreign keys (about three), its
    # pending row (the count and the delete), its entry, its draft line, its payment, portfolio,
    # mandate and terms, its key state; its line's run and invoice (the foreign-key checks: about
    # two each; the run's two index entries per probe while its row's update is fresh)
    "public.ledger_posting": Reads(4.6, scans_per_item=1.15),
    "public.ledger_account": Reads(1.15, scans_per_item=4.6),
    "public.account": Reads(3.3),
    # (row 5 tightened, round 2) its rows per item, read for the run by its key (the count and the
    # delete: 2 scans in every statistics state): its scans at most BULK_SCANS
    "private.remittance_pending": Reads(2.3, scans_per_item=0.0, scans_per_call=BULK_SCANS),
    "public.remittance_run": Reads(2.2),
    # (row 5 tightened, N3) its visits: one per row the approval writes naming an invoice (the
    # deferred foreign-key checks of its invoiced lines and repricings and of its invoices' charges,
    # counted from the draft: 49,948 + 0 + 49,948 = 99,896, exactly its checks; by the primary key,
    # or the one page read whole once analysed), and the advances' own probes by the primary key —
    # each advance probed as an invoice by document_open and plan_sets_off_barred's earlier
    # documents (2,000, no row; 35 more per call) — at 2.5 per advance (1.25 x them): a 2 x
    # regression of those trips (+2,000; 1.5 x too), where 2.2 per item hid it
    "public.commission_invoice": Reads(2.2, 3.0, per_ref=1.0, ref_per_advance=2.5),
    # (CI round 4, F3) its entry by its key (57,813 probes: the items' and 4.1 per advance); each
    # advance's reversal probed by its own key (advance_open: 1,000, no row) — on its own terms;
    # (row 5 tightened, N2) the primary key's probes at their own rates: one per item (its line's
    # entry, the foreign-key check: 53,748), the advances' (their credited allocations' entries and
    # their reversals': 4,065-4,136 for 1,000 on four worlds) at 4.6 — a 2 x regression of the
    # advances' trips (+1,000 too), where the table's per-item 10 % (5,375) hid it; (row 5
    # tightened, round 2) the primary key by what makes its probes, the foreign-key checks of the
    # rows the approval writes naming an entry (`entry_refs`, counted from the draft: its 53,748
    # lines, its 1,800 lines undoing an earlier one and its credited allocations, 2,311 here and
    # 2,255-2,326 on eight worlds, the count that varied) and 10 more per call (its two documents'
    # entries, 8 other probes): 4.6 per advance left a world of more than 2,890 credited allocations
    # over; every other index of the table at most OTHER_KEYS (idempotency_uq's 4 probes)
    "public.ledger_entry": Reads(
        1.1,
        5.0,
        scans_per_advance=6.0,
        indexes={
            "ledger_entry_reversed_once_uq": Reads(per_advance=1.15, per_call=10),
            "ledger_entry_pkey": Reads(per_count={"entry_refs": 1.0}),
        },
        other_indexes=OTHER_KEYS,
    ),
    # (row 5 tightened, round 2) the draft's lines and the keys' states, read for the run by one
    # index scan each (in every statistics state): their scans at most BULK_SCANS
    "private.remittance_draft_line": Reads(1.15, scans_per_item=0.0, scans_per_call=BULK_SCANS),
    "public.payment": Reads(1.25),
    "public.portfolio": Reads(1.15),
    "public.mandate": Reads(1.15),
    "public.mandate_terms": Reads(1.15),
    "public.remittance_key_state": Reads(1.1, scans_per_item=0.0, scans_per_call=BULK_SCANS),
    # per advance taken back: its document and set-off checks (four rows of client_advance), its
    # open part (its settlements and its reversal probed), its live repayment request probed; its
    # reversals' commission credited back (about 2.3 allocations per advance: each one's charge,
    # its key's credited sums)
    "public.client_advance": Reads(per_advance=4.5),
    "public.commission_settlement": Reads(scans_per_advance=1.15),
    "public.advance_repayment_request_item": Reads(per_advance=1.15),
    # (CI round 4, F2) the closing credit check reads each allocation three times (the credit
    # note's allocations, the key's credited sums, the invoice's): 6,765-6,900 rows for 2,255-2,300
    # allocations; at most 8 per advance, 1.17-1.20 x them (round 3: 15.5, 2.3 x)
    "public.commission_credit_alloc": Reads(per_advance=8.0, scans_per_advance=2.6),
    "public.commission_invoice_charge": Reads(per_advance=2.6),
}
PREPARE_READS: dict[str, Reads] = {
    # per item: its pending row and its draft line (each read twice), its entry, its payment (two
    # index entries per row while its allocation's update is fresh), its key's latest state, its
    # draft line's run (the foreign-key check); (row 5 tightened, round 2) the pending rows read for
    # the run by its key (2 scans in every statistics state): their scans at most BULK_SCANS
    "private.remittance_pending": Reads(2.3, scans_per_item=0.0, scans_per_call=BULK_SCANS),
    "private.remittance_draft_line": Reads(2.3, scans_per_item=1.15),
    "public.payment": Reads(1.15),
    # (CI round 4) its entry by its key (57,548 probes: the items' and 3.8 per advance); the
    # advances' reversals probed by their own key (four per advance: 4,000, no row) — bounded on
    # their own terms, where the table's per-item rate hid a 2 x regression of them
    # (row 5 tightened, N2) the primary key's probes at their own rates: one per item (its entry,
    # 53,748), the advances' (each born-on entry twice, each reversal's: 3,800 for 1,000) at 4.6 —
    # their 2 x trips, and their born-on probes doubled alone (+2,000); (row 5 tightened, round 2)
    # every other index of the table at most OTHER_KEYS (none read)
    "public.ledger_entry": Reads(
        1.1,
        6.0,
        scans_per_advance=10.0,
        indexes={
            "ledger_entry_reversed_once_uq": Reads(per_advance=4.6, per_call=10),
            "ledger_entry_pkey": Reads(1.0, 4.6),
        },
        other_indexes=OTHER_KEYS,
    ),
    "public.remittance_run": Reads(1.15),
    # (CI round 4, L1) the files' accounts: one sequential scan of the table (the planner's choice
    # while the servicer holds most of it: 100,250 rows with a second servicer's 50,000, 50,250
    # alone) — its rows grow with the stack, its scans may not: at most one, its index reads per
    # item (at a production size the planner reads the servicer's accounts by its key); (row 5
    # tightened, N1) once read whole, its index reads at most WHOLE_KEYED (none measured); (round 2)
    # its scans at ARRAY_SCANS: one when read whole, the files' array's descents of its key when not
    # (27-300 under generic plans), never one per item
    "public.account": Reads(1.1, whole=1, scans_per_item=ARRAY_SCANS),
    "public.remittance_key_state": Reads(1.1),
    # (CI round 4, F1) the commission basis, serial: each allocation entry's postings by its key
    # (207,918 rows in 18,514 bitmap probes: 4.02 per allocation, 3.87 per item), joined to the
    # debtor-receivable accounts — read whole by one sequential scan (299,860 rows with the second
    # servicer), or probed one per posting, as the planner prices them: at most one whole read, its
    # index reads per posting; (row 5 tightened, N1) once read whole, its index reads at most
    # WHOLE_KEYED (2 entries in 2 probes measured)
    "public.ledger_posting": Reads(4.6, scans_per_item=1.15),
    "public.ledger_account": Reads(4.6, whole=1),
    # the earlier charges of the run's keys: one per earlier run (the totals, ADR « M2c-7f-2 review
    # fixes », VC-3); (row 5 tightened, round 2) its rows: each earlier charge of the run's files
    # once, exactly (`earlier_charges`: 499,509 here; RUNS per item, 537,580, until then); the
    # reversed files' whole, one probe of commission_invoice_charge_key_idx each, exactly
    # (`reversed_files`: 1,774-1,784 on five worlds, RUNS charges each), so their charges read twice
    # trip (+1,774 probes, +17,739 rows), where RUNS per item hid it; the others' through the
    # client's invoices, by the files' array's descents of the primary key (140-338): the table's
    # scans at ARRAY_SCANS beside the reversed files'
    "public.commission_invoice_charge": Reads(
        per_count={"earlier_charges": 1.0},
        scans_per_item=ARRAY_SCANS,
        scans_per_count={"reversed_files": 1.0},
        indexes={
            "commission_invoice_charge_key_idx": Reads(
                per_count={"reversed_files": float(RUNS)},
                scans_per_count={"reversed_files": 1.0},
                per_call=10,
            )
        },
    ),
    # per advance: its covers, settlements and attributions (12 rows of client_advance in 8 probes,
    # 2 settlements in 4); its live repayment request probed; the reversals' lines and repricings
    # (1.8 per advance: the day's 1,000 and 800 more), and their keys' earlier charges' credits and
    # waivers probed (one per earlier run each)
    "public.client_advance": Reads(per_advance=13.5, scans_per_advance=9.0),
    "public.commission_settlement": Reads(per_advance=2.4, scans_per_advance=4.6),
    "public.advance_repayment_request_item": Reads(per_advance=1.15),
    "public.remittance_line": Reads(per_advance=2.1),
    "public.remittance_line_repricing": Reads(per_advance=2.1),
    "public.commission_credit_alloc": Reads(per_advance=2.0 * (RUNS + 1)),
    "public.commission_waiver": Reads(per_advance=2.0 * (RUNS + 1)),
}
# (CI round 4 of PR #53; ADR-0014 « M2c-7f-2 — CI round 4 (PR #53) ») row 5's measured jobs run
# with parallel query off, on the worker's connection, in their own transaction (the test sets it;
# the worker does not): a parallel scan's rows are counted by the workers, not by this backend's
# counters (reads_helpers), so the prepare's commission basis — a parallel scan of ledger_posting
# joined to every debtor-receivable account when allowed — read a different share each run
# (1,021,732, 906,712 and 820,147 ledger_posting rows in round 3; 946,994 to 1,349,379 in seven
# prepares of round 4) and was bounded by its time alone. Serial, every table's reads repeat
# (twelve prepares: 207,918 postings by their keys, one whole read of the accounts) and are
# bounded below; the serial prepare took 0.45 s more at the median (8.76 s against 8.31 s).
SERIAL = "set local max_parallel_workers_per_gather = 0"
# row 4: below this many rows, a table's reads are compared within this many rows
SPREAD_SLACK = 50
# row 4: the delta pass's remittance_line rows per reversal of the day (its line, the same-run
# probe): a booked run's lines (50,000) read by the delta pass break it
DELTA_LINES_PER_REVERSAL = 6


@dataclass
class World:
    tenant: dict[str, Any]
    mandate: str
    files: list[tuple[str, str, int]]
    start: date
    runs: list[str] = field(default_factory=list)
    collections: list[str] = field(default_factory=list)  # each run's statement
    timings: dict[str, Any] = field(default_factory=dict)
    nights: dict[int, dict[str, Any]] = field(
        default_factory=dict
    )  # booked runs → the day measured
    day_entries: list[Any] = field(default_factory=list)  # the day's returns (camt entries)
    day_date: date | None = None


# ---------------------------------------------------------------------------------------------
# The jobs: the queues drained through the worker's own handlers, timed by message
# ---------------------------------------------------------------------------------------------


def _drain_remittances(
    times: list[tuple[str, float]] | None = None,
    reads: list[tuple[str, dict[str, TableReads]]] | None = None,
) -> None:
    """The remittances queue drained (one consumer: one client's run at a time); the documents
    jobs taken off unrun (they render PDFs and touch no booking, as the scale-payouts fixture).
    `times`: (message type, seconds) of each message handled; `reads`: (message type, what its
    plans read per table), the job run again to count them (reads_helpers.timed_then_read) — both
    with parallel query off (SERIAL: their reads bounded, row 5)."""
    handle = remittances_handler(storage())

    def handler(payload: dict[str, Any], conn: psycopg.Connection[Any]) -> None:
        kind = str(payload.get("type"))
        if kind == "documents":
            return
        if reads is None:
            started = time.monotonic()
            handle(payload, conn)
            elapsed = time.monotonic() - started
        else:
            conn.execute(SERIAL)
            _, elapsed, counts = timed_then_read(conn, lambda: handle(payload, conn), "postgres")
            reads.append((kind, counts))
        if times is not None:
            times.append((kind, elapsed))

    # (auto_explain, to count the reads, is the superuser's)
    session = DB if reads is None else ADMIN
    consumer = QueueConsumer(session, "remittances", handler, on_dead=remittances_dead)
    while consumer.poll_once():
        pass


FUNCTIONS = (
    "cover_remitted_reversals",
    "cover_booked_run_reversals",
    "post_run_settlements",
    "remitted_cover_check",
    "run_booked_cover_check",
    "ledger_post_set",
    "bank_booking_post_rows",
)


def _functions(conn: psycopg.Connection[Any]) -> dict[str, tuple[int, float]]:
    """This transaction's calls and total ms of the functions FUNCTIONS names (track_functions)."""
    rows = conn.execute(
        """select funcname, sum(calls)::bigint, sum(total_time)::float8
           from pg_stat_xact_user_functions where funcname = any(%s) group by funcname""",
        (list(FUNCTIONS),),
    ).fetchall()
    return {str(r[0]): (int(r[1]), float(r[2])) for r in rows}


def _rows(reads: dict[str, TableReads]) -> dict[str, int]:
    """The rows read per table (index fetches + sequential reads), temporary tables apart."""
    return {t: r.rows for t, r in reads.items() if r.rows and not t.startswith("pg_temp")}


def _delta(after: dict[str, int], before: dict[str, int]) -> dict[str, int]:
    return {t: n - before.get(t, 0) for t, n in after.items() if n - before.get(t, 0) > 0}


def _drain_payments_measured(found: list[dict[str, Any]]) -> None:
    """The payments queue drained by the superuser's session, each message run as the worker's
    role with track_functions on: per message, its type, its seconds and, before the queue's
    commit (the deferred checks forced first, as the job's own ledger_check_now does), the calls
    and times of FUNCTIONS. The worker's handlers unchanged."""
    handle = payments_handler(storage())

    def handler(payload: dict[str, Any], conn: psycopg.Connection[Any]) -> None:
        kind = str(payload.get("type"))
        if kind == "receipts":  # (receipt PDFs: not this file's)
            return
        conn.execute("set local track_functions = 'all'")
        conn.execute("set local role postgres")
        started = time.monotonic()
        try:
            handle(payload, conn)
            conn.execute("set constraints all immediate")
            conn.execute("set constraints all deferred")
        finally:
            conn.execute("reset role")
        found.append(
            {
                "type": kind,
                "funds": "funds_after" in payload,
                "s": time.monotonic() - started,
                "functions": _functions(conn),
            }
        )

    consumer = QueueConsumer(ADMIN, "payments", handler, on_dead=payments_dead)
    while consumer.poll_once():
        pass


# ---------------------------------------------------------------------------------------------
# The world and the history
# ---------------------------------------------------------------------------------------------


def _clawback_terms(mandate: str) -> None:
    """The mandate's version given its claw-back clause before any run reads it (the version is
    in force from its signature, immutable then: set before any use, as remittance_tenant does)."""
    with psycopg.connect(DB) as conn, conn.transaction():
        conn.execute("alter table public.mandate_terms disable trigger mandate_terms_guard")
        conn.execute(
            "update public.mandate_terms set remittance_terms = %s where mandate_id = %s",
            (json.dumps(CLAWBACK_TERMS), mandate),
        )
        conn.execute("alter table public.mandate_terms enable trigger mandate_terms_guard")


def _collection(w: World, label: str) -> str:
    """A statement paying every file a sixteenth of its opening balance by its RF, imported,
    matched and allocated through the payments queue (receipts left unrun). Its id."""
    credits = [
        Credit(max(1, b // SHARE), "PAYEUR", None, ("ECHEANCE",), rf, account, "auto", "closeout")
        for account, rf, b in w.files
    ]
    prefix = f"{label}{uuid.uuid4().hex[:4].upper()}"
    return pay(w.tenant, storage(), credits, prefix=prefix, start=w.start, days=5)


def _run(w: World, times: list[tuple[str, float]] | None = None) -> str:
    """« Préparer maintenant » for the client, its prepare job, « Valider » and its approval job
    (the documents jobs left unrun); midnight in Paris meanwhile: « Valider » again."""
    out = staff(
        w.tenant,
        "select public.request_remittance_run(%s, %s, 'EUR')",
        str(uuid.uuid4()),
        w.tenant["client"],
    )
    run = str(out["run_id"])
    _drain_remittances(times)
    draft = run_row(run)
    assert draft["prepared_at"] is not None, draft["last_failure"]
    since = paris_today()
    item = [
        {"run_id": run, "inputs_hash": draft["inputs_hash"], "net_text": str(draft["net_minor"])}
    ]
    queued = staff(
        w.tenant,
        "select public.approve_remittance_runs(%s, %s)",
        str(uuid.uuid4()),
        json.dumps(item),
    )
    assert queued["results"][0]["status"] == "queued", queued
    _drain_remittances(times)
    if revalidate_after_date_change(w.tenant, [run], since):
        _drain_remittances(times)
    done = run_row(run)
    assert done["status"] == "approved", done["last_failure"]
    return run


def _lines(run: str) -> int:
    with psycopg.connect(DB) as conn:
        return int(
            one(
                conn,
                "select count(*) from public.remittance_line where run_id = %s and not released",
                (run,),
            )
        )


def _history_run(w: World, k: int) -> None:
    started = time.monotonic()
    w.collections.append(_collection(w, f"H{k:02d}"))
    collected = time.monotonic()
    jobs: list[tuple[str, float]] = []
    run = _run(w, jobs)
    approved = time.monotonic()
    book_payout(run)
    booked = time.monotonic()
    w.runs.append(run)
    lines = _lines(run)
    assert lines >= 0.98 * len(w.files), (lines, len(w.files))
    w.timings.setdefault("history", []).append(
        (
            k,
            lines,
            round(collected - started, 1),
            round(approved - collected, 1),
            round(booked - approved, 1),
        )
    )
    # (CI round 2 of PR #53) the plain run's own jobs: row 5's reference on this runner
    prepare_s = [s for kind, s in jobs if kind == "prepare"][-1]
    approve_s = [s for kind, s in jobs if kind == "approve"][-1]
    w.timings.setdefault("history_jobs", []).append(
        {"k": k, "lines": lines, "prepare_s": prepare_s, "approve_s": approve_s}
    )
    print(
        f"\nhistory run {k}: {lines} lines; collected {collected - started:.1f}s, prepared and"
        f" approved {approved - collected:.1f}s (the prepare job {prepare_s:.2f}s, the approval"
        f" job {approve_s:.2f}s), booked {booked - approved:.1f}s"
    )


def _payments_of(statement_id: str, n: int, offset: int = 0) -> list[tuple[str, int, str]]:
    """n allocated payments of a statement (id, amount, end-to-end id), by id."""
    with psycopg.connect(DB) as conn:
        rows = conn.execute(
            """select p.id::text, p.amount_minor, p.end_to_end_id
               from public.bank_transaction t join public.payment p on p.bank_transaction_id = t.id
               where t.statement_id = %s and p.status = 'allocated' and p.end_to_end_id is not null
               order by p.id offset %s limit %s""",
            (statement_id, offset, n),
        ).fetchall()
    assert len(rows) == n, (len(rows), n)
    return [(str(r[0]), int(r[1]), str(r[2])) for r in rows]


def _last_statement(tenant: dict[str, Any]) -> tuple[int, date]:
    with psycopg.connect(DB) as conn:
        last = conn.execute(
            """select closing_booked_minor, to_date from public.bank_statement
               where bank_account_id = %s and status = 'imported'
               order by to_date desc, created_at desc limit 1""",
            (tenant["bank"],),
        ).fetchone()
    assert last is not None
    return int(last[0]), last[1]


def _returns_doc(w: World, payments: list[tuple[str, int, str]], day: date, tag: str) -> bytes:
    """A one-day camt.053 of full returns of these payments (by their end-to-end ids), chained to
    the account's last closing balance."""
    entries = [
        return_entry(amount, e2e, f"{tag}{n:08d}", day)
        for n, (_p, amount, e2e) in enumerate(payments)
    ]
    opening, _ = _last_statement(w.tenant)
    doc = make_doc(
        entries,
        iban=w.tenant["iban"],
        from_date=day,
        to_date=day,
        opening_minor=opening,
        stmt_id=f"S-{tag}",
    )
    return render_camt053(doc, "08")


def _import_for_real(w: World, data: bytes, name: str) -> str:
    """create_statement_upload, the upload, submit_statement_import (ops at aal2, the API's 8 s),
    then the payments queue drained by the worker's handlers. The statement's id."""
    from statement_helpers import upload  # noqa: PLC0415 - the real path, once

    target = upload(w.tenant, storage(), data, name=name)
    drain_payments(storage())
    return str(target["statement_id"])


# ---------------------------------------------------------------------------------------------
# The day measured: rows 1, 2 and 4, in one transaction rolled back
# ---------------------------------------------------------------------------------------------

# the cover statement's probe: cover_remitted_reversals renamed and wrapped, in the measuring
# transaction only (rolled back with it) — the time around the one call the debit chunk makes, and,
# its plans logged, the statements between the two marks (_CoverReads)
_MARK = "insert into pg_temp._cover_probe values ('{fn}', '{at}', clock_timestamp())"
_PROBE = f"""
create temp table _cover_probe (fn text, at text, ts timestamptz);
alter function private.cover_remitted_reversals(uuid[], uuid[]) rename to
  cover_remitted_reversals_probed;
create function private.cover_remitted_reversals(p_reversal_ids uuid[], p_line_ids uuid[] default
  null)
returns integer language plpgsql security definer set search_path = '' as $f$
declare v integer;
begin
  -- the balance checks of the entries posted before (the reversals, the cash_out) run now, not in
  -- the cover's own posting (ledger_post_set forces every pending one immediate as it ends)
  set constraints public.ledger_entry_balanced immediate;
  set constraints public.ledger_entry_balanced deferred;
  {_MARK.format(fn="cover", at="before")};
  v := private.cover_remitted_reversals_probed(p_reversal_ids, p_line_ids);
  {_MARK.format(fn="cover", at="after")};
  return v;
end $f$;
alter function private.remitted_cover_post() rename to remitted_cover_post_probed;
create function private.remitted_cover_post()
returns integer language plpgsql security definer set search_path = '' as $f$
declare v integer;
begin
  {_MARK.format(fn="post", at="before")};
  v := private.remitted_cover_post_probed();
  {_MARK.format(fn="post", at="after")};
  return v;
end $f$;
"""


class _CoverReads(list[dict[str, Any]]):
    """A list for explain_helpers.explained: what the plans logged between the probe's marks read,
    per function marked (a plan is logged as its statement ends: the marks' own among them)."""

    def __init__(self) -> None:
        super().__init__()
        self.tallies = {"cover": Tally(), "post": Tally()}
        self.on: set[str] = set()

    def append(self, plan: dict[str, Any]) -> None:
        for fn in self.tallies:
            if plan["Query Text"] == _MARK.format(fn=fn, at="before"):
                self.on.add(fn)
            elif plan["Query Text"] == _MARK.format(fn=fn, at="after"):
                self.on.remove(fn)
        for fn in self.on:
            for scan in scans_of(plan):
                self.tallies[fn].add(scan)


# run_remittance_checks without 7a's checks (its body before M2c-7a: 20261115090000 line 3710),
# swapped into a savepoint of the measuring transaction
_BEFORE_7A = """
create or replace function private.run_remittance_checks(p_check_run_id uuid, p_organization_id
  uuid,
                                                         p_today date default null)
returns void language plpgsql security definer set search_path = '' as $f$
begin
  perform private.run_remittance_runs_checks(p_check_run_id, p_organization_id, p_today);
  perform private.run_transfer_checks(p_check_run_id, p_organization_id, p_today);
end $f$;
"""


def _probe_s(conn: psycopg.Connection[Any], fn: str) -> float:
    """The probe's seconds around `fn`'s one call."""
    ts = dict(
        conn.execute("select at, ts from pg_temp._cover_probe where fn = %s", (fn,)).fetchall()
    )
    assert set(ts) == {"before", "after"}, ts
    return float((ts["after"] - ts["before"]).total_seconds())


def _night(
    conn: psycopg.Connection[Any], org: str, today: date, full: bool
) -> tuple[float, dict[str, int]]:
    """run_advance_checks alone (a check run of its own), as the worker's role: its seconds and rows
    read."""
    run = one(
        conn,
        "insert into public.payment_check_run (organization_id) values (%s) returning id",
        (org,),
    )
    sql = "select private.run_advance_checks(%s, %s, %s, %s)"
    _, elapsed, reads = timed_then_read(
        conn, lambda: conn.execute(sql, (run, org, today, full)), "postgres"
    )
    return elapsed, _rows(reads)


def _whole_nightly(conn: psycopg.Connection[Any], org: str, before_7a: bool) -> float:
    """The servicer's whole nightly (private.run_payment_checks), in a savepoint rolled back, as
    the worker's role; with `before_7a`, run_remittance_checks' body before 7a's checks swapped
    in."""
    with conn.transaction(force_rollback=True):
        conn.execute("set local role postgres")
        if before_7a:
            conn.execute(_BEFORE_7A)
        started = time.monotonic()
        conn.execute("select private.run_payment_checks(%s)", (org,))
        return time.monotonic() - started


def _measure_day(w: World) -> dict[str, Any]:
    """The day (DAY returns of the first run's payments) imported and debited, then the night, in
    one transaction rolled back: row 1 (the chunk, the cover statement and its reads), row 2 (the
    deferred LG009 checks), row 4 (the delta pass, the full pass, the whole nightly before and
    after 7a's checks)."""
    org, day = str(w.tenant["servicer"]), w.day_date
    assert day is not None
    data = _returns_doc(w, w.day_entries, day, f"DY{len(w.runs):02d}")
    out: dict[str, Any] = {"booked_runs": len(w.runs)}
    with frozen_statistics(*FROZEN):
        for t in FROZEN:
            forget_statistics(t)
        with psycopg.connect(ADMIN) as conn, conn.transaction(force_rollback=True):
            # the upload and the import's submission, as ops at aal2 (their rows rolled back)
            as_user(conn, w.tenant["staff"], "aal2")
            target = one(
                conn,
                "select public.create_statement_upload(%s, %s, %s, %s, %s)",
                (
                    str(uuid.uuid4()),
                    w.tenant["bank"],
                    "jour.xml",
                    __import__("hashlib").sha256(data).hexdigest(),
                    len(data),
                ),
            )
            if not target["uploaded"]:
                storage().upload(
                    target["bucket"], target["storage_path"], data, "application/octet-stream"
                )
            conn.execute(
                "select public.submit_statement_import(%s, %s)",
                (str(uuid.uuid4()), target["statement_id"]),
            )
            conn.execute("reset role")
            conn.execute("set local role postgres")
            assert import_statement(conn, storage(), str(target["statement_id"])) != "skipped"
            conn.execute(_PROBE)
            conn.execute("reset role")
            # the chunk timed, undone, then run again with its plans logged: the cover's reads
            with conn.transaction(force_rollback=True):
                conn.execute("set local track_functions = 'all'")
                conn.execute("set local role postgres")
                started = time.monotonic()
                run_process_debits(conn, {"organization_id": org})
                out["chunk_s"] = time.monotonic() - started
                conn.execute("set constraints all immediate")
                conn.execute("set constraints all deferred")
                out["functions"] = _functions(conn)
                out["cover_s"], out["post_s"] = _probe_s(conn, "cover"), _probe_s(conn, "post")
            cover = _CoverReads()
            with explained(conn, into=cover), as_role(conn, "postgres"):
                summary = run_process_debits(conn, {"organization_id": org})
            out["cover_reads"] = _rows(cover.tallies["cover"].per_table(conn))
            out["post_reads"] = _rows(cover.tallies["post"].per_table(conn))
            assert out["cover_reads"] and out["post_reads"] and not cover.on, cover.on
            out["fact_reads"] = _delta(out["cover_reads"], out["post_reads"])
            out["summary"] = summary
            covers = one(
                conn,
                """select count(*) from public.client_advance a
                   join public.bank_transaction t on t.id = a.bank_transaction_id
                   where t.statement_id = %s and a.cause = 'remitted_reversal'""",
                (target["statement_id"],),
            )
            out["covers"] = int(covers)
            # the night: the window planted after the history (a completed check run starting one
            # day after this transaction's start, less a millisecond: its delta starts just before
            # it, after every booking of the history — each committed before it began)
            conn.execute(
                """insert into public.payment_check_run (organization_id, started_at, finished_at,
                     violations, alerts, summary)
                   values (%s, now() + interval '1 day' - interval '1 millisecond',
                           now() + interval '1 day' - interval '1 millisecond', 0, 0,
                           ('{"planted": "the close-out volume file: the history before the '
                            || 'window"}')::jsonb)""",
                (org,),
            )
            today = one(conn, "select private.paris_today()")
            out["delta_s"], out["delta_reads"] = _night(conn, org, today, False)
            out["full_s"], out["full_reads"] = _night(conn, org, today, True)
            out["today_first"] = today.day == 1
            befores, afters = [], []
            for _ in range(2):
                befores.append(_whole_nightly(conn, org, True))
                afters.append(_whole_nightly(conn, org, False))
            out["nightly_before_s"], out["nightly_after_s"] = min(befores), min(afters)
    print(
        f"\nthe day with {out['booked_runs']} booked runs (rolled back): the debit chunk"
        f" {out['chunk_s']:.1f}s"
        f" ({out['summary']}), the cover statement {out['cover_s']:.2f}s for {out['covers']} covers"
        f" (rows read {out['cover_reads']}: its facts {out['fact_reads']}, its posting"
        f" {out['post_s']:.2f}s"
        f" {out['post_reads']}), functions (calls, ms) {out['functions']};"
        f" the night's delta pass {out['delta_s']:.3f}s (rows read {out['delta_reads']}),"
        f" the full pass {out['full_s']:.2f}s (rows read {out['full_reads']}); the whole nightly"
        f" {out['nightly_after_s']:.2f}s, without 7a's checks {out['nightly_before_s']:.2f}s"
        f" (each the faster of two)"
    )
    return out


@pytest.fixture(scope="module")
def world(tmp_path_factory: pytest.TempPathFactory) -> World:
    """The 50k files, RUNS booked 50k-line runs, the day measured after the first and after the
    last run (rolled back), then the day debited for real."""
    started = time.monotonic()
    tenant = bank_tenant()
    _board(tenant, tmp_path_factory.mktemp("closeout"), count=FILES)
    with psycopg.connect(DB) as conn, conn.transaction():
        confirm_payout(conn, tenant, str(tenant["client"]))
        mandate = str(
            one(
                conn,
                "select mandate_id from public.portfolio where id = %s",
                (tenant["portfolio"],),
            )
        )
    _clawback_terms(mandate)
    tenant["admin"] = add_admin(tenant)
    files = [f for f in _files(tenant) if f[2] > 0][:FILES]
    w = World(tenant, mandate, files, recent_business_day(8))
    w.timings["boarded_s"] = time.monotonic() - started
    print(f"\n{len(files)} files boarded in {w.timings['boarded_s']:.0f}s")
    w.day_date = recent_business_day(1)
    for k in range(1, RUNS + 1):
        _history_run(w, k)
        if k == 1:
            w.day_entries = _payments_of(w.collections[0], DAY)
            w.nights[1] = _measure_day(w)
    if RUNS > 1:
        w.nights[RUNS] = _measure_day(w)
    # the day for real: imported, the debit job (the queue's): reversals and their covers
    mark = time.monotonic()
    data = _returns_doc(w, w.day_entries, w.day_date, "DAYREAL")
    caplog_chunks: list[dict[str, Any]] = []
    from statement_helpers import upload  # noqa: PLC0415

    target = upload(w.tenant, storage(), data, name="jour-reel.xml")
    _drain_payments_measured(caplog_chunks)
    w.timings["day_real_s"] = time.monotonic() - mark
    w.timings["day_real_jobs"] = [(m["type"], m["funds"], round(m["s"], 2)) for m in caplog_chunks]
    with psycopg.connect(DB) as conn:
        covers = one(
            conn,
            """select count(*) from public.client_advance a
               join public.bank_transaction t on t.id = a.bank_transaction_id
               where t.statement_id = %s and a.cause = 'remitted_reversal'""",
            (target["statement_id"],),
        )
    assert covers == DAY, covers
    w.timings["day_statement"] = str(target["statement_id"])
    w.timings["built_s"] = time.monotonic() - started
    print(
        f"\nthe day for real: {w.timings['day_real_jobs']} in {w.timings['day_real_s']:.1f}s;"
        f" the world built in {w.timings['built_s']:.0f}s"
    )
    return w


# ---------------------------------------------------------------------------------------------
# Rows 1, 2, 4
# ---------------------------------------------------------------------------------------------


def test_row_1_the_covers_at_the_reversal(world: World) -> None:
    """§8.3 row 1: a statement of 1,000 returns (2 %) of payments of a booked 50k-line run, one
    debit-job chunk: the chunk < 60 s; the cover statement (cover_remitted_reversals, 1,000
    reversals) < 2 s; its reads keyed, ≤ 20 rows per reversal of each table. The statement's two
    parts are bounded each: its facts (7a's reads: each reversal's entry, line, run, payout and
    covers) and its posting (private.remitted_cover_post: the posting core, ledger_post_set, which
    reads each of an advance entry's four lines five times in its checks, 20 rows per reversal of
    ledger_posting and ledger_account) — both the same with 1 and with RUNS booked runs."""
    for runs, night in sorted(world.nights.items()):
        assert night["covers"] == DAY, (runs, night["covers"], night["summary"])
        assert night["chunk_s"] < CHUNK_S, (runs, night["chunk_s"])
        calls, ms = night["functions"]["cover_remitted_reversals"]
        assert calls == 1, night["functions"]
        # (the probe's inner time, and the whole call's: the reversals' balance checks it forces)
        assert max(night["cover_s"], ms / 1000) < COVER_S, (runs, night["cover_s"], ms)
        for part in ("fact_reads", "post_reads"):
            over = {
                t: n
                for t, n in night[part].items()
                if n > COVER_READS_PER_REVERSAL * DAY + PER_CALL
            }
            assert over == {}, (runs, part, over)
    if len(world.nights) > 1:  # the history read by neither part: the same rows in all, within 10 %
        (_, a), (_, b) = sorted(world.nights.items())
        total_a, total_b = sum(a["cover_reads"].values()), sum(b["cover_reads"].values())
        assert (
            abs(total_b - total_a) <= DELTA_READS_SPREAD * max(total_a, total_b) + SPREAD_SLACK
        ), (
            a["cover_reads"],
            b["cover_reads"],
        )


def test_row_2_the_deferred_lg009_checks(world: World) -> None:
    """§8.3 row 2: the deferred LG009 checks of the 1,000 reversals (ledger_entry_remitted_cover,
    one per reversal: private.remitted_cover_check) < 0.5 s in all."""
    for runs, night in sorted(world.nights.items()):
        calls, ms = night["functions"].get("remitted_cover_check", (0, 0.0))
        assert calls >= DAY, (runs, night["functions"])
        assert ms / 1000 < LG009_S, (runs, calls, ms)


def test_row_4_the_nightly_with_1_and_with_10_booked_runs(world: World) -> None:
    """§8.3 row 4 [critic] F9, F17: run_advance_checks' delta pass < 0.5 s and its reads
    independent of the number of booked runs (with 1 and with RUNS booked 50k-line runs, the rows
    read in all within 10 %; and no table read more with RUNS than with 1 beyond 10 %: one-sided,
    as the tables 7a's reads do not use — ledger_account, ledger_posting — keep their own
    statistics, which differ between the two nights and moved their plans by about 250 rows each
    the other way, 1 run reading more); the p_full pass < 8 s; the whole nightly's increase
    before and after 7a's checks ≤ 2 s (same transaction, same order)."""
    assert RUNS > 1 and set(world.nights) == {1, RUNS}, world.nights.keys()
    one_run, history = world.nights[1], world.nights[RUNS]
    for night in (one_run, history):
        assert night["delta_s"] < DELTA_S, night["delta_s"]
        assert night["full_s"] < FULL_S, night["full_s"]
        # (on the 1st of a month, Paris, the whole nightly runs the full pass: its own bound then)
        bound = NIGHTLY_INCREASE_S + (FULL_S if night["today_first"] else 0)
        assert night["nightly_after_s"] - night["nightly_before_s"] <= bound, night
    for night in (one_run, history):  # the window after the history: no booked run's lines read
        assert (
            night["delta_reads"].get("public.remittance_line", 0)
            <= DELTA_LINES_PER_REVERSAL * DAY + PER_CALL
        ), night
    a, b = one_run["delta_reads"], history["delta_reads"]
    spread = {
        t: (a.get(t, 0), b.get(t, 0))
        for t in set(a) | set(b)
        if b.get(t, 0) - a.get(t, 0) > max(DELTA_READS_SPREAD * a.get(t, 0), SPREAD_SLACK)
    }
    assert spread == {}, spread
    total_a, total_b = sum(a.values()), sum(b.values())
    assert abs(total_b - total_a) <= DELTA_READS_SPREAD * max(total_a, total_b) + SPREAD_SLACK, (
        total_a,
        total_b,
    )


# ---------------------------------------------------------------------------------------------
# Rows 6, 5 and 3: the client's payments, the claw-back run, its lines reversed in flight
# ---------------------------------------------------------------------------------------------


def _euros(minor: int) -> str:
    return f"{minor // 100},{minor % 100:02d}"


def _documents(w: World, kind: str, n: int) -> list[str]:
    """n documents of the client of `kind` (as « Joindre un document » registers them), each its
    own content (SHA-256)."""
    with psycopg.connect(ADMIN) as conn, conn.transaction():
        rows = conn.execute(
            """insert into public.document (organization_id, client_organization_id, kind,
              storage_path,
                 sha256, mime_type)
               select %s, %s, %s, 'client/test/' || gen_random_uuid() || '.pdf',
                      encode(sha256(convert_to(gen_random_uuid()::text, 'UTF8')), 'hex'),
                        'application/pdf'
               from generate_series(1, %s)
               returning id::text""",
            (w.tenant["servicer"], w.tenant["client"], kind, n),
        ).fetchall()
    return [str(r[0]) for r in rows]


def _open_advances(w: World) -> list[tuple[str, str, int]]:
    """The client's open advances (id, cause, open part), oldest first."""
    with psycopg.connect(DB) as conn:
        rows = conn.execute(
            """select advance_id::text, cause, open_minor
               from private.client_open_advances(%s, 'EUR') order by born_on, created_at,
                 advance_id""",
            (w.tenant["client"],),
        ).fetchall()
    return [(str(r[0]), str(r[1]), int(r[2])) for r in rows]


def _day_covers(w: World) -> list[tuple[str, int]]:
    """The day's covers (their advance and amount)."""
    with psycopg.connect(DB) as conn:
        rows = conn.execute(
            """select a.id::text, a.amount_minor from public.client_advance a
               join public.bank_transaction t on t.id = a.bank_transaction_id
               where t.statement_id = %s and a.cause = 'remitted_reversal' order by a.created_at,
                 a.id""",
            (w.timings["day_statement"],),
        ).fetchall()
    return [(str(r[0]), int(r[1])) for r in rows]


def _client_payments(w: World) -> list[float]:
    """Row 6: « Enregistrer un règlement » once per cover of the day (its advance named, paid in
    full, its own proof, the client's designation), each as ops at aal2 in its own transaction
    under the API's 8 s: the seconds of each call."""
    covers = _day_covers(w)
    assert len(covers) == DAY, len(covers)
    proofs = _documents(w, "client_payment_evidence", len(covers))
    (designation,) = _documents(w, "payment_designation_evidence", 1)
    times = []
    with psycopg.connect(DB) as conn:
        for (advance, amount), proof in zip(covers, proofs, strict=True):
            with conn.transaction():
                as_user(conn, w.tenant["staff"], "aal2")
                conn.execute("set local statement_timeout = '8s'")
                started = time.monotonic()
                out = one(
                    conn,
                    """select public.record_client_payment(%s, %s, 'EUR', %s,
                      private.paris_today(), %s,
                                                           %s::uuid[], %s, null, %s, %s)""",
                    (
                        str(uuid.uuid4()),
                        w.tenant["client"],
                        _euros(amount),
                        proof,
                        [advance],
                        designation,
                        str(amount),
                        "Virement reçu du client (test d'échelle)",
                    ),
                )
                times.append(time.monotonic() - started)
            assert [(x["document_id"], int(x["amount_minor"])) for x in out["settled"]] == [
                (advance, amount)
            ], out
    return times


def _plant_overruns(w: World) -> None:
    """OVERRUNS payout_overrun advances on the history's runs' payouts (cycling through them): each
    entry posted as the funds pass posts it (+4679 A / -4670[c] A ‖ +4112[c] A / -4689 A, its key
    on the payout's transfer, dated at its debit), then its advance row (its cause the payout's
    remittance entry, its transfer, its debit line, the runs' mandate) — test_remitted_reversal_
    integration's plant, here on 50k-line runs."""
    with psycopg.connect(DB) as conn:
        payouts = conn.execute(
            """select t.id::text, t.entry_id::text, r.booked_on, b.bank_transaction_id::text
               from public.remittance_run r
               join public.bank_transfer t on t.run_id = r.id and t.kind = 'payout' and t.status =
                 'booked'
               join public.bank_line_booking b on b.transfer_id = t.id and b.kind = 'payout'
               where r.id = any(%s::uuid[]) order by r.booked_on, r.id""",
            (w.runs,),
        ).fetchall()
    assert len(payouts) == len(w.runs), payouts
    org, client = str(w.tenant["servicer"]), str(w.tenant["client"])
    plants = [
        (n, payouts[n % len(payouts)], str(uuid.uuid4()), 10_000 + n) for n in range(OVERRUNS)
    ]
    with psycopg.connect(DB) as conn, conn.transaction():
        conn.execute("select private.ledger_post_set_begin()")
        with conn.cursor() as cur:
            cur.executemany(
                """insert into pg_temp._lps_entry (entry_no, organization_id, entry_type,
                  effective_date,
                     idempotency_key, client_organization_id, source_type, source_id, reason)
                   values (%s, %s, 'client_advance', %s, %s, %s, 'client_advance', %s,
                           'Reversement au-delà de ce qui restait dû au mandant : avance du '
                           || 'cabinet')""",
                [
                    (n + 1, org, p[2], f"adv:payout:{p[0]}:closeout:{n}", client, adv)
                    for n, p, adv, _a in plants
                ],
            )
            cur.executemany(
                """insert into pg_temp._lps_line (entry_no, line_no, book, amount_minor, currency)
                   values (%s, 1, 'due_to_servicer', %s, 'EUR'), (%s, 2, 'client_payable', %s,
                     'EUR'),
                          (%s, 3, 'client_advance_receivable', %s, 'EUR'), (%s, 4,
                            'due_from_client_funds', %s, 'EUR')""",
                [(n + 1, a, n + 1, -a, n + 1, a, n + 1, -a) for n, _p, _adv, a in plants],
            )
        conn.execute(
            "create temp table _planted on commit drop as select * from private.ledger_post_set()"
        )
        conn.execute(
            """insert into public.client_advance (id, organization_id, client_organization_id,
              mandate_id, currency,
                 amount_minor, cause, cause_entry_id, entry_id, bank_transaction_id, transfer_id)
               select x.advance::uuid, %s, %s, %s, 'EUR', x.amount, 'payout_overrun',
                 x.cause::uuid, p.entry_id,
                      x.line::uuid, x.transfer::uuid
               from unnest(%s::int[], %s::text[], %s::bigint[], %s::text[], %s::text[], %s::text[])
                 x (n, advance, amount, cause, line, transfer)
               join pg_temp._planted p on p.entry_no = x.n + 1""",
            (
                org,
                client,
                w.mandate,
                [n for n, *_ in plants],
                [adv for _n, _p, adv, _a in plants],
                [a for *_, a in plants],
                [p[1] for _n, p, _adv, _a in plants],
                [p[3] for _n, p, _adv, _a in plants],
                [p[0] for _n, p, _adv, _a in plants],
            ),
        )


def _timed_page(w: World, sql: str, *params: Any) -> tuple[float, Any]:
    with psycopg.connect(DB) as conn, conn.transaction():
        as_user(conn, w.tenant["staff"], "aal2")
        conn.execute("set local statement_timeout = '8s'")
        started = time.monotonic()
        out = one(conn, sql, params)
        return time.monotonic() - started, out


def _book_measured(w: World, run: str, in_flight: Callable[[], None]) -> list[dict[str, Any]]:
    """book_payout's real path (the run's transfer filed, the file written and downloaded, a one-day
    statement of its debit by its RMT id imported), the payments queue drained by the measured
    consumer: what each message did (the funds pass's functions among them). `in_flight` runs once
    the file is downloaded, before the debit is imported (the payout handed to the bank: a
    collection reversed then is « in flight »; before the file, the payout would be held
    `payout_not_covered`)."""
    import hashlib  # noqa: PLC0415
    import tempfile  # noqa: PLC0415

    from remittance_helpers import _bank_catch_up  # noqa: PLC0415
    from statement_helpers import upload  # noqa: PLC0415

    from collectoo_worker.synth.camt053 import Entry, Tx  # noqa: PLC0415

    with psycopg.connect(DB) as conn:
        t = conn.execute(
            """select t.id, t.status, t.amount_minor, t.end_to_end_id, t.payee_name, t.payee_iban
               from public.bank_transfer t where t.run_id = %s and t.kind = 'payout' and t.status
                 <> 'cancelled'""",
            (run,),
        ).fetchone()
    assert t is not None and t[1] == "ordered", t
    _bank_catch_up(w.tenant)
    filed = staff(
        w.tenant,
        "select public.generate_transfer_file(%s, %s, null)",
        str(uuid.uuid4()),
        w.tenant["bank"],
    )
    assert filed["nb_of_txs"] >= 1 and filed["held"] == [], filed
    _drain_remittances()  # the transfer_file job
    with psycopg.connect(DB) as conn:
        f = conn.execute(
            "select id, storage_path from public.transfer_file where id = %s", (filed["file_id"],)
        ).fetchone()
    assert f is not None
    with tempfile.TemporaryDirectory() as tmp:
        dest = Path(tmp) / "f.xml"
        storage().download("transfer-files", f[1], dest)
        digest = hashlib.sha256(dest.read_bytes()).hexdigest()
    staff(w.tenant, "select public.transfer_file_download(%s, %s)", f[0], digest)
    in_flight()
    opening, day = _last_statement(w.tenant)
    ref = f"BP{uuid.uuid4().hex[:10].upper()}"
    debit = Entry(
        int(t[2]),
        False,
        day,
        day,
        ref=ref,
        code="PMNT/ICDT/ESCT",
        txs=(Tx(int(t[2]), end_to_end_id=t[3], name=t[4], iban=t[5]),),
    )
    doc = make_doc(
        [debit],
        iban=w.tenant["iban"],
        from_date=day,
        to_date=day,
        opening_minor=opening,
        stmt_id=f"S-{ref}",
    )
    upload(w.tenant, storage(), render_camt053(doc, "08"), name=f"{ref}.xml")
    found: list[dict[str, Any]] = []
    with frozen_statistics(*FROZEN):
        for table in FROZEN:
            forget_statistics(table)
        _drain_payments_measured(found)
    assert run_row(run)["status"] == "booked", run_row(run)
    return found


@dataclass
class Clawback:
    run: str
    payments_s: list[float]
    open_before: list[tuple[str, str, int]]
    times: list[tuple[str, float]]
    page_s: float
    page_client_s: float
    taken: int
    in_flight_covers_at_reversal: int
    booking: list[dict[str, Any]]
    covers_at_booking: int
    settlements: int
    reads: list[tuple[str, dict[str, TableReads]]] = field(default_factory=list)  # its jobs' reads
    items: int = 0  # its items (lines)
    invoice_refs: int = 0  # what its approval wrote naming an invoice (_invoice_refs)
    counts: dict[str, int] = field(default_factory=dict)  # (round 2) _row_5_counts, its references


# (row 5 tightened, M2c-7f-3, N3) the rows a run's approval writes naming an invoice, from its draft
# (the prepare's; kept after the approval): its invoiced lines, its invoiced repricings and its
# invoices' charges — each one foreign-key check (PostgreSQL's, deferred to the commit) visiting
# commission_invoice by its key
INVOICE_REFS = """
select (select count(*) from private.remittance_draft_line l where l.run_id = %s and l.invoiced)
       + (select count(*) from private.remittance_draft_repricing q
          where q.run_id = %s and q.invoiced)
       + (select coalesce(sum(jsonb_array_length(coalesce(x -> 'charges', '[]'))), 0)
          from private.remittance_draft d
          cross join jsonb_array_elements(coalesce(d.documents, '[]')) x
          where d.run_id = %s and x ->> 'kind' = 'invoice')
"""


def _invoice_refs(run: str) -> int:
    with psycopg.connect(DB) as conn:
        return int(one(conn, INVOICE_REFS, (run, run, run)))


# (row 5 tightened, round 2; ADR-0014 « M2c-7f-3 — row 5 tightened, round 2 ») what some of row 5's
# reads follow, counted from the run's draft (the prepare's; kept after the approval), each by its
# name (Reads.per_count). The run's files: its lines' and its repriced lines' (jobs/remittances.py,
# `accounts`); those it reverses a line of (`reversed_files`).
ROW_5_COUNTS = {
    # the files the run reverses a line of: the prepare reads each one's earlier charges whole, one
    # probe of commission_invoice_charge_key_idx each (private.remittance_earlier_charges)
    "reversed_files": """
        select count(*) from (
          select l.account_id from private.remittance_draft_line l
          where l.run_id = %(run)s and l.account_id is not null
            and l.kind in ('allocation_reversal', 'forward_reversal')
          union
          select r.account_id from private.remittance_draft_repricing q
          join public.remittance_line r on r.run_id = q.line_run_id and r.line_no = q.line_no
          where q.run_id = %(run)s and r.account_id is not null
            and r.kind in ('allocation_reversal', 'forward_reversal')) f""",
    # the earlier charges of the run's files (the other runs' invoices'): what the prepare reads of
    # commission_invoice_charge, each once — the reversed files' whole by their key, the others'
    # through the client's invoices (private.remittance_charge_totals)
    "earlier_charges": """
        select count(*) from public.commission_invoice_charge c
        where c.account_id in (
            select l.account_id from private.remittance_draft_line l where l.run_id = %(run)s
            union
            select r.account_id from private.remittance_draft_repricing q
            join public.remittance_line r on r.run_id = q.line_run_id and r.line_no = q.line_no
            where q.run_id = %(run)s)
          and not exists (select 1 from public.commission_invoice i
                          where i.id = c.invoice_id and i.run_id = %(run)s)""",
    # the rows the approval writes naming a ledger entry, each one foreign-key check by
    # ledger_entry_pkey: its lines (their entry), its lines undoing an earlier one (the entry they
    # undo) and its credit notes' allocations (the line each credits)
    "entry_refs": """
        select (select count(*) from private.remittance_draft_line l where l.run_id = %(run)s)
               + (select count(*) from private.remittance_draft_line l
                  where l.run_id = %(run)s and l.original_entry_id is not null)
               + (select count(*) from private.remittance_draft d
                  cross join jsonb_array_elements(coalesce(d.documents, '[]')) x
                  cross join jsonb_array_elements(coalesce(x -> 'allocations', '[]')) a
                  where d.run_id = %(run)s and x ->> 'kind' = 'credit_note'
                    and a ->> 'entry_id' is not null)""",
}


def _row_5_counts(run: str) -> dict[str, int]:
    out: dict[str, int] = {}
    with psycopg.connect(DB) as conn:
        for name, sql in ROW_5_COUNTS.items():
            row = conn.execute(sql, {"run": run}).fetchone()
            assert row is not None
            out[name] = int(row[0])
    return out


@pytest.fixture(scope="module")
def clawback(world: World) -> Clawback:
    """Row 6, then rows 5 and 3 on the world: the day's covers paid by the client one by one; 800
    more returns covered; 200 overrun advances planted; a new collection and the client's run
    (the claw-back takes the 1,000 open advances back); 1,000 of its lines' payments returned
    while it is in flight; its payout booked (the covers at the booking, its settlement)."""
    # the servicer's own account, from here on (« Règlement du client » is paid to it): none during
    # the history, so no file of it carried a sweep (book_payout debits the payouts only)
    own_account(world.tenant)
    payments_s = _client_payments(world)
    assert _day_covers(world) and all(
        c[0] not in {a for a, _c, _o in _open_advances(world)} for c in _day_covers(world)
    )
    # the second run's returns, debited for real: OPEN_ADVANCES - OVERRUNS more covers
    more = OPEN_ADVANCES - OVERRUNS
    day = world.day_date
    assert day is not None
    if more > 0:
        data = _returns_doc(
            world,
            _payments_of(
                world.collections[min(1, len(world.collections) - 1)],
                more,
                offset=DAY if RUNS == 1 else 0,
            ),
            day,
            "MORE",
        )
        _import_for_real(world, data, "retours-2.xml")
    _plant_overruns(world)
    open_before = _open_advances(world)
    assert len(open_before) == OPEN_ADVANCES, (len(open_before), OPEN_ADVANCES)
    assert sum(1 for _a, c, _o in open_before if c == "payout_overrun") == OVERRUNS
    # the claw-back run: a new collection, « Préparer maintenant », its prepare job timed
    collection = _collection(world, "CB")
    times: list[tuple[str, float]] = []
    job_reads: list[tuple[str, dict[str, TableReads]]] = []
    with frozen_statistics(*FROZEN):
        for t in FROZEN:
            forget_statistics(t)
        out = staff(
            world.tenant,
            "select public.request_remittance_run(%s, %s, 'EUR')",
            str(uuid.uuid4()),
            world.tenant["client"],
        )
        run = str(out["run_id"])
        _drain_remittances(times, job_reads)
        draft = run_row(run)
        assert draft["prepared_at"] is not None, draft["last_failure"]
        # « Avances » with the 1,000 open advances (the servicer's page, then the client's)
        page_s, page = _timed_page(
            world, "select public.client_advances(%s, null, true)", world.tenant["servicer"]
        )
        page_client_s, _ = _timed_page(
            world,
            "select public.client_advances(%s, %s, true)",
            world.tenant["servicer"],
            world.tenant["client"],
        )
        assert page["rows"], page
        since = paris_today()
        item = [
            {
                "run_id": run,
                "inputs_hash": draft["inputs_hash"],
                "net_text": str(draft["net_minor"]),
            }
        ]
        queued = staff(
            world.tenant,
            "select public.approve_remittance_runs(%s, %s)",
            str(uuid.uuid4()),
            json.dumps(item),
        )
        assert queued["results"][0]["status"] == "queued", queued
        _drain_remittances(times, job_reads)
        if revalidate_after_date_change(world.tenant, [run], since):
            _drain_remittances(times, job_reads)
    approved = run_row(run)
    assert approved["status"] == "approved", approved["last_failure"]
    taken = sum(1 for s in approved["settlement_plan"]["settles"] if s.get("kind") == "advance")
    # (row 5 tightened, N3 and round 2) what its reads follow, from its draft, before row 3
    counts = {**_row_5_counts(run), "invoice_refs": _invoice_refs(run)}
    # row 3: RETURNS_IN_FLIGHT of the run's own lines' payments returned while it is in flight (its
    # file downloaded, its debit not yet on a statement), then its payout booked
    flight: dict[str, str] = {}

    def returns_in_flight() -> None:
        data = _returns_doc(world, _payments_of(collection, RETURNS_IN_FLIGHT), day, "FLIGHT")
        flight["statement"] = _import_for_real(world, data, "retours-en-vol.xml")

    booking = _book_measured(world, run, returns_in_flight)
    with psycopg.connect(DB) as conn:
        at_reversal = int(
            one(
                conn,
                """select count(*) from public.client_advance a
                   join public.bank_transaction t on t.id = a.bank_transaction_id
                   where t.statement_id = %s""",
                (flight["statement"],),
            )
        )
    with psycopg.connect(DB) as conn:
        transfer = one(
            conn,
            "select id from public.bank_transfer where run_id = %s and kind = 'payout'",
            (run,),
        )
        covers_at_booking = int(
            one(
                conn,
                """select count(*) from public.client_advance
                   where transfer_id = %s and cause = 'remitted_reversal'""",
                (transfer,),
            )
        )
        settlements = int(
            one(
                conn,
                """select count(*) from public.commission_settlement
               where run_id = %s and document_kind = 'advance'""",
                (run,),
            )
        )
    print(
        f"\nthe claw-back run: {OPEN_ADVANCES} open advances ({OVERRUNS} overruns); jobs"
        f" {times}; « Avances »"
        f" {page_s:.3f}s (the client's {page_client_s:.3f}s); {taken} advances taken; its booking"
        f" {[(m['type'], m['funds'], round(m['s'], 2), m['functions']) for m in booking]};"
        f" covers at the"
        f" booking {covers_at_booking}, at the reversal {at_reversal}; settlement rows"
        f" {settlements}"
    )
    return Clawback(
        run,
        payments_s,
        open_before,
        times,
        page_s,
        page_client_s,
        taken,
        at_reversal,
        booking,
        covers_at_booking,
        settlements,
        job_reads,
        _lines(run),
        counts["invoice_refs"],
        counts,
    )


def _funds(c: Clawback) -> dict[str, tuple[int, float]]:
    (funds,) = [m for m in c.booking if m["type"] == "process_debits" and m["funds"]]
    return dict(funds["functions"])


def test_row_6_client_payments(clawback: Clawback) -> None:
    """§8.3 row 6: 1,000 record_client_payment calls, each < 200 ms."""
    times = sorted(clawback.payments_s)
    print(
        f"\nrow 6: {len(times)} calls, median {times[len(times) // 2] * 1000:.0f} ms, p99"
        f" {times[int(len(times) * 0.99) - 1] * 1000:.0f} ms, max {times[-1] * 1000:.0f} ms"
    )
    assert len(times) == DAY
    assert times[-1] < CLIENT_PAYMENT_S, times[-5:]


def _row_5_bounds(world: World, items: int) -> dict[str, float]:
    """Row 5's time bounds (CI rounds 3 and 4 of PR #53). The plain reference: the median, per
    item, of the last PLAIN_RUNS history runs' prepare and approval jobs (50k-line runs of the same
    world, measured in the same job, parallel query as the worker leaves it); the claw-back run's
    relative bound RELATIVE times that, at its items. The ceilings: the plan's figures (M2c-4's
    plain runs, 10.6 s and 6.1 s) times CEILING_FACTOR, fixed. A job's bound is the lower of the
    two."""
    plain = world.timings["history_jobs"][-PLAIN_RUNS:]
    out: dict[str, float] = {}
    for job, ceiling in (("prepare", PREPARE_S), ("approve", APPROVAL_S)):
        median = statistics.median(j[f"{job}_s"] for j in plain)
        per_item = statistics.median(j[f"{job}_s"] / j["lines"] for j in plain)
        out[f"{job}_plain"] = median
        out[f"{job}_relative"] = RELATIVE * per_item * items
        out[f"{job}_ceiling"] = ceiling
        out[f"{job}_bound"] = min(out[f"{job}_relative"], ceiling)
    return out


def _row_5_reads_over(
    job: str,
    reads: dict[str, TableReads],
    items: int,
    advances: int,
    counts: Mapping[str, int] | None = None,
) -> dict[str, list[tuple[str, int, int]]]:
    """The tables a row 5 job (`prepare` or `approve`) read beyond their bounds (APPROVAL_READS,
    PREPARE_READS; a table neither names, PER_CALL): per table, (what was counted, it, its
    bound) — its work (`rows`, or a tiny table's `scans`), its `index entries` (ENTRY_VERSIONS x
    the work's bound) and its `all scans` (reads_helpers.TableReads.over); `counts`: the run's
    (_row_5_counts, ROW_5_COUNTS; and `invoice_refs`, the rows the approval writes naming an
    invoice: _invoice_refs)."""
    spec = APPROVAL_READS if job == "approve" else PREPARE_READS
    over: dict[str, list[tuple[str, int, int]]] = {}
    for table, r in reads.items():
        # a temporary table by its name in any session's pg_temp schema
        found = spec.get(re.sub(r"^pg_temp_\d+\.", "pg_temp.", table), Reads()).over(
            r, items, advances, counts
        )
        if found:
            over[table] = found
    return over


def _reads_text(reads: dict[str, TableReads]) -> str:
    top = sorted(reads.items(), key=lambda x: -max(x[1].read, x[1].scans))
    return ", ".join(
        f"{t} {r.rows:,} rows / {r.entries:,} entries / {r.scans:,} scans"
        + (f" (tiny: {r.pages} pages)" if r.tiny else "")
        for t, r in top
    )


def test_row_5_the_claw_back_run(world: World, clawback: Clawback) -> None:
    """§8.3 row 5 [critic] F10: 50k new collections and 1,000 open advances under the claw-back
    clause, 200 of them payout_overrun on 50k-line runs: its prepare and approval within the plan's
    figures (M2c-4's measures, 10.6 s and 6.1 s), its settlement at the debit < 2 s (1,000
    settlement rows); « Avances » < 300 ms. (CI rounds 2-4 of PR #53; ADR-0014 « M2c-7f-2 — CI
    round 4 (PR #53) », founder question 1) the reads first, on every table, deterministic whatever
    the runner (the jobs serial; APPROVAL_READS, PREPARE_READS: per item, per advance, per what the
    run's draft counts (ROW_5_COUNTS); a table's rows, a tiny table's scans, a whole-table read's
    scans, the index entries at ENTRY_VERSIONS x that, every scan, the advances' own keys apart);
    then the times, a coarse guard: ≤ the plan's
    figures x CEILING_FACTOR, fixed, and ≤ RELATIVE x the same job's plain runs' median per item
    at the claw-back run's items."""
    prepares = [s for k, s in clawback.times if k == "prepare"]
    approvals = [s for k, s in clawback.times if k == "approve"]
    assert len(prepares) == 1 and len(approvals) >= 1, clawback.times
    b = _row_5_bounds(world, clawback.items)
    prepare_reads = [r for k, r in clawback.reads if k == "prepare"][-1]
    approve_reads = [r for k, r in clawback.reads if k == "approve"][-1]
    print(
        f"\nrow 5: {clawback.items} items, {clawback.taken} advances taken back,"
        f" {clawback.invoice_refs} invoice references approved, its counts {clawback.counts};"
        f" the plain runs"
        f" (last {PLAIN_RUNS}): prepare {b['prepare_plain']:.2f}s, approval"
        f" {b['approve_plain']:.2f}s; the claw-back prepare {prepares[0]:.2f}s (relative bound"
        f" {b['prepare_relative']:.2f}s, ceiling {b['prepare_ceiling']:.2f}s;"
        f" {prepares[0] / b['prepare_plain']:.2f} x plain), approval {approvals[-1]:.2f}s"
        f" (relative bound {b['approve_relative']:.2f}s, ceiling {b['approve_ceiling']:.2f}s;"
        f" {approvals[-1] / b['approve_plain']:.2f} x plain); reads: prepare"
        f" {sum(r.rows for r in prepare_reads.values()):,} rows ({_reads_text(prepare_reads)}),"
        f" approval {sum(r.rows for r in approve_reads.values()):,} rows"
        f" ({_reads_text(approve_reads)})"
    )
    # the reads first: a plan regression is one whatever the runner
    over = {
        "prepare": _row_5_reads_over(
            "prepare", prepare_reads, clawback.items, clawback.taken, clawback.counts
        ),
        "approve": _row_5_reads_over(
            "approve", approve_reads, clawback.items, clawback.taken, clawback.counts
        ),
    }
    assert over == {"prepare": {}, "approve": {}}, over
    assert prepares[0] <= b["prepare_bound"], (clawback.times, b)
    assert approvals[-1] <= b["approve_bound"], (clawback.times, b)
    assert clawback.taken == OPEN_ADVANCES, clawback.taken
    assert clawback.settlements == OPEN_ADVANCES, clawback.settlements
    calls, ms = _funds(clawback)["post_run_settlements"]
    assert calls == 1 and ms / 1000 < SETTLEMENT_S, (calls, ms)
    assert clawback.page_s < ADVANCES_PAGE_S and clawback.page_client_s < ADVANCES_PAGE_S, (
        clawback.page_s,
        clawback.page_client_s,
    )


def test_row_3_the_covers_at_the_booking(clawback: Clawback) -> None:
    """§8.3 row 3: a 50k-line run with 1,000 lines reversed in flight, its payout booked:
    cover_booked_run_reversals < 3 s (here the claw-back run's: the same funds pass)."""
    assert clawback.in_flight_covers_at_reversal == 0  # in flight: nothing remitted yet
    assert clawback.covers_at_booking == RETURNS_IN_FLIGHT, clawback.covers_at_booking
    calls, ms = _funds(clawback)["cover_booked_run_reversals"]
    assert calls == 1 and ms / 1000 < BOOKED_COVER_S, (calls, ms)


# ---------------------------------------------------------------------------------------------
# V3: the payout blockers' nested calls, a death recorded
# ---------------------------------------------------------------------------------------------


def test_v3_the_blockers_for_a_client_with_a_death(world: World) -> None:
    """V3 (7d-1 CC-1, plan R5): 5,000 calls of private.remittance_payout_blockers (as
    transfer_hold_reason makes them, in a plpgsql loop) for the world's client, with a death
    recorded (in a transaction rolled back): under 8 s (7d-1: 2.2-2.4 s on a small world)."""
    org, client = str(world.tenant["servicer"]), str(world.tenant["client"])
    loop = f"""do $$ declare v text[]; begin
                 for i in 1..{BLOCKER_CALLS} loop
                   v := private.remittance_payout_blockers('{client}', 'EUR', current_date);
                 end loop; end $$"""
    with psycopg.connect(ADMIN) as conn, conn.transaction(force_rollback=True):
        started = time.monotonic()
        conn.execute(loop)
        none_s = time.monotonic() - started
        evidence = one(
            conn,
            """insert into public.document (organization_id, client_organization_id, kind,
              storage_path, sha256,
                 mime_type)
               values (%s, %s, 'client_status_evidence', %s, repeat('e', 64), 'application/pdf')
                 returning id""",
            (org, client, f"client/test/{uuid.uuid4()}.pdf"),
        )
        conn.execute(
            """insert into public.client_status_event (organization_id, client_organization_id,
              kind, effective_date,
                 evidence_document_id, note, recorded_by)
               values (%s, %s, 'death', private.paris_today() - 1, %s, 'Décès (test d''échelle)',
                 %s)""",
            (org, client, evidence, world.tenant["staff"]),
        )
        blockers = one(
            conn, "select private.remittance_payout_blockers(%s, 'EUR', current_date)", (client,)
        )
        started = time.monotonic()
        conn.execute(loop)
        death_s = time.monotonic() - started
    print(
        f"\nV3: {BLOCKER_CALLS} blockers calls: no event {none_s:.2f}s, a death recorded"
        f" {death_s:.2f}s ({blockers})"
    )
    assert blockers, blockers
    assert death_s < BLOCKERS_S, death_s


# ---------------------------------------------------------------------------------------------
# Row 7: the hourly top-ups over 100 servicers
# ---------------------------------------------------------------------------------------------


def _owe(tenants: list[dict[str, Any]], amount: int) -> None:
    """Each servicer owes its dedicated account `amount` (+4679): a bank charge posted as the funds
    pass posts one (+4679 / -5120 ‖ +6270 / -4689, by ledger_post_set), in one transaction."""
    with psycopg.connect(DB) as conn, conn.transaction():
        conn.execute("select private.ledger_post_set_begin()")
        with conn.cursor() as cur:
            cur.executemany(
                """insert into pg_temp._lps_entry (entry_no, organization_id, entry_type,
                  effective_date,
                     idempotency_key, client_organization_id, source_type, source_id, reason)
                   values (%s, %s, 'bank_fee', private.paris_today(), %s, null,
                     'bank_transaction', %s,
                           'Frais de la banque (test d''échelle)')""",
                [
                    (n + 1, t["servicer"], f"fee:closeout:{uuid.uuid4()}", str(uuid.uuid4()))
                    for n, t in enumerate(tenants)
                ],
            )
            cur.executemany(
                """insert into pg_temp._lps_line (entry_no, line_no, book, amount_minor, currency,
                  bank_account_id)
                   values (%s, 1, 'due_to_servicer', %s, 'EUR', null), (%s, 2,
                     'client_money_cash', %s, 'EUR', %s),
                          (%s, 3, 'bank_fees', %s, 'EUR', null), (%s, 4, 'due_from_client_funds',
                            %s, 'EUR', null)""",
                [
                    (n + 1, amount, n + 1, -amount, t["bank"], n + 1, amount, n + 1, -amount)
                    for n, t in enumerate(tenants)
                ],
            )
        n = len(conn.execute("select * from private.ledger_post_set()").fetchall())
    assert n == len(tenants), n


def _hourly(tenants: list[dict[str, Any]]) -> tuple[float, list[float]]:
    """One `top_ups` message per servicer (as private.queue_top_ups sends them), the remittances
    queue drained by the worker's handler: the wall time, and each message's own."""
    with psycopg.connect(DB) as conn, conn.transaction():
        for t in tenants:
            conn.execute(
                "select pgmq.send('remittances', %s)",
                (Jsonb({"type": "top_ups", "organization_id": str(t["servicer"])}),),
            )
    times: list[tuple[str, float]] = []
    started = time.monotonic()
    _drain_remittances(times)
    return time.monotonic() - started, [s for k, s in times if k == "top_ups"]


def _top_up_state(tenants: list[dict[str, Any]]) -> dict[str, tuple[str, int, int]]:
    """Per servicer: its last outcome, its misses, its top-ups ordered."""
    with psycopg.connect(DB) as conn:
        rows = conn.execute(
            """select o.id::text, s.last_outcome, s.consecutive_misses,
                      (select count(*) from public.bank_transfer b
                       where b.organization_id = o.id and b.kind = 'top_up' and b.status =
                         'ordered')
               from public.organization o left join private.top_up_order_state s on
                 s.organization_id = o.id
               where o.id = any(%s::uuid[])""",
            ([str(t["servicer"]) for t in tenants],),
        ).fetchall()
    return {str(r[0]): (str(r[1]), int(r[2] or 0), int(r[3])) for r in rows}


def test_row_7_the_top_ups_over_100_servicers() -> None:
    """§8.3 row 7 [critic] F8: the top_ups job over 100 servicers, one transaction each: < 2 s in
    all; with one servicer's remit lock held by another session, the others complete and it is
    skipped (its miss recorded). « In all » is the job's: the handler's time summed over the 100
    messages. The wall time (printed) adds the queue consumer's own cost, a new connection per
    poll and per message (worker/src/collectoo_worker/runtime/queue.py), about 2 s for 100
    messages on this VM: not the job's, and the same for every queue
    (docs/benchmarks/remittances.md « M2c-7f-2, part 2 »)."""
    tenants = [bank_tenant() for _ in range(SERVICERS)]
    for t in tenants:
        own_account(t)
    _owe(tenants, 1_234)
    wall, each = _hourly(tenants)
    state = _top_up_state(tenants)
    assert set(state.values()) == {("done", 0, 1)}, state
    # again, one servicer's remit lock held by another session meanwhile
    _owe(tenants, 567)
    held, release = threading.Event(), threading.Event()
    skipped = str(tenants[0]["servicer"])

    def hold() -> None:
        with psycopg.connect(DB) as conn, conn.transaction():
            conn.execute("select pg_advisory_xact_lock(hashtext('remit:' || %s))", (skipped,))
            held.set()
            release.wait(60)

    holder = threading.Thread(target=hold)
    holder.start()
    try:
        assert held.wait(10)
        wall_held, _each_held = _hourly(tenants)
    finally:
        release.set()
        holder.join()
    state = _top_up_state(tenants)
    print(
        f"\nrow 7: {SERVICERS} servicers' top-ups in {wall:.2f}s (the messages' own"
        f" {sum(each):.2f}s, the"
        f" slowest {max(each):.3f}s); with one servicer's lock held {wall_held:.2f}s"
    )
    assert len(each) == SERVICERS, each
    assert sum(each) < TOP_UPS_S, (sum(each), wall)
    assert state.pop(skipped) == ("missed", 1, 1), skipped
    assert set(state.values()) == {("done", 0, 2)}, state


# ---------------------------------------------------------------------------------------------
# Row 8: the 5,000-payout funds pass, with the at-booking cover and the per-row run check
# ---------------------------------------------------------------------------------------------


def _batch_pass_functions(filed: dict[str, Any]) -> tuple[float, dict[str, tuple[int, float]]]:
    """test_debit_bookings_scale_integration's batch pass again (each PmtInf of the file debited as
    one batch line, the funds pass in one transaction rolled back, the statistics forgotten), run
    as the worker's role by the superuser's session with track_functions on: the functions' calls
    and times (the deferred checks forced first)."""
    org, tenant, payouts = filed["org"], filed["tenant"], filed["payouts"]
    frozen = (
        "public.bank_transfer",
        "public.transfer_file_item",
        "public.bank_line_booking",
        "public.client_advance",
        "public.remittance_run",
    )  # (scale-payouts' FROZEN)
    with (
        frozen_statistics(*frozen),
        psycopg.connect(ADMIN) as conn,
        conn.transaction(force_rollback=True),
    ):
        for t in frozen:
            forget_statistics(t)
        conn.execute("set local track_functions = 'all'")
        conn.execute("set local role postgres")
        st = _statement(conn, filed, "batch-functions.xml")
        for n, p in enumerate(payouts.payment_infos, start=1):
            conn.execute(
                """insert into public.bank_transaction (organization_id, bank_account_id,
                  statement_id, line_no,
                     dedup_key, direction, amount_minor, currency, booking_date, kind,
                       payment_info_id)
                   values (%s, %s, %s, %s, %s, 'debit', %s, 'EUR', private.paris_today(),
                     'batch_unsplit', %s)""",
                (org, tenant["bank"], st, n, f"t:{st}:{n}", p.ctrl_sum_minor, p.pmt_inf_id),
            )
        conn.execute(
            """update public.bank_statement set status = 'imported', from_date =
              private.paris_today(),
                 to_date = private.paris_today(), opening_booked_minor = 0, closing_booked_minor =
                   0, counts = '{}',
                 finished_at = now() where id = %s""",
            (st,),
        )
        started = time.monotonic()
        run_process_debits(conn, {"organization_id": org, "funds_after": None})
        conn.execute("set constraints all immediate")
        elapsed = time.monotonic() - started
        functions = _functions(conn)
        conn.execute("reset role")
    return elapsed, functions


@pytest.fixture(scope="module")
def payouts(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    """scale-payouts' fixture: PAYOUTS clients' runs approved through the jobs, the file of their
    payouts written and downloaded (test_debit_bookings_scale_integration._file_payouts)."""
    return _file_payouts(tmp_path_factory, PAYOUTS, 0, "closeout-payouts")


def test_row_8_the_funds_pass_after_7a(payouts: dict[str, Any]) -> None:
    """§8.3 row 8 [critic] F17: the 5,000-payout funds-pass chunk of scale-payouts (24.0 s before
    7a) with the at-booking cover (cover_booked_run_reversals, one call for the chunk's runs) and
    the per-row run check (remittance_run_booked_cover: one deferred check per run set booked):
    ≤ 24 s x 1.1 — else V2 (the run check made statement-level). Then V3: the same pass again
    with track_functions, where the time goes (ledger_post_set's pooled-dimension lookup among
    it)."""
    elapsed, booked, reads, seq_reads, temp = _batch_pass(payouts)
    again_s, functions = _batch_pass_functions(payouts)
    print(
        f"\nrow 8: the {PAYOUTS}-member batch line's funds pass {elapsed:.1f}s (reads {reads},"
        f" by sequential"
        f" scans {seq_reads}, temporary bytes {temp}); again with track_functions {again_s:.1f}s:"
        f" {functions}"
    )
    assert booked == PAYOUTS
    assert elapsed <= FUNDS_PASS_S, elapsed
    calls, _ms = functions["run_booked_cover_check"]
    assert calls == PAYOUTS, functions  # one deferred check per run set booked
    assert functions["cover_booked_run_reversals"][0] == 1, functions
