"""The golden harness, pure part (ROADMAP M3-12; design §14.1; plan docs/design/m3a-4-plan.md §4).

A golden case (`worker/tests/golden/<claim_type>/<case>.yaml`, schema `golden-case/1`) holds a
file's inputs, the conventions it is computed under, the date of the décompte and the expected lines
— as text euros and text percent, so a case is read without a float. `parse_case` turns the parsed
YAML into the replay's facts; `compare` gives the differences, one French line each, to the cent: «
F-2026-118 late_penalty 2026-06-15→2026-07-01 : attendu 24,93, obtenu 24,92 ».

Status: `TO_VALIDATE`, or `{VALIDATED: {by, date, source}}` — the founder's only (SIGNOFF.yaml;
Claude never validates). Design §14.1 writes `{by, on, source}`: YAML 1.1 reads a plain `on` key as
a boolean, which the scan refuses, so the date's key is `date`. A case with synthetic rates (a rate
override) is never validated."""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date
from typing import Any

from collectoo_worker.engine import facts as f
from collectoo_worker.engine import schedule as sched
from collectoo_worker.engine import value_dates
from collectoo_worker.engine.daycount import Conventions
from collectoo_worker.engine.numbers import euros_minor, micro_text, minor_fr, percent_micro
from collectoo_worker.engine.rates import INDICES, RateBook, RateRow, semester_end, semester_start
from collectoo_worker.engine.replay import Replay
from collectoo_worker.engine.terms import terms_errors
from collectoo_worker.engine.value_dates import Earlier

SCHEMA = "golden-case/1"
#: Where a case's pack comes from (`pack.from`, collectoo_worker.golden.pack_for): a test fixture
#: (`fixture`, under `worker/tests/fixtures/rule_packs/valid/`), a test variant of a committed pack
#: (`variant`, under `worker/tests/fixtures/rule_packs/variants/`: M3b-2 review round 5, a value the
#: schema allows and no committed pack declares) or the committed pack (`rule_packs`).
PACK_SOURCES = ("fixture", "variant", "rule_packs")
_TOP = {
    "schema",
    "case",
    "status",
    "title",
    "source",
    "pack",
    "conventions",
    "as_of",
    "inputs",
    "expected",
}
_INPUTS = {
    "account",
    "owners",
    "items",
    "openings",
    "cash",
    "events",
    "holds",
    "contract_terms",
    "creditor_terms",
    "claim_policy",
    "schedule",
    "close_dates",
    "rates",
    "allocation_policy",
    "pending",
    "schedule_missing",
    "since_import",
}
_EXPECTED = {
    "lines",
    "schedule_interest",
    "charges",
    "capitalisations",
    "allocations",
    "totals",
    "statuses",
    "limitation",
    "notes",
}
OVERRIDE_NAMESPACE = uuid.UUID("5b0c7f8e-4a1d-5e3c-9b2a-0d6e1f7a8c91")


class CaseInvalid(ValueError):  # noqa: N818 - as RulePackInvalid
    def __init__(self, errors: Sequence[str]) -> None:
        self.errors = list(errors)
        super().__init__("\n".join(self.errors))


@dataclass(frozen=True, slots=True)
class PackRef:
    code: str
    effective_from: date
    revision: int
    source: str  # fixture | variant | rule_packs (collectoo_worker.golden.pack_for)


@dataclass(frozen=True)
class Case:
    name: str
    claim_type: str
    status: str
    validated_by: str | None
    validated_on: date | None
    source: str
    pack: PackRef
    conventions: Conventions
    as_of: date
    facts: f.Facts
    rates: tuple[RateRow, ...] | None  # None: the rate tables
    expected: Mapping[str, Any]
    #: M3b-1 follow-up review round 5 (`value_dates.choose`): the facts with each bank payment the
    #: earlier of its booking date (`date`) and its `value_date` counts before its booking date at
    #: that earlier date (None: no such payment), and those payments (`value_dates.Earlier`).
    earlier: f.Facts | None = None
    moved: tuple[Earlier, ...] = ()


# -- reading ---------------------------------------------------------------------------------------


class _Reader:
    def __init__(self, name: str) -> None:
        self.name = name
        self.errors: list[str] = []

    def fail(self, where: str, why: str) -> None:
        self.errors.append(f"{self.name}: {where}: {why}")

    def keys(
        self, value: Any, where: str, allowed: set[str], required: Sequence[str] = ()
    ) -> dict[str, Any]:
        if not isinstance(value, Mapping):
            self.fail(where, "a mapping")
            return {}
        for k in value:
            if k not in allowed:
                self.fail(f"{where}.{k}", "unknown key")
        for k in required:
            if k not in value:
                self.fail(f"{where}.{k}", "missing")
        return dict(value)

    def day(self, value: Any, where: str) -> date:
        if isinstance(value, date):
            return value
        try:
            return date.fromisoformat(str(value))
        except ValueError:
            self.fail(where, f"an ISO date, not {value!r}")
            return date.min

    def opt_day(self, value: Any, where: str) -> date | None:
        return None if value is None else self.day(value, where)

    def euros(self, value: Any, where: str) -> int:
        try:
            return euros_minor(value)
        except ValueError as e:
            self.fail(where, str(e))
            return 0

    def percent(self, value: Any, where: str) -> int:
        try:
            return percent_micro(value)
        except ValueError as e:
            self.fail(where, str(e))
            return 0

    def text(self, value: Any, where: str) -> str:
        if not isinstance(value, str) or not value:
            self.fail(where, "a text")
            return ""
        return value

    def many(
        self, value: Any, where: str, read: Callable[[Mapping[str, Any], str], Any]
    ) -> tuple[Any, ...]:
        if value is None:
            return ()
        if not isinstance(value, list):
            self.fail(where, "a list")
            return ()
        return tuple(
            read(v if isinstance(v, Mapping) else {}, f"{where}[{i}]") for i, v in enumerate(value)
        )


