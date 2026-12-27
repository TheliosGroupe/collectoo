# ruff: noqa: E501, RUF001 - rate-table fixtures read better unwrapped, with the OJ's own quotes
"""M3a-1 (ROADMAP M3-01; design docs/design/m3-calculation.md §6, plan docs/design/m3a-1-plan.md): the
rate tables and the RateBook.

* the loader (collectoo_worker.rate_tables) refuses a float anywhere, an unquoted or non-string
  rate_percent, unknown keys, incomplete entries and a value its quote does not print;
* the table test: every legal-rate semester of worker/rate_tables/legal_rate.yaml, read from the raw
  YAML (not through the loader), on its first, a middle and its last day, returns the arrêté's value
  and its row id for both indices; the ECB index returns the 1 January / 1 July observation on every
  day of the semester, never another month's notice;
* outside the span, and in a gap, the book answers Missing(index, semester), never a guess;
* « as known at » reads; the book's own refusals; the missing-rate alert's rule;
* the generated rows in supabase/migrations equal the YAML (`make rates`);
* static: the engine package has no float, clock, I/O or LLM import."""

import ast
import os
import re
import subprocess
import sys
import uuid
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
import yaml

from collectoo_worker import rate_tables
from collectoo_worker.engine import rates
from collectoo_worker.engine.rates import (
    INDICES,
    Missing,
    MissingSemester,
    Rate,
    RateBook,
    RateBookError,
    RateRow,
    missing_semesters,
    semester_of,
    semester_start,
)

WORKER = Path(__file__).resolve().parents[1]
TABLES = WORKER / "rate_tables"
MIGRATIONS = WORKER.parent / "supabase" / "migrations"
ENGINE = WORKER / "src" / "collectoo_worker" / "engine"
NAMESPACE = uuid.UUID("5b0c3c7e-7d1a-5e7b-9c43-2f1e6a8d4b90")
LEGAL = ("legal_rate_consumer_creditor", "legal_rate_other")


def _raw(name: str) -> list[dict[str, Any]]:
    data = yaml.safe_load((TABLES / name).read_text(encoding="utf-8"))
    entries: list[dict[str, Any]] = data["entries"]
    return entries


def _row_id(index: str, valid_from: date, revision: int = 1) -> uuid.UUID:
    return uuid.uuid5(NAMESPACE, f"rate_value:{index}:{valid_from.isoformat()}:r{revision}")


def _micro(percent: str) -> int:
    return int(Decimal(percent) * 1_000_000)


@pytest.fixture(scope="module")
def book() -> RateBook:
    return rate_tables.book(TABLES)


# -- the tables as read ---------------------------------------------------------------------------


def test_every_semester_2015_h1_to_2027_h1_has_both_legal_rates() -> None:
    raw = _raw("legal_rate.yaml")
    starts = [date(y, m, 1) for y in range(2015, 2027) for m in (1, 7)] + [date(2027, 1, 1)]
    for index in LEGAL:
        assert sorted(e["valid_from"] for e in raw if e["index"] == index) == starts, index
    assert len(raw) == 50


def test_2027_h1_is_the_arrete_of_17_december_2026_word_for_word() -> None:
    """Both rates of the first semester 2027, their source and article 1 as printed (JORF n°0300 of
    24 December 2026; read on LibreJustice, the norm and the JORF notice alike)."""
    entries = [e for e in _raw("legal_rate.yaml") if e["valid_from"] == date(2027, 1, 1)]
    assert {e["index"]: e["rate_percent"] for e in entries} == {
        "legal_rate_consumer_creditor": "7.57",
        "legal_rate_other": "3.33",
    }
    for e in entries:
        assert e["source"] == {
            "title": "Arrêté du 17 décembre 2026 relatif à la fixation du taux de l'intérêt légal",
            "url": "https://librejustice.fr/norm/fr/arrete-du-17-decembre-2026-relatif-a-la-fixation-du-taux-de-l-interet-legal",
            "article": "1",
            "reference": "JORF n°0300 du 24 décembre 2026, NOR ECOT2635111A",
            "published_on": date(2026, 12, 24),
            "quote": "Pour le premier semestre 2027, le taux de l'intérêt légal est fixé :\n"
            "1° Pour les créances des personnes physiques n'agissant pas pour des besoins"
            " professionnels : à 7,57 % ;\n"
            "2° Pour tous les autres cas : à 3,33 %.",
        }


def test_the_ecb_rate_of_1_january_2027_waits_for_its_oj_notice(book: RateBook) -> None:
    """The ECB rate comes only from the Official Journal C notice « … on 1 January 2027 », not yet
    published: no entry from another source, so every day of 2027-H1 is Missing for this index
    while both legal rates answer."""
    assert max(e["valid_from"] for e in _raw("ecb_mro.yaml")) == date(2026, 10, 1)
    for day in (date(2027, 1, 1), date(2027, 1, 2), date(2027, 6, 30)):
        assert book.value("ecb_mro", day) == Missing(index="ecb_mro", semester="2027-H1")
        for index, percent in zip(LEGAL, ("7.57", "3.33"), strict=True):
            got = book.value(index, day)
            assert isinstance(got, Rate) and got.micro == _micro(percent), (index, day)


def test_ecb_has_every_1_january_and_1_july_2019_to_2026() -> None:
    raw = _raw("ecb_mro.yaml")
    days = {e["valid_from"] for e in raw}
    assert {date(y, m, 1) for y in range(2019, 2027) for m in (1, 7)} <= days
    assert len(raw) == 30
    assert all(d.day == 1 for d in days)


def test_known_values_against_the_design_seed() -> None:
    """The four semesters the design had already read (§3.1) and the one CALCULATION_RULES §4.1
    doubted (2025-H2 « autres cas » 2,76 %, now read on the arrêté in full)."""
    raw = {(e["index"], e["valid_from"]): e["rate_percent"] for e in _raw("legal_rate.yaml")}
    assert raw[("legal_rate_consumer_creditor", date(2024, 1, 1))] == "8.01"
    assert raw[("legal_rate_other", date(2024, 1, 1))] == "5.07"
    assert raw[("legal_rate_consumer_creditor", date(2025, 7, 1))] == "6.65"
    assert raw[("legal_rate_other", date(2025, 7, 1))] == "2.76"
    assert raw[("legal_rate_other", date(2026, 1, 1))] == "2.62"
    assert raw[("legal_rate_other", date(2026, 7, 1))] == "2.75"
    assert raw[("legal_rate_consumer_creditor", date(2015, 1, 1))] == "4.06"
    assert raw[("legal_rate_other", date(2015, 1, 1))] == "0.93"


# -- the table test -------------------------------------------------------------------------------


def test_lookup_returns_the_arretes_value_and_its_row_id(book: RateBook) -> None:
    for e in _raw("legal_rate.yaml"):
        start: date = e["valid_from"]
        end = date(start.year, 7, 1) if start.month == 1 else date(start.year + 1, 1, 1)
        for day in (start, start + timedelta(days=90), end - timedelta(days=1)):
            got = book.value(e["index"], day)
            assert got == Rate(
                index=e["index"],
                semester=semester_of(start),
                micro=_micro(e["rate_percent"]),
                row_id=_row_id(e["index"], start),
                revision=1,
                valid_from=start,
                valid_to=end,
            ), (e["index"], day)


def test_ecb_is_the_semester_start_observation_on_every_day(book: RateBook) -> None:
    observed = {e["valid_from"]: e["rate_percent"] for e in _raw("ecb_mro.yaml")}
    day = date(2019, 1, 1)
    while day < date(2027, 1, 1):
        start = semester_start(day)
        got = book.value("ecb_mro", day)
        assert isinstance(got, Rate), day
        assert (got.micro, got.row_id, got.valid_from, got.valid_to) == (
            _micro(observed[start]),
            _row_id("ecb_mro", start),
            start,
            start + timedelta(days=1),
        ), day
        day += timedelta(days=1)


