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
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import psycopg
import pytest
import yaml
from allocation_helpers import credit, evidence, ops, statement
from debit_helpers import api, closing, import_entries, line_id, link_of, return_entry
from engine_helpers import carried_to
from integration_helpers import DB, as_user, one, ready_mandate, storage
from psycopg.types.json import Jsonb
from statement_helpers import bank_tenant, drain, upload
from stats_helpers import forget_statistics, frozen_statistics

from collectoo_worker import engine_db, golden, rate_tables
from collectoo_worker.engine import harness, rules
from collectoo_worker.engine.rates import RateBook
from collectoo_worker.engine.replay import Replay, replay
from collectoo_worker.engine.value_dates import Earlier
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
#: Claim-policy rows of several scopes, the chain the loader chooses and the days it counts (written by
#: hand; card.test.ts gives the same rows to the card's claimPolicyChain; brought down from M3b-2)
CHAIN_CASES = (
    Path(__file__).resolve().parents[2]
    / "apps"
    / "web"
    / "src"
    / "lib"
    / "calc"
    / "claim-policy-chain.fixture.json"
)
EXAMPLE_4 = Path(__file__).parent / "golden" / "b2c_invoice" / "pack-example-4.d1.yaml"
#: The pack lines public.account_calc_card gives (the card's fixture, worded by card.test.ts)
PACK_LINES = CHAIN_CASES.parent / "pack-limitation.fixture.json"
#: Review round 2: the inputs the fact form reads to state a consumer's notice (test_card_wiring writes it)
NOTICE_CASES = PACK_LINES.parent / "notice-effect.fixture.json"
#: Review round 11: the components each committed pack computes (test_card_wiring writes it)
PACK_COMPONENTS = PACK_LINES.parent / "pack-components.fixture.json"
#: M3b-1 follow-up verification: the golden cases of a waiver from origin, recorded through its command
WAIVERS = sorted(EXAMPLE_3.parent.glob("waiver-from-origin-*.yaml"))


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
    # review round 11 (new:before-start-line-states-components-the-pack-never-computes): the components the card names
    # before our start are the pack's, as the vitest's fixture lists them
    components = json.loads(PACK_COMPONENTS.read_text(encoding="utf-8"))
    assert (
        card["pack"]["components"] == components["b2c_invoice.consumer_b2c"] == ["legal_interest"]
    )
    # review round 2 (new:notice-effect-claim-policy-versions): what the form reads to state a notice on the days the
    # engine counts it, in the shape of the vitest's fixture (notice-effect.fixture.json)
    notices = json.loads(NOTICE_CASES.read_text(encoding="utf-8"))
    assert card["pack"]["pre_cutoff"] == notices[0]["pack"]["pre_cutoff"]
    [policy] = card["claim_policy"]
    assert set(policy) == set(notices[0]["pack"]["claim_policy"][0])
    assert (policy["effective_from"], policy["claimed_components"], policy["waiver_scope"]) == (
        "2026-03-01",
        ["legal_interest"],
        None,
    )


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


@pytest.mark.parametrize("emptied", ["pages_left", "vacuumed"])
def test_the_dirty_read_is_keyed_when_the_log_was_analysed_empty(emptied: str) -> None:
    """DBC-2: the log analysed while empty (its state between runs), then 40,000 marks of one servicer: the job's
    chunk read of another servicer's 4 marks, and of 2,000 of the 40,000, each read a few index entries per file and
    never the whole log (before: a nested loop ran the chunk's subquery once per mark — over 70 s).
    Both empty states autovacuum leaves (found in M3b-2's review round 2). Its deleted marks' pages still there
    (relpages > 0, reltuples = 0), the planner takes the log for one row and read the 4 marks through the stamp, the
    40,004 of the log (red on 44a7a03: 40,004 fetched); vacuumed, it read them by the files' index. Now the files'
    index carries the stamp (the read's order, no sort) and the chunk never sorts (pgTAP 053c, migration
    20261209090200)."""
    big, small, gone = str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4())

    def reads(conn: psycopg.Connection[Any]) -> tuple[int, int, int]:
        row = conn.execute(
            """select coalesce(seq_tup_read, 0), coalesce(idx_tup_fetch, 0),
                      (select coalesce(sum(pg_stat_get_xact_tuples_returned(i.indexrelid)), 0) from pg_index i
                       where i.indrelid = 'private.engine_summary_dirty'::regclass)
               from pg_stat_xact_user_tables where relid = 'private.engine_summary_dirty'::regclass"""
        ).fetchone()
        return (int(row[0]), int(row[1]), int(row[2])) if row else (0, 0, 0)

    with frozen_statistics("private.engine_summary_dirty") as admin:
        _purge()
        if emptied == "pages_left":
            admin.execute(
                """insert into private.engine_summary_dirty (stamp, account_id, organization_id)
                   select nextval('private.engine_summary_stamp'), gen_random_uuid(), %s
                   from generate_series(1, 1000)""",
                (gone,),
            )
            admin.execute("delete from private.engine_summary_dirty")
        else:
            admin.execute("vacuum private.engine_summary_dirty")
        admin.execute("analyze private.engine_summary_dirty")
        relpages, reltuples = admin.execute(
            "select relpages, reltuples from pg_class where oid = 'private.engine_summary_dirty'::regclass"
        ).fetchone() or (0, -1)
        assert reltuples == 0, reltuples
        if emptied == "pages_left":
            assert relpages > 0, relpages  # the planner takes the log for one row whatever it holds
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
                seq, fetched, entries = (a - b for a, b in zip(after, before, strict=True))
                assert seq == 0, (org, seq)
                # a mark per file (the planner may read a few index ends itself): never the other servicer's
                assert fetched <= files + 50, (org, fetched)
                assert entries <= files + 50, (org, entries)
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


def test_the_loader_drops_a_broader_version_from_the_file_s_first_day() -> None:
    """M3b-2 review round 5 (new:claim-policy-chain-same-day-scope-mutant-survives): a version number is
    per scope (claim_policy_version_uq), so the mandate's version 2 can start on the file's own first
    day: the loader keeps a broader scope's versions strictly before that day (`_policies`), never one
    from it — the card's claimPolicyChain has the same rows (card.test.ts « drops a broader
    scope's version from the specific scope's first day »)."""
    tenant = bank_tenant()
    mandate, doc = _mandate(tenant)
    f = _file(
        tenant,
        f"SD-{uuid.uuid4().hex[:6]}",
        date(2026, 3, 1),
        [("F-SD", 48_000, date(2026, 1, 10), date(2026, 2, 10))],
    )
    with psycopg.connect(DB) as conn, conn.transaction():
        for portfolio, account, version, start, claimed in (
            (None, None, 1, date(2026, 1, 1), ["legal_interest"]),
            (None, None, 2, date(2026, 3, 1), []),
            (tenant["portfolio"], f["id"], 1, date(2026, 3, 1), ["legal_interest"]),
        ):
            conn.execute(
                """insert into public.claim_policy (mandate_id, portfolio_id, account_id, version, effective_from,
                     claimed_components, pre_cutoff, mandate_clause_ref, evidence_document_id, reason)
                   values (%s, %s, %s, %s, %s, %s, 'from_servicing_start', 'art. 4.2', %s, 'même jour (test)')""",
                (mandate, portfolio, account, version, start, claimed, doc),
            )
    loaded = _load_one(f["id"])
    assert loaded.facts is not None
    assert sorted(
        (p.effective_from, p.version, sorted(p.claimed)) for p in loaded.facts.claim_policies
    ) == [(date(2026, 1, 1), 1, ["legal_interest"]), (date(2026, 3, 1), 1, ["legal_interest"])]


@pytest.mark.parametrize(
    "case",
    json.loads(CHAIN_CASES.read_text(encoding="utf-8")),
    ids=lambda c: str(c["case"]),
)
def test_the_loader_chooses_the_claim_policy_scopes_as_the_card_s_fixture_says(
    case: dict[str, Any],
) -> None:
    """M3b-2 review round 6 (new:claim-policy-chain-scope-mutants-survive, the loader's mutant L3):
    the file's own versions from its first day, the portfolio's strictly before it, the mandate's
    strictly before the first day kept so far (the portfolio's when earlier) — `_policies`. The rows
    of claim-policy-chain.fixture.json, which card.test.ts gives the card's claimPolicyChain, go in
    through the database: public.account_calc_card gives the card every scope's rows, the loader
    chooses the fixture's chain, and rules.claims (the replay's reading) counts the fixture's days
    from the day after the receipt.

    Review round 7: the card gives the rows in the fixture's order (`effective_from desc, version
    desc`, new:claim-policy-chain-card-row-order-mutant-survives), so card.test.ts reads them as the
    page does; rows go in in that order, a file's later version first (the loader's cutoff is the
    scope's earliest day, not its first row's: mutant L9); a waiver from origin goes in with its
    scope (mutant L7: the loader dropping it would count its days); on each `in_force` day from our
    start, rules.claims claims what the card shows in force (a waiver from origin applied)."""
    tenant = bank_tenant()
    mandate, doc = _mandate(tenant)
    start = date.fromisoformat(case["servicing_start"])
    f = _file(
        tenant,
        f"CH-{uuid.uuid4().hex[:6]}",
        start,
        [("F-CH", 48_000, date(2026, 1, 5), date(2026, 1, 10))],
    )
    scope = {
        "mandate": (None, None),
        "portfolio": (tenant["portfolio"], None),
        "account": (tenant["portfolio"], f["id"]),
    }
    with psycopg.connect(DB) as conn, conn.transaction():
        for r in case["rows"]:
            conn.execute(
                """insert into public.claim_policy (mandate_id, portfolio_id, account_id, version, effective_from,
                     claimed_components, pre_cutoff, waiver_scope, mandate_clause_ref, evidence_document_id, reason)
                   values (%s, %s, %s, %s, %s, %s, %s, %s, 'art. 4.2', %s, 'portées (test)')""",
                (
                    mandate,
                    *scope[r["scope"]],
                    r["version"],
                    r["effective_from"],
                    r["claimed_components"],
                    r.get("pre_cutoff", "from_servicing_start"),
                    r.get("waiver_scope"),
                    doc,
                ),
            )
    with psycopg.connect(DB) as conn, conn.transaction():
        as_user(conn, tenant["staff"], "aal2")
        card = one(conn, "select public.account_calc_card(%s)", (f["id"],))
    shape = ("scope", "version", "effective_from", "claimed_components", "waiver_scope")
    assert [tuple(p[k] for k in shape) for p in card["claim_policy"]] == [
        tuple(r.get(k) for k in shape) for r in case["rows"]
    ]
    # review round 8: a row may say `from_legal_start` (a waiver's never raises, rules.claims)
    assert [p["pre_cutoff"] for p in card["claim_policy"]] == [
        r.get("pre_cutoff", "from_servicing_start") for r in case["rows"]
    ]
    loaded = _load_one(f["id"])
    assert loaded.blocked == () and loaded.facts is not None
    first = {(r["scope"], r["version"]): r for r in case["rows"]}
    assert len(first) == len(case["rows"])  # a loaded version names its row
    chain = sorted(loaded.facts.claim_policies, key=lambda p: (p.effective_from, p.version))
    got = [(first[(p.scope, p.version)], sorted(p.claimed)) for p in chain]
    assert [p.effective_from.isoformat() for p in chain] == [r["effective_from"] for r, _ in got]
    assert [[r["scope"], r["version"]] for r, _ in got] == case["chain"]
    assert all(claimed == sorted(r["claimed_components"]) for r, claimed in got)
    pre_cutoff = golden.pack_for(golden.read_case(EXAMPLE_3)).content.get("pre_cutoff")
    claimed = rules.claims(
        loaded.facts.claim_policies, loaded.facts.servicing_start, pre_cutoff, ()
    )
    components = sorted({c for r in case["rows"] for c in r["claimed_components"]})
    for day_text, _scope, _version, in_force in case["in_force"]:
        on = date.fromisoformat(day_text)
        if on >= loaded.facts.servicing_start:
            assert [c for c in components if claimed(c, on)] == in_force, day_text
    day, as_of = (
        date.fromisoformat(case["receipt"]) + timedelta(days=1),
        date.fromisoformat(case["as_of"]),
    )
    counted: list[list[str]] = []
    while day < as_of:
        if claimed("legal_interest", day):
            if counted and counted[-1][1] == day.isoformat():
                counted[-1][1] = (day + timedelta(days=1)).isoformat()
            else:
                counted.append([day.isoformat(), (day + timedelta(days=1)).isoformat()])
        day += timedelta(days=1)
    assert counted == case["counted"]
    # each loaded version with its row's scope and waiver (review round 7), a waiver from a date
    # never loaded as one from origin (review round 8, mutant LD3), its `pre_cutoff` as recorded
    assert [(p.scope, p.waiver_scope, p.pre_cutoff) for p in chain] == [
        (r["scope"], r.get("waiver_scope"), r.get("pre_cutoff", "from_servicing_start"))
        for r, _ in got
    ]


