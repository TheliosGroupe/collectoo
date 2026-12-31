# ruff: noqa: E501 - SQL fixtures read better unwrapped; the f-strings hold the tests' own constants
"""Sets of ledger entries as `private.ledger_post_set` takes them, for the reads tests and the timing script (M3c-1
step 1; plan docs/design/m3c-1-plan.md §4.1, §7, §8): a servicer's professional loans, and for all of them at once the
accruals, charges, capitalisations, allocations and reversals the posting and its corrections will send. Plays the
owner of the tables: `conn` is `postgres` or the local stack's superuser, in the caller's transaction."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

import psycopg
from explain_helpers import caller, explained, scans_of
from integration_helpers import one

PACK = "professional_loan.professional_credit"
START = "2026-09-30"
# the tables a posting reads, and the ones it works on
STORED = (
    "ledger_entry",
    "ledger_posting",
    "ledger_account",
    "claim_ownership_period",
    "account",
    "claim_item",
    "payment",
    "organization",
    "portfolio",
)
COMPARED = "pairs compared"
WORKING = ("_lps_entry", "_lps_line", "_lps_e", "_lps_l", "_lps_x", "_lps_new", "_lps_rev_acct")


@dataclass(frozen=True)
class World:
    """A servicer, its client and `files` confirmed loans of `items` items each."""

    org: uuid.UUID
    client: uuid.UUID
    portfolio: uuid.UUID
    version: uuid.UUID
    files: int
    items: int


def world(conn: psycopg.Connection[Any], files: int, items: int = 2, others: int = 0) -> World:
    """`files` confirmed professional loans of `items` items, each owned by the client since START; nothing posted. The
    servicer has `others` more clients and payments, and its client as many more portfolios, all empty."""
    org, client, portfolio = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    conn.execute(
        "insert into public.organization (id, kind, legal_name) values (%s, 'servicer', 'Lots')",
        (org,),
    )
    conn.execute(
        "insert into public.organization (id, kind, servicer_organization_id, legal_name)"
        " values (%s, 'creditor_client', %s, 'Client des lots')",
        (client, org),
    )
    conn.execute(
        "insert into public.portfolio (id, organization_id, client_organization_id, name) values (%s, %s, %s, 'Lots')",
        (portfolio, org, client),
    )
    conn.execute(
        """insert into public.organization (kind, servicer_organization_id, legal_name)
           select 'creditor_client', %s, 'Autre client ' || g from generate_series(1, %s::integer) g""",
        (org, others),
    )
    conn.execute(
        """insert into public.portfolio (organization_id, client_organization_id, name)
           select %s, %s, 'Autre ' || g from generate_series(1, %s::integer) g""",
        (org, client, others),
    )
    version = one(
        conn,
        "select id from private.rule_pack_version where pack_code = %s order by effective_from, revision limit 1",
        (PACK,),
    )
    conn.execute(
        """insert into public.account (id, organization_id, client_organization_id, portfolio_id, claim_type_code,
             external_ref, legal_regime, status)
           select md5(%s || g)::uuid, %s, %s, %s, 'professional_loan', 'L-' || g, 'professional_credit', 'in_collection'
           from generate_series(1, %s::integer) g""",
        (str(portfolio), org, client, portfolio, files),
    )
    conn.execute(
        """insert into public.claim_ownership_period (account_id, owner_organization_id, servicer_organization_id,
             mandate_type, valid_from)
           select a.id, %s, %s, 'mandate_amicable', %s from public.account a where a.portfolio_id = %s""",
        (client, org, START, portfolio),
    )
    conn.execute(
        """insert into public.claim_item (id, account_id, kind, ref, due_date, original_minor)
           select md5(k.n || ':' || a.id)::uuid, a.id, 'invoice', 'I' || k.n, '2026-08-01', 1
           from public.account a cross join generate_series(1, %s::integer) k (n) where a.portfolio_id = %s""",
        (items, portfolio),
    )
    conn.execute(
        """insert into public.payment (organization_id, channel, method, amount_minor, currency, booking_date, status)
           select %s, 'psp', 'sct', 100, 'EUR', %s, 'unmatched' from generate_series(1, %s::integer) g""",
        (org, START, others),
    )
    return World(org, client, portfolio, version, files, items)


def booked(day: str) -> str:
    """The date of a set's day: « 2026-10-01 », or « 2026-10-01#3 » when the same day is posted again (the third time
    more): the whole of it goes into the idempotency keys and names the set (« acc:2026-10-01#3 »)."""
    return day.split("#", maxsplit=1)[0]


def _begin(conn: psycopg.Connection[Any]) -> None:
    conn.execute("select private.ledger_post_set_begin()")


def _entries(  # noqa: PLR0913, PLR0917 - one set of entries
    conn: psycopg.Connection[Any], w: World, kind: str, day: str, key: str, files: int, first: int
) -> None:
    """The set's engine entries, one per file: `files` of the world's from the `first` on (by reference)."""
    _begin(conn)
    conn.execute(
        """insert into pg_temp._lps_entry (entry_no, organization_id, entry_type, effective_date, idempotency_key,
             account_id, source_type, source_id, engine_version, inputs_hash, rule_pack_version_id)
           select g - %s + 1, %s, %s, %s, %s || g || ':' || %s, md5(%s || g)::uuid, 'engine', 'rule:lots', 'engine-1',
                  repeat('a', 64), %s
           from generate_series(%s::integer, %s::integer) g""",
        (
            first,
            w.org,
            kind,
            booked(day),
            key,
            w.org,
            str(w.portfolio),
            w.version,
            first,
            first + files - 1,
        ),
    )


def accruals(
    conn: psycopg.Connection[Any], w: World, day: str, files: int | None = None, first: int = 1
) -> None:
    """One accrual a file: contractual interest of each of its items (10,00 each), their sum on the owner's claim."""
    _entries(conn, w, "accrual", day, f"acc:{day}:", files or w.files, first)
    conn.execute(
        """insert into pg_temp._lps_line (entry_no, line_no, book, amount_minor, currency, claim_item_id, component)
           select e.entry_no, k.n, 'debtor_receivable', 1000, 'EUR', md5(k.n || ':' || e.account_id)::uuid,
                  'contractual_interest'
           from pg_temp._lps_entry e cross join generate_series(1, %s::integer) k (n)
           union all
           select e.entry_no, %s + 1, 'owner_claim', -1000 * %s, 'EUR', null, 'contractual_interest'
           from pg_temp._lps_entry e""",
        (w.items, w.items, w.items),
    )


def _on_first_item(
    conn: psycopg.Connection[Any], lines: tuple[tuple[str, int, str | None], ...]
) -> None:
    """Lines of every entry of the set: (book, amount, component), the receivables on the file's first item."""
    for n, (book, amount, component) in enumerate(lines, 1):
        conn.execute(
            """insert into pg_temp._lps_line (entry_no, line_no, book, amount_minor, currency, claim_item_id, component)
               select e.entry_no, %s, %s::text, %s, 'EUR',
                      case when %s::text = 'debtor_receivable' then md5('1:' || e.account_id)::uuid end, %s
               from pg_temp._lps_entry e""",
            (n, book, amount, book, component),
        )


def charges(conn: psycopg.Connection[Any], w: World, day: str, files: int, first: int = 1) -> None:
    _entries(conn, w, "charge", day, f"chg:{day}:", files, first)
    _on_first_item(
        conn,
        (
            ("debtor_receivable", 500, "contractual_indemnity"),
            ("owner_claim", -500, "contractual_indemnity"),
        ),
    )


def capitalisations(
    conn: psycopg.Connection[Any], w: World, day: str, files: int, first: int = 1
) -> None:
    _entries(conn, w, "capitalisation", day, f"cap:{day}:", files, first)
    _on_first_item(
        conn,
        (
            ("debtor_receivable", 300, "capitalised_interest"),
            ("debtor_receivable", -300, "contractual_interest"),
            ("owner_claim", -300, "capitalised_interest"),
            ("owner_claim", 300, "contractual_interest"),
        ),
    )


def allocations(
    conn: psycopg.Connection[Any], w: World, day: str, files: int, first: int = 1
) -> None:
    """One allocation a file of a payment of 4,00 booked that day, on its first item's interest."""
    conn.execute(
        """insert into public.payment (id, organization_id, channel, method, amount_minor, currency, booking_date,
             status, account_id, client_organization_id, portfolio_id, match_method, matched_at)
           select md5('pay' || %s || a.id)::uuid, %s, 'psp', 'sct', 400, 'EUR', %s, 'matched', a.id, %s, %s, 'manual',
                  now()
           from generate_series(%s::integer, %s::integer) g
           cross join lateral (select md5(%s || g)::uuid as id) a""",
        (
            day,
            w.org,
            booked(day),
            w.client,
            w.portfolio,
            first,
            first + files - 1,
            str(w.portfolio),
        ),
    )
    _begin(conn)
    conn.execute(
        """insert into pg_temp._lps_entry (entry_no, organization_id, entry_type, effective_date, idempotency_key,
             account_id, payment_id, source_type, source_id, engine_version, inputs_hash)
           select g - %s + 1, %s, 'allocation', %s, 'alloc:' || %s || ':' || g || ':' || %s, a.id,
                  md5('pay' || %s || a.id)::uuid, 'allocation_run', 'lots', 'alloc-1', repeat('a', 64)
           from generate_series(%s::integer, %s::integer) g
           cross join lateral (select md5(%s || g)::uuid as id) a""",
        (
            first,
            w.org,
            booked(day),
            day,
            w.org,
            day,
            first,
            first + files - 1,
            str(w.portfolio),
        ),
    )
    _on_first_item(
        conn,
        (
            ("unallocated_payment", 400, None),
            ("client_payable", -400, None),
            ("debtor_receivable", -400, "contractual_interest"),
            ("owner_claim", 400, "contractual_interest"),
        ),
    )


def reversals(  # noqa: PLR0913, PLR0917 - one set of entries
    conn: psycopg.Connection[Any], w: World, of: str, day: str, files: int, first: int = 1
) -> None:
    """The reversals of the entries of the set `of` (« acc:<day> »: its kind and day) of `files` files."""
    _begin(conn)
    conn.execute(
        """insert into pg_temp._lps_entry (entry_no, organization_id, entry_type, effective_date, idempotency_key,
             reverses_entry_id, reason)
           select g - %s + 1, %s, 'reversal', %s, 'rev:' || %s || ':' || g || ':' || %s, e.id, 'recalcul'
           from generate_series(%s::integer, %s::integer) g
           cross join lateral (select x.id from public.ledger_entry x
                               where x.organization_id = %s and x.idempotency_key = %s || ':' || g || ':' || %s
                               offset 0) e""",
        (first, w.org, booked(day), of, w.org, first, first + files - 1, w.org, of, w.org),
    )


def post(conn: psycopg.Connection[Any]) -> int:
    """Posts the set prepared and runs what a commit would: the number of entries it created."""
    created = one(conn, "select count(*) from private.ledger_post_set() x where x.created")
    conn.execute("select private.ledger_check_now()")
    return int(created)


def _compared(node: dict[str, Any]) -> int:
    n = int(node.get("Actual Loops", 1)) * int(node.get("Rows Removed by Join Filter", 0))
    return n + sum(_compared(c) for c in node.get("Plans", []))


@contextmanager
def reads_by_caller(
    conn: psycopg.Connection[Any],
) -> Iterator[dict[str, dict[str, int]]]:
    """The rows the executed plans read meanwhile, of each stored or working table, per function whose statement read
    them (explain_helpers.caller): {function: {table: rows}}, known at the end; and as COMPARED, the pairs of rows its
    joins compared and threw away (a nested loop over a table read once). `conn`: a superuser's."""
    reads: dict[str, dict[str, int]] = {}
    logged = 0

    class Plans(list[dict[str, Any]]):
        def append(self, plan: dict[str, Any]) -> None:
            nonlocal logged
            logged += 1
            for scan in scans_of(plan):
                if scan.entries and scan.table in (*STORED, *WORKING):
                    of = reads.setdefault(caller(plan), {})
                    of[scan.table] = of.get(scan.table, 0) + scan.entries
            if n := _compared(plan["Plan"]):
                of = reads.setdefault(caller(plan), {})
                of[COMPARED] = of.get(COMPARED, 0) + n

    with explained(conn, into=Plans()):
        yield reads
    assert logged, "auto_explain logged nothing"


# -- statistics ----------------------------------------------------------------------------------------------------------
STATES = ("vacuumed empty", "zero density", "analysed")
# One row more than « zero density »: an index is priced at its pages over its rows, so at two rows a probe costs half the
# index, and reading the table whole seems cheaper than one probe. Autovacuum leaves it after rolled-back tests or a purge
# (73 pages for 3 organizations on a local stack). Planted table by table: the others analysed.
TWO_ROWS = "two rows counted"


def plant_statistics(
    conn: psycopg.Connection[Any], state: str, tables: tuple[str, ...] = STORED
) -> None:
    """The stored tables' statistics as the state leaves them, in the test's transaction (a superuser's):
    « vacuumed empty »: vacuumed when their last rows had gone, the pages given back — no page, no row counted; their
      indexes keep the pages they had, with no entry counted;
    « zero density »: vacuumed when no row was live, the pages kept (another transaction held the lock the truncation
      needs) — the planner expects one row whatever they hold;
    « two rows counted »: the same with two rows still live when it passed;
    « analysed »: as autovacuum leaves a ledger in use."""
    for t in tables:
        table = f"public.{t}"
        if state == "analysed":
            conn.execute(f"analyze {table}")
            continue
        conn.execute("delete from pg_statistic where starelid = %s::regclass", (table,))
        conn.execute(
            """update pg_class set reltuples = %s, relallvisible = 0,
                 relpages = case when oid = %s::regclass and %s then 0
                                 else greatest(2, pg_relation_size(oid) / 8192) end
               where oid = %s::regclass or oid in (select indexrelid from pg_index where indrelid = %s::regclass)""",
            (2 if state == TWO_ROWS else 0, table, state == "vacuumed empty", table, table),
        )


def empty_ledger(conn: psycopg.Connection[Any]) -> None:
    """The ledger emptied to no page, in the test's transaction (rolled back), with every table that refers to it: what
    a session's first small post meets on a new servicer's database. Their triggers (append-only, ALWAYS) are off
    meanwhile, then back as they were."""
    tables = [
        str(r[0])
        for r in conn.execute(
            """with recursive t (oid) as (
                 select unnest(array['public.ledger_entry', 'public.ledger_posting', 'public.ledger_account']::regclass[])
                 union
                 select c.conrelid from t join pg_constraint c on c.confrelid = t.oid and c.contype = 'f')
               select distinct oid::regclass::text from t"""
        ).fetchall()
    ]
    modes = conn.execute(
        """select t.tgrelid::regclass::text, quote_ident(t.tgname), t.tgenabled from pg_trigger t
           where t.tgrelid = any(%s::regclass[]) and not t.tgisinternal and t.tgenabled <> 'D'""",
        (tables,),
    ).fetchall()
    for table, trigger, _ in modes:
        conn.execute(f"alter table {table} disable trigger {trigger}")
    conn.execute(f"truncate {', '.join(tables)}")
    # as the vacuum that gave the last page back left them: no row counted (a truncation leaves « never vacuumed », for
    # which the planner supposes ten pages)
    conn.execute(
        "update pg_class set reltuples = 0, relpages = 0 where oid = any(%s::regclass[])", (tables,)
    )
    for table, trigger, mode in modes:
        conn.execute(
            f"alter table {table} enable {'always ' if mode in (b'A', 'A') else ''}trigger {trigger}"
        )
