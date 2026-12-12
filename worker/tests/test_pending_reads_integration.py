# ruff: noqa: E501 - SQL fixtures read better unwrapped
"""M3b-3 (needs `make up`; brief B5 « every new read keyed »; plan docs/design/m3b-3-plan.md §5.3, §5.4): the
loader's new reads — each file's schedule (`engine_db._Batch._schedules`), its money pending (`_Batch._pending`, with
the day the ledger would date it: `not_before`), what the bank had left of each payment (`_Batch._left`) — and
the pending-marking helper (`private.engine_mark_pending_files`, run by the payment, candidate and direct-payment
triggers) with the ledger's trigger that calls it when money leaves a payment (`private.engine_dirty_after_money_out`)
stay keyed whatever the statistics.

In the test's rolled-back transaction, OTHER files of the same servicer are planted with their borrowers
(account_party), two matched payments each, an unmatched payment proposed for each (payment_match_candidate), two
direct payments each, the second refused and classified by ops (direct_payment_settlement), a schedule of LINES
lines each (schedule_line), and the ledger of a payment each (ledger_entry, ledger_posting): allocated to another file,
returned by the bank for a part of it; every table analysed, or without statistics (the planner's defaults), or
taken for empty (as one vacuumed after a rolled-back import), or last analysed when three files held all of it (a book
just imported: each file taken for a third of the table). Then a chunk of CHUNK loan files (each with its borrower,
a co-borrower shared with the next file, a matched payment with that ledger, a direct payment requested, one refused —
classified by ops on half of the files — and a schedule) is read as the nightly reads it: no plan node of those reads
handles more than PER_NODE rows of a planted table — a sequential scan or a hash of the whole table would read the
planted rows. The planted files are loans, as in a loan servicer's book: an invoice servicer's CHUNK files then stop at
the helper's first question (has this servicer a file of a pending-reading pack?),
answered by one probe of account_pending_reading_idx — never by reading the loans of every servicer."""

from __future__ import annotations

from datetime import date
from typing import Any

import psycopg
import pytest
from explain_helpers import ADMIN, explained
from statement_helpers import bank_tenant

from collectoo_worker import engine_db

pytestmark = pytest.mark.integration
OTHER = 10_000
LINES = 2
CHUNK = 500
# a keyed node handles a few rows a file (its borrower and co-borrower rows, each party's two files, their payments, the
# three entries of each): at most 10 a file, under the planted rows of every watched table (10,000 at least)
PER_NODE = 10 * CHUNK
WATCHED = {
    "account",
    "account_party",
    "payment",
    "payment_match_candidate",
    "direct_payment",
    "direct_payment_settlement",
    "schedule_line",
    "ledger_entry",
    "ledger_posting",
}


def _node_work(node: dict[str, Any]) -> int:
    """The rows one plan node handled (its children apart): those it returned and those it threw away."""
    return int(node.get("Actual Loops", 1)) * (
        int(node.get("Actual Rows", 0))
        + int(node.get("Rows Removed by Filter", 0))
        + int(node.get("Rows Removed by Join Filter", 0))
        + int(node.get("Rows Removed by Index Recheck", 0))
    )


def _nodes(node: dict[str, Any]) -> list[dict[str, Any]]:
    return [node, *(n for c in node.get("Plans", []) for n in _nodes(c))]


def _heavy(plans: list[dict[str, Any]], marker: str) -> list[tuple[str, str, int]]:
    """The nodes on a watched table that handled more than PER_NODE rows, in the plans whose text holds `marker`."""
    return [
        (n["Node Type"], n["Relation Name"], _node_work(n))
        for p in plans
        if marker in p["Query Text"]
        for n in _nodes(p["Plan"])
        if n.get("Relation Name") in WATCHED and _node_work(n) > PER_NODE
    ]