def _servicer_admin(tenant: dict[str, Any]) -> str:
    """An admin of the servicer: public.set_claim_policy is an admin's command (at aal2)."""
    user = uuid.uuid4()
    with psycopg.connect(DB) as conn, conn.transaction():
        conn.execute(
            "insert into auth.users (id, email, aud, role) values (%s, %s, 'authenticated', 'authenticated')",
            (user, f"{user}@s.test"),
        )
        conn.execute(
            "insert into public.membership (user_id, organization_id, role) values (%s, %s, 'admin')",
            (user, tenant["servicer"]),
        )
    return str(user)


@pytest.mark.parametrize("path", WAIVERS, ids=lambda p: str(p.stem))
def test_a_b2b_file_s_waiver_from_origin_recorded_through_its_command_equals_its_golden_case(
    path: Path,
) -> None:
    """M3b-1 follow-up verification (new:waiver-from-origin-misses-later-dated-versions,
    new:waiver-from-origin-pre-cutoff-raises-days-before-start): the golden case's file through the
    database — its invoice of 10 000,00 € under « 3 fois le taux légal », our start 2026-03-01, its own
    claim-policy versions (fixture rows: the command makes a version prospective), then its waiver
    from origin through public.set_claim_policy, which dates it from the first version and accepts any
    `pre_cutoff`. The loader keeps the waiver's scope; the replay equals the golden case to the cent.

    Through the job, today: the command marks the file by itself; the waiver never raises what the
    summary said before it (76d82c6: 10 711,37 -> 11 313,88 € for the shape « never raises »), and a
    waiver of everything leaves the invoice alone (76d82c6: 10 814,56 €)."""
    doc_yaml = yaml.safe_load(path.read_text(encoding="utf-8"))
    given = doc_yaml["inputs"]
    [invoice] = given["items"]
    *versions, waiver = given["claim_policy"]
    assert waiver["waiver"] == "from_origin" and waiver["version"] == len(versions) + 1
    assert waiver["from"] == versions[0]["from"]  # as the command dates it
    tenant = bank_tenant()
    mandate, doc = _mandate(tenant)
    f = _file(
        tenant,
        f"M-WO-{uuid.uuid4().hex[:6]}",
        given["account"]["servicing_start"],
        [(invoice["id"], 1_000_000, invoice["issue_date"], invoice["due_date"])],
    )
    _cgv(tenant, doc, date(2026, 1, 1), "legal_rate_multiple", multiple="3")
    with psycopg.connect(DB) as conn, conn.transaction():
        for version, v in enumerate(versions, start=1):
            conn.execute(
                """insert into public.claim_policy (mandate_id, portfolio_id, account_id, version, effective_from,
                     claimed_components, pre_cutoff, mandate_clause_ref, evidence_document_id, reason)
                   values (%s, %s, %s, %s, %s, %s, %s, 'art. 4.2', %s, 'le dossier (test)')""",
                (
                    mandate,
                    tenant["portfolio"],
                    f["id"],
                    version,
                    v["from"],
                    v["claimed"],
                    v.get("pre_cutoff", "from_servicing_start"),
                    doc,
                ),
            )
    _run(tenant)
    before = _summary(f["id"])
    assert (before["status"], before["principal_minor"]) == ("ok", 1_000_000)
    admin = _servicer_admin(tenant)
    pre_cutoff = waiver.get("pre_cutoff", "from_servicing_start")
    with psycopg.connect(DB) as conn, conn.transaction():
        as_user(conn, admin, "aal2")
        conn.execute(
            "select public.set_claim_policy(%s, %s, %s, %s, null, %s, %s, 'from_origin', null, 'art. 8', %s,"
            " %s, 'renonciation (test)')",
            (
                str(uuid.uuid4()),
                mandate,
                tenant["portfolio"],
                f["id"],
                waiver["claimed"],
                pre_cutoff,
                doc,
                len(versions),
            ),
        )
    as_of = doc_yaml["as_of"]
    with psycopg.connect(DB) as conn:
        loaded = engine_db.load(conn, [f["id"]], as_of=as_of)[f["id"]]
        book = engine_db.book(conn)
    assert loaded.blocked == () and loaded.facts is not None
    got = max(loaded.facts.claim_policies, key=lambda p: p.version)
    assert (got.version, got.scope, got.waiver_scope, got.effective_from, got.pre_cutoff) == (
        waiver["version"],
        "account",
        "from_origin",
        waiver["from"],
        pre_cutoff,
    )
    assert sorted(got.claimed) == sorted(waiver["claimed"])
    result = replay(loaded.facts, loaded.packs, book, through=as_of)
    case = harness.parse_case(
        yaml.safe_load(
            path.read_text(encoding="utf-8").replace(invoice["id"], f["items"][invoice["id"]])
        ),
        name=path.stem,
        claim_type="b2b_invoice",
    )
    assert harness.compare(case, result) == []
    assert golden.run_case(path).diffs == []
    # through the job: the command marked the file; the summary is the engine's, and never higher
    assert _marks(f["id"]) >= 1
    _run(tenant)
    after = _summary(f["id"])
    assert (after["status"], after["principal_minor"]) == ("ok", 1_000_000)
    figures = [(s["interest_minor"], s["indemnity_minor"]) for s in (before, after)]
    if path.stem == "waiver-from-origin-never-raises-before-start":
        assert figures[1] == figures[0] and figures[0][0] > 46_840 and figures[0][1] == 0
    else:
        # what the waiver takes: the €40, and every penalty or none (removes-one keeps the penalties)
        assert (figures[0][1], figures[1][1]) == (4_000, 0)
        if waiver["claimed"] == []:
            assert figures[1][0] == 0 < figures[0][0] and after["total_minor"] == 1_000_000
        elif pre_cutoff == "from_servicing_start":
            assert 0 < figures[1][0] < figures[0][0]
        else:
            assert figures[1][0] == figures[0][0]


def test_a_portfolio_s_waiver_from_origin_lowers_a_file_with_its_own_earlier_version() -> None:
    """M3b-1 follow-up verification, second round (new:portfolio-waiver-from-origin-dropped-when-the-file-has-
    its-own-earlier-version), the verifier's probe: the mandate claims the penalties and the €40 from 2026-01-01,
    the portfolio's version 1 the same from 2026-06-01, and one file's own version 1 nothing from that day; our
    start 2026-03-01, an invoice of 10 000,00 € due 2026-04-30 under « 3 fois le taux légal ». Before any waiver
    the file owes, for the days the mandate's version governs, 31 days of May at 3 times 2,62 % on 365
    (1 000 000 x 786 / 10 000 x 31 / 365 = 6 675,6 cents: 66,76 €) and 40,00 €: 10 106,76 €.

    The portfolio then waives everything from origin through public.set_claim_policy, which dates it 2026-06-01:
    the principal alone is left, on this file as on its neighbour without a version of its own (98b9bac:
    10 106,76 € still, its loader dropping the waiver). And the file's own waiver, version 2 from that same day
    like the portfolio's, changes nothing and blocks nothing."""
    tenant = bank_tenant()
    mandate, doc = _mandate(tenant)
    own, neighbour = (
        _file(
            tenant,
            f"PW-{uuid.uuid4().hex[:6]}",
            date(2026, 3, 1),
            [("F-PW", 1_000_000, date(2026, 2, 28), date(2026, 4, 30))],
        )["id"]
        for _ in range(2)
    )
    _cgv(tenant, doc, date(2026, 1, 1), "legal_rate_multiple", multiple="3")
    both = ["late_penalty", "b2b_flat_indemnity"]
    with psycopg.connect(DB) as conn, conn.transaction():
        for portfolio, account, start, claimed in (
            (None, None, date(2026, 1, 1), both),
            (tenant["portfolio"], None, date(2026, 6, 1), both),
            (tenant["portfolio"], own, date(2026, 6, 1), []),
        ):
            conn.execute(
                """insert into public.claim_policy (mandate_id, portfolio_id, account_id, version, effective_from,
                     claimed_components, pre_cutoff, mandate_clause_ref, evidence_document_id, reason)
                   values (%s, %s, %s, 1, %s, %s, 'from_servicing_start', 'art. 4.2', %s, 'portées (test)')""",
                (mandate, portfolio, account, start, claimed, doc),
            )

    def figures(account: str) -> tuple[Any, ...]:
        keys = ("status", "principal_minor", "interest_minor", "indemnity_minor", "total_minor")
        return tuple(_summary(account)[k] for k in keys)

    _run(tenant)
    assert figures(own) == ("ok", 1_000_000, 6_676, 4_000, 1_010_676)
    assert figures(neighbour)[2] > 6_676 and figures(neighbour)[3] == 4_000
    admin = _servicer_admin(tenant)
    for account in (None, own):
        with psycopg.connect(DB) as conn, conn.transaction():
            as_user(conn, admin, "aal2")
            conn.execute(
                "select public.set_claim_policy(%s, %s, %s, %s, null, '{}', 'from_servicing_start', 'from_origin',"
                " null, 'art. 8', %s, 1, 'renonciation (test)')",
                (str(uuid.uuid4()), mandate, tenant["portfolio"], account, doc),
            )
        assert _marks(own) >= 1  # the command marked the file
        _run(tenant)
        for f in (own, neighbour):
            assert figures(f) == ("ok", 1_000_000, 0, 0, 1_000_000)
    with psycopg.connect(DB) as conn:
        dated = conn.execute(
            "select effective_from, version from public.claim_policy where mandate_id = %s and waiver_scope = 'from_origin'",
            (mandate,),
        ).fetchall()
    assert dated == [(date(2026, 6, 1), 2)] * 2


