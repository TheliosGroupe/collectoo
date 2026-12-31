# ruff: noqa: E501 - SQL reads better unwrapped
"""How long `private.ledger_post_set` takes on the sets M3c-1 will send, with draft parts (plan
docs/design/m3c-1-plan.md §4.2, §5.3, §7 « Scale », §8 step 1). It fixes the size of a batch and the estimates of the
50,000-file close (120 s) and of the correction (15 minutes) before the posting function is written; the figures go to
docs/benchmarks/engine.md.

Run it again on a quiet machine, on a stack just reset (it commits what it posts, and plants a draft table that no
migration has: reset the stack afterwards):

    supabase db reset && eval "$(scripts/local-env.sh)" && cd worker && uv run python tests/ledger_set_timing.py
    … tests/ledger_set_timing.py --world 50000      # a ledger of 50,000 files first, and a close of all of them

Each line is one transaction as `engine_post_plan` will run it: the set prepared (its rows written to the working
tables), posted, its parts written, the checks a commit would run (`private.ledger_check_now`), then the commit. « lock »
is the time from the allocation lock (the first statement of the post) to the end of the commit. Each is repeated
`--runs` times (any number: the days are used again); the best, the median and the longest are given, with the number of
calls that held the lock longer than the 1,5 s of the plan's §7, and the machine's load average. The table is printed even
when a run fails or is stopped.

The draft parts: `accrual_segment` as §4.2 describes it, its key and checks, append-only, one part a receivable line; its
stop guard (§4.3) reading the file's events by key; the sum of an entry's parts checked against its lines either entry by
entry, by a deferred trigger, or by one statement for the set (lever 2 of §7)."""

from __future__ import annotations

import argparse
import itertools
import json
import os
import statistics
import time
from collections.abc import Callable
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import ledger_set_helpers as sets
import psycopg
from explain_helpers import ADMIN
from integration_helpers import one

DRAFT = """
create table private.accrual_segment (
  entry_id uuid not null references public.ledger_entry (id),
  seg_no integer not null,
  organization_id uuid not null,
  account_id uuid not null,
  claim_item_id uuid not null,
  component text not null,
  kind text not null check (kind in ('interest', 'schedule')),
  rule_id text not null,
  seg_from date, seg_to date, posted_from date, posted_to date, due_on date, seq integer,
  base_minor bigint, rate_micro bigint, rate_rows text[], day_count text, basis integer, days integer,
  amount_minor bigint not null check (amount_minor > 0),
  cum_minor bigint not null,
  kept boolean not null default false,
  carried_from uuid references public.ledger_entry (id),
  refs text[] not null default '{}',
  primary key (entry_id, seg_no),
  check (case kind when 'interest' then posted_from is not null and posted_to is not null and base_minor is not null
                                        and rate_micro is not null and days is not null and due_on is null
                   else due_on is not null and seq is not null and rate_micro is null end));
alter table private.accrual_segment enable row level security;
create trigger accrual_segment_append_only before update or delete or truncate on private.accrual_segment
  for each statement execute function private.ledger_append_only();
alter table private.accrual_segment enable always trigger accrual_segment_append_only;

-- §4.3: no day inside a stop; the file's live events by its key
create function private.accrual_segment_guard() returns trigger language plpgsql security definer
set search_path = '' set enable_seqscan = off as $$
declare v_bad text;
begin
  select min(n.entry_id || ':' || n.seg_no) into v_bad
  from new_rows n
  cross join lateral (select x.id, x.kind, x.event_date, x.details, x.voids_event_id from public.account_event x
                      where x.account_id = n.account_id offset 0) ev
  where not n.kept and n.carried_from is null and ev.voids_event_id is null
    and ((ev.kind in ('surendettement_admissible', 'collective_proceeding_opened') and n.posted_to > ev.event_date)
         or (ev.kind = 'judicial_delay' and n.kind = 'interest' and n.component <> 'legal_interest'
             and n.posted_from <= private.json_date(ev.details -> 'to') and n.posted_to > ev.event_date))
    and not private.account_event_voided(ev.id);
  if v_bad is not null then
    raise exception 'ledger: part % is inside a legal stop', v_bad using errcode = 'LG010';
  end if;
  return null;
end; $$;
create trigger accrual_segment_guard after insert on private.accrual_segment
  referencing new table as new_rows for each statement execute function private.accrual_segment_guard();
alter table private.accrual_segment enable always trigger accrual_segment_guard;

-- §4.3: an accrual's parts sum to its receivable lines, entry by entry
create function private.accrual_segment_sum() returns trigger language plpgsql security definer
set search_path = '' set enable_seqscan = off as $$
begin
  if exists (
    select 1
    from (select la.claim_item_id, la.component, l.amount_minor
          from (select p.ledger_account_id, p.amount_minor from public.ledger_posting p where p.entry_id = new.id offset 0) l
          cross join lateral (select x.book, x.claim_item_id, x.component from public.ledger_account x
                              where x.id = l.ledger_account_id offset 0) la
          where la.book = 'debtor_receivable') l
    full join (select s.claim_item_id, s.component, sum(s.amount_minor) as amount_minor from private.accrual_segment s
               where s.entry_id = new.id group by s.claim_item_id, s.component) s using (claim_item_id, component)
    where l.amount_minor is distinct from s.amount_minor) then
    raise exception 'ledger: the parts of accrual % are not its lines', new.id using errcode = 'LG010';
  end if;
  return null;
end; $$;
create constraint trigger ledger_entry_accrual_segments after insert on public.ledger_entry
  deferrable initially deferred for each row
  when (new.entry_type = 'accrual' and coalesce(current_setting('draft.parts_by_set', true), '') <> 'on')
  execute function private.accrual_segment_sum();
alter table public.ledger_entry enable always trigger ledger_entry_accrual_segments;
"""

