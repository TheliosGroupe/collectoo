-- M3b-3 « schedules + professional loan » (plan docs/design/m3b-3-plan.md §4, §5.3, §7; brief B2, B3, B5):
-- * the schedule import: staff at aal2 (admin, ops manager), a loan of the file, a document of the file, a whole table
--   (seq without a gap, due dates increasing, the capital remaining chained down to 0), the next version, compare and
--   set, idempotent;
-- * the acceleration's notice: a notice dated after the acceleration is refused with its own French message;
-- * direct_payment_settlement: RLS and tenant isolation (its servicer's staff only, as its direct payment: review round
--   1, DB-1), no API write, append-only; its command (a refused one, once, with a reason);
-- * review round 1 (ENG-6): the import takes the capital lent and refuses a table whose first line is not the contract's
--   first instalment, or that disagrees with the recorded terms of a file of one loan;
-- * on the stack: the table a recorded rescheduling put in place, another capital and first due date than the contract
--   terms' (20261211090600);
-- * terms-1's principal_minor;
-- * dirty marking for money pending: the payment, candidate, direct payment, settlement and schedule triggers mark the
--   files of the pending-reading packs (a co-debtor's file too), an invoice servicer's nothing; the planner settings
--   pinned (nested loops off where the transition tables join, on in the keyed marking helper);
-- * review round 12: money leaving a payment (a cash_out, or its reversal) marks every loan file the payment was ever
--   on, its own and the ones it is proposed for;
-- * public.account_calc_card's `schedule` and `refused_direct_payments`, and the pack as M3b-2's gives it.
begin;
select plan(59);

create function pg_temp.as_user(p_user text, p_aal text default 'aal2') returns void language sql as $$
  select set_config('request.jwt.claims',
    json_build_object('sub', '54000000-0000-0000-0000-0000000000' || p_user, 'role', 'authenticated',
                      'aal', p_aal)::text, true);
$$;
create function pg_temp.err(p_sql text) returns text language plpgsql as $$
begin
  execute p_sql;
  return 'ok';
exception when others then
  return sqlstate || ' ' || sqlerrm;
end $$;
create function pg_temp.err_as(p_user text, p_sql text, p_aal text default 'aal2') returns text language plpgsql as $$
begin
  perform pg_temp.as_user(p_user, p_aal);
  return pg_temp.err(p_sql);
end $$;
grant execute on all functions in schema pg_temp to authenticated, anon;

-- Fixtures: servicer A (client A1) with three loan files (F-01 and F-02 of one debtor) and an invoice file, servicer B
insert into public.organization (id, kind, legal_name) values
  ('00000000-0000-0000-0000-0000000054aa', 'servicer', 'Cabinet A'),
  ('00000000-0000-0000-0000-0000000054bb', 'servicer', 'Cabinet B');
insert into public.organization (id, kind, servicer_organization_id, legal_name) values
  ('00000000-0000-0000-0000-0000000054a1', 'creditor_client', '00000000-0000-0000-0000-0000000054aa', 'Client A1'),
  ('00000000-0000-0000-0000-0000000054b1', 'creditor_client', '00000000-0000-0000-0000-0000000054bb', 'Client B1');
insert into auth.users (id, email, aud, role)
select ('54000000-0000-0000-0000-0000000000' || n)::uuid, 'u' || n || '@loan.test', 'authenticated', 'authenticated'
from unnest(array['01', '02', '03', '04', '06']) n;
insert into public.membership (user_id, organization_id, role) values
  ('54000000-0000-0000-0000-000000000001', '00000000-0000-0000-0000-0000000054aa', 'admin'),
  ('54000000-0000-0000-0000-000000000002', '00000000-0000-0000-0000-0000000054aa', 'ops_manager'),
  ('54000000-0000-0000-0000-000000000003', '00000000-0000-0000-0000-0000000054aa', 'collector'),
  ('54000000-0000-0000-0000-000000000004', '00000000-0000-0000-0000-0000000054a1', 'client_admin'),
  ('54000000-0000-0000-0000-000000000006', '00000000-0000-0000-0000-0000000054bb', 'admin');
insert into public.portfolio (id, organization_id, client_organization_id, name) values
  ('54200000-0000-0000-0000-0000000000a1', '00000000-0000-0000-0000-0000000054aa', '00000000-0000-0000-0000-0000000054a1', 'P1'),
  ('54200000-0000-0000-0000-0000000000b1', '00000000-0000-0000-0000-0000000054bb', '00000000-0000-0000-0000-0000000054b1', 'PB');
create function pg_temp.f(p_n text) returns uuid language sql as $$ select ('54a10000-0000-0000-0000-0000000000' || p_n)::uuid $$;
create function pg_temp.item(p_n text) returns uuid language sql as $$ select ('54c10000-0000-0000-0000-0000000000' || p_n)::uuid $$;
create function pg_temp.doc(p_n text) returns uuid language sql as $$ select ('54d10000-0000-0000-0000-0000000000' || p_n)::uuid $$;
insert into public.account (id, organization_id, client_organization_id, portfolio_id, claim_type_code, external_ref,
                            legal_regime, status, contract_date)
select pg_temp.f(n), p.organization_id, p.client_organization_id, p.id, c, 'F-' || n, r, 'in_collection', '2022-06-01'
from (values ('01', '54200000-0000-0000-0000-0000000000a1', 'professional_loan', 'professional_credit'),
             ('02', '54200000-0000-0000-0000-0000000000a1', 'professional_loan', 'professional_credit'),
             ('03', '54200000-0000-0000-0000-0000000000a1', 'b2b_invoice', 'commercial_b2b'),
             ('04', '54200000-0000-0000-0000-0000000000b1', 'b2b_invoice', 'commercial_b2b')) v (n, pid, c, r)
join public.portfolio p on p.id = v.pid::uuid;
insert into public.claim_item (id, account_id, kind, ref, issue_date, due_date, original_minor) values
  (pg_temp.item('01'), pg_temp.f('01'), 'loan_principal', 'L-01', '2022-06-01', null, 300000),
  (pg_temp.item('02'), pg_temp.f('02'), 'loan_principal', 'L-02', '2022-06-01', null, 300000),
  (pg_temp.item('03'), pg_temp.f('03'), 'invoice', 'I-03', '2026-08-01', '2026-09-01', 10000),
  (pg_temp.item('04'), pg_temp.f('04'), 'invoice', 'I-04', '2026-08-01', '2026-09-01', 10000);
insert into public.party (id, organization_id, client_organization_id, kind, display_name) values
  ('54b10000-0000-0000-0000-000000000001', '00000000-0000-0000-0000-0000000054aa', '00000000-0000-0000-0000-0000000054a1',
   'legal_entity', 'Emprunteur SARL');
insert into public.account_party (account_id, party_id, role, capacity) values
  (pg_temp.f('01'), '54b10000-0000-0000-0000-000000000001', 'borrower', 'legal_entity'),
  (pg_temp.f('02'), '54b10000-0000-0000-0000-000000000001', 'co_borrower', 'legal_entity');
insert into public.document (id, organization_id, client_organization_id, account_id, kind, storage_path, sha256, mime_type)
select pg_temp.doc(n), a.organization_id, a.client_organization_id, a.id, 'evidence', 'test/loan-' || n || '.pdf',
       repeat('a', 64), 'application/pdf'
from unnest(array['01', '02', '03', '04']) n join public.account a on a.id = pg_temp.f(n);
-- a three-instalment table of 3 000,00 €
create function pg_temp.table3() returns jsonb language sql as $$ select
  '[{"seq": 1, "due_date": "2025-01-10", "capital_minor": 100000, "interest_minor": 1000, "crd_after_minor": 200000},
    {"seq": 2, "due_date": "2025-02-10", "capital_minor": 100000, "interest_minor": 667, "crd_after_minor": 100000},
    {"seq": 3, "due_date": "2025-03-10", "capital_minor": 100000, "interest_minor": 333, "crd_after_minor": 0}]'::jsonb $$;
