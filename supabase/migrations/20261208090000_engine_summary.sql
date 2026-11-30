-- M3b-1 « B2B pack and live calculation » (ROADMAP M3-08; design docs/design/m3-calculation.md §5.4, §5.5, §13, §15,
-- §17 row M3b-1; plan docs/design/m3b-1-plan.md §4–§6; ADR-0015 « B2B pack and live calculation »).
--   1. The evidence of a file's notice, acceleration, judgment, enforceability and title is a document of the file
--      (ADR-0015 « Left open », LAW-4 a). A hold's legal-date event keeps the hold's evidence; the CGV and the claim
--      policy keep a client's document.
--   2. The CGV clause « N × le taux d'intérêt légal » (creditor_terms.cgv_legal_multiple), recorded as written (M3a-4
--      founder question 4); public.record_creditor_terms takes it.
--   3. public.account_engine_summary: each file's live calculation, a rebuildable cache written only by the worker
--      (private.engine_summary_write, service role); the portfolio's staff read it, the client's members only a final
--      figure (a validated, activated pack and a file « ok »). No change log: its inputs (facts, ledger, packs, rates)
--      carry theirs.
--   4. Dirty marking (§5.5, for the summary): a fact, a hold, a ledger entry, the client's CGV or claim policy, a
--      confirmation, the debtor's public-body flag, the owner's billing identity, an ownership period, a rate and a
--      pack's version, validation or activation mark their files (a log of stamps: no marking waits for another) and
--      queue one `summary` message per transaction and servicer on the `engine` queue (never suppressed by a message
--      another transaction left: that one may be consumed before this one commits); the nightly marks every open file.
--      Nothing here takes a lock a command waits for, nor the allocation lock: the summary has no foreign key (its
--      writer joins the file), so writing it takes no lock on the file's row.
--   5. public.account_calc_card: the file page's cards (« Solde et calcul », « Faits de calcul », « Conditions »).
-- Nothing posts to the ledger: posting is M3c-1.

------------------------------------------------------------------------------------------
-- 1. Evidence of a file's facts: a document of the file
------------------------------------------------------------------------------------------

-- The kinds whose proof is about the file itself: a notice, an acceleration, a judgment, its enforceability (and an
-- enforceable title, below). A client-level document (the mandate, the CGV) proves none of them.
create function private.file_evidence_guard()
returns trigger
language plpgsql
set search_path = ''
as $$
declare
  v_what text;
begin
  if tg_table_name = 'account_event' then
    if new.voids_event_id is not null or new.account_hold_id is not null or new.evidence_document_id is null
       or new.kind not in ('formal_notice', 'acceleration', 'judgment', 'judgment_enforceable') then
      return new;  -- a void, a hold's legal date (the hold's evidence), a tape fact, another kind
    end if;
    v_what := 'account event: the evidence of a ' || new.kind;
  else
    v_what := 'enforceable title: its evidence';
  end if;
  if not exists (select 1 from public.document d
                 where d.id = new.evidence_document_id and d.account_id = new.account_id) then
    raise exception '% is a document of the file (account_id), not of its client', v_what
      using errcode = 'check_violation';
  end if;
  return new;
end;
$$;
-- named to fire after the scope guards (alphabetical order): the file's columns are set
create trigger account_event_zfile_evidence before insert on public.account_event
  for each row execute function private.file_evidence_guard();
create trigger enforceable_title_zfile_evidence before insert on public.enforceable_title
  for each row execute function private.file_evidence_guard();
alter table public.account_event enable always trigger account_event_zfile_evidence;
alter table public.enforceable_title enable always trigger enforceable_title_zfile_evidence;

------------------------------------------------------------------------------------------
-- 2. The CGV clause « multiple du taux légal »
------------------------------------------------------------------------------------------

alter table public.creditor_terms add column cgv_legal_multiple numeric(9, 6)
  check (cgv_legal_multiple > 0 and cgv_legal_multiple <= 100);
alter table public.creditor_terms drop constraint creditor_terms_penalty_clause_check;
alter table public.creditor_terms add constraint creditor_terms_penalty_clause_check
  check (penalty_clause in ('cgv_rate', 'legal_rate_multiple', 'no_clause', 'unknown'));
alter table public.creditor_terms drop constraint creditor_terms_rate;
alter table public.creditor_terms add constraint creditor_terms_rate
  check ((penalty_clause = 'cgv_rate') = (cgv_rate_percent is not null)
         and (penalty_clause = 'legal_rate_multiple') = (cgv_legal_multiple is not null));
