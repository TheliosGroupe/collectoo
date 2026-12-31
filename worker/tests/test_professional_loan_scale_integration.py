# ruff: noqa: E501 - SQL fixtures read better unwrapped
"""M3b-3 scale (needs `make up`; plan docs/design/m3b-3-plan.md §9; brief B3, B5; design §15): the nightly
`engine.summary` of LOAN_FILES professional loans, at most 5 minutes — the loader's new reads (each loan's schedule
rebuilt from its terms, the money pending) and the notice readings' probe replays on every file.

The world, set-based on the local stack: LOAN_FILES files of example 2's loan (its terms with the capital lent, so the
loader rebuilds the 60-line schedule; the opening at our servicing start 2025-08-20), each with its notice (received
2025-09-15, 8 days) and its acceleration (2025-09-30) recorded with a document of the file — so every file's
acceleration is read through a probe replay of its delay —, and one payment of 100,00 € matched on every tenth file
on 2025-09-20 (money pending inside the delay, read both ways: rejected, or at its date — two probe replays).

Measured: the nightly's marking and the `engine` queue drained (chunks of 2,000 files), under 5 minutes; checked: one
summary per file, every acceleration counted (100,00 € never pays #39), the pending note on the paid files, nothing
left dirty.

Review round 1 (PERF-1; the money of review round 12, whose two ends read any number of payments in two readings): with
`LOAN_PENDING=3`, every file instead holds three payments of 100,00 € matched on 2025-09-08, two days before #39 falls
due, and valued the day before, three and four days later — kept for #39 or not where made before it: nine readings
(fix round 11 on the stack: the heaviest found of those counted), every file's acceleration at the probe budget
(`readings.PROBE_BUDGET`, the most an acceleration is read; review round 2: each acceleration's budget), every
acceleration still counted.
"""

from __future__ import annotations

import os
import time
import uuid
from typing import Any

import psycopg
import pytest
from engine_helpers import carried_to
from integration_helpers import DB, one, ready_mandate
from statement_helpers import bank_tenant
from test_engine_summary_scale_integration import _nightly, _quiet

from collectoo_worker import engine_db, rate_tables
from collectoo_worker.engine.rates import RateBook

pytestmark = pytest.mark.integration
FILES = int(os.environ.get("LOAN_FILES", "50000"))
#: Money pending a file: 3 on every file, its acceleration at the probe budget (review round 1, PERF-1), else 1 on every
#: tenth.
PENDING = int(os.environ.get("LOAN_PENDING", "1"))
BUDGET_S = 300


@pytest.fixture(autouse=True)
def _rates_through_today(monkeypatch: pytest.MonkeyPatch) -> None:
    def book(conn: psycopg.Connection[Any]) -> RateBook:
        return carried_to(rate_tables.fetch_rows(conn), one(conn, "select private.paris_today()"))

    monkeypatch.setattr(engine_db, "book", book)


