# ruff: noqa: E501 - SQL fixtures read better unwrapped
"""M3b-1 (needs `make up`; plan docs/design/m3b-1-plan.md §5, §7; design §5.4, §5.5, §8.1, §15): the engine reads
its facts from the database, and `engine.summary` keeps each file's live calculation.

- **The DB path of a golden case**: example 3 boarded as a file (the invoice, the opening at our servicing start, the
  client's CGV clause « 3 fois le taux légal », a claim policy from the legal start) and its 5 000,00 € paid through the
  bank statement, matched and allocated by M2b; `engine_db.load` gives the pure engine its facts and the committed pack
  from `private.rule_pack_version`; the replay equals the golden case `example-3.d1` to the cent.
- **The job**: writes each file's summary (TO VALIDATE: never final), the ledger's figures beside the engine's; an
  event recorded through its command changes the summary within seconds through the `engine` queue; the nightly twice
  gives the same rows; a file changed while a run computes is computed again; a run takes no lock a command waits for.
- **The loader blocks** what it cannot map, never guesses: the invoices under two CGV versions, an item-scoped claim
  policy, a hold without its legal date, a file whose claim type has no pack.
- **Review round 1** (each seen failing on 2ad21de): a change committed after a run read the waiting message is still
  computed (DBC-1, two sessions); the dirty read stays keyed when the log was analysed empty (DBC-2); a rate
  corrected, the debtor made a public body or the owner's identity changed mark the file (DBC-3, UIO-1); writing a
  file's first summary makes no command wait (DBC-4); the latency is this servicer's, the queue purged first (UIO-3).
"""

from __future__ import annotations

import json
import random
import threading
import time
import uuid
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any

import psycopg
import pytest
import yaml
from allocation_helpers import credit, evidence, ops, statement
from debit_helpers import api, closing, import_entries, line_id, return_entry
from engine_helpers import carried_to
from integration_helpers import DB, as_user, one, ready_mandate, storage
from psycopg.types.json import Jsonb
from statement_helpers import bank_tenant, drain, upload
from stats_helpers import frozen_statistics

from collectoo_worker import engine_db, golden, rate_tables
from collectoo_worker.engine import harness
from collectoo_worker.engine.rates import RateBook
from collectoo_worker.engine.replay import replay
from collectoo_worker.jobs import engine as engine_job
from collectoo_worker.ledger.db import post
from collectoo_worker.ledger.model import Book, Component, EntryDraft, EntryType, Line
from collectoo_worker.payments.rf import rf_make
from collectoo_worker.runtime.queue import QueueConsumer
from collectoo_worker.synth.camt053 import make_doc, render_camt053
from collectoo_worker.synth.reconciliation import credit_entries

pytestmark = pytest.mark.integration
EXAMPLE_3 = Path(__file__).parent / "golden" / "b2b_invoice" / "example-3.d1.yaml"
AS_WRITTEN = Path(__file__).parent / "golden" / "b2b_invoice" / "example-3.as-written.yaml"
EXAMPLE_4 = Path(__file__).parent / "golden" / "b2c_invoice" / "pack-example-4.d1.yaml"
#: The pack lines public.account_calc_card gives (the card's fixture, worded by card.test.ts)
PACK_LINES = (
    Path(__file__).resolve().parents[2]
    / "apps"
    / "web"
    / "src"
    / "lib"
    / "calc"
    / "pack-limitation.fixture.json"
)


@pytest.fixture(autouse=True)
def _rates_through_today(monkeypatch: pytest.MonkeyPatch) -> None:
    """The book every run reads (the job, its consumer, a run inside a rolled-back correction): public.rate_value's
    rows, each index carried by a test row through today's semester once the loaded rates stop short of it
    (engine_helpers.carried_to). These tests compute « through today »: from 2 January or 2 July until that semester's
    arrêté is published and loaded, the product rightly says « provisoire » (tested apart), which is not what they
    test. Until then the book is the loaded one, unchanged."""

    def book(conn: psycopg.Connection[Any]) -> RateBook:
        return carried_to(rate_tables.fetch_rows(conn), one(conn, "select private.paris_today()"))

    monkeypatch.setattr(engine_db, "book", book)


def _file(  # noqa: PLR0913 - a file: its tenant, reference, start, items and claim type
    tenant: dict[str, Any],
    ref: str,
    start: date,
    items: list[tuple[str, int, date | None, date | None]],
    *,
    claim_type: str = "b2b_invoice",
    regime: str = "commercial_b2b",
    kinds: dict[str, str] | None = None,
) -> dict[str, Any]:
    """A confirmed file: its debtor, items (ref, principal, issue date, due date), ownership and our servicing start
    from `start`, its RF, and the seller's figures at `start` (one correction entry, as create_file does)."""
    account = str(uuid.uuid4())
    rf = rf_make(f"{random.Random(account).randrange(10**12):012d}")
    ids: dict[str, str] = {}
    with psycopg.connect(DB) as conn, conn.transaction():
        conn.execute(
            """insert into public.account (id, organization_id, client_organization_id, portfolio_id, claim_type_code,
                 external_ref, legal_regime, currency, status) values (%s, %s, %s, %s, %s, %s, %s, 'EUR', 'in_collection')""",
            (
                account,
                tenant["servicer"],
                tenant["client"],
                tenant["portfolio"],
                claim_type,
                ref,
                regime,
            ),
        )
        party = one(
            conn,
            """insert into public.party (organization_id, client_organization_id, kind, display_name)
               values (%s, %s, 'legal_entity', 'Client SARL') returning id""",
            (tenant["servicer"], tenant["client"]),
        )
        conn.execute(
            "insert into public.account_party (account_id, party_id, role, capacity) values (%s, %s, 'borrower', 'legal_entity')",
            (account, party),
        )
        for item_ref, _principal, issue, due in items:
            ids[item_ref] = str(
                one(
                    conn,
                    """insert into public.claim_item (account_id, kind, ref, issue_date, due_date, original_minor)
                       values (%s, %s, %s, %s, %s, 1) returning id""",
                    (account, (kinds or {}).get(item_ref, "invoice"), item_ref, issue, due),
                )
            )
        conn.execute(
            """insert into public.claim_ownership_period (account_id, owner_organization_id, servicer_organization_id,
                 mandate_type, valid_from) values (%s, %s, %s, 'mandate_amicable', %s)""",
            (account, tenant["client"], tenant["servicer"], start),
        )
        conn.execute(
            """insert into public.payment_reference (organization_id, client_organization_id, portfolio_id, account_id, rf)
               values (%s, %s, %s, %s, %s)""",
            (tenant["servicer"], tenant["client"], tenant["portfolio"], account, rf),
        )
        total = sum(p for _r, p, _i, _d in items)
        lines = [
            Line(Book.DEBTOR_RECEIVABLE, p, "EUR", uuid.UUID(ids[r]), Component("principal"))
            for r, p, _i, _d in items
        ]
        lines.append(Line(Book.OWNER_CLAIM, -total, "EUR", component=Component("principal")))
        post(
            conn,
            EntryDraft(
                organization_id=uuid.UUID(str(tenant["servicer"])),
                entry_type=EntryType.ADJUSTMENT,
                effective_date=start,
                idempotency_key=f"opening:{account}",
                lines=tuple(lines),
                account_id=uuid.UUID(account),
                reason="ouverture (tests du calcul)",
            ),
        )
    return {"id": account, "rf": rf, "items": ids}


def _mandate(tenant: dict[str, Any]) -> tuple[str, str]:
    """The client's mandate on the portfolio (its billing identity a professional: the owner's legal rate is « autres
    cas », M2c founder #13) and a mandate document of the client (the CGV)."""
    with psycopg.connect(DB) as conn, conn.transaction():
        mandate = ready_mandate(conn, tenant, f"M-{uuid.uuid4().hex[:6]}")
        doc = one(
            conn,
            """insert into public.document (organization_id, client_organization_id, kind, storage_path, sha256, mime_type)
               values (%s, %s, 'mandate_document', %s, %s, 'application/pdf') returning id""",
            (tenant["servicer"], tenant["client"], f"client/test/{uuid.uuid4()}.pdf", "c" * 64),
        )
    return mandate, str(doc)


