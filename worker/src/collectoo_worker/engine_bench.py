"""Replay timings (design §15; docs/benchmarks/engine.md): `python -m
collectoo_worker.engine_bench`.

* one B2B file with 200 invoices and 50 payments (design §15's p99 target: 20 ms), replayed 30
  times;
* a mixed set of small files (B2B 3 invoices, B2C, consumer and professional loans), to estimate the
  nightly summary of 50,000 files in one process (target: 5 minutes; the set-based load is apart).

Pure engine time on the M3a-2 test-fixture packs and the real rate tables; nothing is read from or
written to the database. Deterministic inputs (seeded)."""

from __future__ import annotations

import argparse
import random
import statistics
import time
from collections.abc import Callable, Sequence
from datetime import date, timedelta
from pathlib import Path

from collectoo_worker import rate_tables, rule_packs
from collectoo_worker.engine import facts as f
from collectoo_worker.engine import schedule as sched
from collectoo_worker.engine.packs import Pack
from collectoo_worker.engine.replay import replay

FIXTURES = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "rule_packs" / "valid"
THROUGH = date(2026, 10, 31)


def _pack(code: str) -> Pack:
    path = next((FIXTURES / code).glob("*.yaml"))
    return rule_packs.load_file(path, root=FIXTURES)


def b2b_file(rng: random.Random, invoices: int, payments: int, name: str = "B") -> f.Facts:
    start = date(2025, 1, 15)
    items = []
    deltas = []
    for k in range(invoices):
        due = start + timedelta(days=rng.randint(-60, 500))
        items.append(
            f.Item(f"{name}-{k:03d}", "invoice", due_date=due, issue_date=due - timedelta(30))
        )
        deltas.append(f.Delta(items[-1].id, "principal", start, rng.randint(10_000, 5_000_000)))
    cash = tuple(
        f.CashEvent(
            f"{name}-P{k}", start + timedelta(days=rng.randint(1, 640)), rng.randint(1_000, 900_000)
        )
        for k in range(payments)
    )
    policy = f.ClaimPolicy(
        start, frozenset({"late_penalty", "b2b_flat_indemnity"}), "from_legal_start"
    )
    return f.Facts(
        account_id=name,
        legal_regime="commercial_b2b",
        currency="EUR",
        servicing_start=start,
        items=tuple(items),
        deltas=tuple(deltas),
        cash=cash,
        creditor_terms=f.CreditorTerms("unknown"),
        claim_policies=(policy,),
        owners=(f.OwnerPeriod(date(2015, 1, 1), "other"),),
        close_dates=tuple(date(y, m, 1) for y in (2025, 2026) for m in range(1, 13)),
    )


def b2c_file(rng: random.Random, name: str) -> f.Facts:
    start = date(2025, 3, 1)
    received = start + timedelta(days=rng.randint(0, 200))
    notice = f.Event(
        "MED",
        "formal_notice",
        received,
        details={
            "sent_on": received.isoformat(),
            "received_on": received.isoformat(),
            "method": "lrar",
        },
    )
    return f.Facts(
        account_id=name,
        legal_regime="consumer_b2c",
        currency="EUR",
        servicing_start=start,
        contract_date=date(2025, 1, 1),
        items=(f.Item(f"{name}-1", "invoice", due_date=start - timedelta(20)),),
        deltas=(f.Delta(f"{name}-1", "principal", start, rng.randint(5_000, 300_000)),),
        events=(notice,),
        claim_policies=(f.ClaimPolicy(start, frozenset({"legal_interest"})),),
        owners=(f.OwnerPeriod(date(2015, 1, 1), "other"),),
    )


