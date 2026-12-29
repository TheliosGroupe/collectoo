"""One Paris day per test. The product numbers no document in a transaction the Paris day turned in
(« the day turned during the transaction, retry »: the queue retries the job, the page says
« Réessayez »; pgTAP 023), and a test that says « today » before and after midnight means two days.
A test that could cross midnight starts after it."""

from __future__ import annotations

from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

PARIS = ZoneInfo("Europe/Paris")


def until_next_day(now: datetime, within: timedelta) -> timedelta:
    """How long until the next Paris day begins, if it does within `within` of `now` (else 0)."""
    day = now.astimezone(PARIS).date()
    left = datetime.combine(day + timedelta(days=1), time(), PARIS).timestamp() - now.timestamp()
    return timedelta(seconds=left) if left < within.total_seconds() else timedelta(0)
