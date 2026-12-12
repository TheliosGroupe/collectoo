-- M3a-3 (ROADMAP M3-05's ledger half): the engine's ledger vocabulary and its walls. Design
-- docs/design/m3-calculation.md §3.3, §5.3, §9.4; plan docs/design/m3a-3-plan.md §4; ADR-0015 « Facts and ledger
-- vocabulary ». Nothing posts an engine entry in this slice: each case here plays what M3c-1's posting will send.
-- * ten components, three entry types (accrual, charge, capitalisation), private.component_regime;
-- * ledger_post refuses the engine types; engine metadata and the account's own pack version are required;
-- * LG010 (the design's « LG009 », taken by M2c-7a): the regime's whitelist (C. conso L312-38 for consumer credit),
--   engine amounts raised only by engine entries, the entry shapes, capitalisation refused on consumer files (Cass.
--   1re civ. 9 févr. 2012) and after an opening (C. com. L622-28), costs only on an enforceable title with the act
--   (CPCE L111-8), the €40 (D441-5, L441-10 II, CJUE C-370/21), charges inside a stop (C. conso L722-14, C. com.
--   L622-28, C. civ. 1343-5 al. 4);
-- * ledger_post_set takes reversal rows: a restatement set passes in one call, and the same set split fails (I6);
-- * private.check_allocation_lines(), shared by post_allocations and the engine (§9.4 c).
-- Review round 1: a capitalisation moves only interest due (C. civ. 1343-2; LG010) and I6 keeps it so (LG007); the €40
-- and penalties only once late (L441-10 II); nothing on a file whose hold has no legal date; the cost's act is not the
-- title; a cost-restoring reversal passes in a restatement set; the reversal rows' refusals one by one.
begin;
select plan(106);

-- Fixtures ------------------------------------------------------------------------------------------------------
insert into public.organization (id, kind, legal_name) values
  ('00000000-0000-0000-0000-0000000052aa', 'servicer', 'Cabinet');
insert into public.organization (id, kind, servicer_organization_id, legal_name) values
  ('00000000-0000-0000-0000-0000000052a1', 'creditor_client', '00000000-0000-0000-0000-0000000052aa', 'Client');
insert into public.portfolio (id, organization_id, client_organization_id, name) values
  ('52000000-0000-0000-0000-0000000000a1', '00000000-0000-0000-0000-0000000052aa', '00000000-0000-0000-0000-0000000052a1',
   'P');
insert into public.bank_account (id, organization_id, iban, currency, label, feed, opened_on) values
  ('52800000-0000-0000-0000-0000000000aa', '00000000-0000-0000-0000-0000000052aa', 'FR3430001007940000000001001', 'EUR',
   'Fonds de tiers', 'camt053', '2026-01-01');

-- M3b-2, M3b-3, M3b-4: the committed B2C, professional-loan and pre-CCD2 consumer packs (migrations 20261209090100,
-- 20261211090100, 20261213090100) set aside in this rolled-back transaction: these tests' versions of them have their
-- dates and revisions (the table owner may switch the append-only triggers off; they are switched back on, ALWAYS,
-- before any test)
alter table private.rule_pack_version disable trigger rule_pack_version_append_only;
delete from private.rule_pack_version
where pack_code in ('b2c_invoice.consumer_b2c', 'professional_loan.professional_credit',
                    'consumer_instalment_loan.consumer_credit_pre_ccd2');
alter table private.rule_pack_version enable always trigger rule_pack_version_append_only;

-- The packs of the four regimes, as a generated migration writes them (the table owner)
-- (M3b-1, M3b-2, M3b-3: the B2B, B2C and professional-loan packs are committed: their identities are there already,
-- these versions beside them)
insert into private.rule_pack (code, claim_type_code, legal_regime, label_fr) values
  ('b2b_invoice.commercial_b2b', 'b2b_invoice', 'commercial_b2b', 'Facture (test)'),
  ('b2c_invoice.consumer_b2c', 'b2c_invoice', 'consumer_b2c', 'Facture particulier (test)'),
  ('consumer_instalment_loan.consumer_credit_pre_ccd2', 'consumer_instalment_loan', 'consumer_credit_pre_ccd2',
   'Prêt (test)'),
  ('professional_loan.professional_credit', 'professional_loan', 'professional_credit', 'Prêt pro (test)')
on conflict (code) do nothing;
insert into private.rule_pack_version (id, pack_code, effective_from, revision, schema_version, applies_by, content,
  compute_sha256, document_sha256, source_path, indices, components)
select ('52500000-0000-0000-0000-00000000000' || n)::uuid, p, '2016-10-01', 1, 'rule-pack/1', 'accrual_day',
       jsonb_build_object('schema', 'rule-pack/1', 'pack', p, 'effective_from', '2016-10-01', 'revision', 1,
                          'applies_by', 'accrual_day'),
       repeat(n, 64), repeat(n || 'f', 32), 'worker/rule_packs/' || p || '/2016-10-01.r1.yaml', '{}', '{}'
from (values ('1', 'b2b_invoice.commercial_b2b'), ('2', 'b2c_invoice.consumer_b2c'),
             ('3', 'consumer_instalment_loan.consumer_credit_pre_ccd2'),
             ('4', 'professional_loan.professional_credit')) v (n, p);

-- Files: servicing starts at the cut-off 2026-09-30; items (file, item, kind, due date)
create function pg_temp.f(p_n text) returns uuid language sql as $$
  select ('52a10000-0000-0000-0000-0000000000' || p_n)::uuid;
$$;
create function pg_temp.it(p_n text, p_i text) returns uuid language sql as $$
  select ('52c10000-0000-0000-0000-000000000' || p_n || p_i)::uuid;
$$;
create function pg_temp.file(p_n text, p_regime text, p_currency text default 'EUR') returns void language sql as $$
  insert into public.account (id, organization_id, client_organization_id, portfolio_id, claim_type_code, external_ref,
                              legal_regime, currency, status)
  values (pg_temp.f(p_n), '00000000-0000-0000-0000-0000000052aa', '00000000-0000-0000-0000-0000000052a1',
          '52000000-0000-0000-0000-0000000000a1',
          case p_regime when 'commercial_b2b' then 'b2b_invoice' when 'consumer_b2c' then 'b2c_invoice'
                        when 'professional_credit' then 'professional_loan' else 'consumer_instalment_loan' end,
          'E-' || p_n, p_regime, p_currency, 'in_collection');
  insert into public.claim_ownership_period (account_id, owner_organization_id, servicer_organization_id, mandate_type,
                                             valid_from)
  values (pg_temp.f(p_n), '00000000-0000-0000-0000-0000000052a1', '00000000-0000-0000-0000-0000000052aa',
          'mandate_amicable', '2026-09-30');
$$;
create function pg_temp.item(p_n text, p_i text, p_due date, p_currency text default 'EUR') returns void
language sql as $$
  insert into public.claim_item (id, account_id, kind, ref, due_date, original_minor, currency)
  values (pg_temp.it(p_n, p_i), pg_temp.f(p_n), 'invoice', 'I-' || p_n || p_i, p_due, 1, p_currency);
$$;
-- an opening of the seller's figures, played as a correction (ledger_post) at the cut-off
create function pg_temp.owe(p_n text, p_i text, p_component text, p_amount bigint, p_currency text default 'EUR')
returns void language sql as $$
  select entry_id from private.ledger_post('00000000-0000-0000-0000-0000000052aa', 'adjustment', '2026-09-30',
    'owe-' || p_n || p_i || p_component,
    jsonb_build_array(
      jsonb_build_object('book', 'debtor_receivable', 'amount_minor', p_amount, 'currency', p_currency,
                         'claim_item_id', pg_temp.it(p_n, p_i), 'component', p_component),
      jsonb_build_object('book', 'owner_claim', 'amount_minor', -p_amount, 'currency', p_currency,
                         'component', p_component)),
    jsonb_build_object('account_id', pg_temp.f(p_n), 'reason', 'ouverture (test)'));
$$;
select pg_temp.file('01', 'commercial_b2b');
select pg_temp.item('01', '1', '2026-08-01');
select pg_temp.item('01', '2', '2026-08-01');
select pg_temp.item('01', '3', null);
select pg_temp.owe('01', '1', 'principal', 50000);
select pg_temp.owe('01', '2', 'principal', 30000);
select pg_temp.owe('01', '3', 'principal', 10000);
select pg_temp.file('02', 'consumer_credit_pre_ccd2');
select pg_temp.item('02', '1', '2026-08-01');
select pg_temp.owe('02', '1', 'principal', 90000);
select pg_temp.file('03', 'consumer_b2c');
select pg_temp.item('03', '1', '2026-08-01');
select pg_temp.owe('03', '1', 'principal', 20000);
select pg_temp.file('04', 'professional_credit');
select pg_temp.item('04', '1', '2026-08-01');
select pg_temp.owe('04', '1', 'principal', 100000);
select pg_temp.file('05', 'commercial_b2b', 'USD');
select pg_temp.item('05', '1', '2026-08-01', 'USD');
select pg_temp.owe('05', '1', 'principal', 10000, 'USD');
select pg_temp.file('06', 'commercial_b2b');
select pg_temp.item('06', '1', '2026-08-01');
select pg_temp.item('06', '2', '2026-10-20');
select pg_temp.owe('06', '1', 'principal', 10000);
select pg_temp.owe('06', '2', 'principal', 10000);
select pg_temp.file('07', 'professional_credit');
select pg_temp.item('07', '1', '2026-08-01');
select pg_temp.owe('07', '1', 'principal', 100000);
select pg_temp.file('08', 'commercial_b2b');
select pg_temp.item('08', '1', '2026-08-01');
select pg_temp.owe('08', '1', 'principal', 10000);
select pg_temp.file('09', 'commercial_b2b');
select pg_temp.item('09', '1', '2026-08-01');
select pg_temp.owe('09', '1', 'principal', 10000);
-- (review round 1) professional loans for capitalisation, a B2B invoice due late in November, a consumer loan whose
-- surendettement hold has no legal date yet
select pg_temp.file('10', 'professional_credit');
select pg_temp.item('10', '1', '2026-08-01');
select pg_temp.owe('10', '1', 'principal', 100000);
select pg_temp.file('11', 'professional_credit');
select pg_temp.item('11', '1', '2026-08-01');
select pg_temp.owe('11', '1', 'principal', 100000);
select pg_temp.owe('11', '1', 'accrued_interest', 3000);
select pg_temp.file('12', 'commercial_b2b');
select pg_temp.item('12', '1', '2026-11-25');
select pg_temp.item('12', '2', '2026-10-01');
select pg_temp.owe('12', '1', 'principal', 50000);
select pg_temp.owe('12', '2', 'principal', 10000);
select pg_temp.file('13', 'consumer_credit_pre_ccd2');
select pg_temp.item('13', '1', '2026-08-01');
select pg_temp.owe('13', '1', 'principal', 50000);
insert into public.document (id, organization_id, client_organization_id, account_id, kind, storage_path, sha256,
                             mime_type)
select ('52d10000-0000-0000-0000-0000000000' || n)::uuid, '00000000-0000-0000-0000-0000000052aa',
       '00000000-0000-0000-0000-0000000052a1', pg_temp.f(n), 'evidence', 'test/m3a3-' || n || '.pdf', repeat('a', 64),
       'application/pdf'
from unnest(array['01', '02', '04', '06', '07', '08', '09', '10', '11', '12', '13']) n;
-- file 08's second document: an enforcement act (its first is the title's evidence)
insert into public.document (id, organization_id, client_organization_id, account_id, kind, storage_path, sha256,
                             mime_type)
values ('52d20000-0000-0000-0000-000000000008', '00000000-0000-0000-0000-0000000052aa',
        '00000000-0000-0000-0000-0000000052a1', pg_temp.f('08'), 'evidence', 'test/m3a3-08-acte.pdf', repeat('e', 64),
        'application/pdf');
-- another servicer, with an entry of its own
insert into public.organization (id, kind, legal_name) values
  ('00000000-0000-0000-0000-0000000052bb', 'servicer', 'Autre cabinet');
insert into public.organization (id, kind, servicer_organization_id, legal_name) values
  ('00000000-0000-0000-0000-0000000052b1', 'creditor_client', '00000000-0000-0000-0000-0000000052bb', 'Autre client');
insert into public.portfolio (id, organization_id, client_organization_id, name) values
  ('52000000-0000-0000-0000-0000000000b1', '00000000-0000-0000-0000-0000000052bb', '00000000-0000-0000-0000-0000000052b1',
   'PB');
insert into public.account (id, organization_id, client_organization_id, portfolio_id, claim_type_code, external_ref,
                            legal_regime, status)
values ('52a20000-0000-0000-0000-000000000001', '00000000-0000-0000-0000-0000000052bb',
        '00000000-0000-0000-0000-0000000052b1', '52000000-0000-0000-0000-0000000000b1', 'b2b_invoice', 'B-1',
        'commercial_b2b', 'in_collection');
insert into public.claim_ownership_period (account_id, owner_organization_id, servicer_organization_id, mandate_type,
                                           valid_from)
values ('52a20000-0000-0000-0000-000000000001', '00000000-0000-0000-0000-0000000052b1',
        '00000000-0000-0000-0000-0000000052bb', 'mandate_amicable', '2026-09-30');
insert into public.claim_item (id, account_id, kind, ref, due_date, original_minor, currency)
values ('52c20000-0000-0000-0000-000000000011', '52a20000-0000-0000-0000-000000000001', 'invoice', 'B-11', '2026-08-01', 1,
        'EUR');
select private.ledger_post('00000000-0000-0000-0000-0000000052bb', 'adjustment', '2026-09-30', 'owe-b-0001',
  '[{"book": "debtor_receivable", "amount_minor": 10000, "currency": "EUR",
     "claim_item_id": "52c20000-0000-0000-0000-000000000011", "component": "principal"},
    {"book": "owner_claim", "amount_minor": -10000, "currency": "EUR", "component": "principal"}]',
  '{"account_id": "52a20000-0000-0000-0000-000000000001", "reason": "ouverture (test)"}');

