# M3b-2 « B2C pack » — plan (ROADMAP M3-08)

Design: `docs/design/m3-calculation.md` §3.1–§3.3 (B2C column), §7.3 (the B2C pack), §7.6, §8, §12 example 4, §14.1, §17
row M3b-2, §19 (OQ-3, OQ-67, OQ-102, OQ-105), §20. ADR-0015 (« Left open » and « Not validated in M3a-2 »: the L722-14
stop on every consumer stream, B2C legal interest from `formal_notice`, the calendar year for consumers, the statutory
constants). Base: the M3b-1 follow-up `b0f1a49` (= PR #59's `56a9308` + the follow-up). The build brief's rules B3, B6
and B8 apply.

Acceptance (§17): example 4 per D1 (486,80 €) and as written (486,84 €) on the committed pack; no notice, or a notice
without its receipt date → legal interest 0 **with the reason**; no €40; the L722-14 stop; the M3a-4 cases of
`worker/tests/golden/b2c_invoice/` (on the M3a-2 fixture) stay green; a database-path test; the consumer's card and
fact-form copy; the migration from `make rule-packs`.

**Nothing is validated by this slice.** The pack lands TO VALIDATE (no `rule_pack_validation` row, `SIGNOFF.yaml`
unsigned): every figure reads « Calcul indicatif — barème à valider », never a balance owed. No ledger write.

## 1. The texts (read on LibreJustice on 2026-12-12, in the versions each line encodes)

Every quote below is word for word; a cut is « […] ». The pack's quotes are spans of this table (`test_b2c_pack`).

| Rule | Text (versions read) | Quoted |
|---|---|---|
| legal interest from the mise en demeure, the legal rate, no proof of loss | C. civ. 1231-6 (one version, from 2016-10-01) | « Les dommages et intérêts dus à raison du retard dans le paiement d'une obligation de somme d'argent consistent dans l'intérêt au taux légal, à compter de la mise en demeure. » · « Ces dommages et intérêts sont dus sans que le créancier soit tenu de justifier d'aucune perte. » |
| what puts on notice; the contract's exigibility route **not used** for a consumer (OQ-3) | C. civ. 1344 (from 2016-10-01; the versions 1948-02-22 → 1980-07-12 and 1980-07-13 → 2016-09-30 are listed, not encoded: before 2016-10-01 the rule is 1139's, below) | « Le débiteur est mis en demeure de payer soit par une sommation ou un acte portant interpellation suffisante, soit, si le contrat le prévoit, par la seule exigibilité de l'obligation. » |
| contracts before 2016-10-01: the old law, the same start | Ord. 2016-131 art. 9 (from 2016-10-01) | « Les dispositions de la présente ordonnance entreront en vigueur le 1er octobre 2016. » · « Les contrats conclus avant cette date demeurent soumis à la loi ancienne, y compris pour leurs effets légaux et pour les dispositions d'ordre public. » |
| — the old law's start (the same rule) | C. civ. 1153 al. 1 and 3 (version 1992-07-14 → 2016-09-30); C. civ. 1139 (version 1992-08-01 → 2016-09-30) | « Dans les obligations qui se bornent au paiement d'une certaine somme, les dommages-intérêts résultant du retard dans l'exécution ne consistent jamais que dans la condamnation aux intérêts au taux légal, sauf les règles particulières au commerce et au cautionnement. » · « Ils ne sont dus que du jour de la sommation de payer, ou d'un autre acte équivalent telle une lettre missive s'il en ressort une interpellation suffisante, excepté dans le cas où la loi les fait courir de plein droit. » · « Le débiteur est constitué en demeure, soit par une sommation ou par autre acte équivalent, telle une lettre missive lorsqu'il ressort de ses termes une interpellation suffisante, soit par l'effet de la convention, lorsqu'elle porte que, sans qu'il soit besoin d'acte et par la seule échéance du terme, le débiteur sera en demeure. » |
| stop at a surendettement admissibility | C. conso L722-14 (versions 2016-07-01 → 2017-12-31 and from 2018-01-01: the same words up to « … L. 733-1, », then « L. 733-7 et L. 733-8. » in the first, « L. 733-4 et L. 733-7. » in the second) | « Les créances figurant dans l'état d'endettement du débiteur dressé par la commission ne peuvent produire d'intérêts ou générer de pénalités de retard à compter de la date de recevabilité […] » |
| **no €40**: it binds a professional debtor | C. com. L441-10 II (versions 2019-04-26 → 2026-08-31, 2026-09-01 → 2026-12-31, from 2027-01-01: the same sentence) | « Tout professionnel en situation de retard de paiement est de plein droit débiteur, à l'égard du créancier, d'une indemnité forfaitaire pour frais de recouvrement, dont le montant est fixé par décret. » (not cited by the pack: `charges: []`; already refused outside `commercial_b2b` by `flat_indemnity_regime`) |
| interest first | C. civ. 1343-1 al. 1 (one version, from 2016-10-01) | « Le paiement partiel s'impute d'abord sur les intérêts. » |
| prescription, two years | C. conso L218-2 (from 2016-07-01; the same words in L137-2, 2008-06-19 → 2016-06-30) | « L'action des professionnels, pour les biens ou les services qu'ils fournissent aux consommateurs, se prescrit par deux ans. » |
| — from when the creditor knew the facts | C. civ. 2224 (from 2008-06-19) | « Les actions personnelles ou mobilières se prescrivent par cinq ans à compter du jour où le titulaire d'un droit a connu ou aurait dû connaître les faits lui permettant de l'exercer. » |
| — which is the performance of the services, not the invoice | Cass. 1re civ. 19 mai 2021, 20-12.520 (publié, formation de section), pt 7 | « […] il y a donc lieu de prendre en compte la date de la connaissance des faits qui permet au professionnel d'exercer son action, laquelle peut être caractérisée par l'achèvement des travaux ou l'exécution des prestations. » |
| interruption and its new period | C. civ. 2231, 2240, 2241 al. 1, 2242 (from 2008-06-19) | « L'interruption efface le délai de prescription acquis. Elle fait courir un nouveau délai de même durée que l'ancien. » · « La reconnaissance par le débiteur du droit de celui contre lequel il prescrivait interrompt le délai de prescription. » · « La demande en justice, même en référé, interrompt le délai de prescription ainsi que le délai de forclusion. » · « L'interruption résultant de la demande en justice produit ses effets jusqu'à l'extinction de l'instance. » |
| one year for the sums due for an operator's electronic communications services, from their due date | C. postes et comm. électr. L34-2 al. 2 (from 2004-07-10) | « La prescription est acquise, au profit de l'usager, pour les sommes dues en paiement des prestations de communications électroniques d'un opérateur appartenant aux catégories visées au précédent alinéa lorsque celui-ci ne les a pas réclamées dans un délai d'un an courant à compter de la date de leur exigibilité. » |
| — no letter interrupts it (an operator against a consumer) | Cass. 2e civ. 14 mai 2009, 08-17.063 (publié) | « […] la prescription ainsi que le délai pour agir sont interrompus par une citation en justice, même en référé, un commandement ou une saisie signifiés à celui qu'on veut empêcher de prescrire et que cette énumération est limitative […] » |
| hors calcul: a judgment (its own interest is the judgment_debt pack) | C. civ. 1231-7 al. 1 (one version, from 2016-10-01) | « En toute matière, la condamnation à une indemnité emporte intérêts au taux légal même en l'absence de demande ou de disposition spéciale du jugement. » |

