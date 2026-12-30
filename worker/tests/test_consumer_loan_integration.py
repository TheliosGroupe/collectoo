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
from datetime import date, datetime
from pathlib import Path
from typing import Any

import psycopg
import pytest
import yaml
from allocation_helpers import credit, evidence, ops, statement
from engine_helpers import carried_to
from integration_helpers import DB, one, ready_mandate, storage
from statement_helpers import bank_tenant, drain
from test_professional_loan_integration import _allocated_in_part, _credited, _returned

from collectoo_worker import engine_db, rate_tables
from collectoo_worker.engine import harness
from collectoo_worker.engine import schedule as sched
from collectoo_worker.engine.rates import RateBook
from collectoo_worker.engine.replay import Replay, replay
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
    return {"id": account, "item": item, "rf": rf}


def _notice_and_acceleration(
    tenant: dict[str, Any],
    f: dict[str, Any],
    sent: str = "2025-11-17",
    received: str = "2025-11-20",
    accelerated: str = "2025-12-10",
) -> tuple[str, str]:
    doc = evidence(tenant, f["id"])
    notice = ops(
        tenant,
        "select public.record_account_event(%s, %s, 'formal_notice', %s, %s, %s, 'mise en demeure', null)",
        str(uuid.uuid4()),
        f["id"],
        received,
        json.dumps(
            {
                "sent_on": sent,
                "received_on": received,
                "method": "lrar",
                "regularisation_days": 15,
            }
        ),
        doc,
    )
    acc = ops(
        tenant,
        "select public.record_account_event(%s, %s, 'acceleration', %s, %s, %s, 'déchéance', %s)",
        str(uuid.uuid4()),
        f["id"],
        accelerated,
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


@pytest.mark.parametrize(
    ("booked", "undetermined", "total"),
    [
        # made inside the delay: not said left without effect; the capital alone
        (date(2025, 7, 15), True, 424_666),
        # made after it: 4 246,66 + 131,94 (6 %, 189 days) + 339,73 € (8 %)
        (date(2025, 8, 5), False, 471_833),
    ],
)
def test_a_payment_booked_before_our_start_is_read_at_its_own_date(
    booked: date, undetermined: bool, total: int
) -> None:
    """M3b-4 review round 11 (new:pre-start-payment-in-a-delay-ended-before-our-start-read-at-our-start): 1 000,00 €
    booked before our start (2025-08-20) and released by ops, whose allocation the ledger dates on that start; a notice
    received on 2025-07-10 giving 15 days (last day 2025-07-25), the acceleration on 2025-09-01."""
    tenant = bank_tenant()
    f = _loan(tenant, opening=470_000)
    _notice_and_acceleration(tenant, f, "2025-07-08", "2025-07-10", "2025-09-01")
    store = storage()
    ids = statement(tenant, store, [credit(100_000, "ECHEANCE", rf=f["rf"])], "PRS", booked)
    (payment,) = ids.values()
    ops(
        tenant,
        "select public.allocate_payment(%s, %s, 'before_servicing_start', null, null, %s)",
        str(uuid.uuid4()),
        payment,
        "solde du cédant vérifié",
    )
    drain(store)
    loaded = _load(f["id"], date(2026, 3, 10))
    assert loaded.facts is not None
    (cash,) = loaded.facts.cash
    assert (cash.date, cash.booking) == (date(2025, 8, 20), booked)  # the ledger's date, its own
    with psycopg.connect(DB) as conn:
        result = replay(loaded.facts, loaded.packs, engine_db.book(conn), through=date(2026, 3, 10))
    assert [(s.reason, s.component, s.detail) for s in result.statuses] == (
        [
            (
                "acceleration_undetermined",
                c,
                "before_servicing_start:2025-07-25,nothing_due:2025-07-10:2025-07-10:paid_or_unpaid",
            )
            for c in ("late_interest", "statutory_indemnity")
        ]
        if undetermined
        else []
    )
    assert result.totals()["total"] == total
    row = engine_job.summary_row(loaded, result, as_of=date(2026, 3, 10), stamp=1, states={})
    assert row["status"] == ("blocked" if undetermined else "ok")


@pytest.mark.parametrize(
    ("steps", "regularised"), [((20_000, 8_819), True), ((20_000, 8_818), False)]
)
def test_a_payment_in_two_allocations_returned_after_the_delay_is_read_whole(
    steps: tuple[int, int], regularised: bool
) -> None:
    """M3b-4 review round 11's verifier (new:payment-in-two-live-allocations-returned-after-the-delay-is-read-in-part):
    opening 4 300,00 €, the notice received on 2025-09-10 (last day 2025-09-25) claims 288,19 €, paid on 2025-09-20,
    allocated as 200,00 then 88,19 € and returned by the bank on 2025-10-10; accelerated on 2025-10-03. There whole on
    the last day: regularised, 4 426,01 € (ada067f: 4 754,58 €, D312-16's 322,64 € in it). A cent less: it counts."""
    tenant = bank_tenant()
    f = _loan(tenant, opening=430_000)
    _notice_and_acceleration(tenant, f, "2025-09-08", "2025-09-10", "2025-10-03")
    payment = _credited(tenant, f, sum(steps), date(2025, 9, 20))
    for amount in steps:
        _allocated_in_part(tenant, f, payment, amount)
    _returned(tenant, payment, sum(steps), date(2025, 10, 10))
    loaded = _load(f["id"], date(2026, 3, 10))
    assert loaded.facts is not None, loaded.blocked
    assert sorted((c.amount_minor, c.returned_on) for c in loaded.facts.cash) == sorted(
        (amount, date(2025, 10, 10)) for amount in steps
    )
    with psycopg.connect(DB) as conn:
        result = replay(loaded.facts, loaded.packs, engine_db.book(conn), through=date(2026, 3, 10))
    codes = [n.code for n in result.notes]
    assert result.statuses == ()
    assert ("acceleration_regularised" in codes) is regularised
    assert codes.count("forclusion_returned_payment") == 1  # one payment, whatever its allocations
    assert [c.amount_minor for c in result.charges] == ([] if regularised else [32_264])
    if regularised:
        assert result.totals()["total"] == 442_601
    row = engine_job.summary_row(loaded, result, as_of=date(2026, 3, 10), stamp=1, states={})
    assert row["status"] == "ok"


def test_a_payment_the_bank_took_back_in_part_paid_what_it_left() -> None:
    """On the stack (new:forclusion-reads-a-partly-returned-payment-as-never-paid): the 288,19 € the notice claims, paid
    on 2025-09-20; the bank takes a cent back on 2025-10-10, after the acceleration of 2025-10-03: ops link the line, then
    allocate the 288,18 € left again. The ledger returned the whole allocation and dates the second on 2025-10-10: what is
    left was credited on 2025-09-20, so #30 (2025-09-05) starts the forclusion, a cent short, never #29 (2025-08-05), and
    the note says a part. The same once measures of 2025-10-05 are recorded: the file hors calcul from then, the
    calculation imputes no allocation dated since, but the file's only debt has it (fix round 2,
    new:part-left-on-a-file-hors-calcul-still-read-as-never-paid)."""
    tenant = bank_tenant()
    f = _loan(tenant, opening=430_000)
    _notice, seen = _notice_and_acceleration(tenant, f, "2025-09-08", "2025-09-10", "2025-10-03")
    payment = _credited(tenant, f, 28_819, date(2025, 9, 20))
    _allocated_in_part(tenant, f, payment, 28_819)
    _returned(tenant, payment, 1, date(2025, 10, 10))  # a part: its line waits for ops
    with psycopg.connect(DB) as conn:
        line = one(
            conn,
            "select id from public.bank_transaction where organization_id = %s and direction = 'debit'",
            (tenant["servicer"],),
        )
    ops(
        tenant,
        "select public.link_debit(%s, %s, 'return', %s, null, '28819', 'retour partiel')",
        str(uuid.uuid4()),
        line,
        payment,
    )
    ops(
        tenant,
        "select public.allocate_payment(%s, %s, 'partial_return', null, null, 'débiteur confirme')",
        str(uuid.uuid4()),
        payment,
    )
    drain(storage())
    loaded = _load(f["id"], date(2026, 3, 10))
    assert loaded.facts is not None, loaded.blocked
    left = ((date(2025, 9, 20), 28_819), (date(2025, 10, 10), 28_818))
    assert [
        (c.date, c.booking, c.amount_minor, c.returned_on, c.again, c.left)
        for c in sorted(loaded.facts.cash, key=lambda c: c.order)
    ] == [
        (date(2025, 9, 20), date(2025, 9, 20), 28_819, date(2025, 10, 10), False, left),
        (date(2025, 10, 10), date(2025, 9, 20), 28_818, None, True, left),
    ]

    def read(loaded: engine_db.Loaded) -> Replay:
        assert loaded.facts is not None, loaded.blocked
        with psycopg.connect(DB) as conn:
            result = replay(
                loaded.facts, loaded.packs, engine_db.book(conn), through=date(2026, 3, 10)
            )
        assert [(x.kind, x.start, x.date) for x in result.limitation] == [
            ("forclusion", date(2025, 9, 5), date(2027, 9, 5))
        ]
        assert [
            (n.date, n.detail) for n in result.notes if n.code == "forclusion_returned_payment"
        ] == [(date(2025, 9, 5), "2025-09-20:2025-10-10::part")]
        return result

    assert read(loaded).frozen_from is None
    ops(
        tenant,
        "select public.record_account_event(%s, %s, 'surendettement_measures', '2025-10-05', %s, %s, 'mesures', %s)",
        str(uuid.uuid4()),
        f["id"],
        json.dumps({"kind": "mesures imposées"}),
        evidence(tenant, f["id"]),
        seen,
    )
    frozen = read(_load(f["id"], date(2026, 3, 10)))
    assert frozen.frozen_from == date(2025, 10, 5)
    assert [
        (n.date, n.detail.split(":")[1])
        for n in frozen.notes
        if n.code == "allocation_outside_engine"
    ] == [(date(2025, 9, 20), "2025-10-10")]


def test_the_regime_by_contract_date_through_the_database() -> None:
    """A CCD2 file concluded on 2026-11-20 is computed with the CCD2 pack (its first instalment not yet due today: the
    capital held); one of the CCD2 regime concluded on 2026-11-19 is outside its coverage. The first due date is the
    20th of the month after today on the business calendar (`private.paris_today()`), never a fixed day: a fixed
    2026-12-20 fell due on the day of review round 5's final runs (36,00 € of interest: 6 036,00 € against 6 000,00 €)."""
    tenant = bank_tenant()
    with psycopg.connect(DB) as conn:
        today: date = one(conn, "select private.paris_today()")
    first_due = date(today.year + today.month // 12, today.month % 12 + 1, 20)
    terms = {
        **TERMS,
        "principal_minor": 600000,
        "contract_rate_percent": "7.2",
        "term_months": 24,
        "first_due_date": first_due.isoformat(),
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


def _import(  # noqa: PLR0913 - the file, the table's first due date, the version shown, its size
    tenant: dict[str, Any],
    f: dict[str, Any],
    first: date,
    shown: int | None,
    *,
    principal: int = 424666,
    months: int = 24,
) -> int:
    lines = sched.rebuild(
        f["item"], principal_minor=principal, rate_micro=6_000_000, months=months, first_due=first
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
            "select public.import_schedule(%s, %s, %s, %s, %s, %s, %s)",
            str(uuid.uuid4()),
            f["id"],
            f["item"],
            json.dumps(table),
            principal,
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


def test_a_rescheduling_s_own_table_is_imported_beside_the_contract_s_terms() -> None:
    """On M3b-3's final head (migration 20261213090200): the contract's terms recorded whole (capital lent, first due
    date), the rescheduling's table has its own: refused until the rescheduling is recorded, then imported, and what
    the card asked for (« importez ce tableau ») gives figures again: the loan « provisoire » since the rescheduling is
    computed on the agreement's table."""
    tenant = bank_tenant()
    f = _loan(tenant)
    with pytest.raises(psycopg.errors.CheckViolation, match="the capital lent differs"):
        _import(tenant, f, date(2025, 10, 20), None)
    _rescheduling(tenant, f, "2025-09-20", None)

    def replayed() -> Replay:
        loaded = _load(f["id"], date(2026, 3, 10))
        assert loaded.facts is not None, loaded.blocked
        with psycopg.connect(DB) as conn:
            return replay(
                loaded.facts, loaded.packs, engine_db.book(conn), through=date(2026, 3, 10)
            )

    before = replayed()
    assert [(s.state, s.reason, s.since) for s in before.statuses] == [
        ("provisional", "schedule_replaced", date(2025, 9, 20))
    ]
    assert _import(tenant, f, date(2025, 10, 20), None) == 1
    after = replayed()
    assert after.statuses == ()
    due = [date(2025, 10, 20), *(date(2025 + m // 12, m % 12 + 1, 20) for m in range(10, 14))]
    assert [x.date for x in after.schedule_interest] == due


def test_a_rescheduling_on_the_rebuilt_contract_table_s_first_due_date_replaces_it() -> None:
    """M3b-4 review round 8 (new:rebuilt-contract-table-read-both-ways-card-says-data-cannot-tell; the reviewer's
    probe): no table imported, so the loader rebuilds the contract's own from its terms (every line `rebuilt`), and a
    rescheduling is recorded through its command on that table's first due date (2023-04-05). Round 7 read it both
    ways: the summary's reason `schedule_same_day_replacement`, the card's « nos données ne disent pas si ce tableau est
    celui qu'il met en place ou celui qu'il remplace », while the page's Conditions say the table was rebuilt from the
    contract's terms. It is the contract's: the rescheduling replaced it — `schedule_replaced` (« le tableau
    d'amortissement qu'il met en place […] est à importer »), the capital not yet due on the eve held (4 246,66 €), no
    forclusion date (`not_recorded:none`). The same lines imported (`public.import_schedule` names no agreement) are
    still read both ways."""
    tenant = bank_tenant()
    f = _loan(tenant)
    _rescheduling(tenant, f, "2023-04-05", None)
    with psycopg.connect(DB) as conn:
        assert (
            one(conn, "select count(*) from public.schedule_line where account_id = %s", (f["id"],))
            == 0
        )
    loaded = _load(f["id"], date(2026, 3, 10))
    assert loaded.facts is not None
    assert loaded.facts.schedule[0].due_date == date(2023, 4, 5)
    assert {x.rebuilt for x in loaded.facts.schedule} == {True}
    with psycopg.connect(DB) as conn:
        result = replay(loaded.facts, loaded.packs, engine_db.book(conn), through=date(2026, 3, 10))
    row = engine_job.summary_row(loaded, result, as_of=date(2026, 3, 10), stamp=1, states={})
    assert row["status"] == "provisional"
    assert [(r["reason"], r["since"], r["detail"]) for r in row["reasons"]] == [
        ("schedule_replaced", "2023-04-05", "rescheduling")
    ]
    assert {(n["code"], n["date"], n["detail"]) for n in row["notes"]} >= {
        ("forclusion_restart_unread", "2023-04-05", "rescheduling:not_recorded:none"),
        ("not_yet_due_capital", "2023-04-05", "424666:rescheduling"),
    }
    assert not any(n["detail"] and "same_day" in n["detail"] for n in row["notes"])
    assert result.limitation == ()
    assert result.totals()["total"] == 424666
    # the contract's lines imported: a table that names no agreement, read both ways (review round 7)
    assert _import(tenant, f, date(2023, 4, 5), None, principal=1000000, months=48) == 1
    imported = _load(f["id"], date(2026, 3, 10))
    assert imported.facts is not None
    assert {x.rebuilt for x in imported.facts.schedule} == {False}
    with psycopg.connect(DB) as conn:
        both = replay(
            imported.facts, imported.packs, engine_db.book(conn), through=date(2026, 3, 10)
        )
    assert [(s.reason, s.since) for s in both.statuses] == [
        ("schedule_same_day_replacement", date(2023, 4, 5))
    ]


def test_a_table_imported_before_a_fact_is_recorded_is_never_read_as_the_one_it_put_in_place() -> (
    None
):
    """Fix round 3 on the stack (new:loan-rescheduled-again-before-the-recorded-table-s-first-instalment-still-computed-
    on-it), a consumer file through the commands and the loader: 4 300,00 €, rescheduled on 2025-10-20, that agreement's
    table imported, due first on 2026-02-20: 21,50 + 20,65 € of interest at 2026-03-31, 4 342,15 €. Rescheduled again on
    2026-01-15, before that instalment: 4 300,00 €, provisional (4 342,15 €, « à jour », on 61fa7ef), until its table is
    imported. Then surendettement measures of 2026-02-10, before that table's first instalment too: they replaced it,
    the file hors calcul from them. The page is given the times that say which came first (« Conditions »)."""
    tenant = bank_tenant()
    f = _loan(tenant, opening=430000)
    last: list[str] = []

    def record(kind: str, day: str, details: dict[str, Any]) -> str:
        fact = str(
            ops(
                tenant,
                "select public.record_account_event(%s, %s, %s, %s, %s, %s, 'fait (test)', %s)",
                str(uuid.uuid4()),
                f["id"],
                kind,
                day,
                json.dumps(details),
                evidence(tenant, f["id"]),
                last[-1] if last else None,
            )
        )
        last.append(fact)
        return fact

    def read() -> tuple[int, list[tuple[str, date | None]], tuple[str, ...]]:
        loaded = _load(f["id"], date(2026, 3, 31))
        assert loaded.facts is not None, loaded.blocked
        with psycopg.connect(DB) as conn:
            result = replay(
                loaded.facts, loaded.packs, engine_db.book(conn), through=date(2026, 3, 31)
            )
        assert {item for item, _event in loaded.facts.since_import} <= {f["item"]}
        since = tuple(event for _item, event in loaded.facts.since_import)
        return result.totals()["total"], [(s.reason, s.since) for s in result.statuses], since

    record("rescheduling", "2025-10-20", {})
    assert _import(tenant, f, date(2026, 2, 20), None, principal=430000) == 1
    assert read() == (434_215, [], ())
    second = record("rescheduling", "2026-01-15", {})
    assert read() == (430_000, [("schedule_replaced", date(2026, 1, 15))], (second,))
    assert _import(tenant, f, date(2026, 2, 20), 1, principal=430000) == 2
    assert read() == (434_215, [], ())
    measures = record("surendettement_measures", "2026-02-10", {"kind": "plan"})
    assert read() == (
        430_000,
        [("surendettement_measures", date(2026, 2, 10))],
        (measures,),
    )
    card = ops(tenant, "select public.account_calc_card(%s)", f["id"])
    imported = datetime.fromisoformat(card["schedule"][0]["recorded_at"])
    assert {
        e["id"] for e in card["events"] if datetime.fromisoformat(e["recorded_at"]) >= imported
    } == {measures}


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
