# ADR-0015: Calculation engine and accrual posting (amends ADR-0005)

- Status: Started — the rates part is accepted with M3a-1 (2026-11-30), the rule-pack format with M3a-2; the engine,
  posting and décompte parts land with M3a-3 … M3c-3 (`docs/design/m3-calculation.md` §17) and are recorded here as
  they are built.
- Date: 2026-11-30
- Design: `docs/design/m3-calculation.md` (three-design panel and judge), §5.1, §6, §7, §13, §14; plans
  `docs/design/m3a-1-plan.md`, `docs/design/m3a-2-plan.md`. Founder decisions: §20 (pending; D5 is built as its
  default, below) and the M3a-2 plan's §6 (pending; built as their defaults).

## Context
M3 computes interest, penalties and indemnities from rule packs (ADR-0005), recorded facts and rate tables, and posts
them to the ledger (ADR-0012, ADR-0013). Every rate the engine reads must be the value a text published, with its
source, reproducible at any past date, and never guessed. The design (§6) settled the format; M3a-1 builds it, and the
data met two facts the design had not: the legal rates of every semester 2015-H1 → 2026-H2 could be read in full on
their arrêtés, and the ECB rate's primary source — the Official Journal C notices on EUR-Lex — gives the rate on the
first day of each month, never the day the ECB changed it.

## Decision — Rates (M3a-1)

### Data
- `public.rate_index`: three indices — `legal_rate_consumer_creditor` and `legal_rate_other` (CMF L313-2: two rates,
  one per semester) and `ecb_mro` (C. com. L441-10 II). `periodicity`: `semester` or `observation`.
- `public.rate_value`: one row per value, as published (`rate_percent numeric(9,6)`), with `rate_micro bigint` (integer
  micro-percent) generated from it — what the engine reads; no float anywhere. Each row carries its source title, URL,
  article, reference (JORF number, NOR, OJ reference), publication date, verbatim quote, a corrigendum when one corrected
  the source (title, URL, reference, date, quote: all or none), a note, and the day it was read.
- **Legal rates** are semester rows (1 January or 1 July, six months), each from its arrêté read in full on LibreJustice
  (article 1 quoted; 2024-H2, published as an extract, quoted whole). 2015-H1 → 2026-H2 are loaded; before 2015 (one
  single rate) nothing is. The engine never derives a legal rate from D313-1-A's formula.
