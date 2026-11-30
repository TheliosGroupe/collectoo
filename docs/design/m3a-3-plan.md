# M3a-3 « Facts and ledger vocabulary » — plan (ROADMAP M3-04 data, M3-05 ledger)

Design: `docs/design/m3-calculation.md` §3 (§3.1 texts, §3.2, §3.3 guards), §4, §5.2–§5.4, §9.4 (the vocabulary and
guards only), §13 (facts and the mandate section), §14.4, §15, §17 row M3a-3, §18, §20 (pending: the defaults are
built). ADR-0005, ADR-0012, ADR-0013 (I4, I6, the allocation lock, `ledger_post_set`), ADR-0015. Base: `m3a-3` at
5edcda3 (= `main` 45ee4db + M3a-2, PR #56, treated as frozen). **One migration**, `20261207090000_calc_facts.sql`,
sorting after M3a-2's `20261206090000`. Nothing posts an engine entry in this slice: the engine comes with M3a-4,
posting with M3c-1. This slice builds the facts the engine will read and the walls its postings will meet.

## 0. Deviations from the design, decided here (each in ADR-0015 « Facts and ledger vocabulary »)

1. **The engine guard is `LG010`, not `LG009`.** M2c-7a (PR #45, after the design) took `LG009` for the remitted
   reversal cover (`RemittedReversalUncoveredError`). `LG010` ↦ Python `EngineGuardError`.
2. **Dirty marking (§5.5) stays with M3c-1**, as §17 lists « dirty triggers » there. Here `private.engine_state`
   exists and carries one status only: `blocked` / `legal_date_missing` (R11). Nothing reads `dirty_from` before
   the first recompute, which replays every file from its servicing start anyway.
3. **Stop intervals (§3.3 #6) are guarded in the database for charges only.** An `accrual` dated p covers the days
   before p (§9.1), so its date says nothing about the days it holds; the guard on accruals needs the
   `accrual_segment` rows (M3c-1) and is written there. Charges are dated at their trigger: refused on or after an
   admissibility or an opening, and inside a 1343-5 delay.
4. **`place_account_hold` gains two parameters with defaults** (`p_legal_date`, `p_event_details`), so it is dropped
   and re-created (a signature change cannot be `create or replace`), its grants restated. Every existing call (six
   arguments) still works: for a surendettement or collective-proceeding hold without the legal date the hold is
   placed (its protective effect is never delayed) and the file is `blocked: legal_date_missing` until ops give the
   date (`record_hold_legal_date`), exactly as a legacy hold (R11).
5. **The CGV are evidenced by a client document of kind `mandate_document`** (the mandate or an annex). A
   dedicated document kind would redefine the upload command, the storage read rule and the money-scope policy:
   founder question 3.
6. **Adjustments may lower an engine component but never raise one.** Direct payments post `adjustment` entries
   that credit whatever the waterfall chose (M2b-6), so credits must pass; a debit of an engine component outside
   `accrual` / `charge` / `capitalisation` / `reversal` is `LG010`. Not a legal rule: the engineering rule « every
   amount comes from the ledger and the calculation engine » (CLAUDE.md), so no hand-typed interest can bypass the
   guards below.

## 1. Facts per file (§5.2; `public`, RLS, append-only by ALWAYS triggers, change log)

Every fact table: tenant columns copied from the account (never trusted from the caller) and a composite foreign
key to it; `recorded_at` forced to the transaction's time and `recorded_by` to `auth.uid()`; `ENABLE ALWAYS`
triggers refusing UPDATE, DELETE and TRUNCATE; `private.log_change()` after insert; RLS read by
`private.readable_portfolio_ids()` (the portfolio's staff at aal2 and the client's members; client-level rows by the
servicer's staff and the client's members); no write privilege for `anon`, `authenticated` or `service_role` (the
commands and the confirmation job are definer functions). The account must be confirmed (not `staged`).

| Table | Columns (beyond the tenant ones) | Rules |
|---|---|---|
| `account_event` | `claim_item_id` null, `kind` (the 14 of §5.2), `event_date`, `details` (schema per kind, `private.account_event_details_ok`), `evidence_document_id`, `source` tape\|ops\|client\|system, `boarding_batch_id`, `source_row_ref`, `voids_event_id` (unique), `account_hold_id` (unique), `reason` | evidence: a document of the client (and of the file when it names one), or a tape (batch + row); a void names a live event of the same file, of the same kind and date, with a reason; `formal_notice`: `event_date` = `received_on` when known, else `sent_on`; `acceleration.notice_event_id`, when given, is a live `formal_notice` of the file dated on or before it (Cass. 1re civ. 3 juin 2015, §3.1); `judicial_delay`: `event_date` = `from`; no date after today (Paris) |
| `contract_terms` | `claim_item_id` null, `terms` (terms-1, `private.contract_terms_ok`; Python twin `engine.terms`, parity test), evidence, `source`, batch + row, `supersedes_id` (unique), `reason` | one root per (file, item); a correction supersedes the current row, with a reason; never time-sliced |
| `creditor_terms` | client, `portfolio_id` null, `applies_to_invoices_issued_from`, `penalty_clause` cgv_rate\|no_clause\|unknown, `cgv_rate_percent numeric(9,6)` (only with cgv_rate), evidence (required but for `unknown`; a `mandate_document` of the client), `supersedes_id`, `reason` | one root per (client, portfolio, date); never re-rates an earlier invoice (the engine reads it by issue date) |
| `claim_policy` | client, `mandate_id`, `portfolio_id` / `account_id` / `claim_item_id` null (the scope), `version`, `effective_from`, `claimed_components text[]` (engine components only), `pre_cutoff`, `waiver_scope` null\|from_date\|from_origin, `mandate_clause_ref`, evidence (a `mandate_document`), `reason` | versions 1, 2, … per scope; `effective_from` ≥ today (prospective) except a waiver from origin, which only lowers: its components ⊆ every earlier version's of the scope, dated from the scope's first version (R124-3 1°, §3.1; D3) |
| `enforceable_title` | `kind` judgment\|injonction_de_payer\|notarial_deed, `decision_date`, `enforceable_on` (≥ decision), `basis`, evidence (required) | the cost guard reads it (CPCE L111-8) |
| `schedule_line` | `claim_item_id`, `seq`, `due_date`, `capital_minor`, `interest_minor`, `insurance_minor`, `crd_after_minor` (all ≥ 0), `source` imported\|rebuilt, `schedule_version`, `boarding_batch_id` | immutable; no writer yet (M3b-3 imports and rebuilds) |
| `party.public_body` | boolean null | `set_party_public_body` (ops, compare and set); the INSEE mapping waits for a read text (founder question 4) |

## 2. Commands with evidence (§5: definer, aal2, idempotency key + request hash, compare and set, `lock_timeout` 2 s)

| Command | Who | Compare and set |
|---|---|---|
| `record_account_event(key, account, kind, date, details, evidence, reason, expected_last_event)` | admin, ops manager | the file's latest event id the page showed. Refuses `surendettement_admissible` and `collective_proceeding_opened`: they come with their hold (§3), so a legal stop never exists without the hold that blocks allocation (L722-5, L622-7) |
| `void_account_event(key, event, reason)` | admin, ops manager | the event is live |
| `record_hold_legal_date(key, hold, date, details, evidence)` | admin, ops manager | the hold has no live event |
| `record_contract_terms(key, account, item, terms, evidence, supersedes, reason)` | admin, ops manager | `supersedes` = the current row shown (null: none) |
| `record_creditor_terms(key, client, portfolio, applies_from, clause, rate, evidence, supersedes, reason)` | admin | as above |
| `set_claim_policy(key, mandate, portfolio, account, item, components, pre_cutoff, waiver, effective_from, clause_ref, evidence, expected_version, reason)` | admin | the scope's latest version shown |
| `record_enforceable_title(key, account, kind, decision_date, enforceable_on, basis, evidence)` | admin, ops manager | — (append) |
| `set_party_public_body(key, party, value, expected, reason)` | admin, ops manager | the value shown |

## 3. Hold ↔ event, legacy holds (§2.2 #11, R11)

- `account_event.account_hold_id`: the event that gives a surendettement or collective-proceeding hold its legal
  date (`surendettement_admissible`; `collective_proceeding_opened {kind}`), one live event per hold.
- `public.place_account_hold` (dropped and re-created from `20261109150000_payment_matching.sql:807`, body copied,
  settings and grants restated): with `p_legal_date` the event is written in the same transaction, linked to the
  hold, with the hold's evidence; without it, the file is marked as below. The scope defaults stay (the engine
  ignores scopes, §3.4).
- `private.engine_state` (§5.4, all columns; only `status`/`status_reasons` written here): `legal_date_missing`
  lists the file's surendettement and collective-proceeding holds (active or lifted: lifting never resumes interest)
  without a live linked event; `status = 'blocked'` while it is not empty. Kept by statement-level triggers on
  `account_hold` (insert, update) and `account_event` (insert), so every path — command, test fixture, migration —
  keeps it true. **The migration** runs the same refresh over every such hold already recorded.

## 4. Ledger vocabulary and guards (§5.3, §3.3)

- `ledger_component`: the ten rows of §5.3 (family, sort, label, reference).
- `ledger_entry_type`: `accrual`, `charge`, `capitalisation`, books 1100/3100, no reason required.
- `private.component_regime(component, legal_regime, condition none|title_required)`: exactly
  `engine.packs.REGIME_WHITELIST` (parity test); the seller's opening components (principal, 3.10, 3.11, 3.12) are
  every regime's.
- `ledger_entry`: check `ledger_entry_engine_meta` — an engine type has `engine_version`, `inputs_hash`,
  `rule_pack_version_id`, `source_type = 'engine'` and an account.
- **`LG010`, entry level** (new `private.ledger_entry_engine_guard`, statement trigger, ALWAYS; reads only the new
  engine rows): the pack version belongs to the account's pack (`rule_pack_version.pack_code =
  account.rule_pack_code`); `capitalisation` refused for `consumer_credit_*` and `consumer_mortgage` (Cass. 1re civ.
  9 févr. 2012, §3.1) and on or after a live `collective_proceeding_opened` (L622-28 « … les intérêts échus de ces
  créances ne peuvent produire des intérêts. »); a `charge` dated on or after a live `surendettement_admissible`
  (L722-14 « … ne peuvent produire d'intérêts ou générer de pénalités de retard à compter de la date de
  recevabilité … ») or `collective_proceeding_opened` (L622-28 « … arrête le cours … de tous intérêts de retard et
  majorations … »; L641-3), or inside a live `judicial_delay` (C. civ. 1343-5 al. 4 « Les majorations d'intérêts ou
  les pénalités prévues en cas de retard ne sont pas encourues pendant le délai fixé par le juge. »).
- **`LG010`, line level** (`private.ledger_posting_guard`, redefined from `20261108180000_ledger_opening.sql:52`: its
  one join kept, now with a second aggregate whose expensive branch runs only for 1100 lines of an engine component,
  in a CASE):
  - whitelist (§3.3 #3): a non-opening entry's 1100 line on a component outside the account regime's rows (L312-38
    « Aucune indemnité ni aucuns frais autres que ceux mentionnés aux articles L. 312-39 et L. 312-40 … » for consumer
    credit; §5.3 for the others);
  - raised only by the engine (§0.6): a debit of an engine component only in `accrual`, `charge`, `capitalisation` or
    `reversal`;
  - shapes: `accrual` debits 1100 on a stream component (contractual, late, legal interest, late penalty) only;
    `charge` debits an indemnity or a cost only; `capitalisation`, per item, debits `capitalised_interest` once and
    credits other interest components, Σ1100 = 0;
  - cost components (§3.3 #4; CPCE L111-8 al. 1 and al. 2, L312-38 « frais taxables »): an enforceable title of
    the file enforceable on or before the entry, and the act as evidence (`source_id` = a document of the file; review
    round 1: not a title's own evidence, and for charges only — titles are not voided yet, ADR-0015 « Left open »);
  - the €40 (§3.3 #5): an EUR file (D441-5 « … est fixé à 40 euros. »); exactly 4 000 and at most once per item net
    of reversals (D441-5; CJUE C-370/21 pt 26 « … pour chaque paiement non effectué à l'échéance … »); not when a
    live opening is dated on or before the item's due date (L441-10 II « … ne peut invoquer le bénéfice de ces
    indemnités lorsque l'ouverture … interdit le paiement à son échéance … »); not while a dispute hold is active
    (C-370/21 pt 26 « … à moins que le débiteur ne soit pas responsable de ces retards », OQ-56 default); not when
    the current contract terms say the seller included it (one €40 per late item). The regime (B2B only) is the
    whitelist's.
- `ledger_post` already refuses every type but `adjustment` (pgTAP asserts it for the three engine types).
- **`ledger_post_set` with reversal rows** (`ledger_post_set_begin` redefined from
  `20261109090000_payments_ledger.sql:1281`: `_lps_entry` gains `reverses_entry_id`, `rule_pack_version_id`;
  `ledger_post_set` redefined from `20261204090000_close_out_carried.sql:2421`): a row of type `reversal` names the
  entry it reverses and gives no line; its lines are the reversed entry's, negated, on the same ledger accounts; its
  scope (account, client, payment) is the reversed entry's. Engine types are accepted with their account and
  metadata. Every entry with a 1100 line (engine entries, reversals) takes the allocation lock, as `ledger_reverse`
  does. The immediate checks then see the whole set (§9.4 d): a pgTAP test passes a restatement set (allocation
  reversed, accrual reversed and re-posted, allocation re-posted) and shows the same split into two calls refused.
- **`private.check_allocation_lines()`** (new; §9.4 c), extracted from `private.post_allocations` (redefined from
  `20261204090000_close_out_carried.sql:153`): reads `pg_temp._cal_line (ref, ord, account_id, effective_date,
  currency, claim_item_id, component, amount_minor)`; checks the items are the file's and the components exist
  (LG006), the currency is the file's (LG002), the date is not before the servicing start (LG006), then the item as
  a whole (LG007) and 1343-1 (LG006) — those two moved verbatim, same messages, same order. `post_allocations`
  fills the table from its plan where it ran the two blocks and calls it; its other checks stay where they were, so
  every refusal it made it still makes, with the same SQLSTATE and message.

## 5. Boarding targets (§5.2 « Boarding »)

- Civil files: `event.formal_notice.sent_on`, `event.formal_notice.received_on`, `event.acceleration.date` (dates),
  `terms.contract_rate_percent`, `terms.late_rate_percent` (rates: new target type `rate`, a decimal string). In
  `targets.yaml`, `targets.json` (the test that keeps them equal), and the mapping eval (new cases; it must stay ≥
  its threshold). Validation: a date in the future, a receipt before the sending, a rate outside 0–100 with more
  than 6 decimals are blocking.
- Staging writes one `account_fact` row per source row carrying any of them. Facts are written **at confirmation**
  (`private.board_tape_facts`, called by `private.complete_batch_confirmation`, redefined from
  `20261111120000_identities_terms.sql:1836`), when the accounts leave `staged` and the batch can no longer be undone
  by its hard delete (fact rows are append-only): `formal_notice` and `acceleration` events (`source = 'tape'`, the
  batch and the row as evidence: enough for no kind that adds a charge or late interest alone, §7.5, D8) and
  `contract_terms` (`source = 'tape'`). EU tapes' terms (3.14, 3.15, 3.17/3.18, 3.20) stay in `eba.t3_loan` until the
  loan packs read them (M3b-3, M3b-4).

## 6. Mandate « Accessoires réclamés » (§13; client page « Mandats et conditions financières »)

Per mandate, admin only: the current policy in words (« Accessoires réclamés selon le mandat, clause 4.2 : intérêts
de retard … ; non réclamés : … ») or « Aucun accessoire réclamé : principal et montants déclarés par le cédant
seulement »; a form with **one explicit choice per engine component (Réclamé / Non réclamé, none pre-selected,
each required)**, « Calcul avant la date de reprise » (from the legal start / from our cut-off), the clause, the
mandate document, the start date (tomorrow at the earliest); and « Taux des pénalités (CGV) »: the creditor terms
in force and a form (CGV rate / no clause / unknown, rate, invoices issued from, document). Screenshots
`m3-mandate-accessories` (mobile + desktop).

## 7. Tests (written first, each seen failing for its reason)

| Where | What |
|---|---|
| `supabase/tests/051_calc_facts.test.sql` | each fact table: RLS on, policies per role (servicer staff of the portfolio, client members, another servicer, another client, anon), no API write; append-only (UPDATE/DELETE/TRUNCATE refused, ALWAYS); change log written; each command at aal2 only (aal1, collector, client refused), idempotent (replay returns, reused key refused), compare and set (stale refused); evidence required; details schema per kind; void rules; acceleration's notice; terms-1 refusals; claim policy prospective, waiver only lowers; hold with date writes its linked event, hold without date blocks the file, `record_hold_legal_date` clears it, a void re-blocks; the legacy refresh on a hold inserted directly |
| `supabase/tests/052_engine_ledger.test.sql` | the ten components, three types, `component_regime` rows; `ledger_post` refuses the engine types; metadata required; another pack's version refused; whitelist per regime (consumer refused `late_penalty`; B2B refused `legal_interest`; B2C refused the €40); an adjustment raising an engine component refused, lowering accepted; capitalisation refused on consumer regimes and after an opening, accepted otherwise; shapes; €40: off EUR, ≠ 4 000, twice, opening on or before due date, dispute hold, seller included — each refused, the plain case accepted; cost without a title, with a later title, without the act refused, with both accepted; charge after admissibility / after an opening / inside a delay refused; I6 for an accrual's reversal under a live allocation (LG007); a restatement set in one `ledger_post_set` call passes, the same split refused; a reversal row's lines are the negation; ALWAYS on the new triggers |
| `worker/tests/test_check_allocation_lines_integration.py` | Hypothesis: random files (items with principal and interest openings, earlier allocations and reversals at random dates) and random line sets; `private.check_allocation_lines()` against the inline checks it replaced (taken from `20261204090000`'s body, run in a temporary function): the same accept / refuse, SQLSTATE and message |
| `worker/tests/test_calc_facts_integration.py` | `component_regime` = `REGIME_WHITELIST`, `ledger_component` = `COMPONENTS`; terms-1 SQL ↔ Python parity on generated documents; a civil tape with the new columns boards to confirmation and writes its events and terms (tape evidence), the 50k path unchanged when the columns are absent |
| `worker/tests/test_calc_facts_reads_integration.py` | under planted stale statistics, in rolled-back transactions: the LG010 guards per engine entry and per line, `ledger_post_set`'s reversal expansion per reversed entry, `check_allocation_lines` per line, the legal-date refresh per new row, `board_tape_facts` per staged fact — each table's reads bounded per unit |
| `worker/tests/test_boarding_targets.py` (existing `targets.json` test) and `make eval` | new targets in the registry and the UI file; new eval cases; accuracy ≥ threshold |
| `apps/web` | vitest for the policy and creditor-terms words and form parsing; E2E `mandate-accessories.spec.ts` (desktop + mobile) with the screenshots |

The 50k allocation (`test_allocation_scale_integration.py`) and boarding (`test_scale_integration.py`) tests are run
on fresh resets, as CI runs them, against their budgets; `scale-payouts` too (`ledger_post_set` changed).

## 8. Size

Estimated non-test lines: migration ≈ 2,400 (of which ≈ 900 whole-function copies: `ledger_post_set` 330,
`post_allocations` 330, `ledger_posting_guard`, `ledger_post_set_begin`, `place_account_hold`,
`complete_batch_confirmation`), worker ≈ 250, web ≈ 400, docs apart. **About 3,000, over the ~2,500 target.** If split:
**M3a-3a** facts, commands, hold ↔ event, legacy holds, boarding targets, the mandate section; **M3a-3b** the ledger
vocabulary, `LG010`, `ledger_post_set` with reversal rows, `check_allocation_lines()` (the only part touching timed
paths). Built as one slice, as asked.

## 9. Founder questions (defaults built)

1. **Legal-date-less holds.** A surendettement or collective-proceeding hold placed without its legal date (and
   every such hold recorded before this slice, lifted ones included) blocks the file's calculation until ops give
   the date. Default: as built; a hold placed by mistake keeps the file blocked until ops record the date or ask us
   to add « posée par erreur ».
2. **Adjustments never raise an engine amount** (§0.6). Default: as built.
3. **CGV as a mandate document** (§0.5). (b) a document kind « CGV ». Default: as built.
4. **`party.public_body`** is set by ops; the INSEE legal-category mapping (catégorie 7) waits for the text to be read
   and quoted. Default: ops only.
5. **Charges after a stop** (§0.3): a charge whose trigger was before an opening but dated at our servicing start
   after it is refused (conservative: claiming less is lawful). Default: as built.
6. *(Review round 1)* **Enforcement costs on a consumer loan** (COMPLIANCE OQ-100): out of the consumer-credit
   whitelists (L312-38 « … frais taxables … » only). Default: as built, until counsel answers.
7. *(Review round 1)* **A professional loan's acceleration without a notice** (OQ-101; §7.4 against Cass. 1re civ.
   3 juin 2015). Default: the M3b-3 pack requires the notice and its delay, as §7.5.

## 10. As built (2026-11-30)

Migration `20261207090000_calc_facts.sql` (2,586 lines, of which about 900 are the six redefinitions copied whole);
ADR-0015 « Facts and ledger vocabulary » records the decisions. Beyond the plan:

- **The fact tables reference `account (id)`**, not its tenant key: the reads test found the composite key's check
  planned on `account_client_idx` (a read of the client's files per inserted row, quadratic at a 50k confirmation); the
  tenant columns are the file's by an ALWAYS trigger anyway.
- **Voids and supersedes are probed through non-inlined functions** (`private.account_event_voided`,
  `private.contract_terms_superseded`): written as `not exists`, the planner made a merge anti-join over the whole of
  `account_event` per engine line under the planted statistics (240,000 rows for 60 lines). `contract_terms` gained an
  index on `account_id`.
- The engine pass, the reversal rows' expansion (`private.ledger_post_set_reversals`) and the allocation lines' scope
  (`private.allocation_lines_scope_check`) read by key with `enable_seqscan` off; `board_tape_facts` reads the batch's
  files once and joins its staged facts to them. *(Review round 1: as first built, an acceleration found its notice by a
  probe of `account_event` that `enable_seqscan` off did not keep off `account_event_batch_idx` — every notice of the
  batch per acceleration under empty statistics; it now names the notice by the id given to it in the same call and
  reads no `account_event` at all.)*
- Three mapping aliases were added to existing targets (`emprunteur`, `n de pret` / `numero de pret`, `n de facture`) so
  that the new eval cases' headers map; the eval is 182/182.
- The worker's ledger model knows the three engine entry types and their books (1100 / 3100: the chart-of-accounts
  parity test compares them); neither of its posting paths accepts them before the accrual pass (M3c-1).
- **Measured** (2026-11-30, this VM, each on a fresh reset, CI's logging settings): the 50k allocation 65.1 s (post
  9.4–11.0 s per 10k; budget 240 s; M2c-7f-1's last local figure 62.6 s); the 50k boarding 86 s (commit 21.3 s,
  confirmation job 26.1 s; budget 300 s; M3a-2: 89 s, 25.5 s, 24.7 s); scale-payouts 6 passed in 1,204 s (« Générer le
  fichier » for 5,000 payouts 3.16 s, earlier runs 2.83–3.84 s; the 5,000 RMT debits' job 12.0 s); the machine (seed 7)
  4 passed in 204 s.
- Size: about 3,400 non-test lines (migration 2,586, worker 270, web 530), over the ~2,500 target; the split of §8 stands.

## 11. Review round 1 (2026-11-30)

Fixed in the same migration (`20261207090000_calc_facts.sql`, this slice's own) and recorded in ADR-0015 « M3a-3 review
round 1 »: capitalised interest is always interest due (`private.ledger_entry_verify` redefined from
`20261203090000_close_out_fixes.sql:219`: I6 checks a capitalisation and keeps its credit from going below zero from its
date on; the engine pass refuses an over-capitalisation, `LG010`, 1343-2); the engine pass's capitalisation shape sums
each (entry, item) once (a window), the reversal rows' « named twice » check groups once, and `board_tape_facts` reads no
`account_event`; the €40 and penalties only once the invoice is late (L441-10 II); no engine entry on a file blocked for
its legal date; the cost's act is not the title, and the cost rule applies to charges only; consumer credit takes no
`enforcement_cost`; portfolio-scoped policies and CGV read through the portfolio; `place_account_hold`'s grants as
before; one refusal test per guard (53 mutants planted, 52 killed, one equivalent: ADR-0015).

Measured on this VM (rolled back, as postgres): one `ledger_post_set` of N capitalisations (each credited receivable's
balance probed, I6) 1.6 s / 3.3 s / 6.6 s for 4,000 / 8,000 / 16,000 (the review measured 4.4 s / 17 s / 96.9 s
before: quadratic); the expansion of N reversal rows 0.06 s / 0.12 s / 0.25 s (before: 0.99 s / 3.94 s / 16.8 s);
`board_tape_facts` on a 50,000-file tape with a notice, an acceleration and two rates per file 30.4 s, empty
`account_event` statistics (150,000 fact rows, about 10 s per 50,000-row insert: the per-row guards, the change log; the
review measured 83.6 s before, quadratic). The 50k boarding test boards an EU-template tape, which has no such facts.

Final runs of the round (2026-11-30, this VM): pgTAP on a fresh reset 60 files, 3,669 tests (051: 128, 052: 106); the db
job's integration step 401 passed (20 min); the machine (seed 7) 4 passed in 193 s; the 50k allocation 58.5 s (post
8.8–9.8 s per 10k; budget 240 s), the 50k boarding 82 s (commit 20.9 s, confirmation job 23.7 s; budget 300 s), each on a
fresh reset with CI's logging settings; scale-payouts 6 passed in 1,112 s (« Générer le fichier » for 5,000 payouts
2.77 s, the 5,000 RMT debits' job 11.9 s); the mapping eval 182/182.