def _status(r: _Reader, value: Any, rates_overridden: bool) -> tuple[str, str | None, date | None]:
    if value == "TO_VALIDATE":
        return "TO_VALIDATE", None, None
    v = r.keys(value, "status", {"VALIDATED"}, ["VALIDATED"]).get("VALIDATED")
    v = r.keys(v, "status.VALIDATED", {"by", "date", "source"}, ["by", "date", "source"])
    if rates_overridden:
        r.fail("status", "a case with synthetic rates (a rate override) is never validated")
    return (
        "VALIDATED",
        r.text(v.get("by"), "status.VALIDATED.by"),
        r.day(v.get("date"), "status.VALIDATED.date"),
    )


def _schedule(r: _Reader, value: Any, terms: Mapping[str, Any]) -> tuple[f.ScheduleLine, ...]:
    """A loan's table: its lines, or `rebuild` (the French rebuild of a principal, a rate, a term
    and a first due date: a table recorded with those lines, as `public.import_schedule` records
    one), or `from_terms: <item>` (M3b-4 review round 8: the table the loader rebuilds from the
    case's contract terms when none is imported, `engine.schedule.from_terms`, each line marked
    `rebuilt` — the contract's own table)."""
    if value is None:
        return ()
    if isinstance(value, Mapping) and "from_terms" in value:
        r.keys(value, "inputs.schedule", {"from_terms"}, ["from_terms"])
        rebuilt = sched.from_terms(str(value["from_terms"]), terms)
        if isinstance(rebuilt, str):
            r.fail("inputs.schedule.from_terms", f"the contract terms give no table ({rebuilt})")
            return ()
        return tuple(rebuilt)
    if isinstance(value, Mapping):
        s = r.keys(value, "inputs.schedule", {"rebuild"}, ["rebuild"])
        b = r.keys(
            s.get("rebuild"),
            "inputs.schedule.rebuild",
            {"item", "principal", "rate_percent", "months", "first_due_date"},
            ["item", "principal", "rate_percent", "months", "first_due_date"],
        )
        if r.errors:
            return ()
        return tuple(
            sched.rebuild(
                b["item"],
                principal_minor=r.euros(b["principal"], "inputs.schedule.rebuild.principal"),
                rate_micro=r.percent(b["rate_percent"], "inputs.schedule.rebuild.rate_percent"),
                months=int(b["months"]),
                first_due=r.day(b["first_due_date"], "inputs.schedule.rebuild.first_due_date"),
            )
        )

    def line(x: Mapping[str, Any], w: str) -> f.ScheduleLine:
        r.keys(
            x,
            w,
            {"item", "seq", "due_date", "capital", "interest", "crd_after"},
            ["item", "seq", "due_date", "capital", "interest", "crd_after"],
        )
        return f.ScheduleLine(
            str(x.get("item")),
            int(x.get("seq", 0)),
            r.day(x.get("due_date"), f"{w}.due_date"),
            r.euros(x.get("capital"), f"{w}.capital"),
            r.euros(x.get("interest"), f"{w}.interest"),
            r.euros(x.get("crd_after"), f"{w}.crd_after"),
        )

    return r.many(value, "inputs.schedule", line)


def _rates(r: _Reader, value: Any) -> tuple[RateRow, ...] | None:
    if value is None or value == "tables":
        return None

    def row(x: Mapping[str, Any], w: str) -> RateRow:
        r.keys(x, w, {"index", "from", "percent"}, ["index", "from", "percent"])
        index = str(x.get("index"))
        if index not in INDICES:
            r.fail(f"{w}.index", f"an index of {sorted(INDICES)}")
        start = semester_start(r.day(x.get("from"), f"{w}.from"))
        end = (
            semester_end(start)
            if INDICES.get(index) == "semester"
            else date.fromordinal(start.toordinal() + 1)
        )
        return RateRow(
            uuid.uuid5(OVERRIDE_NAMESPACE, f"{index}:{start}"),
            index,
            start,
            end,
            1,
            r.percent(x.get("percent"), f"{w}.percent"),
            None,
            None,
        )

    return r.many(value, "inputs.rates", row)