grant execute on all functions in schema pg_temp to authenticated, anon;

-- Catalogue ------------------------------------------------------------------------------------------------------
select ok((select c.relrowsecurity from pg_class c where c.oid = 'public.direct_payment_settlement'::regclass),
  'RLS on direct_payment_settlement');
select is((select jsonb_object_agg(p.proname, (select jsonb_agg(c order by c) from unnest(p.proconfig) c))
           from pg_proc p join pg_namespace n on n.oid = p.pronamespace
           where n.nspname = 'private' and p.proname in ('engine_dirty_after_payment', 'engine_mark_pending_files',
                                                         'engine_dirty_after_pending_rows',
                                                         'engine_dirty_after_money_out')),
  jsonb_build_object(
    'engine_dirty_after_money_out', jsonb_build_array('enable_nestloop=on', 'enable_seqscan=off', 'search_path=""'),
    'engine_dirty_after_payment', jsonb_build_array('enable_nestloop=off', 'search_path=""'),
    'engine_mark_pending_files', jsonb_build_array('enable_bitmapscan=off', 'enable_nestloop=on', 'enable_seqscan=off',
                                                   'search_path=""'),
    'engine_dirty_after_pending_rows', jsonb_build_array('search_path=""')),
  'the pending-money triggers'' planner settings: nested loops off where old and new rows join (B5), on in the keyed ones, sequential scans off there');
