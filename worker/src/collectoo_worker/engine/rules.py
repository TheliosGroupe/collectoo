"""The rules a pack's data names, read from the facts (design §8.5; plan docs/design/m3a-4-plan.md
§2). Each rule here comes from the pack or from a design section that quotes its text:

* starts — `anchor: item.due_date` (+ the first-day offset, D1), `event: formal_notice, date:
  received_on` (C. civ. 1231-6 « à compter de la mise en demeure »), `event: acceleration` with its
  `requires` (Cass. 1re civ. 3 juin 2015: a notice stating the delay, which expired before it;
  design §7.5); an event known only from the tape starts nothing (design §5.2, D8);
* stops — the pack's `stop` (from the event's date, never resumed), `suspend` (C. civ. 1343-5 al. 4,
  `[from, to]` inclusive, as M3a-3's guard), `keep_if` (C. com. L622-28: a loan of a year or more in
  sauvegarde or redressement keeps its contract rate, design §3.1, OQ-58); and the stops design §3.3
  #6 makes universal, which the ledger refuses anyway: an admissibility (C. conso L722-14) and an
  opening judgment (C. com. L622-28) stop every stream and every charge — the schedule's contract
  interest too, unless the pack's opening stop keeps a long loan's contract rate (§3.3 #6 « except
  the loan contract-rate exception ») —, and a judge's delay suspends every stream but legal
  interest at the base rate (OQ-59 default) and drops every charge;
* starts from a notice — only for a sum due before the notice was received (C. civ. 1231-6 « […]
  retard dans le paiement […] »; default, OQ-102): an invoice due on or after the receipt is not put
  on notice by it, and a loan's capital is covered as far as it was due then (§2.2 #17);
* hors calcul — the pack's `hors_calcul_if` and its coverage (design §1, §7.2, §7.4), and what
  design §1 and D11 put out of M3 for every pack (`UNIVERSAL_HORS_CALCUL`);
* claimed components — the claim policy in force on the day (design §5.2: prospective versions, a
  waiver from origin only lowers); before the cut-off only with `from_legal_start` and the pack's
  `pre_cutoff` (design §8.5);
* the pack version — by `applies_by` (design §7.1)."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from collectoo_worker.engine import l313_3
from collectoo_worker.engine.facts import CLAIM_POLICY_SCOPES, ClaimPolicy, Event, Facts, Item, term
from collectoo_worker.engine.packs import Pack

#: Design §3.3 #6: « Any accrual or charge dated inside a stop interval: after admissibility
#: (L722-14), after an opening (except the loan contract-rate exception) » — for every stream of
#: every pack.
UNIVERSAL_STOPS = ("surendettement_admissible", "collective_proceeding_opened")
#: Design §1 (« Not in M3 »), §2.2 #8 and D11, for every pack whatever its `hors_calcul_if` lists: a
#: judgment (its heads are a pack of their own); surendettement measures (C. conso L733-1) and an
#: interest forfeiture (L341-8); a judge's reduced-rate or capital-first order (C. civ. 1343-5 al.
#: 2: it overrides 1343-1, §3.3 #7); a variable or actuarial contract rate (no index table: « never
#: approximated »).
UNIVERSAL_HORS_CALCUL: tuple[Mapping[str, Any], ...] = (
    {"event": "judgment"},
    {"event": "surendettement_measures"},
    {"event": "interest_forfeiture"},
    {"event": "judicial_delay", "any": ["reduced_rate", "capital_first"]},
    {"terms": {"rate_type": "variable"}},
    {"terms": {"rate_type": "actuarial"}},
)
ONE_DAY = timedelta(days=1)


@dataclass(frozen=True, slots=True)
class Blocked:
    reason: str
    detail: str = ""


def refs(value: Any) -> tuple[str, ...]:
    if value is None:
        return ()
    return (value,) if isinstance(value, str) else tuple(value)


def concerns(event: Event, item_id: str) -> bool:
    """An event of the file, or of this item (a notice may also name its items, design §5.2)."""
    if event.item_id is not None and event.item_id != item_id:
        return False
    named = event.details.get("items") if event.kind == "formal_notice" else None
    return not named or item_id in named


def of_kind(events: Sequence[Event], kind: str, item_id: str | None = None) -> list[Event]:
    return [e for e in events if e.kind == kind and (item_id is None or concerns(e, item_id))]


def _iso(value: Any) -> date | None:
    if value is None:
        return None
    return value if isinstance(value, date) else date.fromisoformat(str(value))


def received_on(notice: Event) -> date | None:
    return _iso(notice.details.get("received_on"))


# -- the acceleration (design §7.5, §2.2 #10) -----------------------------------------------------


def acceleration_requires(content: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """The preconditions a pack puts on its acceleration (a stream's `start.requires`): they make an
    acceleration effective for every rule of the pack anchored on it (design §2.2 #10: « late
    interest and D312-16 only after a recorded acceleration notice that gives a regularisation delay
    and has expired »)."""
    for s in content.get("streams", ()):
        start = s.get("start") or {}
        if start.get("event") == "acceleration" and "requires" in start:
            req: Mapping[str, Any] = start["requires"]
            return req
    return None


def _nominal_last_day(notice: Event, requires: Mapping[str, Any]) -> date | None:
    days = notice.details.get(requires["with"])
    receipt = received_on(notice)
    if days is None or receipt is None:
        return None
    return receipt + timedelta(days=int(days))


def _next_working_day(day: date, working_day: Callable[[date], bool] | None) -> date:
    while working_day is not None and not working_day(day):
        day += ONE_DAY
    return day


def delay_last_day(
    notice: Event,
    requires: Mapping[str, Any],
    working_day: Callable[[date], bool] | None = None,
) -> date | None:
    """The last day of a notice's delay: its receipt plus its regularisation days (None: no receipt
    or no delay; a notice without a recorded receipt starts no delay, brief B2), extended to the
    next working day when it falls on a closed day of `working_day`'s calendar (review round 1,
    LAW-4: C. proc. civ. 642 al. 2 « Le délai qui expirerait normalement un samedi, un dimanche ou
    un jour férié ou chômé est prorogé jusqu'au premier jour ouvrable suivant. », by analogy — the
    conservative default, OQ-109)."""
    last = _nominal_last_day(notice, requires)
    return None if last is None else _next_working_day(last, working_day)


def delay_extension(
    notice: Event,
    requires: Mapping[str, Any],
    working_day: Callable[[date], bool] | None,
) -> tuple[date, date] | None:
    """(the nominal last day, the working day it is extended to) when the delay is extended."""
    last = _nominal_last_day(notice, requires)
    if last is None:
        return None
    extended = _next_working_day(last, working_day)
    return None if extended == last else (last, extended)


def acceleration_cause(  # noqa: PLR0911 - one cause per condition, in the order ops read them
    acceleration: Event,
    events: Sequence[Event],
    requires: Mapping[str, Any],
    item_id: str | None = None,
    working_day: Callable[[date], bool] | None = None,
) -> str | None:
    """Why the notice an acceleration rests on does not justify it (M3b-3, brief B2; plan
    docs/design/m3b-3-plan.md §5.2), None when it does: « […] une mise en demeure restée sans
    effet, précisant le délai dont dispose le débiteur pour y faire obstacle […] » (Cass. 1re civ.
    3 juin 2015). The acceleration names its notice (`no_notice`), a live notice of the file
    (`notice_not_found`: `events` are the live ones), recorded with its document
    (`notice_from_tape`), of this loan (`other_loan`), received (`no_receipt`), with a delay
    (`notice_without_delay`, `notice_delay_zero`), expired before the acceleration
    (`delay_not_expired:<received>:<last day>`). Another notice of the loan with a delay that had
    not expired on the acceleration's date defeats it (`running_notice`): received on or after the
    notice's receipt day (`later_notice:<received>:<last day>`; review round 1, UI-4 — a cause of
    its own, CA Angers 16 juin 2026; round 3: the same day included), or before it
    (`earlier_notice:<received>:<last day>`; review round 5: no text read decides, the conservative
    default, OQ-106). Each last day is extended to the next working day of `working_day`'s
    calendar (C. proc. civ. 642 by analogy; OQ-109)."""
    notice_id = acceleration.details.get("notice_event_id")
    if notice_id is None:
        return "no_notice"
    found = [e for e in events if e.id == notice_id and e.kind == requires["notice_event"]]
    if not found:
        return "notice_not_found"
    notice = found[0]
    if notice.source == "tape":
        return "notice_from_tape"
    if item_id is not None and not concerns(notice, item_id):
        return "other_loan"
    receipt = received_on(notice)
    if receipt is None:
        return "no_receipt"
    days = notice.details.get(requires["with"])
    if days is None:
        return "notice_without_delay"
    if int(days) == 0:
        return "notice_delay_zero"
    last = delay_last_day(notice, requires, working_day)
    assert last is not None  # noqa: S101 - a receipt and a delay
    if last >= acceleration.date:
        return f"delay_not_expired:{receipt.isoformat()}:{last.isoformat()}"
    other = running_notice(acceleration, notice, events, requires, item_id, working_day)
    if other is not None:
        got, end = received_on(other), delay_last_day(other, requires, working_day)
        assert got is not None and end is not None  # noqa: S101 - a receipt and a delay
        if got < receipt:
            return f"earlier_notice:{got.isoformat()}:{end.isoformat()}"
        return f"later_notice:{got.isoformat()}:{end.isoformat()}"
    return None


def _loan_notices(
    notice: Event,
    events: Sequence[Event],
    requires: Mapping[str, Any],
    item_id: str | None,
) -> list[Event]:
    """The loan's live notices recorded with their document (`item_id`: of this loan or the
    file's) other than `notice`, stating a delay — received or not."""
    return [
        other
        for other in events
        if other.kind == requires["notice_event"]
        and other.id != notice.id
        and other.source != "tape"
        and (item_id is None or concerns(other, item_id))
        and other.details.get(requires["with"]) is not None
    ]