def parse_case(doc: Any, *, name: str, claim_type: str) -> Case:
    r = _Reader(name)
    top = r.keys(
        doc,
        "",
        _TOP,
        [
            "schema",
            "case",
            "status",
            "source",
            "pack",
            "conventions",
            "as_of",
            "inputs",
            "expected",
        ],
    )
    if top.get("schema") != SCHEMA:
        r.fail("schema", f"the schema is {SCHEMA}")
    if top.get("case") != name:
        r.fail("case", f"the case is named as its file name ({name})")
    pk = r.keys(
        top.get("pack"),
        "pack",
        {"code", "effective_from", "revision", "from"},
        ["code", "effective_from", "revision", "from"],
    )
    if pk.get("from") not in PACK_SOURCES:
        r.fail("pack.from", "fixture, variant or rule_packs")
    pack = PackRef(
        str(pk.get("code")),
        r.day(pk.get("effective_from"), "pack.effective_from"),
        int(pk.get("revision") or 0),
        str(pk.get("from")),
    )
    try:
        conventions = Conventions.from_json(top.get("conventions") or {})
    except ValueError as e:
        r.fail("conventions", str(e))
        conventions = Conventions()
    as_of = r.day(top.get("as_of"), "as_of")
    inp = r.keys(top.get("inputs"), "inputs", _INPUTS, ["account", "items"])
    acc = r.keys(
        inp.get("account"),
        "inputs.account",
        {
            "id",
            "legal_regime",
            "currency",
            "servicing_start",
            "contract_date",
            "servicing_end",
            "public_body",
        },
        ["id", "legal_regime", "currency", "servicing_start"],
    )
    rates = _rates(r, inp.get("rates"))
    status, by, on = _status(r, top.get("status"), rates is not None)
    terms = dict(inp.get("contract_terms") or {})
    for err in terms_errors(terms) if terms else ():
        r.fail("inputs.contract_terms", err)
    ct = inp.get("creditor_terms")
    creditor = None
    if ct is not None:
        ct = r.keys(
            ct,
            "inputs.creditor_terms",
            {"penalty_clause", "cgv_rate_percent", "legal_multiple"},
            ["penalty_clause"],
        )
        creditor = f.CreditorTerms(
            str(ct.get("penalty_clause")), ct.get("cgv_rate_percent"), ct.get("legal_multiple")
        )
    start = r.day(acc.get("servicing_start"), "inputs.account.servicing_start")
    facts = f.Facts(
        account_id=str(acc.get("id")),
        legal_regime=str(acc.get("legal_regime")),
        currency=str(acc.get("currency")),
        servicing_start=start,
        contract_date=r.opt_day(acc.get("contract_date"), "inputs.account.contract_date"),
        servicing_end=r.opt_day(acc.get("servicing_end"), "inputs.account.servicing_end"),
        party_public_body=acc.get("public_body"),
        owners=r.many(inp.get("owners"), "inputs.owners", lambda x, w: _owner(r, x, w)),
        items=r.many(inp.get("items"), "inputs.items", lambda x, w: _item(r, x, w)),
        deltas=r.many(inp.get("openings"), "inputs.openings", lambda x, w: _delta(r, x, w)),
        cash=r.many(inp.get("cash"), "inputs.cash", lambda x, w: _cash(r, x, w, start)),
        events=r.many(inp.get("events"), "inputs.events", lambda x, w: _event(r, x, w)),
        holds=r.many(inp.get("holds"), "inputs.holds", lambda x, w: _hold(r, x, w)),
        contract_terms=terms,
        creditor_terms=creditor,
        claim_policies=r.many(
            inp.get("claim_policy"), "inputs.claim_policy", lambda x, w: _policy(r, x, w)
        ),
        schedule=_schedule(r, inp.get("schedule"), terms),
        close_dates=tuple(r.day(d, "inputs.close_dates") for d in inp.get("close_dates") or ()),
        allocation_policy=inp.get("allocation_policy"),
        pending=r.many(inp.get("pending"), "inputs.pending", lambda x, w: _pending(r, x, w)),
        schedule_missing=r.many(
            inp.get("schedule_missing"), "inputs.schedule_missing", lambda x, w: _missing(r, x, w)
        ),
        since_import=r.many(
            inp.get("since_import"), "inputs.since_import", lambda x, w: _since_import(r, x, w)
        ),
    )
    expected = r.keys(top.get("expected"), "expected", _EXPECTED)
    _check_expected(r, expected)
    if r.errors:
        raise CaseInvalid(r.errors)
    earlier, moved = _earlier(inp.get("cash"), facts.cash, start)
    return Case(
        name,
        claim_type,
        status,
        by,
        on,
        str(top.get("source")),
        pack,
        conventions,
        as_of,
        facts,
        rates,
        expected,
        replace(facts, cash=earlier) if moved else None,
        moved,
    )


def _owner(r: _Reader, x: Mapping[str, Any], w: str) -> f.OwnerPeriod:
    r.keys(x, w, {"from", "category"}, ["from", "category"])
    if x.get("category") not in f.OWNER_CATEGORIES:
        r.fail(f"{w}.category", f"one of {sorted(f.OWNER_CATEGORIES)}")
    return f.OwnerPeriod(r.day(x.get("from"), f"{w}.from"), str(x.get("category")))


def _item(r: _Reader, x: Mapping[str, Any], w: str) -> f.Item:
    r.keys(x, w, {"id", "kind", "issue_date", "due_date"}, ["id", "kind"])
    return f.Item(
        str(x.get("id")),
        str(x.get("kind")),
        r.opt_day(x.get("due_date"), f"{w}.due_date"),
        r.opt_day(x.get("issue_date"), f"{w}.issue_date"),
    )