@pytest.mark.parametrize(
    ("day", "percent"),
    [
        (date(2019, 1, 1), "0.00"),
        (date(2022, 12, 31), "0.00"),  # the 1 July 2022 value, not the 0,50 % of August's notice
        (date(2022, 8, 15), "0.00"),
        (date(2023, 1, 1), "2.50"),
        (date(2023, 3, 15), "2.50"),  # not the corrected 3,00 % of 1 March 2023
        (date(2023, 7, 1), "4.00"),
        (date(2024, 1, 1), "4.50"),
        (date(2024, 7, 1), "4.25"),
        (date(2025, 1, 1), "3.15"),
        (date(2025, 7, 1), "2.15"),
        (date(2026, 1, 1), "2.15"),
        (date(2026, 10, 15), "2.40"),  # not the 2,65 % of 1 October 2026
    ],
)
def test_ecb_value_at_1_january_and_1_july(book: RateBook, day: date, percent: str) -> None:
    got = book.value("ecb_mro", day)
    assert isinstance(got, Rate)
    assert got.micro == _micro(percent)


@pytest.mark.parametrize(
    ("index", "day", "semester"),
    [
        ("legal_rate_consumer_creditor", date(2014, 12, 31), "2014-H2"),
        ("legal_rate_other", date(2014, 1, 1), "2014-H1"),
        ("legal_rate_other", date(2027, 7, 1), "2027-H2"),
        ("legal_rate_consumer_creditor", date(2027, 12, 31), "2027-H2"),
        ("ecb_mro", date(2018, 12, 31), "2018-H2"),
        ("ecb_mro", date(2027, 1, 1), "2027-H1"),
        ("ecb_mro", date(2031, 8, 1), "2031-H2"),
    ],
)
def test_outside_the_span_is_missing(book: RateBook, index: str, day: date, semester: str) -> None:
    assert book.value(index, day) == Missing(index=index, semester=semester)


def _row(  # noqa: PLR0913, PLR0917 - a rate row, one parameter per column
    index: str,
    start: date,
    percent: str,
    revision: int = 1,
    recorded_at: datetime | None = None,
    supersedes: uuid.UUID | None = None,
) -> RateRow:
    end = (
        start + timedelta(days=1)
        if INDICES.get(index) == "observation"
        else (date(start.year, 7, 1) if start.month == 1 else date(start.year + 1, 1, 1))
    )
    return RateRow(
        id=_row_id(index, start, revision),
        index=index,
        valid_from=start,
        valid_to=end,
        revision=revision,
        micro=_micro(percent),
        supersedes_id=supersedes,
        recorded_at=recorded_at,
    )


def test_a_semester_gap_is_missing() -> None:
    gap = RateBook(
        [
            _row("legal_rate_other", date(2015, 1, 1), "9.99"),
            _row("legal_rate_other", date(2016, 1, 1), "9.98"),
        ]
    )
    assert gap.value("legal_rate_other", date(2015, 9, 30)) == Missing(
        "legal_rate_other", "2015-H2"
    )
    assert isinstance(gap.value("legal_rate_other", date(2016, 6, 30)), Rate)
    assert gap.value("ecb_mro", date(2016, 6, 30)) == Missing("ecb_mro", "2016-H1")


def test_an_ecb_month_without_a_semester_start_observation_is_missing() -> None:
    only_august = RateBook([_row("ecb_mro", date(2022, 8, 1), "9.50")])
    assert only_august.value("ecb_mro", date(2022, 8, 1)) == Missing("ecb_mro", "2022-H2")


def test_as_known_at() -> None:
    t1 = datetime(2026, 11, 30, 9, tzinfo=UTC)
    t2 = datetime(2026, 12, 15, 9, tzinfo=UTC)
    first = _row("legal_rate_other", date(2026, 7, 1), "9.10", recorded_at=t1)
    fixed = _row("legal_rate_other", date(2026, 7, 1), "9.20", 2, t2, first.id)
    b = RateBook([fixed, first])  # order does not matter
    day = date(2026, 9, 1)
    assert b.value("legal_rate_other", day, t1 - timedelta(microseconds=1)) == Missing(
        "legal_rate_other", "2026-H2"
    )
    assert b.value("legal_rate_other", day, t1) == _rate(first)
    assert b.value("legal_rate_other", day, t2 - timedelta(microseconds=1)) == _rate(first)
    assert b.value("legal_rate_other", day, t2) == _rate(fixed)
    assert b.value("legal_rate_other", day) == _rate(fixed)


def _rate(r: RateRow) -> Rate:
    return Rate(
        r.index, semester_of(r.valid_from), r.micro, r.id, r.revision, r.valid_from, r.valid_to
    )


def test_rows_without_a_recording_time_are_known_from_the_start(book: RateBook) -> None:
    assert isinstance(
        book.value("legal_rate_other", date(2020, 1, 1), datetime(1990, 1, 1, tzinfo=UTC)), Rate
    )


def test_an_unknown_index_is_refused(book: RateBook) -> None:
    with pytest.raises(RateBookError, match="unknown index"):
        book.value("euribor_3m", date(2026, 1, 1))


@pytest.mark.parametrize(
    ("rows", "message"),
    [
        (
            lambda: [
                _row("legal_rate_other", date(2015, 1, 1), "1.00"),
                replace(_row("legal_rate_other", date(2015, 1, 1), "1.00"), id=uuid.uuid4()),
            ],
            "overlap",
        ),
        (
            lambda: [
                RateRow(
                    _row_id("legal_rate_other", date(2015, 2, 1)),
                    "legal_rate_other",
                    date(2015, 2, 1),
                    date(2015, 8, 1),
                    1,
                    1,
                    None,
                    None,
                )
            ],
            "semester",
        ),
        (
            lambda: [
                RateRow(
                    _row_id("ecb_mro", date(2015, 1, 1)),
                    "ecb_mro",
                    date(2015, 1, 1),
                    date(2015, 7, 1),
                    1,
                    1,
                    None,
                    None,
                )
            ],
            "one day",
        ),
        (lambda: [_row("euribor_3m", date(2015, 1, 1), "1.00")], "unknown index"),
        (
            lambda: [
                _row("legal_rate_other", date(2015, 1, 1), "1.00"),
                _row(
                    "legal_rate_other",
                    date(2015, 7, 1),
                    "1.10",
                    2,
                    None,
                    _row_id("legal_rate_other", date(2015, 1, 1)),
                ),
            ],
            "period",
        ),
        (
            lambda: [
                _row("legal_rate_other", date(2015, 1, 1), "1.00"),
                _row(
                    "legal_rate_other",
                    date(2015, 1, 1),
                    "1.10",
                    3,
                    None,
                    _row_id("legal_rate_other", date(2015, 1, 1)),
                ),
            ],
            "revision",
        ),
        (
            lambda: [
                _row("legal_rate_other", date(2015, 1, 1), "1.00"),
                _row(
                    "legal_rate_other",
                    date(2015, 1, 1),
                    "1.10",
                    2,
                    None,
                    _row_id("legal_rate_other", date(2015, 1, 1)),
                ),
                RateRow(
                    uuid.uuid4(),
                    "legal_rate_other",
                    date(2015, 1, 1),
                    date(2015, 7, 1),
                    2,
                    1,
                    _row_id("legal_rate_other", date(2015, 1, 1)),
                    None,
                ),
            ],
            "superseded twice",
        ),
        (
            lambda: [_row("legal_rate_other", date(2015, 1, 1), "1.10", 2, None, uuid.uuid4())],
            "supersedes no row",
        ),
        (lambda: [_row("legal_rate_other", date(2015, 1, 1), "1.10", 2)], "revision"),
        (
            # 10: same period, another index (review CDU-3)
            lambda: [
                _row("legal_rate_other", date(2015, 1, 1), "1.00"),
                _row(
                    "legal_rate_consumer_creditor",
                    date(2015, 1, 1),
                    "1.10",
                    2,
                    None,
                    _row_id("legal_rate_other", date(2015, 1, 1)),
                ),
            ],
            "index and period: legal_rate_consumer_creditor 2015-01-01 r2 supersedes legal_rate_other",
        ),
    ],
)
def test_the_book_refuses_inconsistent_rows(rows: Any, message: str) -> None:
    with pytest.raises(RateBookError, match=message):
        RateBook(rows())


