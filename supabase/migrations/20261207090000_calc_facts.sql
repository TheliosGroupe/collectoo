-- M3a-3 « Facts and ledger vocabulary » (ROADMAP M3-04 data, M3-05 ledger). Design docs/design/m3-calculation.md §3.3,
-- §5.2–§5.4, §9.4, §13, §17 row M3a-3; plan docs/design/m3a-3-plan.md; ADR-0015 « Facts and ledger vocabulary ».
-- Nothing here posts an engine entry: the engine comes with M3a-4, posting with M3c-1. This migration builds the facts
-- the engine will read (each with its evidence, through commands at aal2) and the walls its postings will meet.
--   1. the ledger vocabulary: ten components, three entry types, private.component_regime (design §5.3);
--   2. the facts per file (§5.2): account_event, contract_terms, creditor_terms, claim_policy, enforceable_title,
--      schedule_line, party.public_body — RLS, append-only (ALWAYS), the change log, tenant columns from the file;
--   3. private.engine_state (§5.4) and holds tied to their legal dates (§2.2 #11, R11), the legacy holds marked;
--   4. the commands, with evidence (idempotency key + request hash, compare and set, lock_timeout 2 s);
--   5. LG010 (the design's « LG009 », which M2c-7a took for the remitted-reversal cover): the guards of §3.3, in the
--      posting guard (private.ledger_posting_guard, redefined) and its engine pass (private.ledger_engine_faults);
--   6. ledger_post_set with reversal rows and the engine types; private.check_allocation_lines(), extracted from
--      private.post_allocations (both redefined);
--   7. a civil tape's notices and rates as facts at confirmation (private.complete_batch_confirmation, redefined).
-- Every redefinition is copied whole from its latest definition (file and line named above it), its settings and grants
-- restated.

------------------------------------------------------------------------------------------
-- 1. The ledger vocabulary (design §5.3)
------------------------------------------------------------------------------------------

insert into public.ledger_component (code, family, eba_field, sort_order, label_fr, reference) values
  ('contractual_interest',  'interest',  null, 21, 'Intérêts conventionnels échus',                   'contract; schedule'),
  ('late_interest',         'interest',  null, 22, 'Intérêts de retard',                              'C. conso L312-39; contractual late rate'),
  ('legal_interest',        'interest',  null, 23, 'Intérêts au taux légal',                          'C. civ. 1231-6'),
  ('late_penalty',          'interest',  null, 24, 'Pénalités de retard',                             'C. com. L441-10 II (family: OQ-55)'),
  ('capitalised_interest',  'interest',  null, 25, 'Intérêts capitalisés',                            'C. civ. 1343-2 (rank: OQ-63)'),
  ('statutory_indemnity',   'indemnity', null, 40, 'Indemnité légale de défaillance',                 'C. conso D312-16'),
  ('b2b_flat_indemnity',    'indemnity', null, 41, 'Indemnité forfaitaire pour frais de recouvrement', 'C. com. L441-10 II, D441-5'),
  ('contractual_indemnity', 'indemnity', null, 42, 'Indemnité contractuelle (clause pénale)',         'contract; C. civ. 1231-5'),
  ('procedure_cost',        'cost',      null, 60, 'Frais taxables',                                  'C. conso L312-38 al. 2 (title required)'),
  ('enforcement_cost',      'cost',      null, 61, 'Frais d''exécution forcée',                       'CPCE L111-8 al. 1 (title and act required)');
comment on table public.ledger_component is
  'Balance components: the seller''s (3.09–3.12) and the engine''s (M3a-3, design §5.3). There is no recovery fee '
  '(CPCE L111-8 al. 2); engine components are raised only by engine entries (LG010).';

insert into public.ledger_entry_type (code, label_fr, allowed_books, requires_reason) values
  ('accrual',        'Intérêts comptabilisés',  array['debtor_receivable', 'owner_claim'], false),
  ('charge',         'Indemnité ou frais',      array['debtor_receivable', 'owner_claim'], false),
  ('capitalisation', 'Capitalisation',          array['debtor_receivable', 'owner_claim'], false);

-- What the engine may post per regime (= collectoo_worker.engine.packs.REGIME_WHITELIST, a test compares them): consumer
-- credit per L312-38 « Aucune indemnité ni aucuns frais autres que ceux mentionnés aux articles L. 312-39 et L. 312-40
-- ne peuvent être mis à la charge de l'emprunteur … » · « … le remboursement des frais taxables … »: its only cost is
-- the taxable costs (procedure_cost), not the enforcement costs of CPCE L111-8 al. 1, which no quoted text makes « frais
-- taxables » (review round 1, LAW-3; design §7.5's whitelist; ADR-0015 founder question); the others per design §5.3.
-- The seller's opening components are every regime's and are not listed. A cost needs an enforceable title (CPCE
-- L111-8).
create table private.component_regime (
  component text not null references public.ledger_component (code),
  legal_regime text not null check (legal_regime in (
    'consumer_credit_pre_ccd2', 'consumer_credit_ccd2', 'consumer_mortgage', 'professional_credit',
    'commercial_b2b', 'consumer_b2c', 'civil', 'judgment')),
  condition text not null check (condition in ('none', 'title_required')),
  primary key (legal_regime, component)
);
insert into private.component_regime (legal_regime, component, condition)
select r, c, case when c in ('procedure_cost', 'enforcement_cost') then 'title_required' else 'none' end
from (values
  ('consumer_credit_pre_ccd2', array['contractual_interest', 'late_interest', 'statutory_indemnity', 'procedure_cost']),
  ('consumer_credit_ccd2',     array['contractual_interest', 'late_interest', 'statutory_indemnity', 'procedure_cost']),
  ('consumer_mortgage',        array['enforcement_cost']),
  ('professional_credit',      array['contractual_interest', 'late_interest', 'legal_interest', 'capitalised_interest',
                                     'contractual_indemnity', 'enforcement_cost']),
  ('commercial_b2b',           array['late_penalty', 'b2b_flat_indemnity', 'enforcement_cost']),
  ('consumer_b2c',             array['legal_interest', 'enforcement_cost']),
  ('civil',                    array['enforcement_cost']),
  ('judgment',                 array['enforcement_cost'])) v (r, cs)
cross join unnest(v.cs) c;
create trigger component_regime_frozen before update or delete or truncate on private.component_regime
  for each statement execute function private.refuse_change();
alter table private.component_regime enable always trigger component_regime_frozen;
alter table private.component_regime enable row level security;
comment on table private.component_regime is
  'The engine''s whitelist per regime (design §5.3; INT-05): checked on every 1100 line of an engine entry or a '
  'correction (LG010). Written by migrations only.';

------------------------------------------------------------------------------------------
-- 2. Facts per file (design §5.2)
------------------------------------------------------------------------------------------

-- A percentage as text, as published: 0 ≤ r ≤ 100, at most 6 decimals (« 8.5 », « 10.000000 »); never a JSON number
-- (a reader would get a float back).
create function private.json_percent_ok(p jsonb)
returns boolean
language sql
immutable
parallel safe
set search_path = ''
as $$
  select case when jsonb_typeof(p) = 'string' and (p #>> '{}') ~ '^(0|[1-9][0-9]{0,2})(\.[0-9]{1,6})?$'
              then (p #>> '{}')::numeric <= 100 else false end;
$$;

-- An ISO calendar date as text (« 2026-02-28 »; « 2026-02-30 » is not one): the date, or null.
create function private.json_date(p jsonb)
returns date
language plpgsql
immutable
parallel safe
set search_path = ''
as $$
begin
  if jsonb_typeof(p) is distinct from 'string' or (p #>> '{}') !~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$'
     or ((p #>> '{}')::date)::text <> (p #>> '{}') then
    return null;
  end if;
  return (p #>> '{}')::date;
exception when others then
  return null;
end;
$$;
create function private.json_date_ok(p jsonb)
returns boolean
language sql
immutable
parallel safe
set search_path = ''
as $$ select private.json_date(p) is not null $$;

-- Contract terms, schema terms-1 (design §5.2; the Python twin is collectoo_worker.engine.terms, a test compares them).
create function private.contract_terms_ok(p jsonb)
returns boolean
language sql
immutable
parallel safe
set search_path = ''
as $$
  select coalesce(jsonb_typeof(p) = 'object' and p <> '{}'::jsonb
    and private.json_object_keys_ok(p, array['contract_rate_percent', 'rate_type', 'day_count', 'payment_frequency',
          'term_months', 'deferred_payment_months', 'first_due_date', 'instalment_minor', 'late_rate_percent',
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

-- The details of an event, per kind (design §5.2). A notice's legal date is its receipt when known, else its sending
-- (C. civ. 1231-6 « à compter de la mise en demeure »; the engine reads received_on); a judge's delay is dated from its
-- start.
create function private.account_event_details_ok(p_kind text, p jsonb, p_date date)
returns boolean
language sql
immutable
parallel safe
set search_path = ''
as $$
  select coalesce(jsonb_typeof(p) = 'object' and case p_kind
    when 'formal_notice' then
      private.json_object_keys_ok(p, array['sent_on', 'received_on', 'method', 'items', 'regularisation_days'],
                                  array['method'])
      and coalesce(jsonb_typeof(p -> 'sent_on'), 'null') in ('null', 'string')
      and coalesce(jsonb_typeof(p -> 'received_on'), 'null') in ('null', 'string')
      and (jsonb_typeof(p -> 'sent_on') is distinct from 'string' or private.json_date_ok(p -> 'sent_on'))
      and (jsonb_typeof(p -> 'received_on') is distinct from 'string' or private.json_date_ok(p -> 'received_on'))
      and coalesce(private.json_date(p -> 'received_on'), private.json_date(p -> 'sent_on')) is not null
      and coalesce(private.json_date(p -> 'received_on') >= private.json_date(p -> 'sent_on'), true)
      and p_date = coalesce(private.json_date(p -> 'received_on'), private.json_date(p -> 'sent_on'))
      and jsonb_typeof(p -> 'method') = 'string'
      and (p ->> 'method') in ('lrar', 'lre', 'bailiff', 'letter', 'hand', 'unknown')
      and (not p ? 'items' or private.json_string_set_ok(p -> 'items', 1000,
             '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$', null))
      and (coalesce(jsonb_typeof(p -> 'regularisation_days'), 'null') = 'null'
           or private.json_int_between(p -> 'regularisation_days', 0, 365))
    when 'acceleration' then
      private.json_object_keys_ok(p, array['notice_event_id'], '{}')
      and (coalesce(jsonb_typeof(p -> 'notice_event_id'), 'null') = 'null'
           or (jsonb_typeof(p -> 'notice_event_id') = 'string'
               and (p ->> 'notice_event_id') ~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'))
    when 'collective_proceeding_opened' then
      private.json_object_keys_ok(p, array['kind', 'court'], array['kind'])
      and jsonb_typeof(p -> 'kind') = 'string' and (p ->> 'kind') in ('sauvegarde', 'redressement', 'liquidation')
      and (coalesce(jsonb_typeof(p -> 'court'), 'null') = 'null' or private.json_text_ok(p -> 'court', 200))
    when 'surendettement_measures' then
      private.json_object_keys_ok(p, array['kind'], array['kind']) and private.json_text_ok(p -> 'kind', 100)
    when 'judicial_delay' then
      private.json_object_keys_ok(p, array['from', 'to', 'reduced_rate', 'capital_first'],
                                  array['from', 'to', 'reduced_rate', 'capital_first'])
      and private.json_date(p -> 'to') >= private.json_date(p -> 'from') and p_date = private.json_date(p -> 'from')
      and jsonb_typeof(p -> 'reduced_rate') = 'boolean' and jsonb_typeof(p -> 'capital_first') = 'boolean'
    when 'judgment' then
      private.json_object_keys_ok(p, array['court', 'case_ref'], array['court', 'case_ref'])
      and private.json_text_ok(p -> 'court', 200) and private.json_text_ok(p -> 'case_ref', 100)
    when 'judgment_enforceable' then
      private.json_object_keys_ok(p, array['basis'], array['basis']) and private.json_text_ok(p -> 'basis', 500)
    when 'jex_decision' then
      private.json_object_keys_ok(p, array['majoration_pp'], array['majoration_pp'])
      and private.json_percent_ok(p -> 'majoration_pp')
    when 'collective_proceeding_closed' then private.json_object_keys_ok(p, '{}', '{}')
    when 'surendettement_admissible' then private.json_object_keys_ok(p, '{}', '{}')
    when 'interest_forfeiture' then private.json_object_keys_ok(p, '{}', '{}')
    when 'rescheduling' then private.json_object_keys_ok(p, '{}', '{}')
    when 'acknowledgement' then private.json_object_keys_ok(p, '{}', '{}')
    when 'court_claim_filed' then private.json_object_keys_ok(p, '{}', '{}')
    else false end, false);
$$;

create table public.account_event (
  id uuid primary key default gen_random_uuid(),
  organization_id uuid not null,
  client_organization_id uuid not null,
  portfolio_id uuid not null,
  account_id uuid not null,
  claim_item_id uuid,
  kind text not null check (kind in ('formal_notice', 'acceleration', 'collective_proceeding_opened',
                                     'collective_proceeding_closed', 'surendettement_admissible',
                                     'surendettement_measures', 'judicial_delay', 'judgment', 'judgment_enforceable',
                                     'jex_decision', 'interest_forfeiture', 'rescheduling', 'acknowledgement',
                                     'court_claim_filed')),
  event_date date not null,                     -- the legal date (Paris business date)
  details jsonb not null default '{}',
  evidence_document_id uuid references public.document (id),
  source text not null check (source in ('tape', 'ops', 'client', 'system')),
  boarding_batch_id uuid references public.boarding_batch (id),
  source_row_ref text check (length(source_row_ref) between 1 and 200),
  voids_event_id uuid references public.account_event (id),
  account_hold_id uuid references public.account_hold (id),
  reason text check (reason is null or length(btrim(reason)) between 1 and 2000),
  recorded_at timestamptz not null default now(),
  recorded_by uuid,
  -- the file by its primary key: the tenant columns are the file's (private.fact_scope_guard, ALWAYS), and a composite
  -- key's check could be planned on another index of account (a read of a client's files per row, CI-scale)
  constraint account_event_account_fk foreign key (account_id) references public.account (id),
  constraint account_event_item_fk foreign key (claim_item_id, account_id) references public.claim_item (id, account_id),
  -- evidence for every fact: a document, or the tape and its row (enough for no kind that adds a charge or late
  -- interest on its own, design §7.5, D8); a void names what it voids and why
  constraint account_event_evidence check (voids_event_id is not null or evidence_document_id is not null
                                           or (source = 'tape' and boarding_batch_id is not null
                                               and source_row_ref is not null)),
  constraint account_event_void check (voids_event_id is null or (reason is not null and account_hold_id is null)),
  constraint account_event_details check (voids_event_id is not null
                                          or private.account_event_details_ok(kind, details, event_date)),
  constraint account_event_hold_kind check (account_hold_id is null
                                            or kind in ('surendettement_admissible', 'collective_proceeding_opened'))
);
create unique index account_event_voids_uq on public.account_event (voids_event_id) where voids_event_id is not null;
create index account_event_account_idx on public.account_event (account_id, event_date);
create index account_event_hold_idx on public.account_event (account_hold_id) where account_hold_id is not null;
create index account_event_portfolio_idx on public.account_event (portfolio_id);
create index account_event_batch_idx on public.account_event (boarding_batch_id) where boarding_batch_id is not null;
comment on table public.account_event is
  'Facts per file with their legal date and evidence (design §5.2): append-only; a correction is a voiding event. '
  'Surendettement admissibility and collective-proceeding openings are tied to their hold (account_hold_id).';

-- Whether a fact was voided, whether contract terms were superseded: one probe of the unique index each (a function
-- with its own settings is never inlined, so no anti-join over the whole table is ever planned around it).
create function private.account_event_voided(p_event_id uuid)
returns boolean
language sql
stable
set search_path = ''
as $$ select exists (select 1 from public.account_event v where v.voids_event_id = p_event_id) $$;
-- A fact is on a confirmed file; its tenant columns are the file's, its author the session's, its time the
-- transaction's; its evidence is a document of the file's client (and file, when the document names one).
create function private.fact_scope_guard()
returns trigger
language plpgsql
set search_path = ''
as $$
declare
  a public.account;
begin
  select * into a from public.account where id = new.account_id;
  if not found or a.status = 'staged' then
    raise exception '%: the file is not confirmed', tg_table_name using errcode = 'check_violation';
  end if;
  new.organization_id := a.organization_id;
  new.client_organization_id := a.client_organization_id;
  new.portfolio_id := a.portfolio_id;
  new.recorded_at := now();
  new.recorded_by := auth.uid();
  if new.evidence_document_id is not null and not exists (
       select 1 from public.document d
       where d.id = new.evidence_document_id and d.organization_id = a.organization_id
         and d.client_organization_id = a.client_organization_id and (d.account_id is null or d.account_id = a.id)) then
    raise exception '%: the evidence is not a document of this file', tg_table_name using errcode = 'check_violation';
  end if;
  return new;
end;
$$;

create function private.account_event_guard()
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
  -- Cass. 1re civ. 3 juin 2015: an acceleration needs « une mise en demeure restée sans effet, précisant le délai »:
  -- when it names its notice, a live one of the same file, dated on or before it
  if new.kind = 'acceleration' and (new.details ->> 'notice_event_id') is not null and not exists (
       select 1 from public.account_event n
       where n.id = (new.details ->> 'notice_event_id')::uuid and n.account_id = new.account_id
         and n.kind = 'formal_notice' and n.voids_event_id is null and n.event_date <= new.event_date
         and not private.account_event_voided(n.id)) then
    raise exception 'account event: the acceleration''s notice is not a live notice of this file dated on or before it'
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

create trigger account_event_scope before insert on public.account_event
  for each row execute function private.fact_scope_guard();
create trigger account_event_guard before insert on public.account_event
  for each row execute function private.account_event_guard();
create trigger account_event_append_only before update or delete or truncate on public.account_event
  for each statement execute function private.refuse_change();
create trigger account_event_change_log after insert on public.account_event
  for each row execute function private.log_change();
alter table public.account_event enable always trigger account_event_scope;
alter table public.account_event enable always trigger account_event_guard;
alter table public.account_event enable always trigger account_event_append_only;

-- Contract terms (terms-1): attached to the contract or an item, never time-sliced; a correction supersedes from origin.
create table public.contract_terms (
  id uuid primary key default gen_random_uuid(),
  organization_id uuid not null,
  client_organization_id uuid not null,
  portfolio_id uuid not null,
  account_id uuid not null,
  claim_item_id uuid,
  terms jsonb not null check (private.contract_terms_ok(terms)),
  evidence_document_id uuid references public.document (id),
  source text not null check (source in ('tape', 'ops', 'client')),
  boarding_batch_id uuid references public.boarding_batch (id),
  source_row_ref text check (length(source_row_ref) between 1 and 200),
  supersedes_id uuid references public.contract_terms (id),
  reason text check (reason is null or length(btrim(reason)) between 1 and 2000),
  recorded_at timestamptz not null default now(),
  recorded_by uuid,
  -- the file by its primary key: the tenant columns are the file's (private.fact_scope_guard, ALWAYS), and a composite
  -- key's check could be planned on another index of account (a read of a client's files per row, CI-scale)
  constraint contract_terms_account_fk foreign key (account_id) references public.account (id),
  constraint contract_terms_item_fk foreign key (claim_item_id, account_id) references public.claim_item (id, account_id),
  constraint contract_terms_evidence check (evidence_document_id is not null
                                            or (source = 'tape' and boarding_batch_id is not null
                                                and source_row_ref is not null)),
  constraint contract_terms_correction check (supersedes_id is null or reason is not null)
);
-- one root per (file, item) and one successor per row: a chain, whose head is the current terms
create unique index contract_terms_root_uq on public.contract_terms
  (account_id, coalesce(claim_item_id, '00000000-0000-0000-0000-000000000000'::uuid)) where supersedes_id is null;
create unique index contract_terms_supersedes_uq on public.contract_terms (supersedes_id) where supersedes_id is not null;
create index contract_terms_portfolio_idx on public.contract_terms (portfolio_id);
create index contract_terms_account_idx on public.contract_terms (account_id);
comment on table public.contract_terms is
  'Contract terms per file or item (schema terms-1, design §5.2): append-only; the head of each chain is current.';

create function private.contract_terms_superseded(p_terms_id uuid)
returns boolean
language sql
stable
set search_path = ''
as $$ select exists (select 1 from public.contract_terms s where s.supersedes_id = p_terms_id) $$;

revoke execute on function private.account_event_voided(uuid), private.contract_terms_superseded(uuid)
  from public, anon, authenticated;

create function private.contract_terms_guard()
returns trigger
language plpgsql
set search_path = ''
as $$
begin
  if new.supersedes_id is not null and not exists (
       select 1 from public.contract_terms s
       where s.id = new.supersedes_id and s.account_id = new.account_id
         and s.claim_item_id is not distinct from new.claim_item_id) then
    raise exception 'contract terms: a correction supersedes terms of the same file and item'
      using errcode = 'check_violation';
  end if;
  return new;
end;
$$;
create trigger contract_terms_scope before insert on public.contract_terms
  for each row execute function private.fact_scope_guard();
create trigger contract_terms_guard before insert on public.contract_terms
  for each row execute function private.contract_terms_guard();
create trigger contract_terms_append_only before update or delete or truncate on public.contract_terms
  for each statement execute function private.refuse_change();
create trigger contract_terms_change_log after insert on public.contract_terms
  for each row execute function private.log_change();
alter table public.contract_terms enable always trigger contract_terms_scope;
alter table public.contract_terms enable always trigger contract_terms_guard;
alter table public.contract_terms enable always trigger contract_terms_append_only;

-- The client's late-payment clause (its CGV), by the invoices' issue date; never re-rates an earlier invoice.
create table public.creditor_terms (
  id uuid primary key default gen_random_uuid(),
  organization_id uuid not null,
  client_organization_id uuid not null references public.organization (id),
  portfolio_id uuid references public.portfolio (id),
  applies_to_invoices_issued_from date not null,
  penalty_clause text not null check (penalty_clause in ('cgv_rate', 'no_clause', 'unknown')),
  cgv_rate_percent numeric(9, 6) check (cgv_rate_percent > 0 and cgv_rate_percent <= 100),
  evidence_document_id uuid references public.document (id),
  supersedes_id uuid references public.creditor_terms (id),
  reason text not null check (length(btrim(reason)) between 1 and 2000),
  recorded_at timestamptz not null default now(),
  recorded_by uuid,
  constraint creditor_terms_rate check ((penalty_clause = 'cgv_rate') = (cgv_rate_percent is not null)),
  constraint creditor_terms_evidence check (penalty_clause = 'unknown' or evidence_document_id is not null)
);
create unique index creditor_terms_root_uq on public.creditor_terms
  (client_organization_id, coalesce(portfolio_id, '00000000-0000-0000-0000-000000000000'::uuid),
   applies_to_invoices_issued_from) where supersedes_id is null;
create unique index creditor_terms_supersedes_uq on public.creditor_terms (supersedes_id) where supersedes_id is not null;
comment on table public.creditor_terms is
  'The client''s penalty clause (cgv_rate | no_clause | unknown) by invoice issue date (design §2.2 #5, §5.2): '
  'append-only; the head of each chain is current.';

create function private.creditor_terms_guard()
returns trigger
language plpgsql
set search_path = ''
as $$
declare
  c public.organization;
begin
  select * into c from public.organization where id = new.client_organization_id;
  if c.servicer_organization_id is null then
    raise exception 'creditor terms: not a client of a servicer' using errcode = 'check_violation';
  end if;
  new.organization_id := c.servicer_organization_id;
  new.recorded_at := now();
  new.recorded_by := auth.uid();
  if new.portfolio_id is not null and not exists (
       select 1 from public.portfolio p where p.id = new.portfolio_id and p.client_organization_id = c.id) then
    raise exception 'creditor terms: the portfolio is not the client''s' using errcode = 'check_violation';
  end if;
  if new.evidence_document_id is not null
     and not private.client_document_of(new.evidence_document_id, c.id, 'mandate_document') then
    raise exception 'creditor terms: the evidence is one of the client''s mandate documents (the CGV)'
      using errcode = 'check_violation';
  end if;
  if new.supersedes_id is not null and not exists (
       select 1 from public.creditor_terms s
       where s.id = new.supersedes_id and s.client_organization_id = new.client_organization_id
         and s.portfolio_id is not distinct from new.portfolio_id
         and s.applies_to_invoices_issued_from = new.applies_to_invoices_issued_from) then
    raise exception 'creditor terms: a correction supersedes the same client''s terms of the same date'
      using errcode = 'check_violation';
  end if;
  return new;
end;
$$;
create trigger creditor_terms_guard before insert on public.creditor_terms
  for each row execute function private.creditor_terms_guard();
create trigger creditor_terms_append_only before update or delete or truncate on public.creditor_terms
  for each statement execute function private.refuse_change();
create trigger creditor_terms_change_log after insert on public.creditor_terms
  for each row execute function private.log_change();
alter table public.creditor_terms enable always trigger creditor_terms_guard;
alter table public.creditor_terms enable always trigger creditor_terms_append_only;

-- The accessories the mandate claims (R124-3 1° « … avec l'indication distincte des différents éléments … »; D3):
-- versions per scope (mandate, portfolio, file, item: the most specific wins), prospective; a waiver from origin is the
-- only retroactive instruction and only lowers what is claimed.
create table public.claim_policy (
  id uuid primary key default gen_random_uuid(),
  organization_id uuid not null,
  client_organization_id uuid not null references public.organization (id),
  mandate_id uuid not null references public.mandate (id),
  portfolio_id uuid references public.portfolio (id),
  account_id uuid references public.account (id),
  claim_item_id uuid references public.claim_item (id),
  version integer not null check (version >= 1),
  effective_from date not null,
  claimed_components text[] not null check (claimed_components <@ array['contractual_interest', 'late_interest',
    'legal_interest', 'late_penalty', 'capitalised_interest', 'statutory_indemnity', 'b2b_flat_indemnity',
    'contractual_indemnity', 'procedure_cost', 'enforcement_cost']),
  pre_cutoff text not null check (pre_cutoff in ('from_legal_start', 'from_servicing_start')),
  waiver_scope text check (waiver_scope in ('from_date', 'from_origin')),
  mandate_clause_ref text not null check (length(btrim(mandate_clause_ref)) between 1 and 200),
  evidence_document_id uuid not null references public.document (id),
  reason text not null check (length(btrim(reason)) between 1 and 2000),
  recorded_at timestamptz not null default now(),
  recorded_by uuid,
  constraint claim_policy_scope check ((claim_item_id is null or account_id is not null)
                                       and (account_id is null or portfolio_id is not null))
);
create unique index claim_policy_version_uq on public.claim_policy
  (mandate_id, coalesce(portfolio_id, '00000000-0000-0000-0000-000000000000'::uuid),
   coalesce(account_id, '00000000-0000-0000-0000-000000000000'::uuid),
   coalesce(claim_item_id, '00000000-0000-0000-0000-000000000000'::uuid), version);
create index claim_policy_client_idx on public.claim_policy (client_organization_id);
comment on table public.claim_policy is
  'Accessories claimed per mandate, portfolio, file or item (R124-3 1°, design §5.2, D3): versioned, prospective; '
  'no row: principal and the seller''s figures only.';

create function private.claim_policy_guard()
returns trigger
language plpgsql
set search_path = ''
as $$
declare
  m public.mandate;
begin
  select * into m from public.mandate where id = new.mandate_id;
  new.organization_id := m.organization_id;
  new.client_organization_id := m.client_organization_id;
  new.recorded_at := now();
  new.recorded_by := auth.uid();
  if (new.portfolio_id is not null and not exists (
        select 1 from public.portfolio p where p.id = new.portfolio_id and p.mandate_id = m.id))
     or (new.account_id is not null and not exists (
        select 1 from public.account a where a.id = new.account_id and a.portfolio_id = new.portfolio_id))
     or (new.claim_item_id is not null and not exists (
        select 1 from public.claim_item i where i.id = new.claim_item_id and i.account_id = new.account_id)) then
    raise exception 'claim policy: the scope is not under this mandate' using errcode = 'check_violation';
  end if;
  if not private.client_document_of(new.evidence_document_id, m.client_organization_id, 'mandate_document') then
    raise exception 'claim policy: the evidence is one of the client''s mandate documents' using errcode = 'check_violation';
  end if;
  return new;
end;
$$;
create trigger claim_policy_guard before insert on public.claim_policy
  for each row execute function private.claim_policy_guard();
create trigger claim_policy_append_only before update or delete or truncate on public.claim_policy
  for each statement execute function private.refuse_change();
create trigger claim_policy_change_log after insert on public.claim_policy
  for each row execute function private.log_change();
alter table public.claim_policy enable always trigger claim_policy_guard;
alter table public.claim_policy enable always trigger claim_policy_append_only;

-- An enforceable title (the cost guard reads it: CPCE L111-8).
create table public.enforceable_title (
  id uuid primary key default gen_random_uuid(),
  organization_id uuid not null,
  client_organization_id uuid not null,
  portfolio_id uuid not null,
  account_id uuid not null,
  kind text not null check (kind in ('judgment', 'injonction_de_payer', 'notarial_deed')),
  decision_date date not null,
  enforceable_on date not null,
  basis text not null check (length(btrim(basis)) between 1 and 500),
  evidence_document_id uuid not null references public.document (id),
  recorded_at timestamptz not null default now(),
  recorded_by uuid,
  -- the file by its primary key: the tenant columns are the file's (private.fact_scope_guard, ALWAYS), and a composite
  -- key's check could be planned on another index of account (a read of a client's files per row, CI-scale)
  constraint enforceable_title_account_fk foreign key (account_id) references public.account (id),
  constraint enforceable_title_dates check (enforceable_on >= decision_date)
);
create index enforceable_title_account_idx on public.enforceable_title (account_id, enforceable_on);
create index enforceable_title_portfolio_idx on public.enforceable_title (portfolio_id);
create trigger enforceable_title_scope before insert on public.enforceable_title
  for each row execute function private.fact_scope_guard();
create trigger enforceable_title_append_only before update or delete or truncate on public.enforceable_title
  for each statement execute function private.refuse_change();
create trigger enforceable_title_change_log after insert on public.enforceable_title
  for each row execute function private.log_change();
alter table public.enforceable_title enable always trigger enforceable_title_scope;
alter table public.enforceable_title enable always trigger enforceable_title_append_only;

-- A schedule (imported or rebuilt): immutable; written by the schedule import of M3b-3.
create table public.schedule_line (
  organization_id uuid not null,
  client_organization_id uuid not null,
  portfolio_id uuid not null,
  account_id uuid not null,
  claim_item_id uuid not null,
  schedule_version integer not null check (schedule_version >= 1),
  seq integer not null check (seq >= 1),
  due_date date not null,
  capital_minor bigint not null check (capital_minor >= 0),
  interest_minor bigint not null check (interest_minor >= 0),
  insurance_minor bigint not null check (insurance_minor >= 0),
  crd_after_minor bigint not null check (crd_after_minor >= 0),
  source text not null check (source in ('imported', 'rebuilt')),
  boarding_batch_id uuid references public.boarding_batch (id),
  recorded_at timestamptz not null default now(),
  recorded_by uuid,
  evidence_document_id uuid references public.document (id),
  primary key (account_id, schedule_version, seq),
  -- the file by its primary key: the tenant columns are the file's (private.fact_scope_guard, ALWAYS), and a composite
  -- key's check could be planned on another index of account (a read of a client's files per row, CI-scale)
  constraint schedule_line_account_fk foreign key (account_id) references public.account (id),
  constraint schedule_line_item_fk foreign key (claim_item_id, account_id) references public.claim_item (id, account_id)
);
create index schedule_line_portfolio_idx on public.schedule_line (portfolio_id);
create trigger schedule_line_scope before insert on public.schedule_line
  for each row execute function private.fact_scope_guard();
create trigger schedule_line_append_only before update or delete or truncate on public.schedule_line
  for each statement execute function private.refuse_change();
create trigger schedule_line_change_log after insert on public.schedule_line
  for each row execute function private.log_change('account_id', 'schedule_version', 'seq');
alter table public.schedule_line enable always trigger schedule_line_scope;
alter table public.schedule_line enable always trigger schedule_line_append_only;

-- A debtor that is a public body: B2B accessories are hors calcul (C. comm. pub. R2192-31, design §1).
alter table public.party add column public_body boolean;
comment on column public.party.public_body is
  'A public body (B2B accessories hors calcul, design §1); set by ops (set_party_public_body), null: not known.';

-- RLS: the portfolio's staff (aal2) and the client's members read a file's facts; a client-level row (creditor terms,
-- a mandate's policy, without a portfolio) is read by the servicer's staff and the client's members, a row scoped to a
-- portfolio (or a file or an item of it) by those who read the portfolio (review round 1, DBP-5: as the ledger's
-- pooled rows). No write policy: the commands and the confirmation job are definer functions.
alter table public.account_event enable row level security;
alter table public.contract_terms enable row level security;
alter table public.creditor_terms enable row level security;
alter table public.claim_policy enable row level security;
alter table public.enforceable_title enable row level security;
alter table public.schedule_line enable row level security;
create policy account_event_read on public.account_event for select to authenticated
  using (portfolio_id = any ((select private.readable_portfolio_ids())::uuid[]));
create policy contract_terms_read on public.contract_terms for select to authenticated
  using (portfolio_id = any ((select private.readable_portfolio_ids())::uuid[]));
create policy enforceable_title_read on public.enforceable_title for select to authenticated
  using (portfolio_id = any ((select private.readable_portfolio_ids())::uuid[]));
create policy schedule_line_read on public.schedule_line for select to authenticated
  using (portfolio_id = any ((select private.readable_portfolio_ids())::uuid[]));
create policy creditor_terms_read on public.creditor_terms for select to authenticated
  using (portfolio_id = any ((select private.readable_portfolio_ids())::uuid[])
         or (portfolio_id is null and (organization_id = any ((select private.staff_org_ids())::uuid[])
                                       or client_organization_id = any ((select private.client_org_ids())::uuid[]))));
create policy claim_policy_read on public.claim_policy for select to authenticated
  using (portfolio_id = any ((select private.readable_portfolio_ids())::uuid[])
         or (portfolio_id is null and (organization_id = any ((select private.staff_org_ids())::uuid[])
                                       or client_organization_id = any ((select private.client_org_ids())::uuid[]))));
revoke all on public.account_event, public.contract_terms, public.creditor_terms, public.claim_policy,
  public.enforceable_title, public.schedule_line, private.component_regime from anon, authenticated, service_role;
grant select on public.account_event, public.contract_terms, public.creditor_terms, public.claim_policy,
  public.enforceable_title, public.schedule_line to authenticated, service_role;
grant select on private.component_regime to service_role;

------------------------------------------------------------------------------------------
-- 3. The engine's state per file (design §5.4) and holds tied to their legal dates (§2.2 #11, R11)
------------------------------------------------------------------------------------------

create table private.engine_state (
  account_id uuid primary key references public.account (id),
  organization_id uuid not null references public.organization (id),
  dirty_from date,                      -- the dirty triggers come with M3c-1 (design §17)
  posted_through date,
  fact_stamp bigint not null default 0,
  last_inputs_hash text check (last_inputs_hash ~ '^[0-9a-f]{64}$'),
  last_run_id uuid,
  status text not null default 'ok' check (status in ('ok', 'provisional', 'blocked', 'hors_calcul', 'review_pending')),
  status_reasons jsonb not null default '{}' check (jsonb_typeof(status_reasons) = 'object'),
  updated_at timestamptz not null default now()
);
alter table private.engine_state enable row level security;
revoke all on private.engine_state from anon, authenticated, service_role;
grant select on private.engine_state to service_role;
comment on table private.engine_state is
  'The engine''s state per file (design §5.4). M3a-3 writes one reason only: legal_date_missing (the holds of a '
  'surendettement or collective proceeding without their legal date, R11).';

create index account_hold_account_idx on public.account_hold (account_id);

-- A file is « blocked: date légale à saisir » while one of its surendettement or collective-proceeding holds (active or
-- lifted: lifting never resumes interest, §2.2 #11) has no live event giving its legal date. Recomputed for the files
-- given, by their keys.
create function private.refresh_legal_dates(p_account_ids uuid[])
returns void
language plpgsql
security definer
set search_path = ''
set enable_seqscan = off
as $$
begin
  with f as (select distinct u.id from unnest(p_account_ids) u (id) where u.id is not null),
  missing as (
    select f.id as account_id,
           (select coalesce(jsonb_agg(h.id order by h.started_at, h.id), '[]'::jsonb)
            from public.account_hold h
            where h.account_id = f.id and h.kind in ('surendettement', 'collective_proceeding')
              and not exists (select 1 from public.account_event e
                              where e.account_hold_id = h.id and e.voids_event_id is null
                                and not private.account_event_voided(e.id)))
             as holds
    from f)
  insert into private.engine_state as s (account_id, organization_id, status, status_reasons)
  select m.account_id, a.organization_id, 'blocked', jsonb_build_object('legal_date_missing', m.holds)
  from missing m join public.account a on a.id = m.account_id
  where m.holds <> '[]'::jsonb
  on conflict (account_id) do update
    set status_reasons = s.status_reasons || excluded.status_reasons, status = 'blocked', updated_at = now();
  update private.engine_state s
  set status_reasons = s.status_reasons - 'legal_date_missing',
      status = case when (s.status_reasons - 'legal_date_missing') = '{}'::jsonb then 'ok' else s.status end,
      updated_at = now()
  where s.account_id = any (p_account_ids) and s.status_reasons ? 'legal_date_missing'
    and not exists (select 1 from public.account_hold h
                    where h.account_id = s.account_id and h.kind in ('surendettement', 'collective_proceeding')
                      and not exists (select 1 from public.account_event e
                                      where e.account_hold_id = h.id and e.voids_event_id is null
                                        and not private.account_event_voided(e.id)));
end;
$$;

create function private.legal_dates_after_hold()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
begin
  perform private.refresh_legal_dates(array(select distinct n.account_id from new_rows n
                                            where n.kind in ('surendettement', 'collective_proceeding')));
  return null;
end;
$$;
create function private.legal_dates_after_event()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
begin
  perform private.refresh_legal_dates(array(select distinct n.account_id from new_rows n
                                            where n.account_hold_id is not null
                                               or (n.voids_event_id is not null
                                                   and n.kind in ('surendettement_admissible',
                                                                  'collective_proceeding_opened'))));
  return null;
end;
$$;
create trigger account_hold_legal_dates after insert on public.account_hold
  referencing new table as new_rows for each statement execute function private.legal_dates_after_hold();
create trigger account_event_legal_dates after insert on public.account_event
  referencing new table as new_rows for each statement execute function private.legal_dates_after_event();
alter table public.account_hold enable always trigger account_hold_legal_dates;
alter table public.account_event enable always trigger account_event_legal_dates;

------------------------------------------------------------------------------------------
-- 4. The commands (design §5: definer, aal2, idempotency key + request hash, compare and set, under 8 s)
------------------------------------------------------------------------------------------

-- The live events of a file (not a void, not voided).
create function private.account_event_live(p_event_id uuid)
returns boolean
language sql
stable
set search_path = ''
as $$
  select exists (select 1 from public.account_event e where e.id = p_event_id and e.voids_event_id is null)
     and not private.account_event_voided(p_event_id);
$$;

create function public.record_account_event(p_idempotency_key text, p_account_id uuid, p_kind text, p_event_date date,
                                            p_details jsonb, p_evidence_document_id uuid, p_reason text,
                                            p_expected_last_event_id uuid)
returns uuid
language plpgsql
security definer
set search_path = ''
set lock_timeout = '2s'
as $$
declare
  a public.account;
  v_request jsonb := jsonb_build_object('account_id', p_account_id, 'kind', p_kind, 'event_date', p_event_date,
                                        'details', p_details, 'evidence_document_id', p_evidence_document_id,
                                        'reason', nullif(btrim(coalesce(p_reason, '')), ''),
                                        'expected_last_event_id', p_expected_last_event_id);
  v_result jsonb;
  v_id uuid;
begin
  select * into a from public.account where id = p_account_id for update;
  if not found or not private.has_role(a.organization_id, array['admin', 'ops_manager']) then
    raise exception 'not allowed' using errcode = 'insufficient_privilege';
  end if;
  v_result := private.command_replay('record_account_event', p_idempotency_key, v_request);
  if v_result is not null then
    return (v_result ->> 'event_id')::uuid;
  end if;
  -- compare and set: the latest event the page showed
  if (select e.id from public.account_event e where e.account_id = a.id order by e.recorded_at desc, e.id desc limit 1)
     is distinct from p_expected_last_event_id then
    raise exception 'account event: the file''s facts changed since they were read (stale page)'
      using errcode = 'check_violation';
  end if;
  if p_kind in ('surendettement_admissible', 'collective_proceeding_opened') then
    raise exception 'account event: % comes with its hold (place_account_hold, record_hold_legal_date)', p_kind
      using errcode = 'check_violation';
  end if;
  if p_evidence_document_id is null then
    raise exception 'account event: the evidence is required' using errcode = 'check_violation';
  end if;
  if p_event_date is null or p_event_date > private.paris_today() then
    raise exception 'account event: a fact is never dated in the future' using errcode = 'check_violation';
  end if;
  if not private.account_event_details_ok(p_kind, coalesce(p_details, '{}'), p_event_date) then
    raise exception 'account event: the details do not fit a % (or its date)', p_kind using errcode = 'check_violation';
  end if;
  insert into public.account_event (account_id, kind, event_date, details, evidence_document_id, source, reason)
  values (a.id, p_kind, p_event_date, coalesce(p_details, '{}'), p_evidence_document_id, 'ops',
          nullif(btrim(coalesce(p_reason, '')), ''))
  returning id into v_id;
  perform private.command_record('record_account_event', p_idempotency_key, v_request, jsonb_build_object('event_id', v_id));
  return v_id;
end;
$$;

create function public.void_account_event(p_idempotency_key text, p_event_id uuid, p_reason text)
returns uuid
language plpgsql
security definer
set search_path = ''
set lock_timeout = '2s'
as $$
declare
  e public.account_event;
  v_reason text := nullif(btrim(coalesce(p_reason, '')), '');
  v_request jsonb := jsonb_build_object('event_id', p_event_id, 'reason', nullif(btrim(coalesce(p_reason, '')), ''));
  v_result jsonb;
  v_id uuid;
begin
  perform 1 from public.account a where a.id = (select x.account_id from public.account_event x where x.id = p_event_id)
  for update of a;
  select * into e from public.account_event where id = p_event_id;
  if not found or not private.has_role(e.organization_id, array['admin', 'ops_manager']) then
    raise exception 'not allowed' using errcode = 'insufficient_privilege';
  end if;
  v_result := private.command_replay('void_account_event', p_idempotency_key, v_request);
  if v_result is not null then
    return (v_result ->> 'event_id')::uuid;
  end if;
  if v_reason is null or length(v_reason) > 2000 then
    raise exception 'account event: a void needs a reason' using errcode = 'check_violation';
  end if;
  if not private.account_event_live(e.id) then
    raise exception 'account event: only a live fact is voided, once' using errcode = 'check_violation';
  end if;
  insert into public.account_event (account_id, kind, event_date, details, source, voids_event_id, reason)
  values (e.account_id, e.kind, e.event_date, '{}', 'ops', e.id, v_reason)
  returning id into v_id;
  perform private.command_record('void_account_event', p_idempotency_key, v_request, jsonb_build_object('event_id', v_id));
  return v_id;
end;
$$;

-- The legal date of a surendettement (admissibility) or collective-proceeding (opening) hold that has none.
create function public.record_hold_legal_date(p_idempotency_key text, p_hold_id uuid, p_legal_date date, p_details jsonb,
                                              p_evidence_document_id uuid)
returns uuid
language plpgsql
security definer
set search_path = ''
set lock_timeout = '2s'
as $$
declare
  h public.account_hold;
  v_kind text;
  v_request jsonb := jsonb_build_object('hold_id', p_hold_id, 'legal_date', p_legal_date, 'details', p_details,
                                        'evidence_document_id', p_evidence_document_id);
  v_result jsonb;
  v_id uuid;
begin
  perform 1 from public.account a where a.id = (select x.account_id from public.account_hold x where x.id = p_hold_id)
  for update of a;
  select * into h from public.account_hold where id = p_hold_id for update;
  if not found or not private.has_role(h.organization_id, array['admin', 'ops_manager']) then
    raise exception 'not allowed' using errcode = 'insufficient_privilege';
  end if;
  v_result := private.command_replay('record_hold_legal_date', p_idempotency_key, v_request);
  if v_result is not null then
    return (v_result ->> 'event_id')::uuid;
  end if;
  v_kind := case h.kind when 'surendettement' then 'surendettement_admissible'
                        when 'collective_proceeding' then 'collective_proceeding_opened' end;
  if v_kind is null then
    raise exception 'hold: only a surendettement or collective-proceeding hold has a legal date'
      using errcode = 'check_violation';
  end if;
  if exists (select 1 from public.account_event e where e.account_hold_id = h.id and private.account_event_live(e.id)) then
    raise exception 'hold: its legal date is recorded (void it to correct it)' using errcode = 'check_violation';
  end if;
  if p_legal_date is null or p_legal_date > private.paris_today() then
    raise exception 'hold: the legal date is required and never in the future' using errcode = 'check_violation';
  end if;
  if not private.account_event_details_ok(v_kind, coalesce(p_details, '{}'), p_legal_date) then
    raise exception 'hold: the details do not fit a % (an opening names its kind)', v_kind
      using errcode = 'check_violation';
  end if;
  insert into public.account_event (account_id, kind, event_date, details, evidence_document_id, source,
                                    account_hold_id, reason)
  values (h.account_id, v_kind, p_legal_date, coalesce(p_details, '{}'),
          coalesce(p_evidence_document_id, h.evidence_document_id), 'ops', h.id, h.reason)
  returning id into v_id;
  perform private.command_record('record_hold_legal_date', p_idempotency_key, v_request,
                                 jsonb_build_object('event_id', v_id));
  return v_id;
end;
$$;

create function public.record_contract_terms(p_idempotency_key text, p_account_id uuid, p_claim_item_id uuid,
                                             p_terms jsonb, p_evidence_document_id uuid, p_supersedes_id uuid,
                                             p_reason text)
returns uuid
language plpgsql
security definer
set search_path = ''
set lock_timeout = '2s'
as $$
declare
  a public.account;
  v_request jsonb := jsonb_build_object('account_id', p_account_id, 'claim_item_id', p_claim_item_id, 'terms', p_terms,
                                        'evidence_document_id', p_evidence_document_id, 'supersedes_id', p_supersedes_id,
                                        'reason', nullif(btrim(coalesce(p_reason, '')), ''));
  v_result jsonb;
  v_current uuid;
  v_id uuid;
begin
  select * into a from public.account where id = p_account_id for update;
  if not found or not private.has_role(a.organization_id, array['admin', 'ops_manager']) then
    raise exception 'not allowed' using errcode = 'insufficient_privilege';
  end if;
  v_result := private.command_replay('record_contract_terms', p_idempotency_key, v_request);
  if v_result is not null then
    return (v_result ->> 'terms_id')::uuid;
  end if;
  if p_terms is null or not private.contract_terms_ok(p_terms) then
    raise exception 'contract terms: the terms do not fit terms-1' using errcode = 'check_violation';
  end if;
  if p_evidence_document_id is null then
    raise exception 'contract terms: the evidence is required' using errcode = 'check_violation';
  end if;
  -- compare and set: the current terms (the head of the chain) the page showed
  select t.id into v_current from public.contract_terms t
  where t.account_id = a.id and t.claim_item_id is not distinct from p_claim_item_id
    and not private.contract_terms_superseded(t.id);
  if v_current is distinct from p_supersedes_id then
    raise exception 'contract terms: they are not the current terms (stale page)' using errcode = 'check_violation';
  end if;
  insert into public.contract_terms (account_id, claim_item_id, terms, evidence_document_id, source, supersedes_id,
                                     reason)
  values (a.id, p_claim_item_id, p_terms, p_evidence_document_id, 'ops', p_supersedes_id,
          nullif(btrim(coalesce(p_reason, '')), ''))
  returning id into v_id;
  perform private.command_record('record_contract_terms', p_idempotency_key, v_request, jsonb_build_object('terms_id', v_id));
  return v_id;
end;
$$;

create function public.record_creditor_terms(p_idempotency_key text, p_client_organization_id uuid, p_portfolio_id uuid,
                                             p_applies_from date, p_penalty_clause text, p_cgv_rate_percent text,
                                             p_evidence_document_id uuid, p_supersedes_id uuid, p_reason text)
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
                                        'reason', nullif(btrim(coalesce(p_reason, '')), ''));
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
  if p_applies_from is null or p_penalty_clause is null or p_penalty_clause not in ('cgv_rate', 'no_clause', 'unknown')
     or (p_penalty_clause = 'cgv_rate') <> (p_cgv_rate_percent is not null)
     or not (case when p_cgv_rate_percent is null then true
                  when private.json_percent_ok(to_jsonb(p_cgv_rate_percent)) then p_cgv_rate_percent::numeric > 0
                  else false end) then
    raise exception 'creditor terms: a CGV rate (a percentage, six decimals at most), « no clause » or « unknown »'
      using errcode = 'check_violation';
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
                                     penalty_clause, cgv_rate_percent, evidence_document_id, supersedes_id, reason)
  values (c.id, p_portfolio_id, p_applies_from, p_penalty_clause, p_cgv_rate_percent::numeric, p_evidence_document_id,
          p_supersedes_id, btrim(p_reason))
  returning id into v_id;
  perform private.command_record('record_creditor_terms', p_idempotency_key, v_request, jsonb_build_object('terms_id', v_id));
  return v_id;
end;
$$;

create function public.set_claim_policy(p_idempotency_key text, p_mandate_id uuid, p_portfolio_id uuid,
                                        p_account_id uuid, p_claim_item_id uuid, p_claimed_components text[],
                                        p_pre_cutoff text, p_waiver_scope text, p_effective_from date,
                                        p_mandate_clause_ref text, p_evidence_document_id uuid,
                                        p_expected_version integer, p_reason text)
returns uuid
language plpgsql
security definer
set search_path = ''
set lock_timeout = '2s'
as $$
declare
  m public.mandate;
  v_request jsonb := jsonb_build_object('mandate_id', p_mandate_id, 'portfolio_id', p_portfolio_id,
                                        'account_id', p_account_id, 'claim_item_id', p_claim_item_id,
                                        'claimed_components', to_jsonb(p_claimed_components), 'pre_cutoff', p_pre_cutoff,
                                        'waiver_scope', p_waiver_scope, 'effective_from', p_effective_from,
                                        'mandate_clause_ref', p_mandate_clause_ref,
                                        'evidence_document_id', p_evidence_document_id,
                                        'expected_version', p_expected_version,
                                        'reason', nullif(btrim(coalesce(p_reason, '')), ''));
  v_result jsonb;
  v_latest integer;
  v_first date;
  v_from date := p_effective_from;
  v_id uuid;
begin
  select * into m from public.mandate where id = p_mandate_id for update;
  if not found or not private.has_role(m.organization_id, array['admin']) then
    raise exception 'not allowed' using errcode = 'insufficient_privilege';
  end if;
  v_result := private.command_replay('set_claim_policy', p_idempotency_key, v_request);
  if v_result is not null then
    return (v_result ->> 'policy_id')::uuid;
  end if;
  if p_claimed_components is null or array_position(p_claimed_components, null) is not null
     or not (p_claimed_components <@ array['contractual_interest', 'late_interest', 'legal_interest', 'late_penalty',
             'capitalised_interest', 'statutory_indemnity', 'b2b_flat_indemnity', 'contractual_indemnity',
             'procedure_cost', 'enforcement_cost'])
     or (select count(distinct c) from unnest(p_claimed_components) c) <> cardinality(p_claimed_components) then
    raise exception 'claim policy: the claimed components are engine components, each named once'
      using errcode = 'check_violation';
  end if;
  if p_pre_cutoff is null or p_pre_cutoff not in ('from_legal_start', 'from_servicing_start')
     or (p_waiver_scope is not null and p_waiver_scope not in ('from_date', 'from_origin'))
     or nullif(btrim(coalesce(p_mandate_clause_ref, '')), '') is null
     or nullif(btrim(coalesce(p_reason, '')), '') is null or p_evidence_document_id is null then
    raise exception 'claim policy: the pre-cut-off choice, the mandate''s clause, its document and a reason are required'
      using errcode = 'check_violation';
  end if;
  -- compare and set on the scope's latest version
  select max(p.version), min(p.effective_from) into v_latest, v_first from public.claim_policy p
  where p.mandate_id = m.id and p.portfolio_id is not distinct from p_portfolio_id
    and p.account_id is not distinct from p_account_id and p.claim_item_id is not distinct from p_claim_item_id;
  if v_latest is distinct from p_expected_version then
    raise exception 'claim policy: the scope''s latest version is not the one shown (stale page)'
      using errcode = 'check_violation';
  end if;
  if p_waiver_scope = 'from_origin' then
    -- the only retroactive instruction: it only lowers what every earlier version claimed, from the first one
    if v_latest is null or exists (
         select 1 from public.claim_policy p
         where p.mandate_id = m.id and p.portfolio_id is not distinct from p_portfolio_id
           and p.account_id is not distinct from p_account_id and p.claim_item_id is not distinct from p_claim_item_id
           and not (p_claimed_components <@ p.claimed_components)) then
      raise exception 'claim policy: a waiver from origin only lowers what every earlier version claimed'
        using errcode = 'check_violation';
    end if;
    v_from := v_first;
  elsif v_from is null or v_from <= private.paris_today() then
    raise exception 'claim policy: a policy is prospective (from tomorrow at the earliest): it never re-allocates '
                    'earlier payments' using errcode = 'check_violation';
  end if;
  insert into public.claim_policy (mandate_id, portfolio_id, account_id, claim_item_id, version, effective_from,
                                   claimed_components, pre_cutoff, waiver_scope, mandate_clause_ref,
                                   evidence_document_id, reason)
  values (m.id, p_portfolio_id, p_account_id, p_claim_item_id, coalesce(v_latest, 0) + 1, v_from,
          p_claimed_components, p_pre_cutoff, p_waiver_scope, btrim(p_mandate_clause_ref), p_evidence_document_id,
          btrim(p_reason))
  returning id into v_id;
  perform private.command_record('set_claim_policy', p_idempotency_key, v_request, jsonb_build_object('policy_id', v_id));
  return v_id;
end;
$$;

create function public.record_enforceable_title(p_idempotency_key text, p_account_id uuid, p_kind text,
                                                p_decision_date date, p_enforceable_on date, p_basis text,
                                                p_evidence_document_id uuid)
returns uuid
language plpgsql
security definer
set search_path = ''
set lock_timeout = '2s'
as $$
declare
  a public.account;
  v_request jsonb := jsonb_build_object('account_id', p_account_id, 'kind', p_kind, 'decision_date', p_decision_date,
                                        'enforceable_on', p_enforceable_on, 'basis', p_basis,
                                        'evidence_document_id', p_evidence_document_id);
  v_result jsonb;
  v_id uuid;
begin
  select * into a from public.account where id = p_account_id for update;
  if not found or not private.has_role(a.organization_id, array['admin', 'ops_manager']) then
    raise exception 'not allowed' using errcode = 'insufficient_privilege';
  end if;
  v_result := private.command_replay('record_enforceable_title', p_idempotency_key, v_request);
  if v_result is not null then
    return (v_result ->> 'title_id')::uuid;
  end if;
  if p_evidence_document_id is null then
    raise exception 'enforceable title: the evidence is required' using errcode = 'check_violation';
  end if;
  if p_decision_date is null or p_enforceable_on is null or p_enforceable_on < p_decision_date
     or p_enforceable_on > private.paris_today() then
    raise exception 'enforceable title: enforceable on or after its decision, never in the future'
      using errcode = 'check_violation';
  end if;
  insert into public.enforceable_title (account_id, kind, decision_date, enforceable_on, basis, evidence_document_id)
  values (a.id, p_kind, p_decision_date, p_enforceable_on, btrim(coalesce(p_basis, '')), p_evidence_document_id)
  returning id into v_id;
  perform private.command_record('record_enforceable_title', p_idempotency_key, v_request,
                                 jsonb_build_object('title_id', v_id));
  return v_id;
end;
$$;

create function public.set_party_public_body(p_idempotency_key text, p_party_id uuid, p_public_body boolean,
                                             p_expected boolean, p_reason text)
returns void
language plpgsql
security definer
set search_path = ''
set lock_timeout = '2s'
as $$
declare
  p public.party;
  v_request jsonb := jsonb_build_object('party_id', p_party_id, 'public_body', p_public_body, 'expected', p_expected,
                                        'reason', nullif(btrim(coalesce(p_reason, '')), ''));
begin
  select * into p from public.party where id = p_party_id for update;
  if not found or not private.has_role(p.organization_id, array['admin', 'ops_manager']) then
    raise exception 'not allowed' using errcode = 'insufficient_privilege';
  end if;
  if private.command_replay('set_party_public_body', p_idempotency_key, v_request) is not null then
    return;
  end if;
  if p.public_body is distinct from p_expected then
    raise exception 'party: the value changed since it was read (stale page)' using errcode = 'check_violation';
  end if;
  if nullif(btrim(coalesce(p_reason, '')), '') is null then
    raise exception 'party: a reason is required' using errcode = 'check_violation';
  end if;
  update public.party set public_body = p_public_body where id = p.id;
  perform private.command_record('set_party_public_body', p_idempotency_key, v_request, jsonb_build_object('ok', true));
end;
$$;

------------------------------------------------------------------------------------------
-- Holds take their legal date (design §2.2 #11)
------------------------------------------------------------------------------------------

-- public.place_account_hold, re-created from 20261109150000_payment_matching.sql (line 807; SECURITY DEFINER, search_path
-- '', lock_timeout 2s; its grants restated below). M3a-3: two parameters with defaults, so it is dropped and created
-- again (a signature change cannot be « create or replace »); every six-argument call still resolves to it. With
-- p_legal_date a surendettement (the admissibility) or collective-proceeding (the opening judgment) hold writes its event,
-- tied to it, in the same transaction; without it the hold is placed as before (its protective effect never waits) and
-- the file is blocked until ops give the date. The request hash of a call without them is unchanged. The scopes are
-- unchanged (the engine ignores them, design §3.4). Nothing else changes.
drop function public.place_account_hold(text, uuid, text, text, uuid, text);
create function public.place_account_hold(p_idempotency_key text, p_account_id uuid, p_kind text,
                                          p_legal_basis text, p_evidence_document_id uuid, p_reason text,
                                          p_legal_date date default null, p_event_details jsonb default null)
returns uuid
language plpgsql
security definer
set search_path = ''
set lock_timeout = '2s'
as $$
declare
  a public.account;
  v_reason text := btrim(coalesce(p_reason, ''));
  v_request jsonb;
  v_result jsonb;
  v_id uuid;
begin
  -- FOR UPDATE: serialised with the gating of a match run on this file (it holds the file FOR KEY SHARE)
  select * into a from public.account where id = p_account_id for update;
  if not found or not private.has_role(a.organization_id, array['admin', 'ops_manager']) then
    raise exception 'not allowed' using errcode = 'insufficient_privilege';
  end if;
  v_request := jsonb_build_object('account_id', p_account_id, 'kind', p_kind, 'legal_basis', p_legal_basis,
                                  'evidence_document_id', p_evidence_document_id, 'reason', v_reason)
               -- (M3a-3) the legal date and its details, only when given: a replay of an earlier call keeps
               -- its request hash
               || jsonb_strip_nulls(jsonb_build_object('legal_date', p_legal_date,
                                                       'event_details', p_event_details));
  v_result := private.command_replay('place_account_hold', p_idempotency_key, v_request);
  if v_result is not null then
    return (v_result ->> 'hold_id')::uuid;
  end if;
  if v_reason = '' or length(v_reason) > 2000 then
    raise exception 'a reason is required' using errcode = 'check_violation';
  end if;
  if p_kind is null or p_kind not in ('dispute', 'surendettement', 'collective_proceeding', 'recalled', 'wrong_party') then
    raise exception 'unknown hold kind' using errcode = 'check_violation';
  end if;
  if p_kind in ('surendettement', 'collective_proceeding') and p_evidence_document_id is null then
    raise exception 'evidence is required for this hold' using errcode = 'check_violation';
  end if;
  if exists (select 1 from public.account_hold h where h.account_id = a.id and h.kind = p_kind and h.ended_at is null) then
    raise exception 'the file already has this hold' using errcode = 'check_violation';
  end if;
  -- (M3a-3, design §2.2 #11) a surendettement or collective-proceeding hold takes the legal date of its event (the
  -- admissibility, the opening judgment), written with it; no other hold has one
  if p_legal_date is not null and p_kind not in ('surendettement', 'collective_proceeding') then
    raise exception 'only a surendettement or collective-proceeding hold has a legal date' using errcode = 'check_violation';
  end if;
  if p_legal_date is not null and (p_legal_date > private.paris_today()
     or not private.account_event_details_ok(case p_kind when 'surendettement' then 'surendettement_admissible'
                                                         else 'collective_proceeding_opened' end,
                                             coalesce(p_event_details, '{}'), p_legal_date)) then
    raise exception 'hold: the legal date is never in the future, and its details fit its event (an opening names its kind)'
      using errcode = 'check_violation';
  end if;
  insert into public.account_hold (organization_id, client_organization_id, portfolio_id, account_id, kind, legal_basis,
                                   scope, evidence_document_id, reason, decided_by)
  values (a.organization_id, a.client_organization_id, a.portfolio_id, a.id, p_kind, nullif(btrim(p_legal_basis), ''),
          case p_kind when 'surendettement' then array['outbound', 'payment_requests']
                      when 'collective_proceeding' then array['outbound', 'payment_requests', 'accruals']
                      else array['outbound'] end,
          p_evidence_document_id, v_reason, auth.uid())
  returning id into v_id;
  -- (M3a-3) its event, tied to it; without one the file is « blocked: date légale à saisir » (the hold's trigger,
  -- private.refresh_legal_dates) until ops record it (record_hold_legal_date)
  if p_legal_date is not null then
    insert into public.account_event (account_id, kind, event_date, details, evidence_document_id, source,
                                      account_hold_id, reason)
    values (a.id, case p_kind when 'surendettement' then 'surendettement_admissible'
                              else 'collective_proceeding_opened' end,
            p_legal_date, coalesce(p_event_details, '{}'), p_evidence_document_id, 'ops', v_id, v_reason);
  end if;
  perform private.regate_account(a.id);
  perform private.command_record('place_account_hold', p_idempotency_key, v_request, jsonb_build_object('hold_id', v_id));
  return v_id;
end;
$$;


-- (M3a-3, design §9.4 d) The reversal rows of a ledger_post_set request: a row of type reversal names the entry it
-- reverses and nothing else; its scope (account, client, payment) and its lines are that entry's, negated, on the same
-- ledger accounts (pg_temp._lps_rev_acct). ledger_reverse's refusals apply. Each reversed entry and its lines are read
-- by their keys (enable_seqscan off: a probe per reversed entry whatever the statistics). Called by
-- private.ledger_post_set only (no grant).
create function private.ledger_post_set_reversals()
returns void
language plpgsql
set search_path = ''
set enable_seqscan = off
as $$
declare
  v_bad text;
begin
  drop table if exists pg_temp._lps_rev;
  create temp table _lps_rev (entry_no integer primary key, target_id uuid, organization_id uuid, account_id uuid,
                              client_organization_id uuid, payment_id uuid, entry_type text,
                              target_reverses uuid, boarding_batch_id uuid) on commit drop;
  drop table if exists pg_temp._lps_rev_acct;
  create temp table _lps_rev_acct (entry_no integer, line_no integer, ledger_account_id uuid,
                                   primary key (entry_no, line_no)) on commit drop;
  if exists (select 1 from pg_temp._lps_entry x where x.entry_type = 'reversal') then
    select min(x.entry_no::text) into v_bad from pg_temp._lps_entry x
    where x.entry_type = 'reversal'
      and (x.reverses_entry_id is null or x.account_id is not null or x.client_organization_id is not null
           or x.payment_id is not null or x.engine_version is not null or x.inputs_hash is not null
           or x.rule_pack_version_id is not null
           or exists (select 1 from pg_temp._lps_line l where l.entry_no = x.entry_no));
    if v_bad is not null then
      raise exception 'ledger: reversal row % names the entry it reverses and nothing else: its scope and lines are that entry''s',
        v_bad using errcode = 'LG006';
    end if;
    insert into pg_temp._lps_rev
    select x.entry_no, t.id, t.organization_id, t.account_id, t.client_organization_id, t.payment_id, t.entry_type,
           t.reverses_entry_id, t.boarding_batch_id
    from pg_temp._lps_entry x
    left join lateral (select y.id, y.organization_id, y.account_id, y.client_organization_id, y.payment_id,
                              y.entry_type, y.reverses_entry_id, y.boarding_batch_id
                       from public.ledger_entry y where y.id = x.reverses_entry_id offset 0) t on true
    where x.entry_type = 'reversal';
    -- never an unknown entry, another servicer's, a reversal, a cash_in (ledger_reverse's rules), one reversed already
    -- by another entry (a replay of the same key excepted) or twice in the request (the entries named twice, found once
    -- by one grouping before the rows are checked: review round 1, DBP-3)
    select min(r.entry_no::text) into v_bad
    from pg_temp._lps_rev r join pg_temp._lps_entry x on x.entry_no = r.entry_no
    where r.target_id is null or r.organization_id <> x.organization_id or r.target_reverses is not null
       or r.entry_type = 'cash_in'
       or exists (select 1 from public.ledger_entry z
                  where z.reverses_entry_id = r.target_id
                    and not (z.organization_id = x.organization_id and z.idempotency_key = x.idempotency_key))
       or x.reverses_entry_id = any (array(select w.reverses_entry_id from pg_temp._lps_entry w
                                           where w.entry_type = 'reversal' and w.reverses_entry_id is not null
                                           group by w.reverses_entry_id having count(*) > 1));
    if v_bad is not null then
      raise exception 'ledger: reversal row % names an entry that cannot be reversed (unknown, another servicer''s, a reversal, a cash_in, or reversed already)',
        v_bad using errcode = 'LG003';
    end if;
    update pg_temp._lps_entry x
    set account_id = r.account_id, client_organization_id = r.client_organization_id, payment_id = r.payment_id,
        source_type = coalesce(x.source_type, 'ledger_entry'), source_id = coalesce(x.source_id, r.target_id::text)
    from pg_temp._lps_rev r where r.entry_no = x.entry_no;
    insert into pg_temp._lps_rev_acct (entry_no, line_no, ledger_account_id)
    select r.entry_no, p.line_no, p.ledger_account_id
    from pg_temp._lps_rev r
    cross join lateral (select q.line_no, q.ledger_account_id from public.ledger_posting q
                        where q.entry_id = r.target_id offset 0) p;
    insert into pg_temp._lps_line (entry_no, line_no, book, amount_minor, currency, claim_item_id, component,
                                   bank_account_id)
    select r.entry_no, p.line_no, la.book, -p.amount_minor, p.currency, la.claim_item_id, la.component,
           la.bank_account_id
    from pg_temp._lps_rev r
    cross join lateral (select q.line_no, q.amount_minor, q.currency, q.ledger_account_id from public.ledger_posting q
                        where q.entry_id = r.target_id offset 0) p
    cross join lateral (select y.book, y.claim_item_id, y.component, y.bank_account_id from public.ledger_account y
                        where y.id = p.ledger_account_id offset 0) la;
  end if;
end;
$$;
revoke execute on function private.ledger_post_set_reversals() from public, anon, authenticated, service_role;

------------------------------------------------------------------------------------------
-- 5. The engine's entries and their walls (design §3.3, §5.3; LG010)
------------------------------------------------------------------------------------------

-- private.ledger_entry_verify, redefined from 20261203090000_close_out_fixes.sql (line 219; same signature and settings —
-- set search_path '', set enable_seqscan off —; a trigger's function, no grant). M3a-3 review round 1 (ML-1): I6 also
-- checks a capitalisation, and a capitalisation's credit is one that I6 keeps from going below zero from its date on
-- (like an allocation's), so capitalised interest is always interest that was due, whatever is posted after it.
-- Nothing else changes.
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

  -- I6: a receivable credited by an allocation or a netting dated D never goes below zero from D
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
      select a.ledger_account_id, a.has_cr, a.has_dr,
             (select min(q.effective_date) from public.ledger_posting q
              where q.ledger_account_id = a.ledger_account_id and q.amount_minor < 0
                and (select e.entry_type from public.ledger_entry e where e.id = q.entry_id)
                    in ('allocation', 'netting', 'capitalisation')) as d_cr,
             (select min(q.effective_date) from public.ledger_posting q
              where q.ledger_account_id = a.ledger_account_id and q.amount_minor > 0
                and (select e.entry_type from public.ledger_entry e where e.id = q.entry_id) = 'netting') as d_dr
      from (select p.ledger_account_id, bool_or(p.amount_minor < 0) as has_cr, bool_or(p.amount_minor > 0) as has_dr
            from public.ledger_posting p
            where p.entry_id = new.id
              and (select la.book from public.ledger_account la where la.id = p.ledger_account_id) = 'debtor_receivable'
            group by p.ledger_account_id) a
    ) x
    cross join lateral (
      select min(r.bal) filter (where r.d >= x.d_cr) as low, max(r.bal) filter (where r.d >= x.d_dr) as high
      from (select g.d, sum(g.s) over (order by g.d) as bal
            from (select q.effective_date as d, sum(q.amount_minor) as s from public.ledger_posting q
                  where q.ledger_account_id = x.ledger_account_id group by q.effective_date) g) r
    ) w
    where (x.has_cr and x.d_cr is not null and w.low < 0)
       or (x.has_dr and x.d_dr is not null and w.high > 0);
    if v_bad is not null then
      raise exception 'ledger: entry % would overdraw receivable %', new.id, v_bad using errcode = 'LG007';
    end if;
  end if;
  return null;
end;
$$;


alter table public.ledger_entry add constraint ledger_entry_engine_meta check (
  entry_type not in ('accrual', 'charge', 'capitalisation')
  or (engine_version is not null and inputs_hash is not null and rule_pack_version_id is not null
      and source_type = 'engine' and account_id is not null));

-- The engine pass of the posting guard (LG010): the first fault of the statement's receivable lines (pg_temp._lg10_line,
-- written by the guard), or null. Entry-level faults first, then line-level ones, each with the text it rests on:
--   * the pack version is the account's pack's (design §5.3, ADR-0005 « Every ledger entry posted by the engine records
--     the pack version »);
--   * no capitalisation on a consumer file (Cass. 1re civ. 9 févr. 2012, 11-14.605 « … fait obstacle à l'application de
--     la capitalisation des intérêts … ») nor after an opening (C. com. L622-28 « … les intérêts échus de ces créances
--     ne peuvent produire des intérêts. »);
--   * no charge on or after an admissibility (C. conso L722-14 « … ne peuvent produire d'intérêts ou générer de pénalités
--     de retard à compter de la date de recevabilité … »), on or after an opening (C. com. L622-28 « … arrête le cours
--     … de tous intérêts de retard et majorations … »; L641-3 for a liquidation) nor inside a judge's delay (C. civ.
--     1343-5 al. 4 « Les majorations d'intérêts ou les pénalités prévues en cas de retard ne sont pas encourues pendant
--     le délai fixé par le juge. »). An accrual's date says nothing of the days it covers (design §9.1): its stops are
--     guarded on its segments, with M3c-1;
--   * (review round 1, LAW-6) no engine entry at all on a file « blocked: date légale à saisir » (private.engine_state
--     legal_date_missing: a surendettement or collective-proceeding hold without its legal date): the stops above read
--     that date, so until ops record it nothing can show an entry is before it (L722-14, L622-28; claiming less is
--     lawful);
--   * the regime's whitelist (private.component_regime; C. conso L312-38 for consumer credit);
--   * an engine component is raised only by an engine entry (or a reversal of a line that lowered it);
--   * the shapes: an accrual debits a stream's interest, a charge an indemnity or a cost, a capitalisation moves interest
--     of an item to its capitalised interest (Σ1100 per item = 0, per (entry, item) once: a window over the lines);
--   * (review round 1, ML-1, LAW-1) a capitalisation moves only interest that is due: each receivable it credits stays
--     at or above zero from its date on (private.receivable_low, the low I6 computes; C. civ. 1343-2 « Les intérêts
--     échus, dus au moins pour une année entière, produisent intérêt … »); I6 then keeps it so whatever is posted after;
--   * (review round 1, LAW-2) no penalties for a day that is not late: a late_penalty accrual dated p covers the days
--     before p (design §9.1), so p after the day following the due date (C. com. L441-10 II « … pénalités de retard
--     exigibles le jour suivant la date de règlement figurant sur la facture … »);
--   * a cost only by a charge on an enforceable title of the file, enforceable on or before the entry, with the act (a
--     document of the file, not a title's own evidence) as its source (CPCE L111-8 al. 1 and al. 2: « Les frais de
--     recouvrement entrepris sans titre exécutoire restent à la charge du créancier … »); a reversal restoring a cost
--     only restores what a charge the pass passed put there (review round 1, DBP-4);
--   * the €40 (C. com. D441-5 « … est fixé à 40 euros. »; L441-10 II): 4 000 cents, on a file in euros, on an item with a
--     due date, at most once per item net of reversals (CJUE C-370/21 pt 26 « … pour chaque paiement non effectué à
--     l'échéance … »), only after the due date (L441-10 II « … due au créancier dans le cas où les sommes dues sont
--     réglées après cette date », version 2026-09-01 read on LibreJustice; review round 1, LAW-2), not when an opening
--     is on or before the due date (L441-10 II « … le créancier ne peut invoquer
--     le bénéfice de ces indemnités lorsque l'ouverture d'une procédure … interdit le paiement à son échéance … »), not
--     while the debtor disputes it (C-370/21 pt 26 « … à moins que le débiteur ne soit pas responsable de ces retards »,
--     OQ-56), not when the seller already charged it (contract terms' seller_included).
-- Every read by its key, fenced (enable_seqscan off): a probe per line whatever the statistics.
create function private.ledger_engine_faults()
returns text
language plpgsql
security definer
set search_path = ''
set enable_seqscan = off
as $$
declare
  v text;
begin
  drop table if exists pg_temp._lg10_x;
  create temp table _lg10_x on commit drop as
  select l.entry_id, l.line_no, l.amount_minor, la.id as ledger_account_id, la.account_id, la.claim_item_id,
         la.component, c.family, e.entry_type, e.effective_date, e.source_id, e.rule_pack_version_id,
         a.legal_regime, a.currency, a.rule_pack_code, i.due_date,
         l.entry_id || ':' || l.line_no as k,
         -- (review round 1, DBP-2) Σ1100 of the line's (entry, item), once for all lines: no scan per line
         sum(l.amount_minor) over (partition by l.entry_id, la.claim_item_id) as item_sum
  from pg_temp._lg10_line l
  cross join lateral (select x.id, x.book, x.account_id, x.claim_item_id, x.component
                      from public.ledger_account x where x.id = l.ledger_account_id offset 0) la
  cross join lateral (select x.entry_type, x.effective_date, x.source_id, x.rule_pack_version_id
                      from public.ledger_entry x where x.id = l.entry_id offset 0) e
  cross join lateral (select x.legal_regime, x.currency, x.rule_pack_code
                      from public.account x where x.id = la.account_id offset 0) a
  cross join lateral (select x.family from public.ledger_component x where x.code = la.component offset 0) c
  left join lateral (select x.due_date from public.claim_item x where x.id = la.claim_item_id offset 0) i on true
  where la.book = 'debtor_receivable';

  select f.msg into v from (
    select 1 as pr, x.k, 'ledger: entry ' || x.entry_id || ' carries a rule-pack version that is not of its account''s pack ('
                         || coalesce(x.rule_pack_code, 'none') || '; design §5.3)' as msg
    from pg_temp._lg10_x x
    where x.entry_type in ('accrual', 'charge', 'capitalisation')
      and not exists (select 1 from private.rule_pack_version v
                      where v.id = x.rule_pack_version_id and v.pack_code = x.rule_pack_code)
    union all
    select 2, x.k, 'ledger: entry ' || x.entry_id || ' capitalises interest on a consumer file (' || x.legal_regime
                   || '; Cass. 1re civ. 9 févr. 2012, 11-14.605: no capitalisation for consumer credit)'
    from pg_temp._lg10_x x
    where x.entry_type = 'capitalisation'
      and x.legal_regime in ('consumer_credit_pre_ccd2', 'consumer_credit_ccd2', 'consumer_mortgage')
    union all
    select 3, x.k, 'ledger: entry ' || x.entry_id || ' capitalises interest after an opening judgment (C. com. L622-28 « … '
                   || 'les intérêts échus de ces créances ne peuvent produire des intérêts. »)'
    from pg_temp._lg10_x x
    where x.entry_type = 'capitalisation'
      and exists (select 1 from public.account_event ev
                  where ev.account_id = x.account_id and ev.kind = 'collective_proceeding_opened'
                    and ev.voids_event_id is null and ev.event_date <= x.effective_date
                    and not private.account_event_voided(ev.id))
    union all
    select 4, x.k, 'ledger: entry ' || x.entry_id || ' charges on or after the admissibility of a surendettement (C. conso '
                   || 'L722-14: no interest and no late penalty from the admissibility)'
    from pg_temp._lg10_x x
    where x.entry_type = 'charge'
      and exists (select 1 from public.account_event ev
                  where ev.account_id = x.account_id and ev.kind = 'surendettement_admissible'
                    and ev.voids_event_id is null and ev.event_date <= x.effective_date
                    and not private.account_event_voided(ev.id))
    union all
    select 5, x.k, 'ledger: entry ' || x.entry_id || ' charges on or after an opening judgment (C. com. L622-28, L641-3)'
    from pg_temp._lg10_x x
    where x.entry_type = 'charge'
      and exists (select 1 from public.account_event ev
                  where ev.account_id = x.account_id and ev.kind = 'collective_proceeding_opened'
                    and ev.voids_event_id is null and ev.event_date <= x.effective_date
                    and not private.account_event_voided(ev.id))
    union all
    select 6, x.k, 'ledger: entry ' || x.entry_id || ' charges during a judge''s delay (C. civ. 1343-5 al. 4)'
    from pg_temp._lg10_x x
    where x.entry_type = 'charge'
      and exists (select 1 from public.account_event ev
                  where ev.account_id = x.account_id and ev.kind = 'judicial_delay' and ev.voids_event_id is null
                    and ev.event_date <= x.effective_date
                    and private.json_date(ev.details -> 'to') >= x.effective_date
                    and not private.account_event_voided(ev.id))
    union all
    select 7, x.k, 'ledger: entry ' || x.entry_id || ' is on a file whose surendettement or collective-proceeding hold has '
                   || 'no legal date yet (« date légale à saisir »): nothing is accrued, charged or capitalised until ops '
                   || 'record it (C. conso L722-14, C. com. L622-28 stop them from that date)'
    from pg_temp._lg10_x x
    where x.entry_type in ('accrual', 'charge', 'capitalisation')
      and exists (select 1 from private.engine_state s
                  where s.account_id = x.account_id and s.status_reasons ? 'legal_date_missing')
    union all
    select 10, x.k, 'ledger: posting ' || x.k || ' puts ' || x.component || ' on a ' || x.legal_regime
                    || ' file, outside its regime''s components (design §5.3; C. conso L312-38 for consumer credit)'
    from pg_temp._lg10_x x
    where x.entry_type <> 'opening'
      and x.component not in ('principal', 'accrued_interest', 'other_balances', 'balancing_line')
      and not exists (select 1 from private.component_regime r
                      where r.legal_regime = x.legal_regime and r.component = x.component)
    union all
    select 11, x.k, 'ledger: posting ' || x.k || ' raises the engine component ' || x.component
                    || ' outside an engine entry: every amount comes from the engine'
    from pg_temp._lg10_x x
    where x.amount_minor > 0
      and x.component not in ('principal', 'accrued_interest', 'other_balances', 'balancing_line')
      and x.entry_type not in ('accrual', 'charge', 'capitalisation', 'reversal')
    union all
    select 12, x.k, 'ledger: posting ' || x.k || ' does not have the shape of an accrual (a debit of the interest a stream '
                    || 'accrues)'
    from pg_temp._lg10_x x
    where x.entry_type = 'accrual'
      and (x.amount_minor <= 0
           or x.component not in ('contractual_interest', 'late_interest', 'legal_interest', 'late_penalty'))
    union all
    select 12, x.k, 'ledger: posting ' || x.k || ' accrues penalties for days that are not late: an accrual dated '
                    || x.effective_date || ' covers the days before it, and penalties run from the day after the due date '
                    || x.due_date || ' (C. com. L441-10 II « … exigibles le jour suivant la date de règlement figurant sur '
                    || 'la facture … »)'
    from pg_temp._lg10_x x
    where x.entry_type = 'accrual' and x.component = 'late_penalty' and x.effective_date <= x.due_date + 1
    union all
    select 13, x.k, 'ledger: posting ' || x.k || ' does not have the shape of a charge (a debit of an indemnity or a cost)'
    from pg_temp._lg10_x x
    where x.entry_type = 'charge' and (x.amount_minor <= 0 or x.family not in ('indemnity', 'cost'))
    union all
    select 14, x.k, 'ledger: posting ' || x.k || ' does not have the shape of a capitalisation (interest of an item '
                    || 'moved to its capitalised interest)'
    from pg_temp._lg10_x x
    where x.entry_type = 'capitalisation'
      and (x.family <> 'interest' or (x.amount_minor > 0) <> (x.component = 'capitalised_interest')
           or x.item_sum <> 0)
    union all
    select 14, x.k, 'ledger: posting ' || x.k || ' capitalises ' || x.component || ' the item does not owe from '
                    || x.effective_date || ' on (C. civ. 1343-2 « Les intérêts échus … produisent intérêt »: only interest '
                    || 'due is capitalised)'
    from pg_temp._lg10_x x
    where x.entry_type = 'capitalisation' and x.amount_minor < 0
      and private.receivable_low(x.ledger_account_id, x.effective_date) < 0
    union all
    select 15, x.k, 'ledger: posting ' || x.k || ' puts a cost on its file without an enforceable title, enforceable on '
                    || 'or before ' || x.effective_date || ', and the act (not the title) as its evidence (CPCE L111-8)'
    from pg_temp._lg10_x x
    where x.family = 'cost' and x.amount_minor > 0 and x.entry_type = 'charge'
      and (not exists (select 1 from public.enforceable_title t
                       where t.account_id = x.account_id and t.enforceable_on <= x.effective_date)
           or not case when x.source_id ~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
                       then exists (select 1 from public.document d
                                    where d.id = x.source_id::uuid and d.account_id = x.account_id)
                            -- the act is not the title itself (review round 1, LAW-4)
                            and not exists (select 1 from public.enforceable_title t
                                            where t.account_id = x.account_id
                                              and t.evidence_document_id = x.source_id::uuid)
                       else false end)
    union all
    select 16, x.k, 'ledger: posting ' || x.k || ' — ' || case
        when x.currency <> 'EUR' then 'the €40 is charged on a file in euros only (C. com. D441-5 « 40 euros »)'
        when x.amount_minor <> 4000 then 'the €40 is 4 000 cents (C. com. D441-5 « … est fixé à 40 euros. »)'
        when x.due_date is null then 'the €40 needs the item''s due date (C. com. L441-10 I: never guessed)'
        when exists (select 1 from public.account_event ev
                     where ev.account_id = x.account_id and ev.kind = 'collective_proceeding_opened'
                       and ev.voids_event_id is null and ev.event_date <= x.due_date
                       and not private.account_event_voided(ev.id))
          then 'no €40 for an invoice due on or after the opening (C. com. L441-10 II « … ne peut invoquer le bénéfice de '
               || 'ces indemnités lorsque l''ouverture … interdit le paiement à son échéance … »)'
        when x.effective_date <= x.due_date
          then 'no €40 on or before the due date ' || x.due_date || ': it is due once the invoice is late (C. com. L441-10 '
               || 'II « … due au créancier dans le cas où les sommes dues sont réglées après cette date »)'
        when exists (select 1 from public.account_hold h
                     where h.account_id = x.account_id and h.kind = 'dispute' and h.ended_at is null)
          then 'no €40 while the debtor disputes the claim (CJUE C-370/21 pt 26 « … à moins que le débiteur ne soit pas '
               || 'responsable de ces retards », OQ-56)'
        when exists (select 1 from public.contract_terms ct
                     where ct.account_id = x.account_id
                       and (ct.claim_item_id is null or ct.claim_item_id = x.claim_item_id)
                       and ct.terms -> 'seller_included' ? 'b2b_flat_indemnity'
                       and not private.contract_terms_superseded(ct.id))
          then 'no €40 the seller already charged (contract terms: seller_included)'
        when (select coalesce(sum(p.amount_minor), 0) from public.ledger_posting p
              cross join lateral (select pe.entry_type, pe.reverses_entry_id from public.ledger_entry pe
                                  where pe.id = p.entry_id offset 0) pe
              left join lateral (select re.entry_type from public.ledger_entry re
                                 where re.id = pe.reverses_entry_id offset 0) re on true
              where p.ledger_account_id = x.ledger_account_id
                and (pe.entry_type = 'charge' or re.entry_type = 'charge')) > 4000
          then 'the €40 is charged once per item (CJUE C-370/21 pt 26 « … pour chaque paiement non effectué à l''échéance … »)'
      end
    from pg_temp._lg10_x x
    where x.component = 'b2b_flat_indemnity' and x.entry_type = 'charge' and x.amount_minor > 0
      and (x.currency <> 'EUR' or x.amount_minor <> 4000 or x.due_date is null or x.effective_date <= x.due_date
           or exists (select 1 from public.account_event ev
                      where ev.account_id = x.account_id and ev.kind = 'collective_proceeding_opened'
                        and ev.voids_event_id is null and ev.event_date <= x.due_date
                        and not private.account_event_voided(ev.id))
           or exists (select 1 from public.account_hold h
                      where h.account_id = x.account_id and h.kind = 'dispute' and h.ended_at is null)
           or exists (select 1 from public.contract_terms ct
                      where ct.account_id = x.account_id
                        and (ct.claim_item_id is null or ct.claim_item_id = x.claim_item_id)
                        and ct.terms -> 'seller_included' ? 'b2b_flat_indemnity'
                        and not private.contract_terms_superseded(ct.id))
           or (select coalesce(sum(p.amount_minor), 0) from public.ledger_posting p
               cross join lateral (select pe.entry_type, pe.reverses_entry_id from public.ledger_entry pe
                                   where pe.id = p.entry_id offset 0) pe
               left join lateral (select re.entry_type from public.ledger_entry re
                                  where re.id = pe.reverses_entry_id offset 0) re on true
               where p.ledger_account_id = x.ledger_account_id
                 and (pe.entry_type = 'charge' or re.entry_type = 'charge')) > 4000)
  ) f
  order by f.pr, f.k
  limit 1;
  return v;
end;
$$;

-- private.ledger_posting_guard, redefined from 20261108180000_ledger_opening.sql (line 52; same signature and settings, a
-- trigger's function: no grant). M3a-3: its one join now also says whether the statement holds a receivable line of an
-- engine entry or a correction; if so, the engine pass (private.ledger_engine_faults) runs over the statement's lines
-- and its first fault is LG010. The LG002 refusals are the same, from the same join. Nothing else changes.
create or replace function private.ledger_posting_guard()
returns trigger
language plpgsql
set search_path = ''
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
  left join public.ledger_entry e on e.id = n.entry_id
  left join public.ledger_account la on la.id = n.ledger_account_id
  left join public.ledger_entry_type t on t.code = e.entry_type;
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

-- private.ledger_post_set_begin, redefined from 20261109090000_payments_ledger.sql (line 1281; same signature and
-- settings; no grant). M3a-3: _lps_entry gains reverses_entry_id (a reversal row) and rule_pack_version_id (an engine
-- entry's). Nothing else changes.
create or replace function private.ledger_post_set_begin()
returns void
language plpgsql
set search_path = ''
as $$
begin
  drop table if exists pg_temp._lps_line;
  drop table if exists pg_temp._lps_entry;
  create temp table _lps_entry (
    entry_no integer primary key,
    organization_id uuid not null,
    entry_type text not null,
    effective_date date,
    idempotency_key text not null,
    account_id uuid,                  -- entries with claim lines (allocation, netting)
    client_organization_id uuid,      -- entries without an account that pay a client (forward)
    payment_id uuid,                  -- allocation, forward, cash_out
    source_type text,
    source_id text,
    reason text,
    engine_version text,
    inputs_hash text,
    reverses_entry_id uuid,           -- (M3a-3) a reversal row: the entry it reverses, and nothing else
    rule_pack_version_id uuid         -- (M3a-3) engine entries: the account's pack version
  ) on commit drop;
  create temp table _lps_line (
    entry_no integer not null,
    line_no integer not null,
    book text not null,
    amount_minor bigint not null,
    currency char(3) not null,
    claim_item_id uuid,               -- debtor_receivable
    component text,                   -- debtor_receivable, owner_claim
    bank_account_id uuid,             -- client_money_cash
    primary key (entry_no, line_no)
  ) on commit drop;
end;
$$;

-- private.ledger_post_set, redefined from 20261204090000_close_out_carried.sql (line 2421; same signature and settings —
-- SECURITY DEFINER, search_path '' —, its grants restated below). M3a-3 (design §5.3, §9.4 d): reversal rows (their scope
-- and lines the reversed entry's, negated, on the same ledger accounts; ledger_reverse's refusals), the engine types
-- (an account, the engine's metadata and pack version), the allocation lock for both, and the two new columns in the
-- entry and its request hash (only when set: every earlier request keeps its hash). Nothing else changes.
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
  -- (M3a-3, design §9.4 d) reversal rows: their scope and lines, the reversed entries' (private.ledger_post_set_reversals)
  perform private.ledger_post_set_reversals();

  -- Entries with their derived scope, in our own working table.
  drop table if exists pg_temp._lps_e;
  create temp table _lps_e on commit drop as
  select e.entry_no, e.organization_id, e.entry_type, e.effective_date, e.idempotency_key, e.account_id,
         e.client_organization_id as given_client, coalesce(a.client_organization_id, e.client_organization_id) as client_organization_id,
         e.payment_id, e.source_type, e.source_id, nullif(btrim(e.reason), '') as reason, e.engine_version, e.inputs_hash,
         a.organization_id as account_organization_id, a.status as account_status, a.portfolio_id,
         a.currency as account_currency, own.servicing_start, o.owner_organization_id,
         t.allowed_books, t.requires_reason, p.organization_id as payment_organization_id, p.currency as payment_currency,
         -- (M3a-3) a reversal row's target and an engine entry's pack version; a reversal keeps the reversed entry's batch
         e.reverses_entry_id, e.rule_pack_version_id,
         (select r.boarding_batch_id from pg_temp._lps_rev r where r.entry_no = e.entry_no) as boarding_batch_id,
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
-- 6. The allocation lines' checks, shared (design §9.4 c)
------------------------------------------------------------------------------------------

-- The checks every allocation line passes, whoever posts it: the job's plan (private.post_allocations) and, from M3c-2,
-- the engine's re-posted allocations. Reads pg_temp._cal_line (ref: the payment, ord: its order in the plan, the file,
-- the date, the currency, the item, the component, the amount). In order: the line is on an item of its file, of a known
-- component, of a positive amount (LG006); in the file's currency (LG002); not before the file's servicing started
-- (LG006); then, moved verbatim from private.post_allocations (20261204090000_close_out_carried.sql, line 153), the item
-- as a whole (LG007) and C. civ. 1343-1 « Le paiement partiel s'impute d'abord sur les intérêts. » (LG006), with the
-- same messages. Each lookup by its key (fenced). No grant: definer functions call it.

-- (M3a-3) The scope of allocation lines (pg_temp._cal_line): on an item of their file, of a known component, of a positive
-- amount (LG006); in the file's currency (LG002); not before the file's servicing started (LG006). Each file and item by
-- its key (enable_seqscan off). Called by private.check_allocation_lines only (no grant).
create function private.allocation_lines_scope_check()
returns void
language plpgsql
set search_path = ''
set enable_seqscan = off
as $$
declare
  v_bad text;
begin
  select min(c.ref) into v_bad
  from pg_temp._cal_line c
  left join lateral (select i.account_id from public.claim_item i where i.id = c.claim_item_id offset 0) i on true
  left join public.ledger_component k on k.code = c.component
  where i.account_id is distinct from c.account_id or k.code is null or c.amount_minor is null or c.amount_minor <= 0
     or c.effective_date is null;
  if v_bad is not null then
    raise exception 'allocation: % has lines outside its file', v_bad using errcode = 'LG006';
  end if;
  select min(f.ref) into v_bad
  from (select c.account_id, c.currency, min(c.ref) as ref from pg_temp._cal_line c group by c.account_id, c.currency) f
  cross join lateral (select a.currency from public.account a where a.id = f.account_id offset 0) a
  where a.currency is distinct from f.currency;
  if v_bad is not null then
    raise exception 'allocation: % is not in its file''s currency', v_bad using errcode = 'LG002';
  end if;
  select min(f.ref) into v_bad
  from (select c.account_id, min(c.effective_date) as d, min(c.ref) as ref from pg_temp._cal_line c group by c.account_id) f
  left join lateral (select min(o.valid_from) as start from public.claim_ownership_period o
                     where o.account_id = f.account_id) s on true
  where s.start is null or f.d < s.start;
  if v_bad is not null then
    raise exception 'allocation: % is dated before its file''s servicing started', v_bad using errcode = 'LG006';
  end if;
end;
$$;
revoke execute on function private.allocation_lines_scope_check() from public, anon, authenticated, service_role;

create function private.check_allocation_lines()
returns void
language plpgsql
set search_path = ''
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
  from (select distinct c.ref as payment_id, c.ord, c.effective_date, c.claim_item_id
        from pg_temp._cal_line c
        where c.component = any (v_principal)) x
  join public.ledger_account la on la.claim_item_id = x.claim_item_id and la.component = any (v_interest);
  if exists (select from pg_temp._alloc_int) then
    analyze pg_temp._alloc_int;
    drop table if exists pg_temp._alloc_cum;
    create temp table _alloc_cum on commit drop as
    select y.ledger_account_id, y.ord, sum(y.amount) over (partition by y.ledger_account_id order by y.ord) as cum
    from (select la.id as ledger_account_id, c.ord, sum(c.amount_minor) as amount
          from pg_temp._cal_line c
          join public.ledger_account la on la.claim_item_id = c.claim_item_id and la.component = c.component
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

-- private.post_allocations, redefined from 20261204090000_close_out_carried.sql (line 153; same signature and settings —
-- SECURITY DEFINER, search_path '' —, its grants restated below). M3a-3 (design §9.4 c): the item as a whole and 1343-1
-- run in private.check_allocation_lines() over the plan's lines, where they ran; every other check stays where it was,
-- so the same refusals come in the same order with the same SQLSTATE and message (test_check_allocation_lines_integration
-- compares them on random plans). Nothing else changes.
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

  -- (M3a-3, design §9.4 c) the item as a whole (LG007) and 1343-1 (LG006), moved verbatim into
  -- private.check_allocation_lines(), shared with the engine's re-posted allocations, over the plan's lines
  drop table if exists pg_temp._cal_line;
  create temp table _cal_line on commit drop as
  select t.payment_id::text as ref, t.ord::bigint as ord, t.account_id, t.effective_date,
         t.payment_currency as currency, l.claim_item_id, l.component, l.amount_minor
  from pg_temp._alloc_t t join pg_temp._alloc_line l on l.payment_id = t.payment_id
  where t.outcome = 'allocate';
  perform private.check_allocation_lines();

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
-- 7. A civil tape's notices, accelerations and rates, at confirmation (design §5.2 « Boarding »)
------------------------------------------------------------------------------------------

-- The staged facts of a batch (private.boarding_staging, entity account_fact: one row per file, values the validation
-- passed) written as facts from the tape: evidence = the batch and the row. A tape's date alone adds no charge and no
-- late interest (design §7.5, D8): the engine requires more for those. Each file by its key (portfolio, reference).
-- An acceleration names the notice of its own row by the id given to that notice here (review round 1, DBP-1: a probe
-- of account_event per acceleration was planned on account_event_batch_idx under empty statistics — every notice of
-- the batch per acceleration, quadratic in the tape); account_event is never read.
create function private.board_tape_facts(p_batch_id uuid)
returns integer
language plpgsql
security definer
set search_path = ''
set enable_seqscan = off
as $$
declare
  v_portfolio uuid;
  v_n integer;
begin
  select b.portfolio_id into v_portfolio from public.boarding_batch b where b.id = p_batch_id;
  -- the batch's files once (by its key), then its staged facts once: no probe per fact
  drop table if exists pg_temp._tape_account;
  create temp table _tape_account on commit drop as
  select x.id, x.external_ref from public.account x where x.boarding_batch_id = p_batch_id and x.portfolio_id = v_portfolio;
  drop table if exists pg_temp._tape_fact;
  create temp table _tape_fact on commit drop as
  select a.id as account_id, f.d,
         -- the row's notice, when it has one: its date, and the id it is written with
         coalesce((f.d ->> 'formal_notice_received_on')::date, (f.d ->> 'formal_notice_sent_on')::date) as notice_on,
         gen_random_uuid() as notice_id
  from (select s.data as d from private.boarding_staging s
        where s.batch_id = p_batch_id and s.entity = 'account_fact' offset 0) f
  join pg_temp._tape_account a on a.external_ref = f.d ->> 'external_ref';
  insert into public.account_event (id, account_id, kind, event_date, details, source, boarding_batch_id, source_row_ref)
  select t.notice_id, t.account_id, 'formal_notice', t.notice_on,
         jsonb_strip_nulls(jsonb_build_object('sent_on', t.d ->> 'formal_notice_sent_on',
                                              'received_on', t.d ->> 'formal_notice_received_on', 'method', 'unknown')),
         'tape', p_batch_id, 'row:' || (t.d ->> 'source_row')
  from pg_temp._tape_fact t
  where t.notice_on is not null;
  -- (review round 1, DBP-1) the acceleration names its row's notice when that notice is dated on or before it
  insert into public.account_event (account_id, kind, event_date, details, source, boarding_batch_id, source_row_ref)
  select t.account_id, 'acceleration', (t.d ->> 'acceleration_on')::date,
         jsonb_strip_nulls(jsonb_build_object('notice_event_id',
           case when t.notice_on <= (t.d ->> 'acceleration_on')::date then t.notice_id end)),
         'tape', p_batch_id, 'row:' || (t.d ->> 'source_row')
  from pg_temp._tape_fact t
  where t.d ->> 'acceleration_on' is not null;
  insert into public.contract_terms (account_id, terms, source, boarding_batch_id, source_row_ref)
  select t.account_id,
         jsonb_strip_nulls(jsonb_build_object('contract_rate_percent', t.d ->> 'contract_rate_percent',
                                              'late_rate_percent', t.d ->> 'late_rate_percent')),
         'tape', p_batch_id, 'row:' || (t.d ->> 'source_row')
  from pg_temp._tape_fact t
  where coalesce(t.d ->> 'contract_rate_percent', t.d ->> 'late_rate_percent') is not null;
  select count(*) into v_n from pg_temp._tape_fact;
  return v_n;
end;
$$;
revoke execute on function private.board_tape_facts(uuid) from public, anon, authenticated, service_role;

-- private.complete_batch_confirmation, redefined from 20261111120000_identities_terms.sql (line 1836; same signature
-- and settings — SECURITY DEFINER, search_path '' —, its grants restated below). M3a-3: once the files are workable, the
-- tape's facts (private.board_tape_facts). Nothing else changes.
create or replace function private.complete_batch_confirmation(p_batch_id uuid)
returns text
language plpgsql
security definer
set search_path = ''
as $$
declare
  v public.boarding_batch;
  v_blockers text[];
begin
  select * into v from public.boarding_batch where id = p_batch_id for update;
  if not found or v.status <> 'confirming' then
    return 'skipped';
  end if;
  if not private.has_active_mandate(v.portfolio_id, private.paris_today()) then
    update public.boarding_batch
    set failed_job = jsonb_build_object('type', 'confirm', 'error', 'mandate_inactive', 'at', now())
    where id = p_batch_id and coalesce(failed_job ->> 'type', '') not in ('documents', 'purge_documents');
    perform private.transition_batch(p_batch_id, 'committed', 'mandat inactif (CPCE R124-3)', 'worker:boarding');
    return 'mandate_inactive';
  end if;
  v_blockers := private.batch_confirmation_blockers(p_batch_id);
  if cardinality(v_blockers) > 0 then
    update public.boarding_batch
    set failed_job = jsonb_build_object('type', 'confirm', 'error', 'not_ready', 'blockers', to_jsonb(v_blockers),
                                        'at', now())
    where id = p_batch_id and coalesce(failed_job ->> 'type', '') not in ('documents', 'purge_documents');
    perform private.transition_batch(p_batch_id, 'committed',
                                     'conditions de confirmation incomplètes : ' || array_to_string(v_blockers, ', '),
                                     'worker:boarding');
    return 'not_ready';
  end if;
  perform private.post_opening_balances(p_batch_id);
  update public.account set status = 'awaiting_first_letter'
  where boarding_batch_id = p_batch_id and status = 'staged';
  -- (M3a-3) the tape's notices, accelerations and rates, now that the files are workable and the batch can no longer
  -- be undone by its hard delete (facts are append-only)
  perform private.board_tape_facts(p_batch_id);
  perform private.issue_payment_references(p_batch_id);  -- M2-06: one RF reference per workable account
  -- M2-08: payments left to ops (waiting for these files, or unmatched) are matched again (founder #11).
  perform pgmq.send('payments', jsonb_build_object('type', 'match', 'organization_id', v.organization_id,
                                                   'trigger', 'rematch', 'batch_id', p_batch_id));
  perform private.transition_batch(p_batch_id, 'confirmed', 'confirmed', 'worker:boarding');
  return 'confirmed';
end;
$$;

------------------------------------------------------------------------------------------
-- 8. The holds recorded before this slice (R11), and the grants
------------------------------------------------------------------------------------------

-- Every surendettement and collective-proceeding hold already recorded has no legal date: its file is blocked (« date
-- légale à saisir ») until ops record it (record_hold_legal_date).
select private.refresh_legal_dates(array(select distinct h.account_id from public.account_hold h
                                         where h.kind in ('surendettement', 'collective_proceeding')));

revoke execute on function public.record_account_event(text, uuid, text, date, jsonb, uuid, text, uuid),
  public.void_account_event(text, uuid, text),
  public.record_hold_legal_date(text, uuid, date, jsonb, uuid),
  public.record_contract_terms(text, uuid, uuid, jsonb, uuid, uuid, text),
  public.record_creditor_terms(text, uuid, uuid, date, text, text, uuid, uuid, text),
  public.set_claim_policy(text, uuid, uuid, uuid, uuid, text[], text, text, date, text, uuid, integer, text),
  public.record_enforceable_title(text, uuid, text, date, date, text, uuid),
  public.set_party_public_body(text, uuid, boolean, boolean, text),
  public.place_account_hold(text, uuid, text, text, uuid, text, date, jsonb)
  from public, anon;
grant execute on function public.record_account_event(text, uuid, text, date, jsonb, uuid, text, uuid),
  public.void_account_event(text, uuid, text),
  public.record_hold_legal_date(text, uuid, date, jsonb, uuid),
  public.record_contract_terms(text, uuid, uuid, jsonb, uuid, uuid, text),
  public.record_creditor_terms(text, uuid, uuid, date, text, text, uuid, uuid, text),
  public.set_claim_policy(text, uuid, uuid, uuid, uuid, text[], text, text, date, text, uuid, integer, text),
  public.record_enforceable_title(text, uuid, text, date, date, text, uuid),
  public.set_party_public_body(text, uuid, boolean, boolean, text)
  to authenticated, service_role;
-- place_account_hold's grants restated as 20261109150000_payment_matching.sql gave them (revoked from public and anon
-- above, granted to authenticated only; review round 1, DBP-6)
revoke execute on function public.place_account_hold(text, uuid, text, text, uuid, text, date, jsonb) from service_role;
grant execute on function public.place_account_hold(text, uuid, text, text, uuid, text, date, jsonb) to authenticated;
revoke execute on function private.refresh_legal_dates(uuid[]), private.legal_dates_after_hold(),
  private.legal_dates_after_event(), private.account_event_live(uuid), private.ledger_engine_faults(),
  private.fact_scope_guard(), private.account_event_guard(), private.contract_terms_guard(),
  private.creditor_terms_guard(), private.claim_policy_guard()
  from public, anon, authenticated, service_role;
-- the schema checks are the table constraints' and the definer commands' (no API role runs them; review round 1, DBP-6:
-- the worker never called them, and could not without the json_* helpers)
revoke execute on function private.json_percent_ok(jsonb), private.json_date(jsonb), private.json_date_ok(jsonb),
  private.contract_terms_ok(jsonb), private.account_event_details_ok(text, jsonb, date)
  from public, anon, authenticated, service_role;
-- restated: the redefinitions keep their grants
revoke execute on function private.ledger_post_set_begin(), private.ledger_post_set()
  from public, anon, authenticated, service_role;
revoke execute on function private.post_allocations(uuid, text, text), private.complete_batch_confirmation(uuid)
  from public, anon, authenticated;
grant execute on function private.post_allocations(uuid, text, text), private.complete_batch_confirmation(uuid)
  to service_role;
