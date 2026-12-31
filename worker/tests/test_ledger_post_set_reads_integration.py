# ruff: noqa: E501 - the prose and the messages read better unwrapped
"""M3c-1 step 1 (needs `make up`; plan docs/design/m3c-1-plan.md §4.1, §7 « Reads »): what a set of ledger entries reads
per entry does not grow with the set, nor with the ledger, whatever the statistics — the monthly close posts an entry a
file, a rate correction twelve.

Each state is one rolled-back transaction: a servicer's 400 loans with two accruals each, another servicer's 3,000 files
and entries; then 200 and 400 entries of each kind M3c-1 sends (accrual, charge, capitalisation, allocation, reversal),
posted and checked as at a commit, each in a savepoint. The rows are read from the executed plans, per function whose
statement read them (ledger_set_helpers.reads_by_caller), so each function answers for itself.

The states (ledger_set_helpers.plant_statistics, on every table the posting reads):
- « vacuumed empty » and « zero density »: vacuumed when no row was live, its pages given back or kept;
- « analysed », as a ledger in use;
- « after a small post »: the ledger empty to the page, one entry of each kind posted by the session, then all the rest:
  the plans its triggers keep were made for a table of one page."""

from __future__ import annotations

from collections.abc import Callable
from functools import cache
from typing import Any

import ledger_set_helpers as sets
import psycopg
import pytest
from explain_helpers import ADMIN

pytestmark = pytest.mark.integration

