-- M3b-3 « schedules + professional loan » (ROADMAP M3-07, M3-10; plan docs/design/m3b-3-plan.md §4, §5.3, §7; design
-- §2.2 #17, §5.2, §7.4; the rebuild brief's B2, B3, B5, B7). Forward-only; every redefinition is copied whole from its
-- latest definition (named above it), its settings and grants restated.
--   1. terms-1 gains `principal_minor`, the capital lent (the schedule's rebuild, engine.schedule.from_terms);
--   2. the acceleration's notice: a notice dated after the acceleration is refused with its own French message;
--   3. public.import_schedule: ops type the contract's amortisation table, a document of the file as evidence;
--   4. public.direct_payment_settlement and public.settle_refused_direct_payment: a direct payment refused at booking is
--      money pending until settled (founder question 23), never for ever;
--   5. dirty marking for money pending (B3): statement-level triggers on payment, payment_match_candidate,
--      direct_payment, direct_payment_settlement and schedule_line; a trigger joining a transition table's old and new
--      rows runs with enable_nestloop = off (B5), the keyed marking helper with nested loops on;
--   6. public.account_calc_card: each loan's schedule and the refused direct payments ops may classify.

------------------------------------------------------------------------------------------
-- 1. terms-1: the capital lent (copied from 20261207090000_calc_facts.sql)
------------------------------------------------------------------------------------------

create or replace function private.contract_terms_ok(p jsonb)
returns boolean
language sql
immutable
parallel safe
set search_path = ''
as $$
  select coalesce(jsonb_typeof(p) = 'object' and p <> '{}'::jsonb
    and private.json_object_keys_ok(p, array['contract_rate_percent', 'rate_type', 'day_count', 'payment_frequency',
          'term_months', 'deferred_payment_months', 'first_due_date', 'instalment_minor', 'principal_minor',
          'late_rate_percent',
          'late_margin_pp', 'contractual_indemnity', 'capitalisation_clause', 'exigibility_is_notice',
          'statutory_indemnity_clause', 'seller_included'], '{}')
    and (not p ? 'contract_rate_percent' or private.json_percent_ok(p -> 'contract_rate_percent'))
    and (not p ? 'late_rate_percent' or private.json_percent_ok(p -> 'late_rate_percent'))
    and (not p ? 'late_margin_pp' or private.json_percent_ok(p -> 'late_margin_pp'))
    and not (p ? 'late_rate_percent' and p ? 'late_margin_pp')
    and (not p ? 'rate_type' or (jsonb_typeof(p -> 'rate_type') = 'string'
                                 and (p ->> 'rate_type') in ('fixed', 'variable', 'actuarial')))
    and (not p ? 'day_count' or (jsonb_typeof(p -> 'day_count') = 'string'
                                 and (p ->> 'day_count') in ('ACT/ACT_CALENDAR', 'ACT/365F', 'ACT/360', '30/360',
                                                             '30E/360')))
    and (not p ? 'payment_frequency' or (jsonb_typeof(p -> 'payment_frequency') = 'string'
                                         and (p ->> 'payment_frequency') in ('monthly', 'quarterly', 'semiannual',
                                                                             'annual')))
    and (not p ? 'term_months' or private.json_int_between(p -> 'term_months', 1, 1200))
    and (not p ? 'deferred_payment_months' or private.json_int_between(p -> 'deferred_payment_months', 0, 1200))
    and (not p ? 'first_due_date' or private.json_date_ok(p -> 'first_due_date'))
    and (not p ? 'instalment_minor' or (jsonb_typeof(p -> 'instalment_minor') = 'number'
                                        and (p -> 'instalment_minor')::text ~ '^(0|[1-9][0-9]{0,14})$'))
    -- M3b-3: the capital lent (the schedule's rebuild), integer minor units above 0
    and (not p ? 'principal_minor' or (jsonb_typeof(p -> 'principal_minor') = 'number'
                                       and (p -> 'principal_minor')::text ~ '^[1-9][0-9]{0,14}$'))
    and (not p ? 'contractual_indemnity'
         or (private.json_object_keys_ok(p -> 'contractual_indemnity', array['percent', 'base'], array['percent', 'base'])
             and private.json_percent_ok(p -> 'contractual_indemnity' -> 'percent')
             and private.json_string_set_ok(p -> 'contractual_indemnity' -> 'base', 10, null,
                   array['principal', 'accrued_interest', 'contractual_interest', 'late_interest', 'legal_interest',
                         'late_penalty', 'capitalised_interest'])))
    and (not p ? 'capitalisation_clause' or jsonb_typeof(p -> 'capitalisation_clause') = 'boolean')
    and (not p ? 'exigibility_is_notice' or jsonb_typeof(p -> 'exigibility_is_notice') = 'boolean')
    and (not p ? 'statutory_indemnity_clause' or jsonb_typeof(p -> 'statutory_indemnity_clause') = 'boolean')
    and (not p ? 'seller_included' or private.json_string_set_ok(p -> 'seller_included', 4, null,
           array['late_penalty', 'b2b_flat_indemnity', 'statutory_indemnity', 'legal_interest'])), false);
$$;


------------------------------------------------------------------------------------------
-- 2. The acceleration's notice (copied from 20261207090000_calc_facts.sql, the notice's date checked apart)
------------------------------------------------------------------------------------------

create or replace function private.account_event_guard()
returns trigger
language plpgsql
set search_path = ''
as $$
declare
  v public.account_event;
  h public.account_hold;
begin
  if new.event_date > private.paris_today() then
    raise exception 'account event: a fact is never dated in the future' using errcode = 'check_violation';
  end if;
  if new.voids_event_id is not null then
    select * into v from public.account_event where id = new.voids_event_id;
    if not found or v.account_id <> new.account_id or v.voids_event_id is not null then
      raise exception 'account event: a void names a fact of the same file, never a void' using errcode = 'check_violation';
    end if;
    -- the void restates what it voids
    new.kind := v.kind;
    new.event_date := v.event_date;
    new.claim_item_id := v.claim_item_id;
    new.details := '{}';
    return new;
  end if;
  -- Cass. 1re civ. 3 juin 2015: an acceleration needs « […] une mise en demeure restée sans effet, précisant le délai
  -- dont dispose le débiteur pour y faire obstacle […] »: when it names its notice, a live one of the same file …
  if new.kind = 'acceleration' and (new.details ->> 'notice_event_id') is not null and not exists (
       select 1 from public.account_event n
       where n.id = (new.details ->> 'notice_event_id')::uuid and n.account_id = new.account_id
         and n.kind = 'formal_notice' and n.voids_event_id is null
         and not private.account_event_voided(n.id)) then
    raise exception 'account event: the acceleration''s notice is not a live notice of this file dated on or before it'
      using errcode = 'check_violation';
  end if;
  -- … and dated on or before it (M3b-3, brief B2): a notice dated after the acceleration never justifies it, its own
  -- French message (the page shows it as is)
  if new.kind = 'acceleration' and (new.details ->> 'notice_event_id') is not null and exists (
       select 1 from public.account_event n
       where n.id = (new.details ->> 'notice_event_id')::uuid and n.account_id = new.account_id
         and n.event_date > new.event_date) then
    raise exception 'déchéance du terme : la mise en demeure choisie est postérieure à la déchéance ; une mise en demeure postérieure ne la justifie jamais'
      using errcode = 'check_violation';
  end if;
  if new.account_hold_id is not null then
    select * into h from public.account_hold where id = new.account_hold_id;
    if not found or h.account_id <> new.account_id
       or (h.kind, new.kind) not in (('surendettement', 'surendettement_admissible'),
                                     ('collective_proceeding', 'collective_proceeding_opened')) then
      raise exception 'account event: the hold is not this file''s hold of that kind' using errcode = 'check_violation';
    end if;
  end if;
  return new;
end;
$$;


------------------------------------------------------------------------------------------
-- 3. The schedule import (design §5.2 `schedule_line`, « imported »; ROADMAP M3-07)
------------------------------------------------------------------------------------------

-- Why a schedule's lines cannot be imported (null: they can): a whole table, never an extract (a missing line is never
-- guessed): seq 1…n without a gap, due dates strictly increasing, amounts integer minor units ≥ 0, each line's capital
-- remaining the previous one's less its capital, the last 0.
create function private.schedule_lines_error(p_lines jsonb)
returns text
language plpgsql
immutable
set search_path = ''
as $$
declare
  l jsonb;
  n integer := 0;
  v_due date;
  v_prev_due date;
  v_prev_crd bigint;
  v_crd bigint;
  v_capital bigint;
  k text;
begin
  if p_lines is null or jsonb_typeof(p_lines) <> 'array' or jsonb_array_length(p_lines) = 0
     or jsonb_array_length(p_lines) > 1200 then
    return 'a schedule is a list of 1 to 1200 lines';
  end if;
  for l in select x from jsonb_array_elements(p_lines) x loop
    n := n + 1;
    if jsonb_typeof(l) <> 'object' or not private.json_object_keys_ok(l,
         array['seq', 'due_date', 'capital_minor', 'interest_minor', 'insurance_minor', 'crd_after_minor'],
         array['seq', 'due_date', 'capital_minor', 'interest_minor', 'crd_after_minor']) then
      return format('line %s: seq, due_date, capital_minor, interest_minor, crd_after_minor (insurance_minor)', n);
    end if;
    if not private.json_int_between(l -> 'seq', n, n) then
      return format('line %s: seq %s expected (no gap)', n, n);
    end if;
    foreach k in array array['capital_minor', 'interest_minor', 'insurance_minor', 'crd_after_minor'] loop
      if l ? k and not (jsonb_typeof(l -> k) = 'number' and (l -> k)::text ~ '^(0|[1-9][0-9]{0,14})$') then
        return format('line %s: %s in integer minor units', n, k);
      end if;
    end loop;
    if not private.json_date_ok(l -> 'due_date') then
      return format('line %s: an ISO due date', n);
    end if;
    v_due := private.json_date(l -> 'due_date');
    if v_prev_due is not null and v_due <= v_prev_due then
      return format('line %s: due dates strictly increasing', n);
    end if;
    v_capital := (l ->> 'capital_minor')::bigint;
    v_crd := (l ->> 'crd_after_minor')::bigint;
    if v_prev_crd is not null and v_crd <> v_prev_crd - v_capital then
      return format('line %s: the capital remaining is the previous line''s less this line''s capital', n);
    end if;
    v_prev_due := v_due;
    v_prev_crd := v_crd;
  end loop;
  if v_prev_crd <> 0 then
    return 'the last line leaves no capital remaining (a whole table, never an extract)';
  end if;
  return null;
end;
$$;
revoke execute on function private.schedule_lines_error(jsonb) from public, anon, authenticated;

-- Ops import a loan's amortisation table (admin, ops manager, aal2; idempotent; compare and set on the file's latest
-- version): the lines as the contract's table gives them, a document of the file as evidence. A new version replaces
-- the loan's schedule (the loader reads each loan's latest version); rows are never changed.
create function public.import_schedule(p_idempotency_key text, p_account_id uuid, p_claim_item_id uuid, p_lines jsonb,
                                       p_evidence_document_id uuid, p_expected_version integer)
