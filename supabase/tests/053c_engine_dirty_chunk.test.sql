-- M3b-1 follow-up (found in M3b-2's review round 2; migration 20261209090200): the job's chunk read
-- (`private.engine_summary_dirty_chunk`) is keyed whatever the log's statistics.
-- * the log's one index on the files is (organization_id, account_id, stamp): the read's order, no sort;
-- * the function's settings: no sequential, bitmap or sorting read;
-- * the log analysed empty with its deleted marks' pages still there (relpages > 0, reltuples = 0: the planner takes
--   it for one row whatever it holds), then 40,000 marks of one servicer and 4 of another: the chunk of the 4 reads
--   their 4 index entries, never the other servicer's; the job's chunk of 2,000 of the 40,000 about 2,000. Each half
--   of the fix alone fails here: without `enable_sort = off` the settings' pin and, the log's indexes still small (a
--   database just reset), the reads, the planner taking the 4 through the stamp (every entry of the log: the index
--   costs more than sorting the one row it expects); without the index, the catalogue's pin.
-- The servicers are new ones at each run: the entries an earlier run of the file rolled back stay in the index until a
-- vacuum, and a read of the same servicer's marks would meet them (4,003 entries for 2,000 files).
begin;
select plan(7);
create temp table servicer on commit drop as
  select k, gen_random_uuid() as id from unnest(array['gone', 'big', 'small']) k;

select is((select array_agg(pg_get_indexdef(i.indexrelid) order by pg_get_indexdef(i.indexrelid))
           from pg_index i where i.indrelid = 'private.engine_summary_dirty'::regclass),
  array['CREATE INDEX engine_summary_dirty_org_file_stamp_idx ON private.engine_summary_dirty USING btree '
        || '(organization_id, account_id, stamp)',
        'CREATE UNIQUE INDEX engine_summary_dirty_pkey ON private.engine_summary_dirty USING btree (stamp)'],
  'the log''s indexes: its stamp, and the files'' with the stamp (the chunk''s order, no sort)');
select is((select array_agg(c order by c) from pg_proc p cross join unnest(p.proconfig) c
           where p.oid = 'private.engine_summary_dirty_chunk(uuid, integer)'::regprocedure),
  array['enable_bitmapscan=off', 'enable_seqscan=off', 'enable_sort=off', 'search_path=""'],
  'the chunk''s settings: no sequential, bitmap or sorting read');

-- The log as autovacuum may leave it between runs: analysed empty, its deleted marks' pages still there ------------
delete from private.engine_summary_dirty;
insert into private.engine_summary_dirty (stamp, account_id, organization_id)
  select nextval('private.engine_summary_stamp'), gen_random_uuid(), (select id from servicer where k = 'gone')
  from generate_series(1, 2000);
delete from private.engine_summary_dirty;
analyze private.engine_summary_dirty;
select ok((select c.relpages > 0 and c.reltuples = 0 from pg_class c
           where c.oid = 'private.engine_summary_dirty'::regclass),
  'the log analysed empty, its pages still there: the planner takes it for one row');
insert into private.engine_summary_dirty (stamp, account_id, organization_id)
  select nextval('private.engine_summary_stamp'), gen_random_uuid(), (select id from servicer where k = 'big')
  from generate_series(1, 40000);
insert into private.engine_summary_dirty (stamp, account_id, organization_id)
  select nextval('private.engine_summary_stamp'), gen_random_uuid(), (select id from servicer where k = 'small')
  from generate_series(1, 4);

-- [files, index entries read, rows read by a sequential scan] of one chunk read, in this transaction
create function pg_temp.chunk_reads(p_org uuid, p_limit integer) returns int[] language plpgsql as $$
declare
  v_entries bigint;
  v_seq bigint;
  v_files int;
begin
  select coalesce(sum(pg_stat_get_xact_tuples_returned(i.indexrelid)), 0) into v_entries
  from pg_index i where i.indrelid = 'private.engine_summary_dirty'::regclass;
  v_seq := pg_stat_get_xact_tuples_returned('private.engine_summary_dirty'::regclass);
  select count(*) into v_files from private.engine_summary_dirty_chunk(p_org, p_limit);
  return array[v_files,
               (select coalesce(sum(pg_stat_get_xact_tuples_returned(i.indexrelid)), 0) from pg_index i
                where i.indrelid = 'private.engine_summary_dirty'::regclass) - v_entries,
               pg_stat_get_xact_tuples_returned('private.engine_summary_dirty'::regclass) - v_seq]::int[];
end;
$$;
create temp table reads as
  select 'small' as servicer, pg_temp.chunk_reads((select id from servicer where k = 'small'), 2000) as r
  union all
  select 'big', pg_temp.chunk_reads((select id from servicer where k = 'big'), 2000);
select is((select r[1] from reads where servicer = 'small'), 4, 'the small servicer''s chunk: its 4 files');
select ok((select r[2] <= 4 + 50 and r[3] = 0 from reads where servicer = 'small'),
  'read by its own index entries, never the other servicer''s 40,000 marks (index entries, sequential rows: '
  || (select r[2] || ', ' || r[3] from reads where servicer = 'small') || ')');
select is((select r[1] from reads where servicer = 'big'), 2000,
  'the big servicer''s chunk: 2,000 of its 40,000 files');
select ok((select r[2] <= 2000 + 50 and r[3] = 0 from reads where servicer = 'big'),
  'read up to its limit, in file order (index entries, sequential rows: '
  || (select r[2] || ', ' || r[3] from reads where servicer = 'big') || ')');

select * from finish();
rollback;
