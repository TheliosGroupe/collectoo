# M3c-1 « Posting » — plan (ROADMAP M3-13)

Design: `docs/design/m3-calculation.md` §17 row M3c-1, §9 (all), §5.3–§5.5, §8.1, §14–§16, §18. ADR-0015 (all, « Left open »
in particular). Plans `m3a-3`, `m3a-4`, `m3b-1`, `m3b-1-followup`. Base: M3b-4's head 259a4d4.

Acceptance (§17): every seeded account, I-E1 at every posting date; close idempotent; re-run with no change → empty plan;
A→B→A posts correctly; 50k close ≤ 2 min; a planted drift is found.

**Nothing is posted in production by this slice.** Every pack is TO VALIDATE, and the recorder refuses a completed dry run
(`supabase/migrations/20261206090000_rule_packs.sql:233`), so no pack can be activated. M3c-1 keeps that gate shut (§3).

This version answers 42 findings of three critics: §12 lists them.

Short names: `CF` = `supabase/migrations/20261207090000_calc_facts.sql`; `ES` = `…/20261208090000_engine_summary.sql`; `replay.py`,
`plan.py`, `rules.py`, `engine_db.py`, `jobs/engine.py` = the worker's files; **T** = the calculation date (today, Paris); **p** = a
posting date; **receivable** = one (item, component); **live entry** = an engine entry that is not reversed; **part** = a line of
`accrual_segment` (the days one entry books); **batch** = the files that one `post` message posts.
Requirement ids: `R`, `AC` = `m3c-1-notes/requirements.md`; `K` = the `C` numbers of `m3c-1-notes/couplings.md`. « ledger §n », « engine §n » =
a section of `m3c-1-notes/ledger.md`, `m3c-1-notes/engine.md`, which number no requirement.

## 0. The shape, in one paragraph

There is one pipeline, not three jobs. A fact marks its file (exists, M3b-1). `engine.summary` replays the file through today
(exists) and, new, compares the replay with the live engine entries. If they differ, it stores the plan and queues a `post`
message in the same transaction. `engine.post` posts the stored plan under the lock. A monthly close is one more recorded
fact: the nightly writes it in the transaction that marks every open file. So `engine.recompute` and `engine.close` are not
new compute jobs: the first is `engine.summary`, the second a step of the nightly. One replay serves the card, the posting
and the nightly comparison, and one mark log serves them all.

## 1. Scope

**In.** Posting dates; the engine-entries plan; stored plans and keys; posting under the lock; corrections by reversal, never
below what payments took; `accrual_segment` and its stop guard; the monthly close gated on statements; nightly checks; the
card and the file page; the speed of `ledger_post_set` on large sets; I6 made to see direct payments.

**Out, M3c-2.** Replay inside `payments.allocate`, `alloc-2`, restated allocations, `restatement` and « Recalcul à valider »,
`restate_all`, the remitted-line cover, « reste dû » on receipts, `closed_allocation_conflict` (row 7). **Moved to M3c-2 by this
plan:** the real `engine.dry_run` and the recorder that accepts `completed` (§3); debtor words for the engine components on
receipts and remittance statements; matching on an item's principal as a second amount; the guard « a changed result needs a
new `ENGINE_VERSION` ». Each only matters once a pack is active, and M3c-2 is what opens that gate.
**Out, M3c-3.** The décompte, `statement_snapshot`, I-E2 on a document, `stale_statement`, replays « as known at » a past date.
**Out, a slice of its own,** named in ADR « Left open » and in ROADMAP: reading each amortisation table over its own period
(row 16); the void of an enforceable title.

| Topic | Ids and notes | Choice |
|---|---|---|
| Posting dates; allocations never touched | R01 R02 R04 R05 R06, K1 K4; engine §2, §3 | in, §2.1 |
| A document never posts and adds no date | R03 | in |
| Monthly close | R07 R08 R09, K27; ledger §8 B and E, §11 O6 | in, §2.5 |
| Plan, corrections, keys | R10 R11 R12 R13 R44, AC2 AC3 AC4; engine §2, §4; ledger §2.5 | in, §2.2. Lines and parts are compared, never hashes |
| Cases | R14 R15 R16, K34, AC7; engine §6.3, §6.4, §6.9 | in, §2.4 |
| Write path | R17 R18 R19 R21–R26; ledger §2.4, §2.5, §8 A and D | in, §4, §5; departures in §4.6 |
| Active pack only | R20, K33; engine §6.5; ledger §11 O3 | in, §3 |
| Parts and the stop guard | R27–R30, K30 K31 (K32); engine §1, §6.9; ledger §2.3, §8 C | in, §4.2, §4.3 |
| Marks | R31–R34, K10 (K11) K17; engine §6.11; ledger §5 | in, by the existing log; engine reversals skipped. No from-date (§4.6) |
| Loader | R35 R36, K14 (K15); engine §2; ledger §7 | in, §5.2 |
| `ledger/model.py` takes the three engine types | R37; ledger §2.1 | in |
| Card after a posting | R38, K16; ledger §5 | in, the posting writes the booked figures (§4.4) |
| Same-day netting | R39; engine §6.2 | in, first engine change (row 13) |
| Two readings | R40, K5; engine §6.1 | in, one reading per run (row 9) |
| Real dry run | R41; engine §6.5; ledger §8 H | **M3c-2**, reason in §3 (founder question 1) |
| Void of a title | R42; ledger §11 O8 | **later slice.** ADR-0015:5398-5400 and PROGRESS:206 say « built with M3c-1 ». Nothing posts a cost in M3 and the plan refuses a cost component, so it goes with the first slice that posts one. Both texts are corrected |
| Working days of the L313-3 step in the inputs hash | R43; engine §5 | in (about 5 lines, `replay._step`) |
| Nightly checks | R45, K19 K25 (K26); ledger §8 G | in, §4.5 |
| One file never fails its set | K18; ledger §2.3 gap 3; engine §2 | in, §2.2, §5.4 |
| Queue filters by type | ledger §6 | in. No dead-letter handler (§5.4 says why) |
| Reads of `ledger_post_set` | ledger §3, §4 | in, §4.1 |
| Scale | AC5 AC9; engine §7 | in, §7 |
| Acceptance | AC1 AC6 AC8 AC10 AC11 | in, §7. AC10 has its own test |
| Split of a payment differs | K2 | in, reason `allocation_restatement`, never final |
| Production gate | K3 | in, enforced by the database (§3) |
| Receipts' words, matching, « reste dû » | K6 (K8) K24 | M3c-2 (above) |
| Nothing else moves | K7 K9 K13 | in, as tests: receipts, notifications, 4670, invoices, client figures |
| End of the mandate, change of owner | K12 K20; engine §3.3; ledger §7 | in, rows 10 and 11 |
| A seller's penalty invoice boarded as principal | K21 | go-live check, in ROADMAP's gate |
| Closed file | K22 (K23) | in, no engine entry |
| Only interest due is capitalised; nothing without the legal date | K29, K30 (last point) | kept: LG010 holds both (CF:1848, CF:1795). « A whole year » rests on the engine; COMPLIANCE says so |
| Screens | K28; couplings §5 | in, §6. No page says « arrêté des comptes ». Two texts go to the go-live gate (§9) |
| The requirements reader's « later » and « done » rows | – | M3c-2, M3c-3; not rebuilt |

## 2. What is posted, when, from which reading

### 2.1 Posting dates

`P(file)` = every date below that is on or after our start and on or before T.
- the ledger date of every allocation, netting and direct payment, live or reversed, and of its reversal. It is read from the
  ledger, so a payment dated after a judgment counts too, and it is the booking date whatever reading is used;
- each capitalisation; each close date (the 1st after a closed month); our servicing start;
- the hors-calcul date F, **except** an interest forfeiture's (row 6);
- the end of the client's mandate, if any (then nothing after it);
- the date X from which a version not active would govern (§3), if any (then nothing after it).

A **charge** is posted at its own date and adds no accrual date. Documents, instalment dates and rate changes add none.

An `accrual` dated p holds, per receivable, the engine's interest for the days before p, plus the schedule interest due on or
before p, less what the earlier dates hold: `round(exact[start, p))` − already posted. Zero lines post nothing. The page says
« Dont comptabilisé au JJ/MM/AAAA », with the card's own meaning of « au ».

### 2.2 The plan, in three steps

The whole file is compared each time, at every date of P: a notice of October can remove a charge of September (golden
`pack-later-notice`). Allocations and returns are never in the plan.

**Step 1, the figure to book.** Per receivable and date, cumulated: `T(p)`.

| State of the file | T(p) |
|---|---|
| computed, nothing blocked | the engine's figure |
| computed, a point blocked (rows 14, 15) | compared at the last booked date: the engine's figure if it is lower than what is booked, else what is booked. Nothing new |
| no calculation at all (row 8) | what is booked, less the days inside a legal stop |
| interest forfeiture (row 6) | zero, for the loan concerned |
| amortisation table replaced (row 16) | for this loan's contract interest: what is booked, less the days inside a legal stop. The rest as above |

**Step 2, the floor.** A correction never goes below what payments took. Per receivable:

`booked(p) = max( T(p), min( L(p), H ) )`

