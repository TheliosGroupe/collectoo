"""Notice readings (M3b-3, brief B2 and B3; plan docs/design/m3b-3-plan.md §5.2): whether a loan's
acceleration counts, when its pack's acceleration reads a notice. Pure: no I/O, no clock, no float.

« […] si le contrat de prêt d'une somme d'argent peut prévoir que la défaillance de l'emprunteur
non commerçant entraînera la déchéance du terme, celle-ci ne peut, sauf disposition expresse et non
équivoque, être déclarée acquise au créancier sans la délivrance d'une mise en demeure restée sans
effet, précisant le délai dont dispose le débiteur pour y faire obstacle […] » (Cass. 1re civ. 3
juin 2015, 14-15.655; OQ-101). The notice itself is checked by `rules.acceleration_cause`; this
module asks whether it was left without effect: whether the arrears due at its receipt `r` were
still unpaid at the end of its delay's last day `L` (OQ-108's default: a partial payment does not
regularise; the instalments falling due inside the delay are not the notice's).

« […] le virement ne vaut paiement que lorsqu'il a été effectivement réalisé par l'inscription de
son montant au compte du bénéficiaire […] » (Cass. 1re civ. 23 juin 1993, 91-14.472: a transfer
ordered within the delay, credited after it, « le paiement était tardif »). Which of the bank's two
dates is that crediting no text read says (OQ-62), so an input the file does not date is read both
ways, and an outcome is stated only when every reading gives it:

* a bank payment whose booking and value dates straddle `L`: at each;
* money pending (`facts.PendingMoney`): rejected, or allocated at each of its dates;
* a payment taken back (« désimputé ») by `L`: never allocated, or allocated at its day;
* the seller's payments before our servicing start when the delay ends before it (the replay's
  caller, `replay._Run`, reads the opening).

Bounds, each claiming less: more than `BOUND` uncertain payments within one delay, or a payment
moved between loans more than `BOUND` times, leave the acceleration undetermined; in a file of
several loans, money pending or a payment taken back by `L` too (founder questions 14, 24, 26):
which loan it would have paid is never guessed."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import dataclass, replace
from datetime import date
from itertools import product

from collectoo_worker.engine.facts import CashEvent, Day, PendingMoney

#: At most this many uncertain payments within one delay are read every way (3 → 27 readings).
BOUND = 3
#: Outcomes of one acceleration, as the replay records them.
COUNTED, REGULARISED, UNDETERMINED = "counted", "regularised", "undetermined"
NOT_JUSTIFIED, MISSING, NOT_STARTED = "not_justified", "missing", "not_started"
#: What a reading finds at the end of the delay.
PAID, UNPAID, UNKNOWN = "paid", "unpaid", "unknown"


@dataclass(frozen=True, slots=True)
class Outcome:
    """`counted` (from `date`, the acceleration's), `regularised` (`date`: the delay's last day),
    `undetermined` (`detail`: the tokens of what decides), `not_justified` (`detail`: the cause),
    `missing` (known from the tape only), `not_started` (none recorded)."""

    state: str
    date: Day | None = None
    detail: str = ""
    notes: tuple[tuple[str, Day | None, str], ...] = ()  # (code, date, detail) of the loan
    #: the acceleration read (M3b-4 review round 1, UI-1): the one counted, never another of its day
    event_id: str = ""


@dataclass(frozen=True, slots=True)
class Uncertain:
    """One input read several ways: its token (what decides) and, per reading, the cash list it
    gives (`variants`)."""

    token: str
    kind: str  # payment_date | payment_pending | payment_taken_back
    cash_id: str = ""
    pending: PendingMoney | None = None
    days: tuple[date, ...] = ()

    def variants(self, cash: Sequence[CashEvent]) -> list[list[CashEvent]]:
        if self.kind == "payment_date":  # at the earlier date (as the replay), then at the later
            later = max(self.days)
            return [
                list(cash),
                [replace(c, date=later) if c.id == self.cash_id else c for c in cash],
            ]
        if self.kind == "payment_taken_back":  # never allocated (as the replay), then allocated
            live = [
                replace(c, returned_on=None, undone_on=None) if c.id == self.cash_id else c
                for c in cash
            ]
            return [list(cash), live]
        assert self.pending is not None  # noqa: S101 - payment_pending carries its money
        p = self.pending
        return [list(cash)] + [
            [*cash, CashEvent(f"pending:{p.id}:{d.isoformat()}", d, p.amount_minor, order="~")]
            for d in p.days()
        ]


def moves(cash: Sequence[CashEvent]) -> dict[str, list[CashEvent]]:
    """Each bank payment's allocations on the file, in the order they were posted."""
    out: dict[str, list[CashEvent]] = {}
    for c in sorted(cash, key=lambda c: (c.order, c.id)):
        if c.kind == "payment" and c.payment_id is not None:
            out.setdefault(c.payment_id, []).append(c)
    return out


def moved(entries: Sequence[CashEvent]) -> list[date]:
    """The days a payment was moved: each désimputation followed by another allocation of it."""
    return [
        c.undone_on
        for i, c in enumerate(entries)
        if c.undone_on is not None and i + 1 < len(entries)
    ]