def test_a_waiver_from_origin_recorded_through_its_command_lowers_a_version_dated_after_it() -> (
    None
):
    """M3b-2 review round 7 (new:waiver-from-origin-dated-at-first-version-misses-later-dated-versions;
    new:loader-policies-mutants-survive, mutant L7): example 4's consumer file with its own claim
    policy, version 1 from 2026-01-01 and version 2 from 2026-05-01 claiming legal interest (fixture
    rows: the command makes a version prospective), then a waiver from origin claiming nothing,
    recorded through public.set_claim_policy, which dates it from the file's first version
    (2026-01-01, pgTAP 051) as version 3. The card gives the waiver as the command stored it; the
    loader keeps its scope; the waiver lowers version 2, dated after it, so the replay counts no
    day: 480,00 € and the note `not_claimed`. On 65ae754 version 2 counted its days from 2026-05-01:
    48000 x 262/10000 x 61/365 = 383 568/1 825 = 210,17… -> 2,10 and 48000 x 275/10000 x 91/365 =
    24 024/73 = 329,09… -> 3,29, 485,39 €; the loader dropping the waiver's scope (L7) does the
    same."""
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
    with psycopg.connect(DB) as conn, conn.transaction():
        for version, start in ((1, date(2026, 1, 1)), (2, date(2026, 5, 1))):
            conn.execute(
                """insert into public.claim_policy (mandate_id, portfolio_id, account_id, version, effective_from,
                     claimed_components, pre_cutoff, mandate_clause_ref, evidence_document_id, reason)
                   values (%s, %s, %s, %s, %s, array['legal_interest'], 'from_servicing_start', 'art. 4.2', %s,
                           'le dossier (test)')""",
                (mandate, tenant["portfolio"], f["id"], version, start, doc),
            )
    ops(
        tenant,
        "select public.record_account_event(%s, %s, 'formal_notice', %s, %s, %s, null, null)",
        str(uuid.uuid4()),
        f["id"],
        date(2026, 3, 20),
        json.dumps({"sent_on": "2026-03-17", "received_on": "2026-03-20", "method": "lrar"}),
        evidence(tenant, f["id"]),
    )
    admin = _servicer_admin(tenant)
    with psycopg.connect(DB) as conn, conn.transaction():
        as_user(conn, admin, "aal2")
        conn.execute(
            "select public.set_claim_policy(%s, %s, %s, %s, null, %s, 'from_servicing_start', 'from_origin', null,"
            " 'art. 8', %s, 2, 'renonciation (test)')",
            (str(uuid.uuid4()), mandate, tenant["portfolio"], f["id"], [], doc),
        )
        card = one(conn, "select public.account_calc_card(%s)", (f["id"],))
    assert [
        (p["version"], p["effective_from"], p["claimed_components"], p["waiver_scope"], p["scope"])
        for p in card["claim_policy"]
    ] == [
        (2, "2026-05-01", ["legal_interest"], None, "account"),
        (3, "2026-01-01", [], "from_origin", "account"),
        (1, "2026-01-01", ["legal_interest"], None, "account"),
    ]
    as_of = date(2026, 9, 30)
    with psycopg.connect(DB) as conn:
        loaded = engine_db.load(conn, [f["id"]], as_of=as_of)[f["id"]]
        book = engine_db.book(conn)
    assert loaded.blocked == () and loaded.facts is not None
    result = replay(loaded.facts, loaded.packs, book, through=as_of)
    assert [x for x in result.lines if x.component == "legal_interest"] == []
    assert result.totals()["total"] == 48_000
    assert ("not_claimed", f["items"]["FAC-2026-480"]) in {
        (n.code, n.item_id) for n in result.notes
    }
    assert sorted(
        (p.version, p.effective_from, sorted(p.claimed), p.waiver_scope, p.scope)
        for p in loaded.facts.claim_policies
    ) == [
        (1, date(2026, 1, 1), ["legal_interest"], None, "account"),
        (2, date(2026, 5, 1), ["legal_interest"], None, "account"),
        (3, date(2026, 1, 1), [], "from_origin", "account"),
    ]


#: Review round 8: the golden cases of a waiver from origin's `pre_cutoff`, by (the file's versions'
#: `pre_cutoff`, the waiver's): it never raises, it lowers, it keeps.
WAIVER_PRE_CUTOFF = {
    "never-raises": (("from_servicing_start",), "from_legal_start", 48_749),
    "lowers": (("from_legal_start", "from_legal_start"), "from_servicing_start", 48_749),
    "keeps": (("from_legal_start", "from_legal_start"), "from_legal_start", 48_884),
}


@pytest.mark.parametrize("shape", sorted(WAIVER_PRE_CUTOFF))
def test_a_waiver_from_origin_recorded_through_its_command_never_raises_the_days_before_our_start(
    shape: str,
) -> None:
    """M3b-2 review round 8 (new:waiver-from-origin-pre-cutoff-raises-days-before-start): the
    verifier's file through the database — our start 2026-03-01, an invoice of 480,00 € due
    2026-01-10, a notice received 2026-01-20 through its command; the file's versions (fixture rows:
    the command makes a version prospective) from 2026-01-01 and, for two shapes, 2026-02-01, all
    claiming legal interest; then a waiver from origin still claiming it, recorded through
    public.set_claim_policy, which dates it from the file's first version and accepts any
    `pre_cutoff`. A waiver only lowers (design §5.2):
    - « never-raises »: version 1 from our start only, the waiver `from_legal_start`: 487,49 €, as
      without the waiver (4e8e780: 488,84 €, the days from 2026-01-21 counted:
      48000 x 262/10000 x 161/365 = 1 012 368/1 825 = 554,72… → 5,55 instead of 48000 x 262/10000 x
      122/365 = 767 136/1 825 = 420,34… → 4,20);
    - « lowers »: both versions `from_legal_start`, the waiver `from_servicing_start`: version 2, in
      force at our start, loses its days before it, 487,49 € (4e8e780: 488,84 €);
    - « keeps »: every one `from_legal_start`: 488,84 €.
    Each equals its golden case (pack-claim-policy-waiver-<shape>-before-start) to the cent."""
    versions, waiver_pre, total = WAIVER_PRE_CUTOFF[shape]
    tenant = bank_tenant()
    mandate, doc = _mandate(tenant)
    f = _file(
        tenant,
        f"E-480-{uuid.uuid4().hex[:6]}",
        date(2026, 3, 1),
        [("FAC-R", 48_000, date(2026, 1, 5), date(2026, 1, 10))],
        claim_type="b2c_invoice",
        regime="consumer_b2c",
    )
    with psycopg.connect(DB) as conn, conn.transaction():
        for version, pre in enumerate(versions, start=1):
            conn.execute(
                """insert into public.claim_policy (mandate_id, portfolio_id, account_id, version, effective_from,
                     claimed_components, pre_cutoff, mandate_clause_ref, evidence_document_id, reason)
                   values (%s, %s, %s, %s, %s, array['legal_interest'], %s, 'art. 4.2', %s, 'le dossier (test)')""",
                (mandate, tenant["portfolio"], f["id"], version, date(2026, version, 1), pre, doc),
            )
    ops(
        tenant,
        "select public.record_account_event(%s, %s, 'formal_notice', %s, %s, %s, null, null)",
        str(uuid.uuid4()),
        f["id"],
        date(2026, 1, 20),
        json.dumps({"sent_on": "2026-01-17", "received_on": "2026-01-20", "method": "lrar"}),
        evidence(tenant, f["id"]),
    )
    admin = _servicer_admin(tenant)
    with psycopg.connect(DB) as conn, conn.transaction():
        as_user(conn, admin, "aal2")
        conn.execute(
            "select public.set_claim_policy(%s, %s, %s, %s, null, %s, %s, 'from_origin', null, 'art. 8', %s,"
            " %s, 'renonciation (test)')",
            (
                str(uuid.uuid4()),
                mandate,
                tenant["portfolio"],
                f["id"],
                ["legal_interest"],
                waiver_pre,
                doc,
                len(versions),
            ),
        )
    as_of = date(2026, 9, 30)
    with psycopg.connect(DB) as conn:
        loaded = engine_db.load(conn, [f["id"]], as_of=as_of)[f["id"]]
        book = engine_db.book(conn)
    assert loaded.blocked == () and loaded.facts is not None
    waiver = max(loaded.facts.claim_policies, key=lambda p: p.version)
    assert (waiver.waiver_scope, waiver.effective_from, waiver.pre_cutoff) == (
        "from_origin",
        date(2026, 1, 1),
        waiver_pre,
    )
    result = replay(loaded.facts, loaded.packs, book, through=as_of)
    assert result.totals()["total"] == total
    (notice,) = loaded.facts.events
    path = Path(__file__).parent / "golden" / "b2c_invoice"
    path /= f"pack-claim-policy-waiver-{shape}-before-start.yaml"
    text = path.read_text(encoding="utf-8")
    item = yaml.safe_load(text)["inputs"]["items"][0]["id"]
    text = text.replace(item, f["items"]["FAC-R"]).replace(
        f"id: {_golden_notice_id(text)}", f"id: {notice.id}"
    )
    case = harness.parse_case(yaml.safe_load(text), name=path.stem, claim_type="b2c_invoice")
    assert harness.compare(case, result) == []


def _golden_notice_id(text: str) -> str:
    """The golden case's notice id."""
    return str(yaml.safe_load(text)["inputs"]["events"][0]["id"])


def test_the_loader_reads_no_other_portfolio_s_claim_policy() -> None:
    """M3b-2 review round 7 (new:loader-policies-mutants-survive, mutant L8): a mandate can hold
    several portfolios (pgTAP 051's P3); a policy of another portfolio of the same mandate never
    applies to this file — neither in the loader's chain nor on the card (public.account_calc_card
    reads the file's portfolio's rows and the mandate's)."""
    tenant = bank_tenant()
    mandate, doc = _mandate(tenant)
    f = _file(
        tenant,
        f"P2-{uuid.uuid4().hex[:6]}",
        date(2026, 1, 1),
        [("F-P2", 48_000, date(2026, 1, 5), date(2026, 1, 10))],
    )
    with psycopg.connect(DB) as conn, conn.transaction():
        other = one(
            conn,
            "insert into public.portfolio (organization_id, client_organization_id, name) values (%s, %s, 'P2')"
            " returning id",
            (tenant["servicer"], tenant["client"]),
        )
        conn.execute("update public.portfolio set mandate_id = %s where id = %s", (mandate, other))
        for portfolio, start, claimed in (
            (tenant["portfolio"], date(2026, 1, 1), ["legal_interest"]),
            (other, date(2026, 2, 1), []),
        ):
            conn.execute(
                """insert into public.claim_policy (mandate_id, portfolio_id, version, effective_from,
                     claimed_components, pre_cutoff, mandate_clause_ref, evidence_document_id, reason)
                   values (%s, %s, 1, %s, %s, 'from_servicing_start', 'art. 4.2', %s, 'portefeuilles (test)')""",
                (mandate, portfolio, start, claimed, doc),
            )
    with psycopg.connect(DB) as conn, conn.transaction():
        as_user(conn, tenant["staff"], "aal2")
        card = one(conn, "select public.account_calc_card(%s)", (f["id"],))
    assert [(p["scope"], p["effective_from"]) for p in card["claim_policy"]] == [
        ("portfolio", "2026-01-01")
    ]
    loaded = _load_one(f["id"])
    assert loaded.blocked == () and loaded.facts is not None
    assert [(p.effective_from, sorted(p.claimed)) for p in loaded.facts.claim_policies] == [
        (date(2026, 1, 1), ["legal_interest"])
    ]
    assert [p.scope for p in loaded.facts.claim_policies] == ["portfolio"]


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


