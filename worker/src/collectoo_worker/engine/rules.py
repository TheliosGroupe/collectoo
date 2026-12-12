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
from collectoo_worker.engine.facts import ClaimPolicy, Event, Facts, Item, term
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


def delay_last_day(notice: Event, requires: Mapping[str, Any]) -> date | None:
    """The last day of a notice's delay: its receipt plus its regularisation days (None: no receipt
    or no delay; a notice without a recorded receipt starts no delay, brief B2)."""
    days = notice.details.get(requires["with"])
    receipt = received_on(notice)
    if days is None or receipt is None:
        return None
    return receipt + timedelta(days=int(days))


def acceleration_cause(  # noqa: PLR0911 - one cause per condition, in the order ops read them
    acceleration: Event,
    events: Sequence[Event],
    requires: Mapping[str, Any],
    item_id: str | None = None,
) -> str | None:
    """Why the notice an acceleration rests on does not justify it (M3b-3, brief B2; plan
    docs/design/m3b-3-plan.md §5.2), None when it does: « […] une mise en demeure restée sans
    effet, précisant le délai dont dispose le débiteur pour y faire obstacle […] » (Cass. 1re civ.
    3 juin 2015). The acceleration names its notice (`no_notice`), a live notice of the file
    (`notice_not_found`: `events` are the live ones), recorded with its document
    (`notice_from_tape`), of this loan (`other_loan`), received (`no_receipt`), with a delay
    (`notice_without_delay`, `notice_delay_zero`), expired before the acceleration
    (`delay_not_expired:<received>:<last day>`). A later notice of the loan received after it, with
    a delay that had not expired on the acceleration's date (received after the acceleration
    included), defeats it the same way, with its own dates (CA Angers 16 juin 2026; OQ-106)."""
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
    last = receipt + timedelta(days=int(days))
    if last >= acceleration.date:
        return f"delay_not_expired:{receipt.isoformat()}:{last.isoformat()}"
    for later in sorted(
        (
            e
            for e in events
            if e.kind == requires["notice_event"]
            and e.id != notice.id
            and e.source != "tape"
            and (item_id is None or concerns(e, item_id))
        ),
        key=lambda e: (received_on(e) or date.max, e.id),
    ):
        got = received_on(later)
        if got is None or got <= receipt or later.details.get(requires["with"]) is None:
            continue
        end = got + timedelta(days=int(later.details[requires["with"]]))
        if end >= acceleration.date:
            return f"delay_not_expired:{got.isoformat()}:{end.isoformat()}"
    return None


def effective(
    acceleration: Event,
    events: Sequence[Event],
    requires: Mapping[str, Any] | None,
    item_id: str | None = None,
) -> bool:
    if acceleration.source == "tape":
        return False
    if requires is None:
        return True
    return acceleration_cause(acceleration, events, requires, item_id) is None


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
                if any(received_on(e) is not None for e in candidates):
                    return Blocked("notice_before_due_date")
                return Blocked("notice_without_receipt")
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
    since = content.get("coverage", {}).get("contract_date_from")
    if since is not None and facts.contract_date is not None and facts.contract_date < _iso(since):  # type: ignore[operator]
        detail = f"contract_date_from:{since}:{facts.contract_date.isoformat()}"
        found.append((start, "outside_coverage", detail))
    # M3b-4: a pack for contracts concluded before a day (the pre-CCD2 consumer pack, ord. 2025-880
    # art. 99): a contract from that day is outside it, never computed with the earlier texts
    before = content.get("coverage", {}).get("contract_date_before")
    cut = _iso(before)
    if cut is not None and facts.contract_date is not None and facts.contract_date >= cut:
        detail = f"contract_date_before:{cut.isoformat()}:{facts.contract_date.isoformat()}"
        found.append((start, "outside_coverage", detail))
    return min(found, default=None)


# -- claimed components (R124-3 1°; design §5.2, D3) -----------------------------------------------


def claims(
    policies: Sequence[ClaimPolicy],
    servicing_start: date,
    pre_cutoff: Mapping[str, Any] | None,
    seller_included: Sequence[str],
) -> Callable[[str, date], bool]:
    versions = sorted(policies, key=lambda p: (p.effective_from, p.version))
    sets = [set(p.claimed) for p in versions]
    for i, p in enumerate(versions):
        if p.waiver_scope == "from_origin":
            for earlier in sets[:i]:
                earlier &= set(p.claimed)  # a waiver from origin only lowers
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
            if i is None or pre_cutoff is None or versions[i].pre_cutoff != "from_legal_start":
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