def _invoices(conn: psycopg.Connection[Any], tenant: dict[str, Any]) -> list[str]:
    """An invoice servicer's CHUNK files, in the caller's transaction."""
    return [
        str(r[0])
        for r in conn.execute(
            """insert into public.account (organization_id, client_organization_id, portfolio_id, claim_type_code,
                 external_ref, legal_regime, currency, status)
               select %s, %s, %s, 'b2b_invoice', 'INV-' || g, 'commercial_b2b', 'EUR', 'in_collection'
               from generate_series(1, %s) g returning id""",
            (tenant["servicer"], tenant["client"], tenant["portfolio"], CHUNK),
        ).fetchall()
    ]


def _ledger(conn: psycopg.Connection[Any], tenant: dict[str, Any]) -> None:
    """The ledger of each file's first payment, 10,00 €: 1,00 € allocated on its day to one other file of the client's
    (its opening is one entry: private.ledger_post makes its working tables again at each call), then, on 2025-09-24,
    2,00 € returned by the bank and the allocation with them — 8,00 € wait."""
    org = tenant["servicer"]
    conn.execute(
        """create temp table _paid on commit drop as
           select row_number() over (order by p.id)::integer as n, f.g, p.id, gen_random_uuid() as item
           from _f f join (select distinct on (q.account_id) q.account_id, q.id from public.payment q
                           order by q.account_id, q.id) p on p.account_id = f.account"""
    )
    [(account,)] = conn.execute(
        """insert into public.account (organization_id, client_organization_id, portfolio_id, claim_type_code,
             external_ref, legal_regime, currency, status, contract_date)
           values (%s, %s, %s, 'professional_loan', 'KEYED-' || gen_random_uuid(), 'professional_credit', 'EUR',
                   'in_collection', '2022-06-01') returning id""",
        (org, tenant["client"], tenant["portfolio"]),
    ).fetchall()
    conn.execute(
        """insert into public.claim_ownership_period (account_id, owner_organization_id, servicer_organization_id,
             mandate_type, valid_from) values (%s, %s, %s, 'mandate_amicable', '2025-08-20')""",
        (account, tenant["client"], org),
    )
    conn.execute(
        """insert into public.claim_item (id, account_id, kind, ref, issue_date, original_minor)
           select item, %s, 'loan_principal', 'K-' || n, '2022-06-01', 100 from _paid""",
        (account,),
    )
    conn.execute(
        """select private.ledger_post(%s, 'adjustment', '2025-08-20', 'opening:keyed:' || %s::text,
             (select jsonb_agg(jsonb_build_object('book', 'debtor_receivable', 'amount_minor', 100, 'currency', 'EUR',
                                                  'claim_item_id', item, 'component', 'principal')) from _paid)
             || jsonb_build_array(jsonb_build_object(
                  'book', 'owner_claim', 'amount_minor', -100 * (select count(*) from _paid), 'currency', 'EUR',
                  'component', 'principal')),
             jsonb_build_object('account_id', %s::uuid, 'reason', 'ouverture'))""",
        (org, account, account),
    )
    conn.execute("select private.ledger_post_set_begin()")
    conn.execute(
        """insert into pg_temp._lps_entry (entry_no, organization_id, entry_type, effective_date, idempotency_key,
             account_id, payment_id, source_type, source_id)
           select n, %s, 'allocation', '2025-09-20', 'alloc:keyed:' || id, %s, id, 'allocation_run',
                  gen_random_uuid() from _paid""",
        (org, account),
    )
    conn.execute(
        """insert into pg_temp._lps_line (entry_no, line_no, book, amount_minor, currency, claim_item_id, component)
           select n, l.no, l.book, l.amount, 'EUR', case when l.no = 3 then item end, l.component
           from _paid cross join (values (1, 'unallocated_payment', 100, null), (2, 'client_payable', -100, null),
                                         (3, 'debtor_receivable', -100, 'principal'),
                                         (4, 'owner_claim', 100, 'principal')) l (no, book, amount, component)"""
    )
    conn.execute("select count(*) from private.ledger_post_set()")
    conn.execute("select private.ledger_post_set_begin()")
    conn.execute(
        """insert into pg_temp._lps_entry (entry_no, organization_id, entry_type, effective_date, idempotency_key,
             reverses_entry_id, reason)
           select p.n, %s, 'reversal', '2025-09-24', 'return:keyed:' || p.id, e.id, 'Paiement retourné'
           from _paid p join public.ledger_entry e on e.payment_id = p.id and e.entry_type = 'allocation'""",
        (org,),
    )
    conn.execute("select count(*) from private.ledger_post_set()")
    _money_out(conn, tenant, "2025-09-24", CHUNK + OTHER)


