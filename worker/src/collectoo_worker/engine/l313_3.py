"""The L313-3 primitive (design §3.1, §8.5; unit-tested only: no M3 pack uses it, a judgment makes a
file hors calcul, D11; OQ-60).

CMF L313-3 (quoted in design §3.1): « […] le taux de l'intérêt légal est majoré de cinq points à
l'expiration d'un délai de deux mois à compter du jour où la décision de justice est devenue
exécutoire, fût-ce par provision. » · « […] le juge de l'exécution peut […] exonérer celui-ci de
cette majoration ou en réduire le montant. »

* The expiry is computed by analogy with CPC 641 al. 2 (the same quantième two months later, or the
  last day of the month) and extended to the next working day per CPC 642 al. 2 (« […] prorogé
  jusqu'au premier jour ouvrable suivant. »); the step starts the day after the expiry. The
  enforceable date is an input (`judgment_enforceable`, entered by ops with its basis), never
  inferred; the working-day calendar is the caller's.
* Only on a stream whose rate is the legal rate itself (design §7.6 rule 9; property 15).
* A `jex_decision {majoration_pp}` reduces or waives it (never raises it).
* It is suspended during a 1343-5 delay (design §8.5)."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from datetime import date
from typing import Any

from collectoo_worker.engine.daycount import ONE_DAY, add_months
from collectoo_worker.engine.facts import Event
from collectoo_worker.engine.numbers import MICRO, percent_micro

STEP_MICRO = 5 * MICRO  # « majoré de cinq points »


def applies_to(rate: Mapping[str, Any]) -> bool:
    """A plain legal-rate form: no multiple, no margin, no other source."""
    return set(rate) <= {"index", "category", "per"} and rate.get("index") == "legal_rate"


def step_start(enforceable_on: date, working_day: Callable[[date], bool]) -> date:
    expiry = add_months(enforceable_on, 2)
    while not working_day(expiry):
        expiry += ONE_DAY
    return expiry + ONE_DAY


def majoration_micro(jex_decisions: Iterable[Event]) -> int:
    """5 points, or what the latest JEX decision leaves of them."""
    latest = max(jex_decisions, key=lambda e: (e.date, e.id), default=None)
    if latest is None:
        return STEP_MICRO
    return min(STEP_MICRO, percent_micro(str(latest.details["majoration_pp"])))