def _moves_bound(cash: Sequence[CashEvent], last: date, *, several_loans: bool) -> Outcome | None:
    """A payment moved by the delay's last day: beyond `BOUND` moves, or in a file of several
    loans, undetermined (claims less)."""
    for entries in moves(cash).values():
        days = moved(entries)
        if not days or min(c.date for c in entries) > last:
            continue
        if len(days) > BOUND:
            first = min(c.days()[0] for c in entries)
            return Outcome(UNDETERMINED, detail=f"payment_moves_beyond_three:{first.isoformat()}")
        if several_loans:
            return Outcome(UNDETERMINED, detail="several_loans_taken_back")
    return None


def uncertain(
    cash: Sequence[CashEvent],
    pending: Sequence[PendingMoney],
    last: date,
    *,
    several_loans: bool,
) -> list[Uncertain] | Outcome:
    """The inputs a delay ending on `last` reads both ways, or the outcome a bound gives first."""
    bound = _moves_bound(cash, last, several_loans=several_loans)
    if bound is not None:
        return bound
    out: list[Uncertain] = []
    by_payment = moves(cash)
    for c in sorted(cash, key=lambda c: (c.date, c.order, c.id)):
        if c.kind != "payment":
            continue
        if c.undone_on is not None:
            if c.date > last:
                continue
            if several_loans:
                return Outcome(UNDETERMINED, detail="several_loans_taken_back")
            again = by_payment.get(c.payment_id or "", [])
            if again and again[-1] is not c and again[-1].undone_on is None:
                continue  # allocated again to the loan: its live allocation is read
            out.append(
                Uncertain(
                    f"payment_taken_back:{c.days()[0].isoformat()}", "payment_taken_back", c.id
                )
            )
            continue
        if c.booking is None or c.value is None or c.booking == c.value:
            continue
        low, high = min(c.booking, c.value), max(c.booking, c.value)
        if low <= last < high and (c.returned_on is None or c.returned_on > last):
            out.append(
                Uncertain(
                    f"payment_date:{c.booking.isoformat()}:{c.value.isoformat()}",
                    "payment_date",
                    c.id,
                    days=(low, high),
                )
            )
    dated = [p for p in pending if p.days()[0] <= last]
    if dated and several_loans:
        return Outcome(UNDETERMINED, detail="several_loans_pending")
    out += [
        Uncertain(
            f"payment_pending:{p.days()[0].isoformat()}:{p.state}", "payment_pending", pending=p
        )
        for p in sorted(dated, key=lambda p: (p.days(), p.id))
    ]
    if len(out) > BOUND:
        return Outcome(UNDETERMINED, detail=f"payments_beyond_three:{len(out)}")
    return out


def readings(cash: Sequence[CashEvent], inputs: Sequence[Uncertain]) -> Iterator[list[CashEvent]]:
    """Every reading: each uncertain input taken each of its ways (≤ 3^BOUND cash lists)."""
    if not inputs:
        yield list(cash)
        return
    for choice in product(*(range(len(u.variants(cash))) for u in inputs)):
        current = list(cash)
        for u, k in zip(inputs, choice, strict=True):
            current = u.variants(current)[k]
        yield current


def in_time(cash: Sequence[CashEvent], last: date) -> list[CashEvent]:
    """The money there on `last`, a delay's last day, which the replay reads then, or at our
    servicing start when it is later (M3b-4 review round 11): each payment made by then (`date`,
    its own: `CashEvent.made_on`), never one made after it. A bank return after it leaves the
    payment there — the ledger dates it our start at the earliest for a payment booked before it,
    so the file does not say it came by then: read there, claiming less —, whole: what is left of
    it allocated again is the same money, never read twice. A désimputation is no return: its two
    readings are `Uncertain.variants`."""
    by_then = [c for c in cash if c.date <= last]
    whole: dict[str, str] = {}  # by payment, its first allocation returned after `last`
    for c in sorted(by_then, key=lambda c: (c.order, c.id)):
        if c.undone_on is None and c.returned_on is not None and c.returned_on > last:
            whole.setdefault(c.payment_id or c.id, c.id)
    return [
        replace(c, returned_on=None) if (c.payment_id or c.id) in whole else c
        for c in by_then
        if whole.get(c.payment_id or c.id, c.id) == c.id
    ]


def combine(
    found: Sequence[str], inputs: Sequence[Uncertain], acceleration: date, last: date
) -> Outcome:
    """The outcome every reading gives, else undetermined with what decides."""
    if found and all(x == UNPAID for x in found):
        return Outcome(COUNTED, acceleration)
    if found and all(x == PAID for x in found):
        return Outcome(REGULARISED, last)
    tokens = [u.token for u in inputs]
    if UNKNOWN in found:
        tokens.append(f"before_servicing_start:{last.isoformat()}")
    return Outcome(UNDETERMINED, detail=",".join(tokens))


__all__ = [
    "BOUND",
    "COUNTED",
    "MISSING",
    "NOT_JUSTIFIED",
    "NOT_STARTED",
    "PAID",
    "REGULARISED",
    "UNDETERMINED",
    "UNKNOWN",
    "UNPAID",
    "Outcome",
    "Uncertain",
    "combine",
    "in_time",
    "moved",
    "moves",
    "readings",
    "uncertain",
]
