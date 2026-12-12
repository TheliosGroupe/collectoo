# ADR-0015: Calculation engine and accrual posting (amends ADR-0005)

- Status: Started — the rates part is accepted with M3a-1 (2026-11-30), the rule-pack format with M3a-2, the facts and
  the ledger vocabulary with M3a-3, the engine core and the golden harness with M3a-4; posting and the décompte land with
  M3b-1 … M3c-3 (`docs/design/m3-calculation.md` §17) and are recorded here as they are built.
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

## Decision — Facts and ledger vocabulary (M3a-3)

Plan `docs/design/m3a-3-plan.md`; design §3.3, §5.2–§5.4, §9.4, §13; migration `20261207090000_calc_facts.sql`. Nothing
posts an engine entry yet (the engine comes with M3a-4, posting with M3c-1): this slice builds the facts the engine will
read and the walls its postings will meet.

### Facts per file (design §5.2)
- `public.account_event` (14 kinds, details per kind in `private.account_event_details_ok`), `contract_terms` (schema
  terms-1 in `private.contract_terms_ok`, the Python twin `collectoo_worker.engine.terms`, a property test compares them),
  `creditor_terms` (the client's CGV clause by invoice issue date), `claim_policy` (the accessories a mandate claims),
  `enforceable_title`, `schedule_line`, `party.public_body`. Each: tenant columns copied from the file by an ALWAYS trigger
  (never trusted), the file confirmed, the author and time forced, evidence (a document of the file's client, or a tape's
  batch and row), append-only (ALWAYS), the change log, RLS read by the portfolio's staff and the client's members, no
  write privilege for any API role. A correction is a void (events) or a superseding row (terms), with a reason.
- **The file by its primary key** (deviation): the fact tables reference `account (id)`, not its tenant key: the tenant
  columns come from the file (trigger), and the composite key's check was planned on `account_client_idx` in the reads
  test — a read of the client's files per inserted row, quadratic at a 50k confirmation.
- Commands at aal2 with an idempotency key, a request hash and compare and set (`record_account_event`,
  `void_account_event`, `record_hold_legal_date`, `record_contract_terms`, `record_enforceable_title`,
  `set_party_public_body` for admins and ops managers; `record_creditor_terms`, `set_claim_policy` for admins). An
  admissibility or an opening is never recorded without its hold (`record_account_event` refuses them), so a legal stop
  always comes with the hold that blocks allocation (L722-5, L622-7).
- **Claim policy** (R124-3 1°; D3): versions per scope, prospective (from tomorrow at the earliest: never re-allocating an
  earlier payment); a waiver from origin is the only retroactive instruction, dated from the scope's first version and
  claiming a subset of every earlier version. No row: principal and the seller's figures only.
- **CGV as a mandate document** (deviation, plan founder question 3): the evidence of `creditor_terms` is a client document
  of kind `mandate_document` (the mandate or an annex).
- **Tape facts at confirmation** (design §5.2 « Boarding »): new mapping targets `event.formal_notice.sent_on`,
  `.received_on`, `event.acceleration.date`, `terms.contract_rate_percent`, `terms.late_rate_percent` (type `rate`, a
  percentage as written). Validation refuses a date in the future, a receipt before the sending, a bad rate and two values
  for one account; staging keeps one `account_fact` row per account; `private.board_tape_facts` writes the facts when the
  batch is confirmed (`complete_batch_confirmation`, redefined), once the batch can no longer be undone by its hard delete.
  A tape's date alone adds no charge and no late interest (design §7.5, D8). The EU tape's terms (3.14 …) stay in
  `eba.t3_loan` until the loan packs read them (M3b-3, M3b-4).

### Holds and their legal dates (§2.2 #11, R11)
- `account_event.account_hold_id` ties a `surendettement_admissible` or `collective_proceeding_opened` event to its hold.
  `place_account_hold` takes `p_legal_date` and `p_event_details` (defaults: dropped and re-created, every six-argument
  call unchanged, the request hash of such a call unchanged) and writes the event with the hold.
- `private.engine_state` (design §5.4) carries one status here: `blocked` with `legal_date_missing` (the holds of those two
  kinds, active or lifted, without a live event), kept true by statement triggers on `account_hold` and `account_event`
  (`private.refresh_legal_dates`). The migration marks every such hold recorded before (R11). Dirty marking (§5.5) comes
  with M3c-1, as §17 lists it.

### Ledger vocabulary and `LG010`
- The ten components and three entry types of §5.3; `private.component_regime` = `engine.packs.REGIME_WHITELIST` (a test
  compares them); `ledger_entry_engine_meta` (an engine entry has its engine version, inputs hash, rule-pack version, source
  `engine` and file).
- **`LG010`, not the design's `LG009`** (deviation): M2c-7a took `LG009` for the remitted-reversal cover. Python
  `EngineGuardError`. The guard is the posting guard's (`private.ledger_posting_guard`, redefined: its one join, the same
  LG002 refusals, and whether the statement holds a receivable line of an engine entry or a correction); when it does, the
  engine pass `private.ledger_engine_faults` (every read by its key, `enable_seqscan` off, voids and supersedes probed
  through non-inlined functions — an anti-join was planned over the whole of `account_event` per line in the reads test)
  refuses, with its text: a version of another pack; a capitalisation on a consumer file or after an opening; a charge on
  or after an admissibility or an opening, or inside a judge's delay; a component outside the regime's whitelist; an
  engine component raised outside an engine entry (deviation: a correction may lower one — a direct payment — never raise
  one); the shapes of the three types; a cost without an enforceable title on or before the entry and the act as its
  source; the €40 off its rules (euros, 4 000, a due date, once per item net of reversals, no opening on or before the due
  date, no dispute hold, not seller-included). COMPLIANCE CPCE-09, INT-04, INT-05, INT-06, INT-08, INT-10, INT-11, INT-12.
- **Stops for accruals with M3c-1** (deviation): an accrual dated p covers the days before p (§9.1), so its date proves
  nothing; the stop guard on accruals reads the `accrual_segment` rows that come with posting.
- `ledger_post` still posts corrections only (pgTAP asserts it refuses the three engine types).
- **`ledger_post_set` takes reversal rows** (§9.4 d): a row of type `reversal` names the entry it reverses and nothing
  else; `private.ledger_post_set_reversals` (keyed, `enable_seqscan` off) derives its scope and its lines, negated, on the
  same ledger accounts, with `ledger_reverse`'s refusals. Engine entries and reversal rows take the allocation lock. A
  restatement set (allocation reversed, accrual reversed and re-posted, allocation re-posted) passes in one call; the
  accrual's reversal alone fails with LG007 (I6) — the order the design documents. The request hash gains the two new
  columns only when set, so every earlier request keeps its hash.
- **`private.check_allocation_lines()`** (§9.4 c): the item as a whole (LG007) and C. civ. 1343-1 (LG006), moved verbatim
  from `post_allocations` (redefined: it fills `pg_temp._cal_line` where it ran them), plus the line's file, currency and
  servicing start (`private.allocation_lines_scope_check`, keyed). A Hypothesis test compares it with the inline code on
  random files and plans: the same accept or refuse, SQLSTATE and message.

### « Accessoires réclamés » (§13)
- On the client page, per mandate: the policy in words and, for an admin, a form with one explicit choice per component
  (« Réclamé » / « Non réclamé », nothing pre-selected), the treatment before our cut-off, the clause and its document,
  from tomorrow; and the client's « Taux des pénalités (CGV) » (a CGV rate as written, « pas de clause », « inconnue »).
  Rates are read as text (`::text`), never a JS number. Screenshots `m3-mandate-accessories` (mobile + desktop).

## Decision — Engine core and golden harness (M3a-4)

Plan `docs/design/m3a-4-plan.md`; design §8 (all), §9.1 and §9.3 (pure), §12, §14.1, §14.2, §17 row M3a-4. **Pure**: the
engine computes and plans; it never reads or writes the database (posting is M3c-1). No migration.

### The replay (`collectoo_worker.engine`, `engine-1`)
- `replay(facts, packs, book, through, known_at, conventions, working_day)` replays one file from its servicing start —
  earlier only for the pre-cut-off days a B2B claim policy asks for — to `through`. Modules: `numbers` (half-up once in
  exact integers, design §8.4), `daycount` (conventions; calendar, ACT/365F, ACT/360, 30/360, 30E/360; CPC 641 month
  arithmetic), `facts` (the inputs), `rating` (the pack's rate forms over `RateBook`), `timeline` (open segments),
  `schedule` (the rebuilt French schedule), `rules` (starts, stops, hors calcul, claims, the version), `l313_3`,
  `limitation`, `replay`, `plan`, `hashing`, `harness`. A static test bans float, clocks, I/O, the database, the network
  and any LLM import from the package.
- **Day order** (§8.2): the days before D, schedule interest due on D, charges due on D, capitalisation on D, cash events
  on D (M2b order), then each stream's value for D onward from what is owed after all of it. **Deviation from §8.2's
  wording**: its first sentence (« day d bears interest on what is owed after the cash events of day d − 1 ») contradicts
  its second (« a payment on D stops interest on what it paid from D »), §8.3 and example 3; built as the second (finding
  F3).
- **Economic segments** per (item, stream), extended while the base, the rate value, the year length and the state are
  equal (so a posting date, an equal rate row or a no-op pack version never splits a line), each line rounded once; a
  reading inside a line takes `round(exact to that day)` and the line's own rounding when it closes, so totals never
  depend on posting dates (property 3).
- **Allocation inside the replay** (§8.6): at each cash date the slots are the replay's running balances (each open
  segment rounded to that day; non-engine deltas dated later lower the availability as M2b's `FileBalances` does), the
  policy the pack's default, then the stored or client policy where `overridable`, then `for_regime`; the unchanged
  `cap_items` and `allocate`. Before an effective acceleration a loan's capital not yet due is held (the schedule's capital
  after the last due instalment, §2.2 #17; every loan, whatever the pack's `not_yet_due_capital`, review round 1). A
  netting keeps its given lines; a return reverses the lines at its date.
- **Rules** — each from the pack or a design section that quotes its text:
  - starts: due + offset; the earliest notice with a receipt date after the item's due date (a notice without one starts
    nothing, `notice_without_receipt`; one received by the due date puts nothing on notice, `notice_before_due_date`,
    OQ-102; on a loan, from a notice, only the capital due before its receipt bears interest); an acceleration effective
    under the pack's `requires` (a live notice whose `regularisation_days` expired before it). **An event known only
    from the tape starts nothing and adds no charge** (§5.2, D8). The pack's acceleration precondition applies to every
    rule anchored on the acceleration, D312-16 included (§2.2 #10); any recorded acceleration still ends `until` streams
    (claiming less);
  - stops never resume; `suspend` covers `[from, to]` inclusive (M3a-3's guard); L622-28's `keep_if` keeps the contract rate
    on the non-interest base only (« … les intérêts échus de ces créances ne peuvent produire des intérêts. »). **Design
    §3.3 #6 is applied to every stream and charge**, whatever the pack lists: an admissibility (L722-14) and an opening
    judgment (L622-28) stop every stream, schedule interest included (unless the pack's opening stop keeps a long loan's
    contract rate: its schedule interest then keeps falling due, review round 1), and every charge; a judge's delay
    suspends every stream but legal interest at the base rate (OQ-59 default, review round 1) and drops every charge
    (as M3a-3's guards, which would refuse the posting anyway) — never more than the pack, only less;
  - hors calcul from the earliest of the pack's `hors_calcul_if`, the universal causes of design §1 and D11 (a judgment,
    surendettement measures, an interest forfeiture, a reduced-rate or capital-first order, a variable or actuarial
    rate; review round 1) and its coverage (`first_late_day_from` per item); a
    version no `applies_by` date selects, or several versions with other rules over the file's period, block the file as
    a whole (M3b computes version changes; equal rules are one version, property 5);
  - charges dated `max(trigger, servicing start)`, before the cut-off only with the policy's `from_legal_start`; dropped
    in a stop or a delay; `hold_while` holds a charge while the hold is active at `through`; `unless`, `requires_term`,
    `requires_event` (a non-tape event on or before the charge), one charge per `exclusive_group`;
  - capitalisation a whole year after the first day of the stream whose base holds `capitalised_interest`, then a
    whole year after each capitalisation: the same day and month, a 29 February's on 1 March (`daycount.a_year_after`,
    the later of the counts from the first day and from the day before it; verifier lows): that
    stream's unpaid interest plus every other unpaid interest due for a year or more (payments take a component's oldest
    first), never on or after an opening of its loan or the file, never without the clause, never for consumer credit
    or B2B;
  - claimed components: the claim-policy version in force on the day (prospective; of two from one day, the higher
    `version`; a waiver from origin removes a component from every earlier version); no policy, nothing;
  - limitation: indicative dates per pack rule, interrupted (a new period from an interruption on or before the end) and
    uninterrupted (OQ-67); R312-35's first unregularised incident computed from the schedule and the replay's balances
    (estimated from the opening when the arrears predate our servicing start);
  - L313-3: a step starting the day after two months (CPC 641) extended to the next working day (CPC 642, a calendar the
    caller gives), legal-rate streams only, reduced by a JEX decision, suspended in a judge's delay; unit-tested, used by no
    pack.
- **Statuses**: `blocked` (an input missing, per item and component: due date, notice, notice without receipt,
  acceleration not justified or only on the tape, an input, the owner category, the schedule, the contract date; or the
  file: no version, versions that differ), `provisional` (a published rate missing from a semester: the stream stops
  there), `hors_calcul`; notes for what the page shows without blocking (below the CGV floor, a charge held, in a stop,
  before the cut-off, seller-included or barred, not claimed, a tape event ignored, stopped).
- **Inputs hash**: sha256 of canonical JSON of every fact, voided events included, the pack versions and their
  `compute_sha256`, the rate rows read and their values, the conventions, the engine and allocation versions, `through`,
  `known_at`; inputs are sorted canonically, so their order changes neither the output nor the hash (property 8).

### The plan (`engine.plan`)
- Target entries keyed by what they are (`accrual` at each posting date of §9.1, `charge` per rule and item,
  `capitalisation` per item, `allocation` and `return` per cash event); an entry equal to the target stays, any other is
  reversed at its own date and the target posted at its date; §9.4 (d)'s order; `apply` gives what posting would leave. An
  allocation whose lines change is restated at its date; when its cash total changes, the plan names it in `review` and is
  not automatic (§10.2). Lines are compared, never hashes. **Past a hors-calcul date allocations are not the engine's**: the
  plan neither restates nor reverses them (payments are then allocated on the ledger as it stands).

### The golden harness and SIGNOFF (M3-12)
- `worker/tests/golden/<claim_type>/<case>.yaml`, schema `golden-case/1`: inputs, a `conventions:` header, the date, the
  expected lines, schedule interest, charges, capitalisations, allocations, totals, statuses and limitation dates, as text
  euros and percents (the packs' YAML scan refuses a float). `python -m collectoo_worker.golden run` prints a French line
  per difference (« F-2026-118 late_penalty 2026-06-15→2026-07-01 : attendu 24,93, obtenu 24,92 ») and the count to
  validate; a new case is a new file. **Deviation**: a case's validation is `{VALIDATED: {by, date, source}}`, not
  §14.1's `{by, on, source}`: YAML 1.1 reads a plain `on` key as a boolean, which the scan refuses.
- **SIGNOFF.yaml** (`golden-signoff/1`), one per claim type, signed by the founder only, shipped unsigned. `golden check`
  (CI `py` job, and a test on the real tree): every SIGNOFF well formed, its golden-set hash the hash of its list, its
  signer a person's name (the `validated_by` rule); a signed entry names a committed pack version (never a fixture) and its
  cases, where their bytes still match, are VALIDATED by the signer and run on that version; every VALIDATED case is in an
  entry its validator signed, with its current bytes (so its expected values cannot change unless it is set back to
  TO_VALIDATE); and **every migration writing `public.rule_pack_validation` is exactly the rendering of a signed entry**
  (`validation_not_signed`) — the tie M3a-2 left open (LR-9). Like `version_not_generated`, a text scan: a reminder against
  a mistake, not a guard against a deliberate author.

### Worked examples (design §12): findings, not fudged
- Examples 3 and 4 reproduce §12 under both conventions: 7 455,54 / 7 458,20 € and 486,80 / 486,84 €.
- **F1**: example 1 skips instalment #33 (due 2025-12-05, before the 2025-12-10 acceleration); the rules as written give
  4 658,15 € under D1 and 4 658,85 € as written (§12: 4 657,49 / 4 658,19 €). The cases carry the rules' figures, the
  design's and the cause.
- **F2**: example 2 under D1 rounds capital and capitalised interest apart in §12 (22 143,23 €); §8.2's one line per stream
  gives 22 143,22 €. As written both give 22 147,37 €.
- Founder questions with their defaults: plan §9.

## Decision — B2B pack and live calculation (M3b-1)

Plan `docs/design/m3b-1-plan.md`; design §2.2 #5, §5.4, §5.5, §7.6, §13, §15, §17 row M3b-1; ROADMAP M3-08.

### The first committed pack: `b2b_invoice.commercial_b2b` 2019-04-26 r1 — TO VALIDATE
- `worker/rule_packs/b2b_invoice.commercial_b2b/2019-04-26.r1.yaml` and its generated migration
  (`20261208090100_rule_pack_…`). Every reference read again on LibreJustice on 2026-11-30, in the version the pack
  encodes (`versions_read`), its quote one of the plan's (`test_b2b_pack`): L441-10 II (penalties « exigibles le jour
  suivant … » without reminder; 3 × the legal rate floor; ECB + 10 by default; the €40 « due … dans le cas où les sommes
  dues sont réglées après cette date »; its opening bar), D441-5 (40 €), CJUE C-370/21 pt 26 and C-209/25 pt 27 (one
  €40 per late payment, whatever the amount or the delay: OQ-56 said « not read »), Cass. com. 3 mars 2009 (no reminder,
  no clause needed), L622-28 / L641-3 (the opening stops the penalties), L722-14, C. civ. 1343-5 (judicial delay),
  1343-1 (interest first), L110-4 / 2224 (five years), 2240 / 2241, R2192-31 (public buyers: hors calcul) and 1231-7
  (a judgment: hors calcul); review round 2: C. postes et comm. électr. L34-2 al. 2 and two decisions (the one year of
  the sums due for an operator's electronic communications services beside the five years, below).
- **Clause kinds** (`creditor_terms.penalty_clause`): `cgv_rate` (the CGV's rate, below the floor applied as written with
  a `below_floor` note, OQ-54), `legal_rate_multiple` (new: « N × le taux légal » as written, the legal rate of the
  creditor's category per semester times N, `times_term: creditor_terms.cgv_legal_multiple`), `no_clause` (ECB of 1
  January / 1 July + 10; a semester not yet published: provisional `rate_missing`, never a guess), `unknown` (the lower
  of 3 × legal and ECB + 10). Example 3's « 3 × le taux légal » is recorded as `legal_rate_multiple` 3 (founder
  question 1).
- **Not validated**: no `rule_pack_validation` row, `SIGNOFF.yaml` unsigned. Every figure it gives is « Calcul
  indicatif », never a balance owed (below).

### Validators (each with its named error and a failing fixture, `invalid_cases.yaml`)
`versions_read_missing` and a `ref` on every `start`, `until` and `hors_calcul_if` entry (LR-6); `opening_stop_missing`
(every computed stream of a `commercial_b2b` or `professional_credit` pack stops at `collective_proceeding_opened`, LR-5);
`flat_indemnity_opening_bar`, `flat_indemnity_seller_included`, `flat_indemnity_dispute_hold`
(new:charge-bars-not-required, for the €40); `statutory_constant` (B2B first day the day after, the €40 the day after,
prescription P5Y citing L110-4 — review round 2: or P1Y citing C. postes et comm. électr. L34-2, from the due date —:
new:statutory-constants); `base_bears_no_interest` (a base naming a charge that bears no interest).

### Engine
- **`inputs:` enforced** (MATH-LAW-2): a `required` (or `required_if`) input missing, or a value outside `values`, blocks
  the file as a whole (`input_missing`, `input_invalid`; founder question 4); an `item.*` input binds the items of the
  kinds the pack's rules name (a credit note needs no due date); a value outside `allowed` is hors calcul from the
  servicing start (`input_not_allowed`). Never a default in its place.
- **Golden harness**: optional `expected.notes` (ENG-8); `golden check --base <ref>` (CI: `origin/main`) refuses a
  validation migration new against the base whose signed entry lacks a listed case, has it changed or not VALIDATED by
  the signer (`signed_cases_incomplete`, ENG-7 part 1); older entries stay history.

### Evidence of a file's facts (LAW-4 a)
A `formal_notice`, `acceleration`, `judgment`, `judgment_enforceable` and an `enforceable_title` need a document **of the
file** (`document.account_id`), refused otherwise (`23514`); a hold's legal-date event keeps the hold's evidence, a void
and a tape fact need none; `creditor_terms` and `claim_policy` keep the client's documents. Existing rows untouched.

### Live calculation (`engine.summary`; design §5.4, §5.5)
- **`public.account_engine_summary`**: one row per confirmed file — `as_of` (Paris today, the days before it counted),
  `status` (`ok | provisional | blocked | hors_calcul`), `reasons`, `notes`, the engine's principal / interest /
  indemnity / other / total beside the ledger's (« dont comptabilisé ») and `pending_minor`, the pack version and its
  state for the servicer (`to_validate | validated | active`), **`final` = active and `ok`** (a check constraint),
  `inputs_hash`, `engine_version`, `stamp`. Engine figures are null when blocked or hors calcul. RLS: the portfolio's
  staff read every row, the client's members only `final` rows (none while the pack is to validate: founder question 6);
  no API role writes it; `private.engine_summary_write` (definer, service role only) is the only writer, keeps a newer
  stamp and takes the file's tenant columns from the file. A rebuildable cache: **no change log** (its facts, ledger,
  packs and rates carry theirs; founder question 7).
- **Dirty marking**: statement triggers (ALWAYS) on `account_event`, `contract_terms`, `account_hold` (placed and
  ended), `ledger_entry` (every non-engine entry of a file), `creditor_terms` (the client's or portfolio's files),
  `claim_policy` (its scope's files), a file's confirmation (which also covers the tape's facts and terms boarded
  with it: those rows mark nothing themselves, so boarding reads no file for them) and, since review round 1, the
  debtor's `party.public_body`, the owner's `billing_identity` (inserted, or its professional flag changed), a
  `claim_ownership_period`, a `rate_value` in force by today (the open files whose pack reads its index), a
  `rule_pack_version`, its `rule_pack_validation` and its `rule_pack_activation` (the pack's open files; the servicer's
  for an activation) append marks to `private.engine_summary_dirty` (a log: one row per marking, its stamp from a
  sequence, no other unique key, so no marking ever waits for another transaction's) and send **one `summary` message
  per transaction and servicer** on the new `engine` queue, delayed 1 s (`private.engine_summary_wake`, a
  transaction-local flag). Never suppressed by a message another transaction left unread: a run may read that one and
  the log before this transaction commits (review round 1, DBC-1). First built with a per-servicer marker row and one
  dirty row per file: the db job's integration run showed a marking then waits for any open transaction that marked
  the same servicer or file (an allocation run, a confirmation), and the allocation's gating race test waited on it.
- **The job** (`collectoo_worker.jobs.engine.summarize`, worker `consume … engine`): one run per servicer at a time (a
  session lock on its own autocommit connection, never in the job's transaction and never a lock a command takes; a
  message finding a run under way queues the next, 5 s later); takes its stamp from the marks' sequence; drops its
  servicer's other waiting messages (committed, so their marks are in the log it reads next: a burst is computed
  once); reads up to 2,000 dirty files with their marks in one keyed scan (`private.engine_summary_dirty_chunk`; plain
  reads, no lock), loads them (`collectoo_worker.engine_db`, one statement
  per table), replays each through today, writes all summaries in one call (an earlier run's never overwrites a later
  one's), deletes exactly the marks each written summary computed from (a file marked meanwhile stays dirty and is
  computed again) and queues the next chunk itself. It never takes the allocation lock nor a file's: the summary has
  no foreign key to the file (its first insert would hold FOR KEY SHARE on the file's row, which the file's commands
  lock FOR UPDATE; review round 1, DBC-4). **Nightly**: pg_cron `engine-summary-nightly` (02:13 UTC) marks every open
  file, sends one message per servicer and analyses the log (between nights it is empty, and analysed so).
- **The loader never guesses**: what it cannot map blocks the file with a named reason — `pack_version_missing`,
  `pack_content_mismatch` (a stored version whose content does not hash to its `compute_sha256`), `ledger_unsupported`
  (an engine entry or an unmapped type on the receivables), `creditor_terms_differ` (two invoices under two clauses),
  `invoice_issue_date_missing`, `claim_policy_item_scope`, `contract_terms_item_scope`, `legal_date_missing`. Mapping:
  openings and corrections → deltas; allocations → payments (amount allocated to the file, designation and stored
  policy, a reversal → returned at its date); a direct payment's correction → a direct payment; a netting → a netting
  with its own lines; the owner's category « autres cas » when its billing identity is professional (founder question
  5), a mandate's first period reaching back to the earliest invoice date (the client is the creditor since the claim
  arose); a file of credit notes only takes the clause of their issue dates.
