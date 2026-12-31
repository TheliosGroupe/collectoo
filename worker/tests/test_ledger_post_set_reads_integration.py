# ruff: noqa: E501 - the prose and the messages read better unwrapped
"""M3c-1 step 1 (needs `make up`; plan docs/design/m3c-1-plan.md §4.1, §7 « Reads »): what a set of ledger entries reads
per entry does not grow with the set, nor with the ledger, whatever the statistics — the monthly close posts an entry a
file, a rate correction twelve.

Each state is one rolled-back transaction: a servicer's 400 loans with two accruals each, another servicer's 3,000 files
and entries; then sets of each kind M3c-1 sends (accrual, charge, capitalisation, allocation, reversal), of one size then
of twice as many, posted and checked as at a commit, each in a savepoint. The rows are read from the executed plans, per
function whose statement read them (ledger_set_helpers.reads_by_caller), so each function answers for itself.

The states (ledger_set_helpers.plant_statistics, on every table the posting reads):
- « vacuumed empty » and « zero density »: vacuumed when no row was live, its pages given back or kept;
- « analysed », as a ledger in use;
- « after small posts »: the ledger empty to the page, eight one-entry sets of each kind posted by the session, then all
  the rest: the plans its triggers and PostgreSQL's own foreign-key checks keep were made for a table of one page;
- « two rows counted »: one table after the other, its pages kept, the others analysed: a table read whole seems cheaper
  than one probe of its index."""

from __future__ import annotations

from collections.abc import Callable
from functools import cache
from typing import Any

import ledger_set_helpers as sets
import psycopg
import pytest
from explain_helpers import ADMIN, caller, explained, scans_of

pytestmark = pytest.mark.integration

FILES, OTHERS = 400, 3000
SIZES = (200, 400)
HALF_SIZES = (100, 200)
# The most rows of a table one entry (of 2 to 4 lines) may read. A stored table: a row a line, twice or thrice (the
# engine pass, the reversed entry), but for the verification, which reads the entry's lines once for each of its rules
# and the history of its receivables. A working table: a few passes over the set; pairs compared: none but a hash
# bucket's.
STORED_ROWS, VERIFIED_ROWS, WORKING_ROWS, COMPARED_ROWS = 8, 70, 80, 15
AFTER_SMALL_POSTS = "after small posts"
STATES = (*sets.STATES, AFTER_SMALL_POSTS)
# PostgreSQL keeps the plan of a statement prepared for a session from its sixth run on: a trigger's, and its own checks
# of the foreign keys
SMALL_POSTS = 8
Prepare = Callable[[psycopg.Connection[Any], sets.World, int, int], None]
# each: the first `n` entries of the kind from the `first` file on
KINDS: dict[str, Prepare] = {
    "accrual": lambda conn, w, n, first: sets.accruals(conn, w, "2026-10-05", n, first),
    "charge": lambda conn, w, n, first: sets.charges(conn, w, "2026-10-06", n, first),
    "capitalisation": lambda conn, w, n, first: sets.capitalisations(
        conn, w, "2026-10-07", n, first
    ),
    "allocation": lambda conn, w, n, first: sets.allocations(conn, w, "2026-10-08", n, first),
    "reversal": lambda conn, w, n, first: sets.reversals(
        conn, w, "acc:2026-10-02", "2026-10-09", n, first
    ),
}
# Every function a set runs, and the foreign keys PostgreSQL checks for it
FUNCTIONS = (
    "ledger_post_set",
    "ledger_post_set_reversals",
    "ledger_entry_verify",
    "ledger_account_guard",
    "ledger_entry_guard",
    "ledger_posting_guard",
    "ledger_engine_faults",
    "ledger_posting_client_payable",
    "remitted_cover_check",
    "remitted_cover_fact",
    "remitted_cover_gap",
    "engine_summary_mark",
    "foreign key",
)
# {kind: {entries: {function: {table: rows}}}}
Reads = dict[str, dict[int, dict[str, dict[str, int]]]]


# PostgreSQL's own query, no function's: a new receivable account names its file by five columns
# (ledger_account_claim_fk), and on a file table counted empty, or at two rows, the check may take the portfolio's index:
# half the portfolio read per new account. Known and left (plan §13): nothing a function sets reaches it, and the files are
# analysed minutes after a boarding, long before their first close.
FILE_TABLE_COUNTED_SPARSE = ("zero density", f"account, {sets.TWO_ROWS}")


