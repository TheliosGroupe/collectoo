# M3b-3 « schedules + professional loan » — plan (ROADMAP M3-07, M3-10)

Design: `docs/design/m3-calculation.md` §2.2 #17, §3.1–§3.3 (professional-loan column), §5.2 (`schedule_line`), §7.4,
§7.6, §8.5–§8.6, §12 example 2, §14, §17 row M3b-3, §19 (OQ-58, OQ-61, OQ-62, OQ-63, OQ-67), §20. ADR-0015 (« Left
open »: event-anchored charges on the first loan only; OQ-101: the professional loan's notice). Base: M3b-2 `c9429fc`
(branch `claude/m3b-2-b2c-pack`, on the M3b-1 follow-up `b0f1a49`, on PR #59's `56a9308`). The rebuild brief's rules
B1–B8 apply; **B2 (notice readings), B3 (money pending), B6 (card) and B7 (the loan fact form) apply here first.**

Acceptance (§17 and the brief): the rebuilt schedule equals example 2's extract to the cent; example 2 to the cent
under both conventions on the committed pack; capitalisation only with a clause, at the anniversary; L622-28 — the
contract rate kept, the margin and capitalisation stopped, liquidation hors calcul; coverage from 2016-10-01; an
outside-coverage loan never blocks the file (EDC-2); every B2 reading and B3 pending state; the card and the fact form
(B6, B7); the migration from `make rule-packs`.

**Nothing is validated by this slice.** The pack lands TO VALIDATE (no `rule_pack_validation` row, `SIGNOFF.yaml`
unsigned): every figure reads « Calcul indicatif — barème à valider », never a balance owed. No ledger write.

> **As built, review round 1 (2026-12-13; ADR-0015 « M3b-3 « schedules + professional loan » review round 1 », one
> line per finding).** 37 findings, all fixed, tests first (each seen failing on `e145e0f`), each fix's mutant
> re-planted and killed. Against the sections below:
> - §1–§2: the pack is **r2** (`2016-10-01.r2.yaml`, migration `20261211090200`; words and references only, r1's
>   computation): liquidation hors calcul and the late margin not computed after an opening are conservative defaults,
>   « à vérifier », never L622-28's or L641-3's rule — Cass. com. 9 sept. 2026, 25-16.955 (the exception applies in
>   liquidation) and Cass. com. 16 juin 2021, 20-13.989 (it covers contractual late interest), OQ-58, founder questions
>   3 and 28; a notice's last day on a Saturday, a Sunday or a public holiday moves to the next working day (C. proc.
>   civ. 642 by analogy; Cass. 3e civ. 8 mars 2018, 17-11.312; new OQ-109, founder question 27; `engine.calendar`). A
>   loan's own contract date is its issue date: one before 2016-10-01 is hors calcul in a file of later ones.
> - §3: `statutory_constant` pins the prescription's `from`; `late_fallback_condition` (new) keeps the fallback away
>   from the late interest.
> - §4: the import takes the capital lent and checks the first line against it and the recorded terms (migration
>   `20261211090300`); `schedule_missing` says why (`terms_incomplete`, `not_monthly`, `deferral`, `several_loans`).
> - §5.1–§5.2: accelerations decided in date order across loans; a reading counts another loan's acceleration only as
>   the file counted it, never its own (`several_loans_undetermined` when another is undetermined); a delay ended before
>   our start read without our later payments; `due_in` from what the reading posted; a later notice is its own cause
>   (`later_notice`); a file hors calcul from our start reads no acceleration; a later not-justified acceleration says
>   its cause, each named by its date; at most nine probe replays a file a night (each acceleration's since review round 2; `readings_beyond_budget`, founder
>   question 29), a reading stopping at the first disagreement. No late clause: legal interest, a note, no block. The
>   indemnity on the clause's own base within the pack's.
> - §9: the 50k loans' nightly with every file at the budget (two payments pending a file, nine readings) runs in
>   206.4 s, a payment pending on every tenth file in 120.3 s, the B2B nightly in 33.3 s (300 s each;
>   `docs/benchmarks/engine.md` « M3b-3 review round 1 »).
> - §5.3: one note per money (`<state>:<id>`), led by the loan whose undetermined acceleration it may change; a payment
>   désimputé and pending is one input. §7: the settlement's readers are its direct payment's.
> - §6: the card words each bound and the missing schedule as its own sentence, the notice's own delay apart from a
>   later notice's (never « enregistrez-la à une date postérieure »), a move as « désimputé […] puis imputé de nouveau »,
>   the notice option date first (« 15/09/2025 — reçue, délai 8 j »); the fact form checks the chosen notice; fact rows
>   name a voided or the tape's notice; the import names the wrong line; « Classer » asks its own motif; every cut
>   « […] » (`test_quote_cuts.py`).

> **As built, review round 2 (2026-12-13; ADR-0015 « M3b-3 « schedules + professional loan » review round 2 », one
> line per finding).** Seven findings on `d060f11` (two medium, five low), each reproduced by a probe first, all fixed,
> none left open; tests first (each seen failing on `d060f11`, a survivor's test failing under its mutant), each fix's
> mutant re-planted and killed. Against the sections below:
> - §5.2, the budget: nine probe replays **per acceleration** a night (`n > PROBE_BUDGET`, nothing spent): another
>   loan's readings never leave an acceleration uncounted; founder question 29 reworded (§10). Golden `pack-ten-loans`,
>   `pack-two-loans-straddling-transfers`.
> - §5.2, which accelerations end the schedule: one followed by a later acceleration the file decided on its own notice
>   (counted, undetermined or regularised) is superseded and ends nothing — as a counted one after a premature one did;
>   each one neither decided nor superseded (ours not justified, the tape's) ends it at the earliest and is a status of
>   its own, by its date; a reading treats another loan's superseded ones alike (as built in round 2 only when the
>   superseding one was dated before the acceleration read; whatever the order since round 3). Golden
>   `pack-regularised-*-not-justified`
>   (three), `pack-undetermined-earlier-not-justified`, `pack-two-loans-other-superseded`.
> - §5.2, the extension note: the later notice the cause read (`rules.later_notice`), never another loan's notice
>   received the same day (golden `pack-two-loans-notice-extended`).
> - §8, the survivors: goldens for V1, V2, V5, V15; the inputs hash's calendar (V8); the loader's `several_loans` reason
>   and unallocated rest through the database (L8, L9); the keyed-read test plants direct payments and their
>   settlements.
> - §9: the 50k loans' nightly with every file's acceleration at the budget runs in 214.2 s, the B2B nightly in 30.6 s
>   (300 s each; `docs/benchmarks/engine.md` « M3b-3 review round 2 »); no SQL, trigger or migration changed.
> - Docs: OQ-109 quotes the card's sentence (a vitest checks it); the calendar's quote of Cass. 3e civ. 8 mars 2018
>   carries its « […] » (`test_quote_cuts.py` now checks every slice surface against the pack's cuts); PROGRESS's counts
>   restated from this round's final runs.

> **As built, review round 3 (2026-12-13; ADR-0015 « M3b-3 « schedules + professional loan » review round 3 », one
> line per finding).** Seven findings on `76f305a` (three medium, four low), each reproduced by a probe first, all
> fixed, none left open as a finding; tests first (each seen failing on `76f305a`, a survivor's test failing under its
> mutant), each fix's mutant re-planted and killed. Against the sections below:
> - §5.2, supersession: an acceleration is superseded by a later one the file decided on its own notice when dated
>   strictly before it — never by the order of ids; a tape acceleration dated the day of one of ours is that one,
>   recorded with its document (it adds nothing). In another loan's reading the superseded are known from the facts
>   (dated before the loan's last acceleration justified by its notice — corrected at review round 4: not past one the
>   file counts or leaves undetermined), whatever the order in which the readings decide. Golden
>   `pack-two-loans-other-superseded-after`, `-between`, `pack-regularised-same-day-*` (four).
> - §5.2 1, the later notice: one received the same day as the acceleration's notice is read as later (no text read
>   decides; the conservative default, OQ-106, founder question 31); of several, the one whose delay ends last is
>   named, then the one needing no extension, then the one received last. Golden `pack-later-notice-same-day`,
>   `pack-later-notices-latest-day`.
> - §6, the card: a seller's acceleration superseded is said (`tape_acceleration_superseded`, « à vérifier (question
>   ouverte OQ-106) », founder question 30); the later notice is « une autre mise en demeure, reçue le […], au plus tôt le
>   jour de celle sur laquelle repose la déchéance », never « postérieure ».
> - §8, the survivors: X05 (the hors-calcul day itself), X16 (golden `pack-two-loans-same-day-before-start`), X17 (no
>   extension note for a notice never read); the round's card mutant dropping the new note from `card.ts`'s
>   `NOTE_CODES` (`test_card_wiring`: every note a golden case or the card's fixture writes is listed there); ADR-0015
>   round 2's V4 and V11 « appear equivalent (not re-checked) ».
> - §9: no SQL, trigger, migration or read changed; the probe replays are unchanged (every cause is now computed before
>   the readings, a pure check of the notices).

> **As built, review round 4 (2026-12-14; ADR-0015 « M3b-3 « schedules + professional loan » review round 4 », one
> line per finding).** Three findings on `7f61f42` (two medium — one a regression of round 3's supersession, one
> pre-existing — and one low), each reproduced by a probe first, all fixed, none left open; tests first (each fix's
> seen failing on `7f61f42`, a survivor's failing under its mutant), each fix's mutant re-planted and killed. Against
> the sections below:
> - §5.2, supersession in another loan's reading: that loan's accelerations dated before its first one justified by
>   its notice dated on or after the reading's day are superseded, else those before its last justified one — never
>   past one the file counts or leaves undetermined (round 3's « last justified » superseded such a one when the
>   reading ran to our start: AA counted at 20 575,75 € although the file's own allocation paid its notice's arrears).
>   Golden `pack-two-loans-before-start-other-final`, `-same-day-before-start-payment` (20 259,37 € each),
>   `pack-two-loans-other-superseded-before` (all justified before the reading's day: the last, 20 779,45 €),
>   `pack-two-loans-other-not-justified-after-regularised` (none after the last justified: 19 690,92 €).
> - §5.2, « in date order »: a loan's accelerations of one day are each read, whatever their ids, and decided
>   together — counted when one is (whichever way the others go, the loan is accelerated that day), else undetermined
>   when one is (each said with what decides it, the money pending by each delay noted on the loan), else each
>   regularised one said; one regularised beside a counted or undetermined one is not said (« le prêt continue selon
>   son tableau » would be false). Golden `pack-same-day-two-notices` (20 961,50 €; 19 628,93 € or 20 961,50 € by the
>   ids on `7f61f42`); `test_one_day_s_accelerations_*` (a property among them).
> - §8, the survivors: Y05 (only an acceleration justified by its notice supersedes: golden
>   `pack-two-loans-other-not-justified-later`), Y07 (a tape acceleration of the day of one of ours resting on no
>   notice is that one: golden `pack-tape-same-day-as-ours-without-notice`), Y12 (the first finding).
> - §9: no SQL, trigger, migration or read changed; each acceleration still reads through nine probe replays at most —
>   a loan's second acceleration of a day, once left unread after a final one, is now read within its own nine.

## 1. The texts (read on LibreJustice on 2026-12-12, in the versions each line encodes)

Every quote is word for word; a cut is « […] ». The pack's quotes are spans of this table (`test_professional_pack`).
The pack applies by contract date from 2016-10-01, so every civil-code article is read in its version from that day;
an opening judgment is after the contract, so L622-28 and L641-3 are read in the versions in force from 2016-10-01.

| Rule | Text (versions read) | Quoted |
|---|---|---|
| contracts before 2016-10-01 keep the old law (no 1343-2 capitalisation for them: hors calcul) | Ord. 2016-131 art. 9 (from 2016-10-01) | « Les dispositions de la présente ordonnance entreront en vigueur le 1er octobre 2016. » · « Les contrats conclus avant cette date demeurent soumis à la loi ancienne, y compris pour leurs effets légaux et pour les dispositions d'ordre public. » |
| interest first; a contract rate only in writing | C. civ. 1343-1 (one version, from 2016-10-01) | « Le paiement partiel s'impute d'abord sur les intérêts. » · « Le taux de l'intérêt conventionnel doit être fixé par écrit. Il est réputé annuel par défaut. » |
| capitalisation only by the contract's clause, interest due for a whole year | C. civ. 1343-2 (one version, from 2016-10-01) | « Les intérêts échus, dus au moins pour une année entière, produisent intérêt si le contrat l'a prévu ou si une décision de justice le précise. » |
| the fallback without a late clause: legal interest from the notice | C. civ. 1231-6 (one version, from 2016-10-01) | « Les dommages et intérêts dus à raison du retard dans le paiement d'une obligation de somme d'argent consistent dans l'intérêt au taux légal, à compter de la mise en demeure. » |
| what puts on notice | C. civ. 1344 (from 2016-10-01) | « Le débiteur est mis en demeure de payer soit par une sommation ou un acte portant interpellation suffisante, soit, si le contrat le prévoit, par la seule exigibilité de l'obligation. » |
| the contractual indemnity: the clause's sum, after a notice | C. civ. 1231-5 al. 1 and 5 (one version, from 2016-10-01) | « Lorsque le contrat stipule que celui qui manquera de l'exécuter paiera une certaine somme à titre de dommages et intérêts, il ne peut être alloué à l'autre partie une somme plus forte ni moindre. » · « Sauf inexécution définitive, la pénalité n'est encourue que lorsque le débiteur est mis en demeure. » |
| the acceleration needs a notice stating a delay, left without effect (OQ-101) | Cass. 1re civ. 3 juin 2015, 14-15.655 (publié; a personal loan, the lender relied on the acceleration by a registered letter of 16 January 2011 without a prior notice; the court of appeal held none was required; **cassation**) | « […] si le contrat de prêt d'une somme d'argent peut prévoir que la défaillance de l'emprunteur non commerçant entraînera la déchéance du terme, celle-ci ne peut, sauf disposition expresse et non équivoque, être déclarée acquise au créancier sans la délivrance d'une mise en demeure restée sans effet, précisant le délai dont dispose le débiteur pour y faire obstacle […] » |
| when a transfer pays within the delay: once credited (B2, B3) | Cass. 1re civ. 23 juin 1993, 91-14.472 (publié; rejet): a life annuity's term unpaid; a commandement of 7 May 1985 gave 30 days under the resolution clause; the delay « expirait le 6 juin 1985 »; the debtors gave their savings bank the transfer order on 5 June; the sum was credited on 11 June to the account of the persons « qui avaient reçu mandat de percevoir cette somme »; the court of appeal held the payment late, and the Cour de cassation **upheld** it | « […] le virement ne vaut paiement que lorsqu'il a été effectivement réalisé par l'inscription de son montant au compte du bénéficiaire ; que la cour d'appel, qui a constaté que la somme due […] n'avait été inscrite que le 11 juin 1985 au crédit du compte […], en a justement déduit que le paiement était tardif et que l'intéressée était fondée à se prévaloir de la clause résolutoire […] » |
| a later notice with a new delay (B2) | CA Angers, ch. A commerciale, 16 juin 2026, RG 21/01605 (a camping-car loan; notice of 11 January 2019, ten days, not regularised; acceleration by the letter of 7 February 2019; a repayment plan agreed and kept; a notice of 9 September 2019 claiming 3 595,79 € of unpaid instalments « sous quinzaine » under threat of acceleration; an action brought on 19 September 2019): the court held that the lender had tacitly waived the 7 February acceleration and that, the fifteen days not having expired on 19 September, no new acceleration was acquired — the claim on the acceleration inadmissible (the loan then resolved by the court on another ground) | « […] la renonciation à un droit, telle qu'une déchéance du terme déjà prononcée, si elle peut être tacite, ne peut résulter que d'actes manifestant sans équivoque la volonté de renoncer ou plutôt de revenir sur cette décision. » · « […] le délai de 15 jours qu'elle lui avait accordé pour régulariser le montant de l'impayé dans son courrier du 9 septembre 2019, reçu au vu de la signature de l'avis de réception, n'était pas expiré, de sorte que les conditions de l'acquisition d'une nouvelle déchéance du terme du prêt n'étaient pas réunies […] » |
| an opening judgment stops interest; a loan of a year or more keeps it (the pack keeps the contract rate on the capital only: the late margin not computed is a conservative default, OQ-58, review round 1); échu interest never capitalised | C. com. L622-28 al. 1 (version from 2016-10-01; the 2014-07-01 → 2016-09-30 version named art. 1154, not encoded: every opening of a covered contract is later) | « Le jugement d'ouverture arrête le cours des intérêts légaux et conventionnels, ainsi que de tous intérêts de retard et majorations, à moins qu'il ne s'agisse des intérêts résultant de contrats de prêt conclus pour une durée égale ou supérieure à un an ou de contrats assortis d'un paiement différé d'un an ou plus. » · « Nonobstant les dispositions de l'article 1343-2 du code civil, les intérêts échus de ces créances ne peuvent produire des intérêts. » |
| liquidation: L622-28's first sentence, its loan exception included (Cass. com. 9 sept. 2026, below); hors calcul from the liquidation is the conservative default (OQ-58; review round 1, LAW-1) | C. com. L641-3 al. 1 (versions 2016-01-01 → 2019-05-23 and from 2019-05-24: the same first sentence, read 2026-12-12 and again 2026-12-13) | « Le jugement qui ouvre la liquidation judiciaire a les mêmes effets que ceux qui sont prévus en cas de sauvegarde par les premier et troisième alinéas du I et par le III de l'article L. 622-7, par les articles L. 622-21 et L. 622-22, par la première phrase de l'article L. 622-28 et par l'article L. 622-30. » |
| the loan exception applies in liquidation (review round 1, LAW-1; OQ-58) | Cass. com. 9 sept. 2026, 25-16.955 (inédit, cassation; read 2026-12-13): a company in redressement then liquidation on 13 March and 8 June 2023; its sole shareholder declared the interest to fall due on advances made under current-account agreements of 11 February and 14 April 2022; the court of appeal admitted it, reading those agreements with a cash-pool agreement of 1 June 2020 as a loan of a year or more; **quashed**, the funds having been paid under the 2020 agreement, which set no repayment term | « Seuls les intérêts résultant d'un contrat de prêt conclu pour une durée égale ou supérieure à un an ou d'un contrat assorti d'un paiement différé d'un an ou plus échappent à la règle de l'arrêt du cours des intérêts édictée par le premier de ces textes et rendue applicable au redressement et à la liquidation judiciaires par les deuxième et troisième. » |
| the loan exception covers the contract's late interest (review round 1, LAW-2; OQ-58) | Cass. com. 16 juin 2021, 20-13.989 (inédit, cassation partielle; read 2026-12-13): a pharmacy in redressement since 4 January 2017; the lender declared the instalments to fall due, late interest at 2,98 % plus three points and a 5 % indemnity on the capital outstanding; the court of appeal refused the late interest, no instalment being unpaid; **quashed** on the late interest | « Il résulte de ces textes que l'exception à la règle de l'arrêt du cours des intérêts, édictée à l'article L. 622-28, alinéa 1er, du code de commerce en faveur de ceux résultant de contrats de prêts conclus pour une durée égale ou supérieure à un an, vise, aux termes même de ce texte, tous intérêts, sans en exclure les intérêts de retard prévus par ces conventions. » |
| a delay ending on a closed day ends on the next working day, by analogy (review round 1, LAW-4; OQ-109) | C. proc. civ. 642 (one version, from 1976-01-01; read 2026-12-13) | « Tout délai expire le dernier jour à vingt-quatre heures. » · « Le délai qui expirerait normalement un samedi, un dimanche ou un jour férié ou chômé est prorogé jusqu'au premier jour ouvrable suivant. » |
| — only for an act or a formality to be done before the delay expires (why it is an analogy, OQ-109) | Cass. 3e civ. 8 mars 2018, 17-11.312 (publié, rejet; read 2026-12-13): a tenant's notice served on 2 April 2013 to leave a commercial lease on 30 September 2013, the first three-year term; held to take effect only on 30 September 2016, the six months' notice not being extended | « […] la prorogation prévue à l'article 642 du code de procédure civile ne s'applique que lorsqu'un acte ou une formalité doit être accompli avant l'expiration d'un délai […] » |
| hors calcul: a judgment | C. civ. 1231-7 al. 1 (one version, from 2016-10-01) | « En toute matière, la condamnation à une indemnité emporte intérêts au taux légal même en l'absence de demande ou de disposition spéciale du jugement. » |
| prescription, five years (a bank, a commerçant, against a professional) | C. com. L110-4 I (version from 2013-06-17) | « I.-Les obligations nées à l'occasion de leur commerce entre commerçants ou entre commerçants et non-commerçants se prescrivent par cinq ans si elles ne sont pas soumises à des prescriptions spéciales plus courtes. » |
| — from when the creditor could act | C. civ. 2224 (from 2008-06-19) | « Les actions personnelles ou mobilières se prescrivent par cinq ans à compter du jour où le titulaire d'un droit a connu ou aurait dû connaître les faits lui permettant de l'exercer. » |
| interruption and its new period | C. civ. 2231, 2240, 2241 al. 1, 2242 (from 2008-06-19) | « L'interruption efface le délai de prescription acquis. Elle fait courir un nouveau délai de même durée que l'ancien. » · « La reconnaissance par le débiteur du droit de celui contre lequel il prescrivait interrompt le délai de prescription. » · « La demande en justice, même en référé, interrompt le délai de prescription ainsi que le délai de forclusion. » · « L'interruption résultant de la demande en justice produit ses effets jusqu'à l'extinction de l'instance. » |

The CA Angers decision holds a waiver on its own facts (a repayment plan kept, the notice claiming only the
instalments, the assignation's first-incident date). The engine does not judge a waiver: a later notice granting a
delay that has not expired on an acceleration's date makes that acceleration **not counted** (claims less), « à
vérifier » (new **OQ-106**; founder question 18).

## 2. The pack: `worker/rule_packs/professional_loan.professional_credit/2016-10-01.r1.yaml`

Design §7.4, as the M3a-2 fixture normalised it, with the references of §1 (cuts « […] », `versions_read`,
`read_on: 2026-12-12`):

- `applies_by: contract_date`, `transitional_ref: ord_2016_131_art_9`, `coverage.contract_date_from: 2016-10-01`
  (earlier: hors calcul `outside_coverage`).
- `inputs`: `contract_rate_percent` required, `rate_type` required and `allowed: [fixed]`, `term_months` required
  (L622-28's year), the late rate or margin, the indemnity, the clause — as the fixture.
- streams: `schedule_interest` (`contractual_interest`, `source: schedule`, `until` the acceleration); `late`
  (`late_interest`, base `[principal, capitalised_interest]`, from the acceleration **with its requirement** `requires:
  {notice_event: formal_notice, with: regularisation_days, expired_before: acceleration}` (Cass. 1re civ. 3 juin 2015,
  OQ-101's conservative default), rate the late rate or the contract rate + the margin, stop at an opening with
  `keep_if: {kinds: [sauvegarde, redressement], loan_term_ge: P1Y}` and `keep_rate` the contract rate (L622-28; the
  margin not computed: a conservative default, « à vérifier », OQ-58)); `legal_fallback` (`legal_interest` from a received notice when no late clause exists, stop at
  an opening).
- charge `indemnity` (`contractual_indemnity`, the clause's percent of principal and échu contract interest, at the
  acceleration, after a notice: 1231-5).
- `capitalisation` (clause, a whole year, `never_after: [collective_proceeding_opened]`; 1343-2, L622-28).
- `allocation`: interest first, `not_yet_due_capital: held_until_acceleration` (§2.2 #17).
- limitation: `P5Y` from `[first_unregularised_incident_computed, acceleration]` — the earlier of the first unpaid
  instalment our replay finds and the acceleration — interrupted by an acknowledgement or a court claim, `ref:
  [l110_4, c_civ_2224, c_civ_2231, c_civ_2240, c_civ_2241, c_civ_2242]`, `basis: [l110_4]` (new **OQ-107**: the start
  for a professional loan's instalments and its accelerated capital; founder question 11).
- `hors_calcul_if`: liquidation (L641-3), a judgment (1231-7).

`make rule-packs` writes `<ts>_rule_pack_professional_loan_professional_credit_20161001_r1.sql`.

## 3. Validators, each with its named error and a failing fixture (`invalid_cases.yaml`), before the pack

| Rule | Error | Fixture (base `professional`) |
|---|---|---|
| a loan pack's acceleration reads a notice with its delay, expired before it (B2; OQ-101) | `acceleration_notice_required` | `r10_professional_acceleration_without_notice` |
| L622-28's loan exception as the pack builds it: a year or more, the contract rate on the capital; sauvegarde and redressement only, without the margin — both conservative defaults (OQ-58; review round 1) | `opening_keep_scope` | `r06_loan_keep_in_liquidation`, `r06_loan_keep_with_the_margin`, `r06_loan_keep_from_two_years` |
| liquidation is hors calcul, the conservative default (L641-3 applies the first sentence, its loan exception included; OQ-58) | `liquidation_hors_calcul` | `r06_loan_liquidation_not_hors_calcul` |
| the fallback without a late clause (C. civ. 1231-6) never runs beside the late interest (review round 1, VAL-1) | `late_fallback_condition` | `r06_loan_fallback_beside_the_late_clause` |
| a loan pack holds the capital not yet due until the acceleration (§2.2 #17) | `not_yet_due_capital` | `r08_professional_capital_not_held` |
| the professional prescription is L110-4's five years, citing it, from the earlier of the first unpaid instalment and the acceleration (OQ-107; review round 1, VAL-1) | `statutory_constant` | `r07_professional_two_years`, `r07_professional_five_years_without_l110_4`, `r07_loan_prescription_from_the_acceleration_only` |
| capitalisation by the clause only, never after an opening, contracts from 2016-10-01 (pins: `capitalisation_forbidden` exists) | `capitalisation_forbidden` | existing `r05_*` fixtures |

## 4. Schedules and instalments (M3-07)

- **Import** (new): `public.import_schedule(p_idempotency_key, p_account_id, p_claim_item_id, p_lines jsonb,
  p_evidence_document_id, p_reason)` (admin, ops manager, aal2; idempotent, compare and set on the file's latest
  version; lock timeout 2 s): ops type or paste the contract's amortisation table, a document of the file as evidence.
  Lines `{seq, due_date, capital_minor, interest_minor, insurance_minor, crd_after_minor}`: seq 1…n without a gap, due
  dates strictly increasing, amounts ≥ 0, `crd_after(k) = crd_after(k−1) − capital(k)` from the first line's capital
  plus its CRD, the last CRD 0; an extract is refused (never completed by a guess). Written as `schedule_line` rows,
  `source = 'imported'`, the file's next `schedule_version`; the latest version of a loan item is its schedule. The
  web: « Tableau d'amortissement » on « Conditions » (source, version, lines due around today) and « Importer le
  tableau » (a document of the file, the lines as text « n ; date ; capital ; intérêts ; assurance ; capital restant
  dû », parsed in `lib/calc/schedule.ts`, amounts in cents through BigInt).
- **Rebuild** (loader): with no imported schedule, a loan whose terms give `principal_minor` (new terms-1 key, « capital
  emprunté »), `contract_rate_percent`, `term_months` and `first_due_date`, monthly and without a deferral, gets the
  schedule `engine.schedule.rebuild` computes (French constant instalments, exact rationals, half-up per period, the
  last adjusted). A recorded `instalment_minor` that differs from the rebuilt instalment blocks the loan
  (`schedule_mismatch`): never a guess. A rebuilt schedule is a pure function of the terms, computed at each replay,
  never stored (a stored copy could disagree with the terms it came from); `source = 'rebuilt'` stays for a later bulk
  materialisation. Example 2's rebuild equals its extract to the cent (#38: 7 145 / 85 390 / 1 956 047; #39: 6 846 /
  85 689 / 1 870 358 cents): test first.
- **No schedule** for a loan of a pack with a schedule stream: `blocked: schedule_missing` (the capital not yet due
  cannot be told from the arrears; never a guess).
- **Instalments** (founder question 10): the schedule's instalments are read per loan, each day due or not yet due;
  the waterfall's slots are unchanged (M2b, on the loan item: interest first, then the due capital); **the capital not
  yet due is held** until an effective acceleration (§2.2 #17, the pack's `not_yet_due_capital:
  held_until_acceleration`), shown on the card (note `not_yet_due_capital`: « dont capital non échu […] retenu jusqu'à la
  déchéance du terme »).

## 5. Engine

### 5.1 Per loan, covered items only (EDC-2; the M3a-4 limit)
`_Run` computes coverage **before** the loans; `_loans` iterates only the covered loan items, so an outside-coverage
loan's acceleration (blocked or not) never blocks the file. Event-anchored charges (the contractual indemnity) are
computed **per loan**, on each loan's own acceleration (ADR-0015 « Left open », M3a-4: the first loan only).

### 5.2 Notice readings (brief B2; `engine.readings`, pure)
An acceleration of a pack whose acceleration `requires` a notice is decided once per loan, in date order of its
recorded accelerations (the seller's tape never counts: `acceleration_missing`); a loan's accelerations of one day are
each read, whatever their ids, and decided together — counted when one is, else undetermined when one is, else each
regularised (review round 4):

1. **The notice** (`rules.acceleration_cause`): the acceleration names it (`no_notice`); a live notice of the file
   (`notice_not_found`); recorded, not the tape's (`notice_from_tape`); of this loan (`other_loan`); received
   (`no_receipt`: a notice without a recorded receipt starts no delay); with a delay (`notice_without_delay`), not 0
   (`notice_delay_zero`); expired before the acceleration (`delay_not_expired:<received>:<last day>`, the last day the
   receipt + the delay). **A later notice** of the loan (received after it, with a delay) whose delay has not expired
   on the acceleration's date — received after the acceleration included — defeats it the same way, with the later
   notice's dates (CA Angers, §1; founder question 18). A notice dated after the acceleration never justifies it: the
   database refuses to record one (§7), the engine finds its delay unexpired.
2. **Left without effect** (Cass. 1re civ. 3 juin 2015 « restée sans effet »): the arrears due at the notice's receipt
   `r` (the capital due and the contract interest échu, from the replay) are unpaid at the end of the delay's last day
   `L`: `arrears(L) − due_in(r, L] > 0` (instalments falling due inside the delay are not the notice's; founder
   question 7). A partial payment does not regularise.
3. **Readings.** Each input the file does not date is read both ways, and each reading is replayed from the file's
   own dates (a probe replay of the file through `L`, its accelerations judged by their notice only):
   - a bank payment whose two dates straddle `L` (`min ≤ L < max`): at its earlier and at its later date (Cass. 1re
     civ. 23 juin 1993: a transfer pays once credited; which bank date that is, OQ-62);
   - money pending (§5.3) dated by `L`: rejected, or allocated at each of its dates;
   - a payment taken back (désimputé) with its day by `L`: never allocated, or allocated at its day;
   - a notice received before our servicing start whose delay ends before it: the seller's payments in the delay are
     not in the file: counted only when the opening at our start still shows the claimed arrears unpaid
     (`arrears(start) − due_in(r, start] + our payments dated in (L, start] > 0`), else undetermined
     (`before_servicing_start:<L>`); a payment before our start is read at its own date, never as paid on our start.
   An outcome is stated only when **every reading** gives it: all unpaid → the acceleration **counts**; all paid → it
   does not (note `acceleration_regularised`, the file computed without it, « à vérifier »); otherwise
   `blocked: acceleration_undetermined`, its detail the tokens of what decides (`payment_date:<booking>:<value>`,
   `payment_pending:<date>:<state>`, `payment_taken_back:<date>`, `before_servicing_start:<L>`).
4. **Bounds (claims less):** more than three uncertain payments within one delay → not counted,
   `acceleration_undetermined` `payments_beyond_three:<n>` (founder question 26); a payment moved between loans
   (désimputé then allocated again) more than three times → `payment_moves_beyond_three:<date>`; each move is noted with
   its dates (`payment_moved`). **Several loans in the file** (founder questions 14 and 24): a payment taken back
   within a delay → `several_loans_taken_back`; money pending dated by a delay's last day →
   `several_loans_pending` — undetermined, never split between loans by a guess.

Statuses: `acceleration_not_justified` (detail: the cause), `acceleration_undetermined` (detail: the tokens),
`acceleration_missing` (tape only), each `blocked` on the loan's acceleration-anchored components (the late interest,
the indemnity) as today; `acceleration_regularised` is a note. Packs without `requires` (the M3a-2 fixtures) keep
their behaviour.

### 5.3 Money pending (brief B3; `Facts.pending`, `PendingMoney`)
Money linked to the file but not yet allocated is an input, read **only for packs whose acceleration reads a notice**
(the invoice packs read none: their cards say so, founder question 21 b):
- `payment` `matched` or `partially_allocated` on the file (its unallocated part; not the review reason
  `overpayment`); `unmatched` with this file among its candidates; the unallocated rest of a payment held on another
  file of the same debtor (a borrower or co-borrower of both, same client and currency);
- `direct_payment` `requested`; `refused` at booking (founder question 23) **until ops settle it**: « Classer »
  once the client confirms it was not received, or once the same payment was recorded again and booked (new
  `public.direct_payment_settlement`, §7: one row, one command, no rule guessing which later payment is the same
  one) — so a refused direct payment never keeps an acceleration undetermined for ever;
- read as rejected, never pending: `refund_pending`, `refunded`, `returned` (and `allocated`).
Each is read at both its booking and value dates (§5.2). A note `payment_pending` per pending money (date, state): the
money is in no figure.

### 5.4 Loader (`engine_db`)
- `_schedule`: the latest version per loan item (`schedule_line`, keyed by the files), else the rebuild (§4).
- `_pending`: **one keyed read per batch** (the payments by `account_id = any(…)`, their candidates by
  `payment_match_candidate_account_idx`, the other files of the same debtor through `account_party`, the direct
  payments by `direct_payment_account_idx`, their settlements by primary key) — only for files of the pending-reading
  packs (`professional_loan.*`, `consumer_instalment_loan.*`).
- the cash events carry their payment, both bank dates and a désimputation's Paris date (`CashEvent.payment_id`,
  `booking`, `value`, `undone_on`).

## 6. The summary, the card and the fact form (French; B6, B7)

- **Reasons** (`card.ts`): `acceleration_not_justified` worded **per cause, as what ops should do**: « Déchéance du
  terme (P-1) non retenue : aucune mise en demeure préalable n'est rattachée ; corrigez-la et rattachez la mise en
  demeure restée sans effet. », … `delay_not_expired:<received>:<last day>` « […] : la mise en demeure reçue le 15/09/2025
  laissait jusqu'au 23/09/2025 ; une déchéance n'est retenue qu'après ce jour. »; the same wording on consumer loans
  (M3b-4); `acceleration_undetermined` worded per token (each payment with its dates and state); `schedule_missing`,
  `schedule_mismatch`. Each sentence once whatever the number of components (`cardLines`).
- **Notes**: `acceleration_regularised` (« […] réglé dans le délai de la mise en demeure : déchéance non retenue, à
  vérifier »), `payment_pending` (one sentence counting every pending money, refused direct payments included: «
  chacun des paiements non imputés […] n'entre dans aucun montant »), `payment_moved` (« paiement du […] désimputé le […] puis imputé de nouveau », review round 1, UI-8),
  `not_yet_due_capital`, `term_false` (a term recorded « non », separate from `term_missing`, B6). The invoice packs'
  cards: « Les paiements non encore imputés ne sont pas lus pour ce barème. » (founder question 21 b).
- **Fact form on a loan pack (B7)**: « Mise en demeure préalable » required, first option « Choisissez… » (value ""),
  only the file's live, non-tape notices dated on or before the chosen acceleration date (re-filtered when the date
  changes), each « reçue le 15/09/2025, délai de 8 jours » or « envoyée le 12/09/2025 (réception non enregistrée),
  délai de 8 jours », plus « Aucune — la déchéance ne sera pas comptée »; a notice's « Délai de régularisation
  (jours) », `type=number`, 0–365, labelled as needed for a déchéance du terme; the effect says without a delay no
  acceleration can be counted. Fact rows show a notice's delay and the notice an acceleration rests on.
- **« Conditions »**: the schedule (source, version, next instalments) and its import; a refused direct payment's «
  Classer : non reçu par le client » (§7).
- The wiring test (`test_card_wiring`) covers every new code; a mutant (a code worded on one side only) fails it.

## 7. Database (`20261211090000_professional_loan.sql`, after M3b-2's `20261210090000`; the pack's generated migration)

- terms-1 gains `principal_minor` (`private.contract_terms_ok` redefined whole; the Python twin `engine.terms`; the
  parity test).
- `public.import_schedule` (§4); `schedule_line`'s dirty trigger (its file).
- The acceleration guard (`private.account_event_guard`, redefined whole): a named notice that is not a live notice of
  the file keeps its message; one **dated after the acceleration** is refused with its own French message « déchéance
  du terme : la mise en demeure choisie est postérieure à la déchéance ; une mise en demeure postérieure ne la justifie
  jamais » (`check_violation`); the web maps it (`fact_notice_after_acceleration`).
- `public.direct_payment_settlement` (one row per refused direct payment ops classify; append-only ALWAYS, RLS by
  portfolio, the change log) and `public.settle_refused_direct_payment(p_idempotency_key, p_direct_payment_id,
  p_reason)` (admin, ops manager, aal2; only a refused one, once).
- **Dirty marking (B3, B5)**: statement-level triggers on `payment` (insert; update joining the transition tables'
  old and new rows **with `enable_nestloop = off`**, marking only when the status, the file, the amounts or the dates
  change), `payment_match_candidate` (insert, delete), `direct_payment` (insert, update), `direct_payment_settlement`
  and `schedule_line` (insert): each marks the files of the pending-reading packs (the payment's file, its candidates,
  the other files of the same debtor). The keyed marking helper `private.engine_mark_pending_files(uuid[])` runs with
  nested loops on (index lookups by array). pgTAP pins every setting.
- `public.account_calc_card` (redefined whole): `schedule` (per loan: version, source, lines), `pending` (the refused,
  unsettled direct payments ops can classify), unchanged otherwise.
- pgTAP `054_professional_loan.sql`: RLS and tenant isolation (`direct_payment_settlement`, `schedule_line` written by
  the import), the commands at aal2 (idempotent, compare and set, evidence of the file), the line checks, the guard's
  French message, the triggers' marks and their planner settings, the card's new keys.

## 8. Tests first (each seen failing for its reason)

- Validators: the fixtures of §3. `test_professional_pack`: loads, the migration unchanged, quotes from §1, read on
  2026-12-12, TO VALIDATE, the golden cases on it.
- Golden `professional_loan/pack-*` on the committed pack: `pack-example-2.d1` (22 143,22 €), `pack-example-2.as-written`
  (22 147,37 €), `pack-schedule-rebuild` (the extract to the cent), `pack-capitalisation-without-clause`,
  `pack-l622-28-redressement` (the contract rate kept, the margin and capitalisation stopped),
  `pack-l622-28-liquidation` (hors calcul), `pack-outside-coverage` (2016-09-30), `pack-notice-*` (every cause of
  §5.2 1), `pack-later-notice`, `pack-regularised`, `pack-partial-payment`, `pack-payment-date-straddles`,
  `pack-pending-*` (matched, candidate, other file, requested and refused direct payment, settled), `pack-taken-back`,
  `pack-moves-beyond-three`, `pack-beyond-three-payments`, `pack-two-loans-*`, `pack-notice-before-start`,
  `pack-outside-coverage-loan` (EDC-2).
- Properties (Hypothesis; oracles keep duplicates): the outcome is invariant under input order; adding a reading never
  turns « undetermined » into « counted »; every reading of a counted acceleration is unpaid (brute-force oracle over
  the subsets); a pending payment rejected or allocated after `L` never changes the outcome; the rebuilt schedule
  adds up (property 19).
- pgTAP §7; DB path (example 2 boarded as a professional file, its schedule imported, its notice and acceleration
  recorded: = `pack-example-2.d1`; pending money states through the loader; a refused direct payment settled);
  summary rows; vitest (card copy, fact form B7, the schedule parser); E2E `file-calculation-loan.spec.ts` desktop +
  mobile; screenshots `m3-file-loan-*`.

## 9. Timed paths

The nightly summary (loader: schedules, pending money; the readings' probe replays), the statement import and
allocation (the new dirty triggers on `payment`, `payment_match_candidate`): the 50k nightly (≤ 300 s) and the 50k
statement import (≤ 240 s) are re-run, EXPLAIN of every new read in `docs/benchmarks/engine.md`; CI's `scale` job is
dispatched before merge.

## 10. Founder questions (each default is built; answer as « 1 ok, 2 b »)

1. **Coverage**: contracts from 2016-10-01 (earlier: hors calcul; ord. 2016-131 art. 9). Default ok.
2. **Late rate**: the contract's late rate, else its rate + the late margin; neither → legal interest from a received
   notice (the fallback). Default ok.
3. **L622-28** (OQ-58): sauvegarde or redressement, a loan of a year or more: the contract rate continues on the
   capital, capitalisation stops; the late margin is not computed after the opening, « à vérifier » (review round 1:
   Cass. com. 16 juin 2021 reads the exception as covering contractual late interest); (b) keep the margin;
   liquidation: question 28. Default a.
4. **Capitalisation** (OQ-63): only with the clause, a whole year after the late interest's first day, then yearly,
   the unpaid instalment interest due for a year included. Default ok.
5. **Contractual indemnity**: once per loan at its acceleration, on the clause's own base within the pack's
   (principal and échu contract interest; review round 1: a clause on the capital alone counts on it, one outside is
   blocked), after a notice (1231-5). Default ok.
6. **The acceleration needs a recorded notice with a delay expired before it** (OQ-101, conservative). (b) the
   contract's clause alone for a commerçant borrower. Default a.
7. **« Restée sans effet »**: the arrears due at the receipt unpaid at the end of the delay; a partial payment does not
   regularise; instalments falling due inside the delay are not the notice's (OQ-108). Default ok.
8. **A notice before our servicing start**: counted only when our opening still shows the arrears unpaid, else
   undetermined. Default ok.
9. **The schedule**: imported by ops from the contract's table, else rebuilt from the terms (monthly, no deferral);
   an import wins; a rebuilt instalment that differs from the recorded one blocks. Default ok.
10. **Instalments**: read per loan (due or not yet due), the waterfall unchanged on the loan item (interest first,
    then the due capital); (b) one claim item per instalment, oldest first (C. civ. 1342-10). Default a.
11. **Prescription** (OQ-107): five years (L110-4) from the earlier of the first unpaid instalment and the
    acceleration, interrupted by an acknowledgement or a court claim. Default ok.
12. **Charges per loan** in a file of several loans, each at its own acceleration. Default ok.
13. **Readings**: an outcome only when every reading gives it, else « déchéance du terme indéterminée » (blocked),
    naming what decides. Default ok.
14. **A payment taken back within the delay, several loans**: undetermined (`several_loans_taken_back`). Default yes.
15. **Moves between loans** (revised): dated and noted; more than three moves → not counted (claims less). Default ok.
16. **A payment before our start** is read at its own date, never as paid on our start. Default ok.
17. **A notice dated after the acceleration** is refused by the database (French message); a notice without its
    receipt starts no delay. Default ok.
18. **A later notice with an unexpired delay** (CA Angers 16 juin 2026; OQ-106) defeats an earlier acceleration until
    a new one is recorded after its delay. Default ok.
19. **The payment date inside the delay** (Cass. 1re civ. 23 juin 1993; OQ-62): both bank dates read; counted only if
    late under both. Default ok.
20. **Regularised within the delay**: the acceleration not counted, a note « à vérifier », the file computed without
    it. (b) blocked until ops decide. Default a.
21. **The invoice packs read no pending money** (b), their cards say so; (a) read it there too. Default b.
22. **Pending states** as §5.3; refund pending, refunded and returned read as rejected. Default ok.
23. **A refused direct payment** is pending until ops classify it (not received by the client, or recorded again and
    booked). Default ok.
24. **Several loans and pending money dated by a delay's last day**: undetermined (`several_loans_pending`). Default
    ok.
25. **The earlier of the booking and value dates** for the figures (claims less; default corrected 2026-12-04, the
    M3b-1 follow-up), read both ways for an acceleration's delay. Default ok.
26. **More than three uncertain payments within one delay**: not counted (a); (b) the readings of the three earliest.
    Default a.
27. (review round 1) **A notice's delay ending on a Saturday, a Sunday or a public holiday** ends on the next working
    day (C. proc. civ. 642 by analogy; OQ-109); (b) on its calendar day. Default a.
28. (review round 1) **A liquidation** stays hors calcul, « à vérifier » (Cass. com. 9 sept. 2026 applies the loan
    exception in liquidation; OQ-58); (b) keep the contract rate after a liquidation for a loan of a year or more.
    Default a.
29. (review round 1; reworded in review round 2) **At most nine probe replays an acceleration a night**: an
    acceleration needing more readings is not counted (the nightly's 300 s at 50k files); another acceleration's
    readings never spend them (the budget was the file's until round 2); (b) up to 27. Default a.
30. (review round 3) **A seller's acceleration known from the tape only**, dated before an acceleration of ours decided
    on its own notice, is superseded by it as one of ours not justified is (the loan runs on its schedule, or from
    ours), as OQ-106's default reads a later notice whose delay had not expired on an acceleration's date, and said in
    a note « à vérifier (question ouverte OQ-106) »; one dated the day of one of ours is that one,
    recorded with its document. (b) It ends the schedule's interest at its date and blocks until ops record it with its
    document or correct it (claims less). Default a.
31. (review round 3) **A notice received the same day as the one an acceleration rests on**, whose delay had not
    expired on the acceleration's date, defeats it as a later notice does (`later_notice`, « à vérifier », OQ-106: no
    text read says whether it is « postérieure »; claims less); (b) only a notice received on a later day. Default a.

New open questions for COMPLIANCE §9: **OQ-106** (a later notice and a waiver of the acceleration), **OQ-107** (the
professional loan's prescription start), **OQ-108** (what regularises a notice: partial payments, instalments falling
due inside the delay, money pending), and from review round 1 **OQ-109** (a notice's delay ending on a closed day);
OQ-58 cites the two decisions review round 1 read.
