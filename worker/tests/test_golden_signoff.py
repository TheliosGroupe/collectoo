"""SIGNOFF.yaml and its tie to `rule_pack_validation` migrations (design §7.7.5, §14.1; M3a-2 « Left
open » LR-9; plan docs/design/m3a-4-plan.md §5). Each rule refused in a temporary tree with its
named error; the real tree passes. Claude never signs: the template ships unsigned."""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from datetime import date
from pathlib import Path
from typing import Any

import pytest
import yaml

from collectoo_worker import golden

FIXTURES = Path(__file__).parent / "fixtures" / "rule_packs" / "valid"
PACK = "b2c_invoice.consumer_b2c"
PACK_FILE = "2016-10-01.r1.yaml"
REAL_CASE = Path(__file__).parent / "golden" / "b2c_invoice" / "example-4.d1.yaml"


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _set_sha(pairs: list[list[str]]) -> str:
    text = json.dumps(sorted(pairs), separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode()).hexdigest()


class Tree:
    """A golden tree, a rule-pack tree holding the B2C pack (copied from its fixture) and
    migrations."""

    def __init__(self, tmp: Path) -> None:
        self.golden = tmp / "golden"
        self.packs = tmp / "rule_packs"
        self.migrations = tmp / "migrations"
        (self.golden / "b2c_invoice").mkdir(parents=True)
        (self.packs / PACK).mkdir(parents=True)
        self.migrations.mkdir()
        shutil.copy(FIXTURES / PACK / PACK_FILE, self.packs / PACK / PACK_FILE)
        (self.migrations / "20260101000000_init.sql").write_text("create table t (x int);\n")
        self.signoff([])

    def case(self, name: str = "example-4.d1", *, validated_by: str | None = "Jean Martin") -> Path:
        text = REAL_CASE.read_text(encoding="utf-8").replace("from: fixture", "from: rule_packs")
        text = text.replace("case: example-4.d1", f"case: {name}")
        if validated_by is not None:
            status = (
                f"status: {{VALIDATED: {{by: {validated_by}, date: 2026-12-10, "
                'source: "décompte banque"}}'
            )
            text = text.replace("status: TO_VALIDATE", status)
        path = self.golden / "b2c_invoice" / f"{name}.yaml"
        path.write_text(text, encoding="utf-8")
        return path

    def entry(
        self, *cases: Path, by: str | None = "Jean Martin", on: date | None = date(2026, 12, 15)
    ) -> dict[str, Any]:
        pairs = [[p.name, _sha(p)] for p in cases]
        return {
            "pack": PACK,
            "effective_from": date(2016, 10, 1),
            "revision": 1,
            "cases": [{"file": f, "sha256": s} for f, s in pairs],
            "golden_set_sha256": _set_sha(pairs),
            "signed_by": by,
            "signed_on": on,
            "note": "premiers cas",
        }

    def signoff(self, entries: list[dict[str, Any]]) -> None:
        doc = {"schema": "golden-signoff/1", "claim_type": "b2c_invoice", "signoffs": entries}
        (self.golden / "b2c_invoice" / "SIGNOFF.yaml").write_text(
            yaml.safe_dump(doc, allow_unicode=True), encoding="utf-8"
        )

    def migration(self, name: str, text: str) -> None:
        (self.migrations / name).write_text(text, encoding="utf-8")

    def check(self) -> set[str]:
        return {
            e.code
            for e in golden.check(
                self.golden, migrations=self.migrations, rule_packs_root=self.packs
            )
        }


@pytest.fixture
def tree(tmp_path: Path) -> Tree:
    return Tree(tmp_path)


def test_the_real_tree_passes_and_ships_unsigned() -> None:
    assert golden.check() == []
    for path in sorted(golden.GOLDEN.glob("*/SIGNOFF.yaml")):
        assert yaml.safe_load(path.read_text(encoding="utf-8"))["signoffs"] == [], path


def test_an_unsigned_template_and_cases_to_validate_pass(tree: Tree) -> None:
    tree.case(validated_by=None)
    assert tree.check() == set()


def test_a_signed_entry_and_its_rendered_migration_pass(tree: Tree) -> None:
    case = tree.case()
    tree.signoff([tree.entry(case)])
    assert tree.check() == set()
    sql = golden.validation_sql(tree.golden / "b2c_invoice" / "SIGNOFF.yaml", 0)
    tree.migration("20261215090000_rule_pack_validation_b2c.sql", sql)
    assert tree.check() == set()
    assert "insert into public.rule_pack_validation" in sql
    assert "'Jean Martin'" in sql and "'2026-12-15'" in sql


