"""The rate tables (design §6; plan docs/design/m3a-1-plan.md §2.3; ADR-0015 « Rates »).

`worker/rate_tables/legal_rate.yaml` and `ecb_mro.yaml` (schema `rate-table/1`) hold one entry per
value, each with the text it was read from: the arrêté (legal rates, LibreJustice) or the Official
Journal C notice (ECB, EUR-Lex), its verbatim quote and the day it was read.

The loader refuses, step by step — a step that finds errors reports all of them, for the whole
file, and stops there (the next one needs values that hold):
1. in the scalars: a float anywhere, an unquoted `rate_percent`, a date the calendar does not have;
2. in the entries: unknown keys, a missing key (every key is required; `null` where there is
   nothing), a `rate_percent` that is not a string of at most six decimals;
3. against the texts and between entries:
* a value its quote does not print — a legal rate must be the one after « 1° » (creditor: natural
  person not acting for professional needs) or « 2° » (all other cases) for the semester the quote
  names; an ECB value « X % on 1 <month> <year> » for its own day, the corrigendum's « read »
  value when one corrected the notice;
* a source that is not one text (review DL-2) — a legal entry's title names an arrêté of the
  semester before, its URL is that arrêté's page, and its JORF reference, when read, is of the
  publication's day; an ECB notice's and corrigendum's URL is the page of the act its OJ reference
  names, of the publication's day;
* another page of the right text: one page per text, the one its quote is read on —
  https://librejustice.fr/norm/fr/<title in lower case, unaccented, hyphenated> for an arrêté,
  https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=<CELEX number> for an act of the
  Official Journal (its English HTML page; not /EN/TXT/, another language, an OJ or ELI address);
* a key twice, a revision chain with a hole, a correction without a reason, a legal semester
  without both rates from one arrêté.
Whatever the file holds, the refusal is a RateTableError naming it, never a traceback. A refused
page, title, reference or quote comes with what was expected: the URL, the way it is written, the
words.

`make rates` (`python -m collectoo_worker.rate_tables write [--into MIGRATION]`) renders the rows
into the migrations: each generated block (between the BEGIN and END markers below) holds the
entries its key comments list, re-rendered from the YAML; entries in no block go into `--into`,
which must be the latest migration (a new one). CI's py job runs it and fails on any diff, so
every entry has exactly one migration and no row is edited by hand. Editing a committed entry
re-renders a migration production has already applied (and never re-applies): CI's db job refuses
any change to a migration that is on main (scripts/check-migration-order.sh), so a committed entry
never changes — a correction is a new revision in a new migration (forward-only).
"""

from __future__ import annotations

import argparse
import os
import re
import sys
import unicodedata
import uuid
from collections.abc import Iterable, Sequence
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Any, Literal

import psycopg
import yaml
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

from collectoo_worker.engine.rates import (
    INDICES,
    MICRO,
    RateBook,
    RateRow,
    semester_end,
    semester_of,
    semester_start,
)

RATE_TABLES = Path(
    os.environ.get("COLLECTOO_RATE_TABLES") or Path(__file__).resolve().parents[2] / "rate_tables"
)
MIGRATIONS = Path(__file__).resolve().parents[3] / "supabase" / "migrations"
FILES: dict[str, tuple[str, ...]] = {
    "legal_rate": ("legal_rate_consumer_creditor", "legal_rate_other"),
    "ecb_mro": ("ecb_mro",),
}
#: rate_value ids: uuid5(NAMESPACE, "rate_value:<index>:<valid_from>:r<revision>")
NAMESPACE = uuid.UUID("5b0c3c7e-7d1a-5e7b-9c43-2f1e6a8d4b90")
BEGIN = "-- BEGIN make rates"
END = "-- END make rates"
KEY = re.compile(r"^  -- rate (\S+) (\d{4}-\d{2}-\d{2}) r(\d+)$", re.M)
BLOCK = re.compile(re.escape(BEGIN) + r"[^\n]*\n(.*?)" + re.escape(END), re.S)
MONTHS = [
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
]
MOIS = [
    "janvier",
    "février",
    "mars",
    "avril",
    "mai",
    "juin",
    "juillet",
    "août",
    "septembre",
    "octobre",
    "novembre",
    "décembre",
]
LQ, RQ = chr(0x2018), chr(0x2019)  # the typographic quotes around a corrected title

