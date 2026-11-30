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
