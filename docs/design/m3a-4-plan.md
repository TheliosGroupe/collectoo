# M3a-4 « Engine core + golden harness » — plan (ROADMAP M3-03, M3-04 engine, M3-06, M3-12)

Design: `docs/design/m3-calculation.md` §8 (all of it), §9.1 and §9.3 (posting dates and the plan, pure), §12 (worked
examples), §14.1 (golden harness), §14.2 (properties 1–19, 23, 24), §17 row M3a-4, §18, §20 (pending: the defaults are
built, D1 days and D2 year-and-cents in particular). ADR-0005, ADR-0013 (the waterfall), ADR-0015. Base: `m3a-4` at
0f45a19 (= `main` 2f4a2da + M3a-3, PR #57). **Pure**: the engine computes and plans; it never reads or writes the
database (posting is M3c-1). **No migration.** No UI (§17 lists none).

## 0. What this slice builds, and what it does not

- `replay(facts, packs, book, through, …)`: one file replayed from its servicing start (earlier only for B2B pre-cut-off
  days the claim policy asks for), interleaving accrual, charges, capitalisation and the **unchanged** M2b waterfall
  at each cash date (§8.6), returning décompte lines, the target ledger at the posting dates, the target split of each
  cash event, statuses, limitation dates and the inputs hash.
- `plan(target, posted)`: the entries to reverse and to post so that the ledger equals the target (§9.3), and
  `apply(posted, plan)` (what posting would leave; for the properties and for M3c-1's tests).
- The golden harness (M3-12): YAML cases with a `conventions:` header, a readable line diff to the cent, the count of
  cases TO VALIDATE, and `SIGNOFF.yaml` with its CI tie to `rule_pack_validation` migrations.
- **Not here:** reading facts from the database and posting (M3c-1), `engine.dry_run` (M3c-1, with the recorder that
  accepts `completed`), restatement review and `alloc-2` in `payments.allocate` (M3c-2), the décompte document (M3c-3),
  the packs themselves (M3b-1…4: the cases run on the M3a-2 test fixtures), instalment items and the schedule import
  (M3b-3: the schedule here is an input list, rebuilt by a pure function for the examples and property 19).

## 1. Modules (`collectoo_worker.engine`, pure: no I/O, no clock, no float; `ENGINE_VERSION = "engine-1"`)

| Module | What |
|---|---|
| `numbers.py` | `round_half_up(num, den)` = `(2·num + den) // (2·den)` (num ≥ 0), percent text → integer micro-percent (more than six decimals refused), euros text ↔ minor units (more than two decimals refused), the exact segment amount `num/den` with `num = base × rate_micro × days`, `den = 100 × 10⁶ × basis` (§8.4) |
| `daycount.py` | `Conventions(first_day_offset 0\|1, year calendar\|ACT/365F\|ACT/360\|30/360\|30E/360, rounding half_up_per_line)`; days and basis per convention (calendar: 365 or 366 by the year of the days, a segment split only where the year length changes; 30E/360 and 30/360 by their own formula, §8.3); CPC 641 month and year arithmetic |
| `facts.py` | the replay's inputs as frozen dataclasses (items, openings, cash events, events with voids, holds, contract terms (terms-1), creditor terms, claim-policy versions, schedule lines, owner periods, close dates), their canonical order and JSON |
| `rating.py` | the pack's rate forms over `RateBook` (`term`, `index` with `times`/`plus_pp`, `lowest_of`, `one_of`, `by_input`, `floor_check`): integer micro-percent per day, exact; `Missing` → provisional; a missing input → blocked; the L313-3 step |
| `timeline.py` | economic segments: an open segment per (item, stream) extended while (base, rate, basis, state) stay equal (§8.2: merged, so a posting date, an equal rate row or a pack-version date never splits a line); lines rounded once; `cum(p)` for any date |
| `schedule.py` | the rebuilt French schedule (monthly rate = annual / 12, interest rounded per period, the last instalment adjusts; §8.3) and its lookups (capital after the last due instalment at a date) |
| `rules.py` | starts (due + offset; a notice's receipt; an effective acceleration), stops (`stop`, `suspend`, L622-28 `keep_if`), hors calcul, charges, capitalisation, pre-cut-off, claimed components |
| `l313_3.py` | the primitive (§8.5): step start = the day after `add_months_cpc641(enforceable_on, 2)` extended to the next working day (CPC 642, a calendar predicate given by the caller), reduced or waived by a `jex_decision`, legal-rate streams only, suspended during a 1343-5 delay |
| `limitation.py` | indicative prescription and forclusion dates per pack rule (interrupted date and uninterrupted date, OQ-67) |
| `replay.py` | the loop (§8.2 day order) and the result |
| `plan.py` | target entries, `plan`, `apply` |
| `hashing.py` | the inputs hash (§8.1) |
| `harness.py` | a golden case read from its parsed YAML, the run, the comparison and its French line diff |

Outside the engine (I/O): `collectoo_worker/golden.py` — finds the cases, reads them (the packs' YAML scan refuses
floats), loads the rate tables and the fixture packs, runs, renders the validation migration, `check` (CI) and the CLI
`python -m collectoo_worker.golden run|check`; `collectoo_worker/engine_bench.py` (timings).

## 2. Replay contract (§8.1, §8.2, §8.5, §8.6)

**Inputs** (`Facts`): account (legal regime, currency, servicing start and end, contract date), items (id, kind, issue
and due dates), openings and other non-engine deltas per (item, component, date), cash events (payment, direct payment,
netting: date, M2b order key, amount, designation, stored policy or none, return date), events (kind, date, item or
file, details, source, `voids`), holds (dispute: placed, lifted), contract terms (terms-1), creditor terms, claim-policy
versions, schedule lines, owner periods (creditor category), close dates, `party_public_body`. Plus the pack versions
active for the file, a `RateBook`, `through`, `known_at`, a conventions override (golden cases), a working-day
predicate (L313-3 only).

**Day order on D** (§8.2): accrue the days before D; schedule interest due on D; events dated D; charges due on D;
capitalisation on D; cash events on D in M2b order (booking date, then the order key, then the id); the posting point.
A segment is `[a, b)`; the payment day is not charged on what it paid (the base drops from D), a return raises the base
from its date. **Finding F3** (wording): §8.2's first sentence (« day d bears interest on what is owed after the cash
events of day d − 1 ») contradicts its second (« a payment on D stops interest on what it paid from D ») and §8.3
(« end = the day the base drops »), example 3 and CALCULATION_RULES §2: built as the second sentence.

**Rules** (each from the pack or a design § that quotes its text):
- starts: `anchor: item.due_date` → due + `first_day_offset`; `event: formal_notice, date: received_on` → the
  earliest live notice covering the item with a receipt date, + offset (a notice with no receipt date starts nothing,
  flagged, §14.1); `event: acceleration` with `requires` → only an acceleration naming a live notice whose
  `regularisation_days` had expired before it (§7.5; Cass. 1re civ. 3 juin 2015); **an event whose source is the tape
  starts nothing and triggers no charge** (§5.2, D8); a stream whose `enabled_if_absent` input is present is off; one
  with none of `requires_one_of` is blocked;
- the acceleration that fails the pack's `requires` is not effective for the pack's charges either (§2.2 #10: « late
  interest and D312-16 only after a recorded acceleration notice that gives a regularisation delay and has expired »);
  any recorded acceleration still ends `until` streams (claiming less);
- stops from the event date (`[S, ∞)`, never resumed); `suspend` (1343-5) over `[from, to]` inclusive, as M3a-3's guard;
  `keep_if` (L622-28: sauvegarde or redressement, loan term ≥ 1 year) keeps the stream at `keep_rate` on its
  non-interest base (L622-28 « … les intérêts échus de ces créances ne peuvent produire des intérêts. »);
- hors calcul (`hors_calcul_if`; pack coverage): nothing computed from its date; statuses `blocked` (an input missing,
  per item and component), `provisional` (a rate `Missing` from a day: the stream stops there), `hors_calcul`;
- charges dated `max(trigger, servicing start)`; before the cut-off only with the claim policy's `from_legal_start` and
  not seller-included (§8.5); dropped when dated in a stop interval, in a judge's delay or from hors calcul (§3.3 #6,
  M3a-3's guards); `hold_while` holds the charge while the hold is active at `through`, then it posts at its date;
  `unless`, `requires_term`, `requires_event` (a live notice on or before the charge), `exclusive_group` (one per
  group: D312-16 and D312-17 never add up);
- capitalisation (§8.5, OQ-63 default): at each anniversary of the first day of the stream whose base holds
  `capitalised_interest`, its unpaid interest of the elapsed year plus every other unpaid interest due for at least a
  year (payments take the oldest first) move to `capitalised_interest`; never on or after an opening, never without the
  contract's clause;
- pre-cut-off (§8.5): B2B with `pre_cutoff` and the policy's `from_legal_start`: from the first late day on the cut-off
  principal (never higher); otherwise streams start at the servicing start;
- claimed components (R124-3 1°, D3): only what the claim-policy version in force on the day claims (prospective
  versions; a waiver from origin removes a component from every earlier version: it only lowers); no policy → nothing.

**Allocation** (§8.6): at each cash date the slots are the replay's balances (interest of days < D, each open segment
rounded to D; charges due by D), capped per item (`cap_items`), the policy the pack's default then the stored or
client policy where `overridable`, then `for_regime`; `allocate` unchanged. Before an effective acceleration, capital
not yet due (the schedule's capital after the last due instalment) is held (`not_yet_due_capital`). A netting keeps
its given lines (OQ-68).

**Outputs**: segment lines (item, component, rule, from, to, days, basis, base, rate micro and its row ids, amount,
refs), schedule-interest lines, charge lines (base, percent, amount, held), capitalisation lines, allocations (lines,
remainder, cash total changed), balances and totals per family at `through`, statuses with reason codes, warnings
(below-floor CGV, notice without receipt, acceleration not justified), limitation dates, the target ledger at each
posting date P (§9.1: servicing start, cash dates live or reversed, charge and capitalisation dates, close dates, owner
boundaries, servicing end; ≤ `through`), the inputs hash (canonical JSON of every fact — voided events included —,
pack version ids and compute hashes, rate rows read, conventions, engine and alloc versions, `through`, `known_at`).

## 3. Plan contract (§9.3)

Target entries keyed `accrual @p`, `charge @date rule item`, `capitalisation @date item`; posted live engine entries
with the same keys. An entry whose lines equal the target's stays; any other is reversed at its own date and the
target posted at its date; zero lines post nothing. Allocations: a cash event whose target lines differ from its live
lines is restated at its date, automatic only when its cash total is unchanged (§10.2). Order as §9.4 (d). Identical
inputs → empty plan; hashes are never compared, lines are.

## 4. Golden harness (M3-12, §14.1)

`worker/tests/golden/<claim_type>/<case>.yaml`, schema `golden-case/1`:

```yaml
schema: golden-case/1
case: example-3.d1                  # = the file name
status: TO_VALIDATE                 # or {VALIDATED: {by, date, source}} — the founder only (design §14.1's
                                    # `on` is a boolean key in YAML 1.1: the scan refuses it)
source: "CALCULATION_RULES §6 example 3; design §12"
pack: {code: b2b_invoice.commercial_b2b, effective_from: 2019-04-26, revision: 1, from: fixture}   # or rule_packs
conventions: {first_day_offset: 1, year: calendar, rounding: half_up_per_line}
as_of: 2026-10-31
inputs: {account: …, owners: …, items: …, openings: …, cash: …, events: …, holds: …, contract_terms: …,
         creditor_terms: …, claim_policy: …, schedule: … | {rebuild: …}, rates: tables | [override rows]}
expected: {lines: […], charges: […], capitalisations: […], allocations: […], totals: {…}, statuses: […],
           limitation: […]}
```

Amounts are text euros (« 191.22 »; more than two decimals refused), rates text percent, dates ISO; the packs' YAML
scan refuses a float anywhere. Rate overrides only in synthetic cases (`status` must then stay TO_VALIDATE). The
runner compares every expected key; an actual line that no expected line names is reported too. Diff, one line per
difference: `F-2026-118 late_penalty 2026-06-15→2026-07-01 : attendu 24,92, obtenu 24,93`. `python -m
collectoo_worker.golden run` prints the diff and « N cas à valider ». **A new case needs no code**: the test collects
every `*.yaml` of a claim-type directory (a test writes one into a temporary tree and runs it).

**Both conventions** (§12, D1, D2): each example is two files, `example-N.d1.yaml` (`first_day_offset: 1`, `year:
calendar`) and `example-N.as-written.yaml` (`first_day_offset: 0`, `year: ACT/365F`: CALCULATION_RULES §2 as
written). Rounding is per line in both (the schema's only value; §12's « rounded once » comparison is a note, not a
convention). None of examples 1–4 crosses a leap year, so a 2024 case runs under both years to show D2.

## 5. SIGNOFF (§7.7.5, §14.1; M3a-2 « Left open » LR-9)

`worker/tests/golden/<claim_type>/SIGNOFF.yaml`, schema `golden-signoff/1`, shipped **unsigned** (`signoffs: []`):

```yaml
signoffs:
  - pack: b2b_invoice.commercial_b2b
    effective_from: 2019-04-26
    revision: 1
    cases: [{file: example-3.d1.yaml, sha256: …}, …]
    golden_set_sha256: …            # sha256 of the canonical JSON of the sorted [file, sha256] pairs
    signed_by: …                    # the founder's name — never Claude
    signed_on: 2026-12-15
    note: …
```

`collectoo_worker.golden check` (CI `py` job, and a pytest test on the real tree):
1. every SIGNOFF parses; its `golden_set_sha256` is the hash of its list; `signed_by` and `signed_on` are both set or
   both null, the name passes the same rule as `rule_pack_validation.validated_by` (Latin script; never Claude,
   Anthropic, a model or an assistant: a reminder, not proof);
2. a signed entry names a pack version under `worker/rule_packs/` (never a fixture), and each listed case whose bytes
   still have the listed hash is `VALIDATED` by the signer;
3. every `VALIDATED` case is listed, with its current sha256, in an entry signed by its `by`: a VALIDATED case's
   expected values cannot change unless the same commit sets it back to TO_VALIDATE (§14.1);
4. **the tie**: every migration whose text writes `rule_pack_validation` must contain, verbatim, the rendering of a
   signed entry (`-- make golden-signoff: <pack> <date> r<rev> <golden_set_sha256>` and its one insert: the version id,
   the golden-set hash, the case count, `validated_by` = `signed_by`, `validated_on` = `signed_on`, the note), and
   nothing else writing it (`validation_not_signed`). Like `version_not_generated`, a text scan: a reminder against a
   mistake, not a guard against a deliberate author.

## 6. Tests (written first, each seen failing for its reason)

| File | What |
|---|---|
| `tests/golden/{consumer_instalment_loan,professional_loan,b2b_invoice,b2c_invoice}/*.yaml` | examples 1–4 under both conventions; a 2024 leap-year segment under both years; a missing 2027-H1 rate (provisional); B2C without a notice and with a notice lacking its receipt (0, with the reason); the €40 with an opening on the due date and under a dispute hold; L722-14; a consumer acceleration without its notice (nothing added) |
| `test_engine_golden.py` | every case passes; the diff names item, component, period, expected and obtained to the cent; a case written into a temporary tree runs with no code; the TO VALIDATE count; floats and three-decimal amounts refused |
| `test_engine_numbers.py`, `test_engine_daycount.py` | properties 1, 11 (`Fraction` reference), 23 (CPC 641 against a reference), 24 (the generators reach 29 February, semester edges, month-end clamping, an event and a payment on one day); day counts per convention |
| `test_engine_properties.py` | properties 2–10, 12–18 on generated files over the four fixture packs |
| `test_engine_schedule.py` | property 19; the rebuilt schedules equal examples 1 and 2's extracts |
| `test_engine_rules.py` | one unit test per event and rule (starts, stops, suspend, keep, hors calcul, charges, capitalisation, pre-cut-off, claimed components, L313-3 with a JEX reduction and a delay, the limitation table) |
| `test_engine_plan.py` | the plan's keep / reverse / post, the §9.4 order, allocation restatements and the review flag |
| `test_golden_signoff.py` | §5 rules 1–4, each refused in a temporary tree with its named error; the real tree passes |
| `test_engine_static.py` | no float, float literal, clock, I/O, network, DB or LLM import in `engine/` (and its own control) |

Hypothesis: CI's profile (no registered profile: Hypothesis defaults, per-test `max_examples`, `deadline=None`).

## 7. Findings on §12 (reported, not fudged)

- **F1 — example 1.** Instalment #33 falls due on 2025-12-05 (first due 2023-04-05, monthly), before the acceleration
  of 2025-12-10. Under the rules as written (schedule interest until the acceleration; D312-16 on the capital after
  the last due instalment) #33's interest (18,01 €) is échu and the D312-16 base is 3 385,76 € (270,86 €), not
  3 602,60 € (288,21 €). The rebuilt schedule matches the example's extract to the cent, so it is the example that
  skipped #33. Built: the rules → **4 658,15 €** under D1 (design §12: 4 657,49 €) and **4 658,85 €** as written
  (4 658,19 €). The cases carry the rules' figures, TO VALIDATE, with the design's figure and the cause in a note.
- **F2 — example 2 under D1.** §8.2 makes a segment per (item, stream) on the summed base, so after the capitalisation
  the late stream has one line, 21 037,28 € × 7,20 % × 30/365 = **124,49 €**; §12 rounds the capital and the
  capitalised interest separately (115,76 + 8,74 = 124,50 €). Built as §8.2 → **22 143,22 €** (§12: 22 143,23 €). As
  written (31 days) both give 128,64 € → 22 147,37 €.
- **F3** — §8.2's wording, above.
- Examples 3 and 4 reproduce §12 under both conventions: 7 455,54 / 7 458,20 € and 486,80 / 486,84 €. Example 3's
  clause « 3 × the legal rate » is not a fixed CGV rate, so the case uses `penalty_clause: unknown` (the lower of 3 ×
  legal and ECB + 10: 7,86 % then 8,25 %, as the example).

## 8. Size

Estimated non-test lines: engine ≈ 2,100 (replay 550, rules 400, rating 200, timeline 150, plan 170, harness 260,
others 370), `golden.py` ≈ 300, bench ≈ 80: **about 2,500**, at the target. Docs apart. If split: M3a-4a (numbers,
day counts, rating, timeline, schedule, plan) and M3a-4b (rules, replay, harness, SIGNOFF).

## 9. Founder questions (defaults built)

1. **Example 1 (F1).** Correct CALCULATION_RULES §6 example 1 to include #33 (4 658,15 € under D1), or move its
   acceleration before 2025-12-05? Default: include #33 (the rules as built); your real décomptes decide.
2. **One line per stream (F2).** A stream's line is on its whole base (capital + capitalised interest), 124,49 €; (b)
   one line per base component, 124,50 €, as §12. Default: as built.
3. **D2 cents.** Each line rounded to the cent (built); a « rounded once per period » alternative is not a convention a
   pack can name. Default: per line.
4. **Example 3's clause** « 3 × the legal rate » is recorded as « inconnue » (same rates); a clause in that form
   cannot be recorded as a CGV rate. Default: as built until M3b-1.
5. **Acceleration and D312-16.** An acceleration without its expired notice adds neither late interest nor the 8 %
   (§2.2 #10), but still ends the schedule interest (claiming less). Default: as built.
6. **Tape events.** A notice or an acceleration known only from the tape starts nothing and adds no charge (§5.2, D8).
   Default: as built.
7. **Several pack versions with different rules over one file's period:** the file is blocked until M3b handles
   version changes (equal rules: one version, so a no-op version restates nothing). Default: as built.
8. **The 1343-2 year around 29 February (verifier lows, OQ-63).** Interest « dus au moins pour une année entière »:
   a year counted from the first day (1 March 2023 → 1 March 2024) or, by CPC 641, from the trigger (an acceleration
   on 28 February 2023 → 28 February 2024, so 29 February 2024)? And a 29 February first day in a year without one:
   28 February or 1 March? Default built: the later count each time — 1 March 2024 in the first case, 1 March in the
   second, and each later year from the previous capitalisation (a 29 February first day capitalises on 1 March every
   year, 2028 included). One day of interest on interest less than the other readings.

## 10. As built (differences from this plan)

- **Size.** About 4,100 non-test lines (replay 1,230, harness 730, golden 480, rules 340, bench 240, the others 980)
  against the 2,500 estimated: the replay carries the day order, the allocation slots and the dirty-day set of the
  performance work; the harness reads every fact kind and prints a French diff line per mismatch. Not split: the
  modules are separate files, each with its own tests.
- **Status key.** A case's `status: {state: VALIDATED, by, date, source}` uses `date`, not §14.1's `on` (a YAML 1.1
  boolean the pack scanner refuses).
- **Large file.** Design §15's p99 of 20 ms for a 200-invoice file is not met (median 106 ms; docs/benchmarks/engine.md):
  two thirds is the unchanged M2b waterfall run per payment. The nightly estimate (≈ 27 s for 50,000 files) is met.
- **Golden cases.** 18 cases, every one `TO VALIDATE` (25 after review round 1, §11); the four `SIGNOFF.yaml` are unsigned
  templates (`signoffs: []`).
- **Several loans in one file** (verifier lows, §11): the schedule's `until`, the capitalisation's `never_after` and
  the limitation's acceleration anchor read the loan's events and the file's (an opening or an admissibility is the
  debtor's: `facts.check` refuses one tagged to a claim); an event-anchored charge (D312-16, the
  contractual indemnity) is still computed on the first loan only (claiming less; ADR-0015 « Left open »).

## 11. Review round 1 (2026-11-30; ADR-0015 « M3a-4 review round 1 »)

What changed against §2, each tests first and with a mutant:
- **Stops**: a judge's delay suspends every stream but legal interest at the base rate, whatever the pack lists (OQ-59
  default); schedule interest keeps falling due after an opening where the pack's opening stop keeps a long loan's contract
  rate (`PointLine.kept`); an instalment due on the acceleration day is échu (the `until` limit is strict).
- **Hors calcul**: also, for every pack, a judgment, surendettement measures, an interest forfeiture, a reduced-rate or
  capital-first order, a variable or actuarial rate (`rules.UNIVERSAL_HORS_CALCUL`, design §1, D11).
- **Starts from a notice**: only for a sum due before its receipt (`notice_before_due_date`; on a loan, the capital due
  then; OQ-102).
- **Allocation**: a loan's capital not yet due is held before an effective acceleration whatever the pack says (§8.6
  step 1).
