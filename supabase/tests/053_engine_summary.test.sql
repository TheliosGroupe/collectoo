-- M3b-1 (ROADMAP M3-08; design docs/design/m3-calculation.md §5.4, §5.5, §13, §15; plan docs/design/m3b-1-plan.md §4,
-- §5, §6): the live calculation's cache and what feeds it.
-- * public.account_engine_summary: RLS on; the portfolio's staff read every row, another servicer and a collector
--   without the portfolio none, the client's members only a final one (a validated, active pack and a file « ok »);
--   no API role writes it; its writer (private.engine_summary_write) is the worker's (service role): an older stamp
--   never overwrites a newer one, and the marks a written summary computed from are deleted, a newer one kept;
-- * dirty marking: an event, contract terms, a hold, a ledger entry, the client's CGV and its claim policy, the
--   debtor's public-body flag, the owner's billing identity, an ownership period, a rate in force and a pack's version,
--   validation or activation mark their files dirty (a log of marks) and queue one `summary` message per transaction
--   and servicer on the `engine` queue — never suppressed by a message another transaction left unread (review
--   round 1, DBC-1); the nightly marks every confirmed file and analyses the log (DBC-2);
-- * the summary has no foreign key to the file (its first write locks no file row: DBC-4);
-- * the evidence of a file's notice, acceleration, judgment, enforceability or title is a document of the file
--   (ADR-0015 « Left open », LAW-4 a); a hold's legal-date event keeps the hold's evidence; the CGV keep a client's;
-- * the CGV clause « multiple du taux légal » (creditor_terms.cgv_legal_multiple);
-- * public.account_calc_card: the file page's cards, for the file's staff only.
begin;
select plan(89);

create function pg_temp.as_user(p_user text, p_aal text default 'aal2') returns void language sql as $$
  select set_config('request.jwt.claims',
    json_build_object('sub', '53000000-0000-0000-0000-0000000000' || p_user, 'role', 'authenticated',
                      'aal', p_aal)::text, true);
$$;
create function pg_temp.err(p_sql text) returns text language plpgsql as $$
begin
  execute p_sql;
  return 'ok';
exception when others then
  return sqlstate || ' ' || sqlerrm;
end $$;
grant execute on all functions in schema pg_temp to authenticated, anon;

-- Fixtures: servicer A (client A1: portfolios P1, P2), servicer B (client B1) -------------------------------------
insert into public.organization (id, kind, legal_name) values
  ('00000000-0000-0000-0000-0000000053aa', 'servicer', 'Cabinet A'),
  ('00000000-0000-0000-0000-0000000053bb', 'servicer', 'Cabinet B');
insert into public.organization (id, kind, servicer_organization_id, legal_name) values
  ('00000000-0000-0000-0000-0000000053a1', 'creditor_client', '00000000-0000-0000-0000-0000000053aa', 'Client A1'),
  ('00000000-0000-0000-0000-0000000053b1', 'creditor_client', '00000000-0000-0000-0000-0000000053bb', 'Client B1');
insert into auth.users (id, email, aud, role)
select ('53000000-0000-0000-0000-0000000000' || n)::uuid, 'u' || n || '@summary.test', 'authenticated', 'authenticated'
from unnest(array['01', '02', '03', '04', '06']) n;
insert into public.membership (user_id, organization_id, role) values
  ('53000000-0000-0000-0000-000000000001', '00000000-0000-0000-0000-0000000053aa', 'admin'),
  ('53000000-0000-0000-0000-000000000002', '00000000-0000-0000-0000-0000000053aa', 'ops_manager'),
  ('53000000-0000-0000-0000-000000000003', '00000000-0000-0000-0000-0000000053aa', 'collector'),
  ('53000000-0000-0000-0000-000000000004', '00000000-0000-0000-0000-0000000053a1', 'client_admin'),
  ('53000000-0000-0000-0000-000000000006', '00000000-0000-0000-0000-0000000053bb', 'admin');
insert into public.mandate (id, organization_id, client_organization_id, reference, mandate_type, signed_on) values
  ('53300000-0000-0000-0000-0000000000a1', '00000000-0000-0000-0000-0000000053aa', '00000000-0000-0000-0000-0000000053a1',
   'MAND-A1', 'mandate_amicable', '2026-01-15');
insert into public.portfolio (id, organization_id, client_organization_id, name, mandate_id) values
  ('53200000-0000-0000-0000-0000000000a1', '00000000-0000-0000-0000-0000000053aa', '00000000-0000-0000-0000-0000000053a1',
   'P1', '53300000-0000-0000-0000-0000000000a1'),
  ('53200000-0000-0000-0000-0000000000a2', '00000000-0000-0000-0000-0000000053aa', '00000000-0000-0000-0000-0000000053a1',
   'P2', '53300000-0000-0000-0000-0000000000a1'),
  ('53200000-0000-0000-0000-0000000000b1', '00000000-0000-0000-0000-0000000053bb', '00000000-0000-0000-0000-0000000053b1',
   'PB', null);
insert into public.portfolio_access (user_id, portfolio_id) values  -- the collector works P1 only
  ('53000000-0000-0000-0000-000000000003', '53200000-0000-0000-0000-0000000000a1');