returns integer
language plpgsql
security definer
set search_path = ''
set lock_timeout = '2s'
as $$
declare
  a public.account;
  v_request jsonb := jsonb_build_object('account_id', p_account_id, 'claim_item_id', p_claim_item_id, 'lines', p_lines,
                                        'evidence_document_id', p_evidence_document_id,
                                        'expected_version', p_expected_version);
  v_result jsonb;
  v_current integer;
  v_error text;
begin
  select * into a from public.account where id = p_account_id for update;
  if not found or not private.has_role(a.organization_id, array['admin', 'ops_manager']) then
    raise exception 'not allowed' using errcode = 'insufficient_privilege';
  end if;
  v_result := private.command_replay('import_schedule', p_idempotency_key, v_request);
  if v_result is not null then
    return (v_result ->> 'version')::integer;
  end if;
  if not exists (select 1 from public.claim_item i
                 where i.id = p_claim_item_id and i.account_id = a.id and i.kind = 'loan_principal') then
    raise exception 'schedule: the item is not a loan of this file' using errcode = 'check_violation';
  end if;
  if p_evidence_document_id is null or not exists (
       select 1 from public.document d where d.id = p_evidence_document_id and d.account_id = a.id) then
    raise exception 'schedule: the evidence is a document of the file (the contract''s table)'
      using errcode = 'check_violation';
  end if;
  v_error := private.schedule_lines_error(p_lines);
  if v_error is not null then
    raise exception 'schedule: the lines do not fit: %', v_error using errcode = 'check_violation';
  end if;
  select max(s.schedule_version) into v_current from public.schedule_line s where s.account_id = a.id;
  if v_current is distinct from p_expected_version then
    raise exception 'schedule: it is not the current version (stale page)' using errcode = 'check_violation';
  end if;
  insert into public.schedule_line (account_id, claim_item_id, schedule_version, seq, due_date, capital_minor,
                                    interest_minor, insurance_minor, crd_after_minor, source, evidence_document_id)
  select a.id, p_claim_item_id, coalesce(v_current, 0) + 1, (l ->> 'seq')::integer, (l ->> 'due_date')::date,
         (l ->> 'capital_minor')::bigint, (l ->> 'interest_minor')::bigint, coalesce((l ->> 'insurance_minor')::bigint, 0),
         (l ->> 'crd_after_minor')::bigint, 'imported', p_evidence_document_id
  from jsonb_array_elements(p_lines) l;
  perform private.command_record('import_schedule', p_idempotency_key, v_request,
                                 jsonb_build_object('version', coalesce(v_current, 0) + 1));
  return coalesce(v_current, 0) + 1;
