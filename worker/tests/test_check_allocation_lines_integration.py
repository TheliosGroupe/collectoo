# ruff: noqa: E501 - SQL fixtures read better unwrapped
"""M3a-3 (needs `make up`; design docs/design/m3-calculation.md §9.4 c, plan docs/design/m3a-3-plan.md §4):
`private.check_allocation_lines()`, extracted from `private.post_allocations` so that the engine's re-posted
allocations pass the same checks, says what the inline code it replaced said.

The inline code — the two blocks of `post_allocations` in `20261204090000_close_out_carried.sql` (« An item as
a whole » and « 1343-1 … ») — is read from that migration file and run in a temporary function over the plan's
working tables; the extracted function over `pg_temp._cal_line` filled from the same plan, as the redefined
`post_allocations` fills it. On random files (items with principal and interest openings, later corrections up
and down at random dates) and random plans (payments in date order, lines on random items and components), both
accept or both refuse, with the same SQLSTATE and message.
"""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import psycopg
import pytest
from hypothesis import HealthCheck, event, given, settings
from hypothesis import strategies as st
from integration_helpers import DB

pytestmark = pytest.mark.integration

MIGRATION = (
    Path(__file__).resolve().parents[2]
    / "supabase"
    / "migrations"
    / "20261204090000_close_out_carried.sql"
)
START = date(2026, 9, 30)


def _old_blocks() -> str:
    """The two blocks of post_allocations (M2c-7f-3) the extraction replaced, verbatim."""
    text = MIGRATION.read_text()
    body = text[text.index("create or replace function private.post_allocations(") :]
    first = body.index("  -- An item as a whole (review fix)")
    last = body.index("  -- One allocation entry per (payment, file)")
    return body[first:last]


OLD = f"""
create function pg_temp.old_checks() returns void language plpgsql set search_path = '' as $f$
declare
  v_bad text;
  v_interest text[];
  v_principal text[];
begin
{_old_blocks()}
end $f$;
"""


def _outcome(conn: psycopg.Connection[Any], sql: str) -> str:
    try:
        with conn.transaction():
            conn.execute(sql)
    except psycopg.Error as exc:
        return f"{exc.sqlstate} {exc.diag.message_primary}"
    return "ok"


def _post(  # noqa: PLR0913, PLR0917 - one ledger line's facts
    conn: psycopg.Connection[Any], org: uuid.UUID, file: uuid.UUID, item: uuid.UUID,
    component: str, amount: int, day: date, key: str,
) -> None:  # fmt: skip
    conn.execute(
        """select private.ledger_post(%s, 'adjustment', %s, %s,
             jsonb_build_array(
               jsonb_build_object('book', 'debtor_receivable', 'amount_minor', %s::bigint, 'currency', 'EUR',
                                  'claim_item_id', %s::text, 'component', %s::text),
               jsonb_build_object('book', 'owner_claim', 'amount_minor', -%s::bigint, 'currency', 'EUR',
                                  'component', %s::text)),
             jsonb_build_object('account_id', %s::text, 'reason', 'test'))""",
        (org, day, key, amount, str(item), component, amount, component, str(file)),
    )


_COMPONENTS = st.sampled_from(["principal", "accrued_interest"])
_items = st.integers(min_value=1, max_value=3)
_history = st.lists(
    st.tuples(st.integers(0, 2), _COMPONENTS, st.integers(-3000, 3000), st.integers(1, 25)),
    max_size=6,
)
_plans = st.lists(
    st.tuples(
        st.integers(0, 30),  # the payment's date, from the servicing start
        st.lists(
            st.tuples(st.integers(0, 2), _COMPONENTS, st.integers(1, 9000)), min_size=1, max_size=4
        ),
    ),
    min_size=1,
    max_size=3,
)