# one part a receivable line of the accruals just created: 31 days of a rate, as a close books them
PARTS = """
insert into private.accrual_segment (entry_id, seg_no, organization_id, account_id, claim_item_id, component, kind,
  rule_id, seg_from, seg_to, posted_from, posted_to, base_minor, rate_micro, rate_rows, day_count, basis, days,
  amount_minor, cum_minor, refs)
select p.entry_id, l.line_no, e.organization_id, e.account_id, l.claim_item_id, l.component, 'interest',
       'contractual_interest', e.effective_date - 31, null, e.effective_date - 31, e.effective_date, 1200000, 850000,
       array['contract'], 'actual', 365, 31, l.amount_minor, l.amount_minor, array['C. civ. 1103']
from pg_temp._posted p
join pg_temp._lps_entry e on e.entry_no = p.entry_no and e.entry_type = 'accrual'
join pg_temp._lps_line l on l.entry_no = p.entry_no and l.book = 'debtor_receivable'
where p.created
"""
# lever 2: the same sums compared once for the set
SUMS_OF_THE_SET = """
select count(*) from (
  select p.entry_id, l.claim_item_id, l.component, sum(l.amount_minor) as s
  from pg_temp._posted p join pg_temp._lps_line l on l.entry_no = p.entry_no and l.book = 'debtor_receivable'
  join pg_temp._lps_entry e on e.entry_no = p.entry_no and e.entry_type = 'accrual'
  where p.created group by 1, 2, 3) l
full join (select s.entry_id, s.claim_item_id, s.component, sum(s.amount_minor) as s
           from pg_temp._posted p join private.accrual_segment s on s.entry_id = p.entry_id where p.created
           group by 1, 2, 3) s using (entry_id, claim_item_id, component)
where l.s is distinct from s.s
"""


FIRST_DAY, LAST_DAY = "2026-10-01", "2026-12-30"
LOCK_BUDGET = 1.5  # seconds: the plan's §7, « Lock held by one batch »