def sent_on(notice: Event) -> date:
    """The sending day of a notice whose receipt is not recorded: its legal date — the database
    dates a notice by its receipt, else by its sending (`private.account_event_details_ok`:
    `event_date = coalesce(received_on, sent_on)`, one of them required)."""
    return notice.date


def unreceived_notice(
    notice: Event,
    events: Sequence[Event],
    requires: Mapping[str, Any],
    item_id: str | None = None,
) -> Event | None:
    """Review round 6 (new:other-notice-without-receipt-ignored): another notice of the loan
    (`_loan_notices`), stating a delay, whose receipt is not recorded — the first sent (then by id:
    notices sent the same day are worded alike), None when none is. An input the file does not
    date is read both ways (brief B2). Received, it may defeat the acceleration: sent on or before
    its date, its delay may run on that date (`running_notice`) or end before it
    (`expired_notices` would read it); sent after it (review round 7,
    new:no-receipt-lead-false-for-notice-sent-after-acceleration), it was received after it at
    the earliest — its delay never ran on that date, but it is a later notice whose delay runs
    past it (`running_notice`'s `later_notice`, OQ-106's later-notice default). Never received,
    it starts no delay. Whatever the acceleration's own notice gives, the readings differ, so an
    acceleration it reads is undetermined until its receipt is recorded — no text read decides
    whether a notice sent without a recorded receipt started a delay (Cass. 1re civ. 8 janv. 2020,
    18-23.252, held that the court of appeal could only deduce « […] que la clause résolutoire
    avait été régulièrement mise en oeuvre » where it had found, first, the borrower the addressee
    of the notice sent by registered letter « […] du 9 septembre 2015, dont l'avis de réception a
    été signé » and, then, « […] régulièrement avisé de la déchéance du terme, par lettre
    recommandée avec demande d'avis de réception du 1er septembre 2016, qu'il s'est abstenu de
    réclamer aux services postaux […] »: the notice's avis de réception signed — the court of
    appeal, its reasons quoted in the moyen annexé, unable to attribute the signature to the
    borrower with certainty (« […] trop de discordances […] pour qu'il puisse être considéré avec
    certitude que la signature figurant sur l'avis de réception litigieux soit bien celle de M.
    S... […] ») —, the acceleration's notification unclaimed; review round 8): the conservative
    default (claims less), « à vérifier » (OQ-106, founder question 33). The notice an acceleration
    rests on without a recorded receipt is its own cause (`no_receipt`, brief B2: it claims less
    there). On db8e2b7 such a notice was never read."""
    found = [
        (sent_on(other), other.id, other)
        for other in _loan_notices(notice, events, requires, item_id)
        if received_on(other) is None
    ]
    return min(found, key=lambda x: x[:2])[2] if found else None