Text = Annotated[str, StringConstraints(strict=True, min_length=1)]
Percent = Annotated[str, StringConstraints(strict=True, pattern=r"^(0|[1-9][0-9]?)\.[0-9]{2,6}$")]
Https = Annotated[str, StringConstraints(strict=True, pattern=r"^https://[^\s]+$")]
Key = tuple[str, date, int]
#: What PyYAML raises on a text that is not YAML, or on a value it reads and cannot build (a foreign
#: or misplaced tag, « 0b_ », an alias of itself).
UNREADABLE = (yaml.YAMLError, ValueError, LookupError, AttributeError, TypeError, RecursionError)


class RateTableError(ValueError):
    """A rate table refused, with every reason found."""


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class Source(_Strict):
    title: Text
    url: Https
    article: Text | None
    reference: Text | None
    published_on: date | None
    quote: Text


class Corrigendum(_Strict):
    title: Text
    url: Https
    reference: Text
    published_on: date
    quote: Text


class Entry(_Strict):
    index: Literal["legal_rate_consumer_creditor", "legal_rate_other", "ecb_mro"]
    valid_from: date
    revision: int = Field(default=1, ge=1)
    rate_percent: Percent
    source: Source
    corrigendum: Corrigendum | None = None
    note: Text | None = None
    reason: Text | None = None
    read_on: date

    @property
    def key(self) -> Key:
        return (self.index, self.valid_from, self.revision)

    @property
    def row_id(self) -> uuid.UUID:
        return row_id(self.index, self.valid_from, self.revision)

    @property
    def supersedes_id(self) -> uuid.UUID | None:
        if self.revision == 1:
            return None
        return row_id(self.index, self.valid_from, self.revision - 1)

    @property
    def micro(self) -> int:
        return int(Decimal(self.rate_percent) * MICRO)

    @property
    def periodicity(self) -> str:
        return INDICES[self.index]

    @property
    def valid_to(self) -> date:
        if self.periodicity == "semester":
            return semester_end(self.valid_from)
        return self.valid_from + timedelta(days=1)

    def row(self) -> RateRow:
        return RateRow(
            id=self.row_id,
            index=self.index,
            valid_from=self.valid_from,
            valid_to=self.valid_to,
            revision=self.revision,
            micro=self.micro,
            supersedes_id=self.supersedes_id,
            recorded_at=None,
        )


class RateTableFile(_Strict):
    schema_: Literal["rate-table/1"] = Field(alias="schema")
    table: Literal["legal_rate", "ecb_mro"]
    entries: list[Entry] = Field(min_length=1)


def row_id(index: str, valid_from: date, revision: int) -> uuid.UUID:
    return uuid.uuid5(NAMESPACE, f"rate_value:{index}:{valid_from.isoformat()}:r{revision}")


def comma(percent: str) -> str:
    """« 4.06 » → « 4,06 » (as printed: at least two decimals)."""
    whole, _, frac = percent.partition(".")
    return f"{whole},{frac.rstrip('0').ljust(2, '0')}"


# -- reading --------------------------------------------------------------------------------------