def _delta(r: _Reader, x: Mapping[str, Any], w: str) -> f.Delta:
    r.keys(
        x,
        w,
        {"item", "component", "date", "amount", "kind"},
        ["item", "component", "date", "amount"],
    )
    return f.Delta(
        str(x.get("item")),
        str(x.get("component")),
        r.day(x.get("date"), f"{w}.date"),
        r.euros(x.get("amount"), f"{w}.amount"),
        str(x.get("kind", "opening")),
    )


def _hold(r: _Reader, x: Mapping[str, Any], w: str) -> f.Hold:
    r.keys(x, w, {"id", "kind", "placed_on", "lifted_on", "item"}, ["id", "kind", "placed_on"])
    return f.Hold(
        str(x.get("id")),
        str(x.get("kind")),
        r.day(x.get("placed_on"), f"{w}.placed_on"),
        r.opt_day(x.get("lifted_on"), f"{w}.lifted_on"),
        x.get("item"),
    )


def _policy(r: _Reader, x: Mapping[str, Any], w: str) -> f.ClaimPolicy:
    r.keys(x, w, {"from", "claimed", "pre_cutoff", "waiver", "version"}, ["from", "claimed"])
    version = x.get("version", 1)
    if not isinstance(version, int) or isinstance(version, bool) or version < 1:
        r.fail(f"{w}.version", "an integer, 1 or more")
        version = 1
    return f.ClaimPolicy(
        r.day(x.get("from"), f"{w}.from"),
        frozenset(x.get("claimed") or ()),
        str(x.get("pre_cutoff", "from_servicing_start")),
        x.get("waiver"),
        version,
    )


def _cash(r: _Reader, x: Mapping[str, Any], w: str, start: date) -> f.CashEvent:
    r.keys(
        x,
        w,
        {
            "id",
            "date",
            "value_date",
            "amount",
            "kind",
            "designation",
            "order",
            "returned_on",
            "lines",
            "allocated",
            "payment",
            "undone_on",
            "ended",
            "left",
            "away",
            "came",
        },
        ["id", "date", "amount"],
    )
    # M3b-1 follow-up (brief B4): `date` is a bank payment's booking date; its `value_date`, if
    # earlier, gives the earlier-date reading (`_earlier`, `value_dates.choose`), as engine_db's
    # loader does. One booked before our servicing start is dated on it, as the ledger dates its
    # allocation (M3b-3 review round 10: on 216aa1f the golden cases dated it on its own date, never
    # the loader's)
    kind = str(x.get("kind", "payment"))
    value = r.opt_day(x.get("value_date"), f"{w}.value_date")
    if value is not None and kind != "payment":
        r.fail(
            f"{w}.value_date",
            "a bank payment's (kind payment), never a direct payment's or a netting's",
        )
    lines = tuple(
        (str(y.get("item")), str(y.get("component")), r.euros(y.get("amount"), f"{w}.lines"))
        for y in x.get("lines") or ()
    )
    allocated = x.get("allocated")
    booking = r.day(x.get("date"), f"{w}.date")
    day = start if kind == "payment" and booking < start else booking
    # M3b-3 (brief B2): a payment taken back (« désimputé ») on `undone_on` is live no day, as
    # engine_db's loader reads it; `payment` groups the allocations of one bank payment (its moves),
    # `ended` says when, in the `order` of the allocations, one was taken back or returned; `left`,
    # what the bank had left of the whole payment from each day; `away`, its refunds come back
    # unpaid (left on `date`, `back` on), and `came`, the last such day before it was allocated
    undone = r.opt_day(x.get("undone_on"), f"{w}.undone_on")
    returned = r.opt_day(x.get("returned_on"), f"{w}.returned_on")
    if returned is not None:  # the ledger dates a return on its allocation's day at the earliest
        returned = max(returned, day)
    return f.CashEvent(
        str(x.get("id")),
        day,
        r.euros(x.get("amount"), f"{w}.amount"),
        kind=kind,
        designation=tuple(x.get("designation") or ()),
        order=_order(r, x.get("order"), f"{w}.order"),
        returned_on=day if undone is not None else returned,
        lines=lines,
        allocated_minor=None if allocated is None else r.euros(allocated, f"{w}.allocated"),
        booking=booking if kind == "payment" else None,
        value=value,
        payment_id=None if x.get("payment") is None else str(x.get("payment")),
        undone_on=undone,
        ended=_order(r, x.get("ended"), f"{w}.ended"),
        left=r.many(x.get("left"), f"{w}.left", lambda y, v: _left(r, y, v)),
        away=r.many(x.get("away"), f"{w}.away", lambda y, v: _away(r, y, v)),
        came=r.opt_day(x.get("came"), f"{w}.came"),
    )


#: A cash `order`'s width: whole numbers compared as text sort as numbers (« 9 » before « 10 »).
_ORDER_WIDTH = 9
#: One to `_ORDER_WIDTH` ASCII digits (review round 3, new:harness-order-non-ascii-digits:
#: `str.isdigit` also took superscripts and Arabic-Indic digits, which no zero-padding makes
#: sort as their numbers).
_ORDER = re.compile(rf"[0-9]{{1,{_ORDER_WIDTH}}}")


