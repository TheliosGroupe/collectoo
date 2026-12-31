-- M3c-1 step 1 (migration 20261214090000; plan docs/design/m3c-1-plan.md §4.1; ADR-0015 « M3c-1 step 1 »): the ledger's
-- set functions read every row by its key, and I6 sees direct payments.
-- * the settings, the rights and the index the reads rest on (the rows read themselves are bounded in
--   worker/tests/test_ledger_post_set_reads_integration.py);
-- * the one new refusal: LG007 when an entry would take below zero a receivable a direct payment credited, from the
--   payment's date on;
-- * everything else as it was, message by message: the owner and the servicing start of a file with several ownership
--   periods, each clause of the three statement guards (LG002, LG003), the cover check of an engine entry's reversal.
begin;
select plan(51);

-- Catalogue -----------------------------------------------------------------------------------------------------
select is((select jsonb_object_agg(p.proname, jsonb_build_array(p.prosecdef, coalesce((select jsonb_agg(c order by c)
                                                                                       from unnest(p.proconfig) c), '[]')))
           from pg_proc p where p.pronamespace = 'private'::regnamespace
             and p.proname in ('ledger_entry_verify', 'ledger_post_set', 'ledger_account_guard', 'ledger_posting_guard',
                               'ledger_entry_guard', 'remitted_cover_check', 'check_allocation_lines')),
  '{"check_allocation_lines": [false, ["enable_seqscan=off", "search_path=\"\""]],
    "ledger_entry_verify": [false, ["enable_seqscan=off", "search_path=\"\""]],
    "ledger_post_set": [true, ["enable_seqscan=off", "search_path=\"\""]],
    "ledger_account_guard": [false, ["enable_seqscan=off", "search_path=\"\""]],
    "ledger_posting_guard": [false, ["enable_seqscan=off", "search_path=\"\""]],
    "ledger_entry_guard": [false, ["enable_seqscan=off", "search_path=\"\""]],
    "remitted_cover_check": [true, ["enable_seqscan=off", "search_path=\"\""]]}'::jsonb,
  'the set''s functions read by key whatever the statistics and whatever plan a small post left (enable_seqscan off); '
  'never enable_nestloop off: a one-entry post would read the whole ledger');
select is((select array_agg(p.oid::regprocedure::text order by 1) from pg_proc p
           where p.prosrc ~ 'insert into public\.ledger_(entry|posting|account)\M'
             and not coalesce('enable_seqscan=off' = any (p.proconfig), false)), null,
  'and so does every function that writes to the ledger: PostgreSQL plans its own foreign-key checks under the settings of '
  'the function that inserts, and keeps their plan for the session');
select is((select array_agg(r || ' ' || p.proname order by r, p.proname)
           from pg_proc p cross join unnest(array['anon', 'authenticated', 'service_role']) r
           where p.pronamespace = 'private'::regnamespace and p.proname in ('ledger_post_set', 'check_allocation_lines')
             and has_function_privilege(r, p.oid, 'execute')), null,
  'ledger_post_set and check_allocation_lines stay callable by the definer functions only');
select is((select array_agg(t.tgname::text order by t.tgname::text) from pg_trigger t
           where t.tgrelid in ('public.ledger_account'::regclass, 'public.ledger_entry'::regclass,
                               'public.ledger_posting'::regclass)
             and not t.tgisinternal and t.tgenabled <> 'A'), null, 'every check of the ledger still fires ALWAYS');
select is((select array_agg(c.relname::text || ' ' || k.ord order by c.relname, k.ord)
           from pg_index i join pg_class c on c.oid = i.indexrelid join pg_am m on m.oid = c.relam
           cross join lateral unnest(i.indkey::int2[]) with ordinality k (att, ord)
           join pg_attribute a on a.attrelid = i.indrelid and a.attnum = k.att and a.attname = 'account_id'
           where i.indrelid = 'public.claim_ownership_period'::regclass and m.amname = 'btree' and k.ord <= i.indnkeyatts),
  null, 'no btree of the ownership periods has the file as a key column: a read by file has one index, the exclusion''s');
select is((select pg_get_indexdef('public.claim_ownership_period_owner_idx'::regclass)),
  'CREATE INDEX claim_ownership_period_owner_idx ON public.claim_ownership_period USING btree (owner_organization_id) '
  'INCLUDE (account_id)', 'an owner''s files are still read by the owner, from the index alone');

-- Fixtures ------------------------------------------------------------------------------------------------------
insert into public.organization (id, kind, legal_name) values
  ('00000000-0000-0000-0000-0000000056aa', 'servicer', 'Cabinet A'),
  ('00000000-0000-0000-0000-0000000056bb', 'servicer', 'Cabinet B');
