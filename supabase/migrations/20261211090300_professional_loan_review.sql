-- M3b-3 review round 1 (ADR-0015 « M3b-3 « schedules + professional loan » review round 1 »; plan
-- docs/design/m3b-3-plan.md « As built »). Forward-only:
--   1. DB-1: a refused direct payment's settlement is read as its payment is (public.direct_payment_read: the servicer's
--      money staff, or its staff on a readable portfolio), never by the client's members: ops' motif stays internal (it
--      may name a third party, as public.reverse_allocation's).
--   2. ENG-6: public.import_schedule takes the capital lent as the contract's table gives it, and refuses a table whose
--      first line is not the contract's first instalment — its capital plus the capital remaining after it is not the
--      capital lent — or that disagrees with the file's recorded terms (`principal_minor`, `first_due_date`, a file of
--      one loan): an extract renumbered from 1 is refused, never read as a whole table. claim_item.original_minor is not
--      the capital lent (a boarded loan's is its legal balance, LG006 3.12), so it is never compared.

------------------------------------------------------------------------------------------
-- 1. The settlement's readers are its payment's (DB-1)
------------------------------------------------------------------------------------------

drop policy direct_payment_settlement_read on public.direct_payment_settlement;
create policy direct_payment_settlement_read on public.direct_payment_settlement for select to authenticated using (
  organization_id = any ((select private.money_staff_org_ids())::uuid[])
  or (organization_id = any ((select private.staff_org_ids())::uuid[])
      and portfolio_id = any ((select private.readable_portfolio_ids())::uuid[])));

------------------------------------------------------------------------------------------
-- 2. The schedule import checks the first line against the capital lent (ENG-6)
------------------------------------------------------------------------------------------

drop function public.import_schedule(text, uuid, uuid, jsonb, uuid, integer);

-- Ops import a loan's amortisation table (admin, ops manager, aal2; idempotent; compare and set on the file's latest
-- version): the lines as the contract's table gives them, the capital lent it states, a document of the file as
-- evidence. A new version replaces the loan's schedule (the loader reads each loan's latest version); rows are never
-- changed.
create function public.import_schedule(p_idempotency_key text, p_account_id uuid, p_claim_item_id uuid, p_lines jsonb,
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
  -- a file of one loan: its recorded terms are that loan's (several loans share the file's terms: none compared)
  select count(*) into v_loans from public.claim_item i where i.account_id = a.id and i.kind = 'loan_principal';
  if v_loans = 1 then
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
revoke execute on function public.import_schedule(text, uuid, uuid, jsonb, bigint, uuid, integer) from public, anon;
grant execute on function public.import_schedule(text, uuid, uuid, jsonb, bigint, uuid, integer) to authenticated;