def _cgv(  # noqa: PLR0913 - the CGV version as the table holds it
    tenant: dict[str, Any],
    doc: str,
    issued_from: date,
    clause: str,
    *,
    rate: str | None = None,
    multiple: str | None = None,
) -> None:
    with psycopg.connect(DB) as conn, conn.transaction():
        conn.execute(
            """insert into public.creditor_terms (client_organization_id, applies_to_invoices_issued_from, penalty_clause,
                 cgv_rate_percent, cgv_legal_multiple, evidence_document_id, reason)
               values (%s, %s, %s, %s, %s, %s, 'CGV (test)')""",
            (tenant["client"], issued_from, clause, rate, multiple, doc),
        )


def _policy(  # noqa: PLR0913 - a policy version and its scope
    tenant: dict[str, Any],
    mandate: str,
    doc: str,
    start: date,
    *,
    account: str | None = None,
    item: str | None = None,
    claimed: tuple[str, ...] = ("late_penalty", "b2b_flat_indemnity"),
) -> None:
    """A claim policy in force from `start` — written directly (a fixture: the command makes it prospective, from
    tomorrow at the earliest)."""
    with psycopg.connect(DB) as conn, conn.transaction():
        conn.execute(
            """insert into public.claim_policy (mandate_id, portfolio_id, account_id, claim_item_id, version, effective_from,
                 claimed_components, pre_cutoff, mandate_clause_ref, evidence_document_id, reason)
               values (%s, %s, %s, %s, 1, %s, %s, 'from_legal_start', 'art. 4.2', %s, 'accessoires (test)')""",
            (mandate, tenant["portfolio"], account, item, start, list(claimed), doc),
        )


def _example_3() -> tuple[dict[str, Any], dict[str, Any]]:
    tenant = bank_tenant()
    mandate, doc = _mandate(tenant)
    f = _file(
        tenant,
        f"M-0042-{uuid.uuid4().hex[:6]}",
        date(2026, 4, 15),
        [("F-2026-118", 1_200_000, date(2026, 3, 2), date(2026, 4, 1))],
    )
    _cgv(tenant, doc, date(2026, 1, 1), "legal_rate_multiple", multiple="3")
    _policy(tenant, mandate, doc, date(2026, 4, 15))
    statement(
        tenant,
        storage(),
        [credit(500_000, "REGLEMENT F-2026-118", rf=f["rf"])],
        "EX3",
        date(2026, 6, 15),
    )
    return tenant, f


def test_example_3_through_the_database_equals_its_golden_case() -> None:
    _tenant, f = _example_3()
    as_of = date(2026, 10, 31)
    with psycopg.connect(DB) as conn:
        loaded = engine_db.load(conn, [f["id"]], as_of=as_of)[f["id"]]
        book = engine_db.book(conn)
    assert loaded.blocked == ()
    assert loaded.facts is not None
    assert [p.code for p in loaded.packs] == ["b2b_invoice.commercial_b2b"]
    (cash,) = loaded.facts.cash
    assert (cash.date, cash.amount_minor, cash.kind) == (date(2026, 6, 15), 500_000, "payment")
    result = replay(loaded.facts, loaded.packs, book, through=as_of)
    # the golden case, its item and payment named as the database names them
    text = EXAMPLE_3.read_text(encoding="utf-8").replace("F-2026-118", f["items"]["F-2026-118"])
    doc = yaml.safe_load(text.replace("cash: P1", f"cash: {cash.id}"))
    case = harness.parse_case(doc, name="example-3.d1", claim_type="b2b_invoice")
    assert harness.compare(case, result) == []
    assert result.totals()["total"] == 745_554
    # and the pure path gives the same lines from the case's own facts
    assert golden.run_case(EXAMPLE_3).diffs == []
    # the same facts from the database under the conventions as written (design §12's other column): 7 458,20 €
    text = AS_WRITTEN.read_text(encoding="utf-8").replace("F-2026-118", f["items"]["F-2026-118"])
    doc = yaml.safe_load(text.replace("cash: P1", f"cash: {cash.id}"))
    written = harness.parse_case(doc, name="example-3.as-written", claim_type="b2b_invoice")
    other = replay(loaded.facts, loaded.packs, book, through=as_of, conventions=written.conventions)
    assert harness.compare(written, other) == []
    assert other.totals()["total"] == 745_820
    assert golden.run_case(AS_WRITTEN).diffs == []


def _example_4(*, notice: bool) -> tuple[dict[str, Any], dict[str, Any]]:
    """Example 4 boarded as a consumer's file (M3b-2): the invoice of 480,00 €, our servicing start 2026-03-01, a claim
    policy claiming legal interest and, with `notice`, the mise en demeure received 2026-03-20 recorded through its
    command with a document of the file."""
    tenant = bank_tenant()
    mandate, doc = _mandate(tenant)
    f = _file(
        tenant,
        f"E-480-{uuid.uuid4().hex[:6]}",
        date(2026, 3, 1),
        [("FAC-2026-480", 48_000, date(2026, 1, 10), date(2026, 2, 10))],
        claim_type="b2c_invoice",
        regime="consumer_b2c",
    )
    _policy(tenant, mandate, doc, date(2026, 3, 1), claimed=("legal_interest",))
    if notice:
        ops(
            tenant,
            "select public.record_account_event(%s, %s, 'formal_notice', %s, %s, %s, null, null)",
            str(uuid.uuid4()),
            f["id"],
            date(2026, 3, 20),
            json.dumps({"sent_on": "2026-03-17", "received_on": "2026-03-20", "method": "lrar"}),
            evidence(tenant, f["id"]),
        )
    return tenant, f


def test_example_4_through_the_database_equals_its_golden_case() -> None:
    """M3b-2 (design §17 row M3b-2; plan §8): the consumer's file through the database — the committed B2C pack read
    from private.rule_pack_version, the notice from its command — equals `pack-example-4.d1` to the cent (486,80 €),
    its two indicative prescriptions included."""
    _tenant, f = _example_4(notice=True)
    as_of = date(2026, 9, 30)
    with psycopg.connect(DB) as conn:
        loaded = engine_db.load(conn, [f["id"]], as_of=as_of)[f["id"]]
        book = engine_db.book(conn)
    assert loaded.blocked == ()
    assert loaded.facts is not None
    assert [p.code for p in loaded.packs] == ["b2c_invoice.consumer_b2c"]
    (notice,) = loaded.facts.events
    result = replay(loaded.facts, loaded.packs, book, through=as_of)
    text = EXAMPLE_4.read_text(encoding="utf-8").replace("FAC-2026-480", f["items"]["FAC-2026-480"])
    doc = yaml.safe_load(text.replace("id: MED-4", f"id: {notice.id}"))
    case = harness.parse_case(doc, name="pack-example-4.d1", claim_type="b2c_invoice")
    assert harness.compare(case, result) == []
    assert result.totals()["total"] == 48_680
    assert golden.run_case(EXAMPLE_4).diffs == []


def test_a_consumer_s_file_without_its_notice_is_interest_zero_with_the_reason() -> None:
    """« No notice → 0 with the reason » (design §17 row M3b-2; plan §5): the summary is « ok », the invoice's legal
    interest 0, the reason a note of the item; with the notice recorded the interest runs. The card gives the
    pack's two prescriptions (the fact form words their effects from them, brief B8)."""
    tenant, bare = _example_4(notice=False)
    _tenant2, noticed = _example_4(notice=True)
    with psycopg.connect(DB) as conn, conn.transaction():
        conn.execute(
            "select private.engine_summary_mark(array[%s, %s]::uuid[])", (bare["id"], noticed["id"])
        )
    _run(tenant)
    _run(_tenant2)
    s = _summary(bare["id"])
    assert (s["status"], s["computable"], s["reasons"]) == ("ok", True, [])
    assert (s["interest_minor"], s["principal_minor"], s["total_minor"]) == (0, 48_000, 48_000)
    assert s["notes"] == [
        {
            "code": "notice_missing",
            "item_id": bare["items"]["FAC-2026-480"],
            "component": "legal_interest",
        }
    ]
    assert (s["pack_state"], s["final"]) == ("to_validate", False)
    t = _summary(noticed["id"])
    assert (t["status"], t["notes"]) == ("ok", [])
    assert t["interest_minor"] > 680  # through today, from 2026-03-21
    lines = json.loads(PACK_LINES.read_text(encoding="utf-8"))
    with psycopg.connect(DB) as conn, conn.transaction():
        as_user(conn, tenant["staff"], "aal2")
        card = one(conn, "select public.account_calc_card(%s)", (bare["id"],))
    assert card["pack"]["code"] == "b2c_invoice.consumer_b2c"
    assert card["pack"]["limitation"] == lines["b2c_invoice.consumer_b2c"]