def _bound(function: str, table: str) -> int:
    if table == sets.COMPARED:
        return COMPARED_ROWS
    if table in sets.WORKING:
        return WORKING_ROWS
    if (function, table) == ("ledger_post_set", "ledger_entry"):
        return 0  # the entry a key used already names: none of these sets uses one
    return VERIFIED_ROWS if function == "ledger_entry_verify" else STORED_ROWS


def _over(state: str, function: str, reads: Reads) -> list[str]:
    """What `function` read above its bounds: at most so many rows an entry of any table, however large it is, and as many
    in a set twice as large. (Another plan may read a receivable's few postings once more: a dozen rows; read per entry
    of the set, a table or the set itself gives hundreds, twice as many in the larger set.)"""
    over: list[str] = []
    for kind, by_size in reads.items():
        small, large = sorted(by_size)
        few, many = by_size[small].get(function, {}), by_size[large].get(function, {})
        for table in sorted(few.keys() | many.keys()):
            if (
                function == "foreign key"
                and table == "account"
                and state in FILE_TABLE_COUNTED_SPARSE
            ):
                continue
            a, b = few.get(table, 0) / small, many.get(table, 0) / large
            if max(a, b) > _bound(function, table) or b > a * 1.5 + 12:
                over.append(f"{function}, {kind}, {table}: {a:.1f} then {b:.1f} rows an entry")
    return over


def _small_posts(conn: psycopg.Connection[Any]) -> None:
    """Eight one-entry sets of each kind on a ledger of no page: every trigger's statement and every foreign key's check
    planned, and kept, for one row. The other tables a posting reads have statistics of their own, whatever autovacuum
    last saw of the stack's: two rows counted, and the files analysed (counted at two rows, the kept check of
    ledger_account_claim_fk is FILE_TABLE_COUNTED_SPARSE's)."""
    sets.empty_ledger(conn)
    others = tuple(t for t in sets.STORED if not t.startswith("ledger_") and t != "account")
    sets.plant_statistics(conn, sets.TWO_ROWS, others)
    conn.execute("set local role postgres")
    small = sets.world(conn, SMALL_POSTS)
    conn.execute("reset role")
    sets.plant_statistics(conn, "analysed", ("account",))
    conn.execute("set local role postgres")
    for day in ("2026-10-01", "2026-10-02"):
        sets.accruals(conn, small, day)
        sets.post(conn)
    for prepare in KINDS.values():
        for first in range(1, SMALL_POSTS + 1):
            prepare(conn, small, 1, first)
            sets.post(conn)


def _ledger(conn: psycopg.Connection[Any], state: str) -> sets.World:
    """The ledger of a state: another servicer's files with an accrual each, then the test's 400 with two."""
    if state == AFTER_SMALL_POSTS:
        _small_posts(conn)
    conn.execute("set local role postgres")
    sets.accruals(conn, sets.world(conn, OTHERS), "2026-10-01")
    sets.post(conn)
    world = sets.world(conn, FILES, others=1000)
    for day in ("2026-10-01", "2026-10-02"):
        sets.accruals(conn, world, day)
        sets.post(conn)
    return world


def _reads(
    conn: psycopg.Connection[Any],
    w: sets.World,
    sizes: tuple[int, int],
    plant: Callable[[], None] | None,
) -> Reads:
    """What a set of each kind reads, in the two sizes, once `plant` has written the statistics."""
    out: Reads = {}
    for kind, prepare in KINDS.items():
        for n in sizes:
            with conn.transaction(force_rollback=True):
                conn.execute("set local role postgres")
                prepare(conn, w, n, 1)
                conn.execute("reset role")
                if plant is not None:
                    plant()
                with sets.reads_by_caller(conn) as found:
                    conn.execute("set role postgres")
                    assert sets.post(conn) == n
                    conn.execute("reset role")
                out.setdefault(kind, {})[n] = found
    return out


def _shown(state: str, reads: Reads) -> None:
    print(f"\n{state}: rows read an entry, in a set, then in one twice as large")
    for kind, by_size in reads.items():
        for function in sorted({f for found in by_size.values() for f in found}):
            shares = {
                t: tuple(
                    round(found.get(function, {}).get(t, 0) / n, 1) for n, found in by_size.items()
                )
                for n0 in by_size
                for t in by_size[n0].get(function, {})
            }
            print(f"  {kind:15s}{function or '(the test)':32s}{shares}")


