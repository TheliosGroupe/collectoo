-- M3a-1 (ROADMAP M3-01): the rate tables. Design docs/design/m3-calculation.md §5.1, §6; plan
-- docs/design/m3a-1-plan.md; ADR-0015 « Rates (M3a-1) ». Forward-only: nothing earlier is edited; one function is
-- redefined (private.reference_data_alerts, from 20261111150000_engines.sql, same signature and settings, its
-- privileges restated below).
--
-- What it adds:
--   * `public.rate_index`: the three indices M3 reads — the legal interest rate when the creditor is a natural person not
--     acting for professional needs, the legal rate in all other cases (CMF L313-2: two rates, « calculé
--     semestriellement », one row per semester), and the ECB's main refinancing operations rate (C. com. L441-10 II),
--     held as OBSERVATIONS: each Official Journal C notice gives the rate « on 1 <month> », never the day the ECB
--     changed it, so a row is that one day (valid_from, valid_to = valid_from + 1), never an interval derived between
--     two notices;
--   * `public.rate_value`: one row per value of worker/rate_tables/legal_rate.yaml and ecb_mro.yaml, each with the text
--     it was read from (the arrêté on LibreJustice, the OJ notice on EUR-Lex, with its corrigendum where one corrected
--     it), its verbatim quote and the day it was read. The rows below are generated from the YAML by `make rates` (CI
--     fails on any difference). Rates are exact: `rate_percent numeric(9,6)` as published, `rate_micro bigint`
--     (integer micro-percent, what the engine reads) generated from it; no float anywhere. Append-only (ALWAYS
--     triggers): a correction is a new row superseding the old one — same index and period, the next revision, a
--     reason, once —, so the current rows of an index never overlap (exclusion over the originals). `recorded_at` is
--     the transaction's time, never given: the « as known at » axis;
--   * `private.rate_at(index, day, known_at)`: the SQL twin of collectoo_worker.engine.rates.RateBook.value — the
--     current row covering the first day of the day's semester (for a legal rate, the semester's row; for the ECB
--     rate, the 1 January or 1 July observation, L441-10 II), as known at `known_at`, or a null row id: Missing. Every
--     row starts on its period's first day and the reference day is such a first day, so the row is found by its key
--     (index, first day), never by a range; `enable_seqscan = off`, so no statistics turn it into a scan;
--   * `public.rate_semesters_missing(today)` (invoker: RLS applies): per index, today's semester when it has no row
--     (p0), and from 1 June / 1 December the next semester when it has none (design §6.5) — the « Taux » page's banner
--     and, through private.reference_data_alerts, the nightly checks' `rate_next_semester_missing` alert.
-- Access: rates are global reference data, the same for every tenant — read by every signed-in user (staff and client
-- members alike), never by anon; no API role writes them (no INSERT, UPDATE, DELETE or TRUNCATE for anon,
-- authenticated nor the service role): only migrations do. No tenant column, nothing per tenant. No change-log trigger:
-- the rows are append-only and the supersede chain is their history.

------------------------------------------------------------------------------------------
-- Indices
------------------------------------------------------------------------------------------

create table public.rate_index (
  code text primary key check (code ~ '^[a-z0-9_]{1,40}$'),
  label_fr text not null check (length(btrim(label_fr)) between 1 and 200),
  kind text not null check (kind in ('legal_rate', 'ecb_mro')),
  creditor_category text check (creditor_category in ('consumer_creditor', 'other')),
  periodicity text not null check (periodicity in ('semester', 'observation')),
  legal_basis text not null check (length(btrim(legal_basis)) between 1 and 200),
  legal_url text not null check (legal_url ~ '^https://librejustice\.fr/norm/'),
  unique (code, periodicity),
  check ((kind = 'legal_rate') = (creditor_category is not null)),
  check ((kind = 'legal_rate') = (periodicity = 'semester'))
);
comment on table public.rate_index is
  'The rate indices the calculation engine reads (M3a-1; reference data, written by migrations only).';
comment on column public.rate_index.periodicity is
  'semester: one row per semester (1 January or 1 July, six months); observation: one row per day a source gives '
  'the rate for (the OJ notices of the ECB rate), never an interval.';

insert into public.rate_index (code, label_fr, kind, creditor_category, periodicity, legal_basis, legal_url) values
  ('legal_rate_consumer_creditor',
   'Taux de l''intérêt légal — créancier personne physique n''agissant pas pour des besoins professionnels',
   'legal_rate', 'consumer_creditor', 'semester', 'C. monétaire et financier, art. L313-2 et D313-1-A',
   'https://librejustice.fr/norm/fr/code-monetaire-et-financier/l313-2'),
  ('legal_rate_other', 'Taux de l''intérêt légal — autres cas', 'legal_rate', 'other', 'semester',
   'C. monétaire et financier, art. L313-2 et D313-1-A',
   'https://librejustice.fr/norm/fr/code-monetaire-et-financier/l313-2'),
  ('ecb_mro', 'Taux de la BCE (opérations principales de refinancement)', 'ecb_mro', null, 'observation',
   'C. de commerce, art. L441-10 II', 'https://librejustice.fr/norm/fr/code-de-commerce/l441-10');

create trigger rate_index_append_only before update or delete or truncate on public.rate_index
  for each statement execute function private.refuse_change();
alter table public.rate_index enable always trigger rate_index_append_only;

------------------------------------------------------------------------------------------
-- Values
------------------------------------------------------------------------------------------