# -- the missing-rate alert (design §6.5) ---------------------------------------------------------


def test_missing_semesters_on_the_real_tables(book: RateBook) -> None:
    """2027-H1: the arrêté is loaded, the ECB's 1 January notice is not — the ECB rate alone is
    announced, from 1 December, P0 from 1 January; 2027-H2, for every index, from 1 June."""
    every = sorted(INDICES)
    assert missing_semesters(book, date(2026, 11, 30)) == []
    assert missing_semesters(book, date(2026, 6, 1)) == []  # 2026-H2 is loaded
    assert missing_semesters(book, date(2026, 5, 31)) == []
    ecb = MissingSemester("ecb_mro", "2027-H1", date(2027, 1, 1), p0=False)
    assert missing_semesters(book, date(2026, 12, 1)) == [ecb]
    assert missing_semesters(book, date(2026, 12, 31)) == [ecb]
    ecb_p0 = replace(ecb, p0=True)
    assert missing_semesters(book, date(2027, 1, 1)) == [ecb_p0]
    assert missing_semesters(book, date(2027, 5, 31)) == [ecb_p0]
    assert missing_semesters(book, date(2027, 6, 1)) == [
        ecb_p0,
        *(MissingSemester(i, "2027-H2", date(2027, 7, 1), p0=False) for i in every),
    ]
    assert missing_semesters(book, date(2027, 7, 1)) == [
        MissingSemester(i, "2027-H2", date(2027, 7, 1), p0=True) for i in every
    ]
    # the ECB index starts in 2019: in 2018-H2 its own semester is missing, and from 1 December only
    assert missing_semesters(book, date(2018, 12, 1)) == [
        MissingSemester("ecb_mro", "2018-H2", date(2018, 7, 1), p0=True)
    ]


def test_missing_semesters_while_no_index_has_the_next_semester(book: RateBook) -> None:
    """The tables as they stood before the arrêté of 17 December 2026 was loaded: every index is
    announced from 1 December, P0 from 1 January, and still from 1 June with the next one."""
    before = RateBook(r for r in book.rows if r.valid_from < date(2027, 1, 1))
    every = sorted(INDICES)
    for day in (date(2026, 12, 1), date(2026, 12, 31)):
        assert missing_semesters(before, day) == [
            MissingSemester(i, "2027-H1", date(2027, 1, 1), p0=False) for i in every
        ]
    assert missing_semesters(before, date(2027, 1, 1)) == [
        MissingSemester(i, "2027-H1", date(2027, 1, 1), p0=True) for i in every
    ]
    assert missing_semesters(before, date(2027, 6, 1)) == [
        MissingSemester(i, "2027-H1", date(2027, 1, 1), p0=True) for i in every
    ] + [MissingSemester(i, "2027-H2", date(2027, 7, 1), p0=False) for i in every]


# -- the loader -----------------------------------------------------------------------------------

GOOD_LEGAL = """schema: rate-table/1
table: legal_rate
entries:
  - index: legal_rate_consumer_creditor
    valid_from: 2015-01-01
    rate_percent: "4.06"
    source: &s
      title: "Arrêté du 23 décembre 2014 relatif à la fixation du taux de l'intérêt légal"
      url: "https://librejustice.fr/norm/fr/arrete-du-23-decembre-2014-relatif-a-la-fixation-du-taux-de-l-interet-legal"
      article: "1"
      reference: null
      published_on: null
      quote: |-
        Pour le premier semestre 2015, le taux de l'intérêt légal est fixé :
        1° Pour les créances des personnes physiques n'agissant pas pour des besoins professionnels : à 4,06 % ;
        2° Pour tous les autres cas : à 0,93 %.
    read_on: 2026-11-29
  - index: legal_rate_other
    valid_from: 2015-01-01
    rate_percent: "0.93"
    source: *s
    read_on: 2026-11-29
"""

GOOD_ECB = """schema: rate-table/1
table: ecb_mro
entries:
  - index: ecb_mro
    valid_from: 2022-08-01
    rate_percent: "0.50"
    source:
      title: "Interest rate applied by the European Central Bank to its main refinancing operations: 0,00 % on 1 August 2022 — Euro exchange rates"
      url: "https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C2022/295/04"
      article: null
      reference: "OJ C 295/4 of 2022-08-02 (2022/C 295/04)"
      published_on: 2022-08-02
      quote: |-
        Interest rate applied by the European Central Bank to its main refinancing operations (1): 0,00 % on 1 August 2022
        (1) Rate applied to the most recent operation carried out before the indicated day.
    corrigendum:
      title: "Corrigendum to Interest rate applied by the European Central Bank to its main refinancing operations: — 0,00 % on 1 August 2022 — Euro exchange rates (2022/C 295/04)"
      url: "https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C2022/325/05"
      reference: "OJ C 325/6 of 2022-08-29 (2022/C 325/05)"
      published_on: 2022-08-29
      quote: "(Official Journal of the European Union C 295 of 2 August 2022) (2022/C 325/05) In the title: for ‘0,00 % on 1 August 2022’, read ‘0,50 % on 1 August 2022’."
    read_on: 2026-11-29
"""


def test_the_minimal_files_load() -> None:
    legal = rate_tables.parse_text(GOOD_LEGAL, "legal_rate.yaml")
    assert [(e.index, e.micro) for e in legal] == [
        ("legal_rate_consumer_creditor", 4_060_000),
        ("legal_rate_other", 930_000),
    ]
    (ecb,) = rate_tables.parse_text(GOOD_ECB, "ecb_mro.yaml")
    assert (ecb.micro, ecb.valid_to) == (500_000, date(2022, 8, 2))


def _refused(text: str, name: str, *needles: str) -> None:
    with pytest.raises(rate_tables.RateTableError) as err:
        rate_tables.parse_text(text, name)
    for n in needles:
        assert n in str(err.value), (n, str(err.value))


def _reasons(text: str, name: str) -> list[str]:
    """Every reason of a refusal, whole, without the file and the entry it names."""
    with pytest.raises(rate_tables.RateTableError) as err:
        rate_tables.parse_text(text, name)
    return [re.sub(r"^.*? r\d\)\.", "", line) for line in str(err.value).splitlines()]


