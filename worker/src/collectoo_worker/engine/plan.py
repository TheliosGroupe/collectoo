"""The plan (design §9.1, §9.3, §9.4 (d), §10.2; plan docs/design/m3a-4-plan.md §3). Pure: it
compares a replay's target with the live entries and says what to reverse and what to post. Its
restatements of allocations are M3c-2's: M3c-1 posts the engine's own entries (`engine.posting`),
whose lines and parts come from here (`accruals`, `engine_entries`).

* **Target entries**, keyed by what they are: an `accrual` at each posting date p holding, per
  (item, interest component), the engine's amount for the days before p less what the previous
  posting date held (a segment still open at p counts `round(exact[a, p))`, design §8.4), with the
  parts of the engine's lines it books (`Part`, plan docs/design/m3c-1-plan.md §4.2); a `charge`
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

from bisect import bisect_left, bisect_right
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import date

from collectoo_worker.engine.daycount import day_count
from collectoo_worker.engine.facts import Day
from collectoo_worker.engine.numbers import segment_amount
from collectoo_worker.engine.replay import Replay, SegmentLine

_KIND_RANK = {"accrual": 0, "charge": 1, "capitalisation": 2, "allocation": 3, "return": 4}


@dataclass(frozen=True, slots=True)
class EntryLine:
    item_id: str
    component: str
    amount_minor: int


INTEREST, SCHEDULE = "interest", "schedule"


@dataclass(frozen=True, slots=True)
class Part:
    """What one accrual books of one of the engine's lines (`private.accrual_segment`; plan
    docs/design/m3c-1-plan.md §4.2). An `interest` part: the days [`posted_from`, `posted_to`) of
    the segment that starts on `seg_from`, `days` of them by its `day_count`; `cum_minor` is what
    the segment holds once the part is booked, rounded once from its first day, so the parts of a
    segment add up to it. `seg_to` is None while the segment runs at the entry's date, or ends on
    the calculation date (the replay cuts it there every day). A `schedule` part: the interest of
    the instalment `seq` due on `due_on`, and no day. Never worth 0,00: what rounds to nothing waits
    for the next entry, whose part goes back to its first day. `carried_from`: the reversed entry
    the part was booked by, when it is carried on as it was (`engine.posting`)."""

    item_id: str
    component: str
    kind: str
    rule_id: str
    amount_minor: int
    kept: bool
    refs: tuple[str, ...]
    seg_from: Day | None = None
    seg_to: Day | None = None
    posted_from: Day | None = None
    posted_to: Day | None = None
    base_minor: int | None = None
    rate_micro: int | None = None
    rate_rows: tuple[str, ...] = ()
    day_count: str | None = None
    basis: int | None = None
    days: int | None = None
    cum_minor: int | None = None
    due_on: Day | None = None
    seq: int | None = None
    carried_from: str = ""


@dataclass(frozen=True, slots=True)
class Entry:
    kind: str
    date: date
    key: str
    lines: tuple[EntryLine, ...]
    id: str = ""
    parts: tuple[Part, ...] = ()  # an accrual's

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


def _segment_to(x: SegmentLine, day: date) -> int:
    """round(exact[start, day)) of the engine's line `x`, its whole amount once it ended."""
    if day >= x.end:
        return x.amount_minor
    return segment_amount(x.base_minor, x.rate_micro, day_count(x.start, day, x.day_count), x.basis)


