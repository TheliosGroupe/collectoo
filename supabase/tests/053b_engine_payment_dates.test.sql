-- M3b-1 follow-up review round 1 (F4; brief B5): the engine loader's read of the payments' dates and first bank return
-- (private.engine_payment_dates) is keyed whatever the statistics, and only the worker calls it. What it returns, and
-- that it reads only the payment's key, the payment's entries' index and the reversed entry's key with the statistics
-- never analysed, is tested through the loader (worker/tests/test_engine_summary_integration.py).
begin;
select plan(3);

select is((select array_agg(c order by c) from pg_proc p join pg_namespace n on n.oid = p.pronamespace,
                  unnest(p.proconfig) c
           where n.nspname = 'private' and p.proname = 'engine_payment_dates'),
  array['enable_seqscan=off', 'search_path=""'],
  'engine_payment_dates runs with sequential scans off and an empty search_path');
select is((select array_agg(r order by r) from unnest(array['anon', 'authenticated']) r
           where has_function_privilege(r, 'private.engine_payment_dates(uuid[])', 'execute')),
  null, 'neither anon nor authenticated may call it');
select ok(has_function_privilege('service_role', 'private.engine_payment_dates(uuid[])', 'execute'),
  'the worker (service role) may call it');

select * from finish();
rollback;