select is((select array_agg(r) from unnest(array['anon', 'authenticated', 'service_role']) r
           where has_function_privilege(r, 'private.engine_dirty_after_money_out()', 'execute')), null,
  'the new trigger function is no API role''s to call');
select ok((select tgenabled = 'A' from pg_trigger where tgname = 'payment_change_engine_summary_dirty'),
  'the payment trigger fires ALWAYS');
select ok(private.contract_terms_ok('{"principal_minor": 5000000}') and not private.contract_terms_ok('{"principal_minor": 0}')
          and not private.contract_terms_ok('{"principal_minor": "5000000"}'),
  'terms-1 carries the capital lent, integer minor units above 0 (the Python twin: engine.terms)');

-- The schedule import ----------------------------------------------------------------------------------------------
select matches(pg_temp.err_as('03', $$select public.import_schedule('sched-0001', pg_temp.f('01'), pg_temp.item('01'),
    pg_temp.table3(), 300000, pg_temp.doc('01'), null)$$), '^42501 ', 'a collector cannot import a schedule');
select matches(pg_temp.err_as('06', $$select public.import_schedule('sched-0001', pg_temp.f('01'), pg_temp.item('01'),
    pg_temp.table3(), 300000, pg_temp.doc('01'), null)$$), '^42501 ', 'nor another servicer''s admin');
select matches(pg_temp.err_as('02', $$select public.import_schedule('sched-0001', pg_temp.f('01'), pg_temp.item('01'),
    pg_temp.table3(), 300000, pg_temp.doc('01'), null)$$, 'aal1'), '^42501 ', 'nor staff at aal1');
select matches(pg_temp.err_as('02', $$select public.import_schedule('sched-0002', pg_temp.f('03'), pg_temp.item('03'),
    pg_temp.table3(), 300000, pg_temp.doc('03'), null)$$), '^23514 schedule: the item is not a loan', 'an invoice has no schedule');
select matches(pg_temp.err_as('02', $$select public.import_schedule('sched-0003', pg_temp.f('01'), pg_temp.item('01'),
    pg_temp.table3(), 300000, pg_temp.doc('02'), null)$$), '^23514 schedule: the evidence is a document of the file',
  'the evidence is a document of the file');
select matches(pg_temp.err_as('02', $$select public.import_schedule('sched-0004', pg_temp.f('01'), pg_temp.item('01'),
    pg_temp.table3() - 2, 300000, pg_temp.doc('01'), null)$$), '^23514 .*never an extract', 'an extract is refused');
select matches(pg_temp.err_as('02', $$select public.import_schedule('sched-0005', pg_temp.f('01'), pg_temp.item('01'),
    jsonb_set(pg_temp.table3(), '{1,seq}', '3'), 300000, pg_temp.doc('01'), null)$$), '^23514 .*seq 2 expected', 'a gap in the seq');
select matches(pg_temp.err_as('02', $$select public.import_schedule('sched-0006', pg_temp.f('01'), pg_temp.item('01'),
    jsonb_set(pg_temp.table3(), '{1,due_date}', '"2025-01-10"'), 300000, pg_temp.doc('01'), null)$$), '^23514 .*strictly increasing',
  'due dates strictly increasing');
select matches(pg_temp.err_as('02', $$select public.import_schedule('sched-0007', pg_temp.f('01'), pg_temp.item('01'),
    jsonb_set(pg_temp.table3(), '{1,crd_after_minor}', '150000'), 300000, pg_temp.doc('01'), null)$$),
  '^23514 .*the capital remaining is the previous', 'the capital remaining chained');