def _day(text: str) -> date | None:
    """« 2026-12-24 » → the day (None: not one, « 2026-02-30 » included)."""
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def _scan(node: yaml.Node, where: str, errors: list[str]) -> None:
    """Floats anywhere, an unquoted rate_percent and a date that is no day are refused before any
    value is built."""
    if isinstance(node, yaml.ScalarNode):
        if node.tag == "tag:yaml.org,2002:float":
            errors.append(f"{where}: a float ({node.value!r}); write rates as quoted strings")
        elif node.tag == "tag:yaml.org,2002:timestamp" and _day(node.value) is None:
            errors.append(f"{where}: {node.value!r} is not a day (YYYY-MM-DD)")
    elif isinstance(node, yaml.MappingNode):
        for k, v in node.value:
            key = k.value if isinstance(k, yaml.ScalarNode) else "?"
            quoted = isinstance(v, yaml.ScalarNode) and v.style in ("'", '"')
            if key == "rate_percent" and not quoted:
                shown = v.value if isinstance(v, yaml.ScalarNode) else "a non-scalar"
                errors.append(f"{where}.rate_percent: must be a quoted string, not {shown!r}")
            _scan(v, f"{where}.{key}", errors)
    elif isinstance(node, yaml.SequenceNode):
        for i, v in enumerate(node.value):
            _scan(v, f"{where}[{i}]", errors)


LEGAL_HEAD = re.compile(
    r"Pour le (premier|second) semestre (\d{4}), le taux de l'intérêt légal est fixé :"
)
LEGAL_LINE = {
    "legal_rate_consumer_creditor": re.compile(
        r"^1°\)? [Pp]our les créances des personnes physiques n'agissant pas pour des besoins"
        r" professionnels : à ([0-9]+,[0-9]{2}) % ;$",
        re.M,
    ),
    "legal_rate_other": re.compile(
        r"^2°\)? [Pp]our tous les autres cas : à ([0-9]+,[0-9]{2}) %\.$", re.M
    ),
}
ECB_VALUE = re.compile(r"([0-9]+,[0-9]{2}) % on 1 (" + "|".join(MONTHS) + r") ([0-9]{4})")
_TITLE = r"(?:… )?([0-9]+,[0-9]{2}) % on 1 (\w+) ([0-9]{4})(?: …)?"
ECB_FOR = re.compile(r"for:? " + LQ + _TITLE + RQ)
ECB_READ = re.compile(r"read:? " + LQ + _TITLE + RQ)
#: The words each quote prints, as a refusal shows them.
LEGAL_WORDS = {
    "legal_rate_consumer_creditor": "« 1° Pour les créances des personnes physiques n'agissant pas"
    " pour des besoins professionnels : à X,XX % ; »",
    "legal_rate_other": "« 2° Pour tous les autres cas : à X,XX %. »",
}
ECB_WORDS = "X,XX % on 1 <month> <year>"


JOUR = r"(\d{1,2})(?:er)? (" + "|".join(MOIS) + r") (\d{4})"
LEGAL_TITLE = re.compile(rf"Arrêté du {JOUR} relatif à la fixation du taux de l'intérêt légal")
JORF = re.compile(rf"JORF n°\d{{4}} du {JOUR}(?:, NOR [A-Z]{{4}}\d{{7}}[A-Z])?")
#: The two forms of an Official Journal C reference: by issue, then (since October 2023) by act.
OJ_ISSUE = re.compile(r"OJ C ([1-9]\d*)/\d+ of (\d{4}-\d{2}-\d{2}) \((\d{4})/C ([1-9]\d*)/(\d+)\)")
OJ_ACT = re.compile(
    r"OJ C, C/(\d{4})/([1-9]\d*) of (\d{4}-\d{2}-\d{2})"
    r" \(ELI http://data\.europa\.eu/eli/C/(\d{4})/([1-9]\d*)/oj\)"
)
#: How each is written, as a refusal shows it.
TITLE_FORM = "« Arrêté du 17 décembre 2026 relatif à la fixation du taux de l'intérêt légal »"
JORF_FORM = "« JORF n°0300 du 24 décembre 2026, NOR ECOT2635111A » (the NOR may be left out)"
OJ_FORM = (
    "« OJ C 295/4 of 2022-08-02 (2022/C 295/04) » or « OJ C, C/2026/3581 of 2026-07-02"
    " (ELI http://data.europa.eu/eli/C/2026/3581/oj) »"
)
#: The sites, and a text's one page there: an arrêté's by its title, an act's by its CELEX number.
LIBREJUSTICE = "https://librejustice.fr/norm/"
ARRETE_PAGE = LIBREJUSTICE + "fr/"
EUR_LEX = "https://eur-lex.europa.eu/"
ACT_PAGE = EUR_LEX + "legal-content/EN/TXT/HTML/?uri="


