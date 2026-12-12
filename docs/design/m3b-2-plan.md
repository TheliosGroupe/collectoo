# M3b-2 « B2C pack » — plan (ROADMAP M3-09)

Design: `docs/design/m3-calculation.md` §3.1–§3.3 (B2C column), §7.3 (the B2C pack), §7.6, §8, §12 example 4, §14.1, §17
row M3b-2, §19 (OQ-3, OQ-67, OQ-102, OQ-105), §20. ADR-0015 (« Left open » and « Not validated in M3a-2 »: the L722-14
stop on every consumer stream, B2C legal interest from `formal_notice`, the calendar year for consumers, the statutory
constants). Base: the M3b-1 follow-up `b0f1a49` (= PR #59's `56a9308` + the follow-up), rebased on 2026-12-13 onto its
review round 5 head `0e11669` (§11 « Rebase ») and on 2026-12-28 onto `76d82c6`, then `7fd4cb9` and `5070155` as its
verifier's rounds were fixed (§11 « On the follow-up's final head », « Second step », « Third step »), and last onto its
final head `5b75f60` (§11 « The follow-up's last words »).
The build brief's rules B3, B6 and B8 apply.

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
| stop at a surendettement admissibility | C. conso L722-14 (versions 2016-07-01 → 2017-12-31 and from 2018-01-01: word for word the same from « Les créances figurant » to « L. 733-1, », then « L. 733-7 et L. 733-8. » in the first, « L. 733-4 et L. 733-7. » in the second) | « Les créances figurant dans l'état d'endettement du débiteur dressé par la commission ne peuvent produire d'intérêts ou générer de pénalités de retard à compter de la date de recevabilité […] » |
| **no €40**: it binds a professional debtor | C. com. L441-10 II (versions 2019-04-26 → 2026-08-31, 2026-09-01 → 2026-12-31, from 2027-01-01: the same sentence) | « Tout professionnel en situation de retard de paiement est de plein droit débiteur, à l'égard du créancier, d'une indemnité forfaitaire pour frais de recouvrement, dont le montant est fixé par décret. » (not cited by the pack: `charges: []`; already refused outside `commercial_b2b` by `flat_indemnity_regime`) |
| the legal rate of the creditor's category, per semester (review round 1, LAW-1) | CMF L313-2 al. 2 and 3 (version from 2015-01-01, the one in force over the pack's coverage; the version 2001-01-01 → 2014-12-31 is listed, not encoded) | « Il comprend un taux applicable lorsque le créancier est une personne physique n'agissant pas pour des besoins professionnels et un taux applicable dans tous les autres cas. » · « Il est calculé semestriellement, en fonction du taux directeur de la Banque centrale européenne sur les opérations principales de refinancement et des taux pratiqués par les établissements de crédit et les sociétés de financement. » |
| interest first | C. civ. 1343-1 al. 1 (one version, from 2016-10-01) | « Le paiement partiel s'impute d'abord sur les intérêts. » |
| prescription, two years | C. conso L218-2 (from 2016-07-01; the same words in L137-2, 2008-06-19 → 2016-06-30) | « L'action des professionnels, pour les biens ou les services qu'ils fournissent aux consommateurs, se prescrit par deux ans. » |
| — from when the creditor knew the facts | C. civ. 2224 (from 2008-06-19) | « Les actions personnelles ou mobilières se prescrivent par cinq ans à compter du jour où le titulaire d'un droit a connu ou aurait dû connaître les faits lui permettant de l'exercer. » |
| — which is the knowledge of the facts that lets the professional act, which the completion of the works or the performance of the services can characterise; in that very case the court kept the invoice's issue date (review round 1, LAW-2) | Cass. 1re civ. 19 mai 2021, 20-12.520 (publié, formation de section), pts 7, 11 and 12 | « […] il y a donc lieu de prendre en compte la date de la connaissance des faits qui permet au professionnel d'exercer son action, laquelle peut être caractérisée par l'achèvement des travaux ou l'exécution des prestations. » · « […] en prenant en compte la date d'établissement de la facture comme constituant le point de départ de la prescription au jour de l'assignation de M. et Mme [T]. » · « En statuant comme il a été dit, la cour d'appel, qui a fait abstraction de la date d'établissement de la facture qu'il lui incombait, le cas échéant, de déterminer, a violé les textes susvisés. » |
| interruption and its new period | C. civ. 2231, 2240, 2241 al. 1, 2242 (from 2008-06-19) | « L'interruption efface le délai de prescription acquis. Elle fait courir un nouveau délai de même durée que l'ancien. » · « La reconnaissance par le débiteur du droit de celui contre lequel il prescrivait interrompt le délai de prescription. » · « La demande en justice, même en référé, interrompt le délai de prescription ainsi que le délai de forclusion. » · « L'interruption résultant de la demande en justice produit ses effets jusqu'à l'extinction de l'instance. » |
| one year for the sums due for an operator's electronic communications services, from their due date | C. postes et comm. électr. L34-2 al. 2 (from 2004-07-10) | « La prescription est acquise, au profit de l'usager, pour les sommes dues en paiement des prestations de communications électroniques d'un opérateur appartenant aux catégories visées au précédent alinéa lorsque celui-ci ne les a pas réclamées dans un délai d'un an courant à compter de la date de leur exigibilité. » |
| — no letter interrupts it (Orange's invoices to a user, Mme X..., under C. civ. 2244 « dans sa rédaction alors applicable »; review round 1, LAW-2) | Cass. 2e civ. 14 mai 2009, 08-17.063 (publié) | « […] la prescription ainsi que le délai pour agir sont interrompus par une citation en justice, même en référé, un commandement ou une saisie signifiés à celui qu'on veut empêcher de prescrire et que cette énumération est limitative […] » |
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
    c_civ_2241, c_civ_2242]`, `basis: [l218_2]`. The law's start is « la date de la connaissance des faits qui permet
    au professionnel d'exercer son action », which the completion of the works or the performance of the services
    « peut » characterise (Cass. 1re civ. 19 mai 2021, pt 7; in that very case the court kept the invoice's issue date,
    pt 11); the file holds neither. If an invoice is issued once the services are performed, its issue date is the
    latest known bound of that start and the due date a later one — whether it is (advance billing, a subscription) is
    new **OQ-104**'s question —, so the earlier known date is the indicative start, « à vérifier » (OQ-104).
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
| a text is cited at the end of its URL, never inside it (carried, ADR-0015 « M3b-1 review round 2 »; the B2C check has its own test of it, `_b2c_prescription`, pinned by its fixture since review round 1, UI-6) | `statutory_constant` | `r07_b2b_l34_2_cited_at_the_end_of_its_url` exists (base `b2b`: L34-2-1's URL contains L34-2's path); `r07_b2c_l34_2_cited_at_the_end_of_its_url` (review round 1) |
| no capitalisation for B2C (pin: refused today by the whitelist branch) | `capitalisation_forbidden` (rule 5) | `r05_b2c_capitalisation` exists (`capitalised_interest`) |
| no €40 outside B2B (pin) | `flat_indemnity_regime` (rule 7) | `r07_flat_indemnity_regime` exists |

Schema: `limitationAnchor` gains `item.issue_date`. The M3a-2 fixture `valid/b2c_invoice.consumer_b2c` (its notice
start, its admissibility stop, its `P2Y` from the due date citing L218-2) and the consumer-credit fixture keep loading.

## 4. Engine (pure)

- **Tape events never extend a prescription (B8).** `limitation.dates` counts an interruption or a restart only from a
  fact recorded with its document (`source != 'tape'`). A line's start is another matter: its `acceleration` anchor
  reads the tape's acceleration too, as an earlier or only start, which claims less (review round 1, ENG-2: M3b-4
  decides whether tape events are never read). Test first: a tape acknowledgement inside the period leaves both dates
  unchanged; mutant (the filter dropped) killed.
- **The issue date as an anchor**: `replay._limitation` resolves `item.issue_date`.
- **Credit notes get no limitation line** (`limitation.NOT_CLAIMS = {"credit_note"}`: a credit note is no claim of the
  creditor; ADR-0015 « M3b-1 review round 2 » left it to M3b-2).
- Harness mutant (carried, already on the base): a line matched by any of its references (`ref in g.refs`) instead
  of its first — `test_a_limitation_line_is_named_by_its_first_reference_only` exists.
- The notice rules: `rules.first_day` already returns `notice_missing`, `notice_without_receipt`,
  `notice_before_due_date` for a `received_on` start. Review round 1 (ENG-1): with no notice received after the due
  date, `notice_without_receipt` whenever a recorded notice has no receipt date (its receipt may still start the
  interest), `notice_before_due_date` only when every recorded notice was received on or before the due date.

## 5. The summary: « 0 with the reason »

`jobs/engine.py`: a stream blocked because it starts at a notice that is missing, has no receipt date or was received
before the invoice was due (`notice_missing`, `notice_without_receipt`, `notice_before_due_date`, an interest-family
component) bears nothing; that is the computation, not a gap in it. The summary writes it as a **note** of the item and
component (same code), not as a blocking reason, so the file shows its figures (that invoice's interest 0) and says why.
Every other blocked status still blocks. The engine's statuses are unchanged (the M3a-4 cases expect them).

## 6. The card and the fact form (French)

- Notes, worded from what the facts are (B6): `notice_missing` on an interest component says that no notice was saved
  with its document (a tape notice adds `tape_event_ignored`'s own sentence); `notice_without_receipt` that the notice
  recorded has no receipt date; `notice_before_due_date` that it was received no later than the due date (OQ-102). The
  charge note `notice_missing` keeps its words. Each in `reasonText` too. The words as built are in §11.
- **Each sentence once (B6):** `cardLines(summary, refs)` (pure) renders the reasons after the chip's and the notes,
  one line per distinct sentence, the items it concerns named together, their references before one colon;
  `calc-cards.tsx` renders only it.
- **The wiring (B6):** a worker test reads `card.ts` and requires a French case for every code the summary can write
  (the loader's blocked reasons, the replay's statuses and notes, the summary's), and the vitest requires every listed
  code worded; a code added on one side only fails.
- **The fact form's prescriptions from the pack (B8):** `public.account_calc_card`'s `pack` gains `limitation` (each
  line: kind, period, interrupted_by, scope_fr, the titles of its basis, else its first reference, and the open
  questions its references' notes name) — new migration. `limitationEffect(kind, day, lines)` words the acknowledgement
  and the court claim from those lines: an interrupting line « Prescription de deux ans (C. conso L218-2) : interrompue
  par la reconnaissance du 02/11/2026 si son délai court ce jour-là ; un nouveau délai de deux ans court alors de
  cette date (C. civ. 2240, 2231). »; a line that does not count the fact, after its name, « date indicative
  inchangée, la reconnaissance n'est pas retenue pour ce délai (question ouverte OQ-105). »; the court claim's
  interrupted lines named together, then « interrompues par la demande en justice du 02/11/2026 si leur délai court ce
  jour-là, jusqu'à l'extinction de l'instance (C. civ. 2241, 2242). » The B2B texts come out word for word as today.
- B2C notice effect: « Intérêts au taux légal (C. civ. 1231-6) : à partir du lendemain de la réception, pour les
  factures échues avant elle (question ouverte OQ-102). » — review round 1 (LAW-4): from the file's claim policy and
  servicing start, §11. Acceleration on a B2C invoice: « Sans effet sur les intérêts d'une facture (la déchéance du
  terme vise un prêt). »
- B3: the invoice packs read no pending money; the card says so (review round 1, LAW-8: « Solde et calcul » on a
  `b2b_invoice.*` or `b2c_invoice.*` file, §11).

## 7. Database

- The pack's migration (generated). pgTAP `050` and `052` and `test_rule_packs_integration.py` set the committed B2C
  pack aside as they do the B2B one (their own rows, the fixture's rendering, reuse its code and date).
- `20261210090000_calc_card_limitation.sql`: `public.account_calc_card` with `pack.limitation` (security definer,
  `search_path = ''`, same grants); pgTAP: the lines of a B2C and a B2B file, and nothing for a file without a pack.
  Review round 2 added `pack.pre_cutoff`, review round 11 `pack.components` (`private.rule_pack_components`).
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
6. (Review round 7, PROGRESS) **A file's waiver from origin lowers the broader scopes' versions** the file reads before
   its own first version, whenever they were recorded (review round 8). (b) Its own scope's versions only. Default a.
7. (Review round 8) **Claim-policy versions are read by their days**, on every page as in the engine: a version recorded
   after a scheduled one but dated before it does not cancel it; it is in force until the scheduled one's day (to
   cancel a scheduled version, record one from its day). (b) By recording order: the latest recorded version whose day
   has come is in force, a scheduled one recorded before it never. Neither always claims less (each claims more than
   the other in one of the two orders). Default a: the engine, the loader, the dossier's card, the golden harness and
   the docs already read by day; both pages now list every scheduled version that will be in force (of several from
   one day only the highest number, the one recorded to cancel the others: review round 9), so the admin sees the one
   to come.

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
- The card's words as built (vitest `card.test.ts`, E2E `file-calculation-b2c.spec.ts`): `notice_missing` on legal
  interest « intérêts au taux légal non comptés : aucune mise en demeure saisie avec sa pièce (C. civ. 1231-6). »;
  `cardLines` names the items before one colon, « F-1, F-2 : accessoire non réclamé selon le mandat. ». (The review
  round 1 words below replace the notice notes, the judge's delay and the notice's effect.)

### Review round 1 (2026-12-12; ADR-0015 « M3b-2 « B2C pack » review round 1 »)

- **The pack and its validators.** The stream cites `cmf_l313_2` (CMF L313-2 al. 2, read 2026-12-12 in its version from
  2015-01-01); `statutory_constant` refuses a B2C rate other than `{index: legal_rate, category: creditor, per:
  semester}` (LAW-1), a B2C or B2B line declared a forclusion (LAW-6), on L34-2's year any interruption but a court
  claim and any restart (ENG-4, both packs), a text cited by an URL that merely contains its path (UI-6), an anchor
  that is not a name, by name (ENG-3); `admissibility_stop_missing` refuses a stop that cites another text than
  L722-14 (LAW-7). The notes of L218-2 and the 2021 decision describe pt 7 and pt 11 and say « à vérifier » (LAW-2,
  LAW-10); every cut is « […] » (LAW-5, guarded). Two fixtures moved to the professional base
  (`r09_l313_3_on_a_multiplied_legal_rate`, `r13_index_unknown`: on the B2C base the new rate check fired too; the
  harness wants one error). The migration was regenerated in place (the pack is not merged: no version is published).
- **The engine.** ENG-1 (§4); ENG-2 pinned: a tape acceleration starts the same line as a recorded one.
- **The card's words as built after round 1:**
  - notice notes by component (UI-7, ENG-1): « intérêts au taux légal non comptés : aucune mise en demeure saisie avec
    sa pièce (C. civ. 1231-6). », « intérêts au taux légal non comptés : une mise en demeure enregistrée n'a pas de
    date de réception (C. civ. 1231-6). », « intérêts au taux légal non comptés : aucune mise en demeure enregistrée
    n'a été reçue après le jour de son échéance (question ouverte OQ-102). »; on another component its own label
    (« pénalités de retard non comptées »), without C. civ. 1231-6;
  - the judge's delay on a B2C file (LAW-3, UI-4): « Intérêts au taux légal : comptés pendant le délai du 01/04/2026
    au 30/09/2026 ; C. civ. 1343-5 al. 4 : « Les majorations d'intérêts ou les pénalités prévues en cas de retard ne
    sont pas encourues pendant le délai fixé par le juge. » — l'intérêt au taux légal n'est pas traité comme tel, à
    vérifier (question ouverte OQ-59). Recalcul automatique. »; without its end, « du 01/04/2026 à sa fin (à saisir) »
    (B2B: « à la fin du délai (à saisir) »);
  - the B2C notice (LAW-4; **replaced in review round 2**, below: the policy in force today and the one at our start
    alone gave a false start date or « rien n'est calculé » under several versions): legal interest not claimed by the policy in force today → « Intérêts au taux légal non
    réclamés selon le mandat : la mise en demeure est enregistrée, rien n'est calculé. »; its next day before our
    servicing start and the policy in force at that start without `pre_cutoff: from_legal_start` → « Intérêts au taux
    légal (C. civ. 1231-6) : à partir du 01/03/2026 (date de reprise ; avant elle seulement si le mandat le réclame),
    pour les factures échues avant la réception (question ouverte OQ-102). Recalcul automatique. »; else as §6;
  - « Solde et calcul » on an invoice pack (LAW-8): « Paiements rattachés au dossier mais non encore imputés : ce
    barème ne les lit pas, ils ne figurent dans aucun montant. »;
  - « Conditions » on a B2C file (UI-1): « CGV du client : sans effet sur ce barème (intérêts au taux légal à partir du
    lendemain de la réception de la mise en demeure, C. civ. 1231-6). », the CGV and their floor not listed.
- **Tests.** `calc-cards.test.ts` renders the cards (UI-5; mutants on `cardLines` and on both lists killed); the
  summary-rows fixture gains `pack-notice-without-receipt-beside-an-early-one` and a row with two reasons; Playwright
  runs in `fr-FR`, `Europe/Paris`, on the full Chromium build with `LANGUAGE=fr`, so date fields read jj/mm/aaaa, which
  the B2C spec checks from the field's accessibility tree (UI-10).
- **Moved out of « Left open » (ENG-6):** `term_false` apart from `term_missing` (M3b-4) and `acceleration_not_justified`'s
  cause (M3b-3), PROGRESS « next ».

### Review round 2 (2026-12-13; ADR-0015 « M3b-2 « B2C pack » review round 2 »)

- **The notice's effect follows the engine day by day.** `card.ts` `claimRuns(component, first, pack)` is
  `rules.claims` for each day from the day after the receipt: the claim policy's versions in the loader's order
  (`claimPolicyChain`: effective_from, then version), a waiver from origin lowering every earlier version, a day before
  our servicing start reading the version in force at that start (counted only with its `pre_cutoff:
  from_legal_start`, the pack's `pre_cutoff` and, with `skip_if_seller_included`, not for a component the seller
  billed: the file's terms' `seller_included`), a day from that start the version in force that day. The card's `pack`
  now carries `pre_cutoff` (migration `20261210090000`, edited in place; pgTAP 053); `sellerIncluded(contract_terms)`
  reads the file's head terms. The fact form states:
  - counted on no day: « Intérêts au taux légal non réclamés selon le mandat : la mise en demeure est enregistrée, rien
    n'est calculé. » (as round 1);
  - counted from the day after the receipt on: « Intérêts au taux légal (C. civ. 1231-6) : à partir du lendemain de la
    réception, pour les factures échues avant elle (question ouverte OQ-102). Recalcul automatique. »;
  - else each run: « Intérêts au taux légal (C. civ. 1231-6), pour les factures échues avant la réception (question
    ouverte OQ-102) : comptés du 21/03/2026 au 31/05/2026 ; non réclamés selon le mandat à partir du 01/06/2026.
    Recalcul automatique. », a run before our start « non comptés du 21/02/2026 au 28/02/2026, avant la date de reprise
    (le mandat ne les réclame pas avant elle) » or « (déjà facturés par le cédant) ».
- **The oracle is the engine.** Five golden cases (`pack-claim-policy-stops` 482,48 €, `-starts` 484,32 €, `-waiver`
  480,00 €, `-at-start` and `pack-seller-included-before-start` 487,49 €) and three existing ones feed
  `apps/web/src/lib/calc/notice-effect.fixture.json` (`test_card_wiring` writes and checks it: the form's inputs and
  the days the engine counts); `card.test.ts` requires `claimRuns` to give those days and pins each text.
- **Tape notices.** Golden `pack-tape-notice-without-receipt-beside-an-early-one`: a tape notice without its receipt
  beside an early recorded one is `notice_before_due_date`, the tape's notice no reason (mutant O4 killed).
- **Quotes.** COMPLIANCE INT-01, INT-14 and OQ-105 cut « […] » (a bare ellipsis and a doubled bracket remained); the
  guard reads each COMPLIANCE row the slice changes and refuses both forms.
- **Migrations.** The pack's migration is `20261210080000_…` (its version had been the amended follow-up's
  `20261209090100`); `scripts/check-migration-order.sh` compares versions and refuses two files with one version.
- **The job's chunk read (M3b-1's code).** The log analysed empty with its deleted marks' pages still there, the
  planner took the chunk's read through the stamp (every mark of the log, then a sort of the one row it expected).
  Migration `20261210090100_engine_dirty_chunk_keyed.sql` (since 2026-12-28 the follow-up's `20261209090200`, with pgTAP
  053c): `enable_sort = off` on
  `private.engine_summary_dirty_chunk` and the files' index (organization_id, account_id, stamp) in place of
  (organization_id, account_id). Tests: the DBC-2 integration test in both empty states, counting index entries too;
  pgTAP 053c. The 50k nightly in `docs/benchmarks/engine.md`.
- **Counts and comments.** PROGRESS's counts carry the command that gives them; `jobs/engine.py`'s `NOTICE_REASONS`
  comment states round 1's rule.

### Review round 3 (2026-12-13; ADR-0015 « M3b-2 « B2C pack » review round 3 »)

- **Three more oracle cases.** Golden `pack-claim-policy-from-before-start` (one version from before our start, without
  `from_legal_start`: counted from our start, 487,49 €), `pack-claim-policy-claims-again` (a waiver from origin, then a
  version claiming again: counted from its first day, 483,25 €) and `pack-claim-policy-waiver-before-start` (a waiver
  from origin lowering the version at our start, the days before it included: nothing, 480,00 €) join `NOTICE_CASES`;
  they kill three mutants of `claimRuns` that every earlier case let through (our start dropped from the breaks, a
  waiver applied to later versions, a pre-start day read from the version's own components).
- **A pack without `pre_cutoff`.** `claimRuns` gives such a pack's days before our start their own reason,
  `pack_start`, read before the version at our start: « non comptés du 21/02/2026 au 28/02/2026, avant la date de
  reprise (ce barème ne les compte pas avant elle) » (was the mandate's words, « (le mandat ne les réclame pas avant
  elle) », which the mandate did not cause). Oracle: golden `notice-before-cutoff.pack-without-pre-cutoff`, on M3a-4's
  fixture pack, in the notice fixture. No committed pack reaches it today.

### Review round 4 (2026-12-13; ADR-0015 « M3b-2 « B2C pack » review round 4 »)

- **Two more oracle cases.** Golden `pack-seller-included-other-before-start` (the seller billed `late_penalty` and
  `statutory_indemnity`, not legal interest: the days before our start still counted, 487,77 €) and
  `pack-claim-policy-waiver-from-date` (a waiver from a date is prospective, as a version without one: counted until its
  first day, 482,48 €) join `NOTICE_CASES`; they kill two mutants of `claimRuns` that every earlier case let through
  (the seller's skip on any billing, a waiver from a date applied from origin).
- **`pre_cutoff.by_claim_policy: true` only.** No reader gave `false` a meaning (the engine and the form read the
  claim policy before our start whatever the flag), so the schema refuses it (`const: true`, failing fixture
  `r01_pre_cutoff_not_by_claim_policy`); §2's pack line is unchanged, both committed packs declare `true`.

### Review round 5 (2026-12-13; ADR-0015 « M3b-2 « B2C pack » review round 5 »)

- **The version at our start, not the day's.** Golden `pack-claim-policy-changed-before-start` (two versions before our
  start, the earlier with `from_legal_start`, the notice received between them: counted from our start, 487,49 €) joins
  `NOTICE_CASES`, with a `rules.claims` unit test both ways round; it kills the engine's and the form's mutant that read
  a pre-start day's own version (the engine's claimed 0,45 € more).
- **A broader scope's version from the file's first day.** `card.test.ts` and an integration test of the loader give
  the same rows (a mandate's version 2 on the file's version 1's day): both drop it, as `engine_db._policies` does.
- **The seller's skip read from the pack.** The golden harness reads a third pack source, `pack.from: variant`
  (`worker/tests/fixtures/rule_packs/variants/`: the committed pack with `skip_if_seller_included: false`, guarded to
  differ by that line only); golden `seller-included-before-start.skip-false` (487,77 €) joins `NOTICE_CASES`, with a
  parametrised `rules.claims` test.
- **Round 4's count.** « 48 of 48 » counted `accessories.test.ts` too; the card's and the page's files hold 40.
- **A pgTAP race the final runs exposed (M2c-7d-3's `046c`).** Three events meant to be recorded after a run's K were
  dated from the transaction's start (`now() + 1 minute`), not the clock; on a loaded machine the file passes a minute
  before K and tests 16, 21 and 23 fail. `pg_temp.after_clock()` dates them from `clock_timestamp()` (test-only).

### Rebase on the M3b-1 follow-up's review round 5 (2026-12-13; ADR-0015 « M3b-2 rebased on the M3b-1 follow-up's review round 5 »)

- **The base.** The follow-up's rounds 1 to 5 replaced the bounds of a payment read at its value date by a comparison
  (`value_dates.choose`: a file with a payment its value date counts before its booking date is replayed twice and read
  at the earlier dates only if that claims no more on any day). Nothing in this slice reads a payment's date: the
  conflicts were in the summary job's imports, the card's value-date notes (now in `noteSentence`, without the item
  lead) and the docs, each resolved keeping both.
- **The wiring test sees the value-date notes again.** `test_card_wiring` read a note's code as a literal only; round 5
  names them by constants (`EARLIER_NOTE`, `BOOKED_NOTE`), so `payment_booking_date`'s French case could be removed
  unseen. The scan reads `*_NOTE = "x"` too.
- **The B2C figures.** No committed B2C case had a value date, so none changes. `pack-payment-value-date` (example 4's
  file with a payment valued ten days before its booking) shows the rule on the committed pack: 285,09 € at the value
  date against 285,22 € at the booking date, hand-checked in exact fractions in its header; it joins the card's fixture
  rows.
- **Checked again on 2026-12-14.** Every B2C golden line (46 in 37 cases, round 6's included) recomputed in exact
  fractions by a script independent of the engine, and `pack-payment-value-date`'s two readings day by day: none off,
  the earlier dates never claiming more.

### Review round 6 (2026-12-14; ADR-0015 « M3b-2 « B2C pack » review round 6 »)

- **Round 5's E3 count.** E3 fails 6 tests (two each of `test_engine_rules`, `test_card_wiring`, `test_engine_golden`),
  not « 7 of the same four files »: the seventh was the VAT tripwire.
- **The claim policy's scopes, nested.** `apps/web/src/lib/calc/claim-policy-chain.fixture.json` (written by hand):
  rows of the file's, the portfolio's and the mandate's scopes, the chain the loader keeps, the version in force on some
  days and the days counted from a notice. `card.test.ts` gives the rows to the form; `test_engine_summary_integration`
  inserts them through the database and checks the card's rows, the loader's chain and `rules.claims`' days on it.
  CALCULATION_RULES « Claimed days » states the nested cutoff (the mandate's versions before the portfolio's first day
  when that is earlier).
- **A waiver from origin reaches every earlier version.** Golden `pack-claim-policy-waiver-third-version` (the waiver the
  third version: 480,00 €, `not_claimed`) joins `NOTICE_CASES` and the notice fixture; a `rules.claims` unit test with
  four versions.

### Review round 7 (2026-12-14; ADR-0015 « M3b-2 « B2C pack » review round 7 »)

- **A waiver from origin reaches the versions recorded before it, whatever their day (medium).** `set_claim_policy`
  dates a waiver from its scope's first version, so a version dated after the first one sorted after the waiver and kept
  what the waiver removed (488,46 € instead of 480,00 €). `rules.waived_by` and the form's `claimPolicyApplied` lower
  every version of the waiver's scope with a lower number and the broader scopes' versions the file reads, never a later
  number nor a narrower scope's (`ClaimPolicy.scope`, from the loader). « Conditions » shows the version in force as it
  applies, with what the waiver removed. Golden `pack-claim-policy-waiver-dated-as-the-command`, unit tests, the notice
  and chain fixtures, a DB test through the command, the B2C E2E (screenshot `m3-b2c-file-waiver`).
- **The chain fixture in the card's order.** Its rows follow `public.account_calc_card` (`effective_from desc, version
  desc`), checked by the vitest and, in order, by the integration test; a case with a file's versions scheduled out of
  date order.
- **A waiver keeping legal interest.** Golden `pack-claim-policy-waiver-keeps-legal-interest` (488,84 €) in the notice
  fixture.
- **The loader's claim policies through the database.** A waiver recorded through its command, another portfolio's
  policy, versions inserted later-dated first.
- **The rebase block's count.** 35 cases, `SIGNOFF.yaml` apart.

### Review round 8 (2026-12-14, finished 2026-12-20; ADR-0015 « M3b-2 « B2C pack » review round 8 »)

- **A waiver from origin is no version of its own (medium).** Stored from its scope's first day with a higher number,
  it was the version in force at our start, so its own `from_legal_start` gave a version 1 `from_servicing_start` the
  days before our start (488,84 € instead of 487,49 €); and a version dated after its day kept its own
  `from_legal_start` though the waiver said `from_servicing_start`. `rules.claims` and the form's `claimPolicyApplied`
  (now `apps/web/src/lib/calc/claim-policy.ts`, re-exported by `card.ts`) never put a waiver from origin in force: it
  lowers every version it reaches, its components and, unless it says `from_legal_start` too, the days before our
  start. `set_claim_policy` is unchanged (no migration). Goldens `pack-claim-policy-waiver-never-raises-before-start`,
  `-lowers-before-start`, `-keeps-before-start`; unit tests; two Hypothesis properties (« never raises any day »); the
  notice and chain fixtures; a seeded search on the form; a DB test through the command (three shapes).
- **One rule for « in force », by day, on both pages (medium).** The client's « Accessoires réclamés » (`policyState`)
  read the latest recorded version whose start had come, the engine and the dossier's card the version from the latest
  day: `policyState` is now `claimPolicyInForce` on the mandate's rows. Both pages list every scheduled version that
  will be in force (review round 9: not one cancelled by a version from its day) in the order they take over (each on
  its own « À partir du » line). A vitest compares the two pages on the same rows; the
  chain fixture's mandate cases (probes P-b, P-b2) go through the database to the loader and `rules.claims`; the B2B
  E2E checks two scheduled versions on the card (screenshot `m3-file-terms`).
- **Two waivers reaching one version.** Golden `pack-claim-policy-two-waivers` (480,00 €); vitest P-e, P-f and a case
  across scopes; a `rules.claims` test with the portfolio's and the file's waivers not nested; the chain fixture's
  `two-waivers-across-scopes`.
- **A waiver from a date through the loader.** The chain fixture's `waiver-from-a-date`; the integration test compares
  each loaded version's scope, waiver and `pre_cutoff` with its row.
- **A broader scope's version is lowered whenever it was recorded.** The docs (CALCULATION_RULES « Claimed days »,
  design §5.2, `waived_by`, `waivedBy`) and founder question 6 say so; the chain fixture's
  `broader-version-recorded-after-the-waiver` pins it.
- **Found while fixing: a waiver never sets its scope's first day.** The form's seeded searches drew a two-way choice
  as 0 almost always (`seed * 1103515245` overflowing a double); with exact 31-bit draws they found a waiver from origin
  alone in its scope (a row written by hand: the command refuses it) dropping a broader version from the chain. The
  loader (`engine_db._policies`) and the form (`claimPolicyChain`) take a scope's first day from its versions only;
  the chain fixture's `waiver-alone-sets-no-cutoff` (through the database too) and the property « any waiver never
  raises » through the chain pin it.

### Review round 9 (2026-12-20; ADR-0015 « M3b-2 « B2C pack » review round 9 »)

- **A scheduled version cancelled from its day is not listed (medium).** Founder question 7 cancels a scheduled version
  by recording one from its day; both stayed in `claimPolicyInForce`'s list to come, so both pages showed two « À
  partir du 01/03/2027 » blocks where the engine reads only the higher number. `claimPolicyInForce` (so `policyState`)
  keeps only the versions that will be in force on some day. Vitest on both functions and both rendered pages; the
  two pages' seeded comparison draws shared days and checks each version to come is the one in force on its day.
- **Each removal cites its own waivers (medium).** `claimPolicyApplied` keeps `waiver_clause_refs` (the waivers that
  removed a listed component) and `before_start_clause_refs` (those that removed the days before our start); the card
  (`policyWords`) and the client's page (`policyInWords`) print each after its own phrase.
- **The client's page rendered.** `accessories-section.test.ts` renders `MandateAccessories` with two scheduled
  versions (mutant MW1), a cancelled one and the two kinds of removal.
- **A waiver's components removed before our start too.** Golden `pack-claim-policy-waiver-removes-before-start`
  (480,00 €; mutant MP7 481,34 €) in `NOTICE_CASES` and the notice fixture, a `rules.claims` unit test and an exact
  Hypothesis property (a waiver reaching every version: each day claimed exactly as without it, within what the waiver
  claims and, before our start, only if it says `from_legal_start`).
- **A waiver from a date as its scope's first version.** The chain fixture's `waiver-from-a-date-first-version`, on the
  form and through the database (mutants MW17 and D3).
- **Mutant M2's excess on the two-waiver case.** 5,55 and 3,29 (488,84 €) in the golden comment, the ADR's round-8 line
  and `card.test.ts`, as the engine's mirror of M2 gives them on this code.
- **R124-3 1° cut « […] ».** CPCE-03, `accessories-section.tsx` and `accessories.ts`; the quote guard reads CPCE-03 and
  the slice's claim-policy pages.

### Review round 10 (2026-12-21; ADR-0015 « M3b-2 « B2C pack » review round 10 »)

- **The days before our start said once, from the version at our start (medium).** « Conditions » printed each listed
  version's own « avant la reprise » choice, where the engine and the fact form read those days from the version in
  force at the file's servicing start only. The card now says them on their own line, `calc-policy-before` (`card.ts`
  `beforeStart`, `beforeStartWords`; `claim-policy.ts` `inForceOn`, shared with `claimRuns`), and a version's line
  never does; the client's page says a version's choice concerns the files taken over while it is in force (its lines
  and its form's label). Vitest: the rendered « Conditions » (golden `pack-claim-policy-at-start`'s rows, a version
  scheduled after the boarding, the reverse, each reason), `beforeStart` held to the form's runs on the day before our
  start (notice cases, chain cases, 400 seeded chains), the client's lines and label; E2E on both invoice packs and the
  mandate's page.
- **O7's rows rendered.** A waiver that removed every component and the days before our start: the version's line and
  the new line, with and without the pack's `pre_cutoff`.
- **The version at our start's components, pinned.** Golden `pack-claim-policy-at-start-other-components` (484,32 €;
  mutant E-g 485,66 €) in `NOTICE_CASES` and the notice fixture, and a `rules.claims` unit test both ways (E-g; its form
  mirror O21).

### Review round 11 (2026-12-21; ADR-0015 « M3b-2 « B2C pack » review round 11 »)

- **« Avant la date de reprise » names only what the file's pack computes (medium).** The line listed every component
  the version at our start claims from its legal start, computed or not: on golden
  `pack-claim-policy-at-start-other-components` « pénalités de retard, depuis leur point de départ légal » where the
  engine counts nothing before our start (the B2C pack computes legal interest only), on a mixed mandate the €40 on a
  consumer's file and legal interest on a B2B file. `public.account_calc_card`'s `pack` gains `components`
  (`private.rule_pack_components`, migration `20261210090000` edited in place, this slice's: each stream's and charge's
  component and capitalised interest when the pack capitalises, read from the version's content as the replay reads
  it); `beforeStart` keeps only those; when the version claims none of them the line says « seuls les montants déclarés
  par le cédant (ce barème ne calcule aucun des accessoires réclamés avant elle : mandat, art. X) ». The version's own
  line keeps the mandate's list. The components are committed for the card (`pack-components.fixture.json`, written
  by `test_card_wiring` from the packs and held to every golden case on a committed pack; the card's DB test and pgTAP
  053 give the same lists). Vitest: a table (the golden's rows, B2B cases, a mixed mandate on both invoice packs, the
  €40 billed on a consumer's file) and the cross-check with the form's runs, the pack's components drawn too.
- **The form's pack, read (low, V09).** A vitest replaces `FactForm` and reads the `pack` it receives: every claim-policy
  version (the one scheduled after today too), the seller's billing and the pack's components.
- **The docs quote a real card (low).** CALCULATION_RULES quotes the before-start line with its clause (« (non réclamés
  avant elle : mandat, art. 4.2) »): the clause is never null (`claim_policy.mandate_clause_ref text not null`), and the
  docs guard's fixture now has one.

### Review round 12 (2026-12-27; ADR-0015 « M3b-2 « B2C pack » review round 12 »)

- **« Avant la date de reprise » names what a waiver removed (low).** When the version in force at our start still claims
  a component from its legal start, a component the file's pack computes that a waiver from origin removed was left
  unsaid: on a B2C file whose waiver (art. 4.9) left the penalties only, the line cited art. 4.2 alone. `beforeStart`
  reads that version on the components the pack computes and gives what the waivers removed (`waived`,
  `waived_clause_refs`); the line ends with it in the version line's words (`waivedWords`), whether the rest is counted,
  billed by the seller or not computed by the pack: « […] ; non réclamés depuis l'origine (renonciation, mandat, art.
  4.9) : intérêts au taux légal. » Vitest: eight rows of the rendered table, the cross-check with the form's runs (three
  components, 800 seeded chains), the docs guard.
- **The client's page, nothing claimed (found while fixing).** A mandate version claiming nothing, or emptied by a waiver
  from origin, but saying `from_legal_start`, read « factures professionnelles, calculés depuis leur point de départ
  légal »: it now reads « seuls les montants déclarés par le cédant. » (`accessories.ts` `policyInWords`).
- **The form's pack, every row (low, O20, O23).** `calc-cards-form.test.ts` gives the form a waiver from a date, the
  portfolio's and the file's versions and a waiver from origin, each deciding the notice's effect, then every kind of row
  and the pack's `pre_cutoff`; the same gap on « Conditions » pinned in `calc-cards.test.ts`.
- **Round 11's results recorded (low).** Its SQL mutants in the ADR's block (11 of 13 killed, two equivalent), its final
  runs in the commit message.

### Review round 13 (2026-12-27; ADR-0015 « M3b-2 « B2C pack » review round 13 »)

- **The client's page says before the start only what each pack computes (medium).** A mandate version claiming from the
  legal start read « factures professionnelles, calculés depuis leur point de départ légal […] ; factures de
  particuliers, seulement depuis une mise en demeure prouvée » whatever it claimed; the B2B pack computes the penalties
  and the €40 only, the B2C pack legal interest only. `accessories.ts` `beforeStartByKind` names, for each kind of
  invoice, the claimed components its pack computes, then « pour toute autre créance, dont les prêts, seuls les montants
  déclarés par le cédant »; none of them: that sentence alone. The form's « Oui » (« […] les accessoires réclamés que le
  barème du dossier calcule ») has a help from the same function. Vitest: the finding's three cases and three more, each
  component alone and 600 seeded chains against the dossier's card (`beforeStart`) on both packs' components
  (`pack-components.fixture.json`); the E2E reads the form's help with the database's labels.
- **A waiver from origin that keeps components (low, M15).** Three mandates whose waiver leaves some components from
  their legal start: the line keeps those, and the waiver's own line names the others.
- **The golden's comment (low).** `pack-claim-policy-at-start-other-components` quotes the line the card prints; the
  vitest that renders its rows holds the quote to them.

### On the follow-up's final head (2026-12-28; ADR-0015 « M3b-2 « B2C pack »: on the follow-up's final head »)

- **What left the slice.** The M3b-1 follow-up `76d82c6` now holds the job's chunk read (`20261209090200`, pgTAP `053c`),
  `046c`'s clock, the client page's `beforeStartByKind` with its form, the days before our start said once on
  « Conditions », the file page that reloads itself until a matched payment is allocated, and the E2E waits. This slice
  adds the consumers' row to the client page, a consumer's cases to `before-start.fixture.json` and its tests. Its
  migrations: `20261210080000`, `20261210090000`.
- **One reading of the days before our start.** Both sides had one on the card; this slice's stays (`beforeStart`,
  `beforeStartWords`, from `pack.components` and `claim-policy.ts`), the follow-up's list by kind of pack goes, its
  written cases hold the words that stay.
- **Same behaviour.** `worker/src`, the pack, the scripts and the two migrations change the same lines as `fcedeb8`; its
  own tests on the new code fail only where they expect the follow-up's old words and days of a payment read at its
  booking date (B2B cases; its review rounds 6 to 13).
- **V4, V5, V6, X9 (low, round 13's verifier).** The form's test reads each option's value with its text, the default
  and the help whatever version is in force; the client page's reason of a waiver of the days before our start is
  pinned when no pack computes what is claimed. Each mutant is killed, V7 (« Oui » by default) too.
- **Runs.** Fresh `supabase db reset`, then on the final code: every pgTAP file (64 files, 3,775 tests, pass), the
  generated types unchanged, the `db` job's integration step (468 passed); unit tests as CI (2,474 passed, 7 expected
  failures, 1 failed: `test_vat_pack_review_tripwire`, by design, the VAT review is due); the value-date properties at
  3,000 examples with two random seeds (1712447208, 2411912750; the second stopped one property when
  `docs/COMPLIANCE.md`, which the pack's loader reads, was being saved: that property run again with the same seed on
  a copy of the commit, passes); golden run (77 cases, 0 gaps); `make eval` (mapping 182 of 182, reconciliation 96.00
  %, no wrong match); vitest (950 passed); the E2E suite, desktop and mobile (88 passed); the 50,000-file nightly 48.8
  s and the 50,000-line statement import 60.6 s, load average 7.5 to 8.2 (`docs/benchmarks/engine.md`).

### Second step: on `7fd4cb9`, once the follow-up's verifier was answered (2026-12-28; the same ADR block)

- **What left the slice.** The follow-up now holds the claim policy as review rounds 7 to 12 settled it: `facts.py`,
  `rules.py`'s waivers, `engine_db._policies`, `claim-policy.ts`, `claim-policy-chain.fixture.json`, the page's version
  lines, and their tests. This slice keeps the pack, its validators, the card's migration and lines, the fact form, and
  the B2C cases.
- **One correction from it.** A portfolio's or a mandate's waiver from origin is read whatever its day; this slice's
  loader, card and form dropped it from the file's own first day on. The form reads the corrected chain through
  `claimRuns`; its sentence is held for a waiver at each scope, dated before, on and after the file's own version, and
  for a version recorded after a scheduled one but dated before it. 20 000 random files against the loader and
  `rules.claims`: none differs (293 before).
- **Tests held in one place.** `card.test.ts`: the follow-up's cases on the claim policy read the form's `claimRuns`
  instead of a reading written in the test, so this slice's copies of them are gone; what stays is the form's
  sentences, the two new chain cases included.
- **Two waivers on a consumer's file.** Three cases more in `before-start.fixture.json`, their words on the card and on
  the client page, held to the loader and the engine by `test_card_wiring`.
- **Same behaviour.** Every line this slice changes in the worker, the pack, the scripts, `supabase/` and the web app's
  product code is one it already changed on `76d82c6`. `fcedeb8`'s own tests on the new code fail where they did there
  and nowhere else (worker 22, vitest 2 of 110, integration 7 of 67: B2B payments read at their booking date), beside
  the follow-up's own `test_engine_value_date.py` of the time, which calls a parameter `replay` no longer has; no B2C
  figure, note or sentence changed.
- **Runs.** On the final code, after a fresh `supabase db reset`: every pgTAP file (64 files, 3,775 tests, pass), the
  generated types unchanged, the `db` job's integration step (475 passed); unit tests as CI (2,497 passed, 7 expected
  failures, 1 failed: `test_vat_pack_review_tripwire`, by design, the VAT review is due); the value-date properties at
  3,000 examples with two random seeds (444770975 and 784782812, 11 passed each); golden run (81 cases, 0 gaps); `make
  eval` (mapping 182 of 182, reconciliation 96.00 %, no wrong match); vitest (974 passed); the E2E suite, desktop and
  mobile (88 passed; no page changed since the first step, so its screenshots stay); the 50,000-file nightly 25.3 s of
  300 s, load average 4.2 to 4.8 (`docs/benchmarks/engine.md`).

### Its verifier's finding (2026-12-28; the same ADR block)

- **A version to come citing several waivers (low, in tests).** The page cites them all; no test read a line « À
  partir du […] » of « Conditions » with two, so a line citing the first one only passed. The follow-up's tests of its fourth and
  fifth rounds are taken as they are at its head `37af359`, with this slice's beside them: `calc-cards-policy.test.ts`,
  `calc-cards-before-start.test.ts` and nine cases of its fixture (44 in all), `accessories-section.test.ts`. No product
  code, no migration.
- **Mutants.** 48 in the clauses cited on the file's card and the client page: 33 failed a test on `a84b653`, all 48 do
  now, the finding's twice.
- **Runs.** Unit tests as CI (2,506 passed, 7 expected failures, 1 failed: `test_vat_pack_review_tripwire`, by design);
  golden run (81 cases, 0 gaps) and check; rule packs check; `make rates` and `make rule-packs` change no migration; both
  evals; ruff, mypy, eslint, tsc; vitest (987 passed); migration order. Not run again, as only tests and docs changed,
  none of them a database or E2E test: pgTAP, the types, the integration step, the E2E suite and the 50k runs (above).

### Third step: on `5070155`, after the follow-up's last rounds (2026-12-28; the same ADR block)

- **What moved.** The follow-up's verifier's rounds four to seven: tests and texts only. Conflicts in three test files
  and the ADR; the follow-up's versions stay, this slice's consumer cases beside them.
- **Each version's own days before our start, for consumers too (low, in tests).** `accessories-section.test.ts`: four
  versions (legal interest, the penalties, none before our start, both), each one's line read in force and to come. The
  words on a version's line were read before by the function's tests and in the form's help, never on the page.
- **What the tests had before (low, in texts).** The finding above said that no test had two waivers on such a line; one
  rendered it (`calc-cards-form.test.ts`) without reading it. The same check on review rounds 1 to 6's sentences (« no
  test held », « no case had »), each against the tests of the head it describes: they stand.
- **Mutants.** Six on the consumers' or business words of a version's line on the page: five passed every test before, all
  six fail one now. The follow-up's 82 on a version's line (its §25) and the 48 of the step above, planted again on this
  head: all killed.
- **Runs.** After a fresh `supabase db reset`: every pgTAP file (64 files, 3,775 tests, pass), the generated types
  unchanged, the `db` job's integration step (475 passed), with the follow-up's rewritten reads tests; unit tests as CI
  (2,506 passed, 7 expected failures, 1 failed: `test_vat_pack_review_tripwire`, by design); golden run (81 cases, 0 gaps)
  and check; rule packs check; `make rates` and `make rule-packs` change no migration; both evals; ruff, mypy, eslint,
  tsc; vitest (988 passed); migration order. Not run again: the E2E suite, the value-date properties at 3,000 examples and
  the 50k runs (no page, engine, timed path or E2E test changed since the second step).

### The follow-up's last words: `5b75f60` (2026-12-28; the same ADR block)

- **What was wrong (low, in texts; the third step's verifier).** This plan, PROGRESS, the ADR and the commit message called
  `5070155` the follow-up's final head. It is `5b75f60`, which narrowed once more what the ADR, PROGRESS, its own plan
  (§23, §26) and one comment of `accessories-section.test.ts` say the tests had before its fourth and seventh rounds. This
  branch had the older words.
- **Checked on the heads they describe.** `7fd4cb9`: the lines the tests make the client page print, logged: two name a
  waiver from origin, art. 9 and art. 8, in one test; none cites two. A page printing only the first clause of a line passes
  every test there. `37af359`: of the 66 changes that give one version what another says, 60 fail a test; the six left
  give a version another's choice of the days before our start on the client page.
- **What changed.** The follow-up's words, as they are on `5b75f60`, and this commit's parent, now `5b75f60`: the two heads
  differ by those words only, so the move met no conflict.
- **Runs.** Unit tests as CI (2,506 passed, 7 expected failures, 1 failed: `test_vat_pack_review_tripwire`, by design);
  golden run (81 cases, 0 gaps) and check; rule packs check; `make rates` and `make rule-packs` change no migration; both
  evals; ruff, mypy, eslint, tsc; vitest (988 passed); migration order. Not run again, as only docs and a test's comment
  changed: pgTAP, the types, the integration step (third step), the E2E suite, the value-date properties at 3,000 examples
  and the 50k runs (second step).