- **Measured** (`docs/benchmarks/engine.md`): the nightly of 50,000 boarded B2B files in 22 s (marking 0.3 s, 27
  messages, 25 of them full chunks of 2,000 files); CI's `scale` job runs it (`test_engine_summary_scale_integration.py`,
  budget 5 minutes). The marks cost the 50k boarding nothing measurable (79 s; 89 s before) and the 50k allocation
  about 4 s (54.1 s; 50.2–50.4 s before).

### The file page (« Solde et calcul », « Faits de calcul », « Conditions »)
`public.account_calc_card` (definer, the file's staff; amounts, rates and multiples as text): the summary in words
(« Calcul indicatif au JJ/MM/AAAA » and « Barème … à valider : ces montants sont indicatifs et ne sont pas un solde dû »
while not final; « Solde dû » only when final), the facts with their evidence and voids, a form for admins and ops
managers (the kind's legal date and details, a document of the file, the effect said before sending) and « Corriger »
(a void with a reason), the client's clause against this semester's floor, the claim policy and the pack. The page
reloads every two seconds while the file is dirty: a fact recorded there shows within seconds (E2E). The CGV form gains
« Multiple du taux légal (CGV) » (`public.record_creditor_terms`, new optional `p_cgv_legal_multiple`).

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

### M3a-3 review round 1 (2026-11-30)
Text read on LibreJustice for this round, beyond design §3.1: C. com. L441-10 II, version 2026-09-01 → 2026-12-31 (§3.1
says II is the same word for word in the three versions): « … le montant de l'indemnité forfaitaire pour frais de
recouvrement due au créancier dans le cas où les sommes dues sont réglées après cette date. » Every change is in the
slice's own migration (`20261207090000_calc_facts.sql`), tests first, each seen failing on c0d6617.
- **Capitalised interest from interest not due** (money/law, medium; ML-1, LAW-1): the shape guard only checked the
  family, the sign and Σ1100 per item, and I6 skipped capitalisations, so interest an allocation had paid, or never owed,
  became interest-bearing capitalised interest, leaving a negative interest component (and ranking principal as
  interest for 1343-1). Now (1) the engine pass refuses a capitalisation that takes a credited receivable below zero
  from its date on (`private.receivable_low`, the low I6 computes; `LG010`, C. civ. 1343-2 « Les intérêts échus … »);
  (2) `private.ledger_entry_verify` (redefined from `20261203090000_close_out_fixes.sql:219`, whole) checks I6 for a
  capitalisation and counts its credit among those I6 keeps at or above zero from their date on, so the reversal of
  the accrual it capitalised, a later correction or allocation cannot undo it (`LG007`). Accruals and charges only
  debit interest, indemnity or cost components that no netting moves, so I6 holds for them unchecked (not added: a read
  per entry at the monthly close for nothing). The mutant that drops the capitalisation from I6's checked types (keeping
  its credit counted) survives the suites and is equivalent: the engine pass checks the same low from the entry's date,
  and any lower balance before that date comes from another entry of the set, itself I6-checked with the same date.
  pgTAP 052: over-capitalisation, interest never owed, more of the seller's declared interest than declared, interest a
  payment paid (`LG010`); exactly the interest due accepted; the capitalised accrual's reversal refused (`LG007`).
- **Quadratic reads** (performance, medium; DBP-1, DBP-2, DBP-3): `board_tape_facts` found each acceleration's notice
  by a probe planned on `account_event_batch_idx` under empty statistics (every notice of the batch per acceleration):
  it now gives each notice its id in `_tape_fact` and names it, reading no `account_event`. The capitalisation shape
  summed its item's lines by a scan of `_lg10_x` per line: a window over the lines now. The reversal rows' « named
  twice » check counted `_lps_entry` per row: the entries named twice are grouped once. The reads test now bounds the
  working tables too (`pg_temp._lg10_x`, `pg_temp._lps_entry`), at 200 capitalisations and 2,000 reversal rows, and
  the tape-facts test plants statistics and stages accelerations; each mutant restoring the old code fails it. Timings
  in the plan §11 (linear now).
- **The €40 and penalties before the invoice is late** (law, low; LAW-2): the €40 is refused on or before the due date
  (L441-10 II « … dans le cas où les sommes dues sont réglées après cette date »), and a `late_penalty` accrual dated on
  or before the day after it (it covers the days before its date: « … exigibles le jour suivant la date de règlement … »).
- **Enforcement costs on consumer credit** (law, low; LAW-3): out of `consumer_credit_*`'s whitelists, Python
  (`engine.packs.REGIME_WHITELIST`) and SQL (`private.component_regime`), as design §7.5 had it: L312-38 allows « … le
  remboursement des frais taxables … » (`procedure_cost`) and no quoted text makes enforcement costs « frais taxables ».
  Counsel question OQ-100; default: as built.
- **The cost's act** (law, low; LAW-4 b): the act is a document of the file that is not a title's own evidence. The
  cost rule applies to charges only (performance/law, low; DBP-4): a reversal restoring a cost restores what a charge
  the pass passed put there, so a restatement set holding one passes.
- **Acceleration and notice** (law, low; LAW-5): DOMAIN, design §3.1 and the error message (« on or before ») say what
  the database checks — a notice an acceleration names is a live notice of the file dated on or before it — and that
  requiring one is the pack's (§7.5; §7.4 is OQ-101, default: required as in §7.5).
- **A file blocked for its legal date** (law, low; LAW-6): the engine pass refuses every engine entry of a file whose
  `private.engine_state` holds `legal_date_missing` (one probe of its key per line), so the L722-14 and L622-28 walls
  are never bypassed for want of the date; COMPLIANCE INT-10, INT-11.
- **Words on « Accessoires réclamés »** (law, low; LAW-7): « Calcul avant la date de reprise » states what each kind
  of claim gets (design §8.5: business invoices from the legal start, consumers' invoices from a proven notice, loans the
  seller's amounts); « pas de clause » says « taux prévu par la loi à défaut de clause (C. com. L441-10 II) », never
  « taux légal ». vitest; screenshots re-taken.
- **Policies and CGV scoped to a portfolio** (tenancy, low; DBP-5): read through `readable_portfolio_ids()` as the
  ledger's pooled rows; client-level rows as before. pgTAP 051: a collector without access to the portfolio reads none.
- **Grants** (low; DBP-6): `place_account_hold` is granted to `authenticated` only, as before; `contract_terms_ok` and
  `account_event_details_ok` to no API role (the tables' constraints and the definer commands run them).
- **Guards no test pinned** (low; DBP-7): one refusal per guard in 051 and 052 (each command's roles, cross-file and
  cross-tenant evidence, foreign portfolio, mandate and supersede targets, the event guard's void, hold and notice
  rules, the reversal rows' refusals pinned to their own message, a lifted hold that still blocks — refreshed as the
  migration does —, the last day of a judge's delay, the allocation scope's amounts). 53 mutants planted (the review's
  33 survivors, the new guards, the medium fixes), 52 killed, the one above equivalent.
- Recorded, not built (« Left open »): the evidence of a file's fact may still be a client-level document (LAW-4 a), and
  a title is never voided (LAW-4 c: « live » is gone from CPCE-09 and the ROADMAP).

### M3a-4 review round 1 (2026-11-30)
Tests first — each test of a fix seen failing on 0d04606; the boundary tests of ENG-5 and ENG-6 pass there and kill the
reviewer's surviving mutants —, then a mutant per fix (each killed by the suites: `test_engine_rules.py`,
`test_engine_plan.py`, `test_engine_golden.py`, `test_golden_signoff.py`, the properties); seven
golden cases added, each failing on 0d04606 and computed by hand in exact fractions (`judicial-delay`,
`acceleration-on-a-due-date`, `judgment`, `notice-before-due-date`, `legal-interest-before-acceleration`,
`payment-before-acceleration`, `capital-first-order`): 25 cases, all TO VALIDATE.
- **A judge's delay left loans' late interest running** (law, medium; MATH-LAW-1): only a stream listing
  `{event: judicial_delay, mode: suspend}` was suspended (the B2B penalties). Now every stream is, whatever the pack
  lists, but legal interest at the base rate (C. civ. 1343-5 al. 4; OQ-59 default « suspend everything except legal
  interest at the base rate »); its L313-3 step already was; the schedule's contract interest is no « majoration » and
  still falls due. Property 14 now covers every stream, the generators draw delays where loans' late streams run.
- **Hors calcul only where the pack listed it** (law, medium; MATH-LAW-2): a judgment (D11), surendettement measures, an
  interest forfeiture, a reduced-rate or capital-first order (1343-5 al. 2, §3.3 #7) and a variable or actuarial rate
  (§1: « never approximated ») now make every file hors calcul (`rules.UNIVERSAL_HORS_CALCUL`). The pack's `inputs:`
  block is still not read (« Left open »).
- **A notice before the sum was due** (law, medium; MATH-LAW-3): C. civ. 1231-6 grants interest for « … retard dans le
  paiement … »; a notice now counts for an invoice only when received after its due date (`notice_before_due_date`
  otherwise), and on a loan a notice-started stream bears only on the capital due before the receipt (all of it when an
  effective acceleration preceded the notice; each later notice extends it), so the professional fallback no longer
  charges legal interest on capital that bears the schedule's interest. Conservative default, OQ-102.
- **Capital not yet due prepaid on a professional loan** (money, medium; MATH-LAW-4): §8.6 step 1 holds a loan's capital
  not yet due before an effective acceleration for every loan; it was held only when the pack said
  `not_yet_due_capital` (the consumer fixture). New property: before an acceleration no payment takes principal beyond
  the capital due.
- **The input order decided** (determinism, medium; ENG-1): two claim-policy versions of one day were ordered by their
  input order, the hash not. `ClaimPolicy.version` (public.claim_policy.version) orders them; the same day and version,
  or two owner periods from one day (the table's exclusion forbids them), are refused as input errors
  (`facts.check`). Property 8 shuffles policies, owners and close dates too.
- **An emptied restatement planned as automatic** (money, medium; ENG-2): a restated allocation the target no longer has
  (the whole payment a remainder) is now a cash-total change, named in `review` (design §10.2).
- **An instalment due on the acceleration day** (law, medium; ENG-3, MATH-LAW-5): its interest was dropped while
  D312-16 counted it due. Built as the plan's day order (schedule interest due on D before the events of D): échu, its
  interest claimed, D312-16 on the capital after it (4 661,64 € on example 1's loan accelerated on #33's date).
- **Schedule interest stopped under the L622-28 loan exception** (law, medium; ENG-4, MATH-LAW-8): the pack's opening
  stop that keeps a long loan's contract rate now keeps its schedule interest too (`PointLine.kept`); a pack without
  the exception (the consumer one) still stops it; property 14 exempts kept points from openings only.
- **Boundary mutants survived** (tests, medium; ENG-5, ENG-6): unit tests at each boundary — capitalisation on the
  opening day, a hold lifted on `through`, schedule interest after an admissibility or opening, a JEX majoration above
  5 points, the pre-cut-off base with a later principal increase, interest due exactly a year before the anniversary,
  a rate beyond six decimals — and generators biased to them (openings at anniversaries and before the acceleration,
  `through` on a hold's lifting, notices around a due date). Each of the reviewer's surviving mutants is now killed.
- Lows fixed: capitalisation anniversaries from the trigger (MATH-LAW-6); a pack's `refuse_day_counts` refuses the
  conventions, in the replay and in a golden case (MATH-LAW-7); the SIGNOFF tie looks for a rendering where it counts
  the writes (outside comments) and refuses a quoted date or revision with `signoff_schema` (ENG-7 2, 3); an expected
  entry's keys are closed and required per section, and a capitalisation diff prints euros (ENG-8); the static test
  bans `/` and a negative power (the schedule's instalment is now `Fraction(numerator, denominator)`) and a clock under
  any module name (ENG-9). Design §12's table marks F1 and F2 beside the first-written figures (MATH-LAW-9: the hand
  recomputation confirms both; the founder's answers to plan §9 questions 1 and 2 decide the corrections).
- **Verifier lows** (the adversarial verifier of round 1, all low; tests first, each seen failing on 8986a10 or killing
  its mutant, 15 mutants planted and killed): (1) a regression of the MATH-LAW-6 fix: counting the year from the day
  before the first day capitalised a 1 March first day (an acceleration on 28 February 2023 under D1, or on 1 March
  under offset 0) on 29 February 2024, a day early (876,11 € instead of 878,07 € on a 10 000 € loan; 1343-2 « … dus au
  moins pour une année entière … »). The verifier's suggested count from the trigger gives the same 29 February under
  D1, so neither is built: `daycount.a_year_after` takes the later of the two counts — the same day and month a year
  later, a 29 February's on 1 March (CPC 641 ends that year on 28 February) — from the first day, then from each
  capitalisation, so a 29 February first day capitalises on 1 March every year, 2028 included (the claiming-less
  reading; founder question, plan §9 question 8, OQ-63). Unit tests under both offsets with the repro, property 23
  (against a reference, both offsets' trigger counts), property 24 (the date generators reach 1 March before a leap
  year) and a file property under both offsets. (2) A pack's `until` (the event that ends the schedule's interest) was
  read across the file: an acceleration of loan L-1 dropped L-2's #34-#36; it now reads the instalment's loan's events
  and the file's (`rules.of_kind` with the item). Two more reads of the same kind: the capitalisation's `never_after`
  and the limitation's acceleration anchor (`non_payment_after_termination`) now read the loan's events and the
  file's; the hors-calcul causes stay file-wide by design (D11: they freeze the file). (3) The static test also bans
  `math`, `cmath`, `statistics`, `operator`, the builtin `pow` and true division by its method name
  (`__truediv__`, `__rtruediv__`, `__itruediv__`, read on anything or named in a string), each in its self-control.
  (4) Two boundaries tested: a payment on the acceleration day takes the whole capital (`_not_yet_due`'s `acc <= day`),
  and a tape notice before the recorded one starts nothing (`notice_receipts` skips the tape). No golden figure
  changes (25 cases, 0 diffs). Left open: an event-anchored charge of a file with several loans (below).
- **Second verification** (three more lows, each with its mutant killed): (1) an opening stops the interest « de toutes
  créances » (C. com. L622-28 al. 1) and an admissibility suspends every claim (C. conso L722-14), so
  `facts.check` refuses a `collective_proceeding_opened` or `surendettement_admissible` tagged to one claim
  (`DEBTOR_EVENTS`): read per loan, such an opening let another loan capitalise after it. The database already records
  both on the file (`place_account_hold`, tape boarding) and LG010 refuses a capitalisation after any opening of the
  account. (2) A file-level acceleration anchors every loan's forclusion (tested; the item-tagged half was). (3) The
  static test also bans a complex literal or call, `__pow__`, `__rpow__`, `__ipow__`, `__float__`, `__complex__`,
  `__builtins__`, the `builtins` module and array libraries; a method name assembled at run time is left to code review.

### M3b-1 review round 1 (2026-12-01)
Three lenses (law and money, database and cost, UI, ops and tests), 22 findings, each checked against the code and the
texts first; every fix tested first — each new test seen failing on 2ad21de (or killing the reviewer's surviving
mutant) — then a mutant per fix, each killed.
- **The fact form stated the wrong legal effect** (law, medium; LM-1): a judge's delay with « taux réduit » or
  « paiements imputés d'abord sur le capital » was announced as a suspension (1343-5 al. 4) while the engine makes the
  file hors calcul from its date (`rules.UNIVERSAL_HORS_CALCUL`). `eventEffect` now reads both flags (the form's
  checkboxes controlled), and words surendettement measures and an interest forfeiture (universal hors calcul too)
  and the notice and acceleration per pack (the B2B pack computes no legal interest; an acceleration is a loan's).
- **A change marked and never woken** (database, medium; DBC-1): a marking sent no message when one of its servicer's
  waited unread, but that one could be read, with the log, before the marking committed: the file stayed dirty until
  the night. Now one message per transaction and servicer, whatever waits; a run drops its servicer's other waiting
  messages (committed, their marks visible to its read). Two-session test (commit Y, keep Z open, consume, commit Z).
- **The dirty read quadratic** (cost, medium; DBC-2): a self-join of the log, planned (the log analysed empty) as a
  nested loop running the chunk's subquery once per mark — over 70 s for one chunk of 40,000 marks. Now one keyed scan
  (`private.engine_summary_dirty_chunk`: GROUP BY over the (servicer, file) index, `LIMIT`, seqscan and bitmap scans
  off), the log's second index (on the file alone, which let the planner read a servicer's chunk through every
  servicer's marks) dropped, the writer's mark deletion by its key (the stamp), and the nightly analyses the log
  after marking. Reads test: the log analysed empty, 40,000 marks, a chunk reads a mark per file (≤ files + 50 index
  fetches, no sequential read); the 50k scale run plants that state too: the nightly of 50,000 files in 20.3 s (22.1 s
  before), the 50k boarding 80 s and allocation 58.0 s with the new marks (`docs/benchmarks/`).
- **Inputs that marked nothing** (database and UI, medium; DBC-3, UIO-1): the debtor made a public body, the owner's
  billing identity, an ownership period, a rate inserted or corrected, a pack's version, validation or activation left
  the old figures « à jour » until the night. Each now marks (above); pgTAP 053 per trigger, an integration test (a rate
  corrected → the summary recomputed, rolled back; a public body → hors calcul).
- **« Conditions » showed tomorrow's claim policy** (UI, medium; UIO-2): the newest version (prospective) contradicted
  the figures. `claimPolicyInForce` chooses as the loader does (the most specific scope from its first version,
  in force on or before today), the scheduled one shown apart with its date; vitest and E2E.
- **A command could wait for the summary's write** (database, low; DBC-4): the foreign key dropped (above); the
  migration's « nothing here takes a lock a command waits for » is now true (test: the first write uncommitted, a
  command on the file returns at once).
- Lows fixed: every note the replay writes is worded in French, and a €40 held by a dispute now says so (note
  `charge_held`; LM-2); the B2B statutory constants also bind L441-10 II's rates — the no-clause rate, every floor,
  the unknown clause — and the €40 bearing no penalty (`statutory_constant`, five failing fixtures; LM-3); the €40 and
  an opening on or before its own date: the docs now say what the engine does (none counted; the conservative
  reading, golden `opening-day-after-due-date`, OQ-56's sub-question; LM-4); OQ-56 asks whether a dispute stops the
  penalties too (LM-5, default below); INT-08 and design §6 item 3 say « provisoire », not « bloqué » (LM-6); the
  latency test measures its own servicer (the queue purged first; UIO-3); DB-path loader tests (a payment's plan and
  its reversal, the owners, the public body, a hold's end, the servicing end, item-scoped terms, an undated invoice,
  the portfolio's CGV on its first day, a file's own claim policy, credit notes only, a pack that does not hash, the
  ledger at `as_of`; UIO-4) and the job's (a provisional file keeps its figures, notes reach the row, the worst state
  first, the pack state of several versions, a run under way re-queued, a full chunk queues the rest, facts refused
  block one file; UIO-5); the fact form empties once saved (UIO-6); the floor words, the « activé, non à jour » notice
  and the remaining texts pinned (UIO-7); a fixture for the €40's bar dated other than the due date and an engine test
  of the earliest hors-calcul cause (UIO-8); « Non calculé : pas encore de barème » neutral, a missing CGV clause
  worded as the action « À compléter : enregistrer la clause … » (UIO-9); the pack named with its French date, the
  contract terms listed with their source, the mandate's clause named (UIO-10); « Corriger : <fait> du <date> », the
  status announced politely (`role="status"`), row headers, and `m3-file-terms` an element screenshot of the card
  (UIO-11); the payments' nightly-checks test compares the planted check's code, the date banners of 1 December apart
  (UIO-12, not this slice's; the VAT tripwire stays as designed).

### M3b-1 review round 2 (2026-12-01)
One finding, from M3b-2's verifier, checked against the texts first (read on LibreJustice on 2026-12-01: C. postes et
comm. électr. L34-2 in the version in force since 2004-07-10, C. com. L110-4 I in full, Cass. com. 4 déc. 2024,
23-18.743 and Cass. 2e civ. 14 mai 2009, 08-17.063 in full; plan §12); the fix tested first — each new test seen failing
on 99dbe79 — then a mutant per fix, each killed.
- **A telecom operator's professional customer** (law, medium; new:b2b-telecom-l34-2): C. postes et comm. électr. L34-2
  al. 2 grants its one-year prescription « … au profit de l'usager, pour les sommes dues en paiement des prestations de
  communications électroniques d'un opérateur … », from « … la date de leur exigibilité. », and Cass. com. 4 déc. 2024
  applied it to a SELARL's fixed, mobile and internet subscription, the year running from the exigibility its conditions
  set (« … le onzième jour à compter de l'établissement de la facture … »); C. com. L110-4 I's five years hold « … si
  elles ne sont pas soumises à des prescriptions spéciales plus courtes. ». The pack gave every B2B invoice L110-4's
  five years only, `statutory_constant` refused a second, one-year line (at `limitation[1].period`), and the docs stated
  five years without exception: four years too late for the sums due for an operator's electronic communications
  services. Fix: the pack (r1, not on `main`, edited in place; its migration regenerated by `rule_packs write` under the
  same name, `20261208090100_…`) carries a second prescription line, `P1Y` from `[item.due_date]`, interrupted only by a
  court claim (C. civ. 2241; no registered letter interrupts it, Cass. 2e civ. 14 mai 2009; an acknowledgement not
  counted, the conservative reading), citing L34-2, both decisions and 2241. Files do not say whether the creditor is an
  operator (OQ-105, M3b-2's question widened to professional customers): every B2B invoice carries both dates, the
  earlier the conservative bound (example 3: 01/04/2027 beside 01/04/2031). The B2B `statutory_constant` accepts each
  period only with its text (`packs.B2B_PRESCRIPTIONS`, the shape of M3b-2's `B2C_PRESCRIPTIONS`): `P5Y` citing C. com.
  L110-4 (newly required), `P1Y` citing C. postes et comm. électr. L34-2 and from the due date only. The golden harness
  tells two lines of one kind apart by their first reference (`ref`, optional; ported verbatim from M3b-2 review round
  1, its comment naming this round too). Founder question 9 of the plan.
- **Tests** (each new one seen failing on 99dbe79): failing fixtures `r07_b2b_one_year_is_l34_2s` (without L34-2),
  `r07_b2b_l34_2_from_the_due_date` (from an acceleration: the issue date is no limitation anchor on this branch,
  M3b-2 adds it), `r07_b2b_five_years_is_l110_4s` (a `P5Y` citing another text, loaded before), beside
  `r07_b2b_prescription_is_five_years` (another period); the passing
  `test_a_b2b_pack_with_both_prescriptions_each_citing_its_text_loads`;
  `test_each_prescription_broken_on_the_real_pack_is_refused` (four breaks of the committed pack);
  `test_the_statutory_figures` (both lines, what interrupts each, their references);
  `test_the_b2b_prescriptions_are_told_apart_by_their_reference` (the harness); golden `example-3.d1` (both lines) and
  the new `prescriptions-interrupted` (an acknowledgement interrupts the five years only; a court claim within the
  year interrupts L34-2's, one after it changes nothing): 33 cases, 0 differences.
- **Mutants** (each planted, the three suites run, then restored), all killed: the harness ignoring `ref` (4 tests
  failing); the text check removed (4); the due-date check removed (2); a two-year period accepted (1); the old
  P5Y-only check (29); an acknowledgement interrupting L34-2's year (4); nothing interrupting it (4); the L34-2 line
  removed — the finding (9).
- **Cost**: every B2B item now computes two limitation lines; the 50k nightly measured again: 33.2 s and 32.1 s,
  against 32.6 s for the base 99dbe79 on the same VM the same hour (20.3 s in round 1, on a faster day; a replay costs
  about 0.01 ms more, 0.5 s for 50,000; `docs/benchmarks/engine.md`); budget 5 minutes.
- **Verifier** (independent, old 99dbe79 against the new commit): fixed, no medium open. Texts re-read word for word;
  17 mutants planted on the validator, the harness and the pack, all killed. Lows: the docs said L34-2's year is
  « interrupted only by a court claim » as if it were the law, although an enforcement measure (C. civ. 2244) also
  interrupts it — corrected: that is what the engine counts (an enforcement measure is recorded by no event yet; an
  acknowledgement is not counted, OQ-105), and COMPLIANCE INT-14 no longer says that no period is checked against its
  text. Left to M3b-2, which carries the same items for the B2C pack: the card's acknowledgement copy names one date
  restarting while the L34-2 line does not move; « CPCE » also abbreviates the Code des procédures civiles
  d'exécution in these docs; two harness and validator mutants (any reference rather than the first, a text matched
  inside a URL rather than at its end) survive here and on M3b-2; a B2B credit note with a due date gets both lines
  until M3b-2's `limitation.NOT_CLAIMS`. None changes a figure: no limitation date is displayed yet.
- **The fact form's effect** (copy, medium; the verifier's first low above, taken here rather than left to M3b-2):
  `eventEffect` said, for every pack, « La date indicative de prescription repart du … » on an acknowledgement —
  false for C. postes et comm. électr. L34-2's year, which the pack does not interrupt by one (OQ-105) — and one date
  « … interrompue par la demande en justice du … » on a court claim, where an invoice has two. On the B2B pack, the
  only one on this branch, the acknowledgement now names C. com. L110-4's five years, interrupted if they run that day,
  a new five-year period running from it (C. civ. 2240, 2231; the engine interrupts only a period that runs on the
  fact's date), and L34-2's year left unchanged (OQ-105); the court claim names both, interrupted if they run that day,
  « … jusqu'à l'extinction de l'instance. » (C. civ. 2241, 2242, read 2026-12-01), with no new period said to run from
  its date; another pack's code gets a neutral sentence (« recalculées selon le barème du dossier »). The engine
  (`limitation.dates`) still starts a new period on the claim's date: as the new period of 2231 cannot start before the
  proceedings end, its interrupted date is a lower bound, earlier than the law's (the conservative side), unless C. civ.
  2243 voids the interruption (« L'interruption est non avenue si le demandeur se désiste de sa demande ou laisse
  périmer l'instance, ou si sa demande est définitivement rejetée. »), which no event records; the uninterrupted date,
  which the alerts read (OQ-67), covers that case (COMPLIANCE INT-14). No engine change, no figure changes. Tests
  first, each seen failing on the old copy: `card.test.ts` (both effects word for word, no « repart », no bare
  « CPCE », no new period from a claim, another pack's neutral sentence) and the E2E `file-calculation.spec.ts` (both
  facts selected on a B2B file); 8 mutants planted (the old copy, L34-2's year said interrupted by an acknowledgement,
  « if they run that day » dropped, new periods from the claim's date, the B2B words on another pack's acknowledgement,
  on its court claim and on every fact, a bare « CPCE »), all killed. M3b-2 replaces the function with copy worded
  from the pack's lines (`limitationEffect`); its court-claim sentence (« de nouveaux délais courent du … ») must take
  C. civ. 2242 on its rebase.
- **Naming, scope and three test gaps** (docs and tests, low; PR #59's verifier, carried here from M3b-2 so that no
  merged migration changes): « CPCE » is the Code des procédures civiles d'exécution in this repository (L111-8,
  CPCE-09). Every « CPCE » this round wrote for L34-2 — the pack's reference title (« C. postes et comm. électr. art.
  L34-2 al. 2 »; r1, not on `main`: `20261208090100_…` regenerated by `rule_packs write` under its name, byte-identical
  to its output, `rule_packs check` passing), the `statutory_constant` messages, comments, golden cases, fixtures,
  tests and docs — now reads « C. postes et comm. électr. »; the key `cpce_l34_2` stays (an identifier).
  `test_the_code_des_postes_is_never_abbreviated_cpce` scans the worker, the packs, the migrations, the pgTAP tests,
  the web and the docs but PROGRESS (55 hits before). The docs said L34-2's year covers « an electronic communications
  operator's invoices » or « services »; its al. 2 covers « … les sommes dues en paiement des prestations de
  communications électroniques d'un opérateur … » (read 2026-12-01): each mention now says « the sums due for an
  operator's electronic communications services ». Two mutants that survived here — the harness matching an expected
  `ref` anywhere in a line's references (`ref in g.refs`), the validator accepting a URL that only contains the text's
  path (`text in u`) — are killed by M3b-2's `test_a_limitation_line_is_named_by_its_first_reference_only` and failing
  fixture `r07_b2b_l34_2_cited_at_the_end_of_its_url` (a P1Y line citing C. postes et comm. électr. L34-2-1, repealed
  2004-07-10, whose URL contains L34-2's path). A third, in `limitation.dates` (`start <= e.date < end`: an act dated
  on a period's last day ignored), survived every suite; « Elle est acquise lorsque le dernier jour du terme est
  accompli. » (C. civ. 2229, read 2026-12-01), so an act on that day is in time.
  `test_an_act_on_the_last_day_of_a_b2b_prescription_interrupts_it` (the committed pack's two lines: an acknowledgement
  and a court claim on L110-4's last day, a court claim on L34-2's, a second act on the new last day, each the day
  after, the start date — the same date by construction, a new period from the same day — and the day before) kills it.
  Each mutant survived the whole unit suite without its test and was killed with it; the new tests on the old wording
  (the title, the fixture reasons, the scan) were seen failing on 328c838. No engine change, no figure changes.
- **What names a line: `basis` and `scope_fr`** (format; founder question, default a). M3b-2 words the fact form's
  prescriptions from two optional rule-pack/1 fields on a `limitation:` line and sets them in this PR's pack; set there,
  they would edit `20261208090100_…` after #59 merges, which the forward-only check refuses. So they land here: the
  schema fields, their validators and fixtures, the B2B lines (five years `basis: [l110_4, c_civ_2224]`; L34-2
  `scope_fr: des prestations de communications électroniques d'un opérateur`), the migration regenerated in place.
  `limitation_basis` refuses a basis not led by the line's first reference, naming a text the line does not cite, or
  beside an empty or missing `ref` (on cb9cb7b an empty one raised `IndexError`; a missing one was already refused). `limitation_basis_period` refuses a basis text whose
  quote does not state the line's period (its number in words or digits, then « an »/« ans », whole words): it reads
  the pack's own quotes of texts read on LibreJustice (L110-4 I, 2224 « … par cinq ans … », L34-2 « … d'un an … »,
  L218-2 « … par deux ans. »; 2240 states none), for every regime, where `statutory_constant` ties one text per period
  for B2B only. `limitation_scope` refuses a scope that is not a whole-word span of a quote of the basis (else the first
  reference), does not open with de, des, du, d' or pour (it is printed after the period, as a complement), has fewer
  than three words, or repeats the period; forclusion lines included. Both fields name, never compute: outside
  `compute_sha256` (design §7.7.4), which stays `3f14ff5f…`. Tests first, seen failing on dc06db8; 31 mutants killed,
  among them cb9cb7b's validator, a case-folded 20-character prefix, prescription lines only, the first reference only.
  The fact form's copy on #59 stays hard-coded and B2B-gated (`card.ts`); M3b-2 makes it data-driven from these fields.
  No figure changes.
  Verifier lows (2026-12-01): three fixtures close its test gaps, each seen failing on its mutant — a basis led by a
  text that states no period (`basis[0]` was never tried), a two-word scope (« de l'événement »: the floor is three), a
  scope opening with a word that only begins with « d » (« donné … »: not the elided « d' »). Both checks are lexical
  and say so: `states_period` does not parse « vingt et un ans » or « 2,5 ans » (no quoted text words a period so), and
  `limitation_scope` proves the scope is the text's words, not that it is the whole class (« pour les sommes dues »
  would load on L34-2); the committed scope is pinned by `test_the_statutory_figures` and the pack is TO VALIDATE.

### M3b-1 follow-up (2026-12-12)

Brief section C (plan `docs/design/m3b-1-followup-plan.md`), on #59's head 56a9308. One migration,
`20261209090000_engine_dirty_nestloop.sql`, after #59's `20261208090100`.

- **Dirty triggers without nested loops (B5).** plpgsql keeps a trigger statement's plan for the session; a transition
  table has no index. A small first update cached a nested loop over `old_rows` × `new_rows`, quadratic on a later bulk
  update: 20,000 parties' `public_body`, 1,275 ms in a fresh session, **31,191 ms** after a one-row update in the same
  session (56a9308); 1,256 / 1,260 ms with the fix. `engine_dirty_after_party` now finds the changed parties by a hash
  join, then reads their files by `account_party.party_id = any (…)` in a statement of its own;
  `engine_dirty_after_confirmation` and `engine_dirty_after_billing_identity` keep their bodies; all three run with
  `enable_nestloop = off`. On the way (B5, every read keyed): the billing identity's read of its owner's files had no
  index and read every servicer's ownership periods; a new index `claim_ownership_period_owner_idx (owner_organization_id,
  account_id)`, and `enable_seqscan = off` on the party's and the billing identity's functions. pgTAP `053a`: a
  catalogue guard (no trigger function naming both of its transition tables without `enable_nestloop = off`: five
  today, the two payment ones already had it), the three functions' exact settings, the marks of a one-row then a bulk
  update and of a one-file then a bulk confirmation, and both reads keyed (`pg_stat_xact_user_tables`: no sequential
  scan). Mutants killed: the party's old body, the confirmation without the setting, the index dropped, the billing
  identity without `enable_seqscan = off`.
- **A bank payment counts from the earlier of its booking and value dates (B4; founder question 25, default corrected
  2026-12-04).** Every pack, B2B included; it claims less, as `private.encaissement_date` (founder #2). L441-9 I (both
  versions read, the same sentence) dates a settlement when the funds are put at the creditor's disposal, and Cass. 1re
  civ. 23 juin 1993 (91-14.472) when the transfer is inscribed on the beneficiary's account; neither says which of the
  bank's two dates that is: OQ-62 stays open for counsel, the card says « à vérifier ». The ledger, the allocation job
  and their dates are unchanged; the engine's ledger loader (`engine_db`) maps:
  - an allocation the ledger dated at its payment's booking date, posted before the payment's first bank return of an
    allocation, is read at `payment_day(booking, value)` (`facts.payment_day`, `engine_db.allocation_day`); every other
    allocation keeps its ledger date (our servicing start; an allocation dated by a return; one made after a return on
    the booking day: the money returned is never read twice). The replay clamps cash to our servicing start;
  - a désimputation (`unalloc:`) returns the allocation at the date the engine read it at (live no day: « never
    allocated »); a bank return (`return:`) keeps its own date, so a return on the booking day still counts the days
    from the value date (claims less); a reversal of an allocation under any other key blocks the file
    (`ledger_unsupported`), never guessed;
  - one new set-based read per batch: the payments' booking and value dates and their first bank return's posting time
    (the payment's primary key, the reversals once per batch by `payment_id = any (…)`; EXPLAIN at 50k in
    `docs/benchmarks/engine.md`: no plan reads `ledger_entry` beyond an index). The 50k nightly, half its payments
    valued earlier, ran in 29.7–38.8 s against the base's 39.1 s the same hour (budget 5 minutes);
  - a note `payment_value_date` per payment and day read earlier (its date the day the replay counts, never before our
    start; its detail the booking date), after the replay's notes in the summary row, worded on the card « paiement
    comptabilisé le 15/06/2026, retenu au 05/06/2026, sa date de valeur étant antérieure : à vérifier (question ouverte
    OQ-62). »
  The harness takes a bank payment's `value_date` (a direct payment or a netting refuses it), and golden
  `b2b_invoice/flat-indemnity-per-invoice` gains P-A, 1 000,00 € booked 2026-06-15 and valued ten days before: F-A's
  penalties 7,90 € instead of 9,99 € (hand-checked in exact fractions in the case's header). Tests first, seen failing
  on 56a9308 (pure and DB): a Hypothesis ledger simulator (allocations, désimputations and bank returns over two files;
  the engine reads each allocation between its payment's day and its ledger date, a désimputed one live no day, from
  the booking date on what the ledger holds, never more than the payment), the golden case through the database, a
  désimputation then a new allocation, a partial return after the booking and one on it, another key blocking, the
  summary's note, the card's words and the E2E. Ten mutants killed (among them: the first return ignored, the
  désimputation dated literally, the booking date kept, the harness ignoring `value_date`, the loader's notes dropped,
  an unknown key read as a return, a later value date used, every allocation moved, the note ignoring our start).
- **The docs quote the card's words (brief C item 3).** CALCULATION_RULES §3.3's `cgv_rate` row and design §13's
  creditor-terms line quoted words the card never prints; both now quote it, and `card.test.ts` « the docs quote the
  card's own words » fails on any « » quote on those lines, or on CALCULATION_RULES' new « Payment date » row, that the
  card's functions or a card's title do not produce.

## Decision — B2C pack (M3b-2)

Plan `docs/design/m3b-2-plan.md` (its §1 the reading table, every text read on LibreJustice on 2026-12-12). Two
migrations: `20261209090100_rule_pack_b2c_invoice_consumer_b2c_20161001_r1.sql` (`make rule-packs`) and
`20261210090000_calc_card_limitation.sql`.

### The committed pack: `b2c_invoice.consumer_b2c` 2016-10-01 r1 — TO VALIDATE

No `rule_pack_validation` row, `SIGNOFF.yaml` unsigned: every figure is « Calcul indicatif — barème à valider ».

- **Applies by accrual day**, from the first late day 2016-10-01 (`coverage.first_late_day_from`), `transitional_ref:
  ord_2016_131_art_9`. A civil tape gives a B2C file no contract date, so `contract_date` would block every file; the
  old law art. 9 keeps for earlier contracts starts legal interest at the same act (C. civ. 1153 al. 3 « Ils ne sont dus
  que du jour de la sommation de payer, ou d'un autre acte équivalent … », 1139 in their versions to 2016-09-30), at the
  same legal rate (founder question 1).
- **Legal interest from the notice's receipt**: one stream `legal_interest` on the invoices' principal, `start:
  {event: formal_notice, date: received_on, requires_evidence: true}` (C. civ. 1231-6 « … à compter de la mise en
  demeure. », 1344), the legal rate of the creditor's category per semester, D1/D2 conventions. The engine's rules are
  M3a-4's: a notice counts recorded with its document (never the tape's), received after the invoice's due date
  (OQ-102), from the day after. C. civ. 1344's contract route (« … si le contrat le prévoit, par la seule exigibilité de
  l'obligation. ») is not used for a consumer (OQ-3).
- **Stop at a surendettement admissibility** (C. conso L722-14, both versions read: the same words to « … L. 733-1, »).
- **No €40** (`charges: []`: C. com. L441-10 II binds « Tout professionnel »; `flat_indemnity_regime` already refuses
  it outside B2B), **no capitalisation**, interest first (C. civ. 1343-1), `pre_cutoff` as B2B (founder question 3).
- **Two indicative prescriptions** (back office; nothing displays them yet, M3-06's alerts will): two years (C. conso
  L218-2) from the earlier of the invoice's **issue** and due dates — the law's start is the performance of the services
  (Cass. 1re civ. 19 mai 2021, 20-12.520 pt 7), which the file does not hold; an invoice is issued once they are
  performed, so its issue date is the latest known bound of that start (new **OQ-104**; founder question 2: design §7.3
  and §12 said the due date, 10/02/2028 for example 4; the pack gives 10/01/2028) — interrupted by an acknowledgement or
  a court claim (C. civ. 2240, 2241, 2231, 2242); and one year from the due date for the sums due for an operator's
  electronic communications services (C. postes et comm. électr. L34-2 al. 2; Cass. 2e civ. 14 mai 2009: a letter does
  not interrupt it), interrupted only by a court claim (OQ-105, as the B2B pack). Example 4: 10/02/2027 beside
  10/01/2028.
- **Hors calcul**: a judgment (C. civ. 1231-7).

### Validators (each with its named error and a failing fixture)

- `consumer_notice_start` (rule 10): a `consumer_b2c` interest stream starts at `{event: formal_notice, date:
  received_on, requires_evidence: true}` — never the due date (OQ-3), the sending date or without evidence.
- `admissibility_stop_missing` (rule 6): every stream of a consumer debtor's pack (`CONSUMER_DEBTORS`: consumer credit
  too, founder question 5; its fixture complies) stops at `surendettement_admissible`, by `stop` or `until`.
- `statutory_constant` (rule 7) for B2C: `P2Y` citing C. conso L218-2 from `item.issue_date` and/or `item.due_date`;
  `P1Y` citing L34-2 from `[item.due_date]`; no other period.
- Schema: `limitationAnchor` gains `item.issue_date`.

### Engine

- **A tape fact never interrupts or restarts a prescription (brief B8)**: `limitation.dates` counts only facts recorded
  with their document (`source != 'tape'`), as every start already did.
- **A credit note gets no limitation line** (`limitation.NOT_CLAIMS`: no claim of the creditor).
- `replay._limitation` resolves `item.issue_date`.

### The summary: « 0 with the reason »

An interest-family stream blocked because its notice is missing (`notice_missing`), has no receipt date
(`notice_without_receipt`) or was received on or before the invoice's due date (`notice_before_due_date`) bears
nothing: that is the computation. `engine.summary` writes it as a **note** of the item and component and shows the
figures (that invoice's interest 0); every other blocked status still blocks; the engine's statuses are unchanged
(founder question 4).

### The card and the fact form (brief B6, B8)

- Each note worded from what the facts are: never « non enregistrée » when a notice is listed (the tape's is listed,
  not retained: « aucune mise en demeure saisie avec sa pièce »); a charge's missing notice names the charge's day;
  « condition du contrat absente ou non remplie » (`term_missing` covers a term recorded false: M3b-4 separates them).
- `cardLines(summary, refs)`: the reasons after the chip's, then the notes, each sentence once whatever the number of
  components, the items it concerns named together (« F-1, F-2 : … »); `calc-cards.tsx` renders only it.
- **The wiring has a test a mutant cannot pass**: `worker/tests/test_card_wiring.py` derives every code the loader,
  the replay and the summary can write and requires its French case in `card.ts`, compares `card.ts`'s interest
  components with the engine's, and commits the summary's rows for twelve golden cases as
  `apps/web/src/lib/calc/summary-rows.fixture.json`, which `card.test.ts` renders (no code, every item by its
  reference, each sentence once).
- `public.account_calc_card`'s `pack` gains `limitation` (`private.rule_pack_limitation_lines`: kind, period,
  interrupted_by, scope_fr, the titles of its basis else its first reference, the OQs its references' notes name);
  `limitationEffect` words an acknowledgement's and a court claim's effect from those lines (C. civ. 2240, 2231; 2241,
  2242). The B2B texts come out word for word as before; the worker's DB test compares the card's lines of a B2C file
  with the vitest's fixture (`pack-limitation.fixture.json`), pgTAP both packs'.
- B2C effects: the notice « Intérêts au taux légal (C. civ. 1231-6) : à partir du lendemain de la réception, pour les
  factures échues avant elle (question ouverte OQ-102). »; an acceleration has none on an invoice; a judge's delay
  leaves legal interest at the base rate counted (OQ-59's default), said with OQ-59.
- B3: the invoice packs read no pending money; the card's words on it come with M3b-3.

## Decision — Schedules and professional loan (M3b-3)

Plan `docs/design/m3b-3-plan.md` (its §1 the reading table, every text read on LibreJustice on 2026-12-12; its §10 the
founder questions 1–26 with their defaults, each built). Two migrations: `20261211090000_professional_loan.sql` and
`20261211090100_rule_pack_professional_loan_professional_credit_20161001_r1.sql` (`make rule-packs`). Brief rules B2
(notice readings), B3 (money pending), B6 (card) and B7 (the loan fact form) are built here first.

### The committed pack: `professional_loan.professional_credit` 2016-10-01 r1 — TO VALIDATE

No `rule_pack_validation` row, `SIGNOFF.yaml` unsigned: every figure is « Calcul indicatif — barème à valider ».

- **Applies by contract date** from 2016-10-01 (`coverage.contract_date_from`; ord. 2016-131 art. 9: earlier contracts
  keep the old law, whose art. 1154 is not encoded). A contract before it is hors calcul (`outside_coverage`), never
  « no pack »: `rules.select_version` gives such a file the first version, whose coverage says so.
- **Streams** as design §7.4: the schedule's contract interest until the acceleration; late interest at the late rate,
  or the contract rate + the late margin, on `[principal, capitalised_interest]` from the day after a **counted**
  acceleration (`requires` a notice stating its delay, expired before it: Cass. 1re civ. 3 juin 2015; OQ-101's
  conservative default); legal interest from a received notice only without a late clause (C. civ. 1231-6).
- **L622-28** (version from 2016-10-01): in sauvegarde or redressement, a loan of a year or more keeps its contract rate
  on the capital, capitalisation stops; the late margin is not computed after the opening — the conservative default
  (OQ-58), not the text's rule: the exception covers the contract's late interest too (Cass. com. 16 juin 2021,
  20-13.989; review round 1, LAW-2). **Liquidation is hors calcul**, the conservative default (OQ-58), not the text's
  rule: L641-3 (both versions from 2016-01-01) applies « […] la première phrase de l'article L. 622-28 […] » to a
  liquidation, its loan exception included (Cass. com. 9 sept. 2026, 25-16.955; review round 1, LAW-1).
- **The contractual indemnity** once per loan, at its acceleration, the clause's percent of principal and échu contract
  interest, after a notice (C. civ. 1231-5 al. 1 and 5). **Capitalisation** only by the clause, a whole year after the
  late interest's first day, never after an opening (C. civ. 1343-2; L622-28 « Nonobstant les dispositions de l'article
  1343-2 du code civil, les intérêts échus de ces créances ne peuvent produire des intérêts. »).
- **Prescription** (indicative): five years (C. com. L110-4 I) from the earlier of the first unpaid instalment the
  replay finds and the acceleration, interrupted by an acknowledgement or a court claim (new **OQ-107**).

### Validators (each with its named error and a failing fixture)

`acceleration_notice_required` (rule 10: a loan pack's acceleration reads a notice with its delay),
`opening_keep_scope` (rule 6: L622-28's exception for sauvegarde and redressement only, `P1Y`, the contract rate
without the margin), `liquidation_hors_calcul` (rule 6), `not_yet_due_capital` (rule 8: a loan pack holds the capital
not yet due), `statutory_constant` for a professional loan (`P5Y` citing L110-4). The M3a-2 professional fixture gains
`requires` and `not_yet_due_capital` (its golden cases unchanged).

### Schedules and instalments (M3-07)

- **Import**: `public.import_schedule` (admin, ops manager, aal2; idempotent; compare and set on the file's latest
  version; a document of the file): a whole table only — seq 1…n, due dates increasing, the capital remaining chained
  down to 0 (`private.schedule_lines_error`), and (review round 1, ENG-6, migration `20261211090300`) its first line's
  capital and capital remaining make the capital lent ops type from the table, which a file of one loan's recorded
  terms must give too (`principal_minor`, `first_due_date`; a file of several loans shares its terms, compared with no
  loan's table); never an extract, never completed by a guess. The loader
  reads each loan's latest version.
- **Rebuild**: with no import, a file of one loan whose terms give `principal_minor` (terms-1 gains it, « capital
  emprunté », SQL and Python twins), the rate, the term and the first due date, monthly, without a deferral, gets
  `engine.schedule.from_terms` (French constant instalments, exact rationals): example 2's #38 and #39 to the cent. A
  recorded instalment the rebuild does not give blocks the file (`schedule_mismatch`). Rebuilt lines are computed at
  each replay, never stored. A loan of a pack with a schedule stream and no schedule is `blocked: schedule_missing`.
- **Instalments**: read per loan, due or not yet due each day; the waterfall unchanged (interest first, then the due
  capital, on the loan item); the capital not yet due held until a counted acceleration, noted on the card
  (`not_yet_due_capital`; founder question 10: one claim item per instalment is option b).

### Engine: per loan, covered items only, notice readings (brief B2)

- `_Run` computes coverage **before** the loans and iterates only covered items (EDC-2: an outside-coverage loan's
  acceleration never blocks the file); acceleration-anchored charges are computed **per loan** (the M3a-4 limit lifted).
- `rules.acceleration_cause` names why a notice does not justify an acceleration: `no_notice`, `notice_not_found`,
  `notice_from_tape`, `other_loan`, `no_receipt`, `notice_without_delay`, `notice_delay_zero`,
  `delay_not_expired:<received>:<last day>` — and a later notice of the loan whose delay had not expired on the
  acceleration's date (received after it included) defeats it, a cause of its own since review round 1
  (`later_notice:<received>:<last day>`; CA Angers 16 juin 2026, 21/01605, described in the plan exactly as it holds:
  a waiver on its facts; the engine judges none; new **OQ-106**); since review round 5 one received before the
  acceleration's notice whose longer delay still runs on its date too (`earlier_notice:<received>:<last day>`; no text
  read decides: the conservative default, OQ-106, founder question 32). Each last day falling on a Saturday, a Sunday
  or a public holiday is moved to the next working day (C. proc. civ. 642 by analogy, review round 1, **OQ-109**).
- `engine.readings`: the notice was « restée sans effet » when the arrears due at its receipt were unpaid at the end of
  its delay's last day (a probe replay of the file through that day: `arrears(L) − due_in(r, L] > 0`; OQ-108). Each input
  the file does not date is read both ways — a bank payment whose two dates straddle the last day (Cass. 1re civ. 23
  juin 1993: a transfer pays once credited, « le paiement était tardif »; OQ-62), money pending (rejected, or at each
  of its dates), a payment taken back by then, the seller's payments before our start — and an outcome is stated only
  when every reading gives it: `counted`; `regularised` (a note, the loan running on its schedule, « à vérifier »);
  else `blocked: acceleration_undetermined` with the tokens of what decides. Bounds (claims less): ~~more than three
  uncertain payments in one delay (`payments_beyond_three`), a payment moved more than three times
  (`payment_moves_beyond_three`)~~ (gone at review round 12: every payment is read at its two ends together, whatever
  their number), several loans with money pending or a payment taken back (`several_loans_pending`,
  `several_loans_taken_back`). Moves are noted with their dates (`payment_moved`). Review round 5: an acceleration
  counted on its own notice still reads each other notice of the loan whose delay ran past that notice's and ended
  before the acceleration (`rules.expired_notices`; the debtor still held it), each the same way and within the
  acceleration's nine probe replays: complied with in every reading, the acceleration is not counted — the loan runs
  on its schedule, a note `other_notice_regularised` « à vérifier » (OQ-106, founder question 32); read both ways, it
  is undetermined (`…,other_notice:<received>:<last day>`); left without effect in every reading, it counts. A loan's
  accelerations of one day are decided together, whatever their ids (review round 4): counted when one is (its
  readings having found every other notice whose delay ran past its own notice's left without effect), else
  undetermined when one is (each
  said), else each regularised one said.
- A schedule stream's `until` reads the counted acceleration where the pack reads a notice; a regularised one ends
  nothing; any other recorded acceleration still ends it (claims less, as M3a-4) — but one a later acceleration the file
  decided on its own notice supersedes (review round 2; round 3: dated strictly before it, whatever the ids, the same in
  another loan's reading as in the file; round 4: never past one the file counts or leaves undetermined) and the tape's
  of the day of one of ours (round 3: that one, recorded with its document).
- `term_false` (a term recorded « non ») is told from `term_missing` (absent), for the indemnity and the capitalisation.

### Money pending (brief B3)

`Facts.pending` (`PendingMoney`): read only by the packs whose acceleration reads a notice (`private.pack_reads_pending`
= `engine_db.pending_reading`: the loan packs). The loader's `_pending`, one keyed statement per batch: payments matched
or partially allocated on the file (their unallocated part, `private.payment_positions`; never an overpayment's review),
unmatched ones the file is a candidate for, the unallocated rest of a payment held on another file of the same debtor
(a borrower or co-borrower of both, the same client and currency), direct payments requested, and those refused at
booking until ops classify them (`public.direct_payment_settlement`, `public.settle_refused_direct_payment`: one row,
one command — the smallest mechanism; founder question 23). Refunds pending, refunded and returned money is rejected.
A note `payment_pending` per money (it is in no figure); the card counts them in one sentence, refused direct payments
included. The invoice packs read none; their cards say so (founder question 21 b).

### Dirty marking (brief B3, B5)

Statement-level triggers on `payment` (insert; update joining old and new rows with `enable_nestloop = off`, marking
only when what the loader reads changed), `payment_match_candidate` (insert, delete), `direct_payment` (insert, update),
`direct_payment_settlement` and `schedule_line` (insert). The keyed helper `private.engine_mark_pending_files` (nested
loops on) marks the files of the pending-reading packs and the same debtor's other ones; a servicer with no such file is
answered by one probe of the partial index `account_pending_reading_idx`. pgTAP 054 pins the settings. Since review
round 12 (`20261211090400`), money leaving a payment (a `cash_out`, or its reversal) marks every file the payment was ever
allocated to, its own and those it is proposed for (`private.engine_dirty_after_money_out`, on `ledger_entry`).

Every new read — the loader's schedules and money pending, the helper's — reads each table through its key in a lateral
subquery (`offset 0`), whatever the statistics (brief B5): `test_pending_reads_integration.py` plants 10,000 other files
in each table read and fails on `= any(array)` joins (the first version's sequential scans of `payment` and
`account_party`), since review round 12 for what the bank left of each payment and its last return too, with the
ledger planted, analysed or without statistics. The helper runs with sequential scans off: in a loan servicer's book its first question (« has this
servicer a file of a pending-reading pack? ») was planned as a scan « limit 1 », which for an invoice servicer would
read every servicer's files; the test asks it for an invoice servicer beside 10,500 loans. The 50k loans' world posts an opening per file (about 11 minutes): CI's `scale` job times 10,000
loans (`LOAN_FILES`), the 50k nightly being the local benchmark (`docs/benchmarks/engine.md`).

### The acceleration's notice in the database

`private.account_event_guard` (redefined whole): a named notice not a live notice of the file keeps its message; one
dated after the acceleration is refused with its own French message « déchéance du terme : la mise en demeure choisie
est postérieure à la déchéance ; une mise en demeure postérieure ne la justifie jamais », mapped on the page
(`fact_notice_after_acceleration`).

### The card and the fact form (brief B6, B7)

- `acceleration_not_justified` worded per cause as what ops should do (`accelerationCause`), the same words for every
  loan pack; `acceleration_undetermined` per token (`readingToken`); `schedule_missing`, `schedule_mismatch`; the
  liquidation's hors calcul. `test_card_wiring` derives the causes and tokens from the engine and requires each worded
  and listed (`ACCELERATION_CAUSES`, `READING_TOKENS`); the summary rows of twelve professional cases join the card's
  fixture (twenty-six and a `schedule_mismatch` row since review round 1).
- The fact form on a loan pack: a notice's « Délai de régularisation laissé (jours) » (0–365); an acceleration's «
  Mise en demeure préalable », required, from « Choisissez… », the file's live notices recorded with their document and
  dated on or before the acceleration (re-filtered when the date changes), each labelled with its receipt and delay, and
  « Aucune — la déchéance ne sera pas comptée »; effects said before sending; fact rows show a notice's delay and the
  notice an acceleration rests on.
- « Conditions »: each loan's schedule (source, version, next instalments) and « Importer le tableau d'amortissement »;
  the refused direct payments to « Classer ».

### M3b-3 « schedules + professional loan » review round 1 (2026-12-13)

One fix round on 37 findings (ENG-1 high, 22 medium, 14 low), tests first, each test seen failing on the slice's
`e145e0f` and each fix's mutant re-planted and killed (`docs/design/m3b-3-plan.md` « As built »). The pack moves to
**r2** (migration `20261211090200`, `make rule-packs`: notes and references only, r1's `compute_sha256`), the database
to `20261211090300_professional_loan_review.sql`. Texts read on LibreJustice on 2026-12-13: Cass. com. 9 sept. 2026,
25-16.955; Cass. com. 16 juin 2021, 20-13.989; C. proc. civ. 642; Cass. 3e civ. 8 mars 2018, 17-11.312; C. com.
L641-3, L622-28 and L643-1 again.

- **LAW-1** (medium): liquidation hors calcul was presented as L641-3's rule « without the loan exception »; L641-3
  applies L622-28's first sentence, its exception included, and Cass. com. 9 sept. 2026 reads it so. Kept as the
  conservative default; r2's note, the validators' messages, the plan, the golden comments and the card say so, the card
  « ne sont plus calculés : à vérifier (question ouverte OQ-58) »; OQ-58 cites the decision; founder question 28.
- **LAW-2** (medium): « the late margin stops » was presented as L622-28's rule; Cass. com. 16 juin 2021 reads the
  exception as covering contractual late interest. Kept as the default; the kept segment now carries the note
  `margin_not_counted` (« majoration de retard non comptée après l'ouverture de la procédure collective le […] : seul le taux du contrat court sur le capital ; à vérifier (question ouverte OQ-58). »).
- **MONEY-1** (medium): the indemnity's base is the clause's own (`contract_terms.contractual_indemnity.base`), within
  the pack's declared base; one outside it is never guessed (`blocked input_not_allowed`, worded). Golden
  `pack-indemnity-clause-base-capital` (978,02 €), `pack-indemnity-clause-base-outside`.
- **LAW-3** (medium): a contract without a late clause is no missing input when the pack declares its fallback
  (`enabled_if_absent` the same terms): note `late_clause_absent`, legal interest from the notice (golden
  `pack-no-late-clause`).
- **LAW-4** (medium): a notice's last day on a Saturday, a Sunday or a public holiday moves to the next working day
  (C. proc. civ. 642 by analogy, the FR-conservative calendar of any year: `engine.calendar`), the conservative default
  (OQ-109, founder question 27); note `notice_delay_extended`; the days read are in the inputs hash.
- **LAW-5** (medium): a pack applied by contract date sets aside each loan whose own contract date (its issue date) is
  before its coverage (`outside_coverage` per item, EDC-2 on the committed pack); a file already hors calcul from our
  start is not split.
- **CARD-1 / UI-5** (medium): a bound (`payments_beyond_three`, `payment_moves_beyond_three`, `several_loans_*`,
  `readings_beyond_budget`) or `schedule_missing` is worded as its own sentence, never « réglé ou non ».
- **QUOTE-1 / UI-10** (low): every cut « […] »; `test_quote_cuts.py` scans the slice's surfaces (UI ellipses allowed).
- **VAL-1** (low): `statutory_constant` pins the professional prescription's `from`; new `late_fallback_condition`
  (the fallback only without the late clause); a failing fixture each.
- **TEST-1 / UI-15** (low): the loader's test plants `partially_allocated`, `refunded`, `returned` and a same-debtor
  file in another currency (another client's cannot share the debtor: `account_party_same_client`).
- **CARD-2 / UI-4** (medium): `delay_not_expired` (the notice's own delay, Cass. 1re civ. 3 juin 2015, no open question)
  and `later_notice` (OQ-106, « à vérifier ») are told apart; neither asks to re-date a recorded acceleration.
- **DOC-1** (low): PROGRESS counts the pack's references from a test (`test_professional_pack`).
- **ENG-1** (high): every loan's accelerations are decided in date order; a reading counts another loan's acceleration
  only as the file counted it (dated before, within the reading), never the one being decided; another loan's
  undetermined one makes this one undetermined (`several_loans_undetermined`). Golden `pack-two-loans-other-regularised`.
- **ENG-2** (medium): a delay ended before our start is read without our payments dated after its last day (golden
  `pack-notice-before-start-late-payment`, a property: no payment after the delay turns undetermined into counted).
- **ENG-3** (medium): the instalments due inside the delay are taken off by their capital and the contract interest
  the reading posted (none when not claimed or stopped); those due before our start by the interest the opening may
  hold (both ways: a difference is undetermined). Golden `pack-partial-payment-interest-not-claimed`.
- **ENG-4** (medium): a payment désimputé and pending again is one input, read once (rejected or at its dates), counted
  once toward the bound; a DB path test (allocate, désimputer, load).
- **ENG-5** (medium): a file hors calcul from our start decides no acceleration (golden
  `pack-outside-coverage-acceleration-before-start`).
- **ENG-6** (medium): the import's first-line check (above); pgTAP 054 refuses a tail, a missing capital lent and
  a table against a file of one loan's terms, and compares none in a file of several loans.
- **ENG-7 / UI-1** (medium): a note `payment_pending` per money (`<state>:<money id>`); the card counts moneys.
- **DB-1** (medium): `direct_payment_settlement` is read as its direct payment is (the servicer's staff), never by the
  client's members (pgTAP 054 flipped).
- **ENG-8** (low): an acceleration not justified after a regularised one says its cause, the acceleration named by its
  date (`since`).
- **PERF-1** (low): a file reads at most `readings.PROBE_BUDGET` = 9 probe replays a night; an acceleration whose
  readings would exceed what is left is not counted (`readings_beyond_budget:<n>`, founder question 29); readings stop
  at the first disagreement. Measured in `docs/benchmarks/engine.md` (a 50k world at the budget).
- **UI-2** (medium): a fact row looks the named notice up among every notice: voided, the tape's, or recorded.
- **UI-3** (medium): the notice option is short, its date first (« 15/09/2025 — reçue, délai 8 j »); the mobile E2E
  measures the selected text in the select's font.
- **UI-6** (medium): `schedule_missing` says why (`terms_incomplete`, `not_monthly`, `deferral`, `several_loans`), each
  worded; « Conditions » states the rebuild's conditions and a refused rebuild.
- **UI-7** (medium): only money that may change an undetermined acceleration is said to (its note led by the loan).
- **UI-8** (medium): a move is « désimputé le […] puis imputé de nouveau » (the day of the new allocation is not read).
- **UI-9** (low): the fact form checks the chosen notice before saving (no receipt, no delay, 0, a delay not over).
- **UI-11** (low): the import names the line (the parser's, or the database's in French); a first line; « Classer »
  asks its own motif.
- **UI-12** (low): a term's name in lower case after « : ».
- **UI-13** (low): `noticesOf`, `factDetail`, `factErrorCode` are pure and tested; the E2E classifies a refused direct
  payment, imports a second version and is refused from a stale page; screenshots of both.
- **UI-14** (low): boundary cases for E1 (a payment valued on the last day), E6 (a later notice ending on the
  acceleration's day) and E10 (three moves read, four not).

### M3b-3 « schedules + professional loan » review round 2 (2026-12-13)

Seven findings on `d060f11` (two medium, five low), each reproduced by a probe first, fixed at the root, tests first
(each seen failing on `d060f11`, or, for a surviving mutant, failing under it), each fix's mutant re-planted and killed;
none left open. Plan « As built, review round 2 ».

- **probe-budget-per-file** (medium): the nine probe replays were the file's, so earlier loans' readings left a later
  loan's acceleration uncounted although one reading decided it (ten loans: the tenth `readings_beyond_budget:1`, the
  card saying « 1 lectures […] au-delà des 9 »). The budget is now each acceleration's (`n > PROBE_BUDGET`, nothing
  spent): an acceleration's outcome never depends on another's readings; the card says « au-delà des 9 qu'un calcul lit
  pour une déchéance du terme »; founder question 29 reworded. Golden `pack-ten-loans` (10 697,20 €),
  `pack-two-loans-straddling-transfers` (eight readings each); `test_engine_readings` counts the replays. A file's
  replays now grow with the accelerations it decides (nine each at most): the 50k loans' nightly with every file at
  the budget ran in 214.2 s (300 s), the B2B nightly in 30.6 s; ten loans read eight ways each replay in 75.6 ms
  (`docs/benchmarks/engine.md`).
- **earlier-not-justified-acceleration-dropped** (medium): the schedule ended at an acceleration not justified before a
  regularised one while the outcome said « regularised » (187,34 € of contract interest silently not counted under
  « Calcul à jour »). One rule now gives both the schedule's end and the card: an acceleration followed by a later one
  the file decided on its own notice (counted, undetermined or regularised) is superseded and ends nothing — as a counted
  one after a premature one already did (`pack-later-notice-new-acceleration`); every acceleration neither decided nor
  superseded (ours not justified, or known from the tape only) ends the schedule at the earliest and is a status of its
  own, by its date; another loan's superseded ones end nothing in a reading either. Golden
  `pack-regularised-earlier-not-justified`, `pack-regularised-earlier-two-not-justified`,
  `pack-regularised-between-not-justified` (both orders), `pack-undetermined-earlier-not-justified`,
  `pack-two-loans-other-superseded`; unit tests for two open ones and the tape's. (Review round 3: « in a reading
  either » held only when the superseding acceleration was dated before the one the reading decides — it now holds
  whatever the order, `new:superseded-after-another-loans-reading` below.) An acceleration dated on or after the
  file's hors-calcul date is read by no rule, the tape's included (one known from the tape only was said
  `acceleration_missing`, blocking a file already hors calcul): a unit test.
- **surviving-mutants** (low): V1 golden `pack-notice-before-start-paid-after-delay`; V2
  `pack-notice-before-start-seller-interest`; V5 `pack-two-loans-other-undetermined`; V8 a test that the days a delay
  read change the inputs hash and the others do not; V9 replaced by the per-acceleration budget's tests; V15
  `pack-two-loans-other-regularised-cent-short`; L8 a DB test of a file of two loans (`several_loans`); L9 the loader
  test's partially allocated payment now has 200,00 € allocated (400,00 € pending); the keyed-read test plants 20,000
  direct payments and their settlements and asserts each state it found. V4 and V11 appear equivalent (not
  re-checked; review round 3, `new:adr-equivalence-claim-unproven`).
- **extension-note-other-loan** (low): `_extended` read the first notice of any loan received on the day; it now reads
  the notice the cause found (`rules.later_notice`, one helper for both). Golden `pack-two-loans-notice-extended`.
- **oq109-card-words** (low): OQ-109 quotes the card's sentence (« délai de la mise en demeure reçue le […] expirant le
  […], prorogé au […], premier jour ouvrable (C. proc. civ. 642 par analogie) : à vérifier (question ouverte OQ-109). »);
  a vitest matches it against the card's note.
- **progress-stale-counts** (low): PROGRESS's counts restated from this round's final runs.
- **calendar-quote-cut-unmarked** (low): `engine.calendar` quotes Cass. 3e civ. 8 mars 2018 with its « […] »;
  `test_quote_cuts.py` checks that a quote of the pack's references carries the pack's cuts on every slice surface.

### M3b-3 « schedules + professional loan » review round 3 (2026-12-13)

Seven findings on `76f305a` (three medium, four low), each reproduced by a probe first, fixed at the root, tests first
(each seen failing on `76f305a`, a survivor's test failing under its mutant), each fix's mutant re-planted and killed
(15 engine mutants against the golden set and five pure test files; 4 card mutants, three killed by `card.test.ts` and
the fourth — a note code dropped from `NOTE_CODES` — by a `test_card_wiring` test written for it).
None left open as a finding; the two legal questions the fixes answer by a conservative default are below (« Left
open »). Plan « As built, review round 3 ».

- **new:superseded-after-another-loans-reading** (medium): an acceleration was superseded only « so far » in another
  loan's reading, so when the superseding one was dated after the acceleration being read, the reading ended that
  loan's schedule at its premature acceleration while the file ran it on its schedule (PRO-A « regularised » under
  « Calcul à jour », 19 700,93 €, although the file's own allocation left #39 a cent short). Supersession in a reading
  is now known from the facts: a loan's accelerations dated before its last acceleration justified by its notice
  (`rules.acceleration_cause` None, computed for every one before any reading; `_Loan.superseded_in_reading`) — ~~each is
  superseded in the file too, the first justified one after it always being decided~~ (false past a justified one the
  file counts or leaves undetermined, whose later ones it never reads: corrected at review round 4). Golden
  `pack-two-loans-other-superseded-after` (AB after AA: 20 779,45 €, AA counted) and `-between` (the last justified
  acceleration supersedes, not the first).
- **new:same-day-supersession-by-id** (medium): an acceleration of the same day as the one decided was superseded or
  not by the order of the random event ids. Only one dated strictly before the acceleration decided is superseded
  (`_Loan._before`); a tape acceleration dated the day of one of ours is that one, recorded with its document as the
  card asks (« à enregistrer avec sa pièce »): it adds nothing (`_Loan.matched`, a tie-break from the facts, the source
  and the date). Golden `pack-regularised-same-day-not-justified-first`, `-last` (18 703,58 € each, `no_notice` by its
  date), `pack-regularised-same-day-tape-first`, `-last` (18 890,92 € each).
- **new:same-day-later-notice-not-read** (medium): a notice received the same day as the acceleration's notice was never
  read as a later notice, so an acceleration was counted although the debtor still held that notice's delay on its date
  (22 143,22 €, no « à vérifier »). No text read says whether such a notice is « postérieure »: the conservative default
  (claims less) reads it as one (`rules.later_notice`: received on or after the notice's receipt day), « à vérifier »
  (OQ-106 widened, founder question 31); the card no longer calls it « postérieure » (« une autre mise en demeure, reçue
  le […], au plus tôt le jour de celle sur laquelle repose la déchéance […] »). Golden `pack-later-notice-same-day`
  (19 628,93 €).
- **new:tape-acceleration-superseded-unsaid** (low): a seller's acceleration known from the tape only, superseded by
  one of ours decided on its notice, was said only by the generic `tape_event_ignored`. It stays superseded (the loan
  runs on its schedule or from ours, as OQ-106's default reads a later notice whose delay had not expired on an
  acceleration's date) and is now said by a note naming both dates, « à vérifier (question ouverte OQ-106) » — whether
  our later notice and acceleration undo the seller's is the waiver the engine never judges (founder question 30; (b)
  it would end the schedule's interest at its date and block until recorded or corrected, which claims less). Golden `pack-regularised-tape-earlier`; `test_a_tape_acceleration_is_superseded_or_said`.
- **new:later-notice-named-ends-earliest** (low): with several later notices defeating an acceleration, the cause named
  the first received, so a new acceleration after the day the card named could be defeated again. It names the one
  whose delay ends last, then the one needing no extension past a closed day, then the one received last (the id only
  between notices alike in all three, whose words are the same). Golden `pack-later-notices-latest-day`;
  `test_the_later_notice_named_is_the_one_whose_delay_ends_last` (three orders: by receipt, by id, by latest receipt),
  `test_of_two_later_notices_ending_the_same_day_the_one_needing_no_extension_is_named`.
- **new:surviving-mutants-r3** (low): X01, X06 and X07 are the three findings above; X05 (the hors-calcul day itself)
  `test_an_acceleration_after_the_file_is_hors_calcul_is_not_read` now reads the liquidation's own day, both sources;
  X17 `test_no_extension_note_for_a_notice_whose_delay_the_cause_never_read` (a tape notice ending on a Saturday);
  X16 golden `pack-two-loans-same-day-before-start` (two loans accelerated the same day before our start: the one
  whose opening decides is counted, never « indéterminée » because of the other's). The round's own card mutant that
  dropped `tape_acceleration_superseded` from `card.ts`'s `NOTE_CODES` (the list the vitest « words every note the replay
  writes in French » reads) survived `card.test.ts`: `test_every_note_a_golden_case_writes_is_listed_in_the_card_s_note_codes`
  now checks that every note a golden case expects, and every note of the card's fixture, is listed there.
- **new:adr-equivalence-claim-unproven** (low): round 2's line now says V4 and V11 « appear equivalent (not
  re-checked) ».

### M3b-3 « schedules + professional loan » review round 4 (2026-12-14, finished 2026-12-20)

Three findings on `7f61f42` (two medium — one a regression of round 3's first fix, one pre-existing since the build —
and one low), each reproduced by the verifier's probe and checked against the code first, fixed at the root, tests
first: golden `pack-two-loans-before-start-other-final`, `pack-two-loans-same-day-before-start-payment`,
`pack-same-day-two-notices` and four `test_engine_readings` tests fail on `7f61f42`; the round's other four goldens, one
new test and one strengthened one pass there by design (each kills a mutant). Mutants re-planted on the final code
against the golden set and five pure test files (CI=true): this round's 23 engine mutants (R4-M1 to R4-M24; R4-M22,
« a loan's day read twice », dropped unrun: a loan's day is read once) and the verifier's Y05 and Y07 are all killed —
R4-M4 and R4-M6 by goldens written for them, R4-M16 (the delay's last day not returned beyond the probe budget) once
`test_each_acceleration_s_probe_replays_are_bounded` checked that the money pending names the loan, R4-M21 (an
undetermined acceleration beside a regularised one of its day read as regularised) once
`test_one_day_s_accelerations_of_a_loan_are_decided_whatever_their_ids` read that pair; the verifier's Y12, carried onto
the new code, survives and is equivalent (below). None left open. Plan « As built, review round 4 ».

- **new:superseded-in-reading-past-a-final-one** (medium, a regression of round 3): in another loan's reading, round 3
  superseded that loan's accelerations dated before its last acceleration justified by its notice; but the file stops
  a loan at its first counted or undetermined acceleration and never reads its later ones, so one dated before those
  is never superseded in the file. When the reading runs to our start (its delay having ended before it), a payment
  dated by the delay's last day is allocated at our start, after the other loan's final acceleration: two loans
  boarded on 2025-10-10, PRO-A's AA (2025-09-01) was counted (20 575,75 €; 19 559,37 × 7,2 % × 82 / 365 = 316,3795…
  → 316,38 € of late interest) because its reading superseded PRO-B's ABF (2025-09-05, final in the file) by ABJ
  (2025-11-05, never read), posted PRO-B's #3 interest (5,00 €, due on our start) and read P0 as paying PRO-A
  850,00 € < 853,90 €, while the file's own allocation pays it 855,00 €. Now (`_Loan.superseded_in_reading(day)`):
  those dated before the loan's first acceleration justified by its notice dated on or after the reading's day, else
  before its last justified one — within what a reading reads, exactly those the file supersedes (a justified one
  dated between the reading's day and the reading's end is dated by our start, its own delay ended before it: counted
  or undetermined, never regularised, so final in the file). Golden `pack-two-loans-before-start-other-final` and its
  same-day form `pack-two-loans-same-day-before-start-payment` (20 259,37 € each, both accelerations undetermined, as
  on `76f305a`); `pack-two-loans-other-superseded-before` (every justified one dated before the reading's day: the
  last supersedes, never the first — 20 779,45 €), `pack-two-loans-other-not-justified-after-regularised` (one not
  justified after the last justified is never superseded — 19 690,92 €);
  `test_another_loan_s_accelerations_superseded_in_a_reading_are_the_file_s`. The docstrings, CALCULATION_RULES,
  COMPLIANCE, the plan, round 3's line above and goldens `pack-two-loans-same-day-before-start` and
  `pack-two-loans-other-superseded-between` now say so.
- **new:same-day-decision-order-by-id** (medium, pre-existing): a loan's accelerations of one day resting on different
  notices were decided in the order of their random ids, the first counted or undetermined one stopping the others:
  DT-B on MED-1 (its delay ending before the pending PAY-1) counts, DT-A on MED-2 (its delay holding PAY-1) is
  undetermined, so the file was at 20 961,50 € or 19 628,93 € « bloqué » by the ids. « In date order » (plan §5.2) is
  now total: a loan's accelerations of one day are each read and decided together (`_Run._decide_day`) — counted when
  one counts (whichever way the others go, the loan is accelerated that day; one regularised beside a counted one
  already gave « counted » in either order); else undetermined when one is, each said with what decides it
  (`Outcome.also`) and the money pending by each delay noted on the loan; else each regularised one is said. One
  regularised beside a counted or undetermined one is no longer said (on `7f61f42`, by the ids): its note's « le prêt
  continue selon son tableau » would be false that day. Loans of one day are still decided loan by loan, and what a
  reading reads of another loan's acceleration of its own day never depends on that order: it is never counted there
  (round 1: only one dated before the acceleration read) and whether it ends that loan's schedule there is known from
  the facts (the first finding). Golden `pack-same-day-two-notices` (20 961,50 €: indemnity 5 % × 19 628,93 =
  981,4465 → 981,45 €; late interest 19 560,47 × 7,2 % × 91 / 365 = 351,1238… → 351,12 €; review round 5: undetermined,
  19 628,93 €, MED-2's delay having run past MED-1's and holding PAY-1);
  `test_one_day_s_accelerations_of_a_loan_are_decided_whatever_their_ids`,
  `test_one_day_s_accelerations_all_regularised_are_each_said`, the property
  `test_one_day_s_accelerations_never_depend_on_their_ids`, and
  `test_no_loan_golden_case_depends_on_its_accelerations_ids` (every loan case with two accelerations or more, 30,
  replayed with their ids sorting the other way round: the same statements and figures; on `7f61f42`
  `pack-same-day-two-notices` differs). ~~Whether a later notice the debtor complied with undoes an acceleration
  resting on an earlier notice left without effect is OQ-106's question, its default unchanged (only a later notice
  whose delay runs on the acceleration's date defeats it; brief B2, not reopened): DT-B alone counts, so DT-B beside
  DT-A counts too.~~ That default claimed more and no text read decides it (corrected at review round 5,
  `new:other-notice-delay-default-claims-more`): DT-B counts only when MED-2, whose delay ran past MED-1's, was left
  without effect too, so with PAY-1 able to have paid #39 inside MED-2's delay both are undetermined.
- **new:surviving-mutants-r4** (low): Y05 (every acceleration of ours read as justified) golden
  `pack-two-loans-other-not-justified-later` (only one justified by its notice supersedes: AA regularised, 19 690,92 €;
  under Y05 counted, 20 769,44 €); Y07 (a tape acceleration matched only by one of ours naming a notice) golden
  `pack-tape-same-day-as-ours-without-notice` (no `tape_acceleration_superseded`). Y12 (« only up to the loan's final
  one ») guarded the first finding: the round-3 rule it would have corrected (R4-M3) and the new rule's other mutants
  (« strictly after the day », « the last of those on or after », the first justified as the fallback, no fallback,
  « before the reading's day », the reading's end for its day, any recorded acceleration as the anchor) are killed by
  the round's goldens. Carried onto the new code it is equivalent: in a reading of `day`, the other loan's final
  acceleration is dated on `day` (then the same anchor) or before it — and then `_Run._so_far` reads it as the file
  counts it when dated by the reading's end, and past that end both anchors fall after everything the reading reads.

### M3b-3 « schedules + professional loan » review round 5 (2026-12-20)

Two findings on `045af94` (one medium — partly pre-existing since the build, extended and called conservative at round
4 — and one low), each reproduced by the verifier's probes and checked against the code and CA Angers 16 juin 2026
(21/01605, re-read in full on LibreJustice on 2026-12-20) first, fixed at the root, tests first: goldens
`pack-other-notice-complied`, `-complied-same-day`, `-earlier-complied`, `-undetermined`, `pack-earlier-notice-running`
and the changed `pack-same-day-two-notices`, and `test_engine_readings`'s new cause cases and tests, fail on `045af94`;
`pack-other-notice-left-without-effect`, `test_an_acceleration_s_own_notice_decides_first` and the five survivors'
goldens pass there by design (each kills a mutant).
Mutants re-planted on the final code against the golden set and five pure test files (CI=true): this round's twenty
(R5-01 to R5-20), the verifier's six survivors and the earlier rounds' still applicable (R4-M*, Y05, Y07, V01–V16) —
all killed, results in the plan's « As built, review round 5 »; five of this round's only once a test was written or
strengthened for each, every one of those seen failing on `045af94` but the first: R5-19 (another notice's running
delay read without its extension) by `test_a_delay_ending_on_a_closed_day_ends_on_the_next_working_day`'s Monday case,
R5-12 (the other notices' readings not counted in the budget) by the two-notice case of
`test_the_other_notices_read_share_the_acceleration_s_budget`, R5-20 (the last undetermined notice named) by
`test_of_two_other_notices_read_both_ways_the_first_is_named`, R5-16 (the other notices' readings' notes dropped) by
`test_a_move_another_notice_reads_is_said`, R5-17 (another loan's undetermined acceleration ignored in another notice's
reading) by golden `pack-two-loans-other-notice-several-undetermined` (19 669,04 €: 18 703,58 + 900,00 of principal and
PRO-A's #40 interest 65,46, both accelerations undetermined). One legal question left to counsel with its conservative
default (« Left open »). Plan « As built, review round 5 ».

- **new:other-notice-delay-default-claims-more** (medium): no text read decides whether another notice of the loan the
  debtor still held undoes an acceleration resting on a notice left without effect, yet the default built counted it
  (claims more), the card said nothing « à vérifier », and round 4 called it conservative (COMPLIANCE OQ-106 « Default
  (conservative, built) », « Left open », round 4's line above and PROGRESS « default unchanged, founder question
  18 »). CA Angers 16 juin 2026 held, on 19 September 2019, « […] le délai de 15 jours qu'elle lui avait accordé pour
  régulariser le montant de l'impayé dans son courrier du 9 septembre 2019, reçu au vu de la signature de l'avis de
  réception, n'était pas expiré, de sorte que les conditions de l'acquisition d'une nouvelle déchéance du terme du prêt
  n'étaient pas réunies […] »: a later notice's delay still running; it decides neither a notice received before the
  acceleration's with a longer delay still running (the verifier's q3: 20 957,65 € counted) nor a notice complied with
  whose delay ran past the acceleration's notice's and ended before the acceleration (q1, q2: 19 974,50 € counted).
  Now (the conservative default, claims less, « à vérifier », OQ-106 widened, new founder question 32): a notice of the
  loan whose delay runs on the acceleration's date defeats it whenever received (`rules.running_notice`; one received
  before the acceleration's notice is `earlier_notice:<received>:<last day>`, worded on the card); and an acceleration
  counted on its own notice reads each other notice whose delay ended after that notice's own last day and before the
  acceleration (`rules.expired_notices`), within its nine probe replays: complied with in every reading → not counted,
  the loan on its schedule, note `other_notice_regularised` (« […] le prêt continue selon son tableau. Choix par défaut,
  à vérifier (question ouverte OQ-106). »); read both ways, or past a bound or the budget → undetermined, the token
  `other_notice:<received>:<last day>` after what decides, the card saying first that the acceleration's notice was left
  without effect and that the other notice's delay was read; left without effect in every reading → counted (as an
  acceleration recorded after the later notice's delay already did). A notice whose delay ended by the acceleration's
  notice's own last day is never read (the debtor held no delay past it). Its own notice decides first: regularised or
  undetermined there, no other notice is read. Figures (by hand, exact fractions, half-up per line): q1 and q2
  18 890,92 € (pack-regularised's: #40–#42 65,46 + 62,45 + 59,43 = 187,34 on 18 703,58), q3 19 628,93 € (blocked, the
  schedule ending at the acceleration: 19 560,47 + 68,46), `pack-other-notice-left-without-effect` 20 961,50 € (5 % ×
  19 628,93 = 981,4465 → 981,45; 19 560,47 × 7,2 % × 91 / 365 = 351,1238… → 351,12), `pack-same-day-two-notices` now
  undetermined (19 628,93 €; it counted at 20 961,50 € — the verifier's R4-M9 reading). `_decide_day`'s « counted when
  one counts » stays: a counted acceleration's readings read every other notice whose delay ran past its own notice's,
  so another of the day, resting on a notice whose delay ended no later, is no reason not to count it. Golden cases
  above; `test_the_notice_s_cause` (an earlier running notice; deliberately changed: one received before the
  acceleration's notice was « no later notice »),
  `test_the_running_notice_named_is_the_one_whose_delay_ends_last_whenever_received`,
  `test_the_other_notices_read_are_those_whose_delay_ran_past_the_notice_s` (the bounds of the window),
  `test_the_other_notices_read_share_the_acceleration_s_budget` (nine replays counted; fifteen
  `readings_beyond_budget:15,other_notice:…`), `test_the_extension_of_another_notice_read_is_said`,
  `test_an_acceleration_s_own_notice_decides_first`, and
  `test_one_day_s_accelerations_of_a_loan_are_decided_whatever_their_ids` (deliberately changed: its pair on MED-1 and
  MED-2 with PAY-1 now undetermined, with VIR-R now each regularised); card.test.ts « says another notice of the loan
  read for an acceleration, to check (review round 5, OQ-106) »; `test_card_wiring` lists `earlier_notice`,
  `other_notice` and `other_notice_regularised` and renders five of the cases.
- **new:surviving-mutants-r4-verifier** (low): each survivor killed by a test written for it, its output checked by
  hand: V04 (`continue` → `break` once a loan is final) golden `pack-two-loans-final-then-other-loan` (PRO-B counted
  on 2025-09-20, PRO-A's AA still read and counted on 2025-10-20: 20 981,79 €; under V04 19 723,12 €); V09 (another
  loan's final acceleration read past the reading's end) golden `pack-two-loans-other-undetermined-after-delay` (AA
  counted, 20 869,44 €; under V09 `several_loans_undetermined`, 19 669,04 €); V05 (`schedule_missing` returning a last
  day) golden `pack-schedule-missing-pending`, V06 (`several_loans_undetermined` returning one) golden
  `pack-two-loans-other-undetermined-pending`, V17 (the money pending read up to our start) golden
  `pack-notice-before-start-pending-after-delay` — in each the `payment_pending` note names no loan; V02 (the day's
  undetermined details in descending order) `test_one_day_s_accelerations_of_a_loan_are_decided_whatever_their_ids`
  now reads the statuses' order (the summary stores the reasons in it). V03 (details not de-duplicated) is equivalent,
  as the verifier found: `_Run._status` adds a status only when not already there, and a repeated detail gives the
  same status.

### M3b-3 « schedules + professional loan » review round 6 (2026-12-20, finished 2026-12-21)

Three findings on `db8e2b7` (two medium — one pre-existing since the build, the other new in round 5 and pre-existing
for the acceleration's own notice — and one low), each reproduced by the verifier's probes and checked against the code
and the texts first (Cass. 1re civ. 8 janv. 2020, 18-23.252, and CA Douai 19 déc. 2024, 22/03297, read in full on
LibreJustice on 2026-12-20), fixed at the root, tests first: goldens `pack-other-notice-no-receipt`,
`-no-receipt-complied`, `pack-notice-nothing-due`, `pack-other-notice-nothing-due` and
`pack-notice-before-start-nothing-due`, fourteen `test_engine_readings` cases, card.test.ts's two new cases and four
`test_card_wiring` tests fail on `db8e2b7`; goldens `pack-other-notice-ended-on-the-extended-day` and
`pack-earlier-notice-extended` and the other new tests pass there by design (each kills a mutant). Mutants re-planted
on the final code against the golden set and five pure test files (CI=true): this round's 25 (R6-01 to R6-26 but
R6-09, whose line was simplified away: a notice without a recorded receipt is dated by its sending in the database),
the verifier's W02–W18 and the earlier rounds' still applicable (R5-01 to R5-20, V02, V04, V05, V06, V09, V17, R4-M1,
-M3, -M4, -M6, -M7, -M8, -M10, -M13 to -M17, -M21, -M24, Y05, Y07, V01, V07, V08, V11 to V16) — 93, all killed, two of
this round's only once a test was written for each, both seen failing on `db8e2b7` and under their mutant: R6-24 (the
contract interest posted on our start for an instalment due after the receipt not taken off) by
`test_a_notice_received_before_our_start_and_its_instalment_due_on_it`, R6-26 (another notice's day read forgetting
our start) by `test_another_notice_received_before_our_start_when_nothing_was_due`; the verifier's W01 equivalent
(below). Card: twelve (CR6-1 to CR6-12: « réglé » for nothing due, the start variant, the receipts swapped, the day
read, the no-receipt sentence and token, the codes unlisted, « à vérifier » dropped, the sending date's field, the
other notice's delay), each killed by card.test.ts or `test_card_wiring`. Two legal questions left
to counsel with their conservative defaults (« Left open »). Plan « As built, review round 6 ».

- **new:other-notice-without-receipt-ignored** (medium, pre-existing since the build for another notice): the loan's
  other notices were read only with a recorded receipt (`rules._other_notices`), so a notice sent with a delay but
  whose receipt is not recorded — `public.record_account_event` accepts one, the card words it « envoyée le […]
  (réception non enregistrée) » — was never read, and an acceleration resting on another notice counted (the verifier's
  p3: 20 961,50 €; p1: 19 974,50 €) while B2's « a notice without a recorded receipt does not start a delay », written
  for the notice an acceleration rests on (where it claims less), claimed more for another, and OQ-106 called the
  default conservative. B2's first rule decides it: an input the file does not date is read both ways. Received, such
  a notice's delay may run on the acceleration's date (it would defeat it, `running_notice`) or end before it
  (`expired_notices` would read it) — sent after the acceleration, received after it at the earliest, it is a later
  notice whose delay runs past it, which defeats it too (said so at review round 7) —; never received, it starts no
  delay — the readings differ whatever the
  acceleration's own notice gives (complied with there, the late-receipt reading is « not justified », the schedule
  ending at the acceleration). No text read decides whether a notice sent without a recorded receipt started a delay
  (Cass. 1re civ. 8 janv. 2020 held the resolutory clause regularly implemented where the court of appeal had found
  the notice's avis de réception signed and the borrower « […] a été régulièrement avisé de la déchéance du terme, par
  lettre recommandée avec demande d'avis de réception du 1er septembre 2016, qu'il s'est abstenu de réclamer aux
  services postaux […] » — the notice's avis de réception signed, the court of appeal unable to attribute the
  signature to the borrower with certainty, the acceleration's notification unclaimed, not a notice's delay; described
  in full at review rounds 7 and 8). Now (the conservative default, claims less, « à vérifier », OQ-106 widened, new founder question
  33): an acceleration whose own notice justifies it is undetermined while another live notice of the loan recorded
  with its document, stating a delay, has no recorded receipt (`rules.unreceived_notice`, the first sent named;
  `replay._Run._readings` before any reading: no probe replay, no money pending changes it), token
  `other_notice_no_receipt:<sent>`, the card « une autre mise en demeure de ce prêt, envoyée le […], n'a pas de date
  de réception enregistrée : reçue, son délai a pu courir encore à la date de la déchéance (choix par défaut, à
  vérifier : question ouverte OQ-106) ; enregistrez sa date de réception, la déchéance est alors relue » (review round
  7: for a notice sent after the acceleration, « […], après la déchéance, […] reçue, elle laisserait au débiteur un
  délai pour régulariser courant après la date de la déchéance, et celle-ci ne serait pas retenue […] »). The
  acceleration's own notice without a receipt stays `no_receipt`; a notice without a delay, the tape's or another
  loan's is never read. Figures (by hand): p3 19 628,93 € (blocked, the schedule ending at the acceleration: 19 560,47
  + #39's 68,46), p1 18 703,58 € (VIR-R pays #39: 19 560,47 − 856,89, no interest left). Golden
  `pack-other-notice-no-receipt`, `-no-receipt-complied`;
  `test_another_notice_without_a_recorded_receipt_leaves_the_acceleration_undetermined` (sent after the acceleration,
  a delay of 0, two named by the first sent; each, its receipt recorded, read as before),
  `test_another_notice_without_a_recorded_receipt_beside_a_regularised_acceleration` (on `db8e2b7`
  `acceleration_regularised`, 18 890,92 €), `test_a_notice_without_a_recorded_receipt_that_no_reading_reads_changes_nothing`,
  `test_the_notice_without_a_recorded_receipt_named_is_the_first_sent`.
- **new:nothing-due-notice-said-paid** (medium): `_probe` read a notice whose arrears at its receipt were nil as
  « paid » (the instalments falling due inside its delay taken off, nothing was left), so the card said « l'arriéré
  réclamé par la mise en demeure reçue le […] a été réglé au plus tard le […] » although nothing was paid — for another
  notice read since round 5 (the verifier's probe_zero: MED-0 received 2025-09-08, before #39 fell due), and for the
  acceleration's own notice since the build (probe_zero_own). A reading now finds `nothing_due` when no instalment was
  unpaid at the receipt by the schedule and the file's payments (`_Run._owed`: the arrears on the receipt day before
  that day's payments — the instalment due that day is the notice's, a payment that day comes after it —, read in the
  reading's own replay, `watch`); received before our servicing start, at our start in the opening (the instalments
  due after the receipt taken off, their interest both ways), and « paid » only when the opening shows some of its
  arrears unpaid then (else the seller's payments decide which reason: `unknown`). Every reading finding nothing due:
  not counted, the loan on its schedule — the default unchanged, it claims less than counting — and a note that says
  so, never « réglé »: `acceleration_nothing_due` (« selon le tableau d'amortissement et les paiements du dossier,
  aucune échéance n'était impayée à la réception, le […], de la mise en demeure sur laquelle elle repose ; le prêt
  continue selon son tableau. Choix par défaut, à vérifier (question ouverte OQ-106). »; received before our start,
  what the opening showed at it), `other_notice_nothing_due` (the round-5 lead, then « […] laissait jusqu'au […] pour
  régulariser, et selon le tableau d'amortissement et les paiements du dossier, aucune échéance n'était impayée à sa
  réception […] »). CA Douai 19 déc. 2024 held, for a consumer credit, « Il n'existait donc, en définitive, aucun
  incident de paiement à la date du 5 octobre 2020, de telle manière que, ainsi que la relevé de façon pertinente le
  premier juge, la société Diac n'était pas fondée à adresser une mise en demeure visant la déchéance du terme du
  contrat de crédit le 12 octobre 2020. » and the acceleration « n'est pas valable », the lender « […] néanmoins bien
  fondée à solliciter les échéances devenues exigibles impayées » — not counted, the loan on its schedule, as built;
  its date is the lender's account's, not the receipt, and it decides nothing of another notice: « à vérifier »
  (OQ-106 widened, new founder question 34). Readings finding « paid » in some and « nothing due » in others give
  different reasons: undetermined (brief B2). Figures (by hand): probe_zero and probe_zero_own 19 816,27 € (19 560,47
  + #39–#42 68,46 + 65,46 + 62,45 + 59,43 = 255,80), as on `db8e2b7`. Golden `pack-notice-nothing-due`,
  `pack-other-notice-nothing-due`, `pack-notice-before-start-nothing-due`;
  `test_a_notice_received_when_nothing_was_due_is_never_said_paid`,
  `test_what_was_due_at_the_receipt_is_read_before_that_day_s_payments` (the instalment due on the receipt day, a
  payment on it, a payment the day before), `test_readings_paid_in_one_and_nothing_due_in_another_are_undetermined`
  (on `db8e2b7` `acceleration_regularised`), `test_a_notice_received_before_our_start_is_read_at_our_start` (some
  arrears in the opening: « réglé »; only an instalment due after the receipt: nothing due; the opening's interest
  either's: undetermined), `test_a_notice_received_before_our_start_and_its_instalment_due_on_it`,
  `test_another_notice_received_before_our_start_when_nothing_was_due`,
  `test_a_payment_returned_inside_the_delay_never_paid_the_notice_s_arrears`; card.test.ts
  « never says « réglé » when no instalment was unpaid at a notice's receipt ».
- **new:surviving-mutants-r5-verifier** (low): each survivor killed by a test written for it, its output checked by
  hand: W08 (`notes = []` once counted) `test_a_counted_acceleration_says_the_moves_its_own_delay_read` (counted,
  `payment_moved` 2025-09-20); W09 (an earlier notice's extension not said) golden `pack-earlier-notice-extended`
  (MED-3's 33 days to Saturday 2025-10-18, extended to Monday 2025-10-20: `earlier_notice:2025-09-15:2025-10-20` and
  its `notice_delay_extended`; 19 628,93 €); W13 (a notice read beyond the budget spends its readings)
  `test_a_reading_beyond_the_budget_spends_none_of_it`; W14 (the other notices stop at the first undetermined one)
  `test_another_notice_complied_with_after_one_read_both_ways_is_read` (each `other_notice_regularised`, 18 890,92 €);
  W15 (the own last day taken nominal for the others' window) golden `pack-other-notice-ended-on-the-extended-day`
  (MED-0's 22/09 not past MED-1's 22/09 as extended: counted, 20 961,50 € — 5 % × 19 628,93 = 981,4465 → 981,45 €;
  19 560,47 × 7,2 % × 91 / 365 = 351,1238… → 351,12 €; under W15 19 816,27 €). W01 (the own notice among the others) is
  equivalent, as the verifier found: an acceleration whose cause is None has its notice's last day before its date and
  not after itself, and, received, the notice is never `unreceived_notice`'s.

### M3b-3 « schedules + professional loan » review round 7 (2026-12-21)

Six findings on `2deaa2c` (four medium — one new in round 6's wording, one new in round 6's `nothing_due` path, one in
`_owed`'s bound written at round 6, one in the fact form since the build — and two low), each reproduced by the
verifier's probes q1–q16 and checked against the code and the decision first (Cass. 1re civ. 8 janv. 2020, 18-23.252,
re-read in full on LibreJustice on 2026-12-21), fixed at the root, tests first: 18 golden cases fail on `2deaa2c`
(eleven of the twenty new, and the seven before-start cases whose readings now name nothing due), with four
`test_engine_readings` tests, a `test_card_wiring` test and four card.test.ts cases; the nine other new goldens pass
there by design (each kills a mutant; `pack-other-notice-no-receipt-sent-after` pins an engine that was right, its card
case failing there). Mutants re-planted on the final code (the golden set and seven pure test files, CI=true; the card's
against card.test.ts and `test_card_wiring`), 146, all killed: this round's 36 engine mutants (R7-01 to R7-32, R7-24b to
R7-24d, R7-25b — among them the verifier's X01, X03, X04, X10 and X12 at their new place, R7-19, R7-11, R7-20, R7-18,
R7-21), R7-24d and R7-25b only once `test_a_correction_lowering_the_booked_interest_below_nothing_shares_none` and
golden `pack-before-start-interest-corrected-down` were written for them (R7-24, planted on the interim code — a
correction booked after our start never the seller's — survived and led to `_booked`, then golden
`pack-before-start-interest-corrected-after-start`); the verifier's X02, X05–X09, X11, X13–X16, X16 only once golden
`pack-before-start-interest-booked-after-start` was written; 85 of the earlier rounds' (R6-*, R5-*, V*, R4-M*, Y05, Y07,
W02–W18), the eight whose line this round rewrote re-planted at their new place (R7-15, R7-26 to R7-32); and 14 card
mutants (CR7-01 to CR7-13, CX3). W01 stays equivalent (round 6). No legal question added; OQ-106's defaults unchanged.
Plan « As built, review round 7 ».

- **new:no-receipt-lead-false-for-notice-sent-after-acceleration** (medium): the card's
  `other_notice_no_receipt` sentence said « reçue, son délai a pu courir encore à la date de la déchéance » for a notice
  sent after the acceleration (the verifier's q1: sent 05/10/2025, DT-1 of 30/09/2025), which cannot be true — received
  on its sending day at the earliest, its delay never ran on 30/09. The engine was right (`running_notice` reads a
  notice received after the acceleration as a later notice whose delay runs past it, OQ-106's later-notice default),
  the words were not, nor the rationale in founder question 33, COMPLIANCE, this ADR's round-6 block and « Left open »
  and `rules.unreceived_notice` (each now names both cases). The card words it from the dates (`undeterminedText`, the
  acceleration's date passed): sent on or before it, as before; sent after it, « envoyée le 05/10/2025, après la
  déchéance, n'a pas de date de réception enregistrée : reçue, elle laisserait au débiteur un délai pour régulariser
  courant après la date de la déchéance, et celle-ci ne serait pas retenue (choix par défaut, à vérifier : question
  ouverte OQ-106) » — the later-notice default, as `later_notice` says it; without the acceleration's date, neither.
  Golden `pack-other-notice-no-receipt-sent-after` (19 628,93 €, the engine as on `2deaa2c`); card.test.ts « says what a
  notice without a recorded receipt sent after the acceleration does, from the dates » (sent the acceleration's day:
  the round-6 words; the day after: « après la déchéance »).
- **new:undetermined-nothing-due-reading-worded-paid-or-not** (medium, new in round 6): with one reading finding no
  instalment unpaid at the receipt, the card still said « selon la lecture, l'arriéré a été réglé ou non » — « réglé »
  for a reading where nothing was owed (q5: nothing due or paid; q16: nothing due or unpaid; q2, the before-start
  floor: nothing due at our start or paid, `unknown`). A reading now gives the set of outcomes it may have
  (`_Run._probe`: received before our start, the interest of the instalments due after the receipt and before our start
  may be any share of the contract interest the non-engine entries book by the day read — the opening, and a
  correction booked after our start, whose instalment the file does not say either (`_booked`; this round's mutant
  R7-24: golden `pack-before-start-interest-corrected-after-start`, undetermined, 19 700,38 €, and
  `pack-before-start-seller-interest-corrected-later`, a correction after the delay's end not read, regularised,
  19 936,27 €) —, up to theirs; every share at which the outcome changes is read, so a reading can give two or three
  outcomes; a delay ended before our start is `unknown`, any of the three) and `readings.combine`
  names a nothing-due reading with the others': `nothing_due:<receipt>:<day read>:<paid | unpaid | paid_or_unpaid>`
  (the day read our start when the receipt was before it and the delay ended after it), `before_servicing_start` when a
  reading itself is several. Every reading of a delay is now read (within its planned budget, so the nightly's bound is
  unchanged), not stopped at the second outcome: the third may name one more. The card: « selon la lecture, aucune
  échéance n'était impayée à la réception de la mise en demeure, le 15/09/2025, ou l'arriéré a été réglé dans son délai
  […] » (received before our start: « aucune échéance échue au plus tard à la réception […], le 08/08/2025, n'était
  impayée à la reprise, le 20/08/2025, ou […] »; another notice's: « à sa réception […] l'arriéré qu'elle réclamait
  […] dans ce délai »), « questions ouvertes OQ-106, OQ-108 ». The seven before-start goldens whose delay ended before
  our start now name nothing due too (`…:paid_or_unpaid`: the seller's payments decide each outcome). Figures
  unchanged (by hand): q5 18 703,58 € (VIR-R pays #39: 19 560,47 − 856,89), q16 19 628,93 €, q2 19 628,93 €
  (20 414,37 − 853,90 + #39's 68,46). Golden `pack-pending-before-receipt-or-paid`, `-or-unpaid`,
  `pack-pending-booked-before-receipt-valued-in-delay` (three readings, three outcomes),
  `pack-before-start-interest-either-paid`, `-partly-paid` (a 30,00 € payment: #38's share between 41,45 and 71,44 €
  gives « paid »); `test_the_readings_name_a_reading_that_finds_nothing_due`; card.test.ts « names « aucune échéance
  impayée à la réception » as a reading of its own ».
- **new:before-start-opening-capital-paid-read-as-nothing-due** (medium): `_owed`'s upper bound (and `_probe`'s
  `left`) took the capital of every instalment due between the receipt and our start off the arrears, even when the
  opening showed that capital paid, so the interest left in the opening went negative: q6 (received 08/08/2025 before
  #38, the opening 19 560,47 — #38's capital paid — and 71,45 € of interest, no payment) read « nothing due » in
  every reading, not counted with « aucune échéance […] n'était impayée à la reprise » (19 887,72 €), although the
  71,45 € may be #37's (due 10/07), unpaid on the last day. The capital taken off is now at most the capital the day
  read shows unpaid (`_owed`, at the receipt or our start and at the delay's end; the instalments' capital cannot be
  unpaid beyond it): q6 reads nothing due (#38's interest) or unpaid (older): undetermined, 19 700,38 € (19 560,47 +
  71,45 + #39's 68,46, the schedule ending at the acceleration not counted); with 100,00 € of interest, at least 28,55 €
  of it is older and unpaid on the last day in every reading: counted, 21 066,50 € (indemnity 5 % × 19 728,93 =
  986,4465 → 986,45; late interest 19 560,47 × 7,2 % × 91 / 365 = 351,1238… → 351,12; 19 560,47 + 100,00 + 68,46 +
  351,12 + 986,45), where `2deaa2c` said nothing was due (19 916,27 €); another notice read for the acceleration the
  same way (19 700,38 €, `other_notice_nothing_due` on `2deaa2c`). No existing golden changed. Golden
  `pack-before-start-interest-capital-paid`, `pack-before-start-older-interest-capital-paid`,
  `pack-other-notice-before-start-interest-capital-paid`.
- **new:acceleration-effect-text-ignores-other-notices** (medium, since the build): the fact form said « Le capital
  restant devient exigible au 30/09/2025 si le délai de la mise en demeure choisie a expiré avant cette date sans que
  l'arriéré soit réglé ; sinon la déchéance n'est pas comptée » from the chosen notice alone, so with the notices of
  `pack-other-notice-no-receipt` (MED-1's delay over on 19/09 with #39 unpaid, MED-2 without a receipt) it said the
  acceleration counts while the engine leaves it undetermined — and the same for another notice whose delay runs on
  the date or that was complied with, or nothing due at the receipt. It now states a necessary condition only: « Le
  capital restant ne devient exigible au 30/09/2025 que si une échéance était impayée à la réception de la mise en
  demeure choisie et que son délai a expiré avant cette date sans que l'arriéré soit réglé ; le calcul lit aussi les
  autres mises en demeure du prêt et les paiements du dossier, et dit si la déchéance est comptée, non comptée ou
  indéterminée. » (the form knows neither the notices' loans nor the payments; reading them there would be a second
  engine). card.test.ts « states a loan notice's and acceleration's effect » (MED-1 and MED-2); the E2E
  `file-calculation-loan.spec.ts` and its two screenshots (`m3-loan-file-facts`, desktop and mobile).
- **new:cass-2020-described-without-signed-notice-receipt** (low): `rules.unreceived_notice`, golden
  `pack-other-notice-no-receipt`'s header, plan §10 question 33 and this ADR's round-6 line described Cass. 1re civ. 8
  janv. 2020 (18-23.252) as resting on the unclaimed acceleration letter alone; the court relied on two findings:
  « […] l'arrêt relève, d'abord, que l'emprunteur était le destinataire de la mise en demeure adressée par lettre
  recommandée du 9 septembre 2015, dont l'avis de réception a été signé ; qu'il constate, ensuite, que l'emprunteur a
  été régulièrement avisé de la déchéance du terme, par lettre recommandée avec demande d'avis de réception du 1er
  septembre 2016, qu'il s'est abstenu de réclamer aux services postaux ; que la cour d'appel n'a pu qu'en déduire que
  la clause résolutoire avait été régulièrement mise en oeuvre […] ». Each now says both (the notice's avis de
  réception signed, the acceleration's notification unclaimed; never « the notice received », which the decision does
  not state: review round 8); COMPLIANCE OQ-106 quotes the first finding too.
- **new:surviving-mutants-r6-verifier** (low): each survivor killed by a golden built from the verifier's probe, its
  figures checked by hand, then re-planted on the final code (where this round rewrote its line, at its new place):
  X01 (the instalment due on the receipt day taken off) `pack-before-start-receipt-on-due-date` (regularised, 19 816,27
  €); X03 (the seller's cap dropped) `pack-before-start-seller-interest-cap` (50,00 € of capital older than the receipt
  unpaid at our start: regularised, 19 816,27 €; without the cap, 145,88 € of interest taken off reads nothing due);
  X04 and X12 (the interest posted on the receipt day taken off; the arrears read before that day's schedule)
  `pack-interest-only-instalment-on-receipt` (an imported interest-only instalment due on the receipt day, paid in the
  delay: regularised, 1 005,25 €); X06 (the unreceived notice named by id) `pack-two-unreceived-notices-first-sent`
  (`other_notice_no_receipt:2025-09-12`); X07 (the own last day read as deciding) and X15 (no unreceived check with
  money pending) `pack-other-notice-no-receipt-pending-in-delay`, `-pending-after-delay` (undetermined, the money's
  note the file's, 19 628,93 €; X15 counted 20 961,50 €); X10 (an instalment due on our start in the seller's share)
  `pack-start-on-due-date-older-interest` (regularised, 18 890,92 €). X16 (« nothing due » read before « unpaid »),
  equivalent on `2deaa2c` as the verifier found, is not on this round's code — a correction booked after our start can
  leave more at the delay's end than the receipt found —: golden `pack-before-start-interest-booked-after-start`
  (30,00 € booked on 2025-08-21: undetermined, 19 658,93 €).

### M3b-3 « schedules + professional loan » review round 8 (2026-12-21, finished 2026-12-27)

Three findings on `03cf332` (one medium, two low), each reproduced by the verifier's probes (P1, P1b, P1c, z05, z09,
z13) and checked against the code and the texts first (C. civ. 1342-10, 1343-1 and 1347, Cass. 1re civ. 17 mars 1993,
89-10.076, CA Pau 19 mai 2022, 20/01613, and Cass. 1re civ. 8 janv. 2020, 18-23.252, read in full on LibreJustice on
2026-12-27), all fixed at the root, one legal question left to counsel with its conservative default (OQ-108, founder
question 35, « Left open »); tests first: on `03cf332` seven of the eleven new golden cases, fourteen cases of the new
`test_engine_readings` tests, two `test_card_wiring` tests and a card.test.ts case fail (the four other goldens pass
there by design: two kill a mutant, two pin money dated before our start). Mutants re-planted on the final code (the
golden set and seven pure test files, CI=true; the card's against card.test.ts and `test_card_wiring`), 194, all killed:
this round's 28 engine mutants (R8-01 to R8-15 and R8-19 to R8-33), R8-08, R8-15 and R8-22 only once a test was written
for each; the 26 earlier ones whose line this round rewrote, re-planted at their new place as fifteen (R8-40 to R8-56),
Z15 and two card ones (CR8-5, CR8-6); the verifier's Z03–Z05, Z07, Z08, Z10, Z13–Z17; 116 more of the earlier rounds'
(R7-*, X*, R6-*, R5-*, V*, R4-M*, Y05, Y07, W02–W18); and 22 more card mutants (CR8-1 to CR8-4, CZ1, CZ3–CZ7, CR7-*,
CX3). Equivalent: R8-04 (at a receipt on our start, money dated before it never paid more interest than the opening
shows), R8-30 (it only spends a replay more), W01 (round 6). Plan « As built, review round 8 ».

- **new:after-instalments-interest-taken-off-beyond-interest-unpaid** (medium): `_owed` took the interest of the
  instalments due inside the delay off the arrears even when a payment had paid it, so the card said « réglé » of
  arrears the pack's own allocation leaves unpaid (the verifier's P1: #39's 68,46 + 856,89 = 925,35 claimed, #40's 65,46
  + 859,89 due inside the delay, 940,81 € paid on 14/10: booked on both interests, 133,92, then 806,89 of capital, #39's
  is 50,00 € short; « Calcul à jour », 18 875,46 €). That netting is the imputation on the oldest instalment first (C.
  civ. 1342-10 al. 2 « […] A égalité d'intérêt, l'imputation se fait sur la plus ancienne […] »: 940,81 pays #39 whole),
  the pack's booking the imputation on the interest first (C. civ. 1343-1 « Le paiement partiel s'impute d'abord sur les
  intérêts. »); no text read says which decides whether a notice was left without effect: Cass. 1re civ. 17 mars 1993
  dates a consumer loan's first unregularised incident at « […] la plus ancienne mensualité demeurant impayée compte
  tenu de la règle d'imputation des paiements énoncée par l'article 1256 du Code civil […] » (1342-10's predecessor), CA
  Pau 19 mai 2022 notes that a borrower's payments made between two notices « […] ont été affectés aux échéances
  impayées les plus anciennes, conformément aux règles d'imputation légale des paiements […] »; neither decides a
  payment inside a notice's delay. The first alone claims less but states « réglé »; the second alone counts the
  acceleration (19 953,91 € on P1) even when the debtor paid the very sum the notice claimed (925,35 € on 14/10: 65,46 €
  of #39's capital short) — it claims more. So the finding's second option: each reading is read by both imputations
  (brief B2; `replay._still`, on the balances of the replay it already makes: no more probe), counted only when unpaid
  by both, « réglé » or « nothing due » only when both say so, else undetermined with the token `imputation:<last day>`,
  the card « paiements et crédits jusqu'au 16/10/2025 imputés d'abord sur les intérêts de toutes les échéances échues,
  ou d'abord sur les échéances les plus anciennes », « à trancher » (OQ-108). P1: 18 753,58 €, nothing counted; from
  925,35 to 990,80 € undetermined, 925,34 counted, 990,81 regularised. Money dated before our start, booked at it
  (founder question 10), pays at its own date (brief B2): what it paid of an interest due after its date paid the
  notice's capital (`_probe`), so the round-4 cases keep their outcome. An oracle simulating both imputations instalment
  by instalment is a property test, and a scratch one over every possible seller's share agreed on the outcome of 40 000
  random small files (in two of them, two payments dated before our start on either side of a due date, the token goes
  unnamed beside `before_servicing_start`). Golden `pack-later-instalment-interest-paid`,
  `pack-payment-on-start-day-pays-its-instalment`, `pack-before-start-older-capital-short-interest-paid`,
  `pack-before-start-early-payment-*` (three);
  `test_a_payment_after_a_later_instalment_fell_due_is_read_by_both_imputations`,
  `test_money_dated_before_our_start_pays_at_its_own_date`,
  `test_an_acceleration_is_decided_only_when_both_imputations_agree`; card.test.ts « names the imputation read both ways
  ». No existing golden changed.
- **new:cass-2020-notice-received-gloss** (low): `rules.unreceived_notice`, golden `pack-other-notice-no-receipt`'s
  header and this ADR's round-6 and round-7 lines glossed Cass. 1re civ. 8 janv. 2020 (18-23.252) as « the notice
  received ». The Cour states only « […] que l'emprunteur était le destinataire de la mise en demeure […] dont l'avis de
  réception a été signé […] »; the court of appeal, in its reasons quoted in the moyen annexé, had found « […] trop de
  discordances entre la première et les secondes pour qu'il puisse être considéré avec certitude que la signature
  figurant sur l'avis de réception litigieux soit bien celle de M. S..., destinataire de la lettre […] ». Each now says
  so; COMPLIANCE OQ-106 and founder question 33 too.
- **new:surviving-mutants-r7-verifier** (low): Z05 golden `pack-before-start-receipt-on-due-day-interest` (regularised,
  19 816,27 €; 19 628,93 € under it), Z13 and Z14 `pack-before-start-delay-ends-on-our-start` (undetermined,
  `…,nothing_due:2025-08-05:2025-08-20:paid`, 19 628,93 €). Z09 (the interest's floor at nothing): the floor it dropped
  hid a credit — a correction or an opening booking the contract interest below what was paid — from every reading (the
  verifier: 31,54 € against 26,89 € of capital short, counted, 19 971,67 €). Kept on the interest, as the pack books it,
  or paying the oldest instalment: no text read says which (C. civ. 1347 al. 2: compensation « […] s'opère, sous réserve
  d'être invoquée […] »), so the credit is read by both imputations too: undetermined, 18 698,93 €. Golden
  `pack-interest-credit-read-both-ways`, `-absorbed-later` (18 769,04 €), `-at-receipt` (18 628,93 €);
  `test_a_credit_on_the_contract_interest_is_read_by_both_imputations`,
  `test_an_opening_credit_at_a_receipt_before_our_start_is_read_by_both_imputations`. Z02, Z11, Z18 and CZ2 are
  equivalent, as the verifier found.

### M3b-3 « schedules + professional loan » review round 9 (2026-12-27)

Four findings on `d51f10e` (two medium, two low), each reproduced with the verifier's probes and checked against the
code and the texts first (C. civ. 1342-10 and 1343-1 in their version from 2016-10-01, CA Papeete, ch. commerciale, 9
juill. 2026, 25/00024, read in full on LibreJustice on 2026-12-27), all fixed at the root, the legal questions left to
counsel with their conservative default (OQ-21, OQ-108, founder questions 35 and 36, « Left open »); tests first: on
`d51f10e` the six new golden cases, 21 of the 31 new `test_engine_readings` tests and a card.test.ts case fail (the ten
others pin what held already). The two imputations of a notice's delay are now read by one object, `replay._Arrears`,
which replaces `_owed`, `_still` and `arrears_parts`.
245 mutants re-planted on the final code, all killed: this round's 105 engine and 8 card mutants, the round-8
verifier's seven whose line is still there (Q01, Q04 to Q07, Q17, Q18), 105 engine and 20 card mutants of the earlier
rounds; R9-35, R9-4A, R9-4D, R9-83 and R9-8H only once a test was written or corrected for each; R9-72, W01 and Z18
equivalent. A scratch oracle, debt by debt and for every share of the seller's interest, gives the engine's outcomes on
1 500 random files, and on 4 000 half of whose payments came back. Plan « As built, review round 9 ».

- **new:oldest-first-reading-ignores-legal-and-other-interest-booked** (medium): both imputations read only the contract
  interest and the capital the pack had booked, so what a payment in the delay paid of another sum first — the legal
  interest run since the receipt (C. civ. 1231-6), the seller's late interest or indemnity in our opening — was unpaid
  capital even on the notice's instalments first: a debtor who paid the very 925,35 € claimed on 2025-10-08 was counted
  accelerated for 0,39 € of legal interest (19 707,90 €) or 30,00 € of the seller's late interest (20 001,36 €). On the
  notice's instalments first, every payment on the loan now pays them, whatever the pack books it on, as far as they
  were due and unpaid when it was booked (never an instalment not yet due, nor what a payment returned since had paid; a
  netting only what it was set against): undetermined, `imputation:2025-10-16`, 18 769,43 and 18 799,04 €. As the pack
  books them, a payment returned since never paid: what the ledger still shows paid pays the oldest instalments. The
  same root in the same function, fixed with it: money dated before our start was read at its own date as paying the
  capital before those sums (now the pack's order, `_at_own_date`), and each payment at the first one's date (now each
  its own); and the interest échu the seller declares in the opening (EU 3.10, `accrued_interest`, the only interest a
  real tape opens) was in no reading, so a notice received with it unpaid « found nothing due » (19 887,72 €): read both
  ways, an instalment's or none's (19 700,38 €, undetermined). Golden `pack-legal-interest-paid-first-in-delay`,
  `pack-seller-late-interest-paid-first-in-delay`, `pack-seller-accrued-interest-at-receipt`;
  `test_money_the_pack_books_on_another_sum_first_is_read_by_both_imputations`,
  `test_the_legal_interest_since_the_receipt_is_read_by_both_imputations`,
  `test_a_payment_returned_leaves_the_money_after_it_to_the_notice`,
  `test_early_money_pays_the_seller_s_late_interest_at_its_own_date`,
  `test_the_interest_the_seller_declares_is_never_read_as_nothing_due`. One existing expectation changed: two payments
  dated before our start on either side of #38's due date now name the imputation beside `before_servicing_start`.
- **new:several-loans-imputation-read-one-way** (medium): in a file of two loans, each with a notice, a payment naming
  neither was read on the loan the pack pays first (the one issued first): 505,00 €, the very sum the second loan's
  notice claimed, left both counted (21 493,14 €), and 925,35 € said the first « réglé » and counted the second (19
  773,30 €). C. civ. 1342-10 gives such a payment, among the due debts, to « […] les dettes que le débiteur avait le
  plus d'intérêt d'acquitter […] », which the file does not say (OQ-21). No text read says which loan that is; the court
  of appeal of Papeete, on article 1256 of the Polynesian civil code, held of one professional loan that the instalments
  a notice claimed were the debt the debtor « […] avait le plus d'intérêt à acquitter entre celles qui sont pareillement
  échues […] », « […] et non les mensualités les plus anciennes […] », and the acceleration not incurred — with a notice
  on each loan, that names neither. Each reading is now made twice in such a file (`_Run._debt_orders`, `engine/debts.py`
  since review round 10): the payments naming no debt on this loan first, then on the other debts due first
  (~~any other order lies between~~: review round 10); where the two differ, undetermined,
  `several_debts_imputation:<last day>` (21 430,92 and 19 711,08 €). Both within the nine replays an acceleration may
  spend: past them, `readings_beyond_budget`. A payment the debtor designated, or a file of one debt, is read once. The
  amounts booked stay the pack's. Golden `pack-two-loans-undesignated-payment`, `-one-short`;
  `test_a_payment_naming_no_loan_is_read_on_each_loan_first`, `test_a_debt_not_yet_due_is_never_paid_first`,
  `test_an_acceleration_is_decided_only_when_every_order_of_the_debts_agrees` (against every designation of up to two
  payments). Thirteen `pack-two-loans-*` golden cases of the earlier rounds paid without naming a loan: each payment now
  names it, their expected figures unchanged, so each still tests what it was written for.
- **new:early-money-before-receipt-on-our-start-said-paid** (low): a payment dated before a notice's receipt but booked
  at our start (founder question 10) was read, as the pack books it, as paid after a receipt on our start or before it:
  « réglé au plus tard le […] » though nothing was unpaid when the notice was received. It is now taken off what the
  receipt found (`_pack_found`): `acceleration_nothing_due`, the same amounts (18 890,92 €) — of a payment dated on its
  own day, never the ledger's: corrected at review round 10. The note of a receipt
  before our start says « la reprise du dossier et ses paiements antérieurs à la réception ». Golden
  `pack-notice-on-start-paid-before`; `test_money_dated_before_the_receipt_and_booked_at_our_start_had_paid_before_it`.
- **new:surviving-mutants-r8-verifier** (low): each is killed by a case checked by hand, but Q02: Q01
  `test_a_correction_after_early_money_stays_the_notice_s`; Q04
  `test_a_payment_returned_leaves_the_money_after_it_to_the_notice`; Q05
  `test_early_money_pays_the_seller_s_late_interest_at_its_own_date`; Q06 golden
  `pack-before-start-early-payment-instalment-due-on-start`; Q07
  `test_an_instalment_due_on_our_start_is_not_the_opening_s_interest`; Q18
  `test_early_money_dated_by_the_receipt_is_read_at_its_own_date_too`; Q17
  `test_the_imputation_is_named_when_the_seller_s_payments_decide_too`. The cap Q02 dropped never bound: the line is
  gone (`_at_own_date`).
- **What decides, found while killing Q17** (low, two causes, the same words left out of the card): the readings stopped
  at the first the seller's undated payments decide, leaving out what a later one turns on — every planned reading is
  made now (`test_what_decides_is_named_by_every_reading_of_a_delay_before_our_start`; round 8's R8-30 went with that
  stop); and two imputations, or two orders of the debts, were compared by the outcomes each may give, not by the shares
  of the seller's interest that give them — compared for every share now (`replay.Steps`;
  `test_the_imputation_is_named_when_it_decides_for_some_share_of_the_interest`,
  `test_the_debt_paid_first_is_named_when_it_decides_for_some_share_of_the_interest`). No amount changes: the
  acceleration was « indéterminée » already.
- **Three E2E races**, all older than this slice, red under load and fixed in the tests (no check weakened): the specs
  read a page before the worker's next step — a payment before its match, its file before its allocation, a debit before
  its review is marked —, and none of these pages reloads itself then. `payments-debits.spec.ts` and
  `file-calculation.spec.ts` (the lines of the M3b-1 follow-up branch) now wait for the payment's status first;
  `funds-own-credits.spec.ts` reloads until the review shows.

### M3b-3 « schedules + professional loan » review round 10 (2026-12-27)

Four findings on `216aa1f` (three medium, one low), each reproduced with the verifier's probes and checked against the
code and the texts first (C. civ. 1342-10 and 1343-1 in their version from 2016-10-01, read again on LibreJustice on
2026-12-27), all fixed at the root; no legal question added, OQ-21 and OQ-108 (founder questions 16, 35, 36) keep their
conservative default (« Left open »); tests first: on
`216aa1f`, nineteen cases of `test_engine_debts.py`, thirty-seven of `test_notice_payment_dates.py` (its facts given the
two date helpers, which its engine never calls), the four golden cases in the loader's shape and two card tests fail;
the others pin what held already.
318 mutants re-planted on the final code, all killed: the verifier's nine, 97 of this round's engine and 4 of its card,
182 and 26 of the earlier rounds' whose line is still there; about thirty of this round's only once a test was written
for them. Six change nothing: A67 (an acceleration that posts an indemnity is never dated before our start), B13 (a file
blocked by its facts is never read), R9-4D (a reading books the payments made before our start in the order of their own
dates since this round), and R9-72, W01 and Z18 as at round 9.
Plan « As built, review round 10 ».

- **new:early-money-before-receipt-on-our-start-said-paid** (medium; round 9's fix held in the tests only): the ledger
  dates the allocation of a payment booked before our servicing start on that start (`engine_db.allocation_day`), its
  booking and value dates beside it, while the golden cases and unit tests dated it on its own. So with a notice
  received on our start, 2025-08-20, #38's 853,90 € paid on 2025-08-18 were read as paid after the receipt: « réglé »
  where nothing was unpaid when it was received. A notice's receipt and delay now read each payment at the earlier of its
  own dates when the ledger's day is our start (`CashEvent.made_on`, `_Run._own_date`), whatever the reading; the
  calculation books it on our start as before (founder question 10): no amount changes. The golden harness dates a
  payment booked before our start as the loader does, and `test_engine_readings` runs every file in the loader's shape
  (`tests/loader_dates.py`): on `216aa1f`, nine golden cases (this round's four among them) and
  twenty-four of its cases fail so. Proved through the
  database (`test_a_payment_booked_before_our_start_is_read_at_its_own_date_once_allocated`) and by a property: the
  ledger's date or its own, the same file (`test_notice_payment_dates.py`).
- **new:pre-start-payment-in-a-delay-ended-before-our-start-read-at-our-start** (medium): the same cause, on a delay
  ended before our start. Received 2025-08-11 with 5 days (last day 2025-08-18), #38's 853,90 € paid on 2025-08-13: read
  at its bank date while it waited (undetermined, 20 482,83 €), at our start once allocated — after the delay —, so the
  acceleration counted, 981,45 € of indemnity, 21 038,67 €. Now undetermined either way,
  `before_servicing_start:2025-08-18,nothing_due:2025-08-11:2025-08-11:paid_or_unpaid`, 19 628,93 €; paid on
  2025-08-19, it counts. The money there on a day is read once (`readings.in_time`): a payment the bank took back in part
  after it stands whole, and what is left of it allocated again is the same money. Golden
  `pack-delay-before-start-paid-in-it`. Found beside it, the same root — a payment's own dates —: its two dates on either
  side of the **receipt** were read both ways while it waited, by the earlier alone once allocated, and « nothing due »
  stated of a payment booked after the receipt (18 703,58 €, not counted): read both ways now
  (`payment_date:<booking>:<value>`, `readings.uncertain`; golden `pack-payment-dates-around-the-receipt`,
  undetermined) — around an instalment's due day too since review round 11.
  And a payment made before our start was read as paying what another loan of the file owed at our start, its instalment
  or its acceleration of after that payment included: what fell due since is a debt of its own now (`debts.since`),
  which the payment may pay after the notice's loan or before it.
- **new:third-debt-order-never-read** (medium): round 9 read a payment naming none on this loan first, then on all the
  other due debts, and said any other order lies between. Not when a later payment names one of those debts: what it finds
  left of it goes elsewhere. With three loans, 505,00 € naming none then 925,35 € naming PRO-2023-8, the engine counted
  the acceleration (21 518,82 €) though nothing was unpaid at the receipt if the first paid PRO-2023-8; both in the
  delay, it said « réglé » (20 213,58 €) though 505,00 € were short if the first paid PRO-2023-8 and not the loan the
  second names. Both undetermined now, 20 213,58 € (OQ-21, founder question 36). `engine/debts.py` listed the orders at
  the ends (the divisions, since review round 11): the loan first and last, and, only where a later payment names other debts, each of them in turn first (right
  after the loan, and before it for a payment made before the notice's last instalment fell due) or last (when it names
  the loan with them); a debt named before it was due; a payment the bank took back, on the loan first and last whichever
  way the others go. An order is read only where the first one leaves a payment short of the debts it could pay — a file
  of one debt, or whose payments pay all they may, makes the replays it made —, within the nine replays an acceleration
  may spend (past them: `readings_beyond_budget`). ~~Checked against every order of every payment: a property and 25,000
  random files of two to four debts, no decision differs.~~ That oracle read the debts one after the other, and a payment
  the bank took back on the loan first or last alone, as the engine did: neither a payment shared among equal debts nor
  such a payment on another debt in turn was tried, and both decide (corrected at review round 11, below). What the card
  names may be less than what every division would give: between two that both leave the notice undetermined, one in the
  middle may also turn on the imputation (`imputation:<last day>`), which is not named; when a payment came inside the
  delay, the arrears are said « réglé ou non », never « n'a pas été réglé » alone. The card: « paiements jusqu'au 23/09/2025, ou leur reste, sans indication de la dette payée,
  imputés d'abord sur ce prêt, ou d'abord sur les autres créances du dossier, dans un ordre ou un autre » (since review
  round 11: « […] sans indication de la dette payée ou de sa part […] ou partagés entre ces dettes »). Golden
  `pack-three-loans-unnamed-payment-then-named`, `-in-delay`; `test_engine_debts.py`.
- **new:surviving-mutants-r9-verifier** (low): each of the nine is killed by a case checked by hand, in
  `test_engine_readings.py` but where said: V01 (the seller's share past what may be a later instalment's)
  `test_the_seller_s_share_never_exceeds_the_interest_that_may_be_a_later_one_s`; V03 and V04 (early money returned after
  the receipt never read at it, by each imputation) `test_a_notice_received_on_our_start_finds_what_was_paid_before_it`
  (`test_notice_payment_dates.py`); V08 (the legal interest before the instalments')
  `test_early_money_pays_the_instalments_interest_before_the_legal_interest`; V12 (the first other debt alone before the
  loan) `test_one_payment_is_read_on_the_loan_first_then_last` (`test_engine_debts.py`); V15 (declared interest corrected
  later) `test_declared_interest_corrected_after_the_delay_changes_nothing_of_it`; V16 (declared interest never a later
  instalment's) `test_the_declared_interest_may_be_a_later_instalment_s_too`; V21 (the interest due since not capped by
  the share read) `test_early_money_paid_the_interest_owed_that_day_whosesoever_the_opening_s_is`; V22 (the file's policy
  ignored) `test_early_money_pays_in_the_rank_the_file_s_policy_gives`. The verifier claimed no defect of V06, V07, V18
  and V19.

### M3b-3 « schedules + professional loan » review round 11 (2026-12-28)

Five findings on `a7d9588` (four medium, one of them left from round 10 and one a regression of it; one low), each
reproduced with a probe and checked against the code and the texts first (C. civ. 1342-10, in force since 2016-10-01, read
on LibreJustice as of 2025-09-15: « […] A égalité d'intérêt, l'imputation se fait sur la plus ancienne ; toutes choses
égales, elle se fait proportionnellement. »; 1343-1; 1231-6). All fixed, no legal question added: which debt a payment
naming none pays stays with counsel (OQ-21, OQ-108, founder question 36), undetermined where it decides. Tests first; on
`a7d9588`, 33 cases of `test_engine_debts.py` and `test_notice_payment_dates.py`, the three golden cases and three of
`card.test.ts` say another outcome (39 more call functions it does not have). Mutants: 170 planted in the final
code, ~~168 killed, two equivalent~~ 167 killed, one equivalent, two alive that change an output (the round's last
verifier; killed at review round 12). Plan « As built, review round 11 ».

- **new:third-debt-order-never-read** (medium, left from round 10) and
  **new:pro-rata-order-between-the-ends-said-paid** (medium, a regression) — round 10 read a payment naming no debt, or
  what it leaves of the one it names, on the other debts one after the other. The law shares it between debts equal in
  everything, and the claim that any other order « lies between the ends » was false: with a later payment naming one of
  them, a shared payment may leave less on the loan than either end. Example 2's loan and two others of 1 000,00 €, a
  payment of 505,00 € naming none, two of 252,50 € each naming example 2's and one of the others, one of 672,85 € naming
  example 2's (corrected at review round 12): `a7d9588` said « réglé » (19 961,08 €), though shared between the two
  others the first one left the arrears unpaid. `engine/debts.py` is rewritten: a payment is divided among the debts it may pay in
  every way, one after the other or shared — those it names, then the others due, then those due later —, and
  `Debts.ends` gives the divisions to replay: those that leave the loan the most and the least on each payment, given what
  the next ones may still pay, each itself lawful. Checked to the cent against every division of small model files, the
  debts falling due and the payments taken back between them (`test_the_ends_say_as_every_division_to_the_cent`; 620,000
  files beyond the tests, none said otherwise — but none of them held a claimed interest ranking after an older sum,
  where they did not: review round 12), and on whole files against random divisions, dates and returns
  (`test_what_is_decided_is_decided_on_every_date_and_in_every_division`; 14,000 files beyond the tests, none decided
  against a division). Golden `pack-three-loans-unnamed-payment-shared` (undetermined, 19 961,08 €).
- **new:returned-payment-on-another-debt-in-turn-never-read** (medium) — a payment the bank took back was read on the loan
  first and last only, never on each other debt in turn; yet where it had been decides what the next payment found. The
  claim that « no decision differs » over 25,000 files rested on an oracle with the same gap: both claims are corrected in
  the rounds 9 and 10 above. `a7d9588` counted 22 022,59 €, 960,43 € of indemnity in it; had the returned payment been on
  the loan the next one names, nothing was due (20 718,58 €). It is now divided like a payment that stayed, and
  the least and the most of it on the loan is read with the least and with the most of the others; past the nine replays,
  `readings_beyond_budget`. Golden `pack-three-loans-unnamed-payment-returned` (undetermined, 20 718,58 €).
- **new:bank-dates-around-an-instalment-due-day-read-at-the-earlier-once-allocated** (medium) — an allocated payment's two
  bank dates were both read only around the notice's receipt or the delay's last day, not around an instalment's due day:
  #39 of 925,35 €, due 2025-09-10, paid by a transfer booked that day and valued the day before (or the reverse) was
  counted unpaid, 20 961,50 € with 981,45 € of indemnity, where the same money still pending was undetermined, and booked
  and valued on 2025-09-10 left nothing due. A payment whose two dates both came by the last day is now read at the later
  too when something falls between them that may change what it paid — an instalment, another debt's day, a payment the
  bank took back, a credit, money that may pay other debts (`replay._Run._apart`), each such payment on its own; a day of
  the interest that runs (the legal interest since the notice, C. civ. 1231-6, where the contract has no late rate) for all
  the others together (« may change » was asked of the pack's imputation alone: of both since review round 12). Past the nine
  replays, for a file of one debt, the payments that pay the notice's instalments the
  more the later they came, and those that pay them the less, are read together: every other reading is between the two;
  beyond, `readings_beyond_budget`. The card names both dates (« ses deux dates bancaires »). Against every date of every
  payment: `test_an_outcome_stated_is_every_date_s`, and 30,000 random files, none decided against a date. Golden
  `pack-payment-dates-around-due-date` (undetermined, 19 628,93 €).
- **new:surviving-mutants-r10-verifier** (low) — O03 to O06, O09, O13 to O15 and O27 lived in the orders of round 10, now
  gone; their like in the new `engine/debts.py` are planted and killed. O10 (what decides, named out of the order of the
  dates), O32 and O33 (a payment taken back or moved, named by the later of its two dates), O21 and O22 (the golden harness
  dating a payment around our start) change an output: tests written, each killed. O24's condition was always true: removed.
  O12 and O20 change no output.
- **What stays undetermined for want of replays.** In a file of one debt, five or more payments dated twice around due
  days in one delay, or four with a day of legal interest running, may be `readings_beyond_budget` where every
  reading would agree; in a file of several debts, three are enough, and two in about one file of nine (22 of 200
  sampled; corrected at review round 12: this said four). Two loans and three payments of 100,00 € booked on 2025-09-10,
  valued the day before and naming none: `readings_beyond_budget:15` and 20 336,43 €, where the same payments of one date
  give 21 819,53 €. So may a file of several loans whose payments name none of them, when the bank took one back after
  the next had come: with two loans and three payments, five to fourteen replays, and more with more payments. The
  acceleration is then not counted (claims less, « à vérifier »).

### M3b-3 « schedules + professional loan » review round 12 (2026-12-28)

Two lines of review joined: round 11 (`b753c14`) and the readings shared with the consumer packs (`f62b6ec`, three rounds
on `a7d9588`). Fourteen findings left open by their last verifiers (eight medium, six low): two on what a division or a
date may change (`engine/debts.py`, `replay._Run._apart`), the others on how much of a payment was on the file. Each was
reproduced and checked against the code first; all fixed, no legal question added. Tests first. Plan « As built, review
round 12 ».

**The decision.** Each kind of history a payment may have — allocated in steps, taken back (« désimputé »), returned in
part, refunded, moved to another file and back, still waiting — had a reading of its own (`Uncertain.variants`, by kind),
crossed with the others'; each round found a rarer history no kind read. They are replaced by one rule, whatever the
allocations:

- **One payment is one input, known between two ends on each day read** (`readings._Money`: the notice's receipt, the
  delay's last day, or our start where that is read). At the least, what the file held of it that day by its live
  allocations, on its later lawful date; a bank return dated after the day is no return yet, and the same money allocated
  again is one. At the most, what the file may have held: no more than the bank had left of it that day (its returns and our
  refunds day by day: `CashEvent.left`, `PendingMoney.left`), nor than what the file held at once, what was taken back
  from it since and what waits, together; from its earlier lawful date (money waiting, also on the day the ledger would
  date it: `not_before`). A payment whose ends are the same is no input: files without a payment taken back, moved,
  returned or waiting read as on `b753c14`.
- **Two readings, not a product:** every payment at its most, then every one at its least, each through round 11's
  divisions, bank dates and imputations. An outcome is stated only when all give it.
- **Why two ends are enough** (`engine/readings.py`, its docstring): more money there, or the same earlier, never leaves
  more of the notice's instalments unpaid at its receipt nor at the delay's end, whatever the division. Two rules break it,
  and widen an end rather than add a reading: money made before a claimed instalment fell due pays nothing of it, so each
  end is read at the payment's other day too; money the bank took back by the last day had taken the place of what came
  while it was there, so « unpaid » (and « nothing due », « paid » in a file of several debts) stays possible though
  neither end shows it (`Uncertain.may`), and is named.
- **Settled:** a payment that was never on this file and of which nothing waits any more, all of it returned or refunded,
  is read as rejected (brief B3); one of which a part still waits, or is allocated here, is read at the most for what the
  bank had left of it on the day read, whatever was returned since: the outcome no longer turns on when ops allocated the
  rest, and claims less. A payment refunded in part is one: 900,00 € here and 100,00 € of it refunded was counted, is now
  undetermined (golden `pack-rest-refunded`).
- **Gone:** `Uncertain.variants` and its fields by kind, the product of the readings, and two bounds the two ends make
  useless, with their tokens and the card's words: more than three uncertain payments in one delay
  (`payments_beyond_three`; founder question 26 reworded) and a payment moved more than three times
  (`payment_moves_beyond_three`; founder question 15 reworded): both cost two readings now. Kept: several loans with money
  waiting or taken back (founder questions 14, 24), nine replays an acceleration (question 29).

**The divisions** (`engine/debts.py`). Round 11's search of the ends rests on « the loan gets the less, the less a payment
puts on it and the later », which holds while no money made before the last claimed instalment fell due may be lost for it.
`Debts.hold` says so in one tested predicate (« lost »: a sum the loan owes ranks before what the notice claims, in either
imputation, and the payment may go to it). Where it does not hold, no direction of search is added: the notice is read
with every payment on the loan as far as it owes, then with only what the other debts could not take, and is stated when
both and the first replay agree (`Debts._plain`); with a payment the bank took back after another had come, which those two do
not bound, undetermined. On the round 11 verifier's campaign (seed 41, seven profiles, 140,000 files), 928 files are read so;
203 of them left undetermined although every division agrees; in all 1,719 are, 1,580 past the nine replays (1,895 on
`b753c14`; 24,173 if the plain rule were used everywhere). None stated is contradicted.

- **new:rest-waiting-dropped-once-the-bank-returns-what-was-allocated-here** (medium): a payment part of which was
  allocated here, returned by a cent, the rest waiting: the rest was no input, 20 915,03 € counted. Undetermined,
  19 628,93 € (golden `pack-rest-pending-cent-returned`; two loans: `several_loans_pending`).
- **new:taken-back-in-turn-and-put-elsewhere-only-the-largest-part-is-read**,
  **new:taken-back-and-allocated-here-again-in-part-read-as-that-part-alone**,
  **new:taken-back-and-the-rest-of-the-payment-never-read-together**,
  **new:money-waiting-on-the-last-day-read-for-what-a-later-return-left** (medium): closed by the most a file may have
  held (`test_what_was_taken_back_in_turn_is_added_up`, `test_what_was_taken_back_is_read_with_what_was_allocated_here_again`,
  `test_what_was_taken_back_is_read_with_the_rest_of_the_payment`,
  `test_money_waiting_is_read_at_what_the_bank_had_left_of_it_that_day`).
- **new:value-date-after-the-last-day-and-the-bank-return-never-read** (medium): a payment valued after the last day and
  returned before it never came in the delay at the later date: at the least it is nothing there. The other loan's
  acceleration was counted, 19 773,30 €; undetermined, 19 711,08 € (golden
  `pack-two-loans-valued-after-the-delay-and-returned`).
- **new:bank-dates-around-an-instalment-due-day-read-at-the-earlier-once-allocated** (medium): the later date was tried only
  where the pack's own booking left money to spare, never the oldest-first imputation: `spare` is now the widest over both.
  21 041,22 € counted; undetermined, 19 703,58 € (golden `pack-payment-dates-around-due-date-late-interest-older`).
- **new:early-money-on-older-late-interest-leaves-an-interest-only-claim-unpaid** (medium): two loans, an instalment of
  interest alone claimed, older late interest on the same loan: « réglé » at 20 102,97 €, though the first payment on that
  late interest leaves 40,00 € unpaid. Outside `Debts.hold`: undetermined, same amount (golden
  `pack-two-loans-interest-only-claim-late-interest-older`). The model of `test_engine_debts` now holds claimed interest
  ranking after older sums.
- **new:undetermined-card-omits-a-possible-outcome** (low): the readings kept being only the ends, an undetermined
  acceleration names what they leave possible in the wider words (« réglé ou non », `paid_or_unpaid`) rather than a list
  that may miss one; the words may so name an outcome no division reaches.
- **new:beyond-nine-readings-though-every-reading-agrees** (low): two readings a payment, whatever its history.
- **new:mutant-survivor-token-date-of-a-payment-taken-back** (low): the token's date is tested
  (`test_a_payment_taken_back_is_named_by_the_first_of_its_dates`).
- **new:beyond-budget-from-two-or-three-payments-dated-twice-not-documented**,
  **new:adr-r11-describes-a-payment-the-file-does-not-hold** (low): round 11's block above corrected.
- **new:surviving-mutants-r11-verifier** (low): D21 (= Z41, what fell due of a debt since counted twice, which let a wrong
  « nothing due » through), Z01, Z29, Z06 and A28 are each killed by a test; Z26 (= R07) changes no output.

**Recalculation** (found while joining, medium). Money leaving a payment names no file, and may leave the payment's row as
it was: a loan file the payment was taken back from, now that the payment was on another file, was not marked when the bank
returned it, nor was the payment's own file when a refund of a part left its status. Shown on the stack; their figures
waited for the nightly run. `20261211090400_professional_loan_money_out_dirty.sql` marks every file the payment was ever
allocated to, its own and those it is proposed for (`test_money_leaving_a_payment_marks_every_file_it_was_ever_on`, pgTAP
054).

**Found by the round's own property** (medium, all corrected here; random files past its fixed seeds, most drawn, then
chosen for what the reading turns on):

- a payment of two dates of which the bank took money back by the last day, another having come meanwhile: its two ends
  read it as it was on one of its dates only. 1 000,00 € dated around 1 000,00 € returned for 950,00 €: « réglé »,
  18 890,92 €, though at the later date the arrears are unpaid; undetermined, 18 703,58 €. What such a payment may have
  changed is now among the outcomes left possible (`readings._Money.crossed`), « nothing due » too in a file of several
  debts (`test_a_payment_dated_later_finds_its_place_taken_by_money_since_returned`,
  `test_money_returned_had_a_place_on_either_of_its_dates`). It costs a file round 11 stated: 1 000,00 € of which 74,65 €
  were returned, 1,00 € between its dates, is undetermined though what stayed is enough
  (`test_what_a_bank_return_left_since_is_never_read_before_it`);
- money waiting, or a payment whose allocations name different debts, was read as naming none, so on the debts due first;
  ops may allocate it to a debt not due yet, and leave another payment to the loan. 100,00 € allocated of 600,00 € for a
  fee due later, 500,00 € waiting: counted, 21 032,72 € (on `f62b6ec` too); undetermined, 19 703,58 €, as with the whole
  allocated. At its most it may now pay any debt (`readings.ANY`; `test_money_waiting_may_pay_a_debt_not_due_yet`);
- three rarer histories of money returned by the last day (one file in 20,000 of those drawn for them), whose place another
  payment may have taken unseen: that other was itself taken back since; what a return left, off the file with it, was
  returned on the last day; what a return left was allocated again the same day — the ledger dates it that day, though it
  was there from the first — and returned since. « Unpaid » or « nothing due » was said; undetermined
  (`_Money.crossed`; `test_what_is_stated_of_a_few_of_these_files`, seeds 725945839, 1293217132 and 2122873966);
- beside a payment not all of which is known to have been there, one the bank took back by the last day. Any part of the
  first, neither none nor all, may send the second to other sums (it pays the late interest, the second the capital, a
  third nothing), and what the notice claims is unpaid once the second left: « nothing due » was said. And, in the same
  search, what a return had left by the receipt was read on the ledger's day only, though it may be lost for an instalment
  due since its first; so was that of a payment of two dates, whatever the other; and « nothing due » was not among the
  words where the second was there at the receipt on one of its two dates, or where an instalment fell due, before the
  receipt, between two dates not each read apart. All undetermined, every outcome said
  (`test_a_payment_that_left_beside_one_not_all_there`; one file in 10,000 to 60,000 of those drawn for them);
- a payment of three lawful dates — the bank's two and the day the ledger gives what was allocated again after a
  return — was read on one of its two later ones only where the readings were grouped, and which one followed the
  order of a set, another in each process: the same file could be « réglé » one night and undetermined the next. Each
  is read now, or the budget is said to be passed. And at the bank's other date the least is what the file held then,
  moved to it: not what was allocated again since, as if there from the first day — that is read at the ledger's day only
  (`test_a_payment_turned_to_two_of_its_dates_is_read_on_the_later`, two cases of the test above; 28,000 random files
  read the same under two hash seeds).

**The loader's reads** (found by the whole integration step, corrected here). What the bank left of each payment
(`_Batch._left`) and its last bank return (`_Batch._pending`) are read through their keys: at most 4,494 rows a node with
51,500 payments. But where the statistics say that a table is empty (vacuumed after a rolled-back import), the planner took
one index of `payment` for another, and an anti-join read every reversed entry for each one: 20 million rows for 500 files.
Each table is now read by its key alone, every other condition asked outside, and `test_pending_reads_integration.py`
plants that state beside « no statistics » and « analysed ».

**Measured** (scratch campaigns; « stated » is counted, regularised or nothing due).

| Random files | `b753c14` stated, undetermined now | the other way | `f62b6ec` stated, undetermined now | the other way | Probe replays: `b753c14`, `f62b6ec`, now |
|---|---|---|---|---|---|
| round 11's campaign (seed 41, seven profiles, 140,000 files: divisions, dates, whole returns, money waiting) | 272 | 433 | 4,116 | 1,901 | 385,262, 357,894, 372,446 |
| the histories of a payment (seed 5, five profiles, 40,000 files: steps, returns and refunds in part, désimputations, moves) | 567 | 280 | 1,020 | 78 | 81,282, 75,430, 77,231 |

- No file was stated one way and is stated another. An acceleration never takes more than nine replays, before as after:
  2.7 on average in the first campaign (2.8 on `b753c14`), 1.9 in the second (2.0).
- Stated by `b753c14`, undetermined now, the most ordinary: one payment waiting, most of it returned by the bank after the
  delay (what the bank had left of it on the last day counts, brief B3); two payments naming another debt, where an
  instalment of interest alone is claimed beside older late interest (the plain rule).
- Undetermined on `b753c14`, stated now, the most ordinary: a payment taken back beside another waiting (twelve readings
  then, past the nine; two ends now, both unpaid).
- Stated by `f62b6ec`, undetermined now, the most ordinary: a payment whose two bank dates fall around an instalment's due
  day (a reading of round 11, which it did not have). The other way: two payments waiting in a file of two debts, eleven
  readings then, within the nine now.
- The 58,498 files of the first campaign with no payment taken back, moved, returned or waiting read as on `b753c14`, to
  the cent, but where this round's two findings on the divisions and dates say otherwise (86 undetermined: 85 by the plain
  rule, 1 by the later date tried in either imputation), 19 past a bound then and stated now, and for the wider words of an
  undetermined outcome (4,912). A reading listed in another order is no longer replayed twice.

## Left open
- M3b-2: L218-2's start is the performance of the services; the file holds no performance date, the pack starts the
  two years at the invoice's issue date when earlier than its due date (OQ-104, « à vérifier » in the reference's note).
  A performance date on the tape or the item would move it; none is mapped.
- ~~M3b-2 (brief B6): `term_missing` also covers a term recorded false; the card says « absente ou non remplie ». M3b-4
  (the consumer pack that reads terms) gives each its own code. `acceleration_not_justified` names no cause yet
  (M3b-3).~~ Built with M3b-3: `term_false` apart from `term_missing`; `acceleration_not_justified` carries its cause.
- ~~M3a-4 verifier lows: in a file with several loans, an event-anchored charge (D312-16, the contractual indemnity) is
  computed once, on the first loan (`replay._file_item`), with the file's exclusive groups: the other loans get none
  (claiming less, never more).~~ Built with M3b-3: per covered loan, each at its own acceleration, one charge per
  exclusive group and loan (golden `pack-two-loans-indemnity`).
- M3b-3: a professional loan's contract terms have no form yet (the tape's or `public.record_contract_terms`); a
  loan's capital lent (`principal_minor`) is not mapped from the EU tape. Until then, ops import the contract's table
  (« Importer le tableau d'amortissement »). Default: a terms form in a later slice (PROGRESS « Next »).
- M3b-3 (OQ-106, OQ-107, OQ-108): a later notice defeats an acceleration whose date its delay had not reached (the engine
  judges no waiver; review round 3: a notice received the same day as the acceleration's is read as later, founder
  question 31; a seller's acceleration known from the tape only, superseded by one of ours decided on its notice, is
  said « à vérifier », founder question 30; ~~review round 4: a later notice whose delay expired by the acceleration's
  date does not defeat it, complied with or not, so of a loan's accelerations of one day on different notices one
  counted counts~~ — that claimed more, corrected at review round 5: another notice of the loan whose delay runs on the
  acceleration's date defeats it whenever received, and one whose delay ran past the acceleration's notice's and ended
  before the acceleration, complied with, makes it not counted, read both ways undetermined, founder question 32;
  review round 6: another notice of the loan recorded without its receipt date, stating a delay, makes an acceleration
  resting on another notice undetermined until its receipt is recorded — received, it may defeat the acceleration (its
  delay may have run on its date; sent after it, a later notice whose delay runs past it: review round 7); never
  received, it starts none — founder question 33; a notice received when no instalment was
  unpaid, the acceleration's own or another read for it, makes the acceleration not counted, the loan on its schedule,
  said as such and never « réglé » — CA Douai 19 déc. 2024 held so for a consumer credit's own notice at the lender's
  date, not the receipt — founder question 34; review round 7: readings finding nothing due beside « paid » or
  « unpaid » are undetermined, the card naming each reading, founder question 34's default unchanged); the
  prescription runs from the earlier of the first unpaid instalment
  and the acceleration; what regularises a notice (partial payments, instalments falling due in the delay, money
  pending; review round 8: a payment made after a later instalment fell due, or a credit on the interest, imputed on
  every instalment's interest first, as the pack books it, or on the oldest instalment first — read both ways,
  undetermined where they differ, founder question 35; review round 9: the same when the pack pays another sum first, the
  legal interest since the receipt or the seller's late interest or indemnity; and, in a file of several debts, on which
  a payment naming none goes first (OQ-21) — this loan, then the others, undetermined where they differ, founder question
  36; review round 10: in whatever order of the others, what a payment leaves of the debt it names too; and every payment
  at its own bank dates, before our servicing start and around the receipt too; review round 11: divided among the debts
  in every way, shared between them included, and at both its bank dates around an instalment's due day too; review
  round 12: whatever its allocations, at the most and at the least the file may have held of it) — each the
  conservative default, « à vérifier » on the card, for counsel. The file does not record which instalments a notice
  claimed: the engine reads every one due at its receipt (founder question 7, OQ-108).
- M3b-3 review round 1 (OQ-58, OQ-109; founder questions 27–29): liquidation hors calcul and the late margin not
  computed after an opening stay the conservative defaults although the Cour de cassation reads L622-28's exception as
  applying in liquidation and to contractual late interest; a delay ending on a closed day moves to the next working
  day by analogy with C. proc. civ. 642; an acceleration is read through nine probe replays a night at most (review
  round 2: each acceleration's budget, never the file's) — each « à vérifier » on the card, for counsel or the founder.
- ~~M3a-4 review round 1 (ENG-7 1): a signed entry whose listed cases are missing or changed is history, so `golden
  check` accepts it and its rendered migration although no VALIDATED case backs the new row.~~ Built with M3b-1:
  `golden check --base origin/main` (CI) refuses a new validation migration without every listed case present,
  VALIDATED and with its bytes (`signed_cases_incomplete`).
- ~~M3a-4 review round 1 (ENG-8): a case cannot state the notes it expects.~~ Built with M3b-1: optional
  `expected.notes` (first case: `cgv-below-floor`).
- M3a-4 review round 1 (ENG-10): the inputs hash does not cover the CPC 642 working-day calendar the L313-3 step reads (a
  caller's predicate). Default: with M3c-1, when the calendar becomes a table, its version (or the answers the step read)
  enters the hash; no pack uses the step meanwhile.
- ~~M3a-4 review round 1 (MATH-LAW-2): the engine does not read a pack's `inputs:` block.~~ Built with M3b-1: a
  `required` input missing blocks the file, an `allowed` violation is hors calcul, each with its status.
- M3a-4 review round 1 (MATH-LAW-9): design §12 and CALCULATION_RULES §6 keep example 1's and example 2's first-written
  figures beside the as-built notes (4 658,15 / 4 658,85 € and 22 143,22 € under the rules). Default: corrected once the
  founder answers plan §9 questions 1 and 2.
- M3a-4: the large-file p99 (design §15: 20 ms for 200 invoices and 50 payments) is not met — 106 ms median, two thirds in
  the unchanged M2b waterfall run once per payment over 600 slots (`docs/benchmarks/engine.md`). Default: incremental slots
  with `alloc-2` in M3c-2; the nightly estimate (≈ 27 s of engine time for 50,000 files) is within its 5 minutes.
- M3a-4: claim-policy versions apply by day (accrual days, charge dates). Versions are prospective (M3a-3: from tomorrow
  at the earliest), but a waiver from origin lowers earlier days, and the plan then restates the allocations it changes
  (review when a cash total changes, §10.2); each allocation's stored policy (§8.6) comes with M3c-2. Several pack versions with other rules over one file's period block the file (M3b); the first unregularised incident is
  an estimate when the arrears predate our servicing start; the €40 on each instalment of an invoice schedule (C-370/21
  pt 25, OQ-56) needs instalment items — still open: M3b-3 reads a loan's instalments from its schedule, one claim
  item per loan (founder question 10, default a), and creates no instalment item.
- Public buyers (R2192-31) and any rule needing the ECB rate on another day: hors calcul (design §1).
- Pre-2015 legal rates and pre-2019 ECB rates: not loaded; a claim needing them is blocked.
- M3a-2: ~~the DB side of the whitelist, the capitalisation refusal and the cost-title guard and the engine components~~
  built with M3a-3 (`LG010`, above). An index on `account.rule_pack_code` comes with the first read that needs it (the
  dry run). The fixtures' open questions are not re-checked against counsel's answers.
- M3a-3: the stop guard on accruals (with `accrual_segment`, M3c-1); the dirty marking of §5.5 (M3c-1); the EU tape's
  terms into `contract_terms` (M3b-3, M3b-4); a schedule file and its import (M3b-3); the INSEE legal category of a
  public body (a text to read first; ops set `party.public_body` meanwhile); voiding or superseding an enforceable title
  (none needed while nothing posts a cost; default: built with M3c-1, before the first cost posting, a void with a
  reason ending the title's effect from its record); ~~« Faits de calcul » and « Conditions » on the file page~~ (built
  with M3b-1; the dirty marking of the summary too, `engine_state`'s `dirty_from` stays M3c-1). A hold placed by mistake
  keeps its file blocked until ops record a date (plan founder question 1).
- ~~M3a-2 (LR-6, rest): a `ref` is not yet required on `until`, `start` and `hors_calcul_if`, nor `versions_read` on a
  reference.~~ Built with M3b-1 (`reference_missing`, `versions_read_missing`).
- M3a-2 (new:hand-written-scan-evasion): `version_not_generated` is a text scan of each migration, a reminder against
  a mistake, not a guard against a deliberate author: SQL assembled at run time (`execute 'insert into private.' ||
  …`), an insert through a view over the table or after renaming it, passes it (each tried on this tree). Code
  review of every migration and the immutable version rows (ALWAYS triggers; a version never changes once inserted)
  are the guard; activation also needs the founder's validation. Default: kept as a reminder; no parser is built.
- ~~M3a-2: a validation row is not yet tied to the founder's signed `SIGNOFF.yaml` (LR-9).~~ Built with M3a-4: CI fails
  unless every migration writing `rule_pack_validation` is exactly the rendering of an entry the founder signed (« Engine
  core and golden harness », above).
- M3a-2 (LR-5): the per-regime constraints listed under « Not validated in M3a-2 » (~~the L622-28 opening stop on
  every interest stream~~ built with M3b-1, `opening_stop_missing`; the L722-14 stop on every consumer stream, the consumer late interest at the loan rate on capital
  only, the B2C legal interest from a `formal_notice`, the consumer calendar year). Default: each becomes a validator
  with its named error and failing fixture in the slice that ships the first pack it binds (M3b-1 to M3b-4), before
  that pack is committed.
- M3a-2 (new:charge-bars-not-required): a charge's legal bars are not required (~~the €40's~~: built with M3b-1,
  `flat_indemnity_opening_bar`, `flat_indemnity_seller_included`, `flat_indemnity_dispute_hold`; D312-16's remains). A €40 charge without its L441-10 II
  opening bar (« … le créancier ne peut invoquer le bénéfice de ces indemnités lorsque l'ouverture … »: `unless:
  {event: collective_proceeding_opened, on_or_before: item.due_date}`), its `seller_included` skip (OQ-56) or its
  `dispute` hold loads, and so does a D312-16 charge without `{event: surendettement_admissible, on_or_before:
  acceleration}` (L722-14, INT-11). Default: each bar required, with its named error and failing fixture, in M3b-1
  (the €40) and M3b-4 (D312-16) before the pack is committed; design §3.3 #5 and #6 also plan DB guards for them
  (M3a-3).
- M3a-2 (new:statutory-constants): (~~B2B~~: built with M3b-1, `statutory_constant`, `base_bears_no_interest`; B2C
  and consumer remain) the constants a pack writes are not checked against their texts: the B2B
  `conventions.first_day_offset` (L441-10 II « … exigibles le jour suivant la date de règlement … »: 1), the €40's
  `at.offset_days`, the limitation periods (R312-35 « dans les deux ans », L218-2 « … se prescrit par deux ans »), and
  a B2B penalties base naming `b2b_flat_indemnity` although its charge says `bears_interest: false`. Default: each
  checked against its quoted text, with its named error and failing fixture, in the slice that ships the pack it binds
  (M3b-1 B2B, M3b-2 B2C, M3b-4 consumer), before that pack is committed.
- ~~M3a-3 review round 1 (LAW-4 a)~~ (built with M3b-1: « Evidence of a file's facts », above): the evidence of a file's fact (`account_event`, `contract_terms`, `enforceable_title`)
  may be a client-level document of the file's client (`account_id` null), so a mandate could stand as a notice's
  proof. Tightening it changes the hold path too (a hold's evidence may be client-level; `place_account_hold` writes it
  on the event). Default: with M3b-1, the first pack that reads a notice, a `formal_notice`, `acceleration`, `judgment`,
  `judgment_enforceable` or `enforceable_title` needs a document of the file (the hold's legal-date event keeps the
  hold's evidence); client-level documents stay for `creditor_terms` and `claim_policy`.
- M3b-1: a claim policy of one item and contract terms of one item block the summary (the engine reads them per file); default: per item in the slice that boards item-level terms
  (M3b-3). The summary has no change log and no history (it is rebuilt each night); a file's past figures are the
  ledger's once M3c-1 posts. Engine entries on a file's receivables (M3c-1) block it (`ledger_unsupported`) until the
  loader maps them in M3c-1.
- M3b-1: the summary's `as_of` is Paris today at compute time; a file computed late in the day keeps that day until the
  nightly. The page polls while the file is dirty (two seconds, two minutes at most), no push.
- M3b-1: the owner category is « autres cas » only for a client whose billing identity is professional; any other owner
  blocks the legal-rate cases (`owner_category_missing`). A purchased debt's earlier owner is unknown: its pre-cut-off
  days need the seller's category (M4).
- M3b-1 review round 1 (LM-5): a dispute holds the €40 (C-370/21 pt 26 « … à moins que le débiteur ne soit pas
  responsable de ces retards ») but not the penalties, though the directive's art. 3 § 1 b sets the same condition for
  late-payment interest (C-370/21 pt 22). Default: the penalties keep running (L441-10 II « … exigibles … sans qu'un
  rappel soit nécessaire »; Cass. com. 3 mars 2009 « … dues de plein droit … »; design §2.2 #11: a hold changes no
  interest); indicative while the pack is to validate; OQ-56 asks counsel; if suspended, a stream `hold_while` (format
  and engine) and a pack revision (founder question).
- M3b-1 review round 1 (LM-4): the €40 is not counted when an opening is dated on or before its own date (the day after
  the due date, or our servicing start), narrower than L441-10 II's bar (an opening on or before the due date). Default:
  as built (claims less; LG010 refuses such a charge too); counsel's answer to OQ-56 decides whether the bar alone
  applies to the €40 (engine and LG010 together).
- M3b-1 review round 2 (new:b2b-telecom-l34-2, OQ-105): nothing says whether a B2B file's creditor is an electronic
  communications operator (C. postes et comm. électr. L33-1), so every B2B invoice carries both prescriptions (L110-4's
  five years, L34-2's one year from the due date). Nothing displays a limitation date yet; the M3-06 alerts will, and
  must then know whether the creditor is an operator — else every B2B file would alert at one year. Default: as built
  until M3-06; then a client attribute « opérateur de communications électroniques » keeping the one-year line to its
  creditors (a pack revision, or the alert reading the attribute), unless the founder keeps the earlier date for every
  file (founder question 9). The start of an operator's invoice issued later than its contract's billing period (Cass.
  com. 4 déc. 2024 « … sous réserve du respect … de la fréquence d'émission des factures … ») stays OQ-105's
  sub-question: the line counts from the due date the file holds.
- M3b-1 review round 1 (UIO-4, UIO-5): three mappings still have no DB-path test — a netting's lines, a direct
  payment (both written by the worker's payment jobs) and an engine entry blocking its file (`ledger_unsupported`;
  no engine entry exists before M3c-1) — nor the summary's « autres sommes » with an unclassified amount (no B2B rule
  posts one). Default: each with M3c-1, the first slice that posts from the engine and reads them back.