-- One engine entry through ledger_post_set: lines [item, component, amount] on 1100, mirrored on 3100
create function pg_temp.pv(p_n text) returns uuid language sql as $$
  select v.id from private.rule_pack_version v join public.account a on a.rule_pack_code = v.pack_code
  where a.id = pg_temp.f(p_n) and v.id::text like '52500000-%';  -- this test's versions (M3b-1: a pack is committed)
$$;
create function pg_temp.eng(p_n text, p_type text, p_date date, p_lines jsonb, p_key text,
                            p_meta jsonb default '{}') returns uuid language plpgsql as $$
declare v uuid; v_cur text := (select currency from public.account where id = pg_temp.f(p_n));
begin
  perform private.ledger_post_set_begin();
  insert into pg_temp._lps_entry (entry_no, organization_id, entry_type, effective_date, idempotency_key, account_id,
                                  source_type, source_id, engine_version, inputs_hash, rule_pack_version_id)
  values (1, '00000000-0000-0000-0000-0000000052aa', p_type, p_date, p_key, pg_temp.f(p_n),
          case when p_meta ? 'source_type' then p_meta ->> 'source_type' else 'engine' end,
          coalesce(p_meta ->> 'source_id', 'rule:test'),
          case when p_meta ? 'engine_version' then p_meta ->> 'engine_version' else 'engine-1' end,
          case when p_meta ? 'engine_version' and p_meta ->> 'engine_version' is null then null else repeat('a', 64) end,
          case when p_meta ? 'rule_pack_version_id' then (p_meta ->> 'rule_pack_version_id')::uuid else pg_temp.pv(p_n) end);
  insert into pg_temp._lps_line (entry_no, line_no, book, amount_minor, currency, claim_item_id, component)
  select 1, x.ord::integer, 'debtor_receivable', (x.l ->> 2)::bigint, v_cur, pg_temp.it(p_n, x.l ->> 0), x.l ->> 1
  from jsonb_array_elements(p_lines) with ordinality x (l, ord)
  union all
  select 1, jsonb_array_length(p_lines) + row_number() over (order by c.component)::integer, 'owner_claim', -c.s, v_cur,
         null, c.component
  from (select l ->> 1 as component, sum((l ->> 2)::bigint) as s from jsonb_array_elements(p_lines) l
        group by l ->> 1 having sum((l ->> 2)::bigint) <> 0) c;
  select x.entry_id into v from private.ledger_post_set() x;
  return v;
