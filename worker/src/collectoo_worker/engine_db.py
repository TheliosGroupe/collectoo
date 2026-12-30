"""The engine's facts from the database (M3b-1; plan docs/design/m3b-1-plan.md §5; design §5.2,
§8.1). I/O, outside the pure package `collectoo_worker.engine`: for up to a few thousand files at
once, set-based reads keyed by the files (one statement per table, never one per file), mapped to
`engine.facts.Facts` and the pack versions from `private.rule_pack_version`.

It never guesses. What it cannot map blocks the file with a named reason (`Block`), and the replay
is not run:

* `pack_version_missing`: the file's claim type and regime have no committed pack version;
* `pack_content_mismatch`: a stored version whose content does not hash to its `compute_sha256`;
* `ledger_unsupported`: an engine entry (posting is M3c-1) or an entry type on the file's
  receivables that is not mapped below, or a reversal of an allocation that is neither
  « désimputer » (`unalloc:`) nor a bank return (`return:`) (M3b-1 follow-up);
* `creditor_terms_differ`: two invoices of the file under two different CGV clauses (design §2.2 #5:
  the clause is per invoice issue date; the engine reads one per file);
* `invoice_issue_date_missing`: an invoice without its issue date while the client has CGV terms
  (which version applies is unknown);
* `claim_policy_item_scope`, `contract_terms_item_scope`: a claim policy or contract terms of one
  item (the engine reads them per file);
* `legal_date_missing`: a surendettement or collective-proceeding hold without its legal date
  (`private.engine_state`, M3a-3).

The mapping (plan §5):

* servicing start = the first ownership day; owners: category « autres cas » (`other`) when the
  owner's billing identity is professional (M2c founder #13), none otherwise (the legal rate is then
  blocked by the engine, never assumed). Under a mandate (`mandate_amicable`) the client is the
  creditor since the claim arose (no assignment), so its first period reaches back to the file's
  earliest invoice date: the pre-cut-off days a claim policy asks for (design §8.5) have a creditor.
* the receivables' postings (book `debtor_receivable`): an opening or a correction → `Delta`; an
  allocation → a payment (`CashEvent`, its amount what it allocated to the file, its designation
  and policy as `private.allocation_plan` stored them, ordered by when it was posted); a direct
  payment's correction (`source_type = 'direct_payment'`) → a direct payment; a netting → a netting
  with its own lines (OQ-68); a reversal of a payment or a netting → its return at the reversal's
  date, of an opening or a correction → the opposite delta at the reversal's date.
* (M3b-1 follow-up, plan docs/design/m3b-1-followup-plan.md §2 and §10; brief B4; founder question
  25, default corrected 2026-12-04; OQ-62) the facts keep every allocation at its ledger date (the
  booking-date reading, the reference). When an allocation the ledger dated at its payment's
  booking date, posted before the payment's first bank return of an allocation and not
  « désimputée », would be counted earlier at the payment's value date (never before our servicing
  start), `Loaded.earlier` holds the same facts with each such allocation at that value date (the
  earlier-date reading, as `private.encaissement_date`), for every pack, and `Loaded.moved` those
  payments: the job uses that reading only if it claims no more on the calculation date (review
  rounds 5 and 6, `value_dates.choose`). Any other allocation keeps its ledger date in both (our
  servicing start; a new allocation dated by a return; one posted after a bank return on the
  booking day: the money returned is never read twice; a désimputée one, never allocated). A
  reversal « désimputer » (`unalloc:`, at the allocation's own date) or a bank return (`return:`)
  returns the allocation at its date. `cash_days` is the pure mapping. Each allocation carries its
  payment's own two dates in both readings (`CashEvent.booking`, `value`), by which the card names
  a payment a file hors calcul does not impute (`CashEvent.days`, M3b-4 review round 10).
* events (live and voided: the replay drops both), holds (Paris dates of start and end), the
  current contract terms of the file, the client's CGV clause by invoice issue date (a portfolio's
  own terms before the client's), the claim-policy versions of the most specific scope from its
  first version (the broader scope's before it), the debtor's `public_body`.
* (M3b-3, plan docs/design/m3b-3-plan.md §4, §5.3, §5.4) each loan's schedule: its latest imported
  version (`schedule_line`), else, for a file of one loan, the schedule its contract terms rebuild
  (`engine.schedule.from_terms`; a recorded instalment the rebuild does not give blocks the file,
  `schedule_mismatch`); which facts that may replace it (`replay.REPLACEMENTS`: a rescheduling, a
  consumer loan's surendettement plan or measures) were recorded since it was imported
  (`Facts.since_import`). The money pending on the files of the packs whose acceleration reads a
  notice (`private.pack_reads_pending`): one keyed read for the batch (`_pending`). A bank
  payment's allocations carry the payment, its two dates and the Paris day a « désimputation » took
  one back (`CashEvent.payment_id`, `booking`, `value`, `undone_on`: the notice readings, brief B2).
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

import psycopg

from collectoo_worker import rate_tables
from collectoo_worker.engine import schedule as sched
from collectoo_worker.engine import value_dates
from collectoo_worker.engine.facts import (
    CashEvent,
    ClaimPolicy,
    CreditorTerms,
    Delta,
    Event,
    Facts,
    Hold,
    Item,
    OwnerPeriod,
    PendingMoney,
    ScheduleLine,
)
from collectoo_worker.engine.packs import COMPONENTS, Pack, canonical_json, compute_view, sha256
from collectoo_worker.engine.rates import RateBook
from collectoo_worker.engine.replay import REPLACEMENTS
from collectoo_worker.engine.rules import concerns
from collectoo_worker.engine.value_dates import Earlier

Conn = psycopg.Connection[Any]
PARIS = ZoneInfo("Europe/Paris")
#: Entry types of the engine itself (M3c-1 posts them; this slice maps none).
ENGINE_ENTRIES = frozenset({"accrual", "charge", "capitalisation"})
FAMILIES = ("principal", "interest", "indemnity", "other")
#: The reversals of an allocation the loader reads (every `ledger_reverse` call site of an
#: allocation: `public.reverse_allocation` and the bank return of `private.debit_post_rows`).
UNALLOCATED, RETURNED = "unalloc:", "return:"


@dataclass(frozen=True, slots=True)
class Block:
    reason: str
    detail: str = ""
    item_id: str | None = None


@dataclass(frozen=True)
class Loaded:
    """One file: its facts and packs for the replay, what blocks it, and the ledger's figures at
    `as_of` by family (principal, interest, indemnity, other). `facts` reads every payment at its
    ledger date (the booking-date reading); `earlier`, when some payment would be counted before its
    booking date, reads each such payment at its value date, and `moved` names those payments
    (M3b-1 follow-up review rounds 5 and 6, `value_dates.choose`)."""

    account_id: str
    organization_id: str
    pack_code: str | None
    facts: Facts | None
    packs: tuple[Pack, ...]
    blocked: tuple[Block, ...]
    ledger: Mapping[str, int] = field(default_factory=dict)
    earlier: Facts | None = None
    moved: tuple[Earlier, ...] = ()


@dataclass
class LedgerEntry:
    """An entry on the file's receivables: its `effective_date` (`day`), its payment and, for a
    reversal, its idempotency key (`key`)."""

    id: str
    type: str
    day: date
    posted_at: datetime
    source_type: str | None
    reverses: str | None
    lines: list[tuple[str, str, int]] = field(default_factory=list)  # item, component, amount
    payment_id: str | None = None
    key: str | None = None


@dataclass(frozen=True, slots=True)
class PaymentDates:
    """A bank payment's dates (`public.payment`) and when the first bank return of one of its
    allocations was posted, on any file (None: none)."""

    booking: date
    value: date | None
    first_return: datetime | None = None


@dataclass(frozen=True)
class CashDays:
    """`cash_days`: each allocation the earlier-date reading counts at its payment's value date
    (that date); each reversed allocation, netting or direct payment's return day; the reversals of
    an allocation the loader cannot date (the file is blocked); per payment so counted earlier, its
    `value_dates.Earlier` (the card's note); the allocations posted after a bank return of their
    payment (`CashEvent.again`); per reversed entry, the posting order of the entry that reversed it
    (`CashEvent.ended`)."""

    earlier: dict[str, date]
    returned: dict[str, date]
    unread: tuple[str, ...]
    moved: dict[str, Earlier]
    again: frozenset[str] = frozenset()
    ended: dict[str, str] = field(default_factory=dict)


def _posted(at: datetime, entry: object) -> str:
    return f"{at.isoformat()} {entry}"


def cash_order(entry: LedgerEntry) -> str:
    """An entry's cash order on its day (`CashEvent.order`, the replay's sort after the day): its
    posting time, then its id."""
    return _posted(entry.posted_at, entry.id)


def cash_days(
    entries: Mapping[str, LedgerEntry],
    payments: Mapping[str, PaymentDates],
    start: date | None = None,
) -> CashDays:
    """The dates the engine reads one file's cash at (pure; plan docs/design/m3b-1-followup-plan.md
    §2, §10). Every allocation keeps its ledger date in the booking-date reading. The earlier-date
    reading counts an allocation at its payment's value date when the ledger dated it at the
    payment's booking date (its `at = max(booking, servicing start, not_before)` was the booking
    date), posted before the payment's first bank return of an allocation (one made after a return
    on the booking day keeps it: the money returned is never read twice), not « désimputée »
    (`unalloc:`: never allocated, it takes nothing either way), and that value date counts it
    before its booking date, from our servicing start `start` (`value_dates.earlier`: the replay
    counts no cash before it). A reversal of an allocation « désimputer » (`unalloc:`, dated by the
    ledger at the allocation's own date) or a bank return (`return:`, on or after the booking)
    returns it at its date; any other reversal of an allocation is reported (`unread`), never
    guessed; a netting's or a direct payment's reversal returns it at its date."""
    reversal = {
        x.reverses: x for x in entries.values() if x.type == "reversal" and x.reverses is not None
    }
    earlier: dict[str, date] = {}
    moved: dict[str, Earlier] = {}
    again: set[str] = set()
    for e in sorted(entries.values(), key=cash_order):
        payment = payments.get(e.payment_id or "")
        if e.type != "allocation" or payment is None:
            continue
        if payment.first_return is not None and e.posted_at >= payment.first_return:
            again.add(e.id)
            continue
        if e.day != payment.booking:
            continue
        back = reversal.get(e.id)
        if back is not None and (back.key or "").startswith(UNALLOCATED):
            continue
        why = value_dates.earlier(e.day, payment.value, start)
        if why is not None:
            earlier[e.id] = why.value
            moved.setdefault(e.payment_id or "", why)
    returned: dict[str, date] = {}
    unread: list[str] = []
    for r in reversal.values():
        target = entries.get(r.reverses or "")
        if (
            target is None
            or target.type != "allocation"
            or (r.key or "").startswith((UNALLOCATED, RETURNED))
        ):
            returned[r.reverses or ""] = r.day
        else:
            unread.append(r.id)
    ended = {target: cash_order(r) for target, r in reversal.items()}
    return CashDays(earlier, returned, tuple(sorted(unread)), moved, frozenset(again), ended)


def book(conn: Conn) -> RateBook:
    """The rates as `public.rate_value` holds them, with their recording times."""
    return RateBook(rate_tables.fetch_rows(conn))


def _paris(ts: datetime | None) -> date | None:
    return None if ts is None else ts.astimezone(PARIS).date()


def family(component: str) -> str:
    f = COMPONENTS.get(component, "unclassified")
    return f if f in ("principal", "interest", "indemnity") else "other"


def load_packs(conn: Conn, codes: Iterable[str]) -> dict[str, tuple[list[Pack], list[str]]]:
    """Each code's versions rebuilt from `private.rule_pack_version`, and the versions whose stored
    content does not hash to their `compute_sha256` (never replayed)."""
    out: dict[str, tuple[list[Pack], list[str]]] = {}
    rows = conn.execute(
        """select v.pack_code, r.claim_type_code, r.legal_regime, r.label_fr, v.effective_from,
                  v.revision, v.applies_by, v.content, v.compute_sha256, v.document_sha256,
                  v.indices, v.components, v.source_path
           from private.rule_pack_version v join private.rule_pack r on r.code = v.pack_code
           where v.pack_code = any(%s) order by v.pack_code, v.effective_from, v.revision""",
        (sorted(set(codes)),),
    ).fetchall()
    for r in rows:
        good, bad = out.setdefault(str(r[0]), ([], []))
        content: dict[str, Any] = dict(r[7])
        if sha256(canonical_json(compute_view(content))) != r[8]:
            bad.append(f"{r[0]} {r[4].isoformat()} r{r[5]}")
            continue
        good.append(
            Pack(
                code=str(r[0]),
                claim_type=str(r[1]),
                legal_regime=str(r[2]),
                label_fr=str(r[3]),
                effective_from=r[4],
                revision=int(r[5]),
                applies_by=str(r[6]),
                content=content,
                compute_sha256=str(r[8]),
                document_sha256=str(r[9]),
                indices=tuple(r[10]),
                components=tuple(r[11]),
                source_path=str(r[12]),
            )
        )
    return out


class _Batch:
    """One set-based read of the files' facts."""

    def __init__(self, conn: Conn, ids: Sequence[str], as_of: date) -> None:
        self.conn = conn
        self.ids = list(ids)
        self.as_of = as_of
        self.blocks: dict[str, list[Block]] = defaultdict(list)
        self.missing: dict[str, list[tuple[str, str]]] = defaultdict(list)  # schedules, UI-6
        # when each loan's current table was imported, and each fact recorded
        self.imported: dict[str, dict[str, datetime]] = defaultdict(dict)
        self.recorded: dict[str, datetime] = {}
        self.dated: dict[str, CashDays] = {}

    def rows(self, sql: str, *args: Any) -> list[tuple[Any, ...]]:
        return self.conn.execute(sql, (self.ids, *args)).fetchall()

    def _keyed(self, sql: str, args: tuple[Any, ...]) -> list[tuple[Any, ...]]:
        """A read through its tables' keys whatever their statistics (brief B5): each table by its
        key alone in a lateral subquery (`offset 0` keeps it one), and no sequential scan — a table
        last analysed when a few files held all of it is taken for one each file owns a share of,
        and was read whole for every file of the batch (M3b-3, stacked)."""
        self.conn.execute("set local enable_seqscan = off")
        rows = self.conn.execute(sql, args).fetchall()
        self.conn.execute("set local enable_seqscan to default")
        return rows

    def run(self) -> dict[str, Loaded]:
        files = {
            str(r[0]): r
            for r in self.rows(
                """select a.id, a.organization_id, a.client_organization_id, a.portfolio_id,
                          a.legal_regime, a.currency, a.rule_pack_code, a.contract_date,
                          p.mandate_id
                   from public.account a join public.portfolio p on p.id = a.portfolio_id
                   where a.id = any(%s::uuid[])"""
            )
        }
        items = self._items()
        owners, starts, ends = self._owners(items)
        entries = self._entries()
        cash, deltas, ledger = self._ledger(entries, starts)
        events = self._events()
        holds = self._holds()
        terms = self._contract_terms()
        creditor = self._creditor_terms(files, items)
        policies = self._policies(files)
        public_body = self._public_body()
        reading = [
            a for a, f in files.items() if pending_reading(None if f[6] is None else str(f[6]))
        ]
        schedules = self._schedules(reading, items, terms)
        pending = self._pending(reading)
        self._left(cash, pending)
        self._legal_dates()
        packs = load_packs(self.conn, {str(r[6]) for r in files.values() if r[6] is not None})
        out: dict[str, Loaded] = {}
        for account, f in files.items():
            code = None if f[6] is None else str(f[6])
            good, bad = packs.get(code or "", ([], []))
            if not good:
                self.blocks[account].append(Block("pack_version_missing", code or f[4]))
            for name in bad:
                self.blocks[account].append(Block("pack_content_mismatch", name))
            facts = None
            if account in starts:
                facts = Facts(
                    account_id=account,
                    legal_regime=str(f[4]),
                    currency=str(f[5]).strip(),
                    servicing_start=starts[account],
                    servicing_end=ends.get(account),
                    contract_date=f[7],
                    items=tuple(items.get(account, ())),
                    deltas=tuple(deltas.get(account, ())),
                    cash=tuple(cash.get(account, ())),
                    events=tuple(events.get(account, ())),
                    holds=tuple(holds.get(account, ())),
                    contract_terms=terms.get(account, {}),
                    creditor_terms=creditor.get(account),
                    claim_policies=tuple(policies.get(account, ())),
                    owners=tuple(owners.get(account, ())),
                    party_public_body=public_body.get(account),
                    schedule=tuple(schedules.get(account, ())),
                    pending=tuple(pending.get(account, ())),
                    schedule_missing=tuple(self.missing.get(account, ())),
                    since_import=self._since_import(account, events.get(account, ())),
                )
            else:
                self.blocks[account].append(Block("servicing_start_missing"))
            out[account] = Loaded(
                account_id=account,
                organization_id=str(f[1]),
                pack_code=code,
                facts=facts,
                packs=tuple(good),
                blocked=tuple(dict.fromkeys(self.blocks.get(account, ()))),
                ledger=ledger.get(account, dict.fromkeys(FAMILIES, 0)),
                **self._earlier(account, facts),
            )
        return out

    def _earlier(self, account: str, facts: Facts | None) -> dict[str, Any]:
        """The file's earlier-date reading (`Loaded.earlier`, `Loaded.moved`), if some payment would
        be counted before its booking date."""
        dated = self.dated.get(account)
        if facts is None or dated is None or not dated.earlier:
            return {}
        cash = tuple(
            replace(c, date=dated.earlier[c.id]) if c.id in dated.earlier else c for c in facts.cash
        )
        return {
            "earlier": replace(facts, cash=cash),
            "moved": tuple(sorted(dated.moved.values())),
        }

    def _items(self) -> dict[str, list[Item]]:
        out: dict[str, list[Item]] = defaultdict(list)
        for r in self.rows(
            """select account_id, id, kind, due_date, issue_date from public.claim_item
               where account_id = any(%s::uuid[]) order by account_id, id"""
        ):
            out[str(r[0])].append(Item(str(r[1]), str(r[2]), r[3], r[4]))
        return out

    def _owners(
        self, items: Mapping[str, Sequence[Item]]
    ) -> tuple[dict[str, list[OwnerPeriod]], dict[str, date], dict[str, date]]:
        owners: dict[str, list[OwnerPeriod]] = defaultdict(list)
        starts: dict[str, date] = {}
        ends: dict[str, date] = {}
        last: dict[str, date | None] = {}
        for r in self.rows(
            """select o.account_id, o.valid_from, o.valid_to, o.mandate_type, b.is_professional
               from public.claim_ownership_period o
               left join public.billing_identity b on b.organization_id = o.owner_organization_id
               where o.account_id = any(%s::uuid[]) order by o.account_id, o.valid_from"""
        ):
            account, start = str(r[0]), r[1]
            first = account not in starts
            if first:
                starts[account] = start
            last[account] = r[2]
            if r[4] is not True:
                continue  # not a professional: no category assumed (the legal rate is blocked)
            if first and r[3] == "mandate_amicable":
                days = [d for i in items.get(account, ()) for d in (i.issue_date, i.due_date) if d]
                start = min([start, *days])
            owners[account].append(OwnerPeriod(start, "other"))
        for account, end in last.items():
            if end is not None:
                ends[account] = end
        return owners, starts, ends

    def _entries(self) -> dict[str, dict[str, LedgerEntry]]:
        out: dict[str, dict[str, LedgerEntry]] = defaultdict(dict)
        for r in self.rows(
            """select la.account_id, e.id, e.entry_type, e.effective_date, e.posted_at,
                      e.source_type, e.reverses_entry_id, la.claim_item_id, la.component,
                      p.amount_minor, e.payment_id,
                      case when e.entry_type = 'reversal' then e.idempotency_key end
               from public.ledger_account la
               join public.ledger_posting p on p.ledger_account_id = la.id
               join public.ledger_entry e on e.id = p.entry_id
               where la.account_id = any(%s::uuid[]) and la.book = 'debtor_receivable'
               order by la.account_id, e.effective_date, e.posted_at, e.id, p.line_no"""
        ):
            account, entry = str(r[0]), str(r[1])
            x = out[account].get(entry)
            if x is None:
                x = out[account][entry] = LedgerEntry(
                    entry,
                    str(r[2]),
                    r[3],
                    r[4],
                    r[5],
                    None if r[6] is None else str(r[6]),
                    payment_id=None if r[10] is None else str(r[10]),
                    key=r[11],
                )
            x.lines.append((str(r[7]), str(r[8]), int(r[9])))
        return out

    def _payments(
        self, entries: Mapping[str, Mapping[str, LedgerEntry]]
    ) -> dict[str, PaymentDates]:
        """The allocated payments' booking and value dates, and when the first bank return of one
        of their allocations was posted (any file): one keyed read per batch,
        `private.engine_payment_dates` (review round 1, F4: the payment by its key, its entries by
        `ledger_entry_payment_idx`, the reversed entry by its key, sequential scans off whatever the
        statistics)."""
        ids = sorted(
            {
                e.payment_id
                for es in entries.values()
                for e in es.values()
                if e.type == "allocation" and e.payment_id is not None
            }
        )
        if not ids:
            return {}
        return {
            str(r[0]): PaymentDates(r[1], r[2], r[3])
            for r in self.conn.execute(
                """select payment_id, booking_date, value_date, first_return
                   from private.engine_payment_dates(%s::uuid[])""",
                (ids,),
            ).fetchall()
        }

    def _left(
        self, cash: dict[str, list[CashEvent]], pending: dict[str, list[PendingMoney]]
    ) -> None:
        """Sets what the bank had left of each payment (`CashEvent.left`) of the files of `pending`,
        on its allocations and on what of it waits: all of it from the day it was made, less from
        each day the bank took money of it back or a refund of it was paid — its `cash_out`
        entries, which name no file when the money was allocated nowhere. A refund that came back
        unpaid (its entry reversed) is none of them: the days it left and came back are `away`, and
        an allocation posted since is of the day it did (`came`). For a payment that has such an
        entry, that waits or that was taken back (« désimputé »): of any other, all is there. Each
        table through its key in a lateral subquery (`offset 0` keeps it one; brief B5)."""
        part = {p.id for ps in pending.values() for p in ps}
        asked = dict.fromkeys(part, True)
        for c in (c for account in pending for c in cash[account] if c.payment_id is not None):
            asked[c.payment_id or ""] = asked.get(c.payment_id or "", False) or bool(c.undone_on)
        if not asked:
            return
        left: dict[str, list[tuple[date, int]]] = {}
        away: dict[str, list[tuple[date, date, int]]] = defaultdict(list)
        came: dict[str, list[tuple[str, date]]] = defaultdict(list)
        for payment, made, amount, day, gone, back, posted, entry in self._keyed(
            """select p.id, p.made, p.amount_minor, o.day, o.gone, o.back, o.posted_at, o.id
               from unnest(%s::uuid[], %s::boolean[]) v (id, open)
               cross join lateral (select q.id, q.amount_minor,
                                          least(q.booking_date, q.value_date) as made
                                   from public.payment q where q.id = v.id offset 0) p
               left join lateral (
                 select e.effective_date as day, l.gone, z.back, z.posted_at, z.id
                 from (select y.id, y.effective_date, y.entry_type from public.ledger_entry y
                       where y.payment_id = p.id offset 0) e
                 cross join lateral (
                   select sum(x.amount_minor)::bigint as gone from public.ledger_posting x
                   where x.entry_id = e.id
                     and (select a.book from public.ledger_account a
                          where a.id = x.ledger_account_id) = 'unallocated_payment'
                   offset 0) l
                 left join lateral (select r.id, r.effective_date as back, r.posted_at
                                    from public.ledger_entry r
                                    where r.reverses_entry_id = e.id offset 0) z on true
                 where e.entry_type = 'cash_out' offset 0) o on true
               where v.open or o.day is not null
               order by p.id, o.day, o.back, o.id""",
            (sorted(asked), [asked[x] for x in sorted(asked)]),
        ):
            one = str(payment)
            steps = left.setdefault(one, [(min(made, day or made), int(amount))])
            if day is not None and back is None:
                rest = steps[-1][1] - int(gone)
                if steps[1:] and steps[-1][0] == day:
                    steps.pop()  # one step a day
                steps.append((day, rest))
            elif day is not None and back > day:
                away[one].append((day, back, int(gone)))
                came[one].append((_posted(posted, entry), back))
        for account, waiting in pending.items():
            cash[account] = [
                replace(
                    c,
                    left=tuple(left.get(c.payment_id or "", ())),
                    away=tuple(away.get(c.payment_id or "", ())),
                    came=max(
                        (day for order, day in came.get(c.payment_id or "", ()) if order < c.order),
                        default=None,
                    ),
                )
                for c in cash[account]
            ]
            pending[account] = [
                replace(p, left=tuple(left.get(p.id, ())), away=tuple(away.get(p.id, ())))
                for p in waiting
            ]

    def _dated(
        self,
        account: str,
        es: Mapping[str, LedgerEntry],
        payments: Mapping[str, PaymentDates],
        start: date | None,
    ) -> CashDays:
        """`cash_days` for one file: a reversal it cannot date blocks the file."""
        dated = self.dated[account] = cash_days(es, payments, start)
        for rev in dated.unread:
            self.blocks[account].append(Block("ledger_unsupported", f"reversal {rev}"))
        return dated

    def _ledger(
        self, entries: Mapping[str, Mapping[str, LedgerEntry]], starts: Mapping[str, date]
    ) -> tuple[dict[str, list[CashEvent]], dict[str, list[Delta]], dict[str, dict[str, int]]]:
        plans = {
            str(r[0]): (r[1], r[2])
            for r in self.conn.execute(
                """select entry_id, policy, designation from private.allocation_plan
                   where entry_id = any(%s::uuid[])""",
                ([e.id for es in entries.values() for e in es.values() if e.type == "allocation"],),
            ).fetchall()
        }
        payments = self._payments(entries)
        # « désimputer »: the Paris day each allocation was taken back (brief B2)
        undone = {
            x.reverses: _paris(x.posted_at)
            for es in entries.values()
            for x in es.values()
            if x.type == "reversal" and x.reverses and (x.key or "").startswith(UNALLOCATED)
        }
        cash: dict[str, list[CashEvent]] = defaultdict(list)
        deltas: dict[str, list[Delta]] = defaultdict(list)
        ledger: dict[str, dict[str, int]] = {}
        for account, es in entries.items():
            sums = dict.fromkeys(FAMILIES, 0)
            dated = self._dated(account, es, payments, starts.get(account))
            returned = dated.returned
            for x in es.values():
                for _item, component, amount in x.lines:
                    if x.day <= self.as_of:
                        sums[family(component)] += amount
                target = es.get(x.reverses) if x.reverses is not None else None
                kind = (target.type if target is not None else "reversal") if x.reverses else x.type
                if kind in ENGINE_ENTRIES or kind not in (
                    "opening",
                    "adjustment",
                    "allocation",
                    "netting",
                ):
                    self.blocks[account].append(Block("ledger_unsupported", f"{x.type} {x.id}"))
                    continue
                if x.type == "reversal":
                    if target is not None and (
                        target.type in ("allocation", "netting")
                        or target.source_type == "direct_payment"
                    ):
                        continue  # a return, at the reversal's date (below)
                    deltas[account].extend(Delta(i, c, x.day, a, "reversal") for i, c, a in x.lines)
                    continue
                total = -sum(a for _i, _c, a in x.lines)
                order = cash_order(x)
                if x.type == "allocation":
                    policy, designation = plans.get(x.id, (None, None))
                    paid = payments.get(x.payment_id or "")
                    cash[account].append(
                        CashEvent(
                            x.id,
                            x.day,
                            total,
                            "payment",
                            designation=tuple(
                                str(i) for i in ((designation or {}).get("item_ids") or ())
                            ),
                            order=order,
                            returned_on=returned.get(x.id),
                            policy=policy,
                            payment_id=x.payment_id,
                            booking=None if paid is None else paid.booking,
                            value=None if paid is None else paid.value,
                            undone_on=undone.get(x.id),
                            again=x.id in dated.again,
                            ended=dated.ended.get(x.id, ""),
                        )
                    )
                elif x.type == "netting":
                    cash[account].append(
                        CashEvent(
                            x.id,
                            x.day,
                            total,
                            "netting",
                            order=order,
                            returned_on=returned.get(x.id),
                            lines=tuple((i, c, -a) for i, c, a in x.lines),
                        )
                    )
                elif x.source_type == "direct_payment":
                    cash[account].append(
                        CashEvent(
                            x.id,
                            x.day,
                            total,
                            "direct_payment",
                            order=order,
                            returned_on=returned.get(x.id),
                        )
                    )
                else:
                    deltas[account].extend(Delta(i, c, x.day, a, x.type) for i, c, a in x.lines)
            sums["total"] = sum(sums.values())
            ledger[account] = sums
        return cash, deltas, ledger

    def _schedules(
        self,
        files: Sequence[str],
        items: Mapping[str, Sequence[Item]],
        terms: Mapping[str, Mapping[str, Any]],
    ) -> dict[str, list[ScheduleLine]]:
        """Each loan's schedule: its latest imported version, else, for a file of one loan, the one
        its terms rebuild (plan §4). One keyed read (`schedule_line`'s primary key by file)."""
        out: dict[str, list[ScheduleLine]] = defaultdict(list)
        if not files:
            return out
        for r in self._keyed(
            # keyed whatever the statistics (brief B5): the file's lines by the primary key's
            # leading column, in a lateral subquery (`offset 0` keeps it one)
            """select v.id, l.claim_item_id, l.seq, l.due_date, l.capital_minor,
                      l.interest_minor, l.crd_after_minor, l.insurance_minor, l.recorded_at
               from unnest(%s::uuid[]) v (id)
               cross join lateral (select s.claim_item_id, max(s.schedule_version) as version
                                   from public.schedule_line s where s.account_id = v.id
                                   group by s.claim_item_id offset 0) m
               cross join lateral (select x.claim_item_id, x.seq, x.due_date, x.capital_minor,
                                          x.interest_minor, x.crd_after_minor, x.insurance_minor,
                                          x.recorded_at
                                   from public.schedule_line x
                                   where x.account_id = v.id and x.schedule_version = m.version
                                     and x.claim_item_id = m.claim_item_id offset 0) l
               order by v.id, l.claim_item_id, l.seq""",
            (list(files),),
        ):
            account, item = str(r[0]), str(r[1])
            self.imported[account][item] = r[8]
            out[account].append(
                ScheduleLine(item, int(r[2]), r[3], int(r[4]), int(r[5]), int(r[6]), int(r[7]))
            )
        for account in files:
            loans = [i for i in items.get(account, ()) if i.kind == "loan_principal"]
            missing = [i for i in loans if i.id not in self.imported[account]]
            if len(loans) != 1:
                # several loans share the file's terms: only an import tells them apart
                self.missing[account] += [(i.id, "several_loans") for i in missing]
                continue
            if not missing:
                continue
            rebuilt = sched.from_terms(loans[0].id, terms.get(account, {}))
            if isinstance(rebuilt, list):
                out[account].extend(rebuilt)
            elif rebuilt == "schedule_mismatch":
                self.blocks[account].append(Block("schedule_mismatch", "", loans[0].id))
            else:
                self.missing[account].append((loans[0].id, rebuilt))
        return out

    def _pending(self, files: Sequence[str]) -> dict[str, list[PendingMoney]]:
        """The money pending on each file (brief B3; plan §5.3), one keyed read for the batch: its
        payments matched or partially allocated (their unallocated part,
        `private.payment_positions`; not an overpayment's review), the unmatched ones it is a
        candidate for, the unallocated rest of a payment held on another file of the same debtor (a
        borrower or co-borrower of both, the same client and currency), its direct payments
        requested, and those refused at booking that ops have not classified since
        (`public.direct_payment_settlement`: « non reçu », or recorded again and booked). A
        payment's `not_before` is the ledger's (`private.post_allocations`): its last reversal
        dated after the entry it reverses, a bank return's, on any file."""
        out: dict[str, list[PendingMoney]] = {f: [] for f in files}
        if not files:
            return out
        for r in self._keyed(
            # keyed whatever the statistics (brief B5): each table read through its key in a lateral
            # subquery (`offset 0` keeps it one), by nothing else (a status, an owner: another index
            # reads as few rows where the planner knows none): the file's own, then its debtor's
            # other files
            """with f as (select a.id, a.client_organization_id, a.currency
                          from unnest(%s::uuid[]) v (id)
                          cross join lateral (select x.id, x.client_organization_id, x.currency
                                              from public.account x where x.id = v.id offset 0) a),
               co as (select distinct f.id as file, x.id as other
                      from f
                      cross join lateral (select ap.party_id from public.account_party ap
                                          where ap.account_id = f.id
                                            and ap.role in ('borrower', 'co_borrower') offset 0) ap
                      cross join lateral (select bp.account_id from public.account_party bp
                                          where bp.party_id = ap.party_id
                                            and bp.role in ('borrower', 'co_borrower')
                                            and bp.account_id <> f.id offset 0) bp
                      cross join lateral (select y.id, y.client_organization_id, y.currency
                                          from public.account y
                                          where y.id = bp.account_id offset 0) x
                      where x.client_organization_id = f.client_organization_id
                        and x.currency = f.currency),
               held as (select f.id as file, p.id, p.account_id,
                               case when f.other = f.id then p.status else 'held_other_file' end
                                 as status, p.booking_date, p.value_date
                        from (select f.id, f.id as other from f
                              union all select co.file, co.other from co) f
                        cross join lateral (select q.id, q.account_id, q.status, q.review_reason,
                                                   q.booking_date, q.value_date
                                            from public.payment q
                                            where q.account_id = f.other offset 0) p
                        where p.status in ('matched', 'partially_allocated')
                          and p.review_reason is distinct from 'overpayment'),
               paid as (select h.file, h.id, h.status, o.unallocated_minor as amount_minor,
                               h.booking_date, h.value_date
                        from held h
                        join private.payment_positions(array(select distinct k.id from held k)) o
                          on o.payment_id = h.id
                        where o.unallocated_minor > 0
                        union all
                        select c.account_id, p.id, 'unmatched_candidate', p.amount_minor,
                               p.booking_date, p.value_date
                        from unnest(%s::uuid[]) v (id)
                        cross join lateral (select m.account_id, m.payment_id
                                            from public.payment_match_candidate m
                                            where m.account_id = v.id offset 0) c
                        cross join lateral (select q.id, q.status, q.amount_minor, q.booking_date,
                                                   q.value_date
                                            from public.payment q
                                            where q.id = c.payment_id offset 0) p
                        where p.status = 'unmatched')
               select x.file, x.id, x.status, x.amount_minor, x.booking_date, x.value_date, b.day
               from paid x
               left join lateral (select max(e.effective_date) as day
                                  from (select y.effective_date, y.reverses_entry_id
                                        from public.ledger_entry y
                                        where y.payment_id = x.id offset 0) e
                                  cross join lateral (select r.effective_date
                                                      from public.ledger_entry r
                                                      where r.id = e.reverses_entry_id offset 0) r
                                  where e.effective_date > r.effective_date) b on true
               union all
               select d.account_id, d.id,
                      case d.status when 'requested' then 'direct_requested'
                                    else 'direct_refused' end,
                      d.amount_minor, d.paid_on, null::date, null::date
               from unnest(%s::uuid[]) v (id)
               cross join lateral (select r.id, r.account_id, r.status, r.amount_minor, r.paid_on
                                   from public.direct_payment r
                                   where r.account_id = v.id
                                     and r.status in ('requested', 'refused') offset 0) d
               left join lateral (select 1 as settled from public.direct_payment_settlement s
                                  where s.direct_payment_id = d.id offset 0) s on true
               where d.status = 'requested' or s.settled is null""",
            (list(files), list(files), list(files)),
        ):
            out[str(r[0])].append(PendingMoney(str(r[1]), str(r[2]), int(r[3]), *r[4:7]))
        return out

    def _events(self) -> dict[str, list[Event]]:
        out: dict[str, list[Event]] = defaultdict(list)
        for r in self.rows(
            """select account_id, id, kind, event_date, claim_item_id, details, source,
                      voids_event_id, recorded_at
               from public.account_event where account_id = any(%s::uuid[])"""
        ):
            self.recorded[str(r[1])] = r[8]
            out[str(r[0])].append(
                Event(
                    str(r[1]),
                    str(r[2]),
                    r[3],
                    None if r[4] is None else str(r[4]),
                    dict(r[5] or {}),
                    str(r[6]),
                    None if r[7] is None else str(r[7]),
                )
            )
        return out

    def _since_import(self, account: str, events: Iterable[Event]) -> tuple[tuple[str, str], ...]:
        """The facts that may replace a loan's table recorded since that table was imported, or at
        the same instant (`Facts.since_import`; claims less)."""
        return tuple(
            (item, e.id)
            for item, at in sorted(self.imported[account].items())
            for e in events
            if e.kind in REPLACEMENTS and concerns(e, item) and self.recorded[e.id] >= at
        )

    def _holds(self) -> dict[str, list[Hold]]:
        out: dict[str, list[Hold]] = defaultdict(list)
        for r in self.rows(
            """select account_id, id, kind, started_at, ended_at from public.account_hold
               where account_id = any(%s::uuid[])"""
        ):
            placed = _paris(r[3])
            assert placed is not None  # noqa: S101 - started_at is not null
            out[str(r[0])].append(Hold(str(r[1]), str(r[2]), placed, _paris(r[4])))
        return out

    def _contract_terms(self) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for r in self.rows(
            """select t.account_id, t.claim_item_id, t.terms from public.contract_terms t
               where t.account_id = any(%s::uuid[])
                 and not exists (select 1 from public.contract_terms s
                                 where s.supersedes_id = t.id)"""
        ):
            account = str(r[0])
            if r[1] is not None:
                self.blocks[account].append(Block("contract_terms_item_scope", "", str(r[1])))
                continue
            out[account] = dict(r[2])
        return out

    def _creditor_terms(
        self, files: Mapping[str, tuple[Any, ...]], items: Mapping[str, Sequence[Item]]
    ) -> dict[str, CreditorTerms]:
        b2b = {a: f for a, f in files.items() if f[4] == "commercial_b2b"}
        if not b2b:
            return {}
        heads: dict[str, list[tuple[Any, ...]]] = defaultdict(list)
        for r in self.conn.execute(
            """select t.client_organization_id, t.portfolio_id, t.applies_to_invoices_issued_from,
                      t.penalty_clause, t.cgv_rate_percent, t.cgv_legal_multiple
               from public.creditor_terms t
               where t.client_organization_id = any(%s::uuid[])
                 and not exists (select 1 from public.creditor_terms s
                                 where s.supersedes_id = t.id)""",
            (sorted({str(f[2]) for f in b2b.values()}),),
        ).fetchall():
            heads[str(r[0])].append(r)
        out: dict[str, CreditorTerms] = {}
        for account, f in b2b.items():
            versions = heads.get(str(f[2]), [])
            if not versions:
                continue
            chosen: set[CreditorTerms | None] = set()
            # the invoices' clause; a file of credit notes only (nothing accrues on them) takes the
            # clause of their issue dates, so the pack's required input is the client's own, never a
            # block
            of = [i for i in items.get(account, ()) if i.kind == "invoice"] or [
                i for i in items.get(account, ()) if i.issue_date is not None
            ]
            for item in of:
                if item.issue_date is None:
                    self.blocks[account].append(Block("invoice_issue_date_missing", "", item.id))
                    continue
                chosen.add(_terms_for(versions, f[3], item.issue_date))
            if len(chosen) > 1:
                self.blocks[account].append(Block("creditor_terms_differ"))
            elif chosen and (t := next(iter(chosen))) is not None:
                out[account] = t
        return out

    def _policies(self, files: Mapping[str, tuple[Any, ...]]) -> dict[str, list[ClaimPolicy]]:
        by_mandate: dict[str, list[tuple[Any, ...]]] = defaultdict(list)
        for r in self.conn.execute(
            """select mandate_id, portfolio_id, account_id, claim_item_id, version, effective_from,
                      claimed_components, pre_cutoff, waiver_scope
               from public.claim_policy where mandate_id = any(%s::uuid[])""",
            (sorted({str(f[8]) for f in files.values() if f[8] is not None}),),
        ).fetchall():
            by_mandate[str(r[0])].append(r)
        scope_of = {2: "account", 1: "portfolio", 0: "mandate"}
        out: dict[str, list[ClaimPolicy]] = {}
        for account, f in files.items():
            rows = [
                r
                for r in by_mandate.get(str(f[8]), ())
                if (r[1] is None or r[1] == f[3]) and (r[2] is None or str(r[2]) == account)
            ]
            if any(r[3] is not None for r in rows):
                self.blocks[account].append(Block("claim_policy_item_scope"))
                continue
            scopes: dict[int, list[tuple[Any, ...]]] = defaultdict(list)
            for r in rows:
                scopes[2 if r[2] is not None else 1 if r[1] is not None else 0].append(r)
            # the most specific scope from its first version; a broader one before it; each version
            # with its scope (a waiver from origin reaches its own scope's lower numbers and the
            # broader scopes', rules.waived_by: M3b-2 review round 7). A waiver from origin is no
            # version of its own: it never sets the day from which its scope replaces the broader
            # ones (M3b-2 review round 8; set_claim_policy dates it from its scope's first version,
            # which sets that day already, so only a row written by hand differs); and it is kept
            # WHATEVER ITS DAY: a portfolio's, dated on or after the file's own first day, still
            # lowers the mandate's versions that govern the file's days before that day (M3b-1
            # follow-up verification, second round)
            chosen: list[ClaimPolicy] = []
            cutoff: date | None = None
            for level in sorted(scopes, reverse=True):
                take = [
                    r
                    for r in scopes[level]
                    if cutoff is None or r[5] < cutoff or r[8] == "from_origin"
                ]
                chosen.extend(
                    ClaimPolicy(r[5], frozenset(r[6]), str(r[7]), r[8], int(r[4]), scope_of[level])
                    for r in take
                )
                days = [r[5] for r in take if r[8] != "from_origin"]
                if days:
                    cutoff = min(days) if cutoff is None else min(cutoff, *days)
            out[account] = chosen
        return out

    def _public_body(self) -> dict[str, bool | None]:
        out: dict[str, bool | None] = {}
        seen: dict[str, list[bool | None]] = defaultdict(list)
        for r in self.rows(
            """select ap.account_id, p.public_body from public.account_party ap
               join public.party p on p.id = ap.party_id
               where ap.account_id = any(%s::uuid[]) and ap.role in ('borrower', 'co_borrower')"""
        ):
            seen[str(r[0])].append(r[1])
        for account, values in seen.items():
            out[account] = (
                True
                if True in values
                else False
                if values and all(v is False for v in values)
                else None
            )
        return out

    def _legal_dates(self) -> None:
        for r in self.rows(
            """select account_id, status_reasons -> 'legal_date_missing' from private.engine_state
               where account_id = any(%s::uuid[]) and status_reasons ? 'legal_date_missing'"""
        ):
            self.blocks[str(r[0])].append(
                Block("legal_date_missing", ",".join(str(h) for h in (r[1] or ())))
            )


def pending_reading(code: str | None) -> bool:
    """The packs whose acceleration reads a notice, so money pending and their loans' schedules
    (= `private.pack_reads_pending`, a test compares them): the loan packs."""
    return code is not None and code.startswith(("professional_loan.", "consumer_instalment_loan."))


def _terms_for(
    versions: Sequence[tuple[Any, ...]], portfolio: Any, issued: date
) -> CreditorTerms | None:
    """The CGV clause of an invoice issued on `issued`: the portfolio's own terms when one applies,
    else the client's (the latest applying from on or before the issue date)."""
    for scope in (portfolio, None):
        applying = [v for v in versions if v[1] == scope and v[2] <= issued]
        if applying:
            v = max(applying, key=lambda x: x[2])
            return CreditorTerms(
                str(v[3]),
                None if v[4] is None else format(v[4], "f"),
                None if v[5] is None else format(v[5], "f"),
            )
    return None


def load(conn: Conn, ids: Sequence[str], *, as_of: date) -> dict[str, Loaded]:
    """The files' facts and packs (keyed by file id), read in one statement per table."""
    return _Batch(conn, [str(i) for i in ids], as_of).run()


__all__ = [
    "Block",
    "CashDays",
    "LedgerEntry",
    "Loaded",
    "PaymentDates",
    "book",
    "cash_days",
    "cash_order",
    "family",
    "load",
    "load_packs",
]
