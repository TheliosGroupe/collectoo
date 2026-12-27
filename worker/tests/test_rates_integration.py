# ruff: noqa: E501 - SQL fixtures read better unwrapped
"""M3a-1 (ROADMAP M3-01; plan docs/design/m3a-1-plan.md §3): the rate tables in the database.

* `public.rate_index` and `public.rate_value` equal worker/rate_tables/*.yaml, row for row (ids,
  values, sources, quotes);
* parity: the RateBook built from the database rows and the SQL twin `private.rate_at` agree on
  10,000 random (index, day, known at) — the three indices, days from 2013 to 2029 so Missing is
  drawn too, « as known at » before and after the rows were recorded — and again with a synthetic
  correction (a superseding row) inside a rolled-back transaction;
* the 10,000 SQL lookups read `rate_value` by its indexes only (ARCHITECTURE §4: no sequential
  scan whatever its statistics);
* `public.rate_semesters_missing` (the « Taux » banner and the alert) gives what the Python rule
  `missing_semesters` gives, on its edge days and 500 random ones."""

import random
import time
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import psycopg
import pytest
from integration_helpers import DB, one

from collectoo_worker import rate_tables
from collectoo_worker.engine.rates import (
    INDICES,
    Missing,
    MissingSemester,
    Rate,
    RateBook,
    missing_semesters,
    semester_of,
)

pytestmark = pytest.mark.integration
TABLES = Path(__file__).resolve().parents[1] / "rate_tables"
N = 10_000
LOOKUPS = """
select x.ord, r.semester, r.rate_value_id, r.rate_micro, r.revision
from unnest(%s::text[], %s::date[], %s::timestamptz[]) with ordinality x (idx, day, known_at, ord)
cross join lateral private.rate_at(x.idx, x.day, x.known_at) r
order by x.ord
"""


def test_rate_value_equals_the_yaml() -> None:
    with psycopg.connect(DB) as conn:
        rows = conn.execute(
            """select id, rate_index, periodicity, valid_from, valid_to, revision, rate_percent, rate_micro,
                      source_title, source_url, source_article, source_reference, source_published_on,
                      source_quote, corrigendum_title, corrigendum_url, corrigendum_reference,
                      corrigendum_published_on, corrigendum_quote, note, read_on, supersedes_id, reason
               from public.rate_value order by rate_index, valid_from, revision"""
        ).fetchall()
        index_rows = conn.execute(
            "select code, periodicity from public.rate_index order by code"
        ).fetchall()
    entries = sorted(rate_tables.load_entries(TABLES), key=lambda e: e.key)
    expected = [
        (
            e.row_id,
            e.index,
            INDICES[e.index],
            e.valid_from,
            e.valid_to,
            e.revision,
            Decimal(e.rate_percent),
            e.micro,
            e.source.title,
            e.source.url,
            e.source.article,
            e.source.reference,
            e.source.published_on,
            e.source.quote,
            e.corrigendum.title if e.corrigendum else None,
            e.corrigendum.url if e.corrigendum else None,
            e.corrigendum.reference if e.corrigendum else None,
            e.corrigendum.published_on if e.corrigendum else None,
            e.corrigendum.quote if e.corrigendum else None,
            e.note,
            e.read_on,
            e.supersedes_id,
            e.reason,
        )
        for e in entries
    ]
    assert len(rows) == 80
    assert rows == expected
    assert index_rows == sorted(INDICES.items())


def _draws(
    rng: random.Random, n: int, known: list[datetime | None]
) -> list[tuple[str, date, datetime | None]]:
    first, last = date(2013, 1, 1), date(2029, 12, 31)
    span = (last - first).days
    indices = sorted(INDICES)
    out = []
    for _ in range(n):
        out.append(
            (
                rng.choice(indices),
                first + timedelta(days=rng.randrange(span + 1)),
                rng.choice(known),
            )
        )
    return out


def _sql(
    conn: psycopg.Connection[Any], draws: list[tuple[str, date, datetime | None]]
) -> list[Any]:
    rows = conn.execute(
        LOOKUPS, ([d[0] for d in draws], [d[1] for d in draws], [d[2] for d in draws])
    ).fetchall()
    assert [r[0] for r in rows] == list(range(1, len(draws) + 1))
    return [(r[1], r[2], r[3], r[4]) for r in rows]


def _py(book: RateBook, draws: list[tuple[str, date, datetime | None]]) -> list[Any]:
    out: list[Any] = []
    for index, day, known_at in draws:
        v = book.value(index, day, known_at)
        if isinstance(v, Missing):
            out.append((v.semester, None, None, None))
        else:
            out.append((v.semester, v.row_id, v.micro, v.revision))
    return out