`L(p)` is what is booked today. `H` is the most that payments ever held of it: from its first credit on, the highest value of
(credits − debits that are not the engine's). Credits are allocations, nettings and **direct payments**, live **or
reversed** (a returned payment counts between its date and its return). No credit: H = 0, so `booked = T`.
The rule keeps nothing more than it must. At the end `booked = max(T, H)`, and `booked − T` is the amount that waits. It is
shown, and it shrinks by itself as interest runs (row 7, second example). Checked for this plan on 200 000 random series:
never decreasing, never below what payments took, never above the higher of T and L.
A **charge** and a **capitalisation** are single entries: kept whole if their correction would take a receivable below zero from
its first credit on, else reversed. Order: capitalisations, then charges, then accruals; what is kept counts for the next. A
new capitalisation the ledger cannot hold (`LG010` case 14, CF:1848) is not posted and the file says so (`already_paid`).

**Step 3, the comparison.** An accrual stays when its **lines and its parts** are the same. A part is compared on item,
component, kind, rule, days booked, base, rate, `kept` and amount (or `due_on` and `seq`). Rate-row ids, references and hashes are
not compared, so a superseded rate row with the same value plans nothing. Any other entry is reversed at its own date, and
the wanted one posted at its date. Lines alone are not enough: a principal of 10,00 € holds 0,07 € on 01/08 for 31 days, and
still 0,07 € for 30 days after an opening of 31/07, so its part would keep a day of the stop (reproduced). This narrows
ADR-0015:389-394.

Nothing to change → no plan row, no message.

**The parts of a line.** Where `booked` = T, the line is the slice of the engine's cumulative between the previous date and this
one. Where the floor holds, it is the same slice of the live parts: each keeps its days, its amount may be cut, and
`carried_from` names the reversed entry it comes from. An entry reversed for one item so carries another item's line on.

### 2.3 Files whose split or money waits (before M3c-2)

After M3c-1 alone, nearly every paid file is `review_pending`, because M2b allocates on what is booked.
- **The payment was not above what the ledger held:** the total is right, its split is not (C. civ. 1343-1 « Le paiement partiel
  s'impute d'abord sur les intérêts. »). Reason `allocation_restatement` (row 2).
- **The payment was above it:** the total is wrong too. The rest stays in 4710 as an « overpayment » while the days not booked
  yet are then claimed (row 3). Reason `payment_to_reallocate`: money of the file's payments is left (`overpayment` or
  `nothing_due`) while the calculation says something is owed. The card shows that money. `request_refund` refuses the reason
  « trop-perçu » while it stands. A direct payment of the live figure is still refused `more_than_due`
  (`jobs/debits.py`, `run_direct_payment`); the page says why.

Both are why the gate stays shut until M3c-2, which books the interest to the payment's date first. Until then ops have a way
out by hand: « Désimputer », then « Imputer » again once the accrual at the payment's date is booked. An integration test
confirms it on rows 2 and 3, or the sentence is removed.

### 2.4 One rule per case

The file of the examples is golden `example-3.d1`: 12 000,00 € due 01/04/2026, 3 × the legal rate (7,86 %, then 8,25 % from
01/07), our start on 15/04, closes on each 1st. Figures computed with the export's engine on 2026-12-31.

| # | Case | Rule | Example (€) |
|---|---|---|---|
| 1 | No payment | one accrual per date of P, the €40 at its date | 15/04: 33,59 and the 40,00. 01/05: 41,35. 01/06: 80,11. 01/07: 77,52. 01/08: 84,08. The 33,59 is 13 days before our start: claimed only because the mandate says `from_legal_start`, and OQ-64 asks if it may be |
| 2 | A payment between two closes | accrual at the payment's ledger date. The allocation is left as the ledger has it. If its lines differ from the replay's: `review_pending: allocation_restatement` | 5 000,00 on 15/06. Accruals: 15/06 36,17; 01/07 24,92; 01/08 50,67. Ledger split 155,05 / 40,00 / 4 804,95; engine 191,22 / 40,00 / 4 768,78. Both leave 7 231,22 on 15/06 |
| 3 | A payment above what the ledger holds | as row 2, and `review_pending: payment_to_reallocate` with the money left | the live figure of 15/06, 12 231,22, is paid in full. The ledger holds 12 195,05, so 36,17 is left. The accrual of 15/06 then claims 36,17, and 37,79 on 31/12, from a debtor who paid all |
| 4 | A late payment, or any late fact, in a closed month | same rule. A close is a date, never a lock. Reversal and new entry both carry the original date. If a later payment already took interest, row 7 applies | the 5 000,00 dated 20/06 arrives on 08/07. New 20/06: 49,09. 01/07: 77,52 reversed, 17,16 posted. Interest at 01/07: 232,57 as known on 05/07, 221,30 as known now |
| 5 | A stop learnt late | the days from the stop are reversed | opening of 10/06 recorded on 15/08, no payment: 01/07 77,52 → 23,25; 01/08 84,08 reversed, nothing posted |
| 6 | Hors calcul from F | interest up to F, posted at F. Nothing later. **An interest forfeiture is not that:** F is no posting date, nothing new is posted, every unpaid engine amount of the loan is reversed, and what was paid waits, reason `interest_forfeited` (the status stays `hors_calcul`; §10 point 2) | judgment of 10/07, with row 2's payment: 14,71 on 10/07; a payment on 20/07 finds it. Forfeiture on golden `consumer_instalment_loan/example-1.d1`, closes to 01/03/2026: 405,21 booked (78,50 + 55,85 + 270,86), all reversed; if 50,00 had been paid on the interest, 355,21 reversed and 50,00 waits |
| 7 | A correction below what a payment took | the floor of §2.2. `review_pending: already_paid` with the amount that waits. If the payment was returned since, the reason is `payment_returned` | row 2, then an opening of 20/05 learnt on 15/08: booked 266,81, lawful 124,04, the payment took 155,05. 111,76 reversed (15/06, 01/07, 01/08), 31,01 waits. Same amounts if the 5 000,00 was paid to the client directly. Waiver « depuis l'origine »: 111,76 reversed, 155,05 waits. Late payment of 3 000,00 dated 20/06 after row 2 and a payment of 500,00 on 05/08: 30,77 waits, 7,69 on 01/09, nothing on 01/10 |
| 8 | No calculation at all: file blocked as a whole, or a hold without its legal date | nothing new is posted. What is booked stays, less the days inside a live admissibility, opening or judge's delay that has its date. The amounts are read from the parts, no replay is needed. With `legal_date_missing`, `LG010` refuses any new accrual (CF:1795): only entries wholly inside the stop are reversed, the others wait for the date | row 1 posted to 01/08 (316,65), then `creditor_terms_differ`, then an opening of 10/06: 138,35 reversed, 178,30 stays |
| 9 | Two readings (booking or value dates) | one reading per run, the one the card uses (`value_dates.choose` on T), for every p. A change of reading is a correction. PROGRESS:740 says « at each posting date »: two readings in one plan can make a cumulative figure fall, which an accrual refuses (engine §6.1) | golden `earlier-dates-claim-more-before-the-calculation-date`. Run of 01/07 (value dates): 3,88 · 1,92 · 0,64 · 0,28 · 0,88. Run of 01/08 (booking dates): the first two stay, 10/06 becomes 1,44, 15/06 1,08, 01/07 is reversed. 7,60 → 8,32 |
| 10 | End of the client's mandate on E (`private.client_end_event`) | E is the last posting date | E = 10/07: 14,71 on 10/07, no close after it |
| 11 | More than one ownership period, or an ended one | `blocked: ownership_boundary`, then row 8. The ledger would credit the new owner for the old owner's days, or refuse (CF:2054, CF:2159). No command creates one today | – |
| 12 | Several loans or invoices | one accrual per date for the file, one line per receivable. Charges and capitalisations are per item | golden `pack-two-loans-indemnity`. 01/12/2025 holds 115,76 (loan 1) and 5,92 (loan 2). Loan 2's acceleration voided: 01/12 is reversed and re-posted with 115,76 alone, loan 2's 50,38 indemnity reversed. 01/10, 01/11 and loan 1's 981,45 stay |
| 13 | A netting dated the day a payment is counted, applied after it | reserved from that payment. Today the principal ends at −25,84 (reproduced) | 5 000,00 counted on 05/06, netting of 7 231,22 the same day: the payment takes 165,38 / 40,00 / 4 768,78, and 25,84 stays unallocated |
| 14 | An input goes missing after the posting | the engine gives zero for that component: the lowest claim. It is reversed. When the input is back, it is posted again at its old dates. Nothing new is posted meanwhile (row 15). The couplings reader proposed to keep it (K34); a file blocked as a whole (row 8) keeps it because there the engine gives no figure at all, not zero | the owner is no longer a known professional: its legal interest is reversed |
| 15 | The file is blocked on one point (an acceleration undetermined, not justified or missing; an input missing) | the card shows « Bloqué » and no figure (`jobs/engine.py:211`). So the books only go down: corrections that lower the claim are posted, nothing new is (founder question 2) | – |
| 16 | An amortisation table replaced after its interest was booked | the replay reads the latest table only (ADR-0015:5300-5301), so it would erase interest that was due. Test per instalment: as soon as one booked instalment of an earlier table disappears or falls, this loan's contract interest stays as booked: `review_pending: posted_schedule_replaced`. Never tested on the total | golden `payment-before-acceleration` without its payment. Booked at 01/01/2026: 68,46 + 65,46 + 62,45 + 59,43 = 255,80. New table from 10/12/2025, interest × 3: 178,29 on 01/01, 347,49 on 01/02. Above 255,80, yet 196,37 due before the change is gone |
| 17 | Provisional (a rate missing from X) | the days before X. Later dates are added when the rate is loaded | no 2027 rate: 01/01/2027 50,67; 01/02/2027 nothing. With a test rate of 8,25 %: 50,67 added at 01/02/2027, nothing reversed |
| 18 | A dispute after the €40 was posted | the €40 is reversed at its date; lifted, posted again at the same date with new keys; already paid, row 7 (kept whole) | 40,00 of 15/04 reversed on 10/05, back on 20/06, dated 15/04 |
| 19 | A closed file | no engine entry. The seed has 15 such B2B files | – |

