# ruff: noqa: E501 - SQL fixtures read better unwrapped
"""M2c-7f-2, CI round 2 of PR #53 (needs `make up`; ADR-0014 « M2c-7f-2 — CI round 2 (PR #53) », migration
20261203090000_close_out_fixes.sql): the approval's reads the close-out file's claw-back run (§8.3 row 5) found, held
in the db job.

The documents' closing credit check. private.issue_commission_documents ends by checking that what its credit notes
credit never exceeds what each invoice charged each key: its documents joined to their allocations, each allocation's
charge in a lateral. With commission_invoice_charge analysed while empty, the planner pulled the lateral up into the
join: the charge's key became a join filter over commission_invoice_charge_key_idx read with no condition — once as
the outer side (every charge of the table: the table has no servicer column), or, with the allocations analysed while
empty too, once per allocation (the claw-back run's 2,275 allocations x 549,935 charges at 50k: cancelled after
minutes). The fix fences each step (the documents, each one's allocations and corrections by its key, each one's
charge and invoice by their primary keys, the key's and the invoice's credited sums by their indexes).

- `test_a_credit_notes_check_reads_its_own_allocations_by_key_whatever_the_statistics`: a manual credit note
  (public.issue_credit_note, the real path) on a booked run's invoice of FILES files, beside PLANTED charges and
  allocations of two other clients (test_close_out_fixes_reads_integration's plant), the four commission tables'
  statistics planted (analysed while empty, forgotten, or the house plant: analysed with their keys' n_distinct
  pinned at 2), custom and generic plans: the command reads at most PER_ALLOCATION rows per allocation of each
  table plus SLACK. On the earlier body, under « analysed while empty »: every planted charge.
  (M3b-3, stacked) Beside NOTES credit notes of other servicers too: the key state's guard
  (private.remittance_key_state_insert_guard) read every servicer's under « analysed while empty », by the partial
  index of the credit notes that its read by `kind` too allowed (seen on a database several runs had used).
- `test_a_credit_note_over_several_invoices_reads_each_of_its_allocations_three_times` (M3b-3, stacked): a note over
  the house plant's six invoices, the same statistics and plans; the check read all its allocations again for each
  invoice (found by the volume file's row 5, whose bound only some of the planner's choices kept).

The approval's set-off check. private.plan_sets_off_barred (the approval's re-check, private.run_set_off_changed)
asked private.document_nettable for each settle: per document, the client's bar (private.client_set_off_barred) and,
through private.document_before_opening, the client's opening (private.client_opening_date) — the same for every
document of the client. The claw-back run's 1,000 advance settles took 300 ms of a 6.7 s approval for that. The fix
reads each document's kind and client by its key, the bars and openings once per client and kind.

- `test_the_set_off_check_reads_the_clients_bars_once_whatever_its_advances`: a client with ADVANCES advances, their
  settles: the client-level helpers called a bounded number of times (track_functions: deterministic), the rows read
  a few per advance. On the earlier body: 2 x ADVANCES + 3 calls. (CI round 4 of PR #53) Every table it reads within
  its own bound (reads_helpers: rows or a tiny table's scans, index entries, scans; SET_OFF_READS per advance, SLACK
  for the call), beside PLANTED invoices and charges of two other clients: an index-only read of a whole index (m14,
  until now seen only by the volume job on main) fails it at PR time.
- `test_the_set_off_check_is_the_same_as_before`: the earlier body and this one side by side (rolled back), for
  clients with no event, a liquidation, a proceeding opened before or after their documents, one in the future; the
  documents an invoice, a credit note, an advance (born before or after the opening) or none; settles of each kind,
  amount and spelling, alone and together.
  (CI round 3 of PR #53) Both set-off tests plant their advances' entries themselves (they took the stack's earliest
  entries, so needed 200 left by other files: alone on a fresh reset they failed).

The waiver guard (CI round 3 of PR #53). private.commission_waiver_insert_guard's « charging the key » (round 2's keyed
probe) was held by no test: its « or false » mutant passed them all.

- `test_the_waiver_guard_refuses_a_key_its_invoice_does_not_charge`: a manual credit note took 100 back on two keys of
  an invoice's file, one the invoice charges and one it does not; a waiver of 100 is let in on the first and refused
  on the second, every other condition of the guard the same.
"""

from __future__ import annotations

import json
import math
import re
import uuid
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import psycopg
import pytest
from allocation_helpers import File, Item, create_file, credit, statement
from explain_helpers import ADMIN
from integration_helpers import DB, one, storage
from reads_helpers import TableReads, table_reads
from remittance_helpers import (
    add_admin,
    approve,
    book_payout,
    drain,
    paris_today,
    recent_business_day,
    remittance_tenant,
    request_run,
    run_row,
)
from test_close_out_fixes_reads_integration import PLANTED, _always_triggers, _plant_charges

