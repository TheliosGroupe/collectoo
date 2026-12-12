-- M3b-2 review round 2 (ADR-0015 « M3b-2 « B2C pack » review round 2 »): the job's chunk read is keyed whatever the
-- log's statistics.
--
-- The log is empty between runs (each run deletes its marks) and autovacuum analyses it so. While the deleted marks'
-- pages are still there (relpages > 0, reltuples = 0) the planner takes the log for one row, whatever it holds. The
-- chunk's read (`private.engine_summary_dirty_chunk`: a servicer's files in file order, each with its marks in stamp
-- order) through the stamp (the primary key: every servicer's marks, a filter on the servicer, then a sort of the one
-- row expected) then costs 8.30 against 8.47 through (organization_id, account_id) (generic plan, PostgreSQL 17), and
-- the planner took the stamp: a servicer with 4 marks read every mark of the log, 40,004 in the integration test
-- `test_the_dirty_read_is_keyed_when_the_log_was_analysed_empty` (red on b0f1a49 and 181852c; pgTAP 053c).
-- * the function runs with `enable_sort = off` besides `enable_seqscan = off` and `enable_bitmapscan = off`: a read
--   through the stamp must sort, so it is never taken, whatever the statistics. An index alone does not do it: with
--   the index below and sorts allowed, the planner still took the stamp (8.30 against 8.41 for the index's read);
-- * the files' index carries the stamp: (organization_id, account_id, stamp) is the read's order, so the keyed read
--   needs no sort at all (an index-only scan: the chunk's marks and one entry more). It replaces
--   (organization_id, account_id): one index on the files (the card's « recalcul en cours » reads its first two
--   columns).
alter function private.engine_summary_dirty_chunk(uuid, integer) set enable_sort = off;
create index engine_summary_dirty_org_file_stamp_idx
  on private.engine_summary_dirty (organization_id, account_id, stamp);
drop index private.engine_summary_dirty_org_idx;
