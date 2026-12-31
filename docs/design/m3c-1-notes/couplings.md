# M3c-1 « Posting »: couplings and law

Reader: COUPLINGS AND LAW. Source: read-only export `src` (commit 259a4d4). Paths below are relative to `src`.
Short names: `DESIGN` = docs/design/m3-calculation.md; `ADR15` = docs/adr/0015-calculation-engine-and-accrual-posting.md;
`FACTS.sql` = supabase/migrations/20261207090000_calc_facts.sql; `SUMMARY.sql` = supabase/migrations/20261208090000_engine_summary.sql;
`CHECKS.sql` = supabase/migrations/20261204090000_close_out_carried.sql.
Method: files read, nothing run. Points marked « inference » are deduced from the code, not tested.

## 0. What matters most

1. **Booked interest moves two books only** (1100 and 3100). No client money, commission, invoice or remittance line moves
   when interest is booked. They move later, when a payment is allocated on it.
2. **M3c-1 without M3c-2 leaves a split the law does not want.** The allocation job reads the ledger, which holds interest up
   to the last posting date only. Between two postings a payment takes too much principal. The replay takes the interest first.
   Totals agree, the split does not (§2.1, worked example). Default: no pack is activated for real files before M3c-2 is merged.
3. **An engine reversal marks its file dirty.** The design says the triggers ignore engine entries. A reversal row cannot
   carry `source_type = 'engine'` (refused, FACTS.sql:2116), and the trigger skips only that value (SUMMARY.sql:334).
   A correction would so re-queue its own file (§2.9).
4. **The live card goes stale after each posting.** New engine entries mark nothing, so « dont comptabilisé » and « couru,
   non comptabilisé » keep the old figures until the nightly, unless the posting job refreshes the summary (§2.8).
5. **The database does not check that the pack is active.** LG010 only checks that the version is of the file's pack
   (FACTS.sql:1747-1752). The gate must be built in M3c-1 (§3.6).
6. **Two of the design's posting dates fail or mis-book:** an ownership boundary books the old owner's interest to the new
   owner, and the servicing end has no owner, so the ledger refuses it (§2.11).
7. **A correction that lowers interest already paid is refused** (LG007), and one refused entry fails the whole set of files (§2.10).
8. **The debtor's receipt and the client's statement would print a raw code** (`late_penalty`) (§2.2).

## 1. What a booked accrual touches

| Book | accrual | charge | capitalisation | Source |
|---|---|---|---|---|
| 1100 debtor_receivable | debit, stream component | debit, indemnity | moves inside one item, sum 0 | FACTS.sql:37-40, 1811-1850 |
| 3100 owner_claim | credit, same component | credit | mirror | same |
| 4710, 4670, 4111, 4112, 7060, 512x | nothing | nothing | nothing | `allowed_books`, FACTS.sql:37-40 |

- Remittance runs are built from the 4670 queue. An accrual never enters it.
- No receipt and no client notification follows an accrual: both hang on payment-tagged entries. An accrual has no `payment_id`
  (FACTS.sql:2094 refuses one).
- R124-5 obliges us to tell the creditor about a payment obtained. It says nothing about interest that accrues (§3.7).

## 2. Couplings

### 2.1 Payment allocation (M2b order, C. civ. 1343-1)

**Facts.**
- The waterfall pays, inside an item: interest family, accessories, principal, unclassified (worker/src/collectoo_worker/payments/allocation.py, `Policy.family_rank`).
  It reads `ledger_component.family`, so booked `late_penalty` is paid before principal with no code change.
- The seller's `accrued_interest` (sort 20) is paid before the engine's interest (sort 21 to 25) (FACTS.sql:22-32).
- `load_files` in worker/src/collectoo_worker/jobs/allocation.py reads every posting of the file's receivables. It does not call the engine.
- `private.check_allocation_lines()` refuses principal while booked interest of the same item is available (LG006, FACTS.sql:2445 on).
  It runs when an **allocation** is posted. It does not run when an **accrual** is posted at an earlier or equal date.