def _other_notices(
    notice: Event,
    events: Sequence[Event],
    requires: Mapping[str, Any],
    item_id: str | None,
    working_day: Callable[[date], bool] | None,
) -> list[tuple[date, date, date, str, Event]]:
    """The loan's other notices stating a delay (`_loan_notices`) whose receipt is recorded:
    (last day — extended past a closed day —, nominal last day, receipt, id, notice) each. Those
    without a recorded receipt are `unreceived_notice`'s (review round 6)."""
    found: list[tuple[date, date, date, str, Event]] = []
    for other in _loan_notices(notice, events, requires, item_id):
        got = received_on(other)
        if got is None:
            continue
        end = delay_last_day(other, requires, working_day)
        nominal = _nominal_last_day(other, requires)
        assert end is not None and nominal is not None  # noqa: S101 - a receipt and a delay
        found.append((end, nominal, got, other.id, other))
    return found


def running_notice(  # noqa: PLR0913, PLR0917 - the acceleration, its notice, the facts, the calendar
    acceleration: Event,
    notice: Event,
    events: Sequence[Event],
    requires: Mapping[str, Any],
    item_id: str | None = None,
    working_day: Callable[[date], bool] | None = None,
) -> Event | None:
    """The other notice that defeats an acceleration resting on `notice` (`acceleration_cause`'s
    `later_notice` or `earlier_notice`), None when none does: of the loan's other notices
    (`_other_notices`), one whose delay's last day is on or after the acceleration's date — the
    debtor still held it then. Review round 2: the one notice the cause and its extension note
    (`notice_delay_extended`) both read, never another loan's notice received the same day.

    Received on or after `notice`'s receipt day: CA Angers 16 juin 2026 (21/01605) held a new
    acceleration not acquired while the creditor's later notice's delay ran; review round 3: one
    received the same day is read so too — no text read says it is not « postérieure » (the
    conservative default, claims less: OQ-106, founder question 31). Review round 5
    (new:other-notice-delay-default-claims-more): one received before it, its longer delay still
    running, too — no text read decides it (the conservative default, claims less: OQ-106, founder
    question 32); on 045af94 it was never read. Of several, the one whose delay ends last — a new
    acceleration after the day the card names is then defeated by none — then the one needing no
    extension (its own last day the latest: no « à vérifier » OQ-109 read for nothing), then the
    one received last; the id only between notices alike in all three, whose words on the card are
    the same."""
    found = [
        x
        for x in _other_notices(notice, events, requires, item_id, working_day)
        if x[0] >= acceleration.date
    ]
    return max(found, key=lambda x: x[:4])[4] if found else None


