"""臺灣50 and 臺灣中型100 constituent changes of the research database (Issue #1149).

The ``tip-notices`` feed of ``valuation backfill`` (#1130 decision 7233275054, #1
decision 7235997024): Taiwan Index Plus (臺灣指數公司, TIP) technical notices
(技術通知), the only free official record of the two indexes' changes; no whole
constituent list is published.  A module of its own: the feed reads a yearly HTML
list and then one Word ``.doc``, ``.docx`` or PDF per notice, not one JSON table a
session.  It keeps ``worker.valuation_backfill``'s manifest, pacing and quiet hours.

1. The Chinese list of each year from ``FIRST_YEAR`` (``LIST_URL``), one request a
   year: the desktop table's 檔案日期, 檔案名稱, 檔案類別 and link.  A year whose list
   was taken after the year ended is not asked again; the current one is.
2. The notices are picked by title (``notice_kind``), not by category: two periodic
   reviews (2017-12-02, 2018-03-02) are filed as 其他.
3. Each picked notice's ``/tw`` file (``FILE_URL``), one request: the text of a
   Word 97 ``.doc`` (``olefile``, the piece table read here), of a ``.docx``
   (``zipfile``, ``word/document.xml``) or of a PDF (``pypdf``,
   ``extraction_mode="layout"``), then ``parse_notice``.  Only the 臺灣50 and
   臺灣中型100 sections are written; the other indexes and the free float changes
   of a notice are not.

A notice is written whole or not at all: a periodic review must have a section for
each of the two indexes its first paragraph names (both when it names only the
whole 臺灣指數系列, 2005-2007), each with its additions and deletions (``無`` is
none) and as many additions as deletions; a line of a section that does not read,
a code twice, a date that does not read or an announcement date more than
``MAX_SITE_DAYS`` from the site's date fails it, and it is left for manual
reading.  The layouts read besides (#1177): 2003-2004 臺灣50 parts without a
heading, the 排名 field, the reasons of a part and the sentence before a reserve
list; a section of one line (``…指數：指數成分股並無變動。``); PDF page numbers and a
PDF table split in columns (names, then codes, then free floats); a review that
takes effect ``將自…起生效`` without ``亦即``.

An ad hoc notice with a 指數, 變動, 生效日 table is read by its rows: each sentence of
a 臺灣50 or 中型100 row with 納入, 加入, 刪除, 剔除 or 遞補 must be
``<name>(股票代號<code>)`` (or a name the table writes with a code elsewhere) and an
addition or a deletion; the others must say they keep the company (仍維持, share
counts, free float) and are no row; the row's date is the effective date.  A
change of the two indexes outside their rows, a row that is not read as theirs or
a merger of them read as no change fails it.  An ad hoc notice without a table is
written when it has the review's sections (no count check when it defers,
``延期``: those rows have no effective date); one that names neither index is a
success without rows (share counts, free float, other indexes), unless a merger;
one that names an index next to an addition or deletion in any other layout
fails, for manual reading.

``announced_date`` is the first date of the text and ``site_file_date`` the list's;
a research tool uses a notice from the session after the later of the two
(decision item 4).  ``effective_date`` is the one written (``亦即自…起生效``), a
holiday kept.  ``instrument_id`` is the research DB's TWSE instrument with a bar of
the code on the last session up to the announcement; a code without one is counted
(``unmatched``), never created.

Manifest: one ``ingestion_runs`` row a list year and a notice
(``valuation_backfill:tip-notices:list:<year>``, ``…:tip-notices:<id>``).  A notice
already ``success`` is not asked again; one whose file came but did not read is
read again from its raw without a request, as ``reapply`` does for all of them
(no request at all); an answer that is not a ``.doc``, ``.docx`` or PDF (an error page)
is not stored and is asked again.  The raw of each answer is a JSON wrapper of its bytes
(``wrap_body``), as raw files are JSON or zip.  Requests: at least
``REQUEST_INTERVAL_SECONDS`` apart on a host, none between ``QUIET_START`` and
``QUIET_END`` Taipei nor within ``EVEN_HOUR_MARGIN`` of an even hour (news), and
``ABORT_AFTER_FAILURES`` failed requests in a row to a host stop the run.
"""

from __future__ import annotations

import base64
import hashlib
import html
import io
import re
import struct
import time
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable
from urllib.parse import urlsplit

from sqlalchemy import func, inspect, select
from sqlalchemy.orm import Session

from app.clock import utcnow
from app.models import (
    IndexConstituentChange,
    IngestionRun,
    Instrument,
    MarketBar,
    RawPayload,
)
from worker import pipeline, sources
from worker.sources import OfficialDataError
from worker.valuation_backfill import (
    ABORT_AFTER_FAILURES,
    BAR_TYPES,
    DAY_RUN_TYPE,
    MAX_LISTED,
    QUIET_END,
    QUIET_START,
    REQUEST_INTERVAL_SECONDS,
    TAIPEI,
    in_quiet_hours,
    read_raw,
    seconds_to_quiet_end,
)

FEED = "tip-notices"
SOURCE = "tip_technical_notice"
RAW_SOURCE = "tip"  # raw_payloads.source and the raw directory
LIST_URL = (
    "https://taiwanindex.com.tw/downloads/technical_notice?page=1&year={year}&count=500"
)
LIST_COUNT = 500
FILE_URL = (
    "https://backend.taiwanindex.com.tw/api/downloadFile/TechnicalNotices/{id}/tw"
)
_FILE_ID = re.compile(
    r"https://backend\.taiwanindex\.com\.tw/api/downloadFile/TechnicalNotices/(\d+)/tw"
)
# 臺灣50 was launched 2002-10-29; the list's first notice is 2002-11-07 (#1130).
FIRST_YEAR = 2002
REQUEST_KEY = "valuation_backfill:tip-notices:{key}"
# The news runs on the even hours (docs/ops/SCHEDULING.md).
EVEN_HOUR_MARGIN = timedelta(minutes=10)
# The site's date was the text's or a day later in the #1130 samples.
MAX_SITE_DAYS = 7
# The samples took 5 to 10 sessions from announcement to effect.
MAX_EFFECTIVE_DAYS = 90

INDEXES = {"臺灣50指數": "TW50", "臺灣中型100指數": "TWMC100"}
# Every section heading of a review notice; any ends the one before.
SECTION_NAMES = frozenset(
    {
        *INDEXES,
        "臺灣資訊科技指數",
        "臺灣發達指數",
        "臺灣高股息指數",
        "公眾流通量調整",
        # 2003-2004 (#1177): the free float changes after the 臺灣50 parts.
        "公眾流通量係數變動",
    }
)
ACTIONS = ("add", "delete", "reserve")

LIST_COLUMNS = ("檔案日期", "檔案名稱", "檔案類別", "連結")


class NoticeError(OfficialDataError):
    """The notice (or list) is not one this reads; nothing of it is written."""


# --- the list ------------------------------------------------------------------


@dataclass(frozen=True)
class ListedNotice:
    doc_id: str
    site_date: date
    title: str
    category: str
    url: str


def _cell(fragment: str) -> str:
    text = html.unescape(re.sub(r"<[^>]+>", " ", fragment))
    return re.sub(r"\s+", " ", text).strip()