end;
$$;
revoke execute on function public.import_schedule(text, uuid, uuid, jsonb, uuid, integer) from public, anon;
grant execute on function public.import_schedule(text, uuid, uuid, jsonb, uuid, integer) to authenticated;

------------------------------------------------------------------------------------------
-- 4. A direct payment refused at booking: pending until settled (brief B3; founder question 23)
------------------------------------------------------------------------------------------

-- 20261110120000_debits_refunds.sql makes « refused » terminal: the client said the debtor paid it, the booking found it
-- more than due, nothing due, before our start or the file closed. Read as money pending (it may pay the loan), it would
-- keep an acceleration undetermined for ever, so ops classify it once settled: the client confirms it was not received,
-- or the same payment was recorded again and booked (the smallest mechanism: one row, one command, no rule guessing
-- which later payment is the same one).
create table public.direct_payment_settlement (
  direct_payment_id uuid primary key references public.direct_payment (id),
  organization_id uuid not null,
  client_organization_id uuid not null,
  portfolio_id uuid not null,
  account_id uuid not null references public.account (id),
  reason text not null check (length(btrim(reason)) between 1 and 2000),
  recorded_at timestamptz not null default now(),
  recorded_by uuid
);
create index direct_payment_settlement_account_idx on public.direct_payment_settlement (account_id);
create trigger direct_payment_settlement_append_only before update or delete or truncate
  on public.direct_payment_settlement for each statement execute function private.refuse_change();