def test_a_validation_migration_without_a_signed_entry_is_refused(tree: Tree) -> None:
    tree.migration(
        "20261215090000_validate.sql",
        "insert into public.rule_pack_validation\n"
        "  (version_id, golden_set_sha256, cases, validated_by, validated_on)\n"
        "values ('00000000-0000-0000-0000-000000000000', repeat('a', 64), 1, 'Jean Martin',\n"
        "  '2026-12-15');\n",
    )
    assert tree.check() == {"validation_not_signed"}


def test_a_rendered_migration_altered_or_of_an_unsigned_entry_is_refused(tree: Tree) -> None:
    case = tree.case()
    tree.signoff([tree.entry(case)])
    sql = golden.validation_sql(tree.golden / "b2c_invoice" / "SIGNOFF.yaml", 0)
    tree.migration("20261215090000_v.sql", sql.replace("'Jean Martin'", "'Claude'"))
    assert "validation_not_signed" in tree.check()
    tree.migration("20261215090000_v.sql", sql)
    tree.signoff(
        [tree.entry(case, by=None, on=None)]
    )  # the entry unsigned after the migration was written
    assert "validation_not_signed" in tree.check()


def test_the_golden_set_hash_must_be_the_hash_of_the_list(tree: Tree) -> None:
    case = tree.case()
    entry = tree.entry(case)
    entry["golden_set_sha256"] = "0" * 64
    tree.signoff([entry])
    assert tree.check() == {"golden_set_hash"}


@pytest.mark.parametrize(
    "name", ["Claude", "claude opus", "Anthropic", "An AI assistant", "Jean2", "Жан"]
)
def test_the_signer_is_never_claude_nor_a_model(tree: Tree, name: str) -> None:
    case = tree.case(validated_by=name)
    tree.signoff([tree.entry(case, by=name)])
    assert "signer_name" in tree.check()


def test_a_signature_needs_a_name_and_a_date(tree: Tree) -> None:
    case = tree.case(validated_by=None)
    tree.signoff([tree.entry(case, on=None)])
    assert "signature_incomplete" in tree.check()


def test_a_signed_entry_names_a_committed_pack_version(tree: Tree) -> None:
    case = tree.case()
    entry = tree.entry(case)
    entry["revision"] = 2
    tree.signoff([entry])
    assert "signed_pack_unknown" in tree.check()


def test_a_signed_case_must_be_validated_by_the_signer(tree: Tree) -> None:
    case = tree.case(validated_by=None)  # TO_VALIDATE with the listed hash
    tree.signoff([tree.entry(case)])
    assert "signed_case_not_validated" in tree.check()
    other = tree.case("example-4.other", validated_by="Paul Durand")
    tree.signoff([tree.entry(other)])
    assert "signed_case_not_validated" in tree.check()


def test_a_signed_case_runs_on_the_pack_itself_not_a_fixture(tree: Tree) -> None:
    case = tree.case()
    case.write_text(
        case.read_text(encoding="utf-8").replace("from: rule_packs", "from: fixture"),
        encoding="utf-8",
    )
    tree.signoff([tree.entry(case)])
    assert "signed_case_pack" in tree.check()


def test_a_validated_case_changed_after_signing_is_refused_until_set_back_to_validate(
    tree: Tree,
) -> None:
    case = tree.case()
    tree.signoff([tree.entry(case)])
    assert tree.check() == set()
    case.write_text(
        case.read_text(encoding="utf-8").replace('amount: "3.29"', 'amount: "3.30"'),
        encoding="utf-8",
    )
    assert tree.check() == {"validated_case_unsigned"}
    text = case.read_text(encoding="utf-8")
    start = text.index("status: {VALIDATED")
    end = text.index("\n", start)
    case.write_text(text[:start] + "status: TO_VALIDATE" + text[end:], encoding="utf-8")
    assert tree.check() == set()  # set back to TO_VALIDATE: the old signed entry stays as history


def test_a_validated_case_in_no_signed_entry_is_refused(tree: Tree) -> None:
    tree.case()
    assert tree.check() == {"validated_case_unsigned"}


def test_a_signoff_of_another_claim_type_is_refused(tree: Tree) -> None:
    doc = {"schema": "golden-signoff/1", "claim_type": "b2b_invoice", "signoffs": []}
    (tree.golden / "b2c_invoice" / "SIGNOFF.yaml").write_text(yaml.safe_dump(doc), encoding="utf-8")
    assert tree.check() == {"signoff_schema"}


