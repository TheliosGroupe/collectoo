"""Rule packs against the local stack (M3a-2; plan docs/design/m3a-2-plan.md §4; needs `make up`).

* A version's generated migration (`make rule-packs`) applies and reads back as the Python parse:
  content, hashes, indices, components, path. Its row never changes.
* The engine.dry_run stub records a dry run that reports « no engine yet », as the worker's role,
  and the activation command refuses it, for an admin at aal2, even when the version is validated.
* The pack vocabulary equals the database's: claim types, legal regimes, rate indices, the
  components already there.

Every case runs inside a transaction rolled back at its end."""

from __future__ import annotations

import json
import re
import uuid
from pathlib import Path
from typing import Any

import psycopg
import pytest
from integration_helpers import DB, as_user, one

from collectoo_worker import rule_packs
from collectoo_worker.engine import packs
from collectoo_worker.engine.rates import INDICES
from collectoo_worker.jobs import engine

pytestmark = pytest.mark.integration
VALID = Path(__file__).parent / "fixtures" / "rule_packs" / "valid"


def _fixtures() -> list[packs.Pack]:
    return [rule_packs.load_file(path, root=VALID) for path in sorted(VALID.glob("*/*.yaml"))]


#: The committed packs whose versions the fixtures are named as: M3b-1's b2b_invoice.commercial_b2b
#: 2019-04-26 r1 (migration 20261208090100), M3b-2's b2c_invoice.consumer_b2c 2016-10-01 r1
#: (migration 20261209090100), M3b-3's professional_loan.professional_credit 2016-10-01 r1
#: (migration 20261211090100) and M3b-4's consumer_instalment_loan.consumer_credit_pre_ccd2
#: 2016-10-01 r1 (migration 20261213090100; the fixture is 2016-10-10 r1 of the same pack).
COMMITTED = [
    "b2b_invoice.commercial_b2b",
    "b2c_invoice.consumer_b2c",
    "consumer_instalment_loan.consumer_credit_pre_ccd2",
    "professional_loan.professional_credit",
]


def _set_aside_committed(conn: psycopg.Connection[Any]) -> None:
    """The committed versions the fixtures are named as (COMMITTED) are set aside inside the case's
    rolled-back transaction, so the fixtures' renderings apply as they would on a database without
    them (the table owner switches the append-only triggers off and back on, ALWAYS)."""
    conn.execute(
        "alter table private.rule_pack_version disable trigger rule_pack_version_append_only"
    )
    conn.execute("alter table private.rule_pack disable trigger rule_pack_append_only")
    conn.execute("delete from private.rule_pack_version where pack_code = any(%s)", (COMMITTED,))
    conn.execute("delete from private.rule_pack where code = any(%s)", (COMMITTED,))
    conn.execute(
        "alter table private.rule_pack_version enable always trigger rule_pack_version_append_only"
    )
    conn.execute("alter table private.rule_pack enable always trigger rule_pack_append_only")


def test_a_generated_version_applies_and_reads_back() -> None:
    fixtures = _fixtures()
    assert len(fixtures) == 4
    with psycopg.connect(DB) as conn, conn.transaction():
        _set_aside_committed(conn)
        for pack in fixtures:
            conn.execute(rule_packs.render(pack).encode())
        rows = {r["id"]: r for r in rule_packs.fetch_versions(conn)}
        for pack in fixtures:
            row = rows[pack.version_id]
            assert row["pack_code"] == pack.code
            assert (row["effective_from"], row["revision"]) == (pack.effective_from, pack.revision)
            assert row["content"] == pack.content
            assert (row["compute_sha256"], row["document_sha256"]) == (
                pack.compute_sha256,
                pack.document_sha256,
            )
            assert tuple(row["indices"]) == pack.indices
            assert tuple(row["components"]) == pack.components
            assert row["source_path"] == pack.source_path
            assert row["schema_version"] == "rule-pack/1" and row["applies_by"] == pack.applies_by
        labels: dict[str, str] = dict(
            conn.execute("select code, label_fr from private.rule_pack").fetchall()
        )
        assert {p.code: p.label_fr for p in fixtures}.items() <= labels.items()
        with pytest.raises(psycopg.errors.CheckViolation, match="append-only"), conn.transaction():
            conn.execute(
                "update private.rule_pack_version set content = content || '{\"x\": 1}'"
                " where id = %s",
                (fixtures[0].version_id,),
            )
        raise_rollback()


