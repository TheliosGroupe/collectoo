-- M3a-1 (ROADMAP M3-01): the rate tables. Design docs/design/m3-calculation.md §5.1, §6; plan
-- docs/design/m3a-1-plan.md §2; ADR-0015 « Rates (M3a-1) ».
-- Rates are global reference data: every signed-in user reads them (staff and client members alike), anon does not, and
-- no API role writes them — only migrations do (generated from worker/rate_tables by `make rates`). Append-only, a
-- correction supersedes a row with a reason; the current rows of an index never overlap; legal-rate rows are
-- semesters, ECB rows one-day observations. The SQL twin private.rate_at, « as known at »; the missing-rate rule
-- (public.rate_semesters_missing) and its alert (private.reference_data_alerts, read by the nightly checks).
-- The YAML equality, the 10,000-draw parity with the Python RateBook and the keyed reads:
-- worker/tests/test_rates_integration.py.
begin;
select plan(77);

create or replace function pg_temp.as_user(p_user uuid, p_aal text default 'aal1') returns void language sql as $$
  select set_config('request.jwt.claims',
    json_build_object('sub', p_user, 'role', 'authenticated', 'aal', p_aal)::text, true);
$$;
grant execute on all functions in schema pg_temp to authenticated;
insert into public.organization (id, kind, legal_name) values
  ('00000000-0000-0000-0000-0000000049aa', 'servicer', 'Cabinet R');
insert into public.organization (id, kind, servicer_organization_id, legal_name) values
  ('00000000-0000-0000-0000-0000000049a1', 'creditor_client', '00000000-0000-0000-0000-0000000049aa', 'Client R');
insert into public.organization (id, kind, legal_name) values
  ('00000000-0000-0000-0000-0000000049bb', 'servicer', 'Cabinet S');
insert into auth.users (id, email, aud, role) values
  ('49000000-0000-0000-0000-000000000001', 'collector@rates.test', 'authenticated', 'authenticated'),
  ('49000000-0000-0000-0000-000000000002', 'client@rates.test', 'authenticated', 'authenticated'),
  ('49000000-0000-0000-0000-000000000003', 'other@rates.test', 'authenticated', 'authenticated');
insert into public.membership (user_id, organization_id, role) values
  ('49000000-0000-0000-0000-000000000001', '00000000-0000-0000-0000-0000000049aa', 'collector'),
  ('49000000-0000-0000-0000-000000000002', '00000000-0000-0000-0000-0000000049a1', 'client_viewer'),
  ('49000000-0000-0000-0000-000000000003', '00000000-0000-0000-0000-0000000049bb', 'admin');

-- What the migration loaded -----------------------------------------------------------------------------------
select is((select array_agg(i.code || ' ' || i.kind || ' ' || coalesce(i.creditor_category, '-') || ' ' || i.periodicity
                            order by i.code) from public.rate_index i),
  array['ecb_mro ecb_mro - observation', 'legal_rate_consumer_creditor legal_rate consumer_creditor semester',
        'legal_rate_other legal_rate other semester'],
  'three indices: the two legal rates (CMF L313-2) per semester, the ECB MRO rate as observations');
select is((select array_agg(x order by x) from (select v.rate_index || ' ' || count(*) as x from public.rate_value v
                                                 group by v.rate_index) c),
  array['ecb_mro 30', 'legal_rate_consumer_creditor 25', 'legal_rate_other 25'],
  'every legal-rate semester 2015-H1 → 2027-H1, both indices; 30 ECB notices');
select is((select array_agg(v.valid_from order by v.valid_from) from public.rate_value v
           where v.rate_index = 'legal_rate_other'),
  (select array_agg(d::date order by d) from generate_series('2015-01-01'::date, '2027-01-01', interval '6 months') d),
  'legal-rate rows start on 1 January and 1 July, one per semester, no gap');
select is((select array_agg(v.rate_percent::text || ' ' || v.rate_micro order by v.rate_index)
           from public.rate_value v where v.valid_from = '2025-07-01' and v.rate_index like 'legal%'),
  array['6.650000 6650000', '2.760000 2760000'],
  '2025-H2: 6,65 % and 2,76 % (arrêté du 19 juin 2025), the integer micro-percent beside the published value');