insert into public.organization (id, kind, servicer_organization_id, legal_name) values
  ('00000000-0000-0000-0000-0000000056a1', 'creditor_client', '00000000-0000-0000-0000-0000000056aa', 'Client A1'),
  ('00000000-0000-0000-0000-0000000056a2', 'creditor_client', '00000000-0000-0000-0000-0000000056aa', 'Client A2'),
  ('00000000-0000-0000-0000-0000000056b1', 'creditor_client', '00000000-0000-0000-0000-0000000056bb', 'Client B1');
insert into public.portfolio (id, organization_id, client_organization_id, name) values
  ('56a00000-0000-0000-0000-0000000000a1', '00000000-0000-0000-0000-0000000056aa', '00000000-0000-0000-0000-0000000056a1', 'P1'),
  ('56a00000-0000-0000-0000-0000000000a3', '00000000-0000-0000-0000-0000000056aa', '00000000-0000-0000-0000-0000000056a1', 'P3'),
  ('56a00000-0000-0000-0000-0000000000a2', '00000000-0000-0000-0000-0000000056aa', '00000000-0000-0000-0000-0000000056a2', 'P2'),
  ('56a00000-0000-0000-0000-0000000000b1', '00000000-0000-0000-0000-0000000056bb', '00000000-0000-0000-0000-0000000056b1', 'PB');
create function pg_temp.f(p_n integer) returns uuid language sql as $$
  select ('56a10000-0000-0000-0000-' || lpad(p_n::text, 12, '0'))::uuid;
$$;
create function pg_temp.it(p_n integer) returns uuid language sql as $$
  select ('56a20000-0000-0000-0000-' || lpad(p_n::text, 12, '0'))::uuid;
$$;
-- 1 to 6: files of client A1 (portfolio P1), 7: of A1's other portfolio, 8: of A2, 9: of the other servicer
insert into public.account (id, organization_id, client_organization_id, portfolio_id, claim_type_code, external_ref,
                            legal_regime, status)
select pg_temp.f(g),
       case when g = 9 then '00000000-0000-0000-0000-0000000056bb' else '00000000-0000-0000-0000-0000000056aa' end::uuid,
       case g when 9 then '00000000-0000-0000-0000-0000000056b1' when 8 then '00000000-0000-0000-0000-0000000056a2'
              else '00000000-0000-0000-0000-0000000056a1' end::uuid,
       case g when 9 then '56a00000-0000-0000-0000-0000000000b1' when 8 then '56a00000-0000-0000-0000-0000000000a2'
              when 7 then '56a00000-0000-0000-0000-0000000000a3' else '56a00000-0000-0000-0000-0000000000a1' end::uuid,
       'professional_loan', 'K-' || g, 'professional_credit', 'in_collection'
from generate_series(1, 9) g;
insert into public.claim_item (id, account_id, kind, ref, due_date, original_minor)
select pg_temp.it(g), pg_temp.f(g), 'invoice', 'I-' || g, '2026-08-01', 1 from generate_series(1, 9) g;
-- file 6 changes owner on 10/10 and has none from 20/10 on; every other file is its client's
insert into public.claim_ownership_period (account_id, owner_organization_id, servicer_organization_id, mandate_type,
                                           valid_from, valid_to)
select a.id, a.client_organization_id, a.organization_id, 'mandate_amicable', date '2026-09-30',
       case when a.id = pg_temp.f(6) then date '2026-10-10' end
from public.account a where a.id in (select pg_temp.f(g) from generate_series(1, 9) g)
union all
select pg_temp.f(6), '00000000-0000-0000-0000-0000000056a2', '00000000-0000-0000-0000-0000000056aa', 'mandate_amicable',
       '2026-10-10', '2026-10-20';
insert into public.payment (id, organization_id, channel, method, amount_minor, currency, booking_date, status) values
  ('56a30000-0000-0000-0000-0000000000a1', '00000000-0000-0000-0000-0000000056aa', 'psp', 'sct', 100, 'EUR', '2026-10-02', 'unmatched'),
  ('56a30000-0000-0000-0000-0000000000b1', '00000000-0000-0000-0000-0000000056bb', 'psp', 'sct', 100, 'EUR', '2026-10-02', 'unmatched');

create function pg_temp.err(p_sql text) returns text language plpgsql as $$
begin
  execute p_sql;
  perform private.ledger_check_now();
  return 'ok';
exception when others then
  return sqlstate || ' ' || sqlerrm;
end $$;
-- a correction of file p_n's principal (private.ledger_post, its checks run at once)
create function pg_temp.adj(p_n integer, p_day date, p_amount bigint, p_key text, p_source text default null)
returns uuid language plpgsql as $$
declare v uuid;
begin
  select x.entry_id into v from private.ledger_post('00000000-0000-0000-0000-0000000056aa', 'adjustment', p_day, p_key,
    jsonb_build_array(
      jsonb_build_object('book', 'debtor_receivable', 'amount_minor', p_amount, 'currency', 'EUR',
                         'claim_item_id', pg_temp.it(p_n), 'component', 'principal'),
      jsonb_build_object('book', 'owner_claim', 'amount_minor', -p_amount, 'currency', 'EUR', 'component', 'principal')),
    jsonb_strip_nulls(jsonb_build_object('account_id', pg_temp.f(p_n), 'reason', 'test', 'source_type', p_source,
                                         'source_id', case when p_source is not null then 'x' end))) x;
  perform private.ledger_check_now();
  return v;