@pytest.mark.parametrize(
    ("old", "new", "needle"),
    [
        ('rate_percent: "4.06"', "rate_percent: 4.06", "float"),
        ('rate_percent: "4.06"', "rate_percent: 4", "quoted"),
        ('rate_percent: "4.06"', "rate_percent: 4,06", "quoted"),
        ('rate_percent: "4.06"', "rate_percent: '4,06'", "rate_percent"),
        ('rate_percent: "4.06"', 'rate_percent: "4.0612345"', "rate_percent"),
        (
            "    read_on: 2026-11-29\n  - index: legal_rate_other",
            "    read_on: 2026-11-29\n    note: 1.5\n  - index: legal_rate_other",
            "float",
        ),
        ('      article: "1"\n', '      article: "1"\n      page: 3\n', "page"),
        ("      reference: null\n", "", "reference"),
        ("      published_on: null\n", "", "published_on"),
        (
            '      title: "Arrêté du 23 décembre 2014 relatif à la fixation du taux de l\'intérêt légal"\n',
            "",
            "title",
        ),
        (
            '    valid_from: 2015-01-01\n    rate_percent: "4.06"',
            '    rate_percent: "4.06"',
            "valid_from",
        ),
        ('rate_percent: "4.06"', 'rate_percent: "4.07"', "4,07"),
        (
            '    valid_from: 2015-01-01\n    rate_percent: "4.06"',
            '    valid_from: 2015-07-01\n    rate_percent: "4.06"',
            "semestre",
        ),
        (
            '    valid_from: 2015-01-01\n    rate_percent: "4.06"',
            '    valid_from: 2015-02-01\n    rate_percent: "4.06"',
            "semester",
        ),
        (
            "index: legal_rate_consumer_creditor",
            "index: ecb_mro",
            "ecb_mro is not an index of legal_rate.yaml",
        ),
        (
            '"https://librejustice.fr/norm/fr/arrete',
            '"http://librejustice.fr/norm/fr/arrete',
            "url",
        ),
        (
            '"https://librejustice.fr/norm/fr/arrete',
            '"https://example.org/norm/fr/arrete',
            "source.url: a legal rate is read on https://librejustice.fr/norm/, not https://example.org/norm/fr/arrete",
        ),
        (
            '"https://librejustice.fr/norm/fr/arrete',
            '"https://librejustice.fr/decision/fr/arrete',
            "source.url: a legal rate is read on https://librejustice.fr/norm/, not https://librejustice.fr/decision/fr/arrete",
        ),
        # 5: the source is read after its publication
        (
            "      published_on: null\n",
            "      published_on: 2026-12-01\n",
            "read_on: before the source's publication",
        ),
        # 7: a legal rate is corrected by a revision, never by a corrigendum
        (
            "    read_on: 2026-11-29\n  - index: legal_rate_other",
            "    corrigendum:\n"
            '      title: "Rectificatif"\n'
            '      url: "https://librejustice.fr/norm/fr/rectificatif"\n'
            '      reference: "JORF"\n'
            "      published_on: 2015-01-05\n"
            '      quote: "Rectificatif"\n'
            "    read_on: 2026-11-29\n  - index: legal_rate_other",
            "corrigendum: none for a legal rate (a correction is a revision)",
        ),
        (
            "    read_on: 2026-11-29\n  - index: legal_rate_other",
            "    revision: 2\n    read_on: 2026-11-29\n  - index: legal_rate_other",
            "reason",
        ),
        (
            "    read_on: 2026-11-29\n  - index: legal_rate_other",
            '    reason: "Correction"\n    read_on: 2026-11-29\n  - index: legal_rate_other',
            "reason",
        ),
        ("index: legal_rate_other", "index: legal_rate_consumer_creditor", "twice"),
    ],
)
def test_the_loader_refuses(old: str, new: str, needle: str) -> None:
    assert old in GOOD_LEGAL
    _refused(GOOD_LEGAL.replace(old, new, 1), "legal_rate.yaml", needle)


def test_a_legal_semester_needs_both_rates_from_one_arrete() -> None:
    one = GOOD_LEGAL.split("  - index: legal_rate_other", maxsplit=1)[0]
    _refused(one, "legal_rate.yaml", "2015-H1 has no legal_rate_other (one arrêté sets both)")
    # 2: both rates present, but each quoting its own text
    other_source = GOOD_LEGAL.split("    source: &s\n", maxsplit=1)[1].split(
        "    read_on:", maxsplit=1
    )[0]
    two = GOOD_LEGAL.replace(
        "    source: *s\n",
        "    source:\n"
        + other_source.replace("du 23 décembre 2014", "du 24 décembre 2014").replace(
            "du-23-decembre-2014", "du-24-decembre-2014"
        ),
        1,
    )
    assert "*s" not in two
    _refused(
        two,
        "legal_rate.yaml",
        "2015-H1: both rates come from one arrêté, so from the same source (title, url differ)",
    )
    # one arrêté, cited in two ways
    cited = GOOD_LEGAL.replace(
        "    source: *s\n",
        "    source:\n" + other_source.replace('article: "1"', "article: null"),
        1,
    )
    _refused(cited, "legal_rate.yaml", "so from the same source (article differ)")


#: How a title and a reference are written, as a refusal shows it.
TITLE_FORM = "« Arrêté du 17 décembre 2026 relatif à la fixation du taux de l'intérêt légal »"
JORF_FORM = "« JORF n°0300 du 24 décembre 2026, NOR ECOT2635111A » (the NOR may be left out)"
OJ_FORM = "« OJ C 295/4 of 2022-08-02 (2022/C 295/04) » or « OJ C, C/2026/3581 of 2026-07-02 (ELI http://data.europa.eu/eli/C/2026/3581/oj) »"
#: A legal entry's source with a JORF issue (GOOD_LEGAL cites none); issue and NOR are synthetic.
JORF = "      reference: null\n      published_on: null\n"
JORF_READ = (
    '      reference: "JORF n°0001 du 27 décembre 2014, NOR XXXX0000000X"\n'
    "      published_on: 2014-12-27\n"
)


def _with(text: str, *edits: tuple[str, str]) -> str:
    for old, new in edits:
        assert old in text, old
        text = text.replace(old, new, 1)
    return text


@pytest.mark.parametrize(
    ("edits", "needle"),
    [
        # the right article 1 quoted, but the page of another semester's arrêté
        (
            [("arrete-du-23-decembre-2014-", "arrete-du-24-juin-2015-")],
            "source.url: not the page of its title's arrêté (https://librejustice.fr/norm/fr/"
            "arrete-du-23-decembre-2014-relatif-a-la-fixation-du-taux-de-l-interet-legal)",
        ),
        # title and page of the next arrêté, then of the one a year too early
        (
            [
                ("arrete-du-23-decembre-2014-", "arrete-du-24-juin-2015-"),
                ("Arrêté du 23 décembre 2014", "Arrêté du 24 juin 2015"),
            ],
            "source.title: the arrêté of 2015-06-24 is not from the semester before 2015-H1",
        ),
        (
            [
                ("arrete-du-23-decembre-2014-", "arrete-du-23-decembre-2013-"),
                ("Arrêté du 23 décembre 2014", "Arrêté du 23 décembre 2013"),
            ],
            "source.title: the arrêté of 2013-12-23 is not from the semester before 2015-H1",
        ),
        (
            [("relatif à la fixation du taux de l'intérêt légal", "relatif au taux")],
            "source.title: not written like " + TITLE_FORM,
        ),
        (
            [
                ("du-taux-de-l-interet-legal", "du-taux-de-l-interet-legal-extrait"),
                ("du taux de l'intérêt légal", "du taux de l'intérêt légal (extrait)"),
            ],
            "source.title: not written like " + TITLE_FORM,
        ),
        (
            [("Arrêté du 23 décembre 2014", "Arrêté du 31 novembre 2014")],
            "source.title: « 31 novembre 2014 » is not a day",
        ),
        # the JORF issue's day is the publication's
        (
            [(JORF, JORF_READ.replace("2014-12-27", "2014-12-28"))],
            "source.published_on: 2014-12-28 is not the day of its reference (2014-12-27)",
        ),
        (
            [(JORF, JORF_READ.replace("published_on: 2014-12-27", "published_on: null"))],
            "source.published_on: None is not the day of its reference (2014-12-27)",
        ),
        (
            [("published_on: null", "published_on: 2014-12-27")],
            "source.reference: a publication date comes with its JORF issue",
        ),
        (
            [(JORF, JORF_READ.replace("JORF n°0001 du 27", "Journal officiel du 27"))],
            "source.reference: not written like " + JORF_FORM,
        ),
    ],
)
def test_the_loader_refuses_a_source_that_is_not_the_quoted_arrete(
    edits: list[tuple[str, str]], needle: str
) -> None:
    """DL-2 (plan §5 item 4): an entry's title, URL and JORF reference belong to one arrêté, the
    one of the semester before."""
    _refused(_with(GOOD_LEGAL, *edits), "legal_rate.yaml", needle)


