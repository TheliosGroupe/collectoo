# M3c-1 Posting: ledger and database notes

Source: export `m3c1/src` (259a4d4). Paths are relative to it. Short names:
- `CF` = `supabase/migrations/20261207090000_calc_facts.sql`
- `ES` = `supabase/migrations/20261208090000_engine_summary.sql`
- `D` = `docs/design/m3-calculation.md`
- `EDB` = `worker/src/collectoo_worker/engine_db.py`
- `JE` = `worker/src/collectoo_worker/jobs/engine.py`

Nothing was run on a database. Statements about query plans are read from the code and from PostgreSQL 17's cost model (`supabase/config.toml:41`). They are marked HYPOTHESIS where no run proves them.

## 1. What exists and what does not

| Piece | State | Where |
|---|---|---|
| `engine_post_begin`, `engine_post_plan` | absent | grep over supabase, worker, web: none |
| `private.engine_run`, `engine_plan_entry/_line/_reversal/_segment` | absent | designed D §5.4 |
| `private.accrual_segment` | absent | D §5.4; the stop guard on accruals waits for it (ADR-0015:295) |
| `public.engine_close`, job `engine.close` | absent | `Facts.close_dates` exists (`engine/facts.py:276`), only the harness and the bench fill it; the loader never does |
| `engine.recompute`, drift check, « Contrôles » rows | absent | |
| `private.restatement`, `statement_snapshot` | absent | M3c-2, M3c-3 |
| `private.engine_state` | table exists; `dirty_from`, `posted_through`, `fact_stamp`, `last_inputs_hash`, `last_run_id` are never written | CF:685-701. Only `legal_date_missing` is written (`private.refresh_legal_dates`, CF:709) |
| Dirty marking | exists for the SUMMARY only, as a log without a date | ES:216-535 |
| Engine vocabulary: 10 components, 3 entry types, whitelist | exists | CF:22-77 |
| `ledger_post_set` with reversal rows and engine types | exists | CF:1303-1376, CF:2023-2391 (latest definition) |
| `check_allocation_lines()` | exists | CF:2445 |
| `LG010` guard | exists, for charges and capitalisations; accruals only get shape, whitelist, pack, `legal_date_missing`, first late day | CF:1717-1925 |
| Pure plan | exists: `target_entries`, `plan`, `apply` | `engine/plan.py` |
| `engine.dry_run` | stub; the recorder refuses any outcome but `no_engine` | `20261206090000_rule_packs.sql:222-236`, JE `dry_run` |
| Loader reading engine entries back | absent: any engine entry, or the reversal of one, blocks the file `ledger_unsupported` | EDB:622-628 |

## 2. Signatures, guards, locks

### 2.1 Functions (latest definitions)

- `private.ledger_post_set_begin() returns void` (CF:1979). Drops and creates `pg_temp._lps_entry` (key `entry_no`) and `_lps_line` (key `entry_no, line_no`), on commit drop. Not definer, no grant.
- `private.ledger_post_set() returns table (entry_no integer, entry_id uuid, created boolean)` (CF:2023). SECURITY DEFINER, `search_path ''`, **no `enable_*` setting**, no grant to `service_role`: the worker cannot call it, only definer functions can. So M3c-1 needs its own definer function granted to `service_role`.
- `private.ledger_post_set_reversals()` (CF:1303). Fenced (`enable_seqscan = off`). A `reversal` row gives only entry_no, organization, date, key, reason, `reverses_entry_id`. Scope and lines are the reversed entry's.
- `private.ledger_reverse(p_entry_id, p_idempotency_key, p_reason, p_effective_date default null)` (`20261111090000_remittance_funds.sql:787`). One entry.
- `private.ledger_post(uuid, text, date, text, jsonb, jsonb)` (same file, line 569). `adjustment` only; refuses the engine types with LG006 (pgTAP 052:282).
- `private.receivable_low(account, from) returns bigint` (`20261109190000_payment_allocation.sql:345`). Lowest running balance from a date.
- `private.ledger_check_now()` (`20261127090000_set_off_bars.sql:584`). Lists by name every commit-time constraint. A new deferred trigger must be added there.
- Python: `collectoo_worker.ledger` has post, reverse, balances. No binding for `ledger_post_set`. `EntryDraft.validate` / `validate_set` refuse engine types until M3c-1 (`ledger/model.py:251-256`). `tests/test_no_raw_ledger_dml.py` forbids raw DML on ledger tables.