def accruals(r: Replay, dates: Sequence[date]) -> dict[date, list[Part]]:
    """What an accrual dated on each of `dates` (sorted, no duplicate) books: of each of the
    engine's lines, its interest for the days before that date less what the earlier dates hold; and
    the schedule interest due since the date before, on that date included."""
    out: dict[date, list[Part]] = {p: [] for p in dates}
    for x in r.lines:
        since, booked = x.start, 0
        for p in dates[bisect_right(dates, x.start) :]:
            cum = _segment_to(x, p)
            if cum > booked:
                to = min(p, x.end)
                out[p].append(
                    Part(
                        item_id=x.item_id,
                        component=x.component,
                        kind=INTEREST,
                        rule_id=x.rule_id,
                        amount_minor=cum - booked,
                        kept=x.kept,
                        refs=x.refs,
                        seg_from=x.start,
                        seg_to=x.end if x.end <= p and x.end < r.through else None,
                        posted_from=since,
                        posted_to=to,
                        base_minor=x.base_minor,
                        rate_micro=x.rate_micro,
                        rate_rows=x.rate_rows,
                        day_count=x.day_count,
                        basis=x.basis,
                        days=day_count(since, to, x.day_count),
                        cum_minor=cum,
                    )
                )
                since, booked = to, cum
            if x.end <= p:
                break
    for pt in r.schedule_interest:
        n = bisect_left(dates, pt.date)
        if n < len(dates) and pt.amount_minor > 0:
            out[dates[n]].append(
                Part(
                    item_id=pt.item_id,
                    component=pt.component,
                    kind=SCHEDULE,
                    rule_id=pt.rule_id,
                    amount_minor=pt.amount_minor,
                    kept=pt.kept,
                    refs=pt.refs,
                    due_on=pt.date,
                    seq=pt.seq,
                )
            )
    return out


def accrual(day: date, parts: Iterable[Part]) -> Entry:
    """The accrual that books `parts` on `day`, one line per receivable."""
    booked = tuple(sorted(parts, key=part_order))
    lines = _lines((x.item_id, x.component, x.amount_minor) for x in booked)
    return Entry("accrual", day, "accrual", lines, parts=booked)


def capitalisation(item_id: str, day: date, moves: Iterable[tuple[str, int]]) -> Entry:
    """The entry that moves these amounts of an item's interest, by component, to its capitalised
    interest."""
    taken = list(moves)
    total = sum(amount for _component, amount in taken)
    lines = [(item_id, component, -amount) for component, amount in taken]
    return Entry(
        "capitalisation",
        day,
        f"capitalisation:{item_id}",
        _lines([*lines, (item_id, "capitalised_interest", total)]),
    )


def part_order(x: Part) -> tuple[str, str, date, str, int, str]:
    """Per receivable, the oldest day first."""
    first = x.posted_from or x.due_on or date.min
    return (x.item_id, x.component, first, x.kind, x.seq or 0, x.rule_id)


def engine_entries(
    r: Replay, dates: Sequence[date], *, before: date | None = None
) -> tuple[Entry, ...]:
    """The engine's own entries, no allocation: an accrual on each of `dates` that books something,
    each charge not held and each capitalisation at its own date — those from the day `before` on
    left out, when it is given."""
    out = [accrual(p, parts) for p, parts in accruals(r, dates).items() if parts]
    for c in r.charges:
        charged = _lines([(c.item_id, c.component, c.amount_minor)])
        if not c.held and charged:  # never an entry without lines (M3b-4 review round 1, ENG-6)
            out.append(Entry("charge", c.date, f"charge:{c.rule_id}:{c.item_id}", charged))
    out += [capitalisation(k.item_id, k.date, k.moves) for k in r.capitalisations]
    kept = (e for e in out if before is None or e.kind == "accrual" or e.date < before)
    return tuple(sorted(kept, key=entry_order))


def target_entries(r: Replay) -> tuple[Entry, ...]:
    out = list(engine_entries(r, r.posting_dates))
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
    return tuple(sorted(out, key=entry_order))


def entry_order(e: Entry) -> tuple[int, date, int, str]:
    """The engine's entries in date order, then the allocations (design §9.4 (d))."""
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
    return Plan(
        tuple(cash_rev + engine_rev), tuple(sorted(postings, key=entry_order)), tuple(review)
    )


def apply(posted: Sequence[Entry], p: Plan, *, run_id: str) -> tuple[Entry, ...]:
    """What the ledger holds once the plan is posted: each reversal cancels its entry at the entry's
    own date (so both leave the balances), and the new entries are numbered by the run."""
    gone = {e.ident for e in p.reversals}
    kept = [e for e in posted if e.ident not in gone]
    new = [replace(e, id=f"{run_id}:{n}") for n, e in enumerate(p.postings, 1)]
    return tuple(sorted([*kept, *new], key=entry_order))
