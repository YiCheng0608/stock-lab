"""Input-output tables of the research database (Issue #1453).

產業關聯表 of 行政院主計總處 (DGBAS), into ``io_flows`` (a cell a row) and
``io_sectors`` (the codes and names of each table's rows and columns), #1450
回報 7580317417 第 3 節 (b), 決定 7580581816 第 1、5、6 項; the user's conditions
in #1 7582403216: the research database only, never shown or passed on, the
files never in the repo.  The site's 政府網站資料開放宣告 puts its data under the
政府資料開放授權條款 第 1 版 (attribution: 行政院主計總處).

1. The annual page (``ANNUAL_PAGE``, 統計表—年表) is asked on every run.  Each
   ``<li>`` is a year (民國) with its tables: the ODF (``.ods``) link follows the
   link of the same table in xls／xlsx, whose text names the table
   (``TABLE_KINDS``).  A year whose ``<li>`` links no ODF (105、110: the 基本表
   years, linked to a page of the basic tables) is listed in ``years_elsewhere``.
2. One ``.ods`` a table, read with the standard library (``read_ods``: an ODF
   spreadsheet is a zip with ``content.xml``).  The sheet has a row of column
   codes (the one with ``AA``), the names under it, then a row a code: its code,
   its name and its cells.  ``parse_table`` keeps every numeric cell as it is,
   totals and final demand included, under the row and column codes of the
   source; no code is translated between tables (95～104 are 52 products by 63
   industries, 106 on 63 by 63).  A blank cell has no row; a text cell in the
   data is listed (``text_cells``), never written as 0.
3. Totals: a code ``A-B`` (or ``X=A-B``, ``A-B=C-D``) is the sum of the codes
   from ``A`` to ``B`` of its axis, a total inside the range counted through its
   own parts.  ``check_totals`` lists every cell where the sum differs
   (``total_mismatches``), a difference the source's rounding can make or not;
   nothing is corrected.

Dates (决定第 6 項; ``published``): a basic table's ``data_as_of`` is its
report cover month's end (``report_cover``).  An annual table's
``conservative`` is 12-31 of the year + 2; a file whose ``Last-Modified`` is on
or before that day is taken as published that day (``file_date``); a later one
(maybe a file put up again, never told apart from a first one) or none leaves
``conservative``.  Neither is before the cover month end of the basic table it
is built on (``base_report_cover``, review 7584290866 of PR #1455).  A new file
of a written table is not dated before the day it came (``revised``).
``available_date`` is the first TWSE session after
``data_as_of`` in the research DB (``market_bars``), else of the stored
calendar; NULL while neither knows it (``pending_available``), filled by a
later run with no request.

Manifest: one ``ingestion_runs`` row for the annual page (``io_tables:annual
-page:<date>``) and one a table (``io_tables:annual:<year>:<kind>``).  A table
written from the URL the page still links is not asked again; a file whose
sha256 is the written one's is not written again.  ``reapply`` rereads every
written table's raw with no request.  The raw of each file is a JSON wrapper of
its bytes with their sha256 and ``Last-Modified`` (``tip_notices.wrap_body``).

Requests: only https links of ``ALLOWED_HOSTS`` and never a robots.txt-disallowed
one (``refused_url``: ``Create=1``); at least ``REQUEST_INTERVAL_SECONDS`` apart, one try each, none in the
quiet times (``governance_evaluations.Pacer``); ``ABORT_AFTER_FAILURES`` failed
requests in a row stop the run.  Only on the research database
(``quarterly_xbrl.research_refusal``), holding maintenance mode (``worker.cli``).
"""

from __future__ import annotations

import hashlib
import html
import io
import math
import re
import time
import zipfile
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urljoin, urlsplit
from xml.etree import ElementTree

from sqlalchemy import inspect, select
from sqlalchemy.orm import Session

from app.clock import utcnow
from app.models import IngestionRun, IoFlow, IoSector, RawPayload
from worker import pipeline, sources
from worker.governance_evaluations import Pacer, first_session_after
from worker.quarterly_xbrl import research_refusal
from worker.sbl_daytrade_backfill import _taipei, read_raw
from worker.sources import OfficialDataError
from worker.tip_notices import unwrap_body, wrap_body