@pytest.mark.parametrize(
    "reference",
    [
        "JORF n°0001 du 27 décembre 2014, NOR XXXX0000000",  # no final letter
        "JORF n°0001 du 27 décembre 2014, NOR XXXX000000X",  # six digits
        "JORF n°0001 du 27 décembre 2014, NOR XXXX00000000X",  # eight digits
        "JORF n°0001 du 27 décembre 2014, NOR XXX0000000X",  # three letters
        "JORF n°0001 du 27 décembre 2014, NOR xxxx0000000x",
        "JORF n°0001 du 27 décembre 2014, NOR XXXX0000000X.",
        "JORF n°0001 du 27 décembre 2014, XXXX0000000X",
        "JORF n°0001 du 27 décembre 2014,",
        "JORF n°0001 du 27 décembre 2014 texte n° 12",
        "JORF n°1 du 27 décembre 2014, NOR XXXX0000000X",
        "JORF n°0001 du 2014-12-27, NOR XXXX0000000X",
    ],
)
def test_a_jorf_reference_is_an_issue_its_day_and_a_whole_nor(reference: str) -> None:
    read = JORF_READ.replace("JORF n°0001 du 27 décembre 2014, NOR XXXX0000000X", reference)
    _refused(
        _with(GOOD_LEGAL, (JORF, read)),
        "legal_rate.yaml",
        "source.reference: not written like " + JORF_FORM,
    )


def test_a_legal_text_of_no_day_is_refused_for_its_day() -> None:
    """The reason is the day, not the form, which is right."""
    read = JORF_READ.replace("du 27 décembre 2014", "du 32 décembre 2014")
    bad = _with(GOOD_LEGAL, (JORF, read), ("du 23 décembre 2014", "du 31 novembre 2014"))
    assert _reasons(bad, "legal_rate.yaml") == 2 * [  # one source, read by both entries
        "source.title: « 31 novembre 2014 » is not a day",
        "source.reference: « 32 décembre 2014 » is not a day",
    ]


@pytest.mark.parametrize("written", ["23/12/2014", "23 decembre 2014"])
def test_a_right_page_is_not_blamed_for_its_title(written: str) -> None:
    """A title written another way gives no page to compare: the title is refused, not the URL."""
    bad = _with(GOOD_LEGAL, ("Arrêté du 23 décembre 2014", f"Arrêté du {written}"))
    assert _reasons(bad, "legal_rate.yaml") == 2 * [f"source.title: not written like {TITLE_FORM}"]


def test_a_legal_page_of_another_form_or_site_is_told_the_expected_one() -> None:
    page = (
        "https://librejustice.fr/norm/fr/"
        "arrete-du-23-decembre-2014-relatif-a-la-fixation-du-taux-de-l-interet-legal"
    )
    not_the_page = f"source.url: not the page of its title's arrêté ({page})"
    for url in (page + "/", page + "?date=2015-01-01", page.replace("/fr/", "/en/")):
        bad = _with(GOOD_LEGAL, (page, url))
        assert _reasons(bad, "legal_rate.yaml") == 2 * [not_the_page]
    for url in (
        page.replace("://", "://www."),
        "https://librejustice.fr/notice/fr/jorf:JORFCONT000000000000",
    ):
        site = f"source.url: a legal rate is read on https://librejustice.fr/norm/, not {url}"
        bad = _with(GOOD_LEGAL, (page, url))
        assert _reasons(bad, "legal_rate.yaml") == 2 * [site, not_the_page]


def test_a_legal_source_with_its_jorf_issue_loads() -> None:
    (entry, _) = rate_tables.parse_text(_with(GOOD_LEGAL, (JORF, JORF_READ)), "legal_rate.yaml")
    assert entry.source.published_on == date(2014, 12, 27)
    without_nor = _with(GOOD_LEGAL, (JORF, JORF_READ.replace(", NOR XXXX0000000X", "")))
    assert len(rate_tables.parse_text(without_nor, "legal_rate.yaml")) == 2
    first = _with(GOOD_LEGAL, (JORF, JORF_READ.replace("27 décembre", "1er décembre")))
    first = first.replace("published_on: 2014-12-27", "published_on: 2014-12-01")
    assert len(rate_tables.parse_text(first, "legal_rate.yaml")) == 2


def test_a_revision_follows_the_previous_one() -> None:
    """4: a revision 3 with no revision 2 is a hole in the chain."""
    third = (
        GOOD_LEGAL
        + """  - index: legal_rate_other
    valid_from: 2015-01-01
    revision: 3
    rate_percent: "0.93"
    source: *s
    reason: "Correction"
    read_on: 2026-11-29
"""
    )
    _refused(third, "legal_rate.yaml", "revision: revision 3 follows revision 2")
    second = third.replace("revision: 3", "revision: 2")
    assert [e.revision for e in rate_tables.parse_text(second, "legal_rate.yaml")] == [1, 1, 2]


def test_a_file_declares_its_own_table() -> None:
    """8: legal_rate.yaml read as ecb_mro.yaml."""
    _refused(GOOD_LEGAL, "ecb_mro.yaml", "ecb_mro.yaml: declares table legal_rate")
    _refused("# nothing yet\n", "ecb_mro.yaml", "ecb_mro.yaml: empty")


@pytest.mark.parametrize(
    ("old", "new", "needle"),
    [
        (
            'rate_percent: "0.50"',
            'rate_percent: "0.00"',
            "corrigendum",
        ),  # the misprint, not the correction
        ("read ‘0,50 % on 1 August 2022’", "read ‘0,75 % on 1 August 2022’", "0,75"),
        ("valid_from: 2022-08-01", "valid_from: 2022-09-01", "1 September 2022"),
        ("valid_from: 2022-08-01", "valid_from: 2022-08-02", "first day"),
        ("      published_on: 2022-08-29\n", "", "published_on"),
        ("    read_on: 2026-11-29", "    read_on: 2022-08-28", "read_on"),
        (
            "index: ecb_mro",
            "index: legal_rate_other",
            "legal_rate_other is not an index of ecb_mro.yaml",
        ),
        # 1: the notice's title prints the value its quote prints
        (
            'main refinancing operations: 0,00 % on 1 August 2022 — Euro exchange rates"',
            'main refinancing operations: 0,10 % on 1 August 2022 — Euro exchange rates"',
            "source.title: it must print « 0,00 % on 1 August 2022 »",
        ),
        # 6: an OJ notice's publication date is known
        (
            "      published_on: 2022-08-02\n",
            "      published_on: null\n",
            "source.published_on: an OJ notice's publication date is known",
        ),
        (
            '"https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C2022/295/04"',
            '"https://example.org/x"',
            "source.url: an ECB value is read on https://eur-lex.europa.eu/, not https://example.org/x",
        ),
    ],
)
def test_the_loader_refuses_ecb(old: str, new: str, needle: str) -> None:
    assert old in GOOD_ECB
    _refused(GOOD_ECB.replace(old, new, 1), "ecb_mro.yaml", needle)


#: The Official Journal's form since October 2023: one act per number, no issue.
NEW_ECB = """schema: rate-table/1
table: ecb_mro
entries:
  - index: ecb_mro
    valid_from: 2026-07-01
    rate_percent: "2.40"
    source:
      title: "Interest rate applied by the European Central Bank to its main refinancing operations: 2,40 % on 1 July 2026 — Euro exchange rates"
      url: "https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C/2026/03581"
      article: null
      reference: "OJ C, C/2026/3581 of 2026-07-02 (ELI http://data.europa.eu/eli/C/2026/3581/oj)"
      published_on: 2026-07-02
      quote: "Interest rate applied by the European Central Bank to its main refinancing operations (1): 2,40 % on 1 July 2026"
    read_on: 2026-11-29
"""


