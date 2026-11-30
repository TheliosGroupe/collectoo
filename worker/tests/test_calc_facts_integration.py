# ruff: noqa: E501 - SQL fixtures read better unwrapped
"""M3a-3 (needs `make up`; design docs/design/m3-calculation.md §5.2, §5.3; plan docs/design/m3a-3-plan.md §1,
§4, §5): the database's vocabulary is the engine's, terms-1 means the same in SQL and Python, and a civil tape's
notices and rates become facts when its batch is confirmed.

- `private.component_regime` = `engine.packs.REGIME_WHITELIST` (costs need a title), `public.ledger_component`
  carries `engine.packs.COMPONENTS` with their families;
- `private.contract_terms_ok` = `engine.terms.terms_errors(...) == []` on generated documents, valid and not;
- a civil file with the new columns (« Date d'envoi de la mise en demeure », « Date de réception … », « Taux
  contractuel ») boards to confirmation: one `formal_notice` event and one `contract_terms` row per file, from the
  tape (the batch and the row as evidence), none before the confirmation (a batch is undone by a hard delete until
  then; facts are append-only).
"""

from __future__ import annotations

import csv
import json
import uuid
from pathlib import Path
from typing import Any

import psycopg
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from integration_helpers import DB, as_user, board, drain, make_tenant, one, ready_mandate, storage

from collectoo_worker.engine.packs import COMPONENTS, REGIME_WHITELIST
from collectoo_worker.engine.terms import TERMS_KEYS, terms_errors
from collectoo_worker.synth.civil import DIALECT_SPECS, generate_civil

pytestmark = pytest.mark.integration


def test_the_regime_whitelist_is_the_engine_vocabulary() -> None:
    with psycopg.connect(DB) as conn:
        rows = conn.execute(
            "select legal_regime, component, condition from private.component_regime"
        ).fetchall()
    db: dict[str, set[str]] = {}
    for regime, component, condition in rows:
        db.setdefault(regime, set()).add(component)
        assert condition == ("title_required" if COMPONENTS[component] == "cost" else "none")
    assert db == {r: set(c) for r, c in REGIME_WHITELIST.items()}


def test_the_ledger_components_are_the_engine_vocabulary() -> None:
    with psycopg.connect(DB) as conn:
        rows: dict[str, str] = dict(
            conn.execute("select code, family from public.ledger_component").fetchall()
        )
    assert rows == dict(COMPONENTS)


_PERCENT = st.one_of(
    st.from_regex(r"\A(0|[1-9][0-9]{0,2})(\.[0-9]{1,7})?\Z"),
    st.sampled_from(["5.9", "100", "100.000001", "0", "-1", "1e2", " 5", "5,9", ""]),
    st.integers(0, 20),
)
_VALUE = st.one_of(
    _PERCENT,
    st.booleans(),
    st.none(),
    st.integers(-5, 2000),
    st.sampled_from(
        [
            "fixed",
            "variable",
            "actuarial",
            "monthly",
            "ACT/ACT_CALENDAR",
            "ACT/360",
            "2026-02-30",
            "2026-02-28",
            "weekly",
        ]
    ),
    st.lists(
        st.sampled_from(
            [
                "late_penalty",
                "b2b_flat_indemnity",
                "statutory_indemnity",
                "legal_interest",
                "recovery_fee",
                "principal",
            ]
        ),
        max_size=3,
    ),
    st.fixed_dictionaries(
        {"percent": _PERCENT},
        optional={
            "base": st.lists(
                st.sampled_from(["principal", "contractual_interest", "procedure_cost"]), max_size=3
            )
        },
    ),
)
_TERMS = st.dictionaries(
    st.one_of(st.sampled_from(sorted(TERMS_KEYS)), st.just("rate")), _VALUE, max_size=5
)


@settings(max_examples=400, deadline=None)
@given(terms=_TERMS)
def test_terms_mean_the_same_in_sql_and_python(terms: dict[str, Any]) -> None:
    with psycopg.connect(DB) as conn:
        ok = one(conn, "select private.contract_terms_ok(%s::jsonb)", (json.dumps(terms),))
    assert ok == (terms_errors(terms) == []), terms


