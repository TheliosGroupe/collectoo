# Payments benchmarks (M2b)

## Statement import (M2-07, M2b-2)

`worker/tests/test_statement_scale_integration.py` generates a synthetic camt.053 statement
(`synth camt053` mix: structured and typed RF references, invoice numbers, free text, batch bookings
split or not, returns, fees, our refunds, pending entries, identical twins) over 5 booking days,
uploads it through the commands as an ops manager and runs the payments job on it, then imports the
same lines again in another file. CI runs it at 50,000 lines; `STATEMENT_LINES=100000` for the
benchmark below.

The job is one transaction: download, check the SHA-256, parse (streaming lxml), COPY the lines into
`private.bank_import_stage`, then `private.ingest_statement`: set-based dedup against the account's
earlier lines, insert the lines, one `payment` per credit a debtor paid, **one `cash_in` entry per
booking day** through `private.ledger_post_set`, I11 and I9 checks. Every query after the load starts
from analysed temp tables or a unique index, so plans do not depend on the statistics of the tables
just loaded (the 100k run below was made right after `supabase db reset`).

### Result (2026-11-08, cloud session VM: 4 vCPU, 16 GB RAM, local Supabase stack)

| Statement | Lines | File | Job | of which download / parse / COPY / ingest | Payments | `cash_in` entries |
|---|---|---|---|---|---|---|
| 100k, fresh database | 100,000 | 70 MB | **17.0 s** | 0.3 / 5.8 / 0.3 / 10.4 s | 96,708 | 5 |
| the same lines again (other file) | 100,000 | 70 MB | **7.6 s** | 0.4 / 6.0 / 0.3 / 0.8 s | 0 | 0 |
| 50k (CI size, full integration suite) | 50,000 | 35 MB | **9.1 s** | 0.2 / 3.0 / 0.2 / 5.7 s | 48,368 | 5 |
| the same lines again (other file) | 50,000 | 35 MB | **4.1 s** | 0.3 / 2.9 / 0.2 / 0.6 s | 0 | 0 |

- After the M2b-2 review fixes (each line keeps its entry reference, indexed; new lines are probed
  for an entry already imported, one index lookup per line whatever the statistics say), right after
  `supabase db reset`: 100k job **17.6 s** (0.4 / 6.0 / 0.4 / 10.8 s), the same lines again **8.1 s**
  (ingest 1.0 s); 50k in the full integration suite 9.7 s (ingest 6.2 s), again 4.2 s. The entry
  lookup alone: 134 ms for 100k new lines, 1.8 ms for a 500-line day, against an unanalysed table
  of 1.1M lines (a hash join would read every line of the account, however old).
- Parsing alone: 5.6 s for 100k lines, **peak memory 111 MB** (elements freed as they are read).
- The upload commands (`create_statement_upload`, `submit_statement_import`) take milliseconds and
  run under the API's `statement_timeout = 8s` in the tests.
- Design estimate (§8.3): parse 5–10 s, ingest 5–10 s for 100k lines. Most of the ingest is the
  97k `payment` rows (row triggers: guard and change log) and the 100k `bank_transaction` rows with
  their indexes; the ledger work is 5 entries of 2 lines.

## Matching (M2-08, M2b-3)

`worker/tests/test_matching_scale_integration.py` boards 50,000 files from the synthetic EU loan tape
(the M1-21 path: upload, mapping, commit, confirmation with openings and RF references), imports a
statement of 13,500 earlier payments by RF (what teaches the IBAN memory), then a 50,000-credit
statement in the design §13 mix (`synth.reconciliation`: structured RF, RF in the text, bare
bodies, invoice or loan numbers backed by the payer's name or the exact balance, repeat IBANs, 4 %
unmatchable). The import queues the `payments.match` job; the test scores the database's decisions
against the truth. `MATCH_FILES` / `MATCH_CREDITS` change the sizes.