pytestmark = pytest.mark.integration

MIGRATIONS = Path(__file__).resolve().parents[2] / "supabase" / "migrations"
THIS = "20261203090000_close_out_fixes.sql"
STACKED = "20261211090500_clock_day_and_keyed_reads.sql"  # (M3b-3) the check's last form
FILES = 40  # the invoice's files: one charge each, one allocation each in the credit note
PER_ALLOCATION = (
    6  # rows read per allocation from each commission table (its row, its charge, the key's sums)
)
SLACK = 60
NOTES = 2_000  # other servicers' credit notes (M3b-3, stacked: migration 20261211090500)
COMMISSION = (
    "public.commission_invoice_charge",
    "public.commission_credit_alloc",
    "public.commission_credit_correction",
    "public.commission_invoice",
)
ADVANCES = 200
CLIENT_CALLS = 6  # the client-level helpers' calls in one set-off check, whatever its documents
CLIENT_HELPERS = ("client_set_off_barred", "client_opening_date")
PER_ADVANCE = 6  # rows read per advance settle (its advance, its invoice probe)
# (CI round 4 of PR #53) every table the set-off check reads: (its work, its scans) per advance settle, SLACK beside —
# each document probed by its key, once (measured: 200 advances, 200 rows in 200 probes; their invoice probes 200, no
# row; the client's events 5 probes); a table not named, SLACK
SET_OFF_READS: dict[str, tuple[float, float]] = {
    "public.client_advance": (1.25, 1.25),
    "public.commission_invoice": (0.0, 1.25),
}
BORN = date(2026, 6, 1)  # the first planted advance's birth (its entry's effective date)


def _rows(reads: dict[str, TableReads], tables: tuple[str, ...]) -> dict[str, int]:
    """The reads of each table (reads_helpers.table_reads): its heap rows or its indexes' entries, the larger (CI
    round 3 of PR #53: its sequential reads and its indexes' entries until then, at most as many); a tiny table's
    scans (TableReads.tiny: read whole for the few rows earlier files left in it)."""
    return {t: (r.scans if r.tiny else r.read) if (r := reads.get(t)) else 0 for t in tables}


def _as(conn: psycopg.Connection[Any], user: str) -> None:
    claims = json.dumps({"sub": user, "role": "authenticated", "aal": "aal2"})
    conn.execute("select set_config('request.jwt.claims', %s, true)", (claims,))
    conn.execute("set local role authenticated")
    conn.execute("set local statement_timeout = '8s'")


def _analysed_while_empty(conn: psycopg.Connection[Any], tables: tuple[str, ...]) -> None:
    """(in the test's transaction) each table and its indexes as an analyse of the empty table leaves them, one page:
    no column statistics, no row."""
    for t in tables:
        conn.execute("delete from pg_statistic where starelid = %s::regclass", (t,))
        conn.execute(
            """update pg_class set reltuples = 0, relpages = 1
               where oid = %s::regclass or oid in (select indexrelid from pg_index where indrelid = %s::regclass)""",
            (t, t),
        )


# -- the documents' closing credit check -------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def invoiced() -> dict[str, Any]:
    """A client's run of FILES collections approved and booked: its invoice charges each file once."""
    tenant = remittance_tenant()
    tenant["admin"] = add_admin(tenant)
    files = [
        create_file(
            tenant,
            File(
                f"F-{uuid.uuid4().hex[:8]}",
                "b2b",
                "Débiteur SARL",
                [Item("INV-1", {"principal": 500_000}, date(2026, 9, 1))],
            ),
        )
        for _ in range(FILES)
    ]
    statement(
        tenant, storage(), [credit(100_000 + n, rf=f.rf) for n, f in enumerate(files)], f"CK{uuid.uuid4().hex[:5]}",
        recent_business_day(6),
    )  # fmt: skip
    run = request_run(tenant)
    approve(tenant, run)
    drain()
    assert run_row(run)["status"] == "approved", run_row(run)["last_failure"]
    book_payout(run)
    with psycopg.connect(DB) as conn:
        invoice, ht, charges = conn.execute(
            """select i.id::text, i.ht_minor, (select count(*) from public.commission_invoice_charge c
                                               where c.invoice_id = i.id)
               from public.commission_invoice i where i.run_id = %s and i.kind = 'invoice'""",
            (run,),
        ).fetchone() or (None, 0, 0)
    assert charges == FILES, charges
    return {"tenant": tenant, "invoice": invoice, "ht": int(ht)}


