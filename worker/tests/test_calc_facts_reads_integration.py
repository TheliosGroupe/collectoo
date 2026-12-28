# ruff: noqa: E501, S608 - SQL fixtures read better unwrapped; the f-strings hold the tests' own constants
"""M3a-3 (needs `make up`; plan docs/design/m3a-3-plan.md §7): the per-row and per-call reads this slice adds or
redefines stay keyed whatever the statistics, because each will run at volume — the engine's postings at the monthly
close (M3c-1: an entry per file), restatement sets (M3c-2), the 50k allocation run, a 50k confirmation.

Each test runs in one rolled-back transaction: it plants other servicers' rows on two keys (n_distinct 2: the
planner then believes a key holds half the table) in the tables a read probes, analyses them, runs the read and
bounds the rows the executed plans read of each table (`_reads`) per unit of work:
- the LG010 guard (`private.ledger_posting_guard`'s engine pass, `private.ledger_engine_faults`), per engine line;
- `private.ledger_post_set`'s reversal rows (the reversed entry's lines), per reversed entry;
- `private.check_allocation_lines`, per allocation line (through `private.post_allocations`);
- the legal-date refresh (`private.refresh_legal_dates`), per hold or event written;
- `private.board_tape_facts`, per staged fact (notices, accelerations naming them, rates).

Review round 1 adds the working tables the engine pass and the reversal rows scan (`pg_temp._lg10_x`,
`pg_temp._lps_entry`, by pg_stat_xact), bounded per line or per row too, at sizes where a scan per line or per row
would be quadratic (200 capitalisations, 2,000 reversal rows); and the capitalisation's balance probe
(`private.receivable_low`, per credited ledger account), the cost's title probes and the legal-date block (per file).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import psycopg
import pytest
from explain_helpers import ADMIN, explained, rows_read
from integration_helpers import one

pytestmark = pytest.mark.integration

PLANTED = 4000
WATCHED = (
    "public.account_event",
    "public.account_hold",
    "public.enforceable_title",
    "public.contract_terms",
    "public.ledger_entry",
    "public.ledger_posting",
    "public.ledger_account",
    "public.account",
    "public.claim_item",
    "public.claim_ownership_period",
    "private.boarding_staging",
    "private.engine_state",
)


@contextmanager
def _rolled_back() -> Iterator[psycopg.Connection[Any]]:
    """As postgres, in a transaction rolled back, on the superuser's connection: auto_explain's settings are its own."""
    with psycopg.connect(ADMIN) as conn, conn.transaction(force_rollback=True):
        conn.execute("set local role postgres")
        yield conn


@contextmanager
def _reads(conn: psycopg.Connection[Any]) -> Iterator[dict[str, int]]:
    """The rows the executed plans read meanwhile of each watched table, known at the end. Never pg_stat_xact_*'s
    counts, which add what planning reads: the ends of the ledger's indexes, through the rolled-back rows of earlier
    tests (M3b-1 follow-up: 9,694 postings for 60 lines)."""
    reads: dict[str, int] = {}
    conn.execute("reset role")
    with explained(conn) as plans:
        conn.execute("set local role postgres")
        yield reads
        conn.execute("reset role")
    conn.execute("set local role postgres")
    assert plans, "auto_explain logged nothing"
    reads.update({t: n for t, n in rows_read(plans, WATCHED).items() if n})


def _measure(
    conn: psycopg.Connection[Any], sql: str, params: tuple[Any, ...] = ()
) -> dict[str, int]:
    with _reads(conn) as reads:
        conn.execute(sql, params)
    return reads


_REGIMES = {
    "commercial_b2b": ("b2b_invoice", "b2b_invoice.commercial_b2b"),
    "professional_credit": ("professional_loan", "professional_loan.professional_credit"),
}


def _temp_reads(conn: psycopg.Connection[Any], table: str) -> int:
    """Rows a working table of this transaction gave (sequential tuples plus index entries returned): its scans."""
    return int(
        one(
            conn,
            """select coalesce(pg_stat_get_xact_tuples_returned(%s::regclass), 0)
                      + coalesce((select sum(pg_stat_get_xact_tuples_returned(i.indexrelid))
                                  from pg_index i where i.indrelid = %s::regclass), 0)""",
            (f"pg_temp.{table}", f"pg_temp.{table}"),
        )
    )


def _world(
    conn: psycopg.Connection[Any],
    files: int,
    regime: str = "commercial_b2b",
    batch: bool = False,
) -> dict[str, Any]:
    """A servicer, a client, `files` files of the regime (B2B by default) of one item each with a principal opening,
    the pack; the accrual entries of a first set begun (pg_temp._lps_entry, lines to add). `batch`: the files are
    those of a committed batch, written with it (an update would leave two versions of each, both returned by every
    read by key)."""
    claim_type, pack = _REGIMES[regime]
    org, client, portfolio = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    conn.execute(
        "insert into public.organization (id, kind, legal_name) values (%s, 'servicer', 'S')",
        (org,),
    )
    conn.execute(
        "insert into public.organization (id, kind, servicer_organization_id, legal_name) values (%s, 'creditor_client', %s, 'C')",
        (client, org),
    )
    conn.execute(
        "insert into public.portfolio (id, organization_id, client_organization_id, name) values (%s, %s, %s, 'P')",
        (portfolio, org, client),
    )
    conn.execute(
        """insert into private.rule_pack (code, claim_type_code, legal_regime, label_fr)
           values (%s, %s, %s, 'test') on conflict do nothing""",
        (pack, claim_type, regime),
    )
    conn.execute(
        """insert into private.rule_pack_version (id, pack_code, effective_from, revision, schema_version, applies_by,
             content, compute_sha256, document_sha256, source_path, indices, components)
           select gen_random_uuid(), %s, '2010-01-01', 1, 'rule-pack/1', 'accrual_day',
             jsonb_build_object('schema', 'rule-pack/1', 'pack', %s::text, 'effective_from', '2010-01-01', 'revision', 1,
                                'applies_by', 'accrual_day'), repeat('e', 64), repeat('7', 64),
             'worker/rule_packs/' || %s::text || '/2010-01-01.r1.yaml', '{}', '{}'
           where not exists (select 1 from private.rule_pack_version
                             where pack_code = %s and effective_from = '2010-01-01' and revision = 1)""",
        (pack, pack, pack, pack),
    )
    version = one(
        conn,
        """select id from private.rule_pack_version where pack_code = %s
           and effective_from = '2010-01-01' and revision = 1""",
        (pack,),
    )
    boarded = None
    if batch:
        boarded = one(
            conn,
            """insert into public.boarding_batch (organization_id, client_organization_id, portfolio_id, version,
                 status, cut_off_date) values (%s, %s, %s, 1, 'committed', '2026-09-30') returning id""",
            (org, client, portfolio),
        )
    conn.execute(
        """insert into public.account (id, organization_id, client_organization_id, portfolio_id, claim_type_code,
             external_ref, legal_regime, status, boarding_batch_id)
           select md5(%s || g)::uuid, %s, %s, %s, %s, 'R-' || g, %s, 'in_collection', %s
           from generate_series(1, %s) g""",
        (str(portfolio), org, client, portfolio, claim_type, regime, boarded, files),
    )
    conn.execute(
        """insert into public.claim_ownership_period (account_id, owner_organization_id, servicer_organization_id,
             mandate_type, valid_from)
           select a.id, %s, %s, 'mandate_amicable', '2026-09-30' from public.account a where a.portfolio_id = %s""",
        (client, org, portfolio),
    )
    conn.execute(
        """insert into public.claim_item (id, account_id, kind, ref, due_date, original_minor)
           select md5('i' || a.id)::uuid, a.id, 'invoice', 'I', '2026-08-01', 1
           from public.account a where a.portfolio_id = %s""",
        (portfolio,),
    )
    conn.execute(
        """insert into public.document (id, organization_id, client_organization_id, account_id, kind, storage_path,
             sha256, mime_type)
           select md5('d' || a.id)::uuid, %s, %s, a.id, 'evidence', 'test/r-' || a.id, repeat('a', 64), 'application/pdf'
           from public.account a where a.portfolio_id = %s""",
        (org, client, portfolio),
    )
    # the openings, one set
    conn.execute("select private.ledger_post_set_begin()")
    conn.execute(
        """insert into pg_temp._lps_entry (entry_no, organization_id, entry_type, effective_date, idempotency_key,
             account_id, source_type, source_id, engine_version, inputs_hash, rule_pack_version_id)
           select row_number() over (order by a.id)::integer, %s, 'accrual', '2026-10-01', 'rd-acc-' || a.id, a.id,
                  'engine', 'rule:penalties', 'engine-1', repeat('a', 64), %s
           from public.account a where a.portfolio_id = %s""",
        (org, version, portfolio),
    )
    return {
        "org": org,
        "client": client,
        "portfolio": portfolio,
        "version": version,
        "files": files,
        "batch": boarded,
    }


def _lines_for(conn: psycopg.Connection[Any], component: str, amount: int) -> None:
    """Lines of every entry of pg_temp._lps_entry: 1100 on the file's item, mirrored on 3100."""
    conn.execute(
        """insert into pg_temp._lps_line (entry_no, line_no, book, amount_minor, currency, claim_item_id, component)
           select e.entry_no, 1, 'debtor_receivable', %s, 'EUR', md5('i' || e.account_id)::uuid, %s
           from pg_temp._lps_entry e
           union all
           select e.entry_no, 2, 'owner_claim', -%s, 'EUR', null, %s from pg_temp._lps_entry e""",
        (amount, component, amount, component),
    )


