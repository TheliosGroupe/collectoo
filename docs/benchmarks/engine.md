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
