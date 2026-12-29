"""What every test of this folder starts from."""

import time
from datetime import UTC, datetime, timedelta

import pytest
from clock_helpers import until_next_day

# longer than any integration test takes, its module's fixtures included (110 s at most on a loaded
# machine; the volume files, longer, validate again what a day's change sends back)
LONGEST = timedelta(minutes=5)


@pytest.hookimpl(tryfirst=True)
def pytest_runtest_setup(item: pytest.Item) -> None:
    """No integration test starts in the last minutes of a Paris day (clock_helpers)."""
    if item.get_closest_marker("integration"):
        time.sleep(until_next_day(datetime.now(UTC), LONGEST).total_seconds())
