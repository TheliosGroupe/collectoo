"""Static tests of the engine package (design §8.1 « No I/O and no clock »; §14.5 « no float, clock
or LLM import in engine/ »; plan docs/design/m3a-4-plan.md §6): every module of
`collectoo_worker.engine`, the subpackages included, is pure."""

from __future__ import annotations

import ast
from pathlib import Path

import collectoo_worker.engine as engine_pkg
from collectoo_worker.engine import replay

ENGINE = Path(engine_pkg.__file__).parent
#: Modules that may not be imported by the engine: I/O, network, processes, the database, clocks,
#: randomness, the AI gateway and any LLM SDK, and the worker's I/O layers.
BANNED_MODULES = (
    "os",
    "io",
    "sys",
    "pathlib",
    "shutil",
    "tempfile",
    "glob",
    "socket",
    "ssl",
    "subprocess",
    "multiprocessing",
    "threading",
    "asyncio",
    "urllib",
    "http",
    "requests",
    "httpx",
    "psycopg",
    "sqlite3",
    "time",
    "random",
    "secrets",
    "importlib",
    "collectoo_worker.ai",
    "collectoo_worker.jobs",
    "collectoo_worker.runtime",
    "collectoo_worker.rate_tables",
    "collectoo_worker.rule_packs",
    "collectoo_worker.golden",
    "anthropic",
    "openai",
)
BANNED_CALLS = {
    "open",
    "float",
    "input",
    "print",
    "eval",
    "exec",
    "compile",
    "__import__",
    "breakpoint",
}
#: A clock under any name (`datetime.now`, `dt.datetime.now`, `date.today`, `time.time` …): an
#: attribute of these names, whatever it is read on.
CLOCK_ATTRIBUTES = {"now", "utcnow", "today", "time", "monotonic", "perf_counter", "time_ns"}


def _modules() -> list[Path]:
    files = sorted(ENGINE.rglob("*.py"))
    assert len(files) >= 14, files  # numbers … harness (plan §1)
    return files


def _faults(tree: ast.AST, name: str) -> list[str]:
    out: list[str] = []
    for node in ast.walk(tree):
        where = f"{name}:{getattr(node, 'lineno', '?')}"
        if isinstance(node, ast.Constant) and isinstance(node.value, float):
            out.append(f"{where} float literal")
        if isinstance(node, ast.Name) and node.id == "float":
            out.append(f"{where} float")
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id in BANNED_CALLS
        ):
            out.append(f"{where} call {node.func.id}")
        if isinstance(node, ast.Attribute) and node.attr in CLOCK_ATTRIBUTES:
            out.append(f"{where} clock {ast.unparse(node)}")
        # `/` of two integers is a float, and so is a power with a negative exponent: the engine
        # divides with `//`, `round_half_up` or `Fraction(numerator, denominator)` only
        if isinstance(node, ast.BinOp | ast.AugAssign) and isinstance(node.op, ast.Div):
            out.append(f"{where} division /")
        if (
            isinstance(node, ast.BinOp)
            and isinstance(node.op, ast.Pow)
            and isinstance(node.right, ast.UnaryOp)
            and isinstance(node.right.op, ast.USub)
        ):
            out.append(f"{where} negative power")
        if isinstance(node, ast.Global | ast.Nonlocal):
            out.append(f"{where} global state")
        names: list[str] = []
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module:
            names = [node.module]
        for mod in names:
            if any(mod == b or mod.startswith(b + ".") for b in BANNED_MODULES):
                out.append(f"{where} import {mod}")
    return out


def test_the_engine_is_pure() -> None:
    faults = [
        f for path in _modules() for f in _faults(ast.parse(path.read_text("utf-8")), path.name)
    ]
    assert faults == []


def test_the_static_test_catches_what_it_bans() -> None:
    """Its own control: each banned construct is caught."""
    sample = "\n".join(
        [
            "import os",
            "from pathlib import Path",
            "import random",
            "from collectoo_worker.ai import gateway",
            "import anthropic",
            "from datetime import datetime, date",
            "x = 0.5",
            "y = float('1')",
            "z = datetime.now()",
            "w = date.today()",
            "open('f')",
            "def f():\n    global x",
        ]
    )
    found = _faults(ast.parse(sample), "sample")
    for word in (
        "import os",
        "import pathlib",
        "import random",
        "import collectoo_worker.ai",
        "import anthropic",
        "float literal",
        "call float",
        "clock datetime.now",
        "clock date.today",
        "call open",
        "global state",
    ):
        assert any(word in f for f in found), word


def test_the_engine_version() -> None:
    assert replay.ENGINE_VERSION == "engine-1"


def test_the_static_test_catches_true_division_and_a_qualified_clock() -> None:
    """Review round 1 (ENG-9): `/` of two integers is a float, and a clock is a clock under any
    module name."""
    sample = "\n".join(
        [
            "import datetime as dt",
            "a = dt.datetime.now()",
            "b = x / y",
            "c = 2 ** -n",
            "d = m.date.today()",
            "e = x // y",
            "f = 2 ** n",
        ]
    )
    found = _faults(ast.parse(sample), "sample")
    assert any("clock" in f and ":2" in f for f in found), found
    assert any("division" in f and ":3" in f for f in found), found
    assert any("negative power" in f and ":4" in f for f in found), found
    assert any("clock" in f and ":5" in f for f in found), found
    assert not any(f.startswith(("sample:6 ", "sample:7 ")) for f in found), found