comment on column public.creditor_terms.cgv_legal_multiple is
  'A CGV clause « N × le taux d''intérêt légal », as written (M3b-1): the legal rate of the creditor''s category, per '
  'semester (OQ-54 default), times N; below 3 (L441-10 II''s floor) applied as written, flagged.';

-- Redefined from 20261207090000_calc_facts.sql:991 (whole; one parameter added, with a default: every earlier call and
-- its request hash unchanged).
drop function public.record_creditor_terms(text, uuid, uuid, date, text, text, uuid, uuid, text);
create function public.record_creditor_terms(p_idempotency_key text, p_client_organization_id uuid, p_portfolio_id uuid,
                                             p_applies_from date, p_penalty_clause text, p_cgv_rate_percent text,
                                             p_evidence_document_id uuid, p_supersedes_id uuid, p_reason text,
                                             p_cgv_legal_multiple text default null)
returns uuid
language plpgsql
security definer
set search_path = ''
set lock_timeout = '2s'
as $$
declare
  c public.organization;
  v_request jsonb := jsonb_build_object('client_organization_id', p_client_organization_id, 'portfolio_id', p_portfolio_id,
                                        'applies_from', p_applies_from, 'penalty_clause', p_penalty_clause,
                                        'cgv_rate_percent', p_cgv_rate_percent,
                                        'evidence_document_id', p_evidence_document_id, 'supersedes_id', p_supersedes_id,
                                        'reason', nullif(btrim(coalesce(p_reason, '')), ''))
                     || case when p_cgv_legal_multiple is null then '{}'::jsonb
                             else jsonb_build_object('cgv_legal_multiple', p_cgv_legal_multiple) end;
  v_result jsonb;
  v_current uuid;
  v_id uuid;
begin
  select * into c from public.organization where id = p_client_organization_id for update;
  if c.id is null or c.servicer_organization_id is null
     or not private.has_role(c.servicer_organization_id, array['admin']) then
    raise exception 'not allowed' using errcode = 'insufficient_privilege';
  end if;
  v_result := private.command_replay('record_creditor_terms', p_idempotency_key, v_request);
  if v_result is not null then
    return (v_result ->> 'terms_id')::uuid;
  end if;
  if p_applies_from is null or p_penalty_clause is null
     or p_penalty_clause not in ('cgv_rate', 'legal_rate_multiple', 'no_clause', 'unknown')
     or (p_penalty_clause = 'cgv_rate') <> (p_cgv_rate_percent is not null)
     or (p_penalty_clause = 'legal_rate_multiple') <> (p_cgv_legal_multiple is not null)
     or not (case when p_cgv_rate_percent is null then true
                  when private.json_percent_ok(to_jsonb(p_cgv_rate_percent)) then p_cgv_rate_percent::numeric > 0
                  else false end)
     or not (case when p_cgv_legal_multiple is null then true
                  when private.json_percent_ok(to_jsonb(p_cgv_legal_multiple)) then p_cgv_legal_multiple::numeric > 0
                  else false end) then
    raise exception 'creditor terms: a CGV rate or a multiple of the legal rate (six decimals at most), « no clause » or '
                    '« unknown »' using errcode = 'check_violation';
  end if;
  if nullif(btrim(coalesce(p_reason, '')), '') is null then
    raise exception 'creditor terms: a reason is required' using errcode = 'check_violation';
  end if;
  select t.id into v_current from public.creditor_terms t
  where t.client_organization_id = c.id and t.portfolio_id is not distinct from p_portfolio_id
    and t.applies_to_invoices_issued_from = p_applies_from
    and not exists (select 1 from public.creditor_terms s where s.supersedes_id = t.id);
  if v_current is distinct from p_supersedes_id then
    raise exception 'creditor terms: they are not the current terms of that date (stale page)'
      using errcode = 'check_violation';
  end if;
  insert into public.creditor_terms (client_organization_id, portfolio_id, applies_to_invoices_issued_from,
                                     penalty_clause, cgv_rate_percent, cgv_legal_multiple, evidence_document_id,
                                     supersedes_id, reason)
  values (c.id, p_portfolio_id, p_applies_from, p_penalty_clause, p_cgv_rate_percent::numeric,
          p_cgv_legal_multiple::numeric, p_evidence_document_id, p_supersedes_id, btrim(p_reason))
  returning id into v_id;
  perform private.command_record('record_creditor_terms', p_idempotency_key, v_request, jsonb_build_object('terms_id', v_id));
  return v_id;