end $$;
-- One reversal row through ledger_post_set
create function pg_temp.rev(p_entry uuid, p_date date, p_key text) returns uuid language plpgsql as $$
declare v uuid;
begin
  perform private.ledger_post_set_begin();
  insert into pg_temp._lps_entry (entry_no, organization_id, entry_type, effective_date, idempotency_key,
                                  reverses_entry_id, reason)
  values (1, '00000000-0000-0000-0000-0000000052aa', 'reversal', p_date, p_key, p_entry, 'recalcul (test)');
  select x.entry_id into v from private.ledger_post_set() x;
  return v;
end $$;
create function pg_temp.err(p_sql text) returns text language plpgsql as $$
begin
  execute p_sql;
  return 'ok';
exception when others then
  return sqlstate || ' ' || sqlerrm;
end $$;
create function pg_temp.bal(p_n text, p_i text, p_component text) returns bigint language sql as $$
  select coalesce(sum(lp.amount_minor), 0)::bigint from public.ledger_account la
  join public.ledger_posting lp on lp.ledger_account_id = la.id
  where la.claim_item_id = pg_temp.it(p_n, p_i) and la.component = p_component;
$$;
-- facts the guards read, written as the commands write them (the table owner here)
create function pg_temp.event(p_n text, p_kind text, p_date date, p_details jsonb default '{}') returns uuid
language sql as $$
  insert into public.account_event (account_id, kind, event_date, details, evidence_document_id, source, reason)
  values (pg_temp.f(p_n), p_kind, p_date, p_details, ('52d10000-0000-0000-0000-0000000000' || p_n)::uuid, 'ops',
          'test')
  returning id;
$$;

-- Catalogue -----------------------------------------------------------------------------------------------------
select is((select array_agg(code || ' ' || family || ' ' || sort_order order by sort_order) from public.ledger_component
           where code not in ('principal', 'accrued_interest', 'other_balances', 'balancing_line')),
  array['contractual_interest interest 21', 'late_interest interest 22', 'legal_interest interest 23',
        'late_penalty interest 24', 'capitalised_interest interest 25', 'statutory_indemnity indemnity 40',
        'b2b_flat_indemnity indemnity 41', 'contractual_indemnity indemnity 42', 'procedure_cost cost 60',
        'enforcement_cost cost 61'],
  'the ten engine components of design §5.3, with their families and ranks');
select is((select array_agg(code || ' ' || array_to_string(allowed_books, ',') order by code)
           from public.ledger_entry_type where code in ('accrual', 'charge', 'capitalisation')),
  array['accrual debtor_receivable,owner_claim', 'capitalisation debtor_receivable,owner_claim',
        'charge debtor_receivable,owner_claim'],
  'three engine entry types, claim books only');
select is((select array_agg(legal_regime || ' ' || component || ' ' || condition order by legal_regime, component)
           from private.component_regime where legal_regime in ('consumer_credit_pre_ccd2', 'commercial_b2b')),
  array['commercial_b2b b2b_flat_indemnity none', 'commercial_b2b enforcement_cost title_required',
        'commercial_b2b late_penalty none', 'consumer_credit_pre_ccd2 contractual_interest none',
        'consumer_credit_pre_ccd2 late_interest none',
        'consumer_credit_pre_ccd2 procedure_cost title_required', 'consumer_credit_pre_ccd2 statutory_indemnity none'],
  'the whitelist per regime: consumer credit per L312-38 (its taxable costs, no enforcement cost: review round 1), B2B per '
  'L441-10 (design §5.3, §7.5)');
select is((select count(*)::int from private.component_regime), 22, 'the whitelist holds the engine vocabulary''s 22 rows');
select is((select array_agg(r || ' ' || p order by r, p)
           from unnest(array['anon', 'authenticated', 'service_role']) r
           cross join unnest(array['SELECT', 'INSERT', 'UPDATE', 'DELETE']) p
           where has_table_privilege(r, 'private.component_regime', p)),
  array['service_role SELECT'], 'the whitelist is read by the worker only, written by migrations');
select is((select array_agg(t.tgname::text order by t.tgname) from pg_trigger t
           where t.tgrelid = 'public.ledger_posting'::regclass and not t.tgisinternal and t.tgenabled <> 'A'), null,
  'every guard of the postings fires ALWAYS (the LG010 guard is the posting guard''s)');
select ok(not has_function_privilege('authenticated', 'private.check_allocation_lines()', 'execute')
          and not has_function_privilege('anon', 'private.check_allocation_lines()', 'execute'),
  'the shared allocation check is not an API function');

-- ledger_post (corrections) never posts an engine entry -------------------------------------------------------
select is(pg_temp.err($$select private.ledger_post('00000000-0000-0000-0000-0000000052aa', '$$ || t || $$', '2026-10-01',
    'lp-$$ || t || $$', '[{"book": "debtor_receivable", "amount_minor": 100, "currency": "EUR",
    "claim_item_id": "52c10000-0000-0000-0000-000000000011", "component": "late_penalty"},
    {"book": "owner_claim", "amount_minor": -100, "currency": "EUR", "component": "late_penalty"}]',
    '{"account_id": "52a10000-0000-0000-0000-000000000001", "engine_version": "engine-1",
      "inputs_hash": "$$ || repeat('a', 64) || $$"}')$$),
  'LG006 ledger: entry type ' || t || ' cannot be posted here', 'ledger_post refuses a ' || t || ' entry')
from unnest(array['accrual', 'charge', 'capitalisation']) t;

-- Engine metadata and the account's own pack ---------------------------------------------------------------------
select matches(pg_temp.err($$select pg_temp.eng('01', 'accrual', '2026-10-01', '[["1", "late_penalty", 100]]',
    'meta-0001', '{"engine_version": null}')$$),
  '^LG006 ', 'an engine entry without its engine version and inputs hash is refused');
select matches(pg_temp.err($$select pg_temp.eng('01', 'accrual', '2026-10-01', '[["1", "late_penalty", 100]]',
    'meta-0002', '{"source_type": "allocation_run"}')$$),
  '^LG006 ', 'an engine entry is the engine''s (source_type engine)');
select matches(pg_temp.err($$select pg_temp.eng('01', 'accrual', '2026-10-01', '[["1", "late_penalty", 100]]',
    'meta-0003', '{"rule_pack_version_id": null}')$$),
  '^LG006 ', 'an engine entry names its rule-pack version');
select matches(pg_temp.err($$select pg_temp.eng('01', 'accrual', '2026-10-01', '[["1", "late_penalty", 100]]',
    'meta-0004', '{"rule_pack_version_id": "52500000-0000-0000-0000-000000000002"}')$$),
  '^LG010 .*not of its account''s pack', 'a version of another pack is refused (design §5.3)');
select throws_ok($$insert into public.ledger_entry (organization_id, entry_type, effective_date, line_count,
                     idempotency_key, request_hash, account_id, portfolio_id, client_organization_id)
                   values ('00000000-0000-0000-0000-0000000052aa', 'charge', '2026-10-01', 2, 'raw-charge-01',
                     repeat('b', 64), pg_temp.f('01'), '52000000-0000-0000-0000-0000000000a1',
                     '00000000-0000-0000-0000-0000000052a1')$$,
  '23514', null, 'the table itself refuses an engine entry without its metadata (ledger_entry_engine_meta)');

-- The regime's whitelist (§3.3 #3) ----------------------------------------------------------------------------
select matches(pg_temp.err($$select pg_temp.eng('02', 'accrual', '2026-10-01', '[["1", "late_penalty", 100]]',
    'wlist-0001')$$),
  '^LG010 .*late_penalty.*consumer_credit_pre_ccd2', 'B2B penalties on a consumer loan: refused (L312-38)');