select is((select array_agg(v.rate_percent::text || ' ' || v.rate_micro || ' ' || v.valid_to || ' ' || v.source_reference
                            || ' ' || v.source_published_on order by v.rate_index)
           from public.rate_value v where v.valid_from = '2027-01-01'),
  array['7.570000 7570000 2027-07-01 JORF n°0300 du 24 décembre 2026, NOR ECOT2635111A 2026-12-24',
        '3.330000 3330000 2027-07-01 JORF n°0300 du 24 décembre 2026, NOR ECOT2635111A 2026-12-24'],
  '2027-H1: 7,57 % and 3,33 % (arrêté du 17 décembre 2026), no ECB observation of 1 January 2027 yet');
select is((select count(*)::int from public.rate_value v
           where v.rate_index = 'ecb_mro' and extract(month from v.valid_from) in (1, 7)
             and v.valid_from between '2019-01-01' and '2026-07-01'), 16,
  'an ECB observation on every 1 January and 1 July from 2019 to 2026 (C. com. L441-10 II)');
select is((select count(*)::int from public.rate_value v
           where v.supersedes_id is null and v.revision = 1 and v.reason is null
             and v.source_url ~ '^https://' and length(v.source_quote) > 0
             and v.read_on = case when v.valid_from = '2027-01-01' then '2026-12-27'::date else '2026-11-29' end), 80,
  'every row carries its source and verbatim quote, read on 2026-11-29 (2027-H1: 2026-12-27); none superseded yet');
select is((select count(*)::int from public.rate_value v where v.corrigendum_quote is not null
           and v.corrigendum_url ~ '^https://eur-lex\.europa\.eu/'), 4,
  'four ECB notices corrected by a corrigendum, both texts kept');

-- Read access: every signed-in user, never anon; no API role writes --------------------------------------------
select is((select array_agg(c.relname::text order by c.relname) from pg_class c
           join pg_namespace n on n.oid = c.relnamespace
           where n.nspname = 'public' and c.relname in ('rate_index', 'rate_value') and c.relrowsecurity),
  array['rate_index', 'rate_value'], 'RLS on both tables');
select is((select array_agg(r || ' ' || p order by r, p)
           from unnest(array['anon', 'authenticated', 'service_role']) r
           cross join unnest(array['public.rate_index', 'public.rate_value']) p
           where has_table_privilege(r, p, 'INSERT') or has_table_privilege(r, p, 'UPDATE')
              or has_table_privilege(r, p, 'DELETE') or has_table_privilege(r, p, 'TRUNCATE')),
  null, 'no write privilege for anon, authenticated nor the service role: migrations only');
select is((select array_agg(r || ' ' || p order by r, p)
           from unnest(array['anon', 'authenticated', 'service_role']) r
           cross join unnest(array['public.rate_index', 'public.rate_value']) p
           where has_table_privilege(r, p, 'SELECT')),
  array['authenticated public.rate_index', 'authenticated public.rate_value', 'service_role public.rate_index',
        'service_role public.rate_value'],
  'read by signed-in users (RLS) and the worker, not by anon');
set local role authenticated;
select pg_temp.as_user('49000000-0000-0000-0000-000000000001');
select is((select array[(select count(*) from public.rate_index), (select count(*) from public.rate_value)]::int[]),
  array[3, 80], 'a collector reads every rate');
select pg_temp.as_user('49000000-0000-0000-0000-000000000002');
select is((select array[(select count(*) from public.rate_index), (select count(*) from public.rate_value)]::int[]),
  array[3, 80], 'so does a client user');
select pg_temp.as_user('49000000-0000-0000-0000-000000000003');
select is((select count(*)::int from public.rate_value), 80, 'and another servicer''s admin: nothing is per tenant');
select throws_ok($$ insert into public.rate_value (id, rate_index, periodicity, valid_from, valid_to, revision,
                    rate_percent, source_title, source_url, source_quote, read_on)
                    values (gen_random_uuid(), 'legal_rate_other', 'semester', '2097-01-01', '2097-07-01', 1, 1,
                            'X', 'https://example.org', 'X', '2026-11-29') $$,
  '42501', null, 'no tenant inserts a rate');