# -- a civil tape's facts, at confirmation -------------------------------------------------------------------------

_SENT, _RECEIVED, _RATE = (
    "Date d'envoi de la mise en demeure",
    "Date de réception de la mise en demeure",
    "Taux contractuel",
)


def _tape(tmp_path: Path) -> Path:
    table, _ = generate_civil("b2b_invoice", "fr_semicolon", 40, 31, defect_rate=0)
    header = [*table[0], _SENT, _RECEIVED, _RATE]
    rows = [[*r, "02/03/2026", "05/03/2026", "8,5"] for r in table[1:]]
    path = tmp_path / "factures.csv"
    with path.open("w", newline="", encoding="utf-8") as fh:
        csv.writer(fh, delimiter=DIALECT_SPECS["fr_semicolon"].delimiter).writerows([header, *rows])
    return path


def _call(user: str, sql: str, params: tuple[Any, ...], aal: str = "aal1") -> None:
    with psycopg.connect(DB) as conn, conn.transaction():
        as_user(conn, user, aal)
        conn.execute(sql, params)


def test_a_civil_tapes_notices_and_rates_become_facts_at_confirmation(tmp_path: Path) -> None:
    tenant = make_tenant()
    store = storage()
    batch = board(tenant, store, _tape(tmp_path))
    drain(store)
    with psycopg.connect(DB) as conn:
        file_id = str(
            one(conn, "select id from public.boarding_file where batch_id = %s", (batch,))
        )
    overrides = {
        file_id: {
            _SENT: "event.formal_notice.sent_on",
            _RECEIVED: "event.formal_notice.received_on",
            _RATE: "terms.contract_rate_percent",
        }
    }
    _call(tenant["user"], "select public.approve_mapping(%s, %s)", (batch, json.dumps(overrides)))
    drain(store)
    _call(tenant["user"], "select public.commit_boarding_batch(%s, %s)", (batch, None))
    drain(store)
    with psycopg.connect(DB) as conn:
        assert (
            one(conn, "select status from public.boarding_batch where id = %s", (batch,))
            == "committed"
        )
        before = one(
            conn,
            """select count(*) from public.account_event e join public.account a on a.id = e.account_id
               where a.boarding_batch_id = %s""",
            (batch,),
        )
    assert before == 0  # the batch can still be undone by its hard delete: no append-only fact yet
    with psycopg.connect(DB) as conn, conn.transaction():
        ready_mandate(conn, tenant, f"M-{uuid.uuid4().hex[:6]}", "2026-01-01")
    _call(tenant["staff"], "select public.confirm_boarding_batch(%s)", (batch,), aal="aal2")
    drain(store)
    with psycopg.connect(DB) as conn:
        assert (
            one(conn, "select status from public.boarding_batch where id = %s", (batch,))
            == "confirmed"
        )
        accounts = one(
            conn, "select count(*) from public.account where boarding_batch_id = %s", (batch,)
        )
        events = conn.execute(
            """select e.kind, e.event_date::text, e.details, e.source, e.boarding_batch_id::text,
                      e.source_row_ref is not null, e.evidence_document_id
               from public.account_event e join public.account a on a.id = e.account_id
               where a.boarding_batch_id = %s""",
            (batch,),
        ).fetchall()
        terms = conn.execute(
            """select t.terms, t.source from public.contract_terms t join public.account a on a.id = t.account_id
               where a.boarding_batch_id = %s""",
            (batch,),
        ).fetchall()
    assert accounts > 0 and len(events) == accounts and len(terms) == accounts
    assert {(k, d, s, b, r, ev) for k, d, _, s, b, r, ev in events} == {
        ("formal_notice", "2026-03-05", "tape", batch, True, None)
    }
    assert all(
        e[2] == {"sent_on": "2026-03-02", "received_on": "2026-03-05", "method": "unknown"}
        for e in events
    )
    assert all(t == ({"contract_rate_percent": "8.5"}, "tape") for t in terms)