def _summary(account: str) -> dict[str, Any]:
    with psycopg.connect(DB) as conn:
        row = conn.execute(
            "select to_jsonb(s) from public.account_engine_summary s where s.account_id = %s",
            (account,),
        ).fetchone()
    return dict(row[0]) if row else {}


def _run(tenant: dict[str, Any], **kw: Any) -> int:
    with psycopg.connect(DB) as conn, conn.transaction():
        return engine_job.summarize(conn, DB, str(tenant["servicer"]), **kw)


def _purge() -> None:
    """No other servicer's backlog: what earlier modules left on the queue and in the log is dropped, so a latency
    measured is this servicer's (UIO-3)."""
    with psycopg.connect(DB) as conn, conn.transaction():
        conn.execute("delete from private.engine_summary_dirty")
        conn.execute("select pgmq.purge_queue('engine')")


def _marks(account: str) -> int:
    with psycopg.connect(DB) as conn:
        return int(
            one(
                conn,
                "select count(*) from private.engine_summary_dirty where account_id = %s",
                (account,),
            )
        )


def _judgment(
    tenant: dict[str, Any], account: str, case_ref: str, day: date = date(2026, 11, 2)
) -> None:
    """A judgment recorded through its command (the file hors calcul from its day)."""
    doc = evidence(tenant, account)
    with psycopg.connect(DB) as conn:
        last = one(
            conn, "select max(id::text) from public.account_event where account_id = %s", (account,)
        )
    ops(
        tenant,
        "select public.record_account_event(%s, %s, 'judgment', %s, %s, %s, null, %s)",
        str(uuid.uuid4()),
        account,
        day,
        json.dumps({"court": "TC Lyon", "case_ref": case_ref}),
        doc,
        last,
    )


def test_the_job_writes_each_file_s_summary_never_final_while_to_validate() -> None:
    tenant, f = _example_3()
    with psycopg.connect(DB) as conn, conn.transaction():
        conn.execute("select private.engine_summary_mark(array[%s]::uuid[])", (f["id"],))
    assert _run(tenant) >= 1
    s = _summary(f["id"])
    assert s["status"] == "ok" and s["computable"] is True
    assert (s["pack_state"], s["final"]) == ("to_validate", False)
    # through today (Paris): principal 7 231,22 € after the payment as the engine allocates it
    assert s["principal_minor"] == 723_122
    assert s["ledger_principal_minor"] == 1_200_000 - 500_000
    assert s["ledger_total_minor"] == 700_000
    assert s["interest_minor"] > 22_432 and s["indemnity_minor"] == 0
    assert s["pending_minor"] == s["total_minor"] - s["ledger_total_minor"]
    with psycopg.connect(DB) as conn:
        assert (
            one(
                conn,
                "select count(*) from private.engine_summary_dirty where account_id = %s",
                (f["id"],),
            )
            == 0
        )


def test_an_event_changes_the_summary_within_seconds() -> None:
    """The acceptance of design §17 row M3b-1, below the page: a judgment recorded through its command marks the
    file, queues the servicer's message, and the `engine` consumer turns the summary « hors calcul » in seconds."""
    tenant, f = _example_3()
    _run(tenant, mark_all=True)
    assert _summary(f["id"])["status"] == "ok"
    _purge()
    doc = evidence(tenant, f["id"])
    with psycopg.connect(DB) as conn:
        last = one(
            conn, "select max(id::text) from public.account_event where account_id = %s", (f["id"],)
        )
    started = time.monotonic()
    ops(
        tenant,
        "select public.record_account_event(%s, %s, 'judgment', %s, %s, %s, null, %s)",
        str(uuid.uuid4()),
        f["id"],
        date(2026, 11, 2),
        json.dumps({"court": "TC Lyon", "case_ref": "2026F1"}),
        doc,
        last,
    )
    consumer = QueueConsumer(DB, "engine", engine_job.make_handler(DB))
    while time.monotonic() - started < 15 and _summary(f["id"]).get("status") != "hors_calcul":
        if consumer.poll_once() == 0:
            time.sleep(0.2)
    elapsed = time.monotonic() - started
    s = _summary(f["id"])
    assert s["status"] == "hors_calcul"
    assert {"state": "hors_calcul", "reason": "judgment"}.items() <= s["reasons"][0].items()
    assert elapsed < 5, elapsed


def test_the_nightly_is_idempotent() -> None:
    tenant, f = _example_3()
    with psycopg.connect(DB) as conn, conn.transaction():
        conn.execute("select private.queue_engine_summary_nightly()")
    _run(tenant)
    first = _summary(f["id"])
    with psycopg.connect(DB) as conn, conn.transaction():
        conn.execute("select private.queue_engine_summary_nightly()")
    _run(tenant)
    again = _summary(f["id"])
    for key in ("computed_at", "stamp"):
        first.pop(key)
        again.pop(key)
    assert again == first


def test_a_run_takes_no_lock_and_a_file_changed_meanwhile_is_computed_again() -> None:
    """While a run holds its computed figures (before it writes), a command on the same file returns at once: the run
    holds no advisory lock (the allocation lock is one) and no lock of the file; the event it records bumps the file's
    stamp, so the run's write leaves the file dirty and the next run computes it with the event."""
    tenant, f = _example_3()
    with psycopg.connect(DB) as conn, conn.transaction():
        conn.execute("select private.engine_summary_mark(array[%s]::uuid[])", (f["id"],))
    computed, release = threading.Event(), threading.Event()
    seen: dict[str, Any] = {}

    def pause(conn: psycopg.Connection[Any]) -> None:
        seen["pid"] = conn.info.backend_pid
        computed.set()
        assert release.wait(30)

    worker = threading.Thread(
        target=lambda: seen.setdefault("n", _run(tenant, after_compute=pause))
    )
    worker.start()
    assert computed.wait(30)
    with psycopg.connect(DB) as conn:
        locks = conn.execute(
            "select locktype, mode, relation::regclass::text from pg_locks where pid = %s and granted"
            " and (locktype = 'advisory' or mode not in ('AccessShareLock', 'ExclusiveLock'))",
            (seen["pid"],),
        ).fetchall()
    assert locks == [], locks
    doc = evidence(tenant, f["id"])
    with psycopg.connect(DB) as conn:
        last = one(
            conn, "select max(id::text) from public.account_event where account_id = %s", (f["id"],)
        )
    started = time.monotonic()
    ops(
        tenant,
        "select public.record_account_event(%s, %s, 'judgment', %s, %s, %s, null, %s)",
        str(uuid.uuid4()),
        f["id"],
        date(2026, 11, 2),
        json.dumps({"court": "TC Lyon", "case_ref": "2026F2"}),
        doc,
        last,
    )
    assert time.monotonic() - started < 1.5
    release.set()
    worker.join(30)
    assert _summary(f["id"])["status"] == "ok"  # computed before the event
    with psycopg.connect(DB) as conn:
        assert (
            one(
                conn,
                "select count(*) from private.engine_summary_dirty where account_id = %s",
                (f["id"],),
            )
            == 1
        )
    _run(tenant)
    assert _summary(f["id"])["status"] == "hors_calcul"