end;
$$;
revoke execute on function public.record_creditor_terms(text, uuid, uuid, date, text, text, uuid, uuid, text, text)
  from public, anon;
grant execute on function public.record_creditor_terms(text, uuid, uuid, date, text, text, uuid, uuid, text, text)
  to authenticated;

------------------------------------------------------------------------------------------
-- 3. The live calculation's cache
------------------------------------------------------------------------------------------

select pgmq.create('engine');
select pgmq.create('engine_dlq');

-- No foreign key to public.account: its first insert would take FOR KEY SHARE on the file's row until the job commits,
-- and the file's commands lock that row FOR UPDATE (M3b-1 review round 1, DBC-4). The writer joins public.account and
-- refuses an unknown or staged file; a file is never deleted once confirmed.
create table public.account_engine_summary (
  account_id uuid primary key,
  organization_id uuid not null,
  client_organization_id uuid not null,
  portfolio_id uuid not null,
  currency char(3) not null,
  as_of date not null,                       -- « au JJ/MM »: the days before it (design §8.3)
  status text not null check (status in ('ok', 'provisional', 'blocked', 'hors_calcul')),
  computable boolean not null,
  pack_version_id uuid,
  pack_state text check (pack_state in ('to_validate', 'validated', 'active')),
  final boolean not null,                    -- a validated, activated pack and a file « ok »: a balance owed
  principal_minor bigint,                    -- the engine's figures (null: nothing computed)
  interest_minor bigint,
  indemnity_minor bigint,
  other_minor bigint,
  total_minor bigint,
  ledger_principal_minor bigint not null,    -- « dont comptabilisé »: the ledger at as_of
  ledger_interest_minor bigint not null,
  ledger_indemnity_minor bigint not null,
  ledger_other_minor bigint not null,
  ledger_total_minor bigint not null,
  pending_minor bigint,                      -- « couru, non comptabilisé »: engine − ledger
  frozen_from date,                          -- hors calcul from this day
  reasons jsonb not null default '[]' check (jsonb_typeof(reasons) = 'array'),
  notes jsonb not null default '[]' check (jsonb_typeof(notes) = 'array'),
  inputs_hash text check (inputs_hash ~ '^[0-9a-f]{64}$'),
  engine_version text not null,
  stamp bigint not null,                     -- the dirty stamp it was computed from
  computed_at timestamptz not null default now(),
  constraint account_engine_summary_final check (final = (pack_state is not distinct from 'active' and status = 'ok')),
  constraint account_engine_summary_figures check (
    (total_minor is null) = (principal_minor is null) and (total_minor is null) = (pending_minor is null)
    and (total_minor is null or (computable and status <> 'hors_calcul')))
);
create index account_engine_summary_portfolio_idx on public.account_engine_summary (portfolio_id);
comment on table public.account_engine_summary is
  'Each file''s live calculation (design §5.4, M3b-1): the engine''s figures beside the ledger''s, its status and the '
  'pack''s state. A rebuildable cache, written only by the worker (private.engine_summary_write); final only for a '
  'validated, activated pack and a file « ok » — never a figure of a pack to validate shown as owed.';
alter table public.account_engine_summary enable row level security;
revoke all on public.account_engine_summary from anon, authenticated, service_role;
grant select on public.account_engine_summary to authenticated, service_role;
create policy account_engine_summary_staff on public.account_engine_summary for select to authenticated
  using (organization_id = any ((select private.staff_org_ids())::uuid[])
         and portfolio_id = any ((select private.readable_portfolio_ids())::uuid[]));
create policy account_engine_summary_client on public.account_engine_summary for select to authenticated
  using (final and client_organization_id = any ((select private.client_org_ids())::uuid[])
         and portfolio_id = any ((select private.readable_portfolio_ids())::uuid[]));

------------------------------------------------------------------------------------------
-- 4. Dirty marking, the engine queue, the nightly
------------------------------------------------------------------------------------------