def expired_notices(  # noqa: PLR0913, PLR0917 - the acceleration, its notice, the facts, the calendar
    acceleration: Event,
    notice: Event,
    events: Sequence[Event],
    requires: Mapping[str, Any],
    item_id: str | None = None,
    working_day: Callable[[date], bool] | None = None,
) -> list[Event]:
    """The other notices an acceleration resting on `notice` reads besides it (review round 5,
    new:other-notice-delay-default-claims-more): of the loan's other notices (`_other_notices`),
    each whose delay's last day is after `notice`'s own — the debtor still held it when that delay
    ended — and before the acceleration's date (on or after it, it defeats the acceleration:
    `running_notice`). The acceleration counts only when each was left without effect too; one
    complied with makes it not counted (the loan runs on its schedule), one undetermined makes it
    undetermined — no text read decides whether a notice complied with undoes an acceleration
    resting on another left without effect (CA Angers 16 juin 2026, 21/01605, decides neither): the
    conservative default (claims less), « à vérifier » (OQ-106, founder question 32). One whose
    delay ended by `notice`'s last day is never read: the debtor held no delay past it. In the
    order of their last days, receipts and ids."""
    last = delay_last_day(notice, requires, working_day)
    assert last is not None  # noqa: S101 - the caller checked the notice's receipt and delay
    found = [
        x
        for x in _other_notices(notice, events, requires, item_id, working_day)
        if last < x[0] < acceleration.date
    ]
    return [x[4] for x in sorted(found, key=lambda x: (x[0], x[2], x[3]))]


def effective(
    acceleration: Event,
    events: Sequence[Event],
    requires: Mapping[str, Any] | None,
    item_id: str | None = None,
    working_day: Callable[[date], bool] | None = None,
) -> bool:
    if acceleration.source == "tape":
        return False
    if requires is None:
        return True
    return acceleration_cause(acceleration, events, requires, item_id, working_day) is None


