# ruff: noqa: E501 - SQL fixtures read better unwrapped
"""M3b-1 scale (needs `make up`; plan docs/design/m3b-1-plan.md §8; design §5.4, §15): the nightly
`engine.summary` of 50,000 B2B invoice files, at most 5 minutes.

The world: a synthetic civil B2B tape of SUMMARY_FILES invoices (one file each: the generator's
customer accounts made unique), boarded end to end (profile, mapping, commit, confirmation: the
openings posted, every file marked once by its confirmation), the client's CGV clause « 3 fois le
taux légal » and a claim policy from the legal start (penalties and the €40 from the first late
day), and one payment by RF on SUMMARY_PAID files, matched and allocated by M2b — every other one
valued ten days before its booking (M3b-1 follow-up, brief B4: the loader reads it at that earlier
date and notes it).

Measured: the nightly's marking statement (`private.queue_engine_summary_nightly`, every open file)
and the `engine` queue drained by its consumer (chunks of 2,000 files: load, replay through today,
write) — under 5 minutes in all (CI `scale` job; docs/benchmarks/engine.md). The dirty log is
analysed empty first, autovacuum off (its state between runs: M3b-1 review round 1, DBC-2, where
the planner then read a chunk once per mark). Checked: one summary
per file, the paid files' payments in their ledger figures, each valued payment the ledger
allocated noted on its file — `payment_value_date` when read at its value date, or counted in its
file's `payment_booking_date` when read at its booking date because the value date would claim more
on the calculation date (rounding alone can: a cent on one file of 241 in the review round 6
verifier's run; each such note dated on the summary's day, the earlier date's claim above the
booking date's) — every summary TO VALIDATE (never final), nothing left dirty, and a second
nightly gives the same figures.
"""

from __future__ import annotations

import csv
import json
import os
import random
import time
import uuid
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import psycopg
import pytest
from allocation_helpers import credit
from engine_helpers import carried_to
from integration_helpers import DB, as_user, board, drain, one, ready_mandate, storage
from statement_helpers import bank_tenant, upload
from statement_helpers import drain as drain_payments
from stats_helpers import frozen_statistics

from collectoo_worker import engine_db, rate_tables
from collectoo_worker.engine.rates import RateBook
from collectoo_worker.jobs import engine as engine_job
from collectoo_worker.runtime.queue import QueueConsumer
from collectoo_worker.synth.camt053 import make_doc, render_camt053
from collectoo_worker.synth.civil import DIALECT_SPECS, generate_civil
from collectoo_worker.synth.reconciliation import credit_entries

pytestmark = pytest.mark.integration
FILES = int(os.environ.get("SUMMARY_FILES", "50000"))
PAID = int(os.environ.get("SUMMARY_PAID", "500"))
BUDGET_S = 300
PAID_ON = date(2026, 11, 2)


@pytest.fixture(autouse=True)
def _rates_through_today(monkeypatch: pytest.MonkeyPatch) -> None:
    """The book the consumer's runs read: public.rate_value's rows, each index carried by a test
    row through today's semester once the loaded rates stop short of it (engine_helpers.carried_to;
    the files are computed « through today », « provisoire » from 2 January or 2 July until that
    semester's arrêté is loaded). Until then it is the loaded book, unchanged."""

    def book(conn: psycopg.Connection[Any]) -> RateBook:
        return carried_to(rate_tables.fetch_rows(conn), one(conn, "select private.paris_today()"))

    monkeypatch.setattr(engine_db, "book", book)


def _tape(tmp_path: Path) -> Path:
    table, _ = generate_civil("b2b_invoice", "fr_semicolon", FILES, 47, defect_rate=0)
    header, rows = table[0], table[1:]
    account = header.index(DIALECT_SPECS["fr_semicolon"].headers["client_ref"])
    for n, row in enumerate(rows, start=1):
        row[account] = f"C{n:06d}"  # one file per invoice
    path = tmp_path / "b2b_invoice.csv"
    with path.open("w", newline="", encoding="utf-8") as fh:
        csv.writer(fh, delimiter=DIALECT_SPECS["fr_semicolon"].delimiter).writerows([header, *rows])
    return path