FILES, OTHERS = 400, 3000
SIZES = (200, 400)
# The most rows of a table one entry (of 2 to 4 lines) may read. A stored table: a row a line, twice or thrice (the
# engine pass, the reversed entry), but for the verification, which reads the entry's lines and the history of its
# receivables once for each of its rules. A working table: a few passes over the set; pairs compared: none but a hash
# bucket's.
STORED_ROWS, VERIFIED_ROWS, WORKING_ROWS, COMPARED_ROWS = 8, 70, 80, 15
AFTER_A_SMALL_POST = "after a small post"
STATES = (*sets.STATES, AFTER_A_SMALL_POST)
Prepare = Callable[[psycopg.Connection[Any], sets.World, int], None]
KINDS: dict[str, Prepare] = {
    "accrual": lambda conn, w, n: sets.accruals(conn, w, "2026-10-05", n),
    "charge": lambda conn, w, n: sets.charges(conn, w, "2026-10-06", n),
    "capitalisation": lambda conn, w, n: sets.capitalisations(conn, w, "2026-10-07", n),
    "allocation": lambda conn, w, n: sets.allocations(conn, w, "2026-10-08", n),
    "reversal": lambda conn, w, n: sets.reversals(conn, w, "acc:2026-10-02", "2026-10-09", n),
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


# PostgreSQL's own query, no function's: a new receivable account names its file by five columns
# (ledger_account_claim_fk), and on a file table counted empty the check may take the portfolio's index: half the
# portfolio read per new account. Known and left (plan §13): nothing a function sets reaches it, and the files are
# analysed minutes after a boarding, long before their first close.
FOREIGN_KEY_ON_A_TABLE_COUNTED_EMPTY = ("zero density", "foreign key", "account")


def _bound(function: str, table: str) -> int:
    if table == sets.COMPARED:
        return COMPARED_ROWS
    if table in sets.WORKING:
        return WORKING_ROWS
    return VERIFIED_ROWS if function == "ledger_entry_verify" else STORED_ROWS


def _small_posts(conn: psycopg.Connection[Any]) -> None:
    """One entry of each kind on a ledger of no page: every trigger's statement planned, and kept, for one row."""
    sets.empty_ledger(conn)
    conn.execute("set local role postgres")
    small = sets.world(conn, 1)
    for day in ("2026-10-01", "2026-10-02"):
        sets.accruals(conn, small, day)
        sets.post(conn)
    for prepare in KINDS.values():
        prepare(conn, small, 1)
        sets.post(conn)


def _ledger(conn: psycopg.Connection[Any], state: str) -> sets.World:
    """The ledger of a state: another servicer's files with an accrual each, then the test's 400 with two."""
    if state == AFTER_A_SMALL_POST:
        _small_posts(conn)
    conn.execute("set local role postgres")
    sets.accruals(conn, sets.world(conn, OTHERS), "2026-10-01")
    sets.post(conn)
    world = sets.world(conn, FILES, others=1000)
    for day in ("2026-10-01", "2026-10-02"):
        sets.accruals(conn, world, day)
        sets.post(conn)
    return world


@cache
def reads(state: str) -> dict[str, dict[int, dict[str, dict[str, int]]]]:
    """{kind: {entries: {function: {table: rows}}}}"""
    out: dict[str, dict[int, dict[str, dict[str, int]]]] = {}
    with psycopg.connect(ADMIN) as conn, conn.transaction(force_rollback=True):
        world = _ledger(conn, state)
        for kind, prepare in KINDS.items():
            for n in SIZES:
                with conn.transaction(force_rollback=True):
                    prepare(conn, world, n)
                    conn.execute("reset role")
                    if state in sets.STATES:
                        sets.plant_statistics(conn, state)
                    with sets.reads_by_caller(conn) as found:
                        conn.execute("set role postgres")
                        assert sets.post(conn) == n
                        conn.execute("reset role")
                    out.setdefault(kind, {})[n] = found
    print(f"\n{state}: rows read an entry, 200 entries then 400")
    for kind, by_size in out.items():
        for function in sorted({f for found in by_size.values() for f in found}):
            shares = {
                t: tuple(round(by_size[n].get(function, {}).get(t, 0) / n, 1) for n in SIZES)
                for n0 in SIZES
                for t in by_size[n0].get(function, {})
            }
            print(f"  {kind:15s}{function or '(the test)':32s}{shares}")
    return out


@pytest.mark.parametrize("function", FUNCTIONS)
@pytest.mark.parametrize("state", STATES)
def test_each_function_of_a_set_reads_by_key(state: str, function: str) -> None:
    """At most so many rows an entry of any table, however large it is, and as many at 400 entries as at 200."""
    over: list[str] = []
    for kind, by_size in reads(state).items():
        few, many = (by_size[n].get(function, {}) for n in SIZES)
        for table in few.keys() | many.keys():
            a, b = few.get(table, 0) / SIZES[0], many.get(table, 0) / SIZES[1]
            if (state, function, table) == FOREIGN_KEY_ON_A_TABLE_COUNTED_EMPTY:
                continue
            # (another plan may read a receivable's few postings once more: a dozen rows; read per entry of the set, a
            # table or the set itself gives hundreds, twice as many at 400)
            if max(a, b) > _bound(function, table) or b > a * 1.5 + 12:
                over.append(f"{kind}, {table}: {a:.1f} then {b:.1f} rows an entry")
    assert not over, f"{function}, {state}:\n  " + "\n  ".join(over)


@pytest.mark.parametrize("state", STATES)
def test_the_reversal_of_an_engine_entry_is_not_looked_up_as_a_remitted_one(state: str) -> None:
    """Its gap is always 0 (it holds no payment): one read by key tells its type, and nothing more is read for it."""
    found = reads(state)["reversal"][SIZES[1]]
    assert not found.keys() & {"remitted_cover_gap", "remitted_cover_fact"}, found
    assert found["remitted_cover_check"] == {"ledger_entry": SIZES[1]}


@pytest.mark.parametrize("state", STATES)
def test_the_allocation_lines_check_reads_by_key(state: str) -> None:
    """`private.check_allocation_lines`, which verifies a set of allocation lines before it is posted: on the ledger of
    each state, 30 and 60 files whose payment settles the item's interest (two accruals of 10,00), then 5,00 of principal
    (as much as the item still owes, by its indemnity)."""
    found: dict[int, dict[str, int]] = {}
    with psycopg.connect(ADMIN) as conn, conn.transaction(force_rollback=True):
        w = _ledger(conn, state)
        sets.charges(conn, w, "2026-10-03", FILES)
        sets.post(conn)
        for files in (30, 60):
            with conn.transaction(force_rollback=True):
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
                if state in sets.STATES:
                    sets.plant_statistics(conn, state)
                with sets.reads_by_caller(conn) as plans:
                    conn.execute("set role postgres")
                    conn.execute("select private.check_allocation_lines()")
                    conn.execute("reset role")
                found[files] = {
                    t: sum(tables.get(t, 0) for tables in plans.values()) for t in sets.STORED
                }
    # a file: its item's two accounts for each of the checks, their three postings, the interest's two again; the scope
    # (the item, the file, its first ownership period) once a line
    print(f"\n{state}: {found}")
    over = {n: {t: r for t, r in rows.items() if r > 8 * n} for n, rows in found.items()}
    assert not any(over.values()), over


def test_a_reversal_reads_its_receivables_history_twice() -> None:
    """Files of 12 accruals: the reversal of one asks each receivable's credits whether one is a payment, and never its
    debits whether one is a netting (it debits nothing); then the balances. A large file has 200 receivables of dozens of
    accruals each."""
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
    # its own two credits (the reversal's lines), one entry each; 24 accruals' entries more before
    assert verified["ledger_entry"] <= 20 * 4, verified
    # its lines, six times (18), and the 13 postings of its two receivables, twice: the payments among them, the balances
    assert verified["ledger_posting"] <= 20 * 80, verified


def test_every_function_that_read_a_stored_table_is_named_above() -> None:
    """So a trigger or a helper added later to a set answers here too."""
    seen = {
        function
        for state in STATES
        for by_size in reads(state).values()
        for found in by_size.values()
        for function, tables in found.items()
        if tables.keys() & set(sets.STORED)
    }
    assert seen <= set(FUNCTIONS), seen - set(FUNCTIONS)
