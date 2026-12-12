# ruff: noqa: E501 - SQL fixtures read better unwrapped
"""M3b-4 (needs `make up`; plan docs/design/m3b-4-plan.md §7, §8): the consumer instalment loan through the database.

- **Example 1's DB path**: the loan boarded as a pre-CCD2 consumer file, its contract terms recorded through their
  command (with the capital lent: the loader rebuilds the schedule), its notice and acceleration through theirs; the
  committed pack from private.rule_pack_version; the replay equals the golden case `pack-example-1.d1` to the cent, its
  forclusion and the note on the notice's delay included.
- **A CCD2 file** concluded on 2026-11-20 reads the CCD2 pack (the regime by contract date); one of the same regime
  concluded the day before is outside its coverage (hors calcul from our start).
- **The summary row** carries the consumer's note (`notice_delay_not_assessed`) for the card, and the card's
  `pack.limitation` is the fixture the vitest words (`pack-limitation.fixture.json`).
"""

from __future__ import annotations

import json
import random
import uuid
from datetime import date
from pathlib import Path
from typing import Any

import psycopg
import pytest
import yaml
from allocation_helpers import evidence, ops
from engine_helpers import carried_to
from integration_helpers import DB, one, ready_mandate
from statement_helpers import bank_tenant

from collectoo_worker import engine_db, rate_tables
from collectoo_worker.engine import harness
from collectoo_worker.engine import schedule as sched
from collectoo_worker.engine.rates import RateBook
from collectoo_worker.engine.replay import replay
from collectoo_worker.jobs import engine as engine_job
from collectoo_worker.ledger.db import post
from collectoo_worker.ledger.model import Book, Component, EntryDraft, EntryType, Line
from collectoo_worker.payments.rf import rf_make

pytestmark = pytest.mark.integration
GOLDEN = Path(__file__).parent / "golden" / "consumer_instalment_loan"
EXAMPLE_1 = GOLDEN / "pack-example-1.d1.yaml"
PACK_LINES = (
    Path(__file__).resolve().parents[2]
    / "apps"
    / "web"
    / "src"
    / "lib"
    / "calc"
    / "pack-limitation.fixture.json"
)
TERMS = {
    "principal_minor": 1000000,
    "contract_rate_percent": "6",
    "rate_type": "fixed",
    "term_months": 48,
    "first_due_date": "2023-04-05",
    "instalment_minor": 23485,
    "payment_frequency": "monthly",
    "statutory_indemnity_clause": True,
}
PRE = "consumer_instalment_loan.consumer_credit_pre_ccd2"
CCD2 = "consumer_instalment_loan.consumer_credit_ccd2"


@pytest.fixture(autouse=True)
def _rates_through_today(monkeypatch: pytest.MonkeyPatch) -> None:
    """As test_engine_summary_integration: the loaded rates, carried through today's semester by a test row."""

    def book(conn: psycopg.Connection[Any]) -> RateBook:
        return carried_to(rate_tables.fetch_rows(conn), one(conn, "select private.paris_today()"))

    monkeypatch.setattr(engine_db, "book", book)