# -- M3b-1 follow-up (plan docs/design/m3b-1-followup-plan.md §2, §10; brief B4; founder question 25, default corrected
# 2026-12-04; OQ-62): the loader's facts read every payment at its ledger date (the booking-date reading); with a payment
# the value date counts earlier, `Loaded.earlier` reads it there, and the job uses that reading only if it claims no more
# on the calculation date (review rounds 5 and 6, `value_dates.choose`) -----------------------------------------------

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


def _per_invoice_file(c_valued: date | None = None) -> tuple[dict[str, Any], dict[str, Any], str]:
    """flat-indemnity-per-invoice boarded: F-A, F-B, F-C (F-2026-201..203), the CGV « 3 fois le taux légal », a claim
    policy from our start; P-C (300,00 €) booked on F-C's due date (valued on `c_valued` when given), P-A (1 000,00 € on
    F-A) booked on 2026-06-15 and valued on 2026-06-05."""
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
    c_paid = [credit(30_000, "REGLEMENT F-2026-203", rf=f["rf"])]
    if c_valued is None:
        statement(tenant, storage(), c_paid, "PIC", date(2026, 6, 1))
    else:
        _valued(tenant, c_paid, "PIC", date(2026, 6, 1), c_valued)
    (paid,) = _valued(
        tenant, [credit(100_000, "REGLEMENT F-2026-201", rf=f["rf"])], "PIA", BOOKED, VALUED
    ).values()
    return tenant, f, paid


def _cash(account: str, as_of: date = date(2026, 12, 31)) -> list[tuple[date, int, date | None]]:
    """The payments of the file's earlier-date reading (its booking-date one when it has none)."""
    loaded = _load_one(account, as_of)
    assert loaded.blocked == () and loaded.facts is not None
    facts = loaded.earlier or loaded.facts
    return sorted(
        ((c.date, c.amount_minor, c.returned_on) for c in facts.cash if c.kind == "payment"),
        key=lambda c: (c[0], c[1], c[2] or date.max),  # a live allocation (no return) last
    )


def _job_replay(loaded: engine_db.Loaded, as_of: date) -> Replay:
    """The file as engine.summary replays it (`jobs.engine._replay`): the reading used, its notes."""
    with psycopg.connect(DB) as conn:
        book = engine_db.book(conn)
    return engine_job._replay(loaded, book, as_of)


def _notes(result: Replay) -> list[tuple[str, date | None, str]]:
    return [(n.code, n.date, n.detail) for n in result.notes if n.code.startswith("payment_")]


def test_flat_indemnity_per_invoice_through_the_database_reads_the_payment_at_its_value_date() -> (
    None
):
    _tenant, f, paid = _per_invoice_file()
    as_of = date(2026, 7, 31)
    with psycopg.connect(DB) as conn:
        loaded = engine_db.load(conn, [f["id"]], as_of=as_of)[f["id"]]
        book = engine_db.book(conn)
        booked = one(conn, "select booking_date from public.payment where id = %s", (paid,))
    assert booked == BOOKED  # the ledger dates it at its booking date, as the facts do …
    assert loaded.blocked == () and loaded.facts is not None and loaded.earlier is not None
    assert {c.amount_minor: c.date for c in loaded.facts.cash}[100_000] == BOOKED
    by_amount = {c.amount_minor: c for c in loaded.earlier.cash}
    assert by_amount[100_000].date == VALUED  # … the earlier-date reading at the value date
    assert by_amount[30_000].date == date(2026, 6, 1)  # valued on its booking day: unchanged
    assert loaded.moved == (Earlier(VALUED, BOOKED, VALUED, "value"),)
    result = _job_replay(loaded, as_of)  # it claims no more on the calculation date: used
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
    assert _notes(result) == [("payment_value_date", VALUED, "2026-06-15:2026-06-05:value")]
    at_booking = replay(loaded.facts, loaded.packs, book, through=as_of)
    assert result.totals()["total"] < at_booking.totals()["total"]


def test_the_summary_notes_a_payment_read_at_its_value_date() -> None:
    tenant, f, _paid = _per_invoice_file()
    assert _run(tenant) >= 1
    notes = _summary(f["id"])["notes"]
    assert {
        "code": "payment_value_date",
        "date": "2026-06-05",
        "detail": "2026-06-15:2026-06-05:value",
    } in notes


def test_the_summary_notes_each_payment_read_at_its_value_date() -> None:
    """Review round 7 (surviving mutant V15: the job passing `loaded.moved[:1]`): with P-C valued on 2026-05-29 too,
    the loader moves both payments and the job's summary notes both, by the day counted (the figures:
    test_engine_value_date's test_the_job_notes_every_payment_counted_at_its_value_date)."""
    tenant, f, _paid = _per_invoice_file(c_valued=date(2026, 5, 29))
    assert [(x.day, x.booking) for x in _load_one(f["id"], date(2026, 12, 31)).moved] == [
        (date(2026, 5, 29), date(2026, 6, 1)),
        (VALUED, BOOKED),
    ]
    assert _run(tenant) >= 1
    notes = [(n["code"], n["date"], n["detail"]) for n in _summary(f["id"])["notes"]]
    assert [n for n in notes if n[0].startswith("payment_")] == [
        ("payment_value_date", "2026-05-29", "2026-06-01:2026-05-29:value"),
        ("payment_value_date", "2026-06-05", "2026-06-15:2026-06-05:value"),
    ]


def test_a_payment_a_file_hors_calcul_does_not_impute_is_noted_at_its_own_date() -> None:
    """M3b-4 review round 10 (new:hors-calcul-day-payment-called-posterieur): a payment booked on 2026-04-15, before our
    servicing start (2026-04-20), imputed once ops released it — the ledger dates the allocation on our start —, one
    of 2026-05-04 and one booked on 2026-05-12, valued on 2026-05-08; a judgment of 2026-04-10: the summary's notes
    name each by its own (earlier) date."""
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
    (paid["HCC"],) = _valued(
        tenant,
        [credit(20_000, "REGLEMENT F-2026-301", rf=f["rf"])],
        "HCC",
        date(2026, 5, 12),
        date(2026, 5, 8),
    ).values()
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
    first, second, third = entries["HCA"], entries["HCB"], entries["HCC"]
    assert first is not None and second is not None and third is not None
    assert (first[1], second[1], third[1]) == (
        date(2026, 4, 20),
        date(2026, 5, 4),
        date(2026, 5, 12),
    )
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
        {
            "code": "allocation_outside_engine",
            "date": "2026-05-08",
            "detail": f"2026-04-10:2026-05-08:payment:{third[0]}",
        },
    ]
    # not imputed, so never said counted at its value date or at its booking date either
    assert [
        n for n in s["notes"] if n["code"] in {"payment_value_date", "payment_booking_date"}
    ] == []


def test_a_desimputed_payment_allocated_again_is_read_at_its_value_date_once() -> None:
    """« Désimputer » reverses at the allocation's own date (« never allocated »): that allocation is never moved and
    is live for no day; the payment allocated again (at its booking date, before any return) is read from its value
    date in the earlier-date reading, named once."""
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
        (VALUED, 100_000, None),
        (BOOKED, 100_000, BOOKED),
    ]
    assert _load_one(f["id"], date(2026, 12, 31)).moved == (
        Earlier(VALUED, BOOKED, VALUED, "value"),
    )


def _returned(
    tenant: dict[str, Any], paid: str, back: date, amount: int, left: int = 100_000
) -> None:
    """The bank takes `amount` of the payment back on `back`; ops link the return (partial: left to ops; `left` what
    the payment still had) and allocate the rest again (« Imputer »)."""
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
        "select public.link_debit(%s, %s, 'return', %s, null, %s, 'retour partiel')",
        str(uuid.uuid4()),
        line,
        paid,
        str(left),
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


# -- review round 1 (F1): a netting the ledger applied before allocating a payment ------------------------------------

NETTING = (
    Path(__file__).parent / "golden" / "b2b_invoice" / "netting-between-value-and-booking.yaml"
)
NETTED = date(2026, 6, 10)


def _netted_file(
    netted: date = NETTED, due_b: date = date(2026, 5, 15)
) -> tuple[dict[str, Any], dict[str, Any]]:
    """netting-between-value-and-booking boarded: F-A, F-B (due `due_b`), the credit note AV-C (issued `netted`),
    the CGV « 3 fois le taux légal », a claim policy from our start; AV-C applied to F-A by ops (its proposal:
    `netted`)."""
    tenant = bank_tenant()
    mandate, doc = _mandate(tenant)
    f = _file(
        tenant,
        f"M-4100-{uuid.uuid4().hex[:6]}",
        date(2026, 4, 20),
        [
            ("F-2026-301", 100_000, date(2026, 4, 1), date(2026, 5, 1)),
            ("F-2026-302", 50_000, date(2026, 4, 15), due_b),
            ("AV-2026-303", -20_000, netted, None),
        ],
        kinds={"AV-2026-303": "credit_note"},
    )
    _cgv(tenant, doc, date(2026, 1, 1), "legal_rate_multiple", multiple="3")
    _policy(tenant, mandate, doc, date(2026, 4, 20))
    proposal = dict(ops(tenant, "select public.account_detail(%s)", f["id"])["proposal"])
    assert proposal["netting_date"] == netted.isoformat()
    ops(
        tenant,
        "select public.apply_credit_note(%s, %s, %s)",
        str(uuid.uuid4()),
        f["id"],
        proposal["proposal_key"],
    )
    return tenant, f


def _ledger_rows(account: str) -> list[tuple[str, date, str, int]]:
    """(entry type, date, item ref, amount) of the file's receivable lines but the opening, in posting order."""
    with psycopg.connect(DB) as conn:
        return [
            (str(r[0]), r[1], str(r[2]), int(r[3]))
            for r in conn.execute(
                """select e.entry_type, e.effective_date, i.ref, p.amount_minor
                   from public.ledger_entry e join public.ledger_posting p on p.entry_id = e.id
                   join public.ledger_account la on la.id = p.ledger_account_id and la.book = 'debtor_receivable'
                   join public.claim_item i on i.id = la.claim_item_id
                   where e.account_id = %s and e.entry_type <> 'adjustment' order by e.posted_at, i.ref""",
                (account,),
            ).fetchall()
        ]


def _names(f: dict[str, Any]) -> dict[str, str]:
    return {
        "F-A": f["items"]["F-2026-301"],
        "F-B": f["items"]["F-2026-302"],
        "AV-C": f["items"]["AV-2026-303"],
    }