class Timer:
    """The runs of each line, printed as they end; the table at the end."""

    def __init__(self) -> None:
        self.rows: dict[str, list[dict[str, float]]] = {}

    def add(self, name: str, **seconds: float) -> None:
        self.rows.setdefault(name, []).append({**seconds, "load": os.getloadavg()[0]})
        print(
            f"  {name}: " + ", ".join(f"{k} {v:.2f}" for k, v in self.rows[name][-1].items()),
            flush=True,
        )

    def table(self) -> list[str]:
        out = ["| Set | Entries | Lines | Lock: best | median | longest | over 1.5 s | ms an entry | Post | Parts | Checks | Load |",
               "|---|---|---|---|---|---|---|---|---|---|---|---|"]  # fmt: skip
        for name, runs in self.rows.items():
            lock = [r["lock"] for r in runs]
            m = statistics.median
            out.append(
                f"| {name} | {runs[0]['entries']:.0f} | {runs[0]['lines']:.0f} | {min(lock):.2f} s | {m(lock):.2f} s"
                f" | {max(lock):.2f} s | {sum(s > LOCK_BUDGET for s in lock)} of {len(lock)}"
                f" | {1000 * m(lock) / runs[0]['entries']:.2f} | {m([r['post'] for r in runs]):.2f}"
                f" | {m([r['parts'] for r in runs]):.2f} | {m([r['checks'] for r in runs]):.2f}"
                f" | {min(r['load'] for r in runs):.1f}-{max(r['load'] for r in runs):.1f} |"
            )
        return out


def posted(
    conn: psycopg.Connection[Any],
    prepare: Callable[..., None],
    *args: Any,
    by_entry: bool = True,
) -> dict[str, float]:
    """One batch, `prepare(conn, *args)` writing its rows, committed: its times. `by_entry`: its parts summed entry by
    entry, else by one statement."""
    with conn.transaction():
        conn.execute("set local role postgres")
        conn.execute(
            "select set_config('draft.parts_by_set', %s, true)", ("off" if by_entry else "on",)
        )
        prepare(conn, *args)
        entries = one(conn, "select count(*) from pg_temp._lps_entry")
        t0 = time.monotonic()
        conn.execute(
            "create temp table _posted on commit drop as select * from private.ledger_post_set()"
        )
        t1 = time.monotonic()
        lines = one(conn, "select count(*) from pg_temp._lps_line")
        conn.execute("analyze pg_temp._posted")
        t2 = time.monotonic()
        conn.execute(PARTS)
        t3 = time.monotonic()
        if by_entry:
            conn.execute("set constraints public.ledger_entry_accrual_segments immediate")
            conn.execute("set constraints public.ledger_entry_accrual_segments deferred")
        else:
            assert one(conn, SUMS_OF_THE_SET) == 0
        conn.execute("select private.ledger_check_now()")
        t4 = time.monotonic()
        assert one(conn, "select count(*) from pg_temp._posted where created") == entries
        t5 = time.monotonic()
    t6 = time.monotonic()
    return {
        "entries": entries,
        "lines": lines,
        "post": t1 - t0,
        "parts": t3 - t2,
        "checks": t4 - t3,
        "lock": (t1 - t0) + (t4 - t2) + (t6 - t5),
    }


def days(first: str = FIRST_DAY, last: str = LAST_DAY) -> Callable[[], str]:
    """The next day at each call, from `first` to `last`, then the same days again with a running number (« 2026-10-01#2 »:
    ledger_set_helpers.booked). A date in the future is refused, so the days cannot go on; the number goes into the
    idempotency keys, so every run posts entries of its own."""
    start, n = date.fromisoformat(first), itertools.count()
    span = (date.fromisoformat(last) - start).days + 1

    def following() -> str:
        again, k = divmod(next(n), span)
        day = (start + timedelta(days=k)).isoformat()
        return f"{day}#{again + 1}" if again else day

    return following


def planted(conn: psycopg.Connection[Any], files: int, items: int) -> sets.World:
    with conn.transaction():
        w = sets.world(conn, files, items)
    for t in ("account", "claim_item", "claim_ownership_period"):
        conn.execute(f"analyze public.{t}")
    return w


