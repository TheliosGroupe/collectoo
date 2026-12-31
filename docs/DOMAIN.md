# Domain model

> **Status:** Phase 0 draft. Code in English, debtor-facing copy in French. Legal IDs (CPCE-04, INT-05, HOLD-01…) refer to `docs/COMPLIANCE.md`; field IDs (`3.12`) to `docs/reference/eba_field_catalogue.csv`; the gap analysis behind Layer 2 is `docs/reference/eba_gap_analysis.md`.

Contents: [1. Glossary](#1-glossary-fr--en) · [2. Conventions](#2-modelling-conventions) · [3. Entity model](#3-entity-model-two-layers) · [4. State machines](#4-state-machines) · [5. Open questions](#5-open-questions-founder)

## 1. Glossary FR ↔ EN

`In code` is the identifier used in tables, enums and APIs.

### 1.1 Parties and roles

| Français | English | In code | Note |
|---|---|---|---|
| Créancier | Creditor | `organization(kind = creditor_client)` | Owner of the claim in phase A |
| Mandant | Principal (client giving the mandate) | `organization(kind = creditor_client)` | Our client in third-party collection |
| Mandataire | Agent | — | Collectoo when collecting under mandate |
| Débiteur | Debtor | `party` + `account_party(role = borrower)` | |
| Codébiteur / co-emprunteur | Co-debtor / co-borrower | `account_party(role = co_borrower)` | Usually jointly and severally liable |
| Caution | Guarantor (surety) | `account_party(role = guarantor)` | |
| Fournisseur de protection | Protection provider | `account_party(role = protection_provider)` | Template `1.05` |
| Personne physique / morale | Natural person / legal entity | `party.kind` | |
| Consommateur / non-professionnel / professionnel | Consumer / non-professional / professional | `account_party.capacity` | Capacity is per contract |
| Ayants droit / succession | Heirs / estate | `party_life_event(kind = deceased)` | |
| Commissaire de justice (ex-huissier) | Bailiff / judicial officer | `bailiff_partner` | |
| Mandataire judiciaire / liquidateur | Court-appointed creditors' representative / liquidator | `insolvency_proceeding.administrator` | |
| Gestionnaire de crédits | Credit servicer | `organization(kind = servicer)` | Dir. (EU) 2021/2167, phase B |
| Acheteur de crédits | Credit purchaser | `organization(kind = fund \| fct)` | |
| Cédant | Seller / assignor | `portfolio_transfer.seller_organization_id` | |
| Cessionnaire | Buyer / assignee | `portfolio_transfer.buyer_organization_id` | |
| FCT (fonds commun de titrisation) | French securitisation fund | `organization(kind = fct)` | Phase C |
| Société de gestion | Management company | `organization(kind = management_company)` | Manages the FCT |
| Dépositaire | Depositary | `organization(kind = depositary)` | Holds the FCT's assets |
| Fonds de dette / de crédit | Credit fund | `organization(kind = fund)` | |
| Co-investissement | Co-investment | `fund_share` | Our share in each FCT |
| Identité de facturation | Billing identity | `billing_identity` (one per organization: the servicer and each client; name and SIREN on `organization`) | What invoices, statements and receipts print: legal form and capital, RCS city, registered office, VAT number, liquidation, EI (C. com. R123-237/238; CGI ann. II 242 nonies A 1°–2°). M2c-2 |
| Paramètres de facturation | Billing settings | `servicer_billing_settings` | Invoice prefix, own account for due invoices, VAT on debits, penalty text, bank cut-offs. M2c-2 |
| Client professionnel établi en France métropolitaine | Professional client in mainland France | `billing_identity.is_professional`, `established_in.mainland_france` (from the registered office's postcode; not 97x/98x) | The only clients served until other VAT and invoice rules are built (founder #13, OQ-42). M2c-2 |
| Compte de reversement du mandant | Client payout account | `client_payout_account` (IBAN and holder as on the client's RIB; `proposed → active → retired`, `returned`, `rejected`) | Confirmed by a second person: the client's administrator at aal2 or another servicer admin (founder #10). A court-appointed account (liquidator), and every account of a client whose liquidation or court-appointed payee is recorded, only by a second admin: the client's users neither confirm, reject nor retire it (L641-9 I; OQ-41 default). « Nouvel IBAN » until a payout of that client to that exact IBAN is booked and not returned. Its IBAN reads credits as `client_transfer_in`. M2c-2. M2c-7d-1: kinds `estate` (« Compte de la succession », after a death: the notary's account or one every heir designates) and `protected_adult` (« Compte du majeur protégé, à son nom », after a tutelle or a curatelle), each with its `authority_document_id` (`payout_authority_evidence`, required with `court_appointed` too) and, when the holder's name and the client's differ as the writer spells them (`epc_name_key`), the explanation `holder_attestation` the confirming admin reads; confirmed by a second admin only. |
| Document du client | Client document | `document(kind = payout_rib \| mandate_document \| client_status_evidence)`, bucket `documents` at `client/<servicer>/<client>/…` | The RIB, the signed mandate or an amendment, the evidence of an event. M2c-2. M2c-7d-1: `payout_authority_evidence` (« Pièce désignant qui peut recevoir »: the notary's attestation or the heirs' designation, the judgment naming the tutor, curator or liquidator), read by money staff only. |
| Événement du client | Client status event | `client_status_event` (proceeding opened, liquidation, death, guardianship, mandate ended; M2c-7d-1: curatorship, claims_declared, seizure, seizure_released, with `publication_date`, `refers_to_event_id`, `qualified_at`) | Append-only, with evidence. A mandate end or a guardianship, a death (C. civ. 2003) or a liquidation (our rule) keeps the client's portfolios from being confirmed (`client_mandate_ended`, `client_deceased`, `client_in_liquidation`, with the event's date); a liquidation or a court-appointed payee leaves the payout accounts to a second admin (OQ-41). M2c-2. M2c-7d-1: each event's effect on payouts, payments and letters is the rows below (« Bénéficiaire exigé par les événements », « Paiement reçu après la fin du mandat », « Destinataire des lettres », « Saisie … »); the confirmation gate reads what each event counts as (`private.client_event_effective`): a curatelle blocks no portfolio, an old « Tutelle ou curatelle » row still to qualify is its own reason (`client_protection_to_qualify`; review round 1). |
| Curatelle / Tutelle | Curatorship / Guardianship | `client_status_event.kind = curatorship` / `guardianship` | M2c-7d-1: two kinds where the client had one (« Tutelle ou curatelle »). A tutelle ends the mandate (C. civ. 2003 « la tutelle des majeurs »); a curatelle does not end it and holds payouts by the servicer's rule until an account in the client's name is confirmed (C. civ. 427 al. 5; OQ-94). |
| Ancienne ligne « Tutelle ou curatelle » à qualifier / qualifier | Old protection row to qualify | `client_status_event(kind = guardianship, qualified_at is null)`, `client_status_event_qualification`, `public.qualify_protection_event`, alert `protection_event_to_qualify` | M2c-7d-1 ([critic] L17): a row recorded before the two kinds existed keeps payouts held whatever account is confirmed (`client_status:guardianship_to_qualify`, review round 1), keeps new portfolios from being confirmed (`client_protection_to_qualify`), ends no mandate and names no addressee until an admin says, with the judgment, whether it was a tutelle or a curatelle (a curatelle adds its `curatorship` event; the old row then counts as nothing). `private.client_event_effective` says what each row counts as; the page names it « Tutelle ou curatelle (à préciser) », then « Tutelle ou curatelle — précisé : … ». |
| Personne qui agit pour le client | Person acting for the client (representative) | `client_status_event_representative` (`representative` = {role notary \| heirs \| tutor \| curator \| liquidator \| administrator, name, address_lines}), `public.set_client_representative` | M2c-7d-1 ([check 1] gap 3): a side table, the event row unchanged; the latest row is in force. Personal data: read by money staff of the servicer only; append-only, change-logged. A letter addressed to that person (its request's payload, its PDF) is read by money staff only too: the client's members see the request without its letter (review round 1). |
| Bénéficiaire exigé par les événements | Payee the events require | `private.client_payee_rule` → `to_qualify` (an old « Tutelle ou curatelle » row: no account; review round 1) › `court_appointed` (liquidation) › `estate` (death) › `protected_adult` (tutelle, curatelle) › `client` (mandate end) | M2c-7d-1 ([critic] F16): the strictest of the events in effect; the run is blocked `client_status:<kind>` until the client's current account is of that kind, confirmed by a second admin after the latest of those events was recorded, with its authority evidence. |
| Saisie entre les mains du cabinet / mainlevée | Seizure served on the servicer / its release | `client_status_event.kind = seizure` / `seizure_released` (naming its seizure: `refers_to_event_id`, one release per seizure), `private.client_seizures_standing`, blocker `client_status:seizure`, alert `seizure_standing` | M2c-7d-1 ([critic] L14; CPCE L211-2): the servicer as tiers saisi; payouts blocked whatever the account while a seizure stands (effective, no release effective by then); M2c-7d-2: the set-off too, whatever the run's net (an N = 0 run is refused `payout_blocked:client_status:seizure`; a set-off approved before is withheld at the debit); the declaration to the commissaire de justice and the payment of the causes are ops' and counsel's (OQ-91). |
| Déclaration de créances | Declaration of claims | `client_status_event.kind = claims_declared`, `claims_declared_item` (document invoice \| advance, amount) | M2c-7d-1: recorded only after a proceeding or a liquidation. M2c-7d-2: a declared document is set off no more than an undeclared one (the bars below). M2c-7d-3: a declared document leaves `claims_to_declare` and `post_opening_unpaid` (each document of the declaration alone). |
| Ouverture de la procédure du client | Opening of the client's proceeding | `private.client_opening_date` (the earliest `proceeding_opened` or `liquidation` in effect) | M2c-7c-1, read everywhere from M2c-7d-2 (the prepare, the approval, the claw-back): a liquidation recorded alone opens the procedure (C. com. L641-3 al. 1). |
| Naissance d'une créance du cabinet | Birth of a servicer's claim | `private.document_born_on` (an invoice: the earliest collection it charges, a corrective one its period's start; an advance: `advance_born_on`) | M2c-7d-2 (plan §6.2.4; default OQ-92): what « née avant le jugement d'ouverture » reads (L622-7 I al. 1) — never an invoice's issue date. The run's own new invoice is born at the earliest collection of its mandate's lines it charges ([critic] L1). |
| Compensation interdite / motif | Set-off bar | `private.client_set_off_barred(client, day, kind)` → `liquidation` › `mandate_ended` › `seizure` › `proceeding` (advances only); `private.document_nettable`; the draft's `set_off_barred`, `opening_on` | M2c-7d-2 (plan §6.2.6; founder Q9, Q11, Q12, Q18 defaults; règle du cabinet): nothing set off in liquidation, after a mandate's end or while a seizure stands; in a proceeding, no advance, and no invoice born before the opening (the « créances connexes » are not told apart: OQ-41). A credit note still applies. The approval sends a draft back `client_status_changed` when the opening or the bars changed since its preparation, or its plan sets off a document barred that day; a payout so changed is held before download (`client_status_changed`). |
| Compensation retenue au débit | Withheld settlement | entries `settle:<run>:barred` and its reversal `return:barred:<run>` (`client_settlement`), queue and line kind `settlement_withheld`, run trigger `settlement_withheld` (« Compensation retenue à rendre »), `public.remittance_run_withheld` | M2c-7d-2 ([critic] M7-MONEY-5, [check 1] gap 1; founder Q19 a): at a payout's debit the client's status is re-read; the part of the frozen set-off barred by then is posted and reversed in the same transaction — the only reversal of a settlement `LG003` lets through (its own run's keys), checked at commit (`ledger_entry_barred_reversed`) —, its documents stay open, and the reversal's −4670 is an item the next run pays back (no file, no commission, outside every mandate's money; drafted within the hour on any day, held to the withheld run's R124-6 date: a late payment is a breach with no blocked reason). The run page says « Compensation retenue au débit le … : … (factures …, avances du cabinet …, moins le remboursement d'avoir non versé … qui reste dû au client) — … ; rendue au client par le reversement … » once that run is booked, « à rendre au client par le reversement … (validé, virement en cours) » before (review round 1); the « Lier » sheet of the payout's debit says what its booking sets off and withholds. M2c-7d-3 (carried item 4): when the payout of the run giving it back is returned, the run page follows the returned payout to the run that pays it again (`private.withheld_given_back`, « le virement du reversement … était revenu »); the giving run's statement (fr-4) says « Compensation retenue sur RV-… et rendue : … ». |
| Compensation passée après un événement | Set-off after a bar | alert `set_off_after_bar` (P0) | M2c-7d-2 (plan §6.3): a set-off posted at a debit that an event recorded afterwards (a judgment learned late, a death, a seizure) shows barred at that date; the amount is the ledger's settlements of the barred documents; counsel says whether it is kept or given back — M2c-7d-3: « Compensation maintenue » (`public.record_set_off_outcome`, table `set_off_outcome`, kind `kept`) stops the alert; giving it back is not built. (Review round 1) A set-off barred by the mandate's end alone and posted before that end was recorded is not alerted: the firm's rule takes the recording date as the date the firm knew of the end (OQ-93, for counsel); C. civ. 2008 makes valid what a mandatary does while unaware of the end. |
| Créance du cabinet à déclarer | Claim to declare | alert `claims_to_declare` (P0 from 15 days before its deadline), `private.client_claims_to_declare` (`deadline`, `deadline_basis` publication \| publication_missing \| exigibility), `private.client_procedure_facts` | M2c-7d-3 ([critic] L4, L8; PROC-02): for a client with a `proceeding_opened` or `liquidation` in effect, each open invoice born before the opening and each open advance whatever its birth, not named by a declaration; the deadline two months after the BODACC publication (R622-24) for a claim born before the opening, two months after its exigibility (L622-24 al. 6; an advance's date, règle du cabinet) for one born after. Declared to the mandataire judiciaire, to the liquidator in liquidation (L641-3). `advance_open` and `invoice_overdue` no longer list these documents. |
| Créances à déclarer | Claims to declare | the rows of the alert `claims_to_declare` on « Contrôles » (one per document), each a « Créance du cabinet à déclarer »; the event `claims_declared` (« Créances du cabinet déclarées au mandataire judiciaire (ou au liquidateur) », `private.declared_items`) names those declared, and a document it names leaves the list | M2c-7d-3; re-read as built at M2c-7's close-out (M2c-7f-2). Nothing is declared by Collectoo: the declaration itself is ops' (PROC-01, COMPLIANCE « Ops »). Only invoices and advances of a client with a proceeding opened or a liquidation in effect are listed; while listed, an advance is neither taken back nor requested (« avance à déclarer »). |
| Facture née après le jugement, impayée à son échéance | Post-opening unpaid invoice | alert `post_opening_unpaid`, `private.client_post_opening_unpaid` | M2c-7d-3 ([critic] L8): an invoice of a client in a proceeding or a liquidation born on or after the opening, unpaid at its due date, not declared; its privilege kept by informing the procedure's organ (L622-17 IV; L641-13 III in liquidation) — no deadline computed (OQ-92). Still listed by `invoice_overdue` in a proceeding (a claim paid at its due date, règle du cabinet), never in liquidation. Review round 2: a run's own invoice set off in full has no due date (paid with its run's payout); once the debit withheld that set-off, the debit's day stands for it (`private.invoice_withheld_on`, règle du cabinet) — here, and in `invoice_overdue` for a client with no opening. Review round 3: while its run's payout is not debited, once the client's invoice bar applies (a liquidation, the mandate's end, a seizure: `private.client_set_off_barred`) the payout no longer pays it — listed here from the day the bar was recorded (`private.client_set_off_bar_recorded_on`, règle du cabinet). M2c-7f-1 (H15): that day is the earliest recording among the invoice bars in effect (a seizure recorded before a liquidation dates it, and — review round 1 — is the bar the alert names as recorded that day, the strongest on a tie), and a withheld invoice is listed from the earlier of its debit's day and that day (never dropped on its debit's night); the alert's age stays the day its help names. |
| Reversement au client après sa liquidation | Payout after the client's liquidation | alert `payout_after_liquidation` (P0), `private.client_payouts_after_liquidation` (`in_file` \| `booked`, `cancellable`) | M2c-7d-3 ([critic] L11; PROC-03): a payout of a client in liquidation to an account that is not its liquidator's confirmed one, in its file with a requested date on or after the judgment, or debited on or after it and not returned (L641-9 I). |
| Suite d'un reversement après liquidation | Disposition of a payout after liquidation | `liquidation_payout_disposition` (`ratified` « Ratifié par le liquidateur » \| `repaid_to_liquidator` « Somme reversée au liquidateur »), `public.record_liquidation_payout_disposition` (« Enregistrer la suite ») | M2c-7d-3 ([check 1] gap 9; OQ-99): recorded by an administrator with its evidence, once per payout; what stops `payout_after_liquidation` — never elapsed time. Append-only, read by the servicer's money staff only. |
| Compensation maintenue | Set-off kept | `set_off_outcome` (kind `kept`), `public.record_set_off_outcome` | M2c-7d-3 (carried item 2): counsel's answer to `set_off_after_bar`, recorded by an administrator with its evidence; it stops the alert for that settlement; (review round 1) only for a settlement the alert names, by its rule (`private.settlement_set_off_alert`). Giving the sum back (a `client_credit` of cause `procedure`) is not built. |
| Relevé de reversement fr-4 | Remittance statement fr-4 | template `releve-reversement-fr-4`, payload `schema` 2 (`mandate_end`, `addressees`, `withheld_given_back`, an advance's `born_on`) | M2c-7d-3 (plan §6.2.8; [critic] L12, L13, M7-MONEY-5): drawn when the statement holds what fr-3 cannot word — the end of the mandate known at K (its cause, its date, the day the servicer recorded it, the payee then required), who it is addressed to (by role), a withheld set-off given back, an advance taken back with its date; otherwise fr-3's payload, unchanged. As of K: an event recorded after K changes no statement; (review round 1) an old « Tutelle ou curatelle » row counts as a tutelle from its qualification, the end dated by it (`private.client_event_known`). Each payload is drawn by its own template only (`private.remittance_documents_record`). |
| Paiement reçu après la fin du mandat | Payment received after the mandate's end | `payment.review_reason = client_mandate_ended`, `private.client_end_event`, forward reason `mandate_ended` | M2c-7d-1 (founder Q10 default): a payment of a file booked on or after the end (a death, a tutelle, a mandate end) is held, never allocated; « Reverser au client » forwards it without commission, or ops restore it to the payer. |
| Destinataire des lettres | Letters' addressee | `private.client_addressee` (role, name, address lines, copy) | M2c-7d-1 ([critic] L12, [check 1] gap 7): the client at its billing address; after a liquidation, a death or a tutelle the person recorded who acts for it; after a curatelle the client with a copy to its curator (the servicer's rule, OQ-94); none while that person is unknown (the repayment request refuses `recipient_unknown`). |
| Clé de nom | Name key | `private.epc_name_key` / `pain001.name_key` | M2c-7d-1 ([check 2] gap 4): the name as the pain.001 writer spells it (œ → OE, accents dropped, upper-cased, every run of other characters one space); null when a character outside Basic Latin is left. Compares a protected adult's account holder with the client's legal name. |

### 1.2 Claims and contracts

| Français | English | In code | Note |
|---|---|---|---|
| Créance | Claim | `account` (+ `claim_item`) | |
| Dossier | Case / account | `account` | The unit we service |
| Ligne de créance (facture, échéance, loyer) | Claim item | `claim_item` | Invoice, instalment, rent period, judgment head |
| Portefeuille | Portfolio | `portfolio` | |
| Bande de données / data tape | Data tape | `boarding_file` | |
| Date d'arrêté / cut-off | Cut-off date | `boarding_batch.cut_off_date` | Template `3.00` |
| Créance non performante (NPL / NPE) | Non-performing loan / exposure | — | CRR art. 47a |
| Crédit à la consommation amortissable | Consumer instalment loan | `claim_type = consumer_instalment_loan` | |
| Crédit renouvelable | Revolving credit | `claim_type = revolving_credit` | |
| Découvert | Overdraft | `claim_type = overdraft` | |
| Paiement fractionné (BNPL) | Buy now pay later / split payment | `claim_type = bnpl` | |
| Crédit immobilier | Mortgage credit | `claim_type = mortgage` | |
| Prêt professionnel | Professional / SME loan | `claim_type = professional_loan` | |
| Facture B2B / B2C | B2B / B2C invoice | `claim_type = b2b_invoice \| b2c_invoice` | |
| Loyers et charges | Rent and charges | `claim_type = rent` | |
| Prêt entre particuliers | Private loan between individuals | `claim_type = private_loan` | |
| Titre exécutoire | Enforceable title | `enforceable_title` | Judgment, order for payment with enforcement formula, notarial deed… |
| Jugement | Judgment | `account_event(kind = judgment)` | |
| Signification | Service (of a judgment) | `account_event(kind = judgment_served)` | |
| Régime juridique applicable | Applicable legal regime | `account.legal_regime` | e.g. `pre_ccd2`, `ccd2` |
| Tableau d'amortissement | Amortisation schedule | `schedule_line` | |
| Échéance | Instalment / due date | `schedule_line`, `claim_item.due_date` | |
| Échéance impayée | Unpaid instalment | ledger component `unpaid_instalment_*` | |
| Capital restant dû (CRD) | Capital outstanding | ledger component `capital_outstanding` | |
| Déchéance du terme | Acceleration | `account_event(kind = acceleration)` | |
| Mise en demeure | Formal notice (letter of demand) | `account_event(kind = formal_notice)` | Starts legal-rate interest (INT-01) |
| Garantie / sûreté | Collateral / security | `protection` | Template T4.1 |
| Hypothèque | Mortgage (security) | `mortgage` | Template T4.2 |
| Mesure de restructuration (forbearance) | Forbearance measure | `forbearance_measure` | Template `3.38`–`3.43` |

### 1.3 Amounts, interest, ledger

*M2c-7 close-out (M2c-7f-2, 2026-11-28):* the M2c-7 entries below — « Avance au mandant », « Avance de couverture », « Reprise des avances », « Avance passée en perte », « Règlement du client », « Demande de remboursement d'avance », the payee kinds (« Bénéficiaire exigé par les événements », §1.1), the set-off bars and « Créances à déclarer » (§1.1), and LG009 (§2.1, « Remitted reversals covered ») — were re-read against the migrations through `20261203090000`; « Avance au mandant » was completed (its recovery paths and bars) and « Créances à déclarer » added; the others state what is built.

| Français | English | In code | Note |
|---|---|---|---|
| Principal / capital | Principal | component `principal` | |
| Intérêts conventionnels | Contractual interest | component `contractual_interest` | |
| Intérêts moratoires / de retard | Late-payment interest | component `late_interest` | |
| Taux d'intérêt légal | Legal interest rate | `public.rate_value` of `rate_index = legal_rate_consumer_creditor \| legal_rate_other` | Two rates per semester (INT-02, CMF L313-2): one row per semester from its arrêté, quoted (M3a-1, 2015-H1 → 2026-H2) |
| Taux de la BCE (opérations principales de refinancement) | ECB main refinancing operations rate (MRO) | `public.rate_value` of `rate_index = ecb_mro` | Observations: the rate an Official Journal C notice gives « on 1 <month> » (one-day rows, never an interval); L441-10 II reads the 1 January / 1 July one (M3a-1, 2019-H1 → 2026-H2) |
| Indice de taux / valeur de taux | Rate index / rate value | `public.rate_index` / `public.rate_value` | Reference data, read by every signed-in user, written by migrations only (`make rates` from `worker/rate_tables/*.yaml`); append-only, a correction supersedes a row (`revision`, `supersedes_id`, `reason`); `rate_micro` = integer micro-percent; `recorded_at` = when it became known |
| Barème des taux (lecture) | RateBook | `collectoo_worker.engine.rates.RateBook`; SQL twin `private.rate_at` | `value(index, day, known_at)`: the current row covering the first day of the day's semester, or `Missing(index, semester)` — never a guess (ADR-0015) |
| Taux du semestre non chargé | Missing semester rate | alert `rate_next_semester_missing`; `public.rate_semesters_missing` | From 1 June / 1 December for the next semester; P0 from the semester's first day (design §6.5) |
| Majoration de 5 points | +5-point increase | rule `l313_3_increase` | 2 months after the judgment is enforceable (INT-03) |
| Pénalités de retard (B2B) | Late-payment penalties | component `late_penalty` | INT-08 |
| Indemnité forfaitaire de 40 € | €40 flat recovery indemnity | component `b2b_flat_indemnity` | D441-5 |
| Indemnité de défaillance | Default indemnity (consumer credit) | component `statutory_indemnity` | D312-16 / D312-17 |
| Accessoires | Accessories (interest, fees, costs) | — | R124-4 breakdown |
| Frais de recouvrement | Recovery fees | — (no component) | Never debtor-chargeable without a title (CPCE-09): no `recovery_fee` component exists and a rule pack naming one is refused (M3a-2, design §3.3 #4). No pack rule posts a cost: a cost component (`procedure_cost`, `enforcement_cost`) is declared only with `requires: enforceable_title`, and is posted only from an act with its evidence (M3a-3), never from a pack amount |
| Dépens / frais taxables | Taxable legal costs | component `procedure_cost` | |
| Anatocisme / capitalisation | Capitalisation of interest | rule-pack `capitalisation` | INT-04, INT-06; `false` forced for consumer credit and mortgage, and for B2B in v1 (M3a-2 validator) |
| Barème (règles de calcul) | Rule pack | `private.rule_pack` (`<claim_type>.<legal_regime>`), file `worker/rule_packs/<pack>/<effective_from>.r<revision>.yaml`, schema `rule-pack/1` | Data, not code (ADR-0005, ADR-0015 « Rule packs »): a closed vocabulary, its rules citing quoted texts; refused at load and in CI by the §7.6 validators, each with a named error (M3a-2). Not every legal constraint is validated yet: what is not rests on each pack's golden cases (ADR-0015, M3b) |
| Version de barème | Rule-pack version | `private.rule_pack_version` | One row per file, from the migration `make rule-packs` generates; never changed once inserted; a correction is a new revision; `compute_sha256` (what the engine computes from) and `document_sha256` (the file) |
| Barème validé | Validated rule pack | `public.rule_pack_validation` | Only by the founder's signed golden cases, never by Claude; never in the YAML (M3a-2: none yet). Since M3a-4 CI refuses a migration writing a validation unless it is exactly the rendering of an entry the founder signed in the claim type's `SIGNOFF.yaml` |
| Cas de référence | Golden case | `worker/tests/golden/<claim_type>/<case>.yaml` (schema `golden-case/1`) | A file's inputs, the conventions it is computed under, the date and the expected décompte lines, to the cent; TO_VALIDATE until the founder sets it VALIDATED and signs it in `SIGNOFF.yaml` (M3a-4). A new case is a new file; the runner prints a French line per difference |
| Recalcul (rejeu) | Replay | `collectoo_worker.engine.replay.replay` (`engine-1`) | One file from its servicing start to a date, from its facts, its rule pack and the rate tables: décompte lines, the target ledger at each posting date, the target split of each payment, statuses, limitation dates, the inputs hash. Pure: no I/O, no clock, no float (M3a-4) |
| Ligne de calcul (segment économique) | Economic segment | `SegmentLine` | A period of one interest stream on one item with the same base, rate, year length and state, rounded half-up to the cent once (design §8.2, §8.4) |
| Plan de comptabilisation | Posting plan | `collectoo_worker.engine.plan` | What to reverse and post, each at its own date, so the ledger equals the replay's target; empty when nothing changed (M3a-4). It restates allocations too, which waits for M3c-2; the engine's own entries are planned by `collectoo_worker.engine.posting` (M3c-1), which nothing calls yet |
| Date de comptabilisation | Posting date | `engine.posting.dates` | A date an accrual may carry: our start, each payment's date in the ledger and its return's, each capitalisation, each close, the day a file is hors calcul from (a forfeiture's excepted), the end of the client's mandate, the first day a version not active would govern; nothing after the last two. The accrual of that date holds the interest of the days before it (M3c-1) |
| Part d'une écriture d'intérêts | Accrual part | `engine.plan.Part` | What one accrual books of one economic segment (its days, base, rate) or of one instalment; the parts of an entry add up to its lines (M3c-1) |
| Intérêts déjà payés, correction en attente | Floor | `engine.posting.floor` | A correction never goes below what payments took: what they took beyond the lawful interest of their day stays booked and waits, with its amount (M3c-1) |
| Montant à comptabiliser | Target | `engine.posting.Target` | What was to book of a receivable whose books payments keep at something else; a file without a calculation starts from it, never from what is booked there (M3c-1) |
| Calcul bloqué / provisoire / hors calcul | Blocked / provisional / hors calcul | `Status.state` | Bloqué: an input missing for an item and component (notice, due date, rate clause…). Provisoire: a published rate missing from a semester, lines stop there; or a loan's table replaced by a recorded rescheduling whose own table is not imported since that fact was recorded, nothing of the loan computed from it but the imputation of payments on what was due the day before, the capital not yet due then held (`schedule_replaced`, M3b-4 review rounds 5 and 6); likewise from a replacement dated on an imported table's first due date, which may have put that table in place or replaced it on its first day (`schedule_same_day_replacement`, review round 7; a table rebuilt from the contract's terms is the contract's, replaced: `schedule_replaced`, review round 8). Hors calcul: frozen from an event (judgment, liquidation, measures…) or out of the pack's coverage |
| Simulation d'un barème | Rule-pack dry run | `private.rule_pack_dry_run`; `collectoo_worker.jobs.engine.dry_run` | A replay of a servicer's files without posting (design §7.7.3); until the engine exists the stub records « no engine yet » (`no_engine`) |
| Mise en service d'un barème | Rule-pack activation | `private.rule_pack_activation`; `public.activate_rule_pack_version` | Per servicer, by its admin at aal2, after a completed dry run and the founder's validation; once; idempotent |
| Barème du dossier | Account's rule pack | `public.account.rule_pack_code` | `<claim_type>.<legal_regime>`, set when the account leaves `staged` (confirmation), never changed (the regime never changes, CCD-01) |
| Fait de calcul | Calculation fact | `public.account_event` (M3a-3; « Faits de calcul » on the file page, M3b-1) | A dated, evidenced fact the engine reads: mise en demeure (`formal_notice`, legal date = its receipt when known), déchéance du terme (`acceleration`, naming its notice when ops know it — a live notice of the file dated on or before it; whether a notice and its delay are required, and so whether the acceleration is justified, is the pack's and the engine's: §7.5, OQ-101), procédure collective ouverte / clôturée, recevabilité / mesures de surendettement, délai de grâce (`judicial_delay`), jugement, caractère exécutoire, décision du JEX, déchéance des intérêts, rééchelonnement, reconnaissance, demande en justice. Append-only: a correction is a voiding event with a reason. An admissibility or an opening comes only with its hold (`account_hold_id`) |
| Conditions du contrat | Contract terms | `public.contract_terms` (schema terms-1) | Per file or item, never time-sliced: the rate as written, its type and day count, the late rate or margin, the indemnity and capitalisation clauses, what the seller already charged (`seller_included`); a correction supersedes the current row |
| Clause de pénalités du client (CGV) | Creditor terms | `public.creditor_terms` | `cgv_rate` (the rate as written) / `legal_rate_multiple` (« N × le taux légal », N as written in `cgv_legal_multiple`, M3b-1) / `no_clause` / `unknown`, for the invoices issued from a date; never re-rates an earlier invoice (design §2.2 #5) |
| Accessoires réclamés | Claim policy | `public.claim_policy` | What the mandate claims (R124-3 1°): an explicit choice per engine component, per mandate / portfolio / file / item, versioned and prospective; a waiver from origin only lowers; no row: principal and the seller's figures only |
| Titre exécutoire | Enforceable title | `public.enforceable_title` | Jugement, injonction de payer, acte notarié, with its enforceable date and evidence: the only basis for a cost component, whose act is another document of the file (CPCE-09). Not voided yet (ADR-0015 « Left open ») |
| Échéancier (lignes) | Schedule lines | `public.schedule_line` | Imported by ops (`public.import_schedule`: a whole table, the contract's or the one a recorded rescheduling (or a plan or measures: M3b-4) put in place, a document of the file, the next `schedule_version`; the loader reads each loan's latest) or rebuilt at each replay from the terms' `principal_minor` (never stored); immutable (M3b-3) |
| Paiement non imputé | Money pending | `engine.facts.PendingMoney` (`Facts.pending`) | Money linked to a loan file but not yet allocated, read by the packs whose acceleration reads a notice (M3b-3, brief B3): payments matched or partially allocated, unmatched with the file as a candidate, the rest held on another file of the same debtor, direct payments requested or refused and not classified; in no figure |
| Paiement direct refusé classé | Refused direct payment settled | `public.direct_payment_settlement` | Ops classify a direct payment refused at booking (« non reçu », or recorded again and booked): no longer money pending (`public.settle_refused_direct_payment`, M3b-3) |
| Lecture (déchéance du terme) | Notice reading | `engine.readings` | One way of reading an input the file does not date when deciding whether a notice was left without effect; an acceleration counts only when every reading gives it, else « indéterminée » (M3b-3, brief B2) |
| Premier incident de paiement non régularisé | First unregularised incident | `engine.replay._walk` | A consumer loan's forclusion anchor (C. conso R312-35), the professional loan's prescription anchor too: the due date of the oldest instalment the arrears still cover, the payments imputed on the oldest instalments, each from its own date (a bank payment's booking date), what our opening owes read by component and as one sum, the earlier date (OQ-121); a payment later returned never paid its instalment; read on the schedule in force only, before our start too, never before the restart that put it in place; a reading our records stop before it dates one (a table replaced by one not imported, hors calcul, our servicing ended) says « not read », never « none » (M3b-4; review round 8) |
| Report de la forclusion | Forclusion restart | `engine.replay._forclusion_start` | R312-35: the first rescheduling recorded with its signed agreement and each plan or measures decision, before the loan's first acceleration, while the forclusion is not acquired, move its start to the first unregularised incident after them; each other case noted on the card; when the recorded schedule cannot say the start, no forclusion date is given (M3b-4) |
| Régime CCD2 | CCD2 regime | `account.legal_regime = consumer_credit_ccd2`; pack `consumer_instalment_loan.consumer_credit_ccd2` | Consumer credit concluded from 2026-11-20 (ord. 2025-880 art. 99); the pre-CCD2 pack covers contracts before that day (`coverage.contract_date_before`) (M3b-4) |
| Personne publique | Public body | `public.party.public_body` | B2B accessories hors calcul (design §1); set by ops |
| État de calcul du dossier | Engine state | `private.engine_state` | M3a-3 writes one reason: `legal_date_missing` (« date légale à saisir »), a surendettement or collective-proceeding hold without its legal date; while it is set the ledger refuses the file's engine entries (`LG010`) |
| Garde du moteur | Engine guard | SQLSTATE `LG010`, Python `EngineGuardError` | The ledger's refusal of an engine amount the law or the vocabulary refuses (design §3.3) |
| Calcul du dossier (« Solde et calcul ») | Engine summary | `public.account_engine_summary` (M3b-1); `public.account_calc_card` | Each confirmed file's figures through today beside the ledger's (« dont comptabilisé », « couru, non comptabilisé »), its status (à jour / provisoire / bloqué / hors calcul) and its pack's state; an interest stream without a mise en demeure recorded with its document, or none received after the due date (one without its receipt date, or every one received on or before it) bears 0 and says why in a note, the file still « à jour » (M3b-2, « 0 with the reason »); « Calcul indicatif » while the pack is to validate, « Solde dû » only for a validated, activated pack and a file à jour (`final`). A cache the worker rebuilds (`engine` queue, nightly): never posted, never a figure the debtor is told |
| Dossier à recalculer | Dirty file | `private.engine_summary_dirty` | A file whose facts, holds, ledger, CGV or claim policy changed since its summary (a stamp); the summary job computes it again within seconds |
| Pièce du dossier | File document | `public.document` with `account_id` | The only evidence of a notice, an acceleration, a judgment, its enforceability or an enforceable title (M3b-1); the client's documents (mandate, CGV) prove the client's terms and claim policy |
| Décompte | Itemised statement of account | `statement` (engine output) | Used in letters, portal, bailiff files. A décompte « au D » holds the days before D (design §8.3); its lines come from the replay (M3a-4), the document with M3c-3 |
| Imputation des paiements | Payment allocation | `allocation_order` (rule pack), `ledger_entry(entry_type = allocation)`, one entry per (payment, account) | INT-09; ADR-0013 |
| Quittance | Receipt | `receipt` | CPCE-07; template `quittance-fr-3` (M2c-2) adds the issuer block (SIREN, RCS, registered office, legal form and capital; C. com. R123-237/238); a stored receipt keeps its template and bytes |
| Reversement | Remittance to the client | `remittance_run` | CPCE-08 |
| Relevé de reversement | Remittance statement (PDF + CSV) | `remittance_statement` | C. civ. 1993; M2c-5 |
| Compte dédié aux fonds de tiers | Client money account | `bank_account(purpose = client_funds)`, book `client_money_cash` (5120) | CPCE-02; ADR-0013; one active per currency (founder #14, not the law; M2c-1); an IBAN has one purpose only |
| Compte propre du cabinet | Servicer's own bank account | `bank_account(purpose = own)`, book `own_cash` (5122: the movements the dedicated account shows, not the own account's balance) | M2c-1, ADR-0014; statements not imported |
| Fonds du compte dédié / fonds du cabinet | Dedicated-account fund / servicer's fund | `ledger_book.money_of = client` (5120, 4710, 4670, 4679) / `= servicer` (5122, 4111, 4112, 44571, 44574, 4689, 7060, 6270, 6780; M2c-7c-1: 419, 7714) | Each closed in every entry (I2′); ADR-0014 |
| Sommes revenant au cabinet sur le compte dédié | Servicer's share on the dedicated account | book `due_to_servicer` (4679), mirrored by `due_from_client_funds` (4689) | The only crossing between the funds (I12) |
| Approvisionnement du compte dédié | Top-up from the own account | `bank_transfer(kind = top_up)` (our `TOP…` id), `ledger_entry(entry_type = servicer_top_up)` | Ordered by ops (M2c-1) or every hour by Collectoo (M2c-7e-1), booked from the credit carrying its `TOP…` id: while ordered, or in a file of the own account |
| Approvisionnement automatique | Automatic top-up | `private.order_due_top_up` (pg_cron `servicer-top-ups`, minute 37, one `top_ups` message per servicer: `private.queue_top_ups`); `ordered_by` null | M2c-7e-1 (design §13 #4): what the servicer owes the dedicated account — Σ 4679 + the sweeps ordered or in a file − the top-ups ordered or in a file (`private.top_up_needed`), when above zero — ordered from the own account chosen in « Facturation » (« commandé automatiquement »); none chosen: alert `top_up_account_missing`; three misses in a row or a failure: alert `top_up_order_failed` (`private.top_up_order_state`) |
| Fichier du compte propre | Own-account top-up file | `transfer_file` whose debtor is an `own` account; `public.generate_top_up_file`, `public.cancel_top_up_file` | M2c-7e-1: a pain.001 of the own account's ordered top-ups (debtor the own account, creditor the dedicated one, each under its `TOP…` id); no cash check (`cash_check = {"own_account": true}`); only top-ups, and top-ups only there (`private.transfer_file_item_guard`); cancelled before or after download whatever the switch (no client is paid twice by it) |
| Période où le cabinet devait de l'argent au compte dédié | Shortfall period | `private.servicer_shortfall_period`; `public.servicer_shortfall_periods` (« Comptes bancaires ») | M2c-7e-1 (OQ-38: durations logged): opened by the hourly job when Σ 4679 > 0, its peak kept, closed at the first run that finds nothing owed; never deleted nor lowered |
| Rattacher à TOP… | Book a credit as a given top-up | `public.book_top_up_credit`, `public.top_up_credit_options` | M2c-7e-1 ([check 1] gap 12): a credit from the own account that lost its `TOP…` reference, booked as the open top-up of exactly its amount ordered from that own account (« Débits et retours »; review round 1: never another own account's) |
| Approvisionnement annulé puis exécuté | Cancelled top-up executed after all | `bank_debit_review.reason = top_up_cancelled_credit` | M2c-7e-1 ([critic] M7-MONEY-4): the credit of a cancelled top-up waits for ops; « Approvisionnement par le compte propre » books it with no transfer: it pays what the servicer owes, so a top-up re-ordered meanwhile is beyond it — cancelled if not executed, otherwise swept back with the next file (review round 1) |
| Virement au compte propre | Sweep | `ledger_entry(entry_type = servicer_sweep)`, `bank_transfer(kind = sweep)` (`SWP…`) | Ordered in a transfer file, S = max(0, −Σ4679 − Σ sweeps ordered or in a file), recomputed at each file (M2c-6a); booked at its debit (M2c-6b) |
| Virement ordonné | Ordered transfer | `bank_transfer` (`payout` RMT, `refund` RFD, `sweep` SWP, `top_up` TOP): `ordered → in_file → booked → returned`, or `cancelled`; back from `in_file` to `ordered` when its file is superseded or failed before download (once downloaded, its payouts and refunds are re-issued instead when the file is cancelled: « Virement réémis » — off until M2c-6b (ADR-0014 M2c-6a round 5; OQ-81): `bank_booking_required`) | What was ordered never changes (payee frozen at approval); M2c-6a |
| Virement réémis | Re-issued transfer | `bank_transfer.replaces_transfer_id` (the chain of what one payout or refund was ordered as) | A downloaded file cancelled whole: each payout and refund in it is cancelled and ordered again under a fresh end-to-end id; its run and refund point at the new one (M2c-6a review round 3); off until M2c-6b with the cancellation after download (round 5) |
| Fichier de virements | Transfer file | `transfer_file` (`TF-AAAA-NNNNNN` = MsgId), its items `transfer_file_item` (PmtInfId, execution date), its downloads `transfer_file_download` | pain.001.001.09 by default, .03 per `bank_account.pain_version`; one live file per paying account; M2c-6a |
| Contrôle de trésorerie | Cash check | `private.transfer_cash_position`: last imported closing balance − later debits − transfers in flight (downloaded or sent, no debit seen) − manual refunds pending | ≥ CtrlSum at generation (the sweep left out first); M2c-6a |
| Vérification du bénéficiaire | Verification of payee | `payee_name_check` (`no_match` / `close_match`), blocker `payee_name_mismatch` | Reg. 260/2012 art. 5 quater; cleared by another person (four eyes); M2c-6a. Review round 2 (S1): it follows the client's IBAN — every current payout account of the client with that IBAN is blocked, the check stays open until none carries it, and none of who recorded it or proposed (even in a proposal rejected since) or confirmed that IBAN for the client clears it; closed by a replacement with another IBAN, it reopens if the flagged IBAN becomes current again (round 3) |
| Remboursement dans le fichier | Refund in the transfer file | `refund_request.execution_mode = file`, its `transfer_id` | Never executed by hand; booked by its RFD debit (M2b-6 link); M2c-6a |
| Frais bancaires du compte dédié | Bank fee on the dedicated account | `ledger_entry(entry_type = bank_fee)`, book `bank_fees` (6270) | The servicer's cost (founder #9) |
| Perte à la charge du cabinet | Servicer's loss | `ledger_entry(entry_type = servicer_loss)` (a return beyond its payment, OQ-34), `advance_write_off`; book `servicer_losses` (6780) | Never a client's |
| Avance au mandant | Advance to the client | `ledger_entry(entry_type = client_advance)`, book `client_advance_receivable` (4112) | Covers a remitted collection that came back (M2c-7a: « Avance de couverture », cause `remitted_reversal`); recovered by 7b (« Reprise des avances », only under the mandate's claw-back clause), by the client's own payment (« Règlement du client », 7c-1) or after a repayment request (7c-2), or passed as a loss (« Avance passée en perte »); never taken back while a bar stands (a liquidation, a mandate end, a seizure, and for advances a proceeding: 7d-2); never requested while a proceeding or a liquidation stands (`in_proceeding`, whatever the advance's birth) nor when it was born before the opening (`before_opening`); after a mandate end, or while a seizure stands, the claw-back clause no longer applies and the advance is recovered by a repayment request (founder Q9 a, Q12 a; pgTAP 046b sr1) — re-read as built at M2c-7's close-out (M2c-7f-2; corrected in its review round 1). Open: its amount less its settlements of every kind, 0 once its entry is reversed (`private.advance_open`); its mandate the one set at its insert (`private.advance_mandate`); born on its entry's date (`private.advance_born_on`). Page « Avances » (Reversements) |
| Reprise des avances | Advance claw-back | `commission_settlement(document_kind = 'advance', kind = 'compensation')`, −4112 Da in the run's `client_settlement` | M2c-7b (ADR-0014 « M2c-7b »; design §9.6; founder #7): a run's settlement plan takes the client's open advances after its invoices, only under the claw-back clause of the advance's own mandate (« reprise sur les prochains reversements (art. … du mandat) »), only from that mandate's money — a remitted reversal's cover's own queue item (`client_advance`, or its reversal's) counts in that mandate, with its reversal; a double payout's or an overrun's in none, with the rows of no file it pairs with; what an unplanned payout of the run already paid of a line in none either (review round 1; the line insert guard checks the advance rows) —, oldest born first; never an advance of no single mandate (a repayment request), never one born before the client's proceeding (« Pas de reprise » on every page: `barred_proceeding`, `private.advance_recovery_of`; M2c-7c-1 review round 3: an advance without a claw-back clause is `barred_proceeding` too when born before a `proceeding_opened` or a `liquidation` recorded alone, `private.client_opening_date` — the client may not pay it, L641-3 al. 1); re-checked at the approval (`documents_changed`), posted at the payout's debit. While an approved or sent run takes it back (`private.advance_in_flight_run`) nothing reverses, releases or writes it off (`advance_in_flight`, `in_flight`) |
| Avance passée en perte | Advance written off | `ledger_entry(entry_type = advance_write_off)`: +6780 / −4112[c]; `commission_settlement(kind = 'write_off')` | M2c-7b: an administrator's decision (« Passer en perte », aal2), with a motif and its evidence (`advance_write_off_evidence`, read by money staff only), within what is open, never reversed (`LG003`). Collectoo stops claiming the amount; nothing is sent to the client: not a remission of the debt — never worded « abandon » nor « remise » toward the client (LEX-28). COMPLIANCE OQ-88 |
| Règlement du client | Client's payment to the servicer | `ledger_entry(entry_type = client_payment_own)` (« Enregistrer un règlement », `public.record_client_payment`: a transfer to the own account, on its evidence `client_payment_evidence`) or `client_payment_dedicated` (« Règlement d'une facture ou d'une avance du cabinet », `public.book_client_payment_line`: a `client_transfer_in` line of the dedicated account from the client's confirmed payout IBAN, booked on its line, its money the servicer's share 4679 until the next sweep); one `commission_settlement` per document part (`payment_own` / `payment_dedicated`) | M2c-7c-1 (ADR-0014 « M2c-7c-1 »; design §7.3, §12, §16): settles what the client designates (« Pièce de la désignation », `payment_designation_evidence`, or a dedicated line's label naming the invoice: C. civ. 1342-10 al. 1), else the **ordre par défaut** (invoices due on the payment's date by due date, then advances oldest born first, then the other invoices: founder Q4, COMPLIANCE OQ-89), each within its open part, never a document an approved or sent run settles (`in_flight`), never a claim born before the client's proceeding (L622-7 I: skipped, or held for the procedure when designated); the VAT of each invoice part moved to due (44574 → 44571) pro rata, all of it on the closing part; what exceeds what is open is a **trop-perçu**; a written-off advance the client designates is a **rentrée sur avance passée en perte**. (Review round 4) It settles only what existed on its date (the value date, or the line's booking date): an invoice issued, an advance born or a loss passed later is skipped by the default order — the money is then a trop-perçu, as it was that day — and refused when designated (`bad_date`, with that day; M2c-7f-1, H12: the latest of the refused documents' days). M2c-7f-1 (H11, MONEY-2): a proof whose file another proof of the client already recorded (the same file uploaded again: its SHA-256) is refused (`evidence_already_used`, naming that recording's day); a refund's proof may serve two documents, but the same file uploaded again for a document it already refunds is refused (a refund in parts on one proof document stays allowed). Not a debtor's payment: no `payment`, no receipt (CPCE-07) |
| Trop-perçu à rembourser / somme mise de côté pour la procédure | Credit owed back to the client | `client_credit` (cause `overpayment` / `procedure`), book `client_credit_owed` (419, Collectoo's label « Mandants — sommes à leur rembourser », per client) | M2c-7c-1 ([critic] M7-MONEY-10, L21; COMPLIANCE OQ-98): a client's money, not a debtor's (« Trop-perçu » below): what its payment to the servicer brought beyond what it could settle — one row per cause of a payment, their sum its −419 line; cause `procedure` for a designated pre-opening document (its `details` name it; review round 2: the opening is the earliest `proceeding_opened` or `liquidation` in effect, `private.client_opening_date`, C. com. L641-3 al. 1), for a designated advance passed as a loss that was born before the opening (review round 1, MONEY-1: never income) and for any surplus while a `proceeding_opened` or `liquidation` stands. Open: its amount less its refunds. Alerted `client_credit_owed` after 15 days, at once (P0) for a procedure; « Enregistrer le remboursement » (`public.record_client_refund`: `client_refund_own` +419 / −5122) on proof. The client space: « Trop-perçu du JJ/MM/AAAA : X € que le cabinet vous doit » under « Sommes que le cabinet vous doit », or « Somme reçue le …, mise de côté pour votre procédure collective » under « Sommes reçues pendant votre procédure collective » (never « vous doit »); staff pages word the latter « à rendre à la procédure » (review round 1, TUI-1, TUI-4). The date is the money's receipt, `received_on`: its payment's entry's `effective_date` (the value date, or the dedicated line's booking date), never the recording (review round 3); its refund is never dated before it (review round 4: `bad_date`, the receipt day in the detail; the sheet's date runs from it) |
| Demande de remboursement d'avance (DRA-…) / demandé le / retirer la demande | Repayment request (of an advance) | `advance_repayment_request` (number `DRA-AAAA-NNNNNN`, total, frozen `payload`, the letter's `document_id`, `withdrawn_at`) and its `advance_repayment_request_item` rows; the letter `advance_repayment_request_pdf` at `repayment-requests/<servicer>/<request>.pdf` | M2c-7c-2 (ADR-0014 « M2c-7c-2 »; design §7.3, §13 #5; COMPLIANCE OQ-95): a letter, not an invoice, asking a client to repay advances of the servicer that no claw-back clause recovers (« Demander le remboursement », `public.request_advance_repayment`); it moves no money — the client's repayment is a « Règlement du client ». An advance is **demandée** while a request not withdrawn names it and it is open: no run takes it back (the prepare leaves it to its request; the approval re-checks it: `documents_changed`); « Demandé le JJ/MM/AAAA (DRA-…) » on « Avances ». Never for an advance in flight, born before the client's opening (`before_opening`), while a proceeding or a liquidation stands (`in_proceeding`, whatever the advance's birth), under a claw-back clause that applies (after a mandate end, or while a seizure stands, the clause lapses and the request is the recovery: `private.advance_recovery_of`), not received by the client (`payout_not_received`: the payout that carried it came back and is not paid again) or requested in the last 30 days (a **relance** after them is a new request). « Retirer la demande » (with a motif, ops' own: no client reads it) ends it: the advance can then be taken back or requested anew, unless another request not withdrawn still names it (a relance withdrawn leaves the first); no expiry (founder Q20). While a request names an advance, a return that would cancel it (the double payout's, or an unplanned payout's coming back) is refused until the request is withdrawn (`advance_requested`). A client repaying on the dedicated account with the reference « DRA-… » in its label designates that request's advances (C. civ. 1342-10 al. 1). The client space lists « Demande de remboursement d'avances DRA-… du JJ/MM/AAAA : X € » with its letter (PDF), and « demande retirée le … » once withdrawn |
| Rentrée sur avance passée en perte | Recovery of a written-off advance | `advance_write_off_recovery`, book `written_off_recovered` (7714, Collectoo's label, pooled) | M2c-7c-1 (COMPLIANCE OQ-88; founder Q5 a): a client's payment that designates an advance passed as a loss repays it as income, capped at what was passed as a loss and not yet recovered (`private.written_off_available`; a guard); the advance itself stays settled by its write-off. (Review round 1, MONEY-1) Not when the advance was born before the client's proceeding opened (`private.document_client_payable` on the payment's date, L622-7 I al. 1): the part is then held for the procedure (`client_credit`, cause `procedure`), never income |
| Remboursement d'un avoir hors reversement | Credit-note refund from the own account | `client_refund_own` (+4111 / −5122), `commission_settlement(document_kind = 'credit_note', kind = 'refund')` | M2c-7c-1 (« Enregistrer le remboursement » on the credit note; founder Q7 a): recorded after the fact on the transfer's evidence (`client_refund_evidence`), within what the credit note still owes (`private.document_open`), never while a run in flight refunds it, never dated before the credit note's issue (review round 4: `bad_date`); `credit_refund_owed` stops |
| Encaissements à reverser | Pending remittance items | `private.remittance_pending` (allocations, forwards, their reversals, advances, returned payouts) | Fed by the 4670 trigger (M2c-1) |
| Comptabilisation d'une ligne bancaire | Bank line booking | `bank_line_booking` (one bank line → n entries of the funds; kinds `fee`, `top_up`, `loss`, `payout`, `sweep`, `payout_returned`, `sweep_returned`, … ; seq 1..n: a batch line has one per member) | M2c-1; payouts and sweeps from M2c-6b-1 |
| Débité | Debited (a transfer booked) | `bank_transfer.status = booked`: its debit read from the statement (its RMT/SWP id, or its PmtInf's batch line) and booked by the debit job; its run `booked` (« Comptabilisé ») | M2c-6b-1 |
| Revenu impayé | Returned unpaid | `bank_transfer.status = returned`: the payee's bank's return (a credit carrying the RMT/SWP id, once the debit is booked — flagged as a return by the bank, or read as one at import when it would have been a debtor's credit: M2c-6b-1 review round 4, OQ-84) booked (the remittance reversed, the charge a fee — from a line of its own only, never from a camt.053 entry the bank kept unsplit: rounds 6 and 7, OQ-84 (f)); the payout account `returned`; the payout's amount back in the queue as **one** `payout_returned` item, held to the R124-6 date of the run line it came from (the returned run's positive, live, dated line with the earliest latest execution date); that date follows it into the next run, and a breach of it is recorded « bloqué : virement revenu impayé » (`blocked_reason = 'payout_returned'`); paid again late, its statement line is « hors délai » for that cause (« virement revenu impayé, reversé à nouveau », `late_cause = 'payout_returned'`). The run stays `booked` (a returned transfer never changes status), so the client's summary lists it for good (`returned_runs`), with `repaid_by`: the number of the run whose live, booked line holds that `payout_returned` item, null until then. The client space reads « Virement revenu impayé le jj/mm/aaaa : son montant sera reversé par un prochain reversement » (error tone) until then, and « Virement revenu impayé le jj/mm/aaaa : reversé à nouveau par le reversement <numéro> » (neutral tone) once that run is booked | M2c-6b-1 (review legal-texts#1, #6, money-2; round 2 L1, L2) |
| Avance de couverture | Cover advance | `client_advance` (cause `payout_overrun`, `double_payout`, `remitted_reversal`): a payout beyond what the client was owed covered by the servicer (+4679 / −4670 ‖ +4112 / −4689) | M2c-6b-1. Cause `double_payout` (« Avance du cabinet » after one of our transfers executed outside its run, beyond what it could net: COMPLIANCE OQ-82): booked by ops from M2c-6b-2b, alerted `double_payout_open` until recovered or reversed since M2c-6b-2a; it keeps the bound that set its P (`p_bound`: items, queue, none). **Cause `remitted_reversal` posted since M2c-7a** (ADR-0014 « M2c-7a »; design §13 #1, #3): a reversal R of an allocation or a forward E already **remitted** — E a live line of a booked run that does not also hold R (a collection reversed in the same run as itself is a same-run pair, never remitted) — is covered by the servicer for E's line, in the transaction of the reversal (« Désimputer », a return), or at its run's booking when R was posted while the run was in flight; with the cancellation after download on, an item an unplanned payout paid is covered for what the live unplanned bookings paid of it, released when such a payout comes back. Its date: greatest(R's date, the date of the payout it covers) — never before that payout. Its key: `adv:<R>` at the reversal, `adv:<R>:<run>` at the booking, `adv:<R>:rel:<line>:<booking>` when a release posts the remainder again, `adv:<R>:cov:<md5 of the key>` from « Couvrir ». I23: the live covers of every reversal equal what was remitted of its entry (`LG009`) |
| Virement émis / reçu du compte propre / reçu d'un client | Our transfer out / own transfer in / client transfer in | `bank_transaction.kind = transfer_out / own_transfer_in / client_transfer_in` | Never automatically a debtor payment (M2c-1) |
| Paiement d'un débiteur relayé par le cabinet | Debtor payment relayed by the servicer | `own_transfer_in` released by `release_own_credit`: a `payment` (payer « Versement relayé par le cabinet », unmatched) and its `cash_in` | A debtor paid the own account; ops assign it (« Paiements à traiter »); OQ-69. Never a credit carrying our RMT/SWP id, nor one naming our PmtInfId without an end-to-end id (our transfer or lot coming back: `own_transfer_line`, M2c-6b-1 review round 3, OQ-84), nor one carrying our TOP id (our top-up, booked as « Approvisionnement par le compte propre »: `top_up_line`, round 4) |
| Paiement d'un débiteur relayé par le client | Debtor payment relayed by the client | `client_transfer_in` released by `release_own_credit`: a `payment` (payer « Versement relayé par le client », unmatched) and its `cash_in` | A credit from a client's confirmed payout IBAN that pays for a debtor (the client relays what a debtor paid it); never one already declared as paid to the client directly, nor one carrying our RMT/SWP id or naming our PmtInfId without an end-to-end id (the client's payout coming back, OQ-84). M2c-2 review; M2c-6b-1 review round 3 |
| Crédit citant notre référence | Credit citing our reference (in its label) | `bank_transaction.kind = label_reference`, its candidate `bank_transaction.reference_from_label`; the job's review `bank_debit_review.reason = label_reference`; the nightly's `label_reference_waiting` | M2c-7e-2 (plan §7.3, S24; COMPLIANCE OQ-84): a CSV credit, otherwise a debtor's or a client's, whose label (the « référence de bout en bout » column empty, absent or NOTPROVIDED) cites, as a whole token, the RMT, SWP or TOP end-to-end id of one of our transfers of that account (the payout of a booked run among them is kept, else the first such token of the label: a look-alike or another account's reference before it is ignored; with NOTPROVIDED a `/REF` of ours is such a token too, never the line's end-to-end id). Held: never a payment, never booked by the job, never a return by itself; every link refuses it (`label_reference_line`; `label_reference_top_up_line` when it cites our top-up); « À classer » says what it cites and that it waits; after two business days the nightly alerts it (« Libellé citant notre virement, à classer », marked « (prioritaire) » when the payout of a booked run is cited) until one of its exits is taken. On a CSV without a counterparty IBAN our own top-up's credit citing its TOP may be one (the page says it may be that top-up while it is ordered or in a file; cancelled, that Collectoo no longer awaits it; booked, that this credit is not it). M2c-7e-3: it leaves « À classer » only by one of its exits (« Sortie d'un crédit citant notre référence »), never by the page's other actions; « Contrôles » and the refusal name them by the candidate's kind. Review round 1: once it has left, « Traités » names what it became (no text says it still waits) and the statement's page says « Comptabilisé · … » (its booking) or « Comptabilisé · à affecter » (a payment); « Libérer » on a held copy names the exits of the transfer it cites (a top-up's never « retour ») |
| Sortie d'un crédit citant notre référence: « Oui, c'est son retour », « Règlement du client », « Paiement d'un débiteur », « C'est cet approvisionnement » | Exit of a credit citing our reference | (a) `bank_line_booking.kind` `payout_returned` / `sweep_returned` (`book_transfer_line`, class L); (b) `client_payment` (`book_client_payment_line` with `p_client_organization_id`); (c) `bank_own_credit_release` + `payment` (`release_own_credit`); the fourth `top_up` (`book_top_up_credit`) | M2c-7e-3 (plan §7.3, §7.4; ADR-0014 « M2c-7e-3 »): what ops classify a `label_reference` credit as, through the existing commands and rights (admins and ops managers at aal2). (a) The return of exactly the payout or sweep its label cites, at exactly its amount, with no fee (another transfer: `label_reference_transfer`; another amount or a fee part: `label_reference_amount`); a top-up has none. Booked, it counts as that transfer's return everywhere (the run's chain is « revenu », never « versé »; the payout re-queued). (b) The client's payment to the servicer: the client whose confirmed payout IBAN sent it, else the one ops name (« Client qui rembourse »; `client_required`, `client_unknown`, `client_mismatch`); our reference in its label is ignored. (c) A debtor's payment to assign: its payer the line's own name and IBAN (« Versement relayé par le client », no IBAN, when it comes from a client's confirmed payout account); « Traités » notes « Paiement d'un débiteur citant notre référence (vérifié par l'équipe) ». The fourth (founder Q15's added question, default a, still open): that top-up, when the credit cites our TOP still awaited, at exactly its amount, on a statement that gives no sending account. Each exit deletes the review, stops the nightly's alert and leaves the other exits refused |
| Commission / honoraires | Collection commission | `mandate_terms.commission_schedule` (`commission-1`), engine `remittance.commission` (`commission-1`), `commission_invoice` (M2c-4) | Charged to the client only (L111-8); CALCULATION_RULES §7 |
| Palier (barème) | Tier key of a commission rule | `rule.tier_key` in `commission-1` | Per (file, tier key) the commission is a function of its live lines: each priced by the version of its date, the tiers continuing across versions on the basis net of reversals (M2c-3 review) |
| Réserve d'arrondi | Rounding reserve | `compute(…, charges=, line_invoices=)`, `Part.held_minor` | One cent per invoice still open once the run's documents are issued, held back near the cap, so the TTC billed to a file never exceeds what it brought in (M2c-3 reviews) |
| Régularisation de paliers (changement de conditions) | Tier regularisation (change of terms) | `InvoiceLine.kind = regularisation`, `Part.retiering` | A change of a marginal grid re-tiers later collections when an earlier-dated one arrives or is undone: its own invoice line, net HT, no bands (M2c-3 second review) |
| Ordre des événements | Event order | `Line.event_key` (effective date, posted at, entry) | The order a run takes its lines in and runs are cut in; the encaissement date only chooses the terms version (M2c-3 third review) |
| Encaissement annulé dans le même relevé | Collection undone in its own run | `compute`: the pair taken out before pricing under `credit` | Charged 0 with no parts, on no invoice; priced under `keep` (the clause keeps the fee) (M2c-3 third review) |
| Date limite de reversement / exécution au plus tard | Remittance deadline / latest execution date | `remittance.deadline`, `private.remittance_deadline` | The shorter of the mandate's delay and one month from E (founder #2); executed the business day before the last business day on or before it (M2c-3) |
| Délai intenable | Unmeetable delay | `unmeetable` of `remittance.deadline` / `private.remittance_deadline` | The latest execution falls on or before E (a delay of 1 to 5 days); recorded so, not as a breach of the mandate's delay (M2c-4; OQ-71); its one-month dates still raise the J-5 / J-1 alerts and, once passed, the breach (M2c-4 review) |
| Jour ouvré (calendrier prudent) | Business day (conservative calendar) | `public.business_calendar` (scope `FR-conservative`) | Not a weekend, a French public holiday or a TARGET closing day; seeded 2026–2031 (M2c-3) |
| Taux de TVA | VAT rate | `public.vat_rate` (rule pack `vat/fr`) | Dated, with its legal reference; CGI 278 then CIBS L213-151 from 2027 (M2c-3) |
| Remise de dette / abandon | Debt forgiveness / write-off | `ledger_entry(entry_type = forgiveness)` | Template `3.42` |
| Écriture / extourne | Ledger entry / reversal | `ledger_entry`, `reverses_entry_id` | Corrections only by reversal |
| Relevé bancaire (CAMT.053) | Bank statement | `bank_statement` | M2b-2 |
| Ligne de relevé | Bank statement line | `bank_transaction` | M2b-2 |
| Détail du relevé (écriture non détaillée) | Statement detail of an entry kept unsplit | `bank_transaction.unsplit_details` (our details: id, direction, amount, in the file's order), `unsplit_detail_count` (every `TxDtls`, ours or not), `unsplit_batch_count` (`NbOfTxs`) | M2c-6b-2a: kept at import from the camt.053 itself, refused malformed (`line_invalid`) or changed on a re-import (`entry_detail_differs`); what ops' booking of such an entry rests on (M2c-6b-2b), never a transcription. A line imported before M2c-6b-2a has none (COMPLIANCE OQ-84 (f), OQ-85) |
| Virement hors reversement | Unplanned payout | `bank_line_booking.kind = 'unplanned_payout'` (and `unplanned_sweep`: « Virement au compte propre », the servicer's own share sent without a sweep of ours) | M2c-6b-2b: one of our payouts the bank executed outside its run (a cancelled payout executed late, a payout executed twice), or a debit to a client's registered payout IBAN with no transfer of ours, booked by ops (`public.book_transfer_line`): its remittance (+4670 / −5120); what it paid of the sums it was meant to pay that still wait (**P**: a cancelled run's released items, or a returned payout's item, net of their reversals, counted once across bookings — `private.unplanned_paid_item`) is netted in the client's next run, the bookings of one transfer never netting more than its amount together; the rest is an « Avance du cabinet » (cause `double_payout`). On the client's statement, the item the return of such a payout re-owes is « Virement exécuté hors reversement revenu » (nature reason `unplanned`). COMPLIANCE OQ-82 |
| Débit d'un reversement (par l'équipe) | Payout debit booked by ops | `bank_line_booking.kind = 'payout'`, `method = 'ops'`, its motif in `reason` | M2c-6b-2b: the same booking the debit job makes from our reference, made by ops when the line carries none of ours, carries our lot's, its entry is kept unsplit, or it exceeds our transfer by the bank's charge (S08: payout + fee); the entries and the run's settlement are the job's (`private.bank_booking_post_rows`), the motif is on the booking (and is the reason of the servicer's own fee and sweep entries, never of an entry a client reads) |
| Comptabiliser… (Débits et retours) | Book from the statement (ops) | `public.debit_queue.bookable_as` (`e`, `b`, `n`, `u`), `public.transfer_line_options`, `public.book_transfer_line` | M2c-6b-2c: the button of « À classer » on our transfer lines the import could not book; its sheet reads the line's options when it opens, says each proposal's effects as SQL returned them, and books with ops' motif (« Motif (ce que montre le relevé ou la banque) ») |
| Débit possible non comptabilisé | Possible debit not booked | `remittance_deadline_breach.blocked_reason = 'debit_unbooked'` | M2c-6b-2c (Q14's default, COMPLIANCE OQ-83): the breach row of a payout an unbooked line could be the debit of, written once that line is five business days old and no rule can book it as that payout's debit |
| Dépassement de délai non encore enregistré | Held deadline row (alert) | `payment_check_result.code = 'remittance_breach_held'` (`private.remittance_breach_held`) | M2c-6b-3b part 2 (CPCE-08): the nightly checks' alert on a booked run whose payout chain holds another transfer while its R124-6 row waits — for the paying account's statements to cover every business day from the chain's first execution to the date the line is held to (the days named, or a break in their balances), or for a line that may be another transfer's debit to be booked or classified (the line named); it resolves itself once the row is written or the statements show the client paid on time. An operational safeguard, not a legal deadline |
| Virement revenu (par l'équipe) | Return booked by ops | `bank_line_booking.kind` `payout_returned`, `sweep_returned`, `unplanned_payout_returned`, `unplanned_sweep_returned` | M2c-6b-2b: a return of our transfer the import could not book (no reference, an unsplit entry, a lot credit, or the copy of a payout executed twice: then the unplanned booking is reversed, its advance with it, and nothing is re-owed twice). M2c-6b-3a-2 review round 2: the copies of one run's payout are the transfers of its chain (a re-issue and the transfer it replaces): the return of the run's payout closes another transfer's open « Virement hors reversement » (the sheet names both), and when that copy comes back too its return is the run's payout's (`payout_returned` on its line, naming it) |
| Frais lus sur le relevé ; sens donné par le relevé | Charges read; direction given | `bank_transaction.charges_read`, `unsplit_direction_given` | M2c-6b-2b (COMPLIANCE OQ-84 (j)): whether a line's charges were read from the statement (a block seen and not read: false), and whether each detail of ours gave its own `CdtDbtInd`; a re-import compares every value the new file gives with the stored one, and only those |
| Frais relevés par la banque | Charges the statement records | `bank_transaction.charges_minor` | M2c-6b-2a: `Ntry/Chrgs` and its one `TxDtls/Chrgs` of a line that is its entry's only line (`Chrgs/Rcrd`, camt.053.001.04 and later), the bank's debit in the account's currency included in the entry amount; null otherwise — a camt.053.001.02 `Chrgs` (no direction given) included (COMPLIANCE OQ-84 (j)) |
| Encaissement | Cash received (one statement day) | `ledger_entry(entry_type = cash_in)` | ADR-0013 |
| Paiement | Payment (one debtor credit) | `payment` | M2-06 |
| Rapprochement | Reconciliation (match of a payment to a file) | `payment_match` (every assignment and unassignment, append-only) | M2b-3, rules R1–R6 |
| Paiement à traiter (file d'exceptions) | Exception queue | `payment.review_reason` not null, or `status = unmatched` | M2b-3, « Paiements à traiter ». A payment whose bank line carries one of our transfers' ids (`payment_queue.own_transfer_line`, made before M2c-6b-1 review round 4) is shown as our transfer coming back and never assigned (OQ-84) |
| Dossier proposé | Candidate file | `payment_match_candidate` (up to 3, with their signals) | M2b-3 |
| Mémoire des IBAN | IBAN memory | `private.payer_account_link` (files an IBAN paid) | Rule R4 |
| Désignation (imputation) | Designation of the debts paid | `payment.designation` (invoices the payer named) | 1342-10 « lorsqu'il paie » |
| Référence de paiement (RF) | RF creditor reference, ISO 11649 | `payment_reference` (RF + 14 digits, one active per account) | M2-06 |
| Reversement sans imputation | Forward to the client without allocation | `ledger_entry(entry_type = forward)` | Recall, ratification (1342-2) |
| Retour bancaire | Bank return, chargeback (a debit taking a payment back) | `bank_debit_link(kind = return)`: allocations reversed at the return date, then `ledger_entry(entry_type = cash_out)`; `payment.status = returned` | M2b-6, founder #13 |
| Remboursement au payeur | Refund to the payer | `refund_request` (our end-to-end id `RFD…`, entered in the bank as the transfer's « référence de bout en bout »), booked as a `cash_out` when its debit is on a statement (`bank_debit_link(kind = refund)`) | M2b-6, founder #8, #9, #11; 1302-1 |
| Remboursement revenu impayé | Refund bounced | `bank_debit_link(kind = refund_returned)`: the refund's `cash_out` reversed | M2b-6. On a credit naming one of our lots with no end-to-end id, only the refund that lot held alone (`private.pmt_inf_refund_back`; M2c-6b-1 review round 5, OQ-84); since round 6 whatever its end-to-end id (a PmtInfId of a file of the line's account handed out: `private.names_our_lot`); since round 7 such a credit is never relayed nor a top-up either, and a line of an entry kept unsplit holding a detail of ours takes no link at all (OQ-84 (g), (h)); since round 8 such a credit is a return at import (never a payment), and our refund's return in an entry kept unsplit is counted as ours (never linked automatically) |
| Débit à classer | Debit to classify | a `return` / `refund_out` line without `bank_debit_link`, and an unlinked `other_debit` line with the amount of a refund waiting for its debit on the same bank account (our refund executed without its `RFD…` reference); `bank_debit_review` says why the job left it | M2b-6, « Débits et retours » |
| Écart expliqué | Explained gap (not booked) | fees and other debits (`other_debit`; « frais ou à classer » on the statement page), lines ops explain (`bank_debit_link(kind = explained)`; never our refund, nor a return naming one of our payments, nor a line of our own transfers — our RMT/SWP lines, our batch lines, a credit naming one of our lots: `own_transfer_line`, M2c-6b-1) | Founder #20 |
| Doublon possible | Suspected duplicate (CSV) | `bank_transaction(kind = suspected_duplicate)`, decided by `bank_duplicate_resolution` (released / duplicate) | M2b-6. A held line carrying one of our transfers' ids is never released as a payment (`duplicate release refused: own_transfer_line`, M2c-6b-1 review round 4): it stays in « Doublons possibles » (round 5's wording). M2c-6b-2a review fixes (M1): a held debit of one of our transfers counts as its pending debit (a return of it waits, `return_debit_pending`); decided a duplicate, it is no movement and never counts, and the decision queues the debit job; a released line is read everywhere as the kind it was released as |
| Paiement direct au créancier | Payment made to the client directly | `direct_payment` → `ledger_entry(entry_type = adjustment, source_type = direct_payment)`: no client money moves | M2b-6, design §8.1 |
| Contrôles des encaissements | Nightly payments checks | `payment_check_run`, `payment_check_result` (violations, ageing alerts) | M2b-6, design §9 |
| Application d'un avoir | Credit note applied | `ledger_entry(entry_type = netting)` | 1347 (invoked by ops) |
| Règles d'imputation | Allocation policy | `allocation_policy` (accessory rank, unclassified amounts held or last; the legal order has no column) | M2b-4, founder #5 |
| Trop-perçu | Overpayment | what is left of a payment after allocation, in pooled 4710 tagged by the payment; `review_reason = overpayment` | Never passed to the client (founder #8) |
| Information du créancier | Creditor notification | `client_notification` (one per allocation, forward, reversal entry; one per held payment) | R124-5, CPCE-06 |
| Imputation annulée | Allocation reversed | `ledger_entry(entry_type = reversal)` of an allocation; `review_reason = allocation_reversed` | Ops decide next |

### 1.4 Collection process

| Français | English | In code | Note |
|---|---|---|---|
| Recouvrement amiable | Amicable (out-of-court) collection | `mandate_type = mandate_amicable` | CPCE R124-1 ff. |
| Recouvrement judiciaire | Judicial collection | `legal_procedure` | |
| Convention de recouvrement (écrite) | Written collection agreement | `mandate` | R124-3 |
| Premier courrier (R124-4) | First letter | `communication(first_letter = true)` | Mandatory mentions (CPCE-04) |
| Référence du premier courrier | First-letter reference | template block `first_letter_ref` | Repeated in every later step (CPCE-05) |
| Échéancier / plan d'apurement | Payment plan | `payment_plan` | |
| Promesse de paiement | Promise to pay | `promise_to_pay` | |
| Accord transactionnel | Settlement (with discount) | `payment_plan(kind = settlement)` | Within the client's envelope |
| Contestation / litige | Dispute | `dispute` | Creates a hold |
| Réclamation | Complaint | `complaint` | |
| Gel / suspension | Hold | `account_hold` | |
| Rappel (de dossier) par le client | Recall by the client | `account_hold(kind = recalled)` → closure | |
| Surendettement | Consumer over-indebtedness procedure | `account_hold(kind = surendettement)` | Banque de France (HOLD-01) |
| Recevabilité | Admissibility (of a surendettement file) | `account_event(kind = surendettement_admissible)` | Starts the suspension |
| Rétablissement personnel | Personal debt discharge | `account_event(kind = personal_recovery)` | Usually ends the claim |
| Procédure collective | Collective insolvency proceeding | `insolvency_proceeding`, `account_hold(kind = collective_proceeding)` | HOLD-02 |
| Sauvegarde / redressement / liquidation judiciaire | Safeguard / reorganisation / liquidation | `insolvency_proceeding.kind` | |
| Déclaration de créance | Proof of claim | `claim_filing` | |
| BODACC | Official bulletin of civil and commercial notices | `bodacc_watch` (later) | |
| Injonction de payer | Order for payment procedure | `legal_procedure(kind = injonction_de_payer)` | Later (B2B) |
| Procédure simplifiée de recouvrement des petites créances | Small-claims simplified procedure (< €5,000) | `legal_procedure(kind = small_claims)` | Later |
| Juge de l'exécution (JEX) | Enforcement judge | — | Can waive the +5 pts (INT-03) |
| Saisie-attribution / saisie des rémunérations | Bank attachment / wage attachment | `legal_procedure_event(kind = attachment)` | Bailiff acts |
| Prescription | Limitation period | `rule_pack.limitation`, `limitation_event` | Can be interrupted/suspended. Indicative dates, back office only (M3a-4). A B2B invoice has two (M3b-1 review round 2): C. com. L110-4's five years and, for the sums due for an operator's electronic communications services, C. postes et comm. électr. L34-2's one year from the due date (« l'usager », a professional customer too), which the engine interrupts only by a court claim (an enforcement measure also interrupts it but is not recorded yet; an acknowledgement is not counted, OQ-105); the file does not say whether the creditor is an operator, so both are given, the earlier the conservative bound (OQ-105). A B2C invoice (M3b-2) has C. conso L218-2's two years from the earlier of its issue and due dates (the law's start is the knowledge of the facts, which the performance of the services can characterise, Cass. 1re civ. 19 mai 2021 pt 7 — a date the file does not hold: à vérifier, OQ-104) and the same L34-2 year. Only a fact recorded with its document interrupts or restarts one, never the seller's tape (M3b-2); a credit note has none. The fact form words an acknowledgement's and a court claim's effect from the file's pack lines (`public.account_calc_card` `pack.limitation`) |
| Forclusion | Time bar (preclusion) | `rule_pack.limitation(type = forclusion)` | e.g. 2 years consumer credit (R312-35) |
| Lettre simple | Standard letter | channel `letter` | |
| LRAR | Registered letter with acknowledgement of receipt | channel `registered_letter` | |
| LRE | Qualified electronic registered letter | channel `lre` | Prior consent for non-professionals (LRE-01) |
| NPAI (n'habite pas à l'adresse indiquée) | Returned mail: not at address | `communication.status = returned` | Marks the postal contact point invalid |
| Consentement | Consent | `contact_consent` | Per contact point × channel × purpose |
| Courbe de recouvrement | Collection curve | analytics | By cohort and claim type |
| Taux de liquidation | Liquidation rate | analytics | Collected / boarded balance |
| ERC (estimated remaining collections) | Estimated remaining collections | analytics | Pricing (phase C) |

## 2. Modelling conventions

| Topic | Rule |
|---|---|
| Schemas | `public` (exposed through the API, RLS on every table; the browser writes only through `SECURITY DEFINER` RPCs), `private` (not exposed: flow runtime, queues, audit, LLM logs, channel health), `eba` (not exposed: Layer-1 staging/export) |
| Keys | `uuid` primary keys; natural keys as unique constraints |
| Tenancy | Every business row carries `organization_id` (servicing tenant) and, where relevant, `portfolio_id`. Client users see rows of portfolios whose `client_organization_id` they belong to, through `portfolio_access` |
| Money | `bigint` minor units + `currency char(3)`; rates `numeric(12,8)`; never floats |
| Time | `timestamptz` UTC; business dates `date` interpreted in Europe/Paris |
| History | Temporal tables (`valid_from`, `valid_to`, `recorded_at`) where the past must be re-read (contract terms, ownership, contact validity, valuations); `private.change_log` trigger on other core tables |
| Immutability | Ledger, communications, delivery proofs, rendered letters and receipts are append-only. Corrections = new rows (reversal, new version) |
| Provenance | Rows created by boarding carry `boarding_batch_id`; seller-declared values keep a `source` |

### 2.1 Ledger books

Double-entry, one `ledger_account` per (book, component, account) where relevant. Example flows:

| Event | Debit | Credit |
|---|---|---|
| Opening balance at cut-off (per component) | `debtor_receivable:<component>` | `owner_claim:<component>` |
| Interest accrual (engine) | `debtor_receivable:late_interest` | `owner_claim:late_interest` |
| Debtor payments of one statement day (`cash_in`) | `client_money_cash[bank account]` | `unallocated_payment` (pooled, no client) |
| Allocation of a payment to a file (`allocation`, one entry: cash and claim legs) | `unallocated_payment`; `owner_claim:<component>` | `client_payable`; `debtor_receivable:<item, component>` |
| Payment forwarded without allocation (`forward`) | `unallocated_payment` | `client_payable` |
| Refund to the payer, bank return (`cash_out`) | `unallocated_payment` | `client_money_cash[bank account]` |
| Credit note applied (`netting`) | `debtor_receivable:<credit item>` | `debtor_receivable:<invoice>` |
| Commission | `client_payable` | `servicer_revenue` |
| Remittance paid | `client_payable` | `client_money_cash` |
| Forgiveness / settlement discount | `owner_claim:<component>` | `debtor_receivable:<component>` |
| Correction | Reversal entry (`reverses_entry_id`) + new entry | |

`servicer_revenue` and `own_cash` are the only books that are Collectoo's money; everything else is held for owners (R124-2). In phase C the owner is an FCT and the same books apply.

**Remitted reversals covered (M2c-7a, ADR-0014 « M2c-7a »; I23).** For every reversal R, C(R) = T(R): T(R) is E's line amount when E is remitted (above), else what the live unplanned payouts paid of E (an attribution whose booking is not reversed), else 0; C(R) is the sum of R's live covers (`client_advance`, cause `remitted_reversal`, `cause_entry_id` = R, its entry not reversed). Checked at commit by two deferred constraint triggers (`ledger_entry_remitted_cover` on each reversal, `remittance_run_booked_cover` on a run set booked) and by `private.ledger_check_now()`: SQLSTATE **`LG009`** (« reversal … of an entry remitted to client … is not covered by an advance »; the worker's `RemittedReversalUncoveredError`), and every night (`remitted_reversal_uncovered`, the gap; `advance_ledger`, the open advances against 4112; `advance_open`, an advance not recovered after 30 days). `private.entry_remitted` says when the client received E (`paid_on`, `paid_how`: `paid` by a debited payout, `set_off` or `netted` by a run with nothing to transfer; null while a payout that came back is not paid again — the run's own, or one outside any run whose P had paid E, whatever else the run paid: `returned_via` `run` or `unplanned`, read per item through the attributions, `private.item_settled_at`; `unplanned` when payouts outside any run paid E in full and stayed paid while its run's own payout came back: dated by their debit, no run, since the later run that pays the returned net never carried E).

Since M2b (ADR-0013): client-money books (`client_money_cash`, `unallocated_payment`, `client_payable`) are closed in every entry, so cash = unallocated + owed to clients at every date; unallocated money is pooled and attributed to its payment by `ledger_entry.payment_id`; a correction (`adjustment`) no longer touches client money; what is left of a payment and an allocated receivable never go below zero (`LG007`).

## 3. Entity model (two layers)

Diagrams are split by area. Attribute lists are abridged to keys and the fields that matter for the design.

### 3.1 Tenancy, mandates, portfolios

```mermaid
erDiagram
    organization ||--o{ organization : "serves (servicer_organization_id)"
    organization ||--o{ membership : "has members"
    auth_user ||--o{ membership : "belongs to"
    auth_user ||--o{ portfolio_access : "is granted"
    organization ||--o{ portfolio : "services (organization_id)"
    organization ||--o{ portfolio : "is client of (client_organization_id)"
    portfolio ||--o{ portfolio_access : "grants"
    organization ||--o{ mandate : "signs as client"
    mandate ||--o{ mandate_terms : "versions"
    mandate ||--o{ portfolio : "covers"
    organization {
        uuid id PK
        text kind "servicer|creditor_client|fund|fct|management_company|depositary"
        uuid servicer_organization_id FK "null only for the servicer (tenant root)"
        text legal_name
        text siren
    }
    membership {
        uuid user_id FK
        uuid organization_id FK
        text role "admin|ops_manager|collector|client_admin|client_viewer"
    }
    portfolio_access {
        uuid user_id FK
        uuid portfolio_id FK
        text role
    }
    portfolio {
        uuid id PK
        uuid organization_id FK "servicer tenant"
        uuid client_organization_id FK
        uuid mandate_id FK
        text name
        text default_claim_type
    }
    mandate {
        uuid id PK
        uuid organization_id FK
        uuid client_organization_id FK
        text mandate_type "mandate_amicable|servicing_agreement"
        uuid signed_document_id FK
        date signed_on
        text insurance_clause_ref "R124-3 2° (M2c-2)"
    }
    mandate_terms {
        uuid mandate_id FK "ON DELETE RESTRICT (M2c-2)"
        date valid_from "never before today for a new version"
        date valid_to
        numeric commission_rate "superseded by commission_schedule"
        int remittance_max_days "R124-6 default 30"
        jsonb plan_envelope "max duration, min instalment"
        jsonb settlement_authority "max discount"
        jsonb commission_schedule "commission-1 (R124-3 3°)"
        text commission_clause_ref
        jsonb remittance_terms "remittance-1 (R124-3 4°)"
        text remittance_clause_ref
        uuid document_id FK "signed mandate or amendment"
        text schedule_sha256
    }
    organization ||--o| billing_identity : "is billed as"
    organization ||--o| servicer_billing_settings : "bills with (servicer)"
    organization ||--o{ client_payout_account : "is paid on (client)"
    organization ||--o{ client_status_event : "goes through (client)"
    billing_identity {
        uuid organization_id PK
        text legal_form "SNC|SCS|SARL|SA|SA_DIRECTOIRE|SAS|SCA|SE|EI|OTHER"
        bigint share_capital_minor
        text rcs_city
        jsonb registered_office "line1, line2, postcode, city, country"
        jsonb billing_address
        text vat_number "FR key = (12 + 3 x (SIREN mod 97)) mod 97"
        bool is_professional
        jsonb established_in "derived: country, mainland_france"
        bool in_liquidation
        bool entrepreneur_individuel "derived from legal_form"
        text invoice_acceptance_ref "CGI 289 VI"
        int version "compare and set"
    }
    client_payout_account {
        uuid id PK
        uuid client_organization_id FK
        char currency
        text iban
        text holder_name "as on the RIB"
        uuid evidence_document_id FK "the RIB"
        text kind "client|court_appointed"
        text status "proposed|active|returned|retired|rejected"
        uuid proposed_by
        uuid confirmed_by "never the proposer"
        text confirmed_via "client_portal|second_admin"
    }
```

Mandate terms (M2c-2, design §6.1, §8.1–§8.2): each version holds the commission schedule (`commission-1`: basis, rules
flat / marginal / bracket, minimum per file) and the remittance terms (`remittance-1`: frequency, netting and claw-back
clauses, payment term of a due invoice ≤ 45 days, hold-back reserved), each with its clause reference, and the signed
document. A version in force never changes (only its end may move, never into the past) and is never deleted; a new one
starts today at the earliest and ends the one in force that day (`set_mandate_terms`, compare and set on the latest
version). Validators in SQL (`private.commission_schedule_error`, `private.remittance_terms_error`) and Python
(`collectoo_worker.remittance.terms`, pydantic) agree on 5,000 generated cases each. Versions written before M2c-2 were
back-filled with one flat rule at their rate and no clause references: they read « incomplete » until new terms are set.
A boarding batch is confirmed only when the version in force is complete, both billing identities are complete, the
client is a professional established in mainland France and its accounts are in EUR (`private.batch_confirmation_blockers`).

### 3.2 Parties and contacts

```mermaid
erDiagram
    party_group ||--o{ party : groups
    party ||--o{ party_identifier : "identified by"
    party ||--o{ party_financials : "reports"
    party ||--o{ contact_point : "reachable at"
    contact_point ||--o{ contact_consent : "consents"
    party ||--o| portal_identity : "logs in as"
    party ||--o{ party_life_event : "has"
    party ||--o{ insolvency_proceeding : "subject to"
    party {
        uuid id PK
        uuid organization_id FK "servicer tenant"
        uuid client_organization_id FK "each client's debtor data stays separate"
        jsonb source_attributes "template fields kept for re-export"
        text kind "natural_person|legal_entity"
        text display_name
        text first_name
        text last_name
        date birth_date "template 1.07"
        uuid party_group_id FK
    }
    party_group {
        uuid id PK
        text seller_ref "template 1.00"
        text name "template 1.01"
    }
    party_identifier {
        uuid party_id FK
        text scheme "siren|siret|lei|national_id|seller_ref"
        text value
        text source
    }
    party_financials {
        uuid party_id FK
        date statement_date "template 1.21"
        text currency
        bigint total_assets_minor
        bigint turnover_minor
    }
    contact_point {
        uuid id PK
        uuid party_id FK
        text type "postal|email|phone|messaging"
        text value_normalised "BAN, E.164"
        text source "seller|debtor|enrichment"
        text status "unverified|valid|invalid|opted_out"
        date valid_from
        date valid_to
    }
    contact_consent {
        uuid contact_point_id FK
        text channel
        text purpose
        text basis "consent|legal_obligation|legitimate_interest"
        timestamptz given_at
        timestamptz withdrawn_at
        uuid evidence_id
    }
    portal_identity {
        uuid party_id FK
        text access_token_hash
        text verification_method
        timestamptz verified_at
    }
    party_life_event {
        uuid party_id FK
        text kind "deceased"
        date event_date
        uuid evidence_document_id
    }
    insolvency_proceeding {
        uuid id PK
        uuid party_id FK
        text kind "sauvegarde|redressement|liquidation|surendettement|retablissement_personnel"
        date opened_at
        text court
        text administrator
        date claim_deadline
    }
```

### 3.3 Claims, contracts, ownership

```mermaid
erDiagram
    portfolio ||--o{ account : contains
    account ||--o{ account_party : "involves"
    party ||--o{ account_party : "plays role in"
    account ||--o{ claim_item : "made of"
    account ||--o{ contract_terms : "versions"
    account ||--o{ schedule_line : "amortises"
    claim_type ||--o{ account : types
    claim_type ||--o{ rule_pack : "governed by"
    rule_pack ||--o{ rule_pack_version : versions
    rule_pack ||--o{ account : "rule_pack_code (set at confirmation)"
    rule_pack_version ||--o{ rule_pack_validation : "validated by the founder"
    rule_pack_version ||--o{ rule_pack_dry_run : "dry run per servicer"
    rule_pack_version ||--o{ rule_pack_activation : "active per servicer"
    account ||--o{ account_event : "has"
    account ||--o{ claim_ownership_period : "owned over time"
    portfolio_transfer ||--o{ claim_ownership_period : "creates"
    account ||--o{ forbearance_measure : "seller history"
    account ||--o{ limitation_event : "interrupts/suspends"
    account {
        uuid id PK
        uuid organization_id FK "derived from portfolio"
        uuid client_organization_id FK "derived from portfolio"
        uuid portfolio_id FK
        jsonb source_attributes "template fields kept for re-export"
        uuid claim_type_id FK
        text external_ref "template 3.01"
        text currency
        text legal_regime "pre_ccd2|ccd2|consumer_mortgage|commercial|civil"
        text status "see state machine"
        uuid boarding_batch_id FK
        date seller_limitation_date "template 3.29"
        text rule_pack_code "claim_type.legal_regime, set at confirmation (M3a-2)"
    }
    account_party {
        uuid account_id FK
        uuid party_id FK
        text role "borrower|co_borrower|guarantor|protection_provider"
        text capacity "consumer|professional|legal_entity"
        text liability "joint_several|several|capped"
        bigint cap_minor
    }
    claim_item {
        uuid id PK
        uuid account_id FK
        text kind "instalment|invoice|rent_period|judgment_head|loan_principal"
        text ref
        date issue_date
        date due_date
        bigint original_minor
    }
    contract_terms {
        uuid account_id FK
        date valid_from
        date valid_to
        date contract_date "template 3.02"
        text governing_law "template 3.03"
        numeric rate "template 3.14"
        text rate_index "template 3.18"
        int margin_bp "template 3.17"
        text day_count
        text payment_frequency "template 3.20"
        date maturity "template 3.07"
    }
    schedule_line {
        uuid account_id FK
        int seq
        date due_date
        bigint capital_minor
        bigint interest_minor
        bigint insurance_minor
        text source "imported|rebuilt"
    }
    claim_type {
        uuid id PK
        text code "consumer_instalment_loan|b2b_invoice|..."
        text family "bank_credit|civil_commercial"
    }
    rule_pack {
        text code PK "claim_type.legal_regime (private)"
        text claim_type_code FK
        text legal_regime
    }
    rule_pack_version {
        uuid id PK "uuid5 of pack, effective_from, revision (private)"
        text pack_code FK
        date effective_from "law time"
        int revision "knowledge time"
        text applies_by "accrual_day|contract_date|invoice_issue_date"
        jsonb content "canonical parse"
        text compute_sha256
        text document_sha256
    }
    rule_pack_validation {
        uuid id PK
        uuid version_id FK
        text golden_set_sha256
        text validated_by "the founder, never Claude"
    }
    rule_pack_dry_run {
        uuid id PK "private"
        uuid organization_id FK
        uuid version_id FK
        text outcome "no_engine|completed|failed"
    }
    rule_pack_activation {
        uuid organization_id FK "private; PK with version_id"
        uuid version_id FK
        uuid dry_run_id FK "completed"
        uuid validation_id FK
    }
    account_event {
        uuid id PK
        uuid account_id FK
        text kind "due|acceleration|formal_notice|judgment|judgment_served|judgment_enforceable|default_status|surendettement_admissible|collective_proceeding_opened"
        date event_date
        uuid evidence_document_id
        text source
    }
    claim_ownership_period {
        uuid account_id FK
        uuid owner_organization_id FK
        uuid servicer_organization_id FK
        text mandate_type "mandate_amicable|servicing_agreement|owned"
        date valid_from
        date valid_to
        uuid portfolio_transfer_id FK
    }
    portfolio_transfer {
        uuid id PK
        uuid seller_organization_id FK
        uuid buyer_organization_id FK
        date cut_off_date
        date transfer_date
        bigint price_minor
    }
    forbearance_measure {
        uuid account_id FK
        text type "template 3.39"
        date end_date "template 3.40"
        bigint forgiven_minor "template 3.42"
    }
    limitation_event {
        uuid account_id FK
        text kind "interruption|suspension"
        date event_date
        text legal_ref
    }
```

### 3.4 Collateral

```mermaid
erDiagram
    account ||--o{ account_protection : "secured by"
    protection ||--o{ account_protection : secures
    mortgage ||--o{ account_protection : "via deed"
    party ||--o{ protection : provides
    protection ||--o| collateral_property : describes
    protection ||--o{ valuation : "valued"
    protection {
        uuid id PK
        text seller_ref "template 4.00"
        text type "immovable|movable|financial_guarantee"
        uuid provider_party_id FK "T2.4"
        bigint guarantee_amount_minor "template 4.27"
    }
    account_protection {
        uuid account_id FK
        uuid protection_id FK
        uuid mortgage_id FK "T2.2"
    }
    mortgage {
        uuid id PK
        text seller_ref "template 4.43"
        bigint amount_minor "template 4.44"
        int lien_position "template 4.45"
        bigint higher_ranking_minor "template 4.46"
    }
    collateral_property {
        uuid protection_id FK
        text address "templates 4.03-4.06"
        text cadastre "template 4.07"
        text epc "template 4.16"
        text occupancy "template 4.17"
    }
    valuation {
        uuid protection_id FK
        text source "internal|external|court"
        bigint amount_minor
        date valuation_date
        text basis "market|liquidation|book|other"
    }
```

### 3.5 Ledger and payments

```mermaid
erDiagram
    ledger_account ||--o{ ledger_posting : "receives"
    ledger_entry ||--|{ ledger_posting : "balanced set"
    ledger_entry |o--o| ledger_entry : "reverses"
    account ||--o{ ledger_account : "has components"
    payment ||--o{ ledger_entry : "allocated by"
    payment ||--o{ receipt : "acknowledged by (versions)"
    bank_account ||--o{ bank_statement : "reported in"
    bank_account ||--o{ payment : "credited on"
    bank_statement ||--o{ bank_transaction : contains
    bank_transaction ||--o| payment : "debtor credit"
    payment ||--o{ payment_match : "matched"
    payment ||--o{ client_notification : "told to the client"
    ledger_entry ||--o| client_notification : "one per entry"
    allocation_run ||--o{ ledger_entry : "posts allocations"
    payment ||--o{ refund_request : "refunded by (one pending at a time)"
    bank_transaction ||--o| bank_debit_link : "classified as"
    bank_debit_link }o--o| payment : "returns or refunds"
    bank_debit_link }o--o| refund_request : "executes / bounces"
    bank_transaction ||--o| bank_duplicate_resolution : "held duplicate decided"
    account ||--o{ direct_payment : "paid to the client directly"
    direct_payment |o--o| ledger_entry : "adjustment"
    account ||--o{ payment_reference : "paid with"
    remittance_run ||--o{ remittance_line : contains
    remittance_line }o--|| ledger_entry : "posts"
    rate_index ||--o{ rate_value : "fixings"
    ledger_account {
        uuid id PK
        uuid organization_id FK
        uuid account_id FK "null for pooled books"
        text book "debtor_receivable|owner_claim|unallocated_payment|client_money_cash|client_payable|servicer_revenue|own_cash"
        text component "principal|capital_outstanding|contractual_interest|late_interest|statutory_indemnity|b2b_flat_indemnity|fees|insurance|procedure_cost|recovery_fee|off_balance_legal_claim"
        text currency
    }
    ledger_entry {
        uuid id PK
        text entry_type "opening|adjustment|cash_in|allocation|forward|cash_out|netting|reversal (M2); accrual|forgiveness|remittance|commission (later)"
        uuid payment_id FK "allocation, forward, cash_out and their reversals"
        date effective_date
        timestamptz posted_at
        uuid reverses_entry_id FK
        uuid rule_pack_version_id FK
        text idempotency_key UK
    }
    ledger_posting {
        uuid entry_id FK
        uuid ledger_account_id FK
        bigint amount_minor "signed, entry sums to 0"
        text currency
    }
    payment {
        uuid id PK
        uuid bank_account_id FK
        uuid bank_transaction_id FK "M2b-2"
        uuid account_id FK "null until matched, never staged"
        text channel "camt053|csv|psp"
        text method "sct|sdd|card|cheque|other"
        bigint amount_minor
        date booking_date
        text status "unmatched|matched|partially_allocated|allocated|refund_pending|refunded|returned"
        text review_reason
    }
    payment_reference {
        uuid id PK
        uuid account_id FK
        text rf "RF + 14 digits, mod 97"
        text status "active|retired"
    }
    receipt {
        uuid id PK
        uuid payment_id FK
        text number "Q-AAAA-NNNNNN: one per payment"
        int version "unique per payment; current = highest"
        text kind "original|update|void"
        uuid account_id "the file it is about (void: the file it cancels)"
        uuid recipient_party_id "the file's borrower"
        jsonb payload "built in SQL from the ledger; amounts as text"
        text payload_sha256
        uuid document_id FK "PDF in the private bucket"
        text pdf_sha256
        timestamptz known_at
    }
    bank_account {
        uuid id PK
        text purpose "client_funds|own (M2c-1)"
        text feed "camt053|csv (own: none)"
        text iban
        text currency
        text status "active|closed"
    }
    bank_statement {
        uuid id PK
        uuid bank_account_id FK
        text format "camt053|csv (= the bank account's feed)"
        text file_sha256 "one statement per file and bank account"
        text status "awaiting_upload|uploaded|imported|rejected|failed"
        date from_date
        date to_date
        bigint opening_booked_minor
        bigint closing_booked_minor
        jsonb counts "what the import did (amounts as text)"
        jsonb bank_check "I9 at import"
        jsonb warnings "missing statement, overlap"
    }
    bank_transaction {
        uuid id PK
        uuid statement_id FK
        text dedup_key UK "per bank account: t: e:<entry>#n c: h:"
        text entry_ref "camt.053 entry reference (Ntry/AcctSvcrRef)"
        text direction "credit|debit"
        bigint amount_minor "> 0"
        date booking_date
        text kind "debtor_credit|batch_unsplit|return|refund_out|other_debit|suspected_duplicate|psp_payout"
        smallint unsplit_ours "an entry kept unsplit: how many details are ours (M2c-6b-1 review round 6)"
        jsonb unsplit_details "M2c-6b-2a: those details as the statement gives them"
        integer unsplit_detail_count "M2c-6b-2a: every detail of the entry"
        integer unsplit_batch_count "M2c-6b-2a: NbOfTxs"
        bigint charges_minor "M2c-6b-2a: the Chrgs the statement records (one-line entry)"
        text counterparty_name
        text remittance_text
        text creditor_reference
    }
    client_notification {
        uuid id PK
        uuid client_organization_id
        uuid payment_id
        uuid ledger_entry_id UK "null for payment_held"
        text kind "payment_allocated|payment_forwarded|payment_allocation_reversed|payment_held|payment_forward_reversed|payment_returned"
        text reason "a code, never the ops motif: ops_correction|file_recalled|before_servicing_start|client_ratification|hold_blocks_allocation|bank_return"
    }
    refund_request {
        uuid id PK
        uuid payment_id FK
        bigint amount_minor
        text payee_iban "ISO 13616 checked; the payer's by default"
        text end_to_end_id UK "RFD + 12 hex"
        text reason_code "overpayment|currency_mismatch|no_mandate|unidentified|held_file|account_closed|partial_return|other"
        text status "requested|executed|cancelled|bounced"
    }
    bank_debit_link {
        uuid bank_transaction_id PK
        text kind "return|refund|refund_returned|explained"
        uuid payment_id FK
        uuid refund_request_id FK
        uuid cash_entry_id UK "cash_out, or the reversal of a refund's"
        text method "auto|ops"
    }
    direct_payment {
        uuid id PK
        uuid account_id FK
        bigint amount_minor
        date paid_on "the client's statement"
        uuid_array item_ids "the debts it names"
        uuid evidence_document_id FK
        text status "requested|posted|refused"
    }
    allocation_policy {
        uuid id PK
        uuid client_organization_id "null: servicer default"
        uuid portfolio_id "null: client scope"
        int version
        date effective_from
        text accessory_rank "before_principal|after_principal"
        text unclassified "last|held"
    }
    payment_match {
        uuid payment_id FK
        uuid account_id FK
        text method "rf_structured|rf_text|rf_body|item_ref|iban_memory|manual|rematch"
    }
    remittance_run {
        uuid id PK
        uuid client_organization_id FK
        date period_end
        text status
    }
    remittance_line {
        uuid remittance_run_id FK
        uuid account_id FK
        bigint gross_minor
        bigint commission_minor
        bigint net_minor
    }
    rate_index {
        text code PK "legal_rate_consumer_creditor|legal_rate_other|ecb_mro"
        text periodicity "semester|observation"
    }
    rate_value {
        uuid id PK "uuid5 of index, valid_from, revision"
        text rate_index FK
        date valid_from
        date valid_to "exclusive"
        int revision
        numeric rate_percent "as published"
        bigint rate_micro "integer micro-percent"
        text source_url "arrete or OJ C notice"
        text source_quote "verbatim"
        uuid supersedes_id FK "a correction"
        timestamptz recorded_at "known at"
    }
```

**Rate tables (M3a-1, ADR-0015 « Rates », design §6).** `rate_index` holds the three indices the engine reads: the two legal rates (CMF L313-2), one `rate_value` row per semester (1 January or 1 July, six months), and the ECB main refinancing operations rate, held as one-day **observations** (each Official Journal C notice gives the rate « on 1 <month> », never the ECB's change date, so nothing is derived between two notices). Each row carries its source (the arrêté on LibreJustice, or the OJ notice on EUR-Lex and its corrigendum where one corrected it), the verbatim quote, the publication date where the JORF notice was opened and the day it was read. Rows come only from `worker/rate_tables/*.yaml` through `make rates` (a generated block per migration; CI fails on any difference); never typed in the UI. Append-only: a correction is a new row of the same index and period at the next `revision`, with a `reason`, superseding the old one once; `recorded_at` (the inserting transaction's time) is the « as known at » axis. A lookup (`RateBook.value`, SQL twin `private.rate_at`) returns, for a day, the current row covering the first day of its semester — the arrêté's value for a legal rate, the 1 January / 1 July observation for the ECB rate (L441-10 II) — or `Missing(index, semester)`: before 2015 for the legal rates (a single rate then, not loaded), before 2019 for the ECB rate, and any semester not yet loaded (from 1 June / 1 December the nightly checks raise `rate_next_semester_missing`, P0 from the semester's first day). « Taux » (back office, read-only) lists them with their sources.

**Rule packs (M3a-2, ADR-0015 « Rule packs », design §7).** A rule pack is versioned YAML, `worker/rule_packs/<claim_type>.<legal_regime>/<effective_from>.r<revision>.yaml` (schema `rule-pack/1`): its vocabulary is code (`collectoo_worker.engine.packs` and its JSON Schema); every stream, stop, charge, limitation, allocation, capitalisation, component, L313-3 step and event condition of a charge cites a text read and quoted (not yet the `until`, `start` and `hors_calcul_if` entries: ADR-0015). A file is refused, with every reason under a named error, unless it passes the §7.6 validators (no float, sexagesimal number, unquoted rate, anchor, alias, merge key or foreign tag; references resolved and quoted; no interest on interest; no capitalisation for consumer credit, mortgage or B2B v1, and elsewhere only by the contract's clause, never after an opening judgment, for contracts from 2016-10-01; components in the regime's whitelist; no recovery fee; no pack rule posting a cost; the €40 only B2B, 4 000 minor units in EUR, once per late claim item; the D312-16 indemnity only as 8 % of the capital at the acceleration, once; one charge per indemnity and one stream per interest component; a contractual indemnity only by the contract's clause, at its own percentage of principal and échu interest, once at the acceleration; interest always first; the L313-3 step on legal-rate streams only; indemnities only after a notice; no acknowledgement interrupting or restarting a forclusion, which restarts only after a rescheduling or measures (M3b-4: a court claim interrupts it, never restarts it; a consumer instalment loan's forclusion is R312-35's two years, from its two anchors, restarted after its two events: `forclusion_restart`, `forclusion_anchors`); a prescription restarting only after an acknowledgement or a court claim; no 360-day year for a consumer; known indices; `applies_by` with its transitional reference; no status in the YAML). Per-regime constraints beyond these (the opening and L722-14 stops on every stream, the consumer late rate and base, the B2C notice start, the consumer calendar year; since M3b-1 the opening stop and since M3b-2 the L722-14 stop and the B2C notice start are validated: `opening_stop_missing`, `admissibility_stop_missing`, `consumer_notice_start`), the charges' legal bars and the statutory constants (the B2B first day, the €40's date, the limitation periods) are not validated yet: they rest on each pack's golden cases (ADR-0015 « Rule packs », left open). `make rule-packs` writes one migration per new version into `private.rule_pack_version`; CI fails unless each version has exactly its migration, flags another migration whose text writes one (a reminder against a mistake; code review and the immutable rows are the guard), and a committed version never changes (a correction is a new revision). A version computes nothing for a servicer until its admin activates it (`activate_rule_pack_version`, aal2) after a completed dry run and the founder's validation (`public.rule_pack_validation`, never Claude); until the engine exists the dry run is a stub reporting « no engine yet », so nothing is activated. Each account carries its pack code from its confirmation (`account.rule_pack_code`, never changed). No pack ships in M3a-2 (the first, `b2b_invoice.commercial_b2b`, with M3b-1).

**Bank statements (M2b-2, ADR-0013).** A statement of a `client_funds` account is uploaded by an admin or ops manager (« Relevés »), then imported by the worker in one transaction. Each line is kept as the bank reported it (`bank_transaction`, append-only), once per bank account: the same file, or the lines an overlapping statement repeats, add nothing; a known bank reference reported with another amount, direction or date refuses the file. A camt.053 entry is booked once at the level of detail of its first import: the same entry coming back split another way (unsplit, then with its details, or the reverse) refuses the file. A file, or a CSV bank operation (same id, day, amount and direction), already imported for another bank account of the servicer is refused; a CSV line whose fingerprint is on another account is held. Every credit a debtor paid (`debtor_credit`, and an unsplit batch credit) becomes one `payment` (`unmatched`), and each booking day of the statement is booked by one `cash_in` entry (5120 / 4710 pool). Debits (`other_debit`, `refund_out`), `return` lines and CSV `suspected_duplicate` lines are recorded but not booked (M2b-3, M2b-6); the page shows the gap they explain between the bank's closing balance and the ledger cash (I9).

**Reconciliation (M2b-3, ADR-0013, design §8.4).** After each import, the worker's rules decide which file each new payment pays — deterministic, in order, no model:
R1 a valid RF reference in the structured field; R2 an RF in the free text (spaces, case, line breaks tolerated) or its 12 digits alone; R3 invoice or file numbers that all name one file (a date — 2026-11, 11/2026, 05/11/2026 — never names a file; it only designates that file's invoices), backed by a second signal (an IBAN that already paid it; the payer's name at least 60 % close to a party's and sharing two words with it, or one word that no other file of the servicer has; or the exact balance of the cited invoices or of the file, unless every number cited is digits only or a date); R4 an IBAN that paid this open file and no other file — closed files and files it pays elsewhere in the same statement included — within what is left to pay; R5 the exact balance and a name at least 85 % close: a suggestion only; R6 anything else, with up to 3 ranked hints. An amount alone, or a name and an amount, never matches automatically; two files named, or an RF the payer wrote that names none of our files (check digits that fail, another creditor's reference), go to ops — the reference shown as written. Names are compared without titles, legal forms (also spelt « S.A.R.L. ») or accents, ligatures written out (Œ → OE); surname particles (Le, De, Du…) count as words, and an initial must agree with the other name's first names. Two parties with the same two-word name stay a known risk: a mistyped invoice number from one matches the other (ADR-0013). A matched payment is then **gated**: file not confirmed (`account_not_confirmed`: it waits, and is matched again when the batch is confirmed), closed, other currency, before servicing started, held for surendettement or a collective proceeding (`hold_blocks_allocation`), nothing left to pay. Ops work the rest in « Paiements à traiter »: accept the one-tap suggestion (only the file the sheet named: if a rematch proposed another file meanwhile, nothing is assigned and the page says so), choose among the files proposed, search a file, or take a payment off a wrong file (unassign; the rules never propose that file again). The confirmation sheet states what the gating will do (allocated next, or held and why) before anything is sent. Every decision is kept in `payment_match`; the payer's words that named invoices become the payment's designation. A rolled-back batch leaves the payments that waited for its files `no_mandate`, also when it is rolled back while a match run decides them. A hold placed or lifted during a run is never missed (the run and the hold commands lock the file). A run takes at most 50,000 payments and queues the rest.

**Allocation (M2b-4, ADR-0013, design §8.5).** A payment matched to a file with nothing left to decide (`matched`, no review reason) is **ready**; the payment trigger queues the allocation job of its servicer. The job (bounded runs of 10,000 payments, under the servicer's allocation lock) plans each payment with the worker's waterfall — no model: the invoices the payer named first (even not yet due; among them the same legal order), then due invoices oldest due date first (then issue date; equal ones shared pro rata, the leftover cent to the lowest item id), then invoices not yet due; inside each invoice interest first, then the accessories where the policy ranks them (none before M3), principal, the seller's unclassified amounts last — never for consumer loans until ops classify them. What a payment can take from a receivable at its date D is the lowest balance that receivable has from D on, and from an invoice or loan as a whole the lowest balance of all its components together from D on (a negative balancing line counts): the excess is an overpayment. One `allocation` entry per (payment, file), dated the booking date or the servicing start if later, with its plan kept (`private.allocation_plan`: policy, designation, inputs hash) so M3 can re-run allocations by date. Outcomes: `allocated` (nothing left), `partially_allocated` + `overpayment` (the rest stays in 4710 for the payment), or still `matched` with a reason (`nothing_due`, `credit_note_to_apply`, or a gate: closed file, other currency, before servicing start, hold). A file with a credit note that can be compensated with a due invoice holds its payments (`credit_note_to_apply`) until ops apply it from the file page (one `netting` entry, dated when both were due, compensation invoked: 1347) or allocate without it. Ops reverse an allocation from the payment page (a reversal at the allocation's date; the payment then waits, `allocation_reversed`), send a payment to allocation again, release a held payment on the judge's authorisation, forward a payment the client recalled or already counted (`forward` entry, 4710 → 4670), or use an overpayment for another file of the same debtor on his written request. The client is told of every allocation, reversal, forward and held payment (`client_notification`).

**Receipts and the client feed (M2b-5, ADR-0013, design §10).** Every payment linked to a file — allocated, partially allocated, held or otherwise waiting for ops, forwarded — has a **receipt** (« quittance », R124-6): one number per payment (`Q-AAAA-NNNNNN`), and a new **version** whenever what it says changes (an allocation, its reversal, a forward, another file; returns and refunds in M2b-6); a payment taken off its file gets a **void** version, and a new one if it is assigned again (the void always comes first, also when the payment was already on another file when the receipt job ran). A payment waiting for its allocation has none yet (the allocation follows at once), nor one without a file. What a receipt says is built from the ledger: who issues it for which client, the debtor and the file, the payment as the bank reported it, the allocation per invoice and component (« Principal », « Intérêts », « Autres sommes »: the receipt's own words, never the tape's labels), what was not allocated, forwarded or returned — **never a remaining balance** until M3 computes interest — and the payer only when he is certainly a party to the file, by the party's own name (otherwise « Versement d'un tiers »: a joint account, someone's widow, an initial, or a title on a company's name is a third party). The worker renders it as a French PDF, the same bytes whenever it is rendered again (whatever reportlab settings the machine holds), stored with its SHA-256; staff and the client download it. Nothing is sent to debtors before M4 channels. The client reads « **Paiements reçus** » in its space: every payment allocated, reversed, forwarded or held on its files, with the amounts, the invoices paid and that file's receipt (one the reader may read); reading it records the delivery of those notifications (R124-5).

**Money leaving the client-funds account (M2b-6, ADR-0013, design §2 #3, §8.1).** Every statement's debits, and its credits that undo a debit, are classified by the worker after the import (`payments.process_debits`, deterministic, no model): a **return** (R-transaction, chargeback, the bank reversing a credit) is linked to the one payment of the same bank account whose end-to-end id or bank transaction id it carries, when it takes back exactly what is left of the payment; our **refund** (end-to-end id `RFD…`) to its pending request; a credit bringing back our refund to that executed refund. Anything else waits on « Débits et retours » with why (no candidate, two candidates, a partial return, another amount), where ops link it (the payment's remaining amount as the page showed it, compare and set) or explain it (not booked, with a motif; never our refund nor a return whose references name one of our payments, which is linked or stays to classify — a return larger than what is left of its payment stays there, OQ-34; review fix). One line the posting refuses never stops the job: it goes to ops with its code (`payment_returned`, `before_previous_return`, `posting_failed`; `payment_changed` is decided again by the next run). A return **reverses the payment's live allocations and forwards at the return date** (an allocation dated later at its own date): the receivables come back, the client is told of each reversal and of the return (`payment_returned`); then a **cash_out** (Dr 4710 / Cr 5120) at the return date. Taken back in full, the payment is `returned` (final: its receipt gets a last, void version; a pending refund is cancelled); in part, what is left waits for ops (`partial_return`): « Imputer » allocates it again **from the return date**, or ops refund it. A **refund** is asked by ops (« Rembourser »: what is left of the payment, a reason code matching its state — overpayment, other currency, rolled-back batch, unidentified, held file, closed file, rest of a partial return, other — to the payer's IBAN unless another one is given, ISO 13616 checked) and executed in the bank with our `RFD…` reference as the transfer's « référence de bout en bout » (the end-to-end id the job recognises); it is **booked only when its debit appears on a statement** (a `cash_out` at the debit's date), never above what is left of the payment (`LG007`). A refund that comes back unpaid reverses its `cash_out` (after its payment was returned, it waits for ops instead: OQ-33). Fees and other debits are never booked in M2b (founder #20): with the lines ops explain, they are the explained gap between the bank's balance and the ledger cash; an other debit with the amount of a refund waiting for its debit on the same bank account is also listed to classify (our refund executed without its `RFD…` reference), and the statement page reads every unlinked other debit « Non comptabilisé · frais ou à classer ». A CSV line held as a **suspected duplicate** is released as what the import read it as (a debtor's credit or an unsplit batch becomes a payment and a `cash_in` of its statement day, then is matched; a return, our refund or another debit goes to the classification, a credit read as a return included) or confirmed (never booked). A **payment the debtor made to the client directly** is declared by ops from the client's statement (evidence filed on the file): the worker's waterfall splits it at its date (the invoices named first, then the legal order, interest first) and an `adjustment` lowers the receivables (−1100 / +3100); no client money moves, so no receipt and no notification; more than the file owes is refused. Every night (pg_cron), the **payments checks** verify the books per servicer — client money closed per currency, each bank account's cash = what its payments brought in less what went back out, `cash_in` = payments per statement day, each payment's position against its status, no allocated receivable below zero, the owner-claim mirror, one current receipt per identified payment, one notification per entry, statement continuity and the bank balance — and raise ageing alerts (money not allocated after 20 days, refunds pending after 5, debits and duplicates waiting after 3) on « Contrôles ».

**Line kinds:** `debtor_credit` a debtor's transfer, direct debit, card or cheque credit; `batch_unsplit` a batch booking whose details do not add up (a credit is still one payment); `return` the bank undoes an earlier movement (return reason, reversal indicator, return bank transaction code; either direction; also a batch that cannot be split, when the entry or any of its details says so — or, M2c-6b-1 review round 4, when one of its details is one of our transfers coming back; round 8, a credit naming a handed-out lot of its account whatever its end-to-end id, never a debtor's payment); a line read from a camt.053 entry kept unsplit records how many of its details name one of our transfers (`unsplit_ours`, round 6: such a line is the entry's total; round 7: never booked as our transfer's return, and, holding a detail of ours, never booked nor linked automatically, reviewed and left to ops; a detail of ours that is the whole entry — NbOfTxs absent or 1, its direction and amount the entry's — is a line of its own instead; round 8: « ours » is every id we issue — our payouts' and sweeps' RMT/SWP, our refunds' RFD, our top-ups' TOP; M2c-6b-2a: it also keeps those details as the statement gives them, the entry's detail count and NbOfTxs — « Détail du relevé » above); `refund_out` our refund (end-to-end id `RFD…`); `other_debit` fees and anything else debited; `suspected_duplicate` a CSV line with the day, amount and direction of an earlier line and a similar label (held for ops); `psp_payout` M5.

**« Relevé CSV » — the documented column set** (manual import when the bank sends no camt.053; one format per bank account). Headers are matched without case, accents or punctuation; the header row may follow up to 19 preamble lines; separator `;`, `,`, tab or `|`. What the reader cannot read one way only refuses the file before anything is written, with a stable code:

- **Encoding**, decided over the whole file: UTF-8 from the first byte to the last (a BOM is allowed and dropped), otherwise Windows-1252. UTF-16, a NUL byte, a byte Windows-1252 does not define (0x81, 0x8D, 0x8F, 0x90, 0x9D), or a non-UTF-8 byte in a file that starts with a UTF-8 BOM: `csv_encoding`, with the line.
- **Quoting:** a field may be enclosed in double quotes (to hold the separator; `""` is a quote inside it). No field holds a line break: a row spread over several lines (a quote left open swallows the following rows) is refused (`csv_row`), as is a field over 131,072 characters.
- **Row shape:** each row has the cells of the booking date, the label and the amounts; optional cells missing at the end of a row are empty; cells beyond the header must be empty (an unquoted separator in a label moves the amounts): otherwise `csv_row`.
- **Size:** at most **250,000 lines** (preamble, header and blank lines included) and **64 MiB**, checked before parsing (`file_too_large`; 2.5 times the 100k-line target: the worker holds the parsed lines in memory, about 0.7 KB each, in the process that also runs boarding). A longer export is cut by period.
- **Line numbers:** « ligne N » in a refusal is the line of the file as a text editor or a spreadsheet numbers it (the first line is 1; preamble, header and blank lines count), and each imported line keeps that number (`line_no`), so the SQL refusals name the same line.

| Field | Accepted headers | Required | Format |
|---|---|---|---|
| Booking date | `Date de comptabilisation`, `Date comptable`, then `Date opération`, `Date` | yes | `JJ/MM/AAAA` (also `JJ-MM-AAAA`, `JJ.MM.AAAA`, `AAAA-MM-JJ`). A file with a header of each rank (BPCE exports: `Date de comptabilisation` and `Date opération`) reads the first rank; two of the same rank are refused (`csv_header`) |
| Label | `Libellé`, `Libellé opération`, `Description`, `Intitulé` | yes | text; markers `/DE <payer>`, `/MOTIF <text>`, `/REF <reference>` are read |
| Amount | `Montant` (signed) — or `Débit` and `Crédit` | yes | `1 234,56`, `1.234,56`, `-50,00`, `50,00-`; more decimals than the currency has: refused, never rounded. A `Débit` may be printed negative or positive; a negative `Crédit` is refused |
| Value date | `Date valeur`, `Date de valeur` | no | as the booking date |
| Bank's operation id | `Référence opération`, `Référence banque`, `Réf banque`, `Id opération`, `Identifiant opération`, `Numéro d'opération` | no (recommended) | exact dedup key; a plain `Référence` is not trusted |
| Counterparty | `Contrepartie`, `Nom contrepartie`, `Tiers`, `Émetteur bénéficiaire`; else `/DE` | no | |
| Counterparty IBAN | `IBAN contrepartie`, `IBAN` | no | |
| Currency | `Devise` | no | must be the account's |
| Creditor reference | `Référence créancier`, `Référence RF`; else a valid RF after `/REF` | no | |
| End-to-end id | `Référence de bout en bout`, `End to end`; else a non-RF `/REF` | no | |

A bank account's `csv_profile` names its own headers (`{"columns": {"booking_date": "Date opé"}, "decimal": ","}`). A line is a `return` only when its label **starts** with the bank's operation type and a return word, in either order: `RETOUR`, `RETOURNÉ`, `REJET`, `REJETÉ`, `IMPAYÉ` or `ANNULATION` (optionally followed by `DE`/`DU`) with `VIR`, `VIREMENT`, `PRLV`, `PRÉLÈVEMENT`, `SEPA`, `CHQ`, `CHÈQUE`, `REM`, `REMISE`, `CB` or `CARTE` (« RETOUR VIR SEPA », « REJET DE PRLV », « PRLV SEPA REJETÉ », « IMPAYÉ CHQ »). Words further in the label may be the payer's (« REGLEMENT IMPAYE ») and are never read for this: a debtor's credit is never turned into a non-payment by its motif. A CSV proves no balance: no opening/closing check.

#### Remittance runs and commission invoices (M2c-4; ADR-0014 M2c-4, design §9, §14)

- **Reversement** (`remittance_run`, `RV-AAAA-NNNNNN`): what the servicer pays one client in one currency. At most one is pending per (client, currency): a draft, or approved and not yet debited. A draft **reserves** every collection of the client waiting in the pending queue at a moment K (`known_at`), under the allocation lock; what is posted later waits for the next run.
- **Ligne de reversement** (`remittance_line`): one entry that moved the client's 4670 (an allocation, a forward, their reversals, an advance, a payout that came back), with its amount (+ owed to the client), its encaissement date E, its R124-6 deadline and **latest execution date**, its commission (HT, `charged`, `pending` or `none`) and the engine's parts (the bands, the hold). Each item is in exactly one live line. A line never changes; a cancelled run **releases** its lines and their items go back to the queue.
- **Brut / commission / compensation / net** (`gross`, D, N): gross = Σ lines; under the mandate's netting clause the run's invoice (and earlier open ones) is **compensated** with the payout (D); a refund owed by a credit note is paid with it; N = gross − D is what the transfer pays. N + D = gross.
- **Facture / avoir de commission** (`commission_invoice`, `FC-AAAA-NNNNNN`): one invoice per (run, mandate) when the commission rises, one credit note when it falls (on the invoice that charged the undone collection first, then the latest); **one gapless series per servicer and calendar year for both**, numbered at approval from a counter row locked in the issuing transaction (a rollback takes the number back). An invoice is final: corrections are credit notes; a cancelled run is credited in full, and its credit notes on earlier invoices are neutralised by a corrective invoice per mandate and VAT rate (« Annulation du reversement RV-… — rétablissement de l'avoir FC-… », at each credited invoice's own VAT rate, its VAT R(HT × rate), dated over the service periods of the invoices it charges again), so the next run credits each reversal once (M2c-4 review). The payload frozen at issue carries the mentions that change over time (penalty text, the 40 € flat indemnity for a professional buyer, due date, payment reference, the own account when an amount is due). **Payment date:** a run's netted documents are paid with its payout (`payment_reference` {mode `run`, run number, execution date}); a due invoice by its `due_date` to the own account (no payment reference); a cancellation's corrective invoice under a netting clause is set off on the next run at the latest by its `due_date` (`payment_reference` {mode `next_run`, latest date}; OQ-72). **`invoice_overdue`**: the nightly alert for an invoice still open after its `due_date` (M2c-4 review, round 2).
- **Manquement au délai** (`remittance_deadline_breach`): one row per collection not paid by its latest execution date (still waiting, in a draft, or in an approved run not debited), written once by the nightly checks or the approval, never changed. Since M2c-6b-1 also at the booking of a payout debited after the date; for a payout in flight, only once its transfer is proven not to have left — never handed out, or the paying account's statements cover the date with neither its debit nor an unbooked, unlinked line that could be it (its PmtInf's batch line whatever its amount, a line of its amount with neither reference; review legal-texts#2) — until then the alert `remittance_payout_overdue` only. A returned payout's item (`payout_returned`), waiting or paid again after its date, is recorded **« bloqué : virement revenu impayé »** (`blocked_reason = 'payout_returned'`, Q7's default, OQ-36). **Approbation tardive** (`remittance_late_approval`): one row per (run, late line) approved after its latest execution date, with both dates (the settlement date when nothing is transferred), the reason and the approver (M2c-4 review).
- **Historique des paliers** (`remittance_key_state`): per (file, tier key) where the tiers stand (the net basis per terms version), what `keep` clauses kept, and what is charged: the commission engine continues from it at the next run. Since M2c-5b also what manual credit notes waived on its invoices (`waived_minor`): what its invoices still charge plus that waiver is the commission charged (checked nightly, I22).
- **Avoir manuel** (`issue_credit_note`, `commission_invoice.reason = 'manual'`, `manual_credit_note`; M2c-5b, design §14.1, risk R2): a credit note an admin issues on one invoice to correct an error (wrong terms, a collection that should not have earned commission, another billing error), numbered in the same series, its VAT at the invoice's rate by cumulative difference, the invoice's pending VAT first; its HT spread over what the invoice still charges each file and tier key in proportion (or on one file), applied at once to what the invoice owes, the rest a refund owed with the next run (or, with none, by a transfer from the own account, M2c-7; alert `credit_refund_owed` after 30 days). The credit note states a **reason category**, and (review M2c-5b) the invoice's HT and VAT after it (« Après cet avoir, la facture … s'élève à … »); the reason typed stays with money staff. Refused on a credit note, beyond what the invoice still charges, while a validated run not yet debited sets the invoice off, and while the run that issued the invoice can still be cancelled (`run_in_flight`).
- **Montant rectifié par avoir manuel / renonciation** (`commission_waiver`, `KeyState.waived_minor`; M2c-5b): what a manual credit note took back from what an invoice charges a (file, tier key) without any collection changing. The commission engine does not see it (no later collection charges it again); when a later collection undone is credited on that invoice, the waiver is **absorbed first** (no new credit note for that part: the client already has it, `cause = 'absorbed'`), the rest credited. A cancelled run's own invoices hold no waiver (a manual credit note is refused while its run can still be cancelled, `run_in_flight`); what its credits absorbed goes back (`restored`) as the waiver of its corrective invoice of the absorbing invoice's mandate and VAT rate — or, when none was issued at that rate, on the absorbing invoice itself — and the run again takes back on each such invoice at most what the cancelled run took there for each reversal, in the order it took it (`commission.Retake`, `commission.retake_links`; M2c-5b review math#0 and round 2): exactly that for the same lines at the same VAT rate (CALCULATION_RULES §7).
- **Relevé de reversement** (`remittance_statement`, number = the run's `RV-…`; M2c-5): the account of a run given to the client (C. civ. 1993). Its payload is built once in SQL from the run's frozen lines, documents, settlement plan and payout when the approval commits, stored with its SHA-256 and never rebuilt; a PDF (summary, natures, one row per file up to 2,000) and a CSV (one row per line, the earlier lines the run priced at amount 0) are rendered from it, both stored with their SHA-256 and kept 10 years. Nothing on it says « payé » before the bank's debit: a payout is « ordonné », a set-off « à régler par compensation » until the debit (« compensée le … » when nothing is transferred, N = 0, the set-offs being booked at approval). A run cancelled before its statement is drawn gets one that says so, with no payout or set-off as happening (M2c-5 review). The payload's `status` is the run's when it was drawn and stays so; the client space reads the run's live status (`remittance_run.status`) beside it.
- **Cause du retard** (statement, M2c-5 review): a line approved after its latest execution date is « hors délai » on the statement with a cause category — « validation tardive », « délai contractuel intenable (art. R124-6 : un mois) », « encaissement identifié tardivement » (it reached the queue after its J-5 date) — never the approver's free-text reason, which stays in `remittance_late_approval` for staff. Since M2c-6b-2d (`paid_by_unplanned`, first): « versé le jj/mm/aaaa par un virement exécuté hors reversement » when an unplanned payout's P paid all of the line's item, as of the run's K; when it paid part of it, the line keeps its own cause for the rest and the attribution follows it, « oui – validation tardive ; dont 1 200,00 € versés le … par un virement exécuté hors reversement » (payload `paid_by_unplanned_minor`, `paid_by_unplanned_on`; review round 1).
- **Suivi de vos reversements précédents** (statement section, payload `previous_payouts`; M2c-6b-2d, template `releve-reversement-fr-3`): what became of the payouts of the client's earlier approved runs of the currency, as of this run's K — the events posted from the K of the client's previous approved run (`since`) to this run's K, one sentence each: `debited`, `returned` (repaid here, by a run approved by K, or by a next one), `cancelled`, `executed_after_cancellation`, `debited_again`, `unplanned_returned`, `executed_outside` (an unplanned payout to the client's IBAN outside any run, « IBAN …1234 »). `here`: this run holds the event's entry in a live line. An unplanned execution of a run's payout carries its rank among that payout's executions booked by K (`execution_no`: « une seconde fois » only for the second, « de nouveau … (3e exécution) » after it) and, executed again, the planned debit's date and whether the bank made it first (`debited_on`, `before_debit`: « … le 16/11, en plus de son débit du 17/11 »; review round 1). Replaces M2c-5's `follow_up` (the previous run's transfer as it stood when drawn). « Rien à signaler … depuis le relevé RV-… » when nothing happened; « Aucun reversement précédent à suivre » for a first statement.
- **Événement de suivi hors reversement** (« Avance du cabinet » in « Suivi »): an execution of one of our transfers outside its run, worded with the servicer's advance (A − P) and the bound that set P (`p_bound`: `items`/`none` the run's sums still owed did not cover it, `queue` the client's waiting sums did not; `amount` no advance).
- **PDF d'une facture ou d'un avoir** (`commission_invoice_document`; M2c-5): rendered from the payload frozen at issue (template `facture-commission-fr-2` since the M2c-5 review, `fr-3` since the M2c-5b review: a credit note states each corrected invoice's HT and VAT after it; a payload keeps the template it was frozen with), never from the current settings; `electronic` = the buyer had accepted electronic invoices at issue (CGI 289 VI): only then does the client space serve it, otherwise it says the PDF is not available online and to ask the servicer — never that it was posted while no dispatch is recorded (OQ-74); ops read « À envoyer par courrier ».
- **Documents à établir** (`private.remittance_document_todo`): the statements and PDFs not drawn yet, fed by the approval and by every new invoice or credit note, emptied by the job `remittances.documents`. Each statement and each chunk of invoice PDFs is drawn under its own savepoint: one that fails records `attempts` and `last_error` on its row and the job moves on (no head-of-line block, M2c-5 review). The nightly checks raise `remittance_document_failed` (a row with attempts and still not drawn) and `remittance_document_missing` (a row older than 24 h, `private.remittance_documents_missing`).
- **Export comptable** (M2c-5): the invoices and credit notes of a period with their settlements, and the postings of the servicer's books, as CSV for the accountant; not a FEC. Read in keyset pages (M2c-5 review): `accounting_export_documents` / `accounting_export_entries` take `p_after` (the last row's `page_key`, opaque, rising in the export's order) and `p_limit` (≤ 1,000, PostgREST's `max_rows`); the export route asks page after page until one is shorter than the limit and refuses the whole file when any page fails.
- **Cellule texte neutralisée** (CSV, M2c-5 review): in the statement's CSV and the accountant's export, a text cell (names, references, labels — each writer lists its text columns) whose first character is = + - @, TAB or CR is written behind an apostrophe (`'`), so a spreadsheet never runs it as a formula; amount, count and date columns are never altered (a negative amount stays « -12,34 »).
- **Délai intenable**: a mandate delay of 1–5 days that leaves no business day to execute after E (recorded, not a breach of that delay; OQ-71); one month after E it is a breach like any other (M2c-4 review).

#### Transfers and files (M2c-6a; ADR-0014 M2c-6a, design §11)

- **Virement** (`bank_transfer`): what the servicer orders its bank to pay — a client's payout (`RMT…`, created at approval with its payee frozen), a refund to a payer asked with `execution_mode = file` (`RFD…`, the refund request's own id), the sweep of the servicer's settled share to its own account (`SWP…`, created at file generation). Our end-to-end id is what the bank's debit carries back. `ordered` (waiting for a file) → `in_file` (in a live file; `transfer_file_id`) → `booked` (its debit booked, M2c-6b; a refund's when the M2b-6 link books its debit) → `returned`; or `cancelled`. A transfer comes back from `in_file` to `ordered` only with its file (superseded or failed) before that file was ever downloaded — a file is `rejected` only after its download, so its transfers are re-issued; a sweep is cancelled instead (never re-issued). *Review round 3 (E1):* once a file was downloaded, its ids never go out again — cancelled whole (off until M2c-6b (ADR-0014 M2c-6a round 5; OQ-81): `bank_booking_required`), each payout and refund in it is cancelled and **re-issued** (« Virement réémis »): a new transfer with a fresh end-to-end id and the same order, `replaces_transfer_id` naming the one it replaces; the run's transfer and the refund's (with the refund's RFD id) move to it. A debit that still carries an old id is a debit of a cancelled transfer (design §9.7: linked by ops, never booked automatically).
- **Fichier de virements** (`transfer_file`, `TF-AAAA-NNNNNN`, unique not gapless; MsgId = the number): one pain.001 file per paying account and generation (`generate_transfer_file`), holding every ordered payout and refund of the account that passes the checks — one PmtInf per execution date (`<number>-<n>`), the sweep in its own — `BtchBookg false`. Written by the worker job `transfer_file` (deterministic bytes, SHA-256 kept, private bucket `transfer-files`). `pending` → `generated` → `downloaded` → `sent` (« Marquer comme transmis »); `superseded` (replaced by the next generation before download, or cancelled), `rejected` (by the bank, attested) — a downloaded or sent file cancelled or rejected: off until M2c-6b (ADR-0014 M2c-6a round 5; OQ-81): `bank_booking_required` —, `failed` (the job could not write it). A run becomes `sent` with its file's download.
- **Retenu hors du fichier** (`transfer_file.held`, `private.transfer_hold_reason`): a payout whose run's gross exceeds what the client is still owed less its other runs in flight (`payout_not_covered`), whose payout account is blocked today (`payout_blocked:…`, `payee_name_mismatch` included) or changed since approval (`payout_account_changed`), or whose execution date passes its run's earliest latest execution date without a late reason (`late_reason_required`); *review T3:* a payout or refund whose payee name has no character of the EPC basic Latin set once transliterated (`payee_name_not_epc`), or whose IBAN is outside the SEPA schemes' countries (`iban_not_sepa`; a refund to such an IBAN is executed by hand by default); *review round 2 (D4):* a payout or refund whose end-to-end id a statement already shows debited on the paying account (`already_debited`: a cancelled file executed late after all — filed again it would be paid twice; alerted `transfer_already_debited` until M2c-6b books that debit or ops link it); *round 3 (E2, « débité déjà », `private.transfer_debited_before`):* also when a transfer it re-issues shows that debit, or when a batch line (no end-to-end id) of a PmtInf that held it, or one it re-issues, in a downloaded file cancelled since can contain it (its amount alone or with others of the PmtInf); a returned one left nothing. Its run or refund is then not cancelled either (`transfer_already_debited`, `already_debited`). It stays `ordered` and never fails the file for the others. No sweep is issued while a cancelled sweep of a downloaded file shows its debit and no return (`cancelled_sweep_debited`).
- **Téléchargement** (`transfer_file_download`): every download is recorded; a second one only once the warning « Déjà téléchargé par … le … à … — ne le déposez pas deux fois » is acknowledged. *Review T2/T4:* the first download re-runs the generation's checks under the same locks — the requested date against the account's next execution day now (its cut-off), every payout's and refund's hold reason, the cash check — and a file that fails is **superseded, not served** (`file_stale`: « Date d'exécution dépassée » ; `file_blocked`: the transfers and their reasons), the page offering « Régénérer ». The bytes are read only after the command, with the member's session through the bucket's one policy, `private.can_read_transfer_file_object` (only the member who recorded the download in the last 60 s, only while the file is downloaded or sent), and served only if their SHA-256 is the one recorded; a refusal sends the browser back to the file's page. *Review round 6:* a downloaded or sent file the bank executed, in full or in part (a debit of one of its lots or transfers, or a return of one), is **never served again** (`file_executed`: « La banque a déjà exécuté ce fichier, en tout ou partie : ne le déposez plus »), warning acknowledged or not (COMPLIANCE OQ-81 (c)).
- **Attestation** (`transfer_file.close_attestation`; off until M2c-6b (ADR-0014 M2c-6a round 5; OQ-81): `bank_booking_required`): what ops attest when asking to cancel a downloaded file — `not_uploaded` (never deposited at the bank) or `rejected_by_bank` (refused whole: status `rejected`). *Review T1:* an attestation alone never re-queues anything; see « Annulation à deux ».
- **Annulation à deux** (`transfer_cancellation_request`; review T1, risk R4, design §9.7; off until M2c-6b (ADR-0014 M2c-6a round 5; OQ-81): `bank_booking_required`): a downloaded or sent file — or one transfer of it the bank refused (a payee name mismatch, say) — is cancelled in two steps: one admin or ops manager **asks** (`request_transfer_file_cancellation` with the attestation, or `request_transfer_cancellation`, a reason), a **different** one **confirms** (`confirm_transfer_file_cancellation` / `confirm_transfer_cancellation`), both at aal2. Each step needs the **preuve du relevé** (`private.transfer_cancel_evidence`): every business day from the requested execution date to the next business day after it (a file: after its last) is in an imported statement of the paying account, and no debit carries the file's PmtInfIds or end-to-end ids, none of its transfers being booked (a transfer: no debit of its end-to-end id, a batch debit of its PmtInf counting only when it is exactly the sum of the others) — unless the bank returned it (a debit and its return). *Review round 2:* those days must be **over** (D1: the window ends before today); a day counts only in a statement that shows it whole once it is over — *review rounds 3 and 4 (E4, G3):* a camt.053 only if the bank produced it after that day (Stmt/CreDtTm, GrpHdr/CreDtTm as fallback, Paris time; `bank_statement.bank_created_at`), whenever it is uploaded, and none whose creation time is unknown; and only within one of its sections' **whole days** (`covers_from` … `covers_to`: FrDtTm and ToDtTm read in Paris time, a day counting only from a FrDtTm at 00:00:00 to a ToDtTm at 23:59:59 or the next midnight — never a day between two `<Stmt>` of the file nor the part-day at either end of a period; without FrToDt from the closing balance's date, or the day after an opening balance that is a PRCD or dated before the closing), never across a break in the balances (a statement opening with other than what the one before it closed with: « relevé manquant »); a CSV only if uploaded after that day and never for its last booking day; a batch debit is evidence for one transfer only when no other open transfer of the PmtInf, alone or combined, makes up its amount (D3, `batch_ambiguous`); one transfer is cancelled only out of a file the bank executed in part — a debit of one of its ids or PmtInfIds, or a return — otherwise the whole file is (D2, `file_not_executed`). Refusals: `no_statement_evidence`, `debit_seen`, `batch_ambiguous`, `file_not_executed`, `same_person`, `already_requested`, `not_requested`, `version_changed`, `attestation_required`; « Annuler le fichier » after download: `cancellation_request_required`. Until the confirmation nothing changes: the file stays counted in the cash check and the per-client cap. A request is for the file's version it was made on (a download since makes it stale). A cancelled file's payouts and refunds are **re-issued under new references** (review round 3, E1: see « Virement »; they wait « à mettre dans un fichier » again) and its sweep is recomputed; a cancelled transfer leaves the rest of the file as it is, and a file holding one is never served again (`holds_cancelled_transfer`) — nor, when the bank executed nothing of it, marked as sent or alerted as not marked (review round 2, D2). *Review round 4:* a transfer cancelled alone that the bank executes late after all — a batch line of its PmtInf booked after its cancellation's window that can be it — has left the account: its run or refund is not cancelled, no sweep is issued meanwhile, and it is alerted (G1, `transfer_already_debited`); a debit of a re-issued refund's old reference is not linked to it while the re-issue sits in a downloaded file (G2, `reissue_in_downloaded_file`: cancel that file first); a downloaded file holding a transfer that left the account already is not served again (G4, `holds_debited_transfer`). **Off until M2c-6b** (review round 5: « Annulation après téléchargement — désactivée » below): every step refuses `bank_booking_required`.
- **Reversement annulé après téléchargement** (review T1, money#2; off until M2c-6b (ADR-0014 M2c-6a round 5; OQ-81): `bank_booking_required`): its payout is cancelled first under « Annulation à deux », then the run (`payout_in_downloaded_file` until then, no attestation on the run); a run cancellation never removes a transfer from a downloaded file. While the cancellation after download is off (below), the run stays until M2c-6b books its payout's debit or rejection from the statement.
- **Annulation après téléchargement — désactivée** (`cancellation_after_download`; review round 5, fail-closed; ADR-0014, design §9.7): **off until M2c-6b** books the debits from the statements (`private.feature_switch` `downloaded_file_cancellation`, seeded off; no public function writes it). While it is off, nothing in a downloaded or sent file is cancelled, re-issued or re-queued: « Annulation à deux » of a file or of one transfer, and « Annuler le fichier » on a downloaded file, refuse `bank_booking_required`; the file stays as it is and its transfers « en cours » until their debits are booked from the statement — a refund's once linked, a payout's or the sweep's not before M2c-6b (review round 7: the pages no longer say « lu sur le relevé » for a payout); a payout the bank refuses, or a file never uploaded, waits for M2c-6b (COMPLIANCE OQ-81). The file's page says so in place of the cancellation buttons. Before download nothing changes (a file not downloaded is still replaced).
- **Format pain.001** (`bank_account.pain_version`): `pain.001.001.09` (default) or `.03` when the bank's guide asks; text in the EPC basic Latin set (é → e, œ → oe, others → space); EUR only.

### 3.6 Plans, promises, disputes, holds, legal

```mermaid
erDiagram
    account ||--o{ payment_plan : "agreed"
    payment_plan ||--|{ plan_instalment : schedules
    plan_instalment ||--o{ payment : "paid by"
    account ||--o{ promise_to_pay : "promised"
    account ||--o{ dispute : "contested"
    account ||--o{ complaint : "complained"
    account ||--o{ account_hold : "frozen by"
    dispute ||--o| account_hold : "creates"
    account ||--o{ legal_procedure : "pursued by"
    legal_procedure ||--o{ legal_procedure_event : "steps"
    legal_procedure ||--o{ procedure_cost : "costs"
    bailiff_partner ||--o{ legal_procedure : "handles"
    account ||--o{ enforceable_title : "backed by"
    account ||--o{ escalation_package : "escalated with"
    payment_plan {
        uuid id PK
        uuid account_id FK
        text kind "instalments|settlement"
        bigint total_minor
        bigint discount_minor
        text status "see state machine"
        uuid approved_by "client or rule"
    }
    plan_instalment {
        uuid payment_plan_id FK
        int seq
        date due_date
        bigint amount_minor
        text status "due|paid|missed|cured"
    }
    promise_to_pay {
        uuid account_id FK
        date promised_date
        bigint amount_minor
        text status "open|kept|broken"
    }
    dispute {
        uuid id PK
        uuid account_id FK
        text reason
        text status "open|upheld|rejected|withdrawn"
    }
    complaint {
        uuid account_id FK
        text channel
        text status
    }
    account_hold {
        uuid id PK
        uuid account_id FK
        text kind "dispute|surendettement|collective_proceeding|deceased|wrong_party|recalled|ccd2_forbearance"
        text legal_basis
        text scope "outbound|payment_requests|accruals|enforcement"
        uuid evidence_document_id
        timestamptz started_at
        timestamptz ended_at
        uuid decided_by
    }
    legal_procedure {
        uuid id PK
        uuid account_id FK
        text kind "injonction_de_payer|small_claims|merits|collateral_enforcement|attachment"
        text court
        text case_ref
        text stage
    }
    legal_procedure_event {
        uuid legal_procedure_id FK
        text kind
        date event_date
    }
    procedure_cost {
        uuid legal_procedure_id FK
        bigint amount_minor
        bool debtor_chargeable "only with a title, CPCE-09"
    }
    enforceable_title {
        uuid id PK
        uuid account_id FK
        text kind "judgment|injonction_de_payer|notarial_deed"
        date decision_date
        date served_at
        date enforceable_at
    }
    bailiff_partner {
        uuid id PK
        text name
        text adapter "api|sftp|email"
    }
    escalation_package {
        uuid id PK
        uuid account_id FK
        text status
        uuid approved_by "human, GDPR-06"
    }
```

### 3.7 Communications, flows, engagement

```mermaid
erDiagram
    template ||--o{ template_version : versions
    template_version ||--o{ template_block : "composed of"
    template_version ||--o{ communication : renders
    account ||--o{ communication : "about"
    contact_point ||--o{ communication : "sent to"
    communication ||--o{ communication_event : "status"
    communication ||--o| delivery_proof : "proved by"
    communication |o--o| communication : "fallback_of"
    party ||--o{ conversation : "talks in"
    conversation ||--o{ inbound_message : contains
    flow ||--o{ flow_version : versions
    flow_version ||--o{ flow_run : "runs"
    account ||--o{ flow_run : "enrolled"
    flow_run ||--o{ flow_step_execution : executes
    flow_step_execution ||--o{ communication : "sends"
    flow_step_execution ||--o{ task : "creates"
    account ||--o{ engagement_event : "emits"
    channel_descriptor ||--o{ communication : "constrains"
    template {
        uuid id PK
        text code
        text message_type "first_letter|reminder|receipt|plan_offer|formal_notice"
    }
    template_version {
        uuid id PK
        uuid template_id FK
        int version
        text status "draft|approved|retired"
        uuid approved_by "CPCE-10 review"
    }
    template_block {
        uuid template_version_id FK
        text code "r124_4_mentions|l111_8_text|first_letter_ref|gdpr_art14|ai_disclosure"
        bool locked
        text legal_ref
    }
    communication {
        uuid id PK
        uuid account_id FK
        text channel
        text provider
        text direction "outbound|inbound"
        bool first_letter
        text content_sha256
        text storage_path
        text status "see state machine"
        text idempotency_key UK
        bigint cost_minor
    }
    communication_event {
        uuid communication_id FK
        text status
        timestamptz occurred_at
        jsonb provider_payload
    }
    delivery_proof {
        uuid communication_id FK
        text kind "provider_log|ar_signed|lre_evidence"
        uuid document_id FK
    }
    conversation {
        uuid id PK
        uuid party_id FK
        text channel
        timestamptz window_expires_at
    }
    inbound_message {
        uuid conversation_id FK
        text triage_label "dispute|hardship|promise|wrong_person|deceased|complaint|other"
        numeric triage_confidence
    }
    flow {
        uuid id PK
        uuid portfolio_id FK
        text name
    }
    flow_version {
        uuid id PK
        uuid flow_id FK
        jsonb graph
        text status "draft|published|retired"
    }
    flow_run {
        uuid id PK "private schema"
        uuid account_id FK
        uuid flow_version_id FK
        text node_id
        timestamptz next_run_at
        text state
    }
    flow_step_execution {
        uuid flow_run_id FK "private schema"
        text idempotency_key UK
        text outcome
    }
    task {
        uuid id PK
        uuid account_id FK
        text kind
        uuid assignee
        text status
    }
    engagement_event {
        uuid id PK
        uuid account_id FK
        text kind "portal_visit|reply|read|payment|plan_set_up"
        timestamptz occurred_at
    }
    channel_descriptor {
        text channel
        text provider
        int version
        jsonb capabilities
    }
```

### 3.8 Boarding

```mermaid
erDiagram
    portfolio ||--o{ boarding_batch : "boarded through"
    boarding_batch ||--|{ boarding_file : includes
    boarding_file ||--o| file_profile : "profiled as"
    mapping_profile ||--o{ mapping_profile_version : versions
    mapping_profile_version ||--o{ boarding_batch : "used by"
    boarding_batch ||--o{ mapping_proposal : "LLM proposes"
    boarding_batch ||--o{ validation_issue : raises
    boarding_batch ||--o| dq_report : "summarised in"
    boarding_batch ||--o{ account : "creates"
    boarding_batch {
        uuid id PK
        uuid portfolio_id FK
        int version
        date cut_off_date
        text conformance "regulatory|servicing"
        jsonb seller_control_totals
        jsonb art4_exemptions
        text status "see state machine"
    }
    boarding_file {
        uuid id PK
        text role "debtors|accounts|transactions|schedules|collateral|documents|eba_t1..eba_t5"
        text storage_path
        text sha256
        text format "csv|xlsx|fixed_width|zip"
    }
    file_profile {
        uuid boarding_file_id FK
        jsonb columns "types, nulls, distinct, patterns"
    }
    mapping_profile {
        uuid id PK
        uuid client_organization_id FK
        text seller_name
    }
    mapping_profile_version {
        uuid id PK
        uuid mapping_profile_id FK
        jsonb field_map
        jsonb transformations
        jsonb split_rules
    }
    mapping_proposal {
        uuid boarding_batch_id FK
        text source_column
        text target_field
        numeric confidence
        text rationale
        text decision "accepted|changed|rejected"
    }
    validation_issue {
        uuid boarding_batch_id FK
        int row_no
        text rule
        text severity "blocking|warning"
    }
    dq_report {
        uuid boarding_batch_id FK
        numeric completeness
        numeric contactability
        jsonb reconciliation
    }
```

### 3.9 Layer 1 (`eba` schema) and mapping to Layer 2

```mermaid
erDiagram
    eba_tape ||--o{ eba_t1_counterparty : "T1"
    eba_tape ||--o{ eba_t2_links : "T2.1-T2.4"
    eba_tape ||--o{ eba_t3_loan : "T3"
    eba_tape ||--o{ eba_t4_1_protection : "T4.1"
    eba_tape ||--o{ eba_t4_2_mortgage : "T4.2"
    eba_tape ||--o{ eba_t5_collection_month : "T5"
    eba_t1_counterparty }o--|| party : "maps to"
    eba_t3_loan }o--|| account : "maps to"
    eba_t4_1_protection }o--|| protection : "maps to"
    eba_t4_2_mortgage }o--|| mortgage : "maps to"
    eba_t5_collection_month }o--|| ledger_entry : "pre_boarding_aggregate"
    eba_tape {
        uuid id PK
        text direction "import|export"
        uuid boarding_batch_id FK
        date cut_off_date
        timestamptz knowledge_time "exports"
        text catalogue_sha256
        text file_sha256
        text mode "full|pseudonymised"
    }
    eba_t1_counterparty {
        uuid tape_id FK
        int row_no
        text f1_02 "Counterparty Identifier"
        text f1_06 "Legal Type"
        uuid party_id FK
    }
    eba_t2_links {
        uuid tape_id FK
        text sub_template "2.1|2.2|2.3|2.4"
        text f2_00
        text f2_01
        text f2_02
        text f2_03
    }
    eba_t3_loan {
        uuid tape_id FK
        text f3_01 "Loan Identifier"
        text f3_12 "Legal Balance"
        uuid account_id FK
    }
    eba_t4_1_protection {
        uuid tape_id FK
        text f4_00
        uuid protection_id FK
    }
    eba_t4_2_mortgage {
        uuid tape_id FK
        text f4_43
        uuid mortgage_id FK
    }
    eba_t5_collection_month {
        uuid tape_id FK
        text f5_00
        int month_offset
        bigint total_minor "5.03"
        bigint from_collateral_minor "5.04"
    }
```

Each `eba` table has one column per catalogue field (`f<id>`, raw text plus typed column where useful); the diagram shows only keys. Mapping rules both ways: `docs/reference/eba_gap_analysis.md` §3–4.

## 4. State machines

### 4.1 Account

```mermaid
stateDiagram-v2
    [*] --> staged : boarding batch committed
    staged --> [*] : batch rolled back
    staged --> awaiting_first_letter : batch confirmed [active mandate covers portfolio]
    awaiting_first_letter --> in_collection : first letter sent [R124-4 validator passed, archived]
    in_collection --> arrangement : plan agreed or promise recorded
    arrangement --> in_collection : plan broken or promise broken
    arrangement --> closed_paid : plan completed and balance zero
    arrangement --> closed_settled : settlement completed, discount posted
    in_collection --> closed_paid : balance zero
    in_collection --> legal : escalation approved by a human
    legal --> in_collection : procedure abandoned
    legal --> closed_paid : recovered in full
    in_collection --> closed_uncollectable : time-barred or written off by owner
    in_collection --> closed_recalled : client recall
    arrangement --> closed_recalled : client recall
    closed_paid --> in_collection : payment reversed or charged back
    awaiting_first_letter --> on_hold : blocking hold
    in_collection --> on_hold : blocking hold
    arrangement --> on_hold : blocking hold
    legal --> on_hold : blocking hold
    on_hold --> awaiting_first_letter : hold lifted [first letter not yet sent]
    on_hold --> in_collection : hold lifted [first letter sent]
    on_hold --> closed_uncollectable : debt extinguished (e.g. personal recovery, liquidation closed)
    on_hold --> closed_recalled : client recall
    closed_paid --> [*]
    closed_settled --> [*]
    closed_uncollectable --> [*]
    closed_recalled --> [*]
```

| Rule | Detail |
|---|---|
| Outbound in `awaiting_first_letter` | Only the R124-4 first letter (CPCE-04). Every later step carries the first-letter reference (CPCE-05) |
| Guardrail | Any blocking `account_hold` stops all outbound actions; flows cannot override (CHANNELS §4.1) |
| Hold scopes | `dispute`, `wrong_party`, `recalled`: outbound. `deceased`: **not an account hold** (founder 2026-11-07): outbound to the deceased party's own contact points stops; collection continues against the estate/heirs (`party_role = heir`, notary), so the account moves to an estate workflow. `surendettement` (after admissibility): outbound **and** payment requests, plan instalments suspended (HOLD-01, L722-5). `collective_proceeding`: outbound, payment requests, accruals per rule pack (HOLD-02, INT-10). **Since M3a-3 (design §2.2 #11):** hold scopes never change interest (the engine ignores them); the legal stops come from the hold's event — its admissibility or its opening judgment, given with the hold (`place_account_hold(…, p_legal_date)`) or later (`record_hold_legal_date`); without it the file's calculation is blocked (« date légale à saisir »); lifting a hold never resumes interest |
| On-hold return | `on_hold` returns to the state implied by the guards, not blindly to the previous one; plans suspended during a hold resume or are cancelled (Payment Plan machine) |
| Accruals | The engine keeps accruing in every non-closed state unless a recorded event and the rule pack stop it (never a hold scope, M3a-3) |
| Ownership change | Not a state: a new `claim_ownership_period` row. A sale to a new owner with another servicer closes servicing via `closed_recalled` |

### 4.2 Payment plan

```mermaid
stateDiagram-v2
    [*] --> proposed : debtor (portal), collector or flow offer
    proposed --> active : accepted [inside client envelope]
    proposed --> pending_client_approval : accepted [outside envelope]
    pending_client_approval --> active : client approves
    pending_client_approval --> rejected : client rejects
    proposed --> expired : not accepted in time
    active --> active : instalment paid
    active --> grace : instalment missed
    grace --> active : cured within grace days
    grace --> broken : not cured
    active --> completed : last instalment paid
    active --> suspended : blocking hold (e.g. surendettement admissible)
    grace --> suspended : blocking hold
    suspended --> active : hold lifted, schedule re-based
    suspended --> cancelled : hold leads to extinction or new plan imposed
    active --> cancelled : replaced by a new plan or client recall
    completed --> [*]
    broken --> [*]
    rejected --> [*]
    expired --> [*]
    cancelled --> [*]
```

| Rule | Detail |
|---|---|
| Envelope | From `mandate_terms.plan_envelope` and `settlement_authority` (max duration, min instalment, max discount). Inside → automatic (rule, not model: GDPR-06) |
| Settlement | `kind = settlement`: on `completed`, post a forgiveness entry for the agreed discount |
| Client information | Any proposal other than immediate payment is reported to the client unless the mandate says otherwise (CPCE-06) |
| Amounts | Instalment amounts come from the engine's statement at agreement date; never typed or LLM-generated |
| Broken | Emits `plan_broken`; the account returns to `in_collection` |

### 4.3 Communication

```mermaid
stateDiagram-v2
    [*] --> requested : flow step, collector or system event
    requested --> blocked : guardrail fails (hold, consent, invalid contact, missing locked block)
    requested --> rendered : template + statement variables frozen, content hashed
    rendered --> queued : idempotency key reserved
    queued --> sent : provider accepted
    queued --> failed : provider error
    sent --> delivered : delivery receipt or AR signed
    sent --> failed : bounce, invalid number, NPAI returned
    sent --> unclaimed : registered mail or LRE not collected
    delivered --> read : read receipt (platform-provided only, no pixels)
    delivered --> replied : inbound reply linked
    read --> replied : inbound reply linked
    failed --> [*] : fallback creates a new communication (fallback_of)
    blocked --> [*] : ops task if no eligible channel
    delivered --> [*]
    read --> [*]
    replied --> [*]
    unclaimed --> [*]
```

| Rule | Detail |
|---|---|
| Pre-send gate | Same gate for first try and fallback: holds, contact validity, consent (LRE for non-professionals → else paper LRAR; LRE-01), locked blocks renderable on the channel, then business caps (CHANNELS §4.1) |
| First letter | `first_letter = true` requires the R124-4 validator on the rendered content; the exact rendered content and proof are archived (CPCE-04) |
| GDPR | First communication on any channel carries the art. 14 block or link (GDPR-01) |
| Proof | Rendered content (`content_sha256`, `storage_path`) and every provider event are append-only |
| Contact effect | Hard bounce, invalid number, NPAI → `contact_point.status = invalid`; channel restrictions → channel health, not the contact |
| Tracking | `read` only from platform receipts; e-mail open pixels off by default (GDPR-08) |

### 4.4 Boarding batch

```mermaid
stateDiagram-v2
    [*] --> uploaded : files stored with SHA-256
    uploaded --> profiled : profiling done
    profiled --> mapping_proposed : LLM (mock first) proposes mapping with confidence
    mapping_proposed --> mapping_approved : human review accepts or edits
    mapping_approved --> transformed : declarative transformations applied
    transformed --> validated : no blocking issue
    transformed --> needs_fix : blocking issues
    needs_fix --> mapping_proposed : mapping or files changed
    validated --> staged : DQ report produced, rows in staging
    staged --> committing : ops commits [reconciliation within tolerance or override with reason]
    committing --> committed : worker writes the rows and the opening plan
    committing --> staged : commit failed (reason shown)
    committed --> confirming : ops_manager confirms [active mandate]
    confirming --> confirmed : worker posts the opening balances
    confirming --> committed : mandate inactive or posting failed
    committed --> rolled_back : ops rolls back
    draft --> abandoned
    uploaded --> abandoned
    needs_fix --> abandoned
    staged --> abandoned
    confirmed --> [*]
    rolled_back --> [*]
    abandoned --> [*]
```

| Rule | Detail |
|---|---|
| Commit | Requested by ops (checks: rights, cut-off date, reason when totals differ), then run by a worker job in one transaction (M2a-3: ~20 s at 50k loans, above the API's 8 s); a refused commit goes back to `staged` with its reason. Writes Layer-2 rows with `boarding_batch_id`; accounts in `staged`; computes the opening plan and checks it against the DQ report (`opening_plan`); nothing reaches the ledger; no outbound activity |
| Rollback | Allowed only before confirmation; deletes the batch's Layer-2 rows (no ledger row exists yet) |
| Confirm | Requires an active `mandate` covering the portfolio (R124-3, CPCE-03), at the request and again when the worker runs; the worker posts one opening entry per account (components, effective date = cut-off; Σ = DQ reconciled outstanding minus the accounts already in the portfolio, which are not boarded again), moves accounts to `awaiting_first_letter` and starts flows (ADR-0012) |
| Abandon | Any step before commit (not while the commit job runs); prepared staging rows are deleted |
| Versioning | Re-boarding the same tape creates `version + 1`; mapping profiles are versioned and reused per seller/client |
| Mandatory fields | Severity from the catalogue and `conformance` (gap analysis §3.3) |

### 4.5 Bank statement (M2b-2)

```mermaid
stateDiagram-v2
    [*] --> awaiting_upload : admin or ops manager registers the file (SHA-256, size, account)
    awaiting_upload --> uploaded : file stored, import queued
    uploaded --> imported : worker books new lines (one transaction)
    uploaded --> rejected : file too large, unreadable or inexact, wrong account or currency, unbalanced, closed account, reference conflict
    uploaded --> failed : technical error after the retries
    imported --> [*]
    rejected --> [*]
    failed --> [*]
```

| Rule | Detail |
|---|---|
| Same file | The same SHA-256 for the same bank account is one statement: uploading it again opens the existing one (a rejected or failed file can be sent again) |
| Same lines | Lines already reported for the bank account are skipped (counted as « déjà importées »); nothing is booked twice |
| Same entry | A camt.053 entry keeps its key with or without a single detail (`e:<ref>#1`); an entry already imported that comes back split another way refuses the file (`entry_detail_differs`) |
| Other account | A file already sent for another bank account of the servicer is refused at upload and at import; so is a CSV whose bank operation (id, day, amount, direction) is on another account (`imported_on_other_account`) |
| Refusal | Nothing of the import is written; the statement keeps a stable code, worded in French on the page |
| Warnings | Opening balance ≠ the closing of the statement covering the day before, or a sequence gap: « relevé manquant ? » (not checked when an imported statement already covers that day); dates overlapping an imported statement |

### 4.6 Payment (M2b-3, M2b-4)

```mermaid
stateDiagram-v2
    [*] --> unmatched : credit imported, cash_in posted
    unmatched --> matched : rule or ops assign a file (gated: a reason, or ready)
    matched --> allocated : allocation posted, nothing left
    matched --> partially_allocated : allocation posted, overpayment left in 4710
    matched --> allocated : forwarded to the client (recall, before cut-off, ratification)
    partially_allocated --> allocated : rest allocated on another file of the debtor (written request)
    allocated --> matched : ops reverse the allocation (allocation_reversed)
    partially_allocated --> matched : ops reverse the allocation (allocation_reversed)
    allocated --> partially_allocated : another file's allocation reversed (overpayment again)
    allocated --> partially_allocated : its own file's reversed, another file's kept (allocation_reversed)
    partially_allocated --> allocated : « Imputer » after its own file's reversal (allocated there again)
    matched --> unmatched : ops unassign (nothing allocated)
    unmatched --> allocated : forwarded on the client's ratification (rolled-back batch)
    unmatched --> refund_pending : ops ask a refund (M2b-6)
    matched --> refund_pending : ops ask a refund (held, other currency, closed…)
    partially_allocated --> refund_pending : refund of the overpayment
    refund_pending --> refunded : refund debit booked, nothing allocated
    refund_pending --> allocated : refund debit booked, allocations kept
    refund_pending --> unmatched : refund cancelled (back to its state)
    allocated --> partially_allocated : refund bounced (back to its overpayment)
    unmatched --> returned : bank return in full
    matched --> returned : bank return in full
    allocated --> returned : bank return in full (allocations reversed at the return date)
    partially_allocated --> returned : bank return in full
    refund_pending --> returned : bank return in full (refund cancelled)
    allocated --> matched : partial return (partial_return: allocations reversed, the rest waits)
    returned --> [*]
    refunded --> [*]
```

| Status | Ledger position | Review reasons met in M2b-4 |
|---|---|---|
| `matched` | nothing allocated (A = 0) | none (ready: the job allocates), `nothing_due`, `credit_note_to_apply`, `allocation_reversed`, the gates of M2b-3 |
| `partially_allocated` | A > 0, something left (U > 0) | `overpayment`; `allocation_reversed` (its own file's allocation reversed while another file keeps its share: « Imputer » sends it back to its file); none (ops sent the rest to another file, or back to its own: waiting for the job) |
| `allocated` | A > 0 (allocations and forwards), U = 0 | none |
| `refund_pending` (M2b-6) | a refund requested, not executed (U ≥ its amount) | none (the request keeps the state it came from) |
| `refunded` (M2b-6) | A = 0, U = 0, R = amount | none |
| `returned` (M2b-6) | A = 0, U = 0 (final) | none |

M2b-6 adds `partial_return` (a partial bank return reversed every allocation: « Imputer » allocates the rest from the return date, or ops refund it). A payment waits for its refund while one is requested, and only then (a reversal meanwhile is refused); one refund at a time per payment. The nightly checks compare every payment's status with this table.

Gates, first that applies (match runs, the job and the confirmation sheet alike): file not confirmed, closed, other currency, **an active surendettement or collective-proceeding hold, then** booked before the servicing start (review fix: the hold is reported first, so the client is told), nothing left to pay, a credit note to compensate (job only). Ops' decisions add up: « Lever le blocage » (the judge's authorisation) and « Imputer » (the cut-off checked, a credit note not invoked, nothing due checked) each add the gate shown to the payment's released set (`allocation_instruction.releases`, every decision kept in `decisions`), which the job consumes when it allocates; a payment behind two gates passes both. A held file's payments are never forwarded to the client and its credit notes are not applied while the hold is active.

**Receipt** (M2b-5): `v1 original → vN update | void`, each version kept; a new version only when its content changes; `void` when the payment leaves its file, before anything about another file (a later file gives an `update`, same number); a bank return (M2b-6) voids it for good.

**Bank lines** (M2b-6): `return` / `refund_out` lines are `unclassified → return_linked | refund_linked | refund_returned | explained` (the link is final; until then, `bank_debit_review` says why the job left them to ops; `explained` never for a debit, which is linked or stays unclassified: review fix); `other_debit` lines are explained gaps, or `unclassified → refund_linked | return_linked | explained` when listed to classify (the amount of a refund waiting for its debit on the same bank account); `suspected_duplicate` lines are `held → released | duplicate`.

### 4.7 Remittance run (M2c-4)

`draft` (preparing → prepared, or preparation failed — no job, never prepared, the failure's step `prepare`: nothing retries it, « Actualiser » does; « Actualiser » prepares again with a new K; back from approval with a reason) → `approved` (lines frozen, documents numbered, payout ordered) → `sent` (its file downloaded or marked as transmitted, M2c-6a; back to `approved` when that file is cancelled — review T1: asked by one person, confirmed by another, with the statement's evidence; after download its own transfer is cancelled that way before the run can be, `payout_in_downloaded_file`) → `booked` (payout debited, M2c-6b). `draft` → `booked` when nothing is transferred (N = 0: the settlement posted at approval). `draft` → `cancelled` (« Abandonner »: items unreserved); `approved` → `cancelled` before its transfer is in a file: a full credit note per invoice of the run, a corrective invoice per mandate and VAT rate re-charging what the run's credit notes credited on earlier invoices, lines released, the tier history exactly as before the run (M2c-4 review). Never back from `approved`. An approval refuses a run on its own — locked by a job or another command (`busy`), changed since the page (`stale`), late without a reason — and the others go on.

### 4.8 Transfer and transfer file (M2c-6a and its review: T1, T2)

```mermaid
stateDiagram-v2
  [*] --> pending : generate_transfer_file (checks under the locks)
  pending --> generated : job wrote it (SHA-256)
  pending --> failed : job failed for good
  pending --> superseded : cancelled, or a new generation
  generated --> superseded : new generation / « Annuler le fichier » / download refused (file_stale, file_blocked)
  generated --> downloaded : first download (checks re-run)
  downloaded --> sent : « Marquer comme transmis »
  downloaded --> superseded : two-step cancellation (not_uploaded), evidence — off until M2c-6b
  sent --> superseded : two-step cancellation (not_uploaded), evidence — off until M2c-6b
  downloaded --> rejected : two-step cancellation (rejected_by_bank), evidence — off until M2c-6b
  sent --> rejected : two-step cancellation (rejected_by_bank), evidence — off until M2c-6b
  superseded --> [*]
  rejected --> [*]
  failed --> [*]
```

- A **download** of a `generated` file re-runs the generation's checks under the same locks; one that fails supersedes the file, is not served, and is recorded nowhere as a download (review T2). A file holding a transfer cancelled since its download is never served again.
- The **two-step cancellation** of a `downloaded` or `sent` file (review T1; off until M2c-6b (ADR-0014 M2c-6a round 5; OQ-81): `bank_booking_required`): `request_transfer_file_cancellation` (attestation, reason, evidence) leaves the file as it is; `confirm_transfer_file_cancellation` by **another** person, with the evidence still holding, makes it `superseded` (`not_uploaded`) or `rejected` (`rejected_by_bank`), its payouts and refunds re-issued under fresh end-to-end ids (review round 3: the old ones cancelled; see « Virement ») — except one the bank debited then returned, which is cancelled — (its sweep cancelled, recomputed at the next file), its runs back to `approved`. The evidence: the paying account's imported statements cover every business day from the first requested execution date to the business day after the last — those days over (review round 2, D1), each in a camt.053 the bank produced after it and within one of its sections' whole days, never across a break in the balances (review rounds 3 and 4, E4, G3), or in a CSV uploaded after it and not its last booking day —, with no debit of the file (by end-to-end id, or any debit by PmtInfId) and none of its transfers booked — or its rejection.

```mermaid
stateDiagram-v2
  [*] --> ordered : approval (RMT) / refund in file (RFD) / generation (SWP)
  ordered --> in_file : generation (not held out)
  in_file --> ordered : its file superseded or failed before any download (a sweep: cancelled)
  in_file --> cancelled : its downloaded file cancelled in two steps — re-issued as a new transfer (replaces_transfer_id); off until M2c-6b
  ordered --> cancelled : run or refund cancelled (never once debited already)
  in_file --> cancelled : file not downloaded: run or refund cancelled (file superseded first)
  in_file --> cancelled : downloaded file: two-step cancellation of this transfer, evidence; off until M2c-6b
  in_file --> cancelled : downloaded file cancelled in two steps, this transfer debited then returned; off until M2c-6b
  in_file --> booked : its debit booked (M2c-6b; a refund by its RFD link)
  booked --> returned : the payee's bank sent it back
  cancelled --> [*]
  returned --> [*]
```

- A transfer **held out** at generation (`private.transfer_hold_reason`) stays `ordered`, with its reason on « Virements ».
- **Off until M2c-6b** (review round 5, fail-closed): every transition marked so above — a downloaded or sent file closed, a transfer taken out of it — is refused while the cancellation after download is off (`bank_booking_required` from the commands; the guards refuse any other writer). A transfer of a downloaded file leaves `in_file` only `booked`, by its debit.
- **Re-issue** (review round 3; off until M2c-6b (ADR-0014 M2c-6a round 5; OQ-81): `bank_booking_required`): a payout or refund of a downloaded file cancelled whole is never filed again under its id — it is `cancelled` and a new transfer (a fresh id, the same order) replaces it; the replaces chain is read whenever « débité déjà » is asked (`private.transfer_debited_before`), so a late debit of any id in the chain, or a batch line of the cancelled file that can contain it, holds the newest one, alerts it, and refuses cancelling its run or refund.
- The **two-step cancellation of one transfer** in a downloaded or sent file (review T1, pain001#1; off until M2c-6b (ADR-0014 M2c-6a round 5; OQ-81): `bank_booking_required`): `request_transfer_cancellation` then `confirm_transfer_cancellation` by another person, each with the evidence for that transfer (no debit carrying its end-to-end id — nor a batch debit of its PmtInf that only its siblings explain, and that no other of its siblings could explain instead (`batch_ambiguous`) —, or its return, over the same window once over), and only from a file the bank executed in part (`file_not_executed` otherwise: the file's own cancellation is the exit; review round 2). The rest of the file is unchanged. Then its run (`cancel_remittance_run`, refused with `payout_in_downloaded_file` before) or its refund (`cancel_refund`) can be cancelled; a sweep is recomputed at the next file.

- **Débit sans nos références** (M2c-6b-3a, L; COMPLIANCE OQ-80 (p); meaningful once cancellation after download is on):
  a debit of a dedicated account carrying neither our end-to-end id nor our PmtInfId (a CSV export without the
  reference column, a camt.053 entry without references), or a reference that is not ours to the payee's IBAN, at the
  amount of a transfer that was in a downloaded file, from its execution date there, not booked nor linked
  (`private.transfer_unreferenced_lines`). For a transfer cancelled since, it is its **possible late execution**: its
  re-issue is held (`already_debited`), its run's or refund's cancellation refused, the client's other payouts
  (`client_payout_debited_late`) or the payment's other refunds (`payment_refund_debited_late`) held, the file's
  cancellation on evidence refused (`unreferenced_debit_open`) — until ops book it (« Comptabiliser… ») or classify it.
- **Débit tardif d'un virement annulé (prédécesseur tardif)** (M2c-6b-3a-2, E–G; COMPLIANCE OQ-80; meaningful once
  cancellation after download is on): a payout x cancelled out of a downloaded file — the file cancelled whole and x
  re-issued, or x cancelled alone — whose run is still approved or sent and whose run's live transfer chain holds x
  (`private.transfer_late_predecessor`), then executed late by the bank. « Comptabiliser… » books that line as **its
  run's payout** (« Débit d'un reversement »): `remit:<x>` and `settle:<run>` at the line's date, the run booked (its
  R124-6 row written when that date is past its deadline, none when on time); x stays `cancelled`, with no entry of its
  own (its debit is its `payout` booking's), and the run's live end is withdrawn — its re-issue cancelled, the file it
  is in superseded when not downloaded yet. Refused `reissue_in_downloaded_file` (the file's number in the detail) while
  that re-issue is in a downloaded or sent file: the bank confirms which it executed and that file is cancelled on
  evidence first; refused `already_debited` once a transfer of the chain is debited or booked. Its return (« Virement
  revenu ») reverses its payout booking's entry; every reader of « booked » (I20, the deadlines, the alerts, the run
  page, the client's « Reversements », « Suivi ») takes it as the run's paid transfer. Review round 1 (ADR-0014
  « M2c-6b-3a-2 review fixes »): executed as a detail of an entry the bank kept unsplit, it holds its re-issue and is
  booked from that entry as from its own line; two debits of one run's chain in one entry are never two payouts of the
  run (`unsplit_not_bookable`); executed again after its return, « Virement hors reversement » nets that return's item;
  an on-time debit of it that waits unbooked holds the run's R124-6 row back, and the run's rows are judged at it when
  the import books the re-issue's later debit.
- **Quote-part retenue** (M2c-6b-3a, A): a sweep made while the servicer's share had already left once — by a sweep
  cancelled out of a downloaded file that the bank executed late, its debit still open or booked by ops only after this
  sweep was made (`private.sweep_after_debited_cancelled`, servicer-wide): held `cancelled_sweep_debited` (generation's
  D4, the file's first download, its re-download, the nightly alert). Once ops book the cancelled sweep's debit as its
  own (« Comptabiliser… », then « Virement au compte propre » of it: review round 1, pages-texts-1), the next sweep is
  proposed again from what 4679 then shows.
- **Rule 3b's (iv)** (M2c-6b-3a, K): a refund or a sweep cancelled out of a downloaded file is a candidate of a debit
  without our reference at its amount: beside another candidate the line is ambiguous; alone, a sweep's late debit is
  booked as that sweep's, a refund's is refused `cancelled_transfer_matches` (no booking kind yet: OQ-81 (b)).
  Review round 1 (LD-1, LD-2; COMPLIANCE OQ-80 (q)): never beside the in-flight transfer that replaces it — a
  cancelled payout (iii) beside the in-flight payout re-issuing it or re-paying its run's collections, a cancelled
  sweep (iv) beside the in-flight sweep made after its cancellation: the line is that transfer's own debit.
- **Refund barred by a cancelled transfer** (M2c-6b-3a, D; review round 1, DP-1, DP-2): a debit carrying neither an
  end-to-end id nor a PmtInf never executes a refund while rule 3b finds a transfer cancelled out of a downloaded
  file that it may be (`private.refund_line_barred_by`): a payout (cancelled, not only returned) or a sweep, any
  refund for a refund in a downloaded file, a refund of another payment for one not handed out yet; « Lier » does
  not list it (`payout_candidate`, `reissue_in_downloaded_file`, `cancelled_transfer_matches`).

## 5. Open questions (❓ founder)

**Answered by the founder on 2026-11-07** (see `docs/PHASE0_REVIEW.md` §D): Q1 one account per (client, debtor) with invoices as items; Q2 components + balancing line up to `3.12`; Q4 deceased → collect against heirs, insolvency hold only on proof of the Banque de France admissibility decision (or court judgment); Q5 receive and forward; Q7 10 days, per client; Q8 one dossier per loan; Q3 no outbound until the batch is confirmed; Q6 5 business days, silence = proposal expires. Gap-analysis questions: our plans are **not** exported as forbearance (seller's measures only); percentages exported as ratios (`0.05`).

1. **Account grain for invoices:** one account per (client, debtor) with invoices as `claim_item`s (proposed), or one account per invoice?
2. **Opening balance for bank tapes:** collect on `3.12` legal balance, or on `3.09 + 3.10 + 3.11`? (gap analysis Q1)
3. **Staged accounts:** confirm that accounts get no outbound activity until the batch is **confirmed**, not just committed.
4. **Hold on deceased / insolvency flags from the tape (`1.09`, `1.31`, `1.32`):** auto-apply the hold at boarding, or propose and let ops confirm (proposed: propose, ops confirms; outbound blocked while pending)?
5. **Recall:** when a client recalls an account, do we keep servicing payments that arrive afterwards (forward them), or refuse them?
6. **Client approval outside the envelope:** fixed response deadline for the client, and what happens on silence (proposed: proposal expires)?
7. **Grace period for missed plan instalments:** default number of days before a plan is `broken` (proposed: 10 days, configurable per client)?
8. **Co-debtors:** one dossier per loan with all co-borrowers/guarantors as parties (proposed), or one dossier per debtor?