- **The ECB rate is held as observations** (deviation from the design's « stored per change date »): one row per Official
  Journal C notice, for the one day it gives the rate (« X % on 1 <month> »; `valid_to = valid_from + 1`). The notices
  never print the ECB's change date, so a change-date interval would be derived, and an interval between two notices
  would show a false rate for the days between the ECB's change and the next notice. L441-10 II only needs the rates
  « en vigueur au 1er janvier » and « au 1er juillet », which are observations. All 30 quoted notices are loaded (2019-01
  → 2026-10, every 1 January and 1 July among them); four were corrected by a corrigendum (August, October, November
  2022, March 2023), loaded at the corrected value with both texts quoted; none of the 1 January / 1 July ones was. D5's
  default is met from EUR-Lex: `data-api.ecb.europa.eu` is not needed.
- **Append-only, supersede-only** (ADR-0012 pattern): `ENABLE ALWAYS` triggers refuse UPDATE, DELETE and TRUNCATE on both
  tables. A correction is a new row of the same index and period at the next `revision`, with a `reason`, superseding
  one row once (`supersedes_id` unique; a statement-level guard checks the period and the revision). The originals of an
  index never overlap (exclusion), so neither do the current rows.
- **« As known at »**: `recorded_at` is the inserting transaction's time, forced by a trigger; a lookup at `known_at`
  sees the rows recorded by then and, of a chain, the latest revision recorded by then.
- **Access:** global reference data, the same for every tenant: read by every signed-in user (RLS `auth.uid() is not
  null`), not by anon; no API role (anon, authenticated, service role) holds a write privilege — only migrations write.
  No change-log trigger: the rows are append-only and the supersede chain is their history.

### Authoring and loading
- `worker/rate_tables/legal_rate.yaml` and `ecb_mro.yaml` (schema `rate-table/1`), one entry per value. The loader
  (`collectoo_worker.rate_tables`) refuses a float scalar anywhere and an unquoted `rate_percent`, unknown keys,
  incomplete entries (every key required, `null` where nothing applies), and a value its quote does not print — the
  legal value after « 1° » or « 2° » for the semester the quote names, the ECB value « X % on 1 <month> <year> » for its
  own day (the corrigendum's « read » value when one exists) — and reports every error of a file together.
- **`make rates`** renders the entries into each migration's generated block (`-- BEGIN make rates` … `-- END make
  rates`, one key comment per row); entries in no block go into the migration named by `INTO=`, which must be the
  latest migration. The `py` CI job runs it and fails on any diff: an entry deleted, an entry without a migration, a
  generated row edited by hand. A committed entry edited re-renders its migration, which production has applied and
  never re-applies: the `db` job refuses any change, rename or removal of a migration that is on `main`
  (`scripts/check-migration-order.sh`; review CDU-1). Forward-only: a correction is a new revision and the next
  semester a new entry, each in a new migration with its own block; `rate_value.id` is the UUID v5 of
  `rate_value:<index>:<valid_from>:r<revision>`, so the Python book and the database name a row alike.

### Lookup
- Every M3 index is read per semester. `RateBook.value(index, day, known_at)` (`collectoo_worker.engine.rates`, pure: no
  I/O, no clock, no float) returns the current row covering the first day of the day's semester — the arrêté's value for
  a legal rate; the 1 January / 1 July observation for the ECB rate — as a `Rate` (index, semester, integer micro-percent,
  row id, revision, period), or `Missing(index, semester)`. Never a guess, a carry-over or an interpolation.
- The SQL twin `private.rate_at(index, day, known_at)` (service role; `enable_seqscan = off`) finds the row by its key
  (index, first day) and agrees with the book on 10,000 random draws (CI parity, Missing and « as known at » included).

### Missing semester (design §6.5)
- `public.rate_semesters_missing(today)` (invoker) lists, per index, today's semester when it has no row (P0) and, from 1
  June / 1 December, the next one when it has none. `private.reference_data_alerts` (redefined, same signature) turns
  each into a `rate_next_semester_missing` row, so every servicer's nightly checks raise it on « Contrôles » (« Taux du
  1ᵉʳ semestre 2027 non chargé », « (prioritaire) » from 1 January); the back-office « Taux » page shows the same as a
  banner. The Python tripwire (`missing_semesters`) is the same rule and the CI compares them.
- Engine behaviour on `Missing` (a stream stops at the last known day; the file is `provisional`) is built with the
  engine (M3a-4, M3b-1).

### « Taux »
- Read-only page `/backoffice/taux` for every staff member: per index, semester by semester (the latest four open, the
  rest folded), each value with its source link, reference, dates and verbatim quote; a semester without a row reads
  « Non chargé »; the ECB section states what the notices give and do not give, and folds the other monthly notices.
  Rates are never typed in the UI.

### Review round 1 (2026-11-30)
- **A migration on `main` never changes** (CDU-1, medium): `make rates` re-renders a block when a committed entry is
  edited, and production never re-applies an applied version, so the `py` job's diff alone let an edit reach every
  fresh reset and the YAML but never production. The `db` job's `scripts/check-migration-order.sh` now also fails when
  a migration file of `main` is changed, renamed or removed (`worker/tests/test_migration_order.py`), and `make rates`
  refuses an `INTO=` that is not the latest migration. A correction is a new revision in a new migration.
- « Taux »: the ECB note states L441-10 II in full (the default penalty rate is the ECB rate plus 10 points; the values
  shown are the ECB's); each history line names the reason of the row that corrected it; the banner names the missing
  indices. Tests now assert each loader rule's own message, a same-period correction of another index is refused by the
  book and by the guard (pgTAP), and the source-consistency checks (DL-2) are deferred with a default (plan §5 item 4).

## Decision — Rule packs (M3a-2)

Amends ADR-0005 (the path, activation, `applies_by`). Plan `docs/design/m3a-2-plan.md`. This slice builds the format
and its guards; it ships **no rule pack** (the first, `b2b_invoice.commercial_b2b`, comes with M3b-1). The packs that
exercise the loader are test fixtures (`worker/tests/fixtures/rule_packs/`), never in `worker/rule_packs/`, never in a
migration, never activated, each reference quoted word for word from design §3.1 (a test compares them).

### Format
- One file per version: `worker/rule_packs/<claim_type>.<legal_regime>/<effective_from>.r<revision>.yaml`, schema
  `rule-pack/1`. Only directories named `<claim_type>.<legal_regime>` are claim-type packs; `vat/` and `remittance/`
  (M2c, their own loader) are not read. Inside a pack directory every file must match the name, and the name must be
  the pack and version the file holds (`file_name`).
- The **vocabulary is code**: `collectoo_worker.engine.packs` (claim types, regimes, components and families, the
  regime whitelist of design §5.3, event kinds, input paths, day counts) and the JSON Schema
  `collectoo_worker/engine/rule-pack-1.schema.json` (draft 2020-12, `additionalProperties: false` everywhere but
  `allocation`, which rule 8 closes with its own error). Normalised from design §7.2–§7.5: lists for `stop` and
  `until`, full input paths (`contract_terms.late_rate_percent`), `by_input` with `cases`, a `ref` on every stream,
  stop, charge, limitation, allocation, capitalisation, component, L313-3 step and event condition of a charge
  (`unless: {event: …}`). Not yet on the entries of `until`, `start` and `hors_calcul_if` (left open, below).
- Two time axes (§7.1): `effective_from` + `applies_by` (law time) and `revision` (knowledge time). A version applies
  from its `effective_from` until the next version's, so versions of a pack never overlap; only revisions share a date,
  and a revision follows its predecessor (`revision_order`, and a DB guard).

### Validation (§7.6; all errors of a file reported together, each with its file, path, reason and named code)
- Rule 2 first, on the YAML nodes before any value is read: `float_scalar`, `sexagesimal_scalar`, `integer_format`
  (`0x`, `017`, `+12`, `1_000`), `unquoted_percent` (`times`, `plus_pp`, `percent` not quoted; a plain « 8 % »),
  `boolean_word` (`yes`, `on`…), `non_iso_date` (a time, `26/04/2019`, `2019-4-26`, an impossible date such as
  `2019-02-30`), `duplicate_key`, `yaml_anchor` (an anchor `&`, its aliases `*` and any merge key `<<`: a value is
  written once, where it applies, so no key can be given twice through a merge), `yaml_tag` (any tag outside the YAML
  core schema: `!fr`, `!!python/…`, `!!binary`, `!!set`…), `mapping_key` (a key that is not a plain string). A file
  the scan refuses is reported with every scan error and nothing else (as `rate_tables`); should PyYAML still refuse
  what the scan let through, the file is refused as `yaml_syntax`, never with a traceback.
- Then the schema (rule 1, `schema`) and the semantic rules, together: references resolve with a URL, a read date and
  a quote, and every open question exists in COMPLIANCE §9 (rule 3); no interest in a stream base but
  `capitalised_interest` (4); no capitalisation for consumer credit and mortgage, none for B2B in v1, and none where
  the regime cannot post `capitalised_interest` or the pack does not declare it; where it is allowed (professional
  credit), only with `never_after` naming `collective_proceeding_opened` (C. com. L622-28), `requires_term:
  contract_terms.capitalisation_clause` (C. civ. 1343-2) and `coverage.contract_date_from` on or after 2016-10-01
  (ord. 2016-131 art. 9) (5, `capitalisation_forbidden`); components exist with their family, inside the regime's
  whitelist and the pack's, a stream posts an interest component and a charge an indemnity only, each only a component
  the pack declares (so the whitelist applies to everything the engine posts), no `recovery_fee` anywhere, a cost
  component declared only with `requires: enforceable_title` and **posted by no pack rule** (`cost_charge`: a cost is
  posted only from an act with its evidence, M3a-3, never from a pack amount, CPCE L111-8 al. 2 and L312-38 « … à
  l'exclusion de tout remboursement forfaitaire de frais de recouvrement »), the D312-16 indemnity only as 8 % of
  `capital_after_last_due_instalment` at the acceleration (`at_date: acceleration`; `statutory_indemnity_amount`), once,
  at `{event: acceleration}`, never per item nor on an item condition (`when`) (`indemnity_frequency`), one stream
  per interest component (`stream_multiplicity`) and one charge per indemnity (`indemnity_multiplicity`) (6); the €40
  only for
  `commercial_b2b`, as 4 000 minor units in EUR (7, `flat_indemnity_amount` for the figure), once per late claim item:
  `per: claim_item`, `when: item_paid_or_open_after_due_date`, `at` anchored on `item.due_date` (`indemnity_frequency`;
  CJUE C-370/21 pts 25-26, OQ-56); no allocation key beyond `accessory_rank`, `unclassified`, `not_yet_due_capital`
  (8); the L313-3 step only on a plain legal-rate stream (9); contractual and statutory indemnities only with
  `requires_event: [formal_notice]` (10); a contractual indemnity only with `requires_term:
  contract_terms.contractual_indemnity` (`contractual_indemnity_clause`) and at the clause's own percentage,
  `percent_of: {term: contract_terms.contractual_indemnity.percent, …}`, never a fixed amount or a pack percentage,
  of a base of principal and échu interest only (design §3.3 #1: never the indemnity itself, another indemnity, a cost
  or the seller's unclassified openings `other_balances`, `balancing_line`) read at the acceleration (`at_date:
  acceleration`) (`contractual_indemnity_amount`) (10, C. civ. 1231-5 al. 1), posted once at `{event: acceleration}`,
  never per item nor on an item condition (`indemnity_frequency`; design §3.2 « One-off », §7.4; review round 3); no
  acknowledgement interrupting or restarting a
  forclusion, which restarts only after `rescheduling`, `surendettement_measures` (C. conso R312-35) or
  `court_claim_filed` (C. civ. 2241) (11, `forclusion_restart`), and a prescription restarts only after
  `acknowledgement` (C. civ. 2240) or `court_claim_filed` (2241) (11, `prescription_restart`); no 360-day year for a
  consumer, and a consumer-credit pack refuses every 360-day contract basis (12); every index exists (13);
  `applies_by` and `transitional_ref` (14); no `status`/`validated*` key (15); a known claim type and regime, unique
  rule ids.
- **Not validated in M3a-2** (a pack breaking them loads; each rests on its pack's golden cases): the L622-28 opening
  stop on every interest stream (M3b-1, M3b-3), the L722-14 stop on every consumer stream (M3b-2, M3b-4), the consumer
  late interest at the loan rate on capital only (L312-39, INT-06, OQ-62; M3b-4), a B2C legal interest starting from a
  `formal_notice` (C. civ. 1231-6, design §3.3 #8; M3b-2), and the calendar year for consumers (Cass. 1re civ. 19 juin
  2013 « … sur la base de l'année civile »: 360-day bases are refused, ACT/365F is not; M3b-2, M3b-4); a charge's
  legal bars (the €40's L441-10 II opening bar, `seller_included` skip and `dispute` hold; D312-16's L722-14 bar;
  M3b-1, M3b-4) and the statutory constants a pack writes (the B2B first day, the €40's date offset, the limitation
  periods, a penalties base naming the €40; M3b-1, M3b-2, M3b-4). Default: each becomes a validator with its named
  error and failing fixture in the slice that ships the first pack it binds, before that pack is committed (« Left
  open »).
- One failing fixture per rule and per named error (`worker/tests/fixtures/rule_packs/invalid_cases.yaml`): each fails
  with exactly its error; with its validator removed it loads or fails otherwise (checked by suppressing each code).
- `compute_sha256` = sha256 of the canonical JSON without labels, references, open questions, notes and the revision
  (design §7.7.4: only its change restates files); `document_sha256` = the file's bytes.

### Generated migrations (`make rule-packs`; §7.7.1)
- One forward-only migration per new version, named `<timestamp>_rule_pack_<claim_type>_<legal_regime>_<yyyymmdd>_r<n>`,
  one minute after the latest migration: the pack's identity (once) and the version's row. `write` never rewrites
  the migration of a version that has one.
- CI's `py` job runs `python -m collectoo_worker.rule_packs check`: every version has exactly one migration identical
  to its rendering (`version_without_migration`, `committed_version_changed`, `version_deleted`,
  `version_in_two_migrations`), every file passes the validators, and no other migration's text writes a pack or a
  version row (`version_not_generated`: a migration without the generator's key line whose text inserts, copies or
  merges into `private.rule_pack` or `private.rule_pack_version`; review round 2). That scan is a reminder against a
  mistake, not a guard against a deliberate author (« Left open »). The `db` job's migration check refuses any edit
  of a migration on main, so even a YAML and its migration edited together never reach production.
- Consequences: the renderer and `rule-pack/1` are frozen once a version is committed (a change of either re-renders
  committed versions and fails the check: it would be a new schema or renderer version); an open question a committed
  pack cites is never removed from COMPLIANCE §9 (answered questions stay listed).

### Tables
- `private.rule_pack`, `private.rule_pack_version`: meant to be written by generated migrations only (a hand-written
  one is flagged by `version_not_generated`, a reminder; no API role holds a write privilege; the service role
  reads). **A version row never changes once inserted** (ALWAYS triggers; deviation from
  design §5.1, which put one-time activation columns on it); unique (pack, date, revision) and document hash; the
  content agrees with the columns and every number in it is written as a plain integer
  (`private.jsonb_numbers_are_integers`, on the stored text: `4000.0`, `10.000` and `2.50e1` are refused, which a
  reader would get back as floats; `1e2` is stored as the integer `100`); a revision needs its predecessor; every
  index read exists.
- `public.rule_pack_validation`: VALIDATED is only such a row (never in the YAML or the hashed content), inserted by a
  migration from the founder's signed golden cases; insert-only; read by servicer staff at aal2 (global reference
  data). `validated_by` must be a name in Latin script (no digit, no other script's look-alike such as a Cyrillic
  « С ») naming neither Claude, Anthropic, a model nor an assistant. **That check is a reminder, not a guard:** whoever
  writes the migration writes the name (a Latin look-alike or another wording passes), so M3a-4 ties each row to the
  founder's signed `SIGNOFF.yaml` in CI (left open). **This slice inserts none.**

### Activation (§7.7.3) and the dry-run stub
- **Per servicer** (deviation from §5.1's columns): `private.rule_pack_activation` (servicer, version, dry run,
  validation, admin, reason), insert-only, one row per (servicer, version). One servicer's admin never changes how
  another's files are computed, and a dry run replays one servicer's files (design §5.4 `engine_run.organization_id`).
- `public.activate_rule_pack_version(key, servicer, pack, version, dry run, reason)`: an admin of that servicer at
  aal2; idempotency key + request hash; the version must be the named pack's own; the dry run this servicer's, this
  version's, `completed`; the version validated (**stricter than §7.7**, which asks only the dry run: plan founder
  question 1, default built); not already active, no later revision of the date active. The activation row re-checks
  the dry run and the validation itself (BEFORE INSERT ALWAYS trigger). Marking files dirty comes with
  `engine_state` (M3a-3 / M3c-1).
- **The stub** `collectoo_worker.jobs.engine.dry_run` replays, computes and posts nothing: it records, through the
  only writer `private.record_rule_pack_dry_run` (service role), a dry run with outcome `no_engine` and the report
  « no engine yet », and returns its id. The recorder refuses every other outcome in this slice, so **no version can
  be activated** until the engine (M3a-4) and its real dry run exist; then a redefinition of the recorder accepts
  `completed` with the report §7.7.3 names (files, files changed, Σ Δ per family, restatements for review, blocked
  files), which a table check already requires.

### `account.rule_pack_code` (§4, §5.1)
- `claim_type_code || '.' || legal_regime`, set when the account leaves `staged` (the confirmation job's update; a
  BEFORE UPDATE OF status trigger whose WHEN skips every other update) and on a workable insert (seed, tests); never
  changed once set (nor its claim type or regime: CCD-01); null while staged; a check keeps it equal to the pair and
  another requires it on every workable account. No FK to `private.rule_pack`: a pack's row arrives with its first
  version. Back-filled by `private.backfill_account_rule_pack_codes()` in the migration.
- A timed path changed: the confirmation job's account update calls the trigger once per account (measured on the 50k
  boarding test, `docs/benchmarks/boarding.md`); the boarding commit inserts staged rows and calls nothing.

## Consequences
- Every rate the engine will post from is traceable to a quoted text and reproducible as known at any past moment.
- A rule pack reaches the database through its generated migration, rendered from a file the validators passed (CI
  flags another migration whose text writes a pack or a version row: a reminder against a mistake, not a guard against
  a deliberate author, for whom code review and the immutable version rows are the guard; « Left open »); once
  committed it never changes, and it computes nothing for a servicer until that servicer's admin activates it after a
  completed dry run and the founder's validation.
- New semesters need a reviewed change twice a year (the five arrêtés whose JORF publication was opened, 2025-H1 to
  2026-H2 and 2024-H2, were published between the 19th and the 30th of June or December — D313-1-A II sets no date —; the 1 January / 1 July OJ notices between the 2nd and the 6th); the alert makes the gap visible from 1 June / 1 December and P0 once the semester has begun. Until
  the 1 January notice is published, the B2B `no_clause` and `unknown` paths of the new semester are `Missing`.
- The ECB index cannot answer « the ECB rate on 15 July 2022 »: only the observed days. No M3 rule needs more.
- The `public` schema gains two reference tables and one invoker function (`rate_semesters_missing`), all read-only
  through the API.

### Review round 1 (2026-11-30)
- **A pack could post a cost** (law, medium): a charge could post `procedure_cost` or `enforcement_cost` as a fixed or
  percentage amount, a flat recovery fee under another name. Now a charge posts an indemnity only (`cost_charge`,
  three failing fixtures); ROADMAP M3-05 and COMPLIANCE CPCE-09 / INT-05 say exactly what is refused.
- **A forclusion could restart from an acknowledgement** (law, medium): `restart_after` was not checked. Now an
  acknowledgement there is `forclusion_acknowledgement` and any event but a rescheduling or measures
  `forclusion_restart` (R312-35).
- **Capitalisation after an opening judgment** (law, medium; design §3.3 #2), without the contract's clause or for
  contracts before 2016-10-01: each now `capitalisation_forbidden`, with its fixture (COMPLIANCE INT-04).
- Lows fixed: the €40 is 4 000 minor units and the D312-16 indemnity 8 % of the capital (named errors); a charge's
  event condition cites its text; anchors, aliases, merge keys, foreign tags, non-string keys and impossible dates are
  named errors, never a crash; the schema bounds amounts to `bigint` and revisions to `integer`; the DB refuses
  `4000.0`-style numbers; `validated_by` refuses more than « claude », with its limit written above; pgTAP 050 tests
  the activation row's own guard one attribute at a time, each content clause, and that the rule-pack triggers are
  ALWAYS (this role cannot set `session_replication_role`); fixtures for the validator paths that had none.
- Lows recorded with a default: the per-regime constraints above (« Not validated in M3a-2 »), the references not yet
  required (left open, below), the tie of a validation row to `SIGNOFF.yaml` (M3a-4).

### Review round 2 (2026-11-30)
Texts read on LibreJustice on 2026-11-30 for this round, beyond design §3.1: C. civ. 1231-5 al. 1 (version in force
since 2016-10-01) « Lorsque le contrat stipule que celui qui manquera de l'exécuter paiera une certaine somme à titre
de dommages et intérêts, il ne peut être alloué à l'autre partie une somme plus forte ni moindre. »; C. civ. 2231
(in force since 2008-06-19) « L'interruption efface le délai de prescription acquis. Elle fait courir un nouveau délai
de même durée que l'ancien. ». C. civ. 2220, 2240, 2241 and C. conso D312-16 were re-read and match §3.1's quotes.
- **An indemnity could be posted twice or on every item** (law, medium; new:indemnity-multiplicity): a second €40
  charge (€80 per late invoice), a second D312-16 charge (16 %), D312-16 per late instalment or on the capital at a
  rescheduling, and a second penalties stream all loaded. Now one charge per indemnity component
  (`indemnity_multiplicity`: the €40 once per late claim item, CJUE C-370/21 pt 26 « … pour chaque paiement non effectué
  à l'échéance … »; D312-16 one indemnity « Lorsque le prêteur exige le remboursement immédiat … »; the contract's
  indemnity the sum it stipulates, 1231-5 al. 1), one stream per interest component (`stream_multiplicity`: a second
  would accrue it twice for the same days), the €40 `per: claim_item`, `when: item_paid_or_open_after_due_date`, `at`
  anchored on the item's due date, and D312-16 at `{event: acceleration}`, never per item (`indemnity_frequency`), on
  the capital at the acceleration (`statutory_indemnity_amount`, `at_date`). The €40 on each late instalment of an
  invoice schedule (`items: [invoice, instalment]`, C-370/21 pt 25, OQ-56) and D312-16 `per: account` still load.
- **A contractual indemnity without the contract's clause** (law, medium; new:contractual-indemnity-without-clause): a
  pack could fix the indemnity itself (an amount, or a percentage) with or without `requires_term`. Now
  `requires_term: contract_terms.contractual_indemnity` (`contractual_indemnity_clause`) and the amount is the clause's
  own percentage, `percent_of.term: contract_terms.contractual_indemnity.percent` (`contractual_indemnity_amount`),
  per 1231-5 al. 1 and design §3.2 « per the clause », §7.4. Its rules are read once the pack declares the component
  (an undeclared one is refused as `component_not_allowed` alone).
- **A prescription could restart after any event** (law, medium; new:prescription-restart): `restart_after:
  [formal_notice]` or `[collective_proceeding_opened, judgment]` loaded. A restart is an interruption (2231), so a
  prescription restarts only after its quoted interrupting causes, an acknowledgement (2240) or a court claim (2241)
  (`prescription_restart`); a mise en demeure, an opening or a judgment are refused. No other cause of the code's
  section « Des causes d'interruption de la prescription » is encoded (no event kind; not read). **The forclusion
  rule was inconsistent with 2241** (« … interrompt le délai de prescription ainsi que le délai de forclusion. »): it
  refused `court_claim_filed` in a forclusion's `restart_after` while `interrupted_by` accepted it. A forclusion now
  restarts after a rescheduling or measures (R312-35) or a court claim (2241), never after an acknowledgement (2220).
- **A hand-written migration could insert a version** (low; new:hand-written-version-bypasses-validators): now
  `rule_packs check` refuses a migration without the generator's key line whose text writes `private.rule_pack` or
  `private.rule_pack_version` (`version_not_generated`: `insert into`, `copy`, `merge into`, any case, quoting,
  spacing, `only`, with or without the schema, read as written and with comments removed; a comment naming such an
  insert is refused too). Not seen: SQL assembled at run time from string pieces. Ten planted migrations are refused;
  DDL, reads and writes to the validation, dry-run and activation tables pass.
- Recorded with their defaults, not built (they bind the packs that ship in M3b; « Left open » below):
  new:charge-bars-not-required, new:statutory-constants, LR-5 (the per-regime constraints), LR-6 (rest: references
  on `until` / `start` / `hors_calcul_if` and `versions_read`), LR-9 (the SIGNOFF tie).
- Tests: 20 new failing fixtures and the verifier's 10 reproductions, each loading on 238e5f2; a forclusion restarting
  after a court claim, refused on 238e5f2, loads; the 10 planted migrations pass `check` on 238e5f2. 27 mutants (each
  new check removed or weakened, the forclusion set of 238e5f2, the scan's halves and its pattern) are each killed by
  their fixture or test.

### Review round 3 (2026-11-30)
No text read beyond round 2's: C. civ. 1231-5 al. 1 (quoted above) and design §3.2, §3.3 #1, §5.2, §7.4.
- **The contract's indemnity could be posted per item, at any event, on any base** (law, medium;
  new:contractual-indemnity-frequency-and-base): a `contractual_indemnity` charge `per: claim_item`, `when:
  item_paid_or_open_after_due_date`, `at: {anchor: item.due_date, offset_days: 1}` loaded, and so did one at `{event:
  judgment}`, one with `percent_of.at_date: judgment`, and bases holding the indemnity itself, `procedure_cost`,
  another regime's indemnity (`statutory_indemnity`, `b2b_flat_indemnity`) or the seller's unclassified openings
  (`other_balances`, `balancing_line`). Design §3.2 makes it a one-off « per the clause », §7.4 posts it once at
  `{event: acceleration}` on `[principal, contractual_interest]`, §3.3 #1 lets a percentage-charge base include échu
  interest. Now, as D312-16: `at: {event: acceleration}`, never `per: claim_item`, never an item condition `when`
  (`indemnity_frequency`), and `percent_of.at_date: acceleration` (`contractual_indemnity_amount`); its base holds
  only principal and interest-family components, the seller's declared interest (`accrued_interest`, « Intérêts échus
  déclarés par le cédant ») and capitalised interest included (`contractual_indemnity_amount` at each refused entry).
  D312-16 now also refuses an item condition `when` (same helper). The pro fixture states `at_date: acceleration`.
- **Founder question 5** (plan §6): the base is principal + échu interest (§3.3 #1), built; option (b) read the base
  from the clause (§5.2 `contractual_indemnity.base`), later with the professional-loan pack (M3b-3). Default: as
  built. A clause stipulating another frequency is not encoded either (§7.4's shape).
- **The hand-written-migration scan is a reminder, not a guard** (low; new:hand-written-scan-evasion): recorded in
  « Left open »; the sentences above (Generated migrations, Tables, Consequences, round 2) and the code's docstrings
  and message no longer claim more.
- Tests: 12 new failing fixtures (each exactly its error) and the verifier's 7 reproductions, each loading on 40be9fc;
  a base of principal and every échu interest, and the indemnity `per: account`, still load. 13 mutants (the
  contractual frequency call, the `at`, `per` and `when` checks, the base check removed, widened to indemnities, costs
  or unclassified, or skipping its first entry, the date check removed or accepting none, D312-16 without `when`,
  the contractual indemnity's `at` and `per` skipped) are each killed by their fixture. No SQL changed.

## Left open
- Public buyers (R2192-31) and any rule needing the ECB rate on another day: hors calcul (design §1).
- Pre-2015 legal rates and pre-2019 ECB rates: not loaded; a claim needing them is blocked.
- M3a-2: the DB side of the whitelist, the capitalisation refusal and the cost-title guard (`private.component_regime`,
  `LG009`) and the engine components in `public.ledger_component` come with M3a-3; the `rule_pack_version_id` of an
  engine entry belonging to the account's pack too. An index on `account.rule_pack_code` comes with the first read
  that needs it (the dry run). The fixtures' open questions are not re-checked against counsel's answers.
- M3a-2 (LR-6, rest): a `ref` is not yet required on the entries of `until` (the L722-14 end of schedule interest), `start` and
  `hors_calcul_if` (the schema now accepts one on every form), nor `versions_read` on a reference (only the fixtures'
  L441-10 and L722-14 carry it). Default: required with M3b-1, whose pack is the first committed, each reference read
  again in the version the pack encodes.
- M3a-2 (new:hand-written-scan-evasion): `version_not_generated` is a text scan of each migration, a reminder against
  a mistake, not a guard against a deliberate author: SQL assembled at run time (`execute 'insert into private.' ||
  …`), an insert through a view over the table or after renaming it, passes it (each tried on this tree). Code
  review of every migration and the immutable version rows (ALWAYS triggers; a version never changes once inserted)
  are the guard; activation also needs the founder's validation. Default: kept as a reminder; no parser is built.
- M3a-2: a validation row is not yet tied to the founder's signed `SIGNOFF.yaml` (LR-9). Default (M3a-4, with
  SIGNOFF): CI fails unless every migration inserting into `rule_pack_validation` matches a `SIGNOFF.yaml` whose
  golden-set sha256 equals the row's, signed by the founder.
- M3a-2 (LR-5): the per-regime constraints listed under « Not validated in M3a-2 » (the L622-28 opening stop on every
  interest stream, the L722-14 stop on every consumer stream, the consumer late interest at the loan rate on capital
  only, the B2C legal interest from a `formal_notice`, the consumer calendar year). Default: each becomes a validator
  with its named error and failing fixture in the slice that ships the first pack it binds (M3b-1 to M3b-4), before
  that pack is committed.
- M3a-2 (new:charge-bars-not-required): a charge's legal bars are not required. A €40 charge without its L441-10 II
  opening bar (« … le créancier ne peut invoquer le bénéfice de ces indemnités lorsque l'ouverture … »: `unless:
  {event: collective_proceeding_opened, on_or_before: item.due_date}`), its `seller_included` skip (OQ-56) or its
  `dispute` hold loads, and so does a D312-16 charge without `{event: surendettement_admissible, on_or_before:
  acceleration}` (L722-14, INT-11). Default: each bar required, with its named error and failing fixture, in M3b-1
  (the €40) and M3b-4 (D312-16) before the pack is committed; design §3.3 #5 and #6 also plan DB guards for them
  (M3a-3).
- M3a-2 (new:statutory-constants): the constants a pack writes are not checked against their texts: the B2B
  `conventions.first_day_offset` (L441-10 II « … exigibles le jour suivant la date de règlement … »: 1), the €40's
  `at.offset_days`, the limitation periods (R312-35 « dans les deux ans », L218-2 « … se prescrit par deux ans »), and
  a B2B penalties base naming `b2b_flat_indemnity` although its charge says `bears_interest: false`. Default: each
  checked against its quoted text, with its named error and failing fixture, in the slice that ships the pack it binds
  (M3b-1 B2B, M3b-2 B2C, M3b-4 consumer), before that pack is committed.