def _plant_credit_notes(conn: psycopg.Connection[Any]) -> None:
    """(planted as _plant_charges, before it) NOTES credit notes of other servicers."""
    conn.execute("set local session_replication_role = replica")
    guards = ("commission_invoice_guard", "commission_invoice_append_only")
    for trig in guards:
        conn.execute(f"alter table public.commission_invoice disable trigger {trig}")
    conn.execute(
        """insert into public.commission_invoice (id, organization_id, client_organization_id, mandate_id, kind, series,
             year, seq, number, issue_date, currency, ht_minor, vat_minor, ttc_minor, settlement, due_date, reason,
             payload, payload_sha256, ledger_entry_id)
           select gen_random_uuid(), gen_random_uuid(), gen_random_uuid(), gen_random_uuid(), 'credit_note', 'ZX', 2026, g,
                  'ZX-2026-' || lpad(g::text, 6, '0'), date '2026-01-01', 'EUR', -100, -20, -120, 'due', date '2026-02-01',
                  'manual', '{}', repeat('0', 64), gen_random_uuid()
           from generate_series(1, %s) g""",
        (NOTES,),
    )
    for trig in guards:
        conn.execute(f"alter table public.commission_invoice enable always trigger {trig}")
    conn.execute("set local session_replication_role = origin")


@pytest.mark.parametrize("plans", ["custom", "generic"])
@pytest.mark.parametrize("statistics", ["analysed while empty", "forgotten", "the house plant"])
def test_a_credit_notes_check_reads_its_own_allocations_by_key_whatever_the_statistics(
    invoiced: dict[str, Any], statistics: str, plans: str
) -> None:
    """A manual credit note of half the invoice's HT, spread over its FILES keys, beside PLANTED charges and
    allocations of two other clients: the command (its spread, the documents' issue, their closing check) reads a few
    rows per allocation of each commission table, never the planted ones."""
    tenant = invoiced["tenant"]
    half = invoiced["ht"] // 2
    with psycopg.connect(ADMIN) as conn, conn.transaction(force_rollback=True):
        _plant_credit_notes(conn)
        _plant_charges(conn, "forgotten" if statistics == "forgotten" else "planted")
        if statistics == "analysed while empty":
            _analysed_while_empty(conn, COMMISSION)
        if plans == "generic":
            conn.execute("set local plan_cache_mode = force_generic_plan")
        with table_reads(conn) as every:
            _as(conn, tenant["admin"])
            out = one(
                conn,
                "select public.issue_credit_note(%s, %s, %s, %s, %s, %s, %s)",
                (
                    str(uuid.uuid4()),
                    invoiced["invoice"],
                    f"{half // 100},{half % 100:02d}",
                    "terms_error",
                    "taux négocié non saisi (test de lecture)",
                    str(invoiced["ht"]),
                    None,
                ),
            )
            conn.execute("reset role")
        reads = _rows(every, COMMISSION)
        allocations = int(
            one(
                conn,
                """select count(*) from public.commission_credit_alloc a
                   join public.commission_invoice n on n.id = a.credit_note_id
                   where a.original_invoice_id = %s and n.kind = 'credit_note'""",
                (invoiced["invoice"],),
            )
        )
    print(
        f"\nthe credit note on {FILES} files beside {PLANTED} planted charges ({statistics}, {plans} plans):"
        f" {allocations} allocations, rows read {reads}"
    )
    assert out["ht"] == str(half), out
    assert allocations == FILES, allocations
    over = {t: n for t, n in reads.items() if n > PER_ALLOCATION * allocations + SLACK}
    assert over == {}, reads


# -- the approval's set-off check --------------------------------------------------------------------------------------


def _plant_documents(
    conn: psycopg.Connection[Any], org: str, client: str, n: int, born: date = BORN
) -> list[str]:
    """(planted, triggers and foreign keys off) n advances of the client, each on an entry of its own planted here (CI
    round 3 of PR #53: not on the entries other files left, so the test passes alone on a fresh reset), the k-th born
    on `born` + k days (an advance's birth is its entry's effective date). Their ids."""
    ids = [str(uuid.uuid4()) for _ in range(n)]
    entries = [str(uuid.uuid4()) for _ in range(n)]
    conn.execute("set local session_replication_role = replica")
    off = _always_triggers(conn, "public.ledger_entry")
    for trig in off:
        conn.execute(f"alter table public.ledger_entry disable trigger {trig}")
    conn.execute(
        """insert into public.ledger_entry (id, organization_id, client_organization_id, entry_type, effective_date,
             line_count, idempotency_key, request_hash, source_type, source_id)
           select x.entry, %s, %s, 'client_advance', %s::date + (x.k - 1)::integer, 2, 'plant:' || x.entry,
                  repeat('0', 64), 'client_advance', x.id::text
           from unnest(%s::uuid[], %s::uuid[]) with ordinality x (id, entry, k)""",
        (org, client, born, ids, entries),
    )
    for trig in off:
        conn.execute(f"alter table public.ledger_entry enable always trigger {trig}")
    for trig in ("client_advance_guard", "client_advance_append_only"):
        conn.execute(f"alter table public.client_advance disable trigger {trig}")
    conn.execute(
        """insert into public.client_advance (id, organization_id, client_organization_id, currency, amount_minor,
             cause, cause_entry_id, entry_id)
           select x.id, %s, %s, 'EUR', 10_000, 'remitted_reversal', gen_random_uuid(), x.entry
           from unnest(%s::uuid[], %s::uuid[]) x (id, entry)""",
        (org, client, ids, entries),
    )
    for trig in ("client_advance_guard", "client_advance_append_only"):
        conn.execute(f"alter table public.client_advance enable always trigger {trig}")
    conn.execute("set local session_replication_role = origin")
    return ids