Cass. 3e civ. 1er mars 2023, 21-23.176 (publié) holds the same start for works (read, not cited by the pack).

## 2. The pack: `worker/rule_packs/b2c_invoice.consumer_b2c/2016-10-01.r1.yaml`

Design §7.3, normalised to the closed vocabulary:

- `applies_by: accrual_day`, `transitional_ref: ord_2016_131_art_9`, `effective_from: 2016-10-01`,
  `coverage.first_late_day_from: 2016-10-01`. **Why not `contract_date`** (founder question 1): a civil tape gives a B2C
  file no contract date (only the EU tape's `f3_02_inception_date` fills it), so `contract_date` would block every B2C
  file; and the old law that art. 9 keeps for earlier contracts (C. civ. 1153 al. 3, 1139) starts legal interest at the
  same act — « la sommation de payer, ou […] un autre acte équivalent » — at the same legal rate. Invoices whose first
  late day is before 2016-10-01 are hors calcul (`outside_coverage`); L218-2's two years have long run for them.
- `inputs: {item.due_date: required}` (a sum is late only once due; OQ-102 reads the due date).
- conventions D1/D2: `{first_day_offset: 1, period: half_open, year: calendar, rounding: half_up_per_line}`.
- one stream `legal_interest` (`legal_interest`, invoices, base `[principal]`): `start: {event: formal_notice, date:
  received_on, requires_evidence: true}` (C. civ. 1231-6, 1344; the old 1153, 1139), `stop:
  [{event: surendettement_admissible}]` (L722-14), `rate: {index: legal_rate, category: creditor, per: semester}`,
  `open_questions: [OQ-3, OQ-102]`. The engine's existing rules apply: a notice counts once recorded with its document
  (never the tape's), received after the invoice's due date (OQ-102), from the day after its receipt.
- `charges: []` (no €40); `capitalisation: false`; `pre_cutoff: {by_claim_policy: true, base: cutoff_principal,
  skip_if_seller_included: true}` — design §3.2 « only from a notice in evidence »: before our servicing start only
  when the claim policy says so and from a recorded notice (founder question 3).
- allocation `before_principal`, overridable (OQ-7), C. civ. 1343-1.
- limitation (indicative, back office; nothing displays these dates yet, M3-06's alerts will):
  - `P2Y` from `[item.issue_date, item.due_date]` — the earlier of the two known dates — interrupted by an
    acknowledgement and a court claim, `ref: [l218_2, cass_1re_2021_05_19, c_civ_2224, c_civ_2231, c_civ_2240,
    c_civ_2241, c_civ_2242]`, `basis: [l218_2]`. The law's start is the performance of the services (Cass. 1re civ. 19
    mai 2021); the file holds no performance date; an invoice is issued once the services are performed, so its issue
    date is the latest known bound of that start and the due date a later one: the earlier known date is the
    conservative indicative start (new **OQ-104**: a performance before the issue date starts it earlier, « à vérifier »).
    Example 4: 10/01/2028 (from the due date it would be 10/02/2028, design §12's figure; founder question 2).
  - `P1Y` from `[item.due_date]`, interrupted by a court claim only, `ref: [cpce_l34_2, cass_2e_2009_05_14, c_civ_2241,
    c_civ_2242]`, `scope_fr: des prestations de communications électroniques d'un opérateur` (OQ-105, as the B2B pack:
    the file does not say whether the creditor is an operator; the earlier date is the bound). Example 4: 10/02/2027.
- `hors_calcul_if: [{event: judgment}]` (C. civ. 1231-7).

`make rule-packs` writes `<ts>_rule_pack_b2c_invoice_consumer_b2c_20161001_r1.sql`.

## 3. Validators, each with its named error and a failing fixture (`invalid_cases.yaml`), before the pack

| Rule | Error | Fixture(s) (base `b2c` unless said) |
|---|---|---|
| a consumer's interest stream starts at a received notice in evidence: `{event: formal_notice, date: received_on, requires_evidence: true}` — never the due date (1344's contract route, OQ-3), the sending date or the tape | `consumer_notice_start` (rule 10) | `r10_b2c_interest_from_the_due_date`, `r10_b2c_interest_from_the_notice_sent`, `r10_b2c_notice_without_evidence` |
| every rated stream of a consumer debtor's pack stops at the admissibility (L722-14), by `stop` or `until` | `admissibility_stop_missing` (rule 6) | `r06_b2c_without_the_admissibility_stop`, `r06_consumer_without_the_admissibility_stop` (base `consumer`) |
| a B2C prescription is one of its texts', citing it: `P2Y` citing C. conso L218-2 from the item's issue or due date; `P1Y` citing C. postes et comm. électr. L34-2 from `[item.due_date]`; no other period | `statutory_constant` (rule 7) | `r07_b2c_two_years_is_l218_2s`, `r07_b2c_two_years_from_an_acceleration`, `r07_b2c_l34_2_from_the_due_date`, `r07_b2c_five_years` |
| a text is cited at the end of its URL, never inside it (carried, ADR-0015 « M3b-1 review round 2 »; already on the base, the B2C check reuses it) | `statutory_constant` | `r07_b2b_l34_2_cited_at_the_end_of_its_url` exists (base `b2b`: L34-2-1's URL contains L34-2's path) |
| no capitalisation for B2C (pin: refused today by the whitelist branch) | `capitalisation_forbidden` (rule 5) | `r05_b2c_capitalisation` exists (`capitalised_interest`) |
| no €40 outside B2B (pin) | `flat_indemnity_regime` (rule 7) | `r07_flat_indemnity_regime` exists |

Schema: `limitationAnchor` gains `item.issue_date`. The M3a-2 fixture `valid/b2c_invoice.consumer_b2c` (its notice
start, its admissibility stop, its `P2Y` from the due date citing L218-2) and the consumer-credit fixture keep loading.

## 4. Engine (pure)

- **Tape events never touch a prescription (B8).** `limitation.dates` counts an interruption or a restart only from a
  fact recorded with its document (`source != 'tape'`), as every start already does. Test first: a tape acknowledgement
  inside the period leaves both dates unchanged; mutant (the filter dropped) killed.
- **The issue date as an anchor**: `replay._limitation` resolves `item.issue_date`.
- **Credit notes get no limitation line** (`limitation.NOT_CLAIMS = {"credit_note"}`: a credit note is no claim of the
  creditor; ADR-0015 « M3b-1 review round 2 » left it to M3b-2).
- Harness mutant (carried, already on the base): a line matched by any of its references (`ref in g.refs`) instead
  of its first — `test_a_limitation_line_is_named_by_its_first_reference_only` exists.
- No change to the notice rules: `rules.first_day` already returns `notice_missing`, `notice_without_receipt`,
  `notice_before_due_date` for a `received_on` start.

## 5. The summary: « 0 with the reason »

`jobs/engine.py`: a stream blocked because it starts at a notice that is missing, has no receipt date or was received
before the invoice was due (`notice_missing`, `notice_without_receipt`, `notice_before_due_date`, an interest-family
component) bears nothing; that is the computation, not a gap in it. The summary writes it as a **note** of the item and
component (same code), not as a blocking reason, so the file shows its figures (that invoice's interest 0) and says why.
Every other blocked status still blocks. The engine's statuses are unchanged (the M3a-4 cases expect them).

## 6. The card and the fact form (French)

- Notes, worded from what the facts are (B6): `notice_missing` on an interest component « intérêts au taux légal non
  comptés : aucune mise en demeure saisie dans les faits de calcul (C. civ. 1231-6). » (a tape notice adds
  `tape_event_ignored`'s own sentence); `notice_without_receipt` « … : la mise en demeure enregistrée n'a pas de date de
  réception » ; `notice_before_due_date` « … : la mise en demeure a été reçue avant l'échéance de la facture
  (question ouverte OQ-102) ». The charge note `notice_missing` keeps its words. Each in `reasonText` too.
- **Each sentence once (B6):** `cardLines(summary, refs)` (pure) renders the reasons after the chip's and the notes,
  one line per distinct sentence, the items it concerns named together (« F-1, F-2 : … »); `calc-cards.tsx` renders
  only it.
- **The wiring (B6):** a worker test reads `card.ts` and requires a French case for every code the summary can write
  (the loader's blocked reasons, the replay's statuses and notes, the summary's), and the vitest requires every listed
  code worded; a code added on one side only fails.
- **The fact form's prescriptions from the pack (B8):** `public.account_calc_card`'s `pack` gains `limitation` (each
  line: kind, period, interrupted_by, scope_fr, the titles of its basis, else its first reference, and the open
  questions its references' notes name) — new migration. `limitationEffect(kind, day, lines)` words the acknowledgement
  and the court claim from those lines: an interrupting line « Prescription de deux ans (C. conso L218-2) : interrompue
  par la reconnaissance du … si son délai court ce jour-là ; un nouveau délai de deux ans court alors de cette date
  (C. civ. 2240, 2231). »; a line that does not count the fact « … : date indicative inchangée, la reconnaissance n'est
  pas retenue pour ce délai (question ouverte OQ-105). »; the court claim's interrupted lines together « … :
  interrompues par la demande en justice du … si leur délai court ce jour-là, jusqu'à l'extinction de l'instance
  (C. civ. 2241, 2242). » The B2B texts come out word for word as today.
- B2C notice effect: « Intérêts au taux légal (C. civ. 1231-6) : à partir du lendemain de la réception, pour les
  factures échues avant elle (question ouverte OQ-102). » Acceleration on a B2C invoice: « Sans effet sur les intérêts
  d'une facture (la déchéance du terme vise un prêt). »
- B3: the invoice packs read no pending money; the card's words on it come with M3b-3, where pending money arrives.

## 7. Database

- The pack's migration (generated). pgTAP `050` and `052` and `test_rule_packs_integration.py` set the committed B2C
  pack aside as they do the B2B one (their own rows, the fixture's rendering, reuse its code and date).
- `20261210090000_calc_card_limitation.sql`: `public.account_calc_card` with `pack.limitation` (security definer,
  `search_path = ''`, same grants); pgTAP: the lines of a B2C and a B2B file, and nothing for a file without a pack.
- `test_engine_summary_integration.py`'s « no pack » file becomes a rent file (B2C has a pack now).

## 8. Tests first (each seen failing for its reason)

Fixtures (§3); `test_b2c_pack.py` (loads, the two committed packs, migration unchanged, quotes from §1, read on
2026-12-12, statutory figures, TO VALIDATE, the real-pack golden cases); golden cases on the committed pack, prefixed
`pack-`: `pack-example-4.d1` (486,80 €; 10/01/2028 and 10/02/2027), `pack-example-4.as-written` (486,84 €),
`pack-no-notice`, `pack-notice-without-receipt`, `pack-notice-before-due-date`, `pack-tape-notice`, `pack-l722-14`,
`pack-notice-before-cutoff`, `pack-prescriptions` (issue date, a tape acknowledgement ignored, an acknowledgement
interrupting two years only, a court claim both); `test_engine_limitation` (tape events, credit notes, the issue date,
the first-reference match); summary rows (0 with the reason as a note; other blocks unchanged); DB path (example 4
boarded as a B2C file, its notice recorded with a document, equal to `pack-example-4.d1`; without the notice: status
« ok », interest 0, the note); pgTAP; vitest (notes, `cardLines`, `limitationEffect`, B2C effects); E2E: a B2C file
(desktop + mobile) — without a notice the note, with one the interest.

## 9. The 50k nightly and timed paths

The summary job changes (notes) and the limitation dates gain a filter: the 50k nightly (`scale` job) is re-run against
its 5-minute budget; no new database read in the loader (the card's function is not timed; its new key reads the
version row it already reads).

## 10. Founder questions (each default is built)

1. **`applies_by: accrual_day`** with the old law's same start for contracts before 2016-10-01 (§2). (b)
   `contract_date`, which blocks every civil-tape B2C file. Default a.
2. **L218-2's indicative start: the invoice's issue date** (the earlier of issue and due date; Cass. 1re civ. 19 mai
   2021 starts it at the performance, which the file does not hold; OQ-104). Example 4: 10/01/2028. (b) The due date
   (design §7.3, §12: 10/02/2028). Default a.
3. **Interest before our servicing start** from a recorded notice, only when the claim policy says so (as B2B). (b)
   Never before the servicing start. Default a.
4. **No notice → « ok » with interest 0 and a note**, not « bloqué » (§17 « 0 with the reason »). (b) Keep the file
   blocked until a notice is recorded. Default a.
5. **The L722-14 validator covers consumer credit too** (its fixture complies). (b) B2C only until M3b-4. Default a.

## 11. As built

- The pack, its validators, the engine's two limitation changes and the summary's notes as planned (§2–§5). One
  validator message more than planned: `P5Y` on the real pack is also refused by `limitation_basis_period` (L218-2,
  the line's basis, does not state five years) — both errors are expected (`test_b2c_pack`).
- The card (§6): every code the summary can write now has its French words (eleven had none: the acceleration,
  contract-date, currency, version, hors calcul and notice reasons); `term_missing` reads « absente ou non remplie »
  (it also covers a term recorded false: M3b-4 separates them); a charge's missing notice names the charge's day; a
  judge's delay on a B2C file says legal interest at the base rate is counted (OQ-59's default).
- `private.rule_pack_limitation_lines(content)` builds the card's lines (pure, the card's only); the vitest's
  `pack-limitation.fixture.json` is compared with the card's lines through the database (worker) and in pgTAP.
- Tests seen failing before the code: the nine fixtures (DID NOT RAISE), `test_b2c_pack` and the golden `pack-*` cases
  (no pack), the limitation tests (no pack; mutants: the tape filter and the credit-note skip each removed fail them),
  the summary rows (the notice reasons blocked the file), the wiring (eleven codes without words). The vitest cases
  were written with the card's code; mutants checked after: the dedupe, the grouping and the B2C texts.
- Not changed: the engine's statuses (the M3a-4 B2C cases on the fixture pass unchanged), the B2B pack and its
  migration, every B2B text of the fact form (word for word, `card.test.ts` and the E2E).