def parse_list(page: str, year: int) -> list[ListedNotice]:
    """The rows of a year's list page (the desktop table, ``d-lg-table``)."""

    tables = re.findall(
        r'<table class="[^"]*\bd-lg-table\b[^"]*"[^>]*>(.*?)</table>', page, re.S
    )
    if len(tables) != 1:
        raise NoticeError(f"{len(tables)} list tables, expected 1")
    table = tables[0]
    head = re.search(r"<thead[^>]*>(.*?)</thead>", table, re.S)
    columns = tuple(
        _cell(th)
        for th in re.findall(
            r"<th[^>]*>(.*?)</th>", head.group(1) if head else "", re.S
        )
    )
    if columns != LIST_COLUMNS:
        raise NoticeError(f"unknown list columns {columns!r}")
    body = re.search(r"<tbody[^>]*>(.*?)</tbody>", table, re.S)
    rows = re.findall(r"<tr[^>]*>(.*?)</tr>", body.group(1) if body else "", re.S)
    if len(rows) >= LIST_COUNT:
        raise NoticeError(f"{len(rows)} rows: the list may be cut at {LIST_COUNT}")
    listed: list[ListedNotice] = []
    seen: set[str] = set()
    for row in rows:
        cells = re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)
        if len(cells) != len(LIST_COLUMNS):
            raise NoticeError(f"a list row of {len(cells)} cells")
        text = [_cell(c) for c in cells]
        try:
            site_date = datetime.strptime(text[0], "%Y/%m/%d").date()
        except ValueError as exc:
            raise NoticeError(f"unreadable list date {text[0]!r}") from exc
        if site_date.year != year:
            raise NoticeError(f"list of {year} has a row of {site_date}")
        link = re.search(r'href="([^"]+)"', cells[3])
        url = html.unescape(link.group(1)) if link else ""
        match = _FILE_ID.fullmatch(url)
        if not match:
            # Not a Chinese file of the notices: kept out, counted by the run.
            listed.append(ListedNotice("", site_date, text[1], text[2], url))
            continue
        if match.group(1) in seen:
            raise NoticeError(f"notice {match.group(1)} is listed twice")
        seen.add(match.group(1))
        listed.append(ListedNotice(match.group(1), site_date, text[1], text[2], url))
    return listed


_SERIES = re.compile(r"臺灣指數系列|臺灣50指數|臺灣中型100指數")
_REVIEW = re.compile(r"審核")
_NOT_A_REVIEW = re.compile(r"規則|期程|日程|時間")


def notice_kind(title: str, category: str) -> str | None:
    """``periodic``, ``ad_hoc`` or None (not of 臺灣50 or 中型100), by the title.

    The category is not read for a review: 2017-12-02 and 2018-03-02 are 其他.  An
    ad hoc notice is any other of the series filed as 其他 (rules, schedules and
    the TIP indexes are not the series).
    """

    flat = re.sub(r"\s+", "", title)
    if not _SERIES.search(flat):
        return None
    if _REVIEW.search(flat) and not _NOT_A_REVIEW.search(flat):
        return "periodic"
    if category == "其他" and not re.search(r"規則", flat):
        return "ad_hoc"
    return None


# --- raw ------------------------------------------------------------------------


def wrap_body(url: str, body: bytes) -> dict[str, Any]:
    return {
        "url": url,
        "bytes": len(body),
        "sha256": hashlib.sha256(body).hexdigest(),
        "base64": base64.b64encode(body).decode("ascii"),
    }


def unwrap_body(payload: Any) -> bytes:
    if not isinstance(payload, dict) or not isinstance(payload.get("base64"), str):
        raise NoticeError("the raw is not a wrapped file")
    try:
        body = base64.b64decode(payload["base64"], validate=True)
    except ValueError as exc:
        raise NoticeError("the raw's base64 does not read") from exc
    if hashlib.sha256(body).hexdigest() != payload.get("sha256"):
        raise NoticeError("the raw's body is not its sha256")
    return body


# --- text of a file ---------------------------------------------------------------

OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
WORD_IDENT = 0xA5EC
# FibRgFcLcb97 pair 33 (fcClx, lcbClx); FibRgLw97 item 3 (ccpText).
FC_CLX_PAIR = 33
CCP_TEXT_ITEM = 3
_COMPRESSED = 0x40000000


def doc_text(data: bytes) -> str:
    """The main text of a Word 97-2003 ``.doc`` through its piece table ([MS-DOC])."""

    import olefile

    try:
        ole = olefile.OleFileIO(io.BytesIO(data))
    except Exception as exc:  # a damaged file of the source, never a crash
        raise NoticeError(f"not an OLE file: {exc}") from exc
    try:
        if not ole.exists("WordDocument"):
            raise NoticeError("no WordDocument stream")
        word = ole.openstream("WordDocument").read()
        if len(word) < 34 or struct.unpack_from("<H", word, 0)[0] != WORD_IDENT:
            raise NoticeError("not a Word 97 document")
        flags = struct.unpack_from("<H", word, 0x0A)[0]
        if flags & 0x0100:
            raise NoticeError("the document is encrypted")
        table_name = "1Table" if flags & 0x0200 else "0Table"
        if not ole.exists(table_name):
            raise NoticeError(f"no {table_name} stream")
        table = ole.openstream(table_name).read()
    except NoticeError:
        raise
    except Exception as exc:
        raise NoticeError(f"unreadable OLE streams: {exc}") from exc
    finally:
        ole.close()
    try:
        at = 32
        csw = struct.unpack_from("<H", word, at)[0]
        at += 2 + csw * 2
        cslw = struct.unpack_from("<H", word, at)[0]
        if cslw <= CCP_TEXT_ITEM:
            raise NoticeError("the FIB has no ccpText")
        ccp_text = struct.unpack_from("<i", word, at + 2 + CCP_TEXT_ITEM * 4)[0]
        at += 2 + cslw * 4
        pairs = struct.unpack_from("<H", word, at)[0]
        if pairs <= FC_CLX_PAIR:
            raise NoticeError("the FIB has no CLX")
        fc_clx, lcb_clx = struct.unpack_from("<II", word, at + 2 + FC_CLX_PAIR * 8)
    except struct.error as exc:
        raise NoticeError("the FIB is cut short") from exc
    clx = table[fc_clx : fc_clx + lcb_clx]
    if lcb_clx == 0 or len(clx) != lcb_clx:
        raise NoticeError("the CLX is outside the table stream")
    i = 0
    # RgPrc: property modifiers (clxt 1), skipped.
    while i < len(clx) and clx[i] == 1:
        if i + 3 > len(clx):
            raise NoticeError("the CLX does not read")
        i += 3 + struct.unpack_from("<H", clx, i + 1)[0]
    if i + 5 > len(clx) or clx[i] != 2:
        raise NoticeError("the CLX has no piece table")
    size = struct.unpack_from("<I", clx, i + 1)[0]
    plc = clx[i + 5 : i + 5 + size]
    if len(plc) != size or (size - 4) % 12 or size < 16:
        raise NoticeError("the piece table does not read")
    pieces = (size - 4) // 12
    cps = struct.unpack_from(f"<{pieces + 1}I", plc, 0)
    if cps[0] != 0 or any(b < a for a, b in zip(cps, cps[1:])):
        raise NoticeError("the piece table's positions do not read")
    parts = []
    for k in range(pieces):
        fc = struct.unpack_from("<I", plc, (pieces + 1) * 4 + k * 8 + 2)[0]
        length = cps[k + 1] - cps[k]
        if fc & _COMPRESSED:
            start = (fc & ~_COMPRESSED) // 2
            chunk = word[start : start + length]
            if len(chunk) != length:
                raise NoticeError("a piece is outside the document")
            parts.append(chunk.decode("cp1252", errors="replace"))
        else:
            chunk = word[fc : fc + 2 * length]
            if len(chunk) != 2 * length:
                raise NoticeError("a piece is outside the document")
            parts.append(chunk.decode("utf-16-le", errors="replace"))
    text = "".join(parts)
    if 0 < ccp_text <= len(text):
        text = text[:ccp_text]
    return _word_controls(text)


