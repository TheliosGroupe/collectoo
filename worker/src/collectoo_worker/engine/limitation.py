"""Indicative prescription and forclusion dates (ROADMAP M3-06; design §3.1, §7.2-§7.5, OQ-67).
Back-office only: never a debtor-facing statement.

Texts quoted in design §3.1 and ADR-0015 « Rule packs » round 2, read on LibreJustice: C. civ. 2240
« La reconnaissance par le débiteur du droit de celui contre lequel il prescrivait interrompt le
délai de prescription. », 2241 « La demande en justice, même en référé, interrompt le délai de
prescription ainsi que le délai de forclusion. », 2231 « L'interruption efface le délai de
prescription acquis. Elle fait courir un nouveau délai de même durée que l'ancien. », 2220 « Les
délais de forclusion ne sont pas, sauf dispositions contraires prévues par la loi, régis par le
présent titre. » (so an acknowledgement never touches a forclusion: the pack lists what interrupts
it, the validator refuses an acknowledgement there, and this module only reads the pack's list), C.
conso R312-35 (« […] le premier incident de paiement non régularisé […] » and « […] le premier
incident non régularisé intervenu après le premier aménagement ou rééchelonnement […] »).

A period is added as CPC 641 adds months (indicative, design §3.5). An interruption on or before the
end of the running period starts a new period from its date (2231; for a forclusion, 2241: the end a
lower bound while the instance lasts, 2242); a later one changes nothing (`interrupted_end`). The
replay reads the same interruptions to tell whether a forclusion was acquired before a restart
(M3b-4 review round 1), and since review round 2 it never calls one acquired that a recorded claim
interrupted: « L'interruption résultant de la demande en justice produit ses effets jusqu'à
l'extinction de l'instance. » (C. civ. 2242) and « L'interruption est non avenue si le demandeur se
désiste de sa demande ou laisse périmer l'instance, ou si sa demande est définitivement rejetée. »
(2243, both read 2026-12-13 in their version from 2008-06-19), and no event records the instance's
end. Alerts read the uninterrupted date (OQ-67 default), so both are returned.

Only a fact recorded with its document interrupts or restarts a period (M3b-2, brief B8): the
seller's tape says an acknowledgement or a claim happened, it proves neither, so a tape event never
extends a prescription. A period's start is the caller's `anchor`: the replay's `acceleration`
anchor reads the tape's acceleration too (`replay._termination`), as an earlier or the only start,
which gives an earlier date, never a later one (M3b-2 review round 1, ENG-2; M3b-4 keeps it). A
credit note is no claim of the creditor: it gets no line (M3b-2; ADR-0015 « M3b-1 review round 2 »).

A forclusion that restarts (C. conso R312-35, M3b-4; plan docs/design/m3b-4-plan.md §5.1, §11) takes
its start from the replay (`forclusion`): its restarts apply in date order, the first rescheduling
only, before the first acceleration, never once the forclusion is acquired, and it gives no date
when its start cannot be read — a prescription keeps the latest restart's date, as before."""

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


def concerns(event: Event, item: Item) -> bool:
    """An event of the file, or of this item."""
    return _concerns(event, item)


def restarts_named(rule: Mapping[str, Any]) -> bool:
    return bool(rule.get("restart_after"))


def interruptions(
    start: date, period: str, events: Sequence[Event], interrupts: Sequence[str], item: Item
) -> list[date]:
    """The days of the recorded interruptions of `item` (live events, never the tape's) of a period
    from `start`: each dated from `start` (a claim on its first day interrupts it) to the running
    end starts a new period from its date (C. civ. 2231, 2241); a later one changes nothing."""
    end = add_period(start, period)
    out: list[date] = []
    for e in sorted(events, key=lambda e: (e.date, e.id)):
        if (
            e.source != "tape"
            and e.kind in interrupts
            and _concerns(e, item)
            and start <= e.date <= end
        ):
            out.append(e.date)
            end = add_period(e.date, period)
    return out


def interrupted_end(
    start: date, period: str, events: Sequence[Event], interrupts: Sequence[str], item: Item
) -> date:
    """The end of a period from `start` with its recorded interruptions (`interruptions`): a lower
    bound while a court claim's instance lasts (C. civ. 2242), the uninterrupted end if the
    interruption is void (2243, which no event records: the alerts read the uninterrupted date,
    OQ-67)."""
    found = interruptions(start, period, events, interrupts, item)
    return add_period(found[-1] if found else start, period)


@dataclass(frozen=True, slots=True)
class Unknown:
    """An anchor our records cannot date, but not before `since` (the first unpaid instalment of a
    file whose reading was cut before it reads one: hors calcul, our servicing ended, its table
    replaced by one not imported): it falls on or after the cut; on any day (`date.min`) when
    nothing says from when. The rule gets a date only when another anchor dates its start on or
    before `since` (the earliest is then known); else none — never a later anchor in its place (it
    would claim more; OQ-121)."""

    since: date


#: Resolves an anchor of the vocabulary for an item, counting only what happened after `after` (a
#: restart): its date, `Unknown` when our records cannot date it, or None when there is none.
Anchor = Callable[[str, Item, date | None], date | Unknown | None]
#: A forclusion's start with its restarts applied (R312-35), or None when no date can be given.
ForclusionStart = Callable[[Mapping[str, Any], Item], date | None]


def dates(  # noqa: PLR0913 - the rules, the facts, and the replay's three readings
    rules: Sequence[Mapping[str, Any]],
    items: Sequence[Item],
    events: Sequence[Event],
    anchor: Anchor,
    refs: Callable[[Any], tuple[str, ...]],
    *,
    forclusion: ForclusionStart | None = None,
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
            if rule["kind"] == "forclusion" and forclusion is not None and restarts_named(rule):
                found = forclusion(rule, item)
                if found is None:
                    continue
                start = found
            else:
                after = max((e.date for e in restarts if _concerns(e, item)), default=None)
                got = [anchor(a, item, after) for a in froms]
                starts = [d for d in got if isinstance(d, date)]
                unknown = [d.since for d in got if isinstance(d, Unknown)]
                if not starts:
                    continue
                start = min(starts)
                if unknown and start > min(unknown):
                    continue  # an anchor not read may come earlier (review round 8)
            uninterrupted = add_period(start, rule["period"])
            end = interrupted_end(start, rule["period"], recorded, interrupts, item)
            out.append(
                LimitationDate(
                    item.id, rule["kind"], start, end, uninterrupted, refs(rule.get("ref"))
                )
            )
    return out