def corrected(
    conn: psycopg.Connection[Any], w: sets.World, of: list[str], first: int, files: int
) -> None:
    """One batch of a correction: for `files` files, the reversals of their accruals of the days `of`, then the same
    accruals again (the days' interest at the corrected rate), in one set."""
    conn.execute("select private.ledger_post_set_begin()")
    conn.execute(
        """insert into pg_temp._lps_entry (entry_no, organization_id, entry_type, effective_date, idempotency_key,
             reverses_entry_id, reason)
           select row_number() over ()::integer, %s, 'reversal', left(d.day, 10)::date,
                  'engrev:' || d.day || ':' || g || ':' || %s, e.id, 'taux corrigé'
           from generate_series(%s::integer, %s::integer) g cross join unnest(%s::text[]) d (day)
           cross join lateral (select x.id from public.ledger_entry x
                               where x.organization_id = %s
                                 and x.idempotency_key = 'acc:' || d.day || ':' || g || ':' || %s offset 0) e""",
        (w.org, w.org, first, first + files - 1, of, w.org, w.org),
    )
    conn.execute(
        """insert into pg_temp._lps_entry (entry_no, organization_id, entry_type, effective_date, idempotency_key,
             account_id, source_type, source_id, engine_version, inputs_hash, rule_pack_version_id)
           select %s + row_number() over ()::integer, %s, 'accrual', left(d.day, 10)::date,
                  'eng2:' || d.day || ':' || g || ':' || %s, md5(%s || g)::uuid, 'engine', 'rule:lots', 'engine-1',
                  repeat('b', 64), %s
           from generate_series(%s::integer, %s::integer) g cross join unnest(%s::text[]) d (day)""",
        (files * len(of), w.org, w.org, str(w.portfolio), w.version, first, first + files - 1, of),
    )
    conn.execute(
        """insert into pg_temp._lps_line (entry_no, line_no, book, amount_minor, currency, claim_item_id, component)
           select e.entry_no, k.n, 'debtor_receivable', 900, 'EUR', md5(k.n || ':' || e.account_id)::uuid,
                  'contractual_interest'
           from pg_temp._lps_entry e cross join generate_series(1, %s::integer) k (n) where e.entry_type = 'accrual'
           union all
           select e.entry_no, %s + 1, 'owner_claim', -900 * %s, 'EUR', null, 'contractual_interest'
           from pg_temp._lps_entry e where e.entry_type = 'accrual'""",
        (w.items, w.items, w.items),
    )


def close_of(
    conn: psycopg.Connection[Any], timer: Timer, w: sets.World, day: str, batch: int
) -> None:
    """Every file of the world closed on `day`, in calls of `batch` entries, as the posting jobs will."""
    whole = time.monotonic()
    for first in range(1, w.files + 1, batch):
        n = min(batch, w.files - first + 1)
        timer.add(
            f"a close of {w.files} files, a call of {batch}",
            **posted(conn, sets.accruals, w, day, n, first),
        )
    print(
        f"close of {w.files} files in calls of {batch}: {time.monotonic() - whole:.1f} s,"
        f" load {os.getloadavg()}",
        flush=True,
    )


def large_files(
    conn: psycopg.Connection[Any], timer: Timer, day: Callable[[], str], runs: int
) -> None:
    """Files of 199 items (200 lines an entry): sets of 10,000 and 100,000 lines; then the reversals of 50 entries on
    receivables with a long history (I6 reads all of it), as a batch of a correction would hold at 10,000 lines."""
    w = planted(conn, 500, 199)
    posted(conn, sets.accruals, w, day())
    for _ in range(runs):
        for n in (50, 500):
            timer.add(f"{n} accruals of 200 lines", **posted(conn, sets.accruals, w, day(), n))
    history = [day() for _ in range(24)]
    for d in history:
        posted(conn, sets.accruals, w, d, 50)
    held = 1 + 2 * runs + len(history)
    for d in history[-runs:]:
        timer.add(
            f"50 reversals of 200 lines ({held} postings a receivable)",
            **posted(conn, sets.reversals, w, f"acc:{d}", d, 50),
        )


def large_files_corrected(conn: psycopg.Connection[Any], timer: Timer) -> None:
    """The largest files of the plan (§7: 14 of 200 lines an entry, 36 closes, 50 payments), one a call: the reversals of
    their last closes, then the accruals again. A call cannot hold less than one file."""
    for corrections in (12, 24, 36):
        w, day, paid = planted(conn, 14, 199), days(), days("2026-10-02")
        closes = [day() for _ in range(36)]
        for d in closes:
            posted(conn, sets.accruals, w, d)
        for _ in range(50):
            posted(conn, sets.allocations, w, paid(), w.files)
        for table in ("ledger_entry", "ledger_posting", "ledger_account"):
            conn.execute(f"vacuum analyze public.{table}")
        for file in range(1, w.files + 1):
            timer.add(
                f"one file of 200 lines an entry, 36 closes, 50 payments, corrected over its last {corrections} closes",
                **posted(conn, corrected, w, closes[-corrections:], file, 1),
            )