create trigger direct_payment_settlement_change_log after insert on public.direct_payment_settlement
  for each row execute function private.log_change('direct_payment_id');
alter table public.direct_payment_settlement enable always trigger direct_payment_settlement_append_only;
alter table public.direct_payment_settlement enable row level security;
create policy direct_payment_settlement_read on public.direct_payment_settlement for select to authenticated
  using (portfolio_id = any ((select private.readable_portfolio_ids())::uuid[]));
revoke all on public.direct_payment_settlement from anon, authenticated, service_role;
grant select on public.direct_payment_settlement to authenticated, service_role;
comment on table public.direct_payment_settlement is
  'A direct payment refused at booking that ops classified (« non reçu par le client »): no longer money pending '
  '(M3b-3, brief B3). Append-only; written by public.settle_refused_direct_payment only.';

create function public.settle_refused_direct_payment(p_idempotency_key text, p_direct_payment_id uuid, p_reason text)
returns uuid
language plpgsql
security definer
set search_path = ''
set lock_timeout = '2s'
as $$
declare
  d public.direct_payment;
  v_request jsonb := jsonb_build_object('direct_payment_id', p_direct_payment_id,
                                        'reason', nullif(btrim(coalesce(p_reason, '')), ''));
  v_result jsonb;
begin
  select * into d from public.direct_payment where id = p_direct_payment_id for update;
  if not found or not private.has_role(d.organization_id, array['admin', 'ops_manager'])
     or not private.can_read_portfolio(d.portfolio_id) then
    raise exception 'not allowed' using errcode = 'insufficient_privilege';
  end if;
  v_result := private.command_replay('settle_refused_direct_payment', p_idempotency_key, v_request);
  if v_result is not null then
    return (v_result ->> 'direct_payment_id')::uuid;
  end if;
  if d.status <> 'refused' then
    raise exception 'direct payment: only a refused one is classified' using errcode = 'check_violation';
  end if;
  if nullif(btrim(coalesce(p_reason, '')), '') is null then
    raise exception 'direct payment: a reason is required' using errcode = 'check_violation';
  end if;
  if exists (select 1 from public.direct_payment_settlement s where s.direct_payment_id = d.id) then
    raise exception 'direct payment: already classified (stale page)' using errcode = 'check_violation';
  end if;
  insert into public.direct_payment_settlement (direct_payment_id, organization_id, client_organization_id,
                                                portfolio_id, account_id, reason, recorded_by)
  values (d.id, d.organization_id, d.client_organization_id, d.portfolio_id, d.account_id, btrim(p_reason), auth.uid());
  perform private.command_record('settle_refused_direct_payment', p_idempotency_key, v_request,
                                 jsonb_build_object('direct_payment_id', d.id));
  return d.id;