def _money_out(conn: psycopg.Connection[Any], tenant: dict[str, Any], day: str, files: int) -> None:
    """2,00 € of the first payment of each of the first `files` files returned by the bank on `day`, on no file."""
    conn.execute("select private.ledger_post_set_begin()")
    conn.execute(
        """insert into pg_temp._lps_entry (entry_no, organization_id, entry_type, effective_date, idempotency_key,
             payment_id, source_type, source_id, reason)
           select n, %s, 'cash_out', %s::date, 'cash_out:keyed:' || %s || id, id, 'bank_transaction', gen_random_uuid(),
                  'Paiement retourné par la banque' from _paid where g <= %s""",
        (tenant["servicer"], day, day, files),
    )
    conn.execute(
        """insert into pg_temp._lps_line (entry_no, line_no, book, amount_minor, currency, bank_account_id)
           select n, l.no, l.book, l.amount, 'EUR', case when l.no = 2 then %s::uuid end
           from _paid cross join (values (1, 'unallocated_payment', 200), (2, 'client_money_cash', -200))
                                   l (no, book, amount) where g <= %s""",
        (tenant["bank"], files),
    )
    conn.execute("select count(*) from private.ledger_post_set()")


def _plant(  # noqa: PLR0913 - the files, their schedules' length, the statistics
    conn: psycopg.Connection[Any],
    tenant: dict[str, Any],
    statistics: str,
    *,
    chunk: int = CHUNK,
    other: int = OTHER,
    lines: int = LINES,
) -> list[str]:
    """The other files and the chunk's, in the caller's transaction; the chunk's ids."""
    if statistics == "few":
        _plant(conn, tenant, "analysed", chunk=2, other=1, lines=60)
        conn.execute("drop table _f, _paid")
    org, client, portfolio = tenant["servicer"], tenant["client"], tenant["portfolio"]
    conn.execute(
        """create temp table _f on commit drop as
           select g, g <= %s as chunk, gen_random_uuid() as account, gen_random_uuid() as item,
                  gen_random_uuid() as party, gen_random_uuid() as unmatched
           from generate_series(1, %s) g""",
        (chunk, chunk + other),
    )
    conn.execute(
        """insert into public.account (id, organization_id, client_organization_id, portfolio_id, claim_type_code,
             external_ref, legal_regime, currency, status, contract_date)
           select f.account, %s, %s, %s,
                  'professional_loan', 'KEYED-' || f.g || '-' || left(f.account::text, 8), 'professional_credit',
                  'EUR', 'in_collection', '2022-06-01'
           from _f f""",
        (org, client, portfolio),
    )
    conn.execute(
        """insert into public.party (id, organization_id, client_organization_id, kind, display_name)
           select f.party, %s, %s, 'legal_entity', 'Débiteur ' || f.g from _f f""",
        (org, client),
    )
    conn.execute(
        """insert into public.account_party (account_id, party_id, role, capacity)
           select f.account, f.party, 'borrower', 'legal_entity' from _f f
           union all  -- each chunk file's co-borrower is the next one's borrower (money held on another file)
           select f.account, n.party, 'co_borrower', 'legal_entity'
           from _f f join _f n on n.g = f.g + 1 and n.chunk where f.chunk"""
    )
    conn.execute(
        """insert into public.claim_item (id, account_id, kind, ref, issue_date, original_minor)
           select f.item, f.account, 'loan_principal', 'K-' || f.g, '2022-06-01', 100000 from _f f"""
    )
    conn.execute(
        """insert into public.claim_ownership_period (account_id, owner_organization_id, servicer_organization_id,
             mandate_type, valid_from) select f.account, %s, %s, 'mandate_amicable', '2025-08-20' from _f f""",
        (client, org),
    )
    conn.execute(
        """insert into public.schedule_line (account_id, claim_item_id, schedule_version, seq, due_date, capital_minor,
             interest_minor, insurance_minor, crd_after_minor, source)
           select f.account, f.item, 1, s, date '2022-07-10' + (s - 1) * 30, %s, 100, 0, %s::bigint * (%s - s), 'rebuilt'
           from _f f cross join generate_series(1, %s) s""",
        (100000 // lines, 100000 // lines, lines, lines),
    )
    conn.execute(
        """insert into public.payment (organization_id, channel, method, amount_minor, currency, booking_date, status,
             account_id, match_method, matched_at)
           select %s, 'psp', 'card', 1000, 'EUR', '2025-09-20', 'matched', f.account, 'manual', now()
           from _f f cross join generate_series(1, case when f.chunk then 1 else 2 end)""",
        (org,),
    )
    conn.execute(
        """insert into public.payment (id, organization_id, channel, method, amount_minor, currency, booking_date,
             status)
           select f.unmatched, %s, 'psp', 'card', 1000, 'EUR', '2025-09-20', 'unmatched' from _f f where not f.chunk""",
        (org,),
    )
    conn.execute(
        """insert into public.payment_match_candidate (payment_id, rank, organization_id, account_id, rule)
           select f.unmatched, 1, %s, f.account, 'R3' from _f f where not f.chunk""",
        (org,),
    )
    # review round 2: two direct payments a file, the second refused; half the chunk's refused ones classified by ops
    # (direct_payment_settlement) — so the reads of both tables read planted rows, through their keys
    doc = conn.execute(
        """insert into public.document (organization_id, client_organization_id, kind, storage_path, sha256, mime_type)
           values (%s, %s, 'evidence', 'test/keyed-' || gen_random_uuid(), repeat('a', 64), 'application/pdf')
           returning id""",
        (org, client),
    ).fetchone()
    assert doc is not None
    conn.execute(
        """insert into public.direct_payment (organization_id, client_organization_id, portfolio_id, account_id,
             currency, amount_minor, paid_on, evidence_document_id, reason, requested_by)
           select %s, %s, %s, f.account, 'EUR', 1000 + k, '2025-09-21', %s, 'relevé du client', gen_random_uuid()
           from _f f cross join generate_series(1, 2) k""",
        (org, client, portfolio, doc[0]),
    )
    conn.execute(
        """update public.direct_payment d set status = 'refused', decided_at = now(), refusal_code = 'more_than_due'
           from _f f where d.account_id = f.account and d.amount_minor = 1002"""
    )
    conn.execute(
        """insert into public.direct_payment_settlement (direct_payment_id, organization_id, client_organization_id,
             portfolio_id, account_id, reason)
           select d.id, %s, %s, %s, f.account, 'non reçu'
           from _f f join public.direct_payment d on d.account_id = f.account and d.status = 'refused'
           where not f.chunk or f.g %% 2 = 0""",
        (org, client, portfolio),
    )
    _ledger(conn, tenant)
    tables = (
        "account",
        "party",
        "account_party",
        "claim_item",
        "schedule_line",
        "payment",
        "payment_match_candidate",
        "direct_payment",
        "direct_payment_settlement",
        "ledger_entry",
        "ledger_posting",
    )
    for table in tables if statistics == "analysed" else ():
        conn.execute(f"analyze public.{table}")
    if statistics == "emptied":
        conn.execute("reset role")
        conn.execute(
            "update pg_class set relpages = 1, reltuples = 0 where oid = any(%s::regclass[])",
            ([f"public.{t}" for t in tables],),
        )
        conn.execute("set role postgres")
    return [
        str(r[0]) for r in conn.execute("select account from _f where chunk order by g").fetchall()
    ]


def _marked_since(conn: psycopg.Connection[Any], stamp: Any, files: list[str]) -> int:
    """How many of `files` were marked after `stamp`."""
    [(count,)] = conn.execute(
        "select count(distinct account_id) from private.engine_summary_dirty where stamp > %s and account_id = any(%s::uuid[])",
        (stamp[0], files),
    ).fetchall()
    return int(count)


@pytest.mark.parametrize("statistics", ["none", "emptied", "analysed", "few"])
def test_the_new_reads_stay_keyed_whatever_the_statistics(statistics: str) -> None:
    tenant, invoicer = bank_tenant(), bank_tenant()
    with psycopg.connect(ADMIN) as conn, conn.transaction(force_rollback=True):
        conn.execute("set role postgres")
        invoices = _invoices(conn, invoicer)
        chunk = _plant(conn, tenant, statistics)
        batch = engine_db._Batch(conn, chunk, date(2026, 12, 12))
        [before] = conn.execute(
            "select coalesce(max(stamp), 0) from private.engine_summary_dirty"
        ).fetchall()
        conn.execute("reset role")
        with explained(conn) as plans:
            conn.execute("set role postgres")
            pending = batch._pending(chunk)
            batch._left({f: [] for f in chunk}, pending)
            schedules = batch._schedules(chunk, {}, {})
            conn.execute("select private.engine_mark_pending_files(%s::uuid[])", (chunk,))
            conn.execute("select private.engine_mark_pending_files(%s::uuid[])", (invoices,))
            conn.execute("reset role")
        marked = _marked_since(conn, before, chunk), _marked_since(conn, before, invoices)
        assert marked == (CHUNK, 0)
        # money leaving the payment each chunk file was taken back from (private.engine_dirty_after_money_out)
        conn.execute(
            "delete from private.engine_summary_dirty where account_id = any(%s::uuid[])", (chunk,)
        )
        with explained(conn) as out:
            conn.execute("set role postgres")
            _money_out(conn, tenant, "2025-09-25", CHUNK)
            conn.execute("reset role")
        assert _marked_since(conn, before, chunk) == CHUNK
        # what the reads found: each chunk file's payment and its neighbours' (held on another file of its debtor), its
        # direct payment requested and, on every other file, the refused one ops have not classified; each file's
        # schedule; every chunk file marked
        states = [m.state for v in pending.values() for m in v]
        assert sorted(set(states)) == [
            "direct_refused",
            "direct_requested",
            "held_other_file",
            "matched",
        ]
        assert (
            states.count("matched"),
            states.count("held_other_file"),
            states.count("direct_requested"),
            states.count("direct_refused"),
        ) == (CHUNK, 2 * (CHUNK - 1), CHUNK, CHUNK // 2)
        # each payment, returned by the bank for 2,00 € on 2025-09-24, and what was left of it from its day
        returned, paid = date(2025, 9, 24), date(2025, 9, 20)
        held = [m for v in pending.values() for m in v if m.state in ("matched", "held_other_file")]
        assert {(m.amount_minor, m.not_before, m.left) for m in held} == {
            (800, returned, ((paid, 1000), (returned, 800)))
        }
        assert sum(len(v) for v in schedules.values()) == CHUNK * LINES
        for marker in (
            "payment_match_candidate",
            "v.open or o.day is not null",
            "schedule_line",
            "account_party",
            "rule_pack_code like",
        ):
            heavy = _heavy(plans, marker)
            assert not heavy, (marker, heavy)
        for marker in (
            "n.reverses_entry_id",
            "q.account_id from public.payment q",
            "account_party",
        ):
            assert any(marker in p["Query Text"] for p in out), marker
            heavy = _heavy(out, marker)
            assert not heavy, (marker, heavy)
        assert any("payment_match_candidate" in p["Query Text"] for p in plans)
        assert any("direct_payment_settlement" in p["Query Text"] for p in plans)
        assert any("schedule_line" in p["Query Text"] for p in plans)
        assert any("v.open or o.day is not null" in p["Query Text"] for p in plans)
        assert (
            sum("rule_pack_code like" in p["Query Text"] for p in plans) == 2
        )  # the first question, asked twice