@pytest.mark.parametrize(
    ("text", "edits", "needle"),
    [
        (
            GOOD_ECB,
            [("CELEX:C2022/295/04", "CELEX:C2022/295/05")],
            "source.url: not the page of the act its reference names (https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C2022/295/04)",
        ),
        (
            GOOD_ECB,
            [('reference: "OJ C 295/4 of 2022-08-02', 'reference: "OJ C 295/4 of 2022-08-03')],
            "source.published_on: 2022-08-02 is not the day of its reference (2022-08-03)",
        ),
        (
            GOOD_ECB,
            [("OJ C 295/4 of", "OJ C 296/4 of")],
            "source.reference: « OJ C 296 of 2022-08-02 » and « 2022/C 295/04 » are not one act",
        ),
        (
            GOOD_ECB,
            [('(2022/C 295/04)"\n      published', '(2021/C 295/04)"\n      published')],
            "source.reference: « OJ C 295 of 2022-08-02 » and « 2021/C 295/04 » are not one act",
        ),
        (
            GOOD_ECB,
            [('reference: "OJ C 295/4', 'reference: "Official Journal C 295/4')],
            "source.reference: not written like " + OJ_FORM,
        ),
        (
            GOOD_ECB,
            [
                (
                    '      reference: "OJ C 295/4 of 2022-08-02 (2022/C 295/04)"\n',
                    "      reference: null\n",
                )
            ],
            "source.reference: not written like " + OJ_FORM,
        ),
        (
            GOOD_ECB,
            [("CELEX:C2022/325/05", "CELEX:C2022/325/06")],
            "corrigendum.url: not the page of the act its reference names (https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C2022/325/05)",
        ),
        (
            GOOD_ECB,
            [("published_on: 2022-08-29", "published_on: 2022-08-30")],
            "corrigendum.published_on: 2022-08-30 is not the day of its reference (2022-08-29)",
        ),
        (
            NEW_ECB,
            [("CELEX:C/2026/03581", "CELEX:C/2026/03851")],
            "source.url: not the page of the act its reference names (https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:C/2026/03581)",
        ),
        (
            NEW_ECB,
            [("published_on: 2026-07-02", "published_on: 2026-07-03")],
            "source.published_on: 2026-07-03 is not the day of its reference (2026-07-02)",
        ),
        (
            NEW_ECB,
            [("eli/C/2026/3581/oj", "eli/C/2026/3582/oj")],
            "source.reference: « C/2026/3581 » and its ELI « C/2026/3582 » are not one act",
        ),
        (
            NEW_ECB,
            [("eli/C/2026/3581/oj", "eli/C/2025/3581/oj")],
            "source.reference: « C/2026/3581 » and its ELI « C/2025/3581 » are not one act",
        ),
        # nothing after either form
        (
            NEW_ECB,
            [('/3581/oj)"', '/3581/oj), p. 1"')],
            "source.reference: not written like " + OJ_FORM,
        ),
        (
            GOOD_ECB,
            [('(2022/C 295/04)"\n      published', '(2022/C 295/04), p. 4"\n      published')],
            "source.reference: not written like " + OJ_FORM,
        ),
    ],
)
def test_the_loader_refuses_an_ecb_source_that_is_not_the_act_it_names(
    text: str, edits: list[tuple[str, str]], needle: str
) -> None:
    """DL-2 (plan §5 item 4): the CELEX number of each URL names the act of its OJ reference, whose
    day is the publication's — the notice's and the corrigendum's, both forms of the Journal."""
    _refused(_with(text, *edits), "ecb_mro.yaml", needle)


@pytest.mark.parametrize(
    ("text", "where", "celex"),
    [
        (GOOD_ECB, "source", "CELEX:C2022/295/04"),
        (GOOD_ECB, "corrigendum", "CELEX:C2022/325/05"),
        (NEW_ECB, "source", "CELEX:C/2026/03581"),
    ],
    ids=["issue", "corrigendum", "act"],
)
def test_another_page_of_the_right_act_is_refused_with_the_expected_one(
    text: str, where: str, celex: str
) -> None:
    """One page per act: its English HTML page by CELEX number, the one the quote is read on. The
    act's other pages (EUR-Lex's ordinary one, another language, the OJ or ELI address) are refused
    with the page expected; the reason never says the URL names another act."""
    page = f"https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri={celex}"
    for url in (
        page.replace("/TXT/HTML/", "/TXT/"),
        page.replace("/EN/", "/FR/"),
        page + "&from=EN",
        page.replace(":C", "%3AC"),
        "https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=OJ:C_202603581",
        "https://eur-lex.europa.eu/eli/C/2026/3581/oj/eng",
    ):
        assert _reasons(_with(text, (page, url)), "ecb_mro.yaml") == [
            f"{where}.url: not the page of the act its reference names ({page})"
        ]


OJ_BY_ISSUE = "OJ C 295/4 of 2022-08-02 (2022/C 295/04)"
OJ_BY_ACT = "OJ C, C/2026/3581 of 2026-07-02 (ELI http://data.europa.eu/eli/C/2026/3581/oj)"


@pytest.mark.parametrize(
    ("text", "cited", "reference"),
    [
        (GOOD_ECB, OJ_BY_ISSUE, "OJ C 295 of 2022-08-02 (2022/C 295/04)"),
        (GOOD_ECB, OJ_BY_ISSUE, "OJ C 295/4 of 2 August 2022 (2022/C 295/04)"),
        (GOOD_ECB, OJ_BY_ISSUE, "OJ C 0295/4 of 2022-08-02 (2022/C 295/04)"),
        (GOOD_ECB, OJ_BY_ISSUE, "OJ C 295/4 of 2022-08-02 (2022/C 0295/04)"),
        (
            NEW_ECB,
            OJ_BY_ACT,
            "OJ C, C/2026/3581, 2.7.2026, ELI: http://data.europa.eu/eli/C/2026/3581/oj",
        ),
        (NEW_ECB, OJ_BY_ACT, OJ_BY_ACT.replace("2026-07-02", "2 July 2026")),
        (NEW_ECB, OJ_BY_ACT, OJ_BY_ACT.replace("ELI", "ELI:")),
        (NEW_ECB, OJ_BY_ACT, OJ_BY_ACT.replace("C, C/2026/", "C, C/2026/0")),
        (NEW_ECB, OJ_BY_ACT, OJ_BY_ACT.replace("eli/C/2026/", "eli/C/2026/0")),
        (NEW_ECB, OJ_BY_ACT, "OJ C, C/2026/3581 of 2026-07-02"),
    ],
)
def test_the_right_act_cited_another_way_is_told_the_form(
    text: str, cited: str, reference: str
) -> None:
    assert _reasons(_with(text, (cited, reference)), "ecb_mro.yaml") == [
        f"source.reference: not written like {OJ_FORM}"
    ]


def test_the_forms_a_refusal_shows_are_those_of_committed_entries() -> None:
    entries = rate_tables.load_entries(TABLES)
    assert TITLE_FORM.strip("« »") in {e.source.title for e in entries}
    references = {e.source.reference for e in entries}
    for form in (JORF_FORM.split(" (", maxsplit=1)[0], *OJ_FORM.split(" or ")):
        assert form.strip("« »") in references, form