select throws_ok($$ update public.rate_value set rate_percent = 9 where valid_from = '2026-07-01' $$,
  '42501', null, 'nor changes one');
select throws_ok($$ delete from public.rate_value $$, '42501', null, 'nor deletes one');
select is((select count(*)::int from public.rate_semesters_missing('2026-12-01')), 1,
  'a signed-in user reads the missing semesters (the « Taux » banner)');
select pg_temp.as_user(null);
select is((select count(*)::int from public.rate_value), 0, 'a session with no user reads no rate (RLS)');
reset role;
set local role anon;
select throws_ok($$ select count(*) from public.rate_value $$, '42501', null, 'anon cannot read the rates');
select throws_ok($$ select * from public.rate_semesters_missing('2026-12-01') $$, '42501', null,
  'nor the missing semesters');
reset role;

-- Append-only, even for the owner -----------------------------------------------------------------------------
select throws_ok($$ update public.rate_value set rate_percent = 2.77 where rate_index = 'legal_rate_other'
                    and valid_from = '2025-07-01' $$, '23514', null, 'a rate never changes (ALWAYS trigger)');
select throws_ok($$ update public.rate_value set note = 'x' where false $$, '23514', null,
  'not even a no-op update');
select throws_ok($$ delete from public.rate_value where valid_from = '2015-01-01' $$, '23514', null,
  'a rate is never deleted');
select throws_ok($$ truncate public.rate_value $$, '23514', null, 'nor truncated');
select throws_ok($$ update public.rate_index set label_fr = 'x' $$, '23514', null, 'an index never changes');
select throws_ok($$ delete from public.rate_index where code = 'ecb_mro' $$, '23514', null, 'nor is deleted');

-- Shapes: semesters, observations, no overlap -------------------------------------------------------------------
create or replace function pg_temp.ins(p_index text, p_from date, p_to date, p_rev int default 1,
                                       p_supersedes uuid default null, p_reason text default null,
                                       p_rate numeric default 1.23, p_periodicity text default null)
returns uuid language sql as $$
  insert into public.rate_value (id, rate_index, periodicity, valid_from, valid_to, revision, rate_percent,
                                 source_title, source_url, source_quote, read_on, supersedes_id, reason)
  values (gen_random_uuid(), p_index,
          coalesce(p_periodicity, (select i.periodicity from public.rate_index i where i.code = p_index)),
          p_from, p_to, p_rev, p_rate, 'Synthetic', 'https://example.org/synthetic', 'Synthetic quote', '2026-11-29',
          p_supersedes, p_reason)
  returning id;
$$;
select throws_ok($$ select pg_temp.ins('legal_rate_other', '2025-07-01', '2026-01-01') $$, '23505', null,
  'a second original row for a semester already loaded is refused (its key: semesters are aligned, so any overlap '
  'repeats a key)');
select throws_ok($$ select pg_temp.ins('ecb_mro', '2026-07-01', '2026-07-02') $$, '23505', null,
  'nor a second observation of the same day');
select is((select pg_get_constraintdef(c.oid) from pg_constraint c
           where c.conrelid = 'public.rate_value'::regclass and c.contype = 'x'),
  'EXCLUDE USING gist (rate_index WITH =, daterange(valid_from, valid_to, ''[)''::text) WITH &&) WHERE ((supersedes_id IS NULL))',
  'and behind the key, the originals of an index never overlap (exclusion)');
select throws_ok($$ select pg_temp.ins('legal_rate_other', '2097-02-01', '2097-08-01') $$, '23514', null,
  'a legal-rate row starts on 1 January or 1 July');
select throws_ok($$ select pg_temp.ins('legal_rate_other', '2097-01-01', '2097-12-31') $$, '23514', null,
  'and lasts six months');
select throws_ok($$ select pg_temp.ins('ecb_mro', '2097-01-01', '2097-01-03') $$, '23514', null,
  'an ECB observation lasts one day');
select throws_ok($$ select pg_temp.ins('ecb_mro', '2097-01-01', '2097-07-01', 1, null, null, 1.23, 'semester') $$,
  '23503', null, 'the row''s periodicity is its index''s (composite foreign key)');
