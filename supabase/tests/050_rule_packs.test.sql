-- M3a-2 (ROADMAP M3-02, M3-05's validation): the rule-pack tables, the activation command and the accounts' pack code.
-- Design docs/design/m3-calculation.md §5.1, §7.7, §14.4; plan docs/design/m3a-2-plan.md §2, §3; ADR-0015
-- « Rule packs (M3a-2) ».
-- * private.rule_pack, private.rule_pack_version: written by generated migrations only; a version row never changes
--   once inserted (ALWAYS triggers); revisions follow each other; content agrees with the columns (each clause) and
--   every number in it is written as a plain integer.
-- * public.rule_pack_validation: insert-only, never « Claude » (nor Anthropic, a model, an assistant, digits or another
--   script's look-alike: a reminder, M3a-4 ties rows to the signed SIGNOFF.yaml); read by servicer staff at aal2 only;
--   no API write.
-- * Dry runs: the only writer (service role) records `no_engine` and refuses `completed` in this slice.
-- * public.activate_rule_pack_version: an admin of the servicer at aal2, the pack's own version, a completed dry run of
--   this servicer and version, the founder's validation; once; idempotent. Activation is per servicer.
-- * public.account.rule_pack_code: null while staged, set when the account leaves `staged` (confirmation) and on a
--   workable insert, never changed; the back-fill.
-- The Python side (the generated SQL applies, the stub records its dry run): worker/tests/test_rule_packs_integration.py.
begin;
select plan(93);

create or replace function pg_temp.as_user(p_user uuid, p_aal text default 'aal1') returns void language sql as $$
  select set_config('request.jwt.claims',
    json_build_object('sub', p_user, 'role', 'authenticated', 'aal', p_aal)::text, true);
$$;
grant execute on all functions in schema pg_temp to authenticated;

insert into public.organization (id, kind, legal_name) values
  ('00000000-0000-0000-0000-0000000050aa', 'servicer', 'Cabinet A'),
  ('00000000-0000-0000-0000-0000000050bb', 'servicer', 'Cabinet B');
insert into public.organization (id, kind, servicer_organization_id, legal_name) values
  ('00000000-0000-0000-0000-0000000050a1', 'creditor_client', '00000000-0000-0000-0000-0000000050aa', 'Client A');
insert into auth.users (id, email, aud, role) values
  ('50000000-0000-0000-0000-000000000001', 'admin-a@packs.test', 'authenticated', 'authenticated'),
  ('50000000-0000-0000-0000-000000000002', 'ops-a@packs.test', 'authenticated', 'authenticated'),
  ('50000000-0000-0000-0000-000000000003', 'admin-b@packs.test', 'authenticated', 'authenticated'),
  ('50000000-0000-0000-0000-000000000004', 'client-a@packs.test', 'authenticated', 'authenticated');
insert into public.membership (user_id, organization_id, role) values
  ('50000000-0000-0000-0000-000000000001', '00000000-0000-0000-0000-0000000050aa', 'admin'),
  ('50000000-0000-0000-0000-000000000002', '00000000-0000-0000-0000-0000000050aa', 'ops_manager'),
  ('50000000-0000-0000-0000-000000000003', '00000000-0000-0000-0000-0000000050bb', 'admin'),
  ('50000000-0000-0000-0000-000000000004', '00000000-0000-0000-0000-0000000050a1', 'client_admin');

-- M3b-1, M3b-2: the committed packs (migrations 20261208090100, 20261209090100) set aside in this rolled-back
-- transaction, so these tests build their own pack rows from nothing, as a generated migration writes them (the table
-- owner may switch its append-only triggers off; they are switched back on, ALWAYS, before any test)
alter table private.rule_pack_version disable trigger rule_pack_version_append_only;
alter table private.rule_pack disable trigger rule_pack_append_only;
delete from private.rule_pack_version where pack_code in ('b2b_invoice.commercial_b2b', 'b2c_invoice.consumer_b2c');
delete from private.rule_pack where code in ('b2b_invoice.commercial_b2b', 'b2c_invoice.consumer_b2c');
alter table private.rule_pack_version enable always trigger rule_pack_version_append_only;
alter table private.rule_pack enable always trigger rule_pack_append_only;

-- Two packs and three versions, as a generated migration writes them (the table owner) ---------------------------
insert into private.rule_pack (code, claim_type_code, legal_regime, label_fr) values
  ('b2b_invoice.commercial_b2b', 'b2b_invoice', 'commercial_b2b', 'Facture (test)'),
  ('b2c_invoice.consumer_b2c', 'b2c_invoice', 'consumer_b2c', 'Facture particulier (test)');
create function pg_temp.content(p_pack text, p_from text, p_rev integer, p_by text default 'accrual_day')
returns jsonb language sql as $$
  select jsonb_build_object('schema', 'rule-pack/1', 'pack', p_pack, 'effective_from', p_from, 'revision', p_rev,
                            'applies_by', p_by, 'charges', jsonb_build_array(jsonb_build_object('fixed_minor', 4000)));
$$;
insert into private.rule_pack_version (id, pack_code, effective_from, revision, schema_version, applies_by, content,
  compute_sha256, document_sha256, source_path, indices, components, loaded_at) values
  ('50500000-0000-0000-0000-000000000001', 'b2b_invoice.commercial_b2b', '2019-04-26', 1, 'rule-pack/1', 'accrual_day',
   pg_temp.content('b2b_invoice.commercial_b2b', '2019-04-26', 1), repeat('c', 64), repeat('1', 64),
   'worker/rule_packs/b2b_invoice.commercial_b2b/2019-04-26.r1.yaml', array['ecb_mro'], array['late_penalty'],
   '2000-01-01'),
  ('50500000-0000-0000-0000-000000000002', 'b2b_invoice.commercial_b2b', '2019-04-26', 2, 'rule-pack/1', 'accrual_day',
   pg_temp.content('b2b_invoice.commercial_b2b', '2019-04-26', 2), repeat('c', 64), repeat('2', 64),
   'worker/rule_packs/b2b_invoice.commercial_b2b/2019-04-26.r2.yaml', array['ecb_mro'], array['late_penalty'],
   now()),
  ('50500000-0000-0000-0000-000000000003', 'b2c_invoice.consumer_b2c', '2016-10-01', 1, 'rule-pack/1', 'contract_date',
   pg_temp.content('b2c_invoice.consumer_b2c', '2016-10-01', 1, 'contract_date'), repeat('d', 64), repeat('3', 64),
   'worker/rule_packs/b2c_invoice.consumer_b2c/2016-10-01.r1.yaml', array['legal_rate_other'],
   array['legal_interest'], now());

-- Catalogue and privileges -------------------------------------------------------------------------------------
select ok((select c.relrowsecurity from pg_class c where c.oid = 'public.rule_pack_validation'::regclass),
  'RLS on public.rule_pack_validation');
select is((select array_agg(r || ' ' || t || ' ' || p order by r, t, p)
           from unnest(array['anon', 'authenticated']) r
           cross join unnest(array['private.rule_pack', 'private.rule_pack_version', 'private.rule_pack_dry_run',
                                   'private.rule_pack_activation']) t
           cross join unnest(array['SELECT', 'INSERT', 'UPDATE', 'DELETE']) p
           where has_table_privilege(r, t, p)), null,
  'the private rule-pack tables are not exposed: nothing for anon nor authenticated');
select is((select array_agg(t || ' ' || p order by t, p)
           from unnest(array['private.rule_pack', 'private.rule_pack_version', 'private.rule_pack_dry_run',
                                   'private.rule_pack_activation', 'public.rule_pack_validation']) t
           cross join unnest(array['SELECT', 'INSERT', 'UPDATE', 'DELETE', 'TRUNCATE']) p
           where has_table_privilege('service_role', t, p)),
  array['private.rule_pack SELECT', 'private.rule_pack_activation SELECT', 'private.rule_pack_dry_run SELECT',
        'private.rule_pack_version SELECT', 'public.rule_pack_validation SELECT'],
  'the worker reads the rule-pack tables and writes none: versions come from migrations, dry runs through the recorder');
select is((select array_agg(r || ' ' || p order by r, p)
           from unnest(array['anon', 'authenticated']) r
           cross join unnest(array['SELECT', 'INSERT', 'UPDATE', 'DELETE', 'TRUNCATE']) p
           where has_table_privilege(r, 'public.rule_pack_validation', p)),
  array['authenticated SELECT'], 'validations: read by signed-in users (RLS), written by migrations only');
select is((select array_agg(p.oid::regprocedure::text || ' ' || r order by p.proname, r)
           from pg_proc p join pg_namespace n on n.oid = p.pronamespace
           cross join unnest(array['anon', 'authenticated', 'service_role']) r
           where n.nspname in ('public', 'private')
             and p.proname in ('activate_rule_pack_version', 'record_rule_pack_dry_run',
                               'backfill_account_rule_pack_codes')
             and has_function_privilege(r, p.oid, 'EXECUTE')),
  array['activate_rule_pack_version(text,uuid,text,uuid,uuid,text) authenticated',
        'activate_rule_pack_version(text,uuid,text,uuid,uuid,text) service_role',
        'private.record_rule_pack_dry_run(uuid,uuid,text,text,jsonb) service_role'],
  'activation for signed-in users (checked inside), the dry-run recorder for the worker only, the back-fill for nobody');

-- A version never changes once inserted ------------------------------------------------------------------------
select is((select loaded_at = now() from private.rule_pack_version where id = '50500000-0000-0000-0000-000000000001'),
  true, 'loaded_at is the inserting transaction''s time, whatever the insert says');
select throws_ok($$update private.rule_pack_version set compute_sha256 = repeat('e', 64)
                   where id = '50500000-0000-0000-0000-000000000001'$$,
  '23514', 'UPDATE on rule_pack_version refused: these rows are facts (append-only)',
  'a version row never changes: no update, even by the table owner');
select throws_ok($$update private.rule_pack_version set content = content || '{"x": 1}'$$,
  '23514', null, 'its content neither');
select throws_ok($$delete from private.rule_pack_version where id = '50500000-0000-0000-0000-000000000003'$$,
  '23514', null, 'nor deleted');
select throws_ok($$truncate private.rule_pack_version cascade$$, '23514', null, 'nor truncated');
select throws_ok($$update private.rule_pack set label_fr = 'Autre'$$, '23514', null, 'a pack row never changes');
select throws_ok($$delete from private.rule_pack where code = 'b2c_invoice.consumer_b2c'$$, '23514', null,
  'nor is deleted');
select throws_ok($$insert into private.rule_pack_version (id, pack_code, effective_from, revision, schema_version,
                    applies_by, content, compute_sha256, document_sha256, source_path, indices, components)
                  values (gen_random_uuid(), 'b2b_invoice.commercial_b2b', '2019-04-26', 1, 'rule-pack/1',
                    'accrual_day', pg_temp.content('b2b_invoice.commercial_b2b', '2019-04-26', 1), repeat('c', 64),
                    repeat('9', 64), 'worker/rule_packs/b2b_invoice.commercial_b2b/2019-04-26.r1.yaml',
                    '{}', '{}')$$,
  '23505', null, 'one row per (pack, effective_from, revision): a committed version is never inserted twice');
select throws_ok($$insert into private.rule_pack_version (id, pack_code, effective_from, revision, schema_version,
                    applies_by, content, compute_sha256, document_sha256, source_path, indices, components)
                  values (gen_random_uuid(), 'b2b_invoice.commercial_b2b', '2020-01-01', 1, 'rule-pack/1',
                    'accrual_day', pg_temp.content('b2b_invoice.commercial_b2b', '2020-01-01', 1), repeat('c', 64),
                    repeat('1', 64), 'worker/rule_packs/b2b_invoice.commercial_b2b/2020-01-01.r1.yaml',
                    '{}', '{}')$$,
  '23505', null, 'one row per document: the same file is never two versions');
select throws_ok($$insert into private.rule_pack_version (id, pack_code, effective_from, revision, schema_version,
                    applies_by, content, compute_sha256, document_sha256, source_path, indices, components)
                  values (gen_random_uuid(), 'b2c_invoice.consumer_b2c', '2018-01-01', 2, 'rule-pack/1',
                    'contract_date', pg_temp.content('b2c_invoice.consumer_b2c', '2018-01-01', 2, 'contract_date'),
                    repeat('d', 64), repeat('8', 64),
                    'worker/rule_packs/b2c_invoice.consumer_b2c/2018-01-01.r2.yaml', '{}', '{}')$$,
  '23514', 'rule pack: b2c_invoice.consumer_b2c 2018-01-01 r2 follows no r1 (revisions are 1, 2, 3…)',
  'a revision follows its predecessor');
select lives_ok($$insert into private.rule_pack_version (id, pack_code, effective_from, revision, schema_version,
                    applies_by, content, compute_sha256, document_sha256, source_path, indices, components)
                  values (gen_random_uuid(), 'b2b_invoice.commercial_b2b', '2019-04-26', 3, 'rule-pack/1',
                    'accrual_day', pg_temp.content('b2b_invoice.commercial_b2b', '2019-04-26', 3), repeat('c', 64),
                    repeat('7', 64), 'worker/rule_packs/b2b_invoice.commercial_b2b/2019-04-26.r3.yaml',
                    array['ecb_mro'], array['late_penalty'])$$,
  'r3 after r2 is accepted');
select throws_ok($$insert into private.rule_pack_version (id, pack_code, effective_from, revision, schema_version,
                    applies_by, content, compute_sha256, document_sha256, source_path, indices, components)
                  values (gen_random_uuid(), 'b2b_invoice.commercial_b2b', '2021-01-01', 1, 'rule-pack/1',
                    'accrual_day', pg_temp.content('b2c_invoice.consumer_b2c', '2021-01-01', 1), repeat('c', 64),
                    repeat('6', 64), 'worker/rule_packs/b2b_invoice.commercial_b2b/2021-01-01.r1.yaml', '{}', '{}')$$,
  '23514', null, 'the content names the row''s pack');
select throws_ok($$insert into private.rule_pack_version (id, pack_code, effective_from, revision, schema_version,
                    applies_by, content, compute_sha256, document_sha256, source_path, indices, components)
                  values (gen_random_uuid(), 'b2b_invoice.commercial_b2b', '2021-01-01', 1, 'rule-pack/1',
                    'accrual_day', pg_temp.content('b2b_invoice.commercial_b2b', '2021-01-02', 1), repeat('c', 64),
                    repeat('6', 64), 'worker/rule_packs/b2b_invoice.commercial_b2b/2021-01-01.r1.yaml', '{}', '{}')$$,
  '23514', null, 'and its effective date');
select throws_ok($$insert into private.rule_pack_version (id, pack_code, effective_from, revision, schema_version,
                    applies_by, content, compute_sha256, document_sha256, source_path, indices, components)
                  values (gen_random_uuid(), 'b2b_invoice.commercial_b2b', '2021-01-01', 1, 'rule-pack/1',
                    'accrual_day', pg_temp.content('b2b_invoice.commercial_b2b', '2021-01-01', 2), repeat('c', 64),
                    repeat('6', 64), 'worker/rule_packs/b2b_invoice.commercial_b2b/2021-01-01.r1.yaml', '{}', '{}')$$,
  '23514', 'new row for relation "rule_pack_version" violates check constraint "rule_pack_version_content_agrees"',
  'and its revision');
select throws_ok($$insert into private.rule_pack_version (id, pack_code, effective_from, revision, schema_version,
                    applies_by, content, compute_sha256, document_sha256, source_path, indices, components)
                  values (gen_random_uuid(), 'b2b_invoice.commercial_b2b', '2021-01-01', 1, 'rule-pack/1',
                    'accrual_day', pg_temp.content('b2b_invoice.commercial_b2b', '2021-01-01', 1, 'contract_date'),
                    repeat('c', 64), repeat('6', 64),
                    'worker/rule_packs/b2b_invoice.commercial_b2b/2021-01-01.r1.yaml', '{}', '{}')$$,
  '23514', 'new row for relation "rule_pack_version" violates check constraint "rule_pack_version_content_agrees"',
  'and its applies_by');
select throws_ok($$insert into private.rule_pack_version (id, pack_code, effective_from, revision, schema_version,
                    applies_by, content, compute_sha256, document_sha256, source_path, indices, components)
                  values (gen_random_uuid(), 'b2b_invoice.commercial_b2b', '2021-01-01', 1, 'rule-pack/1',
                    'accrual_day', pg_temp.content('b2b_invoice.commercial_b2b', '2021-01-01', 1), repeat('c', 64),
                    repeat('6', 64), 'worker/rule_packs/b2b_invoice.commercial_b2b/2021-01-01.r2.yaml', '{}', '{}')$$,
  '23514', 'new row for relation "rule_pack_version" violates check constraint "rule_pack_version_content_agrees"',
  'and the source path is the file of that pack, date and revision');
select throws_ok($$insert into private.rule_pack_version (id, pack_code, effective_from, revision, schema_version,
                    applies_by, content, compute_sha256, document_sha256, source_path, indices, components)
                  values (gen_random_uuid(), 'b2b_invoice.commercial_b2b', '2021-01-01', 1, 'rule-pack/1',
                    'accrual_day', pg_temp.content('b2b_invoice.commercial_b2b', '2021-01-01', 1)
                                   || '{"times": [1, 2.5]}', repeat('c', 64), repeat('6', 64),
                    'worker/rule_packs/b2b_invoice.commercial_b2b/2021-01-01.r1.yaml', '{}', '{}')$$,
  '23514', 'new row for relation "rule_pack_version" violates check constraint "rule_pack_version_no_fraction"',
  'no fraction anywhere in the content: rates are strings, amounts integers');
select throws_ok($$insert into private.rule_pack_version (id, pack_code, effective_from, revision, schema_version,
                    applies_by, content, compute_sha256, document_sha256, source_path, indices, components)
                  values (gen_random_uuid(), 'b2b_invoice.commercial_b2b', '2021-01-01', 1, 'rule-pack/1',
                    'accrual_day', pg_temp.content('b2b_invoice.commercial_b2b', '2021-01-01', 1)
                                   || '{"charges": [{"fixed_minor": 4000.0}]}', repeat('c', 64), repeat('6', 64),
                    'worker/rule_packs/b2b_invoice.commercial_b2b/2021-01-01.r1.yaml', '{}', '{}')$$,
  '23514', 'new row for relation "rule_pack_version" violates check constraint "rule_pack_version_no_fraction"',
  'nor a whole number written with a decimal point (4000.0 comes back to the worker as a float)');
select is((select array_agg(private.jsonb_numbers_are_integers(v::jsonb) order by o)
           from unnest(array['{"a": [1, -2, 0, 100, {"b": [3]}]}', '{"a": 4000.0}', '{"x": {"y": [[10.000]]}}',
                             '{"a": 2.50e1}', '{"a": 1e2}', '{"a": "4000.0"}']) with ordinality u (v, o)),
  array[true, false, false, false, true, true],
  'every number is checked as written at any depth: 4000.0, 10.000 and 2.50e1 (25.0) refused; 1e2 is stored as the '
  'integer 100; a string is not a number');
select throws_ok($$insert into private.rule_pack_version (id, pack_code, effective_from, revision, schema_version,
                    applies_by, content, compute_sha256, document_sha256, source_path, indices, components)
                  values (gen_random_uuid(), 'b2b_invoice.commercial_b2b', '2021-01-01', 1, 'rule-pack/1',
                    'accrual_day', pg_temp.content('b2b_invoice.commercial_b2b', '2021-01-01', 1), repeat('c', 64),
                    repeat('6', 64), 'worker/rule_packs/b2b_invoice.commercial_b2b/2021-01-01.r1.yaml',
                    array['euribor_3m'], '{}')$$,
  '23514', 'rule pack: b2b_invoice.commercial_b2b 2021-01-01 r1 reads an unknown rate index',
  'every index the version reads exists');
select throws_ok($$insert into private.rule_pack (code, claim_type_code, legal_regime, label_fr)
                   values ('b2b_invoice.consumer_b2c', 'b2b_invoice', 'commercial_b2b', 'x')$$,
  '23514', null, 'a pack code is <claim_type>.<legal_regime>');

-- Validations: insert-only, never Claude, read by staff only ----------------------------------------------------
insert into public.rule_pack_validation (id, version_id, golden_set_sha256, cases, validated_by, validated_on, note)
values ('50510000-0000-0000-0000-000000000001', '50500000-0000-0000-0000-000000000001', repeat('a', 64), 3,
        'Le fondateur', '2026-12-01', 'test row');
select throws_ok($$update public.rule_pack_validation set cases = 4$$, '23514', null,
  'a validation row never changes');
select throws_ok($$delete from public.rule_pack_validation$$, '23514', null, 'nor is deleted');
select throws_ok($$truncate public.rule_pack_validation cascade$$, '23514', null, 'nor truncated');
select throws_ok($$insert into public.rule_pack_validation (version_id, golden_set_sha256, cases, validated_by,
                    validated_on) values ('50500000-0000-0000-0000-000000000002', repeat('b', 64), 3, 'Claude',
                    '2026-12-01')$$,
  '23514', null, 'Claude never validates a pack (design §7.7.5)');
select throws_ok($$insert into public.rule_pack_validation (version_id, golden_set_sha256, cases, validated_by,
                    validated_on) values ('50500000-0000-0000-0000-000000000002', repeat('b', 64), 3,
                    'claude-opus (assistant)', '2026-12-01')$$,
  '23514', null, 'whatever the spelling');
-- the names a check refuses (each tried in its own subtransaction, undone if it went in)
create function pg_temp.refused_names(p_names text[]) returns text[] language plpgsql as $$
declare
  n text;
  v_out text[] := '{}';
begin
  foreach n in array p_names loop
    begin
      insert into public.rule_pack_validation (version_id, golden_set_sha256, cases, validated_by, validated_on)
      values ('50500000-0000-0000-0000-000000000002', repeat('b', 64), 3, n, '2026-12-01');
      raise exception 'accepted' using errcode = 'P0001';
    exception
      when check_violation then v_out := v_out || n;
      when sqlstate 'P0001' then null;
    end;
  end loop;
  return v_out;
end;
$$;
select is(pg_temp.refused_names(array['Сlaude Opus 5.5', 'Clаude', 'C1aude (assistant)', 'AI assistant (Opus)',
                                      'Anthropic assistant', 'Le fondateur (Claude)', 'Sonnet', 'GPT']),
  array['Сlaude Opus 5.5', 'Clаude', 'C1aude (assistant)', 'AI assistant (Opus)', 'Anthropic assistant',
        'Le fondateur (Claude)', 'Sonnet', 'GPT'],
  'nor a Cyrillic look-alike, a digit, Anthropic, a model or an assistant (a reminder: M3a-4 ties a row to SIGNOFF.yaml)');
select is(pg_temp.refused_names(array['Le fondateur', 'Élodie Lœuvre-d’Arc', 'J. Dupont', 'Kai Martin']), '{}'::text[],
  'a name in Latin script, accents and joined words included, is accepted');
select throws_ok($$insert into public.rule_pack_validation (version_id, golden_set_sha256, cases, validated_by,
                    validated_on) values ('50500000-0000-0000-0000-000000000002', repeat('b', 64), 0, 'Le fondateur',
                    '2026-12-01')$$,
  '23514', null, 'a validation rests on at least one golden case');
set local role authenticated;
select pg_temp.as_user('50000000-0000-0000-0000-000000000001', 'aal2');
select is((select count(*)::int from public.rule_pack_validation), 1, 'an admin of servicer A at aal2 reads it');
select pg_temp.as_user('50000000-0000-0000-0000-000000000003', 'aal2');
select is((select count(*)::int from public.rule_pack_validation), 1,
  'so does servicer B''s admin: packs are global reference data, nothing per tenant');
select pg_temp.as_user('50000000-0000-0000-0000-000000000002', 'aal1');
select is((select count(*)::int from public.rule_pack_validation), 0, 'staff below aal2 read nothing');
select pg_temp.as_user('50000000-0000-0000-0000-000000000004', 'aal2');
select is((select count(*)::int from public.rule_pack_validation), 0, 'a client member reads nothing');
select throws_ok($$insert into public.rule_pack_validation (version_id, golden_set_sha256, cases, validated_by,
                    validated_on) values ('50500000-0000-0000-0000-000000000002', repeat('b', 64), 3, 'x',
                    '2026-12-01')$$,
  '42501', null, 'no signed-in user writes a validation');
reset role;

-- Dry runs: the recorder, the stub's « no engine yet » ----------------------------------------------------------
set local role service_role;
select isnt((select private.record_rule_pack_dry_run('00000000-0000-0000-0000-0000000050aa',
               '50500000-0000-0000-0000-000000000001', 'no_engine', null,
               '{"outcome": "no_engine", "message": "no engine yet", "files_replayed": 0}')), null,
  'the worker records a dry run that reports no engine yet');
select throws_ok($$select private.record_rule_pack_dry_run('00000000-0000-0000-0000-0000000050aa',
                    '50500000-0000-0000-0000-000000000001', 'completed', 'engine-1',
                    '{"files": 0, "files_changed": 0, "delta_per_family": {}, "restatements_for_review": 0,
                      "blocked_files": 0}')$$,
  '23514', 'rule pack dry run: no engine yet: a dry run can only report no_engine until the engine replays files (design §7.7.3)',
  'a completed dry run cannot be recorded before the engine exists');
select throws_ok($$select private.record_rule_pack_dry_run('00000000-0000-0000-0000-0000000050a1',
                    '50500000-0000-0000-0000-000000000001', 'no_engine', null, '{}')$$,
  '23514', null, 'a dry run is a servicer''s');
select throws_ok($$select private.record_rule_pack_dry_run('00000000-0000-0000-0000-0000000050aa',
                    gen_random_uuid(), 'no_engine', null, '{}')$$,
  '23514', null, 'of a known version');
select throws_ok($$insert into private.rule_pack_dry_run (organization_id, version_id, outcome, report)
                   values ('00000000-0000-0000-0000-0000000050aa', '50500000-0000-0000-0000-000000000001',
                           'completed', '{}')$$,
  '42501', null, 'the worker cannot insert one directly');
reset role;
select is((select array_agg(outcome || ' ' || coalesce(engine_version, '-') || ' ' || (report ->> 'message'))
           from private.rule_pack_dry_run), array['no_engine - no engine yet'], 'the stub''s dry run as recorded');
select throws_ok($$update private.rule_pack_dry_run set outcome = 'completed'$$, '23514', null,
  'a dry run never changes: its outcome cannot be turned into completed');
select throws_ok($$delete from private.rule_pack_dry_run$$, '23514', null, 'nor is it deleted');
select throws_ok($$insert into private.rule_pack_dry_run (organization_id, version_id, outcome, engine_version, report)
                   values ('00000000-0000-0000-0000-0000000050aa', '50500000-0000-0000-0000-000000000001',
                           'completed', 'engine-1', '{"files": 1}')$$,
  '23514', null, 'a completed dry run carries the report design §7.7.3 names');

-- The completed dry runs the engine will record (written here by the table owner: no API role can, in this slice)
insert into private.rule_pack_dry_run (id, organization_id, version_id, outcome, engine_version, report) values
  ('50520000-0000-0000-0000-0000000000a1', '00000000-0000-0000-0000-0000000050aa',
   '50500000-0000-0000-0000-000000000001', 'completed', 'engine-1',
   '{"files": 2, "files_changed": 1, "delta_per_family": {"interest": 1250}, "restatements_for_review": 0,
     "blocked_files": 0}'),
  ('50520000-0000-0000-0000-0000000000a2', '00000000-0000-0000-0000-0000000050aa',
   '50500000-0000-0000-0000-000000000002', 'completed', 'engine-1',
   '{"files": 2, "files_changed": 0, "delta_per_family": {}, "restatements_for_review": 0, "blocked_files": 0}'),
  ('50520000-0000-0000-0000-0000000000b1', '00000000-0000-0000-0000-0000000050bb',
   '50500000-0000-0000-0000-000000000001', 'completed', 'engine-1',
   '{"files": 0, "files_changed": 0, "delta_per_family": {}, "restatements_for_review": 0, "blocked_files": 0}'),
  ('50520000-0000-0000-0000-0000000000b2', '00000000-0000-0000-0000-0000000050bb',
   '50500000-0000-0000-0000-000000000002', 'completed', 'engine-1',
   '{"files": 0, "files_changed": 0, "delta_per_family": {}, "restatements_for_review": 0, "blocked_files": 0}');
create temp table stub_dry_run as select id from private.rule_pack_dry_run where outcome = 'no_engine';
grant select on stub_dry_run to authenticated;

-- Activation: who, which version, which dry run -----------------------------------------------------------------
set local role authenticated;
select pg_temp.as_user('50000000-0000-0000-0000-000000000002', 'aal2');
select throws_ok($$select public.activate_rule_pack_version('act-ops-0001', '00000000-0000-0000-0000-0000000050aa',
                    'b2b_invoice.commercial_b2b', '50500000-0000-0000-0000-000000000001',
                    '50520000-0000-0000-0000-0000000000a1', 'mise en service')$$,
  '42501', 'not allowed', 'an ops manager cannot activate a pack');
select pg_temp.as_user('50000000-0000-0000-0000-000000000001', 'aal1');
select throws_ok($$select public.activate_rule_pack_version('act-aal1-001', '00000000-0000-0000-0000-0000000050aa',
                    'b2b_invoice.commercial_b2b', '50500000-0000-0000-0000-000000000001',
                    '50520000-0000-0000-0000-0000000000a1', 'mise en service')$$,
  '42501', 'not allowed', 'nor an admin below aal2');
select pg_temp.as_user('50000000-0000-0000-0000-000000000004', 'aal2');
select throws_ok($$select public.activate_rule_pack_version('act-client-01', '00000000-0000-0000-0000-0000000050a1',
                    'b2b_invoice.commercial_b2b', '50500000-0000-0000-0000-000000000001',
                    '50520000-0000-0000-0000-0000000000a1', 'mise en service')$$,
  '42501', 'not allowed', 'nor a client admin');
select pg_temp.as_user('50000000-0000-0000-0000-000000000003', 'aal2');
select throws_ok($$select public.activate_rule_pack_version('act-other-001', '00000000-0000-0000-0000-0000000050aa',
                    'b2b_invoice.commercial_b2b', '50500000-0000-0000-0000-000000000001',
                    '50520000-0000-0000-0000-0000000000a1', 'mise en service')$$,
  '42501', 'not allowed', 'nor another servicer''s admin, for servicer A');
select pg_temp.as_user('50000000-0000-0000-0000-000000000001', 'aal2');
select throws_ok($$select public.activate_rule_pack_version('act-a-000001', '00000000-0000-0000-0000-0000000050aa',
                    'b2b_invoice.commercial_b2b', '50500000-0000-0000-0000-000000000001', null, 'mise en service')$$,
  '23514', 'rule pack: a completed dry run of this version is required before activation (design §7.7.3)',
  'no activation without a dry run');
select throws_ok(format($$select public.activate_rule_pack_version('act-a-000002',
                    '00000000-0000-0000-0000-0000000050aa', 'b2b_invoice.commercial_b2b',
                    '50500000-0000-0000-0000-000000000001', %L, 'mise en service')$$,
                    (select id from stub_dry_run)),
  '23514', 'rule pack: a completed dry run of this version is required before activation; this dry run reports: no engine yet',
  'nor with the stub''s dry run: it reports no engine yet');
select throws_ok($$select public.activate_rule_pack_version('act-a-000003', '00000000-0000-0000-0000-0000000050aa',
                    'b2b_invoice.commercial_b2b', '50500000-0000-0000-0000-000000000001',
                    '50520000-0000-0000-0000-0000000000b1', 'mise en service')$$,
  '23514', 'rule pack: 50520000-0000-0000-0000-0000000000b1 is not a dry run of this version for this servicer',
  'nor with another servicer''s dry run');
select throws_ok($$select public.activate_rule_pack_version('act-a-000004', '00000000-0000-0000-0000-0000000050aa',
                    'b2b_invoice.commercial_b2b', '50500000-0000-0000-0000-000000000001',
                    '50520000-0000-0000-0000-0000000000a2', 'mise en service')$$,
  '23514', 'rule pack: 50520000-0000-0000-0000-0000000000a2 is not a dry run of this version for this servicer',
  'nor with the dry run of another version');
select throws_ok($$select public.activate_rule_pack_version('act-a-000005', '00000000-0000-0000-0000-0000000050aa',
                    'b2c_invoice.consumer_b2c', '50500000-0000-0000-0000-000000000001',
                    '50520000-0000-0000-0000-0000000000a1', 'mise en service')$$,
  '23514', 'rule pack: 50500000-0000-0000-0000-000000000001 is not a version of b2c_invoice.consumer_b2c (it is a version of b2b_invoice.commercial_b2b)',
  'a version is activated as its own pack''s, never another''s');
select throws_ok($$select public.activate_rule_pack_version('act-a-000006', '00000000-0000-0000-0000-0000000050aa',
                    'b2b_invoice.commercial_b2b', '50500000-0000-0000-0000-000000000002',
                    '50520000-0000-0000-0000-0000000000a2', 'mise en service')$$,
  '23514', 'rule pack: b2b_invoice.commercial_b2b 2019-04-26 r2 is not validated (public.rule_pack_validation: the founder''s golden cases)',
  'a version without the founder''s validation is not activated, even after a completed dry run');
select throws_ok($$select public.activate_rule_pack_version('act-a-000007', '00000000-0000-0000-0000-0000000050aa',
                    'b2b_invoice.commercial_b2b', '50500000-0000-0000-0000-000000000001',
                    '50520000-0000-0000-0000-0000000000a1', '  ')$$,
  '23514', 'a reason is required', 'an activation states its reason');
reset role;
select is((select count(*)::int from private.rule_pack_activation), 0, 'nothing activated so far (as the owner)');
set local role authenticated;
select pg_temp.as_user('50000000-0000-0000-0000-000000000001', 'aal2');
select is((select public.activate_rule_pack_version('act-a-000010', '00000000-0000-0000-0000-0000000050aa',
            'b2b_invoice.commercial_b2b', '50500000-0000-0000-0000-000000000001',
            '50520000-0000-0000-0000-0000000000a1', 'mise en service') ->> 'activated'), 'true',
  'validated and dry-run: activated for servicer A');
select is((select public.activate_rule_pack_version('act-a-000010', '00000000-0000-0000-0000-0000000050aa',
            'b2b_invoice.commercial_b2b', '50500000-0000-0000-0000-000000000001',
            '50520000-0000-0000-0000-0000000000a1', 'mise en service') ->> 'validation_id'),
  '50510000-0000-0000-0000-000000000001', 'a replay of the same request returns the same result');
select throws_ok($$select public.activate_rule_pack_version('act-a-000010', '00000000-0000-0000-0000-0000000050aa',
                    'b2b_invoice.commercial_b2b', '50500000-0000-0000-0000-000000000001',
                    '50520000-0000-0000-0000-0000000000a1', 'autre motif')$$,
  '22023', 'idempotency key act-a-000010 was used for a different request', 'a key reused for another request');
select throws_ok($$select public.activate_rule_pack_version('act-a-000011', '00000000-0000-0000-0000-0000000050aa',
                    'b2b_invoice.commercial_b2b', '50500000-0000-0000-0000-000000000001',
                    '50520000-0000-0000-0000-0000000000a1', 'encore')$$,
  '23514', 'rule pack: b2b_invoice.commercial_b2b 2019-04-26 r1 is already active for this servicer',
  'a version is activated once per servicer');
reset role;
select is((select array_agg(organization_id::text || ' ' || version_id::text || ' ' || dry_run_id::text || ' '
                            || activated_by::text || ' ' || reason)
           from private.rule_pack_activation),
  array['00000000-0000-0000-0000-0000000050aa 50500000-0000-0000-0000-000000000001 '
        '50520000-0000-0000-0000-0000000000a1 50000000-0000-0000-0000-000000000001 mise en service'],
  'one activation row: the servicer, the version, the dry run, the admin, the reason');
insert into public.rule_pack_validation (id, version_id, golden_set_sha256, cases, validated_by, validated_on)
values ('50510000-0000-0000-0000-000000000002', '50500000-0000-0000-0000-000000000002', repeat('b', 64), 3,
        'Le fondateur', '2026-12-02');
set local role authenticated;
select pg_temp.as_user('50000000-0000-0000-0000-000000000003', 'aal2');
select is((select public.activate_rule_pack_version('act-b-000001', '00000000-0000-0000-0000-0000000050bb',
            'b2b_invoice.commercial_b2b', '50500000-0000-0000-0000-000000000002',
            '50520000-0000-0000-0000-0000000000b2', 'révision 2') ->> 'activated'), 'true',
  'servicer B activates r2 on its own, after its own dry run');
select throws_ok($$select public.activate_rule_pack_version('act-b-000002', '00000000-0000-0000-0000-0000000050bb',
                    'b2b_invoice.commercial_b2b', '50500000-0000-0000-0000-000000000001',
                    '50520000-0000-0000-0000-0000000000b1', 'retour à r1')$$,
  '23514', 'rule pack: a later revision of b2b_invoice.commercial_b2b 2019-04-26 is active for this servicer',
  'an earlier revision is not activated over a later one');
reset role;
select is((select array_agg(organization_id::text || ' r' || v.revision order by organization_id)
           from private.rule_pack_activation a join private.rule_pack_version v on v.id = a.version_id),
  array['00000000-0000-0000-0000-0000000050aa r1', '00000000-0000-0000-0000-0000000050bb r2'],
  'activation is per servicer: A runs r1, B runs r2, neither changed the other');
select throws_ok($$update private.rule_pack_activation set reason = 'x'$$, '23514', null,
  'an activation never changes');
select throws_ok($$delete from private.rule_pack_activation$$, '23514', null, 'nor is deleted');
select throws_ok(format($$insert into private.rule_pack_activation (organization_id, version_id, dry_run_id,
                    validation_id, activated_by, reason)
                  values ('00000000-0000-0000-0000-0000000050aa', '50500000-0000-0000-0000-000000000002', %L,
                          '50510000-0000-0000-0000-000000000002', '50000000-0000-0000-0000-000000000001', 'x')$$,
                  (select id from stub_dry_run)),
  '23514', null, 'the activation row itself refuses a dry run that did not complete (even the table owner)');
select throws_ok($$insert into private.rule_pack_activation (organization_id, version_id, dry_run_id, validation_id,
                    activated_by, reason)
                  values ('00000000-0000-0000-0000-0000000050aa', '50500000-0000-0000-0000-000000000002',
                          '50520000-0000-0000-0000-0000000000a2', '50510000-0000-0000-0000-000000000001',
                          '50000000-0000-0000-0000-000000000001', 'x')$$,
  '23514', null, 'and a validation of another version');
-- The row's own guard, one attribute away from a valid row each time (version 3, validated here; even the table owner)
insert into public.rule_pack_validation (id, version_id, golden_set_sha256, cases, validated_by, validated_on)
values ('50510000-0000-0000-0000-000000000003', '50500000-0000-0000-0000-000000000003', repeat('c', 64), 2,
        'Le fondateur', '2026-12-03');
insert into private.rule_pack_dry_run (id, organization_id, version_id, outcome, engine_version, report) values
  ('50520000-0000-0000-0000-0000000000c1', '00000000-0000-0000-0000-0000000050aa',
   '50500000-0000-0000-0000-000000000003', 'no_engine', null, '{"message": "no engine yet"}'),
  ('50520000-0000-0000-0000-0000000000c2', '00000000-0000-0000-0000-0000000050bb',
   '50500000-0000-0000-0000-000000000003', 'completed', 'engine-1',
   '{"files": 0, "files_changed": 0, "delta_per_family": {}, "restatements_for_review": 0, "blocked_files": 0}'),
  ('50520000-0000-0000-0000-0000000000c3', '00000000-0000-0000-0000-0000000050aa',
   '50500000-0000-0000-0000-000000000003', 'completed', 'engine-1',
   '{"files": 1, "files_changed": 0, "delta_per_family": {}, "restatements_for_review": 0, "blocked_files": 0}');
create function pg_temp.activate_row(p_org uuid, p_version uuid, p_dry_run uuid, p_validation uuid) returns void
language sql as $$
  insert into private.rule_pack_activation (organization_id, version_id, dry_run_id, validation_id, activated_by, reason)
  values (p_org, p_version, p_dry_run, p_validation, '50000000-0000-0000-0000-000000000001', 'x');
$$;
select throws_ok($$select pg_temp.activate_row('00000000-0000-0000-0000-0000000050aa',
                    '50500000-0000-0000-0000-000000000003', '50520000-0000-0000-0000-0000000000c1',
                    '50510000-0000-0000-0000-000000000003')$$,
  '23514', 'rule pack activation: 50500000-0000-0000-0000-000000000003 rests on no completed dry run of this version for this servicer',
  'the row refuses this servicer''s dry run of this version that did not complete');
select throws_ok($$select pg_temp.activate_row('00000000-0000-0000-0000-0000000050aa',
                    '50500000-0000-0000-0000-000000000003', '50520000-0000-0000-0000-0000000000c2',
                    '50510000-0000-0000-0000-000000000003')$$,
  '23514', 'rule pack activation: 50500000-0000-0000-0000-000000000003 rests on no completed dry run of this version for this servicer',
  'another servicer''s completed dry run of this version');
select throws_ok($$select pg_temp.activate_row('00000000-0000-0000-0000-0000000050aa',
                    '50500000-0000-0000-0000-000000000003', '50520000-0000-0000-0000-0000000000a1',
                    '50510000-0000-0000-0000-000000000003')$$,
  '23514', 'rule pack activation: 50500000-0000-0000-0000-000000000003 rests on no completed dry run of this version for this servicer',
  'this servicer''s completed dry run of another version');
select throws_ok($$select pg_temp.activate_row('00000000-0000-0000-0000-0000000050bb',
                    '50500000-0000-0000-0000-000000000001', '50520000-0000-0000-0000-0000000000b1',
                    '50510000-0000-0000-0000-000000000001')$$,
  '23514', 'rule pack activation: a later revision of b2b_invoice.commercial_b2b 2019-04-26 is active for this servicer',
  'and an earlier revision while a later one is active for the servicer');
select lives_ok($$select pg_temp.activate_row('00000000-0000-0000-0000-0000000050aa',
                   '50500000-0000-0000-0000-000000000003', '50520000-0000-0000-0000-0000000000c3',
                   '50510000-0000-0000-0000-000000000003')$$,
  'the valid row those differ from is accepted');
select is((select array_agg(t.tgname::text || ' ' || t.tgenabled::text order by t.tgname)
           from pg_trigger t
           where t.tgrelid in ('private.rule_pack'::regclass, 'private.rule_pack_version'::regclass,
                               'public.rule_pack_validation'::regclass, 'private.rule_pack_dry_run'::regclass,
                               'private.rule_pack_activation'::regclass, 'public.account'::regclass)
             and (t.tgname like 'rule_pack%' or t.tgname like 'account_rule_pack_code%')),
  array['account_rule_pack_code_fixed A', 'account_rule_pack_code_on_confirm A', 'account_rule_pack_code_on_insert A',
        'rule_pack_activation_append_only A', 'rule_pack_activation_engine_summary_dirty A',
        'rule_pack_activation_guard A', 'rule_pack_append_only A', 'rule_pack_dry_run_append_only A',
        'rule_pack_validation_append_only A', 'rule_pack_validation_engine_summary_dirty A',
        'rule_pack_version_append_only A', 'rule_pack_version_engine_summary_dirty A', 'rule_pack_version_guard A',
        'rule_pack_version_stamp A'],  -- (M3b-1 review round 1: a version, its validation and its activation mark the
                                        -- pack's files for the summary)
  'every rule-pack and rule_pack_code trigger is ALWAYS (it fires under session_replication_role = replica too, '
  'which this role cannot set)');

-- account.rule_pack_code ------------------------------------------------------------------------------------------
select is((select count(*)::int from public.account
           where status <> 'staged' and rule_pack_code is distinct from claim_type_code || '.' || legal_regime), 0,
  'every workable account carries its pack code (the seeded ones included)');
select ok((select count(*) > 0 from public.account where status <> 'staged'), 'the seed has workable accounts');
insert into public.portfolio (id, organization_id, client_organization_id, name) values
  ('50530000-0000-0000-0000-000000000001', '00000000-0000-0000-0000-0000000050aa',
   '00000000-0000-0000-0000-0000000050a1', 'P');
insert into public.account (id, portfolio_id, claim_type_code, external_ref, legal_regime, status) values
  ('50540000-0000-0000-0000-000000000001', '50530000-0000-0000-0000-000000000001', 'b2b_invoice', 'F-1',
   'commercial_b2b', 'staged'),
  ('50540000-0000-0000-0000-000000000002', '50530000-0000-0000-0000-000000000001', 'consumer_instalment_loan', 'L-1',
   'consumer_credit_pre_ccd2', 'in_collection');
select is((select array_agg(coalesce(rule_pack_code, '-') order by external_ref) from public.account
           where portfolio_id = '50530000-0000-0000-0000-000000000001'),
  array['-', 'consumer_instalment_loan.consumer_credit_pre_ccd2'],
  'null while staged; set on an account inserted workable');
update public.account set status = 'awaiting_first_letter' where id = '50540000-0000-0000-0000-000000000001';
select is((select rule_pack_code from public.account where id = '50540000-0000-0000-0000-000000000001'),
  'b2b_invoice.commercial_b2b', 'set when the account leaves staged (confirmation)');
select is((select changed -> 'rule_pack_code' from private.change_log
           where table_name = 'public.account' and row_id = '50540000-0000-0000-0000-000000000001' and op = 'UPDATE'),
  '[null, "b2b_invoice.commercial_b2b"]'::jsonb, 'the change log records it');
select throws_ok($$update public.account set rule_pack_code = 'b2b_invoice.consumer_b2c'
                   where id = '50540000-0000-0000-0000-000000000001'$$,
  '23514', 'the rule pack code of an account never changes once set (its regime never changes, CCD-01)',
  'never recomputed: the code does not change');
select throws_ok($$update public.account set legal_regime = 'consumer_b2c'
                   where id = '50540000-0000-0000-0000-000000000001'$$,
  '23514', 'the rule pack code of an account never changes once set (its regime never changes, CCD-01)',
  'nor the regime it names');
select throws_ok($$update public.account set claim_type_code = 'b2c_invoice'
                   where id = '50540000-0000-0000-0000-000000000002'$$,
  '23514', 'the rule pack code of an account never changes once set (its regime never changes, CCD-01)',
  'nor the claim type');
select throws_ok($$update public.account set rule_pack_code = null where id = '50540000-0000-0000-0000-000000000002'$$,
  '23514', null, 'nor is it removed');
select lives_ok($$update public.account set status = 'in_collection' where id = '50540000-0000-0000-0000-000000000001'$$,
  'the account''s other columns still change');
select throws_ok($$insert into public.account (portfolio_id, claim_type_code, external_ref, legal_regime, status,
                    rule_pack_code) values ('50530000-0000-0000-0000-000000000001', 'b2b_invoice', 'F-2',
                    'commercial_b2b', 'in_collection', 'b2c_invoice.consumer_b2c')$$,
  '23514', null, 'a code given at insert names the account''s own claim type and regime');
insert into public.account (id, portfolio_id, claim_type_code, external_ref, legal_regime, status) values
  ('50540000-0000-0000-0000-000000000003', '50530000-0000-0000-0000-000000000001', 'b2b_invoice', 'F-3',
   'commercial_b2b', 'staged');
select lives_ok($$update public.account set claim_type_code = 'b2c_invoice', legal_regime = 'consumer_b2c'
                  where id = '50540000-0000-0000-0000-000000000003'$$,
  'while staged (no code yet), the claim type and regime may still be set');
-- the back-fill: as the migration ran it, on accounts confirmed before it (the guard and the invariant lifted inside
-- this rolled-back transaction to recreate them)
alter table public.account drop constraint account_rule_pack_code_workable;
alter table public.account disable trigger account_rule_pack_code_fixed;
update public.account set rule_pack_code = null where portfolio_id = '50530000-0000-0000-0000-000000000001';
alter table public.account enable always trigger account_rule_pack_code_fixed;
select is(private.backfill_account_rule_pack_codes(), 2, 'the back-fill sets the code of every workable account lacking one');
select is((select array_agg(rule_pack_code order by external_ref) from public.account
           where portfolio_id = '50530000-0000-0000-0000-000000000001' and status <> 'staged'),
  array['b2b_invoice.commercial_b2b', 'consumer_instalment_loan.consumer_credit_pre_ccd2'],
  'from its claim type and regime');
select is(private.backfill_account_rule_pack_codes(), 0, 'run again, it changes nothing');

select * from finish();
rollback;