end;
$$;
revoke execute on function public.settle_refused_direct_payment(text, uuid, text) from public, anon;
grant execute on function public.settle_refused_direct_payment(text, uuid, text) to authenticated;

------------------------------------------------------------------------------------------
-- 5. Dirty marking for money pending (B3, B5)
------------------------------------------------------------------------------------------

-- The packs whose acceleration reads a notice, so money pending (engine_db._Batch._pending; brief B3): the loans'.
create function private.pack_reads_pending(p_code text)
returns boolean
language sql
immutable
parallel safe
set search_path = ''
as $$ select coalesce(p_code like 'professional_loan.%' or p_code like 'consumer_instalment_loan.%', false) $$;
revoke execute on function private.pack_reads_pending(text) from public, anon, authenticated;

-- The servicers' files of those packs: one probe of this index tells a servicer that has none (every invoice servicer)
-- before any file is looked up.
create index account_pending_reading_idx on public.account (organization_id)
  where rule_pack_code like 'professional_loan.%' or rule_pack_code like 'consumer_instalment_loan.%';

-- Mark the files money pending on `p_accounts` concerns: each of them and the other files of the same debtor (a borrower
-- or co-borrower of both, the same client and currency), those of a pending-reading pack only. Keyed whatever the
-- statistics (brief B5): every table read through its key in a lateral subquery (`offset 0` keeps it one), nested loops
-- on whatever the caller's settings, sequential scans off (in a loan servicer's book nearly every file is a loan: a scan
-- « limit 1 » would read every servicer's files for an invoice servicer that has none); a servicer with no file of those
-- packs (every invoice servicer) stops at one probe of account_pending_reading_idx per servicer.
create function private.engine_mark_pending_files(p_accounts uuid[])
returns integer
language plpgsql
security definer
set search_path = ''
set enable_nestloop = on
set enable_seqscan = off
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
                           where a.organization_id = s.organization_id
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
revoke execute on function private.engine_mark_pending_files(uuid[]) from public, anon, authenticated;
grant execute on function private.engine_mark_pending_files(uuid[]) to service_role;

