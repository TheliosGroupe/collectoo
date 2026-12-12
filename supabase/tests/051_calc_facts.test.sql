-- M3a-3 (ROADMAP M3-04's data): the facts per file the engine will read, their commands, and holds tied to their
-- legal dates. Design docs/design/m3-calculation.md §5.2, §5.4, §2.2 #11, §16 R11, §14.4; plan
-- docs/design/m3a-3-plan.md §1–§3; ADR-0015 « Facts and ledger vocabulary ».
-- * account_event, contract_terms, creditor_terms, claim_policy, enforceable_title, schedule_line: RLS and isolation
--   per role, no API write, append-only (ALWAYS), the change log, tenant columns from the file;
-- * the commands: staff at aal2, idempotent (key + request hash), compare and set, evidence required;
-- * events: details per kind, voids, the acceleration's notice; terms-1; the claim policy prospective, a waiver from
--   origin only lowering; party.public_body;
-- * holds ↔ events: a surendettement or collective-proceeding hold with its legal date writes its event; without it,
--   or recorded before this slice, the file is blocked (« date légale à saisir ») until ops give the date.
-- Review round 1: each guard's refusal on its own (another file's or tenant's evidence, scope, supersede, hold, void;
-- each command's roles), portfolio-scoped policies and CGV read through the portfolio, the grants restated.
begin;
select plan(128);

create function pg_temp.as_user(p_user text, p_aal text default 'aal2') returns void language sql as $$
  select set_config('request.jwt.claims',
    json_build_object('sub', '51000000-0000-0000-0000-0000000000' || p_user, 'role', 'authenticated',
                      'aal', p_aal)::text, true);
$$;
create function pg_temp.err(p_sql text) returns text language plpgsql as $$
begin
  execute p_sql;
  return 'ok';
exception when others then
  return sqlstate || ' ' || sqlerrm;
end $$;
create function pg_temp.err_as(p_user text, p_sql text) returns text language plpgsql as $$
begin
  perform pg_temp.as_user(p_user);
  return pg_temp.err(p_sql);
end $$;
-- the same call as a collector of the servicer and as another servicer's admin (each at aal2)
create function pg_temp.not_theirs(p_sql text) returns text language sql as $$
  select pg_temp.err_as('03', p_sql) || ' | ' || pg_temp.err_as('06', p_sql);
$$;
-- today as the guards read it (private.paris_today(): the Paris day, not current_date's UTC one, which is the day
-- before from 22:00 or 23:00 UTC)
create function pg_temp.today() returns date language sql stable as $$
  select (now() at time zone 'Europe/Paris')::date;
$$;
grant execute on all functions in schema pg_temp to authenticated, anon;

-- Fixtures: servicer A (clients A1, A2), servicer B (client B1); P1, P2 of A, PB of B -----------------------------
insert into public.organization (id, kind, legal_name) values
  ('00000000-0000-0000-0000-0000000051aa', 'servicer', 'Cabinet A'),
  ('00000000-0000-0000-0000-0000000051bb', 'servicer', 'Cabinet B');
insert into public.organization (id, kind, servicer_organization_id, legal_name) values
  ('00000000-0000-0000-0000-0000000051a1', 'creditor_client', '00000000-0000-0000-0000-0000000051aa', 'Client A1'),
  ('00000000-0000-0000-0000-0000000051a2', 'creditor_client', '00000000-0000-0000-0000-0000000051aa', 'Client A2'),
  ('00000000-0000-0000-0000-0000000051b1', 'creditor_client', '00000000-0000-0000-0000-0000000051bb', 'Client B1');
insert into auth.users (id, email, aud, role)
select ('51000000-0000-0000-0000-0000000000' || n)::uuid, 'u' || n || '@facts.test', 'authenticated', 'authenticated'
from unnest(array['01', '02', '03', '04', '05', '06', '07']) n;
insert into public.membership (user_id, organization_id, role) values
  ('51000000-0000-0000-0000-000000000001', '00000000-0000-0000-0000-0000000051aa', 'admin'),
  ('51000000-0000-0000-0000-000000000002', '00000000-0000-0000-0000-0000000051aa', 'ops_manager'),
  ('51000000-0000-0000-0000-000000000003', '00000000-0000-0000-0000-0000000051aa', 'collector'),
  ('51000000-0000-0000-0000-000000000004', '00000000-0000-0000-0000-0000000051a1', 'client_admin'),
  ('51000000-0000-0000-0000-000000000005', '00000000-0000-0000-0000-0000000051a2', 'client_admin'),
  ('51000000-0000-0000-0000-000000000006', '00000000-0000-0000-0000-0000000051bb', 'admin'),
  ('51000000-0000-0000-0000-000000000007', '00000000-0000-0000-0000-0000000051b1', 'client_admin');
insert into public.mandate (id, organization_id, client_organization_id, reference, mandate_type, signed_on) values
  ('51300000-0000-0000-0000-0000000000a1', '00000000-0000-0000-0000-0000000051aa', '00000000-0000-0000-0000-0000000051a1',
   'MAND-A1', 'mandate_amicable', '2026-01-15');
insert into public.portfolio (id, organization_id, client_organization_id, name, mandate_id) values
  ('51200000-0000-0000-0000-0000000000a1', '00000000-0000-0000-0000-0000000051aa', '00000000-0000-0000-0000-0000000051a1',
   'P1', '51300000-0000-0000-0000-0000000000a1'),
  ('51200000-0000-0000-0000-0000000000a2', '00000000-0000-0000-0000-0000000051aa', '00000000-0000-0000-0000-0000000051a2',
   'P2', null),
  ('51200000-0000-0000-0000-0000000000b1', '00000000-0000-0000-0000-0000000051bb', '00000000-0000-0000-0000-0000000051b1',
   'PB', null);
insert into public.portfolio_access (user_id, portfolio_id) values  -- the collector works P1 only
  ('51000000-0000-0000-0000-000000000003', '51200000-0000-0000-0000-0000000000a1');
create function pg_temp.f(p_n text) returns uuid language sql as $$
  select ('51a10000-0000-0000-0000-0000000000' || p_n)::uuid;
$$;
create function pg_temp.doc(p_n text) returns uuid language sql as $$
  select ('51d10000-0000-0000-0000-0000000000' || p_n)::uuid;
$$;
insert into public.account (id, organization_id, client_organization_id, portfolio_id, claim_type_code, external_ref,
                            legal_regime, status)
select pg_temp.f(n), p.organization_id, p.client_organization_id, p.id, c, 'F-' || n, r, s
from (values ('01', '51200000-0000-0000-0000-0000000000a1', 'b2b_invoice', 'commercial_b2b', 'in_collection'),
             ('02', '51200000-0000-0000-0000-0000000000a1', 'consumer_instalment_loan', 'consumer_credit_pre_ccd2',
              'in_collection'),
             ('03', '51200000-0000-0000-0000-0000000000a2', 'b2b_invoice', 'commercial_b2b', 'in_collection'),
             ('04', '51200000-0000-0000-0000-0000000000b1', 'b2b_invoice', 'commercial_b2b', 'in_collection'),
             ('05', '51200000-0000-0000-0000-0000000000a1', 'b2b_invoice', 'commercial_b2b', 'staged'),
             ('06', '51200000-0000-0000-0000-0000000000a1', 'b2c_invoice', 'consumer_b2c', 'in_collection'),
             ('07', '51200000-0000-0000-0000-0000000000a1', 'b2b_invoice', 'commercial_b2b', 'in_collection'))
       v (n, pid, c, r, s)
join public.portfolio p on p.id = v.pid::uuid;
insert into public.claim_item (id, account_id, kind, ref, due_date, original_minor)
select ('51c10000-0000-0000-0000-0000000000' || n)::uuid, pg_temp.f(n), 'invoice', 'I-' || n, '2026-08-01', 10000
from unnest(array['01', '02', '03', '04', '06', '07']) n;
insert into public.party (id, organization_id, client_organization_id, kind, display_name) values
  ('51b10000-0000-0000-0000-000000000001', '00000000-0000-0000-0000-0000000051aa', '00000000-0000-0000-0000-0000000051a1',
   'legal_entity', 'Mairie de Test');
-- evidence: a document per file, the client's mandate documents, another client's document
insert into public.document (id, organization_id, client_organization_id, account_id, kind, storage_path, sha256,
                             mime_type)
select pg_temp.doc(n), a.organization_id, a.client_organization_id, a.id, 'evidence', 'test/facts-' || n || '.pdf',
       repeat('a', 64), 'application/pdf'
from unnest(array['01', '02', '03', '04', '06', '07']) n join public.account a on a.id = pg_temp.f(n);
insert into public.document (id, organization_id, client_organization_id, kind, storage_path, sha256, mime_type) values
  ('51d20000-0000-0000-0000-0000000000a1', '00000000-0000-0000-0000-0000000051aa', '00000000-0000-0000-0000-0000000051a1',
   'mandate_document', 'client/a1/mandat.pdf', repeat('b', 64), 'application/pdf'),
  ('51d20000-0000-0000-0000-0000000000a2', '00000000-0000-0000-0000-0000000051aa', '00000000-0000-0000-0000-0000000051a2',
   'mandate_document', 'client/a2/mandat.pdf', repeat('c', 64), 'application/pdf'),
  ('51d20000-0000-0000-0000-0000000000a3', '00000000-0000-0000-0000-0000000051aa', '00000000-0000-0000-0000-0000000051a1',
   'payout_rib', 'client/a1/rib.pdf', repeat('d', 64), 'application/pdf'),
  ('51d20000-0000-0000-0000-0000000000b1', '00000000-0000-0000-0000-0000000051bb', '00000000-0000-0000-0000-0000000051b1',
   'mandate_document', 'client/b1/mandat.pdf', repeat('f', 64), 'application/pdf');

-- Catalogue ------------------------------------------------------------------------------------------------------
select ok((select bool_and(c.relrowsecurity) from pg_class c join pg_namespace n on n.oid = c.relnamespace
           where n.nspname = 'public' and c.relname in ('account_event', 'contract_terms', 'creditor_terms',
                                                        'claim_policy', 'enforceable_title', 'schedule_line')),
  'RLS on every fact table');
select is((select array_agg(r || ' ' || t || ' ' || p order by r, t, p)
           from unnest(array['anon', 'authenticated', 'service_role']) r
           cross join unnest(array['public.account_event', 'public.contract_terms', 'public.creditor_terms',
                                   'public.claim_policy', 'public.enforceable_title', 'public.schedule_line',
                                   'private.engine_state']) t
           cross join unnest(array['INSERT', 'UPDATE', 'DELETE', 'TRUNCATE']) p
           where has_table_privilege(r, t, p)), null,
  'no API role writes a fact or the engine state: the commands and the confirmation job are definer functions');
select is((select array_agg(r || ' ' || p order by r, p)
           from unnest(array['anon', 'authenticated', 'service_role']) r
           cross join unnest(array['SELECT']) p
           where has_table_privilege(r, 'private.engine_state', p)),
  array['service_role SELECT'], 'the engine state is the worker''s (read)');
select is((select array_agg(c.relname::text || ' ' || t.tgname order by c.relname, t.tgname)
           from pg_trigger t join pg_class c on c.oid = t.tgrelid join pg_namespace n on n.oid = c.relnamespace
           where n.nspname = 'public' and c.relname in ('account_event', 'contract_terms', 'creditor_terms',
                                                        'claim_policy', 'enforceable_title', 'schedule_line')
             and not t.tgisinternal and t.tgenabled <> 'A' and t.tgname not like '%change_log'), null,
  'their guards fire ALWAYS');
select is((select count(*)::int from pg_trigger t join pg_class c on c.oid = t.tgrelid
           where c.relname in ('account_event', 'contract_terms', 'creditor_terms', 'claim_policy', 'enforceable_title',
                               'schedule_line') and t.tgname like '%change_log'), 6,
  'each fact table writes the change log');
select is((select array_agg(p.proname::text order by p.proname) from pg_proc p join pg_namespace n on n.oid = p.pronamespace
           where n.nspname = 'public'
             and p.proname in ('record_account_event', 'void_account_event', 'record_hold_legal_date',
                               'record_contract_terms', 'record_creditor_terms', 'set_claim_policy',
                               'record_enforceable_title', 'set_party_public_body', 'place_account_hold')
             and has_function_privilege('authenticated', p.oid, 'execute')
             and not has_function_privilege('anon', p.oid, 'execute')),
  array['place_account_hold', 'record_account_event', 'record_contract_terms', 'record_creditor_terms',
        'record_enforceable_title', 'record_hold_legal_date', 'set_claim_policy', 'set_party_public_body',
        'void_account_event'],
  'the commands are for signed-in users (checked inside), never anon');
select ok(not has_function_privilege('service_role',
            'public.place_account_hold(text, uuid, text, text, uuid, text, date, jsonb)', 'execute'),
  'place_account_hold keeps its grants: authenticated only (review round 1)');
select ok(not has_function_privilege('service_role', 'private.contract_terms_ok(jsonb)', 'execute')
          and not has_function_privilege('service_role', 'private.account_event_details_ok(text, jsonb, date)', 'execute')
          and not has_function_privilege('authenticated', 'private.contract_terms_ok(jsonb)', 'execute'),
  'the schema checks are no API role''s to run (the tables and the commands run them)');

-- Events: the command ------------------------------------------------------------------------------------------
create function pg_temp.notice(p_key text, p_file text, p_received date, p_expected uuid default null,
                               p_doc uuid default null) returns uuid language sql as $$
  select public.record_account_event(p_key, pg_temp.f(p_file), 'formal_notice', p_received,
    jsonb_build_object('sent_on', (p_received - 3)::text, 'received_on', p_received::text, 'method', 'lrar',
                       'regularisation_days', 15),
    coalesce(p_doc, pg_temp.doc(p_file)), 'mise en demeure reçue', p_expected);
$$;
select pg_temp.as_user('02');
select lives_ok($$select pg_temp.notice('ev-key-00001', '01', '2026-10-01')$$,
  'an ops manager at aal2 records a mise en demeure with its evidence');
select is((select row(e.organization_id, e.client_organization_id, e.portfolio_id, e.recorded_by, e.source)::text
           from public.account_event e where e.account_id = pg_temp.f('01')),
  row('00000000-0000-0000-0000-0000000051aa'::uuid, '00000000-0000-0000-0000-0000000051a1'::uuid,
      '51200000-0000-0000-0000-0000000000a1'::uuid, '51000000-0000-0000-0000-000000000002'::uuid, 'ops'::text)::text,
  'its tenant columns come from the file, its author from the session, its source is ops');
select is(pg_temp.notice('ev-key-00001', '01', '2026-10-01'),
  (select id from public.account_event where account_id = pg_temp.f('01')), 'a replay returns the same event');
select is((select count(*)::int from public.account_event where account_id = pg_temp.f('01')), 1, '… and writes nothing');
select matches(pg_temp.err($$select pg_temp.notice('ev-key-00001', '01', '2026-10-02')$$), '^22023 ',
  'the same key for another request is refused');
select matches(pg_temp.err($$select pg_temp.notice('ev-key-00002', '01', '2026-10-02')$$), '^23514 .*(stale|changed)',
  'compare and set: an event recorded since the page was read is refused');
select lives_ok($$select pg_temp.notice('ev-key-00003', '01', '2026-10-02',
    (select id from public.account_event where account_id = pg_temp.f('01')))$$,
  'with the latest event shown, the second notice is recorded');
select is((select count(*)::int from private.change_log where table_name = 'public.account_event'
           and row_id in (select id::text from public.account_event where account_id = pg_temp.f('01'))), 2,
  'each event is in the change log');
select pg_temp.as_user('02', 'aal1');
select matches(pg_temp.err($$select pg_temp.notice('ev-key-00004', '02', '2026-10-01')$$), '^42501 ',
  'staff at aal1 cannot record a fact');
select pg_temp.as_user('03');
select matches(pg_temp.err($$select pg_temp.notice('ev-key-00005', '02', '2026-10-01')$$), '^42501 ',
  'nor a collector');
select pg_temp.as_user('04');
select matches(pg_temp.err($$select pg_temp.notice('ev-key-00006', '02', '2026-10-01')$$), '^42501 ',
  'nor the client');
select pg_temp.as_user('06');
select matches(pg_temp.err($$select pg_temp.notice('ev-key-00007', '02', '2026-10-01')$$), '^42501 ',
  'nor another servicer''s admin');
select pg_temp.as_user('02');
select matches(pg_temp.err($$select public.record_account_event('ev-key-00008', pg_temp.f('02'), 'formal_notice',
    '2026-10-01', '{"sent_on": "2026-09-28", "received_on": "2026-10-01", "method": "lrar"}', null, 'x', null)$$),
  '^23514 .*evidence', 'evidence is required');
select matches(pg_temp.err($$select pg_temp.notice('ev-key-00009', '02', '2026-10-01', null, pg_temp.doc('03'))$$),
  '^23514 .*evidence', 'and it is a document of the file''s client and file');
select matches(pg_temp.err($$select pg_temp.notice('ev-key-00020', '02', '2026-10-01', null, pg_temp.doc('07'))$$),
  '^23514 .*evidence', 'never another file''s document of the same client');
select matches(pg_temp.err($$select pg_temp.notice('ev-key-00021', '02', '2026-10-01', null,
    '51d20000-0000-0000-0000-0000000000b1')$$),
  '^23514 .*evidence', 'nor another servicer''s client document');
select matches(pg_temp.err($$select pg_temp.notice('ev-key-00022', '02', '2026-10-01', null,
    '51d20000-0000-0000-0000-0000000000a2')$$),
  '^23514 .*evidence', 'nor another client''s document');
select matches(pg_temp.err($$select pg_temp.notice('ev-key-00010', '02', (pg_temp.today() + 10))$$), '^23514 .*future',
  'a fact is never dated in the future');
select matches(pg_temp.err($$select public.record_account_event('ev-key-00011', pg_temp.f('02'), 'formal_notice',
    '2026-10-01', '{"sent_on": "2026-09-28", "received_on": "2026-10-01", "method": "lrar", "rate": "8"}',
    pg_temp.doc('02'), 'x', null)$$),
  '^23514 .*details', 'a key outside the kind''s schema is refused');
select matches(pg_temp.err($$select public.record_account_event('ev-key-00012', pg_temp.f('02'), 'formal_notice',
    '2026-09-27', '{"sent_on": "2026-09-28", "received_on": "2026-09-27", "method": "lrar"}', pg_temp.doc('02'),
    'x', null)$$),
  '^23514 .*details', 'a notice received before it was sent is refused');
select matches(pg_temp.err($$select public.record_account_event('ev-key-00013', pg_temp.f('02'), 'formal_notice',
    '2026-09-28', '{"sent_on": "2026-09-28", "received_on": "2026-10-01", "method": "lrar"}', pg_temp.doc('02'),
    'x', null)$$),
  '^23514 ', 'a notice''s legal date is its receipt when known (1231-6)');
select matches(pg_temp.err($$select public.record_account_event('ev-key-00014', pg_temp.f('02'),
    'surendettement_admissible', '2026-10-01', '{}', pg_temp.doc('02'), 'x', null)$$),
  '^23514 .*hold', 'an admissibility comes with its hold (place_account_hold), never alone');
select matches(pg_temp.err($$select public.record_account_event('ev-key-00015', pg_temp.f('05'), 'judgment',
    '2026-10-01', '{"court": "TJ Paris", "case_ref": "26/1"}', pg_temp.doc('01'), 'x', null)$$),
  '^23514 ', 'a staged file takes no fact');
-- the acceleration names an earlier notice of its own file (Cass. 1re civ. 3 juin 2015)
select lives_ok($$select pg_temp.notice('ev-key-00016', '02', '2026-10-01')$$, 'a notice on the loan');
select matches(pg_temp.err($$select public.record_account_event('ev-key-00017', pg_temp.f('02'), 'acceleration',
    '2026-10-20', jsonb_build_object('notice_event_id', (select id from public.account_event
                                                        where account_id = pg_temp.f('01') limit 1)),
    pg_temp.doc('02'), 'déchéance', (select id from public.account_event where account_id = pg_temp.f('02')))$$),
  '^23514 .*notice', 'an acceleration cannot name another file''s notice');
select matches(pg_temp.err($$select public.record_account_event('ev-key-00018', pg_temp.f('02'), 'acceleration',
    '2026-09-30', jsonb_build_object('notice_event_id', (select id from public.account_event
                                                        where account_id = pg_temp.f('02'))),
    pg_temp.doc('02'), 'déchéance', (select id from public.account_event where account_id = pg_temp.f('02')))$$),
  '^23514 déchéance du terme : la mise en demeure choisie est postérieure à la déchéance',
  'nor a notice dated after it (M3b-3: its own French message)');
select lives_ok($$select public.record_account_event('ev-key-00019', pg_temp.f('02'), 'acceleration',
    '2026-10-20', jsonb_build_object('notice_event_id', (select id from public.account_event
                                                        where account_id = pg_temp.f('02'))),
    pg_temp.doc('02'), 'déchéance', (select id from public.account_event where account_id = pg_temp.f('02')))$$,
  'an acceleration after its notice is recorded');
-- voids
select lives_ok($$select public.void_account_event('void-key-0001',
    (select id from public.account_event where account_id = pg_temp.f('01') order by recorded_at, id limit 1),
    'saisie en double')$$, 'a fact is corrected by a voiding event');
select is((select count(*)::int from public.account_event where account_id = pg_temp.f('01')
           and voids_event_id is not null), 1, 'the void is an event of its own; the fact stays');
select matches(pg_temp.err($$select public.void_account_event('void-key-0002',
    (select voids_event_id from public.account_event where account_id = pg_temp.f('01') and voids_event_id is not null),
    'encore')$$), '^23514 ', 'a fact is voided once');
select matches(pg_temp.err($$select public.void_account_event('void-key-0003',
    (select id from public.account_event where account_id = pg_temp.f('01') and voids_event_id is not null),
    'annuler l''annulation')$$), '^23514 ', 'a void is never voided');
select matches(pg_temp.err($$select public.void_account_event('void-key-0004',
    (select id from public.account_event where account_id = pg_temp.f('02') and kind = 'acceleration'), ' ')$$),
  '^23514 .*reason', 'a void needs a reason');
select is(pg_temp.not_theirs($$select public.void_account_event('void-key-0005',
    (select id from public.account_event where account_id = pg_temp.f('02') and kind = 'acceleration'), 'x')$$),
  '42501 not allowed | 42501 not allowed', 'a void is not a collector''s, nor another servicer''s');
-- the event guard on its own, rows written as a definer function would write them (each refused, so rolled back)
select pg_temp.as_user('02');
select matches(pg_temp.err($$insert into public.account_event (account_id, kind, event_date, details, source, voids_event_id,
                                reason)
    select pg_temp.f('02'), kind, event_date, '{}', 'ops', id, 'x' from public.account_event
    where account_id = pg_temp.f('01') and voids_event_id is null limit 1$$),
  '^23514 .*same file', 'a void names a fact of its own file');
select matches(pg_temp.err($$insert into public.account_event (account_id, kind, event_date, details, source, voids_event_id,
                                reason)
    select account_id, kind, event_date, '{}', 'ops', id, 'x' from public.account_event
    where account_id = pg_temp.f('01') and voids_event_id is not null$$),
  '^23514 .*never a void', 'and never a void');
select matches(pg_temp.err($$insert into public.account_event (account_id, kind, event_date, details, evidence_document_id,
                                source, reason)
    values (pg_temp.f('02'), 'judgment', pg_temp.today() + 1, '{"court": "TJ", "case_ref": "9"}', pg_temp.doc('02'), 'ops',
            'x')$$),
  '^23514 .*future', 'a fact is never dated in the future, however written');
select matches(pg_temp.err($$
    insert into public.account_event (id, account_id, kind, event_date, details, evidence_document_id, source, reason)
    values ('51e10000-0000-0000-0000-000000000001', pg_temp.f('07'), 'formal_notice', '2026-10-01',
            '{"sent_on": "2026-09-28", "received_on": "2026-10-01", "method": "lrar"}', pg_temp.doc('07'), 'ops', 'x');
    insert into public.account_event (account_id, kind, event_date, details, source, voids_event_id, reason)
    values (pg_temp.f('07'), 'formal_notice', '2026-10-01', '{}', 'ops', '51e10000-0000-0000-0000-000000000001', 'erreur');
    insert into public.account_event (account_id, kind, event_date, details, evidence_document_id, source, reason)
    values (pg_temp.f('07'), 'acceleration', '2026-10-20', '{"notice_event_id": "51e10000-0000-0000-0000-000000000001"}',
            pg_temp.doc('07'), 'ops', 'x')$$),
  '^23514 .*notice', 'an acceleration never names a voided notice');
select matches(pg_temp.err($$insert into public.account_event (account_id, kind, event_date, details, evidence_document_id,
                                source, reason)
    values (pg_temp.f('05'), 'judgment', '2026-10-01', '{"court": "TJ", "case_ref": "9"}',
            '51d20000-0000-0000-0000-0000000000a1', 'ops', 'x')$$),
  '^23514 .*not confirmed', 'a staged file takes no fact, whatever its evidence');

-- Append-only, for every fact table --------------------------------------------------------------------------------
reset role;
select throws_ok($$update public.account_event set reason = 'x'$$, '23514', null, 'an event is never updated');
select throws_ok($$delete from public.account_event$$, '23514', null, 'nor deleted');
select throws_ok($$truncate public.account_event cascade$$, '23514', null, 'nor truncated');

-- Contract terms ---------------------------------------------------------------------------------------------------
select pg_temp.as_user('02');
select lives_ok($$select public.record_contract_terms('ct-key-0001', pg_temp.f('02'), null,
    '{"contract_rate_percent": "5.9", "rate_type": "fixed", "day_count": "ACT/ACT_CALENDAR",
      "statutory_indemnity_clause": true, "seller_included": ["statutory_indemnity"]}', pg_temp.doc('02'), null,
    'contrat de prêt')$$, 'contract terms with their evidence (terms-1)');
