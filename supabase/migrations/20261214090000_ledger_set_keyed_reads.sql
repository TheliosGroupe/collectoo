-- M3c-1 step 1 (ROADMAP M3-13; plan docs/design/m3c-1-plan.md §4.1; ADR-0015 « M3c-1 step 1: the ledger's sets read by
-- key »): what a set of entries reads does not depend on the statistics, before the engine posts its first one.
-- Forward-only.
--
-- A monthly close posts an entry per file, a rate correction twelve: `private.ledger_post_set` is called with thousands
-- of rows, and each entry is then verified on its own. Three traps, all met on executed plans
-- (worker/tests/test_ledger_post_set_reads_integration.py):
--   * a table whose pages are kept while no row is counted (relpages > 0, reltuples = 0: a vacuum that found no live row
--     and could not give the pages back). The planner expects one row whatever the table holds, prices every index alike,
--     and may read one whole, or compare every row of the set with every row of the table;
--   * the same table counted at two or three rows: an index is priced at its pages over its rows, so one probe seems to
--     cost half the index, more than reading the whole table — once per entry;
--   * a plan kept for the session: a trigger's statement, and PostgreSQL's own check of a foreign key from its sixth run
--     on. The one made by small posts on a nearly empty table serves the next set of thousands.
-- The rule (docs/ARCHITECTURE.md §4): each looked-up row by its key ALONE, in a lateral kept by `offset 0`; every other
-- condition, grouping or order outside it; and `enable_seqscan = off` in every function of the set and in every function
-- that writes to the ledger (a foreign key's check is planned under the settings of the function that inserts).
--
-- Signatures, owners, grants, search_path, request hashes, messages and SQLSTATEs are the same. One refusal is new:
-- LG007 for an entry that would take below zero a receivable a direct payment credited (I6).

-- private.ledger_entry_verify, redefined from 20261207090000_calc_facts.sql (line 1387; same signature and settings —
-- set search_path '', set enable_seqscan off —; a trigger's function, no grant). M3c-1: I6 reads the entry's lines by
-- its key before it groups them, and each receivable's history once (its balances), not five to seven times as the plan
-- went; the payment that forbids a balance below zero, and the netting that forbids one above, are looked for only when
-- there is such a balance; and a direct payment is a payment for I6 (its credit holds the receivable at or above zero
-- from its date on). Nothing else changes.
create or replace function private.ledger_entry_verify()
returns trigger
language plpgsql
set search_path = ''
set enable_seqscan = off
as $$
declare
  v_lines bigint;
  v_cur text;
  v_bad text;
  v_pay public.payment;
  v_ok boolean;
  v_shape record;
  f record;
begin
  select coalesce(sum(n), 0), min(currency) filter (where s <> 0) into v_lines, v_cur
  from (select currency, count(*) n, sum(amount_minor) s from public.ledger_posting
        where entry_id = new.id group by currency) x;
  if v_lines <> new.line_count then
    raise exception 'ledger: entry % has % of its % lines', new.id, v_lines, new.line_count using errcode = 'LG001';
  end if;
  if v_cur is not null then
    raise exception 'ledger: entry % is not balanced in %', new.id, v_cur using errcode = 'LG001';
  end if;
  -- Receivable and owner claim move by opposite amounts per (component, currency).
  -- One key lookup per line (a hash join would scan every ledger account for every entry).
  select min(y.k) into v_bad from (
    select x.component || ' ' || x.currency as k
    from (select p.currency, p.amount_minor,
                 -- (M2c-7f-2 review round 1) the account by its primary key alone, its book read from the row:
                 -- with « book in (…) » a condition too, an analyse of a near-empty table priced
                 -- ledger_account_org_book_idx alike and read every receivable account of the table per line
                 (select case when la.book in ('debtor_receivable', 'owner_claim') then la.component end
                  from public.ledger_account la where la.id = p.ledger_account_id) as component
          from public.ledger_posting p where p.entry_id = new.id) x
    where x.component is not null
    group by x.component, x.currency having sum(x.amount_minor) <> 0) y;
  if v_bad is not null then
    raise exception 'ledger: entry % breaks the receivable/owner-claim mirror (%)', new.id, v_bad using errcode = 'LG001';
  end if;
  -- A reversal negates the reversed entry line by line, on the same ledger accounts.
  if new.reverses_entry_id is not null and exists (
    select 1
    from (select line_no, ledger_account_id, amount_minor from public.ledger_posting where entry_id = new.id) r
    full join (select line_no, ledger_account_id, amount_minor from public.ledger_posting
               where entry_id = new.reverses_entry_id) o using (line_no)
    where r.ledger_account_id is distinct from o.ledger_account_id or r.amount_minor is distinct from -o.amount_minor
  ) then
    raise exception 'ledger: reversal % does not mirror entry %', new.id, new.reverses_entry_id using errcode = 'LG003';
  end if;
  if new.entry_type = 'opening' then
    return null;  -- claim books only, on new ledger accounts: nothing below applies
  end if;

  -- I2′: each fund is closed in every entry, per currency — the client fund (5120, 4710, 4670, 4679) and the servicer's
  -- fund (5122, 4111, 4112, 44571, 44574, 4689, 7060, 6270, 6780). I12: Σ4679 + Σ4689 = 0, per currency (the only way
  -- money crosses between the funds). One pass over the entry's postings, each account and book by its key.
  select min(case when y.money_of in ('client', 'servicer') and y.s <> 0 then y.money_of || ' fund in ' || y.currency
                  when y.mm <> 0 then '4679/4689 mirror in ' || y.currency end)
  into v_bad
  from (select g.money_of, g.s, sum(g.m) over (partition by g.currency) as mm, g.currency
        from (select p.currency, a.money_of, sum(p.amount_minor) as s,
                     coalesce(sum(p.amount_minor) filter (where a.book in ('due_to_servicer', 'due_from_client_funds')), 0)
                       as m
              from public.ledger_posting p
              cross join lateral (select la.book,
                                         (select b.money_of from public.ledger_book b where b.code = la.book) as money_of
                                  from public.ledger_account la where la.id = p.ledger_account_id offset 0) a
              where p.entry_id = new.id
              group by p.currency, a.money_of) g) y;
  if v_bad is not null then
    raise exception 'ledger: entry % leaves the % open (closure per fund, mirror 4679/4689)', new.id, v_bad
      using errcode = 'LG001';
  end if;

  -- I3: the shape of each payment entry type (4710 lines are on the pooled account).
  if new.entry_type in ('cash_in', 'allocation', 'forward', 'cash_out', 'netting') then
    select count(*) as n,
           count(*) filter (where x.book = 'client_money_cash' and x.amount_minor > 0) as cash_dr,
           count(*) filter (where x.book = 'client_money_cash' and x.amount_minor < 0) as cash_cr,
           count(*) filter (where x.book = 'unallocated_payment') as pool_n,
           count(*) filter (where x.book = 'unallocated_payment' and x.client_organization_id is null
                            and x.amount_minor > 0) as pool_dr,
           count(*) filter (where x.book = 'unallocated_payment' and x.client_organization_id is null
                            and x.amount_minor < 0) as pool_cr,
           count(*) filter (where x.book = 'client_payable') as pay_n,
           count(*) filter (where x.book = 'client_payable' and x.amount_minor < 0) as pay_cr,
           count(*) filter (where x.book = 'debtor_receivable' and x.amount_minor < 0) as rec_cr,
           count(*) filter (where x.book = 'debtor_receivable' and x.amount_minor > 0) as rec_dr,
           count(*) filter (where x.book = 'owner_claim' and x.amount_minor > 0) as own_dr,
           count(*) filter (where x.component is distinct from 'principal') as not_principal,
           coalesce(sum(x.amount_minor) filter (where x.book = 'unallocated_payment'), 0) as s_pool,
           coalesce(sum(x.amount_minor) filter (where x.book = 'debtor_receivable'), 0) as s_rec
    into v_shape
    from (select p.amount_minor, la.book, la.client_organization_id, la.component
          from public.ledger_posting p
          cross join lateral (select l.book, l.client_organization_id, l.component
                              from public.ledger_account l where l.id = p.ledger_account_id offset 0) la
          where p.entry_id = new.id) x;
    v_ok := case new.entry_type
      when 'cash_in' then v_shape.n = 2 and v_shape.cash_dr = 1 and v_shape.pool_cr = 1
      when 'cash_out' then v_shape.n = 2 and v_shape.pool_dr = 1 and v_shape.cash_cr = 1
      when 'forward' then v_shape.n = 2 and v_shape.pool_dr = 1 and v_shape.pay_cr = 1
      when 'allocation' then v_shape.pool_n = 1 and v_shape.pool_dr = 1 and v_shape.pay_n = 1 and v_shape.pay_cr = 1 and v_shape.rec_cr >= 1
        and v_shape.rec_dr = 0 and v_shape.n = 2 + v_shape.rec_cr + v_shape.own_dr
        -- the debt goes down by exactly the money allocated (no rounding gap, no free extinction)
        and v_shape.s_rec = -v_shape.s_pool
      when 'netting' then v_shape.not_principal = 0
    end;
    if not v_ok then
      raise exception 'ledger: entry % does not have the shape of a % entry', new.id, new.entry_type using errcode = 'LG001';
    end if;
  end if;

  -- I3′: the shapes of the M2c types (§5.2; + debit, − credit), in one currency. n_<book>: lines on the book, d_<book>:
  -- of which debits. With I2′ and I12 they fix every amount (e.g. a sweep's four lines are all S).
  if new.entry_type in ('commission_invoice', 'commission_credit_note', 'client_settlement', 'remittance', 'servicer_sweep',
                        'servicer_top_up', 'bank_fee', 'client_advance', 'servicer_loss', 'client_payment_own',
                        'client_payment_dedicated', 'client_refund_own', 'advance_write_off') then
    select count(*) as n, count(distinct x.currency) as ncur,
           count(*) filter (where x.book = 'client_money_cash') as n_cash,
           count(*) filter (where x.book = 'client_money_cash' and x.amount_minor > 0) as d_cash,
           count(*) filter (where x.book = 'client_payable') as n_pay,
           count(*) filter (where x.book = 'client_payable' and x.amount_minor > 0) as d_pay,
           count(*) filter (where x.book = 'due_to_servicer') as n_dts,
           count(*) filter (where x.book = 'due_to_servicer' and x.amount_minor > 0) as d_dts,
           count(*) filter (where x.book = 'due_from_client_funds') as n_dfc,
           count(*) filter (where x.book = 'due_from_client_funds' and x.amount_minor > 0) as d_dfc,
           count(*) filter (where x.book = 'own_cash') as n_own,
           count(*) filter (where x.book = 'own_cash' and x.amount_minor > 0) as d_own,
           count(*) filter (where x.book = 'commission_receivable') as n_com,
           count(*) filter (where x.book = 'commission_receivable' and x.amount_minor > 0) as d_com,
           count(*) filter (where x.book = 'client_advance_receivable') as n_adv,
           count(*) filter (where x.book = 'client_advance_receivable' and x.amount_minor > 0) as d_adv,
           count(*) filter (where x.book = 'servicer_revenue') as n_rev,
           count(*) filter (where x.book = 'servicer_revenue' and x.amount_minor > 0) as d_rev,
           count(*) filter (where x.book = 'vat_pending') as n_vatp,
           count(*) filter (where x.book = 'vat_pending' and x.amount_minor > 0) as d_vatp,
           count(*) filter (where x.book = 'vat_collected') as n_vatc,
           count(*) filter (where x.book = 'vat_collected' and x.amount_minor > 0) as d_vatc,
           count(*) filter (where x.book = 'bank_fees' and x.amount_minor > 0) as d_fee,
           count(*) filter (where x.book = 'servicer_losses' and x.amount_minor > 0) as d_loss,
           -- (M2c-7c-1) 419, the client's credits owed back, and 7714, the recovery of an advance passed as a loss
           count(*) filter (where x.book = 'client_credit_owed') as n_cco,
           count(*) filter (where x.book = 'client_credit_owed' and x.amount_minor > 0) as d_cco,
           count(*) filter (where x.book = 'written_off_recovered') as n_rec,
           count(*) filter (where x.book = 'written_off_recovered' and x.amount_minor > 0) as d_rec,
           coalesce(sum(x.amount_minor) filter (where x.book in ('vat_pending', 'vat_collected')), 0) as s_vat
    into f
    from (select p.amount_minor, p.currency, la.book
          from public.ledger_posting p
          cross join lateral (select l.book from public.ledger_account l where l.id = p.ledger_account_id offset 0) la
          where p.entry_id = new.id) x;
    v_ok := f.ncur = 1 and case new.entry_type
      -- +4111[c] TTC / −7060[c] HT / −44574 VAT (−44571 when the servicer opted for débits); no VAT line when it is 0
      when 'commission_invoice' then f.n_com = 1 and f.d_com = 1 and f.n_rev = 1 and f.d_rev = 0
        and f.n_vatp + f.n_vatc <= 1 and f.d_vatp = 0 and f.d_vatc = 0 and f.n = 2 + f.n_vatp + f.n_vatc
      -- −4111[c] TTC / +7060[c] HT / +44574 v₁ / +44571 v₂
      when 'commission_credit_note' then f.n_com = 1 and f.d_com = 0 and f.n_rev = 1 and f.d_rev = 1
        and f.n_vatp <= 1 and f.n_vatc <= 1 and f.d_vatp = f.n_vatp and f.d_vatc = f.n_vatc
        and f.n = 2 + f.n_vatp + f.n_vatc
      -- +4670[c] D / −4679 D ‖ +4689 D / −4111[c] Dc / −4112[c] Da; one VAT pair +44574 v / −44571 v; D = Dc + Da
      when 'client_settlement' then f.n_pay = 1 and f.n_dts = 1 and f.n_dfc = 1
        and f.n_com <= 1 and f.n_adv <= 1 and f.n_com + f.n_adv >= 1 and f.d_adv = 0
        and f.n_vatp = f.n_vatc and f.n_vatp <= 1 and f.d_vatp = f.n_vatp and f.d_vatc = 0 and f.s_vat = 0
        and f.n = 3 + f.n_com + f.n_adv + f.n_vatp + f.n_vatc
      -- +4670[c] N / −5120[b] N
      when 'remittance' then f.n = 2 and f.n_pay = 1 and f.d_pay = 1 and f.n_cash = 1 and f.d_cash = 0
      -- +4679 S / −5120[b] S ‖ +5122[own] S / −4689 S
      when 'servicer_sweep' then f.n = 4 and f.n_dts = 1 and f.d_dts = 1 and f.n_cash = 1 and f.d_cash = 0
        and f.n_own = 1 and f.d_own = 1 and f.n_dfc = 1 and f.d_dfc = 0
      -- +5120[b] T / −4679 T ‖ +4689 T / −5122[own] T
      when 'servicer_top_up' then f.n = 4 and f.n_cash = 1 and f.d_cash = 1 and f.n_dts = 1 and f.d_dts = 0
        and f.n_dfc = 1 and f.d_dfc = 1 and f.n_own = 1 and f.d_own = 0
      -- +4679 F / −5120[b] F ‖ +6270 F / −4689 F
      when 'bank_fee' then f.n = 4 and f.n_dts = 1 and f.d_dts = 1 and f.n_cash = 1 and f.d_cash = 0
        and f.d_fee = 1 and f.n_dfc = 1 and f.d_dfc = 0
      -- +4679 A / −4670[c] A ‖ +4112[c] A / −4689 A
      when 'client_advance' then f.n = 4 and f.n_dts = 1 and f.d_dts = 1 and f.n_pay = 1 and f.d_pay = 0
        and f.n_adv = 1 and f.d_adv = 1 and f.n_dfc = 1 and f.d_dfc = 0
      -- +4679 X / −5120[b] X ‖ +6780 X / −4689 X
      when 'servicer_loss' then f.n = 4 and f.n_dts = 1 and f.d_dts = 1 and f.n_cash = 1 and f.d_cash = 0
        and f.d_loss = 1 and f.n_dfc = 1 and f.d_dfc = 0
      -- +5122[own] P / −4111[c] / −4112[c] / (M2c-7c-1) −419[c] surplus / −7714 recovery; VAT pair
      when 'client_payment_own' then f.n_own = 1 and f.d_own = 1
        and f.n_com <= 1 and f.d_com = 0 and f.n_adv <= 1 and f.d_adv = 0
        and f.n_cco <= 1 and f.d_cco = 0 and f.n_rec <= 1 and f.d_rec = 0
        and f.n_com + f.n_adv + f.n_cco + f.n_rec >= 1
        and f.n_vatp = f.n_vatc and f.n_vatp <= 1 and f.d_vatp = f.n_vatp and f.d_vatc = 0 and f.s_vat = 0
        and f.n = 1 + f.n_com + f.n_adv + f.n_cco + f.n_rec + f.n_vatp + f.n_vatc
      -- +5120[b] P / −4679 P ‖ +4689 P / −4111[c] / −4112[c] / (M2c-7c-1) −419[c] / −7714; VAT pair
      when 'client_payment_dedicated' then f.n_cash = 1 and f.d_cash = 1 and f.n_dts = 1 and f.d_dts = 0
        and f.n_dfc = 1 and f.d_dfc = 1
        and f.n_com <= 1 and f.d_com = 0 and f.n_adv <= 1 and f.d_adv = 0
        and f.n_cco <= 1 and f.d_cco = 0 and f.n_rec <= 1 and f.d_rec = 0
        and f.n_com + f.n_adv + f.n_cco + f.n_rec >= 1
        and f.n_vatp = f.n_vatc and f.n_vatp <= 1 and f.d_vatp = f.n_vatp and f.d_vatc = 0 and f.s_vat = 0
        and f.n = 3 + f.n_com + f.n_adv + f.n_cco + f.n_rec + f.n_vatp + f.n_vatc
      -- +4111[c] R (a credit note's refund) or (M2c-7c-1) +419[c] R (a credit owed back) / −5122[own] R
      when 'client_refund_own' then f.n = 2 and f.n_own = 1 and f.d_own = 0
        and ((f.n_com = 1 and f.d_com = 1 and f.n_cco = 0) or (f.n_cco = 1 and f.d_cco = 1 and f.n_com = 0))
      -- +6780 W / −4112[c] W
      when 'advance_write_off' then f.n = 2 and f.d_loss = 1 and f.n_adv = 1 and f.d_adv = 0
    end;
    if not v_ok then
      raise exception 'ledger: entry % does not have the shape of a % entry', new.id, new.entry_type using errcode = 'LG001';
    end if;
  end if;

  -- I4: per payment, at every date, what is left of it is never negative; per (payment, account),
  -- the net amount allocated is never negative. A payment has a handful of entries.
  if new.payment_id is not null then
    select * into v_pay from public.payment where id = new.payment_id;
    select min(p.currency) into v_bad from public.ledger_posting p
    where p.entry_id = new.id and p.currency <> v_pay.currency;
    if v_bad is not null then
      raise exception 'ledger: entry % moves % for a payment in %', new.id, v_bad, v_pay.currency using errcode = 'LG002';
    end if;
    with t as (
      select e.effective_date as d, e.account_id,
             coalesce((select sum(x.amount_minor) from public.ledger_posting x
                       where x.entry_id = e.id
                         and (select la.book from public.ledger_account la where la.id = x.ledger_account_id)
                             = 'unallocated_payment'), 0) as pool
      from public.ledger_entry e where e.payment_id = new.payment_id
    ),
    per_day as (select d, sum(pool) as pool from t group by d),
    per_account as (select d, account_id, sum(pool) as pool from t group by d, account_id),
    left_over as (
      select d, case when d >= v_pay.booking_date then v_pay.amount_minor else 0 end
                - sum(pool) over (order by d) as u
      from per_day),
    net as (select d, sum(pool) over (partition by account_id order by d) as allocated from per_account)
    select min(z.d)::text into v_bad
    from (select d from left_over where u < 0 union all select d from net where allocated < 0) z;
    if v_bad is not null then
      raise exception 'ledger: payment % would be overdrawn on % (entry %)', new.payment_id, v_bad, new.id
        using errcode = 'LG007';
    end if;
  end if;

  -- I6: a receivable credited by an allocation, a direct payment or a netting dated D never goes below zero from D
  -- on; a credit item debited by a netting dated D never goes above zero from D on. Checked for
  -- every entry that moves such a receivable (corrections and reversals included), so it holds
  -- after any sequence of entries.
  -- (M3a-3, review round 1) a capitalisation is such an entry, and its credit is such a credit: the interest it moves
  -- into capitalised_interest was due (C. civ. 1343-2 « Les intérêts échus … »), so that receivable never goes below
  -- zero from the capitalisation's date on, whatever is posted after it (an allocation, a correction, the reversal of
  -- the accrual it capitalised). An accrual or a charge only debits an interest, indemnity or cost component (LG010
  -- shapes) that no netting moves (nettings move principal only, I3): it can neither lower a low nor raise a netted
  -- credit item, so I6 holds for it unchecked.
  if new.entry_type in ('allocation', 'netting', 'adjustment', 'reversal', 'capitalisation') then
    select min(x.ledger_account_id::text) into v_bad
    from (
      -- (M3c-1) the date only for the side the entry moves, and only when the receivable is on the wrong side of zero some
      -- day (b): else there is nothing to refuse, and the entry of every accrual and reversal it ever had was looked up
      select a.ledger_account_id,
             case when a.has_cr and b.low < 0 then
             (select min(q.effective_date) from public.ledger_posting q
              where q.ledger_account_id = a.ledger_account_id and q.amount_minor < 0
                -- (M3c-1) and a direct payment, booked as a correction (source_type direct_payment): money the client
                -- received is money paid, so nothing posted later takes it back below zero either
                and (select e.entry_type in ('allocation', 'netting', 'capitalisation')
                            or (e.entry_type = 'adjustment' and e.source_type = 'direct_payment')
                     from public.ledger_entry e where e.id = q.entry_id)) end as d_cr,
             case when a.has_dr and b.high > 0 then
             (select min(q.effective_date) from public.ledger_posting q
              where q.ledger_account_id = a.ledger_account_id and q.amount_minor > 0
                and (select e.entry_type from public.ledger_entry e where e.id = q.entry_id) = 'netting') end as d_dr
      -- (M3c-1) the entry's own lines first, by its key alone; the book and the grouping outside: grouped in one step,
      -- ledger_posting_balance_idx offered the order the grouping wants, and a table counted empty (« vacuumed when no
      -- row was live, its pages kept ») priced reading that whole index like one probe — every posting, per entry
      from (select p.ledger_account_id, bool_or(p.amount_minor < 0) as has_cr, bool_or(p.amount_minor > 0) as has_dr
            from (select lp.ledger_account_id, lp.amount_minor from public.ledger_posting lp
                  where lp.entry_id = new.id offset 0) p
            where (select la.book from public.ledger_account la where la.id = p.ledger_account_id) = 'debtor_receivable'
            group by p.ledger_account_id) a
      -- (M3c-1) its lowest and its highest balance at the end of a day, from one read of its postings
      cross join lateral (
        select min(r.bal) as low, max(r.bal) as high
        from (select sum(g.s) over (order by g.d) as bal
              from (select q.effective_date as d, sum(q.amount_minor) as s from public.ledger_posting q
                    where q.ledger_account_id = a.ledger_account_id group by q.effective_date) g) r) b
      offset 0  -- (M3c-1) the two dates once per receivable: pulled up, its history was read again at each mention of them
    ) x
    cross join lateral (
      select min(r.bal) filter (where r.d >= x.d_cr) as low, max(r.bal) filter (where r.d >= x.d_dr) as high
      from (select g.d, sum(g.s) over (order by g.d) as bal
            from (select q.effective_date as d, sum(q.amount_minor) as s from public.ledger_posting q
                  where q.ledger_account_id = x.ledger_account_id group by q.effective_date) g) r
    ) w
    where (x.d_cr is not null or x.d_dr is not null)  -- (M3c-1) else its history is not read a second time
      and (w.low < 0 or w.high > 0);
    if v_bad is not null then
      raise exception 'ledger: entry % would overdraw receivable %', new.id, v_bad using errcode = 'LG007';
    end if;
  end if;
  return null;
end;
$$;

-- private.ledger_post_set, redefined from 20261207090000_calc_facts.sql (line 2023; same signature and settings —
-- SECURITY DEFINER, search_path '' —, its grants restated below). M3c-1: `set enable_seqscan = off` (it holds for the
-- triggers and the foreign keys' checks of its inserts too), and every stored row the set names is read by
-- its key, once per entry or line — the file, its ownership periods (one read gives the servicing start and the owner
-- on the date), the payment, the client, the item, and, for an entry whose key was used already, that entry —, where
-- joins read whole tables or, for the periods, compared every one of them with every row of the set. The requests,
-- their hashes, the checks and their order are the same. Nothing else changes.
create or replace function private.ledger_post_set()
returns table (entry_no integer, entry_id uuid, created boolean)
language plpgsql
security definer
set search_path = ''
set enable_seqscan = off
as $$
#variable_conflict use_column
declare
  v_bad text;
begin
  -- (M3a-3, design §9.4 d) reversal rows: their scope and lines, the reversed entries' (private.ledger_post_set_reversals)
  perform private.ledger_post_set_reversals();

  -- Entries with their derived scope, in our own working table.
  drop table if exists pg_temp._lps_e;
  create temp table _lps_e on commit drop as
  select e.entry_no, e.organization_id, e.entry_type, e.effective_date, e.idempotency_key, e.account_id,
         e.client_organization_id as given_client, coalesce(a.client_organization_id, e.client_organization_id) as client_organization_id,
         e.payment_id, e.source_type, e.source_id, nullif(btrim(e.reason), '') as reason, e.engine_version, e.inputs_hash,
         a.organization_id as account_organization_id, a.status as account_status, a.portfolio_id,
         a.currency as account_currency, o.servicing_start, o.owner_organization_id,
         t.allowed_books, t.requires_reason, p.organization_id as payment_organization_id, p.currency as payment_currency,
         -- (M3a-3) a reversal row's target and an engine entry's pack version; a reversal keeps the reversed entry's batch
         e.reverses_entry_id, e.rule_pack_version_id,
         (select r.boarding_batch_id from pg_temp._lps_rev r where r.entry_no = e.entry_no) as boarding_batch_id,
         gen_random_uuid() as id
  from pg_temp._lps_entry e
  -- (M3c-1) each row the entry names by its key alone, once per entry whatever the statistics (`offset 0` keeps the
  -- lateral one): joined, the whole table was read for each set
  left join lateral (select y.organization_id, y.client_organization_id, y.portfolio_id, y.status, y.currency
                     from public.account y where y.id = e.account_id offset 0) a on true
  -- (M3c-1) the file's ownership periods once per entry, by the file's key alone (a handful; they never overlap, so at
  -- most one holds the date): the servicing start and the owner on the date read from them (an aggregate is never
  -- pulled up: no `offset 0` needed). Before, the first was a semi-join on _lps_entry, which has no index on the file:
  -- every row of the set once per ownership period
  left join lateral (
    select min(y.valid_from) as servicing_start,
           (array_agg(y.owner_organization_id) filter (where y.valid_from <= e.effective_date
              and (y.valid_to is null or y.valid_to > e.effective_date)))[1] as owner_organization_id
    from public.claim_ownership_period y where y.account_id = e.account_id) o on true
  left join public.ledger_entry_type t on t.code = e.entry_type
  left join lateral (select y.organization_id, y.currency from public.payment y where y.id = e.payment_id offset 0) p on true;
  analyze pg_temp._lps_e;

  drop table if exists pg_temp._lps_l;
  create temp table _lps_l on commit drop as
  select l.entry_no, l.line_no, l.book, l.amount_minor, l.currency, l.claim_item_id, l.component, l.bank_account_id,
         e.organization_id, e.entry_type,
         -- (M3a-3) a reversal row's line: on the reversed line's ledger account (_lps_rev_acct)
         e.entry_type = 'reversal' as is_rev,
         -- (M2c-7c-1) 419, the client's credits owed back, is the client's too
         case when l.book in ('debtor_receivable', 'owner_claim', 'client_payable', 'commission_receivable', 'client_advance_receivable', 'servicer_revenue',
                              'client_credit_owed')
              then e.client_organization_id end
           as client_organization_id,
         case when l.book = 'owner_claim' then e.owner_organization_id end as owner_organization_id,
         case when l.book in ('debtor_receivable', 'owner_claim') then e.portfolio_id end as portfolio_id,
         case when l.book = 'debtor_receivable' then e.account_id end as account_id
  from pg_temp._lps_line l join pg_temp._lps_e e on e.entry_no = l.entry_no;
  analyze pg_temp._lps_l;

  -- Request: types, dates, reasons, keys, lines (LG006).
  select min(e.entry_no::text) into v_bad from pg_temp._lps_e e
  where e.entry_type not in ('cash_in', 'allocation', 'forward', 'cash_out', 'netting',
                             'commission_invoice', 'commission_credit_note', 'client_settlement', 'remittance', 'servicer_sweep',
                             'servicer_top_up', 'bank_fee', 'client_advance', 'servicer_loss', 'client_payment_own',
                             'client_payment_dedicated', 'client_refund_own', 'advance_write_off',
                             -- (M3a-3) the engine's entries and reversal rows
                             'accrual', 'charge', 'capitalisation', 'reversal')
     or (e.allowed_books is null and e.entry_type <> 'reversal');
  if v_bad is not null then
    raise exception 'ledger: entry % has a type that cannot be posted here', v_bad using errcode = 'LG006';
  end if;
  select min(e.entry_no::text) into v_bad from pg_temp._lps_e e
  where e.effective_date is null or e.effective_date > private.paris_today()
     or (e.requires_reason and e.reason is null)
     or e.idempotency_key !~ '^[A-Za-z0-9:._#-]{8,200}$'
     -- (M3a-3) a reversal row's account, client and payment are the reversed entry's (checked above and by the guard)
     or (e.entry_type <> 'reversal' and (e.entry_type in ('allocation', 'forward', 'cash_out')) <> (e.payment_id is not null))
     or (e.entry_type <> 'reversal'
         and (e.account_id is not null) <> (e.entry_type in ('allocation', 'netting', 'accrual', 'charge', 'capitalisation')))
     -- the client is given for the entries without an account that concern one: a forward, and the M2c entries
     -- with a client line (4670, 4111, 4112, 7060, (M2c-7c-1) 419); never for the others — (M2c-7c-1) but a client's
     -- payment, which names its client whatever it settles (a recovery alone posts 7714, a pooled book)
     or (e.given_client is not null and e.account_id is null and e.entry_type <> 'reversal'
         and e.entry_type not in ('client_payment_own', 'client_payment_dedicated')
         and not exists (select 1 from pg_temp._lps_l l where l.entry_no = e.entry_no
                           and l.book in ('client_payable', 'commission_receivable', 'client_advance_receivable', 'servicer_revenue',
                                          'client_credit_owed')))
     or (e.given_client is not null and e.entry_type in ('allocation', 'netting', 'accrual', 'charge', 'capitalisation'));
  if v_bad is not null then
    raise exception 'ledger: entry % needs a past date, its reason, a valid key, and the account or payment its type requires',
      v_bad using errcode = 'LG006';
  end if;
  -- (M3a-3) an engine entry carries the engine's metadata and its account's pack version (design §5.3; the pack's
  -- own is checked with LG010); only an engine entry is the engine's
  select min(e.entry_no::text) into v_bad from pg_temp._lps_e e
  where (e.entry_type in ('accrual', 'charge', 'capitalisation')
         and (e.engine_version is null or e.inputs_hash is null or e.rule_pack_version_id is null
              or e.source_type is distinct from 'engine'))
     or (e.entry_type not in ('accrual', 'charge', 'capitalisation') and e.source_type = 'engine');
  if v_bad is not null then
    raise exception 'ledger: engine entry % needs its engine version, inputs hash and rule-pack version, and only an engine entry is the engine''s',
      v_bad using errcode = 'LG006';
  end if;
  select min(k) into v_bad from (select e.organization_id::text || ' ' || e.idempotency_key as k from pg_temp._lps_e e
                                 group by e.organization_id, e.idempotency_key having count(*) > 1) d;
  if v_bad is not null then
    raise exception 'ledger: idempotency key % appears twice in one request', v_bad using errcode = 'LG006';
  end if;
  select min(e.entry_no::text) into v_bad from pg_temp._lps_e e
  left join (select l.entry_no, count(*) as n, min(l.line_no) as lo, max(l.line_no) as hi
             from pg_temp._lps_l l group by l.entry_no) c on c.entry_no = e.entry_no
  where c.n is null or c.n < 2 or c.n > 100000 or c.lo <> 1 or c.hi <> c.n;
  if v_bad is not null then
    raise exception 'ledger: entry % needs 2 to 100000 lines numbered from 1', v_bad using errcode = 'LG006';
  end if;
  select min(l.entry_no || ':' || l.line_no) into v_bad from pg_temp._lps_l l
  where l.amount_minor = 0 or abs(l.amount_minor) > 1000000000000000 or l.currency !~ '^[A-Z]{3}$'
     or (l.claim_item_id is not null) <> (l.book = 'debtor_receivable')
     or (l.component is not null) <> (l.book in ('debtor_receivable', 'owner_claim'))
     or (l.bank_account_id is not null) <> (l.book in ('client_money_cash', 'own_cash'));
  if v_bad is not null then
    raise exception 'ledger: line % needs a non-zero amount, a currency, and only the item, component or bank account of its book',
      v_bad using errcode = 'LG006';
  end if;

  -- Books allowed for the type (LG002).
  select min(l.entry_no || ':' || l.line_no) into v_bad
  from pg_temp._lps_l l join pg_temp._lps_e e on e.entry_no = l.entry_no
  where not (l.book = any (e.allowed_books));
  if v_bad is not null then
    raise exception 'ledger: line % uses a book not allowed for its entry type', v_bad using errcode = 'LG002';
  end if;

  -- Claims: a confirmed account of this servicer, servicing started, an owner on the date.
  select min(e.entry_no::text) into v_bad from pg_temp._lps_e e
  where e.account_id is not null and (e.account_organization_id is distinct from e.organization_id
                                      or (e.given_client is not null and e.given_client <> e.client_organization_id));
  if v_bad is not null then
    raise exception 'ledger: entry % names an account outside this organization', v_bad using errcode = 'LG002';
  end if;
  select min(e.entry_no::text) into v_bad from pg_temp._lps_e e
  where e.account_id is not null and (e.account_status = 'staged' or e.servicing_start is null
                                      or e.effective_date < e.servicing_start or e.owner_organization_id is null);
  if v_bad is not null then
    raise exception 'ledger: entry % is on an account not confirmed yet, before its servicing started, or without an owner',
      v_bad using errcode = 'LG006';
  end if;
  select min(l.entry_no || ':' || l.line_no) into v_bad
  from pg_temp._lps_l l join pg_temp._lps_e e on e.entry_no = l.entry_no
  left join lateral (select y.account_id from public.claim_item y where y.id = l.claim_item_id offset 0) i on true  -- (M3c-1)
  where l.book in ('debtor_receivable', 'owner_claim')
    and (l.currency <> e.account_currency
         or (l.book = 'debtor_receivable' and i.account_id is distinct from e.account_id));
  if v_bad is not null then
    raise exception 'ledger: claim line % must name an item of its entry''s account, in the account''s currency', v_bad
      using errcode = 'LG002';
  end if;

  -- Clients, bank accounts and payments belong to the servicer (LG002).
  select min(e.entry_no::text) into v_bad from pg_temp._lps_e e
  where (e.client_organization_id is not null  -- (M3c-1) the client by its key alone, never the servicer's clients
         and (select o.servicer_organization_id from public.organization o where o.id = e.client_organization_id)
             is distinct from e.organization_id)
     or (exists (select 1 from pg_temp._lps_l l where l.entry_no = e.entry_no
                   and l.book in ('client_payable', 'commission_receivable', 'client_advance_receivable', 'servicer_revenue',
                                  'client_credit_owed'))
         and e.client_organization_id is null)
     or (e.payment_id is not null and e.payment_organization_id is distinct from e.organization_id);
  if v_bad is not null then
    raise exception 'ledger: entry % pays no client of this servicer, or names a payment of another one', v_bad
      using errcode = 'LG002';
  end if;
  select min(l.entry_no || ':' || l.line_no) into v_bad
  from pg_temp._lps_l l join pg_temp._lps_e e on e.entry_no = l.entry_no
  where e.payment_id is not null and l.currency <> e.payment_currency;
  if v_bad is not null then
    raise exception 'ledger: line % is not in the currency of its payment', v_bad using errcode = 'LG002';
  end if;
  -- Debtor cash only on an active account dedicated to client funds, own cash (5122) only on an active own account;
  -- a concurrent closure waits.
  perform 1 from public.bank_account b
  where b.id in (select l.bank_account_id from pg_temp._lps_l l where l.bank_account_id is not null)
  order by b.id for share;
  select min(l.entry_no || ':' || l.line_no) into v_bad
  from pg_temp._lps_l l left join public.bank_account b on b.id = l.bank_account_id
  where l.book in ('client_money_cash', 'own_cash')
    and (b.id is null or b.organization_id <> l.organization_id or b.currency <> l.currency
         or b.purpose <> case l.book when 'client_money_cash' then 'client_funds' else 'own' end
         or b.status <> 'active');
  if v_bad is not null then
    raise exception 'ledger: line % is not on an active bank account of its purpose of this servicer (R124-2)', v_bad
      using errcode = 'LG002';
  end if;

  -- Fail fast (the deferred check is the backstop): balanced, receivable mirror, each fund closed (I2′), the
  -- 4679 / 4689 mirror (I12) (LG001).
  select min(k) into v_bad from (
    select l.entry_no || ' ' || l.currency as k from pg_temp._lps_l l
    group by l.entry_no, l.currency having sum(l.amount_minor) <> 0
    union all
    select l.entry_no || ' ' || l.component || ' ' || l.currency from pg_temp._lps_l l
    where l.book in ('debtor_receivable', 'owner_claim')
    group by l.entry_no, l.component, l.currency having sum(l.amount_minor) <> 0
    union all
    select l.entry_no || ' client fund ' || l.currency from pg_temp._lps_l l
    where l.book in ('client_money_cash', 'unallocated_payment', 'client_payable', 'due_to_servicer')
    group by l.entry_no, l.currency having sum(l.amount_minor) <> 0
    union all
    select l.entry_no || ' servicer fund ' || l.currency from pg_temp._lps_l l
    where l.book in ('due_from_client_funds', 'own_cash', 'commission_receivable', 'client_advance_receivable',
                     'vat_collected', 'vat_pending', 'servicer_revenue', 'bank_fees', 'servicer_losses',
                     'client_credit_owed', 'written_off_recovered')
    group by l.entry_no, l.currency having sum(l.amount_minor) <> 0
    union all
    select l.entry_no || ' 4679/4689 ' || l.currency from pg_temp._lps_l l
    where l.book in ('due_to_servicer', 'due_from_client_funds')
    group by l.entry_no, l.currency having sum(l.amount_minor) <> 0) x;
  if v_bad is not null then
    raise exception 'ledger: entry % is not balanced, breaks a mirror, or leaves a fund open', v_bad
      using errcode = 'LG001';
  end if;

  -- Whatever lowers a payment's remainder or a receivable, and every entry that moves 4670 (decided by its lines, not
  -- its type: the pending queue is read under this lock, M2c §5.5), waits for the servicer's allocation lock; then
  -- every writer of 4679 takes the remit lock. Order: allocation lock, then remit lock (then the invoice counter).
  perform pg_advisory_xact_lock(hashtext('payments:' || x.org))
  from (select distinct e.organization_id::text as org from pg_temp._lps_e e
        -- (M3a-3) and every engine entry and reversal row: each moves a receivable (ledger_reverse takes it too)
        where e.entry_type in ('allocation', 'forward', 'cash_out', 'netting', 'accrual', 'charge', 'capitalisation',
                               'reversal')
           or exists (select 1 from pg_temp._lps_l l where l.entry_no = e.entry_no and l.book = 'client_payable')
        order by 1) x;
  perform pg_advisory_xact_lock(hashtext('remit:' || x.org))
  from (select distinct e.organization_id::text as org from pg_temp._lps_e e
        where exists (select 1 from pg_temp._lps_l l where l.entry_no = e.entry_no and l.book = 'due_to_servicer')
        order by 1) x;

  -- Get or create the ledger accounts.
  insert into public.ledger_account (organization_id, book, currency, client_organization_id, portfolio_id,
                                     account_id, claim_item_id, component)
  select distinct l.organization_id, 'debtor_receivable', l.currency, l.client_organization_id, l.portfolio_id,
         l.account_id, l.claim_item_id, l.component
  from pg_temp._lps_l l where l.book = 'debtor_receivable' and not l.is_rev
  on conflict (claim_item_id, component) do nothing;
  insert into public.ledger_account (organization_id, book, currency, client_organization_id, owner_organization_id,
                                     portfolio_id, component, bank_account_id)
  select distinct l.organization_id, l.book, l.currency, l.client_organization_id, l.owner_organization_id,
         l.portfolio_id, l.component, l.bank_account_id
  from pg_temp._lps_l l where l.book <> 'debtor_receivable' and not l.is_rev
  -- (M2c-7f-3) every unique index an arbiter: ledger_account_pooled_key_uq too (one-to-one with the eight columns)
  on conflict do nothing;

  -- Pooled ledger accounts: a few distinct dimensions, each found by the unique index prefix.
  -- (M2c-7f-2) each dimension by its own key, by the one index that can serve it whatever the statistics: by the first
  -- three columns alone (« is not distinct from » is no index condition) a client's dimension read every account of
  -- the servicer's book, one per client. Now the dimension's key (private.ledger_pooled_key: its eight columns, a
  -- null spelt apart) is compared with ledger_account_pooled_key_uq's expression, and nothing else of the account is:
  -- no other index of ledger_account has a condition to work with (« book <> … », its predicate, is no btree
  -- condition), so no planted, stale or missing statistics, nor an index's size, can price another one the cheaper
  -- (with a client's own index, its predicate « portfolio_id is null » priced ledger_account_portfolio_idx, the
  -- « book = » ledger_account_org_book_idx, alike when the table was analysed empty). The key is one-to-one with the
  -- eight columns, and every account outside debtor_receivable has no claim item (ledger_account_shape): the account
  -- found is ledger_account_pooled_uq's.
  drop table if exists pg_temp._lps_dim;
  create temp table _lps_dim on commit drop as
  select d.*, (select la.id from public.ledger_account la
               where la.book <> 'debtor_receivable'
                 and private.ledger_pooled_key(la.organization_id, la.book, la.currency, la.client_organization_id,
                                               la.owner_organization_id, la.portfolio_id, la.component,
                                               la.bank_account_id)
                     = private.ledger_pooled_key(d.organization_id, d.book, d.currency, d.client_organization_id,
                                                 d.owner_organization_id, d.portfolio_id, d.component,
                                                 d.bank_account_id)) as ledger_account_id
  from (select distinct l.organization_id, l.book, l.currency, l.client_organization_id, l.owner_organization_id,
               l.portfolio_id, l.component, l.bank_account_id
        from pg_temp._lps_l l where l.book <> 'debtor_receivable' and not l.is_rev) d;

  -- (M2c-7f-2) a receivable line's account by its own key (ledger_account_receivable_uq: item, component), one probe
  -- per line: joined, stale statistics hashed the whole of ledger_account — every servicer's accounts — at each call
  drop table if exists pg_temp._lps_x;
  create temp table _lps_x on commit drop as
  select l.entry_no, l.line_no, l.amount_minor, l.currency,
         case when l.is_rev then (select ra.ledger_account_id from pg_temp._lps_rev_acct ra
                                  where ra.entry_no = l.entry_no and ra.line_no = l.line_no)
         else coalesce(case when l.book = 'debtor_receivable' then
                    (select r.id from public.ledger_account r
                     where r.claim_item_id = l.claim_item_id and r.component = l.component) end,
                  d.ledger_account_id) end as ledger_account_id
  from pg_temp._lps_l l
  left join pg_temp._lps_dim d on l.book <> 'debtor_receivable' and not l.is_rev and d.organization_id = l.organization_id
    and d.book = l.book and d.currency = l.currency
    and d.client_organization_id is not distinct from l.client_organization_id
    and d.owner_organization_id is not distinct from l.owner_organization_id
    and d.portfolio_id is not distinct from l.portfolio_id
    and d.component is not distinct from l.component
    and d.bank_account_id is not distinct from l.bank_account_id;
  if exists (select 1 from pg_temp._lps_x where ledger_account_id is null)
     or (select count(*) from pg_temp._lps_x) <> (select count(*) from pg_temp._lps_l) then
    raise exception 'ledger: lines without their ledger accounts' using errcode = 'LG006';
  end if;
  analyze pg_temp._lps_x;

  -- Canonical request hash per entry: line order does not matter.
  drop table if exists pg_temp._lps_h;
  create temp table _lps_h on commit drop as
  select e.entry_no, c.line_count,
         encode(sha256(convert_to((jsonb_build_object(
           'type', e.entry_type,
           'effective_date', e.effective_date,
           'account_id', e.account_id,
           'client_organization_id', e.client_organization_id,
           'payment_id', e.payment_id,
           'source', jsonb_build_array(e.source_type, e.source_id),
           'reason', e.reason,
           'engine', jsonb_build_array(e.engine_version, e.inputs_hash),
           'lines', c.lines)
           -- (M3a-3) only when set: every earlier request keeps its hash
           || jsonb_strip_nulls(jsonb_build_object('reverses_entry_id', e.reverses_entry_id,
                                                   'rule_pack_version_id', e.rule_pack_version_id))
           )::text, 'UTF8')), 'hex') as request_hash
  from pg_temp._lps_e e
  join (select x.entry_no, count(*)::integer as line_count,
               jsonb_agg(jsonb_build_array(x.ledger_account_id, x.currency, x.amount_minor)
                         order by x.ledger_account_id, x.amount_minor) as lines
        from pg_temp._lps_x x group by x.entry_no) c on c.entry_no = e.entry_no;

  drop table if exists pg_temp._lps_new;
  create temp table _lps_new (id uuid primary key) on commit drop;
  with ins as (
    insert into public.ledger_entry (id, organization_id, client_organization_id, portfolio_id, account_id, entry_type,
                                     effective_date, line_count, idempotency_key, request_hash, payment_id, source_type,
                                     source_id, reason, engine_version, inputs_hash,
                                     reverses_entry_id, rule_pack_version_id, boarding_batch_id)
    select e.id, e.organization_id, e.client_organization_id, e.portfolio_id, e.account_id, e.entry_type,
           e.effective_date, h.line_count, e.idempotency_key, h.request_hash, e.payment_id, e.source_type,
           e.source_id, e.reason, e.engine_version, e.inputs_hash,
           e.reverses_entry_id, e.rule_pack_version_id, e.boarding_batch_id
    from pg_temp._lps_e e join pg_temp._lps_h h on h.entry_no = e.entry_no
    order by e.entry_no
    on conflict (organization_id, idempotency_key) do nothing
    returning id
  )
  insert into pg_temp._lps_new select ins.id from ins;

  -- A key already used: the same request returns its entry, another request is refused.
  -- (M3c-1) only for the entries this call did not create, each by its key: nothing is read of the ledger for a new set
  select min(e.idempotency_key) into v_bad
  from (select k.entry_no, k.organization_id, k.idempotency_key from pg_temp._lps_e k
        where not exists (select 1 from pg_temp._lps_new n where n.id = k.id) offset 0) e
  join pg_temp._lps_h h on h.entry_no = e.entry_no
  cross join lateral (select y.request_hash from public.ledger_entry y
                      where y.organization_id = e.organization_id and y.idempotency_key = e.idempotency_key offset 0) x
  where x.request_hash <> h.request_hash;
  if v_bad is not null then
    raise exception 'ledger: idempotency key % was used for a different request', v_bad using errcode = 'LG004';
  end if;

  insert into public.ledger_posting (entry_id, line_no, ledger_account_id, amount_minor, currency, effective_date)
  select e.id, x.line_no, x.ledger_account_id, x.amount_minor, x.currency, e.effective_date
  from pg_temp._lps_e e
  join pg_temp._lps_new n on n.id = e.id
  join pg_temp._lps_x x on x.entry_no = e.entry_no;

  -- Every pending check now (balance, mirror, closure, shapes, payments, receivables): a refused
  -- request fails here, inside the caller's call, with its SQLSTATE.
  set constraints public.ledger_entry_balanced immediate;
  set constraints public.ledger_entry_balanced deferred;

  return query
  select e.entry_no, coalesce(n.id, x.id), n.id is not null
  from pg_temp._lps_e e
  left join pg_temp._lps_new n on n.id = e.id
  left join lateral (select y.id from public.ledger_entry y  -- (M3c-1) as above
                     where n.id is null and y.organization_id = e.organization_id
                       and y.idempotency_key = e.idempotency_key offset 0) x on true
  order by e.entry_no;
end;
$$;
revoke execute on function private.ledger_post_set() from public, anon, authenticated, service_role;

-- private.ledger_account_guard, redefined from 20261111090000_remittance_funds.sql (line 189; same signature, set
-- search_path ''; a trigger's function, no grant). M3c-1: `set enable_seqscan = off`, and each row a new account
-- names (servicer, client, owner, portfolio, item, bank account) by its key alone. A set that opens the accounts of
-- its files (a first close: one per item and component) read every claim item of the database, and a plan kept from a
-- one-entry post may do so once per account. The refusals are the same. Nothing else changes.
create or replace function private.ledger_account_guard()
returns trigger
language plpgsql
set search_path = ''
set enable_seqscan = off
as $$
declare v_bad text;
begin
  select min(coalesce(n.id::text, '?')) into v_bad from new_rows n
  -- (M3c-1) the rows a new account names, each by its key alone (`offset 0` keeps the lateral one), what must match
  -- compared outside: a null matches nothing, as before
  left join lateral (select x.kind from public.organization x where x.id = n.organization_id offset 0) o on true
  left join lateral (select x.servicer_organization_id from public.organization x
                     where x.id = n.client_organization_id offset 0) c on true
  left join lateral (select x.id from public.organization x where x.id = n.owner_organization_id offset 0) w on true
  left join lateral (select x.organization_id, x.client_organization_id from public.portfolio x
                     where x.id = n.portfolio_id offset 0) p on true
  left join lateral (select x.currency from public.claim_item x where x.id = n.claim_item_id offset 0) i on true
  left join lateral (select x.organization_id, x.currency, x.status, x.purpose from public.bank_account x
                     where x.id = n.bank_account_id offset 0) y on true
  where not exists (select 1 from public.ledger_book b where b.code = n.book)
     or not exists (select 1 from public.currency c where c.code = n.currency)
     or (n.component is not null and not exists (select 1 from public.ledger_component c where c.code = n.component))
     -- the servicer is a servicer; clients, owners and portfolios belong to it
     or (o.kind = 'servicer') is not true
     or (n.client_organization_id is not null and (c.servicer_organization_id = n.organization_id) is not true)
     or (n.owner_organization_id is not null and w.id is null)
     or (n.portfolio_id is not null and (p.organization_id = n.organization_id
                                         and p.client_organization_id = n.client_organization_id) is not true)
     or (n.claim_item_id is not null and (i.currency = n.currency) is not true)
     -- debtor cash lands only on an active account dedicated to client funds (R124-2, CPCE-02); own cash (5122) only
     -- on an active own account
     or (n.bank_account_id is not null
         and (y.organization_id = n.organization_id and y.currency = n.currency and y.status = 'active'
              and y.purpose = case n.book when 'client_money_cash' then 'client_funds' when 'own_cash' then 'own' end)
             is not true);
  if v_bad is not null then
    raise exception 'ledger: ledger account % is not coherent (book, currency, component, tenant, item or bank account)', v_bad
      using errcode = 'LG002';
  end if;
  return null;
end;
$$;

-- private.ledger_posting_guard, redefined from 20261207090000_calc_facts.sql (line 1929; same signature, set
-- search_path ''; a trigger's function, no grant). M3c-1: `set enable_seqscan = off`, and each line's entry, ledger
-- account and entry type by its key alone in a lateral (`offset 0` keeps it one). Joined, the whole ledger, entries
-- and accounts, was read once a call whatever the set; and a trigger's statement keeps its plan for the session, so
-- the one a one-entry post makes must hold for the next set of thousands. Not `enable_nestloop = off`: a one-entry
-- post would hash the whole ledger. The refusals and the engine pass are the same. Nothing else changes.
create or replace function private.ledger_posting_guard()
returns trigger
language plpgsql
set search_path = ''
set enable_seqscan = off
as $$
declare
  v_bad text;
  v_engine boolean;
begin
  -- (M3a-3) one pass: the same join, the same refusals (LG002), and whether a line can move an engine amount
  select min(case when e.id is null or la.id is null
     or n.line_no > e.line_count
     or n.currency <> la.currency
     or n.effective_date <> e.effective_date
     or la.organization_id <> e.organization_id
     or (la.client_organization_id is not null and la.client_organization_id is distinct from e.client_organization_id)
     or (la.portfolio_id is not null and la.portfolio_id is distinct from e.portfolio_id)
     or (la.account_id is not null and la.account_id is distinct from e.account_id)
     or (t.allowed_books is not null and not (la.book = any (t.allowed_books)))
              then n.entry_id || ':' || n.line_no end),
         coalesce(bool_or(la.book = 'debtor_receivable'
                          and e.entry_type in ('accrual', 'charge', 'capitalisation', 'adjustment')), false)
  into v_bad, v_engine
  from new_rows n
  -- (M3c-1) each of them by its key alone, one probe a line
  left join lateral (select x.id, x.line_count, x.effective_date, x.organization_id, x.client_organization_id, x.portfolio_id,
                            x.account_id, x.entry_type
                     from public.ledger_entry x where x.id = n.entry_id offset 0) e on true
  left join lateral (select x.id, x.currency, x.organization_id, x.client_organization_id, x.portfolio_id, x.account_id, x.book
                     from public.ledger_account x where x.id = n.ledger_account_id offset 0) la on true
  left join lateral (select x.allowed_books from public.ledger_entry_type x where x.code = e.entry_type offset 0) t on true;
  if v_bad is not null then
    raise exception 'ledger: posting % does not fit its entry (closed entry, account, currency, date, tenant or book)', v_bad
      using errcode = 'LG002';
  end if;
  -- (M3a-3) the engine pass (LG010, design §3.3): only for a statement with a receivable line of an engine entry or a
  -- correction — allocations, nettings, reversals and openings move only amounts an entry the pass passed put there
  -- (an opening, the seller's components). Our own working table (ADR-0012 temp-schema rule).
  if v_engine then
    drop table if exists pg_temp._lg10_line;
    create temp table _lg10_line on commit drop as
    select n.entry_id, n.line_no, n.amount_minor, n.ledger_account_id from new_rows n;
    v_bad := private.ledger_engine_faults();
    if v_bad is not null then
      raise exception '%', v_bad using errcode = 'LG010';
    end if;
  end if;
  return null;
end;
$$;

-- private.ledger_entry_guard, redefined from 20261127090000_set_off_bars.sql (line 496; same signature, set
-- search_path ''; a trigger's function, no grant). M3c-1: `set enable_seqscan = off`, and each row the entry names
-- (servicer, client, portfolio, file, payment, reversed entry) by its key alone, for the reason above; with « id = …
-- and portfolio_id = … » in one probe, a table counted empty could also take the portfolio's index and read all its
-- files per entry. The refusals are the same. Nothing else changes.
create or replace function private.ledger_entry_guard()
returns trigger
language plpgsql
set search_path = ''
set enable_seqscan = off
as $$
declare v_bad text;
begin
  -- (M3c-1) each row named by the entry read by its key alone (`offset 0` keeps the lateral one), what it must match
  -- compared outside: a null matches nothing, as before
  select min(n.id::text) into v_bad from new_rows n
  left join lateral (select x.kind from public.organization x where x.id = n.organization_id offset 0) o on true
  left join lateral (select x.servicer_organization_id from public.organization x
                     where x.id = n.client_organization_id offset 0) c on true
  left join lateral (select x.organization_id, x.client_organization_id from public.portfolio x
                     where x.id = n.portfolio_id offset 0) p on true
  left join lateral (select x.organization_id, x.portfolio_id from public.account x where x.id = n.account_id offset 0) a on true
  left join lateral (select x.organization_id from public.payment x where x.id = n.payment_id offset 0) y on true
  where (o.kind = 'servicer') is not true
     or (n.client_organization_id is not null and (c.servicer_organization_id = n.organization_id) is not true)
     or (n.portfolio_id is not null and (p.organization_id = n.organization_id
                                         and p.client_organization_id = n.client_organization_id) is not true)
     or (n.account_id is not null and (a.portfolio_id = n.portfolio_id
                                       and a.organization_id = n.organization_id) is not true)
     or (n.payment_id is not null and (y.organization_id = n.organization_id) is not true);
  if v_bad is not null then
    raise exception 'ledger: entry % is outside its tenant (organization, client, portfolio, account, payment)', v_bad
      using errcode = 'LG002';
  end if;
  -- One keyed lookup per reversal (the reversed entry, by its primary key: fenced, so that no other index of
  -- ledger_entry is read for it). (M2c-7d-2) The one exception: a barred settlement's reversal under its own run's key
  -- (both keys and the source read off that one row; anything unknown — a null — is no exception).
  select min(n.id::text) into v_bad from new_rows n
  cross join lateral (select t.entry_type, t.organization_id, t.source_type, t.source_id, t.idempotency_key
                      from public.ledger_entry t where t.id = n.reverses_entry_id offset 0) t
  where n.reverses_entry_id is not null
    and t.entry_type in ('commission_invoice', 'commission_credit_note', 'client_settlement', 'advance_write_off')
    and not coalesce(t.entry_type = 'client_settlement' and t.organization_id = n.organization_id
                     and t.source_type = 'remittance_run'
                     and t.idempotency_key = 'settle:' || t.source_id || ':barred'
                     and n.idempotency_key = 'return:barred:' || t.source_id, false);
  if v_bad is not null then
    raise exception 'ledger: entry % reverses a commission document, a settlement or a write-off (never reversed: issue a credit note)',
      v_bad using errcode = 'LG003';
  end if;
  -- A reversal keeps the reversed entry's scope and payment; a cash_in is never reversed (a wrong
  -- statement line is corrected by a payment-tagged cash_out).
  select min(n.id::text) into v_bad from new_rows n
  left join lateral (select x.id, x.reverses_entry_id, x.entry_type, x.organization_id, x.client_organization_id,
                            x.portfolio_id, x.account_id, x.payment_id, x.line_count, x.effective_date
                     from public.ledger_entry x where x.id = n.reverses_entry_id offset 0) t on true
  where n.reverses_entry_id is not null
    and (t.id is null or t.reverses_entry_id is not null
         or t.entry_type = 'cash_in'
         or t.organization_id <> n.organization_id
         or t.client_organization_id is distinct from n.client_organization_id
         or t.portfolio_id is distinct from n.portfolio_id
         or t.account_id is distinct from n.account_id
         or t.payment_id is distinct from n.payment_id
         or t.line_count <> n.line_count
         or n.effective_date < t.effective_date);
  if v_bad is not null then
    raise exception 'ledger: reversal % does not match the entry it reverses', v_bad using errcode = 'LG003';
  end if;
  return null;
end;
$$;

-- private.remitted_cover_check, redefined from 20261122090000_remitted_reversals_covered.sql (line 686; same
-- signature and settings — SECURITY DEFINER, search_path '', enable_seqscan off —; a trigger's function, no grant).
-- M3c-1: at once back for the reversal of an accrual, a charge or a capitalisation (one read by key), whose gap is
-- always 0. Nothing else changes.
create or replace function private.remitted_cover_check()
returns trigger
language plpgsql
security definer
set search_path = ''
set enable_seqscan = off
as $$
declare
  v record;
  v_gap bigint;
begin
  -- (M3c-1) an engine entry holds no payment: it is no item of a remittance, no booking of a payout, no advance
  if (select e.entry_type from public.ledger_entry e where e.id = new.reverses_entry_id)
     in ('accrual', 'charge', 'capitalisation') then
    return null;
  end if;
  v_gap := private.remitted_cover_gap(new.id);
  if v_gap <> 0 then
    raise exception 'ledger: reversal % of an entry remitted to client % is not covered by an advance (gap %)',
      new.id, new.client_organization_id, v_gap using errcode = 'LG009';
  end if;
  for v in select z.id
           from (select u.ledger_entry_id from private.unplanned_paid_item u
                 where u.booking_entry_id = new.reverses_entry_id offset 0) u
           cross join lateral (select z.id from public.ledger_entry z
                               where z.reverses_entry_id = u.ledger_entry_id offset 0) z loop
    v_gap := private.remitted_cover_gap(v.id);
    if v_gap <> 0 then
      raise exception 'ledger: reversal % of an entry remitted to client % is not covered by an advance (gap %)',
        v.id, new.client_organization_id, v_gap using errcode = 'LG009';
    end if;
  end loop;
  for v in select a.cause_entry_id from public.client_advance a
           where a.entry_id = new.reverses_entry_id and a.cause = 'remitted_reversal' loop
    v_gap := private.remitted_cover_gap(v.cause_entry_id);
    if v_gap <> 0 then
      raise exception 'ledger: reversal % of an entry remitted to client % is not covered by an advance (gap %)',
        v.cause_entry_id, new.client_organization_id, v_gap using errcode = 'LG009';
    end if;
  end loop;
  return null;
end;
$$;

-- private.check_allocation_lines, redefined from 20261207090000_calc_facts.sql (line 2445; same signature and
-- settings — set search_path '' —, its grants restated below). M3c-1: `set enable_seqscan = off`, and the ledger
-- accounts of each line's item, then their postings, by their keys alone. On a ledger counted empty it read every
-- receivable account and every posting for each line (known since M3a-3, whose reads test analysed the tables first); on
-- one counted at two rows, every posting still, through the lateral. The checks, their order and their
-- messages are the same. Nothing else changes.
create or replace function private.check_allocation_lines()
returns void
language plpgsql
set search_path = ''
set enable_seqscan = off
as $$
declare
  v_bad text;
  v_interest text[];
  v_principal text[];
begin
  if to_regclass('pg_temp._cal_line') is null then
    raise exception 'allocation: the lines first (pg_temp._cal_line)' using errcode = 'LG006';
  end if;
  analyze pg_temp._cal_line;
  perform private.allocation_lines_scope_check();

  -- An item as a whole (review fix): no allocation takes an item's receivable — every component summed, negative ones
  -- included (a negative balancing line: the seller's components above the legal balance 3.12) — below zero at any
  -- date from the allocation's on. What it does not owe stays an overpayment (founder #8). Each check is the lowest
  -- running total of the item from that date on, less this run's allocations on the item up to that one (in date
  -- order): one keyed lateral lookup per (payment, item), whatever the statistics of the ledger.
  drop table if exists pg_temp._alloc_item;
  create temp table _alloc_item on commit drop as
  select x.payment_id, x.claim_item_id, x.effective_date,
         sum(x.amount) over (partition by x.claim_item_id order by x.effective_date, x.ord
                             rows between unbounded preceding and current row) as cum
  from (select c.ref as payment_id, c.ord, c.effective_date, c.claim_item_id, sum(c.amount_minor) as amount
        from pg_temp._cal_line c
        group by c.ref, c.ord, c.effective_date, c.claim_item_id) x;
  select min(z.payment_id) into v_bad
  from pg_temp._alloc_item z
  cross join lateral (
    select least(coalesce(sum(g.s) filter (where g.d <= z.effective_date), 0),
                 min(g.bal) filter (where g.d > z.effective_date)) as low
    from (select q.effective_date as d, sum(q.amount_minor) as s,
                 sum(sum(q.amount_minor)) over (order by q.effective_date) as bal
          -- (M3c-1) the item's accounts by its key alone, their postings by the account's, the book and the days outside
          from (select y.id, y.book from public.ledger_account y where y.claim_item_id = z.claim_item_id offset 0) la
          cross join lateral (select y.effective_date, y.amount_minor from public.ledger_posting y
                              where y.ledger_account_id = la.id offset 0) q
          where la.book = 'debtor_receivable'
          group by q.effective_date) g) w
  where w.low - z.cum < 0;
  if v_bad is not null then
    raise exception 'allocation: payment % would take an item below what it owes as a whole', v_bad
      using errcode = 'LG007';
  end if;

  -- 1343-1 « Le paiement partiel s'impute d'abord sur les intérêts »: no principal of an item while that item's
  -- interest still has something available at the date, after this run's earlier plans (same file: date order) and
  -- this entry's own interest lines.
  select coalesce(array_agg(c.code) filter (where c.family = 'interest'), '{}'),
         coalesce(array_agg(c.code) filter (where c.family = 'principal'), '{}')
  into v_interest, v_principal from public.ledger_component c;
  drop table if exists pg_temp._alloc_int;
  create temp table _alloc_int on commit drop as
  select x.payment_id, x.ord, x.effective_date, la.id as ledger_account_id
  from (select distinct c.ref as payment_id, c.ord, c.effective_date, c.claim_item_id
        from pg_temp._cal_line c
        where c.component = any (v_principal)) x
  cross join lateral (select y.id, y.component from public.ledger_account y  -- (M3c-1)
                      where y.claim_item_id = x.claim_item_id offset 0) la
  where la.component = any (v_interest);
  if exists (select from pg_temp._alloc_int) then
    analyze pg_temp._alloc_int;
    drop table if exists pg_temp._alloc_cum;
    create temp table _alloc_cum on commit drop as
    select y.ledger_account_id, y.ord, sum(y.amount) over (partition by y.ledger_account_id order by y.ord) as cum
    from (select la.id as ledger_account_id, c.ord, sum(c.amount_minor) as amount
          from pg_temp._cal_line c
          cross join lateral (select y.id from public.ledger_account y  -- (M3c-1)
                              where y.claim_item_id = c.claim_item_id and y.component = c.component offset 0) la
          where c.component = any (v_interest)
          group by la.id, c.ord) y;
    create index on pg_temp._alloc_cum (ledger_account_id, ord);
    analyze pg_temp._alloc_cum;
    select min(z.payment_id) into v_bad
    from (select i.payment_id,
                 private.receivable_low(i.ledger_account_id, i.effective_date)
                 - coalesce((select c.cum from pg_temp._alloc_cum c
                             where c.ledger_account_id = i.ledger_account_id and c.ord <= i.ord
                             order by c.ord desc limit 1), 0) as left_over
          from pg_temp._alloc_int i) z
    where z.left_over > 0;
    if v_bad is not null then
      raise exception 'allocation: payment % pays principal while interest of the same debt is due (1343-1)', v_bad
        using errcode = 'LG006';
    end if;
  end if;

end;
$$;
revoke execute on function private.check_allocation_lines() from public, anon, authenticated, service_role;

-- The three other functions that write to the ledger: their settings only, their bodies unchanged. PostgreSQL plans its own
-- check of each foreign key under the settings of the function that inserts, and keeps that plan for the session from the
-- sixth run on: made on a ledger of one page by six small reversals, whichever function posted them, the check of
-- ledger_entry_reverses_entry_id_fkey read the whole ledger for each reversal of the next set. (A later redefinition of one
-- of them must restate the setting: 056a reads the catalogue.)
alter function private.ledger_post(uuid, text, date, text, jsonb, jsonb) set enable_seqscan = off;
alter function private.ledger_reverse(uuid, text, text, date) set enable_seqscan = off;
alter function private.post_opening_balances(uuid) set enable_seqscan = off;

-- claim_ownership_period_owner_idx, replaced (20261209090000_engine_dirty_nestloop.sql, line 45: (owner_organization_id,
-- account_id)). It was the only btree with the file as a key column, its second: for a table counted empty a read by file
-- could take it and read every owner's periods. The file is now carried by the index, not a key of it: an owner's files are
-- still read from the index alone (private.engine_dirty_after_billing_identity), and a read by file has the exclusion
-- constraint's index only.
drop index public.claim_ownership_period_owner_idx;
create index claim_ownership_period_owner_idx on public.claim_ownership_period (owner_organization_id) include (account_id);
