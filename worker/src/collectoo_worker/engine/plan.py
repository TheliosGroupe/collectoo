"""The plan (design §9.1, §9.3, §9.4 (d), §10.2; plan docs/design/m3a-4-plan.md §3). Pure: it
compares a replay's target with the live entries and says what to reverse and what to post; posting
is M3c-1's.

* **Target entries**, keyed by what they are: an `accrual` at each posting date p holding, per
  (item, interest component), the engine's amount for the days before p less what the previous
  posting date held (a segment still open at p counts `round(exact[a, p))`, design §8.4); a `charge`
  per charge (its rule and item) at its date; a `capitalisation` per item at its date; an
  `allocation` per cash event at its date and a `return` at a return's date.
* **Compare**: an entry whose lines equal the target's stays (even when an earlier one changed,
  design §9.3); any other is reversed at its own date and the target posted at its date. Zero lines
  post nothing. Hashes are never compared, so an inputs-hash change with equal lines plans nothing.
* **Restatements**: an allocation whose lines change is restated at its date; automatically only
  when its cash total is unchanged (design §10.2), otherwise `review` names it and the plan is not
  automatic — an allocation the target empties (the whole payment a remainder) included.
* **Order** (§9.4 (d)): reversals of allocations latest first, reversals of engine entries, new
  engine entries in date order, new allocations in date order.
* A file blocked as a whole plans nothing; past a hors-calcul date, allocations are not the
  engine's."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import date

from collectoo_worker.engine.daycount import day_count
from collectoo_worker.engine.facts import Day
from collectoo_worker.engine.numbers import segment_amount
from collectoo_worker.engine.replay import Replay

_KIND_RANK = {"accrual": 0, "charge": 1, "capitalisation": 2, "allocation": 3, "return": 4}


@dataclass(frozen=True, slots=True)
class EntryLine:
    item_id: str
    component: str
    amount_minor: int


@dataclass(frozen=True, slots=True)
class Entry:
    kind: str
    date: date
    key: str
    lines: tuple[EntryLine, ...]
    id: str = ""

    @property
    def ident(self) -> tuple[str, Day, str]:
        return (self.kind, self.date, self.key)


@dataclass(frozen=True, slots=True)
class Plan:
    reversals: tuple[Entry, ...]
    postings: tuple[Entry, ...]
    review: tuple[str, ...]

    @property
    def is_empty(self) -> bool:
        return not self.reversals and not self.postings

    @property
    def automatic(self) -> bool:
        return not self.review


def _lines(pairs: Iterable[tuple[str, str, int]]) -> tuple[EntryLine, ...]:
    total: dict[tuple[str, str], int] = {}
    for item, component, amount in pairs:
        total[(item, component)] = total.get((item, component), 0) + amount
    return tuple(EntryLine(i, c, a) for (i, c), a in sorted(total.items()) if a != 0)


def _accrued(r: Replay, p: date) -> dict[tuple[str, str], int]:
    """Per (item, component): the engine's interest for the days before p, and the schedule interest
    due on or before p."""
    out: dict[tuple[str, str], int] = {}
    for x in r.lines:
        if x.start >= p:
            continue
        amount = x.amount_minor
        if x.end > p:
            amount = segment_amount(
                x.base_minor, x.rate_micro, day_count(x.start, p, x.day_count), x.basis
            )
        key = (x.item_id, x.component)
        out[key] = out.get(key, 0) + amount
    for pt in r.schedule_interest:
        if pt.date <= p:
            key = (pt.item_id, pt.component)
            out[key] = out.get(key, 0) + pt.amount_minor
    return out


def target_entries(r: Replay) -> tuple[Entry, ...]:
    out: list[Entry] = []
    previous: dict[tuple[str, str], int] = {}
    for p in r.posting_dates:
        cum = _accrued(r, p)
        lines = _lines((i, c, v - previous.get((i, c), 0)) for (i, c), v in cum.items())
        if lines:
            out.append(Entry("accrual", p, "accrual", lines))
        previous = cum
    for c in r.charges:
        if not c.held:
            out.append(
                Entry(
                    "charge",
                    c.date,
                    f"charge:{c.rule_id}:{c.item_id}",
                    _lines([(c.item_id, c.component, c.amount_minor)]),
                )
            )
    for k in r.capitalisations:
        moves = [(k.item_id, comp, -amount) for comp, amount in k.moves]
        lines = _lines([*moves, (k.item_id, "capitalised_interest", k.amount_minor)])
        out.append(Entry("capitalisation", k.date, f"capitalisation:{k.item_id}", lines))
    for cash in r.cash:
        taken = _lines((x.item_id, x.component, -x.amount_minor) for x in cash.lines)
        if not taken:
            continue  # nothing allocated on the file: no entry (a whole overpayment)
        out.append(Entry("allocation", cash.date, f"allocation:{cash.cash_id}", taken))
        if cash.returned_on is not None and cash.returned_on <= r.through:
            back = _lines((x.item_id, x.component, x.amount_minor) for x in cash.lines)
            out.append(
                Entry("return", max(cash.returned_on, cash.date), f"return:{cash.cash_id}", back)
            )
    return tuple(sorted(out, key=_order))


def _order(e: Entry) -> tuple[int, date, int, str]:
    cash = e.kind in ("allocation", "return")
    return (1 if cash else 0, e.date, _KIND_RANK[e.kind], e.key)


def in_scope(r: Replay, e: Entry) -> bool:
    """Whether an entry is the engine's to plan: every engine entry; an allocation or a return only
    before a hors-calcul date (after it, payments are allocated on the ledger as it stands)."""
    if e.kind in ("allocation", "return") and r.frozen_from is not None:
        return e.date < r.frozen_from
    return True


def _cash_totals(entries: Iterable[Entry]) -> dict[str, int]:
    out: dict[str, int] = {}
    for e in entries:
        if e.kind == "allocation":
            out[e.key] = out.get(e.key, 0) + sum(x.amount_minor for x in e.lines)
    return out


def _review(target: Iterable[Entry], live: Iterable[Entry]) -> tuple[str, ...]:
    """The live allocations whose cash total the target changes (design §10.2), an allocation the
    target no longer has counting as zero (the whole payment becomes a remainder); a new
    allocation restates nothing."""
    wanted = _cash_totals(target)
    return tuple(
        sorted(
            key.split(":", 1)[1]
            for key, total in _cash_totals(live).items()
            if wanted.get(key, 0) != total
        )
    )


def plan(r: Replay, posted: Sequence[Entry]) -> Plan:
    if not r.computable:
        return Plan((), (), ())
    target = {e.ident: e for e in target_entries(r)}
    live = {e.ident: e for e in posted if in_scope(r, e)}
    reversals = [e for k, e in live.items() if k not in target or target[k].lines != e.lines]
    postings = [e for k, e in target.items() if k not in live or live[k].lines != e.lines]
    review = _review(target.values(), live.values())
    cash_rev = sorted(
        (e for e in reversals if e.kind in ("allocation", "return")),
        key=lambda e: (e.date, _KIND_RANK[e.kind]),
        reverse=True,
    )
    engine_rev = sorted(
        (e for e in reversals if e.kind not in ("allocation", "return")),
        key=lambda e: (e.date, _KIND_RANK[e.kind]),
        reverse=True,
    )
    return Plan(tuple(cash_rev + engine_rev), tuple(sorted(postings, key=_order)), tuple(review))


def apply(posted: Sequence[Entry], p: Plan, *, run_id: str) -> tuple[Entry, ...]:
    """What the ledger holds once the plan is posted: each reversal cancels its entry at the entry's
    own date (so both leave the balances), and the new entries are numbered by the run."""
    gone = {e.ident for e in p.reversals}
    kept = [e for e in posted if e.ident not in gone]
    new = [replace(e, id=f"{run_id}:{n}") for n, e in enumerate(p.postings, 1)]
    return tuple(sorted([*kept, *new], key=_order))