-- A payment inserted with its file (a PSP payment, a test's) or updated: its files before and after, when what the
-- loader reads of it changed (its status, file, review reason, amount or dates). The update joins the transition
-- tables' old and new rows: nested loops off (B5; plpgsql caches a nested-loop plan from a small first update).
create function private.engine_dirty_after_payment()
returns trigger
language plpgsql
security definer
set search_path = ''
set enable_nestloop = off
as $$
begin
  if tg_op = 'INSERT' then
    perform private.engine_mark_pending_files(array(select n.account_id from new_rows n where n.account_id is not null));
  else
    perform private.engine_mark_pending_files(array(
      select f from new_rows n join old_rows o on o.id = n.id
      cross join lateral (values (n.account_id), (o.account_id)) v(f)
      where v.f is not null
        and (n.status, n.account_id, n.review_reason, n.amount_minor, n.booking_date, n.value_date)
            is distinct from (o.status, o.account_id, o.review_reason, o.amount_minor, o.booking_date, o.value_date)));
  end if;
  return null;
end;
$$;
-- A payment's candidates (replaced each matching run), a direct payment requested or decided, a settlement: their files.
create function private.engine_dirty_after_pending_rows()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
begin
  if tg_op = 'DELETE' then
    perform private.engine_mark_pending_files(array(select o.account_id from old_rows o));
  else
    perform private.engine_mark_pending_files(array(select n.account_id from new_rows n));
  end if;
  return null;
end;
$$;
revoke execute on function private.engine_dirty_after_payment(), private.engine_dirty_after_pending_rows()
  from public, anon, authenticated;
create trigger payment_engine_summary_dirty after insert on public.payment
  referencing new table as new_rows for each statement execute function private.engine_dirty_after_payment();
create trigger payment_change_engine_summary_dirty after update on public.payment
  referencing old table as old_rows new table as new_rows
  for each statement execute function private.engine_dirty_after_payment();
create trigger payment_match_candidate_engine_summary_dirty after insert on public.payment_match_candidate
  referencing new table as new_rows for each statement execute function private.engine_dirty_after_pending_rows();
create trigger payment_match_candidate_gone_engine_summary_dirty after delete on public.payment_match_candidate
  referencing old table as old_rows for each statement execute function private.engine_dirty_after_pending_rows();
create trigger direct_payment_engine_summary_dirty after insert on public.direct_payment
  referencing new table as new_rows for each statement execute function private.engine_dirty_after_pending_rows();
create trigger direct_payment_change_engine_summary_dirty after update on public.direct_payment
  referencing new table as new_rows for each statement execute function private.engine_dirty_after_pending_rows();
create trigger direct_payment_settlement_engine_summary_dirty after insert on public.direct_payment_settlement
  referencing new table as new_rows for each statement execute function private.engine_dirty_after_pending_rows();
-- A schedule imported: its file (whatever its pack: the schedule is what the loans read).
create trigger schedule_line_engine_summary_dirty after insert on public.schedule_line
  referencing new table as new_rows for each statement execute function private.engine_dirty_after_rows();
alter table public.payment enable always trigger payment_engine_summary_dirty;
alter table public.payment enable always trigger payment_change_engine_summary_dirty;
alter table public.payment_match_candidate enable always trigger payment_match_candidate_engine_summary_dirty;
alter table public.payment_match_candidate enable always trigger payment_match_candidate_gone_engine_summary_dirty;
alter table public.direct_payment enable always trigger direct_payment_engine_summary_dirty;
alter table public.direct_payment enable always trigger direct_payment_change_engine_summary_dirty;
alter table public.direct_payment_settlement enable always trigger direct_payment_settlement_engine_summary_dirty;
alter table public.schedule_line enable always trigger schedule_line_engine_summary_dirty;

------------------------------------------------------------------------------------------
-- 6. The file page's cards (copied from 20261210090000_calc_card_limitation.sql; `schedule` and
--    `refused_direct_payments` added)
------------------------------------------------------------------------------------------

create or replace function public.account_calc_card(p_account_id uuid)
returns jsonb
language plpgsql
stable
security definer
set search_path = ''
as $$
declare
  a public.account;
  v_today date := private.paris_today();
  v_version private.rule_pack_version;
  v_floor bigint;