### 2.2 SQLSTATEs

| Code | Meaning | M3c-1 relevance |
|---|---|---|
| LG000 | append-only | none |
| LG001 | unbalanced, mirror 1100/3100, funds, shapes | wrong 3100 mirror lines |
| LG002 | scope: tenant, currency, book, item of the file | wrong item or currency |
| LG003 | reversal refused: unknown, already reversed, a reversal, a `cash_in`, date before the target | stale stored plan |
| LG004 | idempotency key used for another request | same key, other lines |
| LG005 | opening mismatch | none |
| LG006 | bad request: date in the future or before servicing, staged file, missing engine metadata, zero amount | see below |
| LG007 | payment or receivable overdrawn (I4, I6) | reversing an accrual that a live allocation paid |
| LG008 | client's 4670 in debit | none for claim-only entries |
| LG009 | remitted reversal not covered (M2c-7a) | fires per reversal, gap 0 for engine entries |
| LG010 | engine guard | every engine entry |

LG006 for an engine entry needs: engine version, inputs hash, pack version, `source_type = 'engine'` (CF:2111-2119) and an account; table check `ledger_entry_engine_meta` (CF:1672). The date must be on or before Paris today, and on or after the servicing start with an owner on that day (CF:2090, CF:2158-2164).

### 2.3 What LG010 checks (CF:1717-1925)

In order: pack version of the account's pack (not that it is ACTIVE); no capitalisation on consumer files or after an opening; no charge on or after an admissibility or an opening, or inside a judge's delay; no engine entry at all while `legal_date_missing`; whitelist; engine component raised only by the engine; shapes; `late_penalty` accrual dated after due date + 1; capitalisation of interest due only; cost with title and act; the €40's rules.

Gaps that M3c-1 must close:
1. **Stops for accruals.** Explicitly left to M3c-1 with the segments (CF:1689, ADR-0015:295, COMPLIANCE INT-10, INT-11).
2. **A `late_penalty` accrual on an item without a due date passes**: the comparison with a null due date is null (CF:1830; PROGRESS known limits of M3a-3).
3. **It returns the first fault as text**, with an entry id and no file. One bad file aborts the whole set of 2,000 files.
4. The guard runs for engine types and corrections only, not for a set of reversals alone (CF:1949).

### 2.4 Locks and their order

Inside `ledger_post_set` (CF:2196-2254): active bank accounts named by lines `FOR SHARE` in id order (none for engine entries), then the allocation lock `pg_advisory_xact_lock(hashtext('payments:' || org))` (taken for engine types and reversals), then the remit lock when 4679 moves. Each `ledger_entry` insert also takes `FOR KEY SHARE` on the file through its foreign key.

Two orders exist for files and the allocation lock:
- `payments.allocate`: allocation lock first (`jobs/allocation.py:213`), then files `FOR KEY SHARE` (:292), then payments.
- Bank debits: files `FOR KEY SHARE`, payments, refund requests, bank accounts, then the allocation lock (ADR-0013:174).

They do not deadlock today: file commands take the file `FOR UPDATE` (e.g. CF `record_account_event`, `place_account_hold`), and a scan of the function bodies found none that also takes the allocation lock or posts. A new command must not do both. D §9.4 (2) asks files first, then the lock. Keep that order for M3c-1.

Other locks: `engine.summary` holds a session lock `engine-summary:<org>` on its own connection (JE `summarize`). Commands use `lock_timeout = 2s`.

Facts that do NOT lock the file: `set_claim_policy` (mandate), `record_creditor_terms` (organization), rates, packs, party flag, billing identity. The files' key-share lock cannot serialise them with a posting. Only the marks can.

### 2.5 Idempotency