select throws_ok($$ select pg_temp.ins('legal_rate_other', '2097-01-01', '2097-07-01', 1, null, null, -0.5) $$,
  '23514', null, 'no negative rate');
select throws_ok($$ select pg_temp.ins('legal_rate_other', '2097-01-01', '2097-07-01', 1, null, null, 100) $$,
  '23514', null, 'a percentage below 100');
select throws_ok($$ insert into public.rate_value (id, rate_index, periodicity, valid_from, valid_to, revision,
                    rate_percent, source_title, source_url, source_quote, read_on)
                    values (gen_random_uuid(), 'legal_rate_other', 'semester', '2097-01-01', '2097-07-01', 1, 1.23,
                            'X', 'http://example.org', 'X', '2026-11-29') $$,
  '23514', null, 'a source over https');
select throws_ok($$ select pg_temp.ins('euribor_3m', '2097-01-01', '2097-07-01', 1, null, null, 1.23, 'semester') $$,
  '23503', null, 'an index that does not exist');
savepoint recorded;
select lives_ok($$ insert into public.rate_value (id, rate_index, periodicity, valid_from, valid_to, revision,
                   rate_percent, source_title, source_url, source_quote, read_on, recorded_at)
                   values ('49000000-0000-0000-0000-0000000000f1', 'legal_rate_other', 'semester', '2097-01-01',
                           '2097-07-01', 1, 1.23, 'X', 'https://example.org', 'X', '2026-11-29', '2000-01-01') $$,
  'a future semester (synthetic) is accepted …');
select is((select recorded_at from public.rate_value where id = '49000000-0000-0000-0000-0000000000f1'), now(),
  '… and is known from its transaction''s time, whatever recorded_at it was given');
rollback to savepoint recorded;

-- Supersede only: same period, next revision, a reason, once ---------------------------------------------------
create temp table t (k text primary key, v uuid);
insert into t select 'old', v.id from public.rate_value v
where v.rate_index = 'legal_rate_other' and v.valid_from = '2025-07-01';
select throws_ok($$ select pg_temp.ins('legal_rate_other', '2025-07-01', '2026-01-01', 2,
                    (select v from t where k = 'old')) $$, '23514', null, 'a correction states its reason');
select throws_ok($$ select pg_temp.ins('legal_rate_other', '2025-07-01', '2026-01-01', 3,
                    (select v from t where k = 'old'), 'Synthetic') $$, '23514', null,
  'a correction is the next revision');
select throws_ok($$ select pg_temp.ins('legal_rate_other', '2026-01-01', '2026-07-01', 2,
                    (select v from t where k = 'old'), 'Synthetic') $$, '23514', null,
  'a correction covers its row''s period, no other');
select throws_ok($$ select pg_temp.ins('ecb_mro', '2025-07-01', '2025-07-02', 2,
                    (select v from t where k = 'old'), 'Synthetic') $$, '23514', null,
  'nor another index');
select throws_ok($$ select pg_temp.ins('legal_rate_consumer_creditor', '2025-07-01', '2026-01-01', 2,
                    (select v from t where k = 'old'), 'Synthetic') $$, '23514', null,
  'nor another index over the same period (a consumer-creditor revision 2 correcting the « autres cas » row)');
select throws_ok($$ select pg_temp.ins('legal_rate_other', '2025-07-01', '2026-01-01', 2, null, 'Synthetic') $$,
  '23514', null, 'a revision 2 supersedes a row');
select throws_ok($$ select pg_temp.ins('legal_rate_other', '2025-07-01', '2026-01-01', 1, null, 'Synthetic') $$,
  '23514', null, 'an original row has no reason');
select throws_ok($$ select pg_temp.ins('legal_rate_other', '2025-07-01', '2026-01-01', 2,
                    '49000000-0000-0000-0000-00000000dead', 'Synthetic') $$, '23503', null,
  'a correction supersedes an existing row');
insert into t select 'new', pg_temp.ins('legal_rate_other', '2025-07-01', '2026-01-01', 2,
                                        (select v from t where k = 'old'), 'Synthetic correction (test)', 9.99);
select ok((select v from t where k = 'new') is not null, 'a correction (synthetic, rolled back) is accepted');
select throws_ok($$ select pg_temp.ins('legal_rate_other', '2025-07-01', '2026-01-01', 2,
                    (select v from t where k = 'old'), 'Synthetic', 9.98) $$, '23505', null,
  'a row is superseded once');
