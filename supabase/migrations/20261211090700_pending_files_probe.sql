-- M3b-3, fix round 1 on the stack (ADR-0015, « Fix round 1 on the stack »; found by this slice's own keyed-read test on a
-- stack already used, and by M3b-4's). Forward-only.
-- The first question of private.engine_mark_pending_files (has this servicer a file of a pending-reading pack? asked at
-- each statement that writes payments, candidates or direct payments) is one probe of account_pending_reading_idx only
-- if the planner takes that index, entry by entry. On a table analysed when it held three files, or analysed then taken
-- for empty (reltuples 0: vacuumed after a rolled-back import), every index holding organization_id costs about the
-- same: it took a bitmap of the index, every loan of the servicer read before the first is given (10,505 entries for one
-- question), or read account_tenant_key whole, every servicer's files, for an invoice servicer that has no loan. The
-- index is now on an expression no other index holds, and the function builds no bitmap: one entry, whatever the
-- statistics (test_pending_reads_integration.py). The rest of the function is 20261211090000_professional_loan.sql's.

drop index public.account_pending_reading_idx;
create index account_pending_reading_idx on public.account ((organization_id::text))
  where rule_pack_code like 'professional_loan.%' or rule_pack_code like 'consumer_instalment_loan.%';

create or replace function private.engine_mark_pending_files(p_accounts uuid[])
returns integer
language plpgsql
security definer
set search_path = ''
set enable_nestloop = on
set enable_seqscan = off
set enable_bitmapscan = off
as $$
declare
  v_ids uuid[] := array(select distinct x from unnest(coalesce(p_accounts, '{}')) x where x is not null);
begin
  if cardinality(v_ids) = 0 or not exists (
       select 1
       from (select distinct o.organization_id
             from unnest(v_ids) v (id)
             cross join lateral (select b.organization_id from public.account b where b.id = v.id offset 0) o) s
       cross join lateral (select 1 from public.account a
                           where a.organization_id::text = s.organization_id::text
                             and (a.rule_pack_code like 'professional_loan.%'
                                  or a.rule_pack_code like 'consumer_instalment_loan.%')
                           limit 1) l) then
    return 0;
  end if;
  return private.engine_summary_mark(array(
    select x.id
    from unnest(v_ids) v (id)
    cross join lateral (select a.id, a.rule_pack_code from public.account a where a.id = v.id offset 0) x
    where private.pack_reads_pending(x.rule_pack_code)
    union
    select b.id
    from unnest(v_ids) v (id)
    cross join lateral (select a.id, a.client_organization_id, a.currency from public.account a
                        where a.id = v.id offset 0) x
    cross join lateral (select ap.party_id from public.account_party ap
                        where ap.account_id = x.id and ap.role in ('borrower', 'co_borrower') offset 0) ap
    cross join lateral (select bp.account_id from public.account_party bp
                        where bp.party_id = ap.party_id and bp.role in ('borrower', 'co_borrower')
                          and bp.account_id <> x.id offset 0) bp
    cross join lateral (select a.id, a.client_organization_id, a.currency, a.rule_pack_code from public.account a
                        where a.id = bp.account_id offset 0) b
    where b.client_organization_id = x.client_organization_id and b.currency = x.currency
      and private.pack_reads_pending(b.rule_pack_code)));
end;
$$;
