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

> **As built, review round 4 (2026-12-14, finished 2026-12-20; ADR-0015 « M3b-3 « schedules + professional loan »
> review round 4 », one line per finding).** Three findings on `7f61f42` (two medium — one a regression of round 3's
> supersession, one pre-existing — and one low), each reproduced by a probe first, all fixed, none left open; tests
> first (each fix's seen failing on `7f61f42`, a survivor's failing under its mutant), each fix's mutant re-planted and
> killed. Against the sections below:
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
>   son tableau » would be false); what a reading reads of another loan's acceleration of its own day never depends on
>   which loan is decided first. Golden `pack-same-day-two-notices` (20 961,50 €; 19 628,93 € or 20 961,50 € by the
>   ids on `7f61f42`); `test_one_day_s_accelerations_*` (a property among them);
>   `test_no_loan_golden_case_depends_on_its_accelerations_ids` (the 30 loan cases with two accelerations or more,
>   their ids sorting the other way round: the same statements and figures).
> - §8, the survivors: Y05 (only an acceleration justified by its notice supersedes: golden
>   `pack-two-loans-other-not-justified-later`), Y07 (a tape acceleration of the day of one of ours resting on no
>   notice is that one: golden `pack-tape-same-day-as-ours-without-notice`), Y12 (the first finding: the round-3 rule
>   it guarded is killed by its goldens; carried onto the new code it is equivalent, ADR-0015 round 4).
> - §9: no SQL, trigger, migration or read changed; each acceleration still reads through nine probe replays at most —
>   a loan's second acceleration of a day, once left unread after a final one, is now read within its own nine.

