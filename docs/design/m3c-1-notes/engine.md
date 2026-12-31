# M3c-1 « Posting »: engine reader's notes

Read on the export at commit 259a4d4 (`/tmp/claude-0/s/364092968982/scratchpad/m3c1/src`). Nothing was run against a
database. The probes were small pure-Python replays of the golden cases. No legal text was read: every legal statement
below comes from the repo.

Short paths used below:
- `replay.py`, `plan.py`, `rules.py`, `facts.py`, `value_dates.py`, `hashing.py` = `worker/src/collectoo_worker/engine/…`
- `engine_db.py` = `worker/src/collectoo_worker/engine_db.py`; `job` = `worker/src/collectoo_worker/jobs/engine.py`
- `design` = `docs/design/m3-calculation.md`; `ADR` = `docs/adr/0015-calculation-engine-and-accrual-posting.md`
- `facts.sql` = `supabase/migrations/20261207090000_calc_facts.sql`; `summary.sql` = `…/20261208090000_engine_summary.sql`
- `bench` = `docs/benchmarks/engine.md`

Words used: **T** = the calculation date of a replay (`through`). **p** = a posting date. **B / V** = a bank payment's
booking / value date. **Booked reading / earlier reading** = every payment at B / the payments valued earlier at V.

## 0. What matters most

1. The arithmetic is ready. With T as a posting date, openings + corrections + `plan.target_entries` = the replay's
   balances on all 317 computable golden cases, to the cent. No accrual line was zero or negative.
2. `plan.py` cannot be used as it is for M3c-1. It plans allocations and returns too, and those belong to M3c-2. M3c-1
   needs an engine-entries-only plan, and a check that a lower accrual was not already paid (LG007).
3. A file read at its earlier dates does not fit the ledger's allocations: they are dated at B, the target's at V. Its
   accruals can be posted. Its allocations cannot be restated with today's guards. This must be settled before M3c-2.
4. A target at p depends on T, not only on facts dated by p. A notice dated 10 October removes a charge dated 30
   September. So `dirty_from` must never limit what is compared.
5. The posting dates differ between the code and design §9.1 on five points (§3).
6. No pack can be activated today, so nothing can be posted in production. M3c-1 must build the real dry run.
7. The ledger refuses an accrual dated on the servicing end, and credits the new owner for the days before a change of
   owner. Both come from how `ledger_post_set` finds the owner (§3.3).
8. Speed: 2 minutes is plausible for 50,000 B2B files with little margin. It is out of reach for 50,000 accelerated
   loans in one process, whose calculation alone takes 202 to 237 s.

## 1. What a replay returns (`Replay`, replay.py:193-221)

| Field | Content | For posting |
|---|---|---|
| `computable` | False: the whole file is blocked | `plan` then returns an empty plan (plan.py:168-170) |
| `frozen_from` | the hors-calcul date F | nothing is computed from F |
| `lines` | economic segments `[start, end)`: base, rate in micro-percent, basis, days, `kept`, rate rows, amount | source of accruals and of `accrual_segment` |
| `schedule_interest` | a loan's interest falling due on each instalment date | posted in accruals too |
| `charges` | €40, D312-16, contractual indemnity; `held` = not posted | `charge` entries |
| `capitalisations` | moves inside one item | `capitalisation` entries |
| `cash` | each imputed payment, its lines, its remainder | allocations: M3c-2 |
| `statuses`, `notes` | blocked, provisional, hors calcul, and why | `engine_state.status` |
| `balances` | per (item, component) at T | drift check |
| `posting_dates` | P, up to T | §3 |
| `inputs_hash` | §5 | metadata only |

**Missing for posting:**
- **The version used.** `pack_version_ids` lists every version passed in, not the one chosen (replay.py:4139, 4144). The chosen
  one is `run.pack` (replay.py:891-893), which is not returned. Every engine entry needs one `rule_pack_version_id`
  (design:386; the `ledger_entry_engine_meta` check in facts.sql). The professional loan already has two revisions (r1, r2).
- **The part of a segment posted in each entry** (`posted_from`, `posted_to`, `cum_posted_minor`, design:409-411).
  `plan.Entry` holds amounts only (plan.py:34-52).
- **Design §5.4's `accrual_segment` does not fit the engine's lines.** It has one `rate_value_id`; a segment has a tuple of
  rate rows, because equal rates merge across semesters (replay.py:105-121, 2325). It has no `kept` flag, which the stop
  guard needs (L622-28 exception). It has no shape for schedule interest, which has no base, rate or days.

## 2. What `plan.py` computes, and what it assumes