def acceleration(
    events: Sequence[Event], requires: Mapping[str, Any] | None, item_id: str | None = None
) -> Event | Blocked:
    """The first effective acceleration, or why there is none."""
    recorded = of_kind(events, "acceleration", item_id)
    if not recorded:
        return Blocked("not_started")
    ok = [e for e in recorded if effective(e, events, requires, item_id)]
    if ok:
        return ok[0]
    if any(e.source != "tape" for e in recorded):
        return Blocked("acceleration_not_justified")
    return Blocked("acceleration_missing")  # known only from the tape (design §5.2, D8)


# -- starts ----------------------------------------------------------------------------------------


def first_day(  # noqa: PLR0911 - one outcome per start form
    start: Mapping[str, Any],
    item: Item,
    events: Sequence[Event],
    offset: int,
    requires: Mapping[str, Any] | None,
) -> date | Blocked:
    if "anchor" in start:
        if item.due_date is None:
            return Blocked("due_date_missing")
        return item.due_date + timedelta(days=offset)
    kind = start["event"]
    if kind == "acceleration":
        acc = acceleration(events, requires, item.id)
        return acc if isinstance(acc, Blocked) else acc.date + timedelta(days=offset)
    candidates = [e for e in of_kind(events, kind, item.id) if e.source != "tape"]
    if kind == "formal_notice":
        if not candidates:
            return Blocked("notice_missing")
        if start.get("date", "received_on") == "received_on":
            receipts = notice_receipts(events, item)
            if not receipts:
                # review round 1 (ENG-1): a notice recorded without its receipt date may still start
                # the interest once its receipt is recorded; « received on or before the due date »
                # only when every recorded notice was (OQ-102)
                if any(received_on(e) is None for e in candidates):
                    return Blocked("notice_without_receipt")
                return Blocked("notice_before_due_date")
            return receipts[0] + timedelta(days=offset)
    if not candidates:
        return Blocked("not_started")
    return candidates[0].date + timedelta(days=offset)


def notice_receipts(events: Sequence[Event], item: Item) -> list[date]:
    """The receipt dates of the notices that put `item` on notice, in order: recorded (not only on
    the tape), received, and — for an item with a due date — received after it (C. civ. 1231-6 «
    […] retard dans le paiement […] »: a sum not yet late cannot be; default, OQ-102)."""
    out = []
    for e in of_kind(events, "formal_notice", item.id):
        day = received_on(e)
        if e.source == "tape" or day is None:
            continue
        if item.due_date is None or day > item.due_date:
            out.append(day)
    return sorted(out)


# -- stops -----------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Stops:
    stop: date | None = None  # nothing accrues from this day on
    keep_from: date | None = None  # L622-28: from this day, the keep rate on the non-interest base
    keep_rate: Mapping[str, Any] | None = None
    suspends: tuple[tuple[date, date], ...] = ()  # [from, to] inclusive
    reasons: tuple[str, ...] = field(default=())


def _keeps(keep_if: Mapping[str, Any], event: Event, terms: Mapping[str, Any]) -> bool:
    years = int(str(keep_if["loan_term_ge"])[1:-1])
    months = term(terms, "contract_terms.term_months")
    return (
        event.details.get("kind") in keep_if["kinds"]
        and isinstance(months, int)
        and months >= 12 * years
    )


def delay_interval(event: Event) -> tuple[date, date]:
    start = _iso(event.details.get("from")) or event.date
    end = _iso(event.details.get("to")) or start
    return (start, end)


def stream_stops(
    rule: Mapping[str, Any],
    item: Item,
    events: Sequence[Event],
    terms: Mapping[str, Any],
    *,
    delays: bool = True,
) -> Stops:
    """A stream's stops: the pack's, then the universal ones it does not list (§3.3 #6). With
    `delays`, a judge's delay suspends the stream unless its rate is legal interest at the base rate
    (C. civ. 1343-5 al. 4 « Les majorations d'intérêts ou les pénalités prévues en cas de retard ne
    sont pas encourues pendant le délai fixé par le juge »; OQ-59 default: everything but legal
    interest at the base rate; its L313-3 step is suspended apart, `l313_3`)."""
    stops: list[tuple[date, str]] = []
    keeps: list[tuple[date, Mapping[str, Any]]] = []
    suspends: list[tuple[date, date]] = []
    listed = set()
    for s in rule.get("stop", ()):
        listed.add(s["event"])
        for e in of_kind(events, s["event"], item.id):
            if s.get("mode") == "suspend":
                if e.kind == "judicial_delay":
                    suspends.append(delay_interval(e))
                else:
                    stops.append((e.date, e.kind))
            elif "keep_if" in s and _keeps(s["keep_if"], e, terms):
                keeps.append((e.date, s["keep_rate"]))
            else:
                stops.append((e.date, e.kind))
    for kind in UNIVERSAL_STOPS:
        if kind not in listed:
            stops.extend((e.date, e.kind) for e in of_kind(events, kind, item.id))
    if delays and "judicial_delay" not in listed and not l313_3.applies_to(rule.get("rate", {})):
        suspends.extend(delay_interval(e) for e in of_kind(events, "judicial_delay", item.id))
    stop = min(stops, default=None)
    keep = min(keeps, key=lambda k: k[0], default=None)
    if keep is not None and stop is not None and stop[0] <= keep[0]:
        keep = None
    return Stops(
        stop=stop[0] if stop else None,
        keep_from=keep[0] if keep else None,
        keep_rate=keep[1] if keep else None,
        suspends=tuple(sorted(suspends)),
        reasons=tuple(sorted({k for _d, k in stops})),
    )