**Consequence.** Take design example 3 (12 000,00 €, 7,86 %, first day 02/04/2026, payment of 5 000,00 € on 15/06/2026).
Suppose the close of 01/06 booked 60 days, 155,05 €, and the 40,00 € charge.

| | interest | €40 | principal | principal left |
|---|---|---|---|---|
| Engine at 15/06 (74 days) | 191,22 | 40,00 | 4 768,78 | 7 231,22 |
| Ledger-based allocation (M3c-1 alone) | 155,05 | 40,00 | 4 804,95 | 7 195,05, plus 36,17 interest booked afterwards |

Both total 7 231,22 €. But the ledger then shows a payment that took 36,17 € of principal before interest, and the engine
accrues on 7 231,22 € while the ledger shows 7 195,05 €. No database check fires.

**Rules proposed.**
- C1. M3c-1 posts accruals, charges and capitalisations only. It never reverses nor re-posts an allocation. `engine/plan.py` returns
  allocation and return entries in `reversals` and `postings`: the posting job must drop them and act on what they say.
- C2. When the replay's allocation of a live payment differs from the ledger's lines, the file is flagged « imputation à recalculer »
  (status `review_pending`, reason of its own). It is counted in « Contrôles ». Nothing says « à jour » on it.
- C3. No real activation of a pack before M3c-2, which crystallises before it allocates (DESIGN:874, 1287).

**False overpayments.** A debtor who pays the live figure pays more than the ledger holds (the days since the last close).
The rest becomes an « overpayment » that ops may refund. A direct payment of the live figure is refused `more_than_due`
(worker/src/collectoo_worker/jobs/debits.py:461). Same remedy: C3. If the slice is ever used without M3c-2, hold refunds of an
overpayment on a file with uncounted interest.

**Dates: booking or value.** The ledger dates an allocation at the booking date B. The replay may count it at the value date V
when that reading claims no more on the calculation date (`value_dates.choose`; docs/PROGRESS.md:740).
- `Replay.posting_dates` then holds V, not B (worker/src/collectoo_worker/engine/replay.py:4185-4200 reads `cash.date`). The design wants the ledger's entry dates (DESIGN:894).
- `plan.target_entries` dates the allocation V. Its key is (kind, date, key), so the live allocation dated B never matches and the plan
  would reverse and re-post it at V. C1 avoids it. M3c-2 must map it back to B.
- C4. Posting dates must include B whatever the reading used.
- C5. The reading is chosen per posting date and can flip. A flip changes earlier accruals: they are corrected at their own dates.

**Same-day netting.** docs/PROGRESS.md:741 makes it a precondition: a netting dated on a payment's counted day and applied after it is not
reserved from it (replay.py:2986-2990). Once interest is booked an item can go below zero in the replay. Fix before the first posting.

### 2.2 Receipts and their remaining balance

- A receipt's lines come from the live allocation postings, per item and component (supabase/migrations/20261110130000_plan_robustness.sql:214-318).
  Once an allocation pays booked interest, the component code reaches the PDF.
- `COMPONENT_LABEL` knows four codes only: `principal`, `accrued_interest`, `other_balances`, `balancing_line`
  (worker/src/collectoo_worker/payments/receipts.py:57-62). An unknown code « prints as it is ». The debtor would read `late_penalty`.
- The remittance statement imports the same map (worker/src/collectoo_worker/remittance/statement.py:34, 298). The client would read it too.
- C6. Add debtor words for the ten engine components, with a test that every `ledger_component` code has one. A new template version:
  stored receipts are never re-rendered.
- C7. An accrual or its correction issues no new receipt version. A version follows the payment's lines only (DESIGN:1061 and the M2b-5 rule).
- C8. « Reste dû … après ce paiement » stays absent in M3c-1. It belongs to M3c-2 and needs a VALIDATED pack and status `ok` (DESIGN:1059).
- The design names that template `quittance-fr-3`. That name is taken since M2c-2 (receipts.py:31). M3c-2 needs `quittance-fr-4`.