def test_the_loader_blocks_what_it_cannot_map() -> None:
    tenant = bank_tenant()
    mandate, doc = _mandate(tenant)
    start = date(2026, 4, 15)
    two_cgv = _file(
        tenant,
        "TWO-CGV",
        start,
        [
            ("A", 100_000, date(2025, 12, 1), date(2026, 1, 1)),
            ("B", 100_000, date(2026, 2, 1), date(2026, 3, 1)),
        ],
    )
    _cgv(tenant, doc, date(2025, 1, 1), "unknown")
    _cgv(tenant, doc, date(2026, 1, 1), "no_clause")
    item_scope = _file(
        tenant, "ITEM-SCOPE", start, [("C", 100_000, date(2026, 2, 1), date(2026, 3, 1))]
    )
    _policy(tenant, mandate, doc, start)
    _policy(tenant, mandate, doc, start, account=item_scope["id"], item=item_scope["items"]["C"])
    no_pack = _file(
        tenant,
        "NO-PACK",
        start,
        [("D", 100_000, date(2026, 2, 1), date(2026, 3, 1))],
        claim_type="rent",  # M3b-2: the B2C claim type has its pack now; rents have none yet
        regime="civil",
        kinds={"D": "rent_period"},
    )
    held = _file(tenant, "HELD", start, [("E", 100_000, date(2026, 2, 1), date(2026, 3, 1))])
    ops(
        tenant,
        "select public.place_account_hold(%s, %s, 'collective_proceeding', 'jugement', %s, 'procédure')",
        str(uuid.uuid4()),
        held["id"],
        evidence(tenant, held["id"]),
    )
    ids = [two_cgv["id"], item_scope["id"], no_pack["id"], held["id"]]
    with psycopg.connect(DB) as conn:
        loaded = engine_db.load(conn, ids, as_of=date(2026, 9, 30))
    reasons = {k: {b.reason for b in v.blocked} for k, v in loaded.items()}
    assert reasons[two_cgv["id"]] == {"creditor_terms_differ"}
    assert reasons[item_scope["id"]] == {"claim_policy_item_scope"}
    assert reasons[no_pack["id"]] == {"pack_version_missing"}
    assert reasons[held["id"]] == {"legal_date_missing"}
    with psycopg.connect(DB) as conn, conn.transaction():
        conn.execute("select private.engine_summary_mark(%s::uuid[])", (ids,))
    _run(tenant)
    for account in ids:
        s = _summary(account)
        assert (s["status"], s["computable"], s["total_minor"]) == ("blocked", False, None), account
        assert s["ledger_principal_minor"] > 0


def test_a_change_committed_after_a_run_read_the_waiting_message_is_still_computed() -> None:
    """DBC-1: Y's event is committed (one message); Z's event is recorded in a transaction left open; the consumer
    handles Y's message (and reads the log without Z's marks); Z commits. Z's transaction queued its own message, so
    the next poll computes Z — before, it sent none (Y's message waited unread) and Z stayed dirty until the night."""
    tenant, y = _example_3()
    z = _file(
        tenant,
        f"Z-{uuid.uuid4().hex[:6]}",
        date(2026, 4, 15),
        [("Z-1", 100_000, date(2026, 3, 2), date(2026, 4, 1))],
    )
    _purge()
    _judgment(tenant, y["id"], "2026F-Y")
    z_doc = evidence(tenant, z["id"])
    consumer = QueueConsumer(DB, "engine", engine_job.make_handler(DB))
    with psycopg.connect(DB) as zc:
        as_user(zc, tenant["staff"], "aal2")
        zc.execute(
            "select public.record_account_event(%s, %s, 'judgment', %s, %s, %s, null, null)",
            (
                str(uuid.uuid4()),
                z["id"],
                date(2026, 11, 2),
                json.dumps({"court": "TC Lyon", "case_ref": "2026F-Z"}),
                z_doc,
            ),
        )
        deadline = time.monotonic() + 10
        handled = 0
        while (
            handled == 0 and time.monotonic() < deadline
        ):  # Y's message, after its one-second delay
            handled = consumer.poll_once()
            if handled == 0:
                time.sleep(0.2)
        assert handled == 1
        assert _summary(y["id"])["status"] == "hors_calcul"
        zc.commit()
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline and _summary(z["id"]).get("status") != "hors_calcul":
        if consumer.poll_once() == 0:
            time.sleep(0.2)
    assert _summary(z["id"]).get("status") == "hors_calcul"
    assert _marks(z["id"]) == 0


def test_one_message_per_transaction_and_a_run_drops_the_others() -> None:
    """A transaction marking several files of one servicer queues one message; a run drops its servicer's other
    waiting messages (their marks committed, in the log it reads) and computes their files once."""
    tenant, f = _example_3()
    g = _file(
        tenant,
        f"G-{uuid.uuid4().hex[:6]}",
        date(2026, 4, 15),
        [("G-1", 100_000, date(2026, 3, 2), date(2026, 4, 1))],
    )
    _purge()
    with psycopg.connect(DB) as conn, conn.transaction():
        conn.execute("select private.engine_summary_mark(array[%s]::uuid[])", (f["id"],))
        conn.execute("select private.engine_summary_mark(array[%s]::uuid[])", (g["id"],))
    for account in (f["id"], g["id"]):  # two transactions more: two messages more
        with psycopg.connect(DB) as conn, conn.transaction():
            conn.execute("select private.engine_summary_mark(array[%s]::uuid[])", (account,))
    with psycopg.connect(DB) as conn:
        assert one(conn, "select count(*) from pgmq.q_engine") == 3
    assert _run(tenant) == 2
    with psycopg.connect(DB) as conn:
        assert one(conn, "select count(*) from pgmq.q_engine") == 0
    assert _marks(f["id"]) == 0 and _marks(g["id"]) == 0


def test_writing_a_file_s_first_summary_makes_no_command_wait() -> None:
    """DBC-4: the job's write of a file's first summary, not yet committed, and a command on the same file: the
    command returns at once (the summary has no foreign key to the file, so its insert locks no file row)."""
    tenant, f = _example_3()
    row = {
        "account_id": f["id"],
        "as_of": "2026-11-30",
        "status": "blocked",
        "computable": False,
        "pack_version_id": None,
        "pack_state": None,
        "ledger_principal_minor": 0,
        "ledger_interest_minor": 0,
        "ledger_indemnity_minor": 0,
        "ledger_other_minor": 0,
        "ledger_total_minor": 0,
        "frozen_from": None,
        "reasons": [],
        "notes": [],
        "inputs_hash": None,
        "engine_version": "engine-1",
        "stamp": 1,
        "marks": [],
    }
    assert _summary(f["id"]) == {}
    with psycopg.connect(DB) as job:
        assert one(job, "select private.engine_summary_write(%s)", (Jsonb([row]),)) == 1
        started = time.monotonic()
        _judgment(tenant, f["id"], "2026F-L")
        assert time.monotonic() - started < 1.5
        job.rollback()


def test_the_dirty_read_is_keyed_when_the_log_was_analysed_empty() -> None:
    """DBC-2: the log analysed while empty (its state between runs), then 40,000 marks of one servicer: the job's
    chunk read of another servicer's 4 marks, and of 2,000 of the 40,000, each read a few index entries per file and
    never the whole log (before: a nested loop ran the chunk's subquery once per mark — over 70 s)."""
    big, small = str(uuid.uuid4()), str(uuid.uuid4())

    def reads(conn: psycopg.Connection[Any]) -> tuple[int, int]:
        row = conn.execute(
            """select coalesce(seq_tup_read, 0), coalesce(idx_tup_fetch, 0) from pg_stat_xact_user_tables
               where relid = 'private.engine_summary_dirty'::regclass"""
        ).fetchone()
        return (int(row[0]), int(row[1])) if row else (0, 0)

    with frozen_statistics("private.engine_summary_dirty") as admin:
        _purge()
        admin.execute("analyze private.engine_summary_dirty")
        admin.execute(
            """insert into private.engine_summary_dirty (stamp, account_id, organization_id)
               select nextval('private.engine_summary_stamp'), gen_random_uuid(), %s from generate_series(1, 40000)""",
            (big,),
        )
        admin.execute(
            """insert into private.engine_summary_dirty (stamp, account_id, organization_id)
               select nextval('private.engine_summary_stamp'), gen_random_uuid(), %s from generate_series(1, 4)""",
            (small,),
        )
        try:
            for org, chunk, files in ((small, 2000, 4), (big, 2000, 2000)):
                with psycopg.connect(DB) as conn, conn.transaction():
                    conn.execute("set local statement_timeout = '10s'")
                    before = reads(conn)
                    got = engine_job.dirty_chunk(conn, org, chunk)
                    after = reads(conn)
                assert len(got) == files
                seq, fetched = after[0] - before[0], after[1] - before[1]
                assert seq == 0, (org, seq)
                # a mark per file (the planner may read a few index ends itself): never the other servicer's
                assert fetched <= files + 50, (org, fetched)
        finally:
            _purge()


