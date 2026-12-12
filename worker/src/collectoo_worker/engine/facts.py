"""The replay's inputs (design §8.1, §5.2; plan docs/design/m3a-4-plan.md §2): what one file's facts
are, as the thin repository (M3c-1) will load them, and as a golden case writes them. Frozen; their
order never matters (the replay sorts them canonically).

Events are append-only facts: a correction is a voiding event (`voids`), which the replay ignores
along with the event it voids, though both stay in the inputs hash (design §8.1)."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date
from typing import Any

#: account_event kinds (design §5.2; public.account_event).
EVENT_KINDS = frozenset(
    {
        "formal_notice",
        "acceleration",
        "collective_proceeding_opened",
        "collective_proceeding_closed",
        "surendettement_admissible",
        "surendettement_measures",
        "judicial_delay",
        "judgment",
        "judgment_enforceable",
        "jex_decision",
        "interest_forfeiture",
        "rescheduling",
        "acknowledgement",
        "court_claim_filed",
    }
)
SOURCES = frozenset({"tape", "ops", "client", "system"})
CASH_KINDS = frozenset({"payment", "direct_payment", "netting"})
OWNER_CATEGORIES = frozenset({"consumer_creditor", "other"})
Day = date  # the type, where a field is named `date`


def _days(booking: date, value: date | None) -> tuple[date, ...]:
    """A bank movement's distinct dates, the earlier first."""
    return (booking,) if value is None else tuple(sorted({booking, value}))


@dataclass(frozen=True, slots=True)
class Item:
    """A claim item (invoice, instalment, loan principal …)."""

    id: str
    kind: str
    due_date: date | None = None
    issue_date: date | None = None


@dataclass(frozen=True, slots=True)
class Delta:
    """A non-engine movement of a receivable: an opening (the seller's figures at the cut-off), a
    credit note, an adjustment. Allocations are cash events, never deltas."""

    item_id: str
    component: str
    date: date
    amount_minor: int
    kind: str = "opening"


@dataclass(frozen=True, slots=True)
class CashEvent:
    """A payment, a direct payment (made to the client) or a netting on the file, at its day (design
    §8.6): a bank payment's is its booking date, or in the earlier-date reading the earlier of its
    booking and value dates (M3b-1 follow-up, brief B4; review rounds 5 and 6:
    `value_dates.choose` uses that reading only if it claims no more on the calculation date), a
    direct payment's its date on the client's statement, a netting's its own. A netting keeps its
    given lines (OQ-68); a payment's lines are the waterfall's. `allocated_minor` is the live
    allocated amount A of a payment being restated (None: a new one)."""

    id: str
    date: date
    amount_minor: int
    kind: str = "payment"
    designation: tuple[str, ...] = ()
    order: str = ""  # M2b processing order after the date (statement, line)
    returned_on: Day | None = None
    lines: tuple[tuple[str, str, int], ...] = ()
    policy: Mapping[str, Any] | None = None  # the policy stored with a restated allocation
    allocated_minor: int | None = None
    # a bank payment's own two dates, whatever day its allocation is counted from (`date`); an
    # acceleration's delay reads both (M3b-3, brief B2: Cass. 1re civ. 23 juin 1993; OQ-62)
    booking: Day | None = None
    value: Day | None = None
    # M3b-3 (brief B2): the bank payment an allocation comes from (its moves between loans), and the
    # Paris day it was taken back (« désimputer »: the allocation is then live no day, `returned_on`
    # its own date)
    payment_id: str | None = None
    undone_on: Day | None = None
    # posted after a bank return of the payment: there on its ledger day, never before (`made_on`)
    again: bool = False
    # once taken back or returned, the posting order (as `order`) of the entry that did it: it tells
    # an allocation made beside this one from the same money allocated again (`readings.spells`)
    ended: str = ""
    # what the bank had left of the whole payment: all of it from the day it was made, less from
    # each day the bank took money of it back or a refund of it was paid, in their order; given for
    # a payment that has one, that was taken back from the file or waits (none: nothing left it, or
    # a case written by hand that shows it). A refund that came back unpaid is none of them: `away`
    left: tuple[tuple[Day, int], ...] = ()
    # the refunds of the payment that came back unpaid: the day each left our account, the day it
    # came back to it, its amount
    away: tuple[tuple[Day, Day, int], ...] = ()
    # the last day one had come back when the allocation was posted (none: posted before)
    came: Day | None = None

    def days(self) -> tuple[Day, ...]:
        """Its own distinct dates, the earlier first (M3b-4 review round 10): a bank payment's
        booking and value dates, whatever day the ledger dates its allocation on (`date`: our
        servicing start for one booked before it, a bank return's day for one allocated again after
        it); any other's its date. The card names it by the first, as it names money pending."""
        return (self.date,) if self.booking is None else _days(self.booking, self.value)

    def made_on(self, start: Day) -> Day:
        """The day a notice's delay reads it at: the earlier of its own dates where the ledger
        dates the allocation on the payment's booking date — whichever of the two dates the
        calculation counts it from (`value_dates.choose`) — or on our servicing start `start`, one
        booked before it (brief B2: « read at its own date, never as paid on our start ») — but no
        earlier than the refund it is made of came back (`came`); else `date` (allocated again after
        a bank return, `again`: the return's day; or once a refund came back unpaid: the day it
        did)."""
        booked = self.date == self.booking and not self.again
        return self.came or self.days()[0] if booked or self.date == start else self.date


