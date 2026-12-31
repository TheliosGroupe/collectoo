"""A test-only ledger for the posting's tests (plan docs/design/m3c-1-plan.md §7): a plain list of
entries, each with its lines, never summed nor merged; a correction is a reversal at its entry's own
date. What the posting reads of it is mapped as the loader will (M3c-1 step 5); payments are
allocated by the ledger's own waterfall (M2b, `payments.allocation`) on what is booked the day they
come in, never on what the calculation would give them."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass, field, replace
from datetime import date
from typing import Any

from collectoo_worker.engine import facts as f
from collectoo_worker.engine import posting as po
from collectoo_worker.engine.packs import COMPONENTS, Pack
from collectoo_worker.engine.plan import Entry, EntryLine, Part
from collectoo_worker.engine.rates import RateBook
from collectoo_worker.engine.replay import COMPONENT_ORDER, Replay, replay
from collectoo_worker.payments import allocation as al

ENGINE_KINDS = ("accrual", "charge", "capitalisation")
MONEY_KINDS = ("payment", "direct_payment", "netting")
Line = tuple[str, str, int]


@dataclass(frozen=True)
class Row:
    """An entry of the ledger: + raises what is owed."""

    id: str
    kind: str
    day: date
    lines: tuple[Line, ...]
    reverses: str = ""
    what: str = ""  # an engine entry's key (`plan.Entry.key`)
    parts: tuple[Part, ...] = ()
    order: int = 0


@dataclass
class World:
    """One file: its facts, its ledger, and what the last posting wrote."""

    facts: f.Facts
    packs: Sequence[Pack] = field(repr=False)
    book: RateBook = field(repr=False)
    rows: list[Row] = field(default_factory=list)
    left: int = 0
    posted: po.Posted = field(default_factory=po.Posted)
    posted_through: date | None = None
    targets: tuple[po.Target, ...] = ()
    runs: int = 0
    keys: list[str] = field(default_factory=list)  # every key ever used, duplicates kept

    def __post_init__(self) -> None:
        for n, d in enumerate(self.facts.deltas):
            self._add(Row(f"open{n}", d.kind, d.date, ((d.item_id, d.component, d.amount_minor),)))

    def _add(self, row: Row) -> Row:
        row = replace(row, order=len(self.rows))
        self.rows.append(row)
        return row

    # -- money ---------------------------------------------------------------------------------

    def pay(self, name: str, day: date, amount: int, *, kind: str = "payment") -> int:
        """A payment allocated on what is booked today; what it leaves stays unallocated."""
        balances = al.FileBalances()
        items = {i.id: i for i in self.facts.items}
        for item, component in sorted({(i, c) for r in self.rows for i, c, _a in r.lines}):
            points: dict[date, int] = {}
            for r in self.rows:
                for i, c, a in r.lines:
                    if (i, c) == (item, component):
                        points[r.day] = points.get(r.day, 0) + a
            balances.add(
                al.Component(
                    item,
                    component,
                    al.Family(COMPONENTS[component]),
                    COMPONENT_ORDER[component],
                    items[item].due_date,
                    items[item].issue_date,
                ),
                points,
            )
        policy = al.Policy().for_regime(self.facts.legal_regime)
        given, _slots = balances.plan(amount, policy, (), at=day)
        self.left += given.remainder_minor
        if given.lines:
            lines = tuple((x.item_id, x.component, -x.amount_minor) for x in given.lines)
            self._add(Row(name, kind, day, lines))
        return given.remainder_minor

    def set_off(self, name: str, day: date, lines: Iterable[Line]) -> None:
        """A netting: its lines, as given (above zero, taken off)."""
        self._add(Row(name, "netting", day, tuple((i, c, -a) for i, c, a in lines)))

    def back(self, name: str, day: date) -> None:
        """The bank takes a payment back, or ops « désimputent » it (its own day)."""
        [row] = [r for r in self.rows if r.id == name]
        lines = tuple((i, c, -a) for i, c, a in row.lines)
        self._add(Row(f"back:{name}", "reversal", max(day, row.day), lines, reverses=name))

    def correct(self, day: date, line: Line) -> None:
        self._add(Row(f"adj{len(self.rows)}", "adjustment", day, (line,)))

    # -- what the loader will read ---------------------------------------------------------------

    def _undone(self) -> dict[str, date]:
        return {r.reverses: r.day for r in self.rows if r.reverses}

    def live(self) -> tuple[po.Booked, ...]:
        undone = self._undone()
        return tuple(
            po.Booked(
                Entry(
                    r.kind,
                    r.day,
                    r.what,
                    tuple(EntryLine(*x) for x in r.lines),
                    id=r.id,
                    parts=r.parts,
                ),
                r.id,
            )
            for r in self.rows
            if r.kind in ENGINE_KINDS and r.id not in undone
        )

    def ledger(self) -> po.Ledger:
        kinds = {r.id: r.kind for r in self.rows}
        moves = []
        for r in self.rows:
            if r.kind in ENGINE_KINDS or kinds.get(r.reverses) in ENGINE_KINDS:
                continue
            cash = r.reverses or (r.id if r.kind in MONEY_KINDS else "")
            moves += [po.Move(i, c, r.day, a, cash, bool(r.reverses)) for i, c, a in r.lines]
        capitalised: dict[tuple[str, str], date] = {}
        for r in self.rows:
            for i, c, a in r.lines if r.kind == "capitalisation" else ():
                if a < 0:
                    capitalised[(i, c)] = min(r.day, capitalised.get((i, c), r.day))
        return po.Ledger(self.live(), tuple(moves), self.left, capitalised)

    def known(self) -> f.Facts:
        """The file's facts with the ledger's money and corrections."""
        undone = self._undone()
        cash = tuple(
            f.CashEvent(
                r.id,
                r.day,
                -sum(a for _i, _c, a in r.lines),
                kind=r.kind,
                order=f"{r.order:06d}",
                returned_on=undone.get(r.id),
                lines=tuple((i, c, -a) for i, c, a in r.lines) if r.kind == "netting" else (),
                booking=r.day if r.kind == "payment" else None,
            )
            for r in self.rows
            if r.kind in MONEY_KINDS
        )
        deltas = tuple(
            f.Delta(i, c, r.day, a, "adjustment")
            for r in self.rows
            if r.kind == "adjustment"
            for i, c, a in r.lines
        )
        return replace(self.facts, cash=cash, deltas=(*self.facts.deltas, *deltas))

    def replayed(self, today: date) -> Replay:
        return replay(self.known(), self.packs, self.book, through=today)

    # -- the nightly -----------------------------------------------------------------------------

    def decide(
        self,
        today: date,
        *,
        r: Replay | None = None,
        blocked: bool = False,
        ledger: po.Ledger | None = None,
        **state: Any,
    ) -> po.Decision:
        """The decision of one day; `blocked`: the loader gave no calculation; `ledger`: as it gave
        it, the file's own else."""
        known = po.State(
            start=self.facts.servicing_start,
            through=today,
            legal_regime=self.facts.legal_regime,
            posted=self.posted,
            posted_through=self.posted_through,
            targets=self.targets,
            **state,
        )
        given = None if blocked else r or self.replayed(today)
        return po.decide(given, ledger or self.ledger(), known, self.facts.events)

    def post(self, decision: po.Decision) -> None:
        self.posted_through = decision.posted_through
        self.targets = deepcopy(decision.targets)  # read back, never the ledger's own parts
        if decision.plan is None:
            return
        self.runs += 1
        after = po.apply(self.live(), decision.plan, run_id=f"r{self.runs}", account_id="A")
        for b in decision.plan.reversals:
            [row] = [r for r in self.rows if r.id == b.entry.id]
            lines = tuple((i, c, -a) for i, c, a in row.lines)
            key = f"engrev:r{self.runs}:{row.id}"
            self._add(Row(key, "reversal", row.day, lines, reverses=row.id))
            self.keys.append(key)
        before = {r.id for r in self.rows}
        for b in after:
            if b.idempotency_key in before:
                continue
            e = b.entry
            lines = tuple((x.item_id, x.component, x.amount_minor) for x in e.lines)
            self._add(Row(b.idempotency_key, e.kind, e.date, lines, what=e.key, parts=e.parts))
            self.keys.append(b.idempotency_key)
        self.posted = po.posted(after)

    def night(self, today: date, **state: Any) -> po.Decision:
        """One nightly: the decision, posted."""
        decision = self.decide(today, **state)
        self.post(decision)
        return decision

    # -- naive readings --------------------------------------------------------------------------

    def booked(self) -> list[tuple[str, str, dict[str, int]]]:
        """The live engine entries: (day, kind, amounts by component), in date order."""
        out = []
        for b in self.live():
            amounts: dict[str, int] = {}
            for x in b.entry.lines:
                amounts[x.component] = amounts.get(x.component, 0) + x.amount_minor
            out.append((b.entry.date.isoformat(), b.entry.kind, amounts))
        return sorted(out, key=lambda x: (x[0], x[1]))

    def series(self, component: str) -> dict[str, int]:
        """What each live engine entry puts on `component`, by day."""
        out: dict[str, int] = {}
        for day, _kind, amounts in self.booked():
            if component in amounts:
                out[day] = out.get(day, 0) + amounts[component]
        return out

    def balance(self, component: str, day: date | None = None) -> int:
        return sum(
            a
            for r in self.rows
            if day is None or r.day <= day
            for _i, c, a in r.lines
            if c == component
        )


def changes(decision: po.Decision) -> tuple[dict[str, int], dict[str, int]]:
    """What a decision reverses and posts, by « day kind »: the entries' totals on the
    receivables."""
    if decision.plan is None:
        return {}, {}

    def by_day(entries: Iterable[Entry]) -> dict[str, int]:
        out: dict[str, int] = {}
        for e in entries:
            name = f"{e.date.isoformat()} {e.kind}"
            assert name not in out, name
            out[name] = sum(x.amount_minor for x in e.lines)
        return out

    return (
        by_day(b.entry for b in decision.plan.reversals),
        by_day(x.entry for x in decision.plan.postings),
    )


def reasons(decision: po.Decision) -> Mapping[str, int]:
    """The amounts that wait, by code."""
    out: dict[str, int] = {}
    for x in decision.reasons:
        out[x.code] = out.get(x.code, 0) + x.amount_minor
    return out