- `_accrued(r, p)` (plan.py:77-95): per (item, component), closed segments in full, the open one as `round(exact[start, p))`,
  plus schedule interest due **on or before p**.
- `target_entries` (plan.py:97-130): one accrual entry per p for the whole file, holding the difference with the previous
  p; a charge per rule and item; a capitalisation per item; allocations and returns.
- `plan` (plan.py:168-190): entries are matched by (kind, date, key). Equal lines stay. Others are reversed and re-posted at
  their own date. Hashes are never compared.

**Assumptions that M3c-1 breaks:**
1. *Allocations are part of the plan.* Today's allocations take principal only (PROGRESS:741); the target pays interest
   first. The full plan would reverse nearly every allocation. Restatements are M3c-2 (design:1287).
2. *Lowering an accrual is always possible.* Once accruals are posted, the M2b waterfall pays interest from the ledger.
   Reversing an accrual that a live allocation paid fails with LG007 (design:396). M3c-1 has no restatement, so it must
   detect this per file and leave the file in `review_pending` (a status `engine_state` already accepts, facts.sql:685-700).
   `plan.py` has no such check. One failure inside `ledger_post_set` would refuse the whole chunk.
3. *The key of an allocation is stable.* From the database it is the ledger entry's id (engine_db.py, `_ledger`), which
   changes at each restatement. No effect in M3c-1; M3c-2 needs a stable key (payment and file).
4. *A blocked component is worth zero.* See §6.3.

**Effect of leaving allocations alone in M3c-1:** engine entries equal the target (I-E1 holds). The file's total also
matches when the replay places the whole allocated amount. The split between principal and interest on the ledger stays
wrong until M3c-2. If the replay leaves a remainder, the ledger total is lower than the engine's by it.

**The loader** must change with it: it blocks a file as `ledger_unsupported` at the first engine entry or its reversal
(engine_db.py:622). It must skip both, and return them as live entries for the comparison.

## 3. Posting dates

### 3.1 Design §9.1 against the code (`_posting_dates`, replay.py:4185-4197)

| Design §9.1 (design:891-904) | Code | Gap |
|---|---|---|
| every allocation, direct payment, netting, live or reversed | dates of the cash the replay **imputed**, and returns | from F on, payments are not imputed (replay.py:3044), so their dates are missing; none in a blocked file |
| the ledger's dates | the dates of the reading used | in the earlier reading, V replaces B |
| each charge | charges not held | same |
| each capitalisation | yes | same |
| each close | `facts.close_dates` | the loader never sets it, and `engine_close` does not exist yet |
| ownership boundaries | `facts.owners` | the loader keeps only professional owners (engine_db.py:438); a non-professional owner's boundary is lost |
| servicing end | yes | the ledger refuses that date (§3.3) |
| servicing start | yes | same |
| closure date | **no** | `Facts` has no such field; no code closes a file or ends an ownership period today |

### 3.2 Findings
- **The hors-calcul date is not a posting date**, in the design or in the code. Probe: a judgment on 10/07 and a payment on
  20/07. At 25/07 the last posting date is 01/07: 223,98 € posted, 246,66 € computed. The payment of 20/07 would find
  22,68 € less interest on the ledger. Proposal: add F.
- **An accrual dated p also carries schedule interest due on p.** The sentence « intérêts comptabilisés jusqu'au (p − 1)
  inclus » (design:904) is wrong for it: the close of the 1st holds an instalment due on the 1st. Instalment due dates are
  not posting dates, so their interest reaches the ledger at the next p.
- **Charge dates multiply ledger lines.** Every charge date posts an accrual for every running item. Probe on
  `engine_bench.b2b_file`:

  | Invoices / payments | Accrual entries | Lines | Without the dates that only a charge gives |
  |---|---|---|---|
  | 3 / 1 | 24 | 47 | 22 / 44 |
  | 20 / 5 | 44 | 526 | 26 / 346 |
  | 200 / 50 | 208 | 22,596 | 67 / 7,940 |

  The total is the same (property 3). A charge needs its date only when its base reads interest; the €40 is a fixed amount.
  Design §15's estimate (12 closes a year plus payment dates) does not count charge dates.
- **The posting set must not move with the reading.** Take cash dates from the booked reading, that is the ledger's.

### 3.3 The owner of an accrual (ledger side)
- `ledger_post_set` finds the owner on the entry's date, end excluded (facts.sql:2054-2055), and refuses an entry without
  one (facts.sql:2159-2162). An accrual dated on `valid_to` covers days before it, but is refused.
- On a change of owner, an accrual dated on the boundary covers the old owner's days and credits the new owner's 3100.
- Proposal: for an `accrual`, read the owner on p − 1, never before the servicing start. No code writes a second period or
  a `valid_to` today, so the fault is latent.