create sequence private.engine_summary_stamp;
-- A log, not one row per file: marking inserts and never updates, so two transactions marking the same file (or the
-- same servicer) never wait for each other (no unique key in common: each row's stamp is its own).
create table private.engine_summary_dirty (
  stamp bigint primary key,
  account_id uuid not null,
  organization_id uuid not null,
  marked_at timestamptz not null default now()
);
create index engine_summary_dirty_org_idx on private.engine_summary_dirty (organization_id, account_id);
-- One index on the files: (servicer, file). A second one on the file alone let the planner, the log analysed empty,
-- read a servicer's chunk in file order through every mark of every servicer (M3b-1 review round 1, DBC-2); the
-- page's « recalcul en cours » reads this one with the file's servicer.
alter table private.engine_summary_dirty enable row level security;
revoke all on private.engine_summary_dirty from anon, authenticated, service_role;
grant select on private.engine_summary_dirty to service_role;
comment on table private.engine_summary_dirty is
  'Files whose summary is to compute again: one row per marking, its stamp from a sequence. The job reads the rows of '
  'the files it computes and deletes exactly those rows (a file marked meanwhile keeps its newer row and is computed '
  'again). No unique key but the stamp: a marking never waits for another transaction''s.';

-- Wake the servicers' `summary` jobs: one message per transaction and servicer (1 s delay: a burst inside the second
-- is computed by the first run, which drops the others' waiting messages). Never suppressed by a message another
-- transaction left unread: a run may read that one, and the dirty log, before this transaction commits, and nothing
-- would then wake a run for this transaction's marks (M3b-1 review round 1, DBC-1). The transaction-local flag
-- `app.engine_summary_woken` (the servicers already woken) keeps it to one message; it is undone with a rolled-back
-- subtransaction, as the message is.
create function private.engine_summary_wake(p_organizations uuid[])
returns integer
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_woken text := coalesce(current_setting('app.engine_summary_woken', true), '');
  o uuid;
  v_n integer := 0;
begin
  foreach o in array coalesce(p_organizations, '{}') loop
    if o is not null and position(o::text in v_woken) = 0 then
      perform pgmq.send('engine', jsonb_build_object('type', 'summary', 'organization_id', o), 1);
      v_woken := v_woken || o::text || ' ';
      v_n := v_n + 1;
    end if;
  end loop;
  if v_n > 0 then
    perform set_config('app.engine_summary_woken', v_woken, true);
  end if;
  return v_n;
end;
$$;
revoke execute on function private.engine_summary_wake(uuid[]) from public, anon, authenticated;
grant execute on function private.engine_summary_wake(uuid[]) to service_role;

-- Mark files dirty (confirmed files only) and wake their servicers' jobs.
create function private.engine_summary_mark(p_accounts uuid[])
returns integer
language plpgsql
security definer
set search_path = ''
set enable_seqscan = off
as $$
declare
  v_orgs uuid[];
begin
  if coalesce(cardinality(p_accounts), 0) = 0 then
    return 0;
  end if;
  with marked as (
    insert into private.engine_summary_dirty (stamp, account_id, organization_id)
    select nextval('private.engine_summary_stamp'), a.id, a.organization_id
    from public.account a
    where a.id = any (p_accounts) and a.status <> 'staged'
    returning organization_id)
  select array_agg(distinct m.organization_id) into v_orgs from marked m;
  return private.engine_summary_wake(v_orgs);
end;
$$;
revoke execute on function private.engine_summary_mark(uuid[]) from public, anon, authenticated;
grant execute on function private.engine_summary_mark(uuid[]) to service_role;

-- A fact or contract terms: their files. A tape's (boarding) are for staged files, marked when they are confirmed
-- (below): skipped here, so boarding reads no file for them.
create function private.engine_dirty_after_facts()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
begin
  perform private.engine_summary_mark(array(select distinct n.account_id from new_rows n
                                            where n.account_id is not null and n.source <> 'tape'));
  return null;
end;
$$;
-- A hold placed or ended: its file.
create function private.engine_dirty_after_rows()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
begin
  perform private.engine_summary_mark(array(select distinct n.account_id from new_rows n where n.account_id is not null));
  return null;
end;
$$;
-- A ledger entry with a file (openings, allocations, reversals, corrections, direct payments): its file. Engine
-- entries (M3c-1) are the engine's own output and mark nothing.
create function private.engine_dirty_after_entries()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
begin
  perform private.engine_summary_mark(array(select distinct n.account_id from new_rows n
                                            where n.account_id is not null
                                              and n.source_type is distinct from 'engine'));
  return null;
end;
$$;
-- The client's CGV: its confirmed files (of the portfolio when the terms name one). The claim policy: the files of its
-- scope (mandate, portfolio, file).
create function private.engine_dirty_after_creditor_terms()
returns trigger
language plpgsql
security definer
set search_path = ''
set enable_seqscan = off
as $$
begin
  perform private.engine_summary_mark(array(
    select a.id from public.account a
    join (select distinct n.client_organization_id, n.portfolio_id from new_rows n) t
      on a.client_organization_id = t.client_organization_id
     and (t.portfolio_id is null or a.portfolio_id = t.portfolio_id)
    where a.status <> 'staged'));
  return null;
end;
$$;
create function private.engine_dirty_after_claim_policy()
returns trigger
language plpgsql
security definer
set search_path = ''
set enable_seqscan = off
as $$
begin
  perform private.engine_summary_mark(array(
    select a.id from public.account a
    join public.portfolio p on p.id = a.portfolio_id
    join (select distinct n.mandate_id, n.portfolio_id, n.account_id from new_rows n) t
      on p.mandate_id = t.mandate_id
     and (t.portfolio_id is null or a.portfolio_id = t.portfolio_id)
     and (t.account_id is null or a.id = t.account_id)
    where a.status <> 'staged'));
  return null;
end;
$$;
-- A file confirmed (staged → in servicing): its first summary.
create function private.engine_dirty_after_confirmation()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
begin
  perform private.engine_summary_mark(array(select n.id from new_rows n join old_rows o on o.id = n.id
                                            where o.status = 'staged' and n.status <> 'staged'));
  return null;
end;
$$;
-- The debtor's public-body flag (R2192-31: the B2B accessories are hors calcul): the party's files.
create function private.engine_dirty_after_party()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
begin
  perform private.engine_summary_mark(array(
    select distinct ap.account_id from new_rows n join old_rows o on o.id = n.id
    join public.account_party ap on ap.party_id = n.id
    where n.public_body is distinct from o.public_body));
  return null;
end;
$$;
-- An owner's billing identity (a professional owner's legal rate is « autres cas »): the files it owns, when the
-- identity is new or its professional flag changed.
create function private.engine_dirty_after_billing_identity()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_orgs uuid[];
begin
  if tg_op = 'INSERT' then
    select array_agg(n.organization_id) into v_orgs from new_rows n;
  else
    select array_agg(n.organization_id) into v_orgs
    from new_rows n join old_rows o on o.organization_id = n.organization_id
    where n.is_professional is distinct from o.is_professional;
  end if;
  if v_orgs is not null then
    perform private.engine_summary_mark(array(select distinct o.account_id from public.claim_ownership_period o
                                              where o.owner_organization_id = any (v_orgs)));
  end if;
  return null;
