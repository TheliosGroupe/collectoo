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
  2026-12-04).** Every pack, B2B included, as `private.encaissement_date` (founder #2). As first built and through
  round 4 the loader moved or held a payment by rules (never inside a netting taken back by the booking date, round 2;
  nor inside any other rise, round 3; at the booking date when a return would give back other lines, round 4); review
  round 5 below replaced them: the earlier date is used only when the file so read claims no more than at its booking
  dates on every day, else the booking dates. L441-9 I (both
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
  card's own words » fails on any « » quote on those lines, or on CALCULATION_RULES' new « Payment date » row, that the
  card's functions or a card's title do not produce.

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
  fractions). **Decision: the earlier-date reading is used only when it claims no more on every day.** A file with a
  payment its value date counts before its booking date (from our start) is replayed twice — those payments at their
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

## Decision — B2C pack (M3b-2)

Plan `docs/design/m3b-2-plan.md` (its §1 the reading table, every text read on LibreJustice on 2026-12-12). Three
migrations: `20261210080000_rule_pack_b2c_invoice_consumer_b2c_20161001_r1.sql` (`make rule-packs`; `20261209090100`
until review round 2), `20261210090000_calc_card_limitation.sql` and `20261210090100_engine_dirty_chunk_keyed.sql`
(review round 2: the job's chunk read, M3b-1's code).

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
  not (red on b0f1a49 and 181852c). Now (migration `20261210090100`) the function also runs with `enable_sort = off`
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
null (1); in the worker, the fixture generator without charges (2 tests) and the golden tie without charges (1). The
SQL function's mutants: see the final runs (pgTAP 053).

Left open: none.

## Left open
- M3b-2 (OQ-104, counsel): L218-2's start is « la date de la connaissance des faits qui permet au professionnel
  d'exercer son action », which the completion of the works or the performance of the services can characterise (Cass.
  1re civ. 19 mai 2021, pt 7); the file holds neither, so the pack starts the two years at the invoice's issue date when
  earlier than its due date, « à vérifier » in L218-2's and the decision's notes. Whether an invoice is issued once the
  services are performed (its issue date then the latest known bound) is the question; a performance date on the tape
  or the item would move the start, none is mapped. (Review round 1 moved the card's `term_missing`/`term_false` split
  and `acceleration_not_justified`'s cause, which are no legal question, to PROGRESS « next »: M3b-4 and M3b-3.)
- M3a-4 verifier lows: in a file with several loans, an event-anchored charge (D312-16, the contractual indemnity) is
  computed once, on the first loan (`replay._file_item`), with the file's exclusive groups: the other loans get none
  (claiming less, never more). Default: per loan, each with its own acceleration and exclusive group, in the slice that
  boards a file with several loans (M3b-3 instalment items, M3b-4 consumer pack), with a two-loan golden case.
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
  pt 25, OQ-56) needs instalment items (M3b-3).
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