def _as_golden(path: Path, f: dict[str, Any], loaded: engine_db.Loaded) -> harness.Case:
    """The golden case `path` with the file's item and cash ids."""
    assert loaded.facts is not None
    ids = {c.kind: c.id for c in loaded.facts.cash}
    text = path.read_text(encoding="utf-8")
    for ref, item in _names(f).items():
        text = text.replace(f"item: {ref},", f"item: {item},")
    text = text.replace("cash: N\n", f"cash: {ids['netting']}\n").replace(
        "cash: P\n", f"cash: {ids['payment']}\n"
    )
    doc = yaml.safe_load(text)
    return harness.parse_case(doc, name=str(doc["case"]), claim_type="b2b_invoice")


def test_a_payment_valued_before_a_netting_the_ledger_applied_first_is_read_at_its_value_date() -> (
    None
):
    """P (1 300,00 €) booked 2026-06-15 and valued 2026-06-05, allocated by the ledger after AV-C was applied to F-A on
    2026-06-10: the engine reads P on its value date and keeps AV-C's 200,00 € of F-A from 06-10 (review round 2;
    round 1 read P on 06-10, after the netting, 92,12 €) — no item below zero, the golden case to the cent, 90,80 €
    (93,44 € at the booking date; 93,05 € with F-A at -200,00 € before round 1)."""
    tenant, f = _netted_file()
    (_paid,) = _valued(
        tenant, [credit(130_000, "REGLEMENT", rf=f["rf"])], "PNA", BOOKED, VALUED
    ).values()
    assert _ledger_rows(f["id"]) == [
        ("netting", NETTED, "AV-2026-303", 20_000),
        ("netting", NETTED, "F-2026-301", -20_000),
        ("allocation", BOOKED, "F-2026-301", -80_000),
        ("allocation", BOOKED, "F-2026-302", -50_000),
    ]
    loaded = _load_one(f["id"], date(2026, 7, 31))
    assert loaded.blocked == () and loaded.facts is not None and loaded.earlier is not None
    assert sorted((c.kind, c.date, c.amount_minor) for c in loaded.earlier.cash) == [
        ("netting", NETTED, 0),
        ("payment", VALUED, 130_000),
    ]
    result = _job_replay(loaded, date(2026, 7, 31))
    assert _notes(result) == [("payment_value_date", VALUED, "2026-06-15:2026-06-05:value")]
    assert harness.compare(_as_golden(NETTING, f, loaded), result) == []
    assert result.totals()["total"] == 9_080
    assert {k: v for k, v in result.balances.items() if v < 0} == {}
    end = _job_replay(_load_one(f["id"], date(2026, 12, 31)), date(2026, 12, 31))
    assert {k: v for k, v in end.balances.items() if v < 0} == {}
    assert end.totals()["total"] == 9_389  # 96,64 € at the booking date


def test_a_payment_valued_before_a_netting_dated_after_its_booking_is_read_at_its_value_date() -> (
    None
):
    """Review round 2 (new:netting-bound-overrides-value-date): the credit note issued on 2026-06-20, AV-C applied to
    F-A on its proposal's date (06-20, after P's booking) before P is imported: the ledger allocates P on 06-15 to F-A
    800,00 € (what AV-C leaves, I6) and F-B 500,00 €. The engine reads P on its value date, noted (round 1: on its
    booking date, no note, 93,88 € and 97,08 €), and keeps AV-C's 200,00 € of F-A from 06-20: F-A owes 200,00 € from
    06-05 to 06-20, 20000 x 786/10000 x 15/365 = 4716/73 → 0,65 €; F-B as in netting-between-value-and-booking: 91,23 €
    on 07-31, 94,32 € on 12-31."""
    late = date(2026, 6, 20)
    tenant, f = _netted_file(late)
    _valued(tenant, [credit(130_000, "REGLEMENT", rf=f["rf"])], "PNC", BOOKED, VALUED)
    assert _ledger_rows(f["id"]) == [
        ("netting", late, "AV-2026-303", 20_000),
        ("netting", late, "F-2026-301", -20_000),
        ("allocation", BOOKED, "F-2026-301", -80_000),
        ("allocation", BOOKED, "F-2026-302", -50_000),
    ]
    with psycopg.connect(DB) as conn:
        book = engine_db.book(conn)
    for as_of, total in ((date(2026, 7, 31), 9_123), (date(2026, 12, 31), 9_432)):
        loaded = _load_one(f["id"], as_of)
        assert loaded.blocked == () and loaded.earlier is not None
        assert sorted((c.kind, c.date) for c in loaded.earlier.cash) == [
            ("netting", late),
            ("payment", VALUED),
        ]
        result = engine_job._replay(loaded, book, as_of)
        assert _notes(result) == [("payment_value_date", VALUED, "2026-06-15:2026-06-05:value")]
        assert {k: v for k, v in result.balances.items() if v < 0} == {}
        assert result.totals()["total"] == total
        (paid,) = [c for c in result.cash if c.kind == "payment"]
        assert {(x.item_id, x.component): x.amount_minor for x in paid.lines}[
            (f["items"]["F-2026-301"], "principal")
        ] == 80_000


RETURNED = (
    Path(__file__).parent
    / "golden"
    / "b2b_invoice"
    / "netting-returned-between-value-and-booking.yaml"
)


def test_a_netting_taken_back_before_the_booking_reads_the_file_at_its_booking_dates() -> None:
    """Review rounds 2 and 5 (new:reversed-netting-bounds-and-reserves): AV-C applied to F-A on 2026-06-10, the netting
    taken back on 06-12 by the service role (no product path does), then P (booked 06-15, valued 06-05) allocated by
    ops (F-A 1 000,00 €, F-B 300,00 €). Read at its value date, P claims more from 07-24 (51,12 € on 08-31): the job
    reads the file at its booking dates, the card says why, and the golden case
    netting-returned-between-value-and-booking holds to the cent, 49,39 € (round 2 read P at the netting's return,
    48,74 €)."""
    back = date(2026, 6, 12)
    tenant, f = _netted_file(due_b=date(2026, 9, 30))
    with psycopg.connect(DB) as conn, conn.transaction():
        netting = one(
            conn,
            "select id from public.ledger_entry where account_id = %s and entry_type = 'netting'",
            (f["id"],),
        )
        conn.execute(
            "select entry_id from private.ledger_reverse(%s, %s, 'test', %s)",
            (netting, f"test:{uuid.uuid4()}", back),
        )
    (paid,) = _valued(
        tenant, [credit(130_000, "REGLEMENT", rf=f["rf"])], "PNR", BOOKED, VALUED
    ).values()
    with psycopg.connect(DB) as conn:
        status, reason = conn.execute(
            "select status, review_reason from public.payment where id = %s", (paid,)
        ).fetchone() or (None, None)
    if status != "allocated":  # AV-C proposed again: ops allocate without it
        ops(
            tenant,
            "select public.allocate_payment(%s, %s, %s, null, null, %s)",
            str(uuid.uuid4()),
            paid,
            reason,
            "sans l'avoir",
        )
        drain(storage())
    assert [r for r in _ledger_rows(f["id"]) if r[0] == "allocation"] == [
        ("allocation", BOOKED, "F-2026-301", -100_000),
        ("allocation", BOOKED, "F-2026-302", -30_000),
    ]
    as_of = date(2026, 8, 31)
    loaded = _load_one(f["id"], as_of)
    assert loaded.blocked == () and loaded.facts is not None and loaded.earlier is not None
    assert sorted((c.kind, c.date, c.returned_on) for c in loaded.facts.cash) == [
        ("netting", NETTED, back),
        ("payment", BOOKED, None),
    ]
    assert [(c.kind, c.date) for c in loaded.earlier.cash if c.kind == "payment"] == [
        ("payment", VALUED)
    ]
    result = _job_replay(loaded, as_of)
    assert _notes(result) == [("payment_booking_date", as_of, "1:5112:4939:EUR:0")]
    assert harness.compare(_as_golden(RETURNED, f, loaded), result) == []
    assert result.totals()["total"] == 4_939


def test_a_forward_returned_before_the_allocation_leaves_it_at_the_value_date() -> None:
    """Review round 2 (surviving mutant O14): only the bank return of an ALLOCATION marks the allocations made after it
    (`private.engine_payment_dates`, `a.entry_type = 'allocation'`), whose money the engine may already have read from
    the value date. A payment first forwarded to the client, the forward undone by a bank return keyed `return:` on the
    booking day (as `private.debit_post_rows` undoes a forward; posted here by the service role), then assigned to the
    file and allocated at its booking date: no allocation of it was read before, so it is read at its value date (with
    the forward's return counted, it stayed at its booking date)."""
    tenant = bank_tenant()
    _mandate(tenant)
    f = _file(
        tenant,
        f"M-4300-{uuid.uuid4().hex[:6]}",
        date(2026, 4, 20),
        [("F-2026-401", 100_000, date(2026, 4, 1), date(2026, 5, 1))],
    )
    (paid,) = _valued(tenant, [credit(40_000, "VIREMENT DIVERS")], "PFW", BOOKED, VALUED).values()
    with psycopg.connect(DB) as conn, conn.transaction():
        status, servicer = conn.execute(
            "select status, organization_id from public.payment where id = %s", (paid,)
        ).fetchone() or (None, None)
        assert status == "unmatched"
        conn.execute("select private.ledger_post_set_begin()")
        conn.execute(
            """insert into pg_temp._lps_entry (entry_no, organization_id, entry_type, effective_date, idempotency_key,
                 client_organization_id, payment_id, source_type, source_id, reason)
               values (1, %s, 'forward', %s, %s, %s, %s, 'payment', %s, 'Reversement sans imputation : test')""",
            (servicer, BOOKED, f"forward:{paid}:test", tenant["client"], paid, paid),
        )
        conn.execute(
            """insert into pg_temp._lps_line (entry_no, line_no, book, amount_minor, currency)
               values (1, 1, 'unallocated_payment', 40000, 'EUR'), (1, 2, 'client_payable', -40000, 'EUR')"""
        )
        forward = one(conn, "select entry_id from private.ledger_post_set()")
        conn.execute(
            "select entry_id from private.ledger_reverse(%s, %s, %s, %s)",
            (
                forward,
                f"return:{uuid.uuid4()}:{forward}",
                "Reversement annulé : paiement retourné par la banque",
                BOOKED,
            ),
        )
    ops(
        tenant,
        "select public.assign_payment(%s, %s, %s, null, %s)",
        str(uuid.uuid4()),
        paid,
        json.dumps([{"account_id": f["id"]}]),
        "bon dossier",
    )
    drain(storage())
    with psycopg.connect(DB) as conn:
        rows = conn.execute(
            """select entry_type, effective_date, idempotency_key like 'return:%%' from public.ledger_entry
               where payment_id = %s and entry_type in ('forward', 'allocation', 'reversal') order by posted_at""",
            (paid,),
        ).fetchall()
        dates = conn.execute(
            "select first_return from private.engine_payment_dates(%s::uuid[])", ([paid],)
        ).fetchall()
    assert [(r[0], r[1], r[2]) for r in rows] == [
        ("forward", BOOKED, False),
        ("reversal", BOOKED, True),
        ("allocation", BOOKED, False),
    ]
    assert dates == [(None,)]  # a forward's return is no allocation's
    loaded = _load_one(f["id"], date(2026, 12, 31))
    assert loaded.blocked == () and loaded.earlier is not None
    assert [(c.kind, c.date) for c in loaded.earlier.cash] == [("payment", VALUED)]
    assert loaded.moved == (Earlier(VALUED, BOOKED, VALUED, "value"),)