def _world(tenant: dict[str, Any]) -> None:
    run = uuid.uuid4().hex[:8]
    with psycopg.connect(DB) as conn, conn.transaction():
        mandate = one(
            conn, "select mandate_id from public.portfolio where id = %s", (tenant["portfolio"],)
        )
        if mandate is None:
            mandate = ready_mandate(conn, tenant, f"M-{run}")
        policy_doc = one(
            conn,
            """insert into public.document (organization_id, client_organization_id, kind, storage_path, sha256, mime_type)
               values (%s, %s, 'mandate_document', %s, %s, 'application/pdf') returning id""",
            (tenant["servicer"], tenant["client"], f"client/test/{uuid.uuid4()}.pdf", "c" * 64),
        )
        conn.execute(
            """insert into public.claim_policy (mandate_id, portfolio_id, version, effective_from, claimed_components,
                 pre_cutoff, mandate_clause_ref, evidence_document_id, reason)
               values (%s, %s, 1, '2025-08-20', %s, 'from_servicing_start', 'art. 4.2', %s, 'accessoires (échelle)')""",
            (
                mandate,
                tenant["portfolio"],
                [
                    "contractual_interest",
                    "late_interest",
                    "capitalised_interest",
                    "contractual_indemnity",
                ],
                policy_doc,
            ),
        )
        conn.execute(
            """create temp table w on commit drop as
               select g, gen_random_uuid() as account, gen_random_uuid() as item, gen_random_uuid() as party,
                      gen_random_uuid() as doc, gen_random_uuid() as notice
               from generate_series(1, %s) g""",
            (FILES,),
        )
        conn.execute(
            """insert into public.account (id, organization_id, client_organization_id, portfolio_id, claim_type_code,
                 external_ref, legal_regime, currency, status, contract_date)
               select w.account, %s, %s, %s, 'professional_loan', 'PL-' || %s || '-' || w.g, 'professional_credit',
                      'EUR', 'in_collection', '2022-06-01' from w""",
            (tenant["servicer"], tenant["client"], tenant["portfolio"], run),
        )
        conn.execute(
            """insert into public.party (id, organization_id, client_organization_id, kind, display_name)
               select w.party, %s, %s, 'legal_entity', 'Emprunteur ' || w.g from w""",
            (tenant["servicer"], tenant["client"]),
        )
        conn.execute(
            """insert into public.account_party (account_id, party_id, role, capacity)
               select w.account, w.party, 'borrower', 'legal_entity' from w"""
        )
        conn.execute(
            """insert into public.claim_item (id, account_id, kind, ref, issue_date, original_minor)
               select w.item, w.account, 'loan_principal', 'PL-' || w.g, '2022-06-01', 5000000 from w"""
        )
        conn.execute(
            """insert into public.claim_ownership_period (account_id, owner_organization_id, servicer_organization_id,
                 mandate_type, valid_from)
               select w.account, %s, %s, 'mandate_amicable', '2025-08-20' from w""",
            (tenant["client"], tenant["servicer"]),
        )
        conn.execute(
            """insert into public.document (id, organization_id, client_organization_id, account_id, kind, storage_path,
                 sha256, mime_type)
               select w.doc, %s, %s, w.account, 'evidence', 'scale/' || w.doc || '.pdf', repeat('a', 64), 'application/pdf'
               from w""",
            (tenant["servicer"], tenant["client"]),
        )
        conn.execute(
            """insert into public.contract_terms (account_id, terms, evidence_document_id, source, reason)
               select w.account, '{"principal_minor": 5000000, "contract_rate_percent": "4.2", "rate_type": "fixed",
                 "term_months": 60, "first_due_date": "2022-07-10", "instalment_minor": 92535,
                 "payment_frequency": "monthly", "late_margin_pp": "3",
                 "contractual_indemnity": {"percent": "5", "base": ["principal", "contractual_interest"]},
                 "capitalisation_clause": true}'::jsonb, w.doc, 'ops', 'contrat (échelle)' from w"""
        )
        conn.execute(
            """insert into public.account_event (id, account_id, kind, event_date, details, evidence_document_id, source,
                 reason)
               select w.notice, w.account, 'formal_notice', '2025-09-15',
                      '{"received_on": "2025-09-15", "method": "lrar", "regularisation_days": 8}', w.doc, 'ops', 'mise en demeure'
               from w"""
        )
        conn.execute(
            """insert into public.account_event (account_id, kind, event_date, details, evidence_document_id, source, reason)
               select w.account, 'acceleration', '2025-09-30', jsonb_build_object('notice_event_id', w.notice), w.doc, 'ops',
                      'déchéance'
               from w"""
        )
        if PENDING == 3:
            conn.execute(
                """insert into public.payment (organization_id, channel, method, amount_minor, currency, booking_date,
                     value_date, status, account_id, match_method, matched_at)
                   select %s, 'psp', 'card', 10000, 'EUR', '2025-09-08', date '2025-09-08' + k, 'matched', w.account,
                          'manual', now()
                   from w cross join unnest(array[-1, 3, 4]) k""",
                (tenant["servicer"],),
            )
        else:
            conn.execute(
                """insert into public.payment (organization_id, channel, method, amount_minor, currency, booking_date,
                     status, account_id, match_method, matched_at)
                   select %s, 'psp', 'card', 10000, 'EUR', '2025-09-20', 'matched', w.account, 'manual', now()
                   from w where w.g %% 10 = 0""",
                (tenant["servicer"],),
            )
        files = conn.execute("select account, item from w order by g").fetchall()
    # the openings at our servicing start (the CRD after #38), 200 files a transaction (private.ledger_post creates its
    # working tables per call: thousands in one transaction run out of lock slots)
    for k in range(0, len(files), 200):
        chunk = files[k : k + 200]
        with psycopg.connect(DB) as conn, conn.transaction():
            conn.execute(
                """select count(*) from unnest(%s::uuid[], %s::uuid[]) f (account, item)
                   cross join lateral private.ledger_post(%s, 'adjustment', '2025-08-20', 'opening:' || f.account,
                     jsonb_build_array(
                       jsonb_build_object('book', 'debtor_receivable', 'amount_minor', 1956047, 'currency', 'EUR',
                                          'claim_item_id', f.item, 'component', 'principal'),
                       jsonb_build_object('book', 'owner_claim', 'amount_minor', -1956047, 'currency', 'EUR',
                                          'component', 'principal')),
                     jsonb_build_object('account_id', f.account, 'reason', 'ouverture (échelle)')) e""",
                ([str(f[0]) for f in chunk], [str(f[1]) for f in chunk], tenant["servicer"]),
            )


def test_the_nightly_summary_of_50k_professional_loans() -> None:
    tenant = bank_tenant()
    started = time.monotonic()
    _world(tenant)
    built_s = time.monotonic() - started
    with psycopg.connect(DB) as conn, conn.transaction():
        conn.execute(
            "analyze public.account, public.claim_item, public.account_event, public.contract_terms, public.payment"
        )
    _quiet()
    marked_s, total_s, messages = _nightly()
    with psycopg.connect(DB) as conn:
        files = one(
            conn,
            "select count(*) from public.account where portfolio_id = %s",
            (tenant["portfolio"],),
        )
        statuses: dict[str, int] = dict(
            conn.execute(
                "select status, count(*) from public.account_engine_summary where portfolio_id = %s group by status",
                (tenant["portfolio"],),
            ).fetchall()
        )
        counted = one(
            conn,
            """select count(*) from public.account_engine_summary where portfolio_id = %s and indemnity_minor = 98145""",
            (tenant["portfolio"],),
        )
        pending = one(
            conn,
            """select count(*) from public.account_engine_summary where portfolio_id = %s
                 and notes @> jsonb_build_array(jsonb_build_object('code', 'payment_pending', 'date', %s::text))""",
            (tenant["portfolio"], "2025-09-08" if PENDING == 3 else "2025-09-20"),
        )
        dirty = one(conn, "select count(*) from private.engine_summary_dirty")
    print(
        f"nightly engine.summary of {files} professional loans: {total_s:.1f}s (marking {marked_s:.2f}s,"
        f" {messages} messages; the world built in {built_s:.0f}s); statuses {statuses}; {counted} accelerations"
        f" counted; {pending} files with money pending"
    )
    assert files == FILES
    assert statuses == {"ok": FILES}, statuses
    assert (
        counted == FILES
    )  # 100,00 € pending never pays #39: every reading counts the acceleration
    assert pending == (FILES if PENDING == 3 else FILES // 10)
    assert dirty == 0
    assert total_s < BUDGET_S, total_s