end $$;
-- one set of accruals of contractual interest: [file, day, amount], a file more than once if wanted
create function pg_temp.acc(p_rows jsonb, p_key text) returns setof uuid language plpgsql as $$
begin
  perform private.ledger_post_set_begin();
  insert into pg_temp._lps_entry (entry_no, organization_id, entry_type, effective_date, idempotency_key, account_id,
                                  source_type, source_id, engine_version, inputs_hash, rule_pack_version_id)
  select r.n, '00000000-0000-0000-0000-0000000056aa', 'accrual', (r.v ->> 1)::date, p_key || ':' || r.n,
         pg_temp.f((r.v ->> 0)::integer), 'engine', 'rule:test', 'engine-1', repeat('a', 64),
         (select v.id from private.rule_pack_version v where v.pack_code = 'professional_loan.professional_credit'
          order by v.effective_from, v.revision limit 1)
  from jsonb_array_elements(p_rows) with ordinality r (v, n);
  insert into pg_temp._lps_line (entry_no, line_no, book, amount_minor, currency, claim_item_id, component)
  select r.n, l.n, l.book, l.s * (r.v ->> 2)::bigint, 'EUR',
         case when l.n = 1 then pg_temp.it((r.v ->> 0)::integer) end, 'contractual_interest'
  from jsonb_array_elements(p_rows) with ordinality r (v, n)
  cross join (values (1, 'debtor_receivable', 1), (2, 'owner_claim', -1)) l (n, book, s);
  return query select x.entry_id from private.ledger_post_set() x order by x.entry_no;
  perform private.ledger_check_now();
end $$;
create function pg_temp.bal(p_n integer, p_component text, p_day date default 'infinity') returns bigint
language sql as $$
  select coalesce(sum(p.amount_minor), 0)::bigint from public.ledger_account la
  join public.ledger_posting p on p.ledger_account_id = la.id
  where la.claim_item_id = pg_temp.it(p_n) and la.component = p_component and p.effective_date <= p_day;
$$;

-- I6 and direct payments (LG007) ------------------------------------------------------------------------------------
-- file 1 owes 500,00; its debtor pays the client 200,00 on 05/10 (booked as the worker books it: a correction whose
-- source is the direct payment)
select pg_temp.adj(1, '2026-09-30', 50000, 'k1-open-01');
select lives_ok($$select pg_temp.adj(1, '2026-10-05', -20000, 'k1-direct-1', 'direct_payment')$$,
  'a direct payment of less than what is owed is booked');
select matches(pg_temp.err($$select pg_temp.adj(1, '2026-10-06', -30001, 'k1-low-0001')$$),
  '^LG007 ledger: entry [0-9a-f-]{36} would overdraw receivable [0-9a-f-]{36}$',
  'a later correction that takes the receivable one cent below zero is refused (LG007), the message of every other I6 '
  'refusal');
select matches(pg_temp.err($$select pg_temp.adj(1, '2026-10-01', -30001, 'k1-low-0002')$$), '^LG007 ',
  'and one dated before the payment too: the balance is below zero from the payment on');
select lives_ok($$select pg_temp.adj(1, '2026-10-06', -30000, 'k1-zero-001')$$,
  'a correction down to exactly zero passes: the payment and nothing more');
select is(pg_temp.bal(1, 'principal'), 0::bigint, 'and leaves zero');
-- « from the payment on » is every day from it, not today alone: file 8 owes 100,00, its debtor pays 60,00 on 05/10, and
-- 30,00 are added on 10/10. A correction of -60,00 dated 06/10 would leave it at -20,00 until then, and at 10,00 today
select pg_temp.adj(8, '2026-09-30', 10000, 'k8-open-01');
select pg_temp.adj(8, '2026-10-05', -6000, 'k8-direct-1', 'direct_payment');
select pg_temp.adj(8, '2026-10-10', 3000, 'k8-more-01');
select matches(pg_temp.err($$select pg_temp.adj(8, '2026-10-06', -6000, 'k8-low-0001')$$), '^LG007 ',
  'a correction that takes the receivable below zero for some days after the payment is refused, though it is owed money '
  'again today');
-- the same correction booked before this rule (the check off meanwhile). What raises the receivable is never refused, even
-- when it stays below zero; what lowers it more is
alter table public.ledger_entry disable trigger ledger_entry_balanced;
select pg_temp.adj(8, '2026-10-06', -6000, 'k8-before-1');
alter table public.ledger_entry enable always trigger ledger_entry_balanced;
select lives_ok($$select pg_temp.adj(8, '2026-10-06', 400, 'k8-raised-1')$$,
  'a receivable the old rule let below zero can be brought back up, by a part of the gap');