def test_a_rate_corrected_or_a_public_body_recomputes_the_summary() -> None:
    """DBC-3, UIO-1: a superseding rate of a semester in force (as `make rates` would load one) marks the open files
    whose pack reads its index, and the run recomputes them (rolled back: the rate tables stay as committed); the
    debtor recorded as a public body (its command) marks its files: hors calcul (R2192-31)."""
    tenant, f = _example_3()
    _run(tenant, mark_all=True)
    before = _summary(f["id"])
    assert before["status"] == "ok"
    _purge()
    with psycopg.connect(DB) as conn, conn.transaction(force_rollback=True):
        conn.execute(
            """insert into public.rate_value (id, rate_index, periodicity, valid_from, valid_to, revision, rate_percent,
                 source_title, source_url, source_quote, read_on, supersedes_id, reason)
               select gen_random_uuid(), r.rate_index, r.periodicity, r.valid_from, r.valid_to, r.revision + 1,
                      r.rate_percent + 1, r.source_title, r.source_url, r.source_quote, r.read_on, r.id, 'correction (test)'
               from public.rate_value r
               where r.rate_index = 'legal_rate_other' and r.valid_from = '2026-07-01'
                 and not exists (select 1 from public.rate_value s where s.supersedes_id = r.id)"""
        )
        assert (
            one(
                conn,
                "select count(*) from private.engine_summary_dirty where account_id = %s",
                (f["id"],),
            )
            >= 1
        )
        assert (
            one(
                conn,
                "select count(*) from pgmq.q_engine where message ->> 'organization_id' = %s",
                (str(tenant["servicer"]),),
            )
            >= 1
        )
        assert engine_job.summarize(conn, DB, str(tenant["servicer"])) >= 1
        raised = one(
            conn,
            "select total_minor from public.account_engine_summary where account_id = %s",
            (f["id"],),
        )
        assert raised > before["total_minor"]
    _purge()
    with psycopg.connect(DB) as conn:
        party = one(
            conn, "select party_id from public.account_party where account_id = %s", (f["id"],)
        )
    with psycopg.connect(DB) as conn, conn.transaction():
        as_user(conn, tenant["staff"], "aal2")
        conn.execute(
            "select public.set_party_public_body(%s, %s, true, null, 'organisme public')",
            (str(uuid.uuid4()), party),
        )
    assert _marks(f["id"]) >= 1
    _run(tenant)
    s = _summary(f["id"])
    assert (s["status"], s["total_minor"]) == ("hors_calcul", None)
    assert {"state": "hors_calcul", "reason": "public_body"}.items() <= s["reasons"][0].items()


def test_the_owner_s_billing_identity_marks_its_files() -> None:
    """DBC-3: the owner's professional flag decides its legal-rate category: changing it marks the files it owns."""
    tenant, f = _example_3()
    _purge()
    with psycopg.connect(DB) as conn, conn.transaction():
        conn.execute(
            "update public.billing_identity set is_professional = not is_professional where organization_id = %s",
            (tenant["client"],),
        )
    assert _marks(f["id"]) >= 1
    _purge()
    with psycopg.connect(DB) as conn, conn.transaction():
        conn.execute(
            "update public.billing_identity set updated_at = now() where organization_id = %s",
            (tenant["client"],),
        )
    assert _marks(f["id"]) == 0  # nothing the engine reads changed


# -- the loader's mapping, through the database (review round 1, UIO-4) ----------------------------------------------


def _load_one(account: str, as_of: date = date(2026, 10, 31)) -> engine_db.Loaded:
    with psycopg.connect(DB) as conn:
        return engine_db.load(conn, [account], as_of=as_of)[account]


def test_the_loader_maps_a_payment_its_plan_and_its_reversal() -> None:
    """An allocation is a payment of what it allocated to the file, with the designation and the policy
    private.allocation_plan stored; reversed, it is returned at the reversal's date — never a delta."""
    tenant = bank_tenant()
    mandate, doc = _mandate(tenant)
    f = _file(
        tenant,
        f"R-{uuid.uuid4().hex[:6]}",
        date(2026, 4, 15),
        [("F-2026-119", 1_200_000, date(2026, 3, 2), date(2026, 4, 1))],
    )
    _cgv(tenant, doc, date(2026, 1, 1), "legal_rate_multiple", multiple="3")
    _policy(tenant, mandate, doc, date(2026, 4, 15))
    ids = statement(
        tenant,
        storage(),
        [credit(500_000, "REGLEMENT F-2026-119", rf=f["rf"])],
        "RVX",
        date(2026, 6, 15),
    )
    payment = next(iter(ids.values()))
    with psycopg.connect(DB) as conn:
        plan = conn.execute(
            """select p.policy, p.designation from private.allocation_plan p
               join public.ledger_entry e on e.id = p.entry_id where e.payment_id = %s""",
            (payment,),
        ).fetchone()
        entries = [
            str(r[0])
            for r in conn.execute(
                "select id from public.ledger_entry where payment_id = %s and entry_type = 'allocation'",
                (payment,),
            ).fetchall()
        ]
    loaded = _load_one(f["id"])
    assert loaded.blocked == () and loaded.facts is not None
    (cash,) = loaded.facts.cash
    assert (cash.kind, cash.date, cash.amount_minor, cash.returned_on) == (
        "payment",
        date(2026, 6, 15),
        500_000,
        None,
    )
    assert plan is not None and cash.policy == plan[0]
    assert (
        cash.designation
        == tuple(str(i) for i in plan[1]["item_ids"])
        == (f["items"]["F-2026-119"],)
    )
    ops(
        tenant,
        "select public.reverse_allocation(%s, %s, %s, %s::uuid[], %s)",
        str(uuid.uuid4()),
        payment,
        f["id"],
        entries,
        "mauvaise imputation",
    )
    with psycopg.connect(DB) as conn:
        reversed_on = one(
            conn,
            "select effective_date from public.ledger_entry where reverses_entry_id = any(%s::uuid[])",
            (entries,),
        )
    again = _load_one(f["id"], as_of=date(2026, 12, 31))
    assert again.facts is not None
    (back,) = again.facts.cash
    assert (back.amount_minor, back.returned_on) == (500_000, reversed_on)
    assert [d for d in again.facts.deltas if d.kind == "reversal"] == []
    assert again.ledger["principal"] == 1_200_000  # the payment taken back in the ledger's figures