def _order(r: _Reader, value: Any, where: str) -> str:
    """A cash row's `order` among the rows of its day (the replay sorts by (day, order, id)), or an
    allocation's `ended`, in the same order (M3b-3): a whole number of at most nine ASCII digits,
    written with leading zeros so that the replay's text comparison is the numbers' (review round 2,
    new:harness-order-guard: as written, « 10 » came before « 9 »); none, the empty text, which
    sorts before every order, 0 included."""
    if value is None:
        return ""
    text = str(value)
    if isinstance(value, bool) or _ORDER.fullmatch(text) is None:
        r.fail(where, f"a whole number (0 to {10**_ORDER_WIDTH - 1}), not {value!r}")
        return ""
    return text.zfill(_ORDER_WIDTH)


def _earlier(
    rows: Any, cash: tuple[f.CashEvent, ...], start: date
) -> tuple[tuple[f.CashEvent, ...], tuple[Earlier, ...]]:
    """The cash of the earlier-date reading (M3b-1 follow-up review round 5, `value_dates.choose`):
    each bank payment (kind `payment`, not « désimputé ») whose `value_date` counts it before its
    booking date (`date`) from our servicing start (`value_dates.earlier`: the replay counts no cash
    before our start), at that value date; the others as written. With those payments, one
    `value_dates.Earlier` each, in the order written (none: the case has one reading)."""
    if not isinstance(rows, list) or len(rows) != len(cash):
        return cash, ()
    out, moved = list(cash), []
    for k, (row, c) in enumerate(zip(rows, cash, strict=True)):
        if c.kind != "payment" or not isinstance(row, Mapping) or row.get("value_date") is None:
            continue
        if c.undone_on is not None:
            continue  # « désimputé »: never allocated, it takes nothing either way (as the loader)
        try:
            value = _day(row["value_date"])
        except ValueError:
            continue  # refused by `_cash` already
        x = value_dates.earlier(c.date, value, start)
        if x is not None:
            out[k] = replace(c, date=value)
            moved.append(x)
    return tuple(out), tuple(moved)


def _left(r: _Reader, x: Mapping[str, Any], w: str) -> tuple[date, int]:
    r.keys(x, w, {"date", "amount"}, ["date", "amount"])
    return r.day(x.get("date"), f"{w}.date"), r.euros(x.get("amount"), f"{w}.amount")


def _away(r: _Reader, x: Mapping[str, Any], w: str) -> tuple[date, date, int]:
    r.keys(x, w, {"date", "back", "amount"}, ["date", "back", "amount"])
    out, back = r.day(x.get("date"), f"{w}.date"), r.day(x.get("back"), f"{w}.back")
    return out, back, r.euros(x.get("amount"), f"{w}.amount")


def _pending(r: _Reader, x: Mapping[str, Any], w: str) -> f.PendingMoney:
    """Money pending on the file (M3b-3, brief B3): its state, amount and dates; `not_before`, the
    day the bank last took back an allocation of it, on this file or another; `left` and `away`,
    as an allocation's."""
    keys = {"id", "state", "amount", "date", "value_date", "not_before", "left", "away"}
    r.keys(x, w, keys, ["id", "state", "amount", "date"])
    if x.get("state") not in f.PENDING_STATES:
        r.fail(f"{w}.state", f"one of {sorted(f.PENDING_STATES)}")
    return f.PendingMoney(
        str(x.get("id")),
        str(x.get("state")),
        r.euros(x.get("amount"), f"{w}.amount"),
        r.day(x.get("date"), f"{w}.date"),
        r.opt_day(x.get("value_date"), f"{w}.value_date"),
        r.opt_day(x.get("not_before"), f"{w}.not_before"),
        r.many(x.get("left"), f"{w}.left", lambda y, v: _left(r, y, v)),
        r.many(x.get("away"), f"{w}.away", lambda y, v: _away(r, y, v)),
    )


def _missing(r: _Reader, x: Mapping[str, Any], w: str) -> tuple[str, str]:
    """Why the loader found no schedule for a loan (review round 1, UI-6; schedule.MISSING_WHY)."""
    r.keys(x, w, {"item", "why"}, ["item", "why"])
    if x.get("why") not in sched.MISSING_WHY:
        r.fail(f"{w}.why", f"one of {list(sched.MISSING_WHY)}")
    return (str(x.get("item")), str(x.get("why")))


def _since_import(r: _Reader, x: Mapping[str, Any], w: str) -> tuple[str, str]:
    """A fact that may replace the loan's table (`replay.REPLACEMENTS`), recorded since that table
    was imported (`Facts.since_import`)."""
    r.keys(x, w, {"item", "event"}, ["item", "event"])
    return (str(x.get("item")), str(x.get("event")))