def loan_file(rng: random.Random, name: str, regime: str) -> f.Facts:
    start = date(2025, 8, 20)
    lines = sched.rebuild(
        f"{name}-1",
        principal_minor=1_000_000,
        rate_micro=6_000_000,
        months=48,
        first_due=date(2023, 4, 5),
    )
    acc = date(2025, 12, 10) + timedelta(days=rng.randint(0, 60))
    notice = f.Event(
        "MED",
        "formal_notice",
        acc - timedelta(20),
        details={
            "sent_on": (acc - timedelta(20)).isoformat(),
            "received_on": (acc - timedelta(20)).isoformat(),
            "method": "lrar",
            "regularisation_days": 8,
        },
    )
    events = (notice, f.Event("DT", "acceleration", acc, details={"notice_event_id": "MED"}))
    terms = {
        "contract_rate_percent": "6",
        "rate_type": "fixed",
        "term_months": 48,
        "statutory_indemnity_clause": True,
        "late_margin_pp": "3",
        "capitalisation_clause": True,
        "contractual_indemnity": {"percent": "5", "base": ["principal", "contractual_interest"]},
    }
    claimed = frozenset(
        {
            "contractual_interest",
            "late_interest",
            "statutory_indemnity",
            "capitalised_interest",
            "contractual_indemnity",
        }
    )
    if regime.startswith("consumer"):
        terms = {
            k: v
            for k, v in terms.items()
            if k
            in ("contract_rate_percent", "rate_type", "term_months", "statutory_indemnity_clause")
        }
    return f.Facts(
        account_id=name,
        legal_regime=regime,
        currency="EUR",
        servicing_start=start,
        contract_date=date(2023, 3, 1),
        items=(f.Item(f"{name}-1", "loan_principal", issue_date=date(2023, 3, 1)),),
        deltas=(f.Delta(f"{name}-1", "principal", start, 424_666),),
        events=events,
        contract_terms=terms,
        claim_policies=(
            f.ClaimPolicy(
                start,
                claimed
                & frozenset({"contractual_interest", "late_interest", "statutory_indemnity"})
                if regime.startswith("consumer")
                else claimed,
            ),
        ),
        schedule=tuple(lines),
        owners=(f.OwnerPeriod(date(2015, 1, 1), "other"),),
    )


def _time(fn: Callable[[], object], n: int) -> list[float]:
    out = []
    for _ in range(n):
        t0 = time.perf_counter()
        fn()
        out.append((time.perf_counter() - t0) * 1000)
    return out


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m collectoo_worker.engine_bench")
    parser.add_argument("--runs", type=int, default=30)
    parser.add_argument("--mixed", type=int, default=400)
    args = parser.parse_args(argv)
    book = rate_tables.book()
    packs = {
        code: _pack(code)
        for code in (
            "b2b_invoice.commercial_b2b",
            "b2c_invoice.consumer_b2c",
            "consumer_instalment_loan.consumer_credit_pre_ccd2",
            "professional_loan.professional_credit",
        )
    }
    rng = random.Random(7)  # noqa: S311 - synthetic, seeded
    big = b2b_file(rng, 200, 50)
    replay(big, [packs["b2b_invoice.commercial_b2b"]], book, through=THROUGH)  # warm-up
    times = sorted(
        _time(
            lambda: replay(big, [packs["b2b_invoice.commercial_b2b"]], book, through=THROUGH),
            args.runs,
        )
    )
    p99 = times[min(len(times) - 1, int(len(times) * 0.99))]
    median = statistics.median(times)
    label = f"B2B 200 invoices, 50 payments ({args.runs} runs)"
    print(f"{label}: median {median:.1f} ms, p99 {p99:.1f} ms")
    mixed: list[tuple[f.Facts, Pack]] = []
    for k in range(args.mixed):
        kind = k % 4
        if kind == 0:
            mixed.append((b2b_file(rng, 3, 1, f"M{k}"), packs["b2b_invoice.commercial_b2b"]))
        elif kind == 1:
            mixed.append((b2c_file(rng, f"M{k}"), packs["b2c_invoice.consumer_b2c"]))
        elif kind == 2:
            mixed.append(
                (
                    loan_file(rng, f"M{k}", "consumer_credit_pre_ccd2"),
                    packs["consumer_instalment_loan.consumer_credit_pre_ccd2"],
                )
            )
        else:
            mixed.append(
                (
                    loan_file(rng, f"M{k}", "professional_credit"),
                    packs["professional_loan.professional_credit"],
                )
            )
    t0 = time.perf_counter()
    for facts, pack in mixed:
        replay(facts, [pack], book, through=THROUGH)
    per_file = (time.perf_counter() - t0) * 1000 / len(mixed)
    nightly = per_file * 50  # 50,000 files, in seconds
    print(f"mixed small files: {per_file:.2f} ms per file; 50,000 files ≈ {nightly:.0f} s")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
