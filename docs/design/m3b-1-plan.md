# M3b-1 « B2B pack and live calculation » — plan (ROADMAP M3-08)

Design: `docs/design/m3-calculation.md` §3.1–§3.3, §5.4 (`account_engine_summary`), §6.5, §7 (§7.2 the B2B pack), §8,
§11.3, §13 (the file-page cards), §14.1, §15 (50k nightly ≤ 5 min), §17 row M3b-1, §20 (pending: the defaults are built).
ADR-0015 (all, « Left open » in particular); plans `m3a-1` … `m3a-4`. Base: `m3a-4` at 8986a10 (= `main` + M3a-4, PR #58).

Acceptance (§17): example 3 per D1 ✓; `no_clause` blocked until the ECB rate is known; the €40 rules; an event changes the
page within seconds (E2E); the 50k nightly ≤ 5 min; screenshots.

**Nothing is validated by this slice.** The pack lands TO VALIDATE (no `rule_pack_validation` row, `SIGNOFF.yaml` unsigned),
so it is activated for no servicer, so every figure the page shows reads « Calcul indicatif — barème à valider », never a
balance owed (§5 below). No ledger write: posting is M3c-1.

## 1. The pack: `worker/rule_packs/b2b_invoice.commercial_b2b/2019-04-26.r1.yaml`

Every reference re-read on LibreJustice on 2026-11-30, in the versions the pack encodes (`versions_read` on each; a
decision's one version is its date). The words the pack relies on:

| Rule | Text (version read) | Quoted |
|---|---|---|
| effective_from 2019-04-26, `coverage.first_late_day_from` 2019-04-26 | C. com. L441-10, versions 2019-04-26 → 2026-08-31, 2026-09-01 → 2026-12-31, from 2027-01-01 (II is word for word the same in the three) | its II (below). Earlier late days: hors calcul (the L441-6 version 2019-02-01 → 2019-04-25 is not read) |
| `applies_by: accrual_day` | Cass. com. 3 mars 2009, 07-16.527 | « … les pénalités de retard pour non paiement des factures sont dues de plein droit, sans rappel et sans avoir à être indiquées dans les conditions générales des contrats » |
| penalties start the day after the due date; `first_day_offset: 1` | L441-10 II | « … pénalités de retard exigibles le jour suivant la date de règlement figurant sur la facture … » |
| the rate (`by_input: creditor_terms.penalty_clause`) | L441-10 II | « Sauf disposition contraire qui ne peut toutefois fixer un taux inférieur à trois fois le taux d'intérêt légal, ce taux est égal au taux d'intérêt appliqué par la Banque centrale européenne à son opération de refinancement la plus récente majoré de 10 points de pourcentage. Dans ce cas, le taux applicable pendant le premier semestre de l'année concernée est le taux en vigueur au 1er janvier de l'année en question. Pour le second semestre de l'année concernée, il est le taux en vigueur au 1er juillet de l'année en question. » |
| no reminder needed; the €40 owed by « tout professionnel » | L441-10 II | « Les pénalités de retard sont exigibles sans qu'un rappel soit nécessaire. Tout professionnel en situation de retard de paiement est de plein droit débiteur, à l'égard du créancier, d'une indemnité forfaitaire pour frais de recouvrement, dont le montant est fixé par décret. » |
| the €40 only if paid after the due date | L441-10 II | « … le montant de l'indemnité forfaitaire pour frais de recouvrement due au créancier dans le cas où les sommes dues sont réglées après cette date. » |
| the €40's opening bar | L441-10 II | « Toutefois, le créancier ne peut invoquer le bénéfice de ces indemnités lorsque l'ouverture d'une procédure de sauvegarde, de redressement ou de liquidation judiciaire interdit le paiement à son échéance de la créance qui lui est due. » |
| 4 000 minor units, EUR | C. com. D441-5 (version from 2021-02-27) | « Le montant de l'indemnité forfaitaire pour frais de recouvrement prévue au II de l'article L. 441-10 est fixé à 40 euros. » |
| one €40 per late item; held while disputed (OQ-56 default) | CJUE 1er déc. 2022, C-370/21, pt 26 | « … est dû à un créancier qui a rempli ses obligations pour chaque paiement non effectué à l'échéance en rémunération d'une transaction commerciale, attestée dans une facture ou demande de paiement équivalente, … à moins que le débiteur ne soit pas responsable de ces retards » |
| — whatever the amount or the length of the delay | CJUE 1er oct. 2026, C-209/25, pt 27 (OQ-56 said « not read »: read now) | « … le montant forfaitaire minimal de 40 euros est dû au créancier qui a rempli ses obligations, pour chaque paiement non effectué à l'échéance … quel que soit le montant de la créance concernée par le retard de paiement ou la durée de ce retard » — nothing in it changes a rule; the abuse it admits is for the judge |
| stop at an opening (every interest stream) | C. com. L622-28 (from 2016-10-01); L641-3 (from 2019-05-24) for a liquidation | « Le jugement d'ouverture arrête le cours des intérêts légaux et conventionnels, ainsi que de tous intérêts de retard et majorations, … » · « Le jugement qui ouvre la liquidation judiciaire a les mêmes effets que ceux qui sont prévus … par la première phrase de l'article L. 622-28 … » |
| stop at an admissibility (an individual trader) | C. conso L722-14 (from 2018-01-01) | « Les créances figurant dans l'état d'endettement du débiteur dressé par la commission ne peuvent produire d'intérêts ou générer de pénalités de retard à compter de la date de recevabilité … » |
| suspended during a judge's delay | C. civ. 1343-5 al. 4 (from 2016-10-01) | « Les majorations d'intérêts ou les pénalités prévues en cas de retard ne sont pas encourues pendant le délai fixé par le juge. » |
| interest first | C. civ. 1343-1 (from 2016-10-01) | « Le paiement partiel s'impute d'abord sur les intérêts. » |
| prescription, 5 years, from the due date (indicative, OQ-67; review round 2: beside the one year of the sums due for an operator's electronic communications services, C. postes et comm. électr. L34-2, §12) | C. com. L110-4 I (from 2013-06-17); C. civ. 2224 (from 2008-06-19) | « Les obligations nées à l'occasion de leur commerce entre commerçants ou entre commerçants et non-commerçants se prescrivent par cinq ans … » · « Les actions personnelles ou mobilières se prescrivent par cinq ans à compter du jour où le titulaire d'un droit a connu ou aurait dû connaître les faits lui permettant de l'exercer. » |
| interrupted by an acknowledgement, a court claim | C. civ. 2240, 2241 (from 2008-06-19) | « La reconnaissance par le débiteur du droit de celui contre lequel il prescrivait interrompt le délai de prescription. » · « La demande en justice, même en référé, interrompt le délai de prescription ainsi que le délai de forclusion. » |
| hors calcul: a public buyer | Code de la commande publique R2192-31 (from 2019-04-01) | « … taux d'intérêt appliqué par la Banque centrale européenne à ses opérations principales de refinancement les plus récentes, en vigueur au premier jour du semestre … majoré de huit points de pourcentage. » (another regime, design §1) |
| hors calcul: a judgment | C. civ. 1231-7 al. 1 (from 2016-10-01) | « En toute matière, la condamnation à une indemnité emporte intérêts au taux légal même en l'absence de demande ou de disposition spéciale du jugement. » (the judgment's own interest, design D11) |

Shape (design §7.2 normalised to the vocabulary): `inputs` (`item.due_date` required — L441-10 I's default « trente jours
après la date de réception des marchandises » is not known, so blocked, never « issue + 30 »; `creditor_terms.penalty_clause`
required, values `cgv_rate | legal_rate_multiple | no_clause | unknown`; the rate or the multiple `required_if` its clause);
conventions D1/D2; one stream `penalties` (`late_penalty`, base `[principal]`, stops: opening, admissibility, judge's delay
`suspend`); one charge `flat_indemnity` (4 000 EUR, `per: claim_item`, `when: item_paid_or_open_after_due_date`, `at:
{anchor: item.due_date, offset_days: 1}`, `unless`: the opening bar and `seller_included`, `hold_while: dispute`,
`bears_interest: false`); `capitalisation: false` (OQ-55); `pre_cutoff` by claim policy; allocation `before_principal`,
overridable (OQ-7); prescription P5Y (review round 2: and C. postes et comm. électr. L34-2's P1Y from the due date for
the sums due for an operator's electronic communications services, §12); `hors_calcul_if` public body and judgment.

**The rate cases.** `cgv_rate`: the clause's rate, floor-checked (below 3 × legal: applied as written, noted, §2.2 #5,
OQ-54). `no_clause`: ECB at 1 January / 1 July + 10 points. `unknown`: the lower of the two. **New:**
`legal_rate_multiple` — a CGV clause « N × le taux d'intérêt légal » (example 3's « 3 × le taux légal »; M3a-4 founder
question 4): the legal rate of the creditor's category, per semester (OQ-54 default), × the clause's multiple, floor-checked
as `cgv_rate`. Encoding a clause's own words is not a rule of law; which legal rate the clause means is OQ-54's question,
answered by its default. Needs `creditor_terms.penalty_clause = 'legal_rate_multiple'` with `cgv_legal_multiple`
(migration, command, form) and the vocabulary's `times_term`.

`make rule-packs` writes its migration (`<ts>_rule_pack_b2b_invoice_commercial_b2b_20190426_r1.sql`). The M3a-2 test
« no pack ships » becomes « the one committed pack loads, is TO VALIDATE and has its migration ».

## 2. Validators, each with its named error and a failing fixture, before the pack is committed

| Code (new unless said) | Refuses | Text |
|---|---|---|
| `reference_missing` (widened, LR-6) | an `until`, `start` or `hors_calcul_if` entry without `ref` | design §7.1 |
| `versions_read_missing` (LR-6) | a reference without `versions_read` | design §7.1 « the article versions encoded » |
| `opening_stop_missing` (LR-5) | a computed interest stream (one with a `rate`) without a `collective_proceeding_opened` stop | L622-28 |
| `flat_indemnity_opening_bar` | a €40 charge without `unless: {event: collective_proceeding_opened, on_or_before: item.due_date, ref}` | L441-10 II « Toutefois … » |
| `flat_indemnity_seller_included` | a €40 charge without `unless: {seller_included: b2b_flat_indemnity}` | OQ-56; one €40 per late item |
| `flat_indemnity_dispute_hold` | a €40 charge without `hold_while: [{hold: dispute}]` | C-370/21 pt 26 « … à moins que le débiteur ne soit pas responsable … » |
| `statutory_constant` | for `commercial_b2b`: `first_day_offset` ≠ 1; the €40's `at.offset_days` ≠ 1; a prescription period ≠ P5Y (review round 2, §12: P5Y citing L110-4, or P1Y citing C. postes et comm. électr. L34-2 and from the due date) | L441-10 II « le jour suivant »; L110-4 I « par cinq ans »; C. postes et comm. électr. L34-2 al. 2 |
| `base_bears_no_interest` | a stream base naming a component a charge posts with `bears_interest: false` | the charge's own declaration (the €40 bears no penalty) |

The B2C, consumer and loan constants and bars (L218-2, R312-35, D312-16's L722-14 bar, L722-14 on every consumer stream,
the consumer late rate, the calendar year) stay with M3b-2 … M3b-4 (ADR « Left open », unchanged). Every fixture of M3a-2
gains `versions_read` and the refs the widened rule asks; each failing fixture still fails with exactly its error.

## 3. Engine (pure)

- **`inputs:` enforced** (MATH-LAW-2): a `required` input missing (or `required_if` met and missing) → the file is blocked
  (`input_missing`, the path; per item for `item.*`); a value outside `values` → blocked (`input_invalid`); outside
  `allowed` → hors calcul from the servicing start (`input_not_allowed`).
- **`times_term`** on an index rate (a creditor-terms multiple), exact in rationals; `floor_check`/`below_floor` allowed
  on an index rate.
- `CreditorTerms.legal_multiple`; `Rater.input('creditor_terms.cgv_legal_multiple')`.
- The harness reads an optional `expected.notes` (ENG-8): compared as a set when present.

## 4. Evidence (LAW-4 a) and golden check (ENG-7 part 1)

- Migration: from now on a `formal_notice`, `acceleration`, `judgment` or `judgment_enforceable` event, and an
  `enforceable_title`, needs a document **of the file** (`document.account_id` = the file); the hold's legal-date event
  keeps the hold's evidence (`account_hold_id` set); a void and a tape fact need none; client-level documents stay for
  `creditor_terms` and `claim_policy`. Existing rows untouched (forward-only).
- `golden check --base <ref>` (CI: `origin/main`): a migration **new against the base** that writes
  `rule_pack_validation` must render a signed entry whose cases are all present, VALIDATED by the signer and with their
  listed bytes (`signed_cases_incomplete`); older entries stay history.

## 5. The DB loader and `engine.summary` (no lock)

- **Loader** `collectoo_worker.engine_db` (I/O, outside the pure package): for up to 2,000 files at once, set-based
  reads — files (regime, currency, pack code, contract date, servicing start = first ownership day), items, the 1100
  postings (openings, credit notes and other non-engine entries → deltas; allocation entries → payments, a reversed one
  returned at its reversal's date; a direct payment's adjustment → a direct payment; nettings → deltas, principal-only
  facts, OQ-68), live and voided events, holds (dispute), current contract terms, the client's creditor terms by invoice
  issue date (two invoices under two versions → `creditor_terms_differ`, blocked), claim-policy versions (the most specific
  scope from its first version; an item scope → `claim_policy_item_scope`, blocked), owners (category `other` when the
  owner's billing identity is professional, M2c founder #13; else none → the legal rate is blocked), the debtor's
  `public_body`, `engine_state`'s `legal_date_missing` (blocked); the pack's versions from `private.rule_pack_version`
  (`Pack` rebuilt, its `compute_sha256` re-checked); rates from `public.rate_value`. Anything it cannot map (an engine entry,
  an unknown entry type on 1100) → `ledger_unsupported`, blocked: never a guess.
- **Table** `public.account_engine_summary` (design §5.4): one row per file — `as_of` (Paris today; « au JJ/MM » = the days
  before it), `status` (`ok | provisional | blocked | hors_calcul`), `reasons`, `notes`, `computable`, the engine's
  principal / interest / indemnity / other / total (null when not computable or hors calcul), the ledger's same five
  (« dont comptabilisé »), `pending_minor` (engine − ledger), the pack version used and its state (`to_validate |
  validated | active` for the servicer), **`final` = active and ok**, `inputs_hash`, `engine_version`, `stamp`,
  `computed_at`. RLS: the portfolio's staff read every row; the client's members read only `final` rows (none today).
  Written only by the worker through `private.write_engine_summary` (definer; service role). A rebuildable cache: no change
  log (its inputs carry theirs) — recorded in the ADR.
- **Dirty marking** `private.engine_summary_dirty(account_id pk, organization_id, stamp)`: statement triggers on
  `account_event`, `contract_terms`, `account_hold`, `ledger_entry` (non-engine entries with an account: openings,
  allocations, reversals, adjustments), `creditor_terms` and `claim_policy` (the files of the scope) bump the file's stamp
  (a sequence) and, when the servicer has no pending message (`private.engine_summary_pending`), send one `summary` message
  on the new queue `engine` (1 s delay: a burst is one message — the debounce).
- **Job** `engine.summary` (`collectoo_worker.jobs.engine`): deletes its servicer's pending marker in its own short
  autocommit statement, reads up to 2,000 dirty files with their stamps, loads, replays through today, upserts each
  summary only over an older stamp, deletes the dirty rows whose stamp it read (a file changed meanwhile keeps its row and
  is computed again), and queues the next chunk if any is left. It takes no lock but its own rows' (never the allocation
  lock, never a file's); a command touching the same file waits at most for the job's final statement (milliseconds).
  Idempotent: a replayed message recomputes the same figures.
- **Nightly** (pg_cron `engine-summary-nightly`, 02:13 UTC): every confirmed file of every servicer marked dirty in one
  statement, one message each. Measured on 50k B2B files (§8).
- The worker's entry point gains the `engine` queue (`make worker`, `scripts/e2e.sh`, CI's E2E start).

## 6. The file page (back office, French; shadcn patterns of the existing pages)

RPC `public.account_calc_card(p_account_id)` (definer, the file's staff only; amounts and rates as text, never a JS
number):

- **« Solde et calcul »**: headline « Calcul indicatif au JJ/MM/AAAA » with « Barème b2b_invoice du 26/04/2019 (r1) à
  valider : ces montants ne sont pas un solde dû. » until the version is active and the status ok (then « Solde dû au
  JJ/MM/AAAA »); rows Principal / Intérêts et pénalités / Indemnités / Autres sommes, each « calculé » and « dont
  comptabilisé »; « Couru, non comptabilisé »; the status chip (« Calcul à jour », « Provisoire : taux BCE du 1ᵉʳ semestre
  2027 non chargé », « Bloqué : … », « Hors calcul : jugement du 12/03/2026 », « Intérêts arrêtés le … (procédure
  collective) »); « Recalcul en cours… » while the file is dirty (the page refreshes itself every 2 s).
- **« Faits de calcul »**: each event with its legal date, kind, source, evidence and, voided, the reason; « Ajouter un fait »
  (admin, ops manager): kind, the date with its per-kind label, the details, a document **of the file**, a note, and the
  effect stated before sending; « Corriger » voids with a reason.
- **« Conditions »**: the contract terms (source), the client's CGV clause for the file's invoices with this semester's floor
  (« plancher légal ce semestre 8,25 % : conforme » / « inférieur au plancher : appliqué tel quel, à vérifier »), the claim
  policy (« Accessoires réclamés selon le mandat, clause … »).
- The CGV form on the client page gains « Multiple du taux légal (CGV) ».
- Screenshots `m3-file-calc`, `m3-file-events`, `m3-file-terms`, `m3-mandate-accessories` (re-taken), mobile + desktop.

## 7. Tests first (each seen failing for its reason)

- `invalid_cases.yaml`: one failing fixture per new code (§2); the real pack loads; its migration is generated.
- Golden (`worker/tests/golden/b2b_invoice/`, on the **real pack**): example 3 under D1 (clause « 3 × légal » → 7 455,54 €)
  and as written (7 458,20 €); `unknown` (lowest of); `no_clause` before the 2027-H1 ECB rate (provisional from
  2027-01-01, nothing after); a CGV rate below the floor (as written, `expected.notes: below_floor`); the €40 per invoice
  (two late invoices), not for an invoice paid on its due date, not with an opening on or before the due date, skipped when
  seller-included, held during a dispute; a required input missing (no creditor terms → blocked).
- Engine units: `inputs` (required, required_if, values, allowed), `times_term`, notes compare.
- `golden check --base` in throwaway git repositories.
- pgTAP `053_engine_summary`: RLS on, staff of the portfolio read, another servicer and a collector without the portfolio
  read nothing, client members read only `final` rows, no API write, the writer service-role only; the dirty triggers
  per table; the nightly; the evidence rule (a notice with a client-level document refused, with the file's accepted; a
  hold's legal date with a client document still accepted); `legal_rate_multiple` creditor terms.
- Worker integration: the loader (example 3 end to end through the DB, = the golden case to the cent); the job — on change
  within seconds, nightly idempotent (twice → same rows), a file changed during a run recomputed, no lock taken
  (`pg_locks` during a run; a command concurrent with a run returns at once).
- vitest: the card's words, money and rate formatting from integer strings (fr-FR), the details per kind, the effect
  sentences. E2E `file-calculation.spec.ts` (desktop + mobile): a boarded B2B file shows its cards; a judgment recorded in
  « Faits de calcul » turns the card « Hors calcul » within seconds; « Corriger » brings it back.

## 8. The 50k nightly

`worker/tests/test_engine_summary_scale_integration.py` (CI `scale` job, which runs on `main` and on dispatch): 50,000 B2B
files boarded from the synthetic civil tape, the client's creditor terms and a claim policy in force, a share of them paid;
the nightly marked and drained by one consumer: **≤ 5 min** end to end (design §15), with the reads keyed. Timed paths
changed: the 50k boarding and allocation (the `ledger_entry` dirty trigger) — both re-run against their budgets.
`docs/benchmarks/engine.md` gains the figures.

## 9. Size

Pack 220, validators 180, engine 90, harness/golden 120, loader 380, job 220, migration 700 (of which ~150 whole-function
copies: `record_creditor_terms`, the evidence guard), web 700: **about 2,600 non-test lines**, at the target.

## 10. Founder questions (each default is built)

1. **Example 3's clause** « 3 × le taux légal » is recorded as a CGV clause « multiple du taux légal » (3), read per
   semester and creditor category (OQ-54 default). Same figures as « inconnue » in 2026; differs when 3 × legal is above
   ECB + 10 (2024-H1). Default: as built; (b) keep « inconnue ».
2. **A CGV rate below 3 × legal** is applied as written with a note (design §2.2 #5, OQ-54) — it claims less. The task
   wording « → floor with a note » read as « the below-floor case, with its note ». (b) apply the floor. Default: as built.
3. **`no_clause` before the ECB notice**: penalties stop at the last day of the known semester and the file is
   « provisoire » (design §6.5, the engine since M3a-4), not blocked as a whole. Default: as built.
4. **A required input missing blocks the whole file** (an invoice without due date blocks the other invoices' penalties
   too): conservative. (b) block the item only. Default: as built.
5. **Owner category** comes from the client's billing identity (professional → « autres cas »); a client without one is
   blocked for the legal-rate cases. Default: as built.
6. **Client members** see a file's computed figures only once the pack is validated, activated and the file `ok`.
   Default: as built.
7. **The summary is a cache with no change log** (its facts, ledger, packs and rates carry theirs). Default: ok.

## 11. As built (2026-11-30)

Everything above is built, with these differences:

- **Names**: the writer is `private.engine_summary_write` (§5 said `private.write_engine_summary`); the dirty triggers
  are named `<table>_engine_summary_dirty`. The summary keeps no per-item column (the card reads the file's items).
- **Marking is a log and the debounce reads the queue** (§5 had one dirty row per file and a per-servicer pending
  marker): with them, a marking waited for any open transaction that had marked the same file or servicer (the db
  job's integration run: the allocation's gating race test waited on the dirty row the allocation run had just
  written). Now each marking appends a row (its stamp the only key), the job runs once per servicer at a time (a
  session lock on its own connection) and deletes exactly the marks it computed from; the writer is
  `private.engine_summary_write(rows)` with each row's `marks`. First built with « a message unless one waits unread
  in `pgmq.q_engine` »; review round 1 (DBC-1) showed that waiting message could be read, with the log, before the
  marking committed (a lost wake-up): now one message per transaction and servicer (`private.engine_summary_wake`),
  and a run drops its servicer's other waiting messages (ADR-0015 « M3b-1 review round 1 »).
- **A tape's facts and terms mark nothing themselves**: they are boarded by the confirmation, which marks the files;
  marking them again made `private.board_tape_facts` read every file of the batch once more
  (`test_tape_facts_are_read_per_staged_fact`'s bound). That test's account reads vary between 780 and 900 against
  its bound of 890 with or without this slice (measured on m3a-4's schema too: 900 right after a fresh reset, the
  whole file run): a pre-existing margin, reported, not changed here.
- **More marking than §5 listed**: a hold's end (an `update` trigger beside the insert one: a statement trigger with
  transition tables takes one event) and a file's confirmation (`account_confirmed_engine_summary_dirty`: staged →
  confirmed), so a newly boarded file has its summary within seconds, not at night.
- **Loader**: a file of credit notes only takes the CGV clause of their issue dates (its required input is the client's
  own clause, nothing accrues on a credit note); an invoice without issue date blocks
  (`invoice_issue_date_missing`); contract terms of one item block (`contract_terms_item_scope`); a mandate's first
  ownership period reaches back to the file's earliest invoice date (the client is the creditor since the claim
  arose), so the pre-cut-off days have a creditor category.
- **Page**: the E2E records the client's claim policy from the legal start through psql on the local stack (the
  command is prospective, the API roles cannot insert it), so the screenshots show computed penalties and the €40.
  « Corriger » is a button opening the reason field.
- **Tests fixed, not weakened**: pgTAP 053's idempotency keys were shorter than the commands accept (8 characters at
  least) and its trigger count did not count the hold's end trigger (seven triggers on six tables); `card.test.ts`
  wrote money with plain spaces where the app's formatter (`formatMoneyFr`) writes a narrow no-break space and a
  no-break space before « € ». pgTAP 050 and 052 built their own `b2b_invoice.commercial_b2b` pack rows: with the
  pack committed, 050 sets the committed pack aside in its rolled-back transaction (switching its append-only triggers
  off and back on, ALWAYS) and 052 adds its versions beside it (`on conflict do nothing` on the pack's identity, its
  helper reading its own versions); no assertion changed.