-- review round 1 (ENG-6): a tail of the table renumbered from 1 is refused — its first line's capital and the capital
-- remaining after it are not the capital lent the contract states; and the capital lent is the file's recorded terms'
select matches(pg_temp.err_as('02', $$select public.import_schedule('sched-0011', pg_temp.f('01'), pg_temp.item('01'),
    '[{"seq": 1, "due_date": "2025-02-10", "capital_minor": 100000, "interest_minor": 667, "crd_after_minor": 100000},
      {"seq": 2, "due_date": "2025-03-10", "capital_minor": 100000, "interest_minor": 333, "crd_after_minor": 0}]',
    300000, pg_temp.doc('01'), null)$$),
  '^23514 schedule: the first line is not the contract''s first instalment: its capital and the capital remaining after it make 200000, not the capital lent 300000',
  'a tail of the table renumbered from 1 is refused (ENG-6)');
select matches(pg_temp.err_as('02', $$select public.import_schedule('sched-0012', pg_temp.f('01'), pg_temp.item('01'),
    pg_temp.table3(), null, pg_temp.doc('01'), null)$$), '^23514 schedule: the capital lent is required',
  'the capital lent is required');
insert into public.contract_terms (organization_id, client_organization_id, portfolio_id, account_id, terms, source,
                                   evidence_document_id)
select a.organization_id, a.client_organization_id, a.portfolio_id, a.id,
       '{"principal_minor": 300000, "first_due_date": "2025-01-11"}', 'ops', pg_temp.doc('02')
from public.account a where a.id = pg_temp.f('02');
select matches(pg_temp.err_as('02', $$select public.import_schedule('sched-0013', pg_temp.f('02'), pg_temp.item('02'),
    jsonb_set(pg_temp.table3(), '{0,capital_minor}', '100001'), 300001, pg_temp.doc('02'), null)$$),
  '^23514 schedule: the capital lent differs from the contract terms'' .300000.',
  'the capital lent is the recorded terms'' (a loan alone in its file)');
select matches(pg_temp.err_as('02', $$select public.import_schedule('sched-0014', pg_temp.f('02'), pg_temp.item('02'),
    pg_temp.table3(), 300000, pg_temp.doc('02'), null)$$),
  '^23514 schedule: the first due date differs from the contract terms'' .2025-01-11.',
  'and so is its first due date');
-- on the stack (20261211090600): the table a rescheduling put in place has its own capital and first due date
-- 4 000,00 € over two instalments from p_first: an agreement's, never the contract's 3 000,00 € from 2025-01-11
create function pg_temp.agreement(p_first date) returns jsonb language sql as $$
  select jsonb_build_array(
    jsonb_build_object('seq', 1, 'due_date', p_first, 'capital_minor', 200000, 'interest_minor', 2000,
                       'crd_after_minor', 200000),
    jsonb_build_object('seq', 2, 'due_date', p_first + 31, 'capital_minor', 200000, 'interest_minor', 1000,
                       'crd_after_minor', 0))
$$;
grant execute on function pg_temp.agreement(date) to authenticated;
create function pg_temp.import_agreement(p_key text, p_first date, p_principal bigint default 400000,
                                         p_version integer default null) returns text language sql as $$
  select pg_temp.err_as('02', format('select public.import_schedule(%L, %L, %L, %L, %s, %L, %s)', p_key, pg_temp.f('02'),
    pg_temp.item('02'), pg_temp.agreement(p_first), p_principal, pg_temp.doc('02'), coalesce(p_version::text, 'null')))
$$;
create function pg_temp.fact(p_id text, p_kind text, p_day date, p_source text, p_voids uuid default null,
                             p_item uuid default null, p_file uuid default pg_temp.f('02')) returns void language sql as $$
  insert into public.account_event (id, organization_id, client_organization_id, portfolio_id, account_id, claim_item_id,
                                    kind, event_date, details, source, evidence_document_id, voids_event_id, reason)
  select ('54e00000-0000-0000-0000-0000000000' || p_id)::uuid, a.organization_id, a.client_organization_id,
         a.portfolio_id, a.id, p_item, p_kind, p_day, '{}', p_source, d.id, p_voids,
         case when p_voids is not null then 'erreur de saisie' end
  from public.account a join public.document d on d.account_id = a.id where a.id = p_file
$$;
select pg_temp.fact('01', 'rescheduling', '2025-10-20', 'tape');
insert into public.claim_item (id, account_id, kind, ref, issue_date, original_minor)
values (pg_temp.item('06'), pg_temp.f('02'), 'judgment_head', 'J-02', '2025-01-01', 1000);
select pg_temp.fact('02', 'rescheduling', '2025-10-20', 'ops', null, pg_temp.item('06'));
select pg_temp.fact('03', 'acknowledgement', '2025-10-20', 'ops');
select pg_temp.fact('07', 'rescheduling', '2025-10-20', 'ops', null, null, pg_temp.f('03'));
select matches(pg_temp.import_agreement('sched-0021', '2025-10-20'), '^23514 schedule: the capital lent differs',
  'the seller''s tape''s rescheduling, another claim''s, another file''s and another fact put no table of the loan in place');