@pytest.mark.parametrize(
    ("text", "on", "where"),
    [
        (GOOD_ECB, "OJ C 295/4 of 2022-08-02", "source"),
        (GOOD_ECB, "OJ C 325/6 of 2022-08-29", "corrigendum"),
        (NEW_ECB, "OJ C, C/2026/3581 of 2026-07-02", "source"),
    ],
    ids=["issue", "corrigendum", "act"],
)
@pytest.mark.parametrize("day", ["02-30", "07-44", "13-01", "00-10"])
def test_an_oj_reference_of_no_day_is_refused_with_the_entrys_other_errors(
    text: str, on: str, where: str, day: str
) -> None:
    """A day the calendar does not have is reported on its field like any other mistake (its legal
    twin: « du 32 décembre »), and hides none of the file's others."""
    bad = _with(text, (on, on[:-5] + day), ("read_on: 2026-11-29", "read_on: 2022-08-01"))
    index = "ecb_mro 2022-08-01 r1" if text == GOOD_ECB else "ecb_mro 2026-07-01 r1"
    _refused(
        bad,
        "ecb_mro.yaml",
        f"ecb_mro.yaml: entries[0] ({index}).{where}.reference: {on[-10:-5]}{day} is not a day",
        "read_on: before the source's publication",
    )


def test_an_ecb_notice_in_the_journals_present_form_loads() -> None:
    (entry,) = rate_tables.parse_text(NEW_ECB, "ecb_mro.yaml")
    assert entry.micro == 2_400_000


def test_an_ecb_value_without_corrigendum_is_the_printed_one() -> None:
    plain = GOOD_ECB.split("    corrigendum:", maxsplit=1)[0] + "    read_on: 2026-11-29\n"
    _refused(plain, "ecb_mro.yaml", "0,50")
    assert rate_tables.parse_text(plain.replace('"0.50"', '"0.00"'), "ecb_mro.yaml")[0].micro == 0


def test_a_quote_is_refused_with_the_words_it_must_print() -> None:
    """A quote pasted from a page may hold no-break spaces, which no eye sees: the reason gives the
    words and says that their spaces are plain ones."""
    wide = (" %", chr(0xA0) + "%")
    head = "Pour le premier semestre 2015, le taux de l'intérêt légal est fixé :"
    pasted = _with(GOOD_LEGAL, (head, head.replace(" :", chr(0xA0) + ":")))
    assert _reasons(pasted, "legal_rate.yaml") == 2 * [
        f"source.quote: it must print « {head} » once (the semester of 2015-01-01), with plain"
        " spaces; the semesters it sets: none"
    ]
    other = "Pour le second semestre 2015, le taux de l'intérêt légal est fixé :"
    assert _reasons(_with(GOOD_LEGAL, (head, other)), "legal_rate.yaml") == 2 * [
        f"source.quote: it must print « {head} » once (the semester of 2015-01-01), with plain"
        " spaces; the semesters it sets: second semestre 2015"
    ]
    pasted = _with(GOOD_LEGAL, ("4,06 %", "4,06" + wide[1]), ("0,93 %", "0,93" + wide[1]))
    assert _reasons(pasted, "legal_rate.yaml") == [
        "source.quote: no single « 1° Pour les créances des personnes physiques n'agissant pas pour"
        " des besoins professionnels : à X,XX % ; » in it, with plain spaces",
        "source.quote: no single « 2° Pour tous les autres cas : à X,XX %. » in it, with plain"
        " spaces",
    ]
    notice = "operations (1): 2,40 % on 1 July 2026"
    assert _reasons(_with(NEW_ECB, (notice, notice.replace(*wide))), "ecb_mro.yaml") == [
        "source.quote: no single « X,XX % on 1 <month> <year> » in it, with plain spaces"
    ]
    title = "operations: 2,40 % on 1 July 2026"
    assert _reasons(_with(NEW_ECB, (title, title.replace(*wide))), "ecb_mro.yaml") == [
        "source.title: it must print « 2,40 % on 1 July 2026 », with plain spaces"
    ]
    read = f"read {rate_tables.LQ}0,50 % on"
    words = f"{rate_tables.LQ}X,XX % on 1 <month> <year>{rate_tables.RQ}"
    assert _reasons(_with(GOOD_ECB, (read, read.replace(*wide))), "ecb_mro.yaml") == [
        f"corrigendum.quote: no single « for {words} » and « read {words} » in it, with plain spaces"
    ]


def test_errors_are_reported_together() -> None:
    bad = GOOD_LEGAL.replace('"4.06"', '"4.07"').replace('"0.93"', '"0.94"')
    _refused(bad, "legal_rate.yaml", "4,07", "0,94")


@pytest.mark.parametrize(
    ("text", "name", "edits", "needles"),
    [
        # a date YAML reads as one and the calendar does not have, named where it is written
        (
            GOOD_LEGAL,
            "legal_rate.yaml",
            [("valid_from: 2015-01-01", "valid_from: 2015-02-30"), ('"4.06"', "4.06")],
            ["entries[0].valid_from: '2015-02-30' is not a day (YYYY-MM-DD)", "a float ('4.06')"],
        ),
        (
            GOOD_ECB,
            "ecb_mro.yaml",
            [
                ("published_on: 2022-08-02", "published_on: 2022-08-32"),
                ("published_on: 2022-08-29", "published_on: 2022-02-29"),
                ("read_on: 2026-11-29", "read_on: 2026-13-01"),
            ],
            [
                "entries[0].source.published_on: '2022-08-32' is not a day",
                "entries[0].corrigendum.published_on: '2022-02-29' is not a day",
                "entries[0].read_on: '2026-13-01' is not a day",
            ],
        ),
        (
            GOOD_ECB,
            "ecb_mro.yaml",
            [("read_on: 2026-11-29", "read_on: 2026-11-29T10:00:00")],
            ["entries[0].read_on: '2026-11-29T10:00:00' is not a day"],
        ),
        # the last semester of the calendar has no next one
        (
            GOOD_LEGAL,
            "legal_rate.yaml",
            [("Arrêté du 23 décembre 2014", "Arrêté du 23 décembre 9999")],
            ["source.title: the arrêté of 9999-12-23 is not from the semester before 2015-H1"],
        ),
        # what PyYAML composes and cannot construct
        (
            GOOD_ECB,
            "ecb_mro.yaml",
            [("article: null", "article: !page 3")],
            ["ecb_mro.yaml: not readable as a rate table"],
        ),
        (
            GOOD_ECB,
            "ecb_mro.yaml",
            [("article: null", "article: 0b_")],
            ["ecb_mro.yaml: not readable as a rate table"],
        ),
        (
            GOOD_ECB,
            "ecb_mro.yaml",
            [("article: null", "article: !!bool peut-être")],
            ["ecb_mro.yaml: not readable as a rate table"],
        ),
        (
            GOOD_ECB,
            "ecb_mro.yaml",
            [("article: null", "!!timestamp article: null")],
            ["ecb_mro.yaml: not readable as a rate table"],
        ),
        (
            GOOD_ECB,
            "ecb_mro.yaml",
            [("article: null", "article: &a [*a]")],
            ["ecb_mro.yaml: not readable as a rate table"],
        ),
    ],
)
def test_a_file_yaml_cannot_build_is_refused_by_name(
    text: str, name: str, edits: list[tuple[str, str]], needles: list[str]
) -> None:
    _refused(_with(text, *edits), name, *needles)


def test_a_file_that_is_not_utf_8_is_refused_by_name(tmp_path: Path) -> None:
    path = tmp_path / "legal_rate.yaml"
    path.write_bytes(GOOD_LEGAL.encode("latin-1", "replace"))
    with pytest.raises(rate_tables.RateTableError, match=r"^legal_rate\.yaml: not UTF-8"):
        rate_tables.parse_file(path)


