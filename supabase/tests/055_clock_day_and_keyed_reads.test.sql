-- M3b-3, stacked (2026-12-29; migration 20261211090500; ADR-0015 « M3b-3 « schedules + professional loan »: on the
-- follow-up's and M3b-2's final heads »): the day a run is asked to be paid on is judged, as its cut-off, at one instant.
-- The day came from the transaction's start and the hour from the clock: in a transaction begun on the evening of the day
-- asked for, the refusal after the cut-off ended at midnight and that day, past, was accepted. The migration's three reads
-- are held by worker/tests/test_debit_bookings_batch_rules_integration.py and test_close_out_approval_reads_integration.py.
begin;
select plan(10);

insert into public.organization (id, kind, legal_name) values
  ('00000000-0000-0000-0000-00000055a5aa', 'servicer', 'Cabinet Minuit'),
  ('00000000-0000-0000-0000-00000055a5bb', 'servicer', 'Cabinet Sans Heure');
insert into public.bank_account (id, organization_id, purpose, iban, currency, label, feed, opened_on) values
  ('80000000-0000-0000-0000-00000055a5c0', '00000000-0000-0000-0000-00000055a5aa', 'client_funds',
   'FR7630006000011234567890189', 'EUR', 'Fonds', 'camt053', '2026-01-01');
insert into public.servicer_billing_settings (organization_id, bank_cutoff) values
  ('00000000-0000-0000-0000-00000055a5aa', '{"80000000-0000-0000-0000-00000055a5c0": "16:00"}');

create function pg_temp.said(p_at text, p_date date, p_org uuid default '00000000-0000-0000-0000-00000055a5aa')
returns text language sql as $$
  select coalesce(private.execution_date_refusal(p_org, 'EUR', p_date, p_at::timestamp at time zone 'Europe/Paris'), 'accepted')
$$;

-- Tuesday 29 December 2026, a business day; the cut-off at 16:00 in Paris
select is(pg_temp.said('2026-12-29 15:59:59', '2026-12-29'), 'accepted', 'the same day, before the cut-off');
select is(pg_temp.said('2026-12-29 16:00:00', '2026-12-29'), 'execution_date_after_cutoff', 'the same day, at the cut-off');
select is(pg_temp.said('2026-12-29 23:59:41', '2026-12-29'), 'execution_date_after_cutoff',
  'the same day, seconds before midnight');
select is(pg_temp.said('2026-12-30 00:00:06', '2026-12-29'), 'execution_date_passed',
  'seconds after midnight that day has passed, whenever the transaction began (it was accepted)');
select is(pg_temp.said('2026-12-29 23:59:41', '2026-12-30'), 'accepted', 'the next business day, after the cut-off');
select is(pg_temp.said('2026-12-22 10:00:00', '2026-12-26'), 'execution_date_not_business_day', 'a Saturday');
select is(pg_temp.said('2026-12-29 09:00:00', '2026-12-29', '00000000-0000-0000-0000-00000055a5bb'),
  'execution_date_after_cutoff', 'no cut-off recorded: never the same day');
select is(private.execution_date_refusal('00000000-0000-0000-0000-00000055a5aa', 'EUR',
                                         (clock_timestamp() at time zone 'Europe/Paris')::date - 1),
  'execution_date_passed', 'without an instant, the clock''s: yesterday has passed');
select is((select array_agg(pg_get_function_arguments(p.oid)) from pg_proc p join pg_namespace n on n.oid = p.pronamespace
           where n.nspname = 'private' and p.proname = 'execution_date_refusal'),
  array['p_organization_id uuid, p_currency character, p_date date, p_at timestamp with time zone DEFAULT clock_timestamp()'],
  'one function, the callers'' instant the clock''s');
select ok(not has_function_privilege('authenticated', 'private.execution_date_refusal(uuid, char, date, timestamptz)', 'execute'),
  'not for the API''s roles');

select * from finish();
rollback;