The job is one transaction: lock the waiting payments; read their signals in Python; load only what
they point to (RF references by unique index; invoice and file numbers through an analysed temp
table joined on the `private.ref_key` expression indexes; IBAN memory; then those files' items,
balances, parties and pending payments, again from an analysed temp table); rules R1–R4; for the
payments left, files whose balance equals the amount (one aggregate of the servicer's receivables)
and a word index of the servicer's party names; R5–R6; COPY the decisions and apply them set-based
(gating, payment rows, `payment_match`, IBAN memory, candidates).

### Result (2026-11-09, cloud session VM: 4 vCPU, 16 GB RAM, local Supabase stack)

| Run | Payments × files | Automatic | Wrong | Queue | Match job | load / rules / remainder load / apply |
|---|---|---|---|---|---|---|
| first version | 50,000 × 50,000 | 48,219 (96.4 %) | 0 | 1,781 | 29.4 s | 4.8 / 0.7 / 1.9 / 21.3 s |
| IBAN shape check in SQL, name word index | 50,000 × 50,000 | 48,245 (96.5 %) | **0** | 1,755 | **18.8 s** | 5.0 / 0.9 / 1.7 / 11.2 s |
| 5,000 × 5,000 | 5,000 × 5,000 | 4,813 (96.3 %) | 0 | 187 | 3.0 s | 0.7 / 0.1 / 0.1 / 2.2 s |
| before the review fixes (re-run, fresh stack) | 50,000 × 50,000 | 48,257 (96.5 %) | 0 | 1,743 | 17.6 s | 4.5 / 1.1 / 2.0 / 10.0 s |
| review fixes: file locks, keyed gating, chunks of 50k | 50,000 × 50,000 | 48,238 (96.5 %) | **0** | 1,762 | **18.9 s** | 4.7 / 1.1 / 2.0 / 11.1 s |

- 50,000 credits imported and matched end to end: 52.4 s (import job ≈ 17 s as above, then the match
  job); the 13,500 earlier credits: 8.0 s. The 50k boarding before it: 73 s.
- **Apply** is mostly the 48k `payment` updates (row triggers: guard, touch, change log: 5.8 s) and
  48k `payment_match` inserts with their foreign keys (1.7 s); gating 0.8 s. A mod-97 IBAN check per
  row in SQL cost 7.7 s: the memory now checks the IBAN's shape, the worker its digits.
- **Name search:** a GIN trigram search per payer cost 7 ms (index forced) to 110 ms (the planner
  chose a sequential scan): minutes for thousands of payers. The job builds a word index of the
  servicer's party names instead (1.7 s with the balance aggregate). The GIN index serves the ops
  search (`search_payment_files`: 14 ms by reference, 44 ms by name at 50k files).
- **Queue reads** at 63,500 payments, as an ops manager with RLS and `statement_timeout = 8s`:
  `payment_queue` 120–140 ms per page (tab « à traiter », « rapprochés » over 61k rows, a filtered
  last page), `statement_match_counts` 91 ms for two statements of 50k and 13.5k payments.
- **Eval in Python** (`make eval`, CI `py` job): 100,000 credits × 50,000 files: world 8 s,
  matching 16 s, **95.5 % automatic, 0 wrong, 4.5 % queued**, every queued credit with its expected
  reason. Through the database (integration test, 600 files, 1,500 credits): 95.5–95.6 %, 0 wrong.
  After the review fixes (ADR-0013, M2b-3 review fixes; hard cases added to the statement): world
  7 s, matching 11 s, **96.0 % automatic, 0 wrong, 0 policy violations, 4.0 % queued**; the
  database runs above were not repeated.
- Design estimate (§8.4): 10–20 s for 100k lines against 500k references.

### Review fixes (2026-11-09)

- **Gating locks the run's files** (`FOR KEY SHARE`, in id order) so that a hold placed or lifted, or a batch
  rolled back, during the run is never missed: +0.1–0.3 s at 31k files (the payment updates' foreign keys
  took the same locks later anyway).
- **Keyed gating.** A first version built the gating table in one statement of left joins over aggregates.
  After the other integration tests (statistics of `payment` taken while the new payments were all
  unmatched), the planner estimated « payments already matched to these files » at one row and rescanned
  that aggregate for each of 31k files: apply 41.7–44.0 s instead of 9.9 s (same sequence before the
  fixes). The run's files are now a keyed, analysed table filled by one aggregate per fact, every join on
  an indexed key: apply 10.9–11.1 s in that sequence and alone.
- **`NOT IN (subquery)` → `NOT EXISTS`:** 250k rows × 4k outer rows (default `work_mem`): `NOT IN`
  (plain subplan, the hash limit passed) 40.0 s; `NOT EXISTS` (hash anti-join, with or without
  statistics) 25 ms.
- **Chunks:** one job takes at most 50,000 payments (`MATCH_CHUNK`) and queues the rest; at exactly 50k
  a second job finds nothing (a few ms).
- **Queue reads** at 63,500 payments (1,757 to process, 61,743 ready), ops manager, RLS: « à traiter »
  first page 5–10 ms (was 94–116 ms: the whole payment history was filtered), by reason 5 ms (was 92 ms),
  last page 6 ms, by client 230 ms (RLS on `account` for each candidate file read, see « Next »);
  « rapprochés » 68–82 ms (was 112 ms), last page 157 ms. pgTAP 012 pins it: a page reads ~30 buffers
  with 5,000 older payments and no fresh statistics (343 before).
- Unrelated, seen while measuring: `private.ingest_statement` of a 50k statement takes 28 s after the
  other integration tests and ~105 s once four 50k worlds are loaded (8 s on a fresh stack), with or
  without the queue's new indexes: to profile before production volumes (M2b-2).

## Allocation (M2-09, M2b-4)

`worker/tests/test_allocation_scale_integration.py` boards 50,000 files from the synthetic EU loan tape (as the
matching benchmark: consumer and professional loans with principal, accrued interest, other balances and a balancing
line), imports a 50,000-credit statement paying each file by its structured RF reference (partial 10–60 %, the exact
balance, more than the balance, half), matches it, then runs the `payments.allocate` jobs: 10,000 payments per job and
transaction, the continuation queued. It checks set-based that Σ received = Σ allocated + Σ unallocated, that no
receivable an allocation credited is below zero, that client money is closed (Σ5120 + Σ4710 + Σ4670 = 0), that every
allocation entry has its client notification, and that no consumer loan's unclassified amount was paid. `ALLOC_FILES`
changes the size.

Each job: the allocation lock; the ready payments in processing order, their files locked `FOR KEY SHARE`, the
payments `FOR UPDATE SKIP LOCKED`; the files' receivables as per-date balance profiles (one aggregate over an analysed
temp table of the files); the plans in Python; COPY; `private.post_allocations` (set-based checks, one entry per
payment and file through `ledger_post_set`, plan headers, notifications, payment states).