def _set_off_over(reads: dict[str, TableReads]) -> dict[str, list[tuple[str, int, int]]]:
    """(CI round 4 of PR #53) every table the set-off check read beyond its bound (reads_helpers.TableReads.over: its
    rows, or a tiny table's scans; its index entries; its scans): SET_OFF_READS per advance, SLACK for the call."""
    over = {}
    for table, r in reads.items():
        work, scans = SET_OFF_READS.get(table, (0.0, 0.0))
        found = r.over(math.ceil(work * ADVANCES) + SLACK, math.ceil(scans * ADVANCES) + SLACK)
        if found:
            over[table] = found
    return over


def _calls(conn: psycopg.Connection[Any]) -> dict[str, int]:
    rows = conn.execute(
        """select funcname, sum(calls)::bigint from pg_stat_xact_user_functions
           where schemaname = 'private' group by funcname"""
    ).fetchall()
    return {str(r[0]): int(r[1]) for r in rows}


@pytest.mark.parametrize("plans", ["custom", "generic"])
def test_the_set_off_check_reads_the_clients_bars_once_whatever_its_advances(
    invoiced: dict[str, Any], plans: str
) -> None:
    """The approval's re-check of a run whose plan takes back ADVANCES advances of one client: the client's bar and
    opening read a bounded number of times, each advance a few rows."""
    org, client = str(uuid.uuid4()), str(uuid.uuid4())
    with psycopg.connect(ADMIN) as conn, conn.transaction(force_rollback=True):
        ids = _plant_documents(conn, org, client, ADVANCES)
        settles = [{"kind": "advance", "ref": a, "amount": "10000"} for a in ids]
        # (CI round 4 of PR #53) PLANTED invoices and charges of two other clients beside (the credit-note test's plant,
        # analysed): a read of a whole table or index of theirs is seen whatever the stack holds (m14)
        _plant_charges(conn, "planted")
        if plans == "generic":
            conn.execute("set local plan_cache_mode = force_generic_plan")
        conn.execute("set local track_functions = 'all'")
        before_calls = _calls(conn)
        with table_reads(conn) as every:
            conn.execute("set role postgres")  # the approval's job: the worker's role
            changed = one(
                conn,
                "select private.run_set_off_changed(%s, %s, %s::jsonb, %s)",
                (str(uuid.uuid4()), client, json.dumps(settles), paris_today()),
            )
            conn.execute("reset role")
        calls = {f: n - before_calls.get(f, 0) for f, n in _calls(conn).items()}
        reads = _rows(
            every,
            ("public.client_advance", "public.commission_invoice", "public.client_status_event"),
        )
    client_calls = sum(calls.get(f, 0) for f in CLIENT_HELPERS)
    over = _set_off_over(every)
    print(
        f"\nthe set-off check of {ADVANCES} advances ({plans} plans): calls {calls}, rows read {reads}; every table"
        f" {every}"
    )
    assert changed is False, changed
    assert client_calls <= CLIENT_CALLS, calls
    assert sum(reads.values()) <= PER_ADVANCE * ADVANCES + SLACK, reads
    assert over == {}, over


def _earlier_body() -> str:
    """plan_sets_off_barred as the migrations before this one left it, renamed private.plan_sets_off_barred_before."""
    pat = re.compile(r"^create (or replace )?function private\.plan_sets_off_barred\(", re.M)
    found = None
    for f in sorted(MIGRATIONS.glob("*.sql")):
        if f.name >= THIS:
            break
        text = f.read_text()
        for m in pat.finditer(text):
            found = (text, m.start())
    assert found
    text, start = found
    body = text[start : text.index("\n$$;", start) + len("\n$$;")]
    return pat.sub("create function private.plan_sets_off_barred_before(", body, count=1)


def _plant_events(
    conn: psycopg.Connection[Any], org: str, events: list[tuple[str, str, date]]
) -> None:
    """(planted, triggers and foreign keys off) client_status_event rows (client, kind, effective date)."""
    conn.execute("set local session_replication_role = replica")
    for trig in ("client_status_event_guard", "client_status_event_append_only"):
        conn.execute(f"alter table public.client_status_event disable trigger {trig}")
    for client, kind, day in events:
        conn.execute(
            """insert into public.client_status_event (organization_id, client_organization_id, kind, effective_date,
                 evidence_document_id, recorded_by)
               values (%s, %s, %s, %s, gen_random_uuid(), gen_random_uuid())""",
            (org, client, kind, day),
        )
    for trig in ("client_status_event_guard", "client_status_event_append_only"):
        conn.execute(f"alter table public.client_status_event enable always trigger {trig}")
    conn.execute("set local session_replication_role = origin")