ANNUAL_PAGE = "https://www.stat.gov.tw/News_Content.aspx?n=2781&s=232821"
SOURCE = "dgbas_io_table"
RAW_SOURCE = "dgbas"  # raw_payloads.source and the raw directory
RUN_TYPE = "io_tables"
REQUEST_KEY = "io_tables:{key}"
REQUEST_INTERVAL_SECONDS = 3.5
REQUEST_TIMEOUT_SECONDS = 60.0
ABORT_AFTER_FAILURES = 3
MAX_LISTED = 200
FIRST_YEAR = 2006  # 民國 95, the first annual table
ROC_OFFSET = 1911
ANNUAL = "annual"
# The table a link's text names; the longest name first (使用表 is in neither).
TABLE_KINDS = (
    ("購買者價格使用表", "use_purchaser"),
    ("購買者交易表", "transactions_purchaser"),
    ("供給表", "supply"),
)
BASIC = "basic"
# The basic tables' XML files: the fixed list of DGBAS's own index
# (``BASIC_INDEX``, 「產業關聯統計XML網址連結」, data.gov.tw 44213), never a
# ``Create=1`` page of www.stat.gov.tw (robots.txt, #1453 決定 7583091510).  The
# purchaser-price transactions (CxC) of 100, 105 and 110 in both sizes, and the
# supply and purchaser-price use tables (CxI) of 105 and 110 (100 has none).
# (AD year, table kind, URL, title in the index.)
BASIC_INDEX = (
    "https://ws.dgbas.gov.tw/001/Upload/461/relfile/11525/230202/iotablesxmlurl.csv"
)
_XML = "https://ws.dgbas.gov.tw/001/Upload/461/relfile/11525"
BASIC_FILES: tuple[tuple[int, str, str, str], ...] = (
    (
        2011,
        "transactions_purchaser_52",
        f"{_XML}/231136/f1005205.xml",
        "商品對商品(CXC)100年52部門購買者價格交易表",
    ),
    (
        2011,
        "transactions_purchaser_166",
        f"{_XML}/231136/f10016605.xml",
        "商品對商品(CXC)100年166部門購買者價格交易表",
    ),
    (
        2016,
        "transactions_purchaser_63",
        f"{_XML}/231128/f105c20.xml",
        "產品對產品(CXC)105年63部門購買者價格交易表",
    ),
    (
        2016,
        "transactions_purchaser_164",
        f"{_XML}/231128/f105c08.xml",
        "產品對產品(CXC)105年164部門購買者價格交易表",
    ),
    (
        2016,
        "supply_63",
        f"{_XML}/231128/f105i06.xml",
        "產品對產業(CXI)105年63部門供給表",
    ),
    (
        2016,
        "use_purchaser_63",
        f"{_XML}/231128/f105i07.xml",
        "產品對產業(CXI)105年63部門購買者價格使用表",
    ),
    (
        2016,
        "supply_164",
        f"{_XML}/231128/f105i01.xml",
        "產品對產業(CXI)105年164部門供給表",
    ),
    (
        2016,
        "use_purchaser_164",
        f"{_XML}/231128/f105i02.xml",
        "產品對產業(CXI)105年164部門購買者價格使用表",
    ),
    (
        2021,
        "transactions_purchaser_63",
        f"{_XML}/234912/f110c20.xml",
        "產品對產品(CXC)110年63部門購買者價格交易表",
    ),
    (
        2021,
        "transactions_purchaser_163",
        f"{_XML}/234912/f110c08.xml",
        "產品對產品(CXC)110年163部門購買者價格交易表",
    ),
    (
        2021,
        "supply_63",
        f"{_XML}/234912/f110i06.xml",
        "產品對產業(CXI)110年63部門供給表",
    ),
    (
        2021,
        "use_purchaser_63",
        f"{_XML}/234912/f110i07.xml",
        "產品對產業(CXI)110年63部門購買者價格使用表",
    ),
    (
        2021,
        "supply_163",
        f"{_XML}/234912/f110i01.xml",
        "產品對產業(CXI)110年163部門供給表",
    ),
    (
        2021,
        "use_purchaser_163",
        f"{_XML}/234912/f110i02.xml",
        "產品對產業(CXI)110年163部門購買者價格使用表",
    ),
)
# The 編製報告's cover (year, month) of each basic year: a basic table is taken as
# published at the end of that month, used from the next month's first session.
# Read on the reports' covers 2026-12-10 (「中華民國 99／104／109／114 年 1 月編印」;
# 95年產業關聯表編製報告電子書.pdf, 100年編製報告.pdf,
# 105年產業關聯統計編製報告(完稿).pdf, 110年產業關聯統計編製報.pdf).  The 95 basic
# tables are not collected (the 52-sector annual tables 2006-2010 are built on
# them): its cover only bounds those tables' dates.
BASIC_COVERS: dict[int, tuple[int, int]] = {
    2006: (2010, 1),
    2011: (2015, 1),
    2016: (2020, 1),
    2021: (2025, 1),
}
# The XML has no 單位; the basic reports' and the annual tables' unit.
BASIC_UNIT = "新台幣百萬元"
REPORT_COVER = "report_cover"
CONSERVATIVE = "conservative"
FILE_DATE = "file_date"
# An annual table cannot be out before the basic table it is built on: its date
# is pulled up to that report's cover month end.
BASE_REPORT_COVER = "base_report_cover"
# A new file of a written table: its values are not older than the day it came.
REVISED = "revised"
# Where the tables may be asked; a robots.txt-disallowed page never is
# (decision 7583091510 of #1453).
ALLOWED_HOSTS = frozenset({"ws.dgbas.gov.tw", "www.stat.gov.tw"})
DISALLOWED = ("create=1", "state=1327fd6ad8dcda52")
ODS_MIMETYPE = b"application/vnd.oasis.opendocument.spreadsheet"
# content.xml of a table is under 1 MB; far more is not a table of this source.
MAX_CONTENT_BYTES = 64 * 1024 * 1024


class IoTableError(OfficialDataError):
    """A page or file of the source that does not read; nothing of it is written."""


class Refused(ValueError):
    """Arguments or a database the run refuses."""


# --- the annual page -----------------------------------------------------------------


@dataclass(frozen=True)
class ListedTable:
    edition: str
    year: int  # AD
    kind: str
    url: str
    label: str
    base_year: int | None  # the basic table it is built on (AD), when stated


@dataclass
class AnnualPage:
    tables: dict[tuple[int, str], ListedTable] = field(default_factory=dict)
    # Years listed without an ODF (linked elsewhere): {AD year: link text}.
    years_elsewhere: dict[int, str] = field(default_factory=dict)
    # Links with an ODF whose text names no known table.
    unknown: list[str] = field(default_factory=list)


_TAG = re.compile(r"<[^>]+>")
_ANCHOR = re.compile(r"<a\b[^>]*\bhref=\"([^\"]+)\"[^>]*>(.*?)</a>", re.S | re.I)
_ITEM = re.compile(r"<li\b[^>]*>(.*?)</li>", re.S | re.I)
_BASE = re.compile(r"以\s*(\d{2,3})\s*年基本表為編製基礎")
_ROC_YEAR = re.compile(r"(\d{2,3})\s*年")


def refused_url(url: str) -> str | None:
    """Why the run must not ask ``url``; None when it may."""

    parts = urlsplit(url)
    if parts.scheme != "https" or parts.hostname not in ALLOWED_HOSTS:
        return f"{url}: not an https link of {sorted(ALLOWED_HOSTS)}"
    if any(word in url.lower() for word in DISALLOWED):
        return f"{url}: disallowed by robots.txt"
    return None


