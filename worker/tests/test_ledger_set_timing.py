"""The days of worker/tests/ledger_set_timing.py (M3c-1 step 1), a script run by hand on a stack:
`--runs 12` died after several minutes on « ledger: entry 1 needs a past date », having used every
day passed since October."""

from __future__ import annotations

from datetime import date

import ledger_set_helpers as sets
import ledger_set_timing


def test_any_number_of_runs_finds_a_day_that_has_passed_and_a_key_of_its_own() -> None:
    day = ledger_set_timing.days()
    used = [day() for _ in range(1000)]
    assert len(set(used)) == 1000
    booked = {date.fromisoformat(sets.booked(d)) for d in used}
    assert min(booked) == date(2026, 10, 1) > date.fromisoformat(sets.START)
    assert max(booked) == date(2026, 12, 30)
    assert used[:2] == ["2026-10-01", "2026-10-02"]
    assert used[91:93] == ["2026-10-01#2", "2026-10-02#2"]