def _jour(text: str, pattern: re.Pattern[str], form: str) -> date | str:
    """The day a title or a JORF reference prints, or why there is none."""
    m = pattern.fullmatch(text)
    if m is None:
        return f"not written like {form}"
    day, month, year = m.groups()
    try:
        return date(int(year), MOIS.index(month) + 1, int(day))
    except ValueError:
        return f"« {day} {month} {year} » is not a day"


def _slug(title: str) -> str:
    """LibreJustice's address of a text: its title, unaccented, the words joined by hyphens."""
    plain = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", plain.replace("'", " ")).strip("-")


def _oj_act(reference: str) -> tuple[str, date] | str:
    """An OJ C reference → the CELEX number of the act it names and the issue's day, or why it
    names none."""
    if m := OJ_ISSUE.fullmatch(reference):
        issue, on, year, again, act = m.groups()
        if issue != again or on[:4] != year:
            return f"« OJ C {issue} of {on} » and « {year}/C {again}/{act} » are not one act"
        celex = f"CELEX:C{year}/{int(issue):03d}/{int(act):02d}"
    elif m := OJ_ACT.fullmatch(reference):
        year, act, on, eli_year, eli_act = m.groups()
        if (year, act) != (eli_year, eli_act):
            return f"« C/{year}/{act} » and its ELI « C/{eli_year}/{eli_act} » are not one act"
        celex = f"CELEX:C/{year}/{int(act):05d}"
    else:
        return f"not written like {OJ_FORM}"
    issued = _day(on)
    return f"{on} is not a day" if issued is None else (celex, issued)


def _rank(day: date) -> int:
    """The rank of the day's semester: consecutive semesters, consecutive ranks."""
    return 2 * day.year + (day.month > 6)


def _day_words(day: date) -> str:
    return f"1 {MONTHS[day.month - 1]} {day.year}"


def _check_legal_source(e: Entry, where: str, errors: list[str]) -> None:
    """The title, the URL and the JORF reference are one arrêté's, of the semester before the one
    whose rates it sets (review DL-2). A title that is no arrêté's gives no page to compare."""
    signed = _jour(e.source.title, LEGAL_TITLE, TITLE_FORM)
    start = semester_start(e.valid_from)
    if isinstance(signed, str):
        errors.append(f"{where}.source.title: {signed}")
    elif _rank(signed) + 1 != _rank(start):
        errors.append(
            f"{where}.source.title: the arrêté of {signed} is not from the semester before"
            f" {semester_of(start)}"
        )
    page = ARRETE_PAGE + _slug(e.source.title)
    if not e.source.url.startswith(LIBREJUSTICE):
        errors.append(
            f"{where}.source.url: a legal rate is read on {LIBREJUSTICE}, not {e.source.url}"
        )
    if isinstance(signed, date) and e.source.url != page:
        errors.append(f"{where}.source.url: not the page of its title's arrêté ({page})")
    if e.source.reference is None:
        if e.source.published_on is not None:
            errors.append(f"{where}.source.reference: a publication date comes with its JORF issue")
        return
    issued = _jour(e.source.reference, JORF, JORF_FORM)
    if isinstance(issued, str):
        errors.append(f"{where}.source.reference: {issued}")
    elif e.source.published_on != issued:
        errors.append(
            f"{where}.source.published_on: {e.source.published_on} is not the day of its"
            f" reference ({issued})"
        )


def _check_oj_source(s: Source | Corrigendum, where: str, errors: list[str]) -> None:
    """The URL is the page of the act the OJ reference names, of the publication's day (review
    DL-2): the English HTML page by CELEX number, the one the quote is read on. The act's other
    pages are refused too, and the reason gives the page."""
    act = _oj_act(s.reference or "")
    if isinstance(act, str):
        errors.append(f"{where}.reference: {act}")
        return
    celex, issued = act
    page = ACT_PAGE + celex
    if s.url != page:
        errors.append(f"{where}.url: not the page of the act its reference names ({page})")
    if s.published_on != issued:
        errors.append(
            f"{where}.published_on: {s.published_on} is not the day of its reference ({issued})"
        )