@cache
def reads(state: str) -> Reads:
    with psycopg.connect(ADMIN) as conn, conn.transaction(force_rollback=True):
        w = _ledger(conn, state)
        conn.execute("reset role")
        out = _reads(
            conn,
            w,
            SIZES,
            (lambda: sets.plant_statistics(conn, state)) if state in sets.STATES else None,
        )
    _shown(state, out)
    return out


@cache
def reads_of_two_rows_counted() -> dict[str, Reads]:
    """{table: what the sets read when it is counted at two rows, the others analysed}"""
    out: dict[str, Reads] = {}
    with psycopg.connect(ADMIN) as conn, conn.transaction(force_rollback=True):
        w = _ledger(conn, "analysed")
        conn.execute("reset role")
        sets.plant_statistics(conn, "analysed")
        for table in sets.STORED:
            out[table] = _reads(
                conn,
                w,
                HALF_SIZES,
                lambda table=table: sets.plant_statistics(conn, sets.TWO_ROWS, (table,)),  # type: ignore[misc]
            )
            _shown(f"{table}, {sets.TWO_ROWS}", out[table])
    return out


@pytest.mark.parametrize("function", FUNCTIONS)
@pytest.mark.parametrize("state", STATES)
def test_each_function_of_a_set_reads_by_key(state: str, function: str) -> None:
    over = _over(state, function, reads(state))
    assert not over, f"{state}:\n  " + "\n  ".join(over)


@pytest.mark.parametrize("table", sets.STORED)
def test_a_table_counted_at_two_rows_is_read_by_key(table: str) -> None:
    """In a lateral that holds the key alone, an index of a table counted at two rows costs half its pages: without
    `enable_seqscan = off` the table was read whole for each entry (every ownership period, every organization)."""
    state = f"{table}, {sets.TWO_ROWS}"
    found = reads_of_two_rows_counted()[table]
    over = [line for f in FUNCTIONS for line in _over(state, f, found)]
    assert not over, f"{state}:\n  " + "\n  ".join(over)


@pytest.mark.parametrize("rows", [0, 1, 2])
def test_a_files_ownership_periods_are_read_through_the_files_own_index(rows: int) -> None:
    """20,000 files of another servicer: with (owner, file) as its keys, the owner's index costs one probe as the file's
    own does when the table is counted at one row or none, and was read whole for each entry — the row it returns hides
    it, the pages and the index do not."""
    index = "claim_ownership_period_account_id_daterange_excl"
    with psycopg.connect(ADMIN) as conn, conn.transaction(force_rollback=True):
        conn.execute("set local role postgres")
        sets.world(conn, 20_000, 1)
        w = sets.world(conn, 200)
        sets.accruals(conn, w, "2026-10-05")
        conn.execute("reset role")
        sets.plant_statistics(conn, "analysed")
        sets.plant_statistics(conn, sets.TWO_ROWS, ("claim_ownership_period",))
        conn.execute(
            """update pg_class set reltuples = %s where oid = 'public.claim_ownership_period'::regclass
                 or oid in (select indexrelid from pg_index where indrelid = 'public.claim_ownership_period'::regclass)""",
            (rows,),
        )
        with explained(conn) as plans:
            conn.execute("set role postgres")
            assert sets.post(conn) == w.files
            conn.execute("reset role")
    read = [
        (caller(p), s)
        for p in plans
        for s in scans_of(p)
        if s.table == "claim_ownership_period" and s.entries
    ]
    assert {(f, s.index) for f, s in read} == {("ledger_post_set", index)}
    assert sum(s.pages for _, s in read) <= 12 * w.files, read


@pytest.mark.parametrize("state", STATES)
def test_the_reversal_of_an_engine_entry_is_not_looked_up_as_a_remitted_one(state: str) -> None:
    """Its gap is always 0 (it holds no payment): one read by key tells its type, and nothing more is read for it."""
    found = reads(state)["reversal"][SIZES[1]]
    assert not found.keys() & {"remitted_cover_gap", "remitted_cover_fact"}, found
    assert found["remitted_cover_check"] == {"ledger_entry": SIZES[1]}