select matches(pg_temp.err($$select pg_temp.adj(8, '2026-10-06', -1, 'k8-lower-01')$$), '^LG007 ', 'and goes no lower');
-- file 2: the same without a payment — a correction is no payment, whatever its size (as before)
select pg_temp.adj(2, '2026-09-30', 50000, 'k2-open-01');
select pg_temp.adj(2, '2026-10-05', -20000, 'k2-plain-01');
select lives_ok($$select pg_temp.adj(2, '2026-10-06', -30001, 'k2-low-0001', 'manual_correction')$$,
  'a correction of another source credits nothing that must be kept: a receivable nobody paid may go below zero');
-- ... and what it was before the payment does not count: at -0,01 from 06/10, 1,00 added on 10/10
select pg_temp.adj(2, '2026-10-10', 100, 'k2-more-01');
select matches(pg_temp.err($$select pg_temp.adj(2, '2026-10-09', -99, 'k2-direct-1', 'direct_payment')$$), '^LG007 ',
  'a payment dated while it is below zero is refused');
select lives_ok($$select pg_temp.adj(2, '2026-10-10', -99, 'k2-direct-2', 'direct_payment')$$,
  'the same dated once it is owed again is booked: the days before it are not looked at');
-- file 3: a payment above what is owed is refused as such
select pg_temp.adj(3, '2026-09-30', 50000, 'k3-open-01');
select matches(pg_temp.err($$select pg_temp.adj(3, '2026-10-05', -50001, 'k3-direct-1', 'direct_payment')$$), '^LG007 ',
  'a direct payment above what the receivable holds is refused');
select pg_temp.adj(3, '2026-10-08', 100, 'k3-more-01');
select matches(pg_temp.err($$select pg_temp.adj(3, '2026-10-05', -50001, 'k3-direct-2', 'direct_payment')$$), '^LG007 ',
  'and one above what it held on its day, whatever was added later');
-- file 4: interest accrued, paid directly to the client; its accrual cannot be taken back, before or after the payment's
-- own cancellation (a returned allocation reads the same)
create temp table t (k text primary key, v uuid);
insert into t select 'acc4', x from pg_temp.acc('[[4, "2026-10-01", 1000]]', 'k4-accrual') x;
create function pg_temp.pay_interest(p_day date, p_amount bigint, p_key text) returns uuid language sql as $$
  select x.entry_id from private.ledger_post('00000000-0000-0000-0000-0000000056aa', 'adjustment', p_day, p_key,
    jsonb_build_array(
      jsonb_build_object('book', 'debtor_receivable', 'amount_minor', -p_amount, 'currency', 'EUR',
                         'claim_item_id', pg_temp.it(4), 'component', 'contractual_interest'),
      jsonb_build_object('book', 'owner_claim', 'amount_minor', p_amount, 'currency', 'EUR',
                         'component', 'contractual_interest')),
    jsonb_build_object('account_id', pg_temp.f(4), 'reason', 'test', 'source_type', 'direct_payment', 'source_id', 'x')) x;
$$;
insert into t values ('direct4', pg_temp.pay_interest('2026-10-05', 600, 'k4-direct-1'));
select private.ledger_check_now();
select matches(pg_temp.err($$select private.ledger_reverse((select v from t where k = 'acc4'), 'k4-rev-0001', 'recalcul')$$),
  '^LG007 .*would overdraw receivable', 'the accrual a direct payment took from cannot be reversed: 6,00 were paid');
select lives_ok($$do $d$ begin
  perform private.ledger_reverse((select v from t where k = 'direct4'), 'k4-void-0001', 'versement annulé');
  perform private.ledger_check_now(); end $d$ $$, 'the direct payment itself can be cancelled');
select is(pg_temp.bal(4, 'contractual_interest'), 1000::bigint, 'and the interest is owed again');
select lives_ok($$do $d$ begin
  perform private.ledger_reverse((select v from t where k = 'acc4'), 'k4-rev-0002', 'recalcul', '2026-10-05');
  perform private.ledger_check_now(); end $d$ $$, 'then the accrual reversed from the payment''s day on passes: zero from then');

-- The owner and the servicing start, several periods (unchanged) ------------------------------------------------------
create temp table o on commit drop as
select row_number() over () as n, x as entry_id
from pg_temp.acc('[[6, "2026-10-09", 100], [6, "2026-10-10", 200], [5, "2026-10-10", 300], [6, "2026-09-30", 400],
                   [6, "2026-10-19", 500]]', 'k6-owner') x;