def _word_controls(text: str) -> str:
    # A field keeps its result: drop from the begin mark (0x13) to the separator
    # (0x14), and the end mark (0x15).
    text = re.sub("\x13[^\x13\x14\x15]*\x14", "", text)
    text = re.sub("\x13[^\x13\x14\x15]*\x15", "", text)
    text = text.replace("\x15", "")
    for mark in ("\r", "\x07", "\x0b", "\x0c"):
        text = text.replace(mark, "\n")
    text = text.replace("\x1e", "-").replace("\x1f", "")
    return re.sub("[\x00-\x08\x0e-\x1f]", "", text)


def pdf_text(data: bytes) -> str:
    import pypdf

    try:
        reader = pypdf.PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise NoticeError("the PDF is encrypted")
        return "\n".join(
            page.extract_text(extraction_mode="layout") for page in reader.pages
        )
    except NoticeError:
        raise
    except Exception as exc:  # a damaged file of the source, never a crash
        raise NoticeError(f"unreadable PDF: {exc}") from exc


ZIP_MAGIC = b"PK\x03\x04"
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
# The largest word/document.xml read: a notice's is tens of KB.
MAX_DOCX_XML = 8 * 1024 * 1024


def _paragraph(paragraph: Any) -> str:
    """A paragraph's text: its runs, tabs and breaks; a paragraph inside it (a text
    box) is a line of its own, not read here.  A loop, not recursion: a deep file
    never crashes."""

    out: list[str] = []
    stack = list(reversed(list(paragraph)))
    while stack:
        child = stack.pop()
        if child.tag == _W + "p":
            continue
        if child.tag == _W + "t":
            out.append(child.text or "")
        elif child.tag == _W + "tab":
            out.append("\t")
        elif child.tag in (_W + "br", _W + "cr"):
            out.append("\n")
        else:
            stack.extend(reversed(list(child)))
    return "".join(out)


def docx_text(data: bytes) -> str:
    """The text of a Word ``.docx`` (216, 218, #1177): a line a paragraph, a table
    cell's paragraphs a line each as in a ``.doc``; ``zipfile`` and ElementTree only.
    """

    import zipfile
    from xml.etree import ElementTree

    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            with archive.open("word/document.xml") as member:
                # Read up to the cap: the size the zip declares may be false.
                xml = member.read(MAX_DOCX_XML + 1)
    except KeyError as exc:
        raise NoticeError("a zip file without word/document.xml") from exc
    except Exception as exc:  # a damaged file of the source, never a crash
        raise NoticeError(f"unreadable .docx: {exc}") from exc
    if len(xml) > MAX_DOCX_XML:
        raise NoticeError(f"word/document.xml over {MAX_DOCX_XML} bytes")
    try:
        xml.decode("utf-8")
    except UnicodeDecodeError as exc:
        # Word writes UTF-8; a DOCTYPE in another encoding would not be seen.
        raise NoticeError("word/document.xml is not UTF-8") from exc
    if b"<!DOCTYPE" in xml.upper():
        # A .docx has no DTD: no entity of the file is ever expanded.
        raise NoticeError("word/document.xml has a DOCTYPE")
    try:
        root = ElementTree.fromstring(xml)
    except ElementTree.ParseError as exc:
        raise NoticeError(f"unreadable word/document.xml: {exc}") from exc
    return "\n".join(_paragraph(p) for p in root.iter(_W + "p"))


def file_text(data: bytes) -> tuple[str, str]:
    """(format, text) of a notice file: ``doc``, ``docx`` or ``pdf``."""

    if data.startswith(OLE_MAGIC):
        return "doc", doc_text(data)
    if data.startswith(b"%PDF"):
        return "pdf", pdf_text(data)
    if data.startswith(ZIP_MAGIC):
        return "docx", docx_text(data)
    raise NoticeError(f"not a .doc, .docx or PDF file: {data[:8]!r}")


# --- the notice -------------------------------------------------------------------


@dataclass(frozen=True)
class Entry:
    symbol: str
    name: str
    free_float_pct: float | None


@dataclass
class ParsedNotice:
    announced: date
    effective: date | None
    # {index code: {action: entries}}; only the two indexes.
    sections: dict[str, dict[str, list[Entry]]] = field(default_factory=dict)
    deferred: bool = False


_DATE = re.compile(r"(?<!\d)(\d{4}|\d{2,3})年(\d{1,2})月(\d{1,2})日")
_EFFECTIVE = re.compile(
    r"亦即自((?:(?:\d{4}|\d{2,3})年)?\d{1,2}月\d{1,2}日)(?:[（(][^）)]*[）)])?起?生效"
)
_AD_HOC_EFFECTIVE = re.compile(
    r"自((?:(?:\d{4}|\d{2,3})年)?\d{1,2}月\d{1,2}日)(?:[（(][^）)]*[）)])?起生效"
)
# A review without 亦即 (215, #1177): the change itself takes effect on the day.
_REVIEW_EFFECTIVE = re.compile(
    r"變動將自((?:(?:\d{4}|\d{2,3})年)?\d{1,2}月\d{1,2}日)(?:[（(][^）)]*[）)])?起生效"
)
_PART_DATE = re.compile(r"(?:(\d{4}|\d{2,3})年)?(\d{1,2})月(\d{1,2})日")
_NUMBERING = re.compile(
    r"^(?:[一二三四五六七八九十]+[、.．]|[（(][一二三四五六七八九十\d]+[）)]|\d+[.、．])"
)
# Only these number a section; ``(一)`` and ``1.`` number lines inside one.
_SECTION_NUMBER = re.compile(r"^[一二三四五六七八九十]+[、.．]")
_PART = re.compile(
    r"^(?:臺灣證券交易所)?(臺灣50指數|臺灣中型100指數)?"
    r"(?:成[分份]股)?(納入|刪除|剔除|候補名單|候補)(?:成[分份]股)?[：:]?"
)
# Lines of a section that are not entries (2003-2007, #1177): the reasons of a
# part and the sentence before a reserve list.
_REASON = re.compile(r"^(?:納入及刪除|納入|刪除)理由[：:]")
_RESERVE_NOTE = re.compile(r"^若有指數成分股.*候補名單.*生效[。.]?$")
# A section written on one line (149): ``臺灣資訊科技指數：指數成分股並無變動。``.
_UNCHANGED = re.compile(r"^(.+?)[：:](?:指數)?成[分份]股並無變動[。.]?$")
# A PDF page number (226, 230, 265, 303): a line of the page's number only.
_PAGE_NUMBER = re.compile(r"^\d{1,3}$")
_FREE_FLOAT = re.compile(r"公眾流通量(?:係數)?\s*為\s*([\d.]+)\s*%")
# A letter after the digits is the code's only when no letter follows it
# (``3673TPK-KY`` is 3673 and TPK-KY).
_CODE = r"\d{4,6}(?:[A-Z](?![A-Za-z]))?"
_CODE_FIRST = re.compile(rf"^({_CODE})\s*(\D.*?)$")
_NAME_FIRST = re.compile(rf"^(.*?\D)\s*({_CODE})$")
# 2003-2007 (#1177): the rank before the free float (``，排名34，``, once
# ``，排名135-136間(…)，``), a field of its own; not kept.
_RANK = re.compile(
    r"[，,]\s*排名\s*\d+(?:\s*-\s*\d+間)?(?:\s*\([^)]*\))?\s*(?=[，,]|$)"
)
# A PDF table split in columns (219, 222): a run of names, as many codes, then
# as many free floats or none, each on a line of its own.
_BARE_CODE = re.compile(rf"^{_CODE}$")
_BARE_FREE_FLOAT = re.compile(r"^公眾流通量(?:係數)?\s*為\s*[\d.]+\s*%$")
_BARE_NAME = re.compile(r"^[^\d\s%：:，,。]{1,20}$")
_MENTIONS_INDEX = re.compile(r"臺灣50|中型100|TW50")
_MEMBERSHIP = re.compile(r"納入|刪除|剔除|遞補")
_NONE = "無"