end;
$$;
-- A file's ownership period (the servicing start and end, the owner): its file (a staged file's, at boarding, is
-- marked by its confirmation).
create function private.engine_dirty_after_ownership()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
begin
  perform private.engine_summary_mark(array(select distinct n.account_id from new_rows n));
  return null;
end;
$$;
-- A rate (a new semester, a correction) in force by today (Paris): the open files whose pack reads its index (design
-- §5.5; a future-dated row changes no summary before its day, when the nightly computes every file).
create function private.engine_dirty_after_rates()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_codes text[];
begin
  select array_agg(distinct v.pack_code) into v_codes
  from private.rule_pack_version v
  where v.indices && array(select distinct n.rate_index from new_rows n where n.valid_from <= private.paris_today());
  if v_codes is not null then
    perform private.engine_summary_mark(array(select a.id from public.account a
                                              where a.rule_pack_code = any (v_codes) and a.status not like 'closed%'));
  end if;
  return null;
end;
$$;
-- A pack's new version, its validation (the founder's) or its activation for a servicer: the open files of that pack
-- (of that servicer for an activation) — their figures, the pack's state on the page and `final` follow.
create function private.engine_dirty_after_packs()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
begin
  if tg_table_name = 'rule_pack_activation' then
    perform private.engine_summary_mark(array(
      select a.id from new_rows n join private.rule_pack_version v on v.id = n.version_id
      join public.account a on a.organization_id = n.organization_id and a.rule_pack_code = v.pack_code
      where a.status not like 'closed%'));
  elsif tg_table_name = 'rule_pack_validation' then
    perform private.engine_summary_mark(array(
      select a.id from public.account a
      where a.status not like 'closed%'
        and a.rule_pack_code in (select v.pack_code from new_rows n
                                 join private.rule_pack_version v on v.id = n.version_id)));
  else
    perform private.engine_summary_mark(array(
      select a.id from public.account a
      where a.status not like 'closed%' and a.rule_pack_code in (select n.pack_code from new_rows n)));
  end if;
  return null;