select is((select array_agg(o.n || ' ' || right(la.owner_organization_id::text, 4) || ' ' || p.amount_minor order by o.n)
           from o join public.ledger_posting p on p.entry_id = o.entry_id
           join public.ledger_account la on la.id = p.ledger_account_id where la.book = 'owner_claim'),
  array['1 56a1 -100', '2 56a2 -200', '3 56a1 -300', '4 56a1 -400', '5 56a2 -500'],
  'each entry credits the owner of its own day, the first day of a period included, the last excluded');
select is(pg_temp.err($$select pg_temp.acc('[[5, "2026-10-20", 100], [6, "2026-10-20", 100]]', 'k6-after')$$),
  'LG006 ledger: entry 2 is on an account not confirmed yet, before its servicing started, or without an owner',
  'a day after the last period has no owner');
select is(pg_temp.err($$select pg_temp.acc('[[5, "2026-09-29", 100]]', 'k5-before')$$),
  'LG006 ledger: entry 1 is on an account not confirmed yet, before its servicing started, or without an owner',
  'nor the day before servicing started');
select is(pg_temp.err($$select pg_temp.acc('[[9, "2026-10-05", 100]]', 'k9-other')$$),
  'LG002 ledger: entry 1 names an account outside this organization', 'another servicer''s file is refused first');
select is(pg_temp.err(format('select pg_temp.acc(%L, %L)', jsonb_build_array(jsonb_build_array(5, private.paris_today() + 1, 100)),
    'k5-tomorrow')),
  'LG006 ledger: entry 1 needs a past date, its reason, a valid key, and the account or payment its type requires',
  'an entry dated tomorrow is refused');
-- an entry without a file names its client: one of the servicer's (an advance, which needs no file)
create function pg_temp.advance(p_client uuid) returns text language plpgsql as $$
begin
  perform private.ledger_post_set_begin();
  insert into pg_temp._lps_entry (entry_no, organization_id, entry_type, effective_date, idempotency_key,
                                  client_organization_id, source_type, source_id, reason)
  values (1, '00000000-0000-0000-0000-0000000056aa', 'client_advance', '2026-10-05', 'k-advance-' || p_client, p_client,
          'client_advance', 'x', 'test');
  insert into pg_temp._lps_line (entry_no, line_no, book, amount_minor, currency) values
    (1, 1, 'due_to_servicer', 100, 'EUR'), (1, 2, 'client_payable', -100, 'EUR'),
    (1, 3, 'client_advance_receivable', 100, 'EUR'), (1, 4, 'due_from_client_funds', -100, 'EUR');
  perform private.ledger_post_set();
  return 'ok';
exception when sqlstate 'LG002' then
  return sqlstate || ' ' || sqlerrm;
end $$;
select is(array[pg_temp.advance('00000000-0000-0000-0000-0000000056a2'), pg_temp.advance('00000000-0000-0000-0000-0000000056b1'),
                pg_temp.advance('00000000-0000-0000-0000-0000000056aa')],
  array['ok', 'LG002 ledger: entry 1 pays no client of this servicer, or names a payment of another one',
        'LG002 ledger: entry 1 pays no client of this servicer, or names a payment of another one'],
  'an entry''s client is the servicer''s: another servicer''s is refused, and the servicer itself');

-- The ledger account guard, clause by clause (unchanged; the message names the account) ----------------------------------
insert into public.bank_account (id, organization_id, iban, currency, label, feed, opened_on, purpose, status) values
  ('56a40000-0000-0000-0000-0000000000a1', '00000000-0000-0000-0000-0000000056aa', 'FR3430001007940000000001001', 'EUR',
   'Fonds de tiers', 'camt053', '2026-01-01', 'client_funds', 'active'),
  ('56a40000-0000-0000-0000-0000000000a2', '00000000-0000-0000-0000-0000000056aa', 'FR1420041010050500013M02606', 'EUR',
   'Compte propre', null, '2026-01-01', 'own', 'active'),
  ('56a40000-0000-0000-0000-0000000000b1', '00000000-0000-0000-0000-0000000056bb', 'FR7630004000031234567890143', 'EUR',
   'Fonds de tiers B', 'camt053', '2026-01-01', 'client_funds', 'active');
insert into public.claim_item (id, account_id, kind, ref, due_date, original_minor, currency)
values (pg_temp.it(77), pg_temp.f(7), 'invoice', 'I-USD', '2026-08-01', 1, 'USD');
create function pg_temp.la(p jsonb) returns text language plpgsql as $$
declare v_id uuid := gen_random_uuid(); v text;
begin
  insert into public.ledger_account (id, organization_id, book, currency, client_organization_id, owner_organization_id,
                                     portfolio_id, account_id, claim_item_id, component, bank_account_id)
  values (v_id, coalesce(p ->> 'org', '00000000-0000-0000-0000-0000000056aa')::uuid, p ->> 'book',
          coalesce(p ->> 'cur', 'EUR'), (p ->> 'client')::uuid, (p ->> 'owner')::uuid, (p ->> 'portfolio')::uuid,
          (p ->> 'account')::uuid, (p ->> 'item')::uuid, p ->> 'component', (p ->> 'bank')::uuid);
  raise exception 'passed' using errcode = 'P0099';