def _year(text: str) -> int:
    value = int(text)
    if len(text) == 4:
        if not 1990 <= value <= 2100:
            raise NoticeError(f"unreadable year {text}")
        return value
    if not 80 <= value <= 200:
        raise NoticeError(f"unreadable year {text}")
    return value + 1911


def _make_date(year: int, month: int, day: int) -> date:
    try:
        return date(year, month, day)
    except ValueError as exc:
        raise NoticeError(f"unreadable date {year}-{month}-{day}") from exc


def _effective(flat: str, announced: date, kind: str) -> date | None:
    match = _EFFECTIVE.search(flat)
    if match is None:
        match = (_AD_HOC_EFFECTIVE if kind == "ad_hoc" else _REVIEW_EFFECTIVE).search(
            flat
        )
    if match is None:
        return None
    return _effective_date(match.group(1), announced)


def _effective_date(written: str, announced: date) -> date:
    part = _PART_DATE.fullmatch(written)
    if part is None:
        raise NoticeError(f"unreadable effective date {written!r}")
    month, day = int(part.group(2)), int(part.group(3))
    if part.group(1):
        year = _year(part.group(1))
    else:
        year = announced.year + (1 if month < announced.month else 0)
    effective = _make_date(year, month, day)
    if not announced <= effective <= announced + timedelta(days=MAX_EFFECTIVE_DAYS):
        raise NoticeError(f"effective date {effective} is far from {announced}")
    return effective


def _normalize(text: str) -> list[str]:
    # NFKC: full-width digits, ％, ：, （） and the ideographic space as ASCII.
    text = unicodedata.normalize("NFKC", text)
    text = text.replace("\xa0", " ").replace("\t", " ")
    return [line.rstrip() for line in text.splitlines()]


def _heading(line: str) -> str | None:
    """The section a heading line opens, ``""`` for a numbered unknown one."""

    flat = re.sub(r"\s+", "", line)
    numbered = _NUMBERING.match(flat)
    name = flat[numbered.end() :] if numbered else flat
    name = name.rstrip("：:")
    if name in SECTION_NAMES:
        return name
    if _SECTION_NUMBER.match(flat):
        return ""
    return None


def _entry(line: str) -> Entry:
    line = _RANK.sub("，", line)
    ratio = None
    ratios = _FREE_FLOAT.findall(line)
    if len(ratios) > 1:
        raise NoticeError(f"two free floats in {line.strip()!r}")
    if ratios:
        try:
            ratio = float(ratios[0])
        except ValueError as exc:
            raise NoticeError(f"unreadable free float in {line.strip()!r}") from exc
        if not 0 < ratio <= 100:
            raise NoticeError(f"free float {ratio} in {line.strip()!r}")
    rest = _FREE_FLOAT.sub(" ", line)
    if "流通" in rest or "%" in rest:
        # A free float written another way: never left in the name, never NULL.
        raise NoticeError(f"unreadable free float in {line.strip()!r}")
    rest = re.sub(r"[，,、；;]", " ", rest)
    rest = re.sub(r"\s+", " ", rest).strip()
    match = _CODE_FIRST.fullmatch(rest)
    if match:
        symbol, name = match.group(1), match.group(2)
    else:
        match = _NAME_FIRST.fullmatch(rest)
        if not match:
            raise NoticeError(f"unreadable line {line.strip()!r}")
        name, symbol = match.group(1), match.group(2)
    name = name.strip()
    if not name or "排名" in name or re.search(rf"(?<!\d){_CODE}(?!\d)", name):
        raise NoticeError(f"unreadable line {line.strip()!r}")
    return Entry(symbol, name, ratio)


def _columns(lines: list[str]) -> list[Entry]:
    """The entries of a PDF table split in columns (219, 222, #1177).

    Each run of name lines is followed by as many code lines and then as many free
    float lines or none, in the same order; any other run fails the notice.
    """

    kinds = []
    for line in lines:
        if _BARE_CODE.fullmatch(line):
            kinds.append("code")
        elif _BARE_FREE_FLOAT.fullmatch(line):
            kinds.append("float")
        else:
            kinds.append("name")
    out: list[Entry] = []
    at = 0
    while at < len(lines):
        runs = []
        for kind in ("name", "code", "float"):
            end = at
            while end < len(kinds) and kinds[end] == kind:
                end += 1
            runs.append(lines[at:end])
            at = end
        names, codes, ratios = runs
        if not names or len(codes) != len(names) or len(ratios) not in (0, len(names)):
            raise NoticeError(f"unreadable line {(names or codes or ratios)[0]!r}")
        for k, name in enumerate(names):
            ratio = f"，{ratios[k]}" if ratios else ""
            out.append(_entry(f"{codes[k]} {name}{ratio}"))
    return out


def _sections(
    lines: list[str], default: str | None = None
) -> tuple[int, dict[str, dict[str, list[Entry] | None]]]:
    """(index of the first heading, {index code: {action: entries, None if absent}}).

    ``default`` is the index of parts before any heading (2003-2004, #1177).
    """

    first = len(lines)
    found: dict[str, dict[str, list[Entry] | None]] = {}
    current: dict[str, list[Entry] | None] | None = None
    action: str | None = None
    # (index, action) written as 無.
    none: set[tuple[str, str]] = set()
    code = ""
    page = 0
    headed = False
    # Lines of a table split in columns, read when the part ends.
    columns: list[str] = []

    def close_columns() -> None:
        if columns:
            assert current is not None and action is not None
            target = current[action]
            assert target is not None
            target.extend(_columns(columns))
            columns.clear()

    for at, line in enumerate(lines):
        if not line.strip():
            continue
        bare = re.sub(r"\s+", "", line)
        if _PAGE_NUMBER.fullmatch(bare) and int(bare) == page + 1:
            page += 1
            continue
        unchanged = _UNCHANGED.fullmatch(_NUMBERING.sub("", bare))
        heading = _heading(line)
        if heading is None and unchanged and unchanged.group(1) in SECTION_NAMES:
            heading = unchanged.group(1)
        if heading is not None:
            close_columns()
            first = min(first, at)
            headed = True
            action = None
            if heading in INDEXES:
                code = INDEXES[heading]
                if code in found:
                    raise NoticeError(f"{heading} appears twice")
                current = found[code] = dict.fromkeys(ACTIONS)
                if unchanged:
                    # No addition and no deletion; a line after it fails.
                    current["add"], current["delete"] = [], []
                    none.update({(code, "add"), (code, "delete")})
            else:
                current = None
            continue
        flat = _NUMBERING.sub("", bare)
        part = _PART.match(flat)
        if current is None:
            if not (part and default and not headed):
                continue
            code = default
            current = found[code] = dict.fromkeys(ACTIONS)
            first = min(first, at)
            headed = True
        if _REASON.match(flat) or _RESERVE_NOTE.fullmatch(flat):
            continue
        content = line
        if part:
            close_columns()
            named, word = part.group(1), part.group(2)
            if named and INDEXES[named] != code:
                raise NoticeError(f"{named} {word} under {code}")
            action = {"納入": "add", "刪除": "delete", "剔除": "delete"}.get(
                word, "reserve"
            )
            if current[action] is not None:
                raise NoticeError(f"{code} {word} appears twice")
            current[action] = []
            # What follows the heading on its line (``成分股刪除：無``, or
            # ``成分股候補名單 1101 丙泥`` without a colon).
            colon = re.search(r"[：:]", line)
            content = line[colon.end() :] if colon else flat[part.end() :]
            if not content.strip():
                continue
        if action is None:
            raise NoticeError(f"a line before any part: {line.strip()!r}")
        entries = current[action]
        assert entries is not None
        if (code, action) in none:
            raise NoticeError(f"{code} {action}: a line after {_NONE}")
        written = content.strip()
        if written.rstrip("。.") == _NONE:
            if entries or columns:
                raise NoticeError(f"{code} {action}: {_NONE} after entries")
            none.add((code, action))
            continue
        if (
            _BARE_NAME.fullmatch(written)
            or _BARE_CODE.fullmatch(written)
            or _BARE_FREE_FLOAT.fullmatch(written)
        ):
            columns.append(written)
            continue
        close_columns()
        entries.append(_entry(content))
    close_columns()
    return first, found


