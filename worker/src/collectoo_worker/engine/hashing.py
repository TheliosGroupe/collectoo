"""The inputs hash (design §8.1): sha256 of canonical JSON — sorted keys, integers, rates as integer
micro-percent, ids. It covers every fact, voided events included, the pack versions and their
`compute_sha256`, the rate rows read and their values, the working days read (a notice's delay, the
L313-3 step's expiry), the conventions, the engine and allocation versions, `through` and
`known_at`. Lists are sorted canonically, so the order of the inputs never
changes it (property 8). Hashes are never compared by the plan: lines are (design §9.3)."""

from __future__ import annotations

import dataclasses
import hashlib
import json
from collections.abc import Mapping, Sequence
from datetime import date, datetime
from functools import cache
from typing import Any

from collectoo_worker.engine.daycount import Conventions
from collectoo_worker.engine.facts import Facts
from collectoo_worker.engine.packs import Pack
from collectoo_worker.payments.allocation import ENGINE_VERSION as ALLOC_VERSION

#: What the rows of a list are sorted by: each one's own JSON.
_row = json.JSONEncoder(sort_keys=True, default=str).encode


@cache
def _fields(kind: Any) -> tuple[str, ...]:
    """A dataclass's fields; none for any other type."""
    return tuple(f.name for f in dataclasses.fields(kind)) if dataclasses.is_dataclass(kind) else ()


def _plain(value: Any) -> Any:
    kind: Any = type(value)
    if value is None or kind is str or kind is int:  # most of a file's values
        return value
    if names := _fields(kind):
        return {name: _plain(getattr(value, name)) for name in names}
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, Mapping):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, frozenset | set | list | tuple):
        rows = [_plain(v) for v in value]
        return sorted(rows, key=_row if isinstance(value, list | tuple) else None)
    return value


def inputs_hash(  # noqa: PLR0913 - every input of the computation is in the hash
    *,
    facts: Facts,
    packs: Sequence[Pack],
    rows: Mapping[str, int],
    conventions: Conventions | None,
    through: date,
    known_at: datetime | None,
    engine: str,
    calendar: Mapping[date, bool] | None = None,
) -> str:
    payload = {
        "engine": engine,
        "alloc": ALLOC_VERSION,
        "facts": _plain(facts),
        "packs": sorted([str(p.version_id), p.compute_sha256] for p in packs),
        "rates": sorted([k, str(v)] for k, v in rows.items()),
        "conventions": conventions.as_json() if conventions else None,
        "through": through.isoformat(),
        "known_at": known_at.isoformat() if known_at else None,
    }
    if calendar:
        # the working days a notice's delay read (C. proc. civ. 642 by analogy; review round 1,
        # LAW-4), and the L313-3 step's expiry (M3c-1): a calendar change changes the hash
        payload["calendar"] = sorted([d.isoformat(), bool(v)] for d, v in calendar.items())
    text = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()