- **Capitalisation**: the year counted from the day before the first day (CPC 641; 29 February → 1 March). Verifier
  lows: that count put a 1 March first day's capitalisation on 29 February of a leap year, a day early; built
  `daycount.a_year_after`, the later of the counts from the first day and from the day before it, from the first day
  then from each capitalisation (§9 question 8).
- **Inputs**: `ClaimPolicy.version` orders two versions of one day; the same day and version, or two owner periods from one
  day, are refused; a pack's `refuse_day_counts` refuses the conventions too.
- **Plan**: a restated allocation the target empties is a cash-total change (`review`).
- **Harness and SIGNOFF**: closed expected keys per section; a capitalisation diff in euros; the SIGNOFF tie looks for a
  rendering outside comments and refuses a quoted date or revision; the static test bans `/`, a negative power and a clock
  under any module name (verifier lows: also `math`, `cmath`, `statistics`, `operator`, `pow` and `__truediv__`).
- **Verifier lows, per loan**: the schedule's `until`, the capitalisation's `never_after` and the limitation's
  acceleration anchor read the loan's events and the file's (an acceleration of L-1 no longer drops L-2's schedule
  interest); two boundary tests (a payment on the acceleration day, a tape notice before the recorded one).
- **Golden cases**: seven more (25), each computed by hand in exact fractions and failing on the build commit:
  `judicial-delay`, `acceleration-on-a-due-date` (consumer loan), `judgment`, `notice-before-due-date` (B2C),
  `legal-interest-before-acceleration`, `payment-before-acceleration`, `capital-first-order` (professional loan).
