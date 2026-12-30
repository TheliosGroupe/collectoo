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
- `worker/tests/golden/<claim_type>/<case>.yaml`, schema `golden-case/1`: its pack (`pack.from`: a test fixture, a test
  variant of a committed pack under `worker/tests/fixtures/rule_packs/variants/` — M3b-2 review round 5 — or the
  committed pack), inputs, a `conventions:` header, the date, the expected lines, schedule interest, charges,
  capitalisations, allocations, totals, statuses and limitation dates, as text euros and percents (the packs' YAML scan
  refuses a float). `python -m collectoo_worker.golden run` prints a French line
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
  seller's amounts; since the M3b-1 follow-up, only the claimed components a committed pack computes: business invoices'
  late penalties and €40, the seller's amounts for everything else); « pas de clause » says « taux prévu par la loi à défaut de clause (C. com. L441-10 II) », never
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
  2026-12-04).** Every pack, B2B included, as `private.encaissement_date` (founder #2). As first built and through
  round 4 the loader moved or held a payment by rules (never inside a netting taken back by the booking date, round 2;
  nor inside any other rise, round 3; at the booking date when a return would give back other lines, round 4); review
  round 5 below replaced them by a comparison of both readings (round 6: on the calculation date): the earlier date is
  used only when the file so read claims no more than at its booking dates, else the booking dates. L441-9 I (both
  versions read, the same sentence) dates a settlement when the funds are put at the creditor's disposal, and Cass. 1re
  civ. 23 juin 1993 (91-14.472) when the transfer is inscribed on the beneficiary's account; neither says which of the
  bank's two dates that is: OQ-62 stays open for counsel, the card says « à vérifier ». The ledger, the allocation job
  and their dates are unchanged; the engine's ledger loader (`engine_db`) maps:
  - an allocation the ledger dated at its payment's booking date, posted before the payment's first bank return of an
    allocation, is read at `payment_day(booking, value)` (`facts.payment_day`, `engine_db.allocation_day`; since review
    round 2, `facts.read_day`: never inside a netting of the file taken back by the booking date); every other
    allocation keeps its ledger date (our servicing start; an allocation dated by a return; one made after a return on
    the booking day: the money returned is never read twice). The replay clamps cash to our servicing start;
  - a désimputation (`unalloc:`) returns the allocation at the date the engine read it at (live no day: « never
    allocated »); a bank return (`return:`) keeps its own date, so a return on the booking day still counts the days
    from the value date (claims less); a reversal of an allocation under any other key blocks the file
    (`ledger_unsupported`), never guessed;
  - one new set-based read per batch: the payments' booking and value dates and their first bank return's posting time
    (the payment's primary key, the reversals once per batch by `payment_id = any (…)`; EXPLAIN at 50k in
    `docs/benchmarks/engine.md`; keyed whatever the statistics only since review round 1, F4). The 50k nightly, half its
    payments valued earlier, ran in 29.7–38.8 s against the base's 39.1 s the same hour (budget 5 minutes);
  - a note `payment_value_date` per payment and day read earlier (its date the day the replay counts, never before our
    start; its detail the booking date — since review round 2 « booking:value:cause »), after the replay's notes in the
    summary row, worded on the card (since review round 2) « paiement comptabilisé le 15/06/2026, de date de valeur
    antérieure (05/06/2026) : retenu à sa date de valeur, à vérifier (question ouverte OQ-62). »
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
  card's own words » fails on a quote on those lines, or on CALCULATION_RULES' new « Payment date » row, that is found
  whole in none of the texts the test has the card's functions print and is no card's title (found whole since review
  round 9; each quote, outer and inner, since review round 11).

### M3b-1 follow-up review round 1 (2026-12-12)

One medium, three lows, each fixed and its mutant killed; F1's and F4's tests seen failing on b0f1a49 (F2 and F3
cover code that was right). One more migration, `20261209090100_engine_payment_dates.sql`.

- **F1 (medium): a payment read before a netting the ledger applied first.** B4 read a bank payment at its value date E
  even when the ledger had applied a netting dated between E and the booking date B before allocating it: the replay
  applied the payment first and paid F-A in full, then the netting's own lines (OQ-68) took 200,00 € from it again:
  F-A's principal at −200,00 € and F-B left owing what the ledger says is paid (golden
  `b2b_invoice/netting-between-value-and-booking`: 93,05 € read so, 93,44 € at the booking date). Both of the review's
  options, each needed: (a) the loader (`engine_db.cash_days`) and the harness (by `order`) read such an allocation at
  `facts.read_day(B, value, N) = max(E, min(B, N))`, N the latest date of a netting of the file posted before it: the
  ledger's order kept, never after B (92,12 €, hand-checked in exact fractions in the case's header; 12-31: 95,27 €
  against 96,64 €); (b) the replay reserves every netting's lines from its date beside the non-engine deltas
  (`replay._reserve_nettings`, `_future_low`): a payment read earlier takes only what they leave at every later date
  (min over t ≥ D, I6). (a) alone leaves a payment booked before a netting's date but allocated after ops applied it
  (the credit_note_to_apply gate, a #59 hazard needing no value date) paying F-A in full; (b) alone let a payment read
  at E with more than the file then owed leave a penalty day it could have paid (a Hypothesis search: 40,00 € against
  39,97 €, on an amount larger than the ledger could have allocated). Tests: the golden case (34 cases), the loader's
  date (unit and Hypothesis), the running balance (a later raise, accessories after principal, a netting returned then
  netted again, one returned on its own day), three Hypothesis properties (100 examples each: read before a netting
  applied first, the total is at most the booking date's and no component but the credit note's goes below zero;
  whichever was applied first, none below zero; a netting after both dates keeps its lines), and through the database
  (camt.053 valued before, `apply_credit_note` on the `account_detail` proposal) the golden case to the cent and a
  payment booked before the netting's date. Mutants killed: no reservation, the loader or the harness ignoring the
  netting, no cap at B, a netting posted after the allocation bounding it, the reservation unsorted, a netting's return
  not giving its lines back, a same-day return kept. The reservation's clamp to our start was an equivalent mutant (the
  replay clamps a payment's day to it): removed. The « claims less » sentences now name the netting bound
  (CALCULATION_RULES §2 « Payment date », COMPLIANCE OQ-62, design §3.1, §18 and §19).
- **F2 (low): the first bank return decides.** A DB test: 250,00 € returned on the booking day, the rest allocated
  again, then 250,00 € more returned on 06-20; the allocation made after the first return keeps its ledger date, so the
  engine never holds more than the payment's 1 000,00 € (with `max`, 1 750,00 € from 06-05 to 06-15). Mutant `max`
  killed.
- **F3 (low): a reversed netting or direct payment.** A unit test (`test_engine_value_date`) and a DB test
  (`record_direct_payment`, then `ledger_reverse` of it and of a netting): each returned at its reversal's date.
  Mutant `continue` (never returned) killed. The database-path tests of a netting's lines and of a direct payment that
  « Left open » listed (UIO-4, UIO-5) exist now.
- **F4 (low): the payments' read keyed whatever the statistics (B5).** `engine_db._Batch._payments` now calls
  `private.engine_payment_dates(uuid[])` (service role only): `enable_seqscan = off`, the payment by its key, its own
  entries by `ledger_entry_payment_idx` in a subquery fenced with `offset 0` (with statistics never analysed the plan
  read every reversal of the database through `ledger_entry_reversal_posted_idx` and a sequential scan of
  `ledger_entry`), the reversed entry by its key. A DB test under frozen, empty statistics: no sequential scan, no
  other index, no live row beyond the payments' own (rows, not index entries: an updated payment keeps one per
  version). pgTAP `053b`: the function's settings and grants. Mutants killed: no `enable_seqscan = off`, no fence.
  `docs/benchmarks/engine.md`'s sentence corrected, EXPLAIN re-run at 50k.

### M3b-1 follow-up review round 2 (2026-12-12)

One medium, seven lows, each fixed and its mutant killed; the first four's tests seen failing on 1df79dc (pure and
DB), the O3, O5 and O14 tests cover code that was right. No new migration. Plan §7.

- **new:netting-bound-overrides-value-date (medium): round 1's bound (a) dropped.** `read_day(B, value, N) =
  max(E, min(B, N))` read a payment no earlier than a netting the ledger posted before its allocation, a bound B4 does
  not set: golden `b2b_invoice/netting-between-value-and-booking` read P on the netting's date (92,12 €) and a netting
  dated after B on B itself. Now posting order plays no part and a netting not taken back never moves the day; the
  reservation (b) alone keeps every item at or above zero and claims no more than B but for per-line rounding (D1:
  the earlier date cuts a line elsewhere; 522,11 € against 522,10 € on a file without netting; round 1's properties
  allowed none; « one cent » as written here was refuted in round 3: 3 cents with four payments read earlier, no
  bound claimed). The golden case reads P at E: 90,80 €
  against 93,44 € at B (12-31: 93,89 € against 96,64 €), hand-checked in exact fractions in its header. Tests: the
  netting before, between or after the two dates, posted first or not; a Hypothesis property (with the netting posted
  first or after, the total is the reading at E with its lines kept; the files keep the allocation within what the
  ledger allows, and leave out a netting posted after the allocation that takes more than it left, I6); a DB test with
  the netting dated after B (91,23 €).
  Mutant: round 1's bound back, killed.
- **new:reversed-netting-bounds-and-reserves (low): a netting taken back between the two dates.** Read at E, inside a
  netting returned on R with E < R ≤ B, the payment left the netting the item it took until R, and the item owed it
  again from R: 51,12 € against 49,39 € at B (round 1: 51,98 €). The finding's suggested fix (leave a returned netting
  out of N) was moot once N was dropped, and reserving alone still claimed more; `facts.read_day` now reads the payment
  at the latest such return (returns come before payments on a day): 48,74 € in new golden
  `b2b_invoice/netting-returned-between-value-and-booking` (35 cases), conservative against B, not the least reading.
  The loader (`engine_db.cash_days`, by the netting's reversal) and the harness (`returned_on`) feed it. Tests: seven
  return positions × posting order (unit), the latest of two returns, a Hypothesis property over the read day, a DB
  test (`ledger_reverse` of the netting, then P). Mutants killed: no bound, a return on the netting's own day, after
  B, on B not bounding, the earliest return, the loader or the harness ignoring returns.
- **new:harness-order-guard (low).** `_after_nettings` is gone (no order bounds anything). A cash `order` is a whole
  number (0 to 999 999 999), zero-padded so the replay's text sort is the numbers' (as written, « 10 » came before « 9 »);
  anything else (« x », 1.5, −1, true, « ») is refused. Mutants killed: orders kept as written, any order accepted.
- **new:card-note-retained-reason (low).** The note's detail is « booking:value:cause » (`engine_db.Earlier`), the card
  says « paiement comptabilisé le 15/06/2026, de date de valeur antérieure (05/06/2026) : retenu à sa date de valeur »,
  or « retenu au 10/06/2026, date de reprise du dossier » (our servicing start), or « retenu au 12/06/2026, date
  d'annulation d'une compensation du dossier » (a netting taken back), then « à vérifier (question ouverte OQ-62). »
  A cause the page does not know shows « retenu au » the day read, never the value date. Vitest, unit, DB and E2E;
  the docs guard covers the three. Mutants killed: cause always `value`, our start named as a netting, the detail
  without the value date; on the card, the cause ignored, the day read shown as the value date, an unknown cause
  called the value date.
- **new:survivor-o3-direct-payment-bound (low).** A unit test: a direct payment between the two dates never moves the
  day (it is neither a netting nor returned). Mutant (a direct payment read as a netting) killed.
- **new:survivor-o5-returned-netting-reservation (low).** Running-balance test `returned_after_booking`: a netting
  taken back after B keeps its lines from its date to its return. Mutant (skip every returned netting) killed.
- **new:survivor-o6-harness-latest-netting (low).** The latest of two nettings taken back by B bounds (unit and
  golden-harness tests). Mutant (`min` for `max`) killed.
- **new:survivor-o14-forward-return (low).** A DB test: a forward reversed by a bank return (`return:`) before the
  payment's allocation leaves the payment read at E with its note (`private.engine_payment_dates` counts returns of
  allocations only). Mutant (no `a.entry_type = 'allocation'`) killed.

### M3b-1 follow-up review round 3 (2026-12-13)

Two mediums, three lows, each fixed and its mutant killed; the first finding's tests seen failing on 6722cfe (pure
and DB) and the third's (pure), the second's text guard failing on its texts, the survivors' tests killing their
mutants. No new migration, no new SQL read. Plan §8.

- **new:bank-return-of-another-payment-between-value-and-booking (medium): a payment is never read inside any rise of
  its file.** `read_day` was bounded by nettings taken back only: read at E inside another payment's bank return, P
  claimed 304,69 € against 248,32 € at B (12-31: 311,75 € against 293,43 €). A rise (`facts.RISES`) is a netting taken
  back, another payment's allocation taken back by a bank return or a direct payment taken back when the replay reads
  that cash before P, or a delta raising an item; `facts.read_days` reads P at the latest rise it is inside (none on or
  after its own return), settling the file's payments in the order of their returns. New golden
  `b2b_invoice/payment-returned-between-value-and-booking`: 247,24 € (12-31: 292,33 € against 293,43 €). The card names
  the three new causes. Loans: an instalment falling due between E and B is a rise the engine does not read yet; the
  harness refuses a value date on a file with a schedule (Left open). Tests: unit (eight return positions, a direct
  payment, seven deltas, the chain, any order given), a Hypothesis property against an independent oracle, golden
  harness, DB (camt return, direct payment reversed, adjustment), vitest. Mutants killed: other payments' returns
  ignored, every return a rise, `until` ignored (once a test listed the other payment first), a reading's base day
  instead of its own, the readings not settled by return, deltas ignored, lowering deltas counted, direct payments
  ignored, `<=` for `<` at the rise (`read_day` never settles: the run was stopped), a rise on the booking day left
  out, a netting taken back on its own date made a rise, our start not clamped (in `read_day`, and in `rises_of` once a
  test of a direct payment read at our start was added), the tie of two rises of a day named by input order (once a
  test was added), the note never naming our start, the loader not reading bank returns, the nettings' and direct
  payments' returns or the deltas, the harness not reading payments' returns, the schedule guard dropped, each new
  cause missing on the card.
- **new:rounding-excess-beyond-one-cent (medium).** The texts' one-cent bound was false: 242,89 € against 242,87 €
  with two payments read earlier, 241,26 € against 241,23 € with four (hand-checked in exact fractions). The texts now
  say « but for rounding » with no bound; a test pins both files, a guard rejects the old wording in the texts that
  carried it; `ROUNDING` (1) is what the one-payment properties allow, not a bound.
- **new:harness-order-non-ascii-digits (low).** A cash `order` is one to nine ASCII digits (`[0-9]{1,9}`): « ² », « ١٠ »
  and « ９ » are refused. Mutant (`str.isdigit` back) killed.
- **new:survivor-v11-v19-harness-order (low).** Ten digits refused (V11 killed); a row without an order sorts before
  order 0 whatever the ids (V19, the empty order read as « 000000000 », killed).
- **new:survivor-v17-note-order (low).** `_Batch._dated` with two payments read earlier, allocated in one order and read
  in the other: the notes come by the day read (V17, unsorted, killed).

### M3b-1 follow-up review round 4 (2026-12-13)

One medium, one low, each fixed and its mutant killed; the first finding's tests seen failing on 3239aee (unit,
loader, golden, harness, the round-3 property and a new one, DB), the survivors' tests pinning code that was right and
killing their mutants. No new migration, no new SQL read. Plan §9.

- **new:return-after-booking-reorders-earlier-reading (medium): a payment is read at its booking date when a return
  would give back other lines than there.** Read at E, P comes before cash B counts before it, or cash read between E
  and B, and takes other lines (an item not due yet bears no €40); nothing claims more while all of it stays, but a
  return gives back the lines its cash took. P's own bank return while Q, read after it and before that return, stays
  counted: 1 069,23 € against 1 049,56 € at B (12-31: 1 130,01 € against 1 111,13 €); the return after B of C, which B
  counts before P: 1 557,03 € against 1 523,43 € (12-31: 1 626,07 € against 1 592,56 €); and (found by this round's
  search) the return by B of Y, which B counts before P, while X, also counted before P at B, comes after Y there — at
  B, P pays again the first lines Y's return gives back; read at E, Y's return leaves a hole between P's lines and
  X's: 1 362,43 € against 1 357,46 € (12-31: 1 430,28 € against 1 425,29 €); hand-checked in exact fractions. Round
  3's texts said « a rise on or after the payment's own return changes nothing » and that the reading claims no more
  than B but for rounding: both untrue of these files (corrected in CALCULATION_RULES, COMPLIANCE OQ-62, design §19,
  plan §8, PROGRESS, `facts.read_day`). `facts.read_days(…, cash=)` now holds at B (`facts.HELD`) a reading not «
  désimputée » keyed before its key at B when other cash read after it — another payment's allocation not « désimputée
  » (`Reading.undone`), or a direct payment; a netting keeps its lines (OQ-68) — is read before P's bank return and
  still counted then (`own_return`), or comes before P at the booking dates and is taken back, after B or by B while
  other such cash comes after it there (`overtakes_returned`); the readings settle again until none more is held.
  Random searches outside Hypothesis: on 3239aee up to 40,98 € more; with `overtakes_returned` only after B (as first
  built in this round) up to 39,31 €; with the rule as built, not a cent over 7 973 files the booking dates allocate
  in full; a rule on the second condition alone left 1,15 €. The loader and the harness pass the direct payments.
  **Decision: the note now covers every payment whose booking date is later than both its value date and our start,
  whatever the day read** — its booking date included (a rise on B, or a held cause): the card says « retenu au
  15/06/2026, sa date de comptabilisation » and why a value date was not used. New goldens
  `b2b_invoice/returned-payment-read-at-booking` (1 049,56 €),
  `b2b_invoice/payment-ahead-of-cash-returned-after-booking` (1 523,43 €) and
  `b2b_invoice/payment-ahead-of-cash-returned-before-booking` (1 357,46 €); 39 cases. Tests: unit (seventeen return
  positions, a direct payment, a netting, a désimputée payment, the chain), loader (round 2's « a direct payment taken
  back between the two dates never moves the payment » corrected: held at B when another comes after it), harness, the
  round-3 property (P taken back too), a new property (several payments read earlier among direct payments and
  corrections, any of them taken back, on files the booking dates allocate in full), DB (the three goldens through the
  database, camt returns auto-linked), vitest (`facts.HELD` worded). Mutants killed (32 of 33): each condition of
  `own_return` and `overtakes_returned` dropped, loosened (`≥` for `>`, any return, after B only) or reversed, their
  priority swapped, readings after P not required, a désimputée payment or a netting counted, a direct payment not,
  one settle only, a held reading read at a value date or bearing no rise; the loader dropping `cash` or `undone`, the
  harness dropping `cash`; the note on the old rule or on unclamped dates; V3, V9, V10, V14, V18 (both arguments),
  V20, V21. One survivor is equivalent: the note's `r.undone` test dropped — the loader gives a désimputée allocation
  its own read day as return day, which `back_on <= day` already skips. **Limit written, not fixed (it predates this
  round and has no return in it):** the earlier date claims no more than B but for rounding on a file the booking
  dates allocate in full, as the ledger allocates a payment; a correction dated after a payment that lowers the file
  below it leaves part of the payment unallocated (an overpayment), and there it is not bounded — 1 000,00 € due
  05-01, 600,00 € booked 07-15 valued 07-11, lowered by 500,00 € on 07-17: 0,68 € against 0,23 €, with 44,82 €
  unallocated against 43,92 € (CALCULATION_RULES §2 « Payment date »; founder question).
- **new:survivors-v3-v9-v10-v14-v18-v20-v21 (low).** Each now has a killing test: the `payment_returned` rise keyed by
  the reading's unclamped day (V3) and `at = day` in `read_days` (V21) — our start 06-01, P (order 1) and Q (order 2,
  valued 05-25, taken back 06-12) both counted from 06-01: P stays at its value date; the loader dropping « posted
  before the payment's first return » (V9) — an allocation posted after the payment's first return elsewhere keeps
  its date; any reversal read as a bank return (V10) — a « désimputée » allocation is no return; the loader (V14) or
  the harness (V18) not passing our start — a direct payment of 04-10 (order 2) taken back 06-10 is counted from our
  start after P (order 1): no rise of P's; the schedule guard reading the first cash row only (V20) — a value date on
  the second row is refused.

### M3b-1 follow-up review round 5 (2026-12-13)

Two mediums and two lows (the round-4 verifier's open verdicts), all fixed, tests first, each fix's mutant re-planted
and killed; an orchestrator directive asked for the bound by construction instead of one more shape. No migration, no
new SQL read; the 50k nightly 28.3 s (budget 300 s). Plan §10, with the runs.

- **new:return-after-booking-reorders-earlier-reading (medium; open since round 4): fixed by construction.** Round 4's
  rules missed a fourth shape — C counted before P in both readings, taken back after P's booking date: 50 528,24 €
  against 50 526,25 € (golden `b2b_invoice/cash-counted-first-returned-after-booking`, hand-checked in exact
  fractions). **Decision: the earlier-date reading is used only when it claims no more on every day** (replaced in
  review round 6: on the calculation date). A file with a payment its value date counts before its booking date (from
  our start) is replayed twice — those payments at their
  value dates (`Loaded.earlier`, `Case.earlier`), every payment at its booking date (the reference) — and
  `value_dates.choose` keeps the earlier-date reading only if `first_over` finds no day from our servicing start to
  `through` where its total claim exceeds the booking-date reading's, to the cent (`Replay.daily`, the claim of each
  day filled in the replay's own loop, checked against replays through each day); otherwise the whole file at its
  booking dates, the card saying so once (`payment_booking_date`: the first such day, both claims, the currency). A
  file with no such payment is replayed once; a file blocked as a whole has no figure either way. **Decision: this
  departs from question 25's literal rule** where the earlier date would claim more (PROGRESS « Decisions »); question
  25's premise, « claims less », is checked instead of assumed. **Decision: rounds 1 to 4's rules are removed** —
  `facts.read_day`, `read_days`, `_held`, `Rise`, `RISES`, `HELD`, `Reading` (with `undone`), `rises_of`, the harness's
  `_read_days` and its schedule guard, the card's seven causes. Each moved (`netting_returned`, round 2;
  `payment_returned`, `direct_payment_returned`, `raised`, round 3) or held (`own_return`, `overtakes_returned`, round 4)
  a payment in a shape where the earlier date claims more; each such golden now claims more on a named day read
  earlier and is read at its booking dates (49,39 € instead of round 2's 48,74 €; 248,32 € instead of round 3's
  247,24 €; round 4's three figures unchanged), as are the rounding cents (242,89 € against 242,87 €), an overpayment
  and an instalment falling due between the two dates (the schedule guard's reason; 18 021,97 € against 17 096,62 €).
  A désimputée allocation is never moved (it takes nothing either way): `undone` is not needed. Evidence that the
  simpler rule costs the debtor nothing in aggregate: on 1 849 random files with a payment read earlier (plain,
  tie-heavy, netting and late-correction generators), the earlier dates with the comparison claimed less than round
  4's rules with the comparison on 534 files (9 112,44 € in all), more on 81 (405,15 €); round 4's rules alone claimed
  more than the booking dates on some day on 23. Tests: goldens (40 cases; 8 fail on b53d41d), units of `choose`,
  `first_over`, `earlier`, `cash_days`, the job's and the harness's replays, Hypothesis properties (the reading used
  against the booking dates on every day, exactly, and equal to the earlier-date reading whenever it claims no more,
  over files with returns, nettings, corrections, direct payments, tie-heavy days; `daily` against replays), DB tests
  through the job and the summary, vitest. Mutants: 37 planted (`first_over`, `choose`, `earlier`, `Replay.daily`,
  `cash_days`, the harness, the golden runner, the job, the card), 37 killed (plan §10).
- **new:overpayment-earlier-date-gap-understated (medium): question 26 rewritten, the file read at its booking
  dates.** Question 26 told the founder « a few cents »; the gap is the interest on the principal a correction takes
  away, over the days between the two dates, without bound (+339,04 € on a 100 000,00 € file: 395,55 € against 56,51 €
  at 08-31, with 678,08 € more to refund). Such a file claims more from 07-31 and is now read at its booking dates.
  **Decision: the comparison takes the claim alone.** The money a reading leaves unallocated is refunded to the payer
  (M2b: an overpayment is never passed to the client), never set against the claim the card shows; netting it would let
  the claim shown exceed the booking dates' (by 339,04 € here). Questions 25 and 26 do not settle it: founder question
  27, default the claim alone (never more than the booking dates on any day), built; (b) the net position.
- **new:survivors-x2-x4-x5-x9-x14-x18 (low): the code is removed.** They survived in `facts._held`, the readings' keys
  and the note's skip; none of it remains. The note now names each payment the earlier-date reading moves (bank
  returns come on or after the booking date, so none is live for no day; a désimputée one is not moved).
- **new:netting-property-filter-misses-mid-history-overdraw (low).** `_ledger_allows` read the balances on `as_of`
  only; it now refuses a history whose invoice principal is below zero at the end of any day. The finding's seed draws
  other files here; the shape is pinned (N on P's booking day, posted after P, taken back 07-07: F-0 at -36,60 €;
  round 4's property failed on it). The value-date properties pass at 3 000 examples with random seeds.
- **Not a finding (round 4's verifier), a precondition of M3c-1:** a netting dated on the day a payment is counted at
  its value date, applied after it that day, is not reserved from it (`replay._future_low` counts later dates only);
  unreachable while the ledger's allocations take principal only, reachable once M3c-1 posts accruals (PROGRESS
  « Next », plan §10).
- **The seed-43955 case** was not kept with the finding; its mechanism is the counterexample's, pinned by the golden
  above, and the tie-heavy property searches it on every run.

### M3b-1 follow-up review round 6 (2026-12-14)

One medium and four lows (the round-5 verifier's verdicts), all fixed, tests first, each fix's mutant re-planted and
killed (23 planted, 23 killed); nothing left open. No migration, no new SQL read; the 50k nightly 31.1 s (budget
300 s). Plan §11, with the runs.

- **new:booking-fallback-claims-more-today-than-the-earlier-date (medium): the readings are compared on the calculation
  date.** Round 5 kept the booking dates for the whole file when the earlier dates claimed more on ANY day from our
  start, even a cent months before, so the figure given on the calculation date could exceed the earlier dates' claim
  that day — question 25's default — by far: golden `b2b_invoice/earlier-dates-claim-more-before-the-calculation-date`
  (round 3's file with F-C, 100,00 € due 10-15; hand-checked in exact fractions in its header) claims more at the
  earlier dates from 07-14 to 09-30 (at most 4,55 €) and less from 10-01 (F-B, paid before it falls due, owes no €40):
  round 5 showed 435,15 € on 12-31 where the earlier dates claim 398,99 €; the verifier's file, 103,10 € more.
  **Decision: `value_dates.choose` compares the two readings' total claims on the calculation date** (`compare`, the
  replays' `through`), the earlier dates on a tie; the figure given is the lower of the two readings' claims that day,
  never more than either, and each day's figures come from a replay through that day, so the reading used can change
  from one calculation date to the next (M3c-1, which posts, reads it per posting date: PROGRESS « Next »).
  `Replay.daily` and `first_over` are removed (nothing reads a past day's claim); `compare` refuses two readings of
  other dates or of other computability. The booking-date note is dated on the calculation date, both claims that day.
  The six goldens read at their booking dates keep their figures, their notes now dated on their `as_of` (each earlier
  figure that day hand-checked in its header); Hypothesis draws the calculation date (any day from our start to
  12-31) and checks the figure is the lower of both readings' that day, exactly; a DB test reads the new golden's file
  on 08-31 (booking dates) and 12-31 (value date). Questions 25 and 27, COMPLIANCE OQ-62, CALCULATION_RULES §2 and
  §6b, design §3.1, §18, §19 and the plan say the calculation date; PROGRESS « Decisions » records the change.
- **new:scale-test-asserts-every-valued-payment-read-earlier (low).** A file falls back to its booking dates on
  rounding alone (the verifier: 11 295,89 € against 11 295,88 € on 11-03), so the 50k test's `valued == allocated` was
  randomly red. It now counts the payments `payment_value_date` notes and those each `payment_booking_date` note counts
  (`valued + fallback == allocated`), each fallback note dated on its summary's day with the earlier date's claim the
  higher and none from our start; its docstring and docs/benchmarks/engine.md say so.
- **new:fallback-note-says-value-date-when-start-was-read (low).** The booking-date note's detail gains a fifth field,
  the payments the earlier reading counts from our servicing start (cause `start`): « count:earlier:booked:currency:
  starts ». The card says « à sa date de valeur » only when it is 0, « à la date de reprise du dossier, postérieure à sa
  date de valeur » when all are, « à leur date de valeur ou, si elle est postérieure, à la date de reprise du dossier »
  otherwise or when it cannot read the count (round 5's rows had none).
- **new:survivor-card-negative-claim-figures (low).** A vitest pins a file in credit's figures in the note
  (`1:-1200:-1300:EUR:0`); the verifier's mutant M-W4 (`/^\d+$/`) is killed.
- **new:e2e-header-says-value-date-always-lowers-charges (low).** The header of `file-calculation.spec.ts`'s value-date
  test now says the value date is used when, so read, the file claims no more on the calculation date; a guard
  (`test_no_text_states_round_5_s_comparison_on_every_day`) refuses round 5's every-day wording and « charges the lower
  » in the texts that state today's rule.

### M3b-1 follow-up review round 7 (2026-12-14)

One medium and three lows (the round-6 verifier's verdicts), all fixed, tests first, each mutant re-planted and killed;
nothing left open. No code change, no migration, no new SQL read. Plan §12, with the runs.

- **new:q27-refund-direction-inverted (medium):** PROGRESS question 27 (a) got the refund's direction wrong (round 6
  said the opposite): the booking dates leave less of the payment to refund (question 26's file: 7 989,87 € against
  8 667,95 € at the value date). Text corrected; guard `test_no_text_says_the_booking_dates_leave_more_to_refund`.
- **new:survivor-booking-note-currency (low):** the `payment_booking_date` note's currency is pinned for USD and CHF
  files (a unit test, and the verifier's USD file: « 1:16151:5384:USD:1 », hand-checked in exact fractions); V6 killed.
- **new:survivor-job-drops-moved-payments (low):** `jobs.engine._replay` tested with two payments counted earlier
  (two value-date notes; a booking-date note counting 2, both files hand-checked) and a DB test through the job; V15
  killed by both.
- **new:survivor-card-booked-figure-guard (low):** vitest details with an unreadable booking-date claim show no
  figures; C5 killed.

### M3b-1 follow-up review round 8 (2026-12-20)

One medium and one low (the round-7 verifier's verdicts), both fixed, tests first, each mutant re-planted and killed;
nothing left open. Texts and tests only: no engine, card or SQL change, no migration, no new SQL read. Plan §13, with the
runs.

- **new:usd-note-quoted-as-dollar-sign (medium):** PROGRESS (round 7) and a worker test's docstring quoted the USD
  file's booking-date note with « $US »; the card prints the file's ISO code (`money()` → `formatMoneyFr`: the euro
  sign, else the code): « 161,51 USD au lieu de 53,84 USD ». Both texts corrected; a vitest pins the USD note and a guard
  checks each quote with « au lieu de » in eight texts (PROGRESS, CALCULATION_RULES, COMPLIANCE, the design, ADR-0015,
  two worker tests, the E2E spec) against the card's own output (a quote read from its opening guillemet and a space
  to a space and the first closing guillemet; round 10 read one without inner spaces, round 11 an outer quote whole);
  in the plan, the currency only (« € » or three capitals).
- **new:pc-paid-before-due-date-wording (low):** the plan (§12) said P-C was « paid before F-C's due date either
  way », a test docstring « paid before its due date either way »; booked on that due date (2026-06-01), it is paid on
  it at the booking dates, before it only at its value date (05-29). Now « on or before »; a text guard and a pin of the fixture's two dates. No figure changes.

### M3b-1 follow-up review round 9 (2026-12-20)

Two lows (the round-8 verifier's verdicts), both fixed, tests first, each mutant re-planted and killed; nothing left
open. Tests and texts only: no engine, card or SQL change, no migration, no new SQL read. Plan §14, with the runs.

- **new:quote-guard-substring-passes-wrong-figure (low):** round 8's quote guard took a quote found anywhere in the
  card's words, so one that drops a leading digit or cuts a trailing one passed (`61,51 USD au lieu de 53,84 USD`); now
  each number of the card's text (a sign « - » or « − » or none, then digits and the whitespace, commas, points and
  slashes between them) ends before the quote starts, starts after it ends, or lies inside it, in both quote guards of
  `card.test.ts`; a vitest pins the matcher's cases.
- **new:round-8-guards-narrower-than-stated (low):** PROGRESS and round 8 above said the vitest checks every quote of
  the note's figures; it read only the quotes with « au lieu de » in eight texts (in the plan, the currency only). Both
  now say so, and a new vitest reads the amounts in the quotes of those texts and the plan: two decimals, then « € »
  or three capitals other than EUR, or whole euros in words as a legal text writes them (« 40 euros »); `161,51 $US` fails it
  (round 10 below: it read fewer currency forms than this said). The P-C text guard read « either way » only; it now
  also reads « in both readings », « in either reading » and « at both dates », after « F-C's », « its », « the » or
  « its invoice's », but for a match in a clause holding « said » (round 10 below: that let a statement through); a
  test pins its phrases.

### M3b-1 follow-up review round 10 (2026-12-21)

Two lows (the round-9 verifier's verdicts), both fixed, tests first, each mutant re-planted and killed; nothing left
open. Tests and texts only: no engine, card or SQL change, no migration, no new SQL read. Plan §15, with the runs.

- **new:amount-guard-misses-currency-forms (low):** round 9's amounts guard in `card.test.ts` did not read
  `161,51 US $`, `161,51 usd`, `161,51 Dollars`, `161,51 Euros`, `161,51 Eur` or `161,51 USD$`, took `161,51USD` and
  `161,51€` (`money()` prints a space before the unit), read `1 61,51 €` from its last digits, and no guard read a
  quote without inner spaces. Now the block's three guards (« the docs quote the card's own words ») read a quote with
  or without them (up to the first closing guillemet; round 11 below: an outer quote whole); a figure is a whole run
  of digits with its sign (« - » or « − ») and the single spaces, commas, points and slashes between them; its
  currency, after one space or none, is any word holding a currency sign, « US $ », « $ US », a word ending in euro(s)
  or dollar(s) in any case, three capitals, or an ISO 4217 code in any case; each amount so read must be written with
  one space, two decimals and « € » or a capitalised ISO code other than EUR, or as whole « euros »; a currency so read
  before a figure is refused (round 11 below: a « + » or « ± » sign, a currency in the next word). A vitest pins 26
  forms refused and 11 accepted.
- **new:pc-guard-said-exemption-admits-statement (low):** round 9's P-C text guard let through any match whose clause
  held « said », so a text stating the claim beside a « said » (« as round 7 rightly said, » before it) passed. A match
  now passes only right after « said », « that » or not, then « P-C is » or « a payment (P-C) is » (round 8's three
  reports; round 11 below: only inside a quote); a typographic apostrophe reads as « ' »; the guard also reads
  « under », « on », « for », « each », « every », « all », « of », « at both its dates », « both ways » and a
  parenthesis after the due date. A test pins 24 phrases (15 fail with round 9's guard; round 11 replaced it).

### M3b-1 follow-up review round 11 (2026-12-21)

Four lows (the round-10 verifier's verdicts), all fixed, tests first, each mutant re-planted and killed; nothing left
open. Tests and texts only: no engine, card or SQL change, no migration, no new SQL read. Plan §16, with the runs.

- **new:quote-reader-stops-at-nested-close (low):** round 10's quote pattern ended a quote at the first closing
  guillemet, so the rest of an outer quote was read by no guard (an outer quote holding « 40 euros », then
  `161,51 $US`, passed). `card.test.ts` now reads quotes with a scanner: an opening guillemet opens a quote, a closing one closes the last
  quote still open; an outer quote is read whole, its inner quotes as written, and each inner quote too; a text whose
  guillemets do not pair fails the block. Round 10's texts (PROGRESS, round 10 above, plan §15) now say a quote was
  read up to the first closing guillemet.
- **new:amount-guard-plus-sign-us-dollars-unpinned (low):** `+161,51 USD`, `USD +161,51` and `161,51 US dollars`
  passed. A figure's sign is now « - », « − », « + » or « ± », and only the first two (or none) are printed; a figure's
  currency is the word after it or, if that word is not a currency, the next one (`US dollars`; `US $` is read so, and
  is no longer a word of its own); a currency before a figure is read without round 10's condition that no letter or
  currency sign stand before it. M13 (`1200 euros`) and M14 (`€ −161,51`) are pinned. Round 9 above, its PROGRESS entry
  and plan §14 said « an ISO code », §13 said so of round 8, where those rounds read three capitals; round 8 above and
  its PROGRESS entry did not say what round 8 read as a quote; corrected.
- **new:pc-guard-report-then-endorsement-passes (low):** round 10 passed a match right after « said [that] P-C is »
  whatever followed it (`…, and that holds`), and read its words in their own case only (« Paid before » passed). Now
  a match passes only inside a « … » quote, and the pattern is read case aside. Round 8's three reports (PROGRESS, round 8 above, plan §13) now
  quote the old words verbatim: §12 « paid before F-C's due date either way », the docstring « paid before its due
  date either way ».
- **new:pc-guard-branches-unpinned (low):** « for », « every », « all », « their » and « ways » were read but never
  pinned. Each alternative of the P-C pattern is now pinned by a phrase it reads, each group by one it does not (39
  phrases); the quote rule by 12; the quote spans by one test.
- **The guards, made exact (orchestrator's convergence note):** the readers of the two blocks (`quotes`, `saysWhole`,
  the amount reader and its printed form, round 8's currency check; the P-C pattern, its quote rule) are pinned in
  table tests, phrases read and phrases not read; the comments say what each reads; the test names that said more are
  renamed (plan §16). Mutants on the final guard code: 114 in `card.test.ts` and 56 in the P-C guard, all killed but
  ten: nine equivalent (plan §16 says why) and « US $ » put back, which round 11 took for equivalent (round 12 below).

### M3b-1 follow-up review round 12 (2026-12-27)

Three lows (the round-11 verifier's verdicts), all fixed; nothing left open. Tests and texts only: no engine, card, SQL
or guard code changed, no migration, no new SQL read. Plan §17, with the runs.

- **new:us-dollar-alternative-not-equivalent (low):** round 11 called the mutant that puts « US $ » back as one word
  equivalent. It is not: `161,51 en US $` passes the guard (its third word is not read) and is refused with « US $ »
  put back. The phrase is pinned as passed, which kills the mutant; the comment says that no third word is read; round
  11's counts are corrected (110 killed and 4 equivalent in `card.test.ts`, nine equivalent in all).
- **new:round-11-counts-wrong (low):** the P-C table holds 39 phrases, not 40; round 11's vitest tables fail 16 rows
  with round 10's guard code, not 14. Corrected here, in plan §16, in PROGRESS and in the commit message.
- **new:reader-tables-claim-more-than-pinned (low):** round 11 said its tables pin every branch of the readers; 23 of
  the verifier's 26 mutants passed them. The texts now say that the rows pin what they hold, the tables are renamed, two
  descriptions are made exact (a figure cut at a separator after its currency; the space between a figure and its
  currency), and rows are added until the verifier's mutants fail and, of a sweep of single changes to each pattern,
  all but those for which a bounded search found no text read otherwise (plan §17 gives the counts and the bounds).
- **Found by this round's E2E run, not by the verifier:** the spec of the payment valued before its booking opened the
  file once the payment was matched, not allocated, and could read the figures from before the payment. It waits for
  the allocation now, its assertions unchanged (plan §17). No page changed.

### M3b-1 follow-up review round 13 (2026-12-27)

One low (the round-12 verifier's verdict), fixed; nothing left open. Tests and texts only: no engine, card, SQL or
guard code changed, no migration, no new SQL read. Plan §18, with the runs.

- **new:guard-tables-logic-mutants-unpinned (low):** round 12 changed the guards' patterns only; 17 changes to the
  code around them passed its tables (one match read out of several, a kind of figure or of word left out, only the
  first typographic apostrophe of a text replaced). The guards read every phrase of the finding rightly. Each is now a
  row with the guards' verdict, and the comment « each amount read, the third too » says what its row pins: the last
  of three amounts. So that the same gap does not come back phrase by phrase, four vitest tests take each figure with
  each word, each two words, each place of a list and each part of three texts, and two pytest tests each place of a
  match and of an apostrophe; the verdict expected comes from lists and from numbers marked by hand. All 17 changes
  are killed; of 4 117 single changes to the code around the patterns, round 12's tables killed 1 941, these 2 780.
  This round's search found no text on which the other 1 337 give another verdict; its verifier's wider search found
  texts on which six of them do (plan §18). All six are killed since (next block).

### M3b-1 follow-up: brought down from M3b-2, M3b-3 and M3b-4 (2026-12-28)

The reviews of the later slices, and this one's round-13 verifier, found defects that are on this branch too, because
their text or code is here. Each is fixed here, at its root, before the slices are stacked. Plan §19 has the tests, the
mutants and the runs. One migration, `20261209090200`.

- **The day of a payment a file hors calcul does not impute** (medium; found in M3b-4's review round 10). The card said
  « postérieur à la date hors calcul » of a payment made that very day, and gave our servicing start as the day of a
  payment made before it. The facts now carry a bank payment's booking and value dates (`CashEvent.booking`, `value`,
  `days()`); the note `allocation_outside_engine` is dated on the earlier and its detail is
  `<hors calcul from>:<counted from>:<kind>:<id>`: « paiement du 05/08/2025, que le calcul date du 20/08/2025 : non
  imputé par le calcul (dossier hors calcul depuis le 15/08/2025). » A credit note applied is « avoir appliqué le […] ».
  A row written before holds the id alone and reads « paiement que le calcul date du […] : non imputé par le calcul
  (dossier hors calcul). » until the file's next calculation. The two dates enter the inputs hash of every file with a
  payment; hashes are stored, never compared (`engine/plan.py`), so nothing is posted or recalculated for that.
- **The same payment is no longer said « retenu à sa date de valeur »** (medium; found on joining the parts). The
  value-date note was written for every payment its value date moves, those the file's « hors calcul » leaves out
  included, beside « non imputé par le calcul ». `value_dates.choose` now notes, and counts in the booking-date note,
  only the payments that the reading used imputes.
- **What is claimed before our servicing start, on the client page** (medium; found in M3b-2's review rounds 10 and 13).
  « Accessoires réclamés » described the days before our start for every kind of claim, whatever the mandate claims and
  whatever a pack computes. It now names, for each kind of invoice, only the claimed components that kind's pack
  computes (here the B2B pack: the late penalties and the €40), and says « seuls les montants déclarés par le cédant »
  of everything else. It says that a version's choice concerns the files taken over while it is in force. The form's
  « Oui » reads « Oui : les accessoires réclamés que le barème du dossier calcule », with a help text. The components
  are held to the committed packs by a fixture that the worker's tests write (`pack-components.fixture.json`).
- **The same days on the file's card** (medium; found in M3b-2's review rounds 10 and 11). Each version's line said
  « avant la reprise, depuis leur point de départ légal », of the versions that do not decide those days too, and of
  components the pack never computes. « Conditions » now says those days once, « Avant la date de reprise ([…]) : […] »,
  as `rules.claims` reads them: the version in force at our servicing start, less the waivers from origin that reach it,
  less what the seller already billed; otherwise « seuls les montants déclarés par le cédant » with the reason.
  Thirty-eight written cases are held to the loader and the engine on one side and to the card on the other.
- **The summary job's read of its log** (medium; found in M3b-2's review round 2). Analysed empty while its deleted
  marks' pages are still there, the log looked one row long to the planner, which read it whole through its stamp: 40 004
  entries for a servicer with four marks. Migration `20261209090200`: `private.engine_summary_dirty_chunk` runs without
  sorts, and the files' index carries the stamp, so the read is keyed whatever the statistics. pgTAP `053c`.
- **Two gaps in the text guards' tests** (low; this branch's round-13 verifier): a currency before a figure is now read
  at each place of a list; a decimal cut after « ,00 » and « IDR » written with a dotless i are rows. They kill the six
  changes of the block above.
- **A stream that ends at a missing rate** (low; found while reviewing the later slices). No test failed when penalties
  resumed after a semester without a rate once a later one was loaded. The engine did it right; two tests now hold it,
  for a missing rate and for a missing input.
- **Tests that failed on a loaded machine** (low; `046c` seen in M3b-2 and M3b-3, the others in the slices' full runs).
  A test never proves speed by the time elapsed where a count will do: `037` counts the probe's calls and the rows read,
  the repayment requests' reads the pages too, the scale guards of the client's statement (CSV and PDF) and of the
  commission their own CPU time. An event meant to fall after a run's K is dated from the clock
  (`pg_temp.after_clock()`, `046b` and `046c`), never from the transaction's start. The reads tests make the worker's
  calls without the API's 8 s limit, which the worker does not have (`_as_worker`). `046c` failing on M3b-3 on
  2026-12-27 was this same defect: that branch does not have the fix.
- **Pages opened between two steps of the worker** (medium; the E2E races of the later slices are what a user meets).
  The payment's page stayed on « Sans dossier » if opened before the matching; a file opened between a payment's matching
  and its allocation showed the figures from before it under « Calcul à jour »; « Débits et retours » never reloaded.
  The payment, file and debits pages now reload themselves every two seconds, for five minutes at most (one minute for a
  file waiting only for a direct payment), only while a step is pending (`lib/payments/pending.ts`, the jobs' own
  conditions); « À traiter » follows the allocation too. Meanwhile the card says « Recalcul en cours… »
  and « Calcul indicatif au […] », never « Calcul à jour » nor « Solde dû »; a provisional, blocked or « hors calcul »
  status stays, with « Recalcul en cours… » beside it. `worker-steps.spec.ts` holds the worker before each step and
  shows it; four other specs wait for the worker's next state before they read it, their assertions unchanged.

The verifier of this block found five more (2026-12-28; plan §20). The first two were settled in M3b-2's review rounds 7
to 9 and are brought down as built there: the engine, the loader, the card and the client page. No migration.

- **A waiver from origin missed the versions dated after the first** (medium;
  new:waiver-from-origin-misses-later-dated-versions). `public.set_claim_policy` dates it from its scope's first version
  and the engine lowered only the versions sorted before it, so a version from a later day kept claiming: 10 814,56 €
  instead of 10 000,00 € of a file whose mandate had waived everything. It now lowers every version recorded before it,
  whatever its day (`rules.waived_by`; `ClaimPolicy.scope`, which the loader keeps); the card and the client page say
  what it removed, and every version to come.
- **A waiver from origin could raise a claim** (medium;
  new:waiver-from-origin-pre-cutoff-raises-days-before-start). Read as a version of its own, its « depuis leur point de
  départ légal » replaced the earlier version's « depuis notre reprise »: 10 711,37 € became 11 313,88 €. It is no
  longer a version: never in force, it only lowers.
- **Five changes of the card's words before our start passed the tests** (low; new:before-start-words-mutants-survive):
  ten cases more in `before-start.fixture.json`, one of a waiver dated on the first version's own day, and one test of
  the seller's billing. They kill the five.
- **« À traiter » following the allocation had no test** (low; new:a-traiter-follows-allocation-untested):
  `worker-steps.spec.ts` opens it before the matching and its tab « Rapprochés » before the allocation, on a desktop and
  a phone; without `awaitsAllocation` in the page's condition it fails.
- **The benchmark gave the statement import a guard it does not have** (low;
  new:benchmark-says-import-guard-on-cpu-time): the guards on CPU time are the client statement's (CSV and PDF) and the
  commission's; the import's still bounds the time elapsed (240 s). Corrected there and in the two texts that said « the
  statement's ».

Its second round found two more (2026-12-28; plan §21). No migration.

- **A portfolio's waiver from origin was dropped for a file with its own earlier version** (medium;
  new:portfolio-waiver-from-origin-dropped-when-the-file-has-its-own-earlier-version). The loader and the card kept a
  broader scope's rows strictly before the file's own first day, its waivers too, so the mandate's version governing the
  file's days before that day kept claiming what the portfolio had waived: 10 106,76 € instead of 10 000,00 €. A waiver
  from origin is now kept whatever its day (`engine_db._policies`, `claimPolicyChain`), and `facts.check` compares the
  day and number of versions only, since the file's waiver and its portfolio's may share both. An exact property on the
  loader itself, and the same check on the card, hold what is claimed each day to design §5.2 on any scopes.
- **Comments named functions of M3b-2 absent here** (low; new:claim-policy-comments-name-functions-absent-on-this-branch):
  `claim-policy.ts` and the loader's tests name the card and `beforeStartWords`.

Its third round found two more, both in tests (2026-12-28; plan §22). No product code, no migration.

- **No test checked the clauses of a line that cites two waivers from origin** (low;
  new:before-start-clause-of-a-broader-or-second-waiver-untested). A card that dropped the clause of a second waiver, of a
  broader scope's or of one dated after the version passed every test. Three cases more in `before-start.fixture.json`
  (29) and a test of the client page: every waiver that made a removal is cited, for the days before our start and for a
  component.
- **`test_the_allocation_lines_check_reads_per_line` failed at random** (low;
  new:allocation-lines-read-test-fails-at-random; on `main` too). It bounded the rows read on ledger tables whose
  statistics were whatever autovacuum had last left. It now posts for 600 files, not 60, and analyses the two tables
  itself. Either change alone still fails in some states.

Its fourth round found three more, in tests and texts, and its runs two more of the same kind (2026-12-28; plan §23). No
product code, no migration.

- **No test read a policy line of the file's card, or a line of the client page as rendered, that cites several waivers**
  (low; new:file-card-lines-citing-several-waivers-still-untested). The code cites them all. The third round held only the
  days before our start and the client page's words. Every line that prints the clauses of waivers from origin now has a case
  with several: the policy in force and the one to come, on the card and on the client page as rendered, and the days
  before our start. Three more cases in `before-start.fixture.json` (32) have a waiver of a component the pack does not
  compute: it is cited when nothing is left to claim, never for another component.
- **Two sentences said the wrong index** (low; new:dead-pages-reads-said-to-go-through-the-primary-key): the reads of the
  third round's test go through indexes that do not start from the item, not through the primary key. Corrected in the
  test and in plan §22.
- **`test_the_servicers_lines_are_read_by_their_kinds_whatever_the_correlation` failed at random** on a used, analysed
  database (low; new:close-out-kinds-read-test-fails-on-a-used-analysed-database; on `main` too). It counted what planning
  reads: Postgres looks up the lowest and highest paying account in `bank_transfer_account_amount_idx`, through the rows
  that rolled-back tests left there. The test now counts what the executed plans read (`explain_helpers.rows_read`), for
  each of its bounds. The nightly's own reads were right.
- **The allocation lines' test could still fail, for that same reason** (low; found by this round's runs): the third
  round's fix made it rare, not impossible. Every test of its file now counts what the executed plans read.
- **`test_tape_facts_are_read_per_staged_fact` could fail on a fresh database** (low; found by this round's runs; on
  `main` too): 900 rows of `account` for a bound of 890. The test had updated its files, so each lookup by key returned
  two versions, and Postgres may read the batch's files by two indexes. The files are now written with their batch, and
  the bound goes from 890 to 530.

Its fifth round found two more, one in tests and one in this text (2026-12-28; plan §24). No product code, no migration.

- **No test of the file's card as rendered had a waiver of each kind together** (low;
  new:clauses-of-the-two-kinds-of-removal-can-be-mixed-untested). A waiver from origin removes a component, or only the
  days before our start, and each removal cites the waivers that made it. The code does so. Of 32 changes planted in what
  prints them (the two lists mixed, one version given what the waivers did to another), 24 passed every test; none does
  now. Six more cases in `before-start.fixture.json` (38). On both pages, a waiver that reaches the version in force and
  not the one to come, and a new test of four versions that waivers lower differently: each is said to come as it is
  said once in force.
- **The fourth round's first line read as a defect of the two pages** (low;
  new:adr-fourth-round-says-the-pages-could-cite-one-waiver-of-several). They cited every waiver; only the tests were
  missing. Corrected above.

Its sixth round found one more, in a test (2026-12-28; plan §25). No product code, no migration.

- **No test of the client page as rendered read the lines of two versions that differ on the days before our start**
  (low; new:client-page-pre-cutoff-of-another-version-untested). The page prints each version's own choice. In the fifth
  round's test none of the four versions claimed those days once the waivers applied, so a page that gave one version the
  choice of another passed every test. The last of the four now claims them.

Its seventh round found one more, in this text (2026-12-28; plan §26). No product code, no migration.

- **The sixth round said that no test had two versions that differ on those days** (low;
  new:sixth-round-docs-say-no-test-read-two-versions-that-differ-on-the-days). A test of the client page's words
  (`accessories.test.ts`) read such versions; only the page as rendered had no such test. The first lines of the third,
  fourth and fifth rounds said as much too widely: tests had those cases, without reading the clauses, the lines or the
  card as printed. All four are corrected above.

## Decision — B2C pack (M3b-2)

Plan `docs/design/m3b-2-plan.md` (its §1 the reading table, every text read on LibreJustice on 2026-12-12). Two
migrations: `20261210080000_rule_pack_b2c_invoice_consumer_b2c_20161001_r1.sql` (`make rule-packs`; `20261209090100`
until review round 2) and `20261210090000_calc_card_limitation.sql` (review round 2's third, the job's chunk read, is
M3b-1's code: the follow-up holds it since 2026-12-28, `20261209090200_engine_dirty_chunk_keyed.sql`).

### The committed pack: `b2c_invoice.consumer_b2c` 2016-10-01 r1 — TO VALIDATE

No `rule_pack_validation` row, `SIGNOFF.yaml` unsigned: every figure is « Calcul indicatif — barème à valider ».

- **Applies by accrual day**, from the first late day 2016-10-01 (`coverage.first_late_day_from`), `transitional_ref:
  ord_2016_131_art_9`. A civil tape gives a B2C file no contract date, so `contract_date` would block every file; the
  old law art. 9 keeps for earlier contracts starts legal interest at the same act (C. civ. 1153 al. 3 « Ils ne sont dus
  que du jour de la sommation de payer, ou d'un autre acte équivalent […] », 1139 in their versions to 2016-09-30), at
  the same legal rate (founder question 1).
- **Legal interest from the notice's receipt**: one stream `legal_interest` on the invoices' principal, `start:
  {event: formal_notice, date: received_on, requires_evidence: true}` (C. civ. 1231-6 « […] à compter de la mise en
  demeure. », 1344), the legal rate of the creditor's category per semester (CMF L313-2 al. 2, cited since review
  round 1), D1/D2 conventions. The engine's rules are M3a-4's: a notice counts recorded with its document (never the
  tape's), received after the invoice's due date (OQ-102), from the day after. C. civ. 1344's contract route (« […] si
  le contrat le prévoit, par la seule exigibilité de l'obligation. ») is not used for a consumer (OQ-3).
- **Stop at a surendettement admissibility** (C. conso L722-14, both versions read: word for word the same from « Les
  créances figurant » to « L. 733-1, »).
- **No €40** (`charges: []`: C. com. L441-10 II binds « Tout professionnel »; `flat_indemnity_regime` already refuses
  it outside B2B), **no capitalisation**, interest first (C. civ. 1343-1), `pre_cutoff` as B2B (founder question 3).
- **Two indicative prescriptions** (back office; nothing displays them yet, M3-06's alerts will): two years (C. conso
  L218-2) from the earlier of the invoice's **issue** and due dates — the law's start is « la date de la connaissance
  des faits qui permet au professionnel d'exercer son action, laquelle peut être caractérisée par l'achèvement des
  travaux ou l'exécution des prestations » (Cass. 1re civ. 19 mai 2021, 20-12.520, pt 7; in that very case the court
  kept the invoice's issue date, pt 11), which the file does not hold; if an invoice is issued once the services are
  performed, its issue date is the latest known bound of that start — whether it is, is new **OQ-104**'s question, « à
  vérifier » (founder question 2: design §7.3 and §12 said the due date, 10/02/2028 for example 4; the pack gives
  10/01/2028) — interrupted by an acknowledgement or a court claim (C. civ. 2240, 2241, 2231, 2242); and one year from
  the due date for the sums due for an operator's electronic communications services (C. postes et comm. électr. L34-2
  al. 2; Cass. 2e civ. 14 mai 2009, on Orange's invoices to a user, Mme X..., under C. civ. 2244 in its version then in
  force: a registered letter does not interrupt the year), interrupted only by a court claim (OQ-105, as the B2B pack).
  Example 4: 10/02/2027 beside 10/01/2028.
- **Hors calcul**: a judgment (C. civ. 1231-7).

### Validators (each with its named error and a failing fixture)

- `consumer_notice_start` (rule 10): a `consumer_b2c` interest stream starts at `{event: formal_notice, date:
  received_on, requires_evidence: true}` — never the due date (OQ-3), the sending date or without evidence.
- `admissibility_stop_missing` (rule 6): every stream of a consumer debtor's pack (`CONSUMER_DEBTORS`: consumer credit
  too, founder question 5; its fixture complies) stops at `surendettement_admissible`, by `stop` or `until`.
- `statutory_constant` (rule 7) for B2C: `P2Y` citing C. conso L218-2 from `item.issue_date` and/or `item.due_date`;
  `P1Y` citing L34-2 from `[item.due_date]`; no other period. Review round 1: the rate `{index: legal_rate, category:
  creditor, per: semester}` only; no line declared a forclusion (B2B too); L34-2's year interrupted by a court claim
  only and restarted after nothing (B2B too); a text cited by its URL's end; an anchor that is not a name refused by
  name, never a crash.
- Schema: `limitationAnchor` gains `item.issue_date`.

### Engine

- **A tape fact never interrupts or restarts a prescription (brief B8)**: `limitation.dates` counts only facts recorded
  with their document (`source != 'tape'`). A line's start is the pack's anchor: the `acceleration` anchor
  (`replay._limitation`) reads the tape's acceleration too, an earlier or the only start, so an earlier date (review
  round 1, ENG-2: pinned by a test; whether tape events are read at all is M3b-4's).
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
  components, the items it concerns named together before it (« F-1, F-2 : accessoire non réclamé selon le mandat. »);
  `calc-cards.tsx` renders only it.
- **The wiring is tested on both sides**: `worker/tests/test_card_wiring.py` derives every code the loader, the replay
  and the summary can write and requires its French case in `card.ts`, compares `card.ts`'s interest components with
  the engine's, and commits the summary's rows as `apps/web/src/lib/calc/summary-rows.fixture.json` (as built: eleven
  golden cases and one blocked variant; review round 1: twelve golden cases and two blocked variants, one with two
  reasons), which `card.test.ts` renders (no code, every item by its reference, each sentence once). As built, a
  mutant in `calc-cards.tsx`'s lists survived (nothing rendered the page): review round 1 added
  `calc-cards.test.ts`, which renders the cards (UI-5).
- `public.account_calc_card`'s `pack` gains `limitation` (`private.rule_pack_limitation_lines`: kind, period,
  interrupted_by, scope_fr, the titles of its basis else its first reference, the OQs its references' notes name);
  `limitationEffect` words an acknowledgement's and a court claim's effect from those lines (C. civ. 2240, 2231; 2241,
  2242). The B2B texts come out word for word as before; the worker's DB test compares the card's lines of a B2C file
  with the vitest's fixture (`pack-limitation.fixture.json`), pgTAP both packs'.
- B2C effects: the notice « Intérêts au taux légal (C. civ. 1231-6) : à partir du lendemain de la réception, pour les
  factures échues avant elle (question ouverte OQ-102). » (review round 1: from the claim policy and the servicing
  start; review round 2: day by day, as `rules.claims` claims, below); an acceleration has none on an invoice; a judge's delay leaves legal interest at the base rate counted
  (OQ-59's default; review round 1: C. civ. 1343-5 al. 4 quoted and « à vérifier »).
- B3: the invoice packs read no pending money; review round 1 (LAW-8): « Solde et calcul » says so on a `b2b_invoice.*`
  or `b2c_invoice.*` file.

### M3b-2 « B2C pack » review round 1 (2026-12-12)

Twenty-six finding ids in twenty-three entries (seven medium, sixteen low), each fixed at its root with a test seen
failing on `c9429fc` (or a guard) and its mutant re-planted and killed; none left open (OQ-104 and OQ-59 stay counsel's
questions, their defaults built and « à vérifier »). One line per finding. Hand-checked: LAW-1's figures are example 4's
lines at the consumer creditor's rates (480 × 6,67 % × 102/365 = 8,947… → 8,95; 480 × 6,84 % × 91/365 = 8,185… →
8,19: 497,14 €) and at ECB + 10 fixed at each semester's start (12,15 %: 16,297… → 16,30; 12,40 %: 14,839… → 14,84:
511,14 €).

- **LAW-1 (medium)**: no check of the B2C rate — a pack at the consumer creditor's rate (497,14 € for example 4) or at
  ECB + 10 (511,14 €) loaded beside the committed 486,80 €. `statutory_constant` refuses any rate but `{index:
  legal_rate, category: creditor, per: semester}` (C. civ. 1231-6 « l'intérêt au taux légal »; CMF L313-2 al. 2, new
  reference `cmf_l313_2`, cited by the stream); fixtures `r07_b2c_rate_consumer_creditor`, `r07_b2c_rate_ecb_plus_10`.
  The engine's six-decimal block (`test_a_rate_beyond_six_decimals_is_blocked`) crafted a B2C multiplier, now refused at
  load: it runs on the professional loan's legal-rate fallback and asserts the B2C refusal.
- **LAW-2 (medium)**: Cass. 1re civ. 19 mai 2021 was described as starting L218-2 « at the performance »; pt 7 starts it
  at the knowledge of the facts, which the performance « peut » characterise, and the court kept the invoice's date in
  that case (pt 11). Reworded in the pack's notes (migration regenerated), this ADR, COMPLIANCE INT-14 and OQ-104,
  CALCULATION_RULES §3.4 and example 4, the plan, design §7.3, DOMAIN, `packs.py` and the golden headers; the 2009
  decision described as it states (Orange's invoices to a user, under 2244 then in force).
- **LAW-3 / UI-3 (medium)**: the judge's delay on a B2C file paraphrased C. civ. 1343-5 al. 4 (« ne suspend que »). The
  form now quotes al. 4 and says legal interest is not treated as one of its « majorations », « à vérifier » (OQ-59).
- **LAW-4 / UI-2 (medium)**: the notice's effect ignored the claim policy and the servicing start. Not claimed → « rien
  n'est calculé »; received before our start without `pre_cutoff: from_legal_start` → from our start (oracles: goldens
  `pack-notice-before-cutoff` and `.not-claimed`).
- **LAW-5 / UI-8 (low)**: quotes cut with a bare ellipsis now cut with « […] » (pack, migration, plan, docs, validators, comments); guard
  `test_no_quote_of_the_slice_is_cut_with_an_ellipsis`.
- **LAW-6 (low)**: a B2C (or B2B) line declared a forclusion escaped the period checks; refused (`statutory_constant`;
  `r07_b2c_forclusion`, `r07_b2b_forclusion`).
- **LAW-7 (low)**: the admissibility stop must cite C. conso L722-14 (`r06_b2c_admissibility_stop_citing_another_text`).
- **LAW-8 (low)**: the card now says the invoice packs read no money pending (« Solde et calcul »).
- **LAW-9 (low)**: the slice is ROADMAP M3-09, not M3-08; the B2C status moved to the M3-09 row.
- **LAW-10 (low)**: L218-2's and the decision's notes say « à vérifier » (OQ-104), pinned by `test_b2c_pack`.
- **ENG-1 (medium)**: a notice without its receipt beside one received before the due date gave « reçue au plus tard
  le jour de l'échéance », telling ops no recorded notice can start the interest. `notice_without_receipt` now wins
  unless every notice has its receipt (golden `pack-notice-without-receipt-beside-an-early-one`).
- **ENG-2 (medium)**: the docs said tape facts never start a line; the `acceleration` anchor reads them. Texts
  corrected, behaviour pinned (`test_a_tape_acceleration_starts_the_same_line_as_a_recorded_one`).
- **ENG-3 (low)**: an unhashable anchor crashed `_b2c_prescription`; now named (`test_a_crafted_anchor_is_named_never_a_crash`).
- **ENG-4 (low)**: L34-2's year (B2B and B2C) is interrupted by a court claim only and restarts after nothing
  (Cass. 2e civ. 14 mai 2009); fixtures `r07_b2c_one_year_interrupted_by_an_acknowledgement` and
  `r07_b2b_one_year_interrupted_by_an_acknowledgement`, a restart refused on each real pack (`test_b2c_pack`,
  `test_b2b_pack`).
- **ENG-5 (low)**: `test_card_wiring` missed `RateBlock`'s codes (`owner_category_missing`, `rate_precision`); found now.
- **ENG-6 (low)**: « Left open » holds only legal questions; `term_false` (M3b-4) and the acceleration cause (M3b-3)
  are PROGRESS « next » items; the invoice packs' pending sentence is built (LAW-8).
- **UI-1 (medium)**: « Conditions » listed the CGV and the L441-10 floor on a B2C file; it now says they have no effect.
- **UI-4 (low)**: a judge's delay without its end said « au , »; now « à sa fin (à saisir) ».
- **UI-5 (low)**: the page's lists had no test; `calc-cards.test.ts` renders them (mutants on both sides killed), and
  the fixture has a row with two reasons.
- **UI-6 (low)**: `r07_b2c_l34_2_cited_at_the_end_of_its_url` pins the URL-end check (`…/l34-2-1` refused).
- **UI-7 (low)**: notice notes named legal interest and « la facture » on every component; worded by component now.
- **UI-9 (low)**: ROADMAP row, OQ-105's pointer, this ADR's case count and the plan's card words corrected (plan §11).
- **UI-10 (low)**: the screenshots showed the French form's dates as mm/dd/yyyy. Playwright runs in `fr-FR`,
  `Europe/Paris`, on the full Chromium build with `LANGUAGE=fr` (`locale` alone left the fields mm/dd/yyyy: Chromium
  draws them in its own language); `file-calculation-b2c.spec.ts` reads the receipt date's parts from the accessibility
  tree, « Jour », « Mois », « Année » (« Month », « Day », « Year » on `c9429fc` and with the locale alone).

### M3b-2 « B2C pack » review round 2 (2026-12-13)

Nine finding ids (two medium, seven low), each checked against the code and the texts first and fixed at its root: a
test seen failing on `181852c` (or, for a mutant that survived, the mutant re-planted and killed); none left open.
Hand-checked in exact fractions, the new golden cases' lines: 480 × 2,62 % × 72/365 = 905,472/365 = 2,48074… → 2,48
(`pack-claim-policy-stops`, 482,48 €); 480 × 2,62 % × 30/365 = 377,28/365 = 1,03364… → 1,03 and 480 × 2,75 % × 91/365
= 1 201,2/365 = 3,29095… → 3,29 (`pack-claim-policy-starts`, 484,32 €); 480 × 2,62 % × 122/365 = 1 534,272/365 =
4,20348… → 4,20, then 3,29 (`pack-claim-policy-at-start` and `pack-seller-included-before-start`, 487,49 €).

- **new:notice-effect-claim-policy-versions (medium)**: the fact form stated a consumer's notice from the claim policy
  in force today and the one at our start, while the engine claims day by day (`rules.claims`): under several versions
  it said « rien n'est calculé » where 2,48 € were counted, « à partir du lendemain de la réception » where the interest
  started on 01/06/2026 or at our start (the seller's billing). `card.ts` `claimRuns` now follows `rules.claims`: the
  loader's versions in (effective_from, version) order (`claimPolicyChain`), a waiver from origin lowering every
  earlier version, a day before our start reading the version in force at our start with its `from_legal_start`, the
  pack's `pre_cutoff` and its seller skip, a later day the version in force that day, every scheduled version read; the
  form states each run of days (« comptés du 21/03/2026 au 31/05/2026 ; non réclamés selon le mandat à partir du
  01/06/2026 »), its one-run texts unchanged. `public.account_calc_card`'s `pack` gains `pre_cutoff` (migration
  `20261210090000`, this slice's, edited in place: not merged); it already gave `waiver_scope`; the seller's billing
  is the file's terms' `seller_included`. The oracle is the engine: five new golden cases (`pack-claim-policy-stops`,
  `-starts`, `-waiver`, `-at-start`, `pack-seller-included-before-start`) beside three existing ones; `test_card_wiring`
  commits, for those eight, the form's inputs and the days the engine counts (`notice-effect.fixture.json`), and
  `card.test.ts` requires `claimRuns` to give those days and pins each text. Nine mutants killed (the version at our
  start, a waiver, the seller skip, the version of the day, the later runs, the pack's `pre_cutoff`, same-day versions,
  the terms' `seller_included`, a later version read before our start). CALCULATION_RULES §3.4's « Claimed days » row
  states the rule, its quote guarded by the vitest.
- **new:mutant-o5-policy-at-start (low)**: no test held two versions with a pre-start notice; `pack-claim-policy-at-start`
  (the version at our start without `from_legal_start`, a later one with it) now does, through the fixture.
- **new:mutant-o4-tape-receiptless (low)**: no case had a tape notice without its receipt beside an early recorded one;
  golden `pack-tape-notice-without-receipt-beside-an-early-one` expects `notice_before_due_date` (the tape's notice is
  no reason); mutant O4 (`rules.first_day` reading every notice for a missing receipt) killed.
- **LAW-5 / UI-8 (low, not fixed by round 1)**: COMPLIANCE INT-01 and INT-14 still cut their quotes with a bare
  ellipsis; now « […] ». The guard read OQ-104's row only; it reads every COMPLIANCE row the slice changes (INT-01,
  INT-14, OQ-104, OQ-105), each reverted cut seen failing it.
- **new:compliance-oq105-double-bracket (low)**: OQ-105's 2009 quote opened with a doubled bracket; now « […] »; the
  guard refuses a doubled bracket (`test_the_cut_guard_reads_a_bare_and_a_doubled_ellipsis`).
- **new:stale-counts-and-comment (low)**: PROGRESS's counts now come with the command that gives them (17 `pack-*`
  golden cases, 17 failing fixtures); `jobs/engine.py`'s `NOTICE_REASONS` comment states round 1's rule (every recorded
  notice; on or before the due date).
- **new:dirty-read-keyed-test-red-preexisting (medium; M3b-1's code)**: the job's chunk read
  (`private.engine_summary_dirty_chunk`) read every mark of the log for a servicer with 4 when autovacuum had analysed
  the log empty with its deleted marks' pages still there (relpages > 0, reltuples = 0: the planner takes it for one
  row): through the stamp, then a sort of the one row expected, 8.30 against 8.47 through (organization_id,
  account_id) (generic plan, PostgreSQL 17). The DBC-2 test passed or failed as the log's pages had been truncated or
  not (red on b0f1a49 and 181852c). Now (migration `20261210090100`, since
  2026-12-28 the follow-up's `20261209090200`) the function also runs with `enable_sort = off`
  (a read through the stamp must sort: never taken), and the files' index carries the stamp, (organization_id,
  account_id, stamp), the read's own order: an index-only scan with no sort, the chunk's marks and one entry more. The
  index alone did not do it (the planner still took the stamp, 8.30 against 8.41 for the index's read). The DBC-2
  test runs both empty states (deleted marks' pages left, vacuumed) and also counts index entries read; pgTAP 053c
  pins the index, the settings and the reads in the pages-left state (4 entries for 4 marks, 2,001 for the job's
  chunk of 2,000 of 40,000; 42,254 on the stack as built), each half of the fix alone failing it. The 50k nightly:
  26.8 s (budget 300 s; `docs/benchmarks/engine.md`, with the read's EXPLAIN).
- **new:migration-version-shared-with-amended-base (low)**: the pack's migration shared its version, 20261209090100,
  with the amended follow-up's `engine_payment_dates` (Supabase records an applied migration by its version); renamed
  `20261210080000_…` (its content unchanged; `make rule-packs` finds a version by its key line).
  `scripts/check-migration-order.sh` now compares versions, not names, and refuses two files of the tree with one
  version (`test_migration_order`: two tests seen failing first).

### M3b-2 « B2C pack » review round 3 (2026-12-13)

Two finding ids (both low), each checked against the code first and fixed at its root, none left open. Hand-checked in
exact fractions, the new golden cases' lines: 480 × 2,62 % × 122/365 = 191 784/45 625 = 4,20348… → 4,20 and 480 × 2,75 %
× 91/365 = 6 006/1 825 = 3,29095… → 3,29 (`pack-claim-policy-from-before-start` and
`notice-before-cutoff.pack-without-pre-cutoff`, 487,49 €); 480 × 2,75 % × 90/365 = 1 188/365 = 3,25479… → 3,25
(`pack-claim-policy-claims-again`, 483,25 €); `pack-claim-policy-waiver-before-start` counts nothing (480,00 €,
`not_claimed`).

- **new:claim-runs-mutants-survive (low)**: three mutants of `card.ts` `claimRuns` passed every test, each bringing back
  a wrong notice text (every fixture case had a version starting on our servicing start): our start dropped from the
  runs' breaks (M8), a waiver from origin applied to later versions too (M2), a day before our start read from the
  version's own components, not the waiver-lowered ones (M14). Three golden cases on the committed pack join
  `NOTICE_CASES` (`test_card_wiring`, `notice-effect.fixture.json`): `pack-claim-policy-from-before-start` (one version
  from 2026-01-01 without `from_legal_start`, start 2026-03-01, received 2026-02-20: counted from 01/03/2026),
  `pack-claim-policy-claims-again` (claims, a waiver from origin on 2026-06-01, claims again on 2026-09-01: counted
  from 01/09/2026) and `pack-claim-policy-waiver-before-start` (the version at our start claiming from the legal start,
  a waiver from origin on 2026-06-01: nothing). Each mutant re-planted on `26bf9bf`'s code passes its tests (40 of 40)
  and fails the new ones (« counts » and « words »); on the fixed code too. The code was right: no figure or text
  changes.
- **new:before-start-reason-without-pack-pre-cutoff (low)**: with no `pre_cutoff` on the pack, `claimRuns` gave
  `before_start`, worded « (le mandat ne les réclame pas avant elle) », though the engine counts nothing before our
  start whatever the mandate (replay `_stream` moves the stream's first day to our start; `rules.claims` refuses the
  day). No committed pack reaches it (both invoice packs declare `pre_cutoff`), but the schema makes it optional. The
  pack's reason is now its own run, `pack_start`, read first: « non comptés du 21/02/2026 au 28/02/2026, avant la date
  de reprise (ce barème ne les compte pas avant elle) ». Its oracle is golden `notice-before-cutoff.pack-without-pre-cutoff`
  on M3a-4's fixture pack (no `pre_cutoff`; the version at our start claims from the legal start), in
  `notice-effect.fixture.json`; `card.test.ts` pins the words, also with no version in force at our start and with one
  without `from_legal_start` (seen failing on `26bf9bf`: two tests); CALCULATION_RULES' « Claimed days » row states the
  rule, its quote guarded. Mutants killed: the old reason back, the pack checked after the version, the check removed.

### M3b-2 « B2C pack » review round 4 (2026-12-13)

Two finding ids (both low), each checked against the code first and fixed at its root, none left open. No figure or
text the product shows changes. Hand-checked in exact fractions, the new golden cases' lines: 480 × 2,62 % × 130/365 =
40 872/9 125 = 4,47912… → 4,48 and 480 × 2,75 % × 91/365 = 6 006/1 825 = 3,29095… → 3,29
(`pack-seller-included-other-before-start`, 487,77 €); 480 × 2,62 % × 72/365 = 113 184/45 625 = 2,48074… → 2,48
(`pack-claim-policy-waiver-from-date`, 482,48 €).

- **new:claim-runs-seller-and-from-date-mutants-survive (low)**: two mutants of `card.ts` `claimRuns` passed every
  test, each bringing back a wrong notice text: the seller's skip on any billing (V7, `seller_included.length > 0`:
  « déjà facturés par le cédant » where the seller billed only other components and the engine counts the days before
  our start) and a waiver from a date read as one from origin (V12, `waiver_scope === null`: « rien n'est calculé »
  where the engine counts until the waiver's first day; design §5.2: a waiver « depuis l'origine » is « the only
  retroactive instruction »). Two golden cases on the committed pack join `NOTICE_CASES` (`test_card_wiring`,
  `notice-effect.fixture.json`), their words pinned in `card.test.ts`: `pack-seller-included-other-before-start`
  (`seller_included: [late_penalty, statutory_indemnity]`, received 2026-02-20: « à partir du lendemain de la
  réception ») and `pack-claim-policy-waiver-from-date` (claims from 2026-03-01, nothing from 2026-06-01 with `waiver:
  from_date`, received 2026-03-20: « comptés du 21/03/2026 au 31/05/2026 ; non réclamés selon le mandat à partir du
  01/06/2026 »). Each mutant re-planted on `c6ed156` passes the card's and the page's vitest files (40 of 40; 48 of 48
  with `accessories.test.ts`, as review round 5 corrected); on the fixed tree it fails the new cases (« counts » and « words »: 2 of the 830 vitest tests). The code was right.
- **new:pre-cutoff-by-claim-policy-unread (low)**: `pre_cutoff.by_claim_policy` was a schema boolean that no reader
  reads (`rules.claims`, replay `_stream`, `card.ts`; `grep -rln by_claim_policy worker/src apps/web/src` finds the
  schema, `card.ts` (its type only), `card.test.ts` and the notice fixture): a pack declaring `false` loaded and still claimed the days before our start through the
  mandate, and design §8.5 gives `false` no meaning. Without inventing one, the schema now allows `true` only (`const`,
  as `base: cutoff_principal`), so a pack's `pre_cutoff` alone decides whether days before our start can count; failing
  fixture `r01_pre_cutoff_not_by_claim_policy` (`invalid_cases.yaml`, seen loading on `c6ed156`); the card's
  `PreCutoff` type says `true`. Both committed packs declare `true`: their compute hashes and migrations unchanged
  (`make rule-packs`). The card mutant that read the flag (V19, `!pack.pre_cutoff?.by_claim_policy`) is now equivalent
  on every pack the loader accepts.

### M3b-2 « B2C pack » review round 5 (2026-12-13)

Four finding ids (all low), each checked against the code first and fixed at its root, none left open. No figure or text
the product shows changes: the code was right, the tests did not pin it. Hand-checked in exact fractions: 480 × 2,62 % ×
122/365 = 191 784/45 625 = 4,20348… → 4,20 and 480 × 2,75 % × 91/365 = 6 006/1 825 = 3,29095… → 3,29
(`pack-claim-policy-changed-before-start`, 487,49 €; the day's own version would add 480 × 2,62 % × 13/365 =
20 436/45 625 = 0,44791… → 0,45); 480 × 2,62 % × 130/365 = 40 872/9 125 = 4,47912… → 4,48 and 3,29
(`seller-included-before-start.skip-false`, 487,77 €).

- **new:claim-runs-version-at-start-mutants-survive (low)**: a day before our start read from the version in force
  that day, not at our start (mutants A6 in `claimRuns`, E5 in `rules.claims`), passed every test: no case had two
  versions before our start with a receipt between them. Golden `pack-claim-policy-changed-before-start` (version 1 from
  2026-01-01 with `from_legal_start`, version 2 from 2026-02-15 without, start 2026-03-01, received 2026-02-01: counted
  from 01/03/2026; « non comptés du 02/02/2026 au 28/02/2026, avant la date de reprise (le mandat ne les réclame pas
  avant elle) ») joins `NOTICE_CASES` and the notice fixture, its words pinned in `card.test.ts`; a `rules.claims` unit
  test both ways round. E5 gives the golden case a line 2026-02-02→2026-02-15 (0,45 €) and fails 6 tests of
  `test_engine_rules`, `test_card_wiring`, `test_engine_golden` and `test_b2c_pack`; A6 passes the card's and the page's
  vitest files on `2013b2b` (40 of 40) and fails 2 of 41 on the fixed tree.
- **new:claim-policy-chain-same-day-scope-mutant-survives (low)**: `claimPolicyChain` kept a broader scope's version
  dated on the specific scope's first day under `<=` (mutant A14), unlike the loader (`engine_db._policies`, `r[5] <
  cutoff`): no test had one. A version number is per scope (`claim_policy_version_uq`), so a mandate's version 2 can
  start on a file's version 1's day. `card.test.ts` gains the case (`claimPolicyChain`, `claimPolicyInForce` and the
  notice effect: « à partir du lendemain de la réception », not « rien n'est calculé »); the loader's integration test
  `test_the_loader_drops_a_broader_version_from_the_file_s_first_day` has the same rows. A14 passes 40 of 40 on
  `2013b2b` and fails 1 of 41 on the fixed tree; the loader's `<=` fails the integration test.
- **new:engine-seller-skip-flag-mutant-survives (low)**: `rules.claims` skipping a component the seller billed whatever
  the pack's `skip_if_seller_included` (mutant E3) passed every test: no committed pack declares `false`, which the
  schema and design §8.5 allow. The golden harness gains a third pack source, `pack.from: variant`
  (`worker/tests/fixtures/rule_packs/variants/`, never signed, never in a migration), and its first variant: the
  committed B2C pack with `skip_if_seller_included: false` (`test_engine_golden` checks it differs by that line only).
  Golden `seller-included-before-start.skip-false` (the seller billed legal interest; counted from the day after the
  receipt) joins `NOTICE_CASES`, so the card's reading of the flag is tied to the engine's; a parametrised
  `rules.claims` test (true, false, absent). E3 moves the golden case's first line to 2026-03-01 (487,49 €) and fails 6
  tests, two each of `test_engine_rules`, `test_card_wiring` and `test_engine_golden`, none of `test_b2c_pack` (review
  round 6 corrected « 7 tests of the same four files »: the seventh of the unit suite is the VAT tripwire, which fails on
  every tree); the card's mirror A1, killed before only by a hand-written expectation, now fails the fixture's two cases
  too.
- **new:adr-round4-vitest-count (low)**: round 4 said each mutant passed « the card's and the page's vitest files (48
  of 48) »; those two files hold 40 tests on `c6ed156` (37 and 3), 48 only with `accessories.test.ts`. Re-planted on
  `c6ed156`, V7 and V12 each pass 40 of 40 (card and page) and 48 of 48 (with the accessories); round 4 and the commit
  message now say so. Round 3's « 40 of 40 » on `26bf9bf` is right (the same two files, 37 and 3 there too).
- **Found by the round's final runs (not a review finding; M2c-7d-3's pgTAP file)**: `046c_declarations_statement`
  failed its tests 16, 21 and 23 on a loaded machine (stack B, 1 624 s for the suite against about 860), and another
  agent's run on another branch failed the same three the same day. Each records an event « after the run's K » at
  `now() + 1 minute` (`pg_temp.evt(..., '-1 minute')`), but `now()` is the file's transaction start while K
  (`approved_at`, the postings) is `clock_timestamp()`: once the file has run a minute before it reaches a K, the event
  falls before K and the statement or the alert takes it in. Test-only fix at the root, no product code: a helper
  `pg_temp.after_clock()` records the three events a minute after the clock. Shown deterministically: with the file's
  transaction made 61 s old before its first test (`pg_sleep(61)`), the file as it was fails 16, 21 and 23 and the fixed
  one passes all 29.

### M3b-2 rebased on the M3b-1 follow-up's review round 5 (2026-12-13)

The follow-up moved from `b0f1a49` to `0e11669` during its review rounds 1 to 5 (the rebase's task named round 4's head
`b53d41d`, which round 5 superseded the same day; the slice sits on the follow-up's published head). Round 5 replaced
rounds 1 to 4's bounds on a payment read at its value date by a comparison: a file with a payment its value date counts
before its booking date is replayed twice and read at the earlier dates only if that claims no more on any day
(`value_dates.choose`), else at its booking dates with the note `payment_booking_date`. Nothing in this slice reads a
payment's date.

- **Conflicts, each resolved keeping both slices' intent.** `jobs/engine.py`: both imports (`value_dates`, `Facts`;
  `COMPONENTS`), the notice reasons' notes after the chosen reading's own (round 5 dropped the loader's notes).
  `card.ts`: the follow-up's two value-date notes (`payment_value_date` with its cause, `payment_booking_date` with both
  claims) in this slice's `noteSentence`, without the item lead (`noteText` and `cardLines` put a reference first; both
  notes are the file's, with no item). `card.test.ts`: the follow-up's four notes and this slice's two notice effects in
  the docs-quote guard. PROGRESS, this ADR and `docs/benchmarks/engine.md`: both, the follow-up's first. The value-date
  card's screenshots: re-taken on the rebased page.
- **Found by the rebase (low): the wiring test no longer saw the value-date notes.** `test_card_wiring` finds the codes
  the summary writes where they are born, a note's as a literal (`Note("x"`); round 5 names its two by constants
  (`Note(EARLIER_NOTE, …)`, `Note(BOOKED_NOTE, …)` in `value_dates`). `payment_value_date` failed the test's own list;
  `payment_booking_date` was not checked at all: with its case renamed in `card.ts` the test passed on the rebased tree.
  The scan now also reads a `*_NOTE = "x"` constant and the test names `payment_booking_date`; the same mutant fails it
  (« no French words in card.ts for ['payment_booking_date'] »). No product text changes.
- **Golden figures.** No B2C case of the slice carried a value date (`git grep -l value_date 95168cb --
  worker/tests/golden/b2c_invoice` lists none of its 35 cases, `SIGNOFF.yaml` apart: review round 7), so round 5's rule
  changes no B2C figure; the golden run gives 66 cases, 0 gaps. One case added on the committed pack,
  `pack-payment-value-date`: example 4's file with P-1, 200,00 € booked on 2026-06-15 and valued on 2026-06-05,
  hand-checked in exact fractions (minor units, half-up per line, the pack's accessories before principal). At the value
  date: 48000 × 262/10000 × 76/365 = 477 888/1 825 = 261,856… → 2,62; P-1 pays 2,62 and 197,38 of principal (282,62
  left); 28262 × 262/10000 × 26/365 = 24 065 093/456 250 = 52,745… → 0,53; 28262 × 275/10000 × 91/365 = 14 145 131/73 000
  = 193,768… → 1,94; total 285,09 €. At the booking date: 540 768/1 825 = 296,311… → 2,96; 7 413 552/228 125 = 32,497…
  → 0,32; 3 540 537/18 250 = 194,002… → 1,94; total 285,22 €. The earlier dates claim no more on any day, so they are
  used, with the note « payment_value_date ». The case joins the card's fixture rows (`summary-rows.fixture.json`) and
  `card.test.ts` pins its sentence on a consumer's row. On 2026-12-14 every B2C golden figure was checked again in exact
  fractions by a script independent of the engine (each expected line's days, its half-up amount from base × rate ×
  days / days of the year, each case's totals from its openings and allocations): 46 lines in 37 cases (round 6's
  included), none off; and the two readings of `pack-payment-value-date` were recomputed day by day from our start to
  its `as_of`: the earlier dates never claim more (285,09 € against 285,22 € on the last day).

### M3b-2 « B2C pack » review round 6 (2026-12-14)

The round-5 verifier's three open lows (on `95168cb`, before the rebase), each checked against the code first and fixed
on the rebased tree, none left open. No figure or text the product shows changes: the code was right, the tests and one
sentence of the docs were not. Hand-checked in exact fractions: 480 × 2,62 % × 11/365 = 17 292/45 625 = 0,37900… → 0,38
(the excess P11 would claim).

- **new:adr-round5-e3-count (low)**: round 5 said E3 « fails 7 tests of the same four files »; re-planted on `c3c60e6`
  it fails 6 (two each of `test_engine_rules`, `test_card_wiring`, `test_engine_golden`; none of `test_b2c_pack`), the
  unit suite's seventh being the VAT tripwire, which fails on every tree. Round 5's block and the commit message say so.
- **new:claim-policy-chain-scope-mutants-survive (low)**: four `claimPolicyChain` mutants (W1 the cutoff not lowered to
  a broader scope's first day, W2 the levels read 2, 0, 1, W12 the mandate at the portfolio's level, W13 the cutoff at
  the specific scope's last version) passed every vitest, and the loader's L3 (the same as W1) every integration test:
  no test had three scopes, or a portfolio beginning after the mandate. A hand-written fixture,
  `apps/web/src/lib/calc/claim-policy-chain.fixture.json`, holds four cases (rows of several scopes as
  `public.account_calc_card` gives them, the chain, the version in force on some days, the days counted from a notice):
  `card.test.ts` gives its rows to `claimPolicyChain`, `claimPolicyInForce`, `claimRuns` and the notice's words (e.g.
  « comptés du 02/02/2026 au 28/02/2026 ; non réclamés selon le mandat à partir du 01/03/2026 » for a portfolio whose
  first version, claiming nothing, comes after the mandate's); `test_engine_summary_integration` inserts the same rows
  through the database, checks the card's rows, the loader's chain and the days `rules.claims` counts on it. W1, W2,
  W12 and W13 pass the card's and the page's vitest files on `c3c60e6` (44 of 44) and each fails the new test now. L3
  passes the file's claim-policy integration tests as on `c3c60e6` and fails the new `nested-cutoffs` case; L1 (`<=`)
  fails it and round 5's test, L2 (the scopes read in ascending order) all six claim-policy tests, L4 (the cutoff at
  the specific scope's last version) the `first-version-cutoff` case.
  CALCULATION_RULES « Claimed days » now states the nested cutoff: « the mandate's before the portfolio's first day when
  the portfolio has versions before the file's, else before the file's ».
- **new:waiver-from-origin-every-earlier-version-mutants-survive (low)**: a waiver from origin lowering only the
  version just before it (P11 in `rules.claims`, W14 in `claimRuns`) passed every test: no case had the waiver as a
  third version. Golden `pack-claim-policy-waiver-third-version` on the committed pack (versions from 2026-01-01 and
  2026-02-01 claiming legal interest, a waiver from origin from 2026-03-01, our start 2026-01-01, received 2026-01-20:
  480,00 €, note `not_claimed`; P11 adds a line 2026-01-21→2026-02-01, 0,38 €) joins `NOTICE_CASES` and the notice
  fixture, its words pinned in `card.test.ts` (« Intérêts au taux légal non réclamés selon le mandat : la mise en
  demeure est enregistrée, rien n'est calculé. »); a `rules.claims` unit test has four versions (both earlier ones
  lowered, the waiver's own component kept, a later version not reached). P11 passed the worker suites and the golden
  run on `95168cb` (the round-5 verifier's runs) and now fails 6 tests and the golden run (1 gap); W14 passes the card's
  and the page's vitest files on `c3c60e6` (44 of 44) and now fails 2.

### M3b-2 « B2C pack » review round 7 (2026-12-14)

Five finding ids (one medium, four lows) on `65ae754`, each checked against the code first, all fixed, none left open.
The medium is pre-existing (`rules.claims` since M3a-4, `set_claim_policy` since M3a-3) and this slice's form and card
inherited it. Hand-checked in exact fractions: 48000 × 262/10000 × 150/365 = 37 728/73 = 516,82… → 5,17 and
48000 × 275/10000 × 91/365 = 24 024/73 = 329,09… → 3,29 (the 8,46 € the golden case lost); 48000 × 262/10000 × 61/365 =
383 568/1 825 = 210,17… → 2,10 (the DB case: 485,39 € on `65ae754`, 480,00 € now); 48000 × 262/10000 × 161/365 =
1 012 368/1 825 = 554,72… → 5,55 (the waiver keeping legal interest: 488,84 €).

- **new:waiver-from-origin-dated-at-first-version-misses-later-dated-versions (medium, fixed at the root)**:
  `public.set_claim_policy` dates a waiver from origin from its scope's first version, so a version 2 dated after
  version 1 sorted after the waiver and was never lowered: 488,46 € instead of 480,00 € (golden), 485,39 € through the
  database, the form « comptés à partir du 01/05/2026 » and the card showing version 2 in force claiming legal interest.
  A waiver from origin now lowers every version recorded before it in its scope (a lower version number, whatever its
  day) and the broader scopes' versions the file reads, never a version recorded after it nor a narrower scope's
  (`rules.waived_by`; `ClaimPolicy.scope`, set by the loader, version numbers being per scope; two versions of one scope
  with one number are refused, as `claim_policy_version_uq` refuses them). The form mirrors it (`claimPolicyApplied`, read
  by `claimRuns` and `claimPolicyInForce`), and « Conditions » shows the version in force as it applies, with what a
  waiver removed and the waiver's clause (« aucun (mandat, art. 4.3) ; non réclamés depuis l'origine (renonciation,
  mandat, art. 8) : intérêts au taux légal »). Tests seen failing on `65ae754`: golden
  `pack-claim-policy-waiver-dated-as-the-command` (the waiver dated 2026-01-01 as the command dates it), two
  `rules.claims` unit tests, the notice fixture's case and words, two new chain-fixture cases, `claimPolicyInForce` and
  the page's rendered line (vitest), the DB test recording the waiver through `set_claim_policy` (example 4's file:
  version 2's lines from 2026-05-01). The E2E `file-calculation-b2c.spec.ts` stores the waiver as the command does,
  after a version 2 from 2026-05-01: the interest drops to 0,00 € and « Conditions » shows the line above (screenshot
  `m3-b2c-file-waiver`). Mutants killed: the old sort-based lowering in the engine (6 worker tests and the golden run)
  and in the form (5 vitest tests), the scope ignored, the broader scopes inverted or not reached (engine and form),
  the in-force line read before the waivers.
- **new:claim-policy-chain-card-row-order-mutant-survives (low)**: V1 (the cutoff read from the scope's first row)
  passed because the chain fixture's rows were ascending while `public.account_calc_card` orders them `effective_from
  desc, version desc`. The fixture's rows are now in the card's order, `card.test.ts` checks that order, and the
  integration test compares the card's rows in order (no longer sorted); a new case,
  `versions-scheduled-out-of-order`, has a file whose version 1 is dated after its version 2. V1 now fails the chain
  test.
- **new:claim-runs-waiver-keeping-the-component-mutant-survives (low)**: golden
  `pack-claim-policy-waiver-keeps-legal-interest` (a waiver from origin still claiming legal interest, dated as the
  command dates it: 488,84 €, « à partir du lendemain de la réception ») joins `NOTICE_CASES` and the notice fixture, and
  `claimPolicyInForce` has the case; V3 (every component of the versions it reaches cleared) fails 3 vitest tests and
  its engine mirror (`sets[i].clear()`) 7 worker tests and the golden run.
- **new:loader-policies-mutants-survive (low)**: DB tests for each — a waiver from origin recorded through its command
  and the chain fixture's three waiver cases (L7, the waiver's scope dropped: version 2's days counted again; 4 of the
  14 integration tests selected, the claim policy's and example 4's, fail), another portfolio's policy of the same
  mandate (L8: read by the loader though the card does not list it; 1 fails), the fixture's rows inserted in the card's
  order, a file's later-dated version first (L9, the cutoff from the first row: the mandate's version 2 from 2026-03-15
  read; 2 fail). The loader also gives each version its scope (a mutant giving every version the file's scope fails
  8). Each mutant planted in a full copy of the fixed tree, the copy unmutated passing the 14.
- **new:adr-rebase-b2c-case-count (low)**: the rebase block now reads « none of its 35 cases, `SIGNOFF.yaml` apart »
  (`git ls-tree --name-only 95168cb worker/tests/golden/b2c_invoice/ | grep -vc SIGNOFF` gives 35).

Found while fixing, outside this round's findings (PROGRESS « Next »; not changed here): a waiver from origin whose own
`pre_cutoff` is `from_legal_start` after versions `from_servicing_start` counts days before our start that no earlier
version claimed (a probe: 488,84 € against 487,49 €; `set_claim_policy` checks only the components); and two versions
of one scope scheduled out of date order are read by date in the engine and the dossier's card but by version number on
the client's page (`policyState`).

### M3b-2 « B2C pack » review round 8 (2026-12-14, finished 2026-12-20)

Five finding ids (two medium, three lows) on `4e8e780`, each checked against the code first, all fixed, none left open.
Both mediums are pre-existing (`set_claim_policy` and the client's « Accessoires réclamés » since M3a-3, `rules.claims`
since M3a-4); this slice's form and card inherited them, and round 7 had recorded both in PROGRESS « Next ». No
migration. Hand-checked in exact fractions: 48000 × 262/10000 × 122/365 = 767 136/1 825 = 420,34… → 4,20 and 48000 ×
275/10000 × 91/365 = 24 024/73 = 329,09… → 3,29 (487,49 €); 48000 × 262/10000 × 161/365 = 1 012 368/1 825 = 554,72… →
5,55 (488,84 €, the days from the day after the receipt; also mutant M2's excess on the two-waiver case, with 3,29:
review round 9 corrected this line, which gave round 7's 5,17 — M2 keeps version 1 too, a waiver being no version of
its own).

- **new:waiver-from-origin-pre-cutoff-raises-days-before-start (medium, fixed at the root)**: a waiver from origin is
  stored from its scope's first day with a higher number, so it was the version in force at our start and
  `rules.claims` read its own `from_legal_start` for the days before it: 488,84 € instead of 487,49 € (the verifier's
  probe, through the database too), the form's `claimRuns` the same; and a version dated after the waiver's day kept
  its own `from_legal_start` though the waiver said `from_servicing_start` (the same figures). A waiver from origin is
  now no version of its own: it is never in force, so it never raises a day, and it lowers every version it reaches
  (`rules.waived_by`): a component stays only when every such waiver still claims it, the days before our start only
  when every such waiver says `from_legal_start` too (`rules.claims`; the form's `claimPolicyApplied`, moved to
  `apps/web/src/lib/calc/claim-policy.ts`, which `card.ts` re-exports and the client's page reads). `set_claim_policy`
  is unchanged: it accepts any `pre_cutoff`, which the reader never reads as raising. « Conditions » names a version
  whose days before our start a waiver removed (« avant la reprise, non réclamés depuis l'origine (renonciation, mandat,
  art. 8) ») and never shows a waiver as the version in force (`4e8e780` showed « aucun (mandat, art. 8, renonciation
  depuis l'origine) »; it now shows the version it lowers, with the waiver's clause). Tests seen failing on `4e8e780`:
  goldens `pack-claim-policy-waiver-never-raises-before-start` and `-lowers-before-start` (488,84 € each;
  `-keeps-before-start`, 488,84 €, passes on both trees), `rules.claims` unit tests (a waiver's `pre_cutoff` never
  raising, lowering a later-dated version and a broader scope's, sparing a narrower one's; a waiver claiming more than
  the version it reaches, dated before every version, or alone, claims nothing), two Hypothesis properties (a waiver as
  the command stores it, then any waiver from origin, never makes the file claim a component on any day it did not,
  through the loader's chain of scopes, whatever the seller skip; 300 examples each, our start drawn on or just after
  a version's day and each version claiming every component in half the draws: with uniform draws the first property
  found the verifier's example on `4e8e780` with 4 seeds of 6, now with each of 16 seeds and the CI profile; locally
  3000 examples with random seeds pass), the notice fixture's cases and
  words, two chain-fixture cases (the card's `claimRuns`, and through the database the loader and `rules.claims`), the
  vitest pre-cut-off test and a seeded search of 400 chains on the form, and the DB test recording the waiver through
  `set_claim_policy` in three shapes (never raises, lowers, keeps: 487,49 €, 487,49 €, 488,84 €, each equal to its
  golden case).
- **new:claim-policy-out-of-order-versions-client-page-vs-engine (medium, fixed at the root)**: one rule, by day: the
  version in force on a day is the one from the latest day on or before it (of two from one day, the higher number),
  as the engine, the loader, the dossier's card, the golden harness and this ADR's « Left open » (« claim-policy
  versions apply by day ») already read it. The client's page (`policyState`, « the latest recorded version whose start
  has come ») read it by number; it is now `claimPolicyInForce` on the mandate's rows, the same function as the card's,
  a waiver from origin lowering the versions it reaches there too. A version recorded after a scheduled one but dated
  before it does not cancel it (probe P-b: version 1 from 2027-06-01 in force from that day on both pages and in the
  engine; to cancel a scheduled version, record one from its day); founder question 7 (plan §10) asks whether the
  founder prefers recording order (neither always claims less). Both pages now list every version scheduled after today
  that will be in force (review round 9: of several from one day only the highest number, the only one ever in force)
  in the order they take over: `4e8e780` showed the first one only on the dossier's card and the highest-numbered one
  only on the client's page, so « À partir du 01/03/2027 : aucun » left version 1's legal interest from 01/06/2027
  unsaid. Tests: a vitest comparing the two pages on the same rows (the chain fixture's mandate cases, P-b and P-b2, on
  24 days each and on 300 seeded mandates); the chain fixture's P-b and P-b2 go through the database to the loader and
  `rules.claims`; the rendered « Conditions » with two scheduled versions; the client page's words of a lowered
  version; the B2B E2E (`file-calculation.spec.ts`) schedules two versions and checks both « À partir du » lines in
  their order (screenshot `m3-file-terms`, desktop and mobile).
- **new:claim-policy-two-waivers-mutants-survive (low)**: golden `pack-claim-policy-two-waivers` (two waivers from origin
  reach version 2, one still claiming legal interest: 480,00 €, `not_claimed`) joins `NOTICE_CASES` and the notice
  fixture; vitest cases P-e (version 2 claims nothing; only the clause of the waiver that removed something, « art.
  9 »), P-f (two waivers under one clause: « art. 8 » once) and one across scopes (the mandate's version lowered by the
  portfolio's and the file's waivers, both cited); a `rules.claims` test with the verifier's rows (the portfolio's
  waiver keeps legal interest, the file's late-payment penalties: the mandate's version claims neither) and the chain
  fixture's `two-waivers-across-scopes` through the database. Re-planted on the new code, M2 (`some` for `every`) fails
  4 vitest tests, M3 (the clauses' filter removed) 2, M4 (no dedupe) 1, and P3 (the last waiver only, `p.claimed &
  reaching[-1].claimed`) 3 worker tests (the unit test across scopes and the two « never raises any day » properties)
  and, through the database, the chain fixture's `two-waivers-across-scopes`.
- **new:loader-from-date-waiver-mutant-survives (low)**: the chain fixture's `waiver-from-a-date` (a waiver from a date
  is prospective: counted until its day) goes through the database, and the integration test compares each loaded
  version's scope, waiver and `pre_cutoff` with its row. LD3 (`"from_origin" if r[8] else None`) fails it, the only
  one of the selected claim-policy and example-4 integration tests to fail.
- **new:waiver-docs-never-recorded-after-broader-scope (low)**: the code lowers every broader scope's version the file
  reads, not knowing when it was recorded. CALCULATION_RULES « Claimed days », design §5.2, `rules.waived_by` and
  `claim-policy.ts` `waivedBy` now say a broader scope's version is lowered whatever its number and whenever it was
  recorded (which claims less), never a version of its own scope recorded after the waiver; founder question 6 says so;
  the chain fixture's `broader-version-recorded-after-the-waiver` (probe P-d) pins it on the card and through the
  database.
- **Found while fixing (low; a test of this round and a rule only a row written by hand reaches).** The form's two
  seeded searches (`card.test.ts`, `accessories.test.ts`) drew with `seed * 1103515245`, which overflows a double's 53
  bits, and read the low bits: a two-way draw gave 0 in more than 99 draws of 100 (every component kept, `pre_cutoff`
  always `from_servicing_start`, a waiver always dated from its scope's first day). They now draw with exact 31-bit
  arithmetic from the high bits. Drawn so, the form's search found a waiver from origin raising a day through the chain
  of scopes: alone in its scope (or dated before its scope's versions), it set the day from which its scope replaces
  the broader ones and so dropped a broader version claiming less (a portfolio's version from 2026-06-04 claiming late
  payment penalties only, the mandate's legal interest counted again from that day). `public.set_claim_policy` refuses
  a waiver in a scope without a version and dates one from its scope's first version, which sets that day already, so
  only a row written by hand reaches it; no figure through the product changes. A scope's first day is now its first
  version's, never a waiver's, in the loader (`engine_db._policies`) and the form (`claimPolicyChain`) alike. Tests:
  the chain fixture's `waiver-alone-sets-no-cutoff` (the form, and through the database the loader and
  `rules.claims`: counted 2026-01-21 → 2026-03-01, where the waiver setting the file's first day counted on to
  2026-09-30); the property « any waiver from origin never raises any day » also through the loader's chain (the chain
  with the waiver is the chain without it, plus the waiver), its scope drawn among those without a version and its day
  just before a version's in half the draws; the form's seeded search (400 chains), which the old rule fails.

Mutants re-planted and killed (each in the fixed tree, then restored; the counts of the final tree, its property tests
drawn at random): in the engine (a copy of the tree, the worker's pure suites and the golden run) the waiver's
`pre_cutoff` not lowering (5 worker tests, the golden run 1 gap), the waiver in force again (7, 1 gap), `any` for `all`
(a waiver's `from_legal_start` raising: 8, 2 gaps), the version's own `pre_cutoff` read at our start (5, 1 gap), a
broader scope not reached (3), P3 (the last waiver only, `p.claimed & reaching[-1].claimed`: 3, the unit test across
scopes and both properties); through the database (stack B, the selected claim-policy and example-4 integration tests on
a copy of each tree), `4e8e780`'s code fails 5 (the chain fixture's `waiver-never-raises-before-start`,
`waiver-lowers-the-mandate-before-start` and `waiver-alone-sets-no-cutoff`, the command test's `never-raises` and
`lowers`), the loader's chain with a waiver setting its scope's first day 1 (`waiver-alone-sets-no-cutoff`), P3 1
(`two-waivers-across-scopes`) and LD3 1 (`waiver-from-a-date`); in the form and the pages (the three vitest files, 61
tests) the waiver's `pre_cutoff` not lowering (5 failures), the waiver in force again (9), a waiver's `from_legal_start`
raising (6), M2 (`some` for `every`: 4), M3 (the clauses' filter removed: 2), M4 (no dedupe: 1), the clauses without the
pre-cut-off waiver (2), the scheduled versions cut to the first (4), the client's page by number (1), its waived line
(1) and its pre-cut-off clause (1) dropped, the dossier's scheduled versions cut to the first (1), its « avant la
reprise » waiver words dropped (1), and the chain with a waiver setting its scope's first day (2: the chain fixture and
the seeded search).

### M3b-2 « B2C pack » review round 9 (2026-12-20)

Seven finding ids (two medium, five lows) on `0aea598`, each checked against the code first, all fixed, none left open.
No figure the engine computes changes; no migration. The first medium is new on the client's page with round 8 (which
listed every version to come; `4e8e780` listed the highest-numbered one only) and pre-existing on the dossier's card
(`4e8e780` listed the first one to come); the second is new with round 8 (one list of clauses for both removals).
Hand-checked in exact fractions: 48000 × 262/10000 × 39/365 = 245 232/1 825 = 134,37… → 1,34 (mutant MP7 on the new
golden case: 481,34 € against 480,00 €, the engine's run gave the same line); 48000 × 262/10000 × 161/365 = 1 012 368/
1 825 = 554,72… → 5,55 and 48000 × 275/10000 × 91/365 = 24 024/73 = 329,09… → 3,29 (mutant M2's engine mirror on the
two-waiver case: 488,84 €, the run gave these two lines).

- **new:scheduled-version-cancelled-same-day-still-listed (medium, fixed at the root)**: founder question 7 cancels a
  scheduled version by recording one from its day; both stayed in `claimPolicyInForce`'s list to come, so the card
  showed « À partir du 01/03/2027 : intérêts au taux légal (mandat, art. 4.3). » beside « À partir du 01/03/2027 :
  aucun (mandat, art. 4.4). » and the client's page the same two blocks, where `rules.claims` (by `effective_from`, then
  version) reads version 3 only and claims no legal interest from that day. `claimPolicyInForce`, and so `policyState`,
  now keeps only the versions that will be in force on some day: of several from one day, the highest number. Tests
  seen failing on `0aea598`: `claimPolicyInForce` (one day of two versions; three days, versions recorded in any order;
  each version listed to come is the one in force on its own day), `policyState`, the rendered « Conditions »
  (`calc-cards.test.ts`) and the rendered client page (`accessories-section.test.ts`, new); the two pages' seeded
  comparison (300 mandates) now draws one of ten days in a third of the draws and checks each version to come against
  the one in force on its day. Mutants: every version listed again (5 vitest failures), the list to come taken from
  every version (5).
- **new:waiver-clause-refs-mix-components-and-days-before-start (medium, fixed at the root)**: `claimPolicyApplied`
  keeps two lists, `waiver_clause_refs` (the waivers that removed a component the version lists) and
  `before_start_clause_refs` (those that removed its days before our start); the card (`policyWords`) and the client's
  page (`policyInWords`) print each after its own phrase. On the verifier's rows (version 1 [LI, LP] `from_legal_start`
  art. 4.2; a waiver [LI, LP] `from_servicing_start` art. 8; a waiver [LI] `from_legal_start` art. 9) the card says «
  Accessoires réclamés depuis le 01/01/2026 : intérêts au taux légal (mandat, art. 4.2) ; non réclamés depuis l'origine
  (renonciation, mandat, art. 9) : pénalités de retard ; avant la reprise, non réclamés depuis l'origine (renonciation,
  mandat, art. 8). » (`0aea598`: « art. 8, art. 9 » on both). Tests seen failing on `0aea598`: `claimPolicyInForce`
  (one waiver removing both is cited for both), `policyInWords` and both rendered pages. Mutants: one list built either way (5 failures each), the card's or the
  page's two lists swapped (2 each).
- **new:client-accessories-upcoming-list-untested (low)**: `accessories-section.test.ts` renders `MandateAccessories`
  (React's `renderToStaticMarkup`) with two versions scheduled on two days, each in its own « À partir du » block in the
  order they take over; MW1 (`upcoming.slice(0, 1)`) fails it.
- **new:prestart-waived-component-mutant-survives (low)**: golden `pack-claim-policy-waiver-removes-before-start` (a
  waiver from origin claiming nothing and saying `from_legal_start`, which `set_claim_policy` accepts, before our start:
  480,00 €, `not_claimed`) joins `NOTICE_CASES` and the notice fixture; a `rules.claims` unit test; an exact Hypothesis
  property (a waiver from origin in the most specific scope, with its next number, reaches every version the file reads:
  on every day a component is claimed with it exactly when it was without it, the waiver claims it and, before our
  start, the waiver says `from_legal_start`; 300 examples, the seller skip and billing drawn). MP7 fails 7 worker tests
  and the golden run (1 gap); its form mirror (a version's waived components counted before our start) fails 2 vitest
  tests.
- **new:from-date-waiver-first-day-mutant-survives (low)**: the chain fixture's `waiver-from-a-date-first-version` (a
  waiver from a date, the file's only version, sets the file's first day, so the mandate's version 2 from 2026-06-01 is
  never read: counted 2026-01-21 → 2026-03-01) goes to the form and, through the database, to the loader and
  `rules.claims`. MW17 fails 1 vitest test; D3, planted in a copy of the tree, fails 1 of the 24 selected claim-policy
  and example-4 integration tests (stack B), this case, which the fixed tree passes.
- **new:two-waivers-m2-excess-stale (low)**: the golden comment, round 8's hand check above and `card.test.ts` give M2's
  excess as it is on this code (a waiver being no version of its own, M2 keeps version 1 too): 161 days from the day
  after the receipt, 5,55 and 3,29 (488,84 €), « à partir du lendemain de la réception »; the engine's mirror of M2 (a
  version keeping what one reaching waiver still claims) planted and run on the case gives those two lines.
- **new:cpce03-quote-ellipsis-unguarded (low)**: CPCE-03 and `accessories-section.tsx` cut R124-3 1° with « […] » (re-read
  on LibreJustice on 2026-12-20, the version in force since 2012-06-01), `accessories.ts` quotes its « Le » as written;
  the slice's quote guard (`test_b2c_pack`) reads CPCE-03 (`git diff 0e11669 -- docs/COMPLIANCE.md`: rows CPCE-03,
  INT-01, INT-14, OQ-104, OQ-105) and six web files of the claim policy the slice changes (`WEB_FILES`). On `0aea598`
  it fails on CPCE-03, and with that row fixed on `accessories-section.tsx`.

Left open: none.

### M3b-2 « B2C pack » review round 10 (2026-12-21)

Three finding ids (one medium, two lows) on `4f47ee0`, each checked against the code first, all fixed, none left open.
No figure the engine computes changes; no migration. The medium is pre-existing (the « avant la reprise » words since
M3b-1, `56a9308`; the waiver's since round 8; round 9 rewrote `policyWords`). Hand-checked in exact fractions (golden
`pack-claim-policy-at-start-other-components`): 48000 × 262/10000 × 30/365 = 377 280/3 650 = 103,36… → 1,03 and 48000 ×
275/10000 × 91/365 = 24 024/73 = 329,09… → 3,29 (484,32 €); mutant E-g adds 48000 × 262/10000 × 39/365 = 490 464/3 650
= 134,37… → 1,34 (485,66 €; the golden run gave the same line).

- **new:conditions-pre-start-words-not-from-the-version-at-start (medium, fixed at the root)**: « Conditions » printed
  « ; avant la reprise, depuis leur point de départ légal » (and, round 8, « avant la reprise, non réclamés depuis
  l'origine (renonciation […]) ») on every listed version by its own `pre_cutoff`, where the engine (`rules.claims`) and
  the fact form (`claimRuns`) read the days before our start from the version in force AT the file's servicing start
  only: on golden `pack-claim-policy-at-start`'s rows the card said « depuis leur point de départ légal (mandat, art.
  4.3) » beside the form's « non comptés du 21/02/2026 au 28/02/2026 » (the engine counts nothing before 01/03/2026);
  a version scheduled after the boarding (`set_claim_policy` is prospective) spoke of days it never governs; and once
  the version at our start was superseded, nothing said them (the reverse: version 1 `from_legal_start`, the engine
  counting 21/01 → 28/02/2026). The days before our start are now said once, on their own line (`calc-policy-before`),
  from the version in force at that start as applied (`card.ts` `beforeStart`, `beforeStartWords`; the shared
  `claim-policy.ts` `inForceOn`, which `claimRuns` reads too): what is counted « depuis leur point de départ légal »
  with the version's clause and what the seller already billed, or « seuls les montants déclarés par le cédant » with
  what decides it (the pack without `pre_cutoff`, no version at that date, a version claiming nothing, its days before
  our start not claimed, citing the waivers that removed them, the seller's billing); a version's line never says them.
  The client's page (mandate-level) says a version's choice concerns the files taken over while it is in force (« Avant
  la date de reprise (dossiers repris pendant que ce choix est en vigueur) : », and the form's label). Tests seen
  failing on `4f47ee0`: the rendered « Conditions » (`calc-cards.test.ts`: the golden's rows, a version scheduled after
  the boarding, the reverse, the pack / no version / nothing claimed / the seller's billing / no start, and rounds 8
  and 9's cases moved to the new line), a cross-check of `beforeStart` with the form's runs on the day before our
  start (every notice case, every chain case, 400 seeded chains; `card.test.ts`, whose docs guard quotes the new line
  in CALCULATION_RULES), the client's lines and form label (`accessories.test.ts`, `accessories-section.test.ts`): 14
  vitest tests fail there and `card.test.ts` does not load. The E2E check the new line on the fixed tree:
  `file-calculation.spec.ts` (version 1's penalties before 30/09/2026, before and after two versions are scheduled),
  `file-calculation-b2c.spec.ts` (before and after the waiver) and `mandate-accessories.spec.ts` (the client's words).
- **new:card-waived-before-start-nothing-claimed-mutant-survives (low)**: the verifier's rows (version 1 [LI]
  `from_legal_start` art. 4.2; a waiver from origin [] `from_servicing_start` art. 8) rendered: the version's line «
  aucun (mandat, art. 4.2) ; non réclamés depuis l'origine (renonciation, mandat, art. 8) : intérêts au taux légal. »,
  the days before our start « seuls les montants déclarés par le cédant (aucun accessoire réclamé à cette date :
  renonciation depuis l'origine, mandat, art. 8). », and with a pack without `pre_cutoff` the pack's reason. O7's code
  is gone with the fix; its mirror in `beforeStartWords` (the days before our start checked before a version claiming
  nothing) fails 1 vitest test.
- **new:prestart-version-at-start-not-pinned-mutant-survives (low)**: golden
  `pack-claim-policy-at-start-other-components` (version 1, in force at our start, claims late-payment penalties from
  their legal start; version 2 from 2026-06-01 claims legal interest from our start: legal interest from 01/06/2026,
  484,32 €) joins `NOTICE_CASES` and the notice fixture; a `rules.claims` unit test in both directions (the version at
  our start claiming another component than a later one, and the reverse). E-g (`sets[-1]` for `sets[i]`) fails 6
  worker tests (the unit test, the notice fixture and its cases, the golden case, the runner's count, the claim type's
  cases) and the golden run (1 gap, 485,66 €); its form mirror O21 (`sets[sets.length - 1]`, re-planted as the
  latest version for `inForceOn` at our start) fails 2 vitest tests (the notice cases' days and words; 3 once the
  cross-check above was written).

Mutants re-planted and killed (each in the fixed tree, then restored; vitest `src/lib/calc` and `src/app/backoffice`,
76 tests): the version's line saying its own `from_legal_start` again (3 failures), the line from the latest version (5)
or the first (2), O7's mirror (1), a version claiming nothing citing its own clause though waivers emptied it (1), the
days not claimed citing the version's clause though waivers removed them (2), the two waiver lists swapped (2), the
seller skip without the pack's flag (1) or never (2), the components counted whatever the version's `pre_cutoff` (1),
the pack without `pre_cutoff` read as no version (2), the billed words dropped (1), the line not rendered (7), O21 (3),
`inForceOn` reading the first version on or before the day (5) or strictly before it (6), the client's « dossiers
repris » words dropped (7) and its form label unchanged (1); in the engine E-g (6 worker tests and the golden run).

Left open: none.

### M3b-2 « B2C pack » review round 11 (2026-12-21)

Three finding ids (one medium, two lows) on `56b3c4e`, each checked against the code first, all fixed at the root, none
left open. No figure the engine computes changes; the card's migration `20261210090000` (this slice's, not merged) is
edited in place. On the golden below the engine's figure stays 484,32 € (round 10's hand check: 1,03 + 3,29).

- **new:before-start-line-states-components-the-pack-never-computes (medium, fixed at the root)**: « Avant la date de
  reprise » named every component the version in force at our start claims from its legal start, whether or not the
  file's pack computes it: on golden `pack-claim-policy-at-start-other-components` (B2C) « pénalités de retard, depuis
  leur point de départ légal (mandat, art. 4.2) » where the engine counts nothing before 01/03/2026; on a mixed mandate
  the €40 on a consumer's file and legal interest on a B2B file. The card now receives the components the file's pack
  computes, from the version's content as the replay reads it (`public.account_calc_card` `pack.components`,
  `private.rule_pack_components`: each stream's and charge's component, capitalised interest when the pack
  capitalises; the version in force today, as `pre_cutoff` and `limitation`), and `beforeStart` keeps only those
  (`card.ts`); a version claiming from the legal start none of them gives « seuls les montants déclarés par le cédant
  (ce barème ne calcule aucun des accessoires réclamés avant elle : mandat, art. 4.2) ». The version's own line keeps
  the mandate's list, as its clause writes it (CALCULATION_RULES says so). `test_card_wiring` writes the packs'
  components to `pack-components.fixture.json` and holds them to every golden case on a committed pack (the union of
  the components their lines post is exactly the list); pgTAP 053 (both packs, a crafted capitalising pack, the card,
  the grant) and the B2C card's DB test give the same lists. Seen failing on `56b3c4e`: the vitest table (`calc-cards.test.ts`:
  the golden's rows, B2B legal interest only, the mixed mandate on each invoice pack, the €40 billed on a consumer's
  file — 5 of its 6 rows; the B2B penalties-and-€40 row passes on both), the cross-check of `beforeStart` with the
  form's runs (`card.test.ts`, the pack's components now drawn too, and a component the pack does not compute never
  named), the fixture test (the file did not exist); pgTAP's and the DB test's new checks read a function and a key
  that `56b3c4e` does not have (`grep -c rule_pack_components` on its migrations: 0).
- **new:formpack-scheduled-versions-wiring-mutant-survives (low)**: `calc-cards-form.test.ts` replaces `FactForm` and
  reads the `pack` it receives on a file the user may act on: every claim-policy version as the card gives them (the
  one scheduled after today included), the seller's billing, the pack's `pre_cutoff`, lines and components, and the
  notice effect from it (« comptés du 03/11/2026 au 28/02/2027 ; non réclamés selon le mandat à partir du 01/03/2027 »);
  a file without a pack hands it none. V09 (`card.claim_policy.filter((p) => p.effective_from <= card.today)`) fails it
  (on `56b3c4e` it fails too: the form's pack had no components).
- **new:docs-before-start-quote-without-clause-never-shown (low)**: CALCULATION_RULES « Claimed days » quotes the line
  a real card prints, with its clause (« […] (non réclamés avant elle : mandat, art. 4.2). »; `mandate_clause_ref` is
  `text not null`), and the docs guard's fixture (`card.test.ts` `POLICY`) has a clause, as the database requires.
  The guard, its fixture given a clause, fails on `56b3c4e`'s docs; the fixture's clause set back to null fails it on
  the new docs.

Mutants re-planted and killed (each in the fixed tree, then restored; vitest `src/lib/calc` and `src/app/backoffice`, 84
tests): the pack filter removed in `beforeStart` (7 failures), bypassed for components the seller did not bill (7), the
billed list from the version's components unfiltered (2), the « ne calcule aucun » branch removed (3) or without its
clause (3), the form's components empty (8), V09 (1), the form's seller billing dropped (2), the guard fixture's clause
null (1); in the worker, the fixture generator without charges (2 tests) and the golden tie without charges (1). The SQL
function's and the card's mutants, planted with `create or replace` and read by pgTAP 053 (recorded in review round 12:
on `40cd488`, and again on that round's tree): 11 of 13 killed — the charges dropped, the streams dropped, the
capitalisation dropped or read whatever its value, its component misnamed, a component listed twice (`union all`),
another order, null for no component, the card without `components` or with another version's, the helper granted to
`authenticated` —; the other two, a `coalesce` dropped on `streams` or on `charges`, are equivalent: the schema requires
both keys (`rule-pack-1.schema.json` `required`).

Left open: none.

### M3b-2 « B2C pack » review round 12 (2026-12-27)

Three finding ids (all low) on `40cd488`, each checked against the code first, all fixed at the root, none left open. No
figure the engine computes changes; no engine, loader, SQL or pack change, so no timed path and no new read.

- **new:before-start-pack-computes-none-hides-the-waiver-that-decided (low, fixed at the root)**: « Avant la date de
  reprise » named what is counted, billed by the seller or not computed by the pack, but never a component the pack
  computes that a waiver from origin removed from the version in force at our start, once another component stayed
  claimed from its legal start: on a B2C file (version 1 legal interest and penalties `from_legal_start`, art. 4.2; a
  waiver leaving the penalties, `from_legal_start`, art. 4.9) it cited art. 4.2 alone, and with a later version in force
  art. 4.9 stood nowhere on the card. The same omission in the two branches beside it (the penalties counted or billed
  by the seller, the €40 waived, on a B2B file). `beforeStart` (`card.ts`) now reads the version on the components the
  pack computes (`claimPolicyApplied` on the rows so restricted): what it keeps, and what the waivers removed with the
  clauses of the waivers that removed one of those (`waived`, `waived_clause_refs`: never a waiver that removed only
  what the pack does not compute); the three branches end with it, in the version line's own words (`waivedWords`,
  shared with `calc-cards.tsx`): « seuls les montants déclarés par le cédant (ce barème ne calcule aucun des
  accessoires restant réclamés avant elle : mandat, art. 4.2) ; non réclamés depuis l'origine (renonciation, mandat,
  art. 4.9) : intérêts au taux légal. » A waiver that removed every component, or the days before our start, keeps its
  own branch, which it decides alone. Tests: eight rows in `calc-cards.test.ts`'s table (six fail on `40cd488`; the two
  where the waiver removed only the €40 on a B2C file pin what is not cited), the cross-check in `card.test.ts` (three
  components, 800 seeded chains: a component the pack computes, counted without the waivers and not with them, always
  has its waiver said; each component once, with only the clauses of waivers that no longer claim one of those named —
  it fails on `40cd488`, on the words alone too), and the docs guard on CALCULATION_RULES' new quote.
- Found while checking the same words on the client's page: a mandate version claiming nothing, or whose every component
  a waiver from origin removed, but saying `from_legal_start`, read « Avant la date de reprise […] : factures
  professionnelles, calculés depuis leur point de départ légal […] » under « Aucun accessoire réclamé »
  (`accessories.ts` `policyInWords`, since M3a-3). It now reads « seuls les montants déclarés par le cédant. »; the test
  fails on `40cd488`.
- **new:form-pack-wiring-date-waiver-mutant-survives (low)**: `calc-cards-form.test.ts` gives the form a waiver from a
  date, the portfolio's version, the file's version and a waiver from origin, each deciding the notice's effect (« comptés
  du 11/04/2026 au 31/05/2026 ; non réclamés selon le mandat à partir du 01/06/2026 »), then every kind of row (scope ×
  waiver × day before, on and after today × components × `pre_cutoff`: 162) and the pack's `pre_cutoff` with
  `skip_if_seller_included` false, absent or without one: the form holds them unchanged. O20 (waivers from a date
  dropped) and O23 (the portfolio's versions dropped) each fail 2 tests, a scheduled waiver dropped and the seller's skip
  forced (O25) 1. The same gap on « Conditions »: a waiver from a date and the portfolio's version, scheduled then in
  force (`calc-cards.test.ts`); the two dropped from `claimPolicyInForce`'s rows fail it.
- **new:round-11-final-runs-and-sql-mutants-not-recorded (low)**: round 11's SQL mutants are recorded in its block above
  and its final runs in the commit message, whose trailer is the current one.

Mutants planted and killed, 51 (each in a detached checkout of the fixed tree; vitest `src/lib/calc` and
`src/app/backoffice`, 99 tests; the counts are failures): the waivers unsaid when the pack computes none of what stays
(5), when the seller billed it (2), when some is counted (3, planted two ways); O7's own text, the waivers cited in
place of the version's clause (6); every removed component named, computed or not (5), or only the first (1); every
waiver's clause (1), the clauses of the days before our start (8), none (8) or only the first (1); « restant » always
(4) or never (4); a removed component named though the days before our start are removed too (1), or said as billed by
the seller (2); the « ne calcule aucun » branch removed (7), without its clause (7) or saying that nothing is claimed
(7); the version read as the latest (9) or on the pack's components only (7), the pack's filter removed (13), applied to
one pack only (4, 9) or giving the pack's order (3), the pack's `pre_cutoff` ignored (1) or its seller skip (1), the
billed list unfiltered (2); the version line without its waivers (9) or with the other list's clauses (8); the client's
page (1); the form's rows dropped by scope (mandate 25, portfolio 2, file 4), by waiver (from a date 2, from origin 11),
when scheduled (2), when a scheduled waiver (1), when claiming nothing (8), after the first version (13) or without
`from_legal_start` (11), their scope (3) or waiver (14) erased, the seller's skip forced (1); « Conditions »' rows
dropped by scope (mandate 19, portfolio 1, file 3), by waiver (from a date 1, from origin 9) or when scheduled (5); the
docs' quote reworded (1) or citing the version's clause for the waiver's (1).

Left open: none.

### M3b-2 « B2C pack » review round 13 (2026-12-27)

Three finding ids (one medium, two lows) on `54d9954`, each checked against the code first, all fixed at the root, none
left open. No figure changes: no engine, loader, SQL or pack change, so no timed path and no new read.

- **new:client-page-before-start-says-computed-where-the-pack-computes-none-of-the-claimed (medium, fixed at the root)**:
  on the client's page (`/backoffice/clients/[id]/reversement`) a mandate version saying `from_legal_start` read, whatever
  it claimed, « factures professionnelles, calculés depuis leur point de départ légal, sur le principal à la date de
  reprise […] ; factures de particuliers, seulement depuis une mise en demeure prouvée […] », since M3a-3. A mandate
  claiming legal interest only gets nothing on a B2B file, one claiming the penalties and the €40 (the usual B2B mandate)
  nothing on a B2C file, one claiming procedure costs only nothing on either: round 11's defect on the dossier's card,
  left on this page. `beforeStartByKind` (`accessories.ts`) now names, for each kind of invoice, the claimed components
  its pack computes (B2B the penalties and the €40, B2C legal interest): « pour les factures professionnelles, pénalités
  de retard, indemnité forfaitaire pour frais de recouvrement, depuis leur point de départ légal ; pour toute autre
  créance, dont les prêts, seuls les montants déclarés par le cédant. […] »; when no pack computes any of them, « seuls
  les montants déclarés par le cédant. » alone. The line's last sentence gives the two rules both packs declare
  (`pre_cutoff` `base: cutoff_principal`, `skip_if_seller_included: true`) for both kinds; the old text said them of
  business invoices only. The same defect in the form's « Oui » option, offered before any accessory is chosen: it now
  reads « Oui : les accessoires réclamés que le barème du dossier calcule », with a help under the field in the same
  words (« Avec « Oui », s'ils sont réclamés : […] »). Tests: six mandates (the finding's three, the penalties alone, the
  €40 alone, all of them); the page's words for each kind of invoice held to what the dossier's card counts on a file of
  that kind (`beforeStart`, held to the fact form's runs, and those to the engine: rounds 3 and 10), with the components
  `test_card_wiring` writes from the committed packs, on each component alone and on 600 seeded chains of versions and
  waivers from origin; the form rendered; the E2E reads its help with the database's labels.
- **new:client-page-waiver-keeping-a-component-mutant-survives (low)**: three mandates whose waiver from origin keeps some
  components from their legal start (legal interest removed; the €40 removed; the penalties and the €40 removed): the line
  says what is left, the waiver's own line what it removed. M15 (the days before the start said only without a waiver)
  fails 4 tests.
- **new:golden-comment-quotes-the-before-start-line-the-card-no-longer-prints (low)**: the comment of golden
  `pack-claim-policy-at-start-other-components` quotes the line its rows give, « seuls les montants déclarés par le cédant
  (ce barème ne calcule aucun des accessoires réclamés avant elle : mandat, art. 4.2). », and `calc-cards.test.ts`, which
  renders those rows, reads the comment and holds the quote to them. Its figures are unchanged (484,32 €: 37 728/365 =
  103,36… → 1,03 and 24 024/73 = 329,09… → 3,29).

Seen failing on `54d9954`: 13 of the 110 vitest tests of `src/lib/calc` and `src/app/backoffice` (the six mandates, the
three waivers, the cross-check, the two rendered ones, the golden's quote). Mutants planted and killed, 32 (each in a
detached checkout of the fixed tree, then restored; the counts are failures): M15 (4); both kinds said whatever is claimed
(10); the components unfiltered (5); a kind said only with all its components (5); whatever `pre_cutoff` (10); the waived
components said too (5); the empty case unhandled (2); the kinds swapped (11); legal interest added to the B2B kind (6),
the €40 taken from it (6), the penalties added to the B2C kind (8); only the first kind said (4), their order (3); the
other claims (10) or the last sentence (9) unsaid; the waiver of the days before the start unsaid (3), said when nothing is
claimed (1), with the other list's clauses (2) or beside counted days (3); the labels' case (10); `54d9954`'s words (11);
the form's help for one component (1), untied from its field (1), with one id for every mandate (1), without its condition
(1), its option's old words (1); the golden's old quote (1), another clause (1), the card's line reworded (7); the packs'
fixture with a component more (2, 5) or a third invoice pack (1).

Found on the final runs: `file-calculation.spec.ts` « a payment valued before its booking […] » opened the file between
the payment's matching and its allocation, and the page, which reloads itself only while its calculation is marked to be
made again or a direct payment waits, kept the principal of 1 000,00 €. The spec now waits for the payment to be
allocated before it opens the file, with the same lines as the M3b-1 follow-up's review round 12 (the page itself:
PROGRESS « Next »).

Left open: none.

### M3b-2 « B2C pack »: on the follow-up's final head (2026-12-28)

The slice moved from `0e11669` to `76d82c6`, the M3b-1 follow-up's head after its review rounds 6 to 13 and what it
brought down from this slice, M3b-3 and M3b-4. What it holds now has left this slice: the job's chunk read (its
migration `20261209090200` and pgTAP `053c`; `20261210090100` is gone), the clock of pgTAP `046c`, the client page's
`beforeStartByKind` with its form and help, the days before our start said once on « Conditions », the file page that
reloads itself between a payment's matching and its allocation, and the E2E waits. Of the pre-start words this slice adds
the consumers' row (legal interest « seulement depuis une mise en demeure prouvée ») and its tests.

- **Conflicts, by what each side changed.** `card.ts`: this slice's `noteSentence` and `cardLines` (a sentence without
  its item, the items named together) with the follow-up's new words (`allocation_outside_engine` by the payment's own
  date, `payment_booking_date` on the calculation date). The two said the days before our start on « Conditions »; one
  is kept, this slice's (`beforeStart`, `beforeStartWords`, on the versions `claim-policy.ts` applies): it reads the
  components the pack computes from the pack itself (`public.account_calc_card` `pack.components`) and says what a waiver
  removed, so the follow-up's list by kind of pack in `accessories.ts` (`beforeStartComponents`) goes. The follow-up's
  hand-written cases (`before-start.fixture.json`) are kept, with this slice's of a consumer's file, and hold this
  slice's words to the loader and the engine; one of its expectations changed (below). `calc-cards.tsx`: the follow-up's
  « Recalcul en cours… » and this slice's lines, « CGV du client : sans effet […] » and pending-money sentence. The
  engine's files (`facts.py`, `replay.py`, `value_dates.py`, `engine_db.py`, `golden.py`, `jobs/engine.py`) merged by
  themselves: no line both sides changed.
- **Same behaviour as reviewed.** The slice's changed lines are the ones reviewed at `fcedeb8`, one for one, in
  `worker/src`, `worker/rule_packs`, `scripts` and its two migrations. `fcedeb8`'s own tests, golden cases and docs on
  the new code: worker, 22 of 705 fail; vitest `src/lib/calc` and `src/app`, 2 of 110 fail; pgTAP `050`, `052`, `053`
  and `053c` pass (293 tests); its two integration files 7 of 67 fail. Every one that fails expects the follow-up's
  old words or days for a payment read at its booking date (its review rounds 6 to 13: the note is dated on the
  calculation date, with both claims that day); all are B2B cases, no B2C figure, note or sentence changed.
- **One expectation of the follow-up's changed** (it holds it itself since its verification: second step, below).
  « a-waiver-on-the-file-removes-one »: the line now ends with
  « ; non réclamés depuis l'origine (renonciation, mandat, art. 8) : indemnité forfaitaire pour frais de recouvrement. »
  (this slice's review round 12: a component a waiver removed is named, with that waiver's clause).
- **What was left open by round 13's verifier** (four mutants of the client's page no test caught; the page was
  right). The form's test now reads each option's value with its text, the default and the help, without a version,
  with one in force claiming what no pack computes, and with one claiming the penalties and another to come: V5 (the
  help from the version in force, 2 failures), V6 (the options' values swapped, 3), V7 (« Oui » by default, 3) and X9
  (the help only without a version, 2) are killed. A mandate claiming procedure costs only, or a penalty a waiver
  moved to our start, reads « seuls les montants déclarés par le cédant (renonciation depuis l'origine, art. 4.9). »:
  V4 (the reason said only when a pack computes a claimed component) is killed (1). Seven mutants of the merged words,
  planted and killed (the two days of a payment « hors calcul » swapped, 3; our start called a value date, 2; an
  applied credit note called a payment, 1; the same day said twice, 1; the consumers' row removed, 8, with the B2B
  words, 8, or with the €40, 8), and five of `rules.py`'s days before our start, held by `test_card_wiring` on the
  consumer's file (counted without the notice's receipt, 2; on a version that does not count from the legal start, 8;
  what the seller billed counted again, 8; a waiver raising a day, 2; no day at all, 16).
- **Texts corrected.** `pack-payment-value-date`'s comment gave round 5's rule (« on any day »): the readings are
  compared on the calculation date (follow-up's round 6); its figures stand (285,09 € against 285,22 €). The migration
  numbers, the chunk read's plans (`docs/benchmarks/engine.md`, once, in the follow-up's section) and PROGRESS « Next »
  (the page that did not reload itself is fixed).

Second step, the same day: from `76d82c6` to `7fd4cb9`, the follow-up's head after its verifier's three rounds. The
follow-up took the claim policy as this slice's review rounds 7 to 12 settled it, then corrected it once. What left this
slice: the waiver rules (`facts.py`, `rules.py`, `engine_db._policies`), `claim-policy.ts` and
`claim-policy-chain.fixture.json`, the page's lines on the versions to come and on what a waiver removed, and their
tests. This slice adds the B2C pack's own rows, words and tests; no line of its product code is new.

- **A broader scope's waiver from origin was dropped for a file with its own earlier version** (medium, found on the
  follow-up; new:portfolio-waiver-from-origin-dropped-when-the-file-has-its-own-earlier-version). This slice's loader,
  card and fact form had it too: they kept a portfolio's waiver only when dated before the file's own first day, so the
  form said « comptés » of days the mandate's version governs and the portfolio had waived. The fix comes from the
  follow-up (`engine_db._policies`, `claimPolicyChain`: a waiver from origin is kept whatever its day; `facts.check`
  compares the day and number of versions only). The form reads the same function. Its sentence is now held for a waiver
  of each scope dated before, on and after the file's own first version, and for a version recorded after a scheduled
  one but dated before it (`card.test.ts`). The follow-up's design oracle (each day of any chain of scopes) now reads
  the form's `claimRuns`. Outside the suite, 20 000 random files (seed 20261228): the form's days for each of the three
  components and its days before our start against the loader's own `_policies` with `rules.claims`, none differs; 293
  did with this slice's previous reading.
- **Two waivers from origin on a consumer's file** (the follow-up's third round, on this slice's pack). Three cases more
  of `before-start.fixture.json`: two waivers of legal interest; the portfolio's waiver dated after the file's own
  version, beside the mandate's waiver of the €40; two waivers leaving nothing. The card cites each waiver that removed
  legal interest, and not the one that removed only the €40, which this pack does not compute. The client page is held
  on the same rows: it reads the mandate's versions only, so a portfolio's waiver, which concerns that portfolio's
  files, leaves the mandate's line as it is.
- **Same behaviour as reviewed, plus the follow-up's.** Every line this slice changes in `worker/src`,
  `worker/rule_packs`, `scripts` and `supabase` is one it changed on `76d82c6` (834 of 940; the other 106 are the
  follow-up's now), and it adds no line in `apps/web/src`, tests aside, that it did not add there. `fcedeb8`'s own
  tests, golden cases and docs on the new code fail where they did on `76d82c6` and nowhere else: worker, the same 22
  (all B2B, the note of a payment read at its booking date), beside the follow-up's own `test_engine_value_date.py` of
  the time, which calls a parameter of `replay` its round 6 removed; vitest `src/lib/calc` and `src/app`, the same 2 of
  110; its two integration files, the same 7 of 67; its pgTAP `050`, `052` and `053` to `053c` pass (305 tests). No B2C
  figure, note or sentence changed.
- **Mutants.** Twenty changes of the product planted, each on the whole of `src/lib/calc` and `src/app`: in the
  clauses cited (the first or the last alone; those of the version for those of the pack's components, and the reverse),
  the chain (a waiver dropped from the narrower scope's first day on, a waiver from a date kept like one from origin),
  the form's days, the form's pack on the page, the client page's row and filter. Nineteen are killed. The one left cites
  only the first waiver on a line « À partir du […] » of « Conditions »: killed since (below).

Its verifier found one, in tests (2026-12-28). No product code, no migration.

- **No test read the card's line of a version to come that cites several waivers from origin** (low; mutants of the
  merged product code). The page cites them all; a line that cited the first one only passed every test. The follow-up's
  tests of its fourth and fifth rounds are taken as they are (`37af359`): the version in force and the one to come, each
  with its own waivers, on the file's card and on the client page, and nine cases more in `before-start.fixture.json`
  (44, six of them a consumer's). Of 48 changes planted in the clauses cited, how they are chosen and what each line
  says removed, 15 passed every test before, the finding's among them; all 48 are killed.

Third step, the same day: from `7fd4cb9` to `5070155`, the follow-up's head after its verifier's rounds four to seven
(its block above; its plan §23 to §26). Those rounds changed tests and texts only: no line of this slice's product code,
pack or migrations moved. The conflicts were in three test files and this one; the follow-up's versions stay, this
slice's consumer cases beside them.

- **The follow-up's sixth round, on the consumers' row** (low, in tests). Here two versions that both claim the days
  before our start can still differ: legal interest is said of consumers' invoices, the penalties of business ones. No
  test of the client page as rendered read the consumers' words on a version's own line, only in the form's help. A test
  of four versions (legal interest, the penalties, none before our start, both) now reads each one's line, in force and to
  come. Six changes planted in that line on the page (a kind of invoice left out, the line of another version): five
  passed every test, all six fail one now. The follow-up's 82 changes of a version's line and this slice's 48 of the step
  before, planted again on this head, all fail one too.
- **The follow-up's seventh round, on this slice's texts** (low, in texts). The first line of the finding above said that
  no test had a version to come that cites several waivers. On `a84b653` two did, without reading its line:
  `calc-cards-form.test.ts` renders one and reads the form, and the random chains of `accessories.test.ts` hold some.
  Corrected above, in PROGRESS, in the plan and in the commit message. The sentences of this kind in review rounds 1 to 6
  were checked against the tests of the head each describes, and stand.

Its verifier found one, in texts (2026-12-28). No product code, no migration.

- **The follow-up's last words were missing here** (low; new:follow-ups-last-words-5b75f60-not-in-this-slice). The
  follow-up's final head is `5b75f60`, not `5070155`: it narrowed once more what its fourth and seventh rounds say the
  tests had before them (its block above, its plan §23 and §26, PROGRESS, one test's comment). On `7fd4cb9` a test already
  rendered the client page with two waivers, each cited on its own line; on `37af359` tests already failed on 60 of the 66
  changes that give one version what another says. Both checked again on those heads. Its words are taken as they are.

Left open: none.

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
subquery (`offset 0`), whatever the statistics (brief B5; the loader's with sequential scans off since the slice rests
on M3b-2's final head: last block): `test_pending_reads_integration.py` plants 10,000 other files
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
  `pack-payment-dates-around-due-date` (undetermined, 19 628,93 €; 18 703,58 € since the slice rests on the M3b-1
  follow-up, which counts the payment from its booking date there: last block).
- **new:surviving-mutants-r10-verifier** (low) — O03 to O06, O09, O13 to O15 and O27 lived in the orders of round 10, now
  gone; their like in the new `engine/debts.py` are planted and killed. O10 (what decides, named out of the order of the
  dates), O32 and O33 (a payment taken back or moved, named by the later of its two dates), O21 and O22 (the golden harness
  dating a payment around our start) change an output: tests written, each killed. O24's condition was always true: removed.
  O12 and O20 change no output.
- **What stays undetermined for want of replays.** In a file of one debt, four or more payments dated twice around due
  days, the receipt or the last day in one delay, or three beside a payment whose ends differ, may be
  `readings_beyond_budget` where every reading would agree (corrected at the final verification, 2026-12-29: this said
  five, or four with a day of legal interest running); in a file of several debts, three are enough, and two in about one file of nine (22 of 200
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

### M3b-3 « schedules + professional loan »: on the follow-up's and M3b-2's final heads (2026-12-29)

The slice, as reviewed at `e7f6c70`, moved from an old M3b-2 head (`c9429fc`) to its final one, `20c452c`, on the M3b-1
follow-up's (`5b75f60`). What those hold now has left it: the claim policy's rules and their tests, the E2E waits of
`payments-debits`, `funds-own-credits` and `file-calculation` (the pages follow the worker), the loader's own dating of a
payment (`engine_db.allocation_day` and its note), its own sentence on the invoice packs' cards for the money they do not
read (M3b-2's says it). `public.account_calc_card` is M3b-2's, `pre_cutoff` and `components`
included, with this slice's schedules and refused direct payments; `private.account_event_guard` and
`private.contract_terms_ok` had not moved.

- **Which date a payment is counted from, and which dates a notice's delay reads.** The follow-up counts a file's
  payments from their booking dates or from the value dates that come first, whichever claims less on the calculation
  date (`value_dates.choose`); this slice read them at the earlier. A delay reads both dates whichever is counted, so an
  acceleration's outcome never turns on that choice: `CashEvent.made_on` gives the earlier of the payment's own dates
  where the ledger dates the allocation on its booking date, or on our start. One allocated again after a bank return of
  its booking day has that very date: the loader says so (`CashEvent.again`), and it is read there, as before. Held by
  `test_the_date_the_payments_are_counted_from_changes_no_outcome` (random histories through the loader's functions) and
  through the database (`test_a_payment_s_two_bank_dates_are_read_whichever_the_summary_counts_it_from`).
- **Its notices are read once.** Such a file is replayed twice; each replay read its notices' delays, so an acceleration
  could take eighteen probe replays a night, not nine (founder question 29). What the first decided serves the second
  (`replay.NoticesRead`): the same outcomes, notes and inputs hash (`test_a_file_replayed_twice_reads_its_notices_once`).
- **A netting reserves nothing in a reading.** The follow-up leaves a netting its lines, whatever a payment dated before
  it could take. In a notice's reading that lost the payment for the instalments it had paid: 853,90 € valued on
  2025-09-01, a netting of 853,90 € on 2025-09-02, then 71,45 €, the whole of what was claimed, and the acceleration was
  said to count. A reading asks what the money may have paid at its own date, the netting set against what was left, as
  reviewed: undetermined (`test_a_payment_dated_after_a_netting_leaves_it_its_place`). The file's own figures keep the
  follow-up's rule.
- **Figures.** Of the reviewed slice's 201 golden cases, 196 are unchanged. One claims less:
  `pack-payment-dates-around-due-date`, 18 703,58 € and no longer 19 628,93 €, the payment of 925,35 € booked on the day
  #39 falls due and valued the day before being counted from its booking date (68,46 € of interest and 856,89 € of
  capital paid); its acceleration stays undetermined. Four only gain the follow-up's note of the date a payment is
  counted from. No case of the follow-up or of M3b-2 changed with the golden harness dating a payment booked before our
  start on that start, as the loader does: `b2b_invoice/payments-hors-calcul` alone holds such payments, and names each by
  its own date.
- **The prescription's open question.** The pack's line names OQ-107 (`limitation[].open_questions`, a key the format
  gains; no figure reads it, `compute_sha256` unchanged; r2's migration `20261211090200` regenerated in place). The card
  read it already, from the text's note.
- **The loader's reads, whatever the statistics** (found by running the integration files in another order; brief B5).
  Each table was read by its key alone in a lateral subquery, which a sequential scan can still serve: `schedule_line` last
  analysed when a few files held all of it was read whole, twice, for each of a batch's 500 files (10.5 million rows a
  read for 21,060 planted) until its next analysis, as it would be on a book just imported. The three reads of this slice
  (schedules, money pending, what the bank left) now run with sequential scans off (`_Batch._keyed`), as the follow-up's
  `private.engine_payment_dates` does; `test_pending_reads_integration.py` plants that state beside the three others.
- **What the client's page says of loans** (« pour toute autre créance, dont les prêts, seuls les montants déclarés par le
  cédant ») is held to the packs — only the invoices' declare a `pre_cutoff` — and to the engine: a loan accelerated
  before our start, every component claimed from its legal start, has the lines of one claimed from our start. The lines
  that cite the clauses of waivers « depuis l'origine » have cases of a loan with two waivers, on both pages.

**The independent verification of round 12** (on `9b4e703`, with a ledger and an oracle of its own: of the fifteen
findings it read again, thirteen fixed, two not; six new; every one reproduced on the stacked code, tests first). The
engine, the round's oracles and its 550,000 random files had shared the exception or the omission the engine's two mediums
come from; both oracles now hold the rule, and their ledger the refund sent back. On the final engine: 180,000 random files
of nine kinds read by the verifier's oracle, 42,000 by the tests', and 15,000 in euros, each against the plain files it may
have been: no stated outcome contradicted.

- **new:what-waited-beside-a-part-allocated-here-dropped-once-the-bank-took-some-back** (medium; and the end of
  **new:money-waiting-on-the-last-day-read-for-what-a-later-return-left**): what left a payment since the day read was added
  to the most it may have held there only when it still waits, or nothing of it was here to be returned. So 0,01 € allocated
  here before the bank took 100,00 € of the 1 000,00 € back was enough to forget the rest: counted, 20 061,50 €, 184,64 € of
  indemnity in it. It is always added now: undetermined, 18 728,93 € (golden `pack-rest-beside-a-part-returned`); 500,00 €
  here and 425,35 € waiting, all returned after the delay, 20 935,74 € counted, now 19 628,93 €
  (`pack-rest-beside-a-part-all-returned`). A payment held in part on another file while the delay ran, then returned, is
  undetermined too: the loader does not say where that part was (claims less).
- **new:refund-come-back-and-allocated-again-read-as-there-from-the-first-day** (medium, of round 12): a refund the
  debtor's bank sends back unpaid is allocated from the day it came back, beside what was allocated from the first: held at
  once, on two days. `readings.own_dates` made one of them, on the first day. 2 000,00 € of 2025-09-05, half refunded, back
  and allocated on 2025-09-18: counted, 19 974,50 €, 935,18 € of indemnity in it; come back after the delay: « réglé »,
  18 890,92 €. What is held at once is one by day now: undetermined both times, 18 703,58 €
  (`pack-refund-come-back-in-the-delay`, `pack-refund-come-back-after-the-delay`; through the database,
  `test_a_refund_come_back_is_read_from_the_day_it_came_back`).
- **new:card-names-the-bank-dates-of-a-payment-whose-returned-part-decides** (low): a payment of two bank dates whose
  amount is what is not known was named by its dates alone, though either gave the same. The token says it (`:part`; the same
  held of one taken back, `:taken_back`, or waiting in part, `:pending`) and the card after the dates: « […], repris par la
  banque ou remboursé en partie » (`pack-rest-refunded-two-dates`).
- **new:adr-says-five-payments-dated-twice-where-four-are-enough** (low): round 11's block above corrected.
- **new:surviving-mutants-r12-verifier** (low): V27 (the first of a payment's turns read, not the largest: golden
  `pack-first-part-smaller-than-the-next`), W21, W60, V17, V44 and V32 are each killed by a test; so round 12's count of
  mutants killed, 381 of 382, was 379.
- **new:schedule-lines-read-whole-when-the-statistics-are-stale** (medium): fixed above already (« The loader's reads,
  whatever the statistics »).
- **new:loans-nightly-too-close-to-its-budget** (low; 363.8 s on `9b4e703`, the machine loaded): below.

**A reading made cheaper, no output changed.** At nine readings an acceleration, a file took 27,500 function calls. The
readings of a delay share what no payment changes: the version, the coverage, the schedules, the accelerations decided and a
schedule's sums are read once (`_Run.reading`, `capital_after`, `capital_due`;
`test_the_file_is_read_once_for_the_readings_of_a_delay`), and the inputs hash is taken on plain values first: 13,700 calls,
a third less processor time. The whole replay — lines, notes, their order, inputs hash — is the same on the golden cases and
30,000 random files. Figures: `docs/benchmarks/engine.md`.

**Tests that hold whatever the hour and the date** (another agent's commit, test files only, joined here). A pgTAP file
that numbers a document waits for midnight in Paris rather than cross it, as the worker's integration tests do: the product
rightly refuses to number one in a transaction the day turned in (`test_clock_helpers.py` holds each such file to it). Rows
read are counted from the plans that ran (`explain_helpers`, `reads_helpers`), never from `pg_stat_xact_*`, whose counters
add what planning reads through the rows of rolled-back tests — function calls and index scans apart; those plans go to the
session only. This slice's keyed-read test counts so too, index entries included. The older texts that name
`pg_stat_xact_*` as a test's counter stay true for their time. Four low defects of the remittance code, three it found and
proved there, the last found by its volume runs here, are fixed (`20261211090500`):

- a run could be asked to be paid on a day that had just passed: `private.execution_date_refusal` took the day from the
  transaction's start and the hour from the clock, so the refusal after the bank's cut-off ended at midnight. Both come from
  one instant (pgTAP 055). The approval job judged the date again, and the transfer file takes the later day: nothing was
  sent late for it;
- posting a batch line read the line's last booking number once per row written, through the rows just written: 12.5 million
  visits for 5,000 members. Once now (`test_debit_bookings_batch_rules_integration.py`). `private.transfer_line_post`, of
  the same form, reads it once already: the line is one value there, not a column;
- the guard of a remittance key's state read every servicer's credit notes when their table was last analysed empty: the
  credit note is read by its key alone (`test_a_credit_notes_check_reads_its_own_allocations_by_key_whatever_the_statistics`,
  beside 2,000 credit notes of others);
- the closing check of a credit note read all its allocations again for each invoice it corrects, when the planner took them
  by the note's key rather than the invoice's: 11,480 rows for 2,296 allocations over three invoices, over the volume file's
  bound of 8,100 (row 5, kept until then by the planner's other choice). Its corrections and its allocations are read once
  each and summed per invoice
  (`test_a_credit_note_over_several_invoices_reads_each_of_its_allocations_three_times`; the same answers, 20 cases:
  `test_the_credit_check_is_the_same_as_before`).

**Fix round 1 on the stack** (2026-12-29, on `92b16be`: nine findings, two medium, seven low; each reproduced or checked
against the code first, all fixed, tests first; one legal question more, OQ-121). Two defects its own runs found are fixed
too (the last two lines). On the final engine 72,000 random files read by the final verification's oracle, 60,000 by the
tests' (half of them with refunds come back) and 12,000 in euros: no outcome stated against a history, none left out.

- **new:refund-away-and-sent-back-unpaid-read-as-never-gone** (medium): a refund the debtor's bank sends back unpaid was
  read as if it had never left. Our account did not hold it until it came back; but the debtor was never paid either —
  « […] le virement ne vaut paiement que lorsqu'il a été effectivement réalisé par l'inscription de son montant au compte du
  bénéficiaire […] » (Cass. 1re civ. 23 juin 1993, 91-14.472, read again on 2026-12-29) —, and no text read says which
  decides a notice's delay: both are read (founder question 38, OQ-108). The most a file may have held of the payment does
  not know the refund, as before; the days it left our account and came back to it are days what came meanwhile may have
  found less to pay (`readings._Money.steps`, `crossed`). The loader gives them (`CashEvent.away`, `PendingMoney.away`),
  one leaving the day another comes back never set against it. 500,00 € of 16/09 waiting, 100,00 € of them away from 20/09
  to 26/09, 925,35 € of 18/09 on #39, the delay ending on 23/09: « réglé », 18 890,92 €, now undetermined, 18 703,58 €, as
  when the refund never comes back (golden `pack-refund-away-on-the-last-day`; through the database,
  `test_a_refund_away_on_the_delay_s_last_day_is_read_so`). Before our start, where the ledger dates every allocation on
  it, one posted after a refund came back is of the day it did (`CashEvent.came`), not of the payment's first: « aucune
  échéance […] impayée » was said, 19 816,27 €; undetermined, 19 560,47 € (golden `pack-refund-come-back-before-our-start`;
  `test_a_refund_come_back_before_our_start_is_read_the_day_it_did`). Not the reviewer's prototype, which read the refund
  as gone alone: it would have counted `pack-refund-come-back-after-the-delay`, more claimed. Found by the campaigns: the day
  a refund came back is one of the payment's lawful dates, on which it may pay what fell due while it was away
  (`test_a_refund_come_back_may_pay_what_fell_due_while_it_was_away`), and what waited here before it is of that day since,
  as the ledger dates it (`test_money_waiting_before_a_refund_came_back_is_of_that_day_since`).
- **new:card-says-refunded-in-part-of-a-payment-whose-refund-came-back** (low): the token says it (`:sent_back`, where
  nothing left the payment for good) and the card « […], dont une partie, remboursée, est revenue impayée ».
- **new:mutant-survivor-policy-of-a-payment-allocated-in-steps** (low): killed by
  `test_a_payment_allocated_in_steps_under_two_policies_is_read_by_each` (18 803,58 €).
- **new:mutant-survivors-schedules-of-a-file-of-several-loans-on-the-page** (low): `calc-cards-schedule.test.ts` renders a
  file of two loans; C7 and C10 to C14 are killed. It showed one defect: the notices of one day were offered in the reverse
  of the facts' order (`noticeChoices`).
- **new:professional-prescription-line-lacks-oq-121** (low): the line names OQ-107 and OQ-121 (r2's migration
  `20261211090200` regenerated in place, `compute_sha256` unchanged); COMPLIANCE has the row, as far as it concerns the
  professional loan. What it says is built here too: a reading cut before it reads an unpaid instalment (hors calcul, our
  servicing ended, a contract outside the pack's span) gives no date, no longer that of the next instalment due or the
  acceleration's (`limitation.Unknown`; `test_a_reading_cut_before_an_unpaid_instalment_dates_no_prescription`; founder
  question 37).
- **new:table-of-a-rescheduling-refused-at-import-on-a-professional-file** (medium): `public.import_schedule` refused, in a
  file of one loan with recorded terms, the table a rescheduling put in place, its capital and first due date not being the
  contract's. Neither is compared once a rescheduling of the loan is recorded with its document on or before the table's
  first due date (never the tape's, never voided); its first line still makes the capital typed (`20261211090600`; pgTAP 054,
  seven tests; `test_a_rescheduling_s_own_table_is_imported_beside_the_contract_s_terms`, 19 713,35 €). The refusals and the
  import form say it, and « Conditions » says « importé », no longer « importé du contrat », of a table it cannot tell. A
  consumer loan's surendettement measures stay M3b-4's.
- **new:professional-prescription-start-imputes-pre-start-payments-as-posted** (low): right, and fixed as on M3b-4: under a
  pack whose prescription reads the first unpaid instalment, the payments made before our start are booked in the order of
  the days they were credited (their booking date), in the file's own figures too (`replay._Run._booked_order`): an older
  payment pays the older debt, whichever ops allocated first. Nothing displays nor stores the date: `Replay.limitation` is
  read by the golden cases alone. 853,90 € of 12/08 and 100,00 € of 18/08, posted first and returned: the start was read on
  2025-09-10, now 2025-09-25, the acceleration's
  (`test_payments_before_our_start_are_booked_in_the_order_they_were_credited`). No golden case changes.
- **new:conditions-in-crossed-that-no-longer-decide-anything** (low): two of `readings._Money.crossed`'s are gone — a
  payment of two dates whose ends differ (mutants W11 and W13), the days its allocations were returned (W28): what left a
  payment is always added since the final verification, so its amount on the day it was made, or the ledger's date of what
  was allocated again, says as much. The whole replay, inputs hash included, is the same on the golden cases and 45,000
  random files. N06, K01 and K10 are equivalent, checked on 35,000 files of another seed: a payment's allocations on a file
  end together, a reading's statuses are read by no one, and the shared replay's own payments are replaced before it runs.
  The count of the final verification stands (404 engine mutants, 398 killed, six equivalent); three of the six have no
  line left.
- **new:card-leaves-a-cause-possible-that-no-history-gives** (low): « rien n'était dû » was said possible by what could not
  give it. It is now said only where the most money the notice may have found, each payment as late as it may have come
  before it, would have paid the instalments it claims (`_Arrears.may_be_paid`, `readings.most_there`; no replay more) —
  where a reading finds it too: one puts the whole of a payment on the day only a refunded part of it came back. Nineteen
  pinned wordings lose it — a golden case, eighteen in tests of `test_payment_allocations`, `test_engine_debts`,
  `test_engine_readings` and `test_payment_two_ends` —, each checked by hand or by the oracle, which now refuses it in a
  file of one debt when no history gives it (none in 60,000 files, half of them with refunds come back; fix round 2 found
  one in 50,000 and closed it, and bounds it in a file of several debts). A file nothing else left undetermined is stated: « réglé » where every history says so
  (`test_a_notice_received_before_our_start_found_no_more_than_what_was_there`). With that bound, older conditions
  of the cause decide nothing and are gone: `readings.uncertain` and the reading's `early` no longer compare the days with
  the receipt's, nor ask whether another payment's ends differ (the same replay on 60,000 files, then on 40,000). Nor is
  the cause said of what lies between two divisions of the payments: no division pays the loan more than the one read with
  all it may take, and in 120,000 files no history gave a « rien n'était dû » said for that alone. It is still said of what
  lies between the dates of payments read together, where it may be true (the last case of
  `test_a_payment_that_left_beside_one_not_all_there`). In a file of several debts it was still said too often (81 of
  the 5,983 files that said it): fix round 2. « Réglé ou non » stays the wider words (review round 12).
- Found by the round's own campaign (two files of 72,000, on `92b16be` too): **a payment allocated again was not read beside
  what waited of it** (medium). 1 200,00 € of 16/09, allocated here; the bank takes 50,00 € back on 18/09, then 150,00 €,
  nothing being allocated, on 22/09; the 1 000,00 € left are allocated after, of 18/09 in the ledger. « Réglé » was said,
  18 890,92 €; but the 150,00 €, here from the first day, may have paid 150,00 € of #39, unpaid once gone on the delay's
  last day, the 1 000,00 € having found only the rest: undetermined, 18 703,58 €. What a payment still has here on the last
  day, dated after its first day, is among the days that may have found less to pay (`readings._Money.crossed`;
  `test_a_payment_allocated_again_may_have_come_beside_what_waited_of_it`).
- Found by the round's own runs: **the pending marks' first question could read every loan of the servicer** (medium; « keyed
  whatever the statistics » not held, `test_pending_reads_integration` red on a stack already used; M3b-4 had found it too).
  `private.engine_mark_pending_files` asks, at each statement that writes a payment, a candidate or a direct payment,
  whether the servicer has a file of a pack that reads pending money. On an `account` last analysed at three files, or taken
  for empty, the planner built a bitmap of `account_pending_reading_idx`: 10,505 entries for one answer. The index is on an
  expression no other index holds, and the function builds no bitmap (M3b-4's migration, here as `20261211090700`): one
  entry, in the five states of statistics the test plants.

**Fix round 2 on the stack** (2026-12-29, on `f0e8b38`: six findings, two medium, four low; each reproduced or checked
against the code first, all fixed, tests first; no migration; two founder questions, 39 and 40; one decision more read). Two
defects its own runs found are fixed too (the last two lines). On the final engine 140,000 random files read by the tests'
oracle: no outcome stated against a history.

- **new:notice-before-a-rescheduling-read-on-its-table-said-nothing-due** (medium): the engine keeps a loan's last table
  only. A notice received before the rescheduling that put it in place was read on it: #39, 925,35 €, unpaid when the
  notice of 15/09 came, an acceleration of 30/09, a rescheduling of 20/10 and its table, first due on 20/11 — « aucune
  échéance n'était impayée à la réception » was said, 19 628,93 €. An acceleration dated before the rescheduling, ours or
  the tape's, ended the table then in force, whichever way it goes, never the one agreed since: it is not read, a note of
  its own names the rescheduling, says that our data do not tell what was unpaid then, « à vérifier »
  (`acceleration_before_table`), and the table's instalments fall due: same figure (golden
  `pack-notice-before-rescheduling-table`; through the database,
  `test_a_loan_rescheduled_is_not_computed_on_the_table_the_rescheduling_replaced`). One dated since that rests on a notice
  received by the rescheduling's day is not counted, the cause naming it and asking for a notice received since
  (`notice_before_table:<receipt>:<the rescheduling>`, `replay._Run._before_table`; golden
  `pack-acceleration-after-rescheduling-old-notice`); on that very day nothing recorded tells which came first. Another
  notice received by then, whose delay ran past the acceleration's own notice's, makes it undetermined for the same reason
  (`pack-other-notice-before-rescheduling-table`), as one complied with would defeat it (founder question 32). Founder
  question 40, OQ-108: CA Versailles, 16 oct. 1998, 1996-6571, held that a lender who had agreed to
  reschedule a personal loan could not rely on an acceleration while its borrowers performed the agreement; no text read
  decides where they do not, nor for a professional loan.
- **new:professional-file-rescheduled-without-its-table-claimed-on-the-contract-s** (medium): a rescheduling recorded with
  its document, its own table not imported, changed nothing: the contract's table was read on, « à jour », 19 976,34 € at
  2026-03-31 with 415,87 € of its interest, and an acceleration of 05/01/2026 counted on instalments the agreement had
  replaced, 21 131,19 €. M3b-4's rule, reviewed there (its rounds 5 to 8), is brought here for every loan pack
  (`replay._Run._replaced`): from that day nothing more is computed of the loan — schedule's interest, late or legal
  interest, indemnity, capitalisation, accelerations — but the imputation of payments on what was due the day before, the
  capital not yet due then staying held, and the file is provisional, `schedule_replaced`: 19 694,39 € (goldens
  `pack-schedule-replaced`, `pack-schedule-replaced-payment`; `test_professional_loan_rescheduled.py`). The card says so and
  asks for the table, as the fact form does before the fact is saved; « Conditions » says that the table shown was replaced
  and announces none of its instalments after that day. A table rebuilt from the contract's terms is the
  contract's whatever its first due date (`ScheduleLine.rebuilt`); an imported one due first on the rescheduling's very
  day may be either's: provisional too, a reason of its own (`schedule_same_day_replacement`, golden
  `pack-schedule-same-day-replacement`; founder question 39). `import_schedule` does not change. Measures of
  surendettement and the consumer's forclusion stay M3b-4's.
- **new:card-leaves-a-cause-possible-that-no-history-gives** (low, not closed by fix round 1): in a file of several debts,
  all the money there was put on the notice's instalments, even what named another debt. A fee of 100,00 € due on 01/09; 925,35 €
  of 12/09 naming it, 600,00 € of them taken back by the bank on 17/09; 700,00 € of 18/09 on the loan; the notice of 15/09.
  At most 825,35 € of #39's 925,35 € were paid when it came: « rien n'était dû » is no longer said, and, paid by the
  delay's last day in every history, the acceleration is said « réglé », 18 890,92 € and no longer undetermined, 18 703,58 €
  (`test_what_a_payment_owes_the_debt_it_names_never_paid_the_loan`, to the cent). What the other debts got for sure is
  taken off (`replay._Arrears._elsewhere`: a payment naming only them is all on them, or they were paid when it was booked,
  whoever paid them — but by money gone since), and the instalments must have been payable at the receipt and still on the
  delay's last day, each payment made on one of its dates for both (`_Run._none_due`, `readings.on_one_day`). The oracle
  reads files of several debts too, on fixed seeds
  (`test_nothing_due_is_not_said_where_the_money_there_was_not_enough`: 29 files, each said so on `f0e8b38`). Left: of the files of
  several debts that say it, 1 of 1,250 still does where no history gives it (4 of 858 with refunds come back), for one in
  33 before: each day alone allows it there, no single history does. The outcome is undetermined either way; only the
  words name one possibility too many.
- **new:mutant-survivors-of-this-round-s-code** (low): V27, V23, V28, W9 and W12 are each killed by a row or a test
  (`test_a_payment_allocated_again_since_a_bank_return_is_of_the_return_s_day`,
  `test_a_refund_come_back_before_our_start_is_read_the_day_it_did`, `test_the_loader_says_when_a_refund_was_away`,
  `test_payments_before_our_start_are_booked_in_the_order_they_were_credited`, `calc-cards-schedule.test.ts`).
- **new:mutant-survivor-what-is-read-in-crossed** (low): the term is gone. What the file held of a payment for sure, gone
  since, is read as it was at the least end, on its own days; only what it may have held beside is read at neither.
  The same 140,000 files found no history that needs it.
- **new:professional-prescription-start-of-a-loan-without-a-table-is-the-acceleration** (low): no date
  (`limitation.Unknown`), nor, looked for in the same function, for a loan whose table was put in place while we serviced
  it — the instalments of the one before it are not recorded — or was replaced by one not recorded before an unpaid
  instalment is read (OQ-121).
- Found by the round's own random files (one in 200,000, on `f0e8b38` too): **a payment of two bank dates around a claimed
  instalment's due day was read at the earlier only, another instalment's interest falling due in the delay** (medium). The
  later date was tried only where a payment had had something to spare; but the pack books every instalment's interest
  before the capital, so that from the day another one falls due a payment always has. An instalment of interest alone,
  68,46 € due on 10/09, beside 853,90 € of older capital; 853,90 € valued on 09/09 and booked on 11/09, 68,46 € on 13/10;
  a notice of 15/09, 30 days: « réglé », 18 834,48 €; undetermined, 18 772,03 € (`_Arrears.spare`; golden
  `pack-payment-dates-around-interest-only-due-date`).
- Found by the same files (one in 20,000 of those with refunds come back, on `f0e8b38` too): **an undetermined
  acceleration's words left « réglé » out** where nothing but a refund come back was dated in the delay (low): « aucune
  échéance n'était impayée […] ou l'arriéré n'a pas été réglé », though that money, there from the day it came back, may
  have paid it then. That day is among those that may have (`replay._Run._combined`; « réglé ou non »;
  `test_what_is_stated_of_a_refund_come_back`, seed 7049220).

**Fix round 3 on the stack** (2026-12-30, on `38dd832`: five findings, one medium, four low, and two lows found on M3b-4; each reproduced or checked
against the code first, all fixed, tests first; no migration, no founder question more, 39 says more).

- **new:loan-rescheduled-again-before-the-recorded-table-s-first-instalment-still-computed-on-it** (medium): any
  rescheduling dated before the recorded table's first due date was taken for the one that put it in place. A loan
  rescheduled on 20/10/2025, that agreement's table imported, due first on 20/02/2026, then rescheduled again on
  15/01/2026: 19 760,47 €, « à jour », at 2026-03-31 (20 787,08 € with an acceleration of 20/03/2026 on the replaced
  instalment); the same of the contract's own table, not due yet, and one rescheduling. The loader says now which
  reschedulings were recorded since the loan's current table was imported (`Facts.since_import`: `schedule_line` and
  `account_event` keep when each was recorded, no migration): one of them is read as the table's replacement, whatever its
  first due date, until a table is imported after it — `schedule_replaced`, 19 560,47 € — unless it is older than the one
  that put the table in place (`replay._Run._window`; golden `pack-rescheduled-again-before-first-instalment`; through the
  database, `test_a_loan_rescheduled_again_is_not_computed_on_the_table_imported_before_that_fact`). Nothing recorded says
  that ops imported that very agreement's table before they recorded the fact, or corrected its date since: the table is
  asked for again (claims less), an acceleration dated before the fact is not read (`acceleration_before_table`, never
  « aucune échéance n'était impayée »), and the words changed with it: « à importer », « même s'il l'a été avant
  l'enregistrement de ce fait », never « n'est pas importé », on the card, in « Conditions » and on the fact form, which
  says too that a table already recorded of a later rescheduling stays. Found in the same words: of two reschedulings
  recorded one after the other, the card asked for the first one's table, which, imported, was read as the last one's,
  « à jour »; it asks for the last one's now, as the import form does, which says how an imported table is read.
- **new:nothing-due-left-out-when-another-loan-s-instalment-falls-due-on-our-start** (low, fix round 2's): the interest of
  another loan's instalment due on our start itself was counted as owed to a payment made before it, naming that loan, so
  that « rien n'était dû » was left out of what the card says possible. What fell due since a payment was made is no part of
  what it found owed (`_Arrears._owed`); no history of the 853,90 € of 18/08 excludes it now
  (`test_a_payment_naming_a_loan_whose_instalment_fell_due_since_may_have_paid_this_one`). The tests' files never drew an
  instalment on our start: a property does (`test_an_instalment_due_on_our_start_is_no_debt_of_the_day_before`). Of its
  first 15,000 files 12 left it out on `38dd832`; none now, nor of 35,000 others (20,000 of them such files), and no
  outcome is stated against a history.
- **new:prescription-start-read-on-a-table-replaced-before-our-start** (low; displayed nowhere): the estimate from our
  opening kept naming an instalment of a table already replaced on its due day. It stands only for one due before the
  replacement (`replay._Run._first_incident`; OQ-121).
- **new:card-says-days-counted-to-today-when-figures-stopped-at-the-rescheduling** (low): « Les jours avant le […] sont
  comptés » is said only of a file no reason stops (`calc-cards-schedule.test.ts`): each reason stops some figure, or
  all, and says from when.
- **new:mutant-survivors-of-the-second-fix-round** (low): X09, X17, X26, X34 and X35 are each killed by a row, a test or a
  file of a fixed seed (`test_a_notice_complied_with_is_read_after_one_not_read`,
  `test_a_netting_pays_what_it_was_set_against_whatever_the_other_debts_got`,
  `test_what_another_debt_owed_a_payment_naming_it`, seeds 8001597 and 8102491).
- **new:replaced-table-still-announced-when-the-file-was-hors-calcul-before** (low; M3b-4's verifier, the brief's addendum
  of 2026-12-30): « Conditions » took a replaced table from the reasons, which name the first cause that stopped the figures
  alone: on a file judged before its loan was rescheduled it went on announcing the replaced table's next instalments. It
  reads the file's facts now, by the engine's rule (`tableReplacedOn`, `card.ts`), and announces none of them.
- **new:mutant-survivor-until-per-loan** (low; the same): a loan whose figures stop at its rescheduling stops nothing of the
  file's other loans — their interest, what a payment takes, their accelerations —, held by a file of two
  (`test_the_figures_stop_at_a_rescheduling_whose_table_is_not_recorded`).

**Fix round 4 on the stack** (2026-12-30, on `b57e5e2`: one finding, low; tests and texts only: no product code changed, so no
figure, date or word of the card).

- **new:mutant-survivors-of-the-third-fix-round** (low): four mutants of fix round 3's code change an output and passed
  every test, one of them said killed. Each now fails on its row. A rescheduling of the table's first due day, recorded
  before the import, never hides one of the day before recorded since: replaced on 19/02/2026, in the engine
  (`_Run._window`) and on the card (`tableReplacedOn`) alike. « Les jours avant le […] sont comptés » is said neither of a
  file stopped by a missing rate alone nor of one stopped by a judgment alone. A notice received before two reschedulings
  is said before the first of them (`_Run._before_table`). The mutants of the same functions planted again found others,
  each killed by a row too: the interest due the very day a payment was made is owed to it (`_Arrears._owed`); one loan's
  import says nothing of when another's table was imported (`_Run._same_day`); a table put in place on our start's own day
  dates the prescription, and a rule that starts again after an event — no committed pack of this slice has one — reads
  what falls due after it, never what our opening shows (`_Run._first_incident`); the day before which the days are said
  counted is the summary's own, not the page's (`calc-cards.tsx`).

**Fix round 5 on the stack** (2026-12-30, on `8a3d0ae`: four findings, all low, and what the same function held).

- **new:prescription-start-ignores-interest-unpaid-at-our-opening** (low; displayed nowhere): the first unpaid instalment was
  read from our opening's capital alone, so that an interest owed with no capital due named an instalment due after our
  start, or our start. It is now (`_Run._first_unpaid`) the first instalment due by our start whose capital is short,
  or the first of the last ones whose interest makes up the interest owed, whichever comes first: golden
  `pack-seller-accrued-interest-at-receipt` starts on 2025-08-10, #38's day, for 2025-09-10; a table that ended on
  2021-08-20, on that day for 2025-08-20. The seller's declared interest (EU 3.10) is read as instalments', as a notice's
  arrears read it (« an instalment's or none's »: the earlier start). Late or legal interest owed at our opening, or more
  interest than the instalments due carry, comes from an instalment the opening does not name, maybe one paid since: no date
  (OQ-121, founder question 37), until it is paid.
- Found in the same function, each a start later than the real one (claims more): a payment the bank took back since was read
  as having paid its instalment; one the figures count from its value date as made before it was credited (its booking date;
  Cass. 1re civ. 23 juin 1993); one made after an acceleration or a rescheduling dated before our start as made before it
  (`_Run._paid`); and a sum booked between two due dates (a correction) as unpaid from the next one only.
- Against M3b-4's own reading (`559fe95`, `_walk`), which replaces this one when that slice is put on this head: on its
  5,000 random professional files the start differed on 355, on 347 now, and on none, nor on 26,000 others with interest
  owed at the opening, payments returned or credited after their value date, is it later here. Two rules make what is
  left. On 183, the table falls due first on a recorded rescheduling's own day: no date here (founder question 39), its
  first instalment there, which reads such a table both ways. On 164, something was paid after it fell due: here the first
  unpaid instalment stays so while the loan owes anything due (the earlier start, claims less); there it is the oldest one
  the payments, imputed on the oldest first, leave unpaid (Cass. 1re civ. 17 mars 1993, OQ-108). Three by hand agree: 687,98 €
  due on 3 July, 3 August and 3 September 2025, 925,35 € paid on 5 September, are 3 July here and 3 August there.
- **new:first-incident-regularised-unpinned** (low): three mutants of the same function changed an output and passed every
  test: an instalment paid late going on being the first unpaid one, and, of a rule that starts again after an event (no
  committed pack has one), an instalment due on the event's own day, or on our start's. Each fails on its row.
- **new:table-replaced-by-a-later-fact-still-announced-when-one-of-its-first-due-day-came-before** (low; M3b-4's fix
  round): of two reschedulings, the first dated on the first due day of the table imported since, that table may be its own
  or the one it replaced; the second replaced it either way. « Conditions » went on announcing its instalments: they are no
  longer shown (`tableReplacedOn`). Nineteen cases written by hand (`table-replaced.fixture.json`) are read by the engine and
  the loader (`test_card_wiring`) and by the page (`card.test.ts`).
- **new:conditions-asks-for-the-new-table-on-a-file-judged-before-its-loan-was-rescheduled** (low; the same): on a
  professional file judged on 01/10/2025 and rescheduled on 20/10/2025, importing the new table, as « Conditions » asked,
  takes #39's interest from the figures at the judgment: 19 628,93 € become 19 560,47 €, and with an acceleration of
  30/09/2025, 20 610,38 € become 19 560,47 €. The table is asked for only when the calculation asks for it
  (`schedule_replaced`, of that loan); else « ses prochaines échéances ne sont plus affichées ». The import form and the
  effect of a rescheduling say not to import it on a file whose calculation stops before it. (Or on its day: fix round 8.)
- Two mutants M3b-4's verifier planted in that slice's page lived here too, each killed by a row: « Les jours avant le […]
  sont comptés » said again of a file a judgment stopped, a cause that names no loan; a rescheduling read only when it is the
  file's first fact (`calc-cards.tsx`).

**Fix round 6 on the stack** (2026-12-30, on `bd60f5b`: three findings, all low, and what the same function held).

- **new:first-unpaid-instalment-still-dated-too-late-in-three-cases** (low; displayed nowhere): three more starts could be
  later than the real one (claims more), and three found with them. What the loan owes is read with one rule
  (`_Run._first_unpaid`) on any day it begins to owe more than its schedule says, not at our start alone. (1) A capital
  owed beyond the whole of a table a rescheduling put in place, even by one cent, may be the table before's: no date, for
  that table's first instalment. (2) A sum booked since our start (a correction: no screen posts one on a loan) was given
  to the last instalment due, whatever it is worth. It is read, the day it is booked, as the same sum in our opening would
  be: 2 000,00 € of capital booked on 2025-09-01 are of 2025-06-10, for 2025-08-10; 71,45 € of interest booked on
  2025-10-20, more than #40's 65,46 €, go back to #39, 2025-09-10 (fix round 5's own row said 2025-10-10); a late interest
  gives no date. Found with it: a sum booked while an instalment was already unpaid was not read at all; it is, the earlier
  of the two starts kept, unless that instalment is the contract's first, which nothing precedes. Nor was one booked once
  nothing is read any more, from the acceleration on, or the file hors calcul, our servicing ended, the table replaced: it
  is read on the last day read, less what was booked back since (a file accelerated on 2025-09-30, #39 paid, 2 000,00 € of
  capital booked on 2025-10-01: 2025-07-10, for the acceleration's date). A legal interest the file computes itself, on an
  instalment it reads unpaid, is no such sum. (3) A rule that starts again after an event (no
  committed pack has one) reads what our opening owes too (fix round 4 said never), and starts on the first unpaid
  instalment due from the event's day on: #37, 2025-07-10, for #38 after an event of 2025-07-01. Found with it: an
  instalment due on the event's own day may have fallen unpaid after it, so it counts, and no later date stands for it when
  it was not read; until now it was read as due before the event.
- Checked on 30,000 random files (corrections of every size, tables put in place, events a rule starts again from) against
  `bd60f5b`: no total moves, and no start both give is later. And against two rules of its own, which none breaks now: a sum
  booked on a day gives the start of the same file taken over that day, or the one it had if that is earlier (14,687
  files; 796 of 2,943 broke it on `bd60f5b`); one booked once nothing is read any more gives the start of the same file
  with that sum on the last day read, or in our opening when that day came before our start (14,804 files; 414 of 2,950).
- **new:mutant-survivors-of-the-first-unpaid-instalment** (low): four mutants of the same function changed an output and
  passed every test. Each has its row (`test_the_first_unpaid_instalment_is_read_each_day_a_payment_or_a_credit_moves_it`):
  an interest paid, then taken back by the bank; a payment allocated again the day the bank took it back; an instalment
  cleared by a credit note; a file judged before the last instalment our opening owes fell due.
- **new:same-day-reason-asks-for-the-superseded-table** (low; the card): of two reschedulings, the first dated on the first
  due day of the recorded table, the reason asked for the first one's table, which the second replaced too: imported, it is
  read as the last one's, with no reason left to say otherwise (19 936,72 € at 2026-03-31, for 19 704,90 € on the second
  one's). The reason now adds « s'il y a eu d'autres réaménagements depuis, importez celui du dernier », whichever table the
  recorded one is; and « Conditions », which said of that file that its table was replaced without asking for the new one,
  asks for the last one's. (Unless the file stops being computed before it: fix round 7.)

**Fix round 7 on the stack** (2026-12-30, on `6b07d10`: two findings, both low, texts only: no figure moves).

- **new:last-table-asked-for-on-a-file-stopped-before-the-last-rescheduling** (low; the card): on a file stopped between two
  reschedulings, by a judgment for example, the card asked for the last one's table. That table gives nothing before the
  stop and replaces the one that does, with no reason left to say so: rescheduled on 2025-10-20 and on 2025-12-05, judged on
  2025-11-15, 19 658,27 € are computed on the first one's table (19 560,47 € and the interest due on 2025-11-05, 19 560,47 €
  x 6 % / 12 = 97,80 €), 19 560,47 € on the last one's
  (`test_a_file_stopped_between_two_reschedulings_needs_the_first_one_s_table`). Both reasons (`schedule_replaced`,
  `schedule_same_day_replacement`) and the effect of a rescheduling on the fact form, which said the same, now ask for the
  last one's « depuis et avant l'arrêt éventuel du calcul »; « Conditions » names the day: « le tableau du dernier
  rééchelonnement daté avant le 15/11/2025, jour où le calcul s'arrête, est à importer ». Found with it: where the first one
  is dated on the recorded table's first due day and the file stops before the next one, that table may already be the one to
  import: « Conditions », which asked for one all the same, asks for none, the reason saying when there is one. On 4,000
  random files of one to three reschedulings, most of them judged, a table was asked for on 2,420: imported, it left no
  reason asking for another, and never gave less than the last one's (more on 391). The end of our servicing stops the
  figures too; nothing records one yet (`claim_ownership_period.valid_to`) and the card does not hold it: the reasons'
  words cover it, « Conditions » does not.
- **new:oq-121-says-a-correction-is-never-the-last-instalment-due-s** (low): OQ-121 said that a sum a correction adds is
  never read as the last instalment due's. One no larger than that instalment is: a cent of capital booked on 2025-10-20,
  #39 and #40 paid, is of 2025-10-10, #40's day
  (`test_a_sum_booked_since_our_start_is_read_as_our_opening_would_show_it`). It says what the code does: never given to
  that instalment whatever it is worth.

**Fix round 8 on the stack** (2026-12-30, on `d03e448`: one finding, low, texts only: no figure moves).

- **new:forms-ask-for-the-table-of-a-rescheduling-dated-the-day-the-file-stops** (low; the import form and the fact form):
  a file is hors calcul from its judgment's own day, so one rescheduled that same day is computed to the end on the table it
  had, as the calculation and « Conditions » already said; the two forms warned against importing the rescheduling's own
  only where the file stops before it. Rescheduled and judged on 2025-10-20: 19 694,39 € on the contract's table (#39's
  interest, 19 560,47 € x 4,2 % / 12 = 68,46 €, and #40's, 18 703,58 € x 4,2 % / 12 = 65,46 €), 19 560,47 € once its own is
  imported, the judgment the only reason both times
  (`test_a_file_judged_by_the_rescheduling_s_day_keeps_the_table_it_replaced`). They now say « avant ce rééchelonnement ou
  le même jour » and « ce jour-là ou avant ».

**Fix round 9 on the stack** (2026-12-31, on `9442e14`: one finding, low; tests only: no product code changed, so no figure,
date or word of the card).

- **new:mutant-survivors-of-the-day-the-figures-stop** (low): six mutants of what stops the figures (`replay.py`) change an
  output and passed every test. Each now fails on its row (`test_professional_loan_rescheduled.py`). Of two loans judged on
  2025-11-15, one rescheduled that very day or never, the other on 2025-10-20 without its table: the other's reason is said
  and its figures stop there, 39 451,23 € (39 513,68 € with #41's 62,45 € read on a replaced table). A judged file says no
  capital held any more. Judged on 2025-10-01, our servicing ended on 2025-12-01, or the reverse, and rescheduled between
  the two: the earlier day stops the figures, 19 628,93 €, the judgment the only reason (19 694,39 € on the later). Our
  servicing alone ended on 2025-10-10: #40, due that day, is not read, 19 628,93 € (19 976,34 € with the instalments
  since); and that end is a posting date (design §9.1). Nothing records an end of servicing yet, so these last two show on
  no file today.
- The mutants of the same functions planted again found nine others, all of the posting dates (`_posting_dates`, read by
  the posting plan alone, which nothing runs before M3c-1), that passed the tests of that plan: our start left out, or a
  payment's return, a charge, a capitalisation, an owner's start; a charge held let in; a date before our start or after the
  day computed. One row kills them (`test_the_posting_dates_are_the_recorded_facts_from_our_start_to_the_day_computed`).

**Fix round 10 on the stack** (2026-12-31, on `3ef4f12`: one finding, medium, found by M3b-4's last fix round, and what the
same functions held).

- **new:nothing-due-stated-where-one-division-says-paid** (medium; a reason said, no figure): of a debt that is not the
  notice's, a payment made before our start finds what was due on its day, and what fell due since. The divisions are
  followed on amounts, but the part due since was taken as the first division replayed had left it, and that replay counted
  it by component, on what the pack books (interest first). In another division the payments before it left another part: the
  division replayed was then not the one read. In cents, days counted from our start (random file 73971): the loan owes 2,
  its notice received on day 12; another loan 1, then 1 on day -3 and 6 on day 0; 4 come on day -5, 5 on day -1, 6 on day 12,
  naming no debt. The 4 on the loan first, « rien n'était dû ». The 4 on the other loan, the 5 find 4 of it left and pay the
  notice's loan 1 of its 2: a cent was unpaid at the receipt, paid since, « réglé »; they were replayed as 3 and 2, nothing
  unpaid either. One rule now, in the replay (`_Run._since`) as on amounts (`debts.Payment.newer`): what was paid before went
  on what was due first (C. civ. 1342-10 al. 2 « […] A égalité d'intérêt, l'imputation se fait sur la plus ancienne […] »),
  whatever the pack books it on, so what is left of the part due since is as much of it as the debt still owes. No order of
  the components leaves less of the older sums to pay first, so no division is left out
  (`test_what_a_debt_owes_since_is_counted_in_each_division`,
  `test_what_an_early_payment_finds_due_since_is_what_those_before_it_left`). Naming both parts in every full payment, tried
  before, stays wrong (109769, in the same test).
- Found with it, in the same functions. (1) What a payment naming the loan and that debt may leave of the debt to the next
  ones was sought within what was due on its day, not within all it owes: in one of 40,000 random files of four payments, two
  of them taken back by the bank, every end said unpaid where one division says paid
  (`Debts._levels`; `test_what_another_debt_owes_since_is_left_to_the_payments_that_name_it`). (2) Of a payment's
  allocations held at once, one gone by our start was still counted in the way of one that stays, in the replay but not in
  the divisions (`_Run.run`).
- What holds it: each division is replayed as it was followed, payment by payment
  (`test_each_division_is_replayed_as_it_was_followed`; on `3ef4f12`, about one in 100 was not, in files of several payments
  made before our start); and the divisions of such payments, read on a model file against every one of them to the cent
  (`test_the_ends_say_as_every_division_of_payments_made_before_our_start`).
- The brute force itself read one history no ledger gives: 4 of a payment of 7 refunded and come back unpaid on day 3, the 3
  others booked on day -1 and valued on day 4, it had all 7 come on day 3, and « nothing due » with them. What did not leave
  is read on one of its own two dates (`test_what_never_left_did_not_come_back_with_a_refund`); the engine already did.
- **Campaigns** on this code, the brute force of `test_payment_two_ends.py` on files with an instalment of another debt due
  on our start: 150,000 files (their seeds drawn by `random.Random(3001)`) and 150,000 with a refund come back (3002): no
  statement contradicted, no possible outcome missing from the words. (A file past the nine replays, or of several loans
  with money waiting, states nothing; words that name every outcome miss none.) None on 150,000 more with a refund
  come back (3004), nor on 100,000 files of two or three payments never taken back, most of them made before our start
  (2 of 6,000 were on `3ef4f12`).
- **What moves** on those 300,000 against `3ef4f12`: the outcome of 13, the words of 58; the figures of the 4 « impayé »
  below alone, their acceleration no longer counted.
  - « Rien n'était dû » on 3, now undetermined: one division leaves the notice unpaid.
  - Undetermined on 5, « rien n'était dû » now, as every division says: the other end was no division. In cents (4190196312):
    the notice's loan owes 3; another 2, 4 more on day -5 and 5 on day 0 (3 of them interest); 3 come on day -7 naming no
    debt, 1 on day -3 and 5 on day -2 naming both. On the other loan first, the 3 and the 1 leave 2 of its 6 due on day -2,
    and the 5 pay them and the loan's 3. The replay had put the 3 on the interest of day 0 and found 5 to pay before it.
  - « Impayé » on 4 and « rien n'était dû » on 1, now undetermined though every division agrees: a division more to read
    takes the 4 past the nine replays; on the last the division read apart is one of a date no history has (the two ends of
    round 12). So 8 files of 300,000 become undetermined.
  - The words: 42 of the 58 are the number of replays a file past the nine would take, 12 go past the nine or come back
    within them, 4 say or no longer say that the imputation decides.
- **Mutants**: 25 on the changed lines, all killed. **Cost**: on files of one or two debts, 0.1 % more function
  calls a replay than `3ef4f12`, none more on the golden cases nor on the nightly benchmark's file (14,779 for 14,805); 0.6 to
  1.1 % more on files of several debts paid before our start.

## Decision — Consumer instalment loan (M3b-4)

Plan `docs/design/m3b-4-plan.md` (its §1 the reading table, every text and decision read on LibreJustice on
2026-12-12; its §10 the founder questions 1–12 with their defaults, each built). Two generated migrations
(`make rule-packs`): `20261213090000_rule_pack_consumer_instalment_loan_consumer_credit_ccd2_20261120_r1.sql` and
`20261213090100_rule_pack_consumer_instalment_loan_consumer_credit_pre_ccd2_20161001_r1.sql`; no hand-written
migration then (one since, `20261213090200`: « on M3b-3's final head » below; M3b-3's
`private.pack_reads_pending`, the loader's schedules and money pending, and M3a-3's whitelist and capitalisation guard
already name both consumer regimes). The M3b-3 readings of an acceleration's notice (brief B2),
money pending (B3), the card (B6) and the loan fact form (B7) apply unchanged.

### The committed packs — TO VALIDATE

`consumer_instalment_loan.consumer_credit_pre_ccd2` 2016-10-01 r1 and `consumer_instalment_loan.consumer_credit_ccd2`
2026-11-20 r1. No `rule_pack_validation` row, `SIGNOFF.yaml` unsigned: every figure is « Calcul indicatif — barème à
valider ».

- **The regime by contract date** (ord. 2025-880 art. 99, read 2026-12-12: « I. - La présente ordonnance entre en
  vigueur le 20 novembre 2026. » · « Les contrats de crédit en cours au 20 novembre 2026 restent régis par les
  dispositions […] dans leur rédaction antérieure […] »): the pre-CCD2 pack covers contracts from 2016-10-01 (ord.
  2016-131 art. 9) **before** 2026-11-20 — the schema's new `coverage.contract_date_before`, read by
  `rules.hors_calcul` —, the CCD2 pack those from 2026-11-20; outside, hors calcul `outside_coverage` from our start.
  Boarding already assigns the regime by the same day (`ccd2_from`, `>=`): a contract of 20 November 2026 is CCD2,
  whether it was « en cours » that day being for counsel (OQ-10 updated; the packs compute alike, so nothing turns on
  it).
- **The CCD2 pack is a copy** (OQ-10's default): L312-38, L312-39, L312-40, D312-16 and R312-35 have no CCD2 version on
  LibreJustice; its interest forfeiture cites L341-4 (from 2026-11-20), L341-8 being the overdraft's from that day.
  `test_consumer_pack` checks the two packs' `compute_view` equal but for their coverage.
- **What it computes** (design §7.5): the schedule's interest until a counted acceleration or an admissibility; late
  interest at the loan's rate on the capital only from the day after a counted acceleration (L312-39; OQ-4, OQ-62);
  D312-16, 8 % of the capital remaining due after the last instalment due at the acceleration, once, after a notice, by
  the contract's clause, never for an acceleration before our servicing start, never twice; nothing else (L312-38); no
  capitalisation (Cass. 1re civ. 9 févr. 2012); hors calcul: measures (L733-1), an interest forfeiture, a judgment, a
  judge's reduced rate or capital first, a variable rate (`rate_type` required, `allowed: [fixed]`).

### Validators (each with its named error and a failing fixture)

| Rule | Error | Fixtures |
|---|---|---|
| R312-35's two restarts exactly; a court claim interrupts a forclusion (C. civ. 2241), never restarts it — `FORCLUSION_RESTARTS` loses `court_claim_filed` for every pack | `forclusion_restart` | `r11_consumer_forclusion_court_claim_restart`, `r11_consumer_forclusion_one_restart` |
| R312-35's two anchors exactly (the first unregularised incident, the non-payment after termination) | `forclusion_anchors` (new) | `r11_consumer_forclusion_one_anchor`, `r11_consumer_forclusion_three_anchors` |
| two years citing R312-35 | `statutory_constant` | `r07_consumer_forclusion_five_years`, `r07_consumer_forclusion_without_r312_35` |
| the contract-date cut of ord. 2025-880 art. 99 | `ccd2_cut_off` (new) | `r14_consumer_pre_without_cut`, `r14_consumer_ccd2_before_cut` |
| a charge's seller skip names its own indemnity; D312-16 has one | `seller_skip` (new) | `r06_consumer_d312_16_skip_names_another`, `r06_consumer_d312_16_without_its_skip` |
| (review round 1) exactly one R312-35 forclusion | `forclusion_required` (new) | `r11_consumer_forclusion_missing` |
| (review round 1) D312-16 by the contract's clause; never for an acceleration before our start (D8) | `statutory_indemnity_amount`, `indemnity_frequency` | `r06_consumer_d312_16_without_its_clause`, `r06_consumer_d312_16_before_our_start` |
| (review round 1) measures and a variable rate hors calcul; `rate_type` never allows `variable` | `consumer_hors_calcul` (new) | `r03_consumer_measures_computed`, `r03_consumer_variable_rate_computed`, `r03_consumer_variable_rate_allowed` |
| (review round 1) the pre-CCD2 pack from 2016-10-01 (ord. 2016-131 art. 9) | `ccd2_cut_off` | `r14_consumer_pre_from_2015`, `r14_consumer_pre_without_its_start` |

The M3a-2 consumer fixture gains the cut (`coverage`); `test_rule_pack_format`'s case that loaded a forclusion
restarted by a court claim now expects it refused (the deliberate change).

### The forclusion (C. conso R312-35; `limitation.dates` takes the replay's `forclusion` start)

- **The first unregularised incident** (`replay._walk`): a schedule due date, never a cash date; the arrears at the
  end of the day read (the capital due by the schedule, the schedule's interest échu and the seller's declared
  interest, unpaid) imputed on the oldest instalments (CA Paris 26 oct. 2023; CA Paris 1er déc. 2022 counting whole
  instalments): the oldest instalment they still cover, walking back from the last due — before our start too (the
  opening estimate), never before the restart or replacement that put the table in place. A payment pays its instalment
  from its own date — a bank payment's booking date, the credit on our account (Cass. 1re civ. 23 juin 1993), whatever
  earlier value date the figures read (B4); a payment before our start from its own date, never our start (B2) — and a
  payment later returned never did (OQ-118, the card says so: `forclusion_returned_payment`); an instalment due on the
  day read counts. What our opening owes is read both ways, the earlier date kept: by component and as one sum (OQ-121;
  « on M3b-3's final head » of 2026-12-30 below). Hypothesis properties check the walk-back against brute-force
  oldest-first imputations, with both bank dates, on a day before our start and from any opening. The anchor is the same
  for the professional loan's prescription (OQ-107): the M3b-3 golden cases are unchanged.
- **The schedule's window**: the latest version, read only after the replacement (a recorded rescheduling, plan or
  measures) dated before its first due date and before the first dated on or after it — a replaced schedule is never
  read past its replacement; the base incident is read the day before the loan's first acceleration, the schedule's
  replacement, hors calcul or the servicing end. The figures too (review round 5, `replay._replaced`): from a
  replacement whose own table is not recorded, nothing more of the loan is computed — its schedule's interest, late
  interest, charges, capitalisation, its accelerations (not judged: their readings would read the replaced table's
  arrears), the capital not yet due (none held: every payment imputes, claims less) — and the file is provisional
  (`schedule_replaced`, since the replacement, its kind in the detail), on every loan pack; nothing is said where the
  file is hors calcul or our servicing ended by then (measures always make it hors calcul). A replacement dated on the
  recorded table's first due date may have put it in place or replaced it on its first day (review round 7, founder
  question 19; round 6 read it as put in place): both readings are made, the figures read it as replaced
  (`schedule_same_day_replacement`), the forclusion gives a date only when both readings give it (none as they stand:
  `forclusion_start_unread` `<kind>:same_day`), the professional prescription reads it as replaced, as the figures do
  (M3b-3's founder question 39; the earliest incident either dated, until its final head). A table rebuilt from the contract's own terms
  (`ScheduleLine.rebuilt`, the loader's rebuild when none is imported) is the contract's: every recorded replacement
  replaces it, whatever its day, never read both ways (review round 8). A reading cut before through without an
  incident — the table replaced, the file hors calcul, our servicing ended — is no « none »: unread from the earliest day
  its incident could fall on, unless the acceleration comes first (review round 8: `forclusion_incident_unread` for the
  base reading, `limitation.Unknown` for the prescription, OQ-121). A replacement the tape alone reports on or
  before the recorded table's first due date leaves the forclusion's start before it unread (review round 8,
  `_tape_floor`, OQ-120); one on a recorded replacement's day and of its kind is that agreement, not the tape's alone
  (`_tape_replacements`, review round 9).
- **Restarts**, in date order: the first recorded rescheduling (a second, or one after a rescheduling known from the
  tape: note `forclusion_second_rescheduling`) and each plan or measures decision, dated before the loan's first
  acceleration of any source (Cass. 1re civ. 1er oct. 2014; on its very day or after one the run does not count, the
  default « à vérifier », OQ-112; note `forclusion_restart_after_acceleration` with the acceleration's date and state);
  none once the forclusion is acquired (OQ-112; CA Rennes 26 janv. 2024, CA Lyon 26 juin 2025; note
  `forclusion_restart_after_acquired`, stopping the later ones) — acquired once the incident still runs at the end of
  the forclusion's uninterrupted last day, and never before two years from the contract's date (no instalment falls
  due before it); when a recorded court claim interrupted it (C. civ. 2241) before its uninterrupted last day and the
  restart comes after that day, its acquisition depends on the instance's end and outcome (2242, 2243), which no event
  records: never called acquired, the earlier start kept (note `forclusion_restart_during_instance`, founder question
  17; review round 2, LAW-2) — on the table in force before the restart only: on any other, no date whatever the claim
  (review round 3). « Tout délai expire le dernier jour à vingt-quatre heures. »
  (CPC [642](https://librejustice.fr/norm/fr/code-de-procedure-civile/642) al. 1, version of 1976-01-01, read
  2026-12-13): a restart on that day still counts, one the next day does not, on a Sunday as on a weekday — CPC 642 al. 2 (« Le
  délai qui expirerait normalement un samedi, un dimanche ou un jour férié ou chômé est prorogé jusqu'au premier jour
  ouvrable suivant. ») is not applied to the forclusion (claims less; TJ Poitiers 13 janv. 2026 by analogy with Cass. 2e
  civ. 7 avril 2016, 15-12.960, read 2026-12-13; OQ-119, « à vérifier »), as L313-3's step applies it (§ « Rates »)
  but no prescription or forclusion does. Whether it was acquired is read on the table in force before the restart; when
  the table recorded is not that one (or was replaced, or the file was hors calcul by then), no forclusion date is
  given (note `forclusion_start_unread`, founder question 13), never « no incident » nor the acceleration in its place.
  A restart whose own table is not the one recorded (or after which the file is hors calcul, as measures make it, or
  whose table was replaced before an incident is read) keeps the earlier start only when it is an incident read before
  the restart (the first incident after it is later: claims less), else gives none — never the acceleration after the
  restart, which may come later than that incident (review round 4) — (note `forclusion_restart_unread` with its cause
  and `kept`/`none`, « à vérifier »); a restart before our start is read on
  the table it put in place, from it, only when the contract is at most two years old at it (note
  `forclusion_restart_before_start` with the contract's date); otherwise the days before it, on the contract's table,
  cannot be read and no date is given (`forclusion_start_unread`, founder question 13; review round 2). A restart on or
  before our start whose own table is not read gives no date either unless the contract is at most two years old at it
  (review round 5) or the first instalment of the contract's own table, rebuilt from its terms, is at most two years
  before it (review round 7: the walk dates no incident before it; review round 8: an imported table names no
  agreement, the two years from the contract's date, `contract_before_start`): no day of ours precedes it, and the opening, after it, read on the
  table before it is no reading of those days — the opening estimate is used only when no restart precedes our start
  (note `forclusion_start_unread` `<kind>:before_start:<that first due date>`; after a first restart read on its own
  table, the two years run from the first instalment of the table it put in place, `<kind>:<cause>:<that first due
  date>:<its date>:<its kind>`, review rounds 6 and 7). A line that is not a loan (a judgment head, an instalment line without a
  table of its own) gets no date, its note saying so (`forclusion_start_unread` `not_a_loan`; review round 5). A loan without
  any schedule (none imported, none the terms rebuild) gives no date either, whatever its restarts (note
  `forclusion_start_unread` with `schedule_missing`, never the acceleration's date nor a restart's table said read;
  review round 3; the restarts' notes that read no table — the tape's, a second rescheduling, one after the
  acceleration — are still written: review round 4). Tape events never restart (brief B8; note `forclusion_tape_fact`). Prescriptions
  keep the latest restart.
- **Interruption**: a recorded court claim only (C. civ. 2241; the end a lower bound while the instance lasts, 2242);
  an acknowledgement never (2220).

### `notice_delay_not_assessed`, D312-16's base

- For the consumer regimes (`packs.DELAY_NOT_ASSESSED_REGIMES`: Cass. 1re civ. 29 mai 2024 applies the unfair-terms rule
  of consumer contracts) each acceleration **the run counts** carries its notice's delay, never judged (OQ-61); never
  hors calcul, after the servicing end, outside coverage, in a probe. The card hides it when the same summary no longer
  counts that acceleration (an `acceleration_*` reason for the loan), the file is hors calcul, or the note is after
  `as_of` (`cardLines`).
- D312-16 bears on the lower of the schedule's capital after the last due instalment and the loan's principal then (a
  prepayment lowers it); a base of 0 gives no line (note `indemnity_base_nil`), nor does a percentage that rounds to
  0,00 € (note `indemnity_rounds_to_nil`, every pack; the posting plan never writes an entry without lines).

### The card and the fact form

- New notes worded (`card.ts`, `test_card_wiring`): the delay, the D312-16 base and rounding, the forclusion notes
  (each with what the facts are: the acceleration's date and state, the cause and whether a date is kept, the tape, a
  returned payment); the seller skip, the L722-14 bar and a clause « non » / not recorded worded for the D312-16
  indemnity, never the €40's; a missing contract rate or rate type worded as what to record; a contract outside a
  pack's span with its date.
- Fact form (OQ-113, OQ-115; review round 1, UI-9): « Rééchelonnement », shown whole in the select (fact rows too: the tape's are
  never « conclu entre les intéressés »); on a consumer loan only, dated « Date de conclusion de l'avenant entre les
  intéressés », its pièce « Avenant signé entre les intéressés (pièce du dossier) » (required, as every fact's), and
  measures dated « Date à laquelle les mesures s'imposent (adoption du plan, mesures imposées ou décision du juge leur
  conférant force exécutoire) »; the effects say only the first rescheduling, before any acceleration, moves the
  forclusion, read on the table it puts in place (« importez ce tableau »), and never the commission's recommendation
  (Cass. 2e civ. 8 juin 2023).

### M3b-4 « consumer instalment loan » review round 1 (2026-12-13)

Thirty findings (13 medium, 17 low), each fixed tests first (each new test red on `469bfd4`, green after), each fix's mutant
re-planted and killed (`test_engine_forclusion`, the golden cases, `test_rule_pack_format`, `card.test.ts`):

- **LAW-1** (medium): the packs' notes and PROGRESS described three texts falsely; Cass. 1re civ. 29 mai 2024 now gives
  the notice of 30 March 2018 and the acceleration of 5 June 2018; ord. 2016-131 art. 9's note names old art. 1152 (the
  penalty clause) and 1154 (capitalisation); PROGRESS says what Cass. 2e civ. 8 juin 2023 holds. r1 fixed in place
  (unmerged), migrations regenerated; `test_the_packs_notes_describe_each_decision_as_it_holds`.
- **LAW-2** (medium): whether the forclusion was acquired before a restart now counts the recorded court claims (C. civ.
  2241, `limitation.interrupted_end`, shared with the lines); the note's date is the interrupted end, as the line's.
- **LAW-3** (medium): a day the recorded table cannot say before a restart, or a base start it cannot read, gives no
  forclusion date (`forclusion_start_unread`, founder question 13), never « no incident » nor the acceleration; a
  restart within two years of the contract's date needs no reading (no instalment precedes the contract).
- **LAW-4** (medium): a restart on the acceleration's own day is never called « postérieur » (« du même jour », « à
  vérifier »).
- **LAW-5** (low): CA Rennes 26 janv. 2024 and CA Lyon 26 juin 2025 cited on OQ-112 (plan §1, COMPLIANCE, the packs'
  forclusion).
- **LAW-6** (low): CPC 642 al. 2 set aside for the forclusion, with its reason (OQ-119; the card names it when the last
  day is a Saturday or a Sunday); a weekday boundary test.
- **LAW-7** (low): validators `forclusion_required`, `consumer_hors_calcul`; `statutory_indemnity_amount` (the clause),
  `indemnity_frequency` (before our start) and `ccd2_cut_off` (from 2016-10-01) extended; nine failing fixtures.
- **LAW-8** (low): L733-1 read in its 2016-07-01 → 2017-12-31 version too (pre-CCD2 pack, plan §1).
- **LAW-9** (low): every cut an ellipsis alone marked in the engine's sources is « […] »; guard `test_quote_cuts.py` (red on 469bfd4).
- **ENG-1** (medium): the opening estimate always applies, bounded by the restart: a restart before our start no
  longer moves the start later (golden `pack-forclusion-restart-before-start`: 2025-07-20).
- **ENG-2** (medium): a bank payment pays its instalment, for the forclusion, from its booking date (golden
  `pack-forclusion-booked-after-acceleration`, a property with both dates).
- **ENG-3** (medium): a day before our start reads the payments made by then only (goldens
  `pack-forclusion-start-day-payment`, `pack-forclusion-pre-start-payment`, a property); payments before our start
  are allocated on it in the order of their own dates.
- **ENG-4** (low): a rescheduling known from the tape makes a later recorded one the second (no restart, note; OQ-120).
- **ENG-5** (low): a reading after a restart that ends before it is unread, never « no incident ».
- **ENG-6** (low): never a charge line of 0,00 (`indemnity_rounds_to_nil`), never a posting entry without lines.
- **UI-1** (medium): the delay note reads the counted acceleration's own notice (`Outcome.event_id`; golden
  `pack-notice-two-accelerations-same-day`).
- **UI-2** (medium): `forclusion_restart_after_acceleration` carries the acceleration's date and state; after one the
  run does not count, or the tape's, « tenu sans effet par défaut, à vérifier ».
- **UI-3** (medium): the rescheduling's effect says the table must be imported, and what happens until then and after.
- **UI-4** (medium): `forclusion_restart_unread` names its cause and whether a date is kept; no « n'en tient pas
  compte » of a date that does not exist (DB test with two imported versions).
- **UI-5** (medium): measures (hors calcul from their day) read as unread (goldens `pack-forclusion-measures`,
  `pack-forclusion-measures-table`).
- **UI-6** (medium): a returned payment and a tape rescheduling or measures are said on the card (OQ-118, OQ-113).
- **UI-7** (low): a missing contract rate or rate type is worded as what to record (golden `pack-rate-missing`).
- **UI-8** (low): `outside_coverage` names the contract's date and the pack's span.
- **UI-9** (low): R312-35's words on consumer packs only, never on a fact row; the kind label « Rééchelonnement »,
  shown whole in the select on a phone and a desktop (« Réaménagement ou rééchelonnement » was still cut there).
- **UI-10** (low): the capitalisation property draws a principal above the capital not yet due (an `@example` of the
  falsifying case); its 1343-2 quote cut « […] ».
- **UI-11** (low): the card's 1343-2 quote cut « […] »; a vitest guard on the card's strings.
- **UI-12** (low): vitest cases kill the card mutants C2, C4, C5, C6, C11.
- **UI-13** (low): tests kill the engine mutants E6, E11, E15, E16 (and E3, E4 through UI-1, UI-2).
- **UI-14** (low): an anchor listed twice is refused by the schema and `forclusion_anchors` (a test pins both).
- **UI-15** (low): the summary's reasons order pinned by a pure test (S3); `engine_db.pending_reading` compared with
  `private.pack_reads_pending` for every committed pack (L1).

### M3b-4 « consumer instalment loan » review round 2 (2026-12-13)

Eight findings (4 medium, 4 low) on `0055568`, each fixed tests first (each fix's new test red on `0055568`, green
after; the tests written only to kill a mutant — the reviewer's survivors, the imputation order of returned payments —
green on both, red on their mutant), each fix's mutant re-planted and killed (`test_engine_forclusion`, the golden
cases, `test_rule_pack_format`, `card.test.ts`):

- **LAW-2** (medium, not fixed in round 1): C. civ. 2242 and 2243 read (version from 2008-06-19): whether the
  forclusion was acquired before a restart is decided on its uninterrupted last day, and when a recorded court claim
  interrupted it, never « acquired » (the instance's end and outcome not recorded): the earlier start kept, note
  `forclusion_restart_during_instance` with the claim and that day (founder question 17 a; golden
  `pack-forclusion-claim-then-rescheduling`, `pack-forclusion-court-claim` changed; `limitation.interruptions`).
- **Returned-payment note misattributed** (medium): each payment returned after the reading day is noted on the
  instalment it was imputed on (oldest first, the payments in the order of the days they paid), the last one in the
  detail when it reached several (golden `pack-forclusion-two-returned-payments`; the card « sur laquelle
  s'imputait »).
- **Pre-start restart acquisition** (medium): a restart before our start whose own table is the one recorded gives no
  date (founder question 13 a), unless the contract is at most two years old at it (`_acquired` reads the window before
  the « nothing to read » shortcut); golden `pack-forclusion-restart-before-start` changed,
  `pack-forclusion-restart-before-start-recent` new; the note carries the contract's date.
- **OQ-115's default stale** (medium): COMPLIANCE OQ-115 states both outcomes (the earlier start kept on the contract's
  table, no date on the measures' own); plan §1 and §5.1 marked superseded by §11.
- **Validator gaps** (low): `consumer_hors_calcul` refuses a measures cause with a `kind` or `any`
  (`r03_consumer_measures_only_with_a_flag`); new `forclusion_interruption` (`r11_consumer_forclusion_not_interrupted`,
  `r11_consumer_forclusion_interruption_missing`).
- **OQ-119 and holidays** (low): the card names OQ-119 for a last day on a Saturday, a Sunday or a holiday (C. trav.
  L3133-1, and L3134-13's Good Friday and 26 December, read 2026-12-13; Easter by the Gregorian computus).
- **Card mutant survivors** (low): vitest cases kill CM1 (a Saturday), CM10 (a missing rate type as a reason), CM11
  (measures after an acquired forclusion).
- **Engine mutant survivors** (low): tests kill V2, V4, V5, V6, V7, V8, V9, V10, V12, V13, V15, V20, V25, V26 (one
  test each in `test_engine_forclusion`, « review round 2 »).
- Found while fixing (low): eleven golden cases cited the plan's « §12 », which does not exist: now « §11 ».

### M3b-4 « consumer instalment loan » review round 3 (2026-12-13)

Three findings (2 medium, 1 low) on `a51729d`, each fixed tests first (the engine finding's new tests red on `a51729d`,
green after; the docs finding's test pins what the corrected sentence states, green on both; the tests written only to
kill a mutant green on both, red on their mutant), each fix's mutant re-planted and killed (`test_engine_forclusion`,
the golden cases, `test_rule_pack_format`, `card.test.ts`):

- **A table said read without a schedule** (medium, new:before-start-note-without-schedule): a loan with no schedule
  (none imported, none rebuilt) gave the forclusion from the acceleration and, after a rescheduling before our start,
  the note « antérieur à la reprise et au plus deux ans après le contrat […] lu sur le tableau d'amortissement qu'il met
  en place » for a contract more than two years old and no table. `_incident` now reads nothing without a schedule
  (`schedule_missing`), and `_forclusion_start` gives no date and one start note, `forclusion_start_unread`
  `schedule_missing` (« le tableau d'amortissement du prêt manque […] ; aucune date de forclusion indicative n'est
  calculée »; founder question 13 a; the restarts' notes that read no table still written before it: review round 4); `forclusion_restart_before_start` is written only once the restart's own table was read. Golden
  `pack-forclusion-schedule-missing` (in the card's fixture), `test_without_a_schedule_no_forclusion_date_and_no_table_said_read`,
  a vitest.
- **OQ-115's court-claim sentence** (medium, new:oq115-court-claim-sentence): COMPLIANCE OQ-115 said a court claim
  before the measures keeps the earlier start; it does only when the table recorded is the one in force before them and
  the measures come after the forclusion's uninterrupted last day. On the measures' own table no date is given whatever
  the claim. OQ-115, INT-14, CALCULATION_RULES, this ADR's restart bullet and plan §5.1's superseded note now say so;
  `test_measures_on_their_own_table_give_no_date_whatever_the_claim` pins both outcomes.
- **Mutant survivors** (low, new:verifier-mutant-survivors): one test each kills E2 (the instance note names the first
  claim), E4 (same-day payments in the figures' order), E5 (a return after `through` not noted), E6 (a payment booked
  after the reading day not noted), E8 (the last instalment read with the payment counted), E17 (a partial payment of
  its first instalment named alone), and the fixture `r03_consumer_measures_only_of_a_kind` kills E14 (a measures cause
  with a `kind`). C6 is equivalent (`NOTE_CODES` is read by tests only): not a bug.

### M3b-4 « consumer instalment loan » review round 4 (2026-12-14)

Five findings (1 medium, 4 low) on `e47df9f`, each fixed tests first (the medium's new tests red on `e47df9f`, pushed
red as `b8b8bc8`, green after; the tests pinning a corrected sentence or written only to kill a mutant green on both,
red on their mutant), each fix's mutant re-planted and killed (`test_engine_forclusion`, the golden cases,
`card.test.ts`: K1-K4 of the fix, C1-C3 of the card, the reviewer's O1 and O15):

- **A later acceleration kept as the start** (medium, new:kept-start-is-a-later-acceleration): with no incident read
  before a restart whose table is not recorded (#30 paid on its day, a rescheduling of 2025-09-20, the acceleration of
  2025-12-10), the « earlier start » kept was the acceleration, dated after the restart: 2025-12-10 → 2027-12-10 and
  « garde le point de départ précédent ». R312-35 al. 2 (read 2026-12-14, version from 2020-01-01) starts it at « le
  premier incident non régularisé intervenu après le premier aménagement ou rééchelonnement […] », unread: the start,
  the earlier of that incident and the acceleration, is never later than the acceleration, so the acceleration's date
  claims more unless they coincide. `_forclusion_start` keeps the start only when it is an incident read before the restart, else
  no date (`forclusion_restart_unread` `<kind>:<cause>:none`), measures too. Golden
  `pack-forclusion-restart-unread-no-incident` (in the card's fixture), `test_an_unread_restart_keeps_only_an_incident_read_before_it`,
  a vitest; the rescheduling's effect on the fact form now says the date keeps only an incident before it (« s'il en
  est un, sinon aucune n'est calculée »); plan §5.1 and founder question 12's premise, COMPLIANCE OQ-115 and INT-14,
  CALCULATION_RULES corrected.
- **OQ-115's « matters in the first outcome only »** (low, new:oq115-claim-matters-only): a recorded court claim
  matters only in the first outcome, after the forclusion's uninterrupted last day — there it changes whether the
  forclusion is called acquired (the note), never the start (review round 5) —; whenever a date is given it interrupts
  it (C. civ. 2241, read 2026-12-14: « La demande en justice, même en référé, interrompt le délai de
  prescription ainsi que le délai de forclusion. »): measures of 2026-06-01, a claim of 2026-01-15, 2028-01-15 instead
  of 2027-09-05. OQ-115 reworded; `test_a_court_claim_interrupts_the_start_kept_before_unread_measures`.
- **The schedule-missing note's remedy** (low, new:schedule-missing-note-remedy): « importez celui du contrat ou
  enregistrez le capital emprunté » named neither the table in force nor what the rebuild needs (`schedule.from_terms`:
  the capital lent, the rate, the term and the first due date, monthly, no deferral; `engine_db._schedules`: a file's
  only loan). The note now says « importez le tableau en vigueur ; à défaut, celui du contrat n'est reconstitué de ses
  conditions que pour un prêt seul au dossier, à échéances mensuelles sans différé, avec le capital emprunté, le taux du
  contrat, la durée et la première échéance »; a vitest. The M3b-3 reason `schedule_missing` on this branch's base
  carries the same words; M3b-3's branch words it by cause since (its `SCHEDULE_MISSING`), taken at this branch's rebase.
- **Mutant survivors O1 and O15** (low, new:r3-mutant-survivors): O1 — the code is kept (without a schedule the
  restarts' notes that read no table, `forclusion_tape_fact`, `forclusion_second_rescheduling`,
  `forclusion_restart_after_acceleration`, are true and still written); the docs that said « one note » (plan §11, this
  ADR's round-3 line, `docs/benchmarks/engine.md`) corrected; `test_without_a_schedule_the_restarts_notes_that_read_no_table_are_written`.
  O15 — a restart on our start's day is not « antérieur à la reprise »: `test_a_restart_on_our_start_s_day_is_not_before_it`
  (the day before is). O6 equivalent, as the reviewer showed.
- **PROGRESS's note count** (low, new:progress-forclusion-note-count): « Eight forclusion notes » now « Nine »
  (`grep -o '_note("forclusion_[a-z_]*"' worker/src/collectoo_worker/engine/replay.py | sort -u` lists nine).

### M3b-4 « consumer instalment loan » review round 5 (2026-12-14)

Seven findings (2 medium, 5 low) on `98086d1`, each fixed tests first (the new tests red on `98086d1`, pushed red as
`1d6c03c`, green after; the tests written only to kill a mutant green on both, red on their mutant), each fix's mutant
re-planted and killed (`test_engine_forclusion`, `test_engine_schedule_replaced`, the golden cases, `card.test.ts`: M1-M16
of the engine fixes, C1-C7 of the card, the reviewer's V2, V3, V9 and V11):

- **A restart before our start kept the opening estimate** (medium, new:pre-start-restart-keeps-opening-estimate): the
  contract's table recorded, a rescheduling of 2025-06-20 before our start (2025-08-20) whose table is not recorded, an
  opening of 4 700,00 € after it: the base reading took the opening on the contract's table (4 700,00 − 4 670,71 =
  29,29 €: #27, 2025-06-05 → 2027-06-05) and `_acquired` read no day (« both before our start (kept: unread) »),
  whereas, nothing paid from 2023, the forclusion ran from 2023-04-05 and was acquired on 2025-04-05 (claims more).
  `_acquired` now says it cannot read a restart on or before our start (`before_start`) once the contract is more than
  two years old at it: no date, note `forclusion_start_unread` `<kind>:before_start:<the contract's date>`; at most two
  years old, the incident read before it is kept (claims less). A restart on our start's day too (the reviewer's V7
  case: 2023-12-05 → 2025-12-05 from a 9 000,00 € opening, now no date; the day after, our start read and the date
  kept). Golden `pack-forclusion-restart-before-start-unread` (in the card's fixture),
  `test_a_restart_before_our_start_on_the_contract_s_table_gives_no_date`,
  `test_a_restart_on_our_start_s_day_on_the_contract_s_table_gives_no_date`, a vitest; the card's and the fact form's
  words (« Quand nos données ne permettent pas d'écarter une forclusion acquise avant le réaménagement (antérieur à la
  reprise, […]) »); plan §5.1 step 1 and founder questions 12 and 13 corrected; COMPLIANCE OQ-112 and INT-14,
  CALCULATION_RULES.
- **The figures read a replaced table** (medium, new:figures-read-a-replaced-table): a recorded rescheduling whose
  table is not imported left the schedule's interest reading the replaced table, unflagged (the reviewer's case: #31-#33's
  20,17 + 19,09 + 18,01 = 57,27 € after the rescheduling of 2025-09-20; the table in force, imported, 20,17 + 19,37 =
  39,54 €). `replay._replaced`: from the replacement's day nothing more of the loan is computed (its schedule's
  interest, late interest, charges, capitalisation; its accelerations not judged; no capital not yet due held, every
  payment imputing), the file provisional, reason `schedule_replaced` (since the replacement, its kind), worded « […]
  le tableau d'amortissement qu'il met en place n'est pas importé ; rien n'est plus calculé du prêt à partir de cette
  date : importez ce tableau […] ». Every loan pack (a rescheduling is a generic fact kind: the professional loan's
  figures stop too); measures make the file hors calcul anyway (no status). Golden `pack-schedule-replaced` (4 288,06 €
  where the replaced table read through 2026-03-10 gives example 1's 4 658,15 €), `test_engine_schedule_replaced`
  (nine tests), the card's fixture; six forclusion cases follow (no capital not yet due noted after the replacement;
  on `pack-forclusion-same-day-rescheduling` the acceleration of the replacement's day is no longer counted, so its
  note reads `not_counted` and no delay note), their statuses now stated; the fact form's rescheduling effect says so on
  both loan packs; the E2E's chip.
- **OQ-115's « changes the start »** (low, new:oq115-claim-never-changes-the-start): a recorded court claim never
  changes the start — it changes only whether the forclusion is called acquired before the restart (the note:
  `forclusion_restart_during_instance` instead of `forclusion_restart_after_acquired`), and interrupts any date given
  (the reviewer's eight runs all start on 2025-09-05; 2027-09-05 becomes 2028-01-15). COMPLIANCE OQ-115, the round-4
  line below, PROGRESS and `test_a_court_claim_interrupts_the_start_kept_before_unread_measures`'s docstring reworded.
- **A forclusion note on a line that is not a loan** (low, new:forclusion-note-on-non-loan-items): a judgment head or an
  instalment line without a table of its own got `schedule_missing` (« importez le tableau en vigueur […] »), a remedy
  `import_schedule` (loan principals only) cannot take. R312-35's first incident is read on a loan's table: such a line
  gets no date and its own note, `forclusion_start_unread` `not_a_loan` (« cette ligne n'est pas un prêt, et seul le
  tableau d'amortissement d'un prêt le date »); a line with a table of its own is read as a loan, as `_loans` reads it.
  `test_no_forclusion_is_read_on_a_line_that_is_not_a_loan`, `test_a_line_with_a_table_of_its_own_is_read_as_a_loan`,
  a vitest.
- **The rescheduling's effect** (low, new:rescheduling-effect-incident-unread): « la date indicative part du premier
  incident non régularisé avant lui s'il en est un » now « […] que nos données datent avant lui […] » (no schedule, a
  reading cut by hors calcul, the servicing end or a replacement, or a restart before our start date none); the vitest
  and the E2E.
- **PROGRESS's golden counts** (low, new:progress-golden-counts-stale): 23 golden `pack-*` cases and 105 cases in all were
  the build's, now marked so; this round's are given with their commands.
- **Mutant survivors** (low, new:r4-mutant-survivors): V2 (`test_an_unread_restart_after_a_read_one_keeps_the_start_read_after_it`),
  V3 (the recent contract in the pre-start test above), V9
  (`test_a_returned_payment_is_noted_on_a_forclusion_acquired_before_a_restart`) and V11
  (`test_a_payment_returned_on_the_through_day_never_paid`) each killed by its new test. V7's line (`first >= before`)
  now holds only consecutive restarts, `before <= self.start` returning first: the forclusion cannot run out between
  them, so `>` is equivalent there; the case it hid is killed as M1 (`before < self.start`). V4 and W1 equivalent, as
  the reviewer showed.
- **Resumed after the pause** (2026-12-20, on `ded8b37`): every new test re-run red on `98086d1` (20 worker tests: ten
  engine tests, eight golden cases, the runner's count and the card's fixture; three vitests) and green on `ded8b37`;
  M1-M16, V2, V3, V9, V11 and C1-C7 re-planted and killed again, and twelve more planted: M17-M22 (`before_start`'s
  detail for every cause, its contract's date dropped, the hors-calcul bound strict, an acceleration on the
  replacement's day judged, the replacement's day not recorded, `_replaced`'s status written in a probe replay too) and
  C8-C11 (the reason's date, the two contract wordings swapped, the professional loan's effect date, the plural), all
  killed but M21 — a probe replay's statuses are never read (`_probe` reads its arrears and payments only):
  equivalent. The plan's round-4 « As built » line on OQ-115 still said the claim « changes the start »: corrected as
  the others. Red only because of the day: `test_the_regime_by_contract_date_through_the_database` fixed the CCD2
  file's first due date at 2026-12-20, which fell due on the final runs' day (36,00 € of interest: 6 036,00 € against
  6 000,00 €); its first due date is now the 20th of the month after today on the business calendar
  (`private.paris_today()`), so the instalment is never due on the day it runs.

### M3b-4 « consumer instalment loan » review round 6 (2026-12-20)

Four findings (2 medium, 2 low) on `baa03b2`, each fixed tests first (the new tests red on `baa03b2`'s engine and card,
green after; the tests written only to kill a mutant green on both, red on their mutant), each fix's mutant re-planted
and killed (`test_engine_schedule_replaced`, `test_engine_forclusion`, the prepayment property, the golden cases,
`test_card_wiring`, `card.test.ts`):

- **A payment after a replacement took capital not yet due** (medium, new:payment-after-replacement-imputes-capital-not-
  yet-due): review round 5 held no capital from a replacement whose own table is not imported (« none held: every
  payment imputes »), against the packs' `not_yet_due_capital: held_until_acceleration`, design §8.6 step 1 and the
  property `test_before_an_acceleration_no_payment_prepays_capital_not_yet_due` (red on some draws: the reviewer's
  shrunk case, 0,01 € on principal against a bound of 0). The reviewer's file: 6 000,00 € opened on 2024-03-01, a
  rescheduling of 2024-06-20 not imported, 500,00 € paid on 2024-07-10: 152,43 € of interest and 347,57 € on principal
  (5 652,43 €). `replay._not_yet_due` now reads the replaced table on the replacement's eve only — the capital not yet
  due then stays held, no payment imputes it while the table in force is not imported (an acceleration on or after
  the replacement is never judged, so nothing releases it): 152,43 € of interest, 347,57 € held, 6 000,00 €. The note
  `not_yet_due_capital` is dated on the replacement, `<amount>:<kind>` (« dont capital non échu la veille du
  réaménagement ou rééchelonnement du […] : retenu, aucun paiement ne l'impute tant que le tableau d'amortissement qu'il
  met en place n'est pas importé »); the reason `schedule_replaced` and the fact form's rescheduling effect say « rien
  n'est plus calculé du prêt à partir de cette date, sinon l'imputation des paiements sur ce qui était échu la veille ».
  The property's oracle bounds a payment after a replacement by the capital due on its eve and keeps checking past an
  acceleration that comes after it; `test_an_instalment_due_on_the_replacement_s_day_is_not_read` now asserts the hold
  (the two tests no longer contradict). Golden `pack-schedule-replaced-payment` (1 000,00 € on 2025-10-10 after the
  rescheduling of 2025-09-20: 21,23 € of interest, 213,62 € of capital, 765,15 € held, 4 033,04 €); seven cases'
  notes follow (the capital after the eve's last instalment, each checked by hand: 2 948,83, 3 818,36, 3 167,84,
  4 670,71, 4 033,04, 3 385,76, 3 743,22 €); `test_engine_schedule_replaced` (five new or changed tests, the
  professional loan's included).
- **A table imported on its rescheduling's day read as replaced** (medium, new:same-day-imported-table-read-as-
  replaced): `_window` read a replacement dated on the table's first due date as replacing it (review round 1, UI-13's
  E11 reading), which round 5 made drive the figures: the table the rescheduling of 2025-10-20 put in place, its first
  instalment on 2025-10-20, gave no interest, « provisoire » and « n'est pas importé ». A table replaced on its own
  first day was never in force: such a replacement now put the table in place (`lo` on or before the first due date,
  `hi` after it); the forclusion reads every instalment of it, its first too (`_walk`, `_last_reached`: on or after
  the restart) — that instalment, unpaid, is the first incident after the agreement (the earlier start, claims less;
  OQ-113 « à vérifier » on the rescheduling's effect, founder question 18). Golden `pack-forclusion-same-day-table`
  (97,78 € of interest; 2025-10-20 → 2027-10-20, where #2 would give 2027-11-20);
  `test_a_replacement_on_a_table_s_first_due_date_put_it_in_place` (formerly `test_a_replacement_on_a_table_s_first_due_date_replaces_it`),
  `test_the_instalment_due_on_the_restart_s_day_is_an_incident_after_it`,
  `test_a_returned_payment_on_a_table_put_in_place_on_its_first_due_date_is_noted`,
  `test_a_table_whose_first_due_date_is_the_replacement_s_day_is_the_one_it_put_in_place` (92,86 € and 75,89 €).
- **A second restart before our start said the contract's age** (low, new:second-pre-start-restart-reason-wrong): the
  contract of 2023-03-01, a rescheduling of 2024-06-01 read on its own table, measures of 2025-06-01, both before our
  start: no date (right), but « le contrat du 01/03/2023 avait alors plus de deux ans : nos données ne disent pas si la
  forclusion était acquise avant eux », false — the rescheduling restarted the period less than two years before the
  measures. `_acquired` now counts the two years from the previous restart read on its own table:
  `incident_before_start` at most two years after it (« la forclusion ne pouvait être acquise avant eux, mais nos
  données ne lisent aucun jour avant la reprise »), `before_start` beyond, the detail carrying that restart's date and
  kind (`<kind>:<cause>:<its date>:<its kind>`), the card wording both from it. The reviewer's O4 (`before_start` for
  the first restart only: 2025-01-01 → 2027-01-01, the opening read across the measures) killed by
  `test_measures_within_two_years_of_a_read_rescheduling_before_our_start_say_why`; the two-year bound by
  `test_measures_more_than_two_years_after_a_read_rescheduling_before_our_start_say_why`; a guard that every
  `_Unread` cause is worded on the card (`test_every_unread_start_cause_is_worded_on_the_card`).
- **Mutant survivors** (low, new:r5-own-mutant-survivors): O4 above; K1 (the plural with a contract date, « ils
  précèdent la reprise et le contrat du […] ») killed by a vitest; O9 (`_replaced` iterating every item, not the
  loans) equivalent on reachable data — it differs only for an item frozen by coverage that has a table of its own,
  and `import_schedule` takes loan principals only.

### M3b-4 « consumer instalment loan » review round 7 (2026-12-20)

Three findings (1 medium, 2 low) on `172122f`, each fixed tests first (the new tests red on `172122f`'s engine and card:
thirteen engine tests, three golden cases with the runner's count, the card's fixture and five vitests; the tests written
only to kill a mutant green on both, red on their mutant), each fix's mutant re-planted and killed
(`test_engine_forclusion`, `test_engine_schedule_replaced`, the golden cases, `test_card_wiring`, `card.test.ts`: M2-M9,
M11-M16 of the engine, K1-K9 of the card; M1 and M10 equivalent, below):

- **A replacement on the recorded table's first due date read as put in place** (medium, new:contract-table-replaced-on-
  its-first-due-date-read-as-put-in-place): round 6's premise, « a table replaced on its own first day was never in
  force », is false for a contract's table, in force from the contract's date (the reviewer's file: the contract's table
  recorded, its first instalment 2023-04-05, a rescheduling of 2023-04-05 whose table is not imported — « Calcul à
  jour », 126,01 € of interest, 4 372,67 €, a forclusion 2025-09-05 → 2027-09-05 « lu sur le tableau d'amortissement
  qu'il met en place »), and nothing recorded tells the two readings apart (`import_schedule` names no agreement).
  `replay._windows` gives both (replaced on its first day; put in place by it), `_same_day` names the replacement,
  `_reading` makes the second: the figures read the first (claims less: nothing more of the loan computed from that day
  but the imputation of payments on what was due the day before, the capital not yet due on its eve held, note
  `<amount>:<kind>:same_day`), provisional `schedule_same_day_replacement` (« […] nos données ne disent pas si ce
  tableau est celui qu'il met en place ou celui qu'il remplace […] », never « n'est pas importé »); the forclusion gives
  a date only when both readings give it — none as they stand: read as replaced, no instalment of the table precedes
  its replacement; read as put in place, the days before it are on a table not recorded — note
  `forclusion_start_unread` `<kind>:same_day`; the professional prescription takes the earliest incident either reading
  dates (its table's first instalment counted, as before). Founder question 19 (b: let ops say which agreement a table
  belongs to) supersedes 18; COMPLIANCE OQ-113 and INT-14, CALCULATION_RULES, DOMAIN, plan §5.1 and question 18, the
  `_windows` and `_walk` docstrings corrected; the rescheduling's effect on both loan packs says such a table keeps the
  calculation provisional (the consumer facts screenshots follow). Goldens `pack-forclusion-same-day-table` (changed:
  4 246,66 €, no interest, no date) and `pack-schedule-same-day-contract-table` (new, in the card's fixture); round 6's
  tests renamed to what they now assert (`test_a_table_due_first_on_its_rescheduling_s_day_gives_no_forclusion_date`,
  `test_a_returned_payment_on_a_table_due_first_on_its_rescheduling_s_day_is_not_noted`,
  `test_a_table_whose_first_due_date_is_the_replacement_s_day_is_read_both_ways`; `test_the_instalment_due_on_the_
  restart_s_day_is_an_incident_after_it` folded into the professional prescription's test), new
  `test_a_rescheduling_on_the_contract_table_s_first_due_date_gives_no_forclusion_date`,
  `test_a_rescheduling_on_the_contract_table_s_first_due_date_stops_the_figures`,
  `test_a_date_only_one_reading_gives_is_never_given` (an acceleration before the replacement: the replaced reading
  alone would give its date), `test_a_professional_loan_s_table_due_first_on_its_rescheduling_s_day`.
- **The pre-start bound counted from the restart, not from its table's first instalment** (low, new:pre-start-bound-
  counts-from-the-restart-not-its-first-instalment): `_walk` dates an incident only on a due date of the table in force,
  so before our start the two years run from that table's first instalment: `_acquired` reads `lines[0].due_date` (`lo
  == after`), `incident_before_start` for measures from 2025-06-02 to 2025-07-01 after a rescheduling of 2023-06-01 whose
  table starts on 2023-07-01, `before_start` from 2025-07-02; round 5's contract branch alike (a rescheduling from
  2025-03-02 to 2025-04-05 on a contract of 2023-03-01 whose table starts on 2023-04-05 is read as one of a contract at
  most two years old: the start read before it kept, `not_recorded:kept` or `:none`). The note's detail names that first
  due date (`<kind>:<cause>:<first due date>[:<restart>:<kind>]`), the card words it (« la première échéance du tableau
  d'amortissement […], le […], les précède de plus de deux ans »). Round 6's test docstring (« A day later it may have
  been ») corrected; `test_measures_more_than_two_years_after_a_read_table_s_first_instalment_say_why` (2025-06-01,
  2025-06-02, 2025-07-01, 2025-07-02), `test_a_pre_start_restart_within_two_years_of_the_contract_table_s_first_instalment`
  (2025-03-02, 2025-04-05, 2025-04-06), `test_a_pre_start_restart_within_two_years_of_the_first_instalment_keeps_the_start`
  (an opening of 9 000,00 €: #9, 2023-12-05 → 2025-12-05, by hand); golden `pack-forclusion-restart-before-start-unread`
  and two round-5 tests' details follow.
- **Round 6's own mutant survivors** (low, new:r6-own-mutant-survivors): V4 killed by
  `test_the_capital_held_on_the_replacement_s_own_day_is_dated_on_it` (through on 2025-10-20: `381836:rescheduling`),
  V22 by `test_an_instalment_due_on_the_replacement_s_eve_is_due_for_a_later_payment` (a rescheduling of 2025-10-06, 1
  000,00 € paid on 2025-10-10: 41,40 € of interest, 428,30 € of capital, 530,30 € held, 3 818,36 €, by hand), V26 (now a
  same-day test widened to the next day) by `test_a_rescheduling_on_the_contract_table_s_first_due_date_stops_the_figures`
  and `test_a_rescheduling_the_day_before_or_after_the_first_due_date_is_read_one_way`. The reviewer's V3, V5 and V29
  stay equivalent. This round's M1 (the replaced reading's lower bound on the replacement) and M10 (`_last_reached`'s
  floor strict) are equivalent: read as replaced on its first day, the table dates no incident whatever its lower bound,
  and the put-in-place reading's notes are written only when both readings give the same date, which they never do as
  they stand.

### M3b-4 « consumer instalment loan » review round 8 (2026-12-21)

Four findings (3 medium, 1 low) on `ca3c3e8`, each fixed at the root tests first (red on `ca3c3e8`'s engine and card:
thirteen new engine tests and five changed, a harness test, two wiring guards, three new golden cases and six made
`from_terms` with the card's fixture, six vitests; the DB-path test asserts against the reason the reviewer's probe read
on `ca3c3e8`; the three tests written only to kill a mutant green on both, red on their mutant), each fix's mutant
re-planted and killed (M1-M28 of the engine, K1-K10 of the card; the round-7 reviewer's W2, W10 and W14). M2 (`max`
replacement of a rebuilt table), M12 (the tape read for the prescription), M13 (a recorded replacement read as the
tape's), M21 (a cut's bound past a later replacement), K9 (a note left out of the card's NOTE_CODES) and K10 (the tape
fact worded by the restart's kind) were killed by tests added for them (`test_the_first_replacement_of_a_rebuilt_table_
replaces_it`, the tape line of `test_a_professional_loan_s_prescription_is_not_dated_from_a_cut_reading`,
`test_only_the_tape_s_facts_are_read_as_the_tape_s`, `test_a_cut_s_bound_never_passes_a_later_replacement`,
`test_every_note_the_engine_writes_is_in_the_card_s_note_list`, a vitest); `"acceleration"` in the cut's binding set,
equivalent to the acceleration's bound, was removed rather than left as dead code:

- **A table rebuilt from the contract's terms was read both ways** (medium, new:rebuilt-contract-table-read-both-ways-
  card-says-data-cannot-tell): round 7 read any replacement dated on the table's first due date both ways, since
  `ScheduleLine` carried no source — a table the loader rebuilt from the contract's own terms (`engine_db._schedules` →
  `schedule.from_terms`) included, which can only be the contract's (the reviewer's DB probe: no `schedule_line` row, a
  rescheduling recorded on 2023-04-05, the summary's `schedule_same_day_replacement` and the card's « nos données ne
  disent pas si ce tableau est celui qu'il met en place ou celui qu'il remplace », while the page's Conditions say «
  reconstitué à partir des conditions du contrat »). `ScheduleLine.rebuilt` (set by `from_terms` alone; `facts.check`
  refuses a table partly rebuilt) and `replay._windows`: a rebuilt table is the contract's, every recorded replacement
  replaces it whatever its day — on its first due date, before it (a rescheduling of 2023-03-20 read it as put in place
  too) or after —, never one that put it in place: `schedule_replaced` (« le tableau d'amortissement qu'il met en place
  n'est pas importé »), the forclusion `not_recorded:none`. The harness gains `schedule: {from_terms: <item>}` (the
  loader's rebuild from the case's terms); `rebuild` stays a table recorded with those lines, as an import records one
  (an imported table names no agreement: still read both ways, founder question 19). Golden
  `pack-schedule-same-day-contract-table` (« rebuilt from the contract » in its own words) now rebuilt from its terms
  and read as replaced; `pack-forclusion-restart-before-start-unread` and four other cases whose comments said so made
  `from_terms` (their results unchanged); `test_a_rescheduling_on_the_rebuilt_contract_table_s_first_due_date_replaces_it`
  (DB path, the reviewer's file, and the same lines imported read both ways); the card's fixture and vitests; the
  rescheduling's effect on the fact form, both loan packs, says « Un tableau importé dont la première échéance tombe le
  jour même […] » (never « enregistré »: the consumer facts screenshots follow); COMPLIANCE
  OQ-113 and INT-14, CALCULATION_RULES §3.5 and §3.6, the plan's §5.1 and question 19 corrected (« no record names the
  agreement a table belongs to » is false for a rebuilt table).
- **The pre-start bound trusted a table a tape rescheduling may have put in place** (medium, new:first-instalment-
  bound-trusts-a-table-after-a-tape-rescheduling): round 7's `_acquired` counted the two years before our start from
  the recorded table's first instalment whenever no recorded replacement preceded it, but a rescheduling the tape alone
  reports (never read, brief B8) may have put that table in place, the contract's own table before it not recorded —
  under OQ-120's default (the tape restarts nothing) an incident there may have made the forclusion acquired long before
  (the reviewer's probe: a 2020 contract, a tape rescheduling of 2023-06-01, a table from 2023-07-05, measures before our
  start on 2025-05-01 or 2025-07-05: 2025-01-05 → 2027-01-05 « garde le point de départ précédent », where round 6 gave
  none). Now from that first instalment only when the table is known to be the one in force from the restart before
  (`after`): a restart's own table read on it, or, before any restart, the contract's own, rebuilt from its terms; an
  imported table names no agreement, so the two years run from the contract's date (`contract_before_start`, the
  contract's date in the detail). And a replacement the tape alone reports after the window's floor and on or before the
  recorded table's first due date (`replay._tape_floor`) leaves the forclusion's start unread — the base reading, a
  restart's own reading (`forclusion_restart_unread` `<kind>:tape:<kept|none>:<its date>:<its kind>`) and `_acquired`
  (`forclusion_start_unread` `<kind>:tape:<its date>:<its kind>`): no date, never the recorded table read as the
  contract's (the reviewer's file without the measures gave 2025-01-05 → 2027-01-05 too); a tape fact on the recorded
  replacement's own day is that agreement, one after the table's first due date is not read (brief B8). The tape fact's
  note no longer says « sans effet sur la forclusion indicative » but « il ne reporte pas le point de départ ». Goldens
  `pack-forclusion-restart-before-start-imported`, `pack-forclusion-tape-before-table` (new, in the card's fixture);
  round 5's and round 7's pre-start tests split between the contract's own table and an imported one; founder question
  21, COMPLIANCE OQ-120.
- **A reading cut before it read an incident was read as « none »** (medium, new:professional-prescription-start-from-
  a-cut-reading): the reading of the first unregularised incident ends before through at a replacement whose table is
  not imported, the file hors calcul or our servicing end (`_reading_ends`); without an incident by then, the
  professional loan's prescription (OQ-107: the earlier of the first unpaid instalment and the acceleration) took the
  acceleration, a later start (pro() and a rescheduling on 2025-09-01, 09-09 or 09-10: 2025-09-30 → 2030-09-30, where
  M3b-3's base gave 2025-09-10 → 2030-09-10), and round 7's same-day reading took the put-in-place reading's incident
  alone. The forclusion's base reading had the same gap (round 4 covered only a restart's): #30 paid, the reading cut on
  2025-09-20 by our servicing end, an interest forfeiture or a second rescheduling (made so by a tape one), 2025-12-10 →
  2027-12-10 from the acceleration. `replay._incident` now says a cut reading is unread in every reading, with the
  earliest day its incident can fall on (`since`: the cut's day for a table replaced, else the next due date of the table
  still in force, never past its replacement), and none when no instalment falls due after the cut or the acceleration
  comes first (it then starts the period whatever follows); `limitation.Unknown`: an anchor not read gives no date
  unless another dates the start on or before that day (the same-day file with nothing paid: the table's first
  instalment, 2022-07-10, on the cut's day — 2022-07-10 → 2027-07-10 kept). The forclusion's base reading notes
  `forclusion_incident_unread` (`replaced:<kind>`, `hors_calcul`, `servicing_end`, dated on the cut), worded on the card;
  golden `pack-forclusion-incident-unread`; COMPLIANCE OQ-121 (new), INT-14 (both), founder question 20.
- **Round 7's own mutant survivors** (low, new:r7-own-mutant-survivors): W2 (`first in days and before is None`) and
  W10 (`_same_day` returning the first replacement) killed by `test_a_replacement_before_the_first_due_date_and_one_on_it`
  (a first rescheduling before the recorded table's first due date, a second on it: read both ways, 4 246,66 €, no
  interest, no date, the conflict named on the second's day), W14 (`before = min(...)`) by
  `test_of_two_replacements_before_the_first_due_date_the_later_put_the_table_in_place` (no date, `not_recorded:none` on
  the first).

### M3b-4 « consumer instalment loan » review round 9 (2026-12-27)

Four findings (1 medium, 3 low) on `8bfa406`, each checked against the code first (all confirmed; the first two
by 6,000 random files replayed, every date a forclusion note claims compared with the facts — `before_start` 69 times
and `contract_before_start` 3 times on our start's own day, the tape's notes on the first due date's own day 98 times, a
rebuilt table called « enregistré » 15 times —, the survivors by planting them), each fixed at the root tests first (red on `8bfa406`: one new engine
test, the packs' new test on both consumer packs, one new vitest and six changed; six new engine tests written only to
kill a surviving mutant, green on both and red on their mutant), each fix's mutant re-planted and killed (N1-N3, N5, N6,
O2, O2b, O3, O4, O5, O12, O27 and M13 of the engine, N4, the packs' list without OQ-121, Q2, Q2b, Q2c and K1-K14 of the
card). The same fuzz on the new tree (17,000 files, two generators, one of restarts before or on our start) finds no
false date; 6,000 files replayed by both engines give the same dates, statuses and notes but the tape's note of an
agreement ops recorded on the same day, no longer written:

- **The card said a restart on our start's own day precedes the reprise** (medium, new:card-says-a-restart-on-our-
  start-s-day-precedes-the-reprise): `before_start`, `incident_before_start` and `contract_before_start` hold for a
  restart on or before our start (`_acquired`: `before <= self.start`), the card worded each « il précède la reprise »
  (« Reprise au 20/08/2025 », a rescheduling of 20/08/2025). Now « il date au plus tard du jour de la reprise, et […] »
  (« ils datent » for measures), true on both; the rescheduling's effect on the fact form, « antérieur à la reprise »,
  says « daté au plus tard du jour de la reprise » (the consumer facts screenshots follow).
- **The tape's note said « précède » on the first due date's own day, and named a recorded table where none is** (low,
  new:tape-note-says-precede-on-the-same-day-and-names-a-recorded-table-when-rebuilt): `_tape_floor` keeps a tape fact on
  that very day (it may have put the table in place), the card said it « précède la première échéance du tableau
  d'amortissement enregistré », also for a table rebuilt from the contract's terms. Now « date au plus tard du jour de la
  première échéance »; `forclusion_start_unread`'s `tape` and `replaced` name « le tableau d'amortissement lu par le
  calcul » (`forclusion_restart_unread`'s table is always an import: « enregistré » stays true there).
- **Seven mutants of round 8's fixes survived its reviewer** (low, new:r8-own-mutant-survivors): O2 (the earliest of
  two tape replacements named), O3 (any fact of the tape read as a replacement), O4 (another loan's), O5 (a cut on
  through's own day read as a cut), O12 (the tape read only before our start), O27 (the tape's measures named a
  rescheduling) and Q2 (the plural of the card's tape sentence), one test per case (`test_engine_forclusion`, « review
  round 9 »; a vitest).
- **OQ-121 missing from the consumer packs' open questions** (low, new:oq-121-missing-from-the-consumer-packs-open-
  questions): added to both forclusion lines (their migrations regenerated in place: nothing but the list and the
  document's hash changes); a test asks the line to list every question CALCULATION_RULES' « Forclusion (indicative) »
  row and the card's forclusion notes name.
- **The same defects in the same texts, found by the fuzz** (fixed in the round): `forclusion_restart_unread` said « le
  dossier est hors calcul depuis » and « la gestion du dossier a pris fin depuis » when either came before the restart
  or on its day — « depuis » dropped; `forclusion_restart_after_acquired` said « sans effet sur lui » (the restart
  without effect on itself) — « tenu sans effet sur la forclusion par défaut », as its neighbours;
  `forclusion_restart_before_start` said « elle part du premier incident non régularisé qui le suit », false when the
  acceleration comes first or a later restart moves it — « le premier incident non régularisé qui le suit est lu sur le
  tableau d'amortissement qu'il met en place »; `forclusion_tape_fact` said « connu du seul fichier du cédant […] tant
  qu'il n'est pas enregistré avec l'avenant signé » of a rescheduling ops recorded the same day — not written then
  (`_tape_replacements`, one list for the note and `_tape_floor`, whose lower bound it makes redundant: removed).

### M3b-4 « consumer instalment loan » review round 10 (2026-12-27)

Two findings (1 medium, 1 low) on `cc19bf8`, both confirmed on the code first and fixed tests first (red on `cc19bf8`:
eleven engine tests, two of the readings, the new golden case, one vitest; five engine tests written only to kill a
surviving mutant, green on both and red on their mutant), each fix's mutant re-planted and killed (A1, A2, A5, A6 and
A13 of the reviewer; P1-P9, D1-D4 and M1-M3 of the engine, V2-V8 of the card). 9,300 random files of three packs
replayed by both engines (payments booked, valued, taken back and returned around our start and the day the file is hors
calcul from) give the same figures, dates, statuses and notes: only the two notes and the two reading names below differ,
by their dates:

- **The card called « postérieur » a payment on, or before, the day the file is hors calcul from** (medium,
  new:hors-calcul-day-payment-called-posterieur, every pack): the engine leaves out of the calculation the money it
  counts on that very day or after it, never before our start, and dated the note on the day it counts it from. Measures
  of 20/10/2025 and a payment of that day: « postérieur à la date hors calcul »; measures of 15/08/2025, a payment of
  05/08/2025, before them and our start (20/08/2025): « paiement du 20/08/2025 postérieur […] », a day no payment was
  made on. `allocation_outside_engine` is now dated on the payment's own date (`CashEvent.days`: a bank payment's
  earlier date, as money pending; any other's its date), its detail `<hors calcul from>:<counted from>:<kind>:<id>`; the
  card says « paiement du 20/10/2025 : non imputé par le calcul (dossier hors calcul depuis le 20/10/2025). », « paiement
  du 05/08/2025, que le calcul date du 20/08/2025 : […] » when the two days differ (made before our start, or allocated
  again on a bank return's day), and « avoir appliqué le […] » of a credit note, never a payment. A row written before
  says only the day the calculation dates it, until the next run. No figure changes. The reviewer's « le jour de la date
  hors calcul ou après » would be false of the payment of 05/08/2025: not used. `test_engine_hors_calcul_cash` (one test
  per case, a property: every payment read is imputed or noted, once, with true dates), golden
  `pack-payments-hors-calcul` (in the card's fixture), a database-path test (the ledger dates on our start a payment
  booked before it).
- **The same defect in the notice's notes** (found in the round): `payment_moved`, `payment_taken_back:<date>` and
  `payment_moves_beyond_three:<date>` named a payment booked before our start « du 20/08/2025 », our start: now by its
  own earlier date (`CashEvent.days`). What decides a reading does not change.
- **Five mutants of the reviewer's in `_tape_replacements` and `_restarts` survived** (low,
  new:r9-own-mutant-survivors), the engine right, one test each (`test_engine_forclusion`, « review round 10 »): A1 (a
  recorded replacement of another loan hides a tape one's note), A2 (only the first recorded replacement hides it), A5
  (the tape's last rescheduling read instead of its first), A6 (the tape's measures making a recorded rescheduling the
  second), A13 (the tape's replacements ordered by id). A4, A7 and A9 are equivalent and B6-B8 plant a branch the engine
  never reaches, as the reviewer said.
- **Found, left to M3b-3's branch** (its code, on this slice's base and on `d51f10e`): a payment booked before our start
  within the notice's delay is allocated on our start in the ledger, and `replay._probe` compares that day, not its own
  date, with a delay that ended before our start: the payment is read as late and the acceleration counted, where its
  own date leaves the reading undetermined (brief B2 « a pre-start payment is read at its own date »). `CashEvent.days`
  gives the date it needs. Fixed on this branch in review round 11.

### M3b-4 « consumer instalment loan » review round 11 (2026-12-27)

Two findings (1 medium, 1 low) on `ae684a5`, both confirmed on the code first. The first is fixed tests first (red on
`ae684a5`: thirty-one of the engine tests of the new `test_engine_pre_start_payments`, two new golden cases); the
second is tests only, the engine right (green on both, red on their mutant). Every mutant re-planted and killed (O4, O5,
O6 and O8 of the reviewer; thirty-eight of this round's lines; round 10's twenty-one again).

- **A payment made inside a notice's delay that ended before our start was read as made on our start, hence late**
  (medium, new:pre-start-payment-in-a-delay-ended-before-our-start-read-at-our-start, every pack that reads a notice;
  round 10 had found it and left it to M3b-3's branch). The ledger dates on our start the allocation of a payment booked
  before it (`engine_db.allocation_day` leaves it there), and the reading compared that date with the delay's last day.
  An opening of 4 700,00 €, a notice received on 10/07/2025 giving 15 days (last day 25/07/2025), our start on
  20/08/2025, the acceleration on 01/09/2025, 1 000,00 € booked on 15/07/2025: counted, late interest 131,94 € and
  D312-16 339,73 € claimed (4 718,33 €), where the file does not show the notice left without effect. Now « déchéance du
  terme indéterminée », 4 246,66 € and nothing computed from it (brief B2). `CashEvent.made_on(start)` gives the day a
  payment is read at when a delay before our start decides: its ledger date, but the earlier of its own two dates when
  that is our start; `replay._readings` reads every payment at it, so its two dates around the last day, a payment taken
  back or moved (its note, its bound) are read as those of any other. A payment made after the delay still counts
  against the debtor: the same file, 1 000,00 € booked on 05/08/2025, is counted, 4 718,33 €. A database-path test has
  both files.
- **The same defect elsewhere in that reading** (found in the round, same tests): (a) a payment made after the delay was
  added back whole, the capital an acceleration before our start releases included, so an opening showing nothing of the
  notice's unpaid was « counted » because 500,00 € came later (golden `pack-notice-before-start-late-payment`): it is
  not there when the delay is read (`readings.in_time`); (b) a payment made inside the delay and returned by the bank
  after it was read as never made when the return was before, or on, our start (golden
  `pack-notice-before-start-returned-payment`): there on the last day, as any payment returned later, whole, and once
  when what was left of it is allocated again; (c) payments before our start were allocated in the order of their
  posting, the ledger giving them one date: now the order of their own dates, as CALCULATION_RULES says; (d) on a file
  hors calcul by our start since a day after the acceleration, the reading skipped the payments: it has them, its delay
  having ended before that day (the figures still leave them out, with their note); (e) the reading kept the loan's own
  accelerations: one dated on our start, being decided, was there when its delay was read, so its indemnity took the
  payment made inside the delay and it was counted by itself (the first file above accelerated on 20/08/2025, the
  218,49 € of its notice paid on 15/07/2025); so was an earlier one found not to count (regularised), its indemnity
  taking the payment made inside a later one's delay. None of the loan's accelerations is there when a delay is read,
  nor another loan's after its last day.
- **Four mutants of the reviewer's survived** (low, new:r10-own-mutant-survivors), the engine right, one test each
  (`test_engine_hors_calcul_cash`, « review round 11 »): O4 (a payment valued before its booking and allocated again on
  that booking day named by the later date), O5 and O6 (our servicing ended on 15/10/2025, the measures of 20/10/2025: a
  payment of 18/10/2025 is imputed, one of 25/10/2025 is not and its note says « hors calcul depuis le 20/10/2025 »,
  never since the end of our servicing), O8 (a payment not imputed and returned since is still noted). O17 and K5 are
  equivalent, as the reviewer said.
- **Checked:** 24,000 random consumer files whose delay ends before our start agree with an oracle written apart (what
  the opening shows due, less the payments made by the last day at each of their dates), one of its forms kept as a
  property; 10,000 random consumer and professional files, their payments before our start dated on it (the loader)
  or on their own date (the golden cases), give the same statuses, notes, lines, allocations, balances and dates (776 of
  1,500 differ on `ae684a5`); 2,421 of one acceleration, its delay ending on or after our start, are what they were. The
  card's words do not change and stay true (« paiements reçus par le cédant avant la reprise, délai jusqu'au
  25/07/2025 »: the opening nets those, undated). M3b-3's branch reads the ledger's date too (`216aa1f`): `made_on` and
  `in_time` are written to be reused there. No new founder question: 7, 8, 13, 16 and 19 of
  `docs/design/m3b-3-plan.md` hold the defaults.

### M3b-4 « consumer instalment loan »: on M3b-3's final head (2026-12-29)

The slice, as reviewed at `ada067f`, moved from an old M3b-3 head (`e145e0f`) to its final one, `92b16be` (its review
rounds 5 to 12 since and their independent verification, on the M3b-1 follow-up's and M3b-2's final heads), by way of
its rebased `d9fcb54` (this slice's `b4cc8d2`). The two had fixed the same readings of a payment made before our start:
M3b-3's stand (`readings.py`, `debts.py` and `hashing.py` are its own, to the byte), and what those heads hold has left
the slice: `CashEvent.days`, `made_on`, the note of a payment a file hors calcul does not impute
and its tests, the readings' tests, the validators' and the harness's shared lines.

- **Behaviour by behaviour** (round 11's (a) to (e) above): (a) a payment made after a delay ended before our start is
  not there when it is read, (b) one returned after it is, whole, once: the same in M3b-3's `readings.in_time`, for any
  history of a payment. (c) **Kept in `replay._booked_order`, narrower:** under
  a pack that reads a forclusion, the file's figures too impute the payments made before our start in the order of the
  days they were credited (a bank payment's booking date, as CALCULATION_RULES says), then as posted — M3b-3 did so in a
  reading only; its fix round 1 on the stack does it too, wherever a pack reads the first unpaid instalment. The
  forclusion reads what each payment had paid on that day: imputed as posted, one made later takes the
  older sums, and the incident of a day before it is read too early
  (`test_payments_before_our_start_are_allocated_in_the_order_of_their_dates`). `ada067f` did it on every pack and by the
  earlier of a payment's two dates; on M3b-1's final head that gave a payment booked on our start and valued before it a
  second order, never compared with the ledger's (medium, found here by
  `test_the_reading_used_never_claims_more_whatever_is_taken_back` on an invoice file): the invoices' files keep the
  ledger's order (the professional loan's did until that round), and no value date orders the figures
  (`test_a_value_date_never_orders_the_file_s_figures`,
  `test_an_invoice_file_books_the_payments_before_our_start_as_posted`). (d) On a file hors calcul by our start M3b-3 reads no acceleration (its round 1, ENG-5):
  round 11 read it and said it « indéterminée » where nothing is computed; the forclusion's note says « que le calcul ne
  retient pas » as before. (e) No acceleration of the loan is there when its delay is read, nor another loan's found not
  to count: M3b-3's `_so_far`.
- **What a notice claims.** Of the instalments due after its receipt and before our start, M3b-3 takes off the capital
  (the opening is capital; the interest échu the seller declares is its own line), where the slice took off their
  capital and interest: round 11's file claims 240,79 € (453,34 - 212,55), not 218,49 €. 10,79 € of older capital unpaid
  in an opening of 4 470,00 € was read as nothing: « indéterminée », now counted.
- **A replaced table and M3b-3's accelerations.** Those dated once the table was replaced by one not imported are never
  read (`_decide`), so none supersedes another nor ends the schedule; a delay read ends before the replacement. The
  note of the delay (OQ-61) is the counted acceleration's own notice's; where two of one day count, each one's, never
  the first by its random id (`_decide_day`; `test_two_accelerations_counted_the_same_day_carry_each_delay`).
- **The four findings left open on `ada067f`** (its verifier's round 11; closed by M3b-3's review round 12, each held
  here on the consumer pack, `test_consumer_payments`):
  - a payment in two allocations returned after the delay read in part: 4 300,00 € at our start, 288,19 € of 2025-09-20
    allocated as 200,00 then 88,19 €, returned on 2025-10-10: 4 754,58 € claimed, 322,64 € of indemnity in it; now
    regularised, 4 426,01 €, in one allocation or two (golden `pack-payment-in-two-allocations-returned`; the database
    path in `test_consumer_loan_integration`);
  - a payment partly returned counted twice among the uncertain ones: named once, and two of 1,00 € decide nothing
    (golden `pack-payment-partly-returned-named-once`);
  - another loan's acceleration found not to count kept in a reading: L-1's no longer counts because L-2's was recorded;
  - the mutants N4 (two payments of a day booked as posted), N6 (one moved on the delay's last day) and N9 (what was
    left of a payment allocated after the last day is not what was there on it): killed.
- **A returned payment is noted once** (low, found here with M3b-3's reading of a payment as one): allocated in steps,
  it gave a `forclusion_returned_payment` note an allocation, « […] sur laquelle s'imputait le paiement du […] » twice,
  each on some of the instalments it had paid. `replay._returned_notes` takes a payment whole
  (`test_a_returned_payment_allocated_in_steps_is_noted_once`).
- **A loan of its own contract's date** (medium, two sides of the same rule). M3b-3 puts hors calcul the one loan of a
  file concluded before its pack's span; the pre-CCD2 pack's span also ends (`coverage.contract_date_before`), and a
  loan concluded from 2026-11-20 in a file of that pack was computed with the earlier texts: now hors calcul, its dates
  named on the card (`rules.outside_contract_dates`, for the file and for each loan). And of such a loan nothing is
  posted from our start, yet its first unregularised incident was read past it, without the interest of its
  instalments: 2025-09-05 where the same loan in the span gives 2025-08-05, a forclusion a month later. It is read to
  our start only (`replay._stop`, cause `outside_coverage`), and gives no date when no incident is read by then.
- **The table of a rescheduling could not be imported** (medium): since M3b-3's review round 1 `public.import_schedule`
  refuses, in a file of one loan, a table whose capital or first due date is not the contract terms' — so it refused the
  one a rescheduling put in place, which the card asks for (« importez ce tableau »), and the loan stayed « provisoire ».
  With a rescheduling or measures recorded with their document on or before the table's first due date, the terms are not
  compared (migration `20261213090200`: M3b-3's function and that condition); the capital typed still is, against the
  first line. The form asks for the capital the table starts from, and the refusal says to record the rescheduling
  first. pgTAP 056, `test_a_rescheduling_s_own_table_is_imported_beside_the_contract_s_terms`.
- **The open questions.** The professional pack's prescription line names OQ-121 beside OQ-107 (r2 and its migration
  `20261211090200` regenerated in place, neither slice being merged; `compute_sha256` unchanged); the consumer packs'
  forclusion lines already named it.
- **The client's page and the waivers.** What it says of loans before our start holds for both consumer packs
  (`test_before_our_start_a_loan_counts_nothing_whatever_is_claimed`); the lines citing the clauses of waivers « depuis
  l'origine » have consumer cases with two waivers, on the file's page and the client's.
- **Goldens.** Of the slice's 52 `pack-*` cases, 48 are unchanged. `pack-forclusion-two-reschedulings` gains the note of
  a delay ending on a Sunday (OQ-109); `pack-notice-before-start-late-payment` and `-returned-payment` stay undetermined
  with the same amounts, « nothing due at the receipt » named among what is possible;
  `pack-notice-two-accelerations-same-day` rests its second acceleration on a notice of the tape: one of ours still
  running that day would defeat the first too (M3b-3 review round 5). No case of the stack below changes.
- **M3b-3's verified findings, on the consumer pack** (`b4cc8d2` still had them; D312-16's indemnity is what they
  claimed). What waited beside a part allocated here may have been here on the delay's last day, whatever the bank took
  back since: 0,01 € of 300,00 € allocated, 100,00 € returned after the delay, the 200,00 € left allocated here:
  4 554,85 € counted, now undetermined, 4 121,23 € (golden `pack-payment-rest-beside-a-part-returned`). A refund the
  debtor's bank sent back is there from the day it came back: 300,00 € of 2025-09-01 and as much come back on 2025-09-18,
  4 459,77 € counted, now undetermined, 4 033,04 € (`pack-payment-refund-back-in-the-delay`); come back after the delay,
  « réglé », 4 137,82 €, now undetermined, 4 033,04 € (`pack-payment-refund-back-after-the-delay`). A payment of two bank
  dates whose refunded part decides is said so on the consumer's card (`pack-payment-part-refunded-two-dates`). The
  amounts recomputed in exact fractions.
- **The readings of a delay share one replay** (M3b-3's `_Run.reading`). What this slice adds to a replay is read of the
  file, no payment changes it: the replaced tables, the loans outside their pack's span, the regime. The payments by
  their id, which the limitation alone asks for, are read on demand (`_Run.cash_by_id`), never copied from another
  reading's; a loan's capital not yet due after its table was replaced is M3b-3's sum of the day before
  (`capital_after`).
- **The pending marks' first question could read every loan of the servicer** (medium: M3b-3's « keyed whatever the
  statistics » not held; found by the integration step here, `test_pending_reads_integration` red once in it).
  `private.engine_mark_pending_files` asks, at each statement that writes a payment, a candidate or a direct payment,
  whether the servicer has a file of a pack that reads pending money: one probe of `account_pending_reading_idx`, if the
  planner takes that index entry by entry. On an `account` analysed, then taken for empty (vacuumed after a rolled-back
  import), every index holding the servicer costs the same: it built a bitmap of the index, 10,501 entries for one
  answer, or read `account_tenant_key` whole, every servicer's files, for one that has no loan. The index is now on an
  expression no other index holds, and the function builds no bitmap (then migration `20261213090300`): one entry, in the five
  states of statistics the test plants, the new one (« analysed, emptied ») red before; pgTAP 054 and 056 hold its
  settings and that no other index can answer it. No other read of that test
  changes in it: the loader's are by a key's own index. M3b-3 took the migration over (`20261211090700`).
- **The consumer loan's E2E test** still chose the notice and read its row by the words M3b-3's review rounds replaced
  (« 20/11/2025 — reçue, délai 15 j ») — the page was right, the test was not run since: its two strings are M3b-3's.
- **What M3b-3 holds since its fix round 1 on the stack** (`f0e8b38`): OQ-121 on the professional pack's prescription line,
  the import of a rescheduling's table (`20261211090600`; `20261213090200` adds the measures'), the pending marks' index,
  and the professional loan's payments before our start in the order they were credited.
- **Checked:** 12,000 random consumer files (reschedulings, measures, court claims, the tape's facts, payments before our
  start, returned, taken back or in steps, imported and rebuilt tables) on `ada067f` and here: the same forclusion dates;
  its notes differ on 30, a returned payment named once or an acceleration no longer read hors calcul from our start. On
  M3b-3's verified head, 30,000 others, with two bank dates, parts returned, money pending and files of two loans: the
  whole replay — lines, notes, their order, inputs hash — is the same with the readings sharing one replay as with one
  each; against `b4cc8d2`, 58 differ by those corrections alone (two more undetermined, the others naming a payment or
  its part), none by a forclusion date or note.

**Fix round 1 on the stack** (2026-12-29, on `3486aae`: four findings of its independent verification, two medium, two
low; each reproduced first, all fixed, tests first; no founder question). M3b-3's own fix round 1 (`f0e8b38`) is in this
slice's commit until it is put on that head — the same files, as they are there wherever this slice adds nothing —, so
that nothing below is still wrong on this base; it leaves the diff at that rebase.

- **new:slice-stands-on-an-m3b-3-head-whose-fix-round-it-lacks** (medium): a refund of ours the debtor's bank sent back
  unpaid was read as if it had never left. 4 300,00 € at our start, 288,19 € of 16/09 waiting, 100,00 € of them refunded on
  20/09 and back on 27/09, the 288,19 € the notice claims paid on 18/09, the delay ending on 25/09: « réglé », 4 137,82 €;
  now undetermined, 4 033,04 € (golden `pack-payment-refund-away-on-the-last-day`), and the card says « dont une partie,
  remboursée, est revenue impayée » of a refund come back whole (`pack-payment-refund-back-*`, in the loader's shape).
  `public.import_schedule` is M3b-3's text and the surendettement measures; the slice's `20261213090300` and its edit of
  r2 are gone. One of M3b-3's tests changes: a prescription that would start again after a rescheduling gets no date, the
  table being replaced by one not imported (no pack has one).
- **new:imported-rescheduling-table-called-the-contract-s** (medium): « Conditions » says « importé », whatever the table;
  the refusals name a rescheduling's table and that of measures, the import form M3b-3's words (« ou du rééchelonnement »,
  the fact's own label). COMPLIANCE OQ-113 quotes the form as it is, CALCULATION_RULES names the tables imported.
- **new:forclusion-reads-a-partly-returned-payment-as-never-paid** (low): when the bank takes a part of a payment back, the
  ledger returns every allocation and dates the rest, allocated again, on that day; read before it, none of the payment had
  paid. What is left was credited on the payment's day — « […] le virement ne vaut paiement que lorsqu'il a été
  effectivement réalisé par l'inscription de son montant au compte du bénéficiaire […] » (Cass. 1re civ. 23 juin 1993,
  91-14.472) — and never left our account: it paid the instalments from that day, for as much as the loan has of it, up to
  what the loan had of it on the day read; only the rest never paid (`replay._incident_arrears`; OQ-118, its default for a
  part). 288,19 € of 20/09, 0,01 € taken back on 10/10, accelerated on 03/10: from 2025-09-05, no longer 2025-08-05
  (golden `pack-forclusion-payment-returned-in-part`; the database path in `test_consumer_loan_integration`; the start is
  the one of what the bank left, whenever and however often it took some,
  `test_the_start_is_the_one_of_what_the_bank_left`). The note names the instalments the part gone bore on and says a part
  (`…:part`: « la part du paiement du […], repris en partie par la banque le […], qui n'est plus imputée sur ce prêt »),
  or several times (`…:steps`) where the payment left whole in more than one — « rejeté ou repris le […] » was said of the
  first day alone; a payment whose loan has again all it had of it is no longer noted. Golden
  `pack-payment-partly-returned-named-once` starts on 2025-09-05.
- **new:mutant-survivors-that-change-an-output** (low): V24, X03, P1 and W07 killed
  (`test_a_payment_returned_on_the_reading_day_is_not_noted_beside_another`,
  `test_an_acceleration_ops_recorded_on_the_tape_s_day_is_not_the_tape_s_alone`, pgTAP 056 on a servicer that has consumer
  loans alone, `schedule-form.test.ts`); S6 by pgTAP 054 and 056, whose facts name a claim. Of 48 planted on this
  round's lines and beside them (34 engine, 7 card and form, 7 SQL) one lived, equivalent: its code is gone.
- **Checked:** 30,000 random consumer files (seeds 5101 to 5103, none with a refund come back) on `3486aae` and here: no
  amount differs; the forclusion's start and notes differ on files with a payment partly returned alone, the start always
  later; a few statuses no longer say that nothing may have been due (M3b-3's). Without a restart, the start is the one a
  reading of the rule written apart gives, on every loan of them (234 with a part left).

**Fix round 2 on the stack** (2026-12-30, on `3007952`: three findings of its second independent verification, one medium,
two low; each reproduced first, all fixed, tests first; no migration, no founder question). M3b-3's own fix round 2
(`38dd832`) is in this slice's commit, as its first is, until it is put on that head, where it leaves the diff.

- **new:slice-lacks-m3b-3-s-second-fix-round** (medium): a notice received before the rescheduling that put the recorded
  table in place was read on that table. 4 300,00 € at our start, #30 (05/09) unpaid when the notice of 10/09 came,
  accelerated on 03/10, a rescheduling of 20/10 and its table imported: « aucune échéance n'était impayée à la
  réception », false. M3b-3's six fixes are here, on the consumer packs too: the acceleration is not read, a note names
  what put the table in place (`acceleration_before_table`, `:surendettement_measures` after its date for a plan or
  measures), same figure, 4 342,15 € (goldens `pack-notice-before-rescheduling-table`,
  `pack-notice-before-measures-table`); in a file of several debts « rien n'était dû » is no longer left possible by
  money that named another debt first (M3b-3's reserve holds: one file in 1,250 of those that say it still does); a loan
  without a table, or on one put in place while we serviced it, gets no prescription date; V27, W9 and W12 are killed.
  What this slice had built for a table replaced (its review rounds 5 to 8) is M3b-3's text since; kept here: the
  measures as a replacement, and the second reading of a table due first on a replacement's day (`_window` inside
  `_reading`, `_windows` gone). The rescheduling's effect on the fact form says what its table, once imported, leaves
  uncounted. Found in the same sentence of « Conditions »: a table that surendettement measures replaced still announced
  its next instalments; it says that it was replaced, and by what, and announces none after them
  (`calc-cards-schedule.test.ts`).
- **new:part-left-on-a-file-hors-calcul-still-read-as-never-paid** (low): a file hors calcul by the time ops allocate again
  what the bank left of a payment has it in no figure, so the forclusion read it as gone. 288,19 € of 20/09, measures of
  05/10, 0,01 € taken back on 10/10, 288,18 € allocated again to the file's only debt: from 2025-08-05, « […] qui n'est plus
  imputée sur ce prêt » of all of it; now from 2025-09-05, a cent short, as on a file still computed
  (`replay._Run._outside`; golden `pack-forclusion-part-left-hors-calcul`; through the database, in
  `test_a_payment_the_bank_took_back_in_part_paid_what_it_left`; the same for every cause of hors calcul and from the
  return's own day, `test_what_the_bank_left_is_read_on_a_file_hors_calcul_by_then`). Beside another debt of the file, a
  loan or not, which one it pays is not read: the earlier date stays (claims less) and the note says that, never that the
  part left the loan (`…:unread`; `test_the_debt_a_part_left_pays_on_a_file_hors_calcul_is_not_read_among_several`). OQ-118.
- **new:mutant-survivors-of-the-part-returned-code** (low): each killed by a test of its own in `test_engine_forclusion`:
  what a returned payment paid on another loan (`test_a_returned_payment_moves_the_start_of_the_loan_it_paid_alone`), a rest
  allocated again in two steps (`test_a_part_left_allocated_again_in_two_steps_is_one`), two returned payments that move the
  start only together (`test_two_returned_payments_that_move_the_start_only_together_are_both_noted`), a direct payment
  returned beside another waiting (`test_a_direct_payment_returned_whole_beside_another_waiting_is_no_part`).
- **Checked:** 40,000 random consumer files (seeds 5201 to 5204: fix round 1's, with causes of hors calcul and a fee
  beside the loan) on `3007952` and here. The forclusion's start differs on 68, each with a part left allocated once the
  file is hors calcul: later on 66, and on two no incident is read before the file is hors calcul any more, so no date.
  Without a restart it is the one a reading of the rule written apart gives, on every loan (30,052, of which 308 with a
  part left, 98 of these allocated once hors calcul). The other differences are M3b-3's: the accelerations and notices
  before the recorded table, and what a payment gone before the notice, or naming another debt, no longer leaves
  undetermined.

**Fix round 3 on the stack** (2026-12-30, on `61fa7ef`: five findings of its third independent verification, one medium, four
low; each reproduced first, all fixed, tests first; no migration, no founder question). M3b-3's own fix rounds 3 and 4
(`b57e5e2`, `8a3d0ae`: the second, tests alone) are in this slice's commit, as the first two are, until it is put on that
head, where they leave the diff.

- **new:loan-rescheduled-again-before-the-recorded-table-s-first-instalment-still-computed-on-it** (medium): M3b-3's, on
  the consumer packs. A loan of 4 300,00 € rescheduled on 20/10/2025, that agreement's table imported, due first on
  20/02/2026, then rescheduled again on 15/01/2026: 4 342,15 €, « à jour », at 2026-03-31 through the database, and
  4 666,10 € with an acceleration of 20/03/2026, 316,88 € of D312-16 on the replaced table in it. Now 4 300,00 €,
  provisional, until a table is imported after that fact (`Facts.since_import`; golden
  `pack-rescheduled-again-before-first-instalment`;
  `test_a_table_imported_before_a_fact_is_recorded_is_never_read_as_the_one_it_put_in_place`). Surendettement measures
  recorded since the import replace the table too: on its first due date the card no longer says that it may be theirs
  (`test_measures_recorded_since_the_table_never_put_it_in_place`). That window alone would start a forclusion at an
  acceleration when no instalment of the recorded table fell due before it, though that table may be the one a later fact
  put in place, imported before the fact was recorded — an instalment of the table before it may have been unpaid earlier,
  so the start may be too late (claims more). No date there, as on `61fa7ef`, which read that table as put in place after
  the acceleration (`not_recorded`) or both ways (`same_day`); the note now says that it was replaced
  (`replay._Run._incident`; OQ-121;
  `test_a_forclusion_never_starts_at_an_acceleration_a_table_not_recorded_precedes`). The words are M3b-3's (« à importer »),
  and the forclusion's notes say that no table is read as the one the agreement put in place, never that it « n'est pas
  enregistré » or « n'est pas importé ».
- **new:nothing-due-left-out-when-another-loan-s-instalment-falls-due-on-our-start** (low, brought in with M3b-3's fix round
  2) and **new:card-says-days-counted-to-today-when-figures-stopped-at-the-rescheduling** (low): M3b-3's fixes and their
  tests, on this slice's code.
- **new:replaced-table-still-announced-when-the-file-was-hors-calcul-before** (low): « Conditions » reads the replaced table
  from the file's facts, no longer from the reasons (M3b-3's `tableReplacedOn`, which adds here the surendettement measures
  and says which fact it was). The new table is asked for only where the reasons ask for it: imported on a file judged
  before its loan was rescheduled, it takes from the figures what the replaced one gives before the judgment (4 267,89 €
  become 4 246,66 €, the 21,23 € due on 05/09/2025 lost). A table due first on a fact's day, that may be its own, is
  replaced by the next one either way. The page's rule and the engine's are held to each other by one list of cases,
  written by hand (`table-replaced.fixture.json`, read by `test_card_wiring` through the loader and by `card.test.ts`).
- **new:mutant-survivors-of-this-round-s-code** (low): Y17 killed by a file of two loans, one rescheduled
  (`test_a_loan_s_replaced_table_stops_that_loan_alone`: 8 767,41 €), Y01, Y03 and Y04 by a row each
  (`test_what_is_left_before_and_after_a_file_is_hors_calcul_is_added`,
  `test_what_the_bank_left_is_read_on_a_file_hors_calcul_by_then`), M3b-3's X09, X17, X26, X34 and X35 by its tests.
  Planted again on this round's lines and beside them, two more lived, each killed by a test since: a second acceleration
  before the table left without its note, and the first of two facts named for the one that put the table in place
  (`test_a_start_not_read_names_the_fact_that_put_the_table_in_place`).
- **Checked:** 30,000 random consumer files of an imported table due first around its replacements, half of these recorded
  since the import (seeds 5301, 5303), against the rule written apart: nothing computed from the day the table is replaced,
  the reason named when and only when it is, no forclusion date on a table that may not have been in force. 14,000 others
  without such a fact (seeds 5301, 5302): the same results as on `61fa7ef`. 5,000 professional files (seed 2): the figures,
  reasons and notes of M3b-3's head, the prescription's start as on `61fa7ef` where this slice's reading differs from it
  (payments imputed on the oldest instalments).

**Fix round 4 on the stack** (2026-12-30, on `559fe95`: two findings of its fourth independent verification, both low;
tests, comments and docs alone: no product code, figure, date or word of the card changes; no migration, no founder
question).

- **new:mutant-survivors-of-the-replaced-table-rules** (low): mutants of the replaced table's rules passed every test; no
  wrong behaviour was found. Each has its row. `table-replaced.fixture.json` gains a case of the two kinds of fact
  (surendettement measures put the table in place, an older rescheduling recorded since), and the engine's test and the
  page's read every case again with the two kinds exchanged. A forclusion's start not read names the table's replacement,
  not our servicing ended or the file hors calcul that very day or after it
  (`test_a_forclusion_never_starts_at_an_acceleration_a_table_not_recorded_precedes`). « Les jours avant le […] sont
  comptés » is not said of a file judged, the judgment naming no loan as the engine writes it; « Conditions » reads
  every fact of the file, not the last dated alone (`calc-cards-schedule.test.ts`). Found beside them, with rows too: a
  table put in place on its first due date is read until the first of two later replacements
  (`test_a_table_put_in_place_that_day_is_read_until_its_own_replacement`); a rule that starts again after our servicing
  ended is not dated from a later acceleration (`test_a_rule_that_starts_again_after_an_event_reads_what_falls_due_after_it`;
  no pack has one); on the page, each loan's table by its own import, a replaced table before the first calculation, a
  reason without a date, one reason among several. Of 273 mutants of these functions (199 of the engine, 5 of the
  loader, 69 of the page), 258 are killed; the 15 left change nothing, or name the other of two facts of one day.
- **new:texts-of-this-round-not-true** (low): « Fix round 3 on the stack » above, PROGRESS and the commit message said
  that the forclusion started at such an acceleration on `61fa7ef`. It did not: of 6,000 random consumer files
  accelerated around such facts, none starts there on `61fa7ef` nor since; with fix round 3's window and without
  `_incident`'s guard, 584 do. The comments that spoke of reschedulings alone, or of any replacement of the table's first
  due date, say what the code reads: the surendettement measures too, and one recorded before the import.

### M3b-4 « consumer instalment loan »: on M3b-3's final head, `bd60f5b` (2026-12-30; carried on `d03e448`, `3ef4f12`, then `bbadaec`)

The slice of `b832969` put on M3b-3's final head: whatever it carried or had fixed early for M3b-3 leaves it — the
import of a rescheduling's table (`20261213090200` is now `20261211090600`'s function with the surendettement measures
added, compared line by line), the replaced table's window, `ScheduleLine.rebuilt`, the rows of
`test_engine_readings.py`, whose text is M3b-3's again. What the two share is written once, in M3b-3's shape, with this
slice's additions.

- **One rule for the first unpaid instalment** (`replay._Run._walk`), the professional prescription's (OQ-107) and the
  consumers' forclusion's (C. conso R312-35) alike; M3b-3's `_paid` and `_unpaid_at_our_start` go. (a) What is paid since
  our start pays the oldest instalments, each payment from the day it was credited, never when the bank took it back since
  (CA Paris 26 oct. 2023, OQ-118): an instalment paid since is no longer the first unpaid one, where M3b-3 kept it while
  the loan owed anything due (`test_the_first_unpaid_instalment_stays_so_while_the_loan_owes_anything_due`, now
  `test_an_instalment_paid_since_our_start_is_no_longer_the_first_unpaid`). (b) What our opening owes is read twice and
  the earlier date is the start, which claims less: by component, M3b-3's reading (the first instalment short of capital,
  or the first of the last ones whose own interest makes up the interest owed), and as one sum on the last instalments,
  this slice's. (c) A late or legal interest owed at our opening is in that one sum — « Le paiement partiel s'impute
  d'abord sur les intérêts. » (C. civ. 1343-1 al. 1): what the payments left short is the last instalment's — where M3b-3
  gave no date. No file has one today: an opening is boarded as capital, the seller's interest échu (EU 3.10) and two
  unclassified balances (`boarding/opening.py`). More than the instalments due by our start carry goes back to the
  contract's first; on a table a rescheduling put in place before our start, the prescription has no date until it is paid
  (maybe the table before's), when the forclusion that agreement restarted starts at that table's first instalment at the
  earliest (R312-35). (d) A rule that starts again after an event reads what falls due from that day on: no date where an
  instalment may have fallen unpaid unread, #39 due on the event's own day, and the acceleration where the table in force
  proves that none did (`test_a_rule_that_starts_again_after_an_event_reads_what_falls_due_after_it`).
- **Found while writing it**, in this slice's reading, a start too late (claims more): an instalment due since our start
  whose interest the run did not book (the client does not claim it, or an admissibility stopped it) counted for its whole
  sum, so that three unpaid instalments of 10,00 € of capital and 100,00 € of interest were read as the last one
  (`test_an_interest_not_booked_since_our_start_is_no_part_of_an_instalment_unpaid`).
- **A sum a correction adds since our start** is read as our opening's would be, the day it is booked, beside what was
  unpaid by then, never given to the last instalment due whatever it is worth: 71,45 € of interest booked on 20/10/2025,
  everything paid, are #40's 65,46 € and #39's (`test_a_sum_a_correction_adds_since_our_start_is_read_as_our_opening_s`,
  `test_a_correction_is_read_beside_what_was_left_unpaid_the_day_it_is_booked`). No screen books one on a loan today.
  That, a capital owed beyond a rescheduling's own table (no date, were it one cent) and a rule that starts again after
  an event before our start (the first instalment unpaid due from that day on) are the three starts M3b-3's sixth
  verification found too late in the function this one replaces; the rows of its four mutants are here too.
- **A table due first on a replacement's own day** (question 39 of the stack, this slice's 19): the professional
  prescription reads it as replaced, as the figures do and as M3b-3 does: no date. This slice read it both ways and gave
  the table's first instalment. The forclusion is still read both ways, and gives none.
- **Held by** `test_the_start_is_the_earlier_of_the_two_readings_of_our_opening` (Hypothesis, both kinds, an imputation
  day by day written apart) and by a campaign with fixed seeds, 24,000 professional and 28,000 consumer files, of which
  21,076 and 21,560 are compared (no replacement; no correction taking a sum below nothing, nor beside a credit or a
  payment of its day). On these files no start is later than either reading, nor than the imputation day by day of
  either; every one is that imputation's, but for 3 consumer files, earlier, where a correction takes an interest off.
  (Files drawn since gave later ones: « Carried on M3b-3's last head » below.) Where our opening owes no late interest
  and at most one month's, the start is `b832969`'s unless the capital short is of more instalments than the whole makes
  as one sum: the capital of 14, 11 687,32 €, and a month's interest are 12.7 instalments of 925,35 €. The earlier date
  is taken there too.
- **What moves.** Of the 319 golden cases, one: `pack-notice-before-start-returned-payment`, 453,34 € of capital due,
  #29's 212,55 €, #28's 211,50 € and part of #27's: 2025-06-05 for 2025-07-05. Of 5,000 random consumer files made to be
  behind at our start, 1,202 give another start than on `b832969`: 1,187 an earlier one, 15 a date where none was given (a
  late interest alone owed); of 5,000 others, of payments, returns and restarts, 1,272, all earlier. No figure moves on
  any. Three by hand, in exact fractions: 6 122,02 € of capital on 20 August 2025 is short from #21 (2024-12-05), 1 875,36
  € due being eight instalments of 234,85 € as one sum (#22); 238,29 € of interest is that of #21 to #29 (2024-12-05),
  seven instalments with the capital as one sum (#23); 3,75 € of interest is that of #27 to #30 (2025-05-20), #30's alone
  as one sum. Of M3b-3's 5,000 professional files, 164 start later than there, each after a payment since (a), and 183
  have no date where this slice gave one, on a table due first on a replacement's day; three by hand, one of them: 619,52
  € of #1's capital (22 July 2025) owed at our start, the 925,35 € paid on 22 October leave part of #2 (22 August). The
  prescription's date is displayed and stored nowhere: the golden cases and the tests alone read it (`Replay.limitation`).
- **« Conditions »**: `tableReplacedOn` is M3b-3's with the second kind of fact and its name; the new table is asked for
  only where the calculation asks for it. The import form's hint and the consumer loan's effect of a rescheduling now
  warn, as M3b-3's do, against importing the new table on a file whose calculation stops before it: a consumer file judged
  on 01/10/2025 and rescheduled on 20/10/2025 would lose 21,23 €. `table-replaced.fixture.json` keeps this slice's shape
  (a kind and a day), read twice with the two kinds exchanged, and gains M3b-3's three cases it lacked.
- **new:test-comment-names-the-wrong-instalment** (low): the instalment not read is #39 of 2025-09-10, due on the event's
  own day. **new:mutant-count-off-by-one-in-the-docs** (low): of fix round 4's 273 mutants, 258 were killed and 15 left.
- **Mutants**: 527 systematic ones of the merged functions and those beside them in the engine, 505 killed; the 22 left
  were read as changing nothing, but for three that name the other of two facts of one day; the independent
  verification's own sweep left nine that change a date, killed below. The page's 69, 67 killed; one names the other of
  two facts of one day, one differs only for two times within a millisecond. Among the engine's, by hand: reschedulings
  alone read as replacements, killed; the kind a reason or a note names taken from the file's first replacement, no
  change on 5,000 files of both kinds of fact, surendettement measures stopping the file.
- **Cost**: on the file of the professional 50k world, the replay makes 7,524 calls for 7,680 on `bd60f5b`; on two sets of
  250 random files of each kind, 4,860 and 2,828 for 5,174 and 2,913 there (professional), and 5,758 and 4,604 for 5,549
  and 4,273 on `b832969` (consumers).

**Carried on M3b-3's last head, `d03e448`** (2026-12-30, on `5c8da88`: M3b-3's fix rounds 6 and 7, and the four findings
of the independent verification of `5c8da88`; no migration, no founder question). M3b-3's function for the first unpaid
instalment is not brought back beside `_walk`: its behaviour and its rows are. Fourteen of its tests fail on `5c8da88`.
Thirteen hold a value that the rule above changes: (a), an instalment paid since our start is no longer the first unpaid
one; (c), a late or legal interest is of the last instalments, as one sum, where M3b-3 gives no date. The fourteenth
held a defect, the second below. Each keeps its name, but the two renamed on `bd60f5b`, with the value of this rule, by
hand.

- **new:opening-interest-read-on-an-instalment-whose-interest-is-not-booked** (medium; a wrong date on the card). Our
  start on the day an instalment falls due, whose interest the run does not book (the client does not claim it, or an
  admissibility came before): the seller's interest our opening owes was read as that instalment's, which our opening
  holds nothing of. Example 1's loan, our start on 2024-06-05, #15's day, 36,00 € of interest owed: #14's 37,62 €,
  2024-05-05, was read as 2024-06-05, and a rescheduling of 2026-06-20 « ayant expiré le 05/06/2026 » for 05/05/2026;
  one of 2026-05-20 did not see the forclusion acquired. An instalment due from our start on may owe the interest the
  run booked of it, in both readings (`replay._Run._due`;
  `test_an_interest_our_opening_owes_is_never_of_an_instalment_due_that_day`, both loans).
- **new:a-sum-booked-after-the-acceleration-is-not-read-for-the-forclusion** (medium; found on M3b-3's fix round 6). A
  sum a correction adds from the acceleration on, or once the file is hors calcul, our servicing ended or the table
  replaced, was left out, and the acceleration, or a later instalment, started the period. It is read on the last day
  read, after that day's payments, less what was taken back since: example 1's loan paid on time until its acceleration
  of 2025-12-10, 500,00 € of capital booked on 2025-12-15 are of 2025-10-05, as booked on 2025-11-20 or owed by our
  opening; with nothing paid, 2025-06-05 for 2025-09-05
  (`test_a_sum_booked_after_the_acceleration_is_read_on_the_last_day_read`). A legal interest the file computes itself
  is no such sum. Read so, a forclusion may turn out acquired before a rescheduling
  (`test_a_sum_booked_since_the_table_was_replaced_may_show_the_forclusion_acquired`).
- **new:correction-and-payment-of-one-day-misread** (low; no screen books a correction on a loan today). One day's
  corrections are read before its payments: a payment that paid one came after it. 12,00 € of late interest booked and
  paid the same day dated a start where nothing is unpaid; 71,45 € of interest booked, paid that day and taken back by
  the bank since, a month too late (`test_a_correction_and_a_payment_of_one_day_are_read_in_that_order`).
- **Found with them**, in the same reading of a correction, each with its test:
  - what the bank leaves of a payment, allocated again after a correction, was not counted the same on the correction's
    day and at the end: 12,00 € of it on a late interest made the sums unpaid more than the instalments may owe, and the
    start the contract's first instalment, 2023-04-05 for 2025-09-05
    (`test_what_the_bank_left_of_a_payment_is_read_the_same_on_a_correction_s_day`). It pays from the day it was
    credited, what was unpaid then
    (`test_what_is_allocated_again_since_a_correction_pays_from_the_day_it_was_credited`);
  - an interest booked and paid, or booked and taken back, the same day was read as a credit given back, which the next
    instalment owed again: 2025-10-05 for 2025-09-05
    (`test_an_interest_corrected_and_paid_the_same_day_credits_no_instalment_since`);
  - a credit on the legal interest made up for a late interest; each is counted apart, as in M3b-3's row;
  - an interest booked since takes the place a credit of our opening left on an instalment, in the reading as one sum
    too (`test_a_correction_takes_the_place_a_credit_of_the_interest_left`);
  - the note of a returned payment read a correction booked after it as one of the sums it had paid, and lost the last
    instalment it was imputed on: it names those it was imputed on as if nothing had been booked since (the eve of
    that correction, read with what the reading day knows: fix round 1 of the stacking, below)
    (`test_a_returned_payment_names_the_instalments_it_paid_beside_a_correction`,
    `test_a_returned_payment_s_note_reads_the_others_as_the_start_does`).
- **new:mutant-survivors-of-the-merged-function** (low) and the four of M3b-3's sixth verification: a row each
  (`test_corrections_are_read_whatever_their_number_and_their_order`,
  `test_the_first_unpaid_instalment_is_read_each_day_a_payment_or_a_credit_moves_it`).
- **new:same-day-reason-asks-for-the-superseded-table-here-too** (low) and M3b-3's fix round 7: both reasons,
  « Conditions » and the consumer loan's effect of a rescheduling ask for the table of the last rescheduling dated
  before the day the file's figures stop, surendettement measures', which stop them, included: a table those measures
  replaced is asked for no more (`calc-cards-schedule.test.ts`, `card.test.ts`).
- **new:texts-of-the-rebase-not-true** (low): two amounts in comments of `test_professional_loan_rescheduled.py`, and
  PROGRESS, which counted one migration of this slice for three.
- **Checked**, on 21,000 professional and 22,000 consumer random files with fixed seeds (corrections of every component,
  a payment taken back whole or in part, a file judged, rescheduled or accelerated before our start, our start on a due
  date, the contract's interest not claimed), against `5c8da88` and M3b-3's head: no total moves. On 14,000 of them the
  start is compared with an imputation day by day written apart by the verification of `5c8da88`, completed here with
  the sums booked late: 13,968 are its start, 32 are earlier, none is later, none given or left out against it. The
  earlier ones hold a capital ahead of its table on the day read, or a credit on an interest, which covers what is owed
  of the last instalments first (claims less). The Hypothesis property draws our start on a due date, an interest not
  claimed, corrections of any day and an acceleration
  (`test_the_start_is_the_earlier_of_the_two_readings_of_our_opening`). The 319 golden cases, and M3b-3's 255 on this
  code: 0 differences.
- **What moves**: only files with a correction, or with an instalment due on our start whose interest is not booked. Of
  the professional ones, against `5c8da88`, 533 starts are earlier, 65 dated where none was, 29 no longer dated and 11
  later; of the consumer ones, 727, 69, 12 and 23. The later ones are the imputation's own on the 25 that were compared
  with it, each of the others a correction and a payment of one day. Against M3b-3's head, the starts later there are
  (a)'s, what is paid since our start, a credit or a capital paid ahead on the oldest instalments: of the 839 of the
  6,000 compared, 838 are the imputation's own, one earlier than it. Three by hand: 1 052,25 € of capital and 0,01 € of
  late interest owed by our opening (#25 to #29), #30 to #33 paid on their days, 200,00 € of late interest booked and
  paid on 5 December 2025 with #33, leave 1 252,26 € of instalments, five of 234,85 € and 78,01 € of #28, 2025-07-05,
  for 2025-06-05 on `5c8da88`, which counted the 200,00 € again; 500,00 € booked after the acceleration are #33's
  216,84 €, #32's 215,76 € and 67,40 € of #31's, 2025-10-05; 36,00 € of interest owed on 2024-06-05 are of #14's
  37,62 €, 2024-05-05.
- **Mutants**: 470 systematic ones of the functions of this reading and of the returned payment's note, 434 killed; the
  36 left changed no date, note or total on 3,500 random files drawn for it, half of them with corrections that add or
  take off, some on a payment's day, and were read as changing nothing: some did, as the next verification showed with
  other files (fix round 1 of the stacking, below). Two that did were alive until the last sweep and have their row
  (`test_a_correction_after_a_capital_paid_ahead_is_of_the_last_instalments`,
  `test_a_partly_returned_payment_s_note_reads_no_correction_booked_after_it`). Twenty-seven by hand, M3b-3's of its fix
  round 6 said again on this reading, V13, V15, V21 and V25 among them: 23 killed. Four change nothing: the reading as
  one sum always made, which gives the same dates, as `_walk` says; and three on the last day read of a forclusion that
  may have run out before a restart (read when nothing is booked late: the day before gave the same; left out when it is
  the first day, read already; read when it is the restart's own day, which it never is). On the page 20, all killed.
- **Cost**: the file of each 50k world makes 7,527 function calls a replay (professional) for 7,580 on M3b-3's head and
  7,527 on `5c8da88`, and 14,737 (consumer) for 14,746 there; two sets of 250 random professional files, 4,891 and 2,823
  for 5,048 and 2,867 on M3b-3's head. The interest the run booked is read once a loan, no longer once a day read, and a
  loan without a correction looks for none: the same dates, notes and totals on 23,000 files with and without that.

**Fix round 1 of the stacking** (2026-12-31, on `259a4d4`: the five findings of its independent verification, all low;
carried on M3b-3's `3ef4f12`, its fix rounds 8 and 9; no migration, no founder question; no total and no golden case moves).

- **new:returned-payment-note-counts-what-is-left-of-a-later-payment** (low; a false statement on the card, beside a
  correction, which no screen books on a loan today): the note of a returned payment was read on the eve of the first
  correction booked after it, with what was known then. 234,85 € of 2025-09-10 paid #30 alone and are taken back after the
  acceleration; of 234,85 € of 2025-10-06, 200,00 € are left on 2025-10-20; one cent of capital booked on 2025-10-15 made
  the note say « échéances du 05/09/2025 au 05/10/2025, sur lesquelles s'imputait le paiement du 10/09/2025 ». That eve is
  read with what the reading day knows (`_Read.known`): what is left of a payment, allocated again since, pays from the
  day it was credited, a late interest it paid included, be it credited before the returned payment or after
  (`test_a_returned_payment_s_note_knows_what_is_left_of_the_others`). Found with it, in the same reading:
  - the instalments fallen due between the correction and the reading day are asked for (`_asked_since`): an earlier
    payment may leave them to the returned one, #31 after a correction of 2025-09-20 was not named, or the note was missing
    (`test_a_returned_payment_s_note_asks_for_the_instalments_due_since_a_correction`);
  - a credit of interest booked since takes nothing off them (`booked_by`;
    `test_a_returned_payment_s_note_reads_no_credit_booked_since`);
  - a payment that paid nothing but such a correction, another one's rest having taken its place, is noted with it
    (`test_a_payment_that_paid_but_a_correction_booked_since_is_noted_with_it`).

  So the note is the one of the same file without what was booked after the payment, but for what another payment, itself
  taken back since, was allocated after that correction (fix round 2 below). On 9,000 random files, 2,845 with a
  note, a procedure cost booked since changes 11, a payment having paid it, for 59 on `259a4d4`; on 6,000 others, 21 notes
  that an imputation day by day written apart contradicts there are its own now, and one is left: 34,32 € of legal interest
  beside a credit of our opening's, read as the start reads them (claims less).
- **new:returned-payment-note-names-an-instalment-of-nothing** (low; the same note, already so on `5c8da88`): a payment
  that left nothing unpaid was said imputed up to the last instalment due, be it a month the table suspends, 0,00 € due.
  It is said up to the last one it found unpaid; and such a month is no instalment in the whole reading (`_due`): where
  our opening owes more than the table carries, a table beginning with one gave that month as the start, and gives now the
  first instalment that carries something, the earliest day an incident can have
  (`test_a_month_suspended_is_no_instalment`). Of 12,600 random files, some with such months, nineteen starts move, each
  from a month of 0,00 € to the next instalment, or to none when no other is due.
- **new:mutant-survivors-of-the-corrections-reading** (low): thirteen mutants that change a date or a note, alive on the
  tests, one of them read before as changing nothing (the loan a correction is booked on). Twelve are killed; the
  thirteenth's code is gone, the payments the bank had taken back by the reading day being known on the eve too. The rows:
  `test_a_correction_of_the_file_s_other_loan_says_nothing_of_this_one`,
  `test_what_a_correction_adds_is_read_to_the_cent_component_by_component` (professional loans),
  `test_one_cent_of_late_interest_booked_and_paid_the_same_day`,
  `test_a_payment_taken_back_since_the_day_read_is_read_to_the_cent`,
  `test_an_interest_booked_late_takes_a_credit_first_beside_a_capital_unpaid`,
  `test_as_one_sum_an_instalment_carries_what_a_credit_left_of_its_interest`,
  `test_what_falls_on_the_restart_s_own_day_is_read_after_it`, `test_a_payment_that_paid_two_loans_is_noted_on_each`,
  `test_a_note_before_a_correction_reads_no_payment_taken_back_since` and
  `test_a_payment_before_any_instalment_was_due_is_noted_as_without_a_correction`; and four of this round's own sweep
  (`test_a_payment_whose_return_a_capital_paid_ahead_covers_is_not_noted`,
  `test_a_loan_s_note_leaves_the_other_loan_s_start_as_it_is_read`,
  `test_a_returned_payment_allocated_in_steps_paid_what_was_corrected_between_them`,
  `test_a_correction_of_the_capital_takes_nothing_off_the_next_interest`).
- **new:forms-ask-for-the-table-of-a-rescheduling-dated-the-day-the-file-stops** (low; M3b-3's fix round 8): the import
  form and both effects of a rescheduling on the fact form say « avant ce rééchelonnement ou le même jour » and « ce
  jour-là ou avant ». Rescheduled and judged on 2025-11-15, or under surendettement measures of that day, a consumer loan is
  computed at 4 307,15 € on the contract's table (4 246,66 € and 21,23 + 20,17 + 19,09 = 60,49 € of interest), 4 246,66 €
  once the rescheduling's own is imported, the stop the only reason; measures that replace the table stop the file that very
  day, and their own is never asked for
  (`test_a_file_stopped_by_the_replacement_s_day_keeps_the_table_it_replaced`).
- **new:progress-and-the-commit-still-say-the-24-mutants-left-change-nothing** (low): PROGRESS and the commit message say of
  the 24 what this block says; and of the 40 of the carrying on `d03e448`, that some changed a date or a note.
- **Checked**: on 12,600 random files of both kinds, one loan or two, a restart since our start, payments taken back whole
  or in part, corrections, against `259a4d4`: every total, status, line and other note the same, nineteen starts moved as
  said above; on 12,000 consumer files accelerated with payments taken back since, no note lost, none added.
- **Mutants**: 510 systematic ones of the eleven functions of the reading and the note (`_Run._incident_arrears`, `_walk`,
  `_unpaid_at_most`, `_last_reached`, `_returned_notes`, `_as_imputed` and those they read), 472 killed; the 38 left were
  read then as changing no date, note or total on 3,500 random files: some of them change one and have their rows since
  (fix round 2 below). They read more than is needed (a loan without a correction, a payment
  never taken back, the reading as one sum without such an interest), drop a guard that another one doubles, or order two
  sums of one day that are taken off alike. 64 by hand, 63 killed, one writing a cache that nothing reads after; on the
  page 3, all killed.
- **Cost**: 1.2 % more function calls a replay at most, on seven sets of 120 random files.

**Fix round 2 of the stacking** (2026-12-31, on `a2f8f2d`: the four findings of its independent verification, all low; still
on M3b-3's `3ef4f12`; no migration, no founder question; no total and no golden case moves).

- **new:returned-payment-note-misses-a-step-allocated-after-a-correction** (low; a false statement on the card, beside a
  correction, which no screen books on a loan today): on the eve of a correction, what another payment was allocated after
  it was left out when that payment was itself taken back later, even after the last day read. 234,85 € of 2025-09-06, of
  which 134,85 € were allocated that day and 100,00 € on 2025-10-20, are #30's, 234,85 € of 2025-10-06 #31's, both taken
  back on 2025-11-02, after the acceleration: one cent of capital booked on 2025-10-15 made the second one's note say
  « échéances du 05/09/2025 au 05/10/2025 ». Such a step, allocated by the last day read, its return after it, pays from the
  day its payment was credited, unless the reading leaves that payment out
  (`test_a_returned_payment_s_note_knows_the_other_s_later_steps`). So the note is the one of the same file without what was
  booked after the payment. Found with it: a returned payment was noted, as if it had moved the start, on files whose start
  is the same had the bank taken nothing back: seven of 12,000 random files, none now.
- **new:an-interest-credit-taken-back-gives-an-instalment-more-than-its-own** (low; a start one month too late beside a
  correction of the contract's interest; already so on `259a4d4`, both loan kinds): what a correction gives back of a credit
  was taken off the next instalment, not off the credit still left. 10,00 € of capital more than the table are #29's, #30
  unpaid: the start is 05/08/2025; with 50,00 € of the contract's interest credited by our opening and booked back on
  2025-08-25, the same 4 256,66 + 21,23 €, #30 was read with 50,00 € of interest unpaid of its 21,23 €, and #29 left out:
  05/09/2025. One running credit, now: each credit and each sum given back before an instalment falls due, then what is left
  covers at most that instalment's interest (`_interest_booked`;
  `test_a_credit_taken_back_leaves_each_instalment_its_own_interest`). The same misreading could also leave an instalment
  less than it has unpaid, and the start on one paid long since: of 45,000 random files three starts move, each one to three
  months later, to the instalment an imputation made by hand gives.
- **new:a-month-of-nothing-is-still-the-next-instalment-due** (low; no date where there is one, or a wrong reason; both claim
  less): the rule « a month of 0,00 € is no instalment » is one function, `_asks`, now read in the two places that missed it
  too. The next instalment an unread incident may fall on (`_next_due`): #30 paid, the file judged on 2025-10-01, #31
  suspended, accelerated on 2025-10-28, the forclusion starts on that day, no longer « aucune date », and the professional
  prescription likewise (`test_a_month_suspended_is_not_the_next_instalment_due`,
  `test_a_month_suspended_is_not_the_prescription_s_next_instalment`). The first instalment the two years run from before
  our start (`_acquired`): on a rescheduling's table of twelve months suspended, then #13 of 2023-12-05, the card names that
  date, not 05/12/2022, and says that the forclusion could not be acquired before the measures of 2025-06-01
  (`test_the_two_years_run_from_the_first_month_that_asks_for_something`). A table's first line, suspended or not, still says
  since when the table is in force, so which rescheduling put it in place.
- **new:four-mutant-survivors-of-the-returned-payment-note** (low): four mutants alive on the loans' tests and goldens, each
  changing a note, one of them among the 38 above; the code was right, its rows were missing
  (`test_a_step_that_paid_nothing_does_not_date_what_a_payment_paid`,
  `test_a_payment_in_steps_is_noted_beside_what_a_later_one_paid`,
  `test_a_note_before_a_correction_reads_a_payment_taken_back_on_the_last_day_read`, and a correction of 2025-10-05, #31's
  own day, in `test_a_returned_payment_s_note_asks_for_the_instalments_due_since_a_correction`).
- **Checked**, against `a2f8f2d`: on 45,000 random files, 30,000 of them small consumer loans with corrections and payments
  allocated in steps, 15,000 of both kinds, one loan or two, no total and no other note moves, the three starts above do,
  and the note of a returned payment on 173. A correction of 0,00 € on a random day changes nothing on 20,750 files (on the
  10,000 small ones, three notes before); a month of 0,00 € put in a table changes no start, no note of the forclusion and
  no total on 17,709, but 61 where it comes before the table's first line with a rescheduling or measures dated between the
  two: that line says since when the table is in force.
  An imputation day by day written apart, on 22,000 files with corrections, partly returned payments and suspended months:
  no start later, none missing (one before), 29 earlier, the same as before (claims less).
- **Mutants**: 28 by hand on the four fixes, 27 killed, one equivalent. The seventeen functions of the reading and of the note swept
  again, 662 systematic ones, their survivors now compared on small loans whose payments are allocated in steps, with
  credits, sums taken off and sums booked late: seven more changed a date or a note, or made the note fail, some of them
  among the 38 above. The code was right, and each has its row: a line of
  `test_what_is_allocated_again_since_a_correction_pays_from_the_day_it_was_credited` and one of
  `test_an_interest_booked_late_takes_a_credit_first_beside_a_capital_unpaid`,
  `test_two_corrections_booked_late_that_cancel_change_nothing`,
  `test_an_interest_taken_off_covers_no_capital_booked_the_same_day`,
  `test_a_capital_taken_off_covers_no_interest_booked_the_same_day` and
  `test_a_payment_that_paid_what_no_instalment_carries_is_noted_on_the_first`. The 36 left change nothing on 40,000 such
  files, each read.
- **Cost**: 0.4 to 2.7 % more function calls a replay than `a2f8f2d`, on ten sets of 120 random files.
- **Found by this round's runs in M3b-3's code (`3ef4f12`, the same there)** (low here): on one of 36,000 random files of
  several debts with an instalment of another one due on our start (seed 73971), « rien n'était dû » was stated where one
  division of the payments says « réglé »; the acceleration is counted in neither, no amount moves. Closed since, in
  M3b-3's own round (« Fix round 10 on the stack » above), which this slice carries (fix round 3 below).

**Fix round 3 of the stacking** (2026-12-31, on `6ded88f`: the five findings of its independent verification, all low;
carried on M3b-3's `bbadaec`, its fix round 10; no migration, no founder question; no total and no golden case moves).

- **new:a-returned-payment-s-note-ends-before-it-begins** (low; a false statement on the card, brought by fix round 2, beside
  a correction, which no screen books on a loan today). 100,00 € of #29's capital owed by our opening, #30 due; 234,85 €
  credited on 2025-09-10, allocated on 2025-09-20, 22,30 € of the contract's interest booked on 2025-09-15 between the two;
  accelerated on 2025-10-04; the bank takes 30,00 € back on 2025-10-20: « échéances du 05/09/2025 au 05/08/2025 ». On the
  correction's day, the reading after the payment counted its later step, the one before it nothing of what the bank had
  left. The two findings below are its cause; no note now, since the start is the same without that return.
- **new:what-the-bank-left-of-a-payment-allocated-after-a-correction-is-not-read-on-its-day** (low; a start up to several
  months too late, beside a correction; both loan kinds, already so on `a2f8f2d`). In that file, the 204,85 € left paid from
  2025-09-10 whether they were allocated that day or ten days later: #29's 100,00 €, #30's 21,23 € of interest and 83,62 €
  of its capital. The 22,30 € booked on 2025-09-15 are then #30's 21,23 €, paid, and 1,07 € of #29's: the start is
  05/08/2025, no longer 05/09/2025
  (`test_what_the_bank_left_of_a_payment_allocated_after_a_correction_paid_from_its_day`).
- **new:what-the-bank-left-of-a-payment-is-counted-whole-on-the-instalments** (low; a start too late, or no note where one is
  due, once a cost, a late or a legal interest is owed; already so on `a2f8f2d`). What is left was set whole against what
  the payment had paid of the instalments, the costs and the late interest it had paid left out. 334,85 € of 2025-09-10 paid
  #30's 234,85 € and 100,00 € of costs; the bank takes 100,00 € back: what it left paid #30's interest, the costs and
  113,62 € of its capital, so #30 is short of 100,00 €, 05/09/2025, not the acceleration's day. One function says it for
  the three findings, `_Run._imputed`: what the payments paid of the loan, each from the day it was credited; of one the
  bank took back, what it left pays the sums the payment paid, in the same order
  (`test_what_the_bank_left_of_a_payment_paid_in_its_own_order`).
- Found with it, in the same function: **a payment taken back twice**, once by the day read and again after it, beside a
  correction. What was allocated after the second return was read on the sums of the first allocation, gone by the day read,
  the note counting the second one whole beside them: « du 05/09/2025 au 05/04/2023 », the contract's first instalment, on
  `6ded88f` as with the change the verification proposed. It is read on the allocation the file had on the day read, alone
  (`test_a_payment_taken_back_twice_is_read_as_the_file_had_it_on_the_day_read`).
- A property holds them: a payment allocated on the day it was credited or later, taken back in part once or twice, beside a
  cost, a late interest or a correction. Taken back after the day read, the start is the one of what is left of it, paid
  alone; the note stands where the returns made after that day move the start, and never ends before it begins
  (`test_what_the_bank_left_of_a_payment_is_that_money_paid_alone`). As before: what the ledger had allocated again by the
  day read is read as it allocated it; and a return that takes back a late interest alone may move the start without a note,
  the payment having been imputed on no instalment.
- **new:two-mutant-survivors-of-the-first-unpaid-instalment** (low): the code was right, two rows were missing: the credit
  our opening shows, from our start on (`test_an_opening_credit_covers_an_instalment_due_the_day_after_our_start`), and the
  late interest another payment's later step paid
  (`test_a_returned_payment_s_note_knows_the_late_interest_another_s_later_step_paid`).
- **new:nothing-due-stated-where-one-division-says-paid** (low here): closed by M3b-3's fix round 10, carried; nothing of it
  is this slice's own. Files 73971 and 109769 read « indéterminée »
  (`test_what_a_debt_owes_since_is_counted_in_each_division`). M3b-3's own verification of `bbadaec` then found, in that
  slice's code, « rien n'était dû » still stated against one division on rarer files, where money paid on another loan goes
  beyond what was due that day, and an instalment paid whole the day before it falls due read as unpaid by a notice: both
  are being fixed there, this slice to be carried on that head.
- **Checked**, against `6ded88f`. One payment taken back in part after the day read, beside costs, a late interest or a
  correction, on 12,687 random files: 478 started later and 1,877 earlier than the same money paid alone on its day, none
  now. On those files and 7,313 more of the same payment taken back by the day read too, 284 notes ended before they began,
  none now. On 14,898 files of one to three payments, allocated in one or two steps and taken back up to twice, each payment
  that lost a part of an instalment by a return made after the day read is noted when these returns move the start, and no
  other: 139 files lacked a note, 124 had one that ended before it began, five had one though the start does not move, and
  nine started later than without the return; none now, nor on 3,961 files of two loans. An imputation day by day written
  apart, which now reads what the bank left in the payment's order too, on 20,000 files of both loan kinds with corrections,
  partly returned payments and suspended months: no start later (one before), none missing, 24 earlier (claims less; 29
  before). On 15,000 mixed files no total moves; the start does on 155 (142 later, 13 earlier), a note on 45.
- **Mutants**: 14 by hand on the changed lines, the findings' own among them, all killed (one, a late interest what is left
  paid in part, had no row: `test_what_the_bank_left_of_a_payment_paid_the_late_interest_it_had_paid`). The changed
  functions swept, 160 systematic ones: 150 killed, 10 left, equivalent, each read. It gave two rows: a first return on the
  very last day read, in the row above of a payment taken back twice, and what is left of a payment of two loans
  (`test_what_the_bank_left_of_a_payment_of_two_loans_is_the_loan_s_that_has_it`).
- **Cost**: 0.3 to 9 % fewer function calls a replay than `6ded88f`, on ten sets of 120 random files.

## Left open
- M3b-4 (OQ-112, OQ-113, OQ-115, OQ-118, OQ-119, OQ-120): a restart after the forclusion is acquired, on or after an
  acceleration (its very day, or one the run does not count), what makes a rescheduling « conclu entre les intéressés »
  (and one known from the tape only; whether an instalment due on the agreement's very day is an incident after it,
  review round 6 — no date turns on it while no record says a table is the agreement's, review round 7), which surendettement decision moves the start, an instalment paid by a payment
  later returned, CPC 642 al. 2 — each the conservative default, « à vérifier » on the card, for counsel. A restart
  after the forclusion's uninterrupted last day while a recorded court claim's instance may run (its end and outcome
  not recorded, C. civ. 2242, 2243): the earlier start kept when the table recorded is the one in force before the
  restart (on any other, no date whatever the claim: review round 3), « à vérifier » (founder question 17, on OQ-112).
- M3b-4: the replay reads a loan's latest schedule (M3b-3); before a rescheduling during our servicing, the replaced
  table's instalments are not read (their interest, the capital not yet due); after a recorded replacement whose own
  table is not recorded, nothing more of the loan is computed but the imputation of payments on what was due the day
  before, the capital not yet due then held, the file provisional (review rounds 5 and 6, `schedule_replaced`); an
  imported table whose first instalment falls on a replacement's day is read both ways — an import names no agreement
  (a table rebuilt from the contract's terms is the contract's: review round 8) —, the figures as replaced on its first
  day (provisional, `schedule_same_day_replacement`) and a forclusion date only when both readings give it, none as they
  stand (review round 7, founder question 19, superseding 18: b, a way for ops to say which agreement an imported table
  belongs to, is a later slice). A reading of the first unregularised incident cut before it reads one (a table
  replaced by one not imported, the file hors calcul, our servicing ended) gives no forclusion or professional
  prescription date (review round 8, founder question 20, OQ-121), and a replacement the tape alone reports before the
  recorded table's first due date no forclusion date (founder question 21, OQ-120): each the conservative default, « à
  vérifier ». The forclusion
  reads each schedule only in its window and says when it cannot (`forclusion_restart_unread`, `forclusion_start_unread`:
  no date, founder question 13); reading every imported version and the table the terms rebuild waits for the replay's
  figures to follow each version (a later slice).
- M3b-4: the forclusion dates are computed for the golden cases and the replay; nothing displays them yet (the M3-06
  alerts will, design §17).
- M3b-2 (OQ-104, counsel): L218-2's start is « la date de la connaissance des faits qui permet au professionnel
  d'exercer son action », which the completion of the works or the performance of the services can characterise (Cass.
  1re civ. 19 mai 2021, pt 7); the file holds neither, so the pack starts the two years at the invoice's issue date when
  earlier than its due date, « à vérifier » in L218-2's and the decision's notes. Whether an invoice is issued once the
  services are performed (its issue date then the latest known bound) is the question; a performance date on the tape
  or the item would move the start, none is mapped. (Review round 1 moved the card's `term_missing`/`term_false` split
  and `acceleration_not_justified`'s cause, which are no legal question, to PROGRESS « next »; both are built with M3b-3:
  `term_false` apart from `term_missing`, and `acceleration_not_justified` carries its cause.)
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
  at the earliest), but a waiver from origin lowers earlier days (every version it reaches, whatever its day: M3b-1
  follow-up verification), and the plan then restates the allocations it changes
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
- M3b-1 review round 1 (UIO-4, UIO-5): ~~a netting's lines and a direct payment have no DB-path test~~ (built with the
  M3b-1 follow-up review round 1, F1 and F3); an engine entry blocking its file (`ledger_unsupported`; no engine entry
  exists before M3c-1) still has none, nor the summary's « autres sommes » with an unclassified amount (no B2B rule
  posts one). Default: each with M3c-1, the first slice that posts from the engine and reads them back.
- ~~M3b-1 follow-up review round 3: a loan's instalment falling due between a payment's value and booking dates is a
  rise (`replay._not_yet_due` holds its capital back until then: 18 021,97 € read at E against 17 096,62 € at B on a
  probe), which `facts.read_days` does not read; the harness refuses a value date on a file with one.~~ Built by
  construction in review round 5: such a file claims more on some day read earlier and is read at its booking dates;
  the guard is lifted.