> **As built, review round 5 (2026-12-20; ADR-0015 « M3b-3 « schedules + professional loan » review round 5 », one
> line per finding).** Two findings on `045af94` (one medium, one low), each reproduced by the verifier's probes and
> checked against the code and CA Angers 16 juin 2026 (re-read in full) first, all fixed, one legal question left to
> counsel with its conservative default (OQ-106, founder question 32); tests first (the fixes' seen failing on
> `045af94`, a survivor's failing under its mutant), each fix's mutant re-planted and killed. Against the sections
> below:
> - §1 and §5.2 1, the other notices (`new:other-notice-delay-default-claims-more`): no text read decides whether a
>   notice of the loan the debtor still held undoes an acceleration resting on another left without effect; round 4's
>   default counted it (claims more) and called it conservative. Now the conservative default (claims less, « à
>   vérifier », OQ-106): a notice whose delay runs on the acceleration's date defeats it whenever received
>   (`earlier_notice:<received>:<last day>` when before the acceleration's notice: 19 628,93 € instead of 20 957,65 €,
>   golden `pack-earlier-notice-running`); an acceleration counted on its own notice reads each other notice of the
>   loan whose delay ended after that notice's own last day and before the acceleration (`rules.expired_notices`),
>   within its nine probe replays — complied with: not counted, the loan on its schedule, note
>   `other_notice_regularised` (18 890,92 € instead of 19 974,50 €, goldens `pack-other-notice-complied`,
>   `-complied-same-day`, `-earlier-complied`); read both ways: undetermined, `…,other_notice:<received>:<last day>`
>   (`pack-other-notice-undetermined`, and `pack-same-day-two-notices` now undetermined, 19 628,93 €); left without
>   effect: counted (`pack-other-notice-left-without-effect`, 20 961,50 €). A notice whose delay ended by the
>   acceleration's notice's own last day is never read; the acceleration's own notice decides first (regularised or
>   undetermined there, no other notice is read). Founder question 32 (§10).
> - §8, the survivors (`new:surviving-mutants-r4-verifier`): V04 golden `pack-two-loans-final-then-other-loan`
>   (20 981,79 €), V09 `pack-two-loans-other-undetermined-after-delay` (20 869,44 €), V05
>   `pack-schedule-missing-pending`, V06 `pack-two-loans-other-undetermined-pending`, V17
>   `pack-notice-before-start-pending-after-delay` (each: the money pending names no loan), V02 the order of a day's
>   undetermined statuses in `test_one_day_s_accelerations_of_a_loan_are_decided_whatever_their_ids`; V03 equivalent
>   (a repeated status is never added twice).
> - §8, the mutants re-planted on the final code (the golden set and `test_engine_readings`, `test_professional_pack`,
>   `test_engine_rules`, `test_card_wiring`, `test_engine_properties`, CI=true), 51, all killed: this round's twenty —
>   R5-01 to R5-11, R5-13 to R5-15 and R5-18 by the fix's goldens and tests; R5-19 (another notice's running delay read
>   without its extension) by the Monday case of `test_a_delay_ending_on_a_closed_day_ends_on_the_next_working_day`,
>   R5-12 (the other notices' readings outside the budget) by the two-notice case of
>   `test_the_other_notices_read_share_the_acceleration_s_budget` (13 replays: `readings_beyond_budget:13,…`), R5-20
>   (the last undetermined notice named) by `test_of_two_other_notices_read_both_ways_the_first_is_named`, R5-16 (their
>   notes dropped) by `test_a_move_another_notice_reads_is_said` (a payment moved inside the other notice's delay, said
>   `payment_moved`), R5-17 (another loan's undetermined acceleration ignored in another notice's reading) by golden
>   `pack-two-loans-other-notice-several-undetermined` (both undetermined, 19 669,04 €) — each written for it; the
>   verifier's six survivors (above); and the earlier rounds' still applicable, R4-M1, -M3, -M4, -M6, -M7, -M8, -M10,
>   -M13, -M14, -M15, -M16, -M17, -M21, -M24, Y05, Y07, V01, V07, V08, V11 to V16. Card: nine (C5-1 to C5-9: the
>   `earlier_notice` and `other_notice` words, the lead, the other notice's delay, the note's receipts, the budget's
>   words, the codes unlisted), each killed by card.test.ts or `test_card_wiring`.
> - §9: no SQL, trigger, migration or read changed; each acceleration still reads through nine probe replays at most,
>   the other notices' readings within them.

> **As built, review round 6 (2026-12-20, finished 2026-12-21; ADR-0015 « M3b-3 « schedules + professional loan »
> review round 6 », one line per finding).** Three findings on `db8e2b7` (two medium, one low), each reproduced by the
> verifier's probes and checked against the code and two decisions read in full on LibreJustice (Cass. 1re civ. 8
> janv. 2020, 18-23.252; CA Douai 19 déc. 2024, 22/03297) first, all fixed, two legal questions left to counsel with
> their conservative defaults (OQ-106, founder questions 33 and 34); tests first (the fixes' seen failing on
> `db8e2b7`, a survivor's failing under its mutant), each fix's mutant re-planted and killed. Against the sections
> below:
> - §5.2 1, another notice without a recorded receipt (`new:other-notice-without-receipt-ignored`): the loan's other
>   notices were read only with a receipt, so one sent with a delay and no recorded receipt never defeated nor
>   undid an acceleration (claims more). Read both ways (brief B2): received, its delay may run on the
>   acceleration's date or end before it (sent after the acceleration: a later notice whose delay runs past it, said
>   so at review round 7); never received, it starts no delay — the readings differ whatever the
>   acceleration's own notice gives. Now an acceleration whose notice justifies it is undetermined while such a notice
>   exists (`rules.unreceived_notice`, the first sent; `_Run._readings`, before any probe replay), token
>   `other_notice_no_receipt:<sent>`, the card asking for its receipt date « à vérifier ». Goldens
>   `pack-other-notice-no-receipt` (19 628,93 € instead of 20 961,50 €), `-no-receipt-complied` (18 703,58 € instead of
>   19 974,50 €). Founder question 33 (§10).
> - §5.2 2 and 3, a notice received when nothing was due (`new:nothing-due-notice-said-paid`): a reading whose arrears
>   at the receipt were nil read « paid », so the card said the notice's arrears « a été réglé » with nothing paid.
>   A reading now finds `nothing_due` when no instalment was unpaid at the receipt (the arrears on the receipt day
>   before that day's payments, `_Run._owed` through the reading's `watch`; received before our start, in the
>   opening at our start, the instalments due after the receipt taken off, their interest both ways — « paid » only
>   when the opening shows some of the notice's arrears unpaid, else `unknown`). Every reading so: not counted, the
>   loan on its schedule (as before: it claims less than counting; CA Douai 19 déc. 2024 held so for a consumer
>   credit's notice at the lender's date), note `acceleration_nothing_due` or `other_notice_nothing_due`, never
>   « réglé », « à vérifier »; « paid » in some readings and « nothing due » in others: undetermined. Goldens
>   `pack-notice-nothing-due`, `pack-other-notice-nothing-due`, `pack-notice-before-start-nothing-due` (19 816,27 € each,
>   as on `db8e2b7`). Founder question 34 (§10).
> - §8, the survivors (`new:surviving-mutants-r5-verifier`): W08 `test_a_counted_acceleration_says_the_moves_its_own_delay_read`,
>   W09 golden `pack-earlier-notice-extended`, W13 `test_a_reading_beyond_the_budget_spends_none_of_it`, W14
>   `test_another_notice_complied_with_after_one_read_both_ways_is_read`, W15 golden
>   `pack-other-notice-ended-on-the-extended-day` (20 961,50 €); W01 equivalent.
> - §8, the mutants re-planted on the final code (the golden set and `test_engine_readings`, `test_professional_pack`,
>   `test_engine_rules`, `test_card_wiring`, `test_engine_properties`, `test_engine_golden`, CI=true), 93, all killed:
>   this round's 25 (R6-01 to R6-26 but R6-09, whose line was simplified away), R6-24 and R6-26 only once
>   `test_a_notice_received_before_our_start_and_its_instalment_due_on_it` and
>   `test_another_notice_received_before_our_start_when_nothing_was_due` were written for them; the verifier's W02 to
>   W18 (W01 equivalent); the earlier rounds' R5-01 to R5-20, V02, V04, V05, V06, V09, V17, R4-M1, -M3, -M4, -M6, -M7,
>   -M8, -M10, -M13 to -M17, -M21, -M24, Y05, Y07, V01, V07, V08, V11 to V16. Card: twelve (CR6-1 to CR6-12), each
>   killed by card.test.ts or `test_card_wiring`.
> - §9: no SQL, trigger, migration or read changed; an unreceived notice adds no probe replay, the nothing-due reading
>   reads the replay it already makes.

> **As built, review round 7 (2026-12-21; ADR-0015 « M3b-3 « schedules + professional loan » review round 7 », one line
> per finding).** Six findings on `2deaa2c` (four medium, two low), each reproduced by the verifier's probes (q1–q16)
> and checked against the code and Cass. 1re civ. 8 janv. 2020 (18-23.252, re-read in full) first, all fixed, no legal
> question added (OQ-106's defaults unchanged); tests first (the fixes' seen failing on `2deaa2c`, each survivor's
> golden killing its mutant), each fix's mutant re-planted and killed. Against the sections below:
> - §6, another notice without a recorded receipt sent after the acceleration
>   (`new:no-receipt-lead-false-for-notice-sent-after-acceleration`): the card said its delay « a pu courir encore à
>   la date de la déchéance », impossible for a notice sent after it. Worded from the dates: sent after the
>   acceleration, « reçue, elle laisserait au débiteur un délai pour régulariser courant après la date de la
>   déchéance, et celle-ci ne serait pas retenue » (OQ-106's later-notice default, as `later_notice`). Golden
>   `pack-other-notice-no-receipt-sent-after`; the rationale corrected in §10 question 33, COMPLIANCE, ADR round 6 and
>   `rules.unreceived_notice`.
> - §5.2 and §6, a reading finding nothing due beside others (`new:undetermined-nothing-due-reading-worded-paid-or-not`):
>   the card said « réglé ou non » for every undetermined reading. A reading (`_Run._probe`) now gives the outcomes it
>   may have — received before our start, any share of the contract interest booked by the day read (the opening, a
>   correction after our start) up to the after-instalments', each share where the outcome changes read —, every
>   reading of a delay is read (within its planned budget), and
>   `readings.combine` writes `nothing_due:<receipt>:<day read>:<paid | unpaid | paid_or_unpaid>` when one may find
>   nothing due (a delay ended before our start: the seller's payments decide each of the three). The card names that
>   reading (« aucune échéance n'était impayée à la réception […] », received before our start what the opening showed
>   at our start) and the others' (« a été réglé », « n'a pas été réglé », « a été réglé ou non »). Goldens
>   `pack-pending-before-receipt-or-paid`, `-or-unpaid`, `pack-pending-booked-before-receipt-valued-in-delay`,
>   `pack-before-start-interest-either-paid`, `-partly-paid`; the seven before-start cases whose delay ended before our
>   start name it too; figures unchanged.
> - §5.2, the capital taken off at the receipt (`new:before-start-opening-capital-paid-read-as-nothing-due`): `_owed`
>   took off the capital of every instalment due between the receipt and the day read, beyond what the opening shows
>   unpaid, so the interest left read « nothing due ». Now at most the capital unpaid on the day read (at the receipt
>   or our start, and at the delay's end). Goldens `pack-before-start-interest-capital-paid` (undetermined, 19 700,38 €;
>   on `2deaa2c` not counted, 19 887,72 €), `pack-before-start-older-interest-capital-paid` (counted, 21 066,50 €; on
>   `2deaa2c` 19 916,27 €), `pack-other-notice-before-start-interest-capital-paid` (undetermined, 19 700,38 €). No
>   existing golden changed.
> - §6, the fact form's acceleration effect (`new:acceleration-effect-text-ignores-other-notices`): a sufficient
>   condition from the chosen notice alone; now a necessary condition only, the calculation reading the loan's other
>   notices and the file's payments (card.test.ts with `pack-other-notice-no-receipt`'s notices; the E2E and its two
>   screenshots).
> - §1 and §10, Cass. 1re civ. 8 janv. 2020 (`new:cass-2020-described-without-signed-notice-receipt`): described
>   with both of the court's findings — the notice's avis de réception signed, the acceleration's letter unclaimed.
> - §8, the survivors (`new:surviving-mutants-r6-verifier`): X01 `pack-before-start-receipt-on-due-date`, X03
>   `pack-before-start-seller-interest-cap`, X04 and X12 `pack-interest-only-instalment-on-receipt`, X06
>   `pack-two-unreceived-notices-first-sent`, X07 `pack-other-notice-no-receipt-pending-in-delay`, X10
>   `pack-start-on-due-date-older-interest`, X15 `pack-other-notice-no-receipt-pending-after-delay`, X16 (equivalent on
>   `2deaa2c`, not on this round's code) `pack-before-start-interest-booked-after-start`.
> - §8, the mutants re-planted on the final code (the golden set and seven pure test files, CI=true; the card's
>   against card.test.ts and `test_card_wiring`), 146, all killed: this round's 36 engine mutants (R7-01 to R7-32,
>   R7-24b to R7-24d, R7-25b; X01, X03, X04, X10 and X12 among them at their new place), R7-24d and R7-25b only once a
>   test was written for each (R7-24 on the interim code led to `_booked`); the verifier's X02, X05–X09, X11, X13–X16
>   (X16 only once its golden was written); 85 of the earlier rounds', the eight whose line this round rewrote
>   re-planted at their new place; 14 card mutants (CR7-01 to CR7-13, CX3). W01 equivalent (round 6).
> - §9: no SQL, trigger, migration or read changed; a reading reads at most four shares of the opening's interest from
>   the replay it already makes, and the delay's readings stay within the acceleration's planned budget of nine.

> **As built, review round 8 (2026-12-21, finished 2026-12-27; ADR-0015 « M3b-3 « schedules + professional loan »
> review round 8 », one line per finding).** Three findings on `03cf332` (one medium, two low), each reproduced by the
> verifier's probes and checked against the code and the texts (C. civ. 1342-10, 1343-1, 1347; Cass. 1re civ. 17 mars
> 1993; CA Pau 19 mai 2022; Cass. 1re civ. 8 janv. 2020, read in full) first, all fixed, one legal question left to
> counsel with its conservative default (OQ-108, founder question 35); tests first (the fixes' seen failing on
> `03cf332`, each survivor's golden killing its mutant), each fix's mutant re-planted and killed. Against the sections
> below:
> - §5.2 2, the instalments falling due inside the delay
>   (`new:after-instalments-interest-taken-off-beyond-interest-unpaid`): `arrears(L) − due_in(r, L] > 0` imputes the
>   delay's payments on the oldest instalment first (C. civ. 1342-10), whereas the pack books them on the interest of
>   every instalment due first (C. civ. 1343-1); no text read says which decides. Both are read in every reading
>   (`replay._still`; `_probe` returns the outcomes of each): counted only when unpaid by both, « réglé » or « nothing
>   due » only when both say so, else undetermined, `imputation:<L>` first among what decides after the uncertain
>   payments. The verifier's P1 (golden `pack-later-instalment-interest-paid`): 18 753,58 €, « à trancher » — on
>   `03cf332` « réglé », 18 875,46 €; counted on the pack's booking alone it would be 19 953,91 €, but so would a debtor
>   who paid the very 925,35 € the notice claimed. Money dated before our start, booked at it, pays at its own date
>   (question 16). Founder question 35 (§10).
> - §5.2 2, a credit on the loan's interest (`new:surviving-mutants-r7-verifier`, Z09): `arrears_parts` floored it at
>   nothing, so no reading saw it; it is now a payment of the oldest instalment or kept on the interest, read both
>   ways the same (goldens `pack-interest-credit-*`, three). Z05, Z13 and Z14: goldens
>   `pack-before-start-receipt-on-due-day-interest`, `pack-before-start-delay-ends-on-our-start`.
> - §6, the card: « paiements et crédits jusqu'au […] imputés d'abord sur les intérêts de toutes les échéances échues,
>   ou d'abord sur les échéances les plus anciennes » (`readingToken`, `READ_TOKENS`).
> - §1 and §10, Cass. 1re civ. 8 janv. 2020 (`new:cass-2020-notice-received-gloss`): the notice's avis de réception was
>   signed, by whom the court of appeal could not say with certainty; never « the notice received ».
> - §8, the mutants re-planted on the final code (the golden set and seven pure test files, CI=true; the card's against
>   card.test.ts and `test_card_wiring`), 194, all killed: this round's 28 engine mutants (R8-01 to R8-15, R8-19 to
>   R8-33), three (R8-08, R8-15, R8-22) only once a test was written for each; the verifier's eleven (Z03–Z05, Z07, Z08,
>   Z10, Z13–Z17); 131 of the earlier rounds', those whose line this round rewrote re-planted at their new place (R8-40 to
>   R8-56); 24 card mutants (CR8-1 to CR8-6, CZ1, CZ3–CZ7, CR7-*, CX3). R8-04, R8-30, Z02, Z11, Z18, CZ2 and W01
>   equivalent.
> - §9: no SQL, trigger, migration or read changed; both imputations are read from the balances of the replay a
>   reading already makes (no more probe), the nine-replay budget unchanged. On a shared machine at load 7–11, the 50k
>   loans' nightly at the budget took 195.1 s and the B2B one 31.2 s (300 s each; `docs/benchmarks/engine.md` « M3b-3
>   review round 8 »).