def _lines_check(
    conn: psycopg.Connection[Any], w: sets.World, files: int, plant: Callable[[], None] | None
) -> dict[str, int]:
    """The rows `private.check_allocation_lines` reads for a payment on each of `files` files: it settles the item's
    interest (two accruals of 10,00), then 5,00 of principal (as much as the item still owes, by its indemnity)."""
    with conn.transaction(force_rollback=True):
        conn.execute("set local role postgres")
        conn.execute(
            """create temp table _cal_line on commit drop as
               select a.id::text as ref, a.ord, a.id as account_id, date '2026-10-05' as effective_date,
                      'EUR'::char(3) as currency, md5('1:' || a.id)::uuid as claim_item_id, l.component,
                      l.amount::bigint as amount_minor
               from (select x.id, row_number() over (order by x.id) as ord from public.account x
                     where x.portfolio_id = %s order by x.id limit %s) a
               cross join (values ('contractual_interest', 2000), ('principal', 500)) l (component, amount)""",
            (w.portfolio, files),
        )
        conn.execute("reset role")
        if plant is not None:
            plant()
        with sets.reads_by_caller(conn) as plans:
            conn.execute("set role postgres")
            conn.execute("select private.check_allocation_lines()")
            conn.execute("reset role")
    return {t: sum(tables.get(t, 0) for tables in plans.values()) for t in sets.STORED}


@cache
def lines_check_reads(state: str) -> dict[str, dict[int, dict[str, int]]]:
    """{what is planted: {files: {table: rows}}}: the state, or each table counted at two rows in turn"""
    out: dict[str, dict[int, dict[str, int]]] = {}
    with psycopg.connect(ADMIN) as conn, conn.transaction(force_rollback=True):
        w = _ledger(conn, "analysed" if state == sets.TWO_ROWS else state)
        sets.charges(conn, w, "2026-10-03", FILES)
        sets.post(conn)
        conn.execute("reset role")
        plants: dict[str, Callable[[], None] | None] = {
            state: (lambda: sets.plant_statistics(conn, state)) if state in sets.STATES else None
        }
        if state == sets.TWO_ROWS:
            sets.plant_statistics(conn, "analysed")
            plants = {
                f"{t}, {state}": lambda t=t: sets.plant_statistics(conn, state, (t,))  # type: ignore[misc]
                for t in sets.STORED
            }
        for name, plant in plants.items():
            out[name] = {files: _lines_check(conn, w, files, plant) for files in (30, 60)}
            print(f"\n{name}: {out[name]}")
    return out


@pytest.mark.parametrize("state", [*STATES, sets.TWO_ROWS])
def test_the_allocation_lines_check_reads_by_key(state: str) -> None:
    """`private.check_allocation_lines`, which verifies a set of allocation lines before it is posted. A file: its item's
    two accounts for each of the checks, their three postings, the interest's two again; the scope (the item, the file, its
    first ownership period) once a line."""
    over = {
        (name, n, t): r
        for name, by_files in lines_check_reads(state).items()
        for n, rows in by_files.items()
        for t, r in rows.items()
        if r > 8 * n
    }
    assert not over, over


def test_a_reversal_reads_its_receivables_history_once() -> None:
    """Files of 12 accruals: the balances of each receivable, from one read of its postings, say that it never goes below
    zero; no entry is then looked up for the payment that would forbid it. A large file has 200 receivables of dozens of
    accruals each, and a correction reverses them all in one call."""
    with psycopg.connect(ADMIN) as conn, conn.transaction(force_rollback=True):
        conn.execute("set local role postgres")
        w = sets.world(conn, 20)
        days = [f"2026-10-{d:02d}" for d in range(1, 13)]
        for day in days:
            sets.accruals(conn, w, day)
            sets.post(conn)
        sets.reversals(conn, w, f"acc:{days[-1]}", days[-1], 20)
        conn.execute("reset role")
        with sets.reads_by_caller(conn) as found:
            conn.execute("set role postgres")
            assert sets.post(conn) == 20
            conn.execute("reset role")
    verified = found["ledger_entry_verify"]
    assert "ledger_entry" not in verified, verified
    # its lines, five times (15), the reversed entry's (3), and the 13 postings of its two receivables, once
    assert verified["ledger_posting"] <= 20 * 50, verified


def test_every_function_that_read_a_stored_table_is_named_above() -> None:
    """So a trigger or a helper added later to a set answers here too."""
    seen = {
        function
        for found in (*(reads(state) for state in STATES), *reads_of_two_rows_counted().values())
        for by_size in found.values()
        for by_function in by_size.values()
        for function, tables in by_function.items()
        if tables.keys() & set(sets.STORED)
    }
    assert seen <= set(FUNCTIONS), seen - set(FUNCTIONS)