def test_the_loader_maps_owners_public_body_holds_terms_and_the_servicing_end() -> None:
    """A non-professional owner gives no category (the legal rate blocked, never assumed); the debtor's public-body
    flag; a hold's start and end as Paris days; contract terms of one item and an invoice without issue date block;
    the ownership's end is the servicing end; a ledger entry after `as_of` is not in the ledger's figures."""
    tenant = bank_tenant()
    _mandate_id, doc = _mandate(tenant)
    f = _file(
        tenant,
        f"O-{uuid.uuid4().hex[:6]}",
        date(2026, 4, 15),
        [("F-O", 100_000, date(2026, 3, 2), date(2026, 4, 1))],
    )
    _cgv(tenant, doc, date(2026, 1, 1), "unknown")
    loaded = _load_one(f["id"])
    assert loaded.facts is not None
    assert [(o.start, o.category) for o in loaded.facts.owners] == [(date(2026, 3, 2), "other")]
    assert loaded.facts.party_public_body is None and loaded.facts.servicing_end is None
    with psycopg.connect(DB) as conn, conn.transaction():
        conn.execute(
            "update public.billing_identity set is_professional = false where organization_id = %s",
            (tenant["client"],),
        )
        conn.execute(
            "update public.party set public_body = true where id = (select party_id from public.account_party where account_id = %s)",
            (f["id"],),
        )
        conn.execute(
            "update public.claim_ownership_period set valid_to = '2026-12-31' where account_id = %s",
            (f["id"],),
        )
    hold_id = ops(
        tenant,
        "select public.place_account_hold(%s, %s, 'dispute', 'litige (test)', %s, 'contestation')",
        str(uuid.uuid4()),
        f["id"],
        evidence(tenant, f["id"]),
    )
    ops(
        tenant, "select public.lift_account_hold(%s, %s, 'litige clos')", str(uuid.uuid4()), hold_id
    )
    with psycopg.connect(DB) as conn:
        placed, lifted = conn.execute(
            """select (started_at at time zone 'Europe/Paris')::date, (ended_at at time zone 'Europe/Paris')::date
               from public.account_hold where id = %s""",
            (hold_id,),
        ).fetchone() or (None, None)
    later = _load_one(f["id"])
    assert later.facts is not None
    assert later.facts.owners == ()  # not a professional: no category assumed
    assert later.facts.party_public_body is True
    assert later.facts.servicing_end == date(2026, 12, 31)
    (hold,) = later.facts.holds
    assert lifted is not None
    assert (hold.kind, hold.placed_on, hold.lifted_on) == ("dispute", placed, lifted)
    item = f["items"]["F-O"]
    proof = evidence(tenant, f["id"])
    with psycopg.connect(DB) as conn, conn.transaction():
        conn.execute(
            """insert into public.contract_terms (organization_id, client_organization_id, portfolio_id, account_id,
                 claim_item_id, terms, evidence_document_id, source, reason)
               select a.organization_id, a.client_organization_id, a.portfolio_id, a.id, %s,
                      '{"seller_included": ["b2b_flat_indemnity"]}', %s, 'ops', 'une facture (test)'
               from public.account a where a.id = %s""",
            (item, proof, f["id"]),
        )
    blocked = _load_one(f["id"])
    assert {(b.reason, b.item_id) for b in blocked.blocked} == {("contract_terms_item_scope", item)}
    undated = _file(
        tenant,
        f"U-{uuid.uuid4().hex[:6]}",
        date(2026, 4, 15),
        [("F-U", 100_000, None, date(2026, 4, 1))],
    )
    assert {(b.reason, b.item_id) for b in _load_one(undated["id"]).blocked} == {
        ("invoice_issue_date_missing", undated["items"]["F-U"])
    }
    # an entry after as_of: in the facts (the replay stops at `through`), not in the ledger's figures at as_of
    with psycopg.connect(DB) as conn, conn.transaction():
        post(
            conn,
            EntryDraft(
                organization_id=uuid.UUID(str(tenant["servicer"])),
                entry_type=EntryType.ADJUSTMENT,
                effective_date=date(2026, 11, 20),
                idempotency_key=f"later:{f['id']}",
                lines=(
                    Line(
                        Book.DEBTOR_RECEIVABLE,
                        5_000,
                        "EUR",
                        uuid.UUID(item),
                        Component("principal"),
                    ),
                    Line(Book.OWNER_CLAIM, -5_000, "EUR", component=Component("principal")),
                ),
                account_id=uuid.UUID(f["id"]),
                reason="correction (test)",
            ),
        )
    assert _load_one(f["id"], as_of=date(2026, 10, 31)).ledger["principal"] == 100_000
    assert _load_one(f["id"], as_of=date(2026, 11, 20)).ledger["principal"] == 105_000


def test_the_loader_takes_the_portfolio_s_cgv_and_the_file_s_own_claim_policy() -> None:
    """A portfolio's own CGV before the client's, from its first day (an invoice issued that day takes it); a file's
    own claim policy from its first version, the portfolio's before it; a file of credit notes only takes the CGV
    of their issue dates."""
    tenant = bank_tenant()
    mandate, doc = _mandate(tenant)
    f = _file(
        tenant,
        f"S-{uuid.uuid4().hex[:6]}",
        date(2026, 4, 15),
        [("F-S", 100_000, date(2026, 3, 2), date(2026, 4, 1))],
    )
    _cgv(tenant, doc, date(2026, 1, 1), "no_clause")
    with psycopg.connect(DB) as conn, conn.transaction():
        conn.execute(
            """insert into public.creditor_terms (client_organization_id, portfolio_id, applies_to_invoices_issued_from,
                 penalty_clause, cgv_rate_percent, evidence_document_id, reason)
               values (%s, %s, '2026-03-02', 'cgv_rate', '10', %s, 'CGV du portefeuille (test)')""",
            (tenant["client"], tenant["portfolio"], doc),
        )
    _policy(tenant, mandate, doc, date(2026, 1, 1))
    with psycopg.connect(DB) as conn, conn.transaction():
        conn.execute(
            """insert into public.claim_policy (mandate_id, portfolio_id, account_id, version, effective_from,
                 claimed_components, pre_cutoff, mandate_clause_ref, evidence_document_id, reason)
               values (%s, %s, %s, 1, '2026-06-01', array['late_penalty'], 'from_servicing_start', 'art. 9',
                       %s, 'le dossier (test)')""",
            (mandate, tenant["portfolio"], f["id"], doc),
        )
    loaded = _load_one(f["id"])
    assert loaded.blocked == () and loaded.facts is not None
    terms = loaded.facts.creditor_terms
    assert terms is not None and (terms.penalty_clause, terms.cgv_rate_percent) == (
        "cgv_rate",
        "10.000000",
    )
    assert [
        (p.effective_from, sorted(p.claimed), p.pre_cutoff) for p in loaded.facts.claim_policies
    ] == [
        (date(2026, 6, 1), ["late_penalty"], "from_servicing_start"),
        (date(2026, 1, 1), ["b2b_flat_indemnity", "late_penalty"], "from_legal_start"),
    ]
    notes = _file(
        tenant,
        f"AV-{uuid.uuid4().hex[:6]}",
        date(2026, 4, 15),
        [("AV-1", 1_000, date(2026, 2, 1), None)],
        kinds={"AV-1": "credit_note"},
    )
    only_notes = _load_one(notes["id"])
    assert only_notes.facts is not None and only_notes.facts.creditor_terms is not None
    assert only_notes.facts.creditor_terms.penalty_clause == "no_clause"


def test_a_stored_pack_whose_content_does_not_hash_blocks_its_files() -> None:
    """pack_content_mismatch: a version whose stored content does not hash to its compute_sha256 is never replayed
    (rolled back: the committed versions stay as they are)."""
    _tenant, f = _example_3()
    with psycopg.connect(DB) as conn, conn.transaction(force_rollback=True):
        conn.execute(
            """insert into private.rule_pack_version (id, pack_code, effective_from, revision, schema_version, applies_by,
                 content, compute_sha256, document_sha256, source_path, indices, components)
               values (gen_random_uuid(), 'b2b_invoice.commercial_b2b', '2030-01-01', 1, 'rule-pack/1', 'accrual_day',
                       '{"schema": "rule-pack/1"}', repeat('f', 64), repeat('e', 64),
                       'worker/rule_packs/b2b_invoice.commercial_b2b/2030-01-01.r1.yaml', '{}', '{}')"""
        )
        loaded = engine_db.load(conn, [f["id"]], as_of=date(2026, 10, 31))[f["id"]]
    assert ("pack_content_mismatch", "b2b_invoice.commercial_b2b 2030-01-01 r1") in {
        (b.reason, b.detail) for b in loaded.blocked
    }


# -- the job's liveness (review round 1, UIO-5) ----------------------------------------------------------------------