def _event(r: _Reader, x: Mapping[str, Any], w: str) -> f.Event:
    r.keys(
        x, w, {"id", "kind", "date", "item", "details", "source", "voids"}, ["id", "kind", "date"]
    )
    if x.get("kind") not in f.EVENT_KINDS:
        r.fail(f"{w}.kind", "an account_event kind (design §5.2)")
    if x.get("source", "ops") not in f.SOURCES:
        r.fail(f"{w}.source", f"one of {sorted(f.SOURCES)}")
    details = {
        k: (v.isoformat() if isinstance(v, date) else v)
        for k, v in dict(x.get("details") or {}).items()
    }
    return f.Event(
        str(x.get("id")),
        str(x.get("kind")),
        r.day(x.get("date"), f"{w}.date"),
        x.get("item"),
        details,
        str(x.get("source", "ops")),
        x.get("voids"),
    )


#: Per expected section, the keys the runner compares and those it needs: any other key is refused,
#: never ignored (a mistyped key would compare nothing).
_ENTRY_KEYS: Mapping[str, tuple[set[str], list[str]]] = {
    "lines": (
        {"item", "component", "from", "to", "days", "base", "rate", "amount"},
        ["item", "component", "from", "to", "amount"],
    ),
    "schedule_interest": ({"item", "seq", "date", "amount"}, ["item", "seq", "date", "amount"]),
    "charges": (
        {"item", "component", "date", "amount", "base", "percent", "held"},
        ["item", "component", "date", "amount"],
    ),
    "capitalisations": ({"item", "date", "amount", "moves"}, ["item", "date", "amount"]),
    "allocations": ({"cash", "lines", "remainder"}, ["cash", "lines"]),
    # `detail` (M3b-3): compared when given (an acceleration's cause, what decides a reading)
    "statuses": ({"state", "reason", "item", "component", "since", "detail"}, ["state", "reason"]),
    # M3b-1 (ADR-0015 « Left open », ENG-8): what the page shows without blocking (below the CGV
    # floor, a charge held, barred or seller-included, a tape event ignored, a stream stopped)
    "notes": ({"code", "item", "component", "date", "detail"}, ["code"]),
    # `ref`: the rule's first reference, telling two lines of one kind apart (the B2C pack's L218-2
    # and C. postes et comm. électr. L34-2 prescriptions: M3b-2 review round 1, LM-1; the B2B pack's
    # L110-4 and C. postes et comm. électr. L34-2 prescriptions: M3b-1 review round 2)
    "limitation": (
        {"item", "kind", "ref", "from", "date", "uninterrupted"},
        ["kind", "from", "date", "uninterrupted"],
    ),
}
_TOTALS = {"principal", "interest", "indemnity", "cost", "unclassified", "total"}


def _check_expected(r: _Reader, e: Mapping[str, Any]) -> None:
    """Every expected key, amount, rate and date is read once, so a malformed or mistyped one is
    refused with the case."""
    for k, v in r.keys(e.get("totals") or {}, "expected.totals", _TOTALS).items():
        r.euros(v, f"expected.totals.{k}")
    for key, (allowed, required) in _ENTRY_KEYS.items():
        entries = e.get(key)
        if entries is None:
            continue
        if not isinstance(entries, list):
            r.fail(f"expected.{key}", "a list")
            continue
        for i, x in enumerate(entries):
            _check_entry(
                r, f"expected.{key}[{i}]", r.keys(x, f"expected.{key}[{i}]", allowed, required)
            )


def _check_entry(r: _Reader, w: str, x: Mapping[str, Any]) -> None:
    for field in ("amount", "base", "remainder"):
        if field in x:
            r.euros(x[field], f"{w}.{field}")
    for field in ("rate", "percent"):
        if field in x:
            r.percent(x[field], f"{w}.{field}")
    for field in ("from", "to", "date", "since", "uninterrupted"):
        if field in x:
            r.day(x[field], f"{w}.{field}")
    for j, y in enumerate(x.get("lines") or ()):
        line = r.keys(
            y, f"{w}.lines[{j}]", {"item", "component", "amount"}, ["item", "component", "amount"]
        )
        r.euros(line.get("amount"), f"{w}.lines[{j}].amount")
    for amount in (x.get("moves") or {}).values():
        r.euros(amount, f"{w}.moves")


def override_book(rows: Sequence[RateRow]) -> RateBook:
    return RateBook(rows)


# -- comparing ----------------------------------------------------------------------------------


def _fr(minor: int | None) -> str:
    return "rien" if minor is None else minor_fr(minor)


def _day(value: Any) -> date:
    return value if isinstance(value, date) else date.fromisoformat(str(value))


def _span(a: date, b: date) -> str:
    return f"{a.isoformat()}→{b.isoformat()}"


def _lines(want: Sequence[Mapping[str, Any]], result: Replay) -> list[str]:
    out: list[str] = []
    actual = {(x.item_id, x.component, x.start): x for x in result.lines}
    for x in want:
        start, end = _day(x["from"]), _day(x["to"])
        key = (x["item"], x["component"], start)
        label = f"{x['item']} {x['component']} {_span(start, end)}"
        amount = euros_minor(x["amount"])
        got = actual.pop(key, None)
        if got is None:
            out.append(f"{label} : attendu {_fr(amount)}, absente")
            continue
        if got.end != end:
            out.append(f"{label} : fin attendue {end.isoformat()}, obtenue {got.end.isoformat()}")
        if "days" in x and got.days != int(x["days"]):
            out.append(f"{label} : jours attendus {x['days']}, obtenus {got.days}")
        if "base" in x and got.base_minor != euros_minor(x["base"]):
            base = euros_minor(x["base"])
            out.append(f"{label} : base attendue {_fr(base)}, obtenue {_fr(got.base_minor)}")
        if "rate" in x and got.rate_micro != percent_micro(x["rate"]):
            rate = micro_text(got.rate_micro)
            out.append(f"{label} : taux attendu {x['rate']} %, obtenu {rate} %")
        if got.amount_minor != amount:
            out.append(f"{label} : attendu {_fr(amount)}, obtenu {_fr(got.amount_minor)}")
    for line in actual.values():
        label = f"{line.item_id} {line.component} {_span(line.start, line.end)}"
        out.append(f"{label} : inattendue ({_fr(line.amount_minor)})")
    return out