**Who frees the files that wait.** `already_paid` ends by itself when interest catches up, else in M3c-2, which re-splits the
payment. `payment_returned` does not end there: an allocation already reversed is never re-split. The money went back, so the
amount that waits (31,01 in the example) is owed again on the ledger and a next payment could take it. M3c-2 builds the
design's way out (`closed_allocation_conflict`, §10.5). `posted_schedule_replaced` ends with the slice that reads each table over
its own period. `interest_forfeited` ends with counsel's answer (§10). All four are in ADR « Left open » with these examples.

### 2.5 The monthly close

- `private.engine_close` gets one row per servicer and month M once every active `client_funds` account opened by the end of M
  is covered from the later of the 1st and its opening day through the last day of M (`private.statement_covers`,
  `20261115090000_transfers_files.sql:1072`), at the latest on the fifth business day of M+1 (then `on_statements` = false).
- Months close in order. The first is the month of the servicer's first activation. A servicer without such an account closes
  on the 1st.
- The nightly does it in the transaction that marks the files, so the close costs no second pass. It runs twice, one row.
- `statement_covers` counts a CSV's day only once a later booking is in it. A CSV feed will often close on the fifth day.

## 3. The gate

1. **One rule chooses the versions, for the card, the file page and the books.** `private.rule_pack_versions_used(p_organization_id,
   p_pack_code)` returns, per effective date:
   - the servicer has no active version of the pack: the latest committed revision of each effective date. The card is
     indicative, nothing is posted;
   - it has one: its latest **active** revision of each effective date, nothing else. An effective date with no active
     revision is returned as a gap, not as a version.

   Today a committed version nobody activated already decides the figures: `select_version` takes the latest revision
   (`rules.py:745`), and for an `accrual_day` pack two versions over the period block the whole file (`rules.py:772-777`;
   reproduced: computable on 31/08, `pack_versions_differ` on 01/09). The file page has its own rule, the latest committed
   version (`20261211090000_professional_loan.sql:489-491`). Both now call this function. The replay returns the version it used
   (new `Replay.pack_version_id`).
2. **A gap stops the posting, not the file.** X = the first day of the file governed by a gap: the version that would be in
   force that day is committed and not active. Nothing is posted for the days from X on; everything before X is posted and
   corrected as usual. The card is computed with the active version and says `provisional: pack_version_to_activate` since X.
   For a pack chosen by contract or invoice date, X is our start when the file's date falls in a gap: nothing is posted.
   So merging a new version changes neither the card nor the books before its first day.
3. **The database refuses too.** `LG010` gains « the version is active for the entry's servicer » (`private.rule_pack_activation`).
   Today it checks the pack's code only (CF:1747). The new fault ranks last, so every existing message stays first.
4. **The gate opens in M3c-2.** `record_rule_pack_dry_run` keeps refusing `completed`. `m3a-4-plan.md:19` gave the real dry run to
   M3c-1; design §17 does not list it. Its report must count « restatements for review », which only M3c-2 can compute, and an
   activation before M3c-2 would book rows 2 and 3. The database holds the rule, not a checklist.

**Tests.** `engine_world.activated(servicer, pack)` plants a validation, a completed dry run and an activation as the table owner
on a local stack. Never in `seed.sql` nor in a migration (a static test extends `golden check` to both, and to
`rule_pack_activation`). How it cleans up:
- pgTAP and one-connection tests plant inside their rolled-back transaction and remove nothing;
- a test that needs a commit removes the rows in a `finally`, in one transaction: disable the append-only trigger of each of
  the three tables (they are `ENABLE ALWAYS`, `20261206090000:188-190`, `:217-219`, `:306-308`), delete activation, dry run,
  validation in that order, enable the triggers `ALWAYS` again, then `private.engine_summary_mark` the pack's files. The insert
  triggers mark; a delete marks nothing, so cards would keep « active »;
- a validation counts for **every** servicer while it exists (`rule_pack_validation` has no servicer). Such suites run alone,
  last, and assert at the end that another servicer's card says « à valider »;
- the entries posted stay in the append-only ledger, on test files only. A second run on the same stack must pass.

Named tests:
- `test_a_pack_to_validate_posts_nothing`, `test_a_validated_pack_not_active_posts_nothing`: nightly and close → no engine entry;
- `test_an_activation_is_the_servicer_s_only`: servicer B, same pack, nothing posted;
- `test_a_later_revision_not_active_changes_neither_the_card_nor_the_books`: the summary **and** « Conditions » (`pack` object);
- `test_a_later_effective_date_not_active_changes_nothing_before_it`, and stops the posting from it, by `accrual_day` and by
  `contract_date`. (« The same rules under two dates » cannot be told apart from other rules: the effective date is in the hash,
  `packs.py:696-708`);
- pgTAP: `ledger_post_set` with a version not active → `LG010`, even as the owner;
- `test_the_dry_run_stub_reports_no_engine_and_activation_stays_refused` stays green, unchanged.

## 4. Migrations (after 20261213090200; each redefinition copies the whole latest body and names its source)

| File | PR | Content |
|---|---|---|
| `20261214090000_ledger_set_keyed_reads.sql` | 1 | §4.1: `ledger_entry_verify`, `ledger_post_set`, `ledger_account_guard`, `ledger_posting_guard`, `ledger_entry_guard`, `remitted_cover_check`, `check_allocation_lines`, the owner index; `enable_seqscan = off` on `ledger_post`, `ledger_reverse` and `post_opening_balances`, their bodies unchanged |
| `20261214090100_engine_posting.sql` | 1 | tables `engine_run`, `engine_plan`, `accrual_segment`; new columns of `engine_state` and `account_engine_summary`; the walls of §4.3; `rule_pack_versions_used`, `engine_plan_supersede`, `engine_plan_store`, `engine_post_plan`, `engine_post_split`; redefined: `engine_summary_write`, `account_calc_card`, `request_refund` |
| `20261215090000_engine_close.sql` | 2 | `engine_close`, `engine_close_months`, `queue_engine_summary_nightly` redefined |
| `20261215090100_engine_checks.sql` | 2 | `run_engine_checks`, its call in `run_payment_checks` |

### 4.1 `ledger_post_set` on a large set

The reported « 10,500 entries in more than 2 minutes » is reproduced (step 1, §13): 10,500 reversals on a ledger vacuumed when no
row was live, its pages kept, were cancelled after 180 s with 6,888 of them verified; the same call takes 6,2 s now. The first
version of this section was read from the code. The executed plans confirm its causes but for two points, marked **read
wrong**, and add the rows marked **found**. « Zero density » = `relpages > 0, reltuples = 0`. The rows are those of a set of 400
entries on a ledger of 4,200, read from the executed plans of the functions before this migration. A review of this step then found two more states that
read a table whole through a lateral on its key alone; they are the last rows, marked **found by the review**.

| Function (latest body) | Today | Change |
|---|---|---|
| `private.ledger_entry_verify` (CF:1387), I6 at :1649 | the entry's postings are filtered and grouped in one step. At zero density the balance index is chosen for the grouping order and read whole: 12,645 to 13,039 postings, all of them, for each allocation, capitalisation and reversal. Accruals and charges skip I6. **This is the report** | the entry's lines come from `(select … from ledger_posting where entry_id = new.id offset 0)`; book and grouping outside |
| same, the two dates at CF:1643-1648. **Found** | each date is a subquery the planner copies wherever it is mentioned: a receivable's history is read five to seven times, as the plan goes. And the date of the first netting is asked of every entry: the reversal of an accrual looked up each accrual its receivables ever had. 50 reversals of 200 lines on receivables of 31 to 45 postings held the lock 3 to 6 s | the receivable's lowest and highest balance first, from one read of its history; a date is looked for only for the side the entry moves (a credit: the first payment; a debit: the first netting), and only when the receivable is on the wrong side of zero some day: else there is nothing to refuse. So one read of the history and no entry looked up, for the reversal of an accrual or an allocation. The same 50: @@50REV@@ |
| same, the first credit at CF:1643-1645 | only `allocation`, `netting` and `capitalisation` count. A direct payment is an `adjustment` (`20261110120000_debits_refunds.sql:1484-1497`), so I6 lets a correction take its receivable below zero | an `adjustment` whose `source_type` is `direct_payment` counts too. What is newly refused is what I6 already refuses after an allocation: below zero on any day from the payment on. The nightly's `receivable_negative` (`20261204090000_close_out_carried.sql:1481-1494`) counts direct payments too, but sees only what is still below zero today: 100,00 owed, 60,00 paid on 05/10, 30,00 added on 10/10, then a correction of -60,00 dated 06/10 left 10,00 and no violation; it is `LG007` now. What the old rule let below zero can still be brought back up. No merged suite turned red |
| `private.ledger_post_set` (CF:2023), the servicing start at :2051 and the owner at :2054 | at zero density a semi-join on `_lps_entry`, unindexed and not analysed: once per ownership period, 1,379,800 pairs compared for 400 entries. The owner is a plain join | both from one lateral on the file's key alone, `select min(…), array_agg(…) filter (where <the date>)`: an aggregate is never pulled up, so it needs no `offset 0` |
| same, its joins with `account`, `payment`, `claim_item`, `ledger_entry` (a key already used, the ids returned), `organization`. **Found** | whatever the statistics, hash joins that read each of these tables whole at every call: not the set squared, but a cost that grows with the database, 50 calls a close | each row by its key, once per entry or line; the ledger is read only for an entry this call did not create |
| `private.ledger_account_guard` (`20261111090000_remittance_funds.sql:189`), not in the first version. **Found** | the same: every claim item, organization and portfolio read once a call that opens accounts (a first close: one per item and component) | as the two guards below |
| index `claim_ownership_period_owner_idx (owner_organization_id, account_id)` (`20261209090000_engine_dirty_nestloop.sql:45`) | the only btree that holds the file, as its **second** column. At zero density the lateral above takes it on a world of 20,000 files (not of 3,000 nor 60,000: the two indexes then differ in height) and reads it whole for each entry; the repo met this trap (`docs/benchmarks/payments.md:268-270`) | replaced by `(owner_organization_id) include (account_id)`: it cannot serve a condition on the file, so only the GiST index can |
| `private.ledger_entry_guard` (`20261127090000_set_off_bars.sql:496`) | the plan kept from a one-entry post on an empty ledger reads the whole ledger for each reversal, 4,217 entries, in two of its statements, one of them already a keyed lateral: without `enable_seqscan = off` a table of one page is read whole, and the plan stays. 10,500 reversals: 17.4 s of 26.6 s | each looked-up row by its key alone in a lateral (`offset 0`), other conditions outside, `enable_seqscan = off`. **Not** `enable_nestloop = off`: a one-entry post would read the whole ledger |
| `private.ledger_posting_guard` (CF:1929). **Read wrong** | the plan a small post leaves is a hash join, not a nested loop: it reads the whole of `ledger_entry` and `ledger_account` once a call, as a fresh plan does. It grows with the ledger, never with the set squared | the same change |
| `private.remitted_cover_check` (`20261122090000_remitted_reversals_covered.sql:687`) | runs its nested reads for every reversal, always 0 for an engine entry: 0.17 ms each | returns at once when the reversed entry is an accrual, a charge or a capitalisation (one keyed read) |
| `private.check_allocation_lines` (CF:2445), not in the first version. **Found** | at zero density, every receivable account and every posting for each line, 6,802 and 10,200 rows: an allocation run of 10,000 payments would not end. Known since M3a-3, whose reads test analysed the tables first | the item's accounts, then their postings, by their keys alone in laterals |
| every lateral above, in `ledger_post_set` and `check_allocation_lines`. **Found by the review** | a table counted at two or three rows on the pages it keeps (one row more than « zero density »; autovacuum leaves it: `organization` at 73 pages for 3 rows on a stack): an index is priced at its pages over its rows, so one probe costs half of it, and the table is read whole for each entry: every ownership period, every organization, every posting | `enable_seqscan = off` on both, as on the guards |
| `ledger_post_set`, `ledger_post`, `ledger_reverse`, `post_opening_balances`. **Found by the review** | PostgreSQL's own check of a foreign key keeps its plan from the sixth run on, made under the settings of the function that inserts. After six small reversals on a ledger of one page, that of `ledger_entry_reverses_entry_id_fkey` read the whole ledger for each reversal of the next set: 10,500 reversals @@FKBEFORE@@ | `enable_seqscan = off` on the four functions that write to the ledger: any of them may plan the check first. @@FKAFTER@@ |