### 2.3 Remittances, commissions, invoices

- Commission basis = the allocation's 1100 credits per family (worker/src/collectoo_worker/jobs/remittances.py:484-494). Booking interest changes no basis.
  Collecting it does: money that would have been principal becomes `interest` or `indemnity`.
- Terms may name families (worker/src/collectoo_worker/remittance/terms.py:43, 105-118). A schedule on `[principal]` alone earns less once penalties are paid first.
  Not a bug. The client page should say it before the first activation.
- C9. No accrual, charge, capitalisation or reversal of one may touch 4670, a remittance line, an invoice or a credit note.
  Test: the pending queue and every run's documents are byte-identical before and after a close and a correction.
- `private.entry_remitted` and `remitted_cover_gap` concern reversals of an allocation or a forward (0 for any other entry,
  supabase/migrations/20261122090000_remitted_reversals_covered.sql:314-317). Accrual reversals need no cover. Only M3c-2's re-splits do.
- An invoice's own late-payment mentions (servicer against client) are a different debt. The engine never computes on them.

### 2.4 Nettings (credit notes)

- A netting moves principal only: the ledger refuses anything else (`not_principal = 0`, FACTS.sql `ledger_entry_verify`, I3).
- `credit_note_proposals` dates the netting when both debts were due, so often in the past (supabase/migrations/20261109190000_payment_allocation.sql:406-478).
  It lowers the base from that day. Interest booked after that day is then too high. The file must be recomputed from the netting's date.
- C. civ. 1347-4 (read today, in force since 2016-10-01): « S'il y a plusieurs dettes compensables, les règles d'imputation des paiements
  sont transposables. » Whether penalties come first is OQ-68. Default kept: principal only (it lowers later interest).
- C10. Applying a credit note marks the file dirty from the netting's date. « Appliquer l'avoir » should say that interest is recomputed.

### 2.5 Direct payments

- Booked as an `adjustment` with `source_type = 'direct_payment'`. It may lower an engine component, never raise one
  (LG010 case 11, FACTS.sql:1811).
- `paid_on` may be earlier than the last close. The waterfall then sees the interest booked at that date only, and later accruals are too high.
- C11. Same treatment as a late bank payment: dirty from `paid_on`, accruals corrected, split left to M3c-2.

### 2.6 End of the client's mandate, close-outs

- The allocation job refuses a payment booked on or after the end of the client's mandate (`client_mandate_ended`, jobs/allocation.py `gate`).
- The engine's loader never reads that end (no `client_end_event` in worker/src/collectoo_worker/engine_db.py). It knows the ownership period's `valid_to` only.
  So a close would keep booking interest for a client whose mandate ended.
- C12. Default: nothing is booked for days from the end of the mandate. The card may still show the live figure with the reason. Open question O-6.
- M2c-7's close-out moves client money, not claims. An accrual before the end changes nothing there.

### 2.7 Client space and row-level security

- `account_engine_summary` is read by the client's members only when `final` (SUMMARY.sql:207-210): pack active and file `ok`.
- The **ledger** has no such filter. A client member reads `ledger_account`, `ledger_entry`, `ledger_posting` of his portfolios
  (supabase/migrations/20261108170000_ledger.sql:849-859) and may call `public.account_balances` (line 755).
  Once booked, interest is visible through the API even on a file that is blocked, hors calcul or under review.
- No client page shows a claim balance today (grep of apps/web/src/app/client: none). The debtor page shows none.
- C13. Not a leak between tenants: it is the client's own claim. But no client page may present the ledger's interest as « dû » unless the summary is `final`.
- `private.accrual_segment`, stored plans and `engine_close` runs: staff or service role only.

### 2.8 The live card: no double count

**Today.** The loader blocks a file that holds an engine entry (`ledger_unsupported`, engine_db.py:622-629). The figures are:
engine total (replay from openings), ledger total, and `pending_minor` = engine total − ledger total (jobs/engine.py:221).

