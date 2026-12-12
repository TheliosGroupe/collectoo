-- M3b-3, on the stack, fix round 1 (2026-12-29; ADR-0015 « M3b-3 « schedules + professional loan »: on the follow-up's and
-- M3b-2's final heads »). Forward-only.
-- public.import_schedule refuses, in a file of one loan, a table whose capital or first due date is not the contract
-- terms' (20261211090300_professional_loan_review.sql, ENG-6: an extract is never read as a whole table). So it refused
-- the table a recorded rescheduling put in place — another capital, another first due date —: a professional file with
-- recorded terms stayed on the contract's table (found on the consumer loans, M3b-4). With a rescheduling recorded with
-- its document (never the seller's tape's, never voided, never another claim's) on or before the table's first due date,
-- the terms are not compared: that table is the agreement's. The first line against the capital typed still is (an
-- extract is still refused), and a table due first before it still is the contract's. The rest of the function is
-- 20261211090300's; a consumer loan's surendettement measures are M3b-4's.

create or replace function public.import_schedule(p_idempotency_key text, p_account_id uuid, p_claim_item_id uuid, p_lines jsonb,
                                       p_principal_minor bigint, p_evidence_document_id uuid,
                                       p_expected_version integer)
returns integer
language plpgsql
security definer
set search_path = ''
set lock_timeout = '2s'
as $$
declare
  a public.account;
  v_request jsonb := jsonb_build_object('account_id', p_account_id, 'claim_item_id', p_claim_item_id, 'lines', p_lines,
                                        'principal_minor', p_principal_minor,
                                        'evidence_document_id', p_evidence_document_id,
                                        'expected_version', p_expected_version);
  v_result jsonb;
  v_current integer;
  v_error text;
  v_first jsonb;
  v_terms jsonb;
  v_loans integer;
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
  if p_principal_minor is null or p_principal_minor <= 0 then
    raise exception 'schedule: the capital lent is required (the contract''s)' using errcode = 'check_violation';
  end if;
  v_first := p_lines -> 0;
  if (v_first ->> 'capital_minor')::bigint + (v_first ->> 'crd_after_minor')::bigint <> p_principal_minor then
    raise exception 'schedule: the first line is not the contract''s first instalment: its capital and the capital remaining after it make %, not the capital lent % (a whole table, never an extract)',
      (v_first ->> 'capital_minor')::bigint + (v_first ->> 'crd_after_minor')::bigint, p_principal_minor
      using errcode = 'check_violation';
  end if;
  -- a file of one loan: its recorded terms are that loan's (several loans share the file's terms: none compared). The
  -- table a recorded rescheduling put in place is not the contract's: its own capital and first due date, on or after
  -- that day, are compared with nothing
  select count(*) into v_loans from public.claim_item i where i.account_id = a.id and i.kind = 'loan_principal';
  if v_loans = 1 and not exists (
       select 1 from public.account_event e
       where e.account_id = a.id and e.kind = 'rescheduling' and e.source <> 'tape' and e.voids_event_id is null
         and (e.claim_item_id is null or e.claim_item_id = p_claim_item_id)
         and e.event_date <= (v_first ->> 'due_date')::date
         and not exists (select 1 from public.account_event v where v.voids_event_id = e.id)) then
    select t.terms into v_terms from public.contract_terms t
    where t.account_id = a.id and t.claim_item_id is null
      and not exists (select 1 from public.contract_terms s where s.supersedes_id = t.id)
    order by t.recorded_at desc limit 1;
    if v_terms ? 'principal_minor' and (v_terms ->> 'principal_minor')::bigint <> p_principal_minor then
      raise exception 'schedule: the capital lent differs from the contract terms'' (%)', v_terms ->> 'principal_minor'
        using errcode = 'check_violation';
    end if;
    if v_terms ? 'first_due_date' and (v_first ->> 'due_date')::date <> (v_terms ->> 'first_due_date')::date then
      raise exception 'schedule: the first due date differs from the contract terms'' (%)', v_terms ->> 'first_due_date'
        using errcode = 'check_violation';
    end if;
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