create function pg_temp.f(p_n text) returns uuid language sql as $$
  select ('53a10000-0000-0000-0000-0000000000' || p_n)::uuid;
$$;
create function pg_temp.doc(p_n text) returns uuid language sql as $$
  select ('53d10000-0000-0000-0000-0000000000' || p_n)::uuid;
$$;
insert into public.account (id, organization_id, client_organization_id, portfolio_id, claim_type_code, external_ref,
                            legal_regime, status)
select pg_temp.f(n), p.organization_id, p.client_organization_id, p.id, 'b2b_invoice', 'F-' || n, 'commercial_b2b', s
from (values ('01', '53200000-0000-0000-0000-0000000000a1', 'in_collection'),
             ('02', '53200000-0000-0000-0000-0000000000a2', 'in_collection'),
             ('04', '53200000-0000-0000-0000-0000000000b1', 'in_collection'),
             ('05', '53200000-0000-0000-0000-0000000000a1', 'staged')) v (n, pid, s)
join public.portfolio p on p.id = v.pid::uuid;
insert into public.claim_item (id, account_id, kind, ref, issue_date, due_date, original_minor)
select ('53c10000-0000-0000-0000-0000000000' || n)::uuid, pg_temp.f(n), 'invoice', 'I-' || n, '2026-04-01',
       '2026-05-01', 100000
from unnest(array['01', '02', '04']) n;
insert into public.claim_ownership_period (account_id, owner_organization_id, servicer_organization_id, mandate_type,
                                           valid_from)
select pg_temp.f(n), a.client_organization_id, a.organization_id, 'mandate_amicable', '2026-04-20'
from unnest(array['01', '02', '04']) n join public.account a on a.id = pg_temp.f(n);
insert into public.document (id, organization_id, client_organization_id, account_id, kind, storage_path, sha256,
                             mime_type)
select pg_temp.doc(n), a.organization_id, a.client_organization_id, a.id, 'evidence', 'test/summary-' || n || '.pdf',
       repeat('a', 64), 'application/pdf'
from unnest(array['01', '02', '04']) n join public.account a on a.id = pg_temp.f(n);
insert into public.document (id, organization_id, client_organization_id, kind, storage_path, sha256, mime_type) values
  ('53d20000-0000-0000-0000-0000000000a1', '00000000-0000-0000-0000-0000000053aa', '00000000-0000-0000-0000-0000000053a1',
   'mandate_document', 'client/a1/cgv.pdf', repeat('b', 64), 'application/pdf');
create function pg_temp.messages() returns bigint language sql as $$
  select count(*) from pgmq.q_engine q
  where q.message ->> 'organization_id' = '00000000-0000-0000-0000-0000000053aa';
$$;
create function pg_temp.dirty(p_n text) returns bigint language sql as $$
  select max(d.stamp) from private.engine_summary_dirty d where d.account_id = pg_temp.f(p_n);
$$;
-- a summary row as the worker writes it
create function pg_temp.summary(p_n text, p_stamp bigint, p_status text default 'ok',
                                p_state text default 'to_validate', p_total bigint default 104000,
                                p_marks bigint[] default '{}')
returns jsonb language sql as $$
  select jsonb_build_object('account_id', pg_temp.f(p_n), 'as_of', '2026-11-30', 'status', p_status,
    'computable', true, 'pack_version_id', null, 'pack_state', p_state,
    'principal_minor', 100000, 'interest_minor', p_total - 104000, 'indemnity_minor', 4000, 'other_minor', 0,
    'total_minor', p_total, 'ledger_principal_minor', 100000, 'ledger_interest_minor', 0,
    'ledger_indemnity_minor', 0, 'ledger_other_minor', 0, 'ledger_total_minor', 100000,
    'pending_minor', p_total - 100000, 'frozen_from', null, 'reasons', '[]'::jsonb, 'notes', '[]'::jsonb,
    'items', '[]'::jsonb, 'inputs_hash', repeat('0', 64), 'engine_version', 'engine-1', 'stamp', p_stamp,
    'marks', to_jsonb(p_marks));
$$;

-- Catalogue ------------------------------------------------------------------------------------------------------
select ok((select c.relrowsecurity from pg_class c join pg_namespace n on n.oid = c.relnamespace
           where n.nspname = 'public' and c.relname = 'account_engine_summary'), 'RLS on account_engine_summary');
select is((select array_agg(r || ' ' || t || ' ' || p order by r, t, p)
           from unnest(array['anon', 'authenticated', 'service_role']) r
           cross join unnest(array['public.account_engine_summary', 'private.engine_summary_dirty']) t
           cross join unnest(array['INSERT', 'UPDATE', 'DELETE', 'TRUNCATE']) p
           where has_table_privilege(r, t, p)), null,
  'no API role writes the summary or its marks: the worker, through its definer writer');
select is((select array_agg(r order by r) from unnest(array['anon', 'authenticated', 'service_role']) r
           where has_function_privilege(r, 'private.engine_summary_write(jsonb)', 'execute')),
  array['service_role'], 'the writer is the worker''s (service role) only');
