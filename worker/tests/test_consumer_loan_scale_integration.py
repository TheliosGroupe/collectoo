# ruff: noqa: E501 - SQL fixtures read better unwrapped
"""M3b-4 scale (needs `make up`; plan docs/design/m3b-4-plan.md §9; design §15): the nightly `engine.summary` of
LOAN_FILES consumer instalment loans, at most 5 minutes — the replay's new work on every loan file: the forclusion's
start (C. conso R312-35: the first unregularised incident walked back on the oldest instalments, the restarts, whether
the forclusion was acquired before each) beside M3b-3's schedule rebuild and notice readings.

The world, set-based on the local stack: LOAN_FILES files of example 1's loan (concluded 2023-03-01: the pre-CCD2 pack;
its terms with the capital lent, so the loader rebuilds the 48-line schedule; the opening at our servicing start
2025-08-20), each with its notice (received 2025-11-20, 15 days) and its acceleration (2025-12-10) recorded with a
document of the file; one payment of 100,00 € matched on every tenth file on 2025-11-25 (money pending inside the delay,
read both ways: two probe replays); a rescheduling recorded on every fifth file on 2025-10-01, none of them a file with
money pending (a restart before the acceleration whose schedule is not recorded: the walk-back, the acquisition check
and the restart's reading run; the earlier start kept, review round 1's note `rescheduling:not_recorded:kept`; review
round 5: the loan's figures stop at it, the file provisional, its acceleration not judged).

Measured: the nightly's marking and the `engine` queue drained (chunks of 2,000 files), under 5 minutes; checked: one
summary per file, every acceleration of a file not rescheduled counted with its D312-16 indemnity (8 % of 3 385,76 € =
270,86 €) and its notice's delay noted, the rescheduled files provisional (`schedule_replaced`) with the restart's note,
the pending note on the paid ones, nothing left dirty.

On M3b-3's verified head, as its own test: with `LOAN_PENDING=3`, every file instead holds three payments of 100,00 €
matched on 2025-12-05, the day #33 falls due inside the delay (its last day), and valued one, two and three days
earlier: nine readings, the most an acceleration is read (`readings.PROBE_BUDGET`), every one of them counting it; no
file is rescheduled then (its acceleration would not be judged).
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
#: Money pending a file: 3 on every file, its acceleration at the probe budget, else 1 on every tenth.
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
                ["contractual_interest", "late_interest", "statutory_indemnity"],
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
               select w.account, %s, %s, %s, 'consumer_instalment_loan', 'CL-' || %s || '-' || w.g,
                      'consumer_credit_pre_ccd2', 'EUR', 'in_collection', '2023-03-01' from w""",
            (tenant["servicer"], tenant["client"], tenant["portfolio"], run),
        )
        conn.execute(
            """insert into public.party (id, organization_id, client_organization_id, kind, display_name)
               select w.party, %s, %s, 'natural_person', 'Emprunteur ' || w.g from w""",
            (tenant["servicer"], tenant["client"]),
        )
        conn.execute(
            """insert into public.account_party (account_id, party_id, role, capacity)
               select w.account, w.party, 'borrower', 'consumer' from w"""
        )
        conn.execute(
            """insert into public.claim_item (id, account_id, kind, ref, issue_date, original_minor)
               select w.item, w.account, 'loan_principal', 'CL-' || w.g, '2023-03-01', 1000000 from w"""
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
               select w.account, '{"principal_minor": 1000000, "contract_rate_percent": "6", "rate_type": "fixed",
                 "term_months": 48, "first_due_date": "2023-04-05", "instalment_minor": 23485,
                 "payment_frequency": "monthly", "statutory_indemnity_clause": true}'::jsonb, w.doc, 'ops',
                 'contrat (échelle)' from w"""
        )
        conn.execute(
            """insert into public.account_event (id, account_id, kind, event_date, details, evidence_document_id, source,
                 reason)
               select w.notice, w.account, 'formal_notice', '2025-11-20',
                      '{"received_on": "2025-11-20", "method": "lrar", "regularisation_days": 15}', w.doc, 'ops',
                      'mise en demeure'
               from w"""
        )
        conn.execute(
            """insert into public.account_event (account_id, kind, event_date, details, evidence_document_id, source, reason)
               select w.account, 'acceleration', '2025-12-10', jsonb_build_object('notice_event_id', w.notice), w.doc, 'ops',
                      'déchéance'
               from w"""
        )
        if PENDING == 3:
            conn.execute(
                """insert into public.payment (organization_id, channel, method, amount_minor, currency, booking_date,
                     value_date, status, account_id, match_method, matched_at)
                   select %s, 'psp', 'card', 10000, 'EUR', '2025-12-05', date '2025-12-05' - k, 'matched', w.account,
                          'manual', now()
                   from w cross join generate_series(1, 3) k""",
                (tenant["servicer"],),
            )
        else:
            conn.execute(
                """insert into public.account_event (account_id, kind, event_date, details, evidence_document_id, source, reason)
                   select w.account, 'rescheduling', '2025-10-01', '{}', w.doc, 'ops', 'avenant de rééchelonnement'
                   from w where w.g % 5 = 1"""  # no parameters: psycopg leaves the query as written
            )
            conn.execute(
                """insert into public.payment (organization_id, channel, method, amount_minor, currency, booking_date,
                     status, account_id, match_method, matched_at)
                   select %s, 'psp', 'card', 10000, 'EUR', '2025-11-25', 'matched', w.account, 'manual', now()
                   from w where w.g %% 10 = 0""",
                (tenant["servicer"],),
            )
        files = conn.execute("select account, item from w order by g").fetchall()
    # the openings at our servicing start (the CRD after #29), 200 files a transaction (private.ledger_post creates its
    # working tables per call: thousands in one transaction run out of lock slots)
    for k in range(0, len(files), 200):
        chunk = files[k : k + 200]
        with psycopg.connect(DB) as conn, conn.transaction():
            conn.execute(
                """select count(*) from unnest(%s::uuid[], %s::uuid[]) f (account, item)
                   cross join lateral private.ledger_post(%s, 'adjustment', '2025-08-20', 'opening:' || f.account,
                     jsonb_build_array(
                       jsonb_build_object('book', 'debtor_receivable', 'amount_minor', 424666, 'currency', 'EUR',
                                          'claim_item_id', f.item, 'component', 'principal'),
                       jsonb_build_object('book', 'owner_claim', 'amount_minor', -424666, 'currency', 'EUR',
                                          'component', 'principal')),
                     jsonb_build_object('account_id', f.account, 'reason', 'ouverture (échelle)')) e""",
                ([str(f[0]) for f in chunk], [str(f[1]) for f in chunk], tenant["servicer"]),
            )


def test_the_nightly_summary_of_50k_consumer_loans() -> None:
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
            "select count(*) from public.account_engine_summary where portfolio_id = %s and indemnity_minor = 27086",
            (tenant["portfolio"],),
        )
        delay = one(
            conn,
            """select count(*) from public.account_engine_summary where portfolio_id = %s
                 and notes @> '[{"code": "notice_delay_not_assessed", "date": "2025-12-10", "detail": "15"}]'""",
            (tenant["portfolio"],),
        )
        unread = one(
            conn,
            """select count(*) from public.account_engine_summary where portfolio_id = %s
                 and notes @> '[{"code": "forclusion_restart_unread", "date": "2025-10-01", "detail": "rescheduling:not_recorded:kept"}]'""",
            (tenant["portfolio"],),
        )
        pending = one(
            conn,
            """select count(*) from public.account_engine_summary where portfolio_id = %s
                 and notes @> jsonb_build_array(jsonb_build_object('code', 'payment_pending', 'date', %s::text))""",
            (tenant["portfolio"], "2025-12-02" if PENDING == 3 else "2025-11-25"),
        )
        dirty = one(conn, "select count(*) from private.engine_summary_dirty")
    print(
        f"nightly engine.summary of {files} consumer loans: {total_s:.1f}s (marking {marked_s:.2f}s,"
        f" {messages} messages; the world built in {built_s:.0f}s); statuses {statuses}; {counted} accelerations"
        f" counted with D312-16; {delay} delay notes; {unread} restarts unread; {pending} files with money pending"
    )
    rescheduled = 0 if PENDING == 3 else sum(1 for g in range(1, FILES + 1) if g % 5 == 1)
    assert files == FILES
    assert statuses == {
        k: v for k, v in (("ok", FILES - rescheduled), ("provisional", rescheduled)) if v
    }, statuses
    # the money pending never regularises #30-#32: every reading counts it; a rescheduled file's acceleration, after its
    # table was replaced by one not recorded, is not judged (review round 5)
    assert counted == FILES - rescheduled
    assert delay == FILES - rescheduled
    assert unread == rescheduled
    assert pending == (FILES if PENDING == 3 else FILES // 10)
    assert dirty == 0
    assert total_s < BUDGET_S, total_s