- Unique `(organization_id, idempotency_key)`; key format `^[A-Za-z0-9:._#-]{8,200}$`. `eng:<run>:<account>:<seq>` and `engrev:<run>:<entry>` fit (about 85 characters).
- The request hash covers type, date, file, client, payment, source, reason, `[engine_version, inputs_hash]`, sorted lines, and (when set) the reversed entry and pack version (CF:2320-2341). Changing the inputs hash under one key is LG004.
- Same key and same hash returns the existing entry with `created = false` and posts nothing. Everything written after must filter on `created`, as `post_allocations` does.
- A replayed reversal row is accepted only under the same key (CF:1345-1347).
- The queue handler is ONE transaction (`runtime/queue.py`, `_handle`). A plan stored in the transaction that posts is lost on failure. « A retry posts the stored plan » needs the plan committed BEFORE the posting message.
- Commands use `private.command_replay` / `command_record` with a request hash and the actor (`20261109090000_payments_ledger.sql:155,179`).

## 3. What `ledger_post_set` does, and its cost

Set-based steps: expand reversals; build `_lps_e` (file, ownership, type, payment) and `_lps_l`; about 12 checks; locks; get or create ledger accounts; `_lps_dim` (pooled accounts by key); `_lps_x`; one sha256 per entry; insert entries; key check; insert postings; `set constraints ledger_entry_balanced immediate`.

Per entry, whatever the plan:
- `private.ledger_entry_verify` (row trigger, CF:1387-1669): count and balance, mirror, funds, then by type shape, I4, I6. An accrual or a charge skips the shapes, I4 (no payment) and I6. A reversal and a capitalisation run I6.
- Foreign keys of `ledger_entry`.
- For a reversal: `ledger_entry_remitted_cover` at COMMIT (`20261122090000_remitted_reversals_covered.sql:724`), several keyed reads, gap 0 for an engine entry (:355).

Per statement: `ledger_entry_guard`, `ledger_posting_guard` (with the LG010 pass), `ledger_posting_client_payable`, `receipts_after_entry`, `engine_dirty_after_entries`, `engine_dirty_after_money_out`.

Measured (`docs/benchmarks/payments.md:145-150`): one 10k job, 7,674 allocation entries, 4.8 s in `ledger_post_set`, of which 2.35 s of per-entry checks (0.31 ms an entry). 50k allocations: 50.8 s. After M3a-3: 58.5 s (PROGRESS). No accrual run was ever timed. 50k accruals of two lines should cost less per entry; to be measured, target 2 minutes.

## 4. The observation « 10,500 entries, more than 2 minutes »

**Status: unproven. No trace of it in the repo.** What follows ranks the reads that could cause it.

### 4.1 Two different « empty » states

- **Vacuumed and truncated** (`relpages = 0`, `reltuples = 0`): the planner estimates from the row width and the real size at planning time. Estimates are fair for a single large call. Danger only from a plan CACHED while the table was tiny.
- **« Zero density »** (`relpages > 0`, `reltuples = 0`): pages kept, no live row counted. The planner expects ONE row whatever the table holds, and every index scan costs about the same. The repo knows this state and measured 282.7 s and « > 300 s (cancelled) » on other functions (`docs/benchmarks/payments.md`, « Plan robustness »).

So the first question for whoever saw it: `select relname, relpages, reltuples from pg_class` at that moment, and which entry type was posted.

### 4.2 Candidates, most likely first

**H1. I6 in `ledger_entry_verify`, CF:1649-1653** (HYPOTHESIS, strongest for allocations, reversals, corrections, capitalisations).

    select p.ledger_account_id, bool_or(...), bool_or(...) from public.ledger_posting p
    where p.entry_id = new.id and (select la.book ...) = 'debtor_receivable'
    group by p.ledger_account_id

`ledger_posting` has two indexes: the key `(entry_id, line_no)` and `ledger_posting_balance_idx (ledger_account_id, effective_date)`. The second has no condition here, but it gives the `group by` order. At zero density I compute both paths at the same cost (16.66 against 16.66; 0.8 % apart if one index is a level deeper). PostgreSQL treats costs within 1 % as equal and keeps the path with the useful order. The balance index is then read WHOLE for every entry. `enable_seqscan = off` does not prevent it: it is an index scan.