def _loan(  # noqa: PLR0913 - a consumer file: its tenant, regime, dates, opening and terms
    tenant: dict[str, Any],
    *,
    regime: str = "consumer_credit_pre_ccd2",
    contract: str = "2023-03-01",
    start: date = date(2025, 8, 20),
    opening: int = 424666,
    terms: dict[str, Any] | None = TERMS,
) -> dict[str, Any]:
    """A confirmed consumer file: its borrower (a natural person), the loan item, our servicing start with the seller's
    capital remaining as the opening, a claim policy, its contract terms."""
    account = str(uuid.uuid4())
    rf = rf_make(f"{random.Random(account).randrange(10**12):012d}")
    with psycopg.connect(DB) as conn, conn.transaction():
        conn.execute(
            """insert into public.account (id, organization_id, client_organization_id, portfolio_id, claim_type_code,
                 external_ref, legal_regime, currency, status, contract_date)
               values (%s, %s, %s, %s, 'consumer_instalment_loan', %s, %s, 'EUR', 'in_collection', %s)""",
            (
                account,
                tenant["servicer"],
                tenant["client"],
                tenant["portfolio"],
                f"CONS-{uuid.uuid4().hex[:6]}",
                regime,
                contract,
            ),
        )
        party = one(
            conn,
            """insert into public.party (organization_id, client_organization_id, kind, display_name)
               values (%s, %s, 'natural_person', 'Emprunteur') returning id""",
            (tenant["servicer"], tenant["client"]),
        )
        conn.execute(
            "insert into public.account_party (account_id, party_id, role, capacity) values (%s, %s, 'borrower', 'consumer')",
            (account, party),
        )
        item = str(
            one(
                conn,
                """insert into public.claim_item (account_id, kind, ref, issue_date, original_minor)
                   values (%s, 'loan_principal', 'L-2023-001', %s, 1000000) returning id""",
                (account, contract),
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
        post(
            conn,
            EntryDraft(
                organization_id=uuid.UUID(str(tenant["servicer"])),
                entry_type=EntryType.ADJUSTMENT,
                effective_date=start,
                idempotency_key=f"opening:{account}",
                lines=(
                    Line(
                        Book.DEBTOR_RECEIVABLE,
                        opening,
                        "EUR",
                        uuid.UUID(item),
                        Component("principal"),
                    ),
                    Line(Book.OWNER_CLAIM, -opening, "EUR", component=Component("principal")),
                ),
                account_id=uuid.UUID(account),
                reason="ouverture (tests du calcul)",
            ),
        )
        mandate = one(
            conn, "select mandate_id from public.portfolio where id = %s", (tenant["portfolio"],)
        )
        if mandate is None:
            mandate = ready_mandate(conn, tenant, f"M-{uuid.uuid4().hex[:6]}")
        doc = one(
            conn,
            """insert into public.document (organization_id, client_organization_id, kind, storage_path, sha256, mime_type)
               values (%s, %s, 'mandate_document', %s, %s, 'application/pdf') returning id""",
            (tenant["servicer"], tenant["client"], f"client/test/{uuid.uuid4()}.pdf", "c" * 64),
        )
        conn.execute(
            """insert into public.claim_policy (mandate_id, portfolio_id, account_id, version, effective_from,
                 claimed_components, pre_cutoff, mandate_clause_ref, evidence_document_id, reason)
               values (%s, %s, %s, 1, %s, %s, 'from_servicing_start', 'art. 4.2', %s, 'accessoires (test)')""",
            (
                mandate,
                tenant["portfolio"],
                account,
                start,
                ["contractual_interest", "late_interest", "statutory_indemnity"],
                doc,
            ),
        )
    if terms is not None:
        ops(
            tenant,
            "select public.record_contract_terms(%s, %s, null, %s, %s, null, 'contrat (test)')",
            str(uuid.uuid4()),
            account,
            json.dumps(terms),
            evidence(tenant, account),
        )
    return {"id": account, "item": item}


def _notice_and_acceleration(tenant: dict[str, Any], f: dict[str, Any]) -> tuple[str, str]:
    doc = evidence(tenant, f["id"])
    notice = ops(
        tenant,
        "select public.record_account_event(%s, %s, 'formal_notice', '2025-11-20', %s, %s, 'mise en demeure', null)",
        str(uuid.uuid4()),
        f["id"],
        json.dumps(
            {
                "sent_on": "2025-11-17",
                "received_on": "2025-11-20",
                "method": "lrar",
                "regularisation_days": 15,
            }
        ),
        doc,
    )
    acc = ops(
        tenant,
        "select public.record_account_event(%s, %s, 'acceleration', '2025-12-10', %s, %s, 'déchéance', %s)",
        str(uuid.uuid4()),
        f["id"],
        json.dumps({"notice_event_id": str(notice)}),
        doc,
        str(notice),
    )
    return str(notice), str(acc)


def _load(account: str, as_of: date) -> engine_db.Loaded:
    with psycopg.connect(DB) as conn:
        return engine_db.load(conn, [account], as_of=as_of)[account]


def test_example_1_through_the_database_equals_its_golden_case() -> None:
    """The terms rebuild the schedule in the loader; the committed pre-CCD2 pack; the notice and the acceleration from
    their commands: `pack-example-1.d1` to the cent (4 658,15 €), its forclusion and notes included."""
    tenant = bank_tenant()
    f = _loan(tenant)
    notice, acc = _notice_and_acceleration(tenant, f)
    loaded = _load(f["id"], date(2026, 3, 10))
    assert loaded.blocked == ()
    assert [p.code for p in loaded.packs] == [PRE]
    assert loaded.facts is not None
    rebuilt = sched.from_terms(f["item"], TERMS)
    assert isinstance(rebuilt, list) and list(loaded.facts.schedule) == rebuilt
    with psycopg.connect(DB) as conn:
        result = replay(loaded.facts, loaded.packs, engine_db.book(conn), through=date(2026, 3, 10))
    text = (
        EXAMPLE_1.read_text(encoding="utf-8")
        .replace("L-2023-001", f["item"])
        .replace("id: MED-1", f"id: {notice}")
        .replace("notice_event_id: MED-1", f"notice_event_id: {notice}")
        .replace("id: DT-1", f"id: {acc}")
    )
    case = harness.parse_case(
        yaml.safe_load(text), name="pack-example-1.d1", claim_type="consumer_instalment_loan"
    )
    assert harness.compare(case, result) == []
    assert result.totals()["total"] == 465815
    row = engine_job.summary_row(loaded, result, as_of=date(2026, 3, 10), stamp=1, states={})
    assert {
        "code": "notice_delay_not_assessed",
        "item_id": f["item"],
        "date": "2025-12-10",
        "detail": "15",
    } in row["notes"]


def test_the_regime_by_contract_date_through_the_database() -> None:
    """A CCD2 file concluded on 2026-11-20 is computed with the CCD2 pack (its first instalment not yet due today: the
    capital held); one of the CCD2 regime concluded on 2026-11-19 is outside its coverage."""
    tenant = bank_tenant()
    terms = {
        **TERMS,
        "principal_minor": 600000,
        "contract_rate_percent": "7.2",
        "term_months": 24,
        "first_due_date": "2026-12-20",
        "instalment_minor": 26918,
    }
    ccd2 = _loan(
        tenant,
        regime="consumer_credit_ccd2",
        contract="2026-11-20",
        start=date(2026, 11, 20),
        opening=600000,
        terms=terms,
    )
    before = _loan(
        tenant,
        regime="consumer_credit_ccd2",
        contract="2026-11-19",
        start=date(2026, 11, 20),
        opening=600000,
        terms=terms,
    )
    with psycopg.connect(DB) as conn:
        today: date = one(conn, "select private.paris_today()")
        book = engine_db.book(conn)
        loaded = engine_db.load(conn, [ccd2["id"], before["id"]], as_of=today)
    x, y = loaded[ccd2["id"]], loaded[before["id"]]
    assert [p.code for p in x.packs] == [CCD2] == [p.code for p in y.packs]
    assert x.facts is not None and y.facts is not None
    computed = replay(x.facts, x.packs, book, through=today)
    assert computed.computable and computed.frozen_from is None
    assert computed.totals()["total"] == 600000
    outside = replay(y.facts, y.packs, book, through=today)
    assert [(s.state, s.reason) for s in outside.statuses] == [("hors_calcul", "outside_coverage")]


def test_the_card_gives_the_consumer_pack_s_forclusion() -> None:
    """public.account_calc_card's `pack.limitation` for a consumer file is the fixture the card words (vitest)."""
    tenant = bank_tenant()
    f = _loan(tenant)
    card = ops(tenant, "select public.account_calc_card(%s)", f["id"])
    lines = json.loads(PACK_LINES.read_text(encoding="utf-8"))
    assert card["pack"]["code"] == PRE
    assert card["pack"]["limitation"] == lines[PRE] == lines[CCD2]


def _rescheduling(tenant: dict[str, Any], f: dict[str, Any], day: str, seen: str | None) -> str:
    """A rescheduling recorded with its agreement; `seen` is the latest fact the page showed (compare and set)."""
    return str(
        ops(
            tenant,
            "select public.record_account_event(%s, %s, 'rescheduling', %s, '{}', %s, 'avenant (test)', %s)",
            str(uuid.uuid4()),
            f["id"],
            day,
            evidence(tenant, f["id"]),
            seen,
        )
    )


def _import(tenant: dict[str, Any], f: dict[str, Any], first: date, shown: int | None) -> int:
    lines = sched.rebuild(
        f["item"], principal_minor=424666, rate_micro=6_000_000, months=24, first_due=first
    )
    table = [
        {
            "seq": x.seq,
            "due_date": x.due_date.isoformat(),
            "capital_minor": x.capital_minor,
            "interest_minor": x.interest_minor,
            "crd_after_minor": x.crd_after_minor,
        }
        for x in lines
    ]
    return int(
        ops(
            tenant,
            "select public.import_schedule(%s, %s, %s, %s, %s, %s)",
            str(uuid.uuid4()),
            f["id"],
            f["item"],
            json.dumps(table),
            evidence(tenant, f["id"]),
            shown,
        )
    )


def test_two_rescheduling_tables_give_no_forclusion_date_and_say_why() -> None:
    """M3b-4 review round 1 (UI-4; founder question 13): the first rescheduling's table (version 1) replaced by the
    second's (version 2). The loader reads the latest version; the first rescheduling's restart and the days before it
    cannot be read on it, so no forclusion date is given, and the notes say why — never « n'en tient pas compte » of a
    date that does not exist. The second rescheduling restarts nothing (note)."""
    tenant = bank_tenant()
    terms = {k: v for k, v in TERMS.items() if k != "principal_minor"}
    f = _loan(tenant, terms=terms)
    first = _rescheduling(tenant, f, "2025-09-20", None)
    assert _import(tenant, f, date(2025, 10, 20), None) == 1
    _rescheduling(tenant, f, "2026-01-10", first)
    assert _import(tenant, f, date(2026, 2, 20), 1) == 2
    loaded = _load(f["id"], date(2026, 6, 30))
    assert loaded.facts is not None
    assert {x.due_date for x in loaded.facts.schedule if x.seq == 1} == {date(2026, 2, 20)}
    with psycopg.connect(DB) as conn:
        result = replay(loaded.facts, loaded.packs, engine_db.book(conn), through=date(2026, 6, 30))
    assert result.limitation == ()
    notes = {(n.code, n.date, n.detail) for n in result.notes if n.code.startswith("forclusion")}
    assert notes == {
        ("forclusion_start_unread", date(2025, 9, 20), "rescheduling:not_recorded"),
        ("forclusion_second_rescheduling", date(2026, 1, 10), "rescheduling"),
    }


def test_the_loader_s_pending_reading_is_the_database_s() -> None:
    """M3b-4 review round 1 (UI-15, mutant L1): `engine_db.pending_reading` = `private.pack_reads_pending` for every
    committed pack code (and a code of no pack), as its docstring says."""
    with psycopg.connect(DB) as conn:
        codes = [
            str(r[0])
            for r in conn.execute(
                "select distinct pack_code from private.rule_pack_version order by 1"
            ).fetchall()
        ]
        assert "consumer_instalment_loan.consumer_credit_pre_ccd2" in codes
        for code in [*codes, "consumer_mortgage.consumer_mortgage", None]:
            sql = one(conn, "select private.pack_reads_pending(%s)", (code,))
            assert engine_db.pending_reading(code) is sql, code