> **As built, review round 9 (2026-12-27; ADR-0015 « M3b-3 « schedules + professional loan » review round 9 », one
> line per finding).** Four findings on `d51f10e` (two medium, two low), each reproduced and checked against the code and
> the texts (C. civ. 1342-10, 1343-1; CA Papeete 9 juill. 2026, 25/00024) first, all fixed, the legal questions left to
> counsel with their conservative default (OQ-21, OQ-108, founder questions 35 and 36); tests first. Against the sections
> below:
> - §5.2 2, both imputations (`new:oldest-first-reading-ignores-legal-and-other-interest-booked`): one object,
>   `replay._Arrears`, reads the notice's arrears by each. As the pack books the money: what it left of them. On the
>   notice's instalments first: all the money paid on the loan, whatever the pack books it on, against the arrears as if
>   nothing had been paid, each payment on what was due and unpaid when it was booked. The seller's declared interest (EU
>   3.10) is read as an instalment's or none's.
> - §5.2 2, the receipt (`new:early-money-before-receipt-on-our-start-said-paid`): our money dated before the receipt and
>   booked at our start had paid before it.
> - §5.2 3 and 4, several debts (`new:several-loans-imputation-read-one-way`): the payments naming no debt are read on
>   this loan first, then on the other debts due first (`_Run._debt_orders`, `engine/debts.py` since round 10), each order a
>   replay within the budget of nine; `several_debts_imputation:<L>` where they differ. Founder question 36 (§10).
> - §6, the card: « paiements et crédits jusqu'au […] imputés d'abord sur tous les intérêts échus et les autres sommes
>   payées avant le capital, ou d'abord sur les échéances les plus anciennes »; « paiements jusqu'au […] sans indication de
>   la dette payée, imputés d'abord sur ce prêt, ou d'abord sur les autres créances du dossier »; « paiements reçus et
>   intérêts échus déclarés par le cédant avant la reprise […] ».
> - §5.2 3, what decides (found while killing the verifier's Q17): every planned reading is made, none skipped after one
>   the seller's undated payments decide; and two imputations, or two orders of the debts, are compared for every share of
>   the seller's interest (`replay.Steps`), not by the outcomes each may give: the card names what any of them turns on.
> - §8, the mutants: 245 killed on the final code (113 of this round, the round-8 verifier's seven, 125 of the earlier
>   rounds').
> - §9: no SQL, trigger, migration or read changed; a file of one debt makes the same replays as before, a file of several
>   at most twice as many, within the nine. The 50k loans' nightly at the budget: 221.7 s (300 s).

> **As built, review round 10 (2026-12-27; ADR-0015 « M3b-3 « schedules + professional loan » review round 10 », one
> line per finding).** Four findings on `216aa1f` (three medium, one low), each reproduced and checked against the code
> and the texts (C. civ. 1342-10, 1343-1) first, all fixed; no legal question added (OQ-21 and OQ-108, founder questions
> 16, 35 and 36 keep their default); tests first. Against the sections below:
> - §5.2 2 and 3, the dates (`new:early-money-before-receipt-on-our-start-said-paid`,
>   `new:pre-start-payment-in-a-delay-ended-before-our-start-read-at-our-start`): the ledger dates the allocation of a
>   payment booked before our start on it; a notice's receipt and delay read it at the earlier of its own dates
>   (`CashEvent.made_on`), the calculation books it on our start as before. The money there on a day counts once
>   (`readings.in_time`); two bank dates on either side of the receipt are both read, as around the last day. The golden
>   harness and the pure tests now date such a payment as the loader does.
> - §5.2 3 and 4, several debts (`new:third-debt-order-never-read`): `engine/debts.py` lists the orders of the file's
>   debts to read — this loan first, this loan last, and each debt a later payment names in turn first or last of the
>   others —, only where the first order leaves a payment short of the debts it could pay, within the nine replays. What a
>   payment leaves of the debt it names is read so too; what another loan owes since a payment made before our start is a
>   debt of its own.
> - §6, the card: « paiements jusqu'au […], ou leur reste, sans indication de la dette payée, imputés d'abord sur ce prêt,
>   ou d'abord sur les autres créances du dossier, dans un ordre ou un autre ».
> - §8: four golden cases, `test_engine_debts.py`, `test_notice_payment_dates.py`, a database test through the loader; the
>   golden harness and the pure tests in the loader's shape; the orders of the debts read against every order of every
>   payment (property, and 25,000 random files: a payment shared, or taken back, was not among them — round 11 below); 318
>   mutants re-planted, all killed (six more change nothing).
> - §9: no SQL, trigger, migration or read changed. The 50k loans' nightly at the budget: 187.1 s, the B2B one 21.2 s
>   (300 s each).

> **As built, review round 11 (2026-12-28; ADR-0015 « M3b-3 « schedules + professional loan » review round 11 », one
> line per finding).** Five findings on `a7d9588` (four medium, one low), each reproduced and checked against the code and
> the texts (C. civ. 1342-10, 1343-1, 1231-6) first, all fixed; no legal question added (OQ-21 and OQ-108, founder
> questions 16, 35 and 36 keep their default); tests first. Against the sections below:
> - §5.2 3 and 4, several debts (`new:third-debt-order-never-read`, `new:pro-rata-order-between-the-ends-said-paid`,
>   `new:returned-payment-on-another-debt-in-turn-never-read`): `engine/debts.py`, rewritten, divides each payment among
>   the debts it may pay in every way — one after the other or shared between them, whether it stayed or the bank took it
>   back — and replays the divisions at the ends, those that leave this loan the most and the least on each payment given
>   what the next ones may pay, each itself lawful: checked to the cent against every division of 620,000 small files
>   (none holding claimed interest that ranks after an older sum: round 12 below).
> - §5.2 3, the dates (`new:bank-dates-around-an-instalment-due-day-read-at-the-earlier-once-allocated`): an allocated
>   payment whose two dates both came by the last day is read at the later too when what falls between them may change what
>   it paid (`replay._Run._apart`): an instalment, another debt's day, a return, a credit, money that may pay other debts;
>   a day of the legal interest where it runs. Each on its own within the nine replays; past them, for a file of one debt,
>   those that pay the more and those that pay the less the later they came, together.
> - §6, the card: « paiements jusqu'au […], ou leur reste, sans indication de la dette payée ou de sa part, imputés d'abord
>   sur ce prêt, ou d'abord sur les autres créances du dossier, dans un ordre ou un autre, ou partagés entre ces dettes ».
> - §8: three golden cases; `test_engine_debts.py` against every division, `test_notice_payment_dates.py` against every
>   date; 170 mutants planted, 167 killed, one equivalent, two that change an output killed at round 12.
> - §9: no SQL, trigger, migration or read changed; the replays stay within nine an acceleration. The 50k loans'
>   nightly with every acceleration at the nine: 245.9 s on a loaded machine (300 s); the B2B nightly 23.1 s
>   (`docs/benchmarks/engine.md`).

> **As built, review round 12 (2026-12-28; ADR-0015 « M3b-3 « schedules + professional loan » review round 12 », one
> line per finding).** Round 11 joined with the readings shared with the consumer packs (`f62b6ec`); fourteen findings, all
> fixed; no legal question added; tests first. Against the sections below:
> - §5.2 3, how much of a payment was on the file (the shared readings' seven): one payment is one input, whatever its
>   allocations, between the most the file may have held of it on each day read and the least it held (`readings._Money`);
>   the loan is read with every payment at its most, then every one at its least, in place of a reading by kind of history
>   crossed with the others'. The loader and the golden harness give what the bank left of the payment day by day
>   (`CashEvent.left`, `PendingMoney.left`) and the day the ledger would date what waits (`not_before`).
> - §5.2 3, the divisions and the dates: `debts.Debts.hold` says where round 11's ends stand; outside, the notice is read
>   with every payment on the loan as far as it owes, then for what the other debts could not take, undetermined where
>   they differ. The later bank date is tried for what may change the payment in either imputation.
> - §5.2 4: the bounds on three uncertain payments and three moves are gone, with their tokens and card words (founder
>   questions 15 and 26 reworded: their default changed). Several loans with money waiting or taken back stay undetermined.
> - §7, the marks: `20261211090400` marks every file a payment was ever on, its own and those it is proposed for, when
>   money leaves it (a bank return, a refund) or comes back to it.
> - §6, the card: « paiement du […], repris par la banque ou remboursé en partie ».
> - §8: twelve golden cases more (seven of `f62b6ec`, five of this round), two renamed and now stated;
>   `test_payment_two_ends.py` against an independent brute-force oracle; `test_payment_allocations.py`. Its random files
>   found defects of the round's own code, corrected here (ADR « Found by the round's own property »). 382 mutants
>   planted on the final code (243 of this round, 139 of round 11 whose line is still there): 379 killed, one equivalent,
>   two that change an output killed at the final verification (this said 381).
> - §9: two readings for a delay's payments pending, whatever their number up to their other dates; the 50k loans' nightly
>   at nine readings an acceleration now takes three payments pending a file (`LOAN_PENDING=3`): 274.7 s (300 s;
>   `docs/benchmarks/engine.md`).

> **As built, on the follow-up's and M3b-2's final heads (2026-12-29; ADR-0015 « M3b-3 « schedules + professional loan »:
> on the follow-up's and M3b-2's final heads »).** The slice of `e7f6c70` on `20c452c`. Against the sections below:
> - §5.2 3, the dates: the calculation counts a payment from its booking or its value date, the one that claims less
>   (`value_dates.choose`); a delay reads both whichever is counted (`CashEvent.made_on`, `again` for an allocation posted
>   after a bank return), once for the file's two replays (`replay.NoticesRead`), its nettings reserving nothing.
> - §2 and §7: the pack's prescription names OQ-107 (`limitation[].open_questions`; r2's migration regenerated in place);
>   `public.account_calc_card` gives the pack's `pre_cutoff` and `components`, as M3b-2's.
> - §8: 239 golden cases in all; `pack-payment-dates-around-due-date` now claims 18 703,58 €, counted from the booking
>   date; four cases gain the note of the date a payment is counted from.
> - After an independent verification of round 12, on that head (same ADR block): §5.2 3, what left a payment since the day
>   read may have waited here whatever was allocated, and a refund sent back unpaid is there from the day it came back
>   (`readings._Money.ends`, `own_dates`); the token of a payment of two dates says what else is not known of it
>   (`payment_date:<booking>:<value>:part`, `:taken_back`, `:pending`), and the card. Six golden cases more, 245 in all;
>   `test_payment_two_ends.py` draws refunds sent back too.
> - §9: the readings of a delay share what no payment changes (`_Run.reading`): the 50k figures in
>   `docs/benchmarks/engine.md`.
> - §8, tests only: the reads of `test_pending_reads_integration.py` are counted by `explain_helpers.scans_of`, index
>   entries included. `20261211090500` fixes three low defects of the remittance code those tests' author found (ADR).
> - Fix round 1 on the stack (same ADR block): §5.2 3, a refund sent back unpaid is read both as away from our account
>   until it came back and as never gone (`CashEvent.away`, `came`; founder question 38); an undetermined acceleration's
>   words say nothing was due only where the money there may have been enough (`_Arrears.may_be_paid`); `_Money.crossed`
>   loses two conditions that decided nothing, and reads a payment allocated again beside what waited of it; the token
>   `:sent_back` and its words. §2: the prescription's start is read
>   with the payments made before our start booked in the order they were credited, and gives no date past a cut
>   (`limitation.Unknown`; OQ-121, founder question 37). §4: `import_schedule` takes the table a recorded rescheduling put
>   in place (`20261211090600`). §5.4: the pending marks' first question reads one index entry whatever the statistics
>   (`20261211090700`, M3b-4's). §6: « Conditions » of a file of two loans has a render test. Two golden cases more, 247
>   in all.
> - Fix round 2 on the stack (same ADR block): §4 and §5.1, a loan's table is read only while it is in force
>   (`replay._Run._window`, M3b-4's rule): from a recorded rescheduling whose own table is not imported nothing more is
>   computed of the loan, the file provisional (`schedule_replaced`; `schedule_same_day_replacement` when the imported table
>   is due first on the rescheduling's very day, founder question 39); a table rebuilt from the contract's terms is marked
>   so (`ScheduleLine.rebuilt`). §5.2 1, a notice received by the day a rescheduling put the recorded table in place is not
>   read on it (`notice_before_table`; founder question 40), and an acceleration dated before that day is not read and ends
>   nothing of it (`acceleration_before_table`).
>   §5.2 3, the words « rien n'était dû » are bounded in a file of several debts too, and on the delay's last day
>   (`_Run._none_due`); a payment's later bank date is tried from the day an instalment not claimed falls due in the delay
>   (`_Arrears.spare`); `_Money.crossed` loses a term that decided nothing. §2: no prescription date for a loan without a
>   table, nor from a table not in force (OQ-121). §6: the card's and the fact form's words for these. Seven golden cases
>   more, 254 in all.
> - Fix round 3 on the stack (same ADR block): §4, a rescheduling recorded since the loan's table was imported never put it
>   in place: it is read as its replacement until a table is imported after it (`Facts.since_import`, the loader's, from
>   `schedule_line.recorded_at` and `account_event.recorded_at`). §5.2 3, what fell due on our start itself is no debt a
>   payment made before it found (`_Arrears._owed`). §2: no prescription date from an instalment of a table replaced by its
>   due day (OQ-121). §6: the words « à importer » of the card, « Conditions » and the fact form; « Les jours avant le […]
>   sont comptés » only of a file no reason stops; « Conditions » reads a replaced table from the file's facts
>   (`tableReplacedOn`). One golden case more, 255 in all.
> - Fix round 5 on the stack (same ADR block): §2, the prescription's start reads the interest our opening owes as well as
>   its capital (`_Run._first_unpaid`), a payment as made the day it was credited and never once returned
>   (`_Run._paid`), and gives no date where the opening does not say which instalment a sum comes from (OQ-121). §6: «
>   Conditions » asks for a rescheduling's table only when the calculation does, and announces no instalment of a table
>   replaced by a second rescheduling, the first dated on its first due day. No golden case more; one states its
>   prescription.
> - Fix round 6 on the stack (same ADR block): §2, the prescription's start reads what is owed with that same rule on any
>   day the loan begins to owe more than its schedule says, and the day a correction adds a sum (the last day read, for one
>   booked from the acceleration on or once the file stops being computed); no date for a capital
>   beyond the table a rescheduling put in place (OQ-121). §6: the reason of a rescheduling dated on the table's first due
>   day, and « Conditions », ask for the last rescheduling's table when there were others since. No golden case more.
> - Fix round 7 on the stack (same ADR block): §6, the card (both reasons, « Conditions ») and the fact form ask for the table
>   of the last rescheduling dated before the day the file stops being computed, never a later one's. No golden case more.
> - Fix round 8 on the stack (same ADR block): §6, the import form and the fact form say not to import the table of a
>   rescheduling dated the very day the file stops being computed either. No golden case more.
> - Fix round 10 on the stack (same ADR block): §5.2 3, of another loan, what fell due since a payment made before our start
>   is counted in each division (`debts.Payment.newer`, `_Run._since`), the payments before it having paid the older first;
>   what a payment naming both may leave of it is sought in all it owes. No golden case more.
> - Fix round 11 on the stack (same ADR block): §5.2 3, what a payment brings beyond what was due on its day is read on the
>   loan's next instalments as they fall due, and on none (`debts.AHEAD`, `debts.LOST`, `_Run._spend`), on the notice's loan
>   and on any other, in a file of one debt too; token `payment_ahead`, question 41. §6, the card says how much of a payment
>   is allocated to nothing (note `payment_remainder`). Four golden cases more, 259 in all.

## 1. The texts (read on LibreJustice on 2026-12-12, in the versions each line encodes)

Every quote is word for word; a cut is « […] ». The pack's quotes are spans of this table (`test_professional_pack`).
The pack applies by contract date from 2016-10-01, so every civil-code article is read in its version from that day;
an opening judgment is after the contract, so L622-28 and L641-3 are read in the versions in force from 2016-10-01.

| Rule | Text (versions read) | Quoted |
|---|---|---|
| contracts before 2016-10-01 keep the old law (no 1343-2 capitalisation for them: hors calcul) | Ord. 2016-131 art. 9 (from 2016-10-01) | « Les dispositions de la présente ordonnance entreront en vigueur le 1er octobre 2016. » · « Les contrats conclus avant cette date demeurent soumis à la loi ancienne, y compris pour leurs effets légaux et pour les dispositions d'ordre public. » |
| interest first; a contract rate only in writing | C. civ. 1343-1 (one version, from 2016-10-01) | « Le paiement partiel s'impute d'abord sur les intérêts. » · « Le taux de l'intérêt conventionnel doit être fixé par écrit. Il est réputé annuel par défaut. » |
| — or the oldest instalment first: which decides a payment inside a notice's delay no text read says (review round 8; OQ-108, founder question 35) | C. civ. 1342-10 al. 2 (one version, from 2016-10-01; read 2026-12-27) | « A défaut d'indication par le débiteur, l'imputation a lieu comme suit : d'abord sur les dettes échues ; parmi celles-ci, sur les dettes que le débiteur avait le plus d'intérêt d'acquitter. A égalité d'intérêt, l'imputation se fait sur la plus ancienne ; toutes choses égales, elle se fait proportionnellement. » |
| — a loan's payments on its oldest unpaid instalments, for another question (review round 8) | Cass. 1re civ. 17 mars 1993, 89-10.076 (publié, rejet; read 2026-12-27): a car loan of 10 October 1984 under the law of 10 January 1978, the January 1985 instalment unpaid, some payments made after it; the tribunal d'instance held the lender's action out of time; upheld | « […] qu'ayant constaté que la plus ancienne mensualité demeurant impayée compte tenu de la règle d'imputation des paiements énoncée par l'article 1256 du Code civil était échue le 20 mai 1985, le Tribunal, sans méconnaître les limites du litige, a légalement justifié sa décision […] » |
| | CA Pau, 2e ch. 1re sect., 19 mai 2022, RG 20/01613 (read 2026-12-27): a housing loan; notices of 22 October 2018 and 9 July 2019, fifteen days each; the borrower did not show he had regularised within the second's; the acceleration of 26 August 2019 held regular | « […] les paiements effectués par l'emprunteur entre ces deux mises en demeure ont été affectés aux échéances impayées les plus anciennes, conformément aux règles d'imputation légale des paiements, générant de nouveaux impayés sur la période postérieure à la première mise en demeure. » |
| a credit pays only if set off is invoked (review round 8, OQ-108) | C. civ. 1347 al. 2 (one version, from 2016-10-01; read 2026-12-27) | « Elle s'opère, sous réserve d'être invoquée, à due concurrence, à la date où ses conditions se trouvent réunies. » |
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
vérifier » (new **OQ-106**; founder question 18). It decides neither a notice received earlier whose longer delay still
runs, nor a notice complied with whose delay ended before the acceleration: since review round 5 the first defeats the
acceleration too and the second makes it not counted, the conservative defaults (founder question 32).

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
recorded accelerations (the seller's tape never counts: `acceleration_missing`). The order is total and never the ids'
(review round 4): a loan's accelerations of one day are each read and decided together — counted when one is
(its readings having found every other notice whose delay ran past its own notice's left without effect, review
round 5), else undetermined when one is (each said), else each
regularised one said; loans of one day are decided loan by loan, but what a reading reads of another loan's
acceleration of its own day never depends on that order — it is never counted there (only one dated before the
acceleration read is) and whether it ends that loan's schedule there is known from the facts (« As built, review
round 4 », supersession in another loan's reading):

1. **The notice** (`rules.acceleration_cause`): the acceleration names it (`no_notice`); a live notice of the file
   (`notice_not_found`); recorded, not the tape's (`notice_from_tape`); of this loan (`other_loan`); received
   (`no_receipt`: a notice without a recorded receipt starts no delay); with a delay (`notice_without_delay`), not 0
   (`notice_delay_zero`); expired before the acceleration (`delay_not_expired:<received>:<last day>`, the last day the
   receipt + the delay). **A later notice** of the loan (received after it, with a delay) whose delay has not expired
   on the acceleration's date — received after the acceleration included — defeats it the same way, with the later
   notice's dates (CA Angers, §1; founder question 18); since review round 5 one received before it too
   (`earlier_notice`), and the notices whose delay ran past this notice's and ended before the acceleration are read
   as 2 and 3 read this one: complied with, the acceleration is not counted; read both ways, undetermined (founder
   question 32). Since review round 6 another notice of the loan with a delay but without a recorded receipt makes
   the acceleration undetermined (`other_notice_no_receipt:<sent>`, founder question 33). A notice dated after the
   acceleration never justifies it: the
   database refuses to record one (§7), the engine finds its delay unexpired.
2. **Left without effect** (Cass. 1re civ. 3 juin 2015 « restée sans effet »): the arrears due at the notice's receipt
   `r` (the capital due and the contract interest échu, from the replay) are unpaid at the end of the delay's last day
   `L`: `arrears(L) − due_in(r, L] > 0` (instalments falling due inside the delay are not the notice's; founder
   question 7). A partial payment does not regularise. Since review round 8 by both imputations of the file's payments
   and credits: that formula (the oldest instalment first), and as the pack books them — the capital due less that of
   `due_in(r, L]`, plus the interest unpaid beyond theirs, never below nothing; where they differ, undetermined
   (`imputation:<L>`, founder question 35). Since review round 9 the first takes every payment on the loan, whatever sum
   the pack books it on (the legal interest since the receipt, the seller's late interest or indemnity).
3. **Readings.** Each input the file does not date is read both ways, and each reading is replayed from the file's
   own dates (a probe replay of the file through `L`, its accelerations judged by their notice only):
   - a bank payment whose two dates straddle `L` (`min ≤ L < max`), or, since review round 10, the receipt
     (`min < r ≤ max`, a delay ended on our start or after it): at its earlier and at its later date (Cass. 1re
     civ. 23 juin 1993: a transfer pays once credited; which bank date that is, OQ-62);
   - money pending (§5.3) dated by `L`: rejected, or allocated at each of its dates;
   - a payment taken back (désimputé) with its day by `L`: never allocated, or allocated at its day;
   - since review round 12 the three above are one: each payment, whatever its allocations and what of it waits, at the
     most the file may have held of it on the day read, then at the least; every payment at its most, then every one at
     its least, not each crossed with the others';
   - in a file of several debts, the payments made by `L` that name none (review round 9), and what one leaves of the
     debt it names (review round 10): on this loan first, then on the other debts due first, in whatever order of theirs
     or shared between them (review round 11) (`several_debts_imputation:<L>`, founder question 36);
   - a bank payment whose two dates both came by `L`, where an instalment's due day or what else may change what it paid
     falls between them (review round 11): at both;
   - a notice received before our servicing start whose delay ends before it: the seller's payments in the delay are
     not in the file: counted only when the opening at our start still shows the claimed arrears unpaid
     (`arrears(start) − due_in(r, start] + our payments dated in (L, start] > 0`), else undetermined
     (`before_servicing_start:<L>`); a payment before our start is read at its own date, never as paid on our start (the
     ledger dates its allocation our start: the earlier of its bank dates, review round 10).
   An outcome is stated only when **every reading** gives it: all unpaid → the acceleration **counts**; all paid → it
   does not (note `acceleration_regularised`, the file computed without it, « à vérifier »); all finding no
   instalment unpaid at the receipt (review round 6) → it does not either, never said paid (note
   `acceleration_nothing_due`, founder question 34); otherwise
   `blocked: acceleration_undetermined`, its detail the tokens of what decides (`payment_date:<booking>:<value>`, with
   `:part`, `:taken_back` or `:pending` where the amount of a payment of two dates is what is not known too,
   `payment_pending:<date>:<state>`, `payment_taken_back:<date>`, `several_debts_imputation:<L>` since review round 9,
   `imputation:<L>` since review round 8, `before_servicing_start:<L>`).
4. **Bounds (claims less):** ~~more than three uncertain payments within one delay (`payments_beyond_three:<n>`); a
   payment moved between loans (désimputé then allocated again) more than three times (`payment_moves_beyond_three:<date>`)~~
   (removed at review round 12, founder questions 15 and 26: every payment is read at its two ends together, whatever their
   number); each move is noted with its dates (`payment_moved`). **Several loans in the file** (founder questions 14 and 24): a payment taken back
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
  cards keep M3b-2's sentence, « Paiements rattachés au dossier mais non encore imputés : ce barème ne les lit pas, ils ne
  figurent dans aucun montant. » (founder question 21 b).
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
  ~~`pack-moves-beyond-three`, `pack-beyond-three-payments`~~ (review round 12: `pack-payment-moved-four-times`,
  `pack-four-pending-counted`), `pack-two-loans-*`, `pack-notice-before-start`,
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
15. **Moves between loans** (reworded at review round 12, the default changed): dated and noted; a payment moved any
    number of times is read like another, at the most and at the least the file may have held of it (it was: more than
    three moves → not counted). Default ok.
16. **A payment before our start** is read at its own date, never as paid on our start. Default ok. (Review round 10: so
    in the notice's receipt and delay for every file; the ledger's allocation, and the figures, keep our start, question
    10.)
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
26. **More than three uncertain payments within one delay** (reworded at review round 12, the default changed): read
    as fewer are, all of them at the most the file may have held, then all at the least; counted or « réglé » only when
    both agree (a; it was: not counted); (b) not counted whatever they say (claims less). Default a.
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
32. (review round 5) **Another notice of the loan the debtor still held**: one received before the notice an
    acceleration rests on, its longer delay still running on the acceleration's date, defeats it (`earlier_notice`);
    one whose delay ran past that notice's and ended before the acceleration, complied with within it, makes the
    acceleration not counted (the loan runs on its schedule, « à vérifier »), read both ways undetermined — no text
    read decides (CA Angers 16 juin 2026 decides only a later notice's delay still running; OQ-106; claims less);
    (b) round 4's rule: only a later notice whose delay runs on the acceleration's date defeats it (claims more).
    Default a.
33. (review round 6) **Another notice of the loan recorded without its receipt date**, stating a delay: an
    acceleration resting on another notice is undetermined (blocked, « à vérifier », OQ-106) until its receipt is
    recorded — received, it may defeat the acceleration (sent on or before its date, its delay may have run on it;
    sent after it, a later notice whose delay runs past that date, OQ-106's later-notice default: review round 7);
    never received, it starts none (Cass. 1re civ. 8 janv. 2020 held the resolutory clause regularly implemented where
    the notice's avis de réception was signed — the court of appeal unable to attribute the signature to the borrower
    with certainty — and the borrower had not claimed the registered letter notifying the acceleration: no text read
    decides an unreceived notice's delay); (b) read it as never received, as the
    acceleration's own notice without a receipt starts no delay (claims more). Default a.
34. (review round 6) **A notice received when no instalment was unpaid** (by the schedule and the file's payments; in
    the opening when received before our start): the acceleration resting on it, or on another notice beside it read
    for it (founder question 32), is not counted, the loan on its schedule, the card saying no instalment was unpaid —
    never « réglé » —, « à vérifier » (CA Douai 19 déc. 2024 held, for a consumer credit's notice sent with no
    payment incident at the lender's date, the acceleration not valid and the instalments fallen due still owed; no
    text read decides another notice; OQ-106); readings finding « paid » in some and « nothing due » in others are
    undetermined (brief B2); (b) such a notice is no reason not to count an acceleration resting on another notice
    left without effect (claims more). Default a.
35. (review round 8) **On what a payment made in the delay goes once a later instalment has fallen due**, and a credit
    on the loan's interest (a correction, or an opening, below what was paid): on the interest of every instalment due
    first, as the pack books it (C. civ. 1343-1), or on the oldest instalment first (C. civ. 1342-10)? Read both ways;
    where they differ — the debtor paid at least what the notice claimed, but less than that plus the later instalment's
    interest —, the acceleration is undetermined (blocked, « à trancher », OQ-108); (b) as the pack books it alone: the
    acceleration counts although the debtor paid the sum the notice claimed (claims more); (c) the oldest instalment
    first alone: not counted, « réglé ». Default a. Review round 9: the same question when the pack pays another sum before
    the instalments claimed — the legal interest run since the receipt, the seller's late interest or indemnity.
36. (review round 9) **On which loan a payment naming none goes** when the file holds several and one's notice is
    running: C. civ. 1342-10 gives it to the due debt the debtor had the most interest in paying, which the file does not
    say (OQ-21). (a) Read on this loan first and on the others first, in whatever order of theirs or shared between
    them (review round 11), and what a payment leaves of the loan it names too (review round 10); where they differ, the acceleration is undetermined
    (blocked, « à trancher », OQ-108) until the payment's debt is known; (b) the pack's order alone, the loan issued first:
    the other loan's acceleration counts although the debtor may have paid what its notice claimed (claims more). The
    amounts booked follow the pack's order either way. Default a.

37. (on the stack; found on M3b-4, its founder question 20) **A prescription's start our records stop reading before
    it**: the file hors calcul or our servicing ended before the first unpaid instalment is read, no date is given unless
    the acceleration came first (OQ-121; claims less); (b) the acceleration's date, a possibly later start (claims more).
    Default a. Fix round 5: the same where our opening owes a late interest, which it dates to no instalment; fix round 6:
    or a capital beyond the table a rescheduling put in place, or where a correction adds such a sum.
38. (on the stack) **A refund of ours the debtor's bank sent back unpaid**: while it was away from our account, was the
    debtor's payment undone (the bank had less of it) or not (he was never credited, so never paid back: Cass. 1re civ.
    23 juin 1993)? Read both ways for an acceleration's delay, undetermined where they differ (OQ-108; claims less);
    (b) as away alone, or never gone alone: one of them says « réglé », or counts, what the other does not. Default a.
39. (on the stack; M3b-4's founder question 19) **An imported table due first on the very day of a recorded
    rescheduling**: the table the agreement put in place, or the one it replaced on its first day? The import names no
    agreement. Read as replaced: nothing more is computed of the loan from that day, the file provisional, the card saying
    why (claims less); so is, since fix round 3, any table imported before the rescheduling was recorded, its own or not:
    it is asked for again; (b) a way for ops to say, at import, which agreement the table is of. Default a.
40. (on the stack) **A notice received before the loan was rescheduled**, and the acceleration that rests on it, once the
    rescheduling's table is the one recorded: the table then in force is no longer read, so what the notice claimed is not
    known. The acceleration is not counted, « à vérifier », the loan on the table agreed since, until one resting on a
    notice received since (OQ-108; claims less; CA
    Versailles 16 oct. 1998, 1996-6571, held so for a personal loan whose borrowers performed the agreement); (b) keep
    each table a loan had and read the notice on its own: the acceleration may count although the parties have since agreed
    another table (claims more; OQ-106's question of a waiver). Default a.
41. (on the stack) **Money paid before an instalment falls due**, no early repayment asked in writing — the day before, for
    example —, or beyond what the loan it names then owed: does it pay the next instalments as they fall due, or the
    capital left? A notice received since then claims nothing unpaid, or is left without effect (OQ-108, OQ-21; CA Paris
    20 nov. 2025, 24/16108, the first, for a consumer credit; TJ Le Havre 3 févr. 2025, 24/00730, the second, where the
    repayment was asked). Read both ways: the acceleration is undetermined where they differ, « à vérifier », and the card
    says how much of the payment is allocated to nothing (claims less); (b) it pays the next instalments: the notice found
    nothing due, and the figures should book it on them too (another rule than design §2.2 #17: a later slice);
    (c) it pays the capital left, none of them: the acceleration counts (claims more). Default a.

New open questions for COMPLIANCE §9: **OQ-106** (a later notice and a waiver of the acceleration), **OQ-107** (the
professional loan's prescription start), **OQ-108** (what regularises a notice: partial payments, instalments falling
due inside the delay, money pending), and from review round 1 **OQ-109** (a notice's delay ending on a closed day); on the
stack **OQ-121**, M3b-4's, as far as it concerns the professional loan;
OQ-58 cites the two decisions review round 1 read.
