"""No test's transaction may see the Paris day turn (clock_helpers): the wait before midnight, and
the pgTAP files that need it."""

import re
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from clock_helpers import PARIS, until_next_day

PGTAP = Path(__file__).parents[2] / "supabase" / "tests"
# what numbers a document (private.issue_commission_documents), itself or through its callers
NUMBERS = re.compile(
    r"\b(private\.issue_commission_documents|private\.approve_remittance_run"
    r"|public\.issue_credit_note|public\.cancel_remittance_run)\("
)
WAIT = """\
do $$
declare
  v_midnight timestamptz := ((clock_timestamp() at time zone 'Europe/Paris')::date + 1)::timestamp
                            at time zone 'Europe/Paris';
begin
  if v_midnight - clock_timestamp() < interval '10 minutes' then
    raise notice 'waiting for midnight in Paris (%)', v_midnight;
    perform pg_sleep_until(v_midnight);
  end if;
end $$;
begin;
"""


@pytest.mark.parametrize(
    ("now", "wait"),
    [
        (datetime(2026, 12, 29, 23, 54, 59, tzinfo=PARIS), 0),
        (datetime(2026, 12, 29, 23, 55, 1, tzinfo=PARIS), 299),
        (datetime(2026, 12, 29, 23, 59, 59, tzinfo=PARIS), 1),
        (datetime(2026, 12, 30, 0, 0, 0, tzinfo=PARIS), 0),
        (datetime(2027, 3, 28, 23, 59, 0, tzinfo=PARIS), 60),  # a day of 23 hours
        (datetime(2027, 10, 31, 23, 59, 0, tzinfo=PARIS), 60),  # a day of 25
    ],
)
def test_the_wait_ends_with_the_paris_day(now: datetime, wait: int) -> None:
    assert until_next_day(now, timedelta(minutes=5)) == timedelta(seconds=wait)


def _starts_too_late(text: str) -> bool:
    """A pgTAP file, one transaction, that numbers documents and may start just before midnight."""
    return bool(NUMBERS.search(text)) and WAIT not in text


def test_every_pgtap_file_that_numbers_documents_keeps_to_one_paris_day() -> None:
    files = {f.name: f.read_text(encoding="utf-8") for f in PGTAP.glob("*.sql")}
    assert sum(bool(NUMBERS.search(text)) for text in files.values()) >= 35
    assert sorted(name for name, text in files.items() if _starts_too_late(text)) == []


def test_the_guard_catches_a_file_without_the_wait() -> None:
    body = "select private.approve_remittance_run(v, t);\nrollback;\n"
    assert _starts_too_late("begin;\n" + body)
    assert not _starts_too_late(WAIT + body)
    assert not _starts_too_late("begin;\nselect 1;\nrollback;\n")