def _plant_invoices(
    conn: psycopg.Connection[Any],
    org: str,
    docs: list[tuple[str, str, str, date]],
    reason: str = "commission",
) -> None:
    """(planted, triggers and foreign keys off) commission_invoice rows (id, client, kind, issue date), no line; their
    reason `reason`."""
    conn.execute("set local session_replication_role = replica")
    for trig in ("commission_invoice_guard", "commission_invoice_append_only"):
        conn.execute(f"alter table public.commission_invoice disable trigger {trig}")
    for i, client, kind, day in docs:
        invoice = kind == "invoice"
        conn.execute(
            """insert into public.commission_invoice (id, organization_id, client_organization_id, mandate_id, kind,
                 series, year, seq, number, issue_date, currency, ht_minor, vat_rate, vat_minor, ttc_minor, vat_book,
                 settlement, due_date, reason, payload, payload_sha256, ledger_entry_id)
               select %s, %s, %s, gen_random_uuid(), %s, 'ZQ', y.y, s.s, 'ZQ-' || y.y || '-' || lpad(s.s::text, 6, '0'),
                      %s, 'EUR', %s, %s, %s, %s, %s, 'netted', null, %s, '{}', repeat('0', 64),
                      gen_random_uuid()
               from (select extract(year from %s::date)::integer y) y
               cross join lateral (select coalesce(max(q.seq), 0) + 1 s from public.commission_invoice q
                                   where q.organization_id = %s and q.series = 'ZQ' and q.year = y.y) s""",
            (i, org, client, kind, day, 100 if invoice else -100, 0.2 if invoice else None,
             20 if invoice else -20, 120 if invoice else -120, "vat_pending" if invoice else None, reason, day,
             org),
        )  # fmt: skip
    for trig in ("commission_invoice_guard", "commission_invoice_append_only"):
        conn.execute(f"alter table public.commission_invoice enable always trigger {trig}")
    conn.execute("set local session_replication_role = origin")


def test_the_set_off_check_is_the_same_as_before(invoiced: dict[str, Any]) -> None:
    """The earlier body and this one give the same answer for every client and settle set below."""
    today = paris_today()
    org = str(uuid.uuid4())
    clients = {
        name: str(uuid.uuid4())
        for name in ("none", "liquidation", "opened", "opened late", "future")
    }
    with psycopg.connect(ADMIN) as conn, conn.transaction(force_rollback=True):
        conn.execute(_earlier_body())
        docs: dict[str, dict[str, str]] = {}
        for name, client in clients.items():
            (adv_a, adv_b) = _plant_documents(conn, org, client, 2)
            born = sorted(
                d
                for (d,) in conn.execute(
                    """select e.effective_date from public.client_advance a join public.ledger_entry e on e.id = a.entry_id
                       where a.id = any(%s::uuid[])""",
                    ([adv_a, adv_b],),
                ).fetchall()
            )
            first: date = born[0]
            inv_early, inv_late, note = str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4())
            _plant_invoices(conn, org, [(inv_early, client, "invoice", first - timedelta(days=30)),
                                        (inv_late, client, "invoice", today),
                                        (note, client, "credit_note", first - timedelta(days=30))])  # fmt: skip
            docs[name] = {
                "adv_a": adv_a,
                "adv_b": adv_b,
                "inv_early": inv_early,
                "inv_late": inv_late,
                "note": note,
            }
            if name == "liquidation":
                _plant_events(conn, org, [(client, "liquidation", today - timedelta(days=3))])
            elif name == "opened":
                _plant_events(
                    conn, org, [(client, "proceeding_opened", first - timedelta(days=10))]
                )
            elif name == "opened late":
                _plant_events(conn, org, [(client, "proceeding_opened", first + timedelta(days=1))])
            elif name == "future":
                _plant_events(conn, org, [(client, "proceeding_opened", today + timedelta(days=5))])
        compared = 0
        for name, client in clients.items():
            d = docs[name]
            one_each: list[list[dict[str, Any]]] = [
                [{"kind": kind, key: d[doc], "amount": amount}]
                for doc in d
                for kind in ("advance", "compensation", "refund")
                for key in ("ref", "document_id")
                for amount in ("500", "0", None)
            ]
            mixes: list[list[dict[str, Any]]] = [
                [{"kind": "advance", "ref": d[doc], "amount": "500"} for doc in d],
                [{"kind": "compensation", "ref": str(uuid.uuid4()), "amount": "500"}],  # a document not found
                [{"kind": "compensation", "ref": f"new:{uuid.uuid4()}", "amount": "500"}],  # the run's own invoice
                [{"kind": "compensation", "amount": "500"}],  # no ref
                [{"kind": "compensation", "ref": f"new:{uuid.uuid4()}", "document_id": d["inv_late"], "amount": "1"}],
                [{"kind": "advance", "ref": d["adv_b"], "amount": "500"},
                 {"kind": "compensation", "ref": d["note"], "amount": "500"},
                 {"kind": "compensation", "ref": f"new:{uuid.uuid4()}", "amount": "500"}],
            ]  # fmt: skip
            for settles in [*one_each, *mixes, []]:
                for on in (today, today - timedelta(days=60)):
                    run = str(uuid.uuid4())
                    old, new = conn.execute(
                        """select private.plan_sets_off_barred_before(%s, %s, %s::jsonb, %s),
                                  private.plan_sets_off_barred(%s, %s, %s::jsonb, %s)""",
                        (
                            run,
                            client,
                            json.dumps(settles),
                            on,
                            run,
                            client,
                            json.dumps(settles),
                            on,
                        ),
                    ).fetchone() or (None, None)
                    assert old == new, (name, on, settles, old, new)
                    compared += 1
            # a plan that is not an array, and none
            for plan in ("{}", "null"):
                old, new = conn.execute(
                    """select private.plan_sets_off_barred_before(gen_random_uuid(), %s, %s::jsonb, %s),
                              private.plan_sets_off_barred(gen_random_uuid(), %s, %s::jsonb, %s)""",
                    (client, plan, today, client, plan, today),
                ).fetchone() or (None, None)
                assert old == new, (name, plan, old, new)
        barred = {
            name: one(
                conn,
                "select private.plan_sets_off_barred(gen_random_uuid(), %s, %s::jsonb, %s)",
                (
                    client,
                    json.dumps([{"kind": "advance", "ref": docs[name]["adv_a"], "amount": "500"}]),
                    today,
                ),
            )
            for name, client in clients.items()
        }
    print(
        f"\nthe set-off check, earlier and new bodies: {compared} cases the same; an advance taken back: {barred}"
    )
    assert barred == {
        "none": False,
        "liquidation": True,
        "opened": True,
        "opened late": True,
        "future": False,
    }, barred