- **Engine refusals**: since M3a-4's second verification, `facts.check` refuses a debtor's event tagged to one claim;
  the job blocks that file only (`facts_refused`), never the chunk.
- **Measured**: the 50k nightly in 22 s (`docs/benchmarks/engine.md`); the boarding and allocation volume runs with
  the new triggers in `docs/benchmarks/boarding.md` and `payments.md`.
- **Size**: about 2,900 lines outside tests and docs (the pack's YAML 225, its generated migration 22, the SQL 576, the
  loader 552, the page 830), above the ~2,600 of §9: founder question 8.

8. **Size**: the slice is about 2,900 non-test lines, above the ~2,500 aimed at. Default: kept as one PR (splitting the
   page from the summary would ship a summary nobody reads); (b) split the page into its own PR.

## 12. Review round 2 (2026-12-01): C. postes et comm. électr. L34-2

Finding new:b2b-telecom-l34-2 (medium, from M3b-2's verifier): the pack gave every B2B invoice L110-4's five years only,
and `statutory_constant` refused a second, one-year line, so the rule of the sums due for an operator's electronic
communications services by a professional customer could not be written; the docs stated the B2B prescription as five
years without exception.
Confirmed on the texts, read on LibreJustice on 2026-12-01 (ADR-0015 « M3b-1 review round 2 »):

| Rule | Text (version read) | Quoted |
|---|---|---|
| five years, unless a shorter special prescription applies | C. com. L110-4 I (from 2013-06-17, the version in force; read again in full) | « Les obligations nées à l'occasion de leur commerce entre commerçants ou entre commerçants et non-commerçants se prescrivent par cinq ans si elles ne sont pas soumises à des prescriptions spéciales plus courtes. » |
| the sums due for an operator's electronic communications services prescribe in one year from their exigibility, for « l'usager » | C. postes et comm. électr. L34-2 al. 2 (from 2004-07-10, the version in force) | « La prescription est acquise, au profit de l'usager, pour les sommes dues en paiement des prestations de communications électroniques d'un opérateur appartenant aux catégories visées au précédent alinéa lorsque celui-ci ne les a pas réclamées dans un délai d'un an courant à compter de la date de leur exigibilité. » |
| — a professional customer too; the year runs from the exigibility the contract sets | Cass. com. 4 déc. 2024, 23-18.743 (inédit; Orange against a SELARL subscribing fixed and mobile telephony and internet access), pt 7 | « … la date d'exigibilité, faisant courir le délai annal de prescription des sommes dues en paiement des prestations de communications électroniques, est, selon les conditions générales de vente applicables et sous réserve du respect par la société Orange de la fréquence d'émission des factures prévue à ces conditions générales, le onzième jour à compter de l'établissement de la facture … » |
| — a registered letter does not interrupt that year | Cass. 2e civ. 14 mai 2009, 08-17.063 (publié; Orange's invoices against a consumer) | « … la prescription ainsi que le délai pour agir sont interrompus par une citation en justice, même en référé, un commandement ou une saisie signifiés à celui qu'on veut empêcher de prescrire et que cette énumération est limitative » |

- **The pack** (r1 edited in place: it is not on `main`; its migration regenerated by `rule_packs write` under the same
  name, `20261208090100_…`): a second prescription line, `P1Y` from `[item.due_date]`, interrupted only by a court
  claim (C. civ. 2241; an acknowledgement not counted, the conservative reading), citing L34-2, the 2024 and the 2009
  decisions and 2241. The file does not say whether the supplier is an operator of L33-1's categories (OQ-105): every
  B2B invoice carries both dates, the earlier being the conservative bound. Nothing displays a limitation date yet; the
  M3-06 alerts will, and must then know whether the creditor is an operator (ADR-0015 « Left open »).
- **The validator**: the B2B `statutory_constant` accepts `P5Y` only citing C. com. L110-4 and `P1Y` only citing C.
  postes et comm. électr. L34-2 and from `[item.due_date]` (`packs.B2B_PRESCRIPTIONS`, the shape of M3b-2's
  `B2C_PRESCRIPTIONS`). Failing fixtures `r07_b2b_one_year_is_l34_2s`, `r07_b2b_l34_2_from_the_due_date` (from an
  acceleration: the issue date is no limitation anchor on this branch, M3b-2 adds it), `r07_b2b_five_years_is_l110_4s`,
  `r07_b2b_prescription_is_five_years` (another period); the passing case
  `test_a_b2b_pack_with_both_prescriptions_each_citing_its_text_loads`.
- **The golden harness** tells two lines of one kind apart by their first reference (`ref`, optional; ported verbatim
  from M3b-2 review round 1). Example 3.d1 gains both lines (2031-04-01 and 2027-04-01); a new case
  `prescriptions-interrupted` pins what interrupts each (an acknowledgement and a court claim).
- **Cost**: every B2B item now computes two limitation lines; the 50k nightly measured again: 33.2 s and 32.1 s, the
  base 99dbe79 32.6 s on the same VM the same hour (round 1's 20.3 s was a faster day); a replay about 0.01 ms more
  (`docs/benchmarks/engine.md`).

Founder question 9. **Telecom operators' customers (B2B and B2C)**: show C. postes et comm. électr. L34-2's one year
from the due date alongside the general period, because files do not say whether the client is an operator? Default:
yes, both lines, the earlier binds; (b) add a client attribute « opérateur de communications électroniques » first.