@dataclass(frozen=True, slots=True)
class Event:
    id: str
    kind: str
    date: date
    item_id: str | None = None
    details: Mapping[str, Any] = field(default_factory=dict)
    source: str = "ops"
    voids: str | None = None


@dataclass(frozen=True, slots=True)
class Hold:
    id: str
    kind: str
    placed_on: date
    lifted_on: date | None = None
    item_id: str | None = None

    def active_at(self, day: date) -> bool:
        return self.placed_on <= day and (self.lifted_on is None or self.lifted_on > day)


#: A claim policy's scopes, broadest first (design §5.2: the most specific scope wins; an item's
#: scope blocks the file in the loader, `claim_policy_item_scope`)
CLAIM_POLICY_SCOPES = ("mandate", "portfolio", "account")


@dataclass(frozen=True, slots=True)
class ClaimPolicy:
    """A claim-policy version (design §5.2): the components the mandate claims from `effective_from`
    (prospective); a waiver from origin is no version of its own: it removes components, and the
    days before our start, from every earlier version of its scope and from a broader scope's
    (rules.waived_by, rules.claims; M3b-2 review round 8). Of two versions from one day, the higher
    `version` (public.claim_policy.version) is in force; two with the same day and version (waivers
    from origin apart: they are never in force), or two rows of one scope with one version, are an
    input error (their order would decide). `scope` is the level the row was recorded at
    (`engine_db._policies`; version numbers are per scope, claim_policy_version_uq); a golden
    case's versions are all the file's own."""

    effective_from: date
    claimed: frozenset[str]
    pre_cutoff: str = "from_servicing_start"  # or from_legal_start
    waiver_scope: str | None = None  # None | from_date | from_origin
    version: int = 1
    scope: str = "account"  # account | portfolio | mandate (CLAIM_POLICY_SCOPES)


@dataclass(frozen=True, slots=True)
class CreditorTerms:
    """The client's late-payment clause for the file's invoices (public.creditor_terms): a CGV rate,
    a CGV multiple of the legal rate (« 3 fois le taux légal », M3b-1), « pas de clause » or
    « inconnue »; rates and multiples as text."""

    penalty_clause: str  # cgv_rate | legal_rate_multiple | no_clause | unknown
    cgv_rate_percent: str | None = None
    legal_multiple: str | None = None


@dataclass(frozen=True, slots=True)
class OwnerPeriod:
    """The creditor category of the claim's owner from `start` (CMF L313-2, design §3.1). Periods
    never overlap (public.claim_ownership_period's exclusion): two from one day are an input
    error."""

    start: date
    category: str