Cost, at an assumed 150 ns a posting read: 10,500 entries × 4 lines = 441 M reads, about 66 s; × 7 lines (an allocation's average in the benchmark) = 772 M, about 116 s. 2,000 entries × 2 lines = 8 M, about 1 s on an empty ledger, but it grows with the whole table, every servicer's postings included.

This is the failure class the repo already met twice in this very function: the mirror read (`20261203090000_close_out_fixes.sql:211-218`: 36,804 rows for 100 entries) and `engine_summary_dirty_chunk` (`20261209090200`, an ORDER BY choosing the wrong index). `test_calc_facts_reads_integration.py` (docstring of `test_the_allocation_lines_check_reads_per_line`) admits the same state for `check_allocation_lines` and analyses the ledger to avoid it.

An accrual or a charge never runs I6. So H1 does not explain a slow set of accruals. It does hit every REVERSAL of an accrual (rate correction, recompute).

**H2. `_lps_e`, the servicing-start subquery, CF:2051-2053** (HYPOTHESIS, every type with a file). `o.account_id in (select x.account_id from pg_temp._lps_entry x ...)`: `_lps_entry` has no index on `account_id` and is not analysed. If `claim_ownership_period` counts one row, a nested loop semi-join scanning `_lps_entry` once per ownership period looks cheapest. With 10,500 periods: 55 M comparisons, a few seconds. With 50,000 periods and 10,500 entries: 470 M, about 28 s. With 50,000 periods and 2,000 entries: 98 M, about 6 s per chunk.

**H3. Plans cached in the session by a small first statement** (HYPOTHESIS; the mechanism is proven elsewhere: `20261209090000`, 1.3 s against 31.2 s).
- `private.ledger_posting_guard`, CF:1935-1953: `new_rows left join ledger_entry left join ledger_account`, no setting. A nested loop with a scan, cached after a one-entry post on a tiny ledger, is entries × postings on the next large set. Any vacuum or analyze of the table drops the cached plan, so the trap is « vacuum, then a small post, then the large one ».
- `private.ledger_entry_guard`, `20261127090000_set_off_bars.sql:499-517`: `exists (... public.account a where a.id = … and a.portfolio_id = … and a.organization_id = …)`. Three conditions in one probe: at zero density another index of `account` can win and read the portfolio's files per entry. The repo saw exactly that on a composite key check (ADR-0015, « The file by its primary key »).
- Same guard, reversals: `new_rows left join ledger_entry t on t.id = n.reverses_entry_id`.

**Checked and judged safe when planned fresh:** the « key already used » check (CF:2362) and the final `return query` join `ledger_entry`; with thousands of rows on the other side a hash join stays cheaper at zero density. The receivable account, pooled account and LG010 reads are each by one key.

### 4.3 How to prove it (for an agent allowed a database)

In one rolled-back transaction as superuser, with autovacuum off on the tables (`stats_helpers.frozen_statistics`): set `reltuples = 0, relpages = greatest(1, real pages)` on `ledger_posting`, `ledger_entry`, `ledger_account`, `claim_ownership_period`, `account`; post 200 then 400 entries of each kind (accrual, reversal, allocation) under `explain_helpers.counted`; compare rows read per entry. Per-entry reads that double with the set are the culprit. Small sizes suffice.

### 4.4 The repo's rules that avoid it (ARCHITECTURE §4, line 135)

1. A per-row lookup starts from its row, through `cross join lateral (... offset 0)` holding the KEY ONLY.
2. Filter, group or sort OUTSIDE that lateral. H1 breaks this one.
3. Where one pass over a set is right, forbid nested loops (`enable_nestloop = off`) so the join is a hash join.
4. A step that runs once for a set is `MATERIALIZED`.
5. `ANALYZE` a temporary table joined later. Autovacuum never does.
6. Tests bound the rows read from executed plans, not the time.
7. Post at most 2,000 entries per `ledger_post_set` call (`post_run_settlements`, `remitted_cover_post`).

## 5. Dirty marking: what is there, what posting needs

`private.engine_summary_dirty(stamp, account_id, organization_id, marked_at)` is a log: one row per mark, a sequence stamp, never an update. The job deletes exactly the marks it read (ES:216-240, ES:603-664).

Marked today: confirmation, `account_event`, `contract_terms`, `account_hold` (insert and update), `ledger_entry`, `creditor_terms`, `claim_policy`, the party's public-body flag, billing identity, ownership periods, `rate_value`, pack version, validation and activation (ES:491-535); payments, match candidates, direct payments, settlements, schedule lines (`20261211090000_professional_loan.sql:439-455`); money out (`20261211090400`).

Later fixes to keep: nested loops off on old × new row joins (`20261209090000`); chunk read keyed and sort-free (`20261209090200`); pending-files probe on an expression index (`20261211090700`).

Not usable as they are for posting:
- no date (`dirty_from`), needed for the recompute order and the restatement scope;
- the nightly marks EVERY open file (ES:548), so a mark does not mean a fact changed;
- `summarize` deletes the marks.

Two traps for M3c-1:
- **Reversals of engine entries mark their file.** The trigger ignores `source_type = 'engine'` only (ES:325-338). A reversal row gets `source_type = 'ledger_entry'` (CF:1357) and may not say `engine` (CF:2116). A posting trigger copied from this one would re-queue every corrected file. It ends (the next plan is empty) but doubles the work of a rate correction.
- **New accruals mark nothing**, yet the summary shows « comptabilisé » (`ledger_*_minor`) and « couru, non comptabilisé » (`pending_minor`). After a close the page stays wrong until the next nightly. `engine_post_plan` must call `private.engine_summary_mark` for its files.

Recommended shape: a second log `private.engine_dirty(stamp, account_id, organization_id, from_date, cause)`. The stored plan keeps the marks it computed from. Under the lock, a file with any other live mark is skipped and queued again. Do not compare « max stamp »: a lower stamp can commit later.

## 6. Queue and cron traps

- `summarize` deletes every unread message of its servicer in `pgmq.q_engine`, WHATEVER ITS TYPE (JE:302-303). A waiting `close`, `recompute` or `post` message would be lost.
- `_send` skips when any unread message of the servicer waits, whatever its type (JE:243-244). A waiting `close` would suppress a `summary`.
- The handler refuses any type but `summary` (JE, `make_handler`).
- One message = one transaction, visibility timeout 300 s, 5 attempts, then the dead-letter queue. No `on_dead` for `engine`: a failed close would be silent.
- pg_cron today (UTC): 01:47 payment checks, 02:13 summary, 02:23 receipts sweep, hourly :07, :37, :41.

## 7. Facts M3c-1 must add to the read side

1. `EDB._ledger` must map engine entries and their reversals: out of `deltas`, into the « posted » entries for `plan()`, still counted in `ledger` sums (they already are, EDB:617-619). The `plan` key must come back from the row: charge = `source_id` (rule id) + item; capitalisation = item; accrual = date.
2. `close_dates` from `engine_close`.
3. **Ownership boundaries:** `_owners` drops a period whose owner is not professional (EDB:438-439), and `_posting_dates` reads `facts.owners` (`replay.py:4194`). So D §9.1's « ownership-period boundaries » are incomplete. The 3100 line depends on the owner of the day (CF:2054), so a missing boundary books one owner's days to another.
4. **Closure date** (D §9.1): no fact carries it. Files closed: no command in this export sets a `closed_%` status (greps of `update public.account` find confirmation only).

## 8. Migrations M3c-1 needs (forward-only, versions after 20261213090200)

Redefinitions copy the WHOLE latest body, name file and line, restate settings and grants.

**A. Runtime tables** (`private`, RLS on, all revoked, `select` to `service_role`)
- `engine_run`, `engine_plan_entry`, `engine_plan_line`, `engine_plan_reversal`, `engine_plan_segment`. Plan rows immutable once the run is computed. Each plan file keeps its dirty marks and inputs hash. Chunk number per file.
- `accrual_segment`, append-only ALWAYS, index on `entry_id`. It must also hold schedule interest (`PointLine`: a due date and a seq, no rate, no base): a `kind` column with nullable rate fields and a check.
- `engine_dirty` log + sequence + index `(organization_id, account_id, stamp)`.

**B. `public.engine_close`** (organization, month, `statements_complete_on`, run, `posted_at`): append-only, change log, staff read only, no write grant. The table is in an exposed schema, so RLS and pgTAP isolation are mandatory.

**C. Ledger redefinitions**
1. `private.ledger_entry_verify` (from CF:1387): I6's per-account read driven from `(select … from ledger_posting where entry_id = new.id offset 0)`, grouped outside. Do it first: it also protects M2b and M2c.
2. `private.ledger_post_set` (from CF:2023): the servicing start by a keyed lateral per distinct file; keep signature, grants, hashes.
3. `private.ledger_posting_guard` (from CF:1929) and `private.ledger_entry_guard` (from `20261127090000:496`): structural lookups by key only, or `enable_nestloop = off`.
4. `private.ledger_engine_faults` (from CF:1717): refuse a `late_penalty` accrual without a due date.
5. **Accrual stops:** segments get their entry id only after `ledger_post_set` returns, so this cannot sit in the posting guard. Proposed: an ALWAYS statement guard on `accrual_segment` (no day inside a stop, LG010), plus an ALWAYS deferred constraint on `ledger_entry` for `accrual`: its segments exist and sum to its 1100 lines per (item, component). Add it to `private.ledger_check_now`.

**D. Posting functions** (definer, `search_path ''`, `enable_seqscan = off`, execute to `service_role` only)
- `private.engine_post_begin()`; `private.engine_post_plan(p_run_id uuid, p_chunk integer) returns jsonb`.
- Steps: files `FOR KEY SHARE` in id order; allocation lock; skip files with other marks; set-based re-checks giving a REASON PER FILE (staged, closed, before servicing, pack not active, `legal_date_missing`, open dispute for a €40, LG007 risk); one `ledger_post_set`; then, for `created` rows only, segments, `engine_state`, summary marks.
- One fault left in a set aborts it. The job needs a fallback: retry the chunk split in halves in savepoints, down to the file, and record the refusal. Bank debits retry line by line (ADR-0013:202).
- Reversal order inside the set does not matter to the checks (they run after all inserts); keep D §9.4 (d) for readability.

**E. Close:** `private.statements_complete(p_org, p_month)` (no such function exists; `bank_statement.to_date`, `status = 'imported'`, index `bank_statement_continuity_idx`), `private.queue_engine_close()` with a daily cron, fifth business day by `private.is_business_day` (raises outside 2026-01-01…2031-12-31).

**F. Dirty triggers** of D §5.5 writing `engine_dirty`, each with its date. All ALWAYS, statement-level.

**G. Checks:** a new `private.run_engine_checks(p_check_run_id, p_organization_id, p_today)` called from `private.run_payment_checks` (latest: `20261204090000_close_out_carried.sql:1386`), as `run_advance_checks` is. `payment_check_result.code` is free text. Labels go in the web code.

**H. Dry run:** `private.record_rule_pack_dry_run` accepting `completed`. Without it no pack can be activated, and D §9.4 (b) lets only an active pack post.

**I. Title void** (ADR-0015 « Left open »): promised for M3c-1 « before the first cost posting ». See O8.

## 9. Tests this area needs

- pgTAP (next free number 057): RLS and grants of each new table; ALWAYS on every new trigger; `engine_post_plan` twice = no new row; key reuse with other lines = LG004; accrual inside a stop refused; accrual without segments refused at commit; reversal of an accrual under a live allocation = LG007 for that file and the others posted.
- Integration: a summary run keeps a waiting `close` message; a corrected file is not queued twice; marks committed between compute and post skip the file; A→B→A.
- Reads tests at zero density for accrual, reversal, capitalisation and allocation sets, at two sizes, ledger NOT analysed first.
- Scale: 50k close; 50k reversals + re-posts; on the CI `scale` job.

## 10. Conflicts: design against code or ADR

- **C1 Dirty marks.** D §5.5 (:434) sets `dirty_from = least(…)` and bumps `fact_stamp` on `engine_state`. The newer code uses an insert-only log so that no marking waits for another transaction (ES:17-19, ES:216-219). `engine_state` also has a foreign key to `account` (CF:686), the lock ES:159-161 removed from the summary for that reason. Follow the log.
- **C2 Engine source.** D §5.5 (:446): engine entries carry `source_type = 'engine'`, so the triggers ignore them. Their reversals do not (CF:1357, CF:2116).
- **C3 Summary after posting.** ES:323-324 says engine entries mark nothing; the summary shows the booked and the unbooked parts (ES:180-186), so it goes stale.
- **C4 Lock order.** D §9.4 (2) says « as ADR-0013: files, then the lock ». ADR-0013:174 agrees; ADR-0013:119 and `jobs/allocation.py:213,292` take the lock first.
- **C5 Error code.** D §5.3 says `LG009`; built as `LG010` (ADR-0015, « `LG010`, not the design's `LG009` »).
- **C6 Active pack.** D §9.4 (b) posts for an active pack only. LG010 checks the pack code only (CF:1747-1752). No pack can be activated while the recorder refuses `completed` (`20261206090000:233`). `docs/design/m3a-4-plan.md:19` puts `engine.dry_run` in M3c-1; D §17 row M3c-1 (:1286) does not list it.
- **C7 Queue.** D §10.1 debounces one message per servicer on `engine`. The built job deletes and debounces across types (JE:243-244, JE:302-303).
- **C8 When accruals post.** ARCHITECTURE:232 says « at segment ends and on demand (statement, payment, letter) ». D §9.1: documents never add a date. The design wins (D §17 plans the ARCHITECTURE change).
- **C9 Charge source.** D §5.3: a charge's `source_id` is the rule id. LG010 wants the act's document id for a cost (CF:1850-1864). Harmless while no cost posts.
- **C10 Segments.** D §5.4 gives `accrual_segment` a base and a rate. The replay also accrues schedule interest without either (`replay.py`, `PointLine`).
- **C11 Ownership boundaries.** D §9.1 wants them all; the loader drops non-professional owners (EDB:438-439).
- **C12 Allocations in the plan.** `plan()` restates allocations too (`engine/plan.py`, `in_scope`). D §17 gives restatements to M3c-2 and « accrual corrections » to M3c-1.

## 11. Open questions, with a default

- **O1 Restated allocations in M3c-1.** Until M3c-2 the ledger's split of a payment can differ from the replay's. Default: post engine entries only; keep allocations as they are; when an accrual to reverse was paid by a live allocation (LG007), post nothing for that file and mark it `review_pending` with a reason.
- **O2 Which pack version an accrual names** when its lines cross two versions: one column per entry. Default: the version in force on the last day covered (p − 1); each segment keeps its own.
- **O3 Pack state needed to post.** Default: active for the servicer, fail closed. Tests insert the activation as the table owner. Consequence: nothing posts in production before the founder validates a pack.
- **O4 Accrual already posted, then a stop or `legal_date_missing` appears.** Reversals pass; re-postings are refused while the date is missing. Default: post nothing for the file until ops record the date, then correct.
- **O5 €40 re-posting while a dispute is open** is refused by LG010 (CF:1879, CF:1905). Default: keep the live charge, no reversal, until the hold is lifted.
- **O6 Meaning of « statements complete ».** Default: every `client_funds` account active, opened on or before the month's last day, has an imported statement whose `to_date` reaches it; a known gap (`statement_gap`) counts as incomplete; the fifth business day closes anyway and records it.
- **O7 Who reads `engine_close`.** The design is silent. Default: the servicer's staff only.
- **O8 Void of an enforceable title.** ADR-0015 promises it for M3c-1, before the first cost. D §5.3 posts no cost in M3. Default: `engine_post_plan` refuses the cost family; build the void with the first slice that posts a cost.
- **O9 Reading per posting date** (booking or earlier dates, PROGRESS « Next »): `value_dates.choose` compares on one date only. Default: choose at each posting date and restate the accrual when it changes; the engine reader must confirm the cost.
- **O10 Same-day netting** (precondition in PROGRESS « Next »). Default: fixed in the engine before any posting; the database side has no guard for it.
- **O11 Same queue or a new one.** Default: keep `engine`, filter by type in the two places of §6, add `on_dead`.
- **O12 The observation of §4.** Default: fix H1 and H2 at the start of the slice with a reads test at zero density, whatever the cause turns out to be; both are cheap.