def _text(fragment: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(_TAG.sub("", fragment))).strip()


def parse_annual_page(page: str) -> AnnualPage:
    """The ODF files of the annual tables the page links."""

    found = AnnualPage()
    # The base line comes before its list; an item takes the nearest before it.
    bases = [(m.start(), int(m.group(1)) + ROC_OFFSET) for m in _BASE.finditer(page)]
    for item in _ITEM.finditer(page):
        body = item.group(1)
        anchors = [
            (urljoin(ANNUAL_PAGE, html.unescape(href).strip()), _text(label))
            for href, label in _ANCHOR.findall(body)
        ]
        text = _text(body)
        year_match = _ROC_YEAR.search(text)
        if year_match is None or not anchors:
            continue
        if not any(word in text for word, _kind in TABLE_KINDS):
            continue  # a menu item, not a year's tables
        year = int(year_match.group(1)) + ROC_OFFSET
        base = next((b for start, b in reversed(bases) if start < item.start()), None)
        odf = [
            (index, href)
            for index, (href, label) in enumerate(anchors)
            if label.upper() == "ODF" and href.lower().endswith(".ods")
        ]
        if not odf:
            found.years_elsewhere[year] = text
            continue
        for index, href in odf:
            label = anchors[index - 1][1] if index > 0 else ""
            kind = next((k for word, k in TABLE_KINDS if word in label), None)
            if kind is None:
                found.unknown.append(f"{year}: {label or href}")
                continue
            why = refused_url(href)
            if why is not None:
                found.unknown.append(f"{year}: {why}")
                continue
            if (year, kind) in found.tables:
                raise IoTableError(f"the annual page links {year} {kind} twice")
            found.tables[(year, kind)] = ListedTable(
                ANNUAL, year, kind, href, label, base
            )
    return found


# --- the ODF file --------------------------------------------------------------------

_NS_TABLE = "urn:oasis:names:tc:opendocument:xmlns:table:1.0"
_NS_OFFICE = "urn:oasis:names:tc:opendocument:xmlns:office:1.0"
_NS_TEXT = "urn:oasis:names:tc:opendocument:xmlns:text:1.0"
_T = "{%s}" % _NS_TABLE
_O = "{%s}" % _NS_OFFICE
_X = "{%s}" % _NS_TEXT


@dataclass(frozen=True)
class Cell:
    text: str
    number: float | None  # office:value of a float cell


_EMPTY = Cell("", None)


def _cell(element: ElementTree.Element) -> Cell:
    text = "\n".join("".join(p.itertext()) for p in element.findall(_X + "p")).strip()
    value = element.get(_O + "value")
    kind = element.get(_O + "value-type")
    if kind in {"float", "percentage", "currency"} and value is not None:
        return Cell(text, finite(value))
    return Cell(text, None)


def finite(text: str) -> float:
    """A cell's number; IoTableError when it is not a finite one."""

    try:
        number = float(text)
    except ValueError as exc:
        raise IoTableError(f"the value {text[:40]!r} is not a number") from exc
    if not math.isfinite(number):
        raise IoTableError(f"the value {text[:40]!r} is not finite")
    return number


def read_ods(data: bytes) -> list[tuple[str, list[list[Cell]]]]:
    """[(sheet name, rows of cells)] of an ODF spreadsheet; trailing blanks cut."""

    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
        if archive.read("mimetype").strip() != ODS_MIMETYPE:
            raise IoTableError("the file is not an ODF spreadsheet")
        info = archive.getinfo("content.xml")
        if info.file_size > MAX_CONTENT_BYTES:
            raise IoTableError(f"content.xml is {info.file_size} bytes")
        root = ElementTree.fromstring(archive.read("content.xml"))
    except (zipfile.BadZipFile, KeyError, ElementTree.ParseError) as exc:
        raise IoTableError(f"the file does not read as ODF: {exc}") from exc
    sheets = []
    for table in root.iter(_T + "table"):
        rows: list[list[Cell]] = []
        for row in table.iter(_T + "table-row"):
            spans: list[tuple[Cell, int]] = []
            for element in row:
                if element.tag not in (_T + "table-cell", _T + "covered-table-cell"):
                    continue
                repeat = int(element.get(_T + "number-columns-repeated", "1"))
                spans.append((_cell(element), repeat))
            while spans and spans[-1][0] == _EMPTY:
                spans.pop()
            cells = [cell for cell, repeat in spans for _ in range(repeat)]
            repeat = int(row.get(_T + "number-rows-repeated", "1"))
            # A blank row repeated to the sheet's end is not expanded.
            rows.extend([cells] * (repeat if cells else min(repeat, 1)))
        while rows and not rows[-1]:
            rows.pop()
        sheets.append((table.get(_T + "name") or "", rows))
    return sheets


@dataclass
class ParsedTable:
    title: str
    unit: str
    # [(code, name)] of the rows and the columns, in the source's order.
    rows: list[tuple[str, str]]
    columns: list[tuple[str, str]]
    # {(row code, column code): value} of the numeric cells.
    cells: dict[tuple[str, str], float]
    text_cells: list[dict[str, str]]
    blank_cells: int
    skipped_rows: list[str]


def _code(cell: Cell) -> str:
    return re.sub(r"\s+", "", cell.text)