**Rule that avoids the double count.**
- C14. The loader **skips** accruals, charges, capitalisations and their reversals as facts (never a `Delta`, never `cash`), and **keeps** them in
  the ledger sums (`sums[family]`, engine_db.py:617-619). The replay computes the whole interest again. The engine's figure is the
  total, never « ledger + live ».
- C15. An unknown entry type still blocks. A reversal is skipped only when its target is an engine entry.
- Then: Calculé = what is owed. Dont comptabilisé = the part in the books. Couru, non comptabilisé = the difference.
- A day boundary is consistent: an accrual dated today covers the days before today, and so does the calculation « au » today.

**After posting.**
- C16. The posting job must refresh the summary: engine entries mark nothing (SUMMARY.sql:325-336). Either write the summary rows in the same
  transaction, or mark the files after the post. Else the card says « Couru, non comptabilisé : X € » for interest just booked.
- `pending_minor` can become **negative** (an admissibility recorded late, a back-dated credit note). « Couru, non comptabilisé : −12,00 € »
  is wrong. Say « Comptabilisé en trop : 12,00 € (recalcul en attente) ».
- The rows per family can disagree while the total agrees (§2.1). A « principal » row with 7 231,22 against 7 195,05 needs the reason
  « imputation à recalculer ».
- When the file is blocked or hors calcul, the engine column shows « – » and the ledger column still shows booked interest. Say what it is:
  « Intérêts comptabilisés jusqu'au JJ/MM/AAAA inclus ».

### 2.9 Dirty marking and loops

- `engine_dirty_after_entries` skips rows with `source_type = 'engine'` (SUMMARY.sql:334).
- `ledger_post_set` refuses `source_type = 'engine'` on any type but accrual, charge, capitalisation (FACTS.sql:2116). A reversal row gets
  `'ledger_entry'` by default (FACTS.sql:1357).
- So each engine reversal marks the file: a correction queues a recompute. That recompute finds an empty plan and stops. It is not endless,
  but each correction costs one more replay, and a mark set after the plan's stamp may look like « a fact changed » and skip the file (inference).
- C17. The trigger must skip a reversal whose target is an engine entry (keyed read of `reverses_entry_id`), or the guard must accept `'engine'`
  on such a reversal. Test: one correction, no new mark.

### 2.10 Corrections, returns, holds: what the ledger refuses

- I6: a receivable credited by an allocation, netting or capitalisation never goes below zero from its date on. It is checked for reversals
  (FACTS.sql:1628 on). Lowering interest a live allocation paid is refused, LG007.
- Cases that reach it: admissibility or opening recorded late; waiver « depuis l'origine »; notice voided; CGV rate corrected down;
  back-dated credit note; **a dispute hold placed after the €40 was paid**.
- The €40 case: the replay holds the charge while a dispute is active (replay.py:2565). The target loses it, so the plan reverses it.
  If a payment took the €40, LG007. If nobody paid it, it is reversed, then re-posted at its original date when the hold is lifted.
- C18. Test each file before the set. A file whose correction would overdraw a paid component leaves the set and goes to `review_pending` with the
  amount. One bad file must not fail its 2,000 neighbours (DESIGN:929 posts one set per chunk).
- C19. The reverse case is silent: raising interest dated on or before a live allocation that took principal breaks 1343-1 with no refusal.
  Add a nightly count (interest due on an item at the date a live allocation took its principal).
- A bank return reverses the allocation at the return date. It raises the base from that day (OQ-25 default). Interest booked before stays.

### 2.11 Transfer of a file, end of servicing

- `ledger_post_set` finds the owner **on the entry's date**, period `[valid_from, valid_to)` (FACTS.sql:2054-2055).
- An accrual dated the new owner's first day covers the **old** owner's days (DESIGN:904). It would credit 3100 of the new owner.
- An accrual dated `valid_to` of the last period has no owner: refused (« without an owner », FACTS.sql:2159-2165).
  Yet DESIGN:898 lists both as posting dates and replay.py:4194-4196 adds them.
