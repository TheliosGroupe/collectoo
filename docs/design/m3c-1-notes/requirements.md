# M3c-1 « Posting » (ROADMAP M3-13): requirements read from the docs and the code

Export read: `/tmp/claude-0/s/364092968982/scratchpad/m3c1/src` (commit 259a4d4). Paths below are relative to it.
Short names: **DES** = `docs/design/m3-calculation.md`; **ADR** = `docs/adr/0015-calculation-engine-and-accrual-posting.md`;
**PRO** = `docs/PROGRESS.md`; **COM** = `docs/COMPLIANCE.md`; **CAL** = `docs/CALCULATION_RULES.md`;
**FACTS** = `supabase/migrations/20261207090000_calc_facts.sql`; **SUM** = `supabase/migrations/20261208090000_engine_summary.sql`;
**W** = `worker/src/collectoo_worker`.

What was read, and how:
- Read in full: every line of `mentions.txt` in its context; DES §0–§2, §3.3–§5.5, §7.7–§11, §13–§20; ADR lines 194–1300,
  1430–1590, 2558–2707 and « Left open » (5291–5475); PRO « Next », « Decisions », « Open questions » and the M3 entries.
- **Searched, not read line by line:** the review-round blocks of ADR 1300–1430, 1589–2557, 2709–5290 (the M3b-1
  follow-up's late rounds, M3b-2, M3b-3, M3b-4). Searched for: posting, accrual, ledger, restate, dirty, loader, engine
  entry, M3c, refund, nightly, LG0xx; the first lines of every bullet of 3545–4138 and 4861–5290 were read. No M3c-1
  promise was found there beyond those listed. COM was read at its M3 rows only.
- Four pure-Python probes on golden files (no database). Results are marked « probe ».

---

## A. Must be in M3c-1

### A1. Scope of the slice
| # | Requirement | Source |
|---|---|---|
| R01 | Content: posting dates; `engine_post_begin` / `engine_post_plan`; stored plans and keys; `engine.close` gated on statements; dirty triggers; `engine.recompute` (**accrual corrections only**); drift check and « Contrôles » rows. | DES:1286 |
| R02 | ROADMAP M3-13: accruals posted idempotently; recompute-at-date compares engine and ledger. AC: recompute of every seeded account = ledger balance. | docs/ROADMAP.md:151; DES:69 |
| R03 | Interest is posted at reproducible dates only. **Documents never post** and never add a date. | DES:38-44, 123, 902 |
| R04 | The posting reads facts set-based through the thin repository (`engine_db`), the replay stays pure. | DES:786-799; docs/design/m3a-4-plan.md:19 |

### A2. Posting dates and close
| # | Requirement | Source |
|---|---|---|
| R05 | P(file) = dates of every allocation, direct payment and netting (live or reversed); each charge; each capitalisation; each `engine_close` date; ownership boundaries and servicing end; servicing start; closure date. | DES:891-900 |
| R06 | An `accrual` dated p covers days < p. The page reads it « intérêts comptabilisés jusqu'au JJ/MM inclus » (p − 1). Nothing after today (Paris), nothing before the servicing start. | DES:904 |
| R07 | Close of month M is dated the 1st of M+1. It runs once **every active `client_funds` account** of the servicer has statements through the last day of M, and at the latest on the 5th business day of M+1. | DES:908; founder D9 DES:1486 |
| R08 | Job `engine.close`: pg_cron in UTC, the Paris date derived inside the job. It writes `engine_close` (organisation, month, statements_complete_on, posted_run_id, posted_at) and posts per file only what differs. The watermark is a fact the replay reads (`Facts.close_dates`). | DES:415-416, 909; W/engine/facts.py:276 (field exists); W/engine_db.py:361-382 (loader never fills it) |
| R09 | A payment imported after the close and dated in M restates the close entry automatically (accruals only). | DES:910 |

### A3. Plan and corrections
| # | Requirement | Source |
|---|---|---|
| R10 | Compare target and live entry per (item, component) and p. Only differing entries are reversed and re-posted, each at its own date. Unchanged later entries stay. Zero deltas post nothing. | DES:912-918; plan built pure: W/engine/plan.py:163-181 |
| R11 | Identical inputs → empty plan. A changed hash with equal lines → empty plan (lines compared, never hashes). | DES:920; ADR:389-394; ADR:1443-1444 |
| R12 | Corrections are ordinary reversals, at the entry's original date. | DES:394, 128 |
| R13 | A posting inside a segment posts round(exact to p) − already posted, so totals never depend on posting dates. | DES:838; ADR:333-336 |
| R14 | A held charge (dispute on the €40) is not posted; when the hold ends it is posted at its original date. | DES:846 |
| R15 | Provisional (rate missing): lines stop at the last known day. When the rate arrives the recompute corrects automatically if cash totals are unchanged. | DES:469-471, 867, 1221 |
| R16 | Blocked item/component: nothing posted for it alone. Hors calcul: every stream stops at its date. A file blocked as a whole plans nothing. | DES:868-869; W/engine/plan.py:18, 164-165 |

### A4. Write path, lock, chunks, keys
| # | Requirement | Source |
|---|---|---|
| R17 | Compute outside the lock (`engine.recompute`, `engine.close`). Store the plan in `private.engine_plan_*`; record each file's stamp. | DES:924, 407 |
| R18 | Post under the lock. Order: files `FOR KEY SHARE`, then the servicer's allocation lock. `engine_post_begin()` drops and recreates `_eng_*` temp tables, then `engine_post_plan(run_id, chunk)`. | DES:925 |
| R19 | (a) Re-check each file's stamp under the lock; a changed file is skipped and re-queued. | DES:926 |
| R20 | (b) Re-check set-based: account confirmed and open; servicing started; pack version **active** and of the account's pack; whitelist; cost title; no consumer capitalisation; no future date; engine metadata. | DES:927 |
| R21 | (d) One `ledger_post_set` call per chunk: every reversal and engine entry of a file in the same set. Order: allocation reversals latest first, engine reversals, new engine entries by date, new allocations by date. | DES:929 |
| R22 | (e) Write `accrual_segment` and `engine_state` (posted_through, status, last run) in the same transaction. | DES:930, 401-404, 409-411 |
| R23 | Chunks of 2,000 files per transaction, measured. Interactive commands get the lock between chunks; ops commands keep `lock_timeout = 2 s`. | DES:931, 136, 1257 |
| R24 | Keys `eng:<run_id>:<account_id>:<seq>` and `engrev:<run_id>:<reversed_entry_id>`; canonical request hashes. A retry posts its stored plan and posts nothing twice. A recompute after facts changed gets a new run id, so A→B→A never replays a reversed entry. | DES:933-937, 1336 |
| R25 | Engine entries go only through `private.engine_post_plan` → `ledger_post_set`; `ledger_post` refuses them. Each carries `engine_version`, `inputs_hash`, `rule_pack_version_id`, `source_type = 'engine'`. | DES:386; ADR:280-283, 297; FACTS:1672-1675 |
| R26 | `private.engine_run` (kind, through, counts, timings) exists for close and recompute runs. | DES:405-406 |

### A5. `accrual_segment` and the stop guard on accruals (promised three times)
| # | Requirement | Source |
|---|---|---|
| R27 | Explain rows: entry, item, component, seg_from/to, posted_from/to, base, rate row or terms ref, rate_micro, day_count, basis, days, line, cum posted, rule, ref. M3c-3's décompte must trace to them, so **schedule-interest points need a row too** (`PointLine` has no segment). | DES:409-411, 1288; W/engine/replay.py:105-135 |
| R28 | Database guard (`LG010`): no accrual whose segment lies inside a stop: from an admissibility (L722-14), from an opening (L622-28), inside a judge's delay (1343-5 al. 4). It reads the segments, not the entry date. | DES:208; ADR:295-296, 5396; docs/design/m3a-3-plan.md:17-20; FACTS:1688-1689; COM:103-104; PRO:207, 880 |
| R29 | The guard must let through what the engine keeps by design: a long loan's contract rate and its schedule interest after an opening in sauvegarde/redressement (`kept`), legal interest at the base rate and schedule interest during a judge's delay. | ADR:351-357, 698-702, 725-727; COM:103, 105 |
| R30 | A late-penalty accrual on an item **with no due date** is not refused by the database today. The engine must never post one; add the refusal. | PRO:209; FACTS:1825-1830 (a null due date gives no fault) |

### A6. Dirty marking for posting (§5.5)
| # | Requirement | Source |
|---|---|---|
| R31 | Every fact change marks the file for **recomputation of postings**, from a date: event or void → event date; contract terms → servicing start; CGV → each affected invoice's first late day; claim policy → its effective_from, or the servicing start for a waiver from origin; rate → valid_from, only packs that read the index and files posted through that date; pack activation → its effective_from; non-engine 1100 entry dated before `posted_through` → that date. | DES:434-444; ADR:218-219, 276-278, 5396, 5401; PRO:208; `20261206090000_rule_packs.sql`:389-390; FACTS:688 |
| R32 | Also mark on inputs added since the design: schedule imports, payments and candidates pending, direct payments and settlements, money leaving a payment, holds, `public_body`, billing identity, ownership periods. They already mark the summary. | ADR:480-487, 2667-2675 |
| R33 | A mark never waits for another transaction, wakes one message per transaction and servicer, and is never lost to a message read earlier. | ADR:488-493, 778-781 |
| R34 | Every new read and trigger is keyed whatever the statistics (`enable_nestloop = off` for old/new transition joins; pgTAP `053a` catalogue guard). | ADR:942-955; DES:1246 |

### A7. Loader, summary, Python model
| # | Requirement | Source |
|---|---|---|
| R35 | The loader maps engine entries and their reversals: they become the « posted » side of the plan, never deltas. Until then they block the file (`ledger_unsupported`). | ADR:5441-5442; W/engine_db.py:101-102, 621-629 |
| R36 | Database-path tests promised to this slice: an engine entry read back; the summary's « autres sommes » with an unclassified amount. | ADR:5467-5470; PRO:165 |
| R37 | `ledger/model.py`: `validate` / `validate_set` accept and check the three engine types. | W/ledger/model.py:253-256; docs/design/m3a-3-plan.md:223-224 |
| R38 | After posting, the file's summary must be refreshed: `ledger_*` and `pending_minor` change, and the trigger skips engine entries. | SUM:179-184, 323-334; W/jobs/engine.py:221 |

### A8. Preconditions
| # | Requirement | Source |
|---|---|---|
| R39 | **Same-day netting.** A netting dated on the day a payment is counted at its value date, applied after it, is not reserved (`_future_low` reads later dates only). Unreachable while allocations take principal only; reachable once accruals are posted. Reserve it, or prove the ledger never lets it happen, **before** posting. | PRO:741; ADR:1239-1242; docs/design/m3b-1-followup-plan.md:497-500; W/engine/replay.py:2988-2990 |
| R40 | **Reading of a payment valued before its booking.** Choose the reading (booking or earlier dates) at each posting date, and restate what an earlier posting read the other way. | PRO:740; ADR:1259-1262; docs/design/m3b-1-followup-plan.md:555-557 |
| R41 | **A real `engine.dry_run`** and a recorder that accepts `completed` (files, files changed, Σ Δ per family, restatements for review, blocked files). Without it no version can be activated, so nothing can be posted. | docs/design/m3a-4-plan.md:19-20; ADR:220-225; DES:755; W/jobs/engine.py:22-32, 68-80; `20261206090000_rule_packs.sql`:233-236 |
| R42 | Void (with a reason) or supersede of an enforceable title, « with M3c-1, before the first cost posting ». Nothing posts a cost (see O11). | ADR:5398-5400; PRO:206 |
| R43 | Inputs hash covers the working days the L313-3 step reads. Default « with M3c-1, when the calendar becomes a table ». Half done: the notice's days are in the hash since M3b-3; the L313-3 step still is not (no pack uses it). | ADR:5373-5375; W/engine/hashing.py:68-72; W/engine/replay.py:2212-2214 |

### A9. Checks and page
| # | Requirement | Source |
|---|---|---|
| R44 | I-E1: at every p, Σ live engine debits per (item, component) = target_cum(p), to the cent. I-E3: unchanged inputs → empty plan. I4/I6 hold for every engine type and its reversals. | DES:941-944 |
| R45 | Nightly rows added to `run_payment_checks`, one statement each: `engine_ledger_drift` (violation), `hors_calcul` by reason, `provisional`, `blocked`, `missing_rate`, `dirty_backlog`. With their French labels on « Contrôles » and screenshots (mobile + desktop). | DES:945, 1114, 1286; CLAUDE.md « UI changes » |

### A10. Acceptance criteria and tests
| # | Criterion | Source |
|---|---|---|
| AC1 | Every seeded account: I-E1 at every posting date. | DES:1286, 69 |
| AC2 | Close idempotent (run twice → one entry set). | DES:1286, 1220 |
| AC3 | Re-run with no change → empty plan. | DES:1286 |
| AC4 | A→B→A posts correctly. | DES:1286, 1195 |
| AC5 | 50k close ≤ 2 min. | DES:1286, 1239 |
| AC6 | A planted drift is found. | DES:1286 |
| AC7 | Missing semester → provisional, then loaded → corrected automatically (accrual part). | DES:1221 |
| AC8 | Property machine: events recorded and voided, terms versions, rate supersede, pack activation, monthly close, A→B→A; after each step I-E1…I-E3, I2–I11, client money closed, nothing on cost components, engine metadata. | DES:1184-1202 |
| AC9 | CI `scale`: 50k close, and a 50k rate fan-out (two years back ≤ 15 min in chunks of 2,000, the accrual part). Every lookup keyed, reads counted. | DES:1241, 1245-1246 |
| AC10 | M2b and M2c suites green with accruals in the ledger (interest first, I6, commission). | DES:1261, 944 |
| AC11 | DoD: Hypothesis on ledger changes; RLS + pgTAP isolation on `public.engine_close`; `private` tables not exposed; append-only where immutable. | CLAUDE.md « Definition of done »; DES:252, 427-431 |

Build constraints: timed paths change, so CI `scale` is dispatched on the branch (CLAUDE.md « Commands »). New migrations sort after
`20261213090200`. Tests must not depend on today: rates are loaded to 2026-H2 only, B2B files read « provisoire » from 2027-01-02
(PRO:160). `test_vat_pack_review_tripwire` keeps CI red until the founder's « ok » (PRO:891). Target ≤ ~2,000–2,500 non-test lines (DES:1274).

Docs due with the slice: ADR-0015 block; ARCHITECTURE:232 and CAL:467 corrected (C8, C7); CAL:85 « It posts nothing »; DOMAIN
:126, :144, :147; COM:103-105 (accrual guard, its pgTAP); ROADMAP:151; `docs/benchmarks/engine.md`; PRO.

---

## B. Belongs to a later slice

**M3c-2** (allocation from the pack, restatements):
- replay inside `payments.allocate` (crystallise, then allocate per date), `alloc-2`, stored policy: DES:1287, 874-885; ADR:5383, 5387.
- `private.restatement`, review page « Recalcul à valider », approve / annul: DES:412-414, 951-970, 1112.
- Inline restatement of a late payment in the allocation job: DES:974. `restate_all`: DES:985.
- Re-posted allocations: `allocation_plan.replaces_entry_id` / `restatement_id`, notifications, receipts queue: DES:930, 982-984.
- Remitted-line cover, `private.entry_remitted`, `private.remitted_cover_gap`: DES:975-980; docs/design/m2c-7-plan.md:199, 240, 489-492; `20261122090000_remitted_reversals_covered.sql`:289, 409. Go-live gate: ROADMAP:129, PRO:731.
- `quittance-fr-3` « reste dû »: DES:1056-1062. Incremental slots (large-file speed): ADR:5381-5383, PRO:872.
- Checks `restatement_review_ageing`: DES:945.

**M3c-3** (décompte): builder, `statement_snapshot`, `statement_staleness`, I-E2 on a document, `stale_statement`, client « Décomptes », links on the file page: DES:1288, 942, 945, 996-1036.

**Other, not M3c-1:** any cost posting (nothing posts one in M3, DES:79, 371-372); limitation dates display (M3-06 alerts, ADR:5316); a pack change over one file's period (blocked, ADR:5387); loan terms form (PRO:742).

---

## C. Already done by an earlier slice (do not rebuild)

| Done | Where |
|---|---|
| Components, entry types, `component_regime`, `LG010`, metadata check, `ledger_post` refusal | M3a-3; ADR:280-297 |
| `ledger_post_set` takes reversal rows and engine entries, and takes the allocation lock for them | M3a-3; ADR:298-303 |
| Shared `private.check_allocation_lines()` | M3a-3; ADR:304-307 |
| I6 for capitalisations; capitalised interest only from interest due | M3a-3 review 1; ADR:636-649 |
| No engine entry on a file `legal_date_missing` | ADR:671-673 |
| `engine_state` table (one reason written; `dirty_from`, `posted_through`, `fact_stamp` columns unused) | FACTS:685-702 |
| Pure replay, posting dates, `target_entries`, `plan`, `apply` | M3a-4; W/engine/plan.py; W/engine/replay.py:4185-4197 |
| §14.2 properties 1–19, 23, 24 (posting-date independence, empty plan, record-then-void) | ROADMAP:141 |
| Loader, `engine` queue, summary job, summary dirty log, nightly | M3b-1; ADR:470-518 |
| Marks for payments, schedules, money out | M3b-3; ADR:2667-2675 |
| Netting, direct-payment and reversal database-path tests (part of ADR:5467) | M3b-1 follow-up; ADR:1032-1035 |
| Notice calendar days in the inputs hash | M3b-3; W/engine/hashing.py:68-72 |
| Never an entry without lines (a 0,00 € charge) | M3b-4; W/engine/plan.py:108-110 |
| `rate_next_semester_missing` alert | M3a-1; ADR:73-77 |

---

## D. Later decisions that override the design, and conflicts

| # | Design or doc says | Newer code or ADR says | Consequence |
|---|---|---|---|
| C1 | `LG009` engine guard (DES:242, 376) | `LG010`; `LG009` is M2c-7a's (ADR:284) | Use LG010. |
| C2 | Triggers update `engine_state`: `dirty_from = least(…)`, bump `fact_stamp`, « one UPDATE per fan-out » (DES:434, 446, 404) | A row per file made markings wait for any open transaction, so M3b-1 uses an insert-only log with sequence stamps (ADR:488-493; SUM:219-236) | Marks for posting go in a log too, with a from-date. The stamp re-check reads the log, not `fact_stamp`. |
| C3 | « Engine entries carry `source_type = 'engine'`, so the triggers ignore them » (DES:446) | True of accruals, false of their **reversals**: `ledger_post_set` refuses `engine` on any other type (FACTS:2116) and gives reversal rows `ledger_entry` (FACTS:1357), so the trigger marks the file (SUM:331-334) | Each correction would mark its own file dirty. The trigger must also skip the reversal of an engine entry. |
| C4 | P(file) holds the date of every allocation, and the closure date (DES:894, 900) | `_posting_dates` reads the replay's own cash results (W/engine/replay.py:4188-4197). A payment dated once the file is hors calcul is skipped (3044-3048), so its date is missing (probe: `payments-hors-calcul`, 05-12 and 05-20 absent). No closure date is recorded on `account` | See O5. |
| C5 | The ledger's allocation date stays the booking date (DES:1325; ADR:965) | `plan` puts the date in an entry's identity (W/engine/plan.py:50-52, 119). When the earlier-date reading is used it **reverses the allocation and re-posts it at the value date**, with an empty `review` (probe: `flat-indemnity-per-invoice`, 06-15 → 06-05) | `plan` cannot be fed as it is. Match allocations by payment, at the ledger's date. |
| C6 | M3c-1 corrects accruals only (DES:1286); allocations are M3c-2 (DES:1287) | `plan` restates any allocation whose lines change and calls it automatic when the total is unchanged (W/engine/plan.py:163-181). The M2b job allocates on what the ledger shows, so a file with interest running and a payment between two closes differs (probe: example 3, 5 000,00 € on principal in the ledger; target 191,22 / 40,00 / 4 768,78) | **Main gap between the two slices.** See O1. |
| C7 | M3-15 / M3c-2 re-allocates earlier payments (DES:72, 1287) | « M3-13 re-allocates earlier payments » (CAL:467) | Correct CAL. |
| C8 | Never on documents (DES:902) | « accruals are posted at segment ends and on demand (statement, payment, letter) » (docs/ARCHITECTURE.md:232). DES:1291 says ADR-0015 amends it; the text was not changed | Correct ARCHITECTURE. |
| C9 | Activation needs a dry run (DES:755) | Activation also needs the founder's validation, per servicer (ADR:211-218; PRO:886) | No pack is validated, so production posts nothing. |
| C10 | AC « every seeded account » (DES:1286) | `supabase/seed.sql` has no payment, claim policy, CGV or activation (grep: only mandate JSON matches) | The AC is empty on the seed as it is. See O2. |
| C11 | M3c-1's row lists no dry run (DES:1286) | The dry run is M3c-1's (docs/design/m3a-4-plan.md:19) | Include it (R41). |
| C12 | Post with the active version (DES:927) | `load_packs` reads every committed version, and `select_version` takes the latest revision, active or not (W/engine_db.py:257-268; W/engine/rules.py:745-751) | Posting must be given the servicer's **active** versions only; the dry run the candidate. |
| C13 | `engine.recompute` and `engine.close` on queue `engine` (DES:909, 951) | The summary job **deletes every other unread message of the servicer, whatever its type**, `_send` is silent if any waits, and an unknown type raises (W/jobs/engine.py:239-246, 301-305, 353-354) | Filter by `type`, or use another queue. Else a close message is lost. |
| C14 | One reading of the file (DES:912-919) | The reading may change with the calculation date (ADR:1259-1262). Probe on `earlier-dates-claim-more-before-the-calculation-date`: earlier on 07-01, booked on 08-01 and 09-01, earlier from 10-01 | See O3. |
| C15 | `account_engine_summary.posted_through`, « dont comptabilisé au … » (DES:418, 1095); status `review_pending` (DES:240) | Neither exists in the table (SUM:162-196) | See O9. |
| C16 | « Day d bears interest on what is owed after the cash events of day d − 1 » (DES:814) | A payment on D stops interest from D (ADR:329-332) | Follow the ADR. |
| C17 | `engine_run.kind = dry_run` (DES:405) | `private.rule_pack_dry_run` already holds dry runs (ADR:220-225) | Keep the existing table. |

---

## E. Founder questions that touch posting

No answer to the 15 decisions of DES §20 is recorded: « 15 founder decisions pending (§20) » (PRO:735). Everything is built on defaults, except question 25's default, corrected on 2026-12-04 (PRO:748, 857).

| Question | State | Effect on posting |
|---|---|---|
| D9 booking at payments and month end, after statements, never by a document (DES:1486) | not answered; default yes | The core of M3c-1. |
| D10 late facts corrected by reversal, automatic if no payment's total changes (DES:1487) | not answered; default yes | R12, R15. |
| D1 days, D2 year and cents (DES:1478-1479) | not answered; default | Every posted cent. A later change restates all. |
| D3 accessories (1480), D6 before the cut-off (1483), D7 €40 (1484) | not answered; default | What is posted, and at the servicing start. |
| D11 hors calcul (1488), D12 surendettement (1489), D13 collective proceeding (1490) | not answered; default | Stops; R28. |
| D15 go-live only with validated packs (1492) | not answered; default | C9. |
| M3a-2 Q1 activation needs validation (PRO:886); Q2 per servicer (PRO:887) | not answered; default | C9. |
| M3a-3 Q1 hold without legal date blocks (PRO:876); Q2 adjustments never raise an engine amount (PRO:877); Q5 accruals in stops « wait for M3c-1 » (PRO:880) | not answered; default | R28. |
| M3a-4 Q2, Q3, Q5, Q9, Q12 (PRO:864-874) | not answered; default | Lines, delay, several versions, 1343-2 year. |
| M3b-1 Q1 penalties run during a dispute (PRO:846); Q2 €40 and opening (PRO:847) | not answered; default a | Posted penalties and €40. |
| Q25 earlier of booking and value dates (PRO:748, 857) | default corrected by the founder 2026-12-04; the comparison on the calculation date is our decision | R40. |
| Q26 b, Q27 a (PRO:858-859) | not answered; default | R40. |
| Q28 a, Q29 a waivers (PRO:860-861) | not answered; default | From which date a waiver restates. |
| M3b-3 Q10 instalments read per loan (docs/design/m3b-3-plan.md:768) | not answered; default a | No instalment item in the entries. |

No founder question exists yet on: how M3c-1 treats files with payments before M3c-2 (O1), and the first close (O4).

---

## F. Open points, each with a proposed default

- **O1. Files whose payments the target splits otherwise (C6).** (a) Post nothing for the file until M3c-2, state it (`allocation_restatement`), count it on « Contrôles » as an alert, not a drift. (b) Post the accruals and leave the allocations: the total is right (example 3: 7 000,00 + 455,54 = 7 455,54 €), but the books show principal paid before interest that had run (INT-09, C. civ. 1343-1). **Default a.** Production effect today: none (C9).
- **O2. Proving AC1 (C10).** Default: tests add, in rolled-back or test-only data, a claim policy, CGV, a validation row and an activation on the seeded files. No validation row in `seed.sql` nor in a migration (the founder alone validates).
- **O3. One reading for all posted entries (C14).** Default: choose it at the file's last posting date, compute every p from that one reading, and correct earlier entries if it changed. Never mix readings between dates: a cumulative figure could then fall, and an accrual line must be above 0 (FACTS:1819-1823).
- **O4. First close.** Nothing says from which month. Default: the servicer's first close is the first month ending after its first pack activation; no row for earlier months. Earlier interest goes in the entries at the file's own dates and at that first close.
- **O5. Missing dates (C4).** Default: add every ledger allocation, netting and direct payment date up to `through`, those past the hors-calcul date included. No closure date exists in the data: add none, post nothing on a closed file (DES:927), and record the gap.
- **O6. An accrual to reverse that a live allocation paid** (`LG007`, DES:396). Default: skip that file, same state as O1. One file must never fail its chunk.
- **O7. A file blocked as a whole, or `legal_date_missing`, after entries were posted.** `plan` is empty, and LG010 refuses new entries. Default: keep what is posted, post nothing, exclude it from the drift check and count it as blocked.
- **O8. No active `client_funds` account.** The gate is then empty. Default: close on the 1st business day. The gate reuses `private.statement_covers` (`20261115090000_transfers_files.sql`:1072): a CSV covers a day only once a later booking is in it, so a CSV feed often closes on the 5th business day.
- **O9. Page wording (C15).** Default: M3c-1 adds `posted_through` and shows « dont comptabilisé au JJ/MM »; `review_pending` and its page stay in M3c-2.
- **O10. Drift check time.** `payments-invariants` runs at 01:47 UTC, the engine's nightly at 02:13. Default: skip files with a mark waiting (counted in `dirty_backlog`), so a night's order raises no false drift.
- **O11. Voiding an enforceable title (R42).** Nothing posts a cost in M3. Default: keep it in M3c-1 as promised if the size allows, else a slice before the first cost posting, said in ADR « Left open ».
- **O12. Dirty date of inputs the design does not list (R32).** They can change an acceleration read long before. Default: the servicing start (claims nothing wrong; the replay starts there anyway, DES:951).
- **O13. The property machine.** DES:1286 does not name it and DES:1287 does. Default: M3c-1 adds the engine's rules without restatements (AC8), M3c-2 the rest.
- **O14. Loans' cost.** The nightly of 50k loans takes 208.5 s (consumer) and 216.4 s (professional) with every acceleration at its reading budget (docs/benchmarks/engine.md:992-993), against AC5's 2 min. Default: AC5 is measured on the B2B world as DES:1239 estimates; the loans' close is measured and written, not promised.