def test_parity_with_the_sql_twin_on_10000_draws() -> None:
    rng = random.Random(20261130)
    with psycopg.connect(DB) as conn:
        rows = rate_tables.fetch_rows(conn)
        book = RateBook(rows)
        # each migration records its rows at its own time: before the first, after it, and after each
        # later one (2027-H1 onwards), so a semester is drawn as known before and after its load
        loads = sorted({r.recorded_at for r in rows if r.recorded_at is not None})
        assert len(loads) >= 2
        known: list[datetime | None] = [
            None,
            loads[0] - timedelta(microseconds=1),
            *loads,
            datetime.now(UTC),
        ]
        draws = _draws(rng, N, known)
        t0 = time.perf_counter()
        sql = _sql(conn, draws)
        sql_s = time.perf_counter() - t0
    t0 = time.perf_counter()
    py = _py(book, draws)
    py_s = time.perf_counter() - t0
    assert py == sql
    missing = sum(1 for p in py if p[1] is None)
    assert 0 < missing < N, missing  # both outcomes drawn
    assert {d[0] for d in draws} == set(INDICES)
    print(
        f"\n{N} lookups: SQL {sql_s * 1000:.0f} ms (one statement), Python {py_s * 1000:.0f} ms; {missing} Missing"
    )


def test_parity_with_a_correction_as_known_before_and_after() -> None:
    """A synthetic correction (values 9.99, never committed) superseding one row of each index,
    inside a transaction rolled back: as known before it, the old rows; after it, the new ones."""
    rng = random.Random(7)
    with psycopg.connect(DB) as conn:
        # rows are known from their transaction's time (recorded_at = now()): just before this one
        before = one(conn, "select now() - interval '1 microsecond'")
        targets = [
            ("legal_rate_consumer_creditor", date(2025, 7, 1)),
            ("legal_rate_other", date(2015, 1, 1)),
            ("ecb_mro", date(2024, 7, 1)),
        ]
        for index, start in targets:
            conn.execute(
                """insert into public.rate_value (id, rate_index, periodicity, valid_from, valid_to, revision,
                                                  rate_percent, source_title, source_url, source_quote, read_on,
                                                  supersedes_id, reason)
                   select gen_random_uuid(), v.rate_index, v.periodicity, v.valid_from, v.valid_to, 2, 9.99,
                          'Synthetic', 'https://example.org/synthetic', 'Synthetic', v.read_on, v.id,
                          'Synthetic correction (test, rolled back)'
                   from public.rate_value v where v.rate_index = %s and v.valid_from = %s and v.revision = 1""",
                (index, start),
            )
        after = one(conn, "select clock_timestamp()")
        book = RateBook(rate_tables.fetch_rows(conn))
        draws = _draws(rng, 2_000, [None, before, after])
        # every corrected semester drawn under each knowledge
        draws += [(i, s + timedelta(days=10), k) for i, s in targets for k in (None, before, after)]
        assert _py(book, draws) == _sql(conn, draws)
        for index, start in targets:
            old, new = book.value(index, start, before), book.value(index, start, after)
            assert isinstance(old, Rate) and isinstance(new, Rate)
            assert (old.revision, new.revision, new.micro) == (1, 2, 9_990_000)
        conn.rollback()


def test_the_lookups_read_rate_value_by_index_only() -> None:
    rng = random.Random(3)
    with psycopg.connect(DB) as conn:
        draws = _draws(rng, N, [None])
        seq0 = one(
            conn,
            "select coalesce(seq_scan, 0) from pg_stat_xact_user_tables where relid = 'public.rate_value'::regclass",
        )
        _sql(conn, draws)
        seq1, idx1 = conn.execute(
            """select coalesce(seq_scan, 0), coalesce(idx_scan, 0) from pg_stat_xact_user_tables
               where relid = 'public.rate_value'::regclass"""
        ).fetchone() or (None, None)
        assert seq1 == seq0, "a sequential scan of rate_value"
        # one probe for the row, one for its superseding row, per lookup at most
        assert idx1 is not None and 0 < idx1 <= 2 * N
        conn.rollback()


EDGES = [
    date(2026, 5, 31),
    date(2026, 6, 1),
    date(2026, 11, 30),
    date(2026, 12, 1),
    date(2026, 12, 31),
    date(2027, 1, 1),
    date(2027, 1, 2),
    date(2027, 5, 31),
    date(2027, 6, 1),
    date(2027, 7, 1),
    date(2027, 12, 1),
    date(2014, 12, 1),
    date(2018, 12, 1),
    date(2019, 1, 1),
]


def test_rate_semesters_missing_is_the_python_rule() -> None:
    rng = random.Random(11)
    days = EDGES + [date(2014, 1, 1) + timedelta(days=rng.randrange(15 * 365)) for _ in range(500)]
    with psycopg.connect(DB) as conn:
        book = RateBook(rate_tables.fetch_rows(conn))
        for day in days:
            got = [
                MissingSemester(r[0], r[1], r[2], r[3])
                for r in conn.execute(
                    "select rate_index, semester, first_day, p0 from public.rate_semesters_missing(%s)",
                    (day,),
                )
            ]
            assert got == missing_semesters(book, day), day
            assert all(m.semester == semester_of(m.first_day) for m in got)