def test_the_draft_prints_a_ready_to_sign_entry(tree: Tree) -> None:
    case = tree.case()
    text = golden.draft(tree.golden, "b2c_invoice", PACK, date(2016, 10, 1), 1)
    entry = yaml.safe_load(text)[0]
    assert entry["cases"] == [{"file": case.name, "sha256": _sha(case)}]
    assert entry["golden_set_sha256"] == _set_sha([[case.name, _sha(case)]])
    assert entry["signed_by"] is None and entry["signed_on"] is None


def test_a_rendering_inside_a_comment_covers_no_insert(tree: Tree) -> None:
    """Review round 1 (ENG-7): the renderings are looked for where the writes are counted, in the
    text without its comments."""
    case = tree.case()
    tree.signoff([tree.entry(case)])
    sql = golden.validation_sql(tree.golden / "b2c_invoice" / "SIGNOFF.yaml", 0)
    unsigned = sql.replace("'Jean Martin'", "'Paul Durand'").split("\n", 2)[2]
    tree.migration("20261215090000_v.sql", "/*\n" + sql + "*/\n" + unsigned)
    assert tree.check() == {"validation_not_signed"}


@pytest.mark.parametrize(
    ("key", "value"),
    [("signed_on", "2026-12-15"), ("effective_from", "2016-10-01"), ("revision", "1")],
)
def test_a_signoff_value_of_the_wrong_type_is_a_named_error(
    tree: Tree, key: str, value: str
) -> None:
    case = tree.case()
    entry = tree.entry(case)
    entry[key] = value
    tree.signoff([entry])
    assert "signoff_schema" in tree.check()


# -- M3b-1 (ADR-0015 « Left open », ENG-7 part 1): a validation migration new against the base -----


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(  # noqa: S603 - git on a test repository
        ["git", *args],  # noqa: S607 - git on PATH
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    ).stdout


def _repo(root: Path) -> None:
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "test@example.invalid")
    _git(root, "config", "user.name", "Test")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "base")


def _check_against(tree: Tree, repo: Path, base: str) -> set[str]:
    return {
        e.code
        for e in golden.check(
            tree.golden,
            migrations=tree.migrations,
            rule_packs_root=tree.packs,
            base=base,
            repo=repo,
        )
    }


def test_a_new_validation_migration_needs_every_listed_case_as_signed(
    tree: Tree, tmp_path: Path
) -> None:
    """A migration this branch adds (not on the base) writing rule_pack_validation renders a signed
    entry whose every case is present, VALIDATED by the signer, with its listed bytes."""
    _repo(tmp_path)
    one, two = tree.case("first"), tree.case("second")
    tree.signoff([tree.entry(one, two)])
    tree.migration(
        "20261215090000_rule_pack_validation_b2c.sql",
        golden.validation_sql(tree.golden / "b2c_invoice" / "SIGNOFF.yaml", 0),
    )
    assert _check_against(tree, tmp_path, "main") == set()
    # a listed case removed: the new row would rest on a case that is not there
    two.unlink()
    assert _check_against(tree, tmp_path, "main") == {"signed_cases_incomplete"}
    # without the base, the entry is history (M3a-4's rule): the same tree passes
    assert tree.check() == set()


def test_a_new_validation_migration_refuses_a_listed_case_changed_since(
    tree: Tree, tmp_path: Path
) -> None:
    _repo(tmp_path)
    case = tree.case()
    tree.signoff([tree.entry(case)])
    tree.migration(
        "20261215090000_rule_pack_validation_b2c.sql",
        golden.validation_sql(tree.golden / "b2c_invoice" / "SIGNOFF.yaml", 0),
    )
    case.write_text(case.read_text(encoding="utf-8") + "# edited\n", encoding="utf-8")
    assert "signed_cases_incomplete" in _check_against(tree, tmp_path, "main")


def test_an_old_validation_migration_is_history(tree: Tree, tmp_path: Path) -> None:
    """A migration already on the base keeps its row: its entry's cases may have moved on since
    (set back to TO_VALIDATE, corrected, removed)."""
    case = tree.case()
    tree.signoff([tree.entry(case)])
    tree.migration(
        "20261215090000_rule_pack_validation_b2c.sql",
        golden.validation_sql(tree.golden / "b2c_invoice" / "SIGNOFF.yaml", 0),
    )
    _repo(tmp_path)
    case.unlink()
    assert _check_against(tree, tmp_path, "main") == set()


def test_the_cli_takes_the_base(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, object] = {}

    def fake_check(*_a: object, **kw: object) -> list[object]:
        seen.update(kw)
        return []

    monkeypatch.setattr(golden, "check", fake_check)
    assert golden.main(["check", "--base", "origin/main"]) == 0
    assert seen["base"] == "origin/main"