create table public.rate_value (
  id uuid primary key,                       -- uuid5 of « rate_value:<index>:<valid_from>:r<revision> » (the YAML's)
  rate_index text not null references public.rate_index (code),
  periodicity text not null,
  valid_from date not null,
  valid_to date not null,                    -- exclusive
  revision integer not null check (revision >= 1),
  rate_percent numeric(9, 6) not null check (rate_percent >= 0 and rate_percent < 100),
  rate_micro bigint generated always as ((rate_percent * 1000000)::bigint) stored,
  source_title text not null check (length(btrim(source_title)) between 1 and 500),
  source_url text not null check (source_url ~ '^https://\S+$'),
  source_article text check (length(btrim(source_article)) between 1 and 40),
  source_reference text check (length(btrim(source_reference)) between 1 and 300),
  source_published_on date,
  source_quote text not null check (length(btrim(source_quote)) between 1 and 4000),
  corrigendum_title text check (length(btrim(corrigendum_title)) between 1 and 500),
  corrigendum_url text check (corrigendum_url ~ '^https://\S+$'),
  corrigendum_reference text check (length(btrim(corrigendum_reference)) between 1 and 300),
  corrigendum_published_on date,
  corrigendum_quote text check (length(btrim(corrigendum_quote)) between 1 and 4000),
  note text check (length(btrim(note)) between 1 and 1000),
  read_on date not null,
  supersedes_id uuid unique references public.rate_value (id),
  reason text check (length(btrim(reason)) between 1 and 1000),
  recorded_at timestamptz not null default now(),
  foreign key (rate_index, periodicity) references public.rate_index (code, periodicity),
  unique (rate_index, valid_from, revision),
  check (valid_to > valid_from),
  check (periodicity <> 'semester'
         or (extract(day from valid_from) = 1 and extract(month from valid_from) in (1, 7)
             and valid_to = (valid_from + interval '6 months')::date)),
  check (periodicity <> 'observation' or valid_to = valid_from + 1),
  check ((supersedes_id is null) = (revision = 1)),
  check ((supersedes_id is null) = (reason is null)),
  check (num_nonnulls(corrigendum_title, corrigendum_url, corrigendum_reference, corrigendum_published_on,
                      corrigendum_quote) in (0, 5)),
  check (source_published_on is null or source_published_on <= read_on),
  check (corrigendum_published_on is null or corrigendum_published_on <= read_on),
  -- the originals of an index never overlap; a correction covers its row's period (guard below), so neither do the
  -- current rows
  exclude using gist (rate_index with =, daterange(valid_from, valid_to, '[)') with &&) where (supersedes_id is null)
);
comment on table public.rate_value is
  'Rate values with their source and verbatim quote (M3a-1; generated from worker/rate_tables by `make rates`; '
  'append-only, corrected by a superseding row).';
comment on column public.rate_value.rate_micro is
  'The rate in integer micro-percent (6,84 % = 6840000): what the engine reads.';
comment on column public.rate_value.recorded_at is
  'When the row became known (its transaction''s time, never given): « as known at » reads.';

-- recorded_at is the transaction's time, whatever an insert says
create or replace function private.rate_value_stamp()
returns trigger
language plpgsql
set search_path = ''
as $$
begin
  new.recorded_at := now();
  return new;
end;
$$;
create trigger rate_value_stamp before insert on public.rate_value
  for each row execute function private.rate_value_stamp();
alter table public.rate_value enable always trigger rate_value_stamp;

-- a correction supersedes a row of the same index and period, at the next revision (set-based, after the statement:
-- the target may be inserted by the same statement)
create or replace function private.rate_value_guard()
returns trigger
language plpgsql
set search_path = ''
as $$
declare
  v_bad text;
begin
  select n.rate_index || ' ' || n.valid_from || ' r' || n.revision into v_bad
  from new_rows n
  left join public.rate_value t on t.id = n.supersedes_id
  where n.supersedes_id is not null
    and (t.id is null or t.rate_index <> n.rate_index or t.valid_from <> n.valid_from or t.valid_to <> n.valid_to
         or n.revision <> t.revision + 1)
  limit 1;
  if v_bad is not null then
    raise exception 'rate value: % must correct a row of the same index and period, at its next revision', v_bad
      using errcode = 'check_violation';
  end if;
  return null;
end;
$$;
create trigger rate_value_guard after insert on public.rate_value
  referencing new table as new_rows for each statement execute function private.rate_value_guard();
alter table public.rate_value enable always trigger rate_value_guard;

create trigger rate_value_append_only before update or delete or truncate on public.rate_value
  for each statement execute function private.refuse_change();
alter table public.rate_value enable always trigger rate_value_append_only;

------------------------------------------------------------------------------------------
-- The rows (generated: make rates)
------------------------------------------------------------------------------------------

-- BEGIN make rates (generated from worker/rate_tables by `make rates`; do not edit by hand)
insert into public.rate_value (id, rate_index, periodicity, valid_from, valid_to, revision,
  rate_percent, source_title, source_url, source_article, source_reference, source_published_on, source_quote,
  corrigendum_title, corrigendum_url, corrigendum_reference, corrigendum_published_on, corrigendum_quote,
  note, read_on, supersedes_id, reason)
values
  -- rate ecb_mro 2019-01-01 r1
  ('93d3ca49-f010-5ae3-8545-576309cc2908', 'ecb_mro', 'observation', '2019-01-01', '2019-01-02', 1, 0.00, 'Interest rate applied by the European Central Bank to its main refinancing operations: 0,00 % on 1 January 2019 — Euro exchange rates', 'https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C2019/002/01', null, 'OJ C 2/1 of 2019-01-04 (2019/C 2/01)', '2019-01-04', 'Interest rate applied by the European Central Bank to its main refinancing operations (1): 0,00 % on 1 January 2019
(1) Rate applied to the most recent operation carried out before the indicated day. In the case of a variable rate tender, the interest rate is the marginal rate.', null, null, null, null, null, null, '2026-11-29', null, null),
  -- rate ecb_mro 2019-07-01 r1
  ('393c34eb-7733-5fa4-8050-0ca921d1fc65', 'ecb_mro', 'observation', '2019-07-01', '2019-07-02', 1, 0.00, 'Interest rate applied by the European Central Bank to its main refinancing operations: 0,00 % on 1 July 2019 — Euro exchange rates', 'https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C2019/221/01', null, 'OJ C 221/1 of 2019-07-02 (2019/C 221/01)', '2019-07-02', 'Interest rate applied by the European Central Bank to its main refinancing operations (1): 0,00 % on 1 July 2019
(1) Rate applied to the most recent operation carried out before the indicated day. In the case of a variable rate tender, the interest rate is the marginal rate.', null, null, null, null, null, null, '2026-11-29', null, null),
  -- rate ecb_mro 2020-01-01 r1
  ('143bfd78-6f62-5268-a7f8-b6d04d3fe7f6', 'ecb_mro', 'observation', '2020-01-01', '2020-01-02', 1, 0.00, 'Interest rate applied by the European Central Bank to its main refinancing operations: 0,00 % on 1 January 2020 — Euro exchange rates', 'https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C2020/002/01', null, 'OJ C 2/1 of 2020-01-06 (2020/C 2/01)', '2020-01-06', 'Interest rate applied by the European Central Bank to its main refinancing operations (1): 0,00 % on 1 January 2020
(1) Rate applied to the most recent operation carried out before the indicated day. In the case of a variable rate tender, the interest rate is the marginal rate.', null, null, null, null, null, null, '2026-11-29', null, null),
  -- rate ecb_mro 2020-07-01 r1
  ('9e57c61e-eb82-587c-b4b9-fa6d32ec76e0', 'ecb_mro', 'observation', '2020-07-01', '2020-07-02', 1, 0.00, 'Interest rate applied by the European Central Bank to its main refinancing operations: 0,00 % on 1 July 2020 — Euro exchange rates', 'https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C2020/218/04', null, 'OJ C 218/9 of 2020-07-02 (2020/C 218/04)', '2020-07-02', 'Interest rate applied by the European Central Bank to its main refinancing operations (1): 0,00 % on 1 July 2020
(1) Rate applied to the most recent operation carried out before the indicated day. In the case of a variable rate tender, the interest rate is the marginal rate.', null, null, null, null, null, null, '2026-11-29', null, null),
  -- rate ecb_mro 2021-01-01 r1
  ('a58d6d49-3ab6-59da-b712-b04bd3803bc5', 'ecb_mro', 'observation', '2021-01-01', '2021-01-02', 1, 0.00, 'Interest rate applied by the European Central Bank to its main refinancing operations: 0,00 % on 1 January 2021 — Euro exchange rates', 'https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C2021/002/01', null, 'OJ C 2/1 of 2021-01-05 (2021/C 2/01)', '2021-01-05', 'Interest rate applied by the European Central Bank to its main refinancing operations (1): 0,00 % on 1 January 2021
(1) Rate applied to the most recent operation carried out before the indicated day. In the case of a variable rate tender, the interest rate is the marginal rate.', null, null, null, null, null, null, '2026-11-29', null, null),
  -- rate ecb_mro 2021-07-01 r1
  ('50bb8ae2-7c79-5856-b376-1906c0477866', 'ecb_mro', 'observation', '2021-07-01', '2021-07-02', 1, 0.00, 'Interest rate applied by the European Central Bank to its main refinancing operations: 0,00 % on 1 July 2021 — Euro exchange rates', 'https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C2021/258/04', null, 'OJ C 258/4 of 2021-07-02 (2021/C 258/04)', '2021-07-02', 'Interest rate applied by the European Central Bank to its main refinancing operations (1): 0,00 % on 1 July 2021
(1) Rate applied to the most recent operation carried out before the indicated day. In the case of a variable rate tender, the interest rate is the marginal rate.', null, null, null, null, null, null, '2026-11-29', null, null),
  -- rate ecb_mro 2022-01-01 r1
  ('334e2e19-5fd3-5f6f-975e-b9ef093861fe', 'ecb_mro', 'observation', '2022-01-01', '2022-01-02', 1, 0.00, 'Interest rate applied by the European Central Bank to its main refinancing operations: 0,00 % on 1 January 2022 — Euro exchange rates', 'https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C2022/003/01', null, 'OJ C 3/1 of 2022-01-04 (2022/C 3/01)', '2022-01-04', 'Interest rate applied by the European Central Bank to its main refinancing operations (1): 0,00 % on 1 January 2022
(1) Rate applied to the most recent operation carried out before the indicated day. In the case of a variable rate tender, the interest rate is the marginal rate.', null, null, null, null, null, null, '2026-11-29', null, null),
  -- rate ecb_mro 2022-07-01 r1
  ('59c02bec-6f03-51e6-8530-195fbac9369e', 'ecb_mro', 'observation', '2022-07-01', '2022-07-02', 1, 0.00, 'Interest rate applied by the European Central Bank to its main refinancing operations: 0,00 % on 1 July 2022 — Euro exchange rates', 'https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C2022/255/05', null, 'OJ C 255/5 of 2022-07-04 (2022/C 255/05)', '2022-07-04', 'Interest rate applied by the European Central Bank to its main refinancing operations (1): 0,00 % on 1 July 2022
(1) Rate applied to the most recent operation carried out before the indicated day. In the case of a variable rate tender, the interest rate is the marginal rate.', null, null, null, null, null, null, '2026-11-29', null, null),
  -- rate ecb_mro 2022-08-01 r1
  ('1da41055-87b6-58f6-96f6-ea7cbd48e1ae', 'ecb_mro', 'observation', '2022-08-01', '2022-08-02', 1, 0.50, 'Interest rate applied by the European Central Bank to its main refinancing operations: 0,00 % on 1 August 2022 — Euro exchange rates', 'https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C2022/295/04', null, 'OJ C 295/4 of 2022-08-02 (2022/C 295/04)', '2022-08-02', 'Interest rate applied by the European Central Bank to its main refinancing operations (1): 0,00 % on 1 August 2022
(1) Rate applied to the most recent operation carried out before the indicated day. In the case of a variable rate tender, the interest rate is the marginal rate.', 'Corrigendum to Interest rate applied by the European Central Bank to its main refinancing operations: — 0,00 % on 1 August 2022 — Euro exchange rates (2022/C 295/04)', 'https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C2022/325/05', 'OJ C 325/6 of 2022-08-29 (2022/C 325/05)', '2022-08-29', '(Official Journal of the European Union C 295 of 2 August 2022) (2022/C 325/05) In the title: for ‘0,00 % on 1 August 2022’, read ‘0,50 % on 1 August 2022’.', null, '2026-11-29', null, null),
  -- rate ecb_mro 2022-10-01 r1
  ('1962156b-ead5-5e49-a99f-efda892044eb', 'ecb_mro', 'observation', '2022-10-01', '2022-10-02', 1, 1.25, 'Interest rate applied by the European Central Bank to its main refinancing operations: 0,50 % on 1 October 2022 — Euro exchange rates', 'https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C2022/381/04', null, 'OJ C 381/4 of 2022-10-04 (2022/C 381/04)', '2022-10-04', 'Interest rate applied by the European Central Bank to its main refinancing operations (1): 0,50 % on 1 October 2022
(1) Rate applied to the most recent operation carried out before the indicated day. In the case of a variable rate tender, the interest rate is the marginal rate.', 'Corrigendum to Interest rate applied by the European Central Bank to its main refinancing operations: — 0,50 % on 1 October 2022 — Euro exchange rates (2022/C 381/04)', 'https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C2022/385/14', 'OJ C 385/69 of 2022-10-06 (2022/C 385/14)', '2022-10-06', '(Official Journal of the European Union C 381 of 4 October 2022) (2022/C 385/14) On the cover, and page 4, in the title: for: ‘0,50 % on 1 October 2022’, read: ‘1,25 % on 1 October 2022’', null, '2026-11-29', null, null),
  -- rate ecb_mro 2022-11-01 r1
  ('44f9fa28-e84a-5403-8141-226b3a7559d8', 'ecb_mro', 'observation', '2022-11-01', '2022-11-02', 1, 1.25, 'Interest rate applied by the European Central Bank to its main refinancing operations: 2,00 % on 1 November 2022 — Euro exchange rates', 'https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C2022/421/04', null, 'OJ C 421/52 of 2022-11-04 (2022/C 421/04)', '2022-11-04', 'Interest rate applied by the European Central Bank to its main refinancing operations (1): 2,00 % on 1 November 2022
(1) Rate applied to the most recent operation carried out before the indicated day. In the case of a variable rate tender, the interest rate is the marginal rate.', 'Corrigendum to Interest rate applied by the European Central Bank to its main refinancing operations: — 2,00 % on 1 November 2022 — Euro exchange rates', 'https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C2022/426/12', 'OJ C 426/50 of 2022-11-09 (2022/C 426/12)', '2022-11-09', '(Official Journal of the European Union C 421 of 4 November 2022) (2022/C 426/12) On the cover, and page 52, in the title: for: ‘2,00 % on 1 November 2022’, read: ‘1,25 % on 1 November 2022’.', 'La valeur corrigée est celle du 1er octobre 2022 (pas de changement) ; relevée parce que l''avis a d''abord imprimé 2,00 %.', '2026-11-29', null, null),
  -- rate ecb_mro 2022-12-01 r1
  ('df223d26-df5a-5723-b712-2db8255fec1f', 'ecb_mro', 'observation', '2022-12-01', '2022-12-02', 1, 2.00, 'Interest rate applied by the European Central Bank to its main refinancing operations: 2,00 % on 1 December 2022 — Euro exchange rates', 'https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C2022/459/03', null, 'OJ C 459/3 of 2022-12-02 (2022/C 459/03)', '2022-12-02', 'Interest rate applied by the European Central Bank to its main refinancing operations (1): 2,00 % on 1 December 2022
(1) Rate applied to the most recent operation carried out before the indicated day. In the case of a variable rate tender, the interest rate is the marginal rate.', null, null, null, null, null, null, '2026-11-29', null, null),
  -- rate ecb_mro 2023-01-01 r1
  ('c6d3c7c4-b74a-5d00-9580-3b433d5e36bb', 'ecb_mro', 'observation', '2023-01-01', '2023-01-02', 1, 2.50, 'Interest rate applied by the European Central Bank to its main refinancing operations: 2,50 % on 1 January 2023 — Euro exchange rates', 'https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C2023/002/03', null, 'OJ C 2/18 of 2023-01-04 (2023/C 2/03)', '2023-01-04', 'Interest rate applied by the European Central Bank to its main refinancing operations (1): 2,50 % on 1 January 2023
(1) Rate applied to the most recent operation carried out before the indicated day. In the case of a variable rate tender, the interest rate is the marginal rate.', null, null, null, null, null, null, '2026-11-29', null, null),
  -- rate ecb_mro 2023-03-01 r1
  ('c833ea0b-5046-5f55-ad19-c1eca1fc5f75', 'ecb_mro', 'observation', '2023-03-01', '2023-03-02', 1, 3.00, 'Interest rate applied by the European Central Bank to its main refinancing operations: 2,50 % on 1 March 2023 — Euro exchange rates', 'https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C2023/078/05', null, 'OJ C 78/5 of 2023-03-02 (2023/C 78/05)', '2023-03-02', 'Interest rate applied by the European Central Bank to its main refinancing operations (1): 2,50 % on 1 March 2023
(1) Rate applied to the most recent operation carried out before the indicated day. In the case of a variable rate tender, the interest rate is the marginal rate.', 'Corrigendum to Interest rate applied by the European Central Bank to its main refinancing operations: 2,50 % on 1 March 2023 – Euro exchange rates', 'https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C2023/080/14', 'OJ C 80/88 of 2023-03-03 (2023/C 80/14)', '2023-03-03', '(Official Journal of the European Union C 78 of 2 March 2023) (2023/C 80/14) On the cover and on page 5, in the title: for: ‘… 2,50 % on 1 March 2023 …’, read: ‘… 3,00 % on 1 March 2023 …’.', null, '2026-11-29', null, null),
  -- rate ecb_mro 2023-04-01 r1
  ('5ac370c0-3a20-54ca-a6cd-22694804fb74', 'ecb_mro', 'observation', '2023-04-01', '2023-04-02', 1, 3.50, 'Interest rate applied by the European Central Bank to its main refinancing operations: 3,50 % on 1 April 2023 — Euro exchange rates', 'https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C2023/122/01', null, 'OJ C 122/1 of 2023-04-04 (2023/C 122/01)', '2023-04-04', 'Interest rate applied by the European Central Bank to its main refinancing operations (1): 3,50 % on 1 April 2023
(1) Rate applied to the most recent operation carried out before the indicated day. In the case of a variable rate tender, the interest rate is the marginal rate.', null, null, null, null, null, null, '2026-11-29', null, null),
  -- rate ecb_mro 2023-06-01 r1
  ('8f6d9464-9cd3-518d-af0d-1332f5393307', 'ecb_mro', 'observation', '2023-06-01', '2023-06-02', 1, 3.75, 'Interest rate applied by the European Central Bank to its main refinancing operations: 3,75 % on 1 June 2023 — Euro exchange rates', 'https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C2023/198/06', null, 'OJ C 198/7 of 2023-06-06 (2023/C 198/06)', '2023-06-06', 'Interest rate applied by the European Central Bank to its main refinancing operations (1): 3,75 % on 1 June 2023
(1) Rate applied to the most recent operation carried out before the indicated day. In the case of a variable rate tender, the interest rate is the marginal rate.', null, null, null, null, null, null, '2026-11-29', null, null),
  -- rate ecb_mro 2023-07-01 r1
  ('c60ced28-2d14-5a07-a832-1c0d20c99c24', 'ecb_mro', 'observation', '2023-07-01', '2023-07-02', 1, 4.00, 'Interest rate applied by the European Central Bank to its main refinancing operations: 4,00 % on 1 July 2023 — Euro exchange rates', 'https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C2023/236/01', null, 'OJ C 236/1 of 2023-07-04 (2023/C 236/01)', '2023-07-04', 'Interest rate applied by the European Central Bank to its main refinancing operations (1): 4,00 % on 1 July 2023
(1) Rate applied to the most recent operation carried out before the indicated day. In the case of a variable rate tender, the interest rate is the marginal rate.', null, null, null, null, null, null, '2026-11-29', null, null),
  -- rate ecb_mro 2023-09-01 r1
  ('2caee9af-b53c-5f14-ac71-82b8934c6d67', 'ecb_mro', 'observation', '2023-09-01', '2023-09-02', 1, 4.25, 'Interest rate applied by the European Central Bank to its main refinancing operations: 4,25 % on 1 September 2023 — Euro exchange rates', 'https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C2023/313/03', null, 'OJ C 313/3 of 2023-09-04 (2023/C 313/03)', '2023-09-04', 'Interest rate applied by the European Central Bank to its main refinancing operations (1): 4,25 % on 1 September 2023
(1) Rate applied to the most recent operation carried out before the indicated day. In the case of a variable rate tender, the interest rate is the marginal rate.', null, null, null, null, null, null, '2026-11-29', null, null),
  -- rate ecb_mro 2023-10-01 r1
  ('c1ca1085-14b9-5801-bd9a-c62c38ffbef1', 'ecb_mro', 'observation', '2023-10-01', '2023-10-02', 1, 4.50, 'Interest rate applied by the European Central Bank to its main refinancing operations: 4,50 % on 1 October 2023 — Euro exchange rates', 'https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C/2023/00075', null, 'OJ C, C/2023/75 of 2023-10-03 (ELI http://data.europa.eu/eli/C/2023/75/oj)', '2023-10-03', 'Interest rate applied by the European Central Bank to its main refinancing operations (1): 4,50 % on 1 October 2023
(1) Rate applied to the most recent operation carried out before the indicated day. In the case of a variable rate tender, the interest rate is the marginal rate.', null, null, null, null, null, null, '2026-11-29', null, null),
  -- rate ecb_mro 2024-01-01 r1
  ('4ae29e68-05a7-53a0-b77f-8f2206f0007a', 'ecb_mro', 'observation', '2024-01-01', '2024-01-02', 1, 4.50, 'Interest rate applied by the European Central Bank to its main refinancing operations: 4,50 % on 1 January 2024 — Euro exchange rates', 'https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C/2024/00571', null, 'OJ C, C/2024/571 of 2024-01-04 (ELI http://data.europa.eu/eli/C/2024/571/oj)', '2024-01-04', 'Interest rate applied by the European Central Bank to its main refinancing operations (1): 4,50 % on 1 January 2024
(1) Rate applied to the most recent operation carried out before the indicated day. In the case of a variable rate tender, the interest rate is the marginal rate.', null, null, null, null, null, null, '2026-11-29', null, null),
  -- rate ecb_mro 2024-07-01 r1
  ('9f152f52-7a4f-573b-9e64-1465ea0013dc', 'ecb_mro', 'observation', '2024-07-01', '2024-07-02', 1, 4.25, 'Interest rate applied by the European Central Bank to its main refinancing operations: 4,25 % on 1 July 2024 — Euro exchange rates', 'https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C/2024/04113', null, 'OJ C, C/2024/4113 of 2024-07-02 (ELI http://data.europa.eu/eli/C/2024/4113/oj)', '2024-07-02', 'Interest rate applied by the European Central Bank to its main refinancing operations (1): 4,25 % on 1 July 2024
(1) Rate applied to the most recent operation carried out before the indicated day. In the case of a variable rate tender, the interest rate is the marginal rate.', null, null, null, null, null, null, '2026-11-29', null, null),
  -- rate ecb_mro 2024-10-01 r1
  ('591304fa-b313-5d55-8ffd-722b01020655', 'ecb_mro', 'observation', '2024-10-01', '2024-10-02', 1, 3.65, 'Interest rate applied by the European Central Bank to its main refinancing operations: 3,65 % on 1 October 2024 — Euro exchange rates', 'https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C/2024/05884', null, 'OJ C, C/2024/5884 of 2024-10-02 (ELI http://data.europa.eu/eli/C/2024/5884/oj)', '2024-10-02', 'Interest rate applied by the European Central Bank to its main refinancing operations (1): 3,65 % on 1 October 2024
(1) Rate applied to the most recent operation carried out before the indicated day. In the case of a variable rate tender, the interest rate is the marginal rate.', null, null, null, null, null, null, '2026-11-29', null, null),
  -- rate ecb_mro 2024-11-01 r1
  ('d349ec48-3902-53cc-8e47-f2a099358faa', 'ecb_mro', 'observation', '2024-11-01', '2024-11-02', 1, 3.40, 'Interest rate applied by the European Central Bank to its main refinancing operations: 3,40 % on 1 November 2024 — Euro exchange rates', 'https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C/2024/06690', null, 'OJ C, C/2024/6690 of 2024-11-05 (ELI http://data.europa.eu/eli/C/2024/6690/oj)', '2024-11-05', 'Interest rate applied by the European Central Bank to its main refinancing operations (1): 3,40 % on 1 November 2024
(1) Rate applied to the most recent operation carried out before the indicated day. In the case of a variable rate tender, the interest rate is the marginal rate.', null, null, null, null, null, null, '2026-11-29', null, null),
  -- rate ecb_mro 2025-01-01 r1
  ('a3087d1d-1874-5049-93f9-5b2f9eae2885', 'ecb_mro', 'observation', '2025-01-01', '2025-01-02', 1, 3.15, 'Interest rate applied by the European Central Bank to its main refinancing operations: 3,15 % on 1 January 2025 — Euro exchange rates', 'https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C/2025/00011', null, 'OJ C, C/2025/11 of 2025-01-06 (ELI http://data.europa.eu/eli/C/2025/11/oj)', '2025-01-06', 'Interest rate applied by the European Central Bank to its main refinancing operations (1): 3,15 % on 1 January 2025
(1) Rate applied to the most recent operation carried out before the indicated day. In the case of a variable rate tender, the interest rate is the marginal rate.', null, null, null, null, null, null, '2026-11-29', null, null),
  -- rate ecb_mro 2025-03-01 r1
  ('ef4135f9-4502-5264-b29e-ce70068bc89f', 'ecb_mro', 'observation', '2025-03-01', '2025-03-02', 1, 2.90, 'Interest rate applied by the European Central Bank to its main refinancing operations: 2,90 % on 1 March 2025 — Euro exchange rates', 'https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C/2025/01156', null, 'OJ C, C/2025/1156 of 2025-03-04 (ELI http://data.europa.eu/eli/C/2025/1156/oj)', '2025-03-04', 'Interest rate applied by the European Central Bank to its main refinancing operations (1): 2,90 % on 1 March 2025
(1) Rate applied to the most recent operation carried out before the indicated day. In the case of a variable rate tender, the interest rate is the marginal rate.', null, null, null, null, null, null, '2026-11-29', null, null),
  -- rate ecb_mro 2025-04-01 r1
  ('208bf2a3-7371-5ef0-bd9b-844dfc6b58af', 'ecb_mro', 'observation', '2025-04-01', '2025-04-02', 1, 2.65, 'Interest rate applied by the European Central Bank to its main refinancing operations: 2,65 % on 1 April 2025 — Euro exchange rates', 'https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C/2025/01935', null, 'OJ C, C/2025/1935 of 2025-04-02 (ELI http://data.europa.eu/eli/C/2025/1935/oj)', '2025-04-02', 'Interest rate applied by the European Central Bank to its main refinancing operations (1): 2,65 % on 1 April 2025
(1) Rate applied to the most recent operation carried out before the indicated day. In the case of a variable rate tender, the interest rate is the marginal rate.', null, null, null, null, null, null, '2026-11-29', null, null),
  -- rate ecb_mro 2025-07-01 r1
  ('e1b73c0c-5fe5-5073-8ad3-d297d8e4c234', 'ecb_mro', 'observation', '2025-07-01', '2025-07-02', 1, 2.15, 'Interest rate applied by the European Central Bank to its main refinancing operations: 2,15 % on 1 July 2025 — Euro exchange rates', 'https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C/2025/03610', null, 'OJ C, C/2025/3610 of 2025-07-02 (ELI http://data.europa.eu/eli/C/2025/3610/oj)', '2025-07-02', 'Interest rate applied by the European Central Bank to its main refinancing operations (1): 2,15 % on 1 July 2025
(1) Rate applied to the most recent operation carried out before the indicated day. In the case of a variable rate tender, the interest rate is the marginal rate.', null, null, null, null, null, null, '2026-11-29', null, null),
  -- rate ecb_mro 2026-01-01 r1
  ('c97d101a-5d5d-5933-b5c9-2e00909d12db', 'ecb_mro', 'observation', '2026-01-01', '2026-01-02', 1, 2.15, 'Interest rate applied by the European Central Bank to its main refinancing operations: 2,15 % on 1 January 2026 — Euro exchange rates', 'https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C/2026/00046', null, 'OJ C, C/2026/46 of 2026-01-06 (ELI http://data.europa.eu/eli/C/2026/46/oj)', '2026-01-06', 'Interest rate applied by the European Central Bank to its main refinancing operations (1): 2,15 % on 1 January 2026
(1) Rate applied to the most recent operation carried out before the indicated day. In the case of a variable rate tender, the interest rate is the marginal rate.', null, null, null, null, null, null, '2026-11-29', null, null),
  -- rate ecb_mro 2026-07-01 r1
  ('cfc92de6-a743-56b5-8e13-517f37d56910', 'ecb_mro', 'observation', '2026-07-01', '2026-07-02', 1, 2.40, 'Interest rate applied by the European Central Bank to its main refinancing operations: 2,40 % on 1 July 2026 — Euro exchange rates', 'https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C/2026/03581', null, 'OJ C, C/2026/3581 of 2026-07-02 (ELI http://data.europa.eu/eli/C/2026/3581/oj)', '2026-07-02', 'Interest rate applied by the European Central Bank to its main refinancing operations (1): 2,40 % on 1 July 2026
(1) Rate applied to the most recent operation carried out before the indicated day. In the case of a variable rate tender, the interest rate is the marginal rate.', null, null, null, null, null, null, '2026-11-29', null, null),
  -- rate ecb_mro 2026-10-01 r1
  ('817870a5-9eac-5d30-95ac-9323d7d28b12', 'ecb_mro', 'observation', '2026-10-01', '2026-10-02', 1, 2.65, 'Interest rate applied by the European Central Bank to its main refinancing operations: 2,65 % on 1 October 2026 — Euro exchange rates', 'https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C/2026/05148', null, 'OJ C, C/2026/5148 of 2026-10-02 (ELI http://data.europa.eu/eli/C/2026/5148/oj)', '2026-10-02', 'Interest rate applied by the European Central Bank to its main refinancing operations (1): 2,65 % on 1 October 2026
(1) Rate applied to the most recent operation carried out before the indicated day. In the case of a variable rate tender, the interest rate is the marginal rate.', null, null, null, null, null, null, '2026-11-29', null, null),
  -- rate legal_rate_consumer_creditor 2015-01-01 r1
  ('4399554a-b09b-5336-9ac7-ff8943e801ed', 'legal_rate_consumer_creditor', 'semester', '2015-01-01', '2015-07-01', 1, 4.06, 'Arrêté du 23 décembre 2014 relatif à la fixation du taux de l''intérêt légal', 'https://librejustice.fr/norm/fr/arrete-du-23-decembre-2014-relatif-a-la-fixation-du-taux-de-l-interet-legal', '1', null, null, 'Pour le premier semestre 2015, le taux de l''intérêt légal est fixé :
1° Pour les créances des personnes physiques n''agissant pas pour des besoins professionnels : à 4,06 % ;
2° Pour tous les autres cas : à 0,93 %.', null, null, null, null, null, null, '2026-11-29', null, null),
  -- rate legal_rate_consumer_creditor 2015-07-01 r1
  ('566f5744-d474-5076-8cab-b09b9d8af087', 'legal_rate_consumer_creditor', 'semester', '2015-07-01', '2016-01-01', 1, 4.29, 'Arrêté du 24 juin 2015 relatif à la fixation du taux de l''intérêt légal', 'https://librejustice.fr/norm/fr/arrete-du-24-juin-2015-relatif-a-la-fixation-du-taux-de-l-interet-legal', '1', null, null, 'Pour le second semestre 2015, le taux de l''intérêt légal est fixé :
1° Pour les créances des personnes physiques n''agissant pas pour des besoins professionnels : à 4,29 % ;
2° Pour tous les autres cas : à 0,99 %.', null, null, null, null, null, null, '2026-11-29', null, null),
  -- rate legal_rate_consumer_creditor 2016-01-01 r1
  ('8c83c6cc-2067-51c4-814f-5c9f43e22548', 'legal_rate_consumer_creditor', 'semester', '2016-01-01', '2016-07-01', 1, 4.54, 'Arrêté du 23 décembre 2015 relatif à la fixation du taux de l''intérêt légal', 'https://librejustice.fr/norm/fr/arrete-du-23-decembre-2015-relatif-a-la-fixation-du-taux-de-l-interet-legal', '1', null, null, 'Pour le premier semestre 2016, le taux de l''intérêt légal est fixé :
1°) Pour les créances des personnes physiques n''agissant pas pour des besoins professionnels : à 4,54 % ;
2°) Pour tous les autres cas : à 1,01 %.', null, null, null, null, null, null, '2026-11-29', null, null),
  -- rate legal_rate_consumer_creditor 2016-07-01 r1
  ('a4912c02-14c8-52c9-93a0-d5b0d798b141', 'legal_rate_consumer_creditor', 'semester', '2016-07-01', '2017-01-01', 1, 4.35, 'Arrêté du 24 juin 2016 relatif à la fixation du taux de l''intérêt légal', 'https://librejustice.fr/norm/fr/arrete-du-24-juin-2016-relatif-a-la-fixation-du-taux-de-l-interet-legal', '1', null, null, 'Pour le second semestre 2016, le taux de l''intérêt légal est fixé :
1° Pour les créances des personnes physiques n''agissant pas pour des besoins professionnels : à 4,35 % ;
2° Pour tous les autres cas : à 0,93 %.', null, null, null, null, null, null, '2026-11-29', null, null),
  -- rate legal_rate_consumer_creditor 2017-01-01 r1
  ('78327f14-6a91-51e4-bc80-eb67b1a76fdb', 'legal_rate_consumer_creditor', 'semester', '2017-01-01', '2017-07-01', 1, 4.16, 'Arrêté du 29 décembre 2016 relatif à la fixation du taux de l''intérêt légal', 'https://librejustice.fr/norm/fr/arrete-du-29-decembre-2016-relatif-a-la-fixation-du-taux-de-l-interet-legal', '1', null, null, 'Pour le premier semestre 2017, le taux de l''intérêt légal est fixé :

1°) Pour les créances des personnes physiques n''agissant pas pour des besoins professionnels : à 4,16 % ;
2°) Pour tous les autres cas : à 0,90 %.', null, null, null, null, null, null, '2026-11-29', null, null),
  -- rate legal_rate_consumer_creditor 2017-07-01 r1
  ('7a462169-90e2-5f17-a618-12e3077dcad3', 'legal_rate_consumer_creditor', 'semester', '2017-07-01', '2018-01-01', 1, 3.94, 'Arrêté du 26 juin 2017 relatif à la fixation du taux de l''intérêt légal', 'https://librejustice.fr/norm/fr/arrete-du-26-juin-2017-relatif-a-la-fixation-du-taux-de-l-interet-legal', '1', null, null, 'Pour le second semestre 2017, le taux de l''intérêt légal est fixé :
1° Pour les créances des personnes physiques n''agissant pas pour des besoins professionnels : à 3,94 % ;
2° Pour tous les autres cas : à 0,90 %.', null, null, null, null, null, null, '2026-11-29', null, null),
  -- rate legal_rate_consumer_creditor 2018-01-01 r1
  ('e48a2060-8d80-54d6-a214-7ba2f248d1dc', 'legal_rate_consumer_creditor', 'semester', '2018-01-01', '2018-07-01', 1, 3.73, 'Arrêté du 28 décembre 2017 relatif à la fixation du taux de l''intérêt légal', 'https://librejustice.fr/norm/fr/arrete-du-28-decembre-2017-relatif-a-la-fixation-du-taux-de-l-interet-legal', '1', null, null, 'Pour le premier semestre 2018, le taux de l''intérêt légal est fixé :
1°) pour les créances des personnes physiques n''agissant pas pour des besoins professionnels : à 3,73 % ;
2°) pour tous les autres cas : à 0,89 %.', null, null, null, null, null, null, '2026-11-29', null, null),
  -- rate legal_rate_consumer_creditor 2018-07-01 r1
  ('ba5c5454-21cc-5f08-aa60-34e90b354662', 'legal_rate_consumer_creditor', 'semester', '2018-07-01', '2019-01-01', 1, 3.60, 'Arrêté du 27 juin 2018 relatif à la fixation du taux de l''intérêt légal', 'https://librejustice.fr/norm/fr/arrete-du-27-juin-2018-relatif-a-la-fixation-du-taux-de-l-interet-legal', '1', null, null, 'Pour le second semestre 2018, le taux de l''intérêt légal est fixé :
1°) Pour les créances des personnes physiques n''agissant pas pour des besoins professionnels : à 3,60 % ;
2°) Pour tous les autres cas : à 0,88 %.', null, null, null, null, null, null, '2026-11-29', null, null),
  -- rate legal_rate_consumer_creditor 2019-01-01 r1
  ('4fbf4545-0f2e-5e70-8255-c6198df3957e', 'legal_rate_consumer_creditor', 'semester', '2019-01-01', '2019-07-01', 1, 3.40, 'Arrêté du 21 décembre 2018 relatif à la fixation du taux de l''intérêt légal', 'https://librejustice.fr/norm/fr/arrete-du-21-decembre-2018-relatif-a-la-fixation-du-taux-de-l-interet-legal', '1', null, null, 'Pour le premier semestre 2019, le taux de l''intérêt légal est fixé :
1° Pour les créances des personnes physiques n''agissant pas pour des besoins professionnels : à 3,40 % ;
2° Pour tous les autres cas : à 0,86 %.', null, null, null, null, null, null, '2026-11-29', null, null),
  -- rate legal_rate_consumer_creditor 2019-07-01 r1
  ('0708671e-9d69-54d0-8762-c4d4005fad28', 'legal_rate_consumer_creditor', 'semester', '2019-07-01', '2020-01-01', 1, 3.26, 'Arrêté du 26 juin 2019 relatif à la fixation du taux de l''intérêt légal', 'https://librejustice.fr/norm/fr/arrete-du-26-juin-2019-relatif-a-la-fixation-du-taux-de-l-interet-legal', '1', null, null, 'Pour le second semestre 2019, le taux de l''intérêt légal est fixé :
1° Pour les créances des personnes physiques n''agissant pas pour des besoins professionnels : à 3,26 % ;
2° Pour tous les autres cas : à 0,87 %.', null, null, null, null, null, null, '2026-11-29', null, null),
  -- rate legal_rate_consumer_creditor 2020-01-01 r1
  ('24ad6845-0f51-5c07-b5c5-55400b26d887', 'legal_rate_consumer_creditor', 'semester', '2020-01-01', '2020-07-01', 1, 3.15, 'Arrêté du 23 décembre 2019 relatif à la fixation du taux de l''intérêt légal', 'https://librejustice.fr/norm/fr/arrete-du-23-decembre-2019-relatif-a-la-fixation-du-taux-de-l-interet-legal', '1', null, null, 'Pour le premier semestre 2020, le taux de l''intérêt légal est fixé :
1° Pour les créances des personnes physiques n''agissant pas pour des besoins professionnels : à 3,15 % ;
2° Pour tous les autres cas : à 0,87 %.', null, null, null, null, null, null, '2026-11-29', null, null),
  -- rate legal_rate_consumer_creditor 2020-07-01 r1
  ('2984f30d-8f17-53b2-ac96-1d6499e3b7b6', 'legal_rate_consumer_creditor', 'semester', '2020-07-01', '2021-01-01', 1, 3.11, 'Arrêté du 15 juin 2020 relatif à la fixation du taux de l''intérêt légal', 'https://librejustice.fr/norm/fr/arrete-du-15-juin-2020-relatif-a-la-fixation-du-taux-de-l-interet-legal', '1', null, null, 'Pour le second semestre 2020, le taux de l''intérêt légal est fixé :
1° Pour les créances des personnes physiques n''agissant pas pour des besoins professionnels : à 3,11 % ;
2° Pour tous les autres cas : à 0,84 %.', null, null, null, null, null, null, '2026-11-29', null, null),
  -- rate legal_rate_consumer_creditor 2021-01-01 r1
  ('56052a5e-fccc-5d8b-9967-e167f83cb321', 'legal_rate_consumer_creditor', 'semester', '2021-01-01', '2021-07-01', 1, 3.14, 'Arrêté du 21 décembre 2020 relatif à la fixation du taux de l''intérêt légal', 'https://librejustice.fr/norm/fr/arrete-du-21-decembre-2020-relatif-a-la-fixation-du-taux-de-l-interet-legal', '1', null, null, 'Pour le premier semestre 2021, le taux de l''intérêt légal est fixé :
1° Pour les créances des personnes physiques n''agissant pas pour des besoins professionnels : à 3,14 % ;
2° Pour tous les autres cas : à 0,79 %.', null, null, null, null, null, null, '2026-11-29', null, null),
  -- rate legal_rate_consumer_creditor 2021-07-01 r1
  ('15f1da7c-232b-5976-a40b-ceac119214fd', 'legal_rate_consumer_creditor', 'semester', '2021-07-01', '2022-01-01', 1, 3.12, 'Arrêté du 16 juin 2021 relatif à la fixation du taux de l''intérêt légal', 'https://librejustice.fr/norm/fr/arrete-du-16-juin-2021-relatif-a-la-fixation-du-taux-de-l-interet-legal', '1', null, null, 'Pour le second semestre 2021, le taux de l''intérêt légal est fixé :
1° Pour les créances des personnes physiques n''agissant pas pour des besoins professionnels : à 3,12 % ;
2° Pour tous les autres cas : à 0,76 %.', null, null, null, null, null, null, '2026-11-29', null, null),
  -- rate legal_rate_consumer_creditor 2022-01-01 r1
  ('e63f248f-3bc2-5d89-9016-9759aeebba2d', 'legal_rate_consumer_creditor', 'semester', '2022-01-01', '2022-07-01', 1, 3.13, 'Arrêté du 26 décembre 2021 relatif à la fixation du taux de l''intérêt légal', 'https://librejustice.fr/norm/fr/arrete-du-26-decembre-2021-relatif-a-la-fixation-du-taux-de-l-interet-legal', '1', null, null, 'Pour le premier semestre 2022, le taux de l''intérêt légal est fixé :
1° Pour les créances des personnes physiques n''agissant pas pour des besoins professionnels : à 3,13 % ;
2° Pour tous les autres cas : à 0,76 %.', null, null, null, null, null, null, '2026-11-29', null, null),
  -- rate legal_rate_consumer_creditor 2022-07-01 r1
  ('aeea0d5b-cc6f-51d5-b69b-dd67c994b7f1', 'legal_rate_consumer_creditor', 'semester', '2022-07-01', '2023-01-01', 1, 3.15, 'Arrêté du 27 juin 2022 relatif à la fixation du taux de l''intérêt légal', 'https://librejustice.fr/norm/fr/arrete-du-27-juin-2022-relatif-a-la-fixation-du-taux-de-l-interet-legal', '1', null, null, 'Pour le second semestre 2022, le taux de l''intérêt légal est fixé :
1° Pour les créances des personnes physiques n''agissant pas pour des besoins professionnels : à 3,15 % ;
2° Pour tous les autres cas : à 0,77 %.', null, null, null, null, null, 'Cet arrêté compte deux articles et aucun article d''entrée en vigueur datée : sa notice indique qu''il entre en vigueur le lendemain du jour de sa publication, et son article 1 fixe les taux du second semestre 2022.', '2026-11-29', null, null),
  -- rate legal_rate_consumer_creditor 2023-01-01 r1
  ('78a84e47-9d78-5f16-b9bf-14025975817b', 'legal_rate_consumer_creditor', 'semester', '2023-01-01', '2023-07-01', 1, 4.47, 'Arrêté du 26 décembre 2022 relatif à la fixation du taux de l''intérêt légal', 'https://librejustice.fr/norm/fr/arrete-du-26-decembre-2022-relatif-a-la-fixation-du-taux-de-l-interet-legal', '1', null, null, 'Pour le premier semestre 2023, le taux de l''intérêt légal est fixé :
1° Pour les créances des personnes physiques n''agissant pas pour des besoins professionnels : à 4,47 % ;
2° Pour tous les autres cas : à 2,06 %.', null, null, null, null, null, null, '2026-11-29', null, null),
  -- rate legal_rate_consumer_creditor 2023-07-01 r1
  ('66674f68-88d5-5c8f-9cf5-bd55471dbf85', 'legal_rate_consumer_creditor', 'semester', '2023-07-01', '2024-01-01', 1, 6.82, 'Arrêté du 27 juin 2023 relatif à la fixation du taux de l''intérêt légal', 'https://librejustice.fr/norm/fr/arrete-du-27-juin-2023-relatif-a-la-fixation-du-taux-de-l-interet-legal', '1', null, null, 'Pour le second semestre 2023, le taux de l''intérêt légal est fixé :

1° Pour les créances des personnes physiques n''agissant pas pour des besoins professionnels : à 6,82 % ;

2° Pour tous les autres cas : à 4,22 %.', null, null, null, null, null, null, '2026-11-29', null, null),
  -- rate legal_rate_consumer_creditor 2024-01-01 r1
  ('10e94210-c162-5a9f-82bd-74d2d3952664', 'legal_rate_consumer_creditor', 'semester', '2024-01-01', '2024-07-01', 1, 8.01, 'Arrêté du 21 décembre 2023 relatif à la fixation du taux de l''intérêt légal', 'https://librejustice.fr/norm/fr/arrete-du-21-decembre-2023-relatif-a-la-fixation-du-taux-de-l-interet-legal', '1', null, null, 'Pour le premier semestre 2024, le taux de l''intérêt légal est fixé :
1° Pour les créances des personnes physiques n''agissant pas pour des besoins professionnels : à 8,01 % ;
2° Pour tous les autres cas : à 5,07 %.', null, null, null, null, null, null, '2026-11-29', null, null),
  -- rate legal_rate_consumer_creditor 2024-07-01 r1
  ('34352c90-4534-5bd0-8432-a6fe249c68b7', 'legal_rate_consumer_creditor', 'semester', '2024-07-01', '2025-01-01', 1, 8.16, 'Arrêté du 26 juin 2024 relatif à la fixation du taux de l''intérêt légal', 'https://librejustice.fr/norm/fr/arrete-du-26-juin-2024-relatif-a-la-fixation-du-taux-de-l-interet-legal', null, 'JORF n°0151 du 28 juin 2024', '2024-06-28', 'Par arrêté du ministre de l''économie, des finances et de la souveraineté industrielle et numérique en date du 26 juin 2024 :
Pour le second semestre 2024, le taux de l''intérêt légal est fixé :
1° Pour les créances des personnes physiques n''agissant pas pour des besoins professionnels : à 8,16 % ;
2° Pour tous les autres cas : à 4,92 %.
Les dispositions du présent arrêté entrent en vigueur le 1er juillet 2024.', null, null, null, null, null, 'Publié au Journal officiel par extrait (« Par arrêté du ministre … en date du 26 juin 2024 : »), sans article numéroté, visas ni signature : la citation reproduit tout le texte publié.', '2026-11-29', null, null),
  -- rate legal_rate_consumer_creditor 2025-01-01 r1
  ('1d6e0693-7527-511c-abe1-26b3b76bf982', 'legal_rate_consumer_creditor', 'semester', '2025-01-01', '2025-07-01', 1, 7.21, 'Arrêté du 17 décembre 2024 relatif à la fixation du taux de l''intérêt légal', 'https://librejustice.fr/norm/fr/arrete-du-17-decembre-2024-relatif-a-la-fixation-du-taux-de-l-interet-legal', '1', 'JORF n°0299 du 19 décembre 2024', '2024-12-19', 'Pour le premier semestre 2025, le taux de l''intérêt légal est fixé :
1° Pour les créances des personnes physiques n''agissant pas pour des besoins professionnels : à 7,21 % ;
2° Pour tous les autres cas : à 3,71 %.', null, null, null, null, null, null, '2026-11-29', null, null),
  -- rate legal_rate_consumer_creditor 2025-07-01 r1
  ('5ad17cef-4098-50cf-a4b3-ad63618e215c', 'legal_rate_consumer_creditor', 'semester', '2025-07-01', '2026-01-01', 1, 6.65, 'Arrêté du 19 juin 2025 relatif à la fixation du taux de l''intérêt légal', 'https://librejustice.fr/norm/fr/arrete-du-19-juin-2025-relatif-a-la-fixation-du-taux-de-l-interet-legal', '1', 'JORF n°0145 du 24 juin 2025', '2025-06-24', 'Pour le second semestre 2025, le taux de l''intérêt légal est fixé :
1° Pour les créances des personnes physiques n''agissant pas pour des besoins professionnels : à 6,65 % ;
2° Pour tous les autres cas : à 2,76 %.', null, null, null, null, null, null, '2026-11-29', null, null),
  -- rate legal_rate_consumer_creditor 2026-01-01 r1
  ('ef976027-b3bf-50ae-b195-193682f7cbab', 'legal_rate_consumer_creditor', 'semester', '2026-01-01', '2026-07-01', 1, 6.67, 'Arrêté du 15 décembre 2025 relatif à la fixation du taux de l''intérêt légal', 'https://librejustice.fr/norm/fr/arrete-du-15-decembre-2025-relatif-a-la-fixation-du-taux-de-l-interet-legal', '1', 'JORF n°0302 du 26 décembre 2025, NOR ECOT2535152A', '2025-12-26', 'Pour le premier semestre 2026, le taux de l''intérêt légal est fixé :
1° Pour les créances des personnes physiques n''agissant pas pour des besoins professionnels : à 6,67 % ;
2° Pour tous les autres cas : à 2,62 %.', null, null, null, null, null, null, '2026-11-29', null, null),
  -- rate legal_rate_consumer_creditor 2026-07-01 r1
  ('a37a3ecb-05f4-5e9a-ab8c-ef675138887d', 'legal_rate_consumer_creditor', 'semester', '2026-07-01', '2027-01-01', 1, 6.84, 'Arrêté du 26 juin 2026 relatif à la fixation du taux de l''intérêt légal', 'https://librejustice.fr/norm/fr/arrete-du-26-juin-2026-relatif-a-la-fixation-du-taux-de-l-interet-legal', '1', 'JORF n°0151 du 30 juin 2026, NOR ECOT2616798A', '2026-06-30', 'Pour le second semestre 2026, le taux de l''intérêt légal est fixé :
1° Pour les créances des personnes physiques n''agissant pas pour des besoins professionnels : à 6,84 % ;
2° Pour tous les autres cas : à 2,75 %.', null, null, null, null, null, null, '2026-11-29', null, null),
  -- rate legal_rate_other 2015-01-01 r1
  ('d9fe40d3-9c12-58e9-bb3e-8e8cee2c15d8', 'legal_rate_other', 'semester', '2015-01-01', '2015-07-01', 1, 0.93, 'Arrêté du 23 décembre 2014 relatif à la fixation du taux de l''intérêt légal', 'https://librejustice.fr/norm/fr/arrete-du-23-decembre-2014-relatif-a-la-fixation-du-taux-de-l-interet-legal', '1', null, null, 'Pour le premier semestre 2015, le taux de l''intérêt légal est fixé :
1° Pour les créances des personnes physiques n''agissant pas pour des besoins professionnels : à 4,06 % ;
2° Pour tous les autres cas : à 0,93 %.', null, null, null, null, null, null, '2026-11-29', null, null),
  -- rate legal_rate_other 2015-07-01 r1
  ('3b7805b7-3d0a-5c25-b27e-9af000170125', 'legal_rate_other', 'semester', '2015-07-01', '2016-01-01', 1, 0.99, 'Arrêté du 24 juin 2015 relatif à la fixation du taux de l''intérêt légal', 'https://librejustice.fr/norm/fr/arrete-du-24-juin-2015-relatif-a-la-fixation-du-taux-de-l-interet-legal', '1', null, null, 'Pour le second semestre 2015, le taux de l''intérêt légal est fixé :
1° Pour les créances des personnes physiques n''agissant pas pour des besoins professionnels : à 4,29 % ;
2° Pour tous les autres cas : à 0,99 %.', null, null, null, null, null, null, '2026-11-29', null, null),
  -- rate legal_rate_other 2016-01-01 r1
  ('cf01ab16-0b1c-58ec-ac42-44a7f64310fe', 'legal_rate_other', 'semester', '2016-01-01', '2016-07-01', 1, 1.01, 'Arrêté du 23 décembre 2015 relatif à la fixation du taux de l''intérêt légal', 'https://librejustice.fr/norm/fr/arrete-du-23-decembre-2015-relatif-a-la-fixation-du-taux-de-l-interet-legal', '1', null, null, 'Pour le premier semestre 2016, le taux de l''intérêt légal est fixé :
1°) Pour les créances des personnes physiques n''agissant pas pour des besoins professionnels : à 4,54 % ;
2°) Pour tous les autres cas : à 1,01 %.', null, null, null, null, null, null, '2026-11-29', null, null),
  -- rate legal_rate_other 2016-07-01 r1
  ('3b3da015-8a43-5268-aa71-211b759b5568', 'legal_rate_other', 'semester', '2016-07-01', '2017-01-01', 1, 0.93, 'Arrêté du 24 juin 2016 relatif à la fixation du taux de l''intérêt légal', 'https://librejustice.fr/norm/fr/arrete-du-24-juin-2016-relatif-a-la-fixation-du-taux-de-l-interet-legal', '1', null, null, 'Pour le second semestre 2016, le taux de l''intérêt légal est fixé :
1° Pour les créances des personnes physiques n''agissant pas pour des besoins professionnels : à 4,35 % ;
2° Pour tous les autres cas : à 0,93 %.', null, null, null, null, null, null, '2026-11-29', null, null),
  -- rate legal_rate_other 2017-01-01 r1
  ('3b0868d2-ba82-50ee-b117-807392aff30a', 'legal_rate_other', 'semester', '2017-01-01', '2017-07-01', 1, 0.90, 'Arrêté du 29 décembre 2016 relatif à la fixation du taux de l''intérêt légal', 'https://librejustice.fr/norm/fr/arrete-du-29-decembre-2016-relatif-a-la-fixation-du-taux-de-l-interet-legal', '1', null, null, 'Pour le premier semestre 2017, le taux de l''intérêt légal est fixé :

1°) Pour les créances des personnes physiques n''agissant pas pour des besoins professionnels : à 4,16 % ;
2°) Pour tous les autres cas : à 0,90 %.', null, null, null, null, null, null, '2026-11-29', null, null),
  -- rate legal_rate_other 2017-07-01 r1
  ('f52e9207-1a8f-5981-a7a3-771bcefe50f0', 'legal_rate_other', 'semester', '2017-07-01', '2018-01-01', 1, 0.90, 'Arrêté du 26 juin 2017 relatif à la fixation du taux de l''intérêt légal', 'https://librejustice.fr/norm/fr/arrete-du-26-juin-2017-relatif-a-la-fixation-du-taux-de-l-interet-legal', '1', null, null, 'Pour le second semestre 2017, le taux de l''intérêt légal est fixé :
1° Pour les créances des personnes physiques n''agissant pas pour des besoins professionnels : à 3,94 % ;
2° Pour tous les autres cas : à 0,90 %.', null, null, null, null, null, null, '2026-11-29', null, null),
  -- rate legal_rate_other 2018-01-01 r1
  ('80a8273c-8cbd-547a-b2f7-3dc4aca51338', 'legal_rate_other', 'semester', '2018-01-01', '2018-07-01', 1, 0.89, 'Arrêté du 28 décembre 2017 relatif à la fixation du taux de l''intérêt légal', 'https://librejustice.fr/norm/fr/arrete-du-28-decembre-2017-relatif-a-la-fixation-du-taux-de-l-interet-legal', '1', null, null, 'Pour le premier semestre 2018, le taux de l''intérêt légal est fixé :
1°) pour les créances des personnes physiques n''agissant pas pour des besoins professionnels : à 3,73 % ;
2°) pour tous les autres cas : à 0,89 %.', null, null, null, null, null, null, '2026-11-29', null, null),
  -- rate legal_rate_other 2018-07-01 r1
  ('e4fc826f-cdda-538e-a199-a02035fd3cbd', 'legal_rate_other', 'semester', '2018-07-01', '2019-01-01', 1, 0.88, 'Arrêté du 27 juin 2018 relatif à la fixation du taux de l''intérêt légal', 'https://librejustice.fr/norm/fr/arrete-du-27-juin-2018-relatif-a-la-fixation-du-taux-de-l-interet-legal', '1', null, null, 'Pour le second semestre 2018, le taux de l''intérêt légal est fixé :
1°) Pour les créances des personnes physiques n''agissant pas pour des besoins professionnels : à 3,60 % ;
2°) Pour tous les autres cas : à 0,88 %.', null, null, null, null, null, null, '2026-11-29', null, null),
  -- rate legal_rate_other 2019-01-01 r1
  ('0f68e523-fb7e-57e9-9c06-a428340c2977', 'legal_rate_other', 'semester', '2019-01-01', '2019-07-01', 1, 0.86, 'Arrêté du 21 décembre 2018 relatif à la fixation du taux de l''intérêt légal', 'https://librejustice.fr/norm/fr/arrete-du-21-decembre-2018-relatif-a-la-fixation-du-taux-de-l-interet-legal', '1', null, null, 'Pour le premier semestre 2019, le taux de l''intérêt légal est fixé :
1° Pour les créances des personnes physiques n''agissant pas pour des besoins professionnels : à 3,40 % ;
2° Pour tous les autres cas : à 0,86 %.', null, null, null, null, null, null, '2026-11-29', null, null),
  -- rate legal_rate_other 2019-07-01 r1
  ('82e68bb3-be25-5a2d-a98d-b7bced6d7ca1', 'legal_rate_other', 'semester', '2019-07-01', '2020-01-01', 1, 0.87, 'Arrêté du 26 juin 2019 relatif à la fixation du taux de l''intérêt légal', 'https://librejustice.fr/norm/fr/arrete-du-26-juin-2019-relatif-a-la-fixation-du-taux-de-l-interet-legal', '1', null, null, 'Pour le second semestre 2019, le taux de l''intérêt légal est fixé :
1° Pour les créances des personnes physiques n''agissant pas pour des besoins professionnels : à 3,26 % ;
2° Pour tous les autres cas : à 0,87 %.', null, null, null, null, null, null, '2026-11-29', null, null),
  -- rate legal_rate_other 2020-01-01 r1
  ('ab6fcf5c-1d27-560a-b24b-de932e9ba448', 'legal_rate_other', 'semester', '2020-01-01', '2020-07-01', 1, 0.87, 'Arrêté du 23 décembre 2019 relatif à la fixation du taux de l''intérêt légal', 'https://librejustice.fr/norm/fr/arrete-du-23-decembre-2019-relatif-a-la-fixation-du-taux-de-l-interet-legal', '1', null, null, 'Pour le premier semestre 2020, le taux de l''intérêt légal est fixé :
1° Pour les créances des personnes physiques n''agissant pas pour des besoins professionnels : à 3,15 % ;
2° Pour tous les autres cas : à 0,87 %.', null, null, null, null, null, null, '2026-11-29', null, null),
  -- rate legal_rate_other 2020-07-01 r1
  ('ff696ab0-7581-5138-b6d3-6ceaaad3497f', 'legal_rate_other', 'semester', '2020-07-01', '2021-01-01', 1, 0.84, 'Arrêté du 15 juin 2020 relatif à la fixation du taux de l''intérêt légal', 'https://librejustice.fr/norm/fr/arrete-du-15-juin-2020-relatif-a-la-fixation-du-taux-de-l-interet-legal', '1', null, null, 'Pour le second semestre 2020, le taux de l''intérêt légal est fixé :
1° Pour les créances des personnes physiques n''agissant pas pour des besoins professionnels : à 3,11 % ;
2° Pour tous les autres cas : à 0,84 %.', null, null, null, null, null, null, '2026-11-29', null, null),
  -- rate legal_rate_other 2021-01-01 r1
  ('7b6171ab-6abe-5308-89ae-0f242526c886', 'legal_rate_other', 'semester', '2021-01-01', '2021-07-01', 1, 0.79, 'Arrêté du 21 décembre 2020 relatif à la fixation du taux de l''intérêt légal', 'https://librejustice.fr/norm/fr/arrete-du-21-decembre-2020-relatif-a-la-fixation-du-taux-de-l-interet-legal', '1', null, null, 'Pour le premier semestre 2021, le taux de l''intérêt légal est fixé :
1° Pour les créances des personnes physiques n''agissant pas pour des besoins professionnels : à 3,14 % ;
2° Pour tous les autres cas : à 0,79 %.', null, null, null, null, null, null, '2026-11-29', null, null),
  -- rate legal_rate_other 2021-07-01 r1
  ('f0c32672-9c4e-5aaa-8d9b-d4c70e464d16', 'legal_rate_other', 'semester', '2021-07-01', '2022-01-01', 1, 0.76, 'Arrêté du 16 juin 2021 relatif à la fixation du taux de l''intérêt légal', 'https://librejustice.fr/norm/fr/arrete-du-16-juin-2021-relatif-a-la-fixation-du-taux-de-l-interet-legal', '1', null, null, 'Pour le second semestre 2021, le taux de l''intérêt légal est fixé :
1° Pour les créances des personnes physiques n''agissant pas pour des besoins professionnels : à 3,12 % ;
2° Pour tous les autres cas : à 0,76 %.', null, null, null, null, null, null, '2026-11-29', null, null),
  -- rate legal_rate_other 2022-01-01 r1
  ('b8b7c365-e709-5e76-9f32-d2a572afa4e6', 'legal_rate_other', 'semester', '2022-01-01', '2022-07-01', 1, 0.76, 'Arrêté du 26 décembre 2021 relatif à la fixation du taux de l''intérêt légal', 'https://librejustice.fr/norm/fr/arrete-du-26-decembre-2021-relatif-a-la-fixation-du-taux-de-l-interet-legal', '1', null, null, 'Pour le premier semestre 2022, le taux de l''intérêt légal est fixé :
1° Pour les créances des personnes physiques n''agissant pas pour des besoins professionnels : à 3,13 % ;
2° Pour tous les autres cas : à 0,76 %.', null, null, null, null, null, null, '2026-11-29', null, null),
  -- rate legal_rate_other 2022-07-01 r1
  ('197b0eaa-f0bc-5521-bde6-769890a00949', 'legal_rate_other', 'semester', '2022-07-01', '2023-01-01', 1, 0.77, 'Arrêté du 27 juin 2022 relatif à la fixation du taux de l''intérêt légal', 'https://librejustice.fr/norm/fr/arrete-du-27-juin-2022-relatif-a-la-fixation-du-taux-de-l-interet-legal', '1', null, null, 'Pour le second semestre 2022, le taux de l''intérêt légal est fixé :
1° Pour les créances des personnes physiques n''agissant pas pour des besoins professionnels : à 3,15 % ;
2° Pour tous les autres cas : à 0,77 %.', null, null, null, null, null, 'Cet arrêté compte deux articles et aucun article d''entrée en vigueur datée : sa notice indique qu''il entre en vigueur le lendemain du jour de sa publication, et son article 1 fixe les taux du second semestre 2022.', '2026-11-29', null, null),
  -- rate legal_rate_other 2023-01-01 r1
  ('596b235e-7cef-5b3a-a602-5aaf40e200fc', 'legal_rate_other', 'semester', '2023-01-01', '2023-07-01', 1, 2.06, 'Arrêté du 26 décembre 2022 relatif à la fixation du taux de l''intérêt légal', 'https://librejustice.fr/norm/fr/arrete-du-26-decembre-2022-relatif-a-la-fixation-du-taux-de-l-interet-legal', '1', null, null, 'Pour le premier semestre 2023, le taux de l''intérêt légal est fixé :
1° Pour les créances des personnes physiques n''agissant pas pour des besoins professionnels : à 4,47 % ;
2° Pour tous les autres cas : à 2,06 %.', null, null, null, null, null, null, '2026-11-29', null, null),
  -- rate legal_rate_other 2023-07-01 r1
  ('c3b3e6fc-b645-50fe-8536-7b03d2395348', 'legal_rate_other', 'semester', '2023-07-01', '2024-01-01', 1, 4.22, 'Arrêté du 27 juin 2023 relatif à la fixation du taux de l''intérêt légal', 'https://librejustice.fr/norm/fr/arrete-du-27-juin-2023-relatif-a-la-fixation-du-taux-de-l-interet-legal', '1', null, null, 'Pour le second semestre 2023, le taux de l''intérêt légal est fixé :

1° Pour les créances des personnes physiques n''agissant pas pour des besoins professionnels : à 6,82 % ;

2° Pour tous les autres cas : à 4,22 %.', null, null, null, null, null, null, '2026-11-29', null, null),
  -- rate legal_rate_other 2024-01-01 r1
  ('e007eb2d-0c8b-5122-8eaa-d4fe47d391f1', 'legal_rate_other', 'semester', '2024-01-01', '2024-07-01', 1, 5.07, 'Arrêté du 21 décembre 2023 relatif à la fixation du taux de l''intérêt légal', 'https://librejustice.fr/norm/fr/arrete-du-21-decembre-2023-relatif-a-la-fixation-du-taux-de-l-interet-legal', '1', null, null, 'Pour le premier semestre 2024, le taux de l''intérêt légal est fixé :
1° Pour les créances des personnes physiques n''agissant pas pour des besoins professionnels : à 8,01 % ;
2° Pour tous les autres cas : à 5,07 %.', null, null, null, null, null, null, '2026-11-29', null, null),
  -- rate legal_rate_other 2024-07-01 r1
  ('3736678a-8b4a-5370-b0b7-20e2b549b1c1', 'legal_rate_other', 'semester', '2024-07-01', '2025-01-01', 1, 4.92, 'Arrêté du 26 juin 2024 relatif à la fixation du taux de l''intérêt légal', 'https://librejustice.fr/norm/fr/arrete-du-26-juin-2024-relatif-a-la-fixation-du-taux-de-l-interet-legal', null, 'JORF n°0151 du 28 juin 2024', '2024-06-28', 'Par arrêté du ministre de l''économie, des finances et de la souveraineté industrielle et numérique en date du 26 juin 2024 :
Pour le second semestre 2024, le taux de l''intérêt légal est fixé :
1° Pour les créances des personnes physiques n''agissant pas pour des besoins professionnels : à 8,16 % ;
2° Pour tous les autres cas : à 4,92 %.
Les dispositions du présent arrêté entrent en vigueur le 1er juillet 2024.', null, null, null, null, null, 'Publié au Journal officiel par extrait (« Par arrêté du ministre … en date du 26 juin 2024 : »), sans article numéroté, visas ni signature : la citation reproduit tout le texte publié.', '2026-11-29', null, null),
  -- rate legal_rate_other 2025-01-01 r1
  ('753c617e-6fee-5332-a243-06e4ecaf1e29', 'legal_rate_other', 'semester', '2025-01-01', '2025-07-01', 1, 3.71, 'Arrêté du 17 décembre 2024 relatif à la fixation du taux de l''intérêt légal', 'https://librejustice.fr/norm/fr/arrete-du-17-decembre-2024-relatif-a-la-fixation-du-taux-de-l-interet-legal', '1', 'JORF n°0299 du 19 décembre 2024', '2024-12-19', 'Pour le premier semestre 2025, le taux de l''intérêt légal est fixé :
1° Pour les créances des personnes physiques n''agissant pas pour des besoins professionnels : à 7,21 % ;
2° Pour tous les autres cas : à 3,71 %.', null, null, null, null, null, null, '2026-11-29', null, null),
  -- rate legal_rate_other 2025-07-01 r1
  ('c11b1b4c-2f01-5120-88d8-82cfc5569da0', 'legal_rate_other', 'semester', '2025-07-01', '2026-01-01', 1, 2.76, 'Arrêté du 19 juin 2025 relatif à la fixation du taux de l''intérêt légal', 'https://librejustice.fr/norm/fr/arrete-du-19-juin-2025-relatif-a-la-fixation-du-taux-de-l-interet-legal', '1', 'JORF n°0145 du 24 juin 2025', '2025-06-24', 'Pour le second semestre 2025, le taux de l''intérêt légal est fixé :
1° Pour les créances des personnes physiques n''agissant pas pour des besoins professionnels : à 6,65 % ;
2° Pour tous les autres cas : à 2,76 %.', null, null, null, null, null, null, '2026-11-29', null, null),
  -- rate legal_rate_other 2026-01-01 r1
  ('2f033615-a780-53f4-974a-ed605ca3aefd', 'legal_rate_other', 'semester', '2026-01-01', '2026-07-01', 1, 2.62, 'Arrêté du 15 décembre 2025 relatif à la fixation du taux de l''intérêt légal', 'https://librejustice.fr/norm/fr/arrete-du-15-decembre-2025-relatif-a-la-fixation-du-taux-de-l-interet-legal', '1', 'JORF n°0302 du 26 décembre 2025, NOR ECOT2535152A', '2025-12-26', 'Pour le premier semestre 2026, le taux de l''intérêt légal est fixé :
1° Pour les créances des personnes physiques n''agissant pas pour des besoins professionnels : à 6,67 % ;
2° Pour tous les autres cas : à 2,62 %.', null, null, null, null, null, null, '2026-11-29', null, null),
  -- rate legal_rate_other 2026-07-01 r1
  ('35dd1475-29f5-5c64-8c5d-4d42a2a6e2df', 'legal_rate_other', 'semester', '2026-07-01', '2027-01-01', 1, 2.75, 'Arrêté du 26 juin 2026 relatif à la fixation du taux de l''intérêt légal', 'https://librejustice.fr/norm/fr/arrete-du-26-juin-2026-relatif-a-la-fixation-du-taux-de-l-interet-legal', '1', 'JORF n°0151 du 30 juin 2026, NOR ECOT2616798A', '2026-06-30', 'Pour le second semestre 2026, le taux de l''intérêt légal est fixé :
1° Pour les créances des personnes physiques n''agissant pas pour des besoins professionnels : à 6,84 % ;
2° Pour tous les autres cas : à 2,75 %.', null, null, null, null, null, null, '2026-11-29', null, null);
-- END make rates

------------------------------------------------------------------------------------------
-- Lookups: the SQL twin of the RateBook
------------------------------------------------------------------------------------------

create or replace function private.rate_semester_start(p_day date)
returns date
language sql
immutable
set search_path = ''
as $$
  select make_date(extract(year from p_day)::integer, case when extract(month from p_day) <= 6 then 1 else 7 end, 1);
$$;

create or replace function private.rate_semester(p_day date)
returns text
language sql
immutable
set search_path = ''
as $$
  select extract(year from p_day)::integer::text || '-H' || case when extract(month from p_day) <= 6 then '1' else '2' end;
$$;

create or replace function private.rate_at(p_index text, p_day date, p_known_at timestamptz default null)
returns table (rate_index text, semester text, rate_value_id uuid, rate_micro bigint, revision integer)
language plpgsql
stable
set search_path = ''
set enable_seqscan = off
as $$
#variable_conflict use_column
declare
  v_start date := private.rate_semester_start(p_day);
begin
  if not exists (select 1 from public.rate_index i where i.code = p_index) then
    raise exception 'rates: unknown index %', p_index using errcode = '22023';
  end if;
  return query
  select p_index, private.rate_semester(p_day), c.id, c.rate_micro, c.revision
  from (select 1) one
  left join lateral (
    select v.id, v.rate_micro, v.revision
    from public.rate_value v
    where v.rate_index = p_index and v.valid_from = v_start
      and (p_known_at is null or v.recorded_at <= p_known_at)
      and not exists (select 1 from public.rate_value s
                      where s.supersedes_id = v.id and (p_known_at is null or s.recorded_at <= p_known_at))
  ) c on true;
end;
$$;
comment on function private.rate_at(text, date, timestamptz) is
  'The rate of an index on a day (its semester''s row, the ECB''s 1 January / 1 July observation), as known at '
  'known_at; a null rate_value_id is Missing. Twin of collectoo_worker.engine.rates.RateBook.value (CI parity).';

create or replace function public.rate_semesters_missing(p_today date default null)
returns table (rate_index text, semester text, first_day date, p0 boolean)
language sql
stable
security invoker
set search_path = ''
as $$
  with d as (
    select coalesce(p_today, (now() at time zone 'Europe/Paris')::date) as today
  ), s as (
    select make_date(extract(year from d.today)::integer, case when extract(month from d.today) <= 6 then 1 else 7 end,
                     1) as cur,
           extract(month from d.today)::integer as m
    from d
  ), c as (
    select s.cur as first_day, true as p0 from s
    union all
    select (s.cur + interval '6 months')::date, false from s where s.m in (6, 12)
  )
  select i.code,
         extract(year from c.first_day)::integer::text || '-H'
           || case when extract(month from c.first_day) = 1 then '1' else '2' end,
         c.first_day, c.p0
  from c
  cross join public.rate_index i
  where not exists (select 1 from public.rate_value v where v.rate_index = i.code and v.valid_from = c.first_day)
  order by c.first_day, i.code;
$$;
comment on function public.rate_semesters_missing(date) is
  'Per index: today''s semester when it has no rate (p0), and from 1 June / 1 December the next one when it has none '
  '(design §6.5; the « Taux » banner and the rate_next_semester_missing alert). Twin of '
  'collectoo_worker.engine.rates.missing_semesters.';

------------------------------------------------------------------------------------------
-- The alert: private.reference_data_alerts, redefined from 20261111150000_engines.sql (line 323; same signature and
-- settings). It is read by every servicer's nightly checks (private.run_remittance_runs_checks, as an 'alert' of the
-- servicer); M3a-1 adds one `rate_next_semester_missing` row per (index, semester) missing, details.p0 once the
-- semester has begun. Nothing else changes.
------------------------------------------------------------------------------------------

create or replace function private.reference_data_alerts(p_today date, p_min_horizon_months integer default 12)
returns table (code text, details jsonb)
language sql
stable
set search_path = ''
as $$
  select 'vat_pack_review'::text,
         jsonb_build_object('code', r.code, 'territory', r.territory, 'valid_from', r.valid_from,
                            'legal_ref', r.legal_ref, 'legal_url', r.legal_url, 'review_due_on', r.review_due_on)
  from public.vat_rate r
  where r.review_due_on <= p_today and r.reviewed_on is null
  union all
  select 'calendar_horizon'::text, jsonb_build_object('seeded_to', h.last_day, 'needed_to', h.needed_to)
  from (select private.business_calendar_horizon() as last_day,
               (p_today + make_interval(months => p_min_horizon_months))::date as needed_to) h
  where h.last_day is null or h.last_day < h.needed_to
  union all
  -- M3a-1 (design §6.5): a rate not loaded for today's semester (P0) or, from 1 June / 1 December, the next one
  select 'rate_next_semester_missing'::text,
         jsonb_build_object('index', m.rate_index, 'semester', m.semester, 'first_day', m.first_day, 'p0', m.p0)
  from public.rate_semesters_missing(p_today) m;
$$;

------------------------------------------------------------------------------------------
-- Read access and grants: reference data, read by every signed-in user; written by migrations only
------------------------------------------------------------------------------------------

alter table public.rate_index enable row level security;
alter table public.rate_value enable row level security;
revoke all on public.rate_index, public.rate_value from public, anon, authenticated, service_role;
grant select on public.rate_index, public.rate_value to authenticated, service_role;
create policy rate_index_read on public.rate_index for select to authenticated
  using ((select auth.uid()) is not null);
create policy rate_value_read on public.rate_value for select to authenticated
  using ((select auth.uid()) is not null);

revoke execute on function private.rate_value_stamp(), private.rate_value_guard(), private.rate_semester_start(date),
  private.rate_semester(date), private.rate_at(text, date, timestamptz), private.reference_data_alerts(date, integer)
  from public, anon, authenticated;
-- the worker (service role): the twin (parity), the alerts (nightly checks)
grant execute on function private.rate_semester_start(date), private.rate_semester(date),
  private.rate_at(text, date, timestamptz), private.reference_data_alerts(date, integer) to service_role;
revoke execute on function public.rate_semesters_missing(date) from public, anon;
grant execute on function public.rate_semesters_missing(date) to authenticated, service_role;
