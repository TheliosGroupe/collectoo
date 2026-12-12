"""Builders for the engine's tests: the M3a-2 fixture packs (design §7.2-§7.5 shapes), the rate
tables' book, synthetic books, and files of each claim type with sensible defaults."""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import replace
from datetime import date, timedelta
from functools import cache
from pathlib import Path
from typing import Any

from collectoo_worker import rate_tables, rule_packs
from collectoo_worker.engine import facts as f
from collectoo_worker.engine import packs
from collectoo_worker.engine import schedule as sc
from collectoo_worker.engine.numbers import percent_micro
from collectoo_worker.engine.packs import Pack
from collectoo_worker.engine.rates import (
    INDICES,
    Rate,
    RateBook,
    RateRow,
    semester_end,
    semester_start,
)
from collectoo_worker.engine.replay import Replay, replay

FIXTURES = Path(__file__).parent / "fixtures" / "rule_packs" / "valid"
B2B = "b2b_invoice.commercial_b2b"
B2C = "b2c_invoice.consumer_b2c"
PRO = "professional_loan.professional_credit"
CONSUMER = "consumer_instalment_loan.consumer_credit_pre_ccd2"


def fixture_path(code: str) -> Path:
    return next((FIXTURES / code).glob("*.yaml"))


@cache
def fixture_pack(code: str) -> Pack:
    return rule_packs.load_file(fixture_path(code), root=FIXTURES)


def edited_pack(code: str, *edits: tuple[str, str], revision: int | None = None) -> Pack:
    """The fixture with textual edits (old, new), validated again by the real loader."""
    text = fixture_path(code).read_text(encoding="utf-8")
    for old, new in edits:
        assert old in text, old
        text = text.replace(old, new, 1)
    if revision is not None:
        text = text.replace("revision: 1\n", f"revision: {revision}\n", 1)
    name = f"{code}/{fixture_path(code).name}"
    if revision is not None:
        name = name.replace(".r1.", f".r{revision}.")
    return packs.parse_text(
        text, name, schema=rule_packs.schema(), open_questions=rule_packs.open_questions()
    )


@cache
def tables() -> RateBook:
    return rate_tables.book()


def synthetic_book(values: Mapping[tuple[str, date], str]) -> RateBook:
    """A book from (index, a day of the semester) → « 2.75 »: semesters for legal rates, the 1
    January / 1 July observation for the ECB."""
    rows = []
    for (index, day), text in values.items():
        start = semester_start(day)
        end = semester_end(start) if index != "ecb_mro" else date.fromordinal(start.toordinal() + 1)
        rows.append(
            RateRow(
                id=uuid.uuid5(uuid.NAMESPACE_URL, f"test:{index}:{start}"),
                index=index,
                valid_from=start,
                valid_to=end,
                revision=1,
                micro=percent_micro(text),
                supersedes_id=None,
                recorded_at=None,
            )
        )
    return RateBook(rows)


def carried_to(rows: Iterable[RateRow], today: date) -> RateBook:
    """The book of `rows` (public.rate_value's), each index carried by a test row from its last
    loaded semester through `today`'s, at that semester's value: what a test of the live
    calculation « through today » reads whatever the date. A semester's arrêté or ECB notice is
    published only around its first day, so on 1 January or 1 July the loaded rates may not cover
    today yet; the product then says « provisoire » (rate_missing, never a stale rate: tested with
    synthetic books in test_engine_rules and test_engine_summary_rows), which is not what these
    tests are about. A loaded row is never replaced: while the loaded rates cover today, this is
    the loaded book itself."""
    loaded = list(rows)
    book = RateBook(loaded)
    carried: list[RateRow] = []
    for index, periodicity in INDICES.items():
        # the semesters' rows (the ECB's 1 January / 1 July observations: the only ones read)
        starts = [
            r.valid_from
            for r in loaded
            if r.index == index and r.valid_from == semester_start(r.valid_from)
        ]
        if not starts:
            continue
        last = book.value(index, max(starts))
        assert isinstance(last, Rate)  # a loaded semester has a value
        start = semester_end(max(starts))
        while start <= today:
            end = semester_end(start) if periodicity == "semester" else start + timedelta(days=1)
            carried.append(
                RateRow(
                    id=uuid.uuid5(uuid.NAMESPACE_URL, f"test:carried:{index}:{start}"),
                    index=index,
                    valid_from=start,
                    valid_to=end,
                    revision=1,
                    micro=last.micro,
                    supersedes_id=None,
                    recorded_at=None,
                )
            )
            start = semester_end(start)
    return RateBook([*loaded, *carried]) if carried else book