select ok(has_function_privilege('authenticated', 'public.account_calc_card(uuid)', 'execute')
          and not has_function_privilege('anon', 'public.account_calc_card(uuid)', 'execute'),
  'the file page''s cards: signed-in users (the function checks the file)');
select is((select count(*)::int from pgmq.list_queues() q where q.queue_name in ('engine', 'engine_dlq')), 2,
  'the engine queue and its dead letters');
select is((select schedule from cron.job where jobname = 'engine-summary-nightly'), '13 2 * * *',
  'the nightly summary, at night (UTC)');
select is((select count(*)::int from pg_trigger t join pg_class c on c.oid = t.tgrelid
           where t.tgname like '%engine_summary_dirty' and t.tgenabled = 'A'
             and c.relname in ('account_event', 'contract_terms', 'account_hold', 'ledger_entry', 'creditor_terms',
                               'claim_policy', 'party', 'billing_identity', 'claim_ownership_period', 'rate_value',
                               'rule_pack_version', 'rule_pack_validation', 'rule_pack_activation')), 17,
  'thirteen tables mark their files dirty, ALWAYS (a hold, a billing identity and an ownership period on insert and '
  'on update; the ledger twice: the entry''s file, and the files of a payment money leaves, M3b-3 review round 12)');
select is((select count(*)::int from pg_constraint where conrelid = 'public.account_engine_summary'::regclass
           and contype = 'f'), 0, 'the summary has no foreign key: its first write locks no file row (DBC-4)');
select is((select array_agg(r order by r) from unnest(array['anon', 'authenticated', 'service_role']) r
           where has_function_privilege(r, 'private.engine_summary_dirty_chunk(uuid, integer)', 'execute')),
  array['service_role'], 'the job''s chunk read is the worker''s only');

