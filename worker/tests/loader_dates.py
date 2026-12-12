"""The dates `engine_db`'s loader gives a file's payments (M3b-3 review round 10): the ledger dates
the allocation of a bank payment booked before our servicing start on our start, its booking and
value dates beside it, and a bank return on or after the day of the allocation it reverses. A test
writes a payment on the day it was made; on 216aa1f the pure tests and the golden cases were read
so, and no real file was. A payment booked since keeps the day the test writes, the earlier of its
two dates: the loader's earlier-date reading (`Loaded.earlier`)."""

from __future__ import annotations

from dataclasses import replace
from datetime import date

from collectoo_worker.engine.facts import CashEvent, Facts, payment_day


def as_loaded(facts: Facts) -> Facts:
    return replace(facts, cash=tuple(_as_dated(c, facts.servicing_start) for c in facts.cash))


def _as_dated(c: CashEvent, start: date) -> CashEvent:
    if c.kind != "payment":
        return c
    booking = c.booking or c.date
    if booking >= start or c.date != payment_day(booking, c.value):
        return c
    back = c.returned_on if c.returned_on is None else max(c.returned_on, start)
    return replace(c, date=start, booking=booking, returned_on=back)
