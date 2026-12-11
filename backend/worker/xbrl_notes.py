"""Investees, mainland China investments and text-block fingerprints from the MOPS XBRL archives (Issue #1466).

The quarterly archive ``worker.quarterly_xbrl`` and ``worker.quarterly_statements``
read also carries the notes of every company's report (#1458 report 7591263387):

- ``xbrl_investees``: the investee table, one investee a row.  The general table
  (``NamesLocationsAndRelatedInformationOfInvestees…``; every format) is
  ``table_kind`` ``general``; banks and holdings file theirs as
  ``InformationOnInvesteeCompanies``, ``table_kind`` ``bank`` (ownership, book value
  and recognised income only).  ``LocationCode`` is mapped by
  ``xbrl_location_codes.json`` (made from the archives' own ``Location`` text, no
  request; decision 7596072698) to a tax haven flag; a code the file lacks keeps the
  flag NULL and is listed in the result, never guessed.
- ``xbrl_mainland_investees``: three kinds of rows (decision 7596071899):
  ``investee`` (``InformationOfInvestmentInMainlandChina``, one mainland investee),
  ``limit`` (``LimitOnInvestmentInMainlandChina``, one Taiwan investor company and its
  Investment Commission amounts) and ``guarantee`` (an
  ``EndorsementGuaranteeProvidedToOthers`` whose
  ``EndorsementsGuaranteesProvidedToCompanyInMainlandChina`` is ``Y``; a blank or
  other flag is counted, not guessed).
- ``xbrl_text_blocks``: ``TEXT_ELEMENTS``, one company, quarter and element a row
  with the sha256 and the characters of the text, never the text.  Every company
  read gets all of them; ``present`` false is "read, the block is not there", and a
  company without rows was not read.

Amounts are thousand NTD (the XBRL's NTD / 1,000, as ``quarterly_statements``),
ownership the filed ratio (1.0 is 100%), a cell not filed NULL, never 0.  Who gets
rows is #1083's rule: an instrument whose ``t163sb04`` (or snapshot) row of the
quarter has the archive's EPS, and ``delisted``／``transferred`` instruments with a
bar in ``quarterly_xbrl``'s window; one member a company, consolidated first
(``quarterly_xbrl.best_members``).  ``announcement_date`` is the first session after
the day the quarter's Chinese statements were uploaded (``financial_report_filings``,
#1096), or after the statutory deadline when there is no upload.

``apply_notes`` reads the archive directory ``fundamentals xbrl-fetch`` filled, no
request, one ``xbrl_notes_backfill`` run and one commit a quarter; a rerun changes
nothing.  Research database only, holding maintenance mode (``worker.cli``).
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import time
import zipfile
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

from sqlalchemy import select
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from app.clock import utcnow
from app.db import SessionLocal
from app.models import (
    FundamentalSnapshot,
    IngestionRun,
    Instrument,
    RawPayload,
    XbrlInvestee,
    XbrlMainlandInvestee,
    XbrlTextBlock,
)
from app.raw_paths import read_raw_file
from worker import quarterly_fundamentals as qf
from worker import quarterly_xbrl as qx
from worker.quarterly_fundamentals import Quarter
from worker.quarterly_statements import IDENTITY_SOURCES
from worker.report_filings import filing_dates

SOURCE = qx.SOURCE  # mops_tifrs_zip
RUN_TYPE = "xbrl_notes_backfill"
MemberError = qx.MemberError

LOCATION_FILE = Path(__file__).with_name("xbrl_location_codes.json")

# The 13 text blocks of #1458 (DATA_SOURCES「轉投資、赴大陸投資與文字段」).  Each is
# read where it stands outside every tuple, but ``Description``: only inside the
# ``Others`` tuples (其他重大會計政策); elsewhere it describes a subsidiary.
TEXT_ELEMENTS = (
    "AccountantsReportBody",
    "SourcesOfUncertaintyFromSignificantAccountingJudgmentsAssumptionsAndEstimations",
    "ApplicationOfNewlyIssuedOrAmendedStandardsAndInterpretations",
    "RevenueRecognition",
    "IncomeTax",
    "HistoryAndOrganization",
    "Description",
    "PrinciplesOfConsolidation",
    "FinancialInstruments",
    "OtherTransactionWithRelatedParties",
    "DescriptionOtherItemBody",
    "DescriptionEmphasizeItemBody",
    "Note-InformationOfInvestmentInMainlandChina",
)
OTHERS_TUPLE = "Others"
TUPLE_TEXT = {"Description": OTHERS_TUPLE}

INVESTEE_TABLES = {
    "NamesLocationsAndRelatedInformationOfInvesteesOverWhichTheCompanyExercisesSignificantInfluence": "general",
    "InformationOnInvesteeCompanies": "bank",
}
MAINLAND_TUPLE = "InformationOfInvestmentInMainlandChina"
LIMIT_TUPLE = "LimitOnInvestmentInMainlandChina"
GUARANTEE_TUPLE = "EndorsementGuaranteeProvidedToOthers"
GUARANTEE_FLAG = "EndorsementsGuaranteesProvidedToCompanyInMainlandChina"
ROW_KINDS = ("investee", "limit", "guarantee")

# (column, element, reader): ``text`` a string, ``amount`` thousand NTD, ``number``
# as filed (shares, ratios).
INVESTEE_FIELDS: dict[str, tuple[tuple[str, str, str], ...]] = {
    "general": (
        ("investor_name", "CompanyNameOfTheInvestor", "text"),
        ("investee_name", "CompanyNameOfTheInvestee", "text"),
        ("location_code", "LocationCode", "text"),
        ("location_name", "Location", "text"),
        ("main_business", "MainBusinessesAndProducts", "text"),
        ("original_investment_end", "EndingBalance3", "amount"),
        ("original_investment_begin", "BeginningBalance", "amount"),
        ("shares", "NumberOfShares1", "number"),
        ("ownership", "PercentageOfOwnership1", "number"),
        ("book_value", "BookValue1", "amount"),
        ("investee_net_income", "NetIncomeLossesOfTheInvestee", "amount"),
        ("investment_income", "InvestmentIncomeLossesRecognized1", "amount"),
    ),
    "bank": (
        ("investor_name", "CompanyNameOfTheInvestor", "text"),
        ("investee_name", "CompanyNameOfTheInvestee", "text"),
        ("location_code", "LocationCode", "text"),
        ("location_name", "Location", "text"),
        ("main_business", "MainBusinessesAndProducts", "text"),
        ("ownership", "PercentageOfOwnershipAtTheEndingOfThePeriod", "number"),
        ("book_value", "BookValueOfInvestment", "amount"),
        ("investment_income", "InvestmentIncomeLossesRecognized1", "amount"),
    ),
}
INVESTEE_NAME = "CompanyNameOfTheInvestee"
INVESTEE_COLUMNS = (
    "investor_name",
    "investee_name",
    "location_code",
    "location_name",
    "location_tax_haven",
    "main_business",
    "original_investment_end",
    "original_investment_begin",
    "shares",
    "ownership",
    "book_value",
    "investee_net_income",
    "investment_income",
)
MAINLAND_FIELDS: dict[str, tuple[tuple[str, str, str], ...]] = {
    "investee": (
        ("name", "CompanyNameOfTheInvesteeInMainlandChina", "text"),
        ("main_business", "MainBusinessesAndProducts", "text"),
        ("paid_in_capital", "TotalAmountOfPaid-inCapital", "amount"),
        ("investment_method", "MethodOfInvestment", "text"),
        (
            "outflow_begin",
            "AccumulatedOutflowOfInvestmentFromTaiwanAtTheBeginningOfThePeriod",
            "amount",
        ),
        ("outflow", "Outflow", "amount"),
        ("inflow", "Inflow", "amount"),
        (
            "outflow_end",
            "AccumulatedOutflowOfInvestmentFromTaiwanAtTheEndOfThePeriod",
            "amount",
        ),
        ("investee_net_income", "NetIncomeLossesOfTheInvestee", "amount"),
        (
            "ownership",
            "PercentageOfOwnershipThroughDirectAndIndirectInvestmentByTheCompany",
            "number",
        ),
        ("investment_income", "InvestmentIncomeLossesRecognized2", "amount"),
        ("book_value", "BookValueAtTheEndOfThePeriod", "amount"),
        (
            "repatriated_end",
            "AccumulatedInwardRemittanceOfEarningsAsOfTheEndOfThePeriod",
            "amount",
        ),
    ),
    "limit": (
        ("name", "NameOfTheCompany", "text"),
        (
            "limit_accumulated",
            "AccumulatedInvestmentInMainlandChinaAtTheEndOfThePeriod",
            "amount",
        ),
        (
            "limit_authorized",
            "InvestmentAmountAuthorizedByTheInvestmentCommissionOfMOEA",
            "amount",
        ),
        (
            "limit_upper",
            "UpperLimitOnInvestmentInMainlandChinaImposedByTheInvestmentCommissionOfMOEA",
            "amount",
        ),
    ),
    "guarantee": (
        ("investor_name", "CompanyNameOfTheEndorserGuarantor", "text"),
        ("name", "NameOfTheCompany", "text"),
        ("guarantee_balance", "EndingBalance2", "amount"),
        ("guarantee_used", "ActualAmountProvided", "amount"),
    ),
}
MAINLAND_TUPLES = {
    "investee": MAINLAND_TUPLE,
    "limit": LIMIT_TUPLE,
    "guarantee": GUARANTEE_TUPLE,
}
MAINLAND_COLUMNS = (
    "investor_name",
    "name",
    "main_business",
    "paid_in_capital",
    "investment_method",
    "outflow_begin",
    "outflow",
    "inflow",
    "outflow_end",
    "investee_net_income",
    "ownership",
    "investment_income",
    "book_value",
    "repatriated_end",
    "limit_accumulated",
    "limit_authorized",
    "limit_upper",
    "guarantee_balance",
    "guarantee_used",
)
TEXT_COLUMNS = ("present", "sha256", "chars", "pieces")
COMMON_COLUMNS = (
    "announcement_date",
    "announcement_basis",
    "report_kind",
    "industry_code",
    "source",
    "data_as_of",
)
FILING_BASIS = "filing_upload"
DEADLINE_BASIS = "statutory_deadline"
UNKNOWN_CODES_LISTED = 200


# --- the location codes -------------------------------------------------------------------


def load_location_codes(path: Path = LOCATION_FILE) -> dict[str, bool]:
    """{code: tax haven} of the location code file."""

    stored = json.loads(path.read_text(encoding="utf-8"))
    return {code: bool(item["tax_haven"]) for code, item in stored["codes"].items()}


# --- one instance -------------------------------------------------------------------------


@dataclass
class Group:
    """One outermost tuple: its local name and every fact below it, by local name."""

    name: str
    facts: dict[str, list[ElementTree.Element]] = field(default_factory=dict)


def _fact_name(element: ElementTree.Element) -> str:
    return (element.get("name") or "").rsplit(":", 1)[-1]


@dataclass
class _Walk:
    """What one walk of an instance found: facts outside tuples, outermost tuples,
    and (inline) the tuple ids and the facts and tuples placed by ``tupleRef``."""

    top: list[tuple[str, ElementTree.Element]] = field(default_factory=list)
    groups: list[Group] = field(default_factory=list)
    ids: dict[str, tuple[str, str]] = field(default_factory=dict)
    refs: list[tuple[str, str]] = field(default_factory=list)


def _collect(
    element: ElementTree.Element, inline: bool, owner: Group | None, walk: _Walk
) -> None:
    """Facts outside tuples into ``walk.top``, every outermost tuple into ``walk.groups``.

    Inline XBRL nests ``ix:tuple`` elements in the HTML; the XML instance nests the
    tuple elements themselves (a child element without ``contextRef``).  A nested
    tuple's facts belong to its outermost tuple.  An inline fact or tuple may instead
    name its tuple by ``tupleRef`` (the banks' 逾期放款 table does): it is set aside in
    ``walk.refs`` and checked by ``_check_refs``, never read.
    """

    for child in element:
        local = qx._local(child.tag)
        if inline:
            if local == "tuple":
                kind, name = "tuple", _fact_name(child)
            elif local in ("nonNumeric", "nonFraction"):
                kind, name = "fact", _fact_name(child)
            else:
                _collect(child, inline, owner, walk)
                continue
            ref = child.get("tupleRef")
            if ref is not None:
                walk.refs.append((name, ref))
                if kind == "tuple":
                    if child.get("tupleID"):
                        walk.ids[child.get("tupleID")] = ("ref", ref)
                    # Its own facts go with it, out of every table read here.
                    _collect(child, inline, Group(f"{REF_MARK}{ref}"), walk)
                continue
        elif len(child) and child.get("contextRef") is None:
            kind, name = "tuple", local
        else:
            kind, name = "fact", local
        if kind == "tuple":
            group = owner
            if group is None:
                group = Group(name)
                walk.groups.append(group)
            if inline and child.get("tupleID"):
                walk.ids[child.get("tupleID")] = ("tuple", group.name)
            _collect(child, inline, group, walk)
        elif owner is None:
            walk.top.append((name, child))
        else:
            owner.facts.setdefault(name, []).append(child)


REF_MARK = "tupleRef:"
READ_TUPLES = (
    frozenset(INVESTEE_TABLES)
    | frozenset(MAINLAND_TUPLES.values())
    | frozenset(TUPLE_TEXT.values())
)


def _check_refs(walk: _Walk) -> None:
    """MemberError when a ``tupleRef`` leads into a tuple read here (its facts would
    be missed) or to no tuple at all; any other (the banks' 逾期放款) is left alone."""

    for name, ref in walk.refs:
        if name in READ_TUPLES or name in TEXT_ELEMENTS:
            raise MemberError(f"{name} names its tuple by tupleRef")
        seen: set[str] = set()
        while True:
            if ref in seen or ref not in walk.ids:
                raise MemberError(
                    f"{name} names a tuple by tupleRef that is not there: {ref}"
                )
            seen.add(ref)
            kind, target = walk.ids[ref]
            if kind == "tuple" and not target.startswith(REF_MARK):
                break
            ref = target.removeprefix(REF_MARK)
        if target in READ_TUPLES:
            raise MemberError(f"{name} names its tuple by tupleRef, inside {target}")


def _text(element: ElementTree.Element) -> str | None:
    """The text, whitespace runs as one space; None when nil or blank."""

    if element.get(qx._XSI_NIL) == "true":
        return None
    text = " ".join("".join(element.itertext()).split())
    return text or None


def _number(element: ElementTree.Element, inline: bool) -> Decimal | None:
    if not inline:
        return qx._plain_value(element)
    if qx._local(element.tag) != "nonFraction":
        raise MemberError(f"{_fact_name(element)} is not a number")
    return qx._inline_value(element)


def _read(group: Group, element: str, reader: str, inline: bool) -> Any:
    found = group.facts.get(element, [])
    if not found:
        return None
    if reader == "text":
        values = {_text(item) for item in found}
    else:
        values = {_number(item, inline) for item in found}
    if len(values) > 1:
        raise MemberError(f"{group.name} has {len(found)} {element} that disagree")
    value = values.pop()
    if value is None or reader == "text":
        return value
    if reader == "amount":
        return float(value / 1000)
    return float(value)


@dataclass(frozen=True)
class TextBlock:
    present: bool
    sha256: str | None
    chars: int | None
    pieces: int


XML_LANG = "{http://www.w3.org/XML/1998/namespace}lang"
_CJK = re.compile(r"[぀-ヿ㐀-鿿豈-﫿]")
_LATIN = re.compile(r"[A-Za-z]")
# XML (2013-2018) facts carry no language.  In 2013Q4 and 2014Q4 every fact the text
# blocks join that has no CJK character has either at most 3 Latin letters (the
# placeholders "N", "Y", "(a)") or at least 11 (English reports and emphasis titles,
# e.g. "Emphasis of Matter"); none in between (#1466 review).
ENGLISH_MIN_LETTERS = 4


def _english(element: ElementTree.Element, text: str, inline: bool) -> bool:
    """Whether a text-block fact is the English version, left out of its block.

    Inline: its own ``xml:lang`` is ``en`` or ``en-*`` (the 2019+ instances set it on
    each ``ix:nonNumeric``, never on an ancestor).  XML: no CJK character and at least
    ENGLISH_MIN_LETTERS Latin letters.
    """

    if inline:
        lang = (element.get(XML_LANG) or "").lower()
        return lang == "en" or lang.startswith("en-")
    return not _CJK.search(text) and len(_LATIN.findall(text)) >= ENGLISH_MIN_LETTERS


@dataclass
class Notes:
    """One member's rows: investees, mainland rows, text blocks and its EPS."""

    investees: list[tuple[str, int, dict[str, Any]]]
    mainland: list[tuple[str, int, dict[str, Any]]]
    texts: dict[str, TextBlock]
    eps: float | None
    tuples_without_name: int = 0
    guarantee_flags: Counter = field(default_factory=Counter)
    # English facts left out of the text blocks, by element.
    english: Counter = field(default_factory=Counter)


def _block(pieces: list[str]) -> TextBlock:
    if not pieces:
        return TextBlock(False, None, None, 0)
    joined = "\n".join(pieces)
    return TextBlock(
        True,
        hashlib.sha256(joined.encode("utf-8")).hexdigest(),
        sum(len(piece) for piece in pieces),
        len(pieces),
    )


def _refuse_split_facts(root: ElementTree.Element) -> None:
    """MemberError for an inline fact split by ``continuedAt`` or cut by ``ix:exclude``.

    This reader takes a fact's own text only, so either would leave a block short
    or with words that are not its own; none in 2022Q4 or 2023Q4 (#1466 review).
    """

    for element in root.iter():
        local = qx._local(element.tag)
        if local in ("continuation", "exclude") or element.get("continuedAt"):
            raise MemberError(f"an inline fact is split ({local}, continuedAt)")


def parse_notes(data: bytes, quarter: Quarter, *, inline: bool) -> Notes:
    """The notes of one instance (``.xml``, or inline ``.html`` when INLINE).

    MemberError for an instance ``quarterly_xbrl.parse_instance`` refuses, facts of
    one element in one row that disagree, or a layout this reader does not know.
    """

    root = qx.parse_instance(data)
    eps, _context = qx.eps_of(root, quarter)
    if inline:
        _refuse_split_facts(root)
    walk = _Walk()
    _collect(root, inline, None, walk)
    _check_refs(walk)
    top, groups = walk.top, walk.groups

    pieces: dict[str, list[str]] = {name: [] for name in TEXT_ELEMENTS}
    english: Counter = Counter()

    def join(name: str, element: ElementTree.Element) -> None:
        text = _text(element)
        if not text:
            return
        if _english(element, text, inline):
            english[name] += 1
        else:
            pieces[name].append(text)

    for name, element in top:
        if name in pieces and name not in TUPLE_TEXT:
            join(name, element)
    for group in groups:
        for name, owner in TUPLE_TEXT.items():
            if group.name != owner:
                continue
            for element in group.facts.get(name, []):
                join(name, element)
    notes = Notes([], [], {name: _block(found) for name, found in pieces.items()}, eps)
    notes.english = english

    orders: Counter = Counter()
    for group in groups:
        table = INVESTEE_TABLES.get(group.name)
        if table is not None:
            if INVESTEE_NAME not in group.facts:
                notes.tuples_without_name += 1
                continue
            row = {
                column: _read(group, element, reader, inline)
                for column, element, reader in INVESTEE_FIELDS[table]
            }
            orders[table] += 1
            notes.investees.append((table, orders[table], row))
            continue
        for kind, name in MAINLAND_TUPLES.items():
            if group.name != name:
                continue
            if kind == "guarantee":
                flag = _read(group, GUARANTEE_FLAG, "text", inline)
                notes.guarantee_flags[flag or ""] += 1
                if flag != "Y":
                    break
            row = {
                column: _read(group, element, reader, inline)
                for column, element, reader in MAINLAND_FIELDS[kind]
            }
            orders[kind] += 1
            notes.mainland.append((kind, orders[kind], row))
            break
    return notes


# --- one quarter ----------------------------------------------------------------------------


@dataclass
class QuarterCounts:
    members: int = 0
    companies: int = 0
    unreadable: int = 0
    not_in_db: int = 0
    no_identity_row: int = 0
    eps_different: int = 0
    outside_window: int = 0
    unknown_format: int = 0
    written_companies: int = 0
    # The archive, every company of best_members (in the database or not).
    archive_investee_rows: int = 0
    archive_mainland_rows: dict[str, int] = field(default_factory=dict)
    archive_text_present: dict[str, int] = field(default_factory=dict)
    # English facts left out of the text blocks, by element (archive, as above).
    archive_english_facts: dict[str, int] = field(default_factory=dict)
    tuples_without_name: int = 0
    guarantee_flags: dict[str, int] = field(default_factory=dict)
    # Rows written: {table: {"inserted": n, "updated": n, "unchanged": n, "deleted": n}}
    rows: dict[str, dict[str, int]] = field(default_factory=dict)
    groups: dict[str, int] = field(default_factory=dict)
    basis: dict[str, int] = field(default_factory=dict)
    tax_haven_rows: int = 0
    unknown_location_codes: dict[str, int] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)

    def tally(self, table: str, outcome: str) -> None:
        item = self.rows.setdefault(
            table, {"inserted": 0, "updated": 0, "unchanged": 0, "deleted": 0}
        )
        item[outcome] += 1

    @property
    def changed(self) -> int:
        return sum(
            item["inserted"] + item["updated"] + item["deleted"]
            for item in self.rows.values()
        )


def _identities(db: Session, quarter: Quarter) -> dict[int, float | None]:
    """{instrument id: EPS} of the quarter's t163sb04 and snapshot rows (#1083)."""

    found: dict[int, float | None] = {}
    for instrument_id, eps in db.execute(
        select(FundamentalSnapshot.instrument_id, FundamentalSnapshot.eps).where(
            FundamentalSnapshot.source.in_(IDENTITY_SOURCES),
            FundamentalSnapshot.period_end == quarter.period_end,
            FundamentalSnapshot.fiscal_period == f"Q{quarter.quarter}",
        )
    ):
        # Both sources name the same company; a differing pair is not that company.
        if instrument_id in found and found[instrument_id] != eps:
            found[instrument_id] = None
        else:
            found.setdefault(instrument_id, eps)
    return found


def _available(
    db: Session,
    instrument_id: int,
    quarter: Quarter,
    report_format: str,
    filings: dict[tuple[int, date], datetime],
    cache: dict[date, date],
) -> tuple[date, str]:
    """The first session after the upload day, else after the statutory deadline."""

    uploaded = filings.get((instrument_id, quarter.period_end))
    if uploaded is not None:
        day, basis = uploaded.date(), FILING_BASIS
    else:
        day, basis = qf.nominal_deadline(report_format, quarter), DEADLINE_BASIS
    if day not in cache:
        cache[day] = qf.roll_to_session(db, day + timedelta(days=1))[0]
    return cache[day], basis


def _same(row: Any, values: dict[str, Any], columns: tuple[str, ...]) -> bool:
    return all(getattr(row, column) == values.get(column) for column in columns)


def _sync(
    db: Session,
    model: Any,
    table: str,
    existing: dict[tuple, Any],
    wanted: dict[tuple, dict[str, Any]],
    columns: tuple[str, ...],
    base: dict[str, Any],
    counts: QuarterCounts,
) -> None:
    """Insert, update, keep or delete one instrument's rows of one table."""

    compared = columns + COMMON_COLUMNS
    for key, values in wanted.items():
        values = {**base, **values}
        row = existing.pop(key, None)
        if row is None:
            db.add(model(**values))
            counts.tally(table, "inserted")
        elif _same(row, values, compared):
            counts.tally(table, "unchanged")
        else:
            for column, value in values.items():
                setattr(row, column, value)
            counts.tally(table, "updated")
    for row in existing.values():
        db.delete(row)
        counts.tally(table, "deleted")


def apply_notes_quarter(
    db: Session,
    run: IngestionRun | None,
    quarter: Quarter,
    data: bytes,
    digest: str,
    fetched_at: datetime,
    *,
    locations: dict[str, bool],
    filings: dict[tuple[int, date], datetime],
) -> QuarterCounts:
    """Read one quarter's archive and write its rows (``run`` None: a dry run)."""

    counts = QuarterCounts()
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise qx.ArchiveError(f"{quarter.label} is not a whole zip: {exc}") from exc
    instruments: dict[str, list[Instrument]] = {}
    for item in db.scalars(
        select(Instrument).where(Instrument.instrument_type.in_(qx.TARGET_TYPES))
    ):
        instruments.setdefault(item.symbol, []).append(item)
    identities = _identities(db, quarter)
    period = {"period_end": quarter.period_end, "fiscal_period": f"Q{quarter.quarter}"}

    def existing_rows(model: Any, *key: str) -> dict[int, dict[tuple, Any]]:
        found: dict[int, dict[tuple, Any]] = {}
        for row in db.scalars(
            select(model).where(
                model.period_end == quarter.period_end,
                model.fiscal_period == period["fiscal_period"],
            )
        ):
            found.setdefault(row.instrument_id, {})[
                tuple(getattr(row, name) for name in key)
            ] = row
        return found

    stored_investees = existing_rows(XbrlInvestee, "table_kind", "row_order")
    stored_mainland = existing_rows(XbrlMainlandInvestee, "row_kind", "row_order")
    stored_texts = existing_rows(XbrlTextBlock, "element")
    sessions: dict[date, date] = {}
    raw: RawPayload | None = None
    unknown: Counter = Counter()
    flags: Counter = Counter()
    mainland_rows: Counter = Counter()
    text_present: Counter = Counter()
    english: Counter = Counter()
    with archive:
        members = qx.archive_members(archive, quarter)
        counts.members = len(members)
        chosen = qx.best_members(members)
        counts.companies = len(chosen)
        budget = qx.ReadBudget(qx.MAX_TOTAL_BYTES)
        for symbol in sorted(chosen):
            member = chosen[symbol]
            content = budget.read(archive, member)
            try:
                notes = parse_notes(
                    content, quarter, inline=member.name.endswith(".html")
                )
            except MemberError as exc:
                counts.unreadable += 1
                counts.errors.append(f"{member.name}: {exc}")
                continue
            counts.archive_investee_rows += len(notes.investees)
            mainland_rows.update(kind for kind, _order, _row in notes.mainland)
            text_present.update(
                name for name, block in notes.texts.items() if block.present
            )
            counts.tuples_without_name += notes.tuples_without_name
            flags.update(notes.guarantee_flags)
            english.update(notes.english)
            candidates = instruments.get(symbol, [])
            if not candidates:
                counts.not_in_db += 1
                continue
            report_format = qx.report_format_of(member.industry, quarter)
            if report_format is None:
                counts.unknown_format += 1
                continue
            for instrument in sorted(candidates, key=lambda item: item.id):
                if instrument.id in identities:
                    stored = identities[instrument.id]
                    if notes.eps is None or stored is None or notes.eps != stored:
                        counts.eps_different += 1
                        continue
                elif instrument.status in qx.TARGET_STATUSES:
                    if not qx._bar_within(db, instrument.id, quarter):
                        counts.outside_window += 1
                        continue
                else:
                    counts.no_identity_row += 1
                    continue
                counts.written_companies += 1
                group = instrument.status if instrument.status else "other"
                counts.groups[group] = counts.groups.get(group, 0) + 1
                available, basis = _available(
                    db, instrument.id, quarter, report_format, filings, sessions
                )
                counts.basis[basis] = counts.basis.get(basis, 0) + 1
                investees = {}
                for table, order, row in notes.investees:
                    code = row.get("location_code")
                    haven = locations.get(code) if code is not None else None
                    if code is not None and haven is None:
                        unknown[code] += 1
                    counts.tax_haven_rows += bool(haven)
                    investees[(table, order)] = {
                        **{column: None for column in INVESTEE_COLUMNS},
                        **row,
                        "location_tax_haven": haven,
                        "table_kind": table,
                        "row_order": order,
                    }
                mainland = {
                    (kind, order): {
                        **{column: None for column in MAINLAND_COLUMNS},
                        **row,
                        "row_kind": kind,
                        "row_order": order,
                    }
                    for kind, order, row in notes.mainland
                }
                texts = {
                    (name,): {
                        "element": name,
                        "present": block.present,
                        "sha256": block.sha256,
                        "chars": block.chars,
                        "pieces": block.pieces,
                    }
                    for name, block in notes.texts.items()
                }
                if run is None:
                    continue
                if raw is None:
                    raw = qx._raw_row(db, run, quarter, data, digest, fetched_at)
                base = {
                    "instrument_id": instrument.id,
                    **period,
                    "announcement_date": available,
                    "announcement_basis": basis,
                    "report_kind": member.kind,
                    "industry_code": member.industry,
                    "source": SOURCE,
                    "data_as_of": quarter.period_end,
                    "raw_payload_id": raw.id,
                    "collected_at": utcnow(),
                }
                for model, table, stored, wanted, columns in (
                    (
                        XbrlInvestee,
                        "xbrl_investees",
                        stored_investees,
                        investees,
                        INVESTEE_COLUMNS + ("table_kind", "row_order"),
                    ),
                    (
                        XbrlMainlandInvestee,
                        "xbrl_mainland_investees",
                        stored_mainland,
                        mainland,
                        MAINLAND_COLUMNS + ("row_kind", "row_order"),
                    ),
                    (
                        XbrlTextBlock,
                        "xbrl_text_blocks",
                        stored_texts,
                        texts,
                        TEXT_COLUMNS + ("element",),
                    ),
                ):
                    _sync(
                        db,
                        model,
                        table,
                        stored.pop(instrument.id, {}),
                        wanted,
                        columns,
                        base,
                        counts,
                    )
    counts.archive_mainland_rows = {kind: mainland_rows[kind] for kind in ROW_KINDS}
    counts.archive_text_present = {name: text_present[name] for name in TEXT_ELEMENTS}
    counts.guarantee_flags = dict(flags.most_common())
    counts.archive_english_facts = {
        name: english[name] for name in TEXT_ELEMENTS if english[name]
    }
    counts.unknown_location_codes = dict(unknown.most_common(UNKNOWN_CODES_LISTED))
    return counts


def _summary(counts: QuarterCounts) -> dict[str, Any]:
    return {name: value for name, value in vars(counts).items() if name != "errors"} | {
        "errors": counts.errors[:20],
        "changed": counts.changed,
    }


def apply_notes(
    db: Session,
    directory: Path,
    start: Quarter,
    end: Quarter,
    *,
    only_q4: bool = False,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Write the quarters of DIRECTORY's archives; stops at the first untrusted quarter."""

    targets = [
        quarter
        for quarter in qx.quarters_between(start, end)
        if not only_q4 or quarter.quarter == 4
    ]
    if not targets:
        return {"status": "failed", "error": "no quarter to read"}
    others = [quarter.label for quarter in targets if quarter.quarter != 4]
    if others:
        # Only the fourth quarters are in scope (#1466): Q1-Q3 would also need the
        # foreign issuers' Q2 deadline (#1101), which this reader does not apply.
        return {
            "status": "failed",
            "error": f"only fourth quarters are read; pass --only-q4: {', '.join(others)}",
        }
    manifest = qx.read_manifest(directory)
    absent = [
        quarter.label
        for quarter in targets
        if quarter.label not in manifest["quarters"]
        or not (directory / qx.archive_name(quarter)).exists()
    ]
    if absent:
        return {"status": "failed", "error": f"not downloaded: {', '.join(absent)}"}
    locations = load_location_codes()
    run: IngestionRun | None = None
    if not dry_run:
        now = utcnow()
        run = IngestionRun(
            run_type=RUN_TYPE,
            source="official",
            run_date=qx._taipei_day(now),
            status="running",
            started_at=now,
            data_as_of=targets[-1].period_end.isoformat(),
            metadata_json={
                "start_quarter": targets[0].label,
                "end_quarter": targets[-1].label,
                "only_q4": only_q4,
                "directory": str(directory),
            },
        )
        db.add(run)
        db.commit()
    coverage: dict[str, Any] = {}
    aborted: str | None = None
    try:
        filings = filing_dates(db)
        for quarter in targets:
            entry = manifest["quarters"][quarter.label]
            path = directory / qx.archive_name(quarter)
            started = time.monotonic()
            try:
                data = read_raw_file(path)
                digest = hashlib.sha256(data).hexdigest()
                if digest != entry.get("sha256"):
                    raise qx.ArchiveError(
                        f"{quarter.label}: {path.name} sha256 {digest} is not the manifest's"
                    )
                counts = apply_notes_quarter(
                    db,
                    run,
                    quarter,
                    data,
                    digest,
                    datetime.fromisoformat(entry["fetched_at"]),
                    locations=locations,
                    filings=filings,
                )
            except qx.ArchiveError as exc:
                db.rollback()
                coverage[quarter.label] = {"status": "failed", "error": str(exc)}
                aborted = str(exc)
            else:
                coverage[quarter.label] = {
                    "status": "success",
                    "archive_sha256": digest,
                    "seconds": round(time.monotonic() - started, 1),
                    **_summary(counts),
                }
            if run is not None:
                run.metadata_json = {
                    **run.metadata_json,
                    "coverage_manifest": dict(coverage),
                }
                flag_modified(run, "metadata_json")
                run.records = sum(item.get("changed", 0) for item in coverage.values())
                db.commit()
            if aborted:
                break
    except Exception as exc:
        db.rollback()
        if run is not None:
            run.status = "failed"
            run.error = f"error: {exc!r}"
            run.finished_at = utcnow()
            db.commit()
        raise
    status = "failed" if aborted else "success"
    if run is not None:
        run.status = status
        run.error = aborted
        run.finished_at = utcnow()
        db.commit()
    return {
        "status": status,
        "dry_run": dry_run,
        "run_id": run.id if run is not None else None,
        "quarters_read": [quarter.label for quarter in targets],
        "aborted": aborted,
        "changed": sum(item.get("changed", 0) for item in coverage.values()),
        "quarters": coverage,
    }


def run_notes_apply(
    directory: str,
    start: str,
    end: str,
    *,
    only_q4: bool = False,
    dry_run: bool = False,
) -> dict[str, Any]:
    try:
        targets = (Quarter.parse(start), Quarter.parse(end))
    except ValueError as exc:
        return {"status": "failed", "error": str(exc)}
    with SessionLocal() as db:
        try:
            return apply_notes(
                db, Path(directory), *targets, only_q4=only_q4, dry_run=dry_run
            )
        except ValueError as exc:
            db.rollback()
            return {"status": "failed", "error": str(exc)}
