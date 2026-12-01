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