**Read wrong, too:** « vacuumed empty » alone is no trap. When the vacuum gives the pages back (`relpages = 0`), the planner
estimates from the row width, and only a plan kept from a small post hurts. The trap needs the pages kept.

**Known and left.** PostgreSQL's own check of `ledger_account_claim_fk` (a new receivable account names its file by five columns)
takes the portfolio's index when `account` is at zero density: half the portfolio read per new account. The query is
PostgreSQL's, no function here writes it. The files are analysed minutes after a boarding, long before their first close.

Every other key-only lateral of the slice is checked for a second index that holds its key in a later column (step 1: §13 lists
the functions swept). Signatures, grants, request hashes, messages and SQLSTATEs do not change; the one new refusal is I6's,
for direct payments.

### 4.2 Tables (schema `private`, RLS on, all rights revoked, `select` to `service_role`)

- `engine_run(id pk, organization_id, as_of, engine_version, files, entries, reversals, planned_at)`: one per computed chunk
  that has something to post. Insert-only.
- `engine_plan(run_id, account_id, organization_id, batch, base_run_id, plan jsonb, after jsonb, planned_at, outcome, detail,
  done_at)`, key `(run_id, account_id)`, index `(run_id, batch)`, **unique** `(account_id) where outcome is null` (one open plan per
  file), index `(organization_id, planned_at) where outcome is null`, index `(planned_at)` for the purge. **No foreign key to
  `public.account`**: it would lock the file's row until the job commits (ES:159-161). `plan` holds the reversals and the entries
  with their lines and parts; `after` holds the card's booked figures and what `engine_state` gets. The plan never changes: a
  trigger lets only `batch`, `outcome`, `detail`, `done_at` move, while `outcome` is null. `outcome`: `posted`, `superseded`,
  `closed`, `refused`. The nightly deletes rows older than 30 days, finished or not.
- `accrual_segment(entry_id → ledger_entry, seg_no, organization_id, account_id, claim_item_id, component, kind, rule_id, seg_from,
  seg_to, posted_from, posted_to, due_on, seq, base_minor, rate_micro, rate_rows text[], day_count, basis, days, amount_minor,
  cum_minor, kept, carried_from → ledger_entry, refs text[])`, key `(entry_id, seg_no)`. `kind` = `interest` (base, rate, days, both
  ranges) or `schedule` (`due_on`, `seq`, nothing else), by a check. `seg_to` is null while the segment still runs at the entry's
  date: the replay cuts it at T, so its end would change every day. `amount_minor` > 0; a part worth 0,00 waits for the next
  one, whose `posted_from` goes back to it. Append-only, `ALWAYS`.
- `engine_state` gains `posted_entries integer`, `posted_minor bigint`, `posted_digest text`: the number of live engine entries,
  what they sum to on 1100, and the sha256 of their idempotency keys in order. Keys are unique and entries never change, so the
  digest names exact lines at exact dates: an entry moved to another date with the same total is found. M3c-1 writes
  these, `posted_through`, `last_run_id` and `last_inputs_hash`, and never `status` nor `status_reasons`, which belong to the holds.
- `engine_close(organization_id, month, on_statements, closed_at)`, key `(organization_id, month)`, append-only (PR 2).
- `public.account_engine_summary` gains `posted_through date` and the status `review_pending`. `posted_through` = the last posting date
  the engine entries were brought to by §2.2, whatever the split of the payments: null while a plan waits, or when nothing was
  ever posted. The constraint on figures also refuses them when `frozen_from` is set.

**One status, in this order:** `blocked`, `hors_calcul`, `review_pending`, `provisional`, `ok` (today `STATES`, `jobs/engine.py:57`, has
three). Every reason is kept in `reasons`. So a paid file with a judgment stays `hors_calcul` and shows no figure, and a file under
review with a missing rate keeps « provisoire » and its date among its reasons. `final` keeps its definition, so a file under
review is never final.

### 4.3 Walls

`private.ledger_engine_faults` (CF:1717), two more faults: the version is active (§3); a `late_penalty` accrual needs the item's due
date (CF:1830 lets a null pass).

`private.accrual_segment_guard()`, statement trigger, `ALWAYS`, `LG010`. Events read by `(account_id, event_date)`, live only, of the
item or of the file:
- from a `surendettement_admissible` date, no day (C. conso L722-14) and no instalment due (OQ-57's default: the text does not
  name instalments);
- from a `collective_proceeding_opened` date, none either (C. com. L622-28), but a line the engine keeps (`kept`), on a
  `professional_credit` file, for a sauvegarde or a redressement. « A loan of a year or more » stays the engine's check;