def test_a_payment_booked_before_a_netting_the_ledger_applied_first_leaves_it_its_lines() -> None:
    """P booked on 2026-06-08 (no value date), imported after ops applied AV-C to F-A on 2026-06-10: the ledger's
    allocation at 06-08 kept AV-C's 200,00 € of F-A (min over t ≥ D, I6); so does the replay, which used to pay F-A in
    full and leave it at -200,00 €."""
    tenant, f = _netted_file()
    early = date(2026, 6, 8)
    statement(tenant, storage(), [credit(130_000, "REGLEMENT", rf=f["rf"])], "PNB", early)
    assert [r for r in _ledger_rows(f["id"]) if r[0] == "allocation"] == [
        ("allocation", early, "F-2026-301", -80_000),
        ("allocation", early, "F-2026-302", -50_000),
    ]
    loaded = _load_one(f["id"], date(2026, 12, 31))
    assert loaded.blocked == () and loaded.facts is not None
    assert (loaded.earlier, loaded.moved) == (None, ())
    with psycopg.connect(DB) as conn:
        book = engine_db.book(conn)
    result = replay(loaded.facts, loaded.packs, book, through=date(2026, 12, 31))
    assert {k: v for k, v in result.balances.items() if v < 0} == {}
    (paid,) = [c for c in result.cash if c.kind == "payment"]
    assert (
        paid.date,
        {(x.item_id, x.component): x.amount_minor for x in paid.lines}[
            (f["items"]["F-2026-301"], "principal")
        ],
    ) == (early, 80_000)


def test_a_second_bank_return_leaves_the_allocation_made_after_the_first_at_the_booking_date() -> (
    None
):
    """Review round 1 (F2): the payment's FIRST bank return of an allocation decides. 250,00 € returned on the booking
    day, the rest (750,00 €) allocated again at the booking date after it; 250,00 € returned again on 06-20, the rest
    (500,00 €) allocated from that return. The second allocation, posted after the first return, is read at its
    ledger date, never at the value date: on no day does the engine hold more of the payment than its 1 000,00 €
    (with the last return deciding instead, 1 750,00 € from 06-05 to 06-15)."""
    tenant, f, paid = _per_invoice_file()
    again = date(2026, 6, 20)
    _returned(tenant, paid, BOOKED, 25_000)
    _returned(tenant, paid, again, 25_000, left=75_000)
    with psycopg.connect(DB) as conn:
        rows = conn.execute(
            """select entry_type, effective_date, idempotency_key like 'return:%%' from public.ledger_entry
               where payment_id = %s and entry_type in ('allocation', 'reversal') order by posted_at""",
            (paid,),
        ).fetchall()
    assert [(r[0], r[1], r[2]) for r in rows] == [
        ("allocation", BOOKED, False),
        ("reversal", BOOKED, True),
        ("allocation", BOOKED, False),
        ("reversal", again, True),
        ("allocation", again, False),
    ]
    cash = [c for c in _cash(f["id"]) if c[0] >= VALUED]
    assert cash == [(VALUED, 100_000, BOOKED), (BOOKED, 75_000, again), (again, 50_000, None)]
    for k in range(40):
        day = VALUED + timedelta(days=k)
        held = [a for d, a, back in cash if d <= day and (back is None or back > day)]
        assert sum(held) <= 100_000, (day, held)


def test_a_reversed_direct_payment_and_netting_are_returned_at_their_reversal_s_date() -> None:
    """Review round 1 (F3): a direct payment (made to the client, on its statement) and a netting, each reversed, are
    returned at the reversal's date — never applied for ever (the loader maps every reversal of one, whatever its
    key)."""
    tenant, f = _netted_file()
    doc = evidence(tenant, f["id"])
    api(
        tenant,
        "select public.record_direct_payment(%s, %s, '{}'::uuid[], '10000', '2026-07-01', %s, 'relevé client')",
        str(uuid.uuid4()),
        f["id"],
        doc,
    )
    drain(storage())
    with psycopg.connect(DB) as conn, conn.transaction():
        direct = one(
            conn,
            "select entry_id from public.direct_payment where account_id = %s and status = 'posted'",
            (f["id"],),
        )
        netting = one(
            conn,
            "select id from public.ledger_entry where account_id = %s and entry_type = 'netting'",
            (f["id"],),
        )
        for entry, day in ((netting, date(2026, 7, 20)), (direct, date(2026, 7, 25))):
            conn.execute(
                "select entry_id from private.ledger_reverse(%s, %s, 'test', %s)",
                (entry, f"test:{uuid.uuid4()}", day),
            )
    loaded = _load_one(f["id"], date(2026, 12, 31))
    assert loaded.blocked == () and loaded.facts is not None
    assert sorted((c.kind, c.date, c.returned_on) for c in loaded.facts.cash) == [
        ("direct_payment", date(2026, 7, 1), date(2026, 7, 25)),
        ("netting", NETTED, date(2026, 7, 20)),
    ]


# -- review rounds 3 and 5 (new:bank-return-of-another-payment-between-value-and-booking): other cash taken back, a
# correction raising an item ------------------------------------------------------------------------------------------

PAID_BACK = (
    Path(__file__).parent
    / "golden"
    / "b2b_invoice"
    / "payment-returned-between-value-and-booking.yaml"
)
Q_BACK = date(2026, 6, 10)
RETURNED_AT_BOOKING = (
    Path(__file__).parent / "golden" / "b2b_invoice" / "returned-payment-read-at-booking.yaml"
)
AHEAD_OF_RETURN = (
    Path(__file__).parent
    / "golden"
    / "b2b_invoice"
    / "payment-ahead-of-cash-returned-after-booking.yaml"
)
AHEAD_OF_RETURNED_BEFORE = (
    Path(__file__).parent
    / "golden"
    / "b2b_invoice"
    / "payment-ahead-of-cash-returned-before-booking.yaml"
)


def _risen_file(
    more: tuple[tuple[str, int, date, date], ...] = (),
) -> tuple[dict[str, Any], dict[str, Any]]:
    """payment-returned-between-value-and-booking boarded: F-A (due 2026-05-01), F-B (due 09-30), the CGV « 3 fois
    le taux légal », a claim policy from our start; with `more` invoices."""
    tenant = bank_tenant()
    mandate, doc = _mandate(tenant)
    f = _file(
        tenant,
        f"M-4500-{uuid.uuid4().hex[:6]}",
        date(2026, 4, 20),
        [
            ("F-2026-301", 100_000, date(2026, 4, 1), date(2026, 5, 1)),
            ("F-2026-302", 50_000, date(2026, 4, 15), date(2026, 9, 30)),
            *more,
        ],
    )
    _cgv(tenant, doc, date(2026, 1, 1), "legal_rate_multiple", multiple="3")
    _policy(tenant, mandate, doc, date(2026, 4, 20))
    return tenant, f


def _paid_after(tenant: dict[str, Any], f: dict[str, Any], prefix: str) -> str:
    """P, 1 300,00 € booked 2026-06-15 and valued 06-05, allocated (by ops if the matcher asks)."""
    (paid,) = _valued(
        tenant, [credit(130_000, "REGLEMENT", rf=f["rf"])], prefix, BOOKED, VALUED
    ).values()
    with psycopg.connect(DB) as conn:
        status, reason = conn.execute(
            "select status, review_reason from public.payment where id = %s", (paid,)
        ).fetchone() or (None, None)
    if status != "allocated":
        ops(
            tenant,
            "select public.allocate_payment(%s, %s, %s, null, null, %s)",
            str(uuid.uuid4()),
            paid,
            reason,
            "imputer",
        )
        drain(storage())
    return paid


def _q_taken_back(tenant: dict[str, Any], f: dict[str, Any], prefix: str) -> str:
    """Q, 300,00 € booked and valued 2026-05-20, allocated on F-A, taken back by the bank on 06-10 (a camt return,
    linked automatically: `return:`)."""
    (q,) = _valued(
        tenant,
        [credit(30_000, "REGLEMENT", rf=f["rf"])],
        prefix,
        date(2026, 5, 20),
        date(2026, 5, 20),
    ).values()
    with psycopg.connect(DB) as conn:
        e2e = str(one(conn, "select end_to_end_id from public.payment where id = %s", (q,)))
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
        tenant,
        storage(),
        [return_entry(30_000, e2e, ref, Q_BACK)],
        day=Q_BACK,
        opening=closing(last),
    )
    assert link_of(line_id(tenant, ref)) == ("return", q, None, "auto")
    return q


def _read_risen(
    f: dict[str, Any], as_of: date, note: tuple[str, date | None, str]
) -> tuple[engine_db.Loaded, int]:
    """The file loaded at `as_of`: P at its booking date in the facts, at its value date in the earlier-date reading;
    the job reads the file at its booking dates, the earlier date claiming more on `as_of` (the card's `note`); its
    total."""
    loaded = _load_one(f["id"], as_of)
    assert loaded.blocked == () and loaded.facts is not None and loaded.earlier is not None
    for facts, day in ((loaded.facts, BOOKED), (loaded.earlier, VALUED)):
        (paid,) = [c for c in facts.cash if c.kind == "payment" and c.returned_on is None]
        assert paid.date == day
    result = _job_replay(loaded, as_of)
    assert _notes(result) == [note]
    return loaded, result.totals()["total"]


def test_another_payment_s_bank_return_before_the_booking_reads_the_file_at_its_booking_dates() -> (
    None
):
    """Review rounds 3 and 5 (new:bank-return-of-another-payment-between-value-and-booking): Q, 300,00 € booked
    2026-05-20, allocated on F-A, taken back by the bank on 06-10 (a camt return, linked automatically: `return:`);
    then P (booked 06-15, valued 06-05) allocated to F-A 1 000,00 € and F-B 300,00 €. Read at its value date, inside
    Q, P claims more from 06-15 (304,69 € on 08-31): the job reads the file at its booking dates, the card says why,
    and the golden case payment-returned-between-value-and-booking holds to the cent: 248,32 € (round 3 read P at
    Q's return, 247,24 €)."""
    tenant, f = _risen_file()
    q = _q_taken_back(tenant, f, "PRQ")
    paid = _paid_after(tenant, f, "PRP")
    with psycopg.connect(DB) as conn:
        rows = conn.execute(
            """select e.payment_id::text, e.entry_type, e.effective_date, i.ref, p.amount_minor
               from public.ledger_entry e join public.ledger_posting p on p.entry_id = e.id
               join public.ledger_account la on la.id = p.ledger_account_id and la.book = 'debtor_receivable'
               join public.claim_item i on i.id = la.claim_item_id
               where e.account_id = %s and e.entry_type in ('allocation', 'reversal')
               order by e.posted_at, i.ref""",
            (f["id"],),
        ).fetchall()
    assert [tuple(r) for r in rows] == [
        (q, "allocation", date(2026, 5, 20), "F-2026-301", -30_000),
        (q, "reversal", Q_BACK, "F-2026-301", 30_000),
        (paid, "allocation", BOOKED, "F-2026-301", -100_000),
        (paid, "allocation", BOOKED, "F-2026-302", -30_000),
    ]
    as_of = date(2026, 8, 31)
    loaded, total = _read_risen(f, as_of, ("payment_booking_date", as_of, "1:30469:24832:EUR:0"))
    assert loaded.facts is not None
    assert sorted((c.kind, c.date, c.returned_on) for c in loaded.facts.cash) == [
        ("payment", date(2026, 5, 20), Q_BACK),
        ("payment", BOOKED, None),
    ]
    ids = {c.returned_on is None: c.id for c in loaded.facts.cash}
    text = PAID_BACK.read_text(encoding="utf-8")
    for ref_, item in (("F-A", "F-2026-301"), ("F-B", "F-2026-302")):
        text = text.replace(f"item: {ref_},", f"item: {f['items'][item]},")
    text = text.replace("cash: Q\n", f"cash: {ids[False]}\n").replace(
        "cash: P\n", f"cash: {ids[True]}\n"
    )
    doc = yaml.safe_load(text)
    case = harness.parse_case(doc, name=str(doc["case"]), claim_type="b2b_invoice")
    assert harness.compare(case, _job_replay(loaded, as_of)) == []
    assert total == 24_832