def _check_legal(e: Entry, where: str, errors: list[str]) -> None:
    _check_legal_source(e, where, errors)
    if e.valid_from != semester_start(e.valid_from):
        errors.append(
            f"{where}.valid_from: a legal rate starts a semester (1 January or 1 July),"
            f" not {e.valid_from}"
        )
    heads = LEGAL_HEAD.findall(e.source.quote)
    want = ("premier" if e.valid_from.month <= 6 else "second", str(e.valid_from.year))
    if heads != [want]:
        named = ", ".join(" semestre ".join(h) for h in heads) or "none"
        errors.append(
            f"{where}.source.quote: it must print « Pour le {want[0]} semestre {want[1]}, le taux"
            f" de l'intérêt légal est fixé : » once (the semester of {e.valid_from}), with plain"
            f" spaces; the semesters it sets: {named}"
        )
    printed = LEGAL_LINE[e.index].findall(e.source.quote)
    if len(printed) != 1:
        errors.append(
            f"{where}.source.quote: no single {LEGAL_WORDS[e.index]} in it, with plain spaces"
        )
    elif printed[0] != comma(e.rate_percent):
        errors.append(
            f"{where}.rate_percent: {comma(e.rate_percent)} % is not the value its quote prints"
            f" ({printed[0]} %)"
        )
    if e.corrigendum is not None:
        errors.append(f"{where}.corrigendum: none for a legal rate (a correction is a revision)")


def _check_ecb_corrigendum(
    e: Entry, c: Corrigendum, notice: tuple[str, str, str], where: str, errors: list[str]
) -> None:
    printed = notice[0]
    words = _day_words(e.valid_from)
    reads, fors = ECB_READ.findall(c.quote), ECB_FOR.findall(c.quote)
    if len(reads) != 1 or len(fors) != 1:
        words = LQ + ECB_WORDS + RQ
        errors.append(
            f"{where}.corrigendum.quote: no single « for {words} » and « read {words} » in it,"
            " with plain spaces"
        )
        return
    if fors[0] != notice or f"1 {reads[0][1]} {reads[0][2]}" != words:
        errors.append(
            f"{where}.corrigendum.quote: it does not correct this notice's"
            f" « {printed} % on {words} »"
        )
    if comma(e.rate_percent) != reads[0][0]:
        errors.append(
            f"{where}.rate_percent: {comma(e.rate_percent)} % is not the corrigendum's corrected"
            f" value ({reads[0][0]} %; the notice printed {printed} %)"
        )
    if c.published_on > e.read_on:
        errors.append(f"{where}.read_on: before the corrigendum's publication")


def _check_ecb(e: Entry, where: str, errors: list[str]) -> None:
    urls = [("source", e.source.url)] + (
        [("corrigendum", e.corrigendum.url)] if e.corrigendum else []
    )
    for name, url in urls:
        if not url.startswith(EUR_LEX):
            errors.append(f"{where}.{name}.url: an ECB value is read on {EUR_LEX}, not {url}")
    if e.valid_from.day != 1:
        errors.append(
            f"{where}.valid_from: an OJ notice gives the rate on the first day of a month,"
            f" not {e.valid_from}"
        )
    if e.source.published_on is None:
        errors.append(f"{where}.source.published_on: an OJ notice's publication date is known")
    _check_oj_source(e.source, f"{where}.source", errors)
    if e.corrigendum is not None:
        _check_oj_source(e.corrigendum, f"{where}.corrigendum", errors)
    words = _day_words(e.valid_from)
    found = ECB_VALUE.findall(e.source.quote)
    if len(found) != 1:
        errors.append(f"{where}.source.quote: no single « {ECB_WORDS} » in it, with plain spaces")
        return
    printed, month, year = found[0]
    if f"1 {month} {year}" != words:
        errors.append(f"{where}.source.quote: the notice is for 1 {month} {year}, not {words}")
    if f"{printed} % on 1 {month} {year}" not in e.source.title:
        errors.append(
            f"{where}.source.title: it must print « {printed} % on 1 {month} {year} », with plain"
            " spaces"
        )
    if e.corrigendum is not None:
        _check_ecb_corrigendum(e, e.corrigendum, found[0], where, errors)
    elif comma(e.rate_percent) != printed:
        errors.append(
            f"{where}.rate_percent: {comma(e.rate_percent)} % is not the value its quote prints"
            f" ({printed} %)"
        )


