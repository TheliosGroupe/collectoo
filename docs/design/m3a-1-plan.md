# M3a-1 « Rates » — plan as built (ROADMAP M3-01)

Design: `docs/design/m3-calculation.md` §5.1 (`rate_index`, `rate_value`), §6 (rate tables), §13 (« Taux »), §14.4–§14.5,
§15 (lookups keyed), §17 row M3a-1; ADR-0005; `docs/CALCULATION_RULES.md` §4. Decisions: ADR-0015 « Rates (M3a-1) ».
Base: `main` at 16c1ac1 (PR #54). One migration, `20261205090000_rates.sql`; no ledger write.

## 1. Data provenance

| Index | Semesters | Source | Read |
|---|---|---|---|
| `legal_rate_consumer_creditor`, `legal_rate_other` | 2015-H1 … 2026-H2 (24 semesters, 48 values) | each semester's arrêté « relatif à la fixation du taux de l'intérêt légal », opened in full on LibreJustice (`get_norm`), article 1 quoted verbatim (2024-H2: the arrêté was published as an extract with no numbered article; its whole published text is quoted); JORF date and NOR where the JORF notice was opened | 2026-11-29, two readers and a blind cross-check, disputes settled |
| `ecb_mro` | 30 monthly observations, 2019-01-01 … 2026-10-01, among them every 1 January and 1 July from 2019 to 2026 (16) | the Official Journal C notice « Interest rate applied by the European Central Bank to its main refinancing operations: X % on 1 <month> » (English HTML on `eur-lex.europa.eu`), quoted with its footnote; four notices corrected by a corrigendum (1 Aug, 1 Oct, 1 Nov 2022; 1 Mar 2023), both texts quoted, the corrected value loaded; no corrigendum concerns a 1 January or 1 July notice | 2026-11-29 (curl through the session proxy; no host refused) |

- No semester was left without an arrêté read in full, so no legal-rate semester of the span is Missing. Before 2015 (one
  single legal rate) and from 2027-H1 every lookup is `Missing`; the ECB index is `Missing` before 2019-H1 and from
  2027-H1. *(2026-12-27: both legal rates of 2027-H1 are loaded, §6; from 2027-H2 they are `Missing`, the ECB index still
  from 2027-H1.)*
- Nothing is derived: no legal rate from D313-1-A's formula, no ECB value between two notices. The OJ notices give the
  rate « on 1 <month> » (footnote (1): « Rate applied to the most recent operation carried out before the indicated
  day »), never the ECB's own change date, so the ECB index holds **observations** (one day each, the notice's day),
  not intervals (§2.2). L441-10 II reads only the 1 January and 1 July values.
- Each value is checked against its quote at load time: a legal value must be the one printed after « 1° » (consumer
  creditor) or « 2° » (other cases) for the semester the quote names; an ECB value must be « X % on 1 <month> <year> »
  for its own day, the corrigendum's « read » form when one corrected the notice.

## 2. Model

### 2.1 Tables (public, global reference data)

- `public.rate_index(code pk, label_fr, kind legal_rate|ecb_mro, creditor_category consumer_creditor|other|null,
  periodicity semester|observation, legal_basis, legal_url)`: three rows, written by the migration.