def _plant(conn: psycopg.Connection[Any]) -> None:
    """Other servicers' facts on two files, the key's n_distinct 2, analysed: a probe by file looks like half the
    table to the planner."""
    org = one(
        conn,
        "insert into public.organization (kind, legal_name) values ('servicer', 'X') returning id",
    )
    client = one(
        conn,
        "insert into public.organization (kind, servicer_organization_id, legal_name) values ('creditor_client', %s, 'Y') returning id",
        (org,),
    )
    portfolio = one(
        conn,
        "insert into public.portfolio (organization_id, client_organization_id, name) values (%s, %s, 'Z') returning id",
        (org, client),
    )
    acc = [
        one(
            conn,
            """insert into public.account (organization_id, client_organization_id, portfolio_id, claim_type_code,
                 external_ref, legal_regime, status)
               values (%s, %s, %s, 'b2b_invoice', %s, 'commercial_b2b', 'in_collection') returning id""",
            (org, client, portfolio, f"X{k}"),
        )
        for k in range(2)
    ]
    doc = one(
        conn,
        """insert into public.document (organization_id, client_organization_id, kind, storage_path, sha256, mime_type)
           values (%s, %s, 'evidence', %s, repeat('b', 64), 'application/pdf') returning id""",
        (org, client, f"test/plant-{uuid.uuid4()}"),
    )
    tables = (
        "public.account_event",
        "public.account_hold",
        "public.enforceable_title",
        "public.contract_terms",
    )
    modes: list[tuple[str, str, str]] = []
    for table in tables:
        for tg, mode in conn.execute(
            "select tgname, tgenabled from pg_trigger where tgrelid = %s::regclass and not tgisinternal",
            (table,),
        ).fetchall():
            modes.append((table, tg, mode))
            conn.execute(f'alter table {table} disable trigger "{tg}"')
    conn.execute(
        f"""insert into public.account_event (organization_id, client_organization_id, portfolio_id, account_id, kind,
              event_date, details, evidence_document_id, source, reason)
            select %s, %s, %s, (%s::uuid[])[1 + g %% 2], 'collective_proceeding_opened', '2020-01-01',
                   '{{"kind": "sauvegarde"}}', %s, 'ops', 'plant'
            from generate_series(1, {PLANTED}) g""",
        (org, client, portfolio, acc, doc),
    )
    conn.execute(
        f"""insert into public.account_hold (organization_id, client_organization_id, portfolio_id, account_id, kind,
              scope, reason, ended_at, end_reason, started_at)
            select %s, %s, %s, (%s::uuid[])[1 + g %% 2], 'dispute', array['outbound'], 'plant', now(), 'plant',
                   now() - interval '1 day'
            from generate_series(1, {PLANTED}) g""",
        (org, client, portfolio, acc),
    )
    conn.execute(
        f"""insert into public.enforceable_title (organization_id, client_organization_id, portfolio_id, account_id,
              kind, decision_date, enforceable_on, basis, evidence_document_id)
            select %s, %s, %s, (%s::uuid[])[1 + g %% 2], 'judgment', '2020-01-01', '2020-01-01', 'plant', %s
            from generate_series(1, {PLANTED}) g""",
        (org, client, portfolio, acc, doc),
    )
    conn.execute(
        f"""insert into public.contract_terms (id, organization_id, client_organization_id, portfolio_id, account_id,
              terms, evidence_document_id, source, reason, supersedes_id)
            select md5('ct' || g)::uuid, %s, %s, %s, (%s::uuid[])[1 + g %% 2],
                   '{{"seller_included": ["b2b_flat_indemnity"]}}', %s, 'ops', 'plant',
                   case when g > 2 then md5('ct' || (g - 2))::uuid end
            from generate_series(1, {PLANTED}) g""",
        (org, client, portfolio, acc, doc),
    )
    for table, tg, mode in modes:
        conn.execute(f'alter table {table} enable {"always " if mode == "A" else ""}trigger "{tg}"')
    for table in tables:
        conn.execute(f"alter table {table} alter column account_id set (n_distinct = 2)")
        conn.execute(f"analyze {table}")


