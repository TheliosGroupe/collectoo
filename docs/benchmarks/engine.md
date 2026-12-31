# Calculation engine benchmarks (M3)

Targets: `docs/design/m3-calculation.md` §15. Each M3 slice adds its own measurements here.

## Rate lookups (M3-01, M3a-1)

What is measured: the rate tables as loaded by `20261205090000_rates.sql` (78 rows: 48 legal-rate values, 24 semesters
× 2 rates; 30 ECB observations), read by the pure `RateBook` (`collectoo_worker.engine.rates`) and by its SQL twin
`private.rate_at`.
Draws: random (index, day) pairs over the three indices and days 2013-01-01 → 2029-12-31, so about a third are
`Missing`. The parity test (`worker/tests/test_rates_integration.py`) prints its own SQL and Python times on every run.

### Result (2026-11-30, cloud session VM: 4 vCPU x86_64, local Supabase stack, fresh `supabase db reset`)

| Step | Time |
|---|---|
| Load and validate `worker/rate_tables/*.yaml` (78 entries, every value checked against its quote) | 77 ms |
| Build the `RateBook` from them | 0.5 ms |
| `RateBook.value`, 1,000,000 lookups (3 runs) | 1.07–1.10 s (≈ 1.1 µs a lookup) |
| `private.rate_at`, 10,000 lookups in one statement (`unnest` + lateral; 5 runs) | 340–417 ms (≈ 35–42 µs a lookup) |
| `private.rate_at`, 1,000 single-call round trips from the worker | 197 ms |
| `public.rate_semesters_missing('2026-12-01')` | 1.5 ms |
| `rate_tables.fetch_rows` (the 78 rows with their recording times) | 0.8 ms |
| `make rates` check (every migration scanned, the block re-rendered) | 87 ms |

- **Keyed.** The 10,000 SQL lookups read `public.rate_value` by its indexes only — no sequential scan (asserted with
  `pg_stat_xact_user_tables` in `test_the_lookups_read_rate_value_by_index_only`): one probe of the unique key
  (index, first day, revision) and one of the unique `supersedes_id` per lookup at most. `private.rate_at` runs with
  `enable_seqscan = off`, so no statistics turn it into a scan however the table grows.
- **What it means for the engine (§15).** The replay reads rates through the in-memory `RateBook` (≈ 1 µs a lookup; a
  file needs a few lookups per segment), loaded once per run from the 78 rows (< 1 ms). The SQL twin serves parity and
  set-based SQL readers (alerts, dirty marking in M3c), not the per-file hot path.

## Rule-pack loading (M3-02, M3a-2)

What is measured: the loader and validators of `collectoo_worker.engine.packs` on the four valid test fixtures
(`worker/tests/fixtures/rule_packs/valid/`, the shapes of design §7.2–§7.5: 9 to 17 references each), and the CI check
on the repository (no claim-type pack yet; every migration scanned for a version key).

### Result (2026-11-30, cloud session VM: 4 vCPU x86_64)

| Step | Time |
|---|---|
| Load and validate one fixture pack (YAML scan, JSON Schema, the §7.6 rules, hashes; mean of 80) | 20 ms |
| `rule_packs.load_dir` of the four fixtures (file names, revision chains included) | 97 ms |
| `python -m collectoo_worker.rule_packs check` on the repository (56 migrations scanned) | 37 ms |

- Packs load at `make rule-packs`, in CI and in the tests, not on a hot path: the engine reads the stored canonical
  content of `private.rule_pack_version` (M3a-4).

## Replay (M3-03, M3a-4)

What is measured: the pure replay (`collectoo_worker.engine.replay`, plan `docs/design/m3a-4-plan.md`) on the M3a-2
test-fixture packs and the real rate tables, in one process; no database read or write (the set-based load comes with
M3b-1 / M3c-1). `make bench-engine` (`python -m collectoo_worker.engine_bench`), seeded inputs:
- **one large B2B file**: 200 invoices (due dates over 20 months), 50 payments, 24 close dates, penalties at the
  `unknown` clause (lowest of 3 × the legal rate and ECB + 10), the €40 per invoice, from the legal start — design
  §15's p99 file;
- **a mixed set** of small files, a quarter each: B2B (3 invoices, 1 payment), B2C (a notice), consumer loan (rebuilt
  48-month schedule, an acceleration with its notice, D312-16), professional loan (late margin, indemnity,
  capitalisation): the nightly summary's per-file cost.

### Result (2026-11-30, cloud session VM: 4 vCPU x86_64, Python 3.12)

| Run | Time | Target (design §15) |
|---|---|---|
| Large B2B file (200 invoices, 50 payments), 50 runs | median 106.5 ms, p99 129–172 ms | p99 ≤ 20 ms — **not met** |
| Mixed small files (2,000) | 0.52–0.53 ms per file | — |
| 50,000 files, engine time only (estimate: 50,000 × the mixed figure) | ≈ 26–27 s | nightly summary ≤ 5 min ✓ (the load apart) |
| Worked example 3 (one invoice, one payment), 200 runs | median 0.26 ms, p99 0.33 ms | — |
| The plan of example 3 against an empty ledger | 0.012 ms | — |
| `python -m collectoo_worker.golden run` (18 cases, packs and rate tables loaded once) | 0.51 s | — |
| `python -m collectoo_worker.golden check` (4 SIGNOFF files, 18 cases, 56 migrations scanned) | 0.22 s | — |

- **The large file.** About two thirds of its time is the unchanged M2b waterfall (`payments.allocation.cap_items`
  and `allocate`), run once per payment over 200 invoices × 3 components (600 slots), as design §8.6 asks. The engine's
  own work was cut from 528 ms to 106 ms in this slice (a rate evaluated once per semester and owner, a stream re-valued
  only on a day that can change it, the slots read from the replay's running balances instead of `FileBalances`
  profiles). Reaching 20 ms needs incremental slots across payments (the waterfall's inputs kept sorted between two
  payments of one file) — with `alloc-2`, M3c-2 (ADR-0015 « Left open »). A 200-invoice file is rare: the nightly
  estimate above is what bounds the summary.
- **Memory.** The large file's replay peaks at 1.4 MiB of Python allocations (`tracemalloc`; 690 segment lines, 200
  charges): one file at a time, so the nightly run's memory does not grow with the number of files.

## Live calculation: the nightly `engine.summary` (M3-08, M3b-1)

What is measured: `worker/tests/test_engine_summary_scale_integration.py` (CI `scale` job, budget 5 minutes, design §15).
A synthetic civil B2B tape of 50,000 invoices (`generate_civil`, one file per invoice) boarded end to end (profile,
mapping, commit, confirmation: the openings posted), the client's CGV « 3 fois le taux légal » and a claim policy from
the legal start (penalties and the €40 from each invoice's first late day: the worst case, every day since the due date
computed), 500 payments by RF imported, matched and allocated by M2b; then a quiet day (nothing dirty, no message) and
the nightly: `private.queue_engine_summary_nightly()` marks every open file in one statement and sends one message per
servicer; the `engine` consumer drains the queue (chunks of 2,000 files: the dirty rows read without a lock, the facts
loaded set-based by `collectoo_worker.engine_db`, one replay per file through today, one write).

### Result (2026-11-30, cloud session VM: 4 vCPU x86_64, 15 GB, local Supabase stack, fresh `supabase db reset`)

