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
    # floats through a module: math.pow, math.sqrt, cmath, statistics.mean, operator.truediv …
    "math",
    "cmath",
    "statistics",
    "operator",
    "builtins",  # builtins.pow, builtins.float …
    "numpy",
    "pandas",
    "polars",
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
    "pow",  # pow(x, -n) is a float
    "complex",
}
#: True division by its method name, read on anything (`x.__truediv__(y)`, `getattr(x, "…")`).
TRUE_DIVISION = {"__truediv__", "__rtruediv__", "__itruediv__"}
#: A float or a complex by its method name (`x.__pow__(-1)` is a float; `__float__`), or through
#: `__builtins__`. A name assembled at run time (`getattr(x, "__true" + "div__")`) is not read: code
#: review is the guard there.
FLOAT_NAMES = {"__pow__", "__rpow__", "__ipow__", "__float__", "__complex__", "__builtins__"}
#: A clock under any name (`datetime.now`, `dt.datetime.now`, `date.today`, `time.time` …): an
#: attribute of these names, whatever it is read on.
CLOCK_ATTRIBUTES = {"now", "utcnow", "today", "time", "monotonic", "perf_counter", "time_ns"}


def _modules() -> list[Path]:
    files = sorted(ENGINE.rglob("*.py"))
    assert len(files) >= 14, files  # numbers … harness (plan §1)
    return files


def _faults(tree: ast.AST, name: str) -> list[str]:  # noqa: PLR0912 - one check per construct
    out: list[str] = []
    for node in ast.walk(tree):
        where = f"{name}:{getattr(node, 'lineno', '?')}"
        if isinstance(node, ast.Constant) and isinstance(node.value, float):
            out.append(f"{where} float literal")
        if isinstance(node, ast.Constant) and isinstance(node.value, complex):
            out.append(f"{where} complex literal")
        if (
            (isinstance(node, ast.Attribute) and node.attr in FLOAT_NAMES)
            or (isinstance(node, ast.Name) and node.id in FLOAT_NAMES)
            or (isinstance(node, ast.Constant) and node.value in FLOAT_NAMES)
        ):
            out.append(f"{where} float method {ast.unparse(node)}")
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
        if (
            (isinstance(node, ast.Attribute) and node.attr in TRUE_DIVISION)
            or (isinstance(node, ast.Name) and node.id in TRUE_DIVISION)
            or (isinstance(node, ast.Constant) and node.value in TRUE_DIVISION)
        ):
            out.append(f"{where} true division {ast.unparse(node)}")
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


def test_the_static_test_catches_float_functions() -> None:
    """Verifier lows of review round 1: a float through a module (`math`, `cmath`, `statistics`,
    `operator.truediv`), the builtin `pow` (`pow(x, -n)` is a float) or true division by its
    method name, whatever it is read on."""
    sample = "\n".join(
        [
            "import math",
            "import cmath",
            "import statistics",
            "import operator",
            "from math import floor",
            "from operator import truediv",
            "a = pow(x, -n)",
            "b = x.__truediv__(y)",
            "c = y.__rtruediv__(x)",
            "d = getattr(x, '__truediv__')(y)",
            "x.__itruediv__(y)",
        ]
    )
    found = _faults(ast.parse(sample), "sample")
    for line, word in (
        (1, "import math"),
        (2, "import cmath"),
        (3, "import statistics"),
        (4, "import operator"),
        (5, "import math"),
        (6, "import operator"),
        (7, "call pow"),
        (8, "true division"),
        (9, "true division"),
        (10, "true division"),
        (11, "true division"),
    ):
        assert any(f.startswith(f"sample:{line} ") and word in f for f in found), (line, found)


def test_the_static_test_catches_complex_numbers_and_float_methods() -> None:
    """Verifier low NEW-3 of the M3a-4 follow-up: a complex literal or call, a power or a float by
    its method name, the builtins module or `__builtins__`, an array library, and true division
    by a bare name."""
    sample = "\n".join(
        [
            "a = 1j",
            "b = complex(1, 2)",
            "c = x.__pow__(-1)",
            "d = y.__rpow__(2)",
            "e = Fraction(1, 3).__float__()",
            "import builtins",
            "f = __builtins__.pow(2, -1)",
            "import numpy",
            "g = __truediv__(x, y)",
            "h = getattr(x, '__float__')()",
        ]
    )
    found = _faults(ast.parse(sample), "sample")
    for line, word in (
        (1, "complex literal"),
        (2, "call complex"),
        (3, "float method"),
        (4, "float method"),
        (5, "float method"),
        (6, "import builtins"),
        (7, "float method"),
        (8, "import numpy"),
        (9, "true division"),
        (10, "float method"),
    ):
        assert any(f.startswith(f"sample:{line} ") and word in f for f in found), (line, found)
