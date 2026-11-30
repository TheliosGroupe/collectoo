"""The replay benchmark runs (docs/benchmarks/engine.md; design §15), on a small size."""

from __future__ import annotations

import pytest

from collectoo_worker import engine_bench


def test_the_benchmark_runs(capsys: pytest.CaptureFixture[str]) -> None:
    assert engine_bench.main(["--runs", "2", "--mixed", "8"]) == 0
    out = capsys.readouterr().out
    assert "B2B 200 invoices, 50 payments" in out
    assert "per file" in out
