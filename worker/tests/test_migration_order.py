"""scripts/check-migration-order.sh (CI's db job): migrations are forward-only.

* M2c-6b-2a (critic2 CSO2-5): a migration this branch adds sorts after the latest one on the
  base;
* M3a-1 review (CDU-1): a migration on the base is never changed, renamed or removed here.
  Production (Supabase's GitHub integration) never re-applies an applied version, so an edited
  migration would reach every fresh reset, CI and the YAML a `RateBook` is built from, never
  production. `make rates` (collectoo_worker.rate_tables) rewrites a migration's generated block
  when a committed rate entry is edited: this check is what refuses it.

Each case builds a throwaway git repository (base commit = « main », then the branch's commit)
and runs the script."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest
from test_rates import GOOD_ECB, GOOD_LEGAL

from collectoo_worker import rate_tables

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "check-migration-order.sh"
EMPTY_BLOCK = "begin;\n-- BEGIN make rates\n-- END make rates\nend;\n"

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="needs git")


def _git(repo: Path, *args: str) -> str:
    env = {
        **os.environ,
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.org",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.org",
    }
    out = subprocess.run(  # noqa: S603 - git on a throwaway repository, our arguments
        ["git", *args],  # noqa: S607 - git from PATH, as CI runs it
        cwd=repo,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )
    return out.stdout


def _repo(tmp: Path, files: dict[str, str]) -> Path:
    """A repository whose first commit (tagged `base`) holds these migrations."""
    repo = tmp / "repo"
    (repo / "supabase" / "migrations").mkdir(parents=True)
    _git(repo, "init", "-q", "-b", "main")
    for name, body in files.items():
        (repo / "supabase" / "migrations" / name).write_text(body, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "base")
    _git(repo, "tag", "base")
    return repo


def _commit(repo: Path) -> None:
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "branch")


def _check(repo: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - our own script
        ["bash", str(SCRIPT), "base"],  # noqa: S607 - bash from PATH, as CI runs it
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
    )


BASE = {"20300101000000_a.sql": "select 1;\n", "20300102000000_b.sql": "select 2;\n"}


def test_a_new_migration_after_the_latest_passes(tmp_path: Path) -> None:
    repo = _repo(tmp_path, BASE)
    (repo / "supabase/migrations/20300103000000_c.sql").write_text("select 3;\n", encoding="utf-8")
    _commit(repo)
    got = _check(repo)
    assert got.returncode == 0, got.stderr
    assert "20300103000000_c.sql" in got.stdout


def test_a_new_migration_before_the_latest_fails(tmp_path: Path) -> None:
    repo = _repo(tmp_path, BASE)
    (repo / "supabase/migrations/20300101500000_x.sql").write_text("select 3;\n", encoding="utf-8")
    _commit(repo)
    got = _check(repo)
    assert got.returncode == 1
    assert "sorts before 20300102000000_b.sql" in got.stderr


def test_a_new_migration_sharing_the_latest_version_fails(tmp_path: Path) -> None:
    """M3b-2 review round 2 (new:migration-version-shared-with-amended-base): Supabase records an
    applied migration by its version, the timestamp before the first underscore. A new file with
    the base's latest version sorts after it by name (« rule_pack » after « engine ») yet would
    collide with it on a reset and in production: refused, by version."""
    repo = _repo(
        tmp_path,
        {"20300101000000_a.sql": "select 1;\n", "20300102000000_engine.sql": "select 3;\n"},
    )
    (repo / "supabase/migrations/20300102000000_rule_pack.sql").write_text("select 4;\n", "utf-8")
    _commit(repo)
    got = _check(repo)
    assert got.returncode == 1, got.stdout
    assert "20300102000000_rule_pack.sql shares version 20300102000000" in got.stderr, got.stderr


def test_two_migrations_sharing_a_version_fail(tmp_path: Path) -> None:
    """Review round 2: two files of the tree with one version (whichever branch added them) are
    refused, as after a rebase onto a base that added the other."""
    repo = _repo(tmp_path, BASE)
    for name in ("20300103000000_c.sql", "20300103000000_d.sql"):
        (repo / "supabase/migrations" / name).write_text("select 3;\n", encoding="utf-8")
    _commit(repo)
    got = _check(repo)
    assert got.returncode == 1, got.stdout
    assert "2 migrations share version 20300103000000" in got.stderr, got.stderr


@pytest.mark.parametrize(
    ("change", "named"),
    [
        ("edit", "20300101000000_a.sql"),
        ("edit_latest", "20300102000000_b.sql"),
        ("delete", "20300101000000_a.sql"),
        ("rename", "20300102000000_b.sql"),
    ],
)
def test_a_migration_on_the_base_never_changes(tmp_path: Path, change: str, named: str) -> None:
    repo = _repo(tmp_path, BASE)
    migrations = repo / "supabase" / "migrations"
    if change == "edit":
        (migrations / "20300101000000_a.sql").write_text("select 10;\n", encoding="utf-8")
    elif change == "edit_latest":
        (migrations / "20300102000000_b.sql").write_text("select 2;\nselect 20;\n", "utf-8")
    elif change == "delete":
        (migrations / "20300101000000_a.sql").unlink()
    else:  # renamed to a later name: a new version for production, the old one gone
        (migrations / "20300102000000_b.sql").rename(migrations / "20300109000000_b.sql")
    _commit(repo)
    got = _check(repo)
    assert got.returncode == 1, got.stdout
    assert f"migration {named} is on base" in got.stderr, got.stderr
    assert "forward-only" in got.stderr


def _rates_repo(tmp: Path) -> tuple[Path, Path, Path]:
    """Base: the legal-rate fixture rendered into 20300101000000_rates.sql by `make rates`."""
    tables = tmp / "tables"
    tables.mkdir()
    (tables / "legal_rate.yaml").write_text(GOOD_LEGAL, encoding="utf-8")
    repo = _repo(tmp, {"20300101000000_rates.sql": EMPTY_BLOCK})
    migrations = repo / "supabase" / "migrations"
    applied = migrations / "20300101000000_rates.sql"
    rate_tables.write(migrations, tables, into=applied)
    _git(repo, "commit", "-q", "-am", "rates on main")
    _git(repo, "tag", "-f", "base")
    return repo, tables, applied


def test_an_edited_committed_rate_entry_is_refused(tmp_path: Path) -> None:
    """Review CDU-1 (a): the YAML of a loaded entry edited and `make rates` run: the applied
    migration is rewritten in place, `make rates` itself is then in sync (CI's py-job diff is
    empty), and this check refuses it."""
    repo, tables, applied = _rates_repo(tmp_path)
    migrations = applied.parent
    (tables / "legal_rate.yaml").write_text(
        GOOD_LEGAL.replace('"4.06"', '"4.16"').replace("à 4,06 %", "à 4,16 %"), encoding="utf-8"
    )
    assert rate_tables.write(migrations, tables) == [applied]
    assert rate_tables.check(migrations, tables) == []
    _commit(repo)
    got = _check(repo)
    assert got.returncode == 1
    assert "migration 20300101000000_rates.sql is on base" in got.stderr


def test_a_new_rate_entry_written_into_the_applied_migration_is_refused(tmp_path: Path) -> None:
    """Review CDU-1 (b): a new entry put into the applied migration (`make rates INTO=<it>`, still
    the latest) is refused here; once a later migration exists, `make rates` refuses that INTO
    itself."""
    repo, tables, applied = _rates_repo(tmp_path)
    migrations = applied.parent
    (tables / "ecb_mro.yaml").write_text(GOOD_ECB, encoding="utf-8")
    rate_tables.write(migrations, tables, into=applied)
    _commit(repo)
    got = _check(repo)
    assert got.returncode == 1
    assert "migration 20300101000000_rates.sql is on base" in got.stderr
    # the forward-only way: a new migration, the latest, takes the new entry
    _git(repo, "reset", "-q", "--hard", "base")
    later = migrations / "20300201000000_rates_next.sql"
    later.write_text(EMPTY_BLOCK, encoding="utf-8")
    with pytest.raises(rate_tables.RateTableError, match="not the latest migration"):
        rate_tables.write(migrations, tables, into=applied)
    assert rate_tables.write(migrations, tables, into=later) == [later]
    _commit(repo)
    got = _check(repo)
    assert got.returncode == 0, got.stderr