select is((select r.rate_value_id from private.rate_at('legal_rate_other', '2025-09-30') r), (select v from t where k = 'new'),
  'the correction is current');
select is((select r.rate_value_id from private.rate_at('legal_rate_other', '2025-09-30', now() - interval '1 microsecond') r),
  (select v from t where k = 'old'), 'as known before it, the original row');
select is((select r.rate_value_id from private.rate_at('legal_rate_other', '2025-09-30', '2020-01-01') r), null,
  'as known before the rates were loaded, nothing');
select is((select r.rate_micro from private.rate_at('legal_rate_other', '2025-09-30', now()) r), 9990000::bigint,
  'as known now, the correction''s value');

-- The SQL twin: the semester's row, or nothing ----------------------------------------------------------------
select is((select array_agg(r.rate_micro::text || ' ' || r.semester order by d) from unnest(array['2026-07-01',
             '2026-09-30', '2026-12-31']::date[]) d cross join lateral private.rate_at('legal_rate_consumer_creditor', d) r),
  array['6840000 2026-H2', '6840000 2026-H2', '6840000 2026-H2'],
  'the first, a middle and the last day of 2026-H2: 6,84 % (arrêté du 26 juin 2026)');
select is((select r.rate_value_id from private.rate_at('legal_rate_consumer_creditor', '2026-12-31') r),
  (select v.id from public.rate_value v where v.rate_index = 'legal_rate_consumer_creditor'
   and v.valid_from = '2026-07-01'), 'with its row id');
select is((select row(r.semester, r.rate_value_id, r.rate_micro)::text from private.rate_at('legal_rate_other', '2014-12-31') r),
  row('2014-H2', null::uuid, null::bigint)::text, 'before 2015 (one single legal rate, not loaded): Missing');
select is((select array_agg(r.rate_micro::text || ' ' || r.semester || ' ' || (r.rate_value_id = v.id) order by i, d)
           from unnest(array['legal_rate_consumer_creditor', 'legal_rate_other']) i
           cross join unnest(array['2027-01-01', '2027-06-30']::date[]) d
           cross join lateral private.rate_at(i, d) r
           join public.rate_value v on v.rate_index = i and v.valid_from = '2027-01-01'),
  array['7570000 2027-H1 true', '7570000 2027-H1 true', '3330000 2027-H1 true', '3330000 2027-H1 true'],
  'the first and last day of 2027-H1: 7,57 % and 3,33 % (arrêté du 17 décembre 2026), with their row ids');
select is((select row(r.semester, r.rate_value_id, r.rate_micro)::text from private.rate_at('ecb_mro', '2027-01-01') r),
  row('2027-H1', null::uuid, null::bigint)::text, 'ECB on 1 January 2027: its OJ notice is not loaded: Missing');
select is((select array_agg(r.semester || ' ' || coalesce(r.rate_value_id::text, 'missing') order by i)
           from public.rate_index x(i) cross join lateral private.rate_at(x.i, '2027-07-01') r),
  array['2027-H2 missing', '2027-H2 missing', '2027-H2 missing'], '2027-H2 not published yet: Missing for every index');
select is((select r.rate_micro from private.rate_at('ecb_mro', '2022-08-15') r), 0::bigint,
  'ECB in 2022-H2: the 1 July observation (0,00 %), never August''s corrected 0,50 %');
select is((select v.valid_from from private.rate_at('ecb_mro', '2026-10-15') r join public.rate_value v
           on v.id = r.rate_value_id), '2026-07-01'::date, 'ECB on 15 October 2026: the 1 July 2026 observation');
select is((select r.rate_value_id from private.rate_at('ecb_mro', '2018-12-31') r), null,
  'ECB before 2019: Missing');
select throws_ok($$ select * from private.rate_at('euribor_3m', '2026-01-01') $$, '22023', null,
  'an unknown index is refused');