select matches(pg_temp.err($$select pg_temp.eng('01', 'accrual', '2026-10-01', '[["1", "legal_interest", 100]]',
    'wlist-0002')$$),
  '^LG010 .*legal_interest.*commercial_b2b', 'legal interest on a B2B invoice: refused (its pack posts penalties)');
select matches(pg_temp.err($$select pg_temp.eng('03', 'charge', '2026-10-01', '[["1", "b2b_flat_indemnity", 4000]]',
    'wlist-0003')$$),
  '^LG010 .*b2b_flat_indemnity.*consumer_b2c', 'the €40 on a consumer''s invoice: refused (L441-10 « Tout professionnel »)');
select lives_ok($$select pg_temp.eng('02', 'accrual', '2026-10-01', '[["1", "late_interest", 700]]', 'wlist-0004')$$,
  'late interest on a consumer loan: accepted');
select lives_ok($$select pg_temp.eng('01', 'accrual', '2026-10-05', '[["1", "late_penalty", 1000]]', 'acc-b2b-01')$$,
  'penalties on a B2B invoice: accepted');
select is(pg_temp.bal('01', '1', 'late_penalty'), 1000::bigint, 'the accrual debits the item''s penalties');

-- Raised by the engine only (plan §0.6) -------------------------------------------------------------------------
select matches(pg_temp.err($$select private.ledger_post('00000000-0000-0000-0000-0000000052aa', 'adjustment',
    '2026-10-01', 'adj-raise-01', '[{"book": "debtor_receivable", "amount_minor": 500, "currency": "EUR",
    "claim_item_id": "52c10000-0000-0000-0000-000000000011", "component": "late_penalty"},
    {"book": "owner_claim", "amount_minor": -500, "currency": "EUR", "component": "late_penalty"}]',
    '{"account_id": "52a10000-0000-0000-0000-000000000001", "reason": "saisie manuelle"}')$$),
  '^LG010 .*raises', 'a correction cannot raise penalties: every amount comes from the engine');
select lives_ok($$select private.ledger_post('00000000-0000-0000-0000-0000000052aa', 'adjustment',
    '2026-10-06', 'adj-lower-01', '[{"book": "debtor_receivable", "amount_minor": -100, "currency": "EUR",
    "claim_item_id": "52c10000-0000-0000-0000-000000000021", "component": "late_interest"},
    {"book": "owner_claim", "amount_minor": 100, "currency": "EUR", "component": "late_interest"}]',
    '{"account_id": "52a10000-0000-0000-0000-000000000002", "reason": "paiement direct (test)"}')$$,
  'a correction may lower them (a direct payment''s lines)');

-- Shapes ---------------------------------------------------------------------------------------------------------
select matches(pg_temp.err($$select pg_temp.eng('01', 'accrual', '2026-10-01', '[["1", "b2b_flat_indemnity", 4000]]',
    'shape-0001')$$), '^LG010 .*shape of an accrual', 'an accrual posts interest only');
select matches(pg_temp.err($$select pg_temp.eng('01', 'accrual', '2026-10-01',
    '[["1", "late_penalty", 300], ["2", "late_penalty", -100]]', 'shape-0002')$$),
  '^LG010 .*shape of an accrual', 'an accrual only debits the receivable');
select matches(pg_temp.err($$select pg_temp.eng('01', 'accrual', '2026-10-01', '[["1", "accrued_interest", 100]]',
    'shape-0003')$$), '^LG010 .*shape of an accrual', 'never the seller''s declared interest (an opening component)');
select matches(pg_temp.err($$select pg_temp.eng('04', 'charge', '2026-10-01', '[["1", "late_interest", 100]]',
    'shape-0004')$$), '^LG010 .*shape of a charge', 'a charge posts an indemnity or a cost only');
select lives_ok($$select pg_temp.eng('04', 'accrual', '2026-10-01', '[["1", "late_interest", 2000]]', 'acc-pro-01')$$,
  'late interest on a professional loan: accepted');
select matches(pg_temp.err($$select pg_temp.eng('04', 'capitalisation', '2026-10-02',
    '[["1", "capitalised_interest", 2000], ["1", "late_interest", -1500]]', 'shape-0005')$$),
  '^LG0(01|10) ', 'a capitalisation moves interest within its item: Σ1100 per item is zero');
select matches(pg_temp.err($$select pg_temp.eng('04', 'capitalisation', '2026-10-02',
    '[["1", "late_interest", 2000], ["1", "capitalised_interest", -2000]]', 'shape-0006')$$),
  '^LG010 .*shape of a capitalisation', 'it debits capitalised interest and credits the interest it capitalises');

