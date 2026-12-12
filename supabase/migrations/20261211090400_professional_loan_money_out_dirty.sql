-- M3b-3 review round 12 (ADR-0015 « M3b-3 review round 12 »; plan docs/design/m3b-3-plan.md « As built »). Forward-only.
-- What the bank had left of a payment is read by every loan file the payment was ever on, or waits on, or may be for
-- (engine_db._Batch._left: `CashEvent.left`, `PendingMoney.left`). Money that leaves a payment (a bank return, a refund:
-- a `cash_out` entry) or comes back to it (the refund unpaid: that entry reversed) names the payment and, as a rule, no
-- file; the payment's own row need not change either (a second partial return, a refund of a part). So nothing marked:
--   - a file the payment was taken back from, once the payment is on another file;
--   - its own file and the files it is proposed for, when its status and review reason stay as they were.
-- Their figures stayed as they were until the nightly run. Marked now, as money pending is
-- (private.engine_mark_pending_files: the files of the packs that read it, the same debtor's included; an invoice
-- servicer's stop there at one probe).

-- Keyed whatever the statistics (brief B5), like that helper: each table through its key in a lateral subquery
-- (`offset 0` keeps it one: ledger_entry_payment_idx, the keys of ledger_entry, payment and payment_match_candidate),
-- nested loops on, sequential scans off.
create function private.engine_dirty_after_money_out()
returns trigger
language plpgsql
security definer
set search_path = ''
set enable_nestloop = on
set enable_seqscan = off
as $$
declare
  v_payments uuid[] := array(
    select distinct n.payment_id from new_rows n
    where n.payment_id is not null
      and (n.entry_type = 'cash_out'
           or (n.entry_type = 'reversal'
               and (select r.entry_type from public.ledger_entry r where r.id = n.reverses_entry_id) = 'cash_out')));
begin
  if cardinality(v_payments) > 0 then
    perform private.engine_mark_pending_files(array(
      select f.account_id
      from unnest(v_payments) p (id)
      cross join lateral (
        (select e.account_id from public.ledger_entry e where e.payment_id = p.id offset 0)
        union all (select q.account_id from public.payment q where q.id = p.id offset 0)
        union all (select c.account_id from public.payment_match_candidate c where c.payment_id = p.id offset 0)) f
      where f.account_id is not null));
  end if;
  return null;
end;
$$;
revoke execute on function private.engine_dirty_after_money_out() from public, anon, authenticated;
create trigger ledger_entry_money_out_engine_summary_dirty after insert on public.ledger_entry
  referencing new table as new_rows for each statement execute function private.engine_dirty_after_money_out();
alter table public.ledger_entry enable always trigger ledger_entry_money_out_engine_summary_dirty;
