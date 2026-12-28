"""M3b-1 review round 1 (UIO-5): `engine.summary`'s row for `private.engine_summary_write`, from
a replay — pure, on the committed b2b_invoice pack's golden cases. A provisional file keeps its
figures (they stop at the last known day); every note reaches the page; a blocked file is blocked
whatever else it is (the worst state first); the pack's state is the least advanced of the versions
used (a version to validate is never final), the version named the latest; hors calcul keeps its
first day; the run's stamp is the row's."""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any

from collectoo_worker import engine_db, golden
from collectoo_worker.engine.replay import Note
from collectoo_worker.jobs import engine as engine_job

B2B = Path(__file__).parent / "golden" / "b2b_invoice"


def _loaded(case: golden.Outcome, *blocked: engine_db.Block) -> engine_db.Loaded:
    return engine_db.Loaded(
        account_id=case.case.facts.account_id,
        organization_id="org",
        pack_code="b2b_invoice.commercial_b2b",
        facts=case.case.facts,
        packs=(golden.pack_for(case.case),),
        blocked=blocked,
        ledger={"principal": 100_000, "interest": 0, "indemnity": 0, "other": 0, "total": 100_000},
    )


def _row(
    name: str, *blocked: engine_db.Block, states: dict[str, tuple[str, date, int]] | None = None
) -> dict[str, Any]:
    case = golden.run_case(B2B / f"{name}.yaml")
    loaded = _loaded(case, *blocked)
    version = str(loaded.packs[0].version_id)
    return engine_job.summary_row(
        loaded,
        None if blocked else case.result,
        as_of=case.case.as_of,
        stamp=4242,
        states=states or {version: ("to_validate", date(2019, 4, 26), 1)},
    )


def test_a_provisional_file_keeps_its_figures() -> None:
    case = golden.run_case(B2B / "no-clause-before-ecb.yaml")
    row = _row("no-clause-before-ecb")
    assert row["status"] == "provisional"
    assert row["reasons"][0]["reason"] == "rate_missing"
    assert row["total_minor"] == case.result.totals()["total"] is not None
    assert row["interest_minor"] == case.result.totals()["interest"] > 0
    assert row["pending_minor"] == row["total_minor"] - row["ledger_total_minor"]
    assert row["stamp"] == 4242 and row["pack_state"] == "to_validate"


def test_every_note_reaches_the_row() -> None:
    row = _row("cgv-below-floor")
    assert {n["code"] for n in row["notes"]} == {"below_floor"}
    held = _row("flat-indemnity-dispute")
    assert [n["code"] for n in held["notes"]] == ["charge_held"]
    assert held["indemnity_minor"] == 0  # the €40 held is not in the figures


def test_blocked_is_the_worst_state_and_hors_calcul_keeps_its_day() -> None:
    row = _row("opening-on-due-date", engine_db.Block("ledger_unsupported", "accrual x"))
    assert (row["status"], row["computable"], row.get("total_minor")) == ("blocked", False, None)
    assert row["reasons"] == [
        {"state": "blocked", "reason": "ledger_unsupported", "detail": "accrual x"}
    ]
    states = engine_job._status  # the order of the states, directly
    loaded = _loaded(
        golden.run_case(B2B / "no-clause-before-ecb.yaml"), engine_db.Block("legal_date_missing")
    )
    status, reasons = states(loaded, golden.run_case(B2B / "no-clause-before-ecb.yaml").result)
    assert status == "blocked"
    assert [r["state"] for r in reasons] == ["blocked", "provisional"]


def test_the_pack_state_is_the_least_advanced_version_used_and_the_latest_is_named() -> None:
    case = golden.run_case(B2B / "example-3.d1.yaml")
    loaded = _loaded(case)
    used = str(loaded.packs[0].version_id)
    other = "00000000-0000-0000-0000-00000000beef"
    later_result = replace(case.result, pack_version_ids=(used, other))
    row = engine_job.summary_row(
        loaded,
        later_result,
        as_of=case.case.as_of,
        stamp=7,
        states={
            used: ("active", date(2019, 4, 26), 1),
            other: ("to_validate", date(2027, 1, 1), 1),
        },
    )
    assert row["pack_state"] == "to_validate"  # one version to validate: never final
    assert row["pack_version_id"] == other  # the latest version used is named
    both_active = engine_job.summary_row(
        loaded,
        later_result,
        as_of=case.case.as_of,
        stamp=7,
        states={used: ("active", date(2019, 4, 26), 1), other: ("validated", date(2019, 4, 26), 2)},
    )
    assert (both_active["pack_state"], both_active["pack_version_id"]) == ("validated", other)


def test_hors_calcul_keeps_its_first_day_and_no_figure() -> None:
    case = golden.run_case(Path(__file__).parent / "golden" / "b2c_invoice" / "judgment.yaml")
    loaded = _loaded(case)
    version = str(loaded.packs[0].version_id)
    row = engine_job.summary_row(
        loaded,
        case.result,
        as_of=case.case.as_of,
        stamp=1,
        states={version: ("to_validate", date(2016, 10, 1), 1)},
    )
    assert case.result.frozen_from is not None
    assert (row["status"], row["frozen_from"]) == (
        "hors_calcul",
        case.result.frozen_from.isoformat(),
    )
    assert "total_minor" not in row and row["reasons"][0]["reason"] == "judgment"


def test_the_value_date_notes_follow_the_replay_s() -> None:
    """M3b-1 follow-up (brief B4; founder question 25; OQ-62; review rounds 5 and 6): the job's
    replay (`jobs.engine._replay`, `value_dates.choose`) puts the value-date note after the
    replay's own — here the booking dates used, the earlier date claiming more on the calculation
    date 2026-12-31 — and the row carries every note in that order; a blocked file shows none."""
    case = golden.run_case(B2B / "cash-counted-first-returned-after-booking.yaml")
    loaded = replace(_loaded(case), earlier=case.case.earlier, moved=case.case.moved)
    result = engine_job._replay(loaded, golden.book_for(case.case), case.case.as_of)
    version = str(loaded.packs[0].version_id)
    states = {version: ("to_validate", date(2019, 4, 26), 1)}
    row = engine_job.summary_row(loaded, result, as_of=case.case.as_of, stamp=1, states=states)
    assert [n["code"] for n in row["notes"]] == [n.code for n in result.notes]
    assert row["notes"][-1] == {
        "code": "payment_booking_date",
        "date": "2026-12-31",
        "detail": "1:5052824:5052625:EUR:0",
    }
    assert result.notes[-1] == Note(
        "payment_booking_date", None, None, date(2026, 12, 31), "1:5052824:5052625:EUR:0"
    )
    assert row["total_minor"] == 5_052_625
    blocked = replace(loaded, blocked=(engine_db.Block("ledger_unsupported", "reversal x"),))
    assert (
        engine_job.summary_row(blocked, None, as_of=case.case.as_of, stamp=1, states=states)[
            "notes"
        ]
        == []
    )