## 4. Rounding: ledger = engine at every posting date

- One rule makes it exact (design:838): at p, post `round(exact[start, p)) − already posted for this segment`, half-up.
- The replay does the same when it reads interest inside a segment (`_crystallise`, replay.py:2356; `timeline.py`), so what a
  payment finds in the replay on D equals the accruals posted up to D.
- Never round each month apart, and never sum daily amounts.
- Checked: 317 of 317 golden files at their date. M3c-1's test should check it at **every** p, against a replay through T.
- Between two posting dates the difference is the pending part. It can be **negative**, when T's reading claims less than
  what was posted. `pending_minor` (job, `summary_row`) already allows it; a page must too.
- Equality holds for the reading and the T that were posted. The drift check must reuse that T (§6.1).

## 5. The inputs hash (hashing.py:46-75)

**Covers:** every fact given to the replay (voided events, money pending, holds, close dates and payment dates included);
every version passed and its `compute_sha256`; the rate rows read (id and value); the conventions; `through`; `known_at`;
the engine and allocation versions; the working days read for a notice's delay.

**Leaves out, or makes unusable:**
- the working days read by the L313-3 step (ADR:5373-5375: due « with M3c-1 »; no pack uses the step);
- a **missing** rate: only rows found are recorded (rating.py:171-173); loading it changes the hash later;
- what blocked the file in the loader (no replay, no hash);
- which reading was used, except through the payments' dates;
- `known_at` is always null: the job never passes it (job, `_replay`). It filters rates only. Holds and payments are read
  as they stand, so a past calculation « as known at » a date cannot be rebuilt from the database;
- the engine's code: `ENGINE_VERSION` is still `engine-1` (replay.py:71) after four slices that changed results. From the
  first posting, a change of results needs a new version (design R6).

**Consequences:** the hash changes every day (`through`), at every close, when a revision is committed, and when an
allocation is re-posted (its id). It cannot say « nothing changed ». Compare lines, as the plan does. `last_inputs_hash` is
information only.

## 6. What to post for each kind of file

### 6.1 A file read two ways: booking or value dates (`value_dates.choose`)
- The choice compares the two total claims on T only, the earlier reading on a tie (value_dates.py, `compare`). It can
  flip either way from one day to the next (PROGRESS:740).
- Golden `earlier-dates-claim-more-before-the-calculation-date`: 348,32 € against 351,13 € at 31/08 (booked reading used),
  435,15 € against 398,99 € at 31/12 (earlier reading used).
- « Chosen at each posting date » (PROGRESS:740) cannot mean another reading for each p inside one plan. Accruals are
  differences between cumulative amounts; mixing two readings can give a negative one, which an accrual refuses
  (design:390, and the LG010 shape in facts.sql). The readings also differ on charges.
- **Rule proposed:** one reading per file and per run, chosen on T and applied to every p ≤ T. What an earlier run posted
  the other way differs, so the plan reverses and re-posts it. Store T beside `posted_through`; the drift check replays
  through that T.
- **T = today (Paris), not the last posting date.** The guard on the €40 reads a dispute hold as it stands now
  (facts.sql:1879, 1905), and the replay reads it on T (replay.py:2568). With T in the past, a hold placed since would make
  the replay post a €40 that the ledger refuses, and with it the whole chunk.
- **Limit:** a ledger read on a past day gives the reading posted last, which may claim more that day than the other one.
  I-E2 for a past décompte (design:942) is M3c-3's question.
- **Allocations of the earlier reading cannot go in the ledger as they stand.** Probe: payment of 5 000,00 €, V = 05/06,
  B = 15/06. The earlier reading pays 165,38 € of penalties; on 15/06, 15,52 € more are due on what is left. The same lines
  dated B pay principal while interest is due: LG006, art. 1343-1 (facts.sql:2525). Dated V, the money leaves the payment
  before it is booked: LG007 (facts.sql:1616). M3c-1 leaves allocations alone and is not stopped; M3c-2 is.

### 6.2 The same-day netting (a stated precondition)
- `_future_low` counts later dates only (replay.py:2050; docstring 2978-2990). PROGRESS:741 asks M3c-1 to close it.
- Reproduced: 12 000,00 € owed; P of 5 000,00 € valued 05/06, booked 15/06; a netting of 7 231,22 € dated 05/06 and posted
  after P. In the earlier reading the principal ends at **−25,84 €**.
- It becomes reachable once the ledger's P pays interest too: less principal at B than the replay takes at V.
- Fix proposed: before each payment of a day, reserve that day's nettings not applied yet, as `future` does for later ones.