-- Capitalisation (§3.3 #2) ---------------------------------------------------------------------------------------
select lives_ok($$select pg_temp.eng('04', 'capitalisation', '2026-10-02',
    '[["1", "capitalised_interest", 2000], ["1", "late_interest", -2000]]', 'cap-pro-01')$$,
  'a capitalisation on a professional loan: accepted');
select matches(pg_temp.err($$select pg_temp.eng('02', 'capitalisation', '2026-10-02',
    '[["1", "capitalised_interest", 700], ["1", "late_interest", -700]]', 'cap-cons-01')$$),
  '^LG010 .*consumer.*9 févr. 2012', 'never on a consumer loan (Cass. 1re civ. 9 févr. 2012)');
select pg_temp.event('07', 'collective_proceeding_opened', '2026-10-03', '{"kind": "redressement"}');
select lives_ok($$select pg_temp.eng('07', 'accrual', '2026-10-01', '[["1", "late_interest", 3000]]', 'acc-pro-07')$$,
  'interest before the opening: accepted');
select matches(pg_temp.err($$select pg_temp.eng('07', 'capitalisation', '2026-10-04',
    '[["1", "capitalised_interest", 3000], ["1", "late_interest", -3000]]', 'cap-pro-07')$$),
  '^LG010 .*L622-28', 'never after an opening judgment (C. com. L622-28)');

-- Only interest due is capitalised (review round 1: C. civ. 1343-2 « Les intérêts échus … »; LG010, then I6) ------------
-- a payment of the lines [item, component, amount] on file p_n, allocated through post_allocations
create function pg_temp.pay(p_s text, p_n text, p_date date, p_lines jsonb) returns void language plpgsql as $$
declare
  s uuid := ('52e10000-0000-0000-0000-0000000000' || p_s)::uuid;
  v_p uuid := ('52f10000-0000-0000-0000-0000000000' || p_s)::uuid;
  v_amount bigint := (select sum((l ->> 2)::bigint) from jsonb_array_elements(p_lines) l);
begin
  insert into public.bank_statement (id, organization_id, bank_account_id, currency, format, file_name, file_sha256,
                                     size_bytes, storage_path)
  values (s, '00000000-0000-0000-0000-0000000052aa', '52800000-0000-0000-0000-0000000000aa', 'EUR', 'camt053', 'r.xml',
          encode(sha256(convert_to(s::text, 'UTF8')), 'hex'), 1, 'test/' || s);
  update public.bank_statement set status = 'uploaded', uploaded_at = now() where id = s;
  insert into public.bank_transaction (id, organization_id, bank_account_id, statement_id, line_no, dedup_key,
                                       direction, amount_minor, currency, booking_date, kind)
  values (s, '00000000-0000-0000-0000-0000000052aa', '52800000-0000-0000-0000-0000000000aa', s, 1, 't:' || s, 'credit',
          v_amount, 'EUR', p_date, 'debtor_credit');
  insert into public.payment (id, organization_id, bank_account_id, bank_transaction_id, channel, method, amount_minor,
                              currency, booking_date, account_id, status, match_method, matched_at)
  values (v_p, '00000000-0000-0000-0000-0000000052aa', '52800000-0000-0000-0000-0000000000aa', s, 'camt053', 'sct',
          v_amount, 'EUR', p_date, pg_temp.f(p_n), 'matched', 'rf_structured', now());
  perform private.allocation_begin();
  insert into pg_temp._alloc_target (payment_id, ord, account_id, outcome, effective_date, policy, inputs_hash)
  values (v_p, 1, pg_temp.f(p_n), 'allocate', p_date, '{"accessory_rank": "before_principal", "unclassified": "last"}',
          repeat('0', 64));
  insert into pg_temp._alloc_line (payment_id, seq, claim_item_id, component, amount_minor)
  select v_p, x.ord::integer, pg_temp.it(p_n, x.l ->> 0), x.l ->> 1, (x.l ->> 2)::bigint
  from jsonb_array_elements(p_lines) with ordinality x (l, ord);
  perform private.post_allocations('00000000-0000-0000-0000-0000000052aa', 'ready', 'alloc-1');
end $$;
select lives_ok($$select pg_temp.eng('10', 'accrual', '2026-10-01', '[["1", "contractual_interest", 1000]]',
    'due-acc-10')$$, '10,00 € of contractual interest accrued');
select matches(pg_temp.err($$select pg_temp.eng('10', 'capitalisation', '2026-10-10',
    '[["1", "contractual_interest", -5000], ["1", "capitalised_interest", 5000]]', 'due-0001')$$),
  '^LG010 .*contractual_interest.*1343-2', 'capitalising more interest than is due is refused (1343-2 « Les intérêts échus »)');
select matches(pg_temp.err($$select pg_temp.eng('10', 'capitalisation', '2026-10-10',
    '[["1", "legal_interest", -500], ["1", "capitalised_interest", 500]]', 'due-0002')$$),
  '^LG010 .*legal_interest.*1343-2', 'and capitalising interest never owed');
select matches(pg_temp.err($$select pg_temp.eng('11', 'capitalisation', '2026-10-02',
    '[["1", "capitalised_interest", 8000], ["1", "accrued_interest", -8000]]', 'due-0003')$$),
  '^LG010 .*accrued_interest.*1343-2', 'and more of the seller''s declared interest than it declared');
select lives_ok($$select pg_temp.pay('10', '10', '2026-10-05', '[["1", "contractual_interest", 1000]]')$$,
  'a payment on 05/10 pays the accrued interest');
select matches(pg_temp.err($$select pg_temp.eng('10', 'capitalisation', '2026-10-10',
    '[["1", "contractual_interest", -1000], ["1", "capitalised_interest", 1000]]', 'due-0004')$$),
  '^LG010 .*1343-2', 'interest a payment paid is no longer due: it is not capitalised');
select is(array[pg_temp.bal('10', '1', 'contractual_interest'), pg_temp.bal('10', '1', 'capitalised_interest')],
  array[0, 0]::bigint[], 'nothing moved: no negative interest, no capitalised interest made from nothing');
select lives_ok($$select pg_temp.eng('11', 'capitalisation', '2026-10-02',
    '[["1", "capitalised_interest", 3000], ["1", "accrued_interest", -3000]]', 'due-0005')$$,
  'capitalising exactly the interest due: accepted');
select lives_ok($$select pg_temp.eng('11', 'accrual', '2026-10-01', '[["1", "contractual_interest", 2000]]',
    'due-acc-11')$$, 'interest accrued on 01/10…');
select lives_ok($$select pg_temp.eng('11', 'capitalisation', '2026-10-10',
    '[["1", "contractual_interest", -2000], ["1", "capitalised_interest", 2000]]', 'due-0006')$$,
  '… capitalised on 10/10');
select throws_ok($$select pg_temp.rev((select id from public.ledger_entry where idempotency_key = 'due-acc-11'),
    '2026-10-15', 'due-rev-0001')$$,
  'LG007', null, 'the accrual it capitalised cannot be reversed alone: I6 keeps the capitalised interest due (ADR-0013)');

-- Costs on a title only (§3.3 #4, CPCE L111-8) ---------------------------------------------------------------------
select matches(pg_temp.err($$select pg_temp.eng('08', 'charge', '2026-10-10', '[["1", "enforcement_cost", 5000]]',
    'cost-0001', '{"source_id": "52d10000-0000-0000-0000-000000000008"}')$$),
  '^LG010 .*L111-8', 'an enforcement cost without an enforceable title: refused');
insert into public.enforceable_title (account_id, kind, decision_date, enforceable_on, basis, evidence_document_id)
values (pg_temp.f('08'), 'injonction_de_payer', '2026-10-15', '2026-10-20', 'ordonnance (test)',
        '52d10000-0000-0000-0000-000000000008');
select matches(pg_temp.err($$select pg_temp.eng('08', 'charge', '2026-10-10', '[["1", "enforcement_cost", 5000]]',
    'cost-0002', '{"source_id": "52d10000-0000-0000-0000-000000000008"}')$$),
  '^LG010 .*L111-8', 'nor before the title is enforceable');
select matches(pg_temp.err($$select pg_temp.eng('08', 'charge', '2026-10-25', '[["1", "enforcement_cost", 5000]]',
    'cost-0003', '{"source_id": "rule:test"}')$$),
  '^LG010 .*L111-8', 'nor without the act as evidence (a document of the file)');
select matches(pg_temp.err($$select pg_temp.eng('08', 'charge', '2026-10-25', '[["1", "enforcement_cost", 5000]]',
    'cost-0004', '{"source_id": "52d10000-0000-0000-0000-000000000008"}')$$),
  '^LG010 .*not the title.*L111-8', 'nor with the title''s own evidence as the act (review round 1)');
select matches(pg_temp.err($$select pg_temp.eng('08', 'charge', '2026-10-25', '[["1", "enforcement_cost", 5000]]',
    'cost-0007', '{"source_id": "52d10000-0000-0000-0000-000000000009"}')$$),
  '^LG010 .*L111-8', 'nor with another file''s document as the act');
select lives_ok($$select pg_temp.eng('08', 'charge', '2026-10-25', '[["1", "enforcement_cost", 5000]]', 'cost-0006',
    '{"source_id": "52d20000-0000-0000-0000-000000000008"}')$$,
  'an enforcement cost on an enforceable title, with the act: accepted');
select matches(pg_temp.err($$select pg_temp.eng('08', 'charge', '2026-10-25', '[["1", "procedure_cost", 5000]]',
    'cost-0005', '{"source_id": "52d10000-0000-0000-0000-000000000008"}')$$),
  '^LG010 .*procedure_cost.*commercial_b2b', 'taxable costs are a consumer-credit component only (L312-38)');
select matches(pg_temp.err($$select pg_temp.eng('02', 'charge', '2026-10-05', '[["1", "enforcement_cost", 5000]]',
    'cost-0008', '{"source_id": "52d10000-0000-0000-0000-000000000002"}')$$),
  '^LG010 .*enforcement_cost.*consumer_credit_pre_ccd2',
  'and a consumer loan takes no enforcement cost: L312-38 allows its taxable costs only (review round 1)');
-- a reversal restoring a cost (here: of a correction that lowered it) passes with the engine entries of its set
select lives_ok($$select private.ledger_post('00000000-0000-0000-0000-0000000052aa', 'adjustment', '2026-10-26',
    'cost-adj-01', '[{"book": "debtor_receivable", "amount_minor": -1000, "currency": "EUR",
    "claim_item_id": "52c10000-0000-0000-0000-000000000081", "component": "enforcement_cost"},
    {"book": "owner_claim", "amount_minor": 1000, "currency": "EUR", "component": "enforcement_cost"}]',
    '{"account_id": "52a10000-0000-0000-0000-000000000008", "reason": "frais contestés (test)"}')$$,
  'a correction lowers the cost');
select lives_ok($$
  select private.ledger_post_set_begin();
  insert into pg_temp._lps_entry (entry_no, organization_id, entry_type, effective_date, idempotency_key,
                                  reverses_entry_id, reason)
  select 1, '00000000-0000-0000-0000-0000000052aa'::uuid, 'reversal', '2026-10-27'::date, 'cost-rev-0001', e.id, 'recalcul'
  from public.ledger_entry e where e.idempotency_key = 'cost-adj-01';
  insert into pg_temp._lps_entry (entry_no, organization_id, entry_type, effective_date, idempotency_key, account_id,
                                  source_type, source_id, engine_version, inputs_hash, rule_pack_version_id) values
    (2, '00000000-0000-0000-0000-0000000052aa', 'accrual', '2026-10-27', 'cost-acc-0001', pg_temp.f('03'), 'engine',
     'rule:legal_interest', 'engine-1', repeat('c', 64), pg_temp.pv('03'));
  insert into pg_temp._lps_line (entry_no, line_no, book, amount_minor, currency, claim_item_id, component) values
    (2, 1, 'debtor_receivable', 100, 'EUR', pg_temp.it('03', '1'), 'legal_interest'),
    (2, 2, 'owner_claim', -100, 'EUR', null, 'legal_interest');
  select private.ledger_post_set();
$$, 'its reversal, in one set with an engine entry, restores the cost: it is no new charge (review round 1)');
select is(pg_temp.bal('08', '1', 'enforcement_cost'), 5000::bigint, 'the cost as charged');

