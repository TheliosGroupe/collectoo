# Calculation rules — claim types and rule packs

> **Status: draft, every legal reading and every number marked TO VALIDATE by the founder and counsel.**
> Legal texts read on 2026-11-07 via LibreJustice (Légifrance mirror). Legal obligations and their enforcement points: `docs/COMPLIANCE.md` (IDs like INT-05 refer there). Open questions: OQ-n in `docs/COMPLIANCE.md`.

## 1. Principles (from BRIEF §3.3)

- One engine, many **rule packs**. A rule pack is versioned **data** (YAML in the repo, loaded into `rule_pack` / `rule_pack_version` tables), never a code branch.
- The balance at any date = f(ledger events, rule-pack version effective at each date, rate tables). Nothing stored that can't be recomputed.
- Money: integer **cents** + currency. Rates: `Decimal`. Never floats.
- Every computed line in a statement of account (*décompte*) carries: component, base, rate, period, day count, legal/contract reference, rule-pack version.

## 2. Engine conventions (as built in M3a-4 — TO VALIDATE, founder decisions D1 and D2)

The conventions are data: a block of each rule pack (`conventions:`, schema `rule-pack/1`), which a golden case may
override to tell a convention from an error (design §7.1, §14.1). The engine (`collectoo_worker.engine`, `engine-1`; ADR-0015
« Engine core and golden harness ») builds the defaults of design §20 D1 and D2; the alternatives below are the conventions
as this section first wrote them, and every worked example of §6 runs under both (golden cases `example-N.d1` and
`example-N.as-written`).

