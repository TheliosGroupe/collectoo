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
  on the capital, the late margin and capitalisation stop (OQ-58); **liquidation is hors calcul** (L641-3, both
  versions from 2016-01-01: « … par la première phrase de l'article L. 622-28 … »).
- **The contractual indemnity** once per loan, at its acceleration, the clause's percent of principal and échu contract
  interest, after a notice (C. civ. 1231-5 al. 1 and 5). **Capitalisation** only by the clause, a whole year after the
  late interest's first day, never after an opening (C. civ. 1343-2; L622-28 « … les intérêts échus de ces créances ne
  peuvent produire des intérêts. »).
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
  down to 0 (`private.schedule_lines_error`); never an extract, never completed by a guess. The loader reads each
  loan's latest version.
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
  `delay_not_expired:<received>:<last day>` — a later notice of the loan whose delay had not expired on the acceleration's
  date (received after it included) defeats it the same way (CA Angers 16 juin 2026, 21/01605, described in the plan
  exactly as it holds: a waiver on its facts; the engine judges none; new **OQ-106**).
- `engine.readings`: the notice was « restée sans effet » when the arrears due at its receipt were unpaid at the end of
  its delay's last day (a probe replay of the file through that day: `arrears(L) − due_in(r, L] > 0`; OQ-108). Each input
  the file does not date is read both ways — a bank payment whose two dates straddle the last day (Cass. 1re civ. 23
  juin 1993: a transfer pays once credited, « le paiement était tardif »; OQ-62), money pending (rejected, or at each
  of its dates), a payment taken back by then, the seller's payments before our start — and an outcome is stated only
  when every reading gives it: `counted`; `regularised` (a note, the loan running on its schedule, « à vérifier »);
  else `blocked: acceleration_undetermined` with the tokens of what decides. Bounds (claims less): more than three
  uncertain payments in one delay (`payments_beyond_three`), a payment moved more than three times
  (`payment_moves_beyond_three`), several loans with money pending or a payment taken back (`several_loans_pending`,
  `several_loans_taken_back`). Moves are noted with their dates (`payment_moved`).
- A schedule stream's `until` reads the counted acceleration where the pack reads a notice; a regularised one ends
  nothing; any other recorded acceleration still ends it (claims less, as M3a-4).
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
answered by one probe of the partial index `account_pending_reading_idx`. pgTAP 054 pins the settings.

Every new read — the loader's schedules and money pending, the helper's — reads each table through its key in a lateral
subquery (`offset 0`), whatever the statistics (brief B5): `test_pending_reads_integration.py` plants 10,000 other files
in each table read and fails on `= any(array)` joins (the first version's sequential scans of `payment` and
`account_party`). The helper runs with sequential scans off: in a loan servicer's book its first question (« has this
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
  fixture.
- The fact form on a loan pack: a notice's « Délai de régularisation laissé (jours) » (0–365); an acceleration's «
  Mise en demeure préalable », required, from « Choisissez… », the file's live notices recorded with their document and
  dated on or before the acceleration (re-filtered when the date changes), each labelled with its receipt and delay, and
  « Aucune — la déchéance ne sera pas comptée »; effects said before sending; fact rows show a notice's delay and the
  notice an acceleration rests on.
- « Conditions »: each loan's schedule (source, version, next instalments) and « Importer le tableau d'amortissement »;
  the refused direct payments to « Classer ».

## Decision — Consumer instalment loan (M3b-4)

Plan `docs/design/m3b-4-plan.md` (its §1 the reading table, every text and decision read on LibreJustice on
2026-12-12; its §10 the founder questions 1–12 with their defaults, each built). Two generated migrations
(`make rule-packs`): `20261213090000_rule_pack_consumer_instalment_loan_consumer_credit_ccd2_20261120_r1.sql` and
`20261213090100_rule_pack_consumer_instalment_loan_consumer_credit_pre_ccd2_20161001_r1.sql`; no hand-written migration
(M3b-3's `private.pack_reads_pending`, the loader's schedules and money pending, and M3a-3's whitelist and
capitalisation guard already name both consumer regimes). The M3b-3 readings of an acceleration's notice (brief B2),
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
  day read counts. Hypothesis properties check the walk-back against brute-force oldest-first imputations, with both
  bank dates and on a day before our start. The anchor is the same for the professional loan's prescription (OQ-107):
  the M3b-3 golden cases are unchanged.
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
  `forclusion_start_unread` `<kind>:same_day`), the professional prescription the earliest incident either dates when
  no reading is cut before an earlier one could fall (review round 8). A table rebuilt from the contract's own terms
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
- **LAW-9** (low): every « … » cut in the engine's sources is « […] »; guard `test_quote_cuts.py` (red on 469bfd4).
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
- **PROGRESS's golden counts** (low, new:progress-golden-counts-stale): « 23 golden `pack-*` cases (105 in all) » were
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
  judges no waiver); the prescription runs from the earlier of the first unpaid instalment and the acceleration; what
  regularises a notice (partial payments, instalments falling due in the delay, money pending) — each the conservative
  default, « à vérifier » on the card, for counsel.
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