def _schedule_interest(want: Sequence[Mapping[str, Any]], result: Replay) -> list[str]:
    out: list[str] = []
    actual = {(p.item_id, p.seq): p for p in result.schedule_interest}
    for x in want:
        key = (x["item"], int(x["seq"]))
        label = f"{key[0]} échéance n° {key[1]}"
        amount, day = euros_minor(x["amount"]), _day(x["date"])
        got = actual.pop(key, None)
        if got is None:
            out.append(f"{label} : attendu {_fr(amount)}, absente")
        elif (got.amount_minor, got.date) != (amount, day):
            out.append(
                f"{label} : attendu {_fr(amount)} le {day.isoformat()}, "
                f"obtenu {_fr(got.amount_minor)} le {got.date.isoformat()}"
            )
    out += [
        f"{k[0]} échéance n° {k[1]} : inattendue ({_fr(p.amount_minor)})" for k, p in actual.items()
    ]
    return out


def _charges(want: Sequence[Mapping[str, Any]], result: Replay) -> list[str]:
    out: list[str] = []
    actual = {(c.item_id, c.component, c.date): c for c in result.charges}
    for x in want:
        key = (x["item"], x["component"], _day(x["date"]))
        label = f"{key[0]} {key[1]} {key[2].isoformat()}"
        amount = euros_minor(x["amount"])
        got = actual.pop(key, None)
        if got is None:
            out.append(f"{label} : attendu {_fr(amount)}, absente")
            continue
        if got.amount_minor != amount:
            out.append(f"{label} : attendu {_fr(amount)}, obtenu {_fr(got.amount_minor)}")
        if "base" in x and got.base_minor != euros_minor(x["base"]):
            base = euros_minor(x["base"])
            out.append(f"{label} : base attendue {_fr(base)}, obtenue {_fr(got.base_minor)}")
        if "percent" in x and got.percent_micro != percent_micro(x["percent"]):
            pct = micro_text(got.percent_micro or 0)
            out.append(f"{label} : pourcentage attendu {x['percent']} %, obtenu {pct} %")
        if bool(x.get("held", False)) != got.held:
            state = {True: "en attente", False: "comptée"}
            out.append(
                f"{label} : {state[bool(x.get('held'))]} attendue, {state[got.held]} obtenue"
            )
    out += [
        f"{k[0]} {k[1]} {k[2].isoformat()} : inattendue ({_fr(c.amount_minor)})"
        for k, c in actual.items()
    ]
    return out


def _capitalisations(want: Sequence[Mapping[str, Any]], result: Replay) -> list[str]:
    out: list[str] = []
    actual = {(k.item_id, k.date): k for k in result.capitalisations}
    for x in want:
        key = (x["item"], _day(x["date"]))
        label = f"{key[0]} capitalisation {key[1].isoformat()}"
        amount = euros_minor(x["amount"])
        moves = {c: euros_minor(a) for c, a in (x.get("moves") or {}).items()}
        got = actual.pop(key, None)
        if got is None:
            out.append(f"{label} : attendu {_fr(amount)}, absente")
        elif got.amount_minor != amount or (moves and dict(got.moves) != moves):

            def shown(pairs: Iterable[tuple[str, int]]) -> str:
                return ", ".join(f"{c} {_fr(a)}" for c, a in sorted(pairs))

            out.append(
                f"{label} : attendu {_fr(amount)} ({shown(moves.items())}), "
                f"obtenu {_fr(got.amount_minor)} ({shown(got.moves)})"
            )
    out += [f"{k[0]} capitalisation {k[1].isoformat()} : inattendue" for k in actual]
    return out


def _allocations(want: Sequence[Mapping[str, Any]], result: Replay) -> list[str]:
    out: list[str] = []
    actual = {c.cash_id: c for c in result.cash}
    for x in want:
        cash = x["cash"]
        got = actual.pop(cash, None)
        if got is None:
            out.append(f"paiement {cash} : absent")
            continue
        wanted = {(y["item"], y["component"]): euros_minor(y["amount"]) for y in x["lines"]}
        obtained = {(y.item_id, y.component): y.amount_minor for y in got.lines}
        for (item, component), amount in sorted(wanted.items()):
            if obtained.get((item, component)) != amount:
                mine = _fr(obtained.get((item, component)))
                label = f"paiement {cash} {item} {component}"
                out.append(f"{label} : attendu {_fr(amount)}, obtenu {mine}")
        for (item, component), amount in sorted(obtained.items()):
            if (item, component) not in wanted:
                out.append(f"paiement {cash} {item} {component} : inattendu ({_fr(amount)})")
        if "remainder" in x and got.remainder_minor != euros_minor(x["remainder"]):
            rest = euros_minor(x["remainder"])
            out.append(
                f"paiement {cash} reste non imputé : attendu {_fr(rest)}, "
                f"obtenu {_fr(got.remainder_minor)}"
            )
    out += [f"paiement {cid} : inattendu" for cid in actual]
    return out