def _check_entry(e: Entry, where: str, seen: dict[Key, int], errors: list[str]) -> None:
    if (e.revision == 1) != (e.reason is None):
        errors.append(
            f"{where}.reason: a correction (revision ≥ 2) states its reason, an original has none"
        )
    if e.revision > 1 and (e.index, e.valid_from, e.revision - 1) not in seen:
        errors.append(f"{where}.revision: revision {e.revision} follows revision {e.revision - 1}")
    if e.source.published_on is not None and e.source.published_on > e.read_on:
        errors.append(f"{where}.read_on: before the source's publication")
    if e.index == "ecb_mro":
        _check_ecb(e, where, errors)
    else:
        _check_legal(e, where, errors)


def _check_legal_pairs(name: str, entries: list[Entry], errors: list[str]) -> None:
    """One arrêté sets both legal rates of a semester."""
    originals: dict[tuple[str, date], Entry] = {
        (e.index, e.valid_from): e for e in entries if e.revision == 1
    }
    for start in sorted({d for _, d in originals}):
        consumer, other = (originals.get((i, start)) for i in FILES["legal_rate"])
        if consumer is None or other is None:
            lacking = "legal_rate_consumer_creditor" if consumer is None else "legal_rate_other"
            errors.append(f"{name}: {semester_of(start)} has no {lacking} (one arrêté sets both)")
        elif consumer.source != other.source:
            differ = ", ".join(
                k
                for k in Source.model_fields
                if getattr(consumer.source, k) != getattr(other.source, k)
            )
            errors.append(
                f"{name}: {semester_of(start)}: both rates come from one arrêté, so from the same"
                f" source ({differ} differ)"
            )


def parse_text(text: str, name: str) -> list[Entry]:
    """The entries of one rate-table file (`name`: legal_rate.yaml or ecb_mro.yaml)."""
    table = name.removesuffix(".yaml")
    errors: list[str] = []
    try:
        node = yaml.compose(text)
        if node is not None:
            _scan(node, name, errors)
        raw = None if errors else yaml.safe_load(text)
    except UNREADABLE as exc:
        raise RateTableError(f"{name}: not readable as a rate table ({exc})") from exc
    if node is None:
        raise RateTableError(f"{name}: empty")
    if errors:
        raise RateTableError("\n".join(errors))
    try:
        parsed = RateTableFile.model_validate(raw)
    except ValidationError as exc:
        raise RateTableError(
            "\n".join(
                f"{name}: {'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors()
            )
        ) from exc
    if parsed.table != table:
        errors.append(f"{name}: declares table {parsed.table}")
    seen: dict[Key, int] = {}
    for i, e in enumerate(parsed.entries):
        where = f"{name}: entries[{i}] ({e.index} {e.valid_from} r{e.revision})"
        if e.index not in FILES.get(table, ()):
            errors.append(f"{where}: {e.index} is not an index of {name}")
        if e.key in seen:
            errors.append(f"{where}: this key appears twice (entries[{seen[e.key]}])")
        seen.setdefault(e.key, i)
        _check_entry(e, where, seen, errors)
    if table == "legal_rate":
        _check_legal_pairs(name, parsed.entries, errors)
    if errors:
        raise RateTableError("\n".join(errors))
    return list(parsed.entries)