select matches(pg_temp.err($$select public.record_contract_terms('ct-key-0002', pg_temp.f('01'), null,
    '{"contract_rate_percent": 5.9}', pg_temp.doc('01'), null, 'x')$$), '^23514 .*terms',
  'a rate written as a number (a float to a reader) is refused');
select matches(pg_temp.err($$select public.record_contract_terms('ct-key-0003', pg_temp.f('01'), null,
    '{"late_rate_percent": "12", "late_margin_pp": "3"}', pg_temp.doc('01'), null, 'x')$$), '^23514 .*terms',
  'a late rate or a late margin, not both');
select matches(pg_temp.err($$select public.record_contract_terms('ct-key-0004', pg_temp.f('01'), null,
    '{"seller_included": ["recovery_fee"]}', pg_temp.doc('01'), null, 'x')$$), '^23514 .*terms',
  'a seller-included amount is one the engine could charge, never a recovery fee');
select matches(pg_temp.err($$select public.record_contract_terms('ct-key-0005', pg_temp.f('02'), null,
    '{"contract_rate_percent": "6.1"}', pg_temp.doc('02'), null, 'correction')$$), '^23514 .*(current|stale)',
  'the file has terms: a new row supersedes them (compare and set)');
select lives_ok($$select public.record_contract_terms('ct-key-0006', pg_temp.f('02'), null,
    '{"contract_rate_percent": "6.1", "rate_type": "fixed"}', pg_temp.doc('02'),
    (select id from public.contract_terms where account_id = pg_temp.f('02')), 'taux corrigé')$$,
  'a correction supersedes the current terms, with a reason');
