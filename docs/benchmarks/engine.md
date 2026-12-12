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
allocation to read). Five runs of this slice on fresh resets (the last four with the set-based read below), one run
of the base the same hour:

| Run (2026-12-12) | Confirmation of 50,000 files | Nightly | Second nightly |
|---|---|---|---|
| This slice (the read's first, correlated version), 11:23 | 20.4 s | 32.3 s (marking 0.32 s, 27 messages) | 31.8 s |
| This slice, 11:30 | 28.4 s | 36.9 s | 37.4 s |
| **Base 56a9308 (its own migrations, code and test), 11:27** | 30.7 s | **39.1 s** (marking 0.43 s) | 42.6 s |
| This slice, 11:35 | 27.7 s | 38.8 s | 38.6 s |
| This slice, 11:39 | 23.9 s | 34.5 s | 32.8 s |
| This slice, 11:42 | 19.9 s | 29.7 s (marking 0.25 s) | 32.2 s |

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

No plan reads `ledger_entry` beyond an index. A first version of the read (a correlated subquery per payment) was
replaced by this set-based one: its reversal subplan ran once per payment (loops=500) through whichever index the
planner chose, which would multiply a poor choice by the chunk's payments.

## M3b-2 B2C pack (2026-12-12, cloud session VM: 4 vCPU x86_64, 15 GB, local Supabase stack, fresh `supabase db reset`)

What changed on the timed path: the nightly's per-file work only — `limitation.dates` drops the tape's facts once per
file (a list comprehension) and skips credit notes; `summary_row` turns an interest stream blocked for want of its
notice into a note (one pass over the replay's statuses). No new read in the loader or the nightly. The committed B2C
pack's row is read only for a chunk holding B2C files (`engine_db.load_packs` reads the chunk's pack codes).

| Run (2026-12-12, 14:25) | Confirmation of 50,000 files | Nightly | Second nightly |
|---|---|---|---|
| This slice (`test_engine_summary_scale_integration.py`, the B2B world with half its payments valued earlier) | 20.2 s | **31.9 s** (marking 0.27 s, 27 messages) | 29.1 s (marking 0.38 s) |

Within the M3b-1 follow-up's range on the same VM the same day (29.7–38.8 s; its base 39.1 s); budget 5 minutes. Every
summary « Calcul à jour » (50,000 « ok »), 237 files noting a payment read at its value date (237 valued payments
allocated).

**The card's new read** (`private.rule_pack_limitation_lines`, migration `20261210090000`): no table read of its own —
`public.account_calc_card` passes it the version row it already read; it walks that row's `content`. EXPLAIN (ANALYZE,
BUFFERS) over both committed versions: Seq Scan of `private.rule_pack_version` (2 rows), 2.3 ms; the B2C version's
lines 1,000 times: 224 ms, 0.22 ms a call (28 shared buffers a call: the content's TOAST pages). One call per card
shown; nothing in the nightly calls it.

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
