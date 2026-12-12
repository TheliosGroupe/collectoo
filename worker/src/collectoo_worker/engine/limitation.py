"""Indicative prescription and forclusion dates (ROADMAP M3-06; design §3.1, §7.2-§7.5, OQ-67).
Back-office only: never a debtor-facing statement.

Texts quoted in design §3.1 and ADR-0015 « Rule packs » round 2: C. civ. 2240 « La reconnaissance
par le débiteur … interrompt le délai de prescription. », 2241 « La demande en justice, même en
référé, interrompt le délai de prescription ainsi que le délai de forclusion. », 2231 «
L'interruption efface le délai de prescription acquis. Elle fait courir un nouveau délai de même
durée que l'ancien. », 2220 « Les délais de forclusion ne sont pas, sauf dispositions contraires …
régis par le présent titre. » (so an acknowledgement never touches a forclusion: the pack lists what
interrupts it, the validator refuses an acknowledgement there, and this module only reads the pack's
list), C. conso R312-35 (« … le premier incident de paiement non régularisé … le premier incident
non régularisé intervenu après le premier aménagement ou rééchelonnement … »).

A period is added as CPC 641 adds months (indicative, design §3.5). An interruption on or before the
end of the running period starts a new period from its date (2231); a later one changes nothing.
Alerts read the uninterrupted date (OQ-67 default), so both are returned.

Only a fact recorded with its document interrupts or restarts a period (M3b-2, brief B8): the
seller's tape says an acknowledgement or a claim happened, it proves neither, so a tape event never
extends a prescription. A period's start is the caller's `anchor`: the replay's `acceleration`
anchor reads the tape's acceleration too (`replay._limitation`), as an earlier or the only start,
which gives an earlier date, never a later one (M3b-2 review round 1, ENG-2; whether tape events
are read at all is M3b-4's). A credit note is no claim of the creditor: it gets no line (M3b-2;
ADR-0015 « M3b-1 review round 2 »)."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any

from collectoo_worker.engine.daycount import add_years
from collectoo_worker.engine.facts import Day, Event, Item


@dataclass(frozen=True, slots=True)
class LimitationDate:
    item_id: str | None
    kind: str  # prescription | forclusion
    start: date
    date: Day
    uninterrupted: Day
    refs: tuple[str, ...]


def add_period(day: date, period: str) -> date:
    """« P2Y » → two years later (CPC 641 al. 2: 29 February → 28 February)."""
    if not (period.startswith("P") and period.endswith("Y") and period[1:-1].isdigit()):
        raise ValueError(f"a limitation period in years: {period!r}")
    return add_years(day, int(period[1:-1]))


#: Item kinds that are no claim of the creditor: no limitation line runs for them.
NOT_CLAIMS = frozenset({"credit_note"})


def _concerns(event: Event, item: Item) -> bool:
    return event.item_id is None or event.item_id == item.id


@dataclass(frozen=True, slots=True)
class Unknown:
    """An anchor our records cannot date, but not before `since` (the first unpaid instalment of a
    file whose reading was cut before it reads one: hors calcul, our servicing ended): it falls on
    or after the cut; on any day (`date.min`) when nothing says from when. The rule gets a date only
    when another anchor dates its start on or before `since` (the earliest is then known); else none
    — never a later anchor in its place (it would claim more; OQ-121)."""

    since: date


#: Resolves an anchor of the vocabulary for an item, counting only what happened after `after` (a
#: restart): its date, `Unknown` when our records cannot date it, or None when there is none.
Anchor = Callable[[str, Item, date | None], date | Unknown | None]


def dates(
    rules: Sequence[Mapping[str, Any]],
    items: Sequence[Item],
    events: Sequence[Event],
    anchor: Anchor,
    refs: Callable[[Any], tuple[str, ...]],
) -> list[LimitationDate]:
    """The limitation dates of every rule and item (live events only, up to the replay's date)."""
    out: list[LimitationDate] = []
    recorded = [e for e in events if e.source != "tape"]
    for rule in rules:
        froms = rule["from"] if isinstance(rule["from"], list) else [rule["from"]]
        restarts = [e for e in recorded if e.kind in rule.get("restart_after", ())]
        interrupts = rule.get("interrupted_by", ())
        for item in items:
            if item.kind in NOT_CLAIMS:
                continue
            after = max((e.date for e in restarts if _concerns(e, item)), default=None)
            got = [anchor(a, item, after) for a in froms]
            starts = [d for d in got if isinstance(d, date)]
            unknown = [d.since for d in got if isinstance(d, Unknown)]
            if not starts:
                continue
            start = min(starts)
            if unknown and start > min(unknown):
                continue  # an anchor not read may come earlier
            uninterrupted = add_period(start, rule["period"])
            end = uninterrupted
            for e in sorted(recorded, key=lambda e: (e.date, e.id)):
                if e.kind in interrupts and _concerns(e, item) and start <= e.date <= end:
                    end = add_period(e.date, rule["period"])
            out.append(
                LimitationDate(
                    item.id, rule["kind"], start, end, uninterrupted, refs(rule.get("ref"))
                )
            )
    return out