def _bounded(reads: dict[str, int], units: int, per_unit: int, slack: int = 50) -> None:
    over = {t: n for t, n in reads.items() if n > per_unit * units + slack}
    assert not over, f"{units} units, bound {per_unit} per unit + {slack}: {reads}"


def _faults_of(conn: psycopg.Connection[Any], key_like: str) -> dict[str, int]:
    """The engine pass alone (private.ledger_engine_faults) over the receivable lines of the entries posted under
    `key_like`, measured: what the posting guard runs for them."""
    conn.execute("drop table if exists pg_temp._lg10_line")
    conn.execute(
        """create temp table _lg10_line on commit drop as
           select p.entry_id, p.line_no, p.amount_minor, p.ledger_account_id
           from public.ledger_entry e join public.ledger_posting p on p.entry_id = e.id
           where e.idempotency_key like %s""",
        (key_like,),
    )
    with _reads(conn) as reads:
        assert one(conn, "select private.ledger_engine_faults()") is None
    return reads


def test_the_engine_guard_reads_per_line_whatever_the_statistics() -> None:
    with _rolled_back() as conn:
        _plant(conn)
        w = _world(conn, 60)
        _lines_for(conn, "late_penalty", 1000)
        conn.execute("select count(*) from private.ledger_post_set()")
        accruals = _faults_of(conn, "rd-acc-%")
        print("\naccruals (engine pass):", accruals)
        _bounded(
            accruals, 120, 4
        )  # 120 lines (1100 and 3100), each table probed at most twice per line
        # the working table: one pass per rule over the 60 receivable lines, never one per line
        _bounded({"_lg10_x": _temp_reads(conn, "_lg10_x")}, 60, 20)
        # €40 charges: the pass also reads the item's due date, the openings, the dispute holds, the seller's terms and
        # the item's earlier €40 — each by its file's or its ledger account's key
        conn.execute("select private.ledger_post_set_begin()")
        conn.execute(
            """insert into pg_temp._lps_entry (entry_no, organization_id, entry_type, effective_date, idempotency_key,
                 account_id, source_type, source_id, engine_version, inputs_hash, rule_pack_version_id)
               select row_number() over (order by a.id)::integer, %s, 'charge', '2026-10-02', 'rd-b40-' || a.id, a.id,
                      'engine', 'rule:flat_indemnity', 'engine-1', repeat('a', 64), %s
               from public.account a where a.portfolio_id = %s""",
            (w["org"], w["version"], w["portfolio"]),
        )
        _lines_for(conn, "b2b_flat_indemnity", 4000)
        conn.execute("select count(*) from private.ledger_post_set()")
        charges = _faults_of(conn, "rd-b40-%")
        print("charges (engine pass):", charges)
        _bounded(charges, 120, 6)
        # costs: the file's titles twice (enforceable on the date; the act is not one's evidence) and the act, by key
        conn.execute(
            """insert into public.enforceable_title (account_id, kind, decision_date, enforceable_on, basis,
                 evidence_document_id)
               select a.id, 'judgment', '2026-10-01', '2026-10-01', 'test', md5('d' || a.id)::uuid
               from public.account a where a.portfolio_id = %s""",
            (w["portfolio"],),
        )
        conn.execute(
            """insert into public.document (id, organization_id, client_organization_id, account_id, kind,
                 storage_path, sha256, mime_type)
               select md5('act' || a.id)::uuid, %s, %s, a.id, 'evidence', 'test/act-' || a.id, repeat('a', 64),
                      'application/pdf'
               from public.account a where a.portfolio_id = %s""",
            (w["org"], w["client"], w["portfolio"]),
        )
        conn.execute("select private.ledger_post_set_begin()")
        conn.execute(
            """insert into pg_temp._lps_entry (entry_no, organization_id, entry_type, effective_date, idempotency_key,
                 account_id, source_type, source_id, engine_version, inputs_hash, rule_pack_version_id)
               select row_number() over (order by a.id)::integer, %s, 'charge', '2026-10-03', 'rd-cost-' || a.id,
                      a.id, 'engine', md5('act' || a.id)::uuid::text, 'engine-1', repeat('a', 64), %s
               from public.account a where a.portfolio_id = %s""",
            (w["org"], w["version"], w["portfolio"]),
        )
        _lines_for(conn, "enforcement_cost", 5000)
        conn.execute("select count(*) from private.ledger_post_set()")
        costs = _faults_of(conn, "rd-cost-%")
        print("costs (engine pass):", costs)
        _bounded(costs, 120, 6)