begin
  select * into a from public.account where id = p_account_id;
  if not found or not (a.organization_id = any (private.staff_org_ids()))
     or not private.can_read_portfolio(a.portfolio_id) then
    return null;
  end if;
  select v.* into v_version from private.rule_pack_version v
  where v.pack_code = a.rule_pack_code and v.effective_from <= v_today
  order by v.effective_from desc, v.revision desc limit 1;
  select r.rate_micro * 3 into v_floor from private.rate_at('legal_rate_other', v_today, null) r;
  return jsonb_build_object(
    'account', jsonb_build_object('id', a.id, 'external_ref', a.external_ref, 'currency', a.currency,
                                  'claim_type', a.claim_type_code, 'legal_regime', a.legal_regime,
                                  'rule_pack_code', a.rule_pack_code,
                                  'servicing_start', (select min(o.valid_from) from public.claim_ownership_period o
                                                      where o.account_id = a.id)),
    'today', v_today,
    'can_act', private.has_role(a.organization_id, array['admin', 'ops_manager']),
    'dirty', exists (select 1 from private.engine_summary_dirty d
                     where d.organization_id = a.organization_id and d.account_id = a.id),
    'pack', case when v_version.id is null then null else jsonb_build_object(
      'version_id', v_version.id, 'code', v_version.pack_code, 'effective_from', v_version.effective_from,
      'revision', v_version.revision, 'state', private.rule_pack_state(a.organization_id, v_version.id),
      'limitation', private.rule_pack_limitation_lines(v_version.content),
      'pre_cutoff', v_version.content -> 'pre_cutoff',
      'components', private.rule_pack_components(v_version.content)) end,
    'summary', (select jsonb_build_object(
        'as_of', s.as_of, 'status', s.status, 'computable', s.computable, 'final', s.final,
        'pack_state', s.pack_state,
        'pack', (select jsonb_build_object('code', v.pack_code, 'effective_from', v.effective_from,
                                           'revision', v.revision)
                 from private.rule_pack_version v where v.id = s.pack_version_id),
        'principal_minor', s.principal_minor::text, 'interest_minor', s.interest_minor::text,
        'indemnity_minor', s.indemnity_minor::text, 'other_minor', s.other_minor::text,
        'total_minor', s.total_minor::text, 'ledger_principal_minor', s.ledger_principal_minor::text,
        'ledger_interest_minor', s.ledger_interest_minor::text,
        'ledger_indemnity_minor', s.ledger_indemnity_minor::text,
        'ledger_other_minor', s.ledger_other_minor::text, 'ledger_total_minor', s.ledger_total_minor::text,
        'pending_minor', s.pending_minor::text, 'frozen_from', s.frozen_from, 'reasons', s.reasons,
        'notes', s.notes, 'computed_at', s.computed_at)
      from public.account_engine_summary s where s.account_id = a.id),
    'items', coalesce((select jsonb_agg(jsonb_build_object('id', i.id, 'ref', i.ref, 'kind', i.kind,
                                                           'issue_date', i.issue_date, 'due_date', i.due_date)
                                        order by i.due_date nulls last, i.ref)
                       from public.claim_item i where i.account_id = a.id), '[]'),
    'events', coalesce((select jsonb_agg(jsonb_build_object(
        'id', e.id, 'kind', e.kind, 'event_date', e.event_date, 'details', e.details, 'source', e.source,
        'reason', e.reason, 'recorded_at', e.recorded_at, 'account_hold_id', e.account_hold_id,
        'evidence', (select jsonb_build_object('id', d.id, 'file_name', coalesce(d.file_name, d.kind))
                     from public.document d where d.id = e.evidence_document_id),
        'voided', (select jsonb_build_object('reason', v.reason, 'recorded_at', v.recorded_at)
                   from public.account_event v where v.voids_event_id = e.id))
        order by e.event_date desc, e.recorded_at desc)
      from public.account_event e where e.account_id = a.id and e.voids_event_id is null), '[]'),
    'last_event_id', (select e.id from public.account_event e where e.account_id = a.id
                      order by e.recorded_at desc, e.id desc limit 1),
    'documents', coalesce((select jsonb_agg(jsonb_build_object('id', d.id, 'kind', d.kind,
                                                               'file_name', coalesce(d.file_name, d.kind),
                                                               'created_at', d.created_at) order by d.created_at desc)
                           from public.document d where d.account_id = a.id), '[]'),
    -- the terms' numbers as text (a rate, an amount in cents: never a JSON number a browser reads as a float)
    'contract_terms', coalesce((select jsonb_agg(jsonb_build_object(
                                  'id', t.id, 'claim_item_id', t.claim_item_id, 'source', t.source,
                                  'recorded_at', t.recorded_at,
                                  'terms', (select jsonb_object_agg(e.key, case when jsonb_typeof(e.value) = 'number'
                                                                               then to_jsonb(e.value #>> '{}')
                                                                               else e.value end)
                                            from jsonb_each(t.terms) e))
                                                 order by t.recorded_at)
                                from public.contract_terms t
                                where t.account_id = a.id and not private.contract_terms_superseded(t.id)), '[]'),
    'creditor_terms', coalesce((select jsonb_agg(jsonb_build_object(
        'id', t.id, 'portfolio_id', t.portfolio_id, 'applies_to_invoices_issued_from', t.applies_to_invoices_issued_from,
        'penalty_clause', t.penalty_clause, 'cgv_rate_percent', t.cgv_rate_percent::text,
        'cgv_legal_multiple', t.cgv_legal_multiple::text, 'supersedes_id', t.supersedes_id,
        'recorded_at', t.recorded_at) order by t.applies_to_invoices_issued_from desc)
      from public.creditor_terms t
      where t.client_organization_id = a.client_organization_id
        and (t.portfolio_id is null or t.portfolio_id = a.portfolio_id)
        and not exists (select 1 from public.creditor_terms s where s.supersedes_id = t.id)), '[]'),
    'floor_micro', v_floor::text,
    -- M3b-3: each loan's schedule (its latest version; amounts as text) and the refused direct payments ops may classify
    'schedule', coalesce((select jsonb_agg(jsonb_build_object(
        'item_id', v.claim_item_id, 'version', v.schedule_version, 'source', v.source, 'recorded_at', v.recorded_at,
        'lines', (select jsonb_agg(jsonb_build_object(
                    'seq', l.seq, 'due_date', l.due_date, 'capital_minor', l.capital_minor::text,
                    'interest_minor', l.interest_minor::text, 'insurance_minor', l.insurance_minor::text,
                    'crd_after_minor', l.crd_after_minor::text) order by l.seq)
                  from public.schedule_line l
                  where l.account_id = a.id and l.schedule_version = v.schedule_version))
        order by v.claim_item_id)
      from (select distinct on (s.claim_item_id) s.claim_item_id, s.schedule_version, s.source, s.recorded_at
            from public.schedule_line s where s.account_id = a.id
            order by s.claim_item_id, s.schedule_version desc) v), '[]'),
    'refused_direct_payments', coalesce((select jsonb_agg(jsonb_build_object(
        'id', d.id, 'paid_on', d.paid_on, 'amount_minor', d.amount_minor::text, 'refusal_code', d.refusal_code,
        'requested_at', d.requested_at) order by d.paid_on, d.id)
      from public.direct_payment d
      where d.account_id = a.id and d.status = 'refused'
        and not exists (select 1 from public.direct_payment_settlement s where s.direct_payment_id = d.id)), '[]'),
    'claim_policy', coalesce((select jsonb_agg(jsonb_build_object(
        'version', c.version, 'effective_from', c.effective_from, 'claimed_components', c.claimed_components,
        'pre_cutoff', c.pre_cutoff, 'waiver_scope', c.waiver_scope, 'mandate_clause_ref', c.mandate_clause_ref,
        'scope', case when c.claim_item_id is not null then 'item' when c.account_id is not null then 'account'
                      when c.portfolio_id is not null then 'portfolio' else 'mandate' end)
        order by c.effective_from desc, c.version desc)
      from public.claim_policy c join public.portfolio p on p.id = a.portfolio_id
      where c.mandate_id = p.mandate_id and (c.portfolio_id is null or c.portfolio_id = a.portfolio_id)
        and (c.account_id is null or c.account_id = a.id)), '[]'));
end;
$$;
revoke execute on function public.account_calc_card(uuid) from public, anon;
grant execute on function public.account_calc_card(uuid) to authenticated;