select matches(pg_temp.err($$select public.record_contract_terms('ct-key-0007', pg_temp.f('02'), null,
    '{"contract_rate_percent": "6.2"}', pg_temp.doc('02'),
    (select id from public.contract_terms where account_id = pg_temp.f('02') and supersedes_id is null),
    'encore')$$), '^23514 ', 'a superseded row is never superseded again');
select matches(pg_temp.err($$insert into public.contract_terms (account_id, terms, evidence_document_id, source,
                                supersedes_id, reason)
    select pg_temp.f('01'), '{"contract_rate_percent": "4"}', pg_temp.doc('01'), 'ops', t.id, 'x'
    from public.contract_terms t where t.account_id = pg_temp.f('02') and not private.contract_terms_superseded(t.id)$$),
  '^23514 .*same file', 'a correction supersedes terms of its own file');
select is(pg_temp.not_theirs($$select public.record_contract_terms('ct-key-0008', pg_temp.f('01'), null,
    '{"contract_rate_percent": "4"}', pg_temp.doc('01'), null, 'x')$$),
  '42501 not allowed | 42501 not allowed', 'contract terms are not a collector''s, nor another servicer''s');
select pg_temp.as_user('02');

-- Creditor terms (the client's CGV) ----------------------------------------------------------------------------------
select matches(pg_temp.err($$select public.record_creditor_terms('cr-key-0001', '00000000-0000-0000-0000-0000000051a1',
    null, '2026-01-01', 'cgv_rate', '10', '51d20000-0000-0000-0000-0000000000a1', null, 'CGV 2026')$$), '^42501 ',
  'the client''s CGV are an admin''s to record');
select pg_temp.as_user('01');
select lives_ok($$select public.record_creditor_terms('cr-key-0002', '00000000-0000-0000-0000-0000000051a1', null,
    '2026-01-01', 'cgv_rate', '10.000000', '51d20000-0000-0000-0000-0000000000a1', null, 'CGV 2026')$$,
  'an admin records the CGV rate with the mandate document that holds the CGV');
select is((select cgv_rate_percent::text || ' ' || penalty_clause from public.creditor_terms
           where client_organization_id = '00000000-0000-0000-0000-0000000051a1'),
  '10.000000 cgv_rate', 'the rate as written, numeric');
select matches(pg_temp.err($$select public.record_creditor_terms('cr-key-0003', '00000000-0000-0000-0000-0000000051a1',
    null, '2027-01-01', 'cgv_rate', null, '51d20000-0000-0000-0000-0000000000a1', null, 'x')$$), '^23514 ',
  'a CGV rate needs its rate');
select matches(pg_temp.err($$select public.record_creditor_terms('cr-key-0004', '00000000-0000-0000-0000-0000000051a1',
    null, '2027-01-01', 'no_clause', '10', '51d20000-0000-0000-0000-0000000000a1', null, 'x')$$), '^23514 ',
  '« no clause » carries no rate');
select matches(pg_temp.err($$select public.record_creditor_terms('cr-key-0005', '00000000-0000-0000-0000-0000000051a1',
    null, '2027-01-01', 'cgv_rate', '10', '51d20000-0000-0000-0000-0000000000a3', null, 'x')$$), '^23514 .*evidence',
  'the evidence is one of the client''s mandate documents');
select matches(pg_temp.err($$select public.record_creditor_terms('cr-key-0006', '00000000-0000-0000-0000-0000000051a1',
    null, '2027-01-01', 'cgv_rate', '10.1234567', '51d20000-0000-0000-0000-0000000000a1', null, 'x')$$), '^23514 ',
  'a rate with more than six decimals is refused, never rounded');
select lives_ok($$select public.record_creditor_terms('cr-key-0007', '00000000-0000-0000-0000-0000000051a1', null,
    '2027-01-01', 'unknown', null, null, null, 'CGV inconnues')$$, '« unknown » needs no document');
select matches(pg_temp.err($$select public.record_creditor_terms('cr-key-0008', '00000000-0000-0000-0000-0000000051a1',
    null, '2026-01-01', 'cgv_rate', '12', '51d20000-0000-0000-0000-0000000000a1', null, 'CGV corrigées')$$),
  '^23514 .*stale', 'compare and set: the terms of that date are shown before they are corrected');
select matches(pg_temp.err($$select public.record_creditor_terms('cr-key-0009', '00000000-0000-0000-0000-0000000051a1',
    '51200000-0000-0000-0000-0000000000a2', '2026-01-01', 'unknown', null, null, null, 'x')$$),
  '^23514 .*portfolio', 'never on another client''s portfolio');
select matches(pg_temp.err($$insert into public.creditor_terms (client_organization_id, applies_to_invoices_issued_from,
                                penalty_clause, supersedes_id, reason)
    values ('00000000-0000-0000-0000-0000000051a2', '2027-01-01', 'unknown',
            (select id from public.creditor_terms where client_organization_id = '00000000-0000-0000-0000-0000000051a1'
               and applies_to_invoices_issued_from = '2027-01-01'), 'x')$$),
  '^23514 .*supersedes', 'a correction supersedes its own client''s terms');

-- Claim policy (R124-3 1°: the accessories the mandate lists) ------------------------------------------------------
create function pg_temp.policy(p_key text, p_components text[], p_from date, p_expected integer,
                               p_waiver text default null) returns uuid language sql as $$
  select public.set_claim_policy(p_key, '51300000-0000-0000-0000-0000000000a1', null, null, null, p_components,
    'from_servicing_start', p_waiver, p_from, 'art. 4.2', '51d20000-0000-0000-0000-0000000000a1', p_expected,
    'accessoires du mandat');
$$;
select pg_temp.as_user('02');
select matches(pg_temp.err($$select pg_temp.policy('cp-key-0001', array['late_penalty'], pg_temp.today() + 1, null)$$),
  '^42501 ', 'the claim policy is an admin''s');
select pg_temp.as_user('01');
select lives_ok($$select pg_temp.policy('cp-key-0002', array['late_penalty', 'b2b_flat_indemnity'], pg_temp.today() + 1,
    null)$$, 'an admin sets the mandate''s accessories from tomorrow');
select is((select version || ' ' || array_to_string(claimed_components, ',') from public.claim_policy
           where mandate_id = '51300000-0000-0000-0000-0000000000a1'), '1 late_penalty,b2b_flat_indemnity',
  'version 1, the components as chosen');
select matches(pg_temp.err($$select pg_temp.policy('cp-key-0003', array['late_penalty'], pg_temp.today() - 1, 1)$$),
  '^23514 .*prospective', 'a policy never starts in the past: it would re-allocate earlier payments');
select matches(pg_temp.err($$select pg_temp.policy('cp-key-0004', array['recovery_fee'], pg_temp.today() + 1, 1)$$),
  '^23514 ', 'only engine components (no recovery fee: CPCE L111-8 al. 2)');
select matches(pg_temp.err($$select pg_temp.policy('cp-key-0005', array['late_penalty'], pg_temp.today() + 1, null)$$),
  '^23514 .*(stale|version)', 'compare and set on the scope''s latest version');
select matches(pg_temp.err($$select pg_temp.policy('cp-key-0006', array['late_penalty', 'late_interest'],
    pg_temp.today() + 5, 1, 'from_origin')$$),
  '^23514 .*lower', 'a waiver from origin only lowers what is claimed');
select lives_ok($$select pg_temp.policy('cp-key-0007', array['late_penalty'], pg_temp.today() + 5, 1, 'from_origin')$$,
  'a waiver from origin that lowers is recorded…');
select is((select effective_from = (select min(effective_from) from public.claim_policy x
                                    where x.mandate_id = p.mandate_id and x.version = 1)
           from public.claim_policy p where p.mandate_id = '51300000-0000-0000-0000-0000000000a1' and p.version = 2),
  true, '… dated from the scope''s first version (the only retroactive instruction)');
select lives_ok($$select pg_temp.policy('cp-key-0008', array[]::text[], pg_temp.today() + 1, 2)$$,
  'claiming no accessory is a choice too');
create function pg_temp.scoped(p_key text, p_portfolio uuid, p_account uuid, p_item uuid, p_doc uuid) returns text
language sql as $$
  select pg_temp.err(format($f$select public.set_claim_policy(%L, '51300000-0000-0000-0000-0000000000a1', %L, %L, %L,
    array['late_penalty'], 'from_servicing_start', null, pg_temp.today() + 1, 'art. 4.2', %L, null, 'x')$f$,
    p_key, p_portfolio, p_account, p_item, p_doc));
$$;
select matches(pg_temp.scoped('cp-key-0009', '51200000-0000-0000-0000-0000000000a2', null, null,
                              '51d20000-0000-0000-0000-0000000000a1'),
  '^23514 .*scope', 'a policy''s portfolio is under its mandate');
select matches(pg_temp.scoped('cp-key-0010', '51200000-0000-0000-0000-0000000000a1', pg_temp.f('03'), null,
                              '51d20000-0000-0000-0000-0000000000a1'),
  '^23514 .*scope', 'its file is in that portfolio');
select matches(pg_temp.scoped('cp-key-0011', '51200000-0000-0000-0000-0000000000a1', pg_temp.f('01'),
                              '51c10000-0000-0000-0000-000000000002', '51d20000-0000-0000-0000-0000000000a1'),
  '^23514 .*scope', 'its item is the file''s');
select matches(pg_temp.scoped('cp-key-0012', '51200000-0000-0000-0000-0000000000a1', null, null,
                              '51d20000-0000-0000-0000-0000000000a3'),
  '^23514 .*evidence', 'its evidence is one of the client''s mandate documents (not its RIB)');
select matches(pg_temp.scoped('cp-key-0013', '51200000-0000-0000-0000-0000000000a1', null, null,
                              '51d20000-0000-0000-0000-0000000000a2'),
  '^23514 .*evidence', 'nor another client''s mandate');

-- Enforceable titles -------------------------------------------------------------------------------------------------
select pg_temp.as_user('02');
select lives_ok($$select public.record_enforceable_title('ti-key-0001', pg_temp.f('01'), 'injonction_de_payer',
    '2026-10-01', '2026-10-15', 'ordonnance signifiée', pg_temp.doc('01'))$$, 'an enforceable title with its evidence');
select matches(pg_temp.err($$select public.record_enforceable_title('ti-key-0002', pg_temp.f('01'), 'judgment',
    '2026-10-01', '2026-09-15', 'x', pg_temp.doc('01'))$$), '^23514 ', 'enforceable on or after its decision');
select matches(pg_temp.err($$select public.record_enforceable_title('ti-key-0003', pg_temp.f('01'), 'judgment',
    '2026-10-01', '2026-10-15', 'x', null)$$), '^23514 .*evidence', 'never without its evidence');
select matches(pg_temp.err($$select public.record_enforceable_title('ti-key-0004', pg_temp.f('01'), 'judgment',
    '2026-10-01', pg_temp.today() + 1, 'x', pg_temp.doc('01'))$$), '^23514 .*future', 'never enforceable in the future');
select is(pg_temp.not_theirs($$select public.record_enforceable_title('ti-key-0005', pg_temp.f('01'), 'judgment',
    '2026-10-01', '2026-10-15', 'x', pg_temp.doc('01'))$$),
  '42501 not allowed | 42501 not allowed', 'a title is not a collector''s to record, nor another servicer''s');
select pg_temp.as_user('02');

-- Schedule lines (immutable; written by the schedule import of M3b-3) --------------------------------------------------
reset role;
select throws_ok($$insert into public.schedule_line (account_id, claim_item_id, seq, due_date, capital_minor,
                     interest_minor, insurance_minor, crd_after_minor, source, schedule_version)
                   values (pg_temp.f('02'), '51c10000-0000-0000-0000-000000000002', 1, '2026-01-05', -1, 0, 0, 0,
                           'imported', 1)$$, '23514', null, 'a schedule line has no negative amount');
select lives_ok($$insert into public.schedule_line (account_id, claim_item_id, seq, due_date, capital_minor,
                    interest_minor, insurance_minor, crd_after_minor, source, schedule_version)
                  values (pg_temp.f('02'), '51c10000-0000-0000-0000-000000000002', 1, '2026-01-05', 10000, 500, 0,
                          80000, 'imported', 1)$$, 'a schedule line');
select throws_ok($$update public.schedule_line set capital_minor = 1$$, '23514', null, 'never updated');

-- party.public_body -------------------------------------------------------------------------------------------------
select pg_temp.as_user('02');
select lives_ok($$select public.set_party_public_body('pb-key-0001', '51b10000-0000-0000-0000-000000000001', true,
    null, 'commune')$$, 'ops mark a debtor as a public body (B2B accessories hors calcul)');
select matches(pg_temp.err($$select public.set_party_public_body('pb-key-0002', '51b10000-0000-0000-0000-000000000001',
    false, null, 'x')$$), '^23514 ', 'compare and set on the value shown');
select is(pg_temp.not_theirs($$select public.set_party_public_body('pb-key-0003',
    '51b10000-0000-0000-0000-000000000001', false, true, 'x')$$),
  '42501 not allowed | 42501 not allowed', 'nor a collector''s, nor another servicer''s');
select pg_temp.as_user('02');

-- Isolation per role ------------------------------------------------------------------------------------------------
reset role;
insert into public.enforceable_title (account_id, kind, decision_date, enforceable_on, basis, evidence_document_id)
values (pg_temp.f('03'), 'judgment', '2026-10-01', '2026-10-01', 'x', pg_temp.doc('03')),
       (pg_temp.f('04'), 'judgment', '2026-10-01', '2026-10-01', 'x', pg_temp.doc('04'));
insert into public.account_event (account_id, kind, event_date, details, evidence_document_id, source, reason)
values (pg_temp.f('03'), 'judgment', '2026-10-01', '{"court": "TJ", "case_ref": "1"}', pg_temp.doc('03'), 'ops', 'x'),
       (pg_temp.f('04'), 'judgment', '2026-10-01', '{"court": "TJ", "case_ref": "2"}', pg_temp.doc('04'), 'ops', 'x');
insert into public.creditor_terms (client_organization_id, applies_to_invoices_issued_from, penalty_clause, reason)
values ('00000000-0000-0000-0000-0000000051b1', '2026-01-01', 'unknown', 'x');
create function pg_temp.seen() returns text language sql as $$
  select (select count(*) from public.account_event) || '/' || (select count(*) from public.contract_terms) || '/'
         || (select count(*) from public.creditor_terms) || '/' || (select count(*) from public.claim_policy) || '/'
         || (select count(*) from public.enforceable_title) || '/' || (select count(*) from public.schedule_line);
$$;
set local role authenticated;
select pg_temp.as_user('01');
select is(pg_temp.seen(), '6/2/2/3/2/1', 'servicer A''s admin reads every fact of its clients (events/terms/CGV/policy/titles/schedule)');
select pg_temp.as_user('01', 'aal1');
select is(pg_temp.seen(), '0/0/0/0/0/0', '… at aal2 only');
select pg_temp.as_user('03');
select is(pg_temp.seen(), '5/2/2/3/1/1', 'the collector reads its portfolio''s files only (not P2''s)');
select pg_temp.as_user('04');
select is(pg_temp.seen(), '5/2/2/3/1/1', 'client A1 reads its own files'' facts');
select pg_temp.as_user('05');
select is(pg_temp.seen(), '1/0/0/0/1/0', 'client A2 its own');
select pg_temp.as_user('06');
select is(pg_temp.seen(), '1/0/1/0/1/0', 'servicer B reads its client''s only');
reset role;
-- a portfolio-scoped policy or CGV is read through its portfolio (review round 1): P3, under mandate A1, is not the
-- collector's
insert into public.portfolio (id, organization_id, client_organization_id, name, mandate_id) values
  ('51200000-0000-0000-0000-0000000000a3', '00000000-0000-0000-0000-0000000051aa', '00000000-0000-0000-0000-0000000051a1',
   'P3', '51300000-0000-0000-0000-0000000000a1');
insert into public.account (id, organization_id, client_organization_id, portfolio_id, claim_type_code, external_ref,
                            legal_regime, status)
values (pg_temp.f('08'), '00000000-0000-0000-0000-0000000051aa', '00000000-0000-0000-0000-0000000051a1',
        '51200000-0000-0000-0000-0000000000a3', 'b2b_invoice', 'F-08', 'commercial_b2b', 'in_collection');
select pg_temp.as_user('01');
select lives_ok($$select public.set_claim_policy('cp-key-0020', '51300000-0000-0000-0000-0000000000a1',
    '51200000-0000-0000-0000-0000000000a3', pg_temp.f('08'), null, array['late_penalty'], 'from_servicing_start', null,
    pg_temp.today() + 1, 'art. 4.2', '51d20000-0000-0000-0000-0000000000a1', null, 'dossier F-08')$$,
  'a policy for one file of P3');
select lives_ok($$select public.record_creditor_terms('cr-key-0020', '00000000-0000-0000-0000-0000000051a1',
    '51200000-0000-0000-0000-0000000000a3', '2026-01-01', 'no_clause', null, '51d20000-0000-0000-0000-0000000000a1', null,
    'CGV de P3')$$, 'and P3''s CGV');
set local role authenticated;
create function pg_temp.p3() returns text language sql as $$
  select (select count(*) from public.claim_policy where portfolio_id = '51200000-0000-0000-0000-0000000000a3') || '/'
         || (select count(*) from public.creditor_terms where portfolio_id = '51200000-0000-0000-0000-0000000000a3');
$$;
select pg_temp.as_user('03');
select is(pg_temp.p3(), '0/0', 'the collector of P1 reads neither (no access to P3)');
select pg_temp.as_user('04');
select is(pg_temp.p3(), '1/1', 'the client reads both');
select pg_temp.as_user('01');
select is(pg_temp.p3(), '1/1', 'the servicer''s admin too');
reset role;
-- tenant columns, author and time are the file's and the session's, whatever the writer gives
insert into public.account_event (id, organization_id, client_organization_id, portfolio_id, account_id, kind, event_date,
                                  details, evidence_document_id, source, reason, recorded_at, recorded_by)
values ('51e10000-0000-0000-0000-000000000009', '00000000-0000-0000-0000-0000000051bb',
        '00000000-0000-0000-0000-0000000051b1', '51200000-0000-0000-0000-0000000000b1', pg_temp.f('07'), 'judgment',
        '2026-10-01', '{"court": "TJ", "case_ref": "7"}', pg_temp.doc('07'), 'ops', 'x', '2000-01-01',
        '51000000-0000-0000-0000-000000000006');
select is((select row(organization_id, client_organization_id, portfolio_id, recorded_at = now(), recorded_by)::text
           from public.account_event where id = '51e10000-0000-0000-0000-000000000009'),
  row('00000000-0000-0000-0000-0000000051aa'::uuid, '00000000-0000-0000-0000-0000000051a1'::uuid,
      '51200000-0000-0000-0000-0000000000a1'::uuid, true, '51000000-0000-0000-0000-000000000001'::uuid)::text,
  'a fact''s tenant columns are its file''s, its time the transaction''s and its author the session''s, whatever given');

-- Holds ↔ events (§2.2 #11, R11) ---------------------------------------------------------------------------------
select pg_temp.as_user('02');
select lives_ok($$select public.place_account_hold('hold-key-01', pg_temp.f('06'), 'surendettement', 'C. conso L722-14',
    pg_temp.doc('06'), 'recevabilité', '2026-10-12')$$,
  'a surendettement hold with its legal date (the admissibility)…');
select is((select e.kind || ' ' || e.event_date from public.account_event e join public.account_hold h
           on h.id = e.account_hold_id where h.account_id = pg_temp.f('06')),
  'surendettement_admissible 2026-10-12', '… writes its event, tied to the hold, in the same transaction');
select is(coalesce((select status from private.engine_state where account_id = pg_temp.f('06')), 'ok'), 'ok',
  'the file is not blocked: its legal date is known');
select lives_ok($$select public.place_account_hold('hold-key-02', pg_temp.f('07'), 'collective_proceeding',
    'C. com. L622-7', pg_temp.doc('07'), 'jugement d''ouverture')$$,
  'a collective-proceeding hold without its date is still placed (it stops allocations at once)…');
select is((select status || ' ' || (status_reasons -> 'legal_date_missing' ->> 0 = h.id::text)
           from private.engine_state s join public.account_hold h on h.account_id = s.account_id
           where s.account_id = pg_temp.f('07')),
  'blocked true', '… and the file is blocked, « date légale à saisir », naming the hold');
select matches(pg_temp.err($$select public.record_hold_legal_date('hold-date-01',
    (select id from public.account_hold where account_id = pg_temp.f('07')), '2026-10-03', '{}', null)$$),
  '^23514 .*details', 'an opening''s kind is required (sauvegarde, redressement, liquidation)');
select lives_ok($$select public.record_hold_legal_date('hold-date-02',
    (select id from public.account_hold where account_id = pg_temp.f('07')), '2026-10-03',
    '{"kind": "redressement", "court": "TC Lyon"}', null)$$, 'ops give the opening''s date');
select is((select status || ' ' || coalesce(status_reasons -> 'legal_date_missing', 'null'::jsonb)::text
           from private.engine_state where account_id = pg_temp.f('07')), 'ok null', 'the file is no longer blocked');
select matches(pg_temp.err($$select public.record_hold_legal_date('hold-date-03',
    (select id from public.account_hold where account_id = pg_temp.f('07')), '2026-10-04',
    '{"kind": "redressement"}', null)$$), '^23514 ', 'a hold has one live legal date');
select lives_ok($$select public.void_account_event('void-hold-01',
    (select id from public.account_event where account_id = pg_temp.f('07') and kind = 'collective_proceeding_opened'),
    'mauvaise date')$$, 'voiding the date…');
select is((select status from private.engine_state where account_id = pg_temp.f('07')), 'blocked',
  '… blocks the file again until the right date is given');
reset role;
-- a hold recorded the old way (no legal date): the legacy refresh marks its file
insert into public.account_hold (organization_id, client_organization_id, portfolio_id, account_id, kind, scope,
                                 evidence_document_id, reason)
select organization_id, client_organization_id, portfolio_id, id, 'surendettement', array['outbound'],
       pg_temp.doc('01'), 'ancienne suspension'
from public.account where id = pg_temp.f('01');
select is((select status from private.engine_state where account_id = pg_temp.f('01')), 'blocked',
  'a hold without its event, however recorded, blocks its file (R11)');
select pg_temp.as_user('02');
select lives_ok($$select public.place_account_hold('hold-key-03', pg_temp.f('02'), 'dispute', null, null,
    'contestation')$$, 'other holds are placed as before, with no event');
select matches(pg_temp.err($$select public.place_account_hold('hold-key-04', pg_temp.f('02'), 'dispute', null, null,
    'contestation', '2026-10-01')$$), '^23514 ', 'and take no legal date');
select matches(pg_temp.err($$select public.record_hold_legal_date('hold-date-04',
    (select id from public.account_hold where account_id = pg_temp.f('02') and kind = 'dispute'), '2026-10-01', '{}',
    null)$$), '^23514 .*only a surendettement', 'nor later');
select is(pg_temp.not_theirs($$select public.record_hold_legal_date('hold-date-05',
    (select id from public.account_hold where account_id = pg_temp.f('07')), '2026-10-03', '{"kind": "redressement"}',
    null)$$),
  '42501 not allowed | 42501 not allowed', 'a legal date is not a collector''s to give, nor another servicer''s');
select pg_temp.as_user('02');
reset role;
select matches(pg_temp.err($$insert into public.account_event (account_id, kind, event_date, details, evidence_document_id,
                                source, account_hold_id, reason)
    select pg_temp.f('06'), 'collective_proceeding_opened', '2026-10-12', '{"kind": "sauvegarde"}', pg_temp.doc('06'),
           'ops', h.id, 'x'
    from public.account_hold h where h.account_id = pg_temp.f('06')$$),
  '^23514 .*hold', 'an event gives the legal date of its own kind of hold');
select matches(pg_temp.err($$insert into public.account_event (account_id, kind, event_date, details, evidence_document_id,
                                source, account_hold_id, reason)
    select pg_temp.f('02'), 'surendettement_admissible', '2026-10-12', '{}', pg_temp.doc('02'), 'ops', h.id, 'x'
    from public.account_hold h where h.account_id = pg_temp.f('06')$$),
  '^23514 .*hold', 'and of its own file''s hold');
-- lifting a hold never resumes interest (§2.2 #11): its file stays blocked until the date is given
select pg_temp.as_user('02');
select lives_ok($$select public.lift_account_hold('lift-key-01',
    (select id from public.account_hold where account_id = pg_temp.f('07')), 'plan adopté')$$,
  'the opening''s hold is lifted…');
select private.refresh_legal_dates(array[pg_temp.f('07')]);
select is((select status from private.engine_state where account_id = pg_temp.f('07')), 'blocked',
  '… and its file stays blocked while the opening''s date is missing');
-- as the migration refreshes the holds recorded before it, lifted ones included
reset role;
delete from private.engine_state where account_id = pg_temp.f('07');
select private.refresh_legal_dates(array[pg_temp.f('07')]);
select is((select status from private.engine_state where account_id = pg_temp.f('07')), 'blocked',
  'a lifted hold without its legal date blocks its file when the holds are refreshed (R11, the migration''s refresh)');

select * from finish();
rollback;