- `public.rate_value`: one row per YAML entry. `id` = UUID v5 of `rate_value:<index>:<valid_from>:r<revision>` (the
  Python book returns the same id the database has); `periodicity` copied from the index under a composite FK;
  `valid_from`, `valid_to` (exclusive); `revision`; `rate_percent numeric(9,6)` as published; `rate_micro bigint`
  generated (integer micro-percent, what the engine reads); the source (title, URL, article, reference, published_on,
  verbatim quote), the corrigendum (all or none), a note, `read_on`; `supersedes_id` + `reason`; `recorded_at`
  (`now()`, the inserting transaction's time, forced by a trigger: the « known at » axis).
- Checks: a semester row starts on 01-01 or 07-01 and lasts six months; an observation lasts one day; no two
  original rows of an index overlap (exclusion, `supersedes_id is null`); a superseding row covers exactly its
  target's period at revision + 1, with a reason, and a row is superseded at most once (unique `supersedes_id`), so
  the current rows never overlap; URLs are `https`; numbers `0 ≤ rate < 100` with at most six decimals.
- Append-only: `ENABLE ALWAYS` triggers refuse UPDATE, DELETE and TRUNCATE (ADR-0012 pattern). A correction is a new
  row superseding the old one, by a reviewed change (YAML entry with `revision: 2` and a `reason`, then `make rates`).
- RLS: read by every signed-in user (staff and client members alike: published reference data), never by `anon`; no
  API role writes (no INSERT/UPDATE/DELETE grant to `anon`, `authenticated` or `service_role`): only migrations write.
  No tenant column, so no tenant can see or change another's rates — there is nothing per tenant. No change-log
  trigger: the rows are append-only, the supersede chain is the history (design §5 asks it of fact tables).

### 2.2 Lookup (`RateBook` and its SQL twin)

- Every M3 index is read per semester: `value(index, day, known_at)` returns the current row covering the first day of
  the day's semester — for a legal rate, the semester row (= the semester containing the day); for `ecb_mro`, the
  observation of 1 January (H1) or 1 July (H2) (L441-10 II). Otherwise `Missing(index, semester)`, never a guess.
- « As known at »: a row is known from its `recorded_at`; the current row is the latest revision known at `known_at`
  (none given: the latest). Rows built from the YAML carry no recording time (known from the start).
- `Rate` = index, semester, integer micro-percent, row id, revision, the row's period.
- SQL twin `private.rate_at(index, day, known_at)` (service role; `enable_seqscan = off`, so no statistics turn it
  into a scan): the same row or a null row id with the semester.
- Python: `collectoo_worker.engine.rates` (pure: no I/O, no clock, no float; the engine's static test starts with it)
  and `collectoo_worker.rate_tables` (the YAML loader, the generator, the DB fetch).

### 2.3 Generated rows (`make rates`)

- `worker/rate_tables/legal_rate.yaml`, `ecb_mro.yaml` (schema `rate-table/1`): one entry per value, `rate_percent`
  a quoted string. The loader refuses any float scalar, an unquoted `rate_percent`, unknown keys and incomplete
  entries, and checks each value against its quote (§1).
- A migration holds generated rows between `-- BEGIN make rates` and `-- END make rates`, one key comment per row.
  `make rates` re-renders every block from the YAML entries it lists; entries in no block go into the migration named by
  `INTO=` (here `20261205090000_rates.sql`), which must be the latest migration. CI (job `py`) runs `make rates` and
  fails on any diff: a generated row edited by hand, an entry deleted, or an entry with no migration. A committed entry
  edited re-renders its migration, which production has applied and never re-applies: CI (job `db`,
  `scripts/check-migration-order.sh`) refuses any change, rename or removal of a migration that is on `main` (review
  CDU-1). Forward-only: a correction (next revision) or a later semester is a new migration with its own block.

### 2.4 Missing-rate alert (design §6.5)

- `public.rate_semesters_missing(today)` (invoker; read by the « Taux » page's banner and by the alerts): per index,
  the current semester when it has no row (`p0`), and from 1 June / 1 December the next semester when it has none.
- `private.reference_data_alerts(today)` (redefined, same signature, settings and grants) adds one
  `rate_next_semester_missing` row per (index, semester), with `details.p0`. It is already read by every servicer's
  nightly checks (`private.run_remittance_runs_checks`, as `vat_pack_review` and `calendar_horizon`), so « Contrôles »
  lists it daily: « Taux du 1ᵉʳ semestre 2027 non chargé », « (prioritaire) » from the semester's first day, linked to
  « Taux ». The Python tripwire (`engine.rates.missing_semesters`) is the same rule; the existing tripwire test compares
  the two.

### 2.5 « Taux » (`/backoffice/taux`, read-only, every staff role)

Per index, semester by semester from its first loaded one through the current one (plus the next when it is loaded, or
when the alert window is open), the latest four open and the earlier ones folded (« Semestres précédents », with how
many are not loaded): the value, the source link, the reference and dates, the quote behind « Citation », a corrected
value's history; a semester without a row reads « Non chargé ». The ECB section lists the 1 January / 1 July values and,
folded, the other monthly notices (not used by L441-10), and says what the notices do not give (the change dates).
Banner from 1 June / 1 December (warning) and from the semester's first day (prioritaire). Linked from the back-office
home and from the alert on « Contrôles ».

## 3. Tests (written first, each seen failing)

| Where | What |
|---|---|
| `supabase/tests/049_rates.test.sql` | RLS on both tables; read by a collector and a client user, not by `anon`; no write by `authenticated` nor `service_role`; update / delete / truncate refused (ALWAYS); an overlapping original refused; a supersede with another period, of another index (over the same period too), without a reason, at the wrong revision, or twice refused; a valid supersede accepted; legal rows on semester bounds only, six months; observations one day; `private.rate_at` at first, mid and last days, outside the span (Missing), as known before a supersede and after; `rate_semesters_missing` on 2026-05-31, 2026-06-01, 2026-11-30, 2026-12-01, 2027-01-01; `reference_data_alerts` carries them; the functions' privileges and empty search path |
| `worker/tests/test_rates.py` | loader refuses a float anywhere, an unquoted or integer `rate_percent`, unknown keys, every missing field, a value not in its quote, a quote of another semester, a wrong index for a file, a duplicate key, a revision without a reason; the table test: every YAML semester's first, a mid and last day return the arrêté value and its row id, for both legal indices; ECB at 1 Jan / 1 Jul and every day of each semester = the semester-start observation; outside the span and a gap → `Missing(index, semester)`; « as known at » on synthetic rows; `missing_semesters` windows; the generated blocks equal the migration; static: no float, clock, I/O or LLM import in `engine/` |
| `worker/tests/test_rates_integration.py` | `public.rate_value` = the YAML row for row (ids, values, quotes); parity `RateBook` (from the DB rows) vs `private.rate_at` on 10,000 random (index, day, known_at) across the three indices, Missing included, then again with a synthetic supersede inside a rolled-back transaction; the 10,000 SQL lookups read `rate_value` by index only; `rate_semesters_missing` = `missing_semesters` on edge dates |
| `worker/tests/test_engines_integration.py` | the tripwire test expects the rate rows too (Python rule) |
| `worker/tests/test_migration_order.py` (review CDU-1) | `scripts/check-migration-order.sh` in throwaway git repositories: a new migration after main's latest passes, one before fails; a migration on main edited, removed or renamed fails; a committed rate entry edited and re-rendered by `make rates` (in sync, so the `py` job passes) fails; a new entry written into the applied migration fails, and `make rates` refuses an `INTO=` that is not the latest migration |
| `apps/web/src/lib/rates.test.ts`, `payments/*.test.ts` | rate formatting from micro-percent text, French semester labels, the per-index table (Missing gaps, current vs superseded rows, ECB semester vs other notices), banner text; the alert's label (P0) and link |
| `apps/web/e2e/rates.spec.ts` | a collector opens « Taux » from the home page; values and links of 2015-H1, 2026-H2 and ECB 2023-H1; a quote unfolds; screenshots `m3-rates` (desktop + mobile) |

## 4. Benchmarks

`docs/benchmarks/engine.md`: `RateBook` lookups per second (Python) and 10,000 SQL lookups in one statement.

## 5. Founder questions (defaults applied)

1. **D5 (rates).** Legal rates from each arrêté, ECB rates from the OJ C notices on EUR-Lex, each by a reviewed change;
   `data-api.ecb.europa.eu` is not needed. Default: yes (built so).
2. **ECB as observations.** The notices give the rate on the 1st of each month, never the ECB's change date: we store
   what they print, and only the 1 January / 1 July values feed L441-10. Default: yes.
3. **2027-H1.** Loaded by a small PR once the arrêté (late December) and the 1 January OJ notice (early January) are
   published; until then « Contrôles » alerts from 1 December and is P0 from 1 January. Default: yes. *(Two PRs: the
   arrêté on 2026-12-27, §6; the notice once published.)*
4. **Source links checked against the text (review DL-2, low).** The loader checks each value against its quote and
   the semester the quote names, not yet that the entry's title, URL and reference belong to the quoted text (a legal
   entry could cite another arrêté's page while quoting the right article 1). The review re-opened the 24 arrêtés and
   checked the 30 ECB entries against the saved OJ pages: every value, URL, title and reference matches. Default: the 2027-H1 rate PR adds those checks to `collectoo_worker.rate_tables` with one refusal
   test each — legal: the URL is `https://librejustice.fr/norm/fr/<slug of the title>`, the title's date is before the
   semester, the JORF « du <date> » equals `published_on`; ECB: the CELEX number of each URL names the act of its OJ
   reference, whose « of <date> » equals `published_on`. *(Built on 2026-12-27, §6: for the ECB too the whole URL is
   compared, one page per act.)*
5. **Heads-up, not this slice:** `worker/tests/test_vat.py::test_vat_pack_review_tripwire` fails CI from 2026-12-01 by
   design (the 2027 VAT recodification must be re-read and its review recorded). Default: a separate small PR records
   the review after the re-reading.

## 6. 2027-H1 (2026-12-27)

- **Data.** « Arrêté du 17 décembre 2026 relatif à la fixation du taux de l'intérêt légal », JORF n°0300 du 24 décembre
  2026, NOR ECOT2635111A, in force on 1 January 2027 (article 2). Article 1, read on LibreJustice on the text's page and
  on its JORF notice, word for word the same: « Pour le premier semestre 2027, le taux de l'intérêt légal est fixé : 1° Pour
  les créances des personnes physiques n'agissant pas pour des besoins professionnels : à 7,57 % ; 2° Pour tous les autres
  cas : à 3,33 %. » Two entries in `legal_rate.yaml`, rendered by `make rates` into `20261207100000_rates_2027_h1.sql`.
- **Not loaded: the ECB rate of 1 January 2027.** Its only source is the Official Journal C notice « Interest rate applied
  by the European Central Bank to its main refinancing operations: X % on 1 January 2027 » (EUR-Lex), expected in the
  first days of January (the earlier 1 January and 1 July notices came out between the 2nd and the 6th). It follows in its
  own small PR. Until then `rate_semesters_missing` names `ecb_mro` alone (P0 from 1 January), and a file whose penalty
  rate is read from that index (no rate in the CGV, or CGV unknown) is provisional from a calculation dated 2027-01-02,
  its penalties known to 31 December 2026 (`test_engine_rules.py`). Legal interest and a CGV rate run on.
- **Loader checks (§5 item 4, review DL-2)**, one refusal test each. Legal: the title is « Arrêté du <day> relatif à la
  fixation du taux de l'intérêt légal », of the semester before (stricter than « before the semester »: the arrêté of an
  earlier year is refused too); the URL is the page of that title; the day of the JORF reference is `published_on`, and
  neither comes without the other. ECB, notice and corrigendum: the URL is the page of the act its OJ reference names
  (both forms, by issue and by act), whose day is `published_on`. The 80 committed entries pass. Each part of a
  reference has its own refusal test too: the JORF issue's four digits, its day, the whole NOR (four letters, seven
  digits, one letter) and nothing after it; the OJ issue, year, act and day, both forms.
- **One page per text**, the one its quote is read on. An arrêté: `https://librejustice.fr/norm/fr/<its title, in lower
  case, unaccented, hyphenated>`. An act of the Official Journal: its English HTML page by CELEX number,
  `https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C/2026/03581` (the act on five digits; before October
  2023 `CELEX:C2022/295/04`, the issue on three, the act on two). Any other page of the same text is refused too:
  EUR-Lex's ordinary page (`/EN/TXT/?uri=…`), another language, an `OJ:` or ELI address, a longer URL.
- **A refusal says what is wrong and what was expected** (review round 2; it used to call another page of the right act
  « not the act »): for a page, its whole URL; for a title or a reference, one written as it must be, or the two numbers
  that name two acts, or the day that is none; for a quote, the words it must print, with plain spaces (one pasted from a
  page may hold no-break ones); for the two rates of one arrêté, the fields in which their sources differ; for
  `make rates INTO=…`, the file that does not exist yet.
- **An impossible day** (« 2026-02-30 », « 32 décembre »), wherever it is written, is reported with its file and entry,
  never a traceback; any other value YAML cannot build is refused with its file. A test mistypes every digit of a file in turn (dropped, doubled,
  0, 9, a hyphen) and accepts only a named refusal or a load.
- **Tests that depended on the day they run**, moved off it: `docs/PROGRESS.md`, « Rates 2027-H1 ».
- **What the next load changes** (tried on 2026-12-27 with made-up rows: the ECB rate of 1 January 2027, then the legal
  rates of 2027-H2), besides its YAML entry, its migration, the docs that state the loaded span and the two « Taux »
  screenshots:
  - `rates.spec.ts`: one line, the index's `last` semester. The rows, their number, the sentence that states them and
    the banner are worked out from it (review round 3: that sentence was written out, so the load would have failed the
    test).
  - The tests that state what is loaded and what is awaited, which must fail until they are updated: `test_rates.py`,
    the « awaited » test of `test_engine_rules.py`, `049_rates`, the alert by name in `test_engines_integration.py` and
    the number of rows in `test_rates_integration.py`. No other worker unit test changes its result.