def _credit_check(migration: str, before: bool) -> str:
    """issue_commission_documents' closing credit check (the condition of its « more credited » refusal), as
    `migration` defines it (before=False) or as the latest migration before it left it (before=True)."""
    pat = re.compile(r"^create or replace function private\.issue_commission_documents\(", re.M)
    found = None
    for f in sorted(MIGRATIONS.glob("*.sql")):
        if (f.name >= migration) if before else (f.name != migration):
            if before:
                break
            continue
        text = f.read_text()
        for m in pat.finditer(text):
            found = (text, m.start())
    assert found
    text, start = found
    body = text[start : text.index("\n$$;", start)]
    end = body.index(
        " then\n    raise exception 'commission credit note: more credited than the invoice charged'"
    )
    begin = body.rindex("\n  if exists", 0, end) + len("\n  if ")
    return body[begin:end]


def _deployed_credit_check(conn: psycopg.Connection[Any]) -> str:
    """The same condition, of the function the database runs."""
    body = str(
        one(
            conn,
            "select prosrc from pg_proc where oid = 'private.issue_commission_documents'::regproc",
        )
    )
    end = body.index(
        " then\n    raise exception 'commission credit note: more credited than the invoice charged'"
    )
    return body[body.rindex("\n  if exists", 0, end) + len("\n  if ") : end]


