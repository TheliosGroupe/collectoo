-- M2c-7f-3: the carried items (plan docs/design/m2c-7f-plan.md §9; ADR-0014 « M2c-7f-3 »). Items carried from PR #52
-- (M2c-7f-1, merged) and PR #53 (M2c-7f-2): ADR-0014 « M2c-7f-1 review fixes », round 1, Left open; « M2c-7f-1 — CI round
-- (PR #52) », rounds 1–2, Left open; « M2c-7f-2 », Left open; PROGRESS's PR #52 and PR #53 entries.
--   1 (MB-1)  private.allocation_begin stamps the allocation job's gate read (clock_timestamp(): pg_temp._alloc_gate);
--             the worker calls it before its read of the files; private.post_allocations' backstop also refuses an end
--             of the client's mandate known after that stamp (private.client_event_known's known_at: an old
--             « Tutelle ou curatelle » row from its qualification as a tutelle) — before, an old row qualified between
--             the gate's read and the post kept its own recording and the payment received after it was allocated.
--             Review round 1 (MB1-WINDOW-NO-BACKSTOP): an end stamped before the job's stamp but committed after its
--             read was in neither check; public.record_client_status_event and public.qualify_protection_event take the
--             servicer's client_events: lock before they stamp, held to their commit, and the worker's stamp is
--             private.allocation_stamp (new), which passes that lock shared: it waits for such a command's commit.
--   2         five reads of the servicer's sweeps or top-ups in flight by `organization_id` and constants — each a read
--             of the servicer's whole set in flight by bank_transfer_org_idx under the reads tests' no-statistics plant
--             (CI round 2's verifier) — by the servicer's text key (private.servicer_flight_minor, private.servicer_flight):
--             public.transfer_file_download's and public.generate_transfer_file's sweeps sum, public.link_debit's
--             own_credit lookup (by its end-to-end id instead), private.run_payment_checks' servicer_shortfall details,
--             private.run_transfer_checks' sweeps in flight (and, in the same function, its payouts and refunds in flight,
--             its top-ups pending and servicer_funds_unswept's sweep probe), public.transfer_overview's sweeps sum.
--   3         private.run_transfer_checks' transfer_already_debited « ordered, or in a file replacing another »: the
--             servicer's payouts and refunds in flight by the same key (it read every transfer of the servicer, its
--             booked past too).
--   2b        bank_transfer_org_idx bound to its key (`organization_id is not null`: the same entries), as round 1 bound
--             the partial indexes: the reads test of item 2 showed private.transfer_file_release's updates (keyed by the
--             file through its items) taking it whole by its status column alone — every servicer's transfers in a file
--             (ADR-0014 « M2c-7f-1 — CI round (PR #52) », round 2, Left open, its default); and the servicers' text key
--             spelt so that it proves nothing of organization_id (coalesce), or the key reads could take that index
--             whole (private.servicer_flight_minor and private.servicer_flight redefined by it).
--   4         the nightly's runs-in-flight reads: measured with 10,000 other servicers' runs in flight and generic plans
--             (test_close_out_reads_integration.py): keyed, no change.
--   5         private.ledger_post_set's pooled accounts' insert « on conflict do nothing » with no conflict target: every
--             unique index of ledger_account its arbiter — ledger_account_pooled_key_uq (7f-2) with
--             ledger_account_pooled_uq; before, two sessions creating the same pooled account could raise
--             unique_violation on the former instead of doing nothing. The same rows.
--   6         private.run_remittance_runs_checks' list of the servicer's clients (I18) by its key alone in a fence: the
--             « distinct » could be served by commission_invoice_client_idx read whole in its order, every servicer's
--             invoices (the near tie 7f-1 left open; CI's order took it once, PR #53).
--   review round 1 (found by the db job's runs) private.bank_booking_post_rows' update of the runs booked by their
--             keys alone: its status filter spelt so that it proves nothing of remittance_run_pending_uq's predicate.
-- Every redefinition is copied whole from its latest definition (named above it), SECURITY DEFINER, its SET clauses,
-- search_path '' and its grants restated. No public signature changes (database.types.ts unchanged): the one new
-- function, private.allocation_stamp, is internal (the worker's). The
-- cancellation-after-download switch is not written.


------------------------------------------------------------------------------------------
-- 1 (MB-1): the allocation job's stamp and the backstop
------------------------------------------------------------------------------------------

-- private.allocation_begin, redefined from 20261126090000_client_events.sql (line 1244; same signature and settings —
-- not SECURITY DEFINER, search_path '' —, its grants restated below). M2c-7f-3 (MB-1): it also stamps the allocation
-- job's gate read, pg_temp._alloc_gate (read_at: clock_timestamp()). The SQL fixtures call it before writing their
-- plans (one session: that stamp is theirs). The worker calls it, then private.allocation_stamp (review round 1: the
-- stamp taken again behind the servicer's client events, so that an end stamped before it is committed before the
-- job's read), then reads its files (collectoo_worker.jobs.allocation.run_allocate, then load_files). An end of the
-- client's mandate known after the stamp is one the job could not have read (post_allocations refuses it). Nothing
-- else changes.

create or replace function private.allocation_begin()
returns void
language plpgsql
set search_path = ''
as $$
begin
  drop table if exists pg_temp._alloc_line;
  drop table if exists pg_temp._alloc_gate;
  -- (M2c-7f-3, MB-1) the job's gate read: an end known after it is the backstop's (private.post_allocations)
  create temp table _alloc_gate (read_at timestamptz not null) on commit drop;
  insert into pg_temp._alloc_gate (read_at) values (clock_timestamp());
  drop table if exists pg_temp._alloc_target;
  create temp table _alloc_target (
    payment_id uuid primary key,
    ord bigint not null unique,
    account_id uuid not null,       -- the file allocated to: the payment's, or the one ops named (founder #8)
    outcome text not null check (outcome in ('allocate', 'nothing_due', 'credit_note_to_apply', 'account_closed',
                                             'currency_mismatch', 'before_servicing_start', 'hold_blocks_allocation',
                                             'client_mandate_ended')),
    effective_date date,
    policy jsonb,
    designation jsonb,
    inputs_hash text,
    check ((outcome = 'allocate') = (effective_date is not null and policy is not null and inputs_hash is not null))
  ) on commit drop;
  create temp table _alloc_line (
    payment_id uuid not null,
    seq integer not null check (seq >= 1),
    claim_item_id uuid not null,
    component text not null,
    amount_minor bigint not null check (amount_minor > 0),
    primary key (payment_id, seq)
  ) on commit drop;
end;
$$;


-- (M2c-7f-3 review round 1, MB1-WINDOW-NO-BACKSTOP) private.allocation_stamp: the allocation job's stamp of its gate
-- read, taken behind the servicer's client events (new). A stamp alone left a window: a command that stamps an end of a
-- client's mandate (« Enregistrer un événement »: the event's recorded_at; « Préciser : tutelle ou curatelle »: its
-- qualification row's) does so at its insert, before its commit; stamped before the job's stamp and committed after
-- the job's read of its files, the end was in neither the read (uncommitted) nor the backstop's « known after the
-- stamp ». Those two commands now take the servicer's client_events: lock exclusively before they stamp, held to their
-- commit; this function takes the same lock shared, stamps, and lets it go at once (the lock is taken in a
-- subtransaction rolled back on purpose: « if a lock is acquired after establishing a savepoint, the lock is released
-- immediately if the savepoint is rolled back to », PostgreSQL's explicit locking). So the stamp waits for every such
-- command in flight to commit (the read after it, a statement of its own, sees their ends: the gate holds the
-- payments), and a command that takes the lock after it stamps later (the backstop refuses its end). The job holds
-- nothing of it afterwards: the commands never wait for an allocation chunk (their 2 s lock_timeout), and nothing waits
-- on the job through it (no deadlock: the job, holding the payments: lock, waits only for a command's commit; the
-- commands, under the payout_accounts: and client_events: locks, never take the payments: lock or a payment's or a
-- file's row). It waits 10 s at most (a command left open: the job's transaction fails, and the queue runs it again).
-- The stamp replaces private.allocation_begin's (a single session's: the SQL fixtures). The worker calls it after
-- private.allocation_begin, before load_files (collectoo_worker.jobs.allocation.run_allocate).
create function private.allocation_stamp(p_organization_id uuid)
returns timestamptz
language plpgsql
set search_path = ''
set lock_timeout = '10s'
as $$
declare
  v_at timestamptz;
begin
  if p_organization_id is null or to_regclass('pg_temp._alloc_gate') is null then
    raise exception 'allocation: the job''s working tables first (private.allocation_begin)' using errcode = 'LG006';
  end if;
  begin
    perform pg_advisory_xact_lock_shared(hashtext('client_events:' || p_organization_id::text));
    v_at := clock_timestamp();
    -- the subtransaction rolled back on purpose: the shared lock goes with it (the stamp is kept in v_at)
    raise exception 'allocation stamp taken' using errcode = 'LGS01';
  exception when sqlstate 'LGS01' then
    null;
  end;
  delete from pg_temp._alloc_gate;
  insert into pg_temp._alloc_gate (read_at) values (v_at);
  return v_at;
end;
$$;


-- private.post_allocations, redefined from 20261202090000_close_out_hardening.sql (line 2885; same signature and
-- settings, SECURITY DEFINER, search_path '' and its grants restated below). M2c-7f-3 (MB-1; ADR-0014 « M2c-7f-1 review
-- fixes », round 1, Left open): _alloc_end carries when the servicer knew each end (private.client_event_known's
-- known_at: an event's recording, or an old « Tutelle ou curatelle » row's qualification as a tutelle), and the
-- backstop also refuses an end known after the job's stamp (pg_temp._alloc_gate: private.allocation_stamp in the
-- worker, private.allocation_begin in the SQL fixtures): an old row qualified between the gate's read and the post is
-- now caught — before, its own recording, older than the payment's match, let the payment through (C. civ. 2003). An
-- end known before the stamp is the gate's: the stamp waited for its command's commit (review round 1: the commands
-- that stamp an end hold the servicer's client_events: lock to their commit, private.allocation_stamp passes it), so
-- the job's own read, after the stamp, saw it and held the payment. 046c's fixtures post such payments by the job's SQL
-- in one transaction, matched at its start after a qualification stamped later, and the 7f-1 form (known_at against the
-- match) refused them. No stamp read (none written): every end known is after it. Nothing else changes.

create or replace function private.post_allocations(p_organization_id uuid, p_trigger text, p_engine_version text)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  p_run_id uuid;
  v_bad text;
  v_today date := private.paris_today();
  v_interest text[];
  v_principal text[];
  v_summary jsonb;
  v_gate timestamptz;   -- (M2c-7f-3, MB-1) the job's gate read (private.allocation_stamp, private.allocation_begin)
begin
  if p_engine_version is null or p_engine_version !~ '^[a-z0-9.-]{1,40}$' then
    raise exception 'allocation: engine version required' using errcode = 'LG006';
  end if;
  if p_trigger is null or p_trigger not in ('ready', 'continuation') then
    raise exception 'allocation: unknown trigger %', p_trigger using errcode = 'LG006';
  end if;
  -- the allocation lock (design §5.2): the caller holds it already when it read the balances
  perform pg_advisory_xact_lock(hashtext('payments:' || p_organization_id::text));
  insert into public.allocation_run (organization_id, trigger) values (p_organization_id, p_trigger)
  returning id into p_run_id;
  analyze pg_temp._alloc_target;
  analyze pg_temp._alloc_line;
  -- (M2c-7f-3, MB-1) the job's stamp; none (no gate read stamped): every end known counts as after it
  select coalesce(max(g.read_at), '-infinity'::timestamptz) into v_gate from pg_temp._alloc_gate g;

  drop table if exists pg_temp._alloc_t;
  create temp table _alloc_t on commit drop as
  select t.payment_id, t.ord, t.account_id, t.outcome, t.effective_date, t.policy, t.designation, t.inputs_hash,
         p.organization_id as payment_org, p.amount_minor, p.currency as payment_currency, p.booking_date, p.status,
         p.review_reason, coalesce((p.allocation_instruction ->> 'account_id')::uuid, p.account_id) as payment_target,
         p.matched_at,  -- (M2c-7f-1, H14) when the payment was matched: the backstop's end recorded after it
         coalesce(p.allocation_instruction -> 'releases', '[]') as released,
         a.organization_id as account_org, a.client_organization_id, a.portfolio_id, a.status as account_status,
         a.currency as account_currency, s.start as servicing_start, coalesce(h.n, 0) as holds,
         nb.d as not_before,
         row_number() over (order by t.ord)::integer as entry_no
  from pg_temp._alloc_target t
  left join public.payment p on p.id = t.payment_id
  left join public.account a on a.id = t.account_id
  left join lateral (select min(o.valid_from) as start from public.claim_ownership_period o
                     where o.account_id = t.account_id) s on true
  left join lateral (select count(*) as n from public.account_hold x
                     where x.account_id = t.account_id and x.ended_at is null
                       and x.kind in ('surendettement', 'collective_proceeding')) h on true
  -- M2b-6: the money of an allocation reversed at a later date (a bank return: design §2 #3) is back from that date
  -- only, so the payment is allocated again from then on (I4)
  left join lateral (select max(e.effective_date) as d from public.ledger_entry e
                     join public.ledger_entry r on r.id = e.reverses_entry_id
                     where e.payment_id = t.payment_id and e.effective_date > r.effective_date) nb on true;
  alter table pg_temp._alloc_t add primary key (payment_id);
  analyze pg_temp._alloc_t;
  -- (M2c-7f-1, H14) the clients' mandates' ends read again here, as private.gate_assignments reads them (the earliest
  -- end of each client's mandate, private.client_end_event: one keyed read per client of the run), with the day each
  -- was recorded: an end committed between the job's read of its files and this post is caught
  drop table if exists pg_temp._alloc_end;
  create temp table _alloc_end on commit drop as
  -- (M2c-7f-3, MB-1) with when the servicer knew it (private.client_event_known, by the event's key)
  select c.client_id, e.effective_date as ended_on, e.recorded_at, k.known_at
  from (select distinct t.client_organization_id as client_id from pg_temp._alloc_t t
        where t.client_organization_id is not null) c
  cross join lateral (select x.event_id, x.effective_date, x.recorded_at
                      from private.client_end_event(c.client_id, 'infinity') x) e
  left join lateral (select y.known_at from private.client_event_known(e.event_id, 'infinity') y) k on true;

  -- The run's payments: this servicer's, still ready, on the file the engine planned for.
  select min(t.payment_id::text) into v_bad from pg_temp._alloc_t t
  where t.payment_org is distinct from p_organization_id or t.account_org is distinct from p_organization_id
     or t.status not in ('matched', 'partially_allocated') or t.review_reason is not null
     or t.payment_target is distinct from t.account_id;
  if v_bad is not null then
    raise exception 'allocation: payment % is not ready for allocation on this file', v_bad using errcode = 'LG006';
  end if;
  -- Gates (design §8.4; the job read the same facts under the same locks): a confirmed open file, the payment's
  -- currency (1343-3), not before servicing started unless ops checked it (#10), no surendettement or collective
  -- proceeding unless a judge authorised it (#12); dated greatest(booking date, servicing start), never in the future.
  select min(t.payment_id::text) into v_bad from pg_temp._alloc_t t
  where t.outcome = 'allocate'
    and (t.account_status = 'staged' or t.account_status like 'closed%'
         or t.account_currency <> t.payment_currency
         or t.servicing_start is null
         or t.effective_date <> greatest(t.booking_date, t.servicing_start, coalesce(t.not_before, t.booking_date))
         or t.effective_date > v_today
         or (t.booking_date < t.servicing_start and not (t.released ? 'before_servicing_start'))
         or (t.holds > 0 and not (t.released ? 'hold_blocks_allocation'))
         -- (M2c-7f-1, H14) received on or after the end of the client's mandate (client_mandate_ended, never released),
         -- an end recorded after the payment's match: one the gate could not have read when it let the payment through
         -- (an end recorded before the match holds the payment at the match, and again at the job's own read);
         -- (M2c-7f-3, MB-1) or known after the job's stamp — an old « Tutelle ou curatelle » row qualified as a tutelle
         -- between the job's gate read and this post: its recording is older than the match, its knowledge is not (an
         -- end known before the stamp was committed before the job's read, which held the payment: the stamp waited for
         -- its command, private.allocation_stamp)
         or exists (select 1 from pg_temp._alloc_end x
                    where x.client_id = t.client_organization_id and x.ended_on <= t.booking_date
                      and (x.recorded_at > coalesce(t.matched_at, '-infinity'::timestamptz)
                           or coalesce(x.known_at, 'infinity'::timestamptz) > v_gate)));
  if v_bad is not null then
    raise exception 'allocation: payment % may not be allocated on this file now', v_bad using errcode = 'LG006';
  end if;
  -- Lines: only for allocations, on items of the planned file, with an allocation per line.
  select min(l.payment_id::text) into v_bad
  from pg_temp._alloc_line l
  left join pg_temp._alloc_t t on t.payment_id = l.payment_id
  left join public.claim_item i on i.id = l.claim_item_id
  left join public.ledger_component c on c.code = l.component
  where t.payment_id is null or t.outcome <> 'allocate' or i.account_id is distinct from t.account_id or c.code is null;
  if v_bad is not null then
    raise exception 'allocation: payment % has lines outside its plan or its file', v_bad using errcode = 'LG006';
  end if;
  select min(t.payment_id::text) into v_bad from pg_temp._alloc_t t
  where t.outcome = 'allocate' and not exists (select 1 from pg_temp._alloc_line l where l.payment_id = t.payment_id);
  if v_bad is not null then
    raise exception 'allocation: payment % has no line', v_bad using errcode = 'LG006';
  end if;

  -- What is left of each payment (I4 before posting; ledger_entry_verify re-checks every date).
  drop table if exists pg_temp._alloc_u;
  create temp table _alloc_u on commit drop as
  select t.payment_id, t.amount_minor, x.allocated_minor as allocated,
         x.allocated_minor + x.returned_minor as moved
  from pg_temp._alloc_t t
  join private.payment_positions(array(select y.payment_id from pg_temp._alloc_t y)) x on x.payment_id = t.payment_id;
  alter table pg_temp._alloc_u add primary key (payment_id);
  select min(x.payment_id::text) into v_bad
  from (select l.payment_id, sum(l.amount_minor) as s from pg_temp._alloc_line l group by l.payment_id) x
  join pg_temp._alloc_u u on u.payment_id = x.payment_id
  where x.s > u.amount_minor - u.moved;
  if v_bad is not null then
    raise exception 'allocation: payment % would allocate more than is left of it', v_bad using errcode = 'LG007';
  end if;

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
  from (select t.payment_id, t.ord, t.effective_date, l.claim_item_id, sum(l.amount_minor) as amount
        from pg_temp._alloc_t t join pg_temp._alloc_line l on l.payment_id = t.payment_id
        where t.outcome = 'allocate'
        group by t.payment_id, t.ord, t.effective_date, l.claim_item_id) x;
  select min(z.payment_id::text) into v_bad
  from pg_temp._alloc_item z
  cross join lateral (
    select least(coalesce(sum(g.s) filter (where g.d <= z.effective_date), 0),
                 min(g.bal) filter (where g.d > z.effective_date)) as low
    from (select q.effective_date as d, sum(q.amount_minor) as s,
                 sum(sum(q.amount_minor)) over (order by q.effective_date) as bal
          from public.ledger_account la
          join public.ledger_posting q on q.ledger_account_id = la.id
          where la.claim_item_id = z.claim_item_id and la.book = 'debtor_receivable'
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
  from (select distinct t.payment_id, t.ord, t.effective_date, l.claim_item_id
        from pg_temp._alloc_t t join pg_temp._alloc_line l on l.payment_id = t.payment_id
        where l.component = any (v_principal)) x
  join public.ledger_account la on la.claim_item_id = x.claim_item_id and la.component = any (v_interest);
  if exists (select from pg_temp._alloc_int) then
    analyze pg_temp._alloc_int;
    drop table if exists pg_temp._alloc_cum;
    create temp table _alloc_cum on commit drop as
    select y.ledger_account_id, y.ord, sum(y.amount) over (partition by y.ledger_account_id order by y.ord) as cum
    from (select la.id as ledger_account_id, t.ord, sum(l.amount_minor) as amount
          from pg_temp._alloc_t t
          join pg_temp._alloc_line l on l.payment_id = t.payment_id and l.component = any (v_interest)
          join public.ledger_account la on la.claim_item_id = l.claim_item_id and la.component = l.component
          group by la.id, t.ord) y;
    create index on pg_temp._alloc_cum (ledger_account_id, ord);
    analyze pg_temp._alloc_cum;
    select min(z.payment_id::text) into v_bad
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

  -- One allocation entry per (payment, file): 4710 pool debit, 4670 credit to the file's client, one 1100 credit per
  -- (item, component) in the waterfall's order, one 3100 debit per component.
  perform private.ledger_post_set_begin();
  insert into pg_temp._lps_entry (entry_no, organization_id, entry_type, effective_date, idempotency_key, account_id,
                                  payment_id, source_type, source_id, engine_version, inputs_hash)
  select t.entry_no, p_organization_id, 'allocation', t.effective_date,
         'alloc:' || p_run_id || ':' || t.payment_id || ':' || t.account_id, t.account_id, t.payment_id,
         'allocation_run', p_run_id::text, p_engine_version, t.inputs_hash
  from pg_temp._alloc_t t where t.outcome = 'allocate';
  insert into pg_temp._lps_line (entry_no, line_no, book, amount_minor, currency, claim_item_id, component)
  select t.entry_no, 1, 'unallocated_payment', s.total, t.account_currency, null::uuid, null::text
  from pg_temp._alloc_t t
  join (select l.payment_id, sum(l.amount_minor) as total from pg_temp._alloc_line l group by l.payment_id) s
    on s.payment_id = t.payment_id
  union all
  select t.entry_no, 2, 'client_payable', -s.total, t.account_currency, null, null
  from pg_temp._alloc_t t
  join (select l.payment_id, sum(l.amount_minor) as total from pg_temp._alloc_line l group by l.payment_id) s
    on s.payment_id = t.payment_id
  union all
  select t.entry_no, 2 + row_number() over (partition by l.payment_id order by l.seq), 'debtor_receivable',
         -l.amount_minor, t.account_currency, l.claim_item_id, l.component
  from pg_temp._alloc_t t join pg_temp._alloc_line l on l.payment_id = t.payment_id
  union all
  select t.entry_no, 2 + n.lines + row_number() over (partition by c.payment_id order by c.component), 'owner_claim',
         c.total, t.account_currency, null, c.component
  from (select l.payment_id, l.component, sum(l.amount_minor) as total from pg_temp._alloc_line l
        group by l.payment_id, l.component) c
  join pg_temp._alloc_t t on t.payment_id = c.payment_id
  join (select l.payment_id, count(*)::integer as lines from pg_temp._alloc_line l group by l.payment_id) n
    on n.payment_id = c.payment_id;

  drop table if exists pg_temp._alloc_posted;
  create temp table _alloc_posted on commit drop as
  select x.entry_no, x.entry_id, x.created from private.ledger_post_set() x;

  insert into private.allocation_plan (entry_id, run_id, payment_id, account_id, effective_date, policy, designation,
                                       inputs_hash, engine_version)
  select x.entry_id, p_run_id, t.payment_id, t.account_id, t.effective_date, t.policy, t.designation, t.inputs_hash,
         p_engine_version
  from pg_temp._alloc_posted x join pg_temp._alloc_t t on t.entry_no = x.entry_no
  where x.created;

  -- R124-5: the client is told of each allocation (exactly once: unique entry).
  insert into public.client_notification (organization_id, client_organization_id, portfolio_id, account_id,
                                          payment_id, ledger_entry_id, kind)
  select p_organization_id, t.client_organization_id, t.portfolio_id, t.account_id, t.payment_id, x.entry_id,
         'payment_allocated'
  from pg_temp._alloc_posted x join pg_temp._alloc_t t on t.entry_no = x.entry_no
  where x.created;

  -- The payments' states (design §7): allocated (nothing left), partially allocated (an overpayment, kept in 4710:
  -- founder #8), or still matched with the reason the engine gave (gated, nothing due, credit note to apply).
  update public.payment p set
    status = case when u.allocated + coalesce(s.total, 0) = 0 then 'matched'
                  when u.amount_minor - u.moved - coalesce(s.total, 0) = 0 then 'allocated'
                  else 'partially_allocated' end,
    -- an overpayment ops sent to another file that is now gated or owes nothing: back to where ops sent it from
    -- (the payment's own file is not the one held or closed)
    review_reason = case when t.outcome <> 'allocate' and t.account_id <> p.account_id
                           then case when u.allocated = 0 then 'nothing_due' else 'overpayment' end
                         when t.outcome <> 'allocate' then t.outcome
                         when u.amount_minor - u.moved - coalesce(s.total, 0) = 0 then null
                         else 'overpayment' end,
    -- ops' decisions are consumed by an allocation (or void back from another file); a payment stopped at another
    -- gate of its own file keeps them, so the gates ops released stay released (review fix)
    allocation_instruction = case when t.outcome = 'allocate' or t.account_id <> p.account_id then null
                                  else p.allocation_instruction end
  from pg_temp._alloc_t t
  join pg_temp._alloc_u u on u.payment_id = t.payment_id
  left join (select l.payment_id, sum(l.amount_minor) as total from pg_temp._alloc_line l group by l.payment_id) s
    on s.payment_id = t.payment_id
  where p.id = t.payment_id;

  select jsonb_build_object(
    'run_id', p_run_id,
    'payments', count(*),
    'entries', (select count(*) from pg_temp._alloc_posted where created),
    'allocated_minor', coalesce((select sum(l.amount_minor) from pg_temp._alloc_line l), 0)::text,
    'outcomes', coalesce((select jsonb_object_agg(o.outcome, o.n) from (
                  select t.outcome, count(*) as n from pg_temp._alloc_t t group by t.outcome) o), '{}'),
    'overpayments', count(*) filter (where t.outcome = 'allocate'
                                      and u.amount_minor - u.moved > (select sum(l.amount_minor) from pg_temp._alloc_line l
                                                                       where l.payment_id = t.payment_id)))
  into v_summary
  from pg_temp._alloc_t t join pg_temp._alloc_u u on u.payment_id = t.payment_id;
  update public.allocation_run set summary = v_summary, finished_at = now() where id = p_run_id;
  return v_summary;
end;
$$;


------------------------------------------------------------------------------------------
-- 1 (MB-1), review round 1: the commands that stamp an end, under the client events' lock
------------------------------------------------------------------------------------------

-- public.record_client_status_event (« Enregistrer un événement »), redefined from 20261126090000_client_events.sql
-- (line 706; same signature and settings — SECURITY DEFINER, search_path '', enable_seqscan off, lock_timeout 2s —,
-- its grants restated below). M2c-7f-3 review round 1 (MB1-WINDOW-NO-BACKSTOP): after the payout_accounts: lock it
-- takes the servicer's client_events: lock, before the event is stamped (private.allocation_stamp). Nothing else
-- changes.
create or replace function public.record_client_status_event(p_idempotency_key text, p_client_organization_id uuid,
                                                             p_kind text, p_effective_date date,
                                                             p_evidence_document_id uuid, p_note text,
                                                             p_payout_account_id uuid default null,
                                                             p_publication_date date default null,
                                                             p_representative jsonb default null,
                                                             p_refers_to uuid default null,
                                                             p_declared jsonb default null)
returns jsonb
language plpgsql
security definer
set search_path = ''
set enable_seqscan = off
set lock_timeout = '2s'
as $$
declare
  c public.organization;
  v_note text := nullif(btrim(coalesce(p_note, '')), '');
  v_request jsonb := jsonb_build_object('client_organization_id', p_client_organization_id, 'kind', p_kind,
                                        'effective_date', p_effective_date,
                                        'evidence_document_id', p_evidence_document_id,
                                        'note', nullif(btrim(coalesce(p_note, '')), ''),
                                        'payout_account_id', p_payout_account_id,
                                        'publication_date', p_publication_date,
                                        'representative', p_representative, 'refers_to', p_refers_to,
                                        'declared', p_declared);
  v_result jsonb;
  v_id uuid;
  v_rep jsonb;
  v_rep_id uuid;
  v_items jsonb;
begin
  select * into c from public.organization where id = p_client_organization_id;
  if c.id is null or c.servicer_organization_id is null
     or not private.has_role(c.servicer_organization_id, array['admin']) then
    raise exception 'not allowed' using errcode = 'insufficient_privilege';
  end if;
  v_result := private.command_replay('record_client_status_event', p_idempotency_key, v_request);
  if v_result is not null then
    return v_result;
  end if;
  if p_kind is null or p_kind not in ('proceeding_opened', 'liquidation', 'death', 'guardianship', 'mandate_ended',
                                     'curatorship', 'claims_declared', 'seizure', 'seizure_released') then
    raise exception 'client event: invalid kind' using errcode = 'check_violation';
  end if;
  if p_effective_date is null or p_effective_date > private.paris_today() then
    raise exception 'client event: the date cannot be in the future' using errcode = 'check_violation';
  end if;
  if p_evidence_document_id is null
     or not private.client_document_of(p_evidence_document_id, c.id, 'client_status_evidence') then
    raise exception 'client event: the evidence is required' using errcode = 'check_violation';
  end if;
  if length(v_note) > 2000 then
    raise exception 'client event: the note is too long' using errcode = 'check_violation';
  end if;
  -- (M2c-7d-1, plan §6.2.1) the BODACC publication of a judgment (R622-24: the declarations' two months run from it)
  if p_publication_date is not null
     and (p_kind not in ('proceeding_opened', 'liquidation') or p_publication_date < p_effective_date
          or p_publication_date > private.paris_today()) then
    raise exception 'client event refused: bad_publication_date' using errcode = 'check_violation';
  end if;
  -- ([check 2] gap 6) only a release names another event: the seizure it lifts
  if p_refers_to is not null and p_kind <> 'seizure_released' then
    raise exception 'client event refused: refers_to_not_allowed' using errcode = 'check_violation';
  end if;
  if p_kind = 'seizure_released' and p_refers_to is null then
    raise exception 'client event refused: release_without_seizure' using errcode = 'check_violation';
  end if;
  -- ([critic] L8, [check 2]) a declaration names its documents and amounts; nothing else does
  if (p_kind = 'claims_declared') <> (p_declared is not null) then
    raise exception 'client event refused: not_declarable' using errcode = 'check_violation';
  end if;
  if p_kind = 'claims_declared' and not exists (
       select 1 from public.client_status_event e
       where e.client_organization_id = c.id and e.kind in ('proceeding_opened', 'liquidation')
         and e.effective_date <= p_effective_date) then
    raise exception 'client event refused: claims_declared_without_proceeding' using errcode = 'check_violation';
  end if;
  if p_kind = 'claims_declared' then
    v_items := private.declared_items(c.id, p_declared);
    if v_items is null then
      raise exception 'client event refused: not_declarable' using errcode = 'check_violation';
    end if;
  end if;
  -- ([check 1] gap 3) who acts for the client, given with the event (its first row in the side table)
  if p_representative is not null then
    if p_kind not in ('death', 'guardianship', 'curatorship', 'liquidation', 'proceeding_opened') then
      raise exception 'client event refused: not_an_event_with_representative' using errcode = 'check_violation';
    end if;
    v_rep := private.representative_clean(p_representative);
    if v_rep is null then
      raise exception 'client event refused: bad_representative' using errcode = 'check_violation';
    end if;
    if not private.representative_fits(p_kind, v_rep ->> 'role') then
      raise exception 'client event refused: role_mismatch' using errcode = 'check_violation';
    end if;
  end if;
  -- the lock the payout-account decisions take: a client's confirmation or refusal in flight sees the event, or
  -- finishes before it is recorded (private.payout_court_appointed)
  perform pg_advisory_xact_lock(hashtext('payout_accounts:' || c.servicer_organization_id::text));
  -- (M2c-7f-3 review round 1, MB1-WINDOW-NO-BACKSTOP) the client events' lock, before the event is stamped and held to
  -- the commit: an allocation job's stamp (private.allocation_stamp) waits for this command to commit, or is taken
  -- before it starts (an event stamped after the job's stamp: the backstop's)
  perform pg_advisory_xact_lock(hashtext('client_events:' || c.servicer_organization_id::text));
  -- ([check 2] gap 6) under that lock: the seizure named is the client's, effective on or before the release, and not
  -- released yet (client_status_event_release_uq is the backstop: its unique_violation is the same refusal)
  if p_kind = 'seizure_released' and not exists (
       select 1 from public.client_status_event s
       where s.id = p_refers_to and s.kind = 'seizure' and s.client_organization_id = c.id
         and s.organization_id = c.servicer_organization_id and s.effective_date <= p_effective_date
         and not exists (select 1 from public.client_status_event r
                         where r.refers_to_event_id = s.id and r.kind = 'seizure_released')) then
    raise exception 'client event refused: release_without_seizure' using errcode = 'check_violation';
  end if;
  -- (review round 1, CC-2) stamped now that it holds the lock, not at its transaction's start: a confirmation that took
  -- the lock first (and so never saw this event) is before it, and does not count as confirmed after it
  begin
    insert into public.client_status_event (organization_id, client_organization_id, kind, effective_date,
                                            evidence_document_id, payout_account_id, note, recorded_by,
                                            publication_date, refers_to_event_id, recorded_at)
    values (c.servicer_organization_id, c.id, p_kind, p_effective_date, p_evidence_document_id, p_payout_account_id,
            v_note, auth.uid(), p_publication_date, p_refers_to, clock_timestamp())
    returning id into v_id;
  exception when unique_violation then
    raise exception 'client event refused: release_without_seizure' using errcode = 'check_violation';
  end;
  v_result := jsonb_build_object('client_status_event_id', v_id);
  if v_rep is not null then
    insert into public.client_status_event_representative (organization_id, client_organization_id, event_id,
                                                           representative, evidence_document_id, recorded_by)
    values (c.servicer_organization_id, c.id, v_id, v_rep, p_evidence_document_id, auth.uid())
    returning id into v_rep_id;
    v_result := v_result || jsonb_build_object('representative_id', v_rep_id);
  end if;
  if v_items is not null then
    insert into public.claims_declared_item (event_id, organization_id, client_organization_id, document_kind,
                                             document_id, amount_minor)
    select v_id, c.servicer_organization_id, c.id, x ->> 'document_kind', (x ->> 'document_id')::uuid,
           (x ->> 'amount_minor')::bigint
    from jsonb_array_elements(v_items) x;
    v_result := v_result || jsonb_build_object('declared', jsonb_array_length(v_items));
  end if;
  perform private.command_record('record_client_status_event', p_idempotency_key, v_request, v_result);
  return v_result;
end;
$$;


-- public.qualify_protection_event (« Préciser : tutelle ou curatelle »), redefined from 20261126090000_client_events.sql
-- (line 915; same signature and settings — SECURITY DEFINER, search_path '', enable_seqscan off, lock_timeout 2s —, its
-- grants restated below). M2c-7f-3 review round 1 (MB1-WINDOW-NO-BACKSTOP): after the payout_accounts: lock it takes
-- the servicer's client_events: lock, before its qualification row is stamped (private.allocation_stamp). Nothing else
-- changes.
create or replace function public.qualify_protection_event(p_idempotency_key text, p_event_id uuid, p_kind text,
                                                p_evidence_document_id uuid)
returns jsonb
language plpgsql
security definer
set search_path = ''
set enable_seqscan = off
set lock_timeout = '2s'
as $$
declare
  e public.client_status_event;
  v_request jsonb := jsonb_build_object('event_id', p_event_id, 'kind', p_kind,
                                        'evidence_document_id', p_evidence_document_id);
  v_result jsonb;
  v_cu uuid;
begin
  select * into e from public.client_status_event where id = p_event_id;
  if not found or not private.has_role(e.organization_id, array['admin']) then
    raise exception 'not allowed' using errcode = 'insufficient_privilege';
  end if;
  v_result := private.command_replay('qualify_protection_event', p_idempotency_key, v_request);
  if v_result is not null then
    return v_result;
  end if;
  if p_kind is null or p_kind not in ('guardianship', 'curatorship') then
    raise exception 'protection qualification refused: bad_kind' using errcode = 'check_violation';
  end if;
  if e.kind <> 'guardianship' or e.qualified_at is not null then
    raise exception 'protection qualification refused: not_an_old_guardianship' using errcode = 'check_violation';
  end if;
  if p_evidence_document_id is null
     or not private.client_document_of(p_evidence_document_id, e.client_organization_id, 'client_status_evidence') then
    raise exception 'protection qualification refused: evidence_required' using errcode = 'check_violation';
  end if;
  perform pg_advisory_xact_lock(hashtext('payout_accounts:' || e.organization_id::text));
  -- (M2c-7f-3 review round 1, MB1-WINDOW-NO-BACKSTOP) the client events' lock, before the qualification is stamped and
  -- held to the commit: an allocation job's stamp (private.allocation_stamp) waits for this command to commit, or is
  -- taken before it starts (a qualification stamped after the job's stamp: the backstop's)
  perform pg_advisory_xact_lock(hashtext('client_events:' || e.organization_id::text));
  if exists (select 1 from public.client_status_event_qualification q where q.event_id = e.id) then
    raise exception 'protection qualification refused: already_qualified' using errcode = 'check_violation';
  end if;
  -- (review round 1, CC-2) the curatorship event stamped under the lock, as « Enregistrer un événement » stamps one
  if p_kind = 'curatorship' then
    insert into public.client_status_event (organization_id, client_organization_id, kind, effective_date,
                                            evidence_document_id, note, recorded_by, recorded_at)
    values (e.organization_id, e.client_organization_id, 'curatorship', e.effective_date, e.evidence_document_id,
            e.note, auth.uid(), clock_timestamp())
    returning id into v_cu;
  end if;
  insert into public.client_status_event_qualification (event_id, organization_id, client_organization_id, kind,
                                                        curatorship_event_id, evidence_document_id, recorded_by)
  values (e.id, e.organization_id, e.client_organization_id, p_kind, v_cu, p_evidence_document_id, auth.uid());
  v_result := jsonb_build_object('event_id', e.id, 'kind', p_kind, 'curatorship_event_id', v_cu);
  perform private.command_record('qualify_protection_event', p_idempotency_key, v_request, v_result);
  return v_result;
end;
$$;



------------------------------------------------------------------------------------------
-- 2b: bank_transfer_org_idx bound to its key
------------------------------------------------------------------------------------------

-- (M2c-7f-3) The servicer's index of its transfers by status and age, bound to its key as CI round (PR #52) bound every
-- partial index of bank_transfer: its predicate `organization_id is not null` (the column is NOT NULL: the same
-- entries) is proved by a condition on the servicer only, so a read that names a status and no servicer can no longer
-- take it whole by its second column. 7f-3's reads test (test_close_out_reads_integration.py,
-- test_the_sweep_and_top_up_reads_7f3_keys_are_bounded_per_call) showed it: under the no-statistics plant
-- private.transfer_file_release's two updates by the file's transfers (`t.id = any (…) and t.transfer_file_id = … and
-- t.status = 'in_file'`) read it by `status = 'in_file'` alone, every servicer's transfers in a file (1,285 rows each
-- for a file of one sweep) — ADR-0014 « M2c-7f-1 — CI round (PR #52) », round 2, Left open, its default. The reads by
-- the servicer keep it (a condition on organization_id proves the predicate); the text-key reads never used it.
drop index public.bank_transfer_org_idx;
create index bank_transfer_org_idx on public.bank_transfer (organization_id, status, created_at desc)
  where organization_id is not null;
-- The servicers' text key, its servicer's part spelt coalesce(…, '') (the column is NOT NULL: the same keys and
-- entries): a strict expression of organization_id would prove that predicate too — the key reads would then find
-- bank_transfer_org_idx whole beside their own index (measured: under 7f-1 H1's forgotten statistics, with a probe of a
-- key index priced at 1,000 pages, each private.servicer_flight call read the whole of it by a bitmap, 2,469 entries),
-- where the coalesce proves nothing of the column. private.servicer_flight_minor and private.servicer_flight read it
-- by that expression (below).
drop index public.bank_transfer_servicer_flight_key_idx;
create index bank_transfer_servicer_flight_key_idx
  on public.bank_transfer ((coalesce(organization_id::text, '') || '/' || kind || '/' || currency || '/' || status))
  where (coalesce(organization_id::text, '') || '/' || kind || '/' || currency || '/' || status) is not null;


-- private.servicer_flight_minor, redefined from 20261202090000_close_out_hardening.sql (line 195; same signature and
-- settings — STABLE, SECURITY DEFINER, search_path '', enable_seqscan off —, its grants restated below). M2c-7f-3: by
-- the text key's new spelling (bank_transfer_servicer_flight_key_idx, above). The same rows. Nothing else changes.

create or replace function private.servicer_flight_minor(p_organization_id uuid, p_currency char(3), p_kind text,
                                              p_statuses text[])
returns bigint
language sql
stable
security definer
set search_path = ''
set enable_seqscan = off
as $$
  select coalesce(sum(x.amount_minor), 0)::bigint
  from public.bank_transfer x
  where (coalesce(x.organization_id::text, '') || '/' || x.kind || '/' || x.currency || '/' || x.status)
        = any (array(select p_organization_id::text || '/' || p_kind || '/' || p_currency || '/' || s.status
                     from unnest(p_statuses) s(status)));
$$;


-- private.servicer_flight, redefined from 20261202090000_close_out_hardening.sql (line 220; same signature and settings
-- — STABLE, SECURITY DEFINER, search_path '', enable_seqscan off —, its grants restated below). M2c-7f-3: by the text
-- key's new spelling, as private.servicer_flight_minor. The same rows. Nothing else changes.

create or replace function private.servicer_flight(p_organization_id uuid, p_currency char(3), p_kind text, p_statuses text[])
returns setof public.bank_transfer
language sql
stable
security definer
set search_path = ''
set enable_seqscan = off
as $$
  select x.*
  from public.bank_transfer x
  where (coalesce(x.organization_id::text, '') || '/' || x.kind || '/' || x.currency || '/' || x.status)
        = any (array(select p_organization_id::text || '/' || p_kind || '/' || p_currency || '/' || s.status
                     from unnest(p_statuses) s(status)));
$$;


------------------------------------------------------------------------------------------
-- 2: the servicer's sweeps and top-ups in flight by its text key
------------------------------------------------------------------------------------------

-- public.transfer_file_download, redefined from 20261129090000_top_ups.sql (line 1250; same signature and settings —
-- SECURITY DEFINER, search_path '', lock_timeout, enable_seqscan off —, its grants restated below). M2c-7f-3 (item 2):
-- the file's sweep is weighed against the share less the servicer's other sweeps in flight of the currency, summed by
-- private.servicer_flight_minor (its text key) less the file's sweep's own amount when it is one of them (read by its
-- key, fenced, checked on the row: as private.transfer_line_supersedes) — by `organization_id` and constants the sum
-- read every transfer of the servicer in flight by bank_transfer_org_idx under the reads test's plant (559 rows for 3
-- sweeps). The same sum (one statement, one snapshot; under the remit lock). Nothing else changes.

create or replace function public.transfer_file_download(p_file_id uuid, p_sha256 text,
                                                         p_acknowledged boolean default false)
returns jsonb
language plpgsql
security definer
set search_path = ''
set lock_timeout = '5s'
set enable_seqscan = off
as $$
declare
  f public.transfer_file;
  v_n integer;
  v_first text;
  v_now timestamptz;
  v_earliest date;
  v_blocked jsonb;
  v_cash jsonb;
  v_refused text;
  v_sweep_id uuid;
  v_sweep_minor bigint;
  v_share bigint;
  v_own boolean;
  v_run uuid;
begin
  select * into f from public.transfer_file where id = p_file_id;
  if not found or not private.has_role(f.organization_id, array['admin', 'ops_manager']) then
    raise exception 'not allowed' using errcode = 'insufficient_privilege';
  end if;
  -- the generation's locks (the account row, the allocation then remit locks), the file's runs first (ADR-0014 order)
  perform private.transfer_file_lock_runs(f.id);
  perform 1 from public.bank_account x where x.id = f.debtor_bank_account_id for share;
  perform private.remittance_command_locks(f.organization_id, true);
  select * into f from public.transfer_file where id = p_file_id for update;
  -- M2c-7e-1 (plan §7.2): an own-account file (its debtor the servicer's own account: only top-ups)
  v_own := exists (select 1 from public.bank_account b where b.id = f.debtor_bank_account_id and b.purpose = 'own');
  if f.status = 'pending' then
    raise exception 'transfer file refused: not_ready' using errcode = 'check_violation';
  end if;
  if f.status not in ('generated', 'downloaded', 'sent') then
    raise exception 'transfer file refused: not_downloadable' using errcode = 'check_violation';
  end if;
  if p_sha256 is distinct from f.file_sha256 then
    raise exception 'transfer file refused: hash_mismatch' using errcode = 'check_violation';
  end if;
  if f.status = 'generated' then
    v_now := clock_timestamp();
    v_earliest := private.transfer_earliest_execution_date(f.debtor_bank_account_id, v_now);
    select coalesce(jsonb_agg(jsonb_build_object('transfer_id', x.id, 'kind', x.kind, 'end_to_end_id', x.end_to_end_id,
                                                 'amount_minor', x.amount_minor::text, 'reason', x.hold)
                              order by x.seq), '[]')
    into v_blocked
    from (select i.seq, t.id, t.kind, t.end_to_end_id, t.amount_minor,
                 private.transfer_hold_reason(t.id, (v_now at time zone 'Europe/Paris')::date, i.execution_date,
                                              f.late_reason) as hold
          from public.transfer_file_item i
          cross join lateral (select t.id, t.kind, t.end_to_end_id, t.amount_minor from public.bank_transfer t
                              where t.id = i.transfer_id offset 0) t
          where i.file_id = f.id and t.kind in ('payout', 'refund', 'sweep')) x
    where x.hold is not null;
    -- M2c-7e-1 (plan §7.2): an own-account file skips the cash re-check (the own account's statements are not imported,
    -- design R12) and its sweep's (it holds none); a top-up of it cancelled or booked since the generation blocks it
    if not v_own then
      v_cash := private.transfer_cash_position(f.debtor_bank_account_id);
      if v_cash is null or (v_cash ->> 'available_minor')::bigint < f.ctrl_sum_minor then
        v_blocked := v_blocked || jsonb_build_array(jsonb_build_object(
          'transfer_id', null, 'reason', case when v_cash is null then 'no_closing_balance' else 'cash_not_covered' end,
          'available_minor', v_cash ->> 'available_minor', 'needed_minor', f.ctrl_sum_minor::text));
      end if;
    else
      -- (review round 1, MONEY-BANK-2) or still in it whose credit (its TOP id) is on a statement of the account it
      -- credits, not booked yet (imported before the funds pass, or the line in review): the bank executed it
      v_blocked := v_blocked || coalesce((
        select jsonb_agg(jsonb_build_object('transfer_id', t.id, 'kind', t.kind, 'end_to_end_id', t.end_to_end_id,
                                            'amount_minor', t.amount_minor::text,
                                            'reason', case t.status when 'cancelled' then 'transfer_cancelled'
                                                                    when 'booked' then 'top_up_booked'
                                                                    else 'top_up_credited' end)
                         order by i.seq)
        from public.transfer_file_item i
        cross join lateral (select t.id, t.kind, t.end_to_end_id, t.amount_minor, t.status from public.bank_transfer t
                            where t.id = i.transfer_id offset 0) t
        where i.file_id = f.id
          and (t.status in ('cancelled', 'booked')
               or (t.status = 'in_file' and private.top_up_credit_seen(t.id)))), '[]');
    end if;
    -- M2c-6b-2a (plan §2.4; critic CSO-2, F10, CSO-10): the file's sweep against the servicer's share now — read under
    -- the remit lock held above (every writer of 4679 holds it), by generate_transfer_file's own formula: −Σ 4679 of the
    -- servicer and currency, less the other sweeps ordered or in a file. A cover, a fee or an advance booked since the
    -- generation may have lowered it: such a file is not served (its sweep is cancelled and recomputed by the next file,
    -- its payouts ordered again)
    select t.id, t.amount_minor into v_sweep_id, v_sweep_minor
    from public.transfer_file_item i
    cross join lateral (select t.id, t.kind, t.status, t.amount_minor, t.transfer_file_id from public.bank_transfer t
                        where t.id = i.transfer_id offset 0) t
    where i.file_id = f.id and t.kind = 'sweep' and t.status = 'in_file' and t.transfer_file_id = f.id and not v_own;
    if v_sweep_id is not null then
      select -coalesce(sum(lp.amount_minor), 0) into v_share
      from public.ledger_account la join public.ledger_posting lp on lp.ledger_account_id = la.id
      where la.organization_id = f.organization_id and la.book = 'due_to_servicer' and la.currency = f.currency;
      -- (M2c-7f-3) the others: all of them, by the servicer's text key, less this one when it is one of them
      v_share := v_share - (private.servicer_flight_minor(f.organization_id, f.currency, 'sweep',
                                                          array['ordered', 'in_file'])
                            - coalesce((select x.amount_minor
                                        from (select q.amount_minor, q.organization_id, q.kind, q.currency, q.status
                                              from public.bank_transfer q where q.id = v_sweep_id offset 0) x
                                        where x.organization_id = f.organization_id and x.kind = 'sweep'
                                          and x.currency = f.currency and x.status in ('ordered', 'in_file')), 0));
      if v_sweep_minor > v_share then
        v_blocked := v_blocked || jsonb_build_array(jsonb_build_object(
          'transfer_id', v_sweep_id, 'kind', 'sweep', 'reason', 'sweep_exceeds_share',
          'sweep_minor', v_sweep_minor::text, 'share_minor', v_share::text));
      end if;
    end if;
    v_refused := case when f.first_execution_date < v_earliest then 'file_stale'
                      when jsonb_array_length(v_blocked) > 0 then 'file_blocked' end;
    if v_refused is not null then
      -- (M2c-7e-1: an own-account file by private.top_up_file_close — only top-ups, its reads keyed)
      if v_own then
        perform private.top_up_file_close(f.id,
          case v_refused when 'file_stale' then 'Date d''exécution dépassée avant le téléchargement : fichier à régénérer'
                         else 'Contrôles changés depuis la génération : fichier à régénérer' end, null);
      else
        perform private.transfer_file_release(f.id, 'superseded',
          case v_refused when 'file_stale' then 'Date d''exécution dépassée avant le téléchargement : fichier à régénérer'
                         else 'Contrôles changés depuis la génération : fichier à régénérer' end, null, null);
      end if;
      return jsonb_build_object('file_id', f.id, 'number', f.number, 'refused', v_refused, 'status', 'superseded',
                                'first_execution_date', f.first_execution_date,
                                'earliest_execution_date', v_earliest, 'blocked', v_blocked, 'cash', v_cash);
    end if;
  elsif exists (select 1 from public.transfer_file_item i
                cross join lateral (select t.status from public.bank_transfer t where t.id = i.transfer_id offset 0) t
                where i.file_id = f.id and t.status = 'cancelled') then
    raise exception 'transfer file refused: holds_cancelled_transfer' using errcode = 'check_violation',
      hint = 'Un virement de ce fichier a été annulé depuis son téléchargement : ne le déposez plus.';
  elsif exists (select 1 from public.transfer_file_item i
                cross join lateral (select t.id, t.kind, t.status, t.transfer_file_id from public.bank_transfer t
                                    where t.id = i.transfer_id offset 0) t
                where i.file_id = f.id and t.status = 'in_file' and t.transfer_file_id = f.id
                  and ((t.kind in ('payout', 'refund')
                        and (private.transfer_debited_before(t.id)
                             or private.transfer_sibling_debited_late(t.id) is not null))
                       or (t.kind = 'sweep' and private.sweep_after_debited_cancelled(t.id)))) then
    raise exception 'transfer file refused: holds_debited_transfer' using errcode = 'check_violation',
      detail = (select jsonb_agg(jsonb_build_object('transfer_id', x.id, 'kind', x.kind, 'reason', x.reason)
                                 order by x.seq)
                from (select i.seq, t.id, t.kind,
                             case when t.kind = 'sweep' then
                                    case when private.sweep_after_debited_cancelled(t.id)
                                         then 'cancelled_sweep_debited' end
                                  when private.transfer_debited_before(t.id) then 'already_debited'
                                  else private.transfer_sibling_debited_late(t.id) end as reason
                      from public.transfer_file_item i
                      cross join lateral (select t.id, t.kind, t.status, t.transfer_file_id from public.bank_transfer t
                                          where t.id = i.transfer_id offset 0) t
                      where i.file_id = f.id and t.status = 'in_file' and t.transfer_file_id = f.id
                        and t.kind in ('payout', 'refund', 'sweep')) x
                where x.reason is not null)::text,
      hint = 'Un virement de ce fichier a peut-être déjà quitté le compte (débité sous la référence du virement qu''il remplace, dans une ligne groupée de son lot ou sans référence), ou un virement annulé du même client ou du même paiement a été débité en retard, ou la quote-part du cabinet de ce fichier a déjà été virée par une quote-part annulée exécutée en retard : ne déposez pas ce fichier ; s''il l''a été, demandez à la banque de ne pas l''exécuter.';
  -- review round 6 (round 5's verifier, p_redl): the bank executed the file, in full or in part — a debit of one of its
  -- PmtInfIds or its transfers' end-to-end ids, or a return (private.transfer_file_executed), or one of its payouts,
  -- refunds or sweeps shows its own debit (private.transfer_debit_seen: its id, or a batch line of its PmtInf) —:
  -- uploaded again, it would pay it all a second time. Whatever the switch; acknowledged or not. Review round 7 (N5):
  -- also when one of them is booked or returned already — a refund booked by a line with no reference (a CSV feed)
  -- leaves no debit of the file to read, yet it left the account.
  elsif private.transfer_file_executed(f.id)
        or exists (select 1 from public.transfer_file_item i
                   cross join lateral (select t.id, t.kind, t.status, t.transfer_file_id from public.bank_transfer t
                                       where t.id = i.transfer_id offset 0) t
                   where i.file_id = f.id and t.kind in ('payout', 'refund', 'sweep') and t.transfer_file_id = f.id
                     and (t.status in ('booked', 'returned') or private.transfer_debit_seen(t.id)))
        -- M2c-7e-1 (plan §7.2): an own-account file one of whose top-ups is booked or whose credit (its TOP id) is on a
        -- statement of the account it credits
        or (v_own and exists (select 1 from public.transfer_file_item i
                              cross join lateral (select t.id, t.kind, t.status, t.transfer_file_id
                                                  from public.bank_transfer t where t.id = i.transfer_id offset 0) t
                              where i.file_id = f.id and t.kind = 'top_up' and t.transfer_file_id = f.id
                                and (t.status = 'booked' or private.top_up_credit_seen(t.id)))) then
    raise exception 'transfer file refused: file_executed' using errcode = 'check_violation',
      hint = 'La banque a déjà exécuté ce fichier, en tout ou partie : ne le déposez plus.';
  end if;
  if f.download_count > 0 and not coalesce(p_acknowledged, false) then
    select coalesce(u.display_name, u.email, 'un utilisateur') into v_first from public.app_user u
    where u.id = f.first_downloaded_by;
    raise exception 'transfer file refused: already_downloaded' using errcode = 'check_violation',
      detail = jsonb_build_object('by', v_first, 'at', f.first_downloaded_at)::text;
  end if;
  v_n := f.download_count + 1;
  insert into public.transfer_file_download (file_id, organization_id, n, downloaded_by, warning_acknowledged, sha256)
  values (f.id, f.organization_id, v_n, auth.uid(), f.download_count > 0, p_sha256);
  update public.transfer_file set download_count = v_n,
    first_downloaded_by = coalesce(first_downloaded_by, auth.uid()),
    first_downloaded_at = coalesce(first_downloaded_at, clock_timestamp()),
    status = case when status = 'generated' then 'downloaded' else status end, version = version + 1
  where id = f.id;
  -- (M2c-7e-1: the file's transfers by their keys, then each run by its key — the join read every transfer with a
  -- run, and every pending run, under stale statistics: test_top_up_reads_integration.py. Review round 2: through the
  -- file's items, each one's transfer by its key, its file checked on the row — `transfer_file_id = f.id` may be served
  -- from bank_transfer_filed_amount_idx, every filed transfer read: private.top_up_file_close's note)
  for v_run in select distinct t.run_id
               from (select q.transfer_id from public.transfer_file_item q where q.file_id = f.id offset 0) i
               cross join lateral (select q.run_id, q.status, q.transfer_file_id from public.bank_transfer q
                                   where q.id = i.transfer_id offset 0) t
               where t.status = 'in_file' and t.transfer_file_id = f.id and t.run_id is not null loop
    update public.remittance_run set status = 'sent', version = version + 1 where id = v_run and status = 'approved';
  end loop;
  return jsonb_build_object('file_id', f.id, 'number', f.number, 'download', v_n, 'status',
                            case when f.status = 'generated' then 'downloaded' else f.status end,
                            'storage_path', f.storage_path, 'file_name', f.number || '.xml');
end;
$$;


-- public.generate_transfer_file, redefined from 20261118090000_switch_on_prerequisites.sql (line 2103; same signature
-- and settings — SECURITY DEFINER, search_path '', lock_timeout —, its grants restated below). M2c-7f-3 (item 2): the
-- sweeps already ordered or in a file, which the new sweep's share is lowered by, summed by
-- private.servicer_flight_minor (the servicer's text key; 558 rows for 3 sweeps under the reads test's plant before).
-- The same sum. Nothing else changes.

create or replace function public.generate_transfer_file(p_idempotency_key text, p_bank_account_id uuid,
                                                         p_late_reason text default null)
returns jsonb
language plpgsql
security definer
set search_path = ''
set lock_timeout = '5s'
as $$
declare
  b public.bank_account;
  v_late text := nullif(btrim(coalesce(p_late_reason, '')), '');
  v_request jsonb := jsonb_build_object('bank_account_id', p_bank_account_id,
                                        'late_reason', nullif(btrim(coalesce(p_late_reason, '')), ''));
  v_result jsonb;
  v_now timestamptz;
  v_today date;
  v_earliest date;
  v_file uuid := gen_random_uuid();
  v_token uuid := gen_random_uuid();
  v_number text;
  v_name text;
  v_superseded uuid[];
  v_sum bigint;
  v_n integer;
  v_cash jsonb;
  v_available bigint;
  v_own public.bank_account;
  v_owed_servicer bigint;
  v_sweeps bigint;
  v_sweep bigint := 0;
  v_sweep_left bigint := 0;
  v_sweep_id uuid;
  v_sweep_hold text;
  v_e2e text;
  v_offset integer;
  v_held jsonb;
begin
  select * into b from public.bank_account where id = p_bank_account_id;
  if not found or not private.has_role(b.organization_id, array['admin', 'ops_manager']) then
    raise exception 'not allowed' using errcode = 'insufficient_privilege';
  end if;
  v_result := private.command_replay('generate_transfer_file', p_idempotency_key, v_request);
  if v_result is not null then
    return v_result;
  end if;
  if length(v_late) > 2000 then
    raise exception 'transfer file refused: late_reason_too_long' using errcode = 'check_violation';
  end if;
  -- top-up files from the own account are M2c-7's (design §21); a paying account is an active dedicated one in EUR
  if b.purpose <> 'client_funds' or b.status <> 'active' then
    raise exception 'transfer file refused: not_a_paying_account' using errcode = 'check_violation';
  end if;
  if b.currency <> 'EUR' then
    raise exception 'transfer file refused: not_eur' using errcode = 'check_violation';
  end if;
  -- lock order: the account row, the allocation lock, the remit lock, then files and transfers
  perform 1 from public.bank_account x where x.id = b.id for share;
  perform private.remittance_command_locks(b.organization_id, true);
  v_now := clock_timestamp();
  v_today := (v_now at time zone 'Europe/Paris')::date;
  v_earliest := private.transfer_earliest_execution_date(b.id, v_now);

  -- one live file per account: a file not downloaded yet is replaced by this one (its transfers come in it again)
  select coalesce(array_agg(f.id order by f.id), '{}') into v_superseded from public.transfer_file f
  where f.debtor_bank_account_id = b.id and f.status in ('pending', 'generated');
  perform private.transfer_file_release(x, 'superseded', 'Remplacé par un nouveau fichier', null, v_file)
  from unnest(v_superseded) x;

  -- the candidates: the account's ordered payouts and refunds, locked; each one's date and why it is held, if it is
  perform 1 from public.bank_transfer t
  where t.debtor_bank_account_id = b.id and t.status = 'ordered' and t.kind in ('payout', 'refund')
  order by t.id for update;
  drop table if exists pg_temp._tf;
  create temp table _tf on commit drop as
  select t.id, t.kind, t.amount_minor, t.run_id, t.created_at, t.end_to_end_id,
         greatest(t.requested_execution_date, v_earliest) as execution_date,
         private.transfer_hold_reason(t.id, v_today, greatest(t.requested_execution_date, v_earliest), v_late) as hold
  from public.bank_transfer t
  where t.debtor_bank_account_id = b.id and t.status = 'ordered' and t.kind in ('payout', 'refund');
  select coalesce(sum(x.amount_minor), 0), count(*) into v_sum, v_n from pg_temp._tf x where x.hold is null;
  select coalesce(jsonb_agg(jsonb_build_object('transfer_id', x.id, 'kind', x.kind, 'end_to_end_id', x.end_to_end_id,
                                               'amount_minor', x.amount_minor::text, 'reason', x.hold)
                            order by x.created_at, x.id), '[]')
  into v_held from pg_temp._tf x where x.hold is not null;

  -- the sweep (§11, §13 #8; founder #9): the servicer's share settled on the account, less the sweeps already ordered
  -- or in a file, to its own account; read under the remit lock (every writer of 4679 holds it)
  select a.* into v_own from public.servicer_billing_settings s
  join public.bank_account a on a.id = s.own_bank_account_id
  where s.organization_id = b.organization_id and a.purpose = 'own' and a.status = 'active' and a.currency = b.currency;
  if v_own.id is not null then
    select coalesce(sum(lp.amount_minor), 0) into v_owed_servicer
    from public.ledger_account la join public.ledger_posting lp on lp.ledger_account_id = la.id
    where la.organization_id = b.organization_id and la.book = 'due_to_servicer' and la.currency = b.currency;
    -- (M2c-7f-3) by the servicer's text key
    v_sweeps := private.servicer_flight_minor(b.organization_id, b.currency, 'sweep', array['ordered', 'in_file']);
    v_sweep := greatest(0, -v_owed_servicer - v_sweeps);
    -- review round 2 (D4): a cancelled sweep left the account all the same (its debit seen, no return): none again
    -- M2c-6b-3a (A′): of any dedicated account of the servicer in the currency, whatever its status since
    if v_sweep > 0 and exists (select 1 from public.bank_account a
                               cross join lateral private.debited_cancelled_sweeps(a.id) s
                               where a.organization_id = b.organization_id and a.purpose = 'client_funds'
                                 and a.currency = b.currency) then
      v_sweep := 0;
      v_sweep_hold := 'cancelled_sweep_debited';
    end if;
  end if;

  -- the cash check (ops critique #5): what the account can still pay covers the file; the servicer's sweep goes first
  -- when it does not (clients are paid first, founder #9)
  v_cash := private.transfer_cash_position(b.id);
  if v_cash is null then
    raise exception 'transfer file refused: no_closing_balance' using errcode = 'check_violation',
      hint = 'Importez un relevé du compte avec son solde de clôture.';
  end if;
  v_available := (v_cash ->> 'available_minor')::bigint;
  if v_available < v_sum + v_sweep then
    v_sweep_left := v_sweep;
    v_sweep := 0;
  end if;
  if v_available < v_sum then
    raise exception 'transfer file refused: cash_not_covered' using errcode = 'check_violation',
      detail = jsonb_build_object('available_minor', v_available::text, 'needed_minor', v_sum::text,
                                  'cash', v_cash)::text;
  end if;
  if v_n = 0 and v_sweep = 0 then
    raise exception 'transfer file refused: nothing_to_file' using errcode = 'check_violation',
      detail = jsonb_build_object('held', v_held, 'sweep_hold', v_sweep_hold)::text;
  end if;

  select legal_name into v_name from public.organization where id = b.organization_id;
  v_number := private.transfer_file_number(v_today, nextval('private.transfer_file_number_seq'));
  if v_sweep > 0 then
    v_e2e := 'SWP' || upper(substr(md5(gen_random_uuid()::text), 1, 12));
    insert into public.bank_transfer (organization_id, kind, debtor_bank_account_id, creditor_bank_account_id, currency,
                                      amount_minor, payee_name, payee_iban, payee_bic, end_to_end_id, remittance_info,
                                      requested_execution_date, ordered_by, created_at)
    values (b.organization_id, 'sweep', b.id, v_own.id, b.currency, v_sweep, left(btrim(v_name), 70), v_own.iban,
            v_own.bic, v_e2e, 'VIREMENT AU COMPTE PROPRE ' || v_number, v_earliest, auth.uid(), v_now)
    returning id into v_sweep_id;
    insert into pg_temp._tf (id, kind, amount_minor, run_id, created_at, end_to_end_id, execution_date, hold)
    values (v_sweep_id, 'sweep', v_sweep, null, clock_timestamp(), v_e2e, v_earliest, null);
  end if;

  -- CreDtTm frozen now, Paris time with its offset
  v_offset := (extract(epoch from (v_now at time zone 'Europe/Paris') - (v_now at time zone 'UTC')) / 60)::integer;
  insert into public.transfer_file (id, organization_id, debtor_bank_account_id, currency, number, msg_id, pain_version,
                                    created_at_iso, initiating_party, debtor_name, debtor_iban, debtor_bic, nb_of_txs,
                                    ctrl_sum_minor, first_execution_date, last_execution_date, late_reason, cash_check,
                                    held, job_token, created_by)
  select v_file, b.organization_id, b.id, b.currency, v_number, v_number, b.pain_version,
         to_char(v_now at time zone 'Europe/Paris', 'YYYY-MM-DD"T"HH24:MI:SS')
           || case when v_offset < 0 then '-' else '+' end
           || lpad((abs(v_offset) / 60)::text, 2, '0') || ':' || lpad((abs(v_offset) % 60)::text, 2, '0'),
         v_name, v_name, b.iban, b.bic, count(*), sum(x.amount_minor), min(x.execution_date), max(x.execution_date),
         case when bool_or(x.kind = 'payout' and x.execution_date > r.earliest_latest_execution_date) then v_late end,
         v_cash || jsonb_build_object('ctrl_sum_minor', sum(x.amount_minor)::text,
                                      'sweep_left_minor', v_sweep_left::text, 'sweep_hold', v_sweep_hold),
         v_held, v_token, auth.uid()
  from pg_temp._tf x left join public.remittance_run r on r.id = x.run_id
  where x.hold is null;
  -- one PmtInf per kind and execution date — the payouts, then the refunds, then the sweep (M2c-6b-1, plan §2.1: a
  -- batch line is then one kind) — transactions in order
  insert into public.transfer_file_item (file_id, seq, transfer_id, organization_id, pmt_inf_id, execution_date, late)
  select v_file, row_number() over (order by g.grp, x.execution_date, x.created_at, x.id), x.id, b.organization_id,
         v_number || '-' || dense_rank() over (order by g.grp, x.execution_date), x.execution_date,
         coalesce(x.kind = 'payout' and x.execution_date > r.earliest_latest_execution_date, false)
  from pg_temp._tf x
  cross join lateral (select case x.kind when 'payout' then 1 when 'refund' then 2 else 3 end as grp) g
  left join public.remittance_run r on r.id = x.run_id
  where x.hold is null;
  update public.bank_transfer t set status = 'in_file', transfer_file_id = v_file
  from pg_temp._tf x where x.id = t.id and x.hold is null;
  perform pgmq.send('remittances', jsonb_build_object('type', 'transfer_file', 'file_id', v_file, 'token', v_token));

  v_result := jsonb_build_object('file_id', v_file, 'number', v_number, 'status', 'pending',
                                 'nb_of_txs', v_n + (v_sweep > 0)::integer, 'ctrl_sum_minor', (v_sum + v_sweep)::text,
                                 'sweep_minor', v_sweep::text, 'sweep_left_minor', v_sweep_left::text,
                                 'sweep_hold', v_sweep_hold,
                                 'first_execution_date', (select min(execution_date) from pg_temp._tf where hold is null),
                                 'held', v_held, 'superseded', to_jsonb(v_superseded));
  perform private.command_record('generate_transfer_file', p_idempotency_key, v_request, v_result);
  return v_result;
end;
$$;


-- public.link_debit, redefined from 20261129090000_top_ups.sql (line 1889; same signature and settings — SECURITY
-- DEFINER, search_path '', lock_timeout —, its grants restated below). M2c-7f-3 (item 2): « Comptabiliser comme
-- approvisionnement »'s top-up, the one the credit's TOP id names, by that end-to-end id alone in a fence
-- (bank_transfer_end_to_end_id_key: unique), its servicer, kind and status checked on the row — by those constants the
-- read took the servicer's whole set in flight (277 rows under the reads test's plant). The same row. Nothing else
-- changes.

create or replace function public.link_debit(p_idempotency_key text, p_bank_transaction_id uuid, p_kind text,
                                             p_payment_id uuid, p_refund_request_id uuid, p_expected_left_minor text,
                                             p_reason text)
returns jsonb
language plpgsql
security definer
set search_path = ''
set lock_timeout = '2s'
as $$
declare
  t public.bank_transaction;
  v_reason text := btrim(coalesce(p_reason, ''));
  v_request jsonb;
  v_result jsonb;
  v_out jsonb;
  v_left bigint;
  v_transfer uuid;
  v_guard text;
begin
  select * into t from public.bank_transaction where id = p_bank_transaction_id;
  if not found or not private.has_role(t.organization_id, array['admin', 'ops_manager']) then
    raise exception 'not allowed' using errcode = 'insufficient_privilege';
  end if;
  v_request := jsonb_build_object('bank_transaction_id', p_bank_transaction_id, 'kind', p_kind, 'payment_id', p_payment_id,
                                  'refund_request_id', p_refund_request_id, 'expected_left_minor', p_expected_left_minor,
                                  'reason', v_reason);
  v_result := private.command_replay('link_debit', p_idempotency_key, v_request);
  if v_result is not null then
    return v_result;
  end if;
  if v_reason = '' or length(v_reason) > 2000 then
    raise exception 'a reason is required' using errcode = 'check_violation';
  end if;
  if p_kind is null or p_kind not in ('return', 'refund', 'refund_returned', 'explained', 'fee', 'own_credit', 'loss') then
    raise exception 'debit link refused: bad_request' using errcode = 'check_violation';
  end if;
  if (p_kind in ('return', 'loss')) <> (p_expected_left_minor is not null)
     or (p_expected_left_minor is not null and p_expected_left_minor !~ '^[0-9]{1,16}$')
     or (p_kind in ('return', 'loss')) <> (p_payment_id is not null)
     or (p_kind in ('refund', 'refund_returned')) <> (p_refund_request_id is not null) then
    raise exception 'debit link refused: bad_request' using errcode = 'check_violation';
  end if;
  -- M2c-6b-2c (plan §4.1): never a fee, an explanation or another refund on a line the screen books as ours
  v_guard := private.link_debit_guard(t.id, p_kind, p_refund_request_id);
  if v_guard is not null then
    raise exception 'debit link refused: %', v_guard using errcode = 'check_violation';
  end if;

  if p_kind in ('return', 'refund', 'refund_returned', 'explained') then
    perform private.debit_link_begin();
    insert into pg_temp._debit_link (ord, bank_transaction_id, kind, payment_id, refund_request_id, method, decided_by,
                                     reason, expected_left_minor)
    values (1, t.id, p_kind, p_payment_id, p_refund_request_id, 'ops', auth.uid(), v_reason,
            p_expected_left_minor::bigint);
    v_out := private.post_debit_links(t.organization_id, true);
  elsif p_kind = 'loss' then
    v_left := p_expected_left_minor::bigint;
    if v_left >= t.amount_minor then
      raise exception 'debit link refused: not_a_loss' using errcode = 'check_violation';
    end if;
    v_out := '{}';
    if v_left > 0 then
      -- the payment's return of what is left of it (the M2b path: its allocations reversed at the return date)
      perform private.debit_link_begin();
      insert into pg_temp._debit_link (ord, bank_transaction_id, kind, payment_id, method, decided_by, reason,
                                       expected_left_minor, amount_minor)
      values (1, t.id, 'return', p_payment_id, 'ops', auth.uid(), v_reason, v_left, v_left);
      v_out := private.post_debit_links(t.organization_id, true);
    elsif not exists (select 1 from private.payment_positions(array[p_payment_id]) x
                      join public.payment p on p.id = x.payment_id
                      where p.organization_id = t.organization_id and p.bank_account_id = t.bank_account_id
                        and x.amount_minor - x.returned_minor = 0) then
      -- nothing is left of the payment (as the page showed): the whole line is the servicer's loss
      raise exception 'debit link refused: payment_changed' using errcode = 'check_violation';
    end if;
    perform private.bank_booking_begin();
    insert into pg_temp._bank_booking (ord, bank_transaction_id, kind, amount_minor, method, decided_by, reason)
    values (1, t.id, 'loss', t.amount_minor - v_left, 'ops', auth.uid(), v_reason);
    v_out := v_out || jsonb_build_object('booking', private.post_bank_bookings(t.organization_id, true));
  else
    -- a credit carrying the TOP id of a pending top-up is that top-up — M2c-7e-1 ([critic] M7-MONEY-4): ordered, or in
    -- a file (the re-check books it only in_file of an own-account file of the servicer, private.top_up_in_own_file)
    if p_kind = 'own_credit' then
      -- (M2c-7f-3) by the end-to-end id alone (unique), the rest on the row
      select x.id into v_transfer
      from (select q.id, q.organization_id, q.kind, q.status from public.bank_transfer q
            where q.end_to_end_id = t.end_to_end_id offset 0) x
      where x.organization_id = t.organization_id and x.kind = 'top_up' and x.status in ('ordered', 'in_file');
    end if;
    perform private.bank_booking_begin();
    insert into pg_temp._bank_booking (ord, bank_transaction_id, kind, transfer_id, method, decided_by, reason)
    values (1, t.id, case p_kind when 'fee' then 'fee' else 'top_up' end, v_transfer, 'ops', auth.uid(), v_reason);
    v_out := jsonb_build_object('booking', private.post_bank_bookings(t.organization_id, true));
  end if;
  v_result := jsonb_build_object('bank_transaction_id', t.id, 'kind', p_kind, 'result', v_out);
  perform private.command_record('link_debit', p_idempotency_key, v_request, v_result);
  return v_result;
end;
$$;


-- public.transfer_overview, redefined from 20261118090000_switch_on_prerequisites.sql (line 2001; same signature and
-- settings — STABLE, SECURITY DEFINER, search_path '', enable_seqscan off —, its grants restated below). M2c-7f-3
-- (item 2): the sweep preview's sweeps in flight summed by private.servicer_flight_minor (the servicer's text key; 558
-- rows for 3 sweeps under the reads test's plant before); and each account's ordered payouts and refunds (`todo`) read
-- by the account's key, a probe per account: joined, under the same plant after other plants a generic plan read
-- bank_transfer_debtor_idx by its second column alone (status = 'ordered': every servicer's ordered transfers, 1,294
-- rows) and filtered the account. The same rows and sums. Nothing else changes.

create or replace function public.transfer_overview()
returns jsonb
language plpgsql
stable
security definer
set search_path = ''
set enable_seqscan = off
as $$
declare
  v_org uuid := (private.money_staff_org_ids())[1];
  v_today date := private.paris_today();
  v_accounts jsonb;
  v_checks jsonb;
  v_own jsonb;
  v_sweep bigint := 0;
  v_owed_servicer bigint;
  v_sweeps bigint;
begin
  if v_org is null then
    raise exception 'not allowed' using errcode = 'insufficient_privilege';
  end if;
  select jsonb_build_object('id', a.id, 'label', a.label, 'iban_last4', right(a.iban, 4)) into v_own
  from public.servicer_billing_settings s join public.bank_account a on a.id = s.own_bank_account_id
  where s.organization_id = v_org and a.status = 'active';
  if v_own is not null then
    select coalesce(sum(lp.amount_minor), 0) into v_owed_servicer
    from public.ledger_account la join public.ledger_posting lp on lp.ledger_account_id = la.id
    where la.organization_id = v_org and la.book = 'due_to_servicer' and la.currency = 'EUR';
    -- (M2c-7f-3) by the servicer's text key
    v_sweeps := private.servicer_flight_minor(v_org, 'EUR', 'sweep', array['ordered', 'in_file']);
    v_sweep := greatest(0, -v_owed_servicer - v_sweeps);
  end if;
  with held as materialized (   -- the currencies whose servicer-wide share a cancelled sweep debited late holds
    select distinct a.currency from public.bank_account a
    cross join lateral private.debited_cancelled_sweeps(a.id) s
    where a.organization_id = v_org and a.purpose = 'client_funds'),
  acc as (
    select b.*, private.transfer_earliest_execution_date(b.id) as earliest,
           -- review round 2 (D4): no sweep while a cancelled one of the account left it all the same
           case when exists (select 1 from held h where h.currency = b.currency) then 'cancelled_sweep_debited' end
             as sweep_hold
    from public.bank_account b
    where b.organization_id = v_org and b.purpose = 'client_funds' and b.status = 'active'),
  todo as materialized (
    select t.id, t.debtor_bank_account_id, t.amount_minor, t.created_at,
           private.transfer_hold_reason(t.id, v_today, greatest(t.requested_execution_date, a.earliest), null) as hold,
           greatest(t.requested_execution_date, a.earliest) as execution_date
    -- (M2c-7f-3) each account's ordered transfers by its key, a probe per account (joined, a generic plan read
    -- bank_transfer_debtor_idx by its status column alone, every servicer's ordered transfers, the account a filter)
    from acc a
    cross join lateral (select q.id, q.debtor_bank_account_id, q.amount_minor, q.created_at, q.requested_execution_date
                        from public.bank_transfer q
                        where q.debtor_bank_account_id = a.id and q.status = 'ordered'
                          and q.kind in ('payout', 'refund')
                        offset 0) t)
  select coalesce(jsonb_agg(jsonb_build_object(
           'bank_account_id', a.id, 'label', a.label, 'iban_last4', right(a.iban, 4), 'bic', a.bic,
           'currency', a.currency, 'pain_version', a.pain_version, 'earliest_execution_date', a.earliest,
           'cash', private.transfer_cash_position(a.id),
           'sweep_preview_minor', case when a.currency = 'EUR' and a.sweep_hold is null then v_sweep else 0 end::text,
           'sweep_hold', case when v_sweep > 0 then a.sweep_hold end,
           'to_file_count', (select count(*) from todo x where x.debtor_bank_account_id = a.id),
           'eligible_count', (select count(*) from todo x where x.debtor_bank_account_id = a.id
                                and (x.hold is null or x.hold = 'late_reason_required')),
           'eligible_total_minor', (select coalesce(sum(x.amount_minor), 0) from todo x
                                    where x.debtor_bank_account_id = a.id
                                      and (x.hold is null or x.hold = 'late_reason_required'))::text,
           'late_count', (select count(*) from todo x where x.debtor_bank_account_id = a.id
                            and x.hold = 'late_reason_required'),
           'to_file', (select coalesce(jsonb_agg(private.transfer_card(x.id, x.hold)
                                                 || jsonb_build_object('execution_date', x.execution_date)
                                                 order by x.created_at, x.id), '[]')
                       from (select * from todo y where y.debtor_bank_account_id = a.id
                             order by y.created_at, y.id limit 200) x),
           'files', (select coalesce(jsonb_agg(private.transfer_file_card(f) order by f.created_at desc), '[]')
                     from (select * from public.transfer_file y where y.debtor_bank_account_id = a.id
                           order by y.created_at desc limit 20) f))
           order by a.label, a.id), '[]')
  into v_accounts from acc a;
  select coalesce(jsonb_agg(jsonb_build_object(
           'check_id', c.id, 'client_id', c.client_organization_id, 'client_name', o.legal_name,
           'payout_account_id', c.payout_account_id, 'iban_last4', right(pa.iban, 4), 'holder_name', pa.holder_name,
           'result', c.result, 'bank_name', c.bank_name, 'note', c.note, 'recorded_at', c.recorded_at,
           'recorded_by', (select coalesce(u.display_name, u.email) from public.app_user u where u.id = c.recorded_by),
           'recorded_by_me', c.recorded_by = auth.uid(), 'transfer_id', c.transfer_id,
           -- review T5, round 2 (S1): none of who recorded it, or proposed or confirmed that IBAN for the client
           'can_clear', not (auth.uid() = any (private.payee_check_parties(c.id))))
           order by c.recorded_at), '[]')
  into v_checks
  from public.payee_name_check c
  join public.organization o on o.id = c.client_organization_id
  join public.client_payout_account pa on pa.id = c.payout_account_id
  -- review T5 (tests-ui#7), round 2 (S1): a check closes once no current account of the client carries its IBAN (a
  -- replacement with another IBAN confirmed), not when the same IBAN is confirmed again
  where c.organization_id = v_org and c.cleared_at is null and private.payee_check_open(c.payout_account_id);
  return jsonb_build_object('today', v_today, 'accounts', v_accounts, 'own_account', v_own, 'payee_checks', v_checks,
                            'can_admin', private.has_role(v_org, array['admin']),
                            -- review round 5 (fail-closed): whether a downloaded file can be cancelled (off until M2c-6b)
                            'cancellation_after_download', private.switch_on('downloaded_file_cancellation'));
end;
$$;


-- private.run_payment_checks, redefined from 20261202090000_close_out_hardening.sql (line 266; same signature and
-- settings — SECURITY DEFINER, search_path '', enable_seqscan off —, its grants restated below). M2c-7f-3 (item 2):
-- servicer_shortfall's details — the top-ups and the sweeps in flight of the currency — summed by
-- private.servicer_flight_minor (the servicer's text key), as private.top_up_needed sums them: by `organization_id`
-- and constants each sum read every transfer of the servicer in flight by bank_transfer_org_idx, twice per 4679
-- currency under the reads test's plant. The same sums. Nothing else changes.

create or replace function private.run_payment_checks(p_organization_id uuid)
returns jsonb
language plpgsql
security definer
set search_path = ''
set enable_seqscan = off
as $$
declare
  v_run uuid;
  v_today date := private.paris_today();
  v_summary jsonb;
  v_violations integer;
  v_alerts integer;
begin
  if not exists (select 1 from public.organization o where o.id = p_organization_id and o.kind = 'servicer') then
    raise exception 'checks: unknown servicer %', p_organization_id using errcode = '22023';
  end if;
  insert into public.payment_check_run (organization_id) values (p_organization_id) returning id into v_run;
  drop table if exists pg_temp._chk;
  create temp table _chk (code text, severity text, subject_type text, subject_id uuid, currency char(3),
                          amount_minor bigint, count integer, oldest_days integer, details jsonb) on commit drop;

  -- Every check reads the books in ONE statement, so in one snapshot: an entry or a payment committed while the
  -- checks run (a link, a release, an allocation from a PostgREST session) is in every check or in none — never a gap
  -- between the cash read by one check and the payments read by another (review fix: the job runs READ COMMITTED,
  -- where each statement of a function sees the latest commits).
  -- Review round 2 (P3): every check reads the servicer's rows by its key and the rows it needs by theirs, whatever the
  -- statistics (ARCHITECTURE §4): a lateral holding only a key (OFFSET 0: never pulled up, nothing pushed into it) for
  -- each row reached from another, a correlated EXISTS (OFFSET 0: never turned into a hashed anti-join) for each test of
  -- presence. Joined to the servicer's rows by hash, a table was read whole — every servicer's postings, entries, bank
  -- lines and notifications, cold after a scale run's writes (5 to 7.6 s for a servicer of 5,000 refunds). A posting's
  -- account is its entry's servicer's (LG002), and an entry names a payment of its own servicer (LG002): the
  -- servicer's accounts reach every posting of its entries, its payments every entry tagged with a payment. A check
  -- that sums the servicer's ledger by definition (the funds' identities, each client's 4670, the receivables) reads
  -- each of its accounts' postings once, through the accounts.
  insert into pg_temp._chk (code, severity, subject_type, subject_id, currency, amount_minor, count, oldest_days, details)
  with pe as materialized (
    -- Each of the servicer's payments with its entries' postings on the unallocated pool (4710: what it allocated,
    -- forwarded or returned; a payment with none, one row of nulls), from the payment by keys: its entries by its
    -- id, their postings by theirs (those on the servicer's 4710 accounts), the entry each reverses by its id. (As a
    -- join of the payments to their grouped postings, a servicer whose payments the statistics did not know yet was
    -- joined by a nested loop: 5,000 payments × 2,500 groups = 12.5 million rows compared, 7.7 s.)
    select p.id, p.status, p.review_reason, p.account_id, p.amount_minor, p.currency, p.booking_date, p.bank_account_id,
           p.bank_transaction_id, p.updated_at, x.entry_account_id, x.entry_type, x.posted
    from public.payment p
    left join lateral (
      select e.account_id as entry_account_id, coalesce(t.entry_type, e.entry_type) as entry_type, lp.amount_minor as posted
      from (select q.id, q.organization_id, q.account_id, q.entry_type, q.reverses_entry_id from public.ledger_entry q
            where q.payment_id = p.id offset 0) e
      cross join lateral (select q.amount_minor, q.ledger_account_id from public.ledger_posting q
                          where q.entry_id = e.id offset 0) lp
      left join lateral (select q.entry_type from public.ledger_entry q where q.id = e.reverses_entry_id offset 0) t on true
      where e.organization_id = p_organization_id
        and lp.ledger_account_id = any (array(select a.id from public.ledger_account a
                                              where a.organization_id = p_organization_id
                                                and a.book = 'unallocated_payment'))) x on true
    where p.organization_id = p_organization_id
  ),
  pos as materialized (
    -- Every payment's position from its tagged entries (one pass), and its pending refund (by the payment's key).
    select g.id, g.status, g.review_reason, g.account_id, g.amount_minor, g.currency, g.booking_date, g.bank_account_id,
           g.bank_transaction_id, g.updated_at, g.allocated, g.returned,
           (g.amount_minor - g.allocated - g.returned)::bigint as unallocated,
           coalesce(q.pending, 0)::bigint as pending, coalesce(q.n, 0) as pending_n
    from (select c.id, c.status, c.review_reason, c.account_id, c.amount_minor, c.currency, c.booking_date,
                 c.bank_account_id, c.bank_transaction_id, c.updated_at,
                 coalesce(sum(c.posted) filter (where c.entry_type in ('allocation', 'forward')), 0)::bigint as allocated,
                 coalesce(sum(c.posted) filter (where c.entry_type = 'cash_out'), 0)::bigint as returned
          from pe c
          group by c.id, c.status, c.review_reason, c.account_id, c.amount_minor, c.currency, c.booking_date,
                   c.bank_account_id, c.bank_transaction_id, c.updated_at) g
    left join lateral (select sum(q.amount_minor) filter (where q.status = 'requested') as pending,
                              count(*) filter (where q.status = 'requested') as n
                       from (select q.amount_minor, q.status from public.refund_request q
                             where q.payment_id = g.id offset 0) q) q on true
    -- (by the payment's key only — a request's payment is its servicer's, its foreign key: with the servicer or the
    -- status in the lateral, stale statistics chose the index of the requests still requested, led by the servicer,
    -- and read every request of the servicer for each payment, the executed ones' dead versions included until
    -- vacuum: 1.44 million buffers, 2 s, for 5,000 refunds)
  ),
  bal as materialized (
    -- Each of the servicer's accounts of the funds' books (client and servicer money: 5120, 4710, 4670, 4679, the
    -- servicer's own) with what its postings add up to, read by the account's key.
    select la.id, la.book, b.money_of, la.currency, la.client_organization_id, la.bank_account_id, la.portfolio_id,
           s.total
    from public.ledger_account la
    join public.ledger_book b on b.code = la.book
    cross join lateral (select sum(q.amount_minor) as total
                        from (select q.amount_minor from public.ledger_posting q
                              where q.ledger_account_id = la.id offset 0) q) s
    where la.organization_id = p_organization_id
      and la.book = any (array(select k.code from public.ledger_book k where k.money_of in ('client', 'servicer')))
      and s.total is not null
  ),
  recv as materialized (
    -- Each of the servicer's receivable accounts (1100: one per claim item and component): what its postings add up
    -- to, and whether a payment (an allocation or a direct payment's adjustment) or a netting lowered it — each
    -- lowering posting's entry read by its id.
    select la.id, la.claim_item_id, la.component, la.currency, la.portfolio_id, b.balance, b.lowered, b.lowered_item
    from public.ledger_account la
    cross join lateral (
      select sum(q.amount_minor) as balance, coalesce(bool_or(e.lowers), false) as lowered,
             coalesce(bool_or(e.lowers_item), false) as lowered_item
      from (select q.entry_id, q.amount_minor from public.ledger_posting q where q.ledger_account_id = la.id offset 0) q
      left join lateral (
        select x.entry_type in ('allocation', 'netting')
                 or (x.entry_type = 'adjustment' and x.source_type = 'direct_payment') as lowers,
               x.entry_type = 'allocation'
                 or (x.entry_type = 'adjustment' and x.source_type = 'direct_payment') as lowers_item
        from public.ledger_entry x where q.amount_minor < 0 and x.id = q.entry_id offset 0) e on true) b
    where la.organization_id = p_organization_id and la.book = 'debtor_receivable' and b.balance is not null
  ),
  cpb as materialized (
    -- Review round 3 (M5, round 2's P3): each of the servicer's clients' running balances of 4670 (I13, I14), read once
    -- by the servicer's key (client_payable_balance_org_idx; before, twice, every servicer's balances by sequential scan).
    select c.client_organization_id, c.currency, c.balance_minor from private.client_payable_balance c
    where c.organization_id = p_organization_id
  )
  -- I8′: the dedicated-account fund closed per currency (5120 + 4710 + 4670 + 4679 = 0), the servicer's fund closed
  -- per currency (own_fund_identity), and the 4679 / 4689 mirror (fund_mirror, I12), from one pass over the funds.
  select x.code, 'violation'::text, 'servicer'::text, null::uuid, x.currency::char(3), x.total::bigint,
         null::integer, null::integer, x.details
  from (select f.currency, v.code, v.total, v.details
        from (select a.currency,
                     sum(a.total) filter (where a.money_of = 'client') as client_total,
                     sum(a.total) filter (where a.money_of = 'servicer') as servicer_total,
                     sum(a.total) filter (where a.book in ('due_to_servicer', 'due_from_client_funds')) as mirror_total,
                     sum(a.total) filter (where a.book = 'client_money_cash') as cash,
                     sum(a.total) filter (where a.book = 'unallocated_payment') as pool,
                     sum(a.total) filter (where a.book = 'client_payable') as owed,
                     sum(a.total) filter (where a.book = 'due_to_servicer') as servicer_share,
                     sum(a.total) filter (where a.book = 'due_from_client_funds') as servicer_claim
              from bal a where a.portfolio_id is null
              group by a.currency) f
        cross join lateral (values
          ('client_money_identity', coalesce(f.client_total, 0),
           jsonb_build_object('cash_minor', coalesce(f.cash, 0)::text, 'unallocated_minor', coalesce(f.pool, 0)::text,
                              'owed_minor', coalesce(f.owed, 0)::text,
                              'due_to_servicer_minor', coalesce(f.servicer_share, 0)::text)),
          ('own_fund_identity', coalesce(f.servicer_total, 0), '{}'::jsonb),
          ('fund_mirror', coalesce(f.mirror_total, 0),
           jsonb_build_object('due_to_servicer_minor', coalesce(f.servicer_share, 0)::text,
                              'due_from_client_funds_minor', coalesce(f.servicer_claim, 0)::text))
        ) v (code, total, details)) x
  where x.total <> 0

  union all
  -- I13: each client's 4670 never in debit, and its running balance = its postings (the commit guard's source).
  select 'client_payable_debit', 'violation', 'client', coalesce(p.client_organization_id, r.client_organization_id),
         coalesce(p.currency, r.currency), coalesce(p.total, 0)::bigint, null, null,
         jsonb_build_object('postings_minor', coalesce(p.total, 0)::text, 'running_minor', coalesce(r.balance_minor, 0)::text)
  from (select a.client_organization_id, a.currency, sum(a.total) as total
        from bal a where a.book = 'client_payable'
        group by a.client_organization_id, a.currency) p
  full join cpb r
    on r.client_organization_id = p.client_organization_id and r.currency = p.currency
  where coalesce(p.total, 0) > 0 or coalesce(p.total, 0) <> coalesce(r.balance_minor, 0)

  union all
  -- I14 (completeness; M2c-4): what each client is owed = its items waiting in the pending queue (reserved by a
  -- draft or not) + the gross (N + D) of its runs approved and not booked yet.
  select 'remittance_completeness', 'violation', 'client',
         coalesce(r.client_organization_id, q.client_organization_id, f.client_organization_id),
         coalesce(r.currency, q.currency, f.currency),
         (-coalesce(r.balance_minor, 0) - coalesce(q.total, 0) - coalesce(f.inflight, 0))::bigint, null, null,
         jsonb_build_object('owed_minor', (-coalesce(r.balance_minor, 0))::text, 'pending_minor', coalesce(q.total, 0)::text,
                            'in_flight_minor', coalesce(f.inflight, 0)::text)
  from cpb r
  full join (select q.client_organization_id, q.currency, sum(q.amount_minor) as total from private.remittance_pending q
             where q.organization_id = p_organization_id group by q.client_organization_id, q.currency) q
    on q.client_organization_id = r.client_organization_id and q.currency = r.currency
  full join (select x.client_organization_id, x.currency, sum(x.net_minor + x.settlement_minor) as inflight
             from public.remittance_run x
             where x.organization_id = p_organization_id and x.status in ('approved', 'sent')
             group by x.client_organization_id, x.currency) f
    on f.client_organization_id = coalesce(r.client_organization_id, q.client_organization_id)
   and f.currency = coalesce(r.currency, q.currency)
  where -coalesce(r.balance_minor, 0) <> coalesce(q.total, 0) + coalesce(f.inflight, 0)

  union all
  -- I19, per dedicated account: its cash = what its payments brought in less what went back out to the payers
  -- (returns, refunds) + what its lines booked in the funds moved (top-ups in; fees, losses, payouts and sweeps out;
  -- returned payouts and sweeps in). Every 5120 movement of a funds entry comes from a bank line booked here. M2c-6b-1:
  -- what a booking moved is its entry's 5120 posting, signed (a return with charges books +N and −(N − line): the
  -- booking amount × the line's direction counted it twice).
  select 'bank_cash_identity', 'violation', 'bank_account', coalesce(c.bank_account_id, y.bank_account_id, k.bank_account_id),
         b.currency, (coalesce(c.cash, 0) - coalesce(y.held, 0) - coalesce(k.moved, 0))::bigint, null, null,
         jsonb_build_object('cash_minor', coalesce(c.cash, 0)::text, 'unallocated_minor', coalesce(y.unallocated, 0)::text,
                            'allocated_minor', coalesce(y.allocated, 0)::text,
                            'booked_lines_minor', coalesce(k.moved, 0)::text)
  from (select a.bank_account_id, sum(a.total) as cash
        from bal a where a.book = 'client_money_cash'
        group by a.bank_account_id) c
  full join (select x.bank_account_id, sum(x.amount_minor - x.returned) as held, sum(x.unallocated) as unallocated,
                    sum(x.allocated) as allocated
             from pos x where x.bank_account_id is not null group by x.bank_account_id) y
    on y.bank_account_id = c.bank_account_id
  full join (select k.bank_account_id, sum(p.amount_minor) as moved
             from public.bank_line_booking k
             cross join lateral (select q.amount_minor, q.ledger_account_id from public.ledger_posting q
                                 where q.entry_id = k.entry_id offset 0) p
             cross join lateral (select q.book, q.bank_account_id from public.ledger_account q
                                 where q.id = p.ledger_account_id offset 0) la
             where k.organization_id = p_organization_id and la.book = 'client_money_cash'
               and la.bank_account_id = k.bank_account_id
             group by k.bank_account_id) k on k.bank_account_id = coalesce(c.bank_account_id, y.bank_account_id)
  cross join lateral (select q.currency from public.bank_account q
                      where q.id = coalesce(c.bank_account_id, y.bank_account_id, k.bank_account_id) offset 0) b
  where coalesce(c.cash, 0) <> coalesce(y.held, 0) + coalesce(k.moved, 0)

  union all
  -- bank_line_booked (M2c-6b-1): each booked line booked whole, signed — the commit-time check's nightly twin
  select 'bank_line_booked', 'violation', 'bank_transaction', l.id, l.currency, l.amount_minor, null, null,
         jsonb_build_object('moved_minor', m.moved::text, 'direction', l.direction)
  from (select distinct k.bank_transaction_id from public.bank_line_booking k
        where k.organization_id = p_organization_id) k
  cross join lateral (select q.id, q.currency, q.amount_minor, q.direction, q.bank_account_id
                      from public.bank_transaction q where q.id = k.bank_transaction_id offset 0) l
  cross join lateral (select private.bank_line_cash_moved(l.id, l.bank_account_id) as moved offset 0) m
  where m.moved <> case l.direction when 'credit' then l.amount_minor else -l.amount_minor end

  union all
  -- I20 transfer_booked_once (M2c-6b-1): a transfer is debited once and returned once, and its status is what its
  -- bookings say, per kind (plan §2.5 [critic]): a payout, sweep or top-up by bank_line_booking — booked or returned
  -- with exactly one debit booking whose entry is its entry, returned with its return booking, no booking while not
  -- booked; a refund by its request (the M2b RFD link: its cash_out the transfer's entry, one link; its bounce the
  -- transfer's return). A run booked with a payout has its transfer booked or returned. (Each transfer's bookings and
  -- its request read by its key.)
  select 'transfer_booked_once', 'violation', 'bank_transfer', x.id, x.currency, x.amount_minor, null, null,
         jsonb_build_object('kind', x.kind, 'status', x.status, 'debit_bookings', x.debits,
                            'return_bookings', x.returns)
  from (select t.id, t.kind, t.status, t.currency, t.amount_minor, t.entry_id, t.return_entry_id,
               c.debits, c.debit_own, c.returns, c.return_own, q.cash_out_entry_id, q.bounce_entry_id,
               case when t.kind = 'refund' and t.status in ('booked', 'returned')
                    then private.refund_debit_links(q.id) end as refund_links,
               -- M2c-6b-3a-2 (F): a late predecessor — a payout cancelled with one payout booking (and at most one
               -- return) whose run is booked and holds it in its chain, no other transfer of that chain booked so
               case when t.kind = 'payout' and t.status = 'cancelled' and c.debits = 1 and c.debit_payouts = 1
                         and c.returns <= 1
                    then exists (select 1 from public.remittance_run r
                                 where r.id = t.run_id and r.status = 'booked'
                                   and exists (select 1 from private.transfer_chain(r.transfer_id) h
                                               where h.transfer_id = t.id)
                                   and not exists (select 1
                                                   from private.transfer_chain(r.transfer_id) h
                                                   cross join lateral (select k.kind from public.bank_line_booking k
                                                                       where k.transfer_id = h.transfer_id offset 0) k
                                                   where h.transfer_id <> t.id and k.kind = 'payout'))
                    else false end as lp
        from public.bank_transfer t
        cross join lateral (
          select count(*) filter (where b.kind in ('payout', 'sweep', 'top_up')) as debits,
                 count(*) filter (where b.kind = 'payout') as debit_payouts,
                 count(*) filter (where b.kind in ('payout', 'sweep', 'top_up') and b.entry_id = t.entry_id) as debit_own,
                 count(*) filter (where b.kind in ('payout_returned', 'sweep_returned')) as returns,
                 count(*) filter (where b.kind in ('payout_returned', 'sweep_returned')
                                    and b.entry_id = t.return_entry_id) as return_own
          from (select b.kind, b.entry_id from public.bank_line_booking b where b.transfer_id = t.id offset 0) b) c
        left join lateral (select q.id, q.cash_out_entry_id, q.bounce_entry_id from public.refund_request q
                           where q.transfer_id = t.id offset 0) q on true
        where t.organization_id = p_organization_id) x
  where x.debits > 1 or x.returns > 1
     or (x.kind in ('payout', 'sweep', 'top_up')
         and ((x.status in ('booked', 'returned') and x.debit_own <> 1)
              or (x.status = 'returned' and x.return_own <> 1)
              or (x.status not in ('booked', 'returned') and (x.debits > 0 or x.returns > 0) and not x.lp)))
     or (x.kind = 'refund'
         and ((x.status in ('booked', 'returned')
               and (x.cash_out_entry_id is distinct from x.entry_id or x.refund_links <> 1))
              or (x.status = 'returned' and x.bounce_entry_id is distinct from x.return_entry_id)))
  union all
  select 'transfer_booked_once', 'violation', 'remittance_run', r.id, r.currency, r.net_minor, null, null,
         jsonb_build_object('number', r.number, 'transfer_status', t.status)
  from public.remittance_run r
  left join lateral (select q.status from public.bank_transfer q where q.id = r.transfer_id offset 0) t on true
  where r.organization_id = p_organization_id and r.status = 'booked' and r.net_minor > 0
    and (t.status is null or t.status not in ('booked', 'returned'))
    -- M2c-6b-3a-2 (F): a run booked by its late predecessor — exactly one payout of its chain cancelled and booked as
    -- its payout (read only for the rows already caught above)
    and case when t.status is null or t.status not in ('booked', 'returned') then
          (select count(*)
           from private.transfer_chain(r.transfer_id) h
           cross join lateral (select q.kind, q.status from public.bank_transfer q where q.id = h.transfer_id offset 0) q
           cross join lateral (select count(*) as n from public.bank_line_booking k
                               where k.transfer_id = h.transfer_id and k.kind = 'payout') k
           where q.kind = 'payout' and q.status = 'cancelled' and k.n = 1) <> 1
        else false end

  union all
  -- I11: the cash booked for a statement day = its payments (released duplicates included). The cash_in entries'
  -- 5120 postings through the servicer's 5120 accounts; each payment's line by its id.
  select 'cash_in_statement', 'violation', 'bank_statement', coalesce(ci.statement_id, pd.statement_id), null,
         (coalesce(ci.total, 0) - coalesce(pd.total, 0))::bigint, null, null,
         jsonb_build_object('date', coalesce(ci.d, pd.d), 'cash_in_minor', coalesce(ci.total, 0)::text,
                            'payments_minor', coalesce(pd.total, 0)::text)
  from (select e.source_id::uuid as statement_id, e.effective_date as d, sum(lp.amount_minor) as total
        from public.ledger_account la
        cross join lateral (select q.entry_id, q.amount_minor from public.ledger_posting q
                            where q.ledger_account_id = la.id offset 0) lp
        cross join lateral (select q.organization_id, q.entry_type, q.source_id, q.effective_date
                            from public.ledger_entry q where q.id = lp.entry_id offset 0) e
        where la.organization_id = p_organization_id and la.book = 'client_money_cash'
          and e.organization_id = p_organization_id and e.entry_type = 'cash_in'
        group by e.source_id, e.effective_date) ci
  full join (select t.statement_id, p.booking_date as d, sum(p.amount_minor) as total
             from pos p
             cross join lateral (select q.statement_id from public.bank_transaction q
                                 where q.id = p.bank_transaction_id offset 0) t
             group by t.statement_id, p.booking_date) pd
    on pd.statement_id = ci.statement_id and pd.d = ci.d
  where coalesce(ci.total, 0) <> coalesce(pd.total, 0)

  union all
  -- I4, I5 and design §7: each payment's position against its status.
  select 'payment_position', 'violation', 'payment', c.id, c.currency, c.unallocated, null, v_today - c.booking_date,
         jsonb_build_object('status', c.status, 'allocated_minor', c.allocated::text,
                            'unallocated_minor', c.unallocated::text, 'returned_minor', c.returned::text,
                            'pending_refund_minor', c.pending::text)
  from pos c
  where c.unallocated < 0 or c.allocated < 0 or c.returned < 0
     or (c.status = 'allocated' and not (c.allocated > 0 and c.unallocated = 0))
     or (c.status = 'partially_allocated' and not (c.allocated > 0 and c.unallocated > 0))
     or (c.status in ('unmatched', 'matched') and not (c.allocated = 0 and c.unallocated > 0))
     or (c.status = 'unmatched' and c.account_id is not null)
     or (c.status = 'refunded' and not (c.allocated = 0 and c.unallocated = 0 and c.returned = c.amount_minor))
     or (c.status = 'returned' and not (c.allocated = 0 and c.unallocated = 0))
     or ((c.status = 'refund_pending') <> (c.pending_n > 0))
     or c.pending > c.unallocated

  union all
  -- the net allocated per (payment, file) is never negative
  select 'payment_negative_allocation', 'violation', 'payment', x.payment_id, null, x.total::bigint, null, null,
         jsonb_build_object('account_id', x.account_id)
  from (select c.id as payment_id, c.entry_account_id as account_id, sum(c.posted) as total
        from pe c where c.entry_type = 'allocation'
        group by c.id, c.entry_account_id) x
  where x.total < 0

  union all
  -- I6: no receivable a payment (or a credit note, or a payment made to the client) lowered is below zero now; no item
  -- below zero as a whole once such an entry touched it.
  select 'receivable_negative', 'violation', 'claim_item', x.claim_item_id, x.currency, x.balance::bigint, null, null,
         jsonb_build_object('component', x.component)
  from (select r.claim_item_id, r.component, r.currency, sum(r.balance) as balance
        from recv r where r.lowered
        group by r.claim_item_id, r.component, r.currency) x
  where x.balance < 0
  union all
  select 'item_negative', 'violation', 'claim_item', y.claim_item_id, y.currency, y.balance::bigint, null, null,
         '{}'::jsonb
  from (select r.claim_item_id, r.currency, sum(r.balance) as balance
        from (select r.claim_item_id, r.currency, r.balance,
                     bool_or(r.lowered_item) over (partition by r.claim_item_id) as touched
              from recv r where r.claim_item_id is not null) r
        where r.touched
        group by r.claim_item_id, r.currency) y
  where y.balance < 0

  union all
  -- The owner-claim mirror (M2a risk #5): per portfolio, component and currency, 3100 = −Σ1100.
  select 'owner_claim_mirror', 'violation', 'portfolio', x.portfolio_id, x.currency, x.total::bigint, null, null,
         jsonb_build_object('component', x.component)
  from (select z.portfolio_id, z.component, z.currency, sum(z.balance) as total
        from (select r.portfolio_id, r.component, r.currency, r.balance from recv r
              union all
              select la.portfolio_id, la.component, la.currency, s.total
              from public.ledger_account la
              cross join lateral (select sum(q.amount_minor) as total
                                  from (select q.amount_minor from public.ledger_posting q
                                        where q.ledger_account_id = la.id offset 0) q) s
              where la.organization_id = p_organization_id and la.book = 'owner_claim' and s.total is not null) z
        group by z.portfolio_id, z.component, z.currency) x
  where x.total <> 0

  union all
  -- R124-6: one receipt number per payment on a file and a current version about its file (void once returned). A
  -- payment changed in the last hour may still be in the receipts queue. (Each payment's receipts by its key.)
  select y.code, 'violation', 'payment', y.id, null, null, null, v_today - y.booking_date,
         jsonb_build_object('status', y.status)
  from (select c.id, c.booking_date, c.status,
               case when r.v is null and c.status <> 'returned' then 'receipt_missing'
                    when r.numbers > 1 then 'receipt_numbers'
                    when c.status = 'returned' and r.v is not null and cur.kind <> 'void' then 'receipt_not_void'
                    when c.status <> 'returned' and r.v is not null
                         and (cur.kind = 'void' or cur.account_id is distinct from c.account_id) then 'receipt_stale'
               end as code
        from pos c
        cross join lateral (select count(distinct x.number) as numbers, max(x.version) as v
                            from (select x.number, x.version, x.organization_id from public.receipt x
                                  where x.payment_id = c.id offset 0) x
                            where x.organization_id = p_organization_id) r
        left join lateral (select x.kind, x.account_id from public.receipt x
                           where x.payment_id = c.id and x.version = r.v offset 0) cur on true
        where c.account_id is not null and c.updated_at < now() - interval '1 hour'
          and not (c.status in ('matched', 'partially_allocated') and c.review_reason is null)) y
  where y.code is not null

  union all
  -- R124-5: one notification per entry that moves what a client is owed, one per payment held for a file, one per
  -- return of a payment on a file. (The payments' entries from the payments, each notification by its key.)
  select 'notification_missing', 'violation', 'ledger_entry', e.id, null, null, null, null,
         jsonb_build_object('entry_type', e.entry_type, 'payment_id', e.payment_id)
  from pos c
  cross join lateral (select q.id, q.organization_id, q.entry_type, q.payment_id, q.reverses_entry_id
                      from public.ledger_entry q where q.payment_id = c.id offset 0) e
  left join lateral (select q.entry_type from public.ledger_entry q where q.id = e.reverses_entry_id offset 0) t on true
  where e.organization_id = p_organization_id
    and (e.entry_type in ('allocation', 'forward') or (e.entry_type = 'reversal' and t.entry_type in ('allocation', 'forward')))
    and not exists (select 1 from public.client_notification n where n.ledger_entry_id = e.id offset 0)
  union all
  select 'notification_missing', 'violation', 'payment', c.id, null, null, null, null,
         jsonb_build_object('kind', 'payment_held')
  from pos c
  where c.review_reason = 'hold_blocks_allocation' and c.account_id is not null
    and not exists (select 1 from public.client_notification n
                    where n.payment_id = c.id and n.account_id = c.account_id and n.kind = 'payment_held' offset 0)
  union all
  select 'notification_missing', 'violation', 'payment', c.id, null, null, null, null,
         jsonb_build_object('kind', 'payment_returned')
  from pos c
  cross join lateral (select l.organization_id, l.kind, l.cash_entry_id from public.bank_debit_link l
                      where l.payment_id = c.id offset 0) l   -- (a link's payment is its servicer's: its foreign key)
  where l.organization_id = p_organization_id and l.kind = 'return' and c.account_id is not null
    and not exists (select 1 from public.client_notification n where n.ledger_entry_id = l.cash_entry_id offset 0)

  union all
  -- Statements (I9): a camt.053 statement whose opening is not the previous closing (« relevé manquant »), and each
  -- bank account's balance at its last statement against the ledger cash plus the lines not booked.
  select 'statement_gap', 'alert', 'bank_statement', x.id, null, (x.opening_booked_minor - x.prev_closing)::bigint,
         null, null,
         jsonb_build_object('bank_account_id', x.bank_account_id, 'from_date', x.from_date, 'previous_to_date', x.prev_to)
  from (select s.id, s.bank_account_id, s.from_date, s.opening_booked_minor,
               lag(s.closing_booked_minor) over w as prev_closing, lag(s.to_date) over w as prev_to
        from public.bank_statement s
        where s.organization_id = p_organization_id and s.status = 'imported' and s.format = 'camt053'
        window w as (partition by s.bank_account_id order by s.from_date, s.to_date, s.finished_at)) x
  where x.prev_closing is not null and x.prev_to < x.from_date and x.opening_booked_minor <> x.prev_closing
  union all
  select 'bank_balance_gap', 'alert', 'bank_account', z.bank_account_id, z.currency,
         (z.closing - z.cash - z.unposted)::bigint, null, null,
         jsonb_build_object('as_of', z.to_date, 'closing_minor', z.closing::text, 'cash_minor', z.cash::text,
                            'unposted_minor', z.unposted::text, 'unposted_lines', z.unposted_lines)
  from (select l.bank_account_id, l.currency, l.to_date, l.closing_booked_minor as closing,
               coalesce((select sum(lp.amount_minor)
                         from (select a.id from public.ledger_account a
                               where a.bank_account_id = l.bank_account_id and a.book = 'client_money_cash' offset 0) la
                         cross join lateral (select q.amount_minor from public.ledger_posting q
                                             where q.ledger_account_id = la.id and q.effective_date <= l.to_date
                                             offset 0) lp), 0) as cash,
               u.minor as unposted, u.lines as unposted_lines
        from (select distinct on (s.bank_account_id) s.bank_account_id, s.currency, s.to_date, s.closing_booked_minor
              from public.bank_statement s
              where s.organization_id = p_organization_id and s.status = 'imported' and s.format = 'camt053'
              order by s.bank_account_id, s.to_date desc, s.finished_at desc) l
        cross join lateral private.bank_unposted(l.bank_account_id, l.to_date) u) z
  where z.closing - z.cash - z.unposted <> 0

  union all
  -- servicer_shortfall (§15, P0; review fix): the servicer owes the dedicated account more than the top-ups ordered
  -- cover. M2c-7f-1 (H2, plan D7): the amount is private.top_up_needed — the hourly order's and the shortfall log's own
  -- formula, 4679 + the sweeps in flight − the top-ups in flight —, one keyed call per currency of the servicer's 4679
  -- accounts; its details give the three parts (before, the sweeps in flight were left out: with one in flight the
  -- alert said less than the hourly job orders, or nothing while 4679 was in credit by less than the sweep).
  select 'servicer_shortfall', 'alert', 'servicer', null, s.currency, s.need, null, null,
         jsonb_build_object('due_to_servicer_minor', s.owed::text, 'top_ups_ordered_minor', s.tops::text,
                            'sweeps_in_flight_minor', s.sweeps::text)
  from (select c.currency, coalesce(o.owed, 0) as owed, private.top_up_needed(p_organization_id, c.currency) as need,
               -- (M2c-7f-3) by the servicer's text key, as private.top_up_needed reads them
               private.servicer_flight_minor(p_organization_id, c.currency, 'top_up', array['ordered', 'in_file'])
                 as tops,
               private.servicer_flight_minor(p_organization_id, c.currency, 'sweep', array['ordered', 'in_file'])
                 as sweeps
        from (select distinct la.currency from public.ledger_account la
              where la.organization_id = p_organization_id and la.book = 'due_to_servicer') c
        left join (select a.currency, sum(a.total) as owed from bal a where a.book = 'due_to_servicer'
                   group by a.currency) o on o.currency = c.currency) s
  where s.need > 0

  union all
  -- Ageing (alerts, one row per code with the oldest and up to 50 payments or lines).
  select x.code, 'alert', 'servicer', null, x.currency, x.total, x.n, x.oldest, jsonb_build_object('ids', x.ids)
  from (select 'unmatched_ageing' as code, c.currency, sum(c.unallocated)::bigint as total, count(*)::integer as n,
               max(v_today - c.booking_date) as oldest,
               (array_agg(c.id order by c.booking_date, c.id))[1:50] as ids
        from pos c
        where c.status = 'unmatched' and v_today - c.booking_date >= 20
        group by c.currency
        union all
        select 'unallocated_ageing', c.currency, sum(c.unallocated)::bigint, count(*)::integer,
               max(v_today - c.booking_date), (array_agg(c.id order by c.booking_date, c.id))[1:50]
        from pos c
        where c.account_id is not null and c.unallocated > 0 and c.status in ('matched', 'partially_allocated')
          and c.review_reason is not null and v_today - c.booking_date >= 20
        group by c.currency
        union all
        select 'refund_pending_ageing', q.currency, sum(q.amount_minor)::bigint, count(*)::integer,
               max(v_today - (q.requested_at at time zone 'Europe/Paris')::date),
               (array_agg(q.payment_id order by q.requested_at, q.id))[1:50]
        from public.refund_request q
        where q.organization_id = p_organization_id and q.status = 'requested'
          and v_today - (q.requested_at at time zone 'Europe/Paris')::date >= 5
        group by q.currency
        union all
        -- returns, our refunds, credits undoing a debit (released duplicates of those kinds) not linked — they can
        -- only be booked, never explained — and other debits of a pending refund's amount on its bank account: the
        -- servicer's lines of those kinds, three days old at least, by the kinds' partial indexes; each test by key
        select 'debit_unclassified', t.currency, sum(t.amount_minor)::bigint, count(*)::integer,
               max(v_today - t.booking_date), (array_agg(t.id order by t.booking_date, t.id))[1:50]
        from (select q.id, q.kind, q.direction, q.currency, q.amount_minor, q.booking_date, q.bank_account_id,
                     q.organization_id
              from public.bank_transaction q
              where q.organization_id = p_organization_id and q.booking_date <= v_today - 3
                and q.kind in ('return', 'refund_out', 'suspected_duplicate')
              union all
              select q.id, q.kind, q.direction, q.currency, q.amount_minor, q.booking_date, q.bank_account_id,
                     q.organization_id
              from public.bank_transaction q
              where q.organization_id = p_organization_id and q.booking_date <= v_today - 3
                and q.kind in ('transfer_out', 'own_transfer_in', 'client_transfer_in')
              union all
              select q.id, q.kind, q.direction, q.currency, q.amount_minor, q.booking_date, q.bank_account_id,
                     q.organization_id
              from public.bank_transaction q
              where q.organization_id = p_organization_id and q.booking_date <= v_today - 3
                and q.kind = 'other_debit') t
        left join lateral (select r.released_kind from public.bank_duplicate_resolution r
                           where r.bank_transaction_id = t.id offset 0) r on true
        where (t.kind in ('return', 'refund_out', 'transfer_out', 'own_transfer_in', 'client_transfer_in')
               or (t.kind = 'suspected_duplicate'
                   and r.released_kind in ('return', 'refund_out', 'transfer_out', 'own_transfer_in',
                                           'client_transfer_in'))
               or (t.kind = 'other_debit' and t.direction = 'debit'
                   and exists (select 1 from (select q.organization_id, q.status from public.refund_request q
                                              where q.bank_account_id = t.bank_account_id
                                                and q.amount_minor = t.amount_minor offset 0) q
                               where q.organization_id = t.organization_id and q.status = 'requested' offset 0)))
          and not exists (select 1 from public.bank_debit_link l where l.bank_transaction_id = t.id offset 0)
          and not exists (select 1 from public.bank_line_booking k where k.bank_transaction_id = t.id offset 0)
          and not exists (select 1 from public.bank_own_credit_release c where c.bank_transaction_id = t.id offset 0)
        group by t.currency
        union all
        select 'duplicate_unresolved', t.currency, sum(t.amount_minor)::bigint, count(*)::integer,
               max(v_today - t.booking_date), (array_agg(t.id order by t.booking_date, t.id))[1:50]
        from public.bank_transaction t
        where t.organization_id = p_organization_id and t.kind = 'suspected_duplicate'
          and t.booking_date <= v_today - 3
          and not exists (select 1 from public.bank_duplicate_resolution r where r.bank_transaction_id = t.id offset 0)
        group by t.currency
        union all
        select 'direct_payment_waiting', d.currency, sum(d.amount_minor)::bigint, count(*)::integer,
               max(v_today - (d.requested_at at time zone 'Europe/Paris')::date),
               (array_agg(d.id order by d.requested_at, d.id))[1:50]
        from public.direct_payment d
        where d.organization_id = p_organization_id and d.status = 'requested' and d.requested_at < now() - interval '1 hour'
        group by d.currency) x;

  insert into public.payment_check_result (run_id, organization_id, code, severity, subject_type, subject_id, currency,
                                           amount_minor, count, oldest_days, details)
  select v_run, p_organization_id, c.code, c.severity, c.subject_type, c.subject_id, c.currency, c.amount_minor, c.count,
         c.oldest_days, coalesce(c.details, '{}')
  from pg_temp._chk c;
  -- M2c-4: the runs' checks (I15–I18, I21, the deadline alerts, the reference data), then the counts of everything
  perform private.run_remittance_checks(v_run, p_organization_id);
  select coalesce(jsonb_object_agg(x.code, x.n), '{}') into v_summary
  from (select c.code, count(*) as n from public.payment_check_result c where c.run_id = v_run group by c.code) x;
  select count(*) filter (where c.severity = 'violation'), count(*) filter (where c.severity = 'alert')
  into v_violations, v_alerts from public.payment_check_result c where c.run_id = v_run;
  update public.payment_check_run
  set finished_at = clock_timestamp(), violations = v_violations, alerts = v_alerts, summary = v_summary
  where id = v_run;
  return jsonb_build_object('run_id', v_run, 'violations', v_violations, 'alerts', v_alerts, 'by_code', v_summary);
end;
$$;


-- private.run_transfer_checks, redefined from 20261202090000_close_out_hardening.sql (line 856; same signature and
-- settings — SECURITY DEFINER, search_path '', enable_seqscan off —, its grants restated below). M2c-7f-3 (items 2 and
-- 3): every read of the servicer's transfers in flight by kind is by its text key (private.servicer_flight), one call per
-- currency of its accounts and kind — its paying accounts' (pay_cur) for the payouts, refunds and sweeps, whose paying
-- account each check requires to be a client_funds one, every account's (all_cur) for the top-ups: a transfer's
-- currency is its paying account's (bank_transfer_debtor_fk), so the rows are the same:
--   - transfer_already_debited « ordered, or in a file replacing another » (item 3): by `organization_id` and the OR
--     of the statuses it took bank_transfer_org_idx by the servicer alone, every transfer of the servicer, its booked
--     past too (10,635 rows on the reads test's big plant); now its payouts and refunds in flight, the status rule on
--     the row;
--   - the sweeps in flight (each one's sweep_after_debited_cancelled) and the payouts and refunds in flight (each one's
--     transfer_sibling_debited_late): fenced by the servicer and the status, the kind left in the filter, each read
--     the servicer's whole set in flight;
--   - the top-ups pending, and servicer_funds_unswept's probe of a sweep in flight, the same way.
-- Every other statement is unchanged.

create or replace function private.run_transfer_checks(p_check_run_id uuid, p_organization_id uuid,
                                                       p_today date default null)
returns void
language plpgsql
security definer
set search_path = ''
set enable_seqscan = off
as $$
declare
  v_today date := coalesce(p_today, private.paris_today());
  v_now timestamptz := case when p_today is null or p_today = private.paris_today() then clock_timestamp()
                            else (p_today + time '23:59:59') at time zone 'Europe/Paris' end;
  v_bd2 date;   -- the second business day on or before today: a day before it is more than 1 business day ago
  v_bd3 date;
begin
  select c.day into v_bd2 from public.business_calendar c
  where c.scope = 'FR-conservative' and not c.closed and c.day <= v_today and c.day > v_today - 30
  order by c.day desc offset 1 limit 1;
  select c.day into v_bd3 from public.business_calendar c
  where c.scope = 'FR-conservative' and not c.closed and c.day <= v_today and c.day > v_today - 30
  order by c.day desc offset 2 limit 1;
  insert into public.payment_check_result (run_id, organization_id, code, severity, subject_type, subject_id, currency,
                                           amount_minor, count, oldest_days, details)
  with flight as materialized (   -- the transfers in flight, per paying account (one pass each, keyed)
    select b.id as bank_account_id, b.currency, x.transfer_id, x.amount_minor, x.execution_date
    from public.bank_account b
    cross join lateral private.transfers_in_flight(b.id) x
    where b.organization_id = p_organization_id and b.purpose = 'client_funds'),
  -- (M2c-7f-3) the currencies of the servicer's paying accounts (its transfers' that have one: bank_transfer_debtor_fk)
  -- and of all its accounts (its top-ups' too): its transfers in flight by kind are read per currency by its text key
  pay_cur as materialized (
    select distinct b.currency from public.bank_account b
    where b.organization_id = p_organization_id and b.purpose = 'client_funds'),
  all_cur as materialized (
    select distinct b.currency from public.bank_account b where b.organization_id = p_organization_id),
  cx as materialized (   -- M2c-6b-3a (C): the servicer's cancelled transfers that were in a downloaded file (read once)
    select t.id, t.kind, t.status, t.run_id, t.currency, t.amount_minor, t.created_at, t.end_to_end_id,
           t.debtor_bank_account_id
    from public.bank_account b
    cross join lateral (select q.id, q.kind, q.status, q.run_id, q.currency, q.amount_minor, q.created_at,
                               q.end_to_end_id, q.debtor_bank_account_id
                        from public.bank_transfer q
                        where q.organization_id = p_organization_id and q.debtor_bank_account_id = b.id
                          and q.status = 'cancelled' and q.transfer_file_id is not null offset 0) t
    where b.organization_id = p_organization_id and b.purpose = 'client_funds'
      and exists (select 1 from public.transfer_file_item i
                  cross join lateral (select f.download_count from public.transfer_file f
                                      where f.id = i.file_id offset 0) f
                  where i.transfer_id = t.id and f.download_count > 0))
  select p_check_run_id, p_organization_id, u.code, 'alert', u.subject_type, u.subject_id, u.currency, u.amount_minor,
         u.count, u.oldest_days, coalesce(u.details, '{}')
  from (
    select 'transfer_not_filed' as code, 'bank_account' as subject_type, t.debtor_bank_account_id as subject_id,
           t.currency, sum(t.amount_minor)::bigint as amount_minor, count(*)::integer as count,
           max(v_today - (t.created_at at time zone 'Europe/Paris')::date) as oldest_days,
           jsonb_build_object('ids', (array_agg(t.id order by t.created_at, t.id))[1:50]) as details
    from public.bank_transfer t
    where t.organization_id = p_organization_id and t.status = 'ordered' and t.kind in ('payout', 'refund', 'sweep')
      and (t.created_at at time zone 'Europe/Paris')::date < v_bd2
      and exists (select 1 from public.bank_account b where b.id = t.debtor_bank_account_id
                    and b.purpose = 'client_funds' offset 0)
    group by t.debtor_bank_account_id, t.currency
    union all
    select 'file_not_downloaded', 'transfer_file', f.id, f.currency, f.ctrl_sum_minor, f.nb_of_txs,
           v_today - (f.generated_at at time zone 'Europe/Paris')::date, jsonb_build_object('number', f.number)
    from public.transfer_file f
    where f.organization_id = p_organization_id and f.status = 'generated'
      and (f.generated_at at time zone 'Europe/Paris')::date < v_bd2
    union all
    select 'file_not_marked_sent', 'transfer_file', f.id, f.currency, f.ctrl_sum_minor, f.nb_of_txs,
           v_today - f.first_execution_date, jsonb_build_object('number', f.number,
                                                                'first_execution_date', f.first_execution_date)
    from public.transfer_file f
    where f.organization_id = p_organization_id and f.status = 'downloaded'
      and private.transfer_file_cutoff_at(f.id) <= v_now
      and not (exists (select 1 from public.transfer_file_item i
                       cross join lateral (select t.status from public.bank_transfer t where t.id = i.transfer_id
                                           offset 0) t
                       where i.file_id = f.id and t.status = 'cancelled')
               and not private.transfer_file_executed(f.id))
    union all
    select 'transfer_not_debited', 'bank_account', x.bank_account_id, x.currency, sum(x.amount_minor)::bigint,
           count(*)::integer, max(v_today - x.execution_date),
           jsonb_build_object('ids', (array_agg(x.transfer_id order by x.execution_date, x.transfer_id))[1:50])
    from flight x
    where x.execution_date < v_bd3
    group by x.bank_account_id, x.currency
    union all
    select 'transfer_file_failed', 'transfer_file', f.id, f.currency, f.ctrl_sum_minor, f.nb_of_txs,
           v_today - (f.closed_at at time zone 'Europe/Paris')::date,
           jsonb_build_object('number', f.number, 'error', f.error)
    from public.transfer_file f
    where f.organization_id = p_organization_id and f.status = 'failed'
      -- (M2c-7f-1, H1) the file's items, each transfer by its key (as the downloaded-file check above): joined, a
      -- planner that knows few ordered transfers read every servicer's (bank_transfer_to_file_idx) to find the files
      and exists (select 1 from public.transfer_file_item i
                  cross join lateral (select t.status from public.bank_transfer t where t.id = i.transfer_id
                                      offset 0) t
                  where i.file_id = f.id and t.status = 'ordered')
    union all
    select 'transfer_file_pending', 'transfer_file', f.id, f.currency, f.ctrl_sum_minor, f.nb_of_txs,
           v_today - (f.created_at at time zone 'Europe/Paris')::date,
           jsonb_build_object('number', f.number, 'created_at', f.created_at)
    from public.transfer_file f
    where f.organization_id = p_organization_id and f.status = 'pending'
      and f.created_at + interval '15 minutes' <= v_now
    union all
    select 'payee_name_mismatch', 'client_payout_account', c.payout_account_id, null, null, 1,
           v_today - (c.recorded_at at time zone 'Europe/Paris')::date,
           jsonb_build_object('client_id', c.client_organization_id, 'result', c.result, 'check_id', c.id)
    from public.payee_name_check c
    where c.organization_id = p_organization_id and c.cleared_at is null
      and private.payee_check_open(c.payout_account_id)
    union all
    select 'transfer_already_debited', 'bank_transfer', t.id, t.currency, t.amount_minor, 1,
           v_today - (t.created_at at time zone 'Europe/Paris')::date,
           jsonb_build_object('kind', t.kind, 'status', t.status, 'end_to_end_id', t.end_to_end_id, 'run_id', t.run_id,
                              'bank_account_id', t.debtor_bank_account_id)
    -- (M2c-7f-3, item 3) the servicer's payouts and refunds in flight by its text key, the status rule on the row (by
    -- `organization_id` and the OR of the statuses: every transfer of the servicer, its booked past too)
    from pay_cur c
    cross join unnest(array['payout', 'refund']) k (kind)
    cross join lateral private.servicer_flight(p_organization_id, c.currency, k.kind, array['ordered', 'in_file']) t
    where (t.status = 'ordered' or (t.status = 'in_file' and t.replaces_transfer_id is not null))
      and exists (select 1 from public.bank_account b where b.id = t.debtor_bank_account_id
                    and b.purpose = 'client_funds' offset 0)
      and private.transfer_debited_before(t.id)
    union all
    select 'transfer_already_debited', 'bank_transfer', t.id, t.currency, t.amount_minor, 1,
           v_today - (t.created_at at time zone 'Europe/Paris')::date,
           jsonb_build_object('kind', t.kind, 'status', t.status, 'end_to_end_id', t.end_to_end_id, 'run_id', t.run_id,
                              'bank_account_id', t.debtor_bank_account_id)
    from public.bank_account b
    cross join lateral private.debited_cancelled_sweeps(b.id) s (id)
    cross join lateral (select x.* from public.bank_transfer x where x.id = s.id offset 0) t
    where b.organization_id = p_organization_id and b.purpose = 'client_funds'
    union all
    -- M2c-6b-3a (A): a sweep in flight made after a cancelled sweep the bank debited late (its share left once already)
    select 'transfer_already_debited', 'bank_transfer', t.id, t.currency, t.amount_minor, 1,
           v_today - (t.created_at at time zone 'Europe/Paris')::date,
           jsonb_build_object('kind', t.kind, 'status', t.status, 'end_to_end_id', t.end_to_end_id, 'run_id', t.run_id,
                              'bank_account_id', t.debtor_bank_account_id, 'reason', 'cancelled_sweep_debited')
    -- (M2c-7f-1 review round 1, CC-1) the servicer's sweeps in flight by its key (bank_transfer_servicer_flight_idx's
    -- predicate stated, fenced), each one's paying account checked on the row (bank_transfer_debtor_fk: a transfer's
    -- debtor account is of its servicer); before, per paying account by debtor_bank_account_id, which a planner that
    -- sees few paying accounts read as every servicer's sweeps in flight, once per account
    -- (M2c-7f-3, item 2) by its text key per paying account's currency (fenced by the servicer and the status, the
    -- kind on the row, the read took the servicer's whole set in flight)
    from pay_cur c
    cross join lateral private.servicer_flight(p_organization_id, c.currency, 'sweep', array['ordered', 'in_file']) t
    where exists (select 1 from public.bank_account b where b.id = t.debtor_bank_account_id
                    and b.purpose = 'client_funds' offset 0)
      and private.sweep_after_debited_cancelled(t.id)
    union all
    -- M2c-6b-3a (M): a payout or a refund in flight held for a cancelled one of its client or payment debited late (not
    -- alerted above already)
    select 'transfer_already_debited', 'bank_transfer', t.id, t.currency, t.amount_minor, 1,
           v_today - (t.created_at at time zone 'Europe/Paris')::date,
           jsonb_build_object('kind', t.kind, 'status', t.status, 'end_to_end_id', t.end_to_end_id, 'run_id', t.run_id,
                              'bank_account_id', t.debtor_bank_account_id, 'reason', s.reason)
    -- (M2c-7f-1 review round 1, CC-1) the servicer's payouts and refunds in flight by its key (fenced), each one's
    -- paying account checked on the row, as the sweeps above
    -- (M2c-7f-3) by its text key per paying account's currency and kind, as the sweeps above
    from pay_cur c
    cross join unnest(array['payout', 'refund']) k (kind)
    cross join lateral private.servicer_flight(p_organization_id, c.currency, k.kind, array['ordered', 'in_file']) t
    cross join lateral (select private.transfer_sibling_debited_late(t.id) as reason) s
    where exists (select 1 from public.bank_account b where b.id = t.debtor_bank_account_id
                    and b.purpose = 'client_funds' offset 0)
      and s.reason is not null
      and not ((t.status = 'ordered' or t.replaces_transfer_id is not null) and private.transfer_debited_before(t.id))
    union all
    -- review round 4 (G1); M2c-6b-3a (C, G1c): a cancelled payout or refund that was in a downloaded file, debited after
    -- all, its late line not booked nor linked — whatever its run's or refund's state (the alert stops once ops book or
    -- link that line) —, but while the live end of its chain is alerted by the ordered or in-file branch above
    select 'transfer_already_debited', 'bank_transfer', t.id, t.currency, t.amount_minor, 1,
           v_today - (t.created_at at time zone 'Europe/Paris')::date,
           jsonb_build_object('kind', t.kind, 'status', t.status, 'end_to_end_id', t.end_to_end_id, 'run_id', t.run_id,
                              'bank_account_id', t.debtor_bank_account_id)
    from cx t
    where t.kind in ('payout', 'refund')
      and private.transfer_debited_before(t.id)
      and private.transfer_late_debit_open(t.id)
      and not exists (select 1 from public.remittance_run r
                      cross join lateral (select y.status from public.bank_transfer y where y.id = r.transfer_id offset 0) y
                      where t.kind = 'payout' and r.id = t.run_id and r.status in ('approved', 'sent')
                        and y.status in ('ordered', 'in_file')
                        and exists (select 1 from private.transfer_chain(r.transfer_id) c where c.transfer_id = t.id))
      -- PR #40's CI round: the refund requests whose transfer's chain holds t, read from t forward by key
      -- (private.transfer_reissues: y is in it exactly when t is in private.transfer_chain(y)) — no longer every
      -- refund the servicer has waiting, each with its transfer and its chain, once per cancelled refund debited late
      and not exists (select 1
                      from private.transfer_reissues(t.id) c
                      cross join lateral (select q.organization_id, q.status from public.refund_request q
                                          where q.transfer_id = c.transfer_id offset 0) q
                      cross join lateral (select y.status from public.bank_transfer y where y.id = c.transfer_id offset 0) y
                      where t.kind = 'refund' and q.organization_id = p_organization_id and q.status = 'requested'
                        and y.status in ('ordered', 'in_file'))
    union all
    select h.code, 'bank_transfer', t.id, t.currency, t.amount_minor, 1,
           v_today - (t.created_at at time zone 'Europe/Paris')::date,
           jsonb_build_object('kind', t.kind, 'end_to_end_id', t.end_to_end_id, 'run_id', t.run_id,
                              'bank_account_id', t.debtor_bank_account_id)
    from public.bank_transfer t
    cross join lateral (select 'payee_name_not_epc' as code where private.epc_name_empty(t.payee_name)
                        union all
                        select 'iban_not_sepa' where not private.iban_in_sepa(t.payee_iban)) h
    where t.organization_id = p_organization_id and t.status = 'ordered' and t.kind in ('payout', 'refund')
      and exists (select 1 from public.bank_account b where b.id = t.debtor_bank_account_id
                    and b.purpose = 'client_funds' offset 0)
    union all
    -- M2c-6b-1 (P0): a debit of a cancelled transfer — its own id, or a batch line that can hold it
    -- (private.transfer_late_lines: private.transfer_debited_before's two branches) — not booked nor linked, one row per
    -- line, whatever the state of its run or refund (a cancelled one included: G1c); and a line the debit job left to
    -- ops for it. The source: the cancelled transfers that were in a downloaded file (their partial index).
    select 'cancelled_transfer_debited', 'bank_transaction', x.id, x.currency, x.amount_minor, 1,
           v_today - x.booking_date,
           jsonb_build_object('transfer_ids', l.transfer_ids, 'kinds', l.kinds, 'run_ids', l.run_ids,
                              'refund_request_ids', l.refund_ids, 'pmt_inf_id', x.payment_info_id,
                              'end_to_end_id', x.end_to_end_id)
    from (select z.line_id,
                 coalesce(jsonb_agg(distinct z.transfer_id) filter (where z.transfer_id is not null), '[]') as transfer_ids,
                 coalesce(jsonb_agg(distinct z.kind) filter (where z.kind is not null), '[]') as kinds,
                 coalesce(jsonb_agg(distinct z.run_id) filter (where z.run_id is not null), '[]') as run_ids,
                 coalesce(jsonb_agg(distinct z.refund_id) filter (where z.refund_id is not null), '[]') as refund_ids
          from (select ll.line_id, t.id as transfer_id, t.kind, t.run_id,
                       (select q.id from public.refund_request q
                        where q.transfer_id = t.id
                           or q.transfer_id = (select y.id from public.bank_transfer y where y.replaces_transfer_id = t.id)
                        limit 1) as refund_id
                from cx t
                cross join lateral private.transfer_late_lines(t.id) ll (line_id)
                union all
                select v.bank_transaction_id, null::uuid, null::text, null::uuid, null::uuid
                from public.bank_debit_review v
                where v.organization_id = p_organization_id and v.reason = 'cancelled_transfer_debited') z
          group by z.line_id) l
    cross join lateral (select q.* from public.bank_transaction q where q.id = l.line_id offset 0) x
    where not exists (select 1 from public.bank_line_booking k where k.bank_transaction_id = x.id offset 0)
      and not exists (select 1 from public.bank_debit_link k where k.bank_transaction_id = x.id and k.kind <> 'explained'
                      offset 0)
    union all
    -- a second debit of a transfer booked or returned, a debit of a transfer never handed out (the bank has bytes we
    -- never served): the lines the debit job left to ops for it (P0; plan §2.3); M2c-6b-2a (critic L14): a line, debit
    -- or credit, carrying a reference of ours (RMT, SWP, a lot) no transfer of ours has (transfer_unknown)
    select v.reason, 'bank_transaction', x.id, x.currency, x.amount_minor, 1, v_today - x.booking_date,
           jsonb_build_object('end_to_end_id', x.end_to_end_id, 'pmt_inf_id', x.payment_info_id,
                              'candidates', v.candidates)
    from public.bank_debit_review v
    cross join lateral (select q.* from public.bank_transaction q where q.id = v.bank_transaction_id offset 0) x
    where v.organization_id = p_organization_id and v.reason in ('transfer_debited_twice', 'transfer_not_handed_out',
                                                                 'transfer_unknown')
      and not exists (select 1 from public.bank_line_booking k where k.bank_transaction_id = x.id offset 0)
      and not exists (select 1 from public.bank_debit_link k where k.bank_transaction_id = x.id offset 0)
    union all
    -- a payout returned by the client's bank (P0 while its item waits to be paid again: drafted at once by the
    -- schedule, trigger payout_returned; the payout account `returned` until replaced or reconfirmed)
    select 'payout_returned', 'remittance_run', bt.run_id, q.currency, q.amount_minor, 1,
           v_today - (q.posted_at at time zone 'Europe/Paris')::date,
           jsonb_build_object('client_id', q.client_organization_id, 'transfer_id', bt.id,
                              'end_to_end_id', bt.end_to_end_id, 'draft_run_id', q.draft_run_id)
    from private.remittance_pending q
    cross join lateral (select e.reverses_entry_id from public.ledger_entry e where e.id = q.ledger_entry_id offset 0) e
    cross join lateral (select r.source_id from public.ledger_entry r
                        where r.id = e.reverses_entry_id and r.source_type = 'bank_transfer' offset 0) re
    cross join lateral (select t.id, t.run_id, t.end_to_end_id, t.entry_id from public.bank_transfer t
                        where t.id = case when pg_input_is_valid(re.source_id, 'uuid') then re.source_id::uuid end
                        offset 0) bt
    where q.organization_id = p_organization_id and q.kind = 'payout_returned'
      -- M2c-6b-2a: the transfer's own payout (an unplanned payout's return is the branch below) — M2c-6b-3a-2 (F): a
      -- late predecessor's, its payout booking's entry
      and (bt.entry_id = e.reverses_entry_id
           or exists (select 1 from public.bank_line_booking k
                      where k.entry_id = e.reverses_entry_id and k.kind = 'payout' and k.transfer_id = bt.id))
    union all
    -- M2c-6b-2a (plan §2.6): the return of an unplanned payout (ops' unplanned_payout_returned, 6b-2b) while its item
    -- waits to be paid again, as a planned payout's (by the booking whose entry queued the item: keyed)
    select 'payout_returned', 'bank_transaction', k.bank_transaction_id, q.currency, q.amount_minor, 1,
           v_today - (q.posted_at at time zone 'Europe/Paris')::date,
           jsonb_build_object('client_id', q.client_organization_id, 'transfer_id', k.transfer_id, 'unplanned', true,
                              'draft_run_id', q.draft_run_id)
    from private.remittance_pending q
    cross join lateral (select k.bank_transaction_id, k.transfer_id from public.bank_line_booking k
                        where k.entry_id = q.ledger_entry_id and k.kind = 'unplanned_payout_returned' offset 0) k
    where q.organization_id = p_organization_id and q.kind = 'payout_returned'
    union all
    -- a sweep returned by the own account's bank (P0 while the servicer's share is not swept again)
    select 'sweep_returned', 'bank_transfer', t.id, t.currency, t.amount_minor, 1, v_today - re.effective_date,
           jsonb_build_object('end_to_end_id', t.end_to_end_id, 'bank_account_id', t.debtor_bank_account_id)
    from public.bank_transfer t
    cross join lateral (select e.effective_date, e.posted_at from public.ledger_entry e
                        where e.id = t.return_entry_id offset 0) re
    where t.organization_id = p_organization_id and t.kind = 'sweep' and t.status = 'returned'
      and not exists (select 1 from public.bank_transfer s
                      where s.organization_id = t.organization_id and s.kind = 'sweep'
                        and s.debtor_bank_account_id = t.debtor_bank_account_id and s.created_at > re.posted_at
                        and s.status <> 'cancelled')
    union all
    -- M2c-6b-2a (plan §2.6): the return of an unplanned sweep (ops' unplanned_sweep_returned, 6b-2b), the same way (its
    -- booking by the partial index bank_line_booking_unplanned_return_idx)
    select 'sweep_returned', 'bank_transaction', k.bank_transaction_id, l.currency, k.amount_minor, 1,
           v_today - l.booking_date,
           jsonb_build_object('transfer_id', k.transfer_id, 'unplanned', true, 'bank_account_id', k.bank_account_id)
    from public.bank_line_booking k
    cross join lateral (select q.currency, q.booking_date from public.bank_transaction q
                        where q.id = k.bank_transaction_id offset 0) l
    cross join lateral (select e.posted_at from public.ledger_entry e where e.id = k.entry_id offset 0) re
    where k.organization_id = p_organization_id and k.kind = 'unplanned_sweep_returned'
      and not exists (select 1 from public.bank_transfer s
                      where s.organization_id = k.organization_id and s.kind = 'sweep'
                        and s.debtor_bank_account_id = k.bank_account_id and s.created_at > re.posted_at
                        and s.status <> 'cancelled')
    union all
    -- an advance the servicer made at a payout's debit (the payout went beyond what the client was owed: a collection
    -- reversed after the approval), open until recovered (M2c-7's advance_open takes it over)
    select 'payout_overrun', 'client_advance', a.id, a.currency, (a.amount_minor - coalesce(s.settled, 0))::bigint, 1,
           v_today - (a.created_at at time zone 'Europe/Paris')::date,
           jsonb_build_object('client_id', a.client_organization_id, 'transfer_id', a.transfer_id,
                              'bank_transaction_id', a.bank_transaction_id)
    from public.client_advance a
    left join lateral (select sum(c.amount_minor) as settled from public.commission_settlement c
                       where c.document_kind = 'advance' and c.document_id = a.id) s on true
    where a.organization_id = p_organization_id and a.cause = 'payout_overrun'
      and a.amount_minor > coalesce(s.settled, 0)
    union all
    -- M2c-6b-2a (plan §2.6): the advance of a double payout (6b-2b's unplanned payouts: what P could not net), open
    -- until recovered (M2c-7) — none once its entry is reversed (the unplanned payout came back)
    select 'double_payout_open', 'client_advance', a.id, a.currency, (a.amount_minor - coalesce(s.settled, 0))::bigint,
           1, v_today - (a.created_at at time zone 'Europe/Paris')::date,
           jsonb_build_object('client_id', a.client_organization_id, 'transfer_id', a.transfer_id,
                              'bank_transaction_id', a.bank_transaction_id)
    from public.client_advance a
    left join lateral (select sum(c.amount_minor) as settled from public.commission_settlement c
                       where c.document_kind = 'advance' and c.document_id = a.id) s on true
    where a.organization_id = p_organization_id and a.cause = 'double_payout'
      and a.amount_minor > coalesce(s.settled, 0)
      and not exists (select 1 from public.ledger_entry r where r.reverses_entry_id = a.entry_id)
    union all
    -- M2c-6b-2a (plan §2.6; critic L10; COMPLIANCE OQ-84 (e)): a payment made of a line carrying our RMT/SWP id (own or
    -- original) or naming one of our lots — the flag « Paiements à traiter » shows, read the same way — unassigned for
    -- more than one business day: one of our transfers come back, sitting on 4710 with no R124-6 clock (P0)
    select 'own_transfer_payment', 'payment', p.id, p.currency, p.amount_minor, 1, v_today - p.booking_date,
           jsonb_build_object('bank_transaction_id', p.bank_transaction_id, 'end_to_end_id', t.end_to_end_id,
                              'original_end_to_end_id', t.original_end_to_end_id, 'pmt_inf_id', t.payment_info_id)
    from public.payment p
    cross join lateral (select q.end_to_end_id, q.original_end_to_end_id, q.payment_info_id, q.bank_account_id
                        from public.bank_transaction q where q.id = p.bank_transaction_id offset 0) t
    where p.organization_id = p_organization_id and p.status = 'unmatched' and p.booking_date < v_bd2
      and (private.names_our_transfer(t.end_to_end_id, t.original_end_to_end_id, t.payment_info_id)
           or private.names_our_lot(t.bank_account_id, t.payment_info_id))
    union all
    -- our transfer lines left to ops more than one business day (an I9 gap: 5120 and the bank differ by them)
    select 'bank_line_unbooked', 'bank_account', x.bank_account_id, x.currency, sum(x.amount_minor)::bigint,
           count(*)::integer, max(v_today - x.booking_date),
           jsonb_build_object('ids', (array_agg(x.id order by x.booking_date, x.id))[1:50],
                              'reasons', to_jsonb(array_agg(distinct x.reason)), 'p0', bool_or(x.p0))
    from (
    select x.id, x.bank_account_id, x.currency, x.amount_minor, x.booking_date, v.reason, false as p0
    from public.bank_debit_review v
    cross join lateral (select q.* from public.bank_transaction q where q.id = v.bank_transaction_id offset 0) x
    -- review M2c-6b-2a (M2, T1): a line held as a suspected duplicate and released is read as the kind it was released
    -- as (bank_duplicate_resolution, by its key), as the job reads it (coalesce(released_kind, kind))
    left join lateral (select r.released_kind from public.bank_duplicate_resolution r
                       where r.bank_transaction_id = x.id and r.decision = 'released' offset 0) dr on true
    where v.organization_id = p_organization_id and x.booking_date < v_bd2
      and (coalesce(dr.released_kind, x.kind) = 'transfer_out'
           or (x.direction = 'debit' and x.end_to_end_id is null and x.payment_info_id ~ '^TF-[0-9]{4}-[0-9]{6,}-[0-9]+$')
           or (x.direction = 'credit' and coalesce(dr.released_kind, x.kind) = 'return'
               and coalesce(x.original_end_to_end_id, x.end_to_end_id) ~ '^(RMT|SWP)[0-9A-F]{12}$')
           -- M2c-6b-2a (plan §2.6; the inventory): an entry kept unsplit holding ours, a credit naming our lot, an own or
           -- a client's credit carrying our RMT/SWP id (S16), and (review M2, T1: the plan's clause, restored — a held
           -- line released as a return is no `return` by its own kind) the returns the job leaves for ops' booking
           or x.unsplit_ours > 0
           or (x.direction = 'credit' and private.names_our_lot(x.bank_account_id, x.payment_info_id))
           or (coalesce(dr.released_kind, x.kind) in ('own_transfer_in', 'client_transfer_in')
               and coalesce(x.original_end_to_end_id, x.end_to_end_id) ~ '^(RMT|SWP)[0-9A-F]{12}$')
           or v.reason in ('unplanned_payout_return', 'return_debit_pending'))
      and not exists (select 1 from public.bank_line_booking k where k.bank_transaction_id = x.id offset 0)
      and not exists (select 1 from public.bank_debit_link k where k.bank_transaction_id = x.id and k.kind <> 'explained'
                      offset 0)
    union all
    -- M2c-6b-2c (plan §4.2; critic2 ML-7): an other debit without our reference a transfer of ours may be (rule 3b's
    -- probe), not booked nor linked, with no review (counted above), by bank_transaction_other_debit_idx; p0 when an
    -- in-flight candidate's run has a positive live line past its latest execution date
    select x.id, x.bank_account_id, x.currency, x.amount_minor, x.booking_date, 'payout_amount_match', c.p0
    from (select q.id, q.bank_account_id, q.currency, q.amount_minor, q.booking_date, q.direction, q.unsplit_ours
          from public.bank_transaction q
          where q.organization_id = p_organization_id and q.kind = 'other_debit' and q.booking_date < v_bd2
          offset 0) x
    cross join lateral (select count(*) as n,
                               coalesce(bool_or(c.cand = 'i' and exists (
                                 select 1
                                 from (select q.amount_minor, q.released, q.latest_execution_date
                                       from public.remittance_line q where q.run_id = c.run_id offset 0) rl
                                 where rl.amount_minor > 0 and not rl.released
                                   and rl.latest_execution_date < v_today)), false) as p0
                        from private.transfer_line_candidates(x.id, private.transfer_line_class(x.id)) c) c
    where x.direction = 'debit' and x.unsplit_ours is null and c.n > 0
      and not exists (select 1 from public.bank_debit_review v where v.bank_transaction_id = x.id offset 0)
      and not exists (select 1 from public.bank_line_booking k where k.bank_transaction_id = x.id offset 0)
      and not exists (select 1 from public.bank_debit_link k where k.bank_transaction_id = x.id offset 0)
    ) x
    group by x.bank_account_id, x.currency
    union all
    -- the servicer's settled share on the dedicated account for more than two business days, no sweep ordered or in
    -- a file (§13 #8): −Σ4679 > 0 three business days ago and today
    select 'servicer_funds_unswept', 'servicer', null, s.currency, (-s.now_owed)::bigint, null, null,
           jsonb_build_object('due_to_servicer_minor', s.now_owed::text, 'as_of', v_bd3)
    from (select la.currency, sum(lp.amount_minor) as now_owed,
                 coalesce(sum(lp.amount_minor) filter (where lp.effective_date <= v_bd3), 0) as then_owed
          from public.ledger_account la join public.ledger_posting lp on lp.ledger_account_id = la.id
          where la.organization_id = p_organization_id and la.book = 'due_to_servicer'
          group by la.currency) s
    where s.now_owed < 0 and s.then_owed < 0
      -- (M2c-7f-3) by the servicer's text key
      and not exists (select 1 from private.servicer_flight(p_organization_id, s.currency, 'sweep',
                                                            array['ordered', 'in_file']))
    union all
    -- a top-up ordered more than one business day ago, its credit not booked yet
    select 'top_up_pending', 'bank_transfer', t.id, t.currency, t.amount_minor, 1,
           v_today - (t.created_at at time zone 'Europe/Paris')::date,
           jsonb_build_object('end_to_end_id', t.end_to_end_id, 'bank_account_id', t.creditor_bank_account_id)
    -- (M2c-7f-3) by the servicer's text key per currency of its accounts
    from all_cur c
    cross join lateral private.servicer_flight(p_organization_id, c.currency, 'top_up', array['ordered', 'in_file']) t
    where (t.created_at at time zone 'Europe/Paris')::date < v_bd2) u;
end;
$$;


------------------------------------------------------------------------------------------
-- 5: the pooled accounts' insert, every unique index its arbiter
------------------------------------------------------------------------------------------

-- private.ledger_post_set, redefined from 20261203090000_close_out_fixes.sql (line 521; same signature and settings —
-- SECURITY DEFINER, search_path '' —, its grants restated below). M2c-7f-3 (item 5; ADR-0014 « M2c-7f-2 », Left open):
-- the pooled accounts' insert does nothing on a conflict with any unique index of ledger_account (no conflict target):
-- ledger_account_pooled_key_uq (M2c-7f-2: the dimension's key, one-to-one with ledger_account_pooled_uq's eight
-- columns) is then an arbiter beside ledger_account_pooled_uq. Inferred from the eight columns, only the latter was:
-- two sessions creating the same pooled account at once, the one second to the key index raised unique_violation
-- instead of finding the account (test_close_out_carried_integration.py). The same accounts (the two indexes hold the
-- same pooled accounts, under the same equality; the primary key is a new uuid, a receivable is not among these rows).
-- Nothing else changes.

create or replace function private.ledger_post_set()
returns table (entry_no integer, entry_id uuid, created boolean)
language plpgsql
security definer
set search_path = ''
as $$
#variable_conflict use_column
declare
  v_bad text;
begin
  -- Entries with their derived scope, in our own working table.
  drop table if exists pg_temp._lps_e;
  create temp table _lps_e on commit drop as
  select e.entry_no, e.organization_id, e.entry_type, e.effective_date, e.idempotency_key, e.account_id,
         e.client_organization_id as given_client, coalesce(a.client_organization_id, e.client_organization_id) as client_organization_id,
         e.payment_id, e.source_type, e.source_id, nullif(btrim(e.reason), '') as reason, e.engine_version, e.inputs_hash,
         a.organization_id as account_organization_id, a.status as account_status, a.portfolio_id,
         a.currency as account_currency, own.servicing_start, o.owner_organization_id,
         t.allowed_books, t.requires_reason, p.organization_id as payment_organization_id, p.currency as payment_currency,
         gen_random_uuid() as id
  from pg_temp._lps_entry e
  left join public.account a on a.id = e.account_id
  left join (select o.account_id, min(o.valid_from) as servicing_start from public.claim_ownership_period o
             where o.account_id in (select x.account_id from pg_temp._lps_entry x where x.account_id is not null)
             group by o.account_id) own on own.account_id = e.account_id
  left join public.claim_ownership_period o on o.account_id = e.account_id and o.valid_from <= e.effective_date
    and (o.valid_to is null or o.valid_to > e.effective_date)
  left join public.ledger_entry_type t on t.code = e.entry_type
  left join public.payment p on p.id = e.payment_id;
  analyze pg_temp._lps_e;

  drop table if exists pg_temp._lps_l;
  create temp table _lps_l on commit drop as
  select l.entry_no, l.line_no, l.book, l.amount_minor, l.currency, l.claim_item_id, l.component, l.bank_account_id,
         e.organization_id, e.entry_type,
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
                             'client_payment_dedicated', 'client_refund_own', 'advance_write_off')
     or e.allowed_books is null;
  if v_bad is not null then
    raise exception 'ledger: entry % has a type that cannot be posted here', v_bad using errcode = 'LG006';
  end if;
  select min(e.entry_no::text) into v_bad from pg_temp._lps_e e
  where e.effective_date is null or e.effective_date > private.paris_today()
     or (e.requires_reason and e.reason is null)
     or e.idempotency_key !~ '^[A-Za-z0-9:._#-]{8,200}$'
     or (e.entry_type in ('allocation', 'forward', 'cash_out')) <> (e.payment_id is not null)
     or (e.account_id is not null) <> (e.entry_type in ('allocation', 'netting'))
     -- the client is given for the entries without an account that concern one: a forward, and the M2c entries
     -- with a client line (4670, 4111, 4112, 7060, (M2c-7c-1) 419); never for the others — (M2c-7c-1) but a client's
     -- payment, which names its client whatever it settles (a recovery alone posts 7714, a pooled book)
     or (e.given_client is not null and e.account_id is null
         and e.entry_type not in ('client_payment_own', 'client_payment_dedicated')
         and not exists (select 1 from pg_temp._lps_l l where l.entry_no = e.entry_no
                           and l.book in ('client_payable', 'commission_receivable', 'client_advance_receivable', 'servicer_revenue',
                                          'client_credit_owed')))
     or (e.given_client is not null and e.entry_type in ('allocation', 'netting'));
  if v_bad is not null then
    raise exception 'ledger: entry % needs a past date, its reason, a valid key, and the account or payment its type requires',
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
  left join public.claim_item i on i.id = l.claim_item_id
  where l.book in ('debtor_receivable', 'owner_claim')
    and (l.currency <> e.account_currency
         or (l.book = 'debtor_receivable' and i.account_id is distinct from e.account_id));
  if v_bad is not null then
    raise exception 'ledger: claim line % must name an item of its entry''s account, in the account''s currency', v_bad
      using errcode = 'LG002';
  end if;

  -- Clients, bank accounts and payments belong to the servicer (LG002).
  select min(e.entry_no::text) into v_bad from pg_temp._lps_e e
  where (e.client_organization_id is not null and not exists (
           select 1 from public.organization o
           where o.id = e.client_organization_id and o.servicer_organization_id = e.organization_id))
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
        where e.entry_type in ('allocation', 'forward', 'cash_out', 'netting')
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
  from pg_temp._lps_l l where l.book = 'debtor_receivable'
  on conflict (claim_item_id, component) do nothing;
  insert into public.ledger_account (organization_id, book, currency, client_organization_id, owner_organization_id,
                                     portfolio_id, component, bank_account_id)
  select distinct l.organization_id, l.book, l.currency, l.client_organization_id, l.owner_organization_id,
         l.portfolio_id, l.component, l.bank_account_id
  from pg_temp._lps_l l where l.book <> 'debtor_receivable'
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
        from pg_temp._lps_l l where l.book <> 'debtor_receivable') d;

  -- (M2c-7f-2) a receivable line's account by its own key (ledger_account_receivable_uq: item, component), one probe
  -- per line: joined, stale statistics hashed the whole of ledger_account — every servicer's accounts — at each call
  drop table if exists pg_temp._lps_x;
  create temp table _lps_x on commit drop as
  select l.entry_no, l.line_no, l.amount_minor, l.currency,
         coalesce(case when l.book = 'debtor_receivable' then
                    (select r.id from public.ledger_account r
                     where r.claim_item_id = l.claim_item_id and r.component = l.component) end,
                  d.ledger_account_id) as ledger_account_id
  from pg_temp._lps_l l
  left join pg_temp._lps_dim d on l.book <> 'debtor_receivable' and d.organization_id = l.organization_id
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
         encode(sha256(convert_to(jsonb_build_object(
           'type', e.entry_type,
           'effective_date', e.effective_date,
           'account_id', e.account_id,
           'client_organization_id', e.client_organization_id,
           'payment_id', e.payment_id,
           'source', jsonb_build_array(e.source_type, e.source_id),
           'reason', e.reason,
           'engine', jsonb_build_array(e.engine_version, e.inputs_hash),
           'lines', c.lines)::text, 'UTF8')), 'hex') as request_hash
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
                                     source_id, reason, engine_version, inputs_hash)
    select e.id, e.organization_id, e.client_organization_id, e.portfolio_id, e.account_id, e.entry_type,
           e.effective_date, h.line_count, e.idempotency_key, h.request_hash, e.payment_id, e.source_type,
           e.source_id, e.reason, e.engine_version, e.inputs_hash
    from pg_temp._lps_e e join pg_temp._lps_h h on h.entry_no = e.entry_no
    order by e.entry_no
    on conflict (organization_id, idempotency_key) do nothing
    returning id
  )
  insert into pg_temp._lps_new select ins.id from ins;

  -- A key already used: the same request returns its entry, another request is refused.
  select min(e.idempotency_key) into v_bad
  from pg_temp._lps_e e
  join pg_temp._lps_h h on h.entry_no = e.entry_no
  join public.ledger_entry x on x.organization_id = e.organization_id and x.idempotency_key = e.idempotency_key
  where not exists (select 1 from pg_temp._lps_new n where n.id = e.id) and x.request_hash <> h.request_hash;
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
  left join public.ledger_entry x on n.id is null and x.organization_id = e.organization_id
    and x.idempotency_key = e.idempotency_key
  order by e.entry_no;
end;
$$;


------------------------------------------------------------------------------------------
-- 6: the night's client list of I18 by the servicer's key, fenced
------------------------------------------------------------------------------------------

-- private.run_remittance_runs_checks, redefined from 20261128090000_declarations_statement.sql (line 1186; same
-- signature and settings — SECURITY DEFINER, search_path '', enable_seqscan off —, its grants restated below).
-- M2c-7f-3 (item 6; ADR-0014 « M2c-7f-1 », Left open, the invoice near tie): I18's list of the servicer's clients
-- (« settlement_ledger ») reads the servicer's invoices by its key alone in a fence, the distinct taken above it.
-- Written as « select distinct client_organization_id … where organization_id = … », the read could be served by
-- commission_invoice_client_idx read whole in its order (every servicer's invoices, the servicer's on the row) — a
-- plan priced within the planner's noise of the keyed one under 7c-1's plant: CI's order took it once (PR #53:
-- 12,031 rows against 10,061); which plan wins follows the table's and its indexes' pages, which the earlier tests'
-- rolled-back plants leave at any size (at SSD page costs, random_page_cost 1.1, taken in some states, not in others).
-- With hash and sort priced out it is always taken, and the fence leaves no such plan
-- (test_close_out_reads_integration.py, TIE_PLANT). The same clients. Nothing else changes.

create or replace function private.run_remittance_runs_checks(p_check_run_id uuid, p_organization_id uuid,
                                                              p_today date default null)
returns void
language plpgsql
security definer
set search_path = ''
set enable_seqscan = off
as $$
declare
  v_today date := coalesce(p_today, private.paris_today());
  v_since timestamptz;      -- the previous check run of the servicer
  v_full boolean;           -- I16 over every run (Sundays, or the first check run), else over the runs changed lately
  v_failures timestamptz;   -- the schedule's failures reported from (at least the last 24 hours)
  v_proc uuid[];            -- (M2c-7d-3 review round 1, CC-1) the servicer's clients with a proceeding or a liquidation
  v_evt uuid[];             -- (M2c-7d-3 review round 2) the servicer's clients with any event in effect
begin
  select max(c.started_at) into v_since from public.payment_check_run c
  where c.organization_id = p_organization_id and c.id <> p_check_run_id and c.finished_at is not null;
  v_full := v_since is null or extract(isodow from v_today) = 7;
  v_failures := least(coalesce(v_since, clock_timestamp()), clock_timestamp() - interval '24 hours');
  -- (M2c-7d-3 review round 1, CC-1) the servicer's clients with a proceeding or a liquidation in effect today, read once
  -- (as run_advance_checks' v_proc: the servicer's clients by organization_servicer_idx, each one's events by
  -- client_status_event_client_idx, fenced): invoice_overdue asks private.invoice_to_declare for their invoices only.
  -- (Review round 2) in the same pass, those with any event in effect (v_evt): a debit withholds a set-off only for
  -- them (private.runs_with_client_events), and events are never deleted — invoice_overdue reads their invoices whose
  -- set-off the debit withheld
  select coalesce(array_agg(o.id order by o.id) filter (where x.proc), '{}'), coalesce(array_agg(o.id order by o.id), '{}')
    into v_proc, v_evt
  from (select q.id from public.organization q where q.servicer_organization_id = p_organization_id offset 0) o
  cross join lateral (select bool_or(e.kind in ('proceeding_opened', 'liquidation')) as proc
                      from (select e.kind from public.client_status_event e
                            where e.client_organization_id = o.id and e.effective_date <= v_today offset 0) e) x
  where x.proc is not null;

  -- Review round 2 (ld2-named-debit-returned-after-booking; CPCE-08), rounds 3 and 4, M2c-6b-3b part 1: a booked run
  -- whose payout chain holds a payout cancelled out of a downloaded file (a re-issue's run, or one booked by its late
  -- predecessor) gets its R124-6 rows at the date its chain paid the client and stayed paid
  -- (private.remittance_chain_paid: every execution and return of the chain, each counted for the transfer it names).
  -- Keyed: the servicer's cancelled filed transfers by bank_transfer_cancelled_filed_idx, each run, chain and line by key.
  -- M2c-6b-3b part 2: the runs this branch judges are read by private.remittance_booked_chain_runs (its CTEs bc and
  -- bp moved there verbatim), which the alert « remittance_breach_held » below reads too: one rule for the rows and
  -- their alert.
  -- M2c-6b-3b part 3 (founder question 3 of « M2c-6b-3b part 2 », its default): read once each — the booked chained
  -- runs into pg_temp._rc_runs, and every line due at each run's date with what its hold found into pg_temp._rc_lines
  -- (private.remittance_chain_judged: private.remittance_chain_rows' lines, unfiltered, each with its date's
  -- coverage, waiting, expired and the possible debits judged on). The rows are those lines whose holds pass, as
  -- before; the alert below reads the same two tables instead of reading the runs and the holds' facts again.
  drop table if exists pg_temp._rc_runs;
  create temp table _rc_runs on commit drop as
  select * from private.remittance_booked_chain_runs(p_organization_id);
  create index on pg_temp._rc_runs (run_id);
  drop table if exists pg_temp._rc_lines;
  create temp table _rc_lines on commit drop as
  select p.run_id, x.ledger_entry_id, x.payment_id, x.deadline, x.latest_execution_date, x.kind, x.covered, x.waiting,
         x.expired, x.lines
  from pg_temp._rc_runs p
  cross join lateral private.remittance_chain_judged(p.run_id, p.paid_on, p.chain_paid, p.paying, null, v_today,
                                                     true) x;
  create index on pg_temp._rc_lines (run_id, latest_execution_date);
  insert into public.remittance_deadline_breach (organization_id, client_organization_id, ledger_entry_id, payment_id,
                                                 run_id, deadline, latest_execution_date, requested_execution_date,
                                                 late_reason, blocked_reason)
  select p.organization_id, p.client_organization_id, l.ledger_entry_id, l.payment_id, l.run_id, l.deadline,
         l.latest_execution_date, p.requested_execution_date, p.late_reason,
         case when l.expired then 'debit_unbooked' when l.kind = 'payout_returned' then 'payout_returned' end
  from pg_temp._rc_lines l
  cross join lateral (select r.organization_id, r.client_organization_id, r.requested_execution_date, r.late_reason
                      from pg_temp._rc_runs r where r.run_id = l.run_id limit 1) p
  where l.covered and not l.waiting
  on conflict (ledger_entry_id) do nothing;

  with dl as materialized (     -- the collections waiting, of files under a mandate with terms (review legal#2)
    select * from private.pending_item_deadlines(p_organization_id) d where d.monitored),
  ol as materialized (          -- the collections of runs approved or sent, not debited by their date (legal#3)
    select * from private.inflight_overdue_lines(p_organization_id, v_today)),
  ua as materialized (          -- money matched to a file, not allocated (legal#7, perf#0)
    select * from private.unallocated_payment_deadlines(p_organization_id)),
  -- M2c-6b-3b part 2 (CPCE-08; founder question 2 of « M2c-6b-3b part 1 », its default): the booked runs of a chain
  -- whose R124-6 rows the holds keep back — read after the first statement above wrote the rows that are due, so a
  -- run whose row is written raises nothing.
  -- M2c-6b-3b part 3 (founder question 3 of « M2c-6b-3b part 2 », its default): the same alert as
  -- private.remittance_breach_held (part 2's reading, kept as the standalone one the tests compare it with), read from
  -- what the booked branch above recorded instead of a second pass: its runs (pg_temp._rc_runs) and its lines with
  -- their holds' findings (pg_temp._rc_lines); and the uncovered days once per account and window, not once per run.
  -- hl: the lines due at each run's date that still have no row, each with the date it is held to (the booked
  -- branch's own: its latest execution date, or the one-month date of a delay that cannot be met)
  hl as materialized (
    select c.run_id, c.ledger_entry_id, c.latest_execution_date as latest, x.amount_minor
    from pg_temp._rc_lines c
    cross join lateral (select y.amount_minor from public.remittance_line y
                        where y.ledger_entry_id = c.ledger_entry_id and not y.released offset 0) x
    where not exists (select 1 from public.remittance_deadline_breach b where b.ledger_entry_id = c.ledger_entry_id
                      offset 0)),
  -- he: per run with such a line, once: its paying account and e0, the earliest execution date of its chain's
  -- transfers handed out (an item of a file downloaded at least once)
  he as materialized (
    select k.run_id, e.account, e.e0
    from (select distinct h.run_id from hl h) k
    cross join lateral (select r.transfer_id from pg_temp._rc_runs r where r.run_id = k.run_id limit 1) t
    cross join lateral (
      select (select q.debtor_bank_account_id from public.bank_transfer q where q.id = t.transfer_id) as account,
             (select min(i.execution_date)
              from private.transfer_chain(t.transfer_id) c
              cross join lateral (select q.file_id, q.execution_date from public.transfer_file_item q
                                  where q.transfer_id = c.transfer_id offset 0) i
              cross join lateral (select ff.download_count from public.transfer_file ff where ff.id = i.file_id
                                  offset 0) ff
              where ff.download_count > 0) as e0) e),
  -- hk: per run and date held to: the window [least(e0, L), L], and the possible debits its hold judged on when the
  -- booked branch found the window covered
  hk as materialized (
    select k.run_id, k.latest, e.account, least(coalesce(e.e0, k.latest), k.latest) as d_from, f.covered as found,
           f.lines
    from (select distinct h.run_id, h.latest from hl h) k
    join he e on e.run_id = k.run_id
    cross join lateral (select c.covered, c.lines from pg_temp._rc_lines c
                        where c.run_id = k.run_id and c.latest_execution_date = k.latest limit 1) f),
  -- hw: per paying account and window, once: covered now (private.statement_covers), else the business days no
  -- imported statement covers yet (each read alone; none named: the balances' break)
  hw as materialized (
    select k.account, k.d_from, k.d_to, v.covered,
           case when not v.covered
                then array(select g.d::date
                           from generate_series(k.d_from, k.d_to, interval '1 day') g (d)
                           where private.is_business_day(g.d::date)
                             and not private.statement_covers(k.account, g.d::date, g.d::date)
                           order by 1) end as days
    from (select distinct h.account, h.d_from, h.latest as d_to from hk h) k
    cross join lateral (select coalesce(private.statement_covers(k.account, k.d_from, k.d_to), false) as covered
                        offset 0) v),
  -- hf: per run and date held to, the window's facts — the waiting lines named only when the window is covered and
  -- was so when the booked branch judged it (else the facts moved meanwhile: the next check judges the run again)
  hf as materialized (
    select h.run_id, h.latest, w.covered, w.days,
           case when w.covered and h.found then h.lines else '[]'::jsonb end as lines
    from hk h
    join hw w on w.account is not distinct from h.account and w.d_from = h.d_from and w.d_to = h.latest),
  -- hwl: the lines a covered date waits on: each once, with a transfer it may be the debit of. Review round 1
  -- (dt3-race-alert-for-run-paid-on-time): never a line booked or linked since the booked branch judged it — read
  -- again here by key (as private.transfer_debit_lines reads it): the alert never asks ops to book a booked line
  hwl as materialized (
    select distinct on (f.run_id, (v.v ->> 1)::uuid)
           f.run_id, (v.v ->> 1)::uuid as line_id, (v.v ->> 2)::date as line_date, (v.v ->> 0)::uuid as transfer_id
    from hf f
    cross join lateral jsonb_array_elements(f.lines) v (v)
    where f.covered
      and not exists (select 1 from public.bank_line_booking k where k.bank_transaction_id = (v.v ->> 1)::uuid
                      offset 0)
      and not exists (select 1 from public.bank_debit_link l where l.bank_transaction_id = (v.v ->> 1)::uuid
                      offset 0)
    order by f.run_id, (v.v ->> 1)::uuid, (v.v ->> 2)::date, (v.v ->> 0)::uuid),
  hs as materialized (
    select l.run_id, sum(l.amount_minor) as amount, count(*) as n, min(l.latest) as earliest,
           max(v_today - l.latest) as oldest,
           (array_agg(l.ledger_entry_id order by l.ledger_entry_id))[1:50] as ids
    from hl l group by l.run_id),
  -- Review round 1 (cost-1): each run's days and waiting lines aggregated once per run and joined to it by key —
  -- never a scan of hf or hwl per run. hd: the days no statement covers, each once, in order (the first 31 named), how
  -- many, the last of them (dt3-csv-hint-last-day-not-named: the day to export past, also beyond the 31 named), and a
  -- window whose every day is covered but whose balances do not follow (the break)
  hd as materialized (
    select f.run_id,
           array_agg(distinct u.d order by u.d) filter (where u.d is not null) as days,
           count(distinct u.d) as n, max(u.d) as last,
           coalesce(bool_or(not f.covered and cardinality(f.days) = 0), false) as brk
    from hf f
    left join lateral unnest(f.days) u (d) on true
    group by f.run_id),
  -- hwa: the waiting lines, numbered per run by date and id; the first 10 named with their amount and the transfer each
  -- may be the debit of (read by key for those only), all of them counted
  hwr as materialized (
    select w.run_id, w.line_id, w.line_date, w.transfer_id,
           row_number() over (partition by w.run_id order by w.line_date, w.line_id) as rn,
           count(*) over (partition by w.run_id) as n
    from hwl w),
  hwa as materialized (
    select r.run_id, max(r.n) as n,
           jsonb_agg(jsonb_build_object('line_id', r.line_id, 'booking_date', r.line_date,
                                        'amount_minor', x.amount_minor::text, 'currency', x.currency,
                                        'end_to_end_id', tr.end_to_end_id)
                     order by r.line_date, r.line_id) as waiting
    from hwr r
    cross join lateral (select q.amount_minor, q.currency from public.bank_transaction q where q.id = r.line_id
                        offset 0) x
    cross join lateral (select q.end_to_end_id from public.bank_transfer q where q.id = r.transfer_id offset 0) tr
    where r.rn <= 10
    group by r.run_id),
  bh as materialized (
    select p.run_id, p.currency, s.amount::bigint as amount_minor, s.n::integer as line_count,
           s.oldest::integer as oldest_days,
           jsonb_build_object(
             'number', p.number,
             'judged_on', p.paid_on,
             'earliest_latest_execution_date', s.earliest,
             'uncovered_days', to_jsonb((coalesce(d.days, '{}'::date[]))[1:31]),
             'uncovered_count', coalesce(d.n, 0),
             'last_uncovered_day', d.last,
             'balance_break', coalesce(d.brk, false),
             'waiting', coalesce(a.waiting, '[]'),
             'waiting_count', coalesce(a.n, 0),
             'bound_days', private.transfer_debit_bound_days(),
             'ids', to_jsonb(s.ids)) as details
    from hs s
    cross join lateral (select r.run_id, r.currency, r.number, r.paid_on from pg_temp._rc_runs r
                        where r.run_id = s.run_id limit 1) p
    left join hd d on d.run_id = s.run_id
    left join hwa a on a.run_id = s.run_id),
  -- I21: a positive collection not paid by its latest execution date — one month after E when its mandate's delay
  -- cannot be met (review legal#1) — writes a breach row, once; one the calendar cannot place has no date to hold it
  -- to (its alert below)
  waiting_breach as (
    insert into public.remittance_deadline_breach (organization_id, client_organization_id, ledger_entry_id, payment_id,
                                                   run_id, deadline, latest_execution_date, blocked_reason)
    select p_organization_id, d.client_organization_id, d.ledger_entry_id, d.payment_id, d.draft_run_id,
           d.check_deadline, d.check_latest_execution_date,
           -- M2c-6b-1 (Q7's default, OQ-36): an item paid again after its payout came back keeps its lines' date, and
           -- its breach is recorded « bloqué : virement revenu impayé »
           case when exists (select 1 from private.remittance_pending q where q.ledger_entry_id = d.ledger_entry_id
                               and q.kind = 'payout_returned') then 'payout_returned' end
    from dl d where not d.out_of_horizon and d.check_latest_execution_date < v_today
    on conflict (ledger_entry_id) do nothing),
  -- … and so does a collection whose run was approved but whose payout is not debited by then (§9.2: paid means
  -- debited). M2c-6b-1 (plan §2.5 [critic]): « paid » is the bank's debit date, often imported a day later, and the
  -- table is append-only — so the row is written only once the paying account's statements cover that date
  -- (private.statement_covers) and show no debit of the payout, nor a line not booked yet that could be it (its
  -- PmtInf's batch line whatever its amount, a line of its amount with neither reference: review legal-texts#2); until
  -- then the alert below only. A payout never handed out to the bank (still ordered, or in a file nobody downloaded)
  -- is not paid whatever the statements: its row is written at once. A late debit booked later writes its row at the
  -- booking (private.bank_booking_post_rows).
  -- M2c-6b-3a-2 (I; CPCE-08): a run whose transfer re-issues another (its predecessor cancelled with a downloaded
  -- file) or is itself cancelled (refused by the bank, cancelled alone: the run still approved or sent) is proven unpaid
  -- at L only once the statements cover [e0, L] — e0 the earliest execution date of its chain's transfers that were in
  -- a file downloaded at least once, whether or not the re-issue itself was handed out — and no such transfer may have
  -- been debited by L (private.transfer_debit_suppression(x, L, today) not 'waiting': its own id, its PmtInf's batch
  -- lines, a line of its amount without our references or to its payee, dated up to L, not booked nor linked — a line
  -- dated after L never holds the row back, the payment being certainly late); 'expired' writes the row « bloqué :
  -- débit possible non comptabilisé ». A predecessor's late debit may have paid the run on time: written at once, the
  -- append-only row would be false (its booking writes none, on conflict). Other runs keep the two branches below.
  -- Review round 1 (LD-1): nor ever while a debit naming a chain transfer by our references (its own id, a detail of an
  -- entry kept unsplit, its PmtInf's batch line that can hold it), dated by L, waits unbooked — that transfer was
  -- executed on time; 'expired' is for lines that only may be its debit. Its booking (the late predecessor, or the
  -- re-issue's own debit) then writes the true row at its date. Review round 4 (CPCE-08): « executed on time » is the
  -- one rule over the chain (private.remittance_chain_paid): the chain paid the client by L and stayed paid — a
  -- transfer whose every execution came back (its return unflagged included) paid nothing, one executed more often
  -- than it came back stays paid.
  -- M2c-6b-3b part 1 review round 1 (chain-holds-snapshot-race; CPCE-08): the rule above, unchanged, judged by
  -- private.remittance_inflight_judge on facts read in one snapshot (the run still in flight, its transfer, the
  -- coverage, the chain's paid date, the lines that may be a debit) — no longer this statement's snapshot beside the
  -- suppression's own later reads, between which ops' booking of the run's on-time debit without our references (or an
  -- import) could land and the append-only row be written for a run paid on time — a proof resting on the options
  -- asked after that snapshot standing only if the facts read again afterwards have not moved. Every run in flight,
  -- chained or not (the in-flight branch of a run with no other transfer included: production since 6b-2c).
  olc as materialized (
    select k.run_id, k.latest_execution_date, j.proven, j.debit_unbooked
    from (select distinct o.run_id, o.latest_execution_date from ol o where not o.out_of_horizon) k
    cross join lateral private.remittance_inflight_judge(k.run_id, k.latest_execution_date, v_today) j),
  inflight_breach as (
    insert into public.remittance_deadline_breach (organization_id, client_organization_id, ledger_entry_id, payment_id,
                                                   run_id, deadline, latest_execution_date, requested_execution_date,
                                                   late_reason, blocked_reason)
    select p_organization_id, o.client_organization_id, o.ledger_entry_id, o.payment_id, o.run_id, o.deadline,
           o.latest_execution_date, o.requested_execution_date, o.late_reason,
           -- M2c-6b-2c (plan §4.2, Q14's default): « bloqué : débit possible non comptabilisé »; else a returned
           -- payout paid again (Q7, review legal-texts#1): its line's kind, by the item's live line
           case when c.debit_unbooked then 'debit_unbooked'
                when (select x.kind from public.remittance_line x
                      where x.ledger_entry_id = o.ledger_entry_id and not x.released) = 'payout_returned'
                then 'payout_returned' end
    from ol o
    join olc c on c.run_id = o.run_id and c.latest_execution_date = o.latest_execution_date and c.proven
    where not o.out_of_horizon
    on conflict (ledger_entry_id) do nothing)
  insert into public.payment_check_result (run_id, organization_id, code, severity, subject_type, subject_id, currency,
                                           amount_minor, count, oldest_days, details)
  select p_check_run_id, p_organization_id, u.code, u.severity, u.subject_type, u.subject_id, u.currency,
         u.amount_minor, u.count, u.oldest_days, coalesce(u.details, '{}')
  from (
  -- (I14 is in run_payment_checks)
  -- I15: an item both waiting and in a live line
  select 'remittance_item_twice'::text, 'violation'::text, 'ledger_entry'::text, q.ledger_entry_id, q.currency::char(3),
         q.amount_minor::bigint, null::integer, null::integer, '{}'::jsonb
  from private.remittance_pending q
  join public.remittance_line l on l.ledger_entry_id = q.ledger_entry_id and not l.released
  where q.organization_id = p_organization_id
  union all
  -- I16: a run's arithmetic — gross = Σ lines, N + D = gross, N ≥ 0, the payout = N, documents' HT plus what the
  -- run's credits absorbed of manual credit notes' waivers (M2c-5b) = Σ line commissions. A run's lines and totals are frozen once approved: each run is read in one pass over its lines, the
  -- runs changed since the previous check run (with a day's margin), every run on Sundays (review perf#5).
  select 'remittance_run_totals', 'violation', 'remittance_run', r.id, r.currency, r.gross_minor, null, null,
         jsonb_build_object('number', r.number, 'lines_minor', l.gross::text, 'documents_ht_minor', s.docs::text,
                            'absorbed_minor', s.absorbed::text, 'commission_minor', (l.charged + s.repriced)::text)
  from public.remittance_run r
  cross join lateral (select coalesce(sum(x.amount_minor), 0) as gross, count(*) as n,
                             coalesce(sum(x.commission_minor) filter (where x.commission_state = 'charged'), 0)
                               as charged
                      from public.remittance_line x where x.run_id = r.id) l
  cross join lateral (
    select (select coalesce(sum(i.ht_minor), 0) from public.commission_invoice i
            where i.run_id = r.id and i.reason = 'commission') as docs,
           (select coalesce(sum(x.commission_minor), 0) from public.remittance_line_repricing x
            where x.pricing_run_id = r.id and x.commission_state = 'charged') as repriced,
           (select t.amount_minor from public.bank_transfer t where t.id = r.transfer_id) as payout,
           -- what the run's credits absorbed of manual credit notes' waivers (M2c-5b: lines with no document)
           (select coalesce(sum(w.amount_minor), 0) from public.commission_waiver w
            where w.run_id = r.id and w.cause = 'absorbed') as absorbed) s
  where r.organization_id = p_organization_id and r.status in ('approved', 'sent', 'booked', 'cancelled')
    and r.approved_at is not null and (v_full or r.updated_at > v_since - interval '1 day')
    and (l.gross <> r.gross_minor or l.n <> r.line_count or r.net_minor < 0
         or r.net_minor + r.settlement_minor <> r.gross_minor or s.docs + s.absorbed <> l.charged + s.repriced
         or (r.status <> 'cancelled' and r.net_minor > 0 and s.payout is distinct from r.net_minor)
         or (r.net_minor = 0 and r.transfer_id is not null))
  union all
  -- I22 (M2c-5b): each (file, tier key) whose state changed since the previous check run (with a day's margin): what
  -- its invoices still charge plus the waivers they hold is the commission charged, the waivers its state's, none below
  -- 0 (the engine's input: the prepare refuses a key that breaks it; keyed per key)
  select 'commission_key_state', 'violation', 'account', c.account_id, 'EUR',
         (o.open_minor + o.waived_minor - s.commission_minor)::bigint, null, null,
         jsonb_build_object('tier_key', c.tier_key, 'commission_minor', s.commission_minor::text,
                            'open_minor', o.open_minor::text, 'waived_minor', o.waived_minor::text,
                            'state_waived_minor', s.waived_minor::text)
  from (select distinct k.account_id, k.tier_key from public.remittance_key_state k
        where k.organization_id = p_organization_id
          and k.created_at > coalesce(v_since, '-infinity'::timestamptz) - interval '1 day') c
  cross join lateral (select k.commission_minor, k.waived_minor from public.remittance_key_state k
                      where k.account_id = c.account_id and k.tier_key = c.tier_key
                      order by k.seq desc limit 1) s
  cross join lateral private.commission_key_open(c.account_id, c.tier_key) o
  where o.open_minor + o.waived_minor <> s.commission_minor or o.waived_minor <> s.waived_minor or o.negative
  union all
  -- I17 numbering: per series and year, 1…n with no gap, the counter at n, dates never going back
  select 'invoice_numbering', 'violation', 'servicer', null, null, null, x.n::integer, null,
         jsonb_build_object('series', x.series, 'year', x.year, 'max_seq', x.mx, 'counter', c.last_seq,
                            'dates_back', x.back)
  from (select i.series, i.year, count(*) as n, max(i.seq) as mx, min(i.seq) as mn,
               bool_or(i.issue_date < i.prev_date) as back
        from (select y.*, lag(y.issue_date) over (partition by y.series, y.year order by y.seq) as prev_date
              from public.commission_invoice y where y.organization_id = p_organization_id) i
        group by i.series, i.year) x
  left join private.invoice_counter c on c.organization_id = p_organization_id and c.series = x.series
    and c.year = x.year
  where x.n <> x.mx or x.mn <> 1 or c.last_seq is distinct from x.mx or x.back
  union all
  -- I17 ledger: each document's entry is the document (4111 = TTC, 7060 = −HT)
  select 'invoice_ledger', 'violation', 'commission_invoice', i.id, i.currency, i.ttc_minor, null, null,
         jsonb_build_object('number', i.number, 'receivable_minor', e.receivable::text, 'revenue_minor', e.revenue::text)
  from public.commission_invoice i
  cross join lateral (
    -- the entry's postings by key first, then each one's account by key (plan robustness, ARCHITECTURE §4)
    select coalesce(sum(p.amount_minor) filter (where la.book = 'commission_receivable'), 0) as receivable,
           coalesce(sum(p.amount_minor) filter (where la.book = 'servicer_revenue'), 0) as revenue
    from (select q.amount_minor, q.ledger_account_id from public.ledger_posting q
          where q.entry_id = i.ledger_entry_id offset 0) p
    cross join lateral (select a.book from public.ledger_account a where a.id = p.ledger_account_id offset 0) la) e
  where i.organization_id = p_organization_id and (e.receivable <> i.ttc_minor or e.revenue <> -i.ht_minor)
  union all
  -- I18: per client, Σ open invoices − Σ refunds owed = 4111[c]; 44574 = Σ pending VAT of the documents (the client's
  -- and the servicer's pooled accounts by their indexes: 4111 has no portfolio, 44574 no claim item; review perf#2)
  select 'settlement_ledger', 'violation', 'client', y.client_organization_id, 'EUR', (y.ledger - y.docs)::bigint, null,
         null, jsonb_build_object('documents_minor', y.docs::text, 'ledger_minor', y.ledger::text)
  from (select c.client_organization_id,
               coalesce((select sum(private.document_open(i.id) * case i.kind when 'invoice' then 1 else -1 end)
                         from public.commission_invoice i where i.client_organization_id = c.client_organization_id),
                        0) as docs,
               coalesce((select sum(p.amount_minor) from public.ledger_account la
                         join public.ledger_posting p on p.ledger_account_id = la.id
                         where la.book = 'commission_receivable' and la.client_organization_id = c.client_organization_id
                           and la.portfolio_id is null),
                        0) as ledger
        -- (M2c-7f-3, item 6) the servicer's clients by its key alone, in a fence: no order is asked of the read, so
        -- commission_invoice_client_idx (no condition of it) can never serve it whole in its order — the near tie with
        -- the servicer's key that read every servicer's invoices (CI's order, PR #53; with hash and sort priced out,
        -- always)
        from (select distinct i.client_organization_id
              from (select q.client_organization_id from public.commission_invoice q
                    where q.organization_id = p_organization_id offset 0) i) c) y
  where y.docs <> y.ledger
  union all
  select 'vat_pending_ledger', 'violation', 'servicer', null, 'EUR', (v.ledger - v.docs)::bigint, null, null,
         jsonb_build_object('documents_minor', v.docs::text, 'ledger_minor', v.ledger::text)
  from (select coalesce((select sum(private.document_pending_vat(i.id)) from public.commission_invoice i
                         where i.organization_id = p_organization_id and i.kind = 'invoice'), 0) as docs,
               coalesce((select -sum(p.amount_minor) from public.ledger_account la
                         join public.ledger_posting p on p.ledger_account_id = la.id
                         where la.organization_id = p_organization_id and la.book = 'vat_pending'
                           and la.claim_item_id is null), 0) as ledger) v
  where v.docs <> v.ledger
  union all
  -- I21: collections waiting past the date they are held to (violation, per client)
  select 'remittance_deadline_breached', 'violation', 'client', d.client_organization_id, d.currency,
         sum(d.amount_minor)::bigint, count(*)::integer, max(v_today - d.check_latest_execution_date),
         jsonb_build_object('earliest_latest_execution_date', min(d.check_latest_execution_date),
                            'unmeetable', count(*) filter (where d.unmeetable),
                            'ids', (array_agg(d.ledger_entry_id order by d.check_latest_execution_date))[1:50])
  from dl d where not d.out_of_horizon and d.check_latest_execution_date < v_today
  group by d.client_organization_id, d.currency
  union all
  -- … whose mandate's delay could not be met (OQ-71: « délai intenable », an alert) while the month still runs
  select 'remittance_delay_unmeetable', 'alert', 'client', d.client_organization_id, d.currency,
         sum(d.amount_minor)::bigint, count(*)::integer, max(v_today - d.latest_execution_date),
         jsonb_build_object('earliest_latest_execution_date', min(d.latest_execution_date),
                            'one_month_latest_execution_date', min(d.check_latest_execution_date),
                            'ids', (array_agg(d.ledger_entry_id order by d.latest_execution_date))[1:50])
  from dl d
  where d.unmeetable and not d.out_of_horizon and d.latest_execution_date < v_today
    and d.check_latest_execution_date >= v_today
  group by d.client_organization_id, d.currency
  union all
  -- due soon (D-5 business days) and critical (D-1): per client, the earliest date (one month's for an unmeetable
  -- delay)
  select case when min(d.check_alert_critical_date) <= v_today then 'remittance_due_critical'
              else 'remittance_due_soon' end,
         'alert', 'client', d.client_organization_id, d.currency, sum(d.amount_minor)::bigint, count(*)::integer, null,
         jsonb_build_object('earliest_latest_execution_date', min(d.check_latest_execution_date))
  from dl d
  where not d.out_of_horizon and d.check_latest_execution_date >= v_today and d.check_alert_soon_date <= v_today
  group by d.client_organization_id, d.currency
  union all
  -- collections the business calendar cannot place (E before its horizon: long past any deadline; review nc#0)
  select 'remittance_deadline_not_computable', 'alert', 'client', d.client_organization_id, d.currency,
         sum(d.amount_minor)::bigint, count(*)::integer, null,
         jsonb_build_object('of', 'items', 'earliest_encaissement_date', min(d.encaissement_date),
                            'ids', (array_agg(d.ledger_entry_id order by d.encaissement_date))[1:50])
  from dl d where d.out_of_horizon
  group by d.client_organization_id, d.currency
  union all
  select 'remittance_deadline_not_computable', 'alert', 'remittance_run', o.run_id, o.currency,
         sum(o.amount_minor)::bigint, count(*)::integer, null,
         jsonb_build_object('of', 'lines', 'number', min(o.number),
                            'ids', (array_agg(o.ledger_entry_id order by o.ledger_entry_id))[1:50])
  from ol o where o.out_of_horizon
  group by o.run_id, o.currency
  union all
  select 'remittance_deadline_not_computable', 'alert', 'servicer', null, u.currency, sum(u.unallocated_minor)::bigint,
         count(*)::integer, null,
         jsonb_build_object('of', 'payments', 'earliest_encaissement_date', min(u.encaissement_date),
                            'ids', (array_agg(u.payment_id order by u.encaissement_date))[1:50])
  from ua u where u.out_of_horizon
  group by u.currency
  union all
  -- a run approved or sent whose payout is not debited by its lines' date (violation; review legal#3) …
  select 'remittance_payout_overdue', 'violation', 'remittance_run', o.run_id, o.currency, sum(o.amount_minor)::bigint,
         count(*)::integer, max(v_today - o.latest_execution_date),
         jsonb_build_object('number', min(o.number), 'earliest_latest_execution_date', min(o.latest_execution_date),
                            'requested_execution_date', min(o.requested_execution_date),
                            'ids', (array_agg(o.ledger_entry_id order by o.latest_execution_date))[1:50])
  from ol o where not o.out_of_horizon
  group by o.run_id, o.currency
  union all
  -- M2c-6b-3b part 2 (CPCE-08): a booked run whose payout chain holds another transfer, its payout standing, with lines
  -- late at the chain's paid date and no R124-6 row because the statements do not cover [least(e0, L), L] yet (the
  -- days named, or a break in the balances) or a line that may be another transfer's debit waits (the lines named):
  -- an operational safeguard, not a legal deadline — the row is written by the check that finds both holds passing,
  -- and the alert is then no longer raised
  select 'remittance_breach_held', 'alert', 'remittance_run', h.run_id, h.currency, h.amount_minor, h.line_count,
         h.oldest_days, h.details
  from bh h
  union all
  -- … or by the date it was ordered for (alert)
  select 'remittance_payout_not_executed', 'alert', 'remittance_run', r.id, r.currency, r.net_minor, null,
         v_today - r.requested_execution_date,
         jsonb_build_object('number', r.number, 'requested_execution_date', r.requested_execution_date,
                            'transfer_status', (select t.status from public.bank_transfer t where t.id = r.transfer_id))
  from public.remittance_run r
  where r.organization_id = p_organization_id and r.status in ('approved', 'sent')
    and r.requested_execution_date < v_today
    and not exists (select 1 from public.bank_transfer t where t.id = r.transfer_id and t.status = 'booked')
  union all
  -- a draft whose payout is blocked, with its reason and its deadline
  select 'payout_blocked', 'alert', 'remittance_run', r.id, r.currency, r.net_minor, null, null,
         jsonb_build_object('number', r.number, 'blockers', to_jsonb(r.blockers),
                            'earliest_latest_execution_date', r.earliest_latest_execution_date)
  from public.remittance_run r
  where r.organization_id = p_organization_id and r.status = 'draft' and r.net_minor > 0
    and cardinality(r.blockers) > 0
  union all
  -- a draft waiting more than one business day; one whose preparation failed at once (nothing retries it before
  -- « Actualiser »; review tests-ui#3)
  select 'draft_waiting', 'alert', 'remittance_run', r.id, r.currency, r.net_minor, null,
         private.business_days_between((coalesce(r.prepared_at, (r.last_failure ->> 'at')::timestamptz, r.known_at)
                                        at time zone 'Europe/Paris')::date, v_today),
         jsonb_build_object('number', r.number)
         || case when r.prepared_at is null
                 then jsonb_build_object('prepare_failed', true, 'failure_code', r.last_failure ->> 'code')
                 else '{}'::jsonb end
  from public.remittance_run r
  where r.organization_id = p_organization_id and r.status = 'draft'
    and ((r.prepared_at is not null
          and private.business_days_between((r.prepared_at at time zone 'Europe/Paris')::date, v_today) > 1)
         or (r.prepared_at is null and r.job is null and r.last_failure ->> 'step' = 'prepare'))
  union all
  -- an approval more than 2 business days after K (invoice_late)
  select 'invoice_late', 'alert', 'remittance_run', r.id, r.currency, r.invoice_ttc_minor, null, null,
         jsonb_build_object('number', r.number, 'known_at', r.known_at, 'approved_at', r.approved_at)
  from public.remittance_run r
  where r.organization_id = p_organization_id and r.invoice_late and r.approved_at > clock_timestamp() - interval '30 days'
  union all
  -- an invoice still open after the date it is paid by (§15 invoice_overdue; L441-10 II: penalties run from the next
  -- day): a due invoice, a cancellation's corrective invoice the next run did not set off in time (legal review #4,
  -- round 2; OQ-72), or a run's netted invoice whose plan left a remainder for the next run by its date (M2c-5 review
  -- legal#4; what its own run sets off is held to that run's payout by the payout checks above)
  -- (M2c-7d-3, plan §6.2.10 [critic] L9) never an invoice of a client in liquidation, nor one born before the opening of
  -- a client in a proceeding: to declare (claims_to_declare), never dunned (private.invoice_to_declare, by keys)
  select 'invoice_overdue', 'alert', 'commission_invoice', i.id, i.currency, o.open, null, v_today - i.due_date,
         jsonb_build_object('number', i.number, 'client_id', i.client_organization_id, 'settlement', i.settlement,
                            'due_date', i.due_date)
  from public.commission_invoice i
  cross join lateral (select private.document_open(i.id) as open) o
  where i.organization_id = p_organization_id and i.due_date is not null and i.due_date < v_today and o.open > 0
    -- (review round 1, CC-1) asked only for a client in a proceeding or a liquidation (v_proc): one call per such
    -- invoice, none for the others (the case keeps the order)
    and not case when i.client_organization_id = any (v_proc)
                 then private.invoice_to_declare(i.id, i.client_organization_id, v_today) else false end
  union all
  -- (M2c-7d-3 review round 2) a run's invoice its plan set off in full (no due date: paid with its run's payout) whose
  -- set-off the debit withheld — a mandate's end, a seizure (7d-2) —: still open after that day, which stands for its
  -- due date (private.invoice_withheld_on; the servicer's rule, OQ-92); the same exclusions. Only the clients with an
  -- event in effect (v_evt), their invoices by commission_invoice_client_idx (fenced), each one's withholding (no due
  -- date only), then its open part, by keys
  select 'invoice_overdue', 'alert', 'commission_invoice', i.id, i.currency, o.open, null, v_today - w.withheld_on,
         jsonb_build_object('number', i.number, 'client_id', i.client_organization_id, 'settlement', i.settlement,
                            'due_date', i.due_date, 'withheld_on', w.withheld_on)
  from unnest(v_evt) c (id)
  cross join lateral (select q.id, q.organization_id, q.client_organization_id, q.kind, q.currency, q.number,
                             q.settlement, q.due_date
                      from public.commission_invoice q where q.client_organization_id = c.id offset 0) i
  cross join lateral (select case when i.kind = 'invoice' and i.due_date is null
                                  then private.invoice_withheld_on(i.id) end as withheld_on offset 0) w
  cross join lateral (select case when w.withheld_on < v_today then private.document_open(i.id) end as open offset 0) o
  where i.organization_id = p_organization_id and w.withheld_on < v_today and o.open > 0
    and not case when i.client_organization_id = any (v_proc)
                 then private.invoice_to_declare(i.id, i.client_organization_id, v_today) else false end
  union all
  -- a refund owed to the client still unpaid 30 days after its credit note (M2c-5b review legal#0; an operating
  -- threshold, not a legal deadline): what a credit note gives back beyond what its invoices still owed is paid with a
  -- later run's payout (the plan's refunds); with no later run (no collection left, a proceeding, the mandate ended)
  -- nothing pays it until M2c-7's record_client_refund (design §16: an ops-ordered transfer from the own account).
  -- Credit notes that owed a refund at issue only, by their index; `planned_run`: a run in flight whose plan pays it.
  select 'credit_refund_owed', 'alert', 'commission_invoice', i.id, i.currency, o.open, null, v_today - i.issue_date,
         jsonb_build_object('number', i.number, 'client_id', i.client_organization_id, 'reason', i.reason,
                            'issue_date', i.issue_date,
                            'planned_run', (select r.number from public.remittance_run r
                                            where r.client_organization_id = i.client_organization_id
                                              and r.currency = i.currency and r.status in ('approved', 'sent')
                                              and exists (select 1 from jsonb_array_elements(
                                                                   coalesce(r.settlement_plan -> 'settles', '[]')) s
                                                          where s ->> 'document_id' = i.id::text)
                                            limit 1))
  from public.commission_invoice i
  cross join lateral (select private.document_open(i.id) as open) o
  where i.organization_id = p_organization_id and i.kind = 'credit_note' and i.issue_date < v_today - 30
    and exists (select 1 from public.commission_credit_correction c where c.credit_note_id = i.id and c.excess_minor > 0)
    and o.open > 0
  union all
  -- money matched to a client's file but not allocated (still in 4710) gets the same clock (OQ-26, compliance B7)
  select 'unallocated_deadline', 'alert', 'servicer', null, u.currency, sum(u.unallocated_minor)::bigint,
         count(*)::integer, null,
         jsonb_build_object('earliest_latest_execution_date', min(u.latest_execution_date),
                            'held', count(*) filter (where u.held),
                            'ids', (array_agg(u.payment_id order by u.latest_execution_date))[1:50])
  from ua u where not u.out_of_horizon and u.alert_soon_date <= v_today
  group by u.currency
  union all
  -- the hourly schedule could not create a client's draft, or read its candidates, or its job died (review nc#0)
  select 'remittance_schedule_failed', 'alert', 'servicer', null, null, null, count(*)::integer, null,
         jsonb_build_object('last_failed_at', max(f.failed_at),
                            'last_error', (array_agg(f.error order by f.failed_at desc))[1],
                            'codes', to_jsonb(array_agg(distinct f.code)),
                            'client_ids', to_jsonb(coalesce(array_agg(distinct f.client_organization_id)
                                                              filter (where f.client_organization_id is not null),
                                                            '{}')))
  from private.remittance_schedule_failure f
  where f.organization_id = p_organization_id and f.failed_at >= v_failures
  having count(*) > 0
  union all
  -- documents the job could not draw (M2c-5 review perf#2): each failure is recorded on its row and retried; until it
  -- is drawn, the alert names it with its last error
  select 'remittance_document_failed', 'alert', 'servicer', null, null, null, count(*)::integer,
         max(v_today - (t.created_at at time zone 'Europe/Paris')::date),
         jsonb_build_object('statements', count(*) filter (where t.kind = 'statement'),
                            'invoices', count(*) filter (where t.kind = 'invoice'),
                            'last_failed_at', max(t.last_attempt_at),
                            'last_error', (array_agg(t.last_error order by t.last_attempt_at desc, t.ref_id))[1],
                            'ids', to_jsonb((array_agg(t.ref_id order by t.created_at, t.ref_id))[1:50]))
  from private.remittance_document_todo t
  where t.organization_id = p_organization_id and t.attempts > 0
  having count(*) > 0
  union all
  -- … and the documents still due 24 hours after they were (§15 document_missing): a statement or a PDF the client
  -- space says « en préparation »
  select 'remittance_document_missing', 'alert', 'servicer', null, null, null, count(*)::integer,
         max(v_today - (m.due_since at time zone 'Europe/Paris')::date),
         jsonb_build_object('statements', count(*) filter (where m.kind = 'statement'),
                            'invoices', count(*) filter (where m.kind = 'invoice'),
                            'oldest_due_since', min(m.due_since),
                            'numbers', to_jsonb((array_agg(m.number order by m.due_since, m.ref_id))[1:50]))
  from private.remittance_documents_missing(p_organization_id, interval '24 hours') m
  having count(*) > 0
  union all
  -- reference data (M2c-3): the VAT pack's review, the calendar's horizon
  select a.code, 'alert', 'servicer', null, null, null, null, null, a.details
  from private.reference_data_alerts(v_today) a
  ) u (code, severity, subject_type, subject_id, currency, amount_minor, count, oldest_days, details);
end;
$$;


------------------------------------------------------------------------------------------
-- Review round 1: the funds pass's update of the runs booked, by their keys alone
------------------------------------------------------------------------------------------

-- private.bank_booking_post_rows, redefined from 20261201090000_label_reference_exits.sql (line 2883; same signature
-- and settings — SECURITY DEFINER, search_path '', enable_seqscan off —, its privileges restated below). M2c-7f-3
-- review round 1 (found by this round's runs of the db job): its update of the runs booked (`r.id = any (array(…)) …
-- and r.status in ('approved', 'sent')`) could read remittance_run_pending_uq whole beside the key array — the status
-- filter implied the partial index's predicate. The status is now spelt `coalesce(r.status, '')`, which proves
-- nothing of it: the runs by their primary key alone. The same rows, the same status, the same triggers. Nothing else
-- changes.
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
  insert into public.bank_line_booking (bank_transaction_id, seq, organization_id, bank_account_id, kind, transfer_id,
                                        entry_id, amount_minor, method, reason, decided_by)
  select z.bank_transaction_id,
         coalesce((select max(k.seq) from public.bank_line_booking k where k.bank_transaction_id = z.bank_transaction_id),
                  0) + row_number() over (partition by z.bank_transaction_id order by z.o),
         p_organization_id, z.line_bank, z.kind, z.transfer_id, z.entry_id, z.amount, z.method, z.reason, z.decided_by
  from (select b.bank_transaction_id, b.ord::bigint * 2 as o, b.line_bank, b.kind, b.transfer_id, e.entry_id,
               b.book_minor as amount, b.method, nullif(btrim(b.reason), '') as reason, b.decided_by
        from pg_temp._bb b join pg_temp._bb_entry e on e.entry_no = b.ord
        union all
        select b.bank_transaction_id, b.ord::bigint * 2 + 1, b.line_bank, 'fee', null, e.entry_id,
               b.tr_minor - b.line_minor, b.method, nullif(btrim(b.reason), ''), b.decided_by
        from pg_temp._bb b join pg_temp._bb_entry e on e.entry_no = -b.ord
        where b.kind in ('payout_returned', 'sweep_returned')) z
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

------------------------------------------------------------------------------------------
-- Privileges (restated for every function redefined here, as their latest migrations left them)
------------------------------------------------------------------------------------------

-- (20261126090000) the allocation job's working tables, (20261202090000) its posting and the nightly, (new) its stamp:
-- the worker's
revoke execute on function private.allocation_begin(), private.allocation_stamp(uuid),
  private.post_allocations(uuid, text, text), private.run_payment_checks(uuid)
  from public, anon, authenticated, service_role;
grant execute on function private.allocation_begin(), private.allocation_stamp(uuid),
  private.post_allocations(uuid, text, text), private.run_payment_checks(uuid)
  to service_role;
-- (20261126090000) the client events' commands: authenticated (each checks the caller inside); never anon
revoke execute on function public.qualify_protection_event(text, uuid, text, uuid),
  public.record_client_status_event(text, uuid, text, date, uuid, text, uuid, date, jsonb, uuid, jsonb)
  from public, anon;
grant execute on function public.qualify_protection_event(text, uuid, text, uuid),
  public.record_client_status_event(text, uuid, text, date, uuid, text, uuid, date, jsonb, uuid, jsonb)
  to authenticated;
-- (20261202090000) internal: the nightly's transfer checks (only private.run_payment_checks calls them), the servicers'
-- transfers in flight by their text key
revoke execute on function private.run_transfer_checks(uuid, uuid, date),
  private.servicer_flight_minor(uuid, character, text, text[]), private.servicer_flight(uuid, character, text, text[])
  from public, anon, authenticated, service_role;
-- (20261203090000) internal: the ledger's posting set
revoke execute on function private.ledger_post_set() from public, anon, authenticated, service_role;
-- (20261201090000) internal: the bookings' posting
revoke execute on function private.bank_booking_post_rows(uuid) from public, anon, authenticated, service_role;
-- (20261128090000) internal: the remittance runs' checks (only private.run_payment_checks calls them)
revoke execute on function private.run_remittance_runs_checks(uuid, uuid, date)
  from public, anon, authenticated, service_role;
-- (20261118090000, 20261129090000) the back office's commands and reads: authenticated; never anon
revoke execute on function public.transfer_overview(), public.generate_transfer_file(text, uuid, text),
  public.transfer_file_download(uuid, text, boolean), public.link_debit(text, uuid, text, uuid, uuid, text, text)
  from public, anon;
grant execute on function public.transfer_overview(), public.generate_transfer_file(text, uuid, text),
  public.transfer_file_download(uuid, text, boolean), public.link_debit(text, uuid, text, uuid, uuid, text, text)
  to authenticated;