| Topic | Built default (D1, D2) | Alternative (as first written here) | Overridable by |
|---|---|---|---|
| First day | the day after the triggering date: the due date ([L441-10](https://librejustice.fr/norm/fr/code-de-commerce/l441-10) II « exigibles le jour suivant la date de règlement »), the receipt of the mise en demeure, the acceleration (`first_day_offset: 1`) | the triggering date itself (`first_day_offset: 0`) | pack, golden case |
| Period | `[first day, end)`: `days = end − start`; the base drops on a payment's day (the payment day is not charged on what it paid) and rises on a return's day; a décompte « au D » holds the days before D | the same | — |
| Year | the calendar year: 365 days, **366 in a leap year**; a line is split only where the year length changes (`year: calendar`) | ACT/365 fixed, 365 days even in a leap year (`year: ACT/365F`) | pack, golden case; a professional loan's contract day count (`ACT/360`, `30/360`, `30E/360` with its own day formula) for its contract-rate streams; consumer packs refuse 360-day bases |
| Rounding | each line (an economic segment: a maximal period of one stream on one item with the same base, rate, year length and state) rounded half-up to the cent once, in exact integers; a reading inside a line takes `round(exact to that day)`, so the total never depends on posting dates (design §8.4) | the same (« round half-up when posting a segment » gave the same lines in §6) | — |
| Rates | integer micro-percent; `times`, `plus_pp` and `lowest_of` exact; a missing published rate stops the stream at the last known day (`provisional`), never guessed (§4.3) | — | — |
| Schedule interest | as the schedule says (monthly rate = annual / 12, interest rounded per period, the last instalment adjusts) | — | contract |
| Time zone | business dates in Europe/Paris; timestamps stored UTC | — | — |

## 3. Claim types × rule-pack parameters

Legend: ✅ = text verified; ⚖️ = interpretation to validate; ❓ = not verified yet. "Contract" = taken from the contract data at boarding.

### 3.1 Bank credit

| Parameter | Consumer instalment loan | Revolving credit | Overdraft | BNPL / split payment | Mortgage (consumer) | Professional / SME loan |
|---|---|---|---|---|---|---|
| **Balance components** | capital outstanding, unpaid instalments (capital + interest split), contractual interest, late interest, statutory indemnity, insurance premiums (if financed in instalments), taxable costs (on proof) | drawn capital, accrued interest, late interest, statutory indemnity, taxable costs | debit balance, interest, late interest, indemnity, taxable costs | instalments due, fees allowed by contract and regime ❓ | capital outstanding, accrued interest, late interest, indemnity (cap), taxable costs | capital outstanding, unpaid instalments, contractual interest, late interest (contract), contractual indemnity (penalty clause), insurance, costs |
| **Allowed debtor charges** | **Only** L312-39 items + taxable costs; no flat recovery fees ✅ [L312-38](https://librejustice.fr/norm/fr/code-de-la-consommation/l312-38) | same regime as consumer credit ⚖️ | same ⚖️ | depends on whether in CCD scope (CCD2 widens it) ❓ | only L313-51 items + taxable costs ✅ [L313-52](https://librejustice.fr/norm/fr/code-de-la-consommation/l313-52) | per contract; penalty clauses reducible by the judge (Code civil 1231-5) ⚖️ |
| **Interest basis before acceleration** | contractual rate on schedule; late interest on unpaid instalments per contract ⚖️ OQ-4 | contractual rate | contractual rate | contract ❓ | contractual; or rate increase ≤ +3 pts if not accelerated ✅ [L313-50](https://librejustice.fr/norm/fr/code-de-la-consommation/l313-50), [R313-26](https://librejustice.fr/norm/fr/code-de-la-consommation/r313-26) | contractual + late margin (contract) |
| **Interest basis after acceleration** | late interest **at the loan rate** on sums remaining due ✅ [L312-39](https://librejustice.fr/norm/fr/code-de-la-consommation/l312-39) | same ✅ | same ⚖️ | ❓ | late interest at the loan rate ✅ [L313-51](https://librejustice.fr/norm/fr/code-de-la-consommation/l313-51) | contract (typically loan rate + margin) |
| **Start events** | due date; *déchéance du terme* (acceleration, after formal notice per contract/case law ⚖️); judgment; L313-3 +5 pts | same | same | same | resolution (acceleration); judgment | due date; acceleration; judgment |
| **Indemnity** | 8 % of capital outstanding at default if accelerated ✅ [D312-16](https://librejustice.fr/norm/fr/code-de-la-consommation/d312-16); else 8 % of unpaid instalments, 4 % of deferred ✅ [D312-17](https://librejustice.fr/norm/fr/code-de-la-consommation/d312-17) | same scale ⚖️ | same ⚖️ | ❓ | ≤ 7 % of capital outstanding + accrued unpaid interest ✅ [R313-28](https://librejustice.fr/norm/fr/code-de-la-consommation/r313-28) | contractual penalty clause ⚖️ |
| **Capitalisation** | **forbidden** (case law) ✅⚖️ INT-06 | forbidden ⚖️ | forbidden ⚖️ | ❓ | **forbidden** (case law) ✅⚖️ | allowed if contract/judgment provides, interest due ≥ 1 full year ✅ [1343-2](https://librejustice.fr/norm/fr/code-civil/1343-2) |
| **Limitation** | **2-year forclusion** for payment actions from the first unregularised payment incident (or other listed events) ✅ [R312-35](https://librejustice.fr/norm/fr/code-de-la-consommation/r312-35) | same, incl. unregularised over-limit ✅ | same, incl. unregularised overdraft past the L312-93 period ✅ | ❓ | **2-year prescription** for professionals vs consumers ✅ [L218-2](https://librejustice.fr/norm/fr/code-de-la-consommation/l218-2): each instalment from its due date; capital outstanding from acceleration ✅ [Cass. 1re civ. 11 Feb 2016, 14-22.938](https://librejustice.fr/decision/6D7SQL7uL4qx) | 5 years ✅ [Code de commerce L110-4](https://librejustice.fr/norm/fr/code-de-commerce/l110-4) (commercial) or [Code civil 2224](https://librejustice.fr/norm/fr/code-civil/2224) |
| **Allocation order** | interest before capital ✅ [1343-1](https://librejustice.fr/norm/fr/code-civil/1343-1); between debts ✅ [1342-10](https://librejustice.fr/norm/fr/code-civil/1342-10) | same | same | same | same | same, contract may specify |
| **Legal regime switch** | `pre_ccd2` vs `ccd2` by contract date vs 20 Nov 2026 ✅ [ord. 2025-880 art. 99](https://librejustice.fr/norm/fr/ordonnance-n-2025-880-du-3-septembre-2025-relative-au-credit-a-la-consommation/99) | open-ended contracts running at 20 Nov 2026 get some new articles ✅ (art. 99 III) | same ✅ | CCD2 brings more BNPL into scope ❓ | — | — |

### 3.2 Civil and commercial claims

| Parameter | B2B invoice | B2C invoice / subscription | Rent and charges | Private loan between individuals | Judgment debt (enforceable title) |
|---|---|---|---|---|---|
| **Balance components** | principal (TTC), late-payment penalties, €40 flat indemnity, further costs on proof | principal (TTC), legal-rate late interest, contractual penalty clause if any ⚖️ | rent arrears, charges, legal-rate interest ⚖️ | principal, contractual interest (if written), legal-rate interest | principal, interest per judgment, costs (art. 700 CPC, dépens), enforcement costs |
| **Allowed debtor charges** | €40 ✅ [D441-5](https://librejustice.fr/norm/fr/code-de-commerce/d441-5) + proven extra costs ✅ [L441-10](https://librejustice.fr/norm/fr/code-de-commerce/l441-10); **no** other recovery fees without title ✅ [L111-8](https://librejustice.fr/norm/fr/code-des-procedures-civiles-d-execution/l111-8) ⚖️ OQ-2 | **no** recovery fees without title ✅ L111-8 | **no** recovery fees without title | **no** recovery fees without title | enforcement costs on the debtor (L111-8 al. 1) ✅ |
| **Interest basis** | contract rate (≥ **3 × legal rate**) or ECB MRO **+10 pts** (rate at 1 Jan for H1, 1 Jul for H2) ✅ L441-10 II | **legal rate** "other cases" (creditor is a professional) ✅ [L313-2](https://librejustice.fr/norm/fr/code-monetaire-et-financier/l313-2) | legal rate ⚖️ | contract (written) or legal rate; consumer-creditor rate if the lender is a private individual ✅ L313-2 | legal rate (creditor-status dependent) **+5 pts** from 2 months after enforceability ✅ [L313-3](https://librejustice.fr/norm/fr/code-monetaire-et-financier/l313-3) |
| **Start events** | day after the payment date on the invoice, **no reminder needed** ✅ | **mise en demeure** ✅ [1231-6](https://librejustice.fr/norm/fr/code-civil/1231-6), [1344](https://librejustice.fr/norm/fr/code-civil/1344) | mise en demeure ⚖️ | per contract / mise en demeure | judgment date / date set by the judgment; +5 pts trigger |
| **Capitalisation** | if contract/judgment provides, ≥ 1 year ✅ 1343-2 | same ✅ (consumer-protection limits to check ⚖️) | same ⚖️ | same | if the judgment orders it |
| **Limitation** | 5 years ✅ L110-4 / 2224 | **2 years** ✅ L218-2 | **3 years** ✅ [Loi 89-462 art. 7-1](https://librejustice.fr/norm/fr/loi-n-89-462-du-6-juillet-1989-tendant-a-ameliorer-les-rapports-locatifs-et/7-1) (residential lease) | 5 years ✅ 2224 | **10 years** for execution ✅ [CPCE L111-4](https://librejustice.fr/norm/fr/code-des-procedures-civiles-d-execution/l111-4) |
| **Insolvency of debtor** | interest stops; €40 not claimable when payment barred ✅ [L622-28](https://librejustice.fr/norm/fr/code-de-commerce/l622-28), L441-10 | n/a (consumer → surendettement hold) | surendettement exception for rent with court-granted delays ✅ [L722-5](https://librejustice.fr/norm/fr/code-de-la-consommation/l722-5) al. 3 | — | — |
| **Allocation order** | interest first ✅ 1343-1; €40 position ⚖️ OQ-7 | interest first ✅ | ⚖️ | interest first ✅ | per judgment / 1343-1 |

### 3.3 B2B invoice pack (M3b-1 — TO VALIDATE)

`worker/rule_packs/b2b_invoice.commercial_b2b/2019-04-26.r1.yaml`, applying by accrual day from 2019-04-26 (the
ordonnance's version of L441-10). Not validated: every figure it gives is « Calcul indicatif », never a balance owed.

| Rule | As built | Text |
|---|---|---|
| Penalties | from the day after the due date, without reminder, on the principal | L441-10 II « exigibles le jour suivant la date de règlement figurant sur la facture » ; Cass. com. 3 mars 2009 |
| CGV rate (`cgv_rate`) | the rate as written; below 3 × the legal rate of the semester: applied as written, note « inférieur au plancher, à vérifier » | L441-10 II; OQ-54 (founder question 2) |
| Multiple of the legal rate (`legal_rate_multiple`, new) | N × the legal rate of the creditor's category, per semester | L441-10 II; CMF L313-2; OQ-54 |
| No clause (`no_clause`) | ECB of 1 January / 1 July + 10 points; a semester whose notice is not loaded: « provisoire » from its first day, never a guess | L441-10 II (founder question 3) |
| Clause unknown (`unknown`) | the lower of 3 × the legal rate and ECB + 10 | OQ-54 |
| €40 | one per late invoice, dated the day after the due date (at our servicing start when the claim policy asks for the pre-cut-off days); not counted when an opening judgment is dated on or before that day (no charge inside a stop: design §3.3 #6, LG010 — narrower than L441-10 II's own bar, an opening that « interdit le paiement à son échéance », so it claims less: OQ-56); held while the invoice is disputed (note « suspendue tant que la facture est contestée »); skipped when the seller already invoiced it; bears no interest | L441-10 II; D441-5; CJUE C-370/21 pts 23, 26, C-209/25 pt 27; OQ-56 |
| Stops | the opening judgment (sauvegarde, redressement, liquidation) stops the penalties; a judicial delay suspends them (with a reduced rate or payments on capital first: the file is hors calcul from its date); a dispute does not stop them (OQ-56, a question for counsel) | L622-28, L641-3; C. civ. 1343-5 |
| Hors calcul | a public buyer; a judgment (its interest is the judgment's) | R2192-31; C. civ. 1231-7 |
| Allocation | interest first, then the €40 (`before_principal`, overridable), then principal | C. civ. 1343-1; OQ-7 |
| Prescription (indicative) | five years from the due date, interrupted by an acknowledgement or a claim in court | C. com. L110-4; C. civ. 2224, 2240, 2241 |
| Inputs | an invoice's due date and the client's clause are required: missing, the file is blocked (« Bloqué : … »), never a default (founder question 4) | design §3.3 #8 |

The live calculation (« Solde et calcul » on the file page, `public.account_engine_summary`) computes each file through
today (the days before today), beside the ledger's figures; statuses « Calcul à jour », « Provisoire », « Bloqué », « Hors
calcul ». It posts nothing (posting is M3c-1).

## 4. Rate tables (M3a-1: loaded from the texts, one value per source)

Source of truth: `worker/rate_tables/legal_rate.yaml` and `ecb_mro.yaml` — one entry per value with its source title, URL, verbatim quote, publication date where the Journal officiel notice was opened, and the day it was read (2026-11-29). `make rates` generates the rows of `public.rate_value` (migration `20261205090000_rates.sql`; CI fails on any difference). The tables below are rendered from those files. The engine reads them through `RateBook` (`collectoo_worker.engine.rates`) or its SQL twin `private.rate_at`, in integer micro-percent: a day's rate is the value of its semester; a semester with no row is `Missing`, never guessed nor derived (ADR-0015 « Rates »; design §6).

### 4.1 Legal interest rate ([CMF L313-2](https://librejustice.fr/norm/fr/code-monetaire-et-financier/l313-2))

Two rates per semester, each read on its arrêté in full on LibreJustice (article 1 quoted verbatim; 2024-H2 was published as an extract with no numbered article, so its whole published text is quoted). The engine never computes a legal rate from [D313-1-A](https://librejustice.fr/norm/fr/code-monetaire-et-financier/d313-1-a)'s formula. Before 2015-H1 the legal rate was a single one: not loaded, so a claim needing it is blocked (`rate_missing`).

| Semester | Creditor = natural person not acting for professional needs | All other cases | Source (arrêté, art. 1 unless stated) |
|---|---|---|---|
| 2026-H2 | 6,84 % | 2,75 % | [Arrêté du 26 juin 2026](https://librejustice.fr/norm/fr/arrete-du-26-juin-2026-relatif-a-la-fixation-du-taux-de-l-interet-legal); JORF n°0151 du 30 juin 2026, NOR ECOT2616798A |
| 2026-H1 | 6,67 % | 2,62 % | [Arrêté du 15 décembre 2025](https://librejustice.fr/norm/fr/arrete-du-15-decembre-2025-relatif-a-la-fixation-du-taux-de-l-interet-legal); JORF n°0302 du 26 décembre 2025, NOR ECOT2535152A |
| 2025-H2 | 6,65 % | 2,76 % | [Arrêté du 19 juin 2025](https://librejustice.fr/norm/fr/arrete-du-19-juin-2025-relatif-a-la-fixation-du-taux-de-l-interet-legal); JORF n°0145 du 24 juin 2025 |
| 2025-H1 | 7,21 % | 3,71 % | [Arrêté du 17 décembre 2024](https://librejustice.fr/norm/fr/arrete-du-17-decembre-2024-relatif-a-la-fixation-du-taux-de-l-interet-legal); JORF n°0299 du 19 décembre 2024 |
| 2024-H2 | 8,16 % | 4,92 % | [Arrêté du 26 juin 2024](https://librejustice.fr/norm/fr/arrete-du-26-juin-2024-relatif-a-la-fixation-du-taux-de-l-interet-legal) (published as an extract); JORF n°0151 du 28 juin 2024 |
| 2024-H1 | 8,01 % | 5,07 % | [Arrêté du 21 décembre 2023](https://librejustice.fr/norm/fr/arrete-du-21-decembre-2023-relatif-a-la-fixation-du-taux-de-l-interet-legal) |
| 2023-H2 | 6,82 % | 4,22 % | [Arrêté du 27 juin 2023](https://librejustice.fr/norm/fr/arrete-du-27-juin-2023-relatif-a-la-fixation-du-taux-de-l-interet-legal) |
| 2023-H1 | 4,47 % | 2,06 % | [Arrêté du 26 décembre 2022](https://librejustice.fr/norm/fr/arrete-du-26-decembre-2022-relatif-a-la-fixation-du-taux-de-l-interet-legal) |
| 2022-H2 | 3,15 % | 0,77 % | [Arrêté du 27 juin 2022](https://librejustice.fr/norm/fr/arrete-du-27-juin-2022-relatif-a-la-fixation-du-taux-de-l-interet-legal) |
| 2022-H1 | 3,13 % | 0,76 % | [Arrêté du 26 décembre 2021](https://librejustice.fr/norm/fr/arrete-du-26-decembre-2021-relatif-a-la-fixation-du-taux-de-l-interet-legal) |
| 2021-H2 | 3,12 % | 0,76 % | [Arrêté du 16 juin 2021](https://librejustice.fr/norm/fr/arrete-du-16-juin-2021-relatif-a-la-fixation-du-taux-de-l-interet-legal) |
| 2021-H1 | 3,14 % | 0,79 % | [Arrêté du 21 décembre 2020](https://librejustice.fr/norm/fr/arrete-du-21-decembre-2020-relatif-a-la-fixation-du-taux-de-l-interet-legal) |
| 2020-H2 | 3,11 % | 0,84 % | [Arrêté du 15 juin 2020](https://librejustice.fr/norm/fr/arrete-du-15-juin-2020-relatif-a-la-fixation-du-taux-de-l-interet-legal) |
| 2020-H1 | 3,15 % | 0,87 % | [Arrêté du 23 décembre 2019](https://librejustice.fr/norm/fr/arrete-du-23-decembre-2019-relatif-a-la-fixation-du-taux-de-l-interet-legal) |
| 2019-H2 | 3,26 % | 0,87 % | [Arrêté du 26 juin 2019](https://librejustice.fr/norm/fr/arrete-du-26-juin-2019-relatif-a-la-fixation-du-taux-de-l-interet-legal) |
| 2019-H1 | 3,40 % | 0,86 % | [Arrêté du 21 décembre 2018](https://librejustice.fr/norm/fr/arrete-du-21-decembre-2018-relatif-a-la-fixation-du-taux-de-l-interet-legal) |
| 2018-H2 | 3,60 % | 0,88 % | [Arrêté du 27 juin 2018](https://librejustice.fr/norm/fr/arrete-du-27-juin-2018-relatif-a-la-fixation-du-taux-de-l-interet-legal) |
| 2018-H1 | 3,73 % | 0,89 % | [Arrêté du 28 décembre 2017](https://librejustice.fr/norm/fr/arrete-du-28-decembre-2017-relatif-a-la-fixation-du-taux-de-l-interet-legal) |
| 2017-H2 | 3,94 % | 0,90 % | [Arrêté du 26 juin 2017](https://librejustice.fr/norm/fr/arrete-du-26-juin-2017-relatif-a-la-fixation-du-taux-de-l-interet-legal) |
| 2017-H1 | 4,16 % | 0,90 % | [Arrêté du 29 décembre 2016](https://librejustice.fr/norm/fr/arrete-du-29-decembre-2016-relatif-a-la-fixation-du-taux-de-l-interet-legal) |
| 2016-H2 | 4,35 % | 0,93 % | [Arrêté du 24 juin 2016](https://librejustice.fr/norm/fr/arrete-du-24-juin-2016-relatif-a-la-fixation-du-taux-de-l-interet-legal) |
| 2016-H1 | 4,54 % | 1,01 % | [Arrêté du 23 décembre 2015](https://librejustice.fr/norm/fr/arrete-du-23-decembre-2015-relatif-a-la-fixation-du-taux-de-l-interet-legal) |
| 2015-H2 | 4,29 % | 0,99 % | [Arrêté du 24 juin 2015](https://librejustice.fr/norm/fr/arrete-du-24-juin-2015-relatif-a-la-fixation-du-taux-de-l-interet-legal) |
| 2015-H1 | 4,06 % | 0,93 % | [Arrêté du 23 décembre 2014](https://librejustice.fr/norm/fr/arrete-du-23-decembre-2014-relatif-a-la-fixation-du-taux-de-l-interet-legal) |

The 2025-H2 « all other cases » rate of 2,76 % is now read on the arrêté du 19 juin 2025 in full (article 1 quoted, JORF n°0145 du 24 juin 2025): the caveat this section carried (a value read from a search snippet) is cleared.

### 4.2 ECB main refinancing operations rate (for [C. com. L441-10](https://librejustice.fr/norm/fr/code-de-commerce/l441-10) II)

L441-10 II (version 2026-09-01 → 2026-12-31, re-read on LibreJustice 2026-11-30; the design read II word for word the same in the versions before and after): unless agreed otherwise, the late-payment rate « est égal au taux d'intérêt appliqué par la Banque centrale européenne à son opération de refinancement la plus récente majoré de 10 points de pourcentage. Dans ce cas, le taux applicable pendant le premier semestre de l'année concernée est le taux en vigueur au 1er janvier de l'année en question. Pour le second semestre de l'année concernée, il est le taux en vigueur au 1er juillet de l'année en question. » The values come from the Official Journal C notices « Interest rate applied by the European Central Bank to its main refinancing operations » (English HTML on EUR-Lex), each quoted with its footnote (1) « Rate applied to the most recent operation carried out before the indicated day ». A notice gives the rate « on 1 <month> », never the day the ECB changed it: each value is stored as an observation of that one day, and nothing is derived between two notices. The engine reads only the 1 January and 1 July observations.

| Semester | Rate in force on 1 January / 1 July | Official Journal C notice |
|---|---|---|
| 2026-H2 | 2,40 % | [OJ C, C/2026/3581 of 2026-07-02](https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C/2026/03581) |
| 2026-H1 | 2,15 % | [OJ C, C/2026/46 of 2026-01-06](https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C/2026/00046) |
| 2025-H2 | 2,15 % | [OJ C, C/2025/3610 of 2025-07-02](https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C/2025/03610) |
| 2025-H1 | 3,15 % | [OJ C, C/2025/11 of 2025-01-06](https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C/2025/00011) |
| 2024-H2 | 4,25 % | [OJ C, C/2024/4113 of 2024-07-02](https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C/2024/04113) |
| 2024-H1 | 4,50 % | [OJ C, C/2024/571 of 2024-01-04](https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C/2024/00571) |
| 2023-H2 | 4,00 % | [OJ C 236/1 of 2023-07-04 (2023/C 236/01)](https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C2023/236/01) |
| 2023-H1 | 2,50 % | [OJ C 2/18 of 2023-01-04 (2023/C 2/03)](https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C2023/002/03) |
| 2022-H2 | 0,00 % | [OJ C 255/5 of 2022-07-04 (2022/C 255/05)](https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C2022/255/05) |
| 2022-H1 | 0,00 % | [OJ C 3/1 of 2022-01-04 (2022/C 3/01)](https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C2022/003/01) |
| 2021-H2 | 0,00 % | [OJ C 258/4 of 2021-07-02 (2021/C 258/04)](https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C2021/258/04) |
| 2021-H1 | 0,00 % | [OJ C 2/1 of 2021-01-05 (2021/C 2/01)](https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C2021/002/01) |
| 2020-H2 | 0,00 % | [OJ C 218/9 of 2020-07-02 (2020/C 218/04)](https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C2020/218/04) |
| 2020-H1 | 0,00 % | [OJ C 2/1 of 2020-01-06 (2020/C 2/01)](https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C2020/002/01) |
| 2019-H2 | 0,00 % | [OJ C 221/1 of 2019-07-02 (2019/C 221/01)](https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C2019/221/01) |
| 2019-H1 | 0,00 % | [OJ C 2/1 of 2019-01-04 (2019/C 2/01)](https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C2019/002/01) |

Before 2019-H1: not loaded (`Missing`). No corrigendum concerns a 1 January or 1 July notice.

Other monthly notices loaded (not read for L441-10):
- 1 August 2022: 0,50 % ([OJ C 295/4 of 2022-08-02 (2022/C 295/04)](https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C2022/295/04), corrected by [OJ C 325/6 of 2022-08-29 (2022/C 325/05)](https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C2022/325/05))
- 1 October 2022: 1,25 % ([OJ C 381/4 of 2022-10-04 (2022/C 381/04)](https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C2022/381/04), corrected by [OJ C 385/69 of 2022-10-06 (2022/C 385/14)](https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C2022/385/14))
- 1 November 2022: 1,25 % ([OJ C 421/52 of 2022-11-04 (2022/C 421/04)](https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C2022/421/04), corrected by [OJ C 426/50 of 2022-11-09 (2022/C 426/12)](https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C2022/426/12))
- 1 December 2022: 2,00 % ([OJ C 459/3 of 2022-12-02 (2022/C 459/03)](https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C2022/459/03))
- 1 March 2023: 3,00 % ([OJ C 78/5 of 2023-03-02 (2023/C 78/05)](https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C2023/078/05), corrected by [OJ C 80/88 of 2023-03-03 (2023/C 80/14)](https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C2023/080/14))
- 1 April 2023: 3,50 % ([OJ C 122/1 of 2023-04-04 (2023/C 122/01)](https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C2023/122/01))
- 1 June 2023: 3,75 % ([OJ C 198/7 of 2023-06-06 (2023/C 198/06)](https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C2023/198/06))
- 1 September 2023: 4,25 % ([OJ C 313/3 of 2023-09-04 (2023/C 313/03)](https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C2023/313/03))
- 1 October 2023: 4,50 % ([OJ C, C/2023/75 of 2023-10-03](https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C/2023/00075))
- 1 October 2024: 3,65 % ([OJ C, C/2024/5884 of 2024-10-02](https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C/2024/05884))
- 1 November 2024: 3,40 % ([OJ C, C/2024/6690 of 2024-11-05](https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C/2024/06690))
- 1 March 2025: 2,90 % ([OJ C, C/2025/1156 of 2025-03-04](https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C/2025/01156))
- 1 April 2025: 2,65 % ([OJ C, C/2025/1935 of 2025-04-02](https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C/2025/01935))
- 1 October 2026: 2,65 % ([OJ C, C/2026/5148 of 2026-10-02](https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C/2026/05148))


Four monthly notices were corrected by a corrigendum (1 August, 1 October and 1 November 2022; 1 March 2023): both texts are quoted and the corrected value is loaded.

### 4.3 Missing semesters

From 1 June and from 1 December, while the next semester's value of an index is not loaded, the nightly checks raise `rate_next_semester_missing` (« Contrôles », and a banner on « Taux »); from the semester's first day it is P0. The arrêté of the next semester and the 1 January / 1 July OJ notice are loaded by a reviewed change (YAML entry, then `make rates INTO=<new migration>`), never typed in the UI.

## 5. Rule-pack schema (sketch)

```yaml
# rule_packs/b2b_invoice/2026-09-01.yaml   (illustrative, TO VALIDATE)
id: b2b_invoice
version: 2026-09-01            # = effective_from
effective_from: 2026-09-01
effective_to: null
legal_regime: commercial_b2b
references:
  - {code: "Code de commerce", article: "L441-10", version_from: "2026-09-01",
     url: "https://librejustice.fr/norm/fr/code-de-commerce/l441-10"}
  - {code: "Code de commerce", article: "D441-5",
     url: "https://librejustice.fr/norm/fr/code-de-commerce/d441-5"}
components:
  - id: principal
    kind: principal
  - id: late_penalty
    kind: interest
    base: [principal]                        # interest never on interest unless capitalisation
    rate:
      source: contract_or_default
      contract_floor: {multiplier: 3, of: legal_rate_other}      # L441-10 II
      default: {index: ecb_mro, fixing: semester_start, margin_bp: 1000}
    start: {event: due_date, offset_days: 0}  # accrues from due date; payable from D+1
    day_count: ACT/365
    stops_on: [collective_proceeding_opened]  # L622-28 (debtor loans <1y)
    ref: L441-10
  - id: b2b_flat_indemnity
    kind: statutory_indemnity
    amount_cents: 4000
    per: invoice                              # OQ-6
    blocked_by_holds: [collective_proceeding]
    ref: D441-5
  - id: recovery_fee
    kind: recovery_fee
    debtor_chargeable: requires_enforceable_title   # L111-8 al. 2
capitalisation: {allowed: contract_or_judgment, min_period: P1Y}  # 1343-2
allocation_order: [late_penalty, b2b_flat_indemnity, principal]   # 1343-1; OQ-7
limitation:
  - {type: prescription, period: P5Y, from: due_date, ref: "L110-4"}
rounding: {mode: HALF_UP, at: segment_posting}
```

Validation rules on load (schema + semantic):
- every component has a legal or contract reference;
- `capitalisation.allowed` must be `false` for regimes `consumer_credit_*` and `consumer_mortgage` (INT-06);
- consumer-credit packs may only declare whitelisted component kinds (INT-05);
- no `recovery_fee` with `debtor_chargeable: true` (CPCE-09);
- effective date ranges of versions of one pack never overlap.

## 6. Worked examples (all results TO VALIDATE)

Computed with Python `Decimal`, round half-up to the cent at each posting. Script kept with the engine golden tests in M3.

### As built (M3a-4): the four examples under both conventions

The engine replays each example as a golden case (`worker/tests/golden/<claim_type>/example-N.d1.yaml` under D1 and D2,
`example-N.as-written.yaml` under the conventions as §2 first wrote them), on the M3a-2 test-fixture packs and the real rate
tables, to the cent. The texts below are the examples as first written; the inputs they leave unsaid (our servicing start,
the notice before an acceleration, the creditor terms) are stated in each case file.

| Example | Under D1 and D2 (built) | As written | Design §12 says | Status |
|---|---|---|---|---|
| 1 Consumer loan | **4 658,15 €** | **4 658,85 €** | 4 657,49 € / 4 658,19 € | **finding F1**: not reproducible from the rules as written |
| 2 Professional loan | **22 143,22 €** | **22 147,37 €** | 22 143,23 € / 22 147,37 € | **finding F2** under D1 (one cent); as written reproduced |
| 3 B2B invoice | **7 455,54 €** | **7 458,20 €** | 7 455,54 € / 7 458,20 € | reproduced |
| 4 B2C invoice | **486,80 €** | **486,84 €** | 486,80 € / 486,84 € | reproduced |

- **F1 — example 1 misses instalment #33.** The schedule rebuilt from the contract (10 000,00 € at 6 % over 48 months from
  2023-04-05) equals the extract below to the cent, and its #33 falls due on **2025-12-05, before the 2025-12-10
  acceleration**. Under the rules as written (schedule interest until the acceleration; D312-16 on the capital after the
  last instalment due at the acceleration, step 4) #33's interest, 18,01 €, is échu (78,50 € in all, not 60,49 €) and the
  D312-16 base is 3 385,76 € (270,86 €, not 288,21 €). D1: 4 246,66 + 78,50 + 62,13 + 270,86 = 4 658,15 €. Founder question
  (plan `docs/design/m3a-4-plan.md` §9 q.1): correct the example (include #33), or move its acceleration before 2025-12-05.
- **F2 — example 2 under D1, one cent.** Design §8.2 makes a line per stream on the stream's whole base, and the professional
  loan's late stream has one base (capital and capitalised interest): after the capitalisation, 21 037,28 × 7,20 % × 30/365
  = 124,49 €. Design §12 rounds the capital and the capitalised interest apart (115,76 + 8,74 = 124,50 €). Built as §8.2
  (plan §9 q.2). As written, both give 128,64 €.
- **Example 3's clause.** « 3 × the legal interest rate » is not a fixed CGV rate, so the creditor terms say « inconnue »:
  the lower of 3 × the legal rate and ECB + 10 points, per semester — 7,86 % then 8,25 %, the example's rates (plan §9 q.4).
- **Year (D2).** None of the four crosses a leap year, so both year conventions give the same figures; the cases
  `leap-2024.d1` and `leap-2024.act365f` show the difference (60 days of 2024 at 5,07 % on 1 000,00 €: 8,31 € over 366
  days, 8,33 € over 365).

### Example 1 — Consumer instalment loan (pre-CCD2 regime)

**Inputs**
- Contract signed 2023-03-01 → regime `consumer_credit_pre_ccd2` (before 2026-11-20).
- Principal 10 000.00 €, fixed nominal rate 6.00 %/yr, 48 monthly instalments, first due 2023-04-05. No insurance.
- Instalment = 10 000 × 0.005 / (1 − 1.005⁻⁴⁸) = **234.85 €** (monthly interest = CRD × 0.5 %, rounded to the cent).
- Instalments #1–#29 paid (last paid: #29 due 2025-08-05). Unpaid: #30 (2025-09-05), #31 (2025-10-05), #32 (2025-11-05).
- Acceleration (*déchéance du terme*) effective **2025-12-10**, after a formal notice.
- Statement date **2026-03-10**. No payment since.

**Schedule extract (cents)**

| # | Due | Instalment | Interest | Capital | CRD after |
|---|---|---|---|---|---|
| 29 | 2025-08-05 | 23 485 | 2 230 | 21 255 | 424 666 |
| 30 | 2025-09-05 | 23 485 | 2 123 | 21 362 | 403 304 |
| 31 | 2025-10-05 | 23 485 | 2 017 | 21 468 | 381 836 |
| 32 | 2025-11-05 | 23 485 | 1 909 | 21 576 | 360 260 |

**Computation**
1. Capital due on acceleration = CRD after the last paid instalment (#29) = **4 246.66 €** (= capital inside unpaid #30–#32 644.06 + CRD after #32 3 602.60).
2. Accrued unpaid contractual interest (#30–#32) = 21.23 + 20.17 + 19.09 = **60.49 €** ([L312-39](https://librejustice.fr/norm/fr/code-de-la-consommation/l312-39): "majoré des intérêts échus mais non payés").
3. Late interest at the loan rate, on capital only (no interest on interest, INT-06), from 2025-12-10 to 2026-03-10 = 90 days, ACT/365: 4 246.66 × 6 % × 90/365 = **62.83 €**.
4. Indemnity 8 % of "capital restant dû à la date de la défaillance" ([D312-16](https://librejustice.fr/norm/fr/code-de-la-consommation/d312-16)), read as CRD after the last *due* instalment: 3 602.60 × 8 % = **288.21 €** (alternative reading on 4 246.66 → 339.73 €; OQ-5).
5. Interest on unpaid instalments between their due dates and acceleration: **not included** (OQ-4).

**Statement at 2026-03-10: 4 246.66 + 60.49 + 62.83 + 288.21 = 4 658.19 € — TO VALIDATE** (*as built, M3a-4: instalment #33,
due 2025-12-05, is before the acceleration; the rules as written give 4 658,85 € as written and 4 658,15 € under D1 — finding
F1 above*)

### Example 2 — Professional / SME loan

**Inputs**
- Borrower: SARL (legal entity). Lender: bank. Contract signed 2022-06-01.
- 50 000.00 €, fixed 4.20 %/yr, 60 monthly instalments, first due 2022-07-10. Instalment **925.35 €**.
- Contract clauses (assumed for the example): late interest = loan rate **+3 pts = 7.20 %** on sums due after acceleration; contractual indemnity **5 %** of sums due at acceleration (penalty clause, reducible by the judge under Code civil 1231-5); **annual capitalisation** clause (1343-2).
- Paid through #38 (2025-08-10). #39 (2025-09-10) unpaid. Acceleration **2025-09-30**. Statement date **2026-10-31**. No payment, no insolvency.

**Schedule extract (cents)**

| # | Due | Instalment | Interest | Capital | CRD after |
|---|---|---|---|---|---|
| 38 | 2025-08-10 | 92 535 | 7 145 | 85 390 | 1 956 047 |
| 39 | 2025-09-10 | 92 535 | 6 846 | 85 689 | 1 870 358 |

**Computation**
1. Capital due on acceleration = CRD after #38 = **19 560.47 €**. Accrued unpaid contractual interest (#39) = **68.46 €**.
2. Contractual indemnity 5 % × (19 560.47 + 68.46) = **981.45 €** (base per assumed clause).
3. Late interest year 1, 2025-09-30 → 2026-09-30 = 365 days, ACT/365: 19 560.47 × 7.20 % × 365/365 = **1 408.35 €**.
4. Capitalisation on 2026-09-30 (interest due for a full year, clause in contract): 1 408.35 + 68.46 (due since 2025-09-10, > 1 year) = 1 476.81 € become capital-like and bear interest.
5. 2026-09-30 → 2026-10-31 = 31 days: on capital 19 560.47 × 7.20 % × 31/365 = **119.61 €**; on capitalised interest 1 476.81 × 7.20 % × 31/365 = **9.03 €**.
6. Late interest on #39 between 2025-09-10 and 2025-09-30: not included (contract-dependent).

**Statement at 2026-10-31: 19 560.47 + 68.46 + 981.45 + 1 408.35 + 119.61 + 9.03 = 22 147.37 € — TO VALIDATE** (*as built,
M3a-4: reproduced as written; 22 143,22 € under D1 — finding F2 above*)

### Example 3 — B2B invoice

**Inputs**
- Supplier SAS invoices client SARL **12 000.00 € TTC**, issued 2026-03-02, payment date on invoice **2026-04-01** (30 days).
- Supplier's terms: penalties at **3 × the legal interest rate** (the statutory floor), applied per semester (⚖️ whether the multiplier follows each semester's rate). Legal rate "other cases": 2026 H1 **2.62 %** → 7.86 %; 2026 H2 **2.75 %** → 8.25 % (verified, §4.1).
- Debtor pays **5 000.00 €** on 2026-06-15. Statement date **2026-10-31**.

**Computation**
1. Penalties 2026-04-01 → 2026-06-15 = 75 days: 12 000.00 × 7.86 % × 75/365 = **193.81 €**.
2. €40 flat indemnity due (debtor late, [L441-10](https://librejustice.fr/norm/fr/code-de-commerce/l441-10) II, [D441-5](https://librejustice.fr/norm/fr/code-de-commerce/d441-5)): **40.00 €**.
3. Allocation of 5 000.00 (interest first, [1343-1](https://librejustice.fr/norm/fr/code-civil/1343-1); then indemnity, then principal — OQ-7): 193.81 → penalties, 40.00 → indemnity, **4 766.19 → principal**. Principal left **7 233.81 €**.
4. 2026-06-15 → 2026-07-01 = 16 days at 7.86 %: 7 233.81 × 7.86 % × 16/365 = **24.92 €**.
5. 2026-07-01 → 2026-10-31 = 122 days at 8.25 %: 7 233.81 × 8.25 % × 122/365 = **199.47 €**.

**Statement at 2026-10-31: 7 233.81 + 24.92 + 199.47 = 7 458.20 € — TO VALIDATE** (no collection fees: L111-8). (*As built,
M3a-4: reproduced; 7 455,54 € under D1.* *M3b-1: on the committed pack `b2b_invoice.commercial_b2b` 2019-04-26 r1, the
supplier's clause is recorded as a CGV clause « multiple du taux légal » of 3 (founder question 1): 7 455,54 € under D1
and 7 458,20 € as written, through the pure path (golden cases `example-3.d1`, `example-3.as-written`) and through the
database (the file boarded, its CGV and claim policy recorded, the 5 000,00 € paid by RF, matched and allocated by M2b:
`test_engine_summary_integration.py`). With the clause « inconnue » the 2026 figures are the same
(`example-3.unknown-clause`).*)

### Example 4 — B2C invoice (energy subscription)

**Inputs**
- Supplier (professional) → consumer. Invoice **480.00 € TTC**, due 2026-02-10. No contractual penalty clause.
- Formal notice (*mise en demeure*) received **2026-03-20** (OQ-3: who sends it and how).
- Legal rate "other cases" (creditor is a professional): 2.62 % (2026 H1), 2.75 % (2026 H2). Statement date **2026-09-30**. No payment.

**Computation**
1. Legal interest from the formal notice ([1231-6](https://librejustice.fr/norm/fr/code-civil/1231-6)), 2026-03-20 → 2026-07-01 = 103 days: 480.00 × 2.62 % × 103/365 = **3.55 €**.
2. 2026-07-01 → 2026-09-30 = 91 days: 480.00 × 2.75 % × 91/365 = **3.29 €**.
3. No €40 (B2B only), no collection fees (L111-8), no capitalisation (< 1 year).
4. Limitation: 2 years ([L218-2](https://librejustice.fr/norm/fr/code-de-la-consommation/l218-2)), from when the creditor knew or should have known (Code civil 2224 start rule, ⚖️) → indicative deadline **2028-02-10**; interrupting events (acknowledgement, payment) to be tracked.

**Statement at 2026-09-30: 480.00 + 3.55 + 3.29 = 486.84 € — TO VALIDATE** (*as built, M3a-4: reproduced; 486,80 € under D1*)

## 6b. Allocation of payments (imputation) — M2b-4, M2b-6

Implemented by the pure waterfall `worker/src/collectoo_worker/payments/allocation.py` (engine version `alloc-1`), posted by the job `payments.allocate` (ADR-0013, M2b-4 addendum; design `docs/design/m2b-payments.md` §8.5). Texts (read on LibreJustice, quoted in the design §3): C. civ. [1342-10](https://librejustice.fr/norm/fr/code-civil/1342-10), [1343-1](https://librejustice.fr/norm/fr/code-civil/1343-1), [1305-3](https://librejustice.fr/norm/fr/code-civil/1305-3), [1347](https://librejustice.fr/norm/fr/code-civil/1347), [1347-1](https://librejustice.fr/norm/fr/code-civil/1347-1), [1347-4](https://librejustice.fr/norm/fr/code-civil/1347-4) (« S'il y a plusieurs dettes compensables, les règles d'imputation des paiements sont transposables. »).

**Order (not configurable: founder #5, OQ-19).**
1. **Debts** = claim items of the file. First the items the debtor **designated** when paying (invoice numbers in the remittance text, or a document ops filed) — an item not yet due included (1305-3: the term benefits the debtor). Among them the legal order of points 2–4 decides (due before not due, oldest first, equal ones pro rata): a designation names debts, not an order or amounts per debt, so the order it was stored in plays no part. The rest follows the legal order.
2. Then **due items** (due date ≤ the allocation date), **oldest due date first**, then oldest issue date (« la plus ancienne », OQ-21; « plus d'intérêt d'acquitter » is not encoded). An item without a due date counts as due, after the dated ones (a defaulted loan's single item). An unknown issue date sorts last.
3. Equal keys form one **tie group, shared pro rata** to its items' open amounts (« toutes choses égales, elle se fait proportionnellement »).
4. Then **items not yet due**, by due date.
5. **Inside each item**: interest family first (1343-1); then the accessories (indemnity, charge, cost) where the policy ranks them — `before_principal` by default (§6 example 3; OQ-7 for the B2B €40, which does not exist before M3); principal; then the seller's **unclassified** amounts (EU 3.11, balancing line) — **never by allocation for consumer loans** (regimes `consumer_credit_*`, `consumer_mortgage`) until ops classify them (founder #6, OQ-18).

**Pro rata to the cent (largest remainder).** For a group of demand D and an amount R < D: share_i = ⌊R × d_i / D⌋ in exact integers, then one minor unit to each item by decreasing remainder (R × d_i mod D), ties by item id, until Σ shares = R. Each share is spent in its item's family order. Example: 300,01 € on two invoices of 500,00 € due the same day → 150,01 € and 150,00 €.

**Available amount.** On a receivable at the allocation date D: the lowest running balance from D on (an allocation dated D never makes a later date negative). Items or components at or below zero (credit notes, overpaid invoices, a negative balancing line) are not paid. **An item as a whole** is paid at most its net: the lowest running balance from D on of the sum of all its components, held and negative ones included (an EU loan's components add up to the legal balance 3.12 through a signed balancing line; a negative principal nets a positive balancing line). The excess is trimmed from the item's lowest-ranked components first (interest last, 1343-1) and stays unallocated: an overpayment (below; C. civ. [1302-1](https://librejustice.fr/norm/fr/code-civil/1302-1)). Example: principal 5 000,00 €, interest 120,00 €, balancing line −220,00 € (3.12 = 4 900,00 €); 5 120,00 € paid → interest 120,00, principal 4 780,00, overpayment 220,00. Netting inside one item is not compensation (it is one debt); between items it is (credit notes, below). **Allocation date** = the booking date, or the servicing start if later (a payment before the cut-off waits for ops: founder #10).

**What is not allocated stays unallocated.** If every payable slot is exhausted, the rest is an **overpayment**: it stays in pooled 4710 tagged by the payment, is never passed to the client (founder #8), and is refunded to the payer (M2b-6) or, on the debtor's written request, allocated on another file of his (same client).

**Credit notes (1347).** A credit (credit note, overpaid invoice) is compensated only when invoked: proposed per file — the oldest credit against the first group of **due** invoices in the order above (1347-1: « exigibles »; 1347-4: the imputation rules transpose), pro rata on ties — dated when both were due, not before servicing start, principal only — and applied by one ops tap. Payments of a file with a pending proposal wait until it is applied (or ops allocate without it).

**Worked example (design §8.2, test `worker/tests/test_allocation_integration.py`).** M-0042 (B2B): F-101 1 500,00 € due 10/06, F-102 800,00 € due 15/07, F-103 400,00 € due 20/08, F-104 300,00 € due 15/12, AV-105 −200,00 €. AV-105 applied on F-101 at the cut-off (F-101 → 1 300,00 €). P1 2 000,00 € citing F-103 → F-103 400,00, F-101 1 300,00, F-102 300,00; F-104 is not due and not reached. L-9 (consumer credit): interest 120,00, principal 5 000,00, other balances 30,00; P2 5 200,00 € → interest 120,00, principal 5 000,00; the 30,00 are held; 80,00 € overpayment.

**Returns, refunds and payments made to the client directly (M2b-6, design §2 #3, §8.1; founder #8, #13).**
- **A bank return or chargeback undoes the allocation on the return date** (never back-dated: the ledger follows the bank, and a later remittance (M2c) may already have used the money): each live allocation of the payment is reversed at the return date (an allocation dated after it, at its own date), the receivables come back from that date, then the money leaves (`cash_out`) at the return date. Whether interest runs as if the payment had never been made is M3 and OQ-25. Example (design §8.2 variant B): P1 2 000,00 € allocated on 12/10 (F-103 400,00, F-101 1 300,00, F-102 300,00), returned by the bank on 03/11 → three receivables back up by the same amounts **on 03/11**; between 12/10 and 03/11 the ledger shows them paid.
- **A partial return** reverses every allocation of the payment the same way and leaves the rest of it waiting for ops: « Imputer » allocates the rest **from the return date** (the money was allocated until then: an allocation dated earlier would overdraw the payment, `LG007`), in the order above, or ops refund it. Example: 500,00 € allocated on 05/10 (F-1 300,00, F-2 200,00), 200,00 € returned on 03/11 → both reversed on 03/11; « Imputer » → F-1 300,00 on 03/11.
- **A refund** never takes more than what is left of the payment unallocated (`LG007`) and is booked at the date of its debit on the statement; it touches no receivable. A refund that comes back unpaid puts the money back on the payment (its earlier reason: an overpayment again).
- **A payment the debtor made to the client directly** (the client's statement, evidence filed on the file) lowers the receivables at the date the statement gives, by the same waterfall: the invoices it names first (designation), then due invoices oldest first, then not yet due; interest first inside each. It is refused when it exceeds what the file owes at that date (nothing is an overpayment of ours: the client refunds its debtor). No client money moves (an `adjustment`: −1100 / +3100), so no receipt and no notification. Example: F-1 300,00 € due 01/07, F-2 200,00 € due 01/08; 250,00 € paid to the client on 20/10 for F-2 → F-2 200,00, F-1 50,00.

**Re-run by date (M3, founder #16).** The waterfall is a pure function of (amount, slots at D, policy, designation, D); each allocation entry keeps its inputs hash and its plan (policy, designation). M3-13 re-allocates earlier payments by reversing their entries at their dates and posting the waterfall's result on the balances including accrued interest; with nothing changed, a re-run gives the same lines (property and integration tests).

## 7. Commission (M2c-3, M2-13)

The servicer's remuneration, charged to the **client** (never to a debtor: L111-8, CPCE-09), computed by the pure engine `worker/src/collectoo_worker/remittance/commission.py` (engine version `commission-1`) from the mandate's schedule (`mandate_terms.commission_schedule`, schema `commission-1`, clause reference R124-3 3°; ADR-0014 M2c-2, M2c-3; design `docs/design/m2c-remittances.md` §8). No legal rate, cap or minimum exists: the agreement decides (design §3.2 #10). **Every example below is a golden case in `worker/tests/golden/commission/` and is TO VALIDATE until the founder's anonymised clauses replace the synthetic ones (risk R13).**

**What earns commission (founder #4).** What is allocated to the client's claims: the allocation's 1100 credits per component family, limited to the families the schedule names (`basis.families`). Money passed on without allocation (a forward: file recalled, payment before the servicing start, the client's ratification) only when the schedule lists that reason; payments made to the client directly never. A reversal's basis is minus its original's (`on_reversal: credit`, founder #6: a credit note on the invoice that charged the collection). What it gives back is what the collection adds to the file, by the cumulative function below: across tiers and the minimum it is not necessarily what the original line was charged (design §2.2 #8) — it is exactly that when nothing else changed on the file since. Unless the mandate's clause keeps the fee (`keep`, OQ-39): see below. Advances, returned and unplanned payouts never earn anything. An item with no terms in force on its date earns nothing and is remitted gross (an alert in M2c-4).

**Which rule.** Per component family of the line, the first rule that matches the file's claim type, the family and the portfolio; the last rule matches everything. A forward has no family: rules that filter on families skip it. Each rule has a **tier key**, stable across versions, so tiers continue when the terms change.

**Which version.** The one in force on the line's **encaissement date** (E, §9.2 of the design: the earlier of the payment's booking and value dates). New versions start tomorrow at the earliest: never retroactive (founder #5).

**The cumulative function.** Per version v of the terms and per (file, tier key), with `c` a commissionable basis in integer cents:

| Rate kind | g(c) |
|---|---|
| `flat` | r × c |
| `marginal` (tiers on what the file brought in) | Σ rᵢ × (part of c between lᵢ and uᵢ) |
| `bracket` (one rate set at boarding by the boarded amount or the claim's age; a bound is included, « jusqu'à ») | r(attribute) × c |

Inside one version, F(c) = 0 if c = 0, else min(max(m, R(g(c))), ⌊c / (1 + τ)⌋), with m the minimum per file, τ the VAT rate and R the rounding **half-up to the cent, once per value of F** (the sum over the bands is exact before it).

**A function of the live lines (review fixes, 2026-11-10).** The commission of a (file, tier key) depends only on its lines still live, never on how they fell into runs. Each is priced by the version in force on its encaissement date (new rates only for the future, founder #5), and each version's tiers continue where the earlier versions' net basis ends (the tier key is stable across versions): the versions' segments follow in version order, whatever order the lines came in. With b_v the net basis brought in under v, C_<v and C_≤v the net basis of the versions before v and up to v, C the file's net basis, and g_v the exact (unrounded) rate function of version v:

K° = Σ_v [g_v(C_≤v) − g_v(C_<v)] — the rates alone, never rounded; K°_≤v the same sum over the versions up to v
top = max(0, the largest m_v − K°_≤v over the versions v with b_v > 0)
K = min( R(K° + top) , ⌊C / (1 + τ)⌋ )

The minimum and the rounding are taken **once, on the file** (second review): no longer per version, where a minimum a new version introduced counted as already used by the collections made before it (1 400,00 € collected across the change earned 40,00 €, and undoing the 400,00 € collected before it then invoiced 260,00 €). **Each version's minimum is a floor on what the collections up to that version earn, and later collections earn their own rates on top** (TO VALIDATE, `minimum-new-version`): a minimum introduced on 16/11 applies to a file collected on both sides of the change exactly as to a file collected after it only (300,00 €), and a minimum dropped on 16/11 stays earned by the collections before the change while those after it add their 10 % (400,00 €; undoing the first gives back its 300,00 €). The review proposed the minimum of the version of the file's latest live collection instead; we did not take it, because a later version without a minimum would then let a payment lower the commission (a credit note because money came in) and its reversal raise it. Inside one version K = F(total collected).

**Posting order (third and final reviews).** A run takes its lines in the order they were posted — posting time, then entry — which is the order runs are cut in (the pending queue takes the items as they are posted). Not the effective date: a payment the bank booked on 10/12 but matched by ops on 15/12 is posted after a bounce posted on 12/12, and sorting a run by effective date put it before the bounce in one run only (`keep`: 310,00 € or 300,00 €; 1 000,00 € or 750,00 €). The encaissement date only chooses the version (a bounce carries its collection's date: taking lines in that order put a bounce before a collection that came after it). Under `credit` the order changes nothing in K; under `keep` the fee kept is what the reversal would give back when it happens, so the order matters but never the split: one run over the events gives what any split of them into consecutive runs gives (property). Example (`keep`, 1 % with a 300,00 € minimum): 1 000,00 € on 02/11 (run 1), 1 000,00 € on 20/11, the first bounces on 12/12 — 300,00 € whether the last two fall in one run or two (one run gave 310,00 € before); on a grid of 10 % to 5 000,00 € then 5 % with 5 000,00 € each, 750,00 € either way (one run gave 1 000,00 €). An entry posted after lines already remitted is taken after them, in its own run, whatever its effective date.

**A collection undone in its own run (third review).** Under `credit` it and its reversal are taken out before pricing — they leave K unchanged — and both are reported charged 0 with no parts: no invoice charges a collection its own run undoes, and no rate band moves twice (the review found « 10 % sur −32,40 € » for 0,99 € when collections at the minimum dropped out of the bands while their reversals did not, and an invoice of 16,00 € in a run whose net effect was −84,00 €). The reversal must mirror its collection — same file, same terms version, minus its commissionable basis — and an entry is undone once, or the run's commission stays pending (`CommissionInputError`). Under `keep` both are priced (the clause keeps the collection's fee: its own band on the invoice, the kept reversal on the regularisation, with no bands); a kept reversal between the two lines of a `credit` pair (a mandate whose clause changed between versions) keeps its fee with that collection still live, as in any split.

Each run charges what K says, within the rounding reserve below. Hence:
- **However the lines fall into runs**, and in whatever order the runs come, the file ends charged K of its live lines (Hypothesis, `worker/tests/test_commission.py`); inside one version K = F(total collected): a file's commission telescopes.
- **Undoing a collection** removes its basis from its own version (its encaissement date is its original's) and gives back K(with it) − K(without it): exactly its own charge when nothing else changed on the file since; a file undone in full is back to 0. Because later versions' tiers continue from the earlier ones, undoing a collection made before a change can move the later collections down into the new grid's lower tiers (`cross-version-cap`), and a collection dated before a change and booked after it moves them up: a collection can then lower the commission, a reversal raise it. That follows from « tiers on what the file brought in, net of reversals » with new rates only for the future, and happens only across a change of a marginal grid (TO VALIDATE): with flat or bracket rates, minimums included, a reversal never raises the commission and a collection never lowers it (property, with and without VAT). A collection charged in one run and undone in the next gives back exactly its charge, VAT reserve included (property). **The one exception (third review, a bound, not exactness):** across a change of tiered grid, on a file at its rounding hold, an undo that needs a tier regularisation invoice of its own (undoing the collection re-tiers later ones upward, and its own fee and that re-tiering are never netted) adds one more open invoice for the reserve to cover; the undo then gives back up to 1 cent more or less than the collection was charged (at most ⌈1 / 1,2⌉ = 1 cent per undo). The hold stays within ⌈(n + 1) / 1,2⌉ cents and is released at the file's next collection. Example (τ 0,20; 10 % flat, minimum 50,00 € until 15/11; then 5 % to 100,00 € and 10 % beyond, minimum 50,00 €): 52,00 € on 20/11, 10,00 € dated 10/11, then 57,00 € dated 10/11 charged +1,90 € (its own 5,70 € invoiced, 3,80 € of re-tiering credited); undone, it gives back 1,91 € (5,70 € credited on its invoice, a regularisation invoice of 3,79 €), and the 2 cents held are released by the next collection (`test_an_undo_across_a_tiered_grid_change_at_the_hold`). The previous wording — « a collection that lowered the commission gives back at most 1 cent less » — was wrong: here the collection raised it. Netting the undo's regularisation against its own credit would remove the cent but contradict « never netted across documents »: the founder's call (TO VALIDATE).
- **The cap** keeps K within ⌊C / (1 + τ)⌋ for the file as a whole, versions included (an 80 % rate followed by a 100 % tier would otherwise charge more than the file brought in).
- **The rounding reserve: the TTC billed never exceeds what the file brought in, across runs.** Each invoice rounds its own VAT (R(HT × τ), 242 nonies A 11°), which can add up to ½ cent to a file's share, and up to 1 cent once the invoice is partly credited. So what the file is charged, V, is also held within ⌊(C − n) / (1 + τ)⌋, n the file's invoices **still open once the run's documents are issued**: the earlier ones its credit note does not take back in full, plus the run's invoice when the file has an amount on it (second review: counting the run's invoice when the file has none on it deepened the hold, so that a kept reversal issued a credit note of 0,01 € and a reversal gave back more than its collection was charged). Since n depends on V (what the run charges decides what it credits and invoices), the engine takes the largest V ≤ K whose own documents' n holds it, simulating the run's documents for the file on what its earlier invoices still charge (the same history the documents are drawn from). The file's open HT plus its share of those invoices' VAT (in proportion to what each still charges it) then never exceeds C. For a file alone on its mandate that is its invoices' TTC net of credit notes, to the cent (property over any partition into runs). The hold binds only near the cap — the minimum per file on a small file — is at most ⌈(n + 1) / 1,2⌉ cents, n the invoices open before the run, and is released only by a run in which the file has a collection, as soon as the basis leaves room. The hold is taken from the file's positive parts of the run, last to first, never below 0 — only what they cannot absorb from its reversals — so a run of collections never issues a credit note (second review: it was taken from one part, which could become −0,01 €).
- **A change of the VAT rate (third review, `vat-rate-change`, TO VALIDATE).** The cap's τ is the rate the run's invoices bear. A run with no reversal on the file never takes back what earlier invoices charged: they were within the basis at their own rate when issued, so the file is charged at least what it was, less only what the run's own collections take back by re-tiering (before, after a rise from 10 % to 20 %, a 0,01 € collection credited 1,51 € on an invoice issued at 10 %). A run that undoes a collection re-applies the cap and the reserve at the new rate to the whole file (in the golden case the undo gives back 13,34 € for a collection charged 11,83 €). Whether the rate rises or falls, the TTC billed stays within what the file brought in (property): since M2c-4 each earlier invoice keeps its own rate and the rounding reserve weighs what each still charges at that rate (after a fall, an invoice at 20 % still open on a small file at the cap leaves no room for more commission at 5,5 %: 20,01 € collected then 0,01 € at 5,5 % billed 22,41 € before, nothing more now).
- **Fees kept by the clause** (`keep`, OQ-39): the undone basis leaves the tier position (net of reversals, design §8.1), so what is collected afterwards is priced in the tier the undone money occupied, not pushed into a lower one; what the reversal would have given back stays charged (κ). The minimum per file is charged once: K = max(R(K° + top), R(K°) + κ) — the rates plus κ, or the minimum, whichever is more — capped on the gross basis (net plus kept). With VAT a kept reversal never issues a credit note (property). Example: 1 % with a minimum of 300,00 €, 1 000,00 € collected (300,00), undone (kept), 1 000,00 € collected again: 10,00 € more, 310,00 € in all.

**Documents (§8.4).** Invoice lines group (claim type, rule, families), with the base that moved in each rate band of the collections' own versions. **A change of terms that re-tiers later collections** (a collection dated before the change booked after them, or one undone) never shows as a negative band (« 5 % sur −5 000,00 € », which is not « la dénomination précise » of 242 nonies A 8°, read on LibreJustice in its version in force since 2025-01-01): the collection's line shows its own band (« 10 % sur 5 000,00 € », 500,00 €) and the re-tiering is a separate line « Régularisation de paliers (changement de conditions) » with its net HT and no bands (750,00 €; `version-change-retiering`, TO VALIDATE). When the re-tiering lowers the commission it is credited like any decrease, and an undone collection's own fee is credited on its invoice even when undoing it re-tiers later collections upward (a credit note for its own fee, an invoice for the regularisation: never netted). Invoice VAT = R(HT × rate) at the rate of the issue date (`public.vat_rate`, rule pack `worker/rule_packs/vat/fr.yaml`; OQ-70). Per (mandate, file, tier key) the parts that raise the commission go to the invoice and the parts that lower it to the credit note — never netted across documents (founder #6; CGI 289 I 5, a document that modifies the initial invoice « fait référence à la facture initiale de façon spécifique et non équivoque »; CGI 272 1, the VAT given back on « la rectification préalable de la facture initiale »). Only what was never invoiced is netted inside the run: what a kept reversal of a collection of the same run moves (`keep`; under `credit` such a pair is never priced, see above), and a credit beyond what earlier invoices charge the key. A commission line only ever shows collections' own bands; a negative band would be an engine error and is refused (the commission stays pending) rather than issued. A reversal's credit (its own fee and what it takes back by re-tiering) goes first to the invoice that charged the collection it undoes, up to what that invoice still charges the key — every reversal of the run on its own original's invoice before any credit is allocated LIFO, so that no other credit takes it — and the rest LIFO; the credit note's VAT on each corrected invoice is R(credited HT after × its rate) − R(credited HT before × its rate): never above the invoice's VAT, exactly it on a full credit. A credit note's line states its cause (M2c-4 review): « — encaissements annulés » when collections were undone, « Régularisation de paliers (changement de conditions) » when a re-tiering lowers the commission with nothing undone. Cancelling an approved run credits its invoices in full and re-charges, on one corrective invoice per mandate and VAT rate, exactly the HT its credit notes credited on earlier invoices (each at that invoice's own rate), with the VAT of that HT, R(HT × rate), as every invoice: the file's tier history is then exactly as before the run, so the next run credits each reversal once (M2c-4 review), and credits the corrective invoice in full with exactly its VAT (the cumulative difference from nothing credited to all of it). Nothing is issued when every amount of a mandate is 0. Numbering, posting and PDFs are M2c-4 and M2c-5.

**Cent-level effect of a cancellation (M2c-4 review, round 2).** What the cancelled run's credit notes gave back in VAT on each earlier invoice was a cumulative difference on that invoice, R((A + b) × τ) − R(A × τ), A what it had credited before; summed over the invoices it credited, that is not R(Σ b × τ). The corrective invoice charges R(Σ b × τ), as an invoice must (the sum made it contradict itself — 300,04 € HT with 60,00 € of VAT — and the re-run, crediting it in full with the engine's 60,01 €, was refused; at 150,03 € twice it kept 0,01 € of VAT pending for ever). So between the cancellation and the re-run the client's net VAT differs from the state before the cancelled run by at most one cent per earlier invoice the run credited on that mandate and rate — at most one cent when it credited one invoice, or two that had not been credited before (brute force at 20 %, 10 %, 5,5 %, 2,1 %) — and is exact again once the re-run credits the corrective invoice in full (integration `test_a_corrective_invoice_bears_the_vat_of_its_own_ht`: 2 × 150,02 €, 2 × 150,03 €, and one invoice already credited by a live run).

**The waiver: manual credit notes (M2c-5b; design §14.1, risk R2; ADR-0014 M2c-5b).** A manual credit note corrects an error on one invoice (wrong terms, a collection that should not have earned commission, another billing error) while no collection changes: the schedule's commission K of each file is unchanged. It takes back part of what the invoice charges each (file, tier key) — spread over the invoice's keys in proportion to what each still charges (integer shares, the cents left to the largest remainders, ties by file then tier key), or over one file's keys — and that part becomes a **waiver held on the same (invoice, file, tier key)**. So for every key at every moment: **Σ open charges of its invoices + Σ their waivers = V**, the commission charged (`KeyState.waived_minor` is the key's total; the engine refuses a history that breaks it, the nightly check I22 flags it).
- **The waiver is invisible to what the engine charges.** V, the cap, the rounding reserve (its n and the TTC it weighs) and the allocation of credits read each invoice's charge net of the engine's own credits only — its *capacity*, open + waived. A later collection therefore charges only what it adds to K: a waived amount is never charged again, and V after any sequence of runs is what it would have been without the manual credit note (property against a twin without them, any partition into runs, `keep` clauses and versions included).
- **A later credit meets the waiver first, per invoice.** When a run credits an invoice for a key (the invoice that charged the collection undone first, then LIFO, as always), the take is first **absorbed** by that invoice's waiver for the key — no credit note for that part: the client already has it back — and only the rest is credited. A credit therefore never exceeds what the invoice still charges (its remaining HT). The waiver is held per invoice, not per key: undoing a collection charged on another invoice never consumes it (a waiver held per key only would have billed the client again for the amount it was given back: `manual-credit-per-invoice`). Example (10 %, `manual-credit-waiver`): A 1 000,00 € on FC-1 (100,00 €), a manual credit note of 30,00 € (6,00 € VAT), B 500,00 € invoiced 50,00 € (nothing of the 30,00 € again), A undone: 30,00 € absorbed, 70,00 € credited with R(100 × 20 %) − R(30 × 20 %) = 14,00 € VAT — FC-1 credited in full with exactly its VAT.
- **Within an invoice, waiver first** (OQ-78, default): a collection undone on an invoice partly rectified gives back only what the rectification did not already give. When the manual credit note concerned another collection of the same file on the same invoice, the client is billed again for that waived amount; the opposite choice (credit first) would double-credit the common case of a disputed collection rectified then undone. Neither is exact without knowing what the waiver concerned; at most the waiver of that (invoice, file, tier key) moves between the two readings.
- **A full reversal** leaves every invoice credited in full (by its manual and run credit notes together), no waiver left, its VAT credited exactly (each credit note's VAT is a cumulative difference on the same invoice).
- **Cancellation of a run** (M2c-4 C7) with waivers present: the run's own invoices are credited in full on what they still charge; they hold no waiver, since a manual credit note is refused on an invoice whose own run can still be cancelled (`run_in_flight`, review M2c-5b ledger-vat#0: the cancellation would have credited the rectified amount a second time, and the re-run billed it again in full). What the run took from earlier invoices goes back on its **corrective invoice of each (mandate, VAT rate)** (review M2c-5b math#0): its charge what the run's credit notes credited at that rate, as before, and **its waiver what the run's credits absorbed at that rate** (one `restored` row per absorption, with its line; a key the run only absorbed there is charged 0 on it) — so the corrective invoice holds again all the run took at that rate, as the corrective invoice of the same history without manual credit notes charges it. Where the cancellation issued no corrective invoice at a rate (all the run took there was absorbed: nothing to charge again), the waiver goes back on the invoice it was absorbed from, and the file is exactly as before the run. Each key is then back to its state before the run, its waiver what its invoices hold now (manual credit notes issued since the run on earlier invoices included).
- **The run again after a cancellation.** Each reversal is credited first, on each invoice that holds again what the cancelled run took for it, **at most that much per (file, tier key)** (`commission.Retake`, a capped link of the reversal's chain, in the inputs hash; the cap is shared by all the line's credits on the key — its own band and a regularisation of the later tiers alike, `cancel-retiering-two-credits`), then on its original's own invoice, then LIFO; on each, the waiver absorbs first as always. **The links come in the order the cancelled run took what they hold** (`commission.retake_links`, review M2c-5b round 2): first what it took from the invoices of the chain it ran with — its original's own invoice; for a run cancelled again, the earlier cancellation's links first — in that chain's order, then the rest LIFO, newest invoice first; a link pooling several takes comes where its first came. The prepare job replays, in approval order, every cancelled run that credited or absorbed something for the reversal, each take with the invoice it was taken from (`jobs.remittances._line_invoices`); `Simulator.cancel_last` calls the same function. **The same lines at the same VAT rate give the documents of the run never approved** — pooled corrective invoices, rates mixed in the history and up to three cancellations in a row included (`manual-credit-cancelled-run`: 30,00 € absorbed and 70,00 € credited, both on the corrective FC-6, FC-1 untouched; `manual-credit-cancel-two-reversals`; `manual-credit-cancel-all-absorbed`; property `test_with_waivers_a_cancellation_then_the_run_again_is_the_run_never_approved`, mixed VAT rates, its waivers and each earlier invoice's (open, waived) compared; the reviewers' generator over 1 500 seeded histories in each of four settings — with and without manual credit notes, at its rates and at realistic ones —, none differing). Every link is then taken in full, so their order changes nothing; it decides where a smaller credit comes off (below). In round 1 the links came in the order of their invoices' numbers — the corrective invoice of the lower VAT rate, or an older invoice whose waiver was restored, ahead of the reversal's own invoice's share. Before the review the corrective invoice held only what was credited and the absorption went back on the original invoice: with two reversals of a key in the run, the absorbing one first, and a newer invoice still live on the key, the first reversal drained the pooled corrective invoice, the second's credit fell on the live invoice and the waiver stayed stranded (40,00 € HT under-billed for good in the reproduction).
- **After a change of the VAT rate, or with new lines** (review M2c-5b round 2). The cap ⌊C / (1 + τ)⌋ and the reserve then give a reversal another credit than the cancelled run's (only near the cap: the minimum per file on a small file, rates near 100 %), or new lines change it. The difference comes off where the cancelled run took last, as in the run never approved — **within the reserve when each key has at most two invoices and one reversal**: per (file, tier key) |ΔV| ≤ n + 1 cents, n the invoices still charging the key before the run again (the cancellation leaves its charge on the corrective invoice as well as on the invoices it credited in part; the reserve holds a cent per open invoice, plus the run's own), and |ΔW| ≤ |ΔV|, plus D when both invoices bear one VAT rate (their corrective invoice pools a charge and a waiver, and the waiver absorbs first what the never-approved run credits), D the credit the cancellations moved between the key's lines: **D = Σ over the run's lines of Σᵢ |tookᵢ − tookᵢ₊₁|**, took₁ … took_k what each cancelled approval of the run took back for the line on the key (credited or absorbed), in approval order, and took_k₊₁ what the run again takes back — |took₁ − took₂| after one cancellation (property `test_with_waivers_a_cancellation_then_another_vat_rate_stays_within_the_reserve_of_the_run_never_approved`; its pinned example, a 5 000,00 € minimum on a file that collected 92,00 € at 0 % VAT then 33,00 € at 20 %, the second undone, cancelled and run again at 0 %: V 91,98 € against 91,99 €, where the order by number gave 89,54 €). **Beyond that domain the run again is bounded, not exact**: a corrective invoice can pool takes on both sides of another rate's (the shortfall then falls at the pooled rate), LIFO meets a corrective invoice first when another line's credit grows (it is the newest invoice), and a pooled waiver absorbs first. Each moves at most the D cents of its step; the mixed-rate cap weighs each at most s, the spread of the key's VAT rates. After the invoices of the chain the cancelled run ran with, the links come LIFO, newest first, so a smaller credit run again comes off the oldest invoice the cancelled run took from, as in the run never approved (`test_a_smaller_credit_run_again_comes_off_the_oldest_invoice_the_cancelled_run_took_from`, review round 3: a reversal's credit on its own invoice at 2,1 %, then LIFO on an invoice at 5,5 % and an older one at 0 %, run again at 10 % instead of 20 %, 81,81 € less, off the 0 % invoice's corrective; with those links oldest first 23,67 € HT and 1,30 € of VAT stay billed at 5,5 % that the run never approved credits; in gen5 seed 9967, the rate down, that order costs 1,36 € of V and 18,76 € of waiver; no test pinned it before). **After repeated cancellations D sums every step**, not only the last (review round 3): an approval at another rate takes back what the cap and the reserve allow at that rate, a later approval that takes exactly as much (|tookᵢ − tookᵢ₊₁| = 0) keeps that drift, so the moved credit measured against the latest cancelled run alone does not bound V — the reviewers' gen5 seed 9572 (realistic rates, no manual credit note, approved at 20 %, cancelled, approved at 2,1 %, cancelled, run again at 2,1 % — seed 599 has the same history): ΔV +31 cents with nothing moved since the latest cancelled run, n = 4, 24,17 € moved over both steps. **Measured** on gen5, re-run on this code (two mandates, one or two tier keys, marginal grids with term changes, at least two reversals of one file whose collections sit on invoices at different VAT rates; 20 000 seeds in each of four settings — with and without manual credit notes, at realistic commission rates and at rates up to 100 %): the same lines at the same rate, cancelled once or twice, give the run never approved in all 17 619 histories (the credit-note VAT within 3 cents, the cent-level effect below); with the rate changed or new lines (40 491 histories: one cancellation and a rise or a fall of the rate, new lines, re-approval at another rate then back, cancelled twice, re-approved at another rate, run again at a rate other than the first (in 2 181 of the 8 781, the second's)), |ΔV| ≤ n + 1 + ⌈D·s⌉ and |ΔW| ≤ D + |ΔV| in all of them — with D against the latest cancelled run only, the V bound fails in 22 of the 8 781 histories cancelled twice, re-approved at another rate, run again at a rate other than the first (in 2 181 of the 8 781, the second's) (seed 9572 above; gen5 seed 599, rates up to 100 %, no manual credit note: +3,20 €, n = 3) and the W bound in 73. **The maxima are those of that generator on seeds 0–19 999, not bounds, and not small** (seeds 20 000–39 999 reach 4,19 € with manual credit notes and 1,04 € without on a VAT fall at realistic rates): at realistic rates |ΔV| reached 1,47 € with manual credit notes and 1,39 € without when the run is re-approved at another rate and then run again at the first; 26 cents without manual credit notes and 51 cents with them after one cancellation and a fall of the rate (2 and 11 cents after a rise, 11 and 78 cents with new lines, 78 and 66 cents cancelled twice, re-approved at another rate, run again at a rate other than the first (in 2 181 of the 8 781, the second's)); |ΔW| (only with manual credit notes) up to 8,23 € after one cancellation and a change of rate, 9,21 € with new lines, 20,19 € re-approved at another rate and 48,38 € cancelled twice, re-approved at another rate, run again at a rate other than the first (in 2 181 of the 8 781, the second's). At rates up to 100 % |ΔV| reached 22,84 € without manual credit notes and 101,94 € with them, |ΔW| 1 063,13 €. Round 2's figures (gen2: at most 1 cent of V without manual credit notes after one cancellation and a change of rate, 3 cents after repeated cancellations, |ΔW| up to 6,50 €) were those of gen2's histories and are not general. Outside these bounds: a manual credit note issued between the cancellation and the run again on an invoice the cancelled run took from (OQ-78 (f) below). Σ open + Σ waived = V holds throughout and no amount is charged twice.
- **A manual credit note between the cancellation and the run again** (review M2c-5b round 3; there since the waiver, not a round-2 regression; OQ-78 (f), default: as built). Once a run is cancelled, what it took from an earlier invoice is charged again on its corrective invoice, and that invoice still charges only the rest — the file's other collections. A manual credit note issued then on that invoice is a waiver of that rest. Run again, the reversal takes its share first from the corrective invoice (`Retake`), so the waiver stays where it was issued, with what the invoice still charged; the run never approved takes the share from the invoice itself, where the waiver absorbs it first (« within an invoice, waiver first » above), and the client is billed that amount again. Example (the reviewers' `mcmid_min`; 10 % flat, VAT 20 %): A and B, 1 000,00 € each, on FC-1 (200,00 €); R undoes A (100,00 € credited on FC-1), is cancelled (FC-3 charges A's 100,00 € again); a manual credit note of 30,00 € on FC-1; R again credits 100,00 € on FC-3 and FC-1 keeps B's 100,00 € with 30,00 € waived: 70,00 € HT billed net, where the run never approved absorbs the 30,00 € on FC-1 and credits 70,00 € (100,00 € net). V is the same (the waiver is invisible to what the engine charges); W differs, so what the client is billed net: never more than in the run never approved, less by at most the manual credit note's amount. On gen5 (realistic rates, with manual credit notes, one file, the credit note mirrored in the run never approved) W differs in 1 583 of 2 092 histories, up to 1 336,70 €, never V, always with more waived; over seeds 0–9 999 every such history has its manual credit note on an invoice the cancelled run took from (742 the undone collection's own invoice, 31 an invoice its LIFO reached), none otherwise. Default: the waiver stays with what the invoice charged when the credit note was issued — the client is not billed again for a rectification made once that invoice no longer charged what the run had taken from it. Absorbing the invoice's waiver before the reversal's `Retake` links would give the run never approved, and bill the client that amount again (the ambiguity of « waiver first »): the founder's and counsel's call (OQ-78 (f)).
- **The same defect without manual credit notes** (M2c-4 C7, found by the M2c-5b review's fuzz): a reversal whose credit fell on invoices at two VAT rates, or two reversals pooled on one corrective invoice, could drain another's share, which then fell on an original invoice that still had room (1 to 511 cents of HT per invoice, in 8 of the 1 900 seeded histories the review ran; none over 10 000 since the fix). Classified as a defect, not as the one-cent VAT bound of a cancellation below, and fixed by the same caps (`cancel-credit-across-rates`).
- **Cent-level effects.** None beyond those above and one exception: the spread is exact (Σ shares = the amount, each within a cent of its exact share, never above a key's charge); the VAT is the invoice's cumulative difference, as every credit; the engine's V, hold and reserve are those without the manual credit note — **except after a cancellation whose takes at a VAT rate were all absorbed** (review M2c-5b math#1, documented, not fixed). There no corrective invoice is issued at that rate and the file is exactly as before the run, while the same history without manual credit notes has its corrective invoice there: one more open invoice at the newest LIFO position, so its rounding reserve's n and, under mixed VAT rates with the cap binding, its LIFO allocations can differ, and with them V and the documents for the keys that invoice charges (the fuzz no longer compares those keys' V with the twin from that cancellation on). In the fuzz (30 000 seeded histories) 183 seeds show it: at most 1 cent of V in seeds 0–1 899 and 2 cents in 1 900–15 899; in 15 900–29 999 up to 9,90 €, with mixed rates, the cap binding and the fuzz's 100 % commission rates. The reviewers' gen3 (7 000 histories, the worlds with and without manual credit notes under the same cancellations, runs again, new lines and VAT changes) meets the case in 4 032 and finds V differing in 185, up to 197,86 € at its 100 % rates (60 at realistic rates, at most 77 cents) — as on round 1's build (187, 197,86 €); nothing differs outside it. The tier positions and kept fees still match, and the same lines run again at the same rate are still exactly the run never approved. A 0 € corrective invoice would align the two; it was rejected (a pointless document for the client, and the file no longer exactly as before the run). The statement of a run whose credit was absorbed says so (review M2c-5b legal#4: « Dont … de commission sur des encaissements annulés, déjà crédités par avoir manuel (avoir n° FC-… rectifiant la facture FC-…) : aucun nouvel avoir pour ce montant », the manual credit notes followed back through a cancellation's corrective invoice), since its lines' commission then differs from its documents by that amount.

**The claw-back's place in the settlement plan (M2c-7b, M2c-7c-2, M2c-7d-2; ADR-0014; `worker/src/collectoo_worker/remittance/settlement.py`, `run.py`).** The commission K above is what a run invoices; what the run then sets off is the settlement plan's, per mandate m of the client (its own money only, never another mandate's or another client's), each mandate the plan weighs — one with no line in the run but a refund owed to the client included (M2c-7f-2: before, such a mandate counted as having neither clause) —:
- **First the commission, only under a netting clause** (founder #3): the run's credit notes first reduce the invoices they correct (a price correction, not a set-off; what they take back beyond an invoice's open part is a refund owed, paid with the payout); then the mandate's open invoices are taken oldest first, up to what m brought in.
- **Then the advances, only under a claw-back clause** (founder #7; R124-3 4° « conditions de reversement »): the client's open advances on m (a remitted collection reversed, M2c-7a) are taken oldest born first from what m has left. An advance with no mandate (a payout overrun or a double payout) is never clawed back; nor is one a live repayment request names (the client is asked to repay it instead, M2c-7c-2), and the approval re-checks it.
- **Nothing is set off while a bar for that kind of document stands** (M2c-7d-2, règle du cabinet, OQ-41, OQ-92): a liquidation, a mandate end or a standing seizure bars both invoices and advances; a collective proceeding bars the advances, and a document born before the opening is never set off. A set-off approved before an event and debited after it is withheld at the debit and given back by the next run.
- N = what m brought in (with the refunds owed) − the invoices taken − the advances taken; D = the takes − the refunds owed; N + D = the run's gross. When D = 0 the run settles nothing (no entry can carry a VAT move alone): takes and refunds wait for the next run. VAT moves to due on each settled part pro rata of the pending VAT (all of it when the part closes the document); an advance carries no VAT. Amounts in integer cents, nothing rounded but the VAT part (half-up).
- Advances a run cannot take (no clause, a bar, a request) stay open: the client pays them (« Règlement du client », M2c-7c-1), or after a repayment request, or the servicer passes them as a loss (`advance_write_off`). The worker's plan and the approval's re-check are compared with an oracle of their own by the property machine (`test_close_out_machine_integration.py`, M2c-7f-2).

**Worked examples (golden cases, all TO VALIDATE).**

| Case | Grid | Collections | Commission HT |
|---|---|---|---|
| `worked-example-7-2` (design §7.2) | Martin 15 % flat | M-0042 2 000,00 € (RV-1); M-0077 3 000,00 € and M-0042 undone (RV-3) | FC-1 300,00 € + 60,00 € VAT; FC-3 450,00 €; FC-4 credit note −300,00 € −60,00 € on FC-1 |
| idem | Lilas 10 % to 5 000,00 € then 6 %, minimum 30,00 € | L-9 5 120,00 € (interest 120,00) | 500,00 + 7,20 = 507,20 € (FC-2, 101,44 € VAT) |
| `claim-type-and-family-rates` | B2B 15 %; interest 20 %; other 10 %; basis principal + interest | B2B file 1 140,00 € (charge 40,00 excluded); loan 570,00 € (interest 50,00, charge 20,00) | 165,00 €; 10,00 + 50,00 € |
| `marginal-tiers-crossed` | 10 % to 5 000,00 €, then 6 % | 4 000,00 €, then 2 000,00 € (crosses), then the first undone, then the second | 400,00; 160,00; −360,00 (on the first invoice, which charged it); −200,00 (160,00 on the second, then 40,00 on the first) |
| `brackets` | boarded ≤ 5 000,00 € 12 %, else 8 %; age ≤ 365 d 15 %, ≤ 1 095 d 20 %, else 25 % | 100,00 € on six files | 12,00 / 12,00 (exactly 5 000,00) / 8,00 / 15,00 / 20,00 (exactly 1 095 d) / 25,00 € |
| `minimum-capped` | 5 %, minimum 30,00 € | 20,00 €, then 80,00 €, then 1 000,00 €, then all undone; a small file collecting 1,00 € in each of three runs | 16,65 € (⌊(20,00 − 0,01) / 1,2⌋, one open invoice); 13,35; 25,00; back to 0; 0,82 + 0,83 + 0,82 (TTC 2,96 € for 3,00 €, never above) |
| `version-change` | 15 % until 15/11, 12 % from 16/11 | 1 000,00 € on 10/11 and on 20/11; the first undone | 150,00 + 120,00; −150,00 (credited at the old rate) |
| `version-change-partial-reversal` | 10 % to 5 000,00 € then 6 % until 15/11, 8 % flat from 16/11 | 5 000,00 € on 10/11, 5 000,00 € on 20/11, the first undone; the same three lines in one run on a second file | 500,00; 400,00; −500,00 on the first invoice: 400,00 left, as for the second file in one run (its first collection and its reversal charged 0, never priced) |
| `minimum-new-version` | 10 % until 15/11, then 10 % with a minimum of 300,00 € (MAND-N); the reverse (MAND-D) | MAND-N: 400,00 € on 10/11, 1 000,00 € on 20/11, the first undone; a second file collected on 20/11 then 400,00 € dated 10/11. MAND-D: 400,00 € on 10/11, 1 000,00 € on 20/11, the first undone | MAND-N: 40,00; 260,00 (300,00 in all, as for the second file); 0 and 0 (no invoice, no credit note). MAND-D: 300,00; 100,00; −300,00 |
| `version-change-retiering` | 10 % until 15/11, then 5 % to 5 000,00 € and 20 % beyond (MAND-R); then 20 % to 5 000,00 € and 5 % beyond (MAND-S) | MAND-R: 5 000,00 € on 20/11, then 5 000,00 € dated 10/11 booked later, then that one undone. MAND-S: 5 000,00 € on 10/11, 5 000,00 € on 20/11, the first undone | MAND-R: 250,00; invoice « 10 % sur 5 000,00 € » 500,00 + « Régularisation de paliers (changement de conditions) » 750,00; credit note −1 250,00 on that invoice. MAND-S: 500,00; 250,00; credit note −500,00 on the first invoice and invoice « Régularisation de paliers » 750,00 |
| `cross-version-cap` | 80 % until 15/11, then 0 % to 5 000,00 € and 100 % beyond | 5 000,00 € on 10/11, 5 000,00 € on 20/11, the first undone | 4 000,00; 4 333,31 (capped: ⌊(10 000,00 − 0,02) / 1,2⌋ in all); −8 333,31 (the second collection is now the new grid's free first tier) |
| `same-run-credit-and-invoice` | 15 %; and 15 % until 15/11 then 12 % | 1 000,00 €, then in one run that collection undone and 2 000,00 € collected | invoice 300,00 (240,00 under the new terms) and credit note −150,00 on the original invoice, not one netted amount |
| `reversal-keep` | 10 %, `on_reversal: keep` | 1 000,00 €, undone, collected again | 100,00; 0; 100,00 |
| `reversal-keep-marginal` | 10 % to 5 000,00 € then 6 %, `keep`; 1 % with a 300,00 € minimum, `keep` | 5 000,00 €, undone, collected again; 1 000,00 €, undone, collected again | 500,00; 0; 500,00 (the first tier again); 300,00; 0; 10,00 (the minimum once) |
| `forwards` | interest 20 %, other 10 %; ratification listed | forward 500,00 € (ratification), forward 300,00 € (recalled file), allocation 100,00 € | 50,00; 0; 2,00 + 9,00 |
| `vat-rate-change` | 5 %, minimum 30,00 €; VAT 10 % then 20 % (synthetic) | 20,00 € at 10 %; 0,01 € at 20 %; 80,00 € at 20 %; that 80,00 € undone | 18,17 (TTC 19,99); 0, nothing issued (not −1,51); 11,83; −13,34: −11,83 on its invoice, −1,51 on the first at its 10 % (the cap re-applied at 20 %) |
| `manual-credit-waiver` (M2c-5b) | 10 % flat | A 1 000,00 €; a manual credit note of 30,00 € on FC-1; B 500,00 €; A undone | 100,00; FC-2 −30,00 (VAT −6,00), waiver 30,00; 50,00 (nothing charged again); 30,00 absorbed, FC-4 −70,00 (VAT −14,00) on FC-1, credited in full |
| `manual-credit-per-invoice` (M2c-5b) | 10 % flat | A on FC-1, B on FC-2 (100,00 € each); 40,00 € manual on FC-2; A undone; B undone | −100,00 on FC-1, FC-2's waiver kept; 40,00 absorbed, −60,00 on FC-2 |
| `manual-credit-two-files` (M2c-5b) | 10 % flat | FC-1 charges F-1 100,00 € and F-2 33,34 €; 10,00 € manual on the invoice; 2,00 € on F-2; F-2's collection undone | 7,50 / 2,50 (the cent to the largest remainder); 2,00 on F-2; 4,50 absorbed, −28,84 (VAT R(52,84 × 20 %) − R(24,00 × 20 %) = −5,77) |
| `manual-credit-cancelled-run` (M2c-5b) | 10 % flat | A; 30,00 € manual on FC-1; A undone and B in one run, then that run cancelled, then run again | 30,00 absorbed + −70,00; cancelled: FC-3 credited, corrective FC-6 70,00 (VAT 14,00) holding the 30,00 absorbed as its waiver (review math#0); again: 30,00 absorbed and −70,00 (VAT −14,00) both on FC-6, FC-1 untouched |
| `manual-credit-cancel-two-reversals` (M2c-5b review math#0) | 10 % flat | A, B, D 1 000,00 € each (FC-1, FC-2, FC-3); 40,00 € manual on FC-1; A and B undone in one run, cancelled, run again | 40,00 absorbed + −160,00 (−60,00 on FC-1, −100,00 on FC-2); cancelled: FC-6 160,00 holding 40,00 waived; again: −160,00 (VAT −32,00) and 40,00 absorbed on FC-6, FC-3 (D, never undone) untouched, no waiver left on FC-1 |
| `manual-credit-cancel-all-absorbed` (M2c-5b review math#0/#1) | 10 % flat | A 1 000,00 € and B 200,00 € (FC-1, 120,00); 30,00 € manual on FC-1; B undone and C 500,00 € in one run, cancelled, run again | 20,00 absorbed, no credit note, FC-3 50,00; cancelled: FC-3 credited, no corrective invoice, FC-1 back to 90,00 charged / 30,00 waived; again: the same documents |
| `cancel-credit-across-rates` (M2c-4 C7, review M2c-5b math#0; no manual credit note) | 5 % to 1 000,00 € then 10 %; VAT 10 % then 20 % | A 1 000,00 € at 10 % (FC-1 50,00); D, E 300,00 € each (FC-2 60,00) and B 1 000,00 € (FC-3 100,00) at 20 %; A and D undone in one run, cancelled, run again | −130,00 (−50,00 FC-1, −30,00 FC-2, −50,00 FC-3); cancelled: FC-5 50,00 at 10 %, FC-6 80,00 at 20 %; again: −50,00 on FC-5 and −80,00 on FC-6, FC-2 keeps E's 30,00 |
| `cancel-retiering-two-credits` (M2c-4 C7, review M2c-5b round 2; no manual credit note) | 10 % until 15/11, then 5 % to 5 000,00 € and 20 % beyond; VAT 20 % then 10 % | A 6 000,00 € under the first (FC-1 600,00); C 2 000,00 € and D 1 000,00 € (FC-2 600,00); E 5 000,00 € at 10 % (FC-3 1 000,00); A and C undone in one run, cancelled, run again | A −1 350,00 (its own −600,00 on FC-1, the later tiers' −750,00 LIFO on FC-3), C −400,00 on FC-2; cancelled: FC-5 750,00 at 10 %, FC-6 1 000,00 at 20 % (A's and C's pooled); again: −750,00 on FC-5 and −1 000,00 on FC-6, FC-2 keeps D's 200,00 (a cap per credit, not per line, would credit FC-2 and leave FC-5 open) |
| `manual-credit-rate-fall` (M2c-5b review tests-ui#1) | 1 %, minimum 20,00 € per file | 20,01 € at 20 % (FC-1 16,66); 10,00 € manual on FC-1; VAT down to 5,5 %; 0,01 € | no document: FC-1 still weighs its 16,66 € at 20 % (charged and waived), V 16,66, the waiver kept |

**What we need from you.** Two or three real fee clauses (anonymised) with a collection history and the invoices the client accepted: they replace the synthetic grids, and any difference to the cent is either fixed or documented.

## 8. What I need from you (golden cases)

For each of the four M3 claim types: 2–3 anonymised real files with contract terms, schedule, events (due dates, notice, acceleration, judgment), payments, and the **expected statement** at a given date from a source you trust (bank décompte, bailiff décompte or judgment). These become the golden tests; the engine must match to the cent or we document why not.