@dataclass(frozen=True, slots=True)
class ScheduleLine:
    """A loan's instalment. `rebuilt`: the line was rebuilt from the contract's own terms
    (`schedule.from_terms`, the loader's when no table is imported), so its table is the contract's,
    never one a rescheduling put in place; an imported table (`public.import_schedule`) names no
    agreement: `Facts.since_import` says which were recorded after it."""

    item_id: str
    seq: int
    due_date: date
    capital_minor: int
    interest_minor: int
    crd_after_minor: int
    insurance_minor: int = 0
    rebuilt: bool = False


#: Money linked to the file but not yet allocated (M3b-3, brief B3; plan docs/design/m3b-3-plan.md
#: §5.3), by state: a payment matched or partially allocated on the file (not for an overpayment's
#: review), unmatched with the file among its candidates, the unallocated rest of a payment held on
#: another file of the same debtor; a direct payment requested, or refused at booking and not
#: settled since. Refunds pending, refunded or returned money is rejected, never pending.
PENDING_STATES = frozenset(
    {
        "matched",
        "partially_allocated",
        "unmatched_candidate",
        "held_other_file",
        "direct_requested",
        "direct_refused",
    }
)


@dataclass(frozen=True, slots=True)
class PendingMoney:
    """Money pending on the file (`PENDING_STATES`): what may still pay it, read by the packs whose
    acceleration reads a notice — at both its dates (a direct payment's one date: the day the
    client's statement gives), and as rejected. It is in no figure.

    `not_before`: the last bank return of one of the payment's allocations, whatever the file it was
    on, as the ledger dates it (`post_allocations`' own; None: none after its allocation's day). The
    ledger would date a new allocation on it: the delay reads that day too. `left`: what the bank
    had left of the whole payment (`CashEvent.left`)."""

    id: str
    state: str
    amount_minor: int
    booking: date
    value: Day | None = None
    not_before: Day | None = None
    left: tuple[tuple[Day, int], ...] = ()
    away: tuple[tuple[Day, Day, int], ...] = ()

    def days(self) -> tuple[date, ...]:
        """Its distinct dates, the earlier first."""
        if self.value is None or self.value == self.booking:
            return (self.booking,)
        return tuple(sorted((self.booking, self.value)))


@dataclass(frozen=True, slots=True)
class Facts:
    account_id: str
    legal_regime: str
    currency: str
    servicing_start: date
    items: tuple[Item, ...]
    deltas: tuple[Delta, ...] = ()
    cash: tuple[CashEvent, ...] = ()
    events: tuple[Event, ...] = ()
    holds: tuple[Hold, ...] = ()
    contract_terms: Mapping[str, Any] = field(default_factory=dict)
    creditor_terms: CreditorTerms | None = None
    claim_policies: tuple[ClaimPolicy, ...] = ()
    schedule: tuple[ScheduleLine, ...] = ()
    owners: tuple[OwnerPeriod, ...] = ()
    close_dates: tuple[date, ...] = ()
    contract_date: date | None = None
    servicing_end: date | None = None
    party_public_body: bool | None = None
    allocation_policy: Mapping[str, Any] | None = None
    pending: tuple[PendingMoney, ...] = ()
    #: (loan item, why) for a loan the loader found no schedule for (`schedule.MISSING_WHY`; review
    #: round 1, UI-6): the card says what to do
    schedule_missing: tuple[tuple[str, str], ...] = ()
    #: (loan item, event) for a fact that may replace the loan's imported table (`replay.
    #: REPLACEMENTS`) recorded since that table was imported: never known to have put it in place
    #: (`replay._Run._window`)
    since_import: tuple[tuple[str, str], ...] = ()


#: Events about the debtor, not about one claim: an opening judgment stops the interest « de toutes
#: créances » (C. com. L622-28 al. 1) and an admissibility suspends every claim (C. conso L722-14),
#: so each is recorded on the file (the DB records them so: `place_account_hold`, tape boarding).
DEBTOR_EVENTS = frozenset({"collective_proceeding_opened", "surendettement_admissible"})