def test_a_message_finding_a_run_under_way_queues_the_next_and_a_full_chunk_queues_the_rest() -> (
    None
):
    """A run under way (its servicer's session lock held elsewhere): the message is not dropped, the next one waits 5 s;
    a chunk read full (chunk = 2, three files dirty) queues the next message itself, the third file still dirty."""
    tenant, f = _example_3()
    g = _file(
        tenant,
        f"G2-{uuid.uuid4().hex[:6]}",
        date(2026, 4, 15),
        [("G-2", 100_000, date(2026, 3, 2), date(2026, 4, 1))],
    )
    h = _file(
        tenant,
        f"H2-{uuid.uuid4().hex[:6]}",
        date(2026, 4, 15),
        [("H-2", 100_000, date(2026, 3, 2), date(2026, 4, 1))],
    )
    _purge()
    org = str(tenant["servicer"])
    with psycopg.connect(DB, autocommit=True) as holder:
        holder.execute("select pg_advisory_lock(hashtext(%s))", (f"engine-summary:{org}",))
        try:
            assert _run(tenant) == 0
            with psycopg.connect(DB) as conn:
                waits = one(
                    conn,
                    """select count(*) from pgmq.q_engine
                       where message ->> 'organization_id' = %s and vt > now() + interval '3 seconds'""",
                    (org,),
                )
            assert waits == 1
        finally:
            holder.execute("select pg_advisory_unlock(hashtext(%s))", (f"engine-summary:{org}",))
    _purge()
    with psycopg.connect(DB) as conn, conn.transaction():
        conn.execute(
            "select private.engine_summary_mark(%s::uuid[])", ([f["id"], g["id"], h["id"]],)
        )
    with psycopg.connect(DB) as conn:
        conn.execute("select pgmq.purge_queue('engine')")
        conn.commit()
    assert _run(tenant, chunk=2) == 2
    with psycopg.connect(DB) as conn:
        assert (
            one(
                conn,
                "select count(*) from pgmq.q_engine where message ->> 'organization_id' = %s",
                (org,),
            )
            == 1
        )
        left = one(
            conn,
            "select count(distinct account_id) from private.engine_summary_dirty where organization_id = %s",
            (org,),
        )
    assert left == 1
    assert _run(tenant, chunk=2) == 1  # the rest, then nothing is queued
    with psycopg.connect(DB) as conn:
        assert (
            one(
                conn,
                "select count(*) from private.engine_summary_dirty where organization_id = %s",
                (org,),
            )
            == 0
        )


def test_facts_the_engine_refuses_block_that_file_only(monkeypatch: pytest.MonkeyPatch) -> None:
    """facts.check refusing one file's facts (a ValueError of the replay) blocks that file (`facts_refused`); the
    others of the chunk are computed."""
    tenant, f = _example_3()
    g = _file(
        tenant,
        f"FR-{uuid.uuid4().hex[:6]}",
        date(2026, 4, 15),
        [("FR-1", 100_000, date(2026, 3, 2), date(2026, 4, 1))],
    )
    real = replay

    def refusing(facts: Any, *args: Any, **kwargs: Any) -> Any:
        if facts.account_id == g["id"]:
            raise ValueError("a debtor's event tagged to one claim: E-1")
        return real(facts, *args, **kwargs)

    monkeypatch.setattr("collectoo_worker.jobs.engine.replay", refusing)
    _purge()
    with psycopg.connect(DB) as conn, conn.transaction():
        conn.execute("select private.engine_summary_mark(%s::uuid[])", ([f["id"], g["id"]],))
    assert _run(tenant) == 2
    bad, good = _summary(g["id"]), _summary(f["id"])
    assert (bad["status"], bad["total_minor"]) == ("blocked", None)
    assert bad["reasons"][0]["reason"] == "facts_refused"
    assert good["status"] == "ok" and good["total_minor"] is not None


# -- M3b-1 follow-up (plan docs/design/m3b-1-followup-plan.md §2; brief B4; founder question 25, default corrected
# 2026-12-04; OQ-62): the loader reads a bank payment's allocations at the earlier of its booking and value dates ------

PER_INVOICE = Path(__file__).parent / "golden" / "b2b_invoice" / "flat-indemnity-per-invoice.yaml"
BOOKED = date(2026, 6, 15)
VALUED = date(2026, 6, 5)


def _valued(
    tenant: dict[str, Any], credits: list[Any], prefix: str, day: date, value: date
) -> dict[str, str]:
    """A camt.053 statement of these credits booked on `day` and valued on `value` (ValDt), imported, matched and
    allocated; payment id per line."""
    entries = [
        replace(e, value_date=value)
        for e in credit_entries(credits, start=day, days=1, prefix=prefix)
    ]
    doc = make_doc(entries, iban=tenant["iban"], from_date=day, to_date=day, stmt_id=f"S-{prefix}")
    store = storage()
    target = upload(tenant, store, render_camt053(doc, "08"), name=f"{prefix}.xml")
    drain(store)
    with psycopg.connect(DB) as conn:
        rows = conn.execute(
            """select t.acct_svcr_ref, p.id::text, p.value_date from public.bank_transaction t
               join public.payment p on p.bank_transaction_id = t.id where t.statement_id = %s""",
            (target["statement_id"],),
        ).fetchall()
    assert {r[2] for r in rows} == {value}
    return {str(r[0]): str(r[1]) for r in rows}


def _per_invoice_file() -> tuple[dict[str, Any], dict[str, Any], str]:
    """flat-indemnity-per-invoice boarded: F-A, F-B, F-C (F-2026-201..203), the CGV « 3 fois le taux légal », a claim
    policy from our start; P-C (300,00 €) booked on F-C's due date, P-A (1 000,00 € on F-A) booked on 2026-06-15 and
    valued on 2026-06-05."""
    tenant = bank_tenant()
    mandate, doc = _mandate(tenant)
    f = _file(
        tenant,
        f"M-4000-{uuid.uuid4().hex[:6]}",
        date(2026, 4, 20),
        [
            ("F-2026-201", 100_000, date(2026, 4, 1), date(2026, 5, 1)),
            ("F-2026-202", 50_000, date(2026, 4, 15), date(2026, 5, 15)),
            ("F-2026-203", 30_000, date(2026, 5, 2), date(2026, 6, 1)),
        ],
    )
    _cgv(tenant, doc, date(2026, 1, 1), "legal_rate_multiple", multiple="3")
    _policy(tenant, mandate, doc, date(2026, 4, 20))
    statement(
        tenant,
        storage(),
        [credit(30_000, "REGLEMENT F-2026-203", rf=f["rf"])],
        "PIC",
        date(2026, 6, 1),
    )
    (paid,) = _valued(
        tenant, [credit(100_000, "REGLEMENT F-2026-201", rf=f["rf"])], "PIA", BOOKED, VALUED
    ).values()
    return tenant, f, paid


def _cash(account: str, as_of: date = date(2026, 12, 31)) -> list[tuple[date, int, date | None]]:
    loaded = _load_one(account, as_of)
    assert loaded.blocked == () and loaded.facts is not None
    return sorted(
        ((c.date, c.amount_minor, c.returned_on) for c in loaded.facts.cash if c.kind == "payment"),
        key=lambda c: (c[0], c[1], c[2] or date.max),  # a live allocation (no return) last
    )


def test_flat_indemnity_per_invoice_through_the_database_reads_the_payment_at_its_value_date() -> (
    None
):
    _tenant, f, paid = _per_invoice_file()
    as_of = date(2026, 7, 31)
    with psycopg.connect(DB) as conn:
        loaded = engine_db.load(conn, [f["id"]], as_of=as_of)[f["id"]]
        book = engine_db.book(conn)
        booked = one(conn, "select booking_date from public.payment where id = %s", (paid,))
    assert booked == BOOKED  # the ledger dates it at its booking date …
    assert loaded.blocked == () and loaded.facts is not None
    by_amount = {c.amount_minor: c for c in loaded.facts.cash}
    assert by_amount[100_000].date == VALUED  # … the engine at the earlier value date
    assert by_amount[30_000].date == date(2026, 6, 1)  # valued on its booking day: unchanged
    result = replay(loaded.facts, loaded.packs, book, through=as_of)
    text = PER_INVOICE.read_text(encoding="utf-8")
    for ref, item in (("F-A", "F-2026-201"), ("F-B", "F-2026-202"), ("F-C", "F-2026-203")):
        text = text.replace(f"item: {ref}", f"item: {f['items'][item]}")
    text = text.replace("cash: P-A", f"cash: {by_amount[100_000].id}").replace(
        "cash: P-C", f"cash: {by_amount[30_000].id}"
    )
    doc = yaml.safe_load(text)
    case = harness.parse_case(doc, name="flat-indemnity-per-invoice", claim_type="b2b_invoice")
    assert harness.compare(case, result) == []
    assert result.totals()["total"] == 59_624
    late = sum(ln.amount_minor for ln in result.lines if ln.item_id == f["items"]["F-2026-201"])
    assert late == 790  # 9,99 € at the booking date (test_engine_golden)
    # « à vérifier » on the card: the payment's two dates (the summary's notes)
    assert [(n.code, n.date, n.detail) for n in loaded.notes] == [
        ("payment_value_date", VALUED, "2026-06-15")
    ]