def test_the_capitalisation_guard_reads_per_line() -> None:
    """200 capitalisations in one set: each credited receivable's balance by its key (private.receivable_low), the
    item's Σ1100 once for all lines (a window), the legal-date block by the file's key."""
    with _rolled_back() as conn:
        _plant(conn)
        w = _world(conn, 200, "professional_credit")
        _lines_for(conn, "contractual_interest", 1000)
        conn.execute("select count(*) from private.ledger_post_set()")
        conn.execute(
            "alter table public.ledger_posting alter column ledger_account_id set (n_distinct = 2)"
        )
        conn.execute("analyze public.ledger_posting")
        conn.execute("analyze public.ledger_account")
        conn.execute("select private.ledger_post_set_begin()")
        conn.execute(
            """insert into pg_temp._lps_entry (entry_no, organization_id, entry_type, effective_date, idempotency_key,
                 account_id, source_type, source_id, engine_version, inputs_hash, rule_pack_version_id)
               select row_number() over (order by a.id)::integer, %s, 'capitalisation', '2026-10-10',
                      'rd-cap-' || a.id, a.id, 'engine', 'rule:capitalisation', 'engine-1', repeat('a', 64), %s
               from public.account a where a.portfolio_id = %s""",
            (w["org"], w["version"], w["portfolio"]),
        )
        conn.execute(
            """insert into pg_temp._lps_line (entry_no, line_no, book, amount_minor, currency, claim_item_id, component)
               select e.entry_no, l.n, l.book, l.amount, 'EUR',
                      case when l.book = 'debtor_receivable' then md5('i' || e.account_id)::uuid end, l.component
               from pg_temp._lps_entry e
               cross join (values (1, 'debtor_receivable', 1000, 'capitalised_interest'),
                                  (2, 'debtor_receivable', -1000, 'contractual_interest'),
                                  (3, 'owner_claim', -1000, 'capitalised_interest'),
                                  (4, 'owner_claim', 1000, 'contractual_interest')) l (n, book, amount, component)"""
        )
        conn.execute("select count(*) from private.ledger_post_set()")
        caps = _faults_of(conn, "rd-cap-%")
        print("\ncapitalisations (engine pass):", caps)
        _bounded(caps, 400, 6)  # 400 receivable lines (the 3100 lines are not the pass's)
        scans = _temp_reads(conn, "_lg10_x")
        print("capitalisations (_lg10_x):", scans)
        _bounded({"_lg10_x": scans}, 400, 20)