-- The missing-rate rule and its alert (design §6.5) ---------------------------------------------------------------
select is((select count(*)::int from public.rate_semesters_missing('2026-11-30')), 0, '2026-11-30: nothing missing');
select is((select count(*)::int from public.rate_semesters_missing('2026-05-31')), 0, '2026-05-31: nothing missing');
select is((select count(*)::int from public.rate_semesters_missing('2026-06-01')), 0,
  '2026-06-01: the next semester (2026-H2) is loaded');
select is((select array_agg(m.rate_index || ' ' || m.semester || ' ' || m.first_day || ' ' || m.p0 order by m.rate_index)
           from public.rate_semesters_missing('2026-12-01') m),
  array['ecb_mro 2027-H1 2027-01-01 false'],
  'from 1 December, the next semester: the ECB rate alone, both legal rates being loaded');
select is((select array_agg(m.rate_index || ' ' || m.semester || ' ' || m.p0 order by m.rate_index)
           from public.rate_semesters_missing('2027-01-01') m),
  array['ecb_mro 2027-H1 true'], 'from the semester''s first day, P0');
select is((select array_agg(m.rate_index || ' ' || m.semester || ' ' || m.first_day || ' ' || m.p0
                            order by m.first_day, m.rate_index)
           from public.rate_semesters_missing('2027-06-01') m),
  array['ecb_mro 2027-H1 2027-01-01 true', 'ecb_mro 2027-H2 2027-07-01 false',
        'legal_rate_consumer_creditor 2027-H2 2027-07-01 false', 'legal_rate_other 2027-H2 2027-07-01 false'],
  'from 1 June, the next semester for each index, beside the ECB rate still awaited');
select is((select array_agg(m.rate_index || ' ' || m.semester || ' ' || m.p0 order by m.rate_index)
           from public.rate_semesters_missing('2027-07-01') m),
  array['ecb_mro 2027-H2 true', 'legal_rate_consumer_creditor 2027-H2 true', 'legal_rate_other 2027-H2 true'],
  'each P0 from that semester''s first day');
select is((select array_agg(a.details ->> 'index' order by a.details ->> 'index')
           from private.reference_data_alerts('2026-12-01') a where a.code = 'rate_next_semester_missing'),
  array['ecb_mro'], 'the nightly checks'' reference-data alerts carry them (rate_next_semester_missing)');
select is((select array_agg(a.details ->> 'index' order by a.details ->> 'index')
           from private.reference_data_alerts('2027-07-01') a where a.code = 'rate_next_semester_missing'),
  array['ecb_mro', 'legal_rate_consumer_creditor', 'legal_rate_other'], 'one alert per index missing');
select is((select count(*)::int from private.reference_data_alerts('2026-11-30') a
           where a.code = 'rate_next_semester_missing'), 0, 'not before 1 December');

-- Functions: privileges and settings ----------------------------------------------------------------------------
select is((select array_agg(p.proname::text order by p.proname) from pg_proc p
           join pg_namespace n on n.oid = p.pronamespace
           where n.nspname = 'private' and p.proname in ('rate_at', 'rate_value_guard', 'rate_value_stamp',
                                                         'reference_data_alerts')
             and not has_function_privilege('authenticated', p.oid, 'EXECUTE')
             and not has_function_privilege('anon', p.oid, 'EXECUTE')
             and p.proconfig @> array['search_path=""']),
  array['rate_at', 'rate_value_guard', 'rate_value_stamp', 'reference_data_alerts'],
  'the private functions: not callable through the API, empty search path');
select ok(has_function_privilege('service_role', 'private.rate_at(text, date, timestamptz)', 'EXECUTE')
          and (select p.proconfig @> array['enable_seqscan=off'] from pg_proc p where p.oid =
               'private.rate_at(text, date, timestamptz)'::regprocedure),
  'the worker calls the twin, which reads by key only');
select ok(has_function_privilege('authenticated', 'public.rate_semesters_missing(date)', 'EXECUTE')
          and has_function_privilege('service_role', 'public.rate_semesters_missing(date)', 'EXECUTE')
          and not has_function_privilege('anon', 'public.rate_semesters_missing(date)', 'EXECUTE')
          and not (select p.prosecdef from pg_proc p where p.oid = 'public.rate_semesters_missing(date)'::regprocedure),
  'the missing semesters: signed-in users and the worker, as invoker (RLS applies)');

select * from finish();
rollback;