@settings(
    max_examples=120,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large],
)
@given(
    items=_items,
    openings=st.lists(
        st.tuples(st.integers(0, 9000), st.integers(0, 3000)), min_size=3, max_size=3
    ),
    history=_history,
    plans=_plans,
)
def test_the_extracted_check_says_what_the_inline_code_said(
    items: int,
    openings: list[tuple[int, int]],
    history: list[tuple[int, str, int, int]],
    plans: list[tuple[int, list[tuple[int, str, int]]]],
) -> None:
    with psycopg.connect(DB) as conn, conn.transaction(force_rollback=True):
        org, client, portfolio, file = (uuid.uuid4() for _ in range(4))
        conn.execute(
            "insert into public.organization (id, kind, legal_name) values (%s, 'servicer', 'S')",
            (org,),
        )
        conn.execute(
            """insert into public.organization (id, kind, servicer_organization_id, legal_name)
               values (%s, 'creditor_client', %s, 'C')""",
            (client, org),
        )
        conn.execute(
            """insert into public.portfolio (id, organization_id, client_organization_id, name)
               values (%s, %s, %s, 'P')""",
            (portfolio, org, client),
        )
        conn.execute(
            """insert into public.account (id, organization_id, client_organization_id, portfolio_id,
                 claim_type_code, external_ref, legal_regime, status)
               values (%s, %s, %s, %s, 'b2b_invoice', 'F', 'commercial_b2b', 'in_collection')""",
            (file, org, client, portfolio),
        )
        conn.execute(
            """insert into public.claim_ownership_period (account_id, owner_organization_id,
                 servicer_organization_id, mandate_type, valid_from)
               values (%s, %s, %s, 'mandate_amicable', %s)""",
            (file, client, org, START),
        )
        ids = [uuid.uuid4() for _ in range(items)]
        for n, item in enumerate(ids):
            conn.execute(
                """insert into public.claim_item (id, account_id, kind, ref, due_date, original_minor)
                   values (%s, %s, 'invoice', %s, '2026-08-01', 1)""",
                (item, file, f"I{n}"),
            )
            principal, interest = openings[n]
            for component, amount in (("principal", principal), ("accrued_interest", interest)):
                if amount:
                    _post(conn, org, file, item, component, amount, START, f"open-{n}-{component}")
        for k, (n, component, amount, day) in enumerate(history):
            if amount and n < items:
                _post(
                    conn, org, file, ids[n], component, amount, START + timedelta(days=day),
                    f"history-{k:03d}",
                )  # fmt: skip
        # the plan, as the job writes it: one target per payment in date order, its lines
        conn.execute(
            """create temp table _alloc_t (payment_id uuid primary key, ord integer, account_id uuid,
                 outcome text, effective_date date, account_currency char(3), payment_currency char(3))
               on commit drop"""
        )
        conn.execute(
            """create temp table _alloc_line (payment_id uuid, seq integer, claim_item_id uuid, component text,
                 amount_minor bigint) on commit drop"""
        )
        for ord_, (day, lines) in enumerate(sorted(plans, key=lambda p: p[0]), start=1):
            pay = uuid.uuid4()
            conn.execute(
                "insert into pg_temp._alloc_t values (%s, %s, %s, 'allocate', %s, 'EUR', 'EUR')",
                (pay, ord_, file, START + timedelta(days=day)),
            )
            for seq, (n, component, amount) in enumerate(lines, start=1):
                conn.execute(
                    "insert into pg_temp._alloc_line values (%s, %s, %s, %s, %s)",
                    (pay, seq, ids[n % items], component, amount),
                )
        conn.execute(OLD)
        old = _outcome(conn, "select pg_temp.old_checks()")
        new = _outcome(
            conn,
            """create temp table _cal_line on commit drop as
               select t.payment_id::text as ref, t.ord::bigint as ord, t.account_id, t.effective_date,
                      t.payment_currency as currency, l.claim_item_id, l.component, l.amount_minor
               from pg_temp._alloc_t t join pg_temp._alloc_line l on l.payment_id = t.payment_id
               where t.outcome = 'allocate';
               select private.check_allocation_lines();""",
        )
        event(f"outcome {old.split(' ')[0]}")  # both outcomes are drawn: accepted, LG007, LG006
        assert new == old
