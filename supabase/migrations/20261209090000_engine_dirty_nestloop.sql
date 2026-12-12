-- M3b-1 follow-up (plan docs/design/m3b-1-followup-plan.md §1; brief B5): the dirty-marking statement triggers that
-- join a transition table's old rows with its new rows run without nested loops.
--
-- A transition table has no index, and plpgsql keeps a trigger statement's plan for the session: a small first update
-- cached a nested loop over old_rows × new_rows, quadratic on a later bulk update in the same session. Measured on
-- 56a9308 with 20,000 parties (`update public.party set public_body = true where display_name like 'R13P%'`): 1.3 s in
-- a fresh session, 31.2 s after a one-row update in the same session (docs/benchmarks/engine.md). The payment
-- triggers already forbid it (20261110090000_receipts_feed.sql); pgTAP 053a pins every such trigger.
--
-- * the party's: two statements — the parties whose flag changed (a hash join of the transition tables), then their
--   files by account_party.party_id = any (…) (account_party_party_idx; no join, so no nested loop needed there;
--   `enable_seqscan = off` keeps the read on its key whatever the table's statistics);
-- * the confirmation's and the billing identity's: their bodies unchanged, the setting added;
-- * the billing identity's read of its owner's files (`claim_ownership_period.owner_organization_id = any (…)`) had no
--   index and read every servicer's ownership periods (B5: every read keyed): a new index on the owner, and
--   `enable_seqscan = off` as the party's (docs/benchmarks/engine.md: EXPLAIN on the 50,000-file world).
-- private.engine_summary_mark runs under the caller's setting and joins nothing (`a.id = any (…)`).

create or replace function private.engine_dirty_after_party()
returns trigger
language plpgsql
security definer
set search_path = ''
set enable_nestloop = off
set enable_seqscan = off
as $$
declare
  v_parties uuid[];
begin
  select array_agg(n.id) into v_parties
  from new_rows n join old_rows o on o.id = n.id
  where n.public_body is distinct from o.public_body;
  if v_parties is not null then
    perform private.engine_summary_mark(array(select distinct ap.account_id from public.account_party ap
                                              where ap.party_id = any (v_parties)));
  end if;
  return null;
end;
$$;

alter function private.engine_dirty_after_confirmation() set enable_nestloop = off;
alter function private.engine_dirty_after_billing_identity() set enable_nestloop = off;
alter function private.engine_dirty_after_billing_identity() set enable_seqscan = off;

create index claim_ownership_period_owner_idx on public.claim_ownership_period (owner_organization_id, account_id);