def rate_corrected(
    conn: psycopg.Connection[Any], timer: Timer, day: Callable[[], str], runs: int
) -> None:
    """2,200 files with six closes each: the reversals of one close, then the six corrected, reversals and new accruals
    in the same calls."""
    c = planted(conn, 2200, 2)
    six = [day() for _ in range(6)]
    for d in six:
        posted(conn, sets.accruals, c, d)
    conn.execute("analyze public.ledger_entry")
    for _ in range(runs):
        for n in (1000, 2000):
            d = day()
            posted(conn, sets.accruals, c, d, n)
            timer.add(
                f"{n} reversals of 3 lines ({n} files)",
                **posted(conn, sets.reversals, c, f"acc:{d}", d, n),
            )
    first = 1
    for files, calls in (
        (41, 17),
        (83, 8),
        (416, 2),
    ):  # calls of about 500, 1,000 and 5,000 entries
        whole = time.monotonic()
        for _ in range(calls):
            timer.add(
                f"a correction of {files} files (6 closes each: reversals, then accruals)",
                **posted(conn, corrected, c, six, first, files),
            )
            first += files
        print(
            f"{files * calls} files corrected ({12 * files * calls} entries), {files} files a call:"
            f" {time.monotonic() - whole:.1f} s, load {os.getloadavg()}",
            flush=True,
        )


def measured(conn: psycopg.Connection[Any], timer: Timer, a: argparse.Namespace) -> None:
    day, parts = days(), a.only or ["sizes", "large", "correction"]
    if one(conn, "select to_regclass('private.accrual_segment') is null"):
        conn.execute(DRAFT)
        conn.execute("alter table private.accrual_segment owner to postgres")
    t = time.monotonic()
    w = planted(conn, a.world or max(*a.sizes, 5000), 2)
    for batch in (5000, *(a.close_batches if a.world else ())):
        close_of(conn, timer, w, day(), batch)
    for table in ("ledger_entry", "ledger_posting", "ledger_account"):
        conn.execute(f"vacuum analyze public.{table}")
    print(f"the world: {time.monotonic() - t:.0f} s", flush=True)
    if "sizes" in parts:
        for n in a.sizes:
            name = f"{n} accruals of 3 lines"
            for _ in range(a.runs):
                timer.add(name, **posted(conn, sets.accruals, w, day(), n))
                timer.add(
                    f"{name}, parts summed by one statement",
                    **posted(conn, sets.accruals, w, day(), n, by_entry=False),
                )
    if "large" in parts:
        large_files(conn, timer, day, a.runs)
        large_files_corrected(conn, timer)
    if "correction" in parts:
        rate_corrected(conn, timer, day, a.runs)
    sizes = conn.execute(
        """select relname, pg_size_pretty(pg_total_relation_size(oid)), reltuples::bigint from pg_class
           where oid = any(array['public.ledger_entry', 'public.ledger_posting', 'public.ledger_account',
                                 'private.accrual_segment']::regclass[]) order by 1"""
    ).fetchall()
    print(f"sizes: {sizes}", flush=True)


def main() -> None:
    p = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n", maxsplit=1)[0])
    p.add_argument("--world", type=int, default=0, help="files of a ledger planted first")
    p.add_argument("--runs", type=int, default=3)
    p.add_argument("--sizes", type=int, nargs="*", default=[500, 1000, 2000, 5000])
    p.add_argument("--close-batches", type=int, nargs="*", default=[500, 1000], help="with --world")
    p.add_argument(
        "--only", choices=["sizes", "large", "correction"], nargs="*", help="these parts"
    )
    p.add_argument("--out", type=Path, help="the raw times (JSON)")
    a = p.parse_args()
    timer = Timer()
    try:
        with psycopg.connect(ADMIN, autocommit=True) as conn:
            measured(conn, timer, a)
    finally:
        print("\n".join(["", *timer.table()]), flush=True)
        if a.out:
            a.out.write_text(json.dumps(timer.rows, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