def _policy(
    start: date, claimed: Iterable[str], pre_cutoff: str = "from_servicing_start"
) -> f.ClaimPolicy:
    return f.ClaimPolicy(effective_from=start, claimed=frozenset(claimed), pre_cutoff=pre_cutoff)


def b2b(  # noqa: PLR0913 - a file with every default a test may change
    *,
    principal: int = 1_200_000,
    due: date | None = date(2026, 4, 1),
    start: date = date(2026, 3, 2),
    clause: str | None = "unknown",
    cgv: str | None = None,
    events: Sequence[f.Event] = (),
    holds: Sequence[f.Hold] = (),
    cash: Sequence[f.CashEvent] = (),
    claimed: Iterable[str] = ("late_penalty", "b2b_flat_indemnity"),
    pre_cutoff: str = "from_servicing_start",
    terms: Mapping[str, Any] | None = None,
    public_body: bool | None = None,
    items: Sequence[f.Item] | None = None,
    openings: Sequence[f.Delta] | None = None,
) -> f.Facts:
    items = items or (f.Item("F-1", "invoice", due_date=due, issue_date=date(2026, 3, 2)),)
    openings = openings or tuple(f.Delta(i.id, "principal", start, principal) for i in items)
    return f.Facts(
        account_id="A-B2B",
        legal_regime="commercial_b2b",
        currency="EUR",
        servicing_start=start,
        items=tuple(items),
        deltas=tuple(openings),
        events=tuple(events),
        holds=tuple(holds),
        cash=tuple(cash),
        creditor_terms=None if clause is None else f.CreditorTerms(clause, cgv),
        contract_terms=dict(terms or {}),
        claim_policies=(_policy(start, claimed, pre_cutoff),),
        owners=(f.OwnerPeriod(date(2015, 1, 1), "other"),),
        party_public_body=public_body,
    )


def notice(  # noqa: PLR0913 - a notice's facts, all optional but its receipt
    received: date | None,
    *,
    sent: date | None = None,
    days: int | None = None,
    item: str | None = None,
    source: str = "ops",
    id: str = "MED",
) -> f.Event:
    details: dict[str, Any] = {
        "sent_on": (sent or received or date(2026, 1, 1)).isoformat(),
        "method": "lrar",
    }
    if received is not None:
        details["received_on"] = received.isoformat()
    if days is not None:
        details["regularisation_days"] = days
    when = received or sent
    assert when is not None
    return f.Event(id, "formal_notice", when, item_id=item, details=details, source=source)


def b2c(  # noqa: PLR0913
    *,
    principal: int = 48_000,
    due: date = date(2026, 2, 10),
    start: date = date(2026, 3, 1),
    events: Sequence[f.Event] = (notice(date(2026, 3, 20), sent=date(2026, 3, 17)),),
    cash: Sequence[f.CashEvent] = (),
    owner: str = "other",
    claimed: Iterable[str] = ("legal_interest",),
    pre_cutoff: str = "from_servicing_start",
    terms: Mapping[str, Any] | None = None,
) -> f.Facts:
    return f.Facts(
        account_id="A-B2C",
        legal_regime="consumer_b2c",
        currency="EUR",
        servicing_start=start,
        contract_date=date(2026, 1, 10),
        items=(f.Item("FAC-1", "invoice", due_date=due, issue_date=date(2026, 1, 10)),),
        deltas=(f.Delta("FAC-1", "principal", start, principal),),
        events=tuple(events),
        cash=tuple(cash),
        contract_terms=dict(terms or {}),
        claim_policies=(_policy(start, claimed, pre_cutoff),),
        owners=(f.OwnerPeriod(date(2015, 1, 1), owner),),
    )


