-- M3b-3, stacked (2026-12-29; ADR-0015 « M3b-3 « schedules + professional loan »: on the follow-up's and M3b-2's final
-- heads »): four defects of the remittance code found by the tests that hold whatever the hour and the date. No table, no
-- figure and no refusal changes but the first's, at midnight.
--
-- 1. private.execution_date_refusal judged the day by the transaction's start and the hour by the clock: in a transaction
--    begun on the evening of the day asked for, once the bank's cut-off had passed, the refusal
--    (execution_date_after_cutoff) ended at midnight and the day before was accepted. Both are read from one instant now
--    (`p_at`, the clock's unless given, as private.transfer_earliest_execution_date): that day has passed. The approval
--    job judged the date again in its own transaction, and the transfer file takes the later of it and the earliest day.
-- 2. private.bank_booking_post_rows, redefined from 20261204090000_close_out_carried.sql: a line's last booking number is
--    read once, not once per row written.
-- 3. private.remittance_key_state_insert_guard, redefined from 20261114090000_manual_credit_note.sql: the credit note is
--    read by its primary key whatever the statistics.
-- 4. private.issue_commission_documents, redefined from 20261203090000_close_out_fixes.sql: its closing credit check reads
--    a credit note's allocations once for the sums per invoice, not once per invoice it corrects.

drop function private.execution_date_refusal(uuid, char, date);
-- Today is allowed only before the paying account's cut-off (Paris time, « Facturation »): L133-9 « jour convenu ». The day
-- and the hour are `p_at`'s.
create function private.execution_date_refusal(p_organization_id uuid, p_currency char(3), p_date date,
                                               p_at timestamptz default clock_timestamp())
returns text
language plpgsql
stable
set search_path = ''
as $$
declare
  v_today date := (p_at at time zone 'Europe/Paris')::date;
  v_cutoff text;
begin
  if p_date is null or p_date < v_today then
    return 'execution_date_passed';
  end if;
  if not private.is_business_day(p_date) then
    return 'execution_date_not_business_day';
  end if;
  if p_date = v_today then
    select s.bank_cutoff ->> private.paying_account(p_organization_id, p_currency)::text into v_cutoff
    from public.servicer_billing_settings s where s.organization_id = p_organization_id;
    if v_cutoff is null or (p_at at time zone 'Europe/Paris')::time >= v_cutoff::time then
      return 'execution_date_after_cutoff';
    end if;
  end if;
  return null;
end;
$$;
revoke execute on function private.execution_date_refusal(uuid, char, date, timestamptz)
  from public, anon, authenticated;

create or replace function private.bank_booking_post_rows(p_organization_id uuid)
returns void
language plpgsql
security definer
set search_path = ''
set enable_seqscan = off
as $$
declare
  v_ret record;
  v_entry uuid;
  v_bad text;
  v_pa uuid;
begin
  drop table if exists pg_temp._bb_entry;
  create temp table _bb_entry (entry_no integer primary key, entry_id uuid not null) on commit drop;

  -- (1) the remittances, sweeps, fees, top-ups and losses, and a returned transfer's bank charge (entry_no −ord)
  if exists (select 1 from pg_temp._bb b
             where b.kind in ('payout', 'sweep', 'fee', 'top_up', 'loss')
                or (b.kind in ('payout_returned', 'sweep_returned') and b.tr_minor > b.line_minor)) then
    perform private.ledger_post_set_begin();
    insert into pg_temp._lps_entry (entry_no, organization_id, entry_type, effective_date, idempotency_key,
                                    client_organization_id, source_type, source_id, reason)
    select b.ord, p_organization_id,
           case b.kind when 'payout' then 'remittance' when 'sweep' then 'servicer_sweep' when 'fee' then 'bank_fee'
                       when 'top_up' then 'servicer_top_up' else 'servicer_loss' end,
           b.line_date,
           case b.kind when 'payout' then 'remit:' || b.transfer_id when 'sweep' then 'sweep:' || b.transfer_id
                       when 'fee' then 'fee:' || b.bank_transaction_id when 'top_up' then 'topup:' || b.bank_transaction_id
                       else 'loss:' || b.bank_transaction_id end,
           case when b.kind = 'payout' then b.tr_client end,
           case when b.transfer_id is not null then 'bank_transfer' else 'bank_transaction' end,
           coalesce(b.transfer_id, b.bank_transaction_id)::text,
           -- M2c-6b-2b (critic CSO-1): a payout's remittance entry never takes ops' motif as its reason (the client's
           -- whole-client members read that entry); the motif stays on bank_line_booking.reason, staff only
           case when b.kind = 'payout' then null
                else coalesce(nullif(btrim(b.reason), ''),
                              case b.kind when 'loss' then 'Excédent du retour sur le paiement (OQ-34)' end) end
    from pg_temp._bb b where b.kind in ('payout', 'sweep', 'fee', 'top_up', 'loss')
    union all
    select -b.ord, p_organization_id, 'bank_fee', b.line_date, 'fee:' || b.bank_transaction_id, null,
           'bank_transaction', b.bank_transaction_id::text,
           'Frais de la banque déduits du virement revenu impayé (relevé du ' || to_char(b.line_date, 'DD/MM/YYYY') || ')'
    from pg_temp._bb b where b.kind in ('payout_returned', 'sweep_returned') and b.tr_minor > b.line_minor;
    insert into pg_temp._lps_line (entry_no, line_no, book, amount_minor, currency, bank_account_id)
    select e.entry_no, v.line_no, v.book, v.sign * e.amount, e.currency,
           case v.book when 'client_money_cash' then e.line_bank when 'own_cash' then e.own_bank end
    from (select b.ord as entry_no, b.kind, b.book_minor as amount, b.currency, b.line_bank,
                 case b.kind when 'sweep' then b.tr_creditor else b.own_bank end as own_bank
          from pg_temp._bb b where b.kind in ('payout', 'sweep', 'fee', 'top_up', 'loss')
          union all
          select -b.ord, 'fee', b.tr_minor - b.line_minor, b.currency, b.line_bank, null
          from pg_temp._bb b where b.kind in ('payout_returned', 'sweep_returned') and b.tr_minor > b.line_minor) e
    cross join lateral (
      select * from (values
        -- remittance: +4670[c] N / −5120 N
        ('payout', 1, 'client_payable', 1), ('payout', 2, 'client_money_cash', -1),
        -- servicer_sweep: +4679 S / −5120 S ‖ +5122[own] S / −4689 S
        ('sweep', 1, 'due_to_servicer', 1), ('sweep', 2, 'client_money_cash', -1),
        ('sweep', 3, 'own_cash', 1), ('sweep', 4, 'due_from_client_funds', -1),
        -- bank_fee: +4679 / −5120 ‖ +6270 / −4689
        ('fee', 1, 'due_to_servicer', 1), ('fee', 2, 'client_money_cash', -1),
        ('fee', 3, 'bank_fees', 1), ('fee', 4, 'due_from_client_funds', -1),
        -- servicer_top_up: +5120 / −4679 ‖ +4689 / −5122
        ('top_up', 1, 'client_money_cash', 1), ('top_up', 2, 'due_to_servicer', -1),
        ('top_up', 3, 'due_from_client_funds', 1), ('top_up', 4, 'own_cash', -1),
        -- servicer_loss: +4679 / −5120 ‖ +6780 / −4689
        ('loss', 1, 'due_to_servicer', 1), ('loss', 2, 'client_money_cash', -1),
        ('loss', 3, 'servicer_losses', 1), ('loss', 4, 'due_from_client_funds', -1)
      ) w (kind, line_no, book, sign) where w.kind = e.kind) v;
    insert into pg_temp._bb_entry (entry_no, entry_id) select x.entry_no, x.entry_id from private.ledger_post_set() x;
  end if;

  -- (2) the returned transfers: their entry reversed at the return date (few: one by one)
  for v_ret in select b.ord, b.tr_entry, b.bank_transaction_id, b.line_date, b.kind from pg_temp._bb b
           where b.kind in ('payout_returned', 'sweep_returned') order by b.ord loop
    select x.entry_id into v_entry
    from private.ledger_reverse(v_ret.tr_entry, 'return:' || v_ret.bank_transaction_id,
                                case v_ret.kind when 'payout_returned' then 'Virement de reversement revenu impayé'
                                            else 'Virement au compte propre revenu impayé' end
                                || ' (relevé du ' || to_char(v_ret.line_date, 'DD/MM/YYYY') || ')',
                                v_ret.line_date) x;
    insert into pg_temp._bb_entry (entry_no, entry_id) values (v_ret.ord, v_entry);
  end loop;

  -- (3) the booked runs' settlements, at the debit date (§5.2, OQ-37 default)
  if exists (select 1 from pg_temp._bb b where b.kind = 'payout') then
    perform private.post_run_settlements(array(select b.tr_run from pg_temp._bb b where b.kind = 'payout' order by b.ord),
                                         array(select b.line_date from pg_temp._bb b where b.kind = 'payout'
                                               order by b.ord));
  end if;

  -- (3b) M2c-7a (plan §3.2.12; design §13 #3 as built): the booked runs' lines reversed while the runs were in flight,
  -- covered first (each line's reversal, never a same-run pair); the overrun cover below then reads the balances
  -- after these covers and arises only for what no reversed line explains (LG008's backstop)
  if exists (select 1 from pg_temp._bb b where b.kind = 'payout') then
    perform private.cover_booked_run_reversals(
      array(select b.tr_run from pg_temp._bb b where b.kind = 'payout' order by b.ord),
      array(select b.line_date from pg_temp._bb b where b.kind = 'payout' order by b.ord),
      array(select b.transfer_id from pg_temp._bb b where b.kind = 'payout' order by b.ord),
      array(select b.bank_transaction_id from pg_temp._bb b where b.kind = 'payout' order by b.ord));
  end if;

  -- (4) the cover: what a booked payout left in debit on its client's 4670 (all its entries posted: the running
  -- balance), advanced by the servicer at the debit date
  drop table if exists pg_temp._bb_cover;
  create temp table _bb_cover on commit drop as
  select distinct on (b.tr_client, b.currency) b.ord, b.tr_client as client_organization_id, b.currency, b.transfer_id,
         b.bank_transaction_id, b.line_date, c.balance_minor as overrun, e.entry_id as cause_entry_id,
         gen_random_uuid() as advance_id,
         -- M2c-7a ([critic] F10): the single mandate of the run's lines (its primary key prefix), else none
         (select case when count(distinct q.mandate_id) = 1 and count(q.mandate_id) = count(*)
                      then (array_agg(q.mandate_id))[1] end
          from public.remittance_line q where q.run_id = b.tr_run) as mandate_id
  from pg_temp._bb b
  join pg_temp._bb_entry e on e.entry_no = b.ord
  -- (CI scale fix) the balances by their key, the clients' array its condition: joined to the rows alone, a table
  -- estimated tiny was scanned once per payout row
  join (select q.client_organization_id, q.currency, q.balance_minor from private.client_payable_balance q
        where q.client_organization_id = any (array(select x.tr_client from pg_temp._bb x where x.kind = 'payout'))) c
    on c.client_organization_id = b.tr_client and c.currency = b.currency
  where b.kind = 'payout' and c.balance_minor > 0
  order by b.tr_client, b.currency, b.ord;
  if exists (select 1 from pg_temp._bb_cover) then
    perform private.ledger_post_set_begin();
    insert into pg_temp._lps_entry (entry_no, organization_id, entry_type, effective_date, idempotency_key,
                                    client_organization_id, source_type, source_id, reason)
    select c.ord, p_organization_id, 'client_advance', c.line_date, 'adv:payout:' || c.transfer_id,
           c.client_organization_id, 'client_advance', c.advance_id::text,
           'Reversement au-delà de ce qui restait dû au mandant : avance du cabinet'
    from pg_temp._bb_cover c;
    -- client_advance: +4679 A / −4670[c] A ‖ +4112[c] A / −4689 A
    insert into pg_temp._lps_line (entry_no, line_no, book, amount_minor, currency)
    select c.ord, v.line_no, v.book, v.sign * c.overrun, c.currency
    from pg_temp._bb_cover c
    cross join (values (1, 'due_to_servicer', 1), (2, 'client_payable', -1), (3, 'client_advance_receivable', 1),
                       (4, 'due_from_client_funds', -1)) v (line_no, book, sign);
    drop table if exists pg_temp._bb_cover_posted;
    create temp table _bb_cover_posted on commit drop as select * from private.ledger_post_set();
    insert into public.client_advance (id, organization_id, client_organization_id, mandate_id, currency, amount_minor,
                                       cause, cause_entry_id, entry_id, bank_transaction_id, transfer_id)
    select c.advance_id, p_organization_id, c.client_organization_id, c.mandate_id, c.currency, c.overrun,
           'payout_overrun', c.cause_entry_id, x.entry_id, c.bank_transaction_id, c.transfer_id
    from pg_temp._bb_cover c join pg_temp._bb_cover_posted x on x.entry_no = c.ord;
  end if;

  -- the bookings: one per row, the returned transfer's charge after its return; seq = the line's last + its rank
  -- (20261211090500) the line's last read once, before its rows are written: asked again for each of them, it walked
  -- through those the statement had just inserted (a batch line of 5,000 members: 12.5 million visits)
  insert into public.bank_line_booking (bank_transaction_id, seq, organization_id, bank_account_id, kind, transfer_id,
                                        entry_id, amount_minor, method, reason, decided_by)
  with last as materialized (
    select l.bank_transaction_id,
           coalesce((select max(k.seq) from public.bank_line_booking k
                     where k.bank_transaction_id = l.bank_transaction_id), 0) as seq
    from (select distinct b.bank_transaction_id from pg_temp._bb b) l)
  select z.bank_transaction_id,
         last.seq + row_number() over (partition by z.bank_transaction_id order by z.o),
         p_organization_id, z.line_bank, z.kind, z.transfer_id, z.entry_id, z.amount, z.method, z.reason, z.decided_by
  from (select b.bank_transaction_id, b.ord::bigint * 2 as o, b.line_bank, b.kind, b.transfer_id, e.entry_id,
               b.book_minor as amount, b.method, nullif(btrim(b.reason), '') as reason, b.decided_by
        from pg_temp._bb b join pg_temp._bb_entry e on e.entry_no = b.ord
        union all
        select b.bank_transaction_id, b.ord::bigint * 2 + 1, b.line_bank, 'fee', null, e.entry_id,
               b.tr_minor - b.line_minor, b.method, nullif(btrim(b.reason), ''), b.decided_by
        from pg_temp._bb b join pg_temp._bb_entry e on e.entry_no = -b.ord
        where b.kind in ('payout_returned', 'sweep_returned')) z
  join last on last.bank_transaction_id = z.bank_transaction_id
  order by z.bank_transaction_id, z.o;

  -- the transfers booked (their entry) or returned (the reversal); the runs booked at the debit date; the run's payout
  -- account returned (it blocks payouts until replaced or reconfirmed: payout_account_returned). The transfers are
  -- reached by key whatever the statistics (review round 2, P2: joined to the rows alone, a table whose statistics are
  -- forgotten was hashed over a sequential scan of every servicer's transfers, once per chunk): the array of their
  -- ids is the index's condition.
  update public.bank_transfer x set status = 'booked', entry_id = s.entry_id
  from (select b.transfer_id, e.entry_id from pg_temp._bb b join pg_temp._bb_entry e on e.entry_no = b.ord
        where b.kind in ('payout', 'sweep', 'top_up') and b.transfer_id is not null) s
  where x.id = any (array(select b.transfer_id from pg_temp._bb b
                          where b.kind in ('payout', 'sweep', 'top_up') and b.transfer_id is not null))
    and x.id = s.transfer_id
    -- M2c-6b-3a-2 (E): a late predecessor stays cancelled, with no entry of its own (bank_transfer_guard keeps
    -- cancelled terminal): its debit is its payout booking's
    and x.status <> 'cancelled';
  update public.bank_transfer x set status = 'returned', return_entry_id = s.entry_id
  from (select b.transfer_id, e.entry_id from pg_temp._bb b join pg_temp._bb_entry e on e.entry_no = b.ord
        where b.kind in ('payout_returned', 'sweep_returned')) s
  where x.id = any (array(select b.transfer_id from pg_temp._bb b
                          where b.kind in ('payout_returned', 'sweep_returned') and b.transfer_id is not null))
    and x.id = s.transfer_id;
  -- (CI scale fix) the runs and the payout accounts by key as the transfers above: the array of their ids the index's
  -- condition (joined to the rows alone, remittance_run was hashed over a sequential scan of every servicer's runs)
  -- (M2c-7f-3 review round 1) the status spelt so that it proves nothing of remittance_run_pending_uq's predicate
  -- (`status in ('draft', 'approved', 'sent')`, which `r.status in ('approved', 'sent')` implied): that partial index
  -- could then only be read whole — every servicer's runs in flight — beside the key array, as a BitmapAnd (the
  -- pattern 7e-3 round 2 found on client_payout_account_current_uq: H8's reads test, the index priced as a vacuum
  -- leaves it with no run in flight). The same runs, the same status
  update public.remittance_run r set status = 'booked', booked_on = b.line_date, version = r.version + 1
  from pg_temp._bb b
  where r.id = any (array(select x.tr_run from pg_temp._bb x where x.kind = 'payout' and x.tr_run is not null))
    and b.kind = 'payout' and r.id = b.tr_run and coalesce(r.status, '') in ('approved', 'sent');
  -- (M2c-7e-3 review round 2) each payout account by its key alone: one statement for them all, its status filter
  -- implying client_payout_account_current_uq's predicate, was planned under stale statistics as a BitmapAnd of
  -- that partial index read whole (every servicer's active and returned accounts) and the key — on every call, the
  -- partial index read even when no part is a payout's return
  for v_pa in select distinct x.run_payout_account from pg_temp._bb x
              where x.kind = 'payout_returned' and x.run_payout_account is not null order by 1 loop
    update public.client_payout_account a set status = 'returned'
    where a.id = v_pa and a.status = 'active';
  end loop;

  -- R124-6 (I21): an item of a booked run debited after the date it is held to (its latest execution date, or one
  -- month for a delay that cannot be met, as private.remittance_late_lines) gets its breach row, once; a returned
  -- payout paid again is recorded « bloqué : virement revenu impayé » (Q7's default, OQ-36; review legal-texts#1).
  -- Its payment's key-share lock (the foreign key) was taken before the allocation lock (post_bank_bookings).
  -- M2c-6b-3a-2 review round 1 (LD-2; CPCE-08): judged at the earliest debit naming another transfer of the run's
  -- chain by our references (a late predecessor's own id, a detail of an entry kept
  -- unsplit, its PmtInf's batch line), not booked yet and dated before this line, when there is one — that execution
  -- paid the client at its date, and the re-issue's later debit booked here as the run's payout (the import books it)
  -- would otherwise record an append-only row for a run paid on time; the predecessor's line is then « Virement hors
  -- reversement ». The run is booked at this line's date (its transfer's debit), as before.
  -- Review round 4 (CPCE-08): one rule — for a run whose chain holds another transfer, the rows are judged at the date
  -- the chain paid the client and stayed paid (private.remittance_chain_paid: every execution and return of the chain
  -- on the statements, each counted for the transfer it names, this line its payout's execution): a predecessor whose
  -- every execution came back paid nothing (its return unflagged included), one executed again after its return or
  -- more often than it came back stays paid; this line's date when no transfer of the chain stayed paid. A run with
  -- no other transfer: this line's date, as before.
  -- M2c-6b-3b part 1 (booking-rows-skip-chain-coverage-and-waiting-lines; CPCE-08): a run whose chain holds another
  -- transfer gets its rows here only once the paying account's statements cover [least(e0, L), L] and no other
  -- transfer of the chain handed out has a line dated by L that may be its debit and that the chain's rule does not
  -- count yet (private.remittance_chain_rows, its holds undecided: any such line waits) — an earlier statement
  -- imported later, or a line without our references, may show the client paid on time, and the row is append-only;
  -- the nightly check's booked branch judges the run once they hold (private.run_remittance_runs_checks). A run with no
  -- other transfer: as before.
  -- Review round 1 (chain-holds-snapshot-race; CPCE-08): the holds read the chain's paid date again with the coverage and
  -- the possible debits, in one snapshot, and wait when it is not the one read here (chain_paid, null when no copy
  -- stayed): an earlier statement imported, or a line booked, by another session since this statement began.
  with pr0 as materialized (    -- each payout row's run, whether its chain holds another transfer, the chain's paid date
    select b.tr_run as run_id, b.transfer_id, b.line_date, ru.organization_id, ru.client_organization_id,
           ru.requested_execution_date, ru.late_reason, c.chained,
           case when c.chained
                then (select x.paid_on
                      from private.remittance_chain_paid(ru.transfer_id, b.bank_transaction_id, b.transfer_id) x)
                end as chain_paid
    from pg_temp._bb b
    cross join lateral (select q.organization_id, q.client_organization_id, q.requested_execution_date, q.late_reason,
                               q.transfer_id
                        from public.remittance_run q where q.id = b.tr_run offset 0) ru
    cross join lateral (select exists (select 1 from private.transfer_chain(ru.transfer_id) h
                                       where h.transfer_id is distinct from b.transfer_id) as chained) c
    where b.kind = 'payout'),
  pr as materialized (          -- … and the date its rows are judged at: this line's when no copy stayed
    select p.run_id, p.transfer_id, p.organization_id, p.client_organization_id, p.requested_execution_date,
           p.late_reason, p.chained, p.chain_paid,
           case when p.chained then coalesce(p.chain_paid, p.line_date) else p.line_date end as paid_on
    from pr0 p),
  late as materialized (
    select p.run_id, p.paid_on as line_date, p.organization_id, p.client_organization_id,
           p.requested_execution_date, p.late_reason, l.ledger_entry_id, l.payment_id, l.deadline,
           l.latest_execution_date, l.unmeetable, l.encaissement_date, l.kind
    from pr p
    cross join lateral private.remittance_run_late_lines(p.run_id, p.paid_on) l
    where not p.chained),
  m as materialized (
    select k.e_date, d.*
    from (select distinct l.encaissement_date as e_date from late l
          where l.unmeetable and l.encaissement_date is not null) k
    cross join lateral private.remittance_deadline_or_null(k.e_date, 30) d),
  ch as materialized (
    select p.run_id, p.organization_id, p.client_organization_id, p.requested_execution_date, p.late_reason,
           x.ledger_entry_id, x.payment_id, x.deadline, x.latest_execution_date, x.kind, x.debit_unbooked
    from pr p
    cross join lateral private.remittance_chain_rows(p.run_id, p.paid_on, p.chain_paid, p.transfer_id, null, null,
                                                     false) x
    where p.chained)
  insert into public.remittance_deadline_breach (organization_id, client_organization_id, ledger_entry_id, payment_id,
                                                 run_id, deadline, latest_execution_date, requested_execution_date,
                                                 late_reason, blocked_reason)
  select l.organization_id, l.client_organization_id, l.ledger_entry_id, l.payment_id, l.run_id,
         case when l.unmeetable then m.deadline else l.deadline end,
         case when l.unmeetable then m.latest_execution_date else l.latest_execution_date end,
         l.requested_execution_date, l.late_reason,
         case when l.kind = 'payout_returned' then 'payout_returned' end
  from late l left join m on l.unmeetable and m.e_date = l.encaissement_date
  where not l.unmeetable or m.latest_execution_date < l.line_date
  union all
  select c.organization_id, c.client_organization_id, c.ledger_entry_id, c.payment_id, c.run_id, c.deadline,
         c.latest_execution_date, c.requested_execution_date, c.late_reason,
         case when c.debit_unbooked then 'debit_unbooked' when c.kind = 'payout_returned' then 'payout_returned' end
  from ch c
  on conflict (ledger_entry_id) do nothing;

  delete from public.bank_debit_review v using pg_temp._bb b where v.bank_transaction_id = b.bank_transaction_id;
  perform private.ledger_check_now();
  -- each line booked whole, signed (I19 per line), set-based before the deferred trigger's own check
  select min(c.bank_transaction_id::text) into v_bad
  from (select distinct b.bank_transaction_id from pg_temp._bb b) l
  cross join lateral (select q.id as bank_transaction_id, q.direction, q.amount_minor, q.bank_account_id
                      from public.bank_transaction q where q.id = l.bank_transaction_id offset 0) c
  where private.bank_line_cash_moved(c.bank_transaction_id, c.bank_account_id)
        <> case c.direction when 'credit' then c.amount_minor else -c.amount_minor end;
  if v_bad is not null then
    raise exception 'bank line %: not booked whole', v_bad using errcode = 'LG001';
  end if;
  set constraints public.bank_line_booking_complete immediate;
  set constraints public.bank_line_booking_complete deferred;
end;
$$;

create or replace function private.remittance_key_state_insert_guard()
returns trigger
language plpgsql
set search_path = ''
set enable_seqscan = off
as $$
begin
  if exists (select 1 from (select distinct n.run_id, n.organization_id, n.client_organization_id from new_rows n
                            where n.run_id is not null) n
             left join lateral (select r.organization_id, r.client_organization_id
                                from public.remittance_run r where r.id = n.run_id offset 0) r on true
             where (r.organization_id, r.client_organization_id)
                   is distinct from (n.organization_id, n.client_organization_id)) then
    raise exception 'remittance key state: its run''s servicer and client' using errcode = 'check_violation';
  end if;
  if exists (select 1 from (select distinct n.credit_note_id, n.organization_id, n.client_organization_id
                            from new_rows n where n.credit_note_id is not null) n
             -- (20261211090500) by its key alone, its kind asked outside: with it, the partial index of every
             -- servicer's credit notes could serve the read, and was read whole when the table was last analysed empty
             left join lateral (select i.kind, i.organization_id, i.client_organization_id
                                from public.commission_invoice i
                                where i.id = n.credit_note_id offset 0) c on c.kind = 'credit_note'
             where (c.organization_id, c.client_organization_id)
                   is distinct from (n.organization_id, n.client_organization_id)) then
    raise exception 'remittance key state: its credit note''s servicer and client' using errcode = 'check_violation';
  end if;
  return null;
end;
$$;

create or replace function private.issue_commission_documents(p_organization_id uuid, p_client_organization_id uuid,
                                                              p_run_id uuid, p_docs jsonb, p_reason text,
                                                              p_vat_on_debits boolean default null)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_set public.servicer_billing_settings;
  v_series text;
  v_on_debits boolean;
  v_issue date;
  v_last integer;
  v_n integer := jsonb_array_length(p_docs);
  v_run public.remittance_run;
  v_out jsonb := '{}';
  v_doc record;
  v_seller jsonb;
  v_buyer jsonb;
  v_own jsonb;
  v_professional boolean;
  v_proceeding jsonb;
  v_plan jsonb;
  v_transfer boolean;
  v_exec date;
begin
  if v_n = 0 then
    return jsonb_build_object('issue_date', null, 'documents', '{}'::jsonb);
  end if;
  -- the settings in force at issue, held to the commit (the payload freezes them: L441-9, legal review #4)
  select * into v_set from public.servicer_billing_settings s where s.organization_id = p_organization_id for share;
  v_series := coalesce(v_set.invoice_prefix, 'FC');
  -- the VAT book of the invoices: the one their plan assumed (the approval checked it is still the servicer's), else
  -- the servicer's now (money review #1)
  v_on_debits := coalesce(p_vat_on_debits, v_set.vat_on_debits, false);
  select * into v_run from public.remittance_run where id = p_run_id;
  -- Numbered on the transaction's Paris day: the counter of its year created if needed and locked in one statement
  -- (the year of the issue date). The ledger dates entries up to the transaction's day (paris_today() = now()): a
  -- clock past midnight once the counter is ours means the transaction began the day before; it is retried in a
  -- fresh one rather than refused as data (numbering review #1). The dates then follow the numbers.
  v_issue := private.paris_today();
  insert into private.invoice_counter as c (organization_id, series, year, last_seq, last_issue_date)
  values (p_organization_id, v_series, extract(year from v_issue)::integer, v_n, v_issue)
  on conflict (organization_id, series, year)
    do update set last_seq = c.last_seq + excluded.last_seq, last_issue_date = excluded.last_issue_date
  returning c.last_seq - v_n into v_last;
  if (clock_timestamp() at time zone 'Europe/Paris')::date <> v_issue then
    raise exception 'commission documents: the day turned during the transaction, retry' using errcode = '40001';
  end if;

  -- the parties, the indemnity (L441-9 I, L441-10 II, D441-5: 40 €, stated to every professional buyer; the latest
  -- proceeding of the client recorded by the issue date kept beside it, for the dunning step), the own account a due
  -- invoice is paid to
  v_seller := private.invoice_party(p_organization_id);
  v_buyer := private.invoice_party(p_client_organization_id);
  v_professional := coalesce((v_buyer ->> 'is_professional')::boolean, false);
  select jsonb_build_object('kind', e.kind, 'effective_date', e.effective_date) into v_proceeding
  from public.client_status_event e
  where e.client_organization_id = p_client_organization_id and e.kind in ('proceeding_opened', 'liquidation')
    and e.effective_date <= v_issue
  order by e.effective_date desc, e.recorded_at desc, e.id desc limit 1;
  select jsonb_build_object('iban', b.iban, 'bic', b.bic, 'holder', o.legal_name) into v_own
  from public.bank_account b join public.organization o on o.id = b.organization_id
  where b.id = v_set.own_bank_account_id;
  -- an approval's netted documents are set off with its run, as far as its settlement plan (the draft's, approved
  -- here) sets them off: on its payout of the requested date, or on the approval date when nothing is transferred
  -- (N = 0, the plan posted at approval); a due document's date is its due date (legal review #4, round 2)
  if p_reason = 'commission' and v_run.id is not null then
    select d.plan into v_plan from private.remittance_draft d where d.run_id = v_run.id;
    v_transfer := coalesce(v_run.net_minor, 0) > 0;
    v_exec := coalesce(v_run.requested_execution_date, v_issue);
  end if;

  drop table if exists pg_temp._docs;
  create temp table _docs on commit drop as
  select x.ord::integer as entry_no, (x.doc ->> 'id')::uuid as id, x.doc ->> 'ref' as ref, x.doc ->> 'key' as key,
         x.doc ->> 'kind' as kind, (x.doc ->> 'mandate_id')::uuid as mandate_id,
         (x.doc ->> 'ht')::bigint as ht, (x.doc ->> 'vat')::bigint as vat, (x.doc ->> 'ttc')::bigint as ttc,
         (x.doc ->> 'vat_rate')::numeric as vat_rate,
         case when x.doc ->> 'kind' = 'invoice' and x.doc ->> 'settlement' = 'due' then 'due' else 'netted' end
           as settlement,
         -- what the run's plan sets off on this document (a run's own documents only)
         pl.planned,
         -- a due invoice's date, a corrective invoice's set off on the next run at the latest by then (OQ-72), and
         -- the date by which the next run sets off what this run's plan leaves of a netted invoice (legal#4): the
         -- mandate's term, 30 days without one, never more than 45 after issue (L441-10 I)
         case when x.doc ->> 'kind' = 'invoice'
                   and (x.doc ->> 'settlement' = 'due' or x.doc ->> 'payment' = 'next_run'
                        or (v_plan is not null and pl.planned < (x.doc ->> 'ttc')::bigint))
              then v_issue + least(coalesce((x.doc ->> 'due_days')::integer, tm.days, 30), 45) end as due_date,
         (x.doc ->> 'due_days')::integer as due_days, x.doc,
         coalesce((x.doc ->> 'service_from')::date, v_run.service_from) as service_from,
         coalesce((x.doc ->> 'service_to')::date, v_run.service_to) as service_to,
         v_last + x.ord::integer as seq,
         coalesce((select sum((c ->> 'vat_pending')::bigint) from jsonb_array_elements(x.doc -> 'corrections') c), 0)
           as v_pending,
         coalesce((select sum((c ->> 'vat_collected')::bigint) from jsonb_array_elements(x.doc -> 'corrections') c), 0)
           as v_collected
  from jsonb_array_elements(p_docs) with ordinality x (doc, ord)
  cross join lateral (select coalesce(sum((s ->> 'amount')::bigint), 0)::bigint as planned
                      from jsonb_array_elements(coalesce(v_plan -> 'settles', '[]')) s
                      where s ->> 'ref' = x.doc ->> 'ref') pl
  left join lateral (select (mt.remittance_terms ->> 'invoice_payment_days')::integer as days
                     from public.mandate_terms mt
                     where mt.mandate_id = (x.doc ->> 'mandate_id')::uuid and mt.valid_from <= v_issue
                       and (mt.valid_to is null or v_issue < mt.valid_to)
                     order by mt.valid_from desc limit 1) tm on true;
  if exists (select 1 from pg_temp._docs where kind not in ('invoice', 'credit_note') or ttc <> ht + vat
               or (kind = 'invoice' and (ht <= 0 or vat < 0)) or (kind = 'credit_note' and (ht >= 0 or vat > 0
                   or v_pending + v_collected <> -vat)))
     or exists (select 1 from pg_temp._docs d cross join lateral jsonb_array_elements(coalesce(d.doc -> 'corrections', '[]')) c
                where (c ->> 'vat_pending')::bigint < 0 or (c ->> 'vat_collected')::bigint < 0) then
    raise exception 'commission documents: amounts out of shape' using errcode = '23514';
  end if;

  perform private.ledger_post_set_begin();
  -- the engine and the run's inputs hash on each entry (ADR-0012: what computed it)
  insert into pg_temp._lps_entry (entry_no, organization_id, entry_type, effective_date, idempotency_key,
                                  client_organization_id, source_type, source_id, reason, engine_version,
                                  inputs_hash)
  select d.entry_no, p_organization_id,
         case d.kind when 'invoice' then 'commission_invoice' else 'commission_credit_note' end, v_issue, d.key,
         p_client_organization_id, 'commission_invoice', d.id::text, null,
         case when v_run.inputs_hash is not null then coalesce(v_run.engine_version, 'commission-1') end,
         v_run.inputs_hash
  from pg_temp._docs d;
  insert into pg_temp._lps_line (entry_no, line_no, book, amount_minor, currency)
  select l.entry_no, row_number() over (partition by l.entry_no order by l.o)::integer, l.book, l.amount, 'EUR'
  from (select d.entry_no, 1 as o, 'commission_receivable' as book, d.ttc as amount from pg_temp._docs d
        union all select d.entry_no, 2, 'servicer_revenue', -d.ht from pg_temp._docs d
        union all select d.entry_no, 3, case when v_on_debits then 'vat_collected' else 'vat_pending' end, -d.vat
          from pg_temp._docs d where d.kind = 'invoice' and d.vat > 0
        union all select d.entry_no, 3, 'vat_pending', d.v_pending from pg_temp._docs d
          where d.kind = 'credit_note' and d.v_pending > 0
        union all select d.entry_no, 4, 'vat_collected', d.v_collected from pg_temp._docs d
          where d.kind = 'credit_note' and d.v_collected > 0) l;
  drop table if exists pg_temp._doc_entries;
  create temp table _doc_entries on commit drop as select * from private.ledger_post_set();

  for v_doc in select x.*, e.entry_id from pg_temp._docs x join pg_temp._doc_entries e on e.entry_no = x.entry_no
           order by x.seq loop
    insert into public.commission_invoice (id, organization_id, client_organization_id, mandate_id, run_id, kind,
                                           series, year, seq, number, issue_date, service_from, service_to, currency,
                                           ht_minor, vat_rate, vat_minor, ttc_minor, vat_book, settlement, due_date,
                                           reason, payload, payload_sha256, ledger_entry_id)
    select v_doc.id, p_organization_id, p_client_organization_id, v_doc.mandate_id, p_run_id, v_doc.kind, v_series,
           extract(year from v_issue)::integer, v_doc.seq,
           v_series || '-' || extract(year from v_issue)::integer || '-' || lpad(v_doc.seq::text, 6, '0'), v_issue,
           v_doc.service_from, v_doc.service_to, 'EUR', v_doc.ht, case when v_doc.kind = 'invoice' then v_doc.vat_rate end,
           v_doc.vat,
           v_doc.ttc, case when v_doc.kind = 'invoice' then case when v_on_debits then 'vat_collected' else 'vat_pending' end end,
           v_doc.settlement, v_doc.due_date,
           p_reason, y.payload, encode(sha256(convert_to(y.payload::text, 'UTF8')), 'hex'), v_doc.entry_id
    from (select jsonb_build_object(
            'kind', v_doc.kind,
            'number', v_series || '-' || extract(year from v_issue)::integer || '-' || lpad(v_doc.seq::text, 6, '0'),
            'issue_date', v_issue,
            'seller', v_seller,
            'buyer', v_buyer,
            'mandate', (select jsonb_build_object('id', m.id, 'reference', m.reference) from public.mandate m
                        where m.id = v_doc.mandate_id),
            'run', case when v_run.id is not null then jsonb_build_object('id', v_run.id, 'number', v_run.number) end,
            'service_period', jsonb_build_object('from', v_doc.service_from, 'to', v_doc.service_to),
            'lines', coalesce(v_doc.doc -> 'lines', '[]'),
            -- per invoice it rectifies, its HT and VAT once this note is applied, all its credit notes included
            -- (M2c-5b review legal#1: « le montant du total hors taxes et de la TVA due après application de la
            -- réduction de prix », BOI-TVA-DECLA-30-20-20-20 §260, BOI-TVA-DED-40-10-20 §80)
            'corrections', (select coalesce(jsonb_agg(x.c || jsonb_build_object(
                                     'ht_after', (o.ht_minor + pc.ht + ea.ht + (x.c ->> 'ht')::bigint)::text,
                                     'vat_after', (o.vat_minor + pc.vat + ea.vat + (x.c ->> 'vat')::bigint)::text)
                                   order by x.ord), '[]')
                            from jsonb_array_elements(coalesce(v_doc.doc -> 'corrections', '[]'))
                              with ordinality x (c, ord)
                            cross join lateral (select q.ht_minor, q.vat_minor from public.commission_invoice q
                                                where q.id = (x.c ->> 'original_invoice_id')::uuid offset 0) o
                            cross join lateral (select coalesce(sum(y.ht_minor), 0) as ht,
                                                       coalesce(sum(y.vat_minor), 0) as vat
                                                from public.commission_credit_correction y
                                                where y.original_invoice_id = (x.c ->> 'original_invoice_id')::uuid) pc
                            cross join lateral (select coalesce(sum((z ->> 'ht')::bigint), 0) as ht,
                                                       coalesce(sum((z ->> 'vat')::bigint), 0) as vat
                                                from pg_temp._docs d2
                                                cross join lateral jsonb_array_elements(
                                                  coalesce(d2.doc -> 'corrections', '[]')) z
                                                where d2.seq < v_doc.seq
                                                  and z ->> 'original_invoice_id' = x.c ->> 'original_invoice_id') ea),
            'totals', jsonb_build_object('ht_minor', v_doc.ht::text, 'vat_minor', v_doc.vat::text, 'ttc_minor', v_doc.ttc::text,
                                         'vat_rate', v_doc.vat_rate::text, 'currency', 'EUR'),
            'settlement', jsonb_build_object('mode', v_doc.settlement, 'clause_ref', v_doc.doc ->> 'clause_ref',
                                             'due_days', v_doc.due_days),
            -- the mentions that change over time, as in force at issue (L441-9 I; legal review #4)
            'due_date', v_doc.due_date,
            -- netted documents only: what the run sets off (its payout of the requested date; the approval date and
            -- no transfer when N = 0) and the remainder set off on the next run by a date, or all of it on the next
            -- run by a date; a due one is paid by its due date to the own account below
            'payment_reference', case when v_doc.settlement = 'netted' then
                                   case when v_doc.doc ->> 'payment' = 'next_run'
                                          or (v_plan is not null and v_doc.kind = 'invoice' and v_doc.planned = 0)
                                        then jsonb_build_object('mode', 'next_run', 'latest_date', v_doc.due_date)
                                             || case when v_plan is not null
                                                     then jsonb_build_object('amount_minor', v_doc.ttc::text)
                                                     else '{}' end
                                        when v_plan is not null
                                        then jsonb_build_object('mode', 'run', 'run_number', v_run.number,
                                                                'execution_date', v_exec, 'transfer', v_transfer,
                                                                'amount_minor', v_doc.planned::text)
                                             || case when v_doc.kind = 'invoice' and v_doc.planned < v_doc.ttc
                                                     then jsonb_build_object(
                                                            'remainder_minor', (v_doc.ttc - v_doc.planned)::text,
                                                            'latest_date', v_doc.due_date)
                                                     else '{}' end
                                        when p_reason = 'commission' and v_run.id is not null
                                        then jsonb_build_object('mode', 'run', 'run_number', v_run.number,
                                                                'execution_date', v_exec, 'transfer', v_transfer)
                                   end end,
            'own_account', case when v_doc.settlement = 'due' then v_own end,
            'penalty_text', coalesce(v_set.penalty_text,
              'Pénalités de retard : taux d''intérêt appliqué par la Banque centrale européenne à son opération de '
              'refinancement la plus récente, majoré de 10 points de pourcentage.'),
            'flat_indemnity', jsonb_build_object('applies', v_professional,
                                                 'amount_minor', case when v_professional then '4000' end,
                                                 'proceeding', v_proceeding),
            'vat_on_debits', v_on_debits,
            'reason', p_reason)
          -- (M2c-7d-2, plan §6.4 [critic] L1) a run's invoice its plan could not set off: its payment line
          || case when v_doc.doc ? 'payment_note'
                  then jsonb_build_object('payment_note', v_doc.doc -> 'payment_note') else '{}'::jsonb end
          as payload) y;
    v_out := v_out || jsonb_build_object(v_doc.ref, jsonb_build_object(
      'id', v_doc.id, 'number', v_series || '-' || extract(year from v_issue)::integer || '-' || lpad(v_doc.seq::text, 6, '0')));
  end loop;

  insert into public.commission_invoice_line (invoice_id, line_no, kind, designation_fr, claim_type_code, rule_id,
                                              families, tiers, ht_minor, vat_rate, original_invoice_id)
  select d.id, l.ord::integer, l.line ->> 'kind', l.line ->> 'designation_fr', l.line ->> 'claim_type',
         l.line ->> 'rule_id', coalesce(array(select jsonb_array_elements_text(l.line -> 'families')), '{}'),
         coalesce(l.line -> 'tiers', '[]'), (l.line ->> 'ht')::bigint, (l.line ->> 'vat_rate')::numeric,
         (l.line ->> 'original_invoice_id')::uuid
  from pg_temp._docs d cross join lateral jsonb_array_elements(d.doc -> 'lines') with ordinality l (line, ord);
  insert into public.commission_invoice_charge (invoice_id, account_id, tier_key, charged_minor)
  select d.id, (c ->> 'account_id')::uuid, c ->> 'tier_key', (c ->> 'amount')::bigint
  from pg_temp._docs d cross join lateral jsonb_array_elements(coalesce(d.doc -> 'charges', '[]')) c
  where d.kind = 'invoice';
  insert into public.commission_credit_alloc (credit_note_id, line_no, original_invoice_id, account_id, tier_key,
                                              ht_minor, entry_id)
  select d.id, a.ord::integer, (a.x ->> 'original_invoice_id')::uuid, (a.x ->> 'account_id')::uuid, a.x ->> 'tier_key',
         (a.x ->> 'ht')::bigint, (a.x ->> 'entry_id')::uuid
  from pg_temp._docs d cross join lateral jsonb_array_elements(coalesce(d.doc -> 'allocations', '[]'))
    with ordinality a (x, ord)
  where d.kind = 'credit_note';
  insert into public.commission_credit_correction (credit_note_id, original_invoice_id, vat_rate, ht_minor, vat_minor,
                                                   vat_pending_minor, vat_collected_minor, applied_minor, excess_minor)
  select d.id, (c ->> 'original_invoice_id')::uuid, (c ->> 'vat_rate')::numeric, (c ->> 'ht')::bigint,
         (c ->> 'vat')::bigint, (c ->> 'vat_pending')::bigint, (c ->> 'vat_collected')::bigint,
         (c ->> 'applied')::bigint, (c ->> 'excess')::bigint
  from pg_temp._docs d cross join lateral jsonb_array_elements(coalesce(d.doc -> 'corrections', '[]')) c
  where d.kind = 'credit_note';
  -- A credit note reduces the invoices it corrects first (a price correction, 289 I 5): settled at once.
  insert into public.commission_settlement (organization_id, client_organization_id, document_kind, document_id,
                                            credit_note_id, entry_id, kind, amount_minor, vat_moved_minor, settled_on,
                                            run_id)
  select p_organization_id, p_client_organization_id, 'invoice', (c ->> 'original_invoice_id')::uuid, d.id, null,
         'credit_note', (c ->> 'applied')::bigint, (c ->> 'vat_pending')::bigint, v_issue, p_run_id
  from pg_temp._docs d cross join lateral jsonb_array_elements(coalesce(d.doc -> 'corrections', '[]')) c
  where d.kind = 'credit_note' and ((c ->> 'applied')::bigint > 0 or (c ->> 'vat_pending')::bigint > 0);
  -- what was credited never exceeds what each invoice charged each key, nor its HT, nor its VAT
  -- (M2c-7f-2, CI round 2 of PR #53) each of this call's documents, then each of its allocations and corrections by
  -- the document's key, each one's charge and invoice by their primary keys, the key's and the invoice's credited
  -- sums by their indexes — each step a fenced lateral, so no join clause can become a filter over another index read
  -- whole (with the charges analysed while empty, the joined form read every charge of the table per allocation)
  if exists (select 1
             from (select d.id from pg_temp._docs d offset 0) d
             cross join lateral (select a.original_invoice_id, a.account_id, a.tier_key
                                 from public.commission_credit_alloc a where a.credit_note_id = d.id offset 0) a
             cross join lateral (select ch.charged_minor from public.commission_invoice_charge ch
                                 where ch.invoice_id = a.original_invoice_id and ch.account_id = a.account_id
                                   and ch.tier_key = a.tier_key offset 0) ch
             cross join lateral (select coalesce(sum(x.ht_minor), 0) as credited from public.commission_credit_alloc x
                                 where x.original_invoice_id = a.original_invoice_id and x.account_id = a.account_id
                                   and x.tier_key = a.tier_key) x
             where ch.charged_minor + x.credited < 0)
     or exists (select 1
                from (select d.id from pg_temp._docs d offset 0) d
                -- (20261211090500) the note's corrections and its allocations, each read once by the note's key and
                -- summed per invoice: read per correction, the allocations were all read again for each invoice
                cross join lateral (select y.original_invoice_id, sum(y.corrected) as ht_minor,
                                           coalesce(sum(y.allocated), 0) as allocated
                                    from (select c.original_invoice_id, c.ht_minor as corrected, null::bigint as allocated
                                          from public.commission_credit_correction c where c.credit_note_id = d.id
                                          union all
                                          select a.original_invoice_id, null, a.ht_minor
                                          from public.commission_credit_alloc a where a.credit_note_id = d.id) y
                                    group by y.original_invoice_id having count(y.corrected) > 0 offset 0) c
                cross join lateral (select i.id, i.ht_minor, i.vat_minor from public.commission_invoice i
                                    where i.id = c.original_invoice_id offset 0) i
                cross join lateral (select coalesce(sum(y.ht_minor), 0) as ht, coalesce(sum(y.vat_minor), 0) as vat
                                    from public.commission_credit_correction y where y.original_invoice_id = i.id) t
                where i.ht_minor + t.ht < 0 or i.vat_minor + t.vat < 0 or c.ht_minor <> c.allocated) then
    raise exception 'commission credit note: more credited than the invoice charged' using errcode = '23514';
  end if;
  return jsonb_build_object('issue_date', v_issue, 'documents', v_out);
end;
$$;
revoke execute on function private.issue_commission_documents(uuid, uuid, uuid, jsonb, text, boolean)
  from public, anon, authenticated;