end;
$$;
create trigger account_confirmed_engine_summary_dirty after update on public.account
  referencing old table as old_rows new table as new_rows
  for each statement execute function private.engine_dirty_after_confirmation();
alter table public.account enable always trigger account_confirmed_engine_summary_dirty;
create trigger account_event_engine_summary_dirty after insert on public.account_event
  referencing new table as new_rows for each statement execute function private.engine_dirty_after_facts();
create trigger contract_terms_engine_summary_dirty after insert on public.contract_terms
  referencing new table as new_rows for each statement execute function private.engine_dirty_after_facts();
create trigger account_hold_engine_summary_dirty after insert on public.account_hold
  referencing new table as new_rows for each statement execute function private.engine_dirty_after_rows();
create trigger account_hold_lift_engine_summary_dirty after update on public.account_hold
  referencing new table as new_rows for each statement execute function private.engine_dirty_after_rows();
create trigger ledger_entry_engine_summary_dirty after insert on public.ledger_entry
  referencing new table as new_rows for each statement execute function private.engine_dirty_after_entries();
create trigger creditor_terms_engine_summary_dirty after insert on public.creditor_terms
  referencing new table as new_rows for each statement execute function private.engine_dirty_after_creditor_terms();
create trigger claim_policy_engine_summary_dirty after insert on public.claim_policy
  referencing new table as new_rows for each statement execute function private.engine_dirty_after_claim_policy();
alter table public.account_event enable always trigger account_event_engine_summary_dirty;
alter table public.contract_terms enable always trigger contract_terms_engine_summary_dirty;
alter table public.account_hold enable always trigger account_hold_engine_summary_dirty;
alter table public.account_hold enable always trigger account_hold_lift_engine_summary_dirty;
alter table public.ledger_entry enable always trigger ledger_entry_engine_summary_dirty;
alter table public.creditor_terms enable always trigger creditor_terms_engine_summary_dirty;
alter table public.claim_policy enable always trigger claim_policy_engine_summary_dirty;
create trigger party_engine_summary_dirty after update on public.party
  referencing old table as old_rows new table as new_rows
  for each statement execute function private.engine_dirty_after_party();
create trigger billing_identity_engine_summary_dirty after insert on public.billing_identity
  referencing new table as new_rows for each statement execute function private.engine_dirty_after_billing_identity();
create trigger billing_identity_change_engine_summary_dirty after update on public.billing_identity
  referencing old table as old_rows new table as new_rows
  for each statement execute function private.engine_dirty_after_billing_identity();
create trigger claim_ownership_period_engine_summary_dirty after insert on public.claim_ownership_period
  referencing new table as new_rows for each statement execute function private.engine_dirty_after_ownership();
create trigger claim_ownership_period_change_engine_summary_dirty after update on public.claim_ownership_period
  referencing new table as new_rows for each statement execute function private.engine_dirty_after_ownership();
create trigger rate_value_engine_summary_dirty after insert on public.rate_value
  referencing new table as new_rows for each statement execute function private.engine_dirty_after_rates();
create trigger rule_pack_version_engine_summary_dirty after insert on private.rule_pack_version
  referencing new table as new_rows for each statement execute function private.engine_dirty_after_packs();
create trigger rule_pack_validation_engine_summary_dirty after insert on public.rule_pack_validation
  referencing new table as new_rows for each statement execute function private.engine_dirty_after_packs();
create trigger rule_pack_activation_engine_summary_dirty after insert on private.rule_pack_activation
  referencing new table as new_rows for each statement execute function private.engine_dirty_after_packs();