# --- the table of an ad hoc notice (#1177) ------------------------------------------

_WRITTEN_DATE = r"(?:\d{4}|\d{2,3})年\d{1,2}月\d{1,2}日"
# A .doc: 指數, 變動 and 生效日 each a line, then each row's index, change lines
# and date (``105年4月21日``, a weekday after it or not).
_CELL_DATE = re.compile(rf"^({_WRITTEN_DATE})(?:\([^)]*\))?$")
# A row's index: ``臺灣…指數`` with no verb, code or punctuation in it (not
# ``臺灣大哥大將納入指數…``, a sentence).
_ROW_NAME = r"臺灣(?:(?!納入|加入|刪除|剔除|遞補|將|自|股票)[^。,，()])*?指數"
_ROW_START = re.compile(rf"^{_ROW_NAME}")
# A PDF: one header line, each row's index, change and date on its first line,
# the change going on in the lines after it.
_LINE_ROW = re.compile(
    rf"^(?P<name>{_ROW_NAME})(?P<text>.*?)(?P<date>{_WRITTEN_DATE})$"
)
# A line that starts like one of the two indexes but is not their row (an index
# name broken over two lines, ``臺灣中型100指數(註)``).
_LOOKS_LIKE_ROW = re.compile(r"^臺灣(?:50|中型100)")
_TABLE_END = ("註", "附註", "*")
_CHANGE_WORD = re.compile(r"納入|加入|刪除|剔除|遞補")
# A sentence of a 臺灣50 or 中型100 row that is not a change must say what it is.
_KEPT = re.compile(r"維持|股數|流通量|權重|如上|同上|不變")
_MERGER = re.compile(r"合併|消滅|存續")
_CODED = re.compile(
    rf"^(?:現有)?(?:成[分份]股)?(?P<name>[^()]+?)\(股票代號:?(?P<code>{_CODE})\)"
    r"(?P<rest>.*)$"
)
_ADDED = re.compile(
    r"^將?被?(?:納入|加入)(?:為|作為)?(?:指數)?(?:成[分份]股)?中?(?P<after>,.*)?$"
)
_DELETED = re.compile(r"^將?被?自(?:指數)?(?:成[分份]股)?中?(?:刪除|剔除)$")
# A name the table writes with its code in another sentence (240).
_UNCODED = re.compile(
    r"^(?:現有)?(?:成[分份]股)?(?P<name>[^()]+?)(?P<rest>將?被?(?:自|納入|加入).*)$"
)
_NOT_A_NAME = re.compile(r"\d|指數|年|月|日")
# A .doc line ending in 指數 that is a sentence, not a row's index.
_NOT_A_ROW = re.compile(r"[(),，。:]|維持|將|納入|加入|刪除|剔除|成[分份]股")


def _row_name(flat: str) -> str:
    """A .doc row's index: ``臺灣證券交易所臺灣50指數`` (173) is 臺灣50指數, 台 is 臺 (170)."""

    return re.sub(r"^臺灣證券交易所", "", flat.replace("台灣", "臺灣"))


@dataclass(frozen=True)
class Table:
    # (index, change, written date) a row; the date "" when it does not read.
    rows: list[tuple[str, str, str]]
    # The text before the table and after it.
    outside: str


def _table(lines: list[str]) -> Table | None:
    """The rows of an ad hoc notice's 指數, 變動, 生效日 table; None without one.

    A row's date that does not read is kept as ""; a line that looks like a row of
    臺灣50 or 中型100 but is not one, a table without rows and a .doc row name
    where a date is due fail the notice.
    """

    flats = [f for f in (re.sub(r"\s+", "", line) for line in lines) if f]
    cells = None
    for at, flat in enumerate(flats):
        if flat == "指數變動生效日":
            cells, start = False, at + 1
            break
        if flats[at : at + 3] == ["指數", "變動", "生效日"]:
            cells, start = True, at + 3
            break
    if cells is None:
        return None
    rows: list[list[str]] = []
    end = len(flats)
    for at in range(start, len(flats)):
        flat = flats[at]
        if flat.startswith(_TABLE_END):
            end = at
            break
        looks_like_a_name = (
            flat.endswith("指數") and len(flat) <= 20 and not _NOT_A_ROW.search(flat)
        )
        if cells:
            if rows and not rows[-1][2]:
                written = _CELL_DATE.fullmatch(flat)
                if written:
                    rows[-1][2] = written.group(1)
                elif looks_like_a_name:
                    raise NoticeError(
                        f"the table row of {rows[-1][0]} has no date before {flat!r}"
                    )
                else:
                    rows[-1][1] += flat
                continue
            if not looks_like_a_name:
                end = at
                break  # the lines after the table
            rows.append([_row_name(flat), "", ""])
            continue
        row = _LINE_ROW.fullmatch(flat)
        start_of_row = _ROW_START.match(flat)
        if row:
            rows.append([row.group("name"), row.group("text"), row.group("date")])
        elif start_of_row:
            name = start_of_row.group(0)
            rows.append([name, flat[len(name) :], ""])
        elif _LOOKS_LIKE_ROW.match(flat):
            raise NoticeError(f"an unreadable table row: {flat!r}")
        elif rows:
            rows[-1][1] += flat
        else:
            raise NoticeError(f"a table line before any row: {flat!r}")
    if not rows:
        raise NoticeError("a table without rows")
    if cells and not rows[-1][2]:
        raise NoticeError(f"the table row of {rows[-1][0]} has no date")
    for name, _change, _written in rows:
        if name not in INDEXES and _MENTIONS_INDEX.search(name):
            raise NoticeError(f"an unreadable table row name {name!r}")
    # The title, up to the first date, is not read: it names the change of the
    # table (162).
    title = next((k + 1 for k, f in enumerate(flats) if _DATE.search(f)), 0)
    header = start - 3 if cells else start - 1
    outside = "".join(flats[min(title, header) : header] + flats[end:])
    return Table([(n, c, w) for n, c, w in rows], outside)


def _sentences(change: str) -> list[str]:
    return [s for s in change.split("。") if s]