exception when sqlstate 'LG002' then
  v := sqlstate || ' ' || sqlerrm;
  return case when v = 'LG002 ledger: ledger account ' || v_id || ' is not coherent (book, currency, component, tenant, item '
                       || 'or bank account)' then 'refused' else v end;
when sqlstate 'P0099' then
  return 'ok';
when foreign_key_violation then
  return sqlstate;
end $$;
create function pg_temp.claim(p jsonb default '{}') returns text language sql as $$
  select pg_temp.la('{"book": "owner_claim", "client": "00000000-0000-0000-0000-0000000056a1",
    "owner": "00000000-0000-0000-0000-0000000056b1", "portfolio": "56a00000-0000-0000-0000-0000000000a1",
    "component": "other_balances"}'::jsonb || p);
$$;
select is(jsonb_object_agg(x.k, x.v), '{"right": "ok", "of no servicer": "refused", "another servicer''s client": "refused",
    "another servicer''s client, no portfolio": "refused", "of no servicer, no client": "refused",
    "no such owner": "refused", "another client''s portfolio": "refused", "another servicer''s portfolio": "refused",
    "no such component": "refused", "no such currency": "refused", "an item in another currency": "refused",
    "client funds": "ok", "client funds on the own account": "refused", "own cash on the dedicated account": "refused",
    "another servicer''s bank account": "23503", "a bank account in another currency": "23503",
    "no such bank account": "23503"}'::jsonb,
  'a ledger account that is not coherent is refused, whatever is not, with the account named (a bank account that is not '
  'the servicer''s, in its currency, by the foreign key: 23503)')