@pytest.mark.parametrize("plans", ["custom", "generic"])
@pytest.mark.parametrize("statistics", ["analysed while empty", "forgotten", "the house plant"])
def test_a_credit_note_over_several_invoices_reads_each_of_its_allocations_three_times(
    statistics: str, plans: str
) -> None:
    """(M3b-3, stacked; migration 20261211090500) A credit note over the six invoices of the house plant's client, an
    allocation per file on each: the closing check reads each allocation three times — the note's, its key's credited
    sum, its invoice's —, whatever the number of invoices. It read all the note's allocations again for each of them
    when the planner took them by the note's key (11,480 rows for 2,296 allocations over three invoices, the claw-back
    run's own at volume: test_close_out_scale_integration's row 5)."""
    with psycopg.connect(ADMIN) as conn, conn.transaction(force_rollback=True):
        _client, files, invoices = _plant_charges(
            conn, "forgotten" if statistics == "forgotten" else "planted"
        )
        note, n = str(uuid.uuid4()), len(files) * len(invoices)
        conn.execute("set local session_replication_role = replica")
        guard = "trigger commission_credit_alloc_insert_guard"
        conn.execute(f"alter table public.commission_credit_alloc disable {guard}")
        conn.execute(
            """insert into public.commission_credit_alloc (credit_note_id, line_no, original_invoice_id, account_id,
                 tier_key, ht_minor)
               select %s, row_number() over (), i, f, 'tout', -1 from unnest(%s::uuid[]) i, unnest(%s::uuid[]) f""",
            (note, invoices, files),
        )
        conn.execute(
            """insert into public.commission_credit_correction (credit_note_id, original_invoice_id, vat_rate, ht_minor,
                 vat_minor, vat_pending_minor, vat_collected_minor, applied_minor, excess_minor)
               select %s, i, 0.2, -%s, 0, 0, 0, %s, 0 from unnest(%s::uuid[]) i""",
            (note, len(files), len(files), invoices),
        )
        conn.execute(f"alter table public.commission_credit_alloc enable always {guard}")
        conn.execute("set local session_replication_role = origin")
        if statistics == "analysed while empty":
            _analysed_while_empty(conn, COMMISSION)
        if plans == "generic":
            conn.execute("set local plan_cache_mode = force_generic_plan")
        conn.execute("create temp table _docs (id uuid) on commit drop")
        conn.execute("insert into pg_temp._docs (id) values (%s)", (note,))
        check = _deployed_credit_check(conn)
        with table_reads(conn) as every:
            refused = one(conn, f"select {check}", ())
        reads = _rows(every, COMMISSION)
    print(f"\n{n} allocations over {len(invoices)} invoices ({statistics}, {plans}): {reads}")
    assert refused is False
    assert reads["public.commission_credit_alloc"] <= 3 * n + SLACK, reads


@pytest.mark.parametrize("migration", [THIS, STACKED])
def test_the_credit_check_is_the_same_as_before(migration: str) -> None:
    """The earlier closing credit check and this one give the same answer over the house plant's client (FILES files x
    INVOICES invoices, allocations on half the files, beside PLANTED rows of two other clients), for credit notes
    whose allocations and corrections credit within, at, or beyond what each invoice charged each key and its HT."""
    old, new = _credit_check(migration, True), _credit_check(migration, False)
    marker = "offset 0) a" if migration == THIS else "y.allocated"
    assert marker in new and marker not in old
    with psycopg.connect(ADMIN) as conn, conn.transaction(force_rollback=True):
        _client, files, invoices = _plant_charges(conn, "forgotten")
        conn.execute("set local session_replication_role = replica")
        conn.execute(
            "alter table public.commission_credit_alloc disable trigger commission_credit_alloc_insert_guard"
        )
        notes = {
            name: str(uuid.uuid4())
            for name in (
                "within",
                "at",
                "beyond",
                "corr ok",
                "corr beyond ht",
                "corr not allocs",
                "none",
            )
        }
        charged = 1001  # what invoices[0] charges each file (the plant: 1000 + its rank)
        credited_before = {
            f: (101 if m % 2 == 0 else 0) for m, f in enumerate(files, start=1)
        }  # the plant's allocations
        conn.execute(
            """insert into public.commission_credit_alloc (credit_note_id, line_no, original_invoice_id, account_id,
                 tier_key, ht_minor)
               values (%s, 1, %s, %s, 'tout', -10), (%s, 1, %s, %s, 'tout', %s), (%s, 1, %s, %s, 'tout', %s),
                      (%s, 1, %s, %s, 'tout', -50), (%s, 1, %s, %s, 'tout', -101), (%s, 1, %s, %s, 'tout', -50)""",
            (
                notes["within"], invoices[0], files[0],
                notes["at"], invoices[0], files[2], -(charged - credited_before[files[2]]),
                notes["beyond"], invoices[0], files[4], -(charged - credited_before[files[4]] + 1),
                notes["corr ok"], invoices[1], files[6],
                notes["corr beyond ht"], invoices[2], files[8],
                notes["corr not allocs"], invoices[3], files[10],
            ),
        )  # fmt: skip
        conn.execute(
            """insert into public.commission_credit_correction (credit_note_id, original_invoice_id, vat_rate, ht_minor,
                 vat_minor, vat_pending_minor, vat_collected_minor, applied_minor, excess_minor)
               values (%s, %s, 0.2, -50, -10, 10, 0, 60, 0), (%s, %s, 0.2, -101, -10, 10, 0, 111, 0),
                      (%s, %s, 0.2, -49, -10, 10, 0, 59, 0)""",
            (notes["corr ok"], invoices[1], notes["corr beyond ht"], invoices[2], notes["corr not allocs"], invoices[3]),
        )  # fmt: skip
        conn.execute(
            "alter table public.commission_credit_alloc enable always trigger commission_credit_alloc_insert_guard"
        )
        conn.execute("set local session_replication_role = origin")
        conn.execute("create temp table _docs (id uuid) on commit drop")
        answers = {}
        cases: list[tuple[str, ...]] = [(n,) for n in notes] + [
            tuple(notes),
            ("within", "at"),
            ("within", "beyond"),
        ]
        for case in cases:
            conn.execute("truncate pg_temp._docs")
            conn.execute(
                "insert into pg_temp._docs (id) select unnest(%s::uuid[])",
                ([notes[n] for n in case],),
            )
            for plans in ("custom", "generic"):
                conn.execute(
                    f"set local plan_cache_mode = {'force_generic_plan' if plans == 'generic' else 'auto'}"
                )
                a, b = conn.execute(f"select ({old}), ({new})").fetchone() or (None, None)
                assert a == b, (case, plans, a, b)
            answers["+".join(case)] = a
    print(
        f"\nthe closing credit check, earlier and new: the same in {2 * len(cases)} cases: {answers}"
    )
    assert answers["within"] is False and answers["at"] is False and answers["none"] is False, (
        answers
    )
    assert (
        answers["beyond"] is True
        and answers["corr beyond ht"] is True
        and answers["corr not allocs"] is True
    ), answers
    assert answers["corr ok"] is False and answers["within+beyond"] is True, answers