alter table public.party enable always trigger party_engine_summary_dirty;
alter table public.billing_identity enable always trigger billing_identity_engine_summary_dirty;
alter table public.billing_identity enable always trigger billing_identity_change_engine_summary_dirty;
alter table public.claim_ownership_period enable always trigger claim_ownership_period_engine_summary_dirty;
alter table public.claim_ownership_period enable always trigger claim_ownership_period_change_engine_summary_dirty;
alter table public.rate_value enable always trigger rate_value_engine_summary_dirty;
alter table private.rule_pack_version enable always trigger rule_pack_version_engine_summary_dirty;
alter table public.rule_pack_validation enable always trigger rule_pack_validation_engine_summary_dirty;
alter table private.rule_pack_activation enable always trigger rule_pack_activation_engine_summary_dirty;

-- The nightly (design §5.4 « nightly and on change »): every open file of every servicer marked, one message each,
-- whatever waits.
create function private.queue_engine_summary_nightly()
returns integer
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_n integer;
begin
  with marked as (
    insert into private.engine_summary_dirty (stamp, account_id, organization_id)
    select nextval('private.engine_summary_stamp'), a.id, a.organization_id
    from public.account a
    where a.status <> 'staged' and a.status not like 'closed%'
    returning organization_id)
  select count(*) into v_n
  from (select pgmq.send('engine', jsonb_build_object('type', 'summary', 'organization_id', o.organization_id))
        from (select distinct m.organization_id from marked m) o) s;
  -- The log is empty between runs (each run deletes its marks), so autovacuum last analysed it empty: the planner
  -- would take the night's 50,000 marks for none (M3b-1 review round 1, DBC-2). Its statistics as marked.
  analyze private.engine_summary_dirty;
  return v_n;
end;
$$;
revoke execute on function private.queue_engine_summary_nightly() from public, anon, authenticated;
grant execute on function private.queue_engine_summary_nightly() to service_role;
select cron.schedule('engine-summary-nightly', '13 2 * * *', 'select private.queue_engine_summary_nightly()');

-- The job's chunk: up to p_limit dirty files of the servicer with their marks, one keyed scan of the log (its
-- (organization_id, account_id) index, in file order, stopping at the limit) — never a join of the log with itself,
-- which the planner, the log analysed empty, ran once per mark (M3b-1 review round 1, DBC-2).
create function private.engine_summary_dirty_chunk(p_organization_id uuid, p_limit integer)
returns table (account_id uuid, marks bigint[])
language sql
stable
security definer
set search_path = ''
set enable_seqscan = off
set enable_bitmapscan = off
as $$
  select d.account_id, array_agg(d.stamp order by d.stamp)
  from private.engine_summary_dirty d
  where d.organization_id = p_organization_id
  group by d.account_id
  order by d.account_id
  limit p_limit;
$$;
revoke execute on function private.engine_summary_dirty_chunk(uuid, integer) from public, anon, authenticated;
grant execute on function private.engine_summary_dirty_chunk(uuid, integer) to service_role;

-- The worker's writer. Each row carries its computation's `stamp` (a value of the same sequence taken by the job
-- before it read: a later computation has a higher one) and the dirty `marks` it computed from. An older computation
-- never overwrites a newer one; the marks of a summary written are deleted, exactly those (a file marked meanwhile
-- keeps its newer row); a summary not written keeps its marks (computed again). The file's tenant columns and
-- currency are the file's, never the caller's.
create function private.engine_summary_write(p_rows jsonb)
returns integer
language plpgsql
security definer
set search_path = ''
set enable_seqscan = off
as $$
declare
  v_written uuid[];
  v_marks bigint[];
  v_mark_accounts uuid[];
