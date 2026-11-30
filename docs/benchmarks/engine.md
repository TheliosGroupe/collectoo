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