def payment_day(booking: date, value: date | None) -> date:
    """A bank payment's day in the earlier-date reading: the EARLIER of its booking and value dates
    (M3b-1 follow-up, brief B4; founder question 25, default corrected 2026-12-04; OQ-62 open for
    counsel) — as `private.encaissement_date` and `remittance.deadline.encaissement_date` date an
    encaissement (founder #2, OQ-36). Question 25's premise, that it claims less, is checked on the
    calculation date, not assumed (`value_dates.choose`, review rounds 5 and 6). C. com. L441-9 I:
    « Le règlement est réputé réalisé à la date à laquelle les fonds sont mis, par le client, à la
    disposition du bénéficiaire ou de son subrogé. » No text says which of the two dates that is on
    our dedicated account."""
    return booking if value is None or value >= booking else value


def check(facts: Facts) -> None:
    """Refuse inputs whose order would decide the result (design §8.1: « their order never
    matters »): two claim-policy versions of one day and number (a waiver from origin is none: the
    file's and its portfolio's may share both), two rows of one scope and number (a waiver from
    origin reaches the lower numbers of its scope: M3b-2 review round 7), a scope the engine does
    not know, two owner periods from one day. Refuse a debtor's event tagged to one claim
    (`DEBTOR_EVENTS`): it would stop that claim only. Refuse a loan's table partly rebuilt from the
    contract's terms: it is rebuilt or imported, whole."""
    tagged = sorted(e.id for e in facts.events if e.kind in DEBTOR_EVENTS and e.item_id is not None)
    if tagged:
        raise ValueError(f"a debtor's event tagged to one claim: {', '.join(tagged)}")
    versions = [
        (p.effective_from, p.version)
        for p in facts.claim_policies
        if p.waiver_scope != "from_origin"
    ]
    if len(set(versions)) != len(versions):
        raise ValueError("two claim-policy versions with the same effective_from and version")
    unknown = sorted({p.scope for p in facts.claim_policies} - set(CLAIM_POLICY_SCOPES))
    if unknown:
        raise ValueError(f"a claim-policy scope the engine does not know: {', '.join(unknown)}")
    numbers = [(p.scope, p.version) for p in facts.claim_policies]
    if len(set(numbers)) != len(numbers):
        raise ValueError("two claim-policy versions of one scope with the same version")
    starts = [o.start for o in facts.owners]
    if len(set(starts)) != len(starts):
        raise ValueError("two owner periods from the same day")
    for p in facts.pending:
        if p.state not in PENDING_STATES or p.amount_minor <= 0:
            raise ValueError(f"money pending {p.id}: a state of PENDING_STATES and an amount > 0")
    origins: dict[str, set[bool]] = {}
    for x in facts.schedule:
        origins.setdefault(x.item_id, set()).add(x.rebuilt)
    mixed = sorted(i for i, o in origins.items() if len(o) > 1)
    if mixed:
        raise ValueError(f"a schedule both rebuilt and imported: {', '.join(mixed)}")


def live_events(events: Iterable[Event]) -> list[Event]:
    """The events that count: neither a void nor voided, sorted by (date, id)."""
    events = list(events)
    voided = {e.voids for e in events if e.voids is not None}
    return sorted(
        (e for e in events if e.voids is None and e.id not in voided), key=lambda e: (e.date, e.id)
    )


def term(terms: Mapping[str, Any], path: str) -> Any:
    """A contract or creditor term by its input path (`contract_terms.late_rate_percent`,
    `contract_terms.contractual_indemnity.percent`); None when absent."""
    parts = path.split(".")
    if parts[0] != "contract_terms":
        raise ValueError(f"not a contract term: {path}")
    value: Any = terms
    for p in parts[1:]:
        if not isinstance(value, Mapping) or value.get(p) is None:
            return None
        value = value[p]
    return value