def test_reversal_rows_read_their_entries_by_key() -> None:
    """2,000 reversal rows (a restatement chunk's order): each reversed entry and its lines by key, and the request's
    rows checked against each other once (an entry named twice found by one grouping, not a scan per row)."""
    with _rolled_back() as conn:
        w = _world(conn, 2000)
        _lines_for(conn, "late_penalty", 1000)
        conn.execute("select count(*) from private.ledger_post_set()")
        conn.execute("alter table public.ledger_posting alter column entry_id set (n_distinct = 2)")
        conn.execute("analyze public.ledger_posting")
        conn.execute("analyze public.ledger_entry")
        conn.execute("select private.ledger_post_set_begin()")
        conn.execute(
            """insert into pg_temp._lps_entry (entry_no, organization_id, entry_type, effective_date, idempotency_key,
                 reverses_entry_id, reason)
               select row_number() over (order by e.id)::integer, %s, 'reversal', '2026-10-03', 'rd-rev-' || e.id,
                      e.id, 'recalcul'
               from public.ledger_entry e where e.idempotency_key like 'rd-acc-%%' and e.organization_id = %s""",
            (w["org"], w["org"]),
        )
        before = _temp_reads(conn, "_lps_entry")
        reversals = _measure(conn, "select private.ledger_post_set_reversals()")
        print("\nreversals (expansion):", reversals)
        # each reversed entry once by its key, its two lines twice, their two ledger accounts once
        _bounded(reversals, 2000, 4)
        rows = _temp_reads(conn, "_lps_entry") - before
        print("reversals (_lps_entry):", rows)
        _bounded({"_lps_entry": rows}, 2000, 8)
        assert one(conn, "select count(*) from pg_temp._lps_line") == 4000
        assert one(conn, "select count(*) from pg_temp._lps_rev_acct") == 4000