begin
  if exists (select 1 from jsonb_array_elements(p_rows) r
             left join public.account a on a.id = (r ->> 'account_id')::uuid
             where a.id is null or a.status = 'staged') then
    raise exception 'engine summary: a summary is for a confirmed file';
  end if;
  with written as (
    insert into public.account_engine_summary as s (
      account_id, organization_id, client_organization_id, portfolio_id, currency, as_of, status, computable,
      pack_version_id, pack_state, final, principal_minor, interest_minor, indemnity_minor, other_minor, total_minor,
      ledger_principal_minor, ledger_interest_minor, ledger_indemnity_minor, ledger_other_minor, ledger_total_minor,
      pending_minor, frozen_from, reasons, notes, inputs_hash, engine_version, stamp, computed_at)
    select a.id, a.organization_id, a.client_organization_id, a.portfolio_id, a.currency, (r ->> 'as_of')::date,
           r ->> 'status', (r ->> 'computable')::boolean, (r ->> 'pack_version_id')::uuid, r ->> 'pack_state',
           (r ->> 'pack_state') is not distinct from 'active' and (r ->> 'status') = 'ok',
           (r ->> 'principal_minor')::bigint, (r ->> 'interest_minor')::bigint, (r ->> 'indemnity_minor')::bigint,
           (r ->> 'other_minor')::bigint, (r ->> 'total_minor')::bigint,
           (r ->> 'ledger_principal_minor')::bigint, (r ->> 'ledger_interest_minor')::bigint,
           (r ->> 'ledger_indemnity_minor')::bigint, (r ->> 'ledger_other_minor')::bigint,
           (r ->> 'ledger_total_minor')::bigint, (r ->> 'pending_minor')::bigint, (r ->> 'frozen_from')::date,
           coalesce(r -> 'reasons', '[]'), coalesce(r -> 'notes', '[]'),
           r ->> 'inputs_hash', r ->> 'engine_version', (r ->> 'stamp')::bigint, now()
    from jsonb_array_elements(p_rows) r
    join public.account a on a.id = (r ->> 'account_id')::uuid
    on conflict (account_id) do update set
      as_of = excluded.as_of, status = excluded.status, computable = excluded.computable,
      pack_version_id = excluded.pack_version_id, pack_state = excluded.pack_state, final = excluded.final,
      principal_minor = excluded.principal_minor, interest_minor = excluded.interest_minor,
      indemnity_minor = excluded.indemnity_minor, other_minor = excluded.other_minor,
      total_minor = excluded.total_minor, ledger_principal_minor = excluded.ledger_principal_minor,
      ledger_interest_minor = excluded.ledger_interest_minor, ledger_indemnity_minor = excluded.ledger_indemnity_minor,
      ledger_other_minor = excluded.ledger_other_minor, ledger_total_minor = excluded.ledger_total_minor,
      pending_minor = excluded.pending_minor, frozen_from = excluded.frozen_from, reasons = excluded.reasons,
      notes = excluded.notes, inputs_hash = excluded.inputs_hash, engine_version = excluded.engine_version,
      stamp = excluded.stamp, computed_at = excluded.computed_at
    where s.stamp <= excluded.stamp
    returning s.account_id)
  select array_agg(w.account_id) into v_written from written w;
  -- the marks each written summary computed from, deleted by their stamps (the log's key; with its file: a mark the
  -- run did not read stays, so the file is computed again)
  select array_agg((m #>> '{}')::bigint), array_agg(w.account_id) into v_marks, v_mark_accounts
  from jsonb_array_elements(p_rows) r
  join unnest(v_written) w (account_id) on w.account_id = (r ->> 'account_id')::uuid
  cross join jsonb_array_elements(coalesce(r -> 'marks', '[]')) m;
  delete from private.engine_summary_dirty d
  where d.stamp = any (coalesce(v_marks, '{}'))
    and (d.stamp, d.account_id) in (select x.stamp, x.account_id
                                    from unnest(v_marks, v_mark_accounts) x (stamp, account_id));
  return coalesce(cardinality(v_written), 0);
end;
$$;
revoke execute on function private.engine_summary_write(jsonb) from public, anon, authenticated;
grant execute on function private.engine_summary_write(jsonb) to service_role;

-- A version's state for a servicer: activated (the founder validated it and the servicer's admin activated it after
-- a completed dry run), validated, or to validate.
create function private.rule_pack_state(p_organization_id uuid, p_version_id uuid)
returns text
language sql
stable
security definer
set search_path = ''
as $$
  select case
    when exists (select 1 from private.rule_pack_activation x
                 where x.organization_id = p_organization_id and x.version_id = p_version_id) then 'active'
    when exists (select 1 from public.rule_pack_validation v where v.version_id = p_version_id) then 'validated'
    else 'to_validate' end;
$$;
revoke execute on function private.rule_pack_state(uuid, uuid) from public, anon, authenticated;
grant execute on function private.rule_pack_state(uuid, uuid) to service_role;

------------------------------------------------------------------------------------------
-- 5. The file page's cards
------------------------------------------------------------------------------------------

-- What « Solde et calcul », « Faits de calcul » and « Conditions » show, for the file's staff (the portfolio's): amounts,
-- rates and multiples as text — never a JSON number a browser would read as a float.
create function public.account_calc_card(p_account_id uuid)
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
      'revision', v_version.revision, 'state', private.rule_pack_state(a.organization_id, v_version.id)) end,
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