def test_a_direct_payment_taken_back_before_the_booking_reads_the_file_at_its_booking_dates() -> (
    None
):
    """Review rounds 3 and 5: a direct payment of 300,00 € (made to the client on 2026-05-20, on its statement) taken
    back on 06-10 by the service role (no product path does), then P (booked 06-15, valued 06-05): as with Q's bank
    return, the file is read at its booking dates, the card says why — 248,32 € (round 3: 247,24 €)."""
    tenant, f = _risen_file()
    api(
        tenant,
        "select public.record_direct_payment(%s, %s, '{}'::uuid[], '30000', '2026-05-20', %s, 'relevé client')",
        str(uuid.uuid4()),
        f["id"],
        evidence(tenant, f["id"]),
    )
    drain(storage())
    with psycopg.connect(DB) as conn, conn.transaction():
        direct = one(
            conn,
            "select entry_id from public.direct_payment where account_id = %s and status = 'posted'",
            (f["id"],),
        )
        conn.execute(
            "select entry_id from private.ledger_reverse(%s, %s, 'test', %s)",
            (direct, f"test:{uuid.uuid4()}", Q_BACK),
        )
    _paid_after(tenant, f, "PDP")
    loaded, total = _read_risen(
        f, date(2026, 8, 31), ("payment_booking_date", date(2026, 8, 31), "1:30469:24832:EUR:0")
    )
    assert loaded.facts is not None
    assert sorted((c.kind, c.date, c.returned_on) for c in loaded.facts.cash) == [
        ("direct_payment", date(2026, 5, 20), Q_BACK),
        ("payment", BOOKED, None),
    ]
    assert total == 24_832


CALCULATION_DATE = (
    Path(__file__).parent
    / "golden"
    / "b2b_invoice"
    / "earlier-dates-claim-more-before-the-calculation-date.yaml"
)


def test_the_reading_is_chosen_on_the_calculation_date_through_the_database() -> None:
    """Review round 6 (new:booking-fallback-claims-more-today-than-the-earlier-date): the round-3 file with F-C,
    100,00 € due 2026-10-15 (golden earlier-dates-claim-more-before-the-calculation-date): Q taken back by its bank on
    06-10, then P booked 06-15 and valued 06-05. Read at P's value date the file claims more from 07-14 to 09-30 and
    less from 10-01 (F-B, paid before it falls due, owes no €40). Loaded on 08-31, the job reads it at its booking dates
    (351,13 € against 348,32 €, the card says so); on 12-31 at P's value date, and the golden case holds to the cent:
    398,99 € (round 5 read the booking dates there: 435,15 €)."""
    tenant, f = _risen_file((("F-2026-303", 10_000, date(2026, 9, 15), date(2026, 10, 15)),))
    q = _q_taken_back(tenant, f, "PCQ")
    paid = _paid_after(tenant, f, "PCP")
    assert [r for r in _ledger_rows(f["id"]) if r[0] == "allocation"] == [
        ("allocation", date(2026, 5, 20), "F-2026-301", -30_000),
        ("allocation", BOOKED, "F-2026-301", -100_000),
        ("allocation", BOOKED, "F-2026-302", -30_000),
    ]
    summer = date(2026, 8, 31)
    loaded = _load_one(f["id"], summer)
    result = _job_replay(loaded, summer)
    assert _notes(result) == [("payment_booking_date", summer, "1:35113:34832:EUR:0")]
    assert result.totals()["total"] == 34_832
    year_end = date(2026, 12, 31)
    loaded = _load_one(f["id"], year_end)
    assert loaded.facts is not None and loaded.earlier is not None
    result = _job_replay(loaded, year_end)
    assert _notes(result) == [("payment_value_date", VALUED, "2026-06-15:2026-06-05:value")]
    assert q != paid
    ids = {c.returned_on is None: c.id for c in loaded.earlier.cash}
    assert sorted((c.date, c.returned_on) for c in loaded.earlier.cash) == [
        (date(2026, 5, 20), Q_BACK),
        (VALUED, None),
    ]
    text = CALCULATION_DATE.read_text(encoding="utf-8")
    for ref, item in (("F-A", "F-2026-301"), ("F-B", "F-2026-302"), ("F-C", "F-2026-303")):
        text = text.replace(f"item: {ref},", f"item: {f['items'][item]},")
    text = text.replace("cash: Q\n", f"cash: {ids[False]}\n").replace(
        "cash: P\n", f"cash: {ids[True]}\n"
    )
    doc = yaml.safe_load(text)
    case = harness.parse_case(doc, name=str(doc["case"]), claim_type="b2b_invoice")
    assert harness.compare(case, result) == []
    assert result.totals()["total"] == 39_899
    with psycopg.connect(DB) as conn:
        book = engine_db.book(conn)
    assert replay(loaded.facts, loaded.packs, book, through=year_end).totals()["total"] == 43_515


def test_an_adjustment_raising_an_item_before_the_booking_reads_the_file_at_its_booking_dates() -> (
    None
):
    """Review rounds 3 and 5: F-A raised by 300,00 € on 2026-06-10 (a correction posted by the service role), then P
    (booked 06-15, valued 06-05): read on 06-05, P pays F-B instead of the 300,00 € F-A owes from 06-10, which then bear
    penalties — more from 07-24 (552,82 € on 08-31) — so the file is read at its booking dates, the card says why:
    550,66 € (round 3 read P at the raise, 549,29 €)."""
    tenant, f = _risen_file()
    with psycopg.connect(DB) as conn, conn.transaction():
        post(
            conn,
            EntryDraft(
                organization_id=uuid.UUID(str(tenant["servicer"])),
                entry_type=EntryType.ADJUSTMENT,
                effective_date=Q_BACK,
                idempotency_key=f"raise:{f['id']}",
                lines=(
                    Line(
                        Book.DEBTOR_RECEIVABLE,
                        30_000,
                        "EUR",
                        uuid.UUID(f["items"]["F-2026-301"]),
                        Component("principal"),
                    ),
                    Line(Book.OWNER_CLAIM, -30_000, "EUR", component=Component("principal")),
                ),
                account_id=uuid.UUID(f["id"]),
                reason="correction (test)",
            ),
        )
    _paid_after(tenant, f, "PAJ")
    loaded, total = _read_risen(
        f, date(2026, 8, 31), ("payment_booking_date", date(2026, 8, 31), "1:55282:55066:EUR:0")
    )
    assert loaded.facts is not None
    assert [
        (d.date, d.amount_minor) for d in loaded.facts.deltas if d.date > date(2026, 4, 20)
    ] == [(Q_BACK, 30_000)]
    assert total == 55_066


def test_the_payment_dates_read_is_keyed_whatever_the_statistics() -> None:
    """Review round 1 (F4; brief B5, every new read keyed): the loader's read of the payments' dates and first bank
    return reads, even with the statistics of both tables never analysed, `payment` by its key (one live row per
    payment) and `ledger_entry` by the payment's index (the payment's own entries) and its primary key (one entry per
    return) — no sequential scan, no other index, no live row beyond those (before: every reversal of the database
    read through `ledger_entry_reversal_posted_idx`, a sequential scan of `ledger_entry`). Rows, not index entries: an
    updated payment keeps an index entry per row version until vacuumed. The whole load of a file with a returned
    payment reads `payment` so (no other read of the loader reads it)."""
    tenant, f, paid = _per_invoice_file()
    _returned(tenant, paid, date(2026, 6, 25), 40_000)
    _per_invoice_file()  # another file's entries and payments, which the read must not touch
    with psycopg.connect(DB) as conn:
        payments = [
            str(r[0])
            for r in conn.execute(
                "select distinct payment_id from public.ledger_entry where account_id = %s and entry_type = 'allocation'",
                (f["id"],),
            ).fetchall()
        ]
        own, returns = conn.execute(
            """select count(*), count(*) filter (where entry_type = 'reversal' and idempotency_key like 'return:%%')
               from public.ledger_entry where payment_id = any (%s::uuid[])""",
            (payments,),
        ).fetchone() or (0, 0)
    assert (len(payments), returns) == (2, 1)  # P-A (returned once) and P-C
    keyed = {  # the only indexes a keyed read uses
        "payment.payment_pkey",
        "payment.payment_org_key",  # led by id
        "ledger_entry.ledger_entry_payment_idx",  # the payments' own entries
        "ledger_entry.ledger_entry_pkey",  # the entry each return reverses
    }
    fetched = {  # table -> the most live rows a keyed read fetches
        "payment:rows": len(payments),
        "ledger_entry:rows": int(own) + int(returns),
    }

    def reads(conn: psycopg.Connection[Any]) -> dict[str, int]:
        rows = conn.execute(
            """select relname || ':seq', coalesce(seq_scan, 0) from pg_stat_xact_user_tables
               where relid in ('public.payment'::regclass, 'public.ledger_entry'::regclass)
               union all
               select relname || ':rows', coalesce(idx_tup_fetch, 0) from pg_stat_xact_user_tables
               where relid in ('public.payment'::regclass, 'public.ledger_entry'::regclass)
               union all
               select x.indrelid::regclass::text || '.' || x.indexrelid::regclass::text,
                      pg_stat_get_xact_numscans(x.indexrelid)  -- scans of the index in this transaction
               from pg_index x where x.indrelid in ('public.payment'::regclass, 'public.ledger_entry'::regclass)"""
        ).fetchall()
        return {str(r[0]): int(r[1]) for r in rows}

    def read(before: dict[str, int], after: dict[str, int]) -> dict[str, int]:
        return {k: after[k] - before.get(k, 0) for k in after if after[k] > before.get(k, 0)}

    with frozen_statistics("public.payment", "public.ledger_entry"):
        forget_statistics("public.payment")
        forget_statistics("public.ledger_entry")
        with psycopg.connect(DB) as conn, conn.transaction():
            entries = engine_db._Batch(conn, [f["id"]], date(2026, 12, 31))._entries()
            before = reads(conn)
            dates = engine_db._Batch(conn, [f["id"]], date(2026, 12, 31))._payments(entries)
            after = reads(conn)
            loaded = engine_db.load(conn, [f["id"]], as_of=date(2026, 12, 31))
            whole = reads(conn)
    assert dates[paid].first_return is not None  # the read found the return
    assert sorted(dates) == sorted(payments)
    by_read = read(before, after)
    assert set(by_read) <= keyed | set(fetched), by_read  # no sequential scan, no other index
    assert all(by_read.get(k, 0) <= n for k, n in fetched.items()), (by_read, fetched)
    by_load = {
        k: n
        for k, n in read(after, whole).items()
        if k.startswith("payment") and k != "payment:rows"
    }
    assert set(by_load) <= {"payment.payment_pkey", "payment.payment_org_key"}, by_load
    assert loaded[f["id"]].blocked == ()