-- The €40 (§3.3 #5) ------------------------------------------------------------------------------------------------
select matches(pg_temp.err($$select pg_temp.eng('01', 'charge', '2026-10-01', '[["2", "b2b_flat_indemnity", 3000]]',
    'b40-0001')$$), '^LG010 .*D441-5', 'the €40 is 4 000 cents (D441-5)');
select matches(pg_temp.err($$select pg_temp.eng('05', 'charge', '2026-10-01', '[["1", "b2b_flat_indemnity", 4000]]',
    'b40-0002')$$), '^LG010 .*euros', 'only on a file in euros');
select matches(pg_temp.err($$select pg_temp.eng('01', 'charge', '2026-10-01', '[["3", "b2b_flat_indemnity", 4000]]',
    'b40-0003')$$), '^LG010 .*due date', 'only on an item with a due date (L441-10 I: blocked, never guessed)');
select pg_temp.event('06', 'collective_proceeding_opened', '2026-10-20', '{"kind": "sauvegarde"}');
select matches(pg_temp.err($$select pg_temp.eng('06', 'charge', '2026-10-01', '[["2", "b2b_flat_indemnity", 4000]]',
    'b40-0004')$$), '^LG010 .*L441-10', 'not for an invoice due on or after the opening (L441-10 II)');
select lives_ok($$select pg_temp.eng('06', 'charge', '2026-10-01', '[["1", "b2b_flat_indemnity", 4000]]',
    'b40-0005')$$, 'for an invoice due before the opening, charged before it: accepted');
insert into public.account_hold (organization_id, client_organization_id, portfolio_id, account_id, kind, scope, reason)
values ('00000000-0000-0000-0000-0000000052aa', '00000000-0000-0000-0000-0000000052a1',
        '52000000-0000-0000-0000-0000000000a1', pg_temp.f('09'), 'dispute', array['outbound'], 'contestation');
select matches(pg_temp.err($$select pg_temp.eng('09', 'charge', '2026-10-01', '[["1", "b2b_flat_indemnity", 4000]]',
    'b40-0006')$$), '^LG010 .*C-370/21', 'not while the debtor disputes the invoice (CJUE C-370/21, OQ-56)');
insert into public.contract_terms (account_id, claim_item_id, terms, evidence_document_id, source, reason)
values (pg_temp.f('01'), pg_temp.it('01', '2'), '{"seller_included": ["b2b_flat_indemnity"]}',
        '52d10000-0000-0000-0000-000000000001', 'ops', 'facturée par le cédant');
select matches(pg_temp.err($$select pg_temp.eng('01', 'charge', '2026-10-01', '[["2", "b2b_flat_indemnity", 4000]]',
    'b40-0007')$$), '^LG010 .*seller', 'not when the seller already charged it (one €40 per late item)');
select lives_ok($$select pg_temp.eng('01', 'charge', '2026-10-01', '[["1", "b2b_flat_indemnity", 4000]]',
    'b40-0008')$$, 'a €40 on a late B2B invoice in euros: accepted');
select matches(pg_temp.err($$select pg_temp.eng('01', 'charge', '2026-10-02', '[["1", "b2b_flat_indemnity", 4000]]',
    'b40-0009')$$), '^LG010 .*once', 'once per item (CJUE C-370/21 pt 26)');
select lives_ok($$select pg_temp.rev((select id from public.ledger_entry where idempotency_key = 'b40-0008'),
    '2026-10-03', 'b40-rev-0008')$$, 'reversed (a reversal row of ledger_post_set)…');
select lives_ok($$select pg_temp.eng('01', 'charge', '2026-10-03', '[["1", "b2b_flat_indemnity", 4000]]',
    'b40-0010')$$, '… it can be charged again');
-- only once the invoice is late (review round 1: L441-10 II « … dans le cas où les sommes dues sont réglées après cette
-- date »; « … exigibles le jour suivant la date de règlement … »); file 12's invoice 1 is due on 25/11
select matches(pg_temp.err($$select pg_temp.eng('12', 'charge', '2026-11-10', '[["1", "b2b_flat_indemnity", 4000]]',
    'late-0001')$$), '^LG010 .*réglées après cette date', 'no €40 before the due date');
select matches(pg_temp.err($$select pg_temp.eng('12', 'charge', '2026-11-25', '[["1", "b2b_flat_indemnity", 4000]]',
    'late-0002')$$), '^LG010 .*réglées après cette date', 'nor on the due date itself');
select matches(pg_temp.err($$select pg_temp.eng('12', 'accrual', '2026-11-26', '[["1", "late_penalty", 700]]',
    'late-0003')$$), '^LG010 .*jour suivant',
  'no penalties accrued up to the due date (an accrual dated 26/11 covers the days up to 25/11)');
select lives_ok($$select pg_temp.eng('12', 'accrual', '2026-11-27', '[["1", "late_penalty", 30]]', 'late-0004')$$,
  'penalties for 26/11, the day after the due date: accepted');
select lives_ok($$select pg_temp.eng('12', 'charge', '2026-11-26', '[["1", "b2b_flat_indemnity", 4000]]',
    'late-0005')$$, 'the €40 the day after the due date: accepted');
-- a judge's delay ends on its last day (C. civ. 1343-5 al. 4)
select pg_temp.event('12', 'judicial_delay', '2026-11-01',
  '{"from": "2026-11-01", "to": "2026-11-20", "reduced_rate": false, "capital_first": false}');
select matches(pg_temp.err($$select pg_temp.eng('12', 'charge', '2026-11-20', '[["2", "b2b_flat_indemnity", 4000]]',
    'late-0006')$$), '^LG010 .*1343-5', 'no charge on the last day of a judge''s delay');
select lives_ok($$select pg_temp.eng('12', 'charge', '2026-11-21', '[["2", "b2b_flat_indemnity", 4000]]',
    'late-0007')$$, 'the day after it: accepted');

-- Charges inside a stop (§3.3 #6) --------------------------------------------------------------------------------
select pg_temp.event('02', 'formal_notice', '2026-10-01', '{"sent_on": "2026-09-28", "received_on": "2026-10-01",
  "method": "lrar", "regularisation_days": 15}');
select pg_temp.event('02', 'surendettement_admissible', '2026-10-10');
select matches(pg_temp.err($$select pg_temp.eng('02', 'charge', '2026-10-10', '[["1", "statutory_indemnity", 7200]]',
    'stop-0001')$$), '^LG010 .*L722-14', 'no new indemnity from the admissibility (C. conso L722-14)');
select lives_ok($$select pg_temp.eng('02', 'charge', '2026-10-09', '[["1", "statutory_indemnity", 7200]]',
    'stop-0002')$$, 'the day before: accepted');
select matches(pg_temp.err($$select pg_temp.eng('07', 'charge', '2026-10-05', '[["1", "contractual_indemnity", 9000]]',
    'stop-0003')$$), '^LG010 .*L622-28', 'nor after an opening (C. com. L622-28)');
select pg_temp.event('04', 'judicial_delay', '2026-10-05',
  '{"from": "2026-10-05", "to": "2026-12-31", "reduced_rate": false, "capital_first": false}');
select matches(pg_temp.err($$select pg_temp.eng('04', 'charge', '2026-10-06', '[["1", "contractual_indemnity", 9000]]',
    'stop-0004')$$), '^LG010 .*1343-5', 'nor during the judge''s delay (C. civ. 1343-5 al. 4)');
-- a voided stop no longer stops
select pg_temp.event('08', 'surendettement_admissible', '2026-10-01');
insert into public.account_event (account_id, kind, event_date, details, source, voids_event_id, reason)
select account_id, kind, event_date, '{}', 'ops', id, 'saisi sur le mauvais dossier'
from public.account_event where account_id = pg_temp.f('08') and kind = 'surendettement_admissible';
select lives_ok($$select pg_temp.eng('08', 'charge', '2026-10-26', '[["1", "b2b_flat_indemnity", 4000]]',
    'stop-0005')$$, 'a voided event stops nothing');
-- a surendettement hold without its legal date (review round 1): nothing is posted until ops give the date
insert into public.account_hold (organization_id, client_organization_id, portfolio_id, account_id, kind, scope,
                                 evidence_document_id, reason)
values ('00000000-0000-0000-0000-0000000052aa', '00000000-0000-0000-0000-0000000052a1',
        '52000000-0000-0000-0000-0000000000a1', pg_temp.f('13'), 'surendettement', array['outbound'],
        '52d10000-0000-0000-0000-000000000013', 'dossier déposé');
select matches(pg_temp.err($$select pg_temp.eng('13', 'charge', '2026-10-15', '[["1", "statutory_indemnity", 4000]]',
    'stop-0006')$$), '^LG010 .*date légale.*L722-14', 'no charge while the admissibility date is missing');
select matches(pg_temp.err($$select pg_temp.eng('13', 'accrual', '2026-10-15', '[["1", "late_interest", 300]]',
    'stop-0007')$$), '^LG010 .*date légale', 'nor any accrual');
insert into public.account_event (account_id, kind, event_date, details, evidence_document_id, source, account_hold_id,
                                  reason)
select pg_temp.f('13'), 'surendettement_admissible', '2026-10-20', '{}', '52d10000-0000-0000-0000-000000000013', 'ops',
       h.id, 'recevabilité'
from public.account_hold h where h.account_id = pg_temp.f('13');
select lives_ok($$select pg_temp.eng('13', 'charge', '2026-10-15', '[["1", "statutory_indemnity", 4000]]',
    'stop-0008')$$, 'once the date is given, a charge before it: accepted');

-- Reversal rows and the restatement set (§9.4 d) ------------------------------------------------------------------
-- a payment of 200,00 € allocated on 05/10 to file 01: the penalties first (1343-1), then principal
create function pg_temp.payment() returns void language plpgsql as $$
declare s uuid := '52e10000-0000-0000-0000-000000000001';
begin
  insert into public.bank_statement (id, organization_id, bank_account_id, currency, format, file_name, file_sha256,
                                     size_bytes, storage_path)
  values (s, '00000000-0000-0000-0000-0000000052aa', '52800000-0000-0000-0000-0000000000aa', 'EUR', 'camt053', 'r.xml',
          encode(sha256(convert_to(s::text, 'UTF8')), 'hex'), 1, 'test/' || s);
  update public.bank_statement set status = 'uploaded', uploaded_at = now() where id = s;
  insert into public.bank_transaction (id, organization_id, bank_account_id, statement_id, line_no, dedup_key,
                                       direction, amount_minor, currency, booking_date, kind)
  values (s, '00000000-0000-0000-0000-0000000052aa', '52800000-0000-0000-0000-0000000000aa', s, 1, 't:' || s, 'credit',
          20000, 'EUR', '2026-10-05', 'debtor_credit');
  insert into public.payment (id, organization_id, bank_account_id, bank_transaction_id, channel, method, amount_minor,
                              currency, booking_date, account_id, status, match_method, matched_at)
  values ('52f10000-0000-0000-0000-000000000001', '00000000-0000-0000-0000-0000000052aa',
          '52800000-0000-0000-0000-0000000000aa', s, 'camt053', 'sct', 20000, 'EUR', '2026-10-05', pg_temp.f('01'),
          'matched', 'rf_structured', now());
  perform private.allocation_begin();
  insert into pg_temp._alloc_target (payment_id, ord, account_id, outcome, effective_date, policy, inputs_hash)
  values ('52f10000-0000-0000-0000-000000000001', 1, pg_temp.f('01'), 'allocate', '2026-10-05',
          '{"accessory_rank": "before_principal", "unclassified": "last"}', repeat('0', 64));
  insert into pg_temp._alloc_line (payment_id, seq, claim_item_id, component, amount_minor) values
    ('52f10000-0000-0000-0000-000000000001', 1, pg_temp.it('01', '1'), 'late_penalty', 1000),
    ('52f10000-0000-0000-0000-000000000001', 2, pg_temp.it('01', '1'), 'principal', 19000);
  perform private.post_allocations('00000000-0000-0000-0000-0000000052aa', 'ready', 'alloc-1');
end $$;
select lives_ok($$select pg_temp.payment()$$, 'the payment is allocated: 10,00 € of penalties first (1343-1), then principal');
select is(pg_temp.bal('01', '1', 'late_penalty'), 0::bigint, 'the penalties are paid');
select throws_ok($$select pg_temp.rev((select id from public.ledger_entry where idempotency_key = 'acc-b2b-01'),
    '2026-10-06', 'rest-split-01')$$,
  'LG007', null, 'the accrual alone cannot be reversed under its allocation (I6): the split set fails');
select lives_ok($$
  select private.ledger_post_set_begin();
  insert into pg_temp._lps_entry (entry_no, organization_id, entry_type, effective_date, idempotency_key,
                                  reverses_entry_id, reason)
  select 1, '00000000-0000-0000-0000-0000000052aa'::uuid, 'reversal', '2026-10-05'::date, 'rest-0001', e.id, 'recalcul'
  from public.ledger_entry e where e.entry_type = 'allocation' and e.account_id = pg_temp.f('01')
  union all
  select 2, '00000000-0000-0000-0000-0000000052aa', 'reversal', '2026-10-05', 'rest-0002', e.id, 'recalcul'
  from public.ledger_entry e where e.idempotency_key = 'acc-b2b-01';
  insert into pg_temp._lps_entry (entry_no, organization_id, entry_type, effective_date, idempotency_key, account_id,
                                  source_type, source_id, engine_version, inputs_hash, rule_pack_version_id) values
    (3, '00000000-0000-0000-0000-0000000052aa', 'accrual', '2026-10-05', 'rest-0003', pg_temp.f('01'), 'engine',
     'rule:penalties', 'engine-1', repeat('c', 64), pg_temp.pv('01'));
  insert into pg_temp._lps_entry (entry_no, organization_id, entry_type, effective_date, idempotency_key, account_id,
                                  payment_id, source_type, source_id, engine_version, inputs_hash) values
    (4, '00000000-0000-0000-0000-0000000052aa', 'allocation', '2026-10-05', 'rest-0004', pg_temp.f('01'),
     '52f10000-0000-0000-0000-000000000001', 'engine_run', 'test', 'alloc-2', repeat('d', 64));
  insert into pg_temp._lps_line (entry_no, line_no, book, amount_minor, currency, claim_item_id, component) values
    (3, 1, 'debtor_receivable', 800, 'EUR', pg_temp.it('01', '1'), 'late_penalty'),
    (3, 2, 'owner_claim', -800, 'EUR', null, 'late_penalty'),
    (4, 1, 'unallocated_payment', 20000, 'EUR', null, null),
    (4, 2, 'client_payable', -20000, 'EUR', null, null),
    (4, 3, 'debtor_receivable', -800, 'EUR', pg_temp.it('01', '1'), 'late_penalty'),
    (4, 4, 'debtor_receivable', -19200, 'EUR', pg_temp.it('01', '1'), 'principal'),
    (4, 5, 'owner_claim', 800, 'EUR', null, 'late_penalty'),
    (4, 6, 'owner_claim', 19200, 'EUR', null, 'principal');
  select private.ledger_post_set();
$$, 'the restatement in one set (allocation reversed, accrual reversed and re-posted, allocation re-posted) passes');
select is(array[pg_temp.bal('01', '1', 'late_penalty'), pg_temp.bal('01', '1', 'principal')],
  array[0, 30800]::bigint[], 'the item''s penalties paid and its principal as the new split leaves them');
select is((select array_agg(r.line_no || ':' || (r.amount_minor = -o.amount_minor and r.ledger_account_id = o.ledger_account_id)
                            order by r.line_no)
           from public.ledger_entry e
           join public.ledger_posting r on r.entry_id = e.id
           join public.ledger_posting o on o.entry_id = e.reverses_entry_id and o.line_no = r.line_no
           where e.idempotency_key = 'rest-0001'),
  array['1:true', '2:true', '3:true', '4:true', '5:true', '6:true'],
  'a reversal row''s lines are the reversed entry''s, negated, on the same ledger accounts');
select is((select e.payment_id = t.payment_id and e.account_id = t.account_id and e.reason = 'recalcul'
           from public.ledger_entry e join public.ledger_entry t on t.id = e.reverses_entry_id
           where e.idempotency_key = 'rest-0001'), true, 'and its scope and payment are the reversed entry''s');
select throws_ok($$
  select private.ledger_post_set_begin();
  insert into pg_temp._lps_entry (entry_no, organization_id, entry_type, effective_date, idempotency_key,
                                  reverses_entry_id, reason)
  select 1, '00000000-0000-0000-0000-0000000052aa', 'reversal', '2026-10-07', 'rest-again-01', e.id, 'encore'
  from public.ledger_entry e where e.idempotency_key = 'acc-b2b-01';
  select private.ledger_post_set();
$$, 'LG003', null, 'an entry is reversed once');
select throws_ok($$
  select private.ledger_post_set_begin();
  insert into pg_temp._lps_entry (entry_no, organization_id, entry_type, effective_date, idempotency_key,
                                  reverses_entry_id, reason)
  select 1, '00000000-0000-0000-0000-0000000052aa', 'reversal', '2026-10-07', 'rest-lines-01', e.id, 'avec lignes'
  from public.ledger_entry e where e.idempotency_key = 'acc-pro-01';
  insert into pg_temp._lps_line (entry_no, line_no, book, amount_minor, currency, claim_item_id, component) values
    (1, 1, 'debtor_receivable', -2000, 'EUR', pg_temp.it('04', '1'), 'late_interest'),
    (1, 2, 'owner_claim', 2000, 'EUR', null, 'late_interest');
  select private.ledger_post_set();
$$, 'LG006', null, 'a reversal row brings no line of its own');
create function pg_temp.rev_rows(p_keys text[], p_org uuid default '00000000-0000-0000-0000-0000000052aa',
                                 p_source_type text default null) returns text language plpgsql as $$
begin
  perform private.ledger_post_set_begin();
  insert into pg_temp._lps_entry (entry_no, organization_id, entry_type, effective_date, idempotency_key,
                                  reverses_entry_id, reason, source_type)
  select k.ord::integer, p_org, 'reversal', '2026-10-28', 'rv-' || md5(k.key || k.ord), e.id, 'test', p_source_type
  from unnest(p_keys) with ordinality k (key, ord) join public.ledger_entry e on e.idempotency_key = k.key;
  perform private.ledger_post_set();
  return 'ok';
exception when others then
  return sqlstate || ' ' || sqlerrm;
end $$;
select matches(pg_temp.rev_rows(array['wlist-0004', 'wlist-0004']), '^LG003 ',
  'an entry is reversed once, even twice in one request');
select matches(pg_temp.rev_rows(array['b40-rev-0008']), '^LG003 .*reversal row', 'a reversal is never reversed');
select matches(pg_temp.rev_rows(array['owe-b-0001']), '^LG003 ', 'nor another servicer''s entry');
select matches(pg_temp.rev_rows(array['wlist-0004'], p_source_type => 'engine'), '^LG006 .*only an engine entry',
  'only an engine entry is the engine''s (a reversal row is not)');
select lives_ok($$
  select private.ledger_post_set_begin();
  insert into pg_temp._lps_entry (entry_no, organization_id, entry_type, effective_date, idempotency_key, source_type,
                                  source_id)
  values (1, '00000000-0000-0000-0000-0000000052aa', 'cash_in', '2026-10-05', 'cashin-0001', 'bank_statement',
          '52e10000-0000-0000-0000-000000000001');
  insert into pg_temp._lps_line (entry_no, line_no, book, amount_minor, currency, bank_account_id) values
    (1, 1, 'client_money_cash', 5000, 'EUR', '52800000-0000-0000-0000-0000000000aa'),
    (1, 2, 'unallocated_payment', -5000, 'EUR', null);
  select private.ledger_post_set();
$$, 'money received (cash_in)…');
select matches(pg_temp.rev_rows(array['cashin-0001']), '^LG003 .*reversal row', '… is never reversed (ledger_reverse''s rule)');
select is(pg_temp.rev_rows(array['wlist-0004']), 'ok', 'a reversal row of an engine entry alone passes');

-- private.check_allocation_lines (§9.4 c), on its own --------------------------------------------------------------
create function pg_temp.cal(p_lines jsonb) returns text language plpgsql as $$
begin
  drop table if exists pg_temp._cal_line;
  create temp table _cal_line (ref text, ord bigint, account_id uuid, effective_date date, currency char(3),
                               claim_item_id uuid, component text, amount_minor bigint) on commit drop;
  insert into pg_temp._cal_line
  select l ->> 'ref', (l ->> 'ord')::bigint, pg_temp.f(l ->> 'file'), (l ->> 'date')::date, l ->> 'currency',
         pg_temp.it(l ->> 'item_file', l ->> 'item'), l ->> 'component', (l ->> 'amount')::bigint
  from jsonb_array_elements(p_lines) l;
  perform private.check_allocation_lines();
  return 'ok';
exception when others then
  return sqlstate || ' ' || sqlerrm;
end $$;
select is(pg_temp.cal('[{"ref": "p1", "ord": 1, "file": "04", "date": "2026-10-05", "currency": "EUR",
                         "item_file": "04", "item": "1", "component": "principal", "amount": 100}]'),
  'LG006 allocation: payment p1 pays principal while interest of the same debt is due (1343-1)',
  'it refuses principal while the item''s interest is due (C. civ. 1343-1)');
select is(pg_temp.cal('[{"ref": "p2", "ord": 1, "file": "06", "date": "2026-10-05", "currency": "EUR",
                         "item_file": "06", "item": "2", "component": "principal", "amount": 10001}]'),
  'LG007 allocation: payment p2 would take an item below what it owes as a whole',
  'and an item taken below what it owes as a whole');