def parse_table(sheets: list[tuple[str, list[list[Cell]]]]) -> ParsedTable:
    filled = [(name, rows) for name, rows in sheets if rows]
    if len(filled) != 1:
        raise IoTableError(f"the file has {len(filled)} sheets with cells, not 1")
    _name, rows = filled[0]
    header = next(
        (
            index
            for index, row in enumerate(rows[:20])
            if any(_code(cell) == "AA" for cell in row[2:])
        ),
        None,
    )
    if header is None:
        raise IoTableError("no row of column codes (AA ...)")
    # The title and the 單位 line are in the first column, above or on the codes.
    texts = [row[0].text for row in rows[: header + 1] if row and row[0].text]
    unit = next(
        (t.split("：", 1)[1].strip() for t in texts if t.startswith("單位：")), ""
    )
    if not unit:
        raise IoTableError("no 單位： line above the columns")
    title = next((t for t in texts if not t.startswith("單位：")), "")
    codes = [_code(cell) for cell in rows[header][2:]]
    while codes and not codes[-1]:
        codes.pop()
    if not codes or "" in codes:
        raise IoTableError("a column without a code")
    if len(set(codes)) != len(codes):
        raise IoTableError("a column code twice")
    names_row = rows[header + 1] if header + 1 < len(rows) else []
    has_names = not any(_code(cell) for cell in names_row[:2])
    names = (
        [cell.text.replace("\n", "") for cell in names_row[2 : 2 + len(codes)]]
        if has_names
        else []
    )
    names += [""] * (len(codes) - len(names))
    columns = list(zip(codes, names))
    parsed = ParsedTable(title, unit, [], columns, {}, [], 0, [])
    seen: set[str] = set()
    for row in rows[header + (2 if has_names else 1) :]:
        if not row:
            continue
        values = row[2 : 2 + len(codes)]
        if not any(cell.number is not None for cell in values):
            label = " ".join(cell.text for cell in row[:2] if cell.text)
            if label:
                parsed.skipped_rows.append(label[:80])
            continue
        code = _code(row[0]) if row else ""
        if not code:
            raise IoTableError("a row of numbers without a code")
        if code in seen:
            raise IoTableError(f"the row code {code} twice")
        seen.add(code)
        name = row[1].text.replace("\n", "") if len(row) > 1 else ""
        parsed.rows.append((code, name))
        values += [_EMPTY] * (len(codes) - len(values))
        for column, cell in zip(codes, values):
            if cell.number is not None:
                parsed.cells[(code, column)] = cell.number
            elif cell.text:
                parsed.text_cells.append(
                    {"row": code, "column": column, "text": cell.text[:40]}
                )
            else:
                parsed.blank_cells += 1
    if not parsed.rows:
        raise IoTableError("no row of numbers")
    return parsed


def parse_xml(data: bytes) -> ParsedTable:
    """A basic table's XML: one ``<OBS>`` a cell, ``INPUT_IO`` its row (投入),
    ``OUTPUT_IO`` its column (產出、需要), each ``<code>_<name>``, ``ItemValue``
    its value.  Rows and columns keep the order they first appear in."""

    if len(data) > MAX_CONTENT_BYTES:
        raise IoTableError(f"the XML is {len(data)} bytes")
    try:
        root = ElementTree.fromstring(data)
    except ElementTree.ParseError as exc:
        raise IoTableError(f"the file does not read as XML: {exc}") from exc
    observations = root.findall("OBS")
    if root.tag != "document" or not observations:
        raise IoTableError("the XML has no <OBS>")
    rows: dict[str, str] = {}
    columns: dict[str, str] = {}
    parsed = ParsedTable(root.get("title") or "", BASIC_UNIT, [], [], {}, [], 0, [])

    def split(text: str | None, where: dict[str, str]) -> str:
        code, _, name = (text or "").partition("_")
        code = re.sub(r"\s+", "", code)
        if not code:
            raise IoTableError("a cell without a code")
        name = re.sub(r"\s+", "", name)
        if where.setdefault(code, name) != name:
            raise IoTableError(f"the code {code} has two names")
        return code

    for item in observations:
        row = split(item.findtext("INPUT_IO"), rows)
        column = split(item.findtext("OUTPUT_IO"), columns)
        if (row, column) in parsed.cells or any(
            t["row"] == row and t["column"] == column for t in parsed.text_cells
        ):
            raise IoTableError(f"the cell {row} {column} twice")
        text = (item.findtext("ItemValue") or "").strip()
        try:
            number = float(text.replace(",", ""))
        except ValueError:
            number = None
        if number is not None:
            if not math.isfinite(number):
                raise IoTableError(f"the cell {row} {column} is {text[:40]!r}")
            parsed.cells[(row, column)] = number
        else:
            if text:
                parsed.text_cells.append(
                    {"row": row, "column": column, "text": text[:40]}
                )
            else:
                parsed.blank_cells += 1
    parsed.rows = list(rows.items())
    parsed.columns = list(columns.items())
    # A cell the XML does not list is blank too.
    parsed.blank_cells += (
        len(rows) * len(columns)
        - len(parsed.cells)
        - len(parsed.text_cells)
        - parsed.blank_cells
    )
    return parsed


# --- the totals ----------------------------------------------------------------------

# ``01-63`` and ``01~63`` are ranges; ``P4-(1)`` is a breakdown of P4, not a range.
_RANGE = re.compile(r"^([^-~=(]+)[-~]([^-~=(]+)$")
_DETAIL = re.compile(r"-\(\d+\)$")


def is_detail(code: str) -> bool:
    return bool(_DETAIL.search(code))


def ranges_of(code: str) -> list[tuple[str, str]]:
    """The (first, last) ranges a total code names: ``A-B``, ``X=A-B``, ``A-B=C-D``
    (``~`` as well as ``-``)."""

    found = []
    for part in code.split("="):
        match = _RANGE.match(part)
        if match:
            found.append((match.group(1), match.group(2)))
    return found