def _changes(
    change: str, codes: dict[str, set[str]]
) -> tuple[list[Entry], list[Entry]]:
    """(additions, deletions) of a 臺灣50 or 中型100 row, a sentence each.

    A sentence with 納入, 加入, 刪除, 剔除 or 遞補 is ``<name>(股票代號<code>)``
    followed by an addition or a deletion, or a name the table writes with one code
    elsewhere (``codes``).  Any other sentence must say it keeps the company
    (``_KEPT``: 仍維持, share counts, free floats).  Else the notice fails, for
    manual reading.
    """

    adds: list[Entry] = []
    deletes: list[Entry] = []
    for sentence in _sentences(change):
        if not _CHANGE_WORD.search(sentence):
            if not _KEPT.search(sentence):
                raise NoticeError(f"an unreadable sentence {sentence!r}")
            continue
        coded = _CODED.fullmatch(sentence)
        if coded:
            name, symbol, rest = coded.group("name", "code", "rest")
        else:
            named = _UNCODED.fullmatch(sentence)
            known = codes.get(named.group("name"), set()) if named else set()
            if len(known) != 1:
                raise NoticeError(
                    f"a change without a code: left for manual reading: {sentence!r}"
                )
            assert named is not None
            name, rest = named.group("name", "rest")
            (symbol,) = known
        if _NOT_A_NAME.search(name):
            raise NoticeError(f"unreadable name {name!r}")
        if _DELETED.fullmatch(rest):
            deletes.append(Entry(symbol, name, None))
            continue
        added = _ADDED.fullmatch(rest)
        if not added or _CHANGE_WORD.search(added.group("after") or ""):
            raise NoticeError(f"unreadable change {sentence!r}")
        ratios = _FREE_FLOAT.findall(sentence)
        if len(ratios) > 1 or ("流通" in sentence and not ratios):
            raise NoticeError(f"unreadable free float in {sentence!r}")
        try:
            ratio = float(ratios[0]) if ratios else None
        except ValueError as exc:
            raise NoticeError(f"unreadable free float in {sentence!r}") from exc
        if ratio is not None and not 0 < ratio <= 100:
            raise NoticeError(f"free float {ratio} in {sentence!r}")
        adds.append(Entry(symbol, name, ratio))
    return adds, deletes


def _no_change_elsewhere(text: str) -> None:
    """Fail on a sentence naming 臺灣50 or 中型100 next to a change outside their
    rows (before or after the table, another index's row)."""

    for sentence in _sentences(text):
        if _MENTIONS_INDEX.search(sentence) and _CHANGE_WORD.search(sentence):
            raise NoticeError(
                "an index change outside its table row: left for manual reading"
            )


def _table_notice(
    table: Table,
    flat: str,
    announced: date,
    effective: date | None,
    deferred: bool,
) -> ParsedNotice:
    """The notice of an ad hoc table: no rows when no change of the two indexes."""

    _no_change_elsewhere(table.outside)
    codes: dict[str, set[str]] = {}
    for _name, change, _written in table.rows:
        for sentence in _sentences(change):
            coded = _CODED.fullmatch(sentence)
            if coded:
                codes.setdefault(coded.group("name"), set()).add(coded.group("code"))
    found: dict[str, dict[str, list[Entry]]] = {}
    written_dates = set()
    for name, change, written in table.rows:
        code = INDEXES.get(name)
        if code is None:
            _no_change_elsewhere(change)
            continue
        if not written:
            raise NoticeError(f"the table row of {name} has no date")
        # An index in two rows (169): one row a company.
        parts = found.setdefault(code, {"add": [], "delete": [], "reserve": []})
        adds, deletes = _changes(change, codes)
        parts["add"] += adds
        parts["delete"] += deletes
        written_dates.add(written)
    if not any(parts["add"] or parts["delete"] for parts in found.values()):
        _no_merger(flat)
        return ParsedNotice(announced, effective, {}, deferred)
    for code, parts in found.items():
        for action in ("add", "delete"):
            symbols = [e.symbol for e in parts[action]]
            if len(symbols) != len(set(symbols)):
                raise NoticeError(f"a code twice in {code} {action}")
        adds, deletes = parts["add"], parts["delete"]
        if not deferred and len(adds) != len(deletes):
            raise NoticeError(
                f"{code}: {len(adds)} additions but {len(deletes)} deletions"
            )
    if len(written_dates) > 1:
        raise NoticeError(f"the indexes take effect on {sorted(written_dates)}")
    in_table = _effective_date(written_dates.pop(), announced)
    if effective is not None and effective != in_table:
        raise NoticeError(
            f"effective {effective} in the text but {in_table} in the table"
        )
    return ParsedNotice(announced, None if deferred else in_table, found, deferred)


def _no_merger(flat: str) -> None:
    """An ad hoc notice of no row that is a merger naming 臺灣50 or 中型100 fails:
    the company merged away may leave the index (1085, 1113)."""

    if _MENTIONS_INDEX.search(flat) and _MERGER.search(flat):
        raise NoticeError("a merger without a change read: left for manual reading")


def parse_notice(text: str, kind: str, site_date: date) -> ParsedNotice:
    lines = _normalize(text)
    flat = re.sub(r"\s+", "", "\n".join(lines))
    first_date = _DATE.search(flat)
    if first_date is None:
        raise NoticeError("no date in the notice")
    announced = _make_date(
        _year(first_date.group(1)), int(first_date.group(2)), int(first_date.group(3))
    )
    if abs((site_date - announced).days) > MAX_SITE_DAYS:
        raise NoticeError(f"announced {announced} but listed {site_date}")
    effective = _effective(flat, announced, kind)
    deferred = "延期" in flat
    if kind == "ad_hoc":
        table = _table(lines)
        if table is not None:
            return _table_notice(table, flat, announced, effective, deferred)
    # 2003-2004: 臺灣50 only, its parts without a heading.
    default = (
        "TW50"
        if kind == "periodic" and "臺灣50指數" in flat and "中型100" not in flat
        else None
    )
    first, found = _sections(lines, default)
    intro = re.sub(r"\s+", "", "\n".join(lines[:first]))
    for code, parts in found.items():
        for name, entries in parts.items():
            symbols = [e.symbol for e in entries or []]
            if len(symbols) != len(set(symbols)):
                raise NoticeError(f"a code twice in {code} {name}")
    if kind == "periodic":
        if effective is None:
            raise NoticeError("a review without an effective date")
        expected = {code for heading, code in INDEXES.items() if heading in intro}
        if not expected and "臺灣指數系列" in intro:
            # 2005-2007: the review of the whole series, each index a section.
            expected = set(INDEXES.values())
        if not expected:
            raise NoticeError("the review names neither 臺灣50 nor 中型100")
        missing = sorted(expected - set(found))
        if missing:
            raise NoticeError(f"no section of {missing}")
    elif not found:
        if _MENTIONS_INDEX.search(flat) and _MEMBERSHIP.search(flat):
            raise NoticeError(
                "an index change not in a known layout: left for manual reading"
            )
        _no_merger(flat)
        return ParsedNotice(announced, effective, {}, deferred)
    sections: dict[str, dict[str, list[Entry]]] = {}
    for code, parts in found.items():
        if all(entries is None for entries in parts.values()):
            raise NoticeError(
                f"{code} has a heading but no part: left for manual reading"
            )
        if kind == "periodic" and (parts["add"] is None or parts["delete"] is None):
            raise NoticeError(f"{code} has no additions or deletions part")
        adds, deletes = parts["add"] or [], parts["delete"] or []
        if (kind == "periodic" or not deferred) and len(adds) != len(deletes):
            raise NoticeError(
                f"{code}: {len(adds)} additions but {len(deletes)} deletions"
            )
        sections[code] = {
            "add": adds,
            "delete": deletes,
            "reserve": parts["reserve"] or [],
        }
    return ParsedNotice(
        announced,
        None if deferred and kind == "ad_hoc" else effective,
        sections,
        deferred,
    )


# --- the database -------------------------------------------------------------------