def raise_rollback() -> None:
    raise psycopg.Rollback


def _servicer_with_admin(conn: psycopg.Connection[Any]) -> tuple[str, str]:
    servicer = one(
        conn,
        "insert into public.organization (kind, legal_name) values ('servicer', 'S') returning id",
    )
    admin = uuid.uuid4()
    conn.execute(
        "insert into auth.users (id, email, aud, role)"
        " values (%s, %s, 'authenticated', 'authenticated')",
        (admin, f"{admin}@s.test"),
    )
    conn.execute(
        "insert into public.membership (user_id, organization_id, role) values (%s, %s, 'admin')",
        (admin, servicer),
    )
    return str(servicer), str(admin)


def test_the_dry_run_stub_reports_no_engine_and_activation_stays_refused() -> None:
    pack = next(p for p in _fixtures() if p.code == "b2b_invoice.commercial_b2b")
    with psycopg.connect(DB) as conn, conn.transaction():
        _set_aside_committed(conn)
        conn.execute(rule_packs.render(pack).encode())
        servicer, admin = _servicer_with_admin(conn)
        # even validated (a row only a migration from the founder's signed cases inserts: here, the
        # test)
        conn.execute(
            """insert into public.rule_pack_validation (version_id, golden_set_sha256, cases,
            validated_by, validated_on) values (%s, %s, 2, 'test', '2026-12-01')""",
            (pack.version_id, "f" * 64),
        )
        conn.execute("set local role service_role")
        dry_run_id = engine.dry_run(conn, organization_id=servicer, version_id=pack.version_id)
        conn.execute("reset role")
        outcome, engine_version, report = conn.execute(
            "select outcome, engine_version, report from private.rule_pack_dry_run where id = %s",
            (dry_run_id,),
        ).fetchone() or (None, None, None)
        assert (outcome, engine_version) == ("no_engine", None)
        assert report == engine.STUB_REPORT and report["message"] == "no engine yet"
        as_user(conn, admin, aal="aal2")
        with (
            pytest.raises(
                psycopg.errors.CheckViolation, match="this dry run reports: no engine yet"
            ),
            conn.transaction(),
        ):
            conn.execute(
                "select public.activate_rule_pack_version(%s, %s, %s, %s, %s, 'mise en service')",
                ("activate-stub-1", servicer, pack.code, pack.version_id, dry_run_id),
            )
        conn.execute("reset role")
        assert (
            one(
                conn,
                "select count(*) from private.rule_pack_activation where version_id = %s",
                (pack.version_id,),
            )
            == 0
        )
        # and the worker cannot record a completed one in this slice
        conn.execute("set local role service_role")
        with (
            pytest.raises(psycopg.errors.CheckViolation, match="no engine yet"),
            conn.transaction(),
        ):
            conn.execute(
                "select private.record_rule_pack_dry_run(%s, %s, 'completed', 'engine-1', %s)",
                (servicer, pack.version_id, json.dumps({"files": 0})),
            )
        raise_rollback()


def _check_values(conn: psycopg.Connection[Any], table: str, column: str) -> set[str]:
    defs = conn.execute(
        """select pg_get_constraintdef(c.oid) from pg_constraint c
           where c.conrelid = %s::regclass and c.contype = 'c'""",
        (table,),
    ).fetchall()
    found = [d[0] for d in defs if re.search(rf"\b{column}\b = ANY", d[0])]
    assert len(found) == 1, (table, column, defs)
    return set(re.findall(r"'([a-z0-9_]+)'::text", found[0]))


def test_the_vocabulary_is_the_database_s() -> None:
    with psycopg.connect(DB) as conn:
        claim_types = {r[0] for r in conn.execute("select code from public.claim_type")}
        assert claim_types == packs.CLAIM_TYPES
        assert _check_values(conn, "public.account", "legal_regime") == set(packs.LEGAL_REGIMES)
        assert _check_values(conn, "private.rule_pack", "legal_regime") == set(packs.LEGAL_REGIMES)
        assert {r[0] for r in conn.execute("select code from public.rate_index")} == set(INDICES)
        components: dict[str, str] = dict(
            conn.execute("select code, family from public.ledger_component").fetchall()
        )
        # the boarding components exist since M0; the engine's arrive with M3a-3 (design §5.3)
        assert components.items() <= dict(packs.COMPONENTS).items()
        assert set(components) >= packs.OPENING_COMPONENTS