def test_the_allocation_lines_check_reads_per_line() -> None:
    """60 lines on a servicer of 600 files, the ledger's two tables analysed here: the reads do not depend on what
    autovacuum last saw of them. It could have seen no row: with no page either, Postgres reads 60 files' few pages
    whole, as it should (3,660 accounts and 7,200 postings for 60 lines); with the pages of rolled-back tests, it
    expects one row by any index and reads one that does not start from the item: every receivable account, then every
    posting, once per line, at any size (36,000 accounts and 72,000 postings with 600 files). A ledger in use is
    neither."""
    with _rolled_back() as conn:
        w = _world(conn, 600)
        _lines_for(conn, "late_penalty", 1000)
        conn.execute("select count(*) from private.ledger_post_set()")
        for table in ("public.claim_item", "public.claim_ownership_period"):
            conn.execute(f"alter table {table} alter column account_id set (n_distinct = 2)")
            conn.execute(f"analyze {table}")
        conn.execute("analyze public.ledger_account")
        conn.execute("analyze public.ledger_posting")
        conn.execute(
            """create temp table _cal_line on commit drop as
               select a.id::text as ref, row_number() over (order by a.id) as ord, a.id as account_id,
                      date '2026-10-05' as effective_date, 'EUR'::char(3) as currency,
                      md5('i' || a.id)::uuid as claim_item_id, 'late_penalty'::text as component, 500::bigint as amount_minor
               from public.account a where a.portfolio_id = %s order by a.id limit 60""",
            (w["portfolio"],),
        )
        assert one(conn, "select count(*) from pg_temp._cal_line") == 60
        reads = _measure(conn, "select private.check_allocation_lines()")
        print("\ncheck_allocation_lines:", reads)
        _bounded(reads, 60, 12)


