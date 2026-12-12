# ruff: noqa: E501 - SQL fixtures read better unwrapped
"""M3b-3 (needs `make up`; plan docs/design/m3b-3-plan.md §4, §5.3, §5.4, §7): the professional loan through the
database.

- **Example 2's DB path**: the loan boarded as a file, its contract terms recorded through their command (with the
  capital lent), its notice and acceleration through theirs; the loader rebuilds the schedule from the terms, and an
  imported table gives the same figures; the replay equals the golden case `pack-example-2.d1` to the cent.
- **The schedule import**: a whole table only, a document of the file, the next version, compare and set.
- **Money pending** (brief B3): every state the loader reads — a payment matched or partially allocated on the file, an
  unmatched one the file is a candidate for, the rest of a payment held on another file of the same debtor, a direct
  payment requested, refused and not classified — and what it rejects (an overpayment's review, a refund pending, a
  refused direct payment ops classified); each change marks the file (statement triggers).
"""

from __future__ import annotations

import json
import random
import uuid
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any

import psycopg
import pytest
import yaml
from allocation_helpers import credit, evidence, ops, state, statement
from debit_helpers import import_entries, return_entry
from engine_helpers import carried_to
from integration_helpers import DB, one, ready_mandate, storage
from reconciliation_helpers import pay
from statement_helpers import bank_tenant
from statement_helpers import drain as drain_payments

from collectoo_worker import engine_db, golden, rate_tables
from collectoo_worker.engine import harness, readings
from collectoo_worker.engine import schedule as sched
from collectoo_worker.engine.rates import RateBook
from collectoo_worker.engine.replay import replay
from collectoo_worker.jobs import engine as engine_job
from collectoo_worker.ledger.db import post
from collectoo_worker.ledger.model import Book, Component, EntryDraft, EntryType, Line
from collectoo_worker.payments.rf import rf_make

pytestmark = pytest.mark.integration
EXAMPLE_2 = Path(__file__).parent / "golden" / "professional_loan" / "pack-example-2.d1.yaml"
TERMS = {
    "principal_minor": 5000000,
    "contract_rate_percent": "4.2",
    "rate_type": "fixed",
    "term_months": 60,
    "first_due_date": "2022-07-10",
    "instalment_minor": 92535,
    "payment_frequency": "monthly",
    "late_margin_pp": "3",
    "contractual_indemnity": {"percent": "5", "base": ["principal", "contractual_interest"]},
    "capitalisation_clause": True,
}


@pytest.fixture(autouse=True)
def _rates_through_today(monkeypatch: pytest.MonkeyPatch) -> None:
    """As test_engine_summary_integration: the loaded rates, carried through today's semester by a test row."""

    def book(conn: psycopg.Connection[Any]) -> RateBook:
        return carried_to(rate_tables.fetch_rows(conn), one(conn, "select private.paris_today()"))

    monkeypatch.setattr(engine_db, "book", book)