def test_the_summary_notes_a_payment_read_at_its_value_date() -> None:
    tenant, f, _paid = _per_invoice_file()
    assert _run(tenant) >= 1
    notes = _summary(f["id"])["notes"]
    assert {"code": "payment_value_date", "date": "2026-06-05", "detail": "2026-06-15"} in notes


def test_a_payment_a_file_hors_calcul_does_not_impute_is_noted_at_its_own_date() -> None:
    """M3b-4 review round 10 (new:hors-calcul-day-payment-called-posterieur): a payment booked on 2026-04-15, before our
    servicing start (2026-04-20), imputed once ops released it — the ledger dates the allocation on our start —, and one
    of 2026-05-04; a judgment of 2026-04-10: the summary's notes name each by its own date."""
    tenant = bank_tenant()
    mandate, doc = _mandate(tenant)
    f = _file(
        tenant,
        f"H-{uuid.uuid4().hex[:6]}",
        date(2026, 4, 20),
        [("F-2026-301", 100_000, date(2026, 3, 2), date(2026, 4, 1))],
    )
    _cgv(tenant, doc, date(2026, 1, 1), "legal_rate_multiple", multiple="3")
    _policy(tenant, mandate, doc, date(2026, 4, 20))
    store = storage()
    paid = {}
    for prefix, day in (("HCA", date(2026, 4, 15)), ("HCB", date(2026, 5, 4))):
        ids = statement(
            tenant, store, [credit(20_000, "REGLEMENT F-2026-301", rf=f["rf"])], prefix, day
        )
        (paid[prefix],) = ids.values()
    ops(
        tenant,
        "select public.allocate_payment(%s, %s, 'before_servicing_start', null, null, %s)",
        str(uuid.uuid4()),
        paid["HCA"],
        "solde du cédant vérifié",
    )
    drain(store)
    with psycopg.connect(DB) as conn:
        entries = {
            key: conn.execute(
                """select id::text, effective_date from public.ledger_entry
                   where payment_id = %s and entry_type = 'allocation'""",
                (payment,),
            ).fetchone()
            for key, payment in paid.items()
        }
    first, second = entries["HCA"], entries["HCB"]
    assert first is not None and second is not None
    assert (first[1], second[1]) == (date(2026, 4, 20), date(2026, 5, 4))
    _judgment(tenant, f["id"], "26/00301", date(2026, 4, 10))
    assert _run(tenant) >= 1
    s = _summary(f["id"])
    assert (s["status"], s["frozen_from"]) == ("hors_calcul", "2026-04-10")
    assert [n for n in s["notes"] if n["code"] == "allocation_outside_engine"] == [
        {
            "code": "allocation_outside_engine",
            "date": "2026-04-15",
            "detail": f"2026-04-10:2026-04-20:payment:{first[0]}",
        },
        {
            "code": "allocation_outside_engine",
            "date": "2026-05-04",
            "detail": f"2026-04-10:2026-05-04:payment:{second[0]}",
        },
    ]


def test_a_desimputed_payment_allocated_again_is_read_at_its_value_date_once() -> None:
    """« Désimputer » reverses at the allocation's own date (« never allocated »): the engine reads that allocation
    for no day; the payment allocated again (at its booking date, before any return) is read from its value date."""
    tenant, f, paid = _per_invoice_file()
    with psycopg.connect(DB) as conn:
        entries = [
            str(r[0])
            for r in conn.execute(
                "select id from public.ledger_entry where payment_id = %s and entry_type = 'allocation'",
                (paid,),
            ).fetchall()
        ]
    ops(
        tenant,
        "select public.reverse_allocation(%s, %s, %s, %s::uuid[], %s)",
        str(uuid.uuid4()),
        paid,
        f["id"],
        entries,
        "mauvaise imputation",
    )
    ops(
        tenant,
        "select public.allocate_payment(%s, %s, 'allocation_reversed', null, null, %s)",
        str(uuid.uuid4()),
        paid,
        "imputer de nouveau",
    )
    drain(storage())
    assert [c for c in _cash(f["id"]) if c[1] == 100_000] == [
        (VALUED, 100_000, VALUED),
        (VALUED, 100_000, None),
    ]
    assert [n.code for n in _load_one(f["id"], date(2026, 12, 31)).notes] == ["payment_value_date"]


def _returned(tenant: dict[str, Any], paid: str, back: date, amount: int) -> None:
    """The bank takes `amount` of the payment back on `back`; ops link the return (partial: left to ops) and allocate
    the rest again (« Imputer »)."""
    store = storage()
    with psycopg.connect(DB) as conn:
        e2e = str(one(conn, "select end_to_end_id from public.payment where id = %s", (paid,)))
        last = str(
            one(
                conn,
                """select id from public.bank_statement where bank_account_id = %s
                   order by created_at desc limit 1""",
                (tenant["bank"],),
            )
        )
    ref = f"T{uuid.uuid4().hex[:8].upper()}"
    import_entries(
        tenant, store, [return_entry(amount, e2e, ref, back)], day=back, opening=closing(last)
    )
    line = line_id(tenant, ref)
    api(
        tenant,
        "select public.link_debit(%s, %s, 'return', %s, null, '100000', 'retour partiel')",
        str(uuid.uuid4()),
        line,
        paid,
    )
    api(
        tenant,
        "select public.allocate_payment(%s, %s, 'partial_return', null, null, 'débiteur confirme')",
        str(uuid.uuid4()),
        paid,
    )
    drain(store)


def test_a_partial_bank_return_after_the_booking_keeps_its_date() -> None:
    """The return reverses the allocation at its own date (2026-06-25): the engine reads the payment from its value
    date to the return, then the rest from the return (its new allocation dated by the return, `not_before`)."""
    tenant, f, paid = _per_invoice_file()
    back = date(2026, 6, 25)
    _returned(tenant, paid, back, 40_000)
    with psycopg.connect(DB) as conn:
        rows = conn.execute(
            """select entry_type, effective_date, idempotency_key like 'return:%%' from public.ledger_entry
               where payment_id = %s and entry_type in ('allocation', 'reversal') order by posted_at""",
            (paid,),
        ).fetchall()
    assert [(r[0], r[1], r[2]) for r in rows] == [
        ("allocation", BOOKED, False),
        ("reversal", back, True),
        ("allocation", back, False),
    ]
    assert [c for c in _cash(f["id"]) if c[0] in (VALUED, back)] == [
        (VALUED, 100_000, back),
        (back, 60_000, None),
    ]


def test_a_bank_return_on_the_booking_day_keeps_the_new_allocation_at_the_booking_date() -> None:
    """A return dated on the booking day sets no `not_before`: the rest is allocated again AT the booking date, posted
    after the return — read at its ledger date, never at the value date (the money returned is not read twice)."""
    tenant, f, paid = _per_invoice_file()
    _returned(tenant, paid, BOOKED, 40_000)
    assert [c for c in _cash(f["id"]) if c[0] in (VALUED, BOOKED)] == [
        (VALUED, 100_000, BOOKED),
        (BOOKED, 60_000, None),
    ]


def test_a_reversal_of_an_allocation_under_another_key_blocks_the_file() -> None:
    """Only « désimputer » (`unalloc:`) and a bank return (`return:`) reverse an allocation; any other reversal is
    not guessed: the file is blocked (`ledger_unsupported`)."""
    _tenant, f, paid = _per_invoice_file()
    with psycopg.connect(DB) as conn, conn.transaction():
        entry = one(
            conn,
            "select id from public.ledger_entry where payment_id = %s and entry_type = 'allocation'",
            (paid,),
        )
        rev = one(
            conn,
            "select entry_id from private.ledger_reverse(%s, %s, 'test', %s)",
            (entry, f"manual:{uuid.uuid4()}", date(2026, 6, 20)),
        )
    loaded = _load_one(f["id"], date(2026, 12, 31))
    assert engine_db.Block("ledger_unsupported", f"reversal {rev}") in loaded.blocked