from (values
  ('right', pg_temp.claim()),
  ('of no servicer', pg_temp.claim('{"org": "00000000-0000-0000-0000-0000000056a1"}')),
  ('another servicer''s client', pg_temp.claim('{"client": "00000000-0000-0000-0000-0000000056b1"}')),
  ('another servicer''s client, no portfolio', pg_temp.la('{"book": "client_payable",
     "client": "00000000-0000-0000-0000-0000000056b1"}')),
  ('of no servicer, no client', pg_temp.la('{"book": "unallocated_payment", "org": "00000000-0000-0000-0000-0000000056a1"}')),
  ('no such owner', pg_temp.claim('{"owner": "00000000-0000-0000-0000-0000000056ff"}')),
  ('another client''s portfolio', pg_temp.claim('{"portfolio": "56a00000-0000-0000-0000-0000000000a2"}')),
  ('another servicer''s portfolio', pg_temp.claim('{"portfolio": "56a00000-0000-0000-0000-0000000000b1"}')),
  ('no such component', pg_temp.claim('{"component": "none"}')),
  ('no such currency', pg_temp.claim('{"cur": "ZZZ"}')),
  ('an item in another currency', pg_temp.la(jsonb_build_object('book', 'debtor_receivable', 'component', 'other_balances',
     'client', '00000000-0000-0000-0000-0000000056a1', 'portfolio', '56a00000-0000-0000-0000-0000000000a3',
     'account', pg_temp.f(7), 'item', pg_temp.it(77)))),
  ('client funds', pg_temp.la('{"book": "client_money_cash", "bank": "56a40000-0000-0000-0000-0000000000a1"}')),
  ('client funds on the own account', pg_temp.la('{"book": "client_money_cash", "bank": "56a40000-0000-0000-0000-0000000000a2"}')),
  ('own cash on the dedicated account', pg_temp.la('{"book": "own_cash", "bank": "56a40000-0000-0000-0000-0000000000a1"}')),
  ('another servicer''s bank account', pg_temp.la('{"book": "client_money_cash", "bank": "56a40000-0000-0000-0000-0000000000b1"}')),
  ('a bank account in another currency', pg_temp.la('{"book": "client_money_cash", "cur": "USD", "bank": "56a40000-0000-0000-0000-0000000000a1"}')),
  ('no such bank account', pg_temp.la('{"book": "client_money_cash", "bank": "56a40000-0000-0000-0000-0000000000ff"}'))) x (k, v);

-- The cover check on an engine entry's reversal (its gap is 0: it settles nothing) ------------------------------------------
insert into t select 'acc5', x from pg_temp.acc('[[5, "2026-10-12", 700]]', 'k5-accrual') x;
select lives_ok($$do $d$ begin
  perform private.ledger_reverse((select v from t where k = 'acc5'), 'k5-rev-0001', 'recalcul');
  perform private.ledger_check_now(); end $d$ $$, 'an accrual''s reversal passes the remitted-reversal cover');
select is((select array_agg(e.entry_type::text || ' ' || private.remitted_cover_gap(r.id) order by e.entry_type)
           from public.ledger_entry r join public.ledger_entry e on e.id = r.reverses_entry_id
           where r.organization_id = '00000000-0000-0000-0000-0000000056aa'
             and e.entry_type in ('accrual', 'charge', 'capitalisation')),
  array['accrual 0', 'accrual 0'], 'whose gap is 0, as the check skips it for');

-- Files 5, 7 and 9 opened (their ledger accounts, for the posting guard's cases below)
select pg_temp.adj(7, '2026-10-01', 100, 'k7-open-01');
select pg_temp.adj(5, '2026-10-01', 100, 'k5-open-01');
select private.ledger_post('00000000-0000-0000-0000-0000000056bb', 'adjustment', '2026-10-01', 'k9-open-01',
  jsonb_build_array(
    jsonb_build_object('book', 'debtor_receivable', 'amount_minor', 100, 'currency', 'EUR', 'claim_item_id', pg_temp.it(9),
                       'component', 'principal'),
    jsonb_build_object('book', 'owner_claim', 'amount_minor', -100, 'currency', 'EUR', 'component', 'principal')),
  jsonb_build_object('account_id', pg_temp.f(9), 'reason', 'test'));

-- The entry guard, clause by clause (unchanged; the message names the entry): rows written as the owner, their lines never
-- posted, so no check of a commit runs from here on ----------------------------------------------
create function pg_temp.entry(p_id text, p jsonb default '{}') returns text language plpgsql as $$
declare
  d jsonb := jsonb_build_object('org', '00000000-0000-0000-0000-0000000056aa', 'client', '00000000-0000-0000-0000-0000000056a1',
    'portfolio', '56a00000-0000-0000-0000-0000000000a1', 'account', pg_temp.f(5), 'type', 'adjustment', 'lines', 2,
    'day', '2026-10-05') || p;
begin
  insert into public.ledger_entry (id, organization_id, client_organization_id, portfolio_id, account_id, entry_type,
                                   effective_date, line_count, idempotency_key, request_hash, reason, payment_id,
                                   reverses_entry_id, source_type, source_id)
  values (('56a90000-0000-0000-0000-0000000000' || p_id)::uuid, (d ->> 'org')::uuid, (d ->> 'client')::uuid,
          (d ->> 'portfolio')::uuid, (d ->> 'account')::uuid, d ->> 'type', (d ->> 'day')::date, (d ->> 'lines')::integer,
          'k-raw-guard-' || p_id, repeat('0', 64), 'test', (d ->> 'payment')::uuid, (d ->> 'reverses')::uuid,
          d ->> 'source_type', d ->> 'source_id');
  return 'ok';
exception when sqlstate 'LG002' or sqlstate 'LG003' then
  return sqlstate || ' ' || sqlerrm;
end $$;
create function pg_temp.outside(p_id text) returns text language sql as $$
  select 'LG002 ledger: entry 56a90000-0000-0000-0000-0000000000' || p_id
         || ' is outside its tenant (organization, client, portfolio, account, payment)';
$$;
select is(pg_temp.entry('01', '{"org": "00000000-0000-0000-0000-0000000056a1", "client": null, "portfolio": null, "account": null}'),
  pg_temp.outside('01'), 'an entry of an organization that is no servicer');
select is(pg_temp.entry('02', '{"client": "00000000-0000-0000-0000-0000000056b1", "portfolio": null, "account": null}'),
  pg_temp.outside('02'), 'of another servicer''s client');
select is(pg_temp.entry('03', '{"client": "00000000-0000-0000-0000-0000000056aa", "portfolio": null, "account": null}'),
  pg_temp.outside('03'), 'of the servicer named as its own client (it has no servicer: a null is no match)');
select is(pg_temp.entry('04', '{"portfolio": "56a00000-0000-0000-0000-0000000000b1", "account": null}'),
  pg_temp.outside('04'), 'on another servicer''s portfolio');
select is(pg_temp.entry('05', '{"portfolio": "56a00000-0000-0000-0000-0000000000a2", "account": null}'),
  pg_temp.outside('05'), 'on another client''s portfolio');
select is(pg_temp.entry('06', jsonb_build_object('account', pg_temp.f(7))), pg_temp.outside('06'),
  'on a file of the client''s other portfolio');
select is(pg_temp.entry('07', jsonb_build_object('account', pg_temp.f(9))), pg_temp.outside('07'),
  'on another servicer''s file');
select is(pg_temp.entry('08', '{"type": "allocation", "payment": "56a30000-0000-0000-0000-0000000000b1"}'),
  pg_temp.outside('08'), 'of another servicer''s payment');
select is(pg_temp.entry('09', '{"type": "allocation", "payment": "56a30000-0000-0000-0000-0000000000a1"}'), 'ok',
  'and an entry with every one of them right passes');

create function pg_temp.mismatch(p_id text) returns text language sql as $$
  select 'LG003 ledger: reversal 56a90000-0000-0000-0000-0000000000' || p_id || ' does not match the entry it reverses';
$$;
-- the entry reversed: 09 above (an allocation of file 5, 2 lines, 05/10)
create function pg_temp.rev(p_id text, p jsonb default '{}') returns text language sql as $$
  select pg_temp.entry(p_id, '{"type": "reversal", "reverses": "56a90000-0000-0000-0000-000000000009",
    "payment": "56a30000-0000-0000-0000-0000000000a1"}'::jsonb || p);
$$;
select is(pg_temp.rev('11', '{"client": "00000000-0000-0000-0000-0000000056a2", "portfolio": null, "account": null}'),
  pg_temp.mismatch('11'), 'a reversal with another client');
select is(pg_temp.rev('12', '{"account": null}'), pg_temp.mismatch('12'), 'without the file');
select is(pg_temp.rev('13', jsonb_build_object('portfolio', '56a00000-0000-0000-0000-0000000000a3', 'account', pg_temp.f(7))),
  pg_temp.mismatch('13'), 'on another portfolio and file');
select is(pg_temp.rev('14', '{"payment": null}'), pg_temp.mismatch('14'), 'without the payment');
select is(pg_temp.rev('15', '{"lines": 3}'), pg_temp.mismatch('15'), 'with another number of lines');
select is(pg_temp.rev('16', '{"day": "2026-10-04"}'), pg_temp.mismatch('16'), 'dated before the entry');
select is(pg_temp.rev('17'), 'ok', 'the reversal of the same scope passes');
select is(pg_temp.rev('18', '{"reverses": "56a90000-0000-0000-0000-000000000017"}'), pg_temp.mismatch('18'),
  'and is itself never reversed');

-- The posting guard, clause by clause (unchanged) --------------------------------------------------------------------------
select is(pg_temp.entry('21'), 'ok', 'an entry of file 5 to hang lines on');
create function pg_temp.acct(p_n integer, p_book text default 'debtor_receivable') returns uuid language sql as $$
  select la.id from public.ledger_account la
  where case when p_book = 'debtor_receivable' then la.claim_item_id = pg_temp.it(p_n)
             else la.book = p_book and la.portfolio_id = '56a00000-0000-0000-0000-0000000000a1' end
  order by la.component, la.owner_organization_id limit 1;
$$;
create function pg_temp.line(p jsonb default '{}') returns text language plpgsql as $$
declare
  d jsonb := jsonb_build_object('entry', '56a90000-0000-0000-0000-000000000021', 'line', 1, 'acct', pg_temp.acct(5),
                                'cur', 'EUR', 'day', '2026-10-05') || p;
begin
  insert into public.ledger_posting (entry_id, line_no, ledger_account_id, amount_minor, currency, effective_date)
  values ((d ->> 'entry')::uuid, (d ->> 'line')::integer, (d ->> 'acct')::uuid, -100, d ->> 'cur', (d ->> 'day')::date);
  raise exception 'passed' using errcode = 'P0099';
exception when sqlstate 'LG002' then
  return sqlstate || ' ' || sqlerrm;
when sqlstate 'P0099' then
  return 'ok';
end $$;
create function pg_temp.unfit(p_line text default '56a90000-0000-0000-0000-000000000021:1') returns text language sql as $$
  select 'LG002 ledger: posting ' || p_line
         || ' does not fit its entry (closed entry, account, currency, date, tenant or book)';
$$;
select is(jsonb_object_agg(x.k, pg_temp.line(x.v)), jsonb_build_object(
    'right', 'ok', 'beyond the line count', pg_temp.unfit('56a90000-0000-0000-0000-000000000021:3'),
    'no such entry', pg_temp.unfit('56a90000-0000-0000-0000-0000000000ff:1'), 'no such ledger account', pg_temp.unfit(),
    'another currency', pg_temp.unfit(), 'another day', pg_temp.unfit(), 'another file', pg_temp.unfit(),
    'another portfolio', pg_temp.unfit(), 'another servicer', pg_temp.unfit()),
  'a line that does not fit its entry is refused, whatever does not fit, with the line named')
from (values ('right', '{}'::jsonb), ('beyond the line count', '{"line": 3}'),
             ('no such entry', '{"entry": "56a90000-0000-0000-0000-0000000000ff"}'),
             ('no such ledger account', '{"acct": "56a90000-0000-0000-0000-0000000000ff"}'),
             ('another currency', '{"cur": "USD"}'), ('another day', '{"day": "2026-10-06"}'),
             ('another file', jsonb_build_object('acct', pg_temp.acct(4))),
             ('another portfolio', jsonb_build_object('acct', pg_temp.acct(7))),
             ('another servicer', jsonb_build_object('acct', pg_temp.acct(9)))) x (k, v);

select * from finish();
rollback;