### Result (2026-11-09, cloud session VM: 4 vCPU, 16 GB RAM, local Supabase stack)

| Run | Payments | Entries | Jobs | Per job: load / plan / post | Total |
|---|---|---|---|---|---|
| first version | 50,000 | 50,000 | 5 × 10k | 1.1 / 0.3 / 8.9 s | **51.9 s** |
| notifications without foreign keys, positions by index (full integration suite, after the other 50k runs) | 50,000 | 50,000 | 5 × 10k | 1.1–1.3 / 0.3–0.4 / 8.2–9.0 s | **50.4 s** |
| before the review fixes, fresh database (same session as the next row) | 50,000 | 50,000 | 5 × 10k | 1.1–1.4 / 0.3–0.4 / 8.8–9.3 s | **53.3 s** |
| review fixes (item-level backstop: one keyed lateral lookup per payment and item; releases as a set), fresh database | 50,000 | 50,000 | 5 × 10k | 1.1–1.3 / 0.3–0.4 / 8.2–9.0 s | **50.8 s** |
| review fixes, full integration suite (after the other 50k runs) | 50,000 | 50,000 | 5 × 10k | — | **50.2 s** |
- **Review fixes:** the item-level backstop of `post_allocations` (no item below what it owes as a whole) costs no
  measurable time (within run-to-run noise). The file page's payment list (`account_detail`) was a sequential scan of
  every payment (an OR over an IN subquery): 36.6 ms at 50,013 payments, 23.6 ms with a parallel scan at 164,400; two
  index lookups now: 0.5 ms and 0.1 ms. Observation, same code: on a fresh database where the ten small allocation integration tests ran first,
  the 50k import + match took 252 s instead of 23 s (stale statistics of tables analysed while tiny; see PROGRESS
  « Next », ingest at volume).
- **Where the time goes** (one 10k job, 7,674 entries, `pg_stat_statements` with nested statements, first version):
  `ledger_post_set` 4.8 s — of which the deferred per-entry checks at commit 2.35 s (**0.31 ms per entry**: design risk
  R1 estimated 0.2–0.4 ms; checks I2–I6 by key lookups), the entry insert with its foreign keys and guard 1.1 s, the
  request checks of `_lps_e` 0.5 s; the 10k payment updates 1.4 s (row triggers: guard, change log); the client
  notifications 0.5 s (five foreign-key checks per row); plan headers 0.2 s; the 1343-1 re-check below 0.1 s.
- **Fixes:** `client_notification` without foreign keys (a set-based guard with key lookups checks the same references,
  as `ledger_posting`): notifications 0.5 → 0.1 s per 10k; payment positions read by one index lookup per payment
  (lateral) instead of a join whose plan depended on the statistics of entries posted a moment ago.
- **R1 verdict:** the per-entry checks are within the design's estimate (~11 s per 50k) and run in the background job,
  10k at a time (the allocation lock is held ~10 s per chunk; ops commands wait at most 2 s, then « réessayez »). The
  whole posting path is above the design's 20–30 s for 50k; the statement-level fallback is not needed yet (open
  question in PROGRESS).
- Design estimate (§8.5): ~50k entries and ~350k postings in 20–30 s.


## Receipts (M2-10, M2b-5)