def _barred_before(db: Session, day: date) -> dict[str, int]:
    """{code: id} of the TWSE instruments with a bar on the last session up to day."""

    session = db.scalar(
        select(func.max(MarketBar.trading_date))
        .join(Instrument, Instrument.id == MarketBar.instrument_id)
        .where(
            Instrument.exchange == "TWSE",
            Instrument.instrument_type.in_(BAR_TYPES),
            MarketBar.trading_date <= day,
            MarketBar.trading_date > day - timedelta(days=14),
        )
    )
    if session is None:
        return {}
    return dict(
        db.execute(
            select(Instrument.symbol, Instrument.id)
            .join(MarketBar, MarketBar.instrument_id == Instrument.id)
            .where(
                Instrument.exchange == "TWSE",
                Instrument.instrument_type.in_(BAR_TYPES),
                MarketBar.trading_date == session,
            )
        ).all()
    )


def write_notice(
    db: Session,
    notice: ListedNotice,
    kind: str,
    parsed: ParsedNotice,
    raw: RawPayload,
) -> dict[str, Any]:
    """Make the notice's rows the parsed ones; the counts."""

    barred = _barred_before(db, parsed.announced)
    wanted: dict[tuple[str, str, str], dict[str, Any]] = {}
    for index_code, parts in parsed.sections.items():
        for action, entries in parts.items():
            for entry in entries:
                wanted[(index_code, entry.symbol, action)] = {
                    "instrument_id": barred.get(entry.symbol),
                    "name_in_source": entry.name,
                    "review_kind": kind,
                    "announced_date": parsed.announced,
                    "site_file_date": notice.site_date,
                    "announced_time": None,
                    "effective_date": parsed.effective,
                    "free_float_pct": entry.free_float_pct,
                    "source": SOURCE,
                    "data_as_of": parsed.announced,
                    "raw_payload_id": raw.id,
                    "collected_at": raw.collected_at,
                }
    counts: Counter[str] = Counter()
    kept = {}
    for row in db.scalars(
        select(IndexConstituentChange).where(
            IndexConstituentChange.source_doc_id == notice.doc_id
        )
    ):
        key = (row.index_code, row.symbol, row.action)
        if key in wanted and row.announced_date == parsed.announced:
            kept[key] = row
        else:
            db.delete(row)
            counts["removed"] += 1
    if counts["removed"]:
        db.flush()
    for key, values in wanted.items():
        row = kept.get(key)
        if row is None:
            index_code, symbol, action = key
            db.add(
                IndexConstituentChange(
                    index_code=index_code,
                    symbol=symbol,
                    action=action,
                    source_doc_id=notice.doc_id,
                    **values,
                )
            )
            counts["inserted"] += 1
        elif any(getattr(row, name) != value for name, value in values.items()):
            for name, value in values.items():
                setattr(row, name, value)
            counts["updated"] += 1
        else:
            counts["unchanged"] += 1
    unmatched = [symbol for (_i, symbol, _a) in wanted if symbol not in barred]
    by_action = Counter(action for (_i, _s, action) in wanted)
    return {
        "rows": len(wanted),
        "add": by_action["add"],
        "delete": by_action["delete"],
        "reserve": by_action["reserve"],
        "inserted": counts["inserted"],
        "updated": counts["updated"],
        "removed": counts["removed"],
        "unchanged": counts["unchanged"],
        # Rows without an instrument; the codes once.
        "unmatched": len(unmatched),
        "unmatched_codes": sorted(set(unmatched))[:MAX_LISTED],
    }


def _run(db: Session, key: str, run_date: date, *, create: bool) -> IngestionRun | None:
    request_key = REQUEST_KEY.format(key=key)
    run = db.scalar(select(IngestionRun).where(IngestionRun.request_key == request_key))
    if run is None and create:
        run = IngestionRun(
            run_type=DAY_RUN_TYPE,
            source=FEED,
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


def _fail(
    db: Session, run: IngestionRun, error: str, raw: RawPayload | None, **extra
) -> None:
    run.status = "failed"
    run.error = error
    run.finished_at = utcnow()
    metadata = {**(run.metadata_json or {}), **extra, "error": error}
    if raw is not None:
        metadata["raw_payload_id"] = raw.id
    run.metadata_json = metadata
    db.commit()


# --- requests -----------------------------------------------------------------------


def fetch_file(url: str) -> bytes:
    body = sources.fetch_json(url, text_fallback=True)
    if not isinstance(body, bytes):
        raise OfficialDataError(f"{url} answered JSON, not a page or file")
    return body


def _taipei(moment: datetime) -> datetime:
    aware = moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)
    return aware.astimezone(TAIPEI)


def seconds_to_window_end(moment: datetime) -> float:
    """Seconds to wait before a request at ``moment``: quiet hours, even hours."""

    if in_quiet_hours(moment):
        return seconds_to_quiet_end(moment)
    local = _taipei(moment)
    top = local.replace(minute=0, second=0, microsecond=0)
    for hour in (top, top + timedelta(hours=1)):
        if hour.hour % 2 == 0 and abs(local - hour) < EVEN_HOUR_MARGIN:
            return (hour + EVEN_HOUR_MARGIN - local).total_seconds()
    return 0.0


class Pacer:
    """At least ``interval`` seconds between two requests to a host, outside the
    quiet hours and the even hours."""

    def __init__(
        self,
        now: Callable[[], datetime],
        sleep: Callable[[float], None],
        monotonic: Callable[[], float],
        interval: float = REQUEST_INTERVAL_SECONDS,
    ) -> None:
        self.now, self.sleep, self.monotonic = now, sleep, monotonic
        self.interval = interval
        self.last: dict[str, float] = {}
        self.waited = 0.0

    def before(self, url: str) -> None:
        while True:
            wait = seconds_to_window_end(self.now())
            if wait <= 0:
                break
            self.sleep(wait)
            self.waited += wait
        host = urlsplit(url).hostname or ""
        previous = self.last.get(host)
        if previous is not None:
            gap = self.interval - (self.monotonic() - previous)
            if gap > 0:
                self.sleep(gap)
        self.last[host] = self.monotonic()


# --- the run ------------------------------------------------------------------------


def _empty_counts() -> dict[str, Any]:
    return {
        "first_year": FIRST_YEAR,
        "list_years": 0,
        "list_done_before": 0,
        "list_requested": 0,
        "list_reapplied": 0,
        "list_not_answered": 0,
        "list_failed": 0,
        "list_failed_years": [],
        "listed": 0,
        "no_file": 0,
        "picked": 0,
        "periodic": 0,
        "ad_hoc": 0,
        "out_of_range": 0,
        "done_before": 0,
        "requested": 0,
        "reapplied": 0,
        "not_answered": 0,
        "success": 0,
        "without_rows": 0,
        "failed": 0,
        "failed_notices": [],
        "rows": 0,
        "inserted": 0,
        "updated": 0,
        "removed": 0,
        "unchanged": 0,
        "unmatched": 0,
        "unmatched_codes": [],
        "formats": {},
    }


def _naive_utc(moment: datetime) -> datetime:
    if moment.tzinfo is None:
        return moment
    return moment.astimezone(timezone.utc).replace(tzinfo=None)


def _list_is_final(fetched: datetime, year: int) -> bool:
    """Whether a list fetched at ``fetched`` (UTC) was taken after its year ended."""

    return _taipei(fetched).date() > date(year, 12, 31)


def _fetched_at(run: IngestionRun, raw: RawPayload) -> datetime:
    # When this run fetched the list: the raw row keeps the first capture's time
    # when the answer is the same (pipeline._upsert_raw_payload).
    stored = (run.metadata_json or {}).get("fetched_at")
    return datetime.fromisoformat(stored) if stored else raw.collected_at


