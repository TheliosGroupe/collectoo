-- M3b-4 « consumer instalment loan » (plan docs/design/m3b-4-plan.md §7):
-- * the two committed versions (pre-CCD2 from 2016-10-01, CCD2 from 2026-11-20), by contract date, TO VALIDATE (no
--   validation row), both reading money pending and their loans' schedules;
-- * a consumer file's pack by its regime (the CCD2 one for a CCD2 file);
-- * the whitelist of both consumer regimes (C. conso L312-38) and the ledger's guards on a CCD2 file: B2B penalties and
--   capitalisation refused (LG010; Cass. 1re civ. 9 févr. 2012), late interest and the D312-16 charge accepted;
-- * public.account_calc_card's `pack.limitation` for a consumer file: R312-35's forclusion, interrupted by a court
--   claim only (C. civ. 2220, 2241).
begin;
select plan(13);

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

select * from finish();
rollback;