-- The writer and the stamps --------------------------------------------------------------------------------------
delete from private.engine_summary_dirty;  -- what the seed marked (its stamps are this test's literals)
insert into private.engine_summary_dirty (account_id, organization_id, stamp)
values (pg_temp.f('01'), '00000000-0000-0000-0000-0000000053aa', 5);
select is(private.engine_summary_write(jsonb_build_array(pg_temp.summary('01', 5, p_marks => '{5}'),
                                                         pg_temp.summary('02', 3))), 2,
  'the worker writes two summaries');
select is(pg_temp.dirty('01'), null, 'the mark it computed from is gone');
insert into private.engine_summary_dirty (account_id, organization_id, stamp)
values (pg_temp.f('01'), '00000000-0000-0000-0000-0000000053aa', 11);
select is(private.engine_summary_write(jsonb_build_array(pg_temp.summary('01', 4, 'blocked', p_marks => '{11}'))), 0,
  'an older stamp is never written over a newer one');
select is(pg_temp.dirty('01'), 11::bigint, 'a summary not written keeps its marks: the file is computed again');
delete from private.engine_summary_dirty;
select is((select status from public.account_engine_summary where account_id = pg_temp.f('01')), 'ok',
  'the newer summary stays');
insert into private.engine_summary_dirty (account_id, organization_id, stamp)
values (pg_temp.f('02'), '00000000-0000-0000-0000-0000000053aa', 9);
select is(private.engine_summary_write(jsonb_build_array(pg_temp.summary('02', 7, p_marks => '{6}'))), 1,
  'a summary from stamp 7 is written over stamp 3');
select is(pg_temp.dirty('02'), 9::bigint, 'the file changed since (stamp 9) stays dirty: it is computed again');
select is((select (organization_id, client_organization_id, portfolio_id, currency, final)::text
           from public.account_engine_summary where account_id = pg_temp.f('02')),
  '(00000000-0000-0000-0000-0000000053aa,00000000-0000-0000-0000-0000000053a1,53200000-0000-0000-0000-0000000000a2,EUR,f)',
  'its tenant columns and currency are the file''s; TO VALIDATE is never final');
select is(pg_temp.err($$select private.engine_summary_write(jsonb_build_array(
            pg_temp.summary('01', 10) || '{"status": "fine"}'::jsonb))$$),
  '23514 new row for relation "account_engine_summary" violates check constraint "account_engine_summary_status_check"',
  'a status outside ok | provisional | blocked | hors_calcul is refused');
select is(pg_temp.err($$select private.engine_summary_write(jsonb_build_array(pg_temp.summary('05', 10)))$$),
  'P0001 engine summary: a summary is for a confirmed file',
  'never for a staged file');

-- RLS: staff of the portfolio, not the others; client members only a final figure --------------------------------
select private.engine_summary_write(jsonb_build_array(pg_temp.summary('04', 2)));
set local role authenticated;
select pg_temp.as_user('01');
select is((select count(*)::int from public.account_engine_summary), 2, 'the servicer''s admin reads its two files');
select pg_temp.as_user('03');
select is((select array_agg(account_id) from public.account_engine_summary), array[pg_temp.f('01')],
  'a collector reads only the portfolios he works');
select pg_temp.as_user('06');
select is((select array_agg(account_id) from public.account_engine_summary), array[pg_temp.f('04')],
  'another servicer reads only its own');
select pg_temp.as_user('04');
select is((select count(*)::int from public.account_engine_summary), 0,
  'the client''s members read no figure of a pack to validate');
select is(pg_temp.err($$update public.account_engine_summary set total_minor = 1$$),
  '42501 permission denied for table account_engine_summary', 'no update through the API');
reset role;
select is((select total_minor from public.account_engine_summary where account_id = pg_temp.f('01')), 104000::bigint,
  'the figure is unchanged');
select private.engine_summary_write(jsonb_build_array(pg_temp.summary('01', 20, 'ok', 'active')));
select is((select final from public.account_engine_summary where account_id = pg_temp.f('01')), true,
  'an active pack and a file « ok »: final');
set local role authenticated;
select pg_temp.as_user('04');
select is((select array_agg(account_id) from public.account_engine_summary), array[pg_temp.f('01')],
  'the client''s members read a final figure of their files');
reset role;
select private.engine_summary_write(jsonb_build_array(pg_temp.summary('01', 21, 'provisional', 'active')));
select is((select final from public.account_engine_summary where account_id = pg_temp.f('01')), false,
  'provisional is never final');

-- Dirty marking and the queue: one message per transaction and servicer -------------------------------------------
delete from private.engine_summary_dirty;
select pgmq.purge_queue('engine');
-- the fixtures' ownership periods marked their files and woke the servicers already: as a new transaction from here
-- (the flag is transaction-local, and this whole file is one transaction)
select set_config('app.engine_summary_woken', '', true);
set local role authenticated;
select pg_temp.as_user('02');
select public.record_account_event('m3b1-k-ev-1', pg_temp.f('01'), 'acknowledgement', '2026-11-02', '{}', pg_temp.doc('01'),
                                   null, null);
reset role;
select ok(pg_temp.dirty('01') is not null, 'an event marks its file dirty');
select is(pg_temp.messages(), 1::bigint, 'and queues one summary message for the servicer');
select is((select (message ->> 'type') from pgmq.q_engine limit 1), 'summary', 'of type summary');
select ok((select q.vt > now() from pgmq.q_engine q limit 1), 'visible after a short delay (a burst, one run)');
create temp table _stamp as select pg_temp.dirty('01') as s;
set local role authenticated;
select pg_temp.as_user('02');
select public.record_account_event('m3b1-k-ev-2', pg_temp.f('01'), 'court_claim_filed', '2026-11-03', '{}',
                                   pg_temp.doc('01'), null,
                                   (select id from public.account_event where account_id = pg_temp.f('01')
                                    order by recorded_at desc, id desc limit 1));
reset role;
select ok(pg_temp.dirty('01') > (select s from _stamp), 'a second event marks the file again');
select is(pg_temp.messages(), 1::bigint, 'but the same transaction queues nothing more for that servicer');
-- a new transaction (the flag is transaction-local: this whole file is one transaction); the first message still
-- waits unread — a run may read it and the log before this transaction commits (DBC-1), so it suppresses nothing
select set_config('app.engine_summary_woken', '', true);
select is((select count(*)::int from pgmq.q_engine where read_ct = 0), 1, 'one message waits unread');
select private.ledger_post('00000000-0000-0000-0000-0000000053aa', 'adjustment', '2026-09-30', 'm3b1-opening-02',
  jsonb_build_array(
    jsonb_build_object('book', 'debtor_receivable', 'amount_minor', 100000, 'currency', 'EUR',
                       'claim_item_id', '53c10000-0000-0000-0000-000000000002', 'component', 'principal'),
    jsonb_build_object('book', 'owner_claim', 'amount_minor', -100000, 'currency', 'EUR', 'component', 'principal')),
  jsonb_build_object('account_id', pg_temp.f('02'), 'reason', 'ouverture (test)'));
select ok(pg_temp.dirty('02') is not null, 'a ledger entry marks its file dirty');
select is(pg_temp.messages(), 2::bigint, 'and its transaction queues its own message, one waiting unread or not');
select ok(private.engine_summary_mark(array[pg_temp.f('05')]) = 0 and pg_temp.dirty('05') is null,
  'a staged file is never marked');
delete from private.engine_summary_dirty;
set local role authenticated;
select pg_temp.as_user('01');
select public.record_contract_terms('m3b1-k-ct-1', pg_temp.f('02'), null, '{"seller_included": ["b2b_flat_indemnity"]}',
                                    pg_temp.doc('02'), null, 'CGV du cédant');
reset role;
select ok(pg_temp.dirty('02') is not null, 'contract terms mark their file dirty');
delete from private.engine_summary_dirty;
set local role authenticated;
select pg_temp.as_user('01');
select public.record_creditor_terms('m3b1-k-cgv-1', '00000000-0000-0000-0000-0000000053a1', null, '2026-01-01',
                                    'legal_rate_multiple', null, '53d20000-0000-0000-0000-0000000000a1', null,
                                    'CGV 2026', '3');
reset role;
select is((select array_agg(distinct account_id order by account_id) from private.engine_summary_dirty),
  array[pg_temp.f('01'), pg_temp.f('02')], 'the client''s CGV mark its confirmed files dirty (not the staged one)');
select is((select (penalty_clause, cgv_rate_percent, cgv_legal_multiple)::text from public.creditor_terms
           where client_organization_id = '00000000-0000-0000-0000-0000000053a1'),
  '(legal_rate_multiple,,3.000000)', 'a CGV clause « multiple du taux légal » keeps its multiple');
select is(pg_temp.err($$insert into public.creditor_terms (client_organization_id, applies_to_invoices_issued_from,
                          penalty_clause, cgv_legal_multiple, evidence_document_id, reason)
                        values ('00000000-0000-0000-0000-0000000053a1', '2026-02-01', 'cgv_rate', 3,
                                '53d20000-0000-0000-0000-0000000000a1', 'x')$$),
  '23514 new row for relation "creditor_terms" violates check constraint "creditor_terms_rate"',
  'a multiple only with its clause, a rate only with its own');
delete from private.engine_summary_dirty;
set local role authenticated;
select pg_temp.as_user('01');
select public.set_claim_policy('m3b1-k-cp-1', '53300000-0000-0000-0000-0000000000a1', '53200000-0000-0000-0000-0000000000a2',
                               null, null, array['late_penalty', 'b2b_flat_indemnity'], 'from_legal_start', null,
                               private.paris_today() + 1, 'art. 4.2', '53d20000-0000-0000-0000-0000000000a1', null,
                               'accessoires');
reset role;
select is((select array_agg(distinct account_id) from private.engine_summary_dirty), array[pg_temp.f('02')],
  'a claim policy of portfolio P2 marks P2''s files only');
delete from private.engine_summary_dirty;
set local role authenticated;
select pg_temp.as_user('02');
select public.place_account_hold('m3b1-k-h-1', pg_temp.f('01'), 'dispute', 'litige sur la facture', pg_temp.doc('01'),
                                 'contestation');
reset role;
select ok(pg_temp.dirty('01') is not null, 'a hold marks its file dirty');

-- What else the engine reads (review round 1, DBC-3 and UIO-1) -----------------------------------------------------
insert into public.party (id, organization_id, client_organization_id, kind, display_name) values
  ('53e10000-0000-0000-0000-000000000001', '00000000-0000-0000-0000-0000000053aa', '00000000-0000-0000-0000-0000000053a1',
   'legal_entity', 'Débiteur SA');
insert into public.account_party (account_id, party_id, role, capacity)
values (pg_temp.f('01'), '53e10000-0000-0000-0000-000000000001', 'borrower', 'legal_entity');
delete from private.engine_summary_dirty;
update public.party set display_name = 'Débiteur SAS' where id = '53e10000-0000-0000-0000-000000000001';
select is(pg_temp.dirty('01'), null, 'a party''s name marks nothing (the engine does not read it)');
update public.party set public_body = true where id = '53e10000-0000-0000-0000-000000000001';
select ok(pg_temp.dirty('01') is not null, 'the debtor made a public body marks its files (R2192-31: hors calcul)');
delete from private.engine_summary_dirty;
insert into public.billing_identity (organization_id, legal_form, registered_office, is_professional)
values ('00000000-0000-0000-0000-0000000053a1', 'SAS',
        '{"line1": "1 rue de la Paix", "postcode": "75002", "city": "Paris", "country": "FR"}', true);
select is((select array_agg(distinct account_id order by account_id) from private.engine_summary_dirty),
  array[pg_temp.f('01'), pg_temp.f('02')], 'the owner''s billing identity marks the files it owns');
delete from private.engine_summary_dirty;
update public.billing_identity set rcs_city = 'Paris' where organization_id = '00000000-0000-0000-0000-0000000053a1';
select is((select count(*)::int from private.engine_summary_dirty), 0, 'its address or RCS marks nothing');
update public.billing_identity set is_professional = false
where organization_id = '00000000-0000-0000-0000-0000000053a1';
select is((select count(*)::int from private.engine_summary_dirty), 2, 'its professional flag does');
delete from private.engine_summary_dirty;
update public.claim_ownership_period set valid_to = '2027-06-30' where account_id = pg_temp.f('02');
select ok(pg_temp.dirty('02') is not null and pg_temp.dirty('01') is null,
  'an ownership period changed (the servicing end) marks its file');
delete from private.engine_summary_dirty;
insert into public.rate_value (id, rate_index, periodicity, valid_from, valid_to, revision, rate_percent, source_title,
                               source_url, source_quote, read_on, supersedes_id, reason)
select gen_random_uuid(), r.rate_index, r.periodicity, r.valid_from, r.valid_to, r.revision + 1, r.rate_percent + 1,
       r.source_title, r.source_url, r.source_quote, r.read_on, r.id, 'correction (test)'
from public.rate_value r
where r.rate_index = 'legal_rate_other' and r.valid_from = '2026-07-01'
  and not exists (select 1 from public.rate_value s where s.supersedes_id = r.id);
select is((select array_agg(distinct account_id order by account_id) from private.engine_summary_dirty
           where account_id = any (array[pg_temp.f('01'), pg_temp.f('02'), pg_temp.f('04'), pg_temp.f('05')])),
  array[pg_temp.f('01'), pg_temp.f('02'), pg_temp.f('04')],
  'a rate corrected marks the open files whose pack reads its index (every servicer''s, never a staged one)');
delete from private.engine_summary_dirty;
insert into public.rate_value (id, rate_index, periodicity, valid_from, valid_to, revision, rate_percent, source_title,
                               source_url, source_quote, read_on)
values (gen_random_uuid(), 'legal_rate_other', 'semester', '2030-01-01', '2030-07-01', 1, '3.000000', 'arrêté (test)',
        'https://example.test/arrete', '« … » (test)', '2026-11-30');
select is((select count(*)::int from private.engine_summary_dirty), 0,
  'a rate of a future semester marks nothing (the nightly computes every file on its day)');
-- a pack's version (beside the committed one), its validation and its activation for servicer A (test rows)
insert into private.rule_pack_version (id, pack_code, effective_from, revision, schema_version, applies_by, content,
  compute_sha256, document_sha256, source_path, indices, components)
values ('53500000-0000-0000-0000-000000000001', 'b2b_invoice.commercial_b2b', '2016-10-01', 1, 'rule-pack/1',
        'accrual_day', '{"schema": "rule-pack/1"}', repeat('5', 64), repeat('3', 64),
        'worker/rule_packs/b2b_invoice.commercial_b2b/2016-10-01.r1.yaml', '{}', '{}')
on conflict do nothing;
select is((select array_agg(distinct account_id order by account_id) from private.engine_summary_dirty
           where account_id = any (array[pg_temp.f('01'), pg_temp.f('02'), pg_temp.f('04'), pg_temp.f('05')])),
  array[pg_temp.f('01'), pg_temp.f('02'), pg_temp.f('04')], 'a pack''s new version marks the open files of the pack');
delete from private.engine_summary_dirty;
insert into public.rule_pack_validation (id, version_id, golden_set_sha256, cases, validated_by, validated_on, note)
values ('53510000-0000-0000-0000-000000000001', '53500000-0000-0000-0000-000000000001', repeat('a', 64), 1,
        'Le fondateur', '2026-12-01', 'test row (rolled back)');
select is((select count(distinct account_id)::int from private.engine_summary_dirty
           where account_id = any (array[pg_temp.f('01'), pg_temp.f('02'), pg_temp.f('04')])), 3,
  'its validation marks them (the page''s pack state follows)');
delete from private.engine_summary_dirty;
insert into private.rule_pack_dry_run (id, organization_id, version_id, outcome, engine_version, report)
values ('53520000-0000-0000-0000-000000000001', '00000000-0000-0000-0000-0000000053aa',
        '53500000-0000-0000-0000-000000000001', 'completed', 'engine-1',
        '{"files": 2, "files_changed": 0, "delta_per_family": {}, "restatements_for_review": 0, "blocked_files": 0}');
insert into private.rule_pack_activation (organization_id, version_id, dry_run_id, validation_id, activated_by, reason)
values ('00000000-0000-0000-0000-0000000053aa', '53500000-0000-0000-0000-000000000001',
        '53520000-0000-0000-0000-000000000001', '53510000-0000-0000-0000-000000000001',
        '53000000-0000-0000-0000-000000000001', 'activation (test)');
select is((select array_agg(distinct account_id order by account_id) from private.engine_summary_dirty
           where account_id = any (array[pg_temp.f('01'), pg_temp.f('02'), pg_temp.f('04')])),
  array[pg_temp.f('01'), pg_temp.f('02')], 'its activation marks the servicer''s files of the pack (`final` follows)');

-- The nightly ----------------------------------------------------------------------------------------------------
delete from private.engine_summary_dirty;
select pgmq.purge_queue('engine');
select ok(private.queue_engine_summary_nightly() >= 2, 'the nightly queues a message per servicer with files');
select is((select array_agg(distinct account_id order by account_id) from private.engine_summary_dirty
           where account_id = any (array[pg_temp.f('01'), pg_temp.f('02'), pg_temp.f('04'), pg_temp.f('05')])),
  array[pg_temp.f('01'), pg_temp.f('02'), pg_temp.f('04')], 'every confirmed file is marked, the staged one not');
select is(pg_temp.messages(), 1::bigint, 'one message for servicer A');
select ok((select c.reltuples > 0 from pg_class c where c.oid = 'private.engine_summary_dirty'::regclass),
  'and the log analysed as marked: the planner never takes the night''s marks for none (DBC-2)');
select is((select array_agg(c.account_id order by c.account_id)
           from private.engine_summary_dirty_chunk('00000000-0000-0000-0000-0000000053aa', 1) c),
  array[pg_temp.f('01')], 'the job''s chunk: the servicer''s dirty files in order, up to its limit');

-- Evidence of a file's facts: a document of the file (LAW-4 a) --------------------------------------------------
set local role authenticated;
select pg_temp.as_user('02');
select is(pg_temp.err($$select public.record_account_event('m3b1-k-ev-3', pg_temp.f('01'), 'formal_notice', '2026-11-02',
                          '{"sent_on": "2026-10-30", "received_on": "2026-11-02", "method": "lrar"}',
                          '53d20000-0000-0000-0000-0000000000a1', null,
                          (select id from public.account_event where account_id = pg_temp.f('01')
                           order by recorded_at desc, id desc limit 1))$$),
  '23514 account event: the evidence of a formal_notice is a document of the file (account_id), not of its client',
  'a notice cannot rest on a client-level document');
select is(pg_temp.err($$select public.record_account_event('m3b1-k-ev-4', pg_temp.f('01'), 'judgment', '2026-11-02',
                          '{"court": "TC Lyon", "case_ref": "2026F001"}', '53d20000-0000-0000-0000-0000000000a1', null,
                          (select id from public.account_event where account_id = pg_temp.f('01')
                           order by recorded_at desc, id desc limit 1))$$),
  '23514 account event: the evidence of a judgment is a document of the file (account_id), not of its client',
  'nor a judgment');
select is(pg_temp.err($$select public.record_account_event('m3b1-k-ev-5', pg_temp.f('01'), 'formal_notice', '2026-11-02',
                          '{"sent_on": "2026-10-30", "received_on": "2026-11-02", "method": "lrar"}',
                          pg_temp.doc('01'), null,
                          (select id from public.account_event where account_id = pg_temp.f('01')
                           order by recorded_at desc, id desc limit 1))$$),
  'ok', 'a notice with a document of the file is recorded');
select is(pg_temp.err($$select public.record_account_event('m3b1-k-ev-6', pg_temp.f('01'), 'acknowledgement', '2026-11-04',
                          '{}', '53d20000-0000-0000-0000-0000000000a1', null,
                          (select id from public.account_event where account_id = pg_temp.f('01')
                           order by recorded_at desc, id desc limit 1))$$),
  'ok', 'an acknowledgement may still rest on a client document (not in the list)');
select is(pg_temp.err($$select public.record_enforceable_title('m3b1-k-t-1', pg_temp.f('01'), 'judgment', '2026-10-01',
                          '2026-10-15', 'signification', '53d20000-0000-0000-0000-0000000000a1')$$),
  '23514 enforceable title: its evidence is a document of the file (account_id), not of its client',
  'a title cannot rest on a client-level document');
select is(pg_temp.err($$select public.record_enforceable_title('m3b1-k-t-2', pg_temp.f('01'), 'judgment', '2026-10-01',
                          '2026-10-15', 'signification', pg_temp.doc('01'))$$),
  'ok', 'a title with a document of the file is recorded');
select is(pg_temp.err($$select public.place_account_hold('m3b1-k-h-2', pg_temp.f('02'), 'collective_proceeding',
                          'jugement d''ouverture', '53d20000-0000-0000-0000-0000000000a1', 'procédure',
                          '2026-11-02', '{"kind": "redressement"}')$$),
  'ok', 'a hold''s legal-date event keeps the hold''s evidence, a client document');
reset role;

-- The file page's cards --------------------------------------------------------------------------------------------
set local role authenticated;
select pg_temp.as_user('01');
select ok(public.account_calc_card(pg_temp.f('01')) ? 'summary', 'the servicer''s admin reads the cards');
select is((public.account_calc_card(pg_temp.f('01')) -> 'summary' ->> 'total_minor'), '104000',
  'amounts as text, never a JSON number a browser reads as a float');
select is((public.account_calc_card(pg_temp.f('01')) ->> 'can_act')::boolean, true, 'the admin may add a fact');
select pg_temp.as_user('03');
select is(public.account_calc_card(pg_temp.f('02')), null, 'a collector without the portfolio reads nothing');
select is((public.account_calc_card(pg_temp.f('01')) ->> 'can_act')::boolean, false, 'a collector reads, never acts');
select pg_temp.as_user('06');
select is(public.account_calc_card(pg_temp.f('01')), null, 'another servicer reads nothing');
select pg_temp.as_user('04');
select is(public.account_calc_card(pg_temp.f('01')), null, 'the client''s members read no card (back office)');
reset role;

-- M3b-2 (brief B8): the fact form words an acknowledgement's and a court claim's effect from the pack's own lines
-- (apps/web/src/lib/calc/pack-limitation.fixture.json holds these lines; card.test.ts words them)
select is(private.rule_pack_limitation_lines((select content from private.rule_pack_version
                                              where pack_code = 'b2b_invoice.commercial_b2b'
                                                and effective_from = '2019-04-26' and revision = 1)),
  '[{"basis": ["C. com. art. L110-4 I", "C. civ. art. 2224"], "interrupted_by": ["acknowledgement", "court_claim_filed"], "kind": "prescription", "open_questions": [], "period": "P5Y", "scope_fr": null}, {"basis": ["C. postes et comm. électr. art. L34-2 al. 2"], "interrupted_by": ["court_claim_filed"], "kind": "prescription", "open_questions": ["OQ-105"], "period": "P1Y", "scope_fr": "des prestations de communications électroniques d''un opérateur"}]'::jsonb,
  'the B2B pack''s lines: kind, period, what interrupts them, the claims covered, their texts'' titles, the open questions their references name');
select is(private.rule_pack_limitation_lines((select content from private.rule_pack_version
                                              where pack_code = 'b2c_invoice.consumer_b2c'
                                                and effective_from = '2016-10-01' and revision = 1)),
  '[{"basis": ["C. conso art. L218-2"], "interrupted_by": ["acknowledgement", "court_claim_filed"], "kind": "prescription", "open_questions": ["OQ-104"], "period": "P2Y", "scope_fr": null}, {"basis": ["C. postes et comm. électr. art. L34-2 al. 2"], "interrupted_by": ["court_claim_filed"], "kind": "prescription", "open_questions": ["OQ-105"], "period": "P1Y", "scope_fr": "des prestations de communications électroniques d''un opérateur"}]'::jsonb,
  'the B2C pack''s lines: two years (C. conso L218-2, OQ-104) and one year (L34-2, OQ-105)');
select is(private.rule_pack_limitation_lines((select content from private.rule_pack_version
                                              where pack_code = 'professional_loan.professional_credit'
                                                and effective_from = '2016-10-01' and revision = 2)),
  '[{"basis": ["C. com. art. L110-4 I"], "interrupted_by": ["acknowledgement", "court_claim_filed"], "kind": "prescription", "open_questions": ["OQ-107"], "period": "P5Y", "scope_fr": null}]'::jsonb,
  'the professional loan''s line: five years (C. com. L110-4 I, OQ-107)');
select is(private.rule_pack_limitation_lines('{"schema": "rule-pack/1"}'), '[]'::jsonb, 'a pack without lines: none');
-- review round 11 (new:before-start-line-states-components-the-pack-never-computes): the components a pack computes, as
-- the replay reads its content (each stream's and charge's component, capitalised interest when it capitalises); the card
-- names only these before our start (pack-components.fixture.json, test_card_wiring)
select is(private.rule_pack_components((select content from private.rule_pack_version
                                        where pack_code = 'b2b_invoice.commercial_b2b'
                                          and effective_from = '2019-04-26' and revision = 1)),
  '["b2b_flat_indemnity", "late_penalty"]'::jsonb, 'the B2B pack computes its penalties and the €40');
select is(private.rule_pack_components((select content from private.rule_pack_version
                                        where pack_code = 'b2c_invoice.consumer_b2c'
                                          and effective_from = '2016-10-01' and revision = 1)),
  '["legal_interest"]'::jsonb, 'the B2C pack computes legal interest only');
select is(private.rule_pack_components((select content from private.rule_pack_version
                                        where pack_code = 'professional_loan.professional_credit'
                                          and effective_from = '2016-10-01' and revision = 2)),
  '["capitalised_interest", "contractual_indemnity", "contractual_interest", "late_interest", "legal_interest"]'::jsonb,
  'the professional loan''s pack computes the contract''s interest, the late one, the legal one without a late clause, the indemnity and the capitalised interest');
select is(private.rule_pack_components('{"streams": [{"component": "late_interest"}, {"component": "contractual_interest"},
                                                    {"component": "late_interest"}],
                                        "charges": [{"component": "statutory_indemnity"}],
                                        "capitalisation": {"rule": "annual"}}'),
  '["capitalised_interest", "contractual_interest", "late_interest", "statutory_indemnity"]'::jsonb,
  'each component once, in order, capitalised interest when the pack capitalises');