`worker/tests/test_receipts_scale_integration.py` boards `RECEIPT_FILES` files from the synthetic EU loan tape (as the
M2-09 run), pays each by its RF reference (partial, exact and over amounts), imports, matches and allocates them with
the receipt jobs left aside (as before receipts existed), then runs the migration's backfill
(`private.queue_receipt_backfill`: one job per 200 payments) and the `payments.receipts` jobs. It checks set-based that
every payment on a file has exactly one receipt number with one version (v1), totals adding up to the payment, a PDF
hash per version. CI runs it at 5,000 files (`RECEIPT_FILES=5000` in the `scale` job); 50,000 is the benchmark.

A job is one transaction under the servicer's receipts lock: `receipt_prepare` (payloads built in SQL from the ledger,
the versions due, numbers drawn), rendering one PDF at a time (reportlab, invariant, uncompressed, DejaVu Sans
subsets) while up to 8 uploads to Storage run alongside on a kept-alive HTTP client, then `receipt_issue` (documents
and receipts).

### Result (2026-11-09, cloud session VM: 4 vCPU, 16 GB RAM, local Supabase stack)

| Run | Receipts | Jobs | Per job: prepare / render + store / record | Total | Per receipt |
|---|---|---|---|---|---|
| uploads one after the other (2,000 files) | 2,000 | 10 × 200 | 0.14 / 4.3 / 0.03 s | 44.1 s | 22.0 ms |
| 8 uploads alongside the rendering (2,000 files) | 2,000 | 10 × 200 | 0.15 / 1.9–2.0 / 0.03 s | 22.5 s | 11.3 ms |
| **50,000 files** (boarded, imported, matched, allocated in 153 s) | 50,000 | 250 × 200 | 0.16–0.18 / 1.8–2.1 / 0.04 s | **578.4 s** | **11.6 ms** |

- **Where the time goes:** rendering, ~9 ms a receipt on one core (two font subsets of ~36 KB each are built per PDF);
  the SQL is ~1 ms a receipt (prepare and record), the uploads overlap the rendering. A PDF is ~87 KB (uncompressed,
  for bytes that do not depend on the zlib build): ~4.3 GB per 50,000 receipts.
- **Design risk R8** estimated 20–40 min for 50k receipts: ~10 min, in background jobs that never hold the allocation
  lock. Receipts of one servicer are issued one job at a time (one number counter); several servicers run in
  parallel. Faster later if needed: render in a process pool (4 cores), or lighter font subsets.
- **Allocation unchanged by the receipt triggers** (M2b-5, fresh database): the 50k allocation run posts 8.2–9.2 s per
  10k job as before (the statement-level triggers on `ledger_entry` and `payment` add one `pgmq.send` per 200
  payments); the test's total, 56.9 s, also counts taking the 250 receipt jobs off the queue unrun.
- **Review fixes (2026-11-09, 5,000 files, fresh database):** `receipt_payload` now uses keyed lookups whatever the
  statistics (hash and merge joins off): before the tables were analysed, its totals scanned every posting and
  `receipt_prepare` took 0.64–0.83 s a job of 200 (0.58 s against 0.13 s with the statistics wiped and restored in one
  transaction); now 0.07–0.13 s a job either way. The payer rule (`private.payer_is_party`, plpgsql) costs ~46 µs a
  party (the word-set comparison it replaces ~175 µs). Rendering is unchanged (1.99–2.69 s a job); the 5,000-file
  test passes in 79.8 s.
