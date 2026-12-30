-- M3b-4 « consumer instalment loan » (plan docs/design/m3b-4-plan.md §7):
-- * the two committed versions (pre-CCD2 from 2016-10-01, CCD2 from 2026-11-20), by contract date, TO VALIDATE (no
--   validation row), both reading money pending and their loans' schedules;
-- * a consumer file's pack by its regime (the CCD2 one for a CCD2 file);
-- * the whitelist of both consumer regimes (C. conso L312-38) and the ledger's guards on a CCD2 file: B2B penalties and
--   capitalisation refused (LG010; Cass. 1re civ. 9 févr. 2012), late interest and the D312-16 charge accepted;
-- * public.account_calc_card's `pack.limitation` for a consumer file: R312-35's forclusion, interrupted by a court
--   claim only (C. civ. 2220, 2241);
-- * public.import_schedule takes the table recorded surendettement measures put in place too, another capital and first
--   due date than the contract terms' (20261213090200; a rescheduling's: 054), and still refuses any other;
-- * the pending marks of a servicer whose only loans are consumers' (the first question of
--   private.engine_mark_pending_files; on the stack, mutant P1), and the index it reads, for which no other index can
--   stand (20261211090700).
begin;
select plan(24);

create function pg_temp.as_user(p_user text, p_aal text default 'aal2') returns void language sql as $$
  select set_config('request.jwt.claims',
    json_build_object('sub', '55000000-0000-0000-0000-0000000000' || p_user, 'role', 'authenticated',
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

-- The committed versions --------------------------------------------------------------------------------------------
select is((select array_agg(pack_code || ' ' || effective_from || ' r' || revision || ' ' || applies_by
                            || ' ' || (content -> 'coverage')::text order by effective_from)
           from private.rule_pack_version
           where pack_code like 'consumer_instalment_loan.%' and source_path like 'worker/rule_packs/%'),
  array['consumer_instalment_loan.consumer_credit_pre_ccd2 2016-10-01 r1 contract_date '
          || '{"contract_date_from": "2016-10-01", "contract_date_before": "2026-11-20"}',
        'consumer_instalment_loan.consumer_credit_ccd2 2026-11-20 r1 contract_date {"contract_date_from": "2026-11-20"}'],
  'the pre-CCD2 and CCD2 packs, by contract date, cut on 2026-11-20 (ord. 2025-880 art. 99)');
select is((select count(*)::integer from public.rule_pack_validation v
           join private.rule_pack_version r on r.id = v.version_id
           where r.pack_code like 'consumer_instalment_loan.%'), 0,
  'both TO VALIDATE: no validation row (only the founder validates)');
select ok(private.pack_reads_pending('consumer_instalment_loan.consumer_credit_pre_ccd2')
          and private.pack_reads_pending('consumer_instalment_loan.consumer_credit_ccd2'),
  'both read money pending and their loans'' schedules (brief B3)');
select is((select array_agg(component || ' ' || condition order by component) from private.component_regime
           where legal_regime = 'consumer_credit_ccd2'),
  (select array_agg(component || ' ' || condition order by component) from private.component_regime
   where legal_regime = 'consumer_credit_pre_ccd2'),
  'the same whitelist for both consumer regimes');
select is((select array_agg(component || ' ' || condition order by component) from private.component_regime
           where legal_regime = 'consumer_credit_ccd2'),
  array['contractual_interest none', 'late_interest none', 'procedure_cost title_required', 'statutory_indemnity none'],
  'L312-38: the loan''s interest, its late interest, the D312-16 indemnity, taxable costs on a title');

-- A servicer with a CCD2 file and a pre-CCD2 file ---------------------------------------------------------------------
insert into public.organization (id, kind, legal_name) values
  ('00000000-0000-0000-0000-0000000055aa', 'servicer', 'Cabinet C');
insert into public.organization (id, kind, servicer_organization_id, legal_name) values
  ('00000000-0000-0000-0000-0000000055a1', 'creditor_client', '00000000-0000-0000-0000-0000000055aa', 'Client C1');
insert into auth.users (id, email, aud, role) values
  ('55000000-0000-0000-0000-000000000001', 'u01@consumer.test', 'authenticated', 'authenticated');
insert into public.membership (user_id, organization_id, role) values
  ('55000000-0000-0000-0000-000000000001', '00000000-0000-0000-0000-0000000055aa', 'admin');
insert into public.portfolio (id, organization_id, client_organization_id, name) values
  ('55200000-0000-0000-0000-0000000000a1', '00000000-0000-0000-0000-0000000055aa', '00000000-0000-0000-0000-0000000055a1',
   'P1');
create function pg_temp.f(p_n text) returns uuid language sql as $$ select ('55a10000-0000-0000-0000-0000000000' || p_n)::uuid $$;
create function pg_temp.item(p_n text) returns uuid language sql as $$ select ('55c10000-0000-0000-0000-0000000000' || p_n)::uuid $$;
insert into public.account (id, organization_id, client_organization_id, portfolio_id, claim_type_code, external_ref,
                            legal_regime, status, contract_date)
values (pg_temp.f('01'), '00000000-0000-0000-0000-0000000055aa', '00000000-0000-0000-0000-0000000055a1',
        '55200000-0000-0000-0000-0000000000a1', 'consumer_instalment_loan', 'C-01', 'consumer_credit_ccd2',
        'in_collection', '2026-11-20'),
       (pg_temp.f('02'), '00000000-0000-0000-0000-0000000055aa', '00000000-0000-0000-0000-0000000055a1',
        '55200000-0000-0000-0000-0000000000a1', 'consumer_instalment_loan', 'C-02', 'consumer_credit_pre_ccd2',
        'in_collection', '2023-03-01');
insert into public.claim_ownership_period (account_id, owner_organization_id, servicer_organization_id, mandate_type,
                                           valid_from)
values (pg_temp.f('01'), '00000000-0000-0000-0000-0000000055a1', '00000000-0000-0000-0000-0000000055aa',
        'mandate_amicable', '2026-11-20'),
       (pg_temp.f('02'), '00000000-0000-0000-0000-0000000055a1', '00000000-0000-0000-0000-0000000055aa',
        'mandate_amicable', '2025-08-20');
insert into public.claim_item (id, account_id, kind, ref, issue_date, original_minor) values
  (pg_temp.item('01'), pg_temp.f('01'), 'loan_principal', 'L-01', '2026-11-20', 600000),
  (pg_temp.item('02'), pg_temp.f('02'), 'loan_principal', 'L-02', '2023-03-01', 1000000);
select private.ledger_post('00000000-0000-0000-0000-0000000055aa', 'adjustment', '2026-11-20', 'owe-c-0001',
  jsonb_build_array(
    jsonb_build_object('book', 'debtor_receivable', 'amount_minor', 600000, 'currency', 'EUR',
                       'claim_item_id', pg_temp.item('01'), 'component', 'principal'),
    jsonb_build_object('book', 'owner_claim', 'amount_minor', -600000, 'currency', 'EUR', 'component', 'principal')),
  jsonb_build_object('account_id', pg_temp.f('01'), 'reason', 'ouverture (test)'));

select is((select array_agg(rule_pack_code order by external_ref) from public.account
           where id in (pg_temp.f('01'), pg_temp.f('02'))),
  array['consumer_instalment_loan.consumer_credit_ccd2', 'consumer_instalment_loan.consumer_credit_pre_ccd2'],
  'a consumer file''s pack is its regime''s (CCD-01): the CCD2 pack for a CCD2 file');

-- One engine entry on the CCD2 file through ledger_post_set (the committed CCD2 version: the account's pack)
create function pg_temp.eng(p_type text, p_lines jsonb, p_key text) returns uuid language plpgsql as $$
declare v uuid;
begin
  perform private.ledger_post_set_begin();
  insert into pg_temp._lps_entry (entry_no, organization_id, entry_type, effective_date, idempotency_key, account_id,
                                  source_type, source_id, engine_version, inputs_hash, rule_pack_version_id)
  select 1, '00000000-0000-0000-0000-0000000055aa', p_type, '2026-12-01', p_key, pg_temp.f('01'), 'engine',
         'rule:test', 'engine-1', repeat('a', 64), v.id
  from private.rule_pack_version v where v.pack_code = 'consumer_instalment_loan.consumer_credit_ccd2';
  insert into pg_temp._lps_line (entry_no, line_no, book, amount_minor, currency, claim_item_id, component)
  select 1, x.ord::integer, 'debtor_receivable', (x.l ->> 1)::bigint, 'EUR', pg_temp.item('01'), x.l ->> 0
  from jsonb_array_elements(p_lines) with ordinality x (l, ord)
  union all
  select 1, jsonb_array_length(p_lines) + row_number() over (order by c.component)::integer, 'owner_claim', -c.s, 'EUR',
         null, c.component
  from (select l ->> 0 as component, sum((l ->> 1)::bigint) as s from jsonb_array_elements(p_lines) l
        group by l ->> 0 having sum((l ->> 1)::bigint) <> 0) c;
  select x.entry_id into v from private.ledger_post_set() x;
  return v;
end $$;

select matches(pg_temp.err($$select pg_temp.eng('accrual', '[["late_penalty", 100]]', 'c-wl-0001')$$),
  '^LG010 .*late_penalty.*consumer_credit_ccd2', 'B2B penalties on a CCD2 loan: refused (L312-38)');
select matches(pg_temp.err($$select pg_temp.eng('accrual', '[["legal_interest", 100]]', 'c-wl-0002')$$),
  '^LG010 .*legal_interest.*consumer_credit_ccd2', 'legal interest on a CCD2 loan: refused (its pack posts none)');
select lives_ok($$select pg_temp.eng('accrual', '[["late_interest", 700]]', 'c-wl-0003')$$,
  'late interest on a CCD2 loan: accepted (L312-39)');
select lives_ok($$select pg_temp.eng('charge', '[["statutory_indemnity", 38560]]', 'c-wl-0004')$$,
  'the D312-16 indemnity on a CCD2 loan: accepted');
select matches(pg_temp.err($$select pg_temp.eng('capitalisation',
    '[["capitalised_interest", 700], ["late_interest", -700]]', 'c-cap-01')$$),
  '^LG010 .*consumer.*9 févr. 2012', 'never capitalised on a CCD2 loan (Cass. 1re civ. 9 févr. 2012)');

-- The card's limitation lines -----------------------------------------------------------------------------------------
select pg_temp.as_user('01');
set local role authenticated;
select is(public.account_calc_card(pg_temp.f('01')) -> 'pack' -> 'limitation',
  '[{"kind": "forclusion", "basis": ["C. conso art. R312-35 al. 1"], "period": "P2Y", "scope_fr": null,
     "open_questions": ["OQ-67"], "interrupted_by": ["court_claim_filed"]}]'::jsonb,
  'a CCD2 file: R312-35''s two years, interrupted by a court claim only (C. civ. 2220, 2241)');
select is(public.account_calc_card(pg_temp.f('02')) -> 'pack' -> 'limitation',
  public.account_calc_card(pg_temp.f('01')) -> 'pack' -> 'limitation',
  'a pre-CCD2 file: the same line');
reset role;

-- The table measures put in place (20261213090200) ----------------------------------------------------------------------
create function pg_temp.err_as(p_sql text) returns text language plpgsql as $$
declare v text;
begin
  perform pg_temp.as_user('01');
  set local role authenticated;
  v := pg_temp.err(p_sql);
  reset role;
  return v;
end $$;
insert into public.document (id, organization_id, client_organization_id, account_id, kind, storage_path, sha256, mime_type)
select '55d00000-0000-0000-0000-000000000001', a.organization_id, a.client_organization_id, a.id, 'evidence',
       'test/avenant.pdf', repeat('a', 64), 'application/pdf'
from public.account a where a.id = pg_temp.f('02');
insert into public.contract_terms (organization_id, client_organization_id, portfolio_id, account_id, terms, source,
                                   evidence_document_id)
select a.organization_id, a.client_organization_id, a.portfolio_id, a.id,
       '{"principal_minor": 1000000, "first_due_date": "2023-04-05"}', 'ops', '55d00000-0000-0000-0000-000000000001'
from public.account a where a.id = pg_temp.f('02');
-- 4 000,00 € over two instalments from p_first: an agreement's, never the contract's 10 000,00 € from 2023-04-05
create function pg_temp.agreement(p_first date) returns jsonb language sql as $$
  select jsonb_build_array(
    jsonb_build_object('seq', 1, 'due_date', p_first, 'capital_minor', 200000, 'interest_minor', 2000,
                       'crd_after_minor', 200000),
    jsonb_build_object('seq', 2, 'due_date', p_first + 31, 'capital_minor', 200000, 'interest_minor', 1000,
                       'crd_after_minor', 0))
$$;
grant execute on all functions in schema pg_temp to authenticated;
create function pg_temp.import(p_key text, p_first date) returns text language sql as $$
  select pg_temp.err_as(format(
    'select public.import_schedule(%L, %L, %L, %L, 400000, %L, null)', p_key, pg_temp.f('02'), pg_temp.item('02'),
    pg_temp.agreement(p_first), '55d00000-0000-0000-0000-000000000001'))
$$;
create function pg_temp.fact(p_id text, p_kind text, p_day date, p_source text, p_voids uuid default null,
                             p_item uuid default null)
returns void language sql as $$
  insert into public.account_event (id, organization_id, client_organization_id, portfolio_id, account_id, claim_item_id, kind,
                                    event_date, details, source, evidence_document_id, voids_event_id, reason)
  select ('55e00000-0000-0000-0000-0000000000' || p_id)::uuid, a.organization_id, a.client_organization_id,
         a.portfolio_id, a.id, p_item, p_kind, p_day,
         case p_kind when 'surendettement_measures' then '{"kind": "plan"}' else '{}' end::jsonb, p_source, '55d00000-0000-0000-0000-000000000001', p_voids,
         case when p_voids is not null then 'erreur de saisie' end
  from public.account a where a.id = pg_temp.f('02')
$$;
select matches(pg_temp.import('c-sched-01', '2025-10-20'),
  '^23514 schedule: the capital lent differs from the contract terms'' .1000000.',
  'no measures recorded: a table of another capital than the contract terms'' is refused');
select pg_temp.fact('01', 'surendettement_measures', '2025-10-20', 'tape');
select matches(pg_temp.import('c-sched-02', '2025-10-20'), '^23514 schedule: the capital lent differs',
  'nor those the seller''s tape alone reports (it proves nothing, brief B8)');
insert into public.claim_item (id, account_id, kind, ref, issue_date, original_minor)
values (pg_temp.item('03'), pg_temp.f('02'), 'judgment_head', 'J-02', '2025-01-01', 1000);
select pg_temp.fact('05', 'surendettement_measures', '2025-10-20', 'ops', null, pg_temp.item('03'));
select matches(pg_temp.import('c-sched-08', '2025-10-20'), '^23514 schedule: the capital lent differs',
  'nor those of another claim of the file');
select pg_temp.fact('02', 'surendettement_measures', '2025-10-20', 'ops', null, pg_temp.item('02'));
select matches(pg_temp.import('c-sched-03', '2025-10-19'), '^23514 schedule: the capital lent differs',
  'measures of 2025-10-20 recorded with their document: a table due first the day before is not theirs');
select matches(pg_temp.err_as($$select public.import_schedule('c-sched-04', pg_temp.f('02'), pg_temp.item('02'),
    pg_temp.agreement('2025-10-20'), 500000, '55d00000-0000-0000-0000-000000000001', null)$$),
  '^23514 schedule: the first line is not the contract''s first instalment',
  'its first line still makes the capital typed (never an extract)');
select is(pg_temp.import('c-sched-05', '2025-10-20'), 'ok',
  'their own table, due first on their day or after it, its own capital: imported');
select pg_temp.fact('03', 'surendettement_measures', '2025-10-20', 'ops', '55e00000-0000-0000-0000-000000000002');
select matches(pg_temp.err_as($$select public.import_schedule('c-sched-06', pg_temp.f('02'), pg_temp.item('02'),
    pg_temp.agreement('2025-11-20'), 400000, '55d00000-0000-0000-0000-000000000001', 1)$$),
  '^23514 schedule: the capital lent differs', 'voided, they put no table in place');
select pg_temp.fact('04', 'rescheduling', '2025-11-01', 'ops');
select is(pg_temp.err_as($$select public.import_schedule('c-sched-07', pg_temp.f('02'), pg_temp.item('02'),
    pg_temp.agreement('2025-11-20'), 400000, '55d00000-0000-0000-0000-000000000001', 1)$$), 'ok',
  'the table of a rescheduling: imported (054)');

-- The pending marks (20261211090700; their settings: 054) -------------------------------------------------------------
delete from private.engine_summary_dirty;
do $$ begin perform private.engine_mark_pending_files(array[pg_temp.f('01'), pg_temp.f('02')]); end $$;
select is((select array_agg(distinct account_id order by account_id) from private.engine_summary_dirty),
  array[pg_temp.f('01'), pg_temp.f('02')], 'the files of a servicer that has consumer loans alone are marked');
select is((select array_agg(i.indexrelid::regclass::text) from pg_index i
           where i.indrelid = 'public.account'::regclass
             and pg_get_indexdef(i.indexrelid) like '%(organization_id)::text%'),
  array['account_pending_reading_idx'], 'one index of public.account holds the servicer as the question asks it');
select ok(pg_get_functiondef('private.engine_mark_pending_files(uuid[])'::regprocedure)
            like '%where a.organization_id::text = s.organization_id::text%',
  'private.engine_mark_pending_files asks it so');

select * from finish();
rollback;
