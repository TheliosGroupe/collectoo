"""The working-day calendar of a notice's delay (M3b-3 review round 1, LAW-4; OQ-109).

C. proc. civ. 642 (one version, from 1976-01-01, read on LibreJustice on 2026-12-13): « Tout délai
expire le dernier jour à vingt-quatre heures. » · « Le délai qui expirerait normalement un samedi,
un dimanche ou un jour férié ou chômé est prorogé jusqu'au premier jour ouvrable suivant. »
Whether it governs a contract's regularisation delay no text read says (« […] la prorogation
prévue à l'article 642 du code de procédure civile ne s'applique que lorsqu'un acte ou une
formalité doit être accompli avant l'expiration d'un délai […] », Cass. 3e civ. 8 mars 2018,
17-11.312, a commercial lease's notice): the engine reads it by analogy, the conservative default
(a later last day: an acceleration counted later, a payment on it in time).

A day is closed when it is a Saturday, a Sunday or a closing day of the FR-conservative calendar
(`worker/rule_packs/remittance/fr.yaml`: the public holidays of C. trav. L3133-1, and TARGET's Good
Friday and 26 December, which are public holidays in Alsace-Moselle) — the union, so a delay is
never shorter than any reading of « jour férié ou chômé ». The same rules for every year (the
remittance calendar's seeded horizon is for its SQL twin); pure: the pack is read once."""

from __future__ import annotations

from datetime import date
from functools import cache

from collectoo_worker.remittance.calendar import closing_days
from collectoo_worker.remittance.packs import remittance_pack


@cache
def _closed(year: int) -> frozenset[date]:
    return frozenset(closing_days(remittance_pack().calendar, year))


def working_day(day: date) -> bool:
    """Whether `day` is a working day: not a weekend day, not a closing day of the year."""
    weekend = remittance_pack().calendar.weekend_isodays
    return day.isoweekday() not in weekend and day not in _closed(day.year)


__all__ = ["working_day"]