def _loan(
    tenant: dict[str, Any], *, party: str | None = None, terms: dict[str, Any] | None = TERMS
) -> dict[str, Any]:
    """Example 2's loan as a confirmed professional file: its borrower (`party` shared with another file), the loan item,
    our servicing start 2025-08-20 with the CRD after #38 as the opening, a claim policy, its contract terms."""
    account = str(uuid.uuid4())
    rf = rf_make(f"{random.Random(account).randrange(10**12):012d}")
    with psycopg.connect(DB) as conn, conn.transaction():
        conn.execute(
            """insert into public.account (id, organization_id, client_organization_id, portfolio_id, claim_type_code,
                 external_ref, legal_regime, currency, status, contract_date)
               values (%s, %s, %s, %s, 'professional_loan', %s, 'professional_credit', 'EUR', 'in_collection', '2022-06-01')""",
            (
                account,
                tenant["servicer"],
                tenant["client"],
                tenant["portfolio"],
                f"PRO-{uuid.uuid4().hex[:6]}",
            ),
        )
        if party is None:
            party = str(
                one(
                    conn,
                    """insert into public.party (organization_id, client_organization_id, kind, display_name)
                       values (%s, %s, 'legal_entity', 'Emprunteur SARL') returning id""",
                    (tenant["servicer"], tenant["client"]),
                )
            )
        conn.execute(
            "insert into public.account_party (account_id, party_id, role, capacity) values (%s, %s, 'borrower', 'legal_entity')",
            (account, party),
        )
        item = str(
            one(
                conn,
                """insert into public.claim_item (account_id, kind, ref, issue_date, original_minor)
                   values (%s, 'loan_principal', 'PRO-2022-7', '2022-06-01', 5000000) returning id""",
                (account,),
            )
        )
        conn.execute(
            """insert into public.claim_ownership_period (account_id, owner_organization_id, servicer_organization_id,
                 mandate_type, valid_from) values (%s, %s, %s, 'mandate_amicable', '2025-08-20')""",
            (account, tenant["client"], tenant["servicer"]),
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
                effective_date=date(2025, 8, 20),
                idempotency_key=f"opening:{account}",
                lines=(
                    Line(
                        Book.DEBTOR_RECEIVABLE,
                        1956047,
                        "EUR",
                        uuid.UUID(item),
                        Component("principal"),
                    ),
                    Line(Book.OWNER_CLAIM, -1956047, "EUR", component=Component("principal")),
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
               values (%s, %s, %s, 1, '2025-08-20', %s, 'from_servicing_start', 'art. 4.2', %s, 'accessoires (test)')""",
            (
                mandate,
                tenant["portfolio"],
                account,
                [
                    "contractual_interest",
                    "late_interest",
                    "capitalised_interest",
                    "contractual_indemnity",
                ],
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
    return {"id": account, "item": item, "party": party, "rf": rf}


def _notice_and_acceleration(tenant: dict[str, Any], f: dict[str, Any]) -> tuple[str, str]:
    doc = evidence(tenant, f["id"])
    notice = ops(
        tenant,
        "select public.record_account_event(%s, %s, 'formal_notice', '2025-09-15', %s, %s, 'mise en demeure', null)",
        str(uuid.uuid4()),
        f["id"],
        json.dumps(
            {
                "sent_on": "2025-09-12",
                "received_on": "2025-09-15",
                "method": "lrar",
                "regularisation_days": 8,
            }
        ),
        doc,
    )
    acc = ops(
        tenant,
        "select public.record_account_event(%s, %s, 'acceleration', '2025-09-30', %s, %s, 'déchéance', %s)",
        str(uuid.uuid4()),
        f["id"],
        json.dumps({"notice_event_id": str(notice)}),
        doc,
        str(notice),
    )
    return str(notice), str(acc)


def _load(account: str, as_of: date = date(2026, 10, 31)) -> engine_db.Loaded:
    with psycopg.connect(DB) as conn:
        return engine_db.load(conn, [account], as_of=as_of)[account]


def _compare(f: dict[str, Any], notice: str, acc: str, loaded: engine_db.Loaded) -> None:
    assert loaded.blocked == ()
    assert loaded.facts is not None
    with psycopg.connect(DB) as conn:
        book = engine_db.book(conn)
    result = replay(loaded.facts, loaded.packs, book, through=date(2026, 10, 31))
    text = (
        EXAMPLE_2.read_text(encoding="utf-8")
        .replace("PRO-2022-7", f["item"])
        .replace("id: MED-2", f"id: {notice}")
        .replace("notice_event_id: MED-2", f"notice_event_id: {notice}")
        .replace("id: DT-2", f"id: {acc}")
    )
    case = harness.parse_case(
        yaml.safe_load(text), name="pack-example-2.d1", claim_type="professional_loan"
    )
    assert harness.compare(case, result) == []
    assert result.totals()["total"] == 2214322


def test_example_2_through_the_database_equals_its_golden_case() -> None:
    """The loan's terms (with the capital lent) rebuild its schedule in the loader; the committed pack from
    private.rule_pack_version; the notice and the acceleration from their commands: `pack-example-2.d1` to the cent
    (22 143,22 €), its prescription included."""
    tenant = bank_tenant()
    f = _loan(tenant)
    notice, acc = _notice_and_acceleration(tenant, f)
    loaded = _load(f["id"])
    # r1 and r2 (review round 1: words and references, the same computation); the replay takes r2
    assert [(p.code, p.revision) for p in loaded.packs] == [
        ("professional_loan.professional_credit", 1),
        ("professional_loan.professional_credit", 2),
    ]
    assert loaded.facts is not None
    rebuilt = sched.from_terms(f["item"], TERMS)
    assert isinstance(rebuilt, list) and list(loaded.facts.schedule) == rebuilt
    _compare(f, notice, acc, loaded)
    assert golden.run_case(EXAMPLE_2).diffs == []


def test_an_imported_schedule_wins_and_gives_the_same_figures() -> None:
    """Without the capital lent no schedule is rebuilt (the loan blocked, `schedule_missing`); the contract's table
    imported through its command gives example 2's figures."""
    tenant = bank_tenant()
    terms = {k: v for k, v in TERMS.items() if k != "principal_minor"}
    f = _loan(tenant, terms=terms)
    notice, acc = _notice_and_acceleration(tenant, f)
    loaded = _load(f["id"])
    assert loaded.facts is not None and loaded.facts.schedule == ()
    with psycopg.connect(DB) as conn:
        result = replay(
            loaded.facts, loaded.packs, engine_db.book(conn), through=date(2026, 10, 31)
        )
    assert ("blocked", "schedule_missing", f["item"]) in {
        (s.state, s.reason, s.item_id) for s in result.statuses
    }
    lines = sched.from_terms(f["item"], TERMS)
    assert isinstance(lines, list)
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
    doc = evidence(tenant, f["id"])
    version = ops(
        tenant,
        "select public.import_schedule(%s, %s, %s, %s, 5000000, %s, null)",
        str(uuid.uuid4()),
        f["id"],
        f["item"],
        json.dumps(table),
        doc,
    )
    assert version == 1
    loaded = _load(f["id"])
    # the same lines, imported: never marked rebuilt from the contract's terms
    assert loaded.facts is not None
    assert list(loaded.facts.schedule) == [replace(x, rebuilt=False) for x in lines]
    _compare(f, notice, acc, loaded)
    # an extract (the last line leaves capital) is refused, never completed by a guess
    with pytest.raises(psycopg.errors.CheckViolation, match="never an extract"):
        ops(
            tenant,
            "select public.import_schedule(%s, %s, %s, %s, 5000000, %s, 1)",
            str(uuid.uuid4()),
            f["id"],
            f["item"],
            json.dumps(table[:40]),
            doc,
        )
    # a stale page (the version it showed is not the current one)
    # review round 1 (ENG-6): #42 to #60 renumbered 1 to 19 (the last CRD 0) is a tail, not the contract's table: its first
    # line's capital and the capital remaining after it make 16 980,79 €, not the 50 000,00 € lent — refused, never read
    tail = [{**x, "seq": k + 1} for k, x in enumerate(table[41:])]
    with pytest.raises(
        psycopg.errors.CheckViolation, match="make 1698079, not the capital lent 5000000"
    ):
        ops(
            tenant,
            "select public.import_schedule(%s, %s, %s, %s, 5000000, %s, 1)",
            str(uuid.uuid4()),
            f["id"],
            f["item"],
            json.dumps(tail),
            doc,
        )
    # typed with the tail's own sum, its first due date is not the recorded terms' (a file of one loan; these terms
    # record no capital lent)
    with pytest.raises(
        psycopg.errors.CheckViolation,
        match="the first due date differs from the contract terms' \\(2022-07-10\\)",
    ):
        ops(
            tenant,
            "select public.import_schedule(%s, %s, %s, %s, 1698079, %s, 1)",
            str(uuid.uuid4()),
            f["id"],
            f["item"],
            json.dumps(tail),
            doc,
        )
    with pytest.raises(psycopg.errors.CheckViolation, match="stale page"):
        ops(
            tenant,
            "select public.import_schedule(%s, %s, %s, %s, 5000000, %s, null)",
            str(uuid.uuid4()),
            f["id"],
            f["item"],
            json.dumps(table),
            doc,
        )


def test_a_rescheduling_s_own_table_is_imported_beside_the_contract_s_terms() -> None:
    """On the stack (migration 20261211090600; found on M3b-4): the table a rescheduling put in place has its own
    capital and first due date, and `import_schedule` refused it as not the recorded terms'. Refused until the
    rescheduling is recorded with its document, then the figures follow it — dated before the table's first due date: on
    that day the table may be the one it replaced (`schedule_same_day_replacement`). By hand at 2025-12-31: 19 560,47 € of
    capital, of which 4 560,47 € not yet due (2026-01-20), and the interest of three instalments, 68,46 + 50,96 + 33,46 =
    152,88: 19 713,35 €."""
    tenant = bank_tenant()
    f = _loan(tenant)
    doc = evidence(tenant, f["id"])
    capital, interest = (500000, 500000, 500000, 456047), (6846, 5096, 3346, 1596)
    days = ("2025-10-20", "2025-11-20", "2025-12-20", "2026-01-20")
    table = [
        {
            "seq": k + 1,
            "due_date": day,
            "capital_minor": capital[k],
            "interest_minor": interest[k],
            "crd_after_minor": sum(capital[k + 1 :]),
        }
        for k, day in enumerate(days)
    ]

    def imported() -> Any:
        return ops(
            tenant,
            "select public.import_schedule(%s, %s, %s, %s, 1956047, %s, null)",
            str(uuid.uuid4()),
            f["id"],
            f["item"],
            json.dumps(table),
            doc,
        )

    with pytest.raises(
        psycopg.errors.CheckViolation, match="the capital lent differs from the contract terms'"
    ):
        imported()
    ops(
        tenant,
        "select public.record_account_event(%s, %s, 'rescheduling', '2025-10-15', '{}', %s, 'avenant (test)', null)",
        str(uuid.uuid4()),
        f["id"],
        doc,
    )
    assert imported() == 1
    loaded = _load(f["id"])
    assert loaded.facts is not None
    with psycopg.connect(DB) as conn:
        result = replay(
            loaded.facts, loaded.packs, engine_db.book(conn), through=date(2025, 12, 31)
        )
    assert result.statuses == ()
    assert [(x.date.isoformat(), x.amount_minor) for x in result.schedule_interest] == list(
        zip(days[:3], interest[:3], strict=True)
    )
    assert result.totals()["total"] == 1_971_335
    assert ("not_yet_due_capital", "456047") in {(n.code, n.detail) for n in result.notes}


def test_a_loan_rescheduled_is_not_computed_on_the_table_the_rescheduling_replaced() -> None:
    """On the stack, fix round 2, through the loader: the contract's table, rebuilt from its terms, then its rescheduling
    of 2025-10-20 recorded, then the table it put in place imported. Example 2's loan accelerated on 2025-09-30, its
    notice of 2025-09-15 (8 days) left without effect: 20 961,50 € at 2025-12-31; once rescheduled the figures stop on
    2025-10-20, provisional: 19 628,93 € + 981,45 € of indemnity + 73,31 € of late interest (19 days) = 20 683,69 €; on the
    imported table the acceleration is not read, never « aucune échéance n'était impayée »: 19 628,93 €."""
    tenant = bank_tenant()
    f = _loan(tenant)
    doc = evidence(tenant, f["id"])
    _notice, acc = _notice_and_acceleration(tenant, f)

    def result() -> tuple[int, set[tuple[str, str, str]], set[str]]:
        loaded = _load(f["id"])
        assert loaded.facts is not None and loaded.blocked == ()
        assert len({x.rebuilt for x in loaded.facts.schedule}) == 1
        with psycopg.connect(DB) as conn:
            r = replay(loaded.facts, loaded.packs, engine_db.book(conn), through=date(2025, 12, 31))
        return (
            r.totals()["total"],
            {(s.state, s.reason, s.detail) for s in r.statuses},
            {n.code for n in r.notes},
        )

    assert result() == (2_096_150, set(), set())
    ops(
        tenant,
        "select public.record_account_event(%s, %s, 'rescheduling', '2025-10-20', '{}', %s, 'avenant (test)', %s)",
        str(uuid.uuid4()),
        f["id"],
        doc,
        acc,
    )
    replaced = ("provisional", "schedule_replaced", "rescheduling")
    assert result() == (2_068_369, {replaced}, set())
    table = [
        {
            "seq": k + 1,
            "due_date": day,
            "capital_minor": capital,
            "interest_minor": interest,
            "crd_after_minor": left,
        }
        for k, (day, capital, interest, left) in enumerate(
            (("2025-11-20", 900000, 6846, 1056047), ("2026-06-20", 1056047, 10000, 0))
        )
    ]
    ops(
        tenant,
        "select public.import_schedule(%s, %s, %s, %s, 1956047, %s, null)",
        str(uuid.uuid4()),
        f["id"],
        f["item"],
        json.dumps(table),
        doc,
    )
    assert result() == (1_962_893, set(), {"acceleration_before_table", "not_yet_due_capital"})


def test_a_loan_rescheduled_again_is_not_computed_on_the_table_imported_before_that_fact() -> None:
    """On the stack, fix round 3 (new:loan-rescheduled-again-before-the-recorded-table-s-first-instalment-still-computed-
    on-it), through the loader: `schedule_line.recorded_at` and `account_event.recorded_at` tell which came first. The
    table of the rescheduling of 2025-10-20, due first on 2026-02-20: 19 760,47 € at 2026-03-31; rescheduled again on
    2026-01-15, before that instalment: 19 560,47 €, provisional (19 760,47 €, « à jour », on 38dd832), until that
    agreement's table is imported. The second fact corrected, recorded anew: its table is asked for again."""
    tenant = bank_tenant()
    f = _loan(tenant)
    doc = evidence(tenant, f["id"])
    dues = {
        1: (("2026-02-20", 900000, 20000), ("2026-08-20", 1056047, 10000)),
        2: (("2026-03-20", 900000, 30000), ("2026-09-20", 1056047, 10000)),
    }
    last = [None]

    def record(day: str) -> str:
        last[0] = ops(
            tenant,
            "select public.record_account_event(%s, %s, 'rescheduling', %s, '{}', %s, 'avenant (test)', %s)",
            str(uuid.uuid4()),
            f["id"],
            day,
            doc,
            last[0],
        )
        return str(last[0])

    def imported(which: int, version: int | None) -> None:
        left, table = 1956047, []
        for k, (day, capital, interest) in enumerate(dues[which]):
            left -= capital
            table.append(
                {
                    "seq": k + 1,
                    "due_date": day,
                    "capital_minor": capital,
                    "interest_minor": interest,
                    "crd_after_minor": left,
                }
            )
        ops(
            tenant,
            "select public.import_schedule(%s, %s, %s, %s, 1956047, %s, %s)",
            str(uuid.uuid4()),
            f["id"],
            f["item"],
            json.dumps(table),
            doc,
            version,
        )

    def result() -> tuple[int, list[tuple[str, str]], tuple[tuple[str, str], ...]]:
        loaded = _load(f["id"])
        assert loaded.facts is not None and loaded.blocked == ()
        with psycopg.connect(DB) as conn:
            r = replay(loaded.facts, loaded.packs, engine_db.book(conn), through=date(2026, 3, 31))
        said = [(s.reason, str(s.since)) for s in r.statuses]
        return r.totals()["total"], said, loaded.facts.since_import

    record("2025-10-20")
    imported(1, None)
    assert result() == (1_976_047, [], ())
    second = record("2026-01-15")
    replaced = [("schedule_replaced", "2026-01-15")]
    assert result() == (1_956_047, replaced, ((f["item"], second),))
    imported(2, 1)
    assert result() == (1_986_047, [], ())
    last[0] = ops(
        tenant,
        "select public.void_account_event(%s, %s, 'date corrigée (test)')",
        str(uuid.uuid4()),
        second,
    )
    assert result()[:2] == (1_986_047, [])
    corrected = record("2026-01-16")
    total, said, since = result()
    assert (total, said) == (1_956_047, [("schedule_replaced", "2026-01-16")])
    assert (f["item"], corrected) in since
    imported(2, 2)
    assert result() == (1_986_047, [], ())


def test_a_file_of_several_loans_says_why_no_schedule_is_rebuilt() -> None:
    """Review round 2 (loader mutant L8): the file's terms are one contract's, so in a file of several loans no schedule
    is rebuilt; each loan without an imported table is `schedule_missing` with the reason `several_loans` (« plusieurs
    prêts au dossier, il n'est jamais reconstitué : importez celui de chaque prêt »), never the generic one."""
    tenant = bank_tenant()
    f = _loan(tenant)
    with psycopg.connect(DB) as conn, conn.transaction():
        second = str(
            one(
                conn,
                """insert into public.claim_item (account_id, kind, ref, issue_date, original_minor)
                   values (%s, 'loan_principal', 'PRO-2023-8', '2023-01-15', 100000) returning id""",
                (f["id"],),
            )
        )
    loaded = _load(f["id"])
    assert loaded.facts is not None and loaded.facts.schedule == ()
    assert sorted(loaded.facts.schedule_missing) == sorted(
        [(f["item"], "several_loans"), (second, "several_loans")]
    )
    with psycopg.connect(DB) as conn:
        result = replay(
            loaded.facts, loaded.packs, engine_db.book(conn), through=date(2026, 10, 31)
        )
    assert sorted(
        (s.item_id, s.detail) for s in result.statuses if s.reason == "schedule_missing"
    ) == sorted([(f["item"], "several_loans"), (second, "several_loans")])


def test_a_rebuilt_instalment_that_differs_blocks_the_file() -> None:
    tenant = bank_tenant()
    f = _loan(tenant, terms={**TERMS, "instalment_minor": 92536})
    loaded = _load(f["id"])
    assert [(b.reason, b.item_id) for b in loaded.blocked] == [("schedule_mismatch", f["item"])]


def _psp(  # noqa: PLR0913 - a payment's facts as the matching left them
    tenant: dict[str, Any],
    amount: int,
    booking: date,
    *,
    account: str | None,
    status: str,
    review: str | None = None,
    value: date | None = None,
    currency: str = "EUR",
) -> str:
    """A payment as the matching left it (PSP channel: no bank line needed)."""
    with psycopg.connect(DB) as conn, conn.transaction():
        return str(
            one(
                conn,
                """insert into public.payment (organization_id, channel, method, amount_minor, currency, booking_date,
                     value_date, status, review_reason, account_id, match_method, matched_at)
                   values (%s, 'psp', 'card', %s, %s, %s, %s, %s, %s, %s,
                           case when %s::uuid is null then null else 'manual' end,
                           case when %s::uuid is null then null else now() end) returning id""",
                (
                    tenant["servicer"],
                    amount,
                    currency,
                    booking,
                    value,
                    status,
                    review,
                    account,
                    account,
                    account,
                ),
            )
        )


def _direct(
    tenant: dict[str, Any], account: str, amount: int, paid_on: date, status: str = "requested"
) -> str:
    doc = evidence(tenant, account)
    with psycopg.connect(DB) as conn, conn.transaction():
        dp = str(
            one(
                conn,
                """insert into public.direct_payment (organization_id, client_organization_id, portfolio_id, account_id,
                     currency, amount_minor, paid_on, evidence_document_id, reason, requested_by)
                   values (%s, %s, %s, %s, 'EUR', %s, %s, %s, 'relevé du client', %s) returning id""",
                (
                    tenant["servicer"],
                    tenant["client"],
                    tenant["portfolio"],
                    account,
                    amount,
                    paid_on,
                    doc,
                    tenant["staff"],
                ),
            )
        )
        if status != "requested":
            conn.execute(
                """update public.direct_payment set status = %s, decided_at = now(),
                     refusal_code = case when %s = 'refused' then 'more_than_due' end where id = %s""",
                (status, status, dp),
            )
    return dp


def _allocate(
    tenant: dict[str, Any], f: dict[str, Any], payment: str, amount: int, day: date
) -> None:
    """An allocation of `amount` of `payment` to the file's loan principal, posted as the allocation run posts one
    (4710 pool debit, 4670 credit to the client, the 1100 credit and the 3100 debit)."""
    with psycopg.connect(DB) as conn, conn.transaction():
        conn.execute("select private.ledger_post_set_begin()")
        conn.execute(
            """insert into pg_temp._lps_entry (entry_no, organization_id, entry_type, effective_date, idempotency_key,
                 account_id, payment_id, source_type, source_id)
               values (1, %s, 'allocation', %s, %s, %s, %s, 'allocation_run', %s)""",
            (
                tenant["servicer"],
                day,
                f"alloc:test:{payment}:{f['id']}",
                f["id"],
                payment,
                str(uuid.uuid4()),
            ),
        )
        conn.execute(
            """insert into pg_temp._lps_line (entry_no, line_no, book, amount_minor, currency, claim_item_id, component)
               values (1, 1, 'unallocated_payment', %s, 'EUR', null, null),
                      (1, 2, 'client_payable', %s, 'EUR', null, null),
                      (1, 3, 'debtor_receivable', %s, 'EUR', %s, 'principal'),
                      (1, 4, 'owner_claim', %s, 'EUR', null, 'principal')""",
            (amount, -amount, -amount, f["item"], amount),
        )
        conn.execute("select * from private.ledger_post_set()")


def _take_back(tenant: dict[str, Any], payment: str, day: date, key: str = "back:test:") -> None:
    """The reversal, dated `day`, of the payment's one allocation: a bank return, or a désimputation when `day` is the
    allocation's own (`key`: `unalloc:`, as `public.reverse_allocation` posts it, on the file read)."""
    with psycopg.connect(DB) as conn, conn.transaction():
        conn.execute("select private.ledger_post_set_begin()")
        conn.execute(
            """insert into pg_temp._lps_entry (entry_no, organization_id, entry_type, effective_date, idempotency_key,
                 reverses_entry_id, reason)
               select 1, %s, 'reversal', %s, %s || e.id, e.id, 'test'
               from public.ledger_entry e where e.payment_id = %s and e.entry_type = 'allocation'""",
            (tenant["servicer"], day, key, payment),
        )
        conn.execute("select * from private.ledger_post_set()")


def _cash_out(tenant: dict[str, Any], payment: str, amount: int, day: date) -> str:
    """Money of the payment leaving our account, taken back by the bank or refunded, as
    `private.debit_post_rows` posts it: on no file (4710 debit, 5120 credit). Returns the entry."""
    with psycopg.connect(DB) as conn, conn.transaction():
        conn.execute("select private.ledger_post_set_begin()")
        conn.execute(
            """insert into pg_temp._lps_entry (entry_no, organization_id, entry_type, effective_date, idempotency_key,
                 payment_id, source_type, source_id, reason)
               values (1, %s, 'cash_out', %s, %s, %s, 'bank_transaction', %s, 'Paiement retourné par la banque')""",
            (tenant["servicer"], day, f"cash_out:{uuid.uuid4()}", payment, str(uuid.uuid4())),
        )
        conn.execute(
            """insert into pg_temp._lps_line (entry_no, line_no, book, amount_minor, currency, bank_account_id)
               values (1, 1, 'unallocated_payment', %s, 'EUR', null), (1, 2, 'client_money_cash', %s, 'EUR', %s)""",
            (amount, -amount, tenant["bank"]),
        )
        return str(one(conn, "select entry_id from private.ledger_post_set()", ()))


def _refunded(
    tenant: dict[str, Any], payment: str, amount: int, day: date, back: date | None
) -> None:
    """A refund of a part of the payment, sent back unpaid by the debtor's bank on `back` (`refund_bounce`), or not."""
    refund = _cash_out(tenant, payment, amount, day)
    if back is not None:
        with psycopg.connect(DB) as conn, conn.transaction():
            conn.execute(
                "select * from private.ledger_reverse(%s, %s, 'Remboursement revenu impayé', %s)",
                (refund, f"refund_bounce:{uuid.uuid4()}", back),
            )


def _marked(account: str) -> int:
    with psycopg.connect(DB) as conn:
        return int(
            one(
                conn,
                "select count(*) from private.engine_summary_dirty where account_id = %s",
                (account,),
            )
        )


def test_the_loader_reads_money_pending_in_every_state() -> None:
    tenant = bank_tenant()
    f = _loan(tenant)
    other = _loan(tenant, party=None)  # another debtor: none of its money is this file's
    same = _loan(
        tenant, party=f["party"]
    )  # the same debtor: the rest of its payments is pending here
    with psycopg.connect(DB) as conn, conn.transaction():
        conn.execute(
            "delete from private.engine_summary_dirty where account_id = any(%s::uuid[])",
            ([f["id"], other["id"], same["id"]],),
        )
    matched = _psp(
        tenant, 50000, date(2025, 9, 20), account=f["id"], status="matched", value=date(2025, 9, 19)
    )
    assert _marked(f["id"]) >= 1
    _psp(tenant, 70000, date(2025, 9, 20), account=f["id"], status="matched", review="overpayment")
    held = _psp(tenant, 30000, date(2025, 9, 21), account=same["id"], status="matched")
    others = _psp(tenant, 40000, date(2025, 9, 21), account=other["id"], status="matched")
    loose = _psp(tenant, 20000, date(2025, 9, 22), account=None, status="unmatched")
    with psycopg.connect(DB) as conn, conn.transaction():
        conn.execute(
            """insert into public.payment_match_candidate (payment_id, rank, organization_id, account_id, rule)
               values (%s, 1, %s, %s, 'R4')""",
            (loose, tenant["servicer"], f["id"]),
        )
    _psp(tenant, 10000, date(2025, 9, 22), account=f["id"], status="refund_pending")
    # review round 1 (TEST-1, UI-15): a partially allocated payment's unallocated rest is pending; a refunded or
    # returned one is rejected, never pending. Review round 2: 200,00 € of its 600,00 € allocated to the file in the
    # ledger, so only the 400,00 € left are pending (private.payment_positions), never the whole amount
    partial = _psp(tenant, 60000, date(2025, 9, 19), account=f["id"], status="partially_allocated")
    _allocate(tenant, f, partial, 20000, date(2025, 9, 19))
    _psp(tenant, 11000, date(2025, 9, 22), account=f["id"], status="refunded")
    _psp(tenant, 12000, date(2025, 9, 22), account=f["id"], status="returned")
    # the same debtor's file in another currency: its money is never this file's (a file of another client cannot
    # share the debtor: account_party_same_client)
    dollars = str(uuid.uuid4())
    with psycopg.connect(DB) as conn, conn.transaction():
        conn.execute(
            """insert into public.account (id, organization_id, client_organization_id, portfolio_id, claim_type_code,
                 external_ref, legal_regime, currency, status, contract_date)
               values (%s, %s, %s, %s, 'professional_loan', %s, 'professional_credit', 'USD', 'in_collection',
                       '2022-06-01')""",
            (
                dollars,
                tenant["servicer"],
                tenant["client"],
                tenant["portfolio"],
                f"USD-{uuid.uuid4().hex[:6]}",
            ),
        )
        conn.execute(
            "insert into public.account_party (account_id, party_id, role, capacity) values (%s, %s, 'borrower', 'legal_entity')",
            (dollars, f["party"]),
        )
    _psp(tenant, 13000, date(2025, 9, 21), account=dollars, status="matched", currency="USD")
    requested = _direct(tenant, f["id"], 15000, date(2025, 9, 18))
    refused = _direct(tenant, f["id"], 16000, date(2025, 9, 17), "refused")
    settled = _direct(tenant, f["id"], 17000, date(2025, 9, 16), "refused")
    ops(
        tenant,
        "select public.settle_refused_direct_payment(%s, %s, %s)",
        str(uuid.uuid4()),
        settled,
        "le client confirme n'avoir rien reçu",
    )
    loaded = _load(f["id"])
    assert loaded.facts is not None
    got = sorted((p.id, p.state, p.amount_minor, p.booking, p.value) for p in loaded.facts.pending)
    assert got == sorted(
        [
            (matched, "matched", 50000, date(2025, 9, 20), date(2025, 9, 19)),
            (partial, "partially_allocated", 40000, date(2025, 9, 19), None),
            (held, "held_other_file", 30000, date(2025, 9, 21), None),
            (loose, "unmatched_candidate", 20000, date(2025, 9, 22), None),
            (requested, "direct_requested", 15000, date(2025, 9, 18), None),
            (refused, "direct_refused", 16000, date(2025, 9, 17), None),
        ]
    )
    # another debtor's file sees its own money only; the same debtor's sees this file's matched payment as held there
    other_loaded = _load(other["id"])
    assert other_loaded.facts is not None
    assert [(p.id, p.state) for p in other_loaded.facts.pending] == [(others, "matched")]
    same_loaded = _load(same["id"])
    assert same_loaded.facts is not None
    assert (matched, "held_other_file") in {(p.id, p.state) for p in same_loaded.facts.pending}


def test_money_pending_carries_the_day_of_its_last_bank_return_from_any_file() -> None:
    """The day the ledger would date a new allocation of it (post_allocations' own `not_before`), read wherever the
    payment was allocated: here the debtor's other file. A désimputation, dated the allocation's day, gives none."""
    tenant = bank_tenant()
    f = _loan(tenant)
    same = _loan(tenant, party=f["party"])
    made = date(2025, 8, 25)
    back, undone = (
        _psp(tenant, 185000, made, account=f["id"], status="partially_allocated") for _ in range(2)
    )
    for payment, day in ((back, date(2025, 9, 18)), (undone, made)):
        _allocate(tenant, same, payment, 15000, made)
        _take_back(tenant, payment, day)
    for file, read_as in ((f, "partially_allocated"), (same, "held_other_file")):
        loaded = _load(file["id"])
        assert loaded.facts is not None
        assert {(p.id, p.state, p.amount_minor, p.not_before) for p in loaded.facts.pending} == {
            (back, read_as, 185000, date(2025, 9, 18)),
            (undone, read_as, 185000, None),
        }


def test_a_payment_taken_back_carries_what_the_bank_left_of_it() -> None:
    """`CashEvent.left`: 1 000,00 € of 2025-09-16 allocated, taken back (« désimputés »), then on no file: 250,00 € and
    300,00 € returned by the bank on 2025-09-18, 50,00 € on 2025-09-26; 100,00 € refunded on 2025-09-19 and come back
    unpaid. An allocation that stands carries it too once the bank took money of its payment back; one of a payment
    whole on its files, nothing. What waits carries the same. Inside the notice's delay to 2025-09-23, 450,00 € were
    left, never #39's 925,35 €: the acceleration counts."""
    tenant = bank_tenant()
    f = _loan(tenant)
    _notice_and_acceleration(tenant, f)
    made = date(2025, 9, 16)
    payment, stands = (
        _psp(tenant, 100000, made, account=f["id"], status="matched") for _ in range(2)
    )
    whole = _psp(tenant, 100, made, account=f["id"], status="allocated")
    _allocate(tenant, f, payment, 100000, made)
    _take_back(tenant, payment, made, "unalloc:")
    _allocate(tenant, f, stands, 100, made)
    _allocate(tenant, f, whole, 100, made)
    _cash_out(tenant, stands, 200, date(2025, 9, 18))
    for amount, day in ((25000, 18), (30000, 18), (5000, 26)):
        _cash_out(tenant, payment, amount, date(2025, 9, day))
    refund = _cash_out(tenant, payment, 10000, date(2025, 9, 19))
    with psycopg.connect(DB) as conn, conn.transaction():
        conn.execute(
            "select * from private.ledger_reverse(%s, %s, 'Remboursement revenu impayé', %s)",
            (refund, f"refund_bounce:{uuid.uuid4()}", date(2025, 9, 30)),
        )
    loaded = _load(f["id"], date(2025, 12, 31))
    assert loaded.facts is not None, loaded.blocked
    left = {
        payment: ((made, 100000), (date(2025, 9, 18), 45000), (date(2025, 9, 26), 40000)),
        stands: ((made, 100000), (date(2025, 9, 18), 99800)),
    }
    assert {c.payment_id: c.left for c in loaded.facts.cash} == {**left, whole: ()}
    assert {p.id: p.left for p in loaded.facts.pending} == left
    # the refund come back is none of it: the days it was away are said beside
    away = {payment: ((date(2025, 9, 19), date(2025, 9, 30), 10000),), stands: ()}
    assert {c.payment_id: c.away for c in loaded.facts.cash} == {**away, whole: ()}
    assert {p.id: p.away for p in loaded.facts.pending} == away
    # the other two payments apart
    facts = replace(
        loaded.facts,
        cash=tuple(c for c in loaded.facts.cash if c.payment_id == payment),
        pending=tuple(p for p in loaded.facts.pending if p.id == payment),
    )
    book = golden.book_for(golden.read_case(EXAMPLE_2))
    result = replay(facts, loaded.packs, book, through=date(2025, 12, 31))
    assert [s for s in result.statuses if s.reason == "acceleration_undetermined"] == []
    assert [(c.component, c.amount_minor) for c in result.charges] == [
        ("contractual_indemnity", 98145)
    ]


def _allocated_in_part(
    tenant: dict[str, Any], f: dict[str, Any], payment: str, amount: int
) -> None:
    """One step of the payment's allocation on the file, posted by the allocation run's own function
    (private.post_allocations) as the queue calls it, the plan aside: `amount` on the loan's principal, dated by the
    rule of the ledger (the booking, our start, the last bank return)."""
    with psycopg.connect(DB) as conn, conn.transaction():
        conn.execute("update public.payment set review_reason = null where id = %s", (payment,))
        conn.execute("select private.allocation_begin()")
        conn.execute(
            """insert into pg_temp._alloc_target (payment_id, ord, account_id, outcome, effective_date, policy, inputs_hash)
               select p.id, 1, %s, 'allocate',
                      greatest(p.booking_date, (select min(o.valid_from) from public.claim_ownership_period o
                                                where o.account_id = %s),
                               (select max(e.effective_date) from public.ledger_entry e
                                join public.ledger_entry r on r.id = e.reverses_entry_id
                                where e.payment_id = p.id and e.effective_date > r.effective_date)),
                      '{"accessory_rank": "before_principal", "unclassified": "last"}', repeat('0', 64)
               from public.payment p where p.id = %s""",
            (f["id"], f["id"], payment),
        )
        conn.execute(
            """insert into pg_temp._alloc_line (payment_id, seq, claim_item_id, component, amount_minor)
               values (%s, 1, %s, 'principal', %s)""",
            (payment, f["item"], amount),
        )
        conn.execute(
            "select private.post_allocations(%s, 'ready', 'alloc-1')", (tenant["servicer"],)
        )


def _returned(tenant: dict[str, Any], payment: str, amount: int, day: date) -> None:
    """The bank takes `amount` of the payment back: a statement line naming it, imported, its queue drained."""
    with psycopg.connect(DB) as conn:
        e2e = str(one(conn, "select end_to_end_id from public.payment where id = %s", (payment,)))
        last = one(
            conn,
            """select closing_booked_minor from public.bank_statement where organization_id = %s
               order by to_date desc limit 1""",
            (tenant["servicer"],),
        )
    ref = f"R{uuid.uuid4().hex[:10]}"
    import_entries(
        tenant, storage(), [return_entry(amount, e2e, ref, day)], day=day, opening=int(last)
    )


def _credited(tenant: dict[str, Any], f: dict[str, Any], amount: int, day: date) -> str:
    """A credit naming the file, matched and not yet allocated: its payment."""
    prefix = f"L{uuid.uuid4().hex[:5]}"
    statement_id = pay(
        tenant,
        storage(),
        [credit(amount, "REGLT", rf=f["rf"])],
        prefix=prefix,
        start=day,
        days=1,
        allocate=False,
    )
    with psycopg.connect(DB) as conn:
        return str(
            one(
                conn,
                """select p.id from public.payment p join public.bank_transaction t on t.id = p.bank_transaction_id
                   where t.statement_id = %s and p.account_id = %s""",
                (statement_id, f["id"]),
            )
        )


def test_a_payment_allocated_in_two_steps_then_returned_by_the_bank_was_there_in_the_delay() -> (
    None
):
    """#39's 925,35 € booked on 2025-09-20, allocated as 500,00 then 425,35 € by the real functions, all of it returned
    by the bank on 2025-10-10, after the delay's last day (2025-09-23): one payment, whole that day in every reading,
    so the arrears were settled in time and the acceleration does not count (review round 12). The same payment
    returned inside the delay, on 2025-09-22, paid nothing: the acceleration counts."""
    for returned, counts in ((date(2025, 10, 10), False), (date(2025, 9, 22), True)):
        tenant = bank_tenant()
        f = _loan(tenant)
        _notice_and_acceleration(tenant, f)
        payment = _credited(tenant, f, 92535, date(2025, 9, 20))
        _allocated_in_part(tenant, f, payment, 50000)
        assert state(payment) == ("partially_allocated", "overpayment")
        _allocated_in_part(tenant, f, payment, 42535)
        assert state(payment) == ("allocated", None)
        _returned(tenant, payment, 92535, returned)
        assert state(payment) == ("returned", None)
        loaded = _load(f["id"], date(2025, 12, 31))
        assert loaded.facts is not None, loaded.blocked
        assert sorted((c.amount_minor, c.returned_on) for c in loaded.facts.cash) == [
            (42535, returned),
            (50000, returned),
        ]
        assert {c.left for c in loaded.facts.cash} == {((date(2025, 9, 20), 92535), (returned, 0))}
        assert loaded.facts.pending == ()
        _, undetermined, _, indemnity, _ = _outcomes(f["id"])
        assert undetermined == set()
        assert (indemnity > 0) is counts


@pytest.mark.parametrize(
    ("booked", "valued", "note", "said"),
    [
        # booked on 2025-09-10, the day #39 falls due, valued the day before: at its value date it pays nothing and
        # 19 628,93 € are claimed, at its booking date #39: the booking date is counted
        (
            date(2025, 9, 10),
            date(2025, 9, 9),
            ("payment_booking_date", date(2025, 12, 31), "1:1962893:1870358:EUR:0"),
            "payment_date:2025-09-10:2025-09-09,nothing_due:2025-09-15:2025-09-15:unpaid",
        ),
        # on either side of the notice's receipt, 2025-09-15: the same claim, the value date is counted
        (
            date(2025, 9, 16),
            date(2025, 9, 12),
            ("payment_value_date", date(2025, 9, 12), "2025-09-16:2025-09-12:value"),
            "payment_date:2025-09-16:2025-09-12,nothing_due:2025-09-15:2025-09-15:paid",
        ),
    ],
)
def test_a_payment_s_two_bank_dates_are_read_whichever_the_summary_counts_it_from(
    booked: date, valued: date, note: tuple[str, date, str], said: str
) -> None:
    """The job counts a payment from its booking or its value date, the one that claims less (`value_dates.choose`; M3b-1
    follow-up), and reads the notice's delay on both: undetermined in either case, 18 703,58 € (19 560,47 + #39's 68,46 -
    925,35), as goldens `pack-payment-dates-around-due-date` and `-around-the-receipt`."""
    tenant = bank_tenant()
    f = _loan(tenant)
    _notice_and_acceleration(tenant, f)
    payment = _psp(tenant, 92535, booked, account=f["id"], status="allocated", value=valued)
    _allocate(tenant, f, payment, 92535, booked)
    loaded = _load(f["id"], date(2025, 12, 31))
    assert loaded.facts is not None and loaded.earlier is not None, loaded.blocked
    assert [c.date for c in (*loaded.facts.cash, *loaded.earlier.cash)] == [booked, valued]
    book = golden.book_for(golden.read_case(EXAMPLE_2))
    result = engine_job._replay(loaded, book, date(2025, 12, 31))
    assert result.totals()["total"] == 1870358
    assert note in {(n.code, n.date, n.detail) for n in result.notes}
    reasons = {s.detail for s in result.statuses if s.reason == "acceleration_undetermined"}
    assert reasons == {said}


def test_a_refund_come_back_is_read_from_the_day_it_came_back() -> None:
    """2 000,00 € of 2025-09-05, before #39 falls due (2025-09-10): 1 000,00 € allocated, 1 000,00 € refunded on
    2025-09-08, sent back unpaid on 2025-09-18 (`refund_bounce`), inside the notice's delay, then allocated: the ledger
    dates them that day, beside the first, and so does the delay at the least. Undetermined, 18 703,58 € (golden
    `pack-refund-come-back-in-the-delay`); on e018308 counted, 19 974,50 €, 935,18 € of indemnity in it."""
    tenant = bank_tenant()
    f = _loan(tenant)
    _notice_and_acceleration(tenant, f)
    payment = _credited(tenant, f, 200000, date(2025, 9, 5))
    _allocated_in_part(tenant, f, payment, 100000)
    _refunded(tenant, payment, 100000, date(2025, 9, 8), date(2025, 9, 18))
    _allocated_in_part(tenant, f, payment, 100000)
    booked = date(2025, 9, 5)
    cash, decides, notes, indemnity, total = _outcomes(f["id"])
    assert cash == [(booked, booked), (date(2025, 9, 18), booked)]
    assert (decides, notes) == ({"payment_date:2025-09-05:2025-09-05:sent_back"}, set())
    assert (indemnity, total) == (0, 1_870_358)


@pytest.mark.parametrize("back", [None, date(2025, 9, 26)])
def test_a_refund_away_on_the_delay_s_last_day_is_read_so(back: date | None) -> None:
    """On the stack: 500,00 € of 2025-09-16 matched, 100,00 € of them refunded on 2025-09-20, never come back or sent
    back unpaid on 2025-09-26; 925,35 € of 2025-09-18 allocated. For the loan, the first left the second 425,35 € to pay
    and 100,00 € of #39 are unpaid on the last day, 2025-09-23: undetermined, 18 703,58 €, either way (golden
    `pack-refund-away-on-the-last-day`); on 92b16be « réglé », 18 890,92 €, once it came back."""
    tenant = bank_tenant()
    f = _loan(tenant)
    _notice_and_acceleration(tenant, f)
    first = _credited(tenant, f, 50000, date(2025, 9, 16))
    second = _credited(tenant, f, 92535, date(2025, 9, 18))
    _refunded(tenant, first, 10000, date(2025, 9, 20), back)
    _allocated_in_part(tenant, f, second, 92535)
    loaded = _load(f["id"], date(2025, 12, 31))
    assert loaded.facts is not None
    (waits,) = loaded.facts.pending
    made, gone = (date(2025, 9, 16), 50000), (date(2025, 9, 20), 40000)
    assert waits.left == ((made,) if back else (made, gone))
    assert waits.away == (((date(2025, 9, 20), back, 10000),) if back else ())
    _cash, decides, notes, indemnity, total = _outcomes(f["id"])
    assert (decides, notes) == ({"payment_pending:2025-09-16:matched"}, set())
    assert (indemnity, total) == (0, 1_870_358)


def test_a_refund_come_back_before_our_start_is_read_the_day_it_did() -> None:
    """On the stack: #38's 853,90 € unpaid at our start (2025-08-20); 853,90 € of 2025-08-12, 500,00 € refunded on
    2025-08-13, sent back on 2025-08-16, then allocated by ops: the ledger dates them on our start, the loader says when
    the refund came back. The notice received on 2025-08-14 found the 500,00 € away: paid in its delay (to 2025-08-29), or
    nothing due had they never left: undetermined, 19 560,47 € (golden `pack-refund-come-back-before-our-start`); on
    92b16be « aucune échéance […] impayée »."""
    tenant = bank_tenant()
    f = _loan(tenant)
    with psycopg.connect(DB) as conn, conn.transaction():
        post(
            conn,
            EntryDraft(
                organization_id=uuid.UUID(str(tenant["servicer"])),
                entry_type=EntryType.ADJUSTMENT,
                effective_date=date(2025, 8, 20),
                idempotency_key=f"opening-38:{f['id']}",
                lines=(
                    Line(
                        Book.DEBTOR_RECEIVABLE,
                        85390,
                        "EUR",
                        uuid.UUID(f["item"]),
                        Component("principal"),
                    ),
                    Line(Book.OWNER_CLAIM, -85390, "EUR", component=Component("principal")),
                ),
                account_id=uuid.UUID(f["id"]),
                reason="ouverture de l'échéance 38 (tests du calcul)",
            ),
        )
    doc = evidence(tenant, f["id"])
    received = {"received_on": "2025-08-14", "method": "lrar", "regularisation_days": 15}
    notice = ops(
        tenant,
        "select public.record_account_event(%s, %s, 'formal_notice', '2025-08-14', %s, %s, 'mise en demeure', null)",
        str(uuid.uuid4()),
        f["id"],
        json.dumps(received),
        doc,
    )
    ops(
        tenant,
        "select public.record_account_event(%s, %s, 'acceleration', '2025-09-05', %s, %s, 'déchéance', %s)",
        str(uuid.uuid4()),
        f["id"],
        json.dumps({"notice_event_id": str(notice)}),
        doc,
        str(notice),
    )
    store, day = storage(), date(2025, 8, 12)
    [payment] = statement(
        tenant, store, [credit(85390, "ECHEANCE", rf=f["rf"])], "PRE", day
    ).values()
    assert state(payment) == ("matched", "before_servicing_start")
    _refunded(tenant, payment, 50000, date(2025, 8, 13), date(2025, 8, 16))
    ops(
        tenant,
        "select public.allocate_payment(%s, %s, 'before_servicing_start', null, null, %s)",
        str(uuid.uuid4()),
        payment,
        "solde du cédant vérifié (test)",
    )
    drain_payments(store)
    assert state(payment)[0] == "allocated"
    loaded = _load(f["id"], date(2025, 12, 31))
    assert loaded.facts is not None
    (paid,) = loaded.facts.cash
    assert (paid.date, paid.booking, paid.came) == (date(2025, 8, 20), day, date(2025, 8, 16))
    _cash, decides, notes, indemnity, total = _outcomes(f["id"])
    nothing = "nothing_due:2025-08-14:2025-08-20:paid_or_unpaid"
    assert decides == {f"payment_date:2025-08-12:2025-08-12:sent_back,{nothing}"}
    assert (notes, indemnity, total) == (set(), 0, 1_956_047)


def test_what_waited_beside_a_part_allocated_may_have_been_on_the_file() -> None:
    """1 000,00 € of 2025-09-20, inside the delay: 0,01 € allocated, the rest waiting; the bank returns 100,00 € on
    2025-10-10, then the 900,00 € left are allocated. Undetermined, 18 728,93 €, as with nothing allocated before the
    return (golden `pack-rest-beside-a-part-returned`); on e018308 counted, 20 061,50 €."""
    tenant = bank_tenant()
    f = _loan(tenant)
    _notice_and_acceleration(tenant, f)
    payment = _credited(tenant, f, 100000, date(2025, 9, 20))
    _allocated_in_part(tenant, f, payment, 1)
    _take_back(tenant, payment, date(2025, 10, 10), "return:test:")
    _cash_out(tenant, payment, 10000, date(2025, 10, 10))
    _allocated_in_part(tenant, f, payment, 90000)
    loaded = _load(f["id"], date(2025, 12, 31))
    assert loaded.facts is not None
    left = ((date(2025, 9, 20), 100000), (date(2025, 10, 10), 90000))
    assert [(c.date, c.amount_minor, c.left) for c in loaded.facts.cash] == [
        (date(2025, 9, 20), 1, left),
        (date(2025, 10, 10), 90000, left),
    ]
    _cash, decides, notes, indemnity, total = _outcomes(f["id"])
    assert (decides, notes) == ({"payment_date:2025-09-20:2025-09-20"}, set())
    assert (indemnity, total) == (0, 1_872_893)


def test_money_leaving_a_payment_marks_every_file_it_was_ever_on() -> None:
    """Review round 12: 500,00 € of 2025-09-20 allocated to a loan, taken back by ops and put on another debtor's file,
    then returned by the bank or refunded there. The loader reads what the bank left of it for the first loan too
    (`CashEvent.left`), so its figures are asked again at once, not at the nightly run."""
    tenant = bank_tenant()
    f, other, never = _loan(tenant), _loan(tenant), _loan(tenant)
    _notice_and_acceleration(tenant, f)
    [payment] = statement(
        tenant, storage(), [credit(50000, "REGLT", rf=f["rf"])], "MRK", date(2025, 9, 20)
    ).values()
    with psycopg.connect(DB) as conn:
        entries = [
            str(r[0])
            for r in conn.execute(
                "select id from public.ledger_entry where payment_id = %s and entry_type = 'allocation'",
                (payment,),
            ).fetchall()
        ]
    assert entries
    ops(
        tenant,
        "select public.reverse_allocation(%s, %s, %s, %s::uuid[], 'mauvais dossier')",
        str(uuid.uuid4()),
        payment,
        f["id"],
        entries,
    )
    ops(
        tenant,
        "select public.unassign_payment(%s, %s, 'mauvais dossier')",
        str(uuid.uuid4()),
        payment,
    )
    ops(
        tenant,
        "select public.assign_payment(%s, %s, %s, null, 'le bon dossier')",
        str(uuid.uuid4()),
        payment,
        json.dumps([{"account_id": other["id"]}]),
    )
    drain_payments(storage())
    assert state(payment) == ("allocated", None)
    _unmark(f, other, never)
    _returned(tenant, payment, 50000, date(2025, 10, 10))
    assert state(payment) == ("returned", None)
    assert [_marked(x["id"]) > 0 for x in (f, other, never)] == [True, True, False]
    loaded = _load(f["id"], date(2025, 12, 31))
    assert loaded.facts is not None
    assert [c.left for c in loaded.facts.cash] == [
        ((date(2025, 9, 20), 50000), (date(2025, 10, 10), 0))
    ]
    # part of a payment refunded, then the refund come back unpaid: its status does not change
    held = _psp(tenant, 60000, date(2025, 9, 20), account=other["id"], status="partially_allocated")
    _allocate(tenant, f, held, 10000, date(2025, 9, 20))
    _take_back(tenant, held, date(2025, 9, 20), "unalloc:")
    _allocate(tenant, other, held, 10000, date(2025, 9, 20))
    _unmark(f, other, never)
    refund = _cash_out(tenant, held, 1000, date(2025, 10, 11))
    assert [_marked(x["id"]) > 0 for x in (f, other, never)] == [True, True, False]
    _unmark(f, other, never)
    with psycopg.connect(DB) as conn, conn.transaction():
        conn.execute(
            "select * from private.ledger_reverse(%s, %s, 'Remboursement revenu impayé', %s)",
            (refund, f"refund_bounce:{uuid.uuid4()}", date(2025, 10, 12)),
        )
    assert [_marked(x["id"]) > 0 for x in (f, other, never)] == [True, True, False]


def _unmark(*files: dict[str, Any]) -> None:
    with psycopg.connect(DB) as conn, conn.transaction():
        conn.execute(
            "delete from private.engine_summary_dirty where account_id = any(%s::uuid[])",
            ([f["id"] for f in files],),
        )


def test_a_refused_direct_payment_classified_by_ops_is_no_longer_pending_and_marks_the_file() -> (
    None
):
    tenant = bank_tenant()
    f = _loan(tenant)
    refused = _direct(tenant, f["id"], 16000, date(2025, 9, 17), "refused")
    loaded = _load(f["id"])
    assert loaded.facts is not None and [p.id for p in loaded.facts.pending] == [refused]
    with psycopg.connect(DB) as conn, conn.transaction():
        conn.execute("delete from private.engine_summary_dirty where account_id = %s", (f["id"],))
    # ops classify it: no longer pending, the file marked
    ops(
        tenant,
        "select public.settle_refused_direct_payment(%s, %s, %s)",
        str(uuid.uuid4()),
        refused,
        "non reçu",
    )
    assert _marked(f["id"]) >= 1
    loaded = _load(f["id"])
    assert loaded.facts is not None and loaded.facts.pending == ()
    # only a refused one, once
    with pytest.raises(psycopg.errors.CheckViolation, match="already classified"):
        ops(
            tenant,
            "select public.settle_refused_direct_payment(%s, %s, %s)",
            str(uuid.uuid4()),
            refused,
            "encore",
        )
    requested = _direct(tenant, f["id"], 1000, date(2025, 9, 18))
    with pytest.raises(psycopg.errors.CheckViolation, match="only a refused one"):
        ops(
            tenant,
            "select public.settle_refused_direct_payment(%s, %s, %s)",
            str(uuid.uuid4()),
            requested,
            "x",
        )


def test_the_summary_says_what_decides_an_undetermined_acceleration() -> None:
    """The job writes `acceleration_undetermined` with its token and the pending note (brief B3): 925,35 € matched on
    2025-09-20, inside the notice's delay, may have paid #39."""
    tenant = bank_tenant()
    f = _loan(tenant)
    _notice_and_acceleration(tenant, f)
    matched = _psp(tenant, 92535, date(2025, 9, 20), account=f["id"], status="matched")
    with psycopg.connect(DB) as conn, conn.transaction():
        engine_job.summarize(conn, DB, str(tenant["servicer"]))
    with psycopg.connect(DB) as conn:
        s = dict(
            one(
                conn,
                "select to_jsonb(s) from public.account_engine_summary s where s.account_id = %s",
                (f["id"],),
            )
        )
    assert s["status"] == "blocked"
    assert {(r["reason"], r.get("detail")) for r in s["reasons"]} >= {
        ("acceleration_undetermined", "payment_pending:2025-09-20:matched")
    }
    # one note per money, led by the loan whose acceleration it may change (review round 1, ENG-7, UI-7)
    assert {
        "code": "payment_pending",
        "item_id": f["item"],
        "date": "2025-09-20",
        "detail": f"matched:{matched}",
    } in s["notes"]
    assert matched


def test_a_payment_taken_back_is_read_once() -> None:
    """Review round 1 (ENG-4): a payment allocated then « Désimputer » (public.reverse_allocation: matched, review reason
    `allocation_reversed`, still on the file) is the allocation taken back and the money pending again — one money,
    read once: 500,00 € never pays #39 (925,35 €) in any reading, so the acceleration counts."""
    tenant = bank_tenant()
    f = _loan(tenant)
    _notice_and_acceleration(tenant, f)
    ids = statement(
        tenant, storage(), [credit(50000, "REGLT", rf=f["rf"])], "TBK", date(2025, 9, 20)
    )
    [payment] = ids.values()
    with psycopg.connect(DB) as conn:
        entries = [
            str(r[0])
            for r in conn.execute(
                """select e.id from public.ledger_entry e
                   where e.payment_id = %s and e.entry_type = 'allocation'
                     and not exists (select 1 from public.ledger_entry r where r.reverses_entry_id = e.id)""",
                (payment,),
            ).fetchall()
        ]
    assert entries, "the statement's credit is allocated to the file"
    ops(
        tenant,
        "select public.reverse_allocation(%s, %s, %s, %s::uuid[], %s)",
        str(uuid.uuid4()),
        payment,
        f["id"],
        entries,
        "mauvaise imputation",
    )
    loaded = _load(f["id"], date(2025, 12, 31))
    assert loaded.facts is not None
    taken = [c for c in loaded.facts.cash if c.payment_id == payment]
    assert [c.undone_on is not None for c in taken] == [True]
    assert [(p.id, p.state, p.amount_minor) for p in loaded.facts.pending] == [
        (payment, "matched", 50000)
    ]
    assert loaded.facts.pending[0].not_before is None  # no bank return
    found = readings.uncertain(loaded.facts.cash, loaded.facts.pending, date(2025, 9, 23))
    assert [u.token for u in found] == ["payment_taken_back:2025-09-20"]  # one input, never two
    result = replay(
        loaded.facts,
        loaded.packs,
        golden.book_for(golden.read_case(EXAMPLE_2)),
        through=date(2025, 12, 31),
    )
    assert [s for s in result.statuses if s.reason == "acceleration_undetermined"] == []
    assert [(c.component, c.amount_minor) for c in result.charges] == [
        ("contractual_indemnity", 98145)
    ]


def _outcomes(account: str) -> tuple[list[tuple[date, date | None]], set[str], set[str], int, int]:
    """The file through the loader: its cash (day, booking), what its acceleration's statuses and notes say, the
    indemnity charged and the total at 2025-12-31."""
    loaded = _load(account, date(2025, 12, 31))
    assert loaded.facts is not None, loaded.blocked
    result = replay(
        loaded.facts,
        loaded.packs,
        golden.book_for(golden.read_case(EXAMPLE_2)),
        through=date(2025, 12, 31),
    )
    return (
        [(c.date, c.booking) for c in loaded.facts.cash],
        {s.detail or "" for s in result.statuses if s.reason == "acceleration_undetermined"},
        {n.code for n in result.notes if n.code.startswith("acceleration")},
        sum(c.amount_minor for c in result.charges),
        result.totals()["total"],
    )


@pytest.mark.parametrize(
    ("received", "days", "booked", "waiting", "allocated"),
    [
        # received 2025-08-11, last day 2025-08-18, before our start 2025-08-20; paid 2025-08-13 inside the delay:
        # nothing says what the seller's undated payments left unpaid at the receipt
        (
            "2025-08-11",
            5,
            date(2025, 8, 13),
            "before_servicing_start:2025-08-18,nothing_due:2025-08-11:2025-08-11:paid_or_unpaid",
            (
                "before_servicing_start:2025-08-18,nothing_due:2025-08-11:2025-08-11:paid_or_unpaid",
                1962893,
            ),
        ),
        # received on our start, 15 days; paid 2025-08-18, before it: nothing was unpaid when received
        (
            "2025-08-20",
            15,
            date(2025, 8, 18),
            "nothing_due:2025-08-20:2025-08-20:unpaid",
            (None, 1981627),
        ),
    ],
)
def test_a_payment_booked_before_our_start_is_read_at_its_own_date_once_allocated(
    received: str, days: int, booked: date, waiting: str, allocated: tuple[str | None, int]
) -> None:
    """Review round 10 (new:early-money-before-receipt-on-our-start-said-paid, new:pre-start-payment-in-a-delay-ended-
    before-our-start-read-at-our-start): the ledger dates the allocation of a payment booked before our servicing start
    on our start. #38's 853,90 € of capital are open at it; paid before it, they were read as paid on it: « régularisé »
    of a notice that found nothing unpaid, or 981,45 € of indemnity (5 % x 19 628,93) on an acceleration read
    undetermined while the payment waited. No payment: the acceleration counts, 5 % x (19 560,47 + 853,90 + #39's
    68,46 € of interest = 20 482,83) = 1 024,14 €. Paid: 19 560,47 + 68,46 = 19 628,93 €, 853,90 € more while the
    payment waits; nothing due at the receipt, the loan runs on its schedule: the interest of #40 to #42 is due too,
    65,46 + 62,45 + 59,43 = 187,34 €."""
    tenant = bank_tenant()
    f = _loan(tenant)
    with psycopg.connect(DB) as conn, conn.transaction():
        post(
            conn,
            EntryDraft(
                organization_id=uuid.UUID(str(tenant["servicer"])),
                entry_type=EntryType.ADJUSTMENT,
                effective_date=date(2025, 8, 20),
                idempotency_key=f"opening-38:{f['id']}",
                lines=(
                    Line(
                        Book.DEBTOR_RECEIVABLE,
                        85390,
                        "EUR",
                        uuid.UUID(f["item"]),
                        Component("principal"),
                    ),
                    Line(Book.OWNER_CLAIM, -85390, "EUR", component=Component("principal")),
                ),
                account_id=uuid.UUID(f["id"]),
                reason="échéance n° 38 impayée (tests du calcul)",
            ),
        )
    doc = evidence(tenant, f["id"])
    notice = ops(
        tenant,
        "select public.record_account_event(%s, %s, 'formal_notice', %s, %s, %s, 'mise en demeure', null)",
        str(uuid.uuid4()),
        f["id"],
        received,
        json.dumps({"received_on": received, "method": "lrar", "regularisation_days": days}),
        doc,
    )
    ops(
        tenant,
        "select public.record_account_event(%s, %s, 'acceleration', '2025-09-10', %s, %s, 'déchéance', %s)",
        str(uuid.uuid4()),
        f["id"],
        json.dumps({"notice_event_id": str(notice)}),
        doc,
        str(notice),
    )
    assert _outcomes(f["id"])[1:4] == (set(), set(), 102414)

    store = storage()
    [payment] = statement(
        tenant, store, [credit(85390, "ECHEANCE", rf=f["rf"])], "PRE", booked
    ).values()
    assert state(payment) == ("matched", "before_servicing_start")
    cash, said, notes, indemnity, claimed = _outcomes(f["id"])
    assert (cash, notes, indemnity, claimed) == ([], set(), 0, 2048283)
    assert said == {f"payment_pending:{booked}:matched,{waiting}"}

    ops(
        tenant,
        "select public.allocate_payment(%s, %s, 'before_servicing_start', null, null, %s)",
        str(uuid.uuid4()),
        payment,
        "solde du cédant vérifié (test)",
    )
    drain_payments(store)
    assert state(payment)[0] == "allocated"
    cash, said, notes, indemnity, claimed = _outcomes(f["id"])
    assert cash == [(date(2025, 8, 20), booked)]  # the ledger's day, its own beside it
    decided_by, total = allocated
    if decided_by is None:
        assert (said, notes) == (set(), {"acceleration_nothing_due"})
    else:
        assert (said, notes) == ({decided_by}, set())
    assert (indemnity, claimed) == (0, total)