def _boarded(tenant: dict[str, Any], tmp_path: Path) -> tuple[str, str]:
    store = storage()
    batch = board(tenant, store, _tape(tmp_path))
    drain(store)
    with psycopg.connect(DB) as conn, conn.transaction():
        as_user(conn, tenant["user"])
        conn.execute("select public.approve_mapping(%s, %s)", (batch, json.dumps({})))
    drain(store)
    with psycopg.connect(DB) as conn, conn.transaction():
        as_user(conn, tenant["user"])
        conn.execute("select public.commit_boarding_batch(%s)", (batch,))
    drain(store)
    with psycopg.connect(DB) as conn, conn.transaction():
        mandate = ready_mandate(conn, tenant, f"M-{uuid.uuid4().hex[:6]}")
    started = time.monotonic()
    with psycopg.connect(DB) as conn, conn.transaction():
        as_user(conn, tenant["staff"], aal="aal2")
        conn.execute("set local statement_timeout = '8s'")  # what the API allows a request
        conn.execute("select public.confirm_boarding_batch(%s)", (batch,))
    drain(store)
    print(f"\nconfirmation (openings posted, files marked): {time.monotonic() - started:.1f}s")
    return batch, mandate


def _terms(tenant: dict[str, Any], mandate: str) -> None:
    """The client's CGV (« 3 fois le taux légal ») and the mandate's accessories from the legal
    start, written directly (fixtures: the commands make a policy prospective)."""
    with psycopg.connect(DB) as conn, conn.transaction():
        doc = one(
            conn,
            """insert into public.document (organization_id, client_organization_id, kind, storage_path, sha256,
                 mime_type) values (%s, %s, 'mandate_document', %s, %s, 'application/pdf') returning id""",
            (tenant["servicer"], tenant["client"], f"client/test/{uuid.uuid4()}.pdf", "c" * 64),
        )
        started = time.monotonic()
        conn.execute(
            """insert into public.creditor_terms (client_organization_id, applies_to_invoices_issued_from,
                 penalty_clause, cgv_legal_multiple, evidence_document_id, reason)
               values (%s, '2024-01-01', 'legal_rate_multiple', 3, %s, 'CGV (test)')""",
            (tenant["client"], doc),
        )
        conn.execute(
            """insert into public.claim_policy (mandate_id, portfolio_id, version, effective_from, claimed_components,
                 pre_cutoff, mandate_clause_ref, evidence_document_id, reason)
               values (%s, %s, 1, '2026-01-01', array['late_penalty', 'b2b_flat_indemnity'], 'from_legal_start',
                       'art. 4.2', %s, 'accessoires (test)')""",
            (mandate, tenant["portfolio"], doc),
        )
        print(f"CGV and claim policy (every file marked): {time.monotonic() - started:.1f}s")


def _payments(tenant: dict[str, Any]) -> list[str]:
    with psycopg.connect(DB) as conn:
        rows = conn.execute(
            """select a.id::text, r.rf from public.account a join public.payment_reference r on r.account_id = a.id
               where a.portfolio_id = %s order by a.id limit %s""",
            (tenant["portfolio"], PAID),
        ).fetchall()
    rng = random.Random(7)
    started = time.monotonic()
    credits = [credit(rng.randint(5_000, 50_000), "REGLEMENT", rf=rf) for _a, rf in rows]
    entries = [
        replace(e, value_date=PAID_ON - timedelta(days=10)) if k % 2 else e
        for k, e in enumerate(credit_entries(credits, start=PAID_ON, days=1, prefix="SUM"))
    ]
    doc = make_doc(
        entries, iban=tenant["iban"], from_date=PAID_ON, to_date=PAID_ON, stmt_id="S-SUM"
    )
    store = storage()
    upload(tenant, store, render_camt053(doc, "08"), name="SUM.xml")
    drain_payments(store)
    print(
        f"{len(rows)} payments imported, matched and allocated ({len(rows) // 2} valued ten days"
        f" before their booking): {time.monotonic() - started:.1f}s"
    )
    return [a for a, _rf in rows]


def _quiet() -> None:
    """A quiet day: nothing dirty, no message waiting (what boarding and the terms queued is
    dropped)."""
    with psycopg.connect(DB) as conn, conn.transaction():
        conn.execute("delete from private.engine_summary_dirty")
        conn.execute("select pgmq.purge_queue('engine')")


def _nightly() -> tuple[float, float, int]:
    started = time.monotonic()
    with psycopg.connect(DB) as conn, conn.transaction():
        queued = one(conn, "select private.queue_engine_summary_nightly()")
    marked = time.monotonic() - started
    consumer = QueueConsumer(DB, "engine", engine_job.make_handler(DB))
    messages = 0
    while True:
        n = consumer.poll_once()
        if n == 0:
            with psycopg.connect(DB) as conn:
                left = one(conn, "select count(*) from pgmq.q_engine")
            if left == 0:
                break
            time.sleep(0.2)  # a message queued with its one-second delay
            continue
        messages += n
    assert queued >= 1
    return marked, time.monotonic() - started, messages


