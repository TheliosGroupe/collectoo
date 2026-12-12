"""Contract terms, schema terms-1 (design docs/design/m3-calculation.md §5.2; M3a-3).

What a file's contract (or one of its items) says the engine may read: its rate, the rate type and
day count, the schedule's shape, the late rate or margin, the indemnity clause, the capitalisation
and exigibility clauses, and what the seller already charged in the boarded amounts. Pure (the
engine's static test applies): the SQL twin is `private.contract_terms_ok`, and a test compares them
on generated documents.

Rates are decimal strings as written (« 5.9 », « 10.000000 »: 0 to 100, six decimals at most), never
JSON numbers (a reader would get a float back).
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import date
from decimal import Decimal
from typing import Any

TERMS_KEYS = frozenset(
    {
        "contract_rate_percent",
        "rate_type",
        "day_count",
        "payment_frequency",
        "term_months",
        "deferred_payment_months",
        "first_due_date",
        "instalment_minor",
        "principal_minor",
        "late_rate_percent",
        "late_margin_pp",
        "contractual_indemnity",
        "capitalisation_clause",
        "exigibility_is_notice",
        "statutory_indemnity_clause",
        "seller_included",
    }
)
RATE_TYPES = frozenset({"fixed", "variable", "actuarial"})
DAY_COUNTS = frozenset({"ACT/ACT_CALENDAR", "ACT/365F", "ACT/360", "30/360", "30E/360"})
FREQUENCIES = frozenset({"monthly", "quarterly", "semiannual", "annual"})
#: What the seller may have charged already in the boarded amounts (design §5.2).
SELLER_INCLUDED = frozenset(
    {"late_penalty", "b2b_flat_indemnity", "statutory_indemnity", "legal_interest"}
)
#: A contractual indemnity's base: principal and échu interest (design §3.3 #1).
INDEMNITY_BASE = frozenset(
    {
        "principal",
        "accrued_interest",
        "contractual_interest",
        "late_interest",
        "legal_interest",
        "late_penalty",
        "capitalised_interest",
    }
)
_PERCENT = re.compile(r"(0|[1-9][0-9]{0,2})(\.[0-9]{1,6})?")
_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_MINOR = re.compile(r"0|[1-9][0-9]{0,14}")


def percent_ok(value: object) -> bool:
    """A percentage as text: 0 ≤ r ≤ 100, at most six decimals."""
    return isinstance(value, str) and bool(_PERCENT.fullmatch(value)) and Decimal(value) <= 100


def date_ok(value: object) -> bool:
    """An ISO calendar date as text."""
    if not isinstance(value, str) or not _DATE.fullmatch(value):
        return False
    try:
        return date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def _int_between(value: object, low: int, high: int) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and low <= value <= high


def _string_set(value: object, maximum: int, allowed: frozenset[str]) -> bool:
    return (
        isinstance(value, list)
        and 1 <= len(value) <= maximum
        and all(isinstance(v, str) and v in allowed for v in value)
        and len(set(value)) == len(value)
    )


def terms_errors(terms: object) -> list[str]:  # noqa: PLR0912 - one rule per key, as the SQL twin
    """The keys of `terms` that do not fit terms-1 (empty: valid)."""
    if not isinstance(terms, Mapping) or not terms:
        return ["terms: a non-empty object"]
    t: Mapping[str, Any] = terms
    errors = [f"{k}: unknown key" for k in t if k not in TERMS_KEYS]
    for key in ("contract_rate_percent", "late_rate_percent", "late_margin_pp"):
        if key in t and not percent_ok(t[key]):
            errors.append(f"{key}: a percentage as text")
    if "late_rate_percent" in t and "late_margin_pp" in t:
        errors.append("late_rate_percent, late_margin_pp: one or the other")
    for key, allowed in (
        ("rate_type", RATE_TYPES),
        ("day_count", DAY_COUNTS),
        ("payment_frequency", FREQUENCIES),
    ):
        if key in t and not (isinstance(t[key], str) and t[key] in allowed):
            errors.append(f"{key}: one of {sorted(allowed)}")
    if "term_months" in t and not _int_between(t["term_months"], 1, 1200):
        errors.append("term_months: 1 to 1200")
    if "deferred_payment_months" in t and not _int_between(t["deferred_payment_months"], 0, 1200):
        errors.append("deferred_payment_months: 0 to 1200")
    if "first_due_date" in t and not date_ok(t["first_due_date"]):
        errors.append("first_due_date: an ISO date")
    if "instalment_minor" in t:
        v = t["instalment_minor"]
        if not (isinstance(v, int) and not isinstance(v, bool) and _MINOR.fullmatch(str(v))):
            errors.append("instalment_minor: integer minor units")
    if "principal_minor" in t:  # the capital lent, the schedule's rebuild (M3b-3)
        v = t["principal_minor"]
        if not (
            isinstance(v, int) and not isinstance(v, bool) and _MINOR.fullmatch(str(v)) and v > 0
        ):
            errors.append("principal_minor: integer minor units above 0")
    if "contractual_indemnity" in t:
        ci = t["contractual_indemnity"]
        if not (
            isinstance(ci, Mapping)
            and set(ci) == {"percent", "base"}
            and percent_ok(ci["percent"])
            and _string_set(ci["base"], 10, INDEMNITY_BASE)
        ):
            errors.append("contractual_indemnity: {percent, base} of principal and interest")
    for key in ("capitalisation_clause", "exigibility_is_notice", "statutory_indemnity_clause"):
        if key in t and not isinstance(t[key], bool):
            errors.append(f"{key}: a boolean")
    if "seller_included" in t and not _string_set(t["seller_included"], 4, SELLER_INCLUDED):
        errors.append(f"seller_included: among {sorted(SELLER_INCLUDED)}")
    return errors