# -- review rounds 4 and 5 (new:return-after-booking-reorders-earlier-reading): a return giving back other lines -------


def _round_4_file(
    items: list[tuple[str, int, date, date]],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """A file of these invoices from our start 2026-04-20, the CGV « 3 fois le taux légal », a claim policy from our
    start (the round-4 golden cases)."""
    tenant = bank_tenant()
    mandate, doc = _mandate(tenant)
    f = _file(tenant, f"M-R4-{uuid.uuid4().hex[:6]}", date(2026, 4, 20), list(items))
    _cgv(tenant, doc, date(2026, 1, 1), "legal_rate_multiple", multiple="3")
    _policy(tenant, mandate, doc, date(2026, 4, 20))
    return tenant, f


def _credited(  # noqa: PLR0913, PLR0917 - a credit: its tenant, file, prefix, amount and dates
    tenant: dict[str, Any], f: dict[str, Any], prefix: str, amount: int, day: date, value: date
) -> str:
    """A credit to the file's RF booked on `day`, valued on `value`, allocated (by ops if the matcher asks)."""
    (paid,) = _valued(
        tenant, [credit(amount, "REGLEMENT", rf=f["rf"])], prefix, day, value
    ).values()
    with psycopg.connect(DB) as conn:
        status, reason = conn.execute(
            "select status, review_reason from public.payment where id = %s", (paid,)
        ).fetchone() or (None, None)
    if status != "allocated":
        ops(
            tenant,
            "select public.allocate_payment(%s, %s, %s, null, null, %s)",
            str(uuid.uuid4()),
            paid,
            reason,
            "imputer",
        )
        drain(storage())
    return paid


def _bank_takes_back(tenant: dict[str, Any], paid: str, amount: int, day: date) -> None:
    """The bank takes the payment back on `day`: a camt return, linked automatically (`return:`)."""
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
        tenant, storage(), [return_entry(amount, e2e, ref, day)], day=day, opening=closing(last)
    )
    assert link_of(line_id(tenant, ref)) == ("return", paid, None, "auto")


def _at_booking_dates(
    f: dict[str, Any],
    path: Path,
    names: dict[str, str],
    cash: dict[str, tuple[date, date | None]],
) -> int:
    """The file loaded at the case's as_of: its facts read every payment at its booking date (`cash`: each piece by
    its day and the day it is taken back), the job reads the file there, the earlier date claiming more, and the card
    says so (the case's expected note); the golden case `path` holds to the cent (its items `names`). Its total."""
    doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    as_of = date.fromisoformat(str(doc["as_of"]))
    loaded = _load_one(f["id"], as_of)
    assert loaded.blocked == () and loaded.facts is not None and loaded.earlier is not None
    by_day = {(c.date, c.returned_on): c for c in loaded.facts.cash}
    assert set(by_day) == set(cash.values())
    assert len(loaded.moved) == 1
    text = path.read_text(encoding="utf-8")
    for ref, item in names.items():
        text = text.replace(f"item: {ref},", f"item: {f['items'][item]},")
    for name, day in cash.items():
        text = text.replace(f"cash: {name}\n", f"cash: {by_day[day].id}\n")
    case_doc = yaml.safe_load(text)
    case = harness.parse_case(case_doc, name=str(case_doc["case"]), claim_type="b2b_invoice")
    result = _job_replay(loaded, as_of)
    assert _notes(result) == [
        (str(n["code"]), n["date"], str(n["detail"])) for n in case.expected["notes"]
    ]
    assert harness.compare(case, result) == []
    return result.totals()["total"]


def test_a_payment_taken_back_with_cash_read_after_it_reads_the_file_at_its_booking_dates() -> None:
    """Review rounds 4 to 6: Q, 1 000,00 € booked 2026-06-10, allocated on F-901; P, 1 000,00 € booked 06-15 and
    valued 06-05, allocated on F-902, taken back by its bank on 06-20 (a camt return, linked automatically). Read on
    06-05, P would come before Q and its return would leave F-901 owing: 1 069,23 € on 09-30 (more from 06-26). The
    job reads the file at its booking dates, the card says why — the summary too, on its own calculation date — and
    the golden case returned-payment-read-at-booking holds to the cent: 1 049,56 €."""
    tenant, f = _round_4_file(
        [
            ("F-2026-401", 100_000, date(2026, 4, 1), date(2026, 5, 1)),
            ("F-2026-402", 100_000, date(2026, 4, 15), date(2026, 9, 30)),
        ]
    )
    q = _credited(tenant, f, "R4Q", 100_000, date(2026, 6, 10), date(2026, 6, 10))
    paid = _credited(tenant, f, "R4P", 100_000, BOOKED, VALUED)
    _bank_takes_back(tenant, paid, 100_000, date(2026, 6, 20))
    assert _ledger_rows(f["id"]) == [
        ("allocation", date(2026, 6, 10), "F-2026-401", -100_000),
        ("allocation", BOOKED, "F-2026-402", -100_000),
        ("reversal", date(2026, 6, 20), "F-2026-402", 100_000),
    ]
    assert q != paid
    total = _at_booking_dates(
        f,
        RETURNED_AT_BOOKING,
        {"F-901": "F-2026-401", "F-902": "F-2026-402"},
        {"Q": (date(2026, 6, 10), None), "P": (BOOKED, date(2026, 6, 20))},
    )
    assert total == 104_956
    assert _run(tenant) >= 1  # engine.summary: the note reaches the page
    # review round 6: compared on the summary's own calculation date (Paris today), the note names it and both claims
    summary = _summary(f["id"])
    as_of = date.fromisoformat(str(summary["as_of"]))
    loaded = _load_one(f["id"], as_of)
    assert loaded.facts is not None and loaded.earlier is not None
    with psycopg.connect(DB) as conn:
        book = engine_db.book(conn)
    booked = replay(loaded.facts, loaded.packs, book, through=as_of).totals()["total"]
    earlier = replay(loaded.earlier, loaded.packs, book, through=as_of).totals()["total"]
    assert earlier > booked  # 1 130,01 € against 1 111,13 € on 2026-12-31, the gap widening after
    assert {
        "code": "payment_booking_date",
        "date": as_of.isoformat(),
        "detail": f"1:{earlier}:{booked}:EUR:0",
    } in summary["notes"]


def test_a_payment_ahead_of_cash_taken_back_after_its_booking_reads_the_file_at_its_booking_dates() -> (
    None
):
    """Review rounds 4 and 5: C, 959,51 € booked 2026-05-04, allocated on F-1 (due 06-17); P, 1 218,38 € booked 05-17
    and valued 05-01, allocated on F-1, F-0 and F-2; then the bank takes C back on 06-10 (a camt return, linked
    automatically). Read on 05-01, P would come before C and C's return would give back F-0 and F-2 instead of F-1:
    1 557,03 €, more from 07-18. The job reads the file at its booking dates, the card says why, and the golden case
    payment-ahead-of-cash-returned-after-booking holds to the cent: 1 523,43 €."""
    tenant, f = _round_4_file(
        [
            ("F-2026-501", 82_274, date(2026, 4, 10), date(2026, 7, 17)),
            ("F-2026-502", 131_575, date(2026, 4, 10), date(2026, 6, 17)),
            ("F-2026-503", 54_089, date(2026, 4, 10), date(2026, 10, 10)),
        ]
    )
    c = _credited(tenant, f, "R4C", 95_951, date(2026, 5, 4), date(2026, 5, 4))
    _credited(tenant, f, "R4P", 121_838, date(2026, 5, 17), date(2026, 5, 1))
    _bank_takes_back(tenant, c, 95_951, date(2026, 6, 10))
    assert _ledger_rows(f["id"]) == [
        ("allocation", date(2026, 5, 4), "F-2026-502", -95_951),
        ("allocation", date(2026, 5, 17), "F-2026-501", -82_274),
        ("allocation", date(2026, 5, 17), "F-2026-502", -35_624),
        ("allocation", date(2026, 5, 17), "F-2026-503", -3_940),
        ("reversal", date(2026, 6, 10), "F-2026-502", 95_951),
    ]
    total = _at_booking_dates(
        f,
        AHEAD_OF_RETURN,
        {"F-0": "F-2026-501", "F-1": "F-2026-502", "F-2": "F-2026-503"},
        {"C": (date(2026, 5, 4), date(2026, 6, 10)), "P": (date(2026, 5, 17), None)},
    )
    assert total == 152_343


def test_a_payment_ahead_of_cash_taken_back_before_its_booking_reads_the_file_at_its_booking_dates() -> (
    None
):
    """Review rounds 4 and 5: Y, 600,00 € booked 2026-06-10, and X, 300,00 € booked 06-12, allocated on F-A (due
    05-01); the bank takes Y back on 06-15 (a camt return, linked automatically); P, 400,00 € booked 06-20 and valued
    06-05, allocated on F-A. Read on 06-05, P would come before Y and X, and Y's return would leave F-A owing while X
    keeps F-B: 1 362,43 €, more from 07-05. The job reads the file at its booking dates, the card says why, and the
    golden case payment-ahead-of-cash-returned-before-booking holds to the cent: 1 357,46 €."""
    tenant, f = _round_4_file(
        [
            ("F-2026-601", 100_000, date(2026, 4, 1), date(2026, 5, 1)),
            ("F-2026-602", 100_000, date(2026, 4, 15), date(2026, 9, 30)),
        ]
    )
    y = _credited(tenant, f, "R4Y", 60_000, date(2026, 6, 10), date(2026, 6, 10))
    _credited(tenant, f, "R4X", 30_000, date(2026, 6, 12), date(2026, 6, 12))
    _bank_takes_back(tenant, y, 60_000, date(2026, 6, 15))
    _credited(tenant, f, "R4P", 40_000, date(2026, 6, 20), date(2026, 6, 5))
    assert _ledger_rows(f["id"]) == [
        ("allocation", date(2026, 6, 10), "F-2026-601", -60_000),
        ("allocation", date(2026, 6, 12), "F-2026-601", -30_000),
        ("reversal", date(2026, 6, 15), "F-2026-601", 60_000),
        ("allocation", date(2026, 6, 20), "F-2026-601", -40_000),
    ]
    total = _at_booking_dates(
        f,
        AHEAD_OF_RETURNED_BEFORE,
        {"F-A": "F-2026-601", "F-B": "F-2026-602"},
        {
            "Y": (date(2026, 6, 10), date(2026, 6, 15)),
            "X": (date(2026, 6, 12), None),
            "P": (date(2026, 6, 20), None),
        },
    )
    assert total == 135_746