def _terms(codes: list[str], first: str, last: str) -> list[str] | None:
    """The codes a range adds: those between its ends, a total inside it through
    its own parts (left out), one whose parts are outside it as one term."""

    # ``S1=AA-SC`` is also ``S1``: a range may end on the alias.
    aliases = {
        part: code
        for code in codes
        if "=" in code
        for part in code.split("=")
        if not _RANGE.match(part)
    }
    first, last = aliases.get(first, first), aliases.get(last, last)
    if first not in codes or last not in codes:
        return None
    lo, hi = codes.index(first), codes.index(last)
    if hi < lo:
        return None
    inside = codes[lo : hi + 1]
    terms = []
    for code in inside:
        if is_detail(code):
            continue  # already in the code it breaks down
        nested = ranges_of(code)
        if not nested:
            terms.append(code)
            continue
        within = all(
            a in inside and b in inside for a, b in nested if a in codes and b in codes
        ) and all(a in codes and b in codes for a, b in nested)
        if not within:
            terms.append(code)
    return terms


def check_totals(parsed: ParsedTable) -> dict[str, Any]:
    """Each total against the sum of its range, both axes, every cell."""

    rows = [code for code, _ in parsed.rows]
    columns = [code for code, _ in parsed.columns]
    mismatches: list[dict[str, Any]] = []
    unchecked: list[str] = []
    checked = 0
    blank_totals = 0

    def compare(total: str, terms: list[str], others: list[str], axis: str) -> None:
        nonlocal checked, blank_totals
        for other in others:
            key = (lambda a, b: (a, b)) if axis == "row" else (lambda a, b: (b, a))
            actual = parsed.cells.get(key(total, other))
            if actual is None:
                # The source leaves a total blank where it does not apply (原始投入
                # under final demand): not published, not a difference.
                blank_totals += 1
                continue
            parts = [parsed.cells.get(key(term, other)) for term in terms]
            checked += 1
            expected = sum(p for p in parts if p is not None)
            if abs(actual - expected) > 1e-6:
                mismatches.append(
                    {
                        "axis": axis,
                        "total": total,
                        "at": other,
                        "value": actual,
                        "sum": round(expected, 6),
                        "terms": len(terms),
                    }
                )

    for axis, codes, others in (("row", rows, columns), ("column", columns, rows)):
        for code in codes:
            for first, last in ranges_of(code):
                terms = _terms(codes, first, last)
                if terms is None:
                    unchecked.append(f"{axis} {code}")
                    continue
                compare(code, [t for t in terms if t != code], others, axis)
    # Rounding: each term is rounded to the unit, so a sum may be off by half a
    # unit a term; a larger difference is not the rounding's.
    beyond = [m for m in mismatches if abs(m["value"] - m["sum"]) > m["terms"] / 2]
    return {
        "checked": checked,
        "blank_totals": blank_totals,
        "mismatches": len(mismatches),
        "beyond_rounding": len(beyond),
        "max_difference": max(
            (abs(m["value"] - m["sum"]) for m in mismatches), default=0
        ),
        "listed": (beyond + [m for m in mismatches if m not in beyond])[:MAX_LISTED],
        "unchecked": unchecked,
    }


# --- dates ---------------------------------------------------------------------------


def conservative_date(year: int) -> date:
    return date(year + 2, 12, 31)


def file_date(last_modified: str | None) -> date | None:
    """The Taipei date of a ``Last-Modified`` header; None when absent or bad."""

    if not last_modified:
        return None
    try:
        moment = parsedate_to_datetime(last_modified)
    except (TypeError, ValueError):
        return None
    if moment.tzinfo is None:
        return None
    return _taipei(moment).date()