select pg_temp.fact('04', 'rescheduling', '2025-10-20', 'ops', null, pg_temp.item('02'));
select matches(pg_temp.import_agreement('sched-0022', '2025-10-19'), '^23514 schedule: the capital lent differs',
  'a rescheduling of 2025-10-20 recorded with its document: a table due first the day before is the contract''s');
select matches(pg_temp.import_agreement('sched-0023', '2025-10-20', 500000),
  '^23514 schedule: the first line is not the contract''s first instalment',
  'its own table''s first line still makes the capital typed (never an extract)');
select is(pg_temp.import_agreement('sched-0024', '2025-10-20'), 'ok',
  'its own table, another capital and first due date than the contract terms'': imported');
select pg_temp.fact('05', 'rescheduling', '2025-10-20', 'ops', '54e00000-0000-0000-0000-000000000004');
select matches(pg_temp.import_agreement('sched-0025', '2025-11-20', 400000, 1), '^23514 schedule: the capital lent differs',
  'voided, the rescheduling puts none in place');
select pg_temp.fact('06', 'rescheduling', '2025-11-01', 'ops');
select is(pg_temp.import_agreement('sched-0026', '2025-11-20', 400000, 1), 'ok', 'the whole file''s rescheduling does');
select is((select array_agg(schedule_version || ':' || due_date order by schedule_version, seq) from public.schedule_line
           where account_id = pg_temp.f('02')), array['1:2025-10-20', '1:2025-11-20', '2:2025-11-20', '2:2025-12-21'],
  'both versions kept');
-- a file of several loans shares its recorded terms between them: no loan's table is compared with them
insert into public.claim_item (id, account_id, kind, ref, issue_date, due_date, original_minor)
values (pg_temp.item('05'), pg_temp.f('02'), 'loan_principal', 'L-02b', '2022-06-01', null, 300000);
select is(pg_temp.err_as('02', $$select public.import_schedule('sched-0015', pg_temp.f('02'), pg_temp.item('02'),
    pg_temp.table3(), 300000, pg_temp.doc('02'), 2)$$), 'ok',
  'a file of several loans: a table is not compared with the terms the loans share');
select is(pg_temp.err_as('02', $$select public.import_schedule('sched-0008', pg_temp.f('01'), pg_temp.item('01'),
    pg_temp.table3(), 300000, pg_temp.doc('01'), null)$$), 'ok', 'an ops manager imports a whole table');
select is((select array_agg(seq || ':' || source || ':' || schedule_version order by seq) from public.schedule_line
           where account_id = pg_temp.f('01')), array['1:imported:1', '2:imported:1', '3:imported:1'],
  'its lines, imported, version 1');
select is(pg_temp.err_as('02', $$select public.import_schedule('sched-0008', pg_temp.f('01'), pg_temp.item('01'),
    pg_temp.table3(), 300000, pg_temp.doc('01'), null)$$), 'ok', 'the same request again replays (idempotent)');
select matches(pg_temp.err_as('02', $$select public.import_schedule('sched-0009', pg_temp.f('01'), pg_temp.item('01'),
    pg_temp.table3(), 300000, pg_temp.doc('01'), null)$$), '^23514 .*stale page', 'compare and set on the version the page showed');
select is(pg_temp.err_as('01', $$select public.import_schedule('sched-0010', pg_temp.f('01'), pg_temp.item('01'),
    pg_temp.table3(), 300000, pg_temp.doc('01'), 1)$$), 'ok', 'a new version on the current one');
select is((select max(schedule_version) from public.schedule_line where account_id = pg_temp.f('01')), 2, 'version 2');
select ok(exists (select 1 from private.engine_summary_dirty where account_id = pg_temp.f('01')),
  'an imported schedule marks its file');

-- The acceleration's notice ------------------------------------------------------------------------------------------
select is(pg_temp.err_as('02', $$select public.record_account_event('ev-key-0001', pg_temp.f('01'), 'formal_notice',
    '2025-09-15', '{"received_on": "2025-09-15", "method": "lrar", "regularisation_days": 8}', pg_temp.doc('01'),
    'mise en demeure', null)$$), 'ok', 'a notice with its delay');