def _figures(tenant: dict[str, Any]) -> dict[str, tuple[Any, ...]]:
    with psycopg.connect(DB) as conn:
        rows = conn.execute(
            """select account_id::text, status, total_minor, ledger_total_minor, inputs_hash
               from public.account_engine_summary where portfolio_id = %s""",
            (tenant["portfolio"],),
        ).fetchall()
    return {r[0]: tuple(r[1:]) for r in rows}


def test_the_nightly_summary_of_50k_b2b_files(tmp_path: Path) -> None:
    tenant = bank_tenant()
    _batch, mandate = _boarded(tenant, tmp_path)
    _terms(tenant, mandate)
    paid = _payments(tenant)
    with frozen_statistics("private.engine_summary_dirty") as admin:
        _quiet()
        admin.execute(
            "analyze private.engine_summary_dirty"
        )  # as autovacuum leaves it between nights: empty
        marked_s, total_s, messages = _nightly()
    with psycopg.connect(DB) as conn:
        files = one(
            conn,
            "select count(*) from public.account where portfolio_id = %s",
            (tenant["portfolio"],),
        )
        statuses: dict[str, int] = dict(
            conn.execute(
                """select status, count(*) from public.account_engine_summary where portfolio_id = %s
                   group by status""",
                (tenant["portfolio"],),
            ).fetchall()
        )
        finals = one(
            conn,
            "select count(*) from public.account_engine_summary where portfolio_id = %s and final",
            (tenant["portfolio"],),
        )
        dirty = one(conn, "select count(*) from private.engine_summary_dirty")
        valued = one(
            conn,
            """select count(*) from public.account_engine_summary s
               where s.portfolio_id = %s
                 and s.notes @> '[{"code": "payment_value_date", "date": "2026-10-23", "detail": "2026-11-02:2026-10-23:value"}]'""",
            (tenant["portfolio"],),
        )
        # read at the booking dates (review round 6): the payments the note counts, each note on the summary's own
        # calculation date with the earlier date's claim above the booking date's
        fallback, fallback_wrong = conn.execute(
            """select coalesce(sum(split_part(n ->> 'detail', ':', 1)::int), 0),
                      count(*) filter (where not (n ->> 'date' = s.as_of::text
                                                  and split_part(n ->> 'detail', ':', 2)::bigint
                                                      > split_part(n ->> 'detail', ':', 3)::bigint
                                                  and split_part(n ->> 'detail', ':', 5) = '0'))
               from public.account_engine_summary s, jsonb_array_elements(s.notes) n
               where s.portfolio_id = %s and n ->> 'code' = 'payment_booking_date'""",
            (tenant["portfolio"],),
        ).fetchone() or (0, 0)
        # the valued payments the ledger allocated (one left « nothing due » has no allocation to read)
        allocated = one(
            conn,
            """select count(distinct p.id) from public.payment p
               join public.account a on a.id = p.account_id
               join public.ledger_entry e on e.payment_id = p.id and e.entry_type = 'allocation'
               where a.portfolio_id = %s and p.value_date < p.booking_date""",
            (tenant["portfolio"],),
        )
        paid_ledger = one(
            conn,
            """select count(*) from public.account_engine_summary s
               join public.account a on a.id = s.account_id
               where s.account_id = any(%s::uuid[])
                 and s.ledger_total_minor < (select coalesce(sum(i.original_minor), 0) from public.claim_item i
                                             where i.account_id = a.id)""",
            (paid,),
        )
    print(
        f"nightly engine.summary of {files} files: {total_s:.1f}s (marking {marked_s:.2f}s, {messages} messages);"
        f" statuses {statuses}; {valued} files noting a payment read at its value date, {fallback} read at its"
        f" booking date ({allocated} valued payments allocated)"
    )
    assert files >= FILES * 0.95
    assert sum(statuses.values()) == files
    assert statuses.get("ok", 0) >= files * 0.9, statuses
    assert finals == 0  # the pack is TO VALIDATE: never a balance owed
    assert dirty == 0
    assert paid_ledger >= len(paid) * 0.9  # the payments are in the ledger's figures
    # B4: each valued payment the ledger allocated is noted on its file: read ten days earlier, or at its booking date
    # where the earlier date would claim more on the calculation date (review round 6)
    assert valued + fallback == allocated >= len(paid) // 2 * 0.9, (valued, fallback, allocated)
    assert fallback_wrong == 0  # each note on its summary's day, the earlier date's claim higher
    assert total_s < BUDGET_S, total_s
    first = _figures(tenant)
    marked2_s, total2_s, _ = _nightly()
    print(f"second nightly: {total2_s:.1f}s (marking {marked2_s:.2f}s)")
    assert _figures(tenant) == first  # idempotent