- inside a `judicial_delay` `[from, to]`, no `interest` part but `legal_interest` (C. civ. 1343-5 al. 4, OQ-59's default). Schedule
  interest passes (COMPLIANCE INT-12);
- **the only other exception, a carried part:** `carried_from` names an entry reversed by now, whose part has the same item,
  component, rule and days and at least this amount. It is interest a payment took, or another item's line carried on.

`ledger_entry_accrual_segments`, constraint trigger on `ledger_entry`, `ALWAYS`, deferred, `when (new.entry_type = 'accrual')`: its
parts exist and sum to its 1100 lines per receivable. Added to `private.ledger_check_now` (`20261127090000:584`).
`ledger_post_set` returns the entry ids only at its end, so the parts cannot be checked earlier.

`private.engine_dirty_after_entries` (ES:325) also skips a reversal whose target is an engine entry. Such a row cannot carry
`source_type = 'engine'` (CF:2116, CF:1357), so today each correction would mark its own file.

`public.request_refund` (`20261115090000_transfers_files.sql:2724`) refuses the reason `overpayment` while the file's summary carries
`payment_to_reallocate`. The reason `other`, with its motif, stays ops' decision.

### 4.4 Functions (definer, `search_path ''`, `enable_seqscan = off`, execute to `service_role` only)

The computation, in its last transaction, in this order:
- `private.engine_plan_supersede(p_files jsonb) returns uuid[]`: closes the open plan of each file computed (`superseded`), in file
  order, **whether or not a new plan follows**. A posting in hand on such a file is waited for. Then, in a new statement (READ
  COMMITTED: a new snapshot), it reads `engine_state.last_run_id`. A file whose value is no longer the one the computation read is
  returned, and marked again by `private.engine_summary_mark`: a new mark **and a message**. The caller leaves it out: no summary,
  no plan.
- `private.engine_summary_write` (ES:603): new fields, rows inserted in file order.
- `private.engine_plan_store(p_run jsonb, p_plans jsonb) returns integer`: writes the run and its rows, and sends one
  `{"type": "post", "organization_id", "run_id", "batch"}` per batch.

The posting:
- `private.engine_post_plan(p_run_id uuid, p_batch integer) returns jsonb`, in order:
  1. the allocation lock `payments:<servicer>`, as `payments.allocate` (`jobs/allocation.py:213`); then the batch's open plan rows
     `for update`, then the files `for key share`, each in file order. The lock first, so a wait for an allocation chunk (about
     10 s) holds no file: place a hold or record an event would else fail after 2 s;
  2. skip, with an outcome: a file closed or staged (`closed`); a file that has a mark waiting, or whose `engine_state.last_run_id`
     is not the plan's `base_run_id` (`superseded`). **Every file superseded here is marked again**, whatever test matched: at
     worst one computation too many. The last test stops a second worker, which computed before the first one posted, from
     posting the same interest twice;
  3. one `ledger_post_set` call: reversals (`engrev:<run>:<entry>`, with a reason), then entries by date
     (`eng:<run>:<account>:<seq>`), each with engine version, inputs hash, pack version, `source_type 'engine'` and, for a charge,
     its rule as `source_id`. The 3100 lines are summed per component. In row 8 an entry posted again keeps the metadata of the
     one it replaces;
  4. for the created entries only: the parts, `engine_state`, then the summary's `ledger_*`, `pending_minor` and `posted_through`
     (rows locked in file order before the update), and the outcome;
  5. `private.ledger_check_now()`: every deferred check fires here, inside the caller's savepoint, never at the commit where
     nothing could catch it.
- `private.engine_post_split(p_run_id uuid, p_batch integer, p_error text) returns integer`: after a refusal, locks the `engine_run`
  row, numbers new batches from the run's highest, and gives each half of the batch's files one and a message. A batch of one file
  becomes `refused`, and its card gets the reason `posting_refused`.
- `private.engine_close_months(p_organization_id uuid, p_today date) returns integer`: §2.5.
- `private.queue_engine_summary_nightly()` (ES:548), redefined: marks first, as today; then closes each servicer's months in its own
  exception block; then purges old plans in another. One servicer's failure (`is_business_day` raises outside its calendar) costs
  neither the others' close nor anyone's marks, and shows as `engine_close_late`. One transaction: the jobs see the closes with
  the marks.

**Why a computation and a posting that cross are safe.** Engine entries mark nothing, so each side checks the other, on the plan
row. The computation first: the plan is closed, the posting finds no open row and does nothing. The posting first: the
computation waits for its commit, finds `last_run_id` moved and queues itself again. Both take plan rows, then summary rows, in
file order, and the computation never takes the allocation lock: no deadlock.

### 4.5 Checks: `private.run_engine_checks(p_check_run_id uuid, p_organization_id uuid, p_today date)`

Called by `private.run_payment_checks` (`20261204090000_close_out_carried.sql:1386`) right after `run_remittance_checks` (:1948) and
before the counts of `v_summary` (:1949), else the new codes miss the summary.

| Code | Severity | Reads |
|---|---|---|
| `engine_ledger_drift` | anomalie | per file, the live engine entries (number, sum, digest) ≠ `engine_state`. **Every file** that has live engine entries or a digest, its pack active or not: an engine entry without an active version is always wrong. No row in `engine_state` = zero entries. One statement: a post committed between two reads would raise a false anomalie |
| `engine_posting_refused` | anomalie | the reason `posting_refused` of the summary, with the ledger's message. Each computation rewrites it, so it ends with its cause |
| `engine_correction_blocked` | alerte | `already_paid`, `payment_returned`, `interest_forfeited`, `posted_schedule_replaced`: files and amounts |
| `engine_allocation_to_recompute` | alerte | `allocation_restatement`, `payment_to_reallocate`: files and amounts |
| `engine_blocked`, `engine_hors_calcul`, `engine_provisional` | alerte | count by reason (`rate_missing` is design §9.6's « missing_rate »; `pack_version_to_activate` too) |
| `engine_backlog` | alerte | marks, or plans open on an open file, for more than an hour |
| `engine_close_late` | alerte | a month not closed after the fifth business day |

Only files whose pack is active count for the codes after the first two. In production no pack is active and no engine entry
exists, so « Contrôles » does not change.

The loader makes the drift test too, on the entries and the state read in one statement. A drifted file posts nothing: a drift
is never repaired in silence. The nightly replay does the rest of « engine = ledger » (R02): any other difference becomes a
plan.

### 4.6 Where the design and the ADR give way (for the ADR)

| Design or ADR | Here | Why |
|---|---|---|
| §9.1: an accrual at each charge's date | none | the €40 is a fixed amount, and a file of 200 invoices would post 22 596 accrual lines instead of 7 940 for the same totals (engine §3.2) |
| §9.1: no hors-calcul date | F added, but for a forfeiture | a payment after F would find interest missing (row 6) |
| §9.1: ownership boundaries and the servicing end | file blocked | the ledger credits the wrong owner, or refuses (row 11) |
| §9.1: the closure date | dropped | no fact carries it |
| §9.3, ADR-0015:389-394: lines compared | lines and parts | a line can stay equal with other days (§2.2) |
| §9.3: the target is posted | floored at what payments took | I6 refuses less; one paid cent must not keep the unpaid rest booked |
| ADR-0015:1261-1262, PROGRESS:740: the reading chosen at each posting date | one reading per run | row 9 |
| ADR-0015:5398-5400: the title's void with M3c-1 | later slice | §1 |
| §5.5: triggers set `dirty_from` and bump `fact_stamp` on `engine_state` | the insert-only log of ES:219, without a date | a mark must not wait (ADR-0015:488). A date would hide changes before it (§2.2). `dirty_from` and `fact_stamp` stay unused |
| §9.4: `engine_post_begin()` | none | `post_allocations` shows one function is enough (CF:2684) |
| §9.4 (2), ADR-0013:174: files, then the lock | the lock, then the files | as `payments.allocate`; no function locks a file `for update` and takes this lock (scanned, and now tested) |
| §5.4: four plan tables | one row per file, in jsonb | written once, read once, 50 000 rows instead of several hundred thousand |
| §9.4: chunks of 2 000 files | batches capped in entries and in lines, a file never cut | commands wait 2 s for the lock |
| §5.4: `public.engine_close` with its run | `private`, no run | no page reads it, and one close is posted by many runs |
| §9.4 (b): pre-checks in the posting function | the marks prove that nothing changed since the plan; the walls hold the rest | one place per rule |
| §9.6: the drift check compares the ledger with the engine | with what was posted | the nightly replay compares with the engine, and a difference it finds is corrected by a plan |
| §5.3, §9.4: `LG009` | `LG010` | ADR-0015:284 |
| §5.5: « triggers ignore engine entries » | true once §4.3 is in | CF:2116 |

## 5. Worker

### 5.1 Pure (`collectoo_worker.engine`)

- `replay.py`: a day's nettings not applied yet are taken from each payment's availability that day (`_future_low` starts from
  them); `Replay.pack_version_id`; the L313-3 days in `calendar_read`.
- `plan.py`: `_accrued` returns its parts, so entries and parts come from one computation. `target_entries` and `plan` keep their
  behaviour for M3c-2 and call the same code.
- `posting.py`, new: `dates(...)`; `engine_entries(replay, dates)`; `outside_stops(parts, events)` (row 8: a part cut at the days of a
  stop, with §4.3's two exceptions, its amount from its own base and rate); `held(credits)` = H; `floor(target, live, held)`; `decide(replay | None, ledger, state,
  events) → Decision(plan | None, reasons with amounts)`. `decide` is one ordered list: closed file; drift; no active version;
  then step 1's table; the floor; the comparison. Then `split_differs` and `money_left` for §2.3.

### 5.2 Database side (`engine_db.py`)

Engine entries and their reversals stop blocking the file (`engine_db.py:622`). They are no fact; they come back as live entries
with their parts and keys; they stay in the ledger sums. An unknown type still blocks. The versions come from
`rule_pack_versions_used`, with their gaps. New reads, keyed: `engine_state` as **one row of its own** in the statement of the
entries (`union all`), never repeated on each posting line (8 000 of them on a large file); direct payments among the credits of a
receivable; the money left on the file's payments; the clients' mandate ends; the number of ownership periods; the closes;
whether a loan's table was replaced. A mandate's end marks no file today: the next nightly reads it and corrects what was
booked after it.

### 5.3 Jobs (`jobs/engine.py`, queue `engine`)

`summarize` calls `decide` for each file, also for those without a replay (row 8). Its last transaction runs §4.4's three calls.
The figures of a `review_pending` file are shown, as for a provisional one; those of a `blocked` or `hors_calcul` file are not.

**No double count:** « Calculé » is the replay from the openings, never « ledger + live ». « Couru depuis » = calculé − comptabilisé.
On a posting date this difference is minus the amount that waits (§2.2). On another day the interest run since is
set off against it: the chip gives the amount that waits, the line gives the net.

Its two filters on waiting messages (`jobs/engine.py:243`, `:302`) gain `type = 'summary'`. Today it would delete a `post` message.

`post`: one posting run per servicer at a time (`pg_try_advisory_lock('engine-post:<org>')` on its own connection, as `summarize`);
not free, the message is sent again 2 s later. So a command never waits behind two batches. It calls `engine_post_plan` in a
savepoint. On an error that repeats (`LG`, `22`, `23`: `deterministic`, `jobs/payments.py:123-125`) it calls `engine_post_split` and
ends. Any other error is retried.

**Size of a batch:** at most 1 000 entries **and** 10 000 lines, whichever comes first; one file larger than that goes alone. Both
numbers are confirmed by step 1 of §8 (`docs/benchmarks/engine.md`, « M3c-1 step 1 »; the lock held from the post to the end of
the commit, draft parts and their checks included, load average 4,6 to 5,9 on 4 vCPU):

| Batch | Lock held, best / median |
|---|---|
| 1 000 accruals of 3 lines | 0,38 / 0,39 s, on a ledger of 50 000 files 0,40 / 0,41 s |
| 1 000 entries of a correction (reversals, then accruals) | 0,72 / 0,80 s, there 0,50 / 0,89 s |
| 10 000 lines in 50 entries | 0,57 / 0,61 s; reversals, on receivables of 31 postings, 0,93 / 0,94 s |
| 2 000 and 5 000 accruals | 0,68 / 0,76 s and 2,01 / 2,09 s |

1 000 entries stay under the 1,5 s of §7 with room for a loaded machine (1,8 s once, at a load of 7 to 9); larger batches would
gain nothing: 50 000 files close in 22,4 s by 1 000 and in 21,9 s by 5 000.

### 5.4 Retries and losses

- A handler is one transaction, so a plan is committed before the message that posts it can be read.
- A retried `post` finds the outcome set and does nothing. The keys are the second wall: same key, same lines, nothing new.
- A new run has a new id. So A→B→A posts again and never meets a reversed entry's key.
- A `post` message that dies loses nothing: `engine_backlog` shows the open plan, and the next nightly computes the file again,
  which closes that plan and stores a new one if needed. So the alert ends, and the queue needs no `on_dead`.

## 6. Screens (French)

| Page | Change |
|---|---|
| File, header (`dossiers/[id]/page.tsx:115`) and « À traiter » | « Solde du dossier » → « Solde comptabilisé » |
| File, note (`page.tsx:124`) | no active pack: unchanged. Active: « Les intérêts et indemnités sont comptabilisés à chaque paiement et à chaque fin de mois. Les jours écoulés depuis figurent en « Couru depuis ». » |
| « Solde et calcul » | column « Dont comptabilisé au JJ/MM/AAAA » (`posted_through`), shown for a blocked file too; « Comptabilisation en cours… » while a plan waits; « Couru depuis : X € »; below zero, « Comptabilisé en trop : X € (correction en attente) » |
| its chip and reasons | « Imputation à recalculer : N paiement(s) » ; « X € versés par le débiteur attendent leur imputation : ne pas rembourser » ; « Correction en attente : X € d'intérêts déjà payés » ; « Correction en attente : X € réglés par un paiement repris par la banque » ; « Déchéance du droit aux intérêts : X € déjà payés, à restituer ou à imputer sur le capital » ; « Nouveau tableau d'amortissement : intérêts comptabilisés sur l'ancien à vérifier » ; « Barème applicable à partir du JJ/MM/AAAA, pas encore activé : rien n'est comptabilisé au-delà » ; « Calcul bloqué : rien de nouveau n'est comptabilisé » ; « Comptabilisation refusée : le support est prévenu » ; « Changement de titulaire : comptabilisation suspendue » ; « Mandat du client terminé le JJ/MM/AAAA : rien n'est comptabilisé depuis » |
| `packNotice`, active and not final | « Barème … activé, calcul à revoir : ces montants sont indicatifs et ne sont pas un solde dû. » |
| « Conditions » | the version of `rule_pack_versions_used` in force today (§3) |
| Payment page, « Rembourser » | the refusal of §4.3: « Le calcul montre des intérêts non encore imputés : ce reste ne peut pas être remboursé comme trop-perçu. » |
| « Contrôles » (`apps/web/src/lib/payments/debits.ts`) | a label and a help text for each code of §4.5 |
| Client and debtor | nothing. RLS already lets a client member read his ledger; no client page shows it |

The code `schedule_replaced` keeps its own words (« … est à importer », `card.ts:228`): it means the opposite of row 16.

Screenshots, desktop and mobile: `m3c-file-calc-posted`, `m3c-file-calc-review`, `m3c-checks-engine`; the file page's older ones again.

## 7. Tests first

**Unit** (`test_engine_posting.py`): one named test per row of §2.4, to the cent, by hand; rows 7 and 8 also with a **direct**
payment. `test_a_charge_date_adds_no_accrual`; `test_schedule_interest_due_on_the_close_is_in_it`;
`test_a_part_worth_zero_waits_for_the_next`; `test_equal_cents_with_other_days_are_posted_again` (the 10,00 € of §2.2);
`test_a_superseded_rate_row_with_the_same_value_plans_nothing`; `test_a_line_reversed_for_one_item_carries_the_other`;
`test_a_floored_file_plans_nothing_twice`; `test_a_same_day_netting_is_reserved_from_the_payment`;
`test_engine_entries_hold_no_allocation`; the status order (a judgment with a payment; a missing rate with a payment); `ledger/model.py`'s
three types.

**Hypothesis** (`test_engine_posting_properties.py`, on `engine_strategies`), each with its oracle:

| Property | Oracle |
|---|---|
| I-E1: after any runs at T1 < … < Tn, Σ live entries to each p = `booked(p)`; without a floor, the target | a test-only ledger as a plain list, and each segment's `Fraction` summed day by day, then rounded once |
| run by run = from scratch, whatever facts, closes and readings came between, when no floor is left | the same facts posted once, from empty |
| unchanged inputs, or a new hash with equal lines and parts → no plan, on a floored file too | – |
| A→B→A: the first balances, no key used twice | the ledger after the first A |
| the parts of an entry sum to its lines; for a receivable without a floor, the parts of a segment follow each other and never overlap | a set of (segment, day) |
| no part that is not carried in a stop, but the two exceptions | the event list read again, day by day |
| no receivable goes below zero from its first payment on, **of any kind**: allocation, netting, direct payment, returned or not | running sums date by date, written naively over the whole list |
| the floor is the lowest: one cent less at the last date breaks the line above | same |
| a file without a replay loses exactly the days inside a stop | day by day, from base and rate |
| a same-day netting never leaves an item below zero | running sums |

**Golden**: every computable case (317 today) posted with a close each month: opening + corrections + cash + engine entries = the
replay's balances, at every p and at T. No new expected value. (Probe for this plan: with §2.1's dates and a close each month, no
accrual line of the 317 is negative.)

**pgTAP**: `057_engine_posting` (rights and RLS of each table; append-only; every trigger `ALWAYS`; part guard one day before, on and
after each of the three stops, its two exceptions, and a carried part accepted, then refused with another day, a higher amount or
an entry not reversed; accrual without parts refused at commit; version not active; no due date; no mark after an engine reversal;
I6 after a direct payment; same key with other lines `LG004`; the service role cannot call `ledger_post_set`; the refund refused;
no function of the catalogue both locks a file `for update` and reaches the `payments:` lock) and `058_engine_close` (gate with
camt.053 and CSV; gap; fifth business day over 1 May; two months late; two runs, one row; one servicer's close raises, the others
are closed and all files marked). **Suites that post engine entries today and turn red with §3 point 3:** `052`, `056_consumer_loan`
(:122-:130) and `worker/tests/test_calc_facts_reads_integration.py` (its own version of 2010-01-01). Each plants a validation, a dry run
and an activation, at the step that adds the fault; both test trees hold no fourth
suite that posts one today (searched for the three entry types); the search is repeated then.

**Integration** (`test_engine_posting_integration.py`, `test_engine_close_integration.py`):
- **AC « every seeded account »**: a claim policy, CGV, a payment on a third of the files and an activation are planted on the seeded
  B2B files (125, of which 15 closed). I-E1 at every p for the 110 open ones, nothing for the 15, nothing for the 125 rents (no pack);
- **AC10**, M2b and M2c with accruals in the ledger: row 2's file, the 5 000,00 allocated by the real job (155,05 `late_penalty`,
  40,00, 4 804,95 principal), then a remittance run: 4670, the commission per family, the statement; then the payment returned by
  the bank (I4, I6), and the closes after it;
- close run twice → one entry set; re-run → no run row; A→B→A by a dispute placed and lifted; a statement imported after the close;
- `test_two_workers_never_post_the_same_interest`: B computes, A posts, B posts; and both crossings of §4.4 with a fact that locks no
  file (a waiver), an empty new target and a chunk under 2 000: exactly one more `summary` message, the file computed again with no
  other mark and no nightly;
- a mark between compute and post skips the file, then posts the newer plan; a `summary` run keeps a waiting `post` message;
- one refused file among 40: 39 posted, one `refused`. Three causes: an `LG0xx`, a part sum that is wrong (deferred check), a broken
  column check. Two splits of one run at the same time; the worker killed after the store, and after the post before the archive;
- a `post` message sent to the dead-letter queue, then one nightly: no open plan, no alert. A refused plan whose cause is voided: no
  alert;
- a drift planted by the owner: a line added; an entry moved to another date with the same total; an entry on a file without an
  active pack. Found by the check, and the file posts nothing more. No false drift with a post committed during the check;
- row 3 through the real job: the reason, the money shown, the refund refused; « Désimputer » then « Imputer » (§2.3);
- identical before and after a close and a correction: the 4670 queue, receipts, notifications, runs and invoices;
- `account_balances(as_of, known_at)` before and after a closed month's correction; « autres sommes » with an unclassified amount.

**Reads** (`test_ledger_post_set_reads_integration.py`): accrual, reversal, capitalisation and allocation sets of 200 and 400 entries,
statistics frozen at zero density (`relpages > 0, reltuples = 0`) on the ledger tables, `account` and `claim_ownership_period` (with
many other servicers' periods), nothing analysed first. Rows read per entry, from executed plans, do not grow with the set nor with
the table. The same for `engine_post_plan`, the guards and the checks.

**Machine** (`test_engine_machine_integration.py`): events recorded and voided, terms, CGV, waiver, rate superseded, activation, closes,
late payments, returns, nettings, direct payments. After each step I-E1, I-E3, I2 to I12, nothing on a cost. No restatement (M3c-2).

**Scale** (`test_engine_posting_scale_integration.py`, on the nightly's world, moved to a shared helper; rates carried to today by
`engine_helpers.carried_to`, so no figure depends on the date):

| Run | Budget |
|---|---|
| Close of 50 000 B2B files, from the nightly's first statement to the last entry | 120 s (§17). Step 1 measured the posting: 50 000 accruals of 3 lines in 50 calls of 1 000, draft parts and their checks included, **22,4 s**. With the calculation (the nightly's own 26 to 37 s, `docs/benchmarks/engine.md`): **about 50 to 60 s**, before the plans' storage and the summaries, which nothing times yet. The first estimate (105 to 130 s) counted 0,57 s of fixed cost a call and 1,1 to 1,6 ms an entry; it is 0,43 ms, all included. **On a loaded machine it would miss:** the same posting took 28 and 33 s in two other runs, and 96 s in a fourth, at a load of 7,4 to 8,2, when the calculation takes 37 to 49 s too |
| The next nightly | nothing posted, 300 s |
| Lock held by one batch, 14 files of 200 invoices and 50 payments included | 1,5 s; if not, a smaller batch. Step 1: 0,61 s for 10 000 lines of accruals, 0,94 s for as many of reversals |
| Rate corrected two years back, 6 closes a file: 600 000 entries for 50 000 files | the design's 15 min (§15). Step 1 timed 2 000 files (24 000 entries of 3 lines, reversals and new accruals in the same calls): 10,0 and 10,8 s for 12 000 entries in calls of 1 000, 8,4 and 8,7 s in calls of 5 000. So **8 to 9 min for 600 000 entries**, 7 to 7,5 min with lever 3, before the calculation. It keeps the 15 min on a machine that is not loaded; in the loaded run 12 000 entries took 33 s, which is 27 min: **missed there**. 10 000 files in CI, at a fifth of it |
| 50 000 loans, close at nine readings | 300 s for the calculation, as the nightly; the posting measured and written, not promised |
| 50k allocation, receipts and payouts (`ledger_post_set` changes) | their own budgets, unchanged |

Where the estimates come from: `worker/tests/ledger_set_timing.py` (step 1), to be run again on a quiet machine; nothing in it
replays a file or stores a plan, so step 7 still decides.
Levers, each used only if the measure before it misses the budget:
1. two workers, so computing and posting overlap (each is serial per servicer);
2. the parts checked by one set-based statement in `engine_post_plan`, not entry by entry;
3. batches of 5 000 entries for a run started by the nightly, when no command waits.

If 120 s is still missed, the founder is told with the figure; the budget is never moved in silence.

CI `scale` and `scale-payouts` are dispatched on both branches. If `scale` passes 40 of its 45 minutes, the engine runs get their job.

**E2E** (`posting.spec.ts`, its own Playwright project, the last one, after `worker-steps`): on its own servicer it plants the
activation through `psql` on the local stack, imports a statement, waits for « Dont comptabilisé au … », voids a fact, sees the
correction, opens « Contrôles », removes the planted rows as §3 says, and checks that another servicer's card says « à valider ».

**Mutants worth planting:** `<` → `<=` on the accrual's day; the close dated the last day of M; charge dates put back; F left out, then
added for a forfeiture; T replaced by the last posting date; the reading chosen per p; `kept` ignored, then trusted on every regime;
the delay's last day free; `min(L, H)` replaced by L, then by H alone; direct payments, then reversed allocations, left out of H; H
read from today instead of the first credit; parts left out of the comparison; `carried_from` accepted without its checks; the
`base_run_id` test removed, on each side; the mark test removed; the message filter removed; a skipped file not marked again; the
last `ledger_check_now` removed; `created` ignored; the version test on any servicer; a gap version given to the replay; the
reversal marking its file; the fifth day counted in calendar days; `offset 0` removed from each lateral.

## 8. Build order: two PRs

The slice is over 2 000 lines in one piece. Cut after the write path: PR 1 posts at payments, charges and events, and stands alone.
Estimates are non-test lines, function bodies copied unchanged counted apart. Each PR starts from the merged base, with
`scripts/check-migration-order.sh` against `origin/main`.

**PR 1, M3c-1a « Write path »** (about 1 800 lines, 1 300 copied)
1. Reads tests red, then `20261214090000`. Every ledger suite green. Then a raw timing, with draft parts, of accrual sets of 500,
   1 000, 2 000 and 5 000 entries of 3 lines, one of 100 000 lines, and 2 000 files' reversals: **it fixes the size of a batch and the
   correction's budget before `20261214090100` is written**.
2. Engine: same-day netting, version used, L313-3 days. Goldens unchanged; one new case for row 13.
3. `posting.py` with its units, properties and golden pass. No caller yet.
4. `20261214090100` with pgTAP 057; `052`, `056` and `test_calc_facts_reads_integration.py` plant their activation.
5. The loader maps engine entries; the version rule of §3, on the card and on « Conditions ».
6. The job stores and posts; the new codes worded on the card (`test_card_wiring` asks for them). Integration green, AC10 included.
7. First 50k posting, **a 50k close with planted close dates**, and the correction timed; levers if needed. Allocation and payouts
   again. Docs.

**PR 2, M3c-1b « Close, checks and screens »** (about 800 lines, 700 copied)
8. `20261215090000`, pgTAP 058, close dates in the loader, the close's integration tests.
9. `20261215090100`, the planted drifts found, labels.
10. Card, file page, payment page, E2E, screenshots.
11. Machine, scale budgets with the real close, docs, ADR.

## 9. Docs

- **ADR-0015**: one block (§0, §2.2, §3, §4.6). « Left open »: what is built is cleared; added: rows 3, 7 and 16's ways out, the
  forfeiture, the title's void with its slice.
- **ARCHITECTURE** §7: `:232` says accruals post « on demand (statement, payment, letter) »; documents never post. `:348` « post accruals to
  value date + allocation entries (one tx) »: true with M3c-2 only, at the booking date.
- **CALCULATION_RULES** `:85` « It posts nothing » and `:467` « M3-13 re-allocates earlier payments » (M3c-2 does).
- **COMPLIANCE** INT-04, INT-10, INT-11, INT-12: the part guard, row 8 and their pgTAP. The open question of §10 point 2.
- **DOMAIN**: `accrual_segment`, `engine_plan`, close, `review_pending`. **Design**: a pointer at §5.4, §5.5, §9.
- **ROADMAP** M3-13; the slice of row 16; and the go-live gate: M3c-2 merged, penalty invoices excluded from the packs, words for the
  engine components, matching, and two screen texts asked by the couplings reader (§2.4, §2.3, §5): « Appliquer l'avoir » says that
  the interest is computed again, and the accessories page says that penalties are paid before principal and what this does to a
  commission limited to some families.
- `docs/benchmarks/engine.md`. **PROGRESS**: the two « M3c-1 » items of « Next » closed, `:206` corrected.

## 10. Legal points left open, with their default

Quotes come from COMPLIANCE and design §3.1, from the couplings reader's reading on LibreJustice on 2026-12-31 (C. conso L722-14 since
2018-01-01; C. com. L622-28, C. civ. 1343-1, 1343-2 and 1343-5 since 2016-10-01; CPCE R124-5 since 2012-06-01, R124-6), and, for
point 2, from a reading for this version on 2026-12-31 (L622-28 read again too).

1. Interest after the end of the client's mandate. Default: not booked (row 10); the card still shows it, with the reason.
2. **An interest forfeiture.** [C. conso L341-8](https://librejustice.fr/norm/fr/code-de-la-consommation/l341-8/2026-11-19), version
   from 2016-07-01 to 2026-11-19: « … l'emprunteur n'est tenu qu'au seul remboursement du capital suivant l'échéancier prévu, ainsi que,
   le cas échéant, au paiement des intérêts dont le prêteur n'a pas été déchu. Les sommes déjà perçues par le prêteur au titre des
   intérêts, qui sont productives d'intérêts au taux de l'intérêt légal à compter du jour de leur versement, sont restituées par le
   prêteur ou imputées sur le capital restant dû. » From 2026-11-20 L341-8 is the overdraft's, and
   [L341-4](https://librejustice.fr/norm/fr/code-de-la-consommation/l341-4) says when a lender « est déchu du droit aux intérêts »
   (ADR-0015:4164-4165). Credits running on 2026-11-20 keep the earlier text (ord. 2025-880 art. 99 II).
   Default, the lowest claim: nothing new is booked, every unpaid engine amount of the loan is reversed, indemnity included, and what
   was paid waits (row 6). For counsel: total or partial; the indemnity; the legal interest owed on what was received (never
   computed here); the seller's own interest, which is no engine entry and stays; what replaces the old L341-8 for contracts
   from 2026-11-20.
3. Does the client get a message when interest is booked or corrected? R124-5 and R124-6 speak of payments only. Default: none.
4. Defaults kept, answers wanted before the gate opens: OQ-21, OQ-55, OQ-56, **OQ-57** (from which day an admissibility binds us, and
   instalments falling due after it), OQ-58, OQ-59, OQ-62, OQ-63, **OQ-64** (penalties for days before our mandate: row 1's first
   entry), **OQ-66** (telling the client, and a new receipt, when a split is computed again), OQ-67, OQ-68, **OQ-102** (a notice
   received before the sum is due).

## 11. Founder questions (each default is built)

D9 (booking at payments and month ends) and D10 (late facts corrected by reversal) of design §20 are still unanswered; their
defaults are what §2 builds.

1. **When can a pack be switched on for real files?** (a) Only after M3c-2, when a payment pays the interest run to its date first.
   (b) From M3c-1: a payment between two month ends would take principal too early, and a debtor who pays the exact amount of the
   day would be shown as still owing a few euros. Default a.
2. **A file whose calculation is blocked on one point** (for instance an acceleration we cannot confirm, or an input that went
   missing). (a) The books only go down: what is too high is corrected, nothing new is booked, and the interest of the missing input
   is taken back until it is there again. (b) What can be computed is booked all the same. Default a.
3. **A client's mandate ends.** (a) No interest is booked from that day. (b) It goes on until the file is handed back. Default a.
4. **A payment with two bank dates.** Your question 25 gives the lower claim of the day, so the date used can change from one
   night to the next. (a) The books follow each night. (b) The books keep the first choice until the next month end. Default a:
   books and card always agree.

Not asked, decided here: before M3c-2 a paid file still gets its interest booked and says « Imputation à recalculer » (no real file is
concerned while 1 is a); the slice is built in two PRs (§8).

## 12. Critique findings and where they are fixed

Each finding was checked in the export. « Reproduced » = computed again for this version with the export's engine.

| Finding | Where |
|---|---|
| **Money and law** | |
| ML-1 A file set aside kept all its interest | §2.2 step 2, row 7. Reproduced: 266,81 booked, 124,04 lawful, 111,76 reversed, 31,01 waits; waiver 155,05; late payment 30,77, gone on 01/10. The chip is now the whole excess. No allocation hold is needed: what stays booked is what was paid. Two exceptions, both said on the card: a charge kept whole, and a payment returned since (row 7) |
| ML-2 « Totals are right » was false | §2.3, row 3 (reproduced: 36,17, then 37,79), reason, refund refused in §4.3, founder question 1. The way out is M3c-2 |
| ML-3 I6 does not see direct payments | §2.2 (H), §4.1 (I6 widened), property and pgTAP in §7 |
| ML-4 Interest forfeiture | row 6, §2.1, §10 point 2 (texts read on 2026-12-31), example computed on a consumer loan |
| ML-5 A blocked file kept interest after a stop | row 8, `outside_stops` in §5.1. Its limit with `legal_date_missing` is written there |
| ML-6 A later effective date nobody activated | §3 points 1 and 2 (reproduced). One part refuted: « identical rules under two dates » cannot happen, the effective date is in the hash (`packs.py:696-708`) |
| ML-7 No order between statuses | §4.2 « One status », tests in §7 |
| ML-8 Row 16 said the card shows a figure | row 15: the books only go down; founder question 2 |
| ML-9 A payment returned by the bank | row 7 (`payment_returned`) and « Who frees the files »; the remedy is M3c-2's, in « Left open » |
| ML-10 Open questions left out | §10 point 4, row 1, §4.3 (OQ-57 beside L722-14) |
| ML-11 Table replaced | row 16 (per instalment, reproduced), code `posted_schedule_replaced`, §6, its own later slice |
| ML-12 Equal cents, other days | §2.2 step 3, `carried_from`, unit test |
| ML-13 A date moved in the ledger | §4.2 (`posted_digest`), §4.5, §7 |
| **Database** | |
| DB-1 The marks kept woke no job | §4.4 `engine_plan_supersede` and step 2: always a mark and a message; test in §7 |
| DB-2 Refusals that never reached the split | §4.4 step 5, §5.3 (`deterministic`), three causes tested |
| DB-3 Direct payments | as ML-3. The second wall is I6 itself, not a check in `engine_post_plan`: one place per rule |
| DB-4 The 2 minutes had no margin | §7 Scale (estimate and levers), §8 steps 1 and 7 |
| DB-5 A cap on entries does not bound the lock | §5.3: lines too, and one posting run at a time |
| DB-6 The correction's budget | §4.1 `remitted_cover_check`, §7 Scale, §8 step 1 |
| DB-7 The owner index | §4.1, §7 Reads |
| DB-8 Alerts that never end | §4.2 (one open plan per file, purge index), §4.4 `engine_plan_supersede`, §4.5 |
| DB-9 Files locked while waiting | §4.4 step 1, §4.2 (no foreign key), pgTAP 057 |
| DB-10 Order of the summary rows | §4.4: plan rows first, then summary rows, in file order on both sides |
| DB-11 One failure undid the nightly | §4.4 `queue_engine_summary_nightly`, pgTAP 058 |
| DB-12 Numbers of new batches | §4.4 `engine_post_split`, §7 |
| DB-13 Caller, snapshot, repeated state | §4.5, §5.2 |
| DB-14 More suites break, clean-up | §3 Tests, §7 pgTAP and E2E, §8 step 4 |
| **Completeness** | |
| CB-01 Equal lines, other days | as ML-12; `seg_to` defined in §4.2; §4.6 |
| CB-02 Fallback to a version not active | §3 points 1 and 2 |
| CB-03 Kept marks | as DB-1 |
| CB-04 Refusal at the commit | as DB-2 |
| CB-05 A dead message's plan | closed by the next computation, not by the nightly. The fear of a deadlock is answered by the order of §4.4: plan rows before summary rows, on both sides |
| CB-06 Suites that turn red | §3 point 3 (rank), §7 pgTAP, §8 step 4 |
| CB-07 Drift only on active packs | §4.5, first row; §4.6 |
| CB-08 « Conditions » read another version | §3 point 1, §4 (`account_calc_card` in PR 1), §6 |
| CB-09 AC10 had no test | §7 Integration |
| CB-10 Clean-up of the planted rows | §3 Tests |
| CB-11 Order of statuses, `posted_through` | §4.2 |
| CB-12 Departures not listed | §4.6 (boundaries, reading, title), §1 « Void of a title », rows 9 and 14 (why a missing input reverses), founder question 2 |
| CB-13 Ids that exist nowhere | §1 table and « Requirement ids » |
| CB-14 Two screen texts | **deferred** to the go-live gate (§9): they describe a commission and an interest that no real file has before M3c-2. ARCHITECTURE:348 is in §9 |
| CB-15 Over-building | `posted_as_of` dropped; questions 2 and 5 of the first version are notes (§11); one list of migrations (§4) |

## 13. As built

### Step 1 (2026-12-31): the ledger's sets read by key

Branch `claude/m3c-1a-ledger-reads`, one commit on the plan's. ADR-0015 « M3c-1 step 1 »; measures in
`docs/benchmarks/engine.md`, « M3c-1 step 1 ».

**Built.** `20261214090000_ledger_set_keyed_reads.sql` (§4.1, seven functions and an index, each body copied whole from its latest);
pgTAP `056a_ledger_set_keyed_reads` (45: the settings, the new refusal, and every clause of the three statement guards and of the
owner's choice; the 34 assertions on unchanged behaviour pass on the functions as they were too);
`worker/tests/test_ledger_post_set_reads_integration.py`; `worker/tests/ledger_set_timing.py`. `explain_helpers` now says which
function ran each logged statement (`caller`), so the reads are bounded function by function.

**Changed in this plan, and why.**
- §4.1: the report is reproduced, its cause is I6's grouping. Two readings of the code were wrong: the plan a small post leaves
  to `ledger_posting_guard` is linear in the ledger, not in the set squared; and a ledger « vacuumed empty » whose pages were given
  back is no trap for a fresh plan. Five rows are added, from the executed plans: I6's two dates, read again at each mention and
  for both sides, the joins of `ledger_post_set` with the files, items, payments, clients and entries, `ledger_account_guard`,
  `check_allocation_lines`, and the foreign key left.
- §5.3: the size of a batch keeps its two numbers, now with their measure.
- §7 « Scale »: the close's estimate falls from 105–130 s to 50–60 s against 120 s, so no lever is expected; the correction's
  from 11–22 min to 8–9 min against 15 min, before the calculation. Both budgets stand; both would be missed on a machine
  loaded as in the worst of the four runs.

**Swept for the same trap** (every function a set runs, found by the test's last case and the catalogue): `ledger_post_set_reversals`,
`ledger_engine_faults`, `receivable_low`, `engine_summary_mark`, `engine_dirty_after_entries`, `engine_dirty_after_money_out`,
`receipts_after_entry`, `ledger_posting_client_payable`, `client_payable_check`, `barred_settlement_check`, `remitted_cover_fact`,
`remitted_cover_held`: keyed in the four states, or no stored table read. `check_allocation_lines` was not: fixed
(§4.1). `ledger_post`, one entry a call, still reads the ledger accounts whole at zero density: left, no set runs it.
**Indexes with a lateral's key in a later column**, read from the catalogue for every table a set reads: the owner index (replaced),
and two whose tables only money going back or out reads, left as they are: `private.unplanned_paid_item`'s primary key (booking,
entry), for `remitted_cover_fact`'s read by entry (the reversal of a payment; a row per item of an unplanned payout), and
`account_party`'s (file, party), for `engine_mark_pending_files` (its own reads test bounds it).

**What steps 4 to 7 must know.**
- A lateral on the key alone is not enough in a function that keeps its plan: a table of one page is read whole, and the plan
  stays. `enable_seqscan = off` goes with it (as §4.4 already asks of the posting functions).
- In a batch of 1 000 accruals the parts take 0,02 s to write, their stop guard included, and 0,03 to 0,05 s to check entry by
  entry with the ledger's own checks: lever 2 is worth about 0,03 s a call, 1,5 s a close.
- An accrual costs 0,4 ms, a correction 0,7 to 0,9 ms an entry: a reversal runs I6, which reads the whole history of each
  receivable twice. The history grows with every close and payment, so the correction of an old, large file is what holds the
  lock longest: time it on the plan's 14 files (200 invoices, 50 payments, 36 closes) in step 7.
- The first close opens the files' ledger accounts: 23,1 s for 50 000 files, 21,9 s once they exist.
- **The first lever, if one is needed:** the format of the idempotency keys, `^[A-Za-z0-9:._#-]{8,200}$`, costs 0,05 ms a check
  (0,15 on the loaded machine) for a key of 85 characters, as the engine's are (the timing script's have 55: 0,04), and an
  entry's key is checked twice, by `ledger_post_set` and by the table. `length(key) between 8 and 200 and key !~
  '[^A-Za-z0-9:._#-]'` says the same for 0,001 ms. Worth 0,1 ms of an entry's 0,4: 5 s of a close, 1 min of a correction. Not
  taken here: no budget is missed unloaded, and it changes a constraint of the ledger.
- `test_ledger_post_set_reads_integration.py` names every function a set may run: the trigger `ledger_entry_accrual_segments` and
  the parts' guard of `20261214090100` must be added to its list, and `accrual_segment` to `ledger_set_helpers.STORED`.
- I6 now protects the direct payments of §2.2's floor: the second wall asked by DB-3.