def _totals(want: Mapping[str, Any], result: Replay) -> list[str]:
    totals = result.totals()
    return [
        f"{k} : attendu {_fr(euros_minor(v))}, obtenu {_fr(totals.get(k, 0))}"
        for k, v in want.items()
        if totals.get(k, 0) != euros_minor(v)
    ]


def _statuses(want: Sequence[Mapping[str, Any]], result: Replay) -> list[str]:
    def label(k: tuple[Any, ...]) -> str:
        return " ".join(str(p) for p in k if p)

    wanted = {
        (x["state"], x["reason"], x.get("item"), x.get("component")): (
            x.get("since"),
            x.get("detail"),
        )
        for x in want
    }
    got = {
        (s.state, s.reason, s.item_id, s.component): (s.since, s.detail) for s in result.statuses
    }
    out = [f"statut attendu {label(k)} : absent" for k in sorted(set(wanted) - set(got), key=str)]
    out += [f"statut inattendu {label(k)}" for k in sorted(set(got) - set(wanted), key=str)]
    for k in sorted(set(wanted) & set(got), key=str):
        since, detail = wanted[k]
        if since is not None and _day(since) != got[k][0]:
            out.append(f"statut {label(k)} : depuis {since} attendu, obtenu {got[k][0]}")
        if detail is not None and str(detail) != got[k][1]:
            out.append(f"statut {label(k)} : « {detail} » attendu, obtenu « {got[k][1]} »")
    return out


def _notes(want: Sequence[Mapping[str, Any]], result: Replay) -> list[str]:
    """Compared as a set: each expected note present with its detail (none: empty), and no other."""

    def label(k: tuple[Any, ...]) -> str:
        return " ".join(str(p) for p in k if p)

    wanted = {
        (
            x["code"],
            x.get("item"),
            x.get("component"),
            _day(x["date"]) if x.get("date") else None,
        ): str(x.get("detail") or "")
        for x in want
    }
    got = {(n.code, n.item_id, n.component, n.date): n.detail for n in result.notes}
    out = [f"note attendue {label(k)} : absente" for k in sorted(set(wanted) - set(got), key=str)]
    out += [
        f"note inattendue {label(k)} ({got[k]})" for k in sorted(set(got) - set(wanted), key=str)
    ]
    for k in sorted(set(wanted) & set(got), key=str):
        if wanted[k] != got[k]:
            out.append(f"note {label(k)} : attendu « {wanted[k]} », obtenu « {got[k]} »")
    return out


def _limitation(want: Sequence[Mapping[str, Any]], result: Replay) -> list[str]:
    """Each expected date against the line of its item, kind and — when given — first reference;
    without `ref`, the item's only line of that kind (two of one kind need their `ref`)."""
    out: list[str] = []
    actual = list(result.limitation)
    for x in want:
        item, kind, ref = str(x.get("item") or ""), x["kind"], x.get("ref")
        expected = (_day(x["from"]), _day(x["date"]), _day(x["uninterrupted"]))
        label = " ".join(str(p) for p in (item, kind, ref) if p)
        found = [
            g
            for g in actual
            if (g.item_id or "", g.kind) == (item, kind) and (ref is None or g.refs[:1] == (ref,))
        ]
        if len(found) > 1:
            out.append(f"{label} : {len(found)} lignes, `ref` à préciser")
            continue
        if not found:
            out.append(f"{label} : attendue {expected[1].isoformat()}, absente")
            continue
        got = found[0]
        actual.remove(got)
        if (got.start, got.date, got.uninterrupted) != expected:
            shown = " / ".join(d.isoformat() for d in expected)
            obtained = " / ".join(d.isoformat() for d in (got.start, got.date, got.uninterrupted))
            out.append(f"{label} : attendue {shown}, obtenue {obtained}")
    out += [
        f"{g.item_id or ''} {g.kind} {g.refs[0] if g.refs else ''} : inattendue"
        f" ({g.date.isoformat()})"
        for g in actual
    ]
    return out


_COMPARE: Mapping[str, Callable[[Any, Replay], list[str]]] = {
    "lines": _lines,
    "schedule_interest": _schedule_interest,
    "charges": _charges,
    "capitalisations": _capitalisations,
    "allocations": _allocations,
    "totals": _totals,
    "statuses": _statuses,
    "limitation": _limitation,
    "notes": _notes,
}


def compare(case: Case, result: Replay) -> list[str]:
    """The differences between a case's expected lines and the replay, one French line each, to the
    cent; an expected key absent from the case is not compared, a present one (even empty) is in
    full (an actual line no expected line names is reported too)."""
    out: list[str] = []
    for key, check in _COMPARE.items():
        if key in case.expected:
            out += check(case.expected[key] or ({} if key == "totals" else []), result)
    return out