def loan_events(
    notice_on: date, acceleration: date, *, days: int | None = 15, source: str = "ops"
) -> tuple[f.Event, ...]:
    med = notice(notice_on, sent=notice_on, days=days, id="MED", source=source)
    acc = f.Event(
        "DT", "acceleration", acceleration, details={"notice_event_id": "MED"}, source=source
    )
    return (med, acc)


def consumer(  # noqa: PLR0913
    *,
    start: date = date(2025, 8, 20),
    principal: int = 424_666,
    events: Sequence[f.Event] = loan_events(date(2025, 11, 20), date(2025, 12, 10)),
    terms: Mapping[str, Any] | None = None,
    claimed: Iterable[str] = ("contractual_interest", "late_interest", "statutory_indemnity"),
    cash: Sequence[f.CashEvent] = (),
) -> f.Facts:
    lines = sc.rebuild(
        "L-1",
        principal_minor=1_000_000,
        rate_micro=6_000_000,
        months=48,
        first_due=date(2023, 4, 5),
    )
    base_terms = {
        "contract_rate_percent": "6",
        "rate_type": "fixed",
        "term_months": 48,
        "statutory_indemnity_clause": True,
    }
    return f.Facts(
        account_id="A-CONS",
        legal_regime="consumer_credit_pre_ccd2",
        currency="EUR",
        servicing_start=start,
        contract_date=date(2023, 3, 1),
        items=(f.Item("L-1", "loan_principal", due_date=None, issue_date=date(2023, 3, 1)),),
        deltas=(f.Delta("L-1", "principal", start, principal),),
        events=tuple(events),
        cash=tuple(cash),
        contract_terms={**base_terms, **(terms or {})},
        claim_policies=(_policy(start, claimed),),
        schedule=tuple(lines),
        owners=(f.OwnerPeriod(date(2015, 1, 1), "other"),),
    )


def pro(  # noqa: PLR0913
    *,
    start: date = date(2025, 8, 20),
    principal: int = 1_956_047,
    events: Sequence[f.Event] = loan_events(date(2025, 9, 15), date(2025, 9, 30), days=8),
    terms: Mapping[str, Any] | None = None,
    claimed: Iterable[str] = (
        "contractual_interest",
        "late_interest",
        "legal_interest",
        "capitalised_interest",
        "contractual_indemnity",
    ),
    cash: Sequence[f.CashEvent] = (),
    contract_date: date = date(2022, 6, 1),
) -> f.Facts:
    lines = sc.rebuild(
        "P-1",
        principal_minor=5_000_000,
        rate_micro=4_200_000,
        months=60,
        first_due=date(2022, 7, 10),
    )
    base_terms: dict[str, Any] = {
        "contract_rate_percent": "4.2",
        "rate_type": "fixed",
        "term_months": 60,
        "late_margin_pp": "3",
        "contractual_indemnity": {"percent": "5", "base": ["principal", "contractual_interest"]},
        "capitalisation_clause": True,
    }
    return f.Facts(
        account_id="A-PRO",
        legal_regime="professional_credit",
        currency="EUR",
        servicing_start=start,
        contract_date=contract_date,
        items=(f.Item("P-1", "loan_principal", due_date=None, issue_date=contract_date),),
        deltas=(f.Delta("P-1", "principal", start, principal),),
        events=tuple(events),
        cash=tuple(cash),
        contract_terms={**base_terms, **(terms or {})},
        claim_policies=(_policy(start, claimed),),
        schedule=tuple(lines),
        owners=(f.OwnerPeriod(date(2015, 1, 1), "other"),),
    )


def run(
    facts: f.Facts,
    code: str,
    through: date,
    *,
    book: RateBook | None = None,
    pack: Pack | None = None,
    **kw: Any,
) -> Replay:
    return replay(facts, [pack or fixture_pack(code)], book or tables(), through=through, **kw)


def with_(facts: f.Facts, **changes: Any) -> f.Facts:
    return replace(facts, **changes)