- **Client feed** (`client_payment_feed`, review #10), 60,000 notifications of one client, measured with the
  plpgsql generic plan in use: 8.4–12.5 ms a page for a reader limited to a portfolio that holds only the oldest 50
  rows (the client index is walked to them), 2.3–2.6 ms for staff after a cursor 50,000 rows deep, 3.7–4.2 ms for that
  reader's last page. No other index or query shape needed at this size.

## Returns and nightly checks (M2b-6)

`worker/tests/test_allocation_scale_integration.py` continues after its 50k allocations: one statement takes back 2 %
of the payments (1,000 full returns, by each payment's end-to-end id), imported then linked by `payments.process_debits`
(each payment's allocation reversed at the return date, its `cash_out`, `returned`, the client's notifications), then
`private.run_payment_checks` runs over the whole servicer (50,000 payments). Same CI job (`scale`), ~25 s more.

### Result (2026-11-09, cloud session VM: 4 vCPU, 16 GB RAM, local Supabase stack)

| Step | Size | Time |
|---|---|---|
| Allocation (unchanged by M2b-6: `post_allocations` redefined with one more keyed lookup) | 50,000 payments, 5 jobs | 57.7 s (post 8.2–9.4 s per 10k) |
| Returns statement imported + linked (job `process_debits`) | 1,000 returns | 21.2 s at first, 24.8–29.6 s after the review fixes; the job itself 2.5 s (~3 ms a return in SQL), the rest is the import |
| Nightly checks | 50,000 payments, ~350,000 postings | 1.6 s, 1.7–1.8 s after the review fixes (one statement, one snapshot); 0 violations |

- Review fixes (same VM, rolled-back fixtures):
  - `debit_link_options` with 20,000 payments on one bank account: 415–463 ms → 8.4–16.5 ms a call (the page makes one
    per line shown, up to 20).
  - `debit_candidates`: 3,000 lines 530–592 ms → 53–63 ms; 20,000 lines 22.9–25.2 s → 0.42–0.79 s.
  - `process_debits` chunk 2,000 (was 20,000): 2,000 returns in 6.5 s end to end (SQL 5.7 s), 83 s when one line is refused
    and the chunk is retried line by line (1,999 posted, 1 to ops); all far below the queue's 300 s visibility timeout.
- Returns arrive a few a day in practice; the job is bounded (2,000 lines per run, continuation) and holds the
  allocation lock only while it posts. If volumes need it: reverse set-based (one `ledger_post_set` call for every
  reversal) instead of one `ledger_reverse` per entry.
- The other scale runs on the branch merged with main (same VM) are unchanged: statement 50k imported in 19.8 s
  (ingest 6.4 s), re-import 4.3 s; matching 50k imported + matched in 29.8 s (apply 11.6 s); receipts 5k in 56.8 s
  (11.4 ms each). One earlier matching run took 475 s to ingest while the VM's disk was full (orphaned storage objects
  from earlier runs); with space freed it ran as above.

## Plan robustness (2026-11-09, migration `20261110130000`)

The CI scale job met plans that rested on fresh statistics: `private.payment_positions` took 439 s for a 10k-payment
allocation chunk and `private.bank_import_entry_known` 133 s for a 50k import. `enable_hashjoin = off` /
`enable_mergejoin = off` forbid join methods, not a join order: with a table loaded and not analysed yet, the forced
nested loop started from the wrong side. The migration makes the order structural (keyed laterals that cannot be pulled
up, `LIMIT` or `OFFSET 0`; correlated scalar lookups by key; a lateral or subquery holding only the key, so no other
index can serve it); where one pass is the right plan, nested loops are forbidden instead (a hash join). Same results:
pgTAP compares every redefined function with a copy of the body it replaces (positions, unassign, receipt payloads byte
for byte and their golden hashes, payment pages, the debit job's candidates, the statement-import lookups with
multiplicity).

Adverse states, set on purpose (perf stack, same VM; the database after the scale tests: 117k payments on files,
1.27M postings, 169.5k bank lines; statistics changed inside a transaction, rolled back). « Zero density » is a table
analysed while its pages held no visible row (emptied then vacuumed, or analysed during an uncommitted load): the planner
counts one row whatever the table holds, and every index scan costs about the same.

| Function | State | Before | After |
|---|---|---|---|
| `payment_positions` | `ledger_entry` never analysed, 10k postings in the 4710 pool, 10k payments | 222.4 s | 0.06 s |
| allocation scale test | the same state, every run | 543 s for 30k (over its 240 s budget) | 58–69 s for 50k |
| `unassign_payment` (its 4710 sum) | any | the whole pool (10k postings, 26 ms, growing) | 0.24 ms |
| `receipt_payload` | `ledger_entry` not analysed | 3,000 payloads 67.3 s | 0.84 s |
| `receipt_payload` | `account`, `claim_item`, `party`, `account_party` at zero density | 50 receipts 10.9 s (`55b594b`) | 15 ms; 2,000 in 0.48 s |
| `bank_import_entry_known` | the account estimated at 1 line (13.5k in fact), 50k import | ingest 117.4 s | 6.5–6.9 s |
| `bank_import_entry_known` | a 63.5k-line account analysed as 3 bank entries (batch bookings), no page all-visible | 300 new lines 7.5 s (`55b594b`, ~21 min for 50k) | one pass (hash semi-join) |
| `bank_import_entry_known` | `bank_transaction` at zero density, 50k lines on 25 entries | 2,001 new lines 66 s with a probe kept to the index (`f8271de`, ~27 min for 50k); 4.5 s as merged | 41 ms (hash semi-join) |
| `bank_import_lines_elsewhere` | `bank_transaction` stale, 50k CSV lines | 196.8 s | 0.07 s |
| `bank_import_lines_elsewhere` | `bank_transaction` at zero density, 50k CSV lines against a 63.5k-line account | 282.7 s (as merged); `55b594b` 1.9 s for 300 lines (~5 min for 50k) | 89 ms (hash join) |
| `payment_detail` | `ledger_entry` never analysed | 200 pages 0.58 s | 0.42 s |
| `payment_detail` | every table it reads at zero density | 1 page > 300 s (cancelled) | 3.7 ms a page (2,000 in 7.3 s) |
| `debit_candidates`, refund lookup | 2,000 refund lines, 20k refunds at zero density / analysed at 20 refunds | 4.5 s / 0.88 s | 3.5 ms / 3.5 ms |
| `debit_candidates`, payment lookups | 2,000 returns naming payments, `payment` and `bank_transaction` at zero density | > 120 s (cancelled) | 14.3 s (see below) |
| `debit_candidates`, final query | 1,244 lines, every table at zero density (169k payments) | 10.0 s (plain left joins: 145M rows removed) | 0.41 s (keyed laterals) |

- `55b594b` is the first version of this migration (never merged); the verifier's review found its probes still
  depended on estimates (a `LIMIT 1` divides a scan's cost by the rows it expects: on batch-booked lines a seq scan per
  new line looked cheaper; `= any (others)` read a whole index per line at zero density). A second review found that
  forcing the probe onto an index was not enough either: at zero density the planner chose an index where the account
  is not the leading column and read every line of the account per new line. Both statement-import checks are now hash
  joins (one pass over each side, nested loops and merge joins off), whatever the statistics. 016 checks them by what
  they read (`pg_stat_xact_user_tables`): the account's lines read in one pass (`55b594b`: 301 seq scans, 1.8M rows),
  the other accounts' lines in one pass (`55b594b`: 5,000 index probes).
- `payment_detail`: the lists ordered by a date then the id read their rows in a key-only subquery: with the order
  passed down, a table at zero density was read whole through its primary key (188 ms a page with the keyed lookups
  alone).
- Left as it was: in `debit_candidates`, the line a return names by its bank transaction id is found on (bank account,
  tx id); at zero density every index led by or holding the bank account costs the same, and the planner may read the
  account's lines for each such return (394 of the 2,000 returns above: the 14.3 s). Bounded by one chunk (2,000 lines),
  and only until `bank_transaction` is analysed.
- `debit_link_options` (reviewed, unchanged): at most 60 payments, then their positions in one call; what remains linear
  is the index range of the bank account's payments up to the line's date, sorted for « same amount first » (8–17 ms
  at 20k payments, measured in the M2b-6 review).
- Scale tests after the migration (clean `supabase db reset`, one pytest run in CI order, `RECEIPT_FILES=5000`): 5
  passed in 506.9 s. Allocation 50k in 58.7 s (post 8.6–9.5 s per 10k chunk, with `ledger_entry`'s statistics cleared);
  1,000 returns 22.7 s; nightly checks 1.6 s. Matching: 50k imported + matched in 32.7 s (ingest 6.8 s, the account
  estimated at 3 lines before it). Receipts: 25 jobs in 55.2 s (prepare 0.09–0.10 s per 200). Statement: 20.6 s
  (ingest 7.0 s), re-import 4.3 s. Boarding 50k: 88 s.

## Our references in CSV labels (M2c-7e-2, 2026-11-26, same VM, the main stack alone, right after `supabase db reset` with CI's logging settings)

What M2c-7e-2 puts on the statement import (ADR-0014 « M2c-7e-2 »):
- **The CSV parser**: per line whose « référence de bout en bout » column is empty or absent, one regular expression
  over the upper-cased label (the first whole token of our form, `RMT`/`SWP`/`TOP` and 12 hexadecimal digits); the
  stage gains one column. A camt.053 import reads nothing new (its stage never holds a candidate).
- **`private.ingest_statement`**: one pass over the stage for the candidate's form (`line_invalid`), then — only when
  the stage holds a candidate — one probe per candidate by the unique `bank_transfer.end_to_end_id` (behind an
  `offset 0` fence) to drop those that are not a transfer of the account; the classifier reads one more argument.
- **The debit job** is queued for an import that holds such a line (its count `label_references`); its candidates gain
  the kind in both branches.

The scale job's command as `ci.yml` runs it (`RECEIPT_FILES=5000`), right after `supabase db reset`: **15 passed** in
1,440.3 s (10:39–11:03 UTC). The imports it times:
- the matching run's statement, **50,000 CSV credits imported + matched in 46.2 s** (ingest 9.6 s; the account
  estimated at 1 line before it; 7e-1: 42.5 s), the 13,500-credit history 11.9 s (12.8 s); automatic 0.9684, 0 wrong
  (7e-1's runs: 0.9685; the generator writes no token of our form and the tenant has no transfer to keep one);
- the allocation run's 50,000 credits imported + matched in 32.1 s (33.0 s), allocated in 78.7 s (75.9 s);
- the 50,000-line camt.053: the import job **29.4 s** (parse 4.8 s, ingest 9.8 s), the same lines again 7.7 s (ingest
  1.7 s);
- 1,000 returns imported and linked in 25.3 s (29.0 s).

**Stale statistics** (`worker/tests/test_label_reference_reads_integration.py`, the db job): with `bank_transfer`,
`bank_transaction` and the probe tables planted (10,000 rows each, keys' `n_distinct` pinned to 2, generic plans), the
import of three credits citing a real reference, a look-alike and another account's reads no more than the same import
of the same lines staged without a candidate, plus 60 rows of any watched table (its CSV duplicate checks read the
account's and the other accounts' lines in one pass since M2b-6, by design); the existence probe unkeyed
(`y.end_to_end_id || ''`) read 20,025 `bank_transfer` rows against none.

### Review round 1 (M2c-7e-2 review fixes, 2026-11-26, same VM, the main stack alone, right after `supabase db reset`)

What round 1 changes on the statement import (ADR-0014 « M2c-7e-2 review fixes »): the CSV parser stages every whole
token of our form of a label (each once, in the label's order: `label_references text[]`), not only the first, and
reads a « référence de bout en bout » cell reading NOTPROVIDED as none; `private.ingest_statement` keeps, per staged
line with candidates, the first that is a transfer of the account — one keyed probe per candidate (by the unique
`bank_transfer.end_to_end_id`, behind its `offset 0` fence) instead of one per line. A file with no token of ours
(every volume run) reads nothing new.

The scale job's command as `ci.yml` runs it (`RECEIPT_FILES=5000`), right after `supabase db reset`: **15 passed** in
1,496.3 s (13:03–13:28 UTC). The imports it times:
- the matching run's statement, **50,000 CSV credits imported + matched in 42.9 s** (ingest 9.2 s; the account
  estimated at 1 line before it; 7e-2: 46.2 s), the 13,500-credit history 12.0 s (11.9 s); automatic 0.9684
  (48,418), 0 wrong (7e-2: 0.9684);
- the allocation run's 50,000 credits imported + matched in 33.5 s (32.1 s), allocated in 73.4 s (78.7 s);
- the 50,000-line camt.053: the import job **28.4 s** (parse 4.7 s, ingest 10.1 s; 29.4 s), the same lines again 7.4 s
  (ingest 1.8 s);
- 1,000 returns imported and linked in 29.0 s (25.3 s).

**Stale statistics** (`worker/tests/test_label_reference_reads_integration.py`, the db job): the import now stages
five candidates on its three lines (a look-alike then a real reference of the account, a look-alike, another
account's then a look-alike) and is bounded absolutely on `bank_transfer` — at most one row per candidate — besides
the relative bound for the rest; the existence probe unkeyed (`y.end_to_end_id || ''`) read 50,162 `bank_transfer`
rows against that bound of five.

### Review round 2 (M2c-7e-2 review fixes, 2026-11-26, same VM, the main stack alone, right after `supabase db reset` with CI's logging settings)

What round 2 changes on the statement import (ADR-0014 « M2c-7e-2 review fixes », round 2): the CSV parser no longer
reads a `/REF` marker as the end-to-end id of a line whose « référence de bout en bout » cell reads NOTPROVIDED (one
more boolean per line; the `/REF` token of ours is then a candidate like any other), and computes that line's
fingerprint from the cell as before 7e-2. No SQL body changed: the import reads exactly what round 1's did.

The scale job's command as `ci.yml` runs it (`RECEIPT_FILES=5000`), right after `supabase db reset`: **15 passed** in
1,706.3 s (15:10–15:38 UTC). The imports it times:
- the matching run's statement, **50,000 CSV credits imported + matched in 44.9 s** (ingest 9.0 s; the account
  estimated at 1 line before it; round 1: 42.9 s), the 13,500-credit history 11.0 s (12.0 s); automatic 0.9686
  (48,430), 0 wrong (round 1: 0.9684);
- the allocation run's 50,000 credits imported + matched in 34.1 s (33.5 s), allocated in 78.7 s (73.4 s);
- the 50,000-line camt.053: the import job **28.0 s** (parse 5.2 s, ingest 9.2 s; 28.4 s), the same lines again 7.0 s
  (ingest 1.6 s);
- 1,000 returns imported and linked in 26.9 s (29.0 s).

**Stale statistics**: no read is new or changed in this round; `worker/tests/test_label_reference_reads_integration.py`
(the db job) passed unchanged.

### Review round 3 (M2c-7e-2 review fixes, 2026-11-26, same VM, the main stack alone, right after `supabase db reset` with CI's logging settings)

What round 3 changes on the statement import (ADR-0014 « M2c-7e-2 review fixes », round 3): of a line's candidates
that are transfers of the account, `private.ingest_statement` keeps the payout of a booked run, else the first in the
label's order — every candidate is now read (round 2 stopped at the first match), each line's once (a lateral join:
round 2's scalar subquery was planned twice, in the update's filter and its value), and a payout candidate's run is
read by its primary key. A file with no token of ours (every volume run) reads nothing new: the step's `exists` gate.

The two files that time the import, as `ci.yml` runs them (`-m integration -s`), right after `supabase db reset`:
**2 passed** in 185.4 s (17:32–17:35 UTC).
- The matching run's statement, **50,000 CSV credits imported + matched in 37.5 s** (ingest 7.8 s; the account
  estimated at 1 line before it; round 2: 44.9 s, ingest 9.0 s), the 13,500-credit history 9.6 s (11.0 s); automatic
  0.9687 (48,434), 0 wrong (round 2: 0.9686).
- The 50,000-line camt.053: the import job **26.0 s** (parse 4.5 s, ingest 9.0 s; round 2: 28.0 s), the same lines
  again 7.2 s (ingest 1.7 s).

**Stale statistics** (`worker/tests/test_label_reference_reads_integration.py`, the db job): the import's first staged
line now cites our sweep then a booked run's payout (planted), `remittance_run` is planted (10,000 other servicers'
runs) and watched, and the import is bounded absolutely on it — one row per payout candidate of the account — besides
`bank_transfer` (five probes: 3 index rows read; round 2's body, stopping at the first match: 3) and the relative
bound for the rest. The run probe unkeyed (`r.id::text = y.run_id::text`) read 10,009 `remittance_run` rows: killed.

### M2c-7f-1 (H18: two `/REF` markers in a CSV label; 2026-11-27, same VM, the main stack alone, right after `supabase db reset` with CI's logging settings)

What 7f-1 changes on the statement import (ADR-0014 « M2c-7f-1 », H18): `parse_label` counts the label's `/REF`
markers; two or more give the line no end-to-end id (its tokens of ours stay candidates), one keeps M2b's reading, and
the duplicate fingerprint is computed from the first `/REF` as before, so a re-import of an earlier file gives the same
lines. No SQL body of the import changed.

The scale job's command as `ci.yml` runs it (`RECEIPT_FILES=5000`), right after `supabase db reset`: **15 passed** in
1,219.1 s (12:58–13:18 UTC). The imports it times:
- the matching run's statement, **50,000 CSV credits imported + matched in 38.4 s** (ingest 7.8 s; the account
  estimated at 1 line before it; 7e-2 round 3: 37.5 s), the 13,500-credit history 9.2 s (9.6 s); automatic 0.9687
  (48,433), 0 wrong;
- the allocation run's 50,000 credits imported + matched in 27.9 s, allocated in 62.6 s;
- the 50,000-line camt.053: the import job **26.1 s** (parse 4.8 s, ingest 9.5 s; 26.0 s), the same lines again 6.2 s
  (ingest 1.4 s);
- 1,000 returns imported and linked in 26.2 s.

## The live calculation's marks on allocation (M3b-1)

Every allocation entry of a file marks it for its summary (a statement trigger on `ledger_entry`, appended to
`private.engine_summary_dirty`; one `engine` message per transaction and servicer since review round 1, DBC-1). Never a lock: no unique key
but the mark's own stamp, so an allocation run never waits on a mark and a command never waits on the run's marks.
`test_allocation_scale_integration.py`, local run, 2026-11-30 (cloud session VM, 4 vCPU, fresh `supabase db reset`):

| Step | Time |
|---|---|
| 50,000 files boarded | 68 s |
| 50,000 credits imported and matched | 23.4 s |
| 50,000 payments allocated (5 × 10k; post 7.9–8.8 s a chunk) | **54.1 s** (before M3b-1: 50.2–50.4 s, post 8.2–9.0 s) |
| 1,000 returns imported and linked; nightly checks over 50,000 payments | 22.6 s; 3.4 s |

- About 4 s more over 50,000 allocations (≈ 0.08 ms an allocation), within the job's 10 s per chunk and the run-to-run
  spread; the allocation lock is held as long as before within that noise.
- Review round 1 (2026-12-01; one message per transaction and servicer, the marking's transaction-local flag; the
  same VM, the E2E's leftovers in the database): boarded 70 s, matched 24.1 s, **allocated 58.0 s** (post 8.7–9.6 s a
  chunk, under the job's 10 s), returns 21.5 s, nightly checks 3.4 s — within the same spread.