select matches(pg_temp.cal('[{"ref": "p3", "ord": 1, "file": "06", "date": "2026-10-05", "currency": "EUR",
                              "item_file": "01", "item": "2", "component": "principal", "amount": 100}]'),
  '^LG006 .*outside its file', 'and a line on another file''s item');
select matches(pg_temp.cal('[{"ref": "p4", "ord": 1, "file": "06", "date": "2026-10-05", "currency": "USD",
                              "item_file": "06", "item": "2", "component": "principal", "amount": 100}]'),
  '^LG002 ', 'and a line in another currency than the file''s');
select matches(pg_temp.cal('[{"ref": "p5", "ord": 1, "file": "06", "date": "2026-09-29", "currency": "EUR",
                              "item_file": "06", "item": "2", "component": "principal", "amount": 100}]'),
  '^LG006 .*servicing', 'and a date before the servicing started');
select matches(pg_temp.cal('[{"ref": "p7", "ord": 1, "file": "06", "date": "2026-10-05", "currency": "EUR",
                              "item_file": "06", "item": "2", "component": "principal", "amount": 0}]'),
  '^LG006 .*outside its file', 'and a line of no amount');
select matches(pg_temp.cal('[{"ref": "p8", "ord": 1, "file": "06", "date": "2026-10-05", "currency": "EUR",
                              "item_file": "06", "item": "2", "component": "principal", "amount": -100}]'),
  '^LG006 .*outside its file', 'or a negative one');
select is(pg_temp.cal('[{"ref": "p6", "ord": 1, "file": "06", "date": "2026-10-05", "currency": "EUR",
                         "item_file": "06", "item": "2", "component": "principal", "amount": 10000}]'), 'ok',
  'a valid line passes');

select * from finish();
rollback;
