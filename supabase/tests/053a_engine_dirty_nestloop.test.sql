-- M3b-1 follow-up (plan docs/design/m3b-1-followup-plan.md §1; brief B5): the statement triggers that join a transition
-- table's old rows with its new rows run without nested loops. plpgsql keeps a trigger statement's plan for the
-- session: a small first update cached a nested loop over the two transition tables (no index), quadratic on a later
-- bulk update (20,000 parties' public-body flag: 1.3 s in a fresh session, 31.2 s after a one-row update, 56a9308).
-- * every such trigger (the catalogue's: both transition tables named by its function) has `enable_nestloop = off`;
-- * the three dirty-marking ones have exactly their settings; the party's reads its files in a statement of its own,
--   by account_party's index (no join there, so no nested loop to forbid: `enable_seqscan = off` keeps it on the key),
--   and the billing identity's by claim_ownership_period's new owner index (the same setting);
-- * what they mark is unchanged: after a one-row update in the same transaction, a bulk update marks exactly the files
--   of the parties whose flag changed, and a bulk confirmation exactly the files it confirms.
begin;
select plan(9);

-- Catalogue ------------------------------------------------------------------------------------------------------
select is((select array_agg(p.oid::regprocedure::text order by p.oid::regprocedure::text)
           from pg_trigger t join pg_proc p on p.oid = t.tgfoid
           where t.tgoldtable is not null and t.tgnewtable is not null and not t.tgisinternal
             and position(t.tgoldtable in p.prosrc) > 0 and position(t.tgnewtable in p.prosrc) > 0
             and not ('enable_nestloop=off' = any (coalesce(p.proconfig, '{}')))), null,
  'every trigger function reading a transition table''s old and new rows runs with enable_nestloop = off');
select is((select jsonb_object_agg(p.proname, (select jsonb_agg(c order by c) from unnest(p.proconfig) c))
           from pg_proc p join pg_namespace n on n.oid = p.pronamespace
           where n.nspname = 'private'
             and p.proname in ('engine_dirty_after_confirmation', 'engine_dirty_after_party',
                               'engine_dirty_after_billing_identity')),
  jsonb_build_object(
    'engine_dirty_after_billing_identity', jsonb_build_array('enable_nestloop=off', 'enable_seqscan=off', 'search_path=""'),
    'engine_dirty_after_confirmation', jsonb_build_array('enable_nestloop=off', 'search_path=""'),
    'engine_dirty_after_party', jsonb_build_array('enable_nestloop=off', 'enable_seqscan=off', 'search_path=""')),
  'the three dirty-marking triggers'' settings (search_path kept; the party''s and the billing identity''s reads keyed)');

-- Fixtures: one servicer, its client, six confirmed files and one staged, each with its own borrower -------------
insert into public.organization (id, kind, legal_name) values
  ('00000000-0000-0000-0000-00000053a5aa', 'servicer', 'Cabinet NL');
insert into public.organization (id, kind, servicer_organization_id, legal_name) values
  ('00000000-0000-0000-0000-00000053a5a1', 'creditor_client', '00000000-0000-0000-0000-00000053a5aa', 'Client NL');
insert into public.portfolio (id, organization_id, client_organization_id, name) values
  ('53a52000-0000-0000-0000-0000000000a1', '00000000-0000-0000-0000-00000053a5aa',
   '00000000-0000-0000-0000-00000053a5a1', 'NL');
create function pg_temp.f(p_n integer) returns uuid language sql as $$
  select ('53a5a100-0000-0000-0000-' || lpad(p_n::text, 12, '0'))::uuid;
$$;
create function pg_temp.p(p_n integer) returns uuid language sql as $$
  select ('53a5b100-0000-0000-0000-' || lpad(p_n::text, 12, '0'))::uuid;
$$;
insert into public.account (id, organization_id, client_organization_id, portfolio_id, claim_type_code, external_ref,
                            legal_regime, status)
select pg_temp.f(g), '00000000-0000-0000-0000-00000053a5aa', '00000000-0000-0000-0000-00000053a5a1',
       '53a52000-0000-0000-0000-0000000000a1', 'b2b_invoice', 'NL-' || g, 'commercial_b2b',
       case when g <= 6 then 'in_collection' else 'staged' end
from generate_series(1, 9) g;
insert into public.party (id, organization_id, client_organization_id, kind, display_name)
select pg_temp.p(g), '00000000-0000-0000-0000-00000053a5aa', '00000000-0000-0000-0000-00000053a5a1', 'legal_entity',
       'NLP' || g
from generate_series(1, 6) g;
insert into public.account_party (account_id, party_id, role, capacity)
select pg_temp.f(g), pg_temp.p(g), 'borrower', 'legal_entity' from generate_series(1, 6) g;
create function pg_temp.marked() returns integer[] language sql as $$
  select coalesce(array_agg(distinct g order by g), '{}') from generate_series(1, 9) g
  where exists (select 1 from private.engine_summary_dirty d where d.account_id = pg_temp.f(g));
$$;
create function pg_temp.scans(p_table regclass default 'public.account_party') returns bigint[] language sql as $$
  select array[s.seq_scan, coalesce(s.idx_tup_fetch, 0), coalesce(s.idx_scan, 0)] from pg_stat_xact_user_tables s
  where s.relid = p_table;
$$;
insert into public.claim_ownership_period (account_id, owner_organization_id, servicer_organization_id, mandate_type,
                                           valid_from)
select pg_temp.f(g), '00000000-0000-0000-0000-00000053a5a1', '00000000-0000-0000-0000-00000053a5aa', 'mandate_amicable',
       '2026-04-20'
from generate_series(1, 6) g;
delete from private.engine_summary_dirty where account_id in (select pg_temp.f(g) from generate_series(1, 9) g);

-- The party's flag: a one-row update first (its plan kept for the session), then a bulk one ------------------------
create temp table _before as select pg_temp.scans() s;
update public.party set public_body = true where id = pg_temp.p(1);
select is(pg_temp.marked(), array[1], 'a one-row update marks its party''s file');
delete from private.engine_summary_dirty where account_id in (select pg_temp.f(g) from generate_series(1, 9) g);
update public.party set public_body = case when display_name in ('NLP2', 'NLP4') then true else public_body end,
                        display_name = display_name || ' SAS'
where display_name like 'NLP%';
select is(pg_temp.marked(), array[2, 4],
  'then a bulk update in the same session marks exactly the files of the parties whose flag changed');
select is((select array[(pg_temp.scans())[1] - (s.s)[1], (pg_temp.scans())[2] - (s.s)[2]] from _before s), array[0, 3]::bigint[],
  'the party''s files are read by account_party''s index: no sequential scan, only the 3 links of the 3 changed parties');

-- A confirmation: one file, then a bulk one ---------------------------------------------------------------------
delete from private.engine_summary_dirty where account_id in (select pg_temp.f(g) from generate_series(1, 9) g);
update public.account set status = 'in_collection' where id = pg_temp.f(7);
select is(pg_temp.marked(), array[7], 'a one-file confirmation marks its file');
delete from private.engine_summary_dirty where account_id in (select pg_temp.f(g) from generate_series(1, 9) g);
update public.account set status = 'in_collection', external_ref = external_ref || '-c'
where id in (select pg_temp.f(g) from generate_series(1, 9) g) and status in ('staged', 'in_collection');
select is(pg_temp.marked(), array[8, 9], 'then a bulk confirmation marks exactly the files it confirms');

-- The owner's billing identity: its files read by claim_ownership_period's owner index ------------------------------
delete from private.engine_summary_dirty where account_id in (select pg_temp.f(g) from generate_series(1, 9) g);
create temp table _owned as select pg_temp.scans('public.claim_ownership_period') s;
insert into public.billing_identity (organization_id, legal_form, registered_office, is_professional)
values ('00000000-0000-0000-0000-00000053a5a1', 'SAS',
        '{"line1": "1 rue de la Paix", "postcode": "75002", "city": "Paris", "country": "FR"}', true);
update public.billing_identity set is_professional = false
where organization_id = '00000000-0000-0000-0000-00000053a5a1';
select is(pg_temp.marked(), array[1, 2, 3, 4, 5, 6], 'the owner''s billing identity, then its flag, mark the files it owns');
select is((select array[(pg_temp.scans('public.claim_ownership_period'))[1] - (o.s)[1],
                        least((pg_temp.scans('public.claim_ownership_period'))[3] - (o.s)[3], 2)] from _owned o),
  array[0, 2]::bigint[],
  'the owner''s files are read by claim_ownership_period''s owner index: no sequential scan (insert and update)');

select * from finish();
rollback;