select is(pg_temp.err_as('02', $$select public.record_account_event('ev-key-0002', pg_temp.f('01'), 'acceleration',
    '2025-09-10', jsonb_build_object('notice_event_id', (select id from public.account_event where account_id = pg_temp.f('01'))),
    pg_temp.doc('01'), 'déchéance', (select id from public.account_event where account_id = pg_temp.f('01')))$$),
  '23514 déchéance du terme : la mise en demeure choisie est postérieure à la déchéance ; une mise en demeure postérieure ne la justifie jamais',
  'a notice dated after the acceleration is refused, its own French message');
select is(pg_temp.err_as('02', $$select public.record_account_event('ev-key-0003', pg_temp.f('01'), 'acceleration',
    '2025-09-30', jsonb_build_object('notice_event_id', (select id from public.account_event where account_id = pg_temp.f('01'))),
    pg_temp.doc('01'), 'déchéance', (select id from public.account_event where account_id = pg_temp.f('01')))$$),
  'ok', 'an acceleration after its notice is recorded');

-- Money pending: the triggers mark the pending-reading files ---------------------------------------------------------
delete from private.engine_summary_dirty;
insert into public.payment (id, organization_id, channel, method, amount_minor, currency, booking_date, status,
                            account_id, match_method, matched_at)
values ('54e10000-0000-0000-0000-000000000001', '00000000-0000-0000-0000-0000000054aa', 'psp', 'card', 50000, 'EUR',
        '2025-09-20', 'matched', pg_temp.f('01'), 'manual', now());
select is((select array_agg(distinct account_id order by account_id) from private.engine_summary_dirty),
  array[pg_temp.f('01'), pg_temp.f('02')], 'a payment matched on a loan marks it and the same debtor''s other loan');
delete from private.engine_summary_dirty;
update public.payment set status = 'partially_allocated' where id = '54e10000-0000-0000-0000-000000000001';
select is((select array_agg(distinct account_id order by account_id) from private.engine_summary_dirty),
  array[pg_temp.f('01'), pg_temp.f('02')], 'its status changed: the same files again');
delete from private.engine_summary_dirty;
update public.payment set updated_at = now() where id = '54e10000-0000-0000-0000-000000000001';
select is((select count(*)::int from private.engine_summary_dirty), 0, 'nothing the loader reads changed: no mark');
insert into public.payment (id, organization_id, channel, method, amount_minor, currency, booking_date, status)
values ('54e10000-0000-0000-0000-000000000002', '00000000-0000-0000-0000-0000000054aa', 'psp', 'card', 20000, 'EUR',
        '2025-09-21', 'unmatched');
insert into public.payment_match_candidate (payment_id, rank, organization_id, account_id, rule)
values ('54e10000-0000-0000-0000-000000000002', 1, '00000000-0000-0000-0000-0000000054aa', pg_temp.f('02'), 'R4');
select is((select array_agg(distinct account_id order by account_id) from private.engine_summary_dirty),
  array[pg_temp.f('01'), pg_temp.f('02')], 'a candidate marks its file (and its co-debtor''s)');
delete from private.engine_summary_dirty;
insert into public.payment (id, organization_id, channel, method, amount_minor, currency, booking_date, status,
                            account_id, match_method, matched_at)
values ('54e10000-0000-0000-0000-000000000004', '00000000-0000-0000-0000-0000000054bb', 'psp', 'card', 10000, 'EUR',
        '2025-09-20', 'matched', pg_temp.f('04'), 'manual', now());
select is((select count(*)::int from private.engine_summary_dirty), 0,
  'a servicer without a loan file: its payments mark nothing (the partial index answers first)');
insert into public.direct_payment (id, organization_id, client_organization_id, portfolio_id, account_id, currency,
                                   amount_minor, paid_on, evidence_document_id, reason, requested_by)
values ('54f10000-0000-0000-0000-000000000001', '00000000-0000-0000-0000-0000000054aa', '00000000-0000-0000-0000-0000000054a1',
        '54200000-0000-0000-0000-0000000000a1', pg_temp.f('01'), 'EUR', 16000, '2025-09-17', pg_temp.doc('01'), 'relevé',
        '54000000-0000-0000-0000-000000000002');
select ok(exists (select 1 from private.engine_summary_dirty where account_id = pg_temp.f('01')),
  'a direct payment requested marks its file');
update public.direct_payment set status = 'refused', refusal_code = 'more_than_due', decided_at = now()
where id = '54f10000-0000-0000-0000-000000000001';

