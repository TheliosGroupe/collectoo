"""`make rule-packs` and the immutability of committed versions (M3a-2; design §7.7.1; plan
docs/design/m3a-2-plan.md §1, §4).

* `make rule-packs` (`python -m collectoo_worker.rule_packs write`) writes one forward-only
  migration per new pack version, sorting after the latest migration. It never rewrites the
  migration of a version that has one.
* `check` (CI's py job) fails unless every version under worker/rule_packs/ has exactly one
  migration, identical to its rendering: a version without its migration, a committed YAML edited, a
  YAML deleted, a migration edited by hand.
* A version's migration on main never changes: scripts/check-migration-order.sh (CI's db job)
  refuses it, even when the YAML and the migration were edited to agree.

Each case builds a throwaway git repository, as test_migration_order.py does."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from test_migration_order import SCRIPT, _commit, _git, _repo

from collectoo_worker import rule_packs
from collectoo_worker.engine import packs

FIXTURES = Path(__file__).parent / "fixtures" / "rule_packs" / "valid"
B2B = "b2b_invoice.commercial_b2b/2019-04-26.r1.yaml"
B2C = "b2c_invoice.consumer_b2c/2016-10-01.r1.yaml"
B2B_SQL = "20300102000100_rule_pack_b2b_invoice_commercial_b2b_20190426_r1.sql"

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="needs git")


def _codes(problems: list[packs.PackError]) -> list[tuple[str, str]]:
    return sorted((p.code, p.file) for p in problems)


def _pack_repo(tmp: Path) -> tuple[Path, Path, Path]:
    """Base (« main »): two hand-written migrations and the B2B fixture version with its generated
    migration."""
    repo = _repo(
        tmp, {"20300101000000_a.sql": "select 1;\n", "20300102000000_b.sql": "select 2;\n"}
    )
    packs_root = repo / "worker" / "rule_packs"
    (packs_root / "b2b_invoice.commercial_b2b").mkdir(parents=True)
    shutil.copy(FIXTURES / B2B, packs_root / B2B)
    migrations = repo / "supabase" / "migrations"
    assert rule_packs.check(migrations, packs_root) and _codes(
        rule_packs.check(migrations, packs_root)
    ) == [("version_without_migration", B2B)]
    written = rule_packs.write(migrations, packs_root)
    assert [p.name for p in written] == [B2B_SQL]
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "b2b fixture version on main")
    _git(repo, "tag", "-f", "base")
    return repo, packs_root, migrations


def _check_order(repo: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - our own script
        ["bash", str(SCRIPT), "base"],  # noqa: S607 - bash from PATH, as CI runs it
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
    )


def test_one_migration_per_new_version_sorting_last(tmp_path: Path) -> None:
    repo, packs_root, migrations = _pack_repo(tmp_path)
    assert rule_packs.check(migrations, packs_root) == []
    sql = (migrations / B2B_SQL).read_text(encoding="utf-8")
    pack = rule_packs.load_file(packs_root / B2B, root=packs_root)
    assert f"-- make rule-packs: {pack.code} 2019-04-26 r1 {pack.document_sha256}" in sql
    assert "insert into private.rule_pack (code, claim_type_code, legal_regime, label_fr)" in sql
    assert f"'{pack.version_id}'" in sql and f"'{pack.compute_sha256}'" in sql
    assert "'worker/rule_packs/b2b_invoice.commercial_b2b/2019-04-26.r1.yaml'" in sql
    # two new versions: one migration each, in key order, each after the latest
    (packs_root / "b2c_invoice.consumer_b2c").mkdir()
    shutil.copy(FIXTURES / B2C, packs_root / B2C)
    r2 = packs_root / "b2b_invoice.commercial_b2b" / "2019-04-26.r2.yaml"
    r2.write_text(
        (packs_root / B2B).read_text("utf-8").replace("revision: 1\n", "revision: 2\n"), "utf-8"
    )
    written = rule_packs.write(migrations, packs_root)
    assert [p.name for p in written] == [
        "20300102000200_rule_pack_b2b_invoice_commercial_b2b_20190426_r2.sql",
        "20300102000300_rule_pack_b2c_invoice_consumer_b2c_20161001_r1.sql",
    ]
    assert rule_packs.check(migrations, packs_root) == []
    assert rule_packs.write(migrations, packs_root) == []  # nothing new: nothing written
    _commit(repo)
    got = _check_order(repo)
    assert got.returncode == 0, got.stderr


def test_a_version_without_its_migration_fails_the_check(tmp_path: Path) -> None:
    _, packs_root, migrations = _pack_repo(tmp_path)
    (packs_root / "b2c_invoice.consumer_b2c").mkdir()
    shutil.copy(FIXTURES / B2C, packs_root / B2C)
    assert _codes(rule_packs.check(migrations, packs_root)) == [("version_without_migration", B2C)]


def test_an_edited_committed_version_fails_the_check_and_is_never_rewritten(tmp_path: Path) -> None:
    _, packs_root, migrations = _pack_repo(tmp_path)
    before = (migrations / B2B_SQL).read_text(encoding="utf-8")
    path = packs_root / B2B
    path.write_text(path.read_text("utf-8").replace("offset_days: 1}", "offset_days: 2}"), "utf-8")
    assert _codes(rule_packs.check(migrations, packs_root)) == [("committed_version_changed", B2B)]
    with pytest.raises(packs.RulePackInvalid) as exc:
        rule_packs.write(migrations, packs_root)
    assert "a correction is a new revision" in str(exc.value)
    assert (migrations / B2B_SQL).read_text(encoding="utf-8") == before


def test_a_label_or_quote_edit_is_a_change_too(tmp_path: Path) -> None:
    """The whole file is the version (document_sha256): even a label is corrected by a new
    revision."""
    _, packs_root, migrations = _pack_repo(tmp_path)
    path = packs_root / B2B
    path.write_text(path.read_text("utf-8").replace("(fixture de test)", "(fixture)"), "utf-8")
    assert _codes(rule_packs.check(migrations, packs_root)) == [("committed_version_changed", B2B)]


def test_a_deleted_version_fails_the_check(tmp_path: Path) -> None:
    _, packs_root, migrations = _pack_repo(tmp_path)
    (packs_root / B2B).unlink()
    assert _codes(rule_packs.check(migrations, packs_root)) == [("version_deleted", B2B_SQL)]


def test_a_hand_edited_migration_fails_the_check(tmp_path: Path) -> None:
    _, packs_root, migrations = _pack_repo(tmp_path)
    sql = migrations / B2B_SQL
    sql.write_text(sql.read_text("utf-8").replace("4000", "5000"), "utf-8")
    assert _codes(rule_packs.check(migrations, packs_root)) == [("committed_version_changed", B2B)]


def test_a_version_in_two_migrations_fails_the_check(tmp_path: Path) -> None:
    _, packs_root, migrations = _pack_repo(tmp_path)
    shutil.copy(migrations / B2B_SQL, migrations / "20300109000000_copy.sql")
    assert _codes(rule_packs.check(migrations, packs_root)) == [
        ("version_in_two_migrations", "20300109000000_copy.sql")
    ]


_HAND = "20300109000000_hand.sql"


@pytest.mark.parametrize(
    "sql",
    [
        # the verifier's reproduction: a consumer version with capitalisation and a cost charge, no
        # key line (review round 2, new:hand-written-version-bypasses-validators)
        "insert into private.rule_pack_version (id, pack_code, effective_from, revision,"
        " schema_version, applies_by, content, compute_sha256, document_sha256, source_path,"
        " indices, components) values ('00000000-0000-0000-0000-000000000001',"
        " 'consumer_instalment_loan.consumer_credit_pre_ccd2', '2016-10-10', 1, 'rule-pack/1',"
        " 'contract_date', '{\"capitalisation\": {}}', 'x', 'y', 'z', '{}', '{}');\n",
        'INSERT INTO "private"."rule_pack_version" (id) VALUES (gen_random_uuid());\n',
        "set search_path = private;\n"
        "insert into rule_pack_version (id) values (gen_random_uuid());\n",
        "insert/**/into private.rule_pack_version (id) values (gen_random_uuid());\n",
        "insert -- a comment\n"
        "  into private . rule_pack_version (id) values (gen_random_uuid());\n",
        "select '--'; insert into private.rule_pack_version (id) values (gen_random_uuid());\n",
        "do $$ begin execute 'insert into only private.rule_pack_version (id) select 1'; end $$;\n",
        "copy private.rule_pack_version from stdin;\n",
        "merge into private.rule_pack_version v using (select 1) s on false"
        " when not matched then insert (id) values (gen_random_uuid());\n",
        "insert into private.rule_pack (code, claim_type_code, legal_regime, label_fr)"
        " values ('b2b_invoice.commercial_b2b', 'b2b_invoice', 'commercial_b2b', 'x');\n",
    ],
)
def test_a_hand_written_version_fails_the_check(sql: str, tmp_path: Path) -> None:
    """A version is to reach the database only through the migration `make rule-packs` renders
    from a file the validators passed: a migration without the generator's key line whose text
    writes a pack or a version row is refused (`version_not_generated`; a reminder against a
    mistake, not a guard against a deliberate author: ADR-0015 « Left open »)."""
    _, packs_root, migrations = _pack_repo(tmp_path)
    (migrations / _HAND).write_text(sql, encoding="utf-8")
    problems = rule_packs.check(migrations, packs_root)
    assert _codes(problems) == [("version_not_generated", _HAND)], problems
    assert "make rule-packs" in problems[0].reason
    with pytest.raises(packs.RulePackInvalid):
        rule_packs.write(migrations, packs_root)


def test_a_migration_that_only_names_the_version_table_passes_the_check(tmp_path: Path) -> None:
    """DDL and reads of the version table, and writes to the other rule-pack tables (a validation,
    a dry run, an activation), are not a version."""
    _, packs_root, migrations = _pack_repo(tmp_path)
    (migrations / _HAND).write_text(
        "create trigger t before insert on private.rule_pack_version for each row execute function"
        " f();\nalter table private.rule_pack_version add column x int;\n"
        "select count(*) from private.rule_pack_version;\n"
        "insert into public.rule_pack_validation (version_id) values (null);\n"
        "insert into private.rule_pack_dry_run (id) values (null);\n"
        "insert into private.rule_pack_activation (version_id) values (null);\n",
        encoding="utf-8",
    )
    assert rule_packs.check(migrations, packs_root) == []


def test_a_committed_version_s_migration_never_changes_on_main(tmp_path: Path) -> None:
    """The YAML and its migration edited together (`check` then passes): the db job refuses the edit
    of a migration that is on main."""
    repo, packs_root, migrations = _pack_repo(tmp_path)
    path = packs_root / B2B
    path.write_text(path.read_text("utf-8").replace("offset_days: 1}", "offset_days: 2}"), "utf-8")
    (migrations / B2B_SQL).unlink()
    rule_packs.write(migrations, packs_root)  # regenerated under a new name: the old one is gone
    assert rule_packs.check(migrations, packs_root) == []
    _commit(repo)
    got = _check_order(repo)
    assert got.returncode == 1
    assert f"migration {B2B_SQL} is on base" in got.stderr


def test_the_repository_s_rule_packs_are_in_their_migrations() -> None:
    """What CI's py job runs (`python -m collectoo_worker.rule_packs check`) on the real tree."""
    assert rule_packs.check() == []
    assert rule_packs.main(["check"]) == 0