# -- the waiver guard's « charging the key » (CI round 3 of PR #53) ----------------------------------------------------


def _waiver(
    conn: psycopg.Connection[Any], invoice: dict[str, str], tier_key: str, note: str
) -> str | None:
    """A credit note's waiver of 100 on (the invoice, its file, tier_key), in a savepoint: None when the guard lets it
    in, else its refusal (sqlstate: message)."""
    try:
        with conn.transaction():
            conn.execute(
                """insert into public.commission_waiver (organization_id, client_organization_id, invoice_id,
                     account_id, tier_key, amount_minor, cause, credit_note_id)
                   values (%s, %s, %s, %s, %s, 100, 'credit_note', %s)""",
                (
                    invoice["org"],
                    invoice["client"],
                    invoice["id"],
                    invoice["account"],
                    tier_key,
                    note,
                ),
            )
    except psycopg.Error as exc:
        return f"{exc.sqlstate}: {exc.diag.message_primary}"
    return None


def test_the_waiver_guard_refuses_a_key_its_invoice_does_not_charge(
    invoiced: dict[str, Any],
) -> None:
    """private.commission_waiver_insert_guard (CI round 2's keyed probe): a waiver on a key its invoice does not charge
    is refused, whatever else holds. A manual credit note of the client (planted) took 100 back on two keys of the
    invoice's file: the key the invoice charges, and another tier key it does not; a waiver of 100 is let in on the
    first and refused on the second — the client, the invoice's kind and the amount (within what the manual note took
    back) the same, so only « charging the key » refuses it (the « or false » mutant lets both in)."""
    with psycopg.connect(ADMIN) as conn, conn.transaction(force_rollback=True):
        row = conn.execute(
            """select i.organization_id::text, i.client_organization_id::text, c.account_id::text, c.tier_key
               from public.commission_invoice i join public.commission_invoice_charge c on c.invoice_id = i.id
               where i.id = %s order by c.account_id limit 1""",
            (invoiced["invoice"],),
        ).fetchone()
        assert row is not None
        org, client, account, charged = row
        invoice = {"id": invoiced["invoice"], "org": org, "client": client, "account": account}
        uncharged = f"{charged}-non-facture"
        assert (
            one(
                conn,
                """select count(*) from public.commission_invoice_charge
                   where invoice_id = %s and account_id = %s and tier_key = %s""",
                (invoiced["invoice"], account, uncharged),
            )
            == 0
        )
        note = str(uuid.uuid4())
        _plant_invoices(conn, org, [(note, client, "credit_note", paris_today())], reason="manual")
        conn.execute("set local session_replication_role = replica")
        conn.execute(
            "alter table public.commission_credit_alloc disable trigger commission_credit_alloc_insert_guard"
        )
        conn.execute(
            """insert into public.commission_credit_alloc (credit_note_id, line_no, original_invoice_id, account_id,
                 tier_key, ht_minor)
               values (%s, 1, %s, %s, %s, -100), (%s, 2, %s, %s, %s, -100)""",
            (
                note,
                invoiced["invoice"],
                account,
                charged,
                note,
                invoiced["invoice"],
                account,
                uncharged,
            ),
        )
        conn.execute(
            "alter table public.commission_credit_alloc enable always trigger commission_credit_alloc_insert_guard"
        )
        conn.execute("set local session_replication_role = origin")
        on_charged = _waiver(conn, invoice, charged, note)
        on_uncharged = _waiver(conn, invoice, uncharged, note)
    print(
        f"\nthe waiver guard: on the charged key {on_charged}; on a key the invoice does not charge {on_uncharged}"
    )
    assert on_charged is None, on_charged
    assert on_uncharged == (
        "23514: commission waiver: an invoice of its client charging the key, between 0 and what manual credit notes"
        " took back"
    ), on_uncharged