### 6.3 « Undetermined », blocked, provisional

| State | What the replay does | What to post |
|---|---|---|
| Acceleration undetermined, or its notice does not justify it | no late interest, no indemnity; schedule interest stops at the acceleration (replay.py:2386-2409, 2494) | that figure: the lowest one, an amount and not a range. A later answer adds accruals at their old dates |
| Undetermined **after** being counted (a payment pending, a notice without receipt) | the target falls to zero | reversal; if already paid, review |
| Component blocked (`owner_category_missing`, `notice_missing`…) | 0 for that component; a rate block in the middle stops that day (replay.py:2252-2257) | the other components (design:868). Live entries of that component are **reversed** (probe: owner removed, the 01/05 accrual is reversed) |
| Whole file blocked by the replay | `computable` False, empty plan | nothing: posted entries **stay** |
| Whole file blocked by the loader (engine_db.py:9-29) | no replay | nothing: posted entries stay |
| Provisional: rate missing from X | the stream stops at X | interest up to X. Probe with no 2027 rate: one accrual at 01/01/2027, none later. Once the rate is loaded, the first p after X is reversed and re-posted, and the later closes are added |
| Dispute hold | the €40 is not posted; a €40 **already posted** is reversed at its date (probe) | same; if already paid, review |

- A component blocked is read as zero, a file blocked as unknown. The asymmetry is as built, and must be stated.
- The summary shows no figure for a file with any blocked status, except a missing notice (job:95-104, 211). Posting would put
  interest on the ledger of a file whose card says « blocked ». Either is consistent with the design; it needs a decision.
- No 2027 rate is in `worker/rate_tables`. Every file at the legal or ECB rate is provisional from 01/01/2027.

### 6.4 Hors calcul (a judgment, surendettement measures, a liquidation, a variable rate…)
- Nothing is computed from F (replay.py:922-924, 2089). Interest before F is still due: post it at F.
- Recorded late (F before accruals already posted): the plan reverses those after F. It leaves allocations dated from F on
  alone (plan.py:133-138). If one of them paid that interest, LG007: review.
- Hors calcul from our start: target empty, everything posted is reversed.
- One item outside the pack's coverage stops alone (replay.py:2011-2038).
- Design §10.5's `closed_allocation_conflict` does not exist in the engine.

### 6.5 Pack not validated or not activated
- The loader reads **every committed version**, active or not (engine_db.py:257), and `select_version` takes the latest
  revision (rules.py:739). That suits the indicative card. Posting must read only the servicer's active versions
  (design:927); otherwise a revision not yet activated decides the amounts.
- `LG010` checks the pack's code only, not that the version is active.
- Activation needs a completed dry run and the founder's validation. The recorder accepts `no_engine` only, and no
  SIGNOFF is signed. So M3c-1 must build the real `engine.dry_run` (m3a-4-plan.md:19-20). Tests must insert a validation,
  a dry run and an activation themselves; seeded files have none.
- No active version: post nothing and count the file. It is not an error of the file.
- **Two versions of an `accrual_day` pack** (B2B, B2C) with other rules over a file's period block the whole file,
  `pack_versions_differ` (rules.py:776). The change of version was left to M3b (ADR « Left open ») and is not built. A second
  B2B or B2C version would stop all posting on files that span both. Do not ship one before it is built.

### 6.6 Closed, sold back, re-opened files
- `closed_*` statuses exist, but no code sets them, and none ends an ownership period. There is no re-opening either.
- `ledger_post_set` refuses only `staged` files (facts.sql:2159), so `engine_post_plan` must refuse closed ones (design:927).
- The replay does not know a file was closed. Re-opened, it would charge the days of the closure.
- After the servicing end nothing accrues, but payments are still imputed: `_until` stops streams, not cash.

### 6.7 Several loans
- One accrual entry per date for the whole file. A change on one loan reverses and re-posts the lines of all of them.
- Charges and capitalisations are per loan (replay.py:2482-2492), so their entries are independent.
- An event on one loan changes that loan. An admissibility or an opening concerns the whole file (facts.py, `DEBTOR_EVENTS`).
- A payment naming no loan goes through one waterfall, so it couples them.

### 6.8 A schedule replaced during our servicing
- The replay reads the latest imported table only (ADR:5300-5301: « the replaced table's instalments are not read (their
  interest, the capital not yet due) »).
- Once posted, importing the new table removes the old one's interest from the target, so the plan reverses interest that
  was rightly due. On the card this under-claims; on the ledger it erases booked amounts.
- Proposal: a file whose reversal comes from a new schedule version goes to review, never automatic.