def require_table(db: Session) -> None:
    if not inspect(db.get_bind()).has_table(IndexConstituentChange.__tablename__):
        raise ValueError("index_constituent_changes is missing: run init-db first")


def backfill(
    db: Session,
    start: date,
    end: date,
    *,
    reapply: bool = False,
    fetch: Callable[[str], bytes] = fetch_file,
    now: Callable[[], datetime] = utcnow,
    sleep: Callable[[float], None] = time.sleep,
    monotonic: Callable[[], float] = time.monotonic,
) -> dict[str, Any]:
    if end < start:
        raise ValueError("--end is before --start")
    require_table(db)
    started = time.monotonic()
    pacer = Pacer(now, sleep, monotonic)
    counts = _empty_counts()
    requests = 0
    failures_in_a_row: Counter[str] = Counter()
    aborted: str | None = None
    formats: Counter[str] = Counter()
    unmatched_codes: set[str] = set()

    def request(url: str) -> bytes:
        nonlocal requests
        host = urlsplit(url).hostname or ""
        pacer.before(url)
        requests += 1
        try:
            body = fetch(url)
        except Exception as exc:  # the source's failure, never a crash
            failures_in_a_row[host] += 1
            raise OfficialDataError(f"request failed: {exc}") from exc
        failures_in_a_row[host] = 0
        return body

    def blocked() -> str | None:
        hosts = [h for h, n in failures_in_a_row.items() if n >= ABORT_AFTER_FAILURES]
        return (
            f"{ABORT_AFTER_FAILURES} failed requests in a row to {hosts[0]}"
            if hosts
            else None
        )

    picked: list[tuple[ListedNotice, str]] = []
    for year in range(max(FIRST_YEAR, start.year), end.year + 1):
        counts["list_years"] += 1
        run = _run(db, f"list:{year}", date(year, 1, 1), create=not reapply)
        if run is None:
            counts["list_not_answered"] += 1
            continue
        stored = (run.metadata_json or {}).get("raw_payload_id")
        raw = db.get(RawPayload, stored) if stored else None
        url = LIST_URL.format(year=year)
        fetched = _fetched_at(run, raw) if raw is not None else None
        try:
            if reapply or (
                run.status == "success"
                and fetched is not None
                and _list_is_final(fetched, year)
            ):
                if raw is None:
                    counts["list_not_answered"] += 1
                    continue
                if reapply:
                    counts["list_reapplied"] += 1
                else:
                    counts["list_done_before"] += 1
                body = unwrap_body(read_raw(raw))
            else:
                counts["list_requested"] += 1
                raw = None
                fetched = _naive_utc(now())
                body = request(url)
                captured = sources.capture_payload(
                    RAW_SOURCE, url, wrap_body(url, body), str(year)
                )
                raw = pipeline._upsert_raw_payload(db, run, captured)
                db.commit()
            try:
                page = body.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise NoticeError("the list page is not UTF-8") from exc
            listed = parse_list(page, year)
        except OfficialDataError as exc:
            db.rollback()
            _fail(db, run, str(exc), raw)
            counts["list_failed"] += 1
            counts["list_failed_years"].append({"year": year, "error": str(exc)})
            aborted = blocked()
            if aborted:
                break
            continue
        run.status = "success"
        run.error = None
        run.records = len(listed)
        run.finished_at = utcnow()
        run.metadata_json = {
            "raw_payload_id": raw.id,
            "rows": len(listed),
            "fetched_at": (fetched or raw.collected_at).isoformat(),
        }
        db.commit()
        for notice in listed:
            counts["listed"] += 1
            if not notice.doc_id:
                counts["no_file"] += 1
                continue
            kind = notice_kind(notice.title, notice.category)
            if kind is None:
                continue
            if not start <= notice.site_date <= end:
                counts["out_of_range"] += 1
                continue
            counts["picked"] += 1
            counts[kind] += 1
            picked.append((notice, kind))
    picked.sort(key=lambda item: (item[0].site_date, int(item[0].doc_id)))
    for notice, kind in [] if aborted else picked:
        about = {"title": notice.title, "category": notice.category, "kind": kind}
        run = _run(db, notice.doc_id, notice.site_date, create=not reapply)
        if run is None:
            counts["not_answered"] += 1
            continue
        if run.status == "success" and not reapply:
            counts["done_before"] += 1
            continue
        stored = (run.metadata_json or {}).get("raw_payload_id")
        raw = db.get(RawPayload, stored) if stored else None
        try:
            if raw is None and reapply:
                counts["not_answered"] += 1
                continue
            if raw is not None:
                # reapply, or a file that came and did not read: no request.
                counts["reapplied"] += 1
                body = unwrap_body(read_raw(raw))
            else:
                counts["requested"] += 1
                url = FILE_URL.format(id=notice.doc_id)
                body = request(url)
                if not body.startswith((OLE_MAGIC, b"%PDF", ZIP_MAGIC)):
                    # An error page with a 200: not stored, asked again next run.
                    failures_in_a_row[urlsplit(url).hostname or ""] += 1
                    raise NoticeError(
                        f"the answer is not a .doc, .docx or PDF file: {body[:8]!r}"
                    )
                captured = sources.capture_payload(
                    RAW_SOURCE, url, wrap_body(url, body), notice.site_date.isoformat()
                )
                raw = pipeline._upsert_raw_payload(db, run, captured)
                db.commit()
            fmt, text = file_text(body)
            formats[fmt] += 1
            parsed = parse_notice(text, kind, notice.site_date)
            written = write_notice(db, notice, kind, parsed, raw)
        except OfficialDataError as exc:
            db.rollback()
            _fail(db, run, str(exc), raw, **about)
            counts["failed"] += 1
            if len(counts["failed_notices"]) < MAX_LISTED:
                counts["failed_notices"].append(
                    {
                        "id": notice.doc_id,
                        "site_date": notice.site_date.isoformat(),
                        "kind": kind,
                        "error": str(exc),
                    }
                )
            aborted = blocked()
            if aborted:
                break
            continue
        run.status = "success"
        run.error = None
        run.records = written["rows"]
        run.finished_at = utcnow()
        run.metadata_json = {
            "raw_payload_id": raw.id,
            "source": SOURCE,
            **about,
            "format": fmt,
            "announced_date": parsed.announced.isoformat(),
            "effective_date": parsed.effective.isoformat()
            if parsed.effective
            else None,
            "deferred": parsed.deferred,
            **written,
        }
        db.commit()
        counts["success"] += 1
        if not written["rows"]:
            counts["without_rows"] += 1
        for key in ("rows", "inserted", "updated", "removed", "unchanged", "unmatched"):
            counts[key] += written[key]
        unmatched_codes.update(written["unmatched_codes"])
    counts["unmatched_codes"] = sorted(unmatched_codes)[:MAX_LISTED]
    counts["formats"] = dict(sorted(formats.items()))
    counts["changed"] = counts["inserted"] + counts["updated"] + counts["removed"]
    counts["waited_seconds"] = round(pacer.waited, 1)
    failed = counts["failed"] + counts["list_failed"]
    return {
        "status": "partial" if failed or aborted else "success",
        "start": start.isoformat(),
        "end": end.isoformat(),
        "requests": requests,
        "aborted": aborted,
        "changed": counts["changed"],
        "feeds": {FEED: counts},
        "duration_seconds": round(time.monotonic() - started, 1),
    }


__all__ = [
    "FEED",
    "QUIET_END",
    "QUIET_START",
    "backfill",
    "file_text",
    "notice_kind",
    "parse_list",
    "parse_notice",
]