-- Money leaving a payment (review round 12): every loan file it was ever on, now on another file or on none ------------
insert into public.bank_account (id, organization_id, iban, currency, label, feed, opened_on) values
  ('54800000-0000-0000-0000-0000000000aa', '00000000-0000-0000-0000-0000000054aa', 'FR3430001007940000000001001', 'EUR',
   'Fonds de tiers', 'camt053', '2025-01-01');
insert into public.claim_ownership_period (account_id, owner_organization_id, servicer_organization_id, mandate_type, valid_from)
select pg_temp.f(n), '00000000-0000-0000-0000-0000000054a1', '00000000-0000-0000-0000-0000000054aa', 'mandate_amicable', '2025-08-20'
from unnest(array['01', '03']) n;
-- 100,00 € on the invoice file F-03, 10,00 € of it allocated to the loan F-01 before and taken back
insert into public.payment (id, organization_id, channel, method, amount_minor, currency, booking_date, status,
                            account_id, match_method, matched_at)
values ('54e10000-0000-0000-0000-000000000005', '00000000-0000-0000-0000-0000000054aa', 'psp', 'card', 10000, 'EUR',
        '2025-09-20', 'matched', pg_temp.f('03'), 'manual', now());
create function pg_temp.post(p_type text, p_day date, p_key text, p_account uuid, p_payment uuid, p_lines jsonb)
returns void language plpgsql as $$
begin
  perform private.ledger_post_set_begin();
  insert into pg_temp._lps_entry (entry_no, organization_id, entry_type, effective_date, idempotency_key, account_id,
                                  payment_id, source_type, source_id, reason)
  values (1, '00000000-0000-0000-0000-0000000054aa', p_type, p_day, p_key, p_account, p_payment,
          case p_type when 'allocation' then 'allocation_run' when 'cash_out' then 'bank_transaction' end,
          gen_random_uuid(), 'test');
  insert into pg_temp._lps_line (entry_no, line_no, book, amount_minor, currency, claim_item_id, component, bank_account_id)
  select 1, l.no, l.v ->> 0, (l.v ->> 1)::bigint, 'EUR', case when l.v ->> 0 = 'debtor_receivable' then pg_temp.item('01') end,
         case when l.v ->> 0 in ('debtor_receivable', 'owner_claim') then 'principal' end,
         case when l.v ->> 0 = 'client_money_cash' then '54800000-0000-0000-0000-0000000000aa'::uuid end
  from jsonb_array_elements(p_lines) with ordinality l (v, no);
  perform private.ledger_post_set();
end $$;
select private.ledger_post('00000000-0000-0000-0000-0000000054aa', 'adjustment', '2025-08-20', 'loan-money-out-opening',
  jsonb_build_array(
    jsonb_build_object('book', 'debtor_receivable', 'amount_minor', 300000, 'currency', 'EUR',
                       'claim_item_id', pg_temp.item('01'), 'component', 'principal'),
    jsonb_build_object('book', 'owner_claim', 'amount_minor', -300000, 'currency', 'EUR', 'component', 'principal')),
  jsonb_build_object('account_id', pg_temp.f('01'), 'reason', 'ouverture'));
select pg_temp.post('allocation', '2025-09-20', 'loan-money-out-alloc', pg_temp.f('01'), '54e10000-0000-0000-0000-000000000005',
  '[["unallocated_payment", 1000], ["client_payable", -1000], ["debtor_receivable", -1000], ["owner_claim", 1000]]');
select private.ledger_reverse((select id from public.ledger_entry where idempotency_key = 'loan-money-out-alloc'),
  'loan-money-out-unalloc', 'mauvais dossier', '2025-09-20');
delete from private.engine_summary_dirty;
select pg_temp.post('cash_out', '2025-10-10', 'loan-money-out-1', null, '54e10000-0000-0000-0000-000000000005',
  '[["unallocated_payment", 2000], ["client_money_cash", -2000]]');
select is((select array_agg(distinct account_id order by account_id) from private.engine_summary_dirty),
  array[pg_temp.f('01'), pg_temp.f('02')],
  'money leaving a payment marks the loan it was once on (and the same debtor''s), never the invoice file it is on');
delete from private.engine_summary_dirty;
select private.ledger_reverse((select id from public.ledger_entry where idempotency_key = 'loan-money-out-1'),
  'loan-money-out-1-back', 'Remboursement revenu impayé', '2025-10-12');
select is((select array_agg(distinct account_id order by account_id) from private.engine_summary_dirty),
  array[pg_temp.f('01'), pg_temp.f('02')], 'the refund come back unpaid: the same files again');
