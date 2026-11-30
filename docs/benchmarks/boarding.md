# Boarding benchmark (M1-22)

`make bench-boarding` generates a synthetic EU-template tape with 1,000,000 loans and runs the
worker's boarding pipeline on it in a separate process, measuring that process only.

Pipeline measured: read the CSV files (all columns as text), profile them, transform and validate
every row (EU-template fields, claim types, legal regimes, required fields, duplicates, amounts,
references between tables), then build the staging rows and JSON-encode them chunk by chunk as the
COPY into `private.boarding_staging` does. Database writes and the commit are not in this
benchmark; the 50k-loan CI test covers them end to end (below).

## Result (2026-11-08, cloud session VM: 4 vCPU, 16 GB RAM)

| Input | Rows |
|---|---|
| T1 counterparties | 1,069,955 |
| T2.1 borrower–loan links | 1,069,955 |
| T3 loans | 1,000,000 |

| Step | Time |
|---|---|
| Read + profile (3 files, 560 MB of CSV) | 21.9 s |
| Transform + validate | 17.4 s |
| Staging rows + JSON encoding (7.28 M rows) | 17.6 s |
| **Total** | **57.3 s** |
| **Peak memory (RSS)** | **2,865 MB** (target < 4 GB) |
| Blocking issues | 0 |

Generating the synthetic files takes about 4.5 minutes and is not counted.

### What changed to reach this

A first run peaked at 7.4 GB. Three changes brought it down:

1. Staging rows stay typed in memory and are JSON-encoded 100,000 rows at a time while being
   written (the JSON of all 7.28 M rows alone was 3.8 GB).
2. Duplicate rows are found by hashing each row (8 bytes) and comparing full rows only where
   hashes collide: exact, without copying every column into one structure.
3. Columns that need no change (already clean text) are shared instead of copied, and the
   EU-template staging rows are built from the typed columns without a copy.

The largest remaining peak is profiling the 330 MB T3 file.

## 50k-loan end-to-end run (M1-21)

`worker/tests/test_scale_integration.py` boards 50,000 loans (53,533 counterparties) through the
real stack: upload to Storage, queue, profile, mock mapping proposal, approval, transform and
validation, staging, commit into Layer 2 and Layer 1, then (M2-05) confirmation by the worker,
which posts one opening entry per loan. It runs in the CI `db` job and must finish in under
5 minutes.

Local run, 2026-11-08 (M2a-2): 72 s in total; commit 19.7 s; confirmation job 23.0 s
(50,000 opening entries, about 300,000 ledger lines, Σ posted = DQ outstanding to the cent).

Two traps found on the way, both fixed:

- `(jsonb_populate_record(...)).*` in a select list calls the function once per output column
  (49 times per EU loan): 65 s of the commit. In `FROM ... cross join lateral` it runs once.
- `LIMIT 1` on a check that normally finds nothing makes the planner bet on an early match and
  pick nested loops. It cost 48 s in the source check at commit, and more than 10 minutes in
  the ledger posting guard when a second 50k batch was confirmed before autovacuum had
  analysed the first one. Checks now use aggregates (`min(...)`), and the per-entry balance
  check runs with `enable_seqscan = off` (key lookups only).

Since M2a-3 the commit runs as a background job, like the confirmation: the request (checks
only) fits the API's 8 s limit, and the job takes ~21 s at 50k loans.

### The account's rule-pack code (M3a-2)

M3a-2 adds `account.rule_pack_code`, set by a trigger when an account leaves `staged`: the confirmation job's one
account update calls it once per account. The boarding commit inserts staged accounts, so the trigger's WHEN is false
there and no function is called. `test_scale_integration.py` now also checks every confirmed account's code. It times
the migration's back-fill on the batch, and the confirmation's account update with and without the trigger (two runs
each, alternated, best of each). Everything is rolled back.

Local run, 2026-11-30 (cloud session VM, 4 vCPU, fresh `supabase db reset`):

| Step | Time |
|---|---|
| 50k boarding end to end (budget 300 s) | 89 s (commit 25.5 s, confirmation job 24.7 s) |
| Every confirmed account carries `claim_type.legal_regime` | 50,000 of 50,000 |
| The confirmation's account update (50k rows), with the code trigger | 5.75 s |
| The same, without it | 6.38 s |
| `private.backfill_account_rule_pack_codes()` on 50,000 accounts (the change log writes one row each) | 5.89 s |

- The trigger's cost is within the run-to-run noise: the run with it was the faster one. The update's time is the
  change log and the row rewrite, not the code.
- The back-fill runs once, in the migration, on every account past `staged` (none in a fresh local database: the
  seed runs after the migrations and its workable accounts get their code at insert).

## Reproduce

```bash
make bench-boarding            # generate + measure
cd worker && uv run python -m collectoo_worker.bench --loans 1000000 --out ../tmp/bench --reuse
```

### The live calculation's marks (M3b-1)

M3b-1 marks a file for its summary when it is confirmed (a statement trigger on `account`, staged → confirmed) and
when its opening is posted (a statement trigger on `ledger_entry`): two marks per file, appended to
`private.engine_summary_dirty`, one `engine` message. A tape's facts and terms mark nothing (the confirmation covers
them). Local run, 2026-11-30 (cloud session VM, 4 vCPU, fresh `supabase db reset`):

| Step | Time |
|---|---|
| 50k boarding end to end (budget 300 s) | 79 s (commit 20.4 s, confirmation job 23.4 s) |
| The same before M3b-1 (M3a-2's run above) | 89 s (commit 25.5 s, confirmation job 24.7 s) |

- Within the run-to-run noise: the marks are two set-based inserts of 50,000 rows in the confirmation job.
- Review round 1 (2026-12-01): an ownership period now marks its file too (staged at boarding: the marking reads the
  50,000 accounts by key and marks none, the confirmation marking them): 50k boarding end to end **80 s** (commit
  22.7 s, confirmation job 23.3 s), the same VM — within the noise, budget 300 s.