- `_owners` also drops a non-professional owner from `facts.owners` (engine_db.py:438-439), so that boundary is not even a posting date.
- C20. Until a transfer exists, refuse to book across an ownership change: file `blocked`, reason « changement de titulaire ». For an end of
  servicing, the last accrual is dated the last day with an owner and must still cover it. Needs a decision (O-5).
- No command writes a second ownership period today: only boarding inserts one (grep of migrations). So this is a guard, not a live case.

### 2.12 Seller's own interest and penalties

- EU loan: 3.10 → `accrued_interest`, 3.11 → `other_balances`, difference to 3.12 → `balancing_line` (supabase/migrations/20261108180000_ledger_opening.sql:166-190).
  Openings only. No engine entry may raise them (LG010 case 11 exempts these codes, case 12 limits an accrual to four stream components).
- Invoice: one principal line. A penalty invoice boarded as an invoice is **principal** in the books. The engine would then charge penalties on penalties.
- C21. `contract_terms.seller_included` is the only protection (€40: LG010; pre-cut-off penalties: the pack's `skip_if_seller_included`).
  It does not detect a penalty invoice. The « Reprise » report should show it; default: ops exclude such an item before activation (O-8).
- The seller's interest bears no interest: bases are principal and `capitalised_interest` only (DESIGN §3.3 #1).
- Consumer credit: unclassified amounts are held, never paid by allocation (OQ-18), and stay out of debtor documents.

### 2.13 Waivers, write-offs, closed files

- A waiver exists only as a `claim_policy` version. « Depuis l'origine » is the only one that lowers past amounts (DESIGN §5.2). It lowers booked interest:
  reversal at the original dates; if already paid, C18.
- C22. No command writes off a debtor's debt or closes a file. The only write-off is the servicer's advance (6780/4112), another debt.
  `closed_*` statuses exist with no date and no writer in the migrations. DESIGN's posting date « the closure date » has no source in the code.
- C23. A closed file gets no engine entry. `ledger_post_set` refuses only a `staged` one (FACTS.sql:2160), so `engine_post_plan` must check it.

### 2.14 Matching of bank lines (not in the design)

- Exact-amount rules compare a payment with the open balance of the file or of one item, **all components**
  (worker/src/collectoo_worker/payments/matching.py:210, 933-936, 987-989; jobs/matching.py:271-282, 317-332).
- Once 40,00 € and penalties are booked, a debtor who pays the invoice's exact amount matches neither. Fewer automatic matches, and the
  `make eval` reconciliation (≥ 95 % automatic) would drop on a world with booked interest.
- C24. Compare with the item's principal too, as a second candidate. The allocation still pays interest first.
- The « nothing_due » gate reads the same balance: an invoice whose principal is paid but whose penalties are due now accepts money. Correct.

### 2.15 « Contrôles »

- `receivable_negative` works per component and will cover engine components (CHECKS.sql:1727).
- `item_negative` sums all components (CHECKS.sql:1734): booked interest can hide a principal below zero there. The first check still sees it.
- `owner_claim_mirror` covers 3100 per component (CHECKS.sql:1746).
- C25. New rows (DESIGN:945), each with a French label and help text in apps/web/src/lib/payments/debits.ts (the page prints `checkLabel(code)`):
  `engine_ledger_drift` (anomalie), `hors_calcul`, `provisional`, `blocked`, `missing_rate`, `dirty_backlog` (alertes),
  plus two found here: « imputation à recalculer » (C2, C19) and « correction impossible : intérêts déjà payés » (C18).
  `stale_statement` and `restatement_review_ageing` have no data before M3c-2 and M3c-3.
- C26. Late close: an alert when a month is not closed after the 5th business day.

### 2.16 EBA export

- Only staging exists (supabase/migrations/20261108110100_eba_layer1.sql). No export view reads the ledger. Nothing to change now.
- The engine components have `eba_field = null` (FACTS.sql:22-32). A later export must map them. 3.10 is « accrued interest »: contractual and late
  interest could sum there. The €40 and penalties: not decided. Open, no default needed in M3c-1.

### 2.17 Period close and corrections of a closed month

- `engine_close` is a watermark, not a lock (DESIGN:908-910). Nothing in the ledger refuses a past date. A correction for a closed month is a reversal
  and a new entry **at the original dates**, posted today.
- So the balance « au 30/06 » changes when read today, and stays what it was when read with `p_known_at` (ledger.sql:695-705).
- C27. Any figure shown « au » a past date says « tel que connu le … », or reads with a `known_at`.
- Already issued documents: a remittance statement holds money lines only and does not change. A receipt changes only if its payment's lines change.
  A décompte (M3c-3) is frozen and flagged stale (DESIGN:1030). Nothing issued is edited.
- C28. A close is not a legal act. No text requires monthly booking (DESIGN §3.4). Screens never say « arrêté des comptes ».

## 3. Law: what may be booked or claimed

Texts marked « read today » were read on LibreJustice for this note (2026-12-31), in the version in force.

### 3.1 Anatocism
- C. civ. 1343-2, in force since 2016-10-01 (read today): « Les intérêts échus, dus au moins pour une année entière, produisent intérêt si le contrat
  l'a prévu ou si une décision de justice le précise. »
- Consumer credit: C. conso L312-38, since 2016-07-01 (read today): « Aucune indemnité ni aucuns frais autres que ceux mentionnés aux articles
  L. 312-39 et L. 312-40 ne peuvent être mis à la charge de l'emprunteur … ». The packs cite Cass. 1re civ. 9 févr. 2012, 11-14.605 (« … fait obstacle à
  l'application de la capitalisation des intérêts … », quoted in DESIGN §3.1, not re-read here).
- **C. conso L313-52** (since 2016-07-01, read today): « Aucune indemnité ni aucun coût autres que ceux qui sont mentionnés à l'article L. 313-51
  ne peuvent être mis à la charge de l'emprunteur … ». It is the **mortgage** article and does not name capitalisation. INT-06 rests on Cass. 20 avr. 2022
  for mortgages. No mortgage pack exists. Do not cite L313-52 for a consumer loan.
- In the books: refuse a capitalisation on consumer regimes and after an opening (LG010 cases 2, 3), refuse one that moves interest not due (case 14).
  « Une année entière » is not checked by the database: it rests on the engine. C29. With segments available, check it at posting, or say it is not checked.
- B2B penalties: never capitalised (OQ-55 default).
- The engine moves the stream's unpaid interest, and any other interest component unpaid for a year, the seller's `accrued_interest` (3.10)
  included, a year after our opening (worker/src/collectoo_worker/engine/replay.py:2739-2758). The amounts come from the **replay's** balances. If the ledger's
  split differs (§2.1) and the ledger holds less of that component, LG010 case 14 refuses the entry. Treat it as C18: file set aside.

### 3.2 Surendettement
- C. conso L722-14, since 2018-01-01 (read today): « Les créances figurant dans l'état d'endettement du débiteur dressé par la commission ne peuvent
  produire d'intérêts ou générer de pénalités de retard à compter de la date de recevabilité et jusqu'à la mise en œuvre des mesures … ».
- C30. Refuse any accrual segment that covers a day on or after a live admissibility date, schedule interest included. LG010 refuses charges only
  (FACTS.sql:1717 on); the accrual guard was left to M3c-1 (ADR15:295).
- A legal date recorded late reverses what was booked for later days. Never wait for the monthly close to do it.
- Without a legal date, no engine entry at all (LG010 case 7, FACTS.sql:1795). `engine_state.status_reasons.legal_date_missing` drives it:
  M3c-1's writes to `engine_state` must merge reasons, never overwrite them.
- C. conso L722-5, version from 2026-11-20 (read today): the debtor may not pay « en tout ou partie, une créance autre qu'alimentaire …
  née antérieurement ». The version changed on 2026-11-20 and contracts running on that day keep the old one. The hold gate is unchanged.

### 3.3 Collective proceedings
- C. com. L622-28, since 2016-10-01 (read today): « Le jugement d'ouverture arrête le cours des intérêts légaux et conventionnels, ainsi que de tous
  intérêts de retard et majorations, à moins qu'il ne s'agisse des intérêts résultant de contrats de prêt conclus pour une durée égale ou supérieure
  à un an ou de contrats assortis d'un paiement différé d'un an ou plus. » · « … les intérêts échus de ces créances ne peuvent produire des intérêts. »
- C31. The segment guard refuses days on or after the opening, except the loan exception as the pack reads it (contract rate on capital only). The late
  margin and liquidation stay on the defaults that claim less (OQ-58). The guard needs the rule that produced the segment, else it would refuse a lawful one.
- The same paragraph lets natural-person co-debtors rely on the stop. Booked amounts are the principal debtor's only (OQ-65).

### 3.4 Judge's delay
- C. civ. 1343-5 al. 4, since 2016-10-01 (read today): « Les majorations d'intérêts ou les pénalités prévues en cas de retard ne sont pas encourues
  pendant le délai fixé par le juge. »
- C32. The guard refuses segments inside the delay for the suspended streams. Legal interest at the base rate continues (OQ-59 default).

### 3.5 Order, evidence, other limits
- C. civ. 1343-1 (read today): « Le paiement partiel s'impute d'abord sur les intérêts. » No policy may invert it.
- No booking from an inferred fact: due date, notice, acceleration, contract rate, rate (DESIGN §3.3 #8). A blocked item gets no entry.
- Accessories only as the mandate claims them (R124-3 1°, DESIGN §3.1, not re-read; OQ-64). No policy: nothing is booked.
- Late penalty: never for a day on or before the due date (LG010 case 12, FACTS.sql:1825).
- No recovery fee component. Costs need a title and its act; nothing posts one in M3.
- **Interest forfeiture** (L341-8, version to 2026-11-19, quoted in DESIGN §3.1, not re-read): « … l'emprunteur n'est tenu qu'au seul remboursement du capital suivant l'échéancier prévu … ». The engine freezes the file from the
  event's date only (engine/rules.py:46-49). Interest booked for days before it stays in the books although it may not be owed. O-7.

### 3.6 The validation gate
- `final` = pack `active` **and** file `ok` (SUMMARY.sql, constraint `account_engine_summary_final`). `active` needs the servicer's activation,
  after a completed dry run and the founder's validation (supabase/migrations/20261206090000_rule_packs.sql:335-393).
- C33. `engine_post_plan` posts only when the version is active **for this servicer**. Put the same test in LG010, so no other path books a pack to validate.
- The recorder accepts only `no_engine` (rule_packs.sql:223-234). No pack can be activated until the real `engine.dry_run` exists.
  docs/design/m3a-4-plan.md:19 gives it to M3c-1; DESIGN:1286 does not list it.
- Every pack is TO VALIDATE today. In production M3c-1 therefore books nothing. That is right, and the page must not suggest otherwise.
- Tests need a planted validation and activation. Keep it in test fixtures: `golden check` refuses an unsigned validation migration.
- C34. Status `ok`: post. `provisional`: post the days whose rate is known, no more. `blocked`: post nothing for that item and component; keep what
  is booked. `hors_calcul`: post nothing for days from the freeze.

### 3.7 Telling the client and the debtor
- CPCE R124-5, since 2012-06-01 (read today): « La personne chargée du recouvrement informe le créancier qu'elle a obtenu un paiement même partiel … ».
- CPCE R124-6 (read today): « Une quittance est remise au débiteur pour tout paiement. »
- Neither text asks for a message when interest is booked or corrected. Default: none. A re-split of a reported payment is OQ-66 (M3c-2).

## 4. Refuse, show, allow

| Situation | Refuse (database) | Show only | Book |
|---|---|---|---|
| Pack to validate, or validated and not active | any engine entry (new) | « Calcul indicatif » | – |
| Pack active, file `ok` | – | days since the last posting | yes |
| Rate missing after a day | days after it | « Provisoire » | days before it |
| Blocked item | its entries | the reason | other items |
| Hold without legal date | every engine entry (exists) | « date légale à saisir » | – |
| Days from admissibility | accrual (new), charge (exists) | the stop and its date | days before |
| Days from an opening | accrual but the loan exception (new), charge and capitalisation (exist) | the stop | days before |
| Judge's delay | suspended streams (new), charges (exists) | the delay | legal interest at base rate |
| Consumer capitalisation | exists | – | never |
| Mandate ended | days from the end (new) | live figure with the reason | days before |
| Closed file | any entry (new) | ledger | – |
| Correction below what was paid | LG007 (exists); file set aside first (new) | « à valider » | – |
| Days with several owners | until decided (new) | the reason | – |

## 5. What each screen must say (French copy proposed)

- **File, header (dossiers/[id]/page.tsx:115).** « Solde du dossier » becomes « Solde comptabilisé », with « intérêts comptabilisés jusqu'au JJ/MM/AAAA inclus » when any is booked.
- **File, note (page.tsx:124-127).** It states « Les intérêts de retard et indemnités calculés ci-dessous ne sont pas comptabilisés ». False once a pack is active.
  Two texts: pack not active, keep it. Active: « Les intérêts sont comptabilisés à chaque paiement et à chaque fin de mois. Les jours écoulés depuis figurent en
  « couru, non comptabilisé ». »
- **« Solde et calcul ».** « Dont comptabilisé au JJ/MM » ; « Couru depuis : X € » ; negative: « Comptabilisé en trop : X €, recalcul en attente ». New chip « Imputation à recalculer ».
  `packNotice` keeps « ces montants sont indicatifs et ne sont pas un solde dû ». For `active` and not final it says « calcul non à jour »: check that wording for blocked and hors calcul files.
- **« Créances » table.** Component labels exist (apps/web/src/lib/payments/allocation.ts:33-38).
- **« À traiter » (queue-actions.tsx:131).** « Solde du dossier » → « Solde comptabilisé ».
- **« Contrôles ».** Labels of C25.
- **Accessories page.** « Les pénalités encaissées passent avant le principal » and the effect on a commission limited to some families.
- **Client space.** Nothing new in M3c-1. No booked interest shown as « dû » unless final.
- **Debtor: receipt.** Only the component words. « Pénalités de retard », « Indemnité forfaitaire pour frais de recouvrement », « Intérêts ». No remaining balance.

## 6. Tests these couplings need

1. Close, then load the file: engine total unchanged, pending = 0 on the posting day, no `ledger_unsupported`.
2. Close, then card without the nightly: « comptabilisé » is the new figure.
3. Correction: no new dirty mark; second run gives an empty plan.
4. Late admissibility: later days reversed; with a payment on that interest, file set aside and its chunk-mates posted.
5. Segment guard: one day over the admissibility, the opening, inside a delay; the loan exception accepted.
6. Pack not active: refused by the function and by LG010.
7. Payment between two closes: totals equal, « imputation à recalculer » raised.
8. Payment with a value date before its booking date: posting date at B, no allocation reversed.
9. Same-day netting (docs/PROGRESS.md:741).
10. €40 booked, dispute placed: reversed; lifted: back at its date; paid then disputed: set aside.
11. Remittance queue, invoices, receipts identical before and after a close and a correction.
12. Matching: payment of the exact principal of an invoice with booked penalties still matches.
13. Receipt and statement labels: every component code has words.
14. Client member: cannot read plans or segments; reads own ledger only.
15. `account_balances(as_of, known_at)` before and after a correction of a closed month.

## 7. Not verified

- Nothing was run. Loops and stamps in §2.9 are inferences.
- L341-8, R124-3, R124-4, L441-10, D441-5 and the Cour de cassation decisions are quoted from the repo's docs, not re-read here.
- `private.engine_close`, `accrual_segment`, plan tables, `engine_post_*` do not exist yet: all statements about them come from the design.