select is(private.rule_pack_components('{"streams": [], "charges": [], "capitalisation": false}'), '[]'::jsonb,
  'no stream, no charge, no capitalisation: none');
select is(private.rule_pack_components('{"schema": "rule-pack/1"}'), '[]'::jsonb, 'a pack without rules: none');
set local role authenticated;
select pg_temp.as_user('01');
select is(public.account_calc_card(pg_temp.f('01')) -> 'pack' -> 'limitation', '[{"basis": ["C. com. art. L110-4 I", "C. civ. art. 2224"], "interrupted_by": ["acknowledgement", "court_claim_filed"], "kind": "prescription", "open_questions": [], "period": "P5Y", "scope_fr": null}, {"basis": ["C. postes et comm. électr. art. L34-2 al. 2"], "interrupted_by": ["court_claim_filed"], "kind": "prescription", "open_questions": ["OQ-105"], "period": "P1Y", "scope_fr": "des prestations de communications électroniques d''un opérateur"}]'::jsonb,
  'the card gives the lines of the file''s version in force');
-- review round 2: the form states a consumer's notice on the days the engine counts it, the pack's `pre_cutoff` read
select is(public.account_calc_card(pg_temp.f('01')) -> 'pack' -> 'pre_cutoff',
  '{"base": "cutoff_principal", "by_claim_policy": true, "skip_if_seller_included": true}'::jsonb,
  'the card gives the pre_cutoff of the file''s version in force');
select is(public.account_calc_card(pg_temp.f('01')) -> 'pack' -> 'components', '["b2b_flat_indemnity", "late_penalty"]'::jsonb,
  'the card gives the components of the file''s version in force (review round 11)');
reset role;
select ok(not has_function_privilege('authenticated', 'private.rule_pack_limitation_lines(jsonb)', 'execute'),
  'the helper is the card''s only');
select ok(not has_function_privilege('authenticated', 'private.rule_pack_components(jsonb)', 'execute'),
  'the components helper is the card''s only');

select * from finish();
rollback;