@pytest.mark.parametrize(
    ("text", "name"),
    [(GOOD_LEGAL, "legal_rate.yaml"), (GOOD_ECB, "ecb_mro.yaml"), (NEW_ECB, "ecb_mro.yaml")],
    ids=["legal", "issue", "act"],
)
def test_a_mistyped_digit_never_ends_in_a_traceback(text: str, name: str) -> None:
    """Every digit of a file, dropped, doubled or mistyped: refused by name (RateTableError), or
    loaded when it changes nothing the texts state; no other exception."""
    refused = 0
    for at in (m.start() for m in re.finditer(r"\d", text)):
        for typed in ("", text[at] * 2, "0", "9", "-"):
            try:
                rate_tables.parse_text(text[:at] + typed + text[at + 1 :], name)
            except rate_tables.RateTableError as err:
                refused += name in str(err)
    assert refused > 100


def test_the_command_names_the_file_and_the_entry(tmp_path: Path) -> None:
    """The command behind `make rates`: exit code 1 and the reasons, no traceback."""
    (tmp_path / "legal_rate.yaml").write_text(GOOD_LEGAL, encoding="utf-8")
    bad = _with(GOOD_ECB, ("of 2022-08-02", "of 2022-02-30"))
    (tmp_path / "ecb_mro.yaml").write_text(bad, encoding="utf-8")
    done = subprocess.run(
        [sys.executable, "-m", "collectoo_worker.rate_tables", "check"],
        env={**os.environ, "COLLECTOO_RATE_TABLES": str(tmp_path), "PYTHONIOENCODING": "utf-8"},
        capture_output=True,
        encoding="utf-8",
        check=False,
    )
    assert (done.returncode, done.stdout) == (1, "")
    assert done.stderr.splitlines() == [
        "ecb_mro.yaml: entries[0] (ecb_mro 2022-08-01 r1).source.reference: 2022-02-30 is not a day"
    ]


def test_the_committed_tables_load_and_match_the_raw_yaml() -> None:
    entries = rate_tables.load_entries(TABLES)
    raw = _raw("legal_rate.yaml") + _raw("ecb_mro.yaml")
    assert len(entries) == len(raw) == 80
    assert sorted((e.index, e.valid_from, e.micro, e.row_id) for e in entries) == sorted(
        (
            r["index"],
            r["valid_from"],
            _micro(r["rate_percent"]),
            _row_id(r["index"], r["valid_from"]),
        )
        for r in raw
    )


# -- the generated migration rows (`make rates`) --------------------------------------------------


def test_the_migrations_hold_exactly_the_yaml() -> None:
    assert rate_tables.check(MIGRATIONS, TABLES) == []


def _migration(tmp: Path, name: str, body: str) -> Path:
    p = tmp / name
    p.write_text(body, encoding="utf-8")
    return p


def test_the_generator_is_forward_only(tmp_path: Path) -> None:
    tables = tmp_path / "tables"
    tables.mkdir()
    (tables / "legal_rate.yaml").write_text(GOOD_LEGAL, encoding="utf-8")
    migrations = tmp_path / "migrations"
    migrations.mkdir()
    first = _migration(
        migrations, "20300101000000_a.sql", "begin;\n-- BEGIN make rates\n-- END make rates\nend;\n"
    )
    # entries in no migration: refused without a target
    problems = rate_tables.check(migrations, tables)
    assert problems and "make rates INTO=" in problems[0]
    with pytest.raises(rate_tables.RateTableError, match="INTO"):
        rate_tables.write(migrations, tables, into=None)
    # a migration named and not created yet, or created without its block
    absent = migrations / "20300102000000_new.sql"
    with pytest.raises(rate_tables.RateTableError) as err:
        rate_tables.write(migrations, tables, into=absent)
    block = "`-- BEGIN make rates` … `-- END make rates`"
    assert str(err.value) == f"{absent}: no such file: create it with an empty {block} block"
    _migration(migrations, absent.name, "begin;\nend;\n")
    with pytest.raises(rate_tables.RateTableError) as err:
        rate_tables.write(migrations, tables, into=absent)
    assert str(err.value) == f"{absent}: no single {block} block to write into"
    absent.unlink()
    rate_tables.write(migrations, tables, into=first)
    text = first.read_text(encoding="utf-8")
    assert text.startswith("begin;\n-- BEGIN make rates") and text.endswith(
        "-- END make rates\nend;\n"
    )
    assert "-- rate legal_rate_consumer_creditor 2015-01-01 r1" in text
    assert "4.06" in text and "l''intérêt légal" in text
    assert rate_tables.check(migrations, tables) == []
    # a second run changes nothing
    rate_tables.write(migrations, tables, into=None)
    assert first.read_text(encoding="utf-8") == text
    # a committed entry edited: its block changes (CI's diff fails), never a silent no-op
    (tables / "legal_rate.yaml").write_text(
        GOOD_LEGAL.replace("read_on: 2026-11-29", "read_on: 2026-11-30"), encoding="utf-8"
    )
    assert rate_tables.check(migrations, tables) != []
    # an entry removed from the YAML: refused
    (tables / "legal_rate.yaml").write_text(GOOD_LEGAL, encoding="utf-8")
    (tables / "ecb_mro.yaml").write_text(GOOD_ECB, encoding="utf-8")
    second = _migration(
        migrations, "20300102000000_b.sql", "-- BEGIN make rates\n-- END make rates\n"
    )
    rate_tables.write(migrations, tables, into=second)
    assert "-- rate ecb_mro 2022-08-01 r1" in second.read_text(encoding="utf-8")
    assert "ecb_mro" not in first.read_text(encoding="utf-8")
    (tables / "ecb_mro.yaml").unlink()
    assert any("no longer in the YAML" in p for p in rate_tables.check(migrations, tables))


def test_the_rendered_rows_are_valid_sql_literals() -> None:
    (e,) = [
        x for x in rate_tables.load_entries(TABLES) if x.key == ("ecb_mro", date(2022, 8, 1), 1)
    ]
    sql = rate_tables.render_block([e])
    assert f"'{e.row_id}'" in sql
    assert "‘0,50 % on 1 August 2022’" in sql
    assert re.search(r"'ecb_mro', 'observation', '2022-08-01', '2022-08-02', 1, 0\.50,", sql)


# -- static: the engine is pure -------------------------------------------------------------------

BANNED_CALLS = {("datetime", "now"), ("datetime", "utcnow"), ("date", "today"), ("time", "time")}
BANNED_IMPORTS = (
    "collectoo_worker.ai",
    "anthropic",
    "openai",
    "psycopg",
    "httpx",
    "os",
    "pathlib",
    "time",
    "random",
)


def test_the_engine_has_no_float_clock_io_or_llm() -> None:
    files = sorted(ENGINE.rglob("*.py"))
    assert files, "engine package missing"
    for path in files:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            where = f"{path.name}:{getattr(node, 'lineno', '?')}"
            assert not (isinstance(node, ast.Constant) and isinstance(node.value, float)), where
            assert not (isinstance(node, ast.Name) and node.id == "float"), where
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
                assert (node.value.id, node.attr) not in BANNED_CALLS, where
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                assert node.func.id not in {"open", "float", "input", "print"}, where
            if isinstance(node, ast.Import):
                for a in node.names:
                    assert not any(
                        a.name == b or a.name.startswith(b + ".") for b in BANNED_IMPORTS
                    ), where
            if isinstance(node, ast.ImportFrom) and node.module:
                assert not any(
                    node.module == b or node.module.startswith(b + ".") for b in BANNED_IMPORTS
                ), where


def test_the_static_test_catches_a_float(tmp_path: Path) -> None:
    """The scan above would fail on a float literal or a clock read (its own control)."""
    tree = ast.parse("x = 0.5\nfrom datetime import datetime\ny = datetime.now()\n")
    floats = [
        n for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, float)
    ]
    clocks = [
        n
        for n in ast.walk(tree)
        if isinstance(n, ast.Attribute)
        and isinstance(n.value, ast.Name)
        and (n.value.id, n.attr) in BANNED_CALLS
    ]
    assert floats and clocks
    assert rates.MICRO == 1_000_000