def parse_file(path: Path) -> list[Entry]:
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise RateTableError(f"{path.name}: not UTF-8 ({exc})") from exc
    return parse_text(text, path.name)


def load_entries(root: Path = RATE_TABLES) -> list[Entry]:
    """Every entry of every rate table under `root` (a missing file has no entries)."""
    out: list[Entry] = []
    for table in FILES:
        path = root / f"{table}.yaml"
        if path.exists():
            out += parse_file(path)
    return sorted(out, key=lambda e: e.key)


def book(root: Path = RATE_TABLES) -> RateBook:
    return RateBook(e.row() for e in load_entries(root))


# -- the database ---------------------------------------------------------------------------------


def fetch_rows(conn: psycopg.Connection[Any]) -> list[RateRow]:
    """public.rate_value as the engine reads it, with each row's recording time (« as known
    at »)."""
    return [
        RateRow(
            id=r[0],
            index=r[1],
            valid_from=r[2],
            valid_to=r[3],
            revision=r[4],
            micro=r[5],
            supersedes_id=r[6],
            recorded_at=r[7],
        )
        for r in conn.execute(
            """select id, rate_index, valid_from, valid_to, revision, rate_micro, supersedes_id,
                      recorded_at
               from public.rate_value order by rate_index, valid_from, revision"""
        )
    ]


# -- the generated migration rows (`make rates`) ---------------------------------------------------

INSERT = (
    "insert into public.rate_value (id, rate_index, periodicity, valid_from, valid_to, revision,\n"
    "  rate_percent, source_title, source_url, source_article, source_reference,"
    " source_published_on, source_quote,\n"
    "  corrigendum_title, corrigendum_url, corrigendum_reference, corrigendum_published_on,"
    " corrigendum_quote,\n"
    "  note, read_on, supersedes_id, reason)"
)


def _lit(v: object) -> str:
    if v is None:
        return "null"
    if isinstance(v, int):
        return str(v)
    return "'" + str(v).replace("'", "''") + "'"


def _iso(d: date | None) -> str | None:
    return d.isoformat() if d is not None else None


def _values(e: Entry) -> str:
    c = e.corrigendum
    parts = [
        _lit(str(e.row_id)),
        _lit(e.index),
        _lit(e.periodicity),
        _lit(e.valid_from.isoformat()),
        _lit(e.valid_to.isoformat()),
        _lit(e.revision),
        e.rate_percent,  # a validated decimal string: the published value, exactly
        _lit(e.source.title),
        _lit(e.source.url),
        _lit(e.source.article),
        _lit(e.source.reference),
        _lit(_iso(e.source.published_on)),
        _lit(e.source.quote),
        _lit(c.title if c else None),
        _lit(c.url if c else None),
        _lit(c.reference if c else None),
        _lit(_iso(c.published_on) if c else None),
        _lit(c.quote if c else None),
        _lit(e.note),
        _lit(e.read_on.isoformat()),
        _lit(str(e.supersedes_id) if e.supersedes_id else None),
        _lit(e.reason),
    ]
    return "(" + ", ".join(parts) + ")"


def render_block(entries: Iterable[Entry]) -> str:
    """The block of a migration holding these entries, markers included (no trailing newline)."""
    rows = sorted(entries, key=lambda e: e.key)
    head = f"{BEGIN} (generated from worker/rate_tables by `make rates`; do not edit by hand)"
    if not rows:
        return f"{head}\n{END}"
    lines = [head, INSERT, "values"]
    for i, e in enumerate(rows):
        lines.append(f"  -- rate {e.index} {e.valid_from.isoformat()} r{e.revision}")
        lines.append("  " + _values(e) + (";" if i == len(rows) - 1 else ","))
    lines.append(END)
    return "\n".join(lines)


def _blocks(migrations: Path, problems: list[str]) -> dict[Path, list[Key]]:
    """Each migration's generated block and the keys it lists."""
    blocks: dict[Path, list[Key]] = {}
    for path in sorted(migrations.glob("*.sql")):
        found = BLOCK.findall(path.read_text(encoding="utf-8"))
        if len(found) > 1:
            problems.append(f"{path.name}: more than one `make rates` block")
        elif found:
            blocks[path] = [
                (m[0], date.fromisoformat(m[1]), int(m[2])) for m in KEY.findall(found[0])
            ]
    return blocks