def test_the_legal_date_refresh_reads_per_hold() -> None:
    with _rolled_back() as conn:
        _plant(conn)
        w = _world(conn, 60)
        reads = _measure(
            conn,
            """insert into public.account_hold (organization_id, client_organization_id, portfolio_id, account_id,
                 kind, scope, evidence_document_id, reason)
               select %s, %s, %s, a.id, 'surendettement', array['outbound'], md5('d' || a.id)::uuid, 'legacy'
               from public.account a where a.portfolio_id = %s""",
            (w["org"], w["client"], w["portfolio"], w["portfolio"]),
        )
        print("\nholds:", reads)
        _bounded(reads, 60, 8)
        assert (
            one(
                conn,
                "select count(*) from private.engine_state s join public.account a on a.id = s.account_id where a.portfolio_id = %s and s.status = 'blocked'",
                (w["portfolio"],),
            )
            == 60
        )


def test_tape_facts_are_read_per_staged_fact() -> None:
    """Notices, accelerations naming them and rates, under planted statistics (other servicers' ops notices on two
    files): the acceleration names its row's notice by the id it was written with, never by a read of the batch's."""
    with _rolled_back() as conn:
        _plant(conn)
        w = _world(conn, 60, batch=True)
        batch = w["batch"]
        # other batches' staged rows, analysed: the batch's facts look like half the staging table
        other = one(
            conn,
            """insert into public.boarding_batch (organization_id, client_organization_id, portfolio_id, version,
                 status, cut_off_date) values (%s, %s, %s, 2, 'staged', '2026-09-30') returning id""",
            (w["org"], w["client"], w["portfolio"]),
        )
        conn.execute(
            f"""insert into private.boarding_staging (batch_id, entity, key, data)
                select %s, 'account_fact', 'K' || g, '{{"external_ref": "Z"}}' from generate_series(1, {PLANTED}) g""",
            (other,),
        )
        conn.execute(
            """insert into private.boarding_staging (batch_id, entity, key, data)
               select %s, 'account_fact', a.external_ref,
                      jsonb_build_object('external_ref', a.external_ref, 'source_row', 1,
                                         'formal_notice_sent_on', '2026-03-02', 'formal_notice_received_on', '2026-03-05',
                                         'acceleration_on', '2026-04-02', 'contract_rate_percent', '8.5')
               from public.account a where a.portfolio_id = %s""",
            (batch, w["portfolio"]),
        )
        conn.execute("analyze private.boarding_staging")
        reads = _measure(conn, "select private.board_tape_facts(%s)", (batch,))
        print("\ntape facts:", reads)
        # per file, its three facts' inserts each read it by key twice; the batch's files once, by the batch's index,
        # the portfolio's or both (as the planner likes: 60 or 120 entries)
        _bounded(reads, 60, 8)
        assert (
            one(
                conn,
                "select count(*) from public.account_event where boarding_batch_id = %s",
                (batch,),
            )
            == 120
        )
        assert (
            one(
                conn,
                """select count(*) from public.account_event a join public.account_event n
                     on n.id = (a.details ->> 'notice_event_id')::uuid
                   where a.boarding_batch_id = %s and a.kind = 'acceleration' and n.kind = 'formal_notice'
                     and n.account_id = a.account_id and n.event_date = '2026-03-05'""",
                (batch,),
            )
            == 60
        )