### 6.9 Stops and admissibility recorded after an accrual
- The replay cuts the stream at the event's date S, whatever was posted. The plan reverses the accruals holding days from S
  on, and re-posts the days before S at the same dates.
- An accrual dated after S is then legitimate if its segments end by S. Its date proves nothing (facts.sql:1688, ADR:295).
  The guard must read `accrual_segment`:
  - a segment ends on or before the first stop, unless `kept`;
  - no segment overlaps a judge's delay, except legal interest at the base rate (OQ-59 default, rules.py `stream_stops`);
  - schedule interest falls due before the stop, unless `kept`; a judge's delay never suspends it.
- A surendettement or collective-proceeding hold without its legal date refuses any engine entry (facts.sql:1801), but not a
  reversal. Skip such files before posting.
- Capitalisation: refused if the credited interest is not on the ledger from that date on (facts.sql:1848).

### 6.10 The target at p depends on T
- Replays through p and through T were compared on 317 files and 1,804 dates. 12 dates differ, on 10 professional-loan cases.
- `pack-later-notice`: acceleration of 30/09/2025, indemnity of 981,45 € in the replay through 01/10. A second notice dated
  10/10 defeats the acceleration: the charge of 30/09 disappears.
- So « dirty from the event date » (design:438) and « each live allocation dated ≥ `dirty_from` » (design:952) miss changes.
  Compare the whole file each time; use `dirty_from` for ordering only.

### 6.11 Dirty marks
- Design §5.5's list is shorter than what the engine reads. Missing: dispute holds, money pending, bank returns and refunds,
  schedule imports, `public_body`, ownership periods, billing identity. The summary's triggers cover them (summary.sql:300-535,
  `20261211090000_professional_loan.sql:440-456`). Reuse them rather than write a second list.
- « Engine entries carry `source_type = 'engine'`, so the triggers ignore them » (design:446) is false for **reversals** of
  engine entries: a reversal row cannot carry `engine` (facts.sql:2116) and takes `ledger_entry` (facts.sql:1357), so
  summary.sql:334 marks the file. Each correction would cost one empty recalculation.

## 7. Cost of a close against 50,000 files in 2 minutes

| Part | Measured | Source |
|---|---|---|
| Load, replay and write the summary, 50k B2B | 24.1 to 25.8 s | bench, M3b-4 fix rounds 2 and 3 |
| Same, 50k professional loans at nine readings | 202.2 to 236.8 s | bench:966, 980, 993 |
| Same, 50k consumer loans at nine readings | 204.3 to 227.0 s | bench:979, 992 |
| Same, 50k professional loans, a tenth with money pending (2026-12-12/13 code) | 113.9 to 135.8 s | bench, M3b-3 |
| One entry posted | 0.9 ms (2026-11-09); 1.1 to 1.6 ms since, from 11.2 to 15.5 s per 10k | design:1239; bench, M3b-3 |
| Large file: 200 invoices, 50 payments | 106 ms to replay, 34 ms more for its targets here | bench; probe |

- **B2B estimate:** 25 s + 50,000 entries × 1.1 to 1.6 ms (55 to 80 s) = **80 to 105 s**. Not in it, and not measured: the
  LG010 pass, `accrual_segment` rows, the stored plan, reversals. The margin is thin.
- **Loans:** the calculation alone passes 120 s when every loan is accelerated with money pending. Options: several worker
  processes (chunks are independent), or a budget of its own.
- The calculation runs outside the lock (design:924), so operators wait for the posting of one chunk of 2,000 files (2 to
  3 s at the rates above), against a `lock_timeout` of 2 s: measure it, and lower the chunk if needed.
- The first posting after an activation is heavier than a close: every charge, payment date and past close of each file.

## 8. Tests worth asking for
1. I-E1 at **every** p, on every golden case and on random files, through the ledger.
2. Post at T1, then at T2: same ledger as posting at T2 only (property 9), with files whose reading flips in between.
3. The case of §6.10: a charge posted, then removed by a later-dated notice.
4. A lower accrual already paid: the file goes to review, the rest of the chunk is posted.
5. The same-day netting of §6.2.
6. A dispute placed after the €40 was posted, and lifted later (A→B→A).
7. Rate missing, then loaded. Pack not active. Admissibility recorded late. Judgment between two closes.
8. A guard: a change of the golden figures without a new `ENGINE_VERSION` fails, once entries exist.

## 9. Not checked
- No database run: refusals by LG006, LG007 and LG010 are read from the SQL, not observed.
- The bank-statement gate of the close, the locks and the « Contrôles » page are outside this reading.
- The loans' replacement case (§6.8) rests on the ADR and the loader's query, not on a probe.