def _plan(migrations: Path, tables: Path, into: Path | None) -> tuple[dict[Path, str], list[str]]:
    """The migrations' new texts and the problems found (entries in no block, keys no longer in
    the YAML or in two blocks)."""
    entries = {e.key: e for e in load_entries(tables)}
    problems: list[str] = []
    blocks = _blocks(migrations, problems)
    placed: set[Key] = set()
    for path, keys in blocks.items():
        for k in keys:
            name = f"rate {k[0]} {k[1]} r{k[2]}"
            if k not in entries:
                problems.append(f"{path.name}: {name} is no longer in the YAML (never deleted)")
            elif k in placed:
                problems.append(f"{path.name}: {name} is in two migrations")
            placed.add(k)
    unplaced = sorted(k for k in entries if k not in placed)
    target = next((p for p in blocks if into is not None and p.resolve() == into.resolve()), None)
    latest = max(migrations.glob("*.sql"), key=lambda p: p.name, default=None)
    late = latest is not None and into is not None and into.resolve() == latest.resolve()
    if unplaced and into is not None and not into.is_file():
        problems.append(f"{into}: no such file: create it with an empty `{BEGIN}` … `{END}` block")
    elif unplaced and into is not None and not late:
        # forward-only (review CDU-1): new entries never go into an earlier, applied migration
        problems.append(
            f"{into}: not the latest migration ({latest.name if latest else 'none'}): new"
            " entries go into a new migration that sorts last"
        )
    elif unplaced and into is None:
        first = unplaced[0]
        problems.insert(
            0,
            f"{len(unplaced)} rate entries have no migration (first: {first[0]} {first[1]}"
            f" r{first[2]}): run make rates INTO=<a new migration holding an empty"
            f" `{BEGIN}` … `{END}` block>",
        )
    elif unplaced and target is None:
        problems.append(f"{into}: no single `{BEGIN}` … `{END}` block to write into")
    elif unplaced and target is not None:
        blocks[target] = blocks[target] + unplaced
    out: dict[Path, str] = {}
    for path, keys in blocks.items():
        text = path.read_text(encoding="utf-8")
        block = render_block(entries[k] for k in keys if k in entries)
        m = BLOCK.search(text)
        new = text if m is None else text[: m.start()] + block + text[m.end() :]
        if new != text:
            out[path] = new
    return out, problems


def check(migrations: Path = MIGRATIONS, tables: Path = RATE_TABLES) -> list[str]:
    """Everything that keeps the migrations from holding exactly the YAML (empty: in sync)."""
    out, problems = _plan(migrations, tables, None)
    return problems + [f"{p.name}: its `make rates` block differs from the YAML" for p in out]


def write(
    migrations: Path = MIGRATIONS, tables: Path = RATE_TABLES, into: Path | None = None
) -> list[Path]:
    """Re-render every block from the YAML; new entries go into `into`. Refuses, writing
    nothing, on any problem."""
    out, problems = _plan(migrations, tables, into)
    if problems:
        raise RateTableError("\n".join(problems))
    for path, text in out.items():
        path.write_text(text, encoding="utf-8")
    return sorted(out)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m collectoo_worker.rate_tables")
    sub = parser.add_subparsers(dest="cmd", required=True)
    w = sub.add_parser("write", help="re-render the migrations' generated rate rows")
    w.add_argument("--into", type=Path, default=None, help="the migration taking new entries")
    sub.add_parser("check", help="fail unless the migrations hold exactly the YAML")
    args = parser.parse_args(argv)
    try:
        if args.cmd == "write":
            for p in write(into=args.into):
                print(f"wrote {p}")
            return 0
        problems = check()
    except RateTableError as exc:
        print(exc, file=sys.stderr)
        return 1
    for problem in problems:
        print(problem, file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