def opening_keep(content: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """The pack's L622-28 loan exception: its opening stop that keeps the contract rate (a
    `keep_if`), wherever the pack writes it (design §7.4: on the late stream)."""
    for s in content.get("streams", ()):
        for stop in s.get("stop", ()):
            if stop["event"] == "collective_proceeding_opened" and "keep_if" in stop:
                found: Mapping[str, Any] = stop
                return found
    return None


def schedule_stops(
    rule: Mapping[str, Any],
    content: Mapping[str, Any],
    item: Item,
    events: Sequence[Event],
    terms: Mapping[str, Any],
) -> Stops:
    """The stops of a schedule stream: its own, then the universal ones (an admissibility, an
    opening; L722-14 « […] ne peuvent produire d'intérêts […] à compter de la date de recevabilité
    […] »; L622-28 « […] arrête le cours des intérêts légaux et conventionnels […] »). Schedule
    interest is the contract's: where the pack's opening stop keeps a long loan's contract rate («
    […] à moins qu'il ne s'agisse des intérêts résultant de contrats de prêt conclus pour une durée
    égale ou supérieure à un an […] », design §3.3 #6, OQ-58), it keeps falling due. A judge's delay
    never suspends it: it is no « majoration » nor « pénalité » (C. civ. 1343-5 al. 4)."""
    own = list(rule.get("stop", ()))
    keep = opening_keep(content)
    if keep is not None and not any(s["event"] == keep["event"] for s in own):
        own.append(keep)
    return stream_stops({**rule, "stop": own}, item, events, terms, delays=False)


def charge_stopped(day: date, item_id: str, events: Sequence[Event]) -> bool:
    """Design §3.3 #6 and M3a-3's guards: no charge on or after an admissibility or an opening, nor
    inside a judge's delay (C. civ. 1343-5 al. 4 « […] ne sont pas encourues pendant le délai fixé
    par le juge »)."""
    if any(e.date <= day for kind in UNIVERSAL_STOPS for e in of_kind(events, kind, item_id)):
        return True
    return any(
        a <= day <= b for a, b in map(delay_interval, of_kind(events, "judicial_delay", item_id))
    )


# -- hors calcul -----------------------------------------------------------------------------------


def hors_calcul(
    content: Mapping[str, Any], facts: Facts, events: Sequence[Event]
) -> tuple[date, str, str] | None:
    """The earliest hors-calcul date, its reason and detail (the pack's `hors_calcul_if`, the
    universal causes and the pack's coverage: `contract_date_from:<limit>:<the contract's date>` or
    `contract_date_before:…`, so the card names the contract's date, M3b-4 review round 1,
    UI-8)."""
    found: list[tuple[date, str, str]] = []
    start = facts.servicing_start
    for rule in (*content.get("hors_calcul_if", ()), *UNIVERSAL_HORS_CALCUL):
        if rule.get("party") == "public_body" and facts.party_public_body:
            found.append((start, "public_body", ""))
        elif (
            "terms" in rule
            and term(facts.contract_terms, "contract_terms.rate_type") == rule["terms"]["rate_type"]
        ):
            found.append((start, "rate_type", ""))
        elif "event" in rule:
            for e in of_kind(events, rule["event"]):
                if "kind" in rule and e.details.get("kind") != rule["kind"]:
                    continue
                if "any" in rule and not any(e.details.get(flag) for flag in rule["any"]):
                    continue
                found.append((e.date, e.kind, ""))
    outside = outside_contract_dates(content, facts.contract_date)
    if outside is not None:
        found.append((start, "outside_coverage", outside))
    return min(found, default=None)


def outside_contract_dates(content: Mapping[str, Any], contract: date | None) -> str | None:
    """Why a contract of this date is outside the pack's span, None when it is not (or its date is
    not known): concluded before `contract_date_from`, or (M3b-4) from `contract_date_before` on —
    the pre-CCD2 consumer pack, ord. 2025-880 art. 99: a contract from that day is never computed
    with the earlier texts. `<bound>:<its date>:<the contract's date>`, as the card names them."""
    coverage = content.get("coverage", {})
    since, before = (_iso(coverage.get(f"contract_date_{x}")) for x in ("from", "before"))
    if contract is not None and since is not None and contract < since:
        return f"contract_date_from:{since}:{contract}"
    if contract is not None and before is not None and contract >= before:
        return f"contract_date_before:{before}:{contract}"
    return None


# -- claimed components (R124-3 1°; design §5.2, D3) -----------------------------------------------


def waived_by(version: ClaimPolicy, waiver: ClaimPolicy) -> bool:
    """Whether `waiver`, a waiver from origin, lowers `version` (design §5.2: « depuis l'origine »,
    the only retroactive instruction, it only lowers). It reaches every version recorded before it
    in its scope — a lower version number, WHATEVER ITS DAY: public.set_claim_policy dates a waiver
    from its scope's first version, so a version 2 dated after version 1 sorts after the waiver
    (M3b-2 review round 7) — and every version of a broader scope the file reads (the loader keeps
    those strictly before the file's scope's first day: the file's days they govern are « from
    origin » too), whatever its number and WHENEVER IT WAS RECORDED: nothing here knows when a
    broader scope's version was recorded, so one recorded after the waiver is lowered too, which
    claims less (M3b-2 review round 8; founder question 6). Never a version of its own scope
    recorded after it (a higher number, whatever its day), nor a narrower scope's, which wins from
    its first day."""
    if waiver.waiver_scope != "from_origin":
        return False
    if version.scope == waiver.scope:
        return version.version < waiver.version
    return CLAIM_POLICY_SCOPES.index(version.scope) < CLAIM_POLICY_SCOPES.index(waiver.scope)


LEGAL_START = "from_legal_start"


def claims(
    policies: Sequence[ClaimPolicy],
    servicing_start: date,
    pre_cutoff: Mapping[str, Any] | None,
    seller_included: Sequence[str],
) -> Callable[[str, date], bool]:
    """Whether the claim policy claims `component` on `day` (design §5.2, §8.5). The version in
    force on a day is the one from the latest day on or before it (of two from one day, the higher
    number); a day before our servicing start reads the version in force AT that start, claimed
    only when it says `from_legal_start` and the pack declares `pre_cutoff` (with its seller skip).

    A waiver from origin is no version of its own (M3b-2 review round 8): it is never in force, so
    it never raises a day, and it lowers every version it reaches (`waived_by`) — a component stays
    only when every such waiver still claims it, and the days before our start stay only when
    every such waiver says `from_legal_start` too. A waiver from a date is a version like any
    other (prospective)."""
    waivers = [p for p in policies if p.waiver_scope == "from_origin"]
    versions = sorted(
        (p for p in policies if p.waiver_scope != "from_origin"),
        key=lambda p: (p.effective_from, p.version),
    )
    sets: list[frozenset[str]] = []
    legal_start: list[bool] = []
    for p in versions:
        reaching = [w for w in waivers if waived_by(p, w)]
        sets.append(p.claimed.intersection(*(w.claimed for w in reaching)))
        legal_start.append(all(x.pre_cutoff == LEGAL_START for x in (p, *reaching)))
    starts = [p.effective_from for p in versions]

    def at(day: date) -> int | None:
        index = None
        for i, s in enumerate(starts):
            if s <= day:
                index = i
        return index

    def claimed(component: str, day: date) -> bool:
        if day < servicing_start:
            i = at(servicing_start)
            if i is None or pre_cutoff is None or not legal_start[i]:
                return False
            if pre_cutoff.get("skip_if_seller_included") and component in seller_included:
                return False
            return component in sets[i]
        i = at(day)
        return i is not None and component in sets[i]

    return claimed


# -- the pack's inputs (M3b-1; ADR-0015 « Left open », MATH-LAW-2) ---------------------------------


@dataclass(frozen=True, slots=True)
class InputFault:
    """An input of the pack's `inputs:` block that the facts do not satisfy: `blocked` (required and
    missing, or a value outside `values`) blocks the file; `hors_calcul` (a value outside `allowed`)
    freezes it from the servicing start."""

    state: str
    reason: str  # input_missing | input_invalid | input_not_allowed
    path: str
    item_id: str | None = None


def _named_kinds(content: Mapping[str, Any]) -> set[str] | None:
    """The item kinds the pack's rules apply to (None: every kind, a rule naming no `items`)."""
    kinds: set[str] = set()
    for rule in (*content.get("streams", ()), *content.get("charges", ())):
        if "items" not in rule:
            return None
        kinds.update(rule["items"])
    return kinds


def input_faults(
    content: Mapping[str, Any], facts: Facts, value: Callable[[str], Any]
) -> list[InputFault]:
    """The pack's `inputs:` read against the facts: `required` (or `required_if` its condition
    holds) and missing; a value outside `values`; outside `allowed`. An `item.*` input is required
    of every item of a kind the pack's rules name (a credit note need not have a due date). Never a
    default in its place (design §3.3 #8)."""
    out: list[InputFault] = []
    kinds = _named_kinds(content)
    for path, spec in sorted((content.get("inputs") or {}).items()):
        condition = spec.get("required_if") or {}
        required = bool(spec.get("required")) or bool(
            condition and all(value(p) == v for p, v in condition.items())
        )
        if path.startswith("item."):
            attribute = path.split(".", 1)[1]
            for item in sorted(facts.items, key=lambda i: i.id):
                if kinds is not None and item.kind not in kinds:
                    continue
                if required and getattr(item, attribute, None) is None:
                    out.append(InputFault("blocked", "input_missing", path, item.id))
            continue
        got = value(path)
        if got is None:
            if required:
                out.append(InputFault("blocked", "input_missing", path))
            continue
        if "values" in spec and str(got) not in spec["values"]:
            out.append(InputFault("blocked", "input_invalid", path))
        if "allowed" in spec and str(got) not in spec["allowed"]:
            out.append(InputFault("hors_calcul", "input_not_allowed", path))
    return out


# -- the pack version (design §7.1) ----------------------------------------------------------------


def _covers_from(pack: Pack) -> date | None:
    since = pack.content.get("coverage", {}).get("contract_date_from")
    return None if since is None else _iso(since)


def select_version(  # noqa: PLR0912 - one branch per applies_by
    packs: Sequence[Pack], facts: Facts, first: date, through: date
) -> Pack | Blocked:
    """The version the file is computed with. Several versions over the period with other rules
    block the file until M3b computes version changes; equal rules are one version (a no-op version
    restates nothing, property 5)."""
    latest: dict[date, Pack] = {}
    for p in packs:
        if p.legal_regime != facts.legal_regime:
            raise ValueError(f"pack {p.code} is not of regime {facts.legal_regime}")
        if p.effective_from not in latest or latest[p.effective_from].revision < p.revision:
            latest[p.effective_from] = p
    versions = [latest[d] for d in sorted(latest)]
    if not versions:
        return Blocked("pack_version_missing")
    by = versions[0].applies_by
    if by == "contract_date":
        if facts.contract_date is None:
            return Blocked("contract_date_missing")
        days = [facts.contract_date]
    elif by == "invoice_issue_date":
        days = [i.issue_date for i in facts.items if i.issue_date is not None] or [first]
    else:
        days = [first, through]
    chosen: list[Pack] = []
    for day in days:
        inforce = [v for v in versions if v.effective_from <= day]
        if not inforce and by == "contract_date" and _covers_from(versions[0]) is not None:
            # a contract before the pack's coverage: its first version says it is outside it (hors
            # calcul `outside_coverage`, M3b-3), never « no pack »
            inforce = versions[:1]
        if not inforce and by != "accrual_day":
            return Blocked("pack_version_missing")
        chosen.append(inforce[-1] if inforce else versions[0])
    if by == "accrual_day":
        chosen += [v for v in versions if first < v.effective_from <= through]
    if len({c.compute_sha256 for c in chosen}) > 1:
        return Blocked("pack_versions_differ")
    return chosen[-1]
