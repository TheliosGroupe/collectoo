-- M3b-1 follow-up review round 1 (F4; brief B5, every new read keyed): the engine loader's read of the allocated
-- payments' booking and value dates and of when each payment's first bank return of an allocation was posted
-- (`engine_db._Batch._payments`, brief B4), keyed whatever the statistics.
--
-- Run from Python, the read was keyed only when the statistics favoured it: on the 50,000-file world `payment` was read
-- in full, and with `ledger_entry` never analysed the plan read every reversal of the database through
-- `ledger_entry_reversal_posted_idx`, then the reversed entries in full once per reversal. Here:
-- * `payment` by its key (`id = any (…)`: with sequential scans off, no plan reads it without that condition);
-- * per payment (lateral), its own entries by `ledger_entry_payment_idx` (`e.payment_id = p.id`, alone in a subquery
--   the planner cannot merge, `offset 0`: so that no other index whose predicate the outer filters would imply, such as
--   the reversals' `ledger_entry_reversal_posted_idx`, is read with a filter instead), then the entry each return
--   reverses by its primary key;
-- * `enable_seqscan = off`, as `private.engine_summary_mark` and the dirty triggers (20261209090000).
-- The worker (service role) calls it; nobody else.

create function private.engine_payment_dates(p_payment_ids uuid[])
returns table (payment_id uuid, booking_date date, value_date date, first_return timestamptz)
language sql
stable
set search_path = ''
set enable_seqscan = off
as $$
  select p.id, p.booking_date, p.value_date, f.first_return
  from public.payment p
  left join lateral (
    select min(r.posted_at) as first_return
    from (select e.entry_type, e.posted_at, e.idempotency_key, e.reverses_entry_id
          from public.ledger_entry e
          where e.payment_id = p.id
          offset 0) r
    join public.ledger_entry a on a.id = r.reverses_entry_id
    where r.entry_type = 'reversal'
      and r.idempotency_key like 'return:%'
      and a.entry_type = 'allocation'
  ) f on true
  where p.id = any (p_payment_ids)
$$;

revoke execute on function private.engine_payment_dates(uuid[]) from public, anon, authenticated;
grant execute on function private.engine_payment_dates(uuid[]) to service_role;