| Step | Time |
|---|---|
| Confirmation of the 50,000 files (openings posted; every file marked by its confirmation and its opening) | 18.0 s in all |
| The CGV and the claim policy recorded (each marks the client's 50,000 files) | 0.8 s |
| 500 payments imported, matched and allocated (each allocation marks its file) | 1.8 s |
| **Nightly `engine.summary` of 50,000 files** | **22.1 s** (marking 0.34 s; 27 messages, 25 of them full chunks of 2,000 files) |
| Second nightly (idempotent: the same figures) | 23.1 s (marking 0.30 s) |
| Review round 1 (2026-12-01), the log analysed empty first (autovacuum off): confirmation / CGV and policy / 500 payments | 21.2 s / 0.5 s / 1.3 s |
| **Review round 1: nightly of 50,000 files** (keyed chunk read, the log analysed by the nightly) | **20.3 s** (marking and analyse 0.20 s; 56 messages: one per servicer with open files in the database, the E2E's included, and the next-chunk messages) |
| Review round 1: second nightly | 21.5 s (marking 0.27 s) |
| **Review round 2 (2026-12-01, C. postes et comm. électr. L34-2: two limitation lines per invoice): nightly of 50,000 files** | **33.2 s** and 32.1 s on two fresh resets (marking 0.29 s / 0.26 s; 27 messages); the base 99dbe79 (one line), on the same VM the same hour: **32.6 s** (marking 0.28 s). This VM was slower than the day before: confirmation 22.1–25.5 s (base 24.3 s) against 21.2 s |
| Review round 2: second nightly | 31.6 s and 32.7 s (base 30.2 s) |

- **Review round 2 (C. postes et comm. électr. L34-2)**: every B2B invoice now computes two limitation lines (L110-4's
  five years and L34-2's one year for the sums due for an operator's electronic communications services). The nightly's
  difference from the base on the same VM is within the run-to-run spread (33.2 s and 32.1 s against 32.6 s); a replay
  of example 3 measured alone costs 0.48–0.49 ms with both lines against 0.47–0.49 ms with one (5,000 replays each,
  interleaved): about 0.01 ms a file, 0.5 s for 50,000. Budget 5 minutes.
- The marks are a log (one row per marking, no unique key but its stamp): the first build, one row per file and a
  per-servicer marker, measured 22.1 s too, but made a marking wait for any open transaction that had marked the same
  file or servicer (ADR-0015 « B2B pack and live calculation »).
- 50,000 summaries « Calcul à jour », none final (the pack is to validate); the 500 paid files' ledger figures carry
  their allocations; nothing left dirty. ≈ 0.44 ms a file in all (load, replay, write), the replay's share ≈ 0.3 ms
  (M3a-4's 0.52 ms for mixed small files).
- **No lock**: the job reads the dirty rows and the facts with plain reads; its only writes are its own summary rows and
  the dirty rows it computed, in its last statements (`test_a_run_takes_no_lock_and_a_file_changed_meanwhile_is_computed_again`:
  a command on a file being computed returns at once, under 1.5 s with the job paused before its write). The summary
  has no foreign key to the file (review round 1, DBC-4: its first insert held FOR KEY SHARE on the file's row until
  the job committed, and the file's commands lock it FOR UPDATE — measured at 50–55 ms for 2,000 rows), so a command
  never waits for the write either (`test_writing_a_file_s_first_summary_makes_no_command_wait`).
- **Within seconds**: an event recorded through its command turns the file's summary « hors calcul » through the queue in
  under 5 s (`test_an_event_changes_the_summary_within_seconds`, the queue purged first so it times this servicer's
  path, not the backlog earlier modules left: review round 1, UIO-3; the message's 1 s delay included); on the page,
  under 20 s with the page's 2 s refresh (E2E `file-calculation.spec.ts`). A change committed after a run read the
  waiting message is computed by its own message (`test_a_change_committed_after_a_run_read_the_waiting_message_is_still_computed`).
- **The dirty read** (review round 1, DBC-2): the log analysed empty (its state between nights), then 40,000 marks of
  one servicer: the pre-fix self-join timed out at 10 s for a 4-mark servicer and for a 2,000-file chunk (a nested loop
  over every mark); `private.engine_summary_dirty_chunk` reads one index entry per file (≤ files + 50 fetches, no
  sequential read; `test_the_dirty_read_is_keyed_when_the_log_was_analysed_empty`).

## M3b-1 follow-up (2026-12-12, cloud session VM: 4 vCPU x86_64, 15 GB, local Supabase stack, fresh `supabase db reset`)

Plan `docs/design/m3b-1-followup-plan.md` §1, §2, §5; ADR-0015 « M3b-1 follow-up ».

### Dirty triggers without nested loops (brief B5)

The brief's repro: 20,000 parties, each the borrower of one confirmed file of one servicer (`account_party`), then
`update public.party set public_body = true where display_name like 'R13P%'` in a transaction rolled back, timed by psql.

| Run | 56a9308 (base) | This slice |
|---|---|---|
| Fresh session | 1,275 ms | 1,256 ms |
| After a one-row update of a party in the same session (the trigger's plan kept) | **31,191 ms** | **1,260 ms** |
| Fresh session again | 1,351 ms | 1,264 ms |
| The same, after a 50,000-file world was built in the database (final migration) | — | 1,560 / 1,468 / 1,404 ms |

The brief measured 1.3 s, 29.8 s and 1.2 s. The confirmation trigger is timed by the nightly's world below (50,000 files
confirmed in one statement).

**The billing identity's read of its owner's files** (`claim_ownership_period.owner_organization_id = any (…)`), on the
50,000-file world (50,250 ownership periods, three owners), as the trigger runs it (`enable_seqscan = off`,
`enable_nestloop = off`):

| Owner | With `claim_ownership_period_owner_idx` | Without an index (the plan before this migration) |
|---|---|---|
| A small owner (125 files) | Index Only Scan, 125 rows, 0.05 ms | Seq Scan of 50,250 rows (50,125 removed by the filter), 8.5 ms |
| The 50,000-file owner | Index Only Scan, 50,000 rows, 6 ms | — |

The 50,000-file owner's flag flipped (its trigger marks its 50,000 files): 358–550 ms for the statement.

### The nightly `engine.summary` of 50,000 files, half its payments valued ten days before their booking (B4)

`worker/tests/test_engine_summary_scale_integration.py` now values every other of its 500 payments ten days before its
booking (camt.053 `ValDt`), so the loader's new read and mapping run at scale; it checks that every valued payment the
ledger allocated is noted on its file (232–242 of 250 per run: the others were left « nothing due » by M2b, with no
allocation to read) — since review round 6, either `payment_value_date` (read at its value date) or counted in its
file's `payment_booking_date` (read at its booking date because the value date would claim more on the calculation
date, each such note dated on its summary's day with the higher claim first). Rounding alone can do it: the round-6
verifier's run found one file of 241 read at its booking date by a cent (11 295,89 € against 11 295,88 € on 03/11), so
round 5's check that every one was read at its value date, and its row below, state one run's outcome, not a
guarantee. Five runs of this slice on fresh resets (the last four with the set-based read below), one run
of the base the same hour:

| Run (2026-12-12) | Confirmation of 50,000 files | Nightly | Second nightly |
|---|---|---|---|
| This slice (the read's first, correlated version), 11:23 | 20.4 s | 32.3 s (marking 0.32 s, 27 messages) | 31.8 s |
| This slice, 11:30 | 28.4 s | 36.9 s | 37.4 s |
| **Base 56a9308 (its own migrations, code and test), 11:27** | 30.7 s | **39.1 s** (marking 0.43 s) | 42.6 s |
| This slice, 11:35 | 27.7 s | 38.8 s | 38.6 s |
| This slice, 11:39 | 23.9 s | 34.5 s | 32.8 s |
| This slice, 11:42 | 19.9 s | 29.7 s (marking 0.25 s) | 32.2 s |
| Review round 1 (`private.engine_payment_dates`), 15:27, the worker's unit suite running alongside | 24.7 s | 35.0 s (marking 0.34 s, 27 messages) | 34.5 s |
| Review round 2 (the nettings' returns read from the entries already loaded; no new SQL), 2026-12-13 00:45 | 19.6 s | 27.7 s (marking 0.26 s, 27 messages) | 28.4 s |
| Review round 3 (every rise of the file — returns of other cash, deltas raising an item — read from the entries already loaded; no new SQL), 2026-12-13 09:30 | 19.9 s | 28.9 s (marking 0.25 s, 27 messages; 241 valued payments noted) | 29.6 s |
| Review round 4 (a payment held at its booking date when a return would give back other lines: the file's direct payments passed from the entries already loaded; no new SQL), 2026-12-13 15:12 | 18.9 s | 28.5 s (marking 0.25 s, 27 messages; 236 valued payments noted, each allocated) | 26.8 s |
| Review round 5 (a file with a payment valued before its booking replayed twice, the two readings' claims compared day by day — the 242 files whose valued payment the ledger allocated; no new SQL), 2026-12-13 20:41 | 19.3 s | 28.3 s (marking 0.26 s, 27 messages; 242 valued payments noted, each allocated, every one read at its value date) | 28.3 s |
| Review round 6 (the two readings compared on the calculation date only, `Replay.daily` removed; no new SQL), 2026-12-14 15:31 | 47.2 s | 31.1 s (marking 0.36 s, 27 messages; 242 valued payments noted, each allocated: 242 read at the value date, 0 at the booking date) | 29.2 s |
| Review round 6, again on a fresh reset, 15:35 (five Hypothesis runs of 3 000 examples alongside) | 36.8 s | 34.2 s (marking 0.78 s, 27 messages; 237 noted: 237 and 0) | 35.2 s |

Budget 5 minutes. The VM's load varied during the hour (other sessions share it); the base ran within the slice's range.
Every summary « Calcul à jour » (50,000 « ok »), none final, nothing left dirty, the second nightly's figures the same.

**The new read** (`engine_db._Batch._payments`, once per chunk): the payments' booking and value dates and their first
bank return of an allocation, set-based (the reversals read once per chunk by `payment_id = any (…)`, not once per
payment). On the same world (500 payments, 50,471 ledger entries, no reversal), EXPLAIN (ANALYZE, BUFFERS):

- 500 payment ids (the first chunk holds them all): the payment table, 48 pages, read whole (it is the answer), then the
  reversals through `ledger_entry_reversed_once_uq` (empty here) and the reversed entry by `ledger_entry_pkey` (never
  executed): 0.27–0.40 ms;
- 50 of the 500: the same plan (Postgres prefers reading 48 pages to 50 probes), 0.14 ms;
- 50 of the 500 with sequential scans off, the path once the table outgrows a few pages: `payment_org_key` (Bitmap
  Index Scan, 2 buffers) and the same reversal path.

A first version of the read (a correlated subquery per payment) was replaced by this set-based one: its reversal
subplan ran once per payment (loops=500) through whichever index the planner chose, which would multiply a poor choice
by the chunk's payments. ~~No plan reads `ledger_entry` beyond an index.~~ That held on analysed statistics only
(review round 1, F4): with both tables' statistics never analysed, a DB test found the plan reading every reversal of
the database through `ledger_entry_reversal_posted_idx` and a sequential scan of `ledger_entry`, and at 500 ids above
`payment` was read whole.

**Review round 1 (F4): keyed whatever the statistics.** The read is now `private.engine_payment_dates(uuid[])`
(migration `20261209090100`): `enable_seqscan = off`; `payment` by `id = any (…)`; per payment its own entries by
`ledger_entry_payment_idx`, alone in a subquery fenced with `offset 0` (else a partial index whose predicate the outer
filters imply, `ledger_entry_reversal_posted_idx`, is read with a filter); the reversed entry by its key. A SQL
function plans its statement once, its argument a parameter, so the plan below is the same statement prepared with a
generic plan and sequential scans off, EXPLAIN (ANALYZE, BUFFERS) on the 50k world after the nightly (500 payments,
482 allocated, 50,483 ledger entries, no reversal):

- 482 ids: `payment` by `payment_org_key` (Bitmap Index Scan, `id = ANY ($1)`, 6 index buffers, 19 heap blocks), then
  per payment its entries by `ledger_entry_payment_idx` (loops=482, one entry each), the reversed entry by
  `ledger_entry_pkey` (never executed: no return): 1.99 ms, 1,471 buffers; the function itself 1.92 ms;
- 50 ids: the same plan, 0.28 ms.

No plan reads `payment` or `ledger_entry` but by an index condition, whatever the statistics
(`test_the_payment_dates_read_is_keyed_whatever_the_statistics`, under frozen empty statistics: no sequential scan, no
other index, no live row beyond the payments' own entries). The per-payment probe costs about 1.6 ms more per batch
than the set-based read at 500 ids; the nightly stayed within the slice's range above.

### The log's chunk read, keyed whatever its statistics (2026-12-28, migration `20261209090200`; plan §19)

Found in M3b-2's review round 2: analysed empty while its deleted marks' pages are still there, the log is one row long
for the planner. The generic plan of `private.engine_summary_dirty_chunk` then cost 8.30 through the stamp (every
servicer's marks, a filter, a sort of the one row expected), 8.47 through the old files' index
`(organization_id, account_id)` and 8.41 through the new one, `(organization_id, account_id, stamp)`: the planner took
the stamp and read the whole log, 40,004 entries for a servicer with 4 marks. The function now also runs with
`enable_sort = off`, so only the files' index gives its order: 4 files read at most 54 entries and 2,000 files at most
2,050 (pgTAP `053c`; with sorts allowed on a freshly reset database, 42,254 and, on a second run, 84,258 for the 4
files, and 42,254 for the 2,000).

The 50,000-file runs of the paths this change touches or feeds, 2026-12-28 (one fresh `supabase db reset`, then one
after the other; four other sessions on the same 4 vCPU, so the load average is given with each):

| Run | Load average (1 min) | Result | Budget |
|---|---|---|---|
| Nightly `engine.summary`, 50,000 files (the log's chunks read by the function above, the payments' two dates loaded) | 7.3 to 8.4 | **47.2 s** (marking 1.55 s, 27 messages; every status « ok »; 241 files noting a payment read at its value date, one per valued payment allocated); second nightly 43.2 s; confirmation 55.7 s | 300 s |
| Statement import, 50,000 lines | 8.4 to 8.7 | **59.6 s** (parse 6.8 s, copy 0.4 s, ingest 19.5 s); the same lines again 17.7 s | 240 s |
| Allocation, 50,000 payments (each marks its file) | 2.6 to 4.2 | **74.8 s** (post 11.0 to 12.5 s a chunk; boarded 84 s, imported and matched 29.5 s); a first run at a load average of 8.1 to 8.7 took 243 s, over the budget by 3 s: the machine, as this one shows | 240 s |
| Boarding, 50,000 files | 7.3 to 8.1 | 284 s (commit 80.8 s, confirmation 94.7 s; 94 to 128 s in the runs of `remittances.md`, less loaded) | 300 s |

Again after the verifier's round on that change (2026-12-28; the claim policies read with their scope, the same SQL), on a
fresh reset at a load average of 7.6 to 9.7: nightly **39.9 s** (marking 0.80 s, 27 messages; every status « ok »; 236
files noting a payment read at its value date, one per valued payment allocated), second nightly 48.2 s, confirmation
48.8 s. The other three paths are not touched.

And after its second round (2026-12-28; the same SQL, a broader scope's waivers kept whatever their day), on a fresh
reset at a load average of 4.4 to 4.7: nightly **25.9 s** (marking 0.30 s, 27 messages; every status « ok »; 230 files
noting a payment read at its value date, one per valued payment allocated), second nightly 32.6 s, confirmation 21.9 s.

The one new kind of read, on the database those runs left (50,000 files, 100,500 bank lines), as a signed-in servicer
(`explain (analyze, buffers)`):

- the « Débits et retours » page's « is a statement waiting for its import? »: with 5,000 more statements of the
  servicer, none waiting, a scan of `bank_statement`, 163 buffers, 1.5 ms. The table has one row per file imported, so
  it needs no index;
- the bank's codes of the 50 lines shown: `bank_transaction_pkey`, 50 rows, 58 buffers, 4.7 ms (51 of them read from
  disk);
- the summary job's chunk of 2,000 files among 150,000 marks: 2,061 buffers, 2.6 ms.

## M3b-2 B2C pack (2026-12-12, cloud session VM: 4 vCPU x86_64, 15 GB, local Supabase stack, fresh `supabase db reset`)

What changed on the timed path: the nightly's per-file work only — `limitation.dates` drops the tape's facts once per
file (a list comprehension) and skips credit notes; `summary_row` turns an interest stream blocked for want of its
notice into a note (one pass over the replay's statuses). No new read in the loader or the nightly. The committed B2C
pack's row is read only for a chunk holding B2C files (`engine_db.load_packs` reads the chunk's pack codes).

| Run (2026-12-12, 14:25) | Confirmation of 50,000 files | Nightly | Second nightly |
|---|---|---|---|
| This slice (`test_engine_summary_scale_integration.py`, the B2B world with half its payments valued earlier) | 20.2 s | **31.9 s** (marking 0.27 s, 27 messages) | 29.1 s (marking 0.38 s) |
| Review round 1 (18:44; `first_day` reads whether a notice lacks its receipt, one pass over the notices it already holds) | 20.7 s | **31.1 s** (marking 0.25 s, 27 messages) | 28.5 s (marking 0.35 s) |
| Review round 2 (2026-12-13, 03:11; the chunk read with `enable_sort = off` and the (organization_id, account_id, stamp) index, the follow-up's migration `20261209090200` since 2026-12-28) | 19.5 s | **26.8 s** (marking 0.27 s, 27 messages) | 26.9 s (marking 0.33 s) |
| Rebased on the M3b-1 follow-up's review round 5 (2026-12-14, 14:06; its two readings of a file with a payment valued earlier, this slice's notice notes; no new read; the VM loaded by other sessions, load average 12–15 on 4 vCPU) | 17.6 s | **25.9 s** (marking 0.27 s, 27 messages; 240 valued payments noted, each allocated) | 26.7 s (marking 0.29 s) |
| Review round 7 (2026-12-14, 18:57; `rules.claims` reads each waiver from origin against every version, a handful a file, and the loader gives each version its scope: no new read; stack B's integration suite ran on the same 4 vCPU meanwhile) | 47.7 s | **34.3 s** (marking 0.72 s, 27 messages; 50,000 « ok », 235 payments noted at their value date, each allocated) | 41.4 s (marking 0.34 s) |
| Review round 8 (2026-12-20, 13:04; a waiver from origin is no version of its own in `rules.claims` and never sets a scope's first day in the loader's chain: a few list comprehensions a file, no new read; stack B's pgTAP and integration suites and other sessions' tests ran on the same 4 vCPU meanwhile) | 23.9 s | **37.2 s** (marking 0.46 s, 27 messages; 50,000 « ok », 234 payments noted at their value date, each allocated) | 34.5 s (marking 0.54 s) |
| On the follow-up's final head (2026-12-28, 03:30 UTC; the follow-up's review rounds 6 to 13 and its chunk read under this slice, whose own lines are the ones reviewed; no new read; load average 7.5 to 8.2, other sessions' suites on the same 4 vCPU) | 60.1 s | **48.8 s** (marking 0.75 s, 27 messages; 50,000 « ok », 240 payments noted at their value date, each allocated, none read at its booking date) | 45.2 s (marking 1.39 s) |
| Second step, on `7fd4cb9` (2026-12-28, 18:17 UTC; the follow-up's loader keeps a waiver from origin whatever its day: one more test per claim-policy row it already read, no new read; load average 4.2 to 4.8) | 18.3 s | **25.3 s** (marking 0.25 s, 27 messages; 50,000 « ok », 236 payments noted at their value date, each allocated, none read at its booking date) | 25.9 s (marking 0.36 s) |

The first two runs within the M3b-1 follow-up's range on the same VM the same day (29.7–38.8 s; its base 39.1 s);
review round 2's below it, one run (a chunk read of 2,000 files takes 2.6 ms, so the read is not what moved the
nightly by 4 s); budget 5 minutes. Every
summary « Calcul à jour » (50,000 « ok »), 237 files noting a payment read at its value date (237 valued payments
allocated; 240 and 240 in review round 1's run, 239 and 239 in review round 2's). Review round 1 adds no read;
review round 2 changes the chunk read's plan only (above).

**The card's new read** (`private.rule_pack_limitation_lines`, migration `20261210090000`): no table read of its own —
`public.account_calc_card` passes it the version row it already read; it walks that row's `content`. EXPLAIN (ANALYZE,
BUFFERS) over both committed versions: Seq Scan of `private.rule_pack_version` (2 rows), 2.3 ms; the B2C version's
lines 1,000 times: 224 ms, 0.22 ms a call (28 shared buffers a call: the content's TOAST pages). One call per card
shown; nothing in the nightly calls it.
Re-read on 2026-12-28 on the 50,000-file database, with `private.rule_pack_components` (same migration, review round
11): both functions over both versions, the same Seq Scan, 2.2 ms (448 shared buffers); one card,
`public.account_calc_card` called by the superuser, 5.3 ms (681 buffers).

**Review round 2 (2026-12-13): the job's chunk read** (`private.engine_summary_dirty_chunk`), its plans and what each
half of the fix reads: the follow-up holds the migration (`20261209090200`) and pgTAP `053c` since 2026-12-28, with the
figures above (« The log's chunk read, keyed whatever its statistics »).

The pure replay benchmark (`make bench-engine`), run while the pgTAP suite and another session's tests used the VM:
200-invoice B2B file median 159.8 ms (p99 185.6 ms), mixed small files 0.80 ms per file — not comparable with the
2026-11-30 figures above (an idle VM); the nightly's measure above is the one that bounds the summary.

## M3b-3 schedules + professional loan (2026-12-12, cloud session VM: 4 vCPU x86_64, 15 GB, local Supabase stack, fresh `supabase db reset`)

What changed on the timed paths:

- **The nightly** (`engine.summary`): for a loan file, the loader rebuilds its schedule from the terms (or reads the
  imported one, `_Batch._schedules`) and reads its money pending (`_Batch._pending`, loan packs only); the replay reads
  each acceleration's notice through probe replays (one per reading of the undated inputs, at most 3³).
- **Statement import, matching, allocation, direct payments**: statement triggers on `payment` (insert; update of its
  status, file, review reason, amount or dates), `payment_match_candidate` (insert, delete), `direct_payment` (insert,
  update) and `direct_payment_settlement` mark the files that read money pending (`private.engine_mark_pending_files`:
  one probe of `account_pending_reading_idx` per servicer, so an invoice servicer stops there).

Every new read is keyed whatever the statistics (brief B5): each table through its key in a lateral subquery (`offset
0`), pinned by `worker/tests/test_pending_reads_integration.py` (10,000 other files planted with their borrowers, two
matched payments, an unmatched one proposed to them and a schedule each, every table analysed; a chunk of 500 loan
files read: no plan node handles more than 4,000 rows of a planted table, eight a file). The first version of these reads — the
pushed one, `= any(array)` joins — failed it: sequential scans of `payment` (20,501 and 30,500 rows), `account_party`
and `payment_match_candidate`, a hash of each.

| Run (2026-12-12) | Result | Budget |
|---|---|---|
| 50k B2B nightly (`test_engine_summary_scale_integration.py`, 20:01) | **34.6 s** (marking 0.29 s, 27 messages), second 29.9 s; 50,000 « ok » | 300 s |
| 50k professional loans' nightly, first reads (`test_professional_loan_scale_integration.py`, 20:45) | **113.9 s** (marking 0.35 s); 50,000 « ok », every acceleration counted, 5,000 files noting money pending | 300 s |
| 50k professional loans' nightly, keyed reads (22:04) | **135.8 s** (marking 0.32 s); the same checks | 300 s |
| 50k statement import (`test_statement_scale_integration.py`) | import job 25.3 s (parse 4.6 s, ingest 8.1 s); again 7.9 s | 240 s |
| 50k credits imported and matched (`test_matching_scale_integration.py`) | 43.1 s (apply 15.6 s) | — |
| 50k allocation (`test_allocation_scale_integration.py`), see below | 74.2–92.3 s (five runs) | 240 s |

The loans' nightly is about three times the B2B one per file: 60 schedule lines rebuilt per loan, and each file's
acceleration read through a probe replay of its delay (two for the tenth of files with money pending). The world of
the loan run posts one opening per file (`private.ledger_post`, about 13 ms each: 673 s for 50,000); CI's `scale` job
runs it with `LOAN_FILES=10000` to stay within its 45 minutes, the 50k figures above being the benchmark.

**The allocation and the payment triggers.** Posts ran 11–15 s a 10k chunk on this VM today, against 8–9 s on
2026-11-30 (the same base load: the VM is shared). Three runs on fresh resets within fifteen minutes, the same test:

| Run | Allocated in | Post per 10k chunk |
|---|---|---|
| A — the payment triggers, the first marking helper (20:51) | 87.5 s | 11.8–15.5 s |
| B — the payment triggers switched off (20:55) | 80.0 s | 11.6–12.6 s |
| A' — the payment triggers, the keyed marking helper (21:00) | **74.2 s** | 11.2–11.7 s |
| A'' — the keyed helper again, after the 50k loans' run (22:09) | 84.3 s | 12.2–13.9 s |

With the keyed helper the triggers cost nothing measurable: A' and A'' (74.2 s, 84.3 s) bracket B (80.0 s), within the
VM's spread that hour; the first helper's hash of `account_party` may account for A's slower chunks.

The two loans' nightlies differ by the VM's load, not by the reads: on the 50k loan world, one chunk of 2,000 files
(`auto_explain`, analyze, rows handled per node; 50,250 `account_party` rows, 5,000 payments), the keyed reads take
49 ms (money pending, 182 rows) and 17 ms (schedules) a chunk — under 2 s of the nightly's 25 chunks:

- money pending: `account` by `account_ledger_key` (2,000 loops, one row each), `payment` by `payment_account_idx`,
  `account_party` by its primary key and by `account_party_party_idx` (2,000 loops each), `payment_match_candidate`
  by `payment_match_candidate_account_idx`, `direct_payment` by `direct_payment_account_idx`; no sequential scan;
- schedules: `schedule_line` by its primary key's leading column (2,000 loops); no sequential scan;
- the marking helper (181 ms for 2,000 files, not on the nightly's path): `account` and `account_party` by key (2,000
  loops each). Its first question, « has this servicer a file of a pending-reading pack? », was a sequential scan
  « limit 1 » of `account` there (251 rows: nearly every file is a loan); for an invoice servicer the same plan would
  read every servicer's files. The helper now runs with sequential scans off, and the keyed-read test asks the
  question for an invoice servicer beside 10,500 loans (one probe of `account_pending_reading_idx`; with sequential
  scans back on, the same test fails on a sequential scan of 11,250 accounts).

## M3b-3 review round 1 (2026-12-13, cloud session VM: 4 vCPU x86_64, 15 GB, local Supabase stack, fresh `supabase db reset`)

What changed on the timed paths: the replay of every pack (`engine.replay`: coverage per loan, the late fallback, the
indemnity's base, the delay's last day moved past a closed day by `engine.calendar`), and the loans' notice readings —
decided in date order across a file's loans, stopped at the first disagreement and bounded: a file reads at most
`readings.PROBE_BUDGET` = 9 probe replays a night (PERF-1); an acceleration needing more is not counted
(`readings_beyond_budget:<n>`). The loader reads nothing new (`_Batch._schedules` only records why a schedule is
missing). `public.import_schedule` reads two new rows a call, each keyed (EXPLAIN analyze on the 50k loan world below,
50,250 accounts, 50,462 items, 50,000 terms): the file's loans by `claim_item_account_id_kind_ref_key` (index only, one
row) and its latest terms by `contract_terms_account_idx` with the anti-join on `contract_terms_supersedes_uq` (one row,
0.06 ms each).

Pure replays of example 2's loan (`pack-example-2.d1`, median of 200, Python 3.12):

| Readings of the notice | Per file |
|---|---|
| 1 (no money pending) | 1.31 ms |
| 9 (two payments pending, each rejected or at both its dates: the budget) | 2.94 ms |
| 27 (three such payments), refused by the budget | 0.84 ms |
| 27 without the budget (`PROBE_BUDGET = 27`) | 6.75 ms |

| Run (2026-12-13) | Result | Budget |
|---|---|---|
| 50k professional loans' nightly, a payment pending on every tenth file (`test_professional_loan_scale_integration.py`, 09:43) | **120.3 s** (marking 0.31 s, 27 messages); 50,000 « ok », every acceleration counted, 5,000 files noting money pending | 300 s |
| 50k professional loans' nightly, every file at the probe budget (`LOAN_PENDING=2`: two payments pending a file, nine readings; 09:57) | **206.4 s** (marking 0.44 s); 50,000 « ok », every acceleration counted, 50,000 files noting money pending | 300 s |
| 50k B2B nightly (`test_engine_summary_scale_integration.py`, 10:15) | **33.3 s** (marking 0.45 s), second 32.4 s; 50,000 « ok » | 300 s |

The nine readings add what the pure figures predict: 50,000 × (2.94 − 1.31) ms ≈ 82 s, measured 86 s (the first world already reads a tenth of its files twice). At 27 readings
a file (three payments pending everywhere) the same estimate is 50,000 × (6.75 − 1.31) ms ≈ 272 s over the 120 s run,
about 390 s, past the 300 s budget: the budget holds every file at nine (founder question 29; b, up to 27, would need
the nightly re-budgeted).

## M3b-3 review round 2 (2026-12-13, cloud session VM: 4 vCPU x86_64, 15 GB, local Supabase stack, fresh `supabase db reset`)

What changed on the timed path: the nightly's replay only (`engine.replay`). The probe budget is each acceleration's,
no longer the file's: an acceleration is read through at most `readings.PROBE_BUDGET` = 9 probe replays a night, so a
file's probe replays are at most nine per acceleration it decides (founder question 29, reworded); which accelerations
end a loan's schedule is decided once per loan (superseded ones end nothing). The loader reads nothing new; no SQL,
trigger or migration changed.

Pure replays (median of 100, Python 3.12, load average about 2.7):

| File | Probe replays | Per file |
|---|---|---|
| example 2's loan (`pack-example-2.d1`), no money pending | 1 | 1.25 ms |
| the same, two payments pending at both their dates (the budget) | 9 | 3.19 ms |
| ten loans, each accelerated on its own notice (`pack-ten-loans`) | 10 (one each) | 6.08 ms |
| the same with three transfers straddling every delay's last day | 80 (eight each) | 75.6 ms |

A file's cost grows with the accelerations it decides, each bounded; the round-1 budget held a file at nine replays
whatever its loans, at the price of leaving a later loan's determinable acceleration uncounted.

| Run (2026-12-13) | Result | Budget |
|---|---|---|
| 50k professional loans' nightly, every file's acceleration at the probe budget (`LOAN_PENDING=2`: two payments pending a file, nine readings; 17:52) | **214.2 s** (marking 0.45 s, 27 messages; the world built in 972 s); 50,000 « ok », every acceleration counted, 50,000 files noting money pending | 300 s |
| 50k B2B nightly (`test_engine_summary_scale_integration.py`, 18:44; stack B's integration step running beside it) | **30.6 s** (marking 0.26 s, 27 messages), second 32.0 s; 50,000 « ok » | 300 s |

## M3b-3 review round 3 (2026-12-14, cloud session VM: 4 vCPU x86_64, 15 GB, local Supabase stack A, fresh `supabase db reset`)

What changed on the timed path: the nightly's replay only (`engine.replay._decide`). Each acceleration's cause
(`rules.acceleration_cause`, a pure check of the file's notices) is computed once before any reading, so that which
accelerations a later one supersedes is known from the facts in every reading; supersession is by date only; of several
later notices the one whose delay ends last is named. The probe replays are unchanged (at most nine an acceleration). The
loader reads nothing new; no SQL, trigger or migration changed. The VM was shared with other agents' runs (load average
about 4 to 6 during these two runs).

| Run (2026-12-14) | Result | Budget |
|---|---|---|
| 50k professional loans' nightly, every file's acceleration at the probe budget (`LOAN_PENDING=2`: two payments pending a file, nine readings; 14:09, load 4.2) | **166.2 s** (marking 0.28 s, 27 messages; the world built in 751 s); 50,000 « ok », every acceleration counted, 50,000 files noting money pending | 300 s |
| 50k B2B nightly (`test_engine_summary_scale_integration.py`, 15:28, load 5.8) | **29.3 s** (marking 0.38 s, 27 messages), second 27.5 s; 50,000 « ok » | 300 s |

## M3b-3 review round 4 (2026-12-20, cloud session VM: 4 vCPU x86_64, 15 GB, local Supabase stack A, fresh `supabase db reset`)

What changed on the timed path: the nightly's replay only (`engine.replay._decide`, `_decide_day`,
`_Loan.superseded_in_reading`). A loan's accelerations of one day are each read and decided together (a second one of
the day, once left unread after a final one, is now read, within its own nine probe replays); another loan's
superseded accelerations in a reading are known from the facts and the reading's day. The probe replays and the
loader are unchanged; no SQL, trigger or migration changed. The VM was shared with other agents' runs.

| Run (2026-12-20) | Result | Budget |
|---|---|---|
| 50k professional loans' nightly, every file's acceleration at the probe budget (`LOAN_PENDING=2`: two payments pending a file, nine readings; 12:02, load 3.4–3.8) | **210.4 s** (marking 0.46 s, 27 messages; the world built in 967 s); 50,000 « ok », every acceleration counted, 50,000 files noting money pending | 300 s |
| 50k B2B nightly (`test_engine_summary_scale_integration.py`, 12:38, load 1.2) | **30.9 s** (marking 0.28 s, 27 messages), second 31.1 s; 50,000 « ok » | 300 s |

## M3b-3 review round 5 (2026-12-20, cloud session VM: 4 vCPU x86_64, 15 GB, local Supabase stack A, fresh `supabase db reset`)

What changed on the timed path: the nightly's replay and its pure notice rules only (`engine.replay._readings`,
`_read_delay`; `engine.rules.running_notice`, `expired_notices`). An acceleration counted on its own notice also reads
each other notice of the loan whose delay ran past that notice's and ended before the acceleration, within the same
nine probe replays (the budget is shared, never added to); the scale world's files hold one notice each, so its
replays are unchanged. The loader is unchanged; no SQL, trigger or migration changed. The VM was shared with other
agents' runs.

| Run (2026-12-20) | Result | Budget |
|---|---|---|
| 50k professional loans' nightly, every file's acceleration at the probe budget (`LOAN_PENDING=2`: two payments pending a file, nine readings; 19:09, load 6.8–7.1) | **215.4 s** (marking 0.50 s, 27 messages; the world built in 1,253 s); 50,000 « ok », every acceleration counted, 50,000 files noting money pending | 300 s |
| 50k B2B nightly (`test_engine_summary_scale_integration.py`, 20:05, load 4.9–5.4) | **25.5 s** (marking 0.22 s, 27 messages), second 26.8 s; 50,000 « ok » | 300 s |

## M3b-3 review round 6 (2026-12-21, cloud session VM: 4 vCPU x86_64, 15 GB, local Supabase stack A, fresh `supabase db reset`)

What changed on the timed path: the nightly's replay and its pure notice rules only (`engine.replay._readings`,
`_probe`, `_owed`, `run`'s watched arrears; `engine.rules.unreceived_notice`, `_loan_notices`). An acceleration whose
loan holds another notice without a recorded receipt is undetermined before any probe replay; a probe replay records
the loan's arrears on the notice's receipt day (or our start) before that day's payments, read from the replay it
already makes. The loader is unchanged; no SQL, trigger or migration changed. The VM was shared with other agents'
runs.

| Run (2026-12-21) | Result | Budget |
|---|---|---|
| 50k professional loans' nightly, every file's acceleration at the probe budget (`LOAN_PENDING=2`: two payments pending a file, nine readings; 00:29–00:45, load 4.0–6.6) | **203.5 s** (marking 0.28 s, 27 messages; the world built in 749 s); 50,000 « ok », every acceleration counted, 50,000 files noting money pending | 300 s |
| 50k B2B nightly (`test_engine_summary_scale_integration.py`, 00:46–00:48, load 6.0) | **29.8 s** (marking 0.57 s, 27 messages), second 24.8 s; 50,000 « ok » | 300 s |

## M3b-3 review round 7 (2026-12-21, cloud session VM: 4 vCPU x86_64, 15 GB, local Supabase stack A, fresh `supabase db reset`)

What changed on the timed path: the nightly's replay only (`engine.replay._read_delay`, `_probe`, `_owed`, `_booked`,
`arrears_parts`; `engine.readings.combine`). A probe replay now records the loan's capital due and contract interest
apart on the day read and at the delay's end (read from the replay it already makes) and evaluates at most five shares
of the opening's interest in arithmetic; every planned reading of a delay is now read, where 2deaa2c stopped at the
second outcome — so an undetermined acceleration costs at most what a counted one already did (its planned readings,
never more than `readings.PROBE_BUDGET` = 9), the cost the 50k world below measures (every file's acceleration at the
budget, all nine read). The loader is unchanged; no SQL, trigger or migration changed. The VM was shared with other
agents' runs.

| Run (2026-12-21) | Result | Budget |
|---|---|---|
| 50k professional loans' nightly, every file's acceleration at the probe budget (`LOAN_PENDING=2`: two payments pending a file, nine readings; 06:55–07:13, load 2.1–3.2) | **206.5 s** (marking 0.28 s, 27 messages; the world built in 845 s); 50,000 « ok », every acceleration counted, 50,000 files noting money pending | 300 s |
| 50k B2B nightly (`test_engine_summary_scale_integration.py`, 07:13–07:16, load 2.1–2.2) | **29.6 s** (marking 0.31 s, 27 messages), second 32.0 s; 50,000 « ok » | 300 s |

## M3b-3 review round 8 (2026-12-27, cloud session VM: 4 vCPU x86_64, 15 GB, local Supabase stack A, fresh `supabase db reset`)

What changed on the timed path: the nightly's replay only (`engine.replay._read_delay`, `_probe`, `_owed`, `_still`,
`arrears_parts`; `engine.readings.combine`). A reading of a notice's delay is now read by both imputations of the file's
payments and credits, from the balances and the allocation lines of the replay it already makes: no more probe replay,
no more reading, the budget unchanged (`readings.PROBE_BUDGET` = 9). The loader is unchanged; no SQL, trigger or
migration changed. The VM was shared with other agents' runs, busier than in round 7 (the load averages below).

| Run (2026-12-27) | Result | Budget |
|---|---|---|
| 50k professional loans' nightly, every file's acceleration at the probe budget (`LOAN_PENDING=2`: two payments pending a file, nine readings; 06:51–07:10, load 7.2–9.1) | **195.1 s** (marking 0.48 s, 27 messages; the world built in 918 s); 50,000 « ok », every acceleration counted, 50,000 files noting money pending | 300 s |
| 50k B2B nightly (`test_engine_summary_scale_integration.py`, 07:10–07:13, load 7.2–11.2) | **31.2 s** (marking 0.36 s, 27 messages), second 32.0 s; 50,000 « ok » | 300 s |

## M3b-3 review round 9 (2026-12-27, cloud session VM: 4 vCPU x86_64, 15 GB, local Supabase stack A, fresh `supabase db reset`)

What changed on the timed path: the nightly's replay only (`engine.replay._read_delay`, `_probe`, `_debt_orders`,
`_Arrears`; `engine.readings.combine`). A reading of a notice's delay in a file of one debt makes the same replay as
before and reads more of its balances and allocation lines in arithmetic; in a file of several debts, a delay with a
payment naming none makes at most twice as many, within the unchanged budget (`readings.PROBE_BUDGET` = 9), the cost
the 50k world below measures (every file's acceleration at the budget, all nine read); every planned reading is now made
for a delay that ended before our start too, where the first the seller's payments decide ended them. The loader is
unchanged; no SQL, trigger or migration changed. The VM was shared with other agents' runs (the load averages below).

| Run (2026-12-27) | Result | Budget |
|---|---|---|
| 50k professional loans' nightly, every file's acceleration at the probe budget (`LOAN_PENDING=2`: two payments pending a file, nine readings; 13:41–14:01, load 10.0 before, 3.4 after) | **221.7 s** (marking 0.24 s, 27 messages; the world built in 1,026 s); 50,000 « ok », every acceleration counted, 50,000 files noting money pending | 300 s |
| 50k B2B nightly (`test_engine_summary_scale_integration.py`, 13:10–13:17, load 8.7–7.8; run before `replay.Steps`, which only a loan's delay reaches) | **60.0 s** (marking 1.59 s, 27 messages), second 56.1 s; 50,000 « ok » | 300 s |

## M3b-3 review round 10 (2026-12-27/28, cloud session VM: 4 vCPU x86_64, 15 GB, local Supabase stack A, fresh `supabase db reset`)

What changed on the timed path: the nightly's replay only (`engine.replay._read_delay`, `_probes`, `_probe`, `_own_date`,
`_booked_order`; `engine.readings.uncertain`, `in_time`, `combine`; `engine.debts`). A reading of a notice's delay reads
each payment at its own dates — a payment whose two dates fall on either side of the receipt is one more input — and, in
a file of several debts, one more replay per order of the debts that a payment left short turns on, within the unchanged
budget (`readings.PROBE_BUDGET` = 9), the cost the 50k world below measures (every file's acceleration at the budget, all
nine read); a file of one debt, or whose payments pay all they may, makes the replays it made. The loader is unchanged; no
SQL, trigger or migration changed. The VM was shared with other agents' runs (the load averages below).

| Run | Result | Budget |
|---|---|---|
| 50k professional loans' nightly, every file's acceleration at the probe budget (`LOAN_PENDING=2`: two payments pending a file, nine readings; 23:56–00:11 UTC, load 5.8 before, 3.3 after) | **187.1 s** (marking 0.29 s, 27 messages; the world built in 657 s); 50,000 « ok », every acceleration counted, 50,000 files noting money pending | 300 s |
| 50k B2B nightly (`test_engine_summary_scale_integration.py`, 00:11–00:13 UTC, load 3.3–4.0) | **21.2 s** (marking 0.19 s, 27 messages), second 22.6 s; 50,000 « ok » | 300 s |

## M3b-3 review round 11 (2026-12-28, cloud session VM: 4 vCPU x86_64, 15 GB, local Supabase stack A, fresh `supabase db reset`)

What changed on the timed path: the nightly's replay only (`engine.replay._read_delay`, `_apart`, `_probes`, `_probe`,
`_payments`, `_in_order`; `engine.readings.twice_dated`; `engine.debts`, rewritten). In a file of several debts, one more
replay per division of the payments at the ends, and a payment whose two bank dates fall around an instalment's due day or
what else may change what it paid is read at the later too, both within the unchanged budget (`readings.PROBE_BUDGET` = 9),
the cost the 50k world below measures (every file's acceleration at the budget, all nine read). The divisions are followed
on amounts alone, before any replay, and given up past 20,000 tries: 0.2 s at most on 150 random files of ten to forty
payments. A file of one debt whose payments have one bank date makes the replays it made. The loader is unchanged; no SQL,
trigger or migration changed. The VM was shared with other agents' runs (the load averages below): the loans' 245.9 s
against 187.1 s is that load, the world's building having taken 37 % longer too; the replay alone, timed on the golden
cases with money pending, takes no more processor time than `a7d9588`'s.

| Run | Result | Budget |
|---|---|---|
| 50k professional loans' nightly, every file's acceleration at the probe budget (`LOAN_PENDING=2`: two payments pending a file, nine readings; 10:18–10:37 UTC, load 6.4 before, 4.8 after) | **245.9 s** (marking 0.42 s, 27 messages; the world built in 903 s, 657 s at review round 10); 50,000 « ok », every acceleration counted, 50,000 files noting money pending | 300 s |
| 50k B2B nightly (`test_engine_summary_scale_integration.py`, 10:51–10:53 UTC, load 2.9–3.9) | **23.1 s** (marking 0.23 s, 27 messages), second 23.9 s; 50,000 « ok » | 300 s |

## M3b-3 review round 12 (2026-12-28, cloud session VM: 4 vCPU x86_64, 15 GB, local Supabase stack A, fresh `supabase db reset`)

What changed on the timed path: the nightly's replay (`engine.readings`, rewritten: every payment at its two ends, two
readings a delay in place of one per combination of the payments' ways; `engine.debts.Debts.hold`; `engine.replay.
_at_ends`, `_apart`), and the loader: what the bank left of each payment waiting, taken back or returned
(`engine_db._Batch._left`) and the last return of each payment waiting (`_pending`). The old world of two payments pending
a file (`LOAN_PENDING=2`) now makes two readings an acceleration, not nine: the world at the budget is
`LOAN_PENDING=3`, three payments pending a file, each valued on another day before it was booked, nine readings of one
payment more — about 4.1 ms of processor time a file for its replays, 3.2 ms for the old world on `b753c14`. The budget is
unchanged (`readings.PROBE_BUDGET` = 9). The VM was shared with other agents' runs (the load averages below).

| Run | Result | Budget |
|---|---|---|
| 50k professional loans' nightly, every file's acceleration at the probe budget (`LOAN_PENDING=3`; 15:02–15:23 UTC, load 7.9 before, 2.7 at the end) | **280.2 s** (marking 0.29 s, 27 messages; the world built in 982 s); 50,000 « ok », every acceleration counted, 50,000 files noting money pending | 300 s |
| The same, once the loader's reads were keyed alone (21:53–22:11 UTC, load 2.3 before, 8.4 at the end) | **274.7 s** (marking 0.23 s, 27 messages; the world built in 800 s); the same outcomes | 300 s |
| The same, on the round's final code (2026-12-29 03:09–03:34 UTC, load 5.1 on average while the world was built, 7.2 and 9.2 at most during the nightly, on four cores) | **397.1 s, over the budget** (marking 0.30 s, 27 messages; the world built in 1,080 s); the same outcomes | 300 s |

The first two runs were made before the round's last corrections (`_Money.crossed`, `Uncertain.may`, `readings.turned`),
the third on the final code. The corrections are not what the third one lost: the loader and the SQL are the same, a file
takes nine replays still and 27,377 function calls where the code of the second took 27,340. Other agents' runs shared the
machine; that they cost the difference is likely, not measured. The margin is thin in any case (about 8 % at best), and
this world is heavier than round 11's (22,019 calls a file). CI does not time it: the `scale` job runs the default world
(one file in ten with one payment pending). To be timed again on a machine of its own before the merge (timed again,
cheaper and quieter, in the next section).

The reads, on 51,500 payments with their ledger, one in three returned in part (`test_pending_reads_integration.py`'s
query plans, at 17,000 other files through a local plugin; the committed test keeps 10,000), for a batch of 500 files,
without statistics and once analysed: no node reads more than 4,494 rows (`ledger_entry`, by its payment key: a bitmap
heap scan before, `ledger_entry_payment_idx` after); what the bank left and the last return read 1,500 rows at most.
With tables the statistics say empty (vacuumed after a rolled-back import), the first version read 20 million rows of
`payment` for the 500 files, by an index of the servicer's payments; each table is now read by its key alone: the same
4,494 rows, and the committed test plants that state too.

The new trigger (`20261211090400`, a `cash_out` or its reversal marks the files of the payment): 17,500 refunds posted in
one statement in 11.4 s, trigger included; for 500 refunds its helper reads 2,000 ledger rows and 500 payments.

## M3b-3 on M3b-2's final head, verified (2026-12-29, cloud session VM: 4 vCPU x86_64, 15 GB, local Supabase stack A, fresh `supabase db reset`)

What changed on the timed path: the readings of a notice's delay share what no payment changes (`replay._Run.reading`,
`capital_after`, `capital_due`) and the inputs hash is taken on plain values first (`engine.hashing`); no output changed.
On one file at nine readings: 13,725 function calls for 27,547, about 2.85 ms of processor time for 4.2. The code
timed is the slice's final engine, loader and triggers (`c06d88f`; since, only tests, docs, screenshots and the
closing check of a commission credit note). Round 12's code had taken 363.8 s that night, on a machine loaded at 7 on
average, in its verifier's hands.

| Run | Result | Budget |
|---|---|---|
| 50k professional loans' nightly, every file's acceleration at the probe budget (`LOAN_PENDING=3`), one world, the nightly run twice (06:34–06:42 UTC, load 3.1 then 2.9 on average, 5.1 and 3.7 at most) | **180.1 s and 176.4 s** (171.9 and 168.2 s of the worker's processor time; marking 0.34 and 0.21 s, 27 messages; the world built in 923 s); 50,000 « ok », every acceleration counted | 300 s |
| The same 50k loans, a payment pending on every tenth file (the test's default; 07:11–07:21 UTC, load 3.2–3.6) | **86.4 s** (marking 0.30 s, 31 messages; the world built in 522 s); 50,000 accelerations counted, 5,000 files noting money pending | 300 s |
| 50k B2B nightly (`test_engine_summary_scale_integration.py`, a fresh reset, 07:41 UTC, load 2.1–2.9) | **23.8 s** (marking 0.24 s, 27 messages), second 24.2 s; 50,000 « ok ». Run after the loans' test, so on both worlds at once (100,000 files, 57 messages): 118.0 and 112.4 s | 300 s |
| 50k-line statement import (`test_statement_scale_integration.py`, load 3.5) | **23.7 s**; the same lines again 7.3 s | 240 s |
| 50k credits imported and matched, then allocated (`test_allocation_scale_integration.py`, load 3.9) | 28.8 s, **66.0 s** (chunks of 10,000 posted in 9.9–10.6 s); 1,000 returns imported and linked in 21.9 s | 240 s |

Round 11's code (`b753c14`), run on the same loan world between the two nightlies, calculates none of its files: its
loader blocks each on this base, and three payments pending, each of two dates, were past its nine readings, so that it
made none. Compared on the replay alone, one after the other on the same machine, each at its own heaviest file of nine
readings: 2.9 ms of processor time a file for this head (three payments pending), 3.3 to 4.6 ms for `b753c14` (two).

## M3b-3 fix round 1 on the stack (2026-12-29, cloud session VM: 4 vCPU x86_64, 15 GB, local Supabase stack A, fresh `supabase db reset` before each)

What changed on the timed path: the nightly's replay (`engine.readings._Money`: the days a refund was away; the bound on
« nothing was due », `_Arrears.may_be_paid`, no replay more), the loader's read of what the bank left of each payment
(`engine_db._Batch._left`: a refund and its return no longer summed in SQL), and the pending marks' first question
(`20261211090700`: one entry of an index of its own), asked by the triggers at each payment written. The keyed-read test
(`test_pending_reads_integration.py`) now plants five states of the statistics: at most 5,000 rows a node for 500 files.

| Run | Result | Budget |
|---|---|---|
| 50k professional loans' nightly, every file's acceleration at the probe budget (`LOAN_PENDING=3`; 14:25–14:28 UTC, load 4.5 at its start, 2.3 at its end) | **201.1 s** (marking 0.35 s, 27 messages; the world built in 1,062 s); 50,000 « ok », every acceleration counted, 50,000 files noting money pending | 300 s |
| 50k B2B nightly (`test_engine_summary_scale_integration.py`, 14:29–14:31 UTC, load 3.1–3.5) | **26.1 s** (marking 0.24 s, 27 messages), second 25.0 s; 50,000 « ok » | 300 s |
| 50k credits imported and matched, then allocated (`test_allocation_scale_integration.py`, 14:31–14:35 UTC, load 4.6–5.3) | 33.9 s, **75.3 s** (chunks of 10,000 posted in 10.3–14.4 s); 1,000 returns imported and linked in 33.4 s | 240 s |

The VM was shared with other runs, as before: the loans' 201.1 s stand against 180.1 and 176.4 s at a load of 3.

## M3b-3 fix round 2 on the stack (2026-12-29, cloud session VM: 4 vCPU x86_64, 15 GB, local Supabase stack A, fresh `supabase db reset` before each)

What changed on the timed path: the nightly's replay only (`engine.replay`: the bound on « nothing was due » reads each
payment on one of its dates for the receipt and the delay's last day, `_Run._none_due`; a loan's figures stop at a
rescheduling whose table is not imported). The loader, the triggers and the statement and allocation paths are the same,
not timed again.

| Run | Result | Budget |
|---|---|---|
| 50k professional loans' nightly, every file's acceleration at the probe budget (`LOAN_PENDING=3`; 23:14–23:17 UTC, load 5.1 on average, 6.2 at most) | **213.4 s** (marking 0.38 s, 27 messages; the world built in 794 s); 50,000 « ok », every acceleration counted, 50,000 files noting money pending | 300 s |
| 50k B2B nightly (`test_engine_summary_scale_integration.py`, 23:18–23:20 UTC, load 4.6 on average) | **26.2 s** (marking 0.24 s, 27 messages), second 26.8 s; 50,000 « ok » | 300 s |

The loans' 213.4 s stand against 201.1 s on fix round 1's code, on a machine shared both times.

## M3b-3 fix round 3 on the stack (2026-12-30, cloud session VM: 4 vCPU x86_64, 15 GB, local Supabase stack A, fresh `supabase db reset` before each)

What changed on the timed path: the loader reads one column more of two reads it already made (`recorded_at` of
`schedule_line` and of `account_event`: which reschedulings were recorded since a table was imported), and the replay
compares them (`_Run._window`). No read more, no trigger; the statement and allocation paths are the same, not timed again.

| Run | Result | Budget |
|---|---|---|
| 50k professional loans' nightly, every file's acceleration at the probe budget (`LOAN_PENDING=3`; 05:01–05:06 UTC, load 4.1 on average, 5.7 at most) | **267.1 s** (marking 0.34 s, 27 messages; the world built in 874 s); 50,000 « ok », every acceleration counted, 50,000 files noting money pending | 300 s |
| 50k B2B nightly (`test_engine_summary_scale_integration.py`, 05:08 UTC, load 4.0 on average) | **32.3 s** (marking 0.26 s, 27 messages), second 27.5 s; 50,000 « ok » | 300 s |

The loans' 267.1 s stand against 213.4 s on fix round 2's code: the machine, not the code. The heaviest file's replay
makes 15,067 function calls for 15,003; in four runs of 600 replays of it on each code, one after the other, the best
took 2.91 ms on this one and 2.99 ms on that one, the medians going from 3.3 to 4.7 ms from one run to the next.

## M3b-3 fix round 5 on the stack (2026-12-30, cloud session VM: 4 vCPU x86_64, 15 GB, local Supabase stack A, fresh `supabase db reset` before)

What changed on the timed path: the replay reads the first unpaid instalment of a loan (the prescription's start) from the
interest our opening owes too, and each payment from the day it was credited. No read, column or trigger changed; the
statement, allocation and invoice paths are the same, not timed again.

| Run | Result | Budget |
|---|---|---|
| 50k professional loans' nightly, every file's acceleration at the probe budget (`LOAN_PENDING=3`; 09:37–09:42 UTC, load 6.5 on average, 7.4 at most, a unit suite of ours running beside it) | **285.9 s** (marking 0.49 s, 27 messages; the world built in 1,123 s); 50,000 « ok », every acceleration counted, 50,000 files noting money pending | 300 s |
| The same on another fresh reset (11:11–11:15 UTC, load 5.0 on average, 5.8 at most) | **279.7 s** (marking 0.36 s; the world built in 991 s); the same | 300 s |

They stand against 267.1 s at a load of 4.1 on fix round 3's code. A file of three payments pending, accelerated, makes
7,695 function calls a replay for 7,457 (3 % more); in six runs of 400 replays of it on each code, one after the other, the
best took 1.49 ms on this one and 1.48 ms on that one, each code's best going from 1.5 to 2.2 ms from one run to the next.

## M3b-3 fix round 6 on the stack (2026-12-30, cloud session VM: 4 vCPU x86_64, 15 GB, local Supabase stack A, fresh `supabase db reset` before)

What changed on the timed path: the replay reads the first unpaid instalment of a loan (the prescription's start) with the
same rule on any day the loan begins to owe more than its schedule says, and the day a correction adds a sum. No read,
column or trigger changed; the statement, allocation and invoice paths are the same, not timed again.

| Run | Result | Budget |
|---|---|---|
| 50k professional loans' nightly, every file's acceleration at the probe budget (`LOAN_PENDING=3`; 15:31–15:35 UTC, load 4.9 on average, 5.2 at most, our integration tests and a property run of ours beside it) | **227.3 s** (marking 0.38 s, 27 messages; the world built in 763 s); 50,000 « ok », every acceleration counted, 50,000 files noting money pending | 300 s |

A run at 14:48–14:52 (load 4.4), before the last correction of the same reading, gave 241.2 s. A file of three payments
pending, accelerated, makes 7,591 function calls a replay, for 7,680 on fix round 5's code: our start's own day is read
once, no longer twice.

## M3b-4 consumer instalment loan (2026-12-13, cloud session VM: 4 vCPU x86_64, 15 GB, local Supabase stack, fresh `supabase db reset`)

What changed on the timed paths: the nightly's per-file work only. Every loan file's replay now computes its
limitation start through `replay._forclusion_start` (C. conso R312-35): the first unregularised incident walked back on
the oldest instalments at the reading day, then, for each restart before the acceleration, whether the forclusion was
acquired before it (the incident read at each due date, payment and return between them) and the incident after it.
The professional loan's prescription reads the same walk-back. No new read in the loader or the nightly, no trigger, no
table: there is no new query to EXPLAIN; the statement import, matching and allocation are untouched (not re-timed).

| Run (2026-12-13) | Result | Budget |
|---|---|---|
| 50k consumer loans' nightly (`test_consumer_loan_scale_integration.py`, 01:51) | **87.7 s** (marking 0.29 s, 27 messages; the world built in 574 s); 50,000 « ok », every acceleration counted with its D312-16 indemnity (270,86 €), 50,000 delay notes, 10,000 restarts read as « unread » (a rescheduling on every fifth file), 5,000 files noting money pending | 300 s |
| 50k professional loans' nightly (`test_professional_loan_scale_integration.py`, 02:06) | **97.9 s** (marking 0.28 s, 27 messages; the world built in 588 s); 50,000 « ok », every acceleration counted, 5,000 files noting money pending — M3b-3 measured 113.9 s and 135.8 s on 2026-12-12 | 300 s |
| Pure replay of example 1 (`engine_helpers.consumer`, 300 runs, through 2026-12-13) | 1.48 ms a file; 1.51 ms with a rescheduling before the acceleration (the acquisition check and the restart's reading) | — |

CI's `scale` job runs every `*scale_integration.py` with `LOAN_FILES=10000`: the consumer world adds about two minutes
(10,000 openings at ~11 ms each, then the nightly), the 50k figures above being the benchmark.

### M3b-4 review round 1 (2026-12-13, the same VM, fresh `supabase db reset` before each run)

What changed on the timed paths: the nightly's per-file work only. The forclusion's walk-back reads each payment at its
own date (a bank payment's booking date, from the facts already loaded: no new read), the acquisition check before a
restart also reads the recorded court claims and stops at the first day the recorded table cannot say; payments before
our start are allocated on it in the order of their own dates (a sort key). No loader read, trigger or table changed:
nothing new to EXPLAIN; the statement import, matching and allocation are untouched (not re-timed).

| Run (2026-12-13) | Result | Budget |
|---|---|---|
| 50k consumer loans' nightly (`test_consumer_loan_scale_integration.py`, 10:19) | **91.7 s** (marking 0.31 s, 27 messages; the world built in 647 s); 50,000 « ok », every acceleration counted with its D312-16 indemnity, 50,000 delay notes, 10,000 restarts noted `rescheduling:not_recorded:kept`, 5,000 files noting money pending | 300 s |
| 50k professional loans' nightly (`test_professional_loan_scale_integration.py`, 10:32) | **104.4 s** (marking 0.34 s, 27 messages; the world built in 645 s); 50,000 « ok », every acceleration counted, 5,000 files noting money pending | 300 s |
| Pure replay of example 1 (`engine_helpers.consumer`, 300 runs, through 2026-12-13) | 1.03 ms a file; 1.22 ms with a rescheduling before the acceleration | — |

### M3b-4 review round 2 (2026-12-13, the same VM, fresh `supabase db reset` before each run)

What changed on the timed paths: the nightly's per-file work only. Whether a forclusion was acquired before a restart is
decided on its uninterrupted last day, the recorded court claims read once when it ran out
(`limitation.interruptions`); a returned payment's note replays the walk-back once or twice per returned payment, only
when the returns move the incident. No loader read, trigger or table changed: nothing new to EXPLAIN; the statement
import, matching and allocation are untouched (not re-timed). The VM was shared with other runs (load average 3 to 8 on
4 CPUs).

| Run (2026-12-13) | Result | Budget |
|---|---|---|
| 50k consumer loans' nightly (`test_consumer_loan_scale_integration.py`, 15:14) | **89.7 s** (marking 0.27 s, 27 messages; the world built in 564 s); 50,000 « ok », every acceleration counted with its D312-16 indemnity, 50,000 delay notes, 10,000 restarts read as unread, 5,000 files noting money pending | 300 s |
| 50k professional loans' nightly (`test_professional_loan_scale_integration.py`, 15:26) | **118.6 s** (marking 0.34 s, 27 messages; the world built in 602 s); 50,000 « ok », every acceleration counted, 5,000 files noting money pending | 300 s |
| Pure replay of example 1 (`engine_helpers.consumer`, 300 runs, through 2026-12-13) | 0.99 ms a file; 1.15 ms with a rescheduling before the acceleration | — |

### M3b-4 review round 3 (2026-12-13, the same VM, fresh `supabase db reset` before each run)

What changed on the timed paths: the nightly's per-file work only. A loan without any schedule now returns from the
forclusion before any acquisition check or restart's table is read (one start note; the restarts' notes that read no
table are written before it: review round 4); a loan with a schedule runs as before. No loader
read, trigger or table changed: nothing new to EXPLAIN; the statement import, matching and allocation are untouched (not
re-timed). The VM was shared with other runs (load average 4 to 6 on 4 CPUs).

| Run (2026-12-13) | Result | Budget |
|---|---|---|
| 50k consumer loans' nightly (`test_consumer_loan_scale_integration.py`, 21:49) | **88.1 s** (marking 0.26 s, 27 messages; the world built in 633 s); 50,000 « ok », every acceleration counted with its D312-16 indemnity, 50,000 delay notes, 10,000 restarts read as unread, 5,000 files noting money pending | 300 s |
| 50k professional loans' nightly (`test_professional_loan_scale_integration.py`, 22:02) | **100.5 s** (marking 0.40 s, 27 messages; the world built in 615 s); 50,000 « ok », every acceleration counted, 5,000 files noting money pending | 300 s |
| Pure replay of example 1 (`engine_helpers.consumer`, 300 runs, through 2026-12-13) | 1.49 ms a file; 1.34 ms with a rescheduling before the acceleration; 0.43 ms without a schedule (the rescheduling and the acceleration recorded) | — |

### M3b-4 review round 4 (2026-12-14, the same VM, fresh `supabase db reset` before the run)

What changed on the timed paths: the nightly's per-file work only, one condition in the forclusion's restart loop (a
restart whose table is not read keeps the start only when it is an incident read before it, else no date). No loader
read, trigger or table changed: nothing new to EXPLAIN; the professional loan's nightly, the statement import, matching
and allocation are untouched (not re-timed). The world's rescheduled files keep their start (#30 unpaid before the
rescheduling): the same 10,000 notes `rescheduling:not_recorded:kept`.

| Run (2026-12-14) | Result | Budget |
|---|---|---|
| 50k consumer loans' nightly (`test_consumer_loan_scale_integration.py`, 17:52) | **91.1 s** (marking 0.28 s, 27 messages; the world built in 601 s); 50,000 « ok », every acceleration counted with its D312-16 indemnity, 50,000 delay notes, 10,000 restarts read as unread, 5,000 files noting money pending | 300 s |

### M3b-4 review round 5 (2026-12-20, the same VM, fresh `supabase db reset` before each run)

What changed on the timed paths: the nightly's per-file work only. Each file's replay reads, once, whether a loan's
recorded table was replaced by a recorded rescheduling or measures whose own table is not recorded
(`replay._replaced`, from the schedule windows already computed); from that day nothing more of the loan is computed
(one dictionary lookup in the per-day checks). The forclusion's acquisition check returns at once for a restart on or
before our start, and a line that is not a loan reads no forclusion. No loader read, trigger or table changed: nothing
new to EXPLAIN; the statement import, matching and allocation are untouched (not re-timed). Every loan pack reads the
replacement, the B2B nightly the extra checks only, so the three nightlies were re-timed. The consumer world's
rescheduled files (every fifth, none with money pending) are now provisional (`schedule_replaced`), their
accelerations not judged. The VM was shared with other runs (load average 3 to 7 on 4 CPUs).

| Run (2026-12-20) | Result | Budget |
|---|---|---|
| 50k consumer loans' nightly (`test_consumer_loan_scale_integration.py`, 11:49) | **87.4 s** (marking 0.31 s, 27 messages; the world built in 631 s); 40,000 « ok » and 10,000 « provisoire » (the rescheduled files), 40,000 accelerations counted with their D312-16 indemnity, 40,000 delay notes, 10,000 restarts read as unread, 5,000 files noting money pending | 300 s |
| 50k professional loans' nightly (`test_professional_loan_scale_integration.py`, 12:24) | **109.9 s** (marking 0.31 s, 27 messages; the world built in 640 s); 50,000 « ok », every acceleration counted, 5,000 files noting money pending | 300 s |
| 50k B2B files' nightly (`test_engine_summary_scale_integration.py`, 12:50) | **29.1 s** (marking 0.27 s, 27 messages), the second nightly 28.8 s; 50,000 « ok », 233 files noting a payment read at its value date | 300 s |
| Pure replay of example 1 (`engine_helpers.consumer`, 300 runs, through 2026-12-20) | 1.00 ms a file; 0.94 ms with a rescheduling before the acceleration (nothing more of the loan computed from it) | — |

### M3b-4 review round 6 (2026-12-20, the same VM, fresh `supabase db reset` before each run)

What changed on the timed paths: the nightly's per-file work only. After a replacement whose own table is not recorded
the capital not yet due is read on the replacement's eve (`replay._not_yet_due`, one date comparison at each
allocation) and noted once (`_held_notes`); a table whose first due date is its replacement's day is read as the one it
put in place (`_window`, the same schedule windows); a later restart before our start returns at once from the
forclusion's acquisition check. No loader read, trigger or table changed: nothing new to EXPLAIN; the statement import,
matching and allocation are untouched (not re-timed). The B2B nightly reads none of it (no schedule): not re-timed. The
two loan nightlies were re-timed. The VM was shared with other runs (load average 3 to 6 on 4 CPUs).

| Run (2026-12-20) | Result | Budget |
|---|---|---|
| 50k consumer loans' nightly (`test_consumer_loan_scale_integration.py`, 20:06) | **87.7 s** (marking 0.39 s, 27 messages; the world built in 517 s); 40,000 « ok » and 10,000 « provisoire » (the rescheduled files), 40,000 accelerations counted with their D312-16 indemnity, 40,000 delay notes, 10,000 restarts read as unread, 5,000 files noting money pending | 300 s |
| 50k professional loans' nightly (`test_professional_loan_scale_integration.py`, 20:16) | **97.4 s** (marking 0.26 s, 27 messages; the world built in 759 s); 50,000 « ok », every acceleration counted, 5,000 files noting money pending | 300 s |
| Pure replay of example 1 (`engine_helpers.consumer`, 300 runs, through 2026-12-20) | 1.04 ms a file; 0.82 ms with a rescheduling before the acceleration and 1 000,00 € paid after it (the capital not yet due on its eve held) | — |


### M3b-4 review round 7 (2026-12-21, the same VM, fresh `supabase db reset` before each run)

What changed on the timed paths: the nightly's per-file work only. A loan's schedule windows are read as before
(`replay._windows`, the same sorted replacements); only a table due first on a replacement's day is read a second way
(`_reading`): the forclusion's start twice and the prescription's incident twice, for that loan alone; the pre-start
acquisition check reads the table's first due date instead of the restart's. No loader read, trigger or table changed:
nothing new to EXPLAIN; the statement import, matching and allocation are untouched (not re-timed). The B2B nightly
reads none of it (no schedule): not re-timed. The two loan nightlies were re-timed. The VM was shared with other runs.

| Run (2026-12-21) | Result | Budget |
|---|---|---|
| 50k consumer loans' nightly (`test_consumer_loan_scale_integration.py`, 02:12) | **72.6 s** (marking 0.23 s, 27 messages; the world built in 493 s); 40,000 « ok » and 10,000 « provisoire » (the rescheduled files), 40,000 accelerations counted with their D312-16 indemnity, 40,000 delay notes, 10,000 restarts read as unread, 5,000 files noting money pending | 300 s |
| 50k professional loans' nightly (`test_professional_loan_scale_integration.py`, 02:33) | **84.7 s** (marking 0.25 s, 27 messages; the world built in 506 s); 50,000 « ok », every acceleration counted, 5,000 files noting money pending | 300 s |
| Pure replay of example 1 (`engine_helpers.consumer`, 300 runs, through 2026-12-20) | 0.93 ms a file; 0.74 ms with a rescheduling on the contract table's first due date (read both ways, nothing of the loan computed from it); 0.83 ms with a rescheduling before the acceleration and 1 000,00 € paid after it | — |


### M3b-4 review round 8 (2026-12-21, the same VM, fresh `supabase db reset` before each run)

What changed on the timed paths: the nightly's per-file work only. The loader marks the lines it rebuilds from a file's
contract terms (`ScheduleLine.rebuilt`, set in `schedule.from_terms`: no new read); a loan's schedule windows take one
more test (a rebuilt table: replaced by its first recorded replacement); the reading of the first unregularised incident
looks for a replacement the tape alone reports before the table's first due date (one pass over the file's live events),
and a reading cut before an incident looks up the table's next due date; `limitation.dates` sorts its anchors' answers
into dates and `Unknown`. No loader read, trigger or table changed: nothing new to EXPLAIN; the statement import,
matching and allocation are untouched (not re-timed). `limitation.dates` serves every pack, so the B2B nightly was
re-timed with the two loan nightlies. The VM was shared with other runs (load average 3 to 8 on 4 CPUs).

| Run (2026-12-21) | Result | Budget |
|---|---|---|
| 50k consumer loans' nightly (`test_consumer_loan_scale_integration.py`, 07:28) | **96.2 s** (marking 0.28 s, 27 messages; the world built in 613 s); 40,000 « ok » and 10,000 « provisoire » (the rescheduled files), 40,000 accelerations counted with their D312-16 indemnity, 40,000 delay notes, 10,000 restarts read as unread, 5,000 files noting money pending | 300 s |
| 50k professional loans' nightly (`test_professional_loan_scale_integration.py`, 08:10) | **108.8 s** (marking 0.40 s, 27 messages; the world built in 757 s); 50,000 « ok », every acceleration counted, 5,000 files noting money pending | 300 s |
| 50k B2B files' nightly (`test_engine_summary_scale_integration.py`, 08:25) | **30.2 s** (marking 0.28 s, 27 messages), the second nightly 28.8 s; 50,000 « ok », 234 files noting a payment read at its value date | 300 s |

The two loan nightlies ran slower than round 7's (72.6 → 96.2 s, 84.7 → 108.8 s) on the shared VM; building their
worlds, which runs none of the changed code, slowed by as much (493 → 613 s, 506 → 757 s), and both stay within a third
of the budget. The pure replay, `ca3c3e8`'s engine and this round's run alternately four times (100 runs each, through
2026-12-20, load average 4.6 to 5.6; the fastest of the four): example 1 0.99 → 1.12 ms a file; a rescheduling on the
contract table's first due date 0.78 → 0.88 ms; a tape rescheduling before the table's first due date 0.95 → 1.13 ms;
our servicing ending before the acceleration 1.05 → 1.08 ms; a rescheduling before the acceleration and a payment after
it 0.98 → 0.92 ms. The spread between runs of one engine (up to about 1 ms) is wider than any of these gaps; at most about
0.2 ms a file, 10 s on 50,000.

### M3b-4 review round 9 (2026-12-27, the same VM, a fresh `supabase db reset` before the run)

What changed on the timed paths: the replacements the seller's tape alone reports are listed once
(`replay._tape_replacements`), for the consumer forclusion only. No loader read, trigger or table changed: nothing new to
EXPLAIN. The B2B and professional nightlies read none of it (no forclusion in their packs; the professional loan's
prescription never asks for the tape's replacements), nor do the statement import, matching and allocation: not re-timed.

| Run (2026-12-27) | Result | Budget |
|---|---|---|
| 50k consumer loans' nightly (`test_consumer_loan_scale_integration.py`, 09:37) | **76.8 s** (marking 0.23 s, 27 messages; the world built in 469 s; load average 9.2 at the start, 4.2 at the end); 40,000 « ok » and 10,000 « provisoire » (the rescheduled files), 40,000 accelerations counted with their D312-16 indemnity, 40,000 delay notes, 10,000 restarts read as unread, 5,000 files noting money pending | 300 s |

The pure replay, `8bfa406`'s engine and this round's run alternately four times (CPU time, the best of twenty batches of
20 replays, through 2026-12-20): example 1 1.58 to 1.64 ms a file before, 1.01 to 1.63 ms after; a tape rescheduling
before the table's first due date 1.01 to 1.03 ms before, 0.60 to 1.02 ms after; the tape's and ops' rescheduling of one
day 0.86 to 1.35 ms before, 0.81 to 1.34 ms after: no difference beyond the VM's noise.

### M3b-4 review round 10 (2026-12-27, the same VM, a fresh `supabase db reset` before the run)

What changed on the timed paths: the note of a payment a file hors calcul does not impute (`replay.run`: its text and its
own date, once per such payment) and the date the notice's notes name a payment by; no loader read, trigger or table:
nothing new to EXPLAIN. No 50k world has a file hors calcul, so none of them runs the first line: the consumer nightly is
the check, the B2B and professional ones, the statement import, matching and allocation were not re-timed.

| Run (2026-12-27) | Result | Budget |
|---|---|---|
| 50k consumer loans' nightly (`test_consumer_loan_scale_integration.py`, 17:22) | **80.4 s** (marking 0.24 s, 27 messages; the world built in 554 s; load average 6.3 at the start, 3.6 at the end); 40,000 « ok » and 10,000 « provisoire » (the rescheduled files), 40,000 accelerations counted with their D312-16 indemnity, 40,000 delay notes, 10,000 restarts read as unread, 5,000 files noting money pending | 300 s |

The pure replay, `cc19bf8`'s engine and this round's run alternately four times (CPU time, the best of twenty batches of
20 replays): example 1 and five payments 1.21 to 1.86 ms a file before, 1.21 to 2.02 ms after; a file hors calcul and
five payments it does not impute 0.80 to 1.25 ms before, 0.80 to 1.42 ms after; a professional loan, its notice and three
payments 1.25 to 2.19 ms before, 1.25 to 2.14 ms after: no difference beyond the VM's noise.

### M3b-4 review round 11 (2026-12-27, the same VM, a fresh `supabase db reset` before each run)

What changed on the timed paths: the readings of a notice's delay (`replay._readings`, `_probe`, `readings.in_time`: each
payment at its own date, the loan's accelerations left out) and the order a file's payments are imputed in
(`replay.run`'s sort key); no loader read, trigger or table: nothing new to EXPLAIN. The statement import, matching and
allocation are untouched, not re-timed.

| Run (UTC) | Result | Budget |
|---|---|---|
| 50k consumer loans' nightly (`test_consumer_loan_scale_integration.py`, 2026-12-27 22:49) | **89.0 s** (marking 0.54 s, 27 messages; the world built in 767 s; load average 9.2 at the start, 5.1 at the end); 40,000 « ok » and 10,000 « provisoire » (the rescheduled files), 40,000 accelerations counted with their D312-16 indemnity, 40,000 delay notes, 10,000 restarts read as unread, 5,000 files noting money pending | 300 s |
| 50k professional loans' nightly (`test_professional_loan_scale_integration.py`, 2026-12-28 00:27) | **91.2 s** (marking 0.22 s, 27 messages; the world built in 475 s; load average 4.5 at the start, 3.5 at the end); 50,000 « ok », every acceleration counted, 5,000 files noting money pending | 300 s |
| 50k B2B files' nightly (`test_engine_summary_scale_integration.py`, 2026-12-28 00:25) | **23.7 s** (marking 0.21 s, 27 messages), the second nightly 26.2 s (load average 3.9 at the start, 4.5 at the end); 50,000 « ok », 240 files noting a payment read at its value date | 300 s |

The pure replay, `ae684a5`'s engine and this round's run alternately four times (CPU time, the best of twenty batches of
20 replays; the first run of `ae684a5`, slower throughout, left out): example 1 and five payments 1.20 to 1.21 ms a file
before, 1.22 to 1.25 ms after; a file hors calcul and five payments 0.79 to 0.80 ms before, 0.79 to 0.81 ms after; a
professional loan, its notice and three payments 1.25 to 1.27 ms before, 1.26 to 1.28 ms after; a consumer notice whose
delay ended before our start and three payments before it 1.11 to 1.12 ms before, 1.07 to 1.09 ms after.

### M3b-4 on M3b-3's final head (2026-12-29, the same VM, stack A, a fresh `supabase db reset` before each run)

What changed on the timed paths: the replay is M3b-3's (its section above, the readings of a delay sharing one replay)
with the forclusion's own readings; the loader is M3b-3's; `public.import_schedule` reads the file's events by their key
once per import; and the pending marks' first question, asked at each statement that writes payments, is read through an
index of its own (`20261213090300`, M3b-3's `20261211090700` since). On the replay alone, one after the other on the same machine, at nine readings: 2.9
ms of processor time a professional file on `92b16be`, 3.0 to 3.1 here; 3.0 to 3.1 a consumer one.

| Run | Result | Budget |
|---|---|---|
| 50k consumer loans' nightly, every file's acceleration at the probe budget (new: `LOAN_PENDING=3`, three payments pending of two dates each) | **260.4 s** (11:38–11:43 UTC, load 3.5 to 5.4, 4.4 on average: stack B's integration step ran beside it; marking 0.59 s, 27 messages); **255.3 s** run again (13:10–13:14 UTC, load 3.3 to 5.0, 3.9 on average; the world built in 1,084 s); 50,000 « ok », every acceleration counted with its D312-16 indemnity, 50,000 delay notes | 300 s |
| 50k consumer loans' nightly, the test's default (a rescheduling on every fifth file, money pending on every tenth) | **84.3 s** (12:50 UTC, load 4.7 to 5.2; marking 0.34 s; the world built in 562 s); 40,000 accelerations counted, 10,000 files provisional at their rescheduling, 5,000 noting money pending | 300 s |
| 50k professional loans' nightly, every file's acceleration at the probe budget (`LOAN_PENDING=3`) | **227.8 s** (12:36–12:40 UTC, load 3.0 to 3.7, stack B's integration step beside it; marking 0.38 s); 50,000 « ok », every acceleration counted. `92b16be` had taken 180.1 and 176.4 s | 300 s |
| 50k B2B nightly (`test_engine_summary_scale_integration.py`, 12:11 UTC, load 3.6 to 4.7) | **35.3 s** (marking 0.48 s), second 32.8 s; 50,000 « ok » | 300 s |
| 50k-line statement import (`test_statement_scale_integration.py`, 12:13 UTC, load 3.2 to 3.6) | **26.5 s**; the same lines again 6.6 s | 240 s |
| 50k credits imported and matched, then allocated (`test_allocation_scale_integration.py`, 12:15 UTC, load 2.9 to 3.8) | 33.5 s, **72.3 s** (chunks of 10,000 posted in 9.8–13.4 s); 1,000 returns imported and linked in 25.1 s | 240 s |

The pending marks' first question, `explain (analyze)` on 10,500 loans of one servicer beside 500 invoice files of
another, for 500 files, with no statistics, analysed (alone or beside 3,000 or 40,000 other files) and each of these then
taken for empty: before, one entry of `account_pending_reading_idx` in most, but on an `account`
analysed and taken for empty a bitmap of all the servicer's entries (10,500) or `account_tenant_key` read whole; after,
an index scan of `account_pending_reading_idx`, no more than one row, in every one.

### M3b-4 fix round 1 on the stack (2026-12-29, the same VM, stack A, a fresh `supabase db reset` before each run)

What changed on the timed paths: M3b-3's fix round 1 (« M3b-3 fix round 1 on the stack » above), and the forclusion's
arrears, which sum what the loan still has of a payment the bank took back in part (`replay._incident_arrears`: the
file's payments read once a day of the walk, as before; no read of the database, so nothing new to EXPLAIN).

| Run | Result | Budget |
|---|---|---|
| 50k consumer loans' nightly, every acceleration at nine readings (`LOAN_PENDING=3`; 20:34–20:37 UTC, load 3.5 falling to 1.5) | **188.7 s** (marking 0.30 s, 27 messages; the world built in 1,032 s); 50,000 « ok », every acceleration counted with D312-16, 50,000 files noting money pending | 300 s |
| 50k professional loans' nightly, nine readings (21:11–21:15 UTC, load 5.0 to 6.9) | **259.7 s** (marking 0.83 s; the world built in 1,404 s); 50,000 « ok », every acceleration counted. M3b-3's own head took 201.1 s at a load of 2.3 to 4.5 | 300 s |
| 50k B2B nightly (20:44–20:47 UTC, load 4.8) | **33.6 s** (marking 0.63 s), second 42.0 s; 50,000 « ok » | 300 s |
| 50k credits imported and matched, then allocated (20:39–20:43 UTC, load 3.6) | 34.2 s, **81.2 s** (chunks of 10,000 posted in 10.7–13.7 s); 1,000 returns imported and linked in 53.3 s | 240 s |
| 50k-line statement import (21:16 UTC, load 5.0 to 5.7) | **35.3 s**; the same lines again 12.3 s | 240 s |

Beside them ran stack B's pgTAP and integration step (all but the first) and another agent's runs.

### M3b-4 fix round 2 on the stack (2026-12-30, the same VM, stack A, a fresh `supabase db reset` before each run)

What changed on the timed paths: the nightly's replay alone — M3b-3's fix round 2 (« M3b-3 fix round 2 on the stack »
above), and what the bank left of a payment, looked up among the file's payments when the file is hors calcul
(`replay._outside`). The loader, the triggers, the statement and allocation paths are the same, not timed again; no read
of the database is new.

| Run | Result | Budget |
|---|---|---|
| 50k consumer loans' nightly, every acceleration at nine readings (`LOAN_PENDING=3`; 01:29–01:33 UTC, load 5.2 falling to 4.1) | **204.3 s** (marking 0.39 s, 27 messages; the world built in 1,938 s); 50,000 « ok », every acceleration counted with D312-16, 50,000 files noting money pending | 300 s |
| 50k professional loans' nightly, nine readings (02:40–02:43 UTC, load 3.5 falling to 1.1) | **202.2 s** (marking 0.34 s; the world built in 1,004 s); 50,000 « ok », every acceleration counted. M3b-3's own head took 213.4 s at a load of 5.1 | 300 s |
| 50k B2B nightly (03:02–03:03 UTC, load 2.6 to 2.9) | **24.1 s** (marking 0.24 s, 27 messages), second 25.7 s; 50,000 « ok » | 300 s |

Beside them ran another agent's suites and stack B's.

### M3b-4 fix round 3 on the stack (2026-12-30, the same VM, stack A, a fresh `supabase db reset` before each run)

What changed on the timed paths: M3b-3's fix round 3 (« M3b-3 fix round 3 on the stack » above) — `recorded_at` read with
the schedule's lines and the file's facts, the replaced table's day compared with it —, here for the surendettement
measures too. No read of the database is new; the triggers, the statement and allocation paths are the same, not timed
again.

| Run | Result | Budget |
|---|---|---|
| 50k consumer loans' nightly, every acceleration at nine readings (`LOAN_PENDING=3`; 07:26–07:30 UTC, load 5.3 on average, 6.8 at most) | **206.7 s** (marking 0.31 s, 27 messages; the world built in 1,406 s); 50,000 « ok », every acceleration counted with D312-16, 50,000 files noting money pending | 300 s |
| 50k professional loans' nightly, nine readings (08:32–08:35 UTC, load 5.0 on average, 6.9 at most) | **220.7 s** (marking 0.49 s, 27 messages; the world built in 891 s); 50,000 « ok », every acceleration counted | 300 s |
| 50k B2B nightly (08:37–08:38 UTC, load 3.8 to 4.8) | **25.8 s** (marking 0.33 s, 27 messages), second 28.9 s; 50,000 « ok » | 300 s |

Beside them ran another agent's suites and stack B's.

### M3b-4 on M3b-3's final head, `bd60f5b` (2026-12-30, the same VM, stack A, a fresh `supabase db reset` before each run)

What changed on the timed paths: the first unpaid instalment of a loan is read once for the professional prescription and
the consumers' forclusion (`replay._walk`), our opening by component and as one sum. No read, column or trigger changed
beside M3b-3's; the statement, allocation and invoice paths are the same, not timed again.

| Run | Result | Budget |
|---|---|---|
| 50k consumer loans' nightly, every acceleration at nine readings (`LOAN_PENDING=3`; 14:16–14:20 UTC, load 4.4 on average, 5.7 at most) | **227.0 s** (marking 0.37 s, 27 messages; the world built in 1,057 s); 50,000 « ok », every acceleration counted with D312-16, 50,000 files noting money pending | 300 s |
| 50k professional loans' nightly, nine readings (15:13–15:16 UTC, load 4.7 on average, 5.7 at most) | **236.8 s** (marking 0.56 s, 27 messages; the world built in 1,165 s); 50,000 « ok », every acceleration counted, 50,000 files noting money pending | 300 s |

Beside them ran other agents' suites. The replay of the professional world's file (three payments pending, accelerated) makes
7,524 function calls for 7,680 on `bd60f5b`, counted the same way; on two sets of 250 random files of each kind,
4,860 and 2,828 for 5,174 and 2,913 there (professional), and 5,758 and 4,604 for 5,549 and 4,273 on `b832969` (consumers).

**Carried on `d03e448`** (2026-12-30, the same VM, stack A, a fresh `supabase db reset` before each run). What changed on the
timed paths: the first unpaid instalment reads the corrections booked on a loan, when there are any, and the interest the
run booked once a loan. No read, column or trigger changed.

| Run | Result | Budget |
|---|---|---|
| 50k consumer loans' nightly, every acceleration at nine readings (`LOAN_PENDING=3`; 19:53–19:56 UTC, load 5.0 on average, 6.8 at most) | **208.5 s** (marking 0.30 s, 27 messages; the world built in 1,180 s); 50,000 « ok », every acceleration counted with D312-16, 50,000 files noting money pending | 300 s |
| 50k professional loans' nightly, nine readings (20:38–20:42 UTC, load 4.7 on average, 6.0 at most) | **216.4 s** (marking 0.44 s, 27 messages; the world built in 2,503 s); 50,000 « ok », every acceleration counted, 50,000 files noting money pending | 300 s |

Our own other jobs were paused while each was timed; another agent's ran on. Both ran before the last edits of the reading,
which spare a loan without a correction a few calls. Function calls a replay, counted the same way on each head: the file
of the professional world 7,527, for 7,580 on M3b-3's head and 7,527 on `5c8da88`; of the consumer world 14,737 for 14,746
there; two sets of 250 random files, 4,891 and 2,823 (professional; 5,048 and 2,867 on M3b-3's head), 5,772 and 4,767
(consumers; 5,773 and 4,613 on `5c8da88`: the second set is of files with corrections).

## M3c-1 step 1: the ledger's sets read by key, and what a close will post (2026-12-31, the same VM, 4 vCPU x86_64, 15 GB, local Supabase stacks, a fresh `supabase db reset` before each run)

Migration `20261214090000_ledger_set_keyed_reads.sql`; plan `docs/design/m3c-1-plan.md` §4.1, §7, §13. Other agents' suites and
50,000-file runs shared the machine all day: every figure has its load average, and the same sets took from one to four times
as long with it.

### The report, on the functions as they were

« 10,500 entries took more than 2 minutes a call on a ledger just vacuumed empty. » One set of 10,500 entries of 3 lines (4 for
the allocations), one call of `private.ledger_post_set()`, the checks of a commit, the commit:

| Set | Before: the ledger's pages kept by the vacuum (`relpages > 0, reltuples = 0`) | Before: pages given back, a small post first | Now, the same two |
|---|---|---|---|
| Accruals (two sets) | 3.4 and 3.7 s | 4.9 and 4.6 s | 5.4 and 4.6 s; 5.8 and 5.2 s |
| Reversals | **cancelled after 180 s**, 6,888 verified: 172.7 s in I6's read, 443 million buffers | 26.6 s, of which 17.4 s in one statement of `private.ledger_entry_guard` | **6.2 s**; 7.5 s |
| Capitalisations | cancelled after 180 s | 6.8 s | 7.7 s; 7.4 s |
| Allocations | cancelled after 180 s | 8.6 s | 8.8 s; 14.3 s |

Load average 4.8 to 5.9 before, 5.5 to 7.0 after: the lines that take longer are the machine's (next table).

### Old and new bodies in turn, on one ledger

20,000 files of two items, 80,000 entries, analysed. Each round posts the same sets with the old bodies, then the new ones (or
the reverse), rolled back. Load average 5 to 8.

| Set | 1,000 entries, median of 12 (best) | 10,000 entries, best of 6 |
|---|---|---|
| Accruals | 1.41 → 1.07 s (0.83 → 0.36) | 3.13 → 3.23 s |
| Allocations | 2.10 → 1.87 s (1.13 → 0.97) | 5.46 → 5.47 s |
| Reversals | 2.70 → 1.48 s (0.89 → 0.91) | 6.68 → 4.84 s |

A set of 10,000 gains nothing on accruals and allocations: a probe a row costs what one read of tables of that size did. The
gain is that the cost no longer grows with them. (I6's « only the side the entry moves » came after these rounds: 50
reversals of 200 lines on receivables of 35 postings, 3.0 to 5.6 s without it, 1.1 to 1.3 s with it.) One entry a call,
median of 60 at a load of 7: accrual 25 → 21 ms, allocation 23 → 18 ms, reversal 25 → 17 ms.

### What a posting batch will hold (`worker/tests/ledger_set_timing.py`)

The final functions, with the draft of `accrual_segment` (§4.2: its key, its checks, one part a receivable line, its stop guard
reading the file's events) and its sum checked entry by entry at the end, planted by the script. Each line is a transaction;
« lock » runs from the post to the end of the commit. Best and median of three runs (more where given); load average 4.7 to 5.9
on the reset database (5,000 files), 4.6 to 5.5 on a ledger of 50,000 files and 200,000 entries.

| Set | Lines | Lock, reset database | ms an entry | Lock, 50,000 files | ms an entry |
|---|---|---|---|---|---|
| 500 accruals of 3 lines | 1,500 | 0.20 / 0.21 s | 0.41 | 0.22 / 0.24 s | 0.48 |
| 1,000 accruals of 3 lines | 3,000 | 0.38 / 0.39 s | 0.39 | 0.40 / 0.41 s | 0.41 |
| 2,000 accruals of 3 lines | 6,000 | 0.68 / 0.76 s | 0.38 | 0.78 / 0.81 s | 0.40 |
| 5,000 accruals of 3 lines | 15,000 | 2.01 / 2.09 s | 0.42 | 1.93 / 2.01 s | 0.40 |
| the same four, parts summed by one statement | | 0.19, 0.38, 0.69, 1.86 s | 0.34–0.38 | 0.20, 0.47, 0.74, 1.88 s | 0.37–0.47 |
| 50 accruals of 200 lines | 10,000 | 0.57 / 0.61 s | 12 | 0.64 / 0.65 s | 13 |
| 500 accruals of 200 lines | **100,000** | 5.98 / 6.41 s | 13 | 6.57 / 7.25 s | 15 |
| 50 reversals of 200 lines, 31 postings a receivable | 10,000 | 0.93 / 0.94 s | 19 | 0.91 / 0.95 s | 19 |
| 1,000 reversals of 3 lines | 3,000 | 0.53 / 0.93 s | 0.93 | 0.58 / 1.06 s | 1.06 |
| 2,000 reversals of 3 lines (**2,000 files**) | 6,000 | 1.19 / 1.66 s | 0.83 | 1.56 / 2.59 s | 1.30 |
| 1,000 entries of a correction (83 files, 6 closes each: reversals, then accruals; 12 calls) | 3,000 | 0.72 / 0.80 s | 0.80 | 0.50 / 0.89 s | 0.89 |
| 5,000 entries of a correction (416 files; 2 calls) | 15,000 | 3.49 / 3.59 s | 0.72 | 3.04 / 3.37 s | 0.68 |

A close of the 50,000 files, one accrual each, every call of it (posting only: nothing is computed, no plan is stored):

| Calls of | Run 1 (load 4.4–4.8) | Run 2 (7.4–8.2) | Run 3 (5.0–7.1) | Run 4, the final functions (4.9–5.0) |
|---|---|---|---|---|
| 5,000, opening the files' accounts | 25.5 s | 93.6 s | 25.4 s | 23.1 s |
| **1,000** | 28.2 s | 95.9 s | 32.6 s | **22.4 s** |
| 2,000 | 28.8 s | 93.4 s | 44.9 s | 21.1 s |
| 5,000 | 21.0 s | 78.6 s | 37.5 s | 21.9 s |

12,000 entries of a correction (1,000 files, six closes each):

| Calls of about | Run 1, reset / 50,000 files | Run 2 | Run 3 | Run 4 |
|---|---|---|---|---|
| 1,000 entries | 10.5 / 13.1 s | 32.8 / 9.6 s | 7.8 / 9.5 s | 10.0 / 10.8 s |
| 5,000 entries | 9.3 / 16.4 s | 27.7 / 8.9 s | 7.2 / 7.9 s | 8.7 / 8.4 s |

- **The close against its 120 s:** 22.4 s of posting and the calculation, 26 to 37 s in the nightly's own runs above: 50 to
  60 s, before the plans' storage and the summaries. On the machine of run 2 it would miss: 96 s of posting, and 37 to 49 s
  of calculation at such a load.
- **A rate corrected two years back against its 15 minutes** (600,000 entries for 50,000 files): 8 to 9 minutes in calls of
  1,000, 7 to 7.5 in calls of 5,000, before the calculation. On the machine of run 2, 27 minutes: missed.
- **The batch** stays at 1,000 entries and 10,000 lines (plan §5.3). At a load of 7 to 9 (run 2), 1,000 accruals held the
  lock 1.8 s (median) and 1.4 s (best) on the large ledger, over the 1.5 s of §7.
- Nothing here replays a file. Step 7 times the whole.

To run it again on a quiet machine, on a stack of one's own (it commits, and plants a table no migration has: reset after):
`supabase db reset && eval "$(scripts/local-env.sh)" && cd worker && uv run python tests/ledger_set_timing.py --world 50000`
(without `--world`, the reset database).

### The runs whose path changes (stack A)

| Run | Before (`fa5679c`) | After | Budget |
|---|---|---|---|
| Allocation, 50,000 payments | 79.1 s (post 9.9 to 13.7 s a job; load 4.5 on average, 5.1 at most) | **72.7 s** (post 9.0 to 14.9 s; load 7.1, 8.0) | 240 s |
| Receipts, 5,000 | 25 jobs in 72.6 s (load 6.7, 9.1) | **107.3 s** (load 8.9, 11.6), nearly all of it rendering, which no ledger function touches | 120 s |
| Payouts, 5,000: one batch line / 5,000 debits | 12.1 s / 11.4 s (load 5.4, 7.4) | **12.2 s / 13.5 s** (load 9.5, 14.4) | 60 s / 120 s |