delete from private.engine_summary_dirty;
-- the payment proposed for F-02 (a candidate, on no file): a part returned leaves its row as it was
select pg_temp.post('cash_out', '2025-10-11', 'loan-money-out-2', null, '54e10000-0000-0000-0000-000000000002',
  '[["unallocated_payment", 500], ["client_money_cash", -500]]');
select is((select array_agg(distinct account_id order by account_id) from private.engine_summary_dirty),
  array[pg_temp.f('01'), pg_temp.f('02')], 'and the file a payment is proposed for (its co-debtor''s too)');
delete from private.engine_summary_dirty;

-- The settlement of a refused direct payment ---------------------------------------------------------------------
select matches(pg_temp.err_as('03', $$select public.settle_refused_direct_payment('settle-0001',
    '54f10000-0000-0000-0000-000000000001', 'non reçu')$$), '^42501 ', 'a collector cannot classify');
select matches(pg_temp.err_as('02', $$select public.settle_refused_direct_payment('settle-0002',
    '54f10000-0000-0000-0000-000000000001', '  ')$$), '^23514 direct payment: a reason is required', 'a reason');
-- the card lists it while it is not classified
select pg_temp.as_user('02');
select is(jsonb_array_length(public.account_calc_card(pg_temp.f('01')) -> 'refused_direct_payments'), 1,
  'the card lists the refused direct payment to classify');
delete from private.engine_summary_dirty;
select is(pg_temp.err_as('02', $$select public.settle_refused_direct_payment('settle-0003',
    '54f10000-0000-0000-0000-000000000001', 'le client confirme n''avoir rien reçu')$$), 'ok', 'ops classify it');
select ok(exists (select 1 from private.engine_summary_dirty where account_id = pg_temp.f('01')),
  'a settlement marks its file');
select matches(pg_temp.err_as('02', $$select public.settle_refused_direct_payment('settle-0004',
    '54f10000-0000-0000-0000-000000000001', 'encore')$$), '^23514 direct payment: already classified', 'once');
set local role authenticated;
select pg_temp.as_user('02');
select is((select count(*)::int from public.direct_payment_settlement), 1, 'its servicer''s staff read it');
select pg_temp.as_user('04');
select is((select count(*)::int from public.direct_payment_settlement), 0,
  'the client''s member reads nothing: ops'' motif stays internal, as its direct payment is staff-only (review round 1, DB-1)');
select is((select count(*)::int from public.direct_payment), 0, 'nor the direct payment itself');
select pg_temp.as_user('06');
select is((select count(*)::int from public.direct_payment_settlement), 0, 'another servicer reads nothing');
select matches(pg_temp.err($$insert into public.direct_payment_settlement (direct_payment_id, organization_id,
    client_organization_id, portfolio_id, account_id, reason) values ('54f10000-0000-0000-0000-000000000001',
    '00000000-0000-0000-0000-0000000054aa', '00000000-0000-0000-0000-0000000054a1', '54200000-0000-0000-0000-0000000000a1',
    pg_temp.f('01'), 'x')$$), '^42501 ', 'no API write');
reset role;
select matches(pg_temp.err($$delete from public.direct_payment_settlement$$), '^(P0001|23514|55000|42501) ',
  'append-only, even for the service');
select pg_temp.as_user('02');
select is((select jsonb_array_length(public.account_calc_card(pg_temp.f('01')) -> 'schedule')
           || ':' || (public.account_calc_card(pg_temp.f('01')) -> 'schedule' -> 0 ->> 'version')
           || ':' || jsonb_array_length(public.account_calc_card(pg_temp.f('01')) -> 'refused_direct_payments')),
  '1:2:0', 'the card gives each loan''s latest schedule, and no refused direct payment once classified');
select is((select jsonb_build_object('code', c.pack -> 'code', 'pre_cutoff', c.pack -> 'pre_cutoff',
                                     'components', c.pack -> 'components',
                                     'open_questions', c.pack -> 'limitation' -> 0 -> 'open_questions')
           from (select public.account_calc_card(pg_temp.f('01')) -> 'pack' as pack) c),
  '{"code": "professional_loan.professional_credit", "pre_cutoff": null, "open_questions": ["OQ-107"],
    "components": ["capitalised_interest", "contractual_indemnity", "contractual_interest", "late_interest", "legal_interest"]}'::jsonb,
  'and of its pack what M3b-2''s gives: nothing counted before our start, its components, its prescription''s open question');

select * from finish();
rollback;
