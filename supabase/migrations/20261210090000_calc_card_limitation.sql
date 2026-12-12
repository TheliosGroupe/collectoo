-- M3b-2 « B2C pack » (plan docs/design/m3b-2-plan.md §6, §7; brief B8): the fact form words an acknowledgement's and a
-- court claim's effect from the file's pack — its prescriptions and forclusions — instead of naming one pack's texts.
-- public.account_calc_card's `pack` gains `limitation`: each line of the version in force today, in the pack's order,
-- with its kind, period, the facts that interrupt it, the claims it covers when not all (`scope_fr`, quoted from its
-- text), the titles of the texts that state it (its `basis`, else its first reference) and the open questions its
-- references' notes name (« OQ-105 »); and `pre_cutoff`, the version's own (design §8.5), with which the form states a
-- consumer's notice on the days the engine counts it (review round 2; the claim policy's `waiver_scope` was already
-- given); and `components` (review round 11), the components the version computes — each stream's and charge's
-- component, and capitalised interest when it capitalises — as the replay reads its content, so that the card names
-- before our start only what the file's pack computes. The rest of the function is unchanged
-- (20261208090000_engine_summary.sql).
-- Read from the version row the function already reads: no new table read, nothing timed.

-- A pack's limitation lines as the card shows them (pure: reads only its argument).
create function private.rule_pack_limitation_lines(p_content jsonb)
returns jsonb
language sql
immutable
set search_path = ''
as $$
  select coalesce(jsonb_agg(jsonb_build_object(
      'kind', l.line ->> 'kind',
      'period', l.line ->> 'period',
      'interrupted_by', coalesce(l.line -> 'interrupted_by', '[]'::jsonb),
      'scope_fr', l.line -> 'scope_fr',
      'basis', (select coalesce(jsonb_agg(p_content -> 'legal_references' -> (b.key #>> '{}') -> 'title'
                                          order by b.n), '[]'::jsonb)
                from jsonb_array_elements(case when l.line ? 'basis' then l.line -> 'basis'
                                               else jsonb_build_array(l.refs -> 0) end) with ordinality b(key, n)),
      'open_questions', (select coalesce(jsonb_agg(distinct q.m[1] order by q.m[1]), '[]'::jsonb)
                         from jsonb_array_elements_text(l.refs) r(key)
                         cross join lateral regexp_matches(
                           coalesce(p_content -> 'legal_references' -> r.key ->> 'note', ''), '(OQ-[0-9]+)', 'g') q(m)))
    order by l.n), '[]'::jsonb)
  from (select x.line, x.n,
               case jsonb_typeof(x.line -> 'ref') when 'array' then x.line -> 'ref'
                                                  else jsonb_build_array(x.line -> 'ref') end as refs
        from jsonb_array_elements(coalesce(p_content -> 'limitation', '[]'::jsonb)) with ordinality x(line, n)) l;
$$;
revoke execute on function private.rule_pack_limitation_lines(jsonb) from public, anon, authenticated;

-- The components a pack's version computes, as the replay reads its content (Replay._streams, _schedule_points,
-- _charge_candidates, the capitalisation into capitalised_interest), each once, in code order (pure: reads only its
-- argument).
create function private.rule_pack_components(p_content jsonb)
returns jsonb
language sql
immutable
set search_path = ''
as $$
  select coalesce(jsonb_agg(c.component order by c.component collate "C"), '[]'::jsonb)
  from (select r ->> 'component' as component
        from jsonb_array_elements(coalesce(p_content -> 'streams', '[]'::jsonb)
                                  || coalesce(p_content -> 'charges', '[]'::jsonb)) r
        union
        select 'capitalised_interest' where jsonb_typeof(p_content -> 'capitalisation') = 'object') c
  where c.component is not null;
$$;
revoke execute on function private.rule_pack_components(jsonb) from public, anon, authenticated;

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