def cover_end(year: int) -> date:
    """The last day of the basic year's report cover month."""

    if year not in BASIC_COVERS:
        raise IoTableError(f"no report cover month for the basic year {year}")
    cover_year, month = BASIC_COVERS[year]
    following = date(cover_year + month // 12, month % 12 + 1, 1)
    return date.fromordinal(following.toordinal() - 1)


def published(
    year: int,
    last_modified: str | None,
    edition: str = ANNUAL,
    base_year: int | None = None,
    revised_on: date | None = None,
) -> tuple[date, str, date | None]:
    """(data_as_of, available_basis, the file's date) of a table.

    A basic one: its report cover month's end.  An annual one: its file date when
    not after year + 2's 12-31 (a later one may be the file put up again), else
    that 12-31; never before its base basic table's cover month end.  A file that
    replaced a written one (``revised_on``): never before the day it came."""

    found = file_date(last_modified)
    if edition == BASIC:
        day, basis = cover_end(year), REPORT_COVER
    else:
        if base_year is None:
            raise IoTableError(f"the annual table {year} states no base year")
        rule = conservative_date(year)
        if found is not None and found <= rule:
            day, basis = found, FILE_DATE
        else:
            day, basis = rule, CONSERVATIVE
        floor = cover_end(base_year)
        if floor > day:
            day, basis = floor, BASE_REPORT_COVER
    if revised_on is not None and revised_on > day:
        day, basis = revised_on, REVISED
    return day, basis, found


def session_after(db: Session, day: date) -> date | None:
    """The first TWSE session after ``day``: the bars, else the stored calendar."""

    found = first_session_after(db, day)
    if found is not None:
        return found
    from app.trading_calendar import next_session

    return next_session(db, day).date


# --- the industry map ----------------------------------------------------------------

# tools/research/io_sector_map.json (the research settings, beside
# bar_exclusions.json): TWSE／TPEx industry code -> annual-table industry sectors.
SECTOR_MAP = Path(__file__).resolve().parents[2] / "tools/research/io_sector_map.json"
WEIGHT_TOLERANCE = 1e-5


def load_sector_map(path: Path = SECTOR_MAP) -> dict[str, dict[str, float]]:
    """{industry code: {sector: weight}} of the map, checked; unmapped codes are
    not in it.  Raises ValueError when the map does not hold together."""

    import json

    data = json.loads(path.read_text(encoding="utf-8"))
    sectors = data["sectors"]
    mapped = data["codes"]
    others = {**data["unmapped"], **data["not_industries"]}
    twice = set(mapped) & set(others)
    if twice:
        raise ValueError(f"codes both mapped and not: {sorted(twice)}")
    result: dict[str, dict[str, float]] = {}
    for code, entry in mapped.items():
        weights = entry["sectors"]
        if not entry.get("reason"):
            raise ValueError(f"{code} has no reason")
        unknown = set(weights) - set(sectors)
        if unknown:
            raise ValueError(f"{code} names unknown sectors {sorted(unknown)}")
        if not weights or any(w <= 0 for w in weights.values()):
            raise ValueError(f"{code} has a weight that is not positive")
        if abs(sum(weights.values()) - 1) > WEIGHT_TOLERANCE:
            raise ValueError(f"{code}'s weights do not add up to 1")
        result[code] = dict(weights)
    for code, entry in data["unmapped"].items():
        if not entry.get("reason"):
            raise ValueError(f"unmapped {code} has no reason")
    return result


# --- the database --------------------------------------------------------------------


def write_table(
    db: Session,
    listed: ListedTable,
    parsed: ParsedTable,
    raw: RawPayload,
    last_modified: str | None,
    revised_on: date | None = None,
) -> dict[str, Any]:
    """Make the table's rows the parsed ones; the counts."""

    data_as_of, basis, found = published(
        listed.year, last_modified, listed.edition, listed.base_year, revised_on
    )
    available = session_after(db, data_as_of)
    key = {"edition": listed.edition, "year": listed.year, "table_kind": listed.kind}
    common = {
        "source": SOURCE,
        "data_as_of": data_as_of,
        "raw_payload_id": raw.id,
    }
    counts: Counter[str] = Counter()

    def sync(model, wanted: dict[tuple, dict[str, Any]], key_of) -> None:
        kept = {}
        for row in db.scalars(select(model).filter_by(**key)):
            k = key_of(row)
            if k in wanted and k not in kept:
                kept[k] = row
            else:
                db.delete(row)
                counts["removed"] += 1
        db.flush()
        for k, values in wanted.items():
            row = kept.get(k)
            if row is None:
                db.add(model(**key, **values))
                counts["inserted"] += 1
            elif any(getattr(row, n) != v for n, v in values.items()):
                for n, v in values.items():
                    setattr(row, n, v)
                counts["updated"] += 1
            else:
                counts["unchanged"] += 1

    flows = {
        (r, c): {
            "row_code": r,
            "col_code": c,
            "value": value,
            "unit": parsed.unit,
            "available_date": available,
            "available_basis": basis,
            "collected_at": raw.collected_at,
            **common,
        }
        for (r, c), value in parsed.cells.items()
    }
    sync(IoFlow, flows, lambda row: (row.row_code, row.col_code))
    sectors = {}
    for axis, items in (("row", parsed.rows), ("column", parsed.columns)):
        for position, (code, name) in enumerate(items, start=1):
            sectors[(axis, code)] = {
                "axis": axis,
                "code": code,
                "name": name,
                "position": position,
                "is_total": bool(ranges_of(code)),
                **common,
            }
    sync(IoSector, sectors, lambda row: (row.axis, row.code))
    return {
        "rows": len(parsed.rows),
        "columns": len(parsed.columns),
        "cells": len(parsed.cells),
        "blank_cells": parsed.blank_cells,
        "text_cells": parsed.text_cells[:MAX_LISTED],
        "skipped_rows": parsed.skipped_rows[:MAX_LISTED],
        "title": parsed.title,
        "unit": parsed.unit,
        "data_as_of": data_as_of.isoformat(),
        "available_basis": basis,
        "file_date": found.isoformat() if found else None,
        "revised_on": revised_on.isoformat() if revised_on else None,
        "available_date": available.isoformat() if available else None,
        "inserted": counts["inserted"],
        "updated": counts["updated"],
        "removed": counts["removed"],
        "unchanged": counts["unchanged"],
    }


def _run(db: Session, key: str, run_date: date) -> IngestionRun:
    request_key = REQUEST_KEY.format(key=key)
    run = db.scalar(select(IngestionRun).where(IngestionRun.request_key == request_key))
    if run is None:
        run = IngestionRun(
            run_type=RUN_TYPE,
            source=SOURCE,
            run_date=run_date,
            status="running",
            request_key=request_key,
            data_as_of=run_date.isoformat(),
            metadata_json={},
        )
        db.add(run)
        # Committed: a failure later rolls back the rows, never the manifest.
        db.commit()
    return run


def _stored_raw(db: Session, run: IngestionRun | None) -> RawPayload | None:
    raw_id = (run.metadata_json or {}).get("raw_payload_id") if run else None
    return db.get(RawPayload, raw_id) if raw_id is not None else None


def _fail(db: Session, run: IngestionRun, error: str, raw: RawPayload | None) -> None:
    run.status = "failed"
    run.error = error
    run.finished_at = utcnow()
    metadata = {**(run.metadata_json or {}), "error": error}
    if raw is not None:
        metadata["raw_payload_id"] = raw.id
    run.metadata_json = metadata
    db.commit()


# --- requests ------------------------------------------------------------------------


@dataclass(frozen=True)
class Answer:
    body: bytes
    last_modified: str | None = None


def fetch_official(url: str) -> Answer:
    """One GET; the body and ``Last-Modified`` of a 200."""

    import httpx

    why = refused_url(url)
    if why is not None:
        raise OfficialDataError(why)
    try:
        response = httpx.get(
            url,
            headers={"User-Agent": "taiwan-stock-research/0.1"},
            timeout=REQUEST_TIMEOUT_SECONDS,
            follow_redirects=False,
            verify=sources.official_tls_verify(url),
        )
    except httpx.HTTPError as exc:
        raise OfficialDataError(
            f"{url}: {sources.transport_failure_detail(exc)}"
        ) from exc
    if response.status_code != 200:
        raise OfficialDataError(f"{url} answered {response.status_code}")
    return Answer(response.content, response.headers.get("last-modified"))


# --- the run -------------------------------------------------------------------------


def require_tables(db: Session) -> None:
    present = inspect(db.get_bind())
    for model in (IoFlow, IoSector):
        if not present.has_table(model.__tablename__):
            raise Refused(f"{model.__tablename__} is missing: run init-db first")


def _decode(body: bytes) -> str:
    try:
        return body.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise IoTableError("the annual page is not UTF-8") from exc


def table_key(listed: ListedTable) -> str:
    return f"{listed.edition}:{listed.year}:{listed.kind}"


def backfill(
    db: Session,
    first: int | None = None,
    last: int | None = None,
    *,
    reapply: bool = False,
    max_requests: int | None = None,
    fetch: Callable[[str], Answer] = fetch_official,
    now: Callable[[], datetime] = utcnow,
    sleep: Callable[[float], None] = time.sleep,
    monotonic: Callable[[], float] = time.monotonic,
) -> dict[str, Any]:
    if max_requests is not None and max_requests < 1:
        raise Refused("--max-requests must be 1 or more")
    if first is not None and first < FIRST_YEAR:
        raise Refused(f"--first-year must be {FIRST_YEAR} or later")
    if first is not None and last is not None and last < first:
        raise Refused("--last-year is before --first-year")
    require_tables(db)
    started = time.monotonic()
    pacer = Pacer(now, sleep, monotonic, REQUEST_INTERVAL_SECONDS)
    requests = 0
    failures_in_a_row = 0
    aborted: str | None = None
    counts: dict[str, Any] = {
        "page_failed": None,
        "tables": {},
        "done_before": 0,
        "requested": 0,
        "same_file": 0,
        "reapplied": 0,
        "success": 0,
        "failed": 0,
        "failed_tables": [],
        "years_elsewhere": {},
        "unknown_links": [],
        "years_without_table": [],
        "pending_available": [],
        "cells": 0,
        "inserted": 0,
        "updated": 0,
        "removed": 0,
        "unchanged": 0,
        "total_mismatches": 0,
        "beyond_rounding": 0,
    }

    class Stop(Exception):
        pass

    def request(url: str) -> Answer:
        nonlocal requests, failures_in_a_row, aborted
        why = refused_url(url)
        if why is not None:
            raise IoTableError(why)  # never asked, not a failure of the source
        if max_requests is not None and requests >= max_requests:
            aborted = f"--max-requests {max_requests} reached"
            raise Stop
        pacer.before()
        requests += 1
        try:
            answer = fetch(url)
        except Exception as exc:  # the source's failure, never a crash
            failures_in_a_row += 1
            if failures_in_a_row >= ABORT_AFTER_FAILURES:
                aborted = f"{failures_in_a_row} failed requests in a row"
            raise OfficialDataError(f"request failed: {exc}") from exc
        failures_in_a_row = 0
        return answer

    def annual_page() -> AnnualPage | None:
        today = _taipei(now()).date()
        run = _run(db, f"annual-page:{today.isoformat()}", today)
        raw = None
        try:
            answer = request(ANNUAL_PAGE)
            captured = sources.capture_payload(
                RAW_SOURCE,
                ANNUAL_PAGE,
                wrap_body(ANNUAL_PAGE, answer.body),
                today.isoformat(),
            )
            raw = pipeline._upsert_raw_payload(db, run, captured)
            db.commit()
            page = parse_annual_page(_decode(answer.body))
            if not page.tables:
                # A redesign or a 200 maintenance page: never a success that asks
                # nothing.
                raise IoTableError("the annual page links no table")
        except OfficialDataError as exc:
            db.rollback()
            _fail(db, run, str(exc), raw)
            counts["page_failed"] = str(exc)
            if aborted:
                raise Stop from exc
            return None  # the basic tables are still asked
        run.status = "success"
        run.error = None
        run.records = len(page.tables)
        run.finished_at = utcnow()
        run.metadata_json = {
            "raw_payload_id": raw.id,
            "tables": {
                table_key(item): item.url for _key, item in sorted(page.tables.items())
            },
            "years_elsewhere": sorted(page.years_elsewhere),
            "unknown_links": page.unknown,
        }
        db.commit()
        return page

    def write(
        listed: ListedTable,
        raw: RawPayload,
        body: bytes,
        last_modified: str | None,
        revised_on: date | None = None,
    ) -> None:
        if listed.edition == BASIC:
            parsed = parse_xml(body)
        else:
            parsed = parse_table(read_ods(body))
        totals = check_totals(parsed)
        written = write_table(db, listed, parsed, raw, last_modified, revised_on)
        run = _run(db, table_key(listed), date(listed.year, 12, 31))
        run.status = "success"
        run.error = None
        run.records = written["cells"]
        run.finished_at = utcnow()
        run.metadata_json = {
            "raw_payload_id": raw.id,
            "source": SOURCE,
            "url": listed.url,
            "label": listed.label,
            "base_year": listed.base_year,
            # The file's own sha256 (raw.sha256 is the JSON wrapper's).
            "file_sha256": hashlib.sha256(body).hexdigest(),
            "last_modified": last_modified,
            # The XML states no unit: BASIC_UNIT is the reports' and annual tables'.
            "unit_inferred": listed.edition == BASIC,
            "totals": totals,
            **written,
        }
        db.commit()
        name = table_key(listed)
        counts["success"] += 1
        counts["tables"][name] = {
            key: written[key]
            for key in (
                "rows",
                "columns",
                "cells",
                "available_basis",
                "available_date",
                "inserted",
                "updated",
                "removed",
            )
        }
        counts["tables"][name]["total_mismatches"] = totals["mismatches"]
        counts["tables"][name]["beyond_rounding"] = totals["beyond_rounding"]
        for key in ("cells", "inserted", "updated", "removed", "unchanged"):
            counts[key] += written[key]
        counts["total_mismatches"] += totals["mismatches"]
        counts["beyond_rounding"] += totals["beyond_rounding"]
        if written["available_date"] is None:
            counts["pending_available"].append(name)

    def failed(name: str, run: IngestionRun, exc: Exception, raw) -> None:
        db.rollback()
        _fail(db, run, str(exc), raw)
        counts["failed"] += 1
        counts["failed_tables"].append({"table": name, "error": str(exc)})

    def listed_of(run: IngestionRun) -> ListedTable:
        metadata = run.metadata_json or {}
        _prefix, edition, year, kind = run.request_key.split(":")
        return ListedTable(
            edition,
            int(year),
            kind,
            metadata.get("url") or "",
            metadata.get("label") or "",
            metadata.get("base_year"),
        )

    def reread(run: IngestionRun) -> None:
        raw = _stored_raw(db, run)
        listed = listed_of(run)
        try:
            if raw is None:
                raise IoTableError("the written table has no raw payload")
            payload = read_raw(raw)
            revised = (run.metadata_json or {}).get("revised_on")
            write(
                listed,
                raw,
                unwrap_body(payload),
                payload.get("last_modified"),
                date.fromisoformat(revised) if revised else None,
            )
        except OfficialDataError as exc:
            failed(table_key(listed), run, exc, raw)

    def in_range(year: int) -> bool:
        return (first or FIRST_YEAR) <= year <= (last or year)

    def written_runs() -> list[IngestionRun]:
        return db.scalars(
            select(IngestionRun).where(
                IngestionRun.run_type == RUN_TYPE,
                IngestionRun.request_key.like(REQUEST_KEY.format(key="%:%:%")),
                IngestionRun.status == "success",
            )
        ).all()

    try:
        if reapply:
            for run in sorted(written_runs(), key=lambda r: r.request_key):
                if in_range(listed_of(run).year):
                    counts["reapplied"] += 1
                    reread(run)
        else:
            page = annual_page()
            wanted: list[ListedTable] = []
            if page is not None:
                counts["years_elsewhere"] = {
                    str(year): text
                    for year, text in sorted(page.years_elsewhere.items())
                }
                counts["unknown_links"] = page.unknown
                newest = max(year for year, _kind in page.tables)
                listed_years = {year for year, _kind in page.tables}
                counts["years_without_table"] = [
                    year
                    for year in range(first or FIRST_YEAR, (last or newest) + 1)
                    if year not in listed_years
                ]
                wanted += [item for _key, item in sorted(page.tables.items())]
            wanted += [
                ListedTable(BASIC, year, kind, url, title, None)
                for year, kind, url, title in BASIC_FILES
            ]
            for listed in wanted:
                year = listed.year
                if not in_range(year):
                    continue
                name = table_key(listed)
                done = db.scalar(
                    select(IngestionRun).where(
                        IngestionRun.request_key == REQUEST_KEY.format(key=name),
                        IngestionRun.status == "success",
                    )
                )
                metadata = (done.metadata_json or {}) if done else {}
                if done is not None and metadata.get("url") == listed.url:
                    if metadata.get("available_date") is None:
                        # Its first session is known now, perhaps: no request.
                        reread(done)
                    else:
                        counts["done_before"] += 1
                    continue
                run = _run(db, name, date(year, 12, 31))
                raw = None
                try:
                    counts["requested"] += 1
                    answer = request(listed.url)
                    body = answer.body
                    expected = (
                        body.lstrip(b"\xef\xbb\xbf \r\n").startswith(b"<?xml")
                        if listed.edition == BASIC
                        else body.startswith(b"PK")
                    )
                    if not expected:
                        # An error page with a 200: not stored, asked again.
                        kind = "XML" if listed.edition == BASIC else "ODF"
                        raise IoTableError(f"the answer is not {kind}: {body[:8]!r}")
                    digest = hashlib.sha256(body).hexdigest()
                    if done is not None and metadata.get("file_sha256") == digest:
                        # The same file under a new link: the link is noted, the
                        # rows are the written ones.
                        counts["same_file"] += 1
                        done.metadata_json = {**metadata, "url": listed.url}
                        db.commit()
                        continue
                    wrapped = wrap_body(listed.url, body)
                    wrapped["last_modified"] = answer.last_modified
                    captured = sources.capture_payload(
                        RAW_SOURCE, listed.url, wrapped, str(year)
                    )
                    raw = pipeline._upsert_raw_payload(db, run, captured)
                    db.commit()
                    # A new file of a written table: its values came today.
                    revised = _taipei(now()).date() if done is not None else None
                    write(listed, raw, body, answer.last_modified, revised)
                except OfficialDataError as exc:
                    failed(name, run, exc, raw)
                    if aborted:
                        break
    except Stop:
        db.rollback()
    counts["changed"] = counts["inserted"] + counts["updated"] + counts["removed"]
    counts["waited_seconds"] = round(pacer.waited, 1)
    failures = counts["failed"] + (1 if counts["page_failed"] else 0)
    failures += len(counts["unknown_links"])
    return {
        "status": "partial" if failures or aborted else "success",
        "requests": requests,
        "aborted": aborted,
        **counts,
        "duration_seconds": round(time.monotonic() - started, 1),
    }


def run_io_backfill(
    first: int | None = None,
    last: int | None = None,
    *,
    reapply: bool = False,
    max_requests: int | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """``worker.cli io-tables backfill``: refused off the research DB."""

    refused = research_refusal(db_path)
    if refused is not None:
        return {"status": "refused", "error": refused}
    from app.db import SessionLocal

    with SessionLocal() as db:
        try:
            return backfill(db, first, last, reapply=reapply, max_requests=max_requests)
        except Refused as exc:
            db.rollback()
            return {"status": "refused", "error": str(exc)}
